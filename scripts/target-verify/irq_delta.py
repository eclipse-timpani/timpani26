#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Interrupts and softirqs that hit the task CPUs during a window.

Inputs are two snapshot files that the case runner writes at the window
start and end through read_proc_sources() and snapshot_text() of this
module (so the format has one owner):

    irq_snapshot_version=1
    t_unix=<unix seconds with 6 decimals>
    --- /proc/interrupts
    <content of /proc/interrupts>
    --- /proc/softirqs
    <content of /proc/softirqs>
    --- end

A proc file that could not be read is replaced by one line
"(not available: <error>)". The content follows the kernel layout
(kernel/irq/proc.c show_interrupts and the arch rows; fs/proc/softirqs.c):
a header with one "CPU<n>" per online CPU, then rows "<label>: <one count
per CPU> [description]". Rows with one global count (ERR, MIS, Err) are
ignored. The local timer is the "LOC" row (x86) or a row whose description
names "arch_timer" (arm64). Counters are 32-bit and may wrap once. A row
whose description changed and whose count dropped is an IRQ number that
got a new owner in the window: it starts from 0, it is not a wrap.

Output: key=value lines; "n/a" where a value cannot be computed.
Exit 0 report, 1 unreadable or invalid snapshot, 2 usage.

Usage:
    irq_delta.py irq_start.txt irq_end.txt --cpus 31,30 [--top 5]
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple, Union

from app_log_stats import format_seconds_3, split_text

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2

NA = "n/a"
NONE = "none"
TOOL_NAME = "irq_delta"
TOOL_VERSION = "1"

SNAPSHOT_VERSION_LINE = "irq_snapshot_version=1"
T_UNIX_RE = re.compile(r"^t_unix=(\d+)\.(\d{6})$")
T_UNIX_PREFIX = "t_unix="
MARK_PREFIX = "--- "
MARK_INTERRUPTS = "--- /proc/interrupts"
MARK_SOFTIRQS = "--- /proc/softirqs"
MARK_END = "--- end"
NOT_AVAILABLE_PREFIX = "(not available"
CPU_COLUMN_RE = re.compile(r"CPU(\d+)")
COUNT_RE = re.compile(r"^[0-9]+$")
COUNTER_MODULUS = 2 ** 32
DEFAULT_TOP = 5
MIN_TOP = 1
MAX_TOP = 20
CPUS_ARG_RE = re.compile(r"^\d+(,\d+)*$")
LOCAL_TIMER_LABELS = ("LOC",)
LOCAL_TIMER_ACTIONS = ("arch_timer",)
PROC_ROOT = Path("/proc")
PROC_SOURCES = ("interrupts", "softirqs")
US_PER_S = 1_000_000

STATUS_OK = "ok"
STATUS_NOT_AVAILABLE = "not_available"
STATUS_NO_HEADER = "no_header"
STATUS_NOT_LISTED = "not_listed"

Pairs = Tuple[Tuple[str, str], ...]


@dataclass(frozen=True)
class Row:
    label: str
    counts: Tuple[int, ...]
    desc: str


@dataclass(frozen=True)
class Table:
    status: str                   # ok, not_available, no_header
    cpus: Tuple[int, ...] = ()
    rows: Tuple[Row, ...] = ()
    global_rows: int = 0
    malformed: int = 0


@dataclass(frozen=True)
class Snapshot:
    t_us: Optional[int]
    irq: Table
    soft: Table


# Writer side (used by the case runner) --------------------------------------

def read_proc_sources(
        proc_root: Union[str, Path] = PROC_ROOT) -> Tuple[str, str]:
    """Content of interrupts and softirqs; an error line in place of either."""
    texts: List[str] = []
    for name in PROC_SOURCES:
        try:
            texts.append((Path(proc_root) / name).read_text(
                encoding="utf-8", errors="replace"))
        except OSError as error:
            texts.append(f"(not available: {type(error).__name__}: "
                         f"{error.strerror or 'unreadable'})")
    return texts[0], texts[1]


def _block(content: str) -> str:
    return content if content.endswith("\n") else content + "\n"


def snapshot_text(t_unix: float, interrupts: str, softirqs: str) -> str:
    return (f"{SNAPSHOT_VERSION_LINE}\nt_unix={t_unix:.6f}\n"
            f"{MARK_INTERRUPTS}\n{_block(interrupts)}"
            f"{MARK_SOFTIRQS}\n{_block(softirqs)}{MARK_END}\n")


