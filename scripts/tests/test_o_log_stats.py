# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/o_log_stats.py.

The lines are the ones timpani-o prints (timpani-o/src): logger lines
"HH:MM:SS.mmm [I] <message>" (tlog.h:79-86) and bare std::cout/std::cerr
lines of the orchestrator service, each with the runner's stamp in front.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import sys

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import o_log_stats as olog  # noqa: E402  (path set above)

ARROW = "→"
TT_LINE = ("1733560003.001000 10:26:43.001 [I]   TT workload "
           f"'fcw_producer_tt' {ARROW} CPU 31 (1 tasks, U_wl=0.1, U_tt=0.1)")
CBS_LINE = ("1733560003.101500 10:26:43.101 [I]   CBS task 'cbs_task' "
            f"{ARROW} CPU 30 (U_s=0.1, residual=0.68)")
FAULT_LINE = ("1733560030.000000 [Orchestrator] Fault from t26s2 "
              "task=cbs_task type=2 dmiss_count=0 current_limit=2")

EXAMPLE_LOG = f"""\
1733560000.200000 10:26:40.200 [I] OrchestratorServer listening on port 50060
1733560002.000000 [Orchestrator] Node connected: t26s2
1733560003.000000 10:26:43.000 [I] Received SchedInfo: fcw_producer_tt with 1 tasks
{TT_LINE}
1733560003.002000 10:26:43.002 [I] Successfully scheduled workload 'fcw_producer_tt' (1 total workload(s), 1 node(s))
1733560003.101000 10:26:43.101 [I]   TT workload 'fcw_producer_tt' {ARROW} CPU 31 (1 tasks, U_wl=0.1, U_tt=0.1)
{CBS_LINE}
1733560003.102000 10:26:43.102 [I] Successfully scheduled workload 'verify_wl_cbs' (2 total workload(s), 1 node(s))
1733560003.600000 10:26:43.600 [I] push_full_table("t26s2") => OK
1733560003.650000 [Orchestrator] TableApplied from t26s2 table=table_v1 success=1
{FAULT_LINE}
1733560030.020000 [Orchestrator] Fault from t26s2 task=cbs_task type=2 dmiss_cou
10:27:10.030 [I] Notifying Pullpiri - Workload: verify_wl_cbs, Node: t26s2, Task: cbs_task, Fault Type: UNKNOWN
"""

EXPECTED_REPORT = """\
tool=o_log_stats
tool_version=4
o_file=o.log
o_lines_total=13
o_unstamped_lines=1
o_malformed_lines=1
o_tt_workloads=1
o_tt_cpu=31
o_tt_cpu_lines=2
o_tt_cpu_distinct=1
o_cbs_tasks=1
o_cbs_cpu=30
o_cbs_cpu_lines=1
o_cbs_cpu_distinct=1
o_node_connected=1
o_node_disconnected=0
o_table_applied_ok=1
o_table_applied_failed=0
o_push_ok=1
o_push_failed=0
o_workloads_scheduled=2
o_workloads_rejected=0
o_reject_param_invalid=0
o_reject_util_exceeded=0
o_reject_no_cpu=0
o_reject_non_harmonic=0
o_reject_other=0
o_faults_received=1
o_faults_received_type_0=0
o_faults_received_type_1=0
o_faults_received_type_2=1
o_faults_received_type_3=0
o_faults_received_type_4=0
o_faults_received_type_other=0
o_dmiss_limit_reached=0
o_fault_queue_full=0
o_fault_forward_failed=0
o_notify_attempts=1
o_notify_type_unknown=1
o_notify_type_dmiss=0
o_notify_type_budget_exceed=0
o_notify_type_watchdog=0
o_notify_type_mit_violation=0
o_notify_type_invalid=0
o_notify_rpc_error=0
o_notify_status_error=0
o_notify_failed=0
o_retry_queued=0
o_retry_queue_size_max=n/a
o_retry_queue_full=0
o_retry_flush_failed=0
o_no_cpu_config_warn=0
o_node_config_failed=0
o_node_config_missing=0
o_recovery_commands=0
o_fault_identity_lines=1
o_fault_identity_ok=0
o_fault_type_1_tasks=none
o_fault_type_1_task_counts=none
o_fault_type_1_node_time_ns_last=n/a
o_fault_type_2_tasks=cbs_task
o_fault_type_2_task_counts=cbs_task:1
o_fault_type_2_node_time_ns_last=n/a
o_fault_type_4_tasks=none
o_fault_type_4_task_counts=none
o_fault_type_4_node_time_ns_last=n/a
"""


