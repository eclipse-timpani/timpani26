// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Feature 008 P1: count path of FaultMonitor for L2 sources (LLD-008 §5.5).
// The tracker is driven tick by tick with fixed times on an object on the
// heap; counters are raised either directly or by the protocol functions.

#include <gtest/gtest.h>

#include <atomic>
#include <chrono>
#include <cstdint>
#include <limits>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

#include "evt_fault_poller.h"
#include "timpani_evt_test_util.h"

namespace {

using timpani::node::EvtFaultKind;
using timpani::node::EvtFaultPoller;
using timpani::node::EvtFaultReport;
using timpani::node::EvtFaultTracker;
using timpani::node::EvtSourceParams;
using namespace evt_test;

constexpr char kName[] = "evt_a";
constexpr char kOther[] = "evt_b";
constexpr uint32_t kSlot = 0;
constexpr uint32_t kOtherSlot = 1;
constexpr uint32_t kPeriodUs = 18000;  // CBS T of the P1 design values
constexpr uint64_t kPeriodNs = kPeriodUs * kNsPerUs;
constexpr uint32_t kLimit = 3;
constexpr uint32_t kNoLimit = 0;

EvtSourceParams Params(const char* name = kName, uint32_t slot = kSlot,
                       uint32_t limit = kLimit, uint64_t base_missed = 0,
                       uint64_t base_mit = 0)
{
    return EvtSourceParams{name, slot, kPeriodUs, limit, base_missed, base_mit};
}

class EvtFaultTrackerTest : public ::testing::Test
{
  protected:
    Object obj;
    std::vector<std::string> logs;
    EvtFaultTracker tracker{
        obj.shm.get(), [this](const std::string& l) { logs.push_back(l); }};

    void SetUp() override
    {
        ASSERT_NE(obj.Activate(kSlot, kName, kDeadlineUs, kPeriodUs), nullptr);
        ASSERT_NE(obj.Activate(kOtherSlot, kOther, kDeadlineUs, kPeriodUs),
                  nullptr);
    }

