// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Feature 013 P1: races of the TT completion record between real threads on
// an object in host memory. Each test asserts an invariant that holds in
// every interleaving. A pass raises confidence only: the two full barriers
// of LLD-013 3.4 need a code review for each target architecture.

#include <gtest/gtest.h>

#include <atomic>
#include <cstdint>
#include <thread>

#include "timpani_ttjob_test_util.h"

namespace {

using namespace ttjob_test;

constexpr uint32_t kIdx = 0;
constexpr uint32_t kGen = 4;

// ---- one writer, one reader ----

constexpr uint32_t kReadRounds = 200000;
// Longer than one lap of the ring: most replaced records have the generation
// of the old one, so only the second word load can tell the two apart.
constexpr uint32_t kJobsPerGeneration = 3 * TIMPANI_TTJOB_RING_DEPTH;

// Generation and end time follow from the counter, so a mixed record shows.
timpani_ttjob_id JobOf(uint32_t counter)
{
    return {kGen + 2 * (counter / kJobsPerGeneration), counter};
}

uint64_t EndTimeOf(uint32_t counter) { return kT0 + 1000ULL * counter; }

void WriteEnd(timpani_ttjob_slot* sl, uint32_t counter)
{
    timpani_ttjob_shm_end_begin(sl, counter);
    timpani_ttjob_shm_end_finish(sl, JobOf(counter), EndTimeOf(counter));
}

struct ReadTally {
    uint32_t mixed = 0;  // VALID with the end time of another Job
    uint32_t lost = 0;   // a finished Job that reads as NO_END
};

// Reads the oldest record of the ring, which the writer replaces next.
ReadTally ReadOldest(const timpani_ttjob_slot* sl,
                     const std::atomic<uint32_t>& written)
{
    ReadTally tally;
    for (uint32_t round = 0; round < kReadRounds; ++round) {
        const uint32_t c = written.load() - TIMPANI_TTJOB_RING_MASK;
        uint64_t t_end = 0;
        const timpani_ttjob_end end =
            timpani_ttjob_shm_read_end(sl, JobOf(c), &t_end);
        if (end == TIMPANI_TTJOB_VALID && t_end != EndTimeOf(c)) ++tally.mixed;
        // IN_PROGRESS is no verdict and is allowed here: the next Job at this
        // ring position can store its generation between the second word
        // load and the second generation load. The next read settles it.
        if (end == TIMPANI_TTJOB_NO_END) ++tally.lost;
    }
    return tally;
}

TEST(TtJobRaceTest, ReaderNeverSeesAMixedRecord)
{
    Object o;
    timpani_ttjob_slot* sl = o.Slot(kIdx);
    std::atomic<uint32_t> written{0};
    std::atomic<bool> stop{false};
    for (uint32_t c = 0; c < TIMPANI_TTJOB_RING_DEPTH; ++c) WriteEnd(sl, c);
    written.store(TIMPANI_TTJOB_RING_MASK);

    // The writer runs until the reader is done, so the two always overlap.
    std::thread writer([&] {
        while (!stop.load()) {
            const uint32_t c = written.load() + 1;
            WriteEnd(sl, c);
            written.store(c);
        }
    });
    const ReadTally tally = ReadOldest(sl, written);
    stop.store(true);
    writer.join();

    EXPECT_EQ(tally.mixed, 0u);
    EXPECT_EQ(tally.lost, 0u);
    uint64_t t_end = 0;
    const uint32_t last = written.load();
    EXPECT_EQ(timpani_ttjob_shm_read_end(sl, JobOf(last), &t_end),
              TIMPANI_TTJOB_VALID);
    EXPECT_EQ(t_end, EndTimeOf(last));
}

// ---- end write against the deadline check ----

constexpr uint32_t kEndRounds = 20000;
constexpr uint32_t kDelaySteps = 64;  // moves the end write around t_dl
constexpr uint64_t kTicksToDeadline = 8;

uint64_t ReadSharedClock(void* ctx)
{
    return static_cast<std::atomic<uint64_t>*>(ctx)->load();
}

struct EndRace {
    Object object;
    timpani_ttjob_bind bind{};
    std::atomic<uint64_t> clock{kT0};
    std::atomic<uint32_t> started{0};  // last Job that the library may end
    std::atomic<uint32_t> refused{0};
};

void EndEveryJob(EndRace* race)
{
    for (uint32_t c = 1; c <= kEndRounds; ++c) {
        while (race->started.load() < c) std::this_thread::yield();
        for (uint32_t i = 0; i < c % kDelaySteps; ++i) (void)race->clock.load();
        if (timpani_ttjob_shm_write_end(race->object.shm.get(), kIdx,
                                        {kGen, c}, &race->bind,
                                        ReadSharedClock, &race->clock) != 1)
            race->refused.fetch_add(1);
    }
}

// The monitor side for one Job: clock, full barrier, end read, until the end
// is there. Returns true when a read saw no end after the deadline. A refused
// end write stops the loop, so that a broken guard fails and does not hang.
bool WatchJob(EndRace* race, uint32_t counter, uint64_t t_dl, uint64_t* t_end)
{
    bool seen_expired = false;
    while (race->refused.load() == 0) {
        race->clock.fetch_add(1);
        const uint64_t now = race->clock.load();
        timpani_ttjob_full_barrier();
        const timpani_ttjob_end end = timpani_ttjob_shm_read_end(
            race->object.Slot(kIdx), {kGen, counter}, t_end);
        if (end == TIMPANI_TTJOB_VALID) return seen_expired;
        if (end == TIMPANI_TTJOB_NO_END && now > t_dl) seen_expired = true;
    }
    return seen_expired;
}

TEST(TtJobRaceTest, EndStampedOnTimeIsNeverReadAsNoEndAfterTheDeadline)
{
    EndRace race;
    ASSERT_EQ(timpani_ttjob_shm_bind(race.object.shm.get(), kIdx, {kGen, 0},
                                     &race.bind),
              1);
    std::thread library(EndEveryJob, &race);
    uint32_t false_expiries = 0;

    for (uint32_t c = 1; c <= kEndRounds; ++c) {
        const uint64_t t_dl = race.clock.load() + kTicksToDeadline;
        uint64_t t_end = 0;
        race.started.store(c);
        const bool seen_expired = WatchJob(&race, c, t_dl, &t_end);
        if (seen_expired && t_end <= t_dl) ++false_expiries;
    }
    library.join();

    EXPECT_EQ(false_expiries, 0u);
    EXPECT_EQ(race.refused.load(), 0u);
}

// ---- end write of the newest Job against the end read ----

constexpr uint32_t kNewestJobs = 300000;

// A new generation in every lap, so the record that a Job replaces always has
// an older one: DONE before tt_gen reads as the end of an older Job.
timpani_ttjob_id LapJobOf(uint32_t counter)
{
    return {kGen + 2 * (counter / TIMPANI_TTJOB_RING_DEPTH), counter};
}

struct NewestTally {
    uint32_t mixed = 0;  // VALID with the end time of another Job
    uint32_t lost = 0;   // no end after BUSY of the same Job was visible
};

// Reads one Job again and again until its end is there. @begun is the last Job
// whose BUSY store is done. The writer waits for the reader before the next
// Job, so OVERWRITTEN is wrong here as well.
void WatchNewest(const timpani_ttjob_slot* sl, uint32_t counter,
                 const std::atomic<uint32_t>& begun, NewestTally* tally)
{
    for (;;) {
        const bool is_begun = begun.load() >= counter;
        uint64_t t_end = 0;
        const timpani_ttjob_end end =
            timpani_ttjob_shm_read_end(sl, LapJobOf(counter), &t_end);
        if (end == TIMPANI_TTJOB_VALID) {
            if (t_end != EndTimeOf(counter)) ++tally->mixed;
            return;
        }
        if (end == TIMPANI_TTJOB_OVERWRITTEN ||
            (end == TIMPANI_TTJOB_NO_END && is_begun)) {
            ++tally->lost;
            return;
        }
    }
}

TEST(TtJobRaceTest, JobThatBeganItsEndWriteNeverReadsAsNoEnd)
{
    Object o;
    timpani_ttjob_slot* sl = o.Slot(kIdx);
    std::atomic<uint32_t> begun{0};
    std::atomic<uint32_t> watched{0};  // the Job that the reader looks at
    std::thread writer([&] {
        for (uint32_t c = 1; c <= kNewestJobs; ++c) {
            while (watched.load() < c) std::this_thread::yield();
            timpani_ttjob_shm_end_begin(sl, c);
            begun.store(c);
            for (uint32_t i = 0; i < c % kDelaySteps; ++i) (void)begun.load();
            timpani_ttjob_shm_end_finish(sl, LapJobOf(c), EndTimeOf(c));
        }
    });

    NewestTally tally;
    for (uint32_t c = 1; c <= kNewestJobs; ++c) {
        watched.store(c);
        WatchNewest(sl, c, begun, &tally);
    }
    writer.join();

    EXPECT_EQ(tally.lost, 0u);
    EXPECT_EQ(tally.mixed, 0u);
}

// ---- format against a client that kept its mapping ----

constexpr uint32_t kFormatRuns = 20000;

struct FormatTally {
    uint32_t cleared = 0;  // times the reader found the slot cleared
    uint32_t stale = 0;    // valid magic with the instance_id of an older run
};

// Run n formats with instance_id n, then binds slot kIdx (word n). @bound is
// the last run that has bound. A slot that reads 0 after that load was cleared
// by run bound + 1 or a later one. That run has set the magic to 0 before, so
// the next valid magic comes with its instance_id or a newer one.
FormatTally WatchFormat(const timpani_ttjob_shm* shm,
                        const std::atomic<uint32_t>& bound)
{
    FormatTally tally;
    for (;;) {
        const uint32_t before = bound.load();
        if (before == kFormatRuns) return tally;
        if (timpani_ttjob_ld64(&shm->slots[kIdx].bind_word) != 0) continue;
        while (timpani_ttjob_ld32(&shm->hdr.magic) != TIMPANI_TTJOB_SHM_MAGIC) {
        }
        ++tally.cleared;
        if (timpani_ttjob_ld64(&shm->hdr.instance_id) <= before) ++tally.stale;
    }
}

// Format without a deactivate before it: a daemon that was killed leaves the
// magic valid.
TEST(TtJobRaceTest, ValidMagicAfterAClearedSlotHasTheNewInstance)
{
    Object o;
    timpani_ttjob_shm* shm = o.shm.get();
    std::atomic<uint32_t> bound{0};
    timpani_ttjob_shm_format(shm, 1);
    timpani_ttjob_st64(&o.Slot(kIdx)->bind_word, 1);
    bound.store(1);
    std::thread daemon([&] {
        for (uint32_t run = 2; run <= kFormatRuns; ++run) {
            timpani_ttjob_shm_format(shm, run);
            timpani_ttjob_st64(&o.Slot(kIdx)->bind_word, run);
            bound.store(run);
        }
    });
    const FormatTally tally = WatchFormat(shm, bound);
    daemon.join();

    EXPECT_GT(tally.cleared, 0u);
    EXPECT_EQ(tally.stale, 0u);
}

}  // namespace
