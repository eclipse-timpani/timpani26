# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/recovery_stop.py (request building and
the handling of the answer; no network).

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import sys

import grpc
import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SCRIPTS_DIR)
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import recovery_stop  # noqa: E402  (path set above)
import schedinfo_pb2  # noqa: E402

WORKLOAD = "verify_wl_cbs"


class FakeStub:
    """Stands in for RecoveryServiceStub: records the call, answers."""

    def __init__(self, status=0, error=None):
        self.status = status
        self.error = error
        self.calls = []

    def EnforceRecoveryPolicy(self, command, timeout):  # noqa: N802
        self.calls.append((command, timeout))
        if self.error is not None:
            raise self.error
        return schedinfo_pb2.Response(status=self.status)


def run_main(stub, *argv):
    targets = []

    def make_stub(target):
        targets.append(target)
        return stub

    status = recovery_stop.main(list(argv), make_stub=make_stub)
    return status, targets


# ----------------------------------------------------------------- request

def test_command_names_the_workload_and_the_stop_policy():
    command = recovery_stop.build_command(WORKLOAD)

    assert command.workload_id == WORKLOAD
    assert command.recovery_policy == schedinfo_pb2.RECOVERY_STOP


def test_command_without_a_workload_is_refused():
    with pytest.raises(ValueError):
        recovery_stop.build_command("")


def test_stop_is_sent_once_with_the_timeout():
    stub = FakeStub(status=0)

    status = recovery_stop.send_stop(stub, WORKLOAD, timeout_s=2.5)

    assert status == 0
    assert len(stub.calls) == 1
    command, timeout = stub.calls[0]
    assert command.workload_id == WORKLOAD
    assert timeout == 2.5


# -------------------------------------------------------------------- main

def test_main_sends_to_the_default_port_of_timpani_o(capsys):
    stub = FakeStub(status=0)

    status, targets = run_main(stub, "--workload-id", WORKLOAD)

    out = capsys.readouterr().out
    assert status == recovery_stop.EXIT_OK
    assert targets == ["localhost:50052"]
    assert f"workload_id={WORKLOAD}\n" in out
    assert "recovery_policy=RECOVERY_STOP\n" in out
    assert "sent_unix=" in out
    assert out.rstrip().endswith("status=0")


def test_main_uses_the_given_host_and_port(capsys):
    stub = FakeStub(status=0)

    _, targets = run_main(stub, "--workload-id", WORKLOAD, "--host",
                          "127.0.0.1", "--port", "50152")

    capsys.readouterr()
    assert targets == ["127.0.0.1:50152"]


def test_answer_that_is_not_ok_is_an_error_and_is_printed(capsys):
    stub = FakeStub(status=-1)

    status, _ = run_main(stub, "--workload-id", WORKLOAD)

    assert status == recovery_stop.EXIT_ERROR
    assert "status=-1\n" in capsys.readouterr().out


def test_failed_request_is_reported_and_not_retried(capsys):
    stub = FakeStub(error=grpc.RpcError("unavailable"))

    status, _ = run_main(stub, "--workload-id", WORKLOAD)

    captured = capsys.readouterr()
    assert status == recovery_stop.EXIT_ERROR
    assert captured.err.startswith("error: the request failed")
    assert "status=" not in captured.out
    assert len(stub.calls) == 1


@pytest.mark.parametrize("argv", [
    [],
    ["--workload-id", ""],
    ["--workload-id", WORKLOAD, "--port", "0"],
    ["--workload-id", WORKLOAD, "--port", "70000"],
    ["--workload-id", WORKLOAD, "--timeout-s", "0"],
])
def test_bad_arguments_are_usage_errors_and_send_nothing(argv, capsys):
    stub = FakeStub()

    status, _ = run_main(stub, *argv)

    capsys.readouterr()
    assert status == recovery_stop.EXIT_USAGE
    assert stub.calls == []


# ------------------------------------------------- missing Python packages

def test_missing_grpc_packages_give_an_error_line_not_a_traceback(
        monkeypatch, capsys):
    def no_modules():
        raise ImportError("No module named 'grpc'")

    monkeypatch.setattr(recovery_stop, "load_modules", no_modules)

    status = recovery_stop.main(["--workload-id", "verify_wl_cbs"])

    captured = capsys.readouterr()
    assert status == recovery_stop.EXIT_ERROR
    assert "error: " in captured.err
    assert "No module named 'grpc'" in captured.err
    assert "sent_unix=" not in captured.out


def test_usage_error_does_not_need_the_grpc_packages(monkeypatch, capsys):
    def no_modules():
        raise AssertionError("the packages must not be loaded")

    monkeypatch.setattr(recovery_stop, "load_modules", no_modules)

    assert recovery_stop.main([]) == recovery_stop.EXIT_USAGE
