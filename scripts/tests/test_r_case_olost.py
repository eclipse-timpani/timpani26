# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Tests of case E-olost (r_case_olost.py, r_olost_facts.py): timpani-o ends
after the table, both tasks miss their deadlines without it, a second
timpani-o starts, and each workload is reported once.

- whole runs in the fake world of scripts/tests/r_fakes: mode olost gives
  the lines of the source with PR #121 (fake_olost.py);
- runs with one behaviour broken, and the summary of each;
- a miss of each new step and a signal in each, and the stop path from
  there;
- the parsers on their own.

The summary row with every check is in test_r_summary_olost.py. What the
real programs, gRPC and a real kernel do is not covered here.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import shutil
import signal
import sys
import types
from pathlib import Path

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
TV_DIR = Path(TESTS_DIR).parent / "target-verify"
sys.path.insert(0, os.path.join(TESTS_DIR, "r_fakes"))

import runs  # noqa: E402  (path set above)

import r_case_olost as olost  # noqa: E402
import r_config  # noqa: E402
import r_olost_facts as facts  # noqa: E402
import r_summary  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX")

CASE = "E-olost"
GOOD_MODE = "evt_object,new_tree,l2_check,mem_lock,olost"
REAL_TOOLS = ("evt_stats.py", "evt_log_parse.py", "timpani_log_stats.py",
              "o_log_stats.py", "app_log_stats.py", "gpdata_stats.py")
CONFIG = r_config.DEFAULT_CONFIG
STEPS = ["cgroup_mkdir", "sink", "o", "scx", "n", "mock", "olost_table",
         "olost_kill", "consumer", "producer", "placement_move",
         "placement_S0", "olost_binding", "olost_unsent", "olost_hold",
         "olost_restart", "olost_reconnect"]
OLOST_CHECKS = ("check_olost_unsent", "check_olost_none_before_restart",
                "check_olost_reported_once", "check_olost_unsent_ended",
                "check_olost_no_new_table")
KILLED = str(-signal.SIGKILL)


def real_tools(world) -> None:
    for name in REAL_TOOLS:
        shutil.copy(TV_DIR / name, world.paths.tools_dir / name)


def steps_of(outcome):
    return [line.split("name=")[1].split()[0]
            for line in outcome.text("runner.log").splitlines()
            if " step_ok " in line]


def commands_of(outcome):
    return {line.split(" label=")[1].split()[0]: line.split(" cmd=")[1]
            for line in outcome.text("commands.txt").splitlines()}


def row_of(outcome):
    runs_dir = outcome.run_dir.parent
    line = r_summary.summary_lines("b1", runs_dir, runs_dir, "E")[0]
    return dict(part.split("=", 1) for part in line.split())


def failed_olost_checks(outcome):
    fields = row_of(outcome)
    return {name for name in OLOST_CHECKS if fields[name] != "pass"}


# ------------------------------------------------------------- the case

def test_case_is_e_miss_on_layout_l_t_with_an_overrunning_tt_task():
    miss, case = CONFIG.cases["E-miss"], CONFIG.cases[CASE]

    assert case == miss.__class__(**{
        **miss.__dict__, "name": CASE, "layout": "L-T", "window_s": 15,
        "producer_args": ("--tt-overrun-ms", "25"), "o_restart": True})
    assert [name for name, c in CONFIG.cases.items() if c.o_restart] == \
        [CASE]
    assert (case.build, case.workload) == ("n-on-norm", "wl_both.yaml")


def test_case_is_listed_by_series_e_but_not_run_by_a_series():
    assert r_config.series_of_case(CASE) == "E"
    for series in r_config.ALL_SERIES.values():
        assert CASE not in [case for case, _ in series]


@pytest.mark.parametrize("device_id", ["a", "b1", "b2"])
def test_case_runs_alone_with_rep_1_on_every_device(device_id):
    assert r_config.usage_error(CONFIG, device_id, CASE, 1) is None
    assert r_config.usage_error(CONFIG, device_id, CASE, 2) is not None


def test_limits_of_the_case():
    limits = r_config.Limits()

    assert limits.olost_hold_s == 5.0
    assert limits.olost_reconnect_s >= 90.0


# ------------------------------------------------------------- good run

