# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Tests for scripts/target-verify/r_summary.py (runner.md 9): one row per
run with check_<name>=pass|fail|record, the R6 reading lines, the R6-0
lines and the summary line. Run directories are written under tmp_path
with the key=value files of the other tools.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import sys

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import r_summary  # noqa: E402  (path set above)

GOOD_RESULT = {"result": "completed", "placement_S0_ok": "1",
               "placement_S1_ok": "1", "placement_S2_ok": "1",
               "placement_S3_ok": "1", "registered_tids_ok": "1",
               "tt_task_migrations_delta": "0", "tt_task_last_cpu_ok": "1",
               "scx_changes_before_stop": "0", "scx_enabled_until_stop": "1",
               "cbs_task_migrations_delta": "2",
               "foreign_run_ms_S1_S3": "10.000"}
GOOD_N = {"bpf_load_failed": "0", "replenisher_probe_failed": "0",
          "replenisher_start_failed": "0", "replenisher_not_running": "0",
          "replenisher_fifo_not_applied": "0", "cbs_cpu_not_isolated": "0",
          "cbs_entries_rejected": "0", "replenisher_started": "1",
          "stats_running": "1", "replenisher_watches_last": "1",
          "kick_runs_failed_last": "-", "slowed_down_last": "-",
          "faults_forwarded": "5", "faults_forwarded_without_dmiss": "3",
          "stats_refills": "10", "stats_kicks": "4",
          "late_within_100us_pct": "99.00",
          "late_within_1000us_pct": "100.00", "stats_late_max_us": "80",
          "stats_wake_late_max_us": "60"}
GOOD_O = {"o_notify_failed": "0", "o_retry_queued": "0"}
GOOD_K = {"kmsg_new_stall": "0", "kmsg_new_lines": "2"}
GOOD_A = {"processed_duplicates": "0", "processed_out_of_order": "0",
          "processed_skipped": "0", "c_frames_in_window": "120",
          "published_not_processed": "900", "backlog_at_window_end": "880"}
SINK = "fault_sink_version=1\nsummary faults=5 type_UNKNOWN=0 type_DMISS=5 " \
       "type_other=0 first_t=1 last_t=2\n"
TT_KEYS = {"tt_short": "6", "tt_long": "6", "tt_pairs_long_short": "5",
           "tt_pairs_short_long": "0", "tt_short_unpaired": "1",
           "tt_short_unpaired_offset_step": "1", "tt_gap": "0",
           "tt_missing": "0", "offset_step_near_short": "1",
           "result": "ok"}


def cbs_keys(tt=0.8, wakelat=0.1):
    return {"cbs_short": "20", "cbs_short_paired": "20", "rows_k_0": "0",
            "rows_k_gt_1": "0", "dominant_tt_share": str(tt),
            "dominant_wakelat_share": str(wakelat),
            "dominant_oncpu_share": "0.05", "dominant_offcpu_share": "0.0",
            "dominant_gap_share": "0.05", "dominant_none_share": "0.0",
            "tt_split_share": "0.3", "result": "ok"}


def kv(values):
    return "".join(f"{k}={v}\n" for k, v in values.items())


def make_run(runs, name, result=None, n=None, o=None, a=None, k=None,
             i=None, g=None, tt=None, cbs=None, sink=SINK, case=None):
    run_dir = runs / name
    run_dir.mkdir(parents=True)
    files = {"result.txt": {**GOOD_RESULT, **(result or {})},
             "n_stats.txt": {**GOOD_N, **(n or {})},
             "o_stats.txt": {**GOOD_O, **(o or {})},
             "kmsg_stats.txt": {**GOOD_K, **(k or {})},
             "app_stats.txt": {**GOOD_A, **(a or {})}}
    for file_name, values in files.items():
        (run_dir / file_name).write_text(kv(values))
    if sink is not None:
        (run_dir / "sink.txt").write_text(sink)
    if i is not None:
        (run_dir / "irq_stats.txt").write_text(kv(i))
    if g is not None:
        (run_dir / "gp_stats.txt").write_text(g)
    if tt is not None:
        (run_dir / "gpev_tt.txt").write_text(kv(tt))
    if cbs is not None:
        (run_dir / "gpev_cbs.txt").write_text(kv(cbs))
    return run_dir