def value_of(report, key):
    for line in report.splitlines():
        if line.startswith(key + "="):
            return line[len(key) + 1:]
    raise AssertionError(f"no line for {key} in:\n{report}")


def report_of(lines):
    return olog.format_report("o.log", olog.collect(lines))


def count_of(facts, key):
    return dict(facts.counts)[key]


def tt_line(cpu, workload="fcw_producer_tt", arrow=ARROW):
    return (f"1733560003.001000 10:26:43.001 [I]   TT workload '{workload}' "
            f"{arrow} CPU {cpu} (1 tasks, U_wl=0.1, U_tt=0.1)")


def test_collect_returns_tt_cpu_31_when_tt_line_is_logger_formatted():
    facts = olog.collect([TT_LINE])

    assert facts.tt == (olog.Placement("fcw_producer_tt", 31),)


def test_collect_returns_cbs_cpu_30_when_cbs_line_is_logger_formatted():
    facts = olog.collect([CBS_LINE])

    assert facts.cbs == (olog.Placement("cbs_task", 30),)


def test_collect_returns_last_tt_cpu_when_tt_line_repeats():
    report = report_of([tt_line(31), tt_line(30)])

    assert value_of(report, "o_tt_cpu") == "30"
    assert value_of(report, "o_tt_cpu_lines") == "2"


def test_report_prints_tt_cpu_distinct_2_when_tt_cpu_changes():
    report = report_of([tt_line(31), tt_line(30), tt_line(31)])

    assert value_of(report, "o_tt_cpu_distinct") == "2"


def test_report_prints_tt_cpu_na_when_two_tt_workloads_are_placed():
    report = report_of([tt_line(31), tt_line(31, workload="other_tt")])

    assert value_of(report, "o_tt_workloads") == "2"
    assert value_of(report, "o_tt_cpu") == "n/a"


def test_report_prints_cbs_cpu_na_when_no_cbs_line():
    report = report_of([TT_LINE])

    assert value_of(report, "o_cbs_tasks") == "0"
    assert value_of(report, "o_cbs_cpu") == "n/a"
    assert value_of(report, "o_cbs_cpu_distinct") == "0"


def test_collect_matches_tt_line_when_arrow_is_replacement_character():
    facts = olog.collect([tt_line(3, arrow="��")])

    assert facts.tt == (olog.Placement("fcw_producer_tt", 3),)


def test_collect_ignores_line_when_it_is_does_not_fit_debug_line():
    line = ("1733560003.000500 10:26:43.000 [D] TT workload 'fcw_producer_tt'"
            " does not fit CPU 31: U_tt would exceed bound")

    facts = olog.collect([line])

    assert facts.tt == () and facts.malformed == 0


def test_collect_matches_pinned_tt_line_when_line_says_pinned():
    line = ("1733560003.001000 10:26:43.001 [I]   TT workload 'pinned_tt' "
            f"{ARROW} CPU 2 (pinned, 1 tasks, U_tt=0.1)")

    facts = olog.collect([line])

    assert facts.tt == (olog.Placement("pinned_tt", 2),)


def test_collect_ignores_line_when_it_is_pinned_unavailable_cpu_error():
    line = ("1733560003.001000 10:26:43.001 [E] Pinned TT workload 'wl' uses"
            " unavailable CPU 7")

    facts = olog.collect([line])

    assert facts.tt == () and facts.malformed == 0


def test_collect_counts_table_applied_failed_when_success_is_0():
    facts = olog.collect([
        "1733560003.650000 [Orchestrator] TableApplied from t26s2 "
        "table=table_v1 success=0"])

    assert count_of(facts, "o_table_applied_failed") == 1
    assert count_of(facts, "o_table_applied_ok") == 0


def test_collect_counts_fault_type_2_when_fault_line_is_complete():
    facts = olog.collect([FAULT_LINE])

    assert count_of(facts, "o_faults_received") == 1
    assert count_of(facts, "o_faults_received_type_2") == 1


def test_collect_counts_fault_type_other_when_type_is_7():
    facts = olog.collect([FAULT_LINE.replace("type=2", "type=7")])

    assert count_of(facts, "o_faults_received_type_other") == 1


def test_collect_counts_malformed_when_fault_line_is_cut():
    facts = olog.collect([
        "1733560030.020000 [Orchestrator] Fault from t26s2 task=cbs_task "
        "type=2 dmiss_cou"])

    assert facts.malformed == 1
    assert count_of(facts, "o_faults_received") == 0


