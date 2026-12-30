# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Whole-run tests of scripts/target-verify/r_case.py (runner.md 6.3-6.10,
6.14) in a fake world (scripts/tests/r_fakes): fake /proc, /sys, cgroup
and /dev/shm trees, and fake programs at the real paths of the t26s2 tree.
Windows and limits are short (r_fakes/world.py TEST_LIMITS), so a run
takes a few seconds. Every run is checked for what it must leave behind:
nothing running, the cgroup removed, result.txt complete and the exit code.

What the real programs and a real kernel do is not covered here.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import fcntl
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TESTS_DIR, "r_fakes"))

import runs  # noqa: E402  (path set above)
import world as fw  # noqa: E402

import r_case  # noqa: E402
import r_case_window  # noqa: E402
import r_config  # noqa: E402
import r_proc  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX")


@pytest.fixture(scope="module")
def completed(tmp_path_factory):
    outcome = runs.run(tmp_path_factory.mktemp("completed"))
    yield outcome
    runs.kill_leftovers(outcome)


@pytest.fixture(scope="module")
def r6d(tmp_path_factory):
    outcome = runs.run(tmp_path_factory.mktemp("r6d"), case="R6-D")
    yield outcome
    runs.kill_leftovers(outcome)


@pytest.fixture(scope="module")
def r6t(tmp_path_factory):
    outcome = runs.run(tmp_path_factory.mktemp("r6t"), case="R6-T")
    yield outcome
    runs.kill_leftovers(outcome)


@pytest.fixture(scope="module")
def r5(tmp_path_factory):
    outcome = runs.run(tmp_path_factory.mktemp("r5"), case="R5")
    yield outcome
    runs.kill_leftovers(outcome)


def stamps(outcome, name, needle):
    found = []
    for line in outcome.text(name).splitlines():
        stamp, _, text = line.partition(" ")
        if needle in text:
            found.append(float(stamp))
    return found


def events(outcome):
    return [line.split()[1] for line in outcome.text("runner.log")
            .splitlines()]


# ------------------------------------------------------------- command line

def test_main_exits_2_for_unknown_case(capsys):
    assert r_case.main(["--device", "b1", "--case", "R9", "--rep", "1"]) == 2
    assert "unknown case R9" in capsys.readouterr().err


def test_main_exits_2_for_r6x_on_b1(capsys):
    code = r_case.main(["--device", "b1", "--case", "R6-X", "--rep", "1"])
    assert code == 2
    assert "is not run on device b1" in capsys.readouterr().err


def test_main_exits_2_for_rep_out_of_range(capsys):
    assert r_case.main(["--device", "a", "--case", "R1-a", "--rep", "3"]) == 2
    assert r_case.main(["--device", "a", "--case", "R1-a"]) == 2


def test_main_exits_3_with_not_root_record_without_sudo_user(capsys,
                                                             monkeypatch):
    # Arrange
    monkeypatch.delenv("SUDO_USER", raising=False)

    # Act
    code = r_case.main(["--device", "b1", "--case", "R1-a", "--rep", "1"])

    # Assert
    out = capsys.readouterr().out.splitlines()
    assert code == 3
    assert out[-2:] == ["reason=not_root", "result=not_started"]


# --------------------------------------------------------------- refusal

def test_run_case_exits_3_and_prints_not_started_record_when_precheck_fails(
        tmp_path, capsys):
    # Arrange: a scheduler is attached
    def prepare(world):
        (world.roots.sys / "kernel/sched_ext/state").write_text("enabled\n")

    # Act
    outcome = runs.run(tmp_path, prepare=prepare)

    # Assert
    out = capsys.readouterr().out.splitlines()
    assert outcome.exit_code == 3
    assert out == ["runner_version=1", "device=b1", "case=R-test", "rep=1",
                   "precheck_failed=sched_ext_state sched_ext state is "
                   "enabled, expected disabled",
                   "reason=sched_ext_state", "result=not_started"]


