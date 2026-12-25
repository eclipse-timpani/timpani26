// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

#include <array>
#include <atomic>
#include <cstdint>

extern "C" {
#include "../../sample-apps/src/libttsched.h"  // TIMPANI_MAX_TASKS
}

/*
 * TT release log (feature 013 P1, LLD-013 §2.1 and §3.2). Private memory of
 * timpani-n, not an ABI. Timer Master writes one entry per release; the
 * deadline monitor reads it. No lock, system call or allocation in any
 * method, so the release path may call log_release().
 *
 * Ordering (LLD-013 §3.1): the odd word may be stored relaxed, because every
 * later store of the entry is a release store and every load of a reader is an
 * acquire load. A reader that sees one new field therefore also sees the odd
 * word (or a newer one) in its second word load and drops the entry.
 */

namespace timpani {
namespace node {

/// Releases kept per task. Candidate; power of two (LLD 4.3).
constexpr uint32_t REL_LOG_DEPTH = 16;

static_assert(REL_LOG_DEPTH != 0 && (REL_LOG_DEPTH & (REL_LOG_DEPTH - 1)) == 0,
              "the ring position is consistent at the 32-bit wrap of the "
              "sequence number only for a power of two");
static_assert(std::atomic<uint32_t>::is_always_lock_free &&
                  std::atomic<uint64_t>::is_always_lock_free,
              "the release path must not take a hidden lock");

struct TtReleaseEntry {
    uint32_t counter = 0;
    uint32_t tt_gen = 0;
    uint64_t t_dl_ns = 0;  ///< CLOCK_TAI
};

struct TtReleaseRecord {
    std::atomic<uint64_t> seq_word{0};  ///< seq << 1, low bit = being written
    std::atomic<uint32_t> counter{0};
    std::atomic<uint32_t> tt_gen{0};
    std::atomic<uint64_t> t_dl_ns{0};
};

static_assert(sizeof(TtReleaseRecord) == 24, "LLD-013 §2.1: 24 bytes");

/**
 * @brief Ring of one task. One writer at a time; the monitor is the only
 * reader.
 *
 * The sequence number starts at 1, goes up by one per logged release and is
 * never reset, also not when the task index gets another owner. It wraps at
 * 32 bits, so callers compare it only as a signed difference.
 */
class TtReleaseRing
{
  public:
    /// The five steps of LLD 3.2 for sequence number head_seq() + 1.
    void log_release(uint32_t counter, uint32_t tt_gen,
                     uint64_t t_dl_ns) noexcept
    {
        // Only the writer changes head_seq_, so it may read it relaxed.
        const uint32_t seq = head_seq_.load(std::memory_order_relaxed) + 1u;
        begin_entry(seq);
        store_release_id(seq, counter, tt_gen);
        store_deadline(seq, t_dl_ns);
        end_entry(seq);
        store_head(seq);
    }

    /// One attempt. False when the entry of @seq was replaced; @out is then
    /// unchanged. @seq must be a logged sequence number (1 is the first).
    bool read(uint32_t seq, TtReleaseEntry* out) const noexcept
    {
        const TtReleaseRecord& rec = ring_[seq % REL_LOG_DEPTH];
        const uint64_t word = rec.seq_word.load(std::memory_order_acquire);
        TtReleaseEntry entry;
        entry.counter = rec.counter.load(std::memory_order_acquire);
        entry.tt_gen = rec.tt_gen.load(std::memory_order_acquire);
        entry.t_dl_ns = rec.t_dl_ns.load(std::memory_order_acquire);
        if (word != complete_word(seq) ||
            rec.seq_word.load(std::memory_order_acquire) != word) {
            return false;
        }
        *out = entry;
        return true;
    }

    /// Sequence number of the newest complete entry; 0 before the first
    /// release.
    uint32_t head_seq() const noexcept
    {
        return head_seq_.load(std::memory_order_acquire);
    }

    // The single steps, public so that a test can stop between them.

    /// (1) Odd word: the entry is being written.
    void begin_entry(uint32_t seq) noexcept
    {
        record(seq).seq_word.store(complete_word(seq) | WRITING,
                                   std::memory_order_relaxed);
    }
    /// (2) Identity of the release.
    void store_release_id(uint32_t seq, uint32_t counter,
                          uint32_t tt_gen) noexcept
    {
        TtReleaseRecord& rec = record(seq);
        rec.counter.store(counter, std::memory_order_release);
        rec.tt_gen.store(tt_gen, std::memory_order_release);
    }
    /// (3) Absolute deadline.
    void store_deadline(uint32_t seq, uint64_t t_dl_ns) noexcept
    {
        record(seq).t_dl_ns.store(t_dl_ns, std::memory_order_release);
    }
    /// (4) Even word: the entry is complete.
    void end_entry(uint32_t seq) noexcept
    {
        record(seq).seq_word.store(complete_word(seq),
                                   std::memory_order_release);
    }
    /// (5) Announces the entry to the monitor.
    void store_head(uint32_t seq) noexcept
    {
        head_seq_.store(seq, std::memory_order_release);
    }

  private:
    static constexpr uint64_t WRITING = 1u;

    static constexpr uint64_t complete_word(uint32_t seq) noexcept
    {
        // Widened first: a 32-bit shift would lose the top bit.
        return static_cast<uint64_t>(seq) << 1;
    }
    TtReleaseRecord& record(uint32_t seq) noexcept
    {
        return ring_[seq % REL_LOG_DEPTH];
    }

    std::array<TtReleaseRecord, REL_LOG_DEPTH> ring_;
    std::atomic<uint32_t> head_seq_{0};
};

/// One ring per task index. Allocated once at start; the size is fixed.
class TtReleaseLog
{
  public:
    TtReleaseLog() = default;
    TtReleaseLog(const TtReleaseLog&) = delete;
    TtReleaseLog& operator=(const TtReleaseLog&) = delete;

    /// @idx must be < TIMPANI_MAX_TASKS (callers hold a valid SHM index).
    TtReleaseRing& ring(uint32_t idx) noexcept { return rings_[idx]; }
    const TtReleaseRing& ring(uint32_t idx) const noexcept
    {
        return rings_[idx];
    }

  private:
    std::array<TtReleaseRing, TIMPANI_MAX_TASKS> rings_;
};

}  // namespace node
}  // namespace timpani
