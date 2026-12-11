// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Feature 008 P1: edge cases of the pure /timpani_evt protocol that need a
// post split into its steps (reserve, publish, finish) or an end clock that
// fails. Deterministic; the main protocol tests are in
// test_timpani_evt_shm.cpp.

#include <gtest/gtest.h>

#include <cstdint>

#include "timpani_evt_test_util.h"

namespace {

using namespace evt_test;

constexpr uint32_t kIdx = 5;
constexpr char kName[] = "evt_edge";

uint32_t StateOf(const timpani_evt_rec& r)
{
    return timpani_evt_w_state(Ld(r.word));
}

// Reserves and publishes one Event at @t with the generation @gen that the
// poster read at step (b), as timpani_evt_shm_post does before finishing.
uint32_t ReserveAndPublish(timpani_evt_slot* sl, uint64_t gen, uint64_t t)
{
    uint32_t seq = 0;
    EXPECT_EQ(timpani_evt_shm_reserve(sl, &seq), 0);
    timpani_evt_shm_publish(sl, seq, gen, t, nullptr, 0);
    return seq;
}

TEST(EvtPostFinishTest, PostOfAnEarlierBindingIsRevokedAfterRebinding)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    const uint64_t old_gen = Ld(sl->gen);
    ASSERT_EQ(
        timpani_evt_shm_activate(o.shm.get(), kIdx, kDeadlineUs, 0, 2, kT0), 0);
    const uint32_t seq = ReserveAndPublish(sl, old_gen, kT0);
    timpani_evt_id id{};

    const int rc = timpani_evt_shm_post_finish(sl, seq, old_gen, &id);

    EXPECT_EQ(rc, TIMPANI_EVT_E_INACTIVE);
    EXPECT_EQ(StateOf(RecOf(sl, seq)), TIMPANI_EVT_ST_REVOKED);
    EXPECT_EQ(Ld(sl->cnt.revoked), 1u);
    EXPECT_EQ(Ld(sl->cnt.accepted), 0u);
}

TEST(EvtPostFinishTest, PostOfTheCurrentBindingIsAcceptedAndRaisesTheWord)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    const uint64_t gen = Ld(sl->gen);
    const uint32_t word = Ld(sl->counter);
    const uint32_t seq = ReserveAndPublish(sl, gen, kT0);
    timpani_evt_id id{};

    const int rc = timpani_evt_shm_post_finish(sl, seq, gen, &id);

    EXPECT_EQ(rc, 0);
    EXPECT_EQ(id.gen, gen);
    EXPECT_EQ(id.seq, seq);
    EXPECT_EQ(StateOf(RecOf(sl, seq)), TIMPANI_EVT_ST_QUEUED);
    EXPECT_EQ(Ld(sl->cnt.accepted), 1u);
    EXPECT_NE(Ld(sl->counter), word);
}

TEST(EvtPostFinishTest, PostPublishedBeforeTheSweepStaysAnAcceptedEvent)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    const uint64_t gen = Ld(sl->gen);
    const uint32_t seq = ReserveAndPublish(sl, gen, kT0);
    ASSERT_EQ(timpani_evt_shm_deactivate(o.shm.get(), kIdx,
                                         TIMPANI_EVT_KEEP_RUNNING, kT0),
              0);

    const int rc = timpani_evt_shm_post_finish(sl, seq, gen, nullptr);

    EXPECT_EQ(rc, 0);
    EXPECT_EQ(StateOf(RecOf(sl, seq)), TIMPANI_EVT_ST_CANCELLED);
    EXPECT_EQ(Ld(sl->cnt.accepted), 1u);
    EXPECT_EQ(Ld(sl->cnt.cancelled), 1u);
}

TEST(EvtTakeWordTest, PostAfterAnEmptyTakeChangesTheReturnedWakeWord)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    uint32_t word = 0;
    timpani_evt_job job{};
    timpani_evt_event ev{};
    ASSERT_EQ(timpani_evt_shm_take(sl, kT0, &word, &job, &ev),
              TIMPANI_EVT_TAKE_EMPTY);

    ASSERT_EQ(timpani_evt_shm_post(sl, kT0, kT0, nullptr, 0, nullptr), 0);

    // The futex wait compares against @word: it must not sleep now.
    EXPECT_NE(Ld(sl->counter), word);
}

TEST(EvtEndClockTest, FailedEndClockCountsALateJobButKeepsTheResponseMax)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    timpani_evt_job job{};
    timpani_evt_event ev{};
    uint32_t word = 0;
    ASSERT_EQ(timpani_evt_shm_post(sl, kT0, kT0, nullptr, 0, nullptr), 0);
    ASSERT_EQ(timpani_evt_shm_take(sl, kT0, &word, &job, &ev),
              TIMPANI_EVT_TAKE_OK);
    FakeClock clock{TIMPANI_EVT_CLOCK_FAILED};

    const int rc = timpani_evt_shm_end(sl, &job, TIMPANI_EVT_COMPLETED,
                                       FakeClock::Read, &clock);

    EXPECT_EQ(rc, 0);
    EXPECT_EQ(Ld(sl->cnt.missed), 1u);
    EXPECT_EQ(Ld(sl->cnt.completed), 1u);
    EXPECT_EQ(Ld(sl->resp_max_ns), 0u);
}

}  // namespace
