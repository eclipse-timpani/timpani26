# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/gpdata_stats.py.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import sys

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import gpdata_stats  # noqa: E402  (path set above)


def gp_line(task: str, cpu: int, wake: int, start: int, stop: int,
            node: str = "node1") -> str:
    """One line in the format written by timpani-n/src/gpdata_writer.cpp."""
    return f"{task:<16} 0 0 {node}-C{cpu} 0 {wake} {start} {stop} 0\n"


def write_gpdata(tmp_path, lines) -> str:
    path = tmp_path / "node1.gpdata"
    path.write_text("".join(lines))
    return str(path)


# ---------------------------------------------------------------- parsing

def test_parse_line_reads_task_cpu_and_times():
    # Arrange
    line = gp_line("tt_task", 3, 1000, 1004, 1500)

    # Act
    segment = gpdata_stats.parse_line(line)

    # Assert
    assert segment == gpdata_stats.Segment("tt_task", 3, 1000, 1004, 1500)


def test_parse_line_takes_cpu_after_last_dash_c_when_node_name_has_dashes():
    line = gp_line("cbs_task", 2, 10, 20, 30, node="sh-rpi5-1")

    segment = gpdata_stats.parse_line(line)

    assert segment.cpu == 2
    assert segment.task == "cbs_task"


@pytest.mark.parametrize("line", [
    "",
    "\n",
    "tt_task 0 0 node1-C3 0 1000 1004\n",          # too few fields
    "tt_task 0 0 node1 0 1000 1004 1500 0\n",       # no CPU marker
    "tt_task 0 0 node1-Cx 0 1000 1004 1500 0\n",    # CPU is not a number
    "tt_task 0 0 node1-C3 0 abc 1004 1500 0\n",     # time is not a number
    "tt_task 0 0 node1-C3 0 1000 900 1500 0\n",     # start before wakeup
    "tt_task 0 0 node1-C3 0 1000 1004 1001 0\n",    # stop before start
])
def test_parse_line_returns_none_for_a_malformed_line(line):
    assert gpdata_stats.parse_line(line) is None


def test_load_counts_parsed_and_skipped_lines(tmp_path):
    path = write_gpdata(tmp_path, [
        gp_line("tt_task", 3, 1000, 1004, 1500),
        "garbage line\n",
        gp_line("cbs_task", 2, 1600, 1610, 2000),
    ])

    loaded = gpdata_stats.load(path)

    assert loaded.total_lines == 3
    assert loaded.skipped_lines == 1
    assert len(loaded.segments) == 2


# ------------------------------------------------------------ activations

def test_segments_with_the_same_wakeup_form_one_activation():
    # A task that is preempted is written as two lines with the same wakeup.
    segments = (
        gpdata_stats.Segment("cbs_task", 2, 1000, 1010, 1400),
        gpdata_stats.Segment("cbs_task", 2, 1000, 1900, 2300),
        gpdata_stats.Segment("cbs_task", 2, 21000, 21010, 21500),
    )

    activations = gpdata_stats.activations_of(segments, "cbs_task")

    assert len(activations) == 2
    first = activations[0]
    assert first.wake == 1000
    assert first.first_start == 1010
    assert first.run_us == (1400 - 1010) + (2300 - 1900)
    assert first.segments == 2


def test_activations_are_ordered_by_wakeup_even_if_lines_are_not():
    segments = (
        gpdata_stats.Segment("tt_task", 3, 40000, 40004, 40500),
        gpdata_stats.Segment("tt_task", 3, 20000, 20004, 20500),
    )

    activations = gpdata_stats.activations_of(segments, "tt_task")

    assert [a.wake for a in activations] == [20000, 40000]


def test_activations_of_ignores_other_tasks():
    segments = (
        gpdata_stats.Segment("tt_task", 3, 1000, 1004, 1500),
        gpdata_stats.Segment("cbs_task", 2, 1600, 1610, 2000),
    )

    assert len(gpdata_stats.activations_of(segments, "tt_task")) == 1


