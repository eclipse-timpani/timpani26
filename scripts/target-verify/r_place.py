# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Thread placement of the bundle R runner: thread discovery and roles, the
moves of tt_task and cbs_task, snapshots of /proc, the expected CPU lists
per layout and the check behind placement_S<k>_ok (runner.md section 3,
design C).

The runner places the example applications through r_place_exec.py
(cgroup t26r, then the CPU of the unregistered threads), then moves
tt_task and cbs_task to the task CPUs, all before timpani-n starts.
timpani-n changes no affinity when it registers a task (timpani-n/src/
main.cpp:916-948, 1040-1125 at ac9ba39), so the expected lists hold from
S0 to S3; the one exception is cbs_task in S3 of R5 and E-stop
(STOP_CASES): the recovery STOP gives it a full mask (main.cpp:659-665;
main.cpp:731 at 1678138), which the kernel clips to the cpuset.

Every OS access goes through a path parameter (the proc root) or an
injected function (setaffinity), so the tests run on a fake tree.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import (Callable, Dict, FrozenSet, List, Mapping, Optional,
                    Sequence, Tuple)

from r_config import (APP_FCW, CONSUMER_SPECS, POLICY_SCHED_EXT,
                      PRODUCER_OPTIONAL, PRODUCER_THREADS,
                      STOP_CASES, Case, Device, Layout, task_cpus)
from r_place_cpus import format_cpu_list, join_and_pin, parse_cpu_list
from r_place_proc import (list_pids, list_tids, read_comm,
                          read_nr_migrations, read_schedstat,
                          read_stat_fields, read_status_fields)
from r_place_report import deltas
from r_place_types import (CONSUMER_ROLES, PRODUCER_ROLES, ROLE_CBS,
                           ROLE_CONSUMER_LOG, ROLE_CONSUMER_MAIN,
                           ROLE_CONSUMER_RX, ROLE_FOREIGN,
                           ROLE_PRODUCER_MAIN, ROLE_PRODUCER_TX,
                           ROLE_TIMPANI_N, ROLE_TT, ROLES, TASK_ROLES,
                           MoveResult,
                           Registrations, Snapshot, SnapshotCheck,
                           ThreadDelta, ThreadId, ThreadSample)

__all__ = (
    "parse_cpu_list", "format_cpu_list", "join_and_pin", "threads_of",
    "thread_set_matches", "producer_roles", "consumer_roles",
    "task_move_cpus", "move_tasks", "take_snapshot", "expected_allowed",
    "check_snapshot", "placement_keys", "deltas", "ROLES", "ThreadId",
    "ThreadSample", "Snapshot", "SnapshotCheck", "ThreadDelta", "MoveResult",
    "PRODUCER_THREADS", "PRODUCER_OPTIONAL",
)

R5_FULL_MASK_LABEL = "S3"
LABELS = ("S0", "S1", "S2", "S3")
LABELS_WITH_TABLE = ("S1", "S2", "S3")
NA = "n/a"
MS_DECIMALS_FORMAT = "{:.3f}"
NS_PER_MS = 1e6
UNREGISTERED_CBS = "cbs"
UNREGISTERED_TT = "tt"
UNREGISTERED_EXTRA = "extra"
UNREGISTERED_ISOLATED = "isolated"
Ours = Mapping[str, Tuple[int, int]]


# ------------------------------------------------- discovery and roles

def threads_of(proc: Path, pid: int) -> Tuple[ThreadId, ...]:
    """Every thread of pid with its comm, by tid; vanished ones skipped."""
    found: List[ThreadId] = []
    for tid in list_tids(proc, pid):
        comm = read_comm(proc / str(pid) / "task" / str(tid))
        if comm is not None:
            found.append(ThreadId(tid, comm))
    return tuple(found)


def thread_set_matches(threads: Sequence[ThreadId],
                       expected: Sequence[Tuple[str, int]],
                       optional: Sequence[Tuple[str, int]] = ()) -> bool:
    """Multiset equality of the comms with the (comm, count) pairs, with
    or without the optional ones (the helper threads of the P1 sample
    exist only in the new tree)."""
    found = Counter(t.comm for t in threads)
    base = Counter(dict(expected))
    return found == base or found == base + Counter(dict(optional))


def _require(threads: Sequence[ThreadId], expected: Sequence[Tuple[str, int]],
             pid: int, main_comm: str,
             optional: Sequence[Tuple[str, int]] = ()) -> None:
    comms = {t.tid: t.comm for t in threads}
    if not thread_set_matches(threads, expected, optional) or \
            comms.get(pid) != main_comm:
        found = ",".join(f"{t.tid}:{t.comm}" for t in threads) or "none"
        raise ValueError(f"threads of pid {pid} are {found}")


