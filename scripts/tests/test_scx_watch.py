# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/scx_watch.py.

The loop is tested with a scripted reader and a clock that the fake sleep
moves, so no test waits. The files under /sys are replaced by a small copy
through SCX_WATCH_SYSROOT, so the tests also run on a machine that is not
Linux; the real files of a kernel are not covered here.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import scx_watch  # noqa: E402  (path set above)

ENABLED = scx_watch.Sample("enabled", "timpani", "5", "0")
DISABLED = scx_watch.Sample("disabled", "-", "5", "0")
START_S = 1000.0
INTERVAL_S = 1.0
HEARTBEAT_S = 10.0


class FakeRun:
    """A reader that plays a script, and a clock moved by the fake sleep."""

    def __init__(self, samples):
        self.samples = list(samples)
        self.index = 0
        self.now_s = START_S
        self.lines = []

    def read(self):
        sample = self.samples[min(self.index, len(self.samples) - 1)]
        self.index += 1
        return sample

    def now(self):
        return self.now_s

    def sleep(self, seconds):
        self.now_s += seconds

    def watch(self, duration_s):
        return scx_watch.watch(
            read=self.read, now=self.now, sleep=self.sleep,
            emit=self.lines.append, should_stop=lambda: False,
            interval_s=INTERVAL_S, heartbeat_s=HEARTBEAT_S,
            duration_s=duration_s)


def write_sched_ext(root: Path, state: str, ops: str = "") -> None:
    base = root / "sys/kernel/sched_ext"
    (base / "root").mkdir(parents=True, exist_ok=True)
    (base / "state").write_text(state + "\n")
    (base / "enable_seq").write_text("5\n")
    (base / "nr_rejected").write_text("0\n")
    if ops:
        (base / "root/ops").write_text(ops + "\n")


# ----------------------------------------------------------------- reading

def test_sample_reads_the_four_files(tmp_path):
    write_sched_ext(tmp_path, "enabled", ops="timpani")

    sample = scx_watch.read_sample(tmp_path)

    assert sample == scx_watch.Sample("enabled", "timpani", "5", "0")


def test_file_that_is_missing_reads_as_a_dash(tmp_path):
    write_sched_ext(tmp_path, "disabled")

    sample = scx_watch.read_sample(tmp_path)

    assert sample.state == "disabled"
    assert sample.ops == "-"


def test_machine_without_sched_ext_reads_as_dashes(tmp_path):
    sample = scx_watch.read_sample(tmp_path)

    assert sample == scx_watch.Sample("-", "-", "-", "-")


# -------------------------------------------------------------------- loop

def test_steady_run_writes_start_heartbeats_and_end():
    run = FakeRun([ENABLED])

    summary = run.watch(duration_s=25.0)

    events = [line.split()[0] for line in run.lines]
    assert events == ["start", "heartbeat", "heartbeat", "end"]
    assert summary.changes == 0
    # 1 at the start, 25 in the loop, 1 at the end.
    assert summary.samples == summary.enabled_samples == 27
    assert summary.first_state == summary.last_state == "enabled"


def test_lost_scheduler_is_written_at_the_sample_that_sees_it():
    run = FakeRun([ENABLED, ENABLED, ENABLED, DISABLED])

    summary = run.watch(duration_s=5.0)

    change = [line for line in run.lines if line.startswith("change ")]
    assert change == [
        f"change t={START_S + 3:.3f} state=disabled ops=- enable_seq=5 "
        "nr_rejected=0"]
    assert summary.changes == 1
    assert summary.enabled_samples == 3
    assert summary.last_state == "disabled"


def test_change_of_a_counter_alone_is_a_change():
    reenabled = scx_watch.Sample("enabled", "timpani", "6", "0")
    run = FakeRun([ENABLED, reenabled])

    summary = run.watch(duration_s=2.0)

    assert summary.changes == 1
    assert any("enable_seq=6" in line for line in run.lines)


def test_heartbeat_counts_from_the_last_written_line():
    run = FakeRun([ENABLED] * 6 + [DISABLED])

    run.watch(duration_s=17.0)

    events = [line.split()[0] for line in run.lines]
    # change at +6 s, so the next heartbeat is at +16 s, not at +10 s.
    assert events == ["start", "change", "heartbeat", "end"]
    assert f"heartbeat t={START_S + 16:.3f}" in run.lines[2]


def test_stop_request_ends_the_loop_before_the_duration():
    run = FakeRun([ENABLED])
    stops = iter([False, False, True])

    summary = scx_watch.watch(
        read=run.read, now=run.now, sleep=run.sleep, emit=run.lines.append,
        should_stop=lambda: next(stops), interval_s=INTERVAL_S,
        heartbeat_s=HEARTBEAT_S, duration_s=None)

    assert summary.samples == 4
    assert run.lines[-1].startswith("end ")


