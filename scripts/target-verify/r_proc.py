# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Processes of the bundle R case runner (runner.md 6.2): start a child with
its two pipes, stamp every line it writes into its log, wait for a
condition with a limit, stop a child with a signal ladder, send a child
one signal, and run a short tool with a limit.

Log line format (runner.md 1.2, the stage-1 format of run_cases.sh:16):
    <unix seconds, 6 decimals><space><the line as received>\\n
stdout and stderr of a child are two pipes written into one log file, so
that a line written in pieces to one stream stays whole. One reader thread
serves every pipe; it never stops reading, so no child blocks on a full
pipe. Bytes are kept as received; readers decode UTF-8 with "replace".
"""

from __future__ import annotations

import os
import queue
import re
import selectors
import shlex
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import (IO, Callable, Dict, List, Mapping, Optional, Sequence,
                    Tuple)

READ_CHUNK = 65536
WAKE_BYTE = b"w"
STAMP_RE = re.compile(r"^(\d+\.\d{6}) (.*)$")
NEWLINE = b"\n"
SIGNAL_NONE = "none"
KILLED_TOOL_WAIT_S = 5.0


@dataclass(frozen=True)
class Clock:
    wall: Callable[[], float]
    mono: Callable[[], float]
    sleep: Callable[[float], None]


REAL_CLOCK = Clock(wall=time.time, mono=time.monotonic, sleep=time.sleep)


@dataclass(frozen=True)
class ChildSpec:
    label: str
    argv: Tuple[str, ...]
    cwd: Path
    extra_env: Tuple[Tuple[str, str], ...]
    log_path: Path


@dataclass(frozen=True)
class Child:
    label: str
    popen: subprocess.Popen
    log_path: Path
    start_unix: float


def stamp(t: float, raw: bytes) -> bytes:
    return b"%.6f " % t + raw + NEWLINE


def split_lines(pending: bytes,
                chunk: bytes) -> Tuple[Tuple[bytes, ...], bytes]:
    """Complete lines of pending + chunk, and the partial tail."""
    parts = (pending + chunk).split(NEWLINE)
    return tuple(parts[:-1]), parts[-1]


def parse_stamped(line: str) -> Optional[Tuple[float, str]]:
    match = STAMP_RE.match(line)
    if match is None:
        return None
    return float(match.group(1)), match.group(2)


def signal_name(number: int) -> str:
    try:
        return signal.Signals(number).name
    except ValueError:
        return str(number)


def _open_append(path: Path) -> IO[bytes]:
    return open(path, "ab")


@dataclass
class _Counts:
    lines: int = 0
    partial: int = 0
    write_errors: int = 0
    open_pipes: int = 0
    out: Optional[IO[bytes]] = None


@dataclass
class _Pipe:
    label: str
    pipe: IO[bytes]
    pending: bytes = field(default=b"")


class LineReader(threading.Thread):
    """One daemon thread; reads every registered pipe and writes stamped
    lines into the log file of the pipe's child."""

    def __init__(self, wall: Callable[[], float], poll_s: float,
                 opener: Callable[[Path], IO[bytes]] = _open_append) -> None:
        super().__init__(name="r_proc-reader", daemon=True)
        self._wall = wall
        self._poll_s = poll_s
        self._opener = opener
        self._queue: "queue.Queue[Tuple[str, Sequence[IO[bytes]], Path]]" = \
            queue.Queue()
        self._wake_r, self._wake_w = os.pipe()
        self._stop_flag = threading.Event()
        self._wake_lock = threading.Lock()
        self._wake_open = True
        self._counts: Dict[str, _Counts] = {}
        self._pipes: Dict[int, _Pipe] = {}
        self.error: Optional[str] = None

    def add(self, label: str, pipes: Sequence[IO[bytes]],
            log_path: Path) -> None:
        """Thread safe: the reader thread registers the pipes itself."""
        self._queue.put((label, tuple(pipes), log_path))
        self._wake()

    def stop(self, join_s: float) -> bool:
        """Finish once every pipe reached its end; False if still alive."""
        self._stop_flag.set()
        self._wake()
        self.join(join_s)
        return not self.is_alive()

    def _wake(self) -> None:
        with self._wake_lock:
            if self._wake_open:
                os.write(self._wake_w, WAKE_BYTE)

    def report(self) -> Tuple[Tuple[str, str], ...]:
        keys: List[Tuple[str, str]] = []
        for label, counts in self._counts.items():
            keys += [(f"{label}_log_lines", str(counts.lines)),
                     (f"{label}_partial_last_line", str(counts.partial)),
                     (f"{label}_write_errors", str(counts.write_errors))]
        if self.error is not None:
            keys.append(("reader_error", self.error))
        return tuple(keys)

    def run(self) -> None:
        selector = selectors.DefaultSelector()
        try:
            selector.register(self._wake_r, selectors.EVENT_READ)
            self._loop(selector)
        except Exception as exc:  # reported; the stop path ends the run
            self.error = f"{type(exc).__name__}: {exc}"
        finally:
            selector.close()
            self._close_all()

    def _loop(self, selector: selectors.BaseSelector) -> None:
        while True:
            self._register_new(selector)
            if self._stop_flag.is_set() and not self._pipes \
                    and self._queue.empty():
                return
            for key, _ in selector.select(timeout=self._poll_s):
                if key.fileobj == self._wake_r:
                    os.read(self._wake_r, READ_CHUNK)
                else:
                    self._read_one(selector, key.fd)

    def _register_new(self, selector: selectors.BaseSelector) -> None:
        while not self._queue.empty():
            label, pipes, log_path = self._queue.get_nowait()
            counts = self._counts.setdefault(label, _Counts())
            try:
                counts.out = self._opener(log_path)
            except OSError:
                counts.out = None
            for pipe in pipes:
                counts.open_pipes += 1
                self._pipes[pipe.fileno()] = _Pipe(label, pipe)
                selector.register(pipe.fileno(), selectors.EVENT_READ)

    def _read_one(self, selector: selectors.BaseSelector, fd: int) -> None:
        entry = self._pipes[fd]
        data = os.read(fd, READ_CHUNK)
        if data:
            lines, entry.pending = split_lines(entry.pending, data)
            self._write(entry.label, lines, False)
            return
        if entry.pending:
            self._write(entry.label, (entry.pending,), True)
        selector.unregister(fd)
        entry.pipe.close()
        del self._pipes[fd]
        counts = self._counts[entry.label]
        counts.open_pipes -= 1
        if counts.open_pipes == 0 and counts.out is not None:
            counts.out.close()
            counts.out = None

    def _write(self, label: str, lines: Sequence[bytes],
               partial: bool) -> None:
        if not lines:
            return
        counts = self._counts[label]
        now = self._wall()
        try:
            if counts.out is None:
                raise OSError("log file is not open")
            counts.out.write(b"".join(stamp(now, raw) for raw in lines))
            counts.out.flush()
        except (OSError, ValueError):
            counts.write_errors += len(lines)
            return
        counts.lines += len(lines)
        counts.partial += int(partial)

    def _close_all(self) -> None:
        for entry in self._pipes.values():
            entry.pipe.close()
        for counts in self._counts.values():
            if counts.out is not None:
                counts.out.close()
        with self._wake_lock:
            self._wake_open = False
            os.close(self._wake_r)
            os.close(self._wake_w)


