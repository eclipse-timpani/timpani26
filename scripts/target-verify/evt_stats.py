#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Facts of one series E run (feature 008 P1): the EVTTASK summary line of
evttask, the Event lines of timpani-n, the L2 fault lines of timpani-o and
of the fault sink for one task, and the slot counters that the runner
read from /dev/shm/timpani_evt at the end (evt_slot.txt, keys evt_*) and
at S2 (evt_slot_mid.txt, keys evt_mid_*). It judges nothing; the
checks are in r_summary_e.py. The line formats are in evt_log_parse.py.

Output: key=value lines; "n/a" where a value is missing, "none" for an
empty list. Exit 0 report, 2 usage. A missing input file gives its keys as n/a
(app_line=0, ..._file=missing), never an error: the summary then fails the
checks that need them.

Usage:
    evt_stats.py --task cbs_task --app consumer.log --n n.log --o o.log
                 --sink sink.txt --slot evt_slot.txt
                 [--slot-mid evt_slot_mid.txt]
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from typing import Dict, Optional, Sequence, Tuple

import evt_log_parse as lp

EXIT_OK = 0
EXIT_USAGE = 2
NA = "n/a"
TOOL_NAME = "evt_stats"
TOOL_VERSION = "3"
US_PER_S = lp.US_PER_S
US_PER_MS = 1000
KIND_DMISS = "DMISS"
KIND_MIT = "MIT_VIOLATION"
O_TYPE_DMISS = 1                 # node_control.proto FaultType
O_TYPE_BUDGET = 2
O_TYPE_MIT = 4
KIND_BUDGET = "BUDGET_EXCEED"
SINK_TYPE_VALUES = {"UNKNOWN": 0, "DMISS": 1, "BUDGET_EXCEED": 2,
                    "WATCHDOG": 3, "MIT_VIOLATION": 4}

Pairs = Tuple[Tuple[str, str], ...]


@dataclass(frozen=True)
class Line:
    t_us: Optional[int]
    text: str


def lines_of(text: Optional[str]) -> Tuple[Line, ...]:
    if text is None:
        return ()
    return tuple(Line(*lp.split_stamp(raw)) for raw in text.splitlines())


def unix(t_us: Optional[int]) -> str:
    if t_us is None:
        return NA
    return f"{t_us // US_PER_S}.{t_us % US_PER_S:06d}"


def _text(value: Optional[int]) -> str:
    return NA if value is None else str(value)


# ------------------------------------------------------------- evttask

def app_pairs(lines: Sequence[Line]) -> Pairs:
    """The last EVTTASK line (evttask prints one, at its end)."""
    found = [f for f in (lp.evttask_fields(line.text) for line in lines)
             if f is not None]
    if not found:
        return (("app_line", "0"),) + tuple(
            (f"app_{field}", NA) for field in lp.EVTTASK_FIELDS)
    last = found[-1]
    return (("app_line", str(len(found))),) + tuple(
        (f"app_{field}", last[field]) for field in lp.EVTTASK_FIELDS)


# ------------------------------------------------------------ timpani-n

def source_pairs(lines: Sequence[Line], task: str) -> Pairs:
    events = [(line.t_us, lp.source_event(line.text, task))
              for line in lines]
    act = [t for t, e in events if e == "activated"]
    deact = [t for t, e in events if e == "deactivated"]
    first_deact = deact[0] if deact else None
    after = sum(1 for t in act if first_deact is not None and t is not None
                and t > first_deact)
    return (("n_activated", str(len(act))),
            ("n_activated_first_unix", unix(act[0] if act else None)),
            ("n_deactivated", str(len(deact))),
            ("n_deactivated_first_unix", unix(first_deact)),
            ("n_activated_after_deactivated", str(after)))


def _min_gap_ms(times: Sequence[Optional[int]]) -> str:
    known = [t for t in times if t is not None]
    gaps = [b - a for a, b in zip(known, known[1:])]
    return NA if not gaps else f"{min(gaps) / US_PER_MS:.3f}"


def report_pairs(lines: Sequence[Line], task: str) -> Pairs:
    """[main] L2 fault lines of task: DMISS and MIT_VIOLATION reports."""
    found = [(line.t_us, lp.l2_fault(line.text)) for line in lines]
    ours = [(t, f) for t, f in found if f is not None and f.task == task]
    dmiss = tuple(f.count for _, f in ours if f.kind == KIND_DMISS)
    mit = [(t, f.count) for t, f in ours if f.kind == KIND_MIT]
    mit_counts = tuple(c for _, c in mit)
    return (("n_l2_reports", str(len(ours))),
            ("n_dmiss_reports", str(len(dmiss))),
            ("n_dmiss_report_counts", lp.counts_text(dmiss)),
            ("n_mit_reports", str(len(mit))),
            ("n_mit_count_sum", str(sum(mit_counts))),
            ("n_mit_count_min", _text(min(mit_counts) if mit_counts
                                      else None)),
            ("n_mit_gap_min_ms", _min_gap_ms([t for t, _ in mit])),
            ("n_l2_other_reports",
             str(len(ours) - len(dmiss) - len(mit_counts))))


