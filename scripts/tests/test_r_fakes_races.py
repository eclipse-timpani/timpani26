# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Tests of the fakes of the case-runner tests (scripts/tests/r_fakes) at the
two places where the order of two processes decided what a runner test
saw. Each test fixes the order, so it does not depend on the load of the
machine.

Fake timpani-n, mode n_bpf_fails: the runner answers the line "Failed to
load BPF programs." with its stop signal. The fake has to end with status
1 also when that signal arrives before its exit, as a program does that
is already leaving with the failure status. The test sends the signal at
the earliest moment, right after the line.

Fake kernel (world.FakeKernel): it writes "disabled" into the sched_ext
state file when the fake timpani-n is gone, while the runner reads that
file. The file has to be replaced in one step; a file that is emptied and
then written is read as "unreadable" in between.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import subprocess
import sys

import pytest

FAKES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "r_fakes")
sys.path.insert(0, FAKES_DIR)

import world as fw  # noqa: E402  (path set above)

BPF_FAILURE_STATUS = 1
FAKE_EXIT_S = 30.0
# Runs the fake in this interpreter and raises the stop signal as soon as
# the failure line is written (argv: the r_fakes directory, the signal).
SIGNAL_AFTER_FAILURE_LINE = """
import signal
import sys

sys.path.insert(0, sys.argv[1])
import fakelib
import fake_timpani_n

STOP = getattr(signal, sys.argv[2])
real_say = fakelib.say


def say(text, stream=None):
    real_say(text, stream)
    if text == "Failed to load BPF programs.":
        signal.raise_signal(STOP)


fakelib.say = say
fake_timpani_n.main()
"""


def run_fake_with_signal_after_failure_line(tmp_path, signal_name):
    root, shared = tmp_path / "root", tmp_path / "shared"
    root.mkdir()
    shared.mkdir()
    env = dict(os.environ, FAKE_ROOT=str(root), FAKE_SHARED=str(shared),
               FAKE_MODE="n_bpf_fails")
    return subprocess.run(
        [sys.executable, "-c", SIGNAL_AFTER_FAILURE_LINE, FAKES_DIR,
         signal_name],
        env=env, cwd=str(tmp_path), capture_output=True, text=True,
        timeout=FAKE_EXIT_S)


def pid_of_an_ended_process() -> int:
    ended = subprocess.run([sys.executable, "-c", "import os; "
                            "print(os.getpid())"],
                           capture_output=True, text=True, check=True)
    return int(ended.stdout)


@pytest.mark.parametrize("signal_name", ["SIGINT", "SIGTERM"])
def test_bpf_failure_exits_1_when_the_stop_signal_arrives_before_the_exit(
        tmp_path, signal_name):
    # Arrange / Act
    done = run_fake_with_signal_after_failure_line(tmp_path, signal_name)

    # Assert
    assert "Failed to load BPF programs." in done.stderr
    assert done.returncode == BPF_FAILURE_STATUS, done.stderr


def test_fake_kernel_detach_replaces_the_state_file_in_one_step(tmp_path):
    # Arrange: an attached scheduler whose timpani-n is gone
    world = fw.build_world(tmp_path, "", "b1")
    state = world.roots.sys / "kernel" / "sched_ext" / "state"
    state.write_text("enabled\n")
    (world.shared / "n_pid").write_text(str(pid_of_an_ended_process()))
    file_before = state.stat().st_ino

    # Act
    fw.FakeKernel(world)._detach()

    # Assert: a new file under the old name, not the old one rewritten
    assert state.read_text() == "disabled\n"
    assert state.stat().st_ino != file_before
