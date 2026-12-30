# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Tests for scripts/target-verify/load_check.py.

The tool starts timpani-n. Here a small Python program with that file name
stands in for it, and /proc and /sys are a small copy given through
LOAD_CHECK_SYSROOT, so the tests also run on a machine that is not Linux
and never load a scheduler. What a real timpani-n and a real kernel do is
not covered here.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import signal
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import load_check  # noqa: E402  (path set above)
from test_env_report import (  # noqa: E402
    FAKE_DMESG, FAKE_PS, FAKE_SS, write, write_program)

RUN_S = "1"
STOP_WAIT_S = "5"
SHORT_STOP_WAIT_S = "1"
# Limit of one tool in the test of a tool that hangs: long enough for the
# tools that do not hang to start and end on a loaded machine (0.3 s was
# not), and the test waits it out once per report.
HANG_TOOL_TIMEOUT_S = 3.0
FILES_OF_A_RUN = ("load_check.txt", "n.log", "n_stats.txt", "scx.txt",
                  "env_before.txt", "env_running.txt", "env_after.txt")

FAKE_NODE_HEAD = """#!/usr/bin/env python3
import signal, sys, time
print("args: " + " ".join(sys.argv[1:]), flush=True)
"""
# Runs until SIGINT, then prints what timpani-n prints at shutdown.
FAKE_NODE_NORMAL = FAKE_NODE_HEAD + """
stop = []
signal.signal(signal.SIGINT, lambda *_: stop.append(True))
print("[BpfLoader] Injecting isolated_cpu_mask=0xc banking_enabled=0 "
      "into BPF .rodata", flush=True)
print("[main] Backup replenisher started: the kick program passed its "
      "probe.", flush=True)
while not stop:
    time.sleep(0.05)
print("\\nShutting down...", flush=True)
print("[main] Backup replenisher stats: running=1 runs=0 kicks=0 failed=0 "
      "slowed_down=0 wake_late_max_us=0 promotions=0 refills=0 "
      "late_avg_us=0 late_max_us=0 late_le_50us=0 late_le_100us=0 "
      "late_le_500us=0 late_le_1000us=0 late_le_5000us=0 late_gt_5000us=0 "
      "final=1", flush=True)
"""
FAKE_NODE_FAILS = FAKE_NODE_HEAD + """
print("Failed to load BPF programs.", flush=True)
sys.exit(1)
"""
FAKE_NODE_KILLS_ITSELF = FAKE_NODE_HEAD + """
import os
os.kill(os.getpid(), signal.SIGKILL)
"""
FAKE_NODE_IGNORES_SIGINT = FAKE_NODE_HEAD + """
signal.signal(signal.SIGINT, signal.SIG_IGN)
while True:
    time.sleep(0.05)
"""


@pytest.fixture
def target(tmp_path, monkeypatch):
    """A fake target: sysroot, tools on PATH, a build with a timpani-n."""
    root = tmp_path / "sysroot"
    write(root / "sys/kernel/sched_ext/state", "disabled\n")
    write(root / "proc/1/comm", "systemd\n")
    for name, text in (("ps", FAKE_PS), ("ss", FAKE_SS),
                       ("dmesg", FAKE_DMESG)):
        write_program(tmp_path / "bin" / name, text)
    write_program(tmp_path / "build" / "timpani-n", FAKE_NODE_NORMAL)
    (tmp_path / "repo").mkdir()
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    monkeypatch.setenv(load_check.SYSROOT_VARIABLE, str(root))
    return tmp_path


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def run_check(target: Path, *extra: str, stop_wait_s: str = STOP_WAIT_S):
    """Run the tool; returns (exit status, output directory)."""
    out = target / "out"
    argv = ["--build", str(target / "build"), "--repo", str(target / "repo"),
            "--out", str(out), "--run-s", RUN_S,
            "--stop-wait-s", stop_wait_s, "--port", str(free_port())]
    return load_check.main(argv + list(extra)), out


def use_tools(target: Path, monkeypatch, replaced: dict) -> None:
    """Give the tool a tools directory in which some tools are replaced."""
    tools = target / "tools"
    tools.mkdir()
    for path in load_check.TOOLS_DIR.iterdir():
        if path.is_file() and path.name not in replaced:
            (tools / path.name).symlink_to(path)
    for name, text in replaced.items():
        write_program(tools / name, text)
    monkeypatch.setattr(load_check, "TOOLS_DIR", tools)


def node_was_stopped_cleanly(out: Path) -> bool:
    return "Shutting down..." in (out / "n.log").read_text()


