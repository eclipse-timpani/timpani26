# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Text excerpts of the saved trace of a series S run (r_trace.py), written
into the run directory so that they reach the per-run record file:

- gap cut (a traced run that fails the stall rule): from GAP_MARGIN_S
  before the start of the longest producer period in the window to
  GAP_MARGIN_S after its end. The end is the runner stamp of the producer
  line with the longest period, the start is the end minus that period;
  files trace_gap_t26cpu.txt and trace_gap_t26wake.txt;
- reference cut (the first traced run of a series that passes): REF_S
  from snapshot S2; files trace_ref_t26cpu.txt and trace_ref_t26wake.txt.

Realtime (the runner stamps) becomes trace time with the marker line of
t26wake: offset = rt_ns of the marker minus the marker's own trace
timestamp. Lines are chosen only by their "<seconds>.<fraction>:"
timestamp field, never by the event text; lines without one (headers,
LOST markers) are left out. An excerpt longer than MAX_LINES keeps the
lines nearest to the focus (the producer period, or the reference
second) and says so in its header.

Every failure raises CutError with a short reason; the caller records
trace_cut=failed and the gzip files stay.
"""

from __future__ import annotations

import errno
import gzip
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, List, Optional, Sequence, Tuple

from app_log_stats import (PRODUCER_PREFIX, Window, in_window,
                           parse_producer, scan_log)
from r_trace import INSTANCE_WAKE, INSTANCES, MARKER, trace_file

KIND_GAP = "gap"
KIND_REF = "ref"
GAP_MARGIN_S = 1.5
REF_S = 1.0
MAX_LINES = 20000
NS_PER_S = 1e9
US_PER_S = 1e6
CENTI_MS_PER_S = 100_000.0
TS_RE = re.compile(r"(?:^|\s)(\d+\.\d{1,9}):(?=\s|$)")
MARKER_RE = re.compile(rf"{MARKER} (\w+) rt_ns=(\d+) mono_ns=(\d+)")
MARK_ORDER = ("start", "end")
EXCERPT_NAME = "trace_{kind}_{instance}.txt"


class CutError(Exception):
    """The excerpt could not be made; reason is one short word."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Span:
    """Lines with start <= trace time < end; focus = what the cap keeps."""
    kind: str
    start: float
    end: float
    focus_start: float
    focus_end: float
    offset: float                 # realtime minus trace time, seconds


@dataclass(frozen=True)
class Excerpt:
    lines: int
    capped: bool


@dataclass(frozen=True)
class Selection:
    lines: Tuple[str, ...]
    capped: bool
    file_first: Optional[float]   # first and last timestamp of the file
    file_last: Optional[float]


@dataclass(frozen=True)
class CutInputs:
    trace_dir: Path
    run: str
    run_dir: Path
    window: Optional[Tuple[float, float]]      # realtime, from result.txt
    s2: Optional[float]                        # realtime of snapshot S2


@dataclass(frozen=True)
class CutResult:
    files: Tuple[Path, ...]
    lines: int
    capped: bool


# ------------------------------------------------------------- reading

def trace_seconds(line: str) -> Optional[float]:
    """The timestamp of a trace line, None for a line without one."""
    match = TS_RE.search(line)
    return None if match is None else float(match.group(1))


def marker_offset(lines: Sequence[str]) -> Optional[float]:
    """Realtime minus trace time from a t26sync marker line (the start
    marker if there is one)."""
    found = {}
    for line in lines:
        match = MARKER_RE.search(line)
        seconds = trace_seconds(line)
        if match is None or seconds is None:
            continue
        found.setdefault(match.group(1),
                         int(match.group(2)) / NS_PER_S - seconds)
    return next((found[mark] for mark in MARK_ORDER if mark in found), None)


def _read_error(path: Path, exc: OSError) -> CutError:
    code = errno.errorcode.get(exc.errno or 0, type(exc).__name__)
    return CutError(f"read_{path.name}_{code}")


def _lines(path: Path) -> Iterator[str]:
    try:
        with gzip.open(path, "rt", encoding="utf-8",
                       errors="replace") as source:
            yield from source
    except OSError as exc:
        raise _read_error(path, exc) from exc


def longest_period(lines: Sequence[str], window: Tuple[float, float]
                   ) -> Optional[Tuple[float, float]]:
    """(realtime end, length in s) of the producer line with the longest
    period in the window, as app_log_stats counts it (the first frame of
    the log has no period); None without such a line."""
    scan = scan_log(lines, PRODUCER_PREFIX, parse_producer)
    bounds = Window(int(round(window[0] * US_PER_S)),
                    int(round(window[1] * US_PER_S)))
    first = scan.frames[0] if scan.frames else None
    timed = [frame for frame in scan.frames
             if frame is not first and in_window(frame.t_us, bounds)]
    if not timed:
        return None
    best = max(timed, key=lambda frame: frame.period_c)
    return best.t_us / US_PER_S, best.period_c / CENTI_MS_PER_S


