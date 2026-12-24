# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Drawing for explain_view.py: explain-mode step records to an inline SVG.

The first half maps steps (dicts in the "step" format of rec_schema.py) to
plain numbers in model microseconds: the axis, the stepped remaining-budget
line, throttled and running spans, window boundaries and markers. The
second half scales those numbers and writes SVG text. Nothing here reads
files or modifies its input.

The picture has these parts, top to bottom:
  - the budget picture of the scheduler layer (job_fsm.h): remaining
    budget, throttled and running spans, window boundaries. A run that
    consumes budget is drawn as one drop at its run_end, because the runner
    reports the charge there;
  - with a TT task, the TT lane (explain_draw_tt.py): one bar per TT run,
    the slot as an outline, release and TT deadline marks;
  - the Job lane of the Event/Job layer (built in libtimpani_evt and
    TIMPANI-N, restated by the tool): one bar per Job from
    its Event arrival to its done, queued part and in-progress part told
    apart, a tick at its absolute deadline, a red mark at the deadline of a
    Job that missed it, and a red part from the deadline to a late done;
  - marker lanes: Event arrival, MIT violation, kernel activation,
    promotion scan without refill, promotion, BUDGET_EXCEED, then the TT
    marker lanes a scenario uses (explain_draw_tt.py).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

import explain_draw_tt
import explain_jobs
import explain_svg
import explain_text
import rec_schema
# Axis, Marker, Scale and MIN_SPAN_PX are also part of this module's API.
from explain_svg import (LABEL_GAP, LANE_HEIGHT, MARKER_RADIUS,
                         MIN_SPAN_PX, PLOT_BOTTOM, PLOT_HEIGHT, PLOT_LEFT,
                         PLOT_TOP, PLOT_WIDTH, SVG_WIDTH, US_PER_MS, Axis,
                         Marker, Scale)

Step = Dict[str, Any]
Span = Tuple[int, int]

END_PAD_US = 1000
TICK_FACTORS = (1, 2, 5)
TICK_DECADE = 10
MAX_TICKS = 12

RUN_STRIP_HEIGHT = 8
TICK_LABEL_GAP = 16
JOB_LANE_TOP = PLOT_BOTTOM + 44
JOB_ROW_HEIGHT = 24
JOB_BAR_OFFSET = 12
JOB_BAR_HEIGHT = 8
JOB_LABEL_OFFSET = 10
JOB_TICK_PAD = 4
JOB_MISS_RADIUS = 4
LANE_GAP = 18
DIAMOND_RADIUS = MARKER_RADIUS + 1

MARKER_LANES = ("post", "mit", "activate", "no_refill", "promote",
                "budget_exceed")

FLAG_MISS = rec_schema.FLAG_DEADLINE_MISS
FLAG_MIT = rec_schema.FLAG_MIT_VIOLATION
FLAG_EXCEED = rec_schema.FLAG_BUDGET_EXCEED
FLAG_DONE_LATE = rec_schema.FLAG_DONE_LATE
DIAMOND_KIND = "mit"
DEFAULT_LANG = explain_text.DEFAULT_LANG


# ---------------------------------------------------------------- numbers

