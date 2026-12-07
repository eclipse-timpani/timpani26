# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Whole-run tests of the start steps and the run loop of the case runner
(scripts/target-verify/r_case_steps.py, runner.md 6.5): a setup failure at
each start step, a process that exits early, tool failures that do not end
the run, and the timeline. Each run uses the fake world of
scripts/tests/r_fakes with one behaviour switched on (FAKE_MODE), and each
is checked for nothing left running, the cgroup removed, result.txt
complete and the exit code.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import sys

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TESTS_DIR, "r_fakes"))

import runs  # noqa: E402  (path set above)
import world as fw  # noqa: E402

import r_case_steps  # noqa: E402
import r_proc  # noqa: E402


def setup_failed(tmp_path, mode, reason, case="R-test"):
    outcome = runs.run(tmp_path, mode, case=case)
    try:
        runs.assert_clean(outcome, "setup_failed", 1)
        assert outcome.result["reason"] == reason
        assert f"step_failed name={reason} " in outcome.text("runner.log")
    finally:
        runs.kill_leftovers(outcome)
    return outcome


def test_setup_fails_with_reason_cgroup_mkdir_when_mkdir_fails(tmp_path):
    outcome = setup_failed(tmp_path, "mkdir_fails", "cgroup_mkdir")
    assert outcome.result["cgroup_removed"] == "n/a"
    assert "clock_pid" not in outcome.result
    assert outcome.result["setup_failed_detail"] == "Permission denied"


def test_setup_fails_with_reason_clock_when_sampler_writes_no_sample(
        tmp_path):
    outcome = setup_failed(tmp_path, "clock_no_sample", "clock")
    assert outcome.result["setup_failed_detail"] == "timeout"
    assert outcome.result["clock_stop_signal"] == "SIGTERM"
    assert "sink_pid" not in outcome.result


def test_setup_fails_with_reason_sink_when_it_never_listens(tmp_path):
    outcome = setup_failed(tmp_path, "sink_never_listens", "sink")
    assert outcome.result["sink_exit_status"] != "running"


def test_setup_fails_with_reason_o_when_timpani_o_never_listens(tmp_path):
    outcome = setup_failed(tmp_path, "o_never_listens", "o")
    assert outcome.result["o_stop_signal"] == "SIGTERM"
    assert "consumer_pid" not in outcome.result


def test_setup_fails_at_once_when_o_prints_failed_to_load_node_configuration(
        tmp_path):
    outcome = setup_failed(tmp_path, "o_bad_config", "o")
    detail = outcome.result["setup_failed_detail"]
    assert detail in ("failure line: Failed to load node configuration",
                      "o exited status=1")
    assert float(outcome.result.get("o_ready_s", "0") or 0) == 0


def test_setup_fails_with_reason_consumer_when_thread_set_is_wrong(tmp_path):
    outcome = setup_failed(tmp_path, "consumer_wrong_threads", "consumer")
    assert outcome.result["setup_failed_detail"] == "timeout"
    assert outcome.result["consumer_stop_signal"] == "SIGINT"


def test_setup_fails_with_reason_consumer_when_bind_failed_line_appears(
        tmp_path):
    outcome = setup_failed(tmp_path, "consumer_bind_fails", "consumer")
    assert outcome.result["setup_failed_detail"] == \
        "failure line: Bind failed on port 30490"


def test_setup_fails_with_reason_producer_when_shm_is_unavailable(tmp_path):
    outcome = setup_failed(tmp_path, "producer_no_shm", "producer")
    assert outcome.result["setup_failed_detail"] == \
        "failure line: unavailable, logging-only fallback"


def test_setup_fails_with_reason_placement_move_when_setaffinity_raises(
        tmp_path):
    outcome = setup_failed(tmp_path, "setaffinity_fails", "placement_move")
    assert "tt_task" in outcome.result["setup_failed_detail"]
    assert "Invalid argument" in outcome.result["setup_failed_detail"]


def test_setup_fails_with_reason_placement_s0_when_rx_thread_is_on_tt_cpu(
        tmp_path):
    outcome = setup_failed(tmp_path, "consumer_rx_on_tt", "placement_S0")
    assert outcome.result["placement_S0_ok"] == "0"
    assert "check S0 ok=0 " in outcome.text("placement.txt")
    assert "consumer_rx allowed=3 expected=2" in outcome.text(
        "placement.txt")
    assert "scx_pid" not in outcome.result


def test_setup_fails_with_reason_scx_when_watch_writes_nothing(tmp_path):
    setup_failed(tmp_path, "scx_no_sample", "scx")


def test_setup_fails_with_reason_n_when_sched_ext_never_enables(tmp_path):
    outcome = setup_failed(tmp_path, "n_no_enable", "n")
    assert outcome.result["setup_failed_detail"] == "timeout"
    assert outcome.result["sched_ext_state_after"] == "disabled"
    assert outcome.result["n_stop_signal"] == "SIGINT"


def test_setup_fails_with_reason_n_when_timpani_n_exits_after_bpf_failure(
        tmp_path):
    outcome = setup_failed(tmp_path, "n_bpf_fails", "n")
    assert outcome.result["setup_failed_detail"] in (
        "failure line: Failed to load BPF programs.", "n exited status=1")
    assert outcome.result["n_exit_status"] == "1"


def test_setup_fails_with_reason_mock_when_mock_exits_1(tmp_path):
    outcome = setup_failed(tmp_path, "mock_fails", "mock")
    assert outcome.result["setup_failed_detail"] == "mock exited status=1"
    assert outcome.result["mock_exit_status"] == "1"


