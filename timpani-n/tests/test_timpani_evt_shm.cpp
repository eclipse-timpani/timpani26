// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Feature 008 P1: /timpani_evt layout and the pure Event protocol
// (post, take, end, deadline mark, activation and deactivation), run on an
// object in host memory. Deterministic; the race tests are in
// test_timpani_evt_race.cpp.

#include <gtest/gtest.h>

#include <cstddef>
#include <cstdint>
#include <cstring>

#include "timpani_evt_test_util.h"

namespace {

using namespace evt_test;

constexpr uint32_t kIdx = 3;
constexpr char kName[] = "evt_worker";

uint32_t StateOf(const timpani_evt_rec& r)
{
    return timpani_evt_w_state(Ld(r.word));
}

bool MissedOf(const timpani_evt_rec& r)
{
    return timpani_evt_w_missed(Ld(r.word));
}

int Post(timpani_evt_slot* sl, uint64_t t_arr, uint64_t now = 0,
         timpani_evt_id* id = nullptr)
{
    return timpani_evt_shm_post(sl, now ? now : t_arr, t_arr, nullptr, 0, id);
}

timpani_evt_take Take(timpani_evt_slot* sl, timpani_evt_job* job,
                      timpani_evt_event* ev, uint64_t now = kT0)
{
    uint32_t word = 0;
    return timpani_evt_shm_take(sl, now, &word, job, ev);
}

int End(timpani_evt_slot* sl, const timpani_evt_job& job, int outcome,
        uint64_t t_end)
{
    FakeClock clock{t_end};
    return timpani_evt_shm_end(sl, &job, outcome, FakeClock::Read, &clock);
}

// ---- layout ----

TEST(EvtLayoutTest, SizesAndOffsetsMatchTheApprovedLayout)
{
    EXPECT_EQ(sizeof(timpani_evt_hdr), 64u);
    EXPECT_EQ(sizeof(timpani_evt_rec), 128u);
    EXPECT_EQ(sizeof(timpani_evt_cnt), 88u);
    EXPECT_EQ(sizeof(timpani_evt_slot), 1216u);
    EXPECT_EQ(sizeof(timpani_evt_shm), 38976u);
    EXPECT_EQ(sizeof(timpani_evt_event), 96u);
    EXPECT_EQ(offsetof(timpani_evt_slot, counter), 16u);
    EXPECT_EQ(offsetof(timpani_evt_slot, cnt), 64u);
    EXPECT_EQ(offsetof(timpani_evt_slot, ring), 192u);
    EXPECT_EQ(offsetof(timpani_evt_rec, payload), 40u);
    EXPECT_EQ(offsetof(timpani_evt_hdr, instance_id), 16u);
    EXPECT_EQ(offsetof(timpani_evt_shm, slots), 64u);
    EXPECT_EQ(TIMPANI_EVT_SLOTS, 32u);
    EXPECT_EQ(TIMPANI_EVT_QDEPTH, 8u);
}

TEST(EvtLayoutTest, FormatWritesHeaderAndLeavesSlotsEmpty)
{
    Object o;

    const timpani_evt_hdr& h = o.shm->hdr;
    EXPECT_EQ(Ld(h.magic), TIMPANI_EVT_SHM_MAGIC);
    EXPECT_EQ(h.version, TIMPANI_EVT_SHM_VERSION);
    EXPECT_EQ(h.slot_count, TIMPANI_EVT_SLOTS);
    EXPECT_EQ(h.slot_size, sizeof(timpani_evt_slot));
    EXPECT_EQ(h.instance_id, kInstance);
    EXPECT_EQ(timpani_evt_shm_header_ok(o.shm.get()), 1);
    EXPECT_EQ(o.Slot(0)->name[0], '\0');
    EXPECT_EQ(Ld(o.Slot(0)->active), 0u);
}

TEST(EvtLayoutTest, FormatRejectsZeroInstanceId)
{
    Object o;

    EXPECT_EQ(timpani_evt_shm_format(o.shm.get(), 0), TIMPANI_EVT_E_INVAL);
}

TEST(EvtLayoutTest, HeaderCheckRejectsOtherMagicOrVersion)
{
    Object o;

    St(o.shm->hdr.magic, 0x54494D50u);  // the TT object's magic
    EXPECT_EQ(timpani_evt_shm_header_ok(o.shm.get()), 0);
    St(o.shm->hdr.magic, TIMPANI_EVT_SHM_MAGIC);
    o.shm->hdr.version = TIMPANI_EVT_SHM_VERSION + 1;
    EXPECT_EQ(timpani_evt_shm_header_ok(o.shm.get()), 0);
}

// ---- pin and find ----

TEST(EvtSlotTest, FindReturnsOnlyAPinnedName)
{
    Object o;

    ASSERT_EQ(timpani_evt_shm_pin(o.shm.get(), kIdx, kName), 0);

    EXPECT_EQ(timpani_evt_shm_find(o.shm.get(), kName), (int)kIdx);
    EXPECT_EQ(timpani_evt_shm_find(o.shm.get(), "other"), -1);
    EXPECT_EQ(timpani_evt_shm_find(o.shm.get(), ""), -1);
    EXPECT_EQ(timpani_evt_shm_find(o.shm.get(), nullptr), -1);
}

TEST(EvtSlotTest, PinRejectsBadArgumentsAndASecondName)
{
    Object o;

    EXPECT_EQ(timpani_evt_shm_pin(o.shm.get(), kIdx, "0123456789abcdef"),
              TIMPANI_EVT_E_INVAL);
    EXPECT_EQ(timpani_evt_shm_pin(o.shm.get(), TIMPANI_EVT_SLOTS, kName),
              TIMPANI_EVT_E_INVAL);
    ASSERT_EQ(timpani_evt_shm_pin(o.shm.get(), kIdx, kName), 0);
    EXPECT_EQ(timpani_evt_shm_pin(o.shm.get(), kIdx, kName), 0);
    EXPECT_EQ(timpani_evt_shm_pin(o.shm.get(), kIdx, "other"),
              TIMPANI_EVT_E_STATE);
}

TEST(EvtSlotTest, ActivatePublishesConfigGenerationAndWakeWord)
{
    Object o;
    ASSERT_EQ(timpani_evt_shm_pin(o.shm.get(), kIdx, kName), 0);
    timpani_evt_slot* sl = o.Slot(kIdx);
    St(sl->last_arr_ns, 77);

    ASSERT_EQ(timpani_evt_shm_activate(o.shm.get(), kIdx, kDeadlineUs, kMitUs,
                                       5, kT0),
              0);

    EXPECT_EQ(Ld(sl->active), 1u);
    EXPECT_EQ(Ld(sl->deadline_us), kDeadlineUs);
    EXPECT_EQ(Ld(sl->mit_us), kMitUs);
    EXPECT_EQ(Ld(sl->last_arr_ns), 0u);
    EXPECT_EQ(Ld(sl->gen), (uint64_t)(uint32_t)kInstance << 32 | 5u);
    EXPECT_EQ(Ld(sl->counter), 1u);
}

TEST(EvtSlotTest, ActivateRejectsUnpinnedSlotAndZeroDeadline)
{
    Object o;

    EXPECT_EQ(
        timpani_evt_shm_activate(o.shm.get(), kIdx, kDeadlineUs, 0, 1, kT0),
        TIMPANI_EVT_E_STATE);
    ASSERT_EQ(timpani_evt_shm_pin(o.shm.get(), kIdx, kName), 0);
    EXPECT_EQ(timpani_evt_shm_activate(o.shm.get(), kIdx, 0, 0, 1, kT0),
              TIMPANI_EVT_E_INVAL);
    EXPECT_EQ(Ld(o.Slot(kIdx)->active), 0u);
}

// ---- post: accept ----

TEST(EvtPostTest, AcceptCreatesExactlyOneQueuedRecordWithDeadline)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    ASSERT_NE(sl, nullptr);
    const char payload[] = "abc";
    timpani_evt_id id{};

