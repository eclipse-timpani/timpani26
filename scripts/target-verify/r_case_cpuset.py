# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Steps of case E-cpuset: evttask starts outside the isolated cpuset, so
its worker cbs_task may not run on the CPU of the table, and timpani-n
must not bind it (l2_cpu_check.h and main.cpp at 2b75c7e; SRS-008
FR-N-033, AC-008-19). The runner then moves evttask into the run cgroup,
and the late binding scan (1 s) binds it. r_case_steps.cpuset_setup gives
the order of the steps. Lines of timpani-n:

    [main] L2 task not bound: task=<name> cpu=<n> allowed=<list>
        reason=CPU_NOT_ALLOWED          (one line; one per task and cause)
    [main] Table applied with unresolved task(s): cbs_task
    [main] Activated L2 Event source cbs_task       (only when it is bound)
    [main] Late binding: found cbs_task; applying the stored table again
    [main] Registered CBS task in BPF: cbs_task tid=<n> cpu=<n> ...
    [main] Late binding done: unresolved=-

mock_pullpiri sends one call per workload, so timpani-o can push a table
with the TT workload alone before the one with cbs_task. The step blocked
therefore needs an answer for every table timpani-n has received.

The late binding sends no second TableApplied, so T0 is the stamp of the
done line. The keys of result.txt and their rules are in
r_cpuset_rules.py.

The allowed CPUs of cbs_task are read with sched_getaffinity, the call of
timpani-n, not from /proc: a process in the root cpuset can have CPUs in
Cpus_allowed_list that are possible but not online, which
sched_getaffinity leaves out. The /proc list is a record.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import FrozenSet, Mapping, Optional, Sequence, Tuple

import r_case_late as late
import r_case_ready as ready
from evt_log_parse import ACTIVATED
from r_case_ctx import RunContext
from r_case_record import NA, fmt3, fmt6
from r_config import CBS_TASK, RT_CGROUP, RUN_CGROUP
from r_cpuset_rules import (BOUND_AFTER_KEY, DMISS_KEYS, DMISS_SPAN_S,
                            REASON_NOT_ALLOWED, blocked_problems)
from r_place import expected_allowed, format_cpu_list
from r_place_proc import read_stat_fields, read_status_fields
from r_place_types import (ROLE_CBS, ROLE_CONSUMER_MAIN, ROLE_CONSUMER_RX,
                           ROLE_TT)
from timpani_log_stats import DMISS_TEXTS, TABLE_TEXT

NOT_BOUND_RE = re.compile(
    rf"\[main\] L2 task not bound: task={CBS_TASK} cpu=(\d+) "
    r"allowed=(\S+) reason=(\w+)")
UNRESOLVED_CBS = late.UNRESOLVED + CBS_TASK
CBS_REGISTERED = f"[main] Registered CBS task in BPF: {CBS_TASK} "
CBS_ACTIVATED = ACTIVATED + CBS_TASK
LATE_APPLY_ERROR = "[main] Late binding apply error: "
# Both tasks exist, so a "not found" line is a failure here too.
BLOCKED_FAILURES = (("o.log", ready.TABLE_FAILURES_O),
                    ("n.log", ready.TABLE_FAILURES_N + (CBS_REGISTERED,)))
# The lines of timpani-n are facts of the hold (blocked_facts), so that the
# keys tell which one is wrong.
HOLD_FAILURES = (("o.log", ready.TABLE_FAILURES_O),)
BINDING_FAILURES = (("n.log", ready.TABLE_FAILURES_N + (LATE_APPLY_ERROR,)),)
TT_HASH_RE = re.compile(
    r"\[main\] Registered task in BPF: tt_task .*hash=(0x[0-9a-f]+)")
PIN_LABEL = "S0"          # the pins of the move are those S0 expects
# cbs_task first: it is then allowed on its CPU as early as possible.
PIN_ORDER = (ROLE_CBS, ROLE_CONSUMER_MAIN, ROLE_CONSUMER_RX)
OWNER = {ROLE_CBS: "consumer", ROLE_TT: "producer"}
Lines = Sequence[Tuple[float, str]]
Pairs = Tuple[Tuple[str, str], ...]


@dataclass(frozen=True)
class Binding:
    """Stamps of the lines of one late binding of cbs_task."""
    found: Optional[float] = None
    registered: Optional[float] = None
    done: Optional[float] = None


def _n_lines(ctx: RunContext) -> Lines:
    return ready.lines_of(ctx.run_file("n.log"))


# -------------------------------------------------------- blocked: lines

def not_bound(n_lines: Lines) -> Tuple[Tuple[str, str, str], ...]:
    """(cpu, allowed, reason) of every "L2 task not bound" line."""
    matches = (NOT_BOUND_RE.search(text) for _, text in n_lines)
    return tuple(match.groups() for match in matches if match)


