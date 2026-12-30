// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

/* Explain mode, scheduler layer: MODEL, NOT A MEASUREMENT.
 *
 * Pure functions that apply one scheduler input (activate, enqueue,
 * run_start, run_end, promote, sleep, replenish_check) to a TaskMeta and a
 * CbsState. Every rule decision is made by a function of src/bpf/job_fsm.h;
 * this file only calls them in the order of the BPF call sites and reports
 * what they decided. It sees nothing of the Event/Job layer
 * (explain_jobs.h), the MIT or the deadline, so no rule can depend on them.
 * Of the TT layer it sees only the SchedContext: tt_active (passed to
 * cbs_replenish_kick as timpani_replenish_kick passes tt_active_on_cpu, and
 * read by the preconditions) and us_until_next_tt (read only by the
 * restated slice, which decides nothing). Logic that exists only in
 * timpani.bpf.c or user space is restated only for the markers below (the
 * bpf_* and node_* flags, slice_us); budget_used_us accounting, DSQ
 * handling and the kick itself are not modelled. Functions take their
 * inputs by const reference and return new values.
 */

#pragma once

#include <algorithm>
#include <optional>
#include <string>

#include "explain_parse.h"
#include "job_fsm.h"

namespace explain {

/* Model time origin in ns. Not 0, because 0 means "unset" in
 * CbsState.exec_start_ns and replenish_at_ns. */
constexpr __u64 MODEL_ORIGIN_NS = 1000000000ULL;
constexpr __u64 NS_PER_US = CBS_NS_PER_US;

/* us_until_next_tt when next_tt_start_map is 0 (timpani.bpf.c). */
constexpr __u32 NO_NEXT_TT_US = 0xffffffffU;
/* running never sets a slice below 1 us (timpani.bpf.c). */
constexpr __u32 SLICE_MIN_US = 1;

constexpr int EXIT_OK = 0;
constexpr int EXIT_SCENARIO = 1;
constexpr int EXIT_USAGE = 2;
constexpr int EXIT_INTERNAL = 3;

/* Where the modelled task is, for the scenario-consistency checks only.
 * Not a scheduler state and never printed: BPF keeps no such field, the
 * kernel and the DSQs do. It decides no rule. */
enum class Place {
    Asleep,    /* initial, and after sleep */
    Woken,     /* after activate, before its enqueue */
    Ready,     /* after R2_ready or R3_refill: may run */
    Throttled, /* after R2_throttle_enter/stay or R3_no_refill */
    Running,   /* after run_start */
    Stopped,   /* after run_end while no TT task is active */
    Preempted, /* after run_end while a TT task is active */
};

/* Scheduler state of the one modelled task, plus the task place of the
 * consistency checks. */
struct SchedState {
    TaskMeta meta = {};
    CbsState cbs = {};
    Place place = Place::Asleep;
};

/* What a scheduler input sees of the TT layer (explain_tt.h): tt_active
 * before the input, and us_until_next_tt at the input's time (empty without
 * a tt line, as next_tt_start_map is 0 then). */
struct SchedContext {
    bool is_tt_active = false;
    std::optional<__u32> us_until_next_tt;
};

enum class ApplyStatus { Ok, ScenarioError, InternalError };

/* One applied scheduler input: the rule and the state afterwards. The bpf_*
 * markers restate where timpani.bpf.c emits FAULT_BUDGET_EXCEED (enqueue,
 * verdict CBS_ENQ_THROTTLE_ENTER), which throttle needs
 * TIMPANI_SCX_ENQ_LAST=1 when the task is alone on its CPU (a throttle
 * after a stop while still runnable), and a run ended by a TT enqueue;
 * node_kick_held_back restates replenish_kick_held_back of
 * src/replenisher.cpp. slice_us restates the slice running sets. */
struct SchedOutcome {
    ApplyStatus status = ApplyStatus::InternalError;
    SchedState state;
    std::string rule;
    std::optional<__u32> charged_us;
    std::optional<__u64> late_us;
    std::optional<__u32> slice_us;
    bool is_bpf_budget_exceed = false;
    bool is_bpf_needs_enq_last = false;
    bool is_bpf_tt_preempt = false;
    bool is_node_kick_held_back = false;
    std::string error;
};

/* Exit status of the runner for the status of one applied input. */
inline int exit_code_for(ApplyStatus status)
{
    switch (status) {
        case ApplyStatus::Ok:
            return EXIT_OK;
        case ApplyStatus::ScenarioError:
            return EXIT_SCENARIO;
        case ApplyStatus::InternalError:
            return EXIT_INTERNAL;
    }
    return EXIT_INTERNAL;
}

inline __u64 model_ns(__u64 t_us) { return MODEL_ORIGIN_NS + t_us * NS_PER_US; }

/* End of the current window in model us; empty while no window is open. */
inline std::optional<__u64> window_end_us(const CbsState& cbs)
{
    if (cbs.replenish_at_ns == 0) return std::nullopt;
    return (cbs.replenish_at_ns - MODEL_ORIGIN_NS) / NS_PER_US;
}

/* As the daemon sets up a CBS server (src/main.cpp); TaskMeta all zero. */
inline SchedState initial_sched(const Contract& contract)
{
    SchedState state;
    state.cbs.budget_us = contract.budget_us;
    state.cbs.period_us = contract.period_us;
    state.cbs.deadline_us = contract.deadline_us;
    state.cbs.remaining_us = contract.budget_us;
    return state;
}

/* "running" means exec_start_ns != 0. */
inline bool is_running(const SchedState& s) { return s.cbs.exec_start_ns != 0; }

inline bool is_active(const SchedState& s)
{
    return s.meta.job_state == JOB_ACTIVE;
}

/* The task waits in dsq_cbs(cpu) or dsq_throttled(cpu) (place ready or
 * throttled). */
inline bool is_waiting_in_dsq(const SchedState& s)
{
    return s.place == Place::Ready || s.place == Place::Throttled;
}

/* The slice running sets (timpani.bpf.c lines 977-987):
 * max(1, min(remaining_us, us_until_next_tt)). Restated, decides nothing. */
inline __u32 restated_slice_us(__u32 remaining_us,
                               const std::optional<__u32>& us_until_next_tt)
{
    const __u32 capped =
        std::min(remaining_us, us_until_next_tt.value_or(NO_NEXT_TT_US));
    return std::max(capped, SLICE_MIN_US);
}

namespace detail {

/* run_start: a task runs only after it was queued with budget (R2_ready) or
 * promoted (R3_refill). In the kernel a woken task passes enqueue first, and
 * a runnable task stopped with no budget gets slice 0 in stopping and goes
 * through enqueue again (timpani.bpf.c, stopping). While a TT task is
 * active, dispatch returns before it consumes dsq_cbs(cpu) (timpani.bpf.c
 * lines 945-953). */
inline std::string run_start_error(const SchedState& s, bool is_tt_active)
{
    const bool may_run = is_active(s) && !is_running(s) &&
                         s.cbs.throttled == 0 && s.place == Place::Ready;
    if (!may_run)
        return "run_start needs a queued task that may run: enqueue it "
               "(R2_ready) or promote it (R3_refill) first";
    return is_tt_active ? "run_start while a TT task is active: dispatch "
                          "runs no CBS task until the TT task sleeps "
                          "(tt_sleep first)"
                        : "";
}

/* sleep: only a task that has just stopped running sleeps; a task a TT
 * enqueue preempted is still runnable. */
inline std::string sleep_error(const SchedState& s)
{
    if (s.place == Place::Preempted)
        return "sleep after a run that a TT task preempted: the worker is "
               "still runnable (enqueue it)";
    const bool has_stopped = is_active(s) && !is_running(s) &&
                             s.cbs.throttled == 0 && s.place == Place::Stopped;
    return has_stopped ? ""
                       : "sleep needs a task that has just stopped "
                         "running (run_end)";
}

/* promote: dispatch skips the promotion scan while a TT task is active
 * (timpani.bpf.c lines 945-949). */
inline std::string promote_error(const SchedState& s, bool is_tt_active)
{
    if (is_running(s) || s.cbs.throttled != 1)
        return "promote needs a throttled task that is not running";
    return is_tt_active ? "promote while a TT task is active: dispatch skips "
                          "the promotion scan until the TT task sleeps "
                          "(tt_sleep first)"
                        : "";
}

inline SchedOutcome sched_error(ApplyStatus status, const std::string& message)
{
    SchedOutcome outcome;
    outcome.status = status;
    outcome.error = message;
    return outcome;
}

inline SchedOutcome sched_ok(const std::string& rule, const SchedState& next)
{
    SchedOutcome outcome;
    outcome.status = ApplyStatus::Ok;
    outcome.rule = rule;
    outcome.state = next;
    return outcome;
}

}  // namespace detail

/* Scheduler-state preconditions; consistency only, they decide nothing.
 * Empty when they hold or for an op of another layer. */
inline std::string sched_precondition_error(const SchedState& s, Op op,
                                            bool is_tt_active = false)
{
    switch (op) {
        case Op::Activate:
            return is_active(s) ? "activate needs a sleeping worker (the "
                                  "execution interval is active)"
                                : "";
        case Op::Enqueue:
            return is_active(s) && !is_running(s)
                       ? ""
                       : "enqueue needs an active execution interval that is "
                         "not running";
        case Op::RunStart:
            return detail::run_start_error(s, is_tt_active);
        case Op::RunEnd:
            return is_running(s) ? "" : "run_end needs a running task";
        case Op::Promote:
            return detail::promote_error(s, is_tt_active);
        case Op::Sleep:
            return detail::sleep_error(s);
        default:
            return "";
    }
}

namespace detail {

/* runnable: job_fsm_start_interval (job_fsm_on_runnable + rule 1). */
inline SchedOutcome apply_activate(const SchedState& state, __u64 now)
{
    SchedState next = state;
    if (!job_fsm_start_interval(&next.meta, &next.cbs, now))
        return sched_error(ApplyStatus::InternalError,
                           "job_fsm_start_interval started no interval");
    next.place = Place::Woken;
    const bool is_carryover = (next.meta.job_flags & JOB_FLAG_CARRYOVER) != 0;
    return sched_ok(is_carryover ? "R1_keep_carryover" : "R1_refill", next);
}

inline std::string enqueue_rule(int verdict)
{
    switch (verdict) {
        case CBS_ENQ_READY:
            return "R2_ready";
        case CBS_ENQ_THROTTLE_ENTER:
            return "R2_throttle_enter";
        case CBS_ENQ_THROTTLE_STAY:
            return "R2_throttle_stay";
        default:
            return "";
    }
}

/* enqueue: cbs_on_enqueue (rule 2, enforcement). timpani.bpf.c emits
 * FAULT_BUDGET_EXCEED on CBS_ENQ_THROTTLE_ENTER, once per episode. That
 * enqueue needs SCX_ENQ_LAST only after a stop of a task alone on its CPU:
 * not after a TT preemption and not while a released TT task is on the
 * CPU's local DSQ. */
inline SchedOutcome apply_enqueue(const SchedState& state, bool is_tt_active)
{
    SchedState next = state;
    const int verdict = cbs_on_enqueue(&next.cbs, &next.meta);
    const std::string rule = enqueue_rule(verdict);
    if (rule.empty())
        return sched_error(
            ApplyStatus::InternalError,
            "cbs_on_enqueue returned " + std::to_string(verdict));
    next.place = verdict == CBS_ENQ_READY ? Place::Ready : Place::Throttled;
    SchedOutcome outcome = sched_ok(rule, next);
    outcome.is_bpf_budget_exceed = verdict == CBS_ENQ_THROTTLE_ENTER;
    outcome.is_bpf_needs_enq_last = outcome.is_bpf_budget_exceed &&
                                    state.place == Place::Stopped &&
                                    !is_tt_active;
    return outcome;
}

/* running: job_fsm_on_running, then exec_start_ns = now as BPF does, and
 * the restated slice. */
inline SchedOutcome apply_run_start(const SchedState& state, __u64 now,
                                    const SchedContext& context)
{
    SchedState next = state;
    const bool is_first = state.meta.t_start_ns == 0;
    job_fsm_on_running(&next.meta, now);
    next.cbs.exec_start_ns = now;
    next.place = Place::Running;
    SchedOutcome outcome =
        sched_ok(is_first ? "first_run" : "resume_run", next);
    outcome.slice_us =
        restated_slice_us(next.cbs.remaining_us, context.us_until_next_tt);
    return outcome;
}

/* stopping: cbs_charge (rule 2, charging). While a TT task is active the
 * run was ended by the TT enqueue (SCX_ENQ_PREEMPT, SCX_KICK_PREEMPT,
 * timpani.bpf.c lines 912-916). */
inline SchedOutcome apply_run_end(const SchedState& state, __u64 now,
                                  bool is_tt_active)
{
    SchedState next = state;
    const __u32 charged = cbs_charge(&next.cbs, now);
    next.place = is_tt_active ? Place::Preempted : Place::Stopped;
    SchedOutcome outcome = sched_ok("R2_charge", next);
    outcome.charged_us = charged;
    outcome.is_bpf_tt_preempt = is_tt_active;
    return outcome;
}

/* promote_throttled_if_replenished: due check, refill check, rule 3, key. */
inline SchedOutcome apply_promote(const SchedState& state, __u64 now)
{
    if (!cbs_promote_due(&state.cbs, now))
        return sched_ok("R3_no_refill", state);

    SchedState next = state;
    __u64 late_ns = 0;
    if (!cbs_promote_is_refill(&next.cbs, now, &late_ns))
        return sched_error(ApplyStatus::InternalError,
                           "promotion is due but cbs_promote_is_refill is 0");
    if (!cbs_try_promote(&next.cbs, now))
        return sched_error(ApplyStatus::InternalError,
                           "promotion is due but cbs_try_promote is 0");
    job_fsm_on_promote(&next.meta, now);
    next.place = Place::Ready;
    SchedOutcome outcome = sched_ok("R3_refill", next);
    outcome.late_us = late_ns / NS_PER_US;
    return outcome;
}

/* quiescent with SCX_DEQ_SLEEP: job_fsm_on_quiescent. BPF judges no Job
 * deadline here or anywhere else. */
inline SchedOutcome apply_sleep(const SchedState& state)
{
    SchedState next = state;
    if (!job_fsm_on_quiescent(&next.meta))
        return sched_error(ApplyStatus::InternalError,
                           "job_fsm_on_quiescent ended no interval");
    next.place = Place::Asleep;
    return sched_ok("interval_end", next);
}

/* Replenisher -> timpani_replenish_kick -> cbs_replenish_kick(c, now,
 * tt_active_on_cpu(cpu, now), &out) (timpani.bpf.c lines 1126-1159). The
 * CPU is assumed isolated, so a return of 1 is a kick (out.kicked = 1).
 * Reads the server only. Then the user-space classification
 * replenish_kick_held_back (src/replenisher.cpp lines 141-146):
 * throttled && replenish_at_ns <= now && !kicked. */
inline SchedOutcome apply_replenish_check(const SchedState& state, __u64 now,
                                          bool is_tt_active)
{
    ReplenishKickArgs out = {};
    const int due =
        cbs_replenish_kick(&state.cbs, now, is_tt_active ? 1 : 0, &out);
    out.kicked = due ? 1 : 0;
    SchedOutcome outcome = sched_ok(due ? "kick" : "no_kick", state);
    outcome.is_node_kick_held_back =
        out.throttled != 0 && out.replenish_at_ns <= now && out.kicked == 0;
    return outcome;
}

}  // namespace detail

/* Applies one scheduler input whose preconditions hold. */
inline SchedOutcome apply_sched(const SchedState& state, Op op, __u64 t_us,
                                const SchedContext& context = {})
{
    const __u64 now = model_ns(t_us);
    switch (op) {
        case Op::Activate:
            return detail::apply_activate(state, now);
        case Op::Enqueue:
            return detail::apply_enqueue(state, context.is_tt_active);
        case Op::RunStart:
            return detail::apply_run_start(state, now, context);
        case Op::RunEnd:
            return detail::apply_run_end(state, now, context.is_tt_active);
        case Op::Promote:
            return detail::apply_promote(state, now);
        case Op::Sleep:
            return detail::apply_sleep(state);
        case Op::ReplenishCheck:
            return detail::apply_replenish_check(state, now,
                                                 context.is_tt_active);
        default:
            return detail::sched_error(ApplyStatus::InternalError,
                                       "not a scheduler input: " + op_name(op));
    }
}

}  // namespace explain