    const int rc =
        timpani_evt_shm_post(sl, kT0 + 10, kT0, payload, sizeof payload, &id);

    ASSERT_EQ(rc, 0);
    EXPECT_EQ(id.gen, Ld(sl->gen));
    EXPECT_EQ(id.seq, 0u);
    EXPECT_EQ(Ld(sl->tail), 1u);
    const timpani_evt_rec& r = RecOf(sl, 0);
    EXPECT_EQ(Ld(r.word), timpani_evt_w_make(0, TIMPANI_EVT_ST_QUEUED, 0));
    EXPECT_EQ(Ld(r.t_arr_ns), kT0);
    EXPECT_EQ(Ld(r.t_dl_ns), kT0 + kDeadlineNs);
    EXPECT_EQ(Ld(r.gen), id.gen);
    EXPECT_EQ(Ld(r.len), sizeof payload);
    EXPECT_EQ(std::memcmp(r.payload, payload, sizeof payload), 0);
    EXPECT_EQ(Ld(sl->cnt.arrivals), 1u);
    EXPECT_EQ(Ld(sl->cnt.accepted), 1u);
    EXPECT_EQ(StateOf(RecOf(sl, 1)), TIMPANI_EVT_ST_FREE);
    EXPECT_EQ(Ld(sl->counter), 2u);  // activation, then this post
}

