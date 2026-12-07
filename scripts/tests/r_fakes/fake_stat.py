#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Fake statistics tool: records its arguments in
FAKE_SHARED/argv_<name>.txt and prints one key. Mode: <stem>_fails."""
import os
import sys

import fakelib as fk


def main():
    name = os.path.basename(sys.argv[0])
    stem = name.rsplit(".", 1)[0]
    with open(fk.shared() / f"argv_{name}.txt", "a") as out:
        out.write(" ".join(sys.argv[1:]) + "\n")
    print(f"fake_tool={stem}")
    sys.exit(1 if fk.has(f"{stem}_fails") else 0)


if __name__ == "__main__":
    main()
