# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Tests of case E-cpuset (r_case_cpuset.py, r_cpuset_rules.py): evttask is
outside the isolated cpuset when the table comes, timpani-n must not bind
cbs_task, and the late binding binds it after the runner moved evttask
into the run cgroup.

- whole runs in the fake world of scripts/tests/r_fakes: the fake
  timpani-n has the allowed-CPU check (mode l2_check, fake_l2_check.py)
  and the fake cgroup and affinity calls follow the cpuset rules;
- a miss of each new step with one behaviour broken, and the stop path
  from there;
- B-late, B-late-t and E-norm on the source with the check;
- the parsers and rules on their own.

What the real programs and a real kernel do is not covered here.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import shutil
import signal
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
TV_DIR = Path(TESTS_DIR).parent / "target-verify"
sys.path.insert(0, os.path.join(TESTS_DIR, "r_fakes"))

import runs  # noqa: E402  (path set above)

import r_case_cpuset as cpuset  # noqa: E402
import r_case_deps  # noqa: E402
import r_config  # noqa: E402
import r_cpuset_rules as rules  # noqa: E402
import r_summary  # noqa: E402
from r_proc import REAL_CLOCK  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX")

CASE = "E-cpuset"
GOOD_MODE = "evt_object,new_tree,l2_check"
REAL_TOOLS = ("evt_stats.py", "evt_log_parse.py", "timpani_log_stats.py",
              "o_log_stats.py", "app_log_stats.py")
CONFIG = r_config.DEFAULT_CONFIG

NOT_BOUND = ("[main] L2 task not bound: task=cbs_task cpu=2 allowed=0-1 "
             "reason=CPU_NOT_ALLOWED")
UNRESOLVED = "[main] Table applied with unresolved task(s): cbs_task"
FOUND = "[main] Late binding: found cbs_task; applying the stored table again"
CBS_REG = ("[main] Registered CBS task in BPF: cbs_task tid=82 cpu=2 "
           "budget=2000us period=18000us hash=0xdef")
TT_REG = "[main] Registered task in BPF: tt_task tid=81 type=TT hash=0xabc"
DONE = "[main] Late binding done: unresolved=-"
APPLIED = "[Orchestrator] TableApplied from t26s2 table=t1 success=1"


def real_tools(world) -> None:
    for name in REAL_TOOLS:
        shutil.copy(TV_DIR / name, world.paths.tools_dir / name)


def lines_with(outcome, needle):
    return [line for line in outcome.text("n.log").splitlines()
            if needle in line]


def steps_of(outcome):
    return [line.split("name=")[1].split()[0]
            for line in outcome.text("runner.log").splitlines()
            if " step_ok " in line]


# ------------------------------------------------------------- the case

def test_case_is_e_norm_with_evttask_outside_the_cpuset():
    norm, case = CONFIG.cases["E-norm"], CONFIG.cases[CASE]

    assert case == norm.__class__(**{**norm.__dict__, "name": CASE,
                                     "consumer_outside": True})
    assert [name for name, c in CONFIG.cases.items()
            if c.consumer_outside] == [CASE]


def test_case_is_listed_by_series_e_but_not_run_by_a_series():
    assert r_config.series_of_case(CASE) == "E"
    for series in r_config.ALL_SERIES.values():
        assert CASE not in [case for case, _ in series]


@pytest.mark.parametrize("device_id", ["a", "b1", "b2"])
def test_case_runs_alone_with_rep_1_on_every_device(device_id):
    assert r_config.usage_error(CONFIG, device_id, CASE, 1) is None
    assert r_config.usage_error(CONFIG, device_id, CASE, 2) is not None


def test_hold_covers_five_scans_of_the_late_binding():
    assert r_config.Limits().cpuset_hold_s == 5.0


# ------------------------------------------------------------- good run

@pytest.fixture(scope="module")
def good_run(tmp_path_factory):
    outcome = runs.run(tmp_path_factory.mktemp("cpuset"), mode=GOOD_MODE,
                       case=CASE, prepare=real_tools)
    yield outcome
    runs.kill_leftovers(outcome)


