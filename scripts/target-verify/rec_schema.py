#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
The shared record format "timpani-rec/1" of the target-verify tools. Its
first consumer is the explain viewer (explain_view.py).

A record file is JSON Lines, one record per line, told apart by the key
"kind". One file is one run, so src, run and clock are written once, in the
header on the first line, and never on later lines.

Kinds in this version, each with its keys in this fixed order after "kind"
(the order is checked):

    header    schema, src, run, clock, node, tool, version, commit,
              header_blob, dirty, masked
    contract  class "cbs": task, class, budget_us, period_us,
              deadline_us, mit_us, origin
              class "tt": task, class, period_us, wcet_us, deadline_us,
              max_dmiss, derived_tt_blocking_us, origin
    check     name, expected, actual, verdict
    step      t_us, input, origin, rule, interval_state, throttled,
              remaining_us, window_end_us, interval_seq, job, queued,
              tt_active, flags, charged_us, late_us, slice_us, step_job,
              abs_deadline_us, job_late_us, tt_abs_deadline_us, tt_late_us,
              tt_dmiss_count
              (explain mode, model microseconds; see
              timpani-n/tests/explain/README.md)

A field whose name ends in _us or _ns is a time or a duration: a
non-negative integer or null (mit_us: a positive integer or null). A MODEL
header goes only with run "model" and clock "MODEL_US", and those two go
only with src MODEL.

mit_us is the Minimum Inter-arrival Time of the Event source (explain_runner
prints the resolved value, 1..4294967295). A contract with origin "scenario"
must keep the design premises period_us <= mit_us, deadline_us <= mit_us
(REQ-008 CBS-004) and budget_us <= deadline_us (REQ-008 MOD-004, DDR-008
D-09); a recorded contract (scheduler_log, work_order) is read as it is,
premise or not.

A TT contract with origin "scenario" must keep wcet_us <= deadline_us
(timpani-o place_tt_slots) and deadline_us <= period_us (a premise of the
model); the TT rules of one step record are in explain_schema_tt.py.

validate_lines() checks each record alone; explain_sequence.py checks the
step records of one scenario against each other.

Step flags: upper-case flags are job_flags bits of job_fsm.h (scheduler
state); any upper-case name is accepted. Lower-case flags are computed by
the explain tool and are not scheduler state: bpf_* restates a condition of
timpani.bpf.c, node_* restates a condition of timpani-n user space,
derived_* comes from the Event/Job layer or the design: derived_mit_violation,
derived_deadline_miss and derived_done_late restate code of libtimpani_evt
and TIMPANI-N (the MIT count of the post, the DeadlineMonitor, done);
derived_miss_throttled, derived_miss_not_started and derived_tt_slot_overrun
(and the contract field derived_tt_blocking_us) restate P2 design that is
not built. The prefix is kept as an interface name.
Lower-case flags must be known, sit on the step they belong to, and all
known flags keep the order of FLAG_ORDER.

