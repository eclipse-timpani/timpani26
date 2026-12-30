// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

#include <array>
#include <atomic>
#include <cstddef>
#include <cstdint>

extern "C" {
#include "../../sample-apps/src/libttsched.h"  // TIMPANI_MAX_TASKS
}

namespace timpani {
namespace node {

static_assert(std::atomic<uint32_t>::is_always_lock_free &&
                  std::atomic<uint64_t>::is_always_lock_free,
              "the monitor thread must not take a hidden lock");

/// Attempts of a reader that is not real-time to get one consistent view.
/// Candidate.
constexpr uint32_t STATS_READ_TRIES = 8;

/// Counters of one owner of a task index (LLD-013 §2.4).
struct TtCounters {
    uint32_t released = 0;
    uint32_t on_time = 0;
    uint32_t late = 0;
    uint32_t expired = 0;
    uint32_t unjudged = 0;
    uint32_t closed_by_update = 0;
    uint32_t unbound = 0;

    uint32_t missed() const noexcept { return late + expired; }
};
inline bool operator==(const TtCounters& a, const TtCounters& b) noexcept
{
    return a.released == b.released && a.on_time == b.on_time &&
           a.late == b.late && a.expired == b.expired &&
           a.unjudged == b.unjudged &&
           a.closed_by_update == b.closed_by_update && a.unbound == b.unbound;
}

/// What the reporter sees of one task.
struct TtTaskView {
    uint32_t owner_epoch = 0;
    bool retired = false;
    TtCounters counters;      ///< of owner_epoch
    uint32_t prev_epoch = 0;  ///< owner that left last, 0 = none
    TtCounters prev;          ///< its counters
};
inline bool operator==(const TtTaskView& a, const TtTaskView& b) noexcept
{
    return a.owner_epoch == b.owner_epoch && a.retired == b.retired &&
           a.counters == b.counters && a.prev_epoch == b.prev_epoch &&
           a.prev == b.prev;
}

/**
 * @brief Sequence-locked copy of a TtTaskView. Writer: monitor thread only.
 *
 * The writer never waits for a reader. Ordering as in LLD-013 §3.1: the odd
 * sequence value may be stored relaxed, because every later store is a release
 * store and every load of a reader is an acquire load.
 */
class TtTaskStats
{
  public:
    TtTaskStats() noexcept
    {
        // Explicit, so that the start value does not depend on how the
        // standard library initializes an array of atomics in C++17.
        for (auto& word : words_) word.store(0, std::memory_order_relaxed);
    }

    void publish(const TtTaskView& view) noexcept
    {
        const Words words = pack(view);
        begin_write();
        for (std::size_t i = 0; i < words.size(); ++i) {
            words_[i].store(words[i], std::memory_order_release);
        }
        end_write();
    }

    /// One attempt. False while a write is open or when the view changed;
    /// @out is then unchanged.
    bool try_read(TtTaskView* out) const noexcept
    {
        const uint64_t seq = stat_seq_.load(std::memory_order_acquire);
        Words words{};
        for (std::size_t i = 0; i < words.size(); ++i) {
            words[i] = words_[i].load(std::memory_order_acquire);
        }
        if ((seq & WRITING) != 0 ||
            stat_seq_.load(std::memory_order_acquire) != seq) {
            return false;
        }
        *out = unpack(words);
        return true;
    }

    /// Up to STATS_READ_TRIES attempts; false when none was consistent. For a
    /// reader that is not real-time.
    bool read(TtTaskView* out) const noexcept
    {
        for (uint32_t i = 0; i < STATS_READ_TRIES; ++i) {
            if (try_read(out)) return true;
        }
        return false;
    }

    // Used by publish(); public so that a test can stop inside a write.
    void begin_write() noexcept
    {
        stat_seq_.store(stat_seq_.load(std::memory_order_relaxed) + 1u,
                        std::memory_order_relaxed);
    }
    void end_write() noexcept
    {
        stat_seq_.store(stat_seq_.load(std::memory_order_relaxed) + 1u,
                        std::memory_order_release);
    }

  private:
    static constexpr uint64_t WRITING = 1u;
    static constexpr std::size_t COUNTER_WORDS =
        sizeof(TtCounters) / sizeof(uint32_t);
    // Order: owner_epoch, retired, counters, prev_epoch, prev.
    static constexpr std::size_t COUNTERS_AT = 2;
    static constexpr std::size_t PREV_EPOCH_AT = COUNTERS_AT + COUNTER_WORDS;
    static constexpr std::size_t PREV_AT = PREV_EPOCH_AT + 1;
    static constexpr std::size_t VIEW_WORDS = PREV_AT + COUNTER_WORDS;
    static_assert(COUNTER_WORDS == 7 && VIEW_WORDS == 17,
                  "pack() and unpack() must cover every field");

    using Words = std::array<uint32_t, VIEW_WORDS>;

    static void pack_counters(const TtCounters& c, Words& words,
                              std::size_t at) noexcept
    {
        words[at] = c.released;
        words[at + 1] = c.on_time;
        words[at + 2] = c.late;
        words[at + 3] = c.expired;
        words[at + 4] = c.unjudged;
        words[at + 5] = c.closed_by_update;
        words[at + 6] = c.unbound;
    }
    static TtCounters unpack_counters(const Words& words,
                                      std::size_t at) noexcept
    {
        TtCounters c;
        c.released = words[at];
        c.on_time = words[at + 1];
        c.late = words[at + 2];
        c.expired = words[at + 3];
        c.unjudged = words[at + 4];
        c.closed_by_update = words[at + 5];
        c.unbound = words[at + 6];
        return c;
    }
    static Words pack(const TtTaskView& view) noexcept
    {
        Words words{};
        words[0] = view.owner_epoch;
        words[1] = view.retired ? 1u : 0u;
        pack_counters(view.counters, words, COUNTERS_AT);
        words[PREV_EPOCH_AT] = view.prev_epoch;
        pack_counters(view.prev, words, PREV_AT);
        return words;
    }
    static TtTaskView unpack(const Words& words) noexcept
    {
        TtTaskView view;
        view.owner_epoch = words[0];
        view.retired = words[1] != 0;
        view.counters = unpack_counters(words, COUNTERS_AT);
        view.prev_epoch = words[PREV_EPOCH_AT];
        view.prev = unpack_counters(words, PREV_AT);
        return view;
    }

    std::atomic<uint64_t> stat_seq_{0};
    std::array<std::atomic<uint32_t>, VIEW_WORDS> words_;
};

/// Published counters of all task indexes.
class TtMonitorStats
{
  public:
    TtMonitorStats() = default;
    TtMonitorStats(const TtMonitorStats&) = delete;
    TtMonitorStats& operator=(const TtMonitorStats&) = delete;

    /// @idx must be < TIMPANI_MAX_TASKS.
    TtTaskStats& task(uint32_t idx) noexcept { return tasks_[idx]; }
    const TtTaskStats& task(uint32_t idx) const noexcept { return tasks_[idx]; }

  private:
    std::array<TtTaskStats, TIMPANI_MAX_TASKS> tasks_;
};

}  // namespace node
}  // namespace timpani
