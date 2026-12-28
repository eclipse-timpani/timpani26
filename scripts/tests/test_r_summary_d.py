# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Tests of the series D checks of the run summary (feature 013, stage 2;
scripts/target-verify/r_summary_d.py through r_summary.summary_lines).

Each run directory gets the key=value files of a healthy run of its case:
a window of 30 s (T0+10 s .. T0+40 s), for D-hang a freeze at T0+25 s.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import sys

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import fault_sink  # noqa: E402  (path set above)
import o_log_stats  # noqa: E402
import r_case_threads  # noqa: E402
import r_summary  # noqa: E402
import r_summary_d  # noqa: E402
import timpani_log_stats  # noqa: E402

COMMIT = "4ae62c2"
RESULT = {"result": "completed", "placement_S0_ok": "1",
          "placement_S1_ok": "1", "placement_S2_ok": "1",
          "placement_S3_ok": "1", "registered_tids_ok": "1",
          "tt_task_migrations_delta": "0", "tt_task_last_cpu_ok": "1",
          "scx_changes_before_stop": "0", "scx_enabled_until_stop": "1",
          "t0_unix": "1000.000000", "window_start_unix": "1010.000000",
          "window_end_unix": "1040.000000"}
N_BASE = {"bpf_load_failed": "0", "replenisher_started": "1",
          "replenisher_probe_failed": "0", "replenisher_start_failed": "0",
          "replenisher_not_running": "0", "replenisher_fifo_not_applied": "0",
          "cbs_cpu_not_isolated": "0", "cbs_entries_rejected": "0",
          "replenisher_watches_last": "1", "kick_runs_failed_last": "-",
          "slowed_down_last": "-", "stats_running": "1", "stats_final": "1",
          "tt_dmiss_within_limit": "0", "tt_dmiss_no_limit": "0",
          "tt_dmiss_threshold": "1", "faults_forwarded": "3",
          "faults_forwarded_without_dmiss": "2", "tt_counter_lines": "30",
          "memory_locked": "1", "tt_dmiss_lines_in_window": "0",
          "tt_dmiss_threshold_before_window": "1", "tt_final_lines": "1",
          "tt_late": "0", "tt_unjudged": "0", "tt_closed_by_update": "0",
          "tt_unbound": "0", "tt_open": "1", "tt_scans": "41000",
          "tt_scan_overrun": "0", "tables_received": "1"}
O_BASE = {"o_notify_failed": "0", "o_faults_received_type_0": "0",
          "o_faults_received_type_1": "1", "o_faults_received_type_2": "2",
          "o_faults_received_type_3": "0", "o_faults_received_type_4": "4",
          "o_faults_received_type_other": "0",
          "o_fault_type_1_task_counts": "tt_task:1"}
A_BASE = {"p_frames": "750", "p_published": "260",
          "c_frames_in_window": "255"}
K_BASE = {"kmsg_new_stall": "0", "kmsg_new_disabled_abnormal": "0"}
CASES = {
    "D-late": ({}, {"tt_released": "2050", "tt_on_time": "0",
                    "tt_expired": "2049", "tt_missed": "2049",
                    "tt_dmiss_first_unix": "1000.600000",
                    "tt_dmiss_threshold_first_unix": "1000.600000"}),
    "D-hang": ({"freeze_sent_unix": "1025.500000",
                "resume_sent_unix": "1043.000000"},
               {"tt_released": "2106", "tt_on_time": "1251",
                "tt_expired": "854", "tt_missed": "854",
                "tt_dmiss_first_unix": "1025.600000",
                "tt_dmiss_threshold_first_unix": "1025.700000"}),
}
BOTH = tuple(CASES)
COMMON_D_CHECKS = {
    "check_result", "check_placement", "check_registered_tids",
    "check_tt_migrations", "check_tt_last_cpu", "check_n_zero_counts",
    "check_n_replenisher", "check_n_kick_slowed", "check_no_promote_stats",
    "check_o_notify_failed", "check_kmsg_stall", "check_scx_stable",
    "check_scx_enabled_until_stop", "check_kmsg_abnormal",
    "check_stats_final", "check_tt_final", "check_tt_identity",
    "check_dmiss_reported_once", "check_scan", "check_memory_locked"}
