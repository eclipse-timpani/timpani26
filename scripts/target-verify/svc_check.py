#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Does timpani-n run under its systemd unit (PR #128)? Starts the built
timpani-n from a runtime copy of timpani-n/timpani-n.service, with a
timpani-o of its own, pushes one table without any application, watches the
memory and the tasks of the unit against MemoryMax and TasksMax, and stops
the unit with systemctl.

THIS TOOL CHANGES THE SYSTEM while it runs: it creates /opt/t26svc (the
binary and a conf file; ProtectHome hides $HOME and PrivateTmp hides /tmp)
and /run/systemd/system/t26-timpani-n.service, starts that unit (which
attaches the BPF scheduler) and timpani-o. It removes all of it in every
ending, also after SIGINT, SIGTERM and SIGHUP; only a SIGKILL leaves it
behind. It never writes under /etc and never touches a unit called
timpani-n.service. The unit wants network-online.target, so systemd may
start that target too.

Usage (as the user who owns $HOME/t26s2, through sudo):
    sudo -n env "PATH=$PATH" python3 \\
        $HOME/t26s2/tools/scripts/target-verify/svc_check.py \\
        --device <a|b1|b2> --out <dir>

<dir> must not exist (its parent must), except with nothing in it but the
svc_result.txt of a refused start. Files in it: svc_result.txt (key=value,
also printed), the unit and conf as used with their diffs to the source,
svc_samples.txt (one line per second), svc_threads.txt, svc_limits.txt,
svc_ldd.txt, svc_journal.txt, svc_commands.txt, o.log, mock.log.

The last line is result=completed, result=setup_failed reason=<step> or
result=not_started. A unit that does not start, or is killed for memory, is
a result: it gives completed with failed checks and the journal.

Exit status:
  0  completed (whatever the checks say)
  1  setup_failed, or something is left behind (svc_left)
  2  usage error
  3  not_started (a pre-check refused; nothing was changed)