def poller_pairs(lines: Sequence[Line], task: str) -> Pairs:
    found = [(line.t_us, lp.dmiss_line(line.text)) for line in lines]
    ours = [(t, d) for t, d in found if d is not None and d.task == task]
    dmiss = [d for _, d in ours]
    reported = [d.dmiss for d in dmiss if d.reported]
    over = [o for o in (lp.overflow_line(line.text) for line in lines)
            if o is not None and o.task == task]
    return (("n_dmiss_lines", str(len(dmiss))),
            ("n_dmiss_first_unix", unix(ours[0][0] if ours else None)),
            ("n_dmiss_last", _text(dmiss[-1].dmiss if dmiss else None)),
            ("n_dmiss_reported_lines", str(len(reported))),
            ("n_dmiss_reported_value", lp.counts_text(tuple(reported))),
            ("n_overflow_lines", str(len(over))),
            ("n_overflow_added_sum", str(sum(o.added for o in over))),
            ("n_overflow_total_last", _text(over[-1].total if over
                                            else None)),
            ("n_runtime_problem_lines", _count(lines, lp.is_runtime_problem)),
            ("n_monitor_problem_lines", _count(lines, lp.is_monitor_problem)),
            ("n_owner_problem_lines", _count(lines, lp.is_owner_problem)),
            ("n_owner_created_lines", _count(lines, lp.is_owner_created)))


def _count(lines: Sequence[Line], test) -> str:
    return str(sum(1 for line in lines if test(line.text)))


# ------------------------------------------------------------ timpani-o

def o_pairs(lines: Sequence[Line], task: str) -> Pairs:
    """The L2 reports of the task. A BUDGET_EXCEED is a BPF fault, not an
    L2 report; the P1 tree names its task too, so it is left out by type
    (older trees sent it without the name)."""
    faults = [f for f in (lp.o_fault(line.text) for line in lines)
              if f is not None and f.task == task
              and f.type_value != O_TYPE_BUDGET]
    dmiss = [f for f in faults if f.type_value == O_TYPE_DMISS]
    mit = [f for f in faults if f.type_value == O_TYPE_MIT]
    first = dmiss[0] if dmiss else None
    limits = sum(1 for line in lines if lp.o_limit_task(line.text) == task)
    return (("o_l2_faults", str(len(faults))),
            ("o_l2_dmiss", str(len(dmiss))),
            ("o_l2_dmiss_counts",
             lp.counts_text(tuple(f.count or 0 for f in dmiss))),
            ("o_l2_dmiss_dmiss_count",
             _text(None if first is None else first.dmiss_count)),
            ("o_l2_dmiss_current_limit",
             _text(None if first is None else first.current_limit)),
            ("o_l2_mit", str(len(mit))),
            ("o_l2_mit_sum", str(sum(f.count or 0 for f in mit))),
            ("o_l2_other", str(len(faults) - len(dmiss) - len(mit))),
            ("o_l2_count_missing",
             str(sum(1 for f in faults if f.count is None))),
            ("o_l2_limit_reached", str(limits)))


# ---------------------------------------------------------- fault sink

def _type_mismatch(fault: lp.SinkFault) -> bool:
    expected = SINK_TYPE_VALUES.get(fault.type_name)
    return fault.type_value is None or (expected is not None and
                                        fault.type_value != expected)


def sink_pairs(text: Optional[str], task: str) -> Pairs:
    faults = [f for f in (lp.sink_fault(line) for line in
                          (text or "").splitlines()) if f is not None]
    ours = [f for f in faults if f.task == task
            and f.type_name != KIND_BUDGET]     # a BPF fault, see o_pairs
    dmiss = [f for f in ours if f.type_name == KIND_DMISS]
    mit = [f for f in ours if f.type_name == KIND_MIT]
    return (("sink_faults_all", str(len(faults))),
            ("sink_l2_faults", str(len(ours))),
            ("sink_l2_dmiss", str(len(dmiss))),
            ("sink_l2_dmiss_counts",
             lp.counts_text(tuple(f.count or 0 for f in dmiss))),
            ("sink_l2_mit", str(len(mit))),
            ("sink_l2_mit_sum", str(sum(f.count or 0 for f in mit))),
            ("sink_l2_other", str(len(ours) - len(dmiss) - len(mit))),
            ("sink_count_missing",
             str(sum(1 for f in faults if f.count is None))),
            ("sink_type_value_mismatch",
             str(sum(1 for f in faults if _type_mismatch(f)))))


# ----------------------------------------------------------------- slot

def slot_pairs(text: Optional[str], status_key: str = "evt_shm") -> Pairs:
    """The key=value lines of a slot file as they are."""
    if text is None:
        return ((status_key, NA),)
    found = [line.split("=", 1) for line in text.splitlines()
             if "=" in line]
    return tuple((key, value) for key, value in found) or ((status_key, NA),)


def collect(task: str, files: Dict[str, Optional[str]]) -> Pairs:
    n_lines = lines_of(files["n"])
    return ((("tool", TOOL_NAME), ("tool_version", TOOL_VERSION),
             ("task", task))
            + app_pairs(lines_of(files["app"]))
            + source_pairs(n_lines, task) + report_pairs(n_lines, task)
            + poller_pairs(n_lines, task)
            + o_pairs(lines_of(files["o"]), task)
            + sink_pairs(files["sink"], task)
            + slot_pairs(files["slot"])
            + slot_pairs(files.get("slot_mid"), "evt_mid_shm"))


REQUIRED_FILES = ("app", "n", "o", "sink", "slot")


def read_text(path: str) -> Optional[str]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return None


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Facts of one series E run.")
    parser.add_argument("--task", required=True)
    for name in REQUIRED_FILES:
        parser.add_argument(f"--{name}", required=True)
    parser.add_argument("--slot-mid", dest="slot_mid")
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:
        return EXIT_OK if stop.code == 0 else EXIT_USAGE
    names = REQUIRED_FILES + (("slot_mid",) if args.slot_mid else ())
    files = {name: read_text(getattr(args, name)) for name in names}
    missing = tuple((f"{name}_file", "missing")
                    for name, text in files.items() if text is None)
    for key, value in collect(args.task, files) + missing:
        print(f"{key}={value}")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
