# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Tests of the summary checks of the allowed-CPU check (r_summary_l2.py):
check_l2_not_bound and check_late_found_count in every case with cbs_task,
and the row of E-cpuset, which has the checks of E-norm plus check_l2_blocked and
check_l2_bound_after_move.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import sys

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(TESTS_DIR), "target-verify"))
sys.path.insert(0, TESTS_DIR)

import r_summary  # noqa: E402  (path set above)
import test_p1_rerun as tre  # noqa: E402
import test_r_case_cpuset as tc  # noqa: E402
import test_r_summary_b as tb  # noqa: E402
import test_r_summary_e as te  # noqa: E402
import test_r_summary_p1 as tp1  # noqa: E402

CPUSET_RESULT = {
    **tc.BLOCKED, "cpuset_cbs_allowed_proc": "0-1",
    "cpuset_move_start_unix": "998.500000",
    "cpuset_move_end_unix": "998.600000",
    "cpuset_found_before_move_lines": "0",
    "cpuset_found_unix": "999.900000",
    "cpuset_registered_unix": "1000.000000",
    "cpuset_done_unix": "1000.100000", "cpuset_done_after_move_s": "1.500",
    "cpuset_tt_dmiss_3s_before": "0", "cpuset_tt_dmiss_3s_after": "1"}
L2_ONLY_HERE = {"check_l2_blocked", "check_l2_bound_after_move"}
NOT_BOUND = "check_l2_not_bound"
FOUND = "check_late_found_count"


def cpuset_row(tmp_path, lines="1", found="1", **result):
    runs_dir = tmp_path / "r"
    run_dir = te.make_e_run(runs_dir, "E-norm",
                            result={**CPUSET_RESULT, **result},
                            n={"l2_not_bound_lines": lines,
                               "late_binding_found_lines": found})
    run_dir.rename(run_dir.with_name(run_dir.name.replace("E-norm",
                                                          "E-cpuset")))
    out = r_summary.summary_lines("b1", runs_dir, tmp_path / "r6_0", "E")
    return dict(part.split("=", 1) for part in out[0].split())


def test_good_cpuset_row_has_the_e_norm_checks_and_two_more(tmp_path):
    # Act
    fields = cpuset_row(tmp_path / "c")
    norm = te.row_of(tmp_path / "n", "E-norm")

    # Assert
    assert fields["case"] == "E-cpuset"
    assert "fail" not in te.checks(fields).values(), te.checks(fields)
    assert set(te.checks(fields)) - set(te.checks(norm)) == L2_ONLY_HERE
    assert set(te.checks(norm)) - set(te.checks(fields)) == set()
    assert {fields[name] for name in L2_ONLY_HERE | {NOT_BOUND, FOUND}} == \
        {"pass"}
    assert fields["missing"] == "none"
    assert fields["cpuset_tt_dmiss_3s_after"] == "1"
    assert fields["cpuset_done_after_move_s"] == "1.500"


@pytest.mark.parametrize("change, check", [
    ({"cpuset_not_bound_lines": "2"}, "check_l2_blocked"),
    ({"cpuset_found_lines": "1"}, "check_l2_blocked"),
    ({"cpuset_cbs_registered_lines": "1"}, "check_l2_blocked"),
    ({"cpuset_evt_activated_lines": "1"}, "check_l2_blocked"),
    ({"cpuset_cbs_policy": "7"}, "check_l2_blocked"),
    ({"cpuset_cbs_allowed": "0-2"}, "check_l2_blocked"),
    ({"cpuset_tt_policy": "0"}, "check_l2_blocked"),
    ({"cpuset_found_before_move_lines": "1"}, "check_l2_bound_after_move"),
    ({"cpuset_found_unix": "998.000000"}, "check_l2_bound_after_move"),
    ({"cpuset_done_unix": "1001.700000"}, "check_l2_bound_after_move")])
