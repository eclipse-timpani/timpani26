# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Tests of the stop path of the case runner (scripts/target-verify/
r_case_stop.py, runner.md 6.6, 6.10, 6.11): the stop ladders, the
SIGKILL rule for timpani-n, the cgroup and /dev/shm cleanup, the final
scan, signals and exceptions. Runs use the fake world of
scripts/tests/r_fakes; the signal tests run the runner as its own process
(r_fakes/case_harness.py) and send it SIGTERM or SIGHUP.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import errno
import os
import signal
import sys

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TESTS_DIR, "r_fakes"))

import runs  # noqa: E402  (path set above)
import world as fw  # noqa: E402

import r_case  # noqa: E402
import r_case_ctx  # noqa: E402
import r_case_deps  # noqa: E402
import r_case_stop  # noqa: E402
import r_config  # noqa: E402


def stop_lines(outcome):
    return {line.split()[2].split("=")[1]: line
            for line in outcome.text("runner.log").splitlines()
            if line.split()[1] == "stop"}


def test_stop_path_stops_only_started_processes(tmp_path):
    outcome = runs.run(tmp_path, "o_never_listens")
    runs.assert_clean(outcome, "setup_failed", 1)
    assert sorted(stop_lines(outcome)) == ["clock", "o", "sink"]
    assert outcome.result["timpani_n_sigkill"] == "0"


def test_stop_path_uses_sigint_then_sigterm_then_sigkill_for_timpani_n(
        tmp_path):
    outcome = runs.run(tmp_path, "n_ignores_sigint,n_ignores_sigterm")
    try:
        values = outcome.result
        assert values["n_stop_signal"] == "SIGKILL"
        assert values["n_exit_status"] == str(-signal.SIGKILL)
        line = stop_lines(outcome)["n"]
        assert "signal=SIGKILL" in line
        assert float(values["n_stop_s"]) >= (fw.TEST_LIMITS.n_sigint_s +
                                             fw.TEST_LIMITS.n_sigterm_s)
    finally:
        runs.kill_leftovers(outcome)


def test_stop_path_sets_timpani_n_sigkill_and_exit_4_when_sigkill_was_needed(
        tmp_path):
    # Arrange / Act: a timpani-n that ignores SIGINT and SIGTERM
    outcome = runs.run(tmp_path, "n_ignores_sigint,n_ignores_sigterm")

    # Assert: cleaned up, but the operator must stop the device (exit 4)
    try:
        values = outcome.result
        assert outcome.exit_code == 4
        assert values["timpani_n_sigkill"] == "1"
        assert values["result"] == "completed"
        assert values["left_running"] == "none"
        assert [p for p in runs.started_pids(outcome) if fw.alive(p)] == []
        assert not (outcome.world.roots.cgroup / "rt-isolated/t26r").exists()
        assert values["sched_ext_state_final"] == "disabled"
        assert outcome.lines[-1] == "result=completed"
        assert values["cleanup"] == "done"
    finally:
        runs.kill_leftovers(outcome)


def test_stop_path_leaves_timpani_n_running_without_allow_sigkill_and_exits_4(
        tmp_path):
    outcome = runs.run(tmp_path, "n_ignores_sigint,n_ignores_sigterm",
                       allow_sigkill_n=False)
    try:
        values = outcome.result
        assert outcome.exit_code == 4
        assert values["timpani_n_sigkill"] == "0"
        assert values["n_exit_status"] == "running"
        assert values["left_running"] == "n"
        assert values["shm_left"] == "0"
        assert values["reader_stopped"] == "0"
        assert outcome.lines[-1] == "result=completed"
    finally:
        runs.kill_leftovers(outcome)


def test_stop_path_gives_consumer_the_same_limits_as_producer():
    limits = fw.TEST_LIMITS
    assert r_case_stop.app_ladder(limits) == r_case_stop.app_ladder(limits)
    steps = r_case_stop.app_ladder(r_config.Limits())
    assert [(s.sig, s.wait_s) for s in steps] == [
        (signal.SIGINT, 15.0), (signal.SIGTERM, 10.0), (signal.SIGKILL, 10.0)]
    assert r_case_stop.ladder_for("consumer", r_config.Limits(), True) == \
        r_case_stop.ladder_for("producer", r_config.Limits(), True)


