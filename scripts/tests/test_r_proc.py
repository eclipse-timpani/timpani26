# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/r_proc.py (runner.md 6.2): the log
line stamp, the stamping reader thread, child start, waits, the stop
ladder and short tools.

The children are real subprocesses running small Python snippets, so the
pipe handling is exercised as on the target. Time limits are short.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import io
import os
import signal

import sys
import time

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import r_proc  # noqa: E402  (path set above)

POLL_S = 0.02
JOIN_S = 5.0
PY = sys.executable


def spec(tmp_path, label, code, extra_env=()):
    return r_proc.ChildSpec(label=label, argv=(PY, "-c", code),
                            cwd=tmp_path, extra_env=tuple(extra_env),
                            log_path=tmp_path / f"{label}.log")


def run_children(tmp_path, specs):
    reader = r_proc.LineReader(time.time, POLL_S)
    reader.start()
    children = [r_proc.start_child(s, dict(os.environ), reader, time.time)
                for s in specs]
    for child in children:
        child.popen.wait(timeout=20)
    assert reader.stop(JOIN_S)
    return reader, children


def stamped_texts(path):
    lines = path.read_text().splitlines()
    parsed = [r_proc.parse_stamped(line) for line in lines]
    assert all(p is not None for p in parsed)
    return [text for _, text in parsed]


class ScriptedClock:
    """mono advances only through sleep()."""

    def __init__(self):
        self.now = 100.0
        self.clock = r_proc.Clock(wall=lambda: 1000.0 + self.now,
                                  mono=lambda: self.now, sleep=self.sleep)

    def sleep(self, seconds):
        self.now += seconds


# ------------------------------------------------------------ stamp

def test_stamp_prefixes_six_decimal_unix_time_and_newline():
    # Act
    line = r_proc.stamp(1796347681.1501234, b"[x] hello")

    # Assert
    assert line == b"1796347681.150123 [x] hello\n"


def test_split_lines_keeps_partial_tail():
    # Act
    lines, rest = r_proc.split_lines(b"ab", b"c\nde\nf")

    # Assert
    assert lines == (b"abc", b"de")
    assert rest == b"f"


def test_parse_stamped_returns_time_and_text():
    assert r_proc.parse_stamped("1796347681.150123 a b") == (
        1796347681.150123, "a b")


def test_parse_stamped_returns_none_for_unstamped_line():
    assert r_proc.parse_stamped("12:34:56 [I] text") is None
    assert r_proc.parse_stamped("1796347681.15 short") is None


# ----------------------------------------------------------- reader

def test_reader_writes_every_line_of_two_children_stamped(tmp_path):
    # Arrange
    code = "for i in range(50): print('line', i)"

    # Act
    reader, _ = run_children(tmp_path, [spec(tmp_path, "a", code),
                                        spec(tmp_path, "b", code)])

    # Assert
    for label in ("a", "b"):
        texts = stamped_texts(tmp_path / f"{label}.log")
        assert texts == [f"line {i}" for i in range(50)]
    assert ("a_log_lines", "50") in reader.report()
    assert ("b_partial_last_line", "0") in reader.report()


def test_reader_writes_whole_lines_of_stdout_and_stderr_into_one_file(
        tmp_path):
    # Arrange: pieces of a stdout line and a stderr line interleave
    code = ("import sys, time\n"
            "o, e = sys.stdout, sys.stderr\n"
            "for piece in ('out-1 ', 'out-2 ', 'out-3'):\n"
            "    o.write(piece); o.flush()\n"
            "    e.write(piece.replace('out', 'err')); e.flush()\n"
            "    time.sleep(0.05)\n"
            "o.write('\\n'); o.flush(); e.write('\\n'); e.flush()\n")

    # Act
    run_children(tmp_path, [spec(tmp_path, "c", code)])

    # Assert
    assert sorted(stamped_texts(tmp_path / "c.log")) == [
        "err-1 err-2 err-3", "out-1 out-2 out-3"]


def test_reader_writes_last_line_without_newline_and_counts_it(tmp_path):
    # Arrange
    code = "import sys; sys.stdout.write('one\\ntwo')"

    # Act
    reader, _ = run_children(tmp_path, [spec(tmp_path, "p", code)])

    # Assert
    assert stamped_texts(tmp_path / "p.log") == ["one", "two"]
    assert (tmp_path / "p.log").read_bytes().endswith(b"two\n")
    assert ("p_partial_last_line", "1") in reader.report()