def test_good_run_completes_with_every_snapshot_placed(good_run):
    values = good_run.result

    runs.assert_clean(good_run, "completed", 0)
    assert [values[f"placement_S{k}_ok"] for k in range(4)] == ["1"] * 4
    assert values["registered_tids_ok"] == "1"
    assert values["n_cbs_cpu"] == "2"


def test_good_run_takes_the_steps_in_order(good_run):
    assert steps_of(good_run) == [
        "cgroup_mkdir", "sink", "o", "consumer", "producer",
        "placement_move", "scx", "n", "mock", "blocked", "blocked_hold",
        "cpuset_move", "placement_S0", "cpuset_binding"]


def test_evttask_starts_as_a_plain_child_and_the_producer_placed(good_run):
    commands = {line.split(" label=")[1].split()[0]: line
                for line in good_run.text("commands.txt").splitlines()}

    assert "--procs" not in commands["consumer"]
    assert commands["consumer"].endswith(
        " cmd=./evttask " + " ".join(r_config.EVT_NORM))
    assert "--procs" in commands["producer"]


def test_good_run_records_the_blocked_facts(good_run):
    values = good_run.result
    facts = {key: values[key] for key in rules.BLOCKED_KEYS}

    assert facts == {
        "cpuset_cbs_cpu": "2", "cpuset_unresolved": "cbs_task",
        "cpuset_not_bound_lines": "1", "cpuset_not_bound_cpu": "2",
        "cpuset_not_bound_allowed": "0-1",
        "cpuset_not_bound_reason": "CPU_NOT_ALLOWED",
        "cpuset_found_lines": "0", "cpuset_cbs_registered_lines": "0",
        "cpuset_evt_activated_lines": "0",
        "cpuset_cbs_policy": "0", "cpuset_cbs_allowed": "0-1",
        "cpuset_tt_registered_lines": "1", "cpuset_tt_policy": "7"}
    assert float(values["cpuset_hold_end_unix"]) - float(
        values["cpuset_blocked_unix"]) >= runs.fw.TEST_LIMITS.cpuset_hold_s


def test_good_run_binds_after_the_move_and_takes_t0_from_the_done_line(
        good_run):
    values = good_run.result

    assert rules.is_bound_after_move(*(values[k] for k in rules.BOUND_KEYS))
    assert float(values["t0_unix"]) == float(values["cpuset_done_unix"])
    assert values["cpuset_found_before_move_lines"] == "0"
    assert len(lines_with(good_run, "L2 task not bound")) == 1
    assert len(lines_with(good_run, "Late binding: found")) == 1


def test_good_run_records_the_dmiss_lines_of_the_tt_task(good_run):
    values = good_run.result

    assert values["cpuset_tt_dmiss_3s_before"].isdigit()
    assert values["cpuset_tt_dmiss_3s_after"] == "0"


def test_summary_of_the_good_run_passes_the_l2_checks(good_run):
    runs_dir = good_run.run_dir.parent
    line = r_summary.summary_lines("b1", runs_dir, runs_dir, "E")[0]
    fields = dict(part.split("=", 1) for part in line.split())

    assert fields["case"] == CASE
    for name in ("check_result", "check_placement", "check_registered_tids",
                 "check_l2_not_bound", "check_late_found_count",
                 "check_l2_blocked",
                 "check_l2_bound_after_move", "check_cbs_registered",
                 "check_evt_binding", "check_evt_no_dmiss"):
        assert fields[name] == "pass", name
    assert fields["l2_not_bound_lines"] == "1"


# ------------------------------------------------- a miss of each step

