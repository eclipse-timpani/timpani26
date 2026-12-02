// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#include "replenish_report.h"

#include <sstream>

namespace timpani {
namespace node {

namespace {

constexpr uint64_t NS_PER_US = 1000ULL;

// Upper limits of the buckets, in the order of PromoteStats.late_bucket.
// The last bucket has no upper limit.
constexpr int LATE_LIMITS_US[PROMOTE_LATE_BUCKETS - 1] = {
    PROMOTE_LATE_LIMIT0_US, PROMOTE_LATE_LIMIT1_US, PROMOTE_LATE_LIMIT2_US,
    PROMOTE_LATE_LIMIT3_US, PROMOTE_LATE_LIMIT4_US};

uint64_t average_us(uint64_t sum_ns, uint64_t count)
{
    return count == 0 ? 0 : sum_ns / count / NS_PER_US;
}

}  // namespace

std::string format_replenish_report(const ReplenishReport& report)
{
    const ::PromoteStats& promote = report.promote;
    std::ostringstream line;

    line << "Backup replenisher stats: running="
         << (report.is_running ? 1 : 0) << " runs=" << report.runs
         << " kicks=" << report.kicks << " failed=" << report.failed_runs
         << " slowed_down=" << report.slowed_down
         << " wake_late_max_us=" << report.wake_late_max_ns / NS_PER_US;
    if (!report.has_promote_stats) {
        line << " promote_stats=unreadable";
        return line.str();
    }

    line << " promotions=" << promote.promotions
         << " refills=" << promote.refills << " late_avg_us="
         << average_us(promote.late_sum_ns, promote.refills)
         << " late_max_us=" << promote.late_max_ns / NS_PER_US;
    uint64_t at_most = 0;
    for (int i = 0; i < PROMOTE_LATE_BUCKETS - 1; i++) {
        at_most += promote.late_bucket[i];
        line << " late_le_" << LATE_LIMITS_US[i] << "us=" << at_most;
    }
    line << " late_gt_" << LATE_LIMITS_US[PROMOTE_LATE_BUCKETS - 2]
         << "us=" << promote.late_bucket[PROMOTE_LATE_BUCKETS - 1];
    return line.str();
}

}  // namespace node
}  // namespace timpani
