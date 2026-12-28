# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Tests of the summary row of E-olost (r_summary_olost.py): the checks of
E-miss with the replacements and records of the case, the check_olost_
checks, and the memory lock and unsent-report records of every B and E case.

The run is the healthy E-miss run of test_r_summary_e.py with the numbers of
an outage: tt_task made 150 attempts (149 unsent), cbs_task 40 (39 unsent),
and of the 640 BUDGET_EXCEED faults 300 met the outage. So the sink gets
640 + 150 + 40 - 488 = 342 faults, two of them DMISS.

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
import r_summary_olost as so  # noqa: E402
import test_r_summary_b as tb  # noqa: E402
import test_r_summary_e as te  # noqa: E402


def task_facts(part, unsent, count):
    prefix = f"olost_{part}_"
    values = {
        "unsent": unsent, "unsent_in_outage": unsent - 1,
        "unsent_not_connected": unsent - 1, "unsent_write_failed": 1,
        "unsent_no_stream": 0, "attempts": unsent + 1,
        "attempts_after_report": 0, "o2_dmiss": 1, "o2_dmiss_counts": count,
        "sink_dmiss": 1, "sink_dmiss_counts": count,
        "report_unix": "1031.100000", "report_after_connect_s": "0.100",
        "sink_after_connect_s": "0.101"}
    return {prefix + key: str(value) for key, value in values.items()}


OLOST_RESULT = {
    **task_facts("tt", 149, 152), **task_facts("cbs", 39, 42),
    "olost_kill_unix": "994.000000", "olost_lost_unix": "994.010000",
    "olost_restart_unix": "1010.000000",
    "olost_connected_unix": "1031.000000",
    "olost_connected_after_kill_s": "37.000",
    "olost_connected_after_restart_s": "21.000", "olost_lost_lines": "5",
    "olost_tables_before_kill": "1", "olost_tables_after_kill": "0",
    "olost_o2_push_lines": "0", "olost_o2_table_applied_lines": "0",
    "olost_unsent_lines": "488", "olost_budget_unsent": "300",
    "olost_mit_unsent": "0", "olost_sink_dmiss_before_restart": "0",
    "olost_o2_dmiss_all": "2", "olost_sink_dmiss_all": "2",
    "late_done_after_app_s": "0.900", "tree_kind": "new",
    "memory_locked_lines_n": "1", "memory_locked_lines_producer": "1",
    "memory_locked_lines_consumer": "1", "n_cbs_cpu": "2",
    **{f"cbs_task_expected_cpus_S{k}": "2" for k in range(4)}}
# timpani-n lists every attempt; every miss of tt_task is in the window.
OLOST_N = {"faults_forwarded": "790", "late_binding_found_lines": "2",
           "tt_dmiss_threshold": "150", "tt_dmiss_lines_in_window": "1",
           "tt_dmiss_threshold_before_window": "149",
           "fault_reports_not_sent": "488", "tt_dmiss_not_reported": "374"}
OLOST_E = {"n_l2_reports": "40", "n_dmiss_reports": "40",
           "n_dmiss_report_counts": "3,4,42", "n_dmiss_reported_lines": "40",
           "n_dmiss_reported_value": "3,4,42", "o_l2_dmiss_counts": "42",
           "o_l2_dmiss_dmiss_count": "42", "sink_l2_dmiss_counts": "42",
           "sink_faults_all": "342"}
O2 = {**tb.O_BASE, "o_faults_received": "342",
      "o_faults_received_type_1": "2", "o_faults_received_type_2": "340",
      "o_fault_identity_lines": "342", "o_fault_identity_ok": "342"}
RECORDED = {"check_tt_dmiss_window", "check_evt_dmiss_once",
            "check_evt_o_reports", "check_evt_no_mit", "check_evt_posts_min"}
NEW_CHECKS = {"check_olost_unsent", "check_olost_none_before_restart",
              "check_olost_reported_once", "check_olost_unsent_ended",
              "check_olost_no_new_table"}


