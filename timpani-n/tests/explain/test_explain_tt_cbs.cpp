// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Host tests of the explain mode, part 7: what a TT task does to the CBS
// task on the same CPU (README.md, "Preconditions", "TT layer", "Rules"):
// the preemption rule, the preempted place, bpf_tt_preempt,
// bpf_tt_holds_dispatch, the slice cap, the throttle after a preemption,
// the CBS preconditions while TT is active, and replenish_check through
// cbs_replenish_kick with tt_active. Times are model us.

#include <string>
#include <vector>

#include <gtest/gtest.h>

#include "explain_test_util.h"

namespace
{

using explain::ApplyResult;
using explain::ApplyStatus;
using explain::Input;
using explain::Op;
using explain::Place;
using explain::Step;
using explain_test::apply_after_tt;
using explain_test::apply_all_tt;
using explain_test::in;
using explain_test::joined;
using explain_test::with;

constexpr __u64 RELEASE_US = 1000; /* first TT release of these tests */

// Job 1 posted and running from 0; the TT task is first released at
// RELEASE_US.
std::vector<Input> cbs_running()
{
    return {in(0, Op::Post), in(0, Op::Activate), in(0, Op::Enqueue),
            in(0, Op::RunStart)};
}

// cbs_running() and the release that preempts it.
std::vector<Input> released_over_cbs()
{
    return with(cbs_running(), in(RELEASE_US, Op::TtRelease));
}

// released_over_cbs() and the preempted run's end.
std::vector<Input> preempted_cbs()
{
    return with(released_over_cbs(), in(RELEASE_US, Op::RunEnd));
}

// preempted_cbs(), the enqueue of the still runnable task and the TT run.
std::vector<Input> cbs_waiting_for_tt()
{
    return joined(preempted_cbs(), {in(RELEASE_US, Op::Enqueue),
                                    in(RELEASE_US, Op::TtRunStart)});
}

Step tt_step(const std::vector<Input>& inputs)
{
    return apply_all_tt(inputs, RELEASE_US);
}

ApplyResult tt_after(const std::vector<Input>& prefix, const Input& input)
{
    return apply_after_tt(prefix, input, RELEASE_US);
}

// ---------------------------------------------------------- preemption

TEST(TtPreemptTest, RunEndWhileTtIsActiveIsAPreemptionChargedAsAnyStop)
{
    // Act
    const Step step = tt_step(preempted_cbs());

    // Assert
    EXPECT_EQ(step.rule, "R2_charge");
    EXPECT_EQ(step.charged_us, RELEASE_US);
    EXPECT_TRUE(step.flags.is_bpf_tt_preempt);
    EXPECT_EQ(step.state.sched.place, Place::Preempted);
    EXPECT_FALSE(step.flags.is_bpf_tt_holds_dispatch);
}

TEST(TtPreemptTest, RunEndBeforeTheReleaseIsAStopWithoutFlag)
{
    // Act: run_end at the release time, before the release in the file
    const Step step = tt_step(with(cbs_running(), in(RELEASE_US, Op::RunEnd)));

    // Assert
    EXPECT_FALSE(step.flags.is_bpf_tt_preempt);
    EXPECT_EQ(step.state.sched.place, Place::Stopped);
}

TEST(TtPreemptTest, InputAfterTheReleaseWhileTheCbsTaskRunsIsError)
{
    // Arrange
    const std::vector<std::pair<Op, std::string>> cases = {
        {Op::Done, "done"}, {Op::RunEnd, "run_end"},
        {Op::TtRunStart, "tt_run_start"}, {Op::Post, "post"}};

    for (const auto& item : cases) {
        // Act
        const ApplyResult result =
            tt_after(released_over_cbs(), in(RELEASE_US + 1, item.first));

        // Assert
        EXPECT_EQ(result.status, ApplyStatus::ScenarioError);
        EXPECT_EQ(result.error,
                  item.second + " at 1001 while the CBS task still runs: the "
                                "TT enqueue at 1000 preempts it at once "
                                "(run_end at 1000 first)");
    }
}

TEST(TtPreemptTest, InputsAtTheReleaseTimeItselfPassThePreemptionRule)
{
    // Act
    const ApplyResult post = tt_after(released_over_cbs(),
                                      in(RELEASE_US, Op::Post));
    const ApplyResult run_end = tt_after(released_over_cbs(),
                                         in(RELEASE_US, Op::RunEnd));

    // Assert
    EXPECT_EQ(post.status, ApplyStatus::Ok) << post.error;
    EXPECT_EQ(run_end.status, ApplyStatus::Ok) << run_end.error;
}

TEST(TtPreemptTest, ReleaseRuleIsCheckedBeforeThePreemptionRule)
{
    // Act: the CBS task runs past the release time with no release
    const ApplyResult result = tt_after(cbs_running(),
                                        in(RELEASE_US + 1, Op::RunEnd));

    // Assert
    EXPECT_EQ(result.error, "tt_release at 1000 is missing: the Timer Master "
                            "releases the TT task every period_us");
}

// --------------------------------------------- enqueue after preemption

TEST(TtPreemptTest, EnqueueAfterPreemptionWithBudgetIsReadyAndHeld)
{
    // Act
    const Step step = tt_step(with(preempted_cbs(), in(RELEASE_US, Op::Enqueue)));

    // Assert
    EXPECT_EQ(step.rule, "R2_ready");
    EXPECT_EQ(step.state.sched.place, Place::Ready);
    EXPECT_TRUE(step.flags.is_bpf_tt_holds_dispatch);
    EXPECT_FALSE(step.flags.is_bpf_budget_exceed);
    EXPECT_FALSE(step.flags.is_bpf_needs_enq_last);
}

TEST(TtPreemptTest, ThrottleAfterPreemptionReportsBudgetExceedWithoutEnqLast)
{
    // Arrange: the release comes exactly when the budget (2000) is used up
    const std::vector<Input> inputs = joined(
        cbs_running(), {in(2000, Op::TtRelease), in(2000, Op::RunEnd),
                        in(2000, Op::Enqueue)});

    // Act
    const Step step = apply_all_tt(inputs, 2000);

    // Assert
    EXPECT_EQ(step.rule, "R2_throttle_enter");
    EXPECT_TRUE(step.flags.is_bpf_budget_exceed);
    EXPECT_FALSE(step.flags.is_bpf_needs_enq_last);
    EXPECT_TRUE(step.flags.is_bpf_tt_holds_dispatch);
}

TEST(TtPreemptTest, ThrottleAfterAStopWhileTtIsActiveNeedsNoEnqLast)
{
    // Arrange: stopped without budget at 2000, then the release at 2000,
    // then the enqueue: the TT task is on the CPU's local DSQ.
    const std::vector<Input> inputs = joined(
        cbs_running(), {in(2000, Op::RunEnd), in(2000, Op::TtRelease),
                        in(2000, Op::Enqueue)});

    // Act
    const Step step = apply_all_tt(inputs, 2000);

    // Assert
    EXPECT_EQ(step.rule, "R2_throttle_enter");
    EXPECT_TRUE(step.flags.is_bpf_budget_exceed);
    EXPECT_FALSE(step.flags.is_bpf_needs_enq_last);
}

// ------------------------------------ CBS preconditions while TT active

TEST(TtHoldTest, RunStartWhileTtIsActiveIsError)
{
    // Act
    const ApplyResult result =
        tt_after(with(cbs_waiting_for_tt(), in(1500, Op::TtSleep)),
                 in(1500, Op::RunStart));
    const ApplyResult held = tt_after(cbs_waiting_for_tt(),
                                      in(1200, Op::RunStart));

    // Assert
    EXPECT_EQ(result.status, ApplyStatus::Ok) << result.error;
    EXPECT_EQ(held.error, "run_start while a TT task is active: dispatch runs "
                          "no CBS task until the TT task sleeps (tt_sleep "
                          "first)");
}

TEST(TtHoldTest, RunStartPlaceCheckComesBeforeTheTtCheck)
{
    // Act: preempted, not enqueued yet
    const ApplyResult result = tt_after(preempted_cbs(),
                                        in(RELEASE_US, Op::RunStart));

    // Assert
    EXPECT_NE(result.error.find("run_start needs a queued task that may run"),
              std::string::npos)
        << result.error;
}

TEST(TtHoldTest, PromoteWhileTtIsActiveIsErrorAfterTheThrottleCheck)
{
    // Arrange: throttled by the enqueue after the preemption at 2000
    const std::vector<Input> throttled = joined(
        cbs_running(), {in(2000, Op::TtRelease), in(2000, Op::RunEnd),
                        in(2000, Op::Enqueue), in(2000, Op::TtRunStart)});

    // Act
    const ApplyResult held = apply_after_tt(throttled, in(3000, Op::Promote),
                                            2000);
    const ApplyResult not_throttled = tt_after(cbs_waiting_for_tt(),
                                               in(1200, Op::Promote));

    // Assert
    EXPECT_EQ(held.error, "promote while a TT task is active: dispatch skips "
                          "the promotion scan until the TT task sleeps "
                          "(tt_sleep first)");
    EXPECT_EQ(not_throttled.error,
              "promote needs a throttled task that is not running");
}

TEST(TtHoldTest, DoneWhileTtIsActiveIsError)
{
    // Act: the release at 1000 while Job 1 runs; done at 1000
    const ApplyResult result = tt_after(released_over_cbs(),
                                        in(RELEASE_US, Op::Done));

    // Assert
    EXPECT_EQ(result.error, "done while a TT task is active: the TT enqueue "
                            "preempts the worker (run_end first)");
}

TEST(TtHoldTest, SleepAfterAPreemptedRunIsErrorBeforeOtherChecks)
{
    // Act
    const ApplyResult result = tt_after(preempted_cbs(),
                                        in(RELEASE_US, Op::Sleep));

    // Assert
    EXPECT_EQ(result.error, "sleep after a run that a TT task preempted: the "
                            "worker is still runnable (enqueue it)");
}

TEST(TtHoldTest, HoldsDispatchOnEveryStepWhileTtIsActiveAndTaskWaits)
{
    // Act
    const Step run = tt_step(cbs_waiting_for_tt());
    const Step post = tt_step(with(cbs_waiting_for_tt(), in(1200, Op::Post)));
    const Step slept =
        tt_step(with(cbs_waiting_for_tt(), in(1500, Op::TtSleep)));
    const Step release = tt_step(released_over_cbs());

    // Assert
    EXPECT_TRUE(run.flags.is_bpf_tt_holds_dispatch);
    EXPECT_TRUE(post.flags.is_bpf_tt_holds_dispatch);
    EXPECT_FALSE(slept.flags.is_bpf_tt_holds_dispatch);
    EXPECT_FALSE(release.flags.is_bpf_tt_holds_dispatch); /* still running */
}

TEST(TtHoldTest, WokenOrAsleepTaskIsNotHeld)
{
    // Act: TT released at 0 (before), the worker is woken at 0
    const Step posted = apply_all_tt({in(0, Op::TtRelease), in(0, Op::Post)});
    const Step woken = apply_all_tt({in(0, Op::TtRelease), in(0, Op::Post),
                                     in(0, Op::Activate)});
    const Step queued = apply_all_tt({in(0, Op::TtRelease), in(0, Op::Post),
                                      in(0, Op::Activate), in(0, Op::Enqueue)});

    // Assert
    EXPECT_FALSE(posted.flags.is_bpf_tt_holds_dispatch);
    EXPECT_FALSE(woken.flags.is_bpf_tt_holds_dispatch);
    EXPECT_TRUE(queued.flags.is_bpf_tt_holds_dispatch);
}

// ------------------------------------------------------------- slice

TEST(TtSliceTest, RunStartSliceIsCappedAtTheNextRelease)
{
    // Act: first release at 1000, run from 0 with 2000 us budget
    const Step step = tt_step(cbs_running());

    // Assert
    EXPECT_EQ(step.slice_us, 1000u);
    EXPECT_EQ(step.state.sched.cbs.remaining_us, 2000u);
}

TEST(TtSliceTest, RunStartSliceIsTheRemainingBudgetWhenSmaller)
{
    // Act: first release at 5000
    const Step step = apply_all_tt(cbs_running(), 5000);

    // Assert
    EXPECT_EQ(step.slice_us, 2000u);
}

TEST(TtSliceTest, RunStartAtTheReleaseTimeBeforeTheReleaseGetsSliceOne)
{
    // Act: run_start at 1000 listed before the release at 1000
    const Step step = apply_all_tt(
        {in(1000, Op::Post), in(1000, Op::Activate), in(1000, Op::Enqueue),
         in(1000, Op::RunStart)},
        1000);

    // Assert
    EXPECT_EQ(step.slice_us, 1u);
}

TEST(TtSliceTest, WithoutTtLineSliceIsTheRemainingBudgetAndOnlyOnRunStart)
{
    // Act
    const Step run = explain_test::apply_all(explain_test::running_job());
    const Step ready = explain_test::apply_all(explain_test::ready_job());

    // Assert
    EXPECT_EQ(run.slice_us, 2000u);
    EXPECT_FALSE(ready.slice_us.has_value());
    EXPECT_FALSE(explain::is_tt_active(run.state.tt));
}

TEST(TtSliceTest, RestatedSliceIsAtLeastOne)
{
    // Act / Assert
    EXPECT_EQ(explain::restated_slice_us(0, std::nullopt), 1u);
    EXPECT_EQ(explain::restated_slice_us(0, 5u), 1u);
    EXPECT_EQ(explain::restated_slice_us(300, std::nullopt), 300u);
    EXPECT_EQ(explain::restated_slice_us(300, 200u), 200u);
}

// ----------------------------------------------------- replenish_check

// Job 1 throttled at 2000 (still runnable, alone): window end 20000.
std::vector<Input> throttled_alone()
{
    return explain_test::throttled_job();
}

TEST(ReplenishCheckTest, ThrottledServerWithEndedWindowAndNoTtIsKicked)
{
    // Act
    const Step step = explain_test::apply_all(
        with(throttled_alone(), in(20000, Op::ReplenishCheck)));

    // Assert
    EXPECT_EQ(step.rule, "kick");
    EXPECT_FALSE(step.flags.is_node_kick_held_back);
}

TEST(ReplenishCheckTest, ThrottledServerInsideItsWindowIsNotKicked)
{
    // Act
    const Step step = explain_test::apply_all(
        with(throttled_alone(), in(19999, Op::ReplenishCheck)));

    // Assert
    EXPECT_EQ(step.rule, "no_kick");
    EXPECT_FALSE(step.flags.is_node_kick_held_back);
}

TEST(ReplenishCheckTest, ServerThatIsNotThrottledIsNotKicked)
{
    // Act
    const Step none = explain_test::apply_all({in(0, Op::ReplenishCheck)});
    const Step running = explain_test::apply_all(
        with(explain_test::running_job(), in(30000, Op::ReplenishCheck)));

    // Assert
    EXPECT_EQ(none.rule, "no_kick");
    EXPECT_EQ(running.rule, "no_kick");
    EXPECT_FALSE(running.flags.is_node_kick_held_back);
}

TEST(ReplenishCheckTest, CheckAfterThePromotionFindsNothingToDo)
{
    // Arrange: throttled at 2000 by the preemption; window end 20000; the
    // TT task released at 20000 is active at the check.
    const std::vector<Input> inputs = joined(
        cbs_running(),
        {in(2000, Op::TtRelease), in(2000, Op::RunEnd), in(2000, Op::Enqueue),
         in(2000, Op::TtRunStart), in(3000, Op::TtSleep),
         in(12000, Op::TtRelease), in(12000, Op::TtRunStart),
         in(13000, Op::TtSleep), in(20000, Op::Promote),
         in(22000, Op::TtRelease), in(22000, Op::ReplenishCheck)});

    // Act
    const Step promoted = apply_all_tt(
        std::vector<Input>(inputs.begin(), inputs.begin() + 13), 2000);
    const Step check = apply_all_tt(inputs, 2000);

    // Assert: the promotion at 20000 refilled; not throttled at 22000
    EXPECT_EQ(promoted.rule, "R3_refill");
    EXPECT_EQ(check.rule, "no_kick");
    EXPECT_FALSE(check.flags.is_node_kick_held_back);
}

TEST(ReplenishCheckTest, HeldBackKickIsReportedWhenThrottledAndWindowEnded)
{
    // Arrange: throttled at 2000 by the preemption, window end 20000, the
    // release at 12000 is still active at the check at 20000.
    const std::vector<Input> inputs = joined(
        cbs_running(),
        {in(2000, Op::TtRelease), in(2000, Op::RunEnd), in(2000, Op::Enqueue),
         in(2000, Op::TtRunStart), in(3000, Op::TtSleep),
         in(12000, Op::TtRelease), in(12000, Op::TtRunStart),
         in(20000, Op::ReplenishCheck)});
    explain::TtContract tt = explain_test::brake_tt();
    tt.wcet_us = 9000;
    tt.deadline_us = 9000;

    // Act
    const Step step = apply_all_tt(inputs, 2000, tt);

    // Assert
    EXPECT_EQ(step.rule, "no_kick");
    EXPECT_TRUE(step.flags.is_node_kick_held_back);
    EXPECT_TRUE(step.flags.is_bpf_tt_holds_dispatch);
}

TEST(ReplenishCheckTest, RuleIsTheReturnValueOfCbsReplenishKick)
{
    // Arrange: a throttled server whose window has ended
    const Step throttled = explain_test::apply_all(throttled_alone());
    const __u64 now = explain::model_ns(20000);

    for (const int tt_active : {0, 1}) {
        ReplenishKickArgs out = {};
        const int expected =
            cbs_replenish_kick(&throttled.state.sched.cbs, now, tt_active, &out);

        // Act
        const explain::SchedOutcome outcome = explain::apply_sched(
            throttled.state.sched, Op::ReplenishCheck, 20000,
            explain::SchedContext{tt_active != 0, std::nullopt});

        // Assert
        EXPECT_EQ(outcome.rule, expected ? "kick" : "no_kick");
        EXPECT_EQ(outcome.is_node_kick_held_back, tt_active != 0);
    }
}

TEST(ReplenishCheckTest, ChecksChangeNoSchedulerState)
{
    // Arrange
    const Step before = explain_test::apply_all(throttled_alone());

    // Act
    const Step check = explain_test::apply_all(
        with(throttled_alone(), in(20000, Op::ReplenishCheck)));

    // Assert
    EXPECT_EQ(check.state.sched.cbs.throttled, before.state.sched.cbs.throttled);
    EXPECT_EQ(check.state.sched.cbs.remaining_us,
              before.state.sched.cbs.remaining_us);
    EXPECT_EQ(check.state.sched.cbs.replenish_at_ns,
              before.state.sched.cbs.replenish_at_ns);
    EXPECT_EQ(check.state.sched.place, before.state.sched.place);
    EXPECT_EQ(check.state.sched.meta.job_flags,
              before.state.sched.meta.job_flags);
    EXPECT_FALSE(check.charged_us.has_value());
    EXPECT_FALSE(check.late_us.has_value());
}

}  // namespace
