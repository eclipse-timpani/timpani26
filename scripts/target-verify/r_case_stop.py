# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Stop path of the bundle R case runner (design E, runner.md 6.6). It always
runs, stops only what was started, in a fixed order:

 1 timpani-n: SIGINT, SIGTERM, then SIGKILL (OPEN-3) -> timpani_n_sigkill
 2 wait for sched_ext "disabled"
 3 producer, then consumer: SIGINT, SIGTERM, SIGKILL (C-1: same limits)
 4 mock, recovery, timpani-o (o2: the second one of E-olost), sink,
   scx_watch, clock sampler (each only if started; no bundle B case starts
   recovery or the clock sampler): SIGTERM, SIGKILL
 5 the log reader, then tree_kind and the memory lock lines   6 env_after   7 rmdir of the run cgroup
 8 final scan of our processes -> left_running
 9 /dev/shm timpani files: recorded, then removed (only if no example
   process is left)   9b final state
10 placement keys and placement.txt, statistics, scheduler keys,
   keys of the timpani-n threads (r_case_threads.py), chown

D-hang has one more step after step 2: resume, SIGCONT to the producer
that S2 stopped (r_case_freeze.py), so that it can end on SIGINT in step 3.

A series S run has three more steps (r_case_trace.py): trace_off first,
trace_save (save the trace, remove the instances) after the final state
and stall (stall keys, trace excerpt) after the statistics.

E-cpuset (consumer_outside) has the step cpuset before the placement: the
DMISS lines of tt_task around the binding, from the complete n.log.
E-olost (o_restart) has the step olost there: its facts from the complete
logs (r_olost_facts.py).

