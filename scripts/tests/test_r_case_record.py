# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/r_case_record.py: result.txt,
runner.log and commands.txt writers, the scx_watch keys (runner.md 6.7
"Scheduler"), the statistics command lines (6.8) and the irq snapshot
writer (6.9). Pure functions on text and files under tmp_path.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import errno
import io
import os
import sys
from pathlib import Path

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import irq_delta  # noqa: E402  (path set above)
import r_case_record as rec  # noqa: E402
import r_config  # noqa: E402

SCX = """start t=100.000 state=disabled ops=- enable_seq=3 nr_rejected=0
change t=101.000 state=enabled ops=timpani enable_seq=4 nr_rejected=0
heartbeat t=111.000 state=enabled ops=timpani enable_seq=4 nr_rejected=0
change t=120.000 state=enabled ops=timpani enable_seq=4 nr_rejected=1
change t=130.000 state=disabled ops=- enable_seq=4 nr_rejected=1
change t=140.000 state=enabled ops=timpani enable_seq=5 nr_rejected=1
end t=150.000 state=disabled ops=- enable_seq=5 nr_rejected=1
summary samples=50 changes=4 enabled_samples=30 first_state=disabled
"""


def test_record_writes_key_value_lines_and_echoes_them():
    # Arrange
    out = io.StringIO()
    echoed = []
    record = rec.Record(out, echoed.append)

    # Act
    record.note("device", "b1")
    record.note("rep", 2)
    record.note("device", "a")

    # Assert
    assert out.getvalue() == "device=b1\nrep=2\ndevice=a\n"
    assert echoed == ["device=b1", "rep=2", "device=a"]
    assert record.get("device") == "a"
    assert record.get("missing") is None


def test_event_log_writes_time_with_three_decimals_and_keys():
    # Arrange
    out = io.StringIO()
    events = rec.EventLog(out, lambda: 1796347681.12345)

    # Act
    events.event("step_ok", name="o", s="1.250")
    events.event("t0")

    # Assert
    assert out.getvalue() == ("t=1796347681.123 step_ok name=o s=1.250\n"
                              "t=1796347681.123 t0\n")


class FullStream(io.StringIO):
    """A stream whose writes fail like a full disk."""

    def write(self, text):
        raise OSError(errno.ENOSPC, "No space left on device")


def broken_pipe(_line):
    raise BrokenPipeError(errno.EPIPE, "Broken pipe")


def test_record_keeps_value_and_counts_error_when_the_file_write_fails():
    # Arrange
    echoed = []
    record = rec.Record(FullStream(), echoed.append)

    # Act
    record.note("left_running", "none")

    # Assert
    assert record.get("left_running") == "none"
    assert record.write_errors == 1
    assert echoed == ["left_running=none"]


def test_record_keeps_writing_the_file_when_the_echo_fails():
    # Arrange
    out = io.StringIO()
    record = rec.Record(out, broken_pipe)

    # Act
    record.note("result", "completed")

    # Assert
    assert out.getvalue() == "result=completed\n"
    assert record.echo_errors == 1
    assert record.write_errors == 0


def test_record_counts_write_to_a_closed_file_as_error():
    # Arrange
    out = io.StringIO()
    out.close()
    record = rec.Record(out, lambda line: None)

    # Act
    record.note("rep", 1)

    # Assert
    assert record.write_errors == 1
    assert record.get("rep") == "1"


def test_event_log_counts_write_errors_instead_of_raising():
    # Arrange
    events = rec.EventLog(FullStream(), lambda: 1.0)

    # Act
    events.event("stop_path_start", reason="error")

    # Assert
    assert events.write_errors == 1


def test_commands_line_shows_home_as_dollar_home(tmp_path):
    # Arrange
    out = io.StringIO()
    home = tmp_path / "home"
    commands = rec.Commands(out, lambda: 5.0,
                            lambda p: r_config.show_path(Path(p), home))

    # Act
    commands.add("o", home / "t26s2" / "out",
                 (str(home / "t26s2/build/o/timpani-o"), "-c", "a b"))

    # Assert
    assert out.getvalue() == (
        "t=5.000 label=o cwd=$HOME/t26s2/out "
        "cmd=$HOME/t26s2/build/o/timpani-o -c 'a b'\n")


def test_show_text_replaces_every_home_occurrence(tmp_path):
    home = tmp_path / "h"
    text = f"python3 {home}/x.py --out {home}/y"
    assert rec.show_text(text, home) == "python3 $HOME/x.py --out $HOME/y"