def record_of(out: Path) -> dict:
    lines = (out / "load_check.txt").read_text().splitlines()
    return dict(line.split("=", 1) for line in lines)


# ------------------------------------------------------------- normal run

def test_normal_run_leaves_every_file_of_the_record(target):
    status, out = run_check(target)

    assert status == load_check.EXIT_OK
    for name in FILES_OF_A_RUN:
        assert (out / name).is_file(), name


def test_normal_run_is_recorded_as_completed(target):
    _, out = run_check(target)

    record = record_of(out)
    assert record["result"] == "completed"
    assert record["timpani_n_exit_status"] == "0"
    assert float(record["stop_wait_s"]) < float(STOP_WAIT_S)
    assert record["scx_watch_exit_status"] == "0"
    for label in ("before", "running", "after"):
        assert record[f"env_{label}_exit_status"] == "0"
    assert record["tool_errors"] == "0"
    assert record["sched_ext_state_after_exit"] == "disabled"
    assert "timpani_n_left_running" not in record


def test_result_is_the_last_line_of_the_record(target):
    _, out = run_check(target)

    last_line = (out / "load_check.txt").read_text().splitlines()[-1]
    assert last_line == "result=completed"


def test_timpani_n_gets_the_fixed_name_the_port_and_the_local_host(target):
    port = free_port()

    _, out = run_check(target, "--port", str(port))

    first_line = (out / "n.log").read_text().splitlines()[0]
    assert first_line == f"args: -n t26s2 -p {port} 127.0.0.1"


def test_timpani_n_is_stopped_with_sigint_and_its_log_is_summarised(target):
    _, out = run_check(target)

    assert "Shutting down..." in (out / "n.log").read_text()
    stats = (out / "n_stats.txt").read_text()
    assert "replenisher_started=1\n" in stats
    assert "shutdown_seen=1\n" in stats
    assert "stats_final=1\n" in stats


def test_state_of_sched_ext_is_recorded_until_after_the_stop(target):
    _, out = run_check(target)

    lines = (out / "scx.txt").read_text().splitlines()
    assert any(line.startswith("start ") for line in lines)
    assert lines[-1].startswith("summary ")


def test_environment_reports_name_the_build_and_the_binary(target):
    _, out = run_check(target)

    report = (out / "env_running.txt").read_text()
    assert str(target / "build" / "timpani-n") in report


# ------------------------------------------------------ nothing is started

def assert_not_started(target: Path, status: int, out: Path, reason: str):
    assert status == load_check.EXIT_NOT_STARTED
    record = record_of(out)
    assert record["result"] == "not_started"
    assert record["reason"] == reason
    assert not (out / "n.log").exists()
    assert not (out / "scx.txt").exists()


def test_attached_scheduler_stops_the_check_before_anything_starts(target):
    write(target / "sysroot/sys/kernel/sched_ext/state", "enabled\n")

    status, out = run_check(target)

    assert_not_started(target, status, out, "sched_ext_state_is_enabled")


def test_kernel_without_sched_ext_stops_the_check(target):
    (target / "sysroot/sys/kernel/sched_ext/state").unlink()

    status, out = run_check(target)

    assert_not_started(target, status, out, "sched_ext_state_is_-")


def test_running_timpani_n_stops_the_check(target):
    write(target / "sysroot/proc/4321/comm", "timpani-n\n")

    status, out = run_check(target)

    assert_not_started(target, status, out, "timpani_n_is_running_pid_4321")


def test_listener_on_the_port_stops_the_check(target):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]

        status, out = run_check(target, "--port", str(port))

    assert_not_started(target, status, out, f"port_{port}_has_a_listener")


# ----------------------------------------------------------- other endings

def test_timpani_n_that_ends_by_itself_is_recorded_not_stopped(target):
    write_program(target / "build" / "timpani-n", FAKE_NODE_FAILS)

    status, out = run_check(target)

    record = record_of(out)
    assert status == load_check.EXIT_OK
    assert record["result"] == "exited_early"
    assert record["timpani_n_exit_status"] == "1"
    assert "stop_wait_s" not in record
    assert not (out / "env_running.txt").exists()
    assert (out / "env_after.txt").is_file()
    assert "bpf_load_failed=1\n" in (out / "n_stats.txt").read_text()


