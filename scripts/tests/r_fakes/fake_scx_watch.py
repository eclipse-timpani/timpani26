#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Fake scx_watch.py: the line format of TV/scx_watch.py:90-101, reading
the fake sched_ext state file; ends on SIGTERM. Mode: scx_no_sample."""
import signal
import sys
import time

import fakelib as fk


def state():
    base = fk.root() / "sys" / "kernel" / "sched_ext"
    try:
        return (base / "state").read_text().split()[0]
    except (OSError, IndexError):
        return "-"


def line(event, value):
    return f"{event} t={time.time():.3f} state={value} ops=- enable_seq=1 " \
           "nr_rejected=0\n"


def main():
    out = open(fk.option(sys.argv, "--out"), "x")
    current = [state()]

    def finish(_num):
        out.write(line("end", state()))
        out.write("summary samples=1 changes=0\n")
        out.close()
        fk.exit_cleanly(0)

    fk.on_signals(finish, [signal.SIGTERM, signal.SIGINT])
    if fk.has("scx_no_sample"):
        fk.sleep_forever()
    out.write(line("start", current[0]))
    out.flush()

    def tick():
        now = state()
        if now != current[0]:
            current[0] = now
            out.write(line("change", now))
            out.flush()

    fk.sleep_forever(tick)


if __name__ == "__main__":
    main()
