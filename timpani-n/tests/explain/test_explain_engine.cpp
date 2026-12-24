// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Host tests of the explain mode, part 1: parsing of input lines and the
// scheduler-layer inputs (activate, enqueue, run_start, run_end, promote,
// sleep) applied through src/bpf/job_fsm.h. These tests check that the
// engine picks the rule the header decides.
// Times are model microseconds unless a name says otherwise.

#include <string>
#include <utility>
#include <vector>

#include <gtest/gtest.h>

#include "explain_test_util.h"

namespace
{

using explain::ApplyResult;
using explain::ApplyStatus;
using explain::Contract;
using explain::Input;
using explain::LineKind;
using explain::ModelState;
using explain::Op;
using explain::ParseResult;
using explain::Step;
using explain_test::apply_after;
using explain_test::apply_all;
using explain_test::BUDGET_US;
using explain_test::demo_contract;
using explain_test::has_flag;
using explain_test::in;
using explain_test::job_using_1500_us;
using explain_test::joined;
using explain_test::PERIOD_US;
using explain_test::ready_job;
using explain_test::running_job;
using explain_test::throttled_job;
using explain_test::TOL_US;
using explain_test::with;
using explain_test::woken_job;

// Job 1 at 0 that sleeps at 1500, then Event 2 at `t_us` woken.
std::vector<Input> second_activation_at(__u64 t_us)
{
    return with(with(job_using_1500_us(), in(t_us, Op::Post)),
                in(t_us, Op::Activate));
}

// ---------------------------------------------------------------- a. parse

TEST(ParseLineTest, ParsesInputLineIntoTimeAndOp)
{
    // Arrange
    const std::string text = "20000 post";

    // Act
    const ParseResult result = explain::parse_line(text);

    // Assert
    ASSERT_TRUE(result.ok) << result.error;
    EXPECT_EQ(result.line.kind, LineKind::Input);
    EXPECT_EQ(result.line.input.t_us, 20000u);
    EXPECT_EQ(result.line.input.op, Op::Post);
}

TEST(ParseLineTest, ParsesEveryScenarioOpName)
{
    // Arrange
    const std::vector<std::pair<std::string, Op>> cases = {
        {"post", Op::Post},          {"activate", Op::Activate},
        {"enqueue", Op::Enqueue},    {"run_start", Op::RunStart},
        {"run_end", Op::RunEnd},     {"promote", Op::Promote},
        {"done", Op::Done},          {"sleep", Op::Sleep}};

    for (const auto& item : cases) {
        // Act
        const ParseResult result = explain::parse_line("7 " + item.first);

        // Assert
        ASSERT_TRUE(result.ok) << item.first << ": " << result.error;
        EXPECT_EQ(result.line.input.op, item.second) << item.first;
        EXPECT_EQ(result.line.input.t_us, 7u);
    }
}

TEST(ParseLineTest, RejectsGeneratedDeadlineAndFormerArriveAsUnknownOps)
{
    // Arrange
    const std::vector<std::string> texts = {"5000 deadline", "0 arrive"};

    for (const std::string& text : texts) {
        // Act
        const ParseResult result = explain::parse_line(text);

        // Assert
        EXPECT_FALSE(result.ok) << text;
        EXPECT_NE(result.error.find("unknown op '"), std::string::npos)
            << result.error;
    }
}

TEST(ParseLineTest, IgnoresTabsSurroundingBlanksAndTrailingCarriageReturn)
{
    // Arrange
    const std::string text = " \t300\t \tenqueue  \r";

    // Act
    const ParseResult result = explain::parse_line(text);

    // Assert
    ASSERT_TRUE(result.ok) << result.error;
    EXPECT_EQ(result.line.input.t_us, 300u);
    EXPECT_EQ(result.line.input.op, Op::Enqueue);
}

TEST(ParseLineTest, AcceptsLargestTime)
{
    // Act
    const ParseResult result = explain::parse_line("4294967295 sleep");

    // Assert
    ASSERT_TRUE(result.ok) << result.error;
    EXPECT_EQ(result.line.input.t_us, 4294967295ULL);
}

TEST(ParseLineTest, RejectsMalformedInputLinesWithClearMessage)
{
    // Arrange: line text and a part of the expected message
    const std::vector<std::pair<std::string, std::string>> cases = {
        {"10 wake", "unknown op 'wake'"}, {"100", "missing op"},
        {"100 run_end 5", "extra token '5'"}, {"-5 post", "t_us"},
        {"1x post", "t_us"},              {"+5 post", "t_us"},
        {"4294967296 post", "t_us"},
        {"99999999999999999999 post", "t_us"}};

    for (const auto& item : cases) {
        // Act
        const ParseResult result = explain::parse_line(item.first);

        // Assert
        EXPECT_FALSE(result.ok) << item.first;
        EXPECT_NE(result.error.find(item.second), std::string::npos)
            << item.first << ": " << result.error;
    }
}

TEST(ParseLineTest, SkipsCommentAndBlankLines)
{
    // Arrange
    const std::vector<std::string> texts = {"", "   ", "\t\r", "# note",
                                            "  # 10 post"};

    for (const std::string& text : texts) {
        // Act
        const ParseResult result = explain::parse_line(text);

        // Assert
        ASSERT_TRUE(result.ok) << "[" << text << "]: " << result.error;
        EXPECT_EQ(result.line.kind, LineKind::Skip) << "[" << text << "]";
    }
}

TEST(ParseLineTest, ParsesContractLine)
{
    // Act
    const ParseResult result = explain::parse_line(explain_test::CONTRACT_HEAD);

    // Assert
    ASSERT_TRUE(result.ok) << result.error;
    EXPECT_EQ(result.line.kind, LineKind::Contract);
    EXPECT_EQ(result.line.contract.task, "demo");
    EXPECT_EQ(result.line.contract.budget_us, BUDGET_US);
    EXPECT_EQ(result.line.contract.period_us, PERIOD_US);
    EXPECT_EQ(result.line.contract.deadline_us, explain_test::DEADLINE_US);
}

TEST(ParseLineTest, RejectsInvalidContractLinesNamingTheBadKey)
{
    // Arrange: line text and the expected part of the message
    const std::string tail = " period_us=20000 deadline_us=5000";
    const std::vector<std::pair<std::string, std::string>> cases = {
        {"contract task=demo budget_us=2000 period_us=20000",
         "missing key deadline_us"},
        {"contract task=demo budget_us=2000" + tail + " x=1",
         "extra token 'x=1'"},
        {"contract budget_us=2000 task=demo" + tail,
         "expected key task, found 'budget_us=2000'"},
        {"contract task=demo budget_us=3000 period_us=2000 deadline_us=5000",
         "invalid budget_us '3000'"},
        {"contract task=demo budget_us=0" + tail, "invalid budget_us '0'"},
        {"contract task=demo budget_us=2000 period_us=20000 deadline_us=0",
         "invalid deadline_us '0'"},
        {"contract task=de/mo budget_us=2000" + tail, "invalid task 'de/mo'"},
        {"contract task= budget_us=2000" + tail, "invalid task ''"},
        {"contract task=demo budget_us=2000 period_us=4294967296 "
         "deadline_us=1",
         "invalid period_us '4294967296'"},
        {"contract task=demo budget_us=2k" + tail, "invalid budget_us '2k'"}};

    for (const auto& item : cases) {
        // Act
        const ParseResult result = explain::parse_line(item.first);

        // Assert
        EXPECT_FALSE(result.ok) << item.first;
        EXPECT_NE(result.error.find(item.second), std::string::npos)
            << item.first << ": " << result.error;
    }
}

TEST(ParseLineTest, RejectsTaskNameLongerThanLimit)
{
    // Arrange: every other value is valid
    const std::string name(explain::TASK_NAME_MAX + 1, 'a');
    const std::string text = "contract task=" + name +
                             " budget_us=1 period_us=1 deadline_us=1";

    // Act
    const ParseResult result = explain::parse_line(text);

    // Assert
    EXPECT_FALSE(result.ok);
    EXPECT_NE(result.error.find("invalid task"), std::string::npos)
        << result.error;
}

// ------------------------------------------------------------- b. activate

TEST(ActivateTest, FirstActivationRefillsAndOpensWindow)
{
    // Act
    const Step step = apply_all(woken_job());

    // Assert
    EXPECT_EQ(step.rule, "R1_refill");
    EXPECT_EQ(step.state.sched.meta.job_state, JOB_ACTIVE);
    EXPECT_EQ(step.state.sched.meta.run_seq, 1u);
    EXPECT_EQ(step.state.sched.cbs.remaining_us, BUDGET_US);
    EXPECT_EQ(explain::window_end_us(step.state.sched.cbs), PERIOD_US);
    EXPECT_FALSE(has_flag(step, JOB_FLAG_CARRYOVER));
}

TEST(ActivateTest, ActivationStartsNoJobAndConcernsNone)
{
    // Act
    const Step step = apply_all(woken_job());

    // Assert
    EXPECT_FALSE(step.state.jobs.in_progress.has_value());
    EXPECT_EQ(explain::queued_count(step.state.jobs), 1u);
    EXPECT_FALSE(step.step_job.has_value());
    EXPECT_FALSE(step.abs_deadline_us.has_value());
}

TEST(ActivateTest, ActivationAtWindowEndRefills)
{
    // Act
    const Step step = apply_all(second_activation_at(PERIOD_US));

    // Assert
    EXPECT_EQ(step.rule, "R1_refill");
    EXPECT_EQ(step.state.sched.cbs.remaining_us, BUDGET_US);
    EXPECT_EQ(explain::window_end_us(step.state.sched.cbs), 2 * PERIOD_US);
    EXPECT_EQ(step.state.sched.meta.run_seq, 2u);
}

TEST(ActivateTest, ActivationExactlyAtToleranceBeforeWindowEndRefills)
{
    // Arrange
    const __u64 t_us = PERIOD_US - TOL_US;

    // Act
    const Step step = apply_all(second_activation_at(t_us));

    // Assert
    EXPECT_EQ(step.rule, "R1_refill");
    EXPECT_EQ(explain::window_end_us(step.state.sched.cbs), t_us + PERIOD_US);
    EXPECT_FALSE(has_flag(step, JOB_FLAG_CARRYOVER));
}

TEST(ActivateTest, ActivationOneMicrosecondOutsideToleranceKeepsCarryover)
{
    // Arrange
    const __u64 t_us = PERIOD_US - TOL_US - 1;

    // Act
    const Step step = apply_all(second_activation_at(t_us));

    // Assert
    EXPECT_EQ(step.rule, "R1_keep_carryover");
    EXPECT_EQ(step.state.sched.cbs.remaining_us, BUDGET_US - 1500u);
    EXPECT_EQ(explain::window_end_us(step.state.sched.cbs), PERIOD_US);
    EXPECT_TRUE(has_flag(step, JOB_FLAG_CARRYOVER));
}

TEST(ActivateTest, ActivationWhileActiveNamesTheActiveInterval)
{
    // Act: checked before the queue, so a queued Job does not matter
    const ApplyResult result =
        apply_after(with(woken_job(), in(5, Op::Post)), in(10, Op::Activate));

    // Assert
    EXPECT_EQ(result.status, ApplyStatus::ScenarioError);
    EXPECT_EQ(result.error, "activate needs a sleeping worker (the execution "
                            "interval is active)");
}

TEST(ActivateTest, ActivationWithoutQueuedJobIsScenarioError)
{
    // Act
    const ApplyResult result = apply_after({}, in(0, Op::Activate));

    // Assert
    EXPECT_EQ(result.status, ApplyStatus::ScenarioError);
    EXPECT_EQ(result.error, "activate needs a queued Job: in this model only "
                            "a post wakes the worker");
}

TEST(ActivateTest, ApplyLeavesInputStateUnchanged)
{
    // Arrange
    const Contract contract = demo_contract();
    const ApplyResult posted =
        explain::apply_input(explain::initial_state(contract), contract,
                             in(0, Op::Post));
    const ModelState before = posted.step.state;
    const ModelState copy = before;

    // Act
    const ApplyResult result =
        explain::apply_input(before, contract, in(0, Op::Activate));

    // Assert
    EXPECT_EQ(result.status, ApplyStatus::Ok);
    EXPECT_EQ(before.sched.meta.job_state, copy.sched.meta.job_state);
    EXPECT_EQ(before.sched.meta.run_seq, copy.sched.meta.run_seq);
    EXPECT_EQ(before.sched.cbs.replenish_at_ns, copy.sched.cbs.replenish_at_ns);
    EXPECT_EQ(before.jobs.queue, copy.jobs.queue);
}

TEST(ActivateTest, InitialStateFollowsDaemonSetup)
{
    // Act
    const ModelState state = explain::initial_state(demo_contract());

    // Assert
    EXPECT_EQ(state.sched.cbs.budget_us, BUDGET_US);
    EXPECT_EQ(state.sched.cbs.period_us, PERIOD_US);
    EXPECT_EQ(state.sched.cbs.remaining_us, BUDGET_US);
    EXPECT_EQ(state.sched.cbs.replenish_at_ns, 0u);
    EXPECT_EQ(state.sched.cbs.throttled, 0u);
    EXPECT_EQ(state.sched.meta.job_state, JOB_WAITING);
    EXPECT_EQ(state.sched.meta.run_seq, 0u);
    EXPECT_FALSE(explain::window_end_us(state.sched.cbs).has_value());
    EXPECT_TRUE(state.jobs.jobs.empty());
    EXPECT_FALSE(state.jobs.in_progress.has_value());
}

// ------------------------------------------------------------------ c. run

TEST(RunTest, FirstRunStartIsFirstRunAndLaterOneIsResume)
{
    // Arrange
    const std::vector<Input> first =
        with(ready_job(), in(100, Op::RunStart));
    const std::vector<Input> second =
        joined(first, {in(800, Op::RunEnd), in(800, Op::Enqueue),
                       in(900, Op::RunStart)});

    // Act
    const Step first_step = apply_all(first);
    const Step second_step = apply_all(second);

    // Assert
    EXPECT_EQ(first_step.rule, "first_run");
    EXPECT_EQ(second_step.rule, "resume_run");
    EXPECT_EQ(second_step.state.sched.meta.t_start_ns, explain::model_ns(100));
    EXPECT_FALSE(first_step.charged_us.has_value());
}

TEST(RunTest, RunEndChargesElapsedTime)
{
    // Arrange
    const std::vector<Input> inputs =
        with(with(ready_job(), in(100, Op::RunStart)), in(1600, Op::RunEnd));

    // Act
    const Step step = apply_all(inputs);

    // Assert
    EXPECT_EQ(step.rule, "R2_charge");
    EXPECT_EQ(step.charged_us, 1500u);
    EXPECT_EQ(step.state.sched.cbs.remaining_us, 500u);
    EXPECT_EQ(step.state.sched.cbs.exec_start_ns, 0u);
}

TEST(RunTest, RunEndSaturatesRemainingAtZero)
{
    // Act
    const Step step = apply_all(with(running_job(), in(2500, Op::RunEnd)));

    // Assert
    EXPECT_EQ(step.charged_us, 2500u);
    EXPECT_EQ(step.state.sched.cbs.remaining_us, 0u);
    EXPECT_EQ(step.state.sched.cbs.throttled, 0u);
}

TEST(RunTest, RunStartWhileThrottledIsScenarioError)
{
    // Act
    const ApplyResult result =
        apply_after(throttled_job(), in(3000, Op::RunStart));

    // Assert
    EXPECT_EQ(result.status, ApplyStatus::ScenarioError);
    EXPECT_EQ(result.error, "run_start needs a queued task that may run: "
                            "enqueue it (R2_ready) or promote it (R3_refill) "
                            "first");
}

TEST(RunTest, RunEndWhenNotRunningIsScenarioError)
{
    // Act
    const ApplyResult result = apply_after(ready_job(), in(10, Op::RunEnd));

    // Assert
    EXPECT_EQ(result.status, ApplyStatus::ScenarioError);
    EXPECT_EQ(result.error, "run_end needs a running task");
}

// -------------------------------------------------------------- d. enqueue

TEST(EnqueueTest, EnqueueWithBudgetIsReady)
{
    // Act
    const Step step = apply_all(ready_job());

    // Assert
    EXPECT_EQ(step.rule, "R2_ready");
    EXPECT_EQ(step.state.sched.cbs.throttled, 0u);
    EXPECT_FALSE(has_flag(step, JOB_FLAG_THROTTLED));
}

TEST(EnqueueTest, EnqueueWithoutBudgetEntersThrottle)
{
    // Act
    const Step step = apply_all(throttled_job());

    // Assert
    EXPECT_EQ(step.rule, "R2_throttle_enter");
    EXPECT_EQ(step.state.sched.cbs.throttled, 1u);
    EXPECT_EQ(step.state.sched.cbs.remaining_us, 0u);
    EXPECT_EQ(explain::window_end_us(step.state.sched.cbs), PERIOD_US);
    EXPECT_TRUE(has_flag(step, JOB_FLAG_THROTTLED));
}

TEST(EnqueueTest, EnqueueWhileThrottledStaysThrottled)
{
    // Act
    const Step step = apply_all(with(throttled_job(), in(5000, Op::Enqueue)));

    // Assert
    EXPECT_EQ(step.rule, "R2_throttle_stay");
    EXPECT_EQ(step.state.sched.cbs.throttled, 1u);
    EXPECT_EQ(step.state.sched.cbs.throttle_episodes, 1u);
}

TEST(EnqueueTest, EnqueueWhileRunningIsScenarioError)
{
    // Act
    const ApplyResult result = apply_after(running_job(), in(10, Op::Enqueue));

    // Assert
    EXPECT_EQ(result.status, ApplyStatus::ScenarioError);
    EXPECT_EQ(result.error, "enqueue needs an active execution interval that "
                            "is not running");
}

// -------------------------------------------------------------- e. promote

TEST(PromoteTest, PromoteBeforeWindowEndRefillsNothing)
{
    // Act
    const Step step =
        apply_all(with(throttled_job(), in(PERIOD_US - 1000, Op::Promote)));

    // Assert
    EXPECT_EQ(step.rule, "R3_no_refill");
    EXPECT_EQ(step.state.sched.cbs.throttled, 1u);
    EXPECT_EQ(step.state.sched.cbs.remaining_us, 0u);
    EXPECT_FALSE(step.late_us.has_value());
}

TEST(PromoteTest, PromoteAtWindowEndRefillsWithZeroLateness)
{
    // Act
    const Step step =
        apply_all(with(throttled_job(), in(PERIOD_US, Op::Promote)));

    // Assert
    EXPECT_EQ(step.rule, "R3_refill");
    EXPECT_EQ(step.late_us, 0u);
    EXPECT_EQ(step.state.sched.cbs.throttled, 0u);
    EXPECT_EQ(step.state.sched.cbs.remaining_us, BUDGET_US);
    EXPECT_EQ(explain::window_end_us(step.state.sched.cbs), 2 * PERIOD_US);
    EXPECT_EQ(step.state.sched.meta.queue_key_ns, explain::model_ns(PERIOD_US));
    EXPECT_TRUE(has_flag(step, JOB_FLAG_THROTTLED));
}

TEST(PromoteTest, PromoteAfterWindowEndReportsLatenessAndStartsWindowThen)
{
    // Arrange
    const __u64 t_us = PERIOD_US + 300;

    // Act
    const Step step = apply_all(with(throttled_job(), in(t_us, Op::Promote)));

    // Assert
    EXPECT_EQ(step.rule, "R3_refill");
    EXPECT_EQ(step.late_us, 300u);
    EXPECT_EQ(explain::window_end_us(step.state.sched.cbs), t_us + PERIOD_US);
}

TEST(PromoteTest, PromoteWhenNotThrottledIsScenarioError)
{
    // Act
    const ApplyResult result = apply_after(ready_job(), in(10, Op::Promote));

    // Assert
    EXPECT_EQ(result.status, ApplyStatus::ScenarioError);
    EXPECT_EQ(result.error, "promote needs a throttled task that is not "
                            "running");
}

// ---------------------------------------------------------------- f. sleep

TEST(SleepTest, SleepEndsIntervalAndConcernsNoJob)
{
    // Act
    const Step step = apply_all(job_using_1500_us());

    // Assert
    EXPECT_EQ(step.rule, "interval_end");
    EXPECT_EQ(step.state.sched.meta.job_state, JOB_WAITING);
    EXPECT_FALSE(step.step_job.has_value());
    EXPECT_FALSE(step.abs_deadline_us.has_value());
}

TEST(SleepTest, SleepWhileThrottledIsScenarioError)
{
    // Act
    const ApplyResult result =
        apply_after(throttled_job(), in(3000, Op::Sleep));

    // Assert
    EXPECT_EQ(result.status, ApplyStatus::ScenarioError);
    EXPECT_EQ(result.error, "sleep needs a task that has just stopped running "
                            "(run_end)");
}

}  // namespace
