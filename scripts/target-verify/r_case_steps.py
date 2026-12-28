# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Start steps of the bundle R case runner (design E, runner.md 6.5 steps
1-15): settings, env_before, cgroup, clock sampler (only for a case with
sampler=True; no bundle B case starts it), fault sink, timpani-o, consumer,
producer, placement and S0, scx_watch, timpani-n, mock_pullpiri, the table
and T0, S1, and for a series S run the trace set-up after the settings and
the trace start at S1 (r_case_trace.py). The window itself is in
r_case_window.py.

P1 order: a case with producer=False (E-l2only) starts no producer; a
case with late_apps=True (B-late) starts scx_watch, timpani-n and
mock_pullpiri first, waits for the applied table and late_app_delay_s,
then starts and places the applications and waits for the late binding
(r_case_late.py). E-cpuset (consumer_outside=True) starts evttask outside
the run cgroup, waits until timpani-n has refused to bind cbs_task, then
moves evttask in and waits for the late binding (r_case_cpuset.py).
E-olost (o_restart=True) ends timpani-o after the table, starts the
applications without it and then a second timpani-o (r_case_olost.py). The
tree kind of the application logs (tree_kind,
r_case_ready.tree_kind) is noted by the stop path, when the logs are
complete (a header line can come after readiness).

Every start step has a limit; a miss raises SetupFailed(<reason>) and the
caller takes the stop path. Command lines: runner.md 1.4.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Mapping, Optional, Sequence, Tuple

import r_case_cpuset
import r_case_late
import r_case_olost
import r_case_ready as ready
import r_case_trace
from r_case_ctx import RunContext, SetupFailed
from r_case_ready import exit_reason
from r_case_record import fmt3, fmt6, write_irq
from r_config import (APP_EVT, BUILD_EX, BUILD_O, BUILD_SA, CBS_WORKLOAD_ID,
                      EVT_LIB, EVT_REL, EXAMPLE_REL_CONSUMER,
                      EXAMPLE_REL_PRODUCER, LOCAL_HOST,
                      NODE_NAME, PORT_SCHEDINFO, PORT_SINK, RT_CGROUP,
                      RUN_CGROUP, RUNNER_VERSION, TT_WORKLOAD_ID,
                      WORKLOAD_IDS, Case, Device, ordered_task_cpus,
                      show_path, task_cpus)
from r_place import (check_snapshot, consumer_roles, expected_allowed,
                     format_cpu_list, move_tasks, producer_roles,
                     take_snapshot, threads_of)
from r_place_report import parse_registrations
from r_place_types import ROLE_TT
from r_proc import read_stamped, run_tool, wait_until

__all__ = ("run_setup", "timeline", "window_plan", "sent_unix", "exit_reason",
           "run_env", "Timeline", "env_processes", "clock_cpus_text")

UNBUFFERED = (("PYTHONUNBUFFERED", "1"),)
SENT_UNIX_RE = re.compile(r"sent_unix=(\S+)")
CLOCK_SAMPLER = "clock_sampler.py"
ENV_PROCESSES = ("fault_sink.py", CLOCK_SAMPLER, "scx_watch.py",
                 "recovery_stop.py")
UNREGISTERED_ROLE = "producer_main"
STAGE_S0 = "S0"
# timpani-n main.cpp, memory_lock.h of the SOME/IP examples and evttask.c,
# each with its own prefix in front.
MEMORY_LOCK_TEXT = "memory locked: mlockall("
MEMORY_LOCK_LABELS = ("n", "producer", "consumer")


@dataclass(frozen=True)
class Timeline:
    window_start: float
    window_end: float
    s2: float


def timeline(t0: float, settle_s: float, window_s: float,
             s2_offset_s: float) -> Timeline:
    """runner.md 6.5.1: S2 at T0+60 s, or the window midpoint if earlier."""
    start = t0 + settle_s
    end = start + window_s
    return Timeline(start, end, min(t0 + s2_offset_s, (start + end) / 2))