def test_run_case_creates_nothing_when_precheck_fails(tmp_path):
    # Arrange: TCP 50052 is in use and the run directory exists
    def prepare(world):
        fw.write(world.roots.proc / "net/tcp", fw.NET_HEADER +
                 "   0: 0100007F:C384 00000000:0000 0A 0 0 0 0 0 1 1\n")

    # Act
    outcome = runs.run(tmp_path, prepare=prepare)

    # Assert
    assert outcome.exit_code == 3
    assert not outcome.run_dir.exists()
    assert not (outcome.world.roots.cgroup / "rt-isolated/t26r").exists()
    assert list(outcome.world.shared.iterdir()) == []


def test_run_case_reports_every_refusal_and_the_first_as_reason(tmp_path,
                                                                capsys):
    def prepare(world):
        (world.roots.shm / "timpani_rt").write_bytes(b"\0" * 4)
        world.paths.venv_py.unlink()

    outcome = runs.run(tmp_path, prepare=prepare)

    out = capsys.readouterr().out
    assert outcome.exit_code == 3
    assert "precheck_failed=shm_exists" in out
    assert "precheck_failed=missing_file missing $HOME/verify-53-v3" in out
    assert "reason=shm_exists\n" in out


def test_run_case_exits_3_when_lock_is_held_by_another_process(tmp_path,
                                                               capsys):
    # Arrange
    world = fw.build_world(tmp_path)
    holder = subprocess.Popen(
        [sys.executable, "-c",
         "import fcntl, os, sys, time\n"
         "fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o644)\n"
         "fcntl.flock(fd, fcntl.LOCK_EX)\n"
         "print('held', flush=True)\n"
         "time.sleep(60)\n", str(world.paths.lock)],
        stdout=subprocess.PIPE)
    assert holder.stdout.readline() == b"held\n"

    # Act
    try:
        code = r_case.run_case(r_case.CaseArgs("b1", "R-test", 1),
                               fw.make_deps(world))
    finally:
        holder.kill()
        holder.wait()

    # Assert
    assert code == 3
    assert "reason=lock_held" in capsys.readouterr().out