def test_timpani_n_that_does_not_stop_is_left_alone_and_reported(target):
    write_program(target / "build" / "timpani-n", FAKE_NODE_IGNORES_SIGINT)

    status, out = run_check(target, stop_wait_s=SHORT_STOP_WAIT_S)

    record = record_of(out)
    try:
        assert status == load_check.EXIT_STILL_RUNNING
        assert record["result"] == "still_running"
        assert record["timpani_n_left_running"] == "1"
        # Asked once: the tool never sends a second signal.
        assert (out / "load_check.txt").read_text().count(
            "sigint_sent_unix=") == 1
        assert "timpani_n_exit_status" not in record
        os.kill(int(record["timpani_n_pid"]), 0)  # raises if it is gone
        assert (out / "env_after.txt").is_file()
        assert (out / "scx.txt").read_text().splitlines()[-1].startswith(
            "summary ")
    finally:
        os.kill(int(record["timpani_n_pid"]), signal.SIGKILL)


def test_timpani_n_ended_by_a_signal_is_a_crash_not_a_result(target):
    write_program(target / "build" / "timpani-n", FAKE_NODE_KILLS_ITSELF)

    status, out = run_check(target)

    record = record_of(out)
    assert status == load_check.EXIT_ERROR
    assert record["result"] == "crashed"
    assert record["timpani_n_exit_status"] == str(-signal.SIGKILL)
    assert (out / "env_after.txt").is_file()


def test_program_that_cannot_be_executed_starts_nothing_else(target):
    write_program(target / "build" / "timpani-n", "not a program\n")

    status, out = run_check(target)

    record = record_of(out)
    assert status == load_check.EXIT_NOT_STARTED
    assert record["result"] == "not_started"
    assert record["reason"] == "timpani_n_could_not_be_started"
    assert "timpani_n_pid" not in record
    assert record["scx_watch_exit_status"] == "0"


def test_watch_without_a_first_sample_stops_the_check(target, monkeypatch):
    use_tools(target, monkeypatch,
              {"scx_watch.py": "import sys\nsys.exit(5)\n"})

    status, out = run_check(target)

    assert_not_started(target, status, out,
                       "scx_watch_wrote_no_first_sample")
    assert record_of(out)["scx_watch_exit_status"] == "5"


# -------------------------------------- timpani-n is stopped in every case

def test_failing_tool_is_counted_and_does_not_stop_the_check(
        target, monkeypatch):
    use_tools(target, monkeypatch,
              {"env_report.sh": "#!/usr/bin/env bash\nexit 7\n"})

    status, out = run_check(target)

    record = record_of(out)
    assert status == load_check.EXIT_OK
    assert record["result"] == "completed"
    assert record["env_running_exit_status"] == "7"
    assert record["tool_errors"] == "3"
    assert node_was_stopped_cleanly(out)


def test_tool_that_hangs_is_given_up_and_timpani_n_is_still_stopped(
        target, monkeypatch):
    use_tools(target, monkeypatch,
              {"env_report.sh": "#!/usr/bin/env bash\nexec sleep 30\n"})
    monkeypatch.setattr(load_check, "TOOL_TIMEOUT_S", HANG_TOOL_TIMEOUT_S)

    status, out = run_check(target)

    record = record_of(out)
    assert status == load_check.EXIT_OK
    assert record["env_running_exit_status"].startswith("timeout_after_")
    assert record["tool_errors"] == "3"
    assert node_was_stopped_cleanly(out)


def test_failing_step_after_the_start_still_stops_timpani_n(
        target, monkeypatch):
    real_report = load_check.Check.environment_report

    def report(self, moment):
        if moment == "running":
            raise RuntimeError("the step broke")
        real_report(self, moment)

    monkeypatch.setattr(load_check.Check, "environment_report", report)

    status, out = run_check(target)

    record = record_of(out)
    assert status == load_check.EXIT_ERROR
    assert record["result"] == "error"
    assert record["error"] == "RuntimeError: the step broke"
    assert record["timpani_n_exit_status"] == "0"
    assert node_was_stopped_cleanly(out)
    assert (out / "scx.txt").read_text().splitlines()[-1].startswith(
        "summary ")


def test_exit_status_says_when_timpani_n_is_left_running_after_an_error(
        target, monkeypatch):
    write_program(target / "build" / "timpani-n", FAKE_NODE_IGNORES_SIGINT)

    def report(self, moment):
        if moment == "running":
            raise RuntimeError("the step broke")

    monkeypatch.setattr(load_check.Check, "environment_report", report)

    status, out = run_check(target, stop_wait_s=SHORT_STOP_WAIT_S)

    record = record_of(out)
    try:
        assert status == load_check.EXIT_STILL_RUNNING
        assert record["result"] == "error"
        assert record["timpani_n_left_running"] == "1"
    finally:
        os.kill(int(record["timpani_n_pid"]), signal.SIGKILL)