TEST(EvtPostTest, ZeroArrivalMeansNow)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);

    ASSERT_EQ(timpani_evt_shm_post(sl, kT0 + 42, 0, nullptr, 0, nullptr), 0);

    EXPECT_EQ(Ld(RecOf(sl, 0).t_arr_ns), kT0 + 42);
    EXPECT_EQ(Ld(sl->last_arr_ns), kT0 + 42);
}

// ---- post: reject ----

TEST(EvtPostTest, InactiveSourceIsRejectedWithoutCounting)
{
    Object o;
    ASSERT_EQ(timpani_evt_shm_pin(o.shm.get(), kIdx, kName), 0);
    timpani_evt_slot* sl = o.Slot(kIdx);

    EXPECT_EQ(Post(sl, kT0), TIMPANI_EVT_E_INACTIVE);

    EXPECT_EQ(Ld(sl->cnt.arrivals), 0u);
    EXPECT_EQ(Ld(sl->tail), 0u);
    EXPECT_EQ(StateOf(RecOf(sl, 0)), TIMPANI_EVT_ST_FREE);
}

TEST(EvtPostTest, OversizedOrMissingPayloadIsInvalAndCountsNothing)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    uint8_t big[TIMPANI_EVT_PAYLOAD_MAX + 1] = {};

    EXPECT_EQ(timpani_evt_shm_post(sl, kT0, kT0, big, sizeof big, nullptr),
              TIMPANI_EVT_E_INVAL);
    EXPECT_EQ(timpani_evt_shm_post(sl, kT0, kT0, nullptr, 1, nullptr),
              TIMPANI_EVT_E_INVAL);

    EXPECT_EQ(Ld(sl->cnt.arrivals), 0u);
    EXPECT_EQ(Ld(sl->tail), 0u);
}

TEST(EvtPostTest, FutureArrivalIsInvalAndCountsNothing)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);

    EXPECT_EQ(Post(sl, kT0 + 1, kT0), TIMPANI_EVT_E_INVAL);

    EXPECT_EQ(Ld(sl->cnt.arrivals), 0u);
    EXPECT_EQ(Ld(sl->last_arr_ns), 0u);
}

TEST(EvtPostTest, ArrivalEarlierThanThePreviousIsInval)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    ASSERT_EQ(Post(sl, kT0 + 100), 0);

    EXPECT_EQ(Post(sl, kT0 + 99, kT0 + 200), TIMPANI_EVT_E_INVAL);

    EXPECT_EQ(Ld(sl->cnt.arrivals), 1u);
    EXPECT_EQ(Ld(sl->tail), 1u);
    EXPECT_EQ(Ld(sl->last_arr_ns), kT0 + 100);
}

TEST(EvtPostTest, QueueIsFullAfterEightLiveRecordsAndCountsOverflow)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    for (uint32_t i = 0; i < TIMPANI_EVT_QDEPTH; ++i)
        ASSERT_EQ(Post(sl, kT0 + i), 0) << i;

    EXPECT_EQ(Post(sl, kT0 + 100), TIMPANI_EVT_E_FULL);

    EXPECT_EQ(Ld(sl->cnt.overflow), 1u);
    EXPECT_EQ(Ld(sl->cnt.arrivals), TIMPANI_EVT_QDEPTH + 1u);
    EXPECT_EQ(Ld(sl->cnt.accepted), (uint64_t)TIMPANI_EVT_QDEPTH);
    EXPECT_EQ(Ld(sl->tail), TIMPANI_EVT_QDEPTH);
}

TEST(EvtPostTest, RunningRecordStillTakesRoomUntilItsJobEnds)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    for (uint32_t i = 0; i < TIMPANI_EVT_QDEPTH; ++i)
        ASSERT_EQ(Post(sl, kT0 + i), 0);
    timpani_evt_job job{};
    timpani_evt_event ev{};
    ASSERT_EQ(Take(sl, &job, &ev), TIMPANI_EVT_TAKE_OK);
    ASSERT_EQ(Post(sl, kT0 + 50), TIMPANI_EVT_E_FULL);

    ASSERT_EQ(End(sl, job, TIMPANI_EVT_COMPLETED, kT0 + 60), 0);

    EXPECT_EQ(Post(sl, kT0 + 70), 0);
    EXPECT_EQ(Ld(sl->head), 1u);
    EXPECT_EQ(Ld(sl->tail), TIMPANI_EVT_QDEPTH + 1u);
}

