// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Feature 008 P1: races of the pure /timpani_evt protocol between real
// threads on an object in host memory. Each test loops and asserts an
// invariant, so a lost or doubled count shows up as a failure.

#include <gtest/gtest.h>

#include <atomic>
#include <cstdint>
#include <cstring>
#include <thread>

#include "timpani_evt_test_util.h"

namespace {

using namespace evt_test;

constexpr uint32_t kIdx = 0;
constexpr char kName[] = "evt_race";
constexpr int kMarkRounds = 2000;
constexpr int kDeactivateRounds = 3000;
constexpr int kMarkCloseRounds = 3000;
constexpr uint32_t kWakeWordEvents = 1000000;
constexpr int kTakeCloseRounds = 3000;
constexpr uint32_t kExchangeEvents = 5000;

// Spins until @go is set so that both threads start the race together.
void AwaitStart(const std::atomic<bool>& go)
{
    while (!go.load()) std::this_thread::yield();
}

uint64_t ClosedTotal(const timpani_evt_slot* sl)
{
    return Ld(sl->cnt.completed) + Ld(sl->cnt.discarded) +
           Ld(sl->cnt.cancelled) + Ld(sl->cnt.abandoned);
}

// One round: a taken Job whose end (late) races with a monitor mark.
void RunMarkVersusEnd(uint64_t t_end, uint64_t* missed, bool* flag, int* end_rc)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    timpani_evt_job job{};
    timpani_evt_event ev{};
    uint32_t word = 0;
    std::atomic<bool> go{false};
    ASSERT_EQ(timpani_evt_shm_post(sl, kT0, kT0, nullptr, 0, nullptr), 0);
    ASSERT_EQ(timpani_evt_shm_take(sl, kT0, &word, &job, &ev),
              TIMPANI_EVT_TAKE_OK);

    std::thread monitor([&] {
        AwaitStart(go);
        timpani_evt_shm_mark_missed(sl, 0, kT0 + kDeadlineNs + 1);
    });
    std::thread worker([&] {
        FakeClock clock{t_end};
        AwaitStart(go);
        *end_rc = timpani_evt_shm_end(sl, &job, TIMPANI_EVT_COMPLETED,
                                      FakeClock::Read, &clock);
    });
    go.store(true);
    monitor.join();
    worker.join();

    *missed = Ld(sl->cnt.missed);
    *flag = timpani_evt_w_missed(Ld(sl->ring[0].word));
}

TEST(EvtRaceTest, MonitorMarkAndLateEndCountExactlyOneMiss)
{
    for (int round = 0; round < kMarkRounds; ++round) {
        uint64_t missed = 0;
        bool flag = false;
        int end_rc = -100;

        RunMarkVersusEnd(kT0 + kDeadlineNs + 2, &missed, &flag, &end_rc);

        ASSERT_EQ(end_rc, 0) << "round " << round;
        ASSERT_EQ(missed, 1u) << "round " << round;
        ASSERT_TRUE(flag) << "round " << round;
    }
}

TEST(EvtRaceTest, MonitorMarkAndOnTimeEndAgreeOnTheMissFlag)
{
    for (int round = 0; round < kMarkRounds; ++round) {
        uint64_t missed = 0;
        bool flag = false;
        int end_rc = -100;

        RunMarkVersusEnd(kT0 + kDeadlineNs, &missed, &flag, &end_rc);

        // Either the end won (no miss) or the mark won (one miss); never
        // a count without the flag or the flag without a count.
        ASSERT_EQ(end_rc, 0) << "round " << round;
        ASSERT_LE(missed, 1u) << "round " << round;
        ASSERT_EQ(missed == 1u, flag) << "round " << round;
    }
}

