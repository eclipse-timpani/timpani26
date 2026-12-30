// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Feature 013 P1: end write of a client thread against the scan of the TT
// deadline source (LLD-013 §3.4, §11). A shared atomic stands in for
// CLOCK_TAI, so only the thread interleaving varies. It raises confidence in
// the protocol; it does not prove the barriers on a target.

#include <gtest/gtest.h>

#include <atomic>
#include <chrono>
#include <cstdint>
#include <thread>

#include "tt_monitor_test_util.h"

namespace {

using timpani::node::ScanTime;
using timpani::node::TtCounters;
using timpani::node::TtDeadlineSource;
using timpani::node::TtTaskView;
using namespace tt_test;

constexpr uint32_t kIdx = 0;
constexpr uint32_t kGen = 2;
constexpr uint32_t kJobs = 4000;
constexpr uint64_t kD = 1000;
constexpr uint32_t kSpinSpread = 64;  // delays of 0..63 spins on both sides
constexpr uint32_t kLongSpin = 4096;  // end long after the deadline: expiry
constexpr uint32_t kLongEvery = 8;
constexpr uint32_t kSpinMix = 7;      // so that the two delays do not go along
constexpr uint32_t kBusySpread = 4096;  // longest BUSY time: several scans
constexpr uint32_t kBusyMix = 509;      // odd: every delay below the spread
constexpr auto kTimeLimit = std::chrono::seconds(60);  // only when it hangs

void Spin(uint32_t count)
{
    for (volatile uint32_t i = 0; i < count; i = i + 1) {
    }
}

/// The three threads share this; the clock only moves forward.
struct Race {
    std::atomic<uint64_t> clock{ttjob_test::kT0};
    std::atomic<uint32_t> released{0};  // newest Job the client may take
    std::atomic<uint32_t> taken{0};     // newest Job the client has started
    std::atomic<uint32_t> ended{0};     // newest Job with a complete end write
    std::atomic<uint64_t> t_end{0};     // of the Job in ended
    std::atomic<bool> stop{false};

    // Clock callback of the end write. It returns late, so that scans after
    // the deadline meet a BUSY record with an end that is on time.
    static uint64_t ReadClock(void* ctx)
    {
        auto* race = static_cast<Race*>(ctx);
        const uint64_t t = race->clock.load();
        race->t_end.store(t);
        Spin(race->taken.load() * kBusyMix % kBusySpread);
        return t;
    }
};

void RunClient(Race* race, timpani_ttjob_shm* shm,
               const timpani_ttjob_bind* mine)
{
    for (uint32_t job = 1; job <= kJobs; ++job) {
        while (race->released.load() < job) {
            if (race->stop.load()) return;
            std::this_thread::yield();
        }
        race->taken.store(job);
        Spin(job * kSpinMix % kSpinSpread);
        if (job % kLongEvery == 0) Spin(kLongSpin);
        timpani_ttjob_shm_write_end(shm, kIdx, {kGen, job}, mine,
                                    Race::ReadClock, race);
        race->ended.store(job);
    }
}

void RunMonitor(Race* race, TtDeadlineSource* source)
{
    while (!race->stop.load()) {
        const uint64_t now = race->clock.load();
        timpani_ttjob_full_barrier();
        source->scan(ScanTime{now, now});
    }
}

uint32_t Verdicts(const TtCounters& c)
{
    return c.on_time + c.late + c.expired + c.unjudged;
}

/// Waits until the end of @job is written and its verdict is published.
bool WaitForVerdict(const Race& race, const Fixture& f, uint32_t job,
                    std::chrono::steady_clock::time_point limit,
                    TtCounters* out)
{
    while (std::chrono::steady_clock::now() < limit) {
        TtTaskView view;
        if (race.ended.load() == job && f.stats->task(kIdx).read(&view) &&
            Verdicts(view.counters) >= job) {
            *out = view.counters;
            return true;
        }
        std::this_thread::yield();
    }
    return false;
}

/// One Job: release, then the clock passes its deadline while the client
/// writes the end. Checks the verdict against the recorded t_end.
void RunJob(Race& race, Fixture& f, uint32_t job,
            std::chrono::steady_clock::time_point limit, TtCounters* total)
{
    const uint64_t t_dl = race.clock.load() + kD;
    f.Release(kIdx, kGen, job, t_dl);
    race.released.store(job);
    // Both sides start together, so the deadline falls around the end write.
    while (race.taken.load() < job) std::this_thread::yield();
    Spin(job % kSpinSpread);
    race.clock.store(t_dl);
    race.clock.store(t_dl + 1);

    TtCounters now;
    ASSERT_TRUE(WaitForVerdict(race, f, job, limit, &now)) << job;
    ASSERT_EQ(Verdicts(now), job);  // exactly one verdict for each Job
    if (race.t_end.load() <= t_dl) {
        ASSERT_EQ(now.missed(), total->missed()) << job;
    } else {
        ASSERT_EQ(now.on_time, total->on_time) << job;
    }
    *total = now;
}

TEST(TtScanRaceTest, OnTimeEndIsNeverExpired)
{
    // Arrange
    Fixture f;
    TtDeadlineSource source(*f.log, *f.owners, f.jobs.shm.get(), *f.stats);
    f.Publish(kGen, ImageWith(kIdx, Owned(kWorkloadA, kTask1)));
    timpani_ttjob_bind mine{};
    ASSERT_EQ(timpani_ttjob_shm_bind(f.jobs.shm.get(), kIdx, {kGen, 0}, &mine),
              1);
    source.scan(ScanTime{ttjob_test::kT0, ttjob_test::kT0});  // sees the owner
    Race race;
    std::thread client(RunClient, &race, f.jobs.shm.get(), &mine);
    std::thread monitor(RunMonitor, &race, &source);
    const auto limit = std::chrono::steady_clock::now() + kTimeLimit;

    // Act + Assert for each Job
    TtCounters total;
    for (uint32_t job = 1; job <= kJobs && !HasFatalFailure(); ++job)
        RunJob(race, f, job, limit, &total);
    race.stop.store(true);
    client.join();
    monitor.join();

    // Assert
    EXPECT_EQ(Verdicts(total), kJobs);
    EXPECT_EQ(total.unbound + total.closed_by_update, 0u);
    RecordProperty("on_time", static_cast<int>(total.on_time));
    RecordProperty("late", static_cast<int>(total.late));
    RecordProperty("expired", static_cast<int>(total.expired));
    RecordProperty("unjudged", static_cast<int>(total.unjudged));
}

}  // namespace