def window_plan(ctx: RunContext, t0: float) -> Timeline:
    """The window of the case; that of E-olost begins at T0 (the stamp of
    "Node connected"), because the reports to judge come right after it."""
    settle_s = 0.0 if ctx.case.o_restart else ctx.limits.settle_s
    return timeline(t0, settle_s, ctx.case.window_s, ctx.limits.s2_offset_s)


def sent_unix(lines: Sequence[Tuple[float, str]]) -> Optional[float]:
    for _, text in lines:
        match = SENT_UNIX_RE.search(text)
        if match is not None:
            try:
                return float(match.group(1))
            except ValueError:
                return None
    return None


# ---------------------------------------------------------------- helpers

def _tools(ctx: RunContext, name: str) -> str:
    return str(ctx.paths.tools_dir / name)


def _data(ctx: RunContext, name: str) -> str:
    return str(ctx.paths.data_dir / name)


def _n_build(ctx: RunContext) -> Path:
    return ctx.paths.build / ctx.build.directory


def clock_cpus_text(device: Device) -> str:
    """--cpus of clock_sampler.py: TT CPU first, each CPU once (the
    sampler refuses a CPU listed twice)."""
    return ",".join(map(str, ordered_task_cpus(device)))


def env_processes(case: Case) -> Tuple[str, ...]:
    """The -p names of env_report.sh; no clock sampler if the case has
    none (bundle B)."""
    return tuple(name for name in ENV_PROCESSES
                 if case.sampler or name != CLOCK_SAMPLER)


def step(ctx: RunContext, name: str, action: Callable[[], Optional[str]]
         ) -> None:
    """Run one start step; action returns None or the miss detail."""
    ctx.events.event("step_start", name=name)
    started = ctx.deps.clock.mono()
    detail = action()
    seconds = fmt3(ctx.deps.clock.mono() - started)
    if detail is None:
        ctx.events.event("step_ok", name=name, s=seconds)
        return
    ctx.events.event("step_failed", name=name, reason=detail)
    raise SetupFailed(name, detail)


def await_ready(ctx: RunContext, label: str, is_ready: Callable[[], bool],
                limit_s: float, failures: Sequence[Tuple[str, Sequence[str]]]
                = (), exit_ok: bool = False) -> Optional[str]:
    result = wait_until(is_ready, ready.abort_for(ctx, label, failures,
                                                  exit_ok),
                        limit_s, ctx.deps.clock, ctx.limits.poll_s)
    if not result.ok:
        return result.reason
    child = ctx.children.get(label)
    if child is not None:
        ctx.note(f"{label}_ready_s", fmt3(ctx.wall() - child.start_unix))
    return None


def run_env(ctx: RunContext, moment: str) -> None:
    """env_report.sh (runner.md 1.4); a failure is a tool error only."""
    paths, ex = ctx.paths, ctx.paths.example
    n_build = _n_build(ctx)
    argv = ["bash", _tools(ctx, "env_report.sh"), "-r", str(paths.src),
            "-b", str(n_build), "-b", str(paths.build / BUILD_O),
            "-b", str(ex), "-c", _data(ctx, ctx.device.node_file),
            "-c", _data(ctx, ctx.case.workload),
            "-f", str(n_build / "timpani-n"),
            "-f", str(paths.build / BUILD_O / "timpani-o"),
            "-f", str(ex / EXAMPLE_REL_CONSUMER),
            "-f", str(ex / EXAMPLE_REL_PRODUCER),
            "-f", str(ex / "libtimpani_rt.so"),
            "-f", str(paths.src / "scripts" / "mock_pullpiri.py")]
    if ctx.case.app == APP_EVT:
        sa = paths.build / BUILD_SA
        argv += ["-b", str(sa), "-f", str(sa / EVT_REL),
                 "-f", str(sa / EVT_LIB)]
    for name in env_processes(ctx.case):
        argv += ["-p", name]
    if not ctx.case.sampler:
        argv.append("-k")          # no clock_sampler.py --once (bundle B)
    argv += ["-v", str(paths.venv_dir), "-o",
             str(ctx.run_file(f"env_{moment}.txt"))]
    tool(ctx, f"env_{moment}", argv, None)


