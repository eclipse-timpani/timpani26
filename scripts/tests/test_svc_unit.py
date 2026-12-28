# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Tests for scripts/target-verify/svc_unit.py (the unit and conf text, the
numbers and the judgement of svc_check.py) and for the command runner.
The runs of the tool are in test_svc_check.py.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import dataclasses
import math
import os
import sys
from pathlib import Path

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = Path(TESTS_DIR).parent.parent
sys.path.insert(0, os.path.join(TESTS_DIR, "r_fakes"))

import world as fw  # noqa: E402  (path set above)

import svc_check  # noqa: E402  (target-verify is on the path through world)
import svc_unit as su  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX")

UNIT_SOURCE = REPO_DIR / "timpani-n" / "timpani-n.service"
CONF_SOURCE = REPO_DIR / "timpani-n" / "timpani-n.conf"


# --------------------------------------------------------- unit file, text

def test_unit_differs_from_the_source_only_in_the_two_paths():
    source = UNIT_SOURCE.read_text()

    used = su.make_unit(source, Path("/opt/t26svc"))

    pairs = [(old, new) for old, new in zip(source.splitlines(),
                                            used.splitlines()) if old != new]
    assert len(source.splitlines()) == len(used.splitlines())
    assert pairs == [
        ("EnvironmentFile=-/etc/timpani/timpani-n.conf",
         "EnvironmentFile=-/opt/t26svc/timpani-n.conf"),
        ("ExecStart=/usr/bin/timpani-n \\",
         "ExecStart=/opt/t26svc/timpani-n \\")]


def test_conf_differs_from_the_source_only_in_the_node_id():
    source = CONF_SOURCE.read_text()

    used = su.make_conf(source)

    pairs = [(old, new) for old, new in zip(source.splitlines(),
                                            used.splitlines()) if old != new]
    assert pairs == [("NODE_ID=", "NODE_ID=t26s2")]


@pytest.mark.parametrize("text", ["", "NODE_ID=x\n", "NODE_ID=\nNODE_ID=\n"])
def test_unexpected_conf_is_refused(text):
    with pytest.raises(ValueError):
        su.make_conf(text)


def test_command_runner_reports_a_timeout_and_a_missing_program():
    run = svc_check.command_runner(dict(os.environ))

    late = run((sys.executable, "-c", "import time; time.sleep(30)"), 0.3)
    absent = run(("/nonexistent/program",), 1.0)
    good = run((sys.executable, "-c",
                "import os; print(os.environ['LC_ALL'])"), 10.0)

    assert late.status == svc_check.STATUS_TIMEOUT
    assert absent.status == svc_check.STATUS_NOT_RUN
    assert (good.status, good.stdout) == (0, "C\n")


# ------------------------------------------------------------- judgement

def sample(phase="window", pid=5, active="active", **numbers):
    show = {"ActiveState": active, "SubState": "running", "MainPID": str(pid),
            "NRestarts": "0", "Result": "success"}
    return su.Sample(1.0, phase, show, numbers)


def facts(*samples, **changes):
    base = su.Facts(0, True, True, 1, 0, tuple(samples), None,
                    (su.LOCK_LINE,))
    return dataclasses.replace(base, **changes)


def test_memory_equal_to_the_limit_does_not_fit():
    full = facts(sample(mem_peak=100, mem_max=100, mem_max_hits=0))
    below = facts(sample(mem_peak=99, mem_max=100, mem_max_hits=0))

    assert dict(su.checks(full))["check_svc_memory_fits"] == "fail"
    assert dict(su.checks(below))["check_svc_memory_fits"] == "pass"


def test_lock_line_without_locked_memory_fails():
    assert dict(su.checks(facts(sample(vmlck_kb=0))))["check_svc_lock"] == \
        "fail"
    assert dict(su.checks(facts(sample(vmlck_kb=4))))["check_svc_lock"] == \
        "pass"


@pytest.mark.parametrize("text", ["", "-- No entries --\n"])
def test_journal_without_an_entry_was_not_read(text):
    assert su.journal_lines(text) is None
    assert su.journal_lines(text + "1.5 systemd[1]: Started x\n") == \
        ("1.5 systemd[1]: Started x",)


@pytest.mark.parametrize("line, hits", [
    ("[TimerMaster] shm_open failed", 1),
    ("[EvtRuntime] L2 Event object /timpani_evt not created (x)", 1),
    ("[DeadlineMonitor] SCHED_FIFO priority 80 not applied (x)", 1),
    ("[main] Running without backup replenishment.", 1),
    ("[main] Task not found in /proc: tt_task", 0), (su.LOCK_LINE, 0),
    ("[main] Backup replenisher stats: running=1 runs=0 kicks=0 failed=0 "
     "slowed_down=0", 0),
    ("[main] Backup replenisher stats: running=1 runs=9 kicks=9 failed=3 "
     "slowed_down=0", 1)])
def test_trouble_lines_leave_out_the_expected_ones(line, hits):
    seen = dict(su.record_keys(facts(sample(), journal=(line,))))

    assert seen["svc_trouble_lines"] == hits


def test_unit_that_was_down_once_in_the_window_is_a_restart():
    seen = facts(sample(), sample(pid=0, active="activating"), sample())

    assert dict(su.checks(seen))["check_svc_no_restart"] == "fail"


@pytest.mark.parametrize("show, lines, word", [
    ({"ExecMainCode": "1"}, (su.SHUTDOWN_LINE,), "pass"),
    ({"ExecMainCode": "0"}, (su.SHUTDOWN_LINE,), "pass"),
    ({"ExecMainCode": "0"}, (), "fail"),
    ({"ExecMainCode": "2"}, (su.SHUTDOWN_LINE,), "fail"),
    ({"ExecMainCode": "1", "Result": "timeout"}, (su.SHUTDOWN_LINE,),
     "fail")])
def test_stop_needs_a_clean_state_and_the_shutdown_line(show, lines, word):
    after = {"ActiveState": "inactive", "Result": "success",
             "ExecMainStatus": "0", **show}
    seen = facts(sample(), stop=su.StopFacts(0, after), journal=lines)

    assert dict(su.checks(seen))["check_svc_stop"] == word


def test_unreadable_numbers_are_na_and_max_is_unlimited(tmp_path):
    roots = fw.r_config.Roots.under(tmp_path)
    fw.write(roots.cgroup / "g/memory.max", "max\n")

    numbers = su.read_numbers(roots, {"ControlGroup": "/g"}, 0)

    assert numbers.pop("mem_max") == math.inf
    assert set(numbers.values()) == {None}
    assert su.fmt(math.inf) == "max" and su.fmt(None) == "n/a"
