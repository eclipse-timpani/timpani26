#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Start one timpani-n alone for a short time, stop it, and keep the record.

The check answers three questions about one build on one kernel: does the
kernel accept the BPF programs, does the backup replenisher start, and does
the scheduler attach and detach cleanly. No timpani-o, no example and no
workload is needed: timpani-n is pointed at a local port where nothing
listens, so it receives no table and registers no task.

THIS TOOL CHANGES THE SYSTEM while it runs: timpani-n attaches its BPF
scheduler and, as always without a table, runs one SCHED_FIFO 99 thread
(the idle poll of its TimerMaster) that wakes every millisecond. Do not run
it while a measurement runs on the same machine.

It starts nothing unless all of these hold:
  - /sys/kernel/sched_ext/state reads "disabled",
  - no process named timpani-n runs,
  - nothing accepts a connection on the port timpani-n is pointed at,
  - scx_watch.py has written its first sample.

Steps: environment report, start of scx_watch.py, start of timpani-n, wait
--run-s, environment report, SIGINT to timpani-n, wait until it ends (at
most --stop-wait-s; timpani-n needs up to about 30 s here, because it
finishes a reconnect wait first), wait until sched_ext reads "disabled",
stop of scx_watch.py, environment report, timpani_log_stats.py.

Once timpani-n is started the tool always tries to stop it: also when a
step fails, and when the tool gets SIGINT, SIGTERM or SIGHUP. It sends
SIGINT once and never another signal; a timpani-n that does not end is
left running and reported.

Files in the new directory given with --out:
  load_check.txt   what the tool did, one "key=value" per line; the last
                   line is result=<word>
  n.log            output of timpani-n
  n_stats.txt      timpani_log_stats.py of n.log
  scx.txt          scx_watch.py record
  env_before.txt, env_running.txt, env_after.txt   env_report.sh reports
  tools.log        what the other tools printed

Result words and exit status:
  completed      0  timpani-n ran --run-s and ended after SIGINT
  exited_early   0  timpani-n ended by itself with an exit status (for
                    example: the BPF programs were not loaded)
  crashed        1  timpani-n was ended by a signal it did not get from
                    this tool
  interrupted    1  the tool got a signal; timpani-n was stopped
  error          1  a step of the tool failed; timpani-n was stopped
  not_started    3  nothing was started (reason=...)
  still_running  4  timpani-n did not end; it is left running
Exit status 2 is wrong usage. Whatever the word, the line
timpani_n_left_running=1 and exit status 4 mean that timpani-n still runs.

Run it with sudo, and keep the search path of the tools:
    sudo env "PATH=$PATH" python3 load_check.py --build <timpani-n build>
        --repo <source tree> --out <new directory>

