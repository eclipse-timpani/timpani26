# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Keys and rules of case E-cpuset (allowed-CPU check of timpani-n before an
L2 task is bound; SRS-008 FR-N-033, AC-008-19). Pure functions over the
key=value texts of result.txt, so that the runner (r_case_cpuset.py) and
the summary (r_summary_l2.py) judge the same facts by one rule.

Blocked (facts at the end of the hold): one line "L2 task not bound" with
the CBS CPU of the table and reason=CPU_NOT_ALLOWED, no "Late binding:
found" line (so no re-apply), no CBS registration, no active Event source
of cbs_task, cbs_task not SCHED_EXT, its allowed CPUs the ones in the line
and without the CBS CPU; tt_task registered and SCHED_EXT.

Bound after the move: found, registered and done lines in that order,
none of them before the move began, done at most BIND_MAX_S after the
last pin. The late binding scan can run between the cgroup move and the
last pin (cbs_task is then already allowed on its CPU), so the lines may
come before the end of the move; that is a good run.
"""

from __future__ import annotations

from typing import List, Mapping, Tuple

from r_config import CBS_TASK, POLICY_SCHED_EXT
from r_place_cpus import parse_cpu_list

BIND_MAX_S = 3.0          # late binding within 3 s, as for B-late
DMISS_SPAN_S = 3.0        # DMISS lines counted before and after
REASON_NOT_ALLOWED = "CPU_NOT_ALLOWED"
BLOCKED_KEYS = (
    "cpuset_cbs_cpu", "cpuset_unresolved", "cpuset_not_bound_lines",
    "cpuset_not_bound_cpu", "cpuset_not_bound_allowed",
    "cpuset_not_bound_reason", "cpuset_found_lines",
    "cpuset_cbs_registered_lines", "cpuset_evt_activated_lines",
    "cpuset_cbs_policy", "cpuset_cbs_allowed",
    "cpuset_tt_registered_lines", "cpuset_tt_policy")
BOUND_KEYS = (
    "cpuset_found_before_move_lines", "cpuset_move_start_unix",
    "cpuset_found_unix", "cpuset_registered_unix", "cpuset_done_unix",
    "cpuset_move_end_unix")
BOUND_AFTER_KEY = "cpuset_done_after_move_s"
DMISS_KEYS = ("cpuset_tt_dmiss_3s_before", "cpuset_tt_dmiss_3s_after")


def _allowed_problems(values: Mapping[str, str]) -> List[str]:
    """The CPU list of the thread against the one in the log line."""
    try:
        thread = parse_cpu_list(values["cpuset_cbs_allowed"])
        logged = parse_cpu_list(values["cpuset_not_bound_allowed"])
        cbs_cpu = int(values["cpuset_cbs_cpu"])
    except ValueError:
        return ["cpuset_cbs_allowed"]
    good = bool(thread) and thread == logged and cbs_cpu not in thread
    return [] if good else ["cpuset_cbs_allowed"]


def blocked_problems(values: Mapping[str, str]) -> Tuple[str, ...]:
    """The keys of BLOCKED_KEYS whose value is not the one of a blocked
    task; () for a good run. Every key must be in values."""
    ext = str(POLICY_SCHED_EXT)
    tt_lines = values["cpuset_tt_registered_lines"]
    policy = values["cpuset_cbs_policy"]
    good = {
        "cpuset_unresolved": values["cpuset_unresolved"] == CBS_TASK,
        "cpuset_not_bound_lines": values["cpuset_not_bound_lines"] == "1",
        "cpuset_not_bound_cpu":
            values["cpuset_not_bound_cpu"] == values["cpuset_cbs_cpu"],
        "cpuset_not_bound_reason":
            values["cpuset_not_bound_reason"] == REASON_NOT_ALLOWED,
        "cpuset_found_lines": values["cpuset_found_lines"] == "0",
        "cpuset_cbs_registered_lines":
            values["cpuset_cbs_registered_lines"] == "0",
        "cpuset_evt_activated_lines":
            values["cpuset_evt_activated_lines"] == "0",
        "cpuset_cbs_policy": policy.isdigit() and policy != ext,
        "cpuset_tt_registered_lines":
            tt_lines.isdigit() and int(tt_lines) >= 1,
        "cpuset_tt_policy": values["cpuset_tt_policy"] == ext,
    }
    return tuple([key for key, ok in good.items() if not ok]
                 + _allowed_problems(values))


def is_bound_after_move(early: str, move_start: str, found: str,
                        registered: str, done: str, move_end: str) -> bool:
    """The values of BOUND_KEYS; ValueError if one is not a number."""
    order = [float(t) for t in (move_start, found, registered, done)]
    return int(early) == 0 and order == sorted(order) and \
        order[-1] - float(move_end) <= BIND_MAX_S