def _tid_named(threads: Sequence[ThreadId], comm: str, pid: int) -> int:
    return next(t.tid for t in threads if t.comm == comm and t.tid != pid)


def _helper_role(threads: Sequence[ThreadId], optional: Sequence[
        Tuple[str, int]], role: str, pid: int) -> Mapping[str, int]:
    """{role: tid} of the helper thread if the process has one, else {}."""
    comms = {comm for comm, _ in optional}
    tids = [t.tid for t in threads if t.comm in comms and t.tid != pid]
    return {role: tids[0]} if tids else {}


def producer_roles(pid: int, threads: Sequence[ThreadId]) -> Mapping[str, int]:
    """{"producer_main": pid, "tt_task": tid} and "producer_tx" for the
    helper radar_tx if present; ValueError on another set."""
    _require(threads, PRODUCER_THREADS, pid, PRODUCER_THREADS[0][0],
             PRODUCER_OPTIONAL)
    return {ROLE_PRODUCER_MAIN: pid,
            ROLE_TT: _tid_named(threads, ROLE_TT, pid),
            **_helper_role(threads, PRODUCER_OPTIONAL, ROLE_PRODUCER_TX,
                           pid)}


def consumer_roles(pid: int, threads: Sequence[ThreadId],
                   app: str = APP_FCW) -> Mapping[str, int]:
    """Main, rx and cbs_task tids, and "consumer_log" for the helper
    fcw_log if present. rx is the other fcw_consumer thread of the FCW
    consumer, or the evt_poster thread of evttask."""
    spec = CONSUMER_SPECS[app]
    _require(threads, spec.threads, pid, spec.main_comm, spec.optional)
    return {ROLE_CONSUMER_MAIN: pid,
            ROLE_CONSUMER_RX: _tid_named(threads, spec.rx_comm, pid),
            ROLE_CBS: _tid_named(threads, ROLE_CBS, pid),
            **_helper_role(threads, spec.optional, ROLE_CONSUMER_LOG, pid)}


# ---------------------------------------------------------------- moves

def task_move_cpus(device: Device, open2_pair: bool,
                   role: str) -> FrozenSet[int]:
    if open2_pair:
        return task_cpus(device)
    if role == ROLE_TT:
        return frozenset({device.tt_cpu})
    if role == ROLE_CBS:
        return frozenset({device.cbs_cpu})
    raise ValueError(f"no task CPUs for role {role}")


def move_tasks(roles: Mapping[str, int], device: Device, layout: Layout,
               open2_pair: bool,
               setaffinity: Callable[[int, FrozenSet[int]], None]
               ) -> Tuple[MoveResult, ...]:
    """Move tt_task and cbs_task (those present) to their task CPUs."""
    if not layout.moves:
        return ()
    results: List[MoveResult] = []
    for role in TASK_ROLES:
        if role not in roles:
            continue
        cpus = task_move_cpus(device, open2_pair, role)
        error: Optional[str] = None
        try:
            setaffinity(roles[role], cpus)
        except OSError as exc:
            error = exc.strerror or str(exc)
        results.append(MoveResult(role, roles[role], cpus, error))
    return tuple(results)


# ------------------------------------------------------------ snapshots

def _sample(proc: Path, role: str, pid: int, tid: int
            ) -> Optional[ThreadSample]:
    """One thread, or None if it vanished before it could be read."""
    task_dir = proc / str(pid) / "task" / str(tid)
    comm = read_comm(task_dir)
    stat = read_stat_fields(task_dir)
    status = read_status_fields(task_dir)
    if comm is None or stat is None or status is None:
        return None
    schedstat = read_schedstat(task_dir)
    switches = status.nvcsw + status.nivcsw
    if schedstat == (0, 0, 0) and switches > 0:
        schedstat = None            # sched_info accounting off: not measured
    run_ns, wait_ns, slices = schedstat if schedstat else (None, None, None)
    return ThreadSample(
        role=role, pid=pid, tid=tid, comm=comm, policy=stat.policy,
        rt_priority=stat.rt_priority, allowed=status.allowed,
        last_cpu=stat.last_cpu, nr_migrations=read_nr_migrations(task_dir),
        nvcsw=status.nvcsw, nivcsw=status.nivcsw, run_ns=run_ns,
        wait_ns=wait_ns, slices=slices)


def _foreign(proc: Path, skip_pids: FrozenSet[int], skip_tids: FrozenSet[int],
             watched_cpus: FrozenSet[int]) -> Tuple[List[ThreadSample], int]:
    found: List[ThreadSample] = []
    vanished = 0
    for pid in list_pids(proc):
        if pid in skip_pids:
            continue
        for tid in list_tids(proc, pid):
            if tid in skip_tids:
                continue
            status = read_status_fields(proc / str(pid) / "task" / str(tid))
            if status is not None and not status.allowed & watched_cpus:
                continue            # cheap filter before the full read
            thread = _sample(proc, ROLE_FOREIGN, pid, tid)
            if thread is None:
                vanished += 1
            elif thread.allowed & watched_cpus:
                found.append(thread)
    return sorted(found, key=lambda t: t.tid), vanished


