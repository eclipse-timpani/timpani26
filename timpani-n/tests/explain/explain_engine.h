// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

/* Explain mode engine: MODEL, NOT A MEASUREMENT.
 *
 * Applies one scenario input to the model: a scheduler input goes to
 * explain_sched.h (the only code that calls job_fsm.h), a post or done goes
 * to the Job table of explain_jobs.h (the Event/Job layer, restated from
 * libtimpani_evt and TIMPANI-N; no job_fsm.h call), a TT input goes to
 * explain_tt.h (no job_fsm.h call).
 * After every input the Job start rule runs; it reads the scheduler state
 * and writes only the Job table. The only TT value a job_fsm.h call sees is
 * tt_active, passed to cbs_replenish_kick by replenish_check; the other TT
 * reads only gate preconditions or set lower-case flags. The engine also
 * builds the deadline steps the tool generates. Lower-case flags are
 * computed here and decide no rule. The format and the model limits are
 * specified in README.md next to this file. Functions take their inputs by
 * const reference and return new values; no input is changed.
 */

#pragma once

#include <optional>
#include <string>

#include "explain_jobs.h"
#include "explain_sched.h"
#include "explain_tt.h"

namespace explain
{

struct ModelState {
    SchedState sched;
    JobTable jobs;
    TtState tt;
};

/* Lower-case flags of one step, in the README flag order; the upper-case
 * flags are read from TaskMeta.job_flags. */
struct StepFlags {
    bool is_bpf_budget_exceed = false;
    bool is_bpf_needs_enq_last = false;
    bool is_bpf_tt_preempt = false;
    bool is_bpf_tt_holds_dispatch = false;
    bool is_bpf_tt_dmiss = false;
    bool is_node_kick_held_back = false;
    bool is_node_tt_dmiss_reported = false;
    bool is_mit_violation = false;
    bool is_deadline_miss = false;
    bool is_miss_throttled = false;
    bool is_miss_not_started = false;
    bool is_done_late = false;
    bool is_tt_slot_overrun = false;
};

/* One applied input or generated deadline step and the state afterwards. */
struct Step {
    Input input;
    bool is_generated = false; /* origin "tool" */
    std::string rule;
    ModelState state;
    std::optional<__u32> charged_us;
    std::optional<__u64> late_us;
    std::optional<__u32> slice_us;
    std::optional<JobNo> step_job;
    std::optional<__u64> abs_deadline_us;
    std::optional<__u64> job_late_us;
    std::optional<__u64> tt_abs_deadline_us;
    std::optional<__u64> tt_late_us;
    std::optional<__u32> tt_dmiss_count;
    StepFlags flags;
};

struct ApplyResult {
    ApplyStatus status = ApplyStatus::InternalError;
    Step step;
    std::string error;
};

inline ModelState initial_state(const Contract& contract)
{
    ModelState state;
    state.sched = initial_sched(contract);
    return state;
}

/* With the TT task `tt`, first released at `first_release_us`. */
inline ModelState initial_state(const Contract& contract,
                                const TtContract& tt, __u64 first_release_us)
{
    ModelState state = initial_state(contract);
    state.tt = initial_tt(tt, first_release_us);
    return state;
}

/* bpf_tt_holds_dispatch: a TT task is active and the CBS task waits in
 * the ready queue dsq_cbs(cpu) or the throttled queue dsq_throttled(cpu) of
 * its CPU (l2_queue.h); dispatch of this CPU returns before the promotion
 * scan and before it consumes dsq_cbs(cpu) (timpani.bpf.c lines 945-953). */
inline bool is_tt_holding_dispatch(const ModelState& s)
{
    return is_tt_active(s.tt) && is_waiting_in_dsq(s.sched);
}

namespace detail
{

constexpr const char* RULE_POST = "E_post";
constexpr const char* RULE_DONE_NEXT = "E_done_next";
constexpr const char* RULE_DONE_LAST = "E_done_last";
constexpr const char* RULE_DEADLINE_MISS = "E_deadline_miss";

inline ApplyResult apply_error(ApplyStatus status, const std::string& message)
{
    ApplyResult result;
    result.status = status;
    result.error = message;
    return result;
}

/* Preemption rule (README "Preconditions"): a TT enqueue preempts a
 * running CBS task at once (SCX_ENQ_PREEMPT, SCX_KICK_PREEMPT,
 * timpani.bpf.c lines 912-916), so after the release time it cannot still
 * run. Empty when it holds. */
inline std::string preemption_error(const ModelState& s, const Input& input)
{
    if (!is_tt_active(s.tt) || !is_running(s.sched) || !s.tt.t_rel ||
        input.t_us <= *s.tt.t_rel)
        return "";
    const std::string t_rel = std::to_string(*s.tt.t_rel);
    return op_name(input.op) + " at " + std::to_string(input.t_us) +
           " while the CBS task still runs: the TT enqueue at " + t_rel +
           " preempts it at once (run_end at " + t_rel + " first)";
}

/* The two TT checks every scenario input passes first, in this order: the
 * release time rule, then the preemption rule. Consistency only. */
inline std::string tt_rule_error(const ModelState& s, const Input& input)
{
    const std::string release_error =
        release_time_error(s.tt, input.op == Op::TtRelease, input.t_us);
    return release_error.empty() ? preemption_error(s, input) : release_error;
}

inline std::string sleep_job_error(const JobTable& jobs)
{
    if (jobs.in_progress)
        return "sleep with Job " + std::to_string(*jobs.in_progress) +
               " in progress: the worker sleeps only in its wait call, after "
               "done (blocking inside a Job is not modelled)";
    if (!jobs.queue.empty())
        return "sleep with " + std::to_string(queued_count(jobs)) +
               " Job(s) queued: the wait call returns at once (run_start to "
               "let the worker pick it up)";
    return "";
}

inline std::string done_error(const ModelState& s)
{
    if (!s.jobs.in_progress)
        return "done needs a Job in progress";
    if (!is_running(s.sched))
        return "done needs the worker on the CPU (run_start first)";
    return is_tt_active(s.tt) ? "done while a TT task is active: the TT "
                                "enqueue preempts the worker (run_end first)"
                              : "";
}

/* Job-table preconditions, checked after the scheduler-state ones. */
inline std::string job_precondition_error(const ModelState& s, Op op)
{
    switch (op) {
    case Op::Activate:
        return s.jobs.queue.empty() ? "activate needs a queued Job: in this "
                                      "model only a post wakes the worker"
                                    : "";
    case Op::Done:
        return done_error(s);
    case Op::Sleep:
        return sleep_job_error(s.jobs);
    default:
        return "";
    }
}

/* tt_run_start: the TT layer rows, then the rows that read the CBS task. */
inline std::string tt_run_start_precondition(const ModelState& s)
{
    const std::string tt_error = tt_run_start_error(s.tt);
    if (!tt_error.empty())
        return tt_error;
    if (is_running(s.sched))
        return "tt_run_start while the CBS task is running: the TT enqueue "
               "preempts it (run_end first)";
    if (s.sched.place == Place::Preempted)
        return "tt_run_start before the preempted CBS task is enqueued: the "
               "kernel calls enqueue for it before the TT task runs "
               "(enqueue first)";
    return "";
}

inline std::string tt_precondition_error(const ModelState& s, Op op)
{
    switch (op) {
    case Op::TtRelease:
        return tt_release_error(s.tt);
    case Op::TtRunStart:
        return tt_run_start_precondition(s);
    case Op::TtSleep:
        return tt_sleep_error(s.tt);
    default:
        return "";
    }
}

inline std::string precondition_error(const ModelState& s, Op op)
{
    const std::string sched_error =
        sched_precondition_error(s.sched, op, is_tt_active(s.tt));
    if (!sched_error.empty())
        return sched_error;
    const std::string job_error = job_precondition_error(s, op);
    return job_error.empty() ? tt_precondition_error(s, op) : job_error;
}

inline ApplyResult step_ok(const Input& input, const std::string& rule,
                           const ModelState& next)
{
    ApplyResult result;
    result.status = ApplyStatus::Ok;
    result.step.input = input;
    result.step.rule = rule;
    result.step.state = next;
    return result;
}

inline ApplyResult apply_post(const ModelState& state,
                              const Contract& contract, const Input& input)
{
    const PostOutcome posted = post_event(state.jobs, input.t_us,
                                          contract.deadline_us, contract.mit_us);
    ModelState next = state;
    next.jobs = posted.table;
    ApplyResult result = step_ok(input, RULE_POST, next);
    result.step.step_job = posted.job;
    result.step.flags.is_mit_violation = posted.is_mit_violation;
    return result;
}

inline ApplyResult apply_done(const ModelState& state, const Input& input)
{
    const DoneOutcome done = finish_in_progress(state.jobs, input.t_us);
    ModelState next = state;
    next.jobs = done.table;
    /* E_done_next or E_done_last is decided after the start rule. */
    ApplyResult result = step_ok(input, RULE_DONE_LAST, next);
    result.step.step_job = done.job;
    result.step.job_late_us = done.late_us;
    result.step.flags.is_done_late = done.late_us.has_value();
    return result;
}

/* What a scheduler input sees of the TT layer. */
inline SchedContext sched_context(const ModelState& state, __u64 t_us)
{
    return SchedContext{is_tt_active(state.tt),
                        us_until_next_tt(state.tt, t_us)};
}

inline ApplyResult apply_scheduler(const ModelState& state, const Input& input)
{
    const SchedOutcome applied = apply_sched(
        state.sched, input.op, input.t_us, sched_context(state, input.t_us));
    if (applied.status != ApplyStatus::Ok)
        return apply_error(applied.status, applied.error);
    ModelState next = state;
    next.sched = applied.state;
    ApplyResult result = step_ok(input, applied.rule, next);
    result.step.charged_us = applied.charged_us;
    result.step.late_us = applied.late_us;
    result.step.slice_us = applied.slice_us;
    result.step.flags.is_bpf_budget_exceed = applied.is_bpf_budget_exceed;
    result.step.flags.is_bpf_needs_enq_last = applied.is_bpf_needs_enq_last;
    result.step.flags.is_bpf_tt_preempt = applied.is_bpf_tt_preempt;
    result.step.flags.is_node_kick_held_back = applied.is_node_kick_held_back;
    return result;
}

inline TtOutcome tt_outcome(const TtState& tt, const Input& input)
{
    if (input.op == Op::TtRelease)
        return apply_tt_release(tt, input.t_us);
    if (input.op == Op::TtRunStart)
        return apply_tt_run_start(tt);
    return apply_tt_sleep(tt, input.t_us);
}

/* A TT input: changes only the TT state. */
inline ApplyResult apply_tt(const ModelState& state, const Input& input)
{
    const TtOutcome applied = tt_outcome(state.tt, input);
    ModelState next = state;
    next.tt = applied.state;
    ApplyResult result = step_ok(input, applied.rule, next);
    result.step.tt_abs_deadline_us = applied.abs_deadline_us;
    result.step.tt_late_us = applied.late_us;
    result.step.tt_dmiss_count = applied.dmiss_count;
    result.step.flags.is_bpf_tt_dmiss = applied.is_dmiss;
    result.step.flags.is_node_tt_dmiss_reported = applied.is_reported;
    result.step.flags.is_tt_slot_overrun = applied.is_slot_overrun;
    return result;
}

/* Job start rule (README "Job start rule"): with no Job in progress, an
 * active interval, the task running and a Job queued, the oldest queued
 * Job starts. Reads job_state and exec_start_ns, writes only the Jobs. */
inline Step apply_start_rule(const Step& step)
{
    const ModelState& s = step.state;
    const bool may_start = !s.jobs.in_progress && is_active(s.sched) &&
                           is_running(s.sched) && !s.jobs.queue.empty();
    if (!may_start)
        return step;
    const StartOutcome started = start_oldest(s.jobs);
    Step next = step;
    next.state.jobs = started.table;
    if (step.input.op == Op::Done)
        next.rule = RULE_DONE_NEXT;
    if (!next.step_job)
        next.step_job = started.started;
    return next;
}

inline Step with_abs_deadline(const Step& step)
{
    Step next = step;
    if (step.step_job)
        next.abs_deadline_us = job_of(step.state.jobs, *step.step_job).t_dl;
    return next;
}

inline Step with_tt_hold(const Step& step)
{
    Step next = step;
    next.flags.is_bpf_tt_holds_dispatch = is_tt_holding_dispatch(step.state);
    return next;
}

inline ApplyResult apply_op(const ModelState& state, const Contract& contract,
                            const Input& input)
{
    if (input.op == Op::Post)
        return apply_post(state, contract, input);
    if (input.op == Op::Done)
        return apply_done(state, input);
    if (is_tt_op(input.op))
        return apply_tt(state, input);
    return apply_scheduler(state, input);
}

}  // namespace detail

/* Applies one scenario input. Returns the new state inside the step;
 * `state` is left as it is. */
inline ApplyResult apply_input(const ModelState& state,
                               const Contract& contract, const Input& input)
{
    if (input.op == Op::Deadline)
        return detail::apply_error(ApplyStatus::InternalError,
                                   "deadline is generated, not an input");
    const std::string rule_error = detail::tt_rule_error(state, input);
    if (!rule_error.empty())
        return detail::apply_error(ApplyStatus::ScenarioError, rule_error);
    const std::string error = detail::precondition_error(state, input.op);
    if (!error.empty())
        return detail::apply_error(ApplyStatus::ScenarioError, error);

    ApplyResult result = detail::apply_op(state, contract, input);
    if (result.status != ApplyStatus::Ok)
        return result;
    result.step = detail::with_tt_hold(
        detail::with_abs_deadline(detail::apply_start_rule(result.step)));
    return result;
}

/* The step the tool generates for Job `number` at its deadline t_dl: the
 * state just after t_dl, the Job marked missed (DDR-008 D-20), the
 * lower-case mirrors of the D-10 DMISS flags and bpf_tt_holds_dispatch if
 * it holds. Nothing else changes; the TT rules do not apply to it. */
inline Step deadline_step(const ModelState& state, JobNo number)
{
    const Job& job = job_of(state.jobs, number);
    Step step;
    step.input.t_us = job.t_dl;
    step.input.op = Op::Deadline;
    step.is_generated = true;
    step.rule = detail::RULE_DEADLINE_MISS;
    step.state = state;
    step.state.jobs = mark_missed(state.jobs, number);
    step.step_job = number;
    step.abs_deadline_us = job.t_dl;
    step.flags.is_bpf_tt_holds_dispatch = is_tt_holding_dispatch(state);
    step.flags.is_deadline_miss = true;
    step.flags.is_miss_throttled = state.sched.cbs.throttled == 1;
    step.flags.is_miss_not_started = is_queued(state.jobs, number);
    return step;
}

}  // namespace explain
