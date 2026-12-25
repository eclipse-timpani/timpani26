#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Run r_case.run_case in a world built by the test, as its own process, so
that a test can send it SIGTERM or SIGHUP (runner.md 8.2).

Usage: case_harness.py <tmp> <mode> <case> <device>
"""
import sys
from pathlib import Path

import world as fw

import r_case  # noqa: E402  (path set by world)


def main() -> int:
    base, mode, case, device = sys.argv[1:5]
    world = fw.load_world(Path(base), mode, device)
    kernel = fw.FakeKernel(world)
    kernel.start()
    try:
        return r_case.run_case(r_case.CaseArgs(device, case, 1),
                               fw.make_deps(world))
    finally:
        kernel.stop()


if __name__ == "__main__":
    sys.exit(main())
