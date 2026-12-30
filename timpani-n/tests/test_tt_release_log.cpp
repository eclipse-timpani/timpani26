// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Feature 013 P1: TT release log (LLD-013 §2.1, §3.2). The five steps of the
// write are driven one by one; the race test asserts an invariant only.

#include <gtest/gtest.h>

#include <atomic>
#include <cstdint>
#include <memory>
#include <thread>

#include "tt_release_log.h"

namespace {

using timpani::node::REL_LOG_DEPTH;
using timpani::node::TtReleaseEntry;
using timpani::node::TtReleaseLog;
using timpani::node::TtReleaseRing;

constexpr uint32_t kGen = 4;
constexpr uint32_t kCounterBase = 1000;
constexpr uint64_t kDeadlineBase = 7000000000ULL;
constexpr uint64_t kDeadlineStep = 0x100000001ULL;  // changes both halves

uint32_t CounterOf(uint32_t seq) { return kCounterBase + seq; }
uint32_t GenOf(uint32_t seq) { return seq * 2u; }
uint64_t DeadlineOf(uint32_t seq)
{
    return kDeadlineBase + kDeadlineStep * seq;
}

// Logs the next release with fields that depend on its sequence number.
void LogDerived(TtReleaseRing& ring)
{
    const uint32_t seq = ring.head_seq() + 1u;
    ring.log_release(CounterOf(seq), GenOf(seq), DeadlineOf(seq));
}

bool IsDerived(const TtReleaseEntry& e, uint32_t seq)
{
    return e.counter == CounterOf(seq) && e.tt_gen == GenOf(seq) &&
           e.t_dl_ns == DeadlineOf(seq);
}

TEST(TtReleaseLogTest, EmptyRingHasHeadZero)
{
    TtReleaseLog log;
    TtReleaseEntry e;

    for (uint32_t i = 0; i < TIMPANI_MAX_TASKS; ++i) {
        EXPECT_EQ(log.ring(i).head_seq(), 0u);
        EXPECT_FALSE(log.ring(i).read(1, &e));
    }
}

TEST(TtReleaseLogTest, LoggedReleaseReadsBack)
{
    TtReleaseRing ring;
    TtReleaseEntry e;

    ring.log_release(41, kGen, kDeadlineBase);

    EXPECT_EQ(ring.head_seq(), 1u);
    ASSERT_TRUE(ring.read(1, &e));
    EXPECT_EQ(e.counter, 41u);
    EXPECT_EQ(e.tt_gen, kGen);
    EXPECT_EQ(e.t_dl_ns, kDeadlineBase);
}

TEST(TtReleaseLogTest, EveryStepOfTheWriteReadsAsReplacedUntilTheLastWord)
{
    // Arrange: a full ring, so that the new entry replaces the entry of seq 1.
    TtReleaseRing ring;
    for (uint32_t i = 0; i < REL_LOG_DEPTH; ++i) LogDerived(ring);
    constexpr uint32_t kOld = 1;
    constexpr uint32_t kNew = kOld + REL_LOG_DEPTH;
    TtReleaseEntry e;
    ASSERT_TRUE(ring.read(kOld, &e));

    // Act and assert: neither entry can be read during steps (1) to (3).
    const auto expect_replaced = [&](const char* step) {
        EXPECT_FALSE(ring.read(kOld, &e)) << step;
        EXPECT_FALSE(ring.read(kNew, &e)) << step;
        EXPECT_EQ(ring.head_seq(), REL_LOG_DEPTH) << step;
    };
    ring.begin_entry(kNew);
    expect_replaced("begin_entry");
    ring.store_release_id(kNew, CounterOf(kNew), GenOf(kNew));
    expect_replaced("store_release_id");
    ring.store_deadline(kNew, DeadlineOf(kNew));
    expect_replaced("store_deadline");

    // Step (4) completes the entry, step (5) announces it.
    ring.end_entry(kNew);
    EXPECT_FALSE(ring.read(kOld, &e));
    ASSERT_TRUE(ring.read(kNew, &e));
    EXPECT_TRUE(IsDerived(e, kNew));
    EXPECT_EQ(ring.head_seq(), REL_LOG_DEPTH);

    ring.store_head(kNew);
    EXPECT_EQ(ring.head_seq(), kNew);
}

TEST(TtReleaseLogTest, FailedReadLeavesTheOutputAlone)
{
    TtReleaseRing ring;
    LogDerived(ring);
    TtReleaseEntry e;
    e.counter = 77;

    EXPECT_FALSE(ring.read(2, &e));

    EXPECT_EQ(e.counter, 77u);
}

TEST(TtReleaseLogTest, EntryIsReplacedAfterDepthMoreReleases)
{
    TtReleaseRing ring;
    TtReleaseEntry e;
    LogDerived(ring);
    for (uint32_t i = 1; i < REL_LOG_DEPTH; ++i) LogDerived(ring);
    ASSERT_TRUE(ring.read(1, &e));

    LogDerived(ring);

    EXPECT_FALSE(ring.read(1, &e));
    for (uint32_t seq = 2; seq <= REL_LOG_DEPTH + 1u; ++seq) {
        ASSERT_TRUE(ring.read(seq, &e)) << seq;
        EXPECT_TRUE(IsDerived(e, seq)) << seq;
    }
}

TEST(TtReleaseLogTest, ReadOfAFutureSequenceNumberIsReplaced)
{
    TtReleaseRing ring;
    TtReleaseEntry e;
    for (uint32_t i = 0; i < REL_LOG_DEPTH; ++i) LogDerived(ring);

    EXPECT_FALSE(ring.read(ring.head_seq() + 1u, &e));
    EXPECT_FALSE(ring.read(ring.head_seq() + REL_LOG_DEPTH, &e));
}

TEST(TtReleaseLogTest, SequenceNumberWrapsWithoutLosingAnEntry)
{
    // Arrange
    constexpr uint32_t kStart = 0xFFFFFFFEu;
    constexpr uint32_t kReleases = 4;
    TtReleaseRing ring;
    ring.store_head(kStart);

    // Act: sequence numbers 0xFFFFFFFF, 0, 1, 2
    for (uint32_t i = 0; i < kReleases; ++i) LogDerived(ring);

    // Assert
    EXPECT_EQ(ring.head_seq(), 2u);
    for (uint32_t i = 1; i <= kReleases; ++i) {
        const uint32_t seq = kStart + i;
        TtReleaseEntry e;
        ASSERT_TRUE(ring.read(seq, &e)) << seq;
        EXPECT_TRUE(IsDerived(e, seq)) << seq;
    }
}

TEST(TtReleaseLogTest, SequenceNumbersThatDifferOnlyInTheTopBitAreDistinct)
{
    // A shift in 32 bits would drop the top bit and make both words equal.
    constexpr uint32_t kSeq = 5;
    TtReleaseRing ring;
    ring.store_head(kSeq - 1u);
    LogDerived(ring);
    TtReleaseEntry e;

    EXPECT_TRUE(ring.read(kSeq, &e));
    EXPECT_FALSE(ring.read(kSeq | 0x80000000u, &e));
}

TEST(TtReleaseLogTest, RingsAreIndependent)
{
    TtReleaseLog log;
    const TtReleaseLog& view = log;
    TtReleaseEntry e;

    log.ring(3).log_release(41, kGen, kDeadlineBase);
    log.ring(TIMPANI_MAX_TASKS - 1).log_release(51, kGen, kDeadlineBase + 1);

    EXPECT_EQ(view.ring(3).head_seq(), 1u);
    ASSERT_TRUE(view.ring(3).read(1, &e));
    EXPECT_EQ(e.counter, 41u);
    ASSERT_TRUE(view.ring(TIMPANI_MAX_TASKS - 1).read(1, &e));
    EXPECT_EQ(e.counter, 51u);
    EXPECT_EQ(view.ring(2).head_seq(), 0u);
    EXPECT_EQ(view.ring(4).head_seq(), 0u);
}

TEST(TtReleaseLogRaceTest, ReaderNeverSeesAMixedEntry)
{
    // The reader stops after it has read the last release, so it always has at
    // least one good read and the test does not depend on timing.
    constexpr uint32_t kReleases = 300000;
    constexpr uint32_t kYieldEvery = 256;
    auto ring = std::make_unique<TtReleaseRing>();
    std::atomic<bool> go{false};
    uint32_t mixed = 0;
    uint32_t good = 0;

    std::thread writer([&] {
        while (!go.load()) std::this_thread::yield();
        for (uint32_t i = 1; i <= kReleases; ++i) {
            LogDerived(*ring);
            if (i % kYieldEvery == 0) std::this_thread::yield();
        }
    });
    std::thread reader([&] {
        go.store(true);
        for (uint32_t head = 0; head != kReleases;) {
            head = ring->head_seq();
            // The oldest entry is the one that the writer replaces next.
            const uint32_t oldest =
                head >= REL_LOG_DEPTH ? head - REL_LOG_DEPTH + 1u : 1u;
            for (const uint32_t seq : {oldest, head}) {
                TtReleaseEntry e;
                if (seq == 0 || !ring->read(seq, &e)) continue;
                ++good;
                if (!IsDerived(e, seq)) ++mixed;
            }
        }
    });
    writer.join();
    reader.join();

    EXPECT_EQ(mixed, 0u);
    EXPECT_GT(good, 0u);
}

// Spins first, so that the reader hits the short window after the store; then
// yields, so that the test also ends quickly on one CPU.
template <typename Load>
void SpinUntilEqual(const Load& load, uint32_t expected)
{
    constexpr uint32_t kSpinsBeforeYield = 1000;
    for (uint32_t spins = 0; load() != expected; ++spins) {
        if (spins >= kSpinsBeforeYield) std::this_thread::yield();
    }
}

TEST(TtReleaseLogRaceTest, AnnouncedEntryIsComplete)
{
    // The writer waits until the reader has judged a release, so no entry is
    // replaced: every read of an announced entry must succeed (LLD 3.2 (5)).
    constexpr uint32_t kReleases = 200000;
    auto ring = std::make_unique<TtReleaseRing>();
    std::atomic<uint32_t> acknowledged{0};
    uint32_t incomplete = 0;

    std::thread writer([&] {
        for (uint32_t seq = 1; seq <= kReleases; ++seq) {
            LogDerived(*ring);
            SpinUntilEqual([&] { return acknowledged.load(); }, seq);
        }
    });
    for (uint32_t seq = 1; seq <= kReleases; ++seq) {
        SpinUntilEqual([&] { return ring->head_seq(); }, seq);
        TtReleaseEntry e;
        if (!ring->read(seq, &e) || !IsDerived(e, seq)) ++incomplete;
        acknowledged.store(seq);
    }
    writer.join();

    EXPECT_EQ(incomplete, 0u);
}

}  // namespace
