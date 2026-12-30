#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
New sched_ext kernel log lines and sched_ext event counters of one run.

Inputs are environment reports written by env_report.sh at fixed moments of
a run: before any process starts, at T0+60 s (running), at the window end,
and after the stop path. The tool reads two sections of them:

    "== kernel log =="       env_report.sh report_kernel_log: the latest 60
                             dmesg lines that contain "sched_ext", indented
                             by two spaces, with the markers
                             "(N earlier not listed)", "(no sched_ext line)",
                             "(not available: ...)", "(failed, exit N) ..."
    "== kernel settings =="  the line "sched_ext_events:" and its indented
                             "SCX_EV_<NAME> <value>" lines (the file
                             /sys/kernel/sched_ext/root/events)

The new lines between two reports are the lines after the last line of the
earlier report, found by exact text in the later one; when that line is not
listed any more, the new lines cannot be known and are "n/a". The section
holds only sched_ext lines, so other kernel messages are not visible here.

Output: key=value lines; "n/a" where a value cannot be computed.
Exit 0 report, 1 unreadable file or not an environment report, 2 usage.

Usage:
    kmsg_delta.py env_before.txt env_end.txt [env_running.txt]
                  [--after env_after.txt]
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from app_log_stats import read_lines

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2

NA = "n/a"
NONE = "none"
TOOL_NAME = "kmsg_delta"
TOOL_VERSION = "1"

SECTION_RE = re.compile(r"^== (.+) ==$")
KERNEL_LOG = "kernel log"
SETTINGS = "kernel settings"
INDENT = "  "
EARLIER_RE = re.compile(r"^\((\d+) earlier not listed\)$")
NO_LINE = "(no sched_ext line)"
NOT_AVAILABLE_PREFIX = "(not available"
FAILED_PREFIX = "(failed, exit"
EVENTS_LABEL = "sched_ext_events:"
EVENT_NAME_RE = re.compile(r"^SCX_EV_[A-Z0-9_]+$")
EVENT_VALUE_RE = re.compile(r"^[0-9]+$")
EVENT_PREFIX = "SCX_EV_"
DESIGN_EVENT = "SCX_EV_ENQ_SKIP_MIGRATION_DISABLED"
ENABLED_RE = re.compile(r'BPF scheduler "[^"]*" enabled')
DISABLED_RE = re.compile(r'BPF scheduler "[^"]*" disabled \((?P<reason>[^)]*)\)')
STALL_TEXT = "runnable task stall"
NORMAL_DISABLE_REASON = "unregistered from user space"
NEW_LINE_LIST_LIMIT = 20

STATUS_OK = "ok"
STATUS_NOT_GIVEN = "not_given"

Pairs = Tuple[Tuple[str, str], ...]


@dataclass(frozen=True)
class KernelLog:
    status: str                   # ok, not_available, failed, empty, no_section
    earlier: int                  # lines not listed before the listed ones
    lines: Tuple[str, ...]        # listed lines without the indent


@dataclass(frozen=True)
class Events:
    status: str                   # ok, not_available, malformed, no_line,
    values: Tuple[Tuple[str, int], ...]  # no_section, not_given
    malformed: int


@dataclass(frozen=True)
class Report:
    log: KernelLog
    events: Events


def sections(lines: Sequence[str]) -> Dict[str, Tuple[str, ...]]:
    """Lines of each "== name ==" section; the first section of a name wins."""
    starts = [(index, match.group(1)) for index, match
              in enumerate(SECTION_RE.match(line) for line in lines) if match]
    ends = [index for index, _ in starts[1:]] + [len(lines)]
    found: Dict[str, Tuple[str, ...]] = {}
    for (start, name), end in zip(starts, ends):
        if name not in found:
            found[name] = tuple(lines[start + 1:end])
    return found


