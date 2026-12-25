# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/kmsg_delta.py.

The fixtures are small environment reports with the section layout of
env_report.sh (sections "== <name> ==", the "kernel settings" lines and the
"kernel log" section) and real sched_ext kernel log texts recorded on the
targets in bundle P (env_*_running.txt); some timestamps and pids are
synthetic.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import sys

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import kmsg_delta as kmsg  # noqa: E402  (path set above)

WEIGHT = '[1414490.382347] sched_ext: "timpani" does not implement cgroup cpu.weight'
ENABLED = '[1414490.382549] sched_ext: BPF scheduler "timpani" enabled (partial)'
WEIGHT_2 = '[1414520.512000] sched_ext: "timpani" does not implement cgroup cpu.weight'
ENABLED_2 = '[1414520.512230] sched_ext: BPF scheduler "timpani" enabled (partial)'
STALL = ('[1414551.145770] sched_ext: BPF scheduler "timpani" disabled '
         '(runnable task stall)')
STALL_DETAIL = ("[1414551.145773] sched_ext: timpani: cbs_task[140001] failed"
                " to run for 30.126s")
UNREGISTERED = ('[1414600.100000] sched_ext: BPF scheduler "timpani" disabled'
                ' (unregistered from user space)')
RUNTIME_ERROR = ('[1414102.277546] sched_ext: BPF scheduler "timpani" disabled'
                 ' (runtime error)')
MIGRATION = ("[1414102.277550] sched_ext: timpani: SCX_DSQ_LOCAL[_ON] cannot "
             "move migration disabled tt_task[137394] from CPU 2 to 3")
FILLER = [f"[14130{n:02d}.000000] sched_ext: filler line {n}"
          for n in range(60)]


def kernel_log(lines, earlier=None, marker=None):
    out = ["", "== kernel log ==",
           "sched_ext lines of dmesg (the latest 60 at most):"]
    if marker is not None:
        return out + [f"  {marker}"]
    if earlier is not None:
        out.append(f"  ({earlier} earlier not listed)")
    return out + [f"  {line}" for line in lines]


def settings(events=None):
    out = ["", "== kernel settings ==", "sched_ext_state: enabled"]
    if events is None:
        return out + ["sched_ext_events: (not available: "
                      "/sys/kernel/sched_ext/root/events)"]
    return out + ["sched_ext_events:"] + [f"  {name} {value}"
                                          for name, value in events]


def report(lines, earlier=None, events=None, marker=None):
    return "\n".join(["== report ==", "tool: env_report.sh"]
                     + settings(events) + kernel_log(lines, earlier, marker)
                     + ["", "== end of report =="]) + "\n"


def write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return str(path)


def section_of(text, name):
    return kmsg.sections(text.split("\n")).get(name)


def log_of(text):
    return kmsg.parse_kernel_log(section_of(text, kmsg.KERNEL_LOG))


def events_of(text):
    return kmsg.parse_events(section_of(text, kmsg.SETTINGS))


def value_of(out, key):
    for line in out.splitlines():
        if line.startswith(key + "="):
            return line[len(key) + 1:]
    raise AssertionError(f"no line for {key} in:\n{out}")


def run_main(tmp_path, capsys, argv):
    code = kmsg.main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


# Kernel log section ---------------------------------------------------------

def test_parse_kernel_log_returns_earlier_count_when_marker_line_exists():
    log = log_of(report([WEIGHT, ENABLED], earlier=1389))

    assert log == kmsg.KernelLog("ok", 1389, (WEIGHT, ENABLED))


def test_parse_kernel_log_returns_ok_with_no_lines_when_section_says_no_sched_ext_line():
    log = log_of(report([], marker="(no sched_ext line)"))

    assert log == kmsg.KernelLog("ok", 0, ())


def test_parse_kernel_log_returns_failed_when_dmesg_failed():
    log = log_of(report([], marker="(failed, exit 1) dmesg: read kernel "
                                   "buffer failed: Operation not permitted"))

    assert log.status == "failed"


