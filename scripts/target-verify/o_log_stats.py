#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Facts from one stamped timpani-o log (standard output and standard error).

The tool reports where timpani-o placed the TT workload and the CBS task,
node connection, table application, and the fault path to the fault sink.
It judges nothing. Each line may carry the case runner's stamp
("<unix seconds with 6 decimals> <line>"); the stamp and the logger's own
local time are not used, only the message.

Parsed lines (timpani-o/src):
    global_scheduler.cpp:336-338, 390-392  "  TT workload '<wl>' -> CPU <n> ("
    global_scheduler.cpp:445-446           "  CBS task '<task>' -> CPU <n> ("
    orchestrator_service.cpp:95, 123       "[Orchestrator] Node (dis)connected: "
    orchestrator_service.cpp:194-195       "[Orchestrator] TableApplied from ..."
    orchestrator_service.cpp:140-143       "[Orchestrator] Fault from ..."
                                           (1678138: 141-145, with count=;
                                           P1 tree: " node_time_ns=<n>"
                                           at the end)
    schedinfo_service.cpp (P1 tree)        "Workload rejected: reason=<CODE>
                                           workload=<id> node=<n> task=<t>
                                           detail=<text>"
    main.cpp:355-356                       "push_full_table(\"<n>\") => OK"
    fault_client.cpp:67-125                notify, retry queue lines
    and the other fixed lines in RULES below (file:line next to each).

Output: key=value lines; "n/a" where a value cannot be computed.
Exit 0 report, 1 unreadable file, 2 usage.

Usage:
    o_log_stats.py o.log
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from app_log_stats import read_lines, split_stamp

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2

NA = "n/a"
TOOL_NAME = "o_log_stats"
TOOL_VERSION = "4"            # 4: o_fault_type_<t>_task_counts

# Placement lines; "\S+" accepts the arrow U+2192 and its replacement form.
TT_TRIGGER_RE = re.compile(r"TT workload '[^']*' \S+ CPU")
TT_PLACEMENT_RE = re.compile(
    r"TT workload '(?P<wl>[^']+)' \S+ CPU (?P<cpu>\d+) \(")
CBS_TRIGGER_RE = re.compile(r"CBS task '[^']*' \S+ CPU")
CBS_PLACEMENT_RE = re.compile(
    r"CBS task '(?P<task>[^']+)' \S+ CPU (?P<cpu>\d+) \(")
NODE_CONNECTED_RE = re.compile(r"\[Orchestrator\] Node connected: (\S+)$")
NODE_DISCONNECTED_RE = re.compile(
    r"\[Orchestrator\] Node disconnected: (\S+)$")
TABLE_APPLIED_RE = re.compile(
    r"\[Orchestrator\] TableApplied from (\S+) table=(\S*) success=([01])$")
PUSH_TRIGGER_RE = re.compile(r'push_full_table\(".*"\) => ')
PUSH_RE = re.compile(r'push_full_table\("([^"]*)"\) => (OK|FAILED)$')
# count= is printed from 1678138 on (orchestrator_service.cpp:143), the
# node time (FaultInfo.timestamp_ns) from the P1 tree on.
FAULT_FROM_RE = re.compile(
    r"\[Orchestrator\] Fault from (\S+) task=(\S*) type=(\d+) "
    r"(?:count=\d+ )?dmiss_count=(\d+) current_limit=(\d+)"
    r"(?: node_time_ns=(\d+))?$")
# The reason codes of LLD-008 3.1 (global_scheduler.h
# infeasible_reason_code); another code is counted as "other".
REJECT_RE = re.compile(r"Workload rejected: reason=(\S+) workload=")
REJECT_CODES = ("PARAM_INVALID", "UTIL_EXCEEDED", "NO_CPU", "NON_HARMONIC")
REJECT_OTHER = "o_reject_other"
REJECT_KEYS = tuple(f"o_reject_{code.lower()}" for code in REJECT_CODES) \
    + (REJECT_OTHER,)
# Fault types whose line must name the task and carry the node time on the
# P1 tree (node_control.proto FaultType DMISS, BUDGET_EXCEED,
# MIT_VIOLATION).
IDENTITY_TYPES = (1, 2, 4)
NO_TASKS = "none"
EMPTY_TASK = "empty"
# Type names and ", Count: <n>" from 1678138 on (fault_client.cpp:88-91,
# 178-196).
NOTIFY_RE = re.compile(
    r"Notifying Pullpiri - Workload: .*, Node: .*, Task: .*, "
    r"Fault Type: (UNKNOWN|DMISS|BUDGET_EXCEED|WATCHDOG|MIT_VIOLATION|"
    r"INVALID)(?:, Count: \d+)?$")