OWN_CHECKS = {
    "D-late": {"check_tt_none_on_time", "check_tt_missed_rate",
               "check_report_delay"},
    "D-hang": {"check_freeze", "check_tt_on_time_before",
               "check_tt_missed_after", "check_no_miss_before_freeze",
               "check_report_delay"}}


def kv(values):
    return "".join(f"{k}={v}\n" for k, v in values.items()
                   if v is not None)


def dmiss(workload="fcw_producer_tt", task="tt_task", count=4):
    return (f"fault t=1.0 workload_id={workload} node_id=t26s2 "
            f"task_name={task} type=DMISS cumulative_dmiss={count} "
            "type_value=1 count=0\n")


CBS_DMISS = dmiss("verify_wl_cbs", "cbs_task", 3)
MIT = CBS_DMISS.replace("type=DMISS", "type=MIT_VIOLATION")


def make_run(runs, case, result=None, n=None, o=None, sink=(dmiss(),)):
    """A healthy run with the given keys replaced (None: left out)."""
    own_result, own_n = CASES[case]
    run_dir = runs / f"b1_{COMMIT}_{case}_1"
    run_dir.mkdir(parents=True)
    files = {"result.txt": {**RESULT, **own_result, **(result or {})},
             "n_stats.txt": {**N_BASE, **own_n, **(n or {})},
             "o_stats.txt": {**O_BASE, **(o or {})},
             "app_stats.txt": A_BASE, "kmsg_stats.txt": K_BASE}
    for name, values in files.items():
        (run_dir / name).write_text(kv(values))
    (run_dir / "sink.txt").write_text(
        MIT + "".join(sink) + f"summary faults={6 + len(sink)} "
        f"type_UNKNOWN=2 type_DMISS={len(sink)} type_other=4 first_t=n/a "
        "last_t=n/a\n")


def row(runs, **kwargs):
    case = kwargs.pop("case")
    make_run(runs, case, **kwargs)
    line = r_summary.summary_lines("b1", runs, runs, "D")[0]
    return dict(word.split("=", 1) for word in line.split())


def failed(found):
    return {key for key, text in found.items()
            if key.startswith("check_") and text == "fail"}


# ---------------------------------------------------------------- healthy

@pytest.mark.parametrize("case", BOTH)
def test_healthy_run_passes_exactly_the_checks_of_its_case(tmp_path, case):
    found = row(tmp_path, case=case)

    names = {key for key in found if key.startswith("check_")}
    assert names == COMMON_D_CHECKS | OWN_CHECKS[case]
    assert {found[name] for name in names} == {"pass"}
    assert found["missing"] == "none"


def test_series_d_lists_only_its_runs_in_case_order(tmp_path):
    for case in reversed(BOTH):
        make_run(tmp_path, case)
    (tmp_path / f"b1_{COMMIT}_B-smoke_1").mkdir()

    lines = r_summary.summary_lines("b1", tmp_path, tmp_path, "D")

    assert [line.split()[1] for line in lines[:-1]] == [
        "case=D-late", "case=D-hang"]
    assert lines[-1].startswith("summary runs=2 all_pass=2 ")


def test_main_accepts_series_d(tmp_path, capsys):
    make_run(tmp_path, "D-late")

    code = r_summary.main(["--device", "b1", "--series", "D",
                           "--runs-dir", str(tmp_path)])

    assert code == 0
    assert "summary runs=1 all_pass=1" in capsys.readouterr().out


def test_other_cases_are_not_d_cases():
    assert r_summary_d.is_d_case("D-late")
    assert not r_summary_d.is_d_case("B-smoke")
    assert not r_summary_d.is_d_case("E-norm")


