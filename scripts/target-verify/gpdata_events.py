#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Per-event listing of one timpani-n trace file (<node>.gpdata, written with -g).

Mode tt lists TT spacings outside P +- tol (kinds extra, short, long, gap)
and says whether a short one follows or precedes a long one (late release)
or stands alone (with --clock: near a CLOCK_REALTIME step or not).

Mode cbs lists every CBS spacing below P - tol. Each CBS wake C is paired by
time with the latest TT activation that started before C; that TT activation
is clipped at C. Then, exactly in integers,

    cbs_spacing - k*P = d_tt + d_wakelat + d_oncpu + d_offcpu + d_gap

where k is the paired TT spacing in whole periods (round half up). The term
with the most negative value is "dominant". Pairing is by time only: it
names the cause only if each CBS wake comes from the frame of the latest TT
job that had started.

Lost trace events leave no mark (ring buffer full, unnamed tid, write
error). Their visible traces are tt_gap, tt_missing, rows_k_0, rows_k_gt_1.

Output: header, summary (key=value, one per line), then up to --limit rows.
The file path is not printed. Percentiles use the nearest-rank method.

Usage:
    gpdata_events.py FILE --mode tt|cbs [--discard-s 10] [--from-us N]
                     [--to-us N] [--clock CLOCK_FILE] [--limit 200]
                     [--tt tt_task] [--cbs cbs_task] [--period-us 20000]
                     [--tol-us 50]

