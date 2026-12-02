#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Facts from one complete timpani-n log (standard output and standard error in
one file).

The tool counts fixed log lines of timpani-n and reads the last line with the
counters of the backup replenishment
("[main] Backup replenisher stats: key=value ..."). It judges nothing: the
report is plain text, one fact per line, so that two runs can be compared
with diff. A request states which value it expects.

The matched strings are the ones in timpani-n/src (main.cpp, bpf_loader.cpp,
replenisher.cpp, replenish_report.cpp). A log of a build that does not print
a line gives 0 or "-" for it.

Usage:
    timpani_log_stats.py <log file>
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from typing import Optional, Sequence

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2

MISSING = "-"
PERCENT = 100.0

# Lines that are only counted: (key of the report, text of the log line).
COUNTED_LINES = (
    ("bpf_load_failed", "Failed to load BPF programs."),
    ("replenisher_started", "Backup replenisher started"),
    ("replenisher_probe_failed", "cannot be run on this kernel"),
    ("replenisher_start_failed", "Failed to start the backup replenisher."),
    ("replenisher_not_running", "Running without backup replenishment."),
    ("replenisher_fifo_not_applied", "[Replenisher] SCHED_FIFO priority"),
    ("tables_received", "[main] Received table: "),
    ("tt_tasks_registered", "[main] Registered task in BPF: "),
    ("cbs_tasks_registered", "[main] Registered CBS task in BPF: "),
    ("cbs_cpu_not_isolated", " is not an isolated CPU, no "),
    ("cbs_entries_rejected", "[main] CBS entry rejected"),
    ("recovery_evictions", "[main] Evicting workload "),
    ("cbs_states_deleted", "[main] Deleted CBS state "),
    ("shutdown_seen", "Shutting down..."),
)

ISOLATED_MASK = re.compile(
    r"Injecting isolated_cpu_mask=(0x[0-9a-fA-F]+) banking_enabled=(\d+)")
CBS_TASK = re.compile(
    r"\[main\] Registered CBS task in BPF: (\S+) (?:pid|tid)=(\d+) "
    r"cpu=(\d+) budget=(\d+)us period=(\d+)us")
WATCHES = re.compile(r"Backup replenisher watches (\d+) CBS server")
FAULT = re.compile(r"Fault threshold exceeded!.* dmiss_count=(\d+)")
KICK_FAILED = re.compile(r"Backup replenisher: (\d+) kick run\(s\) failed")
SLOWED_DOWN = re.compile(
    r"Backup replenisher: (\d+) time\(s\) since start a throttled CBS server")
STATS = re.compile(r"Backup replenisher stats: (.*)$")
STATS_PAIR = re.compile(r"(\w+)=(\S+)")
# Key of the stats line that counts the refills at most <limit> us late.
LATE_LE_KEY = "late_le_{limit_us}us"


@dataclass(frozen=True)
class CbsTask:
    name: str
    cpu: int
    budget_us: int
    period_us: int


@dataclass(frozen=True)
class LogFacts:
    lines_total: int
    counts: tuple                 # of (key, count), order of COUNTED_LINES
    isolated_mask: str
    banking_enabled: str
    cbs_tasks: tuple              # of CbsTask, without repeats, in log order
    watches_last: str
    faults_forwarded: int
    faults_without_dmiss: int
    kick_runs_failed_last: str
    slowed_down_last: str
    stats_lines: int
    stats: tuple                  # of (key, value) of the last stats line


def _last_group(pattern: "re.Pattern[str]", line: str,
                previous: str) -> str:
    match = pattern.search(line)
    return match.group(1) if match else previous


