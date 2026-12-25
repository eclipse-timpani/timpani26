# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Tests for the series E checks of the run summary (r_summary_e*.py through
r_summary.summary_lines with --series E) and for the expected numbers of
r_summary_e_rules.py.

Each run directory gets the key=value files of a healthy run of its case:
the B tool outputs of test_r_summary_b.py, result.txt with the times of
series E, and evt_stats.txt with numbers that satisfy the rules (the
derivation is in the comment of each case). A mutated key must fail the
check that reads it.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import sys

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(TESTS_DIR), "target-verify"))
sys.path.insert(0, TESTS_DIR)

import r_summary  # noqa: E402  (path set above)
import r_summary_e_rules as rules  # noqa: E402
import test_r_summary_b as tb  # noqa: E402

T_ACT, T_STOP, T_START = 1000.0, 1040.0, 995.0   # 40 s active, 45 s app

# Slot gen = instance_id << 32 | bind generation (timpani_evt_shm.h:281-285);
# one activation in a fresh object gives bind generation 1.
GEN_1 = str((7 << 32) | 1)
GEN_2 = str((7 << 32) | 2)
SLOT_BASE = {"evt_shm": "ok", "evt_active": "1", "evt_deadline_us": "5000",
             "evt_gen": GEN_1,
             "evt_mit_us": "18000", "evt_cnt_revoked": "0",
             "evt_cnt_cancelled": "0", "evt_cnt_abandoned": "0",
             "evt_resp_max_ns": "900000"}
APP_BASE = {"app_line": "1", "app_name": "cbs_task", "app_rejected_inval": "0",
            "app_done_inactive": "0", "app_order_errors": "0",
            "app_pending": "0", "app_unfinished": "0", "app_unexpected": "0",
            "app_poster_skipped": "0", "app_result": "PASS"}
QUIET_N = {"n_activated": "1", "n_activated_first_unix": f"{T_ACT:.6f}",
           "n_deactivated": "0", "n_deactivated_first_unix": "n/a",
           "n_activated_after_deactivated": "0",
           "n_runtime_problem_lines": "0", "n_monitor_problem_lines": "0",
           "n_owner_problem_lines": "0", "n_l2_reports": "0",
           "n_dmiss_reports": "0", "n_dmiss_report_counts": "none",
           "n_dmiss_reported_lines": "0", "n_dmiss_reported_value": "none",
           "n_mit_reports": "0", "n_mit_count_sum": "0",
           "n_mit_count_min": "n/a", "n_l2_other_reports": "0",
           "n_overflow_lines": "0", "n_overflow_added_sum": "0",
           "n_overflow_total_last": "n/a"}
QUIET_O = {"o_l2_faults": "0", "o_l2_dmiss": "0", "o_l2_dmiss_counts": "none",
           "o_l2_mit": "0", "o_l2_mit_sum": "0", "o_l2_other": "0",
           "o_l2_count_missing": "0", "o_l2_limit_reached": "0",
           "sink_l2_faults": "0", "sink_l2_dmiss": "0", "sink_l2_mit": "0",
           "sink_l2_mit_sum": "0",
           "sink_l2_other": "0", "sink_count_missing": "0",
           "sink_type_value_mismatch": "0"}


def jobs(accepted, received=None, missed=0, late=0):
    received = accepted if received is None else received
    return {"app_accepted": str(accepted), "app_received": str(received),
            "app_done": str(received), "app_late": str(late),
            "evt_cnt_accepted": str(accepted),
            "evt_cnt_started": str(received),
            "evt_cnt_completed": str(received),
            "evt_cnt_missed": str(missed)}


def posts(posted, inactive, full=0, arrivals=None, mit=0):
    accepted = posted - inactive - full
    return {"app_posted": str(posted), "app_rejected_inactive": str(inactive),
            "app_rejected_full": str(full),
            "evt_cnt_arrivals": str(accepted + full
                                    if arrivals is None else arrivals),
            "evt_cnt_overflow": str(full), "evt_cnt_mit_viol": str(mit)}


