#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Fake strace for the p_rt_syscalls.py tests: takes -c -o FILE [-e EXPR]
-p TID, waits for SIGINT and then writes the summary table of strace -c
(strace 6.x layout) into FILE.

Like strace 6.x: with "-e trace=<list>" only the listed calls are counted,
and no table at all is written when no call was counted.

Every traced thread waits in futex (500 calls). The tid in
FAKE_STRACE_BUSY adds 3 write calls, the tid in FAKE_STRACE_OTHER_IO adds
openat 2, sendmsg 1 and writev 1, the tid in FAKE_STRACE_SILENT made no
call at all. FAKE_STRACE_FAIL makes it exit 1 at once with the attach
error of a missing permission. FAKE_STRACE_ARGV_LOG names a file that
gets one line per call with the arguments."""
import os
import signal
import sys
import time

DASHES = ("------ ----------- ----------- --------- --------- -------------"
          "---\n")
HEADER = "% time     seconds  usecs/call     calls    errors syscall\n" + \
    DASHES
ROW = "{:6.2f}    0.000010           3 {:9d}           {}\n"
FUTEX = (("futex", 500),)
BUSY = (("write", 3),)
OTHER_IO = (("openat", 2), ("sendmsg", 1), ("writev", 1))


def option(name):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else None


def calls_of(tid):
    if os.environ.get("FAKE_STRACE_SILENT") == tid:
        return ()
    rows = FUTEX
    if os.environ.get("FAKE_STRACE_BUSY") == tid:
        rows += BUSY
    if os.environ.get("FAKE_STRACE_OTHER_IO") == tid:
        rows += OTHER_IO
    return rows


def filtered(rows):
    expr = option("-e")
    if expr is None:
        return rows
    names = expr.split("=", 1)[1].split(",")
    return tuple(row for row in rows if row[0] in names)


def table(rows):
    if not rows:
        return ""
    total = sum(calls for _, calls in rows)
    body = "".join(ROW.format(100.0 * calls / total, calls, name)
                   for name, calls in sorted(rows, key=lambda r: -r[1]))
    return HEADER + body + DASHES + ROW.format(100.0, total, "total")


def log_argv():
    path = os.environ.get("FAKE_STRACE_ARGV_LOG")
    if path:
        with open(path, "a") as out:
            out.write(" ".join(sys.argv[1:]) + "\n")


def main():
    tid = option("-p")
    log_argv()
    if os.environ.get("FAKE_STRACE_FAIL"):
        sys.stderr.write(f"strace: attach: ptrace(PTRACE_SEIZE, {tid}): "
                         "Operation not permitted\n")
        sys.exit(1)
    stop = []
    signal.signal(signal.SIGINT, lambda *_: stop.append(1))
    while not stop:
        time.sleep(0.01)
    with open(option("-o"), "w") as out:
        out.write(table(filtered(calls_of(tid))))


if __name__ == "__main__":
    main()
