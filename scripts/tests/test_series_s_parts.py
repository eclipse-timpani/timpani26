# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests of the series S parts of the runner modules: the source trees
and series S in r_config.py, the --tree and --series options of
r_case.py and r_series.py, the source commit and build keys of a tree in
r_precheck.py, and the series S run list with a fake r_case.py.

Series S runs B-share 20 times on one source tree ("pr" = the pinned
source, which was the PR #87 head when the series was run; "dev" =
develop_1.0 before PR #87) to count the TT stall; series B and E stay as
they are.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import dataclasses
import os
import shutil
import sys
from pathlib import Path

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(TESTS_DIR), "target-verify"))
sys.path.insert(0, os.path.join(TESTS_DIR, "r_fakes"))
sys.path.insert(0, TESTS_DIR)

import series_world as sw  # noqa: E402  (path set above)

import r_case  # noqa: E402
import r_config  # noqa: E402
import r_precheck  # noqa: E402
import r_series  # noqa: E402
import test_r_precheck as tp  # noqa: E402

CFG = r_config.DEFAULT_CONFIG
HOME = Path("/home/op")
PR_COMMIT = "4ae62c268b5609dea0d08afa5601bc981b5d2468"
DEV_COMMIT = "2487a6009725f7a22ecfbb4412e76690c7b2727c"


# ---------------------------------------------------------------- trees

def test_tree_table_has_the_pinned_and_the_old_develop_commits():
    pr = r_config.SOURCE_TREES["pr"]
    dev = r_config.SOURCE_TREES["dev"]

    assert (pr.commit, pr.commit7, pr.has_enq_last) == (
        PR_COMMIT, "4ae62c2", True)
    assert (dev.commit, dev.commit7, dev.has_enq_last) == (
        DEV_COMMIT, "2487a60", False)
    assert r_config.DEFAULT_TREE == "pr"
    assert pr.commit == r_config.CODE_COMMIT


def test_dev_tree_has_its_own_source_and_build_but_shares_the_rest():
    pr = r_config.paths_for(HOME)
    dev = r_config.paths_for(HOME, "dev")
    base = HOME / "t26s2"

    assert (dev.src, dev.build) == (base / "src-dev", base / "build-dev")
    assert (pr.src, pr.build) == (base / "src", base / "build")
    for name in ("tools_tree", "tools_dir", "data_dir", "runs", "out",
                 "lock", "series_lock", "venv_py", "venv_dir"):
        assert getattr(dev, name) == getattr(pr, name), name


def test_both_trees_take_the_example_programs_from_build_ex():
    base = HOME / "t26s2"

    assert r_config.paths_for(HOME).example == base / "build/ex"
    assert r_config.paths_for(HOME, "dev").example == base / "build/ex"


def test_trace_files_go_to_out_trace():
    assert r_config.paths_for(HOME, "dev").trace == HOME / "t26s2/out/trace"


def test_run_name_uses_the_short_commit_of_the_tree():
    assert r_config.run_name("a", "B-share", 7) == "a_4ae62c2_B-share_7"
    assert r_config.run_name("a", "B-share", 7, "dev") == \
        "a_2487a60_B-share_7"


# --------------------------------------------------------------- series

def test_series_s_is_b_share_twenty_times():
    runs = r_config.series_for(CFG, "b1", "S")

    assert r_config.S_REPS == 20
    assert runs == tuple(("B-share", rep) for rep in range(1, 21))


def test_series_b_and_e_and_series_of_case_stay_as_they_are():
    assert r_config.series_for(CFG, "b1") == (
        ("B-smoke", 1), ("B-share", 1), ("B-norm-on", 1), ("B-lone-on", 1))
    assert "S" not in r_config.SERIES_BY_NAME
    assert r_config.series_of_case("B-share") == "B"
    assert sorted(r_config.ALL_SERIES) == ["B", "D", "E", "S"]


@pytest.mark.parametrize("rep", [1, 2, 20])
def test_rep_1_to_20_of_b_share_is_allowed_in_series_s(rep):
    assert r_config.usage_error(CFG, "a", "B-share", rep, "S") is None
    assert r_config.usage_error(CFG, "a", "B-share", rep, "S", "dev") is None


@pytest.mark.parametrize("rep", [0, 21])
def test_rep_outside_1_to_20_is_refused_in_series_s(rep):
    assert r_config.usage_error(CFG, "a", "B-share", rep, "S") == \
        "rep must be 1..20 for case B-share in series S"