def test_parse_kernel_log_returns_not_available_when_dmesg_is_missing():
    log = log_of(report([], marker="(not available: dmesg not found)"))

    assert log.status == "not_available"


def test_parse_kernel_log_returns_no_section_when_section_is_absent():
    assert kmsg.parse_kernel_log(None).status == "no_section"


def test_parse_kernel_log_returns_empty_when_section_has_no_listed_line():
    log = kmsg.parse_kernel_log(
        ("sched_ext lines of dmesg (the latest 60 at most):", ""))

    assert log.status == "empty"


# New lines --------------------------------------------------------------------

def test_new_lines_returns_lines_after_last_before_line_when_it_is_listed():
    before = log_of(report([WEIGHT, ENABLED], earlier=1389))
    end = log_of(report([WEIGHT, ENABLED, WEIGHT_2, ENABLED_2], earlier=1389))

    assert kmsg.new_lines(before, end) == (WEIGHT_2, ENABLED_2)


def test_new_lines_returns_none_when_last_before_line_scrolled_out():
    before = log_of(report([WEIGHT, ENABLED], earlier=1389))
    end = log_of(report(FILLER, earlier=1450))

    assert kmsg.new_lines(before, end) is None


def test_new_lines_returns_all_lines_when_before_has_none_and_end_has_no_marker():
    before = log_of(report([], marker="(no sched_ext line)"))
    end = log_of(report([WEIGHT, ENABLED]))

    assert kmsg.new_lines(before, end) == (WEIGHT, ENABLED)


def test_new_lines_returns_none_when_before_has_none_and_end_has_marker():
    before = log_of(report([], marker="(no sched_ext line)"))
    end = log_of(report(FILLER, earlier=3))

    assert kmsg.new_lines(before, end) is None


def test_new_lines_returns_empty_when_nothing_changed():
    before = log_of(report([WEIGHT, ENABLED], earlier=1389))

    assert kmsg.new_lines(before, before) == ()


def test_new_lines_returns_none_when_a_report_is_not_ok():
    before = log_of(report([], marker="(not available: dmesg not found)"))
    end = log_of(report([WEIGHT]))

    assert kmsg.new_lines(before, end) is None


def test_new_lines_works_when_dmesg_lines_have_no_timestamp():
    plain = ['sched_ext: BPF scheduler "timpani" enabled (partial)',
             'sched_ext: BPF scheduler "timpani" disabled (runtime error)',
             'sched_ext: BPF scheduler "timpani" enabled (partial)']
    before = log_of(report(plain[:2]))
    end = log_of(report(plain))

    assert kmsg.new_lines(before, end) == (plain[2],)


# Delta keys -------------------------------------------------------------------

def test_delta_counts_one_stall_when_stall_and_detail_lines_are_new():
    keys = dict(kmsg.delta_keys((STALL, STALL_DETAIL)))

    assert keys["kmsg_new_stall"] == "1"
    assert keys["kmsg_new_disabled"] == "1"
    assert keys["kmsg_new_lines"] == "2"


def test_delta_counts_abnormal_disable_when_reason_is_runtime_error():
    keys = dict(kmsg.delta_keys((RUNTIME_ERROR, MIGRATION)))

    assert keys["kmsg_new_disabled_abnormal"] == "1"
    assert keys["kmsg_new_stall"] == "0"


def test_delta_does_not_count_abnormal_when_reason_is_unregistered_from_user_space():
    keys = dict(kmsg.delta_keys((UNREGISTERED,)))

    assert keys["kmsg_new_disabled"] == "1"
    assert keys["kmsg_new_disabled_abnormal"] == "0"


def test_delta_returns_na_and_no_line_keys_when_new_lines_are_unknown():
    pairs = kmsg.delta_keys(None)

    keys = dict(pairs)
    assert keys["kmsg_new_lines"] == "n/a"
    assert keys["kmsg_new_lines_not_listed"] == "n/a"
    assert not any(key.startswith("kmsg_new_line_") for key, _ in pairs)