RETRY_QUEUED_RE = re.compile(r"Fault queued for retry\. queue_size=(\d+)$")

FAULT_TYPE_KEYS = {0: "type_0", 1: "type_1", 2: "type_2", 3: "type_3",
                   4: "type_4"}
FAULT_TYPE_OTHER = "type_other"
TABLE_SUCCESS = "1"
PUSH_OK = "OK"

KeysOf = Callable[["re.Match[str]"], Tuple[str, ...]]


@dataclass(frozen=True)
class Placement:
    name: str
    cpu: int


@dataclass(frozen=True)
class Rule:
    kind: str                     # "tt", "cbs", "retry" or "count"
    trigger: "re.Pattern[str]"
    pattern: Optional["re.Pattern[str]"]  # None: the trigger is the pattern
    keys: KeysOf


@dataclass(frozen=True)
class FaultSeen:
    """Task and node time of one "Fault from" line (None: no node time,
    the line of an older tree)."""
    type_value: int
    task: str
    node_time_ns: Optional[int]


@dataclass(frozen=True)
class Classified:
    kind: str                     # rule kind, "malformed" or "other"
    keys: Tuple[str, ...] = ()
    placement: Optional[Placement] = None
    retry_size: Optional[int] = None
    fault: Optional[FaultSeen] = None


@dataclass(frozen=True)
class OFacts:
    counts: Tuple[Tuple[str, int], ...]
    tt: Tuple[Placement, ...]
    cbs: Tuple[Placement, ...]
    retry_sizes: Tuple[int, ...]
    lines_total: int
    unstamped: int
    malformed: int
    faults: Tuple[FaultSeen, ...] = ()


def _fixed(*keys: str) -> KeysOf:
    return lambda _match: keys


def _text(text: str) -> "re.Pattern[str]":
    return re.compile(re.escape(text))


def _table_keys(match: "re.Match[str]") -> Tuple[str, ...]:
    ok = match.group(3) == TABLE_SUCCESS
    return ("o_table_applied_ok" if ok else "o_table_applied_failed",)


def _push_keys(match: "re.Match[str]") -> Tuple[str, ...]:
    return ("o_push_ok" if match.group(2) == PUSH_OK else "o_push_failed",)


def _fault_keys(match: "re.Match[str]") -> Tuple[str, ...]:
    kind = FAULT_TYPE_KEYS.get(int(match.group(3)), FAULT_TYPE_OTHER)
    return ("o_faults_received", f"o_faults_received_{kind}")


def _reject_keys(match: "re.Match[str]") -> Tuple[str, ...]:
    code = match.group(1)
    key = f"o_reject_{code.lower()}" if code in REJECT_CODES \
        else REJECT_OTHER
    return ("o_workloads_rejected", key)


def _fault_seen(match: "re.Match[str]") -> FaultSeen:
    node_time = match.group(6)
    return FaultSeen(int(match.group(3)), match.group(2),
                     None if node_time is None else int(node_time))


def _notify_keys(match: "re.Match[str]") -> Tuple[str, ...]:
    return ("o_notify_attempts", f"o_notify_type_{match.group(1).lower()}")


