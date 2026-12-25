// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Feature 013 P1: the release step that both Timer Master modes share
// (LLD-013 §3.2 and §6). The SHM is a plain struct; no futex is involved.

#include <gtest/gtest.h>

#include <cstdint>
#include <cstring>
#include <memory>

#include "tt_release_publish.h"

namespace {

using timpani::node::tt_publish_release;
using timpani::node::TtReleaseEntry;
using timpani::node::TtReleaseLog;

constexpr uint32_t kIdx = 4;
constexpr uint32_t kOtherIdx = 5;
constexpr uint64_t kDeadlineNs = 1700000037000000000ULL;
constexpr uint64_t kPeriodNs = 10000000ULL;

class TtReleasePublish : public ::testing::Test
{
  protected:
    void SetUp() override
    {
        std::memset(&shm_, 0, sizeof(shm_));
        ttsched_shm_reset(&shm_);
        publish_table();
    }

    // One table publication as the legacy mode does it: every counter goes up
    // by one without a release. Returns the stable generation.
    uint32_t publish_table()
    {
        const uint32_t publishing = ttsched_shm_begin_publish(&shm_);
        for (uint32_t i = 0; i < TIMPANI_MAX_TASKS; ++i) {
            __atomic_fetch_add(&shm_.tasks[i].counter, 1u, __ATOMIC_SEQ_CST);
        }
        return ttsched_shm_end_publish(&shm_, publishing);
    }

    TtReleaseEntry entry(uint32_t idx, uint32_t seq) const
    {
        TtReleaseEntry out;
        EXPECT_TRUE(log_->ring(idx).read(seq, &out)) << "seq " << seq;
        return out;
    }

    timpani_ttsched_shm shm_;
    std::unique_ptr<TtReleaseLog> log_ = std::make_unique<TtReleaseLog>();
};

TEST_F(TtReleasePublish, LogEntryEqualsTheReleaseRecord)
{
    // Arrange
    const uint32_t generation = publish_table();

    // Act
    const uint32_t counter =
        tt_publish_release(&shm_, log_.get(), kIdx, kDeadlineNs);

    // Assert
    ASSERT_EQ(log_->ring(kIdx).head_seq(), 1u);
    const TtReleaseEntry logged = entry(kIdx, 1);
    EXPECT_EQ(logged.counter, counter);
    EXPECT_EQ(logged.counter, shm_.releases[kIdx].counter);
    EXPECT_EQ(logged.counter, shm_.tasks[kIdx].counter);
    EXPECT_EQ(logged.tt_gen, generation);
    EXPECT_EQ(logged.t_dl_ns, kDeadlineNs);
    EXPECT_EQ(logged.t_dl_ns, shm_.releases[kIdx].deadline_ns);
}

TEST_F(TtReleasePublish, NullLogStillPublishes)
{
    // Arrange
    const uint32_t before = shm_.tasks[kIdx].counter;

    // Act
    const uint32_t counter =
        tt_publish_release(&shm_, nullptr, kIdx, kDeadlineNs);

    // Assert
    EXPECT_EQ(counter, before + 1u);
    EXPECT_EQ(shm_.tasks[kIdx].counter, counter);
    EXPECT_EQ(shm_.releases[kIdx].counter, counter);
    EXPECT_EQ(shm_.releases[kIdx].deadline_ns, kDeadlineNs);
}

TEST_F(TtReleasePublish, EachReleaseIsOneEntry)
{
    // Arrange
    constexpr uint32_t kReleases = 3;

    // Act
    for (uint32_t i = 0; i < kReleases; ++i) {
        tt_publish_release(&shm_, log_.get(), kIdx,
                           kDeadlineNs + i * kPeriodNs);
    }

    // Assert
    EXPECT_EQ(log_->ring(kIdx).head_seq(), kReleases);
    EXPECT_EQ(log_->ring(kOtherIdx).head_seq(), 0u);
    const uint32_t first = entry(kIdx, 1).counter;
    for (uint32_t i = 0; i < kReleases; ++i) {
        EXPECT_EQ(entry(kIdx, i + 1).counter, first + i);
        EXPECT_EQ(entry(kIdx, i + 1).t_dl_ns, kDeadlineNs + i * kPeriodNs);
    }
}

TEST_F(TtReleasePublish, CounterStepOfATablePublicationIsNotLogged)
{
    // Arrange
    const uint32_t before =
        tt_publish_release(&shm_, log_.get(), kIdx, kDeadlineNs);

    // Act
    const uint32_t generation = publish_table();
    const uint32_t head_after_table = log_->ring(kIdx).head_seq();
    tt_publish_release(&shm_, log_.get(), kIdx, kDeadlineNs + kPeriodNs);

    // Assert: the counter has a gap, the log sequence has none.
    EXPECT_EQ(head_after_table, 1u);
    EXPECT_EQ(log_->ring(kIdx).head_seq(), 2u);
    EXPECT_EQ(entry(kIdx, 2).counter, before + 2u);
    EXPECT_EQ(entry(kIdx, 2).tt_gen, generation);
}

}  // namespace
