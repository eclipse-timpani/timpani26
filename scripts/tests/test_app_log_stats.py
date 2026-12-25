# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/app_log_stats.py.

The frame lines have the exact layout that the example applications print
(examples/someip/radar_based_fcw/mock_radar_producer.cpp:204-214 and
fcw_consumer.cpp:118-127); the numbers are synthetic. Every line carries the
runner's stamp ("%.6f " + line).

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import argparse
import os
import sys

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import app_log_stats as app  # noqa: E402  (path set above)

FROM_UNIX = "1733560100.000000"
TO_UNIX = "1733560100.100000"
WINDOW = app.Window(1733560100000000, 1733560100100000)

PRODUCER_LOG = """\
1733560099.900000 [radar] Using ttsched futex wakeup (/timpani_ttsched SHM)...
1733560099.950000 [radar] Obstacle within alert range -> publishing ObstacleAlert.
1733560099.990000 [radar] frame     9 | 14.00 m | PUBLISH | period   0.00 ms | jitter  +0.00 ms | cpu  1.55 ms | resp   1.60 ms
1733560100.010000 [radar] frame    10 | 14.00 m | PUBLISH | period  20.01 ms | jitter  +0.01 ms | cpu  1.54 ms | resp   1.58 ms
1733560100.030000 [radar] frame    11 | 14.00 m | PUBLISH | period  19.90 ms | jitter  -0.10 ms | cpu  1.56 ms | resp   1.61 ms
1733560100.050000 [radar] frame    12 | 15.00 m | -       | period  20.10 ms | jitter  +0.10 ms | cpu  1.53 ms | resp   1.57 ms
1733560100.070000 [radar] frame    14 | 14.00 m | PUBLISH | period  21.50 ms | jitter  +1.50 ms | cpu  2.10 ms | resp   2.20 ms | JITTER | OVER_WCET
1733560100.090000 [radar] frame    15 | 14.00 m | PUBLISH | period  18.40 ms | jitter  -1.60 ms | cpu  1.55 ms | resp   1.59 ms | JITTER
1733560100.110000 [radar] frame    16 | 14.00 m | PUBLISH | period  20.00 ms | jitter  +0.00 ms | cpu  1.55 ms | resp   1.60 ms
"""

CONSUMER_LOG = """\
1733560090.000000 [fcw] CBS worker 'cbs_task': budget 2 ms, deadline 5 ms
1733560099.995000 [fcw] frame     9 | 14.00 m | ALERT | wait  0.05 ms | cpu 10.01 ms | resp  10.06 ms | INJECTED | OVER_BUDGET | DEADLINE_MISS
1733560100.025000 [fcw] frame    10 | 14.00 m | ALERT | wait  4.90 ms | cpu 10.02 ms | resp  14.93 ms | INJECTED | OVER_BUDGET | DEADLINE_MISS
1733560100.060000 [fcw] frame    11 | 14.00 m | ALERT | wait 25.10 ms | cpu 10.00 ms | resp  35.12 ms | INJECTED | OVER_BUDGET | DEADLINE_MISS
1733560100.097500 [fcw] frame    11 | 14.00 m | ALERT | wait 52.60 ms | cpu 10.01 ms | resp  62.62 ms | INJECTED | OVER_BUDGET | DEADLINE_MISS
1733560100.130000 [fcw] frame    15 | 14.00 m | ALERT | wait 40.00 ms | cpu 10.00 ms | resp  50.01 ms | INJECTED | OVER_BUDGET | DEADLINE_MISS
1733560100.131000 [fcw] frame    16 | 14.00 m | ALERT | wait
"""

