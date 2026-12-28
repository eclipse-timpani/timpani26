# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
procfs readers for the placement check of the bundle R runner
(runner.md 3.6).

Every reader takes a directory <proc>/<pid>/task/<tid> (or the proc root)
as a parameter, so tests give a fake tree. Formats from proc(5):
- stat: the fields after the LAST ")" start with field 3 (state);
  utime is field 14, stime 15 (clock ticks), processor 39, rt_priority
  40, policy 41. The split after the last ")" is needed because comm may
  contain spaces or ")".
- status: "Cpus_allowed_list:\t<list>", "voluntary_ctxt_switches:\t<n>",
  "nonvoluntary_ctxt_switches:\t<n>".
- schedstat: run ns, wait ns, slices (needs CONFIG_SCHED_INFO).
- sched: "se.nr_migrations : <n>" (needs CONFIG_SCHED_DEBUG on 6.12).
A reader returns None when its file cannot be read: the thread is gone or
the kernel does not provide the file. A file with unexpected content raises
ValueError; nothing is guessed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import FrozenSet, Optional, Tuple

from r_place_cpus import parse_cpu_list

FIRST_FIELD_AFTER_COMM = 3
FIELD_UTIME = 14
FIELD_STIME = 15
FIELD_PROCESSOR = 39
FIELD_RT_PRIORITY = 40
FIELD_POLICY = 41
SCHEDSTAT_VALUES = 3
SCHEDSTAT_ZERO = (0, 0, 0)
STATUS_ALLOWED = "Cpus_allowed_list"
STATUS_NVCSW = "voluntary_ctxt_switches"
STATUS_NIVCSW = "nonvoluntary_ctxt_switches"
NR_MIGRATIONS_RE = re.compile(r"^se\.nr_migrations\s*:\s*(\d+)\s*$",
                              re.MULTILINE)


@dataclass(frozen=True)
class StatFields:
    last_cpu: int
    rt_priority: int
    policy: int
    utime_ticks: int
    stime_ticks: int


@dataclass(frozen=True)
class StatusFields:
    allowed: FrozenSet[int]
    nvcsw: int
    nivcsw: int


def _read(path: Path) -> Optional[str]:
    try:
        return path.read_text(errors="replace")
    except OSError:
        return None


def read_comm(task_dir: Path) -> Optional[str]:
    text = _read(task_dir / "comm")
    if text is None:
        return None
    return text[:-1] if text.endswith("\n") else text


def _stat_field(fields: Tuple[str, ...], number: int) -> int:
    return int(fields[number - FIRST_FIELD_AFTER_COMM])


def read_stat_fields(task_dir: Path) -> Optional[StatFields]:
    text = _read(task_dir / "stat")
    if text is None:
        return None
    end_of_comm = text.rfind(")")
    if end_of_comm < 0:
        raise ValueError(f"no ')' in {task_dir / 'stat'}")
    fields = tuple(text[end_of_comm + 1:].split())
    if len(fields) <= FIELD_POLICY - FIRST_FIELD_AFTER_COMM:
        raise ValueError(f"too few fields in {task_dir / 'stat'}")
    return StatFields(last_cpu=_stat_field(fields, FIELD_PROCESSOR),
                      rt_priority=_stat_field(fields, FIELD_RT_PRIORITY),
                      policy=_stat_field(fields, FIELD_POLICY),
                      utime_ticks=_stat_field(fields, FIELD_UTIME),
                      stime_ticks=_stat_field(fields, FIELD_STIME))


def read_status_fields(task_dir: Path) -> Optional[StatusFields]:
    text = _read(task_dir / "status")
    if text is None:
        return None
    values = {}
    for line in text.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            values[key] = value.strip()
    missing = [key for key in (STATUS_ALLOWED, STATUS_NVCSW, STATUS_NIVCSW)
               if key not in values]
    if missing:
        raise ValueError(f"{task_dir / 'status'} lacks {','.join(missing)}")
    return StatusFields(allowed=parse_cpu_list(values[STATUS_ALLOWED]),
                        nvcsw=int(values[STATUS_NVCSW]),
                        nivcsw=int(values[STATUS_NIVCSW]))


def read_schedstat(task_dir: Path) -> Optional[Tuple[int, int, int]]:
    text = _read(task_dir / "schedstat")
    if text is None:
        return None
    parts = text.split()
    if len(parts) != SCHEDSTAT_VALUES:
        raise ValueError(f"unexpected {task_dir / 'schedstat'}: {text!r}")
    return int(parts[0]), int(parts[1]), int(parts[2])


def read_measured_schedstat(task_dir: Path, switches: Optional[int]
                            ) -> Optional[Tuple[int, int, int]]:
    """schedstat, or None if it is all zero for a thread that has run
    (switches: its context switches): sched_info accounting is off."""
    schedstat = read_schedstat(task_dir)
    if schedstat == SCHEDSTAT_ZERO and switches != 0:
        return None
    return schedstat


def read_nr_migrations(task_dir: Path) -> Optional[int]:
    text = _read(task_dir / "sched")
    if text is None:
        return None
    match = NR_MIGRATIONS_RE.search(text)
    return int(match.group(1)) if match else None


def _numeric_entries(directory: Path) -> Tuple[int, ...]:
    try:
        names = [entry.name for entry in directory.iterdir()]
    except OSError:
        return ()
    return tuple(sorted(int(name) for name in names if name.isdigit()))


def list_pids(proc: Path) -> Tuple[int, ...]:
    return _numeric_entries(proc)


def list_tids(proc: Path, pid: int) -> Tuple[int, ...]:
    return _numeric_entries(proc / str(pid) / "task")
