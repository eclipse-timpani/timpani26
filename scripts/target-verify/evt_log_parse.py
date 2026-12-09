# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Parsers of the lines that series E reads (feature 008 P1, code 1678138).
Pure functions over the text of one line (the runner's stamp removed).

Lines (file:line at 1678138):
  evttask.c:556-561             "EVTTASK name=<id> posted=<n> ... result=<w>"
  timpani-n main.cpp:1201-1202  "[main] Activated L2 Event source <task>"
  timpani-n main.cpp:765, 1231  "[main] Deactivated L2 Event source <task>"
  timpani-n main.cpp:641-645    "[main] L2 fault: <KIND> task=<t> count=<n>.
                                 Forwarding fault to Timpani-O."
  evt_fault_poller.cpp:60, 177-186
      "[EvtFaultPoller] L2 dmiss: task=<t> dmiss=<n>[/<limit> <state>]"
  evt_fault_poller.cpp:60, 221-222
      "[EvtFaultPoller] L2 queue overflow: task=<t> overflow +<d>, total <n>"
  evt_runtime.cpp:14, 62-69, 127-199  "[EvtRuntime] ..." (problems only)
  deadline_monitor.cpp:83, 118, 130, 157-162  "[DeadlineMonitor] ..."
      (problems only; 169 is the non-Linux build)
  evt_shm_owner.cpp:36, 170-372  "[EvtShmOwner] ..." (problems, except
      210 "[EvtShmOwner] shm <name> created, instance_id <n>")
  timpani-o orchestrator_service.cpp:141-145
      "[Orchestrator] Fault from <node> task=<t> type=<n> count=<c>
       dmiss_count=<d> current_limit=<l>[ node_time_ns=<ns>]"
  timpani-o orchestrator_service.cpp:161-164
      "[Orchestrator] DMISS limit reached: workload=<w> task=<t> ..."
  fault_sink.py format_fault      "fault t=... task_name=<t> type=<NAME>
                                   cumulative_dmiss=<n> type_value=<v>
                                   count=<c|n/a>"
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

# The case runner's stamp "<unix seconds>.<6 digits> " (r_proc.py stamp).
STAMP_RE = re.compile(r"^(\d+)\.(\d{6}) (.*)$")
US_PER_S = 1_000_000
EVTTASK_PREFIX = "EVTTASK "
EVTTASK_FIELDS = ("name", "posted", "accepted", "rejected_inactive",
                  "rejected_full", "rejected_inval", "received", "done",
                  "done_inactive", "late", "order_errors", "pending",
                  "unfinished", "unexpected", "poster_skipped", "result")
PAIR_RE = re.compile(r"(\w+)=(\S+)")
ACTIVATED = "[main] Activated L2 Event source "
DEACTIVATED = "[main] Deactivated L2 Event source "
L2_FAULT_RE = re.compile(
    r"^\[main\] L2 fault: (\w+) task=(\S+) count=(\d+)\. "
    r"Forwarding fault to Timpani-O\.$")
DMISS_RE = re.compile(
    r"^\[EvtFaultPoller\] L2 dmiss: task=(\S+) dmiss=(\d+)(.*)$")
DMISS_REPORTED = "limit exceeded, reported"
OVERFLOW_RE = re.compile(
    r"^\[EvtFaultPoller\] L2 queue overflow: task=(\S+) overflow \+(\d+), "
    r"total (\d+)$")
RUNTIME_PREFIX = "[EvtRuntime] "
POLLER_PREFIX = "[EvtFaultPoller] "
MONITOR_PREFIX = "[DeadlineMonitor] "
OWNER_PREFIX = "[EvtShmOwner] "
OWNER_CREATED_RE = re.compile(
    r"^\[EvtShmOwner\] shm \S+ created, instance_id \d+$")
# The P1 tree appends " node_time_ns=<n>" (orchestrator_service.cpp
# handle_fault_info); it is not used here.
O_FAULT_RE = re.compile(
    r"^\[Orchestrator\] Fault from (\S+) task=(\S*) type=(\d+) "
    r"(?:count=(\d+) )?dmiss_count=(\d+) current_limit=(\d+)"
    r"(?: node_time_ns=\d+)?$")
O_LIMIT_RE = re.compile(
    r"^\[Orchestrator\] DMISS limit reached: workload=\S* task=(\S*) ")
SINK_PREFIX = "fault "


@dataclass(frozen=True)
class L2Fault:
    kind: str
    task: str
    count: int


@dataclass(frozen=True)
class DmissLine:
    task: str
    dmiss: int
    reported: bool


@dataclass(frozen=True)
class OverflowLine:
    task: str
    added: int
    total: int


@dataclass(frozen=True)
class OFault:
    task: str
    type_value: int
    count: Optional[int]
    dmiss_count: int
    current_limit: int


@dataclass(frozen=True)
class SinkFault:
    task: str
    type_name: str
    type_value: Optional[int]
    count: Optional[int]


def split_stamp(line: str) -> Tuple[Optional[int], str]:
    """(stamp in microseconds or None, text after the stamp)."""
    match = STAMP_RE.match(line)
    if match is None:
        return None, line
    return (int(match.group(1)) * US_PER_S + int(match.group(2)),
            match.group(3))


def pairs(text: str) -> Dict[str, str]:
    return dict(PAIR_RE.findall(text))


def evttask_fields(text: str) -> Optional[Dict[str, str]]:
    """The fields of an EVTTASK summary line; None for another line or a
    line that lacks a field."""
    if not text.startswith(EVTTASK_PREFIX):
        return None
    found = pairs(text)
    if any(field not in found for field in EVTTASK_FIELDS):
        return None
    return {field: found[field] for field in EVTTASK_FIELDS}


def source_event(text: str, task: str) -> Optional[str]:
    """"activated" or "deactivated" for the source line of task."""
    if text == ACTIVATED + task:
        return "activated"
    if text == DEACTIVATED + task:
        return "deactivated"
    return None


def l2_fault(text: str) -> Optional[L2Fault]:
    match = L2_FAULT_RE.match(text)
    if match is None:
        return None
    return L2Fault(match.group(1), match.group(2), int(match.group(3)))


def dmiss_line(text: str) -> Optional[DmissLine]:
    match = DMISS_RE.match(text)
    if match is None:
        return None
    return DmissLine(match.group(1), int(match.group(2)),
                     match.group(3).endswith(DMISS_REPORTED))


def overflow_line(text: str) -> Optional[OverflowLine]:
    match = OVERFLOW_RE.match(text)
    if match is None:
        return None
    return OverflowLine(match.group(1), int(match.group(2)),
                        int(match.group(3)))


def is_runtime_problem(text: str) -> bool:
    """Any [EvtRuntime] line: it logs only failures (evt_runtime.cpp)."""
    return text.startswith(RUNTIME_PREFIX)


def is_monitor_problem(text: str) -> bool:
    """Any [DeadlineMonitor] line: it logs only failures."""
    return text.startswith(MONITOR_PREFIX)


def is_owner_created(text: str) -> bool:
    return OWNER_CREATED_RE.match(text) is not None


def is_owner_problem(text: str) -> bool:
    """An [EvtShmOwner] line other than the one of the creation."""
    return text.startswith(OWNER_PREFIX) and not is_owner_created(text)


def o_fault(text: str) -> Optional[OFault]:
    match = O_FAULT_RE.match(text)
    if match is None:
        return None
    count = None if match.group(4) is None else int(match.group(4))
    return OFault(match.group(2), int(match.group(3)), count,
                  int(match.group(5)), int(match.group(6)))


def o_limit_task(text: str) -> Optional[str]:
    match = O_LIMIT_RE.match(text)
    return None if match is None else match.group(1)


def _int_or_none(text: Optional[str]) -> Optional[int]:
    return int(text) if text is not None and text.isdigit() else None


def sink_fault(line: str) -> Optional[SinkFault]:
    """A fault line of the fault sink record (unstamped file)."""
    if not line.startswith(SINK_PREFIX):
        return None
    found = pairs(line)
    if "task_name" not in found or "type" not in found:
        return None
    return SinkFault(found["task_name"], found["type"],
                     _int_or_none(found.get("type_value")),
                     _int_or_none(found.get("count")))


EMPTY_LIST = "none"     # not "-" or "n/a": the summary reads those as missing


def counts_text(values: Tuple[int, ...]) -> str:
    return ",".join(str(v) for v in values) or EMPTY_LIST
