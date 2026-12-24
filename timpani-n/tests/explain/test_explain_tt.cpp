// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Host tests of the explain mode, part 6: the TT layer on its own. Parsing
// of the tt line and of the TT ops, the TT checks, the design's blocking
// term, us_until_next_tt, and the TT inputs (tt_release, tt_run_start,
// tt_sleep) with their preconditions, deadline check, FaultMonitor count
// and slot check (README.md, "TT line", "TT layer"). Times are model us.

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
using explain::LineKind;
using explain::Op;
using explain::ParseResult;
using explain::Step;
using explain::TtContract;
using explain::TtPlace;
using explain_test::apply_after_tt;
using explain_test::apply_all_tt;
using explain_test::brake_tt;
using explain_test::in;
using explain_test::joined;
using explain_test::TT_LINE;

// One TT run of the release at `t_rel` that ends at `end_us`.
std::vector<Input> tt_run(__u64 t_rel, __u64 end_us)
{
    return {in(t_rel, Op::TtRelease), in(t_rel, Op::TtRunStart),
            in(end_us, Op::TtSleep)};
}

// The tt_sleep steps of runs ending `ends_us[k]` after release k*P.
std::vector<Step> tt_sleeps(const std::vector<__u64>& ends_us, __u32 max_dmiss)
{
    std::vector<Step> sleeps;
    std::vector<Input> inputs;
    for (std::size_t k = 0; k < ends_us.size(); ++k) {
        inputs = joined(inputs, tt_run(k * explain_test::TT_PERIOD_US,
                                       k * explain_test::TT_PERIOD_US +
                                           ends_us[k]));
        sleeps.push_back(apply_all_tt(inputs, 0, brake_tt(max_dmiss)));
    }
    return sleeps;
}

// ------------------------------------------------------------ tt line

TEST(TtParseTest, ParsesTtLineWithMaxDmissDefaultingToZero)
{
    // Act
    const ParseResult result = explain::parse_line(TT_LINE);

    // Assert
    ASSERT_TRUE(result.ok) << result.error;
    EXPECT_EQ(result.line.kind, LineKind::Tt);
    EXPECT_EQ(result.line.tt.task, "brake");
    EXPECT_EQ(result.line.tt.period_us, 10000u);
    EXPECT_EQ(result.line.tt.wcet_us, 2000u);
    EXPECT_EQ(result.line.tt.deadline_us, 5000u);
    EXPECT_EQ(result.line.tt.max_dmiss, 0u);
}

TEST(TtParseTest, ParsesOptionalMaxDmissAsLastKeyFromZeroToLargest)
{
    // Arrange
    const std::vector<std::pair<std::string, __u32>> cases = {
        {"0", 0u}, {"1", 1u}, {"4294967295", 4294967295u}};

    for (const auto& item : cases) {
        // Act
        const ParseResult result =
            explain::parse_line(TT_LINE + " max_dmiss=" + item.first);

        // Assert
        ASSERT_TRUE(result.ok) << result.error;
        EXPECT_EQ(result.line.tt.max_dmiss, item.second);
    }
}

TEST(TtParseTest, AcceptsWcetEqualToDeadlineEqualToPeriodAndLargestValues)
{
    // Arrange
    const std::vector<std::string> texts = {
        "tt task=a period_us=7 wcet_us=7 deadline_us=7",
        "tt task=a period_us=4294967295 wcet_us=4294967295 "
        "deadline_us=4294967295"};

    for (const std::string& text : texts) {
        // Act
        const ParseResult result = explain::parse_line(text);

        // Assert
        EXPECT_TRUE(result.ok) << text << ": " << result.error;
    }
}

