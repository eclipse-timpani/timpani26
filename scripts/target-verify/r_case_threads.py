# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
CPU time of the threads of timpani-n over the window, for the question
what its monitor thread costs (feature 013). Records only, no check.

- write_threads: n_threads_start.txt and n_threads_end.txt, at the window
  start and end. First line "unix=<wall> clk_tck=<n> pid=<n>", then one
  line of key=value words per thread. n/a: not readable, or the kernel
  does not measure it. Without the process: one line error=<reason>.
- note_thread_keys: the n_mon_*, n_all_* and n_threads_unmatched keys of
  result.txt, computed from the two files by the stop path.

The threads of timpani-n have no names of their own, so the monitor thread
is found by its policy and priority; two threads with both give n/a.
utime and stime count whole clock ticks, too coarse for a thread that runs
for some microseconds per wake-up; the keys use run_ns of schedstat.

Nothing here raises. A file that cannot be written is a tool error with
the key <name>_error, as for the irq snapshots (write_irq_file).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Mapping, Optional, Tuple, TypeVar

from r_case_ctx import RunContext
from r_case_record import NA, fmt3, fmt6
from r_place_proc import (list_tids, read_comm, read_measured_schedstat,
                          read_stat_fields, read_status_fields)

THREADS_START = "n_threads_start"
THREADS_END = "n_threads_end"
# DeadlineMonitor::FIFO_PRIORITY in timpani-n/src/deadline_monitor.h; its
# apply_rt_priority() sets it with SCHED_FIFO (1 in linux/sched.h).
MONITOR_RT_PRIORITY = 97
POLICY_SCHED_FIFO = 1
NS_PER_S = 1e9
VALUE_MAX = 2 ** 64 - 1              # the counters of the kernel are u64
PERCENT = 100
ERROR_NOT_STARTED = "not_started"
ERROR_NO_PROCESS = "no_process"

T = TypeVar("T")
N = TypeVar("N", int, float)
Words = Mapping[str, str]
Keys = Tuple[Tuple[str, str], ...]


@dataclass(frozen=True)
class ThreadsFile:
    unix: Optional[float]
    threads: Mapping[int, Words]          # tid -> the words of its line


# ------------------------------------------------------------- the files

def _read(reader: Callable[[Path], Optional[T]],
          task_dir: Path) -> Optional[T]:
    """None also for a file with unexpected content."""
    try:
        return reader(task_dir)
    except ValueError:
        return None


def _text(value: Optional[object]) -> str:
    return NA if value is None else str(value)


def thread_line(proc: Path, pid: int, tid: int) -> str:
    """One thread; a blank in comm is written as "_" (one word)."""
    task_dir = proc / str(pid) / "task" / str(tid)
    comm = read_comm(task_dir)
    stat = _read(read_stat_fields, task_dir)
    status = _read(read_status_fields, task_dir)
    switches = None if status is None else status.nvcsw + status.nivcsw
    run_ns, wait_ns, slices = _read(
        lambda path: read_measured_schedstat(path, switches),
        task_dir) or (None, None, None)
    values = (
        ("tid", tid), ("comm", "_".join((comm or "").split()) or None),
        ("policy", stat and stat.policy),
        ("rt_priority", stat and stat.rt_priority),
        ("run_ns", run_ns), ("wait_ns", wait_ns), ("slices", slices),
        ("utime_ticks", stat and stat.utime_ticks),
        ("stime_ticks", stat and stat.stime_ticks),
        ("last_cpu", stat and stat.last_cpu))
    return " ".join(f"{key}={_text(value)}" for key, value in values)


def threads_text(proc: Path, pid: Optional[int], wall: Callable[[], float],
                 clk_tck: int) -> str:
    if pid is None:
        return f"error={ERROR_NOT_STARTED}\n"
    unix = wall()
    lines = [thread_line(proc, pid, tid) for tid in list_tids(proc, pid)]
    if not lines:
        return f"error={ERROR_NO_PROCESS}\n"
    head = f"unix={fmt6(unix)} clk_tck={clk_tck} pid={pid}"
    return "\n".join([head, *lines]) + "\n"


def write_threads(ctx: RunContext, name: str) -> None:
    """Write <name>.txt (THREADS_START or THREADS_END)."""
    child = ctx.children.get("n")
    text = threads_text(ctx.deps.roots.proc,
                        None if child is None else child.popen.pid,
                        ctx.wall, os.sysconf("SC_CLK_TCK"))
    try:
        with open(ctx.run_file(f"{name}.txt"), "x",
                  encoding="utf-8") as out:
            out.write(text)
    except OSError as exc:
        ctx.tool_errors += 1
        ctx.note(f"{name}_error", exc.strerror or str(exc))
        ctx.events.event("tool", name=name, status="error")


