# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Steps of case E-olost: a DMISS report that could not be sent, because
timpani-o was gone, must be reported after timpani-o is back (PR #121,
source 44ef9fe). r_case_steps.olost_setup gives the order of the steps.

The node gives the claim of an unsent DMISS report back (fault_monitor.cpp
give_back_unsent_tt_dmiss, evt_runtime.cpp give_back_dmiss), so the next
miss over the limit reports again. Before PR #121 the claim stayed taken and
no later miss of that workload was reported until a new table.

Why the process of timpani-o ends: a second timpani-o has no schedule, and
its main loop replays only when its schedule map is not empty
(timpani-o/src/main.cpp "replay_pending && !sched_tables.empty()"). So it
sends no table, and nothing but the returned claim can bring the report. A
timpani-o that lived on would send its table again, and a table resets the
miss counts and the claims. SIGKILL, so that the end depends on nothing in
the program (timpani-o installs no signal handler).

The first timpani-o leaves ctx.children once it has ended: its end is part
of the case, so no wait, no window and no stop step may see it as a process
that ended early. If it does not end it stays there for the stop path.

The producer starts on the TT CPU and its main thread and radar_tx move to
the CPU of layout L-T (that of cbs_task) in the placement step. timpani-n
runs and has the table when the applications start, and its 1 s scan can
bind a task before the runner has placed it:
- tt_task on another CPU than its own: timpani-n has no allowed-CPU check
  for a TT task, and enqueue() of timpani.bpf.c sends it to the local queue
  of the CPU of the table; the kernel ends a sched_ext scheduler that
  names a CPU the task may not run on;
- cbs_task already bound and throttled while the producer loads its
  libraries and locks its memory on the same CPU: normal-policy work goes
  before sched_ext, so 8 retries of 1 ms can bring no promotion and
  timpani-n writes the line that check_n_kick_slowed fails on.

olost_reconnect_s, the limit from the ready second timpani-o to "Node
connected". Two back-offs lie in a row, and both started at the kill:
- the gRPC channel of timpani-n pauses 1 s after a refused connection, then
  1.6 times the pause before, +-20 %, 120 s at most (gRPC connection
  back-off, default channel arguments; node_client.cpp sets none). The pause
  that is running at a time L after the kill is at most about
  1.2 x (0.6 x L + 1) s;
- NodeClient (node_client.cpp reconnect_loop) opens a stream at 1, 3, 7,
  15, 31 s and then every 30 s, and a stream fails at once while the channel
  is in its pause. So up to 30 s more.