def test_reader_does_not_block_a_child_that_writes_10_mb_fast(tmp_path):
    # Arrange: 10 MB in one go; a full pipe would block the child forever
    code = ("import sys\n"
            "row = 'x' * 1023 + '\\n'\n"
            "sys.stdout.write(row * 10240); sys.stdout.flush()\n")

    # Act
    started = time.monotonic()
    reader, children = run_children(tmp_path, [spec(tmp_path, "big", code)])

    # Assert
    assert children[0].popen.returncode == 0
    assert time.monotonic() - started < 20
    assert ("big_log_lines", "10240") in reader.report()


class BrokenFile(io.BytesIO):
    def write(self, data):
        raise OSError(28, "No space left on device")


def test_reader_counts_write_errors_and_keeps_reading(tmp_path):
    # Arrange
    reader = r_proc.LineReader(time.time, POLL_S,
                               opener=lambda path: BrokenFile())
    reader.start()
    child = r_proc.start_child(
        spec(tmp_path, "w", "for i in range(3): print(i)"),
        dict(os.environ), reader, time.time)

    # Act
    child.popen.wait(timeout=20)
    stopped = reader.stop(JOIN_S)

    # Assert
    assert stopped
    assert child.popen.returncode == 0
    assert ("w_write_errors", "3") in reader.report()
    assert ("w_log_lines", "0") in reader.report()


def test_reader_accepts_pipes_added_while_running(tmp_path):
    # Arrange
    reader = r_proc.LineReader(time.time, POLL_S)
    reader.start()
    time.sleep(0.1)

    # Act
    first = r_proc.start_child(spec(tmp_path, "one", "print('a')"),
                               dict(os.environ), reader, time.time)
    time.sleep(0.1)
    second = r_proc.start_child(spec(tmp_path, "two", "print('b')"),
                                dict(os.environ), reader, time.time)
    first.popen.wait(timeout=20)
    second.popen.wait(timeout=20)

    # Assert
    assert reader.stop(JOIN_S)
    assert stamped_texts(tmp_path / "one.log") == ["a"]
    assert stamped_texts(tmp_path / "two.log") == ["b"]


def test_reader_stop_returns_false_while_a_pipe_stays_open(tmp_path):
    # Arrange
    reader = r_proc.LineReader(time.time, POLL_S)
    reader.start()
    child = r_proc.start_child(spec(tmp_path, "s", "import time; "
                                    "time.sleep(30)"),
                               dict(os.environ), reader, time.time)

    # Act
    stopped = reader.stop(0.3)

    # Assert
    assert stopped is False
    child.popen.kill()
    child.popen.wait()
    assert reader.stop(JOIN_S)


# ------------------------------------------------------------ start

def test_start_child_creates_log_exclusively_and_refuses_existing_file(
        tmp_path):
    # Arrange
    reader = r_proc.LineReader(time.time, POLL_S)
    reader.start()
    (tmp_path / "x.log").write_text("old\n")

    # Act / Assert
    with pytest.raises(FileExistsError):
        r_proc.start_child(spec(tmp_path, "x", "print(1)"),
                           dict(os.environ), reader, time.time)
    assert (tmp_path / "x.log").read_text() == "old\n"
    assert reader.stop(JOIN_S)


def test_start_child_starts_a_new_session(tmp_path):
    # Arrange
    code = "import os; print(os.getsid(0) == os.getpid())"

    # Act
    _, children = run_children(tmp_path, [spec(tmp_path, "sid", code)])

    # Assert
    assert stamped_texts(tmp_path / "sid.log") == ["True"]
    assert children[0].start_unix > 0


def test_start_child_adds_extra_environment(tmp_path):
    # Arrange
    code = "import os; print(os.environ['R_TEST_VALUE'])"

    # Act
    run_children(tmp_path, [spec(tmp_path, "env", code,
                                 (("R_TEST_VALUE", "42"),))])

    # Assert
    assert stamped_texts(tmp_path / "env.log") == ["42"]


def test_read_stamped_returns_only_new_complete_lines(tmp_path):
    # Arrange
    path = tmp_path / "s.log"
    path.write_bytes(b"1.000001 first\n2.000002 second\n3.000003 par")

    # Act
    lines, offset = r_proc.read_stamped(path, 0)
    again, offset2 = r_proc.read_stamped(path, offset)

    # Assert
    assert lines == ((1.000001, "first"), (2.000002, "second"))
    assert again == ()
    assert offset2 == offset
    assert r_proc.read_stamped(tmp_path / "missing.log", 0) == ((), 0)


# ------------------------------------------------------------- wait