@pytest.mark.parametrize("mode, reason, detail", [
    ("l2_silent", "blocked", "no not bound cpu=2 reason=CPU_NOT_ALLOWED"),
    ("l2_reason", "blocked", "no not bound cpu=2 reason=CPU_NOT_ALLOWED"),
    ("l2_binds", "blocked",
     "failure line: [main] Registered CBS task in BPF: cbs_task "),
    ("table_fails", "blocked", "failure line: success=0"),
    ("l2_two_tables,table2_fails", "blocked", "failure line: success=0"),
    ("l2_twice", "blocked_hold", "cpuset_not_bound_lines=2"),
    ("l2_activates", "blocked_hold", "cpuset_evt_activated_lines=1"),
    ("l2_policy", "blocked_hold", "cpuset_cbs_policy=7"),
    ("join_fails", "cpuset_move", "cgroup.procs: Permission denied"),
    ("cbs_pin_fails", "cpuset_move", "cpus=2: Invalid argument"),
    ("l2_never_binds", "cpuset_binding", "timeout"),
    ("l2_apply_error", "cpuset_binding",
     "failure line: [main] Late binding apply error: ")])
def test_miss_of_a_step_names_it_and_the_stop_path_cleans_up(
        tmp_path, mode, reason, detail):
    # Act
    outcome = runs.run(tmp_path, mode=f"{GOOD_MODE},{mode}", case=CASE)

    # Assert: assert_clean covers evttask outside the cgroup and the rmdir
    try:
        runs.assert_clean(outcome, "setup_failed", 1)
        assert outcome.result["reason"] == reason
        assert detail in outcome.result["setup_failed_detail"]
        assert outcome.result["evt_app_stop_signal"] == "SIGINT"
        assert outcome.result["evt_app_exit_status"] == "0"
        assert outcome.result["cgroup_removed"] == "1"
    finally:
        runs.kill_leftovers(outcome)


def test_table_with_the_tt_workload_alone_first_is_a_good_run(tmp_path):
    # Arrange, act: timpani-o polls between the two calls of mock_pullpiri
    outcome = runs.run(tmp_path, mode=f"{GOOD_MODE},l2_two_tables", case=CASE)

    # Assert
    try:
        runs.assert_clean(outcome, "completed", 0)
        assert outcome.text("o.log").count(" success=1") == 2
        assert outcome.result["cpuset_tt_registered_lines"] == "2"
    finally:
        runs.kill_leftovers(outcome)


def test_reapply_after_the_binding_fails_only_the_found_count(tmp_path):
    # Act: the daemon binds, then applies the table again on every scan
    outcome = runs.run(tmp_path, mode=f"{GOOD_MODE},l2_reapplies", case=CASE,
                       prepare=real_tools)

    # Assert
    try:
        runs.assert_clean(outcome, "completed", 0)
        runs_dir = outcome.run_dir.parent
        line = r_summary.summary_lines("b1", runs_dir, runs_dir, "E")[0]
        fields = dict(part.split("=", 1) for part in line.split())
        assert int(fields["late_binding_found_lines"]) > 1
        assert fields["check_late_found_count"] == "fail"
        assert fields["check_l2_blocked"] == "pass"
        assert fields["check_l2_bound_after_move"] == "pass"
    finally:
        runs.kill_leftovers(outcome)


def test_source_without_the_check_fails_at_the_blocked_step(tmp_path):
    # Act: the fake timpani-n of develop_1.0 binds the task at once
    outcome = runs.run(tmp_path, mode="evt_object,new_tree", case=CASE)

    # Assert
    try:
        runs.assert_clean(outcome, "setup_failed", 1)
        assert outcome.result["reason"] == "blocked"
        assert "Registered CBS task" in \
            outcome.result["setup_failed_detail"]
    finally:
        runs.kill_leftovers(outcome)


def test_failed_hold_keeps_the_facts_for_the_summary(tmp_path):
    outcome = runs.run(tmp_path, mode=f"{GOOD_MODE},l2_twice", case=CASE)

    try:
        assert set(rules.BLOCKED_KEYS) <= set(outcome.result)
        assert outcome.result["cpuset_tt_dmiss_3s_after"] == "n/a"
    finally:
        runs.kill_leftovers(outcome)


