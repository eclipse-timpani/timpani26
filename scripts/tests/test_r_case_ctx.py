# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for the signal gate of scripts/target-verify/r_case_ctx.py
(runner.md 6.11): the first stop signal interrupts, a signal while a child
is being started is held back until the child is recorded, later signals
and signals during the stop path are only recorded.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import signal
import sys

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import r_case_ctx  # noqa: E402  (path set above)
import r_config  # noqa: E402


@pytest.fixture
def gate():
    made = r_case_ctx.SignalGate()
    previous = made.install()
    yield made
    r_case_ctx.SignalGate.restore(previous)


def test_first_signal_in_a_section_raises_interrupted(gate):
    with pytest.raises(r_case_ctx.Interrupted, match="SIGTERM"):
        with gate.section():
            os.kill(os.getpid(), signal.SIGTERM)
            for _ in range(1000):
                pass
    assert gate.first == "SIGTERM"


def test_signal_in_a_critical_block_is_raised_after_the_block(gate):
    done = []
    with pytest.raises(r_case_ctx.Interrupted, match="SIGHUP"):
        with gate.section():
            with gate.critical():
                os.kill(os.getpid(), signal.SIGHUP)
                done.append("child recorded")
    assert done == ["child recorded"]


def test_signal_outside_a_section_is_raised_when_the_next_one_starts(gate):
    os.kill(os.getpid(), signal.SIGINT)
    assert gate.pending == "SIGINT"
    with pytest.raises(r_case_ctx.Interrupted, match="SIGINT"):
        with gate.section():
            pass


def test_later_signals_and_signals_after_disarm_are_recorded_only(gate):
    with pytest.raises(r_case_ctx.Interrupted):
        with gate.section():
            os.kill(os.getpid(), signal.SIGTERM)
            for _ in range(1000):
                pass
    os.kill(os.getpid(), signal.SIGTERM)
    gate.disarm()
    os.kill(os.getpid(), signal.SIGHUP)
    assert gate.late == ["SIGTERM", "SIGHUP"]


def test_disarm_turns_a_pending_signal_into_a_late_one(gate):
    os.kill(os.getpid(), signal.SIGTERM)
    gate.disarm()
    assert gate.pending is None
    assert gate.late == ["SIGTERM"]
    with gate.section():
        pass


def test_setup_failed_keeps_label_and_detail():
    failed = r_case_ctx.SetupFailed("o", "timeout")
    assert (failed.label, failed.detail, str(failed)) == ("o", "timeout",
                                                          "o: timeout")


def test_tasks_on_pair_follows_open2_for_r_cases():
    case = r_config.DEFAULT_CONFIG.cases["R2-a"]

    assert r_case_ctx.tasks_on_pair(case) is r_config.OPEN_2_TASKS_ON_PAIR


@pytest.mark.parametrize("name", ["B-smoke", "B-share", "B-norm-on",
                                  "B-lone-on"])
def test_tasks_on_pair_is_false_for_pin_exact_b_cases(name):
    case = r_config.DEFAULT_CONFIG.cases[name]

    assert r_case_ctx.tasks_on_pair(case) is False