EXPECTED_REPORT = """\
tool=app_log_stats
tool_version=1
window_from_unix=1733560100.000000
window_to_unix=1733560100.100000
window_s=0.100
percentile_method=nearest-rank
producer_file=producer.log
p_lines_total=9
p_unstamped_lines=0
p_malformed_lines=0
p_stamp_backwards=0
p_frames_total=7
p_published_total=6
p_frames=5
p_published=4
p_seq_gaps=1
p_seq_missing=1
p_period_ms_min=18.40
p_period_ms_p50=20.01
p_period_ms_p99=21.50
p_period_ms_max=21.50
p_period_below_19.95=2
p_absjitter_ms_min=0.01
p_absjitter_ms_p50=0.10
p_absjitter_ms_p99=1.60
p_absjitter_ms_max=1.60
p_cpu_ms_min=1.53
p_cpu_ms_p50=1.55
p_cpu_ms_p99=2.10
p_cpu_ms_max=2.10
p_resp_ms_min=1.57
p_resp_ms_p50=1.59
p_resp_ms_p99=2.20
p_resp_ms_max=2.20
p_flag_jitter=2
p_flag_over_wcet=1
p_flag_deadline_miss=0
consumer_file=consumer.log
c_lines_total=7
c_unstamped_lines=0
c_malformed_lines=1
c_stamp_backwards=0
c_frames_total=5
c_frames_in_window=3
c_wait_ms_min=4.90
c_wait_ms_p50=25.10
c_wait_ms_p99=52.60
c_wait_ms_max=52.60
c_cpu_ms_min=10.00
c_cpu_ms_p50=10.01
c_cpu_ms_p99=10.02
c_cpu_ms_max=10.02
c_resp_ms_min=14.93
c_resp_ms_p50=35.12
c_resp_ms_p99=62.62
c_resp_ms_max=62.62
c_done_spacing_ms_min=35.000
c_done_spacing_ms_p50=35.000
c_done_spacing_ms_p99=37.500
c_done_spacing_ms_max=37.500
c_done_spacing_negative=0
c_flag_injected=3
c_flag_over_budget=3
c_flag_deadline_miss=3
published_not_processed=2
processed_not_published=0
processed_duplicates=1
processed_out_of_order=1
processed_skipped=1
c_processed_by_window_end=3
backlog_at_window_end=2
processed_after_window=1
"""


def p_line(t_unix, seq, period="20.00", jitter="+0.00", pub=True):
    column = "PUBLISH" if pub else "-      "
    return (f"{t_unix} [radar] frame {seq:5d} | 14.00 m | {column} | "
            f"period {period:>6} ms | jitter {jitter:>6} ms | cpu  1.55 ms"
            f" | resp   1.60 ms")


def c_line(t_unix, seq, wait="1.00"):
    return (f"{t_unix} [fcw] frame {seq:5d} | 14.00 m | ALERT | "
            f"wait {wait:>5} ms | cpu  1.50 ms | resp   2.50 ms")


def value_of(report, key):
    for line in report.splitlines():
        if line.startswith(key + "="):
            return line[len(key) + 1:]
    raise AssertionError(f"no line for {key} in:\n{report}")


def scan_producer(lines):
    return app.scan_log(lines, app.PRODUCER_PREFIX, app.parse_producer)


def scan_consumer(lines):
    return app.scan_log(lines, app.CONSUMER_PREFIX, app.parse_consumer)


def as_dict(pairs):
    return dict(pairs)


def write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return str(path)


def run_main(tmp_path, capsys, producer, consumer=None, window=None):
    argv = ["--producer", write(tmp_path, "producer.log", producer)]
    if consumer is not None:
        argv += ["--consumer", write(tmp_path, "consumer.log", consumer)]
    argv += ["--from-unix", (window or (FROM_UNIX, TO_UNIX))[0],
             "--to-unix", (window or (FROM_UNIX, TO_UNIX))[1]]
    code = app.main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


# Parsing ------------------------------------------------------------------

def test_split_stamp_returns_microseconds_and_text_when_line_is_stamped():
    # Arrange
    line = "1733560003.650000 [Orchestrator] Node connected: t26s2"

    # Act
    stamped = app.split_stamp(line)

    # Assert
    assert stamped == app.Stamped(1733560003650000,
                                  "[Orchestrator] Node connected: t26s2")


def test_split_stamp_returns_empty_text_when_line_is_stamp_only():
    assert app.split_stamp("1733560003.000001") == app.Stamped(
        1733560003000001, "")
    assert app.split_stamp("1733560003.000001 ") == app.Stamped(
        1733560003000001, "")


def test_split_stamp_returns_none_when_stamp_has_three_decimals():
    assert app.split_stamp("1733560003.650 [radar] frame") is None


def test_split_stamp_returns_none_when_line_has_no_stamp():
    assert app.split_stamp("[radar] frame    10 | 14.00 m") is None


def test_parse_producer_returns_published_frame_when_line_has_publish():
    # Arrange
    text = ("[radar] frame    10 | 14.00 m | PUBLISH | period  20.01 ms | "
            "jitter  +0.01 ms | cpu  1.54 ms | resp   1.58 ms")

    # Act
    frame = app.parse_producer(text, 5, 3)

    # Assert
    assert frame == app.ProducerFrame(
        t_us=5, line_no=3, seq=10, published=True, period_c=2001,
        jitter_c=1, cpu_c=154, resp_c=158, flags=frozenset())


