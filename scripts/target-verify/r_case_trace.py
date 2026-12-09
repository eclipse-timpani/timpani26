# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Series S parts of a run (r_case.py with --series S): the series keys, the
scheduler trace of an even rep (r_trace.py) from snapshot S1 to the end of
the window, the stall keys and the trace excerpt (r_trace_cut.py). A run
of series B or E calls nothing here that writes a key.

The trace instances are made and set up right after the settings, before
any task of the run starts (prepare); at S1 only recording is turned on
(begin), so the set-up work on every CPU never meets the tasks.

Rule: a trace problem never changes the result or the exit status of the
run. Every trace error is recorded (trace=failed, trace_reason=<word>) and
the run goes on; the instances are removed in the stop path, also after an
error or an interrupt. Keys:

    series, tree, tree_commit, trace_planned (at the start)
    trace_root, trace_cpu, trace_cpu_buffer_kb, trace_events_missing
    (set-up), trace_start_unix (S1), trace_stop_unix (S3 or stop path)
    trace=on|off|unavailable|failed, trace_reason, trace_<instance>_entries,
    trace_<instance>_overrun, trace_<instance>_dropped, trace_dir,
    trace_instances_left (stop path)
    tt_wait_ms_s1_s3, tt_run_ms_s1_s3, cbs_run_ms_s1_s3,
    be_gap_ms_max_in_window (copied from n_stats.txt),
    trace_cut=gap|ref|none|failed, trace_cut_reason, trace_cut_lines,
    trace_cut_capped (after the statistics)
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Callable, Dict, Optional, Sequence, Tuple

import r_trace
import r_trace_cut
from r_case_ctx import RunContext
from r_case_record import NA, fmt3
from r_config import (CBS_TASK, S_CASE, SERIES_S, SOURCE_TREES, TT_TASK,
                      Paths, is_traced, run_name, show_path)
from r_place import deltas
from r_place_types import Snapshot
from r_summary_core import read_keys
from r_summary_s import no_stall_verdict

STATUS_OFF = "off"
STATUS_UNAVAILABLE = "unavailable"
STATUS_ON = "on"
STATUS_FAILED = "failed"
CUT_NONE = "none"
CUT_FAILED = "failed"
REF_MARK_FILE = r_trace_cut.EXCERPT_NAME.format(
    kind=r_trace_cut.KIND_REF, instance=r_trace.INSTANCE_CPU)
TRACE_DIR_MODE = 0o755


@dataclass(frozen=True)
class TraceState:
    status: str                 # off, unavailable, on, failed
    reason: str = ""
    made: Tuple[str, ...] = ()  # instances this run made: remove them
    prepared: bool = False      # set up, recording off
    started: bool = False       # recording was turned on: save the buffers
    recording: bool = False
    saved: bool = False


def is_series_s(ctx: RunContext) -> bool:
    return ctx.options.series == SERIES_S


def _state(ctx: RunContext) -> TraceState:
    found = ctx.trace
    return found if isinstance(found, TraceState) else TraceState(STATUS_OFF)


def _fail(ctx: RunContext, reason: str, **changes: object) -> None:
    """Record the first trace failure; later ones only in runner.log."""
    state = _state(ctx)
    ctx.events.event("trace_error", reason=reason)
    if state.status != STATUS_FAILED:
        ctx.note("trace_reason", reason)
        state = dataclasses.replace(state, status=STATUS_FAILED,
                                    reason=reason)
    ctx.trace = dataclasses.replace(state, **changes)


def _root(ctx: RunContext):
    return r_trace.tracefs_root(ctx.deps.roots)


# -------------------------------------------------------- start and window

def note_settings(ctx: RunContext) -> None:
    """Series keys right after the settings of the run."""
    if not is_series_s(ctx):
        return
    tree = SOURCE_TREES[ctx.options.tree]
    ctx.note("series", SERIES_S)
    ctx.note("tree", tree.name)
    ctx.note("tree_commit", tree.commit)
    ctx.note("trace_planned", int(is_traced(ctx.options.series, ctx.rep)))


def _unexpected(ctx: RunContext, step: str, exc: Exception) -> None:
    """An error r_trace does not raise as TraceError (a bug, an odd
    OSError): recorded like a trace failure, never raised (rule (a))."""
    ctx.note(f"{step}_error", f"{type(exc).__name__}: {exc}")
    _fail(ctx, f"{step}_{type(exc).__name__}")


def _attempt(ctx: RunContext, step: str, action: Callable[[], None]
             ) -> bool:
    """Run one trace action; False after a recorded failure."""
    try:
        action()
    except r_trace.TraceError as failed:
        _fail(ctx, failed.reason)
        return False
    except Exception as exc:  # rule (a): the trace never fails the run
        _unexpected(ctx, step, exc)
        return False
    return True