def start_child(spec: ChildSpec, base_env: Mapping[str, str],
                reader: LineReader, wall: Callable[[], float],
                popen: Callable[..., subprocess.Popen] = subprocess.Popen
                ) -> Child:
    """Start one child in a new session; its log must not exist yet."""
    with open(spec.log_path, "xb"):
        pass
    env = dict(base_env)
    env.update(dict(spec.extra_env))
    process = popen(list(spec.argv), cwd=str(spec.cwd), env=env,
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, close_fds=True,
                    start_new_session=True)
    started = wall()
    reader.add(spec.label, (process.stdout, process.stderr), spec.log_path)
    return Child(spec.label, process, spec.log_path, started)


def read_stamped(path: Path, offset: int
                 ) -> Tuple[Tuple[Tuple[float, str], ...], int]:
    """New complete stamped lines from offset, and the new offset."""
    try:
        with open(path, "rb") as source:
            source.seek(offset)
            data = source.read()
    except OSError:
        return (), offset
    end = data.rfind(NEWLINE) + 1
    text = data[:end].decode("utf-8", errors="replace")
    parsed = (parse_stamped(line) for line in text.splitlines())
    return tuple(p for p in parsed if p is not None), offset + end


@dataclass(frozen=True)
class WaitResult:
    ok: bool
    reason: str
    waited_s: float


