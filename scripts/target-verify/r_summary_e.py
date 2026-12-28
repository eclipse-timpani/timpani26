# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Series E checks of the run summary (feature 008 P1: a posted Event becomes
one Job or is rejected and nothing is created; DMISS, MIT violations and
queue overflow are detected, counted and reported). r_summary.py hands
every case whose name starts with "E-" here, with its common checks.

Every check compares with a number taken from the run itself (an exact
identity of two counters) or derived from the case options and a rule of
the code (r_summary_e_rules.py); no check is "more than 0". What the code
does not guarantee is recorded, not judged (E_RECORDS).

Checks: the common ones of r_summary.py (check_sink_faults replaced by the
series E one, which adds the L2 reports to the forwarded faults), the
B-common ones of r_summary_b.py, the post and Job checks
(r_summary_e_jobs.py) and the fault-path checks (r_summary_e_faults.py).
On ENQ_LAST_RECORD_DEVICES the ENQ_LAST_RECORD_CHECKS of the throttling
cases (E-miss, E-full, like B-lone-on) are records.

Sources: R result.txt, N timpani_log_stats, O o_log_stats, K kmsg_delta,
E evt_stats (evttask summary, Event lines of timpani-n, L2 faults at
timpani-o and the sink, slot counters).
"""

from __future__ import annotations

import dataclasses
from typing import Callable, List, Sequence, Tuple

import r_summary_e_rules as rules
import r_summary_olost
from r_config import CPUSET_CASE, L2ONLY_CASE, OLOST_CASE
from r_summary_b import (ENQ_LAST_RECORD_CHECKS, ENQ_LAST_RECORD_DEVICES,
                         b_common_checks)
from r_summary_core import NA, RECORD, Check, Run, device_of, value
from r_summary_e_base import (FULL, MISS, NORM, active_seconds, evt_args,
                              to_int)
from r_summary_e_faults import fault_checks
from r_summary_e_jobs import common_e_checks

E_PREFIX = "E-"
THROTTLE_CASES = (MISS, FULL)
# Cases with the evttask options of E-norm, judged as E-norm.
NORM_LIKE_CASES = (L2ONLY_CASE, CPUSET_CASE)
SINK_CHECK = "check_sink_faults"
Key = Tuple[str, str]


def is_e_case(case: str) -> bool:
    return case.startswith(E_PREFIX)


def records_on_device(run: Run, checks: Sequence[Check]) -> List[Check]:
    """As for B-lone-on: on b2 a throttled task can stall (6.18 ENQ_LAST
    limit), so these checks are records there."""
    if run.case not in THROTTLE_CASES or \
            device_of(run) not in ENQ_LAST_RECORD_DEVICES:
        return list(checks)
    return [Check(c.name, RECORD, ()) if c.name in ENQ_LAST_RECORD_CHECKS
            else c for c in checks]


def e_checks(run: Run, common: Sequence[Check]) -> Tuple[Check, ...]:
    """The common checks without the B sink check (fault_checks has the
    series E one), the B-common ones, then the series E checks. E-l2only
    and E-cpuset have the options of E-norm and are judged as E-norm;
    E-olost has those of E-miss and is judged as E-miss, except for the
    checks that r_summary_olost.py replaces or turns into records."""
    if run.case == OLOST_CASE:
        checks = e_checks(dataclasses.replace(run, case=MISS), common)
        return r_summary_olost.adjust(run, checks)
    if run.case in NORM_LIKE_CASES:
        run = dataclasses.replace(run, case=NORM)
    base = [c for c in common if c.name != SINK_CHECK]
    return tuple(records_on_device(
        run, base + b_common_checks(run) + common_e_checks(run) +
        fault_checks(run)))


# ---------------------------------------------------------------- records

E_RECORD_KEYS: Tuple[Key, ...] = (
    tuple(("E", k) for k in (
        "app_posted", "app_accepted", "app_rejected_inactive",
        "app_rejected_full", "app_received", "app_late", "app_pending",
        "app_order_errors", "app_poster_skipped", "app_result",
        "evt_cnt_arrivals", "evt_cnt_missed", "evt_cnt_mit_viol",
        "evt_cnt_overflow", "evt_cnt_cancelled", "evt_cnt_abandoned",
        "evt_resp_max_ns", "evt_gen", "n_activated",
        "n_dmiss_report_counts", "n_mit_reports", "n_mit_count_sum",
        "n_mit_gap_min_ms", "n_overflow_lines", "o_l2_mit", "o_l2_mit_sum",
        "sink_l2_mit", "sink_l2_mit_sum", "evt_mid_shm",
        "evt_mid_cnt_arrivals", "evt_mid_cnt_started",
        "evt_mid_cnt_completed", "evt_mid_cnt_missed"))
    + (("N", "faults_forwarded"), ("N", "faults_forwarded_without_dmiss"),
       ("O", "o_faults_received_type_2"), ("N", "stats_promotions"),
       ("R", "evt_app_exit_status"), ("R", "cbs_task_migrations_delta")))

E_RECORDS: Tuple[Tuple[Callable[[str], bool], Tuple[Key, ...]], ...] = (
    (is_e_case, E_RECORD_KEYS),
)


def _active_s(run: Run) -> str:
    seconds = active_seconds(run)
    return NA if seconds is None else f"{seconds:.3f}"


def _posts_min(run: Run) -> str:
    seconds = active_seconds(run)
    skipped = to_int(value(run, "E", "app_poster_skipped"))
    if seconds is None or skipped is None:
        return NA
    return str(rules.posts_min(evt_args(run.case), seconds, skipped))


def _posts_margin(run: Run) -> str:
    """Arrivals above posts_min: how much of E_STAMP_TOL_S the uncounted
    wake delays of the poster left (r_summary_e_rules.py)."""
    low = _posts_min(run)
    arrivals = to_int(value(run, "E", "evt_cnt_arrivals"))
    return NA if low == NA or arrivals is None else str(arrivals - int(low))


def _mit_range(run: Run) -> str:
    arrivals = to_int(value(run, "E", "evt_cnt_arrivals"))
    if arrivals is None:
        return NA
    low, high = rules.mit_range(evt_args(run.case), arrivals)
    return f"{low}..{high}"


def _sure_misses(run: Run) -> str:
    received = to_int(value(run, "E", "app_received"))
    return NA if received is None else str(
        rules.sure_misses(evt_args(run.case), received))


def _first_dmiss_s(run: Run) -> str:
    """From the activation of the source to the first L2 dmiss line; n/a
    without one. For reading a failed check_evt_no_dmiss: an unbound worker
    looks at its source every 10 ms, so the first Event after the activation
    can be taken after its deadline (README 15.3)."""
    start = rules.to_float(value(run, "E", "n_activated_first_unix"))
    first = rules.to_float(value(run, "E", "n_dmiss_first_unix"))
    return NA if start is None or first is None else f"{first - start:.3f}"


E_DERIVED: Tuple[Tuple[Callable[[str], bool], str,
                       Callable[[Run], str]], ...] = (
    (is_e_case, "evt_active_s", _active_s),
    (is_e_case, "evt_posts_min", _posts_min),
    (is_e_case, "evt_posts_margin", _posts_margin),
    (is_e_case, "evt_mit_expected", _mit_range),
    (is_e_case, "evt_sure_misses", _sure_misses),
    (lambda case: case == NORM or case in NORM_LIKE_CASES,
     "evt_first_dmiss_after_active_s", _first_dmiss_s),
)
