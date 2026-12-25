# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Frozen records of the placement check of the bundle R runner
(runner.md 3.1, 3.5). Shared by r_place.py and r_place_report.py.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import FrozenSet, Optional, Tuple

ROLE_TT = "tt_task"
ROLE_CBS = "cbs_task"
ROLE_PRODUCER_MAIN = "producer_main"
ROLE_CONSUMER_MAIN = "consumer_main"
ROLE_CONSUMER_RX = "consumer_rx"
ROLE_PRODUCER_TX = "producer_tx"          # helper radar_tx (P1 sample)
ROLE_CONSUMER_LOG = "consumer_log"        # helper fcw_log (P1 sample)
ROLE_TIMPANI_N = "timpani_n"
ROLE_FOREIGN = "foreign"
ROLES = (ROLE_TT, ROLE_CBS, ROLE_PRODUCER_MAIN, ROLE_CONSUMER_MAIN,
         ROLE_CONSUMER_RX, ROLE_PRODUCER_TX, ROLE_CONSUMER_LOG)
TASK_ROLES = (ROLE_TT, ROLE_CBS)
PRODUCER_ROLES = (ROLE_TT, ROLE_PRODUCER_MAIN)
CONSUMER_ROLES = (ROLE_CBS, ROLE_CONSUMER_MAIN, ROLE_CONSUMER_RX)


@dataclass(frozen=True)
class ThreadId:
    tid: int
    comm: str


@dataclass(frozen=True)
class ThreadSample:
    role: str
    pid: int
    tid: int
    comm: str
    policy: Optional[int]
    rt_priority: Optional[int]
    allowed: Optional[FrozenSet[int]]
    last_cpu: Optional[int]
    nr_migrations: Optional[int]
    nvcsw: Optional[int]
    nivcsw: Optional[int]
    run_ns: Optional[int]
    wait_ns: Optional[int]
    slices: Optional[int]


@dataclass(frozen=True)
class Snapshot:
    label: str
    at_unix: float
    threads: Tuple[ThreadSample, ...]
    vanished: int


@dataclass(frozen=True)
class SnapshotCheck:
    label: str
    ok: bool
    failures: Tuple[str, ...]


@dataclass(frozen=True)
class Registrations:
    n_tt_tid: Optional[int]
    n_cbs_tid: Optional[int]
    n_cbs_cpu: Optional[int]
    n_tt_tids_distinct: int
    n_cbs_tids_distinct: int
    o_tt_cpu: Optional[int]
    o_cbs_cpu: Optional[int]


@dataclass(frozen=True)
class ThreadDelta:
    role: str
    tid: int
    comm: str
    run_ms: Optional[float]
    wait_ms: Optional[float]
    slices: Optional[int]
    nr_migrations: Optional[int]
    nvcsw: Optional[int]
    nivcsw: Optional[int]


@dataclass(frozen=True)
class MoveResult:
    role: str
    tid: int
    cpus: FrozenSet[int]
    error: Optional[str]
