#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Fake r_place_exec.py: append the own PID to --procs, pass the CPU list
to the program in FAKE_CPUS, exec the program (runner.md 8.1)."""
import os
import sys


def main():
    argv = sys.argv[1:]
    split = argv.index("--")
    options, command = argv[:split], argv[split + 1:]
    procs = options[options.index("--procs") + 1]
    cpus = options[options.index("--cpus") + 1]
    with open(procs, "a") as out:
        out.write(f"{os.getpid()}\n")
    os.environ["FAKE_CPUS"] = cpus
    os.execv(command[0], command)


if __name__ == "__main__":
    main()
