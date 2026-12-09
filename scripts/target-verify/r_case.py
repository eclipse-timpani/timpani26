#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Case runner of bundles B and R: one run of one case on one device, from
the pre-checks to the statistics, with every value taken from r_config.py, so
the operator chooses nothing (design E, runner.md section 6).

THIS TOOL CHANGES THE SYSTEM while it runs: it creates the cgroup
rt-isolated/t26r, starts timpani-o, timpani-n (which attaches its BPF
scheduler), the example applications, a fault sink and the measuring
tools, moves tt_task and cbs_task to the task CPUs, and at the end removes
the cgroup and the /dev/shm timpani files (recorded first). It starts
nothing when a pre-check fails.

Usage (as the user who owns $HOME/t26s2, through sudo):
    sudo -n env "PATH=$PATH" python3 \\
        $HOME/t26s2/tools/scripts/target-verify/r_case.py \\
        --device <a|b1|b2> --case <case> --rep <n> \\
        [--series S] [--tree pr|dev]

Files: the run directory $HOME/t26s2/out/r/<device>_<commit7>_<case>_<rep>
(runner.md 6.9), commit7 = 581bb2e (tree pr) or 2487a60 (tree dev);
result.txt ends with result=<word>. --series S (r_series.py passes it)
allows rep 1..20 of B-share, takes the scheduler trace in every even rep
and writes the stall keys (r_case_trace.py); --tree dev (series S only)
uses $HOME/t26s2/src-dev and build-dev.

Exit status:
  0  completed or exited_early
  1  setup_failed, error or interrupted (cleaned up)
  2  usage error
  3  not_started (a pre-check refused; nothing was changed)
  4  timpani-n needed SIGKILL, or something is left (a process, the
     cgroup, a /dev/shm file, an attached scheduler): stop the device
"""

from __future__ import annotations

import sys

# The runner runs as root: no root-owned __pycache__ in the user's tools
# tree (C-4). Set before the local modules below are imported.
sys.dont_write_bytecode = True

import argparse  # noqa: E402
import fcntl  # noqa: E402
import os  # noqa: E402
import pwd  # noqa: E402
from dataclasses import dataclass  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import (Callable, Collection, Mapping, Optional,  # noqa: E402
                    Sequence, Tuple)

from r_case_ctx import (Interrupted, RunContext, RunFiles, SetupFailed,
                        SignalGate)
from r_case_deps import Deps, real_deps
from r_case_record import fmt3
from r_case_steps import run_setup, timeline
from r_case_stop import run_stop_path
from r_case_window import run_window
from r_config import (DEFAULT_CONFIG, DEFAULT_TREE, RUNNER_VERSION,
                      SERIES_S, SOURCE_TREES, STATE_DISABLED, Device,
                      RunOptions, case_device, paths_for, run_name,
                      usage_error)
from r_precheck import PrecheckInput, Refusal, run_prechecks
from r_trace import tracefs_root

__all__ = ("CaseArgs", "run_case", "exit_code", "main")

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_NOT_STARTED = 3
EXIT_DIRTY = 4
EXIT_OF_RESULT = {"completed": EXIT_OK, "exited_early": EXIT_OK,
                  "setup_failed": EXIT_ERROR, "error": EXIT_ERROR,
                  "interrupted": EXIT_ERROR, "not_started": EXIT_NOT_STARTED}
LOCK_MODE = 0o644
RUN_DIR_MODE = 0o755
CLEANUP_KEYS = ("left_running", "timpani_n_sigkill", "cgroup_removed",
                "sched_ext_state_final", "shm_left")
CLEANUP_STEPS = ("n", "detach", "apps", "tools", "cgroup", "scan", "shm",
                 "final_state")
OK_RESULTS = ("completed", "exited_early")


@dataclass(frozen=True)
class CaseArgs:
    device: str
    case: str
    rep: int
    tree: str = DEFAULT_TREE
    series: Optional[str] = None

    def options(self) -> RunOptions:
        return RunOptions(self.tree, self.series)


def exit_code(result: str, values: Mapping[str, str],
              cleanup_failed: Collection[str] = ()) -> int:
    """runner.md 6.10: 4 for anything left behind, whatever the result,
    and also when the cleanup could not be checked (a key of CLEANUP_KEYS
    is missing, or a step of CLEANUP_STEPS failed)."""
    unknown = (any(key not in values for key in CLEANUP_KEYS)
               or any(step in CLEANUP_STEPS for step in cleanup_failed))
    dirty = (unknown
             or values.get("left_running") != "none"
             or values.get("timpani_n_sigkill") == "1"
             or values.get("cgroup_removed") == "0"
             or values.get("sched_ext_state_final") != STATE_DISABLED
             or values.get("shm_left") != "0")
    return EXIT_DIRTY if dirty else EXIT_OF_RESULT.get(result, EXIT_ERROR)


def not_started_lines(args: CaseArgs, refusals: Sequence[Refusal],
                      reason: str, result: str = "not_started"
                      ) -> Tuple[str, ...]:
    head = (f"runner_version={RUNNER_VERSION}", f"device={args.device}",
            f"case={args.case}", f"rep={args.rep}")
    failed = tuple(f"precheck_failed={r.check_id} {r.message}"
                   for r in refusals)
    return head + failed + (f"reason={reason}", f"result={result}")


def print_lines(lines: Sequence[str]) -> None:
    for line in lines:
        print(line, flush=True)


def take_lock(path: Path) -> Tuple[int, bool]:
    """(fd, acquired); the lock is held until the fd is closed."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT, LOCK_MODE)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return fd, False
    return fd, True