def test_discard_drops_activations_in_the_first_seconds():
    activations = (
        gpdata_stats.Activation(1_000_000, 1_000_010, 100, 1),
        gpdata_stats.Activation(9_000_000, 9_000_010, 100, 1),
        gpdata_stats.Activation(12_000_000, 12_000_010, 100, 1),
    )

    kept = gpdata_stats.discard_before(activations, origin_us=1_000_000,
                                       discard_s=10)

    assert [a.wake for a in kept] == [12_000_000]


# ------------------------------------------------------------- CPU counts

def test_cpu_counts_are_per_task_and_per_cpu():
    segments = (
        gpdata_stats.Segment("cbs_task", 2, 1000, 1010, 1400),
        gpdata_stats.Segment("cbs_task", 3, 21000, 21010, 21400),
        gpdata_stats.Segment("cbs_task", 2, 41000, 41010, 41400),
        gpdata_stats.Segment("tt_task", 3, 500, 504, 900),
    )

    counts = gpdata_stats.cpu_counts(segments)

    assert counts == {"cbs_task": {2: 2, 3: 1}, "tt_task": {3: 1}}


# ----------------------------------------------------------------- stats

def test_percentile_uses_the_nearest_rank_method():
    values = tuple(range(1, 101))  # 1..100

    assert gpdata_stats.percentile(values, 50) == 50
    assert gpdata_stats.percentile(values, 99) == 99
    assert gpdata_stats.percentile(values, 100) == 100
    assert gpdata_stats.percentile((7,), 99) == 7


def test_percentile_rank_is_exact_when_the_rank_is_a_whole_number():
    # 7 / 100.0 * 100 is 7.000000000000001 in floating point; the rank is 7.
    assert gpdata_stats.percentile(tuple(range(1, 101)), 7) == 7
    assert gpdata_stats.percentile(tuple(range(1, 51)), 14) == 7


def test_percentile_of_no_values_is_none():
    assert gpdata_stats.percentile((), 99) is None


def test_summary_of_values():
    summary = gpdata_stats.summarize((4, 1, 3, 2))

    assert summary.count == 4
    assert summary.minimum == 1
    assert summary.maximum == 4
    assert summary.mean == pytest.approx(2.5)
    assert summary.p50 == 2
    assert summary.p99 == 4


def test_summary_of_no_values_has_count_zero_and_no_numbers():
    summary = gpdata_stats.summarize(())

    assert summary.count == 0
    assert summary.minimum is None
    assert summary.mean is None


# --------------------------------------------------------------- spacing

def test_spacing_is_the_difference_of_consecutive_wakeups():
    activations = (
        gpdata_stats.Activation(0, 5, 100, 1),
        gpdata_stats.Activation(20_000, 20_005, 100, 1),
        gpdata_stats.Activation(39_700, 39_705, 100, 1),
    )

    assert gpdata_stats.spacings(activations) == (20_000, 19_700)


def test_early_count_counts_spacings_below_window_minus_tolerance():
    # window 20,000 and tolerance 50: the limit is 19,950.
    values = (20_000, 19_950, 19_949, 19_700, 1_640_000)

    assert gpdata_stats.count_below(values, 20_000 - 50) == 2


# ----------------------------------------------------------- chain delay

def test_chain_delay_is_measured_from_the_latest_source_wakeup_before():
    source = (
        gpdata_stats.Activation(0, 4, 100, 1),
        gpdata_stats.Activation(20_000, 20_004, 100, 1),
        gpdata_stats.Activation(40_000, 40_004, 100, 1),
    )
    sink = (
        # 300 after the source wakeup at 0, 650 after the one at 20,000.
        gpdata_stats.Activation(300, 310, 100, 1),
        gpdata_stats.Activation(20_650, 20_660, 100, 1),
    )

    assert gpdata_stats.chain_delays(source, sink) == (300, 650)


def test_chain_delay_skips_a_sink_wakeup_that_has_no_earlier_source_wakeup():
    source = (gpdata_stats.Activation(1_000, 1_004, 100, 1),)
    sink = (
        gpdata_stats.Activation(500, 510, 100, 1),
        gpdata_stats.Activation(1_200, 1_210, 100, 1),
    )

    assert gpdata_stats.chain_delays(source, sink) == (200,)


