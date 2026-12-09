# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
A fake tracefs for the trace tests (series S). The real tracefs fills a new
instance directory on mkdir and drops it, filled, on rmdir; the fake ops
here do the same in a temporary directory:

- make_tracefs(root, n_cpus, events) makes root/instances and returns the
  TraceOps whose mkdir fills a new instance with the control files, one
  per_cpu/cpu<N> directory per CPU (stats and buffer_size_kb), the given
  events (events/<system>/<name>/enable and filter) and a trace file;
- broken names a control file that is made a directory, so that a write to
  it fails (an error in the middle of the set-up);
- rmdir_fails makes every rmdir fail with EBUSY;
- live (a whole run): the marker clock is the real clock, and each marker
  call appends the marker line to the t26wake trace file, as the kernel
  does with a trace_marker write; the end marker call also appends one
  sched_switch line per FILL_STEP_S from the start marker on to both trace
  files (trace time = CLOCK_MONOTONIC, as with trace_clock mono);
- end_marker_fails turns trace_marker into a directory at the end marker
  call, so that only the end marker write fails.

Nothing here knows what the kernel does with the values; the tests read
back what the module wrote.
"""

from __future__ import annotations

import errno
import os
import shutil
import sys
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

TV = Path(__file__).resolve().parents[2] / "target-verify"
sys.path.insert(0, str(TV))

import r_trace  # noqa: E402  (path set above)

ALL_EVENTS = (
    "sched/sched_switch", "sched/sched_waking", "sched/sched_wakeup",
    "sched/sched_migrate_task", "timer/tick_stop",
    "timer/hrtimer_expire_entry", "irq/softirq_entry", "irq/softirq_exit",
    "irq_vectors/irq_work_entry", "irq_vectors/irq_work_exit",
    "irq_vectors/reschedule_entry", "irq_vectors/reschedule_exit",
    "irq_vectors/call_function_single_entry",
    "irq_vectors/call_function_entry", "irq_vectors/local_timer_entry",
    "sched_ext/sched_ext_dump")
OPTION_FILES = tuple(f"options/{name}" for name, _ in r_trace.OPTIONS)
CONTROL_FILES = ("tracing_on", "buffer_size_kb", "tracing_cpumask",
                 "trace_clock", "trace_marker", "options/overwrite",
                 "events/enable") + OPTION_FILES
FILL_STEP_S = 0.01
MARKER_LINE = ("  python3-77 [000] .....  {seconds:.6f}: tracing_mark_write: "
               "t26sync {moment} rt_ns={rt_ns} mono_ns={mono_ns}\n")
FILL_LINE = ("  tt_task-100 [{cpu:03d}] d..2.  {seconds:.6f}: sched_switch: "
             "prev_comm=tt_task prev_pid=100 prev_prio=120 prev_state=S "
             "==> next_comm=cbs_task next_pid=101 next_prio=120\n")
STATS_TEXT = ("entries: {entries}\noverrun: {overrun}\ncommit overrun: 0\n"
              "bytes: 100\noldest event ts:  10.000000\n"
              "now ts:  20.000000\ndropped events: {dropped}\n"
              "read events: 0\n")
TRACE_TEXT = ("# tracer: nop\n#\n"
              "  tt_task-100 [{cpu:03d}] d..2.  1000.000100: sched_switch: "
              "prev_comm=tt_task prev_pid=100 prev_prio=120 prev_state=R+ "
              "==> next_comm=cbs_task next_pid=101 next_prio=120\n")


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def fill_instance(path: Path, n_cpus: int, events: Sequence[str],
                  broken: Tuple[str, ...] = (), entries: int = 5,
                  absent: Tuple[str, ...] = ()) -> None:
    os.mkdir(path)
    for name in CONTROL_FILES:
        if name in absent:
            continue
        if name in broken:
            (path / name).mkdir(parents=True)
            continue
        _write(path / name, "0\n")
    for cpu in range(n_cpus):
        base = path / "per_cpu" / f"cpu{cpu}"
        _write(base / "buffer_size_kb", "7\n")
        _write(base / "stats", STATS_TEXT.format(
            entries=entries, overrun=cpu % 2, dropped=0))
    for event in events:
        _write(path / "events" / event / "enable", "0\n")
        _write(path / "events" / event / "filter", "none\n")
    for system in {event.split("/")[0] for event in events}:
        _write(path / "events" / system / "enable", "0\n")
    _write(path / "trace", TRACE_TEXT.format(cpu=n_cpus - 1))


def _append(path: Path, text: str) -> None:
    with open(path, "a", encoding="utf-8") as out:
        out.write(text)


def live_clock(root: Path, n_cpus: int, end_marker_fails: bool = False):
    """The marker clock of a whole run (see the module text)."""
    calls: List[int] = []
    base = root / "instances"

    def clock_pair() -> Tuple[int, int]:
        rt_ns, mono_ns = r_trace.clock_pair_now()
        moment = "end" if calls else "start"
        if calls:
            for step in range(int((mono_ns - calls[0]) / 1e9 / FILL_STEP_S)):
                line = FILL_LINE.format(
                    cpu=n_cpus - 1,
                    seconds=calls[0] / 1e9 + step * FILL_STEP_S)
                _append(base / "t26cpu/trace", line)
                _append(base / "t26wake/trace", line)
            if end_marker_fails:
                marker = base / "t26wake/trace_marker"
                marker.unlink()
                marker.mkdir()
        else:
            calls.append(mono_ns)
        _append(base / "t26wake/trace", MARKER_LINE.format(
            seconds=mono_ns / 1e9, moment=moment, rt_ns=rt_ns,
            mono_ns=mono_ns))
        return rt_ns, mono_ns
    return clock_pair


def make_tracefs(root: Path, n_cpus: int = 4,
                 events: Sequence[str] = ALL_EVENTS,
                 broken: Tuple[str, ...] = (),
                 rmdir_fails: bool = False,
                 clock: Tuple[int, int] = (1_700_000_000_000_000_000,
                                           1_000_000_000_000),
                 live: bool = False, end_marker_fails: bool = False,
                 absent: Tuple[str, ...] = (),
                 mkdir_error: Optional[Exception] = None
                 ) -> r_trace.TraceOps:
    """mkdir_error: raised by mkdir after the instance is made (an error
    the module does not expect)."""
    (root / "instances").mkdir(parents=True)

    def mkdir(path: Path) -> None:
        fill_instance(path, n_cpus, events, broken, absent=absent)
        if mkdir_error is not None:
            raise mkdir_error

    def rmdir(path: Path) -> None:
        if rmdir_fails:
            raise OSError(errno.EBUSY, "Device or resource busy")
        if not path.is_dir():
            raise FileNotFoundError(errno.ENOENT, "No such file", str(path))
        shutil.rmtree(path)

    clock_pair = (live_clock(root, n_cpus, end_marker_fails) if live
                  else lambda: clock)
    return r_trace.TraceOps(mkdir=mkdir, rmdir=rmdir, clock_pair=clock_pair)
