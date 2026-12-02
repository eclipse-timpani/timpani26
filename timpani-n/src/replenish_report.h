// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#ifndef TIMPANI_N_REPLENISH_REPORT_H
#define TIMPANI_N_REPLENISH_REPORT_H

#include <cstdint>
#include <string>

#include "bpf/maps.h"

namespace timpani {
namespace node {

/// Counters of the backup replenishment, collected for one log line.
struct ReplenishReport {
    bool is_running = false;        ///< the Replenisher thread was started
    bool has_promote_stats = false; ///< `promote` was read from the scheduler
    uint64_t runs = 0;              ///< runs of the kick program
    uint64_t kicks = 0;             ///< runs that asked a CPU to reschedule
    uint64_t failed_runs = 0;       ///< runs that failed
    uint64_t slowed_down = 0;       ///< servers put on one check per period
    uint64_t wake_late_max_ns = 0;  ///< largest lateness of the loop thread
    ::PromoteStats promote = {};    ///< counters of the promotion scan
};

/**
 * @brief One line with every counter, as `key=value` pairs.
 *
 * The keys and their order are fixed: scripts/target-verify reads this
 * line. Times are in microseconds, rounded down.
 *
 * `late_le_<n>us` counts every refill that came at most n microseconds
 * after its window end, the smaller limits included ("le" as in "at
 * most"); the limits are those of maps.h (PROMOTE_LATE_LIMIT<n>_US).
 * `late_gt_<n>us` counts the rest.
 *
 * Without `has_promote_stats` the line ends with `promote_stats=unreadable`
 * and carries no counter of the scan: a counter that could not be read
 * must not look like a counter that is 0.
 */
std::string format_replenish_report(const ReplenishReport& report);

}  // namespace node
}  // namespace timpani

#endif  // TIMPANI_N_REPLENISH_REPORT_H