def note_write_errors(ctx: RunContext) -> None:
    """A result.txt that lost lines cannot count as a good run: the result
    becomes error (reason record_write); the counts are recorded (they
    reach at least the console echo)."""
    if ctx.record.write_errors and ctx.result in OK_RESULTS:
        ctx.result, ctx.reason = "error", "record_write"
    ctx.note("record_write_errors", ctx.record.write_errors)
    ctx.note("record_echo_errors", ctx.record.echo_errors)
    ctx.note("runner_log_write_errors", ctx.events.write_errors)


def finish(ctx: RunContext) -> int:
    """The last keys of result.txt; result= is the last line."""
    note_write_errors(ctx)
    ctx.note("tool_errors", ctx.tool_errors)
    for name in ctx.gate.late:
        ctx.note("late_signal", name)
    ctx.note("end_unix", fmt3(ctx.wall()))
    cleanup = "done" if not ctx.cleanup_failed else \
        "partial:" + ",".join(ctx.cleanup_failed)
    ctx.note("cleanup", cleanup)
    ctx.note("reason", ctx.reason)
    ctx.note("result", ctx.result)
    values = {key: ctx.record.get(key) or "" for key in CLEANUP_KEYS}
    code = exit_code(ctx.result, {k: v for k, v in values.items() if v},
                     ctx.cleanup_failed)
    ctx.events.event("end", exit=code)
    return code


def execute(ctx: RunContext) -> int:
    """Start, run, and always take the stop path."""
    ctx.events.event("start", device=ctx.device.device_id,
                     case=ctx.case.name, rep=ctx.rep)
    ctx.events.event("precheck_ok")
    ctx.reader.start()
    try:
        with ctx.gate.section():
            run_setup(ctx)
            run_window(ctx, timeline(ctx.t0, ctx.limits.settle_s,
                                     ctx.case.window_s,
                                     ctx.limits.s2_offset_s))
    except SetupFailed as failed:
        ctx.result, ctx.reason = "setup_failed", failed.label
        ctx.note("setup_failed_detail", failed.detail)
    except Interrupted as stop:
        ctx.result, ctx.reason = "interrupted", str(stop)
        ctx.note("interrupted_by", stop)
        ctx.events.event("signal", name=stop)
    except Exception as exc:  # the stop path must still run
        ctx.result, ctx.reason = "error", type(exc).__name__
        ctx.note("error", f"{type(exc).__name__}: {exc}")
    ctx.gate.disarm()
    run_stop_path(ctx)
    return finish(ctx)


def _device(args: CaseArgs, deps: Deps) -> Device:
    """The device as the case sees it (shared layout L-1: bundle B C3)."""
    config = deps.config
    case = config.cases[args.case]
    return case_device(config.devices[args.device],
                       config.layouts[case.layout])