// One round: the worker drains a full queue while a deactivation closes
// it. Each Event is either started (then completed) or cancelled, never
// both. Returns completed + cancelled.
uint64_t RunTakeVersusClose()
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    std::atomic<bool> go{false};
    for (uint32_t i = 0; i < TIMPANI_EVT_QDEPTH; ++i)
        timpani_evt_shm_post(sl, kT0 + i, kT0 + i, nullptr, 0, nullptr);

    std::thread worker([&] {
        AwaitStart(go);
        for (;;) {
            timpani_evt_job job{};
            timpani_evt_event ev{};
            uint32_t word = 0;
            if (timpani_evt_shm_take(sl, kT0, &word, &job, &ev) !=
                TIMPANI_EVT_TAKE_OK)
                return;
            FakeClock clock{kT0};
            timpani_evt_shm_end(sl, &job, TIMPANI_EVT_COMPLETED,
                                FakeClock::Read, &clock);
        }
    });
    std::thread closer([&] {
        AwaitStart(go);
        timpani_evt_shm_deactivate(o.shm.get(), kIdx, TIMPANI_EVT_KEEP_RUNNING,
                                   kT0);
    });
    go.store(true);
    worker.join();
    closer.join();
    // The sweep closed every record the worker did not start.
    return Ld(sl->cnt.completed) + Ld(sl->cnt.cancelled);
}

TEST(EvtRaceTest, TakeRacingWithCloseStartsOrCancelsEachEventOnce)
{
    for (int round = 0; round < kTakeCloseRounds; ++round)
        ASSERT_EQ(RunTakeVersusClose(), (uint64_t)TIMPANI_EVT_QDEPTH)
            << "round " << round;
}

struct RaceTally {
    std::atomic<uint64_t> post_ok{0};
    std::atomic<uint64_t> t_next{kT0};  // arrivals never go back in time
    std::atomic<bool> stop{false};
};

// Posts in a tight loop until @round_stop, so a deactivation always finds a
// post in flight. @posted is raised after every attempt.
void PosterLoop(timpani_evt_slot* sl, RaceTally* tally,
                const std::atomic<bool>& round_stop,
                std::atomic<uint32_t>* posted)
{
    while (!round_stop.load()) {
        const uint64_t t = tally->t_next.fetch_add(1);
        if (timpani_evt_shm_post(sl, t, t, nullptr, 0, nullptr) == 0)
            tally->post_ok.fetch_add(1);
        posted->fetch_add(1);
    }
}

void WorkerLoop(timpani_evt_slot* sl, RaceTally* tally,
                const std::atomic<bool>& go, uint64_t now)
{
    AwaitStart(go);
    while (!tally->stop.load()) {
        timpani_evt_job job{};
        timpani_evt_event ev{};
        uint32_t word = 0;
        if (timpani_evt_shm_take(sl, now, &word, &job, &ev) !=
            TIMPANI_EVT_TAKE_OK) {
            std::this_thread::yield();
            continue;
        }
        FakeClock clock{now};
        timpani_evt_shm_end(sl, &job, TIMPANI_EVT_COMPLETED, FakeClock::Read,
                            &clock);
    }
}

uint32_t QueuedRecords(timpani_evt_slot* sl)
{
    uint32_t n = 0;
    for (uint32_t i = 0; i < TIMPANI_EVT_QDEPTH; ++i)
        if (timpani_evt_w_state(Ld(sl->ring[i].word)) == TIMPANI_EVT_ST_QUEUED)
            ++n;
    return n;
}