RULES = (
    Rule("tt", TT_TRIGGER_RE, TT_PLACEMENT_RE, _fixed()),
    Rule("cbs", CBS_TRIGGER_RE, CBS_PLACEMENT_RE, _fixed()),
    # orchestrator_service.cpp:95, 123, 194-195; main.cpp:355-356
    Rule("count", _text("[Orchestrator] Node connected: "),
         NODE_CONNECTED_RE, _fixed("o_node_connected")),
    Rule("count", _text("[Orchestrator] Node disconnected: "),
         NODE_DISCONNECTED_RE, _fixed("o_node_disconnected")),
    Rule("count", _text("[Orchestrator] TableApplied from "),
         TABLE_APPLIED_RE, _table_keys),
    Rule("count", PUSH_TRIGGER_RE, PUSH_RE, _push_keys),
    # schedinfo_service.cpp:140, 132
    Rule("count", _text("Successfully scheduled workload '"), None,
         _fixed("o_workloads_scheduled")),
    Rule("count", _text("Scheduling infeasible after adding workload '"),
         None, _fixed("o_workloads_rejected")),
    Rule("count", _text("Workload rejected: reason="), REJECT_RE,
         _reject_keys),
    # orchestrator_service.cpp:140-143, 166-169, 177, 52-55
    Rule("fault", _text("[Orchestrator] Fault from "), FAULT_FROM_RE,
         _fault_keys),
    Rule("count", _text("[Orchestrator] DMISS limit reached: "), None,
         _fixed("o_dmiss_limit_reached")),
    Rule("count", _text("[Orchestrator] Fault queue full ("), None,
         _fixed("o_fault_queue_full")),
    Rule("count", _text("[Orchestrator] Fault forwarding failed"), None,
         _fixed("o_fault_forward_failed")),
    # fault_client.cpp:86-88, 93, 99, 72, 125, 67
    Rule("count", _text("Notifying Pullpiri - Workload: "), NOTIFY_RE,
         _notify_keys),
    Rule("count", _text("NotifyFault failed: "), None,
         _fixed("o_notify_rpc_error")),
    Rule("count", _text("NotifyFault: Pullpiri returned error: "), None,
         _fixed("o_notify_status_error")),
    Rule("retry", _text("Fault queued for retry. queue_size="),
         RETRY_QUEUED_RE, _fixed("o_retry_queued")),
    Rule("count", _text("Fault retry queue full ("), None,
         _fixed("o_retry_queue_full")),
    Rule("count", _text("Retry queue flush failed."), None,
         _fixed("o_retry_flush_failed")),
    # global_scheduler.cpp:274-275; main.cpp:161-162, 165-166
    Rule("count", _text("No CPU config for node '"), None,
         _fixed("o_no_cpu_config_warn")),
    Rule("count", _text("Failed to load node configuration"), None,
         _fixed("o_node_config_failed")),
    Rule("count", _text("No node configuration file provided"), None,
         _fixed("o_node_config_missing")),
    # recovery_service.cpp:21-22
    Rule("count", _text("Received RecoveryCommand: workload '"), None,
         _fixed("o_recovery_commands")),
)

COUNT_KEYS = (
    "o_node_connected", "o_node_disconnected", "o_table_applied_ok",
    "o_table_applied_failed", "o_push_ok", "o_push_failed",
    "o_workloads_scheduled", "o_workloads_rejected") + REJECT_KEYS + (
    "o_faults_received",
    "o_faults_received_type_0", "o_faults_received_type_1",
    "o_faults_received_type_2", "o_faults_received_type_3",
    "o_faults_received_type_4", "o_faults_received_type_other", "o_dmiss_limit_reached",
    "o_fault_queue_full", "o_fault_forward_failed", "o_notify_attempts",
    "o_notify_type_unknown", "o_notify_type_dmiss",
    "o_notify_type_budget_exceed", "o_notify_type_watchdog",
    "o_notify_type_mit_violation", "o_notify_type_invalid",
    "o_notify_rpc_error", "o_notify_status_error", "o_retry_queued",
    "o_retry_queue_full", "o_retry_flush_failed", "o_no_cpu_config_warn",
    "o_node_config_failed", "o_node_config_missing", "o_recovery_commands",
)


def classify(text: str) -> Classified:
    """The first rule whose trigger is in the text decides the line."""
    for rule in RULES:
        if not rule.trigger.search(text):
            continue
        match = (rule.pattern or rule.trigger).search(text)
        if match is None:
            return Classified("malformed")
        if rule.kind in ("tt", "cbs"):
            return Classified(rule.kind, placement=Placement(
                match.group(1), int(match.group("cpu"))))
        size = int(match.group(1)) if rule.kind == "retry" else None
        fault = _fault_seen(match) if rule.kind == "fault" else None
        return Classified(rule.kind, rule.keys(match), retry_size=size,
                          fault=fault)
    return Classified("other")


def collect(lines: Sequence[str]) -> OFacts:
    """Facts of a log; pure, so the runner can use it on its own lines."""
    counts: Dict[str, int] = {key: 0 for key in COUNT_KEYS}
    tt: List[Placement] = []
    cbs: List[Placement] = []
    sizes: List[int] = []
    faults: List[FaultSeen] = []
    unstamped = malformed = 0
    for line in lines:
        stamped = split_stamp(line)
        if stamped is None:
            unstamped += 1
        found = classify(line if stamped is None else stamped.text)
        malformed += found.kind == "malformed"
        if found.kind == "tt" and found.placement is not None:
            tt.append(found.placement)
        if found.kind == "cbs" and found.placement is not None:
            cbs.append(found.placement)
        if found.retry_size is not None:
            sizes.append(found.retry_size)
        if found.fault is not None:
            faults.append(found.fault)
        for key in found.keys:
            counts[key] += 1
    return OFacts(tuple((key, counts[key]) for key in COUNT_KEYS), tuple(tt),
                  tuple(cbs), tuple(sizes), len(lines), unstamped, malformed,
                  tuple(faults))


