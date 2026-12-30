# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
TT captions for explain_caption.py: the caption of a TT step (tt_release,
tt_run_start, tt_sleep), of a replenish check (kick, no_kick), and the
sentences a CBS step gets when TT is its cause (a preempted run, a wait for
TT, a resume after it, a late promotion, a held-back kick, a deadline miss
while TT holds the CPU). Texts are in explain_text_tt_en.py and
explain_text_tt_ko.py; every sentence names where its rule comes from
(job_fsm.h, timpani.bpf.c, timpani-n user space, or the design for a P2
part that is not built).

A sentence about TT is added only when the records show TT as the cause;
nothing here modifies its input.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

import explain_schema_tt as tt
import explain_text
import explain_tt

Record = Dict[str, Any]
TtContext = explain_tt.TtContext
PROMOTE_REFILL = "R3_refill"
DEADLINE = "deadline"
UNKNOWN_TASK = "?"


def _say(lang: str, key: str, **values: Any) -> str:
    return explain_text.text(lang, key, **values)


def _join(parts: List[str]) -> str:
    return " ".join(p for p in parts if p)


def _holds_note(c: TtContext, lang: str) -> str:
    return _say(lang, "cap_tt_holds") if c.hold_starts else ""


# ---------------------------------------------------------------- TT steps

def _release(s: Record, c: TtContext, contract: Record, lang: str) -> str:
    wcet = contract.get("wcet_us") or 0
    preempts = (_say(lang, "cap_tt_release_preempts") if c.preempts_cbs
                else "")
    return _join([_say(lang, "cap_tt_release", task=contract.get(
        "task", UNKNOWN_TASK), t=s["t_us"], deadline=s["tt_abs_deadline_us"],
        slot_end=s["t_us"] + wcet), preempts, _holds_note(c, lang)])


def _run(s: Record, c: TtContext, contract: Record, lang: str) -> str:
    release = c.release_us
    late = (_say(lang, "cap_tt_run_after", gap=s["t_us"] - release)
            if release is not None and s["t_us"] > release else "")
    return _join([_say(lang, "cap_tt_run", task=contract.get(
        "task", UNKNOWN_TASK)), late, _holds_note(c, lang)])


def _report(s: Record, c: TtContext, limit: int, lang: str) -> str:
    if tt.FLAG_TT_REPORTED in s["flags"]:
        return _say(lang, "cap_tt_reported", limit=limit)
    if limit == 0:
        return _say(lang, "cap_tt_no_limit")
    if s["tt_dmiss_count"] > limit and c.reported_before:
        return _say(lang, "cap_tt_report_once", limit=limit)
    return _say(lang, "cap_tt_logged", limit=limit)


def _judgement(s: Record, c: TtContext, contract: Record, lang: str) -> str:
    if tt.FLAG_TT_DMISS not in s["flags"]:
        return _say(lang, "cap_tt_on_time")
    return _join([_say(lang, "cap_tt_dmiss", late=s["tt_late_us"],
                       count=s["tt_dmiss_count"]),
                  _report(s, c, contract.get("max_dmiss") or 0, lang),
                  _say(lang, "cap_tt_no_action")])


def _slot(s: Record, c: TtContext, contract: Record, lang: str) -> str:
    if c.release_us is None:
        return ""
    slot_end = c.release_us + (contract.get("wcet_us") or 0)
    if tt.FLAG_TT_SLOT_OVERRUN in s["flags"]:
        return _say(lang, "cap_tt_overrun", over=s["t_us"] - slot_end,
                    slot_end=slot_end)
    return _say(lang, "cap_tt_in_slot", slot_end=slot_end)


def _sleep(s: Record, c: TtContext, contract: Record, lang: str) -> str:
    hold_end = _say(lang, "cap_tt_hold_end") if c.hold_ends else ""
    return _join([
        _say(lang, "cap_tt_sleep", task=contract.get("task", UNKNOWN_TASK),
             t=s["t_us"], deadline=s["tt_abs_deadline_us"]),
        _judgement(s, c, contract, lang), _slot(s, c, contract, lang),
        _say(lang, "cap_tt_inactive"), hold_end])