def make_run(tmp_path, device="b1", result=None, n=None, evt=None, o2=None):
    runs = tmp_path / "r"
    run_dir = te.make_e_run(runs, "E-miss", device,
                            evt={**OLOST_E, **(evt or {})},
                            result={**OLOST_RESULT, **(result or {})},
                            n={**OLOST_N, **(n or {})})
    # The first timpani-o: what it holds must not be read as the second's.
    (run_dir / "o_stats.txt").write_text(tb.kv(
        {"o_notify_failed": "7", "o_faults_received": "0"}))
    (run_dir / "o2_stats.txt").write_text(tb.kv({**O2, **(o2 or {})}))
    run_dir.rename(run_dir.with_name(
        run_dir.name.replace("E-miss", "E-olost")))
    return runs


def row(tmp_path, device="b1", **changes):
    runs = make_run(tmp_path, device, **changes)
    lines = r_summary.summary_lines(device, runs, tmp_path / "r6_0", "E")
    return dict(part.split("=", 1) for part in lines[0].split())


def failed(fields):
    return {k for k, v in te.checks(fields).items() if v == "fail"}


# --------------------------------------------------------------- healthy

def test_healthy_run_fails_nothing_and_has_its_checks(tmp_path):
    # Act
    fields = row(tmp_path / "o")
    miss = te.row_of(tmp_path / "m", "E-miss")

    # Assert
    assert failed(fields) == set()
    assert fields["missing"] == "none"
    assert set(te.checks(fields)) - set(te.checks(miss)) == NEW_CHECKS | {
        "check_cbs_cpu_is_table_cpu"}
    assert set(te.checks(miss)) <= set(te.checks(fields))
    assert {fields[name] for name in NEW_CHECKS} == {"pass"}


def test_checks_that_the_case_breaks_are_records_with_a_reason(tmp_path):
    fields = row(tmp_path)

    records = {k for k, v in te.checks(fields).items() if v == "record"}
    assert records == RECORDED == set(so.RECORD_REASONS)
    for name in RECORDED:
        assert fields[f"reason_{name}"] == so.RECORD_REASONS[name]


def test_every_replaced_or_recorded_check_exists_in_the_e_miss_row(tmp_path):
    miss = te.checks(te.row_of(tmp_path, "E-miss"))

    assert set(so.RECORD_REASONS) | set(so.REPLACED) <= set(miss)


def test_records_show_the_times_and_the_other_faults(tmp_path):
    fields = row(tmp_path)

    assert fields["olost_connected_after_kill_s"] == "37.000"
    assert fields["olost_tt_report_after_connect_s"] == "0.100"
    assert fields["olost_budget_unsent"] == "300"
    assert fields["olost_mit_unsent"] == "0"
    assert fields["o_faults_received_type_2"] == "340"
    assert fields["fault_reports_not_sent"] == "488"
    assert fields["tt_dmiss_not_reported"] == "374"


# ------------------------------------------------------- one broken fact

@pytest.mark.parametrize("change, check", [
    ({"olost_tt_unsent_in_outage": "0"}, "check_olost_unsent"),
    ({"olost_cbs_unsent_in_outage": "0"}, "check_olost_unsent"),
    ({"olost_tt_unsent_write_failed": "0"}, "check_olost_unsent"),
    ({"olost_sink_dmiss_before_restart": "1"},
     "check_olost_none_before_restart"),
    ({"olost_tt_o2_dmiss": "0"}, "check_olost_reported_once"),
    ({"olost_cbs_sink_dmiss": "2"}, "check_olost_reported_once"),
    ({"olost_cbs_sink_dmiss_counts": "41"}, "check_olost_reported_once"),
    ({"olost_sink_dmiss_all": "3"}, "check_olost_reported_once"),
    ({"olost_tt_attempts_after_report": "1"}, "check_olost_unsent_ended"),
    ({"olost_cbs_attempts": "41"}, "check_olost_unsent_ended"),
    ({"olost_tables_before_kill": "0"}, "check_olost_no_new_table"),
    ({"olost_tables_before_kill": "3"}, "check_olost_no_new_table"),
    ({"olost_tables_after_kill": "1"}, "check_olost_no_new_table"),
    ({"olost_o2_push_lines": "1"}, "check_olost_no_new_table"),
    ({"olost_o2_table_applied_lines": "1"}, "check_olost_no_new_table"),
    ({"olost_unsent_lines": "480"}, "check_sink_faults"),
    ({"n_cbs_cpu": "3"}, "check_cbs_cpu_is_table_cpu")])
