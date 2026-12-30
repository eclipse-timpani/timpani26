# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/fault_sink.py.

Most tests need no gRPC: the server, the generated modules and the clock
are replaced by small fakes. The tests that need grpcio or protobuf skip
themselves when the package is missing, so the rest of the file still runs
under a Python without them.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import fault_sink  # noqa: E402  (path set above)

FAULT_T = 1796347700.401227
START_T = 1796347680.150123
SUBPROCESS_WAIT_S = 10.0
SIGTERM_EXIT_LIMIT_S = 5.0


def request(workload_id="verify_wl_cbs", node_id="t26s2",
            task_name="cbs_task", type_value=0, cumulative_dmiss=0,
            **extra):
    return SimpleNamespace(workload_id=workload_id, node_id=node_id,
                           task_name=task_name, type=type_value,
                           cumulative_dmiss=cumulative_dmiss, **extra)


def record(type_value=0, t_unix=FAULT_T, count=None):
    return fault_sink.FaultRecord(
        t_unix=t_unix, workload_id="verify_wl_cbs", node_id="t26s2",
        task_name="cbs_task", type_value=type_value, cumulative_dmiss=0,
        count=count)


class FakeServer:
    def __init__(self, bound=50071, error=None):
        self.bound = bound
        self.error = error
        self.calls = []

    def add_insecure_port(self, address):
        self.calls.append(("add_insecure_port", address))
        if self.error is not None:
            raise self.error
        return self.bound

    def start(self):
        self.calls.append(("start",))

    def stop(self, grace):
        self.calls.append(("stop", grace))
        return SimpleNamespace(wait=lambda: None)


class FakeStubs:
    def __init__(self):
        self.added = []

    def add_FaultServiceServicer_to_server(self, servicer, server):
        self.added.append((servicer, server))


class Harness:
    """Fakes for main(): modules, a server factory and its arguments."""

    def __init__(self, server=None):
        self.server = server or FakeServer()
        self.stubs = FakeStubs()
        self.made = []

    def modules(self):
        return SimpleNamespace(), None, self.stubs

    def make_server(self, executor, options):
        self.made.append(options)
        return self.server

    def main(self, argv):
        return fault_sink.main(argv, modules=self.modules,
                               make_server=self.make_server,
                               should_stop=lambda: True,
                               now=lambda: START_T)


# ----------------------------------------------------------------- format

def test_formats_a_fault_line_with_every_field():
    line = fault_sink.format_fault(record())

    assert line == (f"fault t={FAULT_T:.6f} workload_id=verify_wl_cbs "
                    "node_id=t26s2 task_name=cbs_task type=UNKNOWN "
                    "cumulative_dmiss=0 type_value=0 count=n/a")


def test_fault_line_carries_type_number_name_and_count():
    # Arrange
    mit = record(type_value=4, count=3)

    # Act
    line = fault_sink.format_fault(mit)

    # Assert
    assert line.endswith("type=MIT_VIOLATION cumulative_dmiss=0 "
                         "type_value=4 count=3")


def test_names_type_0_unknown_and_type_1_dmiss():
    assert fault_sink.type_name(0) == "UNKNOWN"
    assert fault_sink.type_name(1) == "DMISS"


@pytest.mark.parametrize("value, name", [
    (2, "BUDGET_EXCEED"), (3, "WATCHDOG"), (4, "MIT_VIOLATION")])
def test_names_the_fault_types_of_the_code_under_test(value, name):
    assert fault_sink.type_name(value) == name


def test_count_is_read_from_the_request_when_the_stubs_have_it():
    # Arrange
    with_count = request(type_value=4, count=7)

    # Act
    found = fault_sink.record_from_request(with_count, lambda: FAULT_T)

    # Assert
    assert found.count == 7


def test_count_is_none_when_the_stubs_have_no_count_field():
    found = fault_sink.record_from_request(request(), lambda: FAULT_T)

    assert found.count is None


