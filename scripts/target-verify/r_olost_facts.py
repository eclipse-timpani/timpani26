# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Facts of one run of case E-olost, read from its complete logs: n.log, o2.log
(the second timpani-o) and sink.txt. Pure functions; r_case_olost.py writes
the keys into result.txt, r_summary_olost.py judges them.

Lines of timpani-n (source 44ef9fe):
  main.cpp fault callback (a TT miss over the limit, or a BPF fault)
    [main] Fault threshold exceeded! Forwarding fault to Timpani-O.
        workload_hash=0x<h> task_hash=0x<h> dmiss_count=<n>
  main.cpp report callback of EvtRuntime (an L2 report)
    [main] L2 fault: DMISS task=cbs_task count=<n>. Forwarding fault to
        Timpani-O.
  fault_send_result.h fault_not_sent_line (after one of the two above)
    [main] Fault report not sent: type=DMISS task=<t> workload_hash=0x<h>
        task_hash=0x<h> reason=<NOT_CONNECTED|WRITE_FAILED|NO_STREAM>
  main.cpp apply_full_table and run_late_binding_scan
    [main] Received table: ...          (also when the late binding applies
                                         the stored table again)
    [main] Late binding: found ...      (just before such a second apply)
  node_client.cpp reconnect_loop
    [NodeClient] Connection lost. Reconnecting in <n>s...

An "attempt" is one of the first two lines with a DMISS of the task: the
node wants to report. Each attempt is sent, or it has a "not sent" line. Both
attempt lines are written in pieces by different threads, so two of the same
moment can be mixed and are then not counted (r_summary_olost.py). The
attempt lines go to stdout and the "not sent" lines to stderr, two pipes, so
their order in n.log is not certain; the miss count in the attempt line is.
It only grows after the last table apply, so an attempt with a higher count
than the report that timpani-o received came after that report.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, Optional, Sequence, Tuple

import evt_log_parse as lp
from r_config import CBS_TASK, CBS_WORKLOAD_ID, TT_TASK, TT_WORKLOAD_ID
from timpani_log_stats import TABLE_TEXT

NA = "n/a"
DMISS = "DMISS"
O_TYPE_DMISS = 1                 # node_control.proto FaultType DMISS
FOUND = "[main] Late binding: found "
LOST = "[NodeClient] Connection lost."
NOT_SENT = "[main] Fault report not sent: "
NOT_SENT_RE = re.compile(
    r"\[main\] Fault report not sent: type=(\S+) task=(\S+) "
    r"workload_hash=0x[0-9a-f]+ task_hash=0x[0-9a-f]+ reason=(\S+)$")
TT_HASH_RE = re.compile(
    rf"\[main\] Registered task in BPF: {TT_TASK} .*hash=(0x[0-9a-f]+)")
TT_ATTEMPT_RE = re.compile(
    r"\[main\] Fault threshold exceeded! .*task_hash=(0x[0-9a-f]+) "
    r"dmiss_count=(\d+)$")
PUSH = "push_full_table("
TABLE_APPLIED = "[Orchestrator] TableApplied from "
# The reasons of fault_send_result.h other than SENT, with their key part.
REASONS = (("NOT_CONNECTED", "not_connected"),
           ("WRITE_FAILED", "write_failed"), ("NO_STREAM", "no_stream"))
# (key part, task, workload) of the two tasks.
TASKS = (("tt", TT_TASK, TT_WORKLOAD_ID), ("cbs", CBS_TASK, CBS_WORKLOAD_ID))
OTHER_TYPES = (("budget", "BUDGET_EXCEED"), ("mit", "MIT_VIOLATION"))
Lines = Sequence[Tuple[float, str]]
Pairs = Tuple[Tuple[str, str], ...]


@dataclass(frozen=True)
class Unsent:
    t: float
    type_name: str
    task: str
    reason: str


@dataclass(frozen=True)
class Report:
    """A DMISS that timpani-o no. 2 or the sink received."""
    t: float
    task: str
    workload: str        # "" in the timpani-o line, which has no workload
    dmiss: int