def test_signal_to_the_tool_stops_timpani_n_and_ends_the_record(target):
    out = target / "out"

    def send_sigterm_once_the_node_runs():
        deadline = time.monotonic() + 30.0
        log = out / "n.log"
        while time.monotonic() < deadline:
            if log.is_file() and "probe." in log.read_text():
                os.kill(os.getpid(), signal.SIGTERM)
                return
            time.sleep(0.05)

    sender = threading.Thread(target=send_sigterm_once_the_node_runs)
    sender.start()
    try:
        status, _ = run_check(target, "--run-s", "60")
    finally:
        sender.join()

    record = record_of(out)
    assert status == load_check.EXIT_ERROR
    assert record["result"] == "interrupted"
    assert record["interrupted_by"] == "SIGTERM"
    assert record["timpani_n_exit_status"] == "0"
    assert node_was_stopped_cleanly(out)
    assert (out / "scx.txt").read_text().splitlines()[-1].startswith(
        "summary ")


def test_signal_handlers_are_put_back_after_the_check(target):
    before = [signal.getsignal(number) for number in load_check.STOP_SIGNALS]

    run_check(target)

    assert [signal.getsignal(number)
            for number in load_check.STOP_SIGNALS] == before


# ------------------------------------------------------------------- usage

def test_existing_output_directory_is_not_reused(target, capsys):
    (target / "out").mkdir()
    write(target / "out" / "kept.txt", "earlier result\n")

    status, out = run_check(target)

    assert status == load_check.EXIT_USAGE
    assert "exists" in capsys.readouterr().err
    assert [path.name for path in out.iterdir()] == ["kept.txt"]


def test_build_without_timpani_n_is_a_usage_error(target, capsys):
    (target / "build" / "timpani-n").unlink()

    status, out = run_check(target)

    assert status == load_check.EXIT_USAGE
    assert "timpani-n" in capsys.readouterr().err
    assert not out.exists()


@pytest.mark.parametrize("option, value", [
    ("--run-s", "0"), ("--run-s", "soon"), ("--stop-wait-s", "-1"),
    ("--port", "0"), ("--port", "70000"), ("--node", ""),
])
def test_bad_values_are_usage_errors_and_start_nothing(target, option, value):
    status, out = run_check(target, option, value)

    assert status == load_check.EXIT_USAGE
    assert not out.exists()


def test_missing_options_are_a_usage_error():
    assert load_check.main([]) == load_check.EXIT_USAGE


# ------------------------------------------------------------ small pieces

def test_owner_is_taken_from_sudo_when_both_ids_are_numbers():
    assert load_check.owner_from_sudo(
        {"SUDO_UID": "1000", "SUDO_GID": "1001"}) == (1000, 1001)


@pytest.mark.parametrize("environment", [
    {}, {"SUDO_UID": "1000"}, {"SUDO_UID": "me", "SUDO_GID": "1001"},
])
def test_owner_is_unknown_without_two_numeric_ids(environment):
    assert load_check.owner_from_sudo(environment) is None


def test_record_is_given_to_the_user_who_called_sudo(tmp_path):
    write(tmp_path / "out" / "n.log", "")
    changed = []

    owner = load_check.hand_over(
        tmp_path / "out", 0, {"SUDO_UID": "1000", "SUDO_GID": "1001"},
        lambda path, uid, gid: changed.append((path.name, uid, gid)))

    assert owner == "1000:1001"
    assert changed == [("out", 1000, 1001), ("n.log", 1000, 1001)]


@pytest.mark.parametrize("euid, environment", [
    (1000, {"SUDO_UID": "1000", "SUDO_GID": "1001"}), (0, {}),
])
def test_owner_is_left_alone_without_sudo_or_without_root(
        tmp_path, euid, environment):
    changed = []

    owner = load_check.hand_over(tmp_path, euid, environment,
                                 lambda *call: changed.append(call))

    assert owner is None
    assert changed == []


def test_test_hook_is_refused_when_the_tool_runs_as_root():
    hook = {load_check.SYSROOT_VARIABLE: "/tmp/copy"}

    assert "tests only" in load_check.sysroot_error(hook, 0)
    assert load_check.sysroot_error(hook, 1000) is None
    assert load_check.sysroot_error({}, 0) is None
