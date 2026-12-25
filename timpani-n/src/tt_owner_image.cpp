// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#include "tt_owner_image.h"

#include <algorithm>
#include <array>
#include <cstddef>
#include <limits>
#include <sstream>

namespace timpani {
namespace node {

bool tt_task_monitorable(const std::vector<TtSlotTiming>& slots,
                         uint64_t hyperperiod_ns)
{
    if (slots.empty() || hyperperiod_ns == 0) return false;

    uint64_t max_deadline = 0;
    uint64_t min_spacing = std::numeric_limits<uint64_t>::max();
    for (size_t i = 0; i < slots.size(); ++i) {
        const TtSlotTiming& slot = slots[i];
        // The release after the last slot is the first slot of the next
        // hyperperiod.
        const bool is_last = i + 1 == slots.size();
        const TtSlotTiming& next = is_last ? slots.front() : slots[i + 1];
        const uint64_t next_offset =
            next.offset_ns + (is_last ? hyperperiod_ns : 0);

        // Two releases at one time have no order. This also keeps the
        // spacing away from 0 for the division below.
        if (next_offset <= slot.offset_ns) return false;
        // The scan judges in release order and stops at the first open Job.
        if (next_offset + next.deadline_ns < slot.offset_ns + slot.deadline_ns)
            return false;

        min_spacing = std::min(min_spacing, next_offset - slot.offset_ns);
        max_deadline = std::max(max_deadline, slot.deadline_ns);
    }

    const uint64_t open_releases = max_deadline / min_spacing +
                                   (max_deadline % min_spacing != 0 ? 1 : 0);
    return open_releases <= REL_LOG_DEPTH - PRECONDITION_MARGIN;
}

TtOwnerImage tt_build_owner_image(const std::vector<TtTableSlot>& slots,
                                  uint64_t hyperperiod_ns)
{
    TtOwnerImage image{};
    std::array<std::vector<TtSlotTiming>, TIMPANI_MAX_TASKS> timings;
    for (const TtTableSlot& slot : slots) {
        if (slot.shm_idx >= TIMPANI_MAX_TASKS) continue;
        std::vector<TtSlotTiming>& timing = timings[slot.shm_idx];
        if (timing.empty()) {
            TtSlotOwner& owner = image[slot.shm_idx];
            owner.workload_hash = slot.workload_hash;
            owner.task_hash = slot.task_hash;
        }
        timing.push_back({slot.offset_ns, slot.deadline_ns});
    }
    for (size_t i = 0; i < image.size(); ++i) {
        if (timings[i].empty()) continue;  // stays FREE
        image[i].state = tt_task_monitorable(timings[i], hyperperiod_ns)
                             ? TtSlotState::OWNED
                             : TtSlotState::NOT_MONITORABLE;
    }
    return image;
}

std::string tt_not_monitorable_text(const TtOwnerImage& image)
{
    std::ostringstream text;
    const char* separator = "TT tasks not monitorable:";
    for (size_t i = 0; i < image.size(); ++i) {
        const TtSlotOwner& owner = image[i];
        if (owner.state != TtSlotState::NOT_MONITORABLE) continue;
        text << separator << " slot[" << std::dec << i << "] task=0x"
             << std::hex << owner.task_hash << " workload=0x"
             << owner.workload_hash;
        separator = ",";
    }
    return text.str();
}

}  // namespace node
}  // namespace timpani