DMISS_3 = {"n_l2_reports": "1", "n_dmiss_reports": "1",
           "n_dmiss_report_counts": "3", "n_dmiss_reported_lines": "1",
           "n_dmiss_reported_value": "3", "o_l2_faults": "1",
           "o_l2_dmiss": "1", "o_l2_dmiss_counts": "3",
           "o_l2_dmiss_dmiss_count": "3", "o_l2_dmiss_current_limit": "2",
           "o_l2_limit_reached": "1", "sink_l2_faults": "1",
           "sink_l2_dmiss": "1", "sink_l2_dmiss_counts": "3"}


def mit_reports(reports, total):
    return {"n_mit_reports": str(reports), "n_mit_count_sum": str(total),
            "n_mit_count_min": "1", "o_l2_mit": str(reports),
            "o_l2_mit_sum": str(total), "sink_l2_mit": str(reports),
            "sink_l2_mit_sum": str(total)}


# E-norm: 25 ms, 40 s active -> at least floor(39.5/0.025)-1 = 1579
# arrivals; 45 s app -> at most (1820+2) posts.
NORM = {**posts(1800, 200), **jobs(1600)}
# E-miss: as E-norm, every 10th Job 8000 us > D: 160 sure misses; one DMISS
# report with count 3 (2 < 3 <= 600); 640 BUDGET_EXCEED.
MISS = {**posts(1800, 200), **jobs(1600, missed=600, late=500), **DMISS_3}
# E-burst: 40 ms, burst 3: at least 3 x 986 = 2958 arrivals; A = 3000 ->
# ceil(A/3) = 1000 -> violations in [1999, 2000].
BURST = {**posts(3375, 375, mit=2000), **jobs(3000),
         **mit_reports(400, 2000), "n_l2_reports": "400",
         "o_l2_faults": "400", "sink_l2_faults": "400"}
# E-full: 40 ms, burst 12, 10 ms work: accepted <= floor(40.5/0.01)+1+8 =
# 4059; full >= 12 x 986 - 4059 = 7773; A = 12000 -> violations in
# [10999, 11000]; every Job misses (10 ms > D).
FULL = {**posts(13200, 1200, full=8400, mit=11000),
        **jobs(3600, missed=3600, late=3600), **DMISS_3,
        **mit_reports(400, 11000), "n_l2_reports": "401",
        "o_l2_faults": "401", "sink_l2_faults": "401",
        "n_overflow_lines": "350", "n_overflow_added_sum": "8400",
        "n_overflow_total_last": "8400",
        # Slot read at S2 while evttask posts: 50 Jobs done (all missed),
        # 1 running and 7 queued overdue Jobs marked by the monitor.
        "evt_mid_shm": "ok", "evt_mid_cnt_completed": "50",
        "evt_mid_cnt_missed": "58"}
# E-stop: deactivation at T_ACT + 20 s: at least 779 arrivals before and
# 779 rejected posts after it.
STOP = {**posts(1800, 1000), **jobs(800), "evt_active": "0",
        "n_deactivated": "1", "n_deactivated_first_unix": "1020.000000"}
CASES = {"E-norm": (NORM, 0, 0), "E-miss": (MISS, 640, 640),
         "E-burst": (BURST, 0, 0), "E-full": (FULL, 2000, 2000),
         "E-stop": (STOP, 0, 0)}