def test_parse_producer_returns_unpublished_frame_when_line_has_dash_column():
    text = ("[radar] frame    12 | 15.00 m | -       | period  20.10 ms | "
            "jitter  +0.10 ms | cpu  1.53 ms | resp   1.57 ms")

    frame = app.parse_producer(text, 0, 1)

    assert frame is not None and frame.published is False
    assert frame.seq == 12


def test_parse_producer_returns_negative_jitter_when_sign_is_minus():
    text = ("[radar] frame    11 | 14.00 m | PUBLISH | period  19.90 ms | "
            "jitter  -0.10 ms | cpu  1.56 ms | resp   1.61 ms")

    frame = app.parse_producer(text, 0, 1)

    assert frame is not None and frame.jitter_c == -10


def test_parse_producer_returns_all_flags_when_line_has_jitter_over_wcet_deadline_miss():
    text = ("[radar] frame 12345 |  4.00 m | PUBLISH | period  41.20 ms | "
            "jitter +21.20 ms | cpu  2.30 ms | resp  22.10 ms | JITTER | "
            "OVER_WCET | DEADLINE_MISS")

    frame = app.parse_producer(text, 0, 1)

    assert frame is not None
    assert frame.flags == frozenset({"JITTER", "OVER_WCET", "DEADLINE_MISS"})
    assert frame.seq == 12345 and frame.jitter_c == 2120


def test_parse_producer_returns_none_when_flags_are_out_of_order():
    text = ("[radar] frame    14 | 14.00 m | PUBLISH | period  21.50 ms | "
            "jitter  +1.50 ms | cpu  2.10 ms | resp   2.20 ms | OVER_WCET | "
            "JITTER")

    assert app.parse_producer(text, 0, 1) is None


def test_parse_producer_returns_none_when_line_is_cut():
    text = "[radar] frame    14 | 14.00 m | PUBLISH | period  21.5"

    assert app.parse_producer(text, 0, 1) is None


def test_parse_consumer_returns_frame_when_line_has_all_three_flags():
    text = ("[fcw] frame    10 | 14.00 m | ALERT | wait  4.90 ms | "
            "cpu 10.02 ms | resp  14.93 ms | INJECTED | OVER_BUDGET | "
            "DEADLINE_MISS")

    frame = app.parse_consumer(text, 7, 2)

    assert frame == app.ConsumerFrame(
        t_us=7, line_no=2, seq=10, wait_c=490, cpu_c=1002, resp_c=1493,
        flags=frozenset({"INJECTED", "OVER_BUDGET", "DEADLINE_MISS"}))


def test_parse_consumer_returns_frame_when_wait_is_wider_than_its_field():
    text = ("[fcw] frame    11 | 14.50 m | SAFE  | wait 90000.00 ms | "
            "cpu  1.51 ms | resp 90001.51 ms | OVER_BUDGET")

    frame = app.parse_consumer(text, 0, 1)

    assert frame is not None
    assert frame.wait_c == 9000000 and frame.resp_c == 9000151


def test_parse_consumer_returns_none_when_alarm_column_is_unknown():
    text = ("[fcw] frame    10 | 14.00 m | ALARM | wait  4.90 ms | "
            "cpu 10.02 ms | resp  14.93 ms")

    assert app.parse_consumer(text, 0, 1) is None


def test_format_centi_returns_minus_sign_when_value_is_minus_ten():
    assert app.format_centi(-10) == "-0.10"
    assert app.format_centi(2001) == "20.01"
    assert app.parse_centi("-0.10") == -10


def test_parse_unix_arg_raises_when_value_has_seven_decimals():
    with pytest.raises(argparse.ArgumentTypeError):
        app.parse_unix_arg("1733560100.0000001")
    assert app.parse_unix_arg("1733560100.5") == 1733560100500000


# Classification -----------------------------------------------------------

def test_scan_counts_malformed_when_frame_prefix_line_does_not_match():
    lines = ["1733560100.000000 [fcw] frame    16 | 14.00 m | ALERT | wait"]

    scan = scan_consumer(lines)

    assert scan.malformed == 1 and scan.frames == ()


def test_scan_counts_malformed_when_prefix_is_not_at_line_start():
    lines = ["1733560100.000000 [fcw] Shutting down...[fcw] frame    16 | "
             "14.00 m | ALERT | wait  1.00 ms | cpu  1.50 ms | resp   2.50 ms"]

    scan = scan_consumer(lines)

    assert scan.malformed == 1 and scan.frames == ()


def test_scan_ignores_line_when_it_is_collision_alert_or_shutdown_text():
    lines = [
        "1733560100.000000 [fcw] >>> COLLISION ALERT ON  (distance 14.50 m, "
        "velocity -25.00 m/s)",
        "1733560100.000001 ",
        "1733560100.000002 [fcw] Shutting down...",
    ]

    scan = scan_consumer(lines)

    assert (scan.lines_total, scan.malformed, scan.unstamped) == (3, 0, 0)
    assert scan.frames == ()