@dataclass(frozen=True)
class Times:
    kill: Optional[float]
    restart: Optional[float]
    connected: Optional[float]


def _unix(value: Optional[float]) -> str:
    return NA if value is None else f"{value:.6f}"


def _span(start: Optional[float], end: Optional[float]) -> str:
    return NA if start is None or end is None else f"{end - start:.3f}"


def _within(t: float, start: Optional[float], end: Optional[float]) -> bool:
    return (start is None or t >= start) and (end is None or t < end)


# ------------------------------------------------------------- the lines

def unsent_reports(n_lines: Lines) -> Tuple[Unsent, ...]:
    matches = ((t, NOT_SENT_RE.search(text)) for t, text in n_lines)
    return tuple(Unsent(t, *match.groups()) for t, match in matches if match)


def first_unsent(n_lines: Lines, task: str) -> Optional[float]:
    """Stamp of the first unsent DMISS report of the task."""
    return next((u.t for u in unsent_reports(n_lines)
                 if (u.type_name, u.task) == (DMISS, task)), None)


def first_lost(n_lines: Lines, since: float) -> Optional[float]:
    return next((t for t, text in n_lines if t >= since and LOST in text),
                None)


def attempts(n_lines: Lines, task: str) -> Tuple[int, ...]:
    """The miss counts of the DMISS attempts of the task, in log order. The
    TT line names the task by its hash only (from its registration line)."""
    if task != TT_TASK:
        faults = (lp.l2_fault(text) for _, text in n_lines)
        return tuple(f.count for f in faults
                     if f is not None and (f.kind, f.task) == (DMISS, task))
    hashes = {m.group(1) for m in (TT_HASH_RE.search(text)
                                   for _, text in n_lines) if m}
    matches = (TT_ATTEMPT_RE.search(text) for _, text in n_lines)
    return tuple(int(m.group(2)) for m in matches
                 if m and m.group(1) in hashes and int(m.group(2)) > 0)


def o_reports(o2_lines: Lines) -> Tuple[Report, ...]:
    faults = ((t, lp.o_fault(text)) for t, text in o2_lines)
    return tuple(Report(t, f.task, "", f.dmiss_count) for t, f in faults
                 if f is not None and f.type_value == O_TYPE_DMISS)


def sink_reports(sink_text: str) -> Tuple[Report, ...]:
    """The DMISS lines of fault_sink.py (format_fault)."""
    found = []
    for line in sink_text.splitlines():
        fields = lp.pairs(line) if line.startswith(lp.SINK_PREFIX) else {}
        if fields.get("type") != DMISS:
            continue
        try:
            found.append(Report(float(fields["t"]), fields["task_name"],
                                fields["workload_id"],
                                int(fields["cumulative_dmiss"])))
        except (KeyError, ValueError):
            continue
    return tuple(found)


# -------------------------------------------------------------- the keys

def table_keys(n_lines: Lines, o2_lines: Lines,
               kill: Optional[float]) -> Pairs:
    """Tables that came from timpani-o: every apply prints "Received
    table", so the applies of the late binding are taken off."""
    def tables(start: Optional[float], end: Optional[float]) -> str:
        texts = [text for t, text in n_lines if _within(t, start, end)]
        return str(sum(1 for text in texts if TABLE_TEXT in text) -
                   sum(1 for text in texts if FOUND in text))

    return (("olost_tables_before_kill", tables(None, kill)),
            ("olost_tables_after_kill",
             NA if kill is None else tables(kill, None)),
            ("olost_o2_push_lines",
             str(sum(1 for _, text in o2_lines if PUSH in text))),
            ("olost_o2_table_applied_lines",
             str(sum(1 for _, text in o2_lines if TABLE_APPLIED in text))))


