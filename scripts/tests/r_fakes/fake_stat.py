#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Fake statistics tool: records its arguments in
FAKE_SHARED/argv_<name>.txt and prints one key. Modes: <stem>_fails;
stats_no_stall (also the keys of the series S stall rule with values that
pass it)."""
import os
import sys

import fakelib as fk


def main():
    name = os.path.basename(sys.argv[0])
    stem = name.rsplit(".", 1)[0]
    with open(fk.shared() / f"argv_{name}.txt", "a") as out:
        out.write(" ".join(sys.argv[1:]) + "\n")
    print(f"fake_tool={stem}")
    if fk.has("stats_no_stall"):
        print("p_period_ms_max=20.08")
        print("tt_dmiss_lines_in_window=0")
    sys.exit(1 if fk.has(f"{stem}_fails") else 0)


if __name__ == "__main__":
    main()
