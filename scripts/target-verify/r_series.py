#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Series runner of bundle R/B: the whole list of runs of one device, in the
fixed order of r_config.series_for (series B: the bundle B cases; series E:
the Event core cases), with the operator rule per exit code applied by the
tool itself (design H, D-22, C-2; runner.md section 7; bundle B C1, C7,
C9).

1. R6-0 (only with r_config.RUN_R6_0, off for bundle B): gpdata_events.py
   over the old stage-1 .gpdata files, as the user who called sudo.
2. Every run with r_case.py; output of each run in
   $HOME/t26s2/out/r/<run>.console.txt.
3. Rules: exit 0 continue; exit 1 continue, stop after two in a row;
   exit 2, 3, 4 stop; the first case (B-smoke, E-norm) stops the series
   unless it completed with every placement_S<k>_ok=1,
   registered_tids_ok=1 and scx_changes_before_stop=0.
4. r_summary.py into $HOME/t26s2/out/summary_<device>.txt (series B),
   summary_<device>_E.txt (series E), summary_<device>_D.txt (series D)
   or summary_<device>_S_<commit7>.txt (series S).

Series S (B-share rep 1..20, no smoke case, every even rep traced) runs
on one source tree: --tree pr (default) or dev; r_case.py and r_summary.py
get "--series S --tree <tree>". Series B and E run only on tree pr and
their command lines are unchanged.

Series D (D-late, D-hang) has no smoke case either. Its cases are meant to
be run one by one with r_case.py; "--series D" runs the same two commands
in the same order, with rule 3 but without the smoke rule.

Launch (detached, design H):
    setsid nohup sudo -n env "PATH=$PATH" python3 \\
        $HOME/t26s2/tools/scripts/target-verify/r_series.py --device <d> \\
        [--series D|E] > $HOME/t26s2/out/series_<d>.log 2>&1 < /dev/null &
    (series S: --series S --tree <pr|dev>, log series_<d>_S_<commit7>.log)
The last line is always "series_done exit=<n>".