def take_snapshot(proc: Path, label: str, at_unix: float, ours: Ours,
                  n_pid: Optional[int],
                  watched_cpus: FrozenSet[int]) -> Snapshot:
    """Ours (ROLES order), then timpani-n threads, then foreign threads
    allowed on a watched CPU (by tid)."""
    listed = [(role, ours[role]) for role in ROLES if role in ours]
    if n_pid is not None:
        listed += [(ROLE_TIMPANI_N, (n_pid, tid))
                   for tid in list_tids(proc, n_pid)]
    samples = [_sample(proc, role, pid, tid) for role, (pid, tid) in listed]
    kept = [s for s in samples if s is not None]
    skip_pids = frozenset({n_pid} if n_pid is not None else set())
    skip_tids = frozenset(tid for _, (_, tid) in listed)
    foreign, foreign_vanished = _foreign(proc, skip_pids, skip_tids,
                                         watched_cpus)
    return Snapshot(label=label, at_unix=at_unix,
                    threads=tuple(kept + foreign),
                    vanished=len(samples) - len(kept) + foreign_vanished)


# ------------------------------------------------- expected and check

def _unregistered_cpus(device: Device, layout: Layout) -> FrozenSet[int]:
    kind = layout.unregistered
    if kind == UNREGISTERED_CBS:
        return frozenset({device.cbs_cpu})
    if kind == UNREGISTERED_TT:
        return frozenset({device.tt_cpu})
    if kind == UNREGISTERED_ISOLATED:
        return device.isolated_cpus
    if kind == UNREGISTERED_EXTRA and device.extra_cpu is not None:
        return frozenset({device.extra_cpu})
    raise ValueError(f"layout {layout.name} is not possible on device "
                     f"{device.device_id}")


def expected_allowed(device: Device, layout: Layout, case_name: str,
                     label: str, role: str,
                     open2_pair: bool) -> FrozenSet[int]:
    unregistered = _unregistered_cpus(device, layout)
    if role not in ROLES:
        raise ValueError(f"role {role} has no expected CPUs")
    if role not in TASK_ROLES:
        return unregistered
    if not layout.moves:
        return device.isolated_cpus
    if case_name in STOP_CASES and (label, role) == (R5_FULL_MASK_LABEL,
                                                     ROLE_CBS):
        return device.isolated_cpus
    return task_move_cpus(device, open2_pair, role)


def _rule_present(present: Mapping[str, ThreadSample],
                  consumer_expected: bool,
                  producer_expected: bool = True) -> List[str]:
    needed = (PRODUCER_ROLES if producer_expected else ()) + \
        (CONSUMER_ROLES if consumer_expected else ())
    return [f"{role} missing" for role in ROLES
            if role in needed and role not in present]


def _rule_allowed(present: Mapping[str, ThreadSample], device: Device,
                  layout: Layout, case: Case, label: str,
                  open2_pair: bool) -> List[str]:
    failures: List[str] = []
    for role, thread in present.items():
        wanted = expected_allowed(device, layout, case.name, label, role,
                                  open2_pair)
        if thread.allowed is None:
            failures.append(f"{role} allowed={NA}")
        elif thread.allowed != wanted:
            failures.append(f"{role} allowed={format_cpu_list(thread.allowed)}"
                            f" expected={format_cpu_list(wanted)}")
    return failures


def _rule_policy(present: Mapping[str, ThreadSample], case: Case,
                 label: str) -> List[str]:
    if label not in LABELS_WITH_TABLE:
        return []
    failures: List[str] = []
    for role in TASK_ROLES:
        thread = present.get(role)
        if thread is None or thread.policy == POLICY_SCHED_EXT:
            continue
        if case.name in STOP_CASES and (label, role) == (
                R5_FULL_MASK_LABEL, ROLE_CBS):
            continue                 # after the STOP: recorded only
        failures.append(f"{role} policy={thread.policy} "
                        f"expected={POLICY_SCHED_EXT}")
    return failures


def _timpani_n_failure(thread: ThreadSample,
                       isolated: FrozenSet[int]) -> Optional[str]:
    if thread.allowed is None:
        return f"{ROLE_TIMPANI_N} tid={thread.tid} allowed={NA}"
    if thread.allowed & isolated:
        return (f"{ROLE_TIMPANI_N} tid={thread.tid} "
                f"allowed={format_cpu_list(thread.allowed)} touches isolated")
    return None