def test_sigterm_in_the_hold_stops_everything(tmp_path):
    # Arrange
    world, process = runs.harness(tmp_path, GOOD_MODE, CASE)
    log = runs.run_dir_of(world, CASE) / "runner.log"
    runs.wait_for_text(log, "step_start name=blocked_hold")

    # Act
    process.send_signal(signal.SIGTERM)
    outcome = runs.harness_outcome(world, process, CASE)

    # Assert
    try:
        runs.assert_clean(outcome, "interrupted", 1)
        assert outcome.result["reason"] == "SIGTERM"
    finally:
        runs.kill_leftovers(outcome)


# ------------------------- the other cases on the source with the check

def test_e_norm_runs_unchanged_and_shows_no_line(tmp_path):
    outcome = runs.run(tmp_path, mode=GOOD_MODE, case="E-norm")
    try:
        runs.assert_clean(outcome, "completed", 0)
        assert lines_with(outcome, "L2 task not bound") == []
        assert not [key for key in outcome.result
                    if key.startswith("cpuset_")]
    finally:
        runs.kill_leftovers(outcome)


def test_b_late_t_runs_unchanged_and_shows_no_line(tmp_path):
    # L-T: every application thread starts on the CPU of cbs_task
    outcome = runs.run(tmp_path, mode="new_tree,l2_check", case="B-late-t")
    try:
        runs.assert_clean(outcome, "completed", 0)
        assert outcome.result["late_order_ok"] == "1"
        assert lines_with(outcome, "L2 task not bound") == []
    finally:
        runs.kill_leftovers(outcome)


def test_b_late_completes_when_the_task_is_first_found_on_the_tt_cpu(
        tmp_path):
    # L-C: cbs_task has the TT CPU until the runner pins it
    outcome = runs.run(tmp_path, mode="new_tree,l2_check", case="B-late")
    try:
        runs.assert_clean(outcome, "completed", 0)
        assert outcome.result["late_order_ok"] == "1"
        found = lines_with(outcome, "L2 task not bound")
        assert all(" allowed=3 reason=CPU_NOT_ALLOWED" in line
                   for line in found)
    finally:
        runs.kill_leftovers(outcome)


# ----------------------------------------------------- parsers and rules

def test_move_joins_the_cgroup_then_pins_cbs_task_first(tmp_path):
    # Arrange
    calls, notes = [], {}
    case = CONFIG.cases[CASE]
    ctx = SimpleNamespace(
        case=case, layout=CONFIG.layouts[case.layout], open2=False,
        device=CONFIG.devices["a"], wall=lambda: 5.0, note=notes.__setitem__,
        pids={"consumer": 70}, roles={"consumer_main": 70, "consumer_rx": 71,
                                      "cbs_task": 72, "tt_task": 81},
        deps=SimpleNamespace(
            roots=r_config.Roots.under(tmp_path),
            cgroup=SimpleNamespace(join=lambda path, pid: calls.append(
                (path.name, pid))),
            setaffinity=lambda tid, cpus: calls.append((tid, set(cpus)))))

    # Act
    detail = cpuset.move_consumer(ctx)

    # Assert: tt_task is not touched
    assert detail is None
    assert calls == [("t26r", 70), (72, {30}), (70, {31}), (71, {31})]
    assert set(notes) == {"cpuset_move_start_unix", "cpuset_move_end_unix"}


def test_real_join_writes_the_pid_and_does_not_create_the_file(tmp_path):
    procs = tmp_path / "cgroup.procs"
    with pytest.raises(FileNotFoundError):
        r_case_deps.join_cgroup(tmp_path, 70)

    procs.write_text("")
    r_case_deps.join_cgroup(tmp_path, 70)

    assert procs.read_text() == "70\n"


def stamped(*texts):
    return [(float(k), text) for k, text in enumerate(texts, 1)]


def test_nothing_is_missing_once_the_three_lines_are_there():
    o_lines, n_lines = stamped(APPLIED), stamped(NOT_BOUND, UNRESOLVED)

    assert cpuset.blocked_missing(o_lines, n_lines, 2) == ()