def test_summary_keeps_its_version_1_keys_with_new_types_as_other():
    # Arrange
    records = (record(1, 10.0), record(2, 11.0), record(4, 12.0, count=2))

    # Act
    line = fault_sink.format_summary(fault_sink.summarize(records))

    # Assert
    assert line == ("summary faults=3 type_UNKNOWN=0 type_DMISS=1 "
                    "type_other=2 first_t=10.000000 last_t=12.000000")


def test_names_an_undefined_type_invalid_with_its_number():
    assert fault_sink.type_name(7) == "INVALID_7"


@pytest.mark.parametrize("text, expected", [
    ("a b", '"a b"'),
    ("a=b", '"a=b"'),
    ("", '""'),
    ('say "x"', '"say \\"x\\""'),
    ("cbs_task", "cbs_task"),
])
def test_quotes_a_value_that_contains_a_space_an_equals_sign_or_is_empty(
        text, expected):
    assert fault_sink.format_value(text) == expected


def test_listening_line_starts_with_the_port():
    line = fault_sink.format_listening(50071, "127.0.0.1", START_T)

    assert line == f"listening port=50071 address=127.0.0.1 t={START_T:.6f}"


# --------------------------------------------------------------- servicer

def test_servicer_answers_status_0_and_records_the_fault():
    lines = []
    log = fault_sink.FaultLog(lines.append)
    servicer = fault_sink.SinkServicer(
        make_response=lambda status: SimpleNamespace(status=status),
        log=log, now=lambda: FAULT_T)

    reply = servicer.NotifyFault(request(type_value=1, cumulative_dmiss=3),
                                 context=None)

    assert reply.status == 0
    assert len(log.records()) == 1
    assert log.records()[0].type_value == 1
    assert lines == [fault_sink.format_fault(log.records()[0])]
    assert "type=DMISS cumulative_dmiss=3" in lines[0]


def test_fault_log_keeps_no_record_when_the_line_cannot_be_written():
    def failing_emit(line):
        raise OSError(28, "No space left on device")

    log = fault_sink.FaultLog(failing_emit)
    record = fault_sink.record_from_request(request(), lambda: FAULT_T)

    with pytest.raises(OSError):
        log.add(record)

    assert log.records() == ()


def test_servicer_stamps_the_fault_with_the_injected_clock():
    log = fault_sink.FaultLog(lambda line: None)
    servicer = fault_sink.SinkServicer(
        make_response=lambda status: SimpleNamespace(status=status),
        log=log, now=lambda: 12.5)

    servicer.NotifyFault(request(), context=None)

    assert log.records()[0].t_unix == 12.5


# ---------------------------------------------------------------- summary

def test_summary_counts_faults_per_type_and_other():
    records = (record(0, 10.0), record(1, 11.0), record(0, 12.0),
               record(9, 13.0))

    line = fault_sink.format_summary(fault_sink.summarize(records))

    assert line == ("summary faults=4 type_UNKNOWN=2 type_DMISS=1 "
                    "type_other=1 first_t=10.000000 last_t=13.000000")


def test_summary_without_faults_prints_zero_counts_and_na_times():
    line = fault_sink.format_summary(fault_sink.summarize(()))

    assert line == ("summary faults=0 type_UNKNOWN=0 type_DMISS=0 "
                    "type_other=0 first_t=n/a last_t=n/a")


# ------------------------------------------------------------------- main

def test_main_returns_1_when_the_port_is_busy(tmp_path, capsys):
    harness = Harness(FakeServer(bound=0))
    out = tmp_path / "sink.txt"

    status = harness.main(["--out", str(out)])

    assert status == fault_sink.EXIT_ERROR
    assert "cannot listen on 127.0.0.1:50071" in capsys.readouterr().err
    assert out.read_text() == "fault_sink_version=2\n"


def test_main_returns_1_when_binding_raises(tmp_path, capsys):
    harness = Harness(FakeServer(error=RuntimeError("Failed to bind")))

    status = harness.main(["--out", str(tmp_path / "sink.txt")])

    assert status == fault_sink.EXIT_ERROR
    assert "Failed to bind" in capsys.readouterr().err


