# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/explain_draw.py: the numbers of the
budget picture, the marker lanes and the Job lane, on the hand-written
golden files of timpani-n/tests/explain/scenarios.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import re
import sys

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_DIR = os.path.dirname(SCRIPTS_DIR)
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import explain_draw  # noqa: E402  (path set above)
import explain_view  # noqa: E402

GOLDEN_DIR = os.path.join(REPO_DIR, "timpani-n", "tests", "explain",
                          "scenarios")


def golden_steps(name):
    header = explain_view.model_header("0123abc", False, "f" * 40)
    with open(os.path.join(GOLDEN_DIR, name + ".golden"),
              encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    records = explain_view.validate_steps_file(lines, header)
    return explain_view.build_scenario(name, records).steps


OVERRUN = golden_steps("overrun_throttle")
AXIS = explain_draw.Axis(0, 22000)


def rect(svg, cls):
    """(x, width) of every rect of class cls, as floats."""
    return [(float(x), float(w)) for x, w in re.findall(
        rf'<rect class="{cls}" x="([^"]+)" y="[^"]+" width="([^"]+)"', svg)]


def near(a, b):
    return abs(a - b) < 1e-3


# ---------------------------------------------------------------- geometry

def test_axis_starts_at_the_first_step_and_ends_one_ms_after_the_last():
    assert explain_draw.axis_for(OVERRUN) == AXIS


def test_axis_includes_an_absolute_deadline_later_than_every_step():
    # Arrange: the post of Job 1 alone, deadline 5000
    steps = OVERRUN[:1]

    # Act / Assert
    assert explain_draw.axis_for(steps).end_us == 6000


def test_budget_points_form_a_stepped_line_to_the_axis_end():
    # Arrange / Act
    points = explain_draw.budget_points(OVERRUN, AXIS)

    # Assert
    assert points == ((0, 2000), (2000, 2000), (2000, 0), (20000, 0),
                      (20000, 2000), (21000, 2000), (21000, 1000),
                      (22000, 1000))


def test_throttled_span_runs_from_throttle_enter_to_promotion():
    assert explain_draw.throttled_spans(OVERRUN, AXIS) == ((2000, 20000),)


def test_throttled_span_that_never_ends_stops_at_the_axis_end():
    # Arrange: up to the deadline step
    steps = OVERRUN[:7]

    # Act / Assert
    assert explain_draw.throttled_spans(steps, explain_draw.Axis(0, 6000)) \
        == ((2000, 6000),)


def test_running_spans_pair_run_start_with_run_end():
    assert explain_draw.running_spans(OVERRUN, AXIS) == ((0, 2000),
                                                         (20000, 21000))


def test_window_boundaries_show_start_and_end_of_the_window():
    assert explain_draw.window_boundaries(OVERRUN, 20000, AXIS) == (0, 20000)


def test_window_boundaries_show_the_shifted_window_after_a_late_promote():
    # Arrange
    steps = golden_steps("late_promote")

    # Act
    bounds = explain_draw.window_boundaries(steps, 20000,
                                            explain_draw.axis_for(steps))

    # Assert
    assert bounds == (0, 20000, 20300)


def test_ticks_use_the_smallest_ms_step_that_keeps_the_count_small():
    assert explain_draw.ticks(explain_draw.Axis(0, 26000)) == (
        0, 5000, 10000, 15000, 20000, 25000)


def test_ticks_every_ms_on_a_short_axis():
    assert explain_draw.ticks(explain_draw.Axis(0, 3000)) == (0, 1000, 2000,
                                                              3000)


@pytest.mark.parametrize("end_us", [2 ** 32, 10 ** 13])
def test_ticks_stay_few_on_a_very_long_axis(end_us):
    # Arrange
    axis = explain_draw.Axis(0, end_us)

    # Act
    ticks = explain_draw.ticks(axis)

    # Assert
    assert 2 <= len(ticks) <= explain_draw.MAX_TICKS
    assert all(t % explain_draw.US_PER_MS == 0 for t in ticks)
    assert ticks[0] >= axis.start_us and ticks[-1] <= axis.end_us


def test_scale_maps_axis_ends_to_plot_edges_and_budget_to_height():
    # Arrange
    scale = explain_draw.Scale(explain_draw.Axis(0, 20000), budget_us=2000)

    # Act / Assert
    assert scale.x(0) == explain_draw.PLOT_LEFT
    assert scale.x(20000) == explain_draw.PLOT_LEFT + explain_draw.PLOT_WIDTH
    assert scale.y(2000) == explain_draw.PLOT_TOP
    assert scale.y(0) == explain_draw.PLOT_TOP + explain_draw.PLOT_HEIGHT


# ---------------------------------------------------------------- markers

def test_markers_name_arrival_activation_budget_exceed_and_promotion():
    # Arrange / Act
    found = explain_draw.markers(OVERRUN, 20000)

    # Assert
    Marker = explain_draw.Marker
    assert found == (Marker("post", 0, "Event 1"),
                     Marker("activate", 0, "activate, refill"),
                     Marker("budget_exceed", 2000,
                            "BUDGET_EXCEED (ENQ_LAST=1)"),
                     Marker("promote", 20000, "promote"))


def test_budget_exceed_at_wake_up_has_no_enq_last_label():
    # Arrange
    steps = golden_steps("mit_violation")

    # Act
    found = [m for m in explain_draw.markers(steps, 18000)
             if m.kind == "budget_exceed"]

    # Assert
    assert found == [explain_draw.Marker("budget_exceed", 15000,
                                         "BUDGET_EXCEED")]


def test_markers_show_a_carryover_activation_and_a_late_promotion():
    # Arrange
    steps = golden_steps("late_promote")

    # Act
    found = explain_draw.markers(steps, 20000)

    # Assert
    assert explain_draw.Marker("no_refill", 19000, "promote, no refill") \
        in found
    assert explain_draw.Marker("promote", 20300, "promote, late 300 us") \
        in found
    assert [m.kind for m in found].count("budget_exceed") == 1


def test_markers_label_a_carryover_activation():
    # Arrange
    steps = golden_steps("early_arrival_carryover")

    # Act
    found = [m for m in explain_draw.markers(steps, 20000)
             if m.kind == "activate"]

    # Assert
    assert [m.label for m in found] == ["activate, refill",
                                        "activate, CARRYOVER",
                                        "activate, refill"]


def test_marker_lanes_put_the_mit_lane_right_below_event_arrivals():
    lanes = explain_draw.MARKER_LANES

    assert lanes == ("post", "mit", "activate", "no_refill", "promote",
                     "budget_exceed")


# ---------------------------------------------------------------- Job lane

def test_job_bar_of_an_overrun_runs_from_arrival_to_its_late_done():
    # Arrange
    scale = explain_draw.Scale(AXIS, 2000)

    # Act
    svg = explain_draw.render_svg(OVERRUN, 2000, 20000, "o", 20000)

    # Assert: started at its arrival, so no queued part
    assert rect(svg, "jobq") == []
    [(x, width)] = rect(svg, "jobrun")
    assert near(x, scale.x(0)) and near(x + width, scale.x(21000))


def test_late_part_runs_from_the_deadline_to_the_late_done():
    # Arrange
    scale = explain_draw.Scale(AXIS, 2000)

    # Act
    svg = explain_draw.render_svg(OVERRUN, 2000, 20000, "o", 20000)

    # Assert
    [(x, width)] = rect(svg, "joblate")
    assert near(x, scale.x(5000)) and near(x + width, scale.x(21000))
    assert ">late 16000 us</text>" in svg


def test_deadline_tick_and_red_miss_mark_sit_at_the_absolute_deadline():
    # Arrange
    x = f"{explain_draw.Scale(AXIS, 2000).x(5000):g}"

    # Act
    svg = explain_draw.render_svg(OVERRUN, 2000, 20000, "o", 20000)

    # Assert
    assert f'<line class="jobdl" x1="{x}"' in svg
    assert f'<circle class="mk-miss" cx="{x}"' in svg
    assert svg.count('class="mk-miss"') == 1


def test_queued_part_ends_where_the_job_starts_at_the_previous_done():
    # Arrange
    steps = golden_steps("late_promote")
    scale = explain_draw.Scale(explain_draw.axis_for(steps), 2000)

    # Act
    svg = explain_draw.render_svg(steps, 2000, 20000, "l", 20000)

    # Assert
    [(qx, qw)] = rect(svg, "jobq")
    assert near(qx, scale.x(4000)) and near(qx + qw, scale.x(21300))
    runs = rect(svg, "jobrun")
    assert near(runs[1][0], scale.x(21300))
    assert near(runs[1][0] + runs[1][1], scale.x(22300))
    assert svg.count('class="mk-miss"') == 2
    assert svg.count('class="joblate"') == 2


def test_job_on_time_has_a_deadline_tick_but_no_miss_and_no_late_part():
    # Arrange
    steps = golden_steps("normal")

    # Act
    svg = explain_draw.render_svg(steps, 2000, 20000, "n", 20000)

    # Assert
    assert svg.count('class="jobdl"') == 2
    assert 'class="mk-miss"' not in svg and 'class="joblate"' not in svg
    assert svg.count('class="jobq"') == 2   # 100 us between post and pick-up


def test_svg_height_grows_with_the_rows_of_the_job_lane():
    # Arrange
    one = explain_draw.render_svg(golden_steps("normal"), 2000, 20000, "n")
    two = explain_draw.render_svg(golden_steps("late_promote"), 2000, 20000,
                                  "l")

    # Act / Assert
    assert f'viewBox="0 0 960 {explain_draw.svg_height(1)}"' in one
    assert f'viewBox="0 0 960 {explain_draw.svg_height(2)}"' in two
    assert explain_draw.svg_height(2) - explain_draw.svg_height(1) == \
        explain_draw.JOB_ROW_HEIGHT


def test_svg_polyline_carries_the_scaled_budget_points():
    # Arrange
    scale = explain_draw.Scale(AXIS, budget_us=2000)
    expected = " ".join(f"{scale.x(t):g},{scale.y(r):g}" for t, r in
                        explain_draw.budget_points(OVERRUN, AXIS))

    # Act
    svg = explain_draw.render_svg(OVERRUN, 2000, 20000, "late")

    # Assert
    assert f'points="{expected}"' in svg
    assert svg.startswith("<svg") and svg.rstrip().endswith("</svg>")


def test_svg_escapes_the_title():
    # Arrange / Act
    svg = explain_draw.render_svg(OVERRUN, 2000, 20000, "<x&y>")

    # Assert
    assert "<x&y>" not in svg
    assert "&lt;x&amp;y&gt;" in svg


# ---------------------------------------------------------------- review

def test_promotion_after_a_throttle_past_the_window_end_names_the_window():
    # Arrange
    steps = golden_steps("arrival_during_job")

    # Act
    found = [m for m in explain_draw.markers(steps, 20000)
             if m.kind == "promote"]

    # Assert
    assert [m.label for m in found] == [
        "promote (window ended 500 us before)",
        "promote (window ended 300 us before)"]


def test_short_spans_are_drawn_at_least_the_minimum_width():
    # Arrange: the throttle of arrival_during_job lasts 0 us (20500-20500)
    steps = golden_steps("arrival_during_job")

    # Act
    svg = explain_draw.render_svg(steps, 2000, 20000, "t", 20000)

    # Assert
    widths = [w for cls in ("throttled", "jobq", "jobrun", "joblate")
              for _, w in rect(svg, cls)]
    assert min(widths) >= explain_draw.MIN_SPAN_PX
    assert explain_draw.MIN_SPAN_PX == 3
