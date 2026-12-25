// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Feature 013 P1: TT miss reporter (LLD-013 §7). The tracker is driven tick by
// tick on counters and an owner table that the test sets; only the last tests
// run the thread.

#include <gtest/gtest.h>

#include <atomic>
#include <chrono>
#include <cstdint>
#include <functional>
#include <limits>
#include <string>
#include <thread>
#include <vector>

#include "tt_miss_reporter.h"

namespace {

using timpani::node::COUNTER_LOG_TICKS;
using timpani::node::TtCounters;
using timpani::node::TtMissReporter;
using timpani::node::TtMissTracker;
using timpani::node::TtMonitorStats;
using timpani::node::TtOwnerImage;
using timpani::node::TtOwnerTable;
using timpani::node::TtSlotState;
using timpani::node::TtTaskView;

constexpr uint32_t kIdx = 3;
constexpr uint32_t kOtherIdx = 5;
constexpr uint32_t kFirstOwner = 1;
constexpr uint32_t kSecondOwner = 2;
constexpr uint32_t kGen = 2;
constexpr uint64_t kWorkload = 0xa100;
constexpr uint64_t kTask = 0xa1;
constexpr uint64_t kNewWorkload = 0xb200;
constexpr uint64_t kNewTask = 0xb2;

struct Added {
    uint64_t workload;
    uint64_t task;
    uint32_t n;
};

TtCounters Missed(uint32_t late, uint32_t expired)
{
    TtCounters c;
    c.released = late + expired;
    c.late = late;
    c.expired = expired;
    return c;
}

TtTaskView ViewOf(uint32_t owner_epoch, const TtCounters& counters)
{
    TtTaskView view;
    view.owner_epoch = owner_epoch;
    view.counters = counters;
    return view;
}

class TtMissTrackerTest : public ::testing::Test
{
  protected:
    TtMonitorStats stats;
    TtOwnerTable owners;
    TtOwnerImage image{};
    uint32_t gen = 0;
    std::vector<Added> added;
    std::vector<std::string> logs;
    TtMissTracker tracker{
        stats, owners,
        [this](uint64_t w, uint64_t t, uint32_t n) {
            added.push_back({w, t, n});
        },
        [this](const std::string& line) { logs.push_back(line); }};

    void SetUp() override { Own(kIdx, kWorkload, kTask); }

    void Own(uint32_t idx, uint64_t workload, uint64_t task)
    {
        image[idx] = {TtSlotState::OWNED, workload, task};
        gen += kGen;
        owners.publish(gen, image);
    }

    void Show(uint32_t idx, const TtTaskView& view)
    {
        stats.task(idx).publish(view);
    }

    void ExpectOnlyAdded(uint64_t workload, uint64_t task, uint32_t n) const
    {
        ASSERT_EQ(added.size(), 1u);
        EXPECT_EQ(added[0].workload, workload);
        EXPECT_EQ(added[0].task, task);
        EXPECT_EQ(added[0].n, n);
    }