def _precheck_input(args: CaseArgs, deps: Deps, run_dir: Path,
                    acquired: bool) -> PrecheckInput:
    config = deps.config
    case = config.cases[args.case]
    paths = paths_for(deps.home, args.tree)
    try:
        affinity = deps.getaffinity(0)
    except OSError:
        affinity = frozenset()
    trace_root = tracefs_root(deps.roots) if args.series == SERIES_S \
        else None
    return PrecheckInput(
        roots=deps.roots, paths=paths, device=_device(args, deps),
        case=case, build=config.builds[case.build], run_dir=run_dir,
        lock_acquired=acquired, euid=deps.euid, sudo_user=deps.sudo_user,
        runner_affinity=affinity, self_dir=deps.self_dir, which=deps.which,
        venv_probe=lambda: deps.venv_probe(paths.venv_py),
        tree=SOURCE_TREES[args.tree], trace_root=trace_root)


def _context(args: CaseArgs, deps: Deps, run_dir: Path, files: RunFiles,
             gate: SignalGate) -> RunContext:
    config = deps.config
    case = config.cases[args.case]
    return RunContext(deps, case, args.rep, _device(args, deps),
                      config.builds[case.build], config.layouts[case.layout],
                      paths_for(deps.home, args.tree), run_dir, files, gate,
                      args.options())


def _start(args: CaseArgs, deps: Deps, acquired: bool,
           gate: SignalGate) -> int:
    paths = paths_for(deps.home, args.tree)
    run_dir = paths.runs / run_name(args.device, args.case, args.rep,
                                    args.tree)
    try:
        with gate.section():
            refusals = run_prechecks(_precheck_input(args, deps, run_dir,
                                                     acquired))
            if refusals:
                print_lines(not_started_lines(args, refusals,
                                              refusals[0].check_id))
                return EXIT_NOT_STARTED
            os.mkdir(run_dir, RUN_DIR_MODE)
            files = RunFiles(run_dir, deps.clock.wall,
                             lambda line: print(line, flush=True), deps.home)
    except Interrupted as stop:
        print_lines(not_started_lines(args, (), str(stop), "interrupted"))
        return EXIT_ERROR
    except OSError as exc:
        print(f"error: the run directory could not be made: {exc}",
              file=sys.stderr)
        return EXIT_ERROR
    try:
        return execute(_context(args, deps, run_dir, files, gate))
    finally:
        files.close()


def run_case(args: CaseArgs, deps: Deps) -> int:
    """One run (runner.md 6.3-6.11); returns the exit status."""
    error = usage_error(deps.config, args.device, args.case, args.rep,
                        args.series, args.tree)
    if error is not None:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_USAGE
    try:
        lock_fd, acquired = take_lock(paths_for(deps.home).lock)
    except OSError as exc:
        print(f"error: the lock file could not be opened: {exc}",
              file=sys.stderr)
        return EXIT_ERROR
    gate = SignalGate()
    previous = gate.install()
    try:
        return _start(args, deps, acquired, gate)
    finally:
        SignalGate.restore(previous)
        os.close(lock_fd)


def parse_arguments(argv: Sequence[str]) -> CaseArgs:
    parser = argparse.ArgumentParser(
        description="Run one case of bundle B or R (values from "
                    "r_config.py).")
    parser.add_argument("--device", required=True)
    parser.add_argument("--case", required=True)
    parser.add_argument("--rep", required=True, type=int)
    parser.add_argument("--series", choices=(SERIES_S,))
    parser.add_argument("--tree", default=DEFAULT_TREE,
                        choices=sorted(SOURCE_TREES))
    args = parser.parse_args(argv)
    return CaseArgs(args.device, args.case, args.rep, args.tree, args.series)


def home_of(user: Optional[str],
            lookup: Callable[[str], object] = pwd.getpwnam) -> Optional[Path]:
    if not user:
        return None
    try:
        return Path(lookup(user).pw_dir)
    except KeyError:
        return None


def main(argv: Optional[Sequence[str]] = None) -> int:
    try:
        args = parse_arguments(sys.argv[1:] if argv is None else argv)
    except SystemExit as stop:
        return EXIT_OK if stop.code == 0 else EXIT_USAGE
    environ = dict(os.environ)
    home = home_of(environ.get("SUDO_USER"))
    if home is None:
        error = usage_error(DEFAULT_CONFIG, args.device, args.case, args.rep,
                            args.series, args.tree)
        if error is not None:
            print(f"error: {error}", file=sys.stderr)
            return EXIT_USAGE
        refusal = Refusal("not_root", "the runner must be started with sudo "
                                      "by a normal user")
        print_lines(not_started_lines(args, (refusal,), refusal.check_id))
        return EXIT_NOT_STARTED
    return run_case(args, real_deps(environ, home))


if __name__ == "__main__":
    sys.exit(main())