def prepare(ctx: RunContext) -> None:
    """Right after the settings, before any task starts: make and set up
    the instances of an even rep of series S, recording off."""
    if not is_series_s(ctx):
        return
    if not is_traced(ctx.options.series, ctx.rep):
        ctx.trace = TraceState(STATUS_OFF)
        return
    root = _root(ctx)
    if not r_trace.is_available(root):
        ctx.trace = TraceState(STATUS_UNAVAILABLE)
        return
    ctx.note("trace_root", root)
    # Both names are in ctx.trace before the first mkdir (the pre-check
    # proved that neither exists), and a signal is held back, so that the
    # stop path removes every instance this run made, also after an error
    # that is not a TraceError. A TraceError names exactly what was made.
    ctx.trace = TraceState(STATUS_ON, made=r_trace.INSTANCES)
    with ctx.gate.critical():
        try:
            started = r_trace.prepare(root, ctx.device.tt_cpu,
                                      ctx.deps.trace_ops)
        except r_trace.TraceError as failed:
            _fail(ctx, failed.reason, made=failed.made)
            return
        except Exception as exc:  # rule (a): the trace never fails the run
            _unexpected(ctx, "trace_prepare", exc)
            return
        ctx.trace = dataclasses.replace(_state(ctx), prepared=True)
    ctx.note("trace_cpu", started.cpu)
    ctx.note("trace_cpu_buffer_kb", started.cpu_kb)
    ctx.note("trace_events_missing", ",".join(started.missing) or "none")
    ctx.events.event("trace_prepare", cpu=started.cpu)


def begin(ctx: RunContext) -> None:
    """At S1: turn recording on and write the start marker. After a
    failure the stop path still turns it off and saves what is there."""
    state = _state(ctx)
    if not state.prepared or state.status != STATUS_ON:
        return
    with ctx.gate.critical():
        ctx.trace = dataclasses.replace(state, started=True, recording=True)
        armed = _attempt(ctx, "trace_start", lambda: r_trace.arm(
            _root(ctx), ctx.deps.trace_ops))
    if not armed:
        return
    ctx.note("trace_start_unix", fmt3(ctx.wall()))
    ctx.events.event("trace_start")


def end(ctx: RunContext) -> None:
    """At the end of the window (S3), or first in the stop path: end
    marker, recording off."""
    if not _state(ctx).recording:
        return
    with ctx.gate.critical():          # no signal between marker and off
        stopped = _attempt(ctx, "trace_stop", lambda: r_trace.stop(
            _root(ctx), ctx.deps.trace_ops))
        ctx.trace = dataclasses.replace(_state(ctx), recording=False)
    if not stopped:
        return
    ctx.note("trace_stop_unix", fmt3(ctx.wall()))
    ctx.events.event("trace_stop")


# ------------------------------------------------------------- stop path

def _chown(ctx: RunContext, path) -> None:
    ids = ctx.deps.sudo_ids
    if ids is not None and ctx.deps.euid == 0:
        ctx.deps.chown(path, ids[0], ids[1])


def _save(ctx: RunContext) -> None:
    out = ctx.paths.trace
    out.mkdir(mode=TRACE_DIR_MODE, parents=True, exist_ok=True)
    _chown(ctx, out)
    saved = r_trace.save(_root(ctx), out, ctx.run_dir.name)
    for path in saved.files:
        _chown(ctx, path)
    for name, (entries, overrun, dropped) in saved.stats.items():
        ctx.note(f"trace_{name}_entries", entries)
        ctx.note(f"trace_{name}_overrun", overrun)
        ctx.note(f"trace_{name}_dropped", dropped)
    ctx.note("trace_dir", show_path(out, ctx.paths.home))
    ctx.trace = dataclasses.replace(_state(ctx), saved=True)


def save_and_remove(ctx: RunContext) -> None:
    """Save the buffers of a trace that started (also after a trace
    failure: a failed end marker must not lose the trace), then remove
    the instances whatever happened before; the final trace= key. Set up
    but never started (the run failed before S1): trace=off."""
    state = _state(ctx)
    if state.made:
        if state.started:
            try:
                _save(ctx)
            except (r_trace.TraceError, OSError) as failed:
                _fail(ctx, getattr(failed, "reason", type(failed).__name__))
        elif state.status == STATUS_ON:
            ctx.trace = dataclasses.replace(state, status=STATUS_OFF)
        errors = r_trace.remove(_root(ctx), ctx.deps.trace_ops, state.made)
        left = r_trace.leftover_instances(_root(ctx))
        ctx.note("trace_instances_left", ",".join(left) or "none")
        if errors:
            _fail(ctx, errors[0])
    ctx.note("trace", _state(ctx).status)


