# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
The TT parts of the explain picture, drawn by explain_draw.render_svg()
when a scenario has a TT task (timpani-n/tests/explain/README.md, "Page
parts for TT"):

  - the TT lane, between the budget picture and the Job lane: per release
    the slot [release, release + wcet_us) as an outline (table data that
    nothing enforces at run time), a release mark, the TT deadline mark,
    one bar per TT run from tt_run_start to tt_sleep (open to the axis end
    while it runs) and a red part from the TT deadline to a late tt_sleep;
  - a shaded band on the Job lane while bpf_tt_holds_dispatch is set;
  - TT marker lanes, only those a scenario uses: TT preemption of the CBS
    run, the replenisher's kick decision, slot overrun (P2, not built), TT
    deadline miss, FaultMonitor report.

Every time comes from a step; nothing here modifies its input.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

import explain_schema_tt as tt
import explain_svg
import explain_text
import explain_tt
from explain_svg import (LABEL_GAP, LANE_HEIGHT, MARKER_RADIUS, PLOT_LEFT,
                         PLOT_TOP, SVG_WIDTH, Marker, Scale)

Step = Dict[str, Any]

TT_LANE_HEIGHT = 32
SLOT_OFFSET = 6
SLOT_HEIGHT = 18
BAR_OFFSET = 11
BAR_HEIGHT = 8
LABEL_LEFT_GAP = 6
TT_MARKER_LANES = ("tt_preempt", "replenish", "tt_overrun", "tt_dmiss",
                   "tt_report")
LANE_OF = {"kick": "replenish", "no_kick": "replenish"}
NARROW_CHAR_PX = 5.5
WIDE_CHAR_PX = 11.0
WIDE_CHAR_START = 0x2E80
EDGE_PAD_PX = 2
Interval = Tuple[float, float]
DEFAULT_LANG = explain_text.DEFAULT_LANG


def _say(lang: str, key: str, **values: Any) -> str:
    return explain_text.text(lang, key, **values)


# ---------------------------------------------------------------- markers

def lane_of(m: Marker) -> str:
    return LANE_OF.get(m.kind, m.kind)


def _check_marker(s: Step, lang: str) -> Marker:
    if s["rule"] == tt.KICK:
        return Marker("kick", s["t_us"], _say(lang, "mk_kick"))
    key = ("mk_no_kick_held" if tt.FLAG_KICK_HELD_BACK in s["flags"]
           else "mk_no_kick")
    return Marker("no_kick", s["t_us"], _say(lang, key))


def _sleep_markers(s: Step, slot_end: int, limit: int,
                   lang: str) -> List[Marker]:
    t, flags, found = s["t_us"], s["flags"], []
    if tt.FLAG_TT_SLOT_OVERRUN in flags:
        found.append(Marker("tt_overrun", t, _say(
            lang, "mk_tt_overrun", over=t - slot_end)))
    if tt.FLAG_TT_DMISS in flags:
        found.append(Marker("tt_dmiss", t, _say(
            lang, "mk_tt_dmiss", late=s["tt_late_us"],
            count=s["tt_dmiss_count"])))
    if tt.FLAG_TT_REPORTED in flags:
        found.append(Marker("tt_report", t, _say(
            lang, "mk_tt_report", count=s["tt_dmiss_count"], limit=limit)))
    return found


def _step_markers(s: Step, release: Optional[int], contract: Step,
                  lang: str) -> List[Marker]:
    if s["input"] == tt.RUN_END and tt.FLAG_TT_PREEMPT in s["flags"]:
        return [Marker("tt_preempt", s["t_us"], _say(lang, "mk_tt_preempt"))]
    if s["input"] == tt.REPLENISH_CHECK:
        return [_check_marker(s, lang)]
    if s["input"] == tt.TT_SLEEP and release is not None:
        return _sleep_markers(s, release + contract["wcet_us"],
                              contract["max_dmiss"] or 0, lang)
    return []


def tt_markers(steps: Sequence[Step], tt_contract: Optional[Step],
               lang: str = DEFAULT_LANG) -> Tuple[Marker, ...]:
    """TT preemptions, replenish checks, slot overruns, TT misses and
    reports, in step order."""
    if tt_contract is None:
        return ()
    ctxs = explain_tt.tt_contexts(steps, tt_contract)
    return tuple(m for s, c in zip(steps, ctxs)
                 for m in _step_markers(s, c.release_us, tt_contract, lang))


def used_lanes(found: Sequence[Marker]) -> Tuple[str, ...]:
    """The TT marker lanes that hold at least one marker, in lane order."""
    lanes = {lane_of(m) for m in found}
    return tuple(lane for lane in TT_MARKER_LANES if lane in lanes)


def label_width(label: str) -> float:
    """A rough width of a label in px (wide glyphs such as Hangul count
    double); used only to keep labels in one lane apart."""
    return sum(WIDE_CHAR_PX if ord(c) >= WIDE_CHAR_START else NARROW_CHAR_PX
               for c in label)


def _span(x: float, width: float, anchor: str) -> Interval:
    if anchor == "start":
        return x + LABEL_GAP, x + LABEL_GAP + width
    return x - LABEL_GAP - width, x - LABEL_GAP


def _fits(span: Interval, taken: Sequence[Interval]) -> bool:
    inside = EDGE_PAD_PX <= span[0] and span[1] <= SVG_WIDTH - EDGE_PAD_PX
    return inside and all(span[1] <= a or b <= span[0] for a, b in taken)


def _greedy(xs: Sequence[float], widths: Sequence[float],
            order: Sequence[int], prefer: Tuple[str, str]
            ) -> Tuple[Dict[int, str], int]:
    """Anchors chosen marker by marker, and how many labels collide."""
    taken = [(x - MARKER_RADIUS - 1, x + MARKER_RADIUS + 1) for x in xs]
    anchors: Dict[int, str] = {}
    clashes = 0
    for i in order:
        spans = [(a, _span(xs[i], widths[i], a)) for a in prefer]
        free = [(a, sp) for a, sp in spans if _fits(sp, taken)]
        anchor, span = free[0] if free else spans[0]
        clashes += 0 if free else 1
        anchors[i] = anchor
        taken.append(span)
    return anchors, clashes


def label_anchors(xs: Sequence[float], labels: Sequence[str]
                  ) -> Tuple[str, ...]:
    """Anchor ("start": right of the marker, "end": left of it) per label
    of one lane, so that labels do not cover each other where they fit:
    labels placed from the left preferring the right side, or from the
    right preferring the left side, whichever collides less."""
    widths = [label_width(label) for label in labels]
    forward = _greedy(xs, widths, range(len(xs)), ("start", "end"))
    backward = _greedy(xs, widths, range(len(xs) - 1, -1, -1),
                       ("end", "start"))
    best = forward if forward[1] <= backward[1] else backward
    return tuple(best[0][i] for i in range(len(xs)))


def _shape(m: Marker, x: float, y: float, anchor: str,
           lang: str) -> List[str]:
    tip = _say(lang, "tip_marker", label=m.label, t=m.t_us)
    cls = f"mk-{m.kind.replace('_', '')}"
    label_x = x + LABEL_GAP if anchor == "start" else x - LABEL_GAP
    return [explain_svg.vline("guide", x, PLOT_TOP, y, tip),
            explain_svg.circle(cls, x, y, MARKER_RADIUS, tip),
            explain_svg.text("lbl", label_x, y + 4, m.label, anchor)]


def marker_parts(found: Sequence[Marker], scale: Scale, top: float,
                 lang: str) -> List[str]:
    """Guide lines, shapes and labels of the TT markers, one lane per
    used lane from top; a hollow circle for a check that sent no kick."""
    parts: List[str] = []
    for row, lane in enumerate(used_lanes(found)):
        in_lane = [m for m in found if lane_of(m) == lane]
        xs = [scale.x(m.t_us) for m in in_lane]
        anchors = label_anchors(xs, [m.label for m in in_lane])
        y = top + LANE_HEIGHT * row
        for m, x, anchor in zip(in_lane, xs, anchors):
            parts += _shape(m, x, y, anchor, lang)
    return parts


# ---------------------------------------------------------------- TT lane

def _slot_parts(run: explain_tt.TtRun, top: float, scale: Scale,
                lang: str) -> List[str]:
    x = scale.x(run.release_us)
    return [
        explain_svg.rect("ttslot", x, top + SLOT_OFFSET,
                         scale.x(run.slot_end_us), SLOT_HEIGHT,
                         _say(lang, "tip_tt_slot", start=run.release_us,
                              end=run.slot_end_us)),
        explain_svg.vline("ttrel", x, top + 2, top + TT_LANE_HEIGHT - 2,
                          _say(lang, "tip_tt_release", t=run.release_us)),
        explain_svg.vline("ttdl", scale.x(run.deadline_us), top + 4,
                          top + TT_LANE_HEIGHT - 4,
                          _say(lang, "tip_tt_deadline", t=run.deadline_us))]


def _run_parts(run: explain_tt.TtRun, top: float, scale: Scale,
               lang: str) -> List[str]:
    if run.start_us is None:
        return []
    end = scale.axis.end_us if run.end_us is None else run.end_us
    y = top + BAR_OFFSET
    parts = [explain_svg.rect("ttrun", scale.x(run.start_us), y,
                              scale.x(end), BAR_HEIGHT,
                              _say(lang, "tip_tt_run", start=run.start_us,
                                   end=end))]
    if run.missed and run.end_us is not None:
        parts.append(explain_svg.rect(
            "ttlate", scale.x(run.deadline_us), y, scale.x(run.end_us),
            BAR_HEIGHT, _say(lang, "tip_tt_late", late=run.late_us)))
    return parts


def tt_lane(steps: Sequence[Step], tt_contract: Step, scale: Scale,
            top: float, lang: str) -> List[str]:
    """SVG parts of the TT lane whose top is at top."""
    title = _say(lang, "tt_lane_title", task=tt_contract["task"])
    parts = [explain_svg.text("lbl", PLOT_LEFT - LABEL_LEFT_GAP,
                              top + BAR_OFFSET + BAR_HEIGHT, title, "end")]
    for run in explain_tt.tt_runs(steps, tt_contract):
        parts += _slot_parts(run, top, scale, lang)
        parts += _run_parts(run, top, scale, lang)
    return parts


def hold_band(steps: Sequence[Step], scale: Scale, top: float,
              height: float, lang: str) -> List[str]:
    """A shaded band over the Job lane while the CBS task waits for TT."""
    return [explain_svg.rect("ttholds", scale.x(start), top, scale.x(end),
                             height, _say(lang, "tip_tt_holds", start=start,
                                          end=end))
            for start, end in explain_tt.hold_spans(steps, scale.axis.end_us)]