@pytest.fixture(scope="module")
def good_run(tmp_path_factory):
    outcome = runs.run(tmp_path_factory.mktemp("olost"), mode=GOOD_MODE,
                       case=CASE, prepare=real_tools)
    yield outcome
    runs.kill_leftovers(outcome)


def test_good_run_completes_with_every_snapshot_placed(good_run):
    values = good_run.result

    runs.assert_clean(good_run, "completed", 0)
    assert [values[f"placement_S{k}_ok"] for k in range(4)] == ["1"] * 4
    assert values["registered_tids_ok"] == "1"
    assert values["tool_errors"] == "0"


def test_good_run_takes_the_steps_in_order(good_run):
    assert steps_of(good_run) == STEPS


def test_both_timpani_o_have_the_same_command_and_their_own_log(good_run):
    commands = commands_of(good_run)

    assert commands["o"] == commands["o2"]
    assert "Node connected" in good_run.text("o.log")
    assert "Node connected" in good_run.text("o2.log")


def test_first_timpani_o_is_killed_and_the_second_is_stopped(good_run):
    values = good_run.result

    assert values["olost_kill_signal"] == "SIGKILL"
    assert values["olost_kill_exit_status"] == KILLED
    assert "o_exit_status" not in values
    assert values["o2_stop_signal"] == "SIGTERM"


def test_applications_start_after_the_kill_with_the_overrun_options(good_run):
    values, commands = good_run.result, commands_of(good_run)

    assert float(values["consumer_start_unix"]) >= \
        float(values["olost_kill_unix"]) - 0.001
    assert commands["producer"].endswith(
        "mock_radar_producer --tt-overrun-ms 25")
    assert commands["consumer"].endswith(
        "./evttask " + " ".join(r_config.EVT_MISS))


def test_each_task_may_run_on_its_cpu_from_its_first_moment(good_run):
    # timpani-n can bind a task before the runner has placed it.
    commands, values = commands_of(good_run), good_run.result
    device = CONFIG.devices["b1"]

    assert f"--cpus {device.tt_cpu} -- " in commands["producer"]
    assert f"--cpus {device.cbs_cpu} -- " in commands["consumer"]
    placement = good_run.text("placement.txt")
    assert "producer_main" in placement and "producer_tx" in placement
    assert values["placement_S0_ok"] == "1"


def test_producer_starts_on_the_cbs_cpu_in_the_other_l_t_case(tmp_path):
    outcome = runs.run(tmp_path, mode="new_tree,l2_check,mem_lock",
                       case="B-late-t")
    try:
        cpu = CONFIG.devices["b1"].cbs_cpu
        assert f"--cpus {cpu} -- " in commands_of(outcome)["producer"]
    finally:
        runs.kill_leftovers(outcome)


def test_producer_thread_that_cannot_be_moved_is_named():
    def refuse(tid, cpus):
        raise OSError(22, "Invalid argument")

    config = CONFIG
    ctx = types.SimpleNamespace(
        roles={"producer_main": 80, "tt_task": 81}, open2=False,
        device=config.devices["b1"], layout=config.layouts["L-T"],
        case=config.cases[CASE], deps=types.SimpleNamespace(
            setaffinity=refuse))

    assert olost.move_producer_rest(ctx) == \
        "producer_main tid=80 cpus=2: Invalid argument"


def test_window_starts_at_node_connected_of_the_second_timpani_o(good_run):
    values = good_run.result

    assert values["t0_unix"] == values["olost_connected_unix"]
    assert values["window_start_unix"] == values["t0_unix"]
    assert float(values["olost_connected_unix"]) > \
        float(values["olost_restart_unix"])


def test_outage_is_held_after_the_later_first_unsent_report(good_run):
    values = good_run.result
    later = max(float(values[f"olost_{part}_unsent_first_unix"])
                for part in ("tt", "cbs"))

    assert float(values["olost_restart_unix"]) >= \
        later + runs.fw.TEST_LIMITS.olost_hold_s


def test_good_run_records_the_facts(good_run):
    values = good_run.result

    assert values["olost_tables_before_kill"] == "1"
    assert values["olost_tables_after_kill"] == "0"
    assert values["olost_sink_dmiss_before_restart"] == "0"
    for part in ("tt", "cbs"):
        assert int(values[f"olost_{part}_unsent_in_outage"]) >= 1
        assert values[f"olost_{part}_unsent_not_connected"] == \
            values[f"olost_{part}_unsent"]
        assert values[f"olost_{part}_o2_dmiss"] == "1"
        assert values[f"olost_{part}_sink_dmiss"] == "1"
        assert values[f"olost_{part}_attempts_after_report"] == "0"