TEST(EvtPostTest, FullQueueHelpsHeadOverTerminalRecords)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    for (uint32_t i = 0; i < TIMPANI_EVT_QDEPTH; ++i)
        ASSERT_EQ(Post(sl, kT0 + i), 0);
    // A closed record that nobody passed yet, as a sweep leaves it.
    St(RecOf(sl, 0).word, timpani_evt_w_make(0, TIMPANI_EVT_ST_CANCELLED, 0));

    EXPECT_EQ(Post(sl, kT0 + 50), 0);

    EXPECT_EQ(Ld(sl->head), 1u);
    EXPECT_EQ(Ld(sl->cnt.overflow), 0u);
}

TEST(EvtPostTest, PublishedRecordWithoutTailAdvanceIsRecovered)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    // A poster died after publishing seq 0 and before advancing tail.
    St(RecOf(sl, 0).word, timpani_evt_w_make(0, TIMPANI_EVT_ST_QUEUED, 0));
    timpani_evt_id id{};

    ASSERT_EQ(Post(sl, kT0, kT0, &id), 0);

    EXPECT_EQ(id.seq, 1u);
    EXPECT_EQ(Ld(sl->tail), 2u);
    EXPECT_EQ(Ld(sl->cnt.accepted), 2u);
}

// ---- post: MIT ----

TEST(EvtPostTest, MitViolationIsCountedAndTheEventIsStillAccepted)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName, kDeadlineUs, kMitUs);
    ASSERT_EQ(Post(sl, kT0), 0);

    EXPECT_EQ(Post(sl, kT0 + kMitNs - 1), 0);

    EXPECT_EQ(Ld(sl->cnt.mit_viol), 1u);
    EXPECT_EQ(Ld(sl->last_viol_ns), kT0 + kMitNs - 1);
    EXPECT_EQ(Ld(sl->cnt.accepted), 2u);
    EXPECT_EQ(StateOf(RecOf(sl, 1)), TIMPANI_EVT_ST_QUEUED);
}

TEST(EvtPostTest, ArrivalExactlyOneMitApartIsNoViolation)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName, kDeadlineUs, kMitUs);
    ASSERT_EQ(Post(sl, kT0), 0);

    ASSERT_EQ(Post(sl, kT0 + kMitNs), 0);

    EXPECT_EQ(Ld(sl->cnt.mit_viol), 0u);
    EXPECT_EQ(Ld(sl->last_viol_ns), 0u);
}

TEST(EvtPostTest, FirstArrivalAfterActivationIsNoViolation)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName, kDeadlineUs, kMitUs);
    ASSERT_EQ(Post(sl, kT0), 0);
    ASSERT_EQ(timpani_evt_shm_activate(o.shm.get(), kIdx, kDeadlineUs, kMitUs,
                                       2, kT0 + 1),
              0);

    ASSERT_EQ(Post(sl, kT0 + 2), 0);

    EXPECT_EQ(Ld(sl->cnt.mit_viol), 0u);
}

TEST(EvtPostTest, ZeroMitDisablesTheCheck)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName, kDeadlineUs, 0);
    ASSERT_EQ(Post(sl, kT0), 0);

    ASSERT_EQ(Post(sl, kT0), 0);

    EXPECT_EQ(Ld(sl->cnt.mit_viol), 0u);
}

TEST(EvtPostTest, FullQueuePostIsStillAnArrivalForTheMitCheck)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName, kDeadlineUs, kMitUs);
    for (uint32_t i = 0; i < TIMPANI_EVT_QDEPTH; ++i)
        ASSERT_EQ(Post(sl, kT0 + i * kMitNs), 0);

    const uint64_t t = kT0 + TIMPANI_EVT_QDEPTH * kMitNs - 1;
    EXPECT_EQ(Post(sl, t), TIMPANI_EVT_E_FULL);

    EXPECT_EQ(Ld(sl->cnt.mit_viol), 1u);
    EXPECT_EQ(Ld(sl->last_arr_ns), t);
}

// ---- post: re-check and rollback ----

TEST(EvtRollbackTest, QueuedRecordOfADeactivatedSlotIsRevoked)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    ASSERT_EQ(Post(sl, kT0), 0);
    const uint64_t gen = Ld(sl->gen);
    St(sl->active, 0u);  // deactivated after publication, before the sweep

    EXPECT_EQ(timpani_evt_shm_rollback(sl, 0, gen, nullptr),
              TIMPANI_EVT_E_INACTIVE);

    EXPECT_EQ(StateOf(RecOf(sl, 0)), TIMPANI_EVT_ST_REVOKED);
    EXPECT_EQ(Ld(sl->cnt.revoked), 1u);
}