// I1: every accepted Event is closed exactly once (completed, discarded,
// cancelled or abandoned), and every post that returned 0 is accepted.
// After a deactivation that raced with a post, no QUEUED record may stay
// in the inactive slot: the sweep closed it or the post revoked it.
TEST(EvtRaceTest, PostRacingWithDeactivationLeavesNoUnclosedEvent)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    RaceTally tally;
    std::atomic<bool> go{false};
    std::thread worker(WorkerLoop, sl, &tally, std::cref(go), kT0);
    int left_queued_rounds = 0;

    go.store(true);
    for (int round = 0; round < kDeactivateRounds; ++round) {
        std::atomic<bool> round_stop{false};
        std::atomic<uint32_t> posted{0};
        std::thread poster(PosterLoop, sl, &tally, std::cref(round_stop),
                           &posted);
        while (posted.load() == 0) std::this_thread::yield();
        timpani_evt_shm_deactivate(o.shm.get(), kIdx, TIMPANI_EVT_KEEP_RUNNING,
                                   kT0);
        round_stop.store(true);
        poster.join();
        if (QueuedRecords(sl) != 0) ++left_queued_rounds;
        // A new binding abandons a Job the worker may still hold.
        timpani_evt_shm_activate(o.shm.get(), kIdx, kDeadlineUs, 0,
                                 (uint32_t)round + 2, kT0);
    }
    ASSERT_EQ(timpani_evt_shm_deactivate(o.shm.get(), kIdx,
                                         TIMPANI_EVT_ABANDON_RUNNING, kT0),
              0);
    tally.stop.store(true);
    worker.join();

    EXPECT_EQ(left_queued_rounds, 0);
    EXPECT_EQ(tally.post_ok.load(), Ld(sl->cnt.accepted));
    EXPECT_EQ(ClosedTotal(sl), Ld(sl->cnt.accepted));
    EXPECT_EQ(
        Ld(sl->cnt.arrivals),
        Ld(sl->cnt.accepted) + Ld(sl->cnt.overflow) + Ld(sl->cnt.revoked));
    EXPECT_EQ(Ld(sl->cnt.missed), 0u);
}

// One round: a monitor marks every queued (late) record while an
// abandoning deactivation closes them. Returns the number of records left
// live; the counters must still balance.
uint32_t RunMarkVersusClose(uint64_t* closed, uint64_t* accepted,
                            uint64_t* missed, uint32_t* flags)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    const uint64_t late = kT0 + TIMPANI_EVT_QDEPTH + kDeadlineNs + 1;
    std::atomic<bool> go{false};
    for (uint32_t i = 0; i < TIMPANI_EVT_QDEPTH; ++i)
        timpani_evt_shm_post(sl, kT0 + i, kT0 + i, nullptr, 0, nullptr);

    std::thread monitor([&] {
        AwaitStart(go);
        for (uint32_t i = 0; i < TIMPANI_EVT_QDEPTH; ++i)
            timpani_evt_shm_mark_missed(sl, i, late);
    });
    std::thread closer([&] {
        AwaitStart(go);
        timpani_evt_shm_deactivate(o.shm.get(), kIdx,
                                   TIMPANI_EVT_ABANDON_RUNNING, late);
    });
    go.store(true);
    monitor.join();
    closer.join();

    *closed = ClosedTotal(sl);
    *accepted = Ld(sl->cnt.accepted);
    *missed = Ld(sl->cnt.missed);
    *flags = 0;
    uint32_t live = 0;
    for (uint32_t i = 0; i < TIMPANI_EVT_QDEPTH; ++i) {
        const uint64_t w = Ld(sl->ring[i].word);
        if (timpani_evt_st_live(timpani_evt_w_state(w))) ++live;
        if (timpani_evt_w_missed(w)) ++*flags;
    }
    return live;
}

TEST(EvtRaceTest, MonitorMarkRacingWithAbandonClosesEveryEventOnce)
{
    for (int round = 0; round < kMarkCloseRounds; ++round) {
        uint64_t closed = 0, accepted = 0, missed = 0;
        uint32_t flags = 0;

        const uint32_t live =
            RunMarkVersusClose(&closed, &accepted, &missed, &flags);

        ASSERT_EQ(live, 0u) << "round " << round;
        ASSERT_EQ(closed, accepted) << "round " << round;
        ASSERT_EQ(accepted, (uint64_t)TIMPANI_EVT_QDEPTH) << "round " << round;
        // Every record was late: each carries one mark, counted once.
        ASSERT_EQ(flags, TIMPANI_EVT_QDEPTH) << "round " << round;
        ASSERT_EQ(missed, (uint64_t)flags) << "round " << round;
    }
}

// Lock-step exchange: the poster posts Event n only after the worker took
// Event n - 1, so only that post changes the wake word. Whenever a take
// returns EMPTY while Event n is already queued, the returned word must
// differ from the counter once that post has finished; otherwise the futex
// wait would sleep on a post the scan missed (lost wake-up).
struct WakeWordTally {
    std::atomic<uint32_t> posted{0};  // posts that have returned
    std::atomic<uint32_t> taken{0};
    uint32_t lost = 0;
};