validate_lines() returns new dicts and never modifies its input.
"""

from __future__ import annotations

import json
import re
from typing import (Any, Callable, Dict, Iterable, Optional, Sequence,
                    Tuple)

import explain_schema_tt as tt

SCHEMA = "timpani-rec/1"

SRC_MODEL = "MODEL"
SRC_MEASURED = "MEASURED"
RUN_MODEL = "model"
CLOCK_MODEL_US = "MODEL_US"
DIRTY_UNKNOWN = "unknown"

SRC_VALUES = (SRC_MODEL, SRC_MEASURED)
RUN_VALUES = (RUN_MODEL, "verdict", "trace")
CLOCK_VALUES = (CLOCK_MODEL_US, "MONOTONIC", "REALTIME_ONCE_OFFSET", "TAI",
                "NONE")
CLASS_TT = "tt"
CLASS_CBS = "cbs"
CLASS_VALUES = (CLASS_TT, CLASS_CBS)
ORIGIN_VALUES = ("scheduler_log", "work_order", "scenario")
ORIGIN_SCENARIO = "scenario"
STEP_ORIGIN_VALUES = (ORIGIN_SCENARIO, "tool")
VERDICT_VALUES = ("PASS", "FAIL", "NOT_RECORDED", "INVALID")
INTERVAL_STATE_VALUES = ("waiting", "active")
THROTTLED_VALUES = (0, 1)
TT_ACTIVE_VALUES = (0, 1)

TIME_SUFFIXES = ("_us", "_ns")

INPUT_DEADLINE = "deadline"
ORIGIN_TOOL = "tool"
FLAG_BUDGET_EXCEED = "bpf_budget_exceed"
FLAG_NEEDS_ENQ_LAST = "bpf_needs_enq_last"
FLAG_MIT_VIOLATION = "derived_mit_violation"
FLAG_DEADLINE_MISS = "derived_deadline_miss"
FLAG_MISS_THROTTLED = "derived_miss_throttled"
FLAG_MISS_NOT_STARTED = "derived_miss_not_started"
FLAG_DONE_LATE = "derived_done_late"
FLAG_TT_PREEMPT = tt.FLAG_TT_PREEMPT
FLAG_TT_HOLDS = tt.FLAG_TT_HOLDS
FLAG_TT_DMISS = tt.FLAG_TT_DMISS
FLAG_KICK_HELD_BACK = tt.FLAG_KICK_HELD_BACK
FLAG_TT_REPORTED = tt.FLAG_TT_REPORTED
FLAG_TT_SLOT_OVERRUN = tt.FLAG_TT_SLOT_OVERRUN
FLAG_ORDER = ("THROTTLED", "CARRYOVER", FLAG_BUDGET_EXCEED,
              FLAG_NEEDS_ENQ_LAST, FLAG_TT_PREEMPT, FLAG_TT_HOLDS,
              FLAG_TT_DMISS, FLAG_KICK_HELD_BACK, FLAG_TT_REPORTED,
              FLAG_MIT_VIOLATION, FLAG_DEADLINE_MISS, FLAG_MISS_THROTTLED,
              FLAG_MISS_NOT_STARTED, FLAG_DONE_LATE, FLAG_TT_SLOT_OVERRUN)

KINDS = ("header", "contract", "check", "step")

Record = Dict[str, Any]
Checker = Callable[[str, Any], Optional[str]]


# ---------------------------------------------------------------- builders

def header(*, src: str, run: str, clock: str, node: str, tool: str,
           version: str, commit: str, header_blob: str, dirty: Any,
           masked: bool) -> Record:
    """A new header record. dirty is True, False or "unknown"."""
    return {"kind": "header", "schema": SCHEMA, "src": src, "run": run,
            "clock": clock, "node": node, "tool": tool, "version": version,
            "commit": commit, "header_blob": header_blob, "dirty": dirty,
            "masked": masked}


def contract(*, task: str, task_class: str, budget_us: Optional[int],
             period_us: Optional[int], deadline_us: Optional[int],
             mit_us: Optional[int], origin: str) -> Record:
    """A new contract record; a value that is not known is None."""
    return {"kind": "contract", "task": task, "class": task_class,
            "budget_us": budget_us, "period_us": period_us,
            "deadline_us": deadline_us, "mit_us": mit_us,
            "origin": origin}


def tt_contract(*, task: str, period_us: Optional[int],
                wcet_us: Optional[int], deadline_us: Optional[int],
                max_dmiss: Optional[int],
                derived_tt_blocking_us: Optional[int], origin: str) -> Record:
    """A new TT contract record in the key order of explain_runner."""
    return {"kind": "contract", "task": task, "class": CLASS_TT,
            "period_us": period_us, "wcet_us": wcet_us,
            "deadline_us": deadline_us, "max_dmiss": max_dmiss,
            "derived_tt_blocking_us": derived_tt_blocking_us,
            "origin": origin}


def check(*, name: str, expected: Any, actual: Any, verdict: str) -> Record:
    """A new check record."""
    return {"kind": "check", "name": name, "expected": expected,
            "actual": actual, "verdict": verdict}


def step(*, t_us: int, input: str, origin: str, rule: str,
         interval_state: str, throttled: int, remaining_us: int,
         window_end_us: Optional[int], interval_seq: int, job: Optional[int],
         queued: int, flags: Iterable[str], charged_us: Optional[int],
         late_us: Optional[int], step_job: Optional[int],
         abs_deadline_us: Optional[int], job_late_us: Optional[int],
         tt_active: int = 0, slice_us: Optional[int] = None,
         tt_abs_deadline_us: Optional[int] = None,
         tt_late_us: Optional[int] = None,
         tt_dmiss_count: Optional[int] = None) -> Record:
    """A new step record in the key order of explain_runner. The TT
    fields default to a step of a scenario without a TT task."""
    return {"kind": "step", "t_us": t_us, "input": input, "origin": origin,
            "rule": rule, "interval_state": interval_state,
            "throttled": throttled, "remaining_us": remaining_us,
            "window_end_us": window_end_us, "interval_seq": interval_seq,
            "job": job, "queued": queued, "tt_active": tt_active,
            "flags": list(flags), "charged_us": charged_us,
            "late_us": late_us, "slice_us": slice_us, "step_job": step_job,
            "abs_deadline_us": abs_deadline_us, "job_late_us": job_late_us,
            "tt_abs_deadline_us": tt_abs_deadline_us,
            "tt_late_us": tt_late_us, "tt_dmiss_count": tt_dmiss_count}


# ---------------------------------------------------------------- field checks

def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _string(key: str, value: Any) -> Optional[str]:
    if isinstance(value, str):
        return None
    return f"{key} must be a string"


def _time(key: str, value: Any) -> Optional[str]:
    if value is None or (_is_int(value) and value >= 0):
        return None
    return f"{key} must be a non-negative integer or null"


def _positive_time(key: str, value: Any) -> Optional[str]:
    if value is None or (_is_int(value) and value >= 1):
        return None
    return f"{key} must be a positive integer or null"


def _count(key: str, value: Any) -> Optional[str]:
    if _is_int(value) and value >= 0:
        return None
    return f"{key} must be a non-negative integer"


def _count_or_null(key: str, value: Any) -> Optional[str]:
    if value is None or (_is_int(value) and value >= 0):
        return None
    return f"{key} must be a non-negative integer or null"


def _job_number(key: str, value: Any) -> Optional[str]:
    if value is None or (_is_int(value) and value >= 1):
        return None
    return f"{key} must be a Job number (1, 2, ...) or null"


def _boolean(key: str, value: Any) -> Optional[str]:
    if isinstance(value, bool):
        return None
    return f"{key} must be true or false"


def _any(key: str, value: Any) -> Optional[str]:
    return None


def _enum(*allowed: Any) -> Checker:
    def checker(key: str, value: Any) -> Optional[str]:
        if not isinstance(value, bool) and value in allowed:
            return None
        names = ", ".join(str(a) for a in allowed)
        return f"{key} has unknown value {value!r} (allowed: {names})"
    return checker


def _dirty(key: str, value: Any) -> Optional[str]:
    if isinstance(value, bool) or value == DIRTY_UNKNOWN:
        return None
    return f"{key} must be true, false or \"{DIRTY_UNKNOWN}\""


def _flags(key: str, value: Any) -> Optional[str]:
    if isinstance(value, list) and all(isinstance(f, str) for f in value):
        return None
    return f"{key} must be a list of strings"


FIELDS: Dict[str, Dict[str, Checker]] = {
    "header": {
        "schema": _enum(SCHEMA), "src": _enum(*SRC_VALUES),
        "run": _enum(*RUN_VALUES), "clock": _enum(*CLOCK_VALUES),
        "node": _string, "tool": _string, "version": _string,
        "commit": _string, "header_blob": _string, "dirty": _dirty,
        "masked": _boolean,
    },
    "contract": {
        "task": _string, "class": _enum(*CLASS_VALUES), "budget_us": _time,
        "period_us": _time, "deadline_us": _time,
        "mit_us": _positive_time,
        "origin": _enum(*ORIGIN_VALUES),
    },
    "contract_tt": {
        "task": _string, "class": _enum(CLASS_TT), "period_us": _time,
        "wcet_us": _time, "deadline_us": _time, "max_dmiss": _count_or_null,
        "derived_tt_blocking_us": _time, "origin": _enum(*ORIGIN_VALUES),
    },
    "check": {
        "name": _string, "expected": _any, "actual": _any,
        "verdict": _enum(*VERDICT_VALUES),
    },
    "step": {
        "t_us": _time, "input": _string,
        "origin": _enum(*STEP_ORIGIN_VALUES), "rule": _string,
        "interval_state": _enum(*INTERVAL_STATE_VALUES),
        "throttled": _enum(*THROTTLED_VALUES), "remaining_us": _time,
        "window_end_us": _time, "interval_seq": _count, "job": _job_number,
        "queued": _count, "tt_active": _enum(*TT_ACTIVE_VALUES),
        "flags": _flags, "charged_us": _time, "late_us": _time,
        "slice_us": _time, "step_job": _job_number, "abs_deadline_us": _time,
        "job_late_us": _time, "tt_abs_deadline_us": _time,
        "tt_late_us": _time, "tt_dmiss_count": _count_or_null,
    },
}


# ---------------------------------------------------------------- record rules

def _mit_premise_error(mit: Optional[int], period: Optional[int],
                       deadline: Optional[int]) -> Optional[str]:
    if mit is None:
        return None
    if period is not None and period > mit:
        return (f"contract: mit_us {mit} is below period_us {period}: the "
                "design assumes T_s <= MIT (period_us <= mit_us)")
    if deadline is not None and deadline > mit:
        return (f"contract: deadline_us {deadline} is above mit_us {mit}: "
                "the design assumes D <= MIT (REQ-008 CBS-004)")
    return None


def _contract_error(record: Record) -> Optional[str]:
    if record["class"] == CLASS_TT:
        return tt.tt_contract_error(record)
    return _premise_error(record)


def _premise_error(record: Record) -> Optional[str]:
    """Design premises of a scenario contract, in the runner's order:
    T_s <= MIT, D <= MIT (REQ-008 CBS-004), C <= D (REQ-008 MOD-004,
    DDR-008 D-09; the budget is C_s = C by REQ-008 §2.9)."""
    if record["origin"] != ORIGIN_SCENARIO:
        return None
    budget, deadline = record["budget_us"], record["deadline_us"]
    problem = _mit_premise_error(record["mit_us"], record["period_us"],
                                 deadline)
    if problem or budget is None or deadline is None or budget <= deadline:
        return problem
    return (f"contract: budget_us {budget} is above deadline_us {deadline}: "
            "the design assumes C <= D (REQ-008 MOD-004, DDR-008 D-09; "
            "budget C_s = C)")


UPPER_FLAG = re.compile(r"[A-Z][A-Z0-9_]*\Z")


def _flag_name_error(flags: Sequence[str]) -> Optional[str]:
    for flag in flags:
        if flag not in FLAG_ORDER and not UPPER_FLAG.match(flag):
            return (f"unknown flag {flag!r}: lower-case flags are computed "
                    "by the tool and must be one of "
                    f"{', '.join(f for f in FLAG_ORDER if f.islower())}")
    if len(set(flags)) != len(flags):
        twice = next(f for f in flags if flags.count(f) > 1)
        return f"flag {twice} appears twice"
    known = [f for f in flags if f in FLAG_ORDER]
    if known != sorted(known, key=FLAG_ORDER.index):
        return ("flags are out of order: the order is "
                f"{', '.join(FLAG_ORDER)}")
    return None


def _flag_place_error(s: Record) -> Optional[str]:
    """Each tool flag sits only on the step it belongs to."""
    flags, rule, op = s["flags"], s["rule"], s["input"]
    enter = rule == "R2_throttle_enter"
    if enter != (FLAG_BUDGET_EXCEED in flags):
        return (f"{FLAG_BUDGET_EXCEED} belongs on every R2_throttle_enter "
                "step and on no other step")
    if FLAG_NEEDS_ENQ_LAST in flags and not enter:
        return f"{FLAG_NEEDS_ENQ_LAST} belongs only on R2_throttle_enter"
    if FLAG_MIT_VIOLATION in flags and op != "post":
        return f"{FLAG_MIT_VIOLATION} belongs only on a post step"
    is_deadline = op == INPUT_DEADLINE
    if is_deadline != (FLAG_DEADLINE_MISS in flags):
        return (f"{FLAG_DEADLINE_MISS} belongs on every deadline step and "
                "on no other step")
    if is_deadline and (s["throttled"] == 1) != (FLAG_MISS_THROTTLED
                                                in flags):
        return (f"{FLAG_MISS_THROTTLED} is set exactly when throttled is 1 "
                "at the deadline")
    for flag in (FLAG_MISS_THROTTLED, FLAG_MISS_NOT_STARTED):
        if flag in flags and not is_deadline:
            return f"{flag} belongs only on a deadline step"
    if FLAG_DONE_LATE in flags and op != "done":
        return f"{FLAG_DONE_LATE} belongs only on a done step"
    return None


def _lateness_error(s: Record) -> Optional[str]:
    """job_late_us and derived_done_late describe the same late done."""
    late = s["job_late_us"]
    if (late is not None) != (FLAG_DONE_LATE in s["flags"]):
        return (f"job_late_us is set exactly on a step with {FLAG_DONE_LATE}")
    if late is None:
        return None
    deadline = s["abs_deadline_us"]
    if deadline is None or late < 1 or late != s["t_us"] - deadline:
        return ("job_late_us must be t_us - abs_deadline_us and above 0 "
                "(a done exactly at the deadline is on time)")
    return None


def _step_error(s: Record) -> Optional[str]:
    if (s["origin"] == ORIGIN_TOOL) != (s["input"] == INPUT_DEADLINE):
        return ("origin tool goes exactly with input deadline: the tool "
                "generates deadline steps, the scenario gives every other "
                "input")
    if (s["step_job"] is None) != (s["abs_deadline_us"] is None):
        return "abs_deadline_us is set exactly when step_job is set"
    return (_flag_name_error(s["flags"]) or _flag_place_error(s)
            or _lateness_error(s) or tt.tt_step_error(s))


# ---------------------------------------------------------------- validation

def _checker_for(key: str, declared: Checker) -> Checker:
    """Time fields are checked as times unless declared positive times."""
    if declared is _positive_time:
        return declared
    if key.endswith(TIME_SUFFIXES):
        return _time
    return declared


def _parse(text: str) -> Record:
    stripped = text.rstrip("\r\n")
    if not stripped.strip():
        raise ValueError("blank line")
    try:
        record = json.loads(stripped)
    except json.JSONDecodeError as err:
        raise ValueError(f"not valid JSON ({err.msg})") from None
    if not isinstance(record, dict):
        raise ValueError("a record must be a JSON object")
    return record


def _fields_of(kind: str, record: Record) -> Dict[str, Checker]:
    """The fields of a record; a contract of class tt has its own."""
    if kind == "contract" and record.get("class") == CLASS_TT:
        return FIELDS["contract_tt"]
    return FIELDS[kind]


def _field_errors(kind: str, record: Record) -> Optional[str]:
    fields = _fields_of(kind, record)
    missing = [key for key in fields if key not in record]
    if missing:
        return f"{kind} record misses required key(s): {', '.join(missing)}"
    unknown = [key for key in record if key != "kind" and key not in fields]
    if unknown:
        return f"{kind} record has unknown key(s): {', '.join(unknown)}"
    order = ["kind", *fields]
    if list(record) != order:
        return (f"{kind} record keys are out of order: the order is "
                f"{', '.join(order)}")
    for key, declared in fields.items():
        problem = _checker_for(key, declared)(key, record[key])
        if problem:
            return problem
    return None


def _pair_error(record: Record) -> Optional[str]:
    is_model = record["src"] == SRC_MODEL
    if is_model != (record["run"] == RUN_MODEL):
        return (f"src {record['src']} does not fit run {record['run']}: "
                f"MODEL goes only with run {RUN_MODEL}")
    if is_model != (record["clock"] == CLOCK_MODEL_US):
        return (f"src {record['src']} does not fit clock {record['clock']}: "
                f"MODEL goes only with clock {CLOCK_MODEL_US}")
    return None


def _record_error(record: Record, is_first: bool) -> Optional[str]:
    kind = record.get("kind")
    problem = _kind_error(record, kind, is_first)
    if problem is None and kind in KIND_CHECKS:
        problem = KIND_CHECKS[kind](record)
    return problem


def _kind_error(record: Record, kind: Any, is_first: bool) -> Optional[str]:
    kind = record.get("kind")
    if is_first and kind != "header":
        return "the first record must be a header"
    if not is_first and kind == "header":
        return "a header is allowed only on the first line"
    if kind not in KINDS:
        return f"unknown kind {kind!r}"
    return _field_errors(kind, record)


KIND_CHECKS: Dict[str, Callable[[Record], Optional[str]]] = {
    "header": _pair_error,
    "contract": _contract_error,
    "step": _step_error,
}


def validate_lines(lines: Iterable[str], first_number: int = 1
                   ) -> Tuple[Record, ...]:
    """Parse and check record lines; raise ValueError naming the line.

    first_number is the line number of the first line in messages; a tool
    that prepends a header passes 0 so that numbers match the input file.
    """
    records = []
    for number, text in enumerate(lines, start=first_number):
        try:
            record = _parse(text)
        except ValueError as err:
            raise ValueError(f"line {number}: {err}") from None
        problem = _record_error(record, is_first=not records)
        if problem:
            raise ValueError(f"line {number}: {problem}")
        records.append(record)
    if not records:
        raise ValueError("no records: the first line must be a header")
    return tuple(records)
