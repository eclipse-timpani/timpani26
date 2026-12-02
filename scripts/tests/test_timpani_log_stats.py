# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/timpani_log_stats.py.

The sample lines are the ones timpani-n prints (timpani-n/src). The stats
line is the text that timpani-n/tests/test_replenish_report.cpp pins.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import sys

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import timpani_log_stats as stats  # noqa: E402  (path set above)

STATS_LINE = (
    "[main] Backup replenisher stats: running=1 runs=120 kicks=100 failed=2 "
    "slowed_down=1 wake_late_max_us=45 promotions=110 refills=100 "
    "late_avg_us=30 late_max_us=1200 late_le_50us=90 late_le_100us=95 "
    "late_le_500us=98 late_le_1000us=99 late_le_5000us=100 late_gt_5000us=0")
UNREADABLE_STATS_LINE = (
    "[main] Backup replenisher stats: running=1 runs=120 kicks=100 failed=2 "
    "slowed_down=1 wake_late_max_us=45 promote_stats=unreadable")

NORMAL_LOG = [
    "[BpfLoader] Injecting isolated_cpu_mask=0xc banking_enabled=0 into BPF"
    " .rodata",
    "[main] Backup replenisher started: the kick program passed its probe.",
    "[main] Received table: 1 hyperperiod=20000us partitions=2",
    "[main] Registered task in BPF: tt_task tid=811 type=TT hash=0xabc",
    "[main] Registered CBS task in BPF: cbs_task tid=822 cpu=2 "
    "budget=2000us period=20000us hash=0xdef",
    "[main] Backup replenisher watches 1 CBS server(s)",
    "[main] Fault threshold exceeded! Forwarding fault to Timpani-O. "
    "workload_hash=0x1 task_hash=0xdef dmiss_count=0",
    "[main] Fault threshold exceeded! Forwarding fault to Timpani-O. "
    "workload_hash=0x1 task_hash=0xabc dmiss_count=3",
    STATS_LINE,
    "",
    "Shutting down...",
    STATS_LINE.replace("runs=120", "runs=130") + " final=1",
]


def value_of(report: str, key: str) -> str:
    for line in report.splitlines():
        if line.startswith(key + "="):
            return line[len(key) + 1:]
    raise AssertionError(f"no line for {key} in:\n{report}")


def report_of(lines) -> str:
    return stats.format_report("run.log", stats.collect(lines))


# ------------------------------------------------------------ counted lines

def test_normal_run_counts_registrations_and_start():
    report = report_of(NORMAL_LOG)

    assert value_of(report, "lines_total") == str(len(NORMAL_LOG))
    assert value_of(report, "bpf_isolated_mask") == "0xc"
    assert value_of(report, "bpf_banking_enabled") == "0"
    assert value_of(report, "replenisher_started") == "1"
    assert value_of(report, "tables_received") == "1"
    assert value_of(report, "tt_tasks_registered") == "1"
    assert value_of(report, "cbs_tasks_registered") == "1"
    assert value_of(report, "replenisher_watches_last") == "1"
    assert value_of(report, "shutdown_seen") == "1"


def test_normal_run_reports_no_failure():
    report = report_of(NORMAL_LOG)

    for key in ("bpf_load_failed", "replenisher_probe_failed",
                "replenisher_start_failed", "replenisher_not_running",
                "replenisher_fifo_not_applied", "cbs_cpu_not_isolated",
                "cbs_entries_rejected", "recovery_evictions"):
        assert value_of(report, key) == "0", key
    assert value_of(report, "kick_runs_failed_last") == "-"
    assert value_of(report, "slowed_down_last") == "-"


def test_tt_registration_line_is_not_counted_as_cbs():
    report = report_of(NORMAL_LOG[3:4])

    assert value_of(report, "tt_tasks_registered") == "1"
    assert value_of(report, "cbs_tasks_registered") == "0"


def test_cbs_task_line_gives_cpu_budget_and_period():
    report = report_of(NORMAL_LOG)

    assert ("cbs_task cbs_task cpu=2 budget_us=2000 period_us=20000\n"
            in report)


def test_same_cbs_task_registered_twice_is_listed_once_but_counted_twice():
    report = report_of([NORMAL_LOG[4], NORMAL_LOG[4]])

    assert value_of(report, "cbs_tasks_registered") == "2"
    assert report.count("cbs_task cbs_task cpu=2") == 1


@pytest.mark.parametrize("line, key", [
    ("Failed to load BPF programs.", "bpf_load_failed"),
    ("[main] The BPF program timpani_replenish_kick cannot be run on this "
     "kernel. The kicker-thread fallback of LLD-008 5.3 is not implemented.",
     "replenisher_probe_failed"),
    ("[main] Failed to start the backup replenisher.",
     "replenisher_start_failed"),
    ("[main] Running without backup replenishment.",
     "replenisher_not_running"),
    ("[Replenisher] SCHED_FIFO priority 98 not applied (Operation not "
     "permitted); running with the default policy, window-end kicks may be "
     "late", "replenisher_fifo_not_applied"),
    ("[main] CBS cpu=1 is not an isolated CPU, no window-end kick for: "
     "cbs_task", "cbs_cpu_not_isolated"),
    ("[main] CBS entry rejected, budget=0us period=20000us: cbs_task",
     "cbs_entries_rejected"),
    ("[main] Evicting workload verify_wl_cbs", "recovery_evictions"),
    ("[main] Deleted CBS state [key=0x1f] from BPF.", "cbs_states_deleted"),
])
def test_failure_and_removal_lines_are_counted(line, key):
    report = report_of([line])

    assert value_of(report, key) == "1"


