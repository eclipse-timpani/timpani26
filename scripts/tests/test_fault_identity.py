# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Tests for the fault identity of the P1 tree (B5 of the tools order): the
timpani-o fault line names the task and carries the node time
(" node_time_ns=<n>", orchestrator_service.cpp handle_fault_info).
o_log_stats.py counts the BUDGET_EXCEED, DMISS and MIT_VIOLATION lines and
those that name the task and have a node time above 0, and records task
and last node time per type; r_summary.py judges check_fault_identity in
the overrun cases of series B and in series E on a new tree only.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import sys

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(TESTS_DIR), "target-verify"))
sys.path.insert(0, TESTS_DIR)

import o_log_stats as olog  # noqa: E402  (path set above)
import r_summary  # noqa: E402
import test_evt_stats as tev  # noqa: E402
import test_r_summary_b as tb  # noqa: E402
import test_r_summary_e as te  # noqa: E402


def fault(task, kind, node_time=None):
    line = (f"[Orchestrator] Fault from t26s2 task={task} type={kind} "
            "count=1 dmiss_count=0 current_limit=2")
    return line if node_time is None else f"{line} node_time_ns={node_time}"


def report(lines):
    text = olog.format_report("o.log", olog.collect(lines))
    return dict(line.split("=", 1) for line in text.splitlines())


# ------------------------------------------------------------ o_log_stats

def test_named_lines_with_node_time_are_counted_per_judged_type():
    # Arrange: DMISS, BUDGET_EXCEED, MIT_VIOLATION, and a WATCHDOG
    lines = [fault("cbs_task", 1, 11), fault("cbs_task", 2, 12),
             fault("cbs_task", 4, 14), fault("cbs_task", 3, 13)]

    # Act
    keys = report(lines)

    # Assert
    assert (keys["o_fault_identity_lines"], keys["o_fault_identity_ok"]) == \
        ("3", "3")


@pytest.mark.parametrize("line", [
    fault("3735928559", 2, 12),          # the decimal hash, no name
    fault("", 2, 12),                    # no task at all
    fault("cbs_task", 2, 0),             # no node time
    fault("cbs_task", 2)])               # old tree: no node_time_ns
def test_line_without_name_or_node_time_is_not_ok(line):
    keys = report([line])

    assert (keys["o_fault_identity_lines"], keys["o_fault_identity_ok"]) == \
        ("1", "0")


def test_task_and_last_node_time_are_recorded_per_type():
    keys = report([fault("cbs_task", 2, 12), fault("tt_task", 2, 22),
                   fault("cbs_task", 1, 31)])

    assert keys["o_fault_type_2_tasks"] == "cbs_task,tt_task"
    assert keys["o_fault_type_2_node_time_ns_last"] == "22"
    assert keys["o_fault_type_1_tasks"] == "cbs_task"
    assert keys["o_fault_type_4_tasks"] == "none"
    assert keys["o_fault_type_4_node_time_ns_last"] == "n/a"


# ---------------------------------------------------------------- summary

def identity(lines, ok):
    return {"o_fault_identity_lines": str(lines),
            "o_fault_identity_ok": str(ok),
            "o_fault_type_2_tasks": "cbs_task",
            "o_fault_type_2_node_time_ns_last": "1796600001100500000"}


@pytest.mark.parametrize("case", ["B-share", "B-lone-on"])
def test_overrun_b_case_on_new_tree_passes_when_every_line_is_named(
        tmp_path, case):
    values = tb.row_for(tmp_path, case, result={"tree_kind": "new"},
                        o=identity(1099, 1099))

    assert values["check_fault_identity"] == "pass"
    assert values["o_fault_type_2_tasks"] == "cbs_task"


def test_overrun_b_case_on_new_tree_fails_on_one_unnamed_line(tmp_path):
    values = tb.row_for(tmp_path, "B-share", result={"tree_kind": "new"},
                        o=identity(1099, 1098))

    assert values["check_fault_identity"] == "fail"