# ------------------------------------------------------ checks of both cases

@pytest.mark.parametrize("n,check", [
    ({"tt_final_lines": "2"}, "check_tt_final"),
    ({"tt_final_lines": "0"}, "check_tt_final"),
    ({"tt_open": "3"}, "check_tt_identity"),
    ({"tt_open": "-1"}, "check_tt_identity"),
    ({"tt_unjudged": "2"}, "check_tt_identity"),
    ({"tt_closed_by_update": "1"}, "check_tt_identity"),
    ({"tt_unbound": "1"}, "check_tt_identity"),
    ({"tt_dmiss_threshold": "2"}, "check_dmiss_reported_once"),
    ({"tt_dmiss_threshold": "0"}, "check_dmiss_reported_once"),
    ({"faults_forwarded": "4"}, "check_dmiss_reported_once"),
    # 0.9 * 1000 scans/s * 40 s = 36000
    ({"tt_scans": "35999"}, "check_scan"),
    ({"memory_locked": "0"}, "check_memory_locked"),
    ({"stats_final": "0"}, "check_stats_final")])
@pytest.mark.parametrize("case", BOTH)
def test_wrong_value_at_timpani_n_fails_its_check_only(tmp_path, case, n,
                                                       check):
    assert failed(row(tmp_path, case=case, n=n)) == {check}


def test_two_open_releases_at_the_stop_are_allowed(tmp_path):
    assert failed(row(tmp_path, case="D-hang", n={"tt_open": "2"})) == set()


def test_unjudged_release_is_allowed_only_where_the_producer_is_frozen(
        tmp_path):
    n = {"tt_unjudged": "1"}

    assert failed(row(tmp_path, case="D-hang", n=n)) == set()
    assert failed(row(tmp_path, case="D-late", n=n)) == {"check_tt_identity"}


def test_late_scan_is_a_record(tmp_path):
    found = row(tmp_path, case="D-late", n={"tt_scan_overrun": "3"})

    assert failed(found) == set()
    assert found["tt_scan_overrun"] == "3"


@pytest.mark.parametrize("change", [
    {"o": {"o_fault_type_1_task_counts": "none"}},
    {"o": {"o_fault_type_1_task_counts": "tt_task:2"}},
    {"sink": ()}, {"sink": (dmiss(), dmiss())},
    {"sink": (dmiss(count=2),)}])
@pytest.mark.parametrize("case", BOTH)
def test_report_must_reach_timpani_o_and_the_sink_exactly_once(
        tmp_path, case, change):
    assert failed(row(tmp_path, case=case, **change)) == {
        "check_dmiss_reported_once"}


@pytest.mark.parametrize("case", BOTH)
def test_dmiss_of_the_cbs_task_does_not_replace_the_report_of_tt_task(
        tmp_path, case):
    found = row(tmp_path, case=case, sink=(CBS_DMISS,),
                o={"o_fault_type_1_task_counts": "cbs_task:1"})

    assert failed(found) == {"check_dmiss_reported_once"}


@pytest.mark.parametrize("case", BOTH)
def test_dmiss_of_the_cbs_task_does_not_disturb_the_report_of_tt_task(
        tmp_path, case):
    found = row(tmp_path, case=case, sink=(dmiss(), CBS_DMISS),
                o={"o_faults_received_type_1": "2",
                   "o_fault_type_1_task_counts": "cbs_task:1,tt_task:1"})

    assert failed(found) == set()
    assert (found["sink_type_DMISS"], found["sink_tt_dmiss_reports"],
            found["sink_tt_dmiss_count"]) == ("2", "1", "4")


def test_sink_lines_are_read_as_fault_sink_writes_them():
    record = fault_sink.FaultRecord(1.0, "fcw_producer_tt", "t26s2",
                                    "tt_task", 1, 5, 0)

    assert r_summary_d.tt_dmiss_keys([fault_sink.format_fault(record)]) == {
        "sink_tt_dmiss_reports": "1", "sink_tt_dmiss_count": "5"}


