# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Registrations from the timpani-n and timpani-o logs, per-thread deltas and
the text of placement.txt (bundle R runner, runner.md 3.9-3.10).

Log lines are matched with re.search, so a line may still carry the
runner's stamp ("<unix 6 decimals> <text>") and timpani-o's logger prefix.
Sources (ac9ba39): timpani-n/src/main.cpp:922-926 (TT registration),
main.cpp:1120-1125 (CBS registration), timpani-o/src/global_scheduler.cpp
:390-392 and :445-446 (placement lines). The placement patterns are
imported from o_log_stats.py, so result.txt and o_stats.txt use one
pattern.
"""

from __future__ import annotations

import re
from typing import (Callable, FrozenSet, List, Mapping, Optional, Sequence,
                    Tuple)

from o_log_stats import CBS_PLACEMENT_RE as O_CBS_CPU
from o_log_stats import TT_PLACEMENT_RE as O_TT_CPU
from r_config import Device
from r_place_cpus import format_cpu_list
from r_place_types import (ROLE_CBS, ROLE_FOREIGN, ROLE_TIMPANI_N, ROLE_TT,
                           Registrations, Snapshot, SnapshotCheck,
                           ThreadDelta, ThreadSample)

TT_REG = re.compile(
    r"\[main\] Registered task in BPF: tt_task (?:pid|tid)=(\d+) type=TT")
CBS_REG = re.compile(
    r"\[main\] Registered CBS task in BPF: cbs_task (?:pid|tid)=(\d+) "
    r"cpu=(\d+) budget=(\d+)us period=(\d+)us")
PLACEMENT_VERSION = 1
NA = "n/a"
NOT_JUDGED = "-"
DELTA_LABEL = "S1-S3"
NS_PER_MS = 1e6
FAILURE_SEPARATOR = ";"
NO_FAILURES = "none"

ExpectedFn = Callable[[str, str], Optional[FrozenSet[int]]]


def _last_int(pattern: "re.Pattern[str]", lines: Sequence[str],
              group: object) -> Tuple[Optional[int], int]:
    """Value of the last match and the number of distinct values."""
    values = [int(m.group(group)) for m in map(pattern.search, lines) if m]
    return (values[-1] if values else None), len(set(values))


def parse_registrations(n_lines: Sequence[str],
                        o_lines: Sequence[str]) -> Registrations:
    """Last match wins for each value; distinct counts over all matches."""
    n_tt_tid, tt_distinct = _last_int(TT_REG, n_lines, 1)
    n_cbs_tid, cbs_distinct = _last_int(CBS_REG, n_lines, 1)
    n_cbs_cpu, _ = _last_int(CBS_REG, n_lines, 2)
    o_tt_cpu, _ = _last_int(O_TT_CPU, o_lines, "cpu")
    o_cbs_cpu, _ = _last_int(O_CBS_CPU, o_lines, "cpu")
    return Registrations(n_tt_tid=n_tt_tid, n_cbs_tid=n_cbs_tid,
                         n_cbs_cpu=n_cbs_cpu, n_tt_tids_distinct=tt_distinct,
                         n_cbs_tids_distinct=cbs_distinct,
                         o_tt_cpu=o_tt_cpu, o_cbs_cpu=o_cbs_cpu)


def registered_tids_ok(reg: Registrations, roles: Mapping[str, int],
                       device: Device, with_cbs: bool,
                       with_tt: bool = True) -> bool:
    """Every task of the case registered once by its tid on its CPU; a
    case without the TT producer (E-l2only) has no TT part."""
    tt_ok = not with_tt or (reg.n_tt_tid is not None
                            and reg.n_tt_tid == roles.get(ROLE_TT)
                            and reg.n_tt_tids_distinct == 1
                            and reg.o_tt_cpu == device.tt_cpu)
    if not with_cbs:
        return tt_ok
    return (tt_ok and reg.n_cbs_tid is not None
            and reg.n_cbs_tid == roles.get(ROLE_CBS)
            and reg.n_cbs_tids_distinct == 1
            and reg.n_cbs_cpu == device.cbs_cpu
            and reg.o_cbs_cpu == device.cbs_cpu)


def _diff(last: Optional[int], first: Optional[int]) -> Optional[int]:
    if last is None or first is None:
        return None
    return last - first


def _ms(value: Optional[int]) -> Optional[float]:
    return None if value is None else value / NS_PER_MS


def _delta(first: ThreadSample, last: ThreadSample) -> ThreadDelta:
    return ThreadDelta(
        role=last.role, tid=last.tid, comm=last.comm,
        run_ms=_ms(_diff(last.run_ns, first.run_ns)),
        wait_ms=_ms(_diff(last.wait_ns, first.wait_ns)),
        slices=_diff(last.slices, first.slices),
        nr_migrations=_diff(last.nr_migrations, first.nr_migrations),
        nvcsw=_diff(last.nvcsw, first.nvcsw),
        nivcsw=_diff(last.nivcsw, first.nivcsw))


def deltas(first: Snapshot, last: Snapshot) -> Tuple[ThreadDelta, ...]:
    """Threads present in both snapshots (by tid), in the order of last."""
    by_tid = {thread.tid: thread for thread in first.threads}
    return tuple(_delta(by_tid[thread.tid], thread)
                 for thread in last.threads if thread.tid in by_tid)


def _text(value: object) -> str:
    if value is None:
        return NA
    if isinstance(value, float):
        return f"{value:.3f}"
    return str(value)


def _cpus(value: Optional[FrozenSet[int]]) -> str:
    return NA if value is None else format_cpu_list(value)


def _judgement(thread: ThreadSample,
               expected: Optional[FrozenSet[int]]) -> Tuple[str, str]:
    """The expected= and ok= values of one thread line."""
    if expected is None or thread.role == ROLE_FOREIGN:
        return NOT_JUDGED, NOT_JUDGED
    if thread.role == ROLE_TIMPANI_N:
        ok = thread.allowed is not None and not (thread.allowed & expected)
        return f"not:{format_cpu_list(expected)}", str(int(ok))
    return format_cpu_list(expected), str(int(thread.allowed == expected))


def _thread_line(thread: ThreadSample,
                 expected: Optional[FrozenSet[int]]) -> str:
    wanted, ok = _judgement(thread, expected)
    return (f"thread role={thread.role} pid={thread.pid} tid={thread.tid} "
            f"policy={_text(thread.policy)} "
            f"rt_priority={_text(thread.rt_priority)} "
            f"allowed={_cpus(thread.allowed)} expected={wanted} ok={ok} "
            f"last_cpu={_text(thread.last_cpu)} "
            f"nr_migrations={_text(thread.nr_migrations)} "
            f"nvcsw={_text(thread.nvcsw)} nivcsw={_text(thread.nivcsw)} "
            f"run_ns={_text(thread.run_ns)} wait_ns={_text(thread.wait_ns)} "
            f"slices={_text(thread.slices)} comm={thread.comm}")


def _check_line(check: SnapshotCheck, vanished: int) -> str:
    failures = FAILURE_SEPARATOR.join(check.failures) or NO_FAILURES
    return (f"check {check.label} ok={int(check.ok)} vanished={vanished} "
            f"failures={failures}")


def _delta_line(delta: ThreadDelta) -> str:
    return (f"delta {DELTA_LABEL} role={delta.role} tid={delta.tid} "
            f"run_ms={_text(delta.run_ms)} wait_ms={_text(delta.wait_ms)} "
            f"slices={_text(delta.slices)} "
            f"nr_migrations={_text(delta.nr_migrations)} "
            f"nvcsw={_text(delta.nvcsw)} nivcsw={_text(delta.nivcsw)} "
            f"comm={delta.comm}")


def format_placement(snapshots: Sequence[Snapshot],
                     checks: Sequence[SnapshotCheck], expected: ExpectedFn,
                     deltas: Sequence[ThreadDelta]) -> str:
    """Text of placement.txt; comm is always the last token of a line.

    expected(label, role) gives the allowed CPUs a thread must have, None
    for threads that are not judged, and for role timpani_n the CPUs it
    must NOT touch (the isolated set).
    """
    by_label = {check.label: check for check in checks}
    lines: List[str] = [f"placement_version={PLACEMENT_VERSION}"]
    for snap in snapshots:
        lines.append(f"snapshot {snap.label} t={snap.at_unix:.3f}")
        lines.extend(_thread_line(thread, expected(snap.label, thread.role))
                     for thread in snap.threads)
        if snap.label in by_label:
            lines.append(_check_line(by_label[snap.label], snap.vanished))
    lines.extend(_delta_line(delta) for delta in deltas)
    return "\n".join(lines) + "\n"
