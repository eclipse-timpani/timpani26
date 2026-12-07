# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
The expected numbers of series E (feature 008 P1, code 1678138), derived
from the evttask options of a case and from the rules of the code. Pure
functions; r_summary_e.py compares the run against them.

Rules used (file:line at 1678138):
- evttask.c:226-233 next_due: the start of a period is never less than
  one period after the start of the one before; whole periods missed by
  a stalled poster are skipped and counted in poster_skipped. So at most
  burst posts start in each period. A late wake shorter than P is not
  counted: the next period starts P after the late start (evttask.c:
  230-232), so these delays add up. In a time L at least
  floor((L - W) / P) - poster_skipped - 1 whole periods fall, W = the sum
  of the uncounted delays. posts_min takes W <= E_STAMP_TOL_S (shared
  with the stamp error): a mean delay of at most about 0.41 ms per period
  at P = 25 ms over 30 s, 0.66 ms at 40 ms. The code does not bound W;
  evt_posts_margin (arrivals - posts_min) records the margin.
- timpani_evt_shm_proto.h:249-263 count_arrival: an arrival (accepted,
  full or revoked) is a MIT violation when t_arr - last < MIT (tolerance
  0, timpani_evt_shm.h:38). The first post of a period comes more than
  MIT after the last post of the period before (P - burst span > MIT, see
  NOTES), the others of a burst come burst_gap_us apart (< MIT). So in
  the periods with A arrivals in all, violations V = A - (number of
  periods with an arrival), and that number lies in [ceil(A/b),
  ceil(A/b) + 1] (only the first and the last period can be partial).
- timpani_evt_shm_proto.h:267-285 reserve: a post finds the queue of
  TIMPANI_EVT_QDEPTH = 8 records full -> E_FULL and cnt.overflow + 1.
- evttask.c:321-333 run_job: a Job burns work_us (or slow_work_us) of
  thread CPU time, so its wall time is at least that; one with more CPU
  time than D ends after its deadline and is a miss.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping, Optional, Tuple

US_PER_S = 1_000_000
# r_data/wl_both.yaml cbs_task: deadline 5000 us, period 18000 us,
# max_dmiss 2 (-> CbsConfig.current_limit, global_scheduler.cpp:733).
E_DEADLINE_US = 5000
E_PERIOD_US = 18000
E_DMISS_LIMIT = 2
QDEPTH = 8                       # timpani_evt_shm.h:33
# Stamps of the runner are read times: they come at or after the line was
# written. The tolerance only shrinks the time a lower bound uses (and
# widens the one of an upper bound), for a wall clock step or a reader
# that lagged.
E_STAMP_TOL_S = 0.5
# After a SIGINT the poster can finish the burst it is in; an upper bound
# on posts therefore allows one more period.
SIGINT_PERIODS = 1


@dataclass(frozen=True)
class EvtArgs:
    period_us: int
    work_us: int
    burst: int
    burst_gap_us: int
    slow_every: int
    slow_work_us: int


DEFAULTS = (("period-us", 10000), ("work-us", 1000), ("burst", 1),
            ("burst-gap-us", 0), ("slow-every", 0), ("slow-work-us", 0))


def parse_args(argv: Tuple[str, ...]) -> EvtArgs:
    """The numeric evttask options of a case (evttask.c defaults)."""
    given: Mapping[str, str] = dict(zip(argv[0::2], argv[1::2]))
    values = {name: int(given.get(f"--{name}", default))
              for name, default in DEFAULTS}
    return EvtArgs(values["period-us"], values["work-us"], values["burst"],
                   values["burst-gap-us"], values["slow-every"],
                   values["slow-work-us"])


def whole_periods(seconds: float, period_us: int, skipped: int) -> int:
    """Periods of the poster that surely fall in a time of seconds."""
    periods = math.floor((seconds - E_STAMP_TOL_S) * US_PER_S / period_us)
    return max(0, periods - skipped - 1)


def posts_min(args: EvtArgs, seconds: float, skipped: int) -> int:
    """Posts that surely come in a time of seconds (every whole period
    brings a full burst)."""
    return args.burst * whole_periods(seconds, args.period_us, skipped)


def posts_max(args: EvtArgs, seconds: float) -> int:
    """Posts that can come at most in a time of seconds."""
    periods = math.floor((seconds + E_STAMP_TOL_S) * US_PER_S /
                         args.period_us)
    return args.burst * (periods + 1 + SIGINT_PERIODS)


def mit_range(args: EvtArgs, arrivals: int) -> Tuple[int, int]:
    """[low, high] of the MIT violations for that many arrivals."""
    if args.burst <= 1 or arrivals == 0:
        return 0, 0
    periods = math.ceil(arrivals / args.burst)
    return max(0, arrivals - periods - 1), arrivals - periods


def sure_misses(args: EvtArgs, received: int) -> int:
    """Jobs whose CPU time alone exceeds D, so they surely miss."""
    if args.work_us > E_DEADLINE_US:
        return received
    if args.slow_every and args.slow_work_us > E_DEADLINE_US:
        return received // args.slow_every
    return 0


def accepted_max(args: EvtArgs, seconds: float) -> int:
    """Events that can be accepted at most while posts come for seconds:
    the Jobs the worker can start in that time (each takes work_us of
    wall time at least), one more running, and a full queue at the end."""
    jobs = math.floor((seconds + E_STAMP_TOL_S) * US_PER_S / args.work_us)
    return jobs + 1 + QDEPTH


def to_float(text: Optional[str]) -> Optional[float]:
    try:
        return None if text is None else float(text)
    except ValueError:
        return None