TEST(TtParseTest, RejectsKeyErrorsWithTheReadmeMessages)
{
    // Arrange
    const std::string head = "tt task=a period_us=10 wcet_us=1 deadline_us=5";
    const std::vector<std::pair<std::string, std::string>> cases = {
        {"tt", "tt: missing key task"},
        {"tt task=a period_us=10 wcet_us=1", "tt: missing key deadline_us"},
        {"tt task=a wcet_us=1 period_us=10 deadline_us=5",
         "tt: expected key period_us, found 'wcet_us=1'"},
        {"tt period_us=10", "tt: expected key task, found 'period_us=10'"},
        {head + " foo=1", "tt: extra token 'foo=1'"},
        {head + " max_dmiss=1 max_dmiss=2", "tt: extra token 'max_dmiss=2'"},
        {head + " max_dmiss=1 x", "tt: extra token 'x'"},
        {"tt task=a! period_us=10 wcet_us=1 deadline_us=5",
         "tt: invalid task 'a!': 1 to 64 characters of A-Z a-z 0-9 _ . -"},
        {"tt task=a period_us=0 wcet_us=1 deadline_us=5",
         "tt: invalid period_us '0': expected an integer 1..4294967295"},
        {"tt task=a period_us=4294967296 wcet_us=1 deadline_us=5",
         "tt: invalid period_us '4294967296': expected an integer "
         "1..4294967295"},
        {"tt task=a period_us=10 wcet_us=x deadline_us=5",
         "tt: invalid wcet_us 'x': expected an integer 1..4294967295"},
        {"tt task=a period_us=10 wcet_us=1 deadline_us=-1",
         "tt: invalid deadline_us '-1': expected an integer 1..4294967295"},
        {head + " max_dmiss=4294967296",
         "tt: invalid max_dmiss '4294967296': expected an integer "
         "0..4294967295"},
        {head + " max_dmiss=", "tt: invalid max_dmiss '': expected an "
                               "integer 0..4294967295"}};

    for (const auto& item : cases) {
        // Act
        const ParseResult result = explain::parse_line(item.first);

        // Assert
        EXPECT_FALSE(result.ok) << item.first;
        EXPECT_EQ(result.error, item.second) << item.first;
    }
}

TEST(TtParseTest, KeyPresenceIsCheckedBeforeValuesAndValuesInKeyOrder)
{
    // Arrange
    const std::vector<std::pair<std::string, std::string>> cases = {
        {"tt task=a! period_us=0", "tt: missing key wcet_us"},
        {"tt task=a! period_us=0 wcet_us=0 deadline_us=0 extra",
         "tt: extra token 'extra'"},
        {"tt task=a! period_us=0 wcet_us=0 deadline_us=0",
         "tt: invalid task 'a!': 1 to 64 characters of A-Z a-z 0-9 _ . -"},
        {"tt task=a period_us=0 wcet_us=0 deadline_us=0",
         "tt: invalid period_us '0': expected an integer 1..4294967295"},
        {"tt task=a period_us=5 wcet_us=0 deadline_us=0",
         "tt: invalid wcet_us '0': expected an integer 1..4294967295"}};

    for (const auto& item : cases) {
        // Act
        const ParseResult result = explain::parse_line(item.first);

        // Assert
        EXPECT_EQ(result.error, item.second) << item.first;
    }
}

TEST(TtCheckTest, RejectsWcetAboveDeadlineCitingPlaceTtSlots)
{
    // Act
    const ParseResult result = explain::parse_line(
        "tt task=a period_us=10000 wcet_us=5001 deadline_us=5000");

    // Assert
    EXPECT_FALSE(result.ok);
    EXPECT_EQ(result.error,
              "tt: wcet_us 5001 is above deadline_us 5000: timpani-o cannot "
              "place the slot in its frame (TtSlotConflict, place_tt_slots)");
}

TEST(TtCheckTest, RejectsDeadlineAbovePeriodAsAModelPremise)
{
    // Act
    const ParseResult result = explain::parse_line(
        "tt task=a period_us=10000 wcet_us=2000 deadline_us=10001");

    // Assert
    EXPECT_FALSE(result.ok);
    EXPECT_EQ(result.error,
              "tt: deadline_us 10001 is above period_us 10000: the model "
              "assumes one run per period (D <= P)");
}

TEST(TtCheckTest, WcetCheckComesBeforeDeadlineCheck)
{
    // Act: W > D > P
    const ParseResult result = explain::parse_line(
        "tt task=a period_us=100 wcet_us=300 deadline_us=200");

    // Assert
    EXPECT_NE(result.error.find("wcet_us 300 is above deadline_us 200"),
              std::string::npos)
        << result.error;
}

