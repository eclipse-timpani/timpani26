// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Host tests of the explain mode, part 3: the Event/Job layer, restated
// from libtimpani_evt (post, done, the Job start rule, the Job
// preconditions of activate and sleep) and the bpf_* flags restated from
// timpani.bpf.c. The Event/Job layer calls nothing in job_fsm.h; these
// tests also check that it changes no scheduler state. Times are model
// microseconds.

#include <string>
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
using explain::Step;
using explain_test::apply_after;
using explain_test::apply_all;
using explain_test::BUDGET_US;
using explain_test::DEADLINE_US;
using explain_test::demo_contract;
using explain_test::in;
using explain_test::joined;
using explain_test::PERIOD_US;
using explain_test::ready_job;
using explain_test::running_job;
using explain_test::throttled_job;
using explain_test::with;
using explain_test::woken_job;

// Every TaskMeta and CbsState field job_fsm.h or the engine writes, and the
// place, are equal. (Not memcmp: TaskMeta has implicit padding.)
bool same_scheduler_state(const ModelState& a, const ModelState& b)
{
    const TaskMeta& m = a.sched.meta;
    const TaskMeta& n = b.sched.meta;
    const CbsState& c = a.sched.cbs;
    const CbsState& d = b.sched.cbs;
    const bool same_meta =
        m.job_state == n.job_state && m.activation_ns == n.activation_ns &&
        m.job_flags == n.job_flags && m.run_seq == n.run_seq &&
        m.t_start_ns == n.t_start_ns && m.queue_key_ns == n.queue_key_ns &&
        m.budget_used_us == n.budget_used_us;
    const bool same_cbs =
        c.remaining_us == d.remaining_us && c.exec_start_ns == d.exec_start_ns &&
        c.replenish_at_ns == d.replenish_at_ns &&
        c.exec_frac_ns == d.exec_frac_ns &&
        c.throttle_episodes == d.throttle_episodes &&
        c.throttled == d.throttled;
    return same_meta && same_cbs && a.sched.place == b.sched.place;
}

ModelState state_after(const std::vector<Input>& inputs)
{
    return apply_all(inputs).state;
}

// Job 1 runs and Event 2 arrives at 500 while Job 1 is in progress.
std::vector<Input> second_event_during_job()
{
    return with(running_job(), in(500, Op::Post));
}

// ------------------------------------------------------------------- post

TEST(PostTest, PostCreatesQueuedJobWithArrivalAndAbsoluteDeadline)
{
    // Act
    const Step step = apply_all({in(700, Op::Post)});

    // Assert
    EXPECT_EQ(step.rule, "E_post");
    EXPECT_EQ(step.step_job, 1u);
    EXPECT_EQ(step.abs_deadline_us, 700u + DEADLINE_US);
    EXPECT_EQ(explain::queued_count(step.state.jobs), 1u);
    EXPECT_FALSE(step.state.jobs.in_progress.has_value());
    EXPECT_EQ(step.state.jobs.jobs.at(0).t_arr, 700u);
}

TEST(PostTest, PostNumbersJobsInPostOrder)
{
    // Act
    const Step step = apply_all({in(0, Op::Post), in(10, Op::Post)});

    // Assert
    EXPECT_EQ(step.step_job, 2u);
    EXPECT_EQ(explain::queued_count(step.state.jobs), 2u);
    EXPECT_EQ(step.state.jobs.queue, (std::vector<explain::JobNo>{1, 2}));
}

TEST(PostTest, PostChangesNoSchedulerState)
{
    // Arrange
    const ModelState before = state_after(running_job());

    // Act
    const Step step = apply_all(second_event_during_job());

    // Assert
    EXPECT_TRUE(same_scheduler_state(before, step.state));
}

