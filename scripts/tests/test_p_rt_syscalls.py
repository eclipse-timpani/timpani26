# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Tests for scripts/target-verify/p_rt_syscalls.py (C9 of the P1 tools
order): it finds tt_task in the producer and cbs_task in the consumer by
the comm of their threads, counts write, sendto, socket and close on those
two threads only with strace -c for a fixed time, and prints one line per
thread with the four counts and pass (all zero) or fail.

A fake /proc tree and a fake strace (r_fakes/fake_strace.py) stand in for
the target. Real strace and real threads are not covered here.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import sys
from pathlib import Path

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(TESTS_DIR), "target-verify"))

import p_rt_syscalls as prs  # noqa: E402  (path set above)

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX")

FAKE_STRACE = Path(TESTS_DIR) / "r_fakes" / "fake_strace.py"
PRODUCER, CONSUMER = 400, 500
TT_TID, CBS_TID = 402, 503
SECONDS = 1.0           # time for the fake strace to start and set its handler


def make_proc(tmp_path):
    proc = tmp_path / "proc"
    threads = {PRODUCER: ((400, "mock_radar_prod"), (401, "radar_tx"),
                          (402, "tt_task")),
               CONSUMER: ((500, "fcw_consumer"), (501, "fcw_log"),
                          (502, "fcw_consumer"), (503, "cbs_task"))}
    for pid, items in threads.items():
        for tid, comm in items:
            task = proc / str(pid) / "task" / str(tid)
            task.mkdir(parents=True)
            (task / "comm").write_text(comm + "\n")
    return proc


def strace(tmp_path):
    path = tmp_path / "strace"
    path.write_text(f"#!{sys.executable}\n" +
                    FAKE_STRACE.read_text().split("\n", 1)[1])
    path.chmod(0o755)
    return str(path)


def run(tmp_path, capsys):
    code = prs.run(PRODUCER, CONSUMER, make_proc(tmp_path), strace(tmp_path),
                   SECONDS)
    return code, capsys.readouterr()


def test_quiet_threads_pass_with_four_zero_counts(tmp_path, capsys):
    # Act
    code, captured = run(tmp_path, capsys)

    # Assert
    assert captured.out.splitlines() == [
        f"thread=tt_task pid={PRODUCER} tid={TT_TID} write=0 sendto=0 "
        "socket=0 close=0 result=pass",
        f"thread=cbs_task pid={CONSUMER} tid={CBS_TID} write=0 sendto=0 "
        "socket=0 close=0 result=pass"]
    assert code == 0


def test_a_thread_that_writes_fails(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("FAKE_STRACE_BUSY", str(CBS_TID))

    code, captured = run(tmp_path, capsys)

    last = captured.out.splitlines()[-1]
    assert last == (f"thread=cbs_task pid={CONSUMER} tid={CBS_TID} write=3 "
                    "sendto=0 socket=0 close=0 result=fail")
    assert code == 1


def test_strace_that_cannot_attach_is_an_error(tmp_path, capsys,
                                               monkeypatch):
    monkeypatch.setenv("FAKE_STRACE_FAIL", "1")

    code, captured = run(tmp_path, capsys)

    lines = captured.out.splitlines()
    assert all(line.endswith(("result=error detail=strace_exit_1"))
               for line in lines), lines
    assert code == 2


def test_missing_thread_is_named_and_nothing_is_traced(tmp_path, capsys):
    code = prs.run(PRODUCER, 999, make_proc(tmp_path), strace(tmp_path),
                   SECONDS)

    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert "cbs_task not found in pid 999" in captured.err


def test_missing_strace_says_so_and_exits_non_zero(capsys, monkeypatch):
    monkeypatch.setattr(prs.shutil, "which", lambda name: None)

    code = prs.main(["--producer-pid", "1", "--consumer-pid", "2"])

    captured = capsys.readouterr()
    assert code == 3
    assert "strace is not installed" in captured.err


def test_summary_table_without_header_is_unreadable():
    assert prs.parse_counts("strace: something else\n") is None


def test_summary_table_counts_only_the_traced_calls():
    text = ("% time     seconds  usecs/call     calls    errors syscall\n"
            "------ ----------- ----------- --------- --------- --------\n"
            " 60.00    0.000006           3         2           write\n"
            " 40.00    0.000004           4         1         1 close\n"
            "------ ----------- ----------- --------- --------- --------\n"
            "100.00    0.000010           3         3         1 total\n")

    assert prs.parse_counts(text) == {"write": 2, "sendto": 0, "socket": 0,
                                      "close": 1}