def make_e_run(runs, case, device="b1", evt=None, result=None, n=None):
    values, budget, forwarded = CASES[case]
    run_dir = runs / f"{device}_{tb.COMMIT}_{case}_1"
    run_dir.mkdir(parents=True)
    n_stats = {**tb.N_QUIET, "faults_forwarded": str(forwarded),
               "faults_forwarded_without_dmiss": str(budget), **(n or {})}
    stats = {**SLOT_BASE, **APP_BASE, **QUIET_N, **QUIET_O, **values}
    stats["sink_faults_all"] = str(forwarded + int(stats["n_l2_reports"]))
    times = {"evt_app_stop_unix": f"{T_STOP:.3f}",
             "consumer_start_unix": f"{T_START:.3f}",
             "stop_sent_unix": "1019.900", "evt_app_exit_status": "0"}
    files = {"result.txt": {**tb.RESULT, **times, **(result or {})},
             "n_stats.txt": n_stats,
             "o_stats.txt": {**tb.O_BASE, "o_faults_received": str(budget),
                             "o_faults_received_type_2": str(budget)},
             "app_stats.txt": tb.A_BASE, "kmsg_stats.txt": tb.K_BASE,
             "evt_stats.txt": {**stats, **(evt or {})}}
    for name, data in files.items():
        (run_dir / name).write_text(tb.kv(data))
    (run_dir / "sink.txt").write_text(tb.sink_text(forwarded))
    return run_dir


def row_of(tmp_path, case, **changes):
    runs = tmp_path / "r"
    make_e_run(runs, case, **changes)
    lines = r_summary.summary_lines("b1", runs, tmp_path / "r6_0", "E")
    fields = dict(part.split("=", 1) for part in lines[0].split())
    return fields


def checks(fields):
    return {k: v for k, v in fields.items() if k.startswith("check_")}


# --------------------------------------------------------------- healthy

@pytest.mark.parametrize("case", sorted(CASES))
def test_healthy_run_passes_every_check(tmp_path, case):
    # Act
    fields = row_of(tmp_path, case)

    # Assert
    failed = {k: v for k, v in checks(fields).items()
              if v not in ("pass", "record")}
    assert failed == {}, fields["missing"]
    assert fields["missing"] == "none"


def test_e_stop_records_delivery_instead_of_judging_it(tmp_path):
    fields = row_of(tmp_path, "E-stop")

    assert fields["check_evt_delivery"] == "record"
    assert fields["check_evt_deactivated"] == "pass"


@pytest.mark.parametrize("case, expected", [
    ("E-norm", {"check_evt_no_dmiss", "check_evt_no_mit",
                "check_evt_no_full", "check_evt_no_budget"}),
    ("E-miss", {"check_evt_missed_min", "check_evt_dmiss_once",
                "check_evt_dmiss_count", "check_evt_no_mit",
                "check_evt_no_full"}),
    ("E-burst", {"check_evt_mit_count", "check_evt_mit_reported",
                 "check_evt_no_full"}),
    ("E-full", {"check_evt_missed_min", "check_evt_dmiss_once",
                "check_evt_dmiss_count", "check_evt_mit_count",
                "check_evt_mit_reported", "check_evt_full_bound",
                "check_evt_overflow_logged", "check_evt_monitor_marked"}),
    ("E-stop", {"check_evt_deactivated", "check_evt_no_mit",
                "check_evt_no_full", "check_evt_inactive_after"}),
])
def test_each_case_has_its_own_checks(tmp_path, case, expected):
    fields = row_of(tmp_path, case)

    assert expected <= set(checks(fields))


def test_series_filter_leaves_out_b_runs(tmp_path):
    # Arrange
    runs = tmp_path / "r"
    make_e_run(runs, "E-norm")
    tb.make_b_run(runs, "B-smoke")

    # Act
    lines = r_summary.summary_lines("b1", runs, tmp_path / "r6_0", "E")

    # Assert
    assert [line.split()[0] for line in lines[:-1]] == \
        [f"run=b1_{tb.COMMIT}_E-norm_1"]


def test_e_rows_are_in_series_order(tmp_path):
    runs = tmp_path / "r"
    for case in ("E-stop", "E-norm", "E-full"):
        make_e_run(runs, case)

    lines = r_summary.summary_lines("b1", runs, tmp_path / "r6_0", "E")

    assert [line.split()[1] for line in lines[:-1]] == \
        ["case=E-norm", "case=E-full", "case=E-stop"]