def delta_keys(snapshots: Sequence[Snapshot]) -> Dict[str, str]:
    """tt_wait_ms_s1_s3, tt_run_ms_s1_s3, cbs_run_ms_s1_s3 from the S1-S3
    placement deltas (the values of placement.txt)."""
    by_label = {snap.label: snap for snap in snapshots}
    found: Dict[str, str] = {"tt_wait_ms_s1_s3": NA, "tt_run_ms_s1_s3": NA,
                             "cbs_run_ms_s1_s3": NA}
    if "S1" not in by_label or "S3" not in by_label:
        return found
    for delta in deltas(by_label["S1"], by_label["S3"]):
        if delta.role == TT_TASK:
            found["tt_wait_ms_s1_s3"] = fmt3(delta.wait_ms)
            found["tt_run_ms_s1_s3"] = fmt3(delta.run_ms)
        elif delta.role == CBS_TASK:
            found["cbs_run_ms_s1_s3"] = fmt3(delta.run_ms)
    return found


def cut_kind(saved: bool, passes: bool, earlier: bool) -> str:
    """gap for a saved trace of a run that fails the stall rule, ref for
    the first saved trace of the series that passes, none otherwise."""
    if not saved:
        return CUT_NONE
    if not passes:
        return r_trace_cut.KIND_GAP
    return CUT_NONE if earlier else r_trace_cut.KIND_REF


def earlier_ref(paths: Paths, device: str, tree: str, rep: int) -> bool:
    """A lower rep of this series and tree already has the reference."""
    return any((paths.runs / run_name(device, S_CASE, k, tree) /
                REF_MARK_FILE).exists() for k in range(1, rep))


def _s2(ctx: RunContext) -> Optional[float]:
    text = ctx.record.get("s2_unix")
    try:
        return None if text is None else float(text)
    except ValueError:
        return None


def _cut(ctx: RunContext, kind: str) -> None:
    inputs = r_trace_cut.CutInputs(
        trace_dir=ctx.paths.trace, run=ctx.run_dir.name, run_dir=ctx.run_dir,
        window=ctx.window, s2=_s2(ctx))
    try:
        result = r_trace_cut.cut_run(inputs, kind)
    except r_trace_cut.CutError as failed:
        ctx.note("trace_cut", CUT_FAILED)
        ctx.note("trace_cut_reason", failed.reason)
        return
    ctx.note("trace_cut", kind)
    ctx.note("trace_cut_lines", result.lines)
    ctx.note("trace_cut_capped", int(result.capped))


def stall_and_cut(ctx: RunContext) -> None:
    """After the statistics: the stall keys, then the trace excerpt."""
    for key, value in delta_keys(ctx.snapshots).items():
        ctx.note(key, value)
    n_keys = read_keys(ctx.run_file("n_stats.txt"))
    ctx.note("be_gap_ms_max_in_window",
             n_keys.get("be_gap_ms_max_in_window", NA))
    values = {**read_keys(ctx.run_file("app_stats.txt")), **n_keys,
              "tt_wait_ms_s1_s3": ctx.record.get("tt_wait_ms_s1_s3")}
    kind = cut_kind(_state(ctx).saved, no_stall_verdict(values),
                    earlier_ref(ctx.paths, ctx.device.device_id,
                                ctx.options.tree, ctx.rep))
    if kind == CUT_NONE:
        ctx.note("trace_cut", CUT_NONE)
        return
    _cut(ctx, kind)


def _guarded(ctx: RunContext, name: str,
             action: Callable[[RunContext], None],
             trace_step: bool = True) -> Callable[[], None]:
    """A stop-path step that never fails the run: an unexpected error is
    recorded (<name>_error, and for a trace step as a trace failure). The
    signal gate is disarmed in the stop path, so no Interrupted is caught
    here."""
    def step() -> None:
        try:
            action(ctx)
        except Exception as exc:  # rule: the trace never changes the run
            ctx.note(f"{name}_error", f"{type(exc).__name__}: {exc}")
            if trace_step:
                _fail(ctx, f"{name}_{type(exc).__name__}")
    return step


def stop_steps(ctx: RunContext) -> Tuple[Tuple[str, Callable[[], None]],
                                         Tuple[str, Callable[[], None]],
                                         Tuple[str, Callable[[], None]]]:
    """(first, after final_state, after statistics) steps of the stop
    path for a series S run; r_case_stop leaves them out otherwise."""
    return (("trace_off", _guarded(ctx, "trace_off", end)),
            ("trace_save", _guarded(ctx, "trace_save", save_and_remove)),
            ("stall", _guarded(ctx, "stall", stall_and_cut, False)))