def test_main_returns_1_when_grpc_is_missing(tmp_path, capsys):
    def missing():
        raise ImportError("No module named 'grpc'")

    status = fault_sink.main(["--out", str(tmp_path / "sink.txt")],
                             modules=missing)

    assert status == fault_sink.EXIT_ERROR
    assert "scripts/requirements.txt" in capsys.readouterr().err
    assert not (tmp_path / "sink.txt").exists()


def test_main_returns_1_when_the_out_file_exists(tmp_path, capsys):
    out = tmp_path / "sink.txt"
    out.write_text("earlier record\n")

    status = Harness().main(["--out", str(out)])

    assert status == fault_sink.EXIT_ERROR
    assert out.read_text() == "earlier record\n"
    assert "exists; give a new file" in capsys.readouterr().err


@pytest.mark.parametrize("port", ["0", "65536", "x"])
def test_main_returns_2_for_a_port_outside_1_to_65535(
        tmp_path, capsys, port):
    status = Harness().main(["--out", str(tmp_path / "s.txt"),
                             "--port", port])

    capsys.readouterr()
    assert status == fault_sink.EXIT_USAGE


def test_main_returns_2_for_an_unknown_option(tmp_path, capsys):
    status = Harness().main(["--out", str(tmp_path / "s.txt"), "--fast"])

    capsys.readouterr()
    assert status == fault_sink.EXIT_USAGE


def test_main_returns_2_for_an_empty_host(tmp_path, capsys):
    status = Harness().main(["--out", str(tmp_path / "s.txt"),
                             "--host", ""])

    capsys.readouterr()
    assert status == fault_sink.EXIT_USAGE


def test_main_creates_the_server_with_so_reuseport_0(tmp_path):
    harness = Harness()

    harness.main(["--out", str(tmp_path / "sink.txt")])

    assert harness.made == [(("grpc.so_reuseport", 0),)]
    assert len(harness.stubs.added) == 1


def test_main_writes_stop_and_summary_lines_after_a_stop_request(
        tmp_path, capsys):
    out = tmp_path / "sink.txt"

    status = Harness().main(["--out", str(out)])

    lines = out.read_text().splitlines()
    stdout = capsys.readouterr().out.splitlines()
    assert status == fault_sink.EXIT_OK
    assert lines[0] == "fault_sink_version=2"
    assert lines[1] == (f"listening port=50071 address=127.0.0.1 "
                        f"t={START_T:.6f}")
    assert lines[2] == f"stop signal=n/a t={START_T:.6f}"
    assert lines[3].startswith("summary faults=0 ")
    assert len(lines) == 4
    assert stdout == [lines[1], lines[3]]


def test_main_stops_the_server_with_a_grace_of_1_s(tmp_path):
    harness = Harness()

    harness.main(["--out", str(tmp_path / "sink.txt")])

    assert ("stop", 1.0) in harness.server.calls
    assert harness.server.calls.index(("start",)) < harness.server.calls.index(
        ("stop", 1.0))


