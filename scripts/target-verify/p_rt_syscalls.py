#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Counts the I/O system calls of the two real-time threads of the example
applications (feature 008 P1: no output and no network call in a
real-time Job). It finds tt_task in the producer process and cbs_task in
the consumer process by the comm of their threads, traces each thread
alone with "strace -c -e trace=write,sendto,socket,close -p <tid>" (no -f:
only that thread) for TRACE_S seconds, and prints one line per thread:

    thread=<name> pid=<pid> tid=<tid> write=<n> sendto=<n> socket=<n>
        close=<n> result=pass|fail|error[ detail=<why>]

pass means all four counts are 0. This is not a timing run: strace stops
the thread for a short time at attach and detach.

THIS TOOL CHANGES THE SYSTEM while it runs: strace attaches to the two
threads. It needs root (ptrace) and strace; it writes only into a
temporary directory that it removes.

Usage:
    sudo p_rt_syscalls.py --producer-pid <pid> --consumer-pid <pid>

Exit status: 0 both threads pass, 1 a count is not 0, 2 usage, a thread
not found or strace failed, 3 strace is not installed.
"""

from __future__ import annotations

import argparse
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_ERROR = 2
EXIT_NO_STRACE = 3
TRACE_S = 10.0
STOP_WAIT_S = 10.0
SYSCALLS = ("write", "sendto", "socket", "close")
TARGETS = (("tt_task", "producer"), ("cbs_task", "consumer"))
HEADER_PREFIX = "% time"
# One row of the strace -c table: % time, seconds, usecs/call, calls,
# errors (may be empty), syscall.
ROW_RE = re.compile(r"^\s*[\d.]+\s+[\d.]+\s+\d+\s+(\d+)\s+"
                    r"(?:\d+\s+)?(\w+)\s*$")
NO_STRACE = ("error: strace is not installed (not found in PATH); install "
             "it, for example with 'sudo apt install strace', and run again")


def find_thread(proc: Path, pid: int, comm: str) -> Optional[int]:
    """The tid of the thread named comm in process pid, None if absent."""
    for task in sorted((proc / str(pid) / "task").glob("[0-9]*")):
        try:
            if (task / "comm").read_text().strip() == comm:
                return int(task.name)
        except OSError:
            continue
    return None


def parse_counts(text: str) -> Optional[Dict[str, int]]:
    """The calls of SYSCALLS in a strace -c table (0 if not listed); None
    if the text has no table header."""
    if not any(line.startswith(HEADER_PREFIX) for line in text.splitlines()):
        return None
    counts = {name: 0 for name in SYSCALLS}
    for line in text.splitlines():
        match = ROW_RE.match(line)
        if match is not None and match.group(2) in counts:
            counts[match.group(2)] = int(match.group(1))
    return counts


def start_trace(strace: str, tid: int, out: Path) -> subprocess.Popen:
    argv = (strace, "-c", "-o", str(out), "-e",
            "trace=" + ",".join(SYSCALLS), "-p", str(tid))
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


def result_line(name: str, pid: int, tid: int,
                counts: Optional[Dict[str, int]], status: int) -> str:
    """The counts decide; without a table (strace could not attach, or
    ended without writing it) the line is an error with the exit status
    of strace, whose value after SIGINT differs between versions."""
    head = f"thread={name} pid={pid} tid={tid}"
    if counts is None:
        return f"{head} {' '.join(f'{n}=n/a' for n in SYSCALLS)} " \
               f"result=error detail=strace_exit_{status}"
    verdict = "pass" if not any(counts.values()) else "fail"
    return f"{head} {' '.join(f'{n}={counts[n]}' for n in SYSCALLS)} " \
           f"result={verdict}"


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


def run(producer_pid: int, consumer_pid: int, proc: Path, strace: str,
        seconds: float = TRACE_S) -> int:
    threads = _threads({"producer": producer_pid,
                        "consumer": consumer_pid}, proc)
    if threads is None:
        return EXIT_ERROR
    with tempfile.TemporaryDirectory(prefix="p_rt_syscalls.") as tmp:
        outs = [Path(tmp) / f"{name}.txt" for name, _, _ in threads]
        traces = [start_trace(strace, tid, out)
                  for (_, _, tid), out in zip(threads, outs)]
        time.sleep(seconds)
        statuses = [stop_trace(process) for process in traces]
        lines = [result_line(name, pid, tid, parse_counts(_read(out)),
                             status)
                 for (name, pid, tid), out, status in
                 zip(threads, outs, statuses)]
    for line in lines:
        print(line, flush=True)
    if any(line.endswith("result=fail") for line in lines):
        return EXIT_FAIL
    if any("result=error" in line for line in lines):
        return EXIT_ERROR
    return EXIT_PASS


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Count write, sendto, socket and close of tt_task and "
                    "cbs_task with strace.")
    parser.add_argument("--producer-pid", type=int, required=True)
    parser.add_argument("--consumer-pid", type=int, required=True)
    try:
        args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    except SystemExit as stop:
        return EXIT_PASS if stop.code == 0 else EXIT_ERROR
    strace = shutil.which("strace")
    if strace is None:
        print(NO_STRACE, file=sys.stderr)
        return EXIT_NO_STRACE
    return run(args.producer_pid, args.consumer_pid, Path("/proc"), strace)


if __name__ == "__main__":
    sys.exit(main())