# ------------------------------------------------------------- mutations

@pytest.mark.parametrize("case, evt, check", [
    ("E-norm", {"app_posted": "1801"}, "check_evt_post_sum"),
    ("E-norm", {"app_rejected_inval": "1", "app_posted": "1801"},
     "check_evt_post_sum"),
    ("E-norm", {"evt_cnt_accepted": "1599"}, "check_evt_slot_posts"),
    ("E-norm", {"evt_cnt_arrivals": "1601"}, "check_evt_slot_posts"),
    ("E-norm", {"evt_cnt_completed": "1599"}, "check_evt_slot_jobs"),
    ("E-norm", {"app_late": "1"}, "check_evt_late_marked"),
    ("E-norm", {"app_pending": "1"}, "check_evt_delivery"),
    ("E-norm", {"app_order_errors": "1"}, "check_evt_delivery"),
    ("E-norm", {"app_received": "1599"}, "check_evt_delivery"),
    ("E-norm", {"evt_gen": GEN_2}, "check_evt_binding"),
    ("E-norm", {"evt_gen": "n/a"}, "check_evt_binding"),
    ("E-norm", {"n_monitor_problem_lines": "1"}, "check_evt_object"),
    ("E-norm", {"n_owner_problem_lines": "1"}, "check_evt_object"),
    ("E-norm", {"evt_mit_us": "5000"}, "check_evt_binding"),
    ("E-norm", {"evt_shm": "missing"}, "check_evt_object"),
    ("E-norm", {"app_line": "0"}, "check_evt_app_line"),
    ("E-norm", {"evt_cnt_arrivals": "1578", "evt_cnt_accepted": "1578",
                "app_accepted": "1578", "app_posted": "1778",
                "app_received": "1578", "app_done": "1578",
                "evt_cnt_started": "1578", "evt_cnt_completed": "1578"},
     "check_evt_posts_min"),
    ("E-norm", {"app_posted": "1823", "app_rejected_inactive": "223"},
     "check_evt_posts_max"),
    ("E-norm", {"evt_cnt_missed": "1"}, "check_evt_no_dmiss"),
    ("E-norm", {"evt_cnt_mit_viol": "1"}, "check_evt_no_mit"),
    ("E-norm", {"n_overflow_lines": "1"}, "check_evt_no_full"),
    ("E-norm", {"n_deactivated": "1"}, "check_evt_source_state"),
    ("E-miss", {"evt_cnt_missed": "159", "app_late": "159"},
     "check_evt_missed_min"),
    ("E-miss", {"n_dmiss_reports": "2"}, "check_evt_dmiss_once"),
    ("E-miss", {"sink_l2_dmiss": "0"}, "check_evt_dmiss_once"),
    ("E-miss", {"n_dmiss_report_counts": "2", "n_dmiss_reported_value": "2",
                "o_l2_dmiss_counts": "2", "o_l2_dmiss_dmiss_count": "2",
                "sink_l2_dmiss_counts": "2"}, "check_evt_dmiss_count"),
    ("E-miss", {"sink_l2_dmiss_counts": "4"}, "check_evt_dmiss_count"),
    ("E-miss", {"o_l2_dmiss_current_limit": "0"}, "check_evt_dmiss_count"),
    ("E-miss", {"o_l2_dmiss_counts": "4"}, "check_evt_o_reports"),
    ("E-burst", {"evt_cnt_mit_viol": "2001", "n_mit_count_sum": "2001",
                 "o_l2_mit_sum": "2001"}, "check_evt_mit_count"),
    ("E-burst", {"evt_cnt_mit_viol": "1998", "n_mit_count_sum": "1998",
                 "o_l2_mit_sum": "1998"}, "check_evt_mit_count"),
    ("E-burst", {"n_mit_count_sum": "1999", "o_l2_mit_sum": "1999"},
     "check_evt_mit_reported"),
    ("E-burst", {"n_mit_count_min": "0"}, "check_evt_mit_reported"),
    ("E-burst", {"o_l2_mit_sum": "1999"}, "check_evt_o_reports"),
    ("E-burst", {"sink_count_missing": "1"}, "check_evt_sink_reports"),
    ("E-burst", {"sink_l2_faults": "396"}, "check_evt_sink_reports"),
    ("E-burst", {"sink_l2_mit_sum": "1999"}, "check_evt_sink_reports"),
    ("E-burst", {"sink_l2_mit": "399", "sink_l2_faults": "399",
                 "sink_l2_mit_sum": "2001"}, "check_evt_sink_reports"),
    ("E-full", {"evt_mid_cnt_missed": "51"}, "check_evt_monitor_marked"),
    ("E-full", {"evt_mid_shm": "missing"}, "check_evt_monitor_marked"),
    ("E-burst", {"app_rejected_full": "1", "evt_cnt_overflow": "1",
                 "evt_cnt_arrivals": "3001", "app_posted": "3376"},
     "check_evt_no_full"),
    ("E-full", {"app_accepted": "4060", "evt_cnt_accepted": "4060",
                "app_received": "4060", "app_done": "4060",
                "evt_cnt_started": "4060", "evt_cnt_completed": "4060",
                "evt_cnt_missed": "4060", "app_late": "4060",
                "app_posted": "13660"}, "check_evt_full_bound"),
    ("E-full", {"n_overflow_total_last": "8399"},
     "check_evt_overflow_logged"),
    ("E-full", {"o_l2_other": "1", "o_l2_faults": "402"},
     "check_evt_overflow_logged"),
    ("E-stop", {"n_deactivated_first_unix": "1019.800000"},
     "check_evt_deactivated"),
    ("E-stop", {"n_activated_after_deactivated": "1"},
     "check_evt_deactivated"),
    ("E-stop", {"evt_active": "1"}, "check_evt_deactivated"),
    ("E-stop", {"app_rejected_inactive": "778", "app_posted": "1578"},
     "check_evt_inactive_after"),
])
def test_a_mutated_count_fails_the_check_that_reads_it(tmp_path, case, evt,
                                                       check):
    # Act
    fields = row_of(tmp_path, case, evt=evt)

    # Assert
    assert fields[check] == "fail"