def _rule_timpani_n(snapshot: Snapshot, device: Device) -> List[str]:
    if snapshot.label not in LABELS_WITH_TABLE:
        return []
    n_threads = [t for t in snapshot.threads if t.role == ROLE_TIMPANI_N]
    if not n_threads:
        return [f"{ROLE_TIMPANI_N} missing"]
    failures = [_timpani_n_failure(t, device.isolated_cpus)
                for t in n_threads]
    return [failure for failure in failures if failure is not None]


def check_snapshot(snapshot: Snapshot, device: Device, layout: Layout,
                   case: Case, open2_pair: bool,
                   consumer_expected: bool) -> SnapshotCheck:
    """Rules 1-4 of runner.md 3.8; foreign threads are never judged."""
    present = {t.role: t for t in snapshot.threads if t.role in ROLES}
    failures = (_rule_present(present, consumer_expected, case.producer)
                + _rule_allowed(present, device, layout, case,
                                snapshot.label, open2_pair)
                + _rule_policy(present, case, snapshot.label)
                + _rule_timpani_n(snapshot, device))
    return SnapshotCheck(snapshot.label, not failures, tuple(failures))


# ----------------------------------------------------------------- keys

def _text(value: Optional[object]) -> str:
    return NA if value is None else str(value)


def _flag(value: Optional[bool]) -> str:
    return NA if value is None else str(int(value))


def _role_value(snaps: Mapping[str, Snapshot], label: str, role: str,
                attribute: str) -> Optional[int]:
    snap = snaps.get(label)
    if snap is None:
        return None
    thread = next((t for t in snap.threads if t.role == role), None)
    return None if thread is None else getattr(thread, attribute)


def _last_cpu_ok(snaps: Mapping[str, Snapshot], device: Device
                 ) -> Optional[bool]:
    """A known wrong CPU gives False; otherwise a missing value gives None."""
    values = [_role_value(snaps, label, ROLE_TT, "last_cpu")
              for label in LABELS_WITH_TABLE]
    if any(v is not None and v != device.tt_cpu for v in values):
        return False
    return None if None in values else True


def _migrations_delta(snaps: Mapping[str, Snapshot], role: str
                      ) -> Optional[int]:
    first = _role_value(snaps, "S1", role, "nr_migrations")
    last = _role_value(snaps, "S3", role, "nr_migrations")
    return None if first is None or last is None else last - first


def _foreign_run_ms(snaps: Mapping[str, Snapshot]) -> str:
    if "S1" not in snaps or "S3" not in snaps:
        return NA
    first = {t.tid: t.run_ns for t in snaps["S1"].threads
             if t.role == ROLE_FOREIGN and t.run_ns is not None}
    pairs = [(first[t.tid], t.run_ns) for t in snaps["S3"].threads
             if t.role == ROLE_FOREIGN and t.run_ns is not None
             and t.tid in first]
    if not pairs:
        return NA
    total_ns = sum(last - start for start, last in pairs)
    return MS_DECIMALS_FORMAT.format(total_ns / NS_PER_MS)


def _foreign_count(snaps: Mapping[str, Snapshot], label: str) -> str:
    snap = snaps.get(label)
    if snap is None:
        return NA
    return str(sum(1 for t in snap.threads if t.role == ROLE_FOREIGN))


def placement_keys(checks: Sequence[SnapshotCheck],
                   snapshots: Sequence[Snapshot], reg: Registrations,
                   reg_ok: bool, device: Device
                   ) -> Tuple[Tuple[str, str], ...]:
    """The placement keys of result.txt, in the order of runner.md 3.10."""
    oks: Dict[str, bool] = {c.label: c.ok for c in checks}
    snaps = {s.label: s for s in snapshots}
    keys = [(f"placement_{label}_ok", _flag(oks.get(label)))
            for label in LABELS]
    keys += [("registered_tids_ok", _flag(reg_ok)),
             ("n_tt_tid", _text(reg.n_tt_tid)),
             ("n_cbs_tid", _text(reg.n_cbs_tid)),
             ("n_cbs_cpu", _text(reg.n_cbs_cpu)),
             ("o_tt_cpu", _text(reg.o_tt_cpu)),
             ("o_cbs_cpu", _text(reg.o_cbs_cpu))]
    for role in TASK_ROLES:
        keys += [(f"{role}_last_cpu_{label}",
                  _text(_role_value(snaps, label, role, "last_cpu")))
                 for label in LABELS]
    keys.append(("tt_task_last_cpu_ok", _flag(_last_cpu_ok(snaps, device))))
    keys += [(f"{role}_migrations_delta",
              _text(_migrations_delta(snaps, role))) for role in TASK_ROLES]
    keys += [(f"foreign_threads_{label}", _foreign_count(snaps, label))
             for label in LABELS]
    keys.append(("foreign_run_ms_S1_S3", _foreign_run_ms(snaps)))
    return tuple(keys)