def summarise(tmp_path, device="b1"):
    runs = tmp_path / "r"
    runs.mkdir(exist_ok=True)
    return r_summary.summary_lines(device, runs, tmp_path / "r6_0")


def row(lines, run):
    found = [line for line in lines if line.startswith(f"run={run} ")]
    assert len(found) == 1, lines
    return dict(part.split("=", 1) for part in found[0].split())


def test_summary_prints_one_row_per_run_in_series_order(tmp_path):
    runs = tmp_path / "r"
    for name in ("b1_72c5fde_B-lone-on_1", "b1_72c5fde_B-share_1",
                 "b1_72c5fde_B-smoke_1", "b1_72c5fde_B-norm-on_1",
                 "b1_72c5fde_R-zz_1"):
        make_run(runs, name)
    lines = summarise(tmp_path)
    names = [line.split()[0][4:] for line in lines if line.startswith("run=")]
    assert names == ["b1_72c5fde_B-smoke_1", "b1_72c5fde_B-share_1",
                     "b1_72c5fde_B-norm-on_1", "b1_72c5fde_B-lone-on_1",
                     "b1_72c5fde_R-zz_1"]


def test_summary_ignores_run_directories_of_another_commit(tmp_path):
    # Bundle B runs (ac9ba39) left in the same runs directory are not rows.
    runs = tmp_path / "r"
    make_run(runs, "b1_72c5fde_B-smoke_1")
    make_run(runs, "b1_ac9ba39_B-smoke_1")
    lines = summarise(tmp_path)
    assert [line.split()[0] for line in lines if line.startswith("run=")] \
        == ["run=b1_72c5fde_B-smoke_1"]
    assert lines[-1].startswith("summary runs=1 ")


def test_summary_ignores_directories_of_other_devices(tmp_path):
    runs = tmp_path / "r"
    make_run(runs, "b1_72c5fde_R1-a_1")
    make_run(runs, "b2_72c5fde_R1-a_1")
    (runs / "b1_72c5fde_R1-a_1.console.txt").write_text("x\n")
    lines = summarise(tmp_path)
    assert [line for line in lines if line.startswith("run=")] == \
        [line for line in lines if "run=b1_" in line]
    assert lines[-1].startswith("summary runs=1 ")


def test_good_r1a_run_passes_every_check(tmp_path):
    make_run(tmp_path / "r", "b1_72c5fde_R1-a_1")
    values = row(summarise(tmp_path), "b1_72c5fde_R1-a_1")
    checks = {k: v for k, v in values.items() if k.startswith("check_")}
    assert set(checks.values()) == {"pass"}, checks
    assert values["missing"] == "none"
    assert values["case"] == "R1-a" and values["rep"] == "1"
    assert "check_throttle" not in values
    assert values["faults_forwarded"] == "5"
    assert values["cbs_task_migrations_delta"] == "2"


def test_check_result_fails_for_exited_early(tmp_path):
    make_run(tmp_path / "r", "b1_72c5fde_R1-a_1",
             result={"result": "exited_early"})
    assert row(summarise(tmp_path), "b1_72c5fde_R1-a_1")[
        "check_result"] == "fail"


def test_check_placement_fails_when_one_snapshot_is_0(tmp_path):
    make_run(tmp_path / "r", "b1_72c5fde_R1-a_1",
             result={"placement_S2_ok": "0"})
    assert row(summarise(tmp_path), "b1_72c5fde_R1-a_1")[
        "check_placement"] == "fail"


def test_check_with_missing_key_fails_and_lists_key_in_missing(tmp_path):
    run_dir = make_run(tmp_path / "r", "b1_72c5fde_R1-a_1",
                       result={"registered_tids_ok": "n/a"})
    (run_dir / "o_stats.txt").unlink()
    values = row(summarise(tmp_path), "b1_72c5fde_R1-a_1")
    assert values["check_registered_tids"] == "fail"
    assert values["check_o_notify_failed"] == "fail"
    assert values["missing"] == "registered_tids_ok,o_notify_failed"
    assert values["o_retry_queued"] == "n/a"


