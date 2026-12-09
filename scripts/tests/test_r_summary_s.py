# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/r_summary_s.py and the series S hook
of r_summary.py: one row per series S run of one tree, the stall rule
check_no_stall with the values measured in the three-round run of PR #87
(normal: period 20.06-20.11 ms, TT wait 6.8-15 ms; stall: 239.99 ms /
232.1 ms and 259.99 ms / 254.7 ms) and the stall_summary line.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import sys

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(TESTS_DIR), "target-verify"))

import r_summary  # noqa: E402  (path set above)
import r_summary_s  # noqa: E402

NORMAL = [("20.06", "6.801"), ("20.11", "15.000"), ("20.08", "11.705")]
STALL = [("239.99", "232.091"), ("259.99", "254.668")]
SAVED_DIR = "$HOME/t26s2/out/trace"


def make_run(runs, name, rep, period="20.08", wait="10.0", dmiss="0",
             tree="pr", series="S", result="completed", trace="off",
             cut="none", extra_r=(), drop=()):
    run_dir = runs / name
    run_dir.mkdir(parents=True)
    r_keys = {"series": series, "tree": tree, "rep": str(rep),
              "placement_S0_ok": "1", "placement_S1_ok": "1",
              "placement_S2_ok": "1", "placement_S3_ok": "1",
              "tt_wait_ms_s1_s3": wait, "trace": trace, "trace_cut": cut,
              "result": result}
    if trace == "on":                   # a good trace is saved
        r_keys["trace_dir"] = SAVED_DIR
    r_keys.update(dict(extra_r))
    n_keys = {"tt_dmiss_lines_in_window": dmiss,
              "be_gap_ms_max_in_window": "20.010",
              "faults_forwarded_without_dmiss": "1598"}
    a_keys = {"p_frames": "3000", "p_period_ms_max": period}
    for keys, file in ((r_keys, "result.txt"), (n_keys, "n_stats.txt"),
                       (a_keys, "app_stats.txt")):
        lines = [f"{k}={v}" for k, v in keys.items() if k not in drop]
        (run_dir / file).write_text("\n".join(lines) + "\n")
    return run_dir


def fields(line):
    return dict(part.split("=", 1) for part in line.split())


# ------------------------------------------------------------- the rule

@pytest.mark.parametrize("period,wait", NORMAL)
def test_measured_normal_runs_pass_the_stall_rule(period, wait):
    assert r_summary_s.no_stall(period, wait, "0") is True


@pytest.mark.parametrize("period,wait", STALL)
def test_measured_stalls_fail_the_stall_rule(period, wait):
    assert r_summary_s.no_stall(period, wait, "0") is False


@pytest.mark.parametrize("period,wait,dmiss", [
    ("40.00", "10.0", "0"), ("20.08", "100.0", "0"), ("20.08", "10.0", "1"),
    ("39.99", "99.9", "0")])
def test_rule_limits(period, wait, dmiss):
    expected = (period, wait, dmiss) == ("39.99", "99.9", "0")

    assert r_summary_s.no_stall(period, wait, dmiss) is expected


def test_verdict_of_values_fails_on_a_missing_value():
    assert r_summary_s.no_stall_verdict(
        {"p_period_ms_max": "20.08", "tt_wait_ms_s1_s3": "6.8",
         "tt_dmiss_lines_in_window": "0"}) is True
    assert r_summary_s.no_stall_verdict(
        {"p_period_ms_max": "20.08", "tt_wait_ms_s1_s3": "n/a",
         "tt_dmiss_lines_in_window": "0"}) is False
    assert r_summary_s.no_stall_verdict({}) is False


# ---------------------------------------------------------------- rows

def test_one_row_per_series_s_run_of_the_tree_in_rep_order(tmp_path):
    runs = tmp_path / "r"
    make_run(runs, "b1_e15c350_B-share_2", 2, *STALL[0], trace="on",
             cut="gap")
    make_run(runs, "b1_e15c350_B-share_1", 1, *NORMAL[0])
    make_run(runs, "b1_e15c350_B-share_10", 10, *NORMAL[1])

    lines = r_summary_s.summary_lines("b1", runs, "pr")

    rows = [fields(line) for line in lines[:-1]]
    assert [row["rep"] for row in rows] == ["1", "2", "10"]
    assert rows[1] == {
        "run": "b1_e15c350_B-share_2", "tree": "pr", "commit": "e15c350",
        "rep": "2", "result": "completed", "trace": "on",
        "check_no_stall": "fail", "p_frames": "3000",
        "p_period_ms_max": "239.99", "tt_wait_ms_s1_s3": "232.091",
        "tt_dmiss_lines_in_window": "0", "be_gap_ms_max_in_window": "20.010",
        "be_count": "1598", "placement": "1111", "trace_cut": "gap",
        "missing": "none"}
    assert rows[0]["check_no_stall"] == "pass"


