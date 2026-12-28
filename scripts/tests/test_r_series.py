# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Tests for scripts/target-verify/r_series.py (runner.md 7): the R6-0 loop
over old stage-1 files, the order of the runs, the operator rules per exit
code, the smoke rule (C-2), the outer time limit, signal forwarding and the
last line "series_done exit=<n>".

A fake r_case.py (scripts/tests/r_fakes/fake_r_case.py) in a fake tools
directory follows a plan file: exit code, result and placement flags per
run. Time limits are short.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import fcntl
import os
import signal
import subprocess
import sys
import time
import shutil
from pathlib import Path

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TESTS_DIR, "r_fakes"))

import pytest  # noqa: E402

import series_world as sw  # noqa: E402  (path set above)

import r_config  # noqa: E402
import r_series  # noqa: E402

B1_SERIES = r_config.series_for(sw.fw.short_config(), "b1")
HARNESS = os.path.join(TESTS_DIR, "r_fakes", "series_harness.py")


@pytest.fixture
def with_r6_0(monkeypatch):
    """R6-0 switched back on (bundle B C7 keeps its code and tests)."""
    monkeypatch.setattr(r_series, "RUN_R6_0", True)


def run(tmp_path, *plan, gpdata=(), device="b1", **overrides):
    sw.build(tmp_path, device, gpdata)
    if plan:
        sw.plan(tmp_path, *plan)
    deps, lines, calls = sw.deps(tmp_path, **overrides)
    code = r_series.run_series(device, deps)
    return code, lines, calls


def events(lines, name):
    return [line for line in lines if line.split()[0] == name]


def value(line, key):
    return dict(part.split("=", 1) for part in line.split()[1:])[key]


def test_series_runs_r6_0_before_smoke_when_switched_on(tmp_path,
                                                        with_r6_0):
    code, lines, _ = run(tmp_path, gpdata=("b1-s9-tt/s9-r1-base",))
    first_run = next(i for i, line in enumerate(lines)
                     if line.startswith("run_start"))
    r6_0 = [i for i, line in enumerate(lines) if line.startswith("r6_0")]
    assert code == 0
    assert r6_0 and max(r6_0) < first_run
    assert value(lines[first_run], "case") == "B-smoke"


def test_series_makes_no_r6_0_call_by_default(tmp_path):
    # Act
    code, lines, calls = run(tmp_path, gpdata=("b1-s9-tt/s9-r1-base",))

    # Assert
    assert code == 0
    assert calls == []
    assert not [line for line in lines if line.startswith("r6_0")]
    assert value(events(lines, "run_start")[0], "case") == "B-smoke"


def test_series_preflight_passes_with_only_out_r(tmp_path):
    # Arrange
    sw.build(tmp_path)
    (tmp_path / "home/t26s2/out/r6_0").rmdir()
    deps, lines, _ = sw.deps(tmp_path)

    # Act
    code = r_series.run_series("b1", deps)

    # Assert
    assert code == 0
    assert not events(lines, "series_stop")
    assert len(events(lines, "run_end")) == len(B1_SERIES)


def test_r6_0_skips_run_with_zero_or_two_gpdata_files(tmp_path, with_r6_0):
    code, lines, calls = run(tmp_path, gpdata=("b1-s9-tt/s9-r1-base:2",
                                               "b1-s9-tt/s9-r2-base"))
    r6_0 = events(lines, "r6_0")
    skipped = [line for line in r6_0 if "skipped=1" in line]
    assert any("run=s9-r1-base files=2 skipped=1" in line
               for line in skipped)
    assert any("run=s9-r1-verify files=0 skipped=1" in line
               for line in skipped)
    assert len(calls) == 1
    assert events(lines, "r6_0_done") == [
        events(lines, "r6_0_done")[0]]
    assert value(events(lines, "r6_0_done")[0], "items") == "1"
    assert code == 0


def test_r6_0_uses_cbs_mode_only_for_both_and_bpfstats_sets(tmp_path,
                                                            with_r6_0):
    _, lines, calls = run(tmp_path, gpdata=("b1-s9-tt/s9-r1-base",
                                            "b1-s9-both/s9-r1-base"))
    modes = sorted((argv[2].split("/")[-3], argv[argv.index("--mode") + 1])
                   for argv, _ in calls)
    assert modes == [("b1-s9-both", "cbs"), ("b1-s9-both", "tt"),
                     ("b1-s9-tt", "tt")]
    argv = calls[0][0]
    assert argv[argv.index("--discard-s") + 1] == "10"
    out = tmp_path / "home/t26s2/out/r6_0/b1-s9-both_s9-r1-base_cbs.txt"
    assert out.read_text() == "result=ok mode=cbs\n"


