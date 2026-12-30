#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Counts the system calls of the two real-time threads of the example
applications (feature 008 P1: no output and no network call in a
real-time Job). Version 2.

It finds tt_task in the producer process and cbs_task in the consumer
process by the comm of their threads and traces each thread alone with
"strace -c -o <out-dir>/strace_<thread>.txt -p <tid>" (no -e: every
system call; no -f: only that thread) for TRACE_S seconds. Both threads
wait in a futex call every period or Event, so a table exists whenever
the trace worked; strace -c writes no table when it counted no call.
It prints, and writes into <out-dir>/result.txt:

    tool=p_rt_syscalls tool_version=2 trace_s=<s>
    thread=<name> pid=<pid> tid=<tid> write=<n> sendto=<n> socket=<n>
        close=<n> other_io=<n> total_calls=<n> calls=<name>:<n>,...
        result=pass|fail|error[ detail=<why>]

other_io is the sum of writev, pwrite64, pwritev, sendmsg, sendmmsg,
connect, openat and open. calls lists every row of the table, most
frequent first (a record). pass: a table with total_calls at least 1 and
the four judged calls and other_io all 0. fail: one of them above 0.
error: no readable table (the thread made no call at all, or the trace
failed; the detail names the exit status of strace). This is not a
timing run: strace stops the thread for a short time at attach and
detach.

THIS TOOL CHANGES THE SYSTEM while it runs: strace attaches to the two
threads. It needs root (ptrace) and strace; it writes only into
--out-dir, which must not exist (the tool creates it).

Usage:
    sudo p_rt_syscalls.py --producer-pid <pid> --consumer-pid <pid>
        --out-dir <dir>

