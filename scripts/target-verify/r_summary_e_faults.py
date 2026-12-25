# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Series E checks of the fault path: DMISS and MIT_VIOLATION reports from
timpani-n to timpani-o and the fault sink, queue overflow (a log line, no
FaultInfo), BUDGET_EXCEED in E-norm and the STOP of E-stop.

Rules (file:line at 1678138): evt_fault_poller.cpp:167-190 (one DMISS
report per registration, when the misses exceed a nonzero limit, count =
the misses then), 193-213 (MIT windows: a report per closed window with
the violations in it), 216-225 (overflow: a log line per growth with the
total, no report); main.cpp:637-646 (every report is logged and sent);
orchestrator_service.cpp:141-164 (one "Fault from" line per FaultInfo,
"DMISS limit reached" when dmiss_count >= current_limit > 0).
"""

from __future__ import annotations

from typing import List

import r_summary_e_rules as rules
from r_summary_b import FAULT_TEARDOWN_TOL
from r_summary_core import Check, Run, in_range
from r_summary_e_base import (BURST, FULL, MISS, NORM, STOP, E, active_seconds,
                              evt_args, inactive_seconds, judge, n,
                              with_time)

NO_MIT_CASES = (NORM, MISS, STOP)
MIT_CASES = (BURST, FULL)
NO_FULL_CASES = (NORM, MISS, BURST, STOP)
MISS_CASES = (MISS, FULL)
DMISS_TYPE = 1                    # FaultInfo.fault_type DMISS


def check_sink_faults(run: Run) -> Check:
    """Every forwarded fault (BPF lines counted by timpani_log_stats plus
    the L2 reports) reaches the sink; faults in flight at the teardown may
    be lost (FAULT_TEARDOWN_TOL, as in series B)."""
    return judge("check_sink_faults", run,
                 (("N", "faults_forwarded"), E("n_l2_reports"),
                  E("sink_faults_all")),
                 lambda v: in_range(
                     n(v, "faults_forwarded") + n(v, "n_l2_reports") -
                     n(v, "sink_faults_all"), 0, FAULT_TEARDOWN_TOL))


def check_o_reports(run: Run) -> Check:
    """Each L2 report reaches timpani-o with its type and count: all were
    sent at least Limits.evt_flush_s before timpani-n stopped."""
    keys = ("o_l2_dmiss", "n_dmiss_reports", "o_l2_mit", "n_mit_reports",
            "o_l2_mit_sum", "n_mit_count_sum", "o_l2_count_missing",
            "o_l2_dmiss_counts", "n_dmiss_report_counts")
    return judge("check_evt_o_reports", run, tuple(E(k) for k in keys),
                 lambda v: n(v, "o_l2_dmiss") == n(v, "n_dmiss_reports") and
                 n(v, "o_l2_mit") == n(v, "n_mit_reports") and
                 n(v, "o_l2_mit_sum") == n(v, "n_mit_count_sum") and
                 n(v, "o_l2_count_missing") == 0 and
                 v["o_l2_dmiss_counts"] == v["n_dmiss_report_counts"])


def _mit_counts_carried(v) -> bool:
    """MIT reports lost at the teardown lower the sink sum; with every
    report at the sink, the sum is the one of timpani-o."""
    lost = n(v, "o_l2_mit") - n(v, "sink_l2_mit")
    if not in_range(lost, 0, FAULT_TEARDOWN_TOL):
        return False
    if lost == 0:
        return n(v, "sink_l2_mit_sum") == n(v, "o_l2_mit_sum")
    return n(v, "sink_l2_mit_sum") < n(v, "o_l2_mit_sum")


def check_sink_reports(run: Run) -> Check:
    """The sink gets the L2 faults of timpani-o (teardown tolerance), each
    with a count and a type number that matches its name, and the MIT
    counts of timpani-o (_mit_counts_carried)."""
    keys = ("o_l2_faults", "sink_l2_faults", "sink_count_missing",
            "sink_type_value_mismatch", "o_l2_mit", "sink_l2_mit",
            "o_l2_mit_sum", "sink_l2_mit_sum")
    return judge("check_evt_sink_reports", run, tuple(E(k) for k in keys),
                 lambda v: in_range(n(v, "o_l2_faults") -
                                    n(v, "sink_l2_faults"), 0,
                                    FAULT_TEARDOWN_TOL) and
                 n(v, "sink_count_missing") == 0 and
                 n(v, "sink_type_value_mismatch") == 0 and
                 _mit_counts_carried(v))


# ----------------------------------------------------------------- DMISS

def check_no_dmiss(run: Run) -> Check:
    """E-norm: 500 us of work against D = 5000 us and a 2000 us budget."""
    return judge("check_evt_no_dmiss", run,
                 (E("evt_cnt_missed"), E("app_late"), E("n_dmiss_reports")),
                 lambda v: n(v, "evt_cnt_missed") + n(v, "app_late") +
                 n(v, "n_dmiss_reports") == 0)


def check_missed_min(run: Run) -> Check:
    args = evt_args(run.case)
    return judge("check_evt_missed_min", run,
                 (E("evt_cnt_missed"), E("app_received")),
                 lambda v: n(v, "evt_cnt_missed") >= rules.sure_misses(
                     args, n(v, "app_received")))


def check_dmiss_once(run: Run) -> Check:
    """Misses above the limit give one DMISS per registration, at timpani-n,
    timpani-o and the sink; the case makes more sure misses than the limit."""
    args = evt_args(run.case)
    keys = ("app_received", "n_dmiss_reports", "n_dmiss_reported_lines",
            "o_l2_dmiss", "sink_l2_dmiss", "o_l2_limit_reached")
    return judge("check_evt_dmiss_once", run, tuple(E(k) for k in keys),
                 lambda v: rules.sure_misses(args, n(v, "app_received")) >
                 rules.E_DMISS_LIMIT and
                 all(n(v, k) == 1 for k in keys[1:]))


def check_dmiss_count(run: Run) -> Check:
    """count = misses of the registration when the limit was passed:
    limit < count <= final misses; the same number in every hop."""
    keys = ("n_dmiss_report_counts", "n_dmiss_reported_value",
            "o_l2_dmiss_counts", "o_l2_dmiss_dmiss_count",
            "sink_l2_dmiss_counts", "o_l2_dmiss_current_limit",
            "evt_cnt_missed")
    return judge("check_evt_dmiss_count", run, tuple(E(k) for k in keys),
                 lambda v: rules.E_DMISS_LIMIT <
                 n(v, "n_dmiss_report_counts") <= n(v, "evt_cnt_missed")
                 and len({v[k] for k in keys[:5]}) == 1 and
                 n(v, "o_l2_dmiss_current_limit") == rules.E_DMISS_LIMIT)


def dmiss_checks(run: Run) -> List[Check]:
    if run.case == NORM:
        return [check_no_dmiss(run)]
    if run.case in MISS_CASES:
        return [check_missed_min(run), check_dmiss_once(run),
                check_dmiss_count(run)]
    return []


# ------------------------------------------------------------------- MIT

def check_no_mit(run: Run) -> Check:
    """One post per period of 25 ms > MIT 18 ms: no violation can occur
    (evttask.c:226-233)."""
    return judge("check_evt_no_mit", run,
                 (E("evt_cnt_mit_viol"), E("n_mit_reports")),
                 lambda v: n(v, "evt_cnt_mit_viol") + n(v, "n_mit_reports")
                 == 0)


def check_mit_count(run: Run) -> Check:
    args = evt_args(run.case)

    def test(v):
        low, high = rules.mit_range(args, n(v, "evt_cnt_arrivals"))
        return low <= n(v, "evt_cnt_mit_viol") <= high
    return judge("check_evt_mit_count", run,
                 (E("evt_cnt_mit_viol"), E("evt_cnt_arrivals")), test)


def check_mit_reported(run: Run) -> Check:
    """Every violation is in exactly one report (the poller closed the last
    window during the flush wait); each report counts at least one."""
    keys = ("n_mit_count_sum", "evt_cnt_mit_viol", "n_mit_count_min",
            "n_mit_reports")
    return judge("check_evt_mit_reported", run, tuple(E(k) for k in keys),
                 lambda v: n(v, "n_mit_count_sum") ==
                 n(v, "evt_cnt_mit_viol") and n(v, "n_mit_count_min") >= 1)


def mit_checks(run: Run) -> List[Check]:
    if run.case in NO_MIT_CASES:
        return [check_no_mit(run)]
    if run.case in MIT_CASES:
        return [check_mit_count(run), check_mit_reported(run)]
    return []


# -------------------------------------------------------------- overflow

def check_no_full(run: Run) -> Check:
    """At most 3 Events per period against a queue of 8: a full queue
    would need the worker held for more than two periods."""
    return judge("check_evt_no_full", run,
                 (E("app_rejected_full"), E("n_overflow_lines")),
                 lambda v: n(v, "app_rejected_full") +
                 n(v, "n_overflow_lines") == 0)


def check_full_bound(run: Run) -> Check:
    """The worker cannot take more Jobs than its work time allows, so at
    least posts_min - accepted_max posts were rejected with E_FULL."""
    args = evt_args(run.case)

    def make(seconds: float) -> Check:
        keys = ("app_accepted", "app_rejected_full", "app_poster_skipped")
        return judge("check_evt_full_bound", run, tuple(E(k) for k in keys),
                     lambda v: n(v, "app_accepted") <= rules.accepted_max(
                         args, seconds) and n(v, "app_rejected_full") >=
                     rules.posts_min(args, seconds,
                                     n(v, "app_poster_skipped")) -
                     rules.accepted_max(args, seconds))
    return with_time("check_evt_full_bound", active_seconds(run),
                     "n_activated_first_unix", make)


def check_overflow_logged(run: Run) -> Check:
    """Each growth is logged with its total; nothing goes as a fault."""
    keys = ("n_overflow_total_last", "n_overflow_added_sum",
            "evt_cnt_overflow", "o_l2_other", "sink_l2_other",
            "n_l2_other_reports")
    return judge("check_evt_overflow_logged", run, tuple(E(k) for k in keys),
                 lambda v: n(v, "n_overflow_total_last") ==
                 n(v, "evt_cnt_overflow") == n(v, "n_overflow_added_sum") and
                 n(v, "o_l2_other") + n(v, "sink_l2_other") +
                 n(v, "n_l2_other_reports") == 0)


def check_monitor_marked(run: Run) -> Check:
    """The DeadlineMonitor marks overdue Jobs, not only done(). In the slot
    read at S2 (r_case_evt.write_mid_slot) while evttask still posts, the
    queue is full: the worker takes at most 4 Jobs of 10 ms CPU time per
    40 ms period, the poster brings 12, so queued records older than D are
    there. done() marks only the Job it ends (proto.h:525-535), so
    completed + 1 (a running Job) is the most done() can account for; any
    more marks are queued records marked by the monitor (proto.h:205-233,
    deadline_monitor.cpp:89-104)."""
    return judge("check_evt_monitor_marked", run,
                 (E("evt_mid_shm"), E("evt_mid_cnt_missed"),
                  E("evt_mid_cnt_completed")),
                 lambda v: v["evt_mid_shm"] == "ok" and
                 n(v, "evt_mid_cnt_missed") >
                 n(v, "evt_mid_cnt_completed") + 1)


def full_checks(run: Run) -> List[Check]:
    if run.case in NO_FULL_CASES:
        return [check_no_full(run)]
    return [check_full_bound(run), check_overflow_logged(run),
            check_monitor_marked(run)]


# --------------------------------------------------------- budget, STOP

def check_no_budget(run: Run) -> Check:
    """E-norm: no BUDGET_EXCEED (BPF lines without dmiss, timpani-o type 2)."""
    return judge("check_evt_no_budget", run,
                 (("N", "faults_forwarded_without_dmiss"),
                  ("O", "o_faults_received_type_2")),
                 lambda v: n(v, "faults_forwarded_without_dmiss") +
                 n(v, "o_faults_received_type_2") == 0)


def check_deactivated(run: Run) -> Check:
    """E-stop: one deactivation after the STOP was sent, no new binding."""
    keys = (E("n_deactivated"), E("n_deactivated_first_unix"),
            ("R", "stop_sent_unix"), E("n_activated_after_deactivated"),
            E("evt_active"))
    return judge("check_evt_deactivated", run, keys,
                 lambda v: n(v, "n_deactivated") == 1 and
                 float(v["n_deactivated_first_unix"]) >=
                 float(v["stop_sent_unix"]) and
                 n(v, "n_activated_after_deactivated") == 0 and
                 n(v, "evt_active") == 0)


def check_inactive_after(run: Run) -> Check:
    """Posts after the deactivation are rejected with E_INACTIVE."""
    args = evt_args(run.case)

    def make(seconds: float) -> Check:
        return judge("check_evt_inactive_after", run,
                     (E("app_rejected_inactive"), E("app_poster_skipped")),
                     lambda v: n(v, "app_rejected_inactive") >=
                     rules.posts_min(args, seconds,
                                     n(v, "app_poster_skipped")))
    return with_time("check_evt_inactive_after", inactive_seconds(run),
                     "n_deactivated_first_unix", make)


def case_fault_checks(run: Run) -> List[Check]:
    checks = dmiss_checks(run) + mit_checks(run) + full_checks(run)
    if run.case == NORM:
        checks.append(check_no_budget(run))
    if run.case == STOP:
        checks.append(check_inactive_after(run))
    return checks


def fault_checks(run: Run) -> List[Check]:
    return [check_sink_faults(run), check_o_reports(run),
            check_sink_reports(run)] + case_fault_checks(run)
