// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

#include <array>
#include <atomic>
#include <cstdint>

extern "C" {
#include "../../sample-apps/src/libttsched.h"  // TIMPANI_MAX_TASKS
}

namespace timpani {
namespace node {

static_assert(std::atomic<uint32_t>::is_always_lock_free &&
                  std::atomic<uint64_t>::is_always_lock_free,
              "the monitor reads the owner table without a lock");

enum class TtSlotState : uint32_t {
    FREE = 0,
    OWNED = 1,
    NOT_MONITORABLE = 2  ///< owned, but a precondition of LLD 4.3 fails
};

/// Input of one publication for one slot. The hashes of a FREE slot are 0.
struct TtSlotOwner {
    TtSlotState state = TtSlotState::FREE;
    uint64_t workload_hash = 0;
    uint64_t task_hash = 0;
};
using TtOwnerImage = std::array<TtSlotOwner, TIMPANI_MAX_TASKS>;

/// One consistent table entry as a reader sees it.
struct TtOwnerView {
    uint32_t owner_epoch = 0;  ///< 0 = never owned
    TtSlotState state = TtSlotState::FREE;
    uint32_t since_gen = 0;
    uint64_t workload_hash = 0;
    uint64_t task_hash = 0;
};

/**
 * @brief Owner of every task index (feature 013 P1, LLD-013 §2.2).
 *
 * Writers (publish, retire_workload) are serialized by the caller:
 * schedule_mutex_ in the legacy mode, phase0_mutex_ in the Phase 0 mode.
 * No lock and no allocation in any method.
 *
 * Every entry is written under its own sequence word with the ordering of
 * LLD-013 §3.1: the odd word may be stored relaxed, because every later store
 * is a release store and every load of a reader is an acquire load.
 */
class TtOwnerTable
{
  public:
    TtOwnerTable() = default;
    TtOwnerTable(const TtOwnerTable&) = delete;
    TtOwnerTable& operator=(const TtOwnerTable&) = delete;

    /// Writes the entries for @tt_gen (the even TT publication generation that
    /// will become stable), then stores tt_gen. Per slot:
    /// - same workload and task hash, both not FREE, no retire mark:
    ///   owner_epoch and since_gen stay (a change between OWNED and
    ///   NOT_MONITORABLE is not an owner change);
    /// - FREE to FREE: nothing changes;
    /// - else owner_epoch + 1 and since_gen = tt_gen.
    /// A slot whose content does not change is not written.
    void publish(uint32_t tt_gen, const TtOwnerImage& image) noexcept
    {
        for (uint32_t i = 0; i < TIMPANI_MAX_TASKS; ++i) {
            publish_slot(i, tt_gen, image[i]);
        }
        tt_gen_.store(tt_gen, std::memory_order_release);
    }

    /// Retire mark for every slot that is not FREE and has @workload_hash.
    /// Returns the number of marked slots; 0 for an unknown hash.
    /// The mark needs no clearing: it holds only while it equals the
    /// owner_epoch, and the next publication raises the owner_epoch.
    uint32_t retire_workload(uint64_t workload_hash) noexcept
    {
        uint32_t marked = 0;
        for (Slot& slot : slots_) {
            if (own_state(slot) == TtSlotState::FREE ||
                slot.workload_hash.load(std::memory_order_relaxed) !=
                    workload_hash) {
                continue;
            }
            slot.retired_epoch.store(
                slot.owner_epoch.load(std::memory_order_relaxed),
                std::memory_order_release);
            ++marked;
        }
        return marked;
    }

    /// One attempt. False while the entry is written or when it changed; @out
    /// is then unchanged. @idx must be < TIMPANI_MAX_TASKS.
    bool read(uint32_t idx, TtOwnerView* out) const noexcept
    {
        const Slot& slot = slots_[idx];
        const uint64_t word = slot.seq_word.load(std::memory_order_acquire);
        TtOwnerView view;
        view.owner_epoch = slot.owner_epoch.load(std::memory_order_acquire);
        view.state = static_cast<TtSlotState>(
            slot.state.load(std::memory_order_acquire));
        view.since_gen = slot.since_gen.load(std::memory_order_acquire);
        view.workload_hash = slot.workload_hash.load(std::memory_order_acquire);
        view.task_hash = slot.task_hash.load(std::memory_order_acquire);
        if ((word & WRITING) != 0 ||
            slot.seq_word.load(std::memory_order_acquire) != word) {
            return false;
        }
        *out = view;
        return true;
    }

