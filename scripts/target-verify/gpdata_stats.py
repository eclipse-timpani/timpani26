#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Statistics from one timpani-n trace file (<node>.gpdata, written with -g).

The file has one line per execution segment of a registered task
(timpani-n/src/gpdata_writer.cpp):

    <task> 0 0 <node>-C<cpu> 0 <wakeup> <start> <stop> 0

- <wakeup>, <start>, <stop> are microseconds, rounded up.
- <wakeup> is the time of the sched_waking tracepoint.
- <cpu> is the CPU on which the segment ended.
- A task that is preempted after one wakeup produces several lines with the
  same <wakeup>. Those lines form one activation here.

The report is plain text, one fact per line, so that two runs can be compared
with diff. Percentiles use the nearest-rank method.

Usage:
    gpdata_stats.py <file> [--tt tt_task] [--cbs cbs_task]
                    [--window-us 20000] [--tol-us 50] [--discard-s 0]
                    [--from-us N] [--to-us N]

--from-us and --to-us keep only activations and segments whose wakeup is in
[from, to), on the time scale of the file (epoch microseconds). The lower
bound is the later of --from-us and the end of the --discard-s period.
"""

from __future__ import annotations

import argparse
import math
import sys
from bisect import bisect_right
from dataclasses import dataclass
from itertools import groupby
from typing import Optional, Sequence

EXPECTED_FIELDS = 9
CPU_MARKER = "-C"
US_PER_S = 1_000_000

EXIT_OK = 0
EXIT_USAGE = 2


@dataclass(frozen=True)
class Segment:
    """One line of the trace file."""
    task: str
    cpu: int
    wake: int
    start: int
    stop: int


@dataclass(frozen=True)
class Activation:
    """All segments of one task that share one wakeup."""
    wake: int
    first_start: int
    run_us: int
    segments: int


@dataclass(frozen=True)
class Loaded:
    segments: tuple[Segment, ...]
    total_lines: int
    skipped_lines: int


@dataclass(frozen=True)
class Window:
    """Wakeups kept by the report: lower_us <= wake < upper_us."""
    lower_us: int
    upper_us: Optional[int]  # exclusive; None = no upper bound

    def contains(self, wake: int) -> bool:
        return wake >= self.lower_us and (self.upper_us is None
                                          or wake < self.upper_us)


@dataclass(frozen=True)
class Summary:
    count: int
    minimum: Optional[int]
    maximum: Optional[int]
    mean: Optional[float]
    p50: Optional[int]
    p99: Optional[int]


def parse_line(line: str) -> Optional[Segment]:
    """Return the segment of a line, or None if the line is malformed."""
    fields = line.split()
    if len(fields) != EXPECTED_FIELDS:
        return None

    task, location = fields[0], fields[3]
    marker_at = location.rfind(CPU_MARKER)
    if marker_at < 0:
        return None

    try:
        cpu = int(location[marker_at + len(CPU_MARKER):])
        wake, start, stop = int(fields[5]), int(fields[6]), int(fields[7])
    except ValueError:
        return None

    if cpu < 0 or wake < 0 or start < wake or stop < start:
        return None
    return Segment(task, cpu, wake, start, stop)


def load(path: str) -> Loaded:
    """Read a trace file. Malformed lines are counted, not dropped silently."""
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        lines = handle.readlines()
    parsed = tuple(parse_line(line) for line in lines)
    segments = tuple(segment for segment in parsed if segment is not None)
    return Loaded(segments, len(lines), len(lines) - len(segments))


def activations_of(segments: Sequence[Segment],
                   task: str) -> tuple[Activation, ...]:
    """Group the segments of one task by wakeup time, ordered by wakeup."""
    own = sorted((s for s in segments if s.task == task),
                 key=lambda s: (s.wake, s.start))
    return tuple(_activation(tuple(group))
                 for _, group in groupby(own, key=lambda s: s.wake))


def _activation(group: Sequence[Segment]) -> Activation:
    return Activation(
        wake=group[0].wake,
        first_start=min(s.start for s in group),
        run_us=sum(s.stop - s.start for s in group),
        segments=len(group),
    )


def discard_before(activations: Sequence[Activation], origin_us: int,
                   discard_s: float) -> tuple[Activation, ...]:
    """Drop activations that woke in the first discard_s seconds."""
    limit = origin_us + int(discard_s * US_PER_S)
    return tuple(a for a in activations if a.wake >= limit)


def segments_from(segments: Sequence[Segment], origin_us: int,
                  discard_s: float) -> tuple[Segment, ...]:
    """Drop segments whose wakeup is in the first discard_s seconds."""
    limit = origin_us + int(discard_s * US_PER_S)
    return tuple(s for s in segments if s.wake >= limit)


def window_of(origin_us: int, discard_s: float, from_us: Optional[int],
              to_us: Optional[int]) -> Window:
    """The window: the later of the discard bound and from_us, up to to_us."""
    lower = origin_us + int(discard_s * US_PER_S)
    if from_us is not None:
        lower = max(lower, from_us)
    return Window(lower, to_us)


def activations_in(activations: Sequence[Activation],
                   window: Window) -> tuple[Activation, ...]:
    """Activations whose wakeup is in the window."""
    return tuple(a for a in activations if window.contains(a.wake))


def segments_in(segments: Sequence[Segment],
                window: Window) -> tuple[Segment, ...]:
    """Segments whose wakeup is in the window."""
    return tuple(s for s in segments if window.contains(s.wake))


def cpu_counts(segments: Sequence[Segment]) -> dict[str, dict[int, int]]:
    """Number of segments per task and per CPU."""
    tasks = sorted({s.task for s in segments})
    return {
        task: {
            cpu: sum(1 for s in segments if s.task == task and s.cpu == cpu)
            for cpu in sorted({s.cpu for s in segments if s.task == task})
        }
        for task in tasks
    }


def percentile(values: Sequence[int], percent: float) -> Optional[int]:
    """Nearest-rank percentile; None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    # Multiply first: 7 / 100.0 * 100 is not exactly 7 in floating point.
    rank = max(1, math.ceil(percent * len(ordered) / 100.0))
    return ordered[min(rank, len(ordered)) - 1]