def collect(lines: Sequence[str]) -> LogFacts:
    """Read the facts of a log. Later lines replace earlier "last" values."""
    counts = {key: 0 for key, _ in COUNTED_LINES}
    isolated_mask = banking = watches = kick_failed = slowed = MISSING
    cbs_tasks = []
    faults = faults_without_dmiss = stats_lines = 0
    stats: tuple = ()

    for line in lines:
        for key, text in COUNTED_LINES:
            if text in line:
                counts[key] += 1
        match = ISOLATED_MASK.search(line)
        if match:
            isolated_mask, banking = match.group(1), match.group(2)
        match = CBS_TASK.search(line)
        if match:
            task = CbsTask(match.group(1), int(match.group(3)),
                           int(match.group(4)), int(match.group(5)))
            if task not in cbs_tasks:
                cbs_tasks.append(task)
        watches = _last_group(WATCHES, line, watches)
        kick_failed = _last_group(KICK_FAILED, line, kick_failed)
        slowed = _last_group(SLOWED_DOWN, line, slowed)
        match = FAULT.search(line)
        if match:
            faults += 1
            if int(match.group(1)) == 0:
                faults_without_dmiss += 1
        match = STATS.search(line)
        if match:
            stats_lines += 1
            stats = tuple(STATS_PAIR.findall(match.group(1)))

    return LogFacts(
        lines_total=len(lines),
        counts=tuple((key, counts[key]) for key, _ in COUNTED_LINES),
        isolated_mask=isolated_mask, banking_enabled=banking,
        cbs_tasks=tuple(cbs_tasks), watches_last=watches,
        faults_forwarded=faults, faults_without_dmiss=faults_without_dmiss,
        kick_runs_failed_last=kick_failed, slowed_down_last=slowed,
        stats_lines=stats_lines, stats=stats)


def late_within_pct(stats: Sequence[tuple], limit_us: int) -> Optional[float]:
    """Share of the refills that were at most limit_us late, in percent.

    The key late_le_<limit_us>us of the stats line counts every refill up
    to that limit, so nothing is added up here. None if the line has no
    refill, no key for exactly this limit, or a value that is not a number.
    """
    values = dict(stats)
    within_text = values.get(LATE_LE_KEY.format(limit_us=limit_us))
    if within_text is None:
        return None
    try:
        refills = int(values.get("refills", "0"))
        within = int(within_text)
    except ValueError:
        return None
    if refills <= 0:
        return None
    return PERCENT * within / refills


def _pct_text(value: Optional[float]) -> str:
    return MISSING if value is None else f"{value:.2f}"


def format_report(path: str, facts: LogFacts) -> str:
    out = [f"file={path}", f"lines_total={facts.lines_total}",
           f"bpf_isolated_mask={facts.isolated_mask}",
           f"bpf_banking_enabled={facts.banking_enabled}"]
    out += [f"{key}={count}" for key, count in facts.counts]
    out += [f"cbs_task {task.name} cpu={task.cpu} budget_us={task.budget_us} "
            f"period_us={task.period_us}" for task in facts.cbs_tasks]
    out += [
        f"replenisher_watches_last={facts.watches_last}",
        f"faults_forwarded={facts.faults_forwarded}",
        f"faults_forwarded_without_dmiss={facts.faults_without_dmiss}",
        f"kick_runs_failed_last={facts.kick_runs_failed_last}",
        f"slowed_down_last={facts.slowed_down_last}",
        f"stats_lines={facts.stats_lines}",
    ]
    out += [f"stats_{key}={value}" for key, value in facts.stats]
    out += [
        "late_within_100us_pct="
        + _pct_text(late_within_pct(facts.stats, 100)),
        "late_within_1000us_pct="
        + _pct_text(late_within_pct(facts.stats, 1000)),
    ]
    return "\n".join(out) + "\n"


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Facts from one complete timpani-n log.")
    parser.add_argument("log", help="timpani-n log (stdout and stderr)")
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:
        return EXIT_OK if stop.code == 0 else EXIT_USAGE

    try:
        with open(args.log, "r", encoding="utf-8", errors="replace") as log:
            lines = log.read().splitlines()
    except OSError as error:
        print(f"error: cannot read {args.log}: {error}", file=sys.stderr)
        return EXIT_ERROR

    sys.stdout.write(format_report(args.log, collect(lines)))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
