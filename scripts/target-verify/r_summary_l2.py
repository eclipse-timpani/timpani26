# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Summary checks of the allowed-CPU check of timpani-n before an L2 task is
bound (SRS-008 FR-N-033, AC-008-19), added by r_summary_p1.adjust.

- check_l2_not_bound: the number of "[main] L2 task not bound: " lines of
  the whole run (N l2_not_bound_lines). 0 where cbs_task may run on its
  CPU from the first moment timpani-n can find it (E-norm: placed before
  timpani-n starts; B-late-t and E-olost: every application thread starts
  on the CBS CPU), 1 in E-cpuset. A record in the other B and E cases: in B-late
  (layout L-C) cbs_task is on the TT CPU until the runner pins it, so a
  scan in between writes the line and is right to do so. The R cases have
  the key alone, no check.
- check_late_found_count: the number of "[main] Late binding: found " lines
  of the whole run (N late_binding_found_lines). Each one applies the
  stored table again, so a daemon that goes on after the binding shows
  more: 0 in E-norm (every task is bound at the first apply), 1 in
  E-cpuset, 1 or 2 in B-late-t and E-olost (the two applications can be
  found by one scan or by two). A record in the other B and E cases.
- check_l2_blocked and check_l2_bound_after_move (E-cpuset only): the
  rules of r_cpuset_rules.py over the keys of result.txt.

The other checks of E-cpuset are those of E-norm (r_summary_e.e_checks).
They hold unchanged; the reason for each one that the late binding could
touch is in the README, section 15.
"""

from __future__ import annotations

import types
from typing import Callable, List, Mapping, Tuple

from r_config import (CPUSET_CASE, DEFAULT_CONFIG, LATE_T_CASE,
                      OLOST_CASE)
from r_cpuset_rules import (BLOCKED_KEYS, BOUND_AFTER_KEY, BOUND_KEYS,
                            DMISS_KEYS, blocked_problems,
                            is_bound_after_move)
from r_summary_b import is_b_case
from r_summary_core import (RECORD, Check, Run, check_keys, equals,
                            in_range)
from r_summary_e import is_e_case

Key = Tuple[str, str]
NOT_BOUND_CHECK = "check_l2_not_bound"
NOT_BOUND_LINES: Key = ("N", "l2_not_bound_lines")
NOT_BOUND_EXPECTED: Mapping[str, str] = types.MappingProxyType({
    "E-norm": "0", LATE_T_CASE: "0", CPUSET_CASE: "1", OLOST_CASE: "0"})
FOUND_CHECK = "check_late_found_count"
FOUND_LINES: Key = ("N", "late_binding_found_lines")
FOUND_RANGE: Mapping[str, Tuple[int, int]] = types.MappingProxyType({
    "E-norm": (0, 0), LATE_T_CASE: (1, 2), CPUSET_CASE: (1, 1),
    OLOST_CASE: (1, 2)})


def has_cbs_task(case_name: str) -> bool:
    case = DEFAULT_CONFIG.cases.get(case_name)
    return case is not None and case.consumer


def check_l2_not_bound(run: Run) -> Check:
    expected = NOT_BOUND_EXPECTED.get(run.case)
    if expected is None:
        return Check(NOT_BOUND_CHECK, RECORD, ())
    return check_keys(NOT_BOUND_CHECK, run, (NOT_BOUND_LINES,),
                      equals(expected))


def check_late_found_count(run: Run) -> Check:
    limits = FOUND_RANGE.get(run.case)
    if limits is None:
        return Check(FOUND_CHECK, RECORD, ())
    return check_keys(FOUND_CHECK, run, (FOUND_LINES,),
                      lambda count: in_range(int(count), *limits))


def cpuset_checks(run: Run) -> List[Check]:
    return [
        check_keys("check_l2_blocked", run,
                   tuple(("R", key) for key in BLOCKED_KEYS),
                   lambda *values: not blocked_problems(
                       dict(zip(BLOCKED_KEYS, values)))),
        check_keys("check_l2_bound_after_move", run,
                   tuple(("R", key) for key in BOUND_KEYS),
                   is_bound_after_move)]


def l2_checks(run: Run) -> List[Check]:
    checks: List[Check] = []
    if has_cbs_task(run.case) and (is_b_case(run.case) or
                                   is_e_case(run.case)):
        checks += [check_l2_not_bound(run), check_late_found_count(run)]
    if run.case == CPUSET_CASE:
        checks += cpuset_checks(run)
    return checks


CPUSET_RECORDS: Tuple[Key, ...] = tuple(("R", key) for key in (
    "cpuset_not_bound_cpu", "cpuset_not_bound_allowed",
    "cpuset_cbs_allowed", "cpuset_cbs_allowed_proc", BOUND_AFTER_KEY)
    + DMISS_KEYS)
L2_RECORDS: Tuple[Tuple[Callable[[str], bool], Tuple[Key, ...]], ...] = (
    (has_cbs_task, (NOT_BOUND_LINES, FOUND_LINES)),
    (lambda case: case == CPUSET_CASE, CPUSET_RECORDS),
)
