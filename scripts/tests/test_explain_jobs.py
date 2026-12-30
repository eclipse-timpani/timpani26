# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/explain_jobs.py: the Event/Job facts
and the throttle context the explain page reads from the step records.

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

import explain_jobs  # noqa: E402  (path set above)
import explain_view  # noqa: E402
import rec_schema  # noqa: E402

GOLDEN_DIR = os.path.join(REPO_DIR, "timpani-n", "tests", "explain",
                          "scenarios")
GOLDEN_NAMES = tuple(sorted(
    os.path.splitext(os.path.basename(p))[0]
    for p in glob.glob(os.path.join(GOLDEN_DIR, "*.golden"))))
Bar = explain_jobs.JobBar


def golden_steps(name):
    header = explain_view.model_header("0123abc", False, "f" * 40)
    with open(os.path.join(GOLDEN_DIR, name + ".golden"),
              encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    records = explain_view.validate_steps_file(lines, header)
    return explain_view.build_scenario(name, records).steps


def index_of(steps, t_us, op):
    return next(i for i, s in enumerate(steps)
                if s["t_us"] == t_us and s["input"] == op)


# ---------------------------------------------------------------- goldens

def test_the_thirteen_scenarios_of_the_readme_are_shipped():
    assert GOLDEN_NAMES == (
        "activation_tolerance", "arrival_during_job",
        "early_arrival_carryover", "late_promote",
        "mit_conforming_carryover", "mit_violation", "normal",
        "overrun_throttle", "tt_alone", "tt_late_promote",
        "tt_overrun_job_miss", "tt_preempts_job", "tt_rule4_window_passes")


# ---------------------------------------------------------------- intervals

def test_arrival_intervals_are_measured_between_posts_only():
    # Arrange
    steps = golden_steps("early_arrival_carryover")

    # Act
    intervals = explain_jobs.arrival_intervals(steps)

    # Assert: posts at 0, 8000 (violation) and 20000; None elsewhere
    posts = [(s["t_us"], gap) for s, gap in zip(steps, intervals)
             if s["input"] == "post"]
    assert posts == [(0, None), (8000, 8000), (20000, 12000)]
    assert all(gap is None for s, gap in zip(steps, intervals)
               if s["input"] != "post")


def test_wake_interval_of_an_activation_is_that_of_the_post_before_it():
    # Arrange
    steps = golden_steps("mit_conforming_carryover")

    # Act
    wakes = explain_jobs.wake_intervals(steps)

    # Assert
    on_activate = [(s["t_us"], gap) for s, gap in zip(steps, wakes)
                   if s["input"] == "activate"]
    assert on_activate == [(0, None), (15000, 15000), (33000, 18000)]


# ---------------------------------------------------------------- Job starts

@pytest.mark.parametrize("name,expected", [
    ("normal", {1: (100, "run_start"), 2: (20100, "run_start")}),
    ("late_promote", {1: (0, "run_start"), 2: (21300, "done")}),
    ("arrival_during_job", {1: (18500, "run_start"), 2: (20300, "done"),
                            3: (78300, "run_start"), 4: (80000, "post")}),
])
def test_a_job_starts_at_a_first_run_at_a_done_or_at_a_post(name, expected):
    # Arrange
    steps = golden_steps(name)

    # Act
    starts = explain_jobs.job_starts(steps)

    # Assert
    found = {job: (steps[i]["t_us"], steps[i]["input"])
             for job, i in starts.items()}
    assert found == expected


def test_started_jobs_names_the_job_only_on_its_start_step():
    # Arrange
    steps = golden_steps("arrival_during_job")

    # Act
    started = explain_jobs.started_jobs(steps)

    # Assert
    assert [(steps[i]["t_us"], job) for i, job in enumerate(started)
            if job is not None] == [(18500, 1), (20300, 2), (78300, 3),
                                    (80000, 4)]


# ---------------------------------------------------------------- Job bars

@pytest.mark.parametrize("name,expected", [
    ("normal", (Bar(1, 0, 5000, 100, 1600, False, None),
                Bar(2, 20000, 25000, 20100, 21800, False, None))),
    ("overrun_throttle", (Bar(1, 0, 5000, 0, 21000, True, 16000),)),
    ("late_promote", (Bar(1, 0, 5000, 0, 21300, True, 16300),
                      Bar(2, 4000, 9000, 21300, 22300, True, 13300))),
    ("arrival_during_job", (Bar(1, 0, 20000, 18500, 20300, True, 300),
                            Bar(2, 20000, 40000, 20300, 22100, False, None),
                            Bar(3, 60000, 80000, 78300, 80000, False, None),
                            Bar(4, 80000, 100000, 80000, 81300, False,
                                None))),
    ("mit_violation", (Bar(1, 0, 5000, 0, 2000, False, None),
                       Bar(2, 15000, 20000, 18000, 20000, False, None))),
])
def test_job_bars_run_from_event_arrival_to_done(name, expected):
    # Arrange
    steps = golden_steps(name)

    # Act
    bars = explain_jobs.job_bars(steps)

    # Assert
    assert bars == expected


def test_a_job_without_start_or_done_keeps_none_for_them():
    # Arrange: the first post only
    steps = golden_steps("overrun_throttle")[:1]

    # Act
    bars = explain_jobs.job_bars(steps)

    # Assert
    assert bars == (Bar(1, 0, 5000, None, None, False, None),)


@pytest.mark.parametrize("name,expected", [
    ("normal", (0, 0)),
    ("late_promote", (0, 1)),
    ("arrival_during_job", (0, 1, 0, 1)),
])
def test_job_rows_put_overlapping_and_touching_jobs_on_other_rows(name,
                                                                  expected):
    # Arrange
    bars = explain_jobs.job_bars(golden_steps(name))

    # Act
    rows = explain_jobs.job_rows(bars, open_end_us=10 ** 6)

    # Assert
    assert rows == expected


def test_job_rows_treat_a_job_that_never_ends_as_open_to_the_given_end():
    # Arrange
    bars = (Bar(1, 0, 5000, 0, None, False, None),
            Bar(2, 9000, 14000, None, None, False, None))

    # Act / Assert
    assert explain_jobs.job_rows(bars, open_end_us=8000) == (0, 0)
    assert explain_jobs.job_rows(bars, open_end_us=9000) == (0, 1)


# ---------------------------------------------------------------- throttles

@pytest.mark.parametrize("name,t_us,expected", [
    ("overrun_throttle", 2000, "run_end"),
    ("late_promote", 2000, "run_end"),
    ("arrival_during_job", 20500, "run_end"),
    ("arrival_during_job", 80300, "run_end"),
    ("mit_violation", 15000, "activate"),
    ("mit_conforming_carryover", 33000, "activate"),
])
def test_throttle_after_names_the_scheduler_input_before_the_throttle(
        name, t_us, expected):
    # Arrange
    steps = golden_steps(name)
    index = next(i for i, s in enumerate(steps) if s["t_us"] == t_us
                 and s["rule"] == "R2_throttle_enter")

    # Act
    cause = explain_jobs.throttle_after(steps, index)

    # Assert
    assert cause == expected


def test_throttle_after_skips_event_job_steps_in_between():
    # Arrange: a post between run_end and the throttling enqueue
    steps = golden_steps("overrun_throttle")
    enter = index_of(steps, 2000, "enqueue")
    post = {**steps[0], "t_us": 2000, "step_job": 2,
            "abs_deadline_us": 7000}
    moved = steps[:enter] + (post,) + steps[enter:]

    # Act / Assert
    assert explain_jobs.throttle_after(moved, enter + 1) == "run_end"


def test_throttle_after_is_none_on_every_other_rule():
    # Arrange
    steps = golden_steps("late_promote")

    # Act
    causes = [explain_jobs.throttle_after(steps, i)
              for i in range(len(steps))]

    # Assert
    assert [c for c, s in zip(causes, steps)
            if s["rule"] != "R2_throttle_enter"] == [None] * (len(steps) - 1)


def test_throttle_cause_is_read_from_the_bpf_needs_enq_last_flag():
    # Arrange: the run_end throttle of overrun_throttle without its flag
    # (explain_sequence refuses such a record set; the flag is the source)
    steps = golden_steps("overrun_throttle")
    enter = index_of(steps, 2000, "enqueue")
    unflagged = {**steps[enter], "flags": ["THROTTLED", "bpf_budget_exceed"]}
    changed = steps[:enter] + (unflagged,) + steps[enter + 1:]

    # Act
    cause = explain_jobs.throttle_after(changed, enter)

    # Assert
    assert cause == "activate"


@pytest.mark.parametrize("name", GOLDEN_NAMES)
def test_derived_throttle_cause_agrees_with_the_bpf_needs_enq_last_flag(name):
    # Arrange
    steps = golden_steps(name)

    # Act
    pairs = [(explain_jobs.throttle_after(steps, i),
              rec_schema.FLAG_NEEDS_ENQ_LAST in s["flags"])
             for i, s in enumerate(steps)
             if s["rule"] == "R2_throttle_enter"]

    # Assert
    assert all((cause == "run_end") == flagged for cause, flagged in pairs)


# ---------------------------------------------------------------- contexts

def test_contexts_carry_the_window_end_of_the_step_before():
    # Arrange
    steps = golden_steps("activation_tolerance")

    # Act
    ctxs = explain_jobs.contexts(steps)

    # Assert
    on_activate = [(s["t_us"], c.prev_window_end_us)
                   for s, c in zip(steps, ctxs) if s["input"] == "activate"]
    assert on_activate == [(40, None), (20000, 20040), (40051, 40000),
                           (60000, 60051), (80050, 60051),
                           (100000, 100050)]


@pytest.mark.parametrize("name", GOLDEN_NAMES)
def test_analysis_does_not_modify_the_steps(name):
    # Arrange
    steps = golden_steps(name)
    before = copy.deepcopy(steps)

    # Act
    explain_jobs.contexts(steps)
    explain_jobs.job_bars(steps)

    # Assert
    assert steps == before


# ---------------------------------------------------------------- times

@pytest.mark.parametrize("name,t_us,expected", [
    ("overrun_throttle", 20000, 2000),
    ("late_promote", 20300, 2000),
    ("arrival_during_job", 20500, 20500),
    ("arrival_during_job", 80300, 80300),
    ("mit_violation", 18000, 15000),
])
def test_contexts_name_where_the_throttle_episode_of_a_promotion_began(
        name, t_us, expected):
    # Arrange
    steps = golden_steps(name)
    index = next(i for i, s in enumerate(steps)
                 if s["t_us"] == t_us and s["rule"] == "R3_refill")

    # Act
    ctx = explain_jobs.contexts(steps)[index]

    # Assert
    assert ctx.throttle_start_us == expected


@pytest.mark.parametrize("t_us,op,expected", [
    (20300, "done", 18500),
    (80000, "post", 78300),
    (80000, "done", 78300),
    (20500, "run_end", None),
    (60000, "post", None),
])
def test_contexts_carry_the_run_start_of_the_run_in_progress(t_us, op,
                                                             expected):
    # Arrange
    steps = golden_steps("arrival_during_job")
    index = index_of(steps, t_us, op)

    # Act
    ctx = explain_jobs.contexts(steps)[index]

    # Assert
    assert ctx.run_start_us == expected


@pytest.mark.parametrize("name,t_us,expected", [
    ("arrival_during_job", 18500, 0),
    ("arrival_during_job", 78300, 60000),
    ("normal", 100, 0),
    ("activation_tolerance", 40051, 40051),
])
def test_contexts_carry_the_activation_time_on_a_first_run(name, t_us,
                                                           expected):
    # Arrange
    steps = golden_steps(name)
    index = index_of(steps, t_us, "run_start")

    # Act
    ctx = explain_jobs.contexts(steps)[index]

    # Assert
    assert ctx.activation_us == expected


def test_activation_time_is_none_on_a_resumed_run():
    # Arrange
    steps = golden_steps("normal")
    index = index_of(steps, 21000, "run_start")

    # Act
    ctx = explain_jobs.contexts(steps)[index]

    # Assert
    assert ctx.activation_us is None