def parse_kernel_log(section: Optional[Tuple[str, ...]]) -> KernelLog:
    if section is None:
        return KernelLog("no_section", 0, ())
    listed = tuple(line[len(INDENT):] for line in section
                   if line.startswith(INDENT))
    if not listed:
        return KernelLog("empty", 0, ())
    first = listed[0]
    if first == NO_LINE:
        return KernelLog(STATUS_OK, 0, ())
    if first.startswith(NOT_AVAILABLE_PREFIX):
        return KernelLog("not_available", 0, ())
    if first.startswith(FAILED_PREFIX):
        return KernelLog("failed", 0, ())
    match = EARLIER_RE.match(first)
    if match:
        return KernelLog(STATUS_OK, int(match.group(1)), listed[1:])
    return KernelLog(STATUS_OK, 0, listed)


def _event_block(section: Tuple[str, ...], start: int) -> Events:
    values: List[Tuple[str, int]] = []
    malformed = 0
    for line in section[start + 1:]:
        if not line.startswith(INDENT):
            break
        tokens = line.split()
        if (len(tokens) == 2 and EVENT_NAME_RE.match(tokens[0])
                and EVENT_VALUE_RE.match(tokens[1])):
            values.append((tokens[0], int(tokens[1])))
        else:
            malformed += 1
    return Events(STATUS_OK, tuple(values), malformed)


def parse_events(section: Optional[Tuple[str, ...]]) -> Events:
    if section is None:
        return Events("no_section", (), 0)
    for index, line in enumerate(section):
        if not line.startswith(EVENTS_LABEL):
            continue
        rest = line[len(EVENTS_LABEL):].strip()
        if not rest:
            return _event_block(section, index)
        status = ("not_available" if rest.startswith(NOT_AVAILABLE_PREFIX)
                  else "malformed")
        return Events(status, (), 0)
    return Events("no_line", (), 0)


def new_lines(earlier: KernelLog,
              later: KernelLog) -> Optional[Tuple[str, ...]]:
    """Lines of `later` after the last line of `earlier`; None if unknown."""
    if earlier.status != STATUS_OK or later.status != STATUS_OK:
        return None
    if not earlier.lines:
        return later.lines if later.earlier == 0 else None
    last = earlier.lines[-1]
    for index in range(len(later.lines) - 1, -1, -1):
        if later.lines[index] == last:
            return later.lines[index + 1:]
    return None


def _disabled_reasons(lines: Tuple[str, ...]) -> Tuple[str, ...]:
    matches = (DISABLED_RE.search(line) for line in lines)
    return tuple(match.group("reason") for match in matches if match)


def delta_keys(new: Optional[Tuple[str, ...]]) -> Pairs:
    """kmsg_new_* keys for the pair before -> end."""
    names = ("kmsg_new_lines", "kmsg_new_sched_ext", "kmsg_new_enabled",
             "kmsg_new_disabled", "kmsg_new_disabled_abnormal",
             "kmsg_new_stall")
    if new is None:
        return tuple((name, NA) for name in names) + (
            ("kmsg_new_lines_not_listed", NA),)
    reasons = _disabled_reasons(new)
    values = (len(new), len(new),
              sum(1 for line in new if ENABLED_RE.search(line)),
              len(reasons),
              sum(1 for reason in reasons if reason != NORMAL_DISABLE_REASON),
              sum(1 for line in new if STALL_TEXT in line))
    listed = tuple((f"kmsg_new_line_{index}", line) for index, line
                   in enumerate(new[:NEW_LINE_LIST_LIMIT], start=1))
    not_listed = max(0, len(new) - NEW_LINE_LIST_LIMIT)
    return (tuple(zip(names, (str(value) for value in values))) + listed
            + (("kmsg_new_lines_not_listed", str(not_listed)),))