TEST(TtParseTest, ParsesTheNewOpNames)
{
    // Arrange
    const std::vector<std::pair<std::string, Op>> cases = {
        {"replenish_check", Op::ReplenishCheck},
        {"tt_release", Op::TtRelease},
        {"tt_run_start", Op::TtRunStart},
        {"tt_sleep", Op::TtSleep}};

    for (const auto& item : cases) {
        // Act
        const ParseResult result = explain::parse_line("3 " + item.first);

        // Assert
        ASSERT_TRUE(result.ok) << item.first << ": " << result.error;
        EXPECT_EQ(result.line.input.op, item.second);
        EXPECT_EQ(explain::op_name(item.second), item.first);
    }
}

TEST(TtParseTest, ReplenishCheckIsASchedulerInputAndTtOpsAreNot)
{
    // Act / Assert
    EXPECT_TRUE(explain::is_scheduler_op(Op::ReplenishCheck));
    EXPECT_FALSE(explain::is_scheduler_op(Op::TtRelease));
    EXPECT_FALSE(explain::is_scheduler_op(Op::TtRunStart));
    EXPECT_FALSE(explain::is_scheduler_op(Op::TtSleep));
    EXPECT_TRUE(explain::is_tt_op(Op::TtRelease));
    EXPECT_TRUE(explain::is_tt_op(Op::TtRunStart));
    EXPECT_TRUE(explain::is_tt_op(Op::TtSleep));
    EXPECT_FALSE(explain::is_tt_op(Op::ReplenishCheck));
}

// ------------------------------------------------ design term, slice cap

TEST(TtBlockingTest, BlockingIsWholePeriodsOfWcetPlusThePartialSlot)
{
    // Arrange: (P, W, L, B_tt(L))
    struct Case {
        __u32 period_us;
        __u32 wcet_us;
        __u64 window_us;
        __u64 expected_us;
    };
    const std::vector<Case> cases = {
        {10000, 2000, 5000, 2000},  {10000, 2000, 15000, 4000},
        {10000, 2000, 25000, 6000}, {10000, 4000, 6000, 4000},
        {10000, 2000, 1000, 1000},  {10000, 2000, 10000, 2000},
        {1, 1, 4294967295ULL, 4294967295ULL}};

    for (const Case& c : cases) {
        TtContract tt = brake_tt();
        tt.period_us = c.period_us;
        tt.wcet_us = c.wcet_us;
        tt.deadline_us = c.period_us;

        // Act
        const __u64 blocking = explain::tt_blocking_us(tt, c.window_us);

        // Assert
        EXPECT_EQ(blocking, c.expected_us) << "L=" << c.window_us;
    }
}

TEST(TtSliceTest, UntilNextTtIsUnsetWithoutTtLineAndAtLeastOne)
{
    // Arrange
    const explain::TtState none = explain::initial_tt(std::nullopt,
                                                      std::nullopt);
    const explain::TtState tt = explain::initial_tt(brake_tt(), 10000);

    // Act / Assert
    EXPECT_FALSE(explain::us_until_next_tt(none, 0).has_value());
    EXPECT_EQ(explain::us_until_next_tt(tt, 9000), 1000u);
    EXPECT_EQ(explain::us_until_next_tt(tt, 10000), 1u);
    EXPECT_EQ(explain::us_until_next_tt(tt, 10001), 1u);
    EXPECT_EQ(explain::us_until_next_tt(tt, 0), 10000u);
}

// -------------------------------------------------------- TT inputs

TEST(TtInputTest, ReleasePublishesTheDeadlineAndMakesTtActive)
{
    // Act
    const Step step = apply_all_tt({in(0, Op::TtRelease)});

    // Assert
    EXPECT_EQ(step.rule, "TT_release");
    EXPECT_TRUE(explain::is_tt_active(step.state.tt));
    EXPECT_EQ(step.state.tt.place, TtPlace::Released);
    EXPECT_EQ(step.state.tt.next_release_us, 10000u);
    EXPECT_EQ(step.tt_abs_deadline_us, 5000u);
    EXPECT_FALSE(step.tt_late_us.has_value());
    EXPECT_FALSE(step.tt_dmiss_count.has_value());
    EXPECT_FALSE(step.slice_us.has_value());
}

