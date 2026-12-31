// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

// DDR-009 Phase 0 (LLD-009 4.3): the L1 gate of Pipeline members, run on the
// resident Timer Master thread. It reads /timpani_ttsched and writes only
// /timpani_data. No allocation, blocking lock, logging or system call other
// than FUTEX_WAKE.

#include <array>
#include <atomic>
#include <cstdint>

extern "C" {
#include "../../sample-apps/src/libttsched.h"
}
#include "../../sample-apps/src/timpani_data_shm_proto.h"

namespace timpani {
namespace node {
namespace phase0 {

enum class PipelineRole : uint8_t {
    kNone,       // ordinary TT task
    kSource,     // released by the Timer Master with a new job token
    kSuccessor,  // released once all of its predecessors are ready
};

// The published 009 object as the RT thread sees it. The owner writes every
// field before it sets enabled; afterwards only the RT thread writes
// source_ordinal.
struct PipelineRuntime {
    volatile struct timpani_data_shm* shm = nullptr;
    uint64_t instance_id = 0;
    uint64_t publication_generation = 0;  // final, even
    uint64_t schedule_generation = 0;     // bound /timpani_ttsched generation
    std::atomic<bool> enabled{false};
    // Source releases skipped because the previous job was still open.
    std::atomic<uint64_t> source_overruns{0};
    std::array<uint32_t, TIMPANI_DATA_MAX_TASKS> source_ordinal{};
};

// Role of a TT task with the 009 slot @slot.
inline PipelineRole pipeline_role(const struct timpani_data_slot& slot) noexcept
{
    if (!timpani_data_slot_is_member(&slot)) return PipelineRole::kNone;
    return slot.required_mask == 0U ? PipelineRole::kSource
                                    : PipelineRole::kSuccessor;
}

// True while the 011/009 pair the runtime was published for is current.
inline bool pipeline_pair_valid(
    const PipelineRuntime& rt,
    const volatile struct timpani_ttsched_shm* tt) noexcept
{
    const volatile struct timpani_data_header& header = rt.shm->header;
    return timpani_data_ld32(&header.magic) == TIMPANI_DATA_MAGIC &&
           timpani_data_ld64(&header.publication_generation) ==
               rt.publication_generation &&
           timpani_data_ld64(&header.instance_id) == rt.instance_id &&
           timpani_data_ld64(&header.schedule_generation) ==
               rt.schedule_generation &&
           __atomic_load_n(&tt->magic, __ATOMIC_ACQUIRE) ==
               TIMPANI_TTSCHED_MAGIC &&
           __atomic_load_n(&tt->generation, __ATOMIC_ACQUIRE) ==
               rt.schedule_generation;
}

// One scheduled TT slot of a Pipeline member. release() publishes the 011
// release (and wakes a Source); it runs with the publication guard held and
// only if the member may run now. A Successor is then woken on its 009
// dispatch counter, after the 011 release exists (LLD-009 4.3.2, 4.3.3).
template <typename Release>
inline void pipeline_fire(PipelineRuntime& rt,
                          const volatile struct timpani_ttsched_shm* tt,
                          PipelineRole role, uint32_t idx,
                          Release&& release) noexcept
{
    if (!rt.enabled.load(std::memory_order_acquire) ||
        idx >= TIMPANI_DATA_MAX_TASKS || !pipeline_pair_valid(rt, tt)) {
        return;
    }
    auto* shm = const_cast<struct timpani_data_shm*>(rt.shm);
    if (timpani_data_commit_enter(shm) != 0) return;
    if (pipeline_pair_valid(rt, tt)) {
        volatile struct timpani_data_slot& slot = rt.shm->pipeline[idx];
        if (role == PipelineRole::kSource) {
            // FREE -> PUBLISHED(k). A Source still busy with its previous job
            // keeps it and this period is skipped.
            uint64_t state = timpani_data_ld64(&slot.ready_state);
            const uint32_t token = rt.source_ordinal[idx];
            if (timpani_data_source_state(state) ==
                    TIMPANI_DATA_SOURCE_STATE_FREE &&
                timpani_data_cas64(
                    &slot.ready_state, &state,
                    timpani_data_source_word(
                        token, TIMPANI_DATA_SOURCE_STATE_PUBLISHED))) {
                rt.source_ordinal[idx] = token + 1U;
                release();
            } else {
                rt.source_overruns.fetch_add(1, std::memory_order_relaxed);
            }
        } else if (role == PipelineRole::kSuccessor) {
            const uint32_t ready = timpani_data_ready_sequence(
                timpani_data_ld64(&slot.ready_state));
            const uint32_t dispatched =
                timpani_data_ld32(&slot.dispatch_counter);
            if (timpani_data_counter_ahead(ready, dispatched)) {
                release();
                __atomic_store_n(&slot.dispatch_counter, dispatched + 1U,
                                 __ATOMIC_RELEASE);
                timpani_data_wake(const_cast<uint32_t*>(&slot.dispatch_counter),
                                  1);
            }
        }
    }
    timpani_data_commit_exit(shm);
}

}  // namespace phase0
}  // namespace node
}  // namespace timpani