TEST(EvtRollbackTest, RecordClosedByTheSweepStaysAnAcceptedEvent)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    ASSERT_EQ(Post(sl, kT0), 0);
    const uint64_t accepted = Ld(sl->cnt.accepted);
    St(RecOf(sl, 0).word, timpani_evt_w_make(0, TIMPANI_EVT_ST_CANCELLED, 0));
    timpani_evt_id id{};

    EXPECT_EQ(timpani_evt_shm_rollback(sl, 0, 9, &id), 0);

    EXPECT_EQ(Ld(sl->cnt.accepted), accepted + 1);
    EXPECT_EQ(id.gen, 9u);
    EXPECT_EQ(Ld(sl->cnt.revoked), 0u);
}

TEST(EvtRollbackTest, MissedQueuedRecordIsCancelledAndKeepsTheMiss)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    ASSERT_EQ(Post(sl, kT0), 0);
    St(RecOf(sl, 0).word, timpani_evt_w_make(0, TIMPANI_EVT_ST_QUEUED, 1));

    EXPECT_EQ(timpani_evt_shm_rollback(sl, 0, 1, nullptr), 0);

    EXPECT_EQ(StateOf(RecOf(sl, 0)), TIMPANI_EVT_ST_CANCELLED);
    EXPECT_TRUE(MissedOf(RecOf(sl, 0)));
    EXPECT_EQ(Ld(sl->cnt.cancelled), 1u);
}

// ---- take ----

TEST(EvtTakeTest, TakesTheOldestEventFirst)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    for (uint8_t i = 0; i < 3; ++i)
        ASSERT_EQ(timpani_evt_shm_post(sl, kT0 + i, kT0 + i, &i, 1, nullptr),
                  0);
    timpani_evt_job job{};
    timpani_evt_event ev{};

    for (uint8_t i = 0; i < 3; ++i) {
        ASSERT_EQ(Take(sl, &job, &ev), TIMPANI_EVT_TAKE_OK);
        EXPECT_EQ(ev.seq, i);
        EXPECT_EQ(ev.payload[0], i);
        EXPECT_EQ(ev.len, 1u);
        EXPECT_EQ(ev.t_arr_ns, kT0 + i);
        EXPECT_EQ(ev.t_deadline_ns, kT0 + i + kDeadlineNs);
        EXPECT_EQ(StateOf(RecOf(sl, i)), TIMPANI_EVT_ST_RUNNING);
        ASSERT_EQ(End(sl, job, TIMPANI_EVT_COMPLETED, kT0 + 10), 0);
    }
    EXPECT_EQ(Ld(sl->cnt.started), 3u);
}

TEST(EvtTakeTest, EmptyQueueReturnsTheWakeWordReadBeforeTheScan)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    uint32_t word = 0xFFFFFFFFu;
    timpani_evt_job job{};
    timpani_evt_event ev{};

    EXPECT_EQ(timpani_evt_shm_take(sl, kT0, &word, &job, &ev),
              TIMPANI_EVT_TAKE_EMPTY);

    EXPECT_EQ(word, Ld(sl->counter));
}

TEST(EvtTakeTest, InactiveSlotIsReported)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    ASSERT_EQ(Post(sl, kT0), 0);
    ASSERT_EQ(timpani_evt_shm_deactivate(o.shm.get(), kIdx,
                                         TIMPANI_EVT_KEEP_RUNNING, kT0),
              0);
    timpani_evt_job job{};
    timpani_evt_event ev{};

    EXPECT_EQ(Take(sl, &job, &ev), TIMPANI_EVT_TAKE_INACTIVE);
}

TEST(EvtTakeTest, StaleGenerationRecordIsCancelledNotTaken)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    ASSERT_EQ(Post(sl, kT0), 0);
    St(RecOf(sl, 0).gen, Ld(sl->gen) - 1);  // accepted under an older binding
    timpani_evt_job job{};
    timpani_evt_event ev{};

    EXPECT_EQ(Take(sl, &job, &ev, kT0 + 1), TIMPANI_EVT_TAKE_EMPTY);

    EXPECT_EQ(StateOf(RecOf(sl, 0)), TIMPANI_EVT_ST_CANCELLED);
    EXPECT_FALSE(MissedOf(RecOf(sl, 0)));
    EXPECT_EQ(Ld(sl->cnt.cancelled), 1u);
    EXPECT_EQ(Ld(sl->cnt.started), 0u);
    EXPECT_EQ(Ld(sl->head), 1u);
}