def test_stop_path_ladder_for_timpani_n_follows_allow_sigkill():
    limits = r_config.Limits()
    with_kill = r_case_stop.ladder_for("n", limits, True)
    without = r_case_stop.ladder_for("n", limits, False)
    assert [(s.sig, s.wait_s) for s in with_kill] == [
        (signal.SIGINT, 60.0), (signal.SIGTERM, 30.0), (signal.SIGKILL, 10.0)]
    assert without == with_kill[:2]
    assert [s.sig for s in r_case_stop.ladder_for("o", limits, True)] == [
        signal.SIGTERM, signal.SIGKILL]


def test_stop_path_stops_timpani_o_with_sigterm(tmp_path):
    outcome = runs.run(tmp_path)
    runs.assert_clean(outcome, "completed", 0)
    assert outcome.result["o_stop_signal"] == "SIGTERM"
    assert outcome.result["o_exit_status"] == str(-signal.SIGTERM)
    assert outcome.result["n_stop_signal"] == "SIGINT"
    assert outcome.result["sched_ext_state_after"] == "disabled"


def test_stop_path_marks_cgroup_not_removed_and_exits_4_when_rmdir_fails(
        tmp_path):
    outcome = runs.run(tmp_path, "rmdir_fails")
    values = outcome.result
    assert outcome.exit_code == 4
    assert values["cgroup_removed"] == "0"
    assert values["cgroup_error"] == "Device or resource busy"
    assert values["run_cgroup_final"] == "present"
    assert outcome.lines[-1] == "result=completed"


def test_stop_path_keeps_shm_files_when_an_example_process_is_left(
        tmp_path):
    # Arrange: the final scan finds a consumer that is not our child
    outcome = runs.run(tmp_path,
                       scan_ours=lambda proc: (("fcw_consumer", 99999),))

    # Assert
    values = outcome.result
    assert outcome.exit_code == 4
    assert values["left_running"] == "other:fcw_consumer:99999"
    assert values["shm_found"] == "2"
    assert values["shm_removed"] == "0"
    assert values["shm_left"] == "2"
    assert (outcome.world.roots.shm / "timpani_rt").exists()


def test_final_scan_reports_foreign_match_as_other():
    children = {"n": 10, "o": 11}
    alive = {"n": False, "o": True}
    found = r_case_stop.left_running(
        (("timpani-o", 11), ("timpani-n", 77)), children, alive)
    assert found == ("o", "other:timpani-n:77")
    assert r_case_stop.left_running((), children,
                                    {"n": True, "o": False}) == ("n",)


def test_stop_path_records_magic_of_timpani_rt(tmp_path):
    outcome = runs.run(tmp_path)
    values = outcome.result
    assert values["shm_timpani_rt_magic"] == "0x54525400"
    assert values["shm_timpani_ttsched_magic"] == "0x54525400"
    assert values["shm_timpani_rt_mode"].startswith("0o")
    assert values["shm_timpani_rt_uid"] == str(os.getuid())
    assert float(values["shm_timpani_rt_mtime"]) > 0


def test_shm_magic_is_na_for_short_file(tmp_path):
    path = tmp_path / "timpani_rt"
    path.write_bytes(b"\x01\x02")
    keys = dict(r_case_stop.shm_file_keys(path, "timpani_rt"))
    assert keys["shm_timpani_rt_magic"] == "n/a"
    assert keys["shm_timpani_rt_size"] == "2"


def test_stop_path_continues_after_a_failing_step_and_reports_cleanup_partial(
        tmp_path):
    # Arrange: chown fails for every file
    def broken_chown(path, uid, gid):
        raise PermissionError(1, "Operation not permitted")

    # Act
    outcome = runs.run(tmp_path, chown=broken_chown)

    # Assert
    values = outcome.result
    assert values["cleanup"] == "partial:chown"
    assert values["cleanup_chown_failed"].startswith("PermissionError")
    assert values["cgroup_removed"] == "1"
    assert outcome.lines[-1] == "result=completed"
    assert outcome.exit_code == 0


