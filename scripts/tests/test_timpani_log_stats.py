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
from pathlib import Path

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
                "cbs_entries_rejected", "l2_not_bound_lines",
                "late_binding_found_lines",
                "tt_dmiss_not_reported", "fault_reports_not_sent",
                "recovery_evictions"):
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
    ("[main] L2 task not bound: task=cbs_task cpu=2 allowed=0-1 "
     "reason=CPU_NOT_ALLOWED", "l2_not_bound_lines"),
    ("[main] Late binding: found cbs_task; applying the stored table again",
     "late_binding_found_lines"),
    ("[FaultMonitor] Dmiss not reported: workload_hash=0x1 task_hash=0x2 "
     "dmiss=5 limit=2: workload already reported a deadline miss",
     "tt_dmiss_not_reported"),
    ("[main] Fault report not sent: type=DMISS task=cbs_task "
     "workload_hash=0x1 task_hash=0x2 reason=NOT_CONNECTED",
     "fault_reports_not_sent"),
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


# ------------------------------------------- DMISS lines (bundle B, C2)
# The three lines of timpani-n/src/fault_monitor.cpp:91-112, each with the
# stamp of the case runner ("<unix seconds, 6 decimals> <line>").

WITHIN = ("[FaultMonitor] Dmiss within limit: task_hash=0xabc dmiss=1/2")
NO_LIMIT = ("[FaultMonitor] Dmiss (no limit configured): task_hash=0xabc "
            "dmiss=1")
THRESHOLD = ("[FaultMonitor] Threshold exceeded: workload_hash=0x1 "
             "task_hash=0xabc dmiss=3 limit=2")
FAULT_LINE = ("[main] Fault threshold exceeded! Forwarding fault to "
              "Timpani-O. workload_hash=0x1 task_hash=0xdef dmiss_count=0")


def stamped(t: float, line: str) -> str:
    return f"{t:.6f} {line}"


def windowed_report(lines, window):
    return stats.format_report("run.log", stats.collect(lines),
                               stats.window_facts(lines, window))


def test_no_dmiss_line_counts_zero_for_every_dmiss_key():
    report = report_of(NORMAL_LOG)

    for key in ("tt_dmiss_within_limit", "tt_dmiss_no_limit",
                "tt_dmiss_threshold"):
        assert value_of(report, key) == "0", key


def test_one_dmiss_line_of_each_kind_is_counted_in_mixed_order():
    lines = [stamped(5.0, THRESHOLD), stamped(1.0, WITHIN),
             stamped(3.0, NO_LIMIT), stamped(2.0, WITHIN)]

    report = report_of(lines)

    assert value_of(report, "tt_dmiss_within_limit") == "2"
    assert value_of(report, "tt_dmiss_no_limit") == "1"
    assert value_of(report, "tt_dmiss_threshold") == "1"


def test_fault_lines_count_every_forward_line_also_a_torn_one():
    torn = "[main] Fault threshold exceeded! Forwarding fault to Timpani-O. "

    report = report_of([FAULT_LINE, torn, FAULT_LINE])

    assert value_of(report, "fault_lines") == "3"
    assert value_of(report, "faults_forwarded") == "2"


def test_without_a_window_the_window_keys_are_not_available():
    lines = [stamped(5.0, WITHIN), stamped(1.0, THRESHOLD)]

    report = report_of(lines)

    assert value_of(report, "tt_dmiss_lines_in_window") == "n/a"
    assert value_of(report, "tt_dmiss_threshold_before_window") == "n/a"


def test_window_counts_dmiss_lines_inside_its_bounds_only():
    lines = [stamped(9.0, WITHIN), stamped(10.0, NO_LIMIT),
             stamped(15.0, WITHIN), stamped(20.0, THRESHOLD),
             stamped(20.5, WITHIN), stamped(12.0, FAULT_LINE)]

    report = windowed_report(lines, (10.0, 20.0))

    assert value_of(report, "tt_dmiss_lines_in_window") == "3"
    assert value_of(report, "tt_dmiss_threshold_before_window") == "0"


def test_window_with_no_dmiss_line_gives_zero_for_both_keys():
    report = windowed_report([stamped(12.0, FAULT_LINE)], (10.0, 20.0))

    assert value_of(report, "tt_dmiss_lines_in_window") == "0"
    assert value_of(report, "tt_dmiss_threshold_before_window") == "0"


def test_threshold_line_before_the_window_is_reported_separately():
    lines = [stamped(4.0, WITHIN), stamped(5.0, THRESHOLD),
             stamped(30.0, THRESHOLD)]

    report = windowed_report(lines, (10.0, 20.0))

    assert value_of(report, "tt_dmiss_lines_in_window") == "0"
    assert value_of(report, "tt_dmiss_threshold_before_window") == "1"


