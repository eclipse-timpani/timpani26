# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/explain_sequence.py: the checks over
the whole list of step records of one scenario (each record alone is
checked by rec_schema.py).

The steps come from the hand-written golden files of
timpani-n/tests/explain/scenarios (README.md there is the format).

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import copy
import glob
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
GOLDEN_NAMES = tuple(sorted(
    os.path.splitext(os.path.basename(p))[0]
    for p in glob.glob(os.path.join(GOLDEN_DIR, "*.golden"))))
HEADER = explain_view.model_header("0123abc", False, "f" * 40)


def golden_lines(name):
    with open(os.path.join(GOLDEN_DIR, name + ".golden"),
              encoding="utf-8") as handle:
        return handle.read().splitlines()


def golden_records(name):
    return explain_view.validate_steps_file(golden_lines(name), HEADER)


def golden_steps(name):
    return tuple(r for r in golden_records(name) if r["kind"] == "step")


def golden_tt(name):
    """The TT contract of a golden, or None."""
    return next((r for r in golden_records(name)[2:]
                 if r["kind"] == "contract"), None)


def index_of(steps, t_us, op):
    return next(i for i, s in enumerate(steps)
                if s["t_us"] == t_us and s["input"] == op)


def replaced(steps, index, **changes):
    return steps[:index] + ({**steps[index], **changes},) + steps[index + 1:]


def removed(steps, keep):
    return tuple(s for s in steps if keep(s))


# ---------------------------------------------------------------- goldens

@pytest.mark.parametrize("name", GOLDEN_NAMES)
def test_every_golden_passes_the_sequence_checks(name):
    # Arrange
    steps = golden_steps(name)

    # Act
    problem = explain_sequence.sequence_error(steps, golden_tt(name))

    # Assert
    assert problem is None


@pytest.mark.parametrize("name", GOLDEN_NAMES)
def test_sequence_check_does_not_modify_the_steps(name):
    # Arrange
    steps = golden_steps(name)
    before = copy.deepcopy(steps)

    # Act
    explain_sequence.sequence_error(steps, golden_tt(name))

    # Assert
    assert steps == before


# ---------------------------------------------------------------- Jobs

def test_rejects_steps_whose_jobs_were_never_posted():
    # Arrange: every post of overrun_throttle removed
    steps = removed(golden_steps("overrun_throttle"),
                    lambda s: s["input"] != "post")

    # Act
    problem = explain_sequence.sequence_error(steps)

    # Assert
    assert problem is not None
    assert "Job 1" in problem and "not posted" in problem


def test_rejects_a_job_field_naming_a_job_never_posted():
    # Arrange
    steps = golden_steps("overrun_throttle")
    steps = replaced(steps, index_of(steps, 2000, "run_end"), job=9)

    # Act
    problem = explain_sequence.sequence_error(steps)

    # Assert
    assert problem.startswith("step 5:")
    assert "Job 9" in problem


def test_rejects_posts_out_of_job_order():
    # Arrange: the post of Job 2 claims to create Job 3
    steps = golden_steps("normal")
    steps = replaced(steps, index_of(steps, 20000, "post"), step_job=3)

    # Act
    problem = explain_sequence.sequence_error(steps)

    # Assert
    assert "post creates Job 2" in problem


def test_rejects_an_absolute_deadline_that_differs_from_the_post():
    # Arrange
    steps = golden_steps("normal")
    steps = replaced(steps, index_of(steps, 1600, "done"),
                     abs_deadline_us=4000)

    # Act
    problem = explain_sequence.sequence_error(steps)

    # Assert
    assert "abs_deadline_us 4000" in problem
    assert "5000" in problem


def test_rejects_a_deadline_step_away_from_the_deadline():
    # Arrange
    steps = golden_steps("overrun_throttle")
    steps = replaced(steps, index_of(steps, 5000, "deadline"), t_us=5007)

    # Act
    problem = explain_sequence.sequence_error(steps)

    # Assert
    assert "deadline step" in problem and "5007" in problem


def test_rejects_a_second_deadline_step_of_one_job():
    # Arrange
    steps = golden_steps("overrun_throttle")
    miss = index_of(steps, 5000, "deadline")
    steps = steps[:miss + 1] + (steps[miss],) + steps[miss + 1:]

    # Act
    problem = explain_sequence.sequence_error(steps)

    # Assert
    assert "second deadline step of Job 1" in problem


def test_rejects_a_deadline_step_after_the_done():
    # Arrange: Job 1 of normal is done at 1600; a miss at 5000 is wrong
    steps = golden_steps("normal")
    miss = {**steps[index_of(steps, 1600, "done")], "t_us": 5000,
            "input": "deadline", "origin": "tool", "rule": "E_deadline_miss",
            "flags": ["derived_deadline_miss"], "job_late_us": None}
    at = index_of(steps, 1600, "sleep") + 1
    steps = steps[:at] + (miss,) + steps[at:]

    # Act
    problem = explain_sequence.sequence_error(steps)

    # Assert
    assert "Job 1 is already done" in problem


def test_rejects_a_second_done_of_one_job():
    # Arrange
    steps = golden_steps("normal")
    done = index_of(steps, 1600, "done")
    steps = steps[:done + 1] + (steps[done],) + steps[done + 1:]

    # Act
    problem = explain_sequence.sequence_error(steps)

    # Assert
    assert "Job 1 is already done" in problem


def test_rejects_a_done_of_a_job_that_was_not_in_progress():
    # Arrange: the step before the done says no Job is in progress
    steps = golden_steps("normal")
    start = index_of(steps, 100, "run_start")
    steps = replaced(steps, start, job=None)

    # Act
    problem = explain_sequence.sequence_error(steps)

    # Assert
    assert "not in progress" in problem


# ---------------------------------------------------------------- ENQ_LAST

def test_rejects_enq_last_flag_missing_after_a_run_end():
    # Arrange
    steps = golden_steps("overrun_throttle")
    enter = index_of(steps, 2000, "enqueue")
    steps = replaced(steps, enter, flags=["THROTTLED", "bpf_budget_exceed"])

    # Act
    problem = explain_sequence.sequence_error(steps)

    # Assert
    assert rec_schema.FLAG_NEEDS_ENQ_LAST in problem
    assert "run_end" in problem


def test_rejects_enq_last_flag_on_a_throttle_at_wake_up():
    # Arrange
    steps = golden_steps("mit_violation")
    enter = index_of(steps, 15000, "enqueue")
    flags = steps[enter]["flags"] + [rec_schema.FLAG_NEEDS_ENQ_LAST]
    steps = replaced(steps, enter, flags=flags)

    # Act
    problem = explain_sequence.sequence_error(steps)

    # Assert
    assert rec_schema.FLAG_NEEDS_ENQ_LAST in problem


# ---------------------------------------------------------------- viewer

def test_viewer_refuses_a_contradictory_record_set():
    # Arrange: the post lines removed from a golden
    lines = [line for line in golden_lines("overrun_throttle")
             if '"input":"post"' not in line]
    records = explain_view.validate_steps_file(lines, HEADER)

    # Act / Assert
    with pytest.raises(ValueError, match="not posted"):
        explain_view.build_scenario("overrun_throttle", records)