# Reader side ------------------------------------------------------------------

def split_blocks(lines: Sequence[str]) -> Dict[str, Tuple[str, ...]]:
    """Lines after each marker line up to the next marker line."""
    starts = [index for index, line in enumerate(lines)
              if line.startswith(MARK_PREFIX)]
    ends = starts[1:] + [len(lines)]
    blocks: Dict[str, Tuple[str, ...]] = {}
    for start, end in zip(starts, ends):
        blocks.setdefault(lines[start], tuple(lines[start + 1:end]))
    return blocks


def _parse_row(line: str, columns: int) -> Tuple[str, Optional[Row]]:
    """("row", Row), ("global", None) or ("malformed", None)."""
    label, colon, rest = line.partition(":")
    if not colon:
        return "malformed", None
    tokens = rest.split()
    leading = 0
    while leading < len(tokens) and COUNT_RE.match(tokens[leading]):
        leading += 1
    if leading >= columns:
        counts = tuple(int(token) for token in tokens[:columns])
        return "row", Row(label.strip(), counts, " ".join(tokens[columns:]))
    if leading == 1 and len(tokens) == 1 and columns > 1:
        return "global", None
    return "malformed", None


def parse_table(block: Tuple[str, ...]) -> Table:
    lines = [line for line in block if line.strip()]
    if lines and lines[0].startswith(NOT_AVAILABLE_PREFIX):
        return Table(STATUS_NOT_AVAILABLE)
    cpus = tuple(int(n) for n in CPU_COLUMN_RE.findall(lines[0])) if lines \
        else ()
    if not cpus:
        return Table(STATUS_NO_HEADER)
    rows: List[Row] = []
    global_rows = malformed = 0
    for line in lines[1:]:
        kind, row = _parse_row(line, len(cpus))
        if row is not None:
            rows.append(row)
        global_rows += kind == "global"
        malformed += kind == "malformed"
    return Table(STATUS_OK, cpus, tuple(rows), global_rows, malformed)


def _t_us(lines: Sequence[str]) -> Optional[int]:
    for line in lines:
        if line.startswith(MARK_PREFIX):
            return None
        match = T_UNIX_RE.match(line)
        if match:
            return int(match.group(1)) * US_PER_S + int(match.group(2))
    return None


def parse_snapshot(text: str) -> Snapshot:
    """Parse the text of a snapshot. Raises ValueError for exit-1 cases."""
    text_lines = split_text(text)
    if not text_lines or text_lines[0] != SNAPSHOT_VERSION_LINE:
        raise ValueError(f"first line is not {SNAPSHOT_VERSION_LINE}")
    blocks = split_blocks(text_lines)
    if MARK_INTERRUPTS not in blocks:
        raise ValueError(f"no '{MARK_INTERRUPTS}' block")
    interrupts = parse_table(blocks[MARK_INTERRUPTS])
    if interrupts.status == STATUS_NO_HEADER:
        raise ValueError("no CPU header in /proc/interrupts")
    soft = (parse_table(blocks[MARK_SOFTIRQS]) if MARK_SOFTIRQS in blocks
            else Table(STATUS_NOT_AVAILABLE))
    return Snapshot(_t_us(text_lines), interrupts, soft)


# Deltas -----------------------------------------------------------------------

def _difference(start: int, end: int) -> Tuple[int, bool]:
    delta = end - start
    return (delta + COUNTER_MODULUS, True) if delta < 0 else (delta, False)


def _cpu_status(start: Table, end: Table, cpu: int) -> str:
    if start.status != STATUS_OK or end.status != STATUS_OK:
        return STATUS_NOT_AVAILABLE
    if cpu not in start.cpus or cpu not in end.cpus:
        return STATUS_NOT_LISTED
    return STATUS_OK


def is_reused(start: Table, end: Table, before: Row, row: Row) -> bool:
    """True when an IRQ number got a new owner in the window.

    The description changed and the count dropped on a CPU listed in both
    files. A real 32-bit wrap keeps the description [own judgement: the
    kernel frees a sparse IRQ descriptor on free_irq and may hand the
    number to another device].
    """
    if before.desc == row.desc:
        return False
    return any(row.counts[end.cpus.index(cpu)]
               < before.counts[start.cpus.index(cpu)]
               for cpu in start.cpus if cpu in end.cpus)


