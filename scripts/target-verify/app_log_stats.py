#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Facts from the stamped logs of the two example applications.

Inputs are the logs that the case runner writes for the TT producer
(mock_radar_producer) and the CBS consumer (fcw_consumer). Every line is
"<unix seconds with 6 decimals> <original line>". The tool reads the frame
lines that the applications print:

    examples/someip/radar_based_fcw/mock_radar_producer.cpp:204-214
        "[radar] frame <seq> | <dist> m | PUBLISH|- | period .. ms |
         jitter .. ms | cpu .. ms | resp .. ms [| JITTER][| OVER_WCET]
         [| DEADLINE_MISS]"
    examples/someip/radar_based_fcw/fcw_consumer.cpp:118-127
        "[fcw] frame <seq> | <dist> m | ALERT|SAFE | wait .. ms |
         cpu .. ms | resp .. ms [| INJECTED][| OVER_BUDGET][| DEADLINE_MISS]"

It prints per-frame values of a time window and, over the whole logs, the
checks by frame identity (duplicates, order, skipped frames, backlog). It
judges nothing. Output: key=value lines; "n/a" where a value cannot be
computed. Exit 0 report, 1 unreadable input, 2 usage.

Usage:
    app_log_stats.py --producer producer.log [--consumer consumer.log]
                     --from-unix T0 --to-unix T1
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass
from typing import Callable, FrozenSet, List, Optional, Sequence, Tuple

from gpdata_stats import percentile

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2

NA = "n/a"
TOOL_NAME = "app_log_stats"
TOOL_VERSION = "1"
NO_CONSUMER = "none"

STAMP_RE = re.compile(r"^(\d+)\.(\d{6})(?: (.*))?$")
UNIX_ARG_RE = re.compile(r"^(\d+)(?:\.(\d{1,6}))?$")
PRODUCER_RE = re.compile(
    r"\[radar\] frame +(?P<seq>\d+) \| +(?P<dist>-?\d+\.\d{2}) m"
    r" \| (?P<pub>PUBLISH|-      ) \| period +(?P<period>-?\d+\.\d{2}) ms"
    r" \| jitter +(?P<jitter>[+-]\d+\.\d{2}) ms \| cpu +(?P<cpu>\d+\.\d{2}) ms"
    r" \| resp +(?P<resp>\d+\.\d{2}) ms"
    r"(?P<f1> \| JITTER)?(?P<f2> \| OVER_WCET)?(?P<f3> \| DEADLINE_MISS)?")
CONSUMER_RE = re.compile(
    r"\[fcw\] frame +(?P<seq>\d+) \| +(?P<dist>-?\d+\.\d{2}) m"
    r" \| (?P<alarm>ALERT|SAFE ) \| wait +(?P<wait>\d+\.\d{2}) ms"
    r" \| cpu +(?P<cpu>\d+\.\d{2}) ms \| resp +(?P<resp>\d+\.\d{2}) ms"
    r"(?P<f1> \| INJECTED)?(?P<f2> \| OVER_BUDGET)?(?P<f3> \| DEADLINE_MISS)?")
PRODUCER_PREFIX = "[radar] frame "
CONSUMER_PREFIX = "[fcw] frame "
PUBLISH = "PUBLISH"
PRODUCER_FLAGS = ("JITTER", "OVER_WCET", "DEADLINE_MISS")
CONSUMER_FLAGS = ("INJECTED", "OVER_BUDGET", "DEADLINE_MISS")
FLAG_GROUPS = ("f1", "f2", "f3")

# A period strictly below 19.95 ms (printed resolution 0.01 ms).
PERIOD_SHORT_LIMIT_CENTI_MS = 1995
PERCENTS = (50, 99)
US_PER_S = 1_000_000
US_PER_MS = 1000
CENTI_PER_MS = 100
MS_PER_S = 1000
UNIX_DECIMALS = 6

Pairs = Tuple[Tuple[str, str], ...]


@dataclass(frozen=True)
class Stamped:
    t_us: int
    text: str


@dataclass(frozen=True)
class Window:
    from_us: int
    to_us: int


@dataclass(frozen=True)
class ProducerFrame:
    t_us: int
    line_no: int
    seq: int
    published: bool
    period_c: int
    jitter_c: int
    cpu_c: int
    resp_c: int
    flags: FrozenSet[str]


@dataclass(frozen=True)
class ConsumerFrame:
    t_us: int
    line_no: int
    seq: int
    wait_c: int
    cpu_c: int
    resp_c: int
    flags: FrozenSet[str]


