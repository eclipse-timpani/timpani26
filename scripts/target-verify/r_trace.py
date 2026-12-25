# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Scheduler trace of a series S run through the kernel's tracefs: every
tracefs access of the runner is in this module, and the tracefs root is a
parameter, so the tests run on a temporary directory (trace scout notes,
section 3).

Two phases, so that no work runs on the isolated CPUs while the tasks are
there: prepare() makes and sets up both instances with recording off
(buffer allocation, event enables; the runner calls it before the tasks
start), arm() only turns recording on and writes the start marker (the
runner calls it at snapshot S1).

Two instances, both with the trace clock "mono" and overwrite on:
- t26cpu: only the CPU of the TT task (tracing_cpumask); a buffer of
  cpu_buffer_kb() on that CPU and BUFFER_OTHER_KB on every other one;
  sched_switch, tick_stop, hrtimer_expire_entry and, where the kernel has
  them, softirq, irq_work, reschedule, IPI and sched_ext events;
- t26wake: every CPU, BUFFER_WAKE_KB each; sched_waking, sched_wakeup and
  sched_migrate_task filtered to the TT CPU. The start and the end marker
  ("t26sync <start|end> rt_ns=<CLOCK_REALTIME> mono_ns=<CLOCK_MONOTONIC>")
  go here: a marker written from a housekeeping CPU would be dropped by
  the cpumask of t26cpu.

An event or an output option the kernel does not have is skipped and
listed (Started.missing). The output options an instance inherits from the
top level at mkdir are set back to the default line format (OPTIONS), so
that every line has its "<seconds>.<micros>:" field. Every other failure
raises TraceError with a short reason word; the caller (r_case_trace.py)
records it and the run goes on. remove() never raises: it returns the
reasons of what it could not remove.