def test_scx_changes_before_stop_counts_changes_after_enable_only():
    # Act
    value = rec.scx_changes_before_stop(rec.parse_scx(SCX), 135.0)

    # Assert: the change at 120 and the disable at 130; not the enable
    assert value == "2"


def test_scx_changes_before_stop_ignores_enable_seq_only_change():
    # Arrange: enable_seq is raised just after the state became enabled
    text = ("start t=1.000 state=disabled ops=- enable_seq=3 nr_rejected=0\n"
            "change t=2.000 state=enabled ops=timpani enable_seq=3 "
            "nr_rejected=0\n"
            "change t=3.000 state=enabled ops=timpani enable_seq=4 "
            "nr_rejected=0\n")

    # Act
    value = rec.scx_changes_before_stop(rec.parse_scx(text), 10.0)

    # Assert
    assert value == "0"


def test_scx_changes_before_stop_counts_disable_and_enable_again():
    # Arrange
    text = ("start t=1.000 state=disabled ops=- enable_seq=3 nr_rejected=0\n"
            "change t=2.000 state=enabled ops=timpani enable_seq=4 "
            "nr_rejected=0\n"
            "change t=3.000 state=disabled ops=- enable_seq=4 "
            "nr_rejected=0\n"
            "change t=4.000 state=enabled ops=timpani enable_seq=5 "
            "nr_rejected=0\n")

    # Act
    value = rec.scx_changes_before_stop(rec.parse_scx(text), 10.0)

    # Assert
    assert value == "2"


def test_scx_changes_before_stop_is_na_without_enable():
    lines = rec.parse_scx("start t=1.000 state=disabled ops=-\n")
    assert rec.scx_changes_before_stop(lines, 5.0) == "n/a"


def test_scx_enabled_until_stop_reads_last_line_before_stop():
    lines = rec.parse_scx(SCX)
    assert rec.scx_enabled_until_stop(lines, 125.0) == "1"
    assert rec.scx_enabled_until_stop(lines, 135.0) == "0"
    assert rec.scx_enabled_until_stop((), 135.0) == "n/a"


def test_scx_disabled_after_stop_s_uses_first_disable_after_stop():
    lines = rec.parse_scx(SCX)
    assert rec.scx_disabled_after_stop_s(lines, 125.5, 160.0) == "4.500"
    assert rec.scx_disabled_after_stop_s(lines, 131.0, 160.0) == "n/a"
    assert rec.scx_disabled_after_stop_s(lines, None, 160.0) == "n/a"


def test_parse_scx_skips_lines_without_time_or_state():
    lines = rec.parse_scx("summary samples=1\nchange t=x state=enabled\n"
                          "change t=2.000 state=enabled ops=t\n")
    assert lines == (rec.ScxLine("change", 2.0, "enabled"),)


def stat_inputs(tmp_path, files, **overrides):
    for name in files:
        (tmp_path / name).write_text("x\n")
    values = dict(python="PY", tools_dir=Path("/TV"), run_dir=tmp_path,
                  window=(1.5, 3.25), gpdata=False, consumer=True,
                  cpus="3,2")
    values.update(overrides)
    return rec.StatInputs(**values)


def by_key(calls):
    return {call.key: call for call in calls}


def test_stat_calls_give_the_commands_of_the_spec(tmp_path):
    # Arrange
    files = ("n.log", "o.log", "producer.log", "consumer.log",
             "irq_start.txt", "irq_end.txt", "env_before.txt",
             "env_end.txt", "env_running.txt", "env_after.txt",
             "t26s2.gpdata", "clock.txt")
    inputs = stat_inputs(tmp_path, files, gpdata=True)

    # Act
    calls = by_key(rec.stat_calls(inputs))

    # Assert
    assert calls["n_stats"].argv == ("PY", "/TV/timpani_log_stats.py",
                                     "n.log", "--window", "1.500000",
                                     "3.250000")
    assert calls["o_stats"].argv == ("PY", "/TV/o_log_stats.py", "o.log")
    assert calls["app_stats"].argv == (
        "PY", "/TV/app_log_stats.py", "--producer", "producer.log",
        "--consumer", "consumer.log", "--from-unix", "1.500000",
        "--to-unix", "3.250000")
    assert calls["irq_stats"].argv == ("PY", "/TV/irq_delta.py",
                                       "irq_start.txt", "irq_end.txt",
                                       "--cpus", "3,2")
    assert calls["kmsg_stats"].argv == (
        "PY", "/TV/kmsg_delta.py", "env_before.txt", "env_end.txt",
        "env_running.txt", "--after", "env_after.txt")
    assert calls["gp_stats"].argv == (
        "PY", "/TV/gpdata_stats.py", "t26s2.gpdata", "--discard-s", "10",
        "--from-us", "1500000", "--to-us", "3250000")
    assert calls["gpev_tt"].argv == (
        "PY", "/TV/gpdata_events.py", "t26s2.gpdata", "--mode", "tt",
        "--discard-s", "10", "--from-us", "1500000", "--to-us", "3250000",
        "--clock", "clock.txt")
    assert calls["gpev_cbs"].argv[4] == "cbs"
    assert calls["gpev_tt"].out == "gpev_tt.txt"
    assert calls["n_stats"].out == "n_stats.txt"


