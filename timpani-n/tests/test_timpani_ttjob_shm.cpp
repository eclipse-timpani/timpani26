// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Feature 013 P1: layout of the TT completion object and its pure protocol
// (format, bind, end write, end read; LLD-013 2.3 and 3.3 to 3.6), run on an
// object in host memory. Deterministic; the race tests are in
// test_timpani_ttjob_race.cpp.

#include <gtest/gtest.h>

#include <cstddef>
#include <cstdint>
#include <cstring>

#include "timpani_ttjob_test_util.h"

namespace {

using namespace ttjob_test;

constexpr uint32_t kIdx = 3;
constexpr uint32_t kGen = 4;  // a stable TT publication generation is even
constexpr uint32_t kCounter = 21;
constexpr timpani_ttjob_id kJob{kGen, kCounter};

// Ends @job in @sl without a guard; the guard has its own tests.
void PutEnd(timpani_ttjob_slot* sl, timpani_ttjob_id job, uint64_t t_end)
{
    timpani_ttjob_shm_end_begin(sl, job.counter);
    timpani_ttjob_shm_end_finish(sl, job, t_end);
}

timpani_ttjob_end ReadEnd(const timpani_ttjob_slot* sl, timpani_ttjob_id job,
                          uint64_t* t_end = nullptr)
{
    uint64_t ignored = 0;
    return timpani_ttjob_shm_read_end(sl, job, t_end ? t_end : &ignored);
}

bool AllZero(const void* p, size_t len)
{
    const auto* b = static_cast<const unsigned char*>(p);
    for (size_t i = 0; i < len; ++i)
        if (b[i] != 0) return false;
    return true;
}

// ---- layout ----

TEST(TtJobLayoutTest, SizesAndOffsetsMatchTheDesign)
{
    EXPECT_EQ(sizeof(timpani_ttjob_rec), 32u);
    EXPECT_EQ(sizeof(timpani_ttjob_hdr), 64u);
    EXPECT_EQ(sizeof(timpani_ttjob_slot), 576u);
    EXPECT_EQ(sizeof(timpani_ttjob_shm), 18496u);

    EXPECT_EQ(offsetof(timpani_ttjob_hdr, magic), 0u);
    EXPECT_EQ(offsetof(timpani_ttjob_hdr, version), 4u);
    EXPECT_EQ(offsetof(timpani_ttjob_hdr, slot_count), 8u);
    EXPECT_EQ(offsetof(timpani_ttjob_hdr, slot_size), 12u);
    EXPECT_EQ(offsetof(timpani_ttjob_hdr, ring_depth), 16u);
    EXPECT_EQ(offsetof(timpani_ttjob_hdr, instance_id), 24u);

    EXPECT_EQ(offsetof(timpani_ttjob_slot, bind_word), 0u);
    EXPECT_EQ(offsetof(timpani_ttjob_slot, done), 64u);
    EXPECT_EQ(offsetof(timpani_ttjob_rec, word), 0u);
    EXPECT_EQ(offsetof(timpani_ttjob_rec, t_end_ns), 8u);
    EXPECT_EQ(offsetof(timpani_ttjob_rec, tt_gen), 16u);
    EXPECT_EQ(offsetof(timpani_ttjob_shm, slots), 64u);

    EXPECT_EQ(TIMPANI_TTJOB_SLOTS, 32u);
    EXPECT_EQ(TIMPANI_TTJOB_RING_DEPTH, 16u);
}

TEST(TtJobLayoutTest, WordsHoldTheirTwoHalves)
{
    const uint64_t w =
        timpani_ttjob_w_make(0xFFFFFFFEu, TIMPANI_TTJOB_ST_DONE);
    const uint64_t b = timpani_ttjob_bind_make(0x80000002u, 0xFFFFFFFFu);

    EXPECT_EQ(w, 0xFFFFFFFE00000002ULL);
    EXPECT_EQ(timpani_ttjob_w_counter(w), 0xFFFFFFFEu);
    EXPECT_EQ(timpani_ttjob_w_state(w), TIMPANI_TTJOB_ST_DONE);
    EXPECT_EQ(b, 0x80000002FFFFFFFFULL);
    EXPECT_EQ(timpani_ttjob_bind_gen(b), 0x80000002u);
    EXPECT_EQ(timpani_ttjob_bind_counter(b), 0xFFFFFFFFu);
}

// ---- format, deactivate, header check ----

TEST(TtJobFormatTest, FormatClearsAUsedObjectAndPublishesTheHeader)
{
    Object o;
    std::memset(static_cast<void*>(o.shm.get()), 0xFF, sizeof *o.shm);

    ASSERT_EQ(timpani_ttjob_shm_format(o.shm.get(), kInstance + 1), 0);

    const timpani_ttjob_hdr& h = o.shm->hdr;
    EXPECT_EQ(Ld(h.magic), TIMPANI_TTJOB_SHM_MAGIC);
    EXPECT_EQ(Ld(h.version), TIMPANI_TTJOB_SHM_VERSION);
    EXPECT_EQ(Ld(h.slot_count), TIMPANI_TTJOB_SLOTS);
    EXPECT_EQ(Ld(h.slot_size), sizeof(timpani_ttjob_slot));
    EXPECT_EQ(Ld(h.ring_depth), TIMPANI_TTJOB_RING_DEPTH);
    EXPECT_EQ(Ld(h.instance_id), kInstance + 1);
    EXPECT_TRUE(AllZero(&h._pad0, sizeof h._pad0));
    EXPECT_TRUE(AllZero(h._pad1, sizeof h._pad1));
    EXPECT_TRUE(AllZero(o.shm->slots, sizeof o.shm->slots));
    EXPECT_EQ(timpani_ttjob_shm_header_ok(o.shm.get()), 1);
}

TEST(TtJobFormatTest, FormatRefusesInstanceIdZero)
{
    Object o;
    PutEnd(o.Slot(kIdx), kJob, kT0);
    const timpani_ttjob_shm before = *o.shm;

    EXPECT_EQ(timpani_ttjob_shm_format(o.shm.get(), 0), -1);

    EXPECT_EQ(std::memcmp(&before, o.shm.get(), sizeof before), 0);
}

TEST(TtJobFormatTest, DeactivateMakesTheHeaderInvalid)
{
    Object o;
    ASSERT_EQ(timpani_ttjob_shm_header_ok(o.shm.get()), 1);

    timpani_ttjob_shm_deactivate(o.shm.get());

    EXPECT_EQ(Ld(o.shm->hdr.magic), 0u);
    EXPECT_EQ(Ld(o.shm->hdr.instance_id), kInstance);
    EXPECT_EQ(timpani_ttjob_shm_header_ok(o.shm.get()), 0);
}

TEST(TtJobFormatTest, HeaderCheckRefusesEachWrongField)
{
    Object o;
    timpani_ttjob_hdr& h = o.shm->hdr;
    uint32_t* const fields[] = {&h.magic, &h.version, &h.slot_count,
                                &h.slot_size, &h.ring_depth};

    for (uint32_t* field : fields) {
        const uint32_t good = Ld(*field);
        St(*field, good + 1);
        EXPECT_EQ(timpani_ttjob_shm_header_ok(o.shm.get()), 0)
            << "field " << (field - &h.magic);
        St(*field, good);
        ASSERT_EQ(timpani_ttjob_shm_header_ok(o.shm.get()), 1);
    }
    St(h.instance_id, 0);
    EXPECT_EQ(timpani_ttjob_shm_header_ok(o.shm.get()), 0);
}

// ---- bind ----

TEST(TtJobBindTest, FirstBindStoresGenerationAndCounter)
{
    Object o;
    timpani_ttjob_bind mine{};

    const int stored = timpani_ttjob_shm_bind(o.shm.get(), kIdx, kJob, &mine);

    EXPECT_EQ(stored, 1);
    EXPECT_EQ(Ld(o.Slot(kIdx)->bind_word),
              timpani_ttjob_bind_make(kGen, kCounter));
    EXPECT_EQ(mine.bind_word, timpani_ttjob_bind_make(kGen, kCounter));
    EXPECT_EQ(mine.instance_id, kInstance);
    EXPECT_EQ(Ld(o.Slot(kIdx + 1)->bind_word), 0u);
}

TEST(TtJobBindTest, SecondBindInTheSameGenerationStoresNothing)
{
    Object o;
    timpani_ttjob_bind mine{};
    ASSERT_EQ(timpani_ttjob_shm_bind(o.shm.get(), kIdx, kJob, &mine), 1);

    // The counter moved on, but the bind point must stay where it was.
    const int stored = timpani_ttjob_shm_bind(o.shm.get(), kIdx,
                                              {kGen, kCounter + 5}, &mine);

    EXPECT_EQ(stored, 0);
    EXPECT_EQ(Ld(o.Slot(kIdx)->bind_word),
              timpani_ttjob_bind_make(kGen, kCounter));
    EXPECT_EQ(mine.bind_word, timpani_ttjob_bind_make(kGen, kCounter));
}

TEST(TtJobBindTest, NewGenerationBindsAgain)
{
    Object o;
    timpani_ttjob_bind mine{};
    ASSERT_EQ(timpani_ttjob_shm_bind(o.shm.get(), kIdx, kJob, &mine), 1);

    const int stored = timpani_ttjob_shm_bind(o.shm.get(), kIdx,
                                              {kGen + 2, kCounter + 1}, &mine);

    EXPECT_EQ(stored, 1);
    EXPECT_EQ(Ld(o.Slot(kIdx)->bind_word),
              timpani_ttjob_bind_make(kGen + 2, kCounter + 1));
    EXPECT_EQ(mine.bind_word, Ld(o.Slot(kIdx)->bind_word));
}

TEST(TtJobBindTest, NewInstanceBindsAgain)
{
    Object o;
    timpani_ttjob_bind mine{};
    ASSERT_EQ(timpani_ttjob_shm_bind(o.shm.get(), kIdx, kJob, &mine), 1);
    ASSERT_EQ(timpani_ttjob_shm_format(o.shm.get(), kInstance + 1), 0);
    // The same word again, so that only the instance can tell the difference.
    St(o.Slot(kIdx)->bind_word, mine.bind_word);

    const int stored = timpani_ttjob_shm_bind(o.shm.get(), kIdx,
                                              {kGen, kCounter + 1}, &mine);

    EXPECT_EQ(stored, 1);
    EXPECT_EQ(Ld(o.Slot(kIdx)->bind_word),
              timpani_ttjob_bind_make(kGen, kCounter + 1));
    EXPECT_EQ(mine.instance_id, kInstance + 1);
}

// LLD-013 11: a client of an old owner stored its bind word late.
TEST(TtJobBindTest, ForeignWordInTheSlotIsReplacedByMyWord)
{
    Object o;
    timpani_ttjob_bind mine{};
    ASSERT_EQ(timpani_ttjob_shm_bind(o.shm.get(), kIdx, kJob, &mine), 1);
    St(o.Slot(kIdx)->bind_word, timpani_ttjob_bind_make(kGen - 2, 900));

    const int stored = timpani_ttjob_shm_bind(o.shm.get(), kIdx,
                                              {kGen, kCounter + 1}, &mine);

    EXPECT_EQ(stored, 1);
    EXPECT_EQ(Ld(o.Slot(kIdx)->bind_word),
              timpani_ttjob_bind_make(kGen, kCounter + 1));
    EXPECT_EQ(timpani_ttjob_shm_guard_ok(o.shm.get(), kIdx, &mine), 1);
}

TEST(TtJobBindTest, BindOnAnInvalidHeaderStoresNothing)
{
    Object o;
    timpani_ttjob_bind mine{};
    timpani_ttjob_shm_deactivate(o.shm.get());

    const int stored = timpani_ttjob_shm_bind(o.shm.get(), kIdx, kJob, &mine);

    EXPECT_EQ(stored, 0);
    EXPECT_EQ(Ld(o.Slot(kIdx)->bind_word), 0u);
    EXPECT_EQ(mine.bind_word, 0u);
    EXPECT_EQ(mine.instance_id, 0u);
}

TEST(TtJobBindTest, BindOutOfRangeStoresNothing)
{
    Object o;
    timpani_ttjob_bind mine{};

    const int stored = timpani_ttjob_shm_bind(o.shm.get(), TIMPANI_TTJOB_SLOTS,
                                              kJob, &mine);

    EXPECT_EQ(stored, 0);
    EXPECT_EQ(mine.bind_word, 0u);
    EXPECT_TRUE(AllZero(o.shm->slots, sizeof o.shm->slots));
}

// ---- end write ----

class TtJobEndWriteTest : public ::testing::Test
{
  protected:
    int Write()
    {
        return timpani_ttjob_shm_write_end(o_.shm.get(), kIdx, kJob, &mine_,
                                           FakeClock::Read, &clock_);
    }