# ---------------------------------------------------------------- spans

def gap_span(end_rt: float, period_s: float, offset: float) -> Span:
    end = end_rt - offset
    start = end - period_s
    return Span(KIND_GAP, start - GAP_MARGIN_S, end + GAP_MARGIN_S,
                start, end, offset)


def ref_span(s2_rt: float, offset: float) -> Span:
    start = s2_rt - offset
    return Span(KIND_REF, start, start + REF_S, start, start + REF_S, offset)


def _distance(seconds: float, span: Span) -> Tuple[float, float]:
    """Distance to the focus, then to its middle (keeps the cap even)."""
    outside = max(span.focus_start - seconds, 0.0, seconds - span.focus_end)
    middle = abs(seconds - (span.focus_start + span.focus_end) / 2)
    return outside, middle


def select(lines: Iterator[str], span: Span, cap: int = MAX_LINES
           ) -> Selection:
    """The lines in the span in file order; at most cap of them, the ones
    nearest to the focus. Also the time the whole file covers."""
    chosen: List[Tuple[int, float, str]] = []
    first: Optional[float] = None
    last: Optional[float] = None
    for index, line in enumerate(lines):
        seconds = trace_seconds(line)
        if seconds is None:
            continue
        first = seconds if first is None else first
        last = seconds
        if span.start <= seconds < span.end:
            chosen.append((index, seconds, line.rstrip("\n")))
    capped = len(chosen) > cap
    if capped:
        chosen = sorted(sorted(chosen, key=lambda item: _distance(
            item[1], span))[:cap])
    return Selection(tuple(line for _, _, line in chosen), capped, first,
                     last)


def _seconds_text(seconds: Optional[float]) -> str:
    return "none" if seconds is None else f"{seconds:.6f}"


def _header(span: Span, source: Path, excerpt: Excerpt,
            found: Selection) -> str:
    return (f"# trace_cut={span.kind} source={source.name} "
            f"file_first={_seconds_text(found.file_first)} "
            f"file_last={_seconds_text(found.file_last)} "
            f"trace_from={span.start:.6f} trace_to={span.end:.6f} "
            f"focus_from={span.focus_start:.6f} "
            f"focus_to={span.focus_end:.6f} rt_offset_s={span.offset:.6f} "
            f"lines={excerpt.lines} capped={int(excerpt.capped)}\n")


def write_excerpt(source: Path, out: Path, span: Span,
                  cap: int = MAX_LINES) -> Excerpt:
    """One excerpt file; CutError if no line is in the span."""
    found = select(_lines(source), span, cap)
    if not found.lines:
        raise CutError("no_lines_in_range")
    excerpt = Excerpt(len(found.lines), found.capped)
    try:
        with open(out, "x", encoding="utf-8") as handle:
            handle.write(_header(span, source, excerpt, found))
            handle.write("\n".join(found.lines) + "\n")
    except OSError as exc:
        code = errno.errorcode.get(exc.errno or 0, type(exc).__name__)
        raise CutError(f"write_{out.name}_{code}") from exc
    return excerpt


# -------------------------------------------------------------- one run

def _offset(inputs: CutInputs) -> float:
    marks = (line for line in _lines(
        trace_file(inputs.trace_dir, inputs.run, INSTANCE_WAKE))
        if MARKER in line)
    offset = marker_offset(list(marks))
    if offset is None:
        raise CutError("no_marker")
    return offset


def _gap(inputs: CutInputs, offset: float) -> Span:
    if inputs.window is None:
        raise CutError("no_window")
    path = inputs.run_dir / "producer.log"
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError as exc:
        raise _read_error(path, exc) from exc
    found = longest_period(lines, inputs.window)
    if found is None:
        raise CutError("no_producer_frame")
    return gap_span(found[0], found[1], offset)


def cut_run(inputs: CutInputs, kind: str) -> CutResult:
    """Both excerpts of one kind for one run."""
    offset = _offset(inputs)
    if kind == KIND_GAP:
        span = _gap(inputs, offset)
    elif inputs.s2 is None:
        raise CutError("no_s2")
    else:
        span = ref_span(inputs.s2, offset)
    files: List[Path] = []
    total, capped = 0, False
    for instance in INSTANCES:
        out = inputs.run_dir / EXCERPT_NAME.format(kind=kind,
                                                   instance=instance)
        excerpt = write_excerpt(
            trace_file(inputs.trace_dir, inputs.run, instance), out, span)
        files.append(out)
        total += excerpt.lines
        capped = capped or excerpt.capped
    return CutResult(tuple(files), total, capped)