    /// False for owner_epoch 0: a slot that never had an owner has the same
    /// start value 0 in its retire mark.
    bool is_retired(uint32_t idx, uint32_t owner_epoch) const noexcept
    {
        const uint32_t mark =
            slots_[idx].retired_epoch.load(std::memory_order_acquire);
        return owner_epoch != 0 && mark == owner_epoch;
    }

    /// TT publication generation of the newest complete publication.
    uint32_t tt_gen() const noexcept
    {
        return tt_gen_.load(std::memory_order_acquire);
    }

    // Used by publish(); public so that a test can stop inside a write.
    void begin_slot_write(uint32_t idx) noexcept
    {
        std::atomic<uint64_t>& word = slots_[idx].seq_word;
        word.store(word.load(std::memory_order_relaxed) + 1u,
                   std::memory_order_relaxed);
    }
    void end_slot_write(uint32_t idx) noexcept
    {
        std::atomic<uint64_t>& word = slots_[idx].seq_word;
        word.store(word.load(std::memory_order_relaxed) + 1u,
                   std::memory_order_release);
    }

  private:
    static constexpr uint64_t WRITING = 1u;

    struct Slot {
        std::atomic<uint64_t> seq_word{0};  // odd while the entry is written
        std::atomic<uint32_t> owner_epoch{0};
        std::atomic<uint32_t> state{0};
        std::atomic<uint32_t> since_gen{0};
        std::atomic<uint32_t> retired_epoch{0};  // not under seq_word
        std::atomic<uint64_t> workload_hash{0};
        std::atomic<uint64_t> task_hash{0};
    };

    // Relaxed loads on the writer side are enough: the writers are serialized
    // and nobody else changes these fields.
    static TtSlotState own_state(const Slot& slot) noexcept
    {
        return static_cast<TtSlotState>(
            slot.state.load(std::memory_order_relaxed));
    }

    static bool is_same_owner(const Slot& slot,
                              const TtSlotOwner& next) noexcept
    {
        return slot.workload_hash.load(std::memory_order_relaxed) ==
                   next.workload_hash &&
               slot.task_hash.load(std::memory_order_relaxed) ==
                   next.task_hash &&
               slot.retired_epoch.load(std::memory_order_relaxed) !=
                   slot.owner_epoch.load(std::memory_order_relaxed);
    }

    void publish_slot(uint32_t idx, uint32_t tt_gen,
                      const TtSlotOwner& next) noexcept
    {
        Slot& slot = slots_[idx];
        const TtSlotState state = own_state(slot);
        const bool was_free = state == TtSlotState::FREE;
        const bool will_be_free = next.state == TtSlotState::FREE;
        if (was_free && will_be_free) return;

        const bool keeps_owner =
            !was_free && !will_be_free && is_same_owner(slot, next);
        if (keeps_owner && state == next.state) return;

        begin_slot_write(idx);
        if (!keeps_owner) {
            slot.owner_epoch.store(
                slot.owner_epoch.load(std::memory_order_relaxed) + 1u,
                std::memory_order_release);
            slot.since_gen.store(tt_gen, std::memory_order_release);
            slot.workload_hash.store(next.workload_hash,
                                     std::memory_order_release);
            slot.task_hash.store(next.task_hash, std::memory_order_release);
        }
        slot.state.store(static_cast<uint32_t>(next.state),
                         std::memory_order_release);
        end_slot_write(idx);
    }

    std::array<Slot, TIMPANI_MAX_TASKS> slots_;
    std::atomic<uint32_t> tt_gen_{0};
};

}  // namespace node
}  // namespace timpani