def test_stat_calls_skip_tools_whose_input_is_missing(tmp_path):
    # Arrange: no logs at all, no window
    inputs = stat_inputs(tmp_path, (), window=None, gpdata=True)

    # Act
    calls = rec.stat_calls(inputs)

    # Assert
    assert [c.key for c in calls] == list(rec.STAT_KEYS)
    assert all(c.argv is None for c in calls)


def test_n_stats_call_has_no_window_option_without_a_window(tmp_path):
    # Arrange
    inputs = stat_inputs(tmp_path, ("n.log",), window=None)

    # Act
    calls = by_key(rec.stat_calls(inputs))

    # Assert
    assert calls["n_stats"].argv == ("PY", "/TV/timpani_log_stats.py",
                                     "n.log")


def test_stat_calls_leave_out_optional_files_and_consumer(tmp_path):
    # Arrange
    files = ("producer.log", "consumer.log", "env_before.txt",
             "env_end.txt", "t26s2.gpdata")
    inputs = stat_inputs(tmp_path, files, consumer=False, gpdata=True)

    # Act
    calls = by_key(rec.stat_calls(inputs))

    # Assert
    assert "--consumer" not in calls["app_stats"].argv
    assert calls["kmsg_stats"].argv == ("PY", "/TV/kmsg_delta.py",
                                        "env_before.txt", "env_end.txt")
    assert calls["gpev_cbs"].argv is None
    assert calls["gpev_tt"].argv is not None


def test_stat_calls_leave_out_clock_without_a_clock_file(tmp_path):
    # Arrange: a run without clock sampler (bundle B) has no clock.txt
    inputs = stat_inputs(tmp_path, ("t26s2.gpdata",), gpdata=True)

    # Act
    calls = by_key(rec.stat_calls(inputs))

    # Assert
    assert "--clock" not in calls["gpev_tt"].argv
    assert calls["gpev_tt"].argv[-2:] == ("--to-us", "3250000")


def test_stat_calls_skip_gpdata_tools_without_gpdata_build(tmp_path):
    inputs = stat_inputs(tmp_path, ("t26s2.gpdata",), gpdata=False)
    calls = by_key(rec.stat_calls(inputs))
    assert calls["gp_stats"].argv is None
    assert calls["gpev_tt"].argv is None


def test_write_irq_uses_the_irq_delta_snapshot_text(tmp_path):
    # Arrange
    roots = r_config.Roots.under(tmp_path)
    roots.proc.mkdir(parents=True)
    (roots.proc / "interrupts").write_text(
        "           CPU0       CPU1\n  1:         10         20   IO-APIC"
        "    1-edge      i8042\nLOC:        100        200   Local timer "
        "interrupts\n")
    (roots.proc / "softirqs").write_text(
        "                    CPU0       CPU1\n          HI:          0     "
        "     1\n")
    path = tmp_path / "irq_start.txt"

    # Act
    rec.write_irq(path, roots, lambda: 12.5)

    # Assert
    text = path.read_text()
    assert text.startswith("irq_snapshot_version=1\nt_unix=12.500000\n")
    snapshot = irq_delta.parse_snapshot(text)
    assert snapshot.t_us == 12_500_000


def test_write_irq_notes_unreadable_proc_file(tmp_path):
    # Arrange
    roots = r_config.Roots.under(tmp_path)
    roots.proc.mkdir(parents=True)
    (roots.proc / "softirqs").write_text("    CPU0\n HI: 0\n")

    # Act
    rec.write_irq(tmp_path / "irq_end.txt", roots, lambda: 1.0)

    # Assert
    text = (tmp_path / "irq_end.txt").read_text()
    assert "--- /proc/interrupts\n(not available: FileNotFoundError" in text


def test_format_helpers_print_na_for_unknown():
    assert rec.fmt3(None) == "n/a"
    assert rec.fmt3(1.23456) == "1.235"
    assert rec.fmt6(2.5) == "2.500000"
    assert rec.fmt6(None) == "n/a"
