# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for the TT captions (scripts/target-verify/explain_caption_tt.py
through explain_caption.caption): what a TT step says, and that a CBS step
names TT as its cause exactly when the records show it.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import re
import sys

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_DIR = os.path.dirname(SCRIPTS_DIR)
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import explain_caption  # noqa: E402  (path set above)
import explain_jobs  # noqa: E402
import explain_tt  # noqa: E402
import explain_view  # noqa: E402

GOLDEN_DIR = os.path.join(REPO_DIR, "timpani-n", "tests", "explain",
                          "scenarios")
OLD_NAMES = ("normal", "overrun_throttle", "late_promote",
             "early_arrival_carryover", "mit_violation",
             "mit_conforming_carryover", "activation_tolerance",
             "arrival_during_job")
TT_NAMES = ("tt_alone", "tt_preempts_job", "tt_overrun_job_miss",
            "tt_late_promote", "tt_rule4_window_passes")
HANGUL = re.compile(r"[가-힣]")
TT_WORD = re.compile(r"\bTT\b")


def names_tt(text):
    """The word TT, not the TT inside THROTTLED."""
    return TT_WORD.search(text) is not None


def golden(name):
    header = explain_view.model_header("0123abc", False, "f" * 40)
    with open(os.path.join(GOLDEN_DIR, name + ".golden"),
              encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    return explain_view.build_scenario(
        name, explain_view.validate_steps_file(lines, header))


def captions(name, lang="en"):
    """(t_us, input, caption) of every step of a golden."""
    s = golden(name)
    ctxs = explain_jobs.contexts(s.steps)
    tt_ctxs = explain_tt.tt_contexts(s.steps, s.tt)
    return [(step["t_us"], step["input"], explain_caption.caption(
        step, ctx, s.contract["mit_us"], lang, tt_ctx, s.tt))
        for step, ctx, tt_ctx in zip(s.steps, ctxs, tt_ctxs)]


def caption_at(name, t_us, op, lang="en"):
    return next(text for t, o, text in captions(name, lang)
                if t == t_us and o == op)


# ---------------------------------------------------------------- TT steps

def test_release_caption_gives_the_deadline_slot_and_preemption():
    # Arrange / Act
    text = caption_at("tt_preempts_job", 10000, "tt_release")

    # Assert
    assert "released TT task brake at its slot start 10000 us" in text
    assert "TT deadline 15000 us" in text
    assert "The slot runs to 12000 us" in text and "nothing enforces" in text
    assert "timer_master.cpp" in text and "mark_tt_runnable" in text
    assert "preempts it at once" in text


def test_release_caption_names_no_preemption_when_the_cbs_task_sleeps():
    # Arrange / Act
    text = caption_at("tt_preempts_job", 20000, "tt_release")

    # Assert
    assert "preempts" not in text
    assert "waits" not in text


def test_release_caption_names_the_wait_when_the_cbs_task_is_throttled():
    # Arrange / Act
    text = caption_at("tt_late_promote", 20000, "tt_release")

    # Assert
    assert "bpf_tt_holds_dispatch" in text


@pytest.mark.parametrize("t_us,needles,absent", [
    (1500, ["returned to its wait call at 1500 us", "TT deadline 5000 us",
            "no miss", "inside its slot (slot end 2000 us)",
            "tt_active becomes 0"], ["FAULT_DMISS", "derived_tt_slot"]),
    (13000, ["no miss", "1000 us after its slot end 12000 us",
             "planned in the design (DDR-007 §4.3.1, P2), not implemented"],
     ["FAULT_DMISS"]),
    (25500, ["500 us after the deadline", "1 miss(es)",
             "not above max_dmiss 1", "only logs",
             "Nothing in the scheduler changes"], ["sends the fault"]),
    (36000, ["1000 us after the deadline", "2 miss(es)",
             "sends the fault to timpani-o, once for this workload"],
     ["already reported"]),
    (45200, ["200 us after the deadline", "3 miss(es)", "already reported"],
     ["sends the fault to timpani-o, once"]),
])
def test_sleep_caption_judges_deadline_slot_and_report(t_us, needles,
                                                        absent):
    # Arrange / Act
    text = caption_at("tt_alone", t_us, "tt_sleep")

    # Assert
    for needle in needles:
        assert needle in text, needle
    for needle in absent:
        assert needle not in text, needle


def test_sleep_caption_with_max_dmiss_zero_says_no_limit_is_configured():
    # Arrange
    s = golden("tt_alone")
    tt = {**s.tt, "max_dmiss": 0}
    index = next(i for i, step in enumerate(s.steps)
                 if step["t_us"] == 25500)
    ctx = explain_tt.tt_contexts(s.steps, tt)[index]

    # Act
    text = explain_caption.caption(s.steps[index], tt_ctx=ctx, tt=tt)

    # Assert
    assert "no limit is configured" in text


def test_sleep_caption_frees_dispatch_after_a_wait_for_tt():
    # Arrange / Act
    text = caption_at("tt_preempts_job", 12000, "tt_sleep")

    # Assert
    assert "may run or promote the CBS task again" in text


# ---------------------------------------------------------------- checks

def test_held_back_check_names_tt_and_the_retry():
    # Arrange / Act
    text = caption_at("tt_late_promote", 21000, "replenish_check")

    # Assert
    assert "cbs_replenish_kick (job_fsm.h, called with tt_active 1)" in text
    assert "node_kick_held_back" in text and "1 ms" in text


def test_check_of_a_server_that_is_not_throttled_is_not_held_back():
    # Arrange / Act
    text = caption_at("tt_late_promote", 22000, "replenish_check")

    # Assert
    assert "not throttled" in text
    assert "held back" not in text and "rule 4" not in text


def test_check_after_the_window_end_of_an_active_server_names_rule_4():
    # Arrange / Act
    text = caption_at("tt_rule4_window_passes", 13000, "replenish_check")

    # Assert
    assert "ended at 13000 us" in text and "rule 4" in text
    assert "is not held back" in text


def test_kick_caption_says_the_header_returns_1():
    # Arrange: the held-back check with the TT task asleep is a kick
    s = golden("tt_late_promote")
    step = next(x for x in s.steps if x["input"] == "replenish_check")
    kick = {**step, "rule": "kick", "tt_active": 0, "flags": ["THROTTLED"]}

    # Act
    text = explain_caption.caption(kick, tt=s.tt)

    # Assert
    assert "returns 1" in text and "not applied" in text


# ---------------------------------------------------------------- CBS steps

def test_preempted_run_end_names_the_tt_release():
    # Arrange / Act
    preempted = caption_at("tt_preempts_job", 10000, "run_end")
    normal = caption_at("tt_preempts_job", 13000, "run_end")

    # Assert
    assert "1000 us were charged" in preempted
    assert "The TT release ended this run (bpf_tt_preempt)" in preempted
    assert not names_tt(normal)


def test_enqueue_during_tt_says_dispatch_holds_the_task():
    # Arrange / Act
    enqueue = caption_at("tt_preempts_job", 10000, "enqueue")
    run = caption_at("tt_preempts_job", 10000, "tt_run_start")

    # Assert
    assert "returns before the promotion scan" in enqueue
    assert "returns before the promotion scan" not in run


def test_throttle_after_a_tt_preemption_needs_no_enq_last():
    # Arrange / Act
    text = caption_at("tt_late_promote", 10000, "enqueue")

    # Assert
    assert "needs no TIMPANI_SCX_ENQ_LAST" in text
    assert "at wake-up" not in text
    assert "needs TIMPANI_SCX_ENQ_LAST=1" not in text


@pytest.mark.parametrize("name,t_us,wait", [
    ("tt_preempts_job", 12000, "from 10000 us to 12000 us"),
    ("tt_preempts_job", 32000, "from 30500 us to 32000 us"),
    ("tt_rule4_window_passes", 14000, "from 10000 us to 14000 us"),
])
def test_run_after_a_wait_for_tt_names_the_wait_not_unmodelled_load(
        name, t_us, wait):
    # Arrange / Act
    text = caption_at(name, t_us, "run_start")

    # Assert
    assert f"It waited for the TT task {wait}" in text
    assert "load the model does not have" not in text


def test_resume_after_the_window_ended_while_waiting_names_rule_4():
    # Arrange / Act
    text = caption_at("tt_rule4_window_passes", 14000, "run_start")
    no_rule4 = caption_at("tt_preempts_job", 12000, "run_start")

    # Assert
    assert "Its window ended at 13000 us while it waited" in text
    assert "runs on the 500 us that are left" in text
    assert "rule 4" not in no_rule4


def test_first_run_before_a_release_names_the_capped_slice():
    # Arrange / Act
    text = caption_at("tt_preempts_job", 9000, "run_start")
    uncapped = caption_at("tt_preempts_job", 32000, "run_start")

    # Assert
    assert "caps its slice at 1000 us" in text
    assert "next TT start at 10000 us" in text
    assert "caps its slice" not in uncapped


def test_late_promotion_names_the_tt_run_and_the_held_back_check():
    # Arrange / Act
    text = caption_at("tt_late_promote", 21500, "promote")

    # Assert
    assert "500 us after the old window end" in text
    assert "active from 20000 us to 21500 us" in text
    assert "these 500 us are TT time after the window end" in text
    assert "check at 21000 us sent no kick" in text


def test_late_promotion_without_tt_names_no_tt_cause():
    # Arrange / Act
    text = caption_at("late_promote", 20300, "promote")

    # Assert
    assert "300 us after the old window end" in text
    assert not names_tt(text)


def test_deadline_miss_while_waiting_for_tt_says_it_is_not_blamed():
    # Arrange / Act
    text = caption_at("tt_overrun_job_miss", 14000, "deadline")
    other = caption_at("overrun_throttle", 5000, "deadline")

    # Assert
    assert "waits for the TT task (bpf_tt_holds_dispatch)" in text
    assert "DDR-008 D-23" in text
    assert "THROTTLED" not in text
    assert not names_tt(other)


@pytest.mark.parametrize("name", OLD_NAMES)
def test_no_caption_of_a_scenario_without_tt_mentions_tt(name):
    # Arrange / Act
    texts = [text for _, _, text in captions(name)]

    # Assert
    assert [t for t in texts if names_tt(t)] == []


# ---------------------------------------------------------------- Korean

@pytest.mark.parametrize("name", TT_NAMES)
def test_korean_tt_captions_are_korean_and_keep_the_numbers(name):
    # Arrange / Act
    en = captions(name, "en")
    ko = captions(name, "ko")

    # Assert
    for (_, op, e), (_, _, k) in zip(en, ko):
        assert HANGUL.search(k), (op, k)
        assert sorted(re.findall(r"\d+", e)) == \
            sorted(re.findall(r"\d+", k)), (op, e, k)
        assert "릴리스" not in k and "공유" not in k


def test_korean_release_caption_uses_tt_hwalseonghwa():
    # Arrange / Act
    text = caption_at("tt_preempts_job", 10000, "tt_release", "ko")

    # Assert
    assert "TT 활성화" in text and "선점" in text