def test_scan_counts_unstamped_when_line_has_no_stamp():
    lines = ["[fcw] frame    10 | 14.00 m | ALERT | wait  1.00 ms | "
             "cpu  1.50 ms | resp   2.50 ms", c_line("1733560100.000000", 11)]

    scan = scan_consumer(lines)

    assert scan.unstamped == 1
    assert [frame.seq for frame in scan.frames] == [11]


def test_scan_counts_stamp_backwards_when_stamp_decreases():
    lines = [c_line("1733560100.000002", 1), "no stamp",
             c_line("1733560100.000001", 2), c_line("1733560100.000003", 3)]

    scan = scan_consumer(lines)

    assert scan.stamp_backwards == 1
    assert [frame.seq for frame in scan.frames] == [1, 2, 3]


# Keys ---------------------------------------------------------------------

def test_report_matches_worked_example_when_given_example_logs(
        tmp_path, capsys):
    code, out, err = run_main(tmp_path, capsys, PRODUCER_LOG, CONSUMER_LOG)

    assert (code, err) == (0, "")
    assert out == EXPECTED_REPORT


def test_window_excludes_line_when_stamp_equals_to_unix():
    scan = scan_producer([p_line("1733560099.000000", 1),
                          p_line(TO_UNIX, 2)])

    keys = as_dict(app.producer_keys(scan, WINDOW))

    assert keys["p_frames"] == "0"


def test_window_includes_line_when_stamp_equals_from_unix():
    scan = scan_producer([p_line("1733560099.000000", 1),
                          p_line(FROM_UNIX, 2)])

    keys = as_dict(app.producer_keys(scan, WINDOW))

    assert keys["p_frames"] == "1"


def test_period_excludes_first_frame_when_it_is_first_frame_line_of_file():
    scan = scan_producer([p_line("1733560100.010000", 1, "0.00", "+0.00"),
                          p_line("1733560100.030000", 2, "20.02", "+0.02")])

    keys = as_dict(app.producer_keys(scan, WINDOW))

    assert keys["p_frames"] == "2"
    assert keys["p_period_ms_min"] == "20.02"
    assert keys["p_absjitter_ms_min"] == "0.02"


def test_period_below_does_not_count_frame_when_period_is_19_95():
    scan = scan_producer([
        p_line("1733560099.990000", 1, "0.00", "+0.00"),
        p_line("1733560100.010000", 2, "19.95", "-0.05"),
        p_line("1733560100.030000", 3, "19.94", "-0.06"),
    ])

    keys = as_dict(app.producer_keys(scan, WINDOW))

    assert keys["p_period_below_19.95"] == "1"


def test_seq_gaps_counts_one_and_missing_two_when_two_lines_are_lost():
    scan = scan_producer([p_line("1733560100.010000", 1),
                          p_line("1733560100.030000", 4),
                          p_line("1733560100.050000", 5)])

    keys = as_dict(app.producer_keys(scan, WINDOW))

    assert (keys["p_seq_gaps"], keys["p_seq_missing"]) == ("1", "2")


def test_distribution_returns_na_when_no_frame_in_window():
    pairs = app.distribution("p_cpu_ms", (), app.format_centi)

    assert pairs == (("p_cpu_ms_min", "n/a"), ("p_cpu_ms_p50", "n/a"),
                     ("p_cpu_ms_p99", "n/a"), ("p_cpu_ms_max", "n/a"))


def test_processed_skipped_returns_na_when_consumer_has_no_frame():
    producer = scan_producer([p_line("1733560100.010000", 1)])
    consumer = scan_consumer(["1733560100.000000 [fcw] Shutting down..."])

    keys = as_dict(app.cross_keys(producer, consumer, WINDOW))

    assert keys["processed_skipped"] == "n/a"
    assert keys["published_not_processed"] == "1"


def test_processed_out_of_order_counts_pair_when_adjacent_seq_is_equal():
    producer = scan_producer([p_line("1733560100.010000", 1),
                              p_line("1733560100.030000", 2)])
    consumer = scan_consumer([c_line("1733560100.020000", 1),
                              c_line("1733560100.040000", 1),
                              c_line("1733560100.050000", 2)])

    keys = as_dict(app.cross_keys(producer, consumer, WINDOW))

    assert keys["processed_out_of_order"] == "1"
    assert keys["processed_duplicates"] == "1"
    assert keys["processed_skipped"] == "0"