Each step runs on its own; a failing step is recorded and the next runs.
"""

from __future__ import annotations

import os
import signal
import struct
from pathlib import Path
from typing import (Callable, FrozenSet, List, Mapping, Optional, Sequence,
                    Tuple)

import r_case_cpuset
import r_case_olost
import r_case_trace
from r_case_ctx import RunContext
from r_case_evt import is_evt_case, stop_evt_app
from r_case_freeze import resume_producer
from r_case_ready import sched_ext_state, texts_of
from r_case_record import (NA, StatInputs, fmt3, parse_scx,
                           scx_changes_before_stop,
                           scx_disabled_after_stop_s, scx_enabled_until_stop,
                           stat_calls)
from r_case_steps import note_memory_lock, note_tree_kind, run_env
from r_case_threads import note_thread_keys
from r_config import (APP_FCW, RT_CGROUP, RUN_CGROUP, SHM_FILES,
                      SHM_MAGIC_BYTES, STATE_DISABLED, Limits,
                      ordered_task_cpus)
from r_place import (LABELS, ROLES, deltas, expected_allowed,
                     format_cpu_list, placement_keys)
from r_place_types import ROLE_CBS
from r_place_report import (Registrations, format_placement,
                            parse_registrations, registered_tids_ok)
from r_proc import StopStep, run_tool, stop_child, wait_until

APP_LABELS = ("producer", "consumer")
TOOL_LABELS = ("mock", "recovery", "o", "o2", "sink", "scx", "clock")
EXAMPLE_NAMES = ("fcw_consumer", "mock_radar_producer", "evttask")
GPDATA_FILE = "t26s2.gpdata"
UNREADABLE = "unreadable"
ROOT_UID = 0
MODE_BITS = 0o7777


def app_ladder(limits: Limits) -> Tuple[StopStep, ...]:
    return (StopStep(signal.SIGINT, limits.app_sigint_s),
            StopStep(signal.SIGTERM, limits.app_sigterm_s),
            StopStep(signal.SIGKILL, limits.kill_wait_s))


def ladder_for(label: str, limits: Limits,
               allow_sigkill_n: bool) -> Tuple[StopStep, ...]:
    if label == "n":
        steps = (StopStep(signal.SIGINT, limits.n_sigint_s),
                 StopStep(signal.SIGTERM, limits.n_sigterm_s))
        if allow_sigkill_n:
            steps += (StopStep(signal.SIGKILL, limits.kill_wait_s),)
        return steps
    if label in APP_LABELS:
        return app_ladder(limits)
    return (StopStep(signal.SIGTERM, limits.sigterm_s),
            StopStep(signal.SIGKILL, limits.kill_wait_s))


def stop_one(ctx: RunContext, label: str) -> None:
    child = ctx.children.get(label)
    if child is None:
        return
    ladder = ladder_for(label, ctx.limits, ctx.deps.allow_sigkill_n)
    outcome = stop_child(child, ladder, ctx.deps.clock, ctx.limits.poll_s)
    status = "running" if outcome.exit_status is None \
        else outcome.exit_status
    stop_s = NA if outcome.stop_s is None else fmt3(outcome.stop_s)
    ctx.note(f"{label}_stop_signal", outcome.last_signal)
    ctx.note(f"{label}_stop_s", stop_s)
    ctx.note(f"{label}_exit_status", status)
    ctx.events.event("stop", name=label, signal=outcome.last_signal,
                     s=stop_s, status=status)
    if label == "n":
        sigkill = int("SIGKILL" in outcome.signals_sent)
        ctx.note("timpani_n_sigkill", sigkill)


def stop_n(ctx: RunContext) -> None:
    ctx.note("timpani_n_sigkill", 0)
    stop_one(ctx, "n")


def wait_detach(ctx: RunContext) -> None:
    """Wait for the detach if timpani-n was started at all (it is in
    ctx.children from the moment its process exists)."""
    waited = "n" in ctx.children
    if waited:
        wait_until(lambda: sched_ext_state(ctx) == STATE_DISABLED,
                   lambda: None, ctx.limits.detach_wait_s, ctx.deps.clock,
                   ctx.limits.poll_s)
    ctx.events.event("detach", waited=int(waited))
    ctx.note("sched_ext_state_after", sched_ext_state(ctx) or UNREADABLE)


def stop_apps(ctx: RunContext) -> None:
    for label in APP_LABELS:
        stop_one(ctx, label)


def stop_tools(ctx: RunContext) -> None:
    for label in TOOL_LABELS:
        stop_one(ctx, label)


def stop_reader(ctx: RunContext) -> None:
    stopped = ctx.reader.stop(ctx.limits.reader_join_s)
    ctx.note("reader_stopped", int(stopped))
    for key, value in ctx.reader.report():
        ctx.note(key, value)
    note_tree_kind(ctx)
    note_memory_lock(ctx)
    if ctx.reader.error is not None and \
            ctx.result in ("completed", "exited_early"):
        ctx.note("error", f"log reader: {ctx.reader.error}")
        ctx.result, ctx.reason = "error", "reader"


def env_after(ctx: RunContext) -> None:
    run_env(ctx, "after")


def remove_cgroup(ctx: RunContext) -> None:
    if not ctx.cgroup_created:
        ctx.note("cgroup_removed", NA)
        return
    try:
        ctx.deps.cgroup.rmdir(ctx.deps.roots.cgroup / RT_CGROUP / RUN_CGROUP)
    except OSError as exc:
        ctx.note("cgroup_removed", 0)
        ctx.note("cgroup_error", exc.strerror or str(exc))
        return
    ctx.note("cgroup_removed", 1)


def left_running(matches: Sequence[Tuple[str, int]],
                 children: Mapping[str, int],
                 alive: Mapping[str, bool]) -> Tuple[str, ...]:
    """Labels of our live children, then other:<name>:<pid> for every
    match of the final scan that is not a live child of ours."""
    labels = [label for label in children if alive.get(label)]
    live_pids = {children[label] for label in labels}
    others = [f"other:{name}:{pid}" for name, pid in matches
              if pid not in live_pids]
    return tuple(labels + others)


def final_scan(ctx: RunContext) -> None:
    pids = {label: child.popen.pid for label, child in ctx.children.items()}
    alive = {label: child.popen.poll() is None
             for label, child in ctx.children.items()}
    ctx.left = left_running(ctx.deps.scan_ours(ctx.deps.roots.proc), pids,
                            alive)
    ctx.note("left_running", ",".join(ctx.left) or "none")


def shm_file_keys(path: Path, name: str) -> Tuple[Tuple[str, str], ...]:
    """size, mtime, uid, mode and magic of one /dev/shm file."""
    info = path.stat()
    with open(path, "rb") as source:
        head = source.read(SHM_MAGIC_BYTES)
    magic = NA if len(head) < SHM_MAGIC_BYTES \
        else f"0x{struct.unpack('<I', head)[0]:08x}"
    prefix = f"shm_{name}_"
    return ((prefix + "size", str(info.st_size)),
            (prefix + "mtime", fmt3(info.st_mtime)),
            (prefix + "uid", str(info.st_uid)),
            (prefix + "mode", f"{info.st_mode & MODE_BITS:#o}"),
            (prefix + "magic", magic))


def _example_left(left: Sequence[str]) -> bool:
    return any(item in APP_LABELS or any(
        item.startswith(f"other:{name}:") for name in EXAMPLE_NAMES)
        for item in left)


def clean_shm(ctx: RunContext) -> None:
    found = [name for name in SHM_FILES if (ctx.deps.roots.shm /
                                            name).exists()]
    keep = _example_left(ctx.left)
    removed = 0
    for name in found:
        path = ctx.deps.roots.shm / name
        for key, value in shm_file_keys(path, name):
            ctx.note(key, value)
        if keep:
            continue
        try:
            os.unlink(path)
            removed += 1
        except OSError as exc:
            ctx.note(f"shm_{name}_error", exc.strerror or str(exc))
    ctx.note("shm_found", len(found))
    ctx.note("shm_removed", removed)
    ctx.note("shm_left", len(found) - removed)


def final_state(ctx: RunContext) -> None:
    ctx.note("sched_ext_state_final", sched_ext_state(ctx) or UNREADABLE)
    present = (ctx.deps.roots.cgroup / RT_CGROUP / RUN_CGROUP).exists()
    ctx.note("run_cgroup_final", "present" if present else "absent")


# ------------------------------------------------------- records at the end

def registrations(ctx: RunContext) -> Registrations:
    if ctx.registrations is None:
        ctx.registrations = parse_registrations(
            texts_of(ctx.run_file("n.log")), texts_of(ctx.run_file("o.log")))
    return ctx.registrations


def _expected(ctx: RunContext
              ) -> Callable[[str, str], Optional[FrozenSet[int]]]:
    def expected(label: str, role: str) -> Optional[FrozenSet[int]]:
        if role == "timpani_n":
            return ctx.device.isolated_cpus
        if role not in ROLES:
            return None
        return expected_allowed(ctx.device, ctx.layout, ctx.case.name,
                                label, role, ctx.open2)
    return expected


def expected_cbs_keys(ctx: RunContext) -> Tuple[Tuple[str, str], ...]:
    """cbs_task_expected_cpus_<label>: the CPUs the runner expects for
    cbs_task in each snapshot taken (n/a for one not taken); none for a
    case without cbs_task. The summary compares them with the CPU of the
    CBS registration of timpani-n (check_cbs_cpu_is_table_cpu)."""
    if not ctx.case.consumer:
        return ()
    taken = {snap.label for snap in ctx.snapshots}
    expected = _expected(ctx)
    return tuple(
        (f"cbs_task_expected_cpus_{label}",
         format_cpu_list(expected(label, ROLE_CBS) or ())
         if label in taken else NA) for label in LABELS)


def write_placement(ctx: RunContext) -> None:
    reg = registrations(ctx)
    reg_ok = bool(ctx.roles) and registered_tids_ok(
        reg, ctx.roles, ctx.device, ctx.case.consumer, ctx.case.producer)
    for key, value in placement_keys(ctx.checks, ctx.snapshots, reg, reg_ok,
                                     ctx.device) + expected_cbs_keys(ctx):
        ctx.note(key, value)
    if not ctx.snapshots:
        return
    by_label = {snap.label: snap for snap in ctx.snapshots}
    changes = (deltas(by_label["S1"], by_label["S3"])
               if "S1" in by_label and "S3" in by_label else ())
    text = format_placement(ctx.snapshots, ctx.checks, _expected(ctx),
                            changes)
    with open(ctx.run_file("placement.txt"), "x", encoding="utf-8") as out:
        out.write(text)


def _stat_cpus(ctx: RunContext) -> str:
    cpus = list(ordered_task_cpus(ctx.device))
    if ctx.layout.unregistered == "extra" and \
            ctx.device.extra_cpu is not None:
        cpus.append(ctx.device.extra_cpu)
    return ",".join(map(str, cpus))


def statistics(ctx: RunContext) -> None:
    if ctx.build.gpdata:
        present = ctx.run_file(GPDATA_FILE).exists()
        ctx.note("gpdata_file", "present" if present else "missing")
    inputs = StatInputs(python=ctx.deps.python,
                        tools_dir=ctx.paths.tools_dir, run_dir=ctx.run_dir,
                        window=ctx.window, gpdata=ctx.build.gpdata,
                        consumer=ctx.case.consumer and
                        ctx.case.app == APP_FCW, cpus=_stat_cpus(ctx),
                        evt=is_evt_case(ctx), o_restart=ctx.case.o_restart)
    for call in stat_calls(inputs):
        if call.argv is None:
            ctx.note(f"{call.key}_exit_status", "skipped")
            continue
        ctx.commands.add(call.key, ctx.run_dir, call.argv)
        outcome = run_tool(call.argv, ctx.run_dir, ctx.deps.base_env,
                           ctx.run_file(call.out), ctx.tools_log,
                           ctx.limits.stats_tool_s, ctx.show)
        ctx.note(f"{call.key}_exit_status", outcome.status)
        ctx.events.event("tool", name=call.key, status=outcome.status)
        if not outcome.ok:
            ctx.tool_errors += 1


def scx_keys(ctx: RunContext, stop_started: float) -> None:
    try:
        text = ctx.run_file("scx.txt").read_text(errors="replace")
    except OSError:
        text = ""
    lines = parse_scx(text)
    ctx.note("scx_changes_before_stop",
             scx_changes_before_stop(lines, stop_started))
    ctx.note("scx_enabled_until_stop",
             scx_enabled_until_stop(lines, stop_started))
    if ctx.case.stop_offset_s is not None:
        ctx.note("scx_disabled_after_stop_s", scx_disabled_after_stop_s(
            lines, ctx.stop_sent_unix, stop_started))


def r5_keys(ctx: RunContext) -> None:
    """R5: timpani_n_exited_after_stop=0 unless the window recorded 1."""
    if ctx.case.stop_offset_s is not None and \
            ctx.record.get("timpani_n_exited_after_stop") is None:
        ctx.note("timpani_n_exited_after_stop", 0)


def chown_all(ctx: RunContext) -> None:
    ids = ctx.deps.sudo_ids
    if ctx.deps.euid != ROOT_UID or ids is None:
        ctx.note("owner", NA)
        return
    failures: List[str] = []
    for path in [ctx.run_dir, *sorted(ctx.run_dir.iterdir()),
                 ctx.paths.lock]:
        try:
            ctx.deps.chown(path, ids[0], ids[1])
        except OSError as exc:
            failures.append(f"{path.name}: {exc}")
    ctx.note("owner", f"{ids[0]}:{ids[1]}")
    if failures:
        raise PermissionError(f"chown failed for {len(failures)} files: "
                              f"{failures[0]}")


def run_stop_path(ctx: RunContext) -> None:
    """Every step of runner.md 6.6, each on its own."""
    stop_started = ctx.wall()
    try:
        ctx.note("stop_started_unix", fmt3(stop_started))
        ctx.events.event("stop_path_start", reason=ctx.result)
    except Exception:  # never skip the steps below
        ctx.cleanup_failed.append("start")
    Steps = Tuple[Tuple[str, Callable[[], None]], ...]
    first: Steps = (
        (("evt_app", lambda: stop_evt_app(ctx, app_ladder(ctx.limits))),)
        if is_evt_case(ctx) else ())
    resume: Steps = ((("resume", lambda: resume_producer(ctx)),)
                     if ctx.case.freeze_producer else ())
    cpuset: Steps = (
        (("cpuset", lambda: r_case_cpuset.note_tt_dmiss(ctx)),)
        if ctx.case.consumer_outside else ())
    olost: Steps = (
        (("olost", lambda: r_case_olost.note_facts(ctx)),)
        if ctx.case.o_restart else ())
    trace_first: Steps = ()
    trace_save: Steps = ()
    stall: Steps = ()
    if r_case_trace.is_series_s(ctx):
        off, save, keys = r_case_trace.stop_steps(ctx)
        trace_first, trace_save, stall = (off,), (save,), (keys,)
    steps: Steps = trace_first + first + (
        ("n", lambda: stop_n(ctx)), ("detach", lambda: wait_detach(ctx))
        ) + resume + (
        ("apps", lambda: stop_apps(ctx)), ("tools", lambda: stop_tools(ctx)),
        ("reader", lambda: stop_reader(ctx)),
        ("env_after", lambda: env_after(ctx)),
        ("cgroup", lambda: remove_cgroup(ctx)),
        ("scan", lambda: final_scan(ctx)), ("shm", lambda: clean_shm(ctx)),
        ("final_state", lambda: final_state(ctx))) + trace_save + cpuset + olost + (
        ("placement", lambda: write_placement(ctx)),
        ("statistics", lambda: statistics(ctx))) + stall + (
        ("scx", lambda: scx_keys(ctx, stop_started)),
        ("r5", lambda: r5_keys(ctx)),
        ("threads", lambda: note_thread_keys(ctx)),
        ("chown", lambda: chown_all(ctx)))
    for name, action in steps:
        try:
            action()
        except Exception as exc:  # recorded; the next step still runs
            ctx.cleanup_failed.append(name)
            text = f"{type(exc).__name__}: {exc}"
            ctx.note(f"cleanup_{name}_failed", text)
            ctx.events.event("cleanup", name=name, ok=0, error=text)
        else:
            ctx.events.event("cleanup", name=name, ok=1)
