# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Bundle B checks of the run summary (spec section 2, C4, C5). r_summary.py
computes the common checks of a run and hands them here for every case
whose name starts with "B-":

- check_sink_faults becomes 0 <= N.faults_forwarded - S.sink_faults <=
  FAULT_TEARDOWN_TOL (faults in flight at the teardown may be lost).
- B-common checks for every B case; per-case checks of sections 2.2-2.5.
- On ENQ_LAST_RECORD_DEVICES the listed checks of B-lone-on are RECORD
  (the 6.18 ENQ_LAST limit, bpf.c:232-238).

Sources: R result.txt, N timpani_log_stats, O o_log_stats, A app_log_stats,
K kmsg_delta, S the fault_sink summary line (keys with the prefix sink_).
No check reads a clock, gpdata or irq file: bundle B has none of them.
"""

from __future__ import annotations

from typing import Callable, List, Optional, Sequence, Tuple

from r_summary_core import (NA, RECORD, Check, Run, check_keys, device_of,
                            equals, in_range, positive, value, zero_sum)

B_PREFIX = "B-"
FAULT_TEARDOWN_TOL = 3
BE_EPISODE_TOL_LOW = 1
BE_EPISODE_TOL_HIGH = 3
# The CBS entry of r_data/wl_both.yaml (runtime, period), as timpani-n
# prints it in "Registered CBS task in BPF: ... budget=<n>us period=<n>us".
B_CBS_BUDGET_US = "2000"
B_CBS_PERIOD_US = "18000"
KICK_SLOWED_RECORD_CASES = ("B-share",)
ENQ_LAST_RECORD_DEVICES = ("b2",)
ENQ_LAST_RECORD_CASES = ("B-lone-on",)
ENQ_LAST_RECORD_CHECKS = (
    "check_budget_exceeded", "check_be_per_episode", "check_replenished",
    "check_kick_ok", "check_runs_again", "check_n_kick_slowed",
    "check_scx_stable", "check_scx_enabled_until_stop", "check_kmsg_stall",
    "check_kmsg_abnormal")
# B-late and B-late-t (P1) get the normal checks too; their late binding
# checks are in r_summary_p1.py.
QUIET_CASES = ("B-smoke", "B-norm-on", "B-late", "B-late-t")
BUDGET_CASES = ("B-share", "B-lone-on")
SHARE_CASE = "B-share"
LONE_CASE = "B-lone-on"

Key = Tuple[str, str]
BE: Key = ("N", "faults_forwarded_without_dmiss")
PROMOTIONS: Key = ("N", "stats_promotions")
FORWARDED: Key = ("N", "faults_forwarded")
O_TYPE_2: Key = ("O", "o_faults_received_type_2")
SINK_FAULTS: Key = ("S", "sink_faults")
LATE_LIMITS_US = (50, 100, 500, 1000, 5000)     # maps.h:137-141


def is_b_case(case: str) -> bool:
    return case.startswith(B_PREFIX)


def difference(run: Run, first: Key, second: Key) -> Optional[int]:
    """first - second as whole numbers; None if either is not one."""
    values = (value(run, *first), value(run, *second))
    if values[0] is None or values[1] is None:
        return None
    try:
        return int(values[0]) - int(values[1])
    except ValueError:
        return None


def diff_in(low: int, high: int) -> Callable[[str, str], bool]:
    return lambda first, second: in_range(int(first) - int(second), low,
                                          high)


def check_sink_faults(run: Run) -> Check:
    return check_keys("check_sink_faults", run, (FORWARDED, SINK_FAULTS),
                      diff_in(0, FAULT_TEARDOWN_TOL))


def b_common_checks(run: Run) -> List[Check]:
    return [
        check_keys("check_scx_enabled_until_stop", run,
                   (("R", "scx_enabled_until_stop"),), equals("1")),
        check_keys("check_kmsg_abnormal", run,
                   (("K", "kmsg_new_disabled_abnormal"),), equals("0")),
        check_keys("check_stats_final", run, (("N", "stats_final"),),
                   equals("1")),
        check_keys("check_cbs_registered", run,
                   (("N", "cbs_period_us_last"), ("N", "cbs_budget_us_last")),
                   lambda period, budget:
                   (period, budget) == (B_CBS_PERIOD_US, B_CBS_BUDGET_US)),
        check_keys("check_tt_dmiss_window", run,
                   (("N", "tt_dmiss_lines_in_window"),
                    ("N", "tt_dmiss_threshold_before_window")), equals("0")),
    ]


def quiet_checks(run: Run) -> List[Check]:
    """Sections 2.2 and 2.3: no fault, no throttle, no kick, and frames.
    check_frames also for B-norm-on (bundle B review, tests finding 1):
    without it a run where the consumer received nothing would pass."""
    return [
        check_keys("check_no_fault", run,
                   (FORWARDED, ("O", "o_faults_received"), SINK_FAULTS),
                   zero_sum),
        check_keys("check_no_throttle", run,
                   (PROMOTIONS, ("N", "stats_refills")), zero_sum),
        check_keys("check_no_kick", run, (("N", "stats_kicks"),), zero_sum),
        check_keys("check_frames", run,
                   (("A", "p_published"), ("A", "c_frames_in_window")),
                   positive),
    ]


def budget_checks(run: Run) -> List[Check]:
    """Sections 2.4 and 2.5: BUDGET_EXCEED reached timpani-o, one per
    throttle episode (judged through the promotions, D8)."""
    reached = diff_in(0, FAULT_TEARDOWN_TOL)
    return [
        check_keys("check_budget_exceeded", run, (BE, O_TYPE_2),
                   lambda be, o: positive(be, o) and reached(be, o)),
        check_keys("check_be_per_episode", run, (BE, PROMOTIONS),
                   diff_in(-BE_EPISODE_TOL_LOW, BE_EPISODE_TOL_HIGH)),
    ]


def share_checks(run: Run) -> List[Check]:
    return budget_checks(run) + [
        check_keys("check_promoted", run, (PROMOTIONS,), positive)]


def lone_checks(run: Run) -> List[Check]:
    return budget_checks(run) + [
        check_keys("check_replenished", run,
                   (PROMOTIONS, ("N", "stats_refills")), positive),
        check_keys("check_kick_ok", run, (("N", "stats_failed"),),
                   equals("0")),
        check_keys("check_runs_again", run, (("A", "c_frames_in_window"),),
                   positive),
    ]


def case_checks(run: Run) -> List[Check]:
    if run.case in QUIET_CASES:
        return quiet_checks(run)
    if run.case == SHARE_CASE:
        return share_checks(run)
    if run.case == LONE_CASE:
        return lone_checks(run)
    return []


def records_on_device(run: Run, checks: Sequence[Check]) -> List[Check]:
    """ENQ_LAST_RECORD_CHECKS become RECORD for B-lone-on on b2."""
    if run.case not in ENQ_LAST_RECORD_CASES or \
            device_of(run) not in ENQ_LAST_RECORD_DEVICES:
        return list(checks)
    return [Check(c.name, RECORD, ()) if c.name in ENQ_LAST_RECORD_CHECKS
            else c for c in checks]


def b_checks(run: Run, common: Sequence[Check]) -> Tuple[Check, ...]:
    """The checks of a B run: the common ones with the B sink check, the
    B-common ones and those of its case."""
    base = [check_sink_faults(run) if c.name == "check_sink_faults" else c
            for c in common]
    return tuple(records_on_device(
        run, base + b_common_checks(run) + case_checks(run)))


# ---------------------------------------------------------------- records

def _derived(first: Key, second: Key) -> Callable[[Run], str]:
    def compute(run: Run) -> str:
        number = difference(run, first, second)
        return NA if number is None else str(number)
    return compute


_A_DISTRIBUTIONS = tuple(f"{name}_{q}" for name in ("c_cpu_ms", "p_resp_ms")
                         for q in ("p50", "p99", "max"))
B_COMMON_RECORDS: Tuple[Key, ...] = (
    tuple(("N", k) for k in (
        "faults_forwarded", "faults_forwarded_without_dmiss", "fault_lines",
        "tt_dmiss_within_limit", "tt_dmiss_no_limit", "tt_dmiss_threshold",
        "stats_runs", "stats_kicks", "stats_promotions", "stats_refills"))
    + (("O", "o_faults_received_type_1"), ("S", "sink_type_DMISS"),
       ("O", "o_retry_queued"), ("O", "o_fault_queue_full"),
       ("R", "cbs_task_migrations_delta"))
    + tuple(("A", k) for k in (
        "p_published", "p_frames", "c_frames_in_window") + _A_DISTRIBUTIONS
        + ("p_period_ms_min", "p_period_ms_max", "p_flag_deadline_miss"))
    + (("K", "scx_ev_enq_skip_migration_disabled_running"),
       ("K", "scx_ev_enq_skip_migration_disabled_end")))
LONE_RECORDS: Tuple[Key, ...] = (
    tuple(("N", k) for k in (
        "stats_late_avg_us", "stats_late_max_us")
        + tuple(f"stats_late_le_{limit}us" for limit in LATE_LIMITS_US)
        + ("late_within_100us_pct", "late_within_1000us_pct",
           "stats_wake_late_max_us"))
    + (("A", "backlog_at_window_end"), ("A", "published_not_processed")))

B_RECORDS: Tuple[Tuple[Callable[[str], bool], Tuple[Key, ...]], ...] = (
    (is_b_case, B_COMMON_RECORDS),
    (lambda c: c == SHARE_CASE,
     (("N", "slowed_down_last"), ("N", "kick_runs_failed_last"),
      ("N", "stats_failed"), ("A", "backlog_at_window_end"))),
    (lambda c: c == LONE_CASE, LONE_RECORDS),
)
B_DERIVED: Tuple[Tuple[Callable[[str], bool], str,
                       Callable[[Run], str]], ...] = (
    (is_b_case, "fault_n_minus_sink", _derived(FORWARDED, SINK_FAULTS)),
    (lambda c: c in BUDGET_CASES, "be_minus_promotions",
     _derived(BE, PROMOTIONS)),
    (lambda c: c in BUDGET_CASES, "fault_n_minus_o", _derived(BE, O_TYPE_2)),
)
