// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Host unit tests for timpani-n/src/dmiss_report_gate.h: one DMISS report
// per workload, shared by the TT path (FaultMonitor) and the L2 path
// (EvtRuntime); a report that could not be sent gives its claim back.

#include <gtest/gtest.h>

#include <atomic>
#include <cstdint>
#include <thread>
#include <vector>

#include "dmiss_report_gate.h"

namespace {

using timpani::node::DmissReportGate;

constexpr uint64_t kWorkload = 0x1111;
constexpr uint64_t kOtherWorkload = 0x2222;
constexpr int kThreads = 8;
constexpr int kRoundsPerThread = 2000;

TEST(DmissReportGateTest, FirstClaimOfAWorkloadIsGranted)
{
    // Arrange
    DmissReportGate gate;

    // Act
    const bool granted = gate.claim(kWorkload);

    // Assert
    EXPECT_TRUE(granted);
    EXPECT_TRUE(gate.is_reported(kWorkload));
}

TEST(DmissReportGateTest, WorkloadIsNotReportedBeforeAClaim)
{
    DmissReportGate gate;

    EXPECT_FALSE(gate.is_reported(kWorkload));
}

TEST(DmissReportGateTest, SecondClaimOfTheSameWorkloadIsRefused)
{
    // Arrange: the TT path reported the workload
    DmissReportGate gate;
    ASSERT_TRUE(gate.claim(kWorkload));

    // Act: the L2 path asks for the same workload
    const bool granted = gate.claim(kWorkload);

    // Assert
    EXPECT_FALSE(granted);
}

TEST(DmissReportGateTest, WorkloadsAreGatedIndependently)
{
    // Arrange
    DmissReportGate gate;
    ASSERT_TRUE(gate.claim(kWorkload));

    // Act
    const bool granted = gate.claim(kOtherWorkload);

    // Assert
    EXPECT_TRUE(granted);
}

TEST(DmissReportGateTest, ResetOpensEveryWorkloadAgain)
{
    // Arrange
    DmissReportGate gate;
    ASSERT_TRUE(gate.claim(kWorkload));
    ASSERT_TRUE(gate.claim(kOtherWorkload));

    // Act: a new table starts a fresh monitoring cycle
    gate.reset();

    // Assert
    EXPECT_FALSE(gate.is_reported(kWorkload));
    EXPECT_TRUE(gate.claim(kWorkload));
    EXPECT_TRUE(gate.claim(kOtherWorkload));
}

TEST(DmissReportGateTest, ConcurrentClaimsOfOneWorkloadGrantExactlyOne)
{
    // Arrange
    DmissReportGate gate;
    std::atomic<int> granted{0};
    std::vector<std::thread> threads;

    // Act: the TT and the L2 thread may ask at the same moment
    for (int i = 0; i < kThreads; ++i)
        threads.emplace_back([&gate, &granted] {
            if (gate.claim(kWorkload)) ++granted;
        });
    for (auto& t : threads) t.join();

    // Assert
    EXPECT_EQ(granted.load(), 1);
}

// ---- release: a report that could not be sent gives the claim back ----

TEST(DmissReportGateTest, GrantedClaimHasATicketAndARefusedClaimHasNone)
{
    // Arrange
    DmissReportGate gate;

    // Act
    const uint64_t first = gate.claim_ticket(kWorkload);
    const uint64_t second = gate.claim_ticket(kWorkload);

    // Assert
    EXPECT_NE(first, DmissReportGate::NO_TICKET);
    EXPECT_EQ(second, DmissReportGate::NO_TICKET);
}

TEST(DmissReportGateTest, ReleaseOpensTheWorkloadForTheNextClaim)
{
    // Arrange: the report of the claim could not be sent
    DmissReportGate gate;
    const uint64_t ticket = gate.claim_ticket(kWorkload);

    // Act
    const bool released = gate.release(kWorkload, ticket);

    // Assert: the next miss over the limit may report the workload
    EXPECT_TRUE(released);
    EXPECT_FALSE(gate.is_reported(kWorkload));
    EXPECT_TRUE(gate.claim(kWorkload));
}

TEST(DmissReportGateTest, ReleaseLeavesOtherWorkloadsReported)
{
    // Arrange
    DmissReportGate gate;
    const uint64_t ticket = gate.claim_ticket(kWorkload);
    ASSERT_TRUE(gate.claim(kOtherWorkload));

    // Act
    gate.release(kWorkload, ticket);

    // Assert
    EXPECT_TRUE(gate.is_reported(kOtherWorkload));
    EXPECT_FALSE(gate.claim(kOtherWorkload));
}

TEST(DmissReportGateTest, ReleaseWithoutATicketChangesNothing)
{
    // Arrange: a refused claim has no ticket
    DmissReportGate gate;
    ASSERT_TRUE(gate.claim(kWorkload));
    const uint64_t refused = gate.claim_ticket(kWorkload);

    // Act
    const bool released = gate.release(kWorkload, refused);

    // Assert: the claim of the other path stays
    EXPECT_FALSE(released);
    EXPECT_TRUE(gate.is_reported(kWorkload));
}

TEST(DmissReportGateTest, ReleaseWithTheTicketOfAnotherWorkloadChangesNothing)
{
    // Arrange
    DmissReportGate gate;
    ASSERT_TRUE(gate.claim(kWorkload));
    const uint64_t other = gate.claim_ticket(kOtherWorkload);

    // Act
    const bool released = gate.release(kWorkload, other);

    // Assert
    EXPECT_FALSE(released);
    EXPECT_TRUE(gate.is_reported(kWorkload));
    EXPECT_TRUE(gate.is_reported(kOtherWorkload));
}

TEST(DmissReportGateTest, SecondReleaseOfATicketKeepsALaterClaim)
{
    // Arrange: released once, then claimed by the other path
    DmissReportGate gate;
    const uint64_t ticket = gate.claim_ticket(kWorkload);
    ASSERT_TRUE(gate.release(kWorkload, ticket));
    ASSERT_TRUE(gate.claim(kWorkload));

    // Act
    const bool released = gate.release(kWorkload, ticket);

    // Assert
    EXPECT_FALSE(released);
    EXPECT_TRUE(gate.is_reported(kWorkload));
}

TEST(DmissReportGateTest, ReleaseWithATicketFromBeforeAResetKeepsTheNewClaim)
{
    // Arrange: a claim of the old table, a new table, a claim of the new one
    DmissReportGate gate;
    const uint64_t old_ticket = gate.claim_ticket(kWorkload);
    gate.reset();
    const uint64_t new_ticket = gate.claim_ticket(kWorkload);

    // Act: the send of the old report fails only now
    const bool released = gate.release(kWorkload, old_ticket);

    // Assert
    EXPECT_NE(new_ticket, DmissReportGate::NO_TICKET);
    EXPECT_NE(new_ticket, old_ticket);
    EXPECT_FALSE(released);
    EXPECT_TRUE(gate.is_reported(kWorkload));
}

TEST(DmissReportGateTest, TwoPathsFailingInTurnThenSucceedingReportOnce)
{
    // Arrange: the TT send fails, then the L2 send fails
    DmissReportGate gate;
    const uint64_t tt_first = gate.claim_ticket(kWorkload);
    const bool l2_while_tt_holds = gate.claim(kWorkload);
    ASSERT_TRUE(gate.release(kWorkload, tt_first));
    const uint64_t l2_first = gate.claim_ticket(kWorkload);
    ASSERT_TRUE(gate.release(kWorkload, l2_first));

    // Act: both paths miss again; the sends would succeed now
    const bool tt_reports = gate.claim(kWorkload);
    const bool l2_reports = gate.claim(kWorkload);

    // Assert: one path holds the claim at any time, so one report goes out
    EXPECT_FALSE(l2_while_tt_holds);
    EXPECT_TRUE(tt_reports);
    EXPECT_FALSE(l2_reports);
}

TEST(DmissReportGateTest, ConcurrentClaimAndReleaseNeverGrantTwoClaimsAtOnce)
{
    // Arrange
    DmissReportGate gate;
    std::atomic<int> holders{0};
    std::atomic<int> overlaps{0};
    std::atomic<int> granted{0};
    std::vector<std::thread> threads;

    // Act: every thread claims, "fails to send" and gives the claim back
    for (int i = 0; i < kThreads; ++i)
        threads.emplace_back([&gate, &holders, &overlaps, &granted] {
            for (int round = 0; round < kRoundsPerThread; ++round) {
                const uint64_t ticket = gate.claim_ticket(kWorkload);
                if (ticket == DmissReportGate::NO_TICKET) continue;
                if (holders.fetch_add(1) != 0) ++overlaps;
                ++granted;
                holders.fetch_sub(1);
                gate.release(kWorkload, ticket);
            }
        });
    for (auto& t : threads) t.join();

    // Assert
    EXPECT_EQ(overlaps.load(), 0);
    EXPECT_GT(granted.load(), 0);
    EXPECT_FALSE(gate.is_reported(kWorkload));
}

}  // namespace