def test_task_counts_are_read_as_o_log_stats_writes_them():
    line = ("[Orchestrator] Fault from t26s2 task={} type=1 count=0 "
            "dmiss_count=4 current_limit=0 node_time_ns=9")
    report = o_log_stats.format_report("x", o_log_stats.collect(
        [line.format(task) for task in ("tt_task", "cbs_task", "tt_task")]))
    text = dict(item.split("=", 1) for item in report.splitlines())[
        "o_fault_type_1_task_counts"]

    assert text == "cbs_task:1,tt_task:2"
    assert r_summary_d.task_count(text, "tt_task") == 2
    assert r_summary_d.task_count("none", "tt_task") == 0


# ----------------------------------------------------------------- D-late

def test_one_job_on_time_fails_the_late_case(tmp_path):
    assert failed(row(tmp_path, case="D-late", n={"tt_on_time": "1"})) == {
        "check_tt_none_on_time"}


@pytest.mark.parametrize("missed,failing", [
    ("1950", set()), ("1949", {"check_tt_missed_rate"})])
def test_missed_rate_needs_every_release_from_one_second_after_t0(
        tmp_path, missed, failing):
    # 50 jobs/s * (40 s - 1 s) = 1950
    assert failed(row(tmp_path, case="D-late",
                      n={"tt_missed": missed})) == failing


@pytest.mark.parametrize("report,failing", [
    ("1002.000000", set()), ("1002.100000", {"check_report_delay"}),
    ("1000.000000", {"check_report_delay"})])
def test_late_report_comes_within_two_seconds_of_t0(tmp_path, report,
                                                    failing):
    assert failed(row(tmp_path, case="D-late", n={
        "tt_dmiss_threshold_first_unix": report})) == failing


# ----------------------------------------------------------------- D-hang

def test_hang_without_a_freeze_time_fails_and_names_the_missing_key(
        tmp_path):
    found = row(tmp_path, case="D-hang",
                result={"freeze_sent_unix": None, "freeze_error":
                        "not_started"})

    assert failed(found) == OWN_CHECKS["D-hang"]
    assert "freeze_sent_unix" in found["missing"]
    assert found["freeze_error"] == "not_started"


def test_hang_without_a_resume_time_fails(tmp_path):
    found = row(tmp_path, case="D-hang", result={"resume_sent_unix": None})

    assert failed(found) == {"check_freeze", "check_tt_missed_after"}
    assert found["missing"] == "resume_sent_unix,resume_sent_unix"


def test_resume_before_the_freeze_fails_check_freeze(tmp_path):
    assert failed(row(tmp_path, case="D-hang", result={
        "resume_sent_unix": "1025.400000"})) == {
            "check_freeze", "check_tt_missed_after"}


@pytest.mark.parametrize("n,check", [
    # 50 * (25.5 - 1) = 1225 to 50 * 25.5 = 1275
    ({"tt_on_time": "1224"}, "check_tt_on_time_before"),
    ({"tt_on_time": "1276"}, "check_tt_on_time_before"),
    # 50 * 14.5 - 2 = 723 to 50 * 17.5 + 4 = 879
    ({"tt_missed": "722"}, "check_tt_missed_after"),
    ({"tt_missed": "880"}, "check_tt_missed_after"),
    ({"tt_dmiss_threshold_first_unix": "1026.600000"},
     "check_report_delay"),
    ({"tt_dmiss_threshold_first_unix": "1025.500000"},
     "check_report_delay")])
def test_hang_value_outside_its_bound_fails_its_check_only(tmp_path, n,
                                                           check):
    assert failed(row(tmp_path, case="D-hang", n=n)) == {check}


@pytest.mark.parametrize("on_time,missed", [("1225", "723"),
                                            ("1275", "879")])