def test_series_b_keeps_rep_1_for_b_share():
    assert r_config.usage_error(CFG, "a", "B-share", 1) is None
    assert r_config.usage_error(CFG, "a", "B-share", 2) == \
        "rep must be 1..1 for case B-share"
    assert r_config.usage_error(CFG, "a", "B-share", 2, "B") == \
        "rep must be 1..1 for case B-share"


def test_series_s_refuses_another_case():
    assert r_config.usage_error(CFG, "a", "B-smoke", 1, "S") == \
        "case B-smoke is not in series S"


def test_dev_tree_is_only_for_series_s():
    assert r_config.usage_error(CFG, "a", "B-share", 1, None, "dev") == \
        "tree dev is only for series S"
    assert r_config.usage_error(CFG, "a", "B-share", 1, "S", "x") == \
        "unknown tree x"


def test_even_reps_of_series_s_are_traced():
    assert [r_config.is_traced(s, rep) for s, rep in (
        ("S", 1), ("S", 2), ("S", 20), (None, 2), ("B", 2))] == [
        False, True, True, False, False]


# ------------------------------------------------------------ r_case args

def test_case_arguments_default_to_tree_pr_and_no_series():
    args = r_case.parse_arguments(["--device", "a", "--case", "B-share",
                                   "--rep", "1"])

    assert (args.tree, args.series) == ("pr", None)


def test_case_arguments_take_tree_and_series_s():
    args = r_case.parse_arguments(["--device", "a", "--case", "B-share",
                                   "--rep", "4", "--series", "S",
                                   "--tree", "dev"])

    assert (args.rep, args.tree, args.series) == (4, "dev", "S")


def test_case_main_refuses_rep_2_without_series_s(capsys):
    code = r_case.main(["--device", "a", "--case", "B-share", "--rep", "2"])

    assert code == 2
    assert "rep must be 1..1" in capsys.readouterr().err


def test_case_main_refuses_a_tree_that_is_not_known(capsys):
    code = r_case.main(["--device", "a", "--case", "B-share", "--rep", "1",
                        "--series", "S", "--tree", "old"])

    assert code == 2


# ------------------------------------------------------------- prechecks

def s_input(tmp_path, tree):
    """A ready B-share run of series S on device a for one tree."""
    roots = r_config.Roots.under(tmp_path / "root")
    paths = r_config.paths_for(tmp_path / "home", tree)
    tp.make_roots(roots)
    tp.make_home(paths)
    shutil.move(str(paths.build / "ex"), str(paths.example))
    has_enq = r_config.SOURCE_TREES[tree].has_enq_last
    tp.write(paths.build / "n-off-norm/timpani-n", "#!/bin/sh\n", 0o755)
    tp.write(paths.build / "n-off-norm/CMakeCache.txt",
             "CONFIG_TRACE_BPF:BOOL=ON\nCONFIG_TRACE_BPF_EVENT:BOOL=OFF\n"
             + ("TIMPANI_SCX_ENQ_LAST:BOOL=OFF\n" if has_enq else "")
             + "TIMPANI_SCX_API:STRING=AUTO\n")
    tp.write(paths.tools_dir / "r_data/nodes_x86_one.yaml", "")
    tp.write(paths.src / ".git/HEAD",
             r_config.SOURCE_TREES[tree].commit + "\n")
    case = CFG.cases["B-share"]
    device = r_config.case_device(CFG.devices["a"], CFG.layouts["L-1"])
    return r_precheck.PrecheckInput(
        roots=roots, paths=paths, device=device, case=case,
        build=CFG.builds[case.build],
        run_dir=paths.runs / r_config.run_name("a", case.name, 2, tree),
        lock_acquired=True, euid=0, sudo_user="op",
        runner_affinity=frozenset(range(24)), self_dir=paths.tools_dir,
        which=lambda name: f"/usr/bin/{name}",
        venv_probe=lambda: r_precheck.ProbeResult(0, "1.86.0"),
        tree=r_config.SOURCE_TREES[tree])


@pytest.mark.parametrize("tree", ["pr", "dev"])
def test_ready_tree_passes_every_precheck(tmp_path, tree):
    assert r_precheck.run_prechecks(s_input(tmp_path, tree)) == ()


def test_dev_tree_at_the_pr_commit_is_refused(tmp_path):
    inp = s_input(tmp_path, "dev")
    tp.write(inp.paths.src / ".git/HEAD", PR_COMMIT + "\n")

    refusal = tp.only(inp)

    assert refusal.check_id == "source_commit"
    assert refusal.message.endswith(f"expected {DEV_COMMIT}")