@pytest.mark.parametrize("o_lines, n_lines, cbs_cpu, missing", [
    ([], [NOT_BOUND, UNRESOLVED], 2, "TableApplied success=1"),
    ([APPLIED], [NOT_BOUND], 2, "unresolved cbs_task"),
    ([APPLIED], [NOT_BOUND, UNRESOLVED + ",tt_task"], 2,
     "unresolved cbs_task"),
    ([APPLIED], [UNRESOLVED], 2,
     "not bound cpu=2 reason=CPU_NOT_ALLOWED"),
    ([APPLIED], [NOT_BOUND, UNRESOLVED], 30,
     "not bound cpu=30 reason=CPU_NOT_ALLOWED")])
def test_missing_line_is_named(o_lines, n_lines, cbs_cpu, missing):
    assert cpuset.blocked_missing(stamped(*o_lines), stamped(*n_lines),
                                  cbs_cpu) == (missing,)


def test_answer_to_an_earlier_table_does_not_end_the_step():
    # Arrange: table t1 has the TT workload alone, t2 has both
    received = "[main] Received table: {} hyperperiod=180000us partitions=2"
    n_lines = stamped(received.format("t1"), TT_REG, received.format("t2"),
                      TT_REG, NOT_BOUND, UNRESOLVED)
    both = [APPLIED, APPLIED.replace("table=t1", "table=t2")]

    # Act, assert
    assert cpuset.blocked_missing(stamped(APPLIED), n_lines, 2) == (
        "TableApplied success=1",)
    assert cpuset.blocked_missing(stamped(*both), n_lines, 2) == ()


def test_hold_ends_at_a_refused_table_of_timpani_o(tmp_path, monkeypatch):
    # Arrange
    refused = APPLIED.replace("success=1", "success=0")
    (tmp_path / "o.log").write_text(f"5.000000 {refused}\n")
    monkeypatch.setattr(cpuset, "blocked_facts", lambda ctx: dict(BLOCKED))
    monkeypatch.setattr(cpuset, "_allowed_proc", lambda ctx: "0-1")
    notes = {}
    ctx = SimpleNamespace(
        run_file=lambda name: tmp_path / name, exited=lambda label: None,
        note=notes.__setitem__, wall=lambda: 5.0,
        deps=SimpleNamespace(clock=REAL_CLOCK),
        limits=SimpleNamespace(cpuset_hold_s=5.0, table_ready_s=5.0,
                               poll_s=0.01))

    # Act
    detail = cpuset.hold_blocked(ctx)

    # Assert: the facts are there too
    assert detail == "failure line: success=0"
    assert set(rules.BLOCKED_KEYS) <= set(notes)


def test_activation_of_another_source_is_not_counted():
    line = "[main] Activated L2 Event source cbs_task"

    def count(*texts):
        return dict(cpuset.line_facts(stamped(*texts)))[
            "cpuset_evt_activated_lines"]

    assert count(line) == "1"
    assert count(line + "2") == "0"


def test_line_of_another_task_is_not_counted():
    other = NOT_BOUND.replace("task=cbs_task", "task=cbs_task2")

    assert cpuset.not_bound(stamped(other)) == ()


def test_binding_takes_the_lines_in_order_after_the_move():
    # Arrange: a TT re-apply that leaves cbs_task, then the real binding
    lines = stamped(FOUND.replace("cbs_task", "tt_task"), DONE, FOUND,
                    CBS_REG, DONE)

    assert cpuset.binding_after(lines, 0.0) == cpuset.Binding(3.0, 4.0, 5.0)
    assert cpuset.binding_after(lines, 3.5) == cpuset.Binding()


def test_done_line_with_a_name_left_is_not_the_binding():
    lines = stamped(FOUND, CBS_REG, DONE.replace("=-", "=tt_task"))

    assert cpuset.binding_after(lines, 0.0).done is None


