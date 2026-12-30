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
replenisher.cpp, replenish_report.cpp, fault_monitor.cpp, l2_cpu_check.h,
tt_miss_reporter.cpp). A log of a build that does not print a line gives 0
or "-" for it.

With --window START END (unix seconds) the DMISS lines of FaultMonitor are
also counted by the case runner's stamp ("<unix seconds> <line>", r_proc):
tt_dmiss_lines_in_window (the three DMISS lines stamped in [START, END]) and
tt_dmiss_threshold_before_window (Threshold lines stamped before START and
not before the last "Received table" line before START: a table apply
clears the DMISS state of FaultMonitor, main.cpp:814), and
be_gap_ms_max_in_window (series S): the longest time between two
BUDGET_EXCEED fault lines ("Fault threshold exceeded! ... dmiss_count=0")
stamped in [START, END], n/a with fewer than two such lines.
Unstamped lines are not used for these keys. Without the option all three
are n/a. cbs_budget_us_last / cbs_period_us_last come from the last CBS
registration line, n/a without one.

The lines of the Deadline Miss Monitor (feature 013, tt_miss_reporter.cpp
at 4ae62c2) give the tt_* keys: the sums over the "TT final counters:"
lines printed at stop (one per task), tt_missed = late + expired, tt_open =
released minus every counter that closes a release (releases that had no
verdict yet at the stop), and the scan counters of the monitor. They are
"-" without the line. tt_dmiss_first_unix and tt_dmiss_threshold_first_unix
are the runner's stamps of the first DMISS line and of the first "Threshold
exceeded" line of FaultMonitor in the whole log, n/a without a stamped one.

Usage:
    timpani_log_stats.py <log file> [--window START END]