TEST(TtInputTest, RunStartKeepsTheDeadlineOfItsRelease)
{
    // Act
    const Step step = apply_all_tt({in(0, Op::TtRelease), in(300, Op::TtRunStart)});

    // Assert
    EXPECT_EQ(step.rule, "TT_run");
    EXPECT_TRUE(explain::is_tt_active(step.state.tt));
    EXPECT_EQ(step.state.tt.place, TtPlace::Running);
    EXPECT_EQ(step.tt_abs_deadline_us, 5000u);
    EXPECT_FALSE(step.tt_dmiss_count.has_value());
}

TEST(TtInputTest, SleepInsideTheSlotEndsTtActiveWithCountZeroAndNoFlag)
{
    // Act
    const Step step = apply_all_tt(tt_run(0, 1500));

    // Assert
    EXPECT_EQ(step.rule, "TT_sleep");
    EXPECT_FALSE(explain::is_tt_active(step.state.tt));
    EXPECT_EQ(step.state.tt.place, TtPlace::Asleep);
    EXPECT_EQ(step.tt_abs_deadline_us, 5000u);
    EXPECT_EQ(step.tt_dmiss_count, 0u);
    EXPECT_FALSE(step.tt_late_us.has_value());
    EXPECT_FALSE(step.flags.is_bpf_tt_dmiss);
    EXPECT_FALSE(step.flags.is_node_tt_dmiss_reported);
    EXPECT_FALSE(step.flags.is_tt_slot_overrun);
}

TEST(TtInputTest, SleepExactlyAtTheDeadlineIsNoMiss)
{
    // Act
    const Step step = apply_all_tt(tt_run(0, 5000));

    // Assert
    EXPECT_FALSE(step.flags.is_bpf_tt_dmiss);
    EXPECT_EQ(step.tt_dmiss_count, 0u);
    EXPECT_FALSE(step.tt_late_us.has_value());
}

TEST(TtInputTest, SleepOneMicrosecondAfterTheDeadlineIsAMissWithLateness)
{
    // Act
    const Step step = apply_all_tt(tt_run(0, 5001));

    // Assert
    EXPECT_TRUE(step.flags.is_bpf_tt_dmiss);
    EXPECT_EQ(step.tt_late_us, 1u);
    EXPECT_EQ(step.tt_dmiss_count, 1u);
}

TEST(TtInputTest, DeadlineCountsFromTheReleaseNotFromTheRunStart)
{
    // Act: the run starts 3000 us after the release and lasts 2001 us
    const Step step = apply_all_tt({in(0, Op::TtRelease),
                                    in(3000, Op::TtRunStart),
                                    in(5001, Op::TtSleep)});

    // Assert
    EXPECT_TRUE(step.flags.is_bpf_tt_dmiss);
    EXPECT_EQ(step.tt_late_us, 1u);
}

TEST(TtInputTest, SlotOverrunIsStrictlyAfterReleasePlusWcet)
{
    // Act
    const Step at_end = apply_all_tt(tt_run(0, 2000));
    const Step after_end = apply_all_tt(tt_run(0, 2001));

    // Assert
    EXPECT_FALSE(at_end.flags.is_tt_slot_overrun);
    EXPECT_TRUE(after_end.flags.is_tt_slot_overrun);
    EXPECT_FALSE(after_end.flags.is_bpf_tt_dmiss);
}

TEST(TtReportTest, NoLimitConfiguredMeansMissesAreCountedAndNeverReported)
{
    // Act
    const std::vector<Step> sleeps = tt_sleeps({6000, 6000, 6000}, 0);

    // Assert
    for (std::size_t k = 0; k < sleeps.size(); ++k) {
        EXPECT_EQ(sleeps[k].tt_dmiss_count, k + 1);
        EXPECT_FALSE(sleeps[k].flags.is_node_tt_dmiss_reported) << k;
    }
}