def test_r6_0_bpfstats_runs_only_on_x86(tmp_path, with_r6_0):
    _, lines, calls = run(tmp_path, device="a",
                          gpdata=("bpfstats-runs/s9-r1-base",
                                  "bpfstats-runs/s9-r3-base"))
    assert [argv[argv.index("--mode") + 1] for argv, _ in calls] == [
        "tt", "cbs"]
    assert not any("set=bpfstats-runs run=s9-r3-base" in line
                   for line in lines)


def test_r6_0_never_overwrites_an_output(tmp_path, with_r6_0):
    sw.build(tmp_path, "b1", ("b1-s9-tt/s9-r1-base",))
    out = tmp_path / "home/t26s2/out/r6_0/b1-s9-tt_s9-r1-base_tt.txt"
    out.write_text("old\n")
    deps, lines, calls = sw.deps(tmp_path)
    r_series.run_series("b1", deps)
    assert out.read_text() == "old\n"
    assert calls == []
    assert any("skipped=exists" in line for line in lines)


def test_r6_0_runs_gpdata_events_as_sudo_user(tmp_path, with_r6_0):
    _, _, calls = run(tmp_path, gpdata=("b1-s9-tt/s9-r1-base",))
    assert calls[0][1] == sw.fw.SUDO_IDS


def test_r6_0_errors_do_not_stop_the_series(tmp_path, with_r6_0):
    sw.build(tmp_path, "b1", ())
    bad = tmp_path / "home/verify-53-v3/logs/b1-s9-tt/s9-r1-base"
    bad.mkdir(parents=True)
    (bad / "bad.gpdata").write_text("x\n")
    deps, lines, _ = sw.deps(tmp_path)
    code = r_series.run_series("b1", deps)
    done = events(lines, "r6_0_done")[0]
    assert value(done, "errors") == "1"
    assert code == 0
    assert len(events(lines, "run_end")) == len(B1_SERIES)
    assert any("exit=1" in line for line in events(lines, "r6_0"))


def test_series_runs_every_case_in_order_when_all_exit_0(tmp_path):
    code, lines, _ = run(tmp_path)
    assert code == 0
    assert sw.cases_run(tmp_path) == [f"{c} {r}" for c, r in B1_SERIES]
    assert lines[-1] == "series_done exit=0"
    starts = events(lines, "run_start")
    assert value(starts[0], "index") == f"1/{len(B1_SERIES)}"


def test_series_runs_the_four_b_cases_with_one_rep(tmp_path):
    run(tmp_path)
    assert sw.cases_run(tmp_path) == ["B-smoke 1", "B-share 1",
                                      "B-norm-on 1", "B-lone-on 1"]


def test_series_continues_after_one_exit_1(tmp_path):
    code, lines, _ = run(tmp_path, "B-share_1 1 setup_failed 1nnn")
    assert code == 0
    assert len(events(lines, "run_end")) == len(B1_SERIES)


def test_series_stops_after_two_exit_1_in_a_row_with_exit_1(tmp_path):
    code, lines, _ = run(tmp_path, "B-share_1 1 setup_failed 1nnn",
                         "B-norm-on_1 1 error 1111")
    assert code == 1
    assert sw.cases_run(tmp_path)[-1] == "B-norm-on 1"
    stop = events(lines, "series_stop")[0]
    assert value(stop, "reason") == "two_errors_in_a_row"
    assert lines[-1] == "series_done exit=1"


def test_series_resets_the_error_count_after_exit_0(tmp_path):
    code, lines, _ = run(tmp_path, "B-share_1 1 error 1111",
                         "B-lone-on_1 1 error 1111")
    assert code == 0
    assert len(events(lines, "run_end")) == len(B1_SERIES)


def test_series_stops_on_exit_3_with_exit_3(tmp_path):
    code, lines, _ = run(tmp_path, "B-norm-on_1 3 none nnnn")
    assert code == 3
    assert value(events(lines, "series_stop")[0], "reason") == \
        "case_not_started"
    end = events(lines, "run_end")[-1]
    assert value(end, "result") == "n/a"
    assert value(end, "placement") == "nnnn"