def test_collect_counts_notify_failed_when_rpc_error_and_status_error_lines_exist():
    lines = [
        "1733560031.000000 10:27:11.000 [E] NotifyFault failed: 14: "
        "failed to connect to all addresses",
        "1733560032.000000 10:27:12.000 [E] NotifyFault: Pullpiri returned "
        "error: 1",
    ]

    report = report_of(lines)

    assert value_of(report, "o_notify_rpc_error") == "1"
    assert value_of(report, "o_notify_status_error") == "1"
    assert value_of(report, "o_notify_failed") == "2"


def test_report_prints_retry_queue_size_max_when_retry_lines_exist():
    lines = [
        "1733560031.000000 10:27:11.000 [W] Fault queued for retry. "
        "queue_size=1",
        "1733560032.000000 10:27:12.000 [W] Fault queued for retry. "
        "queue_size=3",
        "1733560033.000000 10:27:13.000 [W] Fault queued for retry. "
        "queue_size=2",
    ]

    report = report_of(lines)

    assert value_of(report, "o_retry_queued") == "3"
    assert value_of(report, "o_retry_queue_size_max") == "3"


def test_collect_does_not_count_push_when_line_is_retry_scheduled_warning():
    line = ('1733560004.000000 10:26:44.000 [W] push_full_table("t26s2") '
            "retry scheduled in 500 ms (attempt 1)")

    facts = olog.collect([line])

    assert count_of(facts, "o_push_failed") == 0 and facts.malformed == 0


def test_collect_matches_line_when_line_has_no_stamp():
    facts = olog.collect(["[Orchestrator] Node connected: t26s2"])

    assert facts.unstamped == 1
    assert count_of(facts, "o_node_connected") == 1


def test_report_matches_worked_example_when_given_example_log(
        tmp_path, capsys):
    path = tmp_path / "o.log"
    path.write_text(EXAMPLE_LOG, encoding="utf-8")

    code = olog.main([str(path)])

    captured = capsys.readouterr()
    assert (code, captured.err) == (0, "")
    assert captured.out == EXPECTED_REPORT


def test_main_returns_1_when_log_is_missing(tmp_path, capsys):
    code = olog.main([str(tmp_path / "o.log")])

    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == "" and captured.err.startswith("error: ")


def test_main_returns_0_with_zero_counts_when_log_is_empty(tmp_path, capsys):
    path = tmp_path / "o.log"
    path.write_text("", encoding="utf-8")

    code = olog.main([str(path)])

    out = capsys.readouterr().out
    assert code == 0
    assert value_of(out, "o_lines_total") == "0"
    assert value_of(out, "o_notify_failed") == "0"
    assert value_of(out, "o_tt_cpu") == "n/a"


def test_main_returns_2_when_two_logs_are_given(tmp_path, capsys):
    assert olog.main(["a.log", "b.log"]) == 2
    capsys.readouterr()


# ------------------------------------------- fault lines of 1678138 on

NEW_FAULT_LINE = ("1733560030.000000 [Orchestrator] Fault from t26s2 "
                  "task=cbs_task type=4 count=3 dmiss_count=0 "
                  "current_limit=0")


def test_collect_counts_a_fault_line_with_count_as_type_4():
    # Arrange
    lines = [NEW_FAULT_LINE]

    # Act
    facts = olog.collect(lines)

    # Assert
    assert count_of(facts, "o_faults_received") == 1
    assert count_of(facts, "o_faults_received_type_4") == 1
    assert facts.malformed == 0


def test_collect_counts_a_notify_line_with_a_new_type_and_count():
    line = ("10:27:10.030 [I] Notifying Pullpiri - Workload: verify_wl_cbs, "
            "Node: t26s2, Task: cbs_task, Fault Type: MIT_VIOLATION, "
            "Count: 3")

    facts = olog.collect([line])

    assert count_of(facts, "o_notify_attempts") == 1
    assert count_of(facts, "o_notify_type_mit_violation") == 1
    assert facts.malformed == 0


@pytest.mark.parametrize("name, key", [
    ("BUDGET_EXCEED", "o_notify_type_budget_exceed"),
    ("WATCHDOG", "o_notify_type_watchdog"),
    ("DMISS", "o_notify_type_dmiss")])
def test_collect_counts_every_notify_type_name_with_count(name, key):
    line = ("Notifying Pullpiri - Workload: w, Node: t26s2, Task: t, "
            f"Fault Type: {name}, Count: 1")

    assert count_of(olog.collect([line]), key) == 1
