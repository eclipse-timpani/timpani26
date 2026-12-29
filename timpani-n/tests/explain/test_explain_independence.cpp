// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Host tests of the explain mode, part 5: no rule decision of job_fsm.h
// depends on the Event/Job layer, the MIT, the deadline or the TT contract
// values (README.md, "Independence"). For every shipped scenario:
//   1. the scheduler inputs alone, replayed here straight through the
//      job_fsm.h calls (not through the engine), give the same rule and
//      scheduler fields as the same inputs in the full run; replenish_check
//      gets the tt_active of the step before it in the full run;
//   2. tt_active computed from the order of tt_release and tt_sleep alone
//      is the tt_active of every step of the full run;
//   3. a re-run with other valid deadline_us and mit_us values, and with
//      other valid TT lines (same task and period), gives the same rule,
//      scheduler fields, tt_active and slice_us on every scheduler input.
// A scenario written in this file adds scheduler inputs after a
// FaultMonitor report (no shipped scenario has any): with and without the
// report they decide the same.
// The scenario files are found next to this source file; the list of
// scenarios is read from that directory, so a new .scn file is covered
// without editing this file (CMakeLists.txt globs the same directory).

#include <gtest/gtest.h>

#include <algorithm>
#include <filesystem>
#include <fstream>
#include <optional>
#include <string>
#include <vector>

#include "explain_test_util.h"