@dataclass(frozen=True)
class LogScan:
    lines_total: int
    unstamped: int
    malformed: int
    stamp_backwards: int
    frames: tuple  # of ProducerFrame or ConsumerFrame, file order


# Parsing and formatting ---------------------------------------------------

def split_stamp(line: str) -> Optional[Stamped]:
    """The runner's stamp and the original text, or None if unstamped."""
    match = STAMP_RE.match(line)
    if not match:
        return None
    t_us = int(match.group(1)) * US_PER_S + int(match.group(2))
    return Stamped(t_us, match.group(3) or "")


def parse_centi(text: str) -> int:
    """A value printed with 2 decimals ("-0.10") in hundredths (-10)."""
    sign = -1 if text.startswith("-") else 1
    whole, fraction = text.lstrip("+-").split(".")
    return sign * (int(whole) * CENTI_PER_MS + int(fraction))


def _fixed(value: int, unit: int, decimals: int) -> str:
    sign = "-" if value < 0 else ""
    whole, fraction = divmod(abs(value), unit)
    return f"{sign}{whole}.{fraction:0{decimals}d}"


def format_centi(value: int) -> str:
    return _fixed(value, CENTI_PER_MS, 2)


def format_us_as_ms(value: int) -> str:
    return _fixed(value, US_PER_MS, 3)


def format_unix(t_us: int) -> str:
    return _fixed(t_us, US_PER_S, UNIX_DECIMALS)