The second timpani-o is there about 10 s to 20 s after the kill, so "Node
connected" is expected about 15 s, 31 s or 61 s after the kill. If every step
before needs nearly its whole limit it is there about 90 s after the kill;
then the limit must be above 1.2 x 55 + 30 = 96 s. 150 s leaves room.
"""

from __future__ import annotations

import signal
from typing import FrozenSet, Optional, Tuple

import r_case_late as late
import r_case_ready as ready
import r_olost_facts as facts
from r_case_ctx import RunContext
from r_case_cpuset import all_applied
from r_case_record import NA, fmt6
from r_config import CBS_TASK, TT_TASK
from r_place import expected_allowed, format_cpu_list
from r_place_types import ROLE_PRODUCER_MAIN, ROLE_PRODUCER_TX
from r_proc import StopStep, stop_child

FIRST_O = "o"
SECOND_O = "o2"                    # label; its log is o2.log
# mock_pullpiri sends one call per workload, so a table with one workload
# alone can come first; both names here mean that the table is complete.
BOTH_UNRESOLVED = late.UNRESOLVED + f"{CBS_TASK},{TT_TASK}"
TABLE_FAILURES = (("o.log", ready.TABLE_FAILURES_O),
                  ("n.log", late.TABLE_FAILURES_N))


def _n_lines(ctx: RunContext) -> ready.Lines:
    return ready.lines_of(ctx.run_file("n.log"))


def _noted(ctx: RunContext, key: str) -> Optional[float]:
    text = ctx.record.get(key)
    return None if text in (None, NA) else float(text)


# ------------------------------------------------- the first timpani-o

def table_done(o_lines: ready.Lines, n_lines: ready.Lines) -> bool:
    """The table with both tasks is applied, and each table answered."""
    return any(text == BOTH_UNRESOLVED for _, text in n_lines) and \
        all_applied(o_lines, n_lines)


def wait_table(ctx: RunContext) -> Optional[str]:
    return late.wait_watching(
        ctx, lambda: table_done(ready.lines_of(ctx.run_file("o.log")),
                                _n_lines(ctx)),
        ctx.limits.table_ready_s, TABLE_FAILURES)


def _end_first_o(ctx: RunContext) -> Optional[str]:
    child = ctx.children[FIRST_O]
    if child.popen.poll() is not None:
        return ready.exit_reason(FIRST_O, child.popen.returncode)
    ctx.note("olost_kill_unix", fmt6(ctx.wall()))
    ladder = (StopStep(signal.SIGKILL, ctx.limits.kill_wait_s),)
    outcome = stop_child(child, ladder, ctx.deps.clock, ctx.limits.poll_s)
    ctx.note("olost_kill_signal", outcome.last_signal)
    ctx.note("olost_kill_exit_status", "running"
             if outcome.exit_status is None else outcome.exit_status)
    ctx.events.event("olost_kill", signal=outcome.last_signal,
                     status=outcome.exit_status)
    if outcome.exit_status is None:
        return f"{FIRST_O} did not end after SIGKILL"
    del ctx.children[FIRST_O]
    return None


def kill_o(ctx: RunContext) -> Optional[str]:
    """SIGKILL to the first timpani-o, then timpani-n sees it."""
    detail = _end_first_o(ctx)
    if detail is not None:
        return detail
    kill = _noted(ctx, "olost_kill_unix")
    detail = late.wait_watching(
        ctx, lambda: facts.first_lost(_n_lines(ctx), kill) is not None,
        ctx.limits.olost_lost_wait_s)
    return None if detail is None else f"{detail}; no line: {facts.LOST}"


# ---------------------------------------------------- the applications

def producer_start_cpus(ctx: RunContext) -> FrozenSet[int]:
    """tt_task may run on its CPU from its first moment on."""
    return frozenset({ctx.device.tt_cpu})


def move_producer_rest(ctx: RunContext) -> Optional[str]:
    """The producer threads other than tt_task to their CPU of S0."""
    errors = []
    for role in (ROLE_PRODUCER_MAIN, ROLE_PRODUCER_TX):
        if role not in ctx.roles:
            continue
        cpus = expected_allowed(ctx.device, ctx.layout, ctx.case.name, "S0",
                                role, ctx.open2)
        try:
            ctx.deps.setaffinity(ctx.roles[role], cpus)
        except OSError as exc:
            errors.append(f"{role} tid={ctx.roles[role]} "
                          f"cpus={format_cpu_list(cpus)}: "
                          f"{exc.strerror or exc}")
    return "; ".join(errors) or None


# ----------------------------------------------------------- the outage

def _first_unsent(ctx: RunContext) -> Tuple[Optional[float], ...]:
    lines = _n_lines(ctx)
    return tuple(facts.first_unsent(lines, task)
                 for _, task, _ in facts.TASKS)


def wait_unsent(ctx: RunContext) -> Optional[str]:
    """One unsent DMISS report of each task."""
    detail = late.wait_watching(
        ctx, lambda: None not in _first_unsent(ctx),
        ctx.limits.olost_unsent_wait_s)
    if detail is None:
        return None
    missing = [f"no unsent DMISS report of {task}" for (_, task, _), stamp
               in zip(facts.TASKS, _first_unsent(ctx)) if stamp is None]
    return "; ".join([detail] + missing)


def hold(ctx: RunContext) -> Optional[str]:
    """Until olost_hold_s after the later first unsent report, so that more
    misses meet the outage than the first one."""
    hold_s = ctx.limits.olost_hold_s
    target = max(stamp for stamp in _first_unsent(ctx)
                 if stamp is not None) + hold_s
    return late.wait_watching(ctx, lambda: ctx.wall() >= target,
                              hold_s + ctx.limits.table_ready_s)


# ------------------------------------------------ the second timpani-o

def connected_stamp(ctx: RunContext) -> Optional[float]:
    lines = ready.lines_of(ctx.run_file(f"{SECOND_O}.log"))
    return next((t for t, text in lines if text == ready.NODE_CONNECTED),
                None)


def wait_reconnect(ctx: RunContext) -> Tuple[Optional[str],
                                             Optional[float]]:
    """(miss detail or None, stamp of "Node connected")."""
    detail = late.wait_watching(
        ctx, lambda: connected_stamp(ctx) is not None,
        ctx.limits.olost_reconnect_s)
    if detail is not None:
        detail = f"{detail}; no line in {SECOND_O}.log: " \
                 f"{ready.NODE_CONNECTED}"
    return detail, connected_stamp(ctx)


# ------------------------------------------------------------ stop path

def note_facts(ctx: RunContext) -> None:
    """The keys of r_olost_facts.py, with every log complete. After a step
    that failed the values that never came are n/a or 0."""
    try:
        sink = ctx.run_file("sink.txt").read_text(errors="replace")
    except OSError:
        sink = ""
    times = facts.Times(_noted(ctx, "olost_kill_unix"),
                        _noted(ctx, "olost_restart_unix"),
                        connected_stamp(ctx))
    o2_lines = ready.lines_of(ctx.run_file(f"{SECOND_O}.log"))
    for key, value in facts.facts(_n_lines(ctx), o2_lines, sink,
                                  times).items():
        ctx.note(key, value)