namespace {

using explain::Contract;
using explain::Input;
using explain::Op;
using explain::ScenarioRun;
using explain::Step;
using explain::TtContract;

constexpr __u32 UPPER_FLAGS = JOB_FLAG_THROTTLED | JOB_FLAG_CARRYOVER;
constexpr __u64 VALUE_MAX = explain::VALUE_MAX;
constexpr __u32 MIT_MARGIN_US = 12345;
constexpr __u32 SHORTEST_WCET_US = 1;

const char SCENARIO_EXT[] = ".scn";

std::string scenario_dir()
{
    const std::string source = __FILE__;
    return source.substr(0, source.find_last_of('/')) + "/scenarios";
}

std::string scenario_path(const std::string& name)
{
    return scenario_dir() + "/" + name + SCENARIO_EXT;
}

// Names of all .scn files of the scenario directory, sorted.
std::vector<std::string> shipped_scenarios()
{
    std::vector<std::string> names;
    std::error_code error;
    for (const auto& entry :
         std::filesystem::directory_iterator(scenario_dir(), error)) {
        if (entry.path().extension() == SCENARIO_EXT)
            names.push_back(entry.path().stem().string());
    }
    EXPECT_FALSE(error) << scenario_dir() << ": " << error.message();
    std::sort(names.begin(), names.end());
    return names;
}

const std::vector<std::string> SCENARIOS = shipped_scenarios();

std::vector<std::string> read_scenario(const std::string& name)
{
    std::ifstream file(scenario_path(name));
    std::vector<std::string> lines;
    std::string line;
    while (std::getline(file, line)) lines.push_back(line);
    return lines;
}

// The scheduler fields a step is compared on (README "Independence").
struct SchedView {
    std::string rule;
    __u8 job_state = 0;
    __u32 throttled = 0;
    __u32 remaining_us = 0;
    std::optional<__u64> window_end_us;
    __u32 run_seq = 0;
    __u32 upper_flags = 0;
    std::optional<__u32> charged_us;
    std::optional<__u64> late_us;
};

void expect_same(const SchedView& a, const SchedView& b, const std::string& at)
{
    EXPECT_EQ(a.rule, b.rule) << at;
    EXPECT_EQ(a.job_state, b.job_state) << at;
    EXPECT_EQ(a.throttled, b.throttled) << at;
    EXPECT_EQ(a.remaining_us, b.remaining_us) << at;
    EXPECT_EQ(a.window_end_us, b.window_end_us) << at;
    EXPECT_EQ(a.run_seq, b.run_seq) << at;
    EXPECT_EQ(a.upper_flags, b.upper_flags) << at;
    EXPECT_EQ(a.charged_us, b.charged_us) << at;
    EXPECT_EQ(a.late_us, b.late_us) << at;
}

SchedView view_of_step(const Step& step)
{
    const explain::SchedState& s = step.state.sched;
    return {step.rule,
            s.meta.job_state,
            s.cbs.throttled,
            s.cbs.remaining_us,
            explain::window_end_us(s.cbs),
            s.meta.run_seq,
            s.meta.job_flags & UPPER_FLAGS,
            step.charged_us,
            step.late_us};
}

bool is_scheduler_step(const Step& step)
{
    return !step.is_generated && explain::is_scheduler_op(step.input.op);
}

// Scheduler steps of a run, in order.
std::vector<Step> scheduler_steps(const ScenarioRun& run)
{
    std::vector<Step> steps;
    for (const Step& step : run.steps) {
        if (is_scheduler_step(step)) steps.push_back(step);
    }
    return steps;
}

std::vector<SchedView> scheduler_views(const ScenarioRun& run)
{
    std::vector<SchedView> views;
    for (const Step& step : scheduler_steps(run))
        views.push_back(view_of_step(step));
    return views;
}

int tt_active_of(const Step& step)
{
    return explain::is_tt_active(step.state.tt) ? 1 : 0;
}

// For each scheduler step of `run`: tt_active of the step before it (0
// before the first step).
std::vector<int> tt_active_before_scheduler_steps(const ScenarioRun& run)
{
    std::vector<int> values;
    int before = 0;
    for (const Step& step : run.steps) {
        if (is_scheduler_step(step)) values.push_back(before);
        before = tt_active_of(step);
    }
    return values;
}

// ------------------------------------------- 1. direct job_fsm.h replay

struct Direct {
    TaskMeta meta = {};
    CbsState cbs = {};
    SchedView view;
};

std::string enqueue_rule(int verdict)
{
    if (verdict == CBS_ENQ_READY) return "R2_ready";
    return verdict == CBS_ENQ_THROTTLE_ENTER ? "R2_throttle_enter"
                                             : "R2_throttle_stay";
}

std::string promote_rule(Direct* next, __u64 now)
{
    __u64 late_ns = 0;
    if (!cbs_promote_due(&next->cbs, now) ||
        !cbs_promote_is_refill(&next->cbs, now, &late_ns) ||
        !cbs_try_promote(&next->cbs, now))
        return "R3_no_refill";
    job_fsm_on_promote(&next->meta, now);
    next->view.late_us = late_ns / explain::NS_PER_US;
    return "R3_refill";
}

// One scheduler input applied to a copy of `d` by the calls of the README
// rules table; returns the copy with the decided rule.
Direct direct_apply(const Direct& d, const Input& input, int tt_active)
{
    Direct next = d;
    const __u64 now = explain::model_ns(input.t_us);
    next.view = SchedView{};
    if (input.op == Op::Activate) {
        job_fsm_start_interval(&next.meta, &next.cbs, now);
        next.view.rule = (next.meta.job_flags & JOB_FLAG_CARRYOVER)
                             ? "R1_keep_carryover"
                             : "R1_refill";
    } else if (input.op == Op::Enqueue) {
        next.view.rule = enqueue_rule(cbs_on_enqueue(&next.cbs, &next.meta));
    } else if (input.op == Op::RunStart) {
        next.view.rule = next.meta.t_start_ns == 0 ? "first_run" : "resume_run";
        job_fsm_on_running(&next.meta, now);
        next.cbs.exec_start_ns = now;
    } else if (input.op == Op::RunEnd) {
        next.view.rule = "R2_charge";
        next.view.charged_us = cbs_charge(&next.cbs, now);
    } else if (input.op == Op::Promote) {
        next.view.rule = promote_rule(&next, now);
    } else if (input.op == Op::Sleep) {
        job_fsm_on_quiescent(&next.meta);
        next.view.rule = "interval_end";
    } else if (input.op == Op::ReplenishCheck) {
        ReplenishKickArgs out = {};
        next.view.rule = cbs_replenish_kick(&next.cbs, now, tt_active, &out)
                             ? "kick"
                             : "no_kick";
    }
    return next;
}

SchedView with_state(const Direct& d)
{
    SchedView view = d.view;
    view.job_state = d.meta.job_state;
    view.throttled = d.cbs.throttled;
    view.remaining_us = d.cbs.remaining_us;
    view.window_end_us = explain::window_end_us(d.cbs);
    view.run_seq = d.meta.run_seq;
    view.upper_flags = d.meta.job_flags & UPPER_FLAGS;
    return view;
}

// `tt_active[i]` is passed to the i-th scheduler input.
std::vector<SchedView> direct_replay(const Contract& contract,
                                     const std::vector<Input>& inputs,
                                     const std::vector<int>& tt_active)
{
    Direct d;
    d.cbs = explain::initial_state(contract).sched.cbs;
    std::vector<SchedView> views;
    for (const Input& input : inputs) {
        if (!explain::is_scheduler_op(input.op)) continue;
        d = direct_apply(d, input, tt_active.at(views.size()));
        views.push_back(with_state(d));
    }
    return views;
}

struct Parsed {
    Contract contract;
    std::optional<TtContract> tt;
    std::vector<Input> inputs;
};

Parsed parse_all(const std::vector<std::string>& lines)
{
    Parsed parsed;
    for (const std::string& text : lines) {
        const explain::ParseResult line = explain::parse_line(text);
        EXPECT_TRUE(line.ok) << text << ": " << line.error;
        if (line.line.kind == explain::LineKind::Contract)
            parsed.contract = line.line.contract;
        if (line.line.kind == explain::LineKind::Tt) parsed.tt = line.line.tt;
        if (line.line.kind == explain::LineKind::Input)
            parsed.inputs.push_back(line.line.input);
    }
    return parsed;
}

TEST(IndependenceTest, DirectReplayOfSchedulerInputsMatchesTheFullRun)
{
    for (const std::string& name : SCENARIOS) {
        // Arrange
        const std::vector<std::string> lines = read_scenario(name);
        ASSERT_FALSE(lines.empty()) << scenario_path(name);
        const Parsed parsed = parse_all(lines);
        const ScenarioRun full = explain::run_scenario_steps(lines);
        ASSERT_EQ(full.exit_code, explain::EXIT_OK) << name << full.error;

        // Act
        const std::vector<SchedView> direct =
            direct_replay(parsed.contract, parsed.inputs,
                          tt_active_before_scheduler_steps(full));

        // Assert
        const std::vector<SchedView> engine = scheduler_views(full);
        ASSERT_EQ(engine.size(), direct.size()) << name;
        for (std::size_t i = 0; i < engine.size(); ++i)
            expect_same(engine[i], direct[i],
                        name + " scheduler input " + std::to_string(i));
    }
}

// ------------------------------------ 2. tt_active from the TT order only

// tt_active after each scenario input, from tt_release and tt_sleep alone.
std::vector<int> tt_active_by_order(const std::vector<Input>& inputs)
{
    std::vector<int> values;
    int value = 0;
    for (const Input& input : inputs) {
        if (input.op == Op::TtRelease) value = 1;
        if (input.op == Op::TtSleep) value = 0;
        values.push_back(value);
    }
    return values;
}

TEST(IndependenceTest, TtActiveFollowsTheOrderOfReleaseAndSleepAlone)
{
    for (const std::string& name : SCENARIOS) {
        // Arrange
        const std::vector<std::string> lines = read_scenario(name);
        const std::vector<int> expected =
            tt_active_by_order(parse_all(lines).inputs);

        // Act
        const ScenarioRun full = explain::run_scenario_steps(lines);

        // Assert: a deadline step has the value of the input before it
        ASSERT_EQ(full.exit_code, explain::EXIT_OK) << name << full.error;
        std::size_t inputs_seen = 0;
        for (std::size_t i = 0; i < full.steps.size(); ++i) {
            const Step& step = full.steps[i];
            inputs_seen += step.is_generated ? 0 : 1;
            const int want =
                inputs_seen == 0 ? 0 : expected.at(inputs_seen - 1);
            EXPECT_EQ(tt_active_of(step), want) << name << " step " << i;
        }
        EXPECT_EQ(inputs_seen, expected.size()) << name;
    }
}

// ----------------------- 3. re-run with other deadline, MIT and TT line

std::string contract_line(const Contract& c, __u64 deadline_us, __u64 mit_us)
{
    return "contract task=" + c.task +
           " budget_us=" + std::to_string(c.budget_us) +
           " period_us=" + std::to_string(c.period_us) +
           " deadline_us=" + std::to_string(deadline_us) +
           " mit_us=" + std::to_string(mit_us);
}

std::string tt_line(const TtContract& t, __u64 wcet_us, __u64 deadline_us,
                    __u64 max_dmiss)
{
    return "tt task=" + t.task + " period_us=" + std::to_string(t.period_us) +
           " wcet_us=" + std::to_string(wcet_us) +
           " deadline_us=" + std::to_string(deadline_us) +
           " max_dmiss=" + std::to_string(max_dmiss);
}

// The scenario with every line of `kind` replaced by `replacement`.
std::vector<std::string> with_line(const std::vector<std::string>& lines,
                                   explain::LineKind kind,
                                   const std::string& replacement)
{
    std::vector<std::string> result;
    for (const std::string& text : lines) {
        const bool is_kind = explain::parse_line(text).line.kind == kind;
        result.push_back(is_kind ? replacement : text);
    }
    return result;
}

// Valid (deadline_us, mit_us) pairs other than the scenario's own.
std::vector<std::pair<__u64, __u64>> variants(const Contract& c)
{
    return {{c.budget_us, c.period_us},
            {VALUE_MAX, VALUE_MAX},
            {c.period_us, c.period_us + MIT_MARGIN_US}};
}

// Valid TT lines with the scenario's task and period (README).
std::vector<std::string> tt_variants(const TtContract& t)
{
    const __u64 more_dmiss = t.max_dmiss == VALUE_MAX ? 0 : t.max_dmiss + 1;
    return {tt_line(t, SHORTEST_WCET_US, t.period_us, more_dmiss),
            tt_line(t, t.wcet_us, t.wcet_us, 0)};
}

// Every scenario variant: the CBS contract variants, then the TT ones.
std::vector<std::vector<std::string>> scenario_variants(
    const std::vector<std::string>& lines)
{
    const Parsed parsed = parse_all(lines);
    std::vector<std::vector<std::string>> result;
    for (const auto& v : variants(parsed.contract))
        result.push_back(
            with_line(lines, explain::LineKind::Contract,
                      contract_line(parsed.contract, v.first, v.second)));
    if (!parsed.tt) return result;
    for (const std::string& line : tt_variants(*parsed.tt))
        result.push_back(with_line(lines, explain::LineKind::Tt, line));
    return result;
}

void expect_same_steps(const std::vector<Step>& a, const std::vector<Step>& b,
                       const std::string& at)
{
    ASSERT_EQ(a.size(), b.size()) << at;
    for (std::size_t i = 0; i < a.size(); ++i) {
        const std::string where = at + " input " + std::to_string(i);
        expect_same(view_of_step(a[i]), view_of_step(b[i]), where);
        EXPECT_EQ(tt_active_of(a[i]), tt_active_of(b[i])) << where;
        EXPECT_EQ(a[i].slice_us, b[i].slice_us) << where;
    }
}

TEST(IndependenceTest, OtherDeadlineMitAndTtLineChangeNoSchedulerStep)
{
    for (const std::string& name : SCENARIOS) {
        // Arrange
        const std::vector<std::string> lines = read_scenario(name);
        const ScenarioRun base = explain::run_scenario_steps(lines);
        ASSERT_EQ(base.exit_code, explain::EXIT_OK) << name << base.error;
        const std::vector<std::vector<std::string>> others =
            scenario_variants(lines);

        for (std::size_t k = 0; k < others.size(); ++k) {
            // Act
            const ScenarioRun other = explain::run_scenario_steps(others[k]);

            // Assert
            const std::string at = name + " variant " + std::to_string(k);
            ASSERT_EQ(other.exit_code, explain::EXIT_OK) << at << other.error;
            expect_same_steps(scheduler_steps(base), scheduler_steps(other),
                              at);
        }
    }
}

std::size_t count_steps(const ScenarioRun& run, bool (*has)(const Step&))
{
    return static_cast<std::size_t>(
        std::count_if(run.steps.begin(), run.steps.end(), has));
}

TEST(IndependenceTest, VariantsReallyChangeTheEventJobLayer)
{
    // Arrange: overrun_throttle misses once with D = 5000; with the largest
    // D no Job misses.
    const std::vector<std::string> lines = read_scenario("overrun_throttle");
    const Contract contract = parse_all(lines).contract;

    // Act
    const ScenarioRun base = explain::run_scenario_steps(lines);
    const ScenarioRun other = explain::run_scenario_steps(
        with_line(lines, explain::LineKind::Contract,
                  contract_line(contract, VALUE_MAX, VALUE_MAX)));

    // Assert
    ASSERT_EQ(other.exit_code, explain::EXIT_OK) << other.error;
    const auto is_miss = [](const Step& s) { return s.flags.is_deadline_miss; };
    EXPECT_EQ(count_steps(base, is_miss), 1u);
    EXPECT_EQ(count_steps(other, is_miss), 0u);
}

TEST(IndependenceTest, TtVariantReallyChangesTheTtLayer)
{
    // Arrange: tt_alone misses three times with deadline 5000; with the
    // deadline equal to the period no run misses.
    const std::vector<std::string> lines = read_scenario("tt_alone");
    const TtContract tt = *parse_all(lines).tt;

    // Act
    const ScenarioRun base = explain::run_scenario_steps(lines);
    const ScenarioRun other = explain::run_scenario_steps(
        with_line(lines, explain::LineKind::Tt,
                  tt_line(tt, tt.wcet_us, tt.period_us, tt.max_dmiss)));

    // Assert
    ASSERT_EQ(base.exit_code, explain::EXIT_OK) << base.error;
    ASSERT_EQ(other.exit_code, explain::EXIT_OK) << other.error;
    const auto is_dmiss = [](const Step& s) { return s.flags.is_bpf_tt_dmiss; };
    EXPECT_EQ(count_steps(base, is_dmiss), 3u);
    EXPECT_EQ(count_steps(other, is_dmiss), 0u);
}

// A scenario of this test only (no shipped scenario has a scheduler input
// after a FaultMonitor report): two TT misses, the second reported when
// max_dmiss is 1, then a CBS Job that is throttled, checked by the
// replenisher (kick, the TT task sleeps) and promoted.
std::vector<std::string> report_then_cbs(__u64 max_dmiss)
{
    return {
        "contract task=demo budget_us=2000 period_us=3000 "
        "deadline_us=5000 mit_us=5000",
        "tt task=brake period_us=10000 wcet_us=2000 deadline_us=5000 "
        "max_dmiss=" +
            std::to_string(max_dmiss),
        "0 tt_release",
        "0 tt_run_start",
        "6000 tt_sleep",
        "10000 tt_release",
        "10000 tt_run_start",
        "16000 tt_sleep",
        "16000 post",
        "16000 activate",
        "16000 enqueue",
        "16000 run_start",
        "18000 run_end",
        "18000 enqueue",
        "19000 replenish_check",
        "19000 promote",
        "19000 run_start",
        "19500 done",
        "19500 run_end",
        "19500 sleep"};
}

TEST(IndependenceTest, TtReportChangesNoLaterSchedulerStep)
{
    // Arrange: max_dmiss 1 reports the second miss; max_dmiss 0 (no limit)
    // reports nothing
    const std::vector<std::string> reported_lines = report_then_cbs(1);
    const std::vector<std::string> silent_lines = report_then_cbs(0);

    // Act
    const ScenarioRun reported = explain::run_scenario_steps(reported_lines);
    const ScenarioRun silent = explain::run_scenario_steps(silent_lines);

    // Assert
    ASSERT_EQ(reported.exit_code, explain::EXIT_OK) << reported.error;
    ASSERT_EQ(silent.exit_code, explain::EXIT_OK) << silent.error;
    const auto is_report = [](const Step& s) {
        return s.flags.is_node_tt_dmiss_reported;
    };
    EXPECT_EQ(count_steps(reported, is_report), 1u);
    EXPECT_EQ(count_steps(silent, is_report), 0u);
    expect_same_steps(scheduler_steps(reported), scheduler_steps(silent),
                      "report_then_cbs");
    const std::vector<SchedView> direct = direct_replay(
        parse_all(reported_lines).contract, parse_all(reported_lines).inputs,
        tt_active_before_scheduler_steps(reported));
    const std::vector<SchedView> engine = scheduler_views(reported);
    ASSERT_EQ(engine.size(), direct.size());
    for (std::size_t i = 0; i < engine.size(); ++i)
        expect_same(engine[i], direct[i], "input " + std::to_string(i));
    const auto is_kick = [](const Step& s) { return s.rule == "kick"; };
    EXPECT_EQ(count_steps(reported, is_kick), 1u);
}

TEST(IndependenceTest, EveryScenarioHasAllItsVariants)
{
    for (const std::string& name : SCENARIOS) {
        // Arrange
        const std::vector<std::string> lines = read_scenario(name);
        const bool has_tt = parse_all(lines).tt.has_value();

        // Act
        const std::size_t count = scenario_variants(lines).size();

        // Assert: three CBS pairs, plus two TT lines with a TT task
        EXPECT_EQ(count, has_tt ? 5u : 3u) << name;
    }
}

TEST(IndependenceTest, ScenarioListIsTheDirectoryAndMatchesTheReadme)
{
    // Arrange: the scenario table of README.md
    const std::vector<std::string> readme = {"activation_tolerance",
                                             "arrival_during_job",
                                             "early_arrival_carryover",
                                             "late_promote",
                                             "mit_conforming_carryover",
                                             "mit_violation",
                                             "normal",
                                             "overrun_throttle",
                                             "tt_alone",
                                             "tt_late_promote",
                                             "tt_overrun_job_miss",
                                             "tt_preempts_job",
                                             "tt_rule4_window_passes"};

    // Act
    const std::vector<std::string> found = shipped_scenarios();

    // Assert
    EXPECT_EQ(found, readme);
}

}  // namespace