# ------------------------------------------------------------------- CLI

def make_run(tmp_path) -> str:
    lines = []
    for i in range(5):
        t = i * 20_000
        lines.append(gp_line("tt_task", 3, t, t + 4, t + 500))
        lines.append(gp_line("cbs_task", 2, t + 600, t + 620, t + 2_000))
    # One early consumer wakeup: 19,700 after the previous one.
    lines.append(gp_line("tt_task", 3, 100_000, 100_004, 100_500))
    lines.append(gp_line("cbs_task", 2, 100_300, 100_320, 101_800))
    return write_gpdata(tmp_path, lines)


def test_main_prints_one_report_with_the_fixed_keys(tmp_path, capsys):
    path = make_run(tmp_path)

    code = gpdata_stats.main([path])

    out = capsys.readouterr().out
    assert code == 0
    assert "lines_total=12" in out
    assert "lines_skipped=0" in out
    assert "percentile_method=nearest-rank" in out
    assert "cpu tt_task C3=6" in out
    assert "cpu cbs_task C2=6" in out
    assert "spacing tt_task count=5 min=20000 max=20000 below_19950=0" in out
    assert "spacing cbs_task count=5 min=19700 max=20000 below_19950=1" in out
    assert "wake_latency tt_task count=6" in out
    assert "chain tt_task->cbs_task count=6 min=300" in out


def test_main_uses_the_window_option(tmp_path, capsys):
    # The shortest spacing of the CBS task is 19,700.
    path = make_run(tmp_path)

    code = gpdata_stats.main([path, "--window-us", "19750", "--tol-us", "0"])

    out = capsys.readouterr().out
    assert code == 0
    assert "spacing cbs_task count=5 min=19700 max=20000 below_19750=1" in out


def test_main_uses_the_tolerance_option(tmp_path, capsys):
    path = make_run(tmp_path)

    code = gpdata_stats.main([path, "--window-us", "19750", "--tol-us", "100"])

    out = capsys.readouterr().out
    assert code == 0
    assert "spacing cbs_task count=5 min=19700 max=20000 below_19650=0" in out


def test_main_reports_a_missing_file_and_returns_2(tmp_path, capsys):
    code = gpdata_stats.main([str(tmp_path / "missing.gpdata")])

    err = capsys.readouterr().err
    assert code == 2
    assert "cannot read" in err


def test_main_reports_a_task_that_is_absent(tmp_path, capsys):
    path = write_gpdata(tmp_path, [gp_line("tt_task", 3, 0, 4, 500)])

    code = gpdata_stats.main([path])

    out = capsys.readouterr().out
    assert code == 0
    assert "spacing cbs_task count=0" in out
    assert "cpu cbs_task (no lines)" in out


def test_main_uses_the_task_name_options(tmp_path, capsys):
    path = write_gpdata(tmp_path, [
        gp_line("radar", 3, 0, 4, 500),
        gp_line("fcw", 2, 600, 620, 2_000),
        gp_line("tt_task", 1, 700, 704, 900),
    ])

    code = gpdata_stats.main([path, "--tt", "radar", "--cbs", "fcw"])

    out = capsys.readouterr().out
    assert code == 0
    assert "cpu radar C3=1" in out
    assert "cpu fcw C2=1" in out
    assert "chain radar->fcw count=1 min=600" in out
    assert "activations tt_task" not in out


def test_main_discards_from_the_earliest_wakeup_of_any_task(tmp_path, capsys):
    # Another task wakes first, at 0; the cut is 1 s after that wakeup.
    path = write_gpdata(tmp_path, [
        gp_line("other", 0, 0, 4, 100),
        gp_line("tt_task", 3, 900_000, 900_004, 900_500),
        gp_line("tt_task", 3, 1_000_000, 1_000_004, 1_000_500),
        gp_line("tt_task", 3, 1_020_000, 1_020_004, 1_020_500),
    ])

    code = gpdata_stats.main([path, "--discard-s", "1"])

    out = capsys.readouterr().out
    assert code == 0
    assert "activations tt_task count=2 split=0" in out
    assert "discard_s=1.00" in out


