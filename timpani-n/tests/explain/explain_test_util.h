// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Shared helpers of the explain engine tests. Times are model microseconds.

#pragma once

#include <string>
#include <vector>

#include <gtest/gtest.h>

#include "explain_scenario.h"

namespace explain_test
{

constexpr __u32 BUDGET_US = 2000;
constexpr __u32 PERIOD_US = 20000;
constexpr __u32 DEADLINE_US = 5000;
constexpr __u32 MIT_US = PERIOD_US; /* resolved default: MIT = period */
constexpr __u64 TOL_US = CBS_ACT_TOL_US;

const std::string CONTRACT_HEAD =
    "contract task=demo budget_us=2000 period_us=20000 deadline_us=5000";

inline explain::Contract demo_contract()
{
    explain::Contract contract;
    contract.task = "demo";
    contract.budget_us = BUDGET_US;
    contract.period_us = PERIOD_US;
    contract.deadline_us = DEADLINE_US;
    contract.mit_us = MIT_US;
    return contract;
}

// demo_contract() with another MIT.
inline explain::Contract demo_contract_with_mit(__u32 mit_us)
{
    explain::Contract contract = demo_contract();
    contract.mit_us = mit_us;
    return contract;
}

inline explain::Input in(__u64 t_us, explain::Op op)
{
    explain::Input input;
    input.t_us = t_us;
    input.op = op;
    return input;
}

// The example TT task of the README (brake): period 10000, wcet 2000,
// deadline 5000.
constexpr __u32 TT_PERIOD_US = 10000;
constexpr __u32 TT_WCET_US = 2000;
constexpr __u32 TT_DEADLINE_US = 5000;

const std::string TT_LINE =
    "tt task=brake period_us=10000 wcet_us=2000 deadline_us=5000";

inline explain::TtContract brake_tt(__u32 max_dmiss = 0)
{
    explain::TtContract tt;
    tt.task = "brake";
    tt.period_us = TT_PERIOD_US;
    tt.wcet_us = TT_WCET_US;
    tt.deadline_us = TT_DEADLINE_US;
    tt.max_dmiss = max_dmiss;
    return tt;
}

// Applies `prefix` (all valid) from `state`, then `input`, and returns the
// result of `input`. No deadline step is generated.
inline explain::ApplyResult apply_from(
    explain::ModelState state, const explain::Contract& contract,
    const std::vector<explain::Input>& prefix, const explain::Input& input)
{
    for (const explain::Input& step_input : prefix) {
        const explain::ApplyResult result =
            explain::apply_input(state, contract, step_input);
        EXPECT_EQ(result.status, explain::ApplyStatus::Ok) << result.error;
        state = result.step.state;
    }
    return explain::apply_input(state, contract, input);
}

// apply_from() for demo_contract() with the TT task `tt`, first released
// at `first_release_us`.
inline explain::ApplyResult apply_after_tt(
    const std::vector<explain::Input>& prefix, const explain::Input& input,
    __u64 first_release_us = 0,
    const explain::TtContract& tt = brake_tt())
{
    return apply_from(
        explain::initial_state(demo_contract(), tt, first_release_us),
        demo_contract(), prefix, input);
}

// apply_after_tt() for valid `inputs`; returns the step of the last one.
inline explain::Step apply_all_tt(const std::vector<explain::Input>& inputs,
                                  __u64 first_release_us = 0,
                                  const explain::TtContract& tt = brake_tt())
{
    const std::vector<explain::Input> prefix(inputs.begin(), inputs.end() - 1);
    const explain::ApplyResult result =
        apply_after_tt(prefix, inputs.back(), first_release_us, tt);
    EXPECT_EQ(result.status, explain::ApplyStatus::Ok) << result.error;
    return result.step;
}

// Applies `prefix` (all valid) from the initial state of `contract`, then
// `input`, and returns the result of `input`. No deadline step is generated.
inline explain::ApplyResult apply_after_with(
    const explain::Contract& contract,
    const std::vector<explain::Input>& prefix, const explain::Input& input)
{
    return apply_from(explain::initial_state(contract), contract, prefix,
                      input);
}

// apply_after_with() for demo_contract().
inline explain::ApplyResult apply_after(
    const std::vector<explain::Input>& prefix, const explain::Input& input)
{
    return apply_after_with(demo_contract(), prefix, input);
}

// Applies `inputs` (all valid) for `contract` and returns the step of the
// last one.
inline explain::Step apply_all_with(const explain::Contract& contract,
                                    const std::vector<explain::Input>& inputs)
{
    const std::vector<explain::Input> prefix(inputs.begin(), inputs.end() - 1);
    const explain::ApplyResult result =
        apply_after_with(contract, prefix, inputs.back());
    EXPECT_EQ(result.status, explain::ApplyStatus::Ok) << result.error;
    return result.step;
}

// apply_all_with() for demo_contract().
inline explain::Step apply_all(const std::vector<explain::Input>& inputs)
{
    return apply_all_with(demo_contract(), inputs);
}

inline std::vector<explain::Input> with(std::vector<explain::Input> inputs,
                                        const explain::Input& extra)
{
    inputs.push_back(extra);
    return inputs;
}

inline std::vector<explain::Input> joined(std::vector<explain::Input> first,
                                          const std::vector<explain::Input>& rest)
{
    first.insert(first.end(), rest.begin(), rest.end());
    return first;
}

// Event 1 at 0 has woken the worker (post, activate).
inline std::vector<explain::Input> woken_job()
{
    return {in(0, explain::Op::Post), in(0, explain::Op::Activate)};
}

// woken_job() and its enqueue (R2_ready).
inline std::vector<explain::Input> ready_job()
{
    return with(woken_job(), in(0, explain::Op::Enqueue));
}

// ready_job() and its first run at 0: Job 1 is in progress.
inline std::vector<explain::Input> running_job()
{
    return with(ready_job(), in(0, explain::Op::RunStart));
}

// Job 1 uses 1500 us of its 2000 us, is done and the worker sleeps at 1500.
inline std::vector<explain::Input> job_using_1500_us()
{
    return joined(running_job(), {in(1500, explain::Op::Done),
                                  in(1500, explain::Op::RunEnd),
                                  in(1500, explain::Op::Sleep)});
}

// Job 1 uses its whole budget and is throttled at 2000 us (still runnable).
inline std::vector<explain::Input> throttled_job()
{
    return joined(running_job(), {in(BUDGET_US, explain::Op::RunEnd),
                                  in(BUDGET_US, explain::Op::Enqueue)});
}

inline bool has_flag(const explain::Step& step, __u32 flag)
{
    return (step.state.sched.meta.job_flags & flag) != 0;
}

// The scenario lines `contract` + one input line per `inputs` entry.
inline std::vector<std::string> scenario_lines(
    const std::string& contract, const std::vector<std::string>& inputs)
{
    std::vector<std::string> lines = {contract};
    lines.insert(lines.end(), inputs.begin(), inputs.end());
    return lines;
}

}  // namespace explain_test