def summarize(values: Sequence[int]) -> Summary:
    if not values:
        return Summary(0, None, None, None, None, None)
    return Summary(
        count=len(values),
        minimum=min(values),
        maximum=max(values),
        mean=sum(values) / len(values),
        p50=percentile(values, 50),
        p99=percentile(values, 99),
    )


def spacings(activations: Sequence[Activation]) -> tuple[int, ...]:
    """Time between consecutive wakeups."""
    wakes = [a.wake for a in activations]
    return tuple(later - earlier for earlier, later in zip(wakes, wakes[1:]))


def count_below(values: Sequence[int], limit: int) -> int:
    return sum(1 for value in values if value < limit)


def chain_delays(source: Sequence[Activation],
                 sink: Sequence[Activation]) -> tuple[int, ...]:
    """For each sink wakeup, the time since the latest source wakeup at or
    before it. A sink wakeup with no earlier source wakeup is skipped."""
    source_wakes = sorted(a.wake for a in source)
    latest = ((wake, bisect_right(source_wakes, wake) - 1)
              for wake in sorted(a.wake for a in sink))
    return tuple(wake - source_wakes[index]
                 for wake, index in latest if index >= 0)


def _number(value: Optional[float]) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.2f}"
    return str(value)


def _summary_text(summary: Summary) -> str:
    return (f"count={summary.count} min={_number(summary.minimum)} "
            f"mean={_number(summary.mean)} p50={_number(summary.p50)} "
            f"p99={_number(summary.p99)} max={_number(summary.maximum)}")


def _spacing_text(values: Sequence[int], limit: int) -> str:
    summary = summarize(values)
    return (f"count={summary.count} min={_number(summary.minimum)} "
            f"max={_number(summary.maximum)} "
            f"below_{limit}={count_below(values, limit)}")


def _task_names(segments: Sequence[Segment]) -> str:
    return ",".join(sorted({s.task for s in segments})) or "(none)"


def _cpu_text(counts: dict[int, int]) -> str:
    if not counts:
        return "(no lines)"
    return " ".join(f"C{cpu}={count}" for cpu, count in sorted(counts.items()))