def tool(ctx: RunContext, label: str, argv: Sequence[str],
         out_name: Optional[str]) -> None:
    ctx.commands.add(label, ctx.run_dir, argv)
    out = None if out_name is None else ctx.run_file(out_name)
    outcome = run_tool(argv, ctx.run_dir, ctx.deps.base_env, out,
                       ctx.tools_log, ctx.limits.tool_s, ctx.show)
    ctx.note(f"{label}_exit_status", outcome.status)
    ctx.events.event("tool", name=label, status=outcome.status)
    if not outcome.ok:
        ctx.tool_errors += 1


# ------------------------------------------------------------------ steps

def record_settings(ctx: RunContext) -> None:
    case = ctx.case
    ctx.note("runner_version", RUNNER_VERSION)
    for key, value in (("device", ctx.device.device_id), ("case", case.name),
                       ("rep", ctx.rep), ("build", case.build),
                       ("layout", case.layout), ("workload", case.workload),
                       ("gpdata", int(ctx.build.gpdata)),
                       ("window_s", case.window_s),
                       ("run_dir", show_path(ctx.run_dir, ctx.paths.home)),
                       ("code_head", _head(ctx.paths.src)),
                       ("tools_head", _head(ctx.paths.tools_tree)),
                       ("euid", ctx.deps.euid),
                       ("start_unix", fmt3(ctx.wall()))):
        ctx.note(key, value)


def _head(repo: Path) -> str:
    try:
        lines = (repo / ".git" / "HEAD").read_text().splitlines()
    except OSError:
        return "n/a"
    return lines[0].strip() if lines else "n/a"


def make_cgroup(ctx: RunContext) -> Optional[str]:
    try:
        ctx.deps.cgroup.mkdir(_cgroup_dir(ctx))
    except OSError as exc:
        return exc.strerror or str(exc)
    ctx.cgroup_created = True
    return None


def _cgroup_dir(ctx: RunContext) -> Path:
    return ctx.deps.roots.cgroup / RT_CGROUP / RUN_CGROUP


def _start_or_detail(ctx: RunContext, label: str, argv: Sequence[str],
                     cwd: Path, extra_env: Tuple[Tuple[str, str], ...] = (),
                     log_name: Optional[str] = None) -> Optional[str]:
    try:
        ctx.start(label, argv, cwd, extra_env, log_name)
    except OSError as exc:
        return f"cannot start: {type(exc).__name__}: {exc.strerror or exc}"
    return None


def start_clock(ctx: RunContext) -> Optional[str]:
    argv = (ctx.deps.python, _tools(ctx, "clock_sampler.py"), "--out",
            str(ctx.run_file("clock.txt")), "--cpus",
            clock_cpus_text(ctx.device))
    return _start_or_detail(ctx, "clock", argv, ctx.run_dir) or \
        await_ready(ctx, "clock", lambda: ready.clock_ready(ctx),
                    ctx.limits.clock_first_sample_s)


def start_sink(ctx: RunContext) -> Optional[str]:
    argv = (str(ctx.paths.venv_py), "-u", _tools(ctx, "fault_sink.py"),
            "--port", str(PORT_SINK), "--out", str(ctx.run_file("sink.txt")),
            "--stubs-dir", str(ctx.paths.src / "scripts"))
    return _start_or_detail(ctx, "sink", argv, ctx.run_dir, UNBUFFERED) or \
        await_ready(ctx, "sink", lambda: ready.sink_ready(ctx),
                    ctx.limits.sink_ready_s)


