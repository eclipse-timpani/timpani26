// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#include <gtest/gtest.h>

#include <atomic>
#include <cstdint>
#include <memory>
#include <string>
#include <thread>

#include "tt_jitter_stats.h"

namespace timpani {
namespace node {
namespace {

constexpr int64_t BLOCK = TT_JITTER_BLOCK_SAMPLES;

// One recorder is about 32 KiB, so the tests keep it on the heap.
std::unique_ptr<TtJitterRecorder> make_recorder()
{
    return std::make_unique<TtJitterRecorder>();
}

void record_range(TtJitterRecorder& recorder, int64_t first, size_t count)
{
    for (size_t i = 0; i < count; ++i) {
        recorder.record(first + static_cast<int64_t>(i));
    }
}

TEST(TtJitterRecorderTest, GivesNoBlockBeforeItIsFull)
{
    auto recorder = make_recorder();
    TtJitterBlock block;

    record_range(*recorder, 0, TT_JITTER_BLOCK_SAMPLES - 1);
    EXPECT_FALSE(recorder->take_block(&block));

    recorder->record(BLOCK - 1);
    ASSERT_TRUE(recorder->take_block(&block));
    EXPECT_EQ(block.front(), 0);
    EXPECT_EQ(block.back(), BLOCK - 1);
    EXPECT_FALSE(recorder->take_block(&block));
}

TEST(TtJitterRecorderTest, DropsAndCountsSamplesWhileNobodyReads)
{
    auto recorder = make_recorder();
    constexpr size_t capacity = TT_JITTER_BLOCKS * TT_JITTER_BLOCK_SAMPLES;

    record_range(*recorder, 0, capacity);
    EXPECT_EQ(recorder->take_dropped(), 0u);
    record_range(*recorder, 900000, 7);

    EXPECT_EQ(recorder->take_dropped(), 7u);
    EXPECT_EQ(recorder->take_dropped(), 0u);
    TtJitterBlock block;
    for (size_t i = 0; i < TT_JITTER_BLOCKS; ++i) {
        ASSERT_TRUE(recorder->take_block(&block));
        EXPECT_EQ(block.front(),
                  static_cast<int64_t>(i * TT_JITTER_BLOCK_SAMPLES));
    }
    EXPECT_FALSE(recorder->take_block(&block));
}

TEST(TtJitterRecorderTest, RecordsAgainAfterABlockWasTaken)
{
    auto recorder = make_recorder();
    TtJitterBlock block;
    record_range(*recorder, 0, TT_JITTER_BLOCKS * TT_JITTER_BLOCK_SAMPLES + 5);
    ASSERT_TRUE(recorder->take_block(&block));

    record_range(*recorder, 500000, TT_JITTER_BLOCK_SAMPLES);

    for (size_t i = 0; i < TT_JITTER_BLOCKS; ++i) {
        ASSERT_TRUE(recorder->take_block(&block));
    }
    EXPECT_EQ(block.front(), 500000);
    EXPECT_EQ(block.back(), 500000 + BLOCK - 1);
    EXPECT_EQ(recorder->take_dropped(), 5u);
}

TEST(TtJitterRecorderTest, NewRunDiscardsThePartialBlock)
{
    auto recorder = make_recorder();
    TtJitterBlock block;
    record_range(*recorder, 0, 400);

    recorder->begin_run({});
    record_range(*recorder, 7000, TT_JITTER_BLOCK_SAMPLES);

    ASSERT_TRUE(recorder->take_block(&block));
    EXPECT_EQ(block.front(), 7000);
}

TEST(TtJitterRecorderTest, GivesTheNewestRunStartOnce)
{
    auto recorder = make_recorder();
    TtRunStart start;
    EXPECT_FALSE(recorder->take_run_start(&start));

    recorder->begin_run({1000, 0});
    recorder->begin_run({2000, 3});

    ASSERT_TRUE(recorder->take_run_start(&start));
    EXPECT_EQ(start.start_ns, 2000u);
    EXPECT_EQ(start.skipped_periods, 3u);
    EXPECT_FALSE(recorder->take_run_start(&start));
}

TEST(TtJitterRecorderTest, ReaderThreadGetsWholeBlocksInOrder)
{
    auto recorder = make_recorder();
    constexpr int64_t samples = 400 * BLOCK;
    std::atomic<bool> is_done{false};
    std::thread writer([&recorder, &is_done]() {
        for (int64_t i = 0; i < samples; ++i) recorder->record(i);
        is_done.store(true);
    });

    uint64_t taken = 0;
    uint64_t dropped = 0;
    int64_t last = -1;
    bool is_last_pass = false;
    TtJitterBlock block;
    while (true) {
        while (recorder->take_block(&block)) {
            ASSERT_GT(block.front(), last);
            for (size_t i = 1; i < block.size(); ++i) {
                ASSERT_EQ(block[i], block[i - 1] + 1);
            }
            last = block.back();
            taken += block.size();
        }
        dropped += recorder->take_dropped();
        if (is_last_pass) break;
        is_last_pass = is_done.load();
    }
    writer.join();

    // After a drop the last block may stay partly filled.
    const uint64_t accounted = taken + dropped;
    EXPECT_LE(accounted, static_cast<uint64_t>(samples));
    EXPECT_GT(accounted, static_cast<uint64_t>(samples - BLOCK));
}

TEST(TtJitterReportTest, FormatsStatisticsAndHistogram)
{
    // 990 samples of 1..990 ns, then 9 of 15 us and 1 of -250 us.
    TtJitterBlock block;
    for (size_t i = 0; i < 990; ++i) block[i] = static_cast<int64_t>(i) + 1;
    for (size_t i = 990; i < 999; ++i) block[i] = 15000;
    block[999] = -250000;

    const std::string text = format_tt_jitter_report(2, block);

    EXPECT_EQ(text,
              "\n[CPU2] Timer Master Wakeup Jitter (CLOCK_REALTIME ABSTIME):\n"
              "  Samples: 1000\n"
              "  Min: -250000 ns\n"
              "  Max: 15000 ns\n"
              "  Avg: 375 ns\n"
              "  P99: 990 ns\n"
              "  P999: 15000 ns\n"
              "\n[CPU2] Histogram (10us buckets, absolute jitter):\n"
              "  0us - 10us: 990\n"
              "  10us - 20us: 9\n"
              "  20us - 30us: 0\n"
              "  30us - 40us: 0\n"
              "  40us - 50us: 0\n"
              "  50us - 60us: 0\n"
              "  60us - 70us: 0\n"
              "  70us - 80us: 0\n"
              "  80us - 90us: 0\n"
              "  90us - 100us: 0\n"
              "  > 100us outliers: 1\n"
              "[CPU2] Measurement complete. Continuing...\n");
}

TEST(TtJitterReportTest, FormatsTheRunStart)
{
    EXPECT_EQ(format_tt_run_start(3, {5000, 0}),
              "[TimerMaster:CPU3] Hyperperiod start time set: 5 us\n");
    EXPECT_EQ(format_tt_run_start(3, {5000, 11}),
              "[TimerMaster:CPU3] Catch-up applied: jumped 11 periods into "
              "the future.\n"
              "[TimerMaster:CPU3] Hyperperiod start time set: 5 us\n");
}

}  // namespace
}  // namespace node
}  // namespace timpani