TEST(EvtTakeTest, LateStaleRecordIsCancelledAsMissedOnce)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    ASSERT_EQ(Post(sl, kT0), 0);
    St(RecOf(sl, 0).gen, Ld(sl->gen) - 1);
    timpani_evt_job job{};
    timpani_evt_event ev{};

    EXPECT_EQ(Take(sl, &job, &ev, kT0 + kDeadlineNs + 1),
              TIMPANI_EVT_TAKE_EMPTY);

    EXPECT_TRUE(MissedOf(RecOf(sl, 0)));
    EXPECT_EQ(Ld(sl->cnt.missed), 1u);
}

// ---- end ----

TEST(EvtEndTest, EndAtTheDeadlineIsNoMiss)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    ASSERT_EQ(Post(sl, kT0), 0);
    timpani_evt_job job{};
    timpani_evt_event ev{};
    ASSERT_EQ(Take(sl, &job, &ev), TIMPANI_EVT_TAKE_OK);

    EXPECT_EQ(End(sl, job, TIMPANI_EVT_COMPLETED, kT0 + kDeadlineNs), 0);

    EXPECT_EQ(StateOf(RecOf(sl, 0)), TIMPANI_EVT_ST_COMPLETED);
    EXPECT_FALSE(MissedOf(RecOf(sl, 0)));
    EXPECT_EQ(Ld(sl->cnt.completed), 1u);
    EXPECT_EQ(Ld(sl->cnt.missed), 0u);
    EXPECT_EQ(Ld(sl->resp_max_ns), kDeadlineNs);
    EXPECT_EQ(Ld(sl->head), 1u);
}

TEST(EvtEndTest, LateEndSetsMissedAndCountsOneMiss)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    ASSERT_EQ(Post(sl, kT0), 0);
    timpani_evt_job job{};
    timpani_evt_event ev{};
    ASSERT_EQ(Take(sl, &job, &ev), TIMPANI_EVT_TAKE_OK);

    EXPECT_EQ(End(sl, job, TIMPANI_EVT_COMPLETED, kT0 + kDeadlineNs + 1), 0);

    EXPECT_EQ(StateOf(RecOf(sl, 0)), TIMPANI_EVT_ST_COMPLETED);
    EXPECT_TRUE(MissedOf(RecOf(sl, 0)));
    EXPECT_EQ(Ld(sl->cnt.missed), 1u);
    EXPECT_EQ(Ld(sl->cnt.completed), 1u);
}

TEST(EvtEndTest, DiscardedOutcomeIsCountedAsDiscarded)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    ASSERT_EQ(Post(sl, kT0), 0);
    timpani_evt_job job{};
    timpani_evt_event ev{};
    ASSERT_EQ(Take(sl, &job, &ev), TIMPANI_EVT_TAKE_OK);

    EXPECT_EQ(End(sl, job, TIMPANI_EVT_DISCARDED, kT0 + 1), 0);

    EXPECT_EQ(StateOf(RecOf(sl, 0)), TIMPANI_EVT_ST_DISCARDED);
    EXPECT_EQ(Ld(sl->cnt.discarded), 1u);
    EXPECT_EQ(Ld(sl->cnt.completed), 0u);
}

TEST(EvtEndTest, BadOutcomeEndsTheJobAsDiscardedAndReturnsInval)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    ASSERT_EQ(Post(sl, kT0), 0);
    timpani_evt_job job{};
    timpani_evt_event ev{};
    ASSERT_EQ(Take(sl, &job, &ev), TIMPANI_EVT_TAKE_OK);

    EXPECT_EQ(End(sl, job, 7, kT0 + 1), TIMPANI_EVT_E_INVAL);

    EXPECT_EQ(StateOf(RecOf(sl, 0)), TIMPANI_EVT_ST_DISCARDED);
    EXPECT_EQ(Ld(sl->cnt.discarded), 1u);
    EXPECT_EQ(Ld(sl->head), 1u);
}

TEST(EvtEndTest, EndAfterAbandoningDeactivationReturnsInactive)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    ASSERT_EQ(Post(sl, kT0), 0);
    timpani_evt_job job{};
    timpani_evt_event ev{};
    ASSERT_EQ(Take(sl, &job, &ev), TIMPANI_EVT_TAKE_OK);
    ASSERT_EQ(timpani_evt_shm_deactivate(o.shm.get(), kIdx,
                                         TIMPANI_EVT_ABANDON_RUNNING, kT0 + 1),
              0);

    EXPECT_EQ(End(sl, job, TIMPANI_EVT_COMPLETED, kT0 + 2),
              TIMPANI_EVT_E_INACTIVE);

    EXPECT_EQ(StateOf(RecOf(sl, 0)), TIMPANI_EVT_ST_ABANDONED);
    EXPECT_EQ(Ld(sl->cnt.abandoned), 1u);
    EXPECT_EQ(Ld(sl->cnt.completed), 0u);
}