TEST(TtReportTest, ReportIsSentOnceWhenTheCountExceedsTheLimit)
{
    // Act: max_dmiss 1; misses 1, 2, 3, with an on-time run between
    const std::vector<Step> sleeps = tt_sleeps({6000, 1000, 6000, 6000}, 1);

    // Assert
    EXPECT_EQ(sleeps[0].tt_dmiss_count, 1u);
    EXPECT_FALSE(sleeps[0].flags.is_node_tt_dmiss_reported);
    EXPECT_EQ(sleeps[1].tt_dmiss_count, 1u);
    EXPECT_FALSE(sleeps[1].flags.is_bpf_tt_dmiss);
    EXPECT_EQ(sleeps[2].tt_dmiss_count, 2u);
    EXPECT_TRUE(sleeps[2].flags.is_node_tt_dmiss_reported);
    EXPECT_EQ(sleeps[3].tt_dmiss_count, 3u);
    EXPECT_TRUE(sleeps[3].flags.is_bpf_tt_dmiss);
    EXPECT_FALSE(sleeps[3].flags.is_node_tt_dmiss_reported);
}

TEST(TtInputTest, TtInputsChangeNoSchedulerStateAndNoJob)
{
    // Arrange: Job 1 woken at 0 and enqueued, TT released at 0
    const std::vector<Input> before = {in(0, Op::Post), in(0, Op::Activate),
                                       in(0, Op::Enqueue)};
    const Step base = apply_all_tt(before);

    for (const std::vector<Input>& tt : {std::vector<Input>{in(0, Op::TtRelease)},
                                         tt_run(0, 1000)}) {
        // Act
        const Step step = apply_all_tt(joined(before, tt));

        // Assert
        EXPECT_EQ(step.state.sched.cbs.remaining_us,
                  base.state.sched.cbs.remaining_us);
        EXPECT_EQ(step.state.sched.cbs.replenish_at_ns,
                  base.state.sched.cbs.replenish_at_ns);
        EXPECT_EQ(step.state.sched.cbs.throttled, base.state.sched.cbs.throttled);
        EXPECT_EQ(step.state.sched.meta.job_flags,
                  base.state.sched.meta.job_flags);
        EXPECT_EQ(step.state.sched.meta.run_seq, base.state.sched.meta.run_seq);
        EXPECT_EQ(step.state.sched.place, base.state.sched.place);
        EXPECT_EQ(step.state.jobs.queue, base.state.jobs.queue);
    }
}

// --------------------------------------------- TT input preconditions

TEST(TtPreconditionTest, TtOpsWithoutTtLineAreScenarioErrors)
{
    // Arrange
    const std::vector<std::pair<Op, std::string>> cases = {
        {Op::TtRelease, "tt_release needs a tt line"},
        {Op::TtRunStart, "tt_run_start needs a tt line"},
        {Op::TtSleep, "tt_sleep needs a tt line"}};

    for (const auto& item : cases) {
        // Act
        const ApplyResult result =
            explain_test::apply_after({}, in(0, item.first));

        // Assert
        EXPECT_EQ(result.status, ApplyStatus::ScenarioError);
        EXPECT_EQ(result.error, item.second);
    }
}

TEST(TtPreconditionTest, ReleaseAwayFromTheNextTableReleaseIsError)
{
    // Act
    const ApplyResult early = apply_after_tt({}, in(5, Op::TtRelease), 10);
    const ApplyResult late = apply_after_tt(tt_run(0, 100),
                                            in(10001, Op::TtRelease));

    // Assert
    EXPECT_EQ(early.status, ApplyStatus::ScenarioError);
    EXPECT_EQ(early.error,
              "tt_release at 5: the next release of the table is at 10");
    EXPECT_EQ(late.error, "tt_release at 10001: the next release of the "
                          "table is at 10000");
}

TEST(TtPreconditionTest, InputAfterAMissingReleaseIsError)
{
    // Act
    const ApplyResult result =
        apply_after_tt(tt_run(0, 100), in(10001, Op::Post));

    // Assert
    EXPECT_EQ(result.status, ApplyStatus::ScenarioError);
    EXPECT_EQ(result.error, "tt_release at 10000 is missing: the Timer "
                            "Master releases the TT task every period_us");
}