def test_exception_in_a_step_gives_error_and_full_cleanup(tmp_path):
    # Arrange: the cgroup mkdir raises something that is not an OSError
    def boom(path):
        raise RuntimeError("unexpected")

    # Act
    outcome = runs.run(tmp_path,
                       cgroup=r_case_deps.CgroupOps(mkdir=boom,
                                                    rmdir=os.rmdir))

    # Assert
    runs.assert_clean(outcome, "error", 1)
    assert outcome.result["error"] == "RuntimeError: unexpected"
    assert outcome.result["cgroup_removed"] == "n/a"


def test_exception_in_the_window_gives_error_and_full_cleanup(tmp_path):
    calls = []

    def flaky(tid, cpus):
        calls.append(tid)
        raise ValueError("bad value")

    outcome = runs.run(tmp_path, setaffinity=flaky)
    runs.assert_clean(outcome, "error", 1)
    assert outcome.result["error"] == "ValueError: bad value"
    assert calls


def test_stop_path_records_late_signal_without_interrupting(tmp_path):
    # Arrange: a SIGHUP arrives during the cleanup (at the chown step)
    sent = []

    def chown(path, uid, gid):
        if not sent:
            sent.append(True)
            os.kill(os.getpid(), signal.SIGHUP)

    # Act
    outcome = runs.run(tmp_path, chown=chown)

    # Assert
    runs.assert_clean(outcome, "completed", 0)
    assert outcome.result["late_signal"] == "SIGHUP"
    assert "interrupted_by" not in outcome.result


def test_signal_handlers_are_restored_after_the_run(tmp_path):
    before = signal.getsignal(signal.SIGTERM)
    runs.run(tmp_path, "mock_fails")
    assert signal.getsignal(signal.SIGTERM) == before


def test_sigterm_during_window_gives_interrupted_and_full_cleanup(tmp_path):
    # Arrange
    world, process = runs.harness(tmp_path, "", "R-test")
    log = runs.run_dir_of(world, "R-test") / "runner.log"

    # Act
    runs.wait_for_text(log, " window_start")
    process.send_signal(signal.SIGTERM)
    outcome = runs.harness_outcome(world, process, "R-test")

    # Assert
    runs.assert_clean(outcome, "interrupted", 1)
    assert outcome.result["interrupted_by"] == "SIGTERM"
    assert outcome.result["reason"] == "SIGTERM"
    assert outcome.result["placement_S3_ok"] == "n/a"


def test_sighup_during_setup_gives_interrupted_and_full_cleanup(tmp_path):
    # Arrange
    world, process = runs.harness(tmp_path, "", "R-test")
    log = runs.run_dir_of(world, "R-test") / "runner.log"

    # Act
    runs.wait_for_text(log, "step_start name=consumer")
    process.send_signal(signal.SIGHUP)
    outcome = runs.harness_outcome(world, process, "R-test")

    # Assert
    runs.assert_clean(outcome, "interrupted", 1)
    assert outcome.result["interrupted_by"] == "SIGHUP"
    assert "n_pid" not in outcome.result


def test_sigterm_during_stop_of_a_stubborn_timpani_n_still_cleans_up(
        tmp_path):
    world, process = runs.harness(tmp_path,
                                  "n_ignores_sigint,n_ignores_sigterm",
                                  "R-test")
    log = runs.run_dir_of(world, "R-test") / "runner.log"
    runs.wait_for_text(log, " window_start")
    process.send_signal(signal.SIGTERM)
    runs.wait_for_text(log, "stop_path_start")
    process.send_signal(signal.SIGTERM)
    outcome = runs.harness_outcome(world, process, "R-test")
    try:
        assert outcome.exit_code == 4
        assert outcome.result["interrupted_by"] == "SIGTERM"
        assert outcome.result["late_signal"] == "SIGTERM"
        assert outcome.result["timpani_n_sigkill"] == "1"
        assert [p for p in runs.started_pids(outcome) if fw.alive(p)] == []
        assert outcome.lines[-1] == "result=interrupted"
    finally:
        runs.kill_leftovers(outcome)