def test_setup_fails_with_reason_table_when_success_0_appears(tmp_path):
    outcome = setup_failed(tmp_path, "table_fails", "table")
    assert outcome.result["setup_failed_detail"] == \
        "failure line: success=0"
    assert "t0_unix" not in outcome.result


def test_setup_fails_with_reason_table_when_task_not_found_line_appears(
        tmp_path):
    outcome = setup_failed(tmp_path, "task_not_found", "table")
    assert outcome.result["setup_failed_detail"] == \
        "failure line: [main] Task not found in /proc: "


def test_table_wait_ignores_success_1_before_cbs_registration(tmp_path):
    # Arrange / Act: the first table holds the TT task only
    outcome = runs.run(tmp_path, "two_tables")

    # Assert
    runs.assert_clean(outcome, "completed", 0)
    applied = [float(line.split()[0]) for line in
               outcome.text("o.log").splitlines() if "TableApplied" in line]
    cbs = [float(line.split()[0]) for line in
           outcome.text("n.log").splitlines() if "Registered CBS" in line]
    assert len(applied) == 2
    assert applied[0] < cbs[0] <= applied[1]
    assert float(outcome.result["t0_unix"]) == applied[1]
    assert outcome.result["registered_tids_ok"] == "1"


def test_exited_early_is_recorded_when_consumer_dies_during_window(
        tmp_path):
    outcome = runs.run(tmp_path, "consumer_dies_in_window")
    runs.assert_clean(outcome, "exited_early", 0)
    values = outcome.result
    assert values["exited_early_proc"] == "consumer"
    assert values["reason"] == "consumer"
    assert values["consumer_exit_status"] == "3"
    assert values["consumer_stop_signal"] == "none"
    assert "exited_early proc=consumer status=3" in outcome.text(
        "runner.log")
    assert values["placement_S3_ok"] == "n/a"


def test_exited_early_result_exits_0(tmp_path):
    outcome = runs.run(tmp_path, "consumer_dies_in_window")
    assert outcome.exit_code == 0
    assert outcome.lines[-1] == "result=exited_early"


def test_clock_sampler_exit_counts_tool_error_and_run_continues(tmp_path):
    outcome = runs.run(tmp_path, "clock_exits_in_window")
    runs.assert_clean(outcome, "completed", 0)
    assert outcome.result["tool_errors"] == "1"
    assert "clock_exited_unix" in outcome.result


def test_env_report_failure_counts_tool_error_and_run_continues(tmp_path):
    outcome = runs.run(tmp_path, "env_fails")
    runs.assert_clean(outcome, "completed", 0)
    values = outcome.result
    for moment in ("before", "running", "end", "after"):
        assert values[f"env_{moment}_exit_status"] == "2"
    assert values["tool_errors"] == "4"
    assert values["kmsg_stats_exit_status"] == "skipped"


def test_statistics_failure_counts_tool_error(tmp_path):
    outcome = runs.run(tmp_path, "app_log_stats_fails")
    runs.assert_clean(outcome, "completed", 0)
    assert outcome.result["app_stats_exit_status"] == "1"
    assert outcome.result["tool_errors"] == "1"


def test_s2_is_at_window_midpoint_for_short_window():
    # Arrange: R-smoke like: window 20 s, S2 offset 60 s, settle 10 s
    plan = r_case_steps.timeline(t0=1000.0, settle_s=10.0, window_s=20,
                                 s2_offset_s=60.0)

    # Assert
    assert plan.window_start == 1010.0
    assert plan.window_end == 1030.0
    assert plan.s2 == 1020.0


def test_s2_is_60_s_after_t0_for_long_window():
    plan = r_case_steps.timeline(t0=1000.0, settle_s=10.0, window_s=120,
                                 s2_offset_s=60.0)
    assert plan.s2 == 1060.0
    assert plan.window_end == 1130.0


def test_r5_window_ends_150_s_after_t0():
    plan = r_case_steps.timeline(t0=0.0, settle_s=10.0, window_s=140,
                                 s2_offset_s=60.0)
    assert plan.window_end == 150.0
    assert plan.s2 == 60.0


def test_irq_files_are_written_with_irq_delta_snapshot_text(tmp_path):
    outcome = runs.run(tmp_path)
    for name in ("irq_start.txt", "irq_end.txt"):
        text = outcome.text(name)
        assert text.startswith("irq_snapshot_version=1\nt_unix=")
        assert "--- /proc/interrupts\n" in text
        assert text.endswith("--- end\n")


def test_irq_file_notes_unreadable_proc_file(tmp_path):
    def prepare(world):
        (world.roots.proc / "interrupts").unlink()

    outcome = runs.run(tmp_path, prepare=prepare)
    runs.assert_clean(outcome, "completed", 0)
    assert "(not available: FileNotFoundError" in outcome.text(
        "irq_start.txt")


def test_recovery_sent_unix_is_parsed_from_stamped_lines():
    lines = ((1.0, "target=127.0.0.1:50052"), (1.1, "sent_unix=12.345"),
             (1.2, "status=0"))
    assert r_case_steps.sent_unix(lines) == 12.345
    assert r_case_steps.sent_unix(((1.0, "status=0"),)) is None


def test_abort_reports_exit_of_the_awaited_process():
    assert r_case_steps.exit_reason("o", 1) == "o exited status=1"
    assert r_proc.parse_stamped("1.000000 x") == (1.0, "x")


def test_short_limits_are_used_by_the_world():
    assert fw.TEST_LIMITS.settle_s < 1
    with pytest.raises(AttributeError):
        fw.TEST_LIMITS.settle_s = 3