def reused_rows(start: Table, end: Table) -> int:
    """Rows of end whose IRQ number got a new owner (see is_reused)."""
    start_rows = {row.label: row for row in start.rows}
    return sum(1 for row in end.rows if row.label in start_rows
               and is_reused(start, end, start_rows[row.label], row))


def row_deltas(start: Table, end: Table,
               cpu: int) -> Tuple[Tuple[Row, int, bool], ...]:
    """(row of end, delta, wrapped) per row of end; the CPU must be listed.

    A row only in end, or a reused IRQ number, starts from 0.
    """
    start_rows = {row.label: row for row in start.rows}
    start_index, end_index = start.cpus.index(cpu), end.cpus.index(cpu)
    out: List[Tuple[Row, int, bool]] = []
    for row in end.rows:
        before = start_rows.get(row.label)
        is_new = before is None or is_reused(start, end, before, row)
        first = 0 if is_new else before.counts[start_index]
        delta, wrapped = _difference(first, row.counts[end_index])
        out.append((row, delta, wrapped))
    return tuple(out)


def wrap_count(start: Table, end: Table, cpus: Sequence[int]) -> int:
    """Row-CPU pairs of the listed CPUs whose counter wrapped."""
    return sum(wrapped for cpu in cpus
               if _cpu_status(start, end, cpu) == STATUS_OK
               for _, _, wrapped in row_deltas(start, end, cpu))


def row_presence(start: Table, end: Table) -> Tuple[int, int]:
    """(rows only in start, rows only in end), by label."""
    start_labels = {row.label for row in start.rows}
    end_labels = {row.label for row in end.rows}
    return len(start_labels - end_labels), len(end_labels - start_labels)


def is_local_timer(row: Row) -> bool:
    return (row.label in LOCAL_TIMER_LABELS
            or any(token in LOCAL_TIMER_ACTIONS for token in row.desc.split()))


def _top_keys(prefix: str, deltas: Sequence[Tuple[Row, int, bool]],
              top: int) -> Pairs:
    ranked = sorted((item for item in deltas if item[1] > 0),
                    key=lambda item: (-item[1], item[0].label))[:top]
    pairs: List[Tuple[str, str]] = [(f"{prefix}_top_count", str(len(ranked)))]
    for rank, (row, delta, _) in enumerate(ranked, start=1):
        pairs += [(f"{prefix}_top{rank}_source", row.label),
                  (f"{prefix}_top{rank}_delta", str(delta)),
                  (f"{prefix}_top{rank}_desc", row.desc)]
    return tuple(pairs)


def cpu_keys(start: Table, end: Table, cpu: int, top: int) -> Pairs:
    prefix = f"irq_cpu{cpu}"
    status = _cpu_status(start, end, cpu)
    if status != STATUS_OK:
        return ((f"{prefix}_status", status),) + tuple(
            (f"{prefix}_{name}", NA) for name in
            ("total", "local_timer", "without_local_timer", "top_count"))
    deltas = row_deltas(start, end, cpu)
    total = sum(delta for _, delta, _ in deltas)
    local = sum(delta for row, delta, _ in deltas if is_local_timer(row))
    return ((f"{prefix}_status", status), (f"{prefix}_total", str(total)),
            (f"{prefix}_local_timer", str(local)),
            (f"{prefix}_without_local_timer", str(total - local))
            ) + _top_keys(prefix, deltas, top)


def softirq_keys(start: Table, end: Table, cpu: int) -> Pairs:
    prefix = f"softirq_cpu{cpu}"
    if _cpu_status(start, end, cpu) != STATUS_OK:
        rows = end.rows if end.status == STATUS_OK else start.rows
        return tuple((f"{prefix}_{row.label.lower()}", NA)
                     for row in rows) + ((f"{prefix}_total", NA),)
    deltas = row_deltas(start, end, cpu)
    return tuple((f"{prefix}_{row.label.lower()}", str(delta))
                 for row, delta, _ in deltas) + (
        (f"{prefix}_total", str(sum(delta for _, delta, _ in deltas))),)


# Report -----------------------------------------------------------------------