def test_run_case_releases_the_lock_after_the_run(completed):
    fd = os.open(completed.world.paths.lock, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(fd)


# ------------------------------------------------------------- completed

def test_run_case_completes_and_leaves_nothing_behind(completed):
    runs.assert_clean(completed, "completed", 0)
    assert completed.result["reason"] == "none"
    assert completed.result["tool_errors"] == "0"
    assert completed.result["timpani_n_sigkill"] == "0"
    assert completed.result["sched_ext_state_final"] == "disabled"


def test_run_case_completes_and_writes_every_settings_and_result_key(
        completed):
    # Assert: settings in the order of runner.md 6.7, first
    keys = [line.split("=", 1)[0] for line in completed.lines]
    assert keys[:14] == ["runner_version", "device", "case", "rep", "build",
                         "layout", "workload", "gpdata", "window_s",
                         "run_dir", "code_head", "tools_head", "euid",
                         "start_unix"]
    values = completed.result
    assert values["build"] == "n-off-norm"
    assert values["layout"] == "L-T"
    assert values["workload"] == "wl_both.yaml"
    assert values["gpdata"] == "0"
    assert values["code_head"] == r_config.CODE_COMMIT
    for label in ("clock", "sink", "o", "consumer", "producer", "scx", "n",
                  "mock"):
        for suffix in ("pid", "start_unix", "ready_s", "stop_signal",
                       "stop_s", "exit_status"):
            assert f"{label}_{suffix}" in values, f"{label}_{suffix}"
    for key in ("t0_unix", "s0_unix", "s1_unix", "s2_unix", "s3_unix",
                "window_start_unix", "window_end_unix", "o_tt_cpu",
                "o_cbs_cpu", "tt_task_migrations_delta",
                "scx_enabled_until_stop", "env_before_exit_status",
                "env_running_exit_status", "env_end_exit_status",
                "ss_exit_status", "n_log_lines", "reader_stopped"):
        assert key in values, key
    assert values["mock_exit_status"] == "0"
    assert values["mock_stop_signal"] == "none"


def test_run_case_writes_result_as_last_line(completed):
    assert completed.lines[-1] == "result=completed"
    log = completed.text("runner.log").splitlines()
    assert log[-1].endswith("end exit=0")
    assert log[0].split()[1:] == ["start", "device=b1", "case=R-test",
                                  "rep=1"]
    assert log[1].split()[1] == "precheck_ok"


def test_run_case_t0_is_stamp_of_table_applied_after_last_registration(
        completed):
    # Arrange
    applied = stamps(completed, "o.log", "TableApplied from t26s2")
    registered = stamps(completed, "n.log", "Registered")

    # Assert
    t0 = float(completed.result["t0_unix"])
    assert t0 == applied[0]
    assert t0 >= max(registered)
    assert len(completed.result["t0_unix"].split(".")[1]) == 6


def test_run_case_window_starts_settle_seconds_after_t0(completed):
    values = completed.result
    t0 = float(values["t0_unix"])
    start = float(values["window_start_unix"])
    end = float(values["window_end_unix"])
    assert start == pytest.approx(t0 + fw.TEST_LIMITS.settle_s, abs=1e-6)
    assert end == pytest.approx(start + fw.TEST_WINDOW_S, abs=1e-6)
    # s3_unix is rounded to 1 ms, window_end_unix to 1 us.
    assert float(values["s3_unix"]) >= end - 0.001
    irq_t = float(completed.text("irq_start.txt").splitlines()[1]
                  .split("=")[1])
    assert irq_t >= start


def test_run_case_takes_four_snapshots_and_writes_placement_txt(completed):
    values = completed.result
    for label in ("S0", "S1", "S2", "S3"):
        assert values[f"placement_{label}_ok"] == "1"
    text = completed.text("placement.txt")
    assert text.startswith("placement_version=1\n")
    for label in ("S0", "S1", "S2", "S3"):
        assert f"\nsnapshot {label} t=" in text
        assert f"\ncheck {label} ok=1 " in text
    assert "delta S1-S3 role=tt_task" in text
    assert values["tt_task_last_cpu_ok"] == "1"


def test_run_case_records_registered_tids_ok_from_fake_logs(completed):
    values = completed.result
    assert values["registered_tids_ok"] == "1"
    assert values["o_tt_cpu"] == "3"
    assert values["o_cbs_cpu"] == "2"
    assert values["n_cbs_cpu"] == "2"


def test_run_case_starts_processes_in_design_order(completed):
    labels = [line.split()[1].split("=")[1]
              for line in completed.text("commands.txt").splitlines()]
    started = [label for label in labels
               if label in runs.PROCESS_LABELS]
    assert started == ["clock", "sink", "o", "consumer", "producer", "scx",
                       "n", "mock"]
    assert labels[0] == "env_before"
    assert labels.index("env_running") < labels.index("env_end")


def test_run_case_stops_processes_in_design_order(completed):
    stops = [line.split()[2].split("=")[1]
             for line in completed.text("runner.log").splitlines()
             if line.split()[1] == "stop"]
    assert stops == ["n", "producer", "consumer", "mock", "o", "sink",
                     "scx", "clock"]
    order = events(completed)
    assert order.index("stop_path_start") < order.index("cleanup")


def test_run_case_runs_statistics_tools_with_expected_arguments(completed):
    shared = completed.world.shared
    app = (shared / "argv_app_log_stats.py.txt").read_text().split()
    values = completed.result
    assert app == ["--producer", "producer.log", "--consumer",
                   "consumer.log", "--from-unix",
                   values["window_start_unix"], "--to-unix",
                   values["window_end_unix"]]
    assert (shared / "argv_timpani_log_stats.py.txt").read_text() == \
        (f"n.log --window {values['window_start_unix']} "
         f"{values['window_end_unix']}\n")
    assert (shared / "argv_irq_delta.py.txt").read_text() == \
        "irq_start.txt irq_end.txt --cpus 3,2\n"
    assert (shared / "argv_kmsg_delta.py.txt").read_text() == \
        "env_before.txt env_end.txt env_running.txt --after env_after.txt\n"
    assert completed.text("n_stats.txt") == "fake_tool=timpani_log_stats\n"
    for key in ("n_stats", "o_stats", "app_stats", "irq_stats",
                "kmsg_stats"):
        assert values[f"{key}_exit_status"] == "0"


def test_run_case_skips_gpdata_tools_when_build_has_no_gpdata(completed):
    values = completed.result
    for key in ("gp_stats", "gpev_tt", "gpev_cbs"):
        assert values[f"{key}_exit_status"] == "skipped"
    assert "gpdata_file" not in values
    assert not (completed.world.shared / "argv_gpdata_stats.py.txt").exists()


def test_run_case_env_reports_get_the_spec_arguments(completed):
    lines = (completed.world.shared / "argv_env_report.sh.txt").read_text() \
        .splitlines()
    assert len(lines) == 4
    first = lines[0].split()
    assert first[first.index("-o") + 1].endswith("/env_before.txt")
    assert "-p" in first and "fault_sink.py" in first
    assert first[first.index("-v") + 1].endswith(r_config.VENV_REL)
    assert lines[-1].split()[-1].endswith("/env_after.txt")
    assert all("-k" not in line.split() for line in lines)


def test_run_case_chowns_every_file_to_sudo_ids(completed):
    chowned = set(runs.chowned_paths(completed))
    files = {str(p) for p in completed.run_dir.iterdir()}
    assert files <= chowned
    assert str(completed.run_dir) in chowned
    assert str(completed.world.paths.lock) in chowned
    assert {(u, g) for _, u, g in completed.world.chowned} == {fw.SUDO_IDS}
    assert completed.result["owner"] == "4242:4343"


def test_run_case_prints_home_as_dollar_home_in_commands_and_result(
        completed):
    home = str(completed.world.paths.home)
    for name in ("commands.txt", "result.txt", "runner.log", "tools.log"):
        assert home not in completed.text(name), name
    assert completed.result["run_dir"] == \
        "$HOME/t26s2/out/r/b1_a912c6b_R-test_1"
    assert "cmd=$HOME/t26s2/build/o/timpani-o -c " in \
        completed.text("commands.txt")


def test_run_case_records_and_removes_shm_files(completed):
    values = completed.result
    assert values["shm_found"] == "2"
    assert values["shm_removed"] == "2"
    assert values["shm_left"] == "0"
    assert values["shm_timpani_rt_magic"] == "0x54525400"
    assert values["shm_timpani_rt_size"] == "64"
    assert list(completed.world.roots.shm.iterdir()) == []


def test_run_case_logs_are_stamped_and_complete(completed):
    for name in ("o.log", "n.log", "producer.log", "consumer.log",
                 "mock.log", "sink.log"):
        for line in completed.text(name).splitlines():
            assert r_proc.parse_stamped(line) is not None, (name, line)
    assert "[fcw] frame" in completed.text("consumer.log")


# ---------------------------------------------------------- other cases

def test_run_case_runs_gpdata_tools_for_r6(r6d):
    runs.assert_clean(r6d, "completed", 0)
    values = r6d.result
    assert values["gpdata"] == "1"
    assert values["gpdata_file"] == "present"
    for key in ("gp_stats", "gpev_tt", "gpev_cbs"):
        assert values[f"{key}_exit_status"] == "0"
    gpev = (r6d.world.shared / "argv_gpdata_events.py.txt").read_text() \
        .splitlines()
    assert [line.split()[2] for line in gpev] == ["tt", "cbs"]
    assert gpev[0].split()[-2:] == ["--clock", "clock.txt"]
    assert "-g" in r6d.text("commands.txt").split("label=n ")[1] \
        .splitlines()[0].split()


def test_run_case_records_missing_gpdata_file(tmp_path):
    outcome = runs.run(tmp_path, "n_no_gpdata_file", case="R6-D")
    runs.assert_clean(outcome, "completed", 0)
    assert outcome.result["gpdata_file"] == "missing"
    assert outcome.result["gp_stats_exit_status"] == "skipped"


def test_run_case_r6t_starts_no_consumer_and_no_cbs_gpdata_mode(r6t):
    runs.assert_clean(r6t, "completed", 0)
    values = r6t.result
    assert "consumer_pid" not in values
    assert values["workload"] == "wl_tt.yaml"
    assert values["gpev_tt_exit_status"] == "0"
    assert values["gpev_cbs_exit_status"] == "skipped"
    assert values["registered_tids_ok"] == "1"
    assert values["n_cbs_tid"] == "n/a"


def test_run_case_r5_sends_recovery_after_env_running_and_records_stop_sent(
        r5):
    runs.assert_clean(r5, "completed", 0)
    values = r5.result
    order = events(r5)
    assert order.index("s2") < order.index("stop_sent")
    recovery = r5.text("recovery.txt")
    assert f"sent_unix={values['stop_sent_unix']}" in recovery
    assert values["recovery_exit_status"] == "0"
    labels = [line.split()[1] for line in r5.text("commands.txt")
              .splitlines()]
    assert labels.index("label=env_running") < labels.index("label=recovery")
    assert "scx_disabled_after_stop_s" in values
    assert values["timpani_n_exited_after_stop"] == "0"


def test_run_case_r5_keeps_running_when_timpani_n_exits_after_stop(
        tmp_path):
    outcome = runs.run(tmp_path, "n_exits_on_recovery", case="R5")
    runs.assert_clean(outcome, "completed", 0)
    values = outcome.result
    assert values["timpani_n_exited_after_stop"] == "1"
    assert float(values["timpani_n_exit_unix"]) >= \
        float(values["stop_sent_unix"])
    assert values["n_stop_signal"] == "none"
    assert values["scx_disabled_after_stop_s"] != "n/a"
    assert "exited_early_proc" not in values


# ------------------------------------------------------- exit code rules

def test_exit_code_is_4_when_left_running_whatever_the_result():
    for result in ("completed", "setup_failed", "interrupted"):
        assert r_case.exit_code(result, {"left_running": "n"}) == 4
    clean = {"left_running": "none", "timpani_n_sigkill": "0",
             "cgroup_removed": "1", "sched_ext_state_final": "disabled",
             "shm_left": "0"}
    assert r_case.exit_code("completed", clean) == 0
    for key, value in (("timpani_n_sigkill", "1"), ("cgroup_removed", "0"),
                       ("sched_ext_state_final", "enabled"),
                       ("shm_left", "1")):
        assert r_case.exit_code("completed", {**clean, key: value}) == 4


@pytest.mark.parametrize("result,code", [
    ("completed", 0), ("exited_early", 0), ("setup_failed", 1),
    ("error", 1), ("interrupted", 1), ("not_started", 3)])
def test_exit_code_maps_result_words(result, code):
    clean = {"left_running": "none", "timpani_n_sigkill": "0",
             "cgroup_removed": "n/a", "sched_ext_state_final": "disabled",
             "shm_left": "0"}
    assert r_case.exit_code(result, clean) == code


CLEAN = {"left_running": "none", "timpani_n_sigkill": "0",
         "cgroup_removed": "1", "sched_ext_state_final": "disabled",
         "shm_left": "0"}


@pytest.mark.parametrize("key", sorted(CLEAN))
def test_exit_code_is_4_when_a_cleanup_key_is_missing(key):
    values = {k: v for k, v in CLEAN.items() if k != key}
    assert r_case.exit_code("completed", values) == 4


@pytest.mark.parametrize("step", ["n", "detach", "apps", "tools", "cgroup",
                                  "scan", "shm", "final_state"])
def test_exit_code_is_4_when_a_cleanup_step_failed(step):
    assert r_case.exit_code("completed", CLEAN, ("statistics", step)) == 4


@pytest.mark.parametrize("step", ["reader", "env_after", "placement",
                                  "statistics", "scx", "r5", "chown"])
def test_exit_code_ignores_failed_record_steps(step):
    assert r_case.exit_code("completed", CLEAN, (step,)) == 0


def test_failed_final_scan_gives_exit_4(tmp_path):
    # Arrange
    def scan(_proc):
        raise RuntimeError("proc scan failed")

    # Act
    outcome = runs.run(tmp_path, scan_ours=scan)

    # Assert
    try:
        assert outcome.result["cleanup"] == "partial:scan"
        assert outcome.exit_code == 4
    finally:
        runs.kill_leftovers(outcome)


def copy_tools(tmp_path):
    """The *.py files of target-verify, copied without any __pycache__."""
    source = Path(r_case.__file__).resolve().parent
    copy = tmp_path / "target-verify"
    copy.mkdir()
    for path in source.glob("*.py"):
        shutil.copy(path, copy / path.name)
    return copy


def test_r_case_started_as_a_script_writes_no_bytecode(tmp_path):
    # Arrange: a copy of the tools, run without -B and without the variable
    copy = copy_tools(tmp_path)
    env = {k: v for k, v in os.environ.items()
           if k != "PYTHONDONTWRITEBYTECODE"}
    env["PYTHONPYCACHEPREFIX"] = str(tmp_path / "pyc")   # see a cache prefix

    # Act
    done = subprocess.run([sys.executable, str(copy / "r_case.py"),
                           "--help"], env=env, capture_output=True,
                          check=False)

    # Assert
    assert done.returncode == 0, done.stderr
    assert not list(copy.rglob("__pycache__"))
    ours = {path.stem for path in copy.glob("*.py")}
    assert not [path for path in tmp_path.rglob("*.pyc")
                if path.name.split(".")[0] in ours]


def test_r5_timpani_n_ending_during_window_end_work_is_recorded(
        tmp_path, monkeypatch):
    # Arrange: timpani-n ends while S3 and env_end are being taken
    real_end = r_case_window.at_window_end

    def at_window_end(ctx):
        child = ctx.children["n"]
        child.popen.send_signal(signal.SIGTERM)
        child.popen.wait(5)
        real_end(ctx)

    monkeypatch.setattr(r_case_window, "at_window_end", at_window_end)

    # Act
    outcome = runs.run(tmp_path, case="R5")

    # Assert
    try:
        values = outcome.result
        assert values["n_stop_signal"] == "none"
        assert values["timpani_n_exited_after_stop"] == "1"
        assert "timpani_n_exit_unix" in values
    finally:
        runs.kill_leftovers(outcome)


def test_app_ending_during_window_end_work_gives_exited_early(
        tmp_path, monkeypatch):
    # Arrange: the producer ends while S3 and env_end are being taken
    real_end = r_case_window.at_window_end

    def at_window_end(ctx):
        child = ctx.children["producer"]
        child.popen.send_signal(signal.SIGKILL)
        child.popen.wait(5)
        real_end(ctx)

    monkeypatch.setattr(r_case_window, "at_window_end", at_window_end)

    # Act
    outcome = runs.run(tmp_path)

    # Assert
    try:
        values = outcome.result
        assert values["exited_early_proc"] == "producer"
        assert values["result"] == "exited_early"
    finally:
        runs.kill_leftovers(outcome)
