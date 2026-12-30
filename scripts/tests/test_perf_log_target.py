# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Log target of timpani-n in the performance runs (issue #130)."""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

PERF = Path(__file__).resolve().parents[1] / "perf"
sys.path.insert(0, str(PERF))

import check_log_target  # noqa: E402


def wait_until(condition, limit_s=5.0):
    end = time.monotonic() + limit_s
    while not condition():
        assert time.monotonic() < end, "timeout"
        time.sleep(0.01)


def can_write(fd):
    try:
        return os.write(fd, b"after\n") > 0
    except BlockingIOError:
        return False


def test_reader_stops_the_writer_and_loses_nothing(tmp_path):
    fifo, out, hold = (tmp_path / n for n in ("n.fifo", "n.log", "hold"))
    log = tmp_path / "reader.log"
    os.mkfifo(fifo)
    with log.open("w") as log_file:
        reader = subprocess.Popen(
            [sys.executable, "-u", str(PERF / "stuck_reader.py"), "--fifo",
             str(fifo), "--out", str(out), "--hold", str(hold)],
            stdout=log_file)
    try:
        wait_until(lambda: "ready" in log.read_text())
        fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
        os.write(fd, b"before\n")
        wait_until(lambda: out.read_bytes() == b"before\n")

        hold.touch()
        wait_until(lambda: "hold filled=" in log.read_text())
        assert not can_write(fd)

        hold.unlink()
        wait_until(lambda: can_write(fd))
        os.write(fd, b"no newline")
        os.close(fd)
        reader.send_signal(signal.SIGTERM)
        assert reader.wait(5) == 0
    finally:
        reader.kill()
    assert out.read_bytes() == b"before\nafter\nno newline"


def make_run(root, stdout="file", fs="ext4", skipped=0, late_us=10, reports=20,
             dropped=0, held=None, locked=True, released=20900):
    run = root / "TT.timing.1"
    run.mkdir(parents=True)
    task = {"samples": 5000, "late": 0, "wrong_cpu": 0, "release_unreadable": 0,
            "lat_neg": 0, "lat_over": 0, "resp_over": 0, "skipped": skipped,
            "lat_max_ns": late_us * 1000, "lat_hist_us": {str(late_us): 5000},
            "resp_hist_us": {"1100": 5000}}
    (run / "probe.json").write_text(
        json.dumps({"windows_done": 4, "tasks": [task] * 4}))
    text = "" if held is None else \
        f"100.0 log held\n{100 + held}.0 log released\n"
    (run / "runner.log").write_text(text + "200.0 result=completed\n")
    (run / "env.txt").write_text(
        f"n_stdout={stdout}\nout_fs={fs}\ncommit=0123456789\n")
    lines = ["[main] memory locked: x"] if locked else []
    lines.append("[TtMissReporter] TT final counters: idx=0 "
                 f"released={released} on_time=1")
    lines += ["[CPU3] Timer Master Wakeup Jitter (CLOCK"] * reports
    if dropped:
        lines.append(f"[TimerMaster:CPU3] {dropped} jitter sample(s) dropped: "
                     "the report was late")
    (run / "n.log").write_text("\n".join(lines) + "\n")
    return run


@pytest.mark.parametrize("change, releases, statistics", [
    ({}, "pass", "pass"),
    ({"fs": "tmpfs"}, "fail", "pass"),
    ({"stdout": "journal"}, "fail", "pass"),
    ({"skipped": 1}, "fail", "pass"),
    ({"late_us": 1000}, "fail", "pass"),
    ({"locked": False}, "fail", "pass"),
    ({"stdout": "stuck", "held": 60, "reports": 14, "dropped": 6000},
     "pass", "pass"),
    ({"stdout": "stuck", "held": 20}, "fail", "pass"),
    ({"stdout": "stuck"}, "fail", "pass"),
    ({"reports": 19}, "pass", "fail"),
    ({"released": 21000}, "pass", "fail"),
    ({"released": 0}, "pass", "fail"),
])
def test_checks(tmp_path, change, releases, statistics):
    row = check_log_target.check_run(make_run(tmp_path, **change))
    assert (row["check_releases"], row["check_statistics"]) == \
        (releases, statistics)


def test_exit_status(tmp_path, capsys):
    good = make_run(tmp_path / "good")
    bad = make_run(tmp_path / "bad", skipped=2)
    assert check_log_target.main([str(good)]) == 0
    assert check_log_target.main([str(good), str(bad)]) == 1
    assert "bad/TT.timing.1 result=completed" in capsys.readouterr().out
    assert check_log_target.main([]) == 2
