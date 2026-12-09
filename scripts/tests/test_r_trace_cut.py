# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/r_trace_cut.py (series S): the
excerpt of a saved trace around the longest producer period (gap cut) and
the 1 s reference excerpt from S2 (reference cut), on synthetic trace text:
timestamps, the clock conversion with the marker line, the line cap and
the failures.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import gzip
import os
import sys

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(TESTS_DIR), "target-verify"))

import r_trace_cut as cut  # noqa: E402  (path set above)

# The marker is stamped 100.000000 on the trace clock and carries the
# realtime 1700000100 s, so realtime = trace time + 1700000000 s.
OFFSET = 1_700_000_000.0
MARKER = ("           <...>-17      [001] .....   100.000000: "
          "tracing_mark_write: t26sync start rt_ns=1700000100000000000 "
          "mono_ns=100000000000\n")
SWITCH = ("          tt_task-311 [003] d..2.  {ts:.6f}: sched_switch: "
          "prev_comm=tt_task prev_pid=311 prev_prio=120 prev_state=R+ ==> "
          "next_comm=cbs_task next_pid=312 next_prio=120\n")
PRODUCER = ("{t:.6f} [radar] frame {seq:5d} | 29.00 m | -       | "
            "period {period:6.2f} ms | jitter  +0.00 ms | cpu  0.15 ms | "
            "resp   0.15 ms\n")


def trace_text(start, end, step, marker=True):
    """sched_switch lines every step seconds in [start, end)."""
    lines = ["# tracer: nop\n", "#\n"] + ([MARKER] if marker else [])
    count = int(round((end - start) / step))
    lines += [SWITCH.format(ts=start + i * step) for i in range(count)]
    lines.append("CPU:3 [LOST 2 EVENTS]\n")
    return "".join(lines)


def write_gz(path, text):
    with gzip.open(path, "wt") as out:
        out.write(text)
    return path


def producer_log(frames):
    """frames: (realtime stamp, period ms); seq counts from 0."""
    return [PRODUCER.format(t=t, seq=seq, period=period)
            for seq, (t, period) in enumerate(frames)]


NORMAL = [(OFFSET + 140.0 + 0.02 * k, 20.0) for k in range(10)]
STALL = NORMAL + [(OFFSET + 150.24, 239.99), (OFFSET + 150.26, 20.0)]


# ----------------------------------------------------------- timestamps

@pytest.mark.parametrize("line,seconds", [
    (SWITCH.format(ts=1234.5), 1234.5),
    ("  <idle>-0  [003] dNh2.  77.000001: sched_wakeup: comm=a pid=1 "
     "prio=120 target_cpu=003\n", 77.000001),
    ("  rcuc/3-30 (   30) [003] ....   5.25: tick_stop: success=1\n", 5.25),
    ("CPU:3 [LOST 2 EVENTS]\n", None),
    ("# tracer: nop\n", None),
])
def test_trace_seconds_reads_only_the_timestamp_field(line, seconds):
    assert cut.trace_seconds(line) == seconds


def test_marker_offset_is_realtime_minus_trace_time():
    assert cut.marker_offset(trace_text(100, 101, 0.1).splitlines()) == \
        pytest.approx(OFFSET)


def test_marker_offset_without_marker_is_none():
    lines = trace_text(100, 101, 0.1, marker=False).splitlines()

    assert cut.marker_offset(lines) is None


# ------------------------------------------------------ producer period

def test_longest_period_in_the_window_gives_its_end_and_length():
    window = (OFFSET + 140.01, OFFSET + 160.0)

    end, period = cut.longest_period(producer_log(STALL), window)

    assert end == pytest.approx(OFFSET + 150.24)
    assert period == pytest.approx(0.23999)


def test_longest_period_ignores_frames_outside_the_window():
    window = (OFFSET + 140.01, OFFSET + 150.0)

    end, period = cut.longest_period(producer_log(STALL), window)

    assert period == pytest.approx(0.020)
    assert end < OFFSET + 150.0


def test_longest_period_without_frames_is_none():
    assert cut.longest_period(["1700000000.000000 hello\n"],
                              (OFFSET, OFFSET + 1)) is None


# ----------------------------------------------------------------- cuts

def test_gap_cut_covers_1_5_s_around_the_longest_period():
    span = cut.gap_span(OFFSET + 150.24, 0.24, OFFSET)

    assert span.kind == "gap"
    assert (span.start, span.end) == pytest.approx((148.5, 151.74))
    assert (span.focus_start, span.focus_end) == pytest.approx(
        (150.0, 150.24))


def test_reference_cut_is_1_s_from_s2():
    span = cut.ref_span(OFFSET + 130.0, OFFSET)

    assert span.kind == "ref"
    assert (span.start, span.end) == pytest.approx((130.0, 131.0))


def test_gap_excerpt_keeps_the_lines_of_the_span_only(tmp_path):
    source = write_gz(tmp_path / "r.t26cpu.txt.gz",
                      trace_text(140.0, 160.0, 0.01))
    span = cut.gap_span(OFFSET + 150.24, 0.24, OFFSET)

    written = cut.write_excerpt(source, tmp_path / "trace_gap_t26cpu.txt",
                                span)

    text = (tmp_path / "trace_gap_t26cpu.txt").read_text()
    body = [line for line in text.splitlines() if not line.startswith("#")]
    assert written == cut.Excerpt(lines=len(body), capped=False)
    assert 320 <= len(body) <= 326
    assert all(148.5 <= cut.trace_seconds(line) <= 151.74 for line in body)
    assert text.startswith("# trace_cut=gap ")
    assert "LOST" not in text