def test_check_tt_migrations_is_record_when_value_is_na(tmp_path):
    make_run(tmp_path / "r", "b1_72c5fde_R1-a_1",
             result={"tt_task_migrations_delta": "n/a"})
    values = row(summarise(tmp_path), "b1_72c5fde_R1-a_1")
    assert values["check_tt_migrations"] == "record"
    assert values["missing"] == "none"


def test_check_tt_migrations_fails_for_a_migration(tmp_path):
    make_run(tmp_path / "r", "b1_72c5fde_R1-a_1",
             result={"tt_task_migrations_delta": "1"})
    assert row(summarise(tmp_path), "b1_72c5fde_R1-a_1")[
        "check_tt_migrations"] == "fail"


def test_check_n_replenisher_expects_zero_watches_for_r6t(tmp_path):
    make_run(tmp_path / "r", "b1_72c5fde_R6-T_1",
             n={"replenisher_watches_last": "0"},
             g="cpu tt_task C3=6000\n", tt=TT_KEYS)
    make_run(tmp_path / "r", "b1_72c5fde_R6-D_1",
             n={"replenisher_watches_last": "0"},
             g="cpu tt_task C3=6000\n", tt=TT_KEYS, cbs=cbs_keys())
    lines = summarise(tmp_path)
    assert row(lines, "b1_72c5fde_R6-T_1")["check_n_replenisher"] == "pass"
    assert row(lines, "b1_72c5fde_R6-D_1")["check_n_replenisher"] == "fail"


def test_check_n_kick_slowed_fails_when_a_failure_was_logged(tmp_path):
    make_run(tmp_path / "r", "b1_72c5fde_R1-a_1",
             n={"kick_runs_failed_last": "3"})
    assert row(summarise(tmp_path), "b1_72c5fde_R1-a_1")[
        "check_n_kick_slowed"] == "fail"


def test_check_no_promote_stats_fails_when_key_is_present(tmp_path):
    make_run(tmp_path / "r", "b1_72c5fde_R1-a_1",
             n={"stats_promote_stats": "unreadable"})
    assert row(summarise(tmp_path), "b1_72c5fde_R1-a_1")[
        "check_no_promote_stats"] == "fail"


def test_check_sink_faults_compares_sink_summary_with_faults_forwarded(
        tmp_path):
    make_run(tmp_path / "r", "b1_72c5fde_R1-a_1")
    make_run(tmp_path / "r", "b1_72c5fde_R1-a_2",
             n={"faults_forwarded": "6"})
    make_run(tmp_path / "r", "b1_72c5fde_R1-b_1",
             sink="fault_sink_version=1\n")
    lines = summarise(tmp_path)
    assert row(lines, "b1_72c5fde_R1-a_1")["check_sink_faults"] == "pass"
    assert row(lines, "b1_72c5fde_R1-a_2")["check_sink_faults"] == "fail"
    values = row(lines, "b1_72c5fde_R1-b_1")
    assert values["check_sink_faults"] == "fail"
    assert "sink_faults" in values["missing"]


def test_check_kmsg_stall_and_scx_stable_are_record_for_r5(tmp_path):
    make_run(tmp_path / "r", "b1_72c5fde_R5_1",
             result={"scx_changes_before_stop": "1", "stop_sent_unix": "5.0",
                     "scx_disabled_after_stop_s": "0.5",
                     "timpani_n_exited_after_stop": "1"},
             k={"kmsg_new_stall": "1", "kmsg_after_disable_reason": "none"})
    values = row(summarise(tmp_path), "b1_72c5fde_R5_1")
    assert values["check_kmsg_stall"] == "record"
    assert values["check_scx_stable"] == "record"
    assert values["kmsg_new_stall"] == "1"
    assert values["scx_disabled_after_stop_s"] == "0.5"
    assert values["kmsg_after_disable_reason"] == "none"


