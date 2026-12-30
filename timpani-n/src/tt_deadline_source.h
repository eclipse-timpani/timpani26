// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

#include <array>
#include <cstdint>

#include "deadline_source.h"
#include "tt_monitor_stats.h"
#include "tt_owner_table.h"
#include "tt_release_log.h"

#include "../../sample-apps/src/timpani_ttjob_shm.h"

namespace timpani {
namespace node {

/// End-in-progress limit in scans. Candidate.
constexpr uint32_t BUSY_SCAN_LIMIT = 8;

/// What the scan reads. It writes none of it; the deadline comes from the
/// release log only.
struct TtScanInputs {
    const TtReleaseLog& log;
    const TtOwnerTable& owners;
    const timpani_ttjob_shm* jobs;  ///< null: every task stays unbound
};

/// Private state of the monitor for one task (LLD-013 §2.4).
struct TtScanState {
    TtTaskView view;          ///< published to TtTaskStats after a change
    bool bound = false;       ///< valid bind word seen for the current owner
    uint32_t cursor_seq = 1;  ///< next log sequence number to judge
    uint32_t busy_scans = 0;  ///< scans in a row that met "end in progress"
    uint32_t head_seen = 0;   ///< head_seq of the last scan
};

/**
 * @brief One scan of one TT task (feature 013 P1, LLD-013 §4.2).
 *
 * Pure: time is an input; no system call, allocation, lock, log output or
 * retry. Judges the releases of the task in release order, each at most once.
 * The loops run at most REL_LOG_DEPTH times each.
 *
 * @idx must be < TIMPANI_MAX_TASKS.
 */
void tt_scan_task(const TtScanInputs& in, uint32_t idx, uint64_t now_tai_ns,
                  TtScanState& st) noexcept;

/// Deadline source of the TT Jobs: all task indexes, on CLOCK_TAI.
class TtDeadlineSource final : public DeadlineSource
{
  public:
    /// Nothing is owned; all of it must outlive the monitor. @jobs may be null.
    TtDeadlineSource(const TtReleaseLog& log, const TtOwnerTable& owners,
                     const timpani_ttjob_shm* jobs, TtMonitorStats& stats);

    void scan(const ScanTime& now) noexcept override;

  private:
    const TtScanInputs in_;
    TtMonitorStats& stats_;
    std::array<TtScanState, TIMPANI_MAX_TASKS> states_{};
};

}  // namespace node
}  // namespace timpani
