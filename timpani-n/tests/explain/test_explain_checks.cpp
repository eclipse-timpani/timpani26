// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Host tests of the explain mode, part 2: contract bounds and contract
// checks, the scenario-consistency checks of the explain-only task place,
// the internal-error path, and the Minimum Inter-arrival Time (optional
// mit_us key, derived_mit_violation on the post step).
// Times are model microseconds.

#include <string>
#include <utility>
#include <vector>

#include <gtest/gtest.h>

#include "explain_test_util.h"

namespace
{

using explain::ApplyResult;
using explain::ApplyStatus;
using explain::Input;
using explain::ModelState;
using explain::Op;
using explain::ParseResult;
using explain::Place;
using explain::Step;
using explain_test::apply_after;
using explain_test::apply_all;
using explain_test::apply_all_with;
using explain_test::BUDGET_US;
using explain_test::CONTRACT_HEAD;
using explain_test::demo_contract;
using explain_test::demo_contract_with_mit;
using explain_test::in;
using explain_test::joined;
using explain_test::MIT_US;
using explain_test::PERIOD_US;
using explain_test::ready_job;
using explain_test::running_job;
using explain_test::with;
using explain_test::woken_job;

constexpr __u64 PARTIAL_BUDGET_US = 500;

std::vector<Input> stopped_job()
{
    return with(running_job(), in(1000, Op::RunEnd));
}

std::vector<Input> stopped_without_budget()
{
    return with(running_job(), in(BUDGET_US, Op::RunEnd));
}

ParseResult parse(const std::string& text)
{
    return explain::parse_line(text);
}

// ------------------------------------------------------- contract bounds

TEST(ContractBoundsTest, AcceptsBudgetEqualToPeriod)
{
    // Act
    const ParseResult result = parse(
        "contract task=demo budget_us=20000 period_us=20000 "
        "deadline_us=20000");

    // Assert
    ASSERT_TRUE(result.ok) << result.error;
    EXPECT_EQ(result.line.contract.budget_us, 20000u);
}

TEST(ContractBoundsTest, AcceptsSmallestAndLargestValues)
{
    // Arrange
    const std::vector<std::string> texts = {
        "contract task=a budget_us=1 period_us=1 deadline_us=1",
        "contract task=a budget_us=4294967295 period_us=4294967295 "
        "deadline_us=4294967295"};

    for (const std::string& text : texts) {
        // Act
        const ParseResult result = parse(text);

        // Assert
        ASSERT_TRUE(result.ok) << text << ": " << result.error;
    }
}

TEST(ContractBoundsTest, AcceptsTaskNameOfExactlyTheLimitWithAllCharacters)
{
    // Arrange
    const std::string chars = "AZaz09_.-";
    const std::string name =
        chars + std::string(explain::TASK_NAME_MAX - chars.size(), 'x');

    // Act
    const ParseResult result = parse("contract task=" + name +
                                     " budget_us=1 period_us=1 deadline_us=1");

    // Assert
    ASSERT_TRUE(result.ok) << result.error;
    EXPECT_EQ(result.line.contract.task, name);
}

// ------------------------------------------------------- contract checks

TEST(ContractCheckTest, RejectsMitBelowPeriodNamingTheDesignAssumption)
{
    // Act
    const ParseResult result = parse(CONTRACT_HEAD + " mit_us=19999");

    // Assert
    ASSERT_FALSE(result.ok);
    EXPECT_EQ(result.error,
              "contract: mit_us 19999 is below period_us 20000: the design "
              "assumes T_s <= MIT (period_us <= mit_us)");
}

TEST(ContractCheckTest, RejectsDeadlineAboveMitCitingCbs004)
{
    // Act
    const ParseResult result =
        parse("contract task=demo budget_us=2000 period_us=20000 "
              "deadline_us=25001 mit_us=25000");

    // Assert
    ASSERT_FALSE(result.ok);
    EXPECT_EQ(result.error,
              "contract: deadline_us 25001 is above mit_us 25000: the design "
              "assumes D <= MIT (REQ-008 CBS-004)");
}

TEST(ContractCheckTest, DeadlineIsCheckedAgainstTheResolvedMit)
{
    // Act: no mit_us key, so MIT = period_us = 20000
    const ParseResult result =
        parse("contract task=demo budget_us=2000 period_us=20000 "
              "deadline_us=20001");

    // Assert
    ASSERT_FALSE(result.ok);
    EXPECT_EQ(result.error,
              "contract: deadline_us 20001 is above mit_us 20000: the design "
              "assumes D <= MIT (REQ-008 CBS-004)");
}

TEST(ContractCheckTest, MitBelowPeriodIsReportedBeforeDeadlineAboveMit)
{
    // Act: both checks fail
    const ParseResult result =
        parse("contract task=demo budget_us=2000 period_us=20000 "
              "deadline_us=19000 mit_us=10000");

    // Assert
    ASSERT_FALSE(result.ok);
    EXPECT_NE(result.error.find("mit_us 10000 is below period_us 20000"),
              std::string::npos)
        << result.error;
}

TEST(ContractCheckTest, AcceptsDeadlineEqualToMit)
{
    // Act
    const ParseResult result =
        parse("contract task=demo budget_us=2000 period_us=20000 "
              "deadline_us=20000");

    // Assert
    ASSERT_TRUE(result.ok) << result.error;
    EXPECT_EQ(result.line.contract.deadline_us, 20000u);
}

TEST(ContractCheckTest, RejectsBudgetAboveDeadlineCitingMod004)
{
    // Act: C_s = C (REQ-008 §2.9), and MOD-004 / D-09 (4) need C <= D
    const ParseResult result =
        parse("contract task=demo budget_us=5001 period_us=20000 "
              "deadline_us=5000");

    // Assert
    ASSERT_FALSE(result.ok);
    EXPECT_EQ(result.error,
              "contract: budget_us 5001 is above deadline_us 5000: the design "
              "assumes C <= D (REQ-008 MOD-004, DDR-008 D-09; budget C_s = C)");
}

TEST(ContractCheckTest, AcceptsBudgetEqualToDeadline)
{
    // Act
    const ParseResult result =
        parse("contract task=demo budget_us=5000 period_us=20000 "
              "deadline_us=5000");

    // Assert
    ASSERT_TRUE(result.ok) << result.error;
    EXPECT_EQ(result.line.contract.budget_us, 5000u);
}

TEST(ContractCheckTest, BudgetIsCheckedAgainstDeadlineWithMitResolved)
{
    // Act: no mit_us key; C <= T = MIT holds, C <= D does not
    const ParseResult result =
        parse("contract task=demo budget_us=2001 period_us=20000 "
              "deadline_us=2000");

    // Assert
    ASSERT_FALSE(result.ok);
    EXPECT_NE(result.error.find("budget_us 2001 is above deadline_us 2000"),
              std::string::npos)
        << result.error;
}

// ------------------------------------------------------------ task place

TEST(PlaceTest, RunStartRightAfterActivationWithoutEnqueueIsScenarioError)
{
    // Act
    const ApplyResult result = apply_after(woken_job(), in(0, Op::RunStart));

    // Assert
    EXPECT_EQ(result.status, ApplyStatus::ScenarioError);
    EXPECT_NE(result.error.find("run_start needs a queued task"),
              std::string::npos)
        << result.error;
}

TEST(PlaceTest, RunStartAfterRunEndWithoutEnqueueIsScenarioError)
{
    // Act
    const ApplyResult result =
        apply_after(stopped_without_budget(), in(BUDGET_US, Op::RunStart));

    // Assert
    EXPECT_EQ(result.status, ApplyStatus::ScenarioError);
}

TEST(PlaceTest, EnqueueAfterRunEndWithoutBudgetThrottlesInsteadOfRunning)
{
    // Act
    const Step step =
        apply_all(with(stopped_without_budget(), in(BUDGET_US, Op::Enqueue)));

    // Assert
    EXPECT_EQ(step.rule, "R2_throttle_enter");
    EXPECT_EQ(step.state.sched.place, Place::Throttled);
}

TEST(PlaceTest, SleepOfATaskThatNeverRanIsScenarioError)
{
    // Arrange
    const std::vector<std::vector<Input>> prefixes = {woken_job(),
                                                      ready_job()};

    for (const auto& prefix : prefixes) {
        // Act
        const ApplyResult result = apply_after(prefix, in(10, Op::Sleep));

        // Assert
        EXPECT_EQ(result.status, ApplyStatus::ScenarioError);
        EXPECT_NE(result.error.find("sleep needs a task that has just "
                                    "stopped running"),
                  std::string::npos)
            << result.error;
    }
}

TEST(PlaceTest, PlaceFollowsEveryOp)
{
    // Arrange: (inputs, expected place after the last one)
    const std::vector<Input> throttled =
        with(stopped_without_budget(), in(BUDGET_US, Op::Enqueue));
    const std::vector<std::pair<std::vector<Input>, Place>> cases = {
        {{in(0, Op::Post)}, Place::Asleep},
        {woken_job(), Place::Woken},
        {ready_job(), Place::Ready},
        {running_job(), Place::Running},
        {with(running_job(), in(10, Op::Done)), Place::Running},
        {stopped_job(), Place::Stopped},
        {with(stopped_job(), in(1000, Op::Enqueue)), Place::Ready},
        {with(throttled, in(PERIOD_US, Op::Promote)), Place::Ready},
        {with(throttled, in(PERIOD_US - 1, Op::Promote)), Place::Throttled}};

    for (std::size_t i = 0; i < cases.size(); ++i) {
        // Act
        const Step step = apply_all(cases[i].first);

        // Assert
        EXPECT_EQ(step.state.sched.place, cases[i].second) << "case " << i;
    }
}

TEST(PlaceTest, SleepAfterDoneAndRunEndMakesThePlaceAsleep)
{
    // Act
    const Step step = apply_all(explain_test::job_using_1500_us());

    // Assert
    EXPECT_EQ(step.state.sched.place, Place::Asleep);
}

TEST(PlaceTest, OverrunPastRemainingBudgetIsChargedInFull)
{
    // Act: a slice that ends late (tick granularity) is not rejected
    const Step step = apply_all(
        with(running_job(), in(BUDGET_US + PARTIAL_BUDGET_US, Op::RunEnd)));

    // Assert
    EXPECT_EQ(step.charged_us, BUDGET_US + PARTIAL_BUDGET_US);
    EXPECT_EQ(step.state.sched.cbs.remaining_us, 0u);
}

// --------------------------------------------------------- internal error

TEST(InternalErrorTest, DuePromotionWithoutRefillIsInternalError)
{
    // Arrange: a state the scenario checks exclude, built by hand: a
    // throttled server that still has budget and never opened a window.
    ModelState state = explain::initial_state(demo_contract());
    state.sched.meta.job_state = JOB_ACTIVE;
    state.sched.cbs.throttled = 1;
    state.sched.cbs.remaining_us = PARTIAL_BUDGET_US;
    state.sched.cbs.replenish_at_ns = 0;
    state.sched.place = Place::Throttled;

    // Act
    const ApplyResult result =
        explain::apply_input(state, demo_contract(), in(0, Op::Promote));

    // Assert
    EXPECT_EQ(result.status, ApplyStatus::InternalError);
    EXPECT_NE(result.error.find("cbs_promote_is_refill"), std::string::npos)
        << result.error;
}

TEST(InternalErrorTest, ApplyStatusMapsToExitCode)
{
    // Act / Assert
    EXPECT_EQ(explain::exit_code_for(ApplyStatus::Ok), explain::EXIT_OK);
    EXPECT_EQ(explain::exit_code_for(ApplyStatus::ScenarioError),
              explain::EXIT_SCENARIO);
    EXPECT_EQ(explain::exit_code_for(ApplyStatus::InternalError),
              explain::EXIT_INTERNAL);
}

// --------------------------------------------------------- MIT: parsing

TEST(MitParseTest, ParsesOptionalMitAsLastKey)
{
    // Act
    const ParseResult result = parse(CONTRACT_HEAD + " mit_us=25000");

    // Assert
    ASSERT_TRUE(result.ok) << result.error;
    EXPECT_EQ(result.line.contract.mit_us, 25000u);
}

TEST(MitParseTest, AbsentMitResolvesToPeriod)
{
    // Act
    const ParseResult result = parse(CONTRACT_HEAD);

    // Assert
    ASSERT_TRUE(result.ok) << result.error;
    EXPECT_EQ(result.line.contract.mit_us, PERIOD_US);
}

TEST(MitParseTest, RejectsMitOutOfRangeOrNotAnInteger)
{
    // Arrange
    const std::vector<std::string> values = {"0", "4294967296", "2k", "",
                                             "-1", "+20000"};

    for (const std::string& value : values) {
        // Act
        const ParseResult result = parse(CONTRACT_HEAD + " mit_us=" + value);

        // Assert
        ASSERT_FALSE(result.ok) << value;
        EXPECT_NE(result.error.find("invalid mit_us '" + value + "'"),
                  std::string::npos)
            << result.error;
    }
}

TEST(MitParseTest, RejectsMitInWrongPositionOrTwice)
{
    // Arrange: (line, expected message part)
    const std::vector<std::pair<std::string, std::string>> cases = {
        {"contract task=demo budget_us=2000 period_us=20000 mit_us=20000 "
         "deadline_us=5000",
         "expected key deadline_us, found 'mit_us=20000'"},
        {CONTRACT_HEAD + " x=1 mit_us=20000", "extra token 'x=1'"},
        {CONTRACT_HEAD + " mit_us=20000 mit_us=30000",
         "extra token 'mit_us=30000'"},
        {CONTRACT_HEAD + " mit_us=20000 x=1", "extra token 'x=1'"}};

    for (const auto& item : cases) {
        // Act
        const ParseResult result = parse(item.first);

        // Assert
        ASSERT_FALSE(result.ok) << item.first;
        EXPECT_NE(result.error.find(item.second), std::string::npos)
            << result.error;
    }
}

// ------------------------------------------------- MIT: derived flag

// Event 1 at 0, processed for 1000 us; then Event 2 at `t_us`.
Step second_post_at(__u64 t_us)
{
    const std::vector<Input> job1 = joined(
        running_job(),
        {in(1000, Op::Done), in(1000, Op::RunEnd), in(1000, Op::Sleep)});
    return apply_all(with(job1, in(t_us, Op::Post)));
}

TEST(MitFlagTest, FirstPostIsNeverAViolation)
{
    // Act
    const Step step = apply_all_with(demo_contract_with_mit(4294967295u),
                                     {in(0, Op::Post)});

    // Assert
    EXPECT_FALSE(step.flags.is_mit_violation);
}

TEST(MitFlagTest, IntervalEqualToMitIsNoViolation)
{
    // Act
    const Step step = second_post_at(MIT_US);

    // Assert
    EXPECT_FALSE(step.flags.is_mit_violation);
}

TEST(MitFlagTest, IntervalOneMicrosecondShorterThanMitIsViolation)
{
    // Act
    const Step step = second_post_at(MIT_US - 1);

    // Assert
    EXPECT_TRUE(step.flags.is_mit_violation);
}

TEST(MitFlagTest, IntervalCountsFromPreviousPostEvenIfItViolated)
{
    // Arrange: post 2 at 8000 violates; post 3 comes 1 us less than the MIT
    // after post 2 but more than the MIT after post 1.
    const __u64 post3_us = 8000 + MIT_US - 1;
    const std::vector<Input> inputs = {in(0, Op::Post), in(8000, Op::Post),
                                       in(post3_us, Op::Post)};

    // Act
    const Step step = apply_all(inputs);

    // Assert
    EXPECT_GT(post3_us, MIT_US);
    EXPECT_TRUE(step.flags.is_mit_violation);
}

TEST(MitFlagTest, IntervalCountsFromThePreviousPostNotFromTheActivation)
{
    // Arrange: Event 1 at 0 wakes the worker only at 1000; Event 2 comes
    // exactly one MIT after Event 1 (19000 us after the activation).
    const std::vector<Input> inputs = {
        in(0, Op::Post),       in(1000, Op::Activate), in(1000, Op::Enqueue),
        in(1000, Op::RunStart), in(2000, Op::Done),    in(2000, Op::RunEnd),
        in(2000, Op::Sleep),   in(MIT_US, Op::Post)};

    // Act
    const Step step = apply_all(inputs);

    // Assert
    EXPECT_FALSE(step.flags.is_mit_violation);
}

TEST(MitFlagTest, OnlyThePostStepCarriesTheFlag)
{
    // Arrange: Event 2 violates the MIT and wakes the worker
    const std::vector<Input> story = joined(
        running_job(),
        {in(1000, Op::Done), in(1000, Op::RunEnd), in(1000, Op::Sleep),
         in(8000, Op::Post), in(8000, Op::Activate), in(8000, Op::Enqueue)});
    const std::size_t post_index = story.size() - 3;

    for (std::size_t i = 0; i < story.size(); ++i) {
        // Act
        const Step step = apply_all(
            std::vector<Input>(story.begin(), story.begin() + i + 1));

        // Assert
        EXPECT_EQ(step.flags.is_mit_violation, i == post_index)
            << "input " << i;
    }
}

TEST(MitFlagTest, ActivationRuleIsTheSameWithAndWithoutViolation)
{
    // Arrange: identical inputs; post 2 at the period keeps MIT = period
    // and violates MIT = 4294967295.
    const std::vector<Input> job1 = joined(
        running_job(),
        {in(1000, Op::Done), in(1000, Op::RunEnd), in(1000, Op::Sleep)});
    const std::vector<Input> posted = with(job1, in(PERIOD_US, Op::Post));
    const std::vector<Input> story = with(posted, in(PERIOD_US, Op::Activate));

    // Act
    const Step quiet_post =
        apply_all_with(demo_contract_with_mit(PERIOD_US), posted);
    const Step loud_post =
        apply_all_with(demo_contract_with_mit(4294967295u), posted);
    const Step quiet = apply_all_with(demo_contract_with_mit(PERIOD_US), story);
    const Step loud =
        apply_all_with(demo_contract_with_mit(4294967295u), story);

    // Assert
    EXPECT_FALSE(quiet_post.flags.is_mit_violation);
    EXPECT_TRUE(loud_post.flags.is_mit_violation);
    EXPECT_EQ(quiet.rule, "R1_refill");
    EXPECT_EQ(loud.rule, quiet.rule);
    EXPECT_EQ(loud.state.sched.cbs.remaining_us,
              quiet.state.sched.cbs.remaining_us);
    EXPECT_EQ(loud.state.sched.cbs.replenish_at_ns,
              quiet.state.sched.cbs.replenish_at_ns);
}

}  // namespace
