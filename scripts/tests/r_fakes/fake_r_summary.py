#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Fake r_summary.py for the series tests: prints one summary line."""
import sys

print(f"summary runs=0 device={sys.argv[sys.argv.index('--device') + 1]}")