def test_filter_selects_exactly_the_series_s_runs_of_the_tree(tmp_path):
    runs = tmp_path / "r"
    make_run(runs, "b1_e15c350_B-share_1", 1)
    make_run(runs, "b1_e15c350_B-share_3", 3)
    make_run(runs, "b1_2487a60_B-share_3", 3, tree="dev")
    make_run(runs, "b1_e15c350_B-share_4", 4, series="B")   # not series S
    make_run(runs, "b1_e15c350_B-smoke_1", 1)
    make_run(runs, "a_e15c350_B-share_5", 5)
    make_run(runs, "b1_e15c350_B-share_21", 21)
    (runs / "b1_e15c350_B-share_7.console.txt").write_text("x\n")

    pr = r_summary_s.summary_lines("b1", runs, "pr")
    dev = r_summary_s.summary_lines("b1", runs, "dev")

    assert [fields(line)["run"] for line in pr[:-1]] == [
        "b1_e15c350_B-share_1", "b1_e15c350_B-share_3"]
    assert [fields(line)["run"] for line in dev[:-1]] == [
        "b1_2487a60_B-share_3"]


def test_missing_key_fails_the_check_and_is_listed(tmp_path):
    runs = tmp_path / "r"
    make_run(runs, "b1_e15c350_B-share_1", 1, drop=("tt_wait_ms_s1_s3",))

    row = fields(r_summary_s.summary_lines("b1", runs, "pr")[0])

    assert row["check_no_stall"] == "fail"
    assert row["missing"] == "tt_wait_ms_s1_s3"
    assert row["tt_wait_ms_s1_s3"] == "n/a"


# ------------------------------------------------------------- summary

def test_stall_summary_counts_stalls_traced_and_untraced(tmp_path):
    runs = tmp_path / "r"
    make_run(runs, "a_2487a60_B-share_1", 1, *NORMAL[0], tree="dev")
    make_run(runs, "a_2487a60_B-share_2", 2, *STALL[0], tree="dev",
             trace="on", cut="gap")
    make_run(runs, "a_2487a60_B-share_3", 3, *STALL[1], tree="dev")
    make_run(runs, "a_2487a60_B-share_4", 4, *NORMAL[1], tree="dev",
             trace="on", cut="ref")
    make_run(runs, "a_2487a60_B-share_5", 5, tree="dev", result="error",
             drop=("tt_wait_ms_s1_s3",))

    last = r_summary_s.summary_lines("a", runs, "dev")[-1]

    assert last == ("stall_summary tree=dev commit=2487a60 runs=5 "
                    "completed=4 stalls=2 stalls_traced=1 stalls_untraced=1 "
                    "max_period_ms=259.99 max_tt_wait_ms=254.668")


def test_stall_is_traced_only_when_its_trace_was_saved(tmp_path):
    # trace=failed covers a set-up failure (nothing recorded) as well as a
    # failed end marker (trace saved): only trace_dir tells them apart.
    runs = tmp_path / "r"
    make_run(runs, "b1_e15c350_B-share_2", 2, *STALL[0], trace="failed")
    make_run(runs, "b1_e15c350_B-share_4", 4, *STALL[1], trace="failed",
             extra_r=(("trace_dir", SAVED_DIR),))

    last = fields(r_summary_s.summary_lines("b1", runs, "pr")[-1]
                  .split(" ", 1)[1])

    assert (last["stalls"], last["stalls_traced"],
            last["stalls_untraced"]) == ("2", "1", "1")


def test_stall_summary_of_no_run(tmp_path):
    (tmp_path / "r").mkdir()

    assert r_summary_s.summary_lines("a", tmp_path / "r", "pr") == [
        "stall_summary tree=pr commit=e15c350 runs=0 completed=0 stalls=0 "
        "stalls_traced=0 stalls_untraced=0 max_period_ms=n/a "
        "max_tt_wait_ms=n/a"]


# ---------------------------------------------------------------- hook

def test_r_summary_series_s_prints_the_s_rows(tmp_path, capsys):
    runs = tmp_path / "r"
    make_run(runs, "b2_2487a60_B-share_1", 1, tree="dev")

    code = r_summary.main(["--device", "b2", "--series", "S", "--tree",
                           "dev", "--runs-dir", str(runs)])

    out = capsys.readouterr().out.splitlines()
    assert code == 0
    assert out[0].startswith("run=b2_2487a60_B-share_1 tree=dev ")
    assert out[-1].startswith("stall_summary tree=dev commit=2487a60 runs=1")


def test_r_summary_refuses_tree_dev_without_series_s(tmp_path, capsys):
    code = r_summary.main(["--device", "b2", "--tree", "dev",
                           "--runs-dir", str(tmp_path)])

    assert code == 2
