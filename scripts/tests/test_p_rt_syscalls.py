# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Tests for scripts/target-verify/p_rt_syscalls.py (C9 of the P1 tools
order, version 2 after the first device run): it finds tt_task in the
producer and cbs_task in the consumer by the comm of their threads,
traces every system call of those two threads with strace -c (no -e
filter) for a fixed time, keeps both strace outputs and result.txt in a
new --out-dir, and prints one line per thread: the four judged calls
(write, sendto, socket, close), other_io (the other output and network
calls), total_calls and calls (every row of the table), and pass (a
table with at least one call and no judged call), fail or error (no
table: the thread made no call at all, or the trace failed).

A fake /proc tree and a fake strace (r_fakes/fake_strace.py) stand in for
the target. The fake behaves like strace 6.x with -c: with an -e filter
it counts only the filtered calls, and it writes no table when it
counted none (what the first device run showed). Real strace and real
threads are not covered here.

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
FUTEX_CALLS = 500       # the fake: every traced thread waits in futex
QUIET = ("write=0 sendto=0 socket=0 close=0 other_io=0 "
         f"total_calls={FUTEX_CALLS} calls=futex:{FUTEX_CALLS} result=pass")
HEADER = ("% time     seconds  usecs/call     calls    errors syscall\n"
          "------ ----------- ----------- --------- --------- --------\n")
DASHES = "------ ----------- ----------- --------- --------- --------\n"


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
    out_dir = tmp_path / "out"
    code = prs.run(PRODUCER, CONSUMER, make_proc(tmp_path), strace(tmp_path),
                   out_dir, SECONDS)
    return code, capsys.readouterr()


def thread_lines(captured):
    return [line for line in captured.out.splitlines()
            if line.startswith("thread=")]


def table(*rows):
    """A strace -c table of (calls, errors, name) rows with its total."""
    body = "".join(f"  0.00    0.000001           1 {calls:9d} "
                   f"{errors if errors else '':>9} {name}\n"
                   for calls, errors, name in rows)
    total = sum(calls for calls, _, _ in rows)
    return (HEADER + body + DASHES +
            f"100.00    0.000010           1 {total:9d}           total\n")


# ------------------------------------------------------------- run, lines

def test_quiet_threads_pass_with_a_futex_only_table(tmp_path, capsys):
    # Act
    code, captured = run(tmp_path, capsys)

    # Assert
    assert thread_lines(captured) == [
        f"thread=tt_task pid={PRODUCER} tid={TT_TID} {QUIET}",
        f"thread=cbs_task pid={CONSUMER} tid={CBS_TID} {QUIET}"]
    assert code == 0


def test_strace_traces_every_call_into_the_out_dir(tmp_path, capsys,
                                                   monkeypatch):
    # Arrange
    argv_log = tmp_path / "argv.txt"
    monkeypatch.setenv("FAKE_STRACE_ARGV_LOG", str(argv_log))

    # Act
    run(tmp_path, capsys)

    # Assert: no -e filter, one output file per thread in --out-dir
    out_dir = tmp_path / "out"
    assert sorted(argv_log.read_text().splitlines()) == sorted([
        f"-c -o {out_dir / 'strace_tt_task.txt'} -p {TT_TID}",
        f"-c -o {out_dir / 'strace_cbs_task.txt'} -p {CBS_TID}"])


def test_out_dir_keeps_both_strace_outputs_and_the_printed_lines(
        tmp_path, capsys):
    # Act
    _, captured = run(tmp_path, capsys)

    # Assert
    out_dir = tmp_path / "out"
    for name in ("tt_task", "cbs_task"):
        kept = (out_dir / f"strace_{name}.txt").read_text()
        assert kept.startswith("% time"), name
    assert (out_dir / "result.txt").read_text() == captured.out


def test_first_line_names_the_tool_version(tmp_path, capsys):
    _, captured = run(tmp_path, capsys)

    assert captured.out.splitlines()[0] == \
        f"tool=p_rt_syscalls tool_version=2 trace_s={SECONDS:g}"