    // Lines that contain every one of @parts.
    std::vector<std::string> LinesWith(
        const std::vector<std::string>& parts) const
    {
        std::vector<std::string> found;
        for (const auto& line : logs) {
            bool has_all = true;
            for (const auto& part : parts) {
                has_all = has_all && line.find(part) != std::string::npos;
            }
            if (has_all) found.push_back(line);
        }
        return found;
    }
};

// ---- count path ----

TEST_F(TtMissTrackerTest, QuietWithoutAnyOwner)
{
    const TtOwnerTable no_owners{};
    TtMissTracker quiet(
        stats, no_owners,
        [this](uint64_t w, uint64_t t, uint32_t n) {
            added.push_back({w, t, n});
        },
        [this](const std::string& line) { logs.push_back(line); });

    quiet.tick();

    EXPECT_TRUE(added.empty());
    EXPECT_TRUE(logs.empty());
}

TEST_F(TtMissTrackerTest, AddsTheIncreaseOfLatePlusExpiredOnce)
{
    Show(kIdx, ViewOf(kFirstOwner, Missed(2, 1)));
    tracker.tick();
    tracker.tick();  // no growth
    ExpectOnlyAdded(kWorkload, kTask, 3);
    added.clear();

    Show(kIdx, ViewOf(kFirstOwner, Missed(3, 5)));
    tracker.tick();

    ExpectOnlyAdded(kWorkload, kTask, 5);
}

TEST_F(TtMissTrackerTest, OtherCountersAreNeverAdded)
{
    TtCounters c;
    c.released = 20;
    c.on_time = 5;
    c.unjudged = 6;
    c.closed_by_update = 4;
    c.unbound = 5;
    Show(kIdx, ViewOf(kFirstOwner, c));

    tracker.tick();

    EXPECT_TRUE(added.empty());
}

TEST_F(TtMissTrackerTest, AddsUnderTheOwnerOfTheTable)
{
    Own(kOtherIdx, kNewWorkload, kNewTask);
    Show(kIdx, ViewOf(kFirstOwner, Missed(1, 0)));
    Show(kOtherIdx, ViewOf(kFirstOwner, Missed(0, 2)));

    tracker.tick();

    ASSERT_EQ(added.size(), 2u);
    EXPECT_EQ(added[0].workload, kWorkload);
    EXPECT_EQ(added[0].task, kTask);
    EXPECT_EQ(added[0].n, 1u);
    EXPECT_EQ(added[1].workload, kNewWorkload);
    EXPECT_EQ(added[1].task, kNewTask);
    EXPECT_EQ(added[1].n, 2u);
}

TEST_F(TtMissTrackerTest, NewOwnerStartsFromZero)
{
    Show(kIdx, ViewOf(kFirstOwner, Missed(4, 0)));
    tracker.tick();
    added.clear();
    Own(kIdx, kNewWorkload, kNewTask);
    TtTaskView view = ViewOf(kSecondOwner, Missed(1, 0));
    view.prev_epoch = kFirstOwner;
    view.prev = Missed(4, 0);
    Show(kIdx, view);

    tracker.tick();

    ExpectOnlyAdded(kNewWorkload, kNewTask, 1);
}

TEST_F(TtMissTrackerTest, CountsOfAnOwnerThatLeftAreLoggedAndNotAdded)
{
    Show(kIdx, ViewOf(kFirstOwner, Missed(2, 0)));
    tracker.tick();
    added.clear();
    logs.clear();
    Own(kIdx, kNewWorkload, kNewTask);
    TtTaskView view = ViewOf(kSecondOwner, TtCounters{});
    view.prev_epoch = kFirstOwner;
    view.prev = Missed(2, 7);  // seven more after the last tick
    Show(kIdx, view);

    tracker.tick();
    tracker.tick();

    EXPECT_TRUE(added.empty());
    ASSERT_EQ(logs.size(), 1u);
    EXPECT_EQ(LinesWith({"[TtMissReporter] ", "idx=3", "workload_hash=0xa100",
                         "task_hash=0xa1", "owner_epoch=1", "late=2",
                         "expired=7"})
                  .size(),
              1u);
}

TEST_F(TtMissTrackerTest, OwnerThatLeftUnseenIsLoggedWithoutHashes)
{
    Own(kIdx, kNewWorkload, kNewTask);
    TtTaskView view = ViewOf(kSecondOwner, TtCounters{});
    view.prev_epoch = kFirstOwner;
    view.prev = Missed(1, 0);
    Show(kIdx, view);

    tracker.tick();

    ASSERT_EQ(LinesWith({"owner_epoch=1", "late=1"}).size(), 1u);
    EXPECT_TRUE(LinesWith({"hash"}).empty());
}

TEST_F(TtMissTrackerTest, OwnerThatLeftWithoutACountGivesNoLine)
{
    Own(kIdx, kNewWorkload, kNewTask);
    TtTaskView view = ViewOf(kSecondOwner, TtCounters{});
    view.prev_epoch = kFirstOwner;
    Show(kIdx, view);

    tracker.tick();

    EXPECT_TRUE(logs.empty());
}

TEST_F(TtMissTrackerTest, RetiredOwnerAddsNothing)
{
    Show(kIdx, ViewOf(kFirstOwner, Missed(1, 0)));
    tracker.tick();
    added.clear();
    TtTaskView view = ViewOf(kFirstOwner, Missed(3, 0));
    view.retired = true;
    Show(kIdx, view);

    tracker.tick();

    EXPECT_TRUE(added.empty());
}

TEST_F(TtMissTrackerTest, EpochMismatchIsLookedAtAgainInTheNextTick)
{
    Own(kIdx, kNewWorkload, kNewTask);  // the scan did not see it yet
    Show(kIdx, ViewOf(kFirstOwner, Missed(2, 0)));
    tracker.tick();
    EXPECT_TRUE(added.empty());
    Show(kIdx, ViewOf(kSecondOwner, Missed(1, 0)));

    tracker.tick();

    ExpectOnlyAdded(kNewWorkload, kNewTask, 1);
}

TEST_F(TtMissTrackerTest, OwnerEntryBeingWrittenIsLookedAtAgain)
{
    Show(kIdx, ViewOf(kFirstOwner, Missed(2, 0)));
    owners.begin_slot_write(kIdx);
    tracker.tick();
    EXPECT_TRUE(added.empty());
    owners.end_slot_write(kIdx);

    tracker.tick();

    ExpectOnlyAdded(kWorkload, kTask, 2);
}

TEST_F(TtMissTrackerTest, InconsistentViewIsSkipped)
{
    Show(kIdx, ViewOf(kFirstOwner, Missed(2, 0)));
    stats.task(kIdx).begin_write();
    tracker.tick();
    EXPECT_TRUE(added.empty());
    EXPECT_TRUE(logs.empty());
    stats.task(kIdx).end_write();

    tracker.tick();

    ExpectOnlyAdded(kWorkload, kTask, 2);
}

TEST_F(TtMissTrackerTest, RetainedOwnerKeepsItsAddedCount)
{
    Show(kIdx, ViewOf(kFirstOwner, Missed(2, 0)));
    tracker.tick();
    added.clear();
    Own(kIdx, kWorkload, kTask);  // new publication, same owner
    Show(kIdx, ViewOf(kFirstOwner, Missed(3, 0)));

    tracker.tick();

    ExpectOnlyAdded(kWorkload, kTask, 1);
}

TEST_F(TtMissTrackerTest, MissCountWrap)
{
    constexpr uint32_t kHalf = std::numeric_limits<int32_t>::max();
    Show(kIdx, ViewOf(kFirstOwner, Missed(kHalf, 0)));
    tracker.tick();
    Show(kIdx, ViewOf(kFirstOwner, Missed(kHalf, kHalf)));
    tracker.tick();
    added.clear();
    Show(kIdx, ViewOf(kFirstOwner, Missed(kHalf + 4u, kHalf)));  // sum = 2

    tracker.tick();

    ExpectOnlyAdded(kWorkload, kTask, 4);
}

TEST_F(TtMissTrackerTest, WorksWithoutASink)
{
    TtMissTracker no_sink(
        stats, owners, nullptr,
        [this](const std::string& line) { logs.push_back(line); });
    Show(kIdx, ViewOf(kFirstOwner, Missed(1, 0)));

    no_sink.tick();

    EXPECT_EQ(LinesWith({"TT counters:", "late=1"}).size(), 1u);
}

// ---- node log ----

TEST_F(TtMissTrackerTest, UnboundIsLoggedOncePerOwner)
{
    TtCounters c;
    c.unbound = 1;
    Show(kIdx, ViewOf(kFirstOwner, c));
    tracker.tick();
    c.unbound = 9;
    Show(kIdx, ViewOf(kFirstOwner, c));
    for (uint32_t i = 0; i < 2 * COUNTER_LOG_TICKS; ++i) tracker.tick();
    ASSERT_EQ(logs.size(), 1u);  // and no counter line
    EXPECT_EQ(LinesWith({"TT task unbound:", "idx=3", "task_hash=0xa1"}).size(),
              1u);

    Own(kIdx, kNewWorkload, kNewTask);
    Show(kIdx, ViewOf(kSecondOwner, c));
    tracker.tick();

    EXPECT_EQ(LinesWith({"TT task unbound:"}).size(), 2u);
}

TEST_F(TtMissTrackerTest, ReleasedAndOnTimeAloneGiveNoLine)
{
    TtCounters c;
    c.released = 7;
    c.on_time = 7;
    Show(kIdx, ViewOf(kFirstOwner, c));

    tracker.tick();

    EXPECT_TRUE(logs.empty());
}

TEST_F(TtMissTrackerTest, CounterLineHoldsIdentityAndSevenCounters)
{
    TtCounters c;
    c.released = 28;
    c.on_time = 2;
    c.late = 3;
    c.expired = 4;
    c.unjudged = 5;
    c.closed_by_update = 6;
    c.unbound = 8;
    Show(kIdx, ViewOf(kFirstOwner, c));

    tracker.tick();

    ASSERT_EQ(LinesWith({"TT counters:"}).size(), 1u);
    EXPECT_EQ(LinesWith({"TT counters:"})[0],
              "[TtMissReporter] TT counters: idx=3 workload_hash=0xa100 "
              "task_hash=0xa1 owner_epoch=1 released=28 on_time=2 late=3 "
              "expired=4 unjudged=5 closed_by_update=6 unbound=8");
}

TEST_F(TtMissTrackerTest, CounterLineIsRateLimitedAndNotLost)
{
    Show(kIdx, ViewOf(kFirstOwner, Missed(1, 0)));
    tracker.tick();
    ASSERT_EQ(LinesWith({"TT counters:"}).size(), 1u);
    TtCounters c = Missed(1, 0);
    c.unjudged = 4;
    Show(kIdx, ViewOf(kFirstOwner, c));

    for (uint32_t i = 1; i < COUNTER_LOG_TICKS; ++i) tracker.tick();
    EXPECT_EQ(LinesWith({"TT counters:"}).size(), 1u);
    tracker.tick();
    EXPECT_EQ(LinesWith({"TT counters:", "unjudged=4"}).size(), 1u);
    for (uint32_t i = 0; i < 2 * COUNTER_LOG_TICKS; ++i) tracker.tick();

    EXPECT_EQ(LinesWith({"TT counters:"}).size(), 2u);
}

TEST_F(TtMissTrackerTest, EachFindingCounterAloneGivesACounterLine)
{
    const struct {
        const char* text;
        uint32_t TtCounters::*counter;
    } cases[] = {
        {" late=1", &TtCounters::late},
        {" expired=1", &TtCounters::expired},
        {" unjudged=1", &TtCounters::unjudged},
        {" closed_by_update=1", &TtCounters::closed_by_update},
    };
    for (const auto& one : cases) {
        SCOPED_TRACE(one.text);
        logs.clear();
        TtMissTracker fresh(
            stats, owners, nullptr,
            [this](const std::string& line) { logs.push_back(line); });
        TtCounters c;
        c.*one.counter = 1;
        Show(kIdx, ViewOf(kFirstOwner, c));

        fresh.tick();

        EXPECT_EQ(logs.size(), 1u);
        EXPECT_EQ(LinesWith({"TT counters:", one.text}).size(), 1u);
    }
}

TEST_F(TtMissTrackerTest, CounterLineRateLimitContinuesForANewOwner)
{
    Show(kIdx, ViewOf(kFirstOwner, Missed(1, 0)));
    tracker.tick();
    ASSERT_EQ(LinesWith({"TT counters:", "owner_epoch=1"}).size(), 1u);
    Own(kIdx, kNewWorkload, kNewTask);
    Show(kIdx, ViewOf(kSecondOwner, Missed(0, 1)));

    for (uint32_t i = 1; i < COUNTER_LOG_TICKS; ++i) tracker.tick();
    EXPECT_EQ(LinesWith({"TT counters:"}).size(), 1u);
    tracker.tick();

    EXPECT_EQ(LinesWith({"TT counters:"}).size(), 2u);
    EXPECT_EQ(LinesWith({"TT counters:", "task_hash=0xb2", "owner_epoch=2",
                         "expired=1"})
                  .size(),
              1u);
}

TEST_F(TtMissTrackerTest, FinalLogHoldsAllCountersAndAddsNothing)
{
    // The tracker never saw the owner of kIdx, and an owner left kOtherIdx
    // after its last tick.
    Show(kIdx, ViewOf(kFirstOwner, Missed(2, 1)));
    Own(kOtherIdx, kWorkload, kNewTask);
    Own(kOtherIdx, kNewWorkload, kNewTask);
    TtTaskView view = ViewOf(kSecondOwner, TtCounters{});
    view.prev_epoch = kFirstOwner;
    view.prev = Missed(0, 6);
    Show(kOtherIdx, view);

    tracker.log_final(1234, 5);

    EXPECT_TRUE(added.empty());
    ASSERT_EQ(logs.size(), 3u);
    EXPECT_EQ(LinesWith({"idx=3", "workload_hash=0xa100", "late=2",
                         "expired=1"})
                  .size(),
              1u);
    EXPECT_EQ(LinesWith({"idx=5", "owner_epoch=1", "expired=6"}).size(), 1u);
    EXPECT_NE(logs.back().find("scans=1234 scan_overrun=5"),
              std::string::npos);
}

TEST_F(TtMissTrackerTest, FinalLogRepeatsNoOwnerThatIsAlreadyLogged)
{
    Own(kIdx, kNewWorkload, kNewTask);
    TtTaskView view = ViewOf(kSecondOwner, TtCounters{});
    view.prev_epoch = kFirstOwner;
    view.prev = Missed(1, 0);
    Show(kIdx, view);
    tracker.tick();
    logs.clear();

    tracker.log_final(1, 0);

    EXPECT_EQ(logs.size(), 1u);  // the scans line only
}

TEST_F(TtMissTrackerTest, FinalLogNamesASlotThatCannotBeRead)
{
    stats.task(kIdx).begin_write();

    tracker.log_final(1, 0);

    EXPECT_EQ(LinesWith({"idx=3", "not readable"}).size(), 1u);
}

// ---- thread ----

constexpr uint64_t kFastPeriodNs = 1000000;
constexpr uint64_t kLongPeriodNs = 60ULL * 1000000000ULL;
constexpr auto kWaitLimit = std::chrono::seconds(10);

bool WaitFor(const std::function<bool()>& pred)
{
    const auto end = std::chrono::steady_clock::now() + kWaitLimit;
    while (!pred()) {
        if (std::chrono::steady_clock::now() > end) return false;
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
    return true;
}

void NoLog(const std::string&) {}

TEST(TtMissReporterTest, ReporterTicksAndStopReturnsAtOnce)
{
    std::atomic<uint64_t> calls{0};
    TtMissReporter fast([&] { ++calls; }, kFastPeriodNs, NoLog);
    TtMissReporter slow([] {}, kLongPeriodNs, NoLog);
    ASSERT_TRUE(fast.start());
    ASSERT_TRUE(slow.start());
    EXPECT_TRUE(WaitFor([&] { return fast.ticks() >= 3 && slow.ticks() > 0; }));

    const auto t0 = std::chrono::steady_clock::now();
    slow.stop();
    slow.stop();  // safe twice
    fast.stop();
    const auto waited = std::chrono::steady_clock::now() - t0;

    EXPECT_LT(waited, kWaitLimit);  // far below the 60 s period
    EXPECT_EQ(slow.ticks(), 1u);
    EXPECT_EQ(calls.load(), fast.ticks());
}

TEST(TtMissReporterTest, ReporterRefusesANullTickAZeroPeriodAndASecondStart)
{
    std::vector<std::string> logs;
    auto sink = [&logs](const std::string& line) { logs.push_back(line); };
    TtMissReporter no_tick(nullptr, kFastPeriodNs, sink);
    TtMissReporter no_period([] {}, 0, sink);
    TtMissReporter ok([] {}, kFastPeriodNs, sink);

    EXPECT_FALSE(no_tick.start());
    EXPECT_FALSE(no_period.start());
    EXPECT_TRUE(ok.start());
    EXPECT_FALSE(ok.start());
    ok.stop();
    EXPECT_TRUE(ok.start());  // restartable after stop
    ok.stop();

    EXPECT_EQ(logs.size(), 3u);
}

TEST(TtMissReporterTest, DestructorStopsTheThread)
{
    std::atomic<uint64_t> calls{0};
    {
        TtMissReporter reporter([&] { ++calls; }, kFastPeriodNs, NoLog);
        ASSERT_TRUE(reporter.start());
        EXPECT_TRUE(WaitFor([&] { return calls.load() > 0; }));
    }
    const uint64_t at_destruction = calls.load();

    std::this_thread::sleep_for(std::chrono::milliseconds(5));

    EXPECT_EQ(calls.load(), at_destruction);
}

}  // namespace
