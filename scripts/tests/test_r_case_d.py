# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Whole-run tests of the series D cases (feature 013, stage 2) through
r_case.run_case in the fake world of scripts/tests/r_fakes: D-late starts
the producer with the overrun option; D-hang stops the producer with
SIGSTOP at S2 and continues it in the stop path after timpani-n and before
the applications, on every path. The fake producer prints a frame line
every 20 ms, so a stopped process shows as a gap in its log.

What the real programs and a real kernel do is not covered here.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import shutil
import signal
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
TV_DIR = Path(TESTS_DIR).parent / "target-verify"
sys.path.insert(0, os.path.join(TESTS_DIR, "r_fakes"))

import runs  # noqa: E402  (path set above)

import r_case_freeze  # noqa: E402
import r_case_stop  # noqa: E402
from r_proc import read_stamped  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX")


def real_log_stats(world) -> None:
    shutil.copy(TV_DIR / "timpani_log_stats.py",
                world.paths.tools_dir / "timpani_log_stats.py")


def events_of(outcome):
    """(event, first key=value) of every line of runner.log."""
    return [tuple((line.split() + [""])[1:3]) for line in
            outcome.text("runner.log").splitlines()]


def keys_of(text):
    return dict(line.split("=", 1) for line in text.splitlines()
                if "=" in line)


@pytest.fixture(scope="module")
def late(tmp_path_factory):
    outcome = runs.run(tmp_path_factory.mktemp("d_late"), mode="tt_monitor",
                       case="D-late", prepare=real_log_stats)
    yield outcome
    runs.kill_leftovers(outcome)


@pytest.fixture(scope="module")
def hang(tmp_path_factory):
    outcome = runs.run(tmp_path_factory.mktemp("d_hang"), mode="tt_monitor",
                       case="D-hang", prepare=real_log_stats)
    yield outcome
    runs.kill_leftovers(outcome)


# ----------------------------------------------------------------- D-late

def test_late_case_completes_with_the_overrun_option_of_the_producer(late):
    runs.assert_clean(late, "completed", 0)
    line = next(text for text in late.text("commands.txt").splitlines()
                if " label=producer " in text)

    assert line.endswith("/mock_radar_producer --tt-overrun-ms 25")
    assert "Injected TT overrun: +25 ms" in late.text("producer.log")


def test_late_case_sends_no_stop_signal_to_the_producer(late):
    assert "freeze_sent_unix" not in late.result
    assert "resume_sent_unix" not in late.result
    assert ("cleanup", "name=resume") not in events_of(late)


def test_monitor_lines_of_timpani_n_reach_n_stats(late):
    stats = keys_of(late.text("n_stats.txt"))

    assert (stats["tt_final_lines"], stats["tt_missed"], stats["tt_open"],
            stats["tt_scans"], stats["memory_locked"]) == (
                "1", "39", "1", "2000", "1")
    assert float(stats["tt_dmiss_first_unix"]) > 0


@pytest.mark.parametrize("name", ["late", "hang"])
def test_threads_of_timpani_n_are_recorded_at_both_window_ends(name,
                                                               request):
    outcome = request.getfixturevalue(name)
    pid = outcome.result["n_pid"]

    for moment, word in (("start", "window_start"), ("end", "window_end")):
        head, *lines = outcome.text(f"n_threads_{moment}.txt").splitlines()
        words = dict(item.split("=") for item in head.split())
        assert list(words) == ["unix", "clk_tck", "pid"]
        assert words["pid"] == pid
        assert float(words["unix"]) >= float(outcome.result[f"{word}_unix"])
        assert [line.split()[0] for line in lines] == [
            f"tid={pid}", f"tid={pid}1", f"tid={pid}2"]
        assert " policy=1 rt_priority=97 run_ns=" in lines[2]


@pytest.mark.parametrize("name", ["late", "hang"])
def test_cpu_time_of_the_monitor_thread_is_in_result_txt(name, request):
    values = request.getfixturevalue(name).result
    run_ns = int(values["n_mon_run_ns_delta"])
    interval_s = float(values["n_mon_interval_s"])

    # the fake monitor thread takes 5000 ns in every slice; the other
    # threads of the fake stand still
    assert values["n_mon_tid"] == values["n_pid"] + "2"
    assert int(values["n_mon_slices_delta"]) > 0
    assert values["n_mon_run_ns_per_slice"] == "5000"
    assert interval_s >= 1
    assert values["n_mon_cpu_pct"] == f"{run_ns / interval_s / 1e7:.3f}"
    assert values["n_mon_last_cpu"] == "0"
    assert values["n_all_run_ns_delta"] == str(run_ns)
    assert values["n_all_cpu_pct"] == values["n_mon_cpu_pct"]
    assert values["n_threads_unmatched"] == "0"