def test_values_just_inside_the_bounds_pass(tmp_path, on_time, missed):
    assert failed(row(tmp_path, case="D-hang", n={
        "tt_on_time": on_time, "tt_missed": missed,
        "tt_dmiss_threshold_first_unix": "1026.400000"})) == set()


def test_miss_before_the_freeze_is_a_record_with_its_reason(tmp_path):
    found = row(tmp_path, case="D-hang",
                n={"tt_dmiss_first_unix": "1025.499999"})

    assert failed(found) == set()
    assert found["check_no_miss_before_freeze"] == "record"
    assert found["reason_check_no_miss_before_freeze"] == \
        r_summary_d.REASON_EARLY_MISS


def test_freeze_after_the_window_end_proves_nothing_and_fails(tmp_path):
    found = row(tmp_path, case="D-hang",
                result={"freeze_sent_unix": "1040.500000"},
                n={"tt_on_time": "2000", "tt_missed": "0",
                   "tt_dmiss_first_unix": "1040.600000",
                   "tt_dmiss_threshold_first_unix": "1040.700000"})

    assert failed(found) == {"check_tt_missed_after"}


def test_no_report_at_all_is_a_missing_key(tmp_path):
    found = row(tmp_path, case="D-hang", n={
        "tt_dmiss_first_unix": "n/a",
        "tt_dmiss_threshold_first_unix": "n/a"})

    assert failed(found) == {"check_no_miss_before_freeze",
                             "check_report_delay"}
    assert found["missing"] == ("tt_dmiss_first_unix,"
                                "tt_dmiss_threshold_first_unix")


# ---------------------------------------------------------------- records

def test_hang_records_the_delays_and_the_other_sink_reports(tmp_path):
    found = row(tmp_path, case="D-hang")

    assert found["dmiss_first_after_freeze_s"] == "0.100000"
    assert found["dmiss_report_after_freeze_s"] == "0.200000"
    assert found["sink_minus_dmiss"] == "6"
    assert (found["o_faults_received_type_4"], found["p_frames"],
            found["o_fault_type_1_task_counts"]) == (
                "4", "750", "tt_task:1")


@pytest.mark.parametrize("case", BOTH)
def test_cpu_time_of_the_monitor_thread_is_a_record_without_a_check(
        tmp_path, case):
    keys = {name: str(number) for number, name in
            enumerate(r_case_threads.KEY_NAMES, start=1)}
    found = row(tmp_path, case=case,
                result={**keys, "n_mon_cpu_pct": "99.000",
                        "n_mon_tid": "n/a"})

    assert failed(found) == set()
    assert {name: found[name] for name in keys} == {
        **keys, "n_mon_cpu_pct": "99.000", "n_mon_tid": "n/a"}


def test_every_thread_key_of_the_runner_is_a_record_of_the_d_rows():
    assert r_summary_d.THREAD_RECORD_KEYS == tuple(
        ("R", name) for name in r_case_threads.KEY_NAMES)


def test_late_row_has_no_freeze_records(tmp_path):
    found = row(tmp_path, case="D-late")

    assert "freeze_sent_unix" not in found
    assert "dmiss_report_after_freeze_s" not in found
    assert found["tt_expired"] == "2049"
    assert found["dmiss_report_after_t0_s"] == "0.600000"


def test_delay_is_not_available_without_a_freeze_time(tmp_path):
    found = row(tmp_path, case="D-hang", result={"freeze_sent_unix": None})

    assert found["dmiss_first_after_freeze_s"] == "n/a"


def test_every_key_of_the_d_rows_is_printed_by_its_tool():
    n_keys = {line.split("=")[0] for line in timpani_log_stats.format_report(
        "x", timpani_log_stats.collect([])).splitlines()}
    o_keys = {line.split("=")[0] for line in o_log_stats.format_report(
        "x", o_log_stats.collect([])).splitlines()}

    for source, key in r_summary_d.D_RECORD_KEYS:
        if source in ("N", "O"):
            assert key in (n_keys if source == "N" else o_keys), key
