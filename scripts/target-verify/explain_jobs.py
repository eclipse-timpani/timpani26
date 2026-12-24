# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Step analysis for explain_view.py: plain numbers and facts read from the
explain-mode step records (the "step" format of rec_schema.py), shared by
the drawing (explain_draw.py) and the captions (explain_caption.py).

Two layers meet in the steps (timpani-n/tests/explain/README.md):
  - the scheduler layer: execution intervals and the budget rules of
    job_fsm.h (activate, enqueue, run_start, run_end, promote, sleep);
  - the Event/Job layer (libtimpani_evt and TIMPANI-N, restated): post,
    done and the deadline steps the tool generates. An execution interval
    is not a Job.

Nothing here reads files or modifies its input; every function returns new
tuples or frozen dataclasses.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

import rec_schema

Step = Dict[str, Any]

POST = "post"
DONE = "done"
ACTIVATE = "activate"
RUN_START = "run_start"
RUN_END = "run_end"
DEADLINE = rec_schema.INPUT_DEADLINE
THROTTLE_ENTER = "R2_throttle_enter"
PROMOTE_REFILL = "R3_refill"
FIRST_RUN = "first_run"
TT_ON_CPU = "tt"


@dataclass(frozen=True)
class JobBar:
    """One Job from its Event arrival to its done (None: not seen)."""
    job: int
    arrival_us: int
    deadline_us: int
    start_us: Optional[int]
    end_us: Optional[int]
    missed: bool
    late_us: Optional[int]


@dataclass(frozen=True)
class StepContext:
    """What a caption needs to know beyond the step itself.

    post_interval_us: on a post step, the time since the previous post.
    wake_interval_us: on an activate step, post_interval_us of the last
        post before it (the Event that woke the worker).
    prev_window_end_us: window_end_us of the step before.
    throttle_after: on R2_throttle_enter, what the throttle follows
        ("run_end", "activate" or "tt", see throttle_after()), else None.
    started_job: the Job that starts at this step, else None.
    throttle_start_us: on R3_refill, t_us of the R2_throttle_enter that
        began the throttle episode, else None.
    run_start_us: while the task is running (after a run_start, before its
        run_end), t_us of that run_start, else None.
    activation_us: on a first_run step, t_us of the activation of that
        execution interval, else None.
    """
    post_interval_us: Optional[int]
    wake_interval_us: Optional[int]
    prev_window_end_us: Optional[int]
    throttle_after: Optional[str]
    started_job: Optional[int]
    throttle_start_us: Optional[int] = None
    run_start_us: Optional[int] = None
    activation_us: Optional[int] = None


# ---------------------------------------------------------------- intervals

def arrival_intervals(steps: Sequence[Step]) -> Tuple[Optional[int], ...]:
    """Per step: time since the previous post, on post steps only.

    None on every other step and on the first post. The previous post
    counts whether or not it was itself an MIT violation.
    """
    intervals: List[Optional[int]] = []
    previous: Optional[int] = None
    for s in steps:
        if s["input"] != POST:
            intervals.append(None)
            continue
        intervals.append(None if previous is None else s["t_us"] - previous)
        previous = s["t_us"]
    return tuple(intervals)


def wake_intervals(steps: Sequence[Step]) -> Tuple[Optional[int], ...]:
    """Per step: on an activate step, the interval of the last post."""
    result: List[Optional[int]] = []
    last: Optional[int] = None
    for s, gap in zip(steps, arrival_intervals(steps)):
        if s["input"] == POST:
            last = gap
        result.append(last if s["input"] == ACTIVATE else None)
    return tuple(result)


# ---------------------------------------------------------------- jobs

def job_starts(steps: Sequence[Step]) -> Dict[int, int]:
    """Job number -> index of the first step whose job is that Job."""
    starts: Dict[int, int] = {}
    for index, s in enumerate(steps):
        if s["job"] is not None and s["job"] not in starts:
            starts[s["job"]] = index
    return starts


def started_jobs(steps: Sequence[Step]) -> Tuple[Optional[int], ...]:
    """Per step: the Job that starts at that step, else None."""
    by_index = {index: job for job, index in job_starts(steps).items()}
    return tuple(by_index.get(i) for i in range(len(steps)))


def _job_of(s: Step, op: str) -> Optional[int]:
    return s["step_job"] if s["input"] == op else None


def _bar(job: int, steps: Sequence[Step], start: Optional[int]) -> JobBar:
    post = next(s for s in steps if _job_of(s, POST) == job)
    done = next((s for s in steps if _job_of(s, DONE) == job), None)
    return JobBar(
        job=job, arrival_us=post["t_us"],
        deadline_us=post["abs_deadline_us"],
        start_us=None if start is None else steps[start]["t_us"],
        end_us=None if done is None else done["t_us"],
        missed=any(_job_of(s, DEADLINE) == job for s in steps),
        late_us=None if done is None else done["job_late_us"])


