# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
TT checks over the whole list of explain-mode step records of one scenario
(timpani-n/tests/explain/README.md, "TT layer", "TT release times", "Task
place", "slice_us on run_start"). explain_sequence.py calls them.

They keep the picture from contradicting its own records: tt_active
follows the tt_release and tt_sleep order alone; releases come every
period_us; the TT deadline is the release plus deadline_us; a tt_sleep
carries the slot, miss, count and report values the TT contract gives; the
CBS task's place decides bpf_tt_holds_dispatch and bpf_needs_enq_last; a
run_start carries the restated slice. None of these decides a rule.

Nothing here modifies its input.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Dict, Optional, Sequence

import explain_schema_tt as tt

Step = Dict[str, Any]

NO_TT_UNTIL_US = 4294967295
MIN_SLICE_US = 1
ASLEEP = "asleep"
RELEASED = "released"
RUNNING = "running"
TT_PLACE_NEEDED = {tt.TT_RELEASE: ASLEEP, tt.TT_RUN_START: RELEASED,
                   tt.TT_SLEEP: RUNNING}
TT_PLACE_AFTER = {tt.TT_RELEASE: RELEASED, tt.TT_RUN_START: RUNNING,
                  tt.TT_SLEEP: ASLEEP}
TT_PLACE_ERRORS = {
    tt.TT_RELEASE: "tt_release while the TT task has not slept (tt_sleep)",
    tt.TT_RUN_START: ("tt_run_start needs a released TT task that is not "
                      "running (tt_release first)"),
    tt.TT_SLEEP: "tt_sleep needs a running TT task (tt_run_start first)",
}
CBS_WAITING = ("ready", "throttled")
CBS_PLACE_BY_RULE = {"R2_ready": "ready", "R2_throttle_enter": "throttled",
                     "R2_throttle_stay": "throttled", "R3_refill": "ready",
                     "interval_end": ASLEEP}
CBS_PLACE_BY_INPUT = {"activate": "woken", "run_start": RUNNING}


@dataclass(frozen=True)
class TtSeen:
    """The TT layer and the CBS task's place after the steps so far."""
    tt_active: int = 0
    place: str = ASLEEP
    release_us: Optional[int] = None
    next_release_us: Optional[int] = None
    dmiss_count: int = 0
    reported: bool = False
    cbs_place: str = ASLEEP


def tt_blocking_us(deadline_us: int, period_us: int, wcet_us: int) -> int:
    """B_tt(L) for L = deadline_us with one slot of wcet_us per period_us
    (DDR-008 D-09 (3); README "Admission term")."""
    whole, part = divmod(deadline_us, period_us)
    return whole * wcet_us + min(wcet_us, part)


def contracts_error(cbs: Step, tt_contract: Optional[Step]) -> Optional[str]:
    """derived_tt_blocking_us of the TT contract fits the CBS deadline."""
    if tt_contract is None:
        return None
    values = (cbs["deadline_us"], tt_contract["period_us"],
              tt_contract["wcet_us"])
    if None in values or not tt_contract["period_us"]:
        return None
    expected = tt_blocking_us(*values)
    found = tt_contract["derived_tt_blocking_us"]
    if found == expected:
        return None
    return (f"derived_tt_blocking_us {found} differs from B_tt(L) = "
            f"{expected} for L = deadline_us {values[0]} of the CBS task")


def first_seen(steps: Sequence[Step]) -> TtSeen:
    """The state before the first step: the first release time is read
    from the file (README "TT release times")."""
    first = next((s["t_us"] for s in steps if s["input"] == tt.TT_RELEASE),
                 None)
    return TtSeen(next_release_us=first)


def layer_error(steps: Sequence[Step],
                tt_contract: Optional[Step]) -> Optional[str]:
    """A whole-file error of the TT layer, as "step N: ..." or a line."""
    has_release = any(s["input"] == tt.TT_RELEASE for s in steps)
    if tt_contract is not None and not has_release:
        return ("tt contract without a tt_release: the model needs the "
                "first release time")
    if tt_contract is not None:
        return None
    for number, s in enumerate(steps, start=1):
        if s["input"] in tt.TT_INPUTS:
            return f"step {number}: {s['input']} without a TT contract"
    return None


# ---------------------------------------------------------------- checks

def _release_time_error(s: Step, seen: TtSeen) -> Optional[str]:
    due = seen.next_release_us
    if due is None or s["origin"] != "scenario":
        return None
    if s["input"] == tt.TT_RELEASE and s["t_us"] != due:
        return (f"tt_release at {s['t_us']}: the next release of the table "
                f"is at {due}")
    if s["input"] != tt.TT_RELEASE and s["t_us"] > due:
        return (f"tt_release at {due} is missing: the Timer Master releases "
                "the TT task every period_us")
    return None


def _active_error(s: Step, seen: TtSeen) -> Optional[str]:
    expected = tt.TT_ACTIVE_AFTER.get(s["input"], seen.tt_active)
    if s["tt_active"] == expected:
        return None
    return (f"tt_active {s['tt_active']} does not follow the tt_release and "
            f"tt_sleep order (expected {expected})")


def _place_error(s: Step, seen: TtSeen) -> Optional[str]:
    needed = TT_PLACE_NEEDED.get(s["input"])
    if needed is None or seen.place == needed:
        return None
    return TT_PLACE_ERRORS[s["input"]]


def _deadline_error(s: Step, seen: TtSeen, contract: Step) -> Optional[str]:
    if s["input"] not in tt.TT_INPUTS:
        return None
    release = s["t_us"] if s["input"] == tt.TT_RELEASE else seen.release_us
    expected = release + contract["deadline_us"]
    if s["tt_abs_deadline_us"] == expected:
        return None
    return (f"tt_abs_deadline_us {s['tt_abs_deadline_us']} is not the "
            f"release {release} plus deadline_us ({expected})")


def _sleep_error(s: Step, seen: TtSeen, contract: Step) -> Optional[str]:
    if s["input"] != tt.TT_SLEEP:
        return None
    flags = s["flags"]
    overrun = s["t_us"] > seen.release_us + contract["wcet_us"]
    if overrun != (tt.FLAG_TT_SLOT_OVERRUN in flags):
        return (f"{tt.FLAG_TT_SLOT_OVERRUN} is set exactly when the tt_sleep "
                f"is after the slot end {seen.release_us} + wcet_us")
    is_miss = tt.FLAG_TT_DMISS in flags
    count = seen.dmiss_count + (1 if is_miss else 0)
    if s["tt_dmiss_count"] != count:
        return (f"tt_dmiss_count {s['tt_dmiss_count']} is not the "
                f"FaultMonitor count {count}")
    limit = contract["max_dmiss"] or 0
    report = is_miss and limit > 0 and count > limit and not seen.reported
    if report != (tt.FLAG_TT_REPORTED in flags):
        return (f"{tt.FLAG_TT_REPORTED} is set exactly at the first miss "
                f"whose count is above max_dmiss {limit} (max_dmiss 0: never)")
    return None


def _cbs_place_after(s: Step, seen: TtSeen) -> str:
    if s["input"] == tt.RUN_END:
        return ("preempted" if tt.FLAG_TT_PREEMPT in s["flags"]
                else "stopped")
    return CBS_PLACE_BY_INPUT.get(s["input"],
                                  CBS_PLACE_BY_RULE.get(s["rule"],
                                                        seen.cbs_place))


def _holds_error(s: Step, seen: TtSeen) -> Optional[str]:
    waits = s["tt_active"] == 1 and _cbs_place_after(s, seen) in CBS_WAITING
    if waits == (tt.FLAG_TT_HOLDS in s["flags"]):
        return None
    return (f"{tt.FLAG_TT_HOLDS} is set exactly when a TT task is active and "
            "the CBS task waits (ready or throttled) after the step")


def _enq_last_error(s: Step, seen: TtSeen) -> Optional[str]:
    if s["rule"] != "R2_throttle_enter":
        return None
    needs = seen.cbs_place == "stopped" and s["tt_active"] == 0
    if needs == ("bpf_needs_enq_last" in s["flags"]):
        return None
    return ("bpf_needs_enq_last belongs on an R2_throttle_enter exactly when "
            "the task stopped (run_end) without a TT preemption and no TT "
            f"task is active (here: place {seen.cbs_place}, tt_active "
            f"{s['tt_active']})")


def restated_slice_us(s: Step, seen: TtSeen,
                      tt_contract: Optional[Step]) -> int:
    """The slice running sets: max(1, min(remaining_us,
    us_until_next_tt)) (timpani.bpf.c running, us_until_next_tt)."""
    until = NO_TT_UNTIL_US
    if tt_contract is not None and seen.next_release_us is not None:
        until = max(seen.next_release_us - s["t_us"], MIN_SLICE_US)
    return max(MIN_SLICE_US, min(s["remaining_us"], until))


def _slice_error(s: Step, seen: TtSeen,
                 tt_contract: Optional[Step]) -> Optional[str]:
    if s["input"] != tt.RUN_START:
        return None
    expected = restated_slice_us(s, seen, tt_contract)
    if s["slice_us"] == expected:
        return None
    return (f"slice_us {s['slice_us']} is not the restated slice {expected} "
            "(max(1, min(remaining_us, us_until_next_tt)))")


def step_error(s: Step, seen: TtSeen,
               tt_contract: Optional[Step]) -> Optional[str]:
    """The first TT contradiction of step s after the steps seen; the
    release time rule comes first, as in the runner."""
    timing = (_release_time_error(s, seen) if tt_contract is not None
              else None)
    common = timing or (_active_error(s, seen) or _holds_error(s, seen)
                        or _enq_last_error(s, seen)
                        or _slice_error(s, seen, tt_contract))
    if common or tt_contract is None:
        return common
    return (_place_error(s, seen) or _deadline_error(s, seen, tt_contract)
            or _sleep_error(s, seen, tt_contract))


def after(s: Step, seen: TtSeen, tt_contract: Optional[Step]) -> TtSeen:
    """A new TtSeen that includes step s."""
    op = s["input"]
    changed = replace(seen, tt_active=s["tt_active"],
                      cbs_place=_cbs_place_after(s, seen),
                      place=TT_PLACE_AFTER.get(op, seen.place))
    if op == tt.TT_RELEASE and tt_contract is not None:
        return replace(changed, release_us=s["t_us"],
                       next_release_us=s["t_us"] + tt_contract["period_us"])
    if op == tt.TT_SLEEP:
        return replace(changed, dmiss_count=s["tt_dmiss_count"],
                       reported=(seen.reported
                                 or tt.FLAG_TT_REPORTED in s["flags"]))
    return changed
