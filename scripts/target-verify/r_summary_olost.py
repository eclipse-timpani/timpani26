# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Summary checks of case E-olost (r_case_olost.py): timpani-o ends, both tasks
miss their deadlines without it, a second timpani-o starts, and each workload
must then be reported once. r_summary_e.e_checks judges the run as E-miss
(same evttask options) and hands the checks to adjust() here.

The case has two timpani-o logs. The first one ends before the applications
start, so it has no fault line; every "O" key and the timpani-o keys of
evt_stats.txt come from the second one (sources(); r_case_record.py). Its
placement lines are in the first log, which the runner reads itself.

Replaced or dropped, because the case and not the code under test breaks
them:
- check_sink_faults: reports that were not sent never reach the sink; they
  are taken off by their "Fault report not sent" lines.
- check_evt_dmiss_count: the report count of timpani-n lists every attempt.
- RECORD_REASONS: records, each with its reason.

The olost_ keys are from result.txt (r_olost_facts.py). "Attempts" are the
reports that timpani-n wanted to send; see there why the miss count, not the
line order, tells what came after the report.
"""

from __future__ import annotations

from typing import Callable, List, Mapping, Sequence, Tuple

import r_summary_e_rules as rules
from r_config import OLOST_CASE
from r_summary_b import FAULT_TEARDOWN_TOL
from r_summary_core import RECORD, Check, Run, in_range
from r_summary_e_base import E, judge, n

Key = Tuple[str, str]
PARTS = ("tt", "cbs")
REASON_PARTS = ("not_connected", "write_failed", "no_stream")
# mock_pullpiri sends the two workloads in two calls. timpani-o looks at its
# schedule every 500 ms, so it can send the first one alone and then both.
TABLES_BEFORE_KILL = (1, 2)
# timpani-n writes its attempt lines piece by piece to one stream from two
# threads (main.cpp fault callback and report callback of EvtRuntime), so
# two lines written at the same moment can be mixed and match no pattern.
# Such a line is missing in the attempts; a "not sent" line is written in
# one piece. Up to this many missing attempt lines are no failure.
TORN_LINES_TOL = 3
SEE_OLOST = "reports_of_the_outage_are_not_sent,see_the_check_olost_checks"
RECORD_REASONS: Mapping[str, str] = {
    "check_tt_dmiss_window":
        "the_overrun_option_makes_every_tt_task_Job_miss",
    "check_evt_dmiss_once": SEE_OLOST,
    "check_evt_o_reports": SEE_OLOST,
    "check_evt_no_mit": "MIT_reports_are_only_recorded_in_this_case",
    "check_evt_posts_min": "the_source_is_active_longer_than_the_30_s_that_"
                           "the_tolerance_of_the_rule_is_made_for",
}


def sources(case: str) -> Mapping[str, str]:
    """Statistics files read in place of the usual ones."""
    return {"O": "o2_stats.txt"} if case == OLOST_CASE else {}


def _r(*names: str) -> Tuple[Key, ...]:
    return tuple(("R", f"olost_{name}") for name in names)


def _both(*names: str) -> Tuple[Key, ...]:
    return _r(*(f"{part}_{name}" for part in PARTS for name in names))


def check_unsent(run: Run) -> Check:
    """Each task had at least one unsent DMISS report between the kill and
    the restart, and every unsent one has a known reason."""
    needs = _both("unsent", "unsent_in_outage",
                  *(f"unsent_{reason}" for reason in REASON_PARTS))
    return judge("check_olost_unsent", run, needs, lambda v: all(
        n(v, f"olost_{part}_unsent_in_outage") >= 1 and
        n(v, f"olost_{part}_unsent") == sum(
            n(v, f"olost_{part}_unsent_{reason}") for reason in REASON_PARTS)
        for part in PARTS))


def check_none_before_restart(run: Run) -> Check:
    return judge("check_olost_none_before_restart", run,
                 _r("sink_dmiss_before_restart"),
                 lambda v: n(v, "olost_sink_dmiss_before_restart") == 0)


def check_reported_once(run: Run) -> Check:
    """One DMISS per workload at the second timpani-o and at the sink, with
    the same miss count, and no other DMISS at either."""
    needs = _r("o2_dmiss_all", "sink_dmiss_all") + _both(
        "o2_dmiss", "sink_dmiss", "o2_dmiss_counts", "sink_dmiss_counts")
    return judge("check_olost_reported_once", run, needs, lambda v: all(
        n(v, f"olost_{part}_o2_dmiss") == 1 and
        n(v, f"olost_{part}_sink_dmiss") == 1 and
        v[f"olost_{part}_o2_dmiss_counts"] ==
        v[f"olost_{part}_sink_dmiss_counts"] for part in PARTS) and
        n(v, "olost_o2_dmiss_all") == n(v, "olost_sink_dmiss_all") ==
        len(PARTS))


def check_unsent_ended(run: Run) -> Check:
    """Nothing after the report: no attempt with a higher miss count, so no
    unsent line either, and every attempt but the one that was sent has its
    unsent line: never more attempts than unsent + 1, and fewer only by
    TORN_LINES_TOL."""
    needs = _both("attempts", "attempts_after_report", "unsent")
    return judge("check_olost_unsent_ended", run, needs, lambda v: all(
        n(v, f"olost_{part}_attempts_after_report") == 0 and
        in_range(n(v, f"olost_{part}_unsent") + 1 -
                 n(v, f"olost_{part}_attempts"), 0, TORN_LINES_TOL)
        for part in PARTS))


def check_no_new_table(run: Run) -> Check:
    """The table came before the kill (TABLES_BEFORE_KILL) and none after
    it, so no reset of the miss counts brought the report; the second
    timpani-o sent none and got no answer for one."""
    needs = _r("tables_before_kill", "tables_after_kill", "o2_push_lines",
               "o2_table_applied_lines")
    return judge("check_olost_no_new_table", run, needs, lambda v:
                 in_range(n(v, "olost_tables_before_kill"),
                          *TABLES_BEFORE_KILL) and
                 sum(n(v, key) for _, key in needs[1:]) == 0)


def check_sink_faults(run: Run) -> Check:
    """Every fault that was sent reaches the sink: BPF faults and L2 reports
    of timpani-n, without those that have an unsent line. Below 0 only by
    lines of timpani-n that were mixed (TORN_LINES_TOL)."""
    needs = (("N", "faults_forwarded"), E("n_l2_reports"),
             ("R", "olost_unsent_lines"), E("sink_faults_all"))
    return judge("check_sink_faults", run, needs, lambda v: in_range(
        n(v, "faults_forwarded") + n(v, "n_l2_reports") -
        n(v, "olost_unsent_lines") - n(v, "sink_faults_all"),
        -TORN_LINES_TOL, FAULT_TEARDOWN_TOL))


def check_dmiss_count(run: Run) -> Check:
    """limit < count <= final misses, the same number in every hop, and the
    limit of the table (check_evt_dmiss_count without timpani-n's lines)."""
    keys = ("o_l2_dmiss_counts", "o_l2_dmiss_dmiss_count",
            "sink_l2_dmiss_counts", "o_l2_dmiss_current_limit",
            "evt_cnt_missed")
    return judge("check_evt_dmiss_count", run, tuple(map(E, keys)),
                 lambda v: rules.E_DMISS_LIMIT <
                 n(v, "o_l2_dmiss_counts") <= n(v, "evt_cnt_missed") and
                 len({v[key] for key in keys[:3]}) == 1 and
                 n(v, "o_l2_dmiss_current_limit") == rules.E_DMISS_LIMIT)


REPLACED: Mapping[str, Callable[[Run], Check]] = {
    "check_sink_faults": check_sink_faults,
    "check_evt_dmiss_count": check_dmiss_count,
}
OLOST_CHECKS = (check_unsent, check_none_before_restart, check_reported_once,
                check_unsent_ended, check_no_new_table)


def _adjusted(run: Run, check: Check) -> Check:
    if check.name in RECORD_REASONS:
        return Check(check.name, RECORD, (), RECORD_REASONS[check.name])
    replacement = REPLACED.get(check.name)
    return check if replacement is None else replacement(run)


def adjust(run: Run, checks: Sequence[Check]) -> Tuple[Check, ...]:
    """The checks of an E-miss run as they apply to E-olost."""
    adjusted: List[Check] = [_adjusted(run, check) for check in checks]
    return tuple(adjusted + [make(run) for make in OLOST_CHECKS])


# ---------------------------------------------------------------- records

TASK_RECORDS = ("unsent_in_outage",) + tuple(
    f"unsent_{reason}" for reason in REASON_PARTS) + (
    "attempts", "o2_dmiss_counts", "report_after_connect_s",
    "sink_after_connect_s")
OLOST_RECORDS: Tuple[Tuple[Callable[[str], bool], Tuple[Key, ...]], ...] = ((
    lambda case: case == OLOST_CASE,
    _r("kill_unix", "lost_unix", "restart_unix", "connected_unix",
       "connected_after_kill_s", "connected_after_restart_s", "lost_lines")
    + _both(*TASK_RECORDS)
    + _r("tt_report_unix", "cbs_report_unix", "budget_unsent", "mit_unsent")
    + (("R", "late_done_after_app_s"),)
    # the Deadline Miss Monitor at the stop (feature 013); the releases
    # before the producer started are unbound
    + tuple(("N", f"tt_{name}") for name in (
        "final_lines", "released", "on_time", "missed", "open", "unjudged",
        "unbound"))),)