def start_o(ctx: RunContext, label: str = "o") -> Optional[str]:
    argv = ctx.deps.stdbuf + (
        str(ctx.paths.build / BUILD_O / "timpani-o"), "-c",
        _data(ctx, ctx.device.node_file), "-f", LOCAL_HOST, "-p",
        str(PORT_SINK))
    return _start_or_detail(ctx, label, argv, ctx.run_dir) or \
        await_ready(ctx, label, lambda: ready.o_ready(ctx, label),
                    ctx.limits.o_ready_s,
                    ((f"{label}.log", ready.O_FAILURES),))


def _app_argv(ctx: RunContext, rel: str, args: Tuple[str, ...],
              outside: bool, label: str) -> Tuple[str, ...]:
    """Through the exec wrapper (run cgroup and CPUs of the unregistered
    threads; the TT CPU for the producer of E-olost), or as a plain child
    that keeps the CPUs of the runner."""
    if outside:
        return ctx.deps.stdbuf + (f"./{rel}",) + args
    procs = _cgroup_dir(ctx) / "cgroup.procs"
    cpus = expected_allowed(ctx.device, ctx.layout, ctx.case.name, STAGE_S0,
                            UNREGISTERED_ROLE, ctx.open2)
    if ctx.case.o_restart and label == "producer":
        cpus = r_case_olost.producer_start_cpus(ctx)
    return ctx.deps.place_prefix(procs, cpus) + ctx.deps.stdbuf + \
        (f"./{rel}",) + args


def app_program(build: Path, case: Case, label: str,
                example: Optional[Path] = None) -> Tuple[Path, str]:
    """(build directory, program relative to it) of an application: the
    producer and the FCW consumer from the example build (build/ex unless
    given: Paths.example, the same for every source tree), evttask from
    build/sa."""
    ex = build / BUILD_EX if example is None else example
    if label != "consumer":
        return ex, EXAMPLE_REL_PRODUCER
    if case.app == APP_EVT:
        return build / BUILD_SA, EVT_REL
    return ex, EXAMPLE_REL_CONSUMER


def start_app(ctx: RunContext, label: str) -> Optional[str]:
    consumer = label == "consumer"
    directory, rel = app_program(ctx.paths.build, ctx.case, label,
                                 ctx.paths.example)
    args = ctx.case.consumer_args if consumer else ctx.case.producer_args
    outside = consumer and ctx.case.consumer_outside
    detail = _start_or_detail(ctx, label, _app_argv(ctx, rel, args, outside,
                                                    label),
                              directory,
                              (("LD_LIBRARY_PATH", str(directory)),))
    if detail is not None:
        return detail
    ctx.pids[label] = ctx.children[label].popen.pid
    check = ready.consumer_ready if consumer else ready.producer_ready
    failures = ready.consumer_failures(ctx.case.app) if consumer \
        else (ready.SHM_FALLBACK,)
    return await_ready(ctx, label, lambda: check(ctx),
                       ctx.limits.app_ready_s, ((f"{label}.log", failures),))


def find_roles(ctx: RunContext) -> Optional[str]:
    """The threads of the applications by role, into ctx.roles."""
    proc = ctx.deps.roots.proc
    try:
        roles = {}
        if ctx.case.producer:
            roles.update(producer_roles(
                ctx.pids["producer"], threads_of(proc, ctx.pids["producer"])))
        if ctx.case.consumer:
            roles.update(consumer_roles(
                ctx.pids["consumer"], threads_of(proc, ctx.pids["consumer"]),
                ctx.case.app))
    except ValueError as exc:
        return str(exc)
    ctx.roles = roles
    return None


def _move(ctx: RunContext, roles: Mapping[str, int]) -> Optional[str]:
    moves = move_tasks(roles, ctx.device, ctx.layout, ctx.open2,
                       ctx.deps.setaffinity)
    errors = [f"{m.role} tid={m.tid} cpus={format_cpu_list(m.cpus)}: "
              f"{m.error}" for m in moves if m.error is not None]
    return "; ".join(errors) or None