def test_check_throttle_only_for_r1b_and_r2b(tmp_path):
    make_run(tmp_path / "r", "b1_72c5fde_R1-b_1",
             n={"stats_kicks": "0"})
    make_run(tmp_path / "r", "b1_72c5fde_R2-a_1")
    lines = summarise(tmp_path)
    values = row(lines, "b1_72c5fde_R1-b_1")
    assert values["check_throttle"] == "fail"
    assert values["late_within_100us_pct"] == "99.00"
    assert "check_throttle" not in row(lines, "b1_72c5fde_R2-a_1")


def test_r2b_uses_c1_criteria_not_published_not_processed(tmp_path):
    make_run(tmp_path / "r", "b1_72c5fde_R2-b_1")
    make_run(tmp_path / "r", "b1_72c5fde_R2-b_2",
             a={"processed_skipped": "2"})
    lines = summarise(tmp_path)
    good = row(lines, "b1_72c5fde_R2-b_1")
    for name in ("processed_duplicates", "processed_out_of_order",
                 "processed_skipped", "c_frames_in_window", "throttle"):
        assert good[f"check_{name}"] == "pass"
    assert good["published_not_processed"] == "900"
    assert "check_published_not_processed" not in good
    assert row(lines, "b1_72c5fde_R2-b_2")["check_processed_skipped"] == \
        "fail"


def test_r2a_records_backlog_keys(tmp_path):
    make_run(tmp_path / "r", "b1_72c5fde_R2-a_1")
    values = row(summarise(tmp_path), "b1_72c5fde_R2-a_1")
    assert values["backlog_at_window_end"] == "880"
    assert values["c_done_spacing_ms_p99"] == "n/a"
    assert "check_processed_skipped" not in values


def test_r3_checks_scx_enabled_until_stop_and_records_events(tmp_path):
    make_run(tmp_path / "r", "b1_72c5fde_R3_1",
             result={"scx_enabled_until_stop": "0"},
             k={"scx_ev_enq_skip_migration_disabled_end": "7"})
    values = row(summarise(tmp_path), "b1_72c5fde_R3_1")
    assert values["check_scx_enabled_until_stop"] == "fail"
    assert values["scx_ev_enq_skip_migration_disabled_end"] == "7"
    assert values["scx_ev_enq_skip_migration_disabled_running"] == "n/a"


def test_check_gpdata_tt_cpu_fails_when_tt_ran_on_two_cpus(tmp_path):
    make_run(tmp_path / "r", "b1_72c5fde_R6-D_1",
             g="file=t26s2.gpdata\ncpu tt_task C3=6000 C2=1\n"
               "cpu cbs_task C2=10\n", tt=TT_KEYS, cbs=cbs_keys())
    make_run(tmp_path / "r", "b1_72c5fde_R6-D_2",
             g="cpu tt_task C3=6000\n", tt=TT_KEYS, cbs=cbs_keys())
    lines = summarise(tmp_path)
    assert row(lines, "b1_72c5fde_R6-D_1")["check_gpdata_tt_cpu"] == "fail"
    assert row(lines, "b1_72c5fde_R6-D_2")["check_gpdata_tt_cpu"] == "pass"


def test_parse_gp_cpu_line():
    assert r_summary.parse_cpu_line("cpu tt_task C31=6000 C30=2") == (
        "tt_task", {31: 6000, 30: 2})
    assert r_summary.parse_cpu_line("cpu tt_task (no lines)") == (
        "tt_task", {})
    assert r_summary.parse_cpu_line("spacing tt_task count=1") is None


IRQ_OK = {"irq_cpu30_without_local_timer": "100",
          "irq_cpu31_without_local_timer": "20"}


def test_check_r6x_clean_fails_when_foreign_run_time_is_too_high(tmp_path):
    runs = tmp_path / "r"
    make_run(runs, "a_72c5fde_R6-X_1", i=IRQ_OK,
             g="cpu tt_task C31=6000\n", tt=TT_KEYS, cbs=cbs_keys())
    make_run(runs, "a_72c5fde_R6-X_2", i=IRQ_OK,
             result={"foreign_run_ms_S1_S3": "120.001"},
             g="cpu tt_task C31=6000\n", tt=TT_KEYS, cbs=cbs_keys())
    make_run(runs, "a_72c5fde_R6-X_3",
             i={**IRQ_OK, "irq_cpu30_without_local_timer": "121"},
             g="cpu tt_task C31=6000\n", tt=TT_KEYS, cbs=cbs_keys())
    lines = summarise(tmp_path, "a")
    assert row(lines, "a_72c5fde_R6-X_1")["check_r6x_clean"] == "pass"
    assert row(lines, "a_72c5fde_R6-X_2")["check_r6x_clean"] == "fail"
    assert row(lines, "a_72c5fde_R6-X_3")["check_r6x_clean"] == "fail"
    assert lines[-1].endswith("not_counted=2")