def all_applied(o_lines: Lines, n_lines: Lines) -> bool:
    """One TableApplied success=1 for each table timpani-n has received.
    Counted, not compared by stamp: the two logs have their own readers.
    Holds while no late binding applies a table again (no answer then)."""
    received = sum(1 for _, text in n_lines if TABLE_TEXT in text)
    applied = sum(1 for _, text in o_lines if ready.APPLIED_RE.search(text))
    return applied >= max(received, 1)


def blocked_missing(o_lines: Lines, n_lines: Lines,
                    cbs_cpu: int) -> Tuple[str, ...]:
    """What the logs do not show yet of a table applied without cbs_task."""
    wanted = (str(cbs_cpu), REASON_NOT_ALLOWED)
    seen = {
        "TableApplied success=1": all_applied(o_lines, n_lines),
        f"unresolved {CBS_TASK}": any(text == UNRESOLVED_CBS
                                      for _, text in n_lines),
        f"not bound cpu={cbs_cpu} reason={REASON_NOT_ALLOWED}":
            any((cpu, reason) == wanted
                for cpu, _, reason in not_bound(n_lines))}
    return tuple(name for name, found in seen.items() if not found)


def wait_blocked(ctx: RunContext) -> Optional[str]:
    """The table is applied and cbs_task is reported as not bound."""
    def missing() -> Tuple[str, ...]:
        return blocked_missing(ready.lines_of(ctx.run_file("o.log")),
                               _n_lines(ctx), ctx.device.cbs_cpu)

    detail = late.wait_watching(ctx, lambda: not missing(),
                                ctx.limits.table_ready_s, BLOCKED_FAILURES)
    if detail is None:
        ctx.note("cpuset_blocked_unix", fmt6(ctx.wall()))
        return None
    return "; ".join((detail,) + tuple(f"no {name}" for name in missing()))


# -------------------------------------------------------- blocked: facts

def _policy(ctx: RunContext, role: str) -> str:
    task = ctx.deps.roots.proc / str(ctx.pids[OWNER[role]]) / "task" / \
        str(ctx.roles[role])
    try:
        stat = read_stat_fields(task)
    except ValueError:
        stat = None
    return NA if stat is None else str(stat.policy)


def _allowed(ctx: RunContext) -> str:
    try:
        return format_cpu_list(ctx.deps.getaffinity(ctx.roles[ROLE_CBS]))
    except OSError:
        return NA


def _allowed_proc(ctx: RunContext) -> str:
    task = ctx.deps.roots.proc / str(ctx.pids[OWNER[ROLE_CBS]]) / "task" / \
        str(ctx.roles[ROLE_CBS])
    try:
        status = read_status_fields(task)
    except ValueError:
        status = None
    return NA if status is None else format_cpu_list(status.allowed)


def line_facts(n_lines: Lines) -> Pairs:
    """The facts of the timpani-n log so far (last "not bound" line)."""
    texts = [text for _, text in n_lines]
    lines = not_bound(n_lines)
    cpu, allowed, reason = lines[-1] if lines else (NA, NA, NA)
    names = [text[len(late.UNRESOLVED):] for text in texts
             if text.startswith(late.UNRESOLVED)]

    def count(test) -> str:
        return str(sum(1 for text in texts if test(text)))

    return (("cpuset_unresolved", names[-1] if names else NA),
            ("cpuset_not_bound_lines", str(len(lines))),
            ("cpuset_not_bound_cpu", cpu),
            ("cpuset_not_bound_allowed", allowed),
            ("cpuset_not_bound_reason", reason),
            ("cpuset_found_lines", count(lambda t: late.FOUND in t)),
            ("cpuset_cbs_registered_lines",
             count(lambda t: CBS_REGISTERED in t)),
            ("cpuset_evt_activated_lines",
             count(lambda t: t == CBS_ACTIVATED)),
            ("cpuset_tt_registered_lines", count(ready.TT_REG_RE.search)))


def blocked_facts(ctx: RunContext) -> Mapping[str, str]:
    return {"cpuset_cbs_cpu": str(ctx.device.cbs_cpu),
            **dict(line_facts(_n_lines(ctx))),
            "cpuset_cbs_policy": _policy(ctx, ROLE_CBS),
            "cpuset_cbs_allowed": _allowed(ctx),
            "cpuset_tt_policy": _policy(ctx, ROLE_TT)}


def hold_blocked(ctx: RunContext) -> Optional[str]:
    """cpuset_hold_s without a change, then the facts; a fact that is not
    the one of a blocked task fails the step (its keys are noted first)."""
    hold_s = ctx.limits.cpuset_hold_s
    target = ctx.deps.clock.mono() + hold_s
    detail = late.wait_watching(
        ctx, lambda: ctx.deps.clock.mono() >= target,
        hold_s + ctx.limits.table_ready_s, HOLD_FAILURES)
    facts = blocked_facts(ctx)
    ctx.note("cpuset_hold_end_unix", fmt6(ctx.wall()))
    for key, value in facts.items():
        ctx.note(key, value)
    ctx.note("cpuset_cbs_allowed_proc", _allowed_proc(ctx))
    if detail is not None:
        return detail
    problems = blocked_problems(facts)
    return "; ".join(f"{key}={facts[key]}" for key in problems) or None