    void ExpectNothingWritten()
    {
        EXPECT_EQ(clock_.reads, 0u);
        EXPECT_TRUE(AllZero(o_.Slot(kIdx)->done, sizeof o_.Slot(kIdx)->done));
    }

    void Bind()
    {
        ASSERT_EQ(timpani_ttjob_shm_bind(o_.shm.get(), kIdx,
                                         {kGen, kCounter - 1}, &mine_),
                  1);
    }

    Object o_;
    timpani_ttjob_bind mine_{};
    FakeClock clock_{kT0};
};

TEST_F(TtJobEndWriteTest, GuardRefusesWithoutABind)
{
    EXPECT_EQ(timpani_ttjob_shm_guard_ok(o_.shm.get(), kIdx, &mine_), 0);
    EXPECT_EQ(Write(), 0);
    ExpectNothingWritten();
}

// Only the bind word is 0 here: the slot was never bound, the instance fits.
TEST_F(TtJobEndWriteTest, GuardRefusesABindWordZeroWithTheRightInstance)
{
    mine_.instance_id = kInstance;

    EXPECT_EQ(Write(), 0);
    ExpectNothingWritten();
}

TEST_F(TtJobEndWriteTest, GuardRefusesAChangedBindWord)
{
    Bind();
    St(o_.Slot(kIdx)->bind_word, timpani_ttjob_bind_make(kGen + 2, 0));

    EXPECT_EQ(Write(), 0);
    ExpectNothingWritten();
}

TEST_F(TtJobEndWriteTest, GuardRefusesAChangedInstance)
{
    Bind();
    St(o_.shm->hdr.instance_id, kInstance + 1);

    EXPECT_EQ(Write(), 0);
    ExpectNothingWritten();
}

TEST_F(TtJobEndWriteTest, GuardRefusesAnIndexOutOfRange)
{
    Bind();

    EXPECT_EQ(timpani_ttjob_shm_write_end(o_.shm.get(), TIMPANI_TTJOB_SLOTS,
                                          kJob, &mine_, FakeClock::Read,
                                          &clock_),
              0);
    ExpectNothingWritten();
}

TEST_F(TtJobEndWriteTest, BoundClientWritesTheWholeRecordWithOneClockRead)
{
    Bind();

    EXPECT_EQ(Write(), 1);

    const timpani_ttjob_rec& r = RecOf(o_.Slot(kIdx), kCounter);
    EXPECT_EQ(Ld(r.word),
              timpani_ttjob_w_make(kCounter, TIMPANI_TTJOB_ST_DONE));
    EXPECT_EQ(Ld(r.t_end_ns), kT0);
    EXPECT_EQ(Ld(r.tt_gen), kGen);
    EXPECT_EQ(clock_.reads, 1u);
}

TEST_F(TtJobEndWriteTest, EveryStepOfTheEndWriteReadsAsSpecified)
{
    timpani_ttjob_slot* sl = o_.Slot(kIdx);
    uint64_t t_end = 0;

    EXPECT_EQ(ReadEnd(sl, kJob, &t_end), TIMPANI_TTJOB_NO_END);

    timpani_ttjob_shm_end_begin(sl, kCounter);
    EXPECT_EQ(ReadEnd(sl, kJob, &t_end), TIMPANI_TTJOB_IN_PROGRESS);

    const uint64_t t = FakeClock::Read(&clock_);
    EXPECT_EQ(ReadEnd(sl, kJob, &t_end), TIMPANI_TTJOB_IN_PROGRESS);
    EXPECT_EQ(t_end, 0u);  // set only for VALID

    timpani_ttjob_shm_end_finish(sl, kJob, t);
    EXPECT_EQ(ReadEnd(sl, kJob, &t_end), TIMPANI_TTJOB_VALID);
    EXPECT_EQ(t_end, kT0);
}

struct WordProbe {
    timpani_ttjob_slot* slot;
    uint64_t word_at_clock_read;