# ------------------------------------------------------------------ faults

def test_faults_are_counted_with_and_without_dmiss():
    report = report_of(NORMAL_LOG)

    assert value_of(report, "faults_forwarded") == "2"
    assert value_of(report, "faults_forwarded_without_dmiss") == "1"


# ------------------------------------------------- replenisher messages

def test_last_failed_kick_count_wins():
    report = report_of([
        "[main] Backup replenisher: 2 kick run(s) failed since start",
        "[main] Backup replenisher: 7 kick run(s) failed since start",
    ])

    assert value_of(report, "kick_runs_failed_last") == "7"


def test_slowed_down_message_gives_its_count():
    report = report_of([
        "[main] Backup replenisher: 3 time(s) since start a throttled CBS "
        "server was not promoted after 8 retries of 1 ms; it is now checked "
        "once per period (its CPU runs a longer slice, the task left the "
        "queue, or the CPU does not schedule)",
    ])

    assert value_of(report, "slowed_down_last") == "3"


# -------------------------------------------------------------- stats line

def test_last_stats_line_is_reported_key_by_key():
    report = report_of(NORMAL_LOG)

    assert value_of(report, "stats_lines") == "2"
    assert value_of(report, "stats_running") == "1"
    assert value_of(report, "stats_runs") == "130"
    assert value_of(report, "stats_kicks") == "100"
    assert value_of(report, "stats_refills") == "100"
    assert value_of(report, "stats_late_max_us") == "1200"
    assert value_of(report, "stats_late_gt_5000us") == "0"
    assert value_of(report, "stats_final") == "1"


def test_log_without_stats_line_has_no_stats_keys():
    report = report_of(NORMAL_LOG[:6])

    assert value_of(report, "stats_lines") == "0"
    assert "stats_runs=" not in report
    assert value_of(report, "late_within_100us_pct") == "-"


# late_le_<n>us of the daemon already counts every refill up to n, so the
# share is that one key over the refills: nothing is added up here.
def test_share_within_a_limit_is_the_key_of_that_limit_over_the_refills():
    report = report_of(NORMAL_LOG)

    assert value_of(report, "late_within_100us_pct") == "95.00"
    assert value_of(report, "late_within_1000us_pct") == "99.00"


def test_share_is_missing_when_the_line_has_no_key_for_the_limit():
    line = STATS_LINE.replace("late_le_100us=95 ", "")

    report = report_of([line])

    assert value_of(report, "late_within_100us_pct") == "-"
    assert value_of(report, "late_within_1000us_pct") == "99.00"


def test_unreadable_scan_counters_are_reported_as_such():
    report = report_of([UNREADABLE_STATS_LINE])

    assert value_of(report, "stats_promote_stats") == "unreadable"
    assert "stats_promotions=" not in report
    assert value_of(report, "late_within_100us_pct") == "-"


def test_share_is_missing_without_a_refill():
    line = STATS_LINE.replace("refills=100", "refills=0")

    report = report_of([line])

    assert value_of(report, "late_within_100us_pct") == "-"


def test_share_is_missing_when_a_bucket_is_not_a_number():
    line = STATS_LINE.replace("late_le_100us=95", "late_le_100us=many")

    report = report_of([line])

    assert value_of(report, "late_within_100us_pct") == "-"


# -------------------------------------------------------------------- main

def test_main_prints_the_report_of_a_file(tmp_path, capsys):
    path = tmp_path / "n.log"
    path.write_text("\n".join(NORMAL_LOG) + "\n")

    status = stats.main([str(path)])

    captured = capsys.readouterr()
    assert status == stats.EXIT_OK
    assert captured.out.startswith(f"file={path}\n")
    assert "stats_final=1\n" in captured.out


def test_main_reports_a_file_that_cannot_be_read(tmp_path, capsys):
    status = stats.main([str(tmp_path / "missing.log")])

    captured = capsys.readouterr()
    assert status == stats.EXIT_ERROR
    assert captured.err.startswith("error: cannot read ")
    assert captured.out == ""


def test_main_without_a_file_is_a_usage_error(capsys):
    status = stats.main([])

    capsys.readouterr()
    assert status == stats.EXIT_USAGE


def test_bytes_that_are_not_text_do_not_stop_the_tool(tmp_path, capsys):
    path = tmp_path / "n.log"
    path.write_bytes(b"\xff\xfe broken\nShutting down...\n")

    status = stats.main([str(path)])

    assert status == stats.EXIT_OK
    assert "shutdown_seen=1\n" in capsys.readouterr().out
