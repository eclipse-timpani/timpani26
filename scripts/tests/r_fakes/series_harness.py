#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Run r_series.run_series in a tree built by the test, as its own
process, so that a test can send it SIGTERM. Usage: series_harness.py
<tmp>. The series lines go to stdout."""
import sys
from pathlib import Path

import series_world as sw

import r_series  # noqa: E402  (path set by world)


def main() -> int:
    base = Path(sys.argv[1])
    deps, _, _ = sw.deps(base, emit=lambda line: print(line, flush=True))
    return r_series.run_series("b1", deps)


if __name__ == "__main__":
    sys.exit(main())