    static uint64_t Read(void* ctx)
    {
        auto* self = static_cast<WordProbe*>(ctx);
        self->word_at_clock_read = Ld(RecOf(self->slot, kCounter).word);
        return kT0;
    }
};

TEST_F(TtJobEndWriteTest, TheClockIsReadAfterBusyIsStored)
{
    Bind();
    WordProbe probe{o_.Slot(kIdx), 0};

    ASSERT_EQ(timpani_ttjob_shm_write_end(o_.shm.get(), kIdx, kJob, &mine_,
                                          WordProbe::Read, &probe),
              1);

    EXPECT_EQ(probe.word_at_clock_read,
              timpani_ttjob_w_make(kCounter, TIMPANI_TTJOB_ST_BUSY));
}

TEST_F(TtJobEndWriteTest, FailedClockGivesTheLatestEndTime)
{
    Bind();
    clock_.now = TIMPANI_TTJOB_CLOCK_FAILED;
    uint64_t t_end = 0;

    ASSERT_EQ(Write(), 1);

    EXPECT_EQ(ReadEnd(o_.Slot(kIdx), kJob, &t_end), TIMPANI_TTJOB_VALID);
    EXPECT_EQ(t_end, UINT64_MAX);  // later than every deadline
}

// ---- end read ----

class TtJobEndReadTest : public ::testing::Test
{
  protected:
    timpani_ttjob_slot* Slot() { return o_.Slot(kIdx); }

