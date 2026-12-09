#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Fake r_case.py for the series tests (runner.md 8.3).

Reads FAKE_SHARED/plan.txt, lines "<case>_<rep> <exit> <result> <flags>
[<key>=<value> | -<key>]..." (flags: four characters for
placement_S0..S3, "1", "0" or "n"; the extra words set or remove keys of
result.txt), or "<case>_<rep> sleep": sleep until SIGTERM, then exit 1
(interrupted). A run without a plan line completes (exit 0, flags 1111).
result.txt also holds registered_tids_ok=1 and scx_changes_before_stop=0
unless an extra word changes them. Creates the run directory with a
result.txt, prints two lines, and appends its arguments to
FAKE_SHARED/cases.txt (with "args=--series S --tree <t>" when given; the
run directory then carries the short commit of the tree).
"""
import os
import signal
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[3]
COMMIT7 = {"pr": "e15c350", "dev": "2487a60"}
EXTRA = ("--series", "--tree")
DEFAULT_KEYS = {"registered_tids_ok": "1", "scx_changes_before_stop": "0"}


def plan_for(key):
    path = Path(os.environ["FAKE_SHARED"]) / "plan.txt"
    lines = path.read_text().splitlines() if path.exists() else []
    for line in lines:
        parts = line.split()
        if parts and parts[0] == key:
            return parts[1:]
    return ["0", "completed", "1111"]


def extra_keys(words):
    keys = dict(DEFAULT_KEYS)
    for word in words:
        if word.startswith("-"):
            keys.pop(word[1:], None)
        else:
            key, _, value = word.partition("=")
            keys[key] = value
    return [f"{key}={value}" for key, value in keys.items()]


def write_result(run_dir, result, flags, words=()):
    run_dir.mkdir()
    keys = [f"placement_S{k}_ok={'n/a' if c == 'n' else c}"
            for k, c in enumerate(flags)]
    reason = "none" if result == "completed" else "fake"
    (run_dir / "result.txt").write_text(
        "\n".join(keys + extra_keys(words) +
                  [f"reason={reason}", f"result={result}"]) + "\n")


def main():
    args = sys.argv[1:]
    device = args[args.index("--device") + 1]
    case = args[args.index("--case") + 1]
    rep = args[args.index("--rep") + 1]
    tree = args[args.index("--tree") + 1] if "--tree" in args else "pr"
    extra = " ".join(f"{name} {args[args.index(name) + 1]}"
                     for name in EXTRA if name in args)
    with open(Path(os.environ["FAKE_SHARED"]) / "cases.txt", "a") as out:
        out.write(f"{case} {rep} euid={os.geteuid()}"
                  + (f" args={extra}" if extra else "") + "\n")
    plan = plan_for(f"{case}_{rep}")
    run_dir = BASE / "out" / "r" / f"{device}_{COMMIT7[tree]}_{case}_{rep}"
    print(f"fake r_case {case} {rep}", flush=True)
    if plan[0] == "sleep":
        stop = []
        signal.signal(signal.SIGTERM, lambda *_: stop.append(1))
        while not stop:
            time.sleep(0.02)
        write_result(run_dir, "interrupted", "1nnn")
        print("result=interrupted", flush=True)
        sys.exit(1)
    exit_code, result, flags = plan[:3]
    if result != "none":
        write_result(run_dir, result, flags, plan[3:])
    print(f"result={result}", flush=True)
    sys.exit(int(exit_code))


if __name__ == "__main__":
    main()
