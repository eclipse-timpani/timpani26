// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

/* Explain mode, scenario runner: MODEL, NOT A MEASUREMENT.
 *
 * Runs a whole .scn file given as lines, in three passes: parse every line
 * (with the position rules of the contract and tt lines), run the
 * whole-file TT checks (README "TT release times"), then apply each input
 * through explain_engine.h, inserting the generated deadline steps (after
 * every input with t_us <= t_dl, before the first input with t_us > t_dl)
 * and checking at the end that every Job is done. On the first error
 * nothing is returned but the 1-based line number and a message.
 */

#pragma once

#include <cstddef>
#include <optional>
#include <string>
#include <vector>

#include "explain_format.h"

namespace explain {

/* Applied steps of a whole file (contract lines not included). */
struct ScenarioRun {
    int exit_code = EXIT_INTERNAL;
    std::optional<Contract> contract;
    std::optional<TtContract> tt_contract;
    std::vector<Step> steps; /* empty on an error */
    std::size_t error_line = 0;
    std::string error;
};

/* Output lines of a whole file (contract line first, then the TT one). */
struct ScenarioResult {
    int exit_code = EXIT_INTERNAL;
    std::vector<std::string> lines; /* empty on an error */
    std::size_t error_line = 0;
    std::string error;
};

namespace detail {

struct NumberedInput {
    std::size_t line = 0;
    Input input;
};

/* Result of the parse pass. */
struct ParsedScenario {
    std::optional<Contract> contract;
    std::optional<TtContract> tt;
    std::size_t tt_line = 0;
    std::vector<NumberedInput> inputs;
};

/* Progress of the apply pass. Each accepted input yields a new value. */
struct ScenarioProgress {
    ModelState state;
    std::optional<__u64> last_t_us;
    std::vector<Step> steps;
    std::vector<std::size_t> post_lines; /* index = Job number - 1 */
};

inline ScenarioRun scenario_error(int exit_code, std::size_t line,
                                  const std::string& message)
{
    ScenarioRun run;
    run.exit_code = exit_code;
    run.error_line = line;
    run.error = message;
    return run;
}

inline ScenarioRun line_error(std::size_t line, const std::string& message)
{
    return scenario_error(EXIT_SCENARIO, line, message);
}

/* Position rules of the tt line (README "Scenario file format"). */
inline std::optional<ScenarioRun> accept_tt(const ParsedScenario& parsed,
                                            const TtContract& tt,
                                            std::size_t line,
                                            ParsedScenario* next)
{
    if (!parsed.contract)
        return line_error(line, "tt line before the contract line");
    if (!parsed.inputs.empty())
        return line_error(line,
                          "tt line after an input: it must follow the "
                          "contract line");
    if (parsed.tt)
        return line_error(line, "a second tt line: the model has one TT task");
    *next = parsed;
    next->tt = tt;
    next->tt_line = line;
    return std::nullopt;
}

inline std::optional<ScenarioRun> accept_parsed(const ParsedScenario& parsed,
                                                const ParsedLine& item,
                                                std::size_t line,
                                                ParsedScenario* next)
{
    *next = parsed;
    if (item.kind == LineKind::Contract) {
        if (parsed.contract) return line_error(line, "second contract line");
        next->contract = item.contract;
    } else if (item.kind == LineKind::Tt) {
        return accept_tt(parsed, item.tt, line, next);
    } else if (item.kind == LineKind::Input) {
        if (!parsed.contract)
            return line_error(line, "input before the contract line");
        next->inputs.push_back(NumberedInput{line, item.input});
    }
    return std::nullopt;
}

/* Pass 1: every line parsed; no input applied. */
inline std::optional<ScenarioRun> parse_scenario(
    const std::vector<std::string>& lines, ParsedScenario* parsed)
{
    ParsedScenario progress;
    for (std::size_t i = 0; i < lines.size(); ++i) {
        const ParseResult item = parse_line(lines[i]);
        if (!item.ok) return line_error(i + 1, item.error);
        ParsedScenario next;
        const std::optional<ScenarioRun> error =
            accept_parsed(progress, item.line, i + 1, &next);
        if (error) return error;
        progress = next;
    }
    const std::size_t last_line = lines.empty() ? 1 : lines.size();
    if (!progress.contract) return line_error(last_line, "no contract line");
    if (progress.inputs.empty()) return line_error(last_line, "no inputs");
    *parsed = progress;
    return std::nullopt;
}

inline std::optional<NumberedInput> first_release(const ParsedScenario& p)
{
    for (const NumberedInput& item : p.inputs) {
        if (item.input.op == Op::TtRelease) return item;
    }
    return std::nullopt;
}

/* Pass 2: the whole-file TT checks, before the first input is applied. */
inline std::optional<ScenarioRun> check_tt_file(const ParsedScenario& p)
{
    if (!p.tt) return std::nullopt;
    const std::optional<NumberedInput> release = first_release(p);
    if (!release)
        return line_error(p.tt_line,
                          "tt line without a tt_release: the "
                          "model needs the first release time");
    const std::string error = first_release_error(
        *p.tt, p.inputs.front().input.t_us, release->input.t_us);
    if (!error.empty()) return line_error(release->line, error);
    return std::nullopt;
}

inline ModelState scenario_initial_state(const ParsedScenario& p)
{
    if (!p.tt) return initial_state(*p.contract);
    return initial_state(*p.contract, *p.tt, first_release(p)->input.t_us);
}

/* Deadline steps due before an input at `t_us` (t_dl < t_us), in Job order;
 * returns the progress with them appended. */
inline ScenarioProgress with_deadline_steps(const ScenarioProgress& progress,
                                            __u64 t_us)
{
    ScenarioProgress next = progress;
    for (const JobNo number : misses_before(progress.state.jobs, t_us)) {
        const Step step = deadline_step(next.state, number);
        next.state = step.state;
        next.steps.push_back(step);
    }
    return next;
}

inline std::optional<ScenarioRun> accept_input(const ScenarioProgress& progress,
                                               const Contract& contract,
                                               const NumberedInput& item,
                                               ScenarioProgress* next)
{
    const Input& input = item.input;
    if (progress.last_t_us && input.t_us < *progress.last_t_us)
        return line_error(item.line,
                          "t_us " + std::to_string(input.t_us) +
                              " is earlier than the previous input (" +
                              std::to_string(*progress.last_t_us) + ")");
    const ScenarioProgress due = with_deadline_steps(progress, input.t_us);
    const ApplyResult applied = apply_input(due.state, contract, input);
    if (applied.status != ApplyStatus::Ok)
        return scenario_error(exit_code_for(applied.status), item.line,
                              applied.error);
    *next = due;
    next->state = applied.step.state;
    next->last_t_us = input.t_us;
    next->steps.push_back(applied.step);
    if (input.op == Op::Post) next->post_lines.push_back(item.line);
    return std::nullopt;
}

/* End-of-file check: every Job done. */
inline std::optional<ScenarioRun> check_end(const ScenarioProgress& progress)
{
    const std::optional<JobNo> open = first_not_done(progress.state.jobs);
    if (open)
        return line_error(progress.post_lines.at(*open - 1),
                          "Job " + std::to_string(*open) +
                              " is not done at the end of the scenario");
    return std::nullopt;
}

/* Pass 3: apply every input, then the end-of-file check. */
inline std::optional<ScenarioRun> apply_scenario(const ParsedScenario& p,
                                                 ScenarioProgress* done)
{
    ScenarioProgress progress;
    progress.state = scenario_initial_state(p);
    for (const NumberedInput& item : p.inputs) {
        ScenarioProgress next;
        const std::optional<ScenarioRun> error =
            accept_input(progress, *p.contract, item, &next);
        if (error) return error;
        progress = next;
    }
    const std::optional<ScenarioRun> end_error = check_end(progress);
    if (end_error) return end_error;
    *done = progress;
    return std::nullopt;
}

}  // namespace detail

/* Runs a whole .scn file given as lines and returns the applied steps. */
inline ScenarioRun run_scenario_steps(const std::vector<std::string>& lines)
{
    detail::ParsedScenario parsed;
    std::optional<ScenarioRun> error = detail::parse_scenario(lines, &parsed);
    if (!error) error = detail::check_tt_file(parsed);
    detail::ScenarioProgress progress;
    if (!error) error = detail::apply_scenario(parsed, &progress);
    if (error) return *error;

    ScenarioRun run;
    run.exit_code = EXIT_OK;
    run.contract = parsed.contract;
    run.tt_contract = parsed.tt;
    run.steps = progress.steps;
    return run;
}

/* Runs a whole .scn file given as lines and returns the output lines. */
inline ScenarioResult run_scenario(const std::vector<std::string>& lines)
{
    const ScenarioRun run = run_scenario_steps(lines);
    ScenarioResult result;
    result.exit_code = run.exit_code;
    result.error_line = run.error_line;
    result.error = run.error;
    if (run.exit_code != EXIT_OK) return result;
    result.lines.push_back(format_contract(*run.contract));
    if (run.tt_contract)
        result.lines.push_back(
            format_tt_contract(*run.tt_contract, run.contract->deadline_us));
    for (const Step& step : run.steps)
        result.lines.push_back(format_step(step));
    return result;
}

}  // namespace explain
