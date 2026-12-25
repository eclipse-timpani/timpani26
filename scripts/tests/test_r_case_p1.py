# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Whole-run tests of the P1 tools order through r_case.run_case in the fake
world of scripts/tests/r_fakes:

- a B case on the new sample tree (mode new_tree: new readiness lines,
  helper threads radar_tx and fcw_log) completes, its helpers get the
  roles producer_tx and consumer_log, and tree_kind=new is recorded;
- B-late starts the applications after the table (mode late_binding:
  the fake timpani-n binds them by its late binding scan) and records the
  late binding keys; on the old tree it stops at the first table;
- E-l2only runs evttask without the producer and with wl_l2only.yaml.

What the real programs and a real kernel do is not covered here.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import sys
from typing import Dict

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TESTS_DIR, "r_fakes"))

import runs  # noqa: E402  (path set above)

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX")

PLACEMENT_KEYS = tuple(f"placement_S{k}_ok" for k in range(4))


def commands(outcome) -> Dict[str, str]:
    found: Dict[str, str] = {}
    for line in outcome.text("commands.txt").splitlines():
        label = line.split()[1].split("=", 1)[1]
        found[label] = line.split(" cmd=", 1)[1]
    return found


def assert_placed(outcome) -> None:
    values = outcome.result
    assert [values[key] for key in PLACEMENT_KEYS] == ["1"] * 4
    assert values["registered_tids_ok"] == "1"


@pytest.fixture(scope="module")
def new_tree_run(tmp_path_factory):
    outcome = runs.run(tmp_path_factory.mktemp("new"), mode="new_tree",
                       case="B-norm-on")
    yield outcome
    runs.kill_leftovers(outcome)


def test_b_case_on_the_new_tree_completes_with_helper_threads(new_tree_run):
    runs.assert_clean(new_tree_run, "completed", 0)
    assert_placed(new_tree_run)
    placement = new_tree_run.text("placement.txt")
    assert "role=producer_tx" in placement and "comm=radar_tx" in placement
    assert "role=consumer_log" in placement and "comm=fcw_log" in placement


def test_new_tree_is_recorded_from_the_application_logs(new_tree_run):
    assert new_tree_run.result["tree_kind"] == "new"


def test_old_tree_is_recorded_as_old(tmp_path):
    outcome = runs.run(tmp_path, case="B-smoke")
    try:
        runs.assert_clean(outcome, "completed", 0)
        assert outcome.result["tree_kind"] == "old"
    finally:
        runs.kill_leftovers(outcome)


# ---------------------------------------------------------------- B-late

@pytest.fixture(scope="module")
def late_run(tmp_path_factory):
    outcome = runs.run(tmp_path_factory.mktemp("late"),
                       mode="new_tree,late_binding", case="B-late")
    yield outcome
    runs.kill_leftovers(outcome)


def test_late_case_completes_with_the_tasks_bound_late(late_run):
    runs.assert_clean(late_run, "completed", 0)
    assert_placed(late_run)


def test_late_case_starts_the_applications_after_the_table(late_run):
    values = late_run.result
    table = float(values["late_table_applied_unix"])
    consumer = float(values["consumer_start_unix"])

    assert values["late_table_applied_ok"] == "1"
    assert consumer >= table + runs.fw.TEST_LIMITS.late_app_delay_s
    assert float(values["n_start_unix"]) < consumer


def test_late_case_records_the_late_binding_lines(late_run):
    values = late_run.result

    assert values["late_unresolved_lines"] == "1"
    assert int(values["late_found_lines"]) >= 1
    assert values["late_order_ok"] == "1"
    assert 0.0 <= float(values["late_done_after_app_s"]) < 3.0
    assert float(values["t0_unix"]) == pytest.approx(
        float(values["late_done_unix"]), abs=1e-6)


def test_late_case_on_the_old_tree_stops_at_the_first_table(tmp_path):
    # Act: the old timpani-n fails the apply of a table without its tasks
    outcome = runs.run(tmp_path, case="B-late")

    # Assert
    try:
        runs.assert_clean(outcome, "setup_failed", 1)
        assert outcome.result["reason"] == "table_first"
        assert "consumer_pid" not in outcome.result
    finally:
        runs.kill_leftovers(outcome)


# -------------------------------------------------------------- E-l2only

def test_l2only_case_runs_evttask_without_the_producer(tmp_path):
    outcome = runs.run(tmp_path, mode="evt_object", case="E-l2only")
    try:
        runs.assert_clean(outcome, "completed", 0)
        assert_placed(outcome)
        started = commands(outcome)
        assert "producer" not in started
        assert started["mock"].endswith("/r_data/wl_l2only.yaml")
        assert outcome.result["tt_task_last_cpu_ok"] == "n/a"
    finally:
        runs.kill_leftovers(outcome)


def test_tree_kind_is_taken_when_every_log_is_complete(tmp_path):
    # Arrange: in series E only the producer header marks the new tree,
    # and here it comes about 1 s after the producer is ready
    mode = "evt_object,new_tree,late_header"

    # Act
    outcome = runs.run(tmp_path, mode=mode, case="E-norm")

    # Assert
    try:
        runs.assert_clean(outcome, "completed", 0)
        assert outcome.result["tree_kind"] == "new"
    finally:
        runs.kill_leftovers(outcome)


# ------------------------------------------- B-late: late_facts, late_keys

sys.path.insert(0, os.path.join(os.path.dirname(TESTS_DIR), "target-verify"))
import r_case_late as late  # noqa: E402  (path set above)

UNRES = "[main] Table applied with unresolved task(s): tt_task,cbs_task"
FOUND = "[main] Late binding: found tt_task; applying the stored table again"


def done(names):
    return f"[main] Late binding done: unresolved={names}"


def keys(lines, last_start):
    return dict(late.late_keys(late.late_facts(lines), last_start))


def test_found_before_unresolved_is_not_in_order():
    lines = [(10.0, FOUND), (11.0, UNRES), (12.0, done("-"))]

    assert keys(lines, 9.0)["late_order_ok"] == "0"


def test_done_with_names_left_is_not_the_end_of_late_binding():
    lines = [(10.0, UNRES), (12.0, FOUND), (12.1, done("cbs_task")),
             (13.0, FOUND), (13.1, done("tt_task"))]

    values = keys(lines, 11.0)

    assert values["late_done_unix"] == "n/a"
    assert values["late_order_ok"] == "0"


def test_done_line_before_the_last_start_is_not_taken():
    # Arrange: an earlier done line (a previous table), then the real one
    lines = [(10.0, UNRES), (10.5, FOUND), (10.6, done("-")),
             (12.0, FOUND), (12.5, done("-"))]

    # Act
    values = keys(lines, 11.0)

    # Assert
    assert values["late_done_unix"] == "12.500000"
    assert values["late_done_after_app_s"] == "1.500"
    assert values["late_order_ok"] == "1"