def place_tasks(ctx: RunContext) -> Optional[str]:
    detail = find_roles(ctx) or _move(ctx, ctx.roles)
    if detail is None and ctx.case.o_restart:
        return r_case_olost.move_producer_rest(ctx)
    return detail


def place_tt_task(ctx: RunContext) -> Optional[str]:
    """tt_task alone: the consumer is still outside the run cgroup."""
    return find_roles(ctx) or _move(ctx, {ROLE_TT: ctx.roles[ROLE_TT]})


def snapshot(ctx: RunContext, label: str) -> bool:
    """Take and check one snapshot; False if it fails or is unreadable."""
    n_child = ctx.children.get("n")
    try:
        snap = take_snapshot(ctx.deps.roots.proc, label, ctx.wall(),
                             ctx.ours(),
                             None if n_child is None else n_child.popen.pid,
                             task_cpus(ctx.device))
    except ValueError as exc:
        ctx.note(f"snapshot_{label}_error", exc)
        ctx.events.event("snapshot", label=label, ok="n/a")
        return False
    check = check_snapshot(snap, ctx.device, ctx.layout, ctx.case,
                           ctx.open2, ctx.case.consumer)
    ctx.snapshots.append(snap)
    ctx.checks.append(check)
    ctx.note(f"{label.lower()}_unix", fmt3(snap.at_unix))
    ctx.events.event("snapshot", label=label, ok=int(check.ok))
    return check.ok


def start_scx(ctx: RunContext) -> Optional[str]:
    argv = (ctx.deps.python, _tools(ctx, "scx_watch.py"), "--out",
            str(ctx.run_file("scx.txt")))
    return _start_or_detail(ctx, "scx", argv, ctx.run_dir) or \
        await_ready(ctx, "scx", lambda: ready.scx_ready(ctx),
                    ctx.limits.scx_first_sample_s)


def start_n(ctx: RunContext) -> Optional[str]:
    argv = ctx.deps.stdbuf + (str(_n_build(ctx) / "timpani-n"), "-n",
                              NODE_NAME) + \
        (("-g",) if ctx.build.gpdata else ()) + (LOCAL_HOST,)
    detail = _start_or_detail(ctx, "n", argv, ctx.run_dir)
    if detail is not None:
        return detail
    return await_ready(ctx, "n", lambda: ready.n_ready(ctx),
                       ctx.limits.n_ready_s, (("n.log", ready.N_FAILURES),))


def _workload_ids(ctx: RunContext) -> Tuple[str, ...]:
    return WORKLOAD_IDS[ctx.case.workload]


def start_mock(ctx: RunContext) -> Optional[str]:
    argv = (str(ctx.paths.venv_py), "-u",
            str(ctx.paths.src / "scripts" / "mock_pullpiri.py"), "--host",
            LOCAL_HOST, "--port", str(PORT_SCHEDINFO), "--config",
            _data(ctx, ctx.case.workload))
    ids = _workload_ids(ctx)
    return _start_or_detail(ctx, "mock", argv, ctx.run_dir, UNBUFFERED) or \
        await_ready(ctx, "mock", lambda: ready.mock_ready(ctx, ids),
                    ctx.limits.mock_exit_s, exit_ok=True)


def _with(ctx: RunContext) -> Tuple[bool, bool]:
    """(with TT, with CBS): the tasks the workload file registers."""
    ids = _workload_ids(ctx)
    return TT_WORKLOAD_ID in ids, CBS_WORKLOAD_ID in ids