# The stamps of the lines are wall-clock time, which can be set while the
# tool runs. The duration and the heartbeat must not follow such a step.
def test_wall_clock_step_does_not_change_the_duration():
    run = FakeRun([ENABLED])
    elapsed = {"s": 0.0}

    def sleep(seconds):
        elapsed["s"] += seconds
        run.now_s -= 3600.0  # the wall clock is set back at every sample

    summary = scx_watch.watch(
        read=run.read, now=run.now, sleep=sleep, emit=run.lines.append,
        should_stop=lambda: False, interval_s=INTERVAL_S,
        heartbeat_s=HEARTBEAT_S, duration_s=5.0,
        elapsed=lambda: elapsed["s"])

    assert summary.samples == 7
    assert summary.watched_s == 5.0


# A scheduler that goes away just before the stop request is seen by the
# sample taken at the end, not lost.
def test_change_just_before_the_stop_is_in_the_record():
    run = FakeRun([ENABLED, ENABLED, DISABLED])
    stops = iter([False, True])

    summary = scx_watch.watch(
        read=run.read, now=run.now, sleep=run.sleep, emit=run.lines.append,
        should_stop=lambda: next(stops), interval_s=INTERVAL_S,
        heartbeat_s=HEARTBEAT_S, duration_s=None)

    events = [line.split()[0] for line in run.lines]
    assert events == ["start", "change", "end"]
    assert "state=disabled" in run.lines[-1]
    assert summary.changes == 1
    assert summary.last_state == "disabled"


def test_summary_line_carries_every_count():
    summary = scx_watch.Summary(samples=26, changes=1, enabled_samples=20,
                                first_state="enabled", last_state="disabled",
                                watched_s=25.0)

    assert scx_watch.format_summary(summary) == (
        "summary samples=26 changes=1 enabled_samples=20 "
        "first_state=enabled last_state=disabled watched_s=25.000")


# -------------------------------------------------------------------- main

def test_main_writes_the_record_and_states_the_sysroot(
        tmp_path, monkeypatch):
    write_sched_ext(tmp_path, "enabled", ops="timpani")
    monkeypatch.setenv(scx_watch.SYSROOT_VARIABLE, str(tmp_path))
    out = tmp_path / "scx.txt"

    status = scx_watch.main(["--out", str(out), "--interval-s", "0.01",
                             "--duration-s", "0.03"])

    lines = out.read_text().splitlines()
    assert status == scx_watch.EXIT_OK
    assert lines[0] == f"sysroot {tmp_path}"
    assert lines[1].startswith("start t=")
    assert "state=enabled ops=timpani" in lines[1]
    assert lines[-1].startswith("summary samples=")
    assert "last_state=enabled" in lines[-1]


def test_program_ends_on_sigterm_and_still_writes_its_summary(tmp_path):
    write_sched_ext(tmp_path, "enabled", ops="timpani")
    out = tmp_path / "scx.txt"
    environment = dict(os.environ)
    environment[scx_watch.SYSROOT_VARIABLE] = str(tmp_path)
    program = subprocess.Popen(
        [sys.executable, scx_watch.__file__, "--out", str(out),
         "--interval-s", "0.05"], env=environment)
    try:
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline and not (
                out.is_file() and "start t=" in out.read_text()):
            time.sleep(0.02)
        program.send_signal(signal.SIGTERM)
        status = program.wait(timeout=10.0)
    finally:
        program.kill()

    assert status == scx_watch.EXIT_OK
    assert out.read_text().splitlines()[-1].startswith("summary samples=")


def test_main_does_not_overwrite_a_record(tmp_path, capsys):
    out = tmp_path / "scx.txt"
    out.write_text("earlier record\n")

    status = scx_watch.main(["--out", str(out), "--duration-s", "0.01"])

    assert status == scx_watch.EXIT_ERROR
    assert out.read_text() == "earlier record\n"
    assert "exists" in capsys.readouterr().err


def test_main_without_out_is_a_usage_error(capsys):
    status = scx_watch.main([])

    capsys.readouterr()
    assert status == scx_watch.EXIT_USAGE


def test_interval_of_zero_is_a_usage_error(tmp_path, capsys):
    status = scx_watch.main(["--out", str(tmp_path / "scx.txt"),
                             "--interval-s", "0"])

    capsys.readouterr()
    assert status == scx_watch.EXIT_USAGE