Series exit status: 0 the list ran; 1 two errors in a row, interrupted or
an internal error; 2 usage; 3 not started (series or a case); 4 dirty,
smoke failed or case timeout: stop the device and report at once.
"""

from __future__ import annotations

import sys

# Runs as root: no root-owned __pycache__ in the user's tools tree (C-4).
# Set before the local modules below are imported.
sys.dont_write_bytecode = True

import argparse  # noqa: E402
import fcntl  # noqa: E402
import os  # noqa: E402
import pwd  # noqa: E402
import signal  # noqa: E402
import subprocess  # noqa: E402
from dataclasses import dataclass  # noqa: E402
from pathlib import Path  # noqa: E402
from types import FrameType  # noqa: E402
from typing import (IO, Callable, Dict, List, Mapping,  # noqa: E402
                    Optional, Sequence, Tuple)

from r_config import (ALL_SERIES, CONSOLE_SUFFIX, DEFAULT_CONFIG,
                      DEFAULT_TREE, OLD_BPFSTATS_RUNS, OLD_BPFSTATS_SET,
                      OLD_RUNS, RUN_R6_0, SERIES_B, SERIES_S, SOURCE_TREES,
                      Paths, RunnerConfig, paths_for, run_name, series_for,
                      show_path, usage_error)
from r_proc import REAL_CLOCK, Clock, wait_until

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_NOT_STARTED = 3
EXIT_DIRTY = 4
OUTER_MARGIN_S = 900.0
CASE_GRACE_S = 400.0
POLL_S = 0.5
LOCK_MODE = 0o644
NO_BYTECODE_KEY = "PYTHONDONTWRITEBYTECODE"
NO_BYTECODE_VALUE = "1"
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
BOTH_SUFFIX = "-s9-both"
SMOKE_CASES = ("B-smoke", "E-norm")      # the first case of each series
SMOKE_PLACEMENT = "1111"
SMOKE_TIDS_OK = "1"
SMOKE_SCX_CHANGES = "0"
NA = "n/a"
LABELS = ("S0", "S1", "S2", "S3")
DISCARD_S = "10"
ERRORS_LOG = "r6_0_errors.log"
STOP_OF_EXIT = {2: ("case_usage", EXIT_USAGE),
                3: ("case_not_started", EXIT_NOT_STARTED),
                4: ("dirty", EXIT_DIRTY)}
TWO_ERRORS = 2

RunAs = Callable[[Sequence[str], IO[str], IO[str], float,
                  Optional[Tuple[int, int]]], str]


def run_as_user(argv: Sequence[str], stdout: IO[str], stderr: IO[str],
                limit_s: float, ids: Optional[Tuple[int, int]],
                env: Optional[Mapping[str, str]] = None) -> str:
    """Run a tool as uid:gid (subprocess user/group, Python 3.9+), with
    no supplementary groups (extra_groups=[] calls setgroups(0); without
    it the child would keep root's group list)."""
    extra: Dict[str, object] = {} if ids is None else {
        "user": ids[0], "group": ids[1], "extra_groups": []}
    try:
        done = subprocess.run(list(argv), stdin=subprocess.DEVNULL,
                              stdout=stdout, stderr=stderr, timeout=limit_s,
                              check=False,
                              env=None if env is None else dict(env),
                              **extra)
    except subprocess.TimeoutExpired:
        return f"timeout_after_{limit_s:g}s"
    except OSError as exc:
        return f"not_started_{type(exc).__name__}"
    return str(done.returncode)


@dataclass(frozen=True)
class SeriesDeps:
    home: Path
    euid: int
    sudo_user: Optional[str]
    sudo_ids: Optional[Tuple[int, int]]
    python: str
    config: RunnerConfig
    clock: Clock
    chown: Callable[[Path, int, int], None]
    base_env: Mapping[str, str]
    emit: Callable[[str], None]
    run_as: RunAs
    outer_margin_s: float = OUTER_MARGIN_S
    case_grace_s: float = CASE_GRACE_S
    poll_s: float = POLL_S
    series: str = SERIES_B
    tree: str = DEFAULT_TREE

    def case_options(self) -> Tuple[str, ...]:
        """--series and --tree for r_case.py and r_summary.py: only series
        S has them, so the B and E command lines stay as they were."""
        if self.series != SERIES_S:
            return ()
        return ("--series", SERIES_S, "--tree", self.tree)


class SeriesState:
    """The mutable state of one series: stop request and running case."""

    def __init__(self) -> None:
        self.stop_requested = False
        self.forwarded = False
        self.case: Optional[subprocess.Popen] = None
        self.exit = EXIT_OK

    def handler(self, _signum: int, _frame: Optional[FrameType]) -> None:
        self.stop_requested = True
        if self.case is not None and not self.forwarded and \
                self.case.poll() is None:
            self.forwarded = True
            self.case.send_signal(signal.SIGTERM)


@dataclass(frozen=True)
class RunEnd:
    exit: int
    result: str
    reason: str
    placement: str
    registered_tids_ok: str = NA
    scx_changes_before_stop: str = NA


class Series:
    def __init__(self, device: str, deps: SeriesDeps,
                 state: SeriesState) -> None:
        self.device = device
        self.deps = deps
        self.state = state
        self.paths: Paths = paths_for(deps.home, deps.tree)

    def line(self, event: str, **keys: object) -> None:
        parts = [event, f"t={self.deps.clock.wall():.3f}"]
        parts += [f"{key}={value}" for key, value in keys.items()]
        self.deps.emit(" ".join(parts))

    def show(self, path: Path) -> str:
        return show_path(path, self.paths.home)

    def chown(self, path: Path) -> None:
        ids = self.deps.sudo_ids
        if ids is not None and self.deps.euid == 0 and path.exists():
            self.deps.chown(path, ids[0], ids[1])

    def stop(self, reason: str, code: int, **keys: object) -> int:
        self.line("series_stop", reason=reason, **keys)
        return code

    # ------------------------------------------------------------- R6-0

    def r6_0_items(self) -> List[Tuple[str, str, Tuple[str, ...]]]:
        device = self.deps.config.devices[self.device]
        items = []
        for set_name in device.old_sets:
            runs = OLD_BPFSTATS_RUNS if set_name == OLD_BPFSTATS_SET \
                else OLD_RUNS
            both = set_name.endswith(BOTH_SUFFIX) or \
                set_name == OLD_BPFSTATS_SET
            modes = ("tt", "cbs") if both else ("tt",)
            items += [(set_name, run, modes) for run in runs]
        return items

    def r6_0_one(self, file: Path, set_name: str, run: str, mode: str,
                 errors_log: IO[str]) -> Optional[str]:
        """Status of one gpdata_events call; None if skipped (exists)."""
        out = self.paths.r6_0 / f"{set_name}_{run}_{mode}.txt"
        try:
            handle = open(out, "x", encoding="utf-8")
        except FileExistsError:
            self.line("r6_0", set=set_name, run=run, mode=mode,
                      skipped="exists")
            return None
        with handle:
            argv = (self.deps.python,
                    str(self.paths.tools_dir / "gpdata_events.py"),
                    str(file), "--mode", mode, "--discard-s", DISCARD_S)
            errors_log.flush()
            status = self.deps.run_as(argv, handle, errors_log,
                                      self.deps.config.limits.stats_tool_s,
                                      self.deps.sudo_ids)
        self.chown(out)
        self.line("r6_0", set=set_name, run=run, mode=mode, files=1,
                  exit=status, out=self.show(out))
        return status

    def r6_0(self) -> None:
        counts = {"items": 0, "errors": 0, "skipped": 0}
        errors_path = self.paths.r6_0 / ERRORS_LOG
        with open(errors_path, "a", encoding="utf-8") as errors_log:
            for set_name, run, modes in self.r6_0_items():
                files = sorted((self.paths.old_logs / set_name / run)
                               .glob("*.gpdata"))
                if len(files) != 1:
                    self.line("r6_0", set=set_name, run=run,
                              files=len(files), skipped=1)
                    counts["skipped"] += 1
                    continue
                for mode in modes:
                    status = self.r6_0_one(files[0], set_name, run, mode,
                                           errors_log)
                    key = "skipped" if status is None else "items"
                    counts[key] += 1
                    counts["errors"] += int(status not in (None, "0"))
        self.chown(errors_path)
        self.line("r6_0_done", **counts)

    # ------------------------------------------------------------- runs

    def outer_limit(self, case_name: str) -> float:
        case = self.deps.config.cases[case_name]
        return self.deps.outer_margin_s + case.window_s + \
            self.deps.config.limits.settle_s

    def wait_case(self, process: subprocess.Popen, limit_s: float) -> int:
        done = wait_until(lambda: process.poll() is not None, lambda: None,
                          limit_s, self.deps.clock, self.deps.poll_s)
        if done.ok:
            return process.returncode
        process.send_signal(signal.SIGTERM)
        ended = wait_until(lambda: process.poll() is not None, lambda: None,
                           self.deps.case_grace_s, self.deps.clock,
                           self.deps.poll_s)
        if not ended.ok:
            process.kill()
            process.wait()
        return -1

    def run_one(self, case_name: str, rep: int, console: Path) -> int:
        argv = [self.deps.python, str(self.paths.tools_dir / "r_case.py"),
                "--device", self.device, "--case", case_name,
                "--rep", str(rep), *self.deps.case_options()]
        with open(console, "x", encoding="utf-8") as out:
            self.state.case = subprocess.Popen(
                argv, stdout=out, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, start_new_session=True,
                env=dict(self.deps.base_env))
            self.state.forwarded = False
            try:
                return self.wait_case(self.state.case,
                                      self.outer_limit(case_name))
            finally:
                self.state.case = None
                self.chown(console)


def read_result(path: Path) -> Dict[str, str]:
    values: Dict[str, str] = {}
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError:
        return values
    for line in lines:
        key, sep, value = line.partition("=")
        if sep:
            values[key] = value
    return values


def placement_flags(values: Mapping[str, str]) -> str:
    flags = ""
    for label in LABELS:
        value = values.get(f"placement_{label}_ok", "")
        flags += value if value in ("0", "1") else "n"
    return flags


def run_end_of(code: int, values: Mapping[str, str]) -> RunEnd:
    return RunEnd(code, values.get("result", NA), values.get("reason", NA),
                  placement_flags(values),
                  values.get("registered_tids_ok", NA),
                  values.get("scx_changes_before_stop", NA))


def smoke_ok(end: RunEnd) -> bool:
    """The smoke rule (C-2, bundle B C9): completed with exit 0, every
    placement snapshot good, the registered tids right and no scheduler
    change before the stop path."""
    return (end.exit == EXIT_OK and end.result == "completed"
            and end.placement == SMOKE_PLACEMENT
            and end.registered_tids_ok == SMOKE_TIDS_OK
            and end.scx_changes_before_stop == SMOKE_SCX_CHANGES)


def rule(case_name: str, end: RunEnd, errors_in_row: int,
         interrupted: bool = False
         ) -> Tuple[Optional[Tuple[str, int]], int]:
    """(stop reason and series exit, or None; new errors-in-a-row).

    Order: case timeout, dirty (exit 4), a stop request of the operator,
    the smoke rule (C-2), then the exit code rules of runner.md 7.4.
    """
    if end.exit == -1:
        return ("case_timeout", EXIT_DIRTY), errors_in_row
    if end.exit == EXIT_DIRTY:
        return ("dirty", EXIT_DIRTY), errors_in_row
    if interrupted:
        return ("interrupted", EXIT_ERROR), errors_in_row
    if case_name in SMOKE_CASES and not smoke_ok(end):
        return ("smoke_failed", EXIT_DIRTY), errors_in_row
    if end.exit == 0:
        return None, 0
    if end.exit == 1:
        if errors_in_row + 1 >= TWO_ERRORS:
            return ("two_errors_in_a_row", EXIT_ERROR), errors_in_row + 1
        return None, errors_in_row + 1
    return STOP_OF_EXIT.get(end.exit, (f"case_exit_{end.exit}",
                                       EXIT_DIRTY)), errors_in_row


def run_list(series: Series) -> int:
    runs = series_for(series.deps.config, series.device, series.deps.series)
    errors_in_row = 0
    for index, (case_name, rep) in enumerate(runs, start=1):
        if series.state.stop_requested:
            return series.stop("interrupted", EXIT_ERROR)
        name = run_name(series.device, case_name, rep, series.deps.tree)
        console = series.paths.runs / f"{name}{CONSOLE_SUFFIX}"
        if console.exists():
            return series.stop("console_exists", EXIT_NOT_STARTED,
                               path=series.show(console))
        series.line("run_start", index=f"{index}/{len(runs)}",
                    case=case_name, rep=rep)
        code = series.run_one(case_name, rep, console)
        end = run_end_of(code, read_result(series.paths.runs / name /
                                           "result.txt"))
        shown = 4 if code == -1 else code
        series.line("run_end", case=case_name, rep=rep, exit=shown,
                    result=end.result, reason=end.reason,
                    placement=end.placement, console=series.show(console))
        stop, errors_in_row = rule(case_name, end, errors_in_row,
                                   series.state.stop_requested)
        if stop is not None:
            return series.stop(stop[0], stop[1])
    if series.state.stop_requested:
        return series.stop("interrupted", EXIT_ERROR)
    return EXIT_OK


def summary_name(device: str, series_name: str,
                 commit7: str = SOURCE_TREES[DEFAULT_TREE].commit7) -> str:
    """summary_<d>.txt for series B (as before), summary_<d>_<S>.txt for
    series D and E, so that it does not meet the B summary, and
    summary_<d>_S_<commit7>.txt for series S, one per source tree."""
    if series_name == SERIES_B:
        return f"summary_{device}.txt"
    if series_name == SERIES_S:
        return f"summary_{device}_{series_name}_{commit7}.txt"
    return f"summary_{device}_{series_name}.txt"


def write_summary(series: Series) -> None:
    out = series.paths.out / summary_name(
        series.device, series.deps.series,
        SOURCE_TREES[series.deps.tree].commit7)
    try:
        handle = open(out, "x", encoding="utf-8")
    except FileExistsError:
        series.deps.emit("summary skipped=exists")
        return
    with handle:
        argv = (series.deps.python,
                str(series.paths.tools_dir / "r_summary.py"),
                "--device", series.device, "--series", series.deps.series,
                *series.deps.case_options()[2:])
        status = run_as_user(argv, handle, sys.stderr,
                             series.deps.config.limits.stats_tool_s, None,
                             series.deps.base_env)
    series.chown(out)
    series.line("summary", exit=status, out=series.show(out))


def preflight(series: Series) -> Optional[int]:
    deps = series.deps
    if deps.euid != 0 or not deps.sudo_user:
        return series.stop("not_root", EXIT_NOT_STARTED)
    needed = (series.paths.runs,) + ((series.paths.r6_0,) if RUN_R6_0
                                     else ())
    for directory in needed:
        if not directory.is_dir():
            return series.stop("missing_dir", EXIT_NOT_STARTED,
                               path=series.show(directory))
    return None


def _locked_series(series: Series) -> int:
    try:
        fd = os.open(series.paths.series_lock, os.O_RDWR | os.O_CREAT,
                     LOCK_MODE)
    except OSError as exc:
        return series.stop("series_lock_unreadable", EXIT_NOT_STARTED,
                           error=type(exc).__name__)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return series.stop("series_lock_held", EXIT_NOT_STARTED)
        if RUN_R6_0:
            series.r6_0()
        series.state.exit = run_list(series)
        write_summary(series)
        series.chown(series.paths.series_lock)
        series.chown(series.paths.lock)
        return series.state.exit
    finally:
        os.close(fd)


def run_series(device: str, deps: SeriesDeps) -> int:
    """The series of one device; the last emitted line is series_done."""
    state = SeriesState()
    series = Series(device, deps, state)
    previous = {number: signal.signal(number, state.handler)
                for number in STOP_SIGNALS}
    code = EXIT_ERROR
    try:
        code = preflight(series) or _locked_series(series)
    except Exception as exc:  # the operator must see series_done
        series.line("series_error", error=f"{type(exc).__name__}: {exc}")
        code = max(state.exit, EXIT_ERROR)
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
        deps.emit(f"series_done exit={code}")
    return code


def real_series_deps(home: Path, environ: Mapping[str, str],
                     series_name: str = SERIES_B,
                     tree: str = DEFAULT_TREE) -> SeriesDeps:
    def sudo_ids() -> Optional[Tuple[int, int]]:
        try:
            return int(environ["SUDO_UID"]), int(environ["SUDO_GID"])
        except (KeyError, ValueError):
            return None

    return SeriesDeps(
        home=home, euid=os.geteuid(), sudo_user=environ.get("SUDO_USER"),
        sudo_ids=sudo_ids(), python=sys.executable, config=DEFAULT_CONFIG,
        clock=REAL_CLOCK, chown=os.chown,
        base_env={**environ, NO_BYTECODE_KEY: NO_BYTECODE_VALUE},
        emit=lambda line: print(line, flush=True), run_as=run_as_user,
        series=series_name, tree=tree)


def parse_arguments(argv: Sequence[str]) -> argparse.Namespace:
    """The arguments; SystemExit on a usage error."""
    parser = argparse.ArgumentParser(
        description="Run series B (default), D, E or S of one device.")
    parser.add_argument("--device", required=True)
    parser.add_argument("--series", default=SERIES_B,
                        choices=sorted(ALL_SERIES))
    parser.add_argument("--tree", default=DEFAULT_TREE,
                        choices=sorted(SOURCE_TREES))
    return parser.parse_args(argv)


def _usage(args: argparse.Namespace) -> Optional[str]:
    if args.device not in DEFAULT_CONFIG.devices:
        return usage_error(DEFAULT_CONFIG, args.device, '', 1)
    if args.tree != DEFAULT_TREE and args.series != SERIES_S:
        return f"tree {args.tree} is only for series {SERIES_S}"
    return None


def main(argv: Optional[Sequence[str]] = None) -> int:
    try:
        args = parse_arguments(sys.argv[1:] if argv is None else argv)
    except SystemExit:
        print(f"series_done exit={EXIT_USAGE}", flush=True)
        return EXIT_USAGE
    error = _usage(args)
    if error is not None:
        print(f"error: {error}", file=sys.stderr)
        print(f"series_done exit={EXIT_USAGE}", flush=True)
        return EXIT_USAGE
    environ = dict(os.environ)
    user = environ.get("SUDO_USER")
    try:
        home = Path(pwd.getpwnam(user).pw_dir) if user else Path.home()
    except KeyError:
        home = Path.home()
    return run_series(args.device,
                      real_series_deps(home, environ, args.series, args.tree))


if __name__ == "__main__":
    sys.exit(main())