TEST(PostTest, EventDuringJobStaysQueuedBehindIt)
{
    // Act
    const Step step = apply_all(second_event_during_job());

    // Assert
    EXPECT_EQ(step.state.jobs.in_progress, 1u);
    EXPECT_EQ(explain::queued_count(step.state.jobs), 1u);
    EXPECT_EQ(step.step_job, 2u);
}

TEST(PostTest, PostWhileWorkerIsOnCpuWithoutJobStartsItAtOnce)
{
    // Arrange: Job 1 done, the worker still on the CPU (DDR-008 D-04 P-a)
    const std::vector<Input> inputs =
        joined(running_job(), {in(1000, Op::Done), in(1000, Op::Post)});

    // Act
    const Step step = apply_all(inputs);

    // Assert
    EXPECT_EQ(step.rule, "E_post");
    EXPECT_EQ(step.state.jobs.in_progress, 2u);
    EXPECT_EQ(explain::queued_count(step.state.jobs), 0u);
    EXPECT_EQ(step.step_job, 2u);
    EXPECT_EQ(step.state.sched.meta.run_seq, 1u);
}

TEST(PostTest, PostWhileWorkerIsPreemptedWithoutJobKeepsItQueued)
{
    // Arrange: Job 1 done, the worker stopped before sleep
    const std::vector<Input> inputs = joined(
        running_job(),
        {in(1000, Op::Done), in(1000, Op::RunEnd), in(1100, Op::Post)});

    // Act
    const Step step = apply_all(inputs);

    // Assert
    EXPECT_FALSE(step.state.jobs.in_progress.has_value());
    EXPECT_EQ(explain::queued_count(step.state.jobs), 1u);
}

TEST(PostTest, RunStartAfterSuchPostStartsTheQueuedJob)
{
    // Arrange: start rule case 4
    const std::vector<Input> inputs = joined(
        running_job(), {in(1000, Op::Done), in(1000, Op::RunEnd),
                        in(1100, Op::Post), in(1100, Op::Enqueue),
                        in(1200, Op::RunStart)});

    // Act
    const Step step = apply_all(inputs);

    // Assert
    EXPECT_EQ(step.rule, "resume_run");
    EXPECT_EQ(step.state.jobs.in_progress, 2u);
    EXPECT_EQ(step.step_job, 2u);
    EXPECT_EQ(step.abs_deadline_us, 1100u + DEADLINE_US);
}

// --------------------------------------------------------------- run_start

TEST(StartRuleTest, FirstRunAfterActivationStartsTheOldestQueuedJob)
{
    // Arrange: two Events wait before the first run
    const std::vector<Input> inputs = joined(
        woken_job(), {in(10, Op::Post), in(20, Op::Enqueue),
                      in(30, Op::RunStart)});

    // Act
    const Step step = apply_all(inputs);

    // Assert
    EXPECT_EQ(step.rule, "first_run");
    EXPECT_EQ(step.state.jobs.in_progress, 1u);
    EXPECT_EQ(explain::queued_count(step.state.jobs), 1u);
    EXPECT_EQ(step.step_job, 1u);
    EXPECT_EQ(step.abs_deadline_us, DEADLINE_US);
}

TEST(StartRuleTest, ResumeOfJobInProgressStartsNoJob)
{
    // Arrange
    const std::vector<Input> inputs =
        joined(second_event_during_job(),
               {in(600, Op::RunEnd), in(600, Op::Enqueue),
                in(700, Op::RunStart)});

    // Act
    const Step step = apply_all(inputs);

    // Assert
    EXPECT_EQ(step.state.jobs.in_progress, 1u);
    EXPECT_FALSE(step.step_job.has_value());
    EXPECT_FALSE(step.abs_deadline_us.has_value());
}

// ------------------------------------------------------------------- done