LOAD_CHECK_SYSROOT=<dir> makes the tool and the tools it starts read
<dir>/proc and <dir>/sys. It exists for the tests only: the record states
it, and the tool refuses it when it runs as root.
"""

from __future__ import annotations

import argparse
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, IO, Mapping, Optional, Sequence, Tuple

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_NOT_STARTED = 3
EXIT_STILL_RUNNING = 4

RECORD_VERSION = 1
SYSROOT_VARIABLE = "LOAD_CHECK_SYSROOT"
CHILD_SYSROOT_VARIABLES = ("ENV_REPORT_SYSROOT", "SCX_WATCH_SYSROOT")
TOOLS_DIR = Path(__file__).resolve().parent
NODE_PROGRAM = "timpani-n"
STATE_DISABLED = "disabled"
MISSING = "-"
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
EXIT_OF_RESULT = {"completed": EXIT_OK, "exited_early": EXIT_OK,
                  "not_started": EXIT_NOT_STARTED,
                  "still_running": EXIT_STILL_RUNNING}
# Results after which the state of the machine is recorded once more.
RESULTS_WITH_AFTER_STEPS = ("completed", "exited_early", "crashed",
                            "still_running")

DEFAULT_RUN_S = 30.0
# timpani-n ends its reconnect wait (at most 30 s) before it exits.
DEFAULT_STOP_WAIT_S = 120.0
DEFAULT_NODE = "t26s2"
# Not the port of timpani-o (50060): timpani-n must not meet one.
DEFAULT_PORT = 50069
LOCAL_HOST = "127.0.0.1"
PORT_PROBE_TIMEOUT_S = 1.0
POLL_S = 0.1
WATCH_START_WAIT_S = 10.0
WATCH_STOP_WAIT_S = 10.0
# The kernel detaches the scheduler shortly after timpani-n has ended.
DETACH_WAIT_S = 10.0
TOOL_TIMEOUT_S = 120.0


class Interrupted(Exception):
    """The tool got one of STOP_SIGNALS."""


class Record:
    """The lines of load_check.txt; each is also printed."""

    def __init__(self, out: IO[str]) -> None:
        self._out = out

    def note(self, key: str, value: object) -> None:
        line = f"{key}={value}"
        self._out.write(line + "\n")
        self._out.flush()
        print(line, flush=True)


def read_word(path: Path) -> str:
    """The first word of a file, or "-" if it cannot be read or is empty."""
    try:
        words = path.read_text().split()
    except OSError:
        return MISSING
    return words[0] if words else MISSING


def running_node_pids(sysroot: Path) -> Tuple[int, ...]:
    """PIDs of the processes named timpani-n, from <sysroot>/proc."""
    pids = []
    for comm in sorted((sysroot / "proc").glob("[0-9]*/comm")):
        if read_word(comm) == NODE_PROGRAM:
            pids.append(int(comm.parent.name))
    return tuple(pids)


def port_has_listener(port: int) -> bool:
    try:
        socket.create_connection((LOCAL_HOST, port),
                                 timeout=PORT_PROBE_TIMEOUT_S).close()
    except OSError:
        return False
    return True


def reason_not_to_start(sysroot: Path, port: int) -> Optional[str]:
    """Why the check must not start anything, or None if it may."""
    state = read_word(sysroot / "sys/kernel/sched_ext/state")
    if state != STATE_DISABLED:
        return f"sched_ext_state_is_{state}"
    pids = running_node_pids(sysroot)
    if pids:
        return f"timpani_n_is_running_pid_{pids[0]}"
    if port_has_listener(port):
        return f"port_{port}_has_a_listener"
    return None


def owner_from_sudo(environment: Mapping[str, str]) -> Optional[Tuple[int,
                                                                     int]]:
    """(uid, gid) of the user who called sudo, or None if not known."""
    try:
        return (int(environment["SUDO_UID"]), int(environment["SUDO_GID"]))
    except (KeyError, ValueError):
        return None


def hand_over(out: Path, euid: int, environment: Mapping[str, str],
              chown: Callable[[Path, int, int], None]) -> Optional[str]:
    """Give the record to the user who called sudo.

    Returns "uid:gid" if the owner was changed, None if there was nothing
    to do. Raises OSError if a file could not be changed.
    """
    owner = owner_from_sudo(environment)
    if euid != 0 or owner is None:
        return None
    for path in [out, *sorted(out.iterdir())]:
        chown(path, owner[0], owner[1])
    return f"{owner[0]}:{owner[1]}"


def sysroot_error(environment: Mapping[str, str], euid: int) -> Optional[str]:
    """The test hook must never steer a run that can load a scheduler."""
    if environment.get(SYSROOT_VARIABLE) and euid == 0:
        return f"{SYSROOT_VARIABLE} is set; it is for the tests only"
    return None


def positive(text: str) -> float:
    value = float(text)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be greater than 0")
    return value


def port_number(text: str) -> int:
    value = int(text)
    if not 0 < value < 65536:
        raise argparse.ArgumentTypeError("must be a port number")
    return value


def node_name(text: str) -> str:
    if not text or text.split() != [text]:
        raise argparse.ArgumentTypeError("must be one word")
    return text


def parse_arguments(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Start one timpani-n alone, stop it, keep the record.")
    parser.add_argument("--build", required=True, type=Path,
                        help="build directory that holds timpani-n")
    parser.add_argument("--repo", required=True, type=Path,
                        help="source tree the build was made from")
    parser.add_argument("--out", required=True, type=Path,
                        help="new directory for the record")
    parser.add_argument("--run-s", type=positive, default=DEFAULT_RUN_S)
    parser.add_argument("--stop-wait-s", type=positive,
                        default=DEFAULT_STOP_WAIT_S)
    parser.add_argument("--node", type=node_name, default=DEFAULT_NODE)
    parser.add_argument("--port", type=port_number, default=DEFAULT_PORT)
    return parser.parse_args(argv)


def argument_error(args: argparse.Namespace) -> Optional[str]:
    binary = args.build / NODE_PROGRAM
    if not (binary.is_file() and os.access(binary, os.X_OK)):
        return f"no program {binary}"
    if not args.repo.is_dir():
        return f"no directory {args.repo}"
    if args.out.exists():
        return f"{args.out} exists; give a new directory"
    return sysroot_error(os.environ, os.geteuid())


class Check:
    """One run of the check; every step notes what it did."""

    def __init__(self, args: argparse.Namespace, record: Record,
                 tools_log: IO[str]) -> None:
        self.args = args
        self.record = record
        self.tools_log = tools_log
        self.out = args.out.resolve()
        self.binary = (args.build / NODE_PROGRAM).resolve()
        sysroot_text = os.environ.get(SYSROOT_VARIABLE, "")
        self.sysroot = Path(sysroot_text) if sysroot_text else Path("/")
        self.child_environment = {
            name: value for name, value in os.environ.items()
            if name not in CHILD_SYSROOT_VARIABLES}
        for name in CHILD_SYSROOT_VARIABLES if sysroot_text else ():
            self.child_environment[name] = sysroot_text
        self.watch: Optional[subprocess.Popen] = None
        self.node: Optional[subprocess.Popen] = None
        self.sigint_sent = False
        self.tool_errors = 0

    # ------------------------------------------------------------ tools

    def note_settings(self) -> None:
        note = self.record.note
        note("load_check_version", RECORD_VERSION)
        if self.sysroot != Path("/"):
            note("sysroot", self.sysroot)
        note("binary", self.binary)
        note("node", self.args.node)
        note("port", self.args.port)
        note("run_s", self.args.run_s)
        note("stop_wait_limit_s", self.args.stop_wait_s)
        note("euid", os.geteuid())

    def run_tool(self, label: str, command: Sequence[str],
                 stdout: Optional[IO[str]] = None) -> None:
        self.tools_log.write(f"--- {label}: {' '.join(command)}\n")
        self.tools_log.flush()
        try:
            status: object = subprocess.run(
                command, env=self.child_environment, check=False,
                stdin=subprocess.DEVNULL, stderr=self.tools_log,
                stdout=stdout if stdout is not None else self.tools_log,
                timeout=TOOL_TIMEOUT_S).returncode
        except subprocess.TimeoutExpired:
            status = f"timeout_after_{TOOL_TIMEOUT_S:.0f}s"
        except OSError as error:
            status = f"not_started_{type(error).__name__}"
        if status != 0:
            self.tool_errors += 1
        self.record.note(f"{label}_exit_status", status)

    def environment_report(self, moment: str) -> None:
        self.run_tool(f"env_{moment}", [
            "bash", str(TOOLS_DIR / "env_report.sh"),
            "-r", str(self.args.repo.resolve()),
            "-b", str(self.args.build.resolve()), "-f", str(self.binary),
            "-o", str(self.out / f"env_{moment}.txt")])

    def summarise_log(self) -> None:
        with open(self.out / "n_stats.txt", "x", encoding="utf-8") as stats:
            self.run_tool("log_stats", [
                sys.executable, str(TOOLS_DIR / "timpani_log_stats.py"),
                str(self.out / "n.log")], stdout=stats)

    # ------------------------------------------------------- scx_watch

    def start_watch(self) -> bool:
        """Start scx_watch.py; False if it wrote no first sample."""
        record_file = self.out / "scx.txt"
        self.watch = subprocess.Popen(
            [sys.executable, str(TOOLS_DIR / "scx_watch.py"),
             "--out", str(record_file)],
            env=self.child_environment, stdin=subprocess.DEVNULL,
            stdout=self.tools_log, stderr=self.tools_log)
        # The first sample must be taken before timpani-n starts.
        deadline = time.monotonic() + WATCH_START_WAIT_S
        while time.monotonic() < deadline and self.watch.poll() is None:
            if record_file.is_file() and record_file.stat().st_size > 0:
                return True
            time.sleep(POLL_S)
        return False

    def stop_watch(self) -> None:
        watch, self.watch = self.watch, None
        if watch is None:
            return
        if watch.poll() is None:
            watch.send_signal(signal.SIGTERM)
        try:
            status: object = watch.wait(timeout=WATCH_STOP_WAIT_S)
        except subprocess.TimeoutExpired:
            watch.kill()
            status = f"killed_after_{WATCH_STOP_WAIT_S:.0f}s"
        if status != 0:
            self.tool_errors += 1
        self.record.note("scx_watch_exit_status", status)

    # ------------------------------------------------------- timpani-n

    def start_node(self, log: IO[str]) -> None:
        command = [str(self.binary), "-n", self.args.node,
                   "-p", str(self.args.port), LOCAL_HOST]
        self.record.note("timpani_n_command", " ".join(command))
        self.node = subprocess.Popen(command, cwd=self.out,
                                     stdin=subprocess.DEVNULL, stdout=log,
                                     stderr=subprocess.STDOUT)
        self.record.note("timpani_n_pid", self.node.pid)
        self.record.note("started_unix", f"{time.time():.3f}")

    def stop_node(self) -> bool:
        """Send SIGINT once and wait; False if timpani-n still runs."""
        node = self.node
        if node is None or node.poll() is not None:
            return True
        if self.sigint_sent:  # asked once and waited once: leave it alone
            return False
        self.sigint_sent = True
        started_s = time.monotonic()
        self.record.note("sigint_sent_unix", f"{time.time():.3f}")
        node.send_signal(signal.SIGINT)
        try:
            node.wait(timeout=self.args.stop_wait_s)
        except subprocess.TimeoutExpired:
            return False
        self.record.note("stop_wait_s",
                         f"{time.monotonic() - started_s:.1f}")
        return True

    def wait_and_stop(self) -> str:
        """Let timpani-n run --run-s, then stop it. The result word."""
        node = self.node
        try:
            status = node.wait(timeout=self.args.run_s)
        except subprocess.TimeoutExpired:
            self.environment_report("running")
            return "completed" if self.stop_node() else "still_running"
        return "crashed" if status < 0 else "exited_early"

    def run_node(self) -> str:
        """Start, wait, stop. Whatever happens after the start, timpani-n
        is asked to stop before this returns or raises."""
        with open(self.out / "n.log", "x", encoding="utf-8") as log:
            try:
                self.start_node(log)
            except OSError as error:
                self.record.note("reason", "timpani_n_could_not_be_started")
                self.record.note("error", error)
                return "not_started"
            try:
                return self.wait_and_stop()
            finally:
                self.stop_node()
                self.note_node_end()

    def note_node_end(self) -> None:
        if self.node.poll() is None:
            self.record.note("timpani_n_left_running", 1)
        else:
            self.record.note("timpani_n_exit_status", self.node.returncode)

    def node_is_left_running(self) -> bool:
        return self.node is not None and self.node.poll() is None

    def wait_for_detach(self) -> None:
        """The kernel ends the scheduler shortly after timpani-n ended."""
        state_file = self.sysroot / "sys/kernel/sched_ext/state"
        deadline = time.monotonic() + DETACH_WAIT_S
        while (read_word(state_file) != STATE_DISABLED
               and time.monotonic() < deadline):
            time.sleep(POLL_S)
        self.record.note("sched_ext_state_after_exit", read_word(state_file))

    # ------------------------------------------------------------ steps

    def check(self) -> str:
        reason = reason_not_to_start(self.sysroot, self.args.port)
        if reason is None:
            self.environment_report("before")
            if not self.start_watch():
                reason = "scx_watch_wrote_no_first_sample"
        if reason is not None:
            self.record.note("reason", reason)
            return "not_started"
        return self.run_node()

    def after_steps(self, result: str) -> None:
        if result != "still_running":
            self.wait_for_detach()
        self.stop_watch()
        self.environment_report("after")
        self.summarise_log()

    def close(self) -> None:
        """Steps that must not be skipped; each may fail on its own."""
        for step in (self.stop_watch, self.note_owner):
            try:
                step()
            except (OSError, Interrupted) as error:
                self.record.note(f"{step.__name__}_failed", error)

    def note_owner(self) -> None:
        owner = hand_over(self.out, os.geteuid(), os.environ, os.chown)
        if owner is not None:
            self.record.note("owner", owner)

    def run(self) -> int:
        self.note_settings()
        try:
            result = self.check()
            if result in RESULTS_WITH_AFTER_STEPS:
                self.after_steps(result)
        except Interrupted as stop:
            self.record.note("interrupted_by", stop)
            result = "interrupted"
        except Exception as error:  # the record must get its last lines
            self.record.note("error", f"{type(error).__name__}: {error}")
            result = "error"
        self.close()
        self.record.note("tool_errors", self.tool_errors)
        self.record.note("result", result)
        if self.node_is_left_running():
            return EXIT_STILL_RUNNING
        return EXIT_OF_RESULT.get(result, EXIT_ERROR)


def raise_interrupted(signum, _frame) -> None:
    """First stop signal: ignore further ones, then unwind the check."""
    for number in STOP_SIGNALS:
        signal.signal(number, signal.SIG_IGN)
    raise Interrupted(signal.Signals(signum).name)


def run_check(args: argparse.Namespace) -> int:
    args.out.mkdir(parents=True)
    with open(args.out / "load_check.txt", "x",
              encoding="utf-8") as record_file, \
            open(args.out / "tools.log", "x", encoding="utf-8") as tools_log:
        previous = {number: signal.signal(number, raise_interrupted)
                    for number in STOP_SIGNALS}
        try:
            return Check(args, Record(record_file), tools_log).run()
        finally:
            for number, handler in previous.items():
                signal.signal(number, handler)


def main(argv: Optional[Sequence[str]] = None) -> int:
    try:
        args = parse_arguments(argv)
    except SystemExit as stop:
        return EXIT_OK if stop.code == 0 else EXIT_USAGE
    error = argument_error(args)
    if error is not None:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_USAGE
    try:
        return run_check(args)
    except OSError as error:
        print(f"error: the record in {args.out} could not be written: "
              f"{error}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