Exit status: 0 both threads pass, 1 a count is not 0, 2 usage, the out
directory exists, a thread not found or no table, 3 strace is not
installed.
"""

from __future__ import annotations

import argparse
import re
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

TOOL_NAME = "p_rt_syscalls"
TOOL_VERSION = "2"
EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_ERROR = 2
EXIT_NO_STRACE = 3
TRACE_S = 10.0
STOP_WAIT_S = 10.0
SYSCALLS = ("write", "sendto", "socket", "close")
OTHER_IO = ("writev", "pwrite64", "pwritev", "sendmsg", "sendmmsg",
            "connect", "openat", "open")
OTHER_IO_KEY = "other_io"
TOTAL_KEY = "total_calls"
JUDGED_KEYS = SYSCALLS + (OTHER_IO_KEY,)
TARGETS = (("tt_task", "producer"), ("cbs_task", "consumer"))
OUT_PREFIX = "strace_"
RESULT_FILE = "result.txt"
NA = "n/a"
PASS, FAIL, ERROR = "pass", "fail", "error"
HEADER_PREFIX = "% time"
TOTAL_NAME = "total"
DASH_RE = re.compile(r"^-+( +-+)+\s*$")
# One row of the strace -c table: % time, seconds, usecs/call, calls,
# errors (may be empty), syscall. % time may be nan or -nan (printf of
# 0/0 when strace counted no time at all); it is not judged.
ROW_RE = re.compile(r"^\s*(?:[\d.]+|-?nan)\s+[\d.]+\s+\d+\s+(\d+)\s+"
                    r"(?:\d+\s+)?(\w+)\s*$")
NO_TABLE = "no_table:the_thread_made_no_call_or_the_trace_failed"
EMPTY_TABLE = "empty_table:total_calls_0"
NO_STRACE = ("error: strace is not installed (not found in PATH); install "
             "it, for example with 'sudo apt install strace', and run again")
Rows = Tuple[Tuple[str, int], ...]


@dataclass(frozen=True)
class ThreadResult:
    verdict: str
    line: str


def find_thread(proc: Path, pid: int, comm: str) -> Optional[int]:
    """The tid of the thread named comm in process pid, None if absent."""
    for task in sorted((proc / str(pid) / "task").glob("[0-9]*")):
        try:
            if (task / "comm").read_text().strip() == comm:
                return int(task.name)
        except OSError:
            continue
    return None


# ------------------------------------------------------------- the table

def _table_lines(text: str) -> Optional[List[str]]:
    """The lines from the header on, without trailing blank lines; None
    without a header."""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines)
                  if line.startswith(HEADER_PREFIX)), None)
    if start is None:
        return None
    body = lines[start:]
    while body and not body[-1].strip():
        body = body[:-1]
    return body


def _rows(lines: Sequence[str]) -> Optional[Rows]:
    """(name, calls) of each row line; None if one line is not a row."""
    matches = [ROW_RE.match(line) for line in lines]
    if any(match is None for match in matches):
        return None
    return tuple((m.group(2), int(m.group(1))) for m in matches)


def parse_table(text: str) -> Optional[Rows]:
    """The rows of a strace -c table, in table order. Strict: header,
    dashed line, rows, dashed line, a total row equal to the sum of the
    rows, nothing after it. None for anything else."""
    lines = _table_lines(text)
    if lines is None or len(lines) < 4:
        return None
    if not DASH_RE.match(lines[1]) or not DASH_RE.match(lines[-2]):
        return None
    rows = _rows(lines[2:-2])
    total = _rows(lines[-1:])
    if rows is None or total is None or total[0][0] != TOTAL_NAME:
        return None
    if any(name == TOTAL_NAME for name, _ in rows):
        return None
    if sum(calls for _, calls in rows) != total[0][1]:
        return None
    return rows


def judge(rows: Rows) -> Dict[str, int]:
    """The four judged calls, other_io and total_calls of the rows."""
    found = dict(rows)
    values = {name: found.get(name, 0) for name in SYSCALLS}
    return {**values,
            OTHER_IO_KEY: sum(found.get(name, 0) for name in OTHER_IO),
            TOTAL_KEY: sum(calls for _, calls in rows)}


def calls_text(rows: Rows) -> str:
    """name:calls of every row, most frequent first, then by name."""
    ordered = sorted(rows, key=lambda row: (-row[1], row[0]))
    return ",".join(f"{name}:{calls}" for name, calls in ordered) or "-"


# ------------------------------------------------------------ the lines

def thread_result(name: str, pid: int, tid: int, rows: Optional[Rows],
                  status: int) -> ThreadResult:
    """The rows decide; without a table the line is an error with the
    exit status of strace, whose value after SIGINT differs between
    versions."""
    head = f"thread={name} pid={pid} tid={tid}"
    if rows is None or not rows:
        keys = " ".join(f"{key}={NA}" for key in
                        JUDGED_KEYS + (TOTAL_KEY, "calls"))
        why = NO_TABLE if rows is None else EMPTY_TABLE
        return ThreadResult(ERROR, f"{head} {keys} result={ERROR} "
                                   f"detail={why},strace_exit_{status}")
    values = judge(rows)
    verdict = FAIL if any(values[key] for key in JUDGED_KEYS) else PASS
    keys = " ".join(f"{key}={values[key]}" for key in
                    JUDGED_KEYS + (TOTAL_KEY,))
    return ThreadResult(verdict, f"{head} {keys} calls={calls_text(rows)} "
                                 f"result={verdict}")


def exit_status(results: Sequence[ThreadResult]) -> int:
    verdicts = [result.verdict for result in results]
    if FAIL in verdicts:
        return EXIT_FAIL
    if ERROR in verdicts:
        return EXIT_ERROR
    return EXIT_PASS


def version_line(seconds: float) -> str:
    return (f"tool={TOOL_NAME} tool_version={TOOL_VERSION} "
            f"trace_s={seconds:g}")


# ---------------------------------------------------------------- strace

def start_trace(strace: str, tid: int, out: Path) -> subprocess.Popen:
    argv = (strace, "-c", "-o", str(out), "-p", str(tid))
    return subprocess.Popen(argv, stdout=subprocess.DEVNULL)  # stderr shown


def stop_trace(process: subprocess.Popen) -> int:
    """SIGINT makes strace detach and write its table; kill if it hangs."""
    if process.poll() is None:
        process.send_signal(signal.SIGINT)
    try:
        return process.wait(timeout=STOP_WAIT_S)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        return -signal.SIGKILL


def _read(path: Path) -> str:
    try:
        return path.read_text(errors="replace")
    except OSError:
        return ""


def _threads(pids: Dict[str, int], proc: Path
             ) -> Optional[List[Tuple[str, int, int]]]:
    found = []
    for name, role in TARGETS:
        tid = find_thread(proc, pids[role], name)
        if tid is None:
            print(f"error: thread {name} not found in pid {pids[role]}",
                  file=sys.stderr)
            return None
        found.append((name, pids[role], tid))
    return found


def _trace_all(threads: Sequence[Tuple[str, int, int]], strace: str,
               out_dir: Path, seconds: float) -> List[ThreadResult]:
    outs = [out_dir / f"{OUT_PREFIX}{name}.txt" for name, _, _ in threads]
    traces = [start_trace(strace, tid, out)
              for (_, _, tid), out in zip(threads, outs)]
    time.sleep(seconds)
    statuses = [stop_trace(process) for process in traces]
    return [thread_result(name, pid, tid, parse_table(_read(out)), status)
            for (name, pid, tid), out, status in
            zip(threads, outs, statuses)]


def _report(lines: Sequence[str], out_dir: Path) -> None:
    text = "".join(line + "\n" for line in lines)
    sys.stdout.write(text)
    sys.stdout.flush()
    try:
        (out_dir / RESULT_FILE).write_text(text)
    except OSError as exc:
        print(f"error: cannot write {out_dir / RESULT_FILE}: "
              f"{exc.strerror or exc}", file=sys.stderr)


def run(producer_pid: int, consumer_pid: int, proc: Path, strace: str,
        out_dir: Path, seconds: float = TRACE_S) -> int:
    """Trace both threads into out_dir (created here, parents too)."""
    threads = _threads({"producer": producer_pid,
                        "consumer": consumer_pid}, proc)
    if threads is None:
        return EXIT_ERROR
    try:
        out_dir.mkdir(parents=True)
    except OSError as exc:
        print(f"error: cannot create {out_dir}: {exc.strerror or exc}",
              file=sys.stderr)
        return EXIT_ERROR
    results = _trace_all(threads, strace, out_dir, seconds)
    _report([version_line(seconds)] + [r.line for r in results], out_dir)
    return exit_status(results)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Count every system call of tt_task and cbs_task with "
                    "strace -c; judge write, sendto, socket, close and "
                    "other output and network calls.")
    parser.add_argument("--producer-pid", type=int, required=True)
    parser.add_argument("--consumer-pid", type=int, required=True)
    parser.add_argument("--out-dir", type=Path, required=True,
                        help="new directory for the strace outputs and "
                             "result.txt (must not exist)")
    try:
        args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    except SystemExit as stop:
        return EXIT_PASS if stop.code == 0 else EXIT_ERROR
    if args.out_dir.exists():
        print(f"error: {args.out_dir} exists", file=sys.stderr)
        return EXIT_ERROR
    strace = shutil.which("strace")
    if strace is None:
        print(NO_STRACE, file=sys.stderr)
        return EXIT_NO_STRACE
    return run(args.producer_pid, args.consumer_pid, Path("/proc"), strace,
               args.out_dir)


if __name__ == "__main__":
    sys.exit(main())