def test_broken_fact_fails_only_its_check(tmp_path, change, check):
    assert failed(row(tmp_path, result=change)) == {check}


@pytest.mark.parametrize("evt, check", [
    ({"o_l2_dmiss_counts": "41"}, "check_evt_dmiss_count"),
    ({"o_l2_dmiss_current_limit": "3"}, "check_evt_dmiss_count"),
    ({"evt_cnt_missed": "10"}, "check_evt_dmiss_count"),
    ({"sink_faults_all": "300"}, "check_sink_faults"),
    ({"app_pending": "1"}, "check_evt_delivery")])
def test_checks_of_e_miss_that_still_judge(tmp_path, evt, check):
    assert check in failed(row(tmp_path, evt=evt))


# Two attempt lines written at the same moment can be mixed: both are lost
# for the count, the run is good.
@pytest.mark.parametrize("lost, broken", [(3, set()), (4, {
    "check_olost_unsent_ended", "check_sink_faults"})])
def test_mixed_attempt_lines_are_tolerated_up_to_a_limit(tmp_path, lost,
                                                         broken):
    fields = row(tmp_path, result={"olost_tt_attempts": str(150 - lost)},
                 n={"faults_forwarded": str(790 - lost)})

    assert failed(fields) == broken


def test_two_tables_before_the_kill_are_a_good_run(tmp_path):
    fields = row(tmp_path, result={"olost_tables_before_kill": "2"})

    assert failed(fields) == set()


def test_late_check_line_of_the_cpu_check_fails(tmp_path):
    fields = row(tmp_path, n={"l2_not_bound_lines": "1"})

    assert failed(fields) == {"check_l2_not_bound"}


def test_report_that_never_came_is_a_failure_with_the_missing_key(tmp_path):
    # Arrange: before PR #121 the claim stayed taken: one attempt, unsent
    change = {"olost_tt_unsent": "1", "olost_tt_unsent_in_outage": "1",
              "olost_tt_unsent_not_connected": "1",
              "olost_tt_unsent_write_failed": "0", "olost_tt_attempts": "1",
              "olost_tt_attempts_after_report": "n/a",
              "olost_tt_o2_dmiss": "0", "olost_tt_sink_dmiss": "0",
              "olost_tt_o2_dmiss_counts": "none",
              "olost_tt_sink_dmiss_counts": "none",
              "olost_o2_dmiss_all": "1", "olost_sink_dmiss_all": "1"}

    # Act
    fields = row(tmp_path, result=change)

    # Assert
    assert {"check_olost_reported_once",
            "check_olost_unsent_ended"} <= failed(fields)
    assert fields["missing"] == "olost_tt_attempts_after_report"


def test_faults_of_the_second_timpani_o_are_the_ones_judged(tmp_path):
    fields = row(tmp_path, o2={"o_notify_failed": "1",
                               "o_fault_identity_ok": "341"})

    assert failed(fields) == {"check_o_notify_failed",
                              "check_fault_identity"}


def test_missing_statistics_of_the_second_timpani_o_do_not_pass(tmp_path):
    runs = make_run(tmp_path)
    next(runs.iterdir()).joinpath("o2_stats.txt").unlink()

    line = r_summary.summary_lines("b1", runs, tmp_path / "r6_0", "E")[0]

    fields = dict(part.split("=", 1) for part in line.split())
    assert {"check_o_notify_failed", "check_fault_identity"} <= \
        failed(fields)


def test_throttling_checks_are_records_on_b2_as_for_e_miss(tmp_path):
    fields = row(tmp_path, device="b2", n={"slowed_down_last": "3"})

    assert fields["check_n_kick_slowed"] == "record"
    assert failed(fields) == set()


# --------------------------------------------------------- other cases

def test_other_cases_record_the_memory_lock_and_the_unsent_lines(tmp_path):
    result = {f"memory_locked_lines_{label}": "1"
              for label in ("n", "producer", "consumer")}
    fields = te.row_of(tmp_path, "E-norm", result=result,
                       n={"fault_reports_not_sent": "0"})

    for key in result:
        assert fields[key] == "1"
    assert fields["fault_reports_not_sent"] == "0"
    assert not [key for key in fields if "olost" in key]