def test_report_lists_at_most_20_new_lines_when_25_are_new():
    new = tuple(f"[1.{n:06d}] sched_ext: line {n}" for n in range(25))

    pairs = kmsg.delta_keys(new)

    keys = dict(pairs)
    assert "kmsg_new_line_20" in keys and "kmsg_new_line_21" not in keys
    assert keys["kmsg_new_line_1"] == new[0]
    assert keys["kmsg_new_lines_not_listed"] == "5"


# Events -----------------------------------------------------------------------

def test_parse_events_returns_values_when_block_has_scx_ev_lines():
    events = events_of(report([], marker="(no sched_ext line)", events=[
        ("SCX_EV_SELECT_CPU_FALLBACK", "0"),
        ("SCX_EV_ENQ_SKIP_MIGRATION_DISABLED", "4"),
        ("SCX_EV_BYPASS_DURATION", "18828885")]))

    assert events == kmsg.Events("ok", (
        ("SCX_EV_SELECT_CPU_FALLBACK", 0),
        ("SCX_EV_ENQ_SKIP_MIGRATION_DISABLED", 4),
        ("SCX_EV_BYPASS_DURATION", 18828885)), 0)


def test_parse_events_returns_not_available_when_file_is_missing_on_kernel():
    events = events_of(report([], marker="(no sched_ext line)"))

    assert events.status == "not_available"


def test_parse_events_returns_no_line_when_report_is_older_than_the_line():
    events = kmsg.parse_events(("sched_ext_state: enabled", ""))

    assert events.status == "no_line"


def test_parse_events_counts_malformed_when_value_is_not_a_number():
    events = events_of(report([], marker="(no sched_ext line)", events=[
        ("SCX_EV_BYPASS_DURATION", "lots"),
        ("SCX_EV_ENQ_SKIP_EXITING", "0")]))

    assert events.malformed == 1
    assert events.values == (("SCX_EV_ENQ_SKIP_EXITING", 0),)


def test_report_prints_design_event_keys_na_when_running_report_is_not_given(
        tmp_path, capsys):
    events = [("SCX_EV_ENQ_SKIP_MIGRATION_DISABLED", "2")]
    before = write(tmp_path, "env_before.txt", report([WEIGHT]))
    end = write(tmp_path, "env_end.txt", report([WEIGHT], events=events))

    code, out, _ = run_main(tmp_path, capsys, [before, end])

    assert code == 0
    assert value_of(out, "running_file") == "none"
    assert value_of(out, "scx_events_running_status") == "not_given"
    assert value_of(out, "scx_ev_enq_skip_migration_disabled_running") == "n/a"
    assert value_of(out, "scx_ev_enq_skip_migration_disabled_end") == "2"


def test_report_prints_after_disable_reason_when_after_report_is_given(
        tmp_path, capsys):
    before = write(tmp_path, "env_before.txt", report([WEIGHT]))
    end = write(tmp_path, "env_end.txt", report([WEIGHT, ENABLED]))
    after = write(tmp_path, "env_after.txt",
                  report([WEIGHT, ENABLED, UNREGISTERED]))

    code, out, _ = run_main(tmp_path, capsys, [before, end, "--after", after])

    assert code == 0
    assert value_of(out, "after_file") == "env_after.txt"
    assert value_of(out, "kmsg_status_after") == "ok"
    assert value_of(out, "kmsg_after_new_lines") == "1"
    assert value_of(out, "kmsg_after_new_disabled") == "1"
    assert (value_of(out, "kmsg_after_disable_reason")
            == "unregistered from user space")