TEST(EvtEndTest, EndAfterKeepRunningDeactivationIsRecorded)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    ASSERT_EQ(Post(sl, kT0), 0);
    timpani_evt_job job{};
    timpani_evt_event ev{};
    ASSERT_EQ(Take(sl, &job, &ev), TIMPANI_EVT_TAKE_OK);
    ASSERT_EQ(timpani_evt_shm_deactivate(o.shm.get(), kIdx,
                                         TIMPANI_EVT_KEEP_RUNNING, kT0 + 1),
              0);

    EXPECT_EQ(End(sl, job, TIMPANI_EVT_COMPLETED, kT0 + 2), 0);

    EXPECT_EQ(Ld(sl->cnt.completed), 1u);
    EXPECT_EQ(Ld(sl->head), 1u);
}

TEST(EvtEndTest, EndAfterTheRecordWasReusedLeavesTheNewEventAlone)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    ASSERT_EQ(Post(sl, kT0), 0);
    timpani_evt_job job{};
    timpani_evt_event ev{};
    ASSERT_EQ(Take(sl, &job, &ev), TIMPANI_EVT_TAKE_OK);
    // Re-binding abandons the Job; head passes it and seq 8 reuses entry 0.
    ASSERT_EQ(
        timpani_evt_shm_activate(o.shm.get(), kIdx, kDeadlineUs, 0, 2, kT0 + 1),
        0);
    for (uint32_t i = 0; i < TIMPANI_EVT_QDEPTH; ++i)
        ASSERT_EQ(Post(sl, kT0 + 2 + i), 0) << i;
    ASSERT_EQ(timpani_evt_w_seq(Ld(RecOf(sl, 0).word)), TIMPANI_EVT_QDEPTH);

    EXPECT_EQ(End(sl, job, TIMPANI_EVT_COMPLETED, kT0 + 20),
              TIMPANI_EVT_E_INACTIVE);

    EXPECT_EQ(Ld(RecOf(sl, 0).word),
              timpani_evt_w_make(TIMPANI_EVT_QDEPTH, TIMPANI_EVT_ST_QUEUED, 0));
    EXPECT_EQ(Ld(sl->cnt.completed), 0u);
}

// ---- deadline mark ----

TEST(EvtMarkTest, MarkNeedsNowStrictlyAfterTheDeadline)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    ASSERT_EQ(Post(sl, kT0), 0);

    EXPECT_EQ(timpani_evt_shm_mark_missed(sl, 0, kT0 + kDeadlineNs), 0);
    EXPECT_EQ(timpani_evt_shm_mark_missed(sl, 0, kT0 + kDeadlineNs + 1), 1);

    EXPECT_TRUE(MissedOf(RecOf(sl, 0)));
    EXPECT_EQ(StateOf(RecOf(sl, 0)), TIMPANI_EVT_ST_QUEUED);
    EXPECT_EQ(Ld(sl->cnt.missed), 1u);
}

TEST(EvtMarkTest, SecondMarkOfTheSameJobCountsNothing)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    ASSERT_EQ(Post(sl, kT0), 0);
    ASSERT_EQ(timpani_evt_shm_mark_missed(sl, 0, kT0 + kDeadlineNs + 1), 1);

    EXPECT_EQ(timpani_evt_shm_mark_missed(sl, 0, kT0 + kDeadlineNs + 2), 0);

    EXPECT_EQ(Ld(sl->cnt.missed), 1u);
}

TEST(EvtMarkTest, MarkThenLateEndCountsOneMissInTotal)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    ASSERT_EQ(Post(sl, kT0), 0);
    timpani_evt_job job{};
    timpani_evt_event ev{};
    ASSERT_EQ(Take(sl, &job, &ev), TIMPANI_EVT_TAKE_OK);
    ASSERT_EQ(timpani_evt_shm_mark_missed(sl, 0, kT0 + kDeadlineNs + 1), 1);

    EXPECT_EQ(End(sl, job, TIMPANI_EVT_COMPLETED, kT0 + kDeadlineNs + 2), 0);

    EXPECT_EQ(StateOf(RecOf(sl, 0)), TIMPANI_EVT_ST_COMPLETED);
    EXPECT_TRUE(MissedOf(RecOf(sl, 0)));
    EXPECT_EQ(Ld(sl->cnt.missed), 1u);
}

