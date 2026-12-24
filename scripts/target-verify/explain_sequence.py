# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Checks over the whole list of explain-mode step records of one scenario.

rec_schema.py checks each record alone. A set of records that are each
valid can still contradict each other (a done of a Job that was never
posted, a deadline step away from the deadline); explain_view.py would then
draw a page that disagrees with its own table. sequence_error() finds the
first such contradiction (timpani-n/tests/explain/README.md):

  - posts create Jobs 1, 2, ... in order; every job and step_job names a
    Job posted at or before that step, and abs_deadline_us equals the one of
    its post;
  - a deadline step lies at its Job's absolute deadline, at most once per
    Job, and only while the Job is not done;
  - a done finishes the Job that was in progress on the step before it, at
    most once per Job;
  - bpf_needs_enq_last sits on an R2_throttle_enter exactly when the task
    stopped (run_end) without a TT preemption and no TT task is active;
    otherwise the throttle is the one at wake-up or follows a TT
    preemption;
  - the TT layer (explain_sequence_tt.py): tt_active, release times, the TT
    deadline, slot, miss count and report, bpf_tt_holds_dispatch and the
    restated slice_us; contracts_error() checks derived_tt_blocking_us.

Nothing here modifies its input.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional, Sequence, Tuple

import explain_sequence_tt as tt_seq
import rec_schema

Step = Dict[str, Any]

POST = "post"
DONE = "done"
tt_blocking_us = tt_seq.tt_blocking_us
contracts_error = tt_seq.contracts_error


@dataclass(frozen=True)
class Seen:
    """What the steps before have shown: Job -> absolute deadline, the
    Jobs done, the Jobs missed, the Job in progress."""
    deadlines: Tuple[Tuple[int, int], ...] = ()
    done: Tuple[int, ...] = ()
    missed: Tuple[int, ...] = ()
    in_progress: Optional[int] = None

    def deadline_of(self, job: int) -> Optional[int]:
        return dict(self.deadlines).get(job)


def _job_error(s: Step, seen: Seen) -> Optional[str]:
    for key in ("job", "step_job"):
        job = s[key]
        if job is not None and seen.deadline_of(job) is None:
            return f"{key} names Job {job}, which was not posted before"
    job = s["step_job"]
    if job is not None and s["abs_deadline_us"] != seen.deadline_of(job):
        return (f"abs_deadline_us {s['abs_deadline_us']} of Job {job} differs "
                f"from its post ({seen.deadline_of(job)})")
    return None


def _post_error(s: Step, seen: Seen) -> Optional[str]:
    expected = len(seen.deadlines) + 1
    if s["step_job"] != expected:
        return (f"post creates Job {expected} (Jobs are numbered in post "
                f"order), not Job {s['step_job']}")
    return None


def _deadline_error(s: Step, seen: Seen) -> Optional[str]:
    job = s["step_job"]
    if s["t_us"] != s["abs_deadline_us"]:
        return (f"deadline step at {s['t_us']} us, not at the absolute "
                f"deadline {s['abs_deadline_us']} us of Job {job}")
    if job in seen.missed:
        return f"second deadline step of Job {job}: a miss is marked once"
    if job in seen.done:
        return f"deadline step of Job {job}, but Job {job} is already done"
    return None


def _done_error(s: Step, seen: Seen) -> Optional[str]:
    job = s["step_job"]
    if job in seen.done:
        return f"done of Job {job}, but Job {job} is already done"
    if seen.in_progress != job:
        return (f"done of Job {job}, but Job {job} was not in progress on "
                "the step before")
    return None


INPUT_CHECKS = {POST: _post_error, rec_schema.INPUT_DEADLINE: _deadline_error,
                DONE: _done_error}


def _after(s: Step, seen: Seen) -> Seen:
    """A new Seen that includes step s."""
    op, job = s["input"], s["step_job"]
    deadlines = seen.deadlines + (((job, s["abs_deadline_us"]),)
                                  if op == POST else ())
    return Seen(
        deadlines=deadlines,
        done=seen.done + ((job,) if op == DONE else ()),
        missed=seen.missed + ((job,) if op == rec_schema.INPUT_DEADLINE
                              else ()),
        in_progress=s["job"])


def _step_error(s: Step, seen: Seen) -> Optional[str]:
    check = INPUT_CHECKS.get(s["input"])
    first = check(s, seen) if check else None
    if first:
        return first
    known = _after(s, seen) if s["input"] == POST else seen
    return _job_error(s, known)


def sequence_error(steps: Sequence[Step],
                   tt: Optional[Step] = None) -> Optional[str]:
    """The first contradiction between the steps, as "step N: ...", or
    None. N counts the steps from 1. tt is the TT contract, or None for
    a scenario without a TT task."""
    whole = tt_seq.layer_error(steps, tt)
    if whole:
        return whole
    seen, tt_seen = Seen(), tt_seq.first_seen(steps)
    for number, s in enumerate(steps, start=1):
        problem = (_step_error(s, seen)
                   or tt_seq.step_error(s, tt_seen, tt))
        if problem:
            return f"step {number}: {problem}"
        seen, tt_seen = _after(s, seen), tt_seq.after(s, tt_seen, tt)
    return None