THIS MODULE CHANGES THE SYSTEM: it makes and removes the two instances
under <root>/instances and writes their control files. It touches no
other instance and not the top-level trace.
"""

from __future__ import annotations

import errno
import gzip
import os
import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Tuple

from r_config import Roots

INSTANCE_CPU = "t26cpu"
INSTANCE_WAKE = "t26wake"
INSTANCES = (INSTANCE_CPU, INSTANCE_WAKE)
TRACE_CLOCK = "mono"
MARKER = "t26sync"
MARK_START = "start"
MARK_END = "end"
ON, OFF = "1", "0"
BUFFER_OTHER_KB = 4
BUFFER_WAKE_KB = 4096
BUFFER_LARGE_KB = 131072          # one CPU of the 32-CPU x86 (device a)
BUFFER_SMALL_KB = 32768           # one CPU of the 4-CPU Raspberry Pi 5
LARGE_CPU_COUNT = 16              # this many CPUs or more: the large buffer
MASK_GROUP_BITS = 32
MASK_GROUP_DIGITS = MASK_GROUP_BITS // 4
GZIP_LEVEL = 1
STATS_KEYS = ("entries", "overrun", "dropped events")
STATS_RE = re.compile(r"^(entries|overrun|dropped events):\s*(\d+)\s*$")
CPU_DIR_RE = re.compile(r"^cpu(\d+)$")
# (system, event) of t26cpu; each one a kernel does not have is skipped.
CPU_EVENTS = (
    ("sched", "sched_switch"), ("timer", "tick_stop"),
    ("timer", "hrtimer_expire_entry"), ("irq", "softirq_entry"),
    ("irq", "softirq_exit"), ("irq_vectors", "irq_work_entry"),
    ("irq_vectors", "irq_work_exit"), ("irq_vectors", "reschedule_entry"),
    ("irq_vectors", "reschedule_exit"),
    ("irq_vectors", "call_function_single_entry"),
    ("irq_vectors", "call_function_entry"),
    ("irq_vectors", "local_timer_entry"), ("ipi", "ipi_entry"),
    ("ipi", "ipi_exit"))
CPU_EVENT_GROUPS = ("sched_ext",)          # every event of the system
# Output options of an instance (inherited from the top level at mkdir) and
# the value of the default line format; one a kernel does not have is
# skipped and listed as "options:<name>".
OPTIONS = (("raw", OFF), ("hex", OFF), ("bin", OFF), ("latency-format", OFF),
           ("context-info", ON), ("markers", ON))
# Tracefs mount points, the first one with an instances directory is used.
TRACEFS_DIRS = (("kernel", "tracing"), ("kernel", "debug", "tracing"))
WAKE_EVENTS = (
    ("sched", "sched_waking", "target_cpu == {cpu}"),
    ("sched", "sched_wakeup", "target_cpu == {cpu}"),
    ("sched", "sched_migrate_task", "orig_cpu == {cpu} || dest_cpu == {cpu}"))


class TraceError(Exception):
    """A trace step failed; reason is one short word for result.txt, made
    names the instances start() made before it failed (to be removed)."""

    def __init__(self, reason: str, made: Tuple[str, ...] = ()) -> None:
        super().__init__(reason)
        self.reason = reason
        self.made = made


def clock_pair_now() -> Tuple[int, int]:
    """(CLOCK_REALTIME ns, CLOCK_MONOTONIC ns), read back to back."""
    return (time.clock_gettime_ns(time.CLOCK_REALTIME),
            time.clock_gettime_ns(time.CLOCK_MONOTONIC))


@dataclass(frozen=True)
class TraceOps:
    """mkdir and rmdir of an instance and the marker clock; the tests pass
    fakes (a real instance is filled by the kernel on mkdir)."""
    mkdir: Callable[[Path], None] = os.mkdir
    rmdir: Callable[[Path], None] = os.rmdir
    clock_pair: Callable[[], Tuple[int, int]] = clock_pair_now


REAL_TRACE_OPS = TraceOps()


@dataclass(frozen=True)
class Started:
    cpu: int
    n_cpus: int
    cpu_kb: int
    missing: Tuple[str, ...]          # "<system>:<event>", "<system>:*"


@dataclass(frozen=True)
class Saved:
    files: Tuple[Path, ...]
    stats: Mapping[str, Tuple[int, int, int]]   # entries, overrun, dropped


# ------------------------------------------------------------- helpers

def tracefs_root(roots: Roots) -> Path:
    """/sys/kernel/tracing, or /sys/kernel/debug/tracing when only that one
    is mounted; the first one if neither is (is_available is then False)."""
    candidates = [roots.sys.joinpath(*parts) for parts in TRACEFS_DIRS]
    return next((root for root in candidates if is_available(root)),
                candidates[0])


def is_available(root: Path) -> bool:
    return (root / "instances").is_dir()


def leftover_instances(root: Path) -> Tuple[str, ...]:
    return tuple(name for name in INSTANCES
                 if (root / "instances" / name).exists())


def cpumask_text(cpu: int) -> str:
    """The tracing_cpumask of one CPU: hex, 32 CPUs per comma group."""
    digits = format(1 << cpu, "x")
    groups: List[str] = []
    while digits:
        groups.insert(0, digits[-MASK_GROUP_DIGITS:])
        digits = digits[:-MASK_GROUP_DIGITS]
    head, *rest = groups
    return ",".join([head] + [group.zfill(MASK_GROUP_DIGITS)
                              for group in rest])


def cpu_buffer_kb(n_cpus: int) -> int:
    return BUFFER_LARGE_KB if n_cpus >= LARGE_CPU_COUNT else BUFFER_SMALL_KB


def _reason(action: str, name: str, exc: OSError) -> str:
    code = errno.errorcode.get(exc.errno or 0, type(exc).__name__)
    return f"{action}_{name}_{code}"


def _instance(root: Path, name: str) -> Path:
    return root / "instances" / name


def _write(path: Path, value: str, label: str) -> None:
    """Write one control file as the shell's echo does."""
    try:
        with open(path, "w", encoding="ascii") as out:
            out.write(value + "\n")
    except OSError as exc:
        raise TraceError(_reason("write", label, exc)) from exc


def _cpus(instance: Path) -> Tuple[int, ...]:
    try:
        names = [entry.name for entry in (instance / "per_cpu").iterdir()]
    except OSError as exc:
        raise TraceError(_reason("read", "per_cpu", exc)) from exc
    found = (CPU_DIR_RE.match(name) for name in names)
    return tuple(sorted(int(m.group(1)) for m in found if m is not None))


def _mark(root: Path, ops: TraceOps, moment: str) -> None:
    rt_ns, mono_ns = ops.clock_pair()
    _write(_instance(root, INSTANCE_WAKE) / "trace_marker",
           f"{MARKER} {moment} rt_ns={rt_ns} mono_ns={mono_ns}",
           "trace_marker")