# ----------------------------------------------------------------- D-hang

def test_hang_case_completes_and_leaves_nothing(hang):
    runs.assert_clean(hang, "completed", 0)
    values = hang.result

    assert [values[f"placement_S{k}_ok"] for k in range(4)] == ["1"] * 4
    assert "freeze_error" not in values and "resume_error" not in values


def test_producer_stands_still_from_the_freeze_to_the_resume(hang):
    freeze = float(hang.result["freeze_sent_unix"])
    resume = float(hang.result["resume_sent_unix"])
    stamps = [t for t, _ in read_stamped(hang.run_dir / "producer.log", 0)[0]]

    # one line of the last moment may be stamped just after the signal
    inside = [t for t in stamps if freeze + 0.1 < t < resume - 0.01]
    assert resume - freeze > 0.2
    assert inside == []
    assert [t for t in stamps if t < freeze]


def test_freeze_is_the_last_work_of_s2(hang):
    events = events_of(hang)
    names = [name for name, _ in events]
    freeze = events.index(("producer_freeze", "ok=1"))

    assert names.index("s2") < freeze < names.index("window_end")
    assert events.index(("tool", "name=env_running")) < freeze
    assert events.index(("tool", "name=ss")) < freeze
    assert float(hang.result["s2_unix"]) < \
        float(hang.result["freeze_sent_unix"])


def test_resume_comes_after_timpani_n_and_before_the_applications(hang):
    events = events_of(hang)

    order = [events.index(item) for item in (
        ("stop", "name=n"), ("detach", "waited=1"),
        ("producer_resume", "ok=1"), ("stop", "name=producer"))]
    assert order == sorted(order)


def test_resumed_producer_ends_on_sigint(hang):
    # a process that is still stopped would need SIGKILL
    assert hang.result["producer_stop_signal"] == "SIGINT"
    assert hang.result["producer_exit_status"] == "0"


def test_interrupt_after_the_freeze_still_resumes_the_producer(tmp_path):
    world, process = runs.harness(tmp_path, "", "D-hang")
    log = runs.run_dir_of(world, "D-hang") / "runner.log"

    runs.wait_for_text(log, " producer_freeze ")
    process.send_signal(signal.SIGTERM)
    outcome = runs.harness_outcome(world, process, "D-hang")

    try:
        runs.assert_clean(outcome, "interrupted", 1)
        assert "resume_sent_unix" in outcome.result
        assert outcome.result["producer_stop_signal"] == "SIGINT"
    finally:
        runs.kill_leftovers(outcome)


def test_setup_failure_takes_the_resume_step_and_records_no_producer(
        tmp_path):
    outcome = runs.run(tmp_path, "o_never_listens", case="D-hang")

    runs.assert_clean(outcome, "setup_failed", 1)
    assert outcome.result["resume_error"] == "not_started"
    assert "resume_sent_unix" not in outcome.result


def test_failed_freeze_signal_is_recorded_and_the_run_goes_on(
        tmp_path, monkeypatch):
    real = r_case_freeze.signal_child
    monkeypatch.setattr(
        r_case_freeze, "signal_child",
        lambda child, sig: "PermissionError: no" if sig == signal.SIGSTOP
        else real(child, sig))

    outcome = runs.run(tmp_path, case="D-hang")

    try:
        runs.assert_clean(outcome, "completed", 0)
        assert outcome.result["freeze_error"] == "PermissionError: no"
        assert "freeze_sent_unix" not in outcome.result
    finally:
        runs.kill_leftovers(outcome)


def test_producer_that_is_not_resumed_needs_sigkill(tmp_path, monkeypatch):
    # Arrange: the counter test of the resume step
    monkeypatch.setattr(r_case_stop, "resume_producer", lambda ctx: None)

    # Act
    outcome = runs.run(tmp_path, case="D-hang")

    # Assert
    try:
        assert outcome.result["producer_stop_signal"] == "SIGKILL"
        assert "resume_sent_unix" not in outcome.result
    finally:
        runs.kill_leftovers(outcome)


def test_signal_time_is_read_before_the_signal_is_sent(monkeypatch):
    # Arrange: a clock and a signal that write down their order
    order, notes = [], {}
    ctx = SimpleNamespace(
        case=SimpleNamespace(freeze_producer=True), children={},
        wall=lambda: order.append("clock") or 5.0,
        note=notes.__setitem__,
        events=SimpleNamespace(event=lambda *args, **kwargs: None))
    monkeypatch.setattr(r_case_freeze, "signal_child",
                        lambda child, sig: order.append(sig))

    # Act
    r_case_freeze.freeze_producer(ctx)

    # Assert
    assert order == ["clock", signal.SIGSTOP]
    assert notes == {"freeze_sent_unix": "5.000000"}
