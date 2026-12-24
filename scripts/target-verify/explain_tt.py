# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
TT analysis for explain_view.py: plain numbers and facts read from the
explain-mode step records and the TT contract, shared by the drawing
(explain_draw_tt.py) and the captions (explain_caption_tt.py).

The TT layer (timpani-n/tests/explain/README.md, "TT layer") restates
conditions of timpani.bpf.c and timpani-n user space; it is never part of
the job_fsm.h state. TT timing is scenario input: every time here is read
from a step, never computed from the table.

Nothing here reads files or modifies its input; every function returns new
tuples or frozen dataclasses.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

import explain_schema_tt as tt
import explain_svg

Step = Dict[str, Any]
Span = Tuple[int, int]

PROMOTE_REFILL = "R3_refill"
CBS_RUNNING_AFTER = "run_start"
CBS_STOPPED_AFTER = "run_end"


@dataclass(frozen=True)
class TtRun:
    """One release of the TT task: its slot, deadline and run (None: not
    seen in the steps)."""
    release_us: int
    slot_end_us: int
    deadline_us: int
    start_us: Optional[int]
    end_us: Optional[int]
    missed: bool
    late_us: Optional[int]
    overrun: bool
    reported: bool
    count: Optional[int]


@dataclass(frozen=True)
class TtContext:
    """What a caption needs to know about the TT layer at one step.

    preempts_cbs: on a tt_release, the CBS task was running before it.
    hold_starts: bpf_tt_holds_dispatch is set here and not on the step
        before (the CBS task starts to wait for TT).
    hold_ends: the flag was set on the step before and is not set here.
    waited_for_tt: on a run_start or R3_refill that comes when a wait for
        TT ends, (start, end) of that wait, else None.
    held_back_checks: on R3_refill, the times of the replenish checks with
        node_kick_held_back since the old window end.
    release_us: on a TT step, the release of the current run.
    reported_before: on a tt_sleep, an earlier tt_sleep had
        node_tt_dmiss_reported.
    """
    preempts_cbs: bool = False
    hold_starts: bool = False
    hold_ends: bool = False
    waited_for_tt: Optional[Span] = None
    held_back_checks: Tuple[int, ...] = ()
    release_us: Optional[int] = None
    reported_before: bool = False


# ---------------------------------------------------------------- runs

def _run_of(release: Step, after: Sequence[Step], wcet_us: int) -> TtRun:
    start = next((s for s in after if s["input"] == tt.TT_RUN_START), None)
    sleep = next((s for s in after if s["input"] == tt.TT_SLEEP), None)
    flags = () if sleep is None else sleep["flags"]
    return TtRun(
        release_us=release["t_us"],
        slot_end_us=release["t_us"] + wcet_us,
        deadline_us=release["tt_abs_deadline_us"],
        start_us=None if start is None else start["t_us"],
        end_us=None if sleep is None else sleep["t_us"],
        missed=tt.FLAG_TT_DMISS in flags,
        late_us=None if sleep is None else sleep["tt_late_us"],
        overrun=tt.FLAG_TT_SLOT_OVERRUN in flags,
        reported=tt.FLAG_TT_REPORTED in flags,
        count=None if sleep is None else sleep["tt_dmiss_count"])


def _until_next_release(steps: Sequence[Step], index: int
                        ) -> Sequence[Step]:
    rest = steps[index + 1:]
    end = next((i for i, s in enumerate(rest)
                if s["input"] == tt.TT_RELEASE), len(rest))
    return rest[:end]


def tt_runs(steps: Sequence[Step], tt_contract: Optional[Step]
            ) -> Tuple[TtRun, ...]:
    """One TtRun per tt_release, in step order; () without a TT task."""
    if tt_contract is None:
        return ()
    return tuple(_run_of(s, _until_next_release(steps, i),
                         tt_contract["wcet_us"])
                 for i, s in enumerate(steps)
                 if s["input"] == tt.TT_RELEASE)


def hold_spans(steps: Sequence[Step], axis_end_us: int
               ) -> Tuple[Span, ...]:
    """Spans in which bpf_tt_holds_dispatch is set: the CBS task waits
    while a TT task is active."""
    return explain_svg.spans(steps, lambda s: tt.FLAG_TT_HOLDS in s["flags"],
                             lambda s: tt.FLAG_TT_HOLDS not in s["flags"],
                             axis_end_us)


# ---------------------------------------------------------------- contexts

def _holds(s: Optional[Step]) -> bool:
    return s is not None and tt.FLAG_TT_HOLDS in s["flags"]


def _cbs_running_before(steps: Sequence[Step]) -> Tuple[bool, ...]:
    result: List[bool] = []
    running = False
    for s in steps:
        result.append(running)
        if s["input"] == CBS_RUNNING_AFTER:
            running = True
        elif s["input"] == CBS_STOPPED_AFTER:
            running = False
    return tuple(result)


def _wait_ending_at(s: Step, waits: Sequence[Span]) -> Optional[Span]:
    if s["input"] != CBS_RUNNING_AFTER and s["rule"] != PROMOTE_REFILL:
        return None
    return next((w for w in waits if w[1] == s["t_us"]), None)


def _held_back_since(steps: Sequence[Step], s: Step) -> Tuple[int, ...]:
    if s["rule"] != PROMOTE_REFILL or not s["late_us"]:
        return ()
    old_end = s["t_us"] - s["late_us"]
    return tuple(c["t_us"] for c in steps
                 if tt.FLAG_KICK_HELD_BACK in c["flags"]
                 and old_end <= c["t_us"] <= s["t_us"])


def _releases(steps: Sequence[Step]) -> Tuple[Optional[int], ...]:
    result: List[Optional[int]] = []
    current: Optional[int] = None
    for s in steps:
        if s["input"] == tt.TT_RELEASE:
            current = s["t_us"]
        result.append(current if s["input"] in tt.TT_INPUTS else None)
    return tuple(result)


def _reported_before(steps: Sequence[Step]) -> Tuple[bool, ...]:
    result: List[bool] = []
    reported = False
    for s in steps:
        result.append(reported and s["input"] == tt.TT_SLEEP)
        reported = reported or tt.FLAG_TT_REPORTED in s["flags"]
    return tuple(result)


def tt_contexts(steps: Sequence[Step], tt_contract: Optional[Step]
                ) -> Tuple[TtContext, ...]:
    """One TtContext per step; plain defaults without a TT task."""
    if tt_contract is None:
        return tuple(TtContext() for _ in steps)
    waits = hold_spans(steps, steps[-1]["t_us"] if steps else 0)
    running = _cbs_running_before(steps)
    releases = _releases(steps)
    reported = _reported_before(steps)
    before = (None,) + tuple(steps[:-1])
    return tuple(TtContext(
        preempts_cbs=s["input"] == tt.TT_RELEASE and running[i],
        hold_starts=_holds(s) and not _holds(before[i]),
        hold_ends=_holds(before[i]) and not _holds(s),
        waited_for_tt=_wait_ending_at(s, waits),
        held_back_checks=_held_back_since(steps, s),
        release_us=releases[i],
        reported_before=reported[i]) for i, s in enumerate(steps))
