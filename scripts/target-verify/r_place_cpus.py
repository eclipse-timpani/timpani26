# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
CPU lists in the kernel format, and joining a cgroup before setting the
CPU affinity (bundle R runner, runner.md 3.2-3.3).

This module has no other bundle R import, so that the exec wrapper
r_place_exec.py stays small and starts fast.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Callable, FrozenSet, Iterable, List

EMPTY_LIST_TEXT = "-"
RANGE_RE = re.compile(r"^(\d+)(?:-(\d+))?$")


def parse_cpu_list(text: str) -> FrozenSet[int]:
    """"24-31", "2,3", "0-1,4" -> set of CPUs; "" -> empty set.

    Raises ValueError on any other text (C-4: no silent repair).
    """
    stripped = text.strip()
    if not stripped:
        return frozenset()
    cpus: List[int] = []
    for part in stripped.split(","):
        match = RANGE_RE.match(part)
        if match is None:
            raise ValueError(f"bad CPU list {text.strip()!r}")
        first = int(match.group(1))
        last = int(match.group(2)) if match.group(2) is not None else first
        if last < first:
            raise ValueError(f"bad CPU range {part!r}")
        cpus.extend(range(first, last + 1))
    return frozenset(cpus)


def format_cpu_list(cpus: Iterable[int]) -> str:
    """Kernel style (Cpus_allowed_list): "30-31", "0-1,4"; empty -> "-"."""
    ordered = sorted(set(cpus))
    if not ordered:
        return EMPTY_LIST_TEXT
    parts: List[str] = []
    start = previous = ordered[0]
    for cpu in ordered[1:] + [None]:
        if cpu is not None and cpu == previous + 1:
            previous = cpu
            continue
        parts.append(str(start) if start == previous
                     else f"{start}-{previous}")
        if cpu is not None:
            start = previous = cpu
    return ",".join(parts)


def join_and_pin(procs_path: Path, cpus: FrozenSet[int], pid: int,
                 write_text: Callable[[Path, str], None],
                 setaffinity: Callable[[int, FrozenSet[int]], None]) -> None:
    """Write pid into a cgroup.procs file, then set its CPU affinity.

    The order matters: before the move the process is in a cpuset without
    the isolated CPUs, so the affinity call would fail with EINVAL.
    Errors propagate as OSError.
    """
    write_text(procs_path, f"{pid}\n")
    setaffinity(pid, cpus)
