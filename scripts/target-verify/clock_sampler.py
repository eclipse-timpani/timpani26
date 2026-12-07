#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Record the clock relation and the CPU conditions once per second.

The TT timer of timpani-n sleeps until absolute CLOCK_REALTIME times, while
the stamps of a gpdata file are CLOCK_MONOTONIC plus one offset taken when
the writer starts. A step of the realtime clock therefore moves TT releases
but not gpdata stamps. This tool writes, once per interval, realtime minus
monotonic (it changes only on a step), the current frequency of the given
CPUs and the CPU temperature, so that a gpdata analysis can join them.

The tool only reads. The one file it writes is the one given with --out; an
existing file is not overwritten. Stop it with SIGINT or SIGTERM, or give
--duration-s. Only the zones of type cpu-thermal or x86_pkg_temp are read:
reading an ACPI zone runs firmware code.

Lines of the record: header lines key=value, then
    sample t_rt_ns=<..> t_mono_ns=<..> realtime_minus_monotonic_ns=<..>
           read_window_ns=<..> freq_khz_cpu<N>=<..>... temp_mc=<..>
    stop reason=<signal|duration> t_rt_ns=<..>
    end_adjtimex_<key>=<..>...
    summary samples=<n> missed_ticks=<n> offset_min_ns=<..> ... watched_s=<s>
A value that cannot be read is "n/a".

Usage:
    clock_sampler.py --out <new file> --cpus <list> [--interval-s 1.0]
                     [--duration-s <seconds>]
    clock_sampler.py --once      (the kernel clock keys, on standard output)