# -------------------------------------------------------------- the keys

def _number(words: Words, key: str, kind: Callable[[str], N]
            ) -> Optional[N]:
    """None also for a value no counter can have ("nan", too large), so
    that the computations below cannot fail."""
    try:
        value = kind(words.get(key, NA))
    except ValueError:
        return None
    return value if 0 <= value <= VALUE_MAX else None


def parse_threads(text: str) -> Optional[ThreadsFile]:
    """None for a file without threads (empty, or an error line)."""
    rows = [dict(word.split("=", 1) for word in line.split() if "=" in word)
            for line in text.splitlines()]
    threads: Dict[int, Words] = {}
    for words in rows[1:]:
        tid = _number(words, "tid", int)
        if tid is not None:
            threads[tid] = words
    if not threads:
        return None
    return ThreadsFile(_number(rows[0], "unix", float), threads)


def monitor_tid(found: ThreadsFile) -> Optional[int]:
    """The one SCHED_FIFO thread with the priority of the monitor."""
    wanted = (POLICY_SCHED_FIFO, MONITOR_RT_PRIORITY)
    tids = [tid for tid, words in found.threads.items()
            if (_number(words, "policy", int),
                _number(words, "rt_priority", int)) == wanted]
    return tids[0] if len(tids) == 1 else None


def _delta(start: ThreadsFile, end: ThreadsFile, tid: Optional[int],
           key: str) -> Optional[int]:
    """None if a value is missing or went back (the tid was used again)."""
    if tid is None:
        return None
    first = _number(start.threads[tid], key, int)
    last = _number(end.threads[tid], key, int)
    if first is None or last is None or last < first:
        return None
    return last - first


def _percent(run_ns: Optional[int], interval_s: Optional[float]) -> str:
    if run_ns is None or interval_s is None or interval_s <= 0:
        return NA
    return fmt3(run_ns / (interval_s * NS_PER_S) * PERCENT)


def _all_run_ns(start: ThreadsFile, end: ThreadsFile) -> Optional[int]:
    """The sum over the threads of both files; None if one is not known,
    because a sum without it would be too small."""
    deltas = [_delta(start, end, tid, "run_ns")
              for tid in start.threads if tid in end.threads]
    if not deltas or None in deltas:
        return None
    return sum(delta for delta in deltas if delta is not None)


def _interval_s(start: ThreadsFile, end: ThreadsFile) -> Optional[float]:
    if start.unix is None or end.unix is None:
        return None
    return end.unix - start.unix


KEY_NAMES = ("n_mon_tid", "n_mon_run_ns_delta", "n_mon_slices_delta",
             "n_mon_interval_s", "n_mon_cpu_pct", "n_mon_run_ns_per_slice",
             "n_mon_last_cpu", "n_all_run_ns_delta", "n_all_cpu_pct",
             "n_threads_unmatched")


def thread_keys(start: Optional[ThreadsFile],
                end: Optional[ThreadsFile]) -> Keys:
    """The keys of result.txt, in KEY_NAMES order."""
    if start is None or end is None:
        return tuple((name, NA) for name in KEY_NAMES)
    tid = monitor_tid(start)
    if tid != monitor_tid(end):
        tid = None
    interval_s = _interval_s(start, end)
    run_ns = _delta(start, end, tid, "run_ns")
    slices = _delta(start, end, tid, "slices")
    per_slice = round(run_ns / slices) if run_ns is not None and slices \
        else None
    last_cpu = None if tid is None else end.threads[tid].get("last_cpu")
    all_run_ns = _all_run_ns(start, end)
    unmatched = len(set(start.threads) ^ set(end.threads))
    return tuple(zip(KEY_NAMES, (
        _text(tid), _text(run_ns), _text(slices), fmt6(interval_s),
        _percent(run_ns, interval_s), _text(per_slice), _text(last_cpu),
        _text(all_run_ns), _percent(all_run_ns, interval_s),
        str(unmatched))))


def _load(path: Path) -> Optional[ThreadsFile]:
    try:
        return parse_threads(path.read_text(errors="replace"))
    except OSError:
        return None


def note_thread_keys(ctx: RunContext) -> None:
    """Every run gets the keys; n/a if it did not reach the window end."""
    for key, value in thread_keys(
            _load(ctx.run_file(f"{THREADS_START}.txt")),
            _load(ctx.run_file(f"{THREADS_END}.txt"))):
        ctx.note(key, value)
