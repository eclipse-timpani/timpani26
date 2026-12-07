# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
The first step of the stop path of a series E case (r_case_stop.py): end
evttask before timpani-n, wait until the fault poller of timpani-n has
seen the last counters, then read the slot of cbs_task from
/dev/shm/timpani_evt into evt_slot.txt.

Why this order: timpani-n deactivates every source and removes the
object when it stops (evt_runtime.cpp EvtRuntime::stop), which would
cancel queued Events (evttask then reports pending) and lose the slot
counters. With evttask ended first, its summary line and the slot are
final and the open MIT window is closed by the poller during the wait
(Limits.evt_flush_s; the reason for its value is in r_config.py).

The keys are prefixed evt_app_ so that the consumer_* keys written later
by the normal stop step (which then finds evttask ended) do not hide them.

The window step S2 (r_case_window.at_s2) also reads the slot once while
evttask still posts (evt_slot_mid.txt, keys evt_mid_*): only then do
queued overdue Jobs show the marks of the DeadlineMonitor (the check is
in r_summary_e_faults.py).
"""

from __future__ import annotations

from typing import Sequence

from evt_slot import MID_PREFIX, PREFIX, read_slot_file, slot_lines
from r_case_ctx import RunContext
from r_case_record import NA, fmt3
from r_config import APP_EVT, CBS_TASK, EVT_SHM_FILE
from r_proc import StopStep, stop_child

EVT_SLOT_FILE = "evt_slot.txt"
EVT_SLOT_MID_FILE = "evt_slot_mid.txt"


def is_evt_case(ctx: RunContext) -> bool:
    return ctx.case.app == APP_EVT


def stop_evt_app(ctx: RunContext, ladder: Sequence[StopStep]) -> None:
    """SIGINT evttask (its summary line comes on SIGINT), then the flush
    wait while timpani-n still runs, then the slot."""
    child = ctx.children.get("consumer")
    if child is None:
        ctx.note("evt_app_stop_signal", "not_started")
        return
    ctx.note("evt_app_stop_unix", fmt3(ctx.wall()))
    outcome = stop_child(child, ladder, ctx.deps.clock, ctx.limits.poll_s)
    ctx.note("evt_app_stop_signal", outcome.last_signal)
    ctx.note("evt_app_stop_s", NA if outcome.stop_s is None
             else fmt3(outcome.stop_s))
    ctx.note("evt_app_exit_status", "running" if outcome.exit_status is None
             else outcome.exit_status)
    ctx.events.event("stop", name="evt_app", signal=outcome.last_signal,
                     status=outcome.exit_status)
    if ctx.exited("n") is None and "n" in ctx.children:
        ctx.deps.clock.sleep(ctx.limits.evt_flush_s)
    write_slot(ctx)


def _write_slot_file(ctx: RunContext, name: str, prefix: str,
                     read_key: str) -> None:
    read = read_slot_file(ctx.deps.roots.shm / EVT_SHM_FILE, CBS_TASK)
    ctx.note(read_key, fmt3(ctx.wall()))
    ctx.note(f"{prefix}shm", read.status)
    with open(ctx.run_file(name), "x", encoding="utf-8") as out:
        out.write("".join(line + "\n" for line in slot_lines(read, prefix)))


def write_slot(ctx: RunContext) -> None:
    _write_slot_file(ctx, EVT_SLOT_FILE, PREFIX, "evt_slot_read_unix")


def write_mid_slot(ctx: RunContext) -> None:
    """The slot at S2 of a series E case; nothing for other cases."""
    if is_evt_case(ctx):
        _write_slot_file(ctx, EVT_SLOT_MID_FILE, MID_PREFIX,
                         "evt_slot_mid_read_unix")