CLOCK_SAMPLER_SYSROOT=<dir> makes the tool read <dir>/sys. It exists for
the tests only; the header then states it.
"""

from __future__ import annotations

import argparse
import ctypes
import os
import re
import signal
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, List, Optional, Sequence, Tuple

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2

VERSION = 1
MISSING = "n/a"
DEFAULT_INTERVAL_S = 1.0
SLEEP_SLICE_S = 0.1
CLOCK_READ_TRIES = 5
OFFSET_STEP_NS = 20_000
PREFERRED_THERMAL_TYPES = ("cpu-thermal", "x86_pkg_temp")
CPUFREQ_FILE = "sys/devices/system/cpu/cpu{cpu}/cpufreq/scaling_cur_freq"
THERMAL_DIR = "sys/class/thermal"
THERMAL_ZONE_RE = re.compile(r"thermal_zone(\d+)")
CPU_NUMBER_RE = re.compile(r"\d+")
SYSROOT_VARIABLE = "CLOCK_SAMPLER_SYSROOT"
STA_UNSYNC = 0x0040
STA_NANO = 0x2000
SCALED_PPM = 65536
PPB_PER_PPM = 1000
NS_PER_US = 1000
LONG_BYTES_64BIT = 8
TIMEX_PAD_INTS = 11
TIMEX_RESERVE_BYTES = 64
CLOCK_STATES = ("TIME_OK", "TIME_INS", "TIME_DEL", "TIME_OOP", "TIME_WAIT",
                "TIME_ERROR")
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM)


@dataclass(frozen=True)
class ClockReading:
    t_rt_ns: int
    t_mono_ns: int
    offset_ns: int
    window_ns: int


@dataclass(frozen=True)
class ThermalZone:
    name: str
    type: str
    temp_path: Path


@dataclass(frozen=True)
class Sample:
    clock: Optional[ClockReading]
    freqs: Tuple[Tuple[int, Optional[int]], ...]
    temp_mc: Optional[int]


@dataclass(frozen=True)
class TimexValues:
    state: int
    status: int
    offset: int
    freq: int
    maxerror: int
    esterror: int
    tick: int
    tai: int


@dataclass(frozen=True)
class KernelClock:
    state: Optional[str] = None
    status_hex: Optional[str] = None
    unsync: Optional[int] = None
    offset_ns: Optional[int] = None
    freq_ppb: Optional[int] = None
    maxerror_us: Optional[int] = None
    esterror_us: Optional[int] = None
    tick_us: Optional[int] = None
    tai_s: Optional[int] = None


@dataclass(frozen=True)
class Summary:
    samples: int
    missed_ticks: int
    offset_min_ns: Optional[int]
    offset_max_ns: Optional[int]
    offset_steps: Optional[int]
    max_window_ns: Optional[int]
    watched_s: float


class Timex(ctypes.Structure):
    """struct timex of <sys/timex.h> on 64-bit Linux."""

    _fields_ = [
        ("modes", ctypes.c_uint), ("offset", ctypes.c_long),
        ("freq", ctypes.c_long), ("maxerror", ctypes.c_long),
        ("esterror", ctypes.c_long), ("status", ctypes.c_int),
        ("constant", ctypes.c_long), ("precision", ctypes.c_long),
        ("tolerance", ctypes.c_long), ("time_sec", ctypes.c_long),
        ("time_usec", ctypes.c_long), ("tick", ctypes.c_long),
        ("ppsfreq", ctypes.c_long), ("jitter", ctypes.c_long),
        ("shift", ctypes.c_int), ("stabil", ctypes.c_long),
        ("jitcnt", ctypes.c_long), ("calcnt", ctypes.c_long),
        ("errcnt", ctypes.c_long), ("stbcnt", ctypes.c_long),
        ("tai", ctypes.c_int), ("_pad", ctypes.c_int * TIMEX_PAD_INTS),
        # A guard in case the kernel structure is larger.
        ("_reserve", ctypes.c_byte * TIMEX_RESERVE_BYTES)]


def display_path(path: str) -> str:
    """The path with a leading home directory written as $HOME."""
    home = os.path.expanduser("~")
    if home not in ("", "/") and (path == home or path.startswith(home + "/")):
        return "$HOME" + path[len(home):]
    return path


def text_of(value: Optional[Any]) -> str:
    return MISSING if value is None else str(value)


def read_clock(clock_ns: Callable[[int], int],
               tries: int = CLOCK_READ_TRIES) -> Optional[ClockReading]:
    """Realtime minus monotonic from the try with the smallest window."""
    best: Optional[ClockReading] = None
    try:
        for _ in range(tries):
            first = clock_ns(time.CLOCK_REALTIME)
            mono = clock_ns(time.CLOCK_MONOTONIC)
            second = clock_ns(time.CLOCK_REALTIME)
            midpoint = (first + second) // 2
            current = ClockReading(t_rt_ns=midpoint, t_mono_ns=mono,
                                   offset_ns=midpoint - mono,
                                   window_ns=second - first)
            if best is None or current.window_ns < best.window_ns:
                best = current
    except OSError:
        return None
    return best


def read_int_file(path: Path) -> Optional[int]:
    """The decimal integer in a one-line file, or None."""
    try:
        return int(path.read_text().strip())
    except (OSError, ValueError):
        return None


def read_freqs(sysroot: Path, cpus: Sequence[int]
               ) -> Tuple[Tuple[int, Optional[int]], ...]:
    return tuple((cpu, read_int_file(sysroot / CPUFREQ_FILE.format(cpu=cpu)))
                 for cpu in cpus)


def zone_types(sysroot: Path) -> Tuple[Tuple[str, str], ...]:
    """(name, type) of every thermal zone, by zone number. Only the type
    files are read."""
    base = sysroot / THERMAL_DIR
    try:
        numbered = sorted(
            (int(match.group(1)), match.group(0))
            for match in (THERMAL_ZONE_RE.fullmatch(entry.name)
                          for entry in base.iterdir()) if match)
    except OSError:
        return ()
    found: List[Tuple[str, str]] = []
    for _, name in numbered:
        try:
            found.append((name, (base / name / "type").read_text().strip()))
        except OSError:
            continue
    return tuple(found)


def find_thermal_zone(sysroot: Path) -> Optional[ThermalZone]:
    zones = zone_types(sysroot)
    for wanted in PREFERRED_THERMAL_TYPES:
        for name, zone_type in zones:
            if zone_type == wanted:
                return ThermalZone(
                    name=name, type=zone_type,
                    temp_path=sysroot / THERMAL_DIR / name / "temp")
    return None


def take_sample(clock_ns: Callable[[int], int], sysroot: Path,
                cpus: Sequence[int], zone: Optional[ThermalZone]) -> Sample:
    temp = read_int_file(zone.temp_path) if zone is not None else None
    return Sample(clock=read_clock(clock_ns), freqs=read_freqs(sysroot, cpus),
                  temp_mc=temp)


def call_adjtimex() -> Optional[TimexValues]:
    """Read the kernel clock state with adjtimex (modes 0: read only).

    Linux on a 64-bit machine only; elsewhere, or on an error, None.
    """
    if not sys.platform.startswith("linux") or (
            ctypes.sizeof(ctypes.c_long) != LONG_BYTES_64BIT):
        return None
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        timex = Timex()
        state = libc.adjtimex(ctypes.byref(timex))
    except (OSError, AttributeError):
        return None
    if state < 0:
        return None
    return TimexValues(state=state, status=timex.status, offset=timex.offset,
                       freq=timex.freq, maxerror=timex.maxerror,
                       esterror=timex.esterror, tick=timex.tick,
                       tai=timex.tai)


def to_kernel_clock(values: Optional[TimexValues]) -> KernelClock:
    if values is None:
        return KernelClock()
    in_range = 0 <= values.state < len(CLOCK_STATES)
    nano = bool(values.status & STA_NANO)
    return KernelClock(
        state=CLOCK_STATES[values.state] if in_range else None,
        status_hex=f"0x{values.status:04x}",
        unsync=1 if values.status & STA_UNSYNC else 0,
        offset_ns=values.offset if nano else values.offset * NS_PER_US,
        freq_ppb=round(values.freq * PPB_PER_PPM / SCALED_PPM),
        maxerror_us=values.maxerror, esterror_us=values.esterror,
        tick_us=values.tick, tai_s=values.tai)


def format_kernel_clock(clock: KernelClock, prefix: str) -> Tuple[str, ...]:
    pairs = (("state", clock.state), ("status", clock.status_hex),
             ("unsync", clock.unsync), ("offset_ns", clock.offset_ns),
             ("freq_ppb", clock.freq_ppb), ("maxerror_us", clock.maxerror_us),
             ("esterror_us", clock.esterror_us), ("tick_us", clock.tick_us),
             ("tai_s", clock.tai_s))
    return tuple(f"{prefix}adjtimex_{key}={text_of(value)}"
                 for key, value in pairs)


def format_sample(sample: Sample) -> str:
    clock = sample.clock
    fields = [
        f"t_rt_ns={text_of(clock and clock.t_rt_ns)}",
        f"t_mono_ns={text_of(clock and clock.t_mono_ns)}",
        f"realtime_minus_monotonic_ns={text_of(clock and clock.offset_ns)}",
        f"read_window_ns={text_of(clock and clock.window_ns)}"]
    fields += [f"freq_khz_cpu{cpu}={text_of(freq)}"
               for cpu, freq in sample.freqs]
    fields.append(f"temp_mc={text_of(sample.temp_mc)}")
    return "sample " + " ".join(fields)


def format_header(cpus: Sequence[int], interval_s: float,
                  zone: Optional[ThermalZone], sysroot_text: str
                  ) -> Tuple[str, ...]:
    sysroot_lines = (f"sysroot={sysroot_text}",) if sysroot_text else ()
    return ((f"clock_sampler_version={VERSION}",) + sysroot_lines + (
        f"cpus={','.join(str(cpu) for cpu in cpus)}",
        f"interval_s={interval_s:.3f}",
        f"thermal_zone={zone.name if zone else MISSING}",
        f"thermal_type={zone.type if zone else MISSING}"))


def summarize(samples: Sequence[Sample], missed: int,
              watched_s: float) -> Summary:
    readings = [sample.clock for sample in samples if sample.clock]
    offsets = [reading.offset_ns for reading in readings]
    steps = sum(1 for before, after in zip(offsets, offsets[1:])
                if abs(after - before) > OFFSET_STEP_NS)
    return Summary(
        samples=len(samples), missed_ticks=missed,
        offset_min_ns=min(offsets) if offsets else None,
        offset_max_ns=max(offsets) if offsets else None,
        offset_steps=steps if len(offsets) >= 2 else None,
        max_window_ns=max((reading.window_ns for reading in readings),
                          default=None),
        watched_s=watched_s)


def format_summary(summary: Summary) -> str:
    span = (None if summary.offset_min_ns is None or
            summary.offset_max_ns is None
            else summary.offset_max_ns - summary.offset_min_ns)
    return (f"summary samples={summary.samples} "
            f"missed_ticks={summary.missed_ticks} "
            f"offset_min_ns={text_of(summary.offset_min_ns)} "
            f"offset_max_ns={text_of(summary.offset_max_ns)} "
            f"offset_span_ns={text_of(span)} "
            f"offset_steps_gt_20us={text_of(summary.offset_steps)} "
            f"max_read_window_ns={text_of(summary.max_window_ns)} "
            f"watched_s={summary.watched_s:.3f}")


def next_tick(t0: float, interval: float, k: int,
              now: float) -> Tuple[int, int]:
    """The first tick after now and after k, and the ticks skipped."""
    following = max(k + 1, int((now - t0) // interval) + 1)
    return following, following - k - 1


def wait_until(due: float, mono: Callable[[], float],
               sleep: Callable[[float], None],
               should_stop: Callable[[], bool]) -> None:
    """Sleep in slices until due, or until a stop is requested."""
    while not should_stop():
        remaining = due - mono()
        if remaining <= 0:
            return
        if remaining <= SLEEP_SLICE_S:
            sleep(remaining)
            return
        sleep(SLEEP_SLICE_S)


def sample_loop(take: Callable[[], Sample], mono: Callable[[], float],
                sleep: Callable[[float], None], emit: Callable[[str], None],
                should_stop: Callable[[], bool], interval_s: float,
                duration_s: Optional[float]
                ) -> Tuple[Tuple[Sample, ...], int, float, str]:
    """Sample at t0 + k * interval; return samples, missed, watched, why."""
    t0 = mono()
    samples: Tuple[Sample, ...] = ()
    tick = 0
    missed = 0
    while True:
        if should_stop():
            reason = "signal"
            break
        if duration_s is not None and mono() - t0 >= duration_s:
            reason = "duration"
            break
        sample = take()
        emit(format_sample(sample))
        samples = samples + (sample,)
        tick, skipped = next_tick(t0, interval_s, tick, mono())
        missed += skipped
        wait_until(t0 + tick * interval_s, mono, sleep, should_stop)
    return samples, missed, mono() - t0, reason


def parse_cpus(text: str) -> Tuple[int, ...]:
    parts = text.split(",")
    if not all(CPU_NUMBER_RE.fullmatch(part) for part in parts):
        raise argparse.ArgumentTypeError(
            "must be CPU numbers separated by commas")
    cpus = tuple(int(part) for part in parts)
    if len(set(cpus)) != len(cpus):
        raise argparse.ArgumentTypeError("lists a CPU twice")
    return cpus


def positive(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a number") from None
    if not value > 0:
        raise argparse.ArgumentTypeError("must be greater than 0")
    return value


def print_once(emit: Callable[[str], None], clock_ns: Callable[[int], int],
               adjtimex: Callable[[], Optional[TimexValues]]) -> int:
    reading = read_clock(clock_ns)
    emit(f"realtime_minus_monotonic_ns="
         f"{text_of(reading and reading.offset_ns)}")
    emit(f"read_window_ns={text_of(reading and reading.window_ns)}")
    for line in format_kernel_clock(to_kernel_clock(adjtimex()), ""):
        emit(line)
    return EXIT_OK


def parse_args(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Record the clock relation and the CPU conditions.")
    parser.add_argument("--out", help="new file for the record")
    parser.add_argument("--cpus", type=parse_cpus,
                        help="CPU numbers, for example 31,30")
    parser.add_argument("--interval-s", type=positive,
                        default=DEFAULT_INTERVAL_S)
    parser.add_argument("--duration-s", type=positive, default=None)
    parser.add_argument("--once", action="store_true",
                        help="print the kernel clock keys and exit")
    args = parser.parse_args(argv)
    if args.once and (args.out is not None or args.cpus is not None
                      or args.duration_s is not None):
        parser.error("--once takes no other option")
    if not args.once and (args.out is None or args.cpus is None):
        parser.error("--out and --cpus are required")
    return args


def record(out_path: str, args: argparse.Namespace, sysroot_text: str,
           should_stop: Callable[[], bool]) -> None:
    """Write the whole record; OSError on a file problem."""
    sysroot = Path(sysroot_text) if sysroot_text else Path("/")
    zone = find_thermal_zone(sysroot)
    clock_ns = time.clock_gettime_ns
    # "x": fail if the file exists, so a record is never overwritten.
    with open(out_path, "x", encoding="utf-8") as out:
        def emit(line: str) -> None:
            out.write(line + "\n")
            out.flush()

        for line in format_header(args.cpus, args.interval_s, zone,
                                  sysroot_text):
            emit(line)
        for line in format_kernel_clock(to_kernel_clock(call_adjtimex()),
                                        "start_"):
            emit(line)
        samples, missed, watched_s, reason = sample_loop(
            take=lambda: take_sample(clock_ns, sysroot, args.cpus, zone),
            mono=time.monotonic, sleep=time.sleep, emit=emit,
            should_stop=should_stop, interval_s=args.interval_s,
            duration_s=args.duration_s)
        stop = read_clock(clock_ns)
        emit(f"stop reason={reason} t_rt_ns={text_of(stop and stop.t_rt_ns)}")
        for line in format_kernel_clock(to_kernel_clock(call_adjtimex()),
                                        "end_"):
            emit(line)
        emit(format_summary(summarize(samples, missed, watched_s)))


def main(argv: Optional[Sequence[str]] = None) -> int:
    try:
        args = parse_args(argv)
    except SystemExit as stop:
        return EXIT_OK if stop.code == 0 else EXIT_USAGE
    if args.once:
        return print_once(print, time.clock_gettime_ns, call_adjtimex)
    stop_requested: List[bool] = []

    def request_stop(_signum: int, _frame: Any) -> None:
        stop_requested.append(True)

    previous = {number: signal.signal(number, request_stop)
                for number in STOP_SIGNALS}
    try:
        record(args.out, args, os.environ.get(SYSROOT_VARIABLE, ""),
               lambda: bool(stop_requested))
    except FileExistsError:
        print(f"error: {display_path(args.out)} exists; give a new file",
              file=sys.stderr)
        return EXIT_ERROR
    except OSError as error:
        print(f"error: cannot write {display_path(args.out)}: "
              f"{error.strerror}", file=sys.stderr)
        return EXIT_ERROR
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