def test_wait_until_returns_ok_when_ready():
    # Arrange
    scripted = ScriptedClock()
    calls = []

    def ready():
        calls.append(1)
        return len(calls) >= 3

    # Act
    result = r_proc.wait_until(ready, lambda: None, 5.0, scripted.clock, 0.5)

    # Assert
    assert result.ok and result.reason == "ok"
    assert result.waited_s == pytest.approx(1.0)


def test_wait_until_times_out_with_scripted_clock():
    # Arrange
    scripted = ScriptedClock()

    # Act
    result = r_proc.wait_until(lambda: False, lambda: None, 2.0,
                               scripted.clock, 0.5)

    # Assert
    assert not result.ok
    assert result.reason == "timeout"
    assert result.waited_s == pytest.approx(2.0)


def test_wait_until_stops_at_abort_reason():
    # Arrange
    scripted = ScriptedClock()

    # Act
    result = r_proc.wait_until(lambda: True, lambda: "o exited status=1",
                               5.0, scripted.clock, 0.5)

    # Assert
    assert not result.ok
    assert result.reason == "o exited status=1"


# ------------------------------------------------------------- stop

LADDER = (r_proc.StopStep(signal.SIGINT, 1.0),
          r_proc.StopStep(signal.SIGTERM, 1.0),
          r_proc.StopStep(signal.SIGKILL, 2.0))
IGNORE_HEAD = ("import signal, sys, time\n"
               "for name in sys.argv[1:]:\n"
               "    signal.signal(getattr(signal, name), signal.SIG_IGN)\n"
               "print('ready', flush=True)\n"
               "while True: time.sleep(0.05)\n")


def started(tmp_path, label, *ignored):
    reader = r_proc.LineReader(time.time, POLL_S)
    reader.start()
    child = r_proc.start_child(
        r_proc.ChildSpec(label, (PY, "-c", IGNORE_HEAD) + ignored, tmp_path,
                         (), tmp_path / f"{label}.log"),
        dict(os.environ), reader, time.time)
    deadline = time.monotonic() + 10
    while "ready" not in (tmp_path / f"{label}.log").read_text():
        assert time.monotonic() < deadline
        time.sleep(0.02)
    return reader, child


def test_stop_child_returns_none_signal_for_exited_child(tmp_path):
    # Arrange
    _, children = run_children(tmp_path, [spec(tmp_path, "e", "pass")])

    # Act
    outcome = r_proc.stop_child(children[0], LADDER, r_proc.REAL_CLOCK,
                                POLL_S)

    # Assert
    assert outcome == r_proc.StopOutcome("none", None, 0, ())


def test_stop_child_stops_at_first_signal_that_works(tmp_path):
    # Arrange
    reader, child = started(tmp_path, "w")

    # Act
    outcome = r_proc.stop_child(child, LADDER, r_proc.REAL_CLOCK, POLL_S)

    # Assert
    assert outcome.last_signal == "SIGINT"
    assert outcome.signals_sent == ("SIGINT",)
    assert outcome.exit_status is not None
    assert outcome.stop_s is not None and outcome.stop_s < 1.0
    assert reader.stop(JOIN_S)


def test_stop_child_escalates_to_sigterm_when_sigint_is_ignored(tmp_path):
    # Arrange
    reader, child = started(tmp_path, "t", "SIGINT")

    # Act
    outcome = r_proc.stop_child(child, LADDER, r_proc.REAL_CLOCK, POLL_S)

    # Assert
    assert outcome.signals_sent == ("SIGINT", "SIGTERM")
    assert outcome.exit_status == -signal.SIGTERM
    assert 1.0 <= outcome.stop_s < 2.0
    assert reader.stop(JOIN_S)


def test_stop_child_escalates_to_sigkill_when_all_are_ignored(tmp_path):
    # Arrange
    reader, child = started(tmp_path, "k", "SIGINT", "SIGTERM")

    # Act
    outcome = r_proc.stop_child(child, LADDER, r_proc.REAL_CLOCK, POLL_S)

    # Assert
    assert outcome.last_signal == "SIGKILL"
    assert outcome.exit_status == -signal.SIGKILL
    assert reader.stop(JOIN_S)


def test_stop_child_reports_running_when_ladder_has_no_kill(tmp_path):
    # Arrange
    reader, child = started(tmp_path, "r", "SIGINT", "SIGTERM")

    # Act
    outcome = r_proc.stop_child(child, LADDER[:2], r_proc.REAL_CLOCK,
                                POLL_S)

    # Assert
    assert outcome.last_signal == "SIGTERM"
    assert outcome.exit_status is None
    assert outcome.stop_s is None
    child.popen.kill()
    child.popen.wait()
    assert reader.stop(JOIN_S)


# ------------------------------------------------------------- tools

