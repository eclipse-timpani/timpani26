# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Run state and signal handling of the bundle R case runner (runner.md
6.11, 6.13).

RunContext is the one mutable holder of a run: the started children, the
snapshots, the flags of the steps and the result. SignalGate turns the
first SIGINT, SIGTERM or SIGHUP into an Interrupted exception while the
run may be interrupted; later signals, and signals during the stop path,
are only recorded (late_signal). While a child is being started (critical
section) the exception is held back until the child is in the context, so
that the stop path knows every process it must stop.
"""

from __future__ import annotations

import contextlib
import signal
from pathlib import Path
from types import FrameType
from typing import (IO, Callable, Dict, Iterator, List, Mapping, Optional,
                    Sequence, Set, Tuple)

from r_case_deps import Deps
from r_case_record import Commands, EventLog, Record, show_text
from r_config import (DEFAULT_OPTIONS, OPEN_2_TASKS_ON_PAIR, Build, Case,
                      Device, Layout, Limits, Paths, RunOptions)
from r_place import Snapshot, SnapshotCheck
from r_place_report import Registrations
from r_proc import Child, ChildSpec, LineReader, signal_name, start_child

STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
Handler = Callable[[int, Optional[FrameType]], None]


def tasks_on_pair(case: Case) -> bool:
    """tt_task and cbs_task on both task CPUs (OPEN-2), unless the case
    pins each one to its own CPU (bundle B D3)."""
    return OPEN_2_TASKS_ON_PAIR and not case.pin_exact


class Interrupted(Exception):
    """The runner got one of STOP_SIGNALS."""


class SetupFailed(Exception):
    """A start step missed its condition; label = the result reason."""

    def __init__(self, label: str, detail: str) -> None:
        super().__init__(f"{label}: {detail}")
        self.label = label
        self.detail = detail


class SignalGate:
    """First stop signal -> Interrupted (or held while starting a child);
    later signals and signals after disarm() -> recorded only."""

    def __init__(self) -> None:
        self.first: Optional[str] = None
        self.pending: Optional[str] = None
        self.late: List[str] = []
        self._raising = False
        self._disarmed = False
        self._depth = 0

    def install(self) -> Dict[int, object]:
        return {number: signal.signal(number, self.handler)
                for number in STOP_SIGNALS}

    @staticmethod
    def restore(previous: Mapping[int, object]) -> None:
        for number, handler in previous.items():
            signal.signal(number, handler)

    def handler(self, signum: int, _frame: Optional[FrameType]) -> None:
        name = signal_name(signum)
        if self._disarmed or self.first is not None:
            self.late.append(name)
            return
        self.first = name
        if self._raising and self._depth == 0:
            raise Interrupted(name)
        self.pending = name

    def _raise_pending(self) -> None:
        if self.pending is not None and not self._disarmed:
            name, self.pending = self.pending, None
            raise Interrupted(name)

    @contextlib.contextmanager
    def section(self) -> Iterator[None]:
        """Code in here may be interrupted."""
        self._raise_pending()
        self._raising = True
        try:
            yield
        finally:
            self._raising = False

    @contextlib.contextmanager
    def critical(self) -> Iterator[None]:
        """Hold an Interrupted back until the block is done."""
        self._depth += 1
        try:
            yield
        finally:
            self._depth -= 1
        if self._depth == 0 and self._raising:
            self._raise_pending()

    def disarm(self) -> None:
        """From now on signals are only recorded (stop path)."""
        self._disarmed = True
        if self.pending is not None:
            self.late.append(self.pending)
            self.pending = None


class RunContext:
    """Everything a run has started and found; passed to every step."""

    def __init__(self, deps: Deps, case: Case, rep: int, device: Device,
                 build: Build, layout: Layout, paths: Paths, run_dir: Path,
                 files: "RunFiles", gate: SignalGate,
                 options: RunOptions = DEFAULT_OPTIONS) -> None:
        self.deps = deps
        self.case = case
        self.rep = rep
        self.device = device
        self.build = build
        self.layout = layout
        self.paths = paths
        self.options = options
        self.run_dir = run_dir
        self.limits: Limits = deps.config.limits
        self.record: Record = files.record
        self.events: EventLog = files.events
        self.commands: Commands = files.commands
        self.tools_log: IO[str] = files.tools_log
        self.gate = gate
        self.open2 = tasks_on_pair(case)
        self.reader = LineReader(deps.clock.wall, self.limits.poll_s)
        self.children: Dict[str, Child] = {}
        self.roles: Dict[str, int] = {}
        self.pids: Dict[str, int] = {}
        self.snapshots: List[Snapshot] = []
        self.checks: List[SnapshotCheck] = []
        self.registrations: Optional[Registrations] = None
        self.cgroup_created = False
        self.t0: Optional[float] = None
        self.window: Optional[Tuple[float, float]] = None
        self.stop_sent_unix: Optional[float] = None
        self.tool_errors = 0
        self.noted_exits: Set[str] = set()
        self.left: Tuple[str, ...] = ()
        self.cleanup_failed: List[str] = []
        self.result = "error"
        self.reason = "none"
        self.trace: Optional[object] = None   # r_case_trace.TraceState

    # ------------------------------------------------------------ helpers

    def show(self, text: str) -> str:
        return show_text(text, self.paths.home)

    def note(self, key: str, value: object) -> None:
        self.record.note(key, value)

    def wall(self) -> float:
        return self.deps.clock.wall()

    def run_file(self, name: str) -> Path:
        return self.run_dir / name

    def start(self, label: str, argv: Sequence[str], cwd: Path,
              extra_env: Tuple[Tuple[str, str], ...] = (),
              log_name: Optional[str] = None) -> Child:
        """Start one child; it is in self.children before any interrupt."""
        spec = ChildSpec(label, tuple(argv), cwd, extra_env,
                         self.run_file(log_name or f"{label}.log"))
        with self.gate.critical():
            self.commands.add(label, cwd, argv)
            child = start_child(spec, self.deps.base_env, self.reader,
                                self.deps.clock.wall)
            self.children[label] = child
            self.note(f"{label}_pid", child.popen.pid)
            self.note(f"{label}_start_unix", f"{child.start_unix:.3f}")
        return child

    def exited(self, label: str) -> Optional[int]:
        """Exit status of a started child, None if running or not started."""
        child = self.children.get(label)
        return None if child is None else child.popen.poll()

    def ours(self) -> Mapping[str, Tuple[int, int]]:
        """role -> (pid, tid) of our threads, for the snapshots."""
        owner = {"tt_task": "producer", "producer_main": "producer",
                 "producer_tx": "producer", "cbs_task": "consumer",
                 "consumer_main": "consumer", "consumer_rx": "consumer",
                 "consumer_log": "consumer"}
        return {role: (self.pids[owner[role]], tid)
                for role, tid in self.roles.items()}


class RunFiles:
    """The record files of a run directory, opened exclusively."""

    def __init__(self, run_dir: Path, wall: Callable[[], float],
                 echo: Callable[[str], None], home: Path) -> None:
        self._files: List[IO[str]] = []
        try:
            self.record = Record(self._open(run_dir / "result.txt"), echo)
            self.events = EventLog(self._open(run_dir / "runner.log"), wall)
            self.commands = Commands(self._open(run_dir / "commands.txt"),
                                     wall, lambda text: show_text(text, home))
            self.tools_log = self._open(run_dir / "tools.log")
        except OSError:
            self.close()
            raise

    def _open(self, path: Path) -> IO[str]:
        handle = open(path, "x", encoding="utf-8")
        self._files.append(handle)
        return handle

    def close(self) -> None:
        for handle in self._files:
            handle.close()
