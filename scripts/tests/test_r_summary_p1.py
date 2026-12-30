# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Tests for the summary parts of the P1 tools order: checks whose meaning
changes with the new sample become records on a new tree (A4), the late
binding case B-late (C7) and the event-driven-only case E-l2only (C6).

The tree kind is the result.txt key tree_kind that the runner takes from
the application logs (r_case_ready.tree_kind); a run without it counts as
an old tree.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import sys

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(TESTS_DIR), "target-verify"))
sys.path.insert(0, TESTS_DIR)

import r_config  # noqa: E402  (path set above)
import r_summary  # noqa: E402
import test_r_summary as tr  # noqa: E402
import test_r_summary_b as tb  # noqa: E402
import test_r_summary_e as te  # noqa: E402

NEW = {"tree_kind": "new"}
# B-late: one unresolved line, then found, then done within 3 s of the
# start of the last application (C7).
LATE_OK = {"late_table_applied_ok": "1", "late_unresolved_lines": "1",
           "late_found_lines": "2", "late_order_ok": "1",
           "late_done_after_app_s": "1.200"}


# -------------------------------------------- A4: records on a new tree

def test_b_sink_check_is_record_on_new_tree_with_its_reason(tmp_path):
    # Arrange: the sink also got 5 L2 Event reports
    values = tb.row_for(tmp_path, "B-share", result=NEW, sink=1104)

    # Assert
    assert values["check_sink_faults"] == "record"
    assert values["reason_check_sink_faults"].startswith("new_tree")


def test_b_sink_check_still_fails_on_old_tree(tmp_path):
    values = tb.row_for(tmp_path, "B-share", sink=1104)

    assert values["check_sink_faults"] == "fail"
    assert "reason_check_sink_faults" not in values


def test_r2b_skipped_frames_are_record_on_new_tree(tmp_path):
    # Arrange
    runs = tmp_path / "r"
    tr.make_run(runs, "b1_a912c6b_R2-b_1", result=NEW,
                a={"processed_skipped": "7"})
    tr.make_run(runs, "b1_a912c6b_R2-b_2", a={"processed_skipped": "7"})

    # Act
    lines = tr.summarise(tmp_path)

    # Assert
    new = tr.row(lines, "b1_a912c6b_R2-b_1")
    assert new["check_processed_skipped"] == "record"
    assert "queue" in new["reason_check_processed_skipped"]
    assert tr.row(lines, "b1_a912c6b_R2-b_2")["check_processed_skipped"] \
        == "fail"


def test_tree_kind_is_recorded_in_b_and_e_rows(tmp_path):
    values = tb.row_for(tmp_path, "B-smoke", result=NEW)

    assert values["tree_kind"] == "new"


# ------------------------------------------------------------ C7: B-late

def make_late_run(tmp_path, **result):
    run_dir = tb.make_b_run(tmp_path / "r", "B-norm-on",
                            result={**NEW, **LATE_OK, **result})
    late = run_dir.with_name(run_dir.name.replace("B-norm-on", "B-late"))
    run_dir.rename(late)
    return tb.row(tb.summarise(tmp_path), "B-late")


def test_healthy_late_run_passes_the_late_and_normal_checks(tmp_path):
    values = make_late_run(tmp_path)

    assert tb.has_no_fail(values), tb.checks_of(values)
    for name in ("check_late_binding", "check_late_table_applied",
                 "check_no_fault", "check_no_throttle", "check_frames"):
        assert values[name] == "pass", name
    assert values["late_done_after_app_s"] == "1.200"


@pytest.mark.parametrize("change, check", [
    ({"late_done_after_app_s": "3.500"}, "check_late_binding"),
    ({"late_done_after_app_s": "-0.100"}, "check_late_binding"),
    ({"late_unresolved_lines": "2"}, "check_late_binding"),
    ({"late_found_lines": "0"}, "check_late_binding"),
    ({"late_order_ok": "0"}, "check_late_binding"),
    ({"late_table_applied_ok": "0"}, "check_late_table_applied")])
def test_late_check_fails_on_each_broken_condition(tmp_path, change, check):
    assert make_late_run(tmp_path, **change)[check] == "fail"


def test_series_b_summary_lists_the_late_run(tmp_path):
    make_late_run(tmp_path)

    lines = r_summary.summary_lines("b1", tmp_path / "r", tmp_path / "r6_0",
                                    "B")

    assert lines[0].split()[1] == "case=B-late"


# ---------------------------------------------------------- C6: E-l2only

def make_l2only_run(tmp_path):
    runs = tmp_path / "r"
    # cbs_task registered on the CPU of the table and pinned there (L-1)
    run_dir = te.make_e_run(runs, "E-norm", result={
        "tt_task_last_cpu_ok": "n/a", "tt_task_migrations_delta": "n/a",
        "n_cbs_cpu": "3", **{f"cbs_task_expected_cpus_S{k}": "3"
                             for k in range(4)}})
    run_dir.rename(run_dir.with_name(run_dir.name.replace("E-norm",
                                                          "E-l2only")))
    lines = r_summary.summary_lines("b1", runs, tmp_path / "r6_0", "E")
    return dict(part.split("=", 1) for part in lines[0].split())


def test_l2only_run_has_the_e_norm_checks_and_no_tt_judgement(tmp_path):
    fields = make_l2only_run(tmp_path)

    assert fields["case"] == "E-l2only"
    assert fields["check_evt_no_dmiss"] == "pass"
    assert fields["check_tt_last_cpu"] == "record"
    assert "no_tt_task" in fields["reason_check_tt_last_cpu"]
    assert fields["missing"] == "none"
    assert "fail" not in te.checks(fields).values()


def test_new_cases_are_outside_the_run_order_of_their_series():
    for series in ("B", "E"):
        cases = [case for case, _ in r_config.SERIES_BY_NAME[series]]
        assert "B-late" not in cases and "E-l2only" not in cases
    assert r_config.series_of_case("B-late") == "B"
    assert r_config.series_of_case("E-l2only") == "E"
