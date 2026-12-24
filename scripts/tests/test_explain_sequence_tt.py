# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for the TT checks across the step records of one scenario
(scripts/target-verify/explain_sequence.py and explain_sequence_tt.py;
timpani-n/tests/explain/README.md, "TT layer", "TT release times").

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import copy
import os
import sys

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_DIR = os.path.dirname(SCRIPTS_DIR)
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import explain_sequence  # noqa: E402  (path set above)
import explain_view  # noqa: E402
import rec_schema  # noqa: E402

GOLDEN_DIR = os.path.join(REPO_DIR, "timpani-n", "tests", "explain",
                          "scenarios")
HEADER = explain_view.model_header("0123abc", False, "f" * 40)
TT_NAMES = ("tt_alone", "tt_late_promote", "tt_overrun_job_miss",
            "tt_preempts_job", "tt_rule4_window_passes")


def golden_records(name):
    with open(os.path.join(GOLDEN_DIR, name + ".golden"),
              encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    return explain_view.validate_steps_file(lines, HEADER)


def golden(name):
    """(steps, CBS contract, TT contract) of a golden."""
    records = golden_records(name)
    steps = tuple(r for r in records if r["kind"] == "step")
    contracts = [r for r in records if r["kind"] == "contract"]
    return steps, contracts[0], (contracts[1] if len(contracts) > 1
                                 else None)


def index_of(steps, t_us, op):
    return next(i for i, s in enumerate(steps)
                if s["t_us"] == t_us and s["input"] == op)


def replaced(steps, index, **changes):
    return steps[:index] + ({**steps[index], **changes},) + steps[index + 1:]


def problem_of(name, change):
    steps, _, tt = golden(name)
    return explain_sequence.sequence_error(change(steps), tt)


# ---------------------------------------------------------------- goldens

@pytest.mark.parametrize("name", TT_NAMES)
def test_every_tt_golden_passes_with_its_tt_contract(name):
    # Arrange
    steps, _, tt = golden(name)

    # Act
    problem = explain_sequence.sequence_error(steps, tt)

    # Assert
    assert tt is not None and tt["class"] == "tt"
    assert problem is None


@pytest.mark.parametrize("name", TT_NAMES)
def test_contracts_of_every_tt_golden_agree(name):
    # Arrange
    _, cbs, tt = golden(name)

    # Act
    problem = explain_sequence.contracts_error(cbs, tt)

    # Assert
    assert problem is None


def test_tt_sequence_check_does_not_modify_its_input():
    # Arrange
    steps, _, tt = golden("tt_alone")
    before = (copy.deepcopy(steps), copy.deepcopy(tt))

    # Act
    explain_sequence.sequence_error(steps, tt)

    # Assert
    assert (steps, tt) == before


# ---------------------------------------------------------------- B_tt

@pytest.mark.parametrize("deadline,period,wcet,expected", [
    (5000, 10000, 2000, 2000), (15000, 10000, 2000, 4000),
    (6000, 10000, 4000, 4000), (25000, 10000, 2000, 6000),
    (11000, 10000, 2000, 3000), (1000, 10000, 2000, 1000),
])
def test_tt_blocking_is_whole_periods_plus_the_part_of_one_slot(
        deadline, period, wcet, expected):
    # Arrange / Act
    blocking = explain_sequence.tt_blocking_us(deadline, period, wcet)

    # Assert
    assert blocking == expected


def test_rejects_a_tt_contract_whose_blocking_term_is_wrong():
    # Arrange
    _, cbs, tt = golden("tt_preempts_job")

    # Act
    problem = explain_sequence.contracts_error(
        cbs, {**tt, "derived_tt_blocking_us": 1999})

    # Assert
    assert "derived_tt_blocking_us 1999" in problem
    assert "2000" in problem


# ---------------------------------------------------------------- layer

def test_rejects_a_tt_input_without_a_tt_contract():
    # Arrange
    steps, _, _ = golden("tt_alone")

    # Act
    problem = explain_sequence.sequence_error(steps, None)

    # Assert
    assert "tt_release" in problem and "TT contract" in problem


def test_rejects_a_tt_contract_without_a_tt_release():
    # Arrange
    steps, _, _ = golden("normal")
    _, _, tt = golden("tt_alone")

    # Act
    problem = explain_sequence.sequence_error(steps, tt)

    # Assert
    assert "tt_release" in problem


def test_rejects_tt_active_that_changes_without_a_tt_input():
    # Arrange: tt_active 0 on the TT run of the release at 10000 us
    def change(steps):
        return replaced(steps, index_of(steps, 10000, "tt_run_start"),
                        tt_active=0, flags=[])

    # Act
    problem = problem_of("tt_preempts_job", change)

    # Assert
    assert "tt_active" in problem


def test_rejects_a_tt_sleep_without_a_tt_run():
    # Arrange
    def change(steps):
        drop = index_of(steps, 10000, "tt_run_start")
        return steps[:drop] + steps[drop + 1:]

    # Act
    problem = problem_of("tt_alone", change)

    # Assert
    assert "tt_sleep" in problem and "tt_run_start" in problem


def test_rejects_a_tt_release_away_from_its_period():
    # Arrange: the third release moved from 20000 to 21000 us
    def change(steps):
        index = index_of(steps, 20000, "tt_release")
        return replaced(steps, index, t_us=21000, tt_abs_deadline_us=26000)

    # Act
    problem = problem_of("tt_alone", change)

    # Assert
    assert "20000" in problem and "tt_release" in problem


def test_rejects_a_scenario_step_after_a_missing_release():
    # Arrange: the release at 30000 us and its run are left out, so the
    # post at 30500 us comes after a release the file does not show
    def change(steps):
        return tuple(s for s in steps if not (
            s["t_us"] in (30000, 32000) and s["input"].startswith("tt_")))

    # Act
    problem = problem_of("tt_preempts_job", change)

    # Assert
    assert "tt_release at 30000 is missing" in problem


def test_rejects_a_tt_deadline_that_is_not_the_release_plus_d():
    # Arrange
    def change(steps):
        return replaced(steps, index_of(steps, 10000, "tt_run_start"),
                        tt_abs_deadline_us=14000)

    # Act
    problem = problem_of("tt_alone", change)

    # Assert
    assert "tt_abs_deadline_us 14000" in problem and "15000" in problem


# ---------------------------------------------------------------- tt_sleep

@pytest.mark.parametrize("t_us,changes,needle", [
    (13000, {"flags": []}, "derived_tt_slot_overrun"),
    (1500, {"flags": ["derived_tt_slot_overrun"]}, "derived_tt_slot_overrun"),
    (36000, {"tt_dmiss_count": 3}, "tt_dmiss_count"),
    (25500, {"tt_dmiss_count": 2}, "tt_dmiss_count"),
    (36000, {"flags": ["bpf_tt_dmiss", "derived_tt_slot_overrun"]},
     "node_tt_dmiss_reported"),
    (45200, {"flags": ["bpf_tt_dmiss", "node_tt_dmiss_reported",
                       "derived_tt_slot_overrun"]},
     "node_tt_dmiss_reported"),
])
def test_rejects_a_tt_sleep_whose_slot_count_or_report_is_wrong(t_us,
                                                                changes,
                                                                needle):
    # Arrange
    def change(steps):
        return replaced(steps, index_of(steps, t_us, "tt_sleep"), **changes)

    # Act
    problem = problem_of("tt_alone", change)

    # Assert
    assert needle in problem


def test_no_report_while_max_dmiss_is_zero():
    # Arrange: tt_alone with max_dmiss 0 (no limit configured)
    steps, _, tt = golden("tt_alone")

    # Act
    problem = explain_sequence.sequence_error(steps, {**tt, "max_dmiss": 0})

    # Assert
    assert rec_schema.FLAG_TT_REPORTED in problem


# ---------------------------------------------------------------- CBS side

def test_rejects_a_missing_hold_flag_while_the_cbs_task_waits_for_tt():
    # Arrange
    def change(steps):
        return replaced(steps, index_of(steps, 10000, "enqueue"), flags=[])

    # Act
    problem = problem_of("tt_preempts_job", change)

    # Assert
    assert rec_schema.FLAG_TT_HOLDS in problem


def test_rejects_a_hold_flag_while_the_cbs_task_is_asleep():
    # Arrange: the post at 30500 us finds the worker asleep
    def change(steps):
        return replaced(steps, index_of(steps, 30500, "post"),
                        flags=[rec_schema.FLAG_TT_HOLDS])

    # Act
    problem = problem_of("tt_preempts_job", change)

    # Assert
    assert rec_schema.FLAG_TT_HOLDS in problem


def test_a_throttle_after_a_tt_preemption_needs_no_enq_last():
    # Arrange: the throttle at 10000 us with the ENQ_LAST flag added
    def change(steps):
        index = index_of(steps, 10000, "enqueue")
        flags = ["THROTTLED", "bpf_budget_exceed", "bpf_needs_enq_last",
                 "bpf_tt_holds_dispatch"]
        return replaced(steps, index, flags=flags)

    # Act
    problem = problem_of("tt_late_promote", change)

    # Assert
    assert "bpf_needs_enq_last" in problem


def stopped_then_released(enqueue_flags):
    """tt_late_promote with the run ended (budget used up, no preemption)
    just before the release at 10000 us; the enqueue follows the release."""
    def change(steps):
        release = index_of(steps, 10000, "tt_release")
        run_end = {**steps[release + 1], "tt_active": 0, "flags": [],
                   "tt_abs_deadline_us": None}
        moved = {**steps[release], "remaining_us": 0}
        enqueue = {**steps[release + 2], "flags": enqueue_flags}
        return (steps[:release] + (run_end, moved, enqueue)
                + steps[release + 3:])
    return change


def test_a_throttle_after_a_stop_needs_no_enq_last_once_tt_is_released():
    # Arrange: stopped, then tt_release, then R2_throttle_enter with the
    # ENQ_LAST flag: the TT task is on the CPU, so enqueue is called
    change = stopped_then_released(
        ["THROTTLED", "bpf_budget_exceed", "bpf_needs_enq_last",
         "bpf_tt_holds_dispatch"])

    # Act
    problem = problem_of("tt_late_promote", change)

    # Assert
    assert "bpf_needs_enq_last" in problem
    assert "tt_active 1" in problem


def test_a_throttle_after_a_stop_and_a_release_passes_without_enq_last():
    # Arrange
    change = stopped_then_released(
        ["THROTTLED", "bpf_budget_exceed", "bpf_tt_holds_dispatch"])

    # Act
    problem = problem_of("tt_late_promote", change)

    # Assert
    assert problem is None


@pytest.mark.parametrize("name,t_us,wrong", [
    ("tt_preempts_job", 9000, 2000),     # capped at the release 10000
    ("tt_rule4_window_passes", 14000, 1000),   # remaining 500
    ("normal", 100, 1999),               # no TT: the remaining budget
])
def test_rejects_a_slice_that_is_not_the_restated_slice(name, t_us, wrong):
    # Arrange
    def change(steps):
        return replaced(steps, index_of(steps, t_us, "run_start"),
                        slice_us=wrong)

    # Act
    problem = problem_of(name, change)

    # Assert
    assert "slice_us" in problem
