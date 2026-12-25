// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Host unit tests for timpani-n/src/tt_dmiss_decision.h: what FaultMonitor
// does with one TT deadline miss (count, limit, workload gate) and what
// becomes of the claim when the report could not be sent.

#include <gtest/gtest.h>

#include <cstdint>
#include <string>

#include "dmiss_report_gate.h"
#include "tt_dmiss_decision.h"

namespace {

using timpani::node::decide_tt_dmiss;
using timpani::node::DmissReportGate;
using timpani::node::give_back_unsent_tt_dmiss;
using timpani::node::tt_dmiss_not_reported_line;
using timpani::node::TtDmissAction;
using timpani::node::TtDmissDecision;

constexpr uint64_t kWorkload = 0x1111;
constexpr uint64_t kOtherWorkload = 0x3333;
constexpr uint64_t kTask = 0x2222;
constexpr uint32_t kLimit = 3;
constexpr uint32_t kNoLimit = 0;

// ---- the decision ----

TEST(TtDmissDecisionTest, MissWithoutALimitIsCountedOnlyAndLeavesTheGate)
{
    // Arrange
    DmissReportGate gate;

    // Act
    const TtDmissDecision d = decide_tt_dmiss(100, kNoLimit, kWorkload, gate);

    // Assert
    EXPECT_EQ(d.action, TtDmissAction::NO_LIMIT);
    EXPECT_EQ(d.ticket, DmissReportGate::NO_TICKET);
    EXPECT_FALSE(gate.is_reported(kWorkload));
}

TEST(TtDmissDecisionTest, MissBelowTheLimitIsWithinLimit)
{
    DmissReportGate gate;

    const TtDmissDecision d =
        decide_tt_dmiss(kLimit - 1, kLimit, kWorkload, gate);

    EXPECT_EQ(d.action, TtDmissAction::WITHIN_LIMIT);
    EXPECT_FALSE(gate.is_reported(kWorkload));
}

TEST(TtDmissDecisionTest, MissAtTheLimitIsWithinLimit)
{
    DmissReportGate gate;

    const TtDmissDecision d = decide_tt_dmiss(kLimit, kLimit, kWorkload, gate);

    EXPECT_EQ(d.action, TtDmissAction::WITHIN_LIMIT);
    EXPECT_EQ(d.ticket, DmissReportGate::NO_TICKET);
    EXPECT_FALSE(gate.is_reported(kWorkload));
}

TEST(TtDmissDecisionTest, FirstMissOverTheLimitIsReportedAndClaimsTheWorkload)
{
    // Arrange
    DmissReportGate gate;

    // Act
    const TtDmissDecision d =
        decide_tt_dmiss(kLimit + 1, kLimit, kWorkload, gate);

    // Assert
    EXPECT_EQ(d.action, TtDmissAction::REPORT);
    EXPECT_NE(d.ticket, DmissReportGate::NO_TICKET);
    EXPECT_TRUE(gate.is_reported(kWorkload));
}

TEST(TtDmissDecisionTest, LaterMissOfTheReportedWorkloadIsLogOnly)
{
    // Arrange: the task reported the workload with its first miss over
    DmissReportGate gate;
    ASSERT_EQ(decide_tt_dmiss(kLimit + 1, kLimit, kWorkload, gate).action,
              TtDmissAction::REPORT);

    // Act: the next miss of the same task
    const TtDmissDecision d =
        decide_tt_dmiss(kLimit + 2, kLimit, kWorkload, gate);

    // Assert
    EXPECT_EQ(d.action, TtDmissAction::LOG_ONLY);
    EXPECT_EQ(d.ticket, DmissReportGate::NO_TICKET);
}

TEST(TtDmissDecisionTest, MissOverTheLimitIsLogOnlyWhenTheL2PathReported)
{
    // Arrange: an L2 source of the workload already reported
    DmissReportGate gate;
    ASSERT_TRUE(gate.claim(kWorkload));

    // Act
    const TtDmissDecision d =
        decide_tt_dmiss(kLimit + 1, kLimit, kWorkload, gate);

    // Assert
    EXPECT_EQ(d.action, TtDmissAction::LOG_ONLY);
}

TEST(TtDmissDecisionTest, WorkloadsAreDecidedIndependently)
{
    DmissReportGate gate;
    ASSERT_TRUE(gate.claim(kWorkload));

    const TtDmissDecision d =
        decide_tt_dmiss(kLimit + 1, kLimit, kOtherWorkload, gate);

    EXPECT_EQ(d.action, TtDmissAction::REPORT);
}

// ---- a report that could not be sent ----

TEST(TtDmissDecisionTest, UnsentReportGivesTheClaimBackAndTheNextMissReports)
{
    // Arrange: reported, but the send failed
    DmissReportGate gate;
    const TtDmissDecision first =
        decide_tt_dmiss(kLimit + 1, kLimit, kWorkload, gate);
    const bool sent = false;

    // Act
    const bool given_back =
        give_back_unsent_tt_dmiss(first, sent, kWorkload, gate);
    const TtDmissDecision next =
        decide_tt_dmiss(kLimit + 2, kLimit, kWorkload, gate);

    // Assert
    EXPECT_TRUE(given_back);
    EXPECT_EQ(next.action, TtDmissAction::REPORT);
}

TEST(TtDmissDecisionTest, SentReportKeepsTheClaimAndTheNextMissIsLogOnly)
{
    // Arrange
    DmissReportGate gate;
    const TtDmissDecision first =
        decide_tt_dmiss(kLimit + 1, kLimit, kWorkload, gate);
    const bool sent = true;

    // Act
    const bool given_back =
        give_back_unsent_tt_dmiss(first, sent, kWorkload, gate);
    const TtDmissDecision next =
        decide_tt_dmiss(kLimit + 2, kLimit, kWorkload, gate);

    // Assert
    EXPECT_FALSE(given_back);
    EXPECT_EQ(next.action, TtDmissAction::LOG_ONLY);
}

TEST(TtDmissDecisionTest, LogOnlyMissNeverGivesBackTheClaimOfTheOtherPath)
{
    // Arrange: the L2 path holds the claim; nothing was sent for this miss
    DmissReportGate gate;
    ASSERT_TRUE(gate.claim(kWorkload));
    const TtDmissDecision d =
        decide_tt_dmiss(kLimit + 1, kLimit, kWorkload, gate);
    const bool sent = false;

    // Act
    const bool given_back = give_back_unsent_tt_dmiss(d, sent, kWorkload, gate);

    // Assert
    EXPECT_FALSE(given_back);
    EXPECT_TRUE(gate.is_reported(kWorkload));
}

TEST(TtDmissDecisionTest, UnsentReportOfAnOldTableKeepsTheClaimOfTheNewTable)
{
    // Arrange: claimed, then a new table reset the gate and the L2 path
    // reported the workload before the old send failed
    DmissReportGate gate;
    const TtDmissDecision old_report =
        decide_tt_dmiss(kLimit + 1, kLimit, kWorkload, gate);
    gate.reset();
    ASSERT_TRUE(gate.claim(kWorkload));
    const bool sent = false;

    // Act
    const bool given_back =
        give_back_unsent_tt_dmiss(old_report, sent, kWorkload, gate);

    // Assert
    EXPECT_FALSE(given_back);
    EXPECT_TRUE(gate.is_reported(kWorkload));
}

// ---- the node log line of a miss that is not reported ----

TEST(TtDmissDecisionTest, NotReportedLineNamesWorkloadTaskCountAndLimit)
{
    // Act
    const std::string line =
        tt_dmiss_not_reported_line(kWorkload, kTask, kLimit + 2, kLimit);

    // Assert: the exact line, test tools read it
    EXPECT_EQ(line,
              "[FaultMonitor] Dmiss not reported: workload_hash=0x1111 "
              "task_hash=0x2222 dmiss=5 limit=3: workload already reported "
              "a deadline miss");
}

TEST(TtDmissDecisionTest, NotReportedLinePrintsFullWidthHashesInHex)
{
    const std::string line = tt_dmiss_not_reported_line(
        0xFFFFFFFFFFFFFFFFULL, 0xABCDEF0123456789ULL, 4294967295u, 10);

    EXPECT_EQ(line,
              "[FaultMonitor] Dmiss not reported: "
              "workload_hash=0xffffffffffffffff "
              "task_hash=0xabcdef0123456789 dmiss=4294967295 limit=10: "
              "workload already reported a deadline miss");
}

}  // namespace