# --------------------------------------------------------------- start

def _make(root: Path, ops: TraceOps) -> Tuple[str, ...]:
    """Make both instances; an instance that is there already is never
    taken over (TraceError names only the ones made here)."""
    made: List[str] = []
    for name in INSTANCES:
        try:
            ops.mkdir(_instance(root, name))
        except OSError as exc:
            raise TraceError(_reason("mkdir", name, exc),
                             tuple(made)) from exc
        made.append(name)
    return tuple(made)


def _common(instance: Path) -> Tuple[str, ...]:
    """Recording off, clock, overwrite, output options; the missing
    options."""
    _write(instance / "tracing_on", OFF, "tracing_on")
    _write(instance / "trace_clock", TRACE_CLOCK, "trace_clock")
    _write(instance / "options" / "overwrite", ON, "overwrite")
    missing: List[str] = []
    for name, value in OPTIONS:
        path = instance / "options" / name
        if not path.is_file():
            missing.append(f"options:{name}")
            continue
        _write(path, value, f"option_{name}")
    return tuple(missing)


def _cpu_events(instance: Path) -> Tuple[str, ...]:
    missing: List[str] = []
    for system, event in CPU_EVENTS:
        folder = instance / "events" / system / event
        if not folder.is_dir():
            missing.append(f"{system}:{event}")
            continue
        _write(folder / "enable", ON, f"{system}_{event}")
    for system in CPU_EVENT_GROUPS:
        folder = instance / "events" / system
        if not (folder / "enable").is_file():
            missing.append(f"{system}:*")
            continue
        _write(folder / "enable", ON, system)
    return tuple(missing)


def _wake_events(instance: Path, cpu: int) -> Tuple[str, ...]:
    missing: List[str] = []
    for system, event, condition in WAKE_EVENTS:
        folder = instance / "events" / system / event
        if not folder.is_dir():
            missing.append(f"{system}:{event}")
            continue
        _write(folder / "filter", condition.format(cpu=cpu),
               f"{event}_filter")
        _write(folder / "enable", ON, f"{system}_{event}")
    return tuple(missing)


def _set_up_cpu(instance: Path, cpu: int
                ) -> Tuple[int, int, Tuple[str, ...]]:
    """(CPU count, buffer KB of the task CPU, missing options) after the
    t26cpu set-up."""
    cpus = _cpus(instance)
    if cpu not in cpus:
        raise TraceError(f"no_cpu{cpu}")
    kb = cpu_buffer_kb(len(cpus))
    missing = _common(instance)
    _write(instance / "buffer_size_kb", str(BUFFER_OTHER_KB),
           "buffer_size_kb")
    _write(instance / "per_cpu" / f"cpu{cpu}" / "buffer_size_kb", str(kb),
           f"cpu{cpu}_buffer_size_kb")
    _write(instance / "tracing_cpumask", cpumask_text(cpu),
           "tracing_cpumask")
    return len(cpus), kb, missing


def prepare(root: Path, cpu: int, ops: TraceOps = REAL_TRACE_OPS) -> Started:
    """Make both instances and set them up with recording off. On
    TraceError the caller must still remove the instances in
    TraceError.made."""
    made = _make(root, ops)
    try:
        return _set_up(root, cpu)
    except TraceError as failed:
        raise TraceError(failed.reason, made) from failed


def _set_up(root: Path, cpu: int) -> Started:
    cpu_dir = _instance(root, INSTANCE_CPU)
    wake_dir = _instance(root, INSTANCE_WAKE)
    n_cpus, kb, cpu_options = _set_up_cpu(cpu_dir, cpu)
    wake_options = _common(wake_dir)
    _write(wake_dir / "buffer_size_kb", str(BUFFER_WAKE_KB), "buffer_size_kb")
    missing = tuple(dict.fromkeys(cpu_options + wake_options)) + \
        _cpu_events(cpu_dir) + _wake_events(wake_dir, cpu)
    return Started(cpu, n_cpus, kb, missing)


def arm(root: Path, ops: TraceOps = REAL_TRACE_OPS) -> None:
    """Recording on (t26wake first, it takes the marker), then the start
    marker: flag writes only, no work on other CPUs."""
    _write(_instance(root, INSTANCE_WAKE) / "tracing_on", ON, "tracing_on")
    _write(_instance(root, INSTANCE_CPU) / "tracing_on", ON, "tracing_on")
    _mark(root, ops, MARK_START)