def test_run_tool_records_timeout_and_nonzero_status(tmp_path):
    # Arrange
    log_path = tmp_path / "tools.log"

    # Act
    with open(log_path, "x") as tools_log:
        slow = r_proc.run_tool((PY, "-c", "import time; time.sleep(10)"),
                               tmp_path, dict(os.environ), None, tools_log,
                               0.3, str)
        failing = r_proc.run_tool(
            (PY, "-c", "import sys; print('out'); "
                       "print('err', file=sys.stderr); sys.exit(3)"),
            tmp_path, dict(os.environ), tmp_path / "out.txt", tools_log,
            10, str)

    # Assert
    assert slow == r_proc.ToolOutcome("timeout_after_0.3s", False)
    assert failing == r_proc.ToolOutcome("3", False)
    assert (tmp_path / "out.txt").read_text() == "out\n"
    text = log_path.read_text()
    assert text.count("--- ") == 2
    assert "err\n" in text


def test_run_tool_records_not_started_for_missing_program(tmp_path):
    # Act
    with open(tmp_path / "tools.log", "x") as tools_log:
        outcome = r_proc.run_tool(("/no/such/program",), tmp_path,
                                  dict(os.environ), None, tools_log, 5, str)

    # Assert
    assert outcome == r_proc.ToolOutcome("not_started_FileNotFoundError",
                                         False)


def test_run_tool_refuses_existing_output_file(tmp_path):
    # Arrange
    (tmp_path / "out.txt").write_text("keep\n")

    # Act
    with open(tmp_path / "tools.log", "x") as tools_log:
        outcome = r_proc.run_tool((PY, "-c", "print(1)"), tmp_path,
                                  dict(os.environ), tmp_path / "out.txt",
                                  tools_log, 5, str)

    # Assert
    assert outcome == r_proc.ToolOutcome("not_started_FileExistsError",
                                         False)
    assert (tmp_path / "out.txt").read_text() == "keep\n"


def test_run_tool_ok_for_status_zero(tmp_path):
    with open(tmp_path / "tools.log", "x") as tools_log:
        outcome = r_proc.run_tool((PY, "-c", "pass"), tmp_path,
                                  dict(os.environ), None, tools_log, 5,
                                  lambda text: text.replace(PY, "PY"))
    assert outcome == r_proc.ToolOutcome("0", True)
    assert (tmp_path / "tools.log").read_text().startswith("--- PY -c pass")


def test_signal_name_gives_sig_names():
    assert r_proc.signal_name(signal.SIGTERM) == "SIGTERM"
    assert r_proc.signal_name(999) == "999"


def test_run_tool_timeout_kills_the_children_the_tool_started(tmp_path):
    # Arrange: a shell that starts a long sleep and waits for it
    pid_file = tmp_path / "grandchild.pid"
    script = f"sleep 30 & echo $! > {pid_file}; wait"

    # Act
    with open(tmp_path / "tools.log", "x") as tools_log:
        outcome = r_proc.run_tool(("/bin/sh", "-c", script), tmp_path,
                                  dict(os.environ), None, tools_log, 1, str)

    # Assert
    assert outcome == r_proc.ToolOutcome("timeout_after_1s", False)
    grandchild = int(pid_file.read_text())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and _alive(grandchild):
        time.sleep(0.05)
    alive = _alive(grandchild)
    if alive:
        os.kill(grandchild, signal.SIGKILL)
    assert not alive


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


# ------------------------------------------------------------ signal_child

class FakeProcess:
    def __init__(self, status=None, error=None):
        self.status, self.error, self.sent = status, error, []

    def poll(self):
        return self.status

    def send_signal(self, sig):
        if self.error is not None:
            raise self.error
        self.sent.append(sig)


def fake_child(tmp_path, **kwargs):
    return r_proc.Child("app", FakeProcess(**kwargs), tmp_path / "a.log", 1.0)


def test_signal_child_sends_the_signal_to_a_running_child(tmp_path):
    child = fake_child(tmp_path)

    assert r_proc.signal_child(child, signal.SIGSTOP) is None
    assert child.popen.sent == [signal.SIGSTOP]


def test_signal_child_gives_the_reason_when_nothing_was_sent(tmp_path):
    ended = fake_child(tmp_path, status=3)
    refused = fake_child(tmp_path, error=PermissionError(1, "not allowed"))

    assert r_proc.signal_child(None, signal.SIGCONT) == "not_started"
    assert r_proc.signal_child(ended, signal.SIGCONT) == "exited_status_3"
    assert ended.popen.sent == []
    assert r_proc.signal_child(refused, signal.SIGCONT) == \
        "PermissionError: not allowed"
