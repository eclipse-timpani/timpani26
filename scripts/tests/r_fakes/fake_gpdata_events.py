#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Fake gpdata_events.py for the series tests: one line on stdout, its
arguments in FAKE_SHARED/argv_gpdata_events.py.txt. Exits 1 for a file
whose name contains "bad"."""
import os
import sys
from pathlib import Path

with open(Path(os.environ["FAKE_SHARED"]) / "argv_gpdata_events.py.txt",
          "a") as out:
    out.write(" ".join(sys.argv[1:]) + "\n")
print(f"result=ok mode={sys.argv[sys.argv.index('--mode') + 1]}")
sys.exit(1 if "bad" in sys.argv[1] else 0)
