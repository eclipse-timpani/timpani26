#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Did the TT releases go on while the log of timpani-n was slow or stuck?

Usage:
    check_log_target.py RUN_DIR...

Prints one line per run of run_case.sh (issue #130) and two checks:
  check_releases    the run is complete, timpani-n locked its memory, no
                    release was skipped and no job started 1 ms or more after
                    its release. "file": the log was on ext4. "stuck": the log
                    was held for HOLD_MIN_S seconds or more.
  check_statistics  every release that the deadline monitor counted is in a
                    jitter report or was counted as dropped (the last 999 can
                    be missing).
Exit status: 0 both pass for every run, 1 otherwise, 2 usage.
"""

import re
import sys
from pathlib import Path

from analyze import run_summary

HOLD_MIN_S = 55
REPORT_SAMPLES = 1000
REPORT = "Timer Master Wakeup Jitter"
DROPPED = re.compile(r"\] (\d+) jitter sample\(s\) dropped")


def held_seconds(runner_log):
    times = dict((text, float(at)) for at, text in re.findall(
        r"^(\d+\.\d+) (log held|log released)$", runner_log, re.M))
    if len(times) != 2:
        return 0.0
    return times["log released"] - times["log held"]


def read(path):
    return path.read_text(errors="replace") if path.exists() else ""


def check_run(run_dir):
    run = run_summary(run_dir)
    env, tt = run["env"], run.get("tt") or {}
    n_log = read(run_dir / "n.log")
    target = env.get("n_stdout", "?")
    row = {
        "result": run["result"],
        "commit": env.get("commit", "?")[:7],
        "stdout": target,
        "out_fs": env.get("out_fs", "?"),
        "held_s": round(held_seconds(read(run_dir / "runner.log")), 1),
        "memory_locked": int((run.get("n") or {}).get("memory_locked", False)),
        "jobs": tt.get("jobs", 0),
        "skipped": tt.get("skipped_releases"),
        "late_starts_1ms": tt.get("jitter_ge_limit"),
        "start_delay_max_us": tt.get("jitter_max_us"),
        "late_jobs": tt.get("late_jobs"),
        "released": ((run.get("n") or {}).get("tt_counters") or {}).get(
            "released", 0),
        "reports": n_log.count(REPORT),
        "dropped": sum(int(n) for n in DROPPED.findall(n_log)),
    }
    complete = row["result"] == "completed" and tt.get("complete", False)
    target_ok = {"file": row["out_fs"] == "ext4",
                 "stuck": row["held_s"] >= HOLD_MIN_S}.get(target, False)
    releases = (complete and target_ok and row["memory_locked"] == 1
                and row["skipped"] == 0 and row["late_starts_1ms"] == 0)
    seen = row["reports"] * REPORT_SAMPLES + row["dropped"]
    statistics = (complete and row["released"] >= row["jobs"]
                  and seen > row["released"] - REPORT_SAMPLES)
    row["check_releases"] = "pass" if releases else "fail"
    row["check_statistics"] = "pass" if statistics else "fail"
    return row


def main(argv):
    if not argv or not all(Path(arg).is_dir() for arg in argv):
        print(__doc__, file=sys.stderr)
        return 2
    rows = [(Path(arg), check_run(Path(arg))) for arg in argv]
    for path, row in rows:
        print(f"{path.parent.name}/{path.name}",
              " ".join(f"{key}={value}" for key, value in row.items()))
    good = all(row[key] == "pass" for _, row in rows
               for key in ("check_releases", "check_statistics"))
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