def test_old_tree_records_the_check_with_its_reason(tmp_path):
    values = tb.row_for(tmp_path, "B-share", result={"tree_kind": "old"},
                        o=identity(1099, 0))

    assert values["check_fault_identity"] == "record"
    assert values["reason_check_fault_identity"].startswith("old_tree")


def test_new_tree_without_fault_line_records_the_check(tmp_path):
    values = tb.row_for(tmp_path, "B-share", result={"tree_kind": "new"},
                        o=identity(0, 0))

    assert values["check_fault_identity"] == "record"
    assert values["reason_check_fault_identity"].startswith("no_fault")


def test_quiet_b_case_has_no_identity_check(tmp_path):
    values = tb.row_for(tmp_path, "B-smoke", result={"tree_kind": "new"})

    assert "check_fault_identity" not in values


def test_e_case_on_new_tree_judges_the_identity(tmp_path):
    runs = tmp_path / "r"
    run_dir = te.make_e_run(runs, "E-miss", result={"tree_kind": "new"})
    with open(run_dir / "o_stats.txt", "a") as out:
        out.write(tb.kv(identity(641, 640)))

    lines = r_summary.summary_lines("b1", runs, tmp_path / "r6_0", "E")
    fields = dict(part.split("=", 1) for part in lines[0].split())

    assert fields["check_fault_identity"] == "fail"



def e_row(tmp_path, case, result, o_keys):
    """A series E row; E-l2only is an E-norm run under the new name."""
    runs = tmp_path / "r"
    run_dir = te.make_e_run(runs, "E-norm" if case == "E-l2only" else case,
                            result=result)
    with open(run_dir / "o_stats.txt", "a") as out:
        out.write(tb.kv(o_keys))
    run_dir.rename(run_dir.with_name(run_dir.name.replace("E-norm", case)))
    lines = r_summary.summary_lines("b1", runs, tmp_path / "r6_0", "E")
    return dict(part.split("=", 1) for part in lines[0].split())


def test_case_without_fcw_apps_is_new_when_timpani_o_has_a_node_time(
        tmp_path):
    # Arrange: E-l2only has no FCW application, so tree_kind is unknown;
    # a node time in the timpani-o fault line is only on the P1 tree
    fields = e_row(tmp_path, "E-l2only", {"tree_kind": "unknown"},
                   identity(3, 2))

    # Assert
    assert fields["check_fault_identity"] == "fail"


def test_case_without_fcw_apps_and_without_node_time_is_a_record(tmp_path):
    keys = dict(identity(3, 0), o_fault_type_2_node_time_ns_last="n/a")

    fields = e_row(tmp_path, "E-l2only", {"tree_kind": "unknown"}, keys)

    assert fields["check_fault_identity"] == "record"


def test_old_tree_is_a_record_even_with_a_node_time(tmp_path):
    fields = e_row(tmp_path, "E-miss", {"tree_kind": "old"}, identity(3, 2))

    assert fields["check_fault_identity"] == "record"

# ------------------------------------------- evt_stats: named BUDGET_EXCEED

def test_named_budget_exceed_of_the_new_tree_is_not_an_l2_report():
    # Arrange: the P1 tree names the task of a BUDGET_EXCEED (a BPF fault)
    o_log = tev.O_LOG + "1796600009.000500 " + fault("cbs_task", 2, 99) + "\n"
    sink = tev.SINK + ("fault t=1796600009.001 workload_id=verify_wl_cbs "
                        "node_id=t26s2 task_name=cbs_task "
                        "type=BUDGET_EXCEED cumulative_dmiss=0 "
                        "type_value=2 count=1\n")

    # Act
    found = tev.facts(o=o_log, sink=sink)

    # Assert: the L2 keys stay those of the old tree (DMISS and MIT only)
    assert (found["o_l2_faults"], found["o_l2_other"]) == ("3", "0")
    assert (found["sink_l2_faults"], found["sink_l2_other"]) == ("3", "0")
    assert found["sink_faults_all"] == "5"
