// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

#include <cstdint>
#include <string>
#include <vector>

#include "tt_owner_table.h"
#include "tt_release_log.h"

/*
 * Input of TtOwnerTable::publish() for one schedule table, with the
 * precondition check of the deadline monitor (feature 013 P1, LLD-013 §4.3).
 * Pure functions that both Timer Master modes share. They allocate, so they
 * run in the publication step and never on the release path.
 */

namespace timpani {
namespace node {

/// Log entries kept free for a late scan. Candidate (LLD 4.3).
constexpr uint32_t PRECONDITION_MARGIN = 4;

static_assert(PRECONDITION_MARGIN < REL_LOG_DEPTH,
              "no task would be monitorable");

/// One slot of the schedule table whose task has a task index.
struct TtTableSlot {
    uint32_t shm_idx = 0;
    uint64_t offset_ns = 0;
    uint64_t deadline_ns = 0;  ///< relative deadline D
    uint64_t workload_hash = 0;
    uint64_t task_hash = 0;
};

struct TtSlotTiming {
    uint64_t offset_ns;
    uint64_t deadline_ns;  ///< relative deadline D
};

/// @slots of one task in offset order. False for an empty list, hyperperiod
/// 0, spacing 0, a decreasing t_dl (also across the hyperperiod boundary), or
/// ceil(largest D / smallest spacing) + PRECONDITION_MARGIN > REL_LOG_DEPTH.
bool tt_task_monitorable(const std::vector<TtSlotTiming>& slots,
                         uint64_t hyperperiod_ns);

/// @slots in offset order. The first slot of an index gives its owner. An
/// index without a slot is FREE.
TtOwnerImage tt_build_owner_image(const std::vector<TtTableSlot>& slots,
                                  uint64_t hyperperiod_ns);

/// "" when every task is monitorable, else one line (without a line end) that
/// names all tasks that are not.
std::string tt_not_monitorable_text(const TtOwnerImage& image);

}  // namespace node
}  // namespace timpani
