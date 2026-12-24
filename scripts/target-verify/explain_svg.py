# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
SVG building blocks shared by explain_draw.py (budget picture, Job lane,
marker lanes) and explain_draw_tt.py (TT lane, hold band, TT markers): the
time axis, the scale, the plot geometry and small text-producing helpers.
Every text is HTML-escaped; nothing here modifies its input.
"""

from __future__ import annotations

import html
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Tuple

Step = Dict[str, Any]
Span = Tuple[int, int]

US_PER_MS = 1000
SVG_WIDTH = 960
PLOT_LEFT = 70
PLOT_WIDTH = 860
PLOT_TOP = 24
PLOT_HEIGHT = 150
PLOT_BOTTOM = PLOT_TOP + PLOT_HEIGHT
LANE_HEIGHT = 20
MARKER_RADIUS = 5
LABEL_GAP = 8
LABEL_FLIP_FRACTION = 0.7
MIN_SPAN_PX = 3


@dataclass(frozen=True)
class Axis:
    start_us: int
    end_us: int


@dataclass(frozen=True)
class Marker:
    kind: str
    t_us: int
    label: str


@dataclass(frozen=True)
class Scale:
    axis: Axis
    budget_us: int

    def x(self, t_us: int) -> float:
        span = max(self.axis.end_us - self.axis.start_us, 1)
        return PLOT_LEFT + (t_us - self.axis.start_us) * PLOT_WIDTH / span

    def y(self, remaining_us: int) -> float:
        budget = max(self.budget_us, 1)
        return PLOT_TOP + (budget - remaining_us) * PLOT_HEIGHT / budget


def spans(steps: Iterable[Step], opens: Callable[[Step], bool],
          closes: Callable[[Step], bool], axis_end_us: int
          ) -> Tuple[Span, ...]:
    """Spans from a step that opens to the next step that closes; a span
    still open at the end reaches axis_end_us."""
    found: List[Span] = []
    start = None
    for s in steps:
        if start is None and opens(s):
            start = s["t_us"]
        elif start is not None and closes(s):
            found.append((start, s["t_us"]))
            start = None
    if start is not None:
        found.append((start, axis_end_us))
    return tuple(found)


def num(value: float) -> str:
    return f"{value:g}"


def esc(text: Any) -> str:
    return html.escape(str(text), quote=True)


def rect(cls: str, x1: float, y: float, x2: float, h: float, tip: str
         ) -> str:
    return (f'<rect class="{cls}" x="{num(x1)}" y="{num(y)}" '
            f'width="{num(max(x2 - x1, MIN_SPAN_PX))}" height="{num(h)}">'
            f'<title>{esc(tip)}</title></rect>')


def vline(cls: str, x: float, y1: float, y2: float, tip: str) -> str:
    return (f'<line class="{cls}" x1="{num(x)}" y1="{num(y1)}" '
            f'x2="{num(x)}" y2="{num(y2)}"><title>{esc(tip)}</title></line>')


def text(cls: str, x: float, y: float, content: str, anchor: str = "start"
         ) -> str:
    return (f'<text class="{cls}" x="{num(x)}" y="{num(y)}" '
            f'text-anchor="{anchor}">{esc(content)}</text>')


def label_place(x: float, gap: float) -> Tuple[float, str]:
    """Label right of x, or left of it near the right edge of the plot."""
    if x > PLOT_LEFT + PLOT_WIDTH * LABEL_FLIP_FRACTION:
        return x - gap, "end"
    return x + gap, "start"


def circle(cls: str, x: float, y: float, radius: float, tip: str) -> str:
    return (f'<circle class="{cls}" cx="{num(x)}" cy="{num(y)}" '
            f'r="{num(radius)}"><title>{esc(tip)}</title></circle>')