def r6d(runs, rep, tt_share, **extra):
    make_run(runs, f"b1_72c5fde_R6-D_{rep}", g="cpu tt_task C3=6000\n",
             tt=TT_KEYS, cbs=cbs_keys(tt=tt_share), **extra)


def r6_line(lines, case):
    found = [line for line in lines if line.startswith(f"r6 case={case} ")]
    assert len(found) == 1, lines
    return dict(part.split("=", 1) for part in found[0].split()[1:])


def test_r6_line_reports_dominant_term_when_share_reaches_0_7_in_every_run(
        tmp_path):
    for rep, share in ((1, 0.7), (2, 0.9), (3, 0.75)):
        r6d(tmp_path / "r", rep, share)
    values = r6_line(summarise(tmp_path), "R6-D")
    assert values["runs"] == "3" and values["counted"] == "3"
    assert values["dominant"] == "tt"
    assert values["share_min_tt"] == "0.700"
    assert values["share_min_wakelat"] == "0.100"


def test_r6_line_reports_none_when_one_repetition_is_below_0_7(tmp_path):
    for rep, share in ((1, 0.9), (2, 0.69), (3, 0.9)):
        r6d(tmp_path / "r", rep, share)
    assert r6_line(summarise(tmp_path), "R6-D")["dominant"] == "none"


def test_r6_line_excludes_runs_that_did_not_complete(tmp_path):
    r6d(tmp_path / "r", 1, 0.9)
    r6d(tmp_path / "r", 2, 0.1, result={"result": "exited_early"})
    values = r6_line(summarise(tmp_path), "R6-D")
    assert values["counted"] == "1"
    assert values["dominant"] == "tt"


def test_r6_line_excludes_unclean_r6x_runs(tmp_path):
    runs = tmp_path / "r"
    make_run(runs, "a_72c5fde_R6-X_1", i=IRQ_OK,
             g="cpu tt_task C31=6000\n", tt=TT_KEYS, cbs=cbs_keys(tt=0.9))
    make_run(runs, "a_72c5fde_R6-X_2",
             i={**IRQ_OK, "irq_cpu31_without_local_timer": "500"},
             g="cpu tt_task C31=6000\n", tt=TT_KEYS, cbs=cbs_keys(tt=0.1))
    values = r6_line(summarise(tmp_path, "a"), "R6-X")
    assert values["runs"] == "2" and values["counted"] == "1"
    assert values["dominant"] == "tt"


def test_r6_line_is_na_for_r6t(tmp_path):
    make_run(tmp_path / "r", "b1_72c5fde_R6-T_1",
             n={"replenisher_watches_last": "0"},
             g="cpu tt_task C3=6000\n", tt=TT_KEYS)
    values = r6_line(summarise(tmp_path), "R6-T")
    assert values["dominant"] == "n/a"
    assert values["share_min_tt"] == "n/a"


def test_r6tt_line_sums_late_release_clock_and_unexplained_over_counted_runs(
        tmp_path):
    r6d(tmp_path / "r", 1, 0.9)
    make_run(tmp_path / "r", "b1_72c5fde_R6-D_2", g="cpu tt_task C3=6000\n",
             tt={**TT_KEYS, "tt_short_unpaired": "3",
                 "tt_short_unpaired_offset_step": "1"},
             cbs=cbs_keys(tt=0.9))
    found = [line for line in summarise(tmp_path)
             if line.startswith("r6tt case=R6-D ")]
    values = dict(part.split("=", 1) for part in found[0].split()[1:])
    assert values == {"case": "R6-D", "counted": "2", "tt_short": "12",
                      "late_release": "10", "short_long": "0", "clock": "2",
                      "unexplained": "2", "tt_gap": "0", "tt_missing": "0"}