TEST(EvtMarkTest, TerminalAndOldGenerationRecordsAreNotMarked)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    ASSERT_EQ(Post(sl, kT0), 0);
    ASSERT_EQ(Post(sl, kT0 + 1), 0);
    timpani_evt_job job{};
    timpani_evt_event ev{};
    ASSERT_EQ(Take(sl, &job, &ev), TIMPANI_EVT_TAKE_OK);
    ASSERT_EQ(End(sl, job, TIMPANI_EVT_COMPLETED, kT0 + 2), 0);
    St(RecOf(sl, 1).gen, Ld(sl->gen) - 1);
    const uint64_t late = kT0 + 10 * kDeadlineNs;

    EXPECT_EQ(timpani_evt_shm_mark_missed(sl, 0, late), 0);
    EXPECT_EQ(timpani_evt_shm_mark_missed(sl, 1, late), 0);
    EXPECT_EQ(timpani_evt_shm_mark_missed(sl, TIMPANI_EVT_QDEPTH, late), 0);

    EXPECT_EQ(Ld(sl->cnt.missed), 0u);
}

// ---- deactivation ----

TEST(EvtDeactivateTest, QueuedRecordsAreCancelledAndHeadPassesThem)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    for (uint32_t i = 0; i < 3; ++i) ASSERT_EQ(Post(sl, kT0 + i), 0);
    const uint32_t counter = Ld(sl->counter);

    ASSERT_EQ(timpani_evt_shm_deactivate(o.shm.get(), kIdx,
                                         TIMPANI_EVT_KEEP_RUNNING, kT0 + 5),
              0);

    EXPECT_EQ(Ld(sl->active), 0u);
    EXPECT_EQ(Ld(sl->cnt.cancelled), 3u);
    EXPECT_EQ(Ld(sl->cnt.missed), 0u);
    EXPECT_EQ(Ld(sl->head), 3u);
    EXPECT_EQ(Ld(sl->counter), counter + 1);
}

TEST(EvtDeactivateTest, LateQueuedRecordIsCancelledAsMissedOnce)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    ASSERT_EQ(Post(sl, kT0), 0);
    ASSERT_EQ(Post(sl, kT0 + kDeadlineNs), 0);
    ASSERT_EQ(timpani_evt_shm_mark_missed(sl, 0, kT0 + kDeadlineNs + 1), 1);

    ASSERT_EQ(
        timpani_evt_shm_deactivate(o.shm.get(), kIdx, TIMPANI_EVT_KEEP_RUNNING,
                                   kT0 + kDeadlineNs + 1),
        0);

    EXPECT_TRUE(MissedOf(RecOf(sl, 0)));
    EXPECT_FALSE(MissedOf(RecOf(sl, 1)));
    EXPECT_EQ(Ld(sl->cnt.missed), 1u);
    EXPECT_EQ(Ld(sl->cnt.cancelled), 2u);
}

TEST(EvtDeactivateTest, RunningRecordIsKeptOrAbandonedByMode)
{
    Object o;
    timpani_evt_slot* sl = o.Activate(kIdx, kName);
    ASSERT_EQ(Post(sl, kT0), 0);
    timpani_evt_job job{};
    timpani_evt_event ev{};
    ASSERT_EQ(Take(sl, &job, &ev), TIMPANI_EVT_TAKE_OK);

    ASSERT_EQ(timpani_evt_shm_deactivate(o.shm.get(), kIdx,
                                         TIMPANI_EVT_KEEP_RUNNING, kT0 + 1),
              0);
    EXPECT_EQ(StateOf(RecOf(sl, 0)), TIMPANI_EVT_ST_RUNNING);
    ASSERT_EQ(timpani_evt_shm_deactivate(o.shm.get(), kIdx,
                                         TIMPANI_EVT_ABANDON_RUNNING,
                                         kT0 + kDeadlineNs + 1),
              0);

    EXPECT_EQ(StateOf(RecOf(sl, 0)), TIMPANI_EVT_ST_ABANDONED);
    EXPECT_TRUE(MissedOf(RecOf(sl, 0)));
    EXPECT_EQ(Ld(sl->cnt.abandoned), 1u);
    EXPECT_EQ(Ld(sl->cnt.missed), 1u);
    EXPECT_EQ(Ld(sl->head), 1u);
}

TEST(EvtDeactivateTest, BadIndexIsInval)
{
    Object o;

    EXPECT_EQ(timpani_evt_shm_deactivate(o.shm.get(), TIMPANI_EVT_SLOTS,
                                         TIMPANI_EVT_KEEP_RUNNING, kT0),
              TIMPANI_EVT_E_INVAL);
}

}  // namespace
