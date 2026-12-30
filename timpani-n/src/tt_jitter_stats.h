// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

#include <array>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <string>

/*
 * Wake-up jitter statistics of the Timer Master (issue #130). The SCHED_FIFO
 * 99 thread that releases TT tasks must not write a log: a write that blocks
 * stops every release of its CPU. It only stores numbers here, and a non-RT
 * thread takes, formats and prints them.
 */

namespace timpani {
namespace node {

/// Samples of one report.
constexpr size_t TT_JITTER_BLOCK_SAMPLES = 1000;
/// Full blocks that can wait for the reader. With one read per second this
/// is enough for 3,000 releases per second on one CPU.
constexpr size_t TT_JITTER_BLOCKS = 4;

static_assert(std::atomic<uint64_t>::is_always_lock_free,
              "the release path must not take a hidden lock");

/// Lateness of each wake-up in ns, in the order of the releases.
using TtJitterBlock = std::array<int64_t, TT_JITTER_BLOCK_SAMPLES>;

/// Where a timer thread starts its first hyperperiod.
struct TtRunStart {
    uint64_t start_ns = 0;         ///< CLOCK_REALTIME
    uint64_t skipped_periods = 0;  ///< periods between the epoch and the start
};

/**
 * @brief Jitter samples of one CPU: one writer (the timer thread) and one
 * reader (a non-RT thread).
 *
 * begin_run() and record() take no lock and make no system call or
 * allocation. When the reader falls behind, new samples are dropped and
 * counted; the writer never waits.
 */
class TtJitterRecorder
{
  public:
    TtJitterRecorder() = default;
    TtJitterRecorder(const TtJitterRecorder&) = delete;
    TtJitterRecorder& operator=(const TtJitterRecorder&) = delete;

    /// Writer: a new timer thread starts. Discards the samples of a block
    /// that the previous thread did not fill. The caller must have joined
    /// that thread.
    void begin_run(const TtRunStart& start) noexcept
    {
        fill_ = 0;
        skipped_periods_.store(start.skipped_periods,
                               std::memory_order_relaxed);
        start_ns_.store(start.start_ns, std::memory_order_release);
    }

    /// Writer: one wake-up.
    void record(int64_t jitter_ns) noexcept
    {
        const uint64_t written = written_.load(std::memory_order_relaxed);
        if (written - taken_.load(std::memory_order_acquire) ==
            TT_JITTER_BLOCKS) {
            dropped_.fetch_add(1, std::memory_order_relaxed);
            return;
        }
        blocks_[written % TT_JITTER_BLOCKS][fill_] = jitter_ns;
        if (++fill_ < TT_JITTER_BLOCK_SAMPLES) return;
        fill_ = 0;
        written_.store(written + 1, std::memory_order_release);
    }

    /// Reader: the oldest full block. False when there is none; @out is then
    /// unchanged.
    bool take_block(TtJitterBlock* out) noexcept
    {
        const uint64_t taken = taken_.load(std::memory_order_relaxed);
        if (taken == written_.load(std::memory_order_acquire)) return false;
        *out = blocks_[taken % TT_JITTER_BLOCKS];
        taken_.store(taken + 1, std::memory_order_release);
        return true;
    }

    /// Reader: samples dropped since the last call.
    uint64_t take_dropped() noexcept
    {
        return dropped_.exchange(0, std::memory_order_relaxed);
    }

    /// Reader: the newest run start that was not taken yet. False when there
    /// is none. When two runs start during the call, skipped_periods can be
    /// that of the newer one, which the next call gives again.
    bool take_run_start(TtRunStart* out) noexcept
    {
        const uint64_t start_ns =
            start_ns_.exchange(0, std::memory_order_acquire);
        if (start_ns == 0) return false;
        out->start_ns = start_ns;
        out->skipped_periods = skipped_periods_.load(std::memory_order_relaxed);
        return true;
    }

  private:
    std::array<TtJitterBlock, TT_JITTER_BLOCKS> blocks_{};
    size_t fill_ = 0;  ///< samples in the current block; writer only
    std::atomic<uint64_t> written_{0};  ///< blocks filled so far
    std::atomic<uint64_t> taken_{0};    ///< blocks taken so far
    std::atomic<uint64_t> dropped_{0};
    std::atomic<uint64_t> start_ns_{0};  ///< 0: nothing to take
    std::atomic<uint64_t> skipped_periods_{0};
};

/// Statistics and histogram of one block, several lines. Not for an RT
/// thread.
std::string format_tt_jitter_report(uint32_t cpu, const TtJitterBlock& block);

/// The start of a run, one or two lines. Not for an RT thread.
std::string format_tt_run_start(uint32_t cpu, const TtRunStart& start);

}  // namespace node
}  // namespace timpani