@pytest.fixture
def with_r6_0(monkeypatch):
    """R6-0 switched back on (bundle B C7 keeps its code and tests)."""
    monkeypatch.setattr(r_summary, "RUN_R6_0", True)


def test_summary_has_no_r6_0_lines_by_default(tmp_path, capsys):
    # Arrange
    (tmp_path / "r").mkdir()

    # Act
    code = r_summary.main(["--device", "b1", "--runs-dir",
                           str(tmp_path / "r"), "--r6-0-dir",
                           str(tmp_path / "none")])

    # Assert
    out = capsys.readouterr().out.splitlines()
    assert code == 0
    assert not [line for line in out if line.startswith("r6_0")]
    assert out == ["summary runs=0 all_pass=0 with_fail=0 not_counted=0"]


def test_r6_0_lines_read_every_output_file_and_pool_per_set_and_mode(
        tmp_path, with_r6_0):
    r6_0 = tmp_path / "r6_0"
    r6_0.mkdir()
    (r6_0 / "b1-s9-tt_s9-r1-base_tt.txt").write_text(kv(TT_KEYS))
    (r6_0 / "b1-s9-both_s9-r1-base_cbs.txt").write_text(kv(cbs_keys(0.8)))
    (r6_0 / "b1-s9-both_s9-r1-verify_cbs.txt").write_text(kv(cbs_keys(0.75)))
    (r6_0 / "b1-s9-both_s9-r2-base_cbs.txt").write_text("result=error\n")
    (r6_0 / "r6_0_errors.log").write_text("boom\n")
    lines = summarise(tmp_path)
    files = [line for line in lines if line.startswith("r6_0 file=")]
    assert len(files) == 4
    assert files[0].startswith("r6_0 file=b1-s9-both_s9-r1-base_cbs.txt "
                               "result=ok cbs_short=20")
    pools = [line for line in lines if line.startswith("r6_0_pool ")]
    assert pools[0] == ("r6_0_pool set=b1-s9-both mode=cbs files=3 ok=2 "
                        "dominant=tt share_min_tt=0.750 "
                        "share_min_wakelat=0.100 share_min_oncpu=0.050 "
                        "share_min_offcpu=0.000 share_min_gap=0.050")
    assert pools[1] == "r6_0_pool set=b1-s9-tt mode=tt files=1 ok=1"


def test_r6_0_missing_directory_gives_one_line_and_exit_0(tmp_path, capsys,
                                                          with_r6_0):
    (tmp_path / "r").mkdir()
    code = r_summary.main(["--device", "b1", "--runs-dir",
                           str(tmp_path / "r"), "--r6-0-dir",
                           str(tmp_path / "none")])
    out = capsys.readouterr().out.splitlines()
    assert code == 0
    assert "r6_0 dir=missing" in out
    assert out[-1] == ("summary runs=0 all_pass=0 with_fail=0 "
                       "not_counted=0")


def test_summary_line_counts_runs_with_and_without_fail(tmp_path):
    make_run(tmp_path / "r", "b1_72c5fde_R1-a_1")
    make_run(tmp_path / "r", "b1_72c5fde_R1-a_2",
             result={"result": "setup_failed"})
    assert summarise(tmp_path)[-1] == ("summary runs=2 all_pass=1 "
                                       "with_fail=1 not_counted=0")


def test_exit_1_when_runs_dir_is_unreadable(tmp_path, capsys):
    code = r_summary.main(["--device", "b1", "--runs-dir",
                           str(tmp_path / "missing")])
    assert code == 1
    assert "error:" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [[], ["--device", "zz"],
                                  ["--device", "b1", "--bad"]])
def test_exit_2_on_usage_error(argv, capsys):
    assert r_summary.main(argv) == 2


def test_values_with_spaces_do_not_break_the_row(tmp_path):
    make_run(tmp_path / "r", "b1_72c5fde_R5_1",
             k={"kmsg_after_disable_reason": "runnable task stall"})
    values = row(summarise(tmp_path), "b1_72c5fde_R5_1")
    assert values["kmsg_after_disable_reason"] == "runnable_task_stall"