def format_seconds_3(us: int) -> str:
    """Microseconds as seconds with 3 decimals, rounded half up."""
    sign = -1 if us < 0 else 1
    ms = (abs(us) + US_PER_MS // 2) // US_PER_MS
    return _fixed(sign * ms, MS_PER_S, 3)


def parse_unix_arg(text: str) -> int:
    """argparse type: unix seconds with at most 6 decimals, in microseconds."""
    match = UNIX_ARG_RE.match(text)
    if not match:
        raise argparse.ArgumentTypeError(
            f"not unix seconds with at most 6 decimals: {text!r}")
    fraction = (match.group(2) or "").ljust(UNIX_DECIMALS, "0")
    return int(match.group(1)) * US_PER_S + int(fraction)


def _flags(match: "re.Match[str]", names: Sequence[str]) -> FrozenSet[str]:
    return frozenset(name for group, name in zip(FLAG_GROUPS, names)
                     if match.group(group))


def parse_producer(text: str, t_us: int,
                   line_no: int) -> Optional[ProducerFrame]:
    match = PRODUCER_RE.fullmatch(text)
    if not match:
        return None
    return ProducerFrame(
        t_us=t_us, line_no=line_no, seq=int(match.group("seq")),
        published=match.group("pub") == PUBLISH,
        period_c=parse_centi(match.group("period")),
        jitter_c=parse_centi(match.group("jitter")),
        cpu_c=parse_centi(match.group("cpu")),
        resp_c=parse_centi(match.group("resp")),
        flags=_flags(match, PRODUCER_FLAGS))


def parse_consumer(text: str, t_us: int,
                   line_no: int) -> Optional[ConsumerFrame]:
    match = CONSUMER_RE.fullmatch(text)
    if not match:
        return None
    return ConsumerFrame(
        t_us=t_us, line_no=line_no, seq=int(match.group("seq")),
        wait_c=parse_centi(match.group("wait")),
        cpu_c=parse_centi(match.group("cpu")),
        resp_c=parse_centi(match.group("resp")),
        flags=_flags(match, CONSUMER_FLAGS))


Parser = Callable[[str, int, int], object]


def scan_log(lines: Sequence[str], prefix: str, parser: Parser) -> LogScan:
    """Classify every line: unstamped, frame, malformed frame, or other."""
    unstamped = malformed = backwards = 0
    previous_t: Optional[int] = None
    frames: List[object] = []
    for line_no, line in enumerate(lines, start=1):
        stamped = split_stamp(line)
        if stamped is None:
            unstamped += 1
            continue
        if previous_t is not None and stamped.t_us < previous_t:
            backwards += 1
        previous_t = stamped.t_us
        frame = parser(stamped.text, stamped.t_us, line_no)
        if frame is not None:
            frames.append(frame)
        elif prefix in stamped.text:
            malformed += 1
    return LogScan(len(lines), unstamped, malformed, backwards, tuple(frames))


# Keys ---------------------------------------------------------------------

def in_window(t_us: int, window: Window) -> bool:
    return window.from_us <= t_us < window.to_us


def distribution(name: str, values: Sequence[int],
                 fmt: Callable[[int], str]) -> Pairs:
    """<name>_{min,p50,p99,max}; all n/a without values."""
    if not values:
        return tuple((f"{name}_{suffix}", NA)
                     for suffix in ("min", "p50", "p99", "max"))
    middle = tuple((f"{name}_p{percent}", fmt(percentile(values, percent)))
                   for percent in PERCENTS)
    return ((f"{name}_min", fmt(min(values))),) + middle + (
        (f"{name}_max", fmt(max(values))),)


def _seq_gaps(frames: Sequence[ProducerFrame]) -> Tuple[int, int]:
    gaps = missing = 0
    for previous, current in zip(frames, frames[1:]):
        if current.seq != previous.seq + 1:
            gaps += 1
        if current.seq > previous.seq + 1:
            missing += current.seq - previous.seq - 1
    return gaps, missing


def _flag_counts(prefix: str, frames: Sequence, names: Sequence[str]) -> Pairs:
    return tuple((f"{prefix}_flag_{name.lower()}",
                  str(sum(1 for frame in frames if name in frame.flags)))
                 for name in names)


def _scan_counts(prefix: str, scan: LogScan) -> Pairs:
    return ((f"{prefix}_lines_total", str(scan.lines_total)),
            (f"{prefix}_unstamped_lines", str(scan.unstamped)),
            (f"{prefix}_malformed_lines", str(scan.malformed)),
            (f"{prefix}_stamp_backwards", str(scan.stamp_backwards)))


def producer_keys(scan: LogScan, window: Window) -> Pairs:
    frames = tuple(f for f in scan.frames if in_window(f.t_us, window))
    first = scan.frames[0] if scan.frames else None
    timed = tuple(f for f in frames if f is not first)
    gaps, missing = _seq_gaps(frames)
    periods = tuple(f.period_c for f in timed)
    short = sum(1 for value in periods if value < PERIOD_SHORT_LIMIT_CENTI_MS)
    return (_scan_counts("p", scan) + (
        ("p_frames_total", str(len(scan.frames))),
        ("p_published_total", str(sum(f.published for f in scan.frames))),
        ("p_frames", str(len(frames))),
        ("p_published", str(sum(f.published for f in frames))),
        ("p_seq_gaps", str(gaps)), ("p_seq_missing", str(missing)))
        + distribution("p_period_ms", periods, format_centi)
        + (("p_period_below_19.95", str(short)),)
        + distribution("p_absjitter_ms", tuple(abs(f.jitter_c) for f in timed),
                       format_centi)
        + distribution("p_cpu_ms", tuple(f.cpu_c for f in frames),
                       format_centi)
        + distribution("p_resp_ms", tuple(f.resp_c for f in frames),
                       format_centi)
        + _flag_counts("p", frames, PRODUCER_FLAGS))


def _done_spacings(scan: LogScan, window: Window) -> Tuple[Tuple[int, ...],
                                                           int]:
    spacings: List[int] = []
    negative = 0
    for previous, current in zip(scan.frames, scan.frames[1:]):
        if not (in_window(previous.t_us, window)
                and in_window(current.t_us, window)):
            continue
        difference = current.t_us - previous.t_us
        if difference < 0:
            negative += 1
        else:
            spacings.append(difference)
    return tuple(spacings), negative


CONSUMER_KEY_NAMES = (
    ("c_lines_total", "c_unstamped_lines", "c_malformed_lines",
     "c_stamp_backwards", "c_frames_total", "c_frames_in_window")
    + tuple(f"c_{name}_ms_{suffix}" for name in ("wait", "cpu", "resp",
                                                 "done_spacing")
            for suffix in ("min", "p50", "p99", "max"))
    + ("c_done_spacing_negative",)
    + tuple(f"c_flag_{name.lower()}" for name in CONSUMER_FLAGS))


def consumer_keys(scan: Optional[LogScan], window: Window) -> Pairs:
    if scan is None:
        return tuple((name, NA) for name in CONSUMER_KEY_NAMES)
    frames = tuple(f for f in scan.frames if in_window(f.t_us, window))
    spacings, negative = _done_spacings(scan, window)
    return (_scan_counts("c", scan) + (
        ("c_frames_total", str(len(scan.frames))),
        ("c_frames_in_window", str(len(frames))))
        + distribution("c_wait_ms", tuple(f.wait_c for f in frames),
                       format_centi)
        + distribution("c_cpu_ms", tuple(f.cpu_c for f in frames),
                       format_centi)
        + distribution("c_resp_ms", tuple(f.resp_c for f in frames),
                       format_centi)
        + distribution("c_done_spacing_ms", spacings, format_us_as_ms)
        + (("c_done_spacing_negative", str(negative)),)
        + _flag_counts("c", frames, CONSUMER_FLAGS))


CROSS_KEY_NAMES = ("published_not_processed", "processed_not_published",
                   "processed_duplicates", "processed_out_of_order",
                   "processed_skipped", "c_processed_by_window_end",
                   "backlog_at_window_end", "processed_after_window")


def _backlog(producer: LogScan, consumer: LogScan, to_us: int) -> int:
    sent = {f.seq for f in producer.frames if f.published and f.t_us < to_us}
    done = {f.seq for f in consumer.frames if f.t_us < to_us}
    return len(sent - done)


def cross_keys(producer: LogScan, consumer: Optional[LogScan],
               window: Window) -> Pairs:
    if consumer is None:
        return tuple((name, NA) for name in CROSS_KEY_NAMES)
    published = {f.seq for f in producer.frames if f.published}
    processed = tuple(f.seq for f in consumer.frames)
    processed_set = set(processed)
    out_of_order = sum(1 for prev, nxt in zip(processed, processed[1:])
                       if nxt <= prev)
    skipped = NA if not processed else str(len(
        {s for s in published if s < processed[-1]} - processed_set))
    by_end = {f.seq for f in consumer.frames if f.t_us < window.to_us}
    after = sum(1 for f in consumer.frames if f.t_us >= window.to_us)
    values = (len(published - processed_set), len(processed_set - published),
              len(processed) - len(processed_set), out_of_order, skipped,
              len(by_end), _backlog(producer, consumer, window.to_us), after)
    return tuple(zip(CROSS_KEY_NAMES, (str(value) for value in values)))


def header_keys(window: Window) -> Pairs:
    return (("tool", TOOL_NAME), ("tool_version", TOOL_VERSION),
            ("window_from_unix", format_unix(window.from_us)),
            ("window_to_unix", format_unix(window.to_us)),
            ("window_s", format_seconds_3(window.to_us - window.from_us)),
            ("percentile_method", "nearest-rank"))


def format_report(pairs: Sequence[Tuple[str, str]]) -> str:
    return "".join(f"{key}={value}\n" for key, value in pairs)


# Input and main -----------------------------------------------------------

def split_text(text: str) -> List[str]:
    """Lines split on "\\n" only; no final empty line; one "\\r" removed."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines = lines[:-1]
    return [line[:-1] if line.endswith("\r") else line for line in lines]


def read_lines(path: str) -> List[str]:
    """Lines of a file (0.3 of the spec). Raises OSError."""
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        return split_text(handle.read())


def load_scan(path: str, prefix: str, parser: Parser) -> LogScan:
    """Scan one log. Raises OSError, or ValueError if it has no stamp."""
    scan = scan_log(read_lines(path), prefix, parser)
    if scan.lines_total > 0 and scan.unstamped == scan.lines_total:
        raise ValueError(f"{os.path.basename(path)}: no stamped line")
    return scan


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Facts from the stamped logs of the example apps.")
    parser.add_argument("--producer", required=True,
                        help="stamped producer log")
    parser.add_argument("--consumer", help="stamped consumer log")
    parser.add_argument("--from-unix", required=True, type=parse_unix_arg,
                        help="window start, unix seconds")
    parser.add_argument("--to-unix", required=True, type=parse_unix_arg,
                        help="window end, unix seconds (excluded)")
    return parser


def report(producer_path: str, consumer_path: Optional[str],
           window: Window) -> str:
    """The whole report. Raises OSError or ValueError for bad input."""
    producer = load_scan(producer_path, PRODUCER_PREFIX, parse_producer)
    consumer = None
    if consumer_path is not None:
        consumer = load_scan(consumer_path, CONSUMER_PREFIX, parse_consumer)
    consumer_name = (NO_CONSUMER if consumer_path is None
                     else os.path.basename(consumer_path))
    return format_report(
        header_keys(window)
        + (("producer_file", os.path.basename(producer_path)),)
        + producer_keys(producer, window)
        + (("consumer_file", consumer_name),)
        + consumer_keys(consumer, window)
        + cross_keys(producer, consumer, window))


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        if args.to_unix <= args.from_unix:
            parser.error("--to-unix must be after --from-unix")
    except SystemExit as stop:
        return EXIT_OK if stop.code == 0 else EXIT_USAGE
    try:
        text = report(args.producer, args.consumer,
                      Window(args.from_unix, args.to_unix))
    except (OSError, ValueError) as error:
        message = (f"cannot read {os.path.basename(error.filename)}: "
                   f"{error.strerror}"
                   if isinstance(error, OSError) and error.filename
                   else str(error))
        print(f"error: {message}", file=sys.stderr)
        return EXIT_ERROR
    sys.stdout.write(text)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