def test_pr_tree_still_needs_the_enq_last_key(tmp_path):
    inp = s_input(tmp_path, "pr")
    tp.write(inp.paths.build / "n-off-norm/CMakeCache.txt",
             "CONFIG_TRACE_BPF:BOOL=ON\nCONFIG_TRACE_BPF_EVENT:BOOL=OFF\n"
             "TIMPANI_SCX_API:STRING=AUTO\n")

    refusal = tp.only(inp)

    assert refusal.check_id == "build_config"
    assert "TIMPANI_SCX_ENQ_LAST:BOOL=(missing)" in refusal.message


def test_dev_tree_needs_its_own_builds(tmp_path):
    inp = s_input(tmp_path, "dev")
    (inp.paths.build / "n-off-norm/timpani-n").unlink()

    refusal = tp.only(inp)

    assert refusal.check_id == "missing_file"
    assert "build-dev/n-off-norm/timpani-n" in refusal.message


def test_leftover_trace_instance_is_refused_when_trace_root_is_given(
        tmp_path):
    inp = s_input(tmp_path, "pr")
    trace_root = tmp_path / "root/sys/kernel/tracing"
    (trace_root / "instances/t26wake").mkdir(parents=True)

    assert r_precheck.run_prechecks(inp) == ()
    refusal = tp.only(dataclasses.replace(inp, trace_root=trace_root))

    assert refusal.check_id == "trace_instance_exists"
    assert "t26wake" in refusal.message


def test_no_tracefs_is_no_refusal(tmp_path):
    inp = dataclasses.replace(s_input(tmp_path, "pr"),
                              trace_root=tmp_path / "no/tracing")

    assert r_precheck.run_prechecks(inp) == ()


# ---------------------------------------------------------------- r_series

def run_series(tmp_path, series="S", tree="pr"):
    sw.build(tmp_path, "b1")
    deps, lines, _ = sw.deps(tmp_path, series=series, tree=tree)
    code = r_series.run_series("b1", deps)
    return code, lines


def case_lines(base):
    return (base / "shared" / "cases.txt").read_text().splitlines()


@pytest.mark.parametrize("tree,commit7", [("pr", "4ae62c2"),
                                          ("dev", "2487a60")])
def test_series_s_runs_b_share_20_times_and_forwards_tree_and_series(
        tmp_path, tree, commit7):
    code, lines = run_series(tmp_path, tree=tree)

    assert code == 0
    found = case_lines(tmp_path)
    assert len(found) == 20
    assert found[0] == \
        f"B-share 1 euid={os.geteuid()} args=--series S --tree {tree}"
    assert [line.split()[1] for line in found] == \
        [str(rep) for rep in range(1, 21)]
    runs = tmp_path / "home/t26s2/out/r"
    assert (runs / f"b1_{commit7}_B-share_20.console.txt").exists()
    summary = tmp_path / f"home/t26s2/out/summary_b1_S_{commit7}.txt"
    assert summary.read_text() == \
        f"summary runs=0 device=b1 args=--series S --tree {tree}\n"
    assert lines[-1] == "series_done exit=0"


def test_series_b_command_line_has_no_tree_or_series(tmp_path):
    code, _ = run_series(tmp_path, series="B")

    assert code == 0
    assert case_lines(tmp_path)[0] == f"B-smoke 1 euid={os.geteuid()}"


def test_series_s_stops_after_two_errors_in_a_row(tmp_path):
    sw.build(tmp_path, "b1")
    sw.plan(tmp_path, "B-share_3 1 error 1111", "B-share_4 1 error 1111")
    deps, lines, _ = sw.deps(tmp_path, series="S", tree="dev")

    code = r_series.run_series("b1", deps)

    assert code == 1
    assert len(case_lines(tmp_path)) == 4
    assert any("reason=two_errors_in_a_row" in line for line in lines)


def test_series_s_summary_names_do_not_meet():
    assert r_series.summary_name("b1", "S", "4ae62c2") == \
        "summary_b1_S_4ae62c2.txt"
    assert r_series.summary_name("b1", "S", "2487a60") == \
        "summary_b1_S_2487a60.txt"
    assert r_series.summary_name("b1", "B", "4ae62c2") == "summary_b1.txt"
    assert r_series.summary_name("b1", "E", "4ae62c2") == "summary_b1_E.txt"


def test_series_main_refuses_dev_for_series_b(capsys):
    assert r_series.main(["--device", "b1", "--tree", "dev"]) == 2
    assert capsys.readouterr().out.strip().endswith("series_done exit=2")


def test_series_main_accepts_series_s():
    parsed = r_series.parse_arguments(["--device", "a", "--series", "S",
                                       "--tree", "dev"])

    assert (parsed.device, parsed.series, parsed.tree) == ("a", "S", "dev")
