#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Fake r_summary.py for the series tests: prints one summary line, with
"args=--series S --tree <t>" for series S."""
import sys

argv = sys.argv
extra = " ".join(f"{name} {argv[argv.index(name) + 1]}"
                 for name in ("--series", "--tree") if name in argv
                 and "--tree" in argv)
print(f"summary runs=0 device={argv[argv.index('--device') + 1]}"
      + (f" args={extra}" if extra else ""))
