# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Series E checks of every E case about posts and Jobs: the evttask summary
line against the slot counters and the run times (r_summary_e.py). The
fault-path checks are in r_summary_e_faults.py.
"""

from __future__ import annotations

from typing import List

import r_summary_e_rules as rules
from r_summary_core import RECORD, Check, Run
from r_summary_e_base import (STOP, E, active_seconds, app_seconds,
                              evt_args, judge, n, with_time)
from r_summary_e_faults import check_deactivated

APP_PASS = "PASS"


APP_SUM = ("app_posted", "app_accepted", "app_rejected_inactive",
           "app_rejected_full", "app_rejected_inval")


PROBLEM_KEYS = ("n_runtime_problem_lines", "n_monitor_problem_lines",
                "n_owner_problem_lines")
BIND_GEN_MASK = 0xFFFFFFFF
FIRST_BIND_GEN = 1


def check_object(run: Run) -> Check:
    """The object exists and no failure line of EvtRuntime, DeadlineMonitor
    or EvtShmOwner was logged (evt_log_parse.py lists which lines)."""
    return judge("check_evt_object", run,
                 (E("evt_shm"),) + tuple(E(k) for k in PROBLEM_KEYS),
                 lambda v: v["evt_shm"] == "ok" and
                 sum(n(v, k) for k in PROBLEM_KEYS) == 0)


def check_binding(run: Run) -> Check:
    """D = deadline_us, MIT = period_us of the CBS entry (main.cpp:249-262),
    and one activation: the slot holds bind generation 1 (gen low 32 bits,
    timpani_evt_shm.h:281-285; each activation takes the next one,
    evt_shm_owner.cpp:313-319). Not the number of "Activated" lines: a
    re-pushed table that keeps the binding prints the line again
    (main.cpp:1199-1203, evt_runtime.cpp:148-155); n_activated is a record."""
    return judge("check_evt_binding", run,
                 (E("evt_deadline_us"), E("evt_mit_us"), E("evt_gen")),
                 lambda v: (n(v, "evt_deadline_us"), n(v, "evt_mit_us"),
                            n(v, "evt_gen") & BIND_GEN_MASK) ==
                 (rules.E_DEADLINE_US, rules.E_PERIOD_US, FIRST_BIND_GEN))


def check_app_line(run: Run) -> Check:
    return judge("check_evt_app_line", run, (E("app_line"), E("app_name")),
                 lambda v: n(v, "app_line") == 1 and
                 v["app_name"] == "cbs_task")


def check_post_sum(run: Run) -> Check:
    """Each post is counted once, accepted or by reason (evttask.c:186-215);
    no post is invalid (payload and t_arr are valid by construction)."""
    return judge("check_evt_post_sum", run, tuple(E(k) for k in APP_SUM),
                 lambda v: n(v, "app_posted") == sum(
                     n(v, k) for k in APP_SUM[1:]) and
                 n(v, "app_rejected_inval") == 0)


def check_slot_posts(run: Run) -> Check:
    """App and slot count the same posts: accepted, full (= overflow) and
    every counted arrival (proto.h:249-263, 267-285, 345-358)."""
    needs = (E("app_accepted"), E("app_rejected_full"),
             E("evt_cnt_accepted"), E("evt_cnt_arrivals"),
             E("evt_cnt_overflow"), E("evt_cnt_revoked"))
    return judge("check_evt_slot_posts", run, needs, lambda v: (
        n(v, "evt_cnt_accepted") == n(v, "app_accepted") and
        n(v, "evt_cnt_overflow") == n(v, "app_rejected_full") and
        n(v, "evt_cnt_arrivals") == n(v, "app_accepted") +
        n(v, "app_rejected_full") + n(v, "evt_cnt_revoked")))


def check_slot_jobs(run: Run) -> Check:
    """Every Event the worker took was started, every done() completed."""
    needs = (E("app_received"), E("app_done"), E("app_unexpected"),
             E("evt_cnt_started"), E("evt_cnt_completed"))
    return judge("check_evt_slot_jobs", run, needs, lambda v: (
        n(v, "evt_cnt_started") == n(v, "app_received") -
        n(v, "app_unexpected") and
        n(v, "evt_cnt_completed") == n(v, "app_done")))


def check_late(run: Run) -> Check:
    """A Job the app saw late is marked missed (by the monitor or by done,
    which reads the clock later): slot missed >= app late."""
    return judge("check_evt_late_marked", run,
                 (E("evt_cnt_missed"), E("app_late")),
                 lambda v: n(v, "evt_cnt_missed") >= n(v, "app_late"))


def check_delivery(run: Run) -> Check:
    """Each accepted Event taken and ended once, in order (evttask.c
    527-552). Recorded only in E-stop: the STOP cancels queued Events."""
    if run.case == STOP:
        return Check("check_evt_delivery", RECORD, ())
    keys = ("app_received", "app_accepted", "app_done", "app_done_inactive",
            "app_order_errors", "app_unexpected", "app_pending",
            "app_unfinished", "app_result")
    return judge("check_evt_delivery", run, tuple(E(k) for k in keys),
                 lambda v: n(v, "app_received") == n(v, "app_accepted") and
                 n(v, "app_done") + n(v, "app_done_inactive") ==
                 n(v, "app_received") and
                 all(n(v, k) == 0 for k in keys[4:8]) and
                 v["app_result"] == APP_PASS)


def check_posts_min(run: Run) -> Check:
    args = evt_args(run.case)

    def make(seconds: float) -> Check:
        return judge("check_evt_posts_min", run,
                     (E("evt_cnt_arrivals"), E("app_poster_skipped")),
                     lambda v: n(v, "evt_cnt_arrivals") >= rules.posts_min(
                         args, seconds, n(v, "app_poster_skipped")))
    return with_time("check_evt_posts_min", active_seconds(run),
                     "n_activated_first_unix", make)


def check_posts_max(run: Run) -> Check:
    args = evt_args(run.case)

    def make(seconds: float) -> Check:
        return judge("check_evt_posts_max", run, (E("app_posted"),),
                     lambda v: n(v, "app_posted") <=
                     rules.posts_max(args, seconds))
    return with_time("check_evt_posts_max", app_seconds(run),
                     "consumer_start_unix", make)


def check_source_state(run: Run) -> Check:
    """Without a STOP the source stays bound until timpani-n stops."""
    if run.case == STOP:
        return check_deactivated(run)
    return judge("check_evt_source_state", run,
                 (E("n_deactivated"), E("evt_active")),
                 lambda v: (n(v, "n_deactivated"), n(v, "evt_active")) ==
                 (0, 1))


def common_e_checks(run: Run) -> List[Check]:
    return [check_object(run), check_binding(run), check_app_line(run),
            check_post_sum(run), check_slot_posts(run), check_slot_jobs(run),
            check_late(run), check_delivery(run), check_posts_min(run),
            check_posts_max(run), check_source_state(run)]
