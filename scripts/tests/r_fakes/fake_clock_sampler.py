#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Fake clock_sampler.py (misc.md 2.4-2.5): header lines, then "sample ..."
lines; a summary on SIGTERM. Modes: clock_no_sample, clock_exits_in_window."""
import signal
import sys
import time

import fakelib as fk

SAMPLE_S = 0.1
EXITS_AFTER_S = 0.4


def main():
    out = open(fk.option(sys.argv, "--out"), "x")
    count = [0]

    def finish(_num):
        out.write(f"summary samples={count[0]}\n")
        out.close()
        fk.exit_cleanly(0)

    fk.on_signals(finish, [signal.SIGTERM])
    out.write("clock_sampler_version=1\ncpus=" +
              fk.option(sys.argv, "--cpus") + "\n")
    out.flush()
    started = None
    while True:
        if not fk.has("clock_no_sample"):
            count[0] += 1
            out.write(f"sample t_rt_ns={time.time_ns()} t_mono_ns="
                      f"{time.monotonic_ns()} realtime_minus_monotonic_ns=1 "
                      "read_window_ns=100 temp_mc=40000\n")
            out.flush()
        if fk.has("clock_exits_in_window") and \
                (fk.shared() / "applied_1").exists():
            started = started or time.monotonic()
            if time.monotonic() - started > EXITS_AFTER_S:
                fk.exit_cleanly(3)
        time.sleep(SAMPLE_S)


if __name__ == "__main__":
    main()