def _unsent_keys(prefix: str, ours: Sequence[Unsent], times: Times) -> Pairs:
    outage = () if times.restart is None else tuple(
        u for u in ours if _within(u.t, times.kill, times.restart))
    return ((f"{prefix}_unsent", str(len(ours))),
            (f"{prefix}_unsent_in_outage", str(len(outage)))) + tuple(
        (f"{prefix}_unsent_{part}",
         str(sum(1 for u in ours if u.reason == reason)))
        for reason, part in REASONS) + (
        (f"{prefix}_unsent_first_unix", _unix(ours[0].t if ours else None)),
        (f"{prefix}_unsent_last_unix", _unix(ours[-1].t if ours else None)))


def task_keys(prefix: str, task: str, workload: str, n_lines: Lines,
              o_dmiss: Sequence[Report], sink_dmiss: Sequence[Report],
              times: Times) -> Pairs:
    ours = tuple(u for u in unsent_reports(n_lines)
                 if (u.type_name, u.task) == (DMISS, task))
    tried = attempts(n_lines, task)
    at_o = [r for r in o_dmiss if r.task == task]
    at_sink = [r for r in sink_dmiss
               if (r.task, r.workload) == (task, workload)]
    first_o = at_o[0] if at_o else None
    first_sink = at_sink[0].t if at_sink else None
    after = NA if first_o is None else str(
        sum(1 for count in tried if count > first_o.dmiss))
    return _unsent_keys(prefix, ours, times) + (
        (f"{prefix}_attempts", str(len(tried))),
        (f"{prefix}_attempts_after_report", after),
        (f"{prefix}_o2_dmiss", str(len(at_o))),
        (f"{prefix}_o2_dmiss_counts",
         lp.counts_text(tuple(r.dmiss for r in at_o))),
        (f"{prefix}_sink_dmiss", str(len(at_sink))),
        (f"{prefix}_sink_dmiss_counts",
         lp.counts_text(tuple(r.dmiss for r in at_sink))),
        (f"{prefix}_report_unix", _unix(first_o.t if first_o else None)),
        (f"{prefix}_report_after_connect_s",
         _span(times.connected, first_o.t if first_o else None)),
        (f"{prefix}_sink_after_connect_s",
         _span(times.connected, first_sink)))


def _total_keys(n_lines: Lines, o_dmiss: Sequence[Report],
                sink_dmiss: Sequence[Report], times: Times) -> Pairs:
    unsent = unsent_reports(n_lines)
    before = NA if times.restart is None else str(
        sum(1 for r in sink_dmiss if r.t < times.restart))
    return (("olost_unsent_lines",
             str(sum(1 for _, text in n_lines if NOT_SENT in text))),) + tuple(
        (f"olost_{part}_unsent",
         str(sum(1 for u in unsent if u.type_name == name)))
        for part, name in OTHER_TYPES) + (
        ("olost_sink_dmiss_before_restart", before),
        ("olost_o2_dmiss_all", str(len(o_dmiss))),
        ("olost_sink_dmiss_all", str(len(sink_dmiss))))


def time_keys(n_lines: Lines, times: Times) -> Pairs:
    lost = None if times.kill is None else first_lost(n_lines, times.kill)
    lines = 0 if times.kill is None else sum(
        1 for t, text in n_lines if t >= times.kill and LOST in text)
    return (("olost_lost_unix", _unix(lost)),
            ("olost_lost_lines", str(lines)),
            ("olost_connected_unix", _unix(times.connected)),
            ("olost_connected_after_kill_s",
             _span(times.kill, times.connected)),
            ("olost_connected_after_restart_s",
             _span(times.restart, times.connected)))


def facts(n_lines: Lines, o2_lines: Lines, sink_text: str,
          times: Times) -> Dict[str, str]:
    """Every olost_ key that the summary reads or records."""
    o_dmiss, sink_dmiss = o_reports(o2_lines), sink_reports(sink_text)
    found = time_keys(n_lines, times) + \
        table_keys(n_lines, o2_lines, times.kill) + \
        _total_keys(n_lines, o_dmiss, sink_dmiss, times)
    for part, task, workload in TASKS:
        found += task_keys(f"olost_{part}", task, workload, n_lines,
                           o_dmiss, sink_dmiss, times)
    return dict(found)
