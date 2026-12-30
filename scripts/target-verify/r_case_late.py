# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Steps of case B-late (feature 008 P1, late binding): the table is sent and
applied before the applications exist; they start late_app_delay_s after
the table, and timpani-n binds them by its late binding scan (main.cpp
apply_table_from_o and run_late_binding_scan of the P1 tree). Its lines,
with the usual "[main] " prefix (fixed for the daemon and these tools):

    Table applied with unresolved task(s): <name>[,<name>...]
    Late binding: found <name>[,<name>...]; applying the stored table again
    Late binding done: unresolved=<name>[,<name>...]   (or unresolved=-)

The late binding sends no second TableApplied, so T0 is the stamp of the
first "Late binding done: unresolved=-" after the start of the last
application (with every needed registration line there), not a
TableApplied line. Keys of result.txt: late_table_applied_ok,
late_table_applied_unix, late_unresolved_lines, late_found_lines,
late_done_unix, late_done_after_app_s, late_order_ok. The 3 s judgement is
in r_summary_p1.py.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence, Tuple

import r_case_ready as ready
from r_case_ctx import RunContext
from r_case_record import fmt3, fmt6
from r_proc import wait_until

UNRESOLVED = "[main] Table applied with unresolved task(s): "
FOUND = "[main] Late binding: found "
DONE_CLEAR = "[main] Late binding done: unresolved=-"
# "Task not found" is expected here; a rejected CBS entry is not.
TABLE_FAILURES_N = ("[main] CBS entry rejected",)
APP_LABELS = ("consumer", "producer")
NA = "n/a"
Lines = Sequence[Tuple[float, str]]


@dataclass(frozen=True)
class LateFacts:
    unresolved: Tuple[float, ...]
    found: Tuple[float, ...]
    done_clear: Tuple[float, ...]


def late_facts(n_lines: Lines) -> LateFacts:
    def stamps(needle: str) -> Tuple[float, ...]:
        return tuple(t for t, text in n_lines if needle in text)
    return LateFacts(stamps(UNRESOLVED), stamps(FOUND), stamps(DONE_CLEAR))


def first_done(facts: LateFacts, since: float) -> Optional[float]:
    return next((t for t in facts.done_clear if t >= since), None)


def order_ok(facts: LateFacts, done: Optional[float]) -> bool:
    """unresolved, then found, then done (first of each)."""
    if done is None or not facts.unresolved or not facts.found:
        return False
    return facts.unresolved[0] <= facts.found[0] <= done


def late_keys(facts: LateFacts, last_start: Optional[float]
              ) -> Tuple[Tuple[str, str], ...]:
    done = None if last_start is None else first_done(facts, last_start)
    after = NA if done is None else fmt3(done - last_start)
    return (("late_unresolved_lines", str(len(facts.unresolved))),
            ("late_found_lines", str(len(facts.found))),
            ("late_done_unix", NA if done is None else fmt6(done)),
            ("late_done_after_app_s", after),
            ("late_order_ok", str(int(order_ok(facts, done)))))


def _n_lines(ctx: RunContext) -> Lines:
    return ready.lines_of(ctx.run_file("n.log"))


def applied_stamp(ctx: RunContext) -> Optional[float]:
    """Stamp of the first TableApplied success=1 at timpani-o, once
    timpani-n has logged the unresolved names of that apply."""
    if not late_facts(_n_lines(ctx)).unresolved:
        return None
    applied = [t for t, text in ready.lines_of(ctx.run_file("o.log"))
               if ready.APPLIED_RE.search(text)]
    return applied[0] if applied else None


def wait_watching(ctx: RunContext, is_ready, limit_s: float,
                  failures=()) -> Optional[str]:
    """Wait for a condition; the abort watches the started processes and
    the failure lines. None, or the miss detail."""
    result = wait_until(is_ready, ready.abort_for(ctx, None, failures),
                        limit_s, ctx.deps.clock, ctx.limits.poll_s)
    return None if result.ok else result.reason


def wait_first_table(ctx: RunContext) -> Optional[str]:
    failures = (("o.log", ready.TABLE_FAILURES_O),
                ("n.log", TABLE_FAILURES_N))
    detail = wait_watching(ctx, lambda: applied_stamp(ctx) is not None,
                           ctx.limits.table_ready_s, failures)
    stamp = applied_stamp(ctx)
    ctx.note("late_table_applied_ok", int(stamp is not None))
    ctx.note("late_table_applied_unix", NA if stamp is None else fmt6(stamp))
    return detail


def wait_app_delay(ctx: RunContext) -> Optional[str]:
    """Until late_app_delay_s after the table (the applications start
    then); the abort still watches the started processes."""
    start = applied_stamp(ctx)
    if start is None:
        return "no applied table"
    target = start + ctx.limits.late_app_delay_s
    return wait_watching(
        ctx, lambda: ctx.wall() >= target,
        ctx.limits.late_app_delay_s + ctx.limits.table_ready_s)


def last_app_start(ctx: RunContext) -> Optional[float]:
    starts = [ctx.children[label].start_unix for label in APP_LABELS
              if label in ctx.children]
    return max(starts) if starts else None


def _bound(ctx: RunContext, with_tt: bool, with_cbs: bool,
           since: float) -> Optional[float]:
    """T0: the first done line at or after since, with the registrations."""
    lines = _n_lines(ctx)
    tt = any(ready.TT_REG_RE.search(text) for _, text in lines)
    cbs = any(ready.CBS_REG_RE.search(text) for _, text in lines)
    if (with_tt and not tt) or (with_cbs and not cbs):
        return None
    return first_done(late_facts(lines), since)


def wait_late_binding(ctx: RunContext, with_tt: bool, with_cbs: bool
                      ) -> Tuple[Optional[str], Optional[float]]:
    """(miss detail or None, T0). The keys are noted in both cases."""
    since = last_app_start(ctx)
    if since is None:
        return "no application started", None
    detail = wait_watching(
        ctx, lambda: _bound(ctx, with_tt, with_cbs, since) is not None,
        ctx.limits.late_bind_wait_s, (("n.log", TABLE_FAILURES_N),))
    for key, value in late_keys(late_facts(_n_lines(ctx)), since):
        ctx.note(key, value)
    return detail, _bound(ctx, with_tt, with_cbs, since)