def test_series_stops_on_exit_4_with_exit_4(tmp_path):
    code, lines, _ = run(tmp_path, "B-norm-on_1 4 completed 1111")
    assert code == 4
    assert value(events(lines, "series_stop")[0], "reason") == "dirty"
    assert sw.cases_run(tmp_path)[-1] == "B-norm-on 1"


def test_series_stops_on_exit_2_with_exit_2(tmp_path):
    code, lines, _ = run(tmp_path, "B-share_1 2 none nnnn")
    assert code == 2
    assert value(events(lines, "series_stop")[0], "reason") == "case_usage"


def test_series_stops_with_exit_4_when_smoke_placement_fails(tmp_path):
    code, lines, _ = run(tmp_path, "B-smoke_1 0 completed 1101")
    assert code == 4
    assert value(events(lines, "series_stop")[0], "reason") == \
        "smoke_failed"
    assert sw.cases_run(tmp_path) == ["B-smoke 1"]


def test_series_stops_with_exit_4_when_smoke_is_not_completed(tmp_path):
    code, lines, _ = run(tmp_path, "B-smoke_1 0 exited_early 1111")
    assert code == 4
    assert value(events(lines, "series_stop")[0], "reason") == \
        "smoke_failed"


def test_smoke_rule_does_not_fire_for_b_norm_on(tmp_path):
    code, lines, _ = run(tmp_path, "B-norm-on_1 0 completed 1101")
    assert code == 0
    assert not events(lines, "series_stop")
    assert len(events(lines, "run_end")) == len(B1_SERIES)


@pytest.mark.parametrize("extra", ["registered_tids_ok=0",
                                   "scx_changes_before_stop=1",
                                   "-registered_tids_ok",
                                   "-scx_changes_before_stop",
                                   "registered_tids_ok=n/a"])
def test_series_stops_with_exit_4_when_smoke_tids_or_scx_are_not_clean(
        tmp_path, extra):
    # Act
    code, lines, _ = run(tmp_path, f"B-smoke_1 0 completed 1111 {extra}")

    # Assert
    assert code == 4
    assert value(events(lines, "series_stop")[0], "reason") == \
        "smoke_failed"
    assert sw.cases_run(tmp_path) == ["B-smoke 1"]


def test_smoke_constant_names_the_b_smoke():
    assert r_series.SMOKE_CASES[0] == "B-smoke"


def test_rule_needs_registered_tids_and_a_stable_scheduler_for_smoke():
    good = r_series.RunEnd(0, "completed", "none", "1111", "1", "0")

    assert r_series.rule("B-smoke", good, 0) == (None, 0)
    for bad in (r_series.RunEnd(0, "completed", "none", "1111", "0", "0"),
                r_series.RunEnd(0, "completed", "none", "1111", "1", "1"),
                r_series.RunEnd(0, "completed", "none", "1111", "n/a",
                                "n/a")):
        assert r_series.rule("B-smoke", bad, 0) == (
            ("smoke_failed", 4), 0)
        assert r_series.rule("B-share", bad, 0) == (None, 0)


def test_run_end_of_reads_registered_tids_and_scx_changes():
    end = r_series.run_end_of(0, {"result": "completed",
                                  "registered_tids_ok": "1",
                                  "scx_changes_before_stop": "0"})
    missing = r_series.run_end_of(0, {"result": "completed"})

    assert (end.registered_tids_ok, end.scx_changes_before_stop) == (
        "1", "0")
    assert (missing.registered_tids_ok, missing.scx_changes_before_stop) \
        == ("n/a", "n/a")


def test_series_kills_a_case_that_passes_the_outer_limit(tmp_path):
    code, lines, _ = run(tmp_path, "B-smoke_1 sleep", outer_margin_s=0.5)
    assert code == 4
    assert value(events(lines, "series_stop")[0], "reason") == \
        "case_timeout"
    end = events(lines, "run_end")[0]
    assert value(end, "exit") == "4"
    assert value(end, "result") == "interrupted"


def test_series_refuses_when_out_r_is_missing(tmp_path):
    sw.build(tmp_path)
    (tmp_path / "home/t26s2/out/r").rmdir()
    deps, lines, _ = sw.deps(tmp_path)
    code = r_series.run_series("b1", deps)
    assert code == 3
    assert "reason=missing_dir path=$HOME/t26s2/out/r" in lines[-2]
    assert lines[-1] == "series_done exit=3"