def test_second_activated_line_of_a_kept_binding_passes(tmp_path):
    # A re-pushed table prints "Activated" again for a kept binding
    # (main.cpp:1199-1203, evt_runtime.cpp:148-155); the slot keeps bind
    # generation 1 (evt_shm_owner.cpp:313-319).
    fields = row_of(tmp_path, "E-norm", evt={"n_activated": "2"})

    assert fields["check_evt_binding"] == "pass"
    assert fields["n_activated"] == "2"


def test_sink_may_miss_mit_reports_lost_at_the_teardown(tmp_path):
    fields = row_of(tmp_path, "E-burst",
                    evt={"sink_l2_mit": "398", "sink_l2_faults": "398",
                         "sink_l2_mit_sum": "1990"})

    assert fields["check_evt_sink_reports"] == "pass"


def test_monitor_check_is_only_in_e_full(tmp_path):
    fields = row_of(tmp_path, "E-miss")

    assert "check_evt_monitor_marked" not in fields
    assert fields["evt_mid_cnt_missed"] == "n/a"


def test_budget_exceed_in_e_norm_fails(tmp_path):
    fields = row_of(tmp_path, "E-norm",
                    n={"faults_forwarded": "1",
                       "faults_forwarded_without_dmiss": "1"},
                    evt={"sink_faults_all": "1"})

    assert fields["check_evt_no_budget"] == "fail"


def test_sink_check_adds_the_l2_reports_to_the_forwarded_faults(tmp_path):
    fields = row_of(tmp_path, "E-miss", evt={"sink_faults_all": "637"})

    assert fields["check_sink_faults"] == "fail"