def test_backlog_returns_zero_when_every_published_frame_is_processed_before_window_end():
    producer = scan_producer([p_line("1733560100.010000", 1),
                              p_line("1733560100.030000", 2)])
    consumer = scan_consumer([c_line("1733560100.020000", 1),
                              c_line("1733560100.040000", 2)])

    keys = as_dict(app.cross_keys(producer, consumer, WINDOW))

    assert keys["backlog_at_window_end"] == "0"
    assert keys["c_processed_by_window_end"] == "2"
    assert keys["processed_after_window"] == "0"


def test_backlog_ignores_frame_when_producer_stamp_is_after_window_end():
    producer = scan_producer([p_line("1733560100.010000", 1),
                              p_line("1733560100.100000", 2)])
    consumer = scan_consumer([c_line("1733560100.020000", 1),
                              c_line("1733560100.120000", 2)])

    keys = as_dict(app.cross_keys(producer, consumer, WINDOW))

    assert keys["backlog_at_window_end"] == "0"
    assert keys["processed_after_window"] == "1"


def test_done_spacing_excludes_pair_when_one_line_is_outside_window():
    consumer = scan_consumer([c_line("1733560099.990000", 1),
                              c_line("1733560100.010000", 2),
                              c_line("1733560100.030000", 3),
                              c_line("1733560100.100000", 4)])

    keys = as_dict(app.consumer_keys(consumer, WINDOW))

    assert keys["c_done_spacing_ms_min"] == "20.000"
    assert keys["c_done_spacing_ms_max"] == "20.000"


def test_done_spacing_counts_negative_when_stamp_goes_back():
    consumer = scan_consumer([c_line("1733560100.030000", 1),
                              c_line("1733560100.010000", 2),
                              c_line("1733560100.025500", 3)])

    keys = as_dict(app.consumer_keys(consumer, WINDOW))

    assert keys["c_done_spacing_negative"] == "1"
    assert keys["c_done_spacing_ms_p50"] == "15.500"


def test_consumer_and_cross_keys_return_na_when_consumer_option_is_absent(
        tmp_path, capsys):
    code, out, _ = run_main(tmp_path, capsys, PRODUCER_LOG)

    assert code == 0
    assert value_of(out, "consumer_file") == "none"
    after = out.split("consumer_file=none\n", 1)[1].splitlines()
    assert after and all(line.endswith("=n/a") for line in after)


# main ---------------------------------------------------------------------

def test_main_returns_1_when_producer_file_is_missing(tmp_path, capsys):
    code = app.main(["--producer", str(tmp_path / "absent.log"),
                     "--from-unix", FROM_UNIX, "--to-unix", TO_UNIX])

    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == "" and captured.err.startswith("error: ")


def test_main_returns_1_when_nonempty_file_has_no_stamped_line(
        tmp_path, capsys):
    unstamped = "[radar] frame    10 | 14.00 m | PUBLISH | period  20.01 ms\n"

    code, out, err = run_main(tmp_path, capsys, unstamped)

    assert (code, out) == (1, "")
    assert err == "error: producer.log: no stamped line\n"


def test_main_returns_0_with_na_values_when_files_are_empty(tmp_path, capsys):
    code, out, _ = run_main(tmp_path, capsys, "", "")

    assert code == 0
    assert value_of(out, "p_frames") == "0"
    assert value_of(out, "p_cpu_ms_p50") == "n/a"
    assert value_of(out, "c_frames_total") == "0"
    assert value_of(out, "processed_skipped") == "n/a"
    assert value_of(out, "backlog_at_window_end") == "0"


def test_main_returns_2_when_to_unix_is_not_after_from_unix(
        tmp_path, capsys):
    code, out, _ = run_main(tmp_path, capsys, PRODUCER_LOG,
                            window=(TO_UNIX, FROM_UNIX))

    assert (code, out) == (2, "")


def test_main_returns_2_when_from_unix_is_not_a_number(tmp_path, capsys):
    code, out, _ = run_main(tmp_path, capsys, PRODUCER_LOG,
                            window=("soon", TO_UNIX))

    assert (code, out) == (2, "")


def test_main_prints_base_names_when_paths_are_absolute(tmp_path, capsys):
    code, out, _ = run_main(tmp_path, capsys, PRODUCER_LOG, CONSUMER_LOG)

    assert code == 0
    assert str(tmp_path) not in out
    assert value_of(out, "producer_file") == "producer.log"


def test_main_returns_0_when_help_is_asked(capsys):
    assert app.main(["--help"]) == 0
    capsys.readouterr()