"""

from __future__ import annotations

import sys

# Runs as root: no root-owned __pycache__ in the user's tools tree.
sys.dont_write_bytecode = True

import argparse  # noqa: E402
import math  # noqa: E402
import os  # noqa: E402
import shlex  # noqa: E402
import shutil  # noqa: E402
import signal  # noqa: E402
import subprocess  # noqa: E402
from dataclasses import dataclass  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import (IO, Callable, List, Mapping, Optional,  # noqa: E402
                    Sequence, Tuple)

import r_case_ready as ready
import svc_unit as su
from r_case import home_of, take_lock
from r_case_ctx import Interrupted, SetupFailed, SignalGate
from r_case_deps import Deps, real_deps
from r_case_record import Record, fmt3, show_text, write_line
from r_config import (BUILD_O, DEFAULT_CONFIG, LOCAL_HOST, NODE_NAME,
                      OPS_NAME, PORT_ORCHESTRATOR, PORT_SCHEDINFO, PORT_SINK,
                      SHM_FILES, STATE_DISABLED, STATE_ENABLED, WL_BOTH,
                      WORKLOAD_IDS, Device, Paths, paths_for, task_cpus)
from r_precheck import Refusal
from r_place_cpus import parse_cpu_list
from r_precheck_sys import listening_tcp_ports, read_line, read_word
from r_proc import (Child, ChildSpec, LineReader, StopStep, start_child,
                    stop_child, wait_until)
from svc_precheck import (BUILD_NAME, CommandResult, RunCommand, load_state,
                          refusals)

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_STARTED = 0, 1, 2, 3
INSTALL_DIR = Path("/opt/t26svc")
UNIT_DIR = Path("/run/systemd/system")
RESULT_FILE = "svc_result.txt"
NOT_STARTED = "result=not_started"
DIR_MODE, PROGRAM_MODE, FILE_MODE = 0o755, 0o755, 0o644
STATUS_TIMEOUT, STATUS_NOT_RUN = 124, 127       # as timeout(1), the shell
COMMAND_ENV = (("LC_ALL", "C"), ("SYSTEMD_COLORS", "0"),
               ("SYSTEMD_PAGER", ""))
APPLIED_FAILED = f"TableApplied from {NODE_NAME} "
SUCCESS_0 = "success=0"
NODE_LINE = f"Node: {NODE_NAME} | CPUs: "
SHOW_TRIES = 2
COMMIT_LABEL = "Git commit: "         # main.cpp, option -V


@dataclass(frozen=True)
class SvcLimits:
    start_s: float = 180.0    # can wait for network-online.target
    stop_s: float = 150.0     # systemd sends SIGKILL after 90 s
    command_s: float = 30.0
    window_s: float = 30.0
    sample_s: float = 1.0


@dataclass(frozen=True)
class SvcDeps:
    base: Deps
    run: RunCommand
    install_dir: Path = INSTALL_DIR
    unit_dir: Path = UNIT_DIR
    limits: SvcLimits = SvcLimits()


def _decoded(data: Optional[bytes]) -> str:
    return (data or b"").decode(errors="replace")


def command_runner(env: Mapping[str, str]) -> RunCommand:
    """Commands of their own session: a Ctrl-C reaches only this tool."""
    full_env = {**env, **dict(COMMAND_ENV)}

    def run(argv: Sequence[str], limit_s: float) -> CommandResult:
        try:
            done = subprocess.run(
                list(argv), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, env=full_env, timeout=limit_s,
                start_new_session=True, check=False)
        except subprocess.TimeoutExpired as exc:
            return CommandResult(STATUS_TIMEOUT, _decoded(exc.stdout),
                                 f"no end within {limit_s:g} s")
        except OSError as exc:
            return CommandResult(STATUS_NOT_RUN, "", str(exc))
        return CommandResult(done.returncode, _decoded(done.stdout),
                             _decoded(done.stderr))
    return run


class SvcRun:
    """The one mutable holder of a run: what was made and found."""

    def __init__(self, deps: SvcDeps, device: Device, out: Path,
                 record: Record, commands: IO[str], gate: SignalGate
                 ) -> None:
        self.deps, self.device, self.out = deps, device, out
        self.record, self.commands, self.gate = record, commands, gate
        self.paths: Paths = paths_for(deps.base.home)
        self.reader = LineReader(deps.base.clock.wall,
                                 deps.base.config.limits.poll_s)
        self.o: Optional[Child] = None
        self.install_made = self.unit_made = self.start_tried = False
        self.start_status: Optional[int] = None
        self.is_ready = self.table_sent = False
        self.samples: List[su.Sample] = []
        self.stop: Optional[su.StopFacts] = None
        self.journal: Optional[Tuple[str, ...]] = None
        self.journal_since = 0
        self.cleanup_failed: List[str] = []
        self.left: Tuple[str, ...] = ()

    @property
    def unit_file(self) -> Path:
        return self.deps.unit_dir / su.UNIT

    def note(self, key: str, value: object) -> None:
        self.record.note(key, value)

    def save(self, name: str, text: str) -> None:
        (self.out / name).write_text(show_text(text, self.paths.home),
                                     encoding="utf-8")

    def command(self, argv: Sequence[str],
                limit_s: Optional[float] = None) -> CommandResult:
        """Run a command, then log it; logging never raises."""
        clock, began = self.deps.base.clock, self.deps.base.clock.wall()
        limit = self.deps.limits.command_s if limit_s is None else limit_s
        done = self.deps.run(argv, limit)
        text = " ".join(done.stderr.split())
        line = (f"t={began:.3f} s={clock.wall() - began:.3f} "
                f"status={done.status} cmd={shlex.join(argv)}"
                + (f" stderr={text}" if text else ""))
        write_line(self.commands, show_text(line, self.paths.home))
        return done

    def show(self) -> Mapping[str, str]:
        """Not logged: it runs once per second. Asked twice if systemd
        does not answer; {} is an unknown state, not a stopped unit."""
        for _ in range(SHOW_TRIES):
            done = self.deps.run(("systemctl", "show", su.UNIT, "--no-pager",
                                  "-p", ",".join(su.SHOW_KEYS)),
                                 self.deps.limits.command_s)
            shown = su.parse_show(done.stdout)
            if shown.get("ActiveState"):
                return shown
        return {}

    def o_texts(self) -> Tuple[str, ...]:
        return ready.texts_of(self.out / "o.log")


# ------------------------------------------------------------------ setup

def step(run: SvcRun, name: str, action: Callable[[], Optional[str]]
         ) -> None:
    """action returns None, or what was missed."""
    try:
        detail = action()
    except (OSError, ValueError) as exc:
        detail = f"{type(exc).__name__}: {exc}"
    if detail is not None:
        raise SetupFailed(name, detail)


def _write_new(path: Path, text: str) -> None:
    with open(path, "x", encoding="utf-8") as out:
        out.write(text)
    path.chmod(FILE_MODE)


def install(run: SvcRun) -> Optional[str]:
    """The binary, the conf and the runtime unit; copies and diffs go to
    the output directory. Signals wait until the flags are set."""
    source, target = run.paths.src / "timpani-n", run.deps.install_dir
    unit_old = (source / "timpani-n.service").read_text(encoding="utf-8")
    conf_old = (source / su.CONF).read_text(encoding="utf-8")
    unit, conf = su.make_unit(unit_old, target), su.make_conf(conf_old)
    run.save(su.UNIT, unit)
    run.save(su.CONF, conf)
    run.save("unit.diff", su.diff_text(unit_old, unit, su.UNIT))
    run.save("conf.diff", su.diff_text(conf_old, conf, su.CONF))
    with run.gate.critical():
        os.mkdir(target, DIR_MODE)
        run.install_made = True
        target.chmod(DIR_MODE)
        shutil.copyfile(run.paths.build / BUILD_NAME / su.PROGRAM,
                        target / su.PROGRAM)
        (target / su.PROGRAM).chmod(PROGRAM_MODE)
        _write_new(target / su.CONF, conf)
        with open(run.unit_file, "x", encoding="utf-8") as out:
            run.unit_made = True
            out.write(unit)
        run.unit_file.chmod(FILE_MODE)
    return None


def check_copy(run: SvcRun) -> Optional[str]:
    """The copy must run from its place, and no library of it may be under
    $HOME (ProtectHome hides it): otherwise the start fails for a reason
    that is not the unit. -V only prints the version."""
    program = str(run.deps.install_dir / su.PROGRAM)
    done = run.command(("ldd", program))
    run.save("svc_ldd.txt", done.stdout + done.stderr)
    in_home = sum(str(run.paths.home) in line
                  for line in done.stdout.splitlines())
    run.note("svc_libs_under_home", in_home if done.status == 0 else su.NA)
    shown = run.command((program, "-V"))
    run.note("svc_program_commit", next(
        (line.split(COMMIT_LABEL, 1)[1].strip()
         for line in shown.stdout.splitlines() if COMMIT_LABEL in line),
        su.NA))
    if shown.status != 0:
        return f"the copied program does not run: status={shown.status}"
    return f"{in_home} libraries are under $HOME" if in_home else None


def isolation_lost(run: SvcRun) -> Optional[str]:
    """systemd can switch cgroup controllers at a reload or a unit start;
    without the isolated CPUs timpani-n cannot start, and the device needs
    a repair. The pre-check saw the full set."""
    text = read_line(run.deps.base.roots.cgroup / "cpuset.cpus.isolated")
    try:
        cpus = parse_cpu_list(text or "")
    except ValueError:
        cpus = frozenset()
    return None if cpus == run.device.isolated_cpus else \
        f"isolated CPUs are now {text or 'none'}"


def _o_ready(run: SvcRun) -> bool:
    node = f"{NODE_LINE}{len(task_cpus(run.device))} |"
    ports = listening_tcp_ports(run.deps.base.roots.proc)
    return ready.has_all(run.o_texts(), ready.O_LINES + (node,)) and \
        {PORT_SCHEDINFO, PORT_ORCHESTRATOR} <= ports


def _o_ended(run: SvcRun) -> Optional[str]:
    status = None if run.o is None else run.o.popen.poll()
    return None if status is None else ready.exit_reason("o", status)


def start_o(run: SvcRun) -> Optional[str]:
    base = run.deps.base
    argv = base.stdbuf + (
        str(run.paths.build / BUILD_O / "timpani-o"), "-c",
        str(run.paths.data_dir / run.device.node_file), "-f", LOCAL_HOST,
        "-p", str(PORT_SINK))
    run.reader.start()
    with run.gate.critical():
        run.o = start_child(ChildSpec("o", argv, run.out, (),
                                      run.out / "o.log"),
                            base.base_env, run.reader, base.clock.wall)
    limits = base.config.limits

    def abort() -> Optional[str]:
        return _o_ended(run) or ready.first_failure(run.o_texts(),
                                                    ready.O_FAILURES)
    result = wait_until(lambda: _o_ready(run), abort, limits.o_ready_s,
                        base.clock, limits.poll_s)
    return None if result.ok else result.reason


def daemon_reload(run: SvcRun) -> Optional[str]:
    run.journal_since = math.floor(run.deps.base.clock.wall())
    done = run.command(("systemctl", "daemon-reload"))
    # A unit that systemd does not accept fails at the start: a result.
    run.note("svc_load_state", load_state(run.deps.run) or su.NA)
    return isolation_lost(run) if done.status == 0 \
        else f"status={done.status}"


# -------------------------------------------------------------- the unit

def observe(run: SvcRun, phase: str, limit_s: float,
            is_done: Callable[[], bool]) -> bool:
    """One sample per second until is_done, the limit, or a unit that
    systemd does not start again. SetupFailed if timpani-o ended."""
    clock = run.deps.base.clock
    began = clock.mono()
    with open(run.out / "svc_samples.txt", "a", encoding="utf-8") as out:
        while True:
            sample = su.take_sample(run.deps.base.roots, run.show(), phase,
                                    clock.wall())
            run.samples.append(sample)
            write_line(out, su.sample_line(sample))
            ended = _o_ended(run)
            if ended is not None:
                raise SetupFailed("o", ended)
            if is_done():
                return True
            if sample.active == su.FAILED_STATE or \
                    clock.mono() - began >= limit_s:
                return False
            clock.sleep(run.deps.limits.sample_s)


def _unit_ready(run: SvcRun) -> bool:
    """Running, its scheduler attached, and connected to timpani-o."""
    base = run.deps.base.roots.sys / "kernel" / "sched_ext"
    return run.samples[-1].is_running and \
        read_word(base / "state") == STATE_ENABLED and \
        read_word(base / "root" / "ops") == OPS_NAME and \
        ready.has_all(run.o_texts(), (ready.NODE_CONNECTED,))


def start_unit(run: SvcRun) -> bool:
    """True if the unit became ready; a unit that does not is a result."""
    clock = run.deps.base.clock
    began = clock.mono()
    run.start_tried = True
    run.start_status = run.command(("systemctl", "start", su.UNIT),
                                   run.deps.limits.start_s).status
    run.note("svc_start_status", run.start_status)
    run.note("svc_start_s", fmt3(clock.mono() - began))
    limit = run.deps.base.config.limits.n_ready_s \
        if run.start_status == 0 else 0.0        # one sample
    run.is_ready = observe(run, "ready", limit, lambda: _unit_ready(run))
    run.note("svc_ready", int(run.is_ready))
    run.note("svc_ready_s", fmt3(clock.mono() - began))
    return run.is_ready


def push_table(run: SvcRun) -> Optional[str]:
    argv = (str(run.paths.venv_py), "-u",
            str(run.paths.src / "scripts" / "mock_pullpiri.py"), "--host",
            LOCAL_HOST, "--port", str(PORT_SCHEDINFO), "--config",
            str(run.paths.data_dir / WL_BOTH))
    done = run.command(argv, run.deps.base.config.limits.mock_exit_s)
    run.save("mock.log", done.stdout + done.stderr)
    needles = tuple(ready.MOCK_SUCCESS.format(w)
                    for w in WORKLOAD_IDS[WL_BOTH])
    if done.status != 0 or \
            not ready.has_all(done.stdout.splitlines(), needles):
        return f"status={done.status}, or no success line"
    run.table_sent = True
    return None


def applied_counts(texts: Sequence[str]) -> Tuple[int, int]:
    """TableApplied lines with success=1 and with success=0."""
    return (sum(ready.APPLIED_RE.search(t) is not None for t in texts),
            sum(APPLIED_FAILED in t and SUCCESS_0 in t for t in texts))


def describe_process(run: SvcRun) -> None:
    """Once: the threads, the limits and the capabilities."""
    pid = run.samples[-1].main_pid
    if pid == 0:
        return
    proc = run.deps.base.roots.proc
    for key, value in su.process_keys(proc, pid):
        run.note(key, value)
    shm = run.deps.base.roots.shm
    run.note("svc_shm_while_running", ",".join(
        name for name in SHM_FILES if (shm / name).exists()) or "none")
    run.save("svc_threads.txt",
             "".join(f"{t}\n" for t in su.thread_lines(proc, pid)))
    try:
        run.save("svc_limits.txt",
                 (proc / str(pid) / "limits").read_text())
    except OSError as exc:            # the process just ended
        run.note("svc_limits_error", exc.strerror or str(exc))


def run_unit(run: SvcRun) -> None:
    """Setup, start, table, window; the stop is part of the clean-up."""
    step(run, "install", lambda: install(run))
    step(run, "copy", lambda: check_copy(run))
    step(run, "o", lambda: start_o(run))
    step(run, "daemon_reload", lambda: daemon_reload(run))
    if not start_unit(run):
        describe_process(run)
        step(run, "isolation", lambda: isolation_lost(run))
        return
    step(run, "mock", lambda: push_table(run))
    observe(run, "table", run.deps.base.config.limits.table_ready_s,
            lambda: applied_counts(run.o_texts())[0] > 0)
    describe_process(run)
    observe(run, "window", run.deps.limits.window_s, lambda: False)


# --------------------------------------------------------------- clean-up

def stop_unit(run: SvcRun) -> None:
    """systemctl stop; SIGKILL only if the unit is still there after it."""
    if not run.start_tried:
        return
    clock, stop = run.deps.base.clock, ("systemctl", "stop", su.UNIT)
    began = clock.mono()
    done = run.command(stop, run.deps.limits.stop_s)
    run.note("svc_stop_status", done.status)
    run.note("svc_stop_s", fmt3(clock.mono() - began))
    shown = run.show()
    forced = shown.get("ActiveState") not in (su.INACTIVE, su.FAILED_STATE)
    run.stop = su.StopFacts(done.status, shown, forced)
    for key in ("ActiveState", "Result", "ExecMainCode", "ExecMainStatus"):
        run.note(f"svc_after_stop_{key}", shown.get(key) or su.NA)
    run.note("svc_stop_forced", int(forced))
    if forced:
        run.command(("systemctl", "kill", "--signal=SIGKILL", su.UNIT))
        run.command(stop, run.deps.limits.stop_s)


def save_journal(run: SvcRun) -> None:
    if not run.start_tried:
        return
    run.command(("journalctl", "--sync"))
    done = run.command(("journalctl", "-u", su.UNIT, "--no-pager",
                        "--no-hostname", "-o", "short-unix",
                        f"--since=@{run.journal_since}"))
    run.journal = su.journal_lines(done.stdout) if done.status == 0 else None
    run.note("svc_journal_status", done.status)
    run.note("svc_journal_lines", len(run.journal or ()))
    run.save("svc_journal.txt", done.stdout + done.stderr)


def remove_unit(run: SvcRun) -> None:
    if not run.unit_made:
        return
    run.unit_file.unlink(missing_ok=True)
    run.command(("systemctl", "daemon-reload"))
    # Fails when systemd has already dropped the unit; that is fine.
    run.command(("systemctl", "reset-failed", su.UNIT))


def remove_install(run: SvcRun) -> None:
    """Only what install() made; an unknown file keeps the directory."""
    if not run.install_made:
        return
    for name in (su.PROGRAM, su.CONF):
        (run.deps.install_dir / name).unlink(missing_ok=True)
    run.deps.install_dir.rmdir()


def stop_o(run: SvcRun) -> None:
    if run.o is None:
        return
    limits = run.deps.base.config.limits
    outcome = stop_child(run.o, (StopStep(signal.SIGTERM, limits.sigterm_s),
                                 StopStep(signal.SIGKILL,
                                          limits.kill_wait_s)),
                         run.deps.base.clock, limits.poll_s)
    run.note("o_stop_signal", outcome.last_signal)
    run.note("o_exit_status", outcome.exit_status)
    run.note("o_log_reader_stopped",
             int(run.reader.stop(limits.reader_join_s)))


def _scx_state(run: SvcRun) -> str:
    path = run.deps.base.roots.sys / "kernel" / "sched_ext" / "state"
    return read_word(path) or "unreadable"


def wait_detach(run: SvcRun) -> None:
    limits = run.deps.base.config.limits
    wait_until(lambda: _scx_state(run) == STATE_DISABLED, lambda: None,
               limits.detach_wait_s if run.start_tried else 0,
               run.deps.base.clock, limits.poll_s)
    run.note("sched_ext_state_final", _scx_state(run))


def remove_shm(run: SvcRun) -> None:
    """A killed timpani-n leaves its objects. None existed before (a
    pre-check), so they are of this run; the names are recorded first."""
    if not run.start_tried:
        return
    shm = run.deps.base.roots.shm
    found = [name for name in SHM_FILES if (shm / name).exists()]
    run.note("svc_shm_left_by_unit", ",".join(found) or "none")
    for name in found:
        (shm / name).unlink(missing_ok=True)


def find_left(run: SvcRun) -> None:
    base = run.deps.base
    left = [f"{name}:{pid}" for name, pid in base.scan_ours(base.roots.proc)]
    left += [str(p) for p in (run.deps.install_dir, run.unit_file)
             if p.exists()]
    left += [name for name in SHM_FILES if (base.roots.shm / name).exists()]
    if load_state(run.deps.run) != "not-found":
        left.append(su.UNIT)
    if _scx_state(run) != STATE_DISABLED:
        left.append("sched_ext")
    if isolation_lost(run) is not None:
        left.append("cpu_isolation")
    run.left = tuple(left)


CLEANUP = (("stop_unit", stop_unit), ("journal", save_journal),
           ("remove_unit", remove_unit), ("remove_install", remove_install),
           ("stop_o", stop_o), ("detach", wait_detach),
           ("remove_shm", remove_shm), ("find_left", find_left))


def clean_up(run: SvcRun) -> None:
    """Every step runs, whatever the one before it did."""
    for name, action in CLEANUP:
        try:
            action(run)
        except Exception as exc:
            run.cleanup_failed.append(name)
            run.note(f"cleanup_{name}_failed", f"{type(exc).__name__}: {exc}")
    run.note("svc_cleanup", "partial:" + ",".join(run.cleanup_failed)
             if run.cleanup_failed else "done")
    run.note("svc_left", ",".join(run.left) or "none")


# -------------------------------------------------------------------- run

def judge(run: SvcRun, is_complete: bool) -> None:
    """The numbers always; the checks are n/a for a run that was cut."""
    ok, failed = applied_counts(run.o_texts())
    known = tuple(s for s in run.samples if s.is_known)
    run.note("svc_samples_without_answer", len(run.samples) - len(known))
    facts = su.Facts(run.start_status, run.is_ready, run.table_sent, ok,
                     failed, known, run.stop, run.journal)
    for key, value in su.record_keys(facts):
        run.note(key, value)
    for key, value in su.checks(facts, is_complete):
        run.note(key, value)


def attempt(run: SvcRun) -> str:
    """The run without its clean-up: the text after "result="."""
    try:
        with run.gate.section():
            run_unit(run)
    except SetupFailed as failed:
        run.note("setup_failed_detail", failed.detail)
        return f"setup_failed reason={failed.label}"
    except Interrupted as stop:
        run.note("interrupted_by", stop)
        return "setup_failed reason=interrupted"
    except Exception as exc:          # the clean-up must still run
        run.note("error", f"{type(exc).__name__}: {exc}")
        return "setup_failed reason=error"
    return "completed"


def give_to_user(base: Deps, out: Path) -> Tuple[str, ...]:
    """The output and the lock file belong to the user who called sudo;
    the errors."""
    if base.sudo_ids is None:
        return ()
    errors: List[str] = []
    for path in (out, *sorted(out.iterdir()), paths_for(base.home).lock):
        try:
            base.chown(path, *base.sudo_ids)
        except OSError as exc:
            errors.append(f"{path.name}: {exc.strerror or exc}")
    return tuple(errors)


def execute(run: SvcRun) -> int:
    result = attempt(run)
    run.gate.disarm()
    clean_up(run)
    try:
        judge(run, result == "completed")
    except Exception as exc:
        run.note("error", f"{type(exc).__name__}: {exc}")
        result = "setup_failed reason=judge"
    for name in run.gate.late:
        run.note("late_signal", name)
    for error in give_to_user(run.deps.base, run.out):
        run.note("chown_error", error)
    run.note("record_write_errors", run.record.write_errors)
    run.note("result", result)
    is_clean = not run.left and not run.cleanup_failed
    return EXIT_OK if result == "completed" and is_clean else EXIT_ERROR


def usable_out(out: Path) -> bool:
    """New, or holding nothing but the record of a refused start."""
    if not out.exists():
        return out.parent.is_dir()
    try:
        names = [entry.name for entry in out.iterdir()]
        return names == [] or (names == [RESULT_FILE] and (
            out / RESULT_FILE).read_text().endswith(NOT_STARTED + "\n"))
    except OSError:
        return False


def print_line(line: str) -> None:
    print(line, flush=True)


def not_started(device: str, out: Path, found: Sequence[Refusal],
                base: Optional[Deps] = None) -> int:
    lines = [f"device={device}"]
    lines += [f"precheck_failed={r.check_id} {r.message}" for r in found]
    lines.append(NOT_STARTED)
    for line in lines:
        print_line(line)
    if usable_out(out):
        try:
            out.mkdir(exist_ok=True)
            (out / RESULT_FILE).write_text("\n".join(lines) + "\n",
                                           encoding="utf-8")
            if base is not None:
                give_to_user(base, out)
        except OSError as exc:
            print(f"error: {out.name} cannot be written: {exc.strerror}",
                  file=sys.stderr)
    return EXIT_NOT_STARTED


def _start(deps: SvcDeps, device: Device, out: Path, acquired: bool,
           gate: SignalGate) -> int:
    try:
        with gate.section():
            found = refusals(deps.base, deps.run, device, out, acquired,
                             usable_out(out), deps.install_dir,
                             deps.unit_dir)
    except Interrupted as stop:
        found = (Refusal("interrupted", str(stop)),)
    if found:
        return not_started(device.device_id, out, found, deps.base)
    try:
        out.mkdir(exist_ok=True)
        with open(out / RESULT_FILE, "w", encoding="utf-8") as result, \
                open(out / "svc_commands.txt", "x",
                     encoding="utf-8") as commands:
            run = SvcRun(deps, device, out, Record(result, print_line),
                         commands, gate)
            run.note("device", device.device_id)
            run.note("start_unix", fmt3(deps.base.clock.wall()))
            return execute(run)
    except OSError as exc:
        print(f"error: the output files could not be made: {exc}",
              file=sys.stderr)
        return EXIT_ERROR


def run_check(deps: SvcDeps, device_id: str, out: Path) -> int:
    """One run under the lock of the case runner; the exit status."""
    try:
        lock_fd, acquired = take_lock(paths_for(deps.base.home).lock)
    except OSError as exc:
        print(f"error: the lock file could not be opened: {exc}",
              file=sys.stderr)
        return EXIT_ERROR
    gate = SignalGate()
    previous = gate.install()
    try:
        return _start(deps, deps.base.config.devices[device_id], out,
                      acquired, gate)
    finally:
        SignalGate.restore(previous)
        os.close(lock_fd)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run timpani-n under a runtime copy of its unit.")
    parser.add_argument("--device", required=True,
                        choices=sorted(DEFAULT_CONFIG.devices))
    parser.add_argument("--out", required=True, type=Path)
    try:
        args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    except SystemExit as stop:
        return EXIT_OK if stop.code == 0 else EXIT_USAGE
    out, environ = Path(os.path.abspath(args.out)), dict(os.environ)
    home = home_of(environ.get("SUDO_USER"))
    if home is None:
        return not_started(args.device, out, (Refusal(
            "not_root", "the tool must be started with sudo by a normal "
                        "user"),))
    base = real_deps(environ, home)
    return run_check(SvcDeps(base, command_runner(base.base_env)),
                     args.device, out)


if __name__ == "__main__":
    sys.exit(main())
