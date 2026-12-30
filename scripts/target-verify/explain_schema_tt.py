# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
The TT part of the record format "timpani-rec/1" (rec_schema.py): the TT
flags, the TT contract checks and the rules one step record must keep on
its TT fields (timpani-n/tests/explain/README.md, "TT layer", "Output
format", "Flags, in this order").

These are consistency checks of one record: the record must say what the
restated code says for the values it carries. They decide nothing. The
checks that need other records (release times, the miss count, the CBS
task's place) are in explain_sequence_tt.py.

Nothing here modifies its input.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional, Tuple

Record = Dict[str, Any]

FLAG_TT_PREEMPT = "bpf_tt_preempt"
FLAG_TT_HOLDS = "bpf_tt_holds_dispatch"
FLAG_TT_DMISS = "bpf_tt_dmiss"
FLAG_KICK_HELD_BACK = "node_kick_held_back"
FLAG_TT_REPORTED = "node_tt_dmiss_reported"
FLAG_TT_SLOT_OVERRUN = "derived_tt_slot_overrun"

TT_RELEASE = "tt_release"
TT_RUN_START = "tt_run_start"
TT_SLEEP = "tt_sleep"
REPLENISH_CHECK = "replenish_check"
RUN_START = "run_start"
RUN_END = "run_end"
TT_INPUTS = (TT_RELEASE, TT_RUN_START, TT_SLEEP)
TT_RULES = {TT_RELEASE: "TT_release", TT_RUN_START: "TT_run",
            TT_SLEEP: "TT_sleep"}
KICK = "kick"
NO_KICK = "no_kick"
CHECK_RULES = (KICK, NO_KICK)
TT_ACTIVE_AFTER = {TT_RELEASE: 1, TT_SLEEP: 0}

Rule = Callable[[Record], Optional[str]]


# ---------------------------------------------------------------- contract

VALUE_MAX = 4294967295
TT_TIME_KEYS = ("period_us", "wcet_us", "deadline_us")


def _is_int_in(value: Any, low: int) -> bool:
    return (isinstance(value, int) and not isinstance(value, bool)
            and low <= value <= VALUE_MAX)


def _missing_value_error(record: Record) -> Optional[str]:
    """A scenario TT contract carries every value the runner reads (README
    "TT line": the times 1..4294967295, max_dmiss 0..4294967295, written
    as 0 when the line omits it); null belongs to recorded contracts."""
    for key in TT_TIME_KEYS:
        if not _is_int_in(record[key], 1):
            return (f"tt: {key} must be a positive integer (1..{VALUE_MAX}) "
                    "in a scenario contract")
    if not _is_int_in(record["max_dmiss"], 0):
        return (f"tt: max_dmiss must be a non-negative integer "
                f"(0..{VALUE_MAX}) in a scenario contract")
    return None


def tt_contract_error(record: Record) -> Optional[str]:
    """TT checks of a scenario TT contract, in the runner's order
    (README "TT line"); a recorded contract is read as it is."""
    if record["origin"] != "scenario":
        return None
    missing = _missing_value_error(record)
    if missing:
        return missing
    period, wcet = record["period_us"], record["wcet_us"]
    deadline = record["deadline_us"]
    if None not in (wcet, deadline) and wcet > deadline:
        return (f"tt: wcet_us {wcet} is above deadline_us {deadline}: "
                "timpani-o cannot place the slot in its frame "
                "(TtSlotConflict, place_tt_slots)")
    if None not in (deadline, period) and deadline > period:
        return (f"tt: deadline_us {deadline} is above period_us {period}: "
                "the model assumes one run per period (D <= P)")
    return None


# ---------------------------------------------------------------- rules

def _rule_error(s: Record) -> Optional[str]:
    op, rule = s["input"], s["rule"]
    expected = TT_RULES.get(op)
    if expected is not None and rule != expected:
        return f"{op} has rule {expected}, not {rule}"
    if rule in TT_RULES.values() and expected != rule:
        return f"rule {rule} belongs only on {_op_of(rule)}"
    if (op == REPLENISH_CHECK) != (rule in CHECK_RULES):
        return (f"{REPLENISH_CHECK} has rule {KICK} or {NO_KICK}, and "
                "those rules belong on no other input")
    return None


def _op_of(rule: str) -> str:
    return next(op for op, r in TT_RULES.items() if r == rule)


def _tt_active_error(s: Record) -> Optional[str]:
    expected = TT_ACTIVE_AFTER.get(s["input"])
    if expected is None or s["tt_active"] == expected:
        return None
    return f"tt_active is {expected} after {s['input']}"


def _exactly_on(key: str, ops: Tuple[str, ...]) -> Rule:
    names = ", ".join(ops)

    def check(s: Record) -> Optional[str]:
        if (s[key] is None) == (s["input"] not in ops):
            return None
        return f"{key} is set exactly on {names}"
    return check


def _slice_error(s: Record) -> Optional[str]:
    if s["slice_us"] is not None and s["slice_us"] < 1:
        return "slice_us is at least 1 (running sets max(1, ...))"
    return None


def _only_on(flag: str, op: str) -> Rule:
    def check(s: Record) -> Optional[str]:
        if flag in s["flags"] and s["input"] != op:
            return f"{flag} belongs only on a {op} step"
        return None
    return check


def _dmiss_error(s: Record) -> Optional[str]:
    if s["input"] != TT_SLEEP:
        return None
    deadline = s["tt_abs_deadline_us"]
    is_miss = s["t_us"] > deadline
    if is_miss != (FLAG_TT_DMISS in s["flags"]):
        return (f"{FLAG_TT_DMISS} is set exactly when the tt_sleep time is "
                f"later than tt_abs_deadline_us ({s['t_us']} vs {deadline})")
    late = s["tt_late_us"]
    if late is not None and late != s["t_us"] - deadline:
        return "tt_late_us must be t_us - tt_abs_deadline_us"
    if is_miss and s["tt_dmiss_count"] < 1:
        return "tt_dmiss_count counts this miss, so it is at least 1"
    return None


def _late_error(s: Record) -> Optional[str]:
    if (s["tt_late_us"] is None) == (FLAG_TT_DMISS not in s["flags"]):
        return None
    return f"tt_late_us is set exactly on a step with {FLAG_TT_DMISS}"


def _reported_error(s: Record) -> Optional[str]:
    flags = s["flags"]
    if FLAG_TT_REPORTED in flags and FLAG_TT_DMISS not in flags:
        return f"{FLAG_TT_REPORTED} needs {FLAG_TT_DMISS} on the same step"
    return None


def _preempt_error(s: Record) -> Optional[str]:
    if s["input"] != RUN_END:
        return None
    if (s["tt_active"] == 1) == (FLAG_TT_PREEMPT in s["flags"]):
        return None
    return (f"{FLAG_TT_PREEMPT} is set on a run_end exactly when tt_active "
            "is 1: the TT enqueue preempted the run")


def _holds_error(s: Record) -> Optional[str]:
    if FLAG_TT_HOLDS in s["flags"] and s["tt_active"] != 1:
        return f"{FLAG_TT_HOLDS} needs tt_active 1"
    return None


def _promote_due(s: Record) -> bool:
    """cbs_promote_due of job_fsm.h, restated for this check only."""
    end = s["window_end_us"]
    return s["remaining_us"] != 0 or end is None or s["t_us"] >= end


def _check_error(s: Record) -> Optional[str]:
    """replenish_check: the rule is what cbs_replenish_kick returns and the
    held-back flag is replenish_kick_held_back (replenisher.cpp)."""
    if s["input"] != REPLENISH_CHECK:
        return None
    kicks = s["throttled"] == 1 and s["tt_active"] == 0 and _promote_due(s)
    if kicks != (s["rule"] == KICK):
        return (f"rule {s['rule']} does not fit: cbs_replenish_kick returns "
                "1 exactly when the server is throttled, tt_active is 0 and "
                "the promotion is due")
    end = s["window_end_us"]
    held = (s["throttled"] == 1 and end is not None and end <= s["t_us"]
            and s["rule"] == NO_KICK)
    if held != (FLAG_KICK_HELD_BACK in s["flags"]):
        return (f"{FLAG_KICK_HELD_BACK} is set exactly when the server is "
                "throttled, its window has ended and no kick was sent")
    return None


def _enq_last_tt_error(s: Record) -> Optional[str]:
    if "bpf_needs_enq_last" in s["flags"] and s["tt_active"] == 1:
        return ("bpf_needs_enq_last never goes with tt_active 1: the TT "
                "task is on the CPU's local DSQ, so enqueue is called in "
                "the default build")
    return None


TT_RECORD_RULES: Tuple[Rule, ...] = (
    _rule_error, _tt_active_error,
    _exactly_on("slice_us", (RUN_START,)), _slice_error,
    _exactly_on("tt_abs_deadline_us", TT_INPUTS),
    _exactly_on("tt_dmiss_count", (TT_SLEEP,)),
    _only_on(FLAG_TT_DMISS, TT_SLEEP), _only_on(FLAG_TT_SLOT_OVERRUN,
                                               TT_SLEEP),
    _only_on(FLAG_TT_PREEMPT, RUN_END),
    _only_on(FLAG_KICK_HELD_BACK, REPLENISH_CHECK),
    _late_error, _dmiss_error, _reported_error, _preempt_error,
    _holds_error, _check_error, _enq_last_tt_error,
)


def tt_step_error(s: Record) -> Optional[str]:
    """The first TT rule one step record breaks, or None."""
    for rule in TT_RECORD_RULES:
        problem = rule(s)
        if problem:
            return problem
    return None
