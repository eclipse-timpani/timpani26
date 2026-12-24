# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/explain_caption.py: one caption per
step of the hand-written golden files, with the numbers of that step.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import glob
import os
import re
import sys

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_DIR = os.path.dirname(SCRIPTS_DIR)
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import explain_caption  # noqa: E402  (path set above)
import explain_jobs  # noqa: E402
import explain_view  # noqa: E402

GOLDEN_DIR = os.path.join(REPO_DIR, "timpani-n", "tests", "explain",
                          "scenarios")
GOLDEN_NAMES = tuple(sorted(
    os.path.splitext(os.path.basename(p))[0]
    for p in glob.glob(os.path.join(GOLDEN_DIR, "*.golden"))))
LANGS = ("en", "ko")


def golden(name):
    header = explain_view.model_header("0123abc", False, "f" * 40)
    with open(os.path.join(GOLDEN_DIR, name + ".golden"),
              encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    return explain_view.build_scenario(
        name, explain_view.validate_steps_file(lines, header))


def caption_at(name, t_us, op, lang="en"):
    """The caption of the first step of name at t_us with input op."""
    scenario = golden(name)
    steps = scenario.steps
    index = next(i for i, s in enumerate(steps)
                 if s["t_us"] == t_us and s["input"] == op)
    ctx = explain_jobs.contexts(steps)[index]
    return explain_caption.caption(steps[index], ctx,
                                   scenario.contract["mit_us"], lang)


def all_captions(name, lang="en"):
    scenario = golden(name)
    return [explain_caption.caption(s, ctx, scenario.contract["mit_us"],
                                    lang)
            for s, ctx in zip(scenario.steps,
                              explain_jobs.contexts(scenario.steps))]


# ---------------------------------------------------------------- coverage

@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("name", GOLDEN_NAMES)
def test_every_golden_step_has_a_caption_of_its_rule(name, lang):
    # Arrange / Act
    texts = all_captions(name, lang)

    # Assert
    assert all("no caption" not in t and "설명이 이 뷰어에 없다" not in t
               for t in texts)
    assert all(t.endswith(".") for t in texts)


@pytest.mark.parametrize("name", GOLDEN_NAMES)
def test_english_captions_never_call_an_execution_interval_a_job(name):
    # Arrange / Act
    texts = all_captions(name)

    # Assert: "job" in lower case would be the identifier meaning
    assert [t for t in texts if re.search(r"\bjob\b", t)] == []


def test_caption_of_an_unknown_rule_says_so():
    # Arrange
    step = {**golden("normal").steps[0], "rule": "R9_new"}

    # Act / Assert
    assert "R9_new has no caption" in explain_caption.caption(step)


# ---------------------------------------------------------------- activation

@pytest.mark.parametrize("t_us,needles", [
    (40, ["execution interval 1, with no window yet,",
          "refilled to 2000 us", "runs to 20040 us"]),
    (20000, ["40 us before the end of the open window (20040 us), not more "
             "than CBS_ACT_TOL_US", "runs to 40000 us"]),
    (40051, ["at or after the end of the previous window (40000 us)"]),
    (100000, ["50 us before the end of the open window (100050 us), not "
              "more than CBS_ACT_TOL_US", "runs to 120000 us"]),
])
def test_refill_caption_gives_the_time_against_the_window_end(t_us, needles):
    # Arrange / Act
    text = caption_at("activation_tolerance", t_us, "activate")

    # Assert
    for needle in needles:
        assert needle in text


def test_carryover_caption_51_us_before_the_end_keeps_the_leftover():
    # Arrange / Act
    text = caption_at("activation_tolerance", 60000, "activate")

    # Assert
    assert ("execution interval 4, 51 us before the end of the open window "
            "(60051 us), more than CBS_ACT_TOL_US" in text)
    assert "the task runs on the 1000 us that are left" in text
    assert ("arrived 20000 us after the previous one, not less than the MIT "
            "of 20000 us" in text)


def test_carryover_caption_without_budget_says_it_waits_for_a_promotion():
    # Arrange / Act
    text = caption_at("mit_conforming_carryover", 33000, "activate")

    # Assert
    assert ("no budget is left, so it will be throttled at enqueue until a "
            "promotion at or after the window end (36000 us)" in text)
    assert "18000 us after the previous one, not less than the MIT of " \
        "18000 us" in text


def test_carryover_after_a_violation_does_not_claim_the_mit_was_kept():
    # Arrange / Act
    text = caption_at("mit_violation", 15000, "activate")

    # Assert
    assert "not less than the MIT" not in text


# ---------------------------------------------------------------- throttle

def test_throttle_after_a_run_end_carries_budget_exceed_and_enq_last_note():
    # Arrange / Act
    text = caption_at("overrun_throttle", 2000, "enqueue")

    # Assert
    assert "next promotion scan at or after the window end (20000 us)" in text
    assert "emits the BUDGET_EXCEED fault at this point, once per episode" \
        in text
    assert ("Alone on its CPU this throttle needs TIMPANI_SCX_ENQ_LAST=1 "
            "(not verified on a target)" in text)
    assert "at wake-up" not in text


def test_throttle_at_wake_up_carries_budget_exceed_but_no_enq_last_note():
    # Arrange / Act
    text = caption_at("mit_violation", 15000, "enqueue")

    # Assert
    assert "BUDGET_EXCEED" in text
    assert "This throttle happens at wake-up" in text
    assert "in the default build too" in text
    assert "TIMPANI_SCX_ENQ_LAST=1" not in text


def test_throttle_stay_says_no_new_episode_and_no_new_fault():
    # Arrange / Act
    text = caption_at("late_promote", 5000, "enqueue")

    # Assert
    assert "same episode, no new BUDGET_EXCEED" in text


@pytest.mark.parametrize("t_us,needle", [
    (19000, "before the window end at 20000 us, so nothing changed"),
    (20300, "unthrottled, 300 us after the old window end; the new window "
            "runs to 40300 us"),
])
def test_promotion_captions_give_window_end_and_lateness(t_us, needle):
    assert needle in caption_at("late_promote", t_us, "promote")


def test_on_time_promotion_says_at_the_old_window_end():
    # Arrange / Act
    text = caption_at("overrun_throttle", 20000, "promote")

    # Assert
    assert "at the old window end" in text
    assert "0 us after" not in text


# ---------------------------------------------------------------- runs

def test_first_run_caption_names_the_interval_and_the_job_that_starts():
    # Arrange / Act
    text = caption_at("normal", 100, "run_start")

    # Assert
    assert "Execution interval 1 started to run for the first time." in text
    assert "Job 1 starts here" in text


def test_resume_caption_says_which_job_is_still_in_progress():
    # Arrange / Act
    text = caption_at("normal", 21000, "run_start")

    # Assert
    assert "resumed running in execution interval 2" in text
    assert "Job 2 is still in progress" in text


def test_charge_caption_gives_charge_and_rest():
    assert "1500 us were charged, leaving 500 us" in caption_at(
        "normal", 1600, "run_end")


def test_sleep_with_the_budget_used_up_exactly_starts_no_throttle():
    # Arrange / Act
    exact = caption_at("late_promote", 22300, "sleep")
    leftover = caption_at("normal", 1600, "sleep")

    # Assert
    assert "execution interval 1 ended (sleep)" in exact
    assert "no throttle episode starts" in exact
    assert "no throttle episode starts" not in leftover


# ---------------------------------------------------------------- Event/Job

def test_post_to_a_sleeping_worker_says_it_wakes_the_worker():
    # Arrange / Act
    text = caption_at("normal", 0, "post")

    # Assert
    assert ("Event 1 arrived and was accepted: Job 1 is queued (QUEUED) with "
            "absolute deadline 5000 us" in text)
    assert "this post wakes it" in text


def test_post_during_a_job_stays_queued_and_reports_the_mit_violation():
    # Arrange / Act
    text = caption_at("late_promote", 4000, "post")

    # Assert
    assert "absolute deadline 9000 us" in text
    assert "Job 1 is in progress, so Job 2 waits in the queue" in text
    assert "Jobs queued: 1." in text
    assert ("arrived 4000 us after the previous one, less than the MIT of "
            "20000 us" in text)


def test_post_before_the_worker_sleeps_starts_the_job_without_activation():
    # Arrange / Act
    text = caption_at("arrival_during_job", 80000, "post")

    # Assert
    assert "picks this Event up at once: Job 4 starts without a kernel " \
        "activation" in text
    assert "window end 80000 us" in text
    assert "no new budget at the window end" in text
    assert ("In the model 300 us of it are left: 2000 us minus the 1700 us "
            "run since 78300 us" in text)
    assert "MIT" not in text


@pytest.mark.parametrize("name,t_us,needle", [
    ("normal", 1600, "That is before its absolute deadline 5000 us: on time."),
    ("mit_violation", 20000, "That is exactly its absolute deadline "
                             "20000 us: on time"),
    ("overrun_throttle", 21000, "That is 16000 us after its absolute "
                                "deadline 5000 us: a late completion"),
])
def test_done_caption_says_whether_the_job_was_on_time(name, t_us, needle):
    # Arrange / Act
    text = caption_at(name, t_us, "done")

    # Assert
    assert needle in text


def test_late_done_says_the_miss_is_not_counted_again():
    # Arrange / Act
    text = caption_at("late_promote", 22300, "done")

    # Assert
    assert "The worker reported Job 2 done at 22300 us." in text
    assert "13300 us after its absolute deadline 9000 us" in text
    assert "not counted again (DDR-008 D-20 rule 5)" in text
    assert "No Job is queued" in text


def test_done_with_a_queued_job_goes_on_without_activation_or_budget():
    # Arrange / Act
    text = caption_at("arrival_during_job", 20300, "done")

    # Assert
    assert "300 us after its absolute deadline 20000 us" in text
    assert "Job 2 was queued, so the worker goes on with it at once" in text
    assert "(REQ-008 R3, consecutive Job)" in text
    assert "no activation and no new budget" in text
    assert ("In the model 200 us of it are left: 2000 us minus the 1800 us "
            "run since 18500 us" in text)
    assert "window end 20000 us" in text
    assert "already ended" in text


# ---------------------------------------------------------------- deadline

def test_deadline_caption_of_a_throttled_running_job():
    # Arrange / Act
    text = caption_at("overrun_throttle", 5000, "deadline")

    # Assert
    assert text.startswith("Generated by this tool, not a scenario input")
    assert "absolute deadline 5000 us Job 1 is still in progress" in text
    assert "now > t_dl" in text
    assert "marked once and never cleared" in text
    assert "throttled at this moment (derived_miss_throttled)" in text
    assert "THROTTLED flag in the report is P2 and not built" in text
    assert "NOT_STARTED" not in text
    assert "DeadlineMonitor of TIMPANI-N marks this miss" in text
    assert "deadline_monitor.cpp" in text
    assert "planned" not in text


def test_deadline_caption_of_a_queued_job_names_not_started():
    # Arrange / Act
    text = caption_at("late_promote", 9000, "deadline")

    # Assert
    assert "Job 2 is still queued (not started)" in text
    assert "THROTTLED" in text and "NOT_STARTED" in text


def test_deadline_caption_of_a_running_job_that_is_not_throttled():
    # Arrange / Act
    text = caption_at("arrival_during_job", 20000, "deadline")

    # Assert
    assert "Job 1 is still in progress" in text
    assert "THROTTLED" not in text


# ---------------------------------------------------------------- review

@pytest.mark.parametrize("t_us,throttled_at", [(20500, 20500),
                                               (80300, 80300)])
def test_promotion_after_a_throttle_past_the_window_end_is_no_delay(
        t_us, throttled_at):
    # Arrange / Act
    text = caption_at("arrival_during_job", t_us, "promote")

    # Assert
    assert (f"The window had already ended when the task was throttled at "
            f"{throttled_at} us, so these" in text)
    assert "are not a promotion delay" in text
    assert "backup replenisher" in text


def test_promotion_late_after_an_earlier_throttle_has_no_window_ended_note():
    # Arrange / Act
    text = caption_at("late_promote", 20300, "promote")

    # Assert
    assert "not a promotion delay" not in text


@pytest.mark.parametrize("name,t_us,gap", [
    ("arrival_during_job", 18500, 18500),
    ("arrival_during_job", 78300, 18300),
    ("normal", 100, 100),
])
def test_first_run_after_a_wait_says_the_wait_stands_for_load(name, t_us,
                                                              gap):
    # Arrange / Act
    text = caption_at(name, t_us, "run_start")

    # Assert
    assert f"It waited {gap} us after the activation" in text
    assert "load the model does not have" in text


def test_first_run_right_at_the_activation_has_no_wait_note():
    # Arrange / Act
    text = caption_at("overrun_throttle", 0, "run_start")

    # Assert
    assert "It waited" not in text


def test_left_budget_note_is_in_both_languages_with_the_same_numbers():
    # Arrange / Act
    en = caption_at("arrival_during_job", 20300, "done", "en")
    ko = caption_at("arrival_during_job", 20300, "done", "ko")

    # Assert
    for number in ("200 us", "1800 us", "18500 us"):
        assert number in en and number in ko
