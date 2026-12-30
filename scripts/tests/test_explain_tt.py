# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for the TT part of the picture: scripts/target-verify/
explain_tt.py (TT runs, hold spans, step contexts) and explain_draw_tt.py
(the TT lane, the hold band on the Job lane, the TT marker lanes), on the
hand-written TT golden files of timpani-n/tests/explain/scenarios.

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
import explain_draw_tt  # noqa: E402
import explain_tt  # noqa: E402
import explain_view  # noqa: E402

GOLDEN_DIR = os.path.join(REPO_DIR, "timpani-n", "tests", "explain",
                          "scenarios")
Run = explain_tt.TtRun


def golden(name):
    header = explain_view.model_header("0123abc", False, "f" * 40)
    with open(os.path.join(GOLDEN_DIR, name + ".golden"),
              encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    records = explain_view.validate_steps_file(lines, header)
    return explain_view.build_scenario(name, records)


def svg_of(scenario, lang="en"):
    c = scenario.contract
    return explain_draw.render_svg(scenario.steps, c["budget_us"],
                                   c["period_us"], scenario.name,
                                   c["mit_us"], lang, scenario.tt)


def rects(svg, cls):
    """(x, y, width, height) of every rect of class cls, as floats."""
    return [tuple(float(v) for v in found) for found in re.findall(
        rf'<rect class="{cls}" x="([^"]+)" y="([^"]+)" width="([^"]+)" '
        r'height="([^"]+)"', svg)]


def near(a, b):
    return abs(a - b) < 1e-3


ALONE = golden("tt_alone")
PREEMPTS = golden("tt_preempts_job")
LATE = golden("tt_late_promote")
OVERRUN = golden("tt_overrun_job_miss")
RULE4 = golden("tt_rule4_window_passes")


# ---------------------------------------------------------------- runs

def test_tt_runs_of_tt_alone_follow_the_release_run_and_sleep_steps():
    # Arrange / Act
    runs = explain_tt.tt_runs(ALONE.steps, ALONE.tt)

    # Assert
    assert runs == (
        Run(0, 2000, 5000, 0, 1500, False, None, False, False, 0),
        Run(10000, 12000, 15000, 10000, 13000, False, None, True, False, 0),
        Run(20000, 22000, 25000, 20000, 25500, True, 500, True, False, 1),
        Run(30000, 32000, 35000, 30000, 36000, True, 1000, True, True, 2),
        Run(40000, 42000, 45000, 40000, 45200, True, 200, True, False, 3))


def test_tt_runs_are_empty_without_a_tt_contract():
    # Arrange
    normal = golden("normal")

    # Act / Assert
    assert explain_tt.tt_runs(normal.steps, None) == ()


def test_a_tt_run_starts_at_its_tt_run_start_not_at_its_release():
    # Arrange: tt_alone with run 2 starting 500 us after its release
    index = next(i for i, s in enumerate(ALONE.steps)
                 if s["input"] == "tt_run_start" and s["t_us"] == 10000)
    late_start = {**ALONE.steps[index], "t_us": 10500}
    steps = ALONE.steps[:index] + (late_start,) + ALONE.steps[index + 1:]

    # Act
    runs = explain_tt.tt_runs(steps, ALONE.tt)

    # Assert
    assert runs[1].release_us == 10000
    assert runs[1].start_us == 10500 and runs[1].end_us == 13000


def test_a_tt_run_that_has_not_slept_is_open():
    # Arrange: tt_alone cut after the start of the last run
    steps = ALONE.steps[:-1]

    # Act
    runs = explain_tt.tt_runs(steps, ALONE.tt)

    # Assert
    assert runs[-1].start_us == 40000 and runs[-1].end_us is None
    assert runs[-1].count is None


@pytest.mark.parametrize("scenario,spans", [
    (PREEMPTS, ((10000, 12000), (30500, 32000))),
    (LATE, ((10000, 12000), (20000, 21500))),
    (OVERRUN, ((10000, 14500),)),
    (RULE4, ((10000, 14000),)),
    (ALONE, ()),
])
def test_hold_spans_run_while_bpf_tt_holds_dispatch_is_set(scenario, spans):
    # Arrange / Act
    found = explain_tt.hold_spans(scenario.steps, 99000)

    # Assert
    assert found == spans


# ---------------------------------------------------------------- contexts

def test_context_of_a_release_says_whether_it_preempts_the_cbs_task():
    # Arrange
    ctxs = explain_tt.tt_contexts(PREEMPTS.steps, PREEMPTS.tt)
    steps = PREEMPTS.steps

    # Act
    preempts = [(s["t_us"], c.preempts_cbs) for s, c in zip(steps, ctxs)
                if s["input"] == "tt_release"]

    # Assert
    assert preempts == [(0, False), (10000, True), (20000, False),
                        (30000, False)]


def test_context_of_a_run_start_after_a_tt_wait_gives_the_wait():
    # Arrange
    ctxs = explain_tt.tt_contexts(PREEMPTS.steps, PREEMPTS.tt)

    # Act
    waits = [(s["t_us"], c.waited_for_tt) for s, c in
             zip(PREEMPTS.steps, ctxs) if s["input"] == "run_start"]

    # Assert
    assert waits == [(9000, None), (12000, (10000, 12000)),
                     (32000, (30500, 32000))]


def test_context_of_the_late_promotion_names_the_tt_run_and_held_kick():
    # Arrange
    ctxs = explain_tt.tt_contexts(LATE.steps, LATE.tt)

    # Act
    promote = next(c for s, c in zip(LATE.steps, ctxs)
                   if s["rule"] == "R3_refill")

    # Assert
    assert promote.waited_for_tt == (20000, 21500)
    assert promote.held_back_checks == (21000,)


def test_context_of_a_promotion_without_tt_has_no_tt_cause():
    # Arrange
    steps = golden("late_promote").steps

    # Act
    ctxs = explain_tt.tt_contexts(steps, None)

    # Assert
    assert all(c.waited_for_tt is None for c in ctxs)
    assert all(c.held_back_checks == () for c in ctxs)


def test_context_of_a_tt_sleep_knows_the_report_state_before_it():
    # Arrange
    ctxs = explain_tt.tt_contexts(ALONE.steps, ALONE.tt)

    # Act
    states = [(s["t_us"], c.reported_before) for s, c in
              zip(ALONE.steps, ctxs) if s["input"] == "tt_sleep"]

    # Assert
    assert states == [(1500, False), (13000, False), (25500, False),
                      (36000, False), (45200, True)]


# ---------------------------------------------------------------- drawing

def test_axis_includes_the_tt_deadline_after_the_last_step():
    # Arrange: tt_alone up to the start of its first run (deadline 5000)
    steps = ALONE.steps[:2]

    # Act
    axis = explain_draw.axis_for(steps)

    # Assert
    assert axis.end_us >= 5000


def test_tt_lane_draws_one_bar_per_tt_run_at_its_times():
    # Arrange
    scale = explain_draw.Scale(explain_draw.axis_for(ALONE.steps), 2000)

    # Act
    bars = rects(svg_of(ALONE), "ttrun")

    # Assert
    expected = [(0, 1500), (10000, 13000), (20000, 25500), (30000, 36000),
                (40000, 45200)]
    assert len(bars) == len(expected)
    for (x, _, width, _), (start, end) in zip(bars, expected):
        assert near(x, scale.x(start))
        assert near(width, scale.x(end) - scale.x(start))


def test_tt_lane_draws_the_slot_as_an_outline_from_release_to_slot_end():
    # Arrange
    scale = explain_draw.Scale(explain_draw.axis_for(ALONE.steps), 2000)

    # Act
    slots = rects(svg_of(ALONE), "ttslot")

    # Assert
    assert len(slots) == 5
    for (x, _, width, _), release in zip(slots, range(0, 50000, 10000)):
        assert near(x, scale.x(release))
        assert near(width, scale.x(release + 2000) - scale.x(release))


def test_tt_lane_marks_the_late_part_of_each_missed_run():
    # Arrange
    scale = explain_draw.Scale(explain_draw.axis_for(ALONE.steps), 2000)

    # Act
    late = rects(svg_of(ALONE), "ttlate")

    # Assert: runs 3, 4, 5 miss their deadlines 25000, 35000, 45000
    assert [round(x, 3) for x, _, _, _ in late] == [
        round(scale.x(t), 3) for t in (25000, 35000, 45000)]


def test_tt_lane_lies_between_the_budget_picture_and_the_job_lane():
    # Arrange / Act
    svg = svg_of(PREEMPTS)

    # Assert
    tt_y = rects(svg, "ttrun")[0][1]
    job_y = rects(svg, "jobrun")[0][1]
    assert explain_draw.PLOT_TOP + explain_draw.PLOT_HEIGHT < tt_y < job_y


def test_tt_bars_are_not_drawn_as_cbs_run_bars():
    # Arrange
    scale = explain_draw.Scale(explain_draw.axis_for(PREEMPTS.steps), 2000)

    # Act
    running = rects(svg_of(PREEMPTS), "running")

    # Assert: CBS runs 9000-10000, 12000-13000, 32000-33500 only
    assert [round(x, 3) for x, _, _, _ in running] == [
        round(scale.x(t), 3) for t in (9000, 12000, 32000)]


def test_hold_band_covers_the_wait_for_tt_on_the_job_lane():
    # Arrange
    scale = explain_draw.Scale(explain_draw.axis_for(OVERRUN.steps), 2000)

    # Act
    bands = rects(svg_of(OVERRUN), "ttholds")

    # Assert
    assert len(bands) == 1
    x, _, width, _ = bands[0]
    assert near(x, scale.x(10000))
    assert near(width, scale.x(14500) - scale.x(10000))


def test_a_scenario_without_tt_has_no_tt_lane_and_keeps_its_height():
    # Arrange
    normal = golden("normal")

    # Act
    svg = svg_of(normal)

    # Assert
    for cls in ("ttrun", "ttslot", "ttholds", "ttlate"):
        assert f'class="{cls}"' not in svg
    assert f'viewBox="0 0 960 {explain_draw.svg_height(1)}"' in svg


def test_tt_markers_cover_every_tt_flag_and_replenish_check():
    # Arrange / Act
    kinds = {name: [m.kind for m in explain_draw_tt.tt_markers(
        s.steps, s.tt)] for name, s in (("alone", ALONE), ("late", LATE),
                                        ("rule4", RULE4))}

    # Assert
    assert kinds["alone"].count("tt_overrun") == 4
    assert kinds["alone"].count("tt_dmiss") == 3
    assert kinds["alone"].count("tt_report") == 1
    assert kinds["late"].count("tt_preempt") == 1
    assert kinds["late"].count("no_kick") == 2
    assert kinds["rule4"] == ["tt_preempt", "no_kick"]


def test_tt_marker_labels_carry_the_numbers_of_their_steps():
    # Arrange / Act
    labels = [m.label for m in explain_draw_tt.tt_markers(ALONE.steps,
                                                          ALONE.tt)]
    late = [m.label for m in explain_draw_tt.tt_markers(LATE.steps,
                                                        LATE.tt)]

    # Assert
    assert "TT miss +1000 us (count 2)" in labels
    assert "DMISS report (2 > max_dmiss 1)" in labels
    assert "slot end +1000 us (P2)" in labels
    assert "no kick: held back (TT active)" in late
    assert "no kick" in late


def label_spans(svg, y):
    """Estimated (left, right) of every marker label on the row y."""
    found = []
    for x, anchor, text in re.findall(
            rf'<text class="lbl" x="([^"]+)" y="{y}" '
            r'text-anchor="(start|end)">([^<]+)</text>', svg):
        width = explain_draw_tt.label_width(text)
        left = float(x) if anchor == "start" else float(x) - width
        found.append((left, left + width))
    return sorted(found)


@pytest.mark.parametrize("scenario,lang", [
    (ALONE, "en"), (ALONE, "ko"), (LATE, "en"), (LATE, "ko"),
])
def test_tt_marker_labels_in_one_lane_do_not_cover_each_other(scenario,
                                                               lang):
    # Arrange
    svg = svg_of(scenario, lang)
    found = explain_draw_tt.tt_markers(scenario.steps, scenario.tt, lang)
    lanes = explain_draw_tt.used_lanes(found)
    top = explain_draw.lane_top(1, True) + explain_draw.LANE_HEIGHT * len(
        explain_draw.MARKER_LANES)

    # Act
    rows = [label_spans(svg, f"{top + explain_draw.LANE_HEIGHT * i + 4:g}")
            for i in range(len(lanes))]

    # Assert
    for spans in rows:
        assert spans
        assert all(a[1] <= b[0] for a, b in zip(spans, spans[1:])), spans
        assert all(0 <= a and b <= explain_draw.SVG_WIDTH for a, b in spans)


def test_label_anchors_flip_a_label_that_would_cover_the_next_marker():
    # Arrange: two markers 33 px apart near the right edge
    xs = [764.6, 797.7]
    labels = ["no kick: held back (TT active)", "no kick"]

    # Act
    anchors = explain_draw_tt.label_anchors(xs, labels)

    # Assert
    assert anchors == ("end", "start")


def test_svg_height_grows_with_the_tt_lane_and_its_marker_lanes():
    # Arrange
    svg = svg_of(ALONE)
    lanes = explain_draw_tt.used_lanes(
        explain_draw_tt.tt_markers(ALONE.steps, ALONE.tt))

    # Act
    height = explain_draw.svg_height(1, len(lanes), True)

    # Assert
    assert lanes == ("tt_overrun", "tt_dmiss", "tt_report")
    assert f'viewBox="0 0 960 {height}"' in svg
    assert height == (explain_draw.svg_height(1)
                      + explain_draw_tt.TT_LANE_HEIGHT
                      + 3 * explain_draw.LANE_HEIGHT)


@pytest.mark.parametrize("scenario", [ALONE, PREEMPTS, LATE, OVERRUN, RULE4])
def test_korean_tt_svg_has_the_same_shapes_and_numbers(scenario):
    # Arrange
    def shape(svg):
        return re.findall(r'<(rect|circle|line|polygon)[^>]*?class="([^"]+)"'
                          r'[^>]*?(?:x|cx|x1|points)="([^"]+)"', svg)

    # Act
    en, ko = svg_of(scenario, "en"), svg_of(scenario, "ko")

    # Assert
    assert shape(en) == shape(ko)
    assert re.findall(r"\d+", re.sub(r"<[^>]+>", " ", en)).count("2000") \
        == re.findall(r"\d+", re.sub(r"<[^>]+>", " ", ko)).count("2000")


def test_tt_lane_escapes_the_task_name():
    # Arrange
    tt = {**ALONE.tt, "task": "<b&>"}

    # Act
    svg = explain_draw.render_svg(ALONE.steps, 2000, 20000, "t", 20000,
                                  "en", tt)

    # Assert
    assert "<b&>" not in svg
    assert "&lt;b&amp;&gt;" in svg