    void SetMissed(uint32_t slot, uint64_t v)
    {
        St(obj.Slot(slot)->cnt.missed, v);
    }
    void SetMit(uint32_t slot, uint64_t v)
    {
        St(obj.Slot(slot)->cnt.mit_viol, v);
    }
    void SetOverflow(uint32_t slot, uint64_t v)
    {
        St(obj.Slot(slot)->cnt.overflow, v);
    }
};

void ExpectReport(const EvtFaultReport& r, const char* name, EvtFaultKind kind,
                  uint32_t count)
{
    EXPECT_EQ(r.task_name, name);
    EXPECT_EQ(r.kind, kind);
    EXPECT_EQ(r.count, count);
}

// ---- no growth ----

TEST_F(EvtFaultTrackerTest, NoReportAndNoLogWithoutGrowth)
{
    ASSERT_TRUE(tracker.on_activated(Params()));

    const auto r1 = tracker.poll_tick(kT0);
    const auto r2 = tracker.poll_tick(kT0 + 10 * kPeriodNs);

    EXPECT_TRUE(r1.empty());
    EXPECT_TRUE(r2.empty());
    EXPECT_TRUE(logs.empty());
}

// ---- DMISS limit rule (DDR-012: n > current_limit, once) ----

TEST_F(EvtFaultTrackerTest, DmissBelowLimitIsNotReported)
{
    ASSERT_TRUE(tracker.on_activated(Params()));
    SetMissed(kSlot, kLimit - 1);

    const auto reports = tracker.poll_tick(kT0);

    EXPECT_TRUE(reports.empty());
    ASSERT_EQ(logs.size(), 1u);
    EXPECT_NE(logs[0].find("within limit"), std::string::npos);
}

TEST_F(EvtFaultTrackerTest, DmissAtLimitIsNotReported)
{
    ASSERT_TRUE(tracker.on_activated(Params()));
    SetMissed(kSlot, kLimit);

    const auto reports = tracker.poll_tick(kT0);

    EXPECT_TRUE(reports.empty());
}

TEST_F(EvtFaultTrackerTest, DmissAboveLimitIsReportedWithTheCount)
{
    ASSERT_TRUE(tracker.on_activated(Params()));
    SetMissed(kSlot, kLimit + 1);

    const auto reports = tracker.poll_tick(kT0);

    ASSERT_EQ(reports.size(), 1u);
    ExpectReport(reports[0], kName, EvtFaultKind::DMISS, kLimit + 1);
}

TEST_F(EvtFaultTrackerTest, DmissJumpingPastTheLimitReportsTheWholeCount)
{
    ASSERT_TRUE(tracker.on_activated(Params()));
    SetMissed(kSlot, kLimit + 7);

    const auto reports = tracker.poll_tick(kT0);

    ASSERT_EQ(reports.size(), 1u);
    EXPECT_EQ(reports[0].count, kLimit + 7);
}

TEST_F(EvtFaultTrackerTest, DmissIsReportedOnlyOnceOverSeveralTicks)
{
    ASSERT_TRUE(tracker.on_activated(Params()));
    std::vector<EvtFaultReport> all;

    for (uint64_t missed = 1; missed <= kLimit + 5; ++missed) {
        SetMissed(kSlot, missed);
        const auto r = tracker.poll_tick(kT0 + missed * kPeriodNs);
        all.insert(all.end(), r.begin(), r.end());
    }

    ASSERT_EQ(all.size(), 1u);
    ExpectReport(all[0], kName, EvtFaultKind::DMISS, kLimit + 1);
}

TEST_F(EvtFaultTrackerTest, DmissWithoutLimitIsLoggedButNeverReported)
{
    ASSERT_TRUE(tracker.on_activated(Params(kName, kSlot, kNoLimit)));

    SetMissed(kSlot, 100);
    const auto r1 = tracker.poll_tick(kT0);
    const auto r2 = tracker.poll_tick(kT0 + kPeriodNs);  // no growth

    EXPECT_TRUE(r1.empty());
    EXPECT_TRUE(r2.empty());
    ASSERT_EQ(logs.size(), 1u);
    EXPECT_NE(logs[0].find("no limit configured"), std::string::npos);
    EXPECT_NE(logs[0].find(kName), std::string::npos);
}

TEST_F(EvtFaultTrackerTest, SetTaskParamsChangesTheLimit)
{
    ASSERT_TRUE(tracker.on_activated(Params(kName, kSlot, kNoLimit)));
    SetMissed(kSlot, 2);
    ASSERT_TRUE(tracker.poll_tick(kT0).empty());

    ASSERT_TRUE(tracker.set_task_params(kName, kPeriodUs, 1));
    const auto reports = tracker.poll_tick(kT0 + kPeriodNs);

    ASSERT_EQ(reports.size(), 1u);
    ExpectReport(reports[0], kName, EvtFaultKind::DMISS, 2);
}

TEST_F(EvtFaultTrackerTest, CountSaturatesAtTheFieldWidth)
{
    ASSERT_TRUE(tracker.on_activated(Params()));
    SetMissed(kSlot, 1ULL << 40);

    const auto reports = tracker.poll_tick(kT0);

    ASSERT_EQ(reports.size(), 1u);
    EXPECT_EQ(reports[0].count, std::numeric_limits<uint32_t>::max());
}

// ---- DMISS re-arm: the report of the source could not be sent ----

TEST_F(EvtFaultTrackerTest, RearmedSourceReportsAgainAtItsNextMiss)
{
    // Arrange: reported once, but the report did not go out
    ASSERT_TRUE(tracker.on_activated(Params()));
    SetMissed(kSlot, kLimit + 1);
    ASSERT_EQ(tracker.poll_tick(kT0).size(), 1u);

    // Act
    const bool rearmed = tracker.rearm_dmiss(kName);
    SetMissed(kSlot, kLimit + 2);
    const auto reports = tracker.poll_tick(kT0 + kPeriodNs);

    // Assert: the whole count of the registration again
    EXPECT_TRUE(rearmed);
    ASSERT_EQ(reports.size(), 1u);
    ExpectReport(reports[0], kName, EvtFaultKind::DMISS, kLimit + 2);
    EXPECT_NE(logs.back().find("limit exceeded, reported"), std::string::npos);
}

TEST_F(EvtFaultTrackerTest, RearmedSourceStaysQuietWithoutANewMiss)
{
    // Arrange
    ASSERT_TRUE(tracker.on_activated(Params()));
    SetMissed(kSlot, kLimit + 1);
    ASSERT_EQ(tracker.poll_tick(kT0).size(), 1u);
    ASSERT_TRUE(tracker.rearm_dmiss(kName));
    const size_t lines_before = logs.size();

    // Act: ticks without growth are no retry timer
    const auto r1 = tracker.poll_tick(kT0 + kPeriodNs);
    const auto r2 = tracker.poll_tick(kT0 + 2 * kPeriodNs);

    // Assert
    EXPECT_TRUE(r1.empty());
    EXPECT_TRUE(r2.empty());
    EXPECT_EQ(logs.size(), lines_before);
}

TEST_F(EvtFaultTrackerTest, RearmedSourceIsReportedOnceAgainNotAtEveryMiss)
{
    // Arrange
    ASSERT_TRUE(tracker.on_activated(Params()));
    SetMissed(kSlot, kLimit + 1);
    ASSERT_EQ(tracker.poll_tick(kT0).size(), 1u);
    ASSERT_TRUE(tracker.rearm_dmiss(kName));
    SetMissed(kSlot, kLimit + 2);
    ASSERT_EQ(tracker.poll_tick(kT0 + kPeriodNs).size(), 1u);

    // Act: this second report was sent, so nothing re-arms the source
    SetMissed(kSlot, kLimit + 3);
    const auto reports = tracker.poll_tick(kT0 + 2 * kPeriodNs);

    // Assert
    EXPECT_TRUE(reports.empty());
    EXPECT_NE(logs.back().find("already reported"), std::string::npos);
}

TEST_F(EvtFaultTrackerTest, RearmTouchesOnlyTheNamedSource)
{
    // Arrange: both sources reported
    ASSERT_TRUE(tracker.on_activated(Params()));
    ASSERT_TRUE(tracker.on_activated(Params(kOther, kOtherSlot)));
    SetMissed(kSlot, kLimit + 1);
    SetMissed(kOtherSlot, kLimit + 1);
    ASSERT_EQ(tracker.poll_tick(kT0).size(), 2u);

    // Act
    ASSERT_TRUE(tracker.rearm_dmiss(kName));
    SetMissed(kSlot, kLimit + 2);
    SetMissed(kOtherSlot, kLimit + 2);
    const auto reports = tracker.poll_tick(kT0 + kPeriodNs);

    // Assert
    ASSERT_EQ(reports.size(), 1u);
    ExpectReport(reports[0], kName, EvtFaultKind::DMISS, kLimit + 2);
}

TEST_F(EvtFaultTrackerTest, RearmOfAnUnknownSourceIsRefused)
{
    ASSERT_TRUE(tracker.on_activated(Params()));
    tracker.clear_task(kName);

    const bool rearmed = tracker.rearm_dmiss(kName);

    EXPECT_FALSE(rearmed);
}

TEST_F(EvtFaultTrackerTest, RearmOfASourceThatDidNotReportChangesNothing)
{
    // Arrange: a new registration; the failed report was of the old one
    ASSERT_TRUE(tracker.on_activated(Params(kName, kSlot, kNoLimit)));
    SetMissed(kSlot, 2);
    ASSERT_TRUE(tracker.poll_tick(kT0).empty());

    // Act
    const bool rearmed = tracker.rearm_dmiss(kName);
    ASSERT_TRUE(tracker.set_task_params(kName, kPeriodUs, 1));
    const auto reports = tracker.poll_tick(kT0 + kPeriodNs);

    // Assert: a lowered limit still takes effect without a new miss
    EXPECT_FALSE(rearmed);
    ASSERT_EQ(reports.size(), 1u);
    ExpectReport(reports[0], kName, EvtFaultKind::DMISS, 2);
}

TEST_F(EvtFaultTrackerTest, ReactivationClearsTheRearmWait)
{
    // Arrange: re-armed, then a new registration with a lower limit set
    // later; its first report must not wait for a re-arm of the old one
    ASSERT_TRUE(tracker.on_activated(Params()));
    SetMissed(kSlot, kLimit + 1);
    ASSERT_EQ(tracker.poll_tick(kT0).size(), 1u);
    ASSERT_TRUE(tracker.rearm_dmiss(kName));
    ASSERT_TRUE(
        tracker.on_activated(Params(kName, kSlot, kNoLimit, kLimit + 1)));
    SetMissed(kSlot, kLimit + 3);
    ASSERT_TRUE(tracker.poll_tick(kT0 + kPeriodNs).empty());

    // Act
    ASSERT_TRUE(tracker.set_task_params(kName, kPeriodUs, 1));
    const auto reports = tracker.poll_tick(kT0 + 2 * kPeriodNs);

    // Assert
    ASSERT_EQ(reports.size(), 1u);
    ExpectReport(reports[0], kName, EvtFaultKind::DMISS, 2);
}

// ---- MIT_VIOLATION: one report per T_s window per source ----

TEST_F(EvtFaultTrackerTest, MitViolationsAreReportedOnceWhenTheWindowEnds)
{
    ASSERT_TRUE(tracker.on_activated(Params()));
    SetMit(kSlot, 3);

    const auto opened = tracker.poll_tick(kT0);
    const auto early = tracker.poll_tick(kT0 + kPeriodNs - 1);
    const auto ended = tracker.poll_tick(kT0 + kPeriodNs);
    const auto after = tracker.poll_tick(kT0 + 5 * kPeriodNs);

    EXPECT_TRUE(opened.empty());
    EXPECT_TRUE(early.empty());
    ASSERT_EQ(ended.size(), 1u);
    ExpectReport(ended[0], kName, EvtFaultKind::MIT_VIOLATION, 3);
    EXPECT_TRUE(after.empty());
}

TEST_F(EvtFaultTrackerTest, MitViolationsInsideOneWindowAreAddedUp)
{
    ASSERT_TRUE(tracker.on_activated(Params()));
    SetMit(kSlot, 2);
    ASSERT_TRUE(tracker.poll_tick(kT0).empty());
    SetMit(kSlot, 5);
    ASSERT_TRUE(tracker.poll_tick(kT0 + kPeriodNs / 2).empty());

    const auto reports = tracker.poll_tick(kT0 + kPeriodNs);

    ASSERT_EQ(reports.size(), 1u);
    EXPECT_EQ(reports[0].count, 5u);
}

TEST_F(EvtFaultTrackerTest, MitViolationsAfterTheWindowGoToTheNextWindow)
{
    ASSERT_TRUE(tracker.on_activated(Params()));
    SetMit(kSlot, 2);
    ASSERT_TRUE(tracker.poll_tick(kT0).empty());
    SetMit(kSlot, 6);

    const auto first = tracker.poll_tick(kT0 + kPeriodNs);
    const auto second = tracker.poll_tick(kT0 + 2 * kPeriodNs);

    ASSERT_EQ(first.size(), 1u);
    EXPECT_EQ(first[0].count, 2u);
    ASSERT_EQ(second.size(), 1u);
    EXPECT_EQ(second[0].count, 4u);
}

TEST_F(EvtFaultTrackerTest, NoMitReportInAWindowWithoutViolations)
{
    ASSERT_TRUE(tracker.on_activated(Params()));
    SetMit(kSlot, 1);
    ASSERT_TRUE(tracker.poll_tick(kT0).empty());
    ASSERT_EQ(tracker.poll_tick(kT0 + kPeriodNs).size(), 1u);
    std::vector<EvtFaultReport> later;

    for (uint64_t k = 2; k < 10; ++k) {
        const auto r = tracker.poll_tick(kT0 + k * kPeriodNs);
        later.insert(later.end(), r.begin(), r.end());
    }

    EXPECT_TRUE(later.empty());
}

TEST_F(EvtFaultTrackerTest, PostedViolationsRaiseTheMitReport)
{
    ASSERT_TRUE(tracker.on_activated(Params()));
    timpani_evt_slot* sl = obj.Slot(kSlot);
    const uint64_t gap =
        kPeriodNs / 4;  // every arrival after the first violates
    for (uint64_t i = 0; i < 4; ++i) {
        const uint64_t t = kT0 + i * gap;
        ASSERT_EQ(timpani_evt_shm_post(sl, t, t, nullptr, 0, nullptr), 0);
    }

    ASSERT_TRUE(tracker.poll_tick(kT0 + kPeriodNs).empty());
    const auto reports = tracker.poll_tick(kT0 + 2 * kPeriodNs);

    ASSERT_EQ(reports.size(), 1u);
    ExpectReport(reports[0], kName, EvtFaultKind::MIT_VIOLATION, 3);
}

TEST_F(EvtFaultTrackerTest, TwoSourcesAreCountedIndependently)
{
    ASSERT_TRUE(tracker.on_activated(Params(kName, kSlot)));
    ASSERT_TRUE(tracker.on_activated(Params(kOther, kOtherSlot, 1)));
    SetMit(kSlot, 4);
    ASSERT_TRUE(tracker.poll_tick(kT0).empty());
    SetMit(kOtherSlot, 1);
    SetMissed(kOtherSlot, 2);

    const auto mid = tracker.poll_tick(kT0 + kPeriodNs / 2);
    const auto end_a = tracker.poll_tick(kT0 + kPeriodNs);
    const auto end_b = tracker.poll_tick(kT0 + kPeriodNs + kPeriodNs / 2);

    ASSERT_EQ(mid.size(), 1u);
    ExpectReport(mid[0], kOther, EvtFaultKind::DMISS, 2);
    ASSERT_EQ(end_a.size(), 1u);
    ExpectReport(end_a[0], kName, EvtFaultKind::MIT_VIOLATION, 4);
    ASSERT_EQ(end_b.size(), 1u);
    ExpectReport(end_b[0], kOther, EvtFaultKind::MIT_VIOLATION, 1);
}

// ---- queue overflow: a log line, never a report ----

TEST_F(EvtFaultTrackerTest, OverflowGrowthLogsOneLinePerGrowthAndNoReport)
{
    ASSERT_TRUE(tracker.on_activated(Params()));

    SetOverflow(kSlot, 2);
    const auto r1 = tracker.poll_tick(kT0);
    const auto r2 = tracker.poll_tick(kT0 + 1);
    SetOverflow(kSlot, 5);
    const auto r3 = tracker.poll_tick(kT0 + 2);

    EXPECT_TRUE(r1.empty());
    EXPECT_TRUE(r2.empty());
    EXPECT_TRUE(r3.empty());
    ASSERT_EQ(logs.size(), 2u);
    EXPECT_NE(logs[0].find("overflow"), std::string::npos);
    EXPECT_NE(logs[0].find(kName), std::string::npos);
    EXPECT_NE(logs[0].find("+2"), std::string::npos);
    EXPECT_NE(logs[1].find("+3"), std::string::npos);
    EXPECT_NE(logs[1].find("total 5"), std::string::npos);
}

TEST_F(EvtFaultTrackerTest, OverflowBeforeActivationIsNotLogged)
{
    SetOverflow(kSlot, 9);
    ASSERT_TRUE(tracker.on_activated(Params()));

    tracker.poll_tick(kT0);

    EXPECT_TRUE(logs.empty());
}

// ---- baselines, re-activation, removal ----

TEST_F(EvtFaultTrackerTest, BaselinesTakenAtActivationHideEarlierCounts)
{
    SetMissed(kSlot, 50);
    SetMit(kSlot, 70);
    ASSERT_TRUE(tracker.on_activated(Params(kName, kSlot, kLimit, 50, 70)));
    ASSERT_TRUE(tracker.poll_tick(kT0).empty());
    ASSERT_TRUE(tracker.poll_tick(kT0 + kPeriodNs).empty());

    SetMissed(kSlot, 50 + kLimit + 1);
    SetMit(kSlot, 72);
    const auto opened = tracker.poll_tick(kT0 + 2 * kPeriodNs);
    const auto ended = tracker.poll_tick(kT0 + 3 * kPeriodNs);

    ASSERT_EQ(opened.size(), 1u);
    ExpectReport(opened[0], kName, EvtFaultKind::DMISS, kLimit + 1);
    ASSERT_EQ(ended.size(), 1u);
    ExpectReport(ended[0], kName, EvtFaultKind::MIT_VIOLATION, 2);
}

TEST_F(EvtFaultTrackerTest, ReactivationRestartsBaselinesAndTheDmissState)
{
    ASSERT_TRUE(tracker.on_activated(Params()));
    SetMissed(kSlot, kLimit + 1);
    SetMit(kSlot, 3);
    ASSERT_EQ(tracker.poll_tick(kT0).size(), 1u);  // DMISS; MIT window open

    ASSERT_TRUE(
        tracker.on_activated(Params(kName, kSlot, kLimit, kLimit + 1, 3)));
    const auto quiet = tracker.poll_tick(kT0 + kPeriodNs);
    SetMissed(kSlot, 2 * kLimit + 2);
    const auto again = tracker.poll_tick(kT0 + 2 * kPeriodNs);

    EXPECT_TRUE(quiet.empty());  // the open window of the old one is gone
    ASSERT_EQ(again.size(), 1u);
    ExpectReport(again[0], kName, EvtFaultKind::DMISS, kLimit + 1);
}

TEST_F(EvtFaultTrackerTest, RemovedSourceIsNotReportedAnyMore)
{
    ASSERT_TRUE(tracker.on_activated(Params()));
    SetMit(kSlot, 2);
    ASSERT_TRUE(tracker.poll_tick(kT0).empty());

    tracker.clear_task(kName);
    SetMissed(kSlot, kLimit + 1);
    SetOverflow(kSlot, 4);
    const auto reports = tracker.poll_tick(kT0 + kPeriodNs);

    EXPECT_TRUE(reports.empty());
    EXPECT_TRUE(logs.empty());
    EXPECT_EQ(tracker.source_count(), 0u);
}

TEST_F(EvtFaultTrackerTest, MissOfARunningJobAfterDeactivationIsRead)
{
    ASSERT_TRUE(tracker.on_activated(Params(kName, kSlot, 1)));
    timpani_evt_slot* sl = obj.Slot(kSlot);
    ASSERT_EQ(timpani_evt_shm_post(sl, kT0, kT0, nullptr, 0, nullptr), 0);
    uint32_t word = 0;
    timpani_evt_job job{};
    timpani_evt_event ev{};
    ASSERT_EQ(timpani_evt_shm_take(sl, kT0, &word, &job, &ev),
              TIMPANI_EVT_TAKE_OK);
    ASSERT_EQ(timpani_evt_shm_deactivate(obj.shm.get(), kSlot,
                                         TIMPANI_EVT_KEEP_RUNNING, kT0),
              0);
    ASSERT_EQ(Ld(sl->active), 0u);
    const uint64_t late = job.t_dl_ns + 1;
    int marked = 0;
    for (uint32_t i = 0; i < TIMPANI_EVT_QDEPTH; ++i)
        marked += timpani_evt_shm_mark_missed(sl, i, late);
    ASSERT_EQ(marked, 1);

    const auto reports = tracker.poll_tick(late);

    EXPECT_TRUE(reports.empty());  // 1 miss is within limit 1
    ASSERT_EQ(logs.size(), 1u);
    EXPECT_NE(logs[0].find("dmiss=1/1"), std::string::npos);
}

// ---- input checks ----

TEST_F(EvtFaultTrackerTest, BadActivationParametersAreRefused)
{
    EvtSourceParams no_period = Params();
    no_period.period_us = 0;

    EXPECT_FALSE(tracker.on_activated(Params("", kSlot)));
    EXPECT_FALSE(tracker.on_activated(Params("name_of_16_bytes", kSlot)));
    EXPECT_FALSE(tracker.on_activated(Params(kName, TIMPANI_EVT_SLOTS)));
    EXPECT_FALSE(tracker.on_activated(no_period));
    EXPECT_EQ(tracker.source_count(), 0u);
    EXPECT_EQ(logs.size(), 4u);
}

TEST_F(EvtFaultTrackerTest, SetTaskParamsRefusesUnknownSourceAndZeroPeriod)
{
    ASSERT_TRUE(tracker.on_activated(Params()));

    EXPECT_FALSE(tracker.set_task_params(kOther, kPeriodUs, 1));
    EXPECT_FALSE(tracker.set_task_params(kName, 0, 1));
}

TEST(EvtFaultTrackerNullTest, NullObjectRefusesSourcesAndTicksEmpty)
{
    std::vector<std::string> logs;
    EvtFaultTracker tracker(
        nullptr, [&logs](const std::string& l) { logs.push_back(l); });

    const bool ok = tracker.on_activated(Params());
    const auto reports = tracker.poll_tick(kT0);

    EXPECT_FALSE(ok);
    EXPECT_TRUE(reports.empty());
    EXPECT_EQ(logs.size(), 1u);
}

TEST(EvtFaultKindTest, KindsHaveNames)
{
    EXPECT_STREQ(timpani::node::evt_fault_kind_text(EvtFaultKind::DMISS),
                 "DMISS");
    EXPECT_STREQ(
        timpani::node::evt_fault_kind_text(EvtFaultKind::MIT_VIOLATION),
        "MIT_VIOLATION");
}

// ---- thread wrapper ----

constexpr uint64_t kFastPollNs = 2000000;  // 2 ms: keeps the test short
constexpr auto kWaitLimit = std::chrono::seconds(5);

class EvtFaultPollerTest : public ::testing::Test
{
  protected:
    Object obj;
    EvtFaultTracker tracker{obj.shm.get(), [](const std::string&) {}};
    std::mutex mu;
    std::vector<EvtFaultReport> got;