    void ExpectReadOfJob(timpani_ttjob_end expected)
    {
        uint64_t t_end = kUntouched;
        EXPECT_EQ(ReadEnd(Slot(), kJob, &t_end), expected);
        EXPECT_EQ(t_end, kUntouched);  // set only for VALID
    }

    static constexpr uint64_t kUntouched = 77;
    Object o_;
};

TEST_F(TtJobEndReadTest, RecordOfANewerCounterIsOverwritten)
{
    PutEnd(Slot(), {kGen, kCounter + TIMPANI_TTJOB_RING_DEPTH}, kT0);

    ExpectReadOfJob(TIMPANI_TTJOB_OVERWRITTEN);
}

TEST_F(TtJobEndReadTest,
       RecordOfANewerGenerationWithASmallerCounterIsOverwritten)
{
    PutEnd(Slot(), {kGen + 2, kCounter - TIMPANI_TTJOB_RING_DEPTH}, kT0);

    ExpectReadOfJob(TIMPANI_TTJOB_OVERWRITTEN);
}

TEST_F(TtJobEndReadTest, RecordOfANewerGenerationWithTheSameCounterIsNotMine)
{
    PutEnd(Slot(), {kGen + 2, kCounter}, kT0);

    ExpectReadOfJob(TIMPANI_TTJOB_OVERWRITTEN);
}

TEST_F(TtJobEndReadTest, RecordOfAnOlderCounterIsNoEnd)
{
    PutEnd(Slot(), {kGen, kCounter - TIMPANI_TTJOB_RING_DEPTH}, kT0);

    ExpectReadOfJob(TIMPANI_TTJOB_NO_END);
}

TEST_F(TtJobEndReadTest, RecordOfAnOlderGenerationIsNoEnd)
{
    // The older owner had a larger counter; the generation decides first.
    PutEnd(Slot(), {kGen - 2, kCounter + TIMPANI_TTJOB_RING_DEPTH}, kT0);

    ExpectReadOfJob(TIMPANI_TTJOB_NO_END);
}

TEST_F(TtJobEndReadTest, BusyWithANewerCounterIsOverwritten)
{
    timpani_ttjob_shm_end_begin(Slot(), kCounter + TIMPANI_TTJOB_RING_DEPTH);

    ExpectReadOfJob(TIMPANI_TTJOB_OVERWRITTEN);
}

TEST_F(TtJobEndReadTest, BusyWithAnOlderCounterIsNoEnd)
{
    timpani_ttjob_shm_end_begin(Slot(), kCounter - TIMPANI_TTJOB_RING_DEPTH);

    ExpectReadOfJob(TIMPANI_TTJOB_NO_END);
}

TEST_F(TtJobEndReadTest, UnknownStateIsOverwritten)
{
    St(RecOf(Slot(), kCounter).word,
       timpani_ttjob_w_make(kCounter, TIMPANI_TTJOB_ST_DONE + 1));

    ExpectReadOfJob(TIMPANI_TTJOB_OVERWRITTEN);
}

// The read started on the DONE record of an older Job.
TEST_F(TtJobEndReadTest,
       BusyOfTheJobItselfBetweenTheTwoWordLoadsIsInProgress)
{
    const uint32_t old = kCounter - TIMPANI_TTJOB_RING_DEPTH;
    const timpani_ttjob_sample s{
        timpani_ttjob_w_make(old, TIMPANI_TTJOB_ST_DONE), kGen, kT0,
        timpani_ttjob_w_make(kCounter, TIMPANI_TTJOB_ST_BUSY), kGen};

    EXPECT_EQ(timpani_ttjob_classify_end(&s, kJob),
              TIMPANI_TTJOB_IN_PROGRESS);
}

TEST_F(TtJobEndReadTest, AnyOtherWordChangeDuringTheReadIsOverwritten)
{
    const uint32_t newer = kCounter + TIMPANI_TTJOB_RING_DEPTH;
    const uint64_t done =
        timpani_ttjob_w_make(kCounter, TIMPANI_TTJOB_ST_DONE);
    const uint32_t states[] = {TIMPANI_TTJOB_ST_BUSY, TIMPANI_TTJOB_ST_DONE};

    for (const uint32_t state : states) {
        const timpani_ttjob_sample s{done, kGen, kT0,
                                     timpani_ttjob_w_make(newer, state),
                                     kGen};
        EXPECT_EQ(timpani_ttjob_classify_end(&s, kJob),
                  TIMPANI_TTJOB_OVERWRITTEN)
            << "state " << state;
    }
}

// The word holds only the counter, so a whole end write of a Job with the
// same counter and another TT publication generation leaves w1 == w2. The
// second generation load shows it.
TEST_F(TtJobEndReadTest,
       GenerationThatChangedDuringTheReadIsNotJudgedInThisScan)
{
    const uint64_t done =
        timpani_ttjob_w_make(kCounter, TIMPANI_TTJOB_ST_DONE);
    const timpani_ttjob_sample s{done, kGen, kT0, done, kGen + 2};

    EXPECT_EQ(timpani_ttjob_classify_end(&s, kJob),
              TIMPANI_TTJOB_IN_PROGRESS);
}

// A stale record of an earlier owner has the counter of the Job. The Job ends
// late, and its whole end write falls between two loads of the read.
TEST_F(TtJobEndReadTest,
       EndWriteOfTheJobInsideTheReadIsNotJudgedWithTheStaleTime)
{
    const timpani_ttjob_id stale{kGen - 2, kCounter};
    const timpani_ttjob_rec& rec = RecOf(Slot(), kCounter);
    timpani_ttjob_sample s{};
    uint64_t t_end = 0;
    PutEnd(Slot(), stale, kT0);

    timpani_ttjob_shm_read_begin(&rec, &s);
    PutEnd(Slot(), kJob, kT0 + 1000);
    timpani_ttjob_shm_read_finish(&rec, &s);

    EXPECT_EQ(timpani_ttjob_classify_end(&s, kJob),
              TIMPANI_TTJOB_IN_PROGRESS);
    EXPECT_EQ(ReadEnd(Slot(), kJob, &t_end), TIMPANI_TTJOB_VALID);
    EXPECT_EQ(t_end, kT0 + 1000);
}

// The other direction: the read looks for the Job of the earlier owner while
// a Job of the next owner with the same counter writes its end.
TEST_F(TtJobEndReadTest,
       EndWriteOfANewerGenerationInsideTheReadIsNotJudgedWithTheNewTime)
{
    const timpani_ttjob_id newer{kGen + 2, kCounter};
    const timpani_ttjob_rec& rec = RecOf(Slot(), kCounter);
    timpani_ttjob_sample s{};
    PutEnd(Slot(), kJob, kT0);

    timpani_ttjob_shm_read_begin(&rec, &s);
    PutEnd(Slot(), newer, kT0 + 1000);
    timpani_ttjob_shm_read_finish(&rec, &s);

    EXPECT_EQ(timpani_ttjob_classify_end(&s, kJob),
              TIMPANI_TTJOB_IN_PROGRESS);
    EXPECT_EQ(ReadEnd(Slot(), kJob), TIMPANI_TTJOB_OVERWRITTEN);
}

TEST_F(TtJobEndReadTest, CountersCompareAcrossThe32BitWrap)
{
    const timpani_ttjob_id last{kGen, 0xFFFFFFFFu};
    const timpani_ttjob_id first{kGen, 0u};
    const timpani_ttjob_id lap{kGen, 15u};  // same ring position as @last
    uint64_t t_end = 0;

    PutEnd(Slot(), last, kT0);
    PutEnd(Slot(), first, kT0 + 1);

    EXPECT_EQ(ReadEnd(Slot(), last, &t_end), TIMPANI_TTJOB_VALID);
    EXPECT_EQ(t_end, kT0);
    EXPECT_EQ(ReadEnd(Slot(), first, &t_end), TIMPANI_TTJOB_VALID);
    EXPECT_EQ(t_end, kT0 + 1);
    EXPECT_EQ(ReadEnd(Slot(), lap), TIMPANI_TTJOB_NO_END);

    timpani_ttjob_shm_end_begin(Slot(), lap.counter);
    EXPECT_EQ(ReadEnd(Slot(), last), TIMPANI_TTJOB_OVERWRITTEN);
    timpani_ttjob_shm_end_finish(Slot(), lap, kT0 + 2);
    EXPECT_EQ(ReadEnd(Slot(), last), TIMPANI_TTJOB_OVERWRITTEN);
}

TEST_F(TtJobEndReadTest, GenerationsCompareAcrossThe32BitWrap)
{
    const timpani_ttjob_id before{0xFFFFFFFEu, kCounter};
    const timpani_ttjob_id after{0u, kCounter};

    PutEnd(Slot(), before, kT0);
    EXPECT_EQ(ReadEnd(Slot(), after), TIMPANI_TTJOB_NO_END);

    PutEnd(Slot(), after, kT0);
    EXPECT_EQ(ReadEnd(Slot(), before), TIMPANI_TTJOB_OVERWRITTEN);
}

}  // namespace