TEST(TtPreconditionTest, InputAtTheReleaseTimeBeforeTheReleaseIsApplied)
{
    // Act
    const ApplyResult result =
        apply_after_tt(tt_run(0, 100), in(10000, Op::Post));

    // Assert
    EXPECT_EQ(result.status, ApplyStatus::Ok) << result.error;
    EXPECT_FALSE(explain::is_tt_active(result.step.state.tt));
}

TEST(TtPreconditionTest, ReleaseBeforeTheTtTaskSleptIsError)
{
    // Act
    const ApplyResult result = apply_after_tt(
        {in(0, Op::TtRelease), in(0, Op::TtRunStart)},
        in(10000, Op::TtRelease));

    // Assert
    EXPECT_EQ(result.status, ApplyStatus::ScenarioError);
    EXPECT_EQ(result.error,
              "tt_release while the TT task has not slept (tt_sleep): a TT "
              "run into its next release is not modelled");
}

TEST(TtPreconditionTest, RunStartNeedsAReleasedTtTaskThatIsNotRunning)
{
    // Arrange
    const std::string message = "tt_run_start needs a released TT task that "
                                "is not running (tt_release first)";

    // Act
    const ApplyResult before = apply_after_tt({}, in(0, Op::TtRunStart), 10);
    const ApplyResult twice = apply_after_tt(
        {in(0, Op::TtRelease), in(0, Op::TtRunStart)}, in(1, Op::TtRunStart));

    // Assert
    EXPECT_EQ(before.error, message);
    EXPECT_EQ(twice.error, message);
}

TEST(TtPreconditionTest, SleepNeedsARunningTtTask)
{
    // Act
    const ApplyResult result =
        apply_after_tt({in(0, Op::TtRelease)}, in(10, Op::TtSleep));

    // Assert
    EXPECT_EQ(result.error,
              "tt_sleep needs a running TT task (tt_run_start first)");
}

TEST(TtPreconditionTest, TtRunStartWhileTheCbsTaskRunsIsError)
{
    // Arrange: the CBS task runs from 0, the TT task is released at 1000
    const std::vector<Input> prefix = {
        in(0, Op::Post), in(0, Op::Activate), in(0, Op::Enqueue),
        in(0, Op::RunStart), in(1000, Op::TtRelease)};

    // Act
    const ApplyResult result =
        apply_after_tt(prefix, in(1000, Op::TtRunStart), 1000);

    // Assert
    EXPECT_EQ(result.error, "tt_run_start while the CBS task is running: the "
                            "TT enqueue preempts it (run_end first)");
}

TEST(TtPreconditionTest, TtRunStartBeforeThePreemptedTaskIsEnqueuedIsError)
{
    // Arrange
    const std::vector<Input> prefix = {
        in(0, Op::Post), in(0, Op::Activate), in(0, Op::Enqueue),
        in(0, Op::RunStart), in(1000, Op::TtRelease), in(1000, Op::RunEnd)};

    // Act
    const ApplyResult result =
        apply_after_tt(prefix, in(1000, Op::TtRunStart), 1000);

    // Assert
    EXPECT_EQ(result.error,
              "tt_run_start before the preempted CBS task is enqueued: the "
              "kernel calls enqueue for it before the TT task runs (enqueue "
              "first)");
}

TEST(TtInputTest, ApplyLeavesTheInputStateUnchanged)
{
    // Arrange
    const explain::ModelState state = explain::initial_state(
        explain_test::demo_contract(), brake_tt(), 0);

    // Act
    const ApplyResult result = explain::apply_input(
        state, explain_test::demo_contract(), in(0, Op::TtRelease));

    // Assert
    ASSERT_EQ(result.status, ApplyStatus::Ok) << result.error;
    EXPECT_FALSE(explain::is_tt_active(state.tt));
    EXPECT_EQ(state.tt.place, TtPlace::Asleep);
    EXPECT_TRUE(explain::is_tt_active(result.step.state.tt));
}

}  // namespace