def test_dmiss_lines_count_only_tt_task_within_three_seconds():
    # Arrange: the found line at t=10
    def dmiss(task_hash):
        return (f"[FaultMonitor] Dmiss within limit: task_hash={task_hash} "
                "dmiss=1/2")
    lines = [(1.0, TT_REG), (6.9, dmiss("0xabc")), (7.0, dmiss("0xabc")),
             (9.9, dmiss("0xabcd")), (10.0, FOUND), (10.0, dmiss("0xabc")),
             (13.0, "[FaultMonitor] Threshold exceeded: workload_hash=0x1 "
                    "task_hash=0xabc dmiss=3 limit=2"),
             (13.1, dmiss("0xabc"))]

    assert cpuset.tt_dmiss_counts(lines, 10.0) == ("1", "2")
    assert cpuset.tt_dmiss_counts(lines, None) == ("n/a", "n/a")
    assert cpuset.tt_dmiss_counts(lines[1:], 10.0) == ("n/a", "n/a")


BLOCKED = {"cpuset_cbs_cpu": "2", "cpuset_unresolved": "cbs_task",
           "cpuset_not_bound_lines": "1", "cpuset_not_bound_cpu": "2",
           "cpuset_not_bound_allowed": "0-1",
           "cpuset_not_bound_reason": "CPU_NOT_ALLOWED",
           "cpuset_found_lines": "0", "cpuset_cbs_registered_lines": "0",
           "cpuset_evt_activated_lines": "0",
           "cpuset_cbs_policy": "0", "cpuset_cbs_allowed": "0-1",
           "cpuset_tt_registered_lines": "1", "cpuset_tt_policy": "7"}


def test_blocked_facts_of_a_good_run_have_no_problem():
    assert set(BLOCKED) == set(rules.BLOCKED_KEYS)
    assert rules.blocked_problems(BLOCKED) == ()


@pytest.mark.parametrize("key, value", [
    ("cpuset_unresolved", "cbs_task,tt_task"),
    ("cpuset_not_bound_lines", "0"), ("cpuset_not_bound_lines", "2"),
    ("cpuset_not_bound_cpu", "3"),
    ("cpuset_not_bound_reason", "ALLOWED_CPUS_UNKNOWN"),
    ("cpuset_found_lines", "1"), ("cpuset_cbs_registered_lines", "1"),
    ("cpuset_evt_activated_lines", "1"),
    ("cpuset_cbs_policy", "7"), ("cpuset_cbs_policy", "n/a"),
    ("cpuset_cbs_allowed", "0"), ("cpuset_cbs_allowed", "n/a"),
    ("cpuset_tt_registered_lines", "0"), ("cpuset_tt_policy", "0")])
def test_each_broken_fact_is_named(key, value):
    assert rules.blocked_problems({**BLOCKED, key: value}) == (key,)


def test_cpu_list_with_the_cbs_cpu_is_a_problem_even_if_the_log_agrees():
    values = {**BLOCKED, "cpuset_cbs_allowed": "0-2",
              "cpuset_not_bound_allowed": "0-2"}

    assert rules.blocked_problems(values) == ("cpuset_cbs_allowed",)


@pytest.mark.parametrize("values, expected", [
    # early, move start, found, registered, done, move end
    (("0", "10.0", "10.6", "10.7", "10.8", "10.1"), True),
    (("0", "10.0", "10.1", "10.2", "10.3", "10.4"), True),  # during the pins
    (("0", "10.0", "13.0", "13.0", "13.1", "10.1"), True),
    (("0", "10.0", "13.0", "13.1", "13.2", "10.1"), False),
    (("0", "10.0", "10.7", "10.6", "10.8", "10.1"), False),
    (("0", "10.0", "9.9", "10.6", "10.8", "10.1"), False),
    (("1", "10.0", "10.6", "10.7", "10.8", "10.1"), False)])
def test_bound_after_move_rule(values, expected):
    assert rules.is_bound_after_move(*values) is expected