TEST(DoneTest, DoneWithNothingQueuedEndsTheJob)
{
    // Act
    const Step step = apply_all(with(running_job(), in(1000, Op::Done)));

    // Assert
    EXPECT_EQ(step.rule, "E_done_last");
    EXPECT_FALSE(step.state.jobs.in_progress.has_value());
    EXPECT_EQ(step.step_job, 1u);
    EXPECT_EQ(step.abs_deadline_us, DEADLINE_US);
    EXPECT_FALSE(step.job_late_us.has_value());
    EXPECT_FALSE(step.flags.is_done_late);
    EXPECT_EQ(step.state.jobs.jobs.at(0).t_done, 1000u);
}

TEST(DoneTest, DoneHandsOverToQueuedJobWithoutActivation)
{
    // Act
    const Step step =
        apply_all(with(second_event_during_job(), in(1000, Op::Done)));

    // Assert
    EXPECT_EQ(step.rule, "E_done_next");
    EXPECT_EQ(step.state.jobs.in_progress, 2u);
    EXPECT_EQ(explain::queued_count(step.state.jobs), 0u);
    EXPECT_EQ(step.step_job, 1u);
    EXPECT_EQ(step.state.sched.meta.run_seq, 1u);
    EXPECT_EQ(step.state.sched.meta.job_state, JOB_ACTIVE);
}

TEST(DoneTest, DoneExactlyAtDeadlineIsOnTime)
{
    // Act
    const Step step = apply_all(with(running_job(), in(DEADLINE_US, Op::Done)));

    // Assert
    EXPECT_FALSE(step.flags.is_done_late);
    EXPECT_FALSE(step.job_late_us.has_value());
}

TEST(DoneTest, DoneAfterDeadlineIsLateCompletionWithItsLateness)
{
    // Act
    const Step step =
        apply_all(with(running_job(), in(DEADLINE_US + 1, Op::Done)));

    // Assert
    EXPECT_TRUE(step.flags.is_done_late);
    EXPECT_EQ(step.job_late_us, 1u);
    EXPECT_EQ(step.abs_deadline_us, DEADLINE_US);
}

TEST(DoneTest, DoneChangesNoSchedulerState)
{
    // Arrange
    const ModelState before = state_after(second_event_during_job());

    // Act
    const Step step =
        apply_all(with(second_event_during_job(), in(1000, Op::Done)));

    // Assert
    EXPECT_TRUE(same_scheduler_state(before, step.state));
}

TEST(DoneTest, DoneWithoutJobInProgressIsScenarioError)
{
    // Act: checked before running, so a stopped worker gets this message
    const ApplyResult result = apply_after(ready_job(), in(10, Op::Done));

    // Assert
    EXPECT_EQ(result.status, ApplyStatus::ScenarioError);
    EXPECT_EQ(result.error, "done needs a Job in progress");
}

TEST(DoneTest, DoneOfPreemptedWorkerIsScenarioError)
{
    // Act
    const ApplyResult result =
        apply_after(with(running_job(), in(500, Op::RunEnd)), in(600, Op::Done));

    // Assert
    EXPECT_EQ(result.status, ApplyStatus::ScenarioError);
    EXPECT_EQ(result.error, "done needs the worker on the CPU (run_start "
                            "first)");
}

// ------------------------------------------------------------------ sleep

TEST(SleepJobTest, SleepWithJobInProgressNamesTheJob)
{
    // Act
    const ApplyResult result = apply_after(
        with(running_job(), in(1000, Op::RunEnd)), in(1000, Op::Sleep));

    // Assert
    EXPECT_EQ(result.status, ApplyStatus::ScenarioError);
    EXPECT_EQ(result.error, "sleep with Job 1 in progress: the worker sleeps "
                            "only in its wait call, after done (blocking "
                            "inside a Job is not modelled)");
}