def test_memory_lock_line_is_counted_per_program(good_run):
    values = good_run.result

    assert [values[f"memory_locked_lines_{label}"]
            for label in ("n", "producer", "consumer")] == ["1"] * 3


def test_statistics_read_the_log_of_the_second_timpani_o(good_run):
    commands = commands_of(good_run)

    assert commands["o_stats"].endswith("/o_log_stats.py o.log")
    assert commands["o2_stats"].endswith("/o_log_stats.py o2.log")
    assert " --o o2.log " in commands["evt_stats"]
    assert good_run.result["o2_stats_exit_status"] == "0"
    assert "o_faults_received_type_1=2" in good_run.text("o2_stats.txt")


def test_summary_of_the_good_run_passes_the_checks_of_the_case(good_run):
    fields = row_of(good_run)

    assert fields["case"] == CASE
    for name in OLOST_CHECKS + (
            "check_result", "check_placement", "check_registered_tids",
            "check_sink_faults", "check_l2_not_bound",
            "check_late_found_count", "check_cbs_cpu_is_table_cpu",
            "check_fault_identity", "check_evt_sink_reports",
            "check_o_notify_failed"):
        assert fields[name] == "pass", name
    assert fields["check_tt_dmiss_window"] == "record"
    assert fields["o_fault_type_1_tasks"] == "cbs_task,tt_task"


# --------------------------------------------------- broken behaviour

@pytest.mark.parametrize("mode, failed", [
    ("olost_twice", {"check_olost_reported_once",
                     "check_olost_unsent_ended"}),
    ("olost_claim_lost", {"check_olost_reported_once",
                          "check_olost_unsent_ended"}),
    # The table resets the miss counts, so the attempts before it have
    # higher counts than the report after it: two checks see it.
    ("olost_second_table", {"check_olost_no_new_table",
                            "check_olost_unsent_ended"})])
def test_completed_run_with_a_defect_fails_its_checks(tmp_path, mode, failed):
    # Act
    outcome = runs.run(tmp_path, mode=f"{GOOD_MODE},{mode}", case=CASE,
                       prepare=real_tools)

    # Assert
    try:
        runs.assert_clean(outcome, "completed", 0)
        assert failed_olost_checks(outcome) == failed
    finally:
        runs.kill_leftovers(outcome)


# ------------------------------------------------- a miss of each step

@pytest.mark.parametrize("mode, reason, detail", [
    ("table_fails", "olost_table", "failure line: success=0"),
    ("olost_not_lost", "olost_kill", "no line: [NodeClient] Connection lost"),
    ("evttask_wrong_threads", "consumer", "timeout"),
    ("l2_never_binds", "olost_binding", "timeout"),
    ("olost_silent", "olost_unsent",
     "no unsent DMISS report of tt_task; no unsent DMISS report of cbs_task"),
    ("o2_never_listens", "olost_restart", "timeout"),
    ("olost_no_reconnect", "olost_reconnect",
     "no line in o2.log: [Orchestrator] Node connected: t26s2")])
def test_miss_of_a_step_names_it_and_the_stop_path_cleans_up(
        tmp_path, mode, reason, detail):
    # Arrange: short limits for the waits that are missed
    limits = r_config.dataclasses.replace(
        runs.fw.TEST_LIMITS, o_ready_s=3.0 if mode == "o2_never_listens"
        else 10.0, app_ready_s=3.0 if "threads" in mode else 10.0)

    # Act
    outcome = runs.run(tmp_path, mode=f"{GOOD_MODE},{mode}", case=CASE,
                       config=runs.fw.short_config(limits))

    # Assert
    try:
        runs.assert_clean(outcome, "setup_failed", 1)
        assert outcome.result["reason"] == reason
        assert detail in outcome.result["setup_failed_detail"]
        assert outcome.result["timpani_n_sigkill"] == "0"
        assert outcome.result["olost_sink_dmiss_all"] == "0"
    finally:
        runs.kill_leftovers(outcome)


