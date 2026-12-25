#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Record the state of sched_ext during a run.

timpani-n does not notice when the kernel ends its BPF scheduler (for
example with "runnable task stall"). This tool reads the files under
/sys/kernel/sched_ext once per interval and writes a line at the start, at
every change, as a heartbeat and at the end, so that a report can show that
the scheduler stayed attached, or when it was lost.

The tool only reads. The one file it writes is the one given with --out; an
existing file is not overwritten. Stop it with SIGINT or SIGTERM, or give
--duration-s.

Line format:
    <event> t=<unix time> state=<..> ops=<..> enable_seq=<..> nr_rejected=<..>
    summary samples=<n> changes=<n> enabled_samples=<n> first_state=<..>
            last_state=<..> watched_s=<seconds>
A value that cannot be read is "-". "ops" is "-" while no scheduler is
attached, because the kernel removes the file.

Usage:
    scx_watch.py --out <new file> [--interval-s 1.0] [--heartbeat-s 10]
                 [--duration-s <seconds>]

SCX_WATCH_SYSROOT=<dir> makes the tool read <dir>/sys. It exists for the
tests only; the first line of the output then states it.
"""

from __future__ import annotations

import argparse
import os
import signal
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2

MISSING = "-"
STATE_ENABLED = "enabled"
SCHED_EXT_DIR = "sys/kernel/sched_ext"
DEFAULT_INTERVAL_S = 1.0
DEFAULT_HEARTBEAT_S = 10.0
SYSROOT_VARIABLE = "SCX_WATCH_SYSROOT"


@dataclass(frozen=True)
class Sample:
    state: str
    ops: str
    enable_seq: str
    nr_rejected: str


@dataclass(frozen=True)
class Summary:
    samples: int
    changes: int
    enabled_samples: int
    first_state: str
    last_state: str
    watched_s: float


def read_value(path: Path) -> str:
    """The first line of a file without spaces, or "-" if it has none."""
    try:
        words = path.read_text().split()
    except OSError:
        return MISSING
    return words[0] if words else MISSING


def read_sample(sysroot: Path) -> Sample:
    base = sysroot / SCHED_EXT_DIR
    return Sample(state=read_value(base / "state"),
                  ops=read_value(base / "root" / "ops"),
                  enable_seq=read_value(base / "enable_seq"),
                  nr_rejected=read_value(base / "nr_rejected"))


def format_sample(event: str, at_s: float, sample: Sample) -> str:
    return (f"{event} t={at_s:.3f} state={sample.state} ops={sample.ops} "
            f"enable_seq={sample.enable_seq} "
            f"nr_rejected={sample.nr_rejected}")


def format_summary(summary: Summary) -> str:
    return (f"summary samples={summary.samples} changes={summary.changes} "
            f"enabled_samples={summary.enabled_samples} "
            f"first_state={summary.first_state} "
            f"last_state={summary.last_state} "
            f"watched_s={summary.watched_s:.3f}")


def watch(read: Callable[[], Sample], now: Callable[[], float],
          sleep: Callable[[float], None], emit: Callable[[str], None],
          should_stop: Callable[[], bool], interval_s: float,
          heartbeat_s: float, duration_s: Optional[float],
          elapsed: Optional[Callable[[], float]] = None) -> Summary:
    """Sample until should_stop() or the duration; emit the lines.

    now() gives the stamp of a line (wall-clock time, to match the logs).
    elapsed() measures the duration and the heartbeat; it must not jump
    when the wall clock is set. Without it now() is used for both.
    """
    if elapsed is None:
        elapsed = now
    started_s = elapsed()
    previous = read()
    first_state = previous.state
    samples = 1
    changes = 0
    enabled_samples = 1 if previous.state == STATE_ENABLED else 0
    last_line_s = started_s
    emit(format_sample("start", now(), previous))

    while not should_stop():
        if duration_s is not None and elapsed() - started_s >= duration_s:
            break
        sleep(interval_s)
        current = read()
        at_s = elapsed()
        samples += 1
        if current.state == STATE_ENABLED:
            enabled_samples += 1
        if current != previous:
            changes += 1
            emit(format_sample("change", now(), current))
            last_line_s = at_s
        elif at_s - last_line_s >= heartbeat_s:
            emit(format_sample("heartbeat", now(), current))
            last_line_s = at_s
        previous = current

    # One more sample at the end, so that a change just before the stop
    # request is in the record.
    last = read()
    samples += 1
    if last.state == STATE_ENABLED:
        enabled_samples += 1
    if last != previous:
        changes += 1
        emit(format_sample("change", now(), last))
    previous = last
    emit(format_sample("end", now(), previous))
    return Summary(samples=samples, changes=changes,
                   enabled_samples=enabled_samples, first_state=first_state,
                   last_state=previous.state,
                   watched_s=elapsed() - started_s)


def positive(text: str) -> float:
    value = float(text)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be greater than 0")
    return value


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Record the state of sched_ext during a run.")
    parser.add_argument("--out", required=True,
                        help="new file for the record")
    parser.add_argument("--interval-s", type=positive,
                        default=DEFAULT_INTERVAL_S)
    parser.add_argument("--heartbeat-s", type=positive,
                        default=DEFAULT_HEARTBEAT_S)
    parser.add_argument("--duration-s", type=positive, default=None)
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:
        return EXIT_OK if stop.code == 0 else EXIT_USAGE

    sysroot_text = os.environ.get(SYSROOT_VARIABLE, "")
    sysroot = Path(sysroot_text) if sysroot_text else Path("/")
    stop_requested = []

    def request_stop(_signum, _frame) -> None:
        stop_requested.append(True)

    previous_handlers = {
        number: signal.signal(number, request_stop)
        for number in (signal.SIGINT, signal.SIGTERM)}

    try:
        # "x": fail if the file exists, so a record is never overwritten.
        with open(args.out, "x", encoding="utf-8") as out:
            def emit(line: str) -> None:
                out.write(line + "\n")
                out.flush()

            if sysroot_text:
                emit(f"sysroot {sysroot_text}")
            summary = watch(
                read=lambda: read_sample(sysroot), now=time.time,
                sleep=time.sleep, emit=emit,
                should_stop=lambda: bool(stop_requested),
                interval_s=args.interval_s, heartbeat_s=args.heartbeat_s,
                duration_s=args.duration_s, elapsed=time.monotonic)
            emit(format_summary(summary))
    except FileExistsError:
        print(f"error: {args.out} exists; give a new file", file=sys.stderr)
        return EXIT_ERROR
    except OSError as error:
        print(f"error: cannot write {args.out}: {error}", file=sys.stderr)
        return EXIT_ERROR
    finally:
        for number, handler in previous_handlers.items():
            signal.signal(number, handler)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