void WakeWordWorker(timpani_evt_slot* sl, WakeWordTally* tally)
{
    while (tally->taken.load() < kWakeWordEvents) {
        const uint32_t n = tally->taken.load();
        timpani_evt_job job{};
        timpani_evt_event ev{};
        uint32_t word = 0;
        if (timpani_evt_shm_take(sl, kT0, &word, &job, &ev) ==
            TIMPANI_EVT_TAKE_OK) {
            FakeClock clock{kT0};
            timpani_evt_shm_end(sl, &job, TIMPANI_EVT_COMPLETED,
                                FakeClock::Read, &clock);
            tally->taken.fetch_add(1);
            continue;
        }
        if (timpani_evt_w_state(Ld(RecOf(sl, n).word)) != TIMPANI_EVT_ST_QUEUED)
            continue;
        while (tally->posted.load() <= n) std::this_thread::yield();
        if (Ld(sl->counter) == word) ++tally->lost;
    }
}

TEST(EvtRaceTest, EmptyTakeNeverReturnsAWakeWordThatHidesAPost)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    WakeWordTally tally;
    std::thread worker(WakeWordWorker, sl, &tally);

    for (uint32_t n = 0; n < kWakeWordEvents; ++n) {
        while (tally.taken.load() < n) std::this_thread::yield();
        ASSERT_EQ(timpani_evt_shm_post(sl, kT0, kT0, nullptr, 0, nullptr), 0);
        tally.posted.fetch_add(1);
    }
    worker.join();

    EXPECT_EQ(tally.lost, 0u);
    EXPECT_EQ(Ld(sl->cnt.completed), (uint64_t)kWakeWordEvents);
}

void ExchangePoster(timpani_evt_slot* sl, const std::atomic<bool>& go,
                    uint64_t* full_retries)
{
    AwaitStart(go);
    for (uint32_t n = 0; n < kExchangeEvents; ++n) {
        const uint64_t t = kT0 + n;
        int rc;
        while ((rc = timpani_evt_shm_post(sl, t, t, &n, sizeof n, nullptr)) ==
               TIMPANI_EVT_E_FULL) {
            ++*full_retries;
            std::this_thread::yield();
        }
        ASSERT_EQ(rc, 0) << "event " << n;
    }
}

void ExchangeWorker(timpani_evt_slot* sl, const std::atomic<bool>& go,
                    uint32_t* received, uint32_t* out_of_order)
{
    AwaitStart(go);
    while (*received < kExchangeEvents) {
        timpani_evt_job job{};
        timpani_evt_event ev{};
        uint32_t word = 0;
        if (timpani_evt_shm_take(sl, kT0, &word, &job, &ev) !=
            TIMPANI_EVT_TAKE_OK) {
            std::this_thread::yield();
            continue;
        }
        uint32_t n = 0;
        std::memcpy(&n, ev.payload, sizeof n);
        if (n != *received) ++*out_of_order;
        ++*received;
        FakeClock clock{kT0 + n};
        ASSERT_EQ(timpani_evt_shm_end(sl, &job, TIMPANI_EVT_COMPLETED,
                                      FakeClock::Read, &clock),
                  0);
    }
}

TEST(EvtRaceTest, PosterAndWorkerExchangeThousandsWithoutLossOrDuplicate)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    std::atomic<bool> go{false};
    uint64_t full_retries = 0;
    uint32_t received = 0;
    uint32_t out_of_order = 0;

    std::thread poster(ExchangePoster, sl, std::cref(go), &full_retries);
    std::thread worker(ExchangeWorker, sl, std::cref(go), &received,
                       &out_of_order);
    go.store(true);
    poster.join();
    worker.join();

    EXPECT_EQ(received, kExchangeEvents);
    EXPECT_EQ(out_of_order, 0u);
    EXPECT_EQ(Ld(sl->cnt.accepted), (uint64_t)kExchangeEvents);
    EXPECT_EQ(Ld(sl->cnt.completed), (uint64_t)kExchangeEvents);
    EXPECT_EQ(Ld(sl->cnt.overflow), full_retries);
    EXPECT_EQ(Ld(sl->head), Ld(sl->tail));
}

}  // namespace