TABLE = "[main] Received table: t1 hyperperiod=20000us partitions=1"


def test_threshold_before_the_last_table_is_not_counted_before_window():
    # Arrange: the last table clears FaultMonitor (main.cpp:814)
    lines = [stamped(2.0, THRESHOLD), stamped(3.0, TABLE),
             stamped(5.0, WITHIN)]

    # Act
    report = windowed_report(lines, (10.0, 20.0))

    # Assert
    assert value_of(report, "tt_dmiss_threshold_before_window") == "0"
    assert value_of(report, "tt_dmiss_threshold") == "1"


def test_threshold_after_the_last_table_is_counted_before_window():
    # Arrange
    lines = [stamped(1.0, TABLE), stamped(2.0, THRESHOLD),
             stamped(3.0, TABLE), stamped(6.0, THRESHOLD)]

    # Act
    report = windowed_report(lines, (10.0, 20.0))

    # Assert
    assert value_of(report, "tt_dmiss_threshold_before_window") == "1"


def test_tool_does_not_import_the_runner_modules():
    # Arrange
    source = Path(stats.__file__).read_text(encoding="utf-8")

    # Act
    imports = [line for line in source.splitlines()
               if line.startswith(("import ", "from "))]

    # Assert: the tool stays usable without r_proc.py next to it
    assert not any("r_proc" in line for line in imports)


def test_unstamped_dmiss_lines_are_ignored_for_the_window_keys():
    lines = [WITHIN, THRESHOLD, stamped(15.0, NO_LIMIT)]

    report = windowed_report(lines, (10.0, 20.0))

    assert value_of(report, "tt_dmiss_lines_in_window") == "1"
    assert value_of(report, "tt_dmiss_threshold_before_window") == "0"
    assert value_of(report, "tt_dmiss_threshold") == "1"


def test_main_with_window_prints_the_window_keys(tmp_path, capsys):
    path = tmp_path / "n.log"
    path.write_text("\n".join([stamped(5.0, THRESHOLD),
                               stamped(12.0, WITHIN)]) + "\n")

    status = stats.main([str(path), "--window", "10.000000", "20.000000"])

    out = capsys.readouterr().out
    assert status == stats.EXIT_OK
    assert "tt_dmiss_lines_in_window=1\n" in out
    assert "tt_dmiss_threshold_before_window=1\n" in out


@pytest.mark.parametrize("window", [["20", "10"], ["ten", "20"], ["10"],
                                    ["nan", "20"]])
def test_main_refuses_a_window_that_is_not_two_ordered_numbers(
        tmp_path, capsys, window):
    path = tmp_path / "n.log"
    path.write_text(WITHIN + "\n")

    status = stats.main([str(path), "--window", *window])

    captured = capsys.readouterr()
    assert status == stats.EXIT_USAGE
    assert captured.out == ""


# ------------------------------------- registered CBS values (bundle B, C8)

def test_one_cbs_registration_gives_its_budget_and_period():
    line = NORMAL_LOG[4].replace("period=20000us", "period=18000us")

    report = report_of([line])

    assert value_of(report, "cbs_budget_us_last") == "2000"
    assert value_of(report, "cbs_period_us_last") == "18000"


def test_last_cbs_registration_wins_also_when_it_repeats_an_earlier_one():
    first = NORMAL_LOG[4]
    second = first.replace("period=20000us", "period=18000us")

    report = report_of([first, second, first])

    assert value_of(report, "cbs_period_us_last") == "20000"


def test_no_cbs_registration_gives_not_available_values():
    report = report_of(NORMAL_LOG[:4])

    assert value_of(report, "cbs_budget_us_last") == "n/a"
    assert value_of(report, "cbs_period_us_last") == "n/a"


# ------------------------------------------- BUDGET_EXCEED gap (series S)

DMISS_FAULT_LINE = FAULT_LINE.replace("dmiss_count=0", "dmiss_count=3")


def test_be_gap_is_the_longest_time_between_two_be_lines_in_the_window():
    lines = [stamped(9.0, FAULT_LINE), stamped(10.5, FAULT_LINE),
             stamped(10.52, FAULT_LINE), stamped(10.76, FAULT_LINE),
             stamped(10.78, DMISS_FAULT_LINE), stamped(10.8, FAULT_LINE),
             stamped(21.0, FAULT_LINE)]

    report = windowed_report(lines, (10.0, 20.0))

    assert value_of(report, "be_gap_ms_max_in_window") == "240.000"


def test_be_gap_needs_two_be_lines_in_the_window():
    lines = [stamped(9.0, FAULT_LINE), stamped(12.0, FAULT_LINE),
             stamped(13.0, DMISS_FAULT_LINE)]

    report = windowed_report(lines, (10.0, 20.0))

    assert value_of(report, "be_gap_ms_max_in_window") == "n/a"