def start(root: Path, cpu: int, ops: TraceOps = REAL_TRACE_OPS) -> Started:
    """prepare() and arm() in one call."""
    started = prepare(root, cpu, ops)
    try:
        arm(root, ops)
    except TraceError as failed:
        raise TraceError(failed.reason, INSTANCES) from failed
    return started


def stop(root: Path, ops: TraceOps = REAL_TRACE_OPS) -> None:
    """End marker, then recording off in both instances. Each write is
    tried even if one before it failed (a failed marker must not leave
    recording on); TraceError names the first failure."""
    reasons: List[str] = []
    steps: List[Callable[[], None]] = [lambda: _mark(root, ops, MARK_END)]
    steps += [lambda name=name: _write(_instance(root, name) / "tracing_on",
                                       OFF, "tracing_on")
              for name in INSTANCES]
    for action in steps:
        try:
            action()
        except TraceError as failed:
            reasons.append(failed.reason)
    if reasons:
        raise TraceError(reasons[0])


# ---------------------------------------------------------------- save

def _stats_of(text: str) -> Tuple[int, int, int]:
    values: Dict[str, int] = {}
    for line in text.splitlines():
        match = STATS_RE.match(line)
        if match is not None:
            values[match.group(1)] = int(match.group(2))
    return tuple(values.get(key, 0) for key in STATS_KEYS)


def _save_stats(instance: Path, out: Path, name: str
                ) -> Tuple[int, int, int]:
    lines: List[str] = []
    total = [0, 0, 0]
    try:
        for cpu in _cpus(instance):
            stats = _stats_of((instance / "per_cpu" / f"cpu{cpu}" / "stats")
                              .read_text(errors="replace"))
            total = [a + b for a, b in zip(total, stats)]
            lines.append(f"cpu{cpu} entries={stats[0]} overrun={stats[1]} "
                         f"dropped={stats[2]}")
        with open(out, "x", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    except OSError as exc:
        raise TraceError(_reason("stats", name, exc)) from exc
    return total[0], total[1], total[2]


def _save_text(instance: Path, out: Path, name: str) -> None:
    try:
        with open(instance / "trace", "rb") as source, \
                gzip.open(out, "xb", compresslevel=GZIP_LEVEL) as target:
            shutil.copyfileobj(source, target)
    except OSError as exc:
        raise TraceError(_reason("save", name, exc)) from exc


def trace_file(out_dir: Path, run: str, name: str) -> Path:
    return out_dir / f"{run}.{name}.txt.gz"


def stats_file(out_dir: Path, run: str, name: str) -> Path:
    return out_dir / f"{run}.{name}.stats.txt"


def save(root: Path, out_dir: Path, run: str) -> Saved:
    """<run>.<instance>.txt.gz and <run>.<instance>.stats.txt of both
    instances in out_dir; an existing file is never overwritten."""
    files: List[Path] = []
    stats: Dict[str, Tuple[int, int, int]] = {}
    for name in INSTANCES:
        instance = _instance(root, name)
        text_out = trace_file(out_dir, run, name)
        _save_text(instance, text_out, name)
        files.append(text_out)
        stats_out = stats_file(out_dir, run, name)
        stats[name] = _save_stats(instance, stats_out, name)
        files.append(stats_out)
    return Saved(tuple(files), stats)


# -------------------------------------------------------------- remove

def _quiet(instance: Path, name: str) -> List[str]:
    errors: List[str] = []
    for rel in ("tracing_on", "events/enable"):
        try:
            _write(instance / rel, OFF, rel.replace("/", "_"))
        except TraceError as failed:
            errors.append(f"{failed.reason}_{name}")
    return errors


def remove(root: Path, ops: TraceOps = REAL_TRACE_OPS,
           names: Tuple[str, ...] = INSTANCES) -> Tuple[str, ...]:
    """Recording and events off, then rmdir, for each of the named
    instances that is there; the reasons of what failed, () if none of
    them is left. A failed write is only a reason when the instance
    stays."""
    errors: List[str] = []
    for name in names:
        instance = _instance(root, name)
        if not instance.exists():
            continue
        quiet_errors = _quiet(instance, name)
        try:
            ops.rmdir(instance)
        except OSError as exc:
            errors += quiet_errors + [_reason("rmdir", name, exc)]
    return tuple(errors)
