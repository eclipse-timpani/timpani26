// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

/* Explain mode, JSON Lines formatter: MODEL, NOT A MEASUREMENT.
 *
 * One line per contract and per step, keys in the fixed order of README.md
 * ("Output format"), no spaces outside strings, integers only, null for a
 * field that does not apply. Record schema name: timpani-rec/1.
 */

#pragma once

#include <cstddef>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include "explain_engine.h"

namespace explain
{

namespace detail
{

inline std::string interval_state_name(__u8 job_state)
{
    if (job_state == JOB_WAITING)
        return "waiting";
    if (job_state == JOB_ACTIVE)
        return "active";
    return "invalid";
}

template <typename T>
std::string number_or_null(const std::optional<T>& value)
{
    return value ? std::to_string(*value) : "null";
}

/* Upper-case flags are job_fsm.h scheduler state; lower-case flags are
 * computed by the tool (bpf_* restates timpani.bpf.c, node_* restates
 * timpani-n user space, derived_* restates the Event/Job layer of
 * libtimpani_evt and TIMPANI-N or P2 design that is not built; see the
 * README flag table). README order. */
inline std::vector<std::pair<bool, const char*>> flag_list(const Step& step)
{
    const __u32 bits = step.state.sched.meta.job_flags;
    const StepFlags& f = step.flags;
    return {{(bits & JOB_FLAG_THROTTLED) != 0, "THROTTLED"},
            {(bits & JOB_FLAG_CARRYOVER) != 0, "CARRYOVER"},
            {f.is_bpf_budget_exceed, "bpf_budget_exceed"},
            {f.is_bpf_needs_enq_last, "bpf_needs_enq_last"},
            {f.is_bpf_tt_preempt, "bpf_tt_preempt"},
            {f.is_bpf_tt_holds_dispatch, "bpf_tt_holds_dispatch"},
            {f.is_bpf_tt_dmiss, "bpf_tt_dmiss"},
            {f.is_node_kick_held_back, "node_kick_held_back"},
            {f.is_node_tt_dmiss_reported, "node_tt_dmiss_reported"},
            {f.is_mit_violation, "derived_mit_violation"},
            {f.is_deadline_miss, "derived_deadline_miss"},
            {f.is_miss_throttled, "derived_miss_throttled"},
            {f.is_miss_not_started, "derived_miss_not_started"},
            {f.is_done_late, "derived_done_late"},
            {f.is_tt_slot_overrun, "derived_tt_slot_overrun"}};
}

inline std::string flags_json(const Step& step)
{
    std::string text = "[";
    bool is_first = true;
    for (const auto& item : flag_list(step)) {
        if (!item.first)
            continue;
        text += std::string(is_first ? "" : ",") + "\"" + item.second + "\"";
        is_first = false;
    }
    return text + "]";
}

inline std::string state_fields(const ModelState& s)
{
    const std::optional<JobNo> job = s.jobs.in_progress;
    return ",\"interval_state\":\"" +
           interval_state_name(s.sched.meta.job_state) +
           "\",\"throttled\":" + std::to_string(s.sched.cbs.throttled) +
           ",\"remaining_us\":" + std::to_string(s.sched.cbs.remaining_us) +
           ",\"window_end_us\":" + number_or_null(window_end_us(s.sched.cbs)) +
           ",\"interval_seq\":" + std::to_string(s.sched.meta.run_seq) +
           ",\"job\":" + number_or_null(job) +
           ",\"queued\":" + std::to_string(queued_count(s.jobs)) +
           ",\"tt_active\":" + std::to_string(is_tt_active(s.tt) ? 1 : 0);
}

}  // namespace detail

inline std::string format_contract(const Contract& contract)
{
    return "{\"kind\":\"contract\",\"task\":\"" + contract.task +
           "\",\"class\":\"cbs\",\"budget_us\":" +
           std::to_string(contract.budget_us) +
           ",\"period_us\":" + std::to_string(contract.period_us) +
           ",\"deadline_us\":" + std::to_string(contract.deadline_us) +
           ",\"mit_us\":" + std::to_string(contract.mit_us) +
           ",\"origin\":\"scenario\"}";
}

/* The TT contract line. derived_tt_blocking_us is the design's B_tt(L) for
 * L = the CBS deadline_us (P2, not built, explain_tt.h). */
inline std::string format_tt_contract(const TtContract& tt,
                                      __u32 cbs_deadline_us)
{
    return "{\"kind\":\"contract\",\"task\":\"" + tt.task +
           "\",\"class\":\"tt\",\"period_us\":" + std::to_string(tt.period_us) +
           ",\"wcet_us\":" + std::to_string(tt.wcet_us) +
           ",\"deadline_us\":" + std::to_string(tt.deadline_us) +
           ",\"max_dmiss\":" + std::to_string(tt.max_dmiss) +
           ",\"derived_tt_blocking_us\":" +
           std::to_string(tt_blocking_us(tt, cbs_deadline_us)) +
           ",\"origin\":\"scenario\"}";
}

namespace detail
{

/* The fields after the flags, in the fixed key order. */
inline std::string value_fields(const Step& step)
{
    return ",\"charged_us\":" + number_or_null(step.charged_us) +
           ",\"late_us\":" + number_or_null(step.late_us) +
           ",\"slice_us\":" + number_or_null(step.slice_us) +
           ",\"step_job\":" + number_or_null(step.step_job) +
           ",\"abs_deadline_us\":" + number_or_null(step.abs_deadline_us) +
           ",\"job_late_us\":" + number_or_null(step.job_late_us) +
           ",\"tt_abs_deadline_us\":" +
           number_or_null(step.tt_abs_deadline_us) +
           ",\"tt_late_us\":" + number_or_null(step.tt_late_us) +
           ",\"tt_dmiss_count\":" + number_or_null(step.tt_dmiss_count);
}

}  // namespace detail

inline std::string format_step(const Step& step)
{
    return "{\"kind\":\"step\",\"t_us\":" + std::to_string(step.input.t_us) +
           ",\"input\":\"" + op_name(step.input.op) + "\",\"origin\":\"" +
           (step.is_generated ? "tool" : "scenario") + "\",\"rule\":\"" +
           step.rule + "\"" + detail::state_fields(step.state) +
           ",\"flags\":" + detail::flags_json(step) +
           detail::value_fields(step) + "}";
}

}  // namespace explain