def test_main_counts_cpus_only_after_the_discarded_time(tmp_path, capsys):
    # The task runs on CPU 2 in the dropped first second, then on CPU 3.
    path = write_gpdata(tmp_path, [
        gp_line("tt_task", 2, 0, 4, 500),
        gp_line("tt_task", 3, 1_000_000, 1_000_004, 1_000_500),
        gp_line("tt_task", 3, 1_020_000, 1_020_004, 1_020_500),
    ])

    code = gpdata_stats.main([path, "--discard-s", "1"])

    out = capsys.readouterr().out
    assert code == 0
    assert "cpu tt_task C3=2\n" in out
    assert "lines_total=3" in out


@pytest.mark.parametrize("options", [
    ["--tol-us", "20000"],
    ["--tol-us", "-1"],
    ["--discard-s", "-1"],
    ["--discard-s", "nan"],
    ["--discard-s", "inf"],
])
def test_main_rejects_values_out_of_range(tmp_path, capsys, options):
    path = make_run(tmp_path)

    code = gpdata_stats.main([path, *options])

    assert code == 2
    assert "error:" in capsys.readouterr().err


def test_main_rejects_a_window_that_is_not_positive(tmp_path, capsys):
    path = make_run(tmp_path)

    code = gpdata_stats.main([path, "--window-us", "0"])

    assert code == 2
    assert "window" in capsys.readouterr().err


# ---------------------------------------------------------------- window

# The report of make_run without any window option, before the window options
# existed (file= line left out: it holds the temporary path).
OLD_REPORT_OF_MAKE_RUN = (
    "lines_total=12",
    "lines_skipped=0",
    "tasks_in_file=cbs_task,tt_task",
    "window_us=20000",
    "tol_us=50",
    "discard_s=0.00",
    "percentile_method=nearest-rank",
    "unit=us",
    "cpu tt_task C3=6",
    "cpu cbs_task C2=6",
    "activations tt_task count=6 split=0",
    "spacing tt_task count=5 min=20000 max=20000 below_19950=0",
    "wake_latency tt_task count=6 min=4 mean=4.00 p50=4 p99=4 max=4",
    "run_time tt_task count=6 min=496 mean=496.00 p50=496 p99=496 max=496",
    "activations cbs_task count=6 split=0",
    "spacing cbs_task count=5 min=19700 max=20000 below_19950=1",
    "wake_latency cbs_task count=6 min=20 mean=20.00 p50=20 p99=20 max=20",
    "run_time cbs_task count=6 min=1380 mean=1396.67 p50=1380 p99=1480 "
    "max=1480",
    "chain tt_task->cbs_task count=6 min=300 mean=550.00 p50=600 p99=600 "
    "max=600",
)


def test_window_of_returns_discard_bound_when_from_us_is_none():
    # Arrange / Act
    window = gpdata_stats.window_of(1_000_000, 10.0, None, None)

    # Assert
    assert window == gpdata_stats.Window(11_000_000, None)


def test_window_of_returns_the_later_of_discard_bound_and_from_us():
    later_from = gpdata_stats.window_of(1_000_000, 1.0, 5_000_000, 9_000_000)
    earlier_from = gpdata_stats.window_of(1_000_000, 1.0, 1_500_000, None)

    assert later_from == gpdata_stats.Window(5_000_000, 9_000_000)
    assert earlier_from == gpdata_stats.Window(2_000_000, None)


def test_window_contains_lower_bound_and_excludes_upper_bound():
    window = gpdata_stats.Window(100, 200)

    assert window.contains(100)
    assert window.contains(199)
    assert not window.contains(99)
    assert not window.contains(200)
    assert gpdata_stats.Window(100, None).contains(10**15)


