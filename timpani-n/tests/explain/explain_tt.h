// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

/* Explain mode, TT layer: MODEL, NOT A MEASUREMENT.
 *
 * One time-triggered (TT) task on the CPU of the modelled CBS task. Its
 * release and run times are scenario inputs; this file keeps what follows
 * from them: the TT place, tt_active, the next release, the published TT
 * deadline, the deadline check at completion, the FaultMonitor count and
 * report, and the slot check. Every condition is restated from code (file
 * named at each function) except the slot end and the blocking term, which
 * are P2 design that is not built (derived_*).
 *
 * This header includes nothing of job_fsm.h, the scheduler layer or the
 * Event/Job layer: it cannot read or change a TaskMeta or a CbsState. The
 * only value of it that reaches a job_fsm.h function is tt_active, which
 * the engine passes to cbs_replenish_kick. Functions take their inputs by
 * const reference and return new values; no input is changed. Times are
 * model us.
 */

#pragma once

#include <algorithm>
#include <cstdint>
#include <optional>
#include <string>

namespace explain
{

using TtUs = std::uint64_t;

/* us_until_next_tt (timpani.bpf.c) returns at most a 32-bit value. */
constexpr TtUs TT_US_UNTIL_MAX = 0xffffffffULL;
/* us_until_next_tt returns 1 when the next start is not in the future. */
constexpr std::uint32_t TT_US_UNTIL_PAST = 1;

/* The tt line. max_dmiss is FaultPolicy.max_dmiss, which timpani-o passes
 * as current_limit (global_scheduler.cpp, set_current_limit); 0 = none. */
struct TtContract {
    std::string task;
    std::uint32_t period_us = 0;
    std::uint32_t wcet_us = 0;     /* the slot length, duration_us */
    std::uint32_t deadline_us = 0; /* relative to the release */
    std::uint32_t max_dmiss = 0;
};

/* TT checks after every key is valid on its own, in README order. Empty
 * when both hold. The first is what timpani-o enforces when it places the
 * slot (place_tt_slots, TtSlotConflict); the second is a premise of this
 * model only. */
inline std::string tt_check_error(const TtContract& t)
{
    if (t.wcet_us > t.deadline_us)
        return "tt: wcet_us " + std::to_string(t.wcet_us) +
               " is above deadline_us " + std::to_string(t.deadline_us) +
               ": timpani-o cannot place the slot in its frame "
               "(TtSlotConflict, place_tt_slots)";
    if (t.deadline_us > t.period_us)
        return "tt: deadline_us " + std::to_string(t.deadline_us) +
               " is above period_us " + std::to_string(t.period_us) +
               ": the model assumes one run per period (D <= P)";
    return "";
}

/* P2, not built (derived_tt_blocking_us): B_tt(L), the most TT time in any
 * window of length L, for one slot of W per period P (DDR-008 D-09 (3),
 * LLD-008 occupancy_within_us): floor(L / P) * W + min(W, L mod P).
 * timpani-o has no such term. */
inline TtUs tt_blocking_us(const TtContract& t, TtUs window_us)
{
    const TtUs whole = window_us / t.period_us;
    const TtUs rest = window_us % t.period_us;
    return whole * t.wcet_us + std::min<TtUs>(t.wcet_us, rest);
}

/* Where the TT task is: in its wait call, released (runnable, waiting for
 * the CPU) or running. */
enum class TtPlace { Asleep, Released, Running };

/* TT state of the model, kept beside the scheduler state. contract is
 * empty without a tt line. next_release_us is the time of the first
 * tt_release of the file until that input is applied, then t + period_us
 * after a tt_release at t (README "TT release times"). */
struct TtState {
    std::optional<TtContract> contract;
    TtPlace place = TtPlace::Asleep;
    std::optional<TtUs> t_rel;
    std::optional<TtUs> next_release_us;
    std::uint32_t dmiss_count = 0; /* FaultMonitor count, cumulative */
    bool is_reported = false;      /* the workload was reported */
};

/* Initial state: the TT task asleep in its wait call, the run of the
 * release before the scenario over, count 0, not reported. */
inline TtState initial_tt(const std::optional<TtContract>& contract,
                          const std::optional<TtUs>& first_release_us)
{
    TtState state;
    state.contract = contract;
    if (contract)
        state.next_release_us = first_release_us;
    return state;
}

/* tt_active_on_cpu (timpani.bpf.c): tt_runnable_count > 0 or the
 * tt_active_until flag. With one TT task both are set by mark_tt_runnable
 * at the TT enqueue (tt_release) and cleared by mark_tt_not_runnable when
 * the task stops while not runnable (tt_sleep in the model). */
inline bool is_tt_active(const TtState& s)
{
    return s.place != TtPlace::Asleep;
}

/* Published TT deadline of the current release: the slot start (release
 * target) + deadline_us (timer_master.cpp, planned_deadline_ns). */
inline std::optional<TtUs> tt_abs_deadline_us(const TtState& s)
{
    if (!s.contract || !s.t_rel)
        return std::nullopt;
    return *s.t_rel + s.contract->deadline_us;
}

/* us_until_next_tt (timpani.bpf.c lines 511-528): empty when
 * next_tt_start_map is 0 (no tt line); 1 when the next start is not in the
 * future; else the distance, at most 0xffffffff. The Timer Master writes
 * the next slot start at every release (timer_master.cpp). */
inline std::optional<std::uint32_t> us_until_next_tt(const TtState& s,
                                                     TtUs t_us)
{
    if (!s.contract || !s.next_release_us)
        return std::nullopt;
    if (*s.next_release_us <= t_us)
        return TT_US_UNTIL_PAST;
    const TtUs delta = std::min(*s.next_release_us - t_us, TT_US_UNTIL_MAX);
    return static_cast<std::uint32_t>(delta);
}

/* Release time rule for one scenario input (README "TT release times");
 * consistency only. Empty without a tt line or when it holds. */
inline std::string release_time_error(const TtState& s, bool is_release,
                                      TtUs t_us)
{
    if (!s.contract || !s.next_release_us)
        return "";
    const std::string next = std::to_string(*s.next_release_us);
    if (is_release && t_us != *s.next_release_us)
        return "tt_release at " + std::to_string(t_us) +
               ": the next release of the table is at " + next;
    if (!is_release && t_us > *s.next_release_us)
        return "tt_release at " + next + " is missing: the Timer Master "
               "releases the TT task every period_us";
    return "";
}

/* Whole-file check of the first release (README "TT release times"):
 * t1 < t_first + period_us. Empty when it holds. */
inline std::string first_release_error(const TtContract& t, TtUs t_first,
                                       TtUs t1)
{
    if (t1 < t_first + t.period_us)
        return "";
    return "first tt_release at " + std::to_string(t1) +
           " leaves out the release at " + std::to_string(t1 - t.period_us) +
           ": the Timer Master releases the TT task every period_us";
}

constexpr const char* TT_NO_LINE_ERROR = " needs a tt line";

/* TT-place preconditions of the TT ops (README preconditions table, the
 * rows that read only the TT layer). Empty when they hold. */
inline std::string tt_release_error(const TtState& s)
{
    if (!s.contract)
        return std::string("tt_release") + TT_NO_LINE_ERROR;
    if (s.place != TtPlace::Asleep)
        return "tt_release while the TT task has not slept (tt_sleep): a TT "
               "run into its next release is not modelled";
    return "";
}

inline std::string tt_run_start_error(const TtState& s)
{
    if (!s.contract)
        return std::string("tt_run_start") + TT_NO_LINE_ERROR;
    if (s.place != TtPlace::Released)
        return "tt_run_start needs a released TT task that is not running "
               "(tt_release first)";
    return "";
}

inline std::string tt_sleep_error(const TtState& s)
{
    if (!s.contract)
        return std::string("tt_sleep") + TT_NO_LINE_ERROR;
    if (s.place != TtPlace::Running)
        return "tt_sleep needs a running TT task (tt_run_start first)";
    return "";
}

/* One applied TT input and what the step prints for it. */
struct TtOutcome {
    TtState state;
    std::string rule;
    std::optional<TtUs> abs_deadline_us;
    std::optional<TtUs> late_us;
    std::optional<std::uint32_t> dmiss_count;
    bool is_dmiss = false;        /* bpf_tt_dmiss */
    bool is_reported = false;     /* node_tt_dmiss_reported */
    bool is_slot_overrun = false; /* derived_tt_slot_overrun */
};

/* tt_release: the Timer Master publishes the deadline and wakes the task
 * (timer_master.cpp release loop, wake_task); the enqueue TT branch calls
 * mark_tt_runnable (timpani.bpf.c lines 912-916). The caller checks the
 * preconditions. */
inline TtOutcome apply_tt_release(const TtState& s, TtUs t_us)
{
    TtOutcome out;
    out.state = s;
    out.state.place = TtPlace::Released;
    out.state.t_rel = t_us;
    out.state.next_release_us = t_us + s.contract->period_us;
    out.rule = "TT_release";
    out.abs_deadline_us = tt_abs_deadline_us(out.state);
    return out;
}

/* tt_run_start: running writes nothing for a TT task (timpani.bpf.c). */
inline TtOutcome apply_tt_run_start(const TtState& s)
{
    TtOutcome out;
    out.state = s;
    out.state.place = TtPlace::Running;
    out.rule = "TT_run";
    out.abs_deadline_us = tt_abs_deadline_us(s);
    return out;
}

/* FaultMonitor::ring_buf_callback (fault_monitor.cpp lines 69-133): count
 * every FAULT_DMISS; report once per workload (DmissReportGate) when
 * current_limit > 0 and the count is above it. One TT task and no DMISS
 * report of the CBS task, so the gate sees only this task. */
inline TtOutcome with_fault_monitor(const TtOutcome& out,
                                    std::uint32_t max_dmiss)
{
    TtOutcome next = out;
    next.state.dmiss_count = out.state.dmiss_count + 1;
    next.is_reported = max_dmiss > 0 &&
                       next.state.dmiss_count > max_dmiss &&
                       !out.state.is_reported;
    next.state.is_reported = out.state.is_reported || next.is_reported;
    return next;
}

/* tt_sleep: the completion signal of ttsched_wait_next_period reaches
 * tt_job_complete, which emits FAULT_DMISS iff now > deadline (strict:
 * timpani.bpf.c lines 1054-1092, the check at 1075-1076); then stopping
 * with runnable == 0 calls mark_tt_not_runnable (lines 1029-1030). The slot
 * check is P2 design that is not built (DDR-007 §4.3.1): no code compares
 * the slot end with a running TT task. */
inline TtOutcome apply_tt_sleep(const TtState& s, TtUs t_us)
{
    TtOutcome out;
    out.state = s;
    out.state.place = TtPlace::Asleep;
    out.rule = "TT_sleep";
    out.abs_deadline_us = tt_abs_deadline_us(s);
    out.is_slot_overrun = t_us > *s.t_rel + s.contract->wcet_us;
    out.is_dmiss = t_us > *out.abs_deadline_us;
    if (out.is_dmiss) {
        out.late_us = t_us - *out.abs_deadline_us;
        out = with_fault_monitor(out, s.contract->max_dmiss);
    }
    out.dmiss_count = out.state.dmiss_count;
    return out;
}

}  // namespace explain
