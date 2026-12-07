# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Helpers of the series E checks (r_summary_e*.py): the check runner over
named keys, the case options and the run times taken from the stamps.
"""

from __future__ import annotations

from typing import Callable, Dict, Optional, Sequence, Tuple

import r_summary_e_rules as rules
from r_config import DEFAULT_CONFIG
from r_summary_core import FAIL, PASS, Check, Run, value

NORM, MISS, BURST, FULL, STOP = ("E-norm", "E-miss", "E-burst", "E-full",
                                 "E-stop")
Key = Tuple[str, str]
Test = Callable[[Dict[str, str]], bool]


def evt_args(case: str) -> rules.EvtArgs:
    return rules.parse_args(DEFAULT_CONFIG.cases[case].consumer_args)


def E(key: str) -> Key:            # noqa: N802 (a source tag, like R/N/O)
    return ("E", key)


def judge(name: str, run: Run, needs: Sequence[Key], test: Test) -> Check:
    """pass if test(values) holds; fail listing the missing keys."""
    values = {key: value(run, source, key) for source, key in needs}
    missing = tuple(key for key, v in values.items() if v is None)
    if missing:
        return Check(name, FAIL, missing)
    try:
        ok = test({k: v for k, v in values.items() if v is not None})
    except (ValueError, ZeroDivisionError):
        ok = False
    return Check(name, PASS if ok else FAIL, ())


def n(values: Dict[str, str], key: str) -> int:
    return int(values[key])


def to_int(text: Optional[str]) -> Optional[int]:
    return int(text) if text is not None and text.isdigit() else None


# ------------------------------------------------------------- run times

def active_seconds(run: Run) -> Optional[float]:
    """Time the source accepted posts: activation to the SIGINT of evttask
    or the deactivation, whichever is first."""
    start = rules.to_float(value(run, "E", "n_activated_first_unix"))
    stop = rules.to_float(value(run, "R", "evt_app_stop_unix"))
    deact = rules.to_float(value(run, "E", "n_deactivated_first_unix"))
    if start is None or stop is None:
        return None
    end = stop if deact is None else min(stop, deact)
    return end - start


def app_seconds(run: Run) -> Optional[float]:
    start = rules.to_float(value(run, "R", "consumer_start_unix"))
    stop = rules.to_float(value(run, "R", "evt_app_stop_unix"))
    return None if start is None or stop is None else stop - start


def inactive_seconds(run: Run) -> Optional[float]:
    deact = rules.to_float(value(run, "E", "n_deactivated_first_unix"))
    stop = rules.to_float(value(run, "R", "evt_app_stop_unix"))
    return None if deact is None or stop is None else stop - deact


def with_time(name: str, seconds: Optional[float], key: str,
              make: Callable[[float], Check]) -> Check:
    return Check(name, FAIL, (key,)) if seconds is None else make(seconds)