def test_main_prints_home_as_dollar_home(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    out = tmp_path / "sink.txt"
    out.write_text("")

    Harness().main(["--out", str(out)])

    assert "error: $HOME/sink.txt exists" in capsys.readouterr().err


def test_main_restores_the_signal_handlers(tmp_path):
    before = signal.getsignal(signal.SIGTERM)

    Harness().main(["--out", str(tmp_path / "sink.txt")])

    assert signal.getsignal(signal.SIGTERM) is before


def test_wait_for_stop_sleeps_in_slices_until_asked():
    answers = iter([False, False, True])
    slept = []

    fault_sink.wait_for_stop(lambda: next(answers), slept.append)

    assert slept == [fault_sink.WAIT_SLICE_S] * 2


def test_main_loads_the_stubs_of_the_given_directory(tmp_path, monkeypatch):
    # Arrange
    asked = []
    stubs = FakeStubs()

    def fake_load(stubs_dir=None):
        asked.append(stubs_dir)
        return SimpleNamespace(), None, stubs
    monkeypatch.setattr(fault_sink, "load_modules", fake_load)

    # Act
    status = fault_sink.main(
        ["--out", str(tmp_path / "s.txt"), "--stubs-dir", "/code/scripts"],
        make_server=lambda executor, options: FakeServer(),
        should_stop=lambda: True, now=lambda: START_T)

    # Assert
    assert status == fault_sink.EXIT_OK
    assert asked == ["/code/scripts"]


def test_main_without_stubs_dir_loads_the_default_stubs(tmp_path,
                                                        monkeypatch):
    asked = []
    monkeypatch.setattr(fault_sink, "load_modules", lambda stubs_dir=None: (
        asked.append(stubs_dir) or (SimpleNamespace(), None, FakeStubs())))

    fault_sink.main(["--out", str(tmp_path / "s.txt")],
                    make_server=lambda executor, options: FakeServer(),
                    should_stop=lambda: True, now=lambda: START_T)

    assert asked == [None]


def test_stub_directory_is_the_parent_of_the_tool_directory():
    assert Path(fault_sink.SCRIPTS_DIR).name == "scripts"
    assert (Path(fault_sink.SCRIPTS_DIR) / "schedinfo_pb2_grpc.py").is_file()


# ------------------------------------------------- with grpcio / protobuf

def test_type_names_match_the_generated_module():
    pytest.importorskip("google.protobuf")
    import schedinfo_pb2

    generated = {value: name for name, value in
                 schedinfo_pb2.FaultType.items()}

    # TYPE_NAMES is the whole enum; FAULT_TYPE_NAMES is the subset that the
    # version 1 summary line counts by name, so it must be a part of it.
    assert generated == fault_sink.TYPE_NAMES
    assert fault_sink.FAULT_TYPE_NAMES.items() <= generated.items()


def test_real_server_answers_notify_fault_with_status_0():
    grpc = pytest.importorskip("grpc")
    _, schedinfo_pb2, schedinfo_pb2_grpc = fault_sink.load_modules()
    lines = []
    log = fault_sink.FaultLog(lines.append)
    servicer = fault_sink.SinkServicer(schedinfo_pb2.Response, log,
                                       time.time)
    server, port = fault_sink.start_server(grpc, schedinfo_pb2_grpc,
                                           servicer, "127.0.0.1", 0)
    try:
        with grpc.insecure_channel(f"127.0.0.1:{port}") as channel:
            stub = schedinfo_pb2_grpc.FaultServiceStub(channel)
            reply = stub.NotifyFault(
                schedinfo_pb2.FaultInfo(workload_id="w", node_id="t26s2",
                                        task_name="cbs_task",
                                        type=schedinfo_pb2.DMISS,
                                        cumulative_dmiss=2),
                timeout=SUBPROCESS_WAIT_S)
    finally:
        server.stop(grace=None).wait()

    assert reply.status == 0
    assert len(lines) == 1
    assert lines[0].startswith("fault t=")
    assert "type=DMISS cumulative_dmiss=2" in lines[0]


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def test_sigterm_ends_the_sink_with_exit_0_and_a_summary(tmp_path):
    pytest.importorskip("grpc")
    out = tmp_path / "sink.txt"
    program = subprocess.Popen(
        [sys.executable, fault_sink.__file__, "--out", str(out),
         "--port", str(free_port())],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        first = program.stdout.readline()
        program.send_signal(signal.SIGTERM)
        status = program.wait(timeout=SIGTERM_EXIT_LIMIT_S)
    finally:
        program.kill()
        program.stdout.close()
        program.stderr.close()

    assert first.startswith("listening port=")
    assert status == fault_sink.EXIT_OK
    lines = out.read_text().splitlines()
    assert lines[-2].startswith("stop signal=SIGTERM t=")
    assert lines[-1].startswith("summary faults=0 ")
