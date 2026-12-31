// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#include "tt_jitter_stats.h"

#include <algorithm>
#include <numeric>
#include <sstream>

namespace timpani {
namespace node {

namespace {

constexpr size_t HISTOGRAM_BUCKETS = 10;
constexpr int64_t BUCKET_US = 10;
constexpr int64_t NS_PER_US = 1000;
constexpr size_t P99_INDEX = TT_JITTER_BLOCK_SAMPLES * 99 / 100;
constexpr size_t P999_INDEX = TT_JITTER_BLOCK_SAMPLES * 999 / 1000;

}  // namespace

std::string format_tt_jitter_report(uint32_t cpu, const TtJitterBlock& block)
{
    TtJitterBlock sorted = block;
    std::sort(sorted.begin(), sorted.end());
    const int64_t sum =
        std::accumulate(sorted.begin(), sorted.end(), int64_t{0});

    std::array<size_t, HISTOGRAM_BUCKETS> buckets{};
    size_t outliers = 0;
    for (const int64_t jitter_ns : sorted) {
        const int64_t late_ns = jitter_ns < 0 ? -jitter_ns : jitter_ns;
        const size_t idx =
            static_cast<size_t>(late_ns / (BUCKET_US * NS_PER_US));
        if (idx < HISTOGRAM_BUCKETS) {
            ++buckets[idx];
        } else {
            ++outliers;
        }
    }

    std::ostringstream out;
    out << "\n[CPU" << cpu
        << "] Timer Master Wakeup Jitter (CLOCK_REALTIME ABSTIME):\n"
        << "  Samples: " << sorted.size() << "\n"
        << "  Min: " << sorted.front() << " ns\n"
        << "  Max: " << sorted.back() << " ns\n"
        << "  Avg: " << sum / static_cast<int64_t>(sorted.size()) << " ns\n"
        << "  P99: " << sorted[P99_INDEX] << " ns\n"
        << "  P999: " << sorted[P999_INDEX] << " ns\n"
        << "\n[CPU" << cpu << "] Histogram (10us buckets, absolute jitter):\n";
    for (size_t i = 0; i < HISTOGRAM_BUCKETS; ++i) {
        out << "  " << i * BUCKET_US << "us - " << (i + 1) * BUCKET_US
            << "us: " << buckets[i] << "\n";
    }
    out << "  > 100us outliers: " << outliers << "\n"
        << "[CPU" << cpu << "] Measurement complete. Continuing...\n";
    return out.str();
}

std::string format_tt_run_start(uint32_t cpu, const TtRunStart& start)
{
    std::ostringstream out;
    if (start.skipped_periods != 0) {
        out << "[TimerMaster:CPU" << cpu << "] Catch-up applied: jumped "
            << start.skipped_periods << " periods into the future.\n";
    }
    out << "[TimerMaster:CPU" << cpu << "] Hyperperiod start time set: "
        << start.start_ns / static_cast<uint64_t>(NS_PER_US) << " us\n";
    return out.str();
}

}  // namespace node
}  // namespace timpani