def _floor_ms(value: int) -> int:
    return (value // US_PER_MS) * US_PER_MS


def _ceil_ms(value: int) -> int:
    return -(-value // US_PER_MS) * US_PER_MS


def axis_for(steps: Sequence[Step]) -> Axis:
    """From the first step, to 1 ms after the last step or deadline."""
    times = [s["t_us"] for s in steps]
    times += [s[key] for s in steps
              for key in ("abs_deadline_us", "tt_abs_deadline_us")
              if s.get(key) is not None]
    return Axis(_floor_ms(min(times)), _ceil_ms(max(times) + END_PAD_US))


def budget_points(steps: Sequence[Step], axis: Axis) -> Tuple[Span, ...]:
    """Corners of the stepped remaining-budget line, ending at the axis end."""
    points: List[Span] = [(steps[0]["t_us"], steps[0]["remaining_us"])]
    level = steps[0]["remaining_us"]
    for s in steps[1:]:
        if s["remaining_us"] != level:
            points += [(s["t_us"], level), (s["t_us"], s["remaining_us"])]
            level = s["remaining_us"]
    return tuple(points + [(axis.end_us, level)])


def _spans(steps: Sequence[Step], opens, closes, axis: Axis
           ) -> Tuple[Span, ...]:
    return explain_svg.spans(steps, opens, closes, axis.end_us)


def throttled_spans(steps: Sequence[Step], axis: Axis) -> Tuple[Span, ...]:
    """Time spans in which the server is throttled."""
    return _spans(steps, lambda s: s["throttled"] == 1,
                  lambda s: s["throttled"] == 0, axis)


def running_spans(steps: Sequence[Step], axis: Axis) -> Tuple[Span, ...]:
    """Time spans from run_start to the next run_end."""
    return _spans(steps, lambda s: s["input"] == "run_start",
                  lambda s: s["input"] == "run_end", axis)


def window_boundaries(steps: Sequence[Step], period_us: int, axis: Axis
                      ) -> Tuple[int, ...]:
    """Start and end of every CBS window seen, inside the axis."""
    ends = {s["window_end_us"] for s in steps
            if s["window_end_us"] is not None}
    bounds = ends | {end - period_us for end in ends}
    return tuple(sorted(b for b in bounds
                        if axis.start_us <= b <= axis.end_us))


def _promote_label(s: Step, ctx: explain_jobs.StepContext, lang: str) -> str:
    late_us = s["late_us"]
    if explain_jobs.throttled_after_window_end(s, ctx):
        return explain_text.text(lang, "mk_promote_window_ended", late=late_us)
    if late_us:
        return explain_text.text(lang, "mk_promote_late", late=late_us)
    return explain_text.text(lang, "mk_promote")


def _mit_label(s: Step, interval_us: Optional[int],
               mit_us: Optional[int], lang: str) -> str:
    """Short on purpose: two labels in one lane must not overlap. The MIT
    is a property of the Event arrivals, so the label names Events."""
    if mit_us is None:
        mit = explain_text.text(lang, "mk_mit_none")
    else:
        mit = explain_text.text(lang, "mk_mit_limit", mit=mit_us)
    gap = "?" if interval_us is None else str(interval_us)
    event = s["step_job"]
    return explain_text.text(lang, "mk_mit", event=event, prev=event - 1,
                             gap=gap, mit=mit)


def _activate_label(s: Step, lang: str) -> str:
    key = ("mk_activate_carryover" if s["rule"] == "R1_keep_carryover"
           else "mk_activate_refill")
    return explain_text.text(lang, key)


def _exceed_label(throttle_after: Optional[str], lang: str) -> str:
    key = ("mk_budget_exceed_enq" if throttle_after == explain_jobs.RUN_END
           else "mk_budget_exceed")
    return explain_text.text(lang, key)


def _event_markers(s: Step, ctx: explain_jobs.StepContext,
                   mit_us: Optional[int], lang: str) -> List[Marker]:
    if s["input"] != explain_jobs.POST:
        return []
    found = [Marker("post", s["t_us"], explain_text.text(
        lang, "mk_post", job=s["step_job"]))]
    if FLAG_MIT in s["flags"]:
        found.append(Marker("mit", s["t_us"], _mit_label(
            s, ctx.post_interval_us, mit_us, lang)))
    return found


def _scheduler_markers(s: Step, ctx: explain_jobs.StepContext,
                       lang: str) -> List[Marker]:
    found = []
    if s["input"] == explain_jobs.ACTIVATE:
        found.append(Marker("activate", s["t_us"], _activate_label(s, lang)))
    if s["rule"] == "R3_no_refill":
        found.append(Marker("no_refill", s["t_us"],
                            explain_text.text(lang, "mk_no_refill")))
    if s["rule"] == "R3_refill":
        found.append(Marker("promote", s["t_us"],
                            _promote_label(s, ctx, lang)))
    if FLAG_EXCEED in s["flags"]:
        found.append(Marker("budget_exceed", s["t_us"],
                            _exceed_label(ctx.throttle_after, lang)))
    return found


def markers(steps: Sequence[Step], mit_us: Optional[int] = None,
            lang: str = DEFAULT_LANG) -> Tuple[Marker, ...]:
    """Event arrivals, MIT violations, activations, promotion attempts,
    promotions and BUDGET_EXCEED, in step order."""
    ctxs = explain_jobs.contexts(steps)
    return tuple(m for s, ctx in zip(steps, ctxs)
                 for m in (_event_markers(s, ctx, mit_us, lang)
                           + _scheduler_markers(s, ctx, lang)))


def _nice_step_ms(min_step_ms: int) -> int:
    """Smallest 1-2-5 x 10^k value in ms that is at least min_step_ms."""
    power = 1
    while True:
        for factor in TICK_FACTORS:
            if factor * power >= min_step_ms:
                return factor * power
        power *= TICK_DECADE


def ticks(axis: Axis) -> Tuple[int, ...]:
    """Axis ticks on whole ms, at most MAX_TICKS of them on any axis."""
    span = axis.end_us - axis.start_us
    min_step_ms = max(1, -(-span // ((MAX_TICKS - 1) * US_PER_MS)))
    step_us = _nice_step_ms(min_step_ms) * US_PER_MS
    first = -(-axis.start_us // step_us) * step_us
    return tuple(range(first, axis.end_us + 1, step_us))


# ---------------------------------------------------------------- SVG parts

_n = explain_svg.num
_esc = explain_svg.esc
_rect = explain_svg.rect
_vline = explain_svg.vline
_text = explain_svg.text
_label_place = explain_svg.label_place



def _frame(scale: Scale, lang: str) -> List[str]:
    parts = [f'<rect class="plot" x="{PLOT_LEFT}" y="{PLOT_TOP}" '
             f'width="{PLOT_WIDTH}" height="{PLOT_HEIGHT}"/>']
    for t in ticks(scale.axis):
        x = scale.x(t)
        parts.append(_vline("tick", x, PLOT_BOTTOM, PLOT_BOTTOM + 4,
                            f"{t} us"))
        parts.append(_text("lbl", x, PLOT_BOTTOM + TICK_LABEL_GAP,
                           f"{t // US_PER_MS}", "middle"))
    parts.append(_text("lbl", PLOT_LEFT + PLOT_WIDTH,
                       PLOT_BOTTOM + 2 * TICK_LABEL_GAP,
                       explain_text.text(lang, "axis_title"), "end"))
    parts.append(_text("lbl", PLOT_LEFT - 6, scale.y(scale.budget_us) + 4,
                       f"{scale.budget_us} us", "end"))
    parts.append(_text("lbl", PLOT_LEFT - 6, PLOT_BOTTOM + 4, "0", "end"))
    return parts


def _bands(steps: Sequence[Step], scale: Scale, lang: str) -> List[str]:
    parts = []
    for start, end in throttled_spans(steps, scale.axis):
        parts.append(_rect("throttled", scale.x(start), PLOT_TOP,
                           scale.x(end), PLOT_HEIGHT,
                           explain_text.text(lang, "tip_throttled",
                                             start=start, end=end)))
    for start, end in running_spans(steps, scale.axis):
        parts.append(_rect("running", scale.x(start),
                           PLOT_BOTTOM - RUN_STRIP_HEIGHT, scale.x(end),
                           RUN_STRIP_HEIGHT, explain_text.text(
                               lang, "tip_running", start=start, end=end)))
    return parts


def _lines(steps: Sequence[Step], period_us: int, scale: Scale,
           lang: str) -> List[str]:
    parts = [_vline("window", scale.x(b), PLOT_TOP, PLOT_BOTTOM,
                    explain_text.text(lang, "tip_window", t=b))
             for b in window_boundaries(steps, period_us, scale.axis)]
    points = " ".join(f"{_n(scale.x(t))},{_n(scale.y(r))}"
                      for t, r in budget_points(steps, scale.axis))
    tip = _esc(explain_text.text(lang, "tip_budget"))
    parts.append(f'<polyline class="budget" points="{points}">'
                 f"<title>{tip}</title></polyline>")
    return parts


def _tip(m: Marker, lang: str) -> str:
    return explain_text.text(lang, "tip_marker", label=m.label, t=m.t_us)


def _shape(m: Marker, x: float, y: float, lang: str) -> str:
    """A diamond for an MIT violation, a circle for every other marker."""
    cls = f"mk-{m.kind.replace('_', '')}"
    tip = f"<title>{_esc(_tip(m, lang))}</title>"
    if m.kind != DIAMOND_KIND:
        return (f'<circle class="{cls}" cx="{_n(x)}" cy="{_n(y)}" '
                f'r="{MARKER_RADIUS}">{tip}</circle>')
    r = DIAMOND_RADIUS
    corners = ((x, y - r), (x + r, y), (x, y + r), (x - r, y))
    points = " ".join(f"{_n(px)},{_n(py)}" for px, py in corners)
    return f'<polygon class="{cls}" points="{points}">{tip}</polygon>'


# ---------------------------------------------------------------- Job lane

def _job_bar_parts(bar: explain_jobs.JobBar, top: float, end: int,
                   scale: Scale, lang: str) -> List[str]:
    """The queued part and the in-progress part of one Job."""
    y = top + JOB_BAR_OFFSET
    queued_end = end if bar.start_us is None else bar.start_us
    parts = []
    if queued_end > bar.arrival_us:
        parts.append(_rect("jobq", scale.x(bar.arrival_us), y,
                           scale.x(queued_end), JOB_BAR_HEIGHT,
                           explain_text.text(lang, "tip_job_queued",
                                             job=bar.job,
                                             start=bar.arrival_us,
                                             end=queued_end)))
    if bar.start_us is not None and end > bar.start_us:
        parts.append(_rect("jobrun", scale.x(bar.start_us), y, scale.x(end),
                           JOB_BAR_HEIGHT, explain_text.text(
                               lang, "tip_job_running", job=bar.job,
                               start=bar.start_us, end=end)))
    return parts


def _job_deadline_parts(bar: explain_jobs.JobBar, top: float,
                        scale: Scale, lang: str) -> List[str]:
    """Deadline tick, the miss mark at the deadline, the late part."""
    x = scale.x(bar.deadline_us)
    y = top + JOB_BAR_OFFSET
    parts = [_vline("jobdl", x, top + JOB_TICK_PAD,
                    top + JOB_ROW_HEIGHT - JOB_TICK_PAD,
                    explain_text.text(lang, "tip_job_deadline", job=bar.job,
                                      t=bar.deadline_us))]
    if bar.late_us is not None and bar.end_us is not None:
        tip = explain_text.text(lang, "tip_job_late", job=bar.job,
                                late=bar.late_us)
        parts.append(_rect("joblate", x, y, scale.x(bar.end_us),
                           JOB_BAR_HEIGHT, tip))
        label_x, anchor = _label_place(scale.x(bar.end_us), 3)
        parts.append(_text("lbl", label_x, top + JOB_LABEL_OFFSET,
                           explain_text.text(lang, "job_late_label",
                                             late=bar.late_us), anchor))
    if bar.missed:
        tip = explain_text.text(lang, "tip_job_miss", job=bar.job,
                                t=bar.deadline_us)
        parts.append(f'<circle class="mk-miss" cx="{_n(x)}" '
                     f'cy="{_n(y + JOB_BAR_HEIGHT / 2)}" '
                     f'r="{JOB_MISS_RADIUS}"><title>{_esc(tip)}</title>'
                     "</circle>")
    return parts


def job_lane(steps: Sequence[Step], scale: Scale, lang: str,
             lane_y: int = JOB_LANE_TOP) -> Tuple[List[str], int]:
    """SVG parts of the Job lane and the number of rows it uses."""
    bars = explain_jobs.job_bars(steps)
    rows = explain_jobs.job_rows(bars, scale.axis.end_us)
    parts = [_text("lbl", PLOT_LEFT - 6, lane_y + JOB_BAR_OFFSET
                   + JOB_BAR_HEIGHT, explain_text.text(lang, "jobs_title"),
                   "end")]
    for bar, row in zip(bars, rows):
        top = lane_y + JOB_ROW_HEIGHT * row
        end = scale.axis.end_us if bar.end_us is None else bar.end_us
        parts.append(_text("lbl", scale.x(bar.arrival_us),
                           top + JOB_LABEL_OFFSET,
                           explain_text.text(lang, "job_label", job=bar.job)))
        parts += _job_bar_parts(bar, top, end, scale, lang)
        parts += _job_deadline_parts(bar, top, scale, lang)
    return parts, (max(rows) + 1 if rows else 0)


def job_lane_top(has_tt: bool = False) -> int:
    """Top of the Job lane: below the TT lane when there is one."""
    return JOB_LANE_TOP + (explain_draw_tt.TT_LANE_HEIGHT if has_tt else 0)


def lane_top(row_count: int, has_tt: bool = False) -> int:
    """Top of the first marker lane below a Job lane of row_count rows."""
    return (job_lane_top(has_tt) + JOB_ROW_HEIGHT * max(row_count, 1)
            + LANE_GAP)


def svg_height(row_count: int, extra_lanes: int = 0,
               has_tt: bool = False) -> int:
    """Height with the six marker lanes plus extra_lanes TT marker lanes."""
    return (lane_top(row_count, has_tt)
            + LANE_HEIGHT * (len(MARKER_LANES) + extra_lanes))


def _marker(m: Marker, scale: Scale, top: int, lang: str,
            lanes: Sequence[str] = MARKER_LANES) -> List[str]:
    x = scale.x(m.t_us)
    y = top + LANE_HEIGHT * lanes.index(m.kind)
    label_x, anchor = _label_place(x, LABEL_GAP)
    return [_vline("guide", x, PLOT_TOP, y, _tip(m, lang)),
            _shape(m, x, y, lang),
            _text("lbl", label_x, y + 4, m.label, anchor)]


def _tt_parts(steps: Sequence[Step], tt: Optional[Step], scale: Scale,
              rows: int, lang: str) -> Tuple[List[str], int]:
    """The TT lane, the hold band, the TT markers and how many TT marker
    lanes they use; nothing without a TT task."""
    if tt is None:
        return [], 0
    found = explain_draw_tt.tt_markers(steps, tt, lang)
    top = lane_top(rows, True) + LANE_HEIGHT * len(MARKER_LANES)
    parts = (explain_draw_tt.tt_lane(steps, tt, scale, JOB_LANE_TOP, lang)
             + explain_draw_tt.hold_band(steps, scale, job_lane_top(True),
                                         JOB_ROW_HEIGHT * max(rows, 1), lang)
             + explain_draw_tt.marker_parts(found, scale, top, lang))
    return parts, len(explain_draw_tt.used_lanes(found))


def render_svg(steps: Sequence[Step], budget_us: int, period_us: int,
               title: str, mit_us: Optional[int] = None,
               lang: str = DEFAULT_LANG, tt: Optional[Step] = None) -> str:
    """One inline SVG for the steps of one scenario, labels in lang; tt is
    the TT contract, or None for a scenario without a TT task."""
    scale = Scale(axis_for(steps), budget_us)
    has_tt = tt is not None
    lane, rows = job_lane(steps, scale, lang, job_lane_top(has_tt))
    top = lane_top(rows, has_tt)
    tt_parts, extra = _tt_parts(steps, tt, scale, rows, lang)
    body = (_frame(scale, lang) + _bands(steps, scale, lang)
            + _lines(steps, period_us, scale, lang)
            + [p for m in markers(steps, mit_us, lang)
               for p in _marker(m, scale, top, lang)]
            + tt_parts + lane)
    height = svg_height(rows, extra, has_tt)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" '
            f'viewBox="0 0 {SVG_WIDTH} {height}" role="img" '
            f'aria-label="{_esc(title)}"><title>{_esc(title)}</title>'
            + "".join(body) + "</svg>\n")