def test_broken_fact_fails_only_its_check(tmp_path, change, check):
    fields = cpuset_row(tmp_path, **change)

    failed = [k for k, v in te.checks(fields).items() if v == "fail"]
    assert failed == [check]


def test_missing_fact_fails_and_is_listed(tmp_path):
    fields = cpuset_row(tmp_path, cpuset_cbs_policy="n/a",
                        cpuset_done_unix="n/a")

    assert {fields[name] for name in L2_ONLY_HERE} == {"fail"}
    assert fields["missing"] == "cpuset_cbs_policy,cpuset_done_unix"


@pytest.mark.parametrize("lines", ["0", "2"])
def test_cpuset_run_needs_exactly_one_line(tmp_path, lines):
    assert cpuset_row(tmp_path, lines=lines)[NOT_BOUND] == "fail"


@pytest.mark.parametrize("lines, verdict", [("0", "pass"), ("1", "fail")])
def test_e_norm_must_show_no_line(tmp_path, lines, verdict):
    fields = te.row_of(tmp_path, "E-norm", n={"l2_not_bound_lines": lines})

    assert fields[NOT_BOUND] == verdict
    assert fields["l2_not_bound_lines"] == lines
    assert not L2_ONLY_HERE & set(fields)


@pytest.mark.parametrize("found", ["0", "2", "44"])
def test_cpuset_run_applies_the_table_again_exactly_once(tmp_path, found):
    fields = cpuset_row(tmp_path, found=found)

    failed = [k for k, v in te.checks(fields).items() if v == "fail"]
    assert failed == [FOUND]
    assert fields["late_binding_found_lines"] == found


@pytest.mark.parametrize("found, verdict", [("0", "pass"), ("1", "fail")])
def test_e_norm_must_not_apply_the_table_again(tmp_path, found, verdict):
    fields = te.row_of(tmp_path, "E-norm",
                       n={"late_binding_found_lines": found})

    assert fields[FOUND] == verdict


@pytest.mark.parametrize("found, verdict", [
    ("0", "fail"), ("1", "pass"), ("2", "pass"), ("3", "fail")])
def test_b_late_t_finds_its_two_tasks_in_one_or_two_scans(tmp_path, found,
                                                          verdict):
    assert tre.late_t_row(tmp_path, found=found)[FOUND] == verdict


@pytest.mark.parametrize("first, seconds", [
    ("1000.115000", "0.115"), ("n/a", "n/a")])
def test_time_of_the_first_dmiss_line_is_a_record(tmp_path, first, seconds):
    # Arrange: te.T_ACT, the activation, is 1000.0; one miss, no report
    fields = te.row_of(tmp_path, "E-norm", evt={
        "evt_cnt_missed": "1", "app_late": "1", "n_dmiss_first_unix": first})

    # Assert: the check stays as it is
    assert fields["check_evt_no_dmiss"] == "fail"
    assert fields["evt_first_dmiss_after_active_s"] == seconds


def test_b_late_t_must_show_no_line(tmp_path):
    good = tre.late_t_row(tmp_path / "g")
    assert good[NOT_BOUND] == "pass"

    run_dir = next((tmp_path / "g" / "r").iterdir())
    stats = run_dir / "n_stats.txt"
    stats.write_text(stats.read_text().replace("l2_not_bound_lines=0",
                                               "l2_not_bound_lines=1"))
    bad = tb.row(tb.summarise(tmp_path / "g"), "B-late-t")
    assert bad[NOT_BOUND] == "fail"


def test_b_late_and_the_other_cases_only_record_the_line(tmp_path):
    late = tp1.make_late_run(tmp_path / "l")
    miss = te.row_of(tmp_path / "m", "E-miss",
                     n={"l2_not_bound_lines": "1"})
    share = tb.row_for(tmp_path / "s", "B-share")

    assert [fields[NOT_BOUND] for fields in (late, miss, share)] == \
        ["record"] * 3
    assert [fields[FOUND] for fields in (late, miss, share)] == ["record"] * 3
    assert miss["l2_not_bound_lines"] == "1"