TEST(SleepJobTest, SleepWithQueuedJobNamesTheCount)
{
    // Arrange
    const std::vector<Input> prefix = joined(
        running_job(),
        {in(1000, Op::Done), in(1000, Op::RunEnd), in(1000, Op::Post)});

    // Act
    const ApplyResult result = apply_after(prefix, in(1000, Op::Sleep));

    // Assert
    EXPECT_EQ(result.status, ApplyStatus::ScenarioError);
    EXPECT_EQ(result.error, "sleep with 1 Job(s) queued: the wait call returns "
                            "at once (run_start to let the worker pick it up)");
}

TEST(SleepJobTest, SchedulerConditionIsCheckedBeforeTheJobs)
{
    // Act: throttled with Job 1 in progress
    const ApplyResult result = apply_after(throttled_job(), in(3000, Op::Sleep));

    // Assert
    EXPECT_EQ(result.error, "sleep needs a task that has just stopped running "
                            "(run_end)");
}

// -------------------------------------------------------------- bpf flags

TEST(BpfFlagTest, ThrottleAfterStopMarksBudgetExceedAndEnqLast)
{
    // Act
    const Step step = apply_all(throttled_job());

    // Assert
    EXPECT_TRUE(step.flags.is_bpf_budget_exceed);
    EXPECT_TRUE(step.flags.is_bpf_needs_enq_last);
}

TEST(BpfFlagTest, ThrottleAtWakeUpMarksBudgetExceedOnly)
{
    // Arrange: Job 1 uses the whole budget; Event 2 wakes the worker inside
    // the window with nothing left.
    const std::vector<Input> inputs = joined(
        running_job(),
        {in(BUDGET_US, Op::Done), in(BUDGET_US, Op::RunEnd),
         in(BUDGET_US, Op::Sleep), in(8000, Op::Post), in(8000, Op::Activate),
         in(8000, Op::Enqueue)});

    // Act
    const Step step = apply_all(inputs);

    // Assert
    EXPECT_EQ(step.rule, "R2_throttle_enter");
    EXPECT_TRUE(step.flags.is_bpf_budget_exceed);
    EXPECT_FALSE(step.flags.is_bpf_needs_enq_last);
}

TEST(BpfFlagTest, ThrottleStayAndReadyEnqueueMarkNothing)
{
    // Act
    const Step stay = apply_all(with(throttled_job(), in(5000, Op::Enqueue)));
    const Step ready = apply_all(ready_job());

    // Assert
    EXPECT_FALSE(stay.flags.is_bpf_budget_exceed);
    EXPECT_FALSE(stay.flags.is_bpf_needs_enq_last);
    EXPECT_FALSE(ready.flags.is_bpf_budget_exceed);
    EXPECT_FALSE(ready.flags.is_bpf_needs_enq_last);
}

TEST(BpfFlagTest, PromotionAfterThrottleCarriesNoBpfFlag)
{
    // Act
    const Step step =
        apply_all(with(throttled_job(), in(PERIOD_US, Op::Promote)));

    // Assert
    EXPECT_FALSE(step.flags.is_bpf_budget_exceed);
    EXPECT_FALSE(step.flags.is_bpf_needs_enq_last);
}

TEST(BpfFlagTest, EveryInputOtherThanThrottleEnterHasNoBudgetExceed)
{
    // Arrange: every prefix of a throttle story, except the throttle itself
    const std::vector<Input> story = joined(
        throttled_job(), {in(5000, Op::Enqueue), in(PERIOD_US, Op::Promote),
                          in(PERIOD_US, Op::RunStart),
                          in(PERIOD_US + 100, Op::Done),
                          in(PERIOD_US + 100, Op::RunEnd),
                          in(PERIOD_US + 100, Op::Sleep)});
    const std::size_t throttle_index = throttled_job().size() - 1;

    for (std::size_t i = 0; i < story.size(); ++i) {
        // Act
        const Step step = apply_all(
            std::vector<Input>(story.begin(), story.begin() + i + 1));

        // Assert
        EXPECT_EQ(step.flags.is_bpf_budget_exceed, i == throttle_index)
            << "input " << i;
    }
}

}  // namespace