def _irq_summary(start: Table, end: Table, cpus: Sequence[int]) -> Pairs:
    names = ("irq_rows", "irq_rows_global", "irq_rows_malformed",
             "irq_rows_only_start", "irq_rows_only_end", "irq_counter_wraps",
             "irq_rows_reused", "irq_local_timer_rows")
    if start.status != STATUS_OK or end.status != STATUS_OK:
        return tuple((name, NA) for name in names)
    only_start, only_end = row_presence(start, end)
    timers = ",".join(row.label for row in end.rows if is_local_timer(row))
    values = (len(end.rows), end.global_rows,
              start.malformed + end.malformed, only_start, only_end,
              wrap_count(start, end, cpus), reused_rows(start, end))
    return tuple(zip(names, [str(value) for value in values]
                     + [timers or NONE]))


def _soft_summary(start: Table, end: Table, cpus: Sequence[int]) -> Pairs:
    if start.status != STATUS_OK or end.status != STATUS_OK:
        return (("softirq_rows_malformed", NA), ("softirq_counter_wraps", NA))
    return (("softirq_rows_malformed", str(start.malformed + end.malformed)),
            ("softirq_counter_wraps", str(wrap_count(start, end, cpus))))


def _status(start: Table, end: Table) -> str:
    for table in (start, end):
        if table.status != STATUS_OK:
            return table.status
    return STATUS_OK


def build_report(start: Snapshot, end: Snapshot, names: Tuple[str, str],
                 cpus: Sequence[int], top: int) -> str:
    interval = (NA if start.t_us is None or end.t_us is None
                else format_seconds_3(end.t_us - start.t_us))
    pairs: Pairs = (
        ("tool", TOOL_NAME), ("tool_version", TOOL_VERSION),
        ("start_file", names[0]), ("end_file", names[1]),
        ("interval_s", interval), ("cpus", ",".join(str(c) for c in cpus)),
        ("irq_status", _status(start.irq, end.irq)),
        ("softirq_status", _status(start.soft, end.soft)))
    pairs += _irq_summary(start.irq, end.irq, cpus)
    for cpu in cpus:
        pairs += cpu_keys(start.irq, end.irq, cpu, top)
    pairs += _soft_summary(start.soft, end.soft, cpus)
    for cpu in cpus:
        pairs += softirq_keys(start.soft, end.soft, cpu)
    return "".join(f"{key}={value}\n" for key, value in pairs)


def parse_cpus(text: str) -> Tuple[int, ...]:
    """argparse type: "31,30" -> (30, 31)."""
    if not CPUS_ARG_RE.match(text):
        raise argparse.ArgumentTypeError(
            f"not a comma-separated list of CPU numbers: {text!r}")
    return tuple(sorted({int(part) for part in text.split(",")}))


def parse_top(text: str) -> int:
    """argparse type: an integer from MIN_TOP to MAX_TOP."""
    if not COUNT_RE.match(text) or not MIN_TOP <= int(text) <= MAX_TOP:
        raise argparse.ArgumentTypeError(
            f"--top must be {MIN_TOP} to {MAX_TOP}: {text!r}")
    return int(text)


def load_snapshot(path: str) -> Snapshot:
    """Raises OSError, or ValueError naming the file."""
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        text = handle.read()
    try:
        return parse_snapshot(text)
    except ValueError as error:
        raise ValueError(f"{os.path.basename(path)}: {error}") from error


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Interrupt and softirq deltas on the task CPUs.")
    parser.add_argument("start", help="irq_start.txt")
    parser.add_argument("end", help="irq_end.txt")
    parser.add_argument("--cpus", required=True, type=parse_cpus,
                        help="comma-separated CPU numbers, e.g. 31,30")
    parser.add_argument("--top", type=parse_top, default=DEFAULT_TOP,
                        help=f"top sources per CPU ({MIN_TOP}-{MAX_TOP})")
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:
        return EXIT_OK if stop.code == 0 else EXIT_USAGE
    try:
        start, end = load_snapshot(args.start), load_snapshot(args.end)
    except OSError as error:
        print(f"error: cannot read {os.path.basename(str(error.filename))}: "
              f"{error.strerror}", file=sys.stderr)
        return EXIT_ERROR
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_ERROR
    names = (os.path.basename(args.start), os.path.basename(args.end))
    sys.stdout.write(build_report(start, end, names, args.cpus, args.top))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
