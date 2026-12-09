#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Fake strace for the p_rt_syscalls.py tests: takes -c -o FILE -e EXPR
-p TID, waits for SIGINT and then writes the summary table of strace -c
(strace 6.x layout) into FILE. The tid listed in FAKE_STRACE_BUSY makes
3 write calls; FAKE_STRACE_FAIL makes it exit 1 at once with the attach
error of a missing permission."""
import os
import signal
import sys
import time

HEADER = ("% time     seconds  usecs/call     calls    errors syscall\n"
          "------ ----------- ----------- --------- --------- -------------"
          "---\n")
ROW = "{:6.2f}    0.000010           3 {:9d}           {}\n"


def option(name):
    return sys.argv[sys.argv.index(name) + 1]


def table(busy):
    rows = ROW.format(100.0, 3, "write") if busy else ""
    total = ROW.format(100.0, 3 if busy else 0, "total")
    return HEADER + rows + HEADER.splitlines()[1] + "\n" + total


def main():
    tid = option("-p")
    if os.environ.get("FAKE_STRACE_FAIL"):
        sys.stderr.write(f"strace: attach: ptrace(PTRACE_SEIZE, {tid}): "
                         "Operation not permitted\n")
        sys.exit(1)
    busy = os.environ.get("FAKE_STRACE_BUSY") == tid
    stop = []
    signal.signal(signal.SIGINT, lambda *_: stop.append(1))
    while not stop:
        time.sleep(0.01)
    with open(option("-o"), "w") as out:
        out.write(table(busy))


if __name__ == "__main__":
    main()
