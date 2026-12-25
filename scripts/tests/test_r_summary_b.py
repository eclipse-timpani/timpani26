# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Tests for the bundle B checks of the run summary (spec section 2, C4, C5;
scripts/target-verify/r_summary_b.py through r_summary.summary_lines).

Each run directory gets the key=value files that the tools print for a
healthy run of its case (timpani_log_stats, o_log_stats, app_log_stats,
kmsg_delta, the fault_sink summary line and the runner's result.txt), with
no clock, gpdata or irq file: bundle B starts no clock sampler and builds
without gpdata.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import re
import sys

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import fault_sink  # noqa: E402  (path set above)
import kmsg_delta  # noqa: E402
import o_log_stats  # noqa: E402
import r_summary  # noqa: E402
import r_summary_b  # noqa: E402
import timpani_log_stats  # noqa: E402

COMMIT = "2b75c7e"

RESULT = {"result": "completed", "exit_status": "0", "placement_S0_ok": "1",
          "placement_S1_ok": "1", "placement_S2_ok": "1",
          "placement_S3_ok": "1", "registered_tids_ok": "1",
          "tt_task_migrations_delta": "0", "tt_task_last_cpu_ok": "1",
          "cbs_task_migrations_delta": "0", "scx_changes_before_stop": "0",
          "scx_enabled_until_stop": "1", "window_start_unix": "100.000000",
          "window_end_unix": "160.000000", "irq_start_error": "n/a"}

N_BASE = {"lines_total": "400", "bpf_load_failed": "0",
          "replenisher_started": "1", "replenisher_probe_failed": "0",
          "replenisher_start_failed": "0", "replenisher_not_running": "0",
          "replenisher_fifo_not_applied": "0", "tables_received": "2",
          "cbs_cpu_not_isolated": "0", "cbs_entries_rejected": "0",
          "l2_not_bound_lines": "0", "late_binding_found_lines": "0",
          "tt_dmiss_within_limit": "0", "tt_dmiss_no_limit": "0",
          "tt_dmiss_threshold": "0", "cbs_budget_us_last": "2000",
          "cbs_period_us_last": "18000", "replenisher_watches_last": "1",
          "kick_runs_failed_last": "-", "slowed_down_last": "-",
          "stats_lines": "40", "tt_dmiss_lines_in_window": "0",
          "tt_dmiss_threshold_before_window": "0", "stats_running": "1",
          "stats_runs": "120", "stats_failed": "0", "stats_slowed_down": "0",
          "stats_wake_late_max_us": "40", "stats_late_avg_us": "0",
          "stats_late_max_us": "0", "stats_late_le_50us": "0",
          "stats_late_le_100us": "0", "stats_late_le_500us": "0",
          "stats_late_le_1000us": "0", "stats_late_le_5000us": "0",
          "stats_late_gt_5000us": "0", "stats_final": "1",
          "late_within_100us_pct": "-", "late_within_1000us_pct": "-"}
N_QUIET = {**N_BASE, "faults_forwarded": "0",
           "faults_forwarded_without_dmiss": "0", "fault_lines": "0",
           "stats_kicks": "0", "stats_promotions": "0", "stats_refills": "0"}
N_SHARE = {**N_BASE, "faults_forwarded": "1100",
           "faults_forwarded_without_dmiss": "1100", "fault_lines": "1100",
           "stats_kicks": "40", "stats_promotions": "1098",
           "stats_refills": "1098"}
N_LONE = {**N_BASE, "faults_forwarded": "3300",
          "faults_forwarded_without_dmiss": "3300", "fault_lines": "3300",
          "stats_kicks": "12", "stats_promotions": "3299",
          "stats_refills": "3299", "stats_late_avg_us": "35",
          "stats_late_max_us": "900", "stats_late_le_50us": "3000",
          "stats_late_le_100us": "3200", "stats_late_le_500us": "3290",
          "stats_late_le_1000us": "3299", "stats_late_le_5000us": "3299",
          "late_within_100us_pct": "97.00",
          "late_within_1000us_pct": "100.00"}

O_BASE = {"o_node_connected": "1", "o_faults_received_type_0": "0",
          "o_faults_received_type_1": "0", "o_faults_received_type_3": "0",
          "o_notify_failed": "0", "o_retry_queued": "0",
          "o_fault_queue_full": "0"}

A_BASE = {"p_frames": "3000", "p_published": "1040",
          "p_period_ms_min": "19.90", "p_period_ms_max": "20.10",
          "p_resp_ms_p50": "0.20", "p_resp_ms_p99": "0.40",
          "p_resp_ms_max": "0.90", "p_flag_deadline_miss": "0",
          "c_frames_in_window": "1040", "c_cpu_ms_p50": "1.50",
          "c_cpu_ms_p99": "1.60", "c_cpu_ms_max": "1.70",
          "published_not_processed": "0", "backlog_at_window_end": "0"}

K_BASE = {"kmsg_new_lines": "2", "kmsg_new_sched_ext": "2",
          "kmsg_new_enabled": "1", "kmsg_new_disabled": "0",
          "kmsg_new_disabled_abnormal": "0", "kmsg_new_stall": "0",
          "scx_ev_enq_skip_migration_disabled_running": "0",
          "scx_ev_enq_skip_migration_disabled_end": "0"}

HEALTHY = {
    "B-smoke": {"n": N_QUIET, "o": {"o_faults_received": "0",
                                    "o_faults_received_type_2": "0"},
                "sink": 0},
    "B-share": {"n": {**N_SHARE, "slowed_down_last": "3"},
                "o": {"o_faults_received": "1099",
                      "o_faults_received_type_2": "1099"},
                "sink": 1099},
    "B-norm-on": {"n": N_QUIET, "o": {"o_faults_received": "0",
                                      "o_faults_received_type_2": "0"},
                  "sink": 0},
    "B-lone-on": {"n": N_LONE, "o": {"o_faults_received": "3298",
                                     "o_faults_received_type_2": "3298"},
                  "sink": 3298},
}
R_ONLY_KEYS = ("cpu_tt_task", "foreign_run_ms_S1_S3", "clock",
               "irq_cpu", "gp_", "tt_short", "cbs_short", "dominant_")


def kv(values):
    return "".join(f"{k}={v}\n" for k, v in values.items())


def sink_text(faults):
    return ("fault_sink_version=1\nlistening port=50071 address=127.0.0.1 "
            "t=90.000000\nstop signal=SIGTERM t=170.000000\n"
            f"summary faults={faults} type_UNKNOWN={faults} type_DMISS=0 "
            "type_other=0 first_t=n/a last_t=n/a\n")


def make_b_run(runs, case, device="b1", result=None, n=None, o=None,
               a=None, k=None, sink=None):
    """A run directory of a healthy B run, with the given keys replaced."""
    healthy = HEALTHY[case]
    run_dir = runs / f"{device}_{COMMIT}_{case}_1"
    run_dir.mkdir(parents=True)
    files = {"result.txt": {**RESULT, **(result or {})},
             "n_stats.txt": {**healthy["n"], **(n or {})},
             "o_stats.txt": {**O_BASE, **healthy["o"], **(o or {})},
             "app_stats.txt": {**A_BASE, **(a or {})},
             "kmsg_stats.txt": {**K_BASE, **(k or {})}}
    for name, values in files.items():
        (run_dir / name).write_text(kv(values))
    faults = healthy["sink"] if sink is None else sink
    (run_dir / "sink.txt").write_text(sink_text(faults))
    return run_dir


def summarise(tmp_path, device="b1"):
    runs = tmp_path / "r"
    runs.mkdir(exist_ok=True)
    return r_summary.summary_lines(device, runs, tmp_path / "r6_0")


def row(lines, case, device="b1"):
    name = f"{device}_{COMMIT}_{case}_1"
    found = [line for line in lines if line.startswith(f"run={name} ")]
    assert len(found) == 1, lines
    return dict(part.split("=", 1) for part in found[0].split())


def checks_of(values):
    return {k: v for k, v in values.items() if k.startswith("check_")}


def has_no_fail(values):
    return "fail" not in checks_of(values).values()


def row_for(tmp_path, case, device="b1", **changes):
    make_b_run(tmp_path / "r", case, device=device, **changes)
    return row(summarise(tmp_path, device), case, device)


# ---------------------------------------------------------- whole series

def test_healthy_series_of_the_four_b_runs_ends_with_all_pass(tmp_path):
    # Arrange
    for case in HEALTHY:
        make_b_run(tmp_path / "r", case)

    # Act
    lines = summarise(tmp_path)

    # Assert
    for case in HEALTHY:
        values = row(lines, case)
        assert has_no_fail(values), (case, checks_of(values))
        assert values["missing"] == "none", case
    assert lines[-1] == ("summary runs=4 all_pass=4 with_fail=0 "
                         "not_counted=0")
    assert not [line for line in lines if line.startswith(("r6", "r6_0"))]


def test_b2_lone_on_stall_is_record_on_b2_and_fail_on_b1(tmp_path):
    # Arrange: frames stop and the scheduler is ejected (spec section 7)
    stall = dict(result={"scx_changes_before_stop": "1",
                         "scx_enabled_until_stop": "0"},
                 n={"faults_forwarded": "40",
                    "faults_forwarded_without_dmiss": "40",
                    "fault_lines": "40", "stats_promotions": "30",
                    "stats_refills": "0", "stats_failed": "2",
                    "slowed_down_last": "4"},
                 o={"o_faults_received": "40",
                    "o_faults_received_type_2": "28"},
                 a={"c_frames_in_window": "0", "p_published": "0"},
                 k={"kmsg_new_stall": "1", "kmsg_new_disabled": "1",
                    "kmsg_new_disabled_abnormal": "1"},
                 sink=40)
    make_b_run(tmp_path / "r", "B-lone-on", device="b2", **stall)
    make_b_run(tmp_path / "r", "B-lone-on", device="b1", **stall)

    # Act
    on_b2 = row(summarise(tmp_path, "b2"), "B-lone-on", "b2")
    on_b1 = row(summarise(tmp_path, "b1"), "B-lone-on", "b1")

    # Assert
    for name in r_summary_b.ENQ_LAST_RECORD_CHECKS:
        assert on_b2[name] == "record", name
        assert on_b1[name] == "fail", name
    assert has_no_fail(on_b2), checks_of(on_b2)
    assert on_b2["missing"] == "none"


def test_b_rows_never_name_a_key_that_only_r_cases_have(tmp_path):
    # Arrange: a B run with every tool file missing
    run_dir = make_b_run(tmp_path / "r", "B-lone-on")
    for path in run_dir.iterdir():
        path.unlink()

    # Act
    values = row(summarise(tmp_path), "B-lone-on")

    # Assert
    missing = values["missing"].split(",")
    assert missing != ["none"]
    for key in missing:
        assert not key.startswith(R_ONLY_KEYS), key
    assert "check_gpdata_tt_cpu" not in values
    assert "check_r6x_clean" not in values


# ------------------------------------------------- B-common (section 2.1)

@pytest.mark.parametrize("case", list(HEALTHY))
def test_every_b_case_has_the_b_common_checks(tmp_path, case):
    values = row_for(tmp_path, case)

    for name in ("check_scx_enabled_until_stop", "check_kmsg_abnormal",
                 "check_stats_final", "check_cbs_registered",
                 "check_tt_dmiss_window", "check_sink_faults",
                 "check_kmsg_stall", "check_scx_stable"):
        assert values[name] == "pass", name


@pytest.mark.parametrize("changes, check", [
    ({"result": {"scx_enabled_until_stop": "0"}},
     "check_scx_enabled_until_stop"),
    ({"k": {"kmsg_new_disabled_abnormal": "1"}}, "check_kmsg_abnormal"),
    ({"n": {"stats_final": "0"}}, "check_stats_final"),
    ({"n": {"cbs_period_us_last": "20000"}}, "check_cbs_registered"),
    ({"n": {"cbs_budget_us_last": "1000"}}, "check_cbs_registered"),
    ({"n": {"tt_dmiss_lines_in_window": "1"}}, "check_tt_dmiss_window"),
])
def test_b_common_check_fails_for_a_wrong_value(tmp_path, changes, check):
    values = row_for(tmp_path, "B-norm-on", **changes)

    assert values[check] == "fail"


@pytest.mark.parametrize("source, key, check", [
    ("result", "scx_enabled_until_stop", "check_scx_enabled_until_stop"),
    ("k", "kmsg_new_disabled_abnormal", "check_kmsg_abnormal"),
    ("n", "stats_final", "check_stats_final"),
    ("n", "cbs_period_us_last", "check_cbs_registered"),
    ("n", "tt_dmiss_threshold_before_window", "check_tt_dmiss_window"),
])
def test_b_common_check_fails_and_names_a_missing_key(tmp_path, source, key,
                                                      check):
    values = row_for(tmp_path, "B-smoke", **{source: {key: "n/a"}})

    assert values[check] == "fail"
    assert key in values["missing"].split(",")


@pytest.mark.parametrize("sink, verdict", [
    (1100, "pass"), (1097, "pass"), (1096, "fail"), (1101, "fail")])
def test_sink_faults_allow_up_to_three_lost_at_teardown(tmp_path, sink,
                                                        verdict):
    values = row_for(tmp_path, "B-share", sink=sink)

    assert values["check_sink_faults"] == verdict
    assert values["fault_n_minus_sink"] == str(1100 - sink)


def test_r_case_keeps_the_exact_sink_comparison(tmp_path):
    run_dir = make_b_run(tmp_path / "r", "B-share")
    run_dir.rename(tmp_path / "r" / f"b1_{COMMIT}_R1-a_1")

    values = row(summarise(tmp_path), "R1-a")

    assert values["check_sink_faults"] == "fail"
    assert "fault_n_minus_sink" not in values


def test_b_common_records_are_printed(tmp_path):
    values = row_for(tmp_path, "B-share")

    assert values["fault_lines"] == "1100"
    assert values["tt_dmiss_threshold"] == "0"
    assert values["sink_type_DMISS"] == "0"
    assert values["o_fault_queue_full"] == "0"
    assert values["c_cpu_ms_max"] == "1.70"
    assert values["scx_ev_enq_skip_migration_disabled_end"] == "0"
    assert values["stats_runs"] == "120"


# -------------------------------------- B-smoke, B-norm-on (2.2, 2.3)

@pytest.mark.parametrize("case", ["B-smoke", "B-norm-on"])
def test_quiet_case_passes_no_fault_no_throttle_no_kick(tmp_path, case):
    values = row_for(tmp_path, case)

    for name in ("check_no_fault", "check_no_throttle", "check_no_kick"):
        assert values[name] == "pass", name


def test_b_smoke_fails_with_one_kick(tmp_path):
    values = row_for(tmp_path, "B-smoke", n={"stats_kicks": "1"})

    assert values["check_no_kick"] == "fail"


def test_b_norm_on_fails_with_one_promotion(tmp_path):
    values = row_for(tmp_path, "B-norm-on", n={"stats_promotions": "1"})

    assert values["check_no_throttle"] == "fail"


@pytest.mark.parametrize("changes", [
    {"n": {"faults_forwarded": "1"}}, {"o": {"o_faults_received": "1"}},
    {"sink": 1}])
def test_quiet_case_fails_with_any_fault(tmp_path, changes):
    values = row_for(tmp_path, "B-norm-on", **changes)

    assert values["check_no_fault"] == "fail"


@pytest.mark.parametrize("case", ["B-smoke", "B-norm-on"])
@pytest.mark.parametrize("key", ["c_frames_in_window", "p_published"])
def test_quiet_case_fails_check_frames_when_the_apps_did_nothing(
        tmp_path, case, key):
    # Arrange: a silent run has no fault, throttle or kick either
    make_b_run(tmp_path / "r", case, a={key: "0"})

    # Act
    values = row(summarise(tmp_path), case)

    # Assert
    assert values["check_frames"] == "fail"
    assert values["check_no_fault"] == "pass"


@pytest.mark.parametrize("case", ["B-smoke", "B-norm-on"])
def test_quiet_case_passes_check_frames_with_frames(tmp_path, case):
    # Act
    values = row_for(tmp_path, case)

    # Assert
    assert values["check_frames"] == "pass"


MISSING_KEY_CASES = [
    ("B-smoke", "n", "faults_forwarded", "check_no_fault"),
    ("B-norm-on", "o", "o_faults_received", "check_no_fault"),
    ("B-norm-on", "n", "stats_refills", "check_no_throttle"),
    ("B-norm-on", "a", "c_frames_in_window", "check_frames"),
    ("B-smoke", "a", "p_published", "check_frames"),
    ("B-share", "n", "stats_promotions", "check_promoted"),
    ("B-share", "n", "faults_forwarded_without_dmiss",
     "check_be_per_episode"),
    ("B-lone-on", "n", "stats_refills", "check_replenished"),
    ("B-lone-on", "a", "c_frames_in_window", "check_runs_again"),
    ("B-share", "n", "faults_forwarded", "check_sink_faults"),
    ("B-norm-on", "n", "cbs_budget_us_last", "check_cbs_registered"),
]


@pytest.mark.parametrize("case, source, key, check", MISSING_KEY_CASES)
def test_b_check_fails_and_names_its_missing_key(tmp_path, case, source,
                                                 key, check):
    # Arrange
    changes = {source: {key: "n/a"}}

    # Act
    values = row_for(tmp_path, case, **changes)

    # Assert
    assert values[check] == "fail"
    assert key in values["missing"].split(",")


def test_b_check_fails_and_names_a_missing_sink_summary(tmp_path):
    # Arrange
    run_dir = make_b_run(tmp_path / "r", "B-norm-on")
    (run_dir / "sink.txt").write_text("fault_sink_version=1\n")

    # Act
    values = row(summarise(tmp_path), "B-norm-on")

    # Assert
    assert values["check_no_fault"] == "fail"
    assert values["check_sink_faults"] == "fail"
    assert "sink_faults" in values["missing"].split(",")


def test_quiet_case_fails_and_names_missing_stats_kicks(tmp_path):
    values = row_for(tmp_path, "B-smoke", n={"stats_kicks": "-"})

    assert values["check_no_kick"] == "fail"
    assert "stats_kicks" in values["missing"].split(",")


# ------------------------------------------------------- B-share (2.4)

def share_counts(be, type_2, promotions):
    return {"n": {"faults_forwarded": str(be),
                  "faults_forwarded_without_dmiss": str(be),
                  "stats_promotions": str(promotions)},
            "o": {"o_faults_received": str(type_2),
                  "o_faults_received_type_2": str(type_2)},
            "sink": type_2}


def test_b_share_passes_with_episode_counts_inside_the_tolerances(tmp_path):
    values = row_for(tmp_path, "B-share", **share_counts(50, 49, 49))

    for name in ("check_budget_exceeded", "check_promoted",
                 "check_be_per_episode", "check_tt_dmiss_window"):
        assert values[name] == "pass", name
    assert values["be_minus_promotions"] == "1"
    assert values["fault_n_minus_o"] == "1"


def test_b_share_fails_when_four_faults_did_not_reach_timpani_o(tmp_path):
    values = row_for(tmp_path, "B-share", **share_counts(50, 46, 49))

    assert values["check_budget_exceeded"] == "fail"


@pytest.mark.parametrize("promotions, verdict", [
    (55, "fail"), (51, "pass"), (52, "fail"), (47, "pass"), (46, "fail")])
def test_b_share_judges_one_budget_exceed_per_episode(tmp_path, promotions,
                                                      verdict):
    values = row_for(tmp_path, "B-share", **share_counts(50, 49, promotions))

    assert values["check_be_per_episode"] == verdict


@pytest.mark.parametrize("key", ["tt_dmiss_lines_in_window",
                                 "tt_dmiss_threshold_before_window"])
def test_b_share_fails_with_a_dmiss_line_counted_by_the_window(tmp_path,
                                                               key):
    values = row_for(tmp_path, "B-share", n={key: "1"})

    assert values["check_tt_dmiss_window"] == "fail"


def test_b_share_fails_without_budget_exceed_or_promotion(tmp_path):
    values = row_for(tmp_path, "B-share", **share_counts(0, 0, 0))

    assert values["check_budget_exceeded"] == "fail"
    assert values["check_promoted"] == "fail"


def test_b_share_records_slowed_kicks_instead_of_failing(tmp_path):
    values = row_for(tmp_path, "B-share", n={"slowed_down_last": "3"})

    assert values["check_n_kick_slowed"] == "record"
    assert values["slowed_down_last"] == "3"
    assert values["backlog_at_window_end"] == "0"
    assert values["stats_failed"] == "0"


def test_b_share_records_kick_program_failures(tmp_path):
    # Arrange: the check is RECORD in B-share, the failures stay visible
    changes = {"n": {"kick_runs_failed_last": "2", "stats_failed": "2"}}

    # Act
    values = row_for(tmp_path, "B-share", **changes)

    # Assert
    assert values["check_n_kick_slowed"] == "record"
    assert (values["kick_runs_failed_last"], values["stats_failed"]) == (
        "2", "2")


def test_b_share_fails_and_names_missing_type_2(tmp_path):
    values = row_for(tmp_path, "B-share",
                     o={"o_faults_received_type_2": "n/a"})

    assert values["check_budget_exceeded"] == "fail"
    assert "o_faults_received_type_2" in values["missing"].split(",")
    assert values["fault_n_minus_o"] == "n/a"


# ----------------------------------------------------- B-lone-on (2.5)

def test_b_lone_on_passes_replenish_kick_and_frames(tmp_path):
    values = row_for(tmp_path, "B-lone-on")

    for name in ("check_budget_exceeded", "check_be_per_episode",
                 "check_replenished", "check_kick_ok", "check_runs_again",
                 "check_n_kick_slowed"):
        assert values[name] == "pass", name
    assert values["stats_late_le_100us"] == "3200"
    assert values["late_within_100us_pct"] == "97.00"
    assert values["published_not_processed"] == "0"


@pytest.mark.parametrize("changes, check", [
    ({"n": {"stats_refills": "0"}}, "check_replenished"),
    ({"n": {"stats_failed": "1"}}, "check_kick_ok"),
    ({"a": {"c_frames_in_window": "0"}}, "check_runs_again"),
    ({"n": {"slowed_down_last": "3"}}, "check_n_kick_slowed"),
])
def test_b_lone_on_fails_on_b1_and_records_on_b2(tmp_path, changes, check):
    make_b_run(tmp_path / "r", "B-lone-on", device="b1", **changes)
    make_b_run(tmp_path / "r", "B-lone-on", device="b2", **changes)

    on_b1 = row(summarise(tmp_path, "b1"), "B-lone-on", "b1")
    on_b2 = row(summarise(tmp_path, "b2"), "B-lone-on", "b2")

    assert on_b1[check] == "fail"
    assert on_b2[check] == "record"


def test_b_lone_on_fails_and_names_missing_stats_failed(tmp_path):
    values = row_for(tmp_path, "B-lone-on", n={"stats_failed": "-"})

    assert values["check_kick_ok"] == "fail"
    assert "stats_failed" in values["missing"].split(",")


def test_b2_keeps_pass_fail_for_the_other_b_cases(tmp_path):
    values = row_for(tmp_path, "B-norm-on", device="b2",
                     k={"kmsg_new_stall": "1"})

    assert values["check_kmsg_stall"] == "fail"


# ------------------------------------------------------------ helpers

def test_derived_record_is_na_when_an_input_is_not_a_number(tmp_path):
    values = row_for(tmp_path, "B-lone-on",
                     n={"stats_promotions": "many"})

    assert values["be_minus_promotions"] == "n/a"
    assert values["check_be_per_episode"] == "fail"


def test_b_check_constants_have_the_spec_values():
    assert r_summary_b.BE_EPISODE_TOL_LOW == 1
    assert r_summary_b.BE_EPISODE_TOL_HIGH == 3
    assert r_summary_b.FAULT_TEARDOWN_TOL == 3
    assert r_summary_b.ENQ_LAST_RECORD_DEVICES == ("b2",)
    assert r_summary_b.KICK_SLOWED_RECORD_CASES == ("B-share",)


def test_registered_cbs_values_match_the_workload_file():
    path = os.path.join(SCRIPTS_DIR, "target-verify", "r_data",
                        "wl_both.yaml")
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    cbs = text[text.index("name: cbs_task"):]

    assert re.search(r"period: (\d+)", cbs).group(1) == \
        r_summary_b.B_CBS_PERIOD_US
    assert re.search(r"runtime: (\d+)", cbs).group(1) == \
        r_summary_b.B_CBS_BUDGET_US


# ------------------------------- keys printed by the tools themselves
# The n and o lines below are the format strings of timpani-n/src
# (main.cpp:424, 725-728, 1120-1124, 1150, 1360; replenish_report.cpp:33-53;
# fault_monitor.cpp:100) and timpani-o/src/orchestrator_service.cpp:140-143
# (type=2 is node_control.proto BUDGET_EXCEED), stamped as by r_proc.

WINDOW = (100.0, 160.0)


def n_log_lines(faults, promotions):
    t = 90.0
    lines = [
        "[main] Backup replenisher started: the kick program passed its "
        "probe.",
        "[main] Registered CBS task in BPF: cbs_task tid=822 cpu=31 "
        "budget=2000us period=18000us hash=0xdef",
        "[main] Backup replenisher watches 1 CBS server(s)",
        "[FaultMonitor] Dmiss within limit: task_hash=0xabc dmiss=1/2",
    ]
    lines += ["[main] Fault threshold exceeded! Forwarding fault to "
              "Timpani-O. workload_hash=0x1 task_hash=0xdef dmiss_count=0"
              ] * faults
    lines += ["", "Shutting down...",
              "[main] Backup replenisher stats: running=1 runs=300 kicks=20 "
              f"failed=0 slowed_down=0 wake_late_max_us=40 "
              f"promotions={promotions} refills={promotions} late_avg_us=30 "
              "late_max_us=200 late_le_50us=40 late_le_100us=45 "
              f"late_le_500us={promotions} late_le_1000us={promotions} "
              f"late_le_5000us={promotions} late_gt_5000us=0 final=1"]
    return [f"{t + index * 0.5:.6f} {line}" for index, line in
            enumerate(lines)]


def o_log_lines(faults):
    return [f"{120.0 + index:.6f} [Orchestrator] Fault from t26s2 "
            "task=cbs_task type=2 dmiss_count=0 current_limit=0"
            for index in range(faults)]


def k_text():
    events = kmsg_delta.Events(
        kmsg_delta.STATUS_OK,
        ((kmsg_delta.DESIGN_EVENT, 0),), 0)
    pairs = kmsg_delta.delta_keys(()) + kmsg_delta.event_keys(events, events)
    return kmsg_delta.format_report(pairs)


def sink_from_tool(faults):
    records = [fault_sink.FaultRecord(130.0 + index, "verify_wl_cbs",
                                      "t26s2", "cbs_task", 0, 0)
               for index in range(faults)]
    return fault_sink.format_summary(fault_sink.summarize(records)) + "\n"


def test_b_share_checks_find_every_key_in_the_real_tool_output(tmp_path):
    # Arrange: a healthy B-share run, then the tool files are replaced
    run_dir = make_b_run(tmp_path / "r", "B-share")
    n_lines = n_log_lines(faults=50, promotions=49)
    (run_dir / "n_stats.txt").write_text(timpani_log_stats.format_report(
        "n.log", timpani_log_stats.collect(n_lines),
        timpani_log_stats.window_facts(n_lines, WINDOW)))
    (run_dir / "o_stats.txt").write_text(o_log_stats.format_report(
        "o.log", o_log_stats.collect(o_log_lines(49))))
    (run_dir / "kmsg_stats.txt").write_text(k_text())
    (run_dir / "sink.txt").write_text(sink_from_tool(48))

    # Act
    values = row(summarise(tmp_path), "B-share")

    # Assert
    assert values["missing"] == "none"
    assert has_no_fail(values), checks_of(values)
    assert values["check_tt_dmiss_window"] == "pass"
    assert values["tt_dmiss_within_limit"] == "1"
    assert values["fault_n_minus_o"] == "1"
    assert values["fault_n_minus_sink"] == "2"
    assert values["be_minus_promotions"] == "1"
    assert values["scx_ev_enq_skip_migration_disabled_end"] == "0"