@pytest.mark.parametrize("step, broken", [
    ("olost_table", "table_never"), ("olost_kill", "olost_not_lost"),
    ("olost_binding", "l2_never_binds"), ("olost_unsent", "olost_silent"),
    ("olost_hold", ""), ("olost_restart", "o2_never_listens"),
    ("olost_reconnect", "olost_no_reconnect")])
def test_sigterm_in_a_step_stops_everything(tmp_path, step, broken):
    # Arrange: the broken behaviour keeps the runner in the step
    world, process = runs.harness(tmp_path, f"{GOOD_MODE},{broken}", CASE)
    log = runs.run_dir_of(world, CASE) / "runner.log"
    runs.wait_for_text(log, f"step_start name={step}")

    # Act
    process.send_signal(signal.SIGTERM)
    outcome = runs.harness_outcome(world, process, CASE)

    # Assert
    try:
        runs.assert_clean(outcome, "interrupted", 1)
        assert outcome.result["reason"] == "SIGTERM"
    finally:
        runs.kill_leftovers(outcome)


def test_second_timpani_o_that_ends_in_the_window_is_an_early_exit(tmp_path):
    # Arrange: a longer window, so that the kill falls into it
    world, process = runs.harness(tmp_path, GOOD_MODE, CASE)
    run_dir = runs.run_dir_of(world, CASE)
    runs.wait_for_text(run_dir / "runner.log", "window_start")
    values = dict(line.split("=", 1) for line in
                  (run_dir / "result.txt").read_text().splitlines())

    # Act
    os.kill(int(values["o2_pid"]), signal.SIGKILL)
    outcome = runs.harness_outcome(world, process, CASE)

    # Assert
    try:
        runs.assert_clean(outcome, "exited_early", 0)
        assert outcome.result["reason"] == "o2"
    finally:
        runs.kill_leftovers(outcome)


# ------------------------------------------- the other cases of the order

@pytest.mark.parametrize("case, mode", [
    ("E-norm", "evt_object,new_tree,l2_check,mem_lock"),
    ("B-late-t", "new_tree,l2_check,mem_lock")])
def test_other_cases_run_on_the_source_and_count_the_lock_lines(
        tmp_path, case, mode):
    outcome = runs.run(tmp_path, mode=mode, case=case)
    try:
        runs.assert_clean(outcome, "completed", 0)
        values = outcome.result
        assert values["memory_locked_lines_n"] == "1"
        assert values["memory_locked_lines_producer"] == "1"
        assert not [key for key in values if key.startswith("olost_")]
        assert "o2_stats_exit_status" not in values
    finally:
        runs.kill_leftovers(outcome)


# ------------------------------------------------------------- parsers

TT_REG = "[main] Registered task in BPF: tt_task tid=81 type=TT hash=0xabc"
TT_TRY = ("[main] Fault threshold exceeded! Forwarding fault to Timpani-O. "
          "workload_hash=0x9 task_hash=0xabc dmiss_count={}")
CBS_TRY = ("[main] L2 fault: DMISS task=cbs_task count={}. Forwarding fault "
           "to Timpani-O.")
UNSENT = ("[main] Fault report not sent: type={} task={} workload_hash=0x9 "
          "task_hash=0xabc reason={}")
UNRESOLVED = "[main] Table applied with unresolved task(s): "
RECEIVED = "[main] Received table: 1 hyperperiod=180000us partitions=2"
FOUND = "[main] Late binding: found cbs_task; applying the stored table again"
APPLIED = "[Orchestrator] TableApplied from t26s2 table=t1 success=1"


def stamped(*texts):
    return [(float(k), text) for k, text in enumerate(texts, 1)]


def test_table_with_one_workload_alone_is_not_the_end_of_the_step():
    first = stamped(RECEIVED, UNRESOLVED + "tt_task")
    both = first + [(3.0, RECEIVED), (4.0, UNRESOLVED + "cbs_task,tt_task")]

    assert not olost.table_done(stamped(APPLIED), first)
    assert not olost.table_done(stamped(APPLIED), both)
    assert olost.table_done(stamped(APPLIED, APPLIED), both)