# ----------------------------------------------------------- correction

def _pins(ctx: RunContext) -> Tuple[Tuple[str, FrozenSet[int]], ...]:
    return tuple((role, expected_allowed(ctx.device, ctx.layout,
                                         ctx.case.name, PIN_LABEL, role,
                                         ctx.open2)) for role in PIN_ORDER)


def _pin(ctx: RunContext, role: str,
         cpus: FrozenSet[int]) -> Optional[str]:
    try:
        ctx.deps.setaffinity(ctx.roles[role], cpus)
    except OSError as exc:
        return (f"{role} tid={ctx.roles[role]} "
                f"cpus={format_cpu_list(cpus)}: {exc.strerror or exc}")
    return None


def move_consumer(ctx: RunContext) -> Optional[str]:
    """evttask into the run cgroup, then its threads to their CPUs,
    cbs_task first. Nothing is written between the calls."""
    directory = ctx.deps.roots.cgroup / RT_CGROUP / RUN_CGROUP
    start = ctx.wall()
    try:
        ctx.deps.cgroup.join(directory, ctx.pids["consumer"])
    except OSError as exc:
        return f"cgroup.procs: {exc.strerror or exc}"
    errors = [_pin(ctx, role, cpus) for role, cpus in _pins(ctx)]
    end = ctx.wall()
    ctx.note("cpuset_move_start_unix", fmt6(start))
    ctx.note("cpuset_move_end_unix", fmt6(end))
    return "; ".join(error for error in errors if error is not None) or None


# -------------------------------------------------------------- binding

def _names_cbs(text: str) -> bool:
    """A "Late binding: found" line that names cbs_task."""
    if late.FOUND not in text:
        return False
    names = text.split(late.FOUND, 1)[1].split(";", 1)[0]
    return CBS_TASK in names.split(",")


def binding_after(n_lines: Lines, since: float) -> Binding:
    """The first found line of cbs_task at or after since, then the first
    registration after it, then the first done line with no name left."""
    def first(test, start: Optional[float]) -> Optional[float]:
        if start is None:
            return None
        return next((t for t, text in n_lines if t >= start and test(text)),
                    None)

    found = first(_names_cbs, since)
    registered = first(lambda text: CBS_REGISTERED in text, found)
    return Binding(found, registered,
                   first(lambda text: late.DONE_CLEAR in text, registered))


def binding_keys(n_lines: Lines, start: float, end: float) -> Pairs:
    binding = binding_after(n_lines, start)
    early = sum(1 for t, text in n_lines if t < start and late.FOUND in text)
    after = None if binding.done is None else binding.done - end
    return (("cpuset_found_before_move_lines", str(early)),
            ("cpuset_found_unix", fmt6(binding.found)),
            ("cpuset_registered_unix", fmt6(binding.registered)),
            ("cpuset_done_unix", fmt6(binding.done)),
            (BOUND_AFTER_KEY, fmt3(after)))


def wait_binding(ctx: RunContext) -> Tuple[Optional[str], Optional[float]]:
    """(miss detail or None, T0). The keys are noted in both cases."""
    start = float(ctx.record.get("cpuset_move_start_unix"))
    end = float(ctx.record.get("cpuset_move_end_unix"))
    detail = late.wait_watching(
        ctx, lambda: binding_after(_n_lines(ctx), start).done is not None,
        ctx.limits.late_bind_wait_s, BINDING_FAILURES)
    n_lines = _n_lines(ctx)
    for key, value in binding_keys(n_lines, start, end):
        ctx.note(key, value)
    return detail, binding_after(n_lines, start).done


# ------------------------------------------------- DMISS of the TT task

def tt_dmiss_counts(n_lines: Lines,
                    found: Optional[float]) -> Tuple[str, str]:
    """DMISS lines of tt_task in the DMISS_SPAN_S before the found line
    (the re-apply starts there) and from it on; n/a without the line or
    without the task hash of a registration line."""
    hashes = [m.group(1) for m in (TT_HASH_RE.search(text)
                                   for _, text in n_lines) if m]
    if found is None or not hashes:
        return NA, NA
    field = f"task_hash={hashes[-1]} "
    stamps = [t for t, text in n_lines if field in text
              and any(dmiss in text for dmiss in DMISS_TEXTS)]
    before = sum(1 for t in stamps if found - DMISS_SPAN_S <= t < found)
    after = sum(1 for t in stamps if found <= t <= found + DMISS_SPAN_S)
    return str(before), str(after)


def note_tt_dmiss(ctx: RunContext) -> None:
    """Stop path, with the log complete: the 3 s after the binding are
    not over when the binding step ends."""
    text = ctx.record.get("cpuset_found_unix")
    found = None if text in (None, NA) else float(text)
    counts = tt_dmiss_counts(_n_lines(ctx), found)
    for key, value in zip(DMISS_KEYS, counts):
        ctx.note(key, value)