def test_series_refuses_when_out_r6_0_is_missing_with_r6_0_on(tmp_path,
                                                              with_r6_0):
    sw.build(tmp_path)
    (tmp_path / "home/t26s2/out/r6_0").rmdir()
    deps, lines, _ = sw.deps(tmp_path)
    code = r_series.run_series("b1", deps)
    assert code == 3
    assert "reason=missing_dir path=$HOME/t26s2/out/r6_0" in lines[-2]
    assert lines[-1] == "series_done exit=3"


def test_series_refuses_when_not_root(tmp_path):
    sw.build(tmp_path)
    deps, lines, _ = sw.deps(tmp_path, euid=1000)
    assert r_series.run_series("b1", deps) == 3
    assert "reason=not_root" in lines[-2]


def test_series_refuses_when_series_lock_is_held(tmp_path):
    paths = sw.build(tmp_path)
    fd = os.open(paths.series_lock, os.O_RDWR | os.O_CREAT, 0o644)
    holder = subprocess.Popen(
        [sys.executable, "-c",
         "import fcntl, os, sys, time\n"
         "fd = os.open(sys.argv[1], os.O_RDWR)\n"
         "fcntl.flock(fd, fcntl.LOCK_EX)\n"
         "print('held', flush=True); time.sleep(60)\n",
         str(paths.series_lock)], stdout=subprocess.PIPE)
    os.close(fd)
    assert holder.stdout.readline() == b"held\n"
    try:
        deps, lines, _ = sw.deps(tmp_path)
        code = r_series.run_series("b1", deps)
    finally:
        holder.kill()
        holder.wait()
    assert code == 3
    assert "reason=series_lock_held" in lines[-2]
    assert sw.cases_run(tmp_path) == []


def test_series_refuses_when_console_file_exists(tmp_path):
    paths = sw.build(tmp_path)
    (paths.runs / "b1_4ae62c2_B-smoke_1.console.txt").write_text("old\n")
    deps, lines, _ = sw.deps(tmp_path)
    assert r_series.run_series("b1", deps) == 3
    assert value(events(lines, "series_stop")[0], "reason") == \
        "console_exists"


def test_series_writes_summary_file_and_last_line_series_done(tmp_path):
    chowned = []
    code, lines, _ = run(tmp_path, chown=lambda p, u, g: chowned.append(p))
    summary = tmp_path / "home/t26s2/out/summary_b1.txt"
    assert summary.read_text() == "summary runs=0 device=b1\n"
    line = events(lines, "summary")[0]
    assert value(line, "exit") == "0"
    assert value(line, "out") == "$HOME/t26s2/out/summary_b1.txt"
    assert summary in chowned
    console = tmp_path / "home/t26s2/out/r/b1_4ae62c2_B-smoke_1.console.txt"
    assert console in chowned
    assert "fake r_case B-smoke 1" in console.read_text()
    assert lines[-1] == "series_done exit=0"
    assert code == 0


def test_series_skips_summary_when_file_exists(tmp_path):
    sw.build(tmp_path)
    (tmp_path / "home/t26s2/out/summary_b1.txt").write_text("old\n")
    deps, lines, _ = sw.deps(tmp_path)
    r_series.run_series("b1", deps)
    assert "summary skipped=exists" in lines
    assert (tmp_path / "home/t26s2/out/summary_b1.txt").read_text() == \
        "old\n"


def test_series_last_line_is_series_done_after_internal_error(tmp_path):
    def broken_chown(path, uid, gid):
        raise RuntimeError("chown broke")

    code, lines, _ = run(tmp_path, chown=broken_chown)
    assert lines[-1] == "series_done exit=1"
    assert any(line.startswith("series_error ") and
               "RuntimeError: chown broke" in line for line in lines)
    assert code == 1


def test_series_usage_error_exits_2_with_series_done(capsys):
    assert r_series.main(["--device", "zz"]) == 2
    assert capsys.readouterr().out.splitlines()[-1] == "series_done exit=2"
    assert r_series.main([]) == 2


def test_run_end_line_reports_placement_flags_and_result(tmp_path):
    _, lines, _ = run(tmp_path, "B-share_1 0 exited_early 11n0")
    end = [line for line in events(lines, "run_end")
           if value(line, "case") == "B-share"][0]
    assert value(end, "exit") == "0"
    assert value(end, "result") == "exited_early"
    assert value(end, "reason") == "fake"
    assert value(end, "placement") == "11n0"
    assert value(end, "console").endswith(
        "b1_4ae62c2_B-share_1.console.txt")
    assert value(end, "console").startswith("$HOME/")


