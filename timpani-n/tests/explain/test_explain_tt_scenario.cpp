// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Host tests of the explain mode, part 8: TT in whole scenarios. The
// position of the tt line, the whole-file release checks, the TT contract
// line and the TT fields of the step lines, and the deadline step while a
// TT task holds the CPU (README.md, "Scenario file format", "TT release
// times", "Output format", "Deadline steps"). Times are model us.

#include <string>
#include <tuple>
#include <utility>
#include <vector>

#include <gtest/gtest.h>

#include "explain_test_util.h"

namespace
{

using explain::Op;
using explain::ScenarioResult;
using explain::ScenarioRun;
using explain::Step;
using explain_test::CONTRACT_HEAD;
using explain_test::TT_LINE;

ScenarioRun run_tt(const std::vector<std::string>& inputs)
{
    std::vector<std::string> lines = {CONTRACT_HEAD, TT_LINE};
    lines.insert(lines.end(), inputs.begin(), inputs.end());
    return explain::run_scenario_steps(lines);
}

// ------------------------------------------------------ tt line position

TEST(TtScenarioTest, TtLinePlacementErrorsNameTheLine)
{
    // Arrange
    const std::string c = CONTRACT_HEAD;
    const std::string t = TT_LINE;
    const std::vector<std::tuple<std::vector<std::string>, std::size_t,
                                 std::string>>
        cases = {
            {{t, c, "0 tt_release"}, 1, "tt line before the contract line"},
            {{c, "0 tt_release", t}, 3,
             "tt line after an input: it must follow the contract line"},
            {{c, t, t, "0 tt_release"}, 3,
             "a second tt line: the model has one TT task"},
            {{c, t, "0 tt_release", t}, 4,
             "tt line after an input: it must follow the contract line"}};

    for (const auto& item : cases) {
        // Act
        const ScenarioRun result =
            explain::run_scenario_steps(std::get<0>(item));

        // Assert
        EXPECT_EQ(result.exit_code, explain::EXIT_SCENARIO);
        EXPECT_EQ(result.error_line, std::get<1>(item));
        EXPECT_EQ(result.error, std::get<2>(item));
    }
}

TEST(TtScenarioTest, CommentsBetweenContractAndTtLineAreAllowed)
{
    // Act
    const ScenarioRun result = explain::run_scenario_steps(
        {CONTRACT_HEAD, "# the TT task", "", TT_LINE, "0 tt_release"});

    // Assert
    EXPECT_EQ(result.exit_code, explain::EXIT_OK) << result.error;
    ASSERT_TRUE(result.tt_contract.has_value());
    EXPECT_EQ(result.tt_contract->task, "brake");
}

TEST(TtScenarioTest, TtLineWithoutReleaseIsErrorAtTheTtLine)
{
    // Act
    const ScenarioRun result = explain::run_scenario_steps(
        {"# x", CONTRACT_HEAD, TT_LINE, "0 post", "0 activate"});

    // Assert
    EXPECT_EQ(result.exit_code, explain::EXIT_SCENARIO);
    EXPECT_EQ(result.error_line, 3u);
    EXPECT_EQ(result.error, "tt line without a tt_release: the model needs "
                            "the first release time");
}

TEST(TtScenarioTest, FirstReleaseThatLeavesOutAnEarlierOneIsError)
{
    // Act
    const ScenarioRun late = run_tt({"0 post", "10000 tt_release"});
    const ScenarioRun fine = run_tt({"1 tt_release", "1 tt_run_start",
                                     "2 tt_sleep", "10000 post"});

    // Assert
    EXPECT_EQ(late.exit_code, explain::EXIT_SCENARIO);
    EXPECT_EQ(late.error_line, 4u);
    EXPECT_EQ(late.error, "first tt_release at 10000 leaves out the release "
                          "at 0: the Timer Master releases the TT task every "
                          "period_us");
    EXPECT_EQ(fine.exit_code, explain::EXIT_SCENARIO);
    EXPECT_EQ(fine.error_line, 6u); /* Job 1 not done, not a TT error */
}

TEST(TtScenarioTest, WholeFileChecksRunBeforeTheFirstInputIsApplied)
{
    // Act: line 3 breaks a precondition, line 4 the first-release check
    const ScenarioRun result = run_tt({"0 run_end", "20000 tt_release"});

    // Assert
    EXPECT_EQ(result.error_line, 4u);
    EXPECT_NE(result.error.find("first tt_release at 20000"), std::string::npos)
        << result.error;
}

TEST(TtScenarioTest, ParseErrorsComeBeforeTheWholeFileChecks)
{
    // Act
    const ScenarioRun result = run_tt({"0 post", "5 wake"});

    // Assert
    EXPECT_EQ(result.error_line, 4u);
    EXPECT_EQ(result.error, "unknown op 'wake'");
}

TEST(TtScenarioTest, ReleaseRuleErrorIsReportedAtTheInputLine)
{
    // Act: the release at 10000 is missing before the post at 10001
    const ScenarioRun result = run_tt({"0 tt_release", "0 tt_run_start",
                                       "100 tt_sleep", "10001 post"});

    // Assert
    EXPECT_EQ(result.error_line, 6u);
    EXPECT_EQ(result.error, "tt_release at 10000 is missing: the Timer Master "
                            "releases the TT task every period_us");
}

// ------------------------------------------------- deadline step and TT

TEST(TtScenarioTest, DeadlineStepWhileTtHoldsTheCpuCarriesTheHoldFlag)
{
    // Arrange: Job 1 (deadline 14000) waits for a TT run until 14500
    const std::vector<std::string> inputs = {
        "0 tt_release",  "0 tt_run_start", "2000 tt_sleep", "9000 post",
        "9000 activate", "9000 enqueue",   "9000 run_start",
        "10000 tt_release", "10000 run_end", "10000 enqueue",
        "10000 tt_run_start", "14500 tt_sleep", "14500 run_start",
        "15500 done", "15500 run_end", "15500 sleep"};

    // Act
    const ScenarioRun result = run_tt(inputs);

    // Assert
    ASSERT_EQ(result.exit_code, explain::EXIT_OK) << result.error;
    const Step& miss = result.steps.at(11);
    EXPECT_EQ(miss.input.op, Op::Deadline);
    EXPECT_TRUE(explain::is_tt_active(miss.state.tt));
    EXPECT_TRUE(miss.flags.is_bpf_tt_holds_dispatch);
    EXPECT_TRUE(miss.flags.is_deadline_miss);
    EXPECT_FALSE(miss.flags.is_miss_throttled);
    EXPECT_FALSE(miss.slice_us.has_value());
    EXPECT_FALSE(miss.tt_abs_deadline_us.has_value());
    EXPECT_FALSE(miss.tt_dmiss_count.has_value());
}

// ------------------------------------------------------------- format

TEST(TtFormatTest, FormatsTtContractLineWithTheDesignBlockingTerm)
{
    // Act
    const std::string line = explain::format_tt_contract(
        explain_test::brake_tt(1), explain_test::DEADLINE_US);

    // Assert
    EXPECT_EQ(line,
              "{\"kind\":\"contract\",\"task\":\"brake\",\"class\":\"tt\","
              "\"period_us\":10000,\"wcet_us\":2000,\"deadline_us\":5000,"
              "\"max_dmiss\":1,\"derived_tt_blocking_us\":2000,"
              "\"origin\":\"scenario\"}");
}

TEST(TtFormatTest, RunScenarioPrintsTheTtContractSecond)
{
    // Act
    const ScenarioResult result = explain::run_scenario(
        {CONTRACT_HEAD, TT_LINE, "0 tt_release"});

    // Assert
    ASSERT_EQ(result.exit_code, explain::EXIT_OK) << result.error;
    ASSERT_EQ(result.lines.size(), 3u);
    EXPECT_EQ(result.lines[1], explain::format_tt_contract(
                                   explain_test::brake_tt(),
                                   explain_test::DEADLINE_US));
}

TEST(TtFormatTest, FormatsTtSleepStepWithMissFieldsInFixedOrder)
{
    // Arrange
    const ScenarioRun result = run_tt({"0 tt_release", "0 tt_run_start",
                                       "5500 tt_sleep"});
    ASSERT_EQ(result.exit_code, explain::EXIT_OK) << result.error;

    // Act
    const std::string line = explain::format_step(result.steps.at(2));

    // Assert
    EXPECT_EQ(line,
              "{\"kind\":\"step\",\"t_us\":5500,\"input\":\"tt_sleep\","
              "\"origin\":\"scenario\",\"rule\":\"TT_sleep\","
              "\"interval_state\":\"waiting\",\"throttled\":0,"
              "\"remaining_us\":2000,\"window_end_us\":null,"
              "\"interval_seq\":0,\"job\":null,\"queued\":0,\"tt_active\":0,"
              "\"flags\":[\"bpf_tt_dmiss\",\"derived_tt_slot_overrun\"],"
              "\"charged_us\":null,\"late_us\":null,\"slice_us\":null,"
              "\"step_job\":null,\"abs_deadline_us\":null,"
              "\"job_late_us\":null,\"tt_abs_deadline_us\":5000,"
              "\"tt_late_us\":500,\"tt_dmiss_count\":1}");
}

TEST(TtFormatTest, FormatsRunStartWithSliceAndTtActive)
{
    // Arrange
    const ScenarioRun result = run_tt(
        {"0 tt_release", "0 tt_run_start", "2000 tt_sleep", "9000 post",
         "9000 activate", "9000 enqueue", "9000 run_start",
         "10000 tt_release", "10000 run_end", "10000 enqueue",
         "10000 tt_run_start", "12000 tt_sleep", "12000 run_start",
         "13000 done", "13000 run_end", "13000 sleep"});
    ASSERT_EQ(result.exit_code, explain::EXIT_OK) << result.error;

    // Act
    const std::string run = explain::format_step(result.steps.at(6));
    const std::string preempt = explain::format_step(result.steps.at(8));

    // Assert
    EXPECT_NE(run.find("\"queued\":0,\"tt_active\":0,\"flags\":[],"
                       "\"charged_us\":null,\"late_us\":null,"
                       "\"slice_us\":1000,"),
              std::string::npos)
        << run;
    EXPECT_NE(preempt.find("\"tt_active\":1,\"flags\":[\"bpf_tt_preempt\"],"
                           "\"charged_us\":1000,"),
              std::string::npos)
        << preempt;
}

}  // namespace