Exit: 0 result=ok, 1 unreadable or unusable input, 2 usage.
"""

from __future__ import annotations

import argparse
import math
import os
import sys
from bisect import bisect_left, bisect_right
from dataclasses import astuple, dataclass, fields
from itertools import groupby
from typing import Optional, Sequence

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from gpdata_stats import (  # noqa: E402  (path set above)
    EXIT_OK, EXIT_USAGE, US_PER_S, Loaded, Segment, Window, load, percentile,
    window_of)

TOOL_VERSION = 1
EXIT_INVALID = 1
DEFAULT_PERIOD_US = 20_000
DEFAULT_TOL_US = 50
DEFAULT_DISCARD_S = 10.0
DEFAULT_LIMIT = 200
CLOCK_MAX_AGE_US = 2_000_000
OFFSET_WINDOW_US = 1_000_000
OFFSET_STEP_LIMIT_NS = 20_000
NS_PER_US = 1_000
SHARE_DECIMALS = 3
SECONDS_DECIMALS = 6
DISCARD_DECIMALS = 2
MEDIAN_PERCENT = 50
TERM_ORDER = ("tt", "wakelat", "oncpu", "offcpu", "gap")
DOMINANT_NAMES = TERM_ORDER + ("none",)
NA = "n/a"

SAMPLE_PREFIX = "sample "
FREQ_PREFIX = "freq_khz_cpu"
REQUIRED_CLOCK_KEYS = ("t_mono_ns", "realtime_minus_monotonic_ns")

KIND_EXTRA, KIND_SHORT, KIND_LONG, KIND_GAP = "extra", "short", "long", "gap"
TT_KINDS = (KIND_EXTRA, KIND_SHORT, KIND_LONG, KIND_GAP)
PAIR_LONG_SHORT, PAIR_SHORT_LONG, PAIR_NONE = (
    "long_short", "short_long", "none")

TT_SUMMARY_KEYS = (
    "tt_activations", "tt_spacings", "tt_split", "tt_extra", "tt_short",
    "tt_long", "tt_gap", "tt_pairs_long_short", "tt_pairs_short_long",
    "tt_short_unpaired", "tt_expected", "tt_missing", "short_interval_s_min",
    "short_interval_s_p50", "short_interval_s_max", "offset_step_near_short",
    "offset_step_unknown_short", "tt_short_unpaired_offset_step",
    "rows_total", "rows_printed", "rows_omitted")
CBS_SUMMARY_KEYS = (
    ("cbs_activations", "cbs_spacings", "cbs_short", "cbs_short_paired",
     "cbs_short_unpaired", "rows_k_0", "rows_k_1", "rows_k_gt_1")
    + tuple(f"dominant_{name}" for name in DOMINANT_NAMES)
    + tuple(f"dominant_{name}_share" for name in DOMINANT_NAMES)
    + ("tt_split_share", "oncpu_rows_with_freq_change", "rows_total",
       "rows_printed", "rows_omitted"))


@dataclass(frozen=True)
class Act:
    """One activation: the segments of one task that share one wake."""
    task: str
    wake: int
    segments: tuple[Segment, ...]  # sorted by (start, stop), at least one


@dataclass(frozen=True)
class Part:
    """A TT activation clipped at a cut time C."""
    wake: int
    wakelat: int
    oncpu: int
    offcpu: int
    gap: int
    segs: int
    first_seg: int
    cpu: int


@dataclass(frozen=True)
class Terms:
    """Decomposition of one short CBS spacing."""
    tt_spacing: int
    k: int
    residual: int
    d_tt: int
    d_wakelat: int
    d_oncpu: int
    d_offcpu: int
    d_gap: int


@dataclass(frozen=True)
class ClockSample:
    t_us: int
    offset_ns: int
    freq_khz: tuple[tuple[int, Optional[int]], ...]  # (cpu, kHz), by cpu
    temp_mc: Optional[int]


@dataclass(frozen=True)
class Clock:
    samples: tuple[ClockSample, ...]  # sorted by t_us
    lines_skipped: int


@dataclass(frozen=True)
class TtRow:
    t_rel_s: str
    kind: str
    pair: str
    spacing_us: int
    prev_us: Optional[int]
    next_us: Optional[int]
    wakelat_us: int
    run_us: int
    offcpu_us: int
    segs: int
    cpu: int
    freq_khz: Optional[int]
    temp_mc: Optional[int]
    offset_step_ns: Optional[int]


@dataclass(frozen=True)
class CbsRow:
    t_rel_s: str
    cbs_spacing_us: int
    tt_spacing_us: Optional[int]
    k: Optional[int]
    residual_us: Optional[int]
    d_tt_us: Optional[int]
    d_wakelat_us: Optional[int]
    d_oncpu_us: Optional[int]
    d_offcpu_us: Optional[int]
    d_gap_us: Optional[int]
    dominant: str
    tt_segs: Optional[int]
    tt_first_seg_us: Optional[int]
    tt_cpu: Optional[int]
    gap_us: Optional[int]
    cbs_wakelat_us: int
    cbs_run_us: int
    cbs_cpus: str
    freq_khz: Optional[int]


@dataclass(frozen=True)
class CbsEntry:
    """A CBS row plus the two facts the summary needs but does not print."""
    row: CbsRow
    tt_split: bool                 # TT j or j' has >= 2 clipped segments
    freq_change: Optional[bool]    # tt_cpu kHz differs at W_t(j') and W_t(j)


@dataclass(frozen=True)
class Config:
    mode: str
    tt: str
    cbs: str
    discard_s: float
    from_us: Optional[int]
    to_us: Optional[int]
    limit: int
    period: int
    tol: int
    clock_given: bool


# ------------------------------------------------------------ activations

def acts_of(segments: Sequence[Segment], task: str) -> tuple[Act, ...]:
    """Group the segments of one task by wake, ordered by wake."""
    own = sorted((s for s in segments if s.task == task),
                 key=lambda s: (s.wake, s.start, s.stop))
    return tuple(Act(task, wake, tuple(group))
                 for wake, group in groupby(own, key=lambda s: s.wake))


def first_start(act: Act) -> int:
    return act.segments[0].start


def run_of(act: Act) -> int:
    return sum(s.stop - s.start for s in act.segments)


def end_of(act: Act) -> int:
    return act.segments[-1].stop


def offcpu_of(act: Act) -> int:
    return (end_of(act) - first_start(act)) - run_of(act)


def wakelat_of(act: Act) -> int:
    return first_start(act) - act.wake


def is_overlapping(act: Act) -> bool:
    """True if a segment starts before the previous one stopped."""
    pairs = zip(act.segments, act.segments[1:])
    return any(later.start < earlier.stop for earlier, later in pairs)


def in_window(acts: Sequence[Act], window: Window) -> tuple[Act, ...]:
    return tuple(a for a in acts if window.contains(a.wake))


def spacings_of(acts: Sequence[Act]) -> tuple[int, ...]:
    return tuple(b.wake - a.wake for a, b in zip(acts, acts[1:]))


def round_periods(value: int, period: int) -> int:
    """value / period rounded half up, in integers."""
    return (value + period // 2) // period


def seconds_text(value_us: int) -> str:
    """Microseconds as seconds with 6 decimals, exact for integers."""
    sign = "-" if value_us < 0 else ""
    whole, frac = divmod(abs(value_us), US_PER_S)
    return f"{sign}{whole}.{frac:0{SECONDS_DECIMALS}d}"


# ---------------------------------------------------------------- clock

def _clock_int(value: str, optional: bool) -> tuple[bool, Optional[int]]:
    """(valid, value) of one clock token value; n/a only if optional."""
    if optional and value == NA:
        return True, None
    try:
        return True, int(value)
    except ValueError:
        return False, None


def _clock_tokens(line: str) -> Optional[dict[str, str]]:
    tokens = line.split()[1:]
    if any("=" not in token for token in tokens):
        return None
    pairs = tuple(token.split("=", 1) for token in tokens)
    found = {key: value for key, value in pairs}
    if len(found) != len(pairs):
        return None
    return found


def _freq_of(key: str, value: str) -> Optional[tuple[int, Optional[int]]]:
    ok_cpu, cpu = _clock_int(key[len(FREQ_PREFIX):], False)
    ok_khz, khz = _clock_int(value, True)
    if not (ok_cpu and ok_khz) or cpu is None or cpu < 0:
        return None
    return cpu, khz


def parse_sample(line: str) -> Optional[ClockSample]:
    """The sample of one 'sample ...' line, or None if it is malformed."""
    found = _clock_tokens(line)
    if found is None or any(k not in found for k in REQUIRED_CLOCK_KEYS):
        return None
    ok_mono, mono = _clock_int(found["t_mono_ns"], False)
    ok_off, offset = _clock_int(found["realtime_minus_monotonic_ns"], False)
    ok_temp, temp = _clock_int(found.get("temp_mc", NA), True)
    freqs = tuple(_freq_of(key, value) for key, value in found.items()
                  if key.startswith(FREQ_PREFIX))
    if not (ok_mono and ok_off and ok_temp) or None in freqs:
        return None
    if mono is None or offset is None:
        return None
    return ClockSample((mono + offset) // NS_PER_US, offset,
                       tuple(sorted(f for f in freqs if f is not None)),
                       temp)


def load_clock(path: str) -> Clock:
    """Read a clock_sampler.py output file. Raises OSError."""
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        lines = tuple(line for line in handle
                      if line.startswith(SAMPLE_PREFIX))
    parsed = tuple(parse_sample(line) for line in lines)
    samples = tuple(sorted((s for s in parsed if s is not None),
                           key=lambda s: s.t_us))
    return Clock(samples, len(lines) - len(samples))


def sample_at(clock: Optional[Clock],
              t_us: int) -> Optional[ClockSample]:
    """The latest sample at or before t_us, if not older than 2 s."""
    if clock is None:
        return None
    index = bisect_right(tuple(s.t_us for s in clock.samples), t_us) - 1
    if index < 0 or t_us - clock.samples[index].t_us > CLOCK_MAX_AGE_US:
        return None
    return clock.samples[index]


def freq_at(clock: Optional[Clock], t_us: int, cpu: Optional[int]
            ) -> Optional[int]:
    sample = sample_at(clock, t_us)
    if sample is None or cpu is None:
        return None
    return dict(sample.freq_khz).get(cpu)


def offset_step(clock: Optional[Clock], t_us: int) -> Optional[int]:
    """Largest offset change between consecutive samples near t_us."""
    if clock is None:
        return None
    low, high = t_us - OFFSET_WINDOW_US, t_us + OFFSET_WINDOW_US
    before = tuple(s for s in clock.samples if s.t_us < low)[-1:]
    near = before + tuple(s for s in clock.samples if low <= s.t_us <= high)
    steps = tuple(abs(b.offset_ns - a.offset_ns)
                  for a, b in zip(near, near[1:]))
    return max(steps) if steps else None


# --------------------------------------------------------------- mode tt

def kind_of(spacing: int, period: int, tol: int) -> Optional[str]:
    """Kind of one TT spacing; None for a normal one."""
    if spacing < period // 2:
        return KIND_EXTRA
    if spacing < period - tol:
        return KIND_SHORT
    if spacing <= period + tol:
        return None
    if spacing < period + period // 2:
        return KIND_LONG
    return KIND_GAP


def pair_of(kinds: tuple[Optional[str], ...], index: int) -> str:
    """Pair class of the spacing at index; n/a if it is not short."""
    if kinds[index] != KIND_SHORT:
        return NA
    if index > 0 and kinds[index - 1] == KIND_LONG:
        return PAIR_LONG_SHORT
    if index + 1 < len(kinds) and kinds[index + 1] == KIND_LONG:
        return PAIR_SHORT_LONG
    return PAIR_NONE


def _neighbour(values: tuple[int, ...], index: int) -> Optional[int]:
    return values[index] if 0 <= index < len(values) else None


def _tt_row(acts: Sequence[Act], spaced: tuple[int, ...],
            kinds: tuple[Optional[str], ...], index: int, origin: int,
            clock: Optional[Clock]) -> TtRow:
    act = acts[index + 1]
    sample = sample_at(clock, act.wake)
    return TtRow(
        t_rel_s=seconds_text(act.wake - origin),
        kind=str(kinds[index]),
        pair=pair_of(kinds, index),
        spacing_us=spaced[index],
        prev_us=_neighbour(spaced, index - 1),
        next_us=_neighbour(spaced, index + 1),
        wakelat_us=wakelat_of(act),
        run_us=run_of(act),
        offcpu_us=offcpu_of(act),
        segs=len(act.segments),
        cpu=act.segments[0].cpu,
        freq_khz=freq_at(clock, act.wake, act.segments[0].cpu),
        temp_mc=None if sample is None else sample.temp_mc,
        offset_step_ns=offset_step(clock, act.wake))


def tt_rows(acts: Sequence[Act], period: int, tol: int, origin: int,
            clock: Optional[Clock]) -> tuple[TtRow, ...]:
    spaced = spacings_of(acts)
    kinds = tuple(kind_of(s, period, tol) for s in spaced)
    return tuple(_tt_row(acts, spaced, kinds, i, origin, clock)
                 for i, kind in enumerate(kinds) if kind is not None)


def _short_intervals(acts: Sequence[Act], period: int,
                     tol: int) -> tuple[str, str, str]:
    spaced = spacings_of(acts)
    wakes = tuple(acts[i + 1].wake for i, s in enumerate(spaced)
                  if kind_of(s, period, tol) == KIND_SHORT)
    gaps = tuple(b - a for a, b in zip(wakes, wakes[1:]))
    if not gaps:
        return NA, NA, NA
    median = percentile(gaps, MEDIAN_PERCENT)
    assert median is not None  # gaps is not empty
    return (seconds_text(min(gaps)), seconds_text(median),
            seconds_text(max(gaps)))


def _offset_counts(rows: Sequence[TtRow],
                   clock_given: bool) -> tuple[str, str, str]:
    if not clock_given:
        return NA, NA, NA
    shorts = tuple(r for r in rows if r.kind == KIND_SHORT)
    near = tuple(r for r in shorts if r.offset_step_ns is not None
                 and r.offset_step_ns > OFFSET_STEP_LIMIT_NS)
    unknown = sum(1 for r in shorts if r.offset_step_ns is None)
    unpaired = sum(1 for r in near if r.pair == PAIR_NONE)
    return str(len(near)), str(unknown), str(unpaired)


def tt_summary(acts: Sequence[Act], rows: Sequence[TtRow], period: int,
               tol: int, clock_given: bool) -> tuple[tuple[str, str], ...]:
    """Summary pairs of mode tt, without the rows_* keys."""
    count = {kind: sum(1 for r in rows if r.kind == kind)
             for kind in TT_KINDS}
    pairs = {p: sum(1 for r in rows if r.pair == p)
             for p in (PAIR_LONG_SHORT, PAIR_SHORT_LONG, PAIR_NONE)}
    missing = sum(round_periods(r.spacing_us, period) - 1
                  for r in rows if r.kind == KIND_GAP)
    expected = (str(round_periods(acts[-1].wake - acts[0].wake, period) + 1)
                if acts else NA)
    values = (
        len(acts), max(len(acts) - 1, 0),
        sum(1 for a in acts if len(a.segments) > 1),
        count[KIND_EXTRA], count[KIND_SHORT], count[KIND_LONG],
        count[KIND_GAP], pairs[PAIR_LONG_SHORT], pairs[PAIR_SHORT_LONG],
        pairs[PAIR_NONE], expected, missing,
        *_short_intervals(acts, period, tol),
        *_offset_counts(rows, clock_given))
    return tuple(zip(TT_SUMMARY_KEYS, (str(v) for v in values)))


# -------------------------------------------------------------- mode cbs

def pair_index(tt_starts: tuple[int, ...], cut: int) -> Optional[int]:
    """Index of the latest TT first_start below cut, or None."""
    index = bisect_left(tt_starts, cut) - 1
    return index if index >= 0 else None


def clip(act: Act, cut: int) -> Part:
    """The TT activation up to the cut time (section 4.5.3)."""
    kept = tuple(s for s in act.segments if s.start < cut)
    if not kept:
        raise ValueError("no segment of the activation starts before the cut")
    stops = tuple(min(s.stop, cut) for s in kept)
    oncpu = sum(stop - s.start for s, stop in zip(kept, stops))
    begin = kept[0].start
    return Part(wake=act.wake, wakelat=begin - act.wake, oncpu=oncpu,
                offcpu=(stops[-1] - begin) - oncpu, gap=cut - stops[-1],
                segs=len(kept), first_seg=stops[0] - begin, cpu=kept[0].cpu)


def decompose(prev: Part, cur: Part, cbs_spacing: int, period: int) -> Terms:
    tt_spacing = cur.wake - prev.wake
    k = round_periods(tt_spacing, period)
    return Terms(tt_spacing=tt_spacing, k=k,
                 residual=cbs_spacing - k * period,
                 d_tt=tt_spacing - k * period,
                 d_wakelat=cur.wakelat - prev.wakelat,
                 d_oncpu=cur.oncpu - prev.oncpu,
                 d_offcpu=cur.offcpu - prev.offcpu,
                 d_gap=cur.gap - prev.gap)


def dominant_of(terms: Terms) -> str:
    """The most negative term (first in TERM_ORDER on ties), or none."""
    values = (terms.d_tt, terms.d_wakelat, terms.d_oncpu, terms.d_offcpu,
              terms.d_gap)
    smallest = min(values)
    if smallest >= 0:
        return "none"
    return TERM_ORDER[values.index(smallest)]


def _cbs_row(prev_c: Act, cur_c: Act, parts: tuple[Optional[Part], ...],
             period: int, origin: int, clock: Optional[Clock]) -> CbsRow:
    prev, cur = parts
    spacing = cur_c.wake - prev_c.wake
    terms = (decompose(prev, cur, spacing, period)
             if prev is not None and cur is not None else None)
    decomposed = (astuple(terms) if terms is not None else (None,) * 8)
    return CbsRow(
        t_rel_s=seconds_text(cur_c.wake - origin), cbs_spacing_us=spacing,
        tt_spacing_us=decomposed[0], k=decomposed[1],
        residual_us=decomposed[2], d_tt_us=decomposed[3],
        d_wakelat_us=decomposed[4], d_oncpu_us=decomposed[5],
        d_offcpu_us=decomposed[6], d_gap_us=decomposed[7],
        dominant=dominant_of(terms) if terms is not None else NA,
        tt_segs=None if cur is None else cur.segs,
        tt_first_seg_us=None if cur is None else cur.first_seg,
        tt_cpu=None if cur is None else cur.cpu,
        gap_us=None if cur is None else cur.gap,
        cbs_wakelat_us=wakelat_of(cur_c), cbs_run_us=run_of(cur_c),
        cbs_cpus=",".join(str(c) for c in sorted({s.cpu
                                                  for s in cur_c.segments})),
        freq_khz=None if cur is None else freq_at(clock, cur_c.wake, cur.cpu))


def _freq_change(parts: tuple[Optional[Part], ...],
                 clock: Optional[Clock]) -> Optional[bool]:
    prev, cur = parts
    if clock is None or prev is None or cur is None:
        return None
    before = freq_at(clock, prev.wake, cur.cpu)
    after = freq_at(clock, cur.wake, cur.cpu)
    return before is not None and after is not None and before != after


def cbs_rows(cbs_acts: Sequence[Act], tt_acts_all: Sequence[Act],
             period: int, tol: int, origin: int,
             clock: Optional[Clock]) -> tuple[CbsEntry, ...]:
    """One entry per CBS spacing below period - tol, ordered by wake."""
    by_start = tuple(sorted(tt_acts_all, key=lambda a: (first_start(a),
                                                        a.wake)))
    starts = tuple(first_start(a) for a in by_start)

    def part_for(c: Act) -> Optional[Part]:
        index = pair_index(starts, c.wake)
        return None if index is None else clip(by_start[index], c.wake)

    def entry(prev_c: Act, cur_c: Act) -> CbsEntry:
        parts = (part_for(prev_c), part_for(cur_c))
        return CbsEntry(_cbs_row(prev_c, cur_c, parts, period, origin, clock),
                        any(p is not None and p.segs >= 2 for p in parts),
                        _freq_change(parts, clock))

    return tuple(entry(a, b) for a, b in zip(cbs_acts, cbs_acts[1:])
                 if b.wake - a.wake < period - tol)


def _share(count: int, total: int) -> str:
    return f"{count / total:.{SHARE_DECIMALS}f}" if total else NA


def cbs_summary(entries: Sequence[CbsEntry], cbs_acts: Sequence[Act],
                clock_given: bool) -> tuple[tuple[str, str], ...]:
    """Summary pairs of mode cbs, without the rows_* keys."""
    paired = tuple(e for e in entries if e.row.k is not None)
    ks = tuple(e.row.k for e in paired if e.row.k is not None)
    dominant = tuple(sum(1 for e in paired if e.row.dominant == name)
                     for name in DOMINANT_NAMES)
    changed = sum(1 for e in paired
                  if e.row.dominant == "oncpu" and e.freq_change)
    values = (
        (len(cbs_acts), max(len(cbs_acts) - 1, 0), len(entries), len(paired),
         len(entries) - len(paired), ks.count(0), ks.count(1),
         sum(1 for k in ks if k > 1))
        + dominant
        + tuple(_share(n, len(paired)) for n in dominant)
        + (_share(sum(1 for e in paired if e.tt_split), len(paired)),
           changed if clock_given else NA))
    return tuple(zip(CBS_SUMMARY_KEYS, (str(v) for v in values)))


# ---------------------------------------------------------------- report

def format_value(value: object) -> str:
    return NA if value is None else str(value)


def format_row(row: object) -> str:
    return "row " + " ".join(f"{f.name}={format_value(getattr(row, f.name))}"
                             for f in fields(row))


def last_line_complete(path: str) -> bool:
    """True if the file is empty or ends with a newline. Raises OSError."""
    with open(path, "rb") as handle:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            return True
        handle.seek(-1, os.SEEK_END)
        return handle.read(1) == b"\n"


def result_of(loaded: Loaded, mode: str, tt: str, cbs: str,
              clock: Optional[Clock]) -> str:
    tasks = {s.task for s in loaded.segments}
    if loaded.total_lines == 0:
        return "empty"
    if not loaded.segments:
        return "no_valid_lines"
    if tt not in tasks or (mode == "cbs" and cbs not in tasks):
        return "task_not_found"
    if clock is not None and not clock.samples:
        return "clock_unusable"
    return "ok"


def _header(loaded: Loaded, complete: bool, config: Config,
            clock: Optional[Clock], result: str) -> tuple[str, ...]:
    origin = min((s.wake for s in loaded.segments), default=None)
    window = (None if origin is None else
              window_of(origin, config.discard_s, config.from_us,
                        config.to_us))
    listed = (config.tt,) if config.mode == "tt" else (config.tt, config.cbs)
    overlapping = sum(1 for task in listed
                      for a in acts_of(loaded.segments, task)
                      if is_overlapping(a))
    pairs = (
        ("tool", "gpdata_events"), ("version", TOOL_VERSION),
        ("mode", config.mode), ("tt_task", config.tt),
        ("cbs_task", config.cbs), ("period_us", config.period),
        ("tol_us", config.tol),
        ("discard_s", f"{config.discard_s:.{DISCARD_DECIMALS}f}"),
        ("from_us", config.from_us), ("to_us", config.to_us),
        ("clock", "given" if config.clock_given else "none"),
        ("limit", config.limit), ("percentile_method", "nearest-rank"),
        ("unit", "us"), ("lines_total", loaded.total_lines),
        ("lines_skipped", loaded.skipped_lines),
        ("last_line_complete", int(complete)),
        ("tasks_in_file",
         ",".join(sorted({s.task for s in loaded.segments})) or "(none)"),
        ("origin_us", origin),
        ("window_lower_us", None if window is None else window.lower_us),
        ("window_upper_us", None if window is None else window.upper_us),
        ("activations_overlapping", overlapping),
        ("clock_samples", None if clock is None else len(clock.samples)),
        ("clock_lines_skipped", None if clock is None
         else clock.lines_skipped),
        ("result", result))
    return tuple(f"{key}={format_value(value)}" for key, value in pairs)


def _body(loaded: Loaded, config: Config, clock: Optional[Clock]
          ) -> tuple[tuple[tuple[str, str], ...], tuple[object, ...]]:
    """Summary pairs (without rows_*) and all rows of a valid file."""
    origin = min(s.wake for s in loaded.segments)
    window = window_of(origin, config.discard_s, config.from_us, config.to_us)
    usable = clock if clock is not None and clock.samples else None
    tt_all = acts_of(loaded.segments, config.tt)
    if config.mode == "tt":
        acts = in_window(tt_all, window)
        found = tt_rows(acts, config.period, config.tol, origin, usable)
        return (tt_summary(acts, found, config.period, config.tol,
                           usable is not None), found)
    cbs_acts = in_window(acts_of(loaded.segments, config.cbs), window)
    entries = cbs_rows(cbs_acts, tt_all, config.period, config.tol, origin,
                       usable)
    return (cbs_summary(entries, cbs_acts, usable is not None),
            tuple(e.row for e in entries))


def build_report(loaded: Loaded, complete: bool, config: Config,
                 clock: Optional[Clock]) -> tuple[tuple[str, ...], str]:
    """The report lines and the result word."""
    result = result_of(loaded, config.mode, config.tt, config.cbs, clock)
    header = _header(loaded, complete, config, clock, result)
    keys = TT_SUMMARY_KEYS if config.mode == "tt" else CBS_SUMMARY_KEYS
    if result not in ("ok", "clock_unusable"):
        return header + tuple(f"{key}={NA}" for key in keys), result
    summary, found = _body(loaded, config, clock)
    printed = found[:config.limit]
    counts = (("rows_total", len(found)), ("rows_printed", len(printed)),
              ("rows_omitted", len(found) - len(printed)))
    lines = (tuple(f"{k}={v}" for k, v in summary)
             + tuple(f"{k}={v}" for k, v in counts))
    return header + lines + tuple(format_row(r) for r in printed), result


# ------------------------------------------------------------------- CLI

def _parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Per-event listing of one timpani-n gpdata trace file.")
    parser.add_argument("file", help="path of <node>.gpdata")
    parser.add_argument("--mode", required=True, choices=("tt", "cbs"))
    parser.add_argument("--discard-s", type=float, default=DEFAULT_DISCARD_S,
                        help="seconds after the origin that are dropped")
    parser.add_argument("--from-us", type=int, default=None,
                        help="keep wakes at or after this time (file scale)")
    parser.add_argument("--to-us", type=int, default=None,
                        help="keep wakes before this time (file scale)")
    parser.add_argument("--clock", default=None,
                        help="output file of clock_sampler.py")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT,
                        help="maximum number of rows printed")
    parser.add_argument("--tt", default="tt_task", help="TT task name")
    parser.add_argument("--cbs", default="cbs_task", help="CBS task name")
    parser.add_argument("--period-us", type=int, default=DEFAULT_PERIOD_US)
    parser.add_argument("--tol-us", type=int, default=DEFAULT_TOL_US)
    return parser.parse_args(argv)


def _validate(args: argparse.Namespace) -> str:
    """The usage error, or "" if the options are valid."""
    checks = (
        (not math.isfinite(args.discard_s) or args.discard_s < 0,
         "--discard-s must be a number that is not negative"),
        (args.from_us is not None and args.from_us < 0,
         "--from-us must not be negative"),
        (args.to_us is not None and args.to_us < 0,
         "--to-us must not be negative"),
        (args.from_us is not None and args.to_us is not None
         and args.from_us >= args.to_us, "--from-us must be below --to-us"),
        (args.limit < 0, "--limit must not be negative"),
        (args.period_us <= 0, "--period-us must be greater than 0"),
        (args.tol_us < 0 or args.tol_us >= args.period_us,
         "--tol-us must be at least 0 and below --period-us"),
        (args.mode == "cbs" and args.tt == args.cbs,
         "--tt and --cbs must differ in mode cbs"),
    )
    return next((message for failed, message in checks if failed), "")


def _read_inputs(args: argparse.Namespace
                 ) -> tuple[Loaded, bool, Optional[Clock]]:
    """Read the gpdata and clock files; raises OSError with a label."""
    try:
        loaded = load(args.file)
        complete = last_line_complete(args.file)
    except OSError as error:
        raise OSError(f"cannot read the gpdata file: "
                      f"{error.strerror or error}") from error
    try:
        clock = None if args.clock is None else load_clock(args.clock)
    except OSError as error:
        raise OSError(f"cannot read the clock file: "
                      f"{error.strerror or error}") from error
    return loaded, complete, clock


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    usage_error = _validate(args)
    if usage_error:
        sys.stderr.write(f"error: {usage_error}\n")
        return EXIT_USAGE
    try:
        loaded, complete, clock = _read_inputs(args)
    except OSError as error:
        sys.stderr.write(f"error: {error}\n")
        return EXIT_INVALID
    config = Config(args.mode, args.tt, args.cbs, args.discard_s,
                    args.from_us, args.to_us, args.limit, args.period_us,
                    args.tol_us, args.clock is not None)
    report, result = build_report(loaded, complete, config, clock)
    sys.stdout.write("\n".join(report) + "\n")
    return EXIT_OK if result == "ok" else EXIT_INVALID


if __name__ == "__main__":
    sys.exit(main())
