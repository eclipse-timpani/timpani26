#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Fake scripts/mock_pullpiri.py: prints the success line of
mock_pullpiri.py:170 for every workload of --config, writes their ids to
FAKE_SHARED/injected, exits 0. Mode: mock_fails (exit 1)."""
import re
import sys

import fakelib as fk


def main():
    config = fk.option(sys.argv, "--config")
    ids = re.findall(r"workload_id:\s*(\S+)", open(config).read())
    fk.say("Connecting to 127.0.0.1:50052 as fakehost")
    if fk.has("mock_fails"):
        fk.say("error: the request failed", sys.stderr)
        sys.exit(1)
    for workload_id in ids:
        fk.say(f"Success for '{workload_id}' (status=0)")
    fk.atomic_write(fk.shared() / "injected", " ".join(ids) + "\n")


if __name__ == "__main__":
    main()