    EvtFaultPoller::ReportCallback Collect()
    {
        return [this](const EvtFaultReport& r) {
            std::lock_guard<std::mutex> lock(mu);
            got.push_back(r);
        };
    }

    size_t Got()
    {
        std::lock_guard<std::mutex> lock(mu);
        return got.size();
    }

    template <typename Pred>
    static bool WaitFor(Pred done)
    {
        const auto until = std::chrono::steady_clock::now() + kWaitLimit;
        while (!done() && std::chrono::steady_clock::now() < until)
            std::this_thread::sleep_for(std::chrono::milliseconds(1));
        return done();
    }
};

TEST_F(EvtFaultPollerTest, KeepsTickingAndHandsALaterReportToTheCallback)
{
    ASSERT_NE(obj.Activate(kSlot, kName), nullptr);
    ASSERT_TRUE(tracker.on_activated(Params(kName, kSlot, 1)));
    EvtFaultPoller poller(tracker, Collect(), kFastPollNs,
                          [](const std::string&) {});
    ASSERT_TRUE(poller.start());
    ASSERT_TRUE(WaitFor([&] { return poller.ticks() > 0; }));

    St(obj.Slot(kSlot)->cnt.missed, 2);  // after the first tick
    const bool reported = WaitFor([&] { return Got() > 0; });
    poller.stop();

    ASSERT_TRUE(reported);
    ASSERT_EQ(Got(), 1u);
    ExpectReport(got[0], kName, EvtFaultKind::DMISS, 2);
    EXPECT_GT(poller.ticks(), 1u);
}

TEST_F(EvtFaultPollerTest, StopReturnsWithoutWaitingForTheFullPeriod)
{
    EvtFaultPoller poller(tracker, Collect(), 60ULL * 1000000000ULL,
                          [](const std::string&) {});
    ASSERT_TRUE(poller.start());
    ASSERT_TRUE(WaitFor([&] { return poller.ticks() > 0; }));
    // Give the thread time to enter its 60 s wait after the first tick.
    std::this_thread::sleep_for(std::chrono::milliseconds(50));
    const auto t0 = std::chrono::steady_clock::now();

    poller.stop();
    poller.stop();  // safe twice

    EXPECT_LT(std::chrono::steady_clock::now() - t0, kWaitLimit);
}

TEST_F(EvtFaultPollerTest, StartRefusesMissingCallbackZeroPeriodAndRestart)
{
    std::vector<std::string> logs;
    auto sink = [&logs](const std::string& l) { logs.push_back(l); };
    EvtFaultPoller no_cb(tracker, nullptr, kFastPollNs, sink);
    EvtFaultPoller no_period(tracker, Collect(), 0, sink);
    EvtFaultPoller ok(tracker, Collect(), kFastPollNs, sink);

    EXPECT_FALSE(no_cb.start());
    EXPECT_FALSE(no_period.start());
    EXPECT_TRUE(ok.start());
    EXPECT_FALSE(ok.start());
    ok.stop();
    EXPECT_TRUE(ok.start());  // restartable after stop
    ok.stop();
    EXPECT_EQ(logs.size(), 3u);
}

}  // namespace