def build_report(loaded: Loaded, path: str, tt_task: str, cbs_task: str,
                 window_us: int, tol_us: int,
                 discard_s: float, from_us: Optional[int] = None,
                 to_us: Optional[int] = None) -> tuple[str, ...]:
    """The report as lines of text."""
    limit = window_us - tol_us
    origin = min((s.wake for s in loaded.segments), default=0)
    window = window_of(origin, discard_s, from_us, to_us)
    counts = cpu_counts(segments_in(loaded.segments, window))
    per_task = {
        task: activations_in(activations_of(loaded.segments, task), window)
        for task in (tt_task, cbs_task)
    }

    header = (
        f"file={path}",
        f"lines_total={loaded.total_lines}",
        f"lines_skipped={loaded.skipped_lines}",
        f"tasks_in_file={_task_names(loaded.segments)}",
        f"window_us={window_us}",
        f"tol_us={tol_us}",
        f"discard_s={_number(float(discard_s))}",
        f"from_us={_number(from_us)}",
        f"to_us={_number(to_us)}",
        "percentile_method=nearest-rank",
        "unit=us",
    )
    cpus = tuple(f"cpu {task} {_cpu_text(counts.get(task, {}))}"
                 for task in (tt_task, cbs_task))
    body = tuple(
        line
        for task in (tt_task, cbs_task)
        for line in (
            f"activations {task} count={len(per_task[task])} "
            f"split={sum(1 for a in per_task[task] if a.segments > 1)}",
            f"spacing {task} "
            f"{_spacing_text(spacings(per_task[task]), limit)}",
            f"wake_latency {task} " + _summary_text(summarize(
                tuple(a.first_start - a.wake for a in per_task[task]))),
            f"run_time {task} " + _summary_text(summarize(
                tuple(a.run_us for a in per_task[task]))),
        )
    )
    chain = (f"chain {tt_task}->{cbs_task} " + _summary_text(summarize(
        chain_delays(per_task[tt_task], per_task[cbs_task]))),)
    return header + cpus + body + chain


def _parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Statistics from one timpani-n gpdata trace file.")
    parser.add_argument("file", help="path of <node>.gpdata")
    parser.add_argument("--tt", default="tt_task",
                        help="name of the TT task (default: tt_task)")
    parser.add_argument("--cbs", default="cbs_task",
                        help="name of the CBS task (default: cbs_task)")
    parser.add_argument("--window-us", type=int, default=20000,
                        help="CBS window in microseconds (default: 20000)")
    parser.add_argument("--tol-us", type=int, default=50,
                        help="activation tolerance in microseconds "
                             "(default: 50)")
    parser.add_argument("--discard-s", type=float, default=0.0,
                        help="seconds to drop at the start (default: 0)")
    parser.add_argument("--from-us", type=int, default=None,
                        help="keep wakeups at or after this time "
                             "(file scale, microseconds)")
    parser.add_argument("--to-us", type=int, default=None,
                        help="keep wakeups before this time "
                             "(file scale, microseconds)")
    return parser.parse_args(argv)


def _window_error(from_us: Optional[int], to_us: Optional[int]) -> str:
    """The usage error of the window options, or "" if they are valid."""
    if from_us is not None and from_us < 0:
        return "--from-us must not be negative"
    if to_us is not None and to_us < 0:
        return "--to-us must not be negative"
    if from_us is not None and to_us is not None and from_us >= to_us:
        return "--from-us must be below --to-us"
    return ""


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)

    if args.window_us <= 0:
        sys.stderr.write("error: --window-us must be greater than 0\n")
        return EXIT_USAGE
    if args.tol_us < 0 or args.tol_us >= args.window_us:
        sys.stderr.write(
            "error: --tol-us must be at least 0 and below the window\n")
        return EXIT_USAGE
    if not math.isfinite(args.discard_s) or args.discard_s < 0:
        sys.stderr.write(
            "error: --discard-s must be a number that is not negative\n")
        return EXIT_USAGE
    window_error = _window_error(args.from_us, args.to_us)
    if window_error:
        sys.stderr.write(f"error: {window_error}\n")
        return EXIT_USAGE

    try:
        loaded = load(args.file)
    except OSError as error:
        sys.stderr.write(f"error: cannot read {args.file}: {error}\n")
        return EXIT_USAGE

    report = build_report(loaded, args.file, args.tt, args.cbs,
                          args.window_us, args.tol_us, args.discard_s,
                          args.from_us, args.to_us)
    sys.stdout.write("\n".join(report) + "\n")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