def _placement_group(prefix: str, names_key: str,
                     placements: Tuple[Placement, ...]) -> Tuple[
                         Tuple[str, str], ...]:
    names = {p.name for p in placements}
    cpu = str(placements[-1].cpu) if len(names) == 1 else NA
    return ((names_key, str(len(names))), (f"{prefix}_cpu", cpu),
            (f"{prefix}_cpu_lines", str(len(placements))),
            (f"{prefix}_cpu_distinct", str(len({p.cpu for p in placements}))))


def placement_keys(facts: OFacts) -> Tuple[Tuple[str, str], ...]:
    return (_placement_group("o_tt", "o_tt_workloads", facts.tt)
            + _placement_group("o_cbs", "o_cbs_tasks", facts.cbs))


def count_keys(facts: OFacts) -> Tuple[Tuple[str, str], ...]:
    counts = dict(facts.counts)
    derived = {
        "o_notify_failed": str(counts["o_notify_rpc_error"]
                               + counts["o_notify_status_error"]),
        "o_retry_queue_size_max": (str(max(facts.retry_sizes))
                                   if facts.retry_sizes else NA),
    }
    after = {"o_notify_status_error": "o_notify_failed",
             "o_retry_queued": "o_retry_queue_size_max"}
    pairs: List[Tuple[str, str]] = []
    for key in COUNT_KEYS:
        pairs.append((key, str(counts[key])))
        if key in after:
            pairs.append((after[key], derived[after[key]]))
    return tuple(pairs)


def _identity_ok(fault: FaultSeen) -> bool:
    """The task is named (not the decimal hash, not empty) and the node
    time is known and above 0."""
    named = fault.task != "" and not fault.task.isdigit()
    return named and (fault.node_time_ns or 0) > 0


def _type_keys(faults: Sequence[FaultSeen], type_value: int
               ) -> Tuple[Tuple[str, str], ...]:
    of_type = [f for f in faults if f.type_value == type_value]
    tasks = sorted({f.task or EMPTY_TASK for f in of_type})
    last = of_type[-1].node_time_ns if of_type else None
    counts = [f"{task}:{sum((f.task or EMPTY_TASK) == task for f in of_type)}"
              for task in tasks]
    prefix = f"o_fault_type_{type_value}"
    return ((f"{prefix}_tasks", ",".join(tasks) or NO_TASKS),
            (f"{prefix}_task_counts", ",".join(counts) or NO_TASKS),
            (f"{prefix}_node_time_ns_last", NA if last is None
             else str(last)))


def identity_keys(facts: OFacts) -> Tuple[Tuple[str, str], ...]:
    """The fault identity of the P1 tree: lines of the judged types, those
    that name the task and carry a node time, and per type the tasks, the
    lines of each task (<task>:<n>) and the last node time."""
    judged = [f for f in facts.faults if f.type_value in IDENTITY_TYPES]
    pairs: Tuple[Tuple[str, str], ...] = (
        ("o_fault_identity_lines", str(len(judged))),
        ("o_fault_identity_ok", str(sum(map(_identity_ok, judged)))))
    for type_value in IDENTITY_TYPES:
        pairs += _type_keys(judged, type_value)
    return pairs


def format_report(name: str, facts: OFacts) -> str:
    pairs = ((("tool", TOOL_NAME), ("tool_version", TOOL_VERSION),
              ("o_file", os.path.basename(name)),
              ("o_lines_total", str(facts.lines_total)),
              ("o_unstamped_lines", str(facts.unstamped)),
              ("o_malformed_lines", str(facts.malformed)))
             + placement_keys(facts) + count_keys(facts)
             + identity_keys(facts))
    return "".join(f"{key}={value}\n" for key, value in pairs)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Facts from one stamped timpani-o log.")
    parser.add_argument("log", help="timpani-o log (stdout and stderr)")
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:
        return EXIT_OK if stop.code == 0 else EXIT_USAGE
    try:
        lines = read_lines(args.log)
    except OSError as error:
        print(f"error: cannot read {os.path.basename(args.log)}: "
              f"{error.strerror}", file=sys.stderr)
        return EXIT_ERROR
    sys.stdout.write(format_report(args.log, collect(lines)))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
