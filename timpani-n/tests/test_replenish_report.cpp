// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Host tests for timpani-n/src/replenish_report.{h,cpp}: the one log line
// with the counters of the backup replenishment. A target verification
// reads this line, so its keys and their order are part of the contract
// with scripts/target-verify.

#include <gtest/gtest.h>

#include <cstdint>
#include <string>

#include "replenish_report.h"

namespace
{

using timpani::node::ReplenishReport;
using timpani::node::format_replenish_report;

constexpr uint64_t NS_PER_US = 1000ULL;

ReplenishReport make_report()
{
    ReplenishReport report = {};
    report.is_running = true;
    report.has_promote_stats = true;
    report.runs = 120;
    report.kicks = 100;
    report.failed_runs = 2;
    report.slowed_down = 1;
    report.wake_late_max_ns = 45 * NS_PER_US + 999;
    report.promote.promotions = 110;
    report.promote.refills = 100;
    report.promote.late_sum_ns = 100 * 30 * NS_PER_US;
    report.promote.late_max_ns = 1200 * NS_PER_US;
    report.promote.late_bucket[0] = 90;
    report.promote.late_bucket[1] = 5;
    report.promote.late_bucket[2] = 3;
    report.promote.late_bucket[3] = 1;
    report.promote.late_bucket[4] = 1;
    report.promote.late_bucket[5] = 0;
    return report;
}

}  // namespace

TEST(ReplenishReportTest, LineCarriesEveryCounterInAFixedOrder)
{
    const std::string line = format_replenish_report(make_report());

    EXPECT_EQ(line,
              "Backup replenisher stats: running=1 runs=120 kicks=100 "
              "failed=2 slowed_down=1 wake_late_max_us=45 promotions=110 "
              "refills=100 late_avg_us=30 late_max_us=1200 late_le_50us=90 "
              "late_le_100us=95 late_le_500us=98 late_le_1000us=99 "
              "late_le_5000us=100 late_gt_5000us=0");
}

// "le" means "at most": each late_le key counts every refill up to its
// limit, the smaller limits included. The scheduler keeps one counter per
// range (make_report: 90, 5, 3, 1, 1, 0).
TEST(ReplenishReportTest, LateLeKeysCountEveryRefillUpToTheirLimit)
{
    ReplenishReport report = make_report();
    report.promote.late_bucket[5] = 7;

    const std::string line = format_replenish_report(report);

    EXPECT_NE(line.find(" late_le_50us=90 late_le_100us=95 "),
              std::string::npos);
    EXPECT_NE(line.find(" late_le_5000us=100 late_gt_5000us=7"),
              std::string::npos);
}

TEST(ReplenishReportTest, LineSaysWhenTheReplenisherIsNotRunning)
{
    ReplenishReport report = make_report();
    report.is_running = false;

    const std::string line = format_replenish_report(report);

    EXPECT_EQ(line.find("Backup replenisher stats: running=0 runs="), 0u);
}

// Counters that could not be read must not look like counters that are 0.
TEST(ReplenishReportTest, UnreadablePromoteCountersAreNotPrintedAsZero)
{
    ReplenishReport report = make_report();
    report.has_promote_stats = false;

    const std::string line = format_replenish_report(report);

    EXPECT_EQ(line,
              "Backup replenisher stats: running=1 runs=120 kicks=100 "
              "failed=2 slowed_down=1 wake_late_max_us=45 "
              "promote_stats=unreadable");
}

TEST(ReplenishReportTest, DefaultReportHasNoPromoteCounters)
{
    const std::string line = format_replenish_report(ReplenishReport{});

    EXPECT_EQ(line,
              "Backup replenisher stats: running=0 runs=0 kicks=0 failed=0 "
              "slowed_down=0 wake_late_max_us=0 promote_stats=unreadable");
}

TEST(ReplenishReportTest, AverageWithoutRefillIsZero)
{
    ReplenishReport report = {};
    report.has_promote_stats = true;
    report.promote.promotions = 4;

    const std::string line = format_replenish_report(report);

    EXPECT_NE(line.find(" refills=0 late_avg_us=0 "), std::string::npos);
}

TEST(ReplenishReportTest, BucketKeysFollowTheLimitsOfTheScheduler)
{
    const std::string line = format_replenish_report(make_report());

    for (const int limit_us :
         {PROMOTE_LATE_LIMIT0_US, PROMOTE_LATE_LIMIT1_US,
          PROMOTE_LATE_LIMIT2_US, PROMOTE_LATE_LIMIT3_US,
          PROMOTE_LATE_LIMIT4_US}) {
        const std::string key =
            " late_le_" + std::to_string(limit_us) + "us=";
        EXPECT_NE(line.find(key), std::string::npos) << key;
    }
    const std::string last =
        " late_gt_" + std::to_string(PROMOTE_LATE_LIMIT4_US) + "us=";
    EXPECT_NE(line.find(last), std::string::npos);
}

TEST(ReplenishReportTest, SameCountersGiveTheSameLine)
{
    EXPECT_EQ(format_replenish_report(make_report()),
              format_replenish_report(make_report()));
}
