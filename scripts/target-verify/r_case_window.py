# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
The run loop of the bundle R case runner (runner.md 6.5.1): from T0 to the
end of the window, on the monotonic clock, with three events in time order:

- window start: irq_start.txt, n_threads_start.txt (r_case_threads.py);
- S2: series E reads the Event slot (evt_slot_mid.txt), snapshot,
  env_running, ss_running.txt; R5 and E-stop also send the recovery
  STOP for verify_wl_cbs and record stop_sent_unix; D-hang sends
  SIGSTOP to the producer, freeze_sent_unix (r_case_freeze.py);
- window end: snapshot S3, the end of a series S trace, irq_end.txt,
  n_threads_end.txt, env_end; result "completed".

Between events, and once more after the window-end work, the loop checks
the started processes: one of EARLY_WATCH that ends gives "exited_early"
(except timpani-n after the R5 STOP, which is recorded only); an ending
clock sampler (if the case starts one) or scx_watch is a tool error.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, List, Tuple

import r_case_trace
from r_case_ctx import RunContext
from r_case_evt import write_mid_slot
from r_case_freeze import freeze_producer
from r_case_ready import EARLY_WATCH
from r_case_record import fmt3
from r_case_steps import (Timeline, UNBUFFERED, recovery_lines, run_env,
                          sent_unix, snapshot, tool, write_irq_file)
from r_case_threads import THREADS_END, THREADS_START, write_threads
from r_config import CBS_WORKLOAD_ID, LOCAL_HOST, PORT_SCHEDINFO, Case
from r_proc import wait_until

RESULT_COMPLETED = "completed"
RESULT_EXITED_EARLY = "exited_early"
CLOCK_LABEL = "clock"
WATCHED_TOOLS = (CLOCK_LABEL, "scx")
RECOVERY_TIMEOUT_S = "5"


@dataclass(frozen=True)
class WindowEvent:
    at_wall: float
    name: str
    action: Callable[[RunContext], None]


def at_window_start(ctx: RunContext) -> None:
    write_irq_file(ctx, "irq_start.txt")
    write_threads(ctx, THREADS_START)
    ctx.events.event("window_start")


def send_recovery(ctx: RunContext) -> None:
    argv = (str(ctx.paths.venv_py), "-u",
            str(ctx.paths.tools_dir / "recovery_stop.py"), "--workload-id",
            CBS_WORKLOAD_ID, "--host", LOCAL_HOST, "--port",
            str(PORT_SCHEDINFO), "--timeout-s", RECOVERY_TIMEOUT_S)
    started = ctx.wall()
    child = ctx.start("recovery", argv, ctx.run_dir, UNBUFFERED,
                      "recovery.txt")
    wait_until(lambda: child.popen.poll() is not None, lambda: None,
               ctx.limits.recovery_s, ctx.deps.clock, ctx.limits.poll_s)
    status = child.popen.poll()
    ctx.note("recovery_exit_status", "running" if status is None else status)
    if status is not None:          # give the reader time for the lines
        wait_until(lambda: sent_unix(recovery_lines(ctx)) is not None,
                   lambda: None, ctx.limits.reader_join_s, ctx.deps.clock,
                   ctx.limits.poll_s)
    found = sent_unix(recovery_lines(ctx))
    ctx.stop_sent_unix = started if found is None else found
    ctx.note("stop_sent_unix", fmt3(ctx.stop_sent_unix))
    ctx.events.event("stop_sent", stop_sent_unix=fmt3(ctx.stop_sent_unix))


def at_s2(ctx: RunContext) -> None:
    write_mid_slot(ctx)
    snapshot(ctx, "S2")
    ctx.events.event("s2")
    run_env(ctx, "running")
    ss = ctx.deps.which("ss") or "ss"
    tool(ctx, "ss", (ss, "-tnp"), "ss_running.txt")
    if ctx.case.stop_offset_s is not None:
        send_recovery(ctx)
    freeze_producer(ctx)


def at_window_end(ctx: RunContext) -> None:
    snapshot(ctx, "S3")
    r_case_trace.end(ctx)
    write_irq_file(ctx, "irq_end.txt")
    write_threads(ctx, THREADS_END)
    run_env(ctx, "end")
    ctx.events.event("window_end")
    ctx.result = RESULT_COMPLETED
    ctx.reason = "none"


def watched_tools(case: Case) -> Tuple[str, ...]:
    """The tools whose exit is a tool error; no clock sampler if the case
    starts none (bundle B)."""
    return tuple(label for label in WATCHED_TOOLS
                 if case.sampler or label != CLOCK_LABEL)


def _note_tool_exits(ctx: RunContext) -> None:
    for label in watched_tools(ctx.case):
        if label in ctx.noted_exits or ctx.exited(label) is None:
            continue
        ctx.noted_exits.add(label)
        ctx.tool_errors += 1
        ctx.note(f"{label}_exited_unix", fmt3(ctx.wall()))


def early_exit(ctx: RunContext) -> bool:
    """True if a watched process ended; records it (runner.md 6.5.1)."""
    _note_tool_exits(ctx)
    for label in EARLY_WATCH:
        status = ctx.exited(label)
        if status is None or label in ctx.noted_exits:
            continue
        ctx.noted_exits.add(label)
        if label == "n" and ctx.stop_sent_unix is not None:
            ctx.note("timpani_n_exited_after_stop", 1)
            ctx.note("timpani_n_exit_unix", fmt3(ctx.wall()))
            continue
        ctx.events.event("exited_early", proc=label, status=status)
        ctx.note("exited_early_proc", label)
        ctx.result = RESULT_EXITED_EARLY
        ctx.reason = label
        return True
    return False


def _check_reader(ctx: RunContext) -> None:
    if ctx.reader.error is not None:
        raise RuntimeError(f"log reader: {ctx.reader.error}")


def run_window(ctx: RunContext, plan: Timeline) -> None:
    """Run the three events in time order, watching the processes."""
    clock = ctx.deps.clock
    offset = clock.mono() - clock.wall()
    pending: List[WindowEvent] = sorted(
        (WindowEvent(plan.window_start, "window_start", at_window_start),
         WindowEvent(plan.s2, "s2", at_s2),
         WindowEvent(plan.window_end, "window_end", at_window_end)),
        key=lambda event: event.at_wall)
    while pending:
        _check_reader(ctx)
        if early_exit(ctx):
            return
        due = pending[0].at_wall + offset
        now = clock.mono()
        if now >= due:
            pending.pop(0).action(ctx)
            continue
        clock.sleep(min(ctx.limits.poll_s, due - now))
    early_exit(ctx)     # an exit during the window-end work counts too