def wait_until(ready: Callable[[], bool], abort: Callable[[], Optional[str]],
               limit_s: float, clock: Clock, poll_s: float) -> WaitResult:
    """abort() first, then ready(), every poll_s until limit_s."""
    start = clock.mono()
    while True:
        waited = clock.mono() - start
        reason = abort()
        if reason:
            return WaitResult(False, reason, waited)
        if ready():
            return WaitResult(True, "ok", waited)
        if waited >= limit_s:
            return WaitResult(False, "timeout", waited)
        clock.sleep(poll_s)


@dataclass(frozen=True)
class StopStep:
    sig: int
    wait_s: float


@dataclass(frozen=True)
class StopOutcome:
    last_signal: str
    stop_s: Optional[float]
    exit_status: Optional[int]
    signals_sent: Tuple[str, ...]


def _wait_exit(process: subprocess.Popen, wait_s: float, clock: Clock,
               poll_s: float) -> bool:
    start = clock.mono()
    while process.poll() is None:
        if clock.mono() - start >= wait_s:
            return False
        clock.sleep(poll_s)
    return True


def stop_child(child: Child, ladder: Sequence[StopStep], clock: Clock,
               poll_s: float) -> StopOutcome:
    """Signal by signal until the child ends; never signals an ended one."""
    process = child.popen
    if process.poll() is not None:
        return StopOutcome(SIGNAL_NONE, None, process.returncode, ())
    sent: List[str] = []
    first_sent: Optional[float] = None
    for step in ladder:
        if process.poll() is not None:
            break
        try:
            process.send_signal(step.sig)
        except ProcessLookupError:
            break
        sent.append(signal_name(step.sig))
        first_sent = clock.mono() if first_sent is None else first_sent
        if _wait_exit(process, step.wait_s, clock, poll_s):
            break
    status = process.poll()
    stop_s = None
    if status is not None and first_sent is not None:
        stop_s = clock.mono() - first_sent
    return StopOutcome(sent[-1] if sent else SIGNAL_NONE, stop_s, status,
                       tuple(sent))


def signal_child(child: Optional[Child], sig: int) -> Optional[str]:
    """Send one signal to a child that runs; None when it was sent, else
    the reason. Never raises for a child that is not there."""
    if child is None:
        return "not_started"
    status = child.popen.poll()
    if status is not None:
        return f"exited_status_{status}"
    try:
        child.popen.send_signal(sig)
    except OSError as exc:
        return f"{type(exc).__name__}: {exc.strerror or exc}"
    return None


@dataclass(frozen=True)
class ToolOutcome:
    status: str
    ok: bool


def kill_group(process: "subprocess.Popen[bytes]") -> None:
    """SIGKILL the tool's whole process group (it leads its own session),
    so that commands it started (ss, dmesg, bpftool) end with it."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        process.kill()
    try:
        process.wait(KILLED_TOOL_WAIT_S)
    except subprocess.TimeoutExpired:
        pass


def _run_limited(argv: Sequence[str], cwd: Path, env: Mapping[str, str],
                 stdout: IO[str], stderr: IO[str], limit_s: float) -> int:
    """The tool's exit status; raises TimeoutExpired after killing it."""
    process = subprocess.Popen(list(argv), cwd=str(cwd), env=dict(env),
                               stdin=subprocess.DEVNULL, stdout=stdout,
                               stderr=stderr, start_new_session=True)
    try:
        return process.wait(limit_s)
    except subprocess.TimeoutExpired:
        kill_group(process)
        raise


def run_tool(argv: Sequence[str], cwd: Path, env: Mapping[str, str],
             stdout_path: Optional[Path], tools_log: IO[str], limit_s: float,
             show: Callable[[str], str]) -> ToolOutcome:
    """Run a short tool; stdout to a new file (or tools.log), stderr to
    tools.log; a "--- <command>" line first. A tool that passes limit_s
    is killed together with every process of its group."""
    tools_log.write(f"--- {show(shlex.join(argv))}\n")
    tools_log.flush()
    try:
        out = open(stdout_path, "x") if stdout_path else None
        try:
            status = _run_limited(argv, cwd, env, out or tools_log,
                                  tools_log, limit_s)
        finally:
            if out is not None:
                out.close()
    except subprocess.TimeoutExpired:
        return ToolOutcome(f"timeout_after_{limit_s:g}s", False)
    except OSError as exc:
        return ToolOutcome(f"not_started_{type(exc).__name__}", False)
    return ToolOutcome(str(status), status == 0)