def test_report_prints_after_reason_none_when_no_disable_line_is_new(
        tmp_path, capsys):
    before = write(tmp_path, "env_before.txt", report([WEIGHT]))
    end = write(tmp_path, "env_end.txt", report([WEIGHT, ENABLED]))
    after = write(tmp_path, "env_after.txt", report([WEIGHT, ENABLED]))

    code, out, _ = run_main(tmp_path, capsys, [before, end, "--after", after])

    assert code == 0
    assert value_of(out, "kmsg_after_disable_reason") == "none"


EXPECTED_REPORT = """\
tool=kmsg_delta
tool_version=1
before_file=env_before.txt
end_file=env_end.txt
running_file=env_running.txt
after_file=none
kmsg_status_before=ok
kmsg_status_end=ok
kmsg_total_before=1449
kmsg_total_end=1453
kmsg_new_lines=4
kmsg_new_sched_ext=4
kmsg_new_enabled=1
kmsg_new_disabled=1
kmsg_new_disabled_abnormal=1
kmsg_new_stall=1
kmsg_new_line_1=[1414520.512000] sched_ext: "timpani" does not implement cgroup cpu.weight
kmsg_new_line_2=[1414520.512230] sched_ext: BPF scheduler "timpani" enabled (partial)
kmsg_new_line_3=[1414551.145770] sched_ext: BPF scheduler "timpani" disabled (runnable task stall)
kmsg_new_line_4=[1414551.145773] sched_ext: timpani: cbs_task[140001] failed to run for 30.126s
kmsg_new_lines_not_listed=0
kmsg_status_after=not_given
kmsg_after_new_lines=n/a
kmsg_after_new_disabled=n/a
kmsg_after_disable_reason=n/a
scx_events_running_status=ok
scx_events_end_status=ok
scx_events_malformed_lines=0
scx_ev_enq_skip_migration_disabled_running=0
scx_ev_enq_skip_migration_disabled_end=3
scx_ev_bypass_duration_running=18828885
scx_ev_bypass_duration_end=18828885
"""


def test_report_matches_worked_example_when_given_example_reports(
        tmp_path, capsys):
    before = write(tmp_path, "env_before.txt", report(
        FILLER[:58] + [WEIGHT, ENABLED], earlier=1389))
    end = write(tmp_path, "env_end.txt", report(
        FILLER[4:58] + [WEIGHT, ENABLED, WEIGHT_2, ENABLED_2, STALL,
                        STALL_DETAIL], earlier=1393, events=[
            ("SCX_EV_ENQ_SKIP_MIGRATION_DISABLED", "3"),
            ("SCX_EV_BYPASS_DURATION", "18828885")]))
    running = write(tmp_path, "env_running.txt", report(
        FILLER[:58] + [WEIGHT, ENABLED], earlier=1389, events=[
            ("SCX_EV_ENQ_SKIP_MIGRATION_DISABLED", "0"),
            ("SCX_EV_BYPASS_DURATION", "18828885")]))

    code, out, err = run_main(tmp_path, capsys, [before, end, running])

    assert (code, err) == (0, "")
    assert out == EXPECTED_REPORT


def test_main_returns_1_when_file_has_no_kernel_sections(tmp_path, capsys):
    before = write(tmp_path, "env_before.txt", report([WEIGHT]))
    end = write(tmp_path, "env_end.txt", "== report ==\ntool: other\n")

    code, out, err = run_main(tmp_path, capsys, [before, end])

    assert (code, out) == (1, "")
    assert err.startswith("error: env_end.txt")


def test_main_returns_1_when_end_file_is_missing(tmp_path, capsys):
    before = write(tmp_path, "env_before.txt", report([WEIGHT]))

    code, out, err = run_main(tmp_path, capsys,
                              [before, str(tmp_path / "env_end.txt")])

    assert (code, out) == (1, "")
    assert err.startswith("error: ")


def test_main_returns_2_when_only_one_positional_argument_is_given(
        tmp_path, capsys):
    before = write(tmp_path, "env_before.txt", report([WEIGHT]))

    code, out, _ = run_main(tmp_path, capsys, [before])

    assert (code, out) == (2, "")