def job_bars(steps: Sequence[Step]) -> Tuple[JobBar, ...]:
    """One bar per posted Job, in Job order."""
    starts = job_starts(steps)
    jobs = sorted(s["step_job"] for s in steps if s["input"] == POST)
    return tuple(_bar(job, steps, starts.get(job)) for job in jobs)


def job_rows(bars: Sequence[JobBar], open_end_us: int) -> Tuple[int, ...]:
    """Row per bar: the first row whose last bar ended before it arrived."""
    row_ends: List[int] = []
    rows: List[int] = []
    for bar in bars:
        end = open_end_us if bar.end_us is None else bar.end_us
        row = next((r for r, last in enumerate(row_ends)
                    if last < bar.arrival_us), len(row_ends))
        row_ends = (row_ends[:row] + [end] + row_ends[row + 1:]
                    if row < len(row_ends) else row_ends + [end])
        rows.append(row)
    return tuple(rows)


# ---------------------------------------------------------------- throttles

def throttle_after(steps: Sequence[Step], index: int) -> Optional[str]:
    """On R2_throttle_enter: what the throttle follows, read from the
    bpf_needs_enq_last flag and tt_active of the record.

    "run_end" (flag set): the run used up the budget and the task stayed
    runnable (alone on its CPU this needs TIMPANI_SCX_ENQ_LAST=1);
    "activate" (flag not set, after an activation or with no TT task
    active): the throttle at wake-up (default build too);
    "tt" (flag not set, after a run_end, tt_active 1): the TT task is on
    the CPU's local DSQ, so enqueue is called in the default build too.
    None on other steps. explain_sequence.py checks that the flag fits the
    step order.
    """
    s = steps[index]
    if s["rule"] != THROTTLE_ENTER:
        return None
    if rec_schema.FLAG_NEEDS_ENQ_LAST in s["flags"]:
        return RUN_END
    last = next((p["input"] for p in reversed(steps[:index])
                 if p["input"] in (RUN_END, ACTIVATE)), ACTIVATE)
    if last == RUN_END and s.get("tt_active") == 1:
        return TT_ON_CPU
    return ACTIVATE


# ---------------------------------------------------------------- times

def throttle_starts(steps: Sequence[Step]) -> Tuple[Optional[int], ...]:
    """Per step: on R3_refill, when its throttle episode began."""
    result: List[Optional[int]] = []
    began: Optional[int] = None
    for s in steps:
        if s["rule"] == THROTTLE_ENTER:
            began = s["t_us"]
        result.append(began if s["rule"] == PROMOTE_REFILL else None)
    return tuple(result)


def run_starts(steps: Sequence[Step]) -> Tuple[Optional[int], ...]:
    """Per step: the run_start of the run in progress after the step."""
    result: List[Optional[int]] = []
    current: Optional[int] = None
    for s in steps:
        if s["input"] == RUN_START:
            current = s["t_us"]
        elif s["input"] == RUN_END:
            current = None
        result.append(current)
    return tuple(result)


def activation_times(steps: Sequence[Step]) -> Tuple[Optional[int], ...]:
    """Per step: on a first_run step, when its interval was activated."""
    result: List[Optional[int]] = []
    activated: Optional[int] = None
    for s in steps:
        if s["input"] == ACTIVATE:
            activated = s["t_us"]
        result.append(activated if s["rule"] == FIRST_RUN else None)
    return tuple(result)


def throttled_after_window_end(step: Step, ctx: StepContext) -> bool:
    """On a late R3_refill: the throttle episode began at or after the old
    window end, so the lateness is not a promotion delay."""
    late = step["late_us"]
    if step["rule"] != PROMOTE_REFILL or not late:
        return False
    began = ctx.throttle_start_us
    return began is not None and began >= step["t_us"] - late


def left_in_run(step: Step, ctx: StepContext) -> Optional[Tuple[int, int]]:
    """While the task runs: (budget left now, CPU time used since the
    run_start); remaining_us is charged only at the next run_end."""
    if ctx.run_start_us is None:
        return None
    used = step["t_us"] - ctx.run_start_us
    return max(step["remaining_us"] - used, 0), used


def contexts(steps: Sequence[Step]) -> Tuple[StepContext, ...]:
    """One StepContext per step."""
    posts = arrival_intervals(steps)
    wakes = wake_intervals(steps)
    starts = started_jobs(steps)
    windows = (None,) + tuple(s["window_end_us"] for s in steps[:-1])
    throttles = throttle_starts(steps)
    runs = run_starts(steps)
    activations = activation_times(steps)
    return tuple(StepContext(posts[i], wakes[i], windows[i],
                             throttle_after(steps, i), starts[i],
                             throttles[i], runs[i], activations[i])
                 for i in range(len(steps)))
