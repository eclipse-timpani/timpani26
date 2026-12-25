# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Shared parts of the run summary (r_summary.py and r_summary_b.py): the run
and check types, the verdict words and the check helpers. Kept apart so
that the bundle B checks can use them without importing r_summary itself.

A pass/fail check whose input is missing, "n/a" or "-" gives fail and the
key is listed in missing=.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Mapping, Optional, Sequence, Tuple

NA = "n/a"
UNKNOWN_VALUES = ("", NA, "-")
PASS, FAIL, RECORD = "pass", "fail", "record"
KEY_RE = re.compile(r"^([A-Za-z0-9_]+)=(.*)$")


@dataclass(frozen=True)
class Run:
    name: str
    case: str
    rep: int
    data: Mapping[str, Mapping[str, str]]
    cpu_tt: Optional[Mapping[int, int]]


@dataclass(frozen=True)
class Check:
    name: str
    verdict: str
    missing: Tuple[str, ...]
    reason: str = ""              # why a check is a record (no spaces)


def read_keys(path: Path) -> Dict[str, str]:
    """The key=value lines of a run file; {} if it cannot be read."""
    values: Dict[str, str] = {}
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError:
        return values
    for line in lines:
        match = KEY_RE.match(line)
        if match is not None:
            values[match.group(1)] = match.group(2)
    return values


def value(run: Run, source: str, key: str) -> Optional[str]:
    found = run.data.get(source, {}).get(key)
    return None if found is None or found in UNKNOWN_VALUES else found


def check_keys(name: str, run: Run, needs: Sequence[Tuple[str, str]],
               test: Callable[..., bool]) -> Check:
    """pass if test(*values) holds; fail with missing keys listed."""
    values = [value(run, source, key) for source, key in needs]
    missing = tuple(key for (_, key), v in zip(needs, values) if v is None)
    if missing:
        return Check(name, FAIL, missing)
    try:
        ok = test(*values)
    except ValueError:
        ok = False
    return Check(name, PASS if ok else FAIL, ())


def equals(expected: str) -> Callable[..., bool]:
    return lambda *values: all(v == expected for v in values)


def positive(*values: str) -> bool:
    return all(float(v) > 0 for v in values)


def zero_sum(*values: str) -> bool:
    """Every count is a whole number and their sum is 0."""
    return sum(int(v) for v in values) == 0 and \
        all(int(v) >= 0 for v in values)


def in_range(number: int, low: int, high: int) -> bool:
    return low <= number <= high


def device_of(run: Run) -> str:
    """The device id at the front of the run name ("b2_<commit>_...")."""
    return run.name.split("_", 1)[0]