# ---------------------------------------------------------------- checks

def _window_passed(s: Record) -> bool:
    end = s["window_end_us"]
    return end is not None and end <= s["t_us"]


def _no_kick(s: Record, lang: str) -> str:
    if tt.FLAG_KICK_HELD_BACK in s["flags"]:
        return _say(lang, "cap_kick_held")
    if s["throttled"] == 1:
        return _say(lang, "cap_no_kick_window", window_end=s["window_end_us"])
    rule4 = (_say(lang, "cap_no_kick_rule4", window_end=s["window_end_us"])
             if _window_passed(s) and s["interval_state"] == "active"
             else "")
    return _join([_say(lang, "cap_no_kick_idle"), rule4])


def _check(s: Record, c: TtContext, contract: Record, lang: str) -> str:
    if s["rule"] == tt.KICK:
        return _say(lang, "cap_kick")
    return _no_kick(s, lang)


TT_CAPTIONS: Dict[str, Callable[[Record, TtContext, Record, str], str]] = {
    "TT_release": _release,
    "TT_run": _run,
    "TT_sleep": _sleep,
    tt.KICK: _check,
    tt.NO_KICK: _check,
}


def is_tt_rule(rule: str) -> bool:
    return rule in TT_CAPTIONS


def tt_caption(s: Record, c: TtContext, contract: Optional[Record],
               lang: str) -> str:
    """The caption of a TT step or a replenish check."""
    return TT_CAPTIONS[s["rule"]](s, c, contract or {}, lang)


# ---------------------------------------------------------------- CBS steps

def _resume_notes(s: Record, c: TtContext, lang: str) -> List[str]:
    notes = []
    if c.waited_for_tt is not None:
        start, end = c.waited_for_tt
        notes.append(_say(lang, "cap_run_after_tt", start=start, end=end))
        if _window_passed(s) and s["throttled"] == 0:
            notes.append(_say(lang, "cap_rule4_tt",
                              window_end=s["window_end_us"],
                              remaining=s["remaining_us"]))
    slice_us = s["slice_us"]
    if slice_us is not None and slice_us < s["remaining_us"]:
        notes.append(_say(lang, "cap_slice_tt", slice=slice_us,
                          next=s["t_us"] + slice_us))
    return notes


def _promote_notes(s: Record, c: TtContext, lang: str) -> List[str]:
    wait, late = c.waited_for_tt, s["late_us"]
    if wait is None or not late:
        return []
    old_end = s["t_us"] - late
    if not wait[0] <= old_end < wait[1]:
        return []
    notes = [_say(lang, "cap_promote_tt", start=wait[0], end=wait[1],
                  late=late)]
    if c.held_back_checks:
        checks = ", ".join(str(t) for t in c.held_back_checks)
        notes.append(_say(lang, "cap_promote_held", checks=checks))
    return notes


def cbs_notes(s: Record, c: TtContext, lang: str) -> str:
    """Sentences a CBS or Event/Job step gets when TT is its cause."""
    notes: List[str] = []
    if s["input"] == tt.RUN_END and tt.FLAG_TT_PREEMPT in s["flags"]:
        notes.append(_say(lang, "cap_tt_preempted"))
    if s["input"] == tt.RUN_START:
        notes += _resume_notes(s, c, lang)
    if s["rule"] == PROMOTE_REFILL:
        notes += _promote_notes(s, c, lang)
    if s["input"] == DEADLINE and tt.FLAG_TT_HOLDS in s["flags"]:
        notes.append(_say(lang, "cap_deadline_tt"))
    elif c.hold_starts:
        notes.append(_say(lang, "cap_tt_holds"))
    return _join(notes)