def test_unsent_lines_give_type_task_and_reason():
    lines = stamped(UNSENT.format("DMISS", "tt_task", "NOT_CONNECTED"),
                    UNSENT.format("BUDGET_EXCEED", "cbs_task",
                                  "WRITE_FAILED"))

    assert facts.unsent_reports(lines) == (
        facts.Unsent(1.0, "DMISS", "tt_task", "NOT_CONNECTED"),
        facts.Unsent(2.0, "BUDGET_EXCEED", "cbs_task", "WRITE_FAILED"))
    assert facts.first_unsent(lines, "cbs_task") is None
    assert facts.first_unsent(lines, "tt_task") == 1.0


def test_attempts_of_tt_task_leave_out_budget_faults_and_other_tasks():
    lines = stamped(TT_REG, TT_TRY.format(3), TT_TRY.format(0),
                    TT_TRY.format(4).replace("0xabc", "0xabcd"),
                    CBS_TRY.format(5), TT_TRY.format(6))

    assert facts.attempts(lines, "tt_task") == (3, 6)
    assert facts.attempts(lines, "cbs_task") == (5,)
    assert facts.attempts(lines[1:], "tt_task") == ()


def test_applies_of_the_late_binding_are_not_tables_from_timpani_o():
    lines = stamped(RECEIVED, FOUND, RECEIVED, FOUND, RECEIVED)

    keys = dict(facts.table_keys(lines, (), 1.5))

    assert keys["olost_tables_before_kill"] == "1"
    assert keys["olost_tables_after_kill"] == "0"
    late = dict(facts.table_keys(lines + [(9.0, RECEIVED)], (), 1.5))
    assert late["olost_tables_after_kill"] == "1"


def o_line(task, dmiss, type_value=1):
    return (f"[Orchestrator] Fault from t26s2 task={task} type={type_value} "
            f"count=1 dmiss_count={dmiss} current_limit=0 node_time_ns=5")


def sink_line(t, task, workload, dmiss, kind="DMISS"):
    return (f"fault t={t:.6f} workload_id={workload} node_id=t26s2 "
            f"task_name={task} type={kind} cumulative_dmiss={dmiss} "
            "type_value=1 count=1\n")


def test_attempt_with_a_higher_count_than_the_report_came_after_it():
    # Arrange: the report has count 4; a later attempt with count 5
    n_lines = stamped(TT_REG, TT_TRY.format(3), TT_TRY.format(4),
                      TT_TRY.format(5))
    o2_lines = [(3.1, o_line("tt_task", 4)), (3.2, o_line("cbs_task", 0, 2))]
    sink = sink_line(3.2, "tt_task", "fcw_producer_tt", 4)

    # Act
    keys = facts.facts(n_lines, o2_lines, sink, facts.Times(0.5, 2.5, 3.0))

    # Assert
    assert keys["olost_tt_attempts"] == "3"
    assert keys["olost_tt_attempts_after_report"] == "1"
    assert keys["olost_tt_report_after_connect_s"] == "0.100"
    assert keys["olost_o2_dmiss_all"] == "1"
    assert keys["olost_cbs_attempts_after_report"] == "n/a"


def test_sink_report_of_another_workload_is_not_the_one_of_the_task():
    sink = sink_line(2.0, "tt_task", "other", 3) + \
        sink_line(2.1, "cbs_task", "verify_wl_cbs", 0, "BUDGET_EXCEED")

    keys = facts.facts((), (), sink, facts.Times(0.5, 2.5, None))

    assert keys["olost_tt_sink_dmiss"] == "0"
    assert keys["olost_sink_dmiss_all"] == "1"
    assert keys["olost_sink_dmiss_before_restart"] == "1"


def test_facts_without_any_log_or_time_are_complete():
    empty = facts.facts((), (), "", facts.Times(None, None, None))
    full = facts.facts(stamped(TT_REG), (), "", facts.Times(1.0, 2.0, 3.0))

    assert set(empty) == set(full)
    assert empty["olost_tables_after_kill"] == "n/a"
    assert empty["olost_sink_dmiss_before_restart"] == "n/a"


def test_connection_line_before_the_kill_is_not_taken():
    lost = "[NodeClient] Connection lost. Reconnecting in 1s..."

    assert facts.first_lost([(1.0, lost), (3.0, lost)], 2.0) == 3.0
    assert facts.first_lost([(1.0, lost)], 2.0) is None