def wait_table(ctx: RunContext) -> Optional[str]:
    with_tt, with_cbs = _with(ctx)
    found: List[float] = []

    def is_ready() -> bool:
        t0 = ready.table_t0(ctx, with_cbs, with_tt)
        if t0 is not None:
            found.append(t0)
        return t0 is not None

    failures = (("o.log", ready.TABLE_FAILURES_O),
                ("n.log", ready.TABLE_FAILURES_N))
    detail = await_ready(ctx, "table", is_ready, ctx.limits.table_ready_s,
                         failures)
    if detail is None:
        set_t0(ctx, found[-1])
    return detail


def set_t0(ctx: RunContext, t0: float) -> None:
    plan = window_plan(ctx, t0)
    ctx.t0 = t0
    ctx.window = (plan.window_start, plan.window_end)
    ctx.note("t0_unix", fmt6(t0))
    ctx.note("window_start_unix", fmt6(plan.window_start))
    ctx.note("window_end_unix", fmt6(plan.window_end))
    ctx.events.event("t0", t0_unix=fmt6(t0))


def note_tree_kind(ctx: RunContext) -> None:
    if not any(label in ctx.children for label in ("producer", "consumer")):
        return
    ctx.note("tree_kind", ready.tree_kind(
        ready.texts_of(ctx.run_file("producer.log")),
        ready.texts_of(ctx.run_file("consumer.log"))))


def note_memory_lock(ctx: RunContext) -> None:
    """How often each program printed that its memory is locked (n/a: the
    program was not started); a source without the lock gives 0."""
    for label in MEMORY_LOCK_LABELS:
        lines = sum(1 for text in ready.texts_of(
            ctx.run_file(f"{label}.log")) if MEMORY_LOCK_TEXT in text)
        ctx.note(f"memory_locked_lines_{label}",
                 lines if label in ctx.children else "n/a")


def start_apps(ctx: RunContext) -> None:
    if ctx.case.consumer:
        step(ctx, "consumer", lambda: start_app(ctx, "consumer"))
    if ctx.case.producer:
        step(ctx, "producer", lambda: start_app(ctx, "producer"))


def snapshot_s0(ctx: RunContext) -> None:
    step(ctx, "placement_S0", lambda: None if snapshot(ctx, STAGE_S0)
         else "the S0 placement check failed")


def app_steps(ctx: RunContext) -> None:
    """Applications, their placement and snapshot S0."""
    start_apps(ctx)
    step(ctx, "placement_move", lambda: place_tasks(ctx))
    snapshot_s0(ctx)


def core_steps(ctx: RunContext) -> None:
    step(ctx, "scx", lambda: start_scx(ctx))
    step(ctx, "n", lambda: start_n(ctx))
    step(ctx, "mock", lambda: start_mock(ctx))


def _late_t0(ctx: RunContext, detail: Optional[str],
             t0: Optional[float]) -> Optional[str]:
    """Take T0 from the late binding: no second TableApplied comes."""
    if detail is not None:
        return detail
    if t0 is None:
        return "no late binding done line"
    set_t0(ctx, t0)
    return None


def wait_late(ctx: RunContext) -> Optional[str]:
    return _late_t0(ctx, *r_case_late.wait_late_binding(ctx, *_with(ctx)))


def late_setup(ctx: RunContext) -> None:
    """B-late: the table first, the applications late_app_delay_s later,
    then the late binding of timpani-n."""
    core_steps(ctx)
    step(ctx, "table_first", lambda: r_case_late.wait_first_table(ctx))
    step(ctx, "late_delay", lambda: r_case_late.wait_app_delay(ctx))
    app_steps(ctx)
    step(ctx, "late_binding", lambda: wait_late(ctx))