class Disk:
    """Becomes full after the line s2_unix= went into result.txt."""

    def __init__(self):
        self.full = False


class FillingFile:
    def __init__(self, handle, disk):
        self._handle = handle
        self._disk = disk

    def write(self, text):
        if self._disk.full:
            raise OSError(errno.ENOSPC, "No space left on device")
        if text.startswith("s2_unix="):
            self._disk.full = True
        return self._handle.write(text)

    def __getattr__(self, name):
        return getattr(self._handle, name)


def run_with_filling_disk(tmp_path, monkeypatch, names):
    """One R-test run whose files in names refuse writes after S2."""
    disk = Disk()
    real_open = r_case_ctx.RunFiles._open

    def fill_open(self, path):
        handle = real_open(self, path)
        return FillingFile(handle, disk) if path.name in names else handle

    monkeypatch.setattr(r_case_ctx.RunFiles, "_open", fill_open)
    world = fw.build_world(tmp_path, "", "b1")
    kernel = fw.FakeKernel(world)
    kernel.start()
    try:
        code = r_case.run_case(r_case.CaseArgs("b1", "R-test", 1),
                               fw.make_deps(world))
    finally:
        kernel.stop()
    run_dir = runs.run_dir_of(world, "R-test")
    assert disk.full
    return runs.Outcome(code, world, run_dir,
                        runs.read_lines(run_dir / "result.txt"))


def assert_machine_clean(outcome):
    alive = [pid for pid in runs.started_pids(outcome) if fw.alive(pid)]
    assert not alive
    world = outcome.world
    assert not (world.roots.cgroup / "rt-isolated/t26r").exists()
    state = (world.roots.sys / "kernel/sched_ext/state").read_text()
    assert state.strip() == "disabled"


ALL_RUN_FILES = ("result.txt", "runner.log", "commands.txt", "tools.log")


def test_disk_full_during_the_window_still_runs_the_whole_stop_path(
        tmp_path, monkeypatch, capsys):
    # Act
    outcome = run_with_filling_disk(tmp_path, monkeypatch, ALL_RUN_FILES)

    # Assert
    try:
        assert_machine_clean(outcome)
        printed = capsys.readouterr().out.splitlines()
        assert "left_running=none" in printed
        assert printed[-1] == "result=error"
        assert "record_write_errors=0" not in printed
        assert any(line.startswith("record_write_errors=")
                   for line in printed)
        assert outcome.exit_code == 1
    finally:
        runs.kill_leftovers(outcome)


def test_lost_result_lines_turn_a_completed_run_into_error(
        tmp_path, monkeypatch, capsys):
    # Act: only result.txt refuses writes; the run itself completes
    outcome = run_with_filling_disk(tmp_path, monkeypatch, ("result.txt",))

    # Assert
    try:
        assert_machine_clean(outcome)
        printed = capsys.readouterr().out.splitlines()
        assert "reason=record_write" in printed
        assert printed[-1] == "result=error"
        assert "runner_log_write_errors=0" in printed
        assert outcome.exit_code == 1
    finally:
        runs.kill_leftovers(outcome)


def test_signal_while_starting_timpani_n_still_records_its_pid(
        tmp_path, monkeypatch):
    # Arrange: SIGTERM arrives while timpani-n is being started
    real_start_child = r_case_ctx.start_child

    def start_child(spec, *args, **kwargs):
        child = real_start_child(spec, *args, **kwargs)
        if spec.label == "n":
            os.kill(os.getpid(), signal.SIGTERM)
        return child

    monkeypatch.setattr(r_case_ctx, "start_child", start_child)

    # Act
    outcome = runs.run(tmp_path)

    # Assert
    try:
        values = outcome.result
        assert values["result"] == "interrupted"
        assert values["n_pid"].isdigit()
        assert "n_start_unix" in values
        assert "detach waited=1" in outcome.text("runner.log")
        runs.assert_clean(outcome, "interrupted", 1)
    finally:
        runs.kill_leftovers(outcome)