def test_placement_flags_of_result_values():
    values = {"placement_S0_ok": "1", "placement_S1_ok": "0",
              "placement_S2_ok": "n/a"}
    assert r_series.placement_flags(values) == "10nn"


def test_series_forwards_sigterm_to_running_case_and_ends_with_exit_1(
        tmp_path):
    # Arrange
    sw.build(tmp_path)
    sw.plan(tmp_path, "B-smoke_1 sleep")
    process = subprocess.Popen([sys.executable, HARNESS, str(tmp_path)],
                               stdout=subprocess.PIPE, text=True)
    first = process.stdout.readline()
    while not first.startswith("run_start"):
        first = process.stdout.readline()
    time.sleep(0.3)

    # Act
    process.send_signal(signal.SIGTERM)
    rest = process.stdout.read().splitlines()
    process.wait(timeout=30)

    # Assert
    assert process.returncode == 1
    assert rest[-1] == "series_done exit=1"
    assert any("reason=interrupted" in line for line in rest)
    assert sw.cases_run(tmp_path) == ["B-smoke 1"]
    result = (tmp_path / "home/t26s2/out/r/b1_4ae62c2_B-smoke_1/result.txt")
    assert result.read_text().splitlines()[-1] == "result=interrupted"


def test_series_lock_is_released_after_the_series(tmp_path):
    run(tmp_path)
    fd = os.open(tmp_path / "home/t26s2/series.lock", os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(fd)


def test_real_series_deps_base_env_stops_python_writing_bytecode(tmp_path):
    deps = r_series.real_series_deps(tmp_path, {"PATH": "/bin"})
    assert deps.base_env["PYTHONDONTWRITEBYTECODE"] == "1"
    assert deps.base_env["PATH"] == "/bin"


def test_run_as_user_drops_the_supplementary_groups(monkeypatch):
    # Arrange
    seen = {}

    def fake_run(argv, **kwargs):
        seen.update(kwargs)
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(r_series.subprocess, "run", fake_run)

    # Act
    status = r_series.run_as_user(["true"], sys.stdout, sys.stderr, 5,
                                  (1000, 1001))

    # Assert
    assert status == "0"
    assert seen["user"] == 1000 and seen["group"] == 1001
    assert seen["extra_groups"] == []


def test_run_as_user_without_ids_keeps_the_groups(monkeypatch):
    seen = {}

    def fake_run(argv, **kwargs):
        seen.update(kwargs)
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(r_series.subprocess, "run", fake_run)
    r_series.run_as_user(["true"], sys.stdout, sys.stderr, 5, None)
    assert "extra_groups" not in seen and "user" not in seen


def copy_tools(tmp_path):
    """The *.py files of target-verify, copied without any __pycache__."""
    source = Path(r_series.__file__).resolve().parent
    copy = tmp_path / "target-verify"
    copy.mkdir()
    for path in source.glob("*.py"):
        shutil.copy(path, copy / path.name)
    return copy


def test_r_series_started_as_a_script_writes_no_bytecode(tmp_path):
    # Arrange: a copy of the tools, run without -B and without the variable
    copy = copy_tools(tmp_path)
    env = {k: v for k, v in os.environ.items()
           if k != "PYTHONDONTWRITEBYTECODE"}
    env["PYTHONPYCACHEPREFIX"] = str(tmp_path / "pyc")   # see a cache prefix

    # Act
    done = subprocess.run([sys.executable, str(copy / "r_series.py"),
                           "--help"], env=env, capture_output=True,
                          check=False)

    # Assert
    assert done.returncode == 2, done.stderr     # --help: usage, exit 2
    assert not list(copy.rglob("__pycache__"))
    ours = {path.stem for path in copy.glob("*.py")}
    assert not [path for path in tmp_path.rglob("*.pyc")
                if path.name.split(".")[0] in ours]


# --------------------------------------------------------------- series D

def test_series_d_runs_its_two_cases_without_series_options(tmp_path):
    deps, lines, _ = sw.deps(tmp_path, series="D")
    sw.build(tmp_path)

    code = r_series.run_series("b1", deps)

    assert code == 0
    assert sw.cases_run(tmp_path) == ["D-late 1", "D-hang 1"]
    assert deps.case_options() == ()
    assert (deps.home / "t26s2/out/summary_b1_D.txt").exists()


def test_series_d_has_no_smoke_rule():
    bad = r_series.RunEnd(0, "completed", "none", "1101", "1", "0")

    assert r_series.rule("D-late", bad, 0) == (None, 0)