def cpuset_setup(ctx: RunContext) -> None:
    """E-cpuset: evttask outside the run cgroup when the table comes, the
    task stays blocked, then the move and the late binding."""
    start_apps(ctx)
    step(ctx, "placement_move", lambda: place_tt_task(ctx))
    core_steps(ctx)
    step(ctx, "blocked", lambda: r_case_cpuset.wait_blocked(ctx))
    step(ctx, "blocked_hold", lambda: r_case_cpuset.hold_blocked(ctx))
    step(ctx, "cpuset_move", lambda: r_case_cpuset.move_consumer(ctx))
    snapshot_s0(ctx)
    step(ctx, "cpuset_binding", lambda: _late_t0(
        ctx, *r_case_cpuset.wait_binding(ctx)))


def olost_binding(ctx: RunContext) -> Optional[str]:
    """Both tasks bound by the late binding; its done line is not T0."""
    detail, done = r_case_late.wait_late_binding(ctx, *_with(ctx))
    if detail is None and done is None:
        return "no late binding done line"
    return detail


def olost_restart(ctx: RunContext) -> Optional[str]:
    ctx.note("olost_restart_unix", fmt6(ctx.wall()))
    return start_o(ctx, r_case_olost.SECOND_O)


def olost_reconnect(ctx: RunContext) -> Optional[str]:
    """T0 is the stamp of "Node connected" at the second timpani-o."""
    detail, connected = r_case_olost.wait_reconnect(ctx)
    if detail is None and connected is not None:
        set_t0(ctx, connected)
    return detail


def olost_setup(ctx: RunContext) -> None:
    """E-olost: the table, the end of timpani-o, the applications and
    their unsent reports, then the second timpani-o."""
    core_steps(ctx)
    step(ctx, "olost_table", lambda: r_case_olost.wait_table(ctx))
    step(ctx, "olost_kill", lambda: r_case_olost.kill_o(ctx))
    app_steps(ctx)
    step(ctx, "olost_binding", lambda: olost_binding(ctx))
    step(ctx, "olost_unsent", lambda: r_case_olost.wait_unsent(ctx))
    step(ctx, "olost_hold", lambda: r_case_olost.hold(ctx))
    step(ctx, "olost_restart", lambda: olost_restart(ctx))
    step(ctx, "olost_reconnect", lambda: olost_reconnect(ctx))


def run_setup(ctx: RunContext) -> None:
    """Settings to S1 (runner.md 6.5 steps 1-15)."""
    record_settings(ctx)
    r_case_trace.note_settings(ctx)
    r_case_trace.prepare(ctx)
    run_env(ctx, "before")
    step(ctx, "cgroup_mkdir", lambda: make_cgroup(ctx))
    if ctx.case.sampler:
        step(ctx, "clock", lambda: start_clock(ctx))
    step(ctx, "sink", lambda: start_sink(ctx))
    step(ctx, "o", lambda: start_o(ctx))
    if ctx.case.late_apps:
        late_setup(ctx)
    elif ctx.case.consumer_outside:
        cpuset_setup(ctx)
    elif ctx.case.o_restart:
        olost_setup(ctx)
    else:
        app_steps(ctx)
        core_steps(ctx)
        step(ctx, "table", lambda: wait_table(ctx))
    snapshot(ctx, "S1")
    r_case_trace.begin(ctx)
    ctx.registrations = parse_registrations(
        ready.texts_of(ctx.run_file("n.log")),
        ready.texts_of(ctx.run_file("o.log")))


def recovery_lines(ctx: RunContext) -> Sequence[Tuple[float, str]]:
    return read_stamped(ctx.run_file("recovery.txt"), 0)[0]


def write_irq_file(ctx: RunContext, name: str) -> None:
    """An irq snapshot; a file that cannot be written is a tool error
    (irq_<start|end>_error), never the end of the run. An unreadable /proc
    file is written into the snapshot by irq_delta."""
    try:
        write_irq(ctx.run_file(name), ctx.deps.roots, ctx.deps.clock.wall)
    except OSError as exc:
        ctx.tool_errors += 1
        key = name.rsplit(".", 1)[0]
        ctx.note(f"{key}_error", exc.strerror or str(exc))
        ctx.events.event("tool", name=key, status="error")