def test_missing_stop_time_fails_the_timed_checks(tmp_path):
    fields = row_of(tmp_path, "E-norm", result={"evt_app_stop_unix": "n/a"})

    assert fields["check_evt_posts_min"] == "fail"
    assert "n_activated_first_unix" in fields["missing"]


def test_throttle_cases_on_b2_record_the_enq_last_checks(tmp_path):
    runs = tmp_path / "r"
    make_e_run(runs, "E-full", device="b2")

    lines = r_summary.summary_lines("b2", runs, tmp_path / "r6_0", "E")

    assert "check_scx_stable=record" in lines[0]
    assert "check_evt_full_bound=pass" in lines[0]


def test_derived_records_show_the_expected_numbers(tmp_path):
    fields = row_of(tmp_path, "E-burst")

    assert fields["evt_posts_min"] == "2958"
    assert fields["evt_mit_expected"] == "1999..2000"
    assert fields["evt_active_s"] == "40.000"
    assert fields["evt_posts_margin"] == "42"
    assert (fields["sink_l2_mit"], fields["sink_l2_mit_sum"],
            fields["o_l2_mit_sum"]) == ("400", "2000", "2000")


# ----------------------------------------------------------------- rules

def test_parse_args_reads_the_case_options_and_keeps_defaults():
    args = rules.parse_args(("--name", "cbs_task", "--period-us", "40000",
                             "--burst", "12"))

    assert args == rules.EvtArgs(40000, 1000, 12, 0, 0, 0)


@pytest.mark.parametrize("arrivals, burst, expected", [
    (15, 3, (9, 10)), (48, 12, (43, 44)), (14, 3, (8, 9)), (0, 3, (0, 0)),
    (100, 1, (0, 0))])
def test_mit_range_follows_one_violation_per_extra_burst_post(
        arrivals, burst, expected):
    args = rules.EvtArgs(40000, 500, burst, 1000, 0, 0)

    assert rules.mit_range(args, arrivals) == expected


def test_mit_range_holds_the_c_protocol_counts():
    # xcheck.c with timpani_evt_shm_proto.h: 15 arrivals in bursts of 3 ->
    # 10 violations; 48 in bursts of 12 -> 44 (NOTES, FACT(run)).
    low3, high3 = rules.mit_range(rules.EvtArgs(40000, 0, 3, 1000, 0, 0), 15)
    low12, high12 = rules.mit_range(rules.EvtArgs(40000, 0, 12, 0, 0, 0), 48)

    assert low3 <= 10 <= high3 and low12 <= 44 <= high12


def test_posts_min_subtracts_skipped_periods_and_one_edge():
    args = rules.EvtArgs(25000, 500, 1, 0, 0, 0)

    assert rules.posts_min(args, 40.0, 0) == 1579
    assert rules.posts_min(args, 40.0, 9) == 1570
    assert rules.posts_min(args, 0.1, 0) == 0


def test_sure_misses_count_jobs_whose_cpu_time_exceeds_d():
    slow = rules.EvtArgs(25000, 500, 1, 0, 10, 8000)
    heavy = rules.EvtArgs(40000, 10000, 12, 0, 0, 0)
    light = rules.EvtArgs(25000, 500, 1, 0, 0, 0)

    assert rules.sure_misses(slow, 1609) == 160
    assert rules.sure_misses(heavy, 3600) == 3600
    assert rules.sure_misses(light, 1600) == 0


def test_accepted_max_is_jobs_in_the_time_plus_one_and_a_queue():
    args = rules.EvtArgs(40000, 10000, 12, 0, 0, 0)

    assert rules.accepted_max(args, 40.0) == 4050 + 1 + 8


def test_case_options_give_the_documented_periods():
    import r_config
    norm = rules.parse_args(r_config.EVT_NORM)
    full = rules.parse_args(r_config.EVT_FULL)

    assert norm.period_us > rules.E_PERIOD_US
    assert full.work_us > rules.E_DEADLINE_US
    assert full.burst > rules.QDEPTH
