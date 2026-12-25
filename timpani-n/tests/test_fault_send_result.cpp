// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Host tests for timpani-n/src/fault_send_result.h: the result of
// NodeClient::send_fault and the node log line of a fault report that
// could not be sent (feature 008 P1).

#include <gtest/gtest.h>

#include <cstdint>
#include <string>
#include <vector>

#include "fault_send_result.h"

namespace {

using timpani::node::fault_not_sent_line;
using timpani::node::fault_send_result_text;
using timpani::node::FaultSendResult;
using timpani::node::send_fault_or_log;

constexpr uint64_t kWorkloadHash = 0x1111;
constexpr uint64_t kTaskHash = 0x2222;
constexpr char kTaskName[] = "fcw_main";
constexpr char kDmiss[] = "DMISS";

// The three FaultInfo accessors the line uses, without protobuf.
struct FakeFault {
    std::string task;
    uint64_t workload_hash = kWorkloadHash;
    uint64_t task_hash = kTaskHash;
    const std::string& task_id() const { return task; }
    uint64_t workload_id_hash() const { return workload_hash; }
    uint64_t task_id_hash() const { return task_hash; }
};

FakeFault NamedFault()
{
    FakeFault fault;
    fault.task = kTaskName;
    return fault;
}

// Stands in for NodeClient::send_fault and the error log of main.cpp.
struct FakeLink {
    FaultSendResult result = FaultSendResult::SENT;
    int sends = 0;
    std::vector<std::string> lines;

    bool Send(const FakeFault& fault, const std::string& type)
    {
        return send_fault_or_log(
            fault, type,
            [this](const FakeFault&) {
                ++sends;
                return result;
            },
            [this](const std::string& line) { lines.push_back(line); });
    }
};

// ---- result names ----

TEST(FaultSendResultTest, EveryResultHasItsOwnName)
{
    EXPECT_STREQ(fault_send_result_text(FaultSendResult::SENT), "SENT");
    EXPECT_STREQ(fault_send_result_text(FaultSendResult::NOT_CONNECTED),
                 "NOT_CONNECTED");
    EXPECT_STREQ(fault_send_result_text(FaultSendResult::NO_STREAM),
                 "NO_STREAM");
    EXPECT_STREQ(fault_send_result_text(FaultSendResult::WRITE_FAILED),
                 "WRITE_FAILED");
}

// ---- the line ----

TEST(FaultSendResultTest, NotSentLineNamesTypeTaskHashesAndReason)
{
    // Arrange
    const FakeFault fault = NamedFault();

    // Act
    const std::string line =
        fault_not_sent_line(fault, kDmiss, FaultSendResult::NOT_CONNECTED);

    // Assert: the exact line, test tools read it
    EXPECT_EQ(line,
              "Fault report not sent: type=DMISS task=fcw_main "
              "workload_hash=0x1111 task_hash=0x2222 reason=NOT_CONNECTED");
}

TEST(FaultSendResultTest, NotSentLineOfATaskWithoutANameStillHasItsHash)
{
    // Arrange: a BPF fault whose task hash is not in the name map
    FakeFault fault;
    fault.task_hash = 0xABCDEF0123456789ULL;

    // Act
    const std::string line = fault_not_sent_line(fault, "BUDGET_EXCEED",
                                                 FaultSendResult::WRITE_FAILED);

    // Assert
    EXPECT_EQ(line,
              "Fault report not sent: type=BUDGET_EXCEED task=- "
              "workload_hash=0x1111 task_hash=0xabcdef0123456789 "
              "reason=WRITE_FAILED");
}

// ---- send, or log ----

TEST(FaultSendResultTest, SentReportWritesNoLine)
{
    // Arrange
    FakeLink link;

    // Act
    const bool sent = link.Send(NamedFault(), kDmiss);

    // Assert
    EXPECT_TRUE(sent);
    EXPECT_EQ(link.sends, 1);
    EXPECT_TRUE(link.lines.empty());
}

TEST(FaultSendResultTest, ReportWithoutAConnectionWritesOneLine)
{
    // Arrange
    FakeLink link;
    link.result = FaultSendResult::NOT_CONNECTED;

    // Act
    const bool sent = link.Send(NamedFault(), kDmiss);

    // Assert: not dropped silently
    EXPECT_FALSE(sent);
    EXPECT_EQ(link.sends, 1);
    ASSERT_EQ(link.lines.size(), 1u);
    EXPECT_EQ(link.lines[0],
              fault_not_sent_line(NamedFault(), kDmiss,
                                  FaultSendResult::NOT_CONNECTED));
}

TEST(FaultSendResultTest, ReportWithoutAStreamWritesOneLine)
{
    FakeLink link;
    link.result = FaultSendResult::NO_STREAM;

    const bool sent = link.Send(NamedFault(), "MIT_VIOLATION");

    EXPECT_FALSE(sent);
    ASSERT_EQ(link.lines.size(), 1u);
    EXPECT_NE(link.lines[0].find("type=MIT_VIOLATION"), std::string::npos);
    EXPECT_NE(link.lines[0].find("reason=NO_STREAM"), std::string::npos);
}

TEST(FaultSendResultTest, ReportWhoseWriteFailedWritesOneLine)
{
    FakeLink link;
    link.result = FaultSendResult::WRITE_FAILED;

    const bool sent = link.Send(NamedFault(), kDmiss);

    EXPECT_FALSE(sent);
    ASSERT_EQ(link.lines.size(), 1u);
    EXPECT_NE(link.lines[0].find("task=fcw_main"), std::string::npos);
    EXPECT_NE(link.lines[0].find("reason=WRITE_FAILED"), std::string::npos);
}

}  // namespace