def test_be_gap_is_not_available_without_a_window():
    report = windowed_report([stamped(12.0, FAULT_LINE)] * 2, None)

    assert value_of(report, "be_gap_ms_max_in_window") == "n/a"


def test_be_gap_skips_unstamped_lines():
    lines = [stamped(11.0, FAULT_LINE), FAULT_LINE,
             stamped(11.02, FAULT_LINE)]

    report = windowed_report(lines, (10.0, 20.0))

    assert value_of(report, "be_gap_ms_max_in_window") == "20.000"


# ----------------------------------- Deadline Miss Monitor (feature 013)

def final_line(idx=0, released=100, on_time=60, late=1, expired=37,
               unjudged=0, closed=0, unbound=0):
    return (f"[TtMissReporter] TT final counters: idx={idx} "
            f"workload_hash=0x1f task_hash=0x2f owner_epoch=1 "
            f"released={released} on_time={on_time} late={late} "
            f"expired={expired} unjudged={unjudged} "
            f"closed_by_update={closed} unbound={unbound}")


SCANS = "[TtMissReporter] TT monitor: scans=41234 scan_overrun=2"
COUNTERS = final_line().replace("TT final counters:", "TT counters:")
TT_SUM_KEYS = ("tt_released", "tt_on_time", "tt_late", "tt_expired",
               "tt_unjudged", "tt_closed_by_update", "tt_unbound",
               "tt_missed", "tt_open")


def test_tt_final_line_gives_every_counter_and_the_open_releases():
    report = report_of([final_line(), SCANS])

    assert value_of(report, "tt_final_lines") == "1"
    assert [value_of(report, key) for key in TT_SUM_KEYS] == [
        "100", "60", "1", "37", "0", "0", "0", "38", "2"]
    assert value_of(report, "tt_scans") == "41234"
    assert value_of(report, "tt_scan_overrun") == "2"


def test_tt_final_lines_of_several_tasks_are_added_up():
    report = report_of([final_line(), final_line(
        idx=1, released=20, on_time=3, late=4, expired=5, unjudged=1,
        closed=2, unbound=3)])

    assert value_of(report, "tt_final_lines") == "2"
    assert [value_of(report, key) for key in TT_SUM_KEYS] == [
        "120", "63", "5", "42", "1", "2", "3", "47", "4"]


def test_tt_final_line_without_hashes_is_read_too():
    # Arrange: log_counters leaves the hashes out for an unknown owner
    line = final_line().replace("workload_hash=0x1f task_hash=0x2f ", "")

    # Act / Assert
    assert value_of(report_of([line]), "tt_released") == "100"


def test_log_without_the_monitor_gives_missing_values():
    report = report_of(NORMAL_LOG)

    assert value_of(report, "tt_final_lines") == "0"
    for key in TT_SUM_KEYS + ("tt_scans", "tt_scan_overrun"):
        assert value_of(report, key) == "-", key
    assert value_of(report, "tt_counter_lines") == "0"
    assert value_of(report, "memory_locked") == "0"


def test_running_and_unreadable_counter_lines_are_not_final_lines():
    report = report_of([
        COUNTERS, COUNTERS,
        "[TtMissReporter] TT counters of the owner that left: idx=0 "
        "owner_epoch=1 released=5",
        "[TtMissReporter] TT final counters not readable: idx=3"])

    assert value_of(report, "tt_counter_lines") == "2"
    assert value_of(report, "tt_final_lines") == "0"
    assert value_of(report, "tt_released") == "-"


def test_memory_lock_line_is_counted_and_its_failure_is_not():
    locked = "[main] memory locked: mlockall(MCL_CURRENT | MCL_FUTURE)"
    failed = ("[main] mlockall(MCL_CURRENT | MCL_FUTURE) failed: Operation "
              "not permitted")

    assert value_of(report_of([locked]), "memory_locked") == "1"
    assert value_of(report_of([failed]), "memory_locked") == "0"


def test_first_dmiss_stamps_need_no_window():
    report = report_of([
        WITHIN, stamped(4.0, FAULT_LINE), stamped(5.25, WITHIN),
        stamped(5.5, THRESHOLD), stamped(6.0, THRESHOLD)])

    assert value_of(report, "tt_dmiss_first_unix") == "5.250000"
    assert value_of(report, "tt_dmiss_threshold_first_unix") == "5.500000"


def test_first_dmiss_stamps_are_not_available_without_a_stamped_line():
    report = report_of([WITHIN, THRESHOLD])

    assert value_of(report, "tt_dmiss_first_unix") == "n/a"
    assert value_of(report, "tt_dmiss_threshold_first_unix") == "n/a"