def test_excerpt_header_shows_what_the_source_file_covers(tmp_path):
    # With overwrite on, an overrun drops the oldest events: the header
    # says which time the saved file still covers.
    source = write_gz(tmp_path / "r.t26cpu.txt.gz",
                      trace_text(140.0, 160.0, 0.01))
    span = cut.gap_span(OFFSET + 150.24, 0.24, OFFSET)

    cut.write_excerpt(source, tmp_path / "out.txt", span)

    first = (tmp_path / "out.txt").read_text().splitlines()[0]
    assert " file_first=100.000000 file_last=159.990000 " in first


def test_long_excerpt_is_capped_to_the_lines_nearest_the_gap(tmp_path):
    source = write_gz(tmp_path / "r.t26cpu.txt.gz",
                      trace_text(140.0, 160.0, 0.001))
    span = cut.gap_span(OFFSET + 150.24, 0.24, OFFSET)

    written = cut.write_excerpt(source, tmp_path / "out.txt", span,
                                cap=300)

    body = [line for line in (tmp_path / "out.txt").read_text().splitlines()
            if not line.startswith("#")]
    times = [cut.trace_seconds(line) for line in body]
    assert written == cut.Excerpt(lines=300, capped=True)
    assert times == sorted(times)
    assert min(times) >= 150.0 - 0.031 and max(times) <= 150.24 + 0.031
    assert any(150.0 <= t <= 150.24 for t in times)


def test_default_cap_is_20000_lines():
    assert cut.MAX_LINES == 20000


def test_excerpt_with_no_line_in_the_span_fails(tmp_path):
    source = write_gz(tmp_path / "r.t26cpu.txt.gz",
                      trace_text(100.0, 101.0, 0.1))

    with pytest.raises(cut.CutError) as caught:
        cut.write_excerpt(source, tmp_path / "out.txt",
                          cut.ref_span(OFFSET + 130.0, OFFSET))

    assert caught.value.reason == "no_lines_in_range"
    assert not (tmp_path / "out.txt").exists()


def test_unreadable_trace_fails(tmp_path):
    with pytest.raises(cut.CutError) as caught:
        cut.write_excerpt(tmp_path / "none.txt.gz", tmp_path / "out.txt",
                          cut.ref_span(OFFSET + 130.0, OFFSET))

    assert caught.value.reason == "read_none.txt.gz_ENOENT"


# --------------------------------------------------------- whole run

def make_run(tmp_path, frames, marker=True):
    trace = tmp_path / "trace"
    trace.mkdir()
    write_gz(trace / "run.t26cpu.txt.gz", trace_text(140.0, 160.0, 0.01,
                                                     marker=False))
    write_gz(trace / "run.t26wake.txt.gz", trace_text(140.0, 160.0, 0.05,
                                                      marker=marker))
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "producer.log").write_text("".join(producer_log(frames)))
    return trace, run_dir


def test_cut_run_gap_writes_both_excerpts(tmp_path):
    trace, run_dir = make_run(tmp_path, STALL)
    inputs = cut.CutInputs(trace_dir=trace, run="run", run_dir=run_dir,
                           window=(OFFSET + 140.01, OFFSET + 160.0),
                           s2=OFFSET + 145.0)

    result = cut.cut_run(inputs, "gap")

    assert result.files == (run_dir / "trace_gap_t26cpu.txt",
                            run_dir / "trace_gap_t26wake.txt")
    assert result.lines == sum(
        len([line for line in f.read_text().splitlines()
             if not line.startswith("#")]) for f in result.files)
    assert result.capped is False


def test_cut_run_reference_starts_at_s2(tmp_path):
    trace, run_dir = make_run(tmp_path, NORMAL)
    inputs = cut.CutInputs(trace_dir=trace, run="run", run_dir=run_dir,
                           window=(OFFSET + 140.01, OFFSET + 160.0),
                           s2=OFFSET + 145.0)

    result = cut.cut_run(inputs, "ref")

    text = (run_dir / "trace_ref_t26cpu.txt").read_text()
    body = [line for line in text.splitlines() if not line.startswith("#")]
    assert result.files[1] == run_dir / "trace_ref_t26wake.txt"
    assert all(145.0 <= cut.trace_seconds(line) <= 146.0 for line in body)
    assert len(body) == 100


def test_cut_run_without_marker_fails(tmp_path):
    trace, run_dir = make_run(tmp_path, STALL, marker=False)
    inputs = cut.CutInputs(trace_dir=trace, run="run", run_dir=run_dir,
                           window=(OFFSET + 140.01, OFFSET + 160.0),
                           s2=OFFSET + 145.0)

    with pytest.raises(cut.CutError) as caught:
        cut.cut_run(inputs, "gap")

    assert caught.value.reason == "no_marker"


def test_cut_run_gap_without_producer_frames_fails(tmp_path):
    trace, run_dir = make_run(tmp_path, [])
    inputs = cut.CutInputs(trace_dir=trace, run="run", run_dir=run_dir,
                           window=(OFFSET + 140.01, OFFSET + 160.0),
                           s2=None)

    with pytest.raises(cut.CutError) as caught:
        cut.cut_run(inputs, "gap")

    assert caught.value.reason == "no_producer_frame"


def test_cut_run_reference_without_s2_fails(tmp_path):
    trace, run_dir = make_run(tmp_path, NORMAL)
    inputs = cut.CutInputs(trace_dir=trace, run="run", run_dir=run_dir,
                           window=(OFFSET + 140.01, OFFSET + 160.0),
                           s2=None)

    with pytest.raises(cut.CutError) as caught:
        cut.cut_run(inputs, "ref")

    assert caught.value.reason == "no_s2"