def after_keys(new: Optional[Tuple[str, ...]]) -> Pairs:
    """kmsg_after_* keys for the pair end -> after."""
    if new is None:
        return (("kmsg_after_new_lines", NA), ("kmsg_after_new_disabled", NA),
                ("kmsg_after_disable_reason", NA))
    reasons = _disabled_reasons(new)
    return (("kmsg_after_new_lines", str(len(new))),
            ("kmsg_after_new_disabled", str(len(reasons))),
            ("kmsg_after_disable_reason", reasons[-1] if reasons else NONE))


def _event_value(events: Events, name: str) -> str:
    if events.status != STATUS_OK:
        return NA
    values = dict(events.values)
    return str(values[name]) if name in values else NA


def event_keys(running: Events, end: Events) -> Pairs:
    names = {name for name, _ in running.values + end.values}
    others = sorted(names - {DESIGN_EVENT})
    pairs: List[Tuple[str, str]] = [
        ("scx_events_running_status", running.status),
        ("scx_events_end_status", end.status),
        ("scx_events_malformed_lines", str(running.malformed + end.malformed)),
    ]
    for name in [DESIGN_EVENT] + others:
        short = name[len(EVENT_PREFIX):].lower()
        pairs.append((f"scx_ev_{short}_running", _event_value(running, name)))
        pairs.append((f"scx_ev_{short}_end", _event_value(end, name)))
    return tuple(pairs)


def _total(log: KernelLog) -> str:
    return str(log.earlier + len(log.lines)) if log.status == STATUS_OK else NA


def format_report(pairs: Sequence[Tuple[str, str]]) -> str:
    return "".join(f"{key}={value}\n" for key, value in pairs)


def load_report(path: str) -> Report:
    """Parse one environment report. Raises OSError or ValueError."""
    found = sections(read_lines(path))
    if KERNEL_LOG not in found and SETTINGS not in found:
        raise ValueError(f"{os.path.basename(path)}: no '{KERNEL_LOG}' and "
                         f"no '{SETTINGS}' section")
    return Report(parse_kernel_log(found.get(KERNEL_LOG)),
                  parse_events(found.get(SETTINGS)))


def _name(path: Optional[str]) -> str:
    return NONE if path is None else os.path.basename(path)


def build_report(before: Report, end: Report, running: Optional[Report],
                 after: Optional[Report], names: Tuple[str, ...]) -> str:
    """names: base names of before, end, running, after."""
    file_keys = ("before_file", "end_file", "running_file", "after_file")
    after_new = None if after is None else new_lines(end.log, after.log)
    running_events = (Events(STATUS_NOT_GIVEN, (), 0) if running is None
                      else running.events)
    return format_report(
        (("tool", TOOL_NAME), ("tool_version", TOOL_VERSION))
        + tuple(zip(file_keys, names))
        + (("kmsg_status_before", before.log.status),
           ("kmsg_status_end", end.log.status),
           ("kmsg_total_before", _total(before.log)),
           ("kmsg_total_end", _total(end.log)))
        + delta_keys(new_lines(before.log, end.log))
        + (("kmsg_status_after",
            STATUS_NOT_GIVEN if after is None else after.log.status),)
        + after_keys(after_new)
        + event_keys(running_events, end.events))


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="New sched_ext kernel log lines and event counters.")
    parser.add_argument("before", help="env_before.txt")
    parser.add_argument("end", help="env_end.txt")
    parser.add_argument("running", nargs="?", help="env_running.txt")
    parser.add_argument("--after", help="env_after.txt")
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:
        return EXIT_OK if stop.code == 0 else EXIT_USAGE
    paths = (args.before, args.end, args.running, args.after)
    try:
        loaded = tuple(None if path is None else load_report(path)
                       for path in paths)
    except OSError as error:
        print(f"error: cannot read {os.path.basename(str(error.filename))}: "
              f"{error.strerror}", file=sys.stderr)
        return EXIT_ERROR
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_ERROR
    before, end, running, after = loaded
    sys.stdout.write(build_report(before, end, running, after,
                                  tuple(_name(path) for path in paths)))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