"""

from __future__ import annotations

import argparse
import dataclasses
import math
import re
import sys
from dataclasses import dataclass
from typing import Optional, Sequence, Tuple

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2

MISSING = "-"
NA = "n/a"
PERCENT = 100.0
MS_PER_S = 1000.0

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
    # l2_cpu_check.h l2_not_bound_line: one line per task and cause
    ("l2_not_bound_lines", "[main] L2 task not bound: "),
    # main.cpp run_late_binding_scan: one line per re-apply of the table
    ("late_binding_found_lines", "[main] Late binding: found "),
    ("recovery_evictions", "[main] Evicting workload "),
    ("cbs_states_deleted", "[main] Deleted CBS state "),
    ("shutdown_seen", "Shutting down..."),
    # fault_monitor.cpp:100, 108, 92 and main.cpp:725 (bundle B, C2)
    ("tt_dmiss_within_limit", "[FaultMonitor] Dmiss within limit: "),
    ("tt_dmiss_no_limit", "[FaultMonitor] Dmiss (no limit configured): "),
    ("tt_dmiss_threshold", "[FaultMonitor] Threshold exceeded: "),
    ("fault_lines", "Fault threshold exceeded!"),
    # tt_miss_reporter.cpp:138 and main.cpp:75 at 4ae62c2 (feature 013)
    ("tt_counter_lines", "[TtMissReporter] TT counters: "),
    ("memory_locked", "[main] memory locked: mlockall("),
    # tt_dmiss_decision.h tt_dmiss_not_reported_line and fault_send_result.h
    # fault_not_sent_line (PR #121); not part of the DMISS keys below
    ("tt_dmiss_not_reported", "[FaultMonitor] Dmiss not reported: "),
    ("fault_reports_not_sent", "[main] Fault report not sent: "),
)
# The DMISS lines counted in the window, and the one that ends the reports
# of a workload (fault_monitor.cpp:83-98).
DMISS_KEYS = ("tt_dmiss_within_limit", "tt_dmiss_no_limit",
              "tt_dmiss_threshold")
DMISS_TEXTS = tuple(text for key, text in COUNTED_LINES if key in DMISS_KEYS)
THRESHOLD_TEXT = dict(COUNTED_LINES)["tt_dmiss_threshold"]
TABLE_TEXT = dict(COUNTED_LINES)["tables_received"]
# The stamp the case runner writes in front of each line; the same format
# as STAMP_RE in r_proc.py:35 (copied so that this tool stays standalone).
STAMP_RE = re.compile(r"^(\d+\.\d{6}) (.*)$")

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
# tt_miss_reporter.cpp:141-180 at 4ae62c2 (log_counters, log_final).
TT_FINAL = re.compile(
    r"\[TtMissReporter\] TT final counters: .*released=(\d+) on_time=(\d+) "
    r"late=(\d+) expired=(\d+) unjudged=(\d+) closed_by_update=(\d+) "
    r"unbound=(\d+)")
TT_SCANS = re.compile(
    r"\[TtMissReporter\] TT monitor: scans=(\d+) scan_overrun=(\d+)")
# Key of the stats line that counts the refills at most <limit> us late.
LATE_LE_KEY = "late_le_{limit_us}us"


@dataclass(frozen=True)
class CbsTask:
    name: str
    cpu: int
    budget_us: int
    period_us: int


@dataclass(frozen=True)
class TtCounters:
    """The counters of one "TT final counters:" line, or their sums."""
    released: int
    on_time: int
    late: int
    expired: int
    unjudged: int
    closed_by_update: int
    unbound: int

    @property
    def missed(self) -> int:
        return self.late + self.expired

    @property
    def open(self) -> int:
        return self.released - (self.on_time + self.missed + self.unjudged
                                + self.closed_by_update + self.unbound)


@dataclass(frozen=True)
class TtFacts:
    final_lines: int
    counters: Optional[TtCounters]    # sums of the final lines, None: none
    scans: str
    scan_overrun: str
    dmiss_first_unix: str
    threshold_first_unix: str


@dataclass(frozen=True)
class LogFacts:
    lines_total: int
    counts: tuple                 # of (key, count), order of COUNTED_LINES
    isolated_mask: str
    banking_enabled: str
    cbs_tasks: tuple              # of CbsTask, without repeats, in log order
    cbs_last: Optional[CbsTask]   # the last registration line, None: none
    watches_last: str
    faults_forwarded: int
    faults_without_dmiss: int
    kick_runs_failed_last: str
    slowed_down_last: str
    stats_lines: int
    stats: tuple                  # of (key, value) of the last stats line
    tt: TtFacts


@dataclass(frozen=True)
class WindowFacts:
    dmiss_in_window: str
    threshold_before_window: str
    be_gap_ms_max: str = NA


NO_WINDOW = WindowFacts(NA, NA)


def _last_group(pattern: "re.Pattern[str]", line: str,
                previous: str) -> str:
    match = pattern.search(line)
    return match.group(1) if match else previous


def _first_stamp(lines: Sequence[str], texts: Sequence[str]) -> str:
    """Stamp of the first stamped line with one of the texts, n/a without
    one."""
    for line in lines:
        stamped = parse_stamped(line)
        if stamped is not None and any(text in stamped[1] for text in texts):
            return f"{stamped[0]:.6f}"
    return NA


def tt_facts(lines: Sequence[str]) -> TtFacts:
    """The facts of the Deadline Miss Monitor; the last scan line wins."""
    finals = [tuple(map(int, match.groups()))
              for match in map(TT_FINAL.search, lines) if match]
    scans = [match.groups() for match in map(TT_SCANS.search, lines) if match]
    counters = TtCounters(*map(sum, zip(*finals))) if finals else None
    last = scans[-1] if scans else (MISSING, MISSING)
    return TtFacts(
        final_lines=len(finals), counters=counters, scans=last[0],
        scan_overrun=last[1], dmiss_first_unix=_first_stamp(lines,
                                                            DMISS_TEXTS),
        threshold_first_unix=_first_stamp(lines, (THRESHOLD_TEXT,)))


def collect(lines: Sequence[str]) -> LogFacts:
    """Read the facts of a log. Later lines replace earlier "last" values."""
    counts = {key: 0 for key, _ in COUNTED_LINES}
    isolated_mask = banking = watches = kick_failed = slowed = MISSING
    cbs_tasks = []
    cbs_last: Optional[CbsTask] = None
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
            cbs_last = task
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
        cbs_tasks=tuple(cbs_tasks), cbs_last=cbs_last,
        watches_last=watches,
        faults_forwarded=faults, faults_without_dmiss=faults_without_dmiss,
        kick_runs_failed_last=kick_failed, slowed_down_last=slowed,
        stats_lines=stats_lines, stats=stats, tt=tt_facts(lines))


def parse_stamped(line: str) -> Optional[Tuple[float, str]]:
    """(stamp, text) of a stamped line, None for an unstamped one."""
    match = STAMP_RE.match(line)
    if match is None:
        return None
    return float(match.group(1)), match.group(2)


def _last_table_before(stamped: Sequence[Tuple[float, str]],
                       start: float) -> float:
    """Stamp of the last table received before start, -inf without one."""
    tables = [t for t, text in stamped if t < start and TABLE_TEXT in text]
    return max(tables, default=-math.inf)


def be_gap_ms_max(stamped: Sequence[Tuple[float, str]], start: float,
                  end: float) -> str:
    """Longest time between two BUDGET_EXCEED fault lines (a fault line
    with dmiss_count=0) stamped in [start, end]; n/a with fewer than two."""
    stamps = []
    for t, text in stamped:
        match = FAULT.search(text)
        if match and int(match.group(1)) == 0 and start <= t <= end:
            stamps.append(t)
    if len(stamps) < 2:
        return NA
    ordered = sorted(stamps)
    gaps = (b - a for a, b in zip(ordered, ordered[1:]))
    return f"{max(gaps) * MS_PER_S:.3f}"


def window_facts(lines: Sequence[str],
                 window: Optional[Tuple[float, float]]) -> WindowFacts:
    """DMISS lines stamped in [start, end] and Threshold lines stamped
    before start but not before the last table received before start;
    NO_WINDOW without a window. Unstamped lines are skipped."""
    if window is None:
        return NO_WINDOW
    start, end = window
    stamped = [p for p in map(parse_stamped, lines) if p is not None]
    reset = _last_table_before(stamped, start)
    inside = before = 0
    for t, text in stamped:
        if not any(dmiss in text for dmiss in DMISS_TEXTS):
            continue
        inside += int(start <= t <= end)
        before += int(reset <= t < start and THRESHOLD_TEXT in text)
    return WindowFacts(str(inside), str(before),
                       be_gap_ms_max(stamped, start, end))


def _cbs_last_lines(task: Optional[CbsTask]) -> Tuple[str, str]:
    if task is None:
        return f"cbs_budget_us_last={NA}", f"cbs_period_us_last={NA}"
    return (f"cbs_budget_us_last={task.budget_us}",
            f"cbs_period_us_last={task.period_us}")


def _tt_lines(tt: TtFacts) -> Tuple[str, ...]:
    keys = tuple(field.name for field in dataclasses.fields(TtCounters)) + (
        "missed", "open")
    counters = tuple(f"tt_{key}={getattr(tt.counters, key, MISSING)}"
                     for key in keys)
    return (f"tt_final_lines={tt.final_lines}",) + counters + (
        f"tt_scans={tt.scans}", f"tt_scan_overrun={tt.scan_overrun}",
        f"tt_dmiss_first_unix={tt.dmiss_first_unix}",
        f"tt_dmiss_threshold_first_unix={tt.threshold_first_unix}")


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


def format_report(path: str, facts: LogFacts,
                  window: WindowFacts = NO_WINDOW) -> str:
    out = [f"file={path}", f"lines_total={facts.lines_total}",
           f"bpf_isolated_mask={facts.isolated_mask}",
           f"bpf_banking_enabled={facts.banking_enabled}"]
    out += [f"{key}={count}" for key, count in facts.counts]
    out += [f"cbs_task {task.name} cpu={task.cpu} budget_us={task.budget_us} "
            f"period_us={task.period_us}" for task in facts.cbs_tasks]
    out += _cbs_last_lines(facts.cbs_last)
    out += [
        f"replenisher_watches_last={facts.watches_last}",
        f"faults_forwarded={facts.faults_forwarded}",
        f"faults_forwarded_without_dmiss={facts.faults_without_dmiss}",
        f"kick_runs_failed_last={facts.kick_runs_failed_last}",
        f"slowed_down_last={facts.slowed_down_last}",
        f"stats_lines={facts.stats_lines}",
        f"tt_dmiss_lines_in_window={window.dmiss_in_window}",
        f"tt_dmiss_threshold_before_window={window.threshold_before_window}",
        f"be_gap_ms_max_in_window={window.be_gap_ms_max}",
    ]
    out += _tt_lines(facts.tt)
    out += [f"stats_{key}={value}" for key, value in facts.stats]
    out += [
        "late_within_100us_pct="
        + _pct_text(late_within_pct(facts.stats, 100)),
        "late_within_1000us_pct="
        + _pct_text(late_within_pct(facts.stats, 1000)),
    ]
    return "\n".join(out) + "\n"


def _parse_args(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    """The arguments; SystemExit on a usage error or --help."""
    parser = argparse.ArgumentParser(
        description="Facts from one complete timpani-n log.")
    parser.add_argument("log", help="timpani-n log (stdout and stderr)")
    parser.add_argument("--window", nargs=2, type=float,
                        metavar=("START", "END"),
                        help="window in unix seconds for the DMISS keys")
    args = parser.parse_args(argv)
    if args.window is not None and (
            not all(math.isfinite(t) for t in args.window)
            or args.window[0] > args.window[1]):
        parser.error("--window needs two finite numbers, START <= END")
    return args


def main(argv: Optional[Sequence[str]] = None) -> int:
    try:
        args = _parse_args(argv)
    except SystemExit as stop:
        return EXIT_OK if stop.code == 0 else EXIT_USAGE

    try:
        with open(args.log, "r", encoding="utf-8", errors="replace") as log:
            lines = log.read().splitlines()
    except OSError as error:
        print(f"error: cannot read {args.log}: {error}", file=sys.stderr)
        return EXIT_ERROR

    window = None if args.window is None else tuple(args.window)
    sys.stdout.write(format_report(args.log, collect(lines),
                                   window_facts(lines, window)))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