def test_a_thread_that_writes_fails(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("FAKE_STRACE_BUSY", str(CBS_TID))

    code, captured = run(tmp_path, capsys)

    assert thread_lines(captured)[-1] == (
        f"thread=cbs_task pid={CONSUMER} tid={CBS_TID} write=3 sendto=0 "
        f"socket=0 close=0 other_io=0 total_calls={FUTEX_CALLS + 3} "
        f"calls=futex:{FUTEX_CALLS},write:3 result=fail")
    assert code == 1


def test_other_output_and_network_calls_fail_as_other_io(
        tmp_path, capsys, monkeypatch):
    # Arrange: the fake adds openat 2, sendmsg 1 and writev 1
    monkeypatch.setenv("FAKE_STRACE_OTHER_IO", str(TT_TID))

    # Act
    code, captured = run(tmp_path, capsys)

    # Assert
    first = thread_lines(captured)[0]
    assert " write=0 sendto=0 socket=0 close=0 other_io=4 " in first
    assert first.endswith("calls=futex:500,openat:2,sendmsg:1,writev:1 "
                          "result=fail")
    assert code == 1


def test_thread_without_any_call_is_an_error_with_the_strace_status(
        tmp_path, capsys, monkeypatch):
    # Arrange: strace -c writes no table when it counted no call
    monkeypatch.setenv("FAKE_STRACE_SILENT", str(TT_TID))

    # Act
    code, captured = run(tmp_path, capsys)

    # Assert
    first, second = thread_lines(captured)
    assert first == (
        f"thread=tt_task pid={PRODUCER} tid={TT_TID} write=n/a sendto=n/a "
        "socket=n/a close=n/a other_io=n/a total_calls=n/a calls=n/a "
        "result=error detail=no_table:the_thread_made_no_call_or_the_"
        "trace_failed,strace_exit_0")
    assert second.endswith("result=pass")
    assert code == 2


def test_strace_that_cannot_attach_is_an_error(tmp_path, capsys,
                                               monkeypatch):
    monkeypatch.setenv("FAKE_STRACE_FAIL", "1")

    code, captured = run(tmp_path, capsys)

    lines = thread_lines(captured)
    assert len(lines) == 2
    assert all(line.endswith("strace_exit_1") for line in lines), lines
    assert code == 2


def test_fail_wins_over_error_in_the_exit_status(tmp_path, capsys,
                                                 monkeypatch):
    monkeypatch.setenv("FAKE_STRACE_SILENT", str(TT_TID))
    monkeypatch.setenv("FAKE_STRACE_BUSY", str(CBS_TID))

    code, _ = run(tmp_path, capsys)

    assert code == 1


def test_missing_thread_is_named_and_nothing_is_traced(tmp_path, capsys):
    code = prs.run(PRODUCER, 999, make_proc(tmp_path), strace(tmp_path),
                   tmp_path / "out", SECONDS)

    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert "cbs_task not found in pid 999" in captured.err


# ------------------------------------------------------------------ main

def test_missing_strace_says_so_and_exits_3(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(prs.shutil, "which", lambda name: None)

    code = prs.main(["--producer-pid", "1", "--consumer-pid", "2",
                     "--out-dir", str(tmp_path / "out")])

    captured = capsys.readouterr()
    assert code == 3
    assert "strace is not installed" in captured.err


def test_out_dir_is_required(tmp_path, capsys):
    code = prs.main(["--producer-pid", "1", "--consumer-pid", "2"])

    assert code == 2
    assert "--out-dir" in capsys.readouterr().err


def test_existing_out_dir_is_refused_before_anything_runs(tmp_path, capsys,
                                                          monkeypatch):
    # Arrange
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    monkeypatch.setattr(prs.shutil, "which", lambda name: "/bin/strace")

    # Act
    code = prs.main(["--producer-pid", "1", "--consumer-pid", "2",
                     "--out-dir", str(out_dir)])

    # Assert
    assert code == 2
    assert f"{out_dir} exists" in capsys.readouterr().err
    assert list(out_dir.iterdir()) == []


# ------------------------------------------------------------- the table

def test_table_without_header_is_unreadable():
    assert prs.parse_table("strace: something else\n") is None


def test_empty_file_is_unreadable():
    assert prs.parse_table("") is None


def test_table_rows_are_read_in_table_order():
    text = table((2, 0, "write"), (1, 1, "close"), (7, 0, "futex"))

    assert prs.parse_table(text) == (("write", 2), ("close", 1),
                                     ("futex", 7))


def test_table_whose_total_is_not_the_sum_of_its_rows_is_unreadable():
    text = table((2, 0, "write")).replace(
        f"{2:9d}           total", f"{3:9d}           total")

    assert prs.parse_table(text) is None


def test_table_with_an_unknown_line_inside_is_unreadable():
    text = table((2, 0, "write")).replace(DASHES, "garbage\n" + DASHES, 1)

    assert prs.parse_table(text) is None


def test_table_without_total_row_is_unreadable():
    text = HEADER + "  0.00    0.000001           1         2           " \
        "write\n" + DASHES

    assert prs.parse_table(text) is None


def test_table_with_text_after_the_total_is_unreadable():
    assert prs.parse_table(table((2, 0, "write")) + "more\n") is None


def test_table_without_the_closing_dashed_line_is_unreadable():
    # Arrange: the last row stands where the dashed line belongs, and the
    # total equals the rows above it
    text = table((2, 0, "write"), (3, 0, "futex")).replace(
        DASHES + "100.00    0.000010           1         5",
        "100.00    0.000010           1         2")

    assert prs.parse_table(text) is None


def test_lines_before_the_header_are_ignored():
    assert prs.parse_table("note\n" + table((2, 0, "futex"))) == \
        (("futex", 2),)


def test_table_without_any_call_is_an_empty_table_error():
    # Arrange: header, dashes, no row, dashes, total 0
    text = (HEADER + DASHES +
            "100.00    0.000000           0         0           total\n")

    # Act
    rows = prs.parse_table(text)
    result = prs.thread_result("tt_task", 1, 2, rows, 0)

    # Assert
    assert rows == ()
    assert result.verdict == "error"
    assert result.line.endswith(
        "result=error detail=empty_table:total_calls_0,strace_exit_0")


@pytest.mark.parametrize("percent", ["nan", "-nan"])
def test_time_columns_that_are_not_a_number_still_give_the_rows(percent):
    # Arrange: % time is nan when strace counted no time at all
    text = table((2, 0, "futex")).replace("  0.00    0.000001",
                                          f"{percent:>6}    0.000000")

    # Act
    rows = prs.parse_table(text)

    # Assert
    assert rows == (("futex", 2),)


def test_a_row_with_text_in_the_calls_column_is_unreadable():
    text = table((2, 0, "futex")).replace("        2           futex",
                                          "      nan           futex")

    assert prs.parse_table(text) is None


def test_judged_keys_and_other_io_are_summed_from_the_rows():
    rows = (("futex", 9), ("write", 2), ("pwrite64", 1), ("connect", 1),
            ("open", 1), ("sendmmsg", 1), ("pwritev", 1), ("read", 4))

    values = prs.judge(rows)

    assert values == {"write": 2, "sendto": 0, "socket": 0, "close": 0,
                      "other_io": 5, "total_calls": 20}


def test_calls_are_listed_most_frequent_first_then_by_name():
    rows = (("write", 2), ("futex", 9), ("close", 2))

    assert prs.calls_text(rows) == "futex:9,close:2,write:2"