def test_activations_in_and_segments_in_keep_only_wakes_in_the_window():
    window = gpdata_stats.Window(20_000, 60_000)
    segments = (
        gpdata_stats.Segment("tt_task", 3, 0, 4, 500),
        gpdata_stats.Segment("tt_task", 3, 20_000, 20_004, 20_500),
        gpdata_stats.Segment("tt_task", 3, 60_000, 60_004, 60_500),
    )
    activations = gpdata_stats.activations_of(segments, "tt_task")

    kept_acts = gpdata_stats.activations_in(activations, window)
    kept_segs = gpdata_stats.segments_in(segments, window)

    assert [a.wake for a in kept_acts] == [20_000]
    assert kept_segs == (segments[1],)


def test_main_window_keeps_activations_from_from_us_to_before_to_us(
        tmp_path, capsys):
    path = make_run(tmp_path)

    code = gpdata_stats.main([path, "--from-us", "20000", "--to-us", "80000"])

    out = capsys.readouterr().out
    assert code == 0
    assert "activations tt_task count=3" in out
    assert "spacing tt_task count=2 min=20000 max=20000 below_19950=0" in out
    assert "cpu tt_task C3=3\n" in out
    assert "cpu cbs_task C2=3\n" in out
    assert "chain tt_task->cbs_task count=3 min=600" in out


def test_main_window_includes_the_early_cbs_wake_when_to_us_is_after_it(
        tmp_path, capsys):
    path = make_run(tmp_path)

    code = gpdata_stats.main([path, "--from-us", "20000",
                              "--to-us", "100301"])

    out = capsys.readouterr().out
    assert code == 0
    assert "spacing cbs_task count=4 min=19700 max=20000 below_19950=1" in out


def test_main_window_and_discard_use_the_later_lower_bound(tmp_path, capsys):
    path = make_run(tmp_path)

    code = gpdata_stats.main([path, "--discard-s", "0.05",
                              "--from-us", "20000"])

    out = capsys.readouterr().out
    assert code == 0
    assert "activations tt_task count=3 split=0" in out


def test_main_prints_from_us_and_to_us_as_na_without_options(
        tmp_path, capsys):
    path = make_run(tmp_path)

    code = gpdata_stats.main([path])

    lines = capsys.readouterr().out.splitlines()
    assert code == 0
    at = lines.index("discard_s=0.00")
    assert lines[at + 1:at + 3] == ["from_us=n/a", "to_us=n/a"]


def test_main_prints_given_from_us_and_to_us_values(tmp_path, capsys):
    path = make_run(tmp_path)

    code = gpdata_stats.main([path, "--from-us", "5", "--to-us", "90000"])

    lines = capsys.readouterr().out.splitlines()
    assert code == 0
    at = lines.index("discard_s=0.00")
    assert lines[at + 1:at + 3] == ["from_us=5", "to_us=90000"]


@pytest.mark.parametrize("options, message", [
    (["--from-us", "-1"], "error: --from-us must not be negative"),
    (["--to-us", "-1"], "error: --to-us must not be negative"),
    (["--from-us", "5", "--to-us", "5"],
     "error: --from-us must be below --to-us"),
    (["--from-us", "6", "--to-us", "5"],
     "error: --from-us must be below --to-us"),
])
def test_main_rejects_bad_window_values_with_exit_2(tmp_path, capsys,
                                                    options, message):
    path = make_run(tmp_path)

    code = gpdata_stats.main([path, *options])

    captured = capsys.readouterr()
    assert code == 2
    assert message in captured.err
    assert captured.out == ""


def test_main_report_without_window_options_differs_only_by_the_two_new_lines(
        tmp_path, capsys):
    path = make_run(tmp_path)

    code = gpdata_stats.main([path])

    lines = capsys.readouterr().out.splitlines()
    assert code == 0
    assert lines[0] == f"file={path}"
    rest = tuple(line for line in lines[1:]
                 if line not in ("from_us=n/a", "to_us=n/a"))
    assert rest == OLD_REPORT_OF_MAKE_RUN
    assert len(lines) == len(OLD_REPORT_OF_MAKE_RUN) + 3
