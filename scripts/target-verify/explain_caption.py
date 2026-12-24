# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Step captions for explain_view.py: one plain text per step record (the
"step" format of rec_schema.py) saying what happened at that step, in the
language chosen (texts in explain_text_en.py and explain_text_ko.py).

A caption needs a little more than its own step: the time since the
previous Event arrival, the window end before the step, the input that came
before a throttle, the Job that starts at the step. explain_jobs.contexts()
computes these from the steps; caption() takes one StepContext.

TT steps and replenish checks get their captions from
explain_caption_tt.py, which also adds the TT sentences of a CBS step whose
cause is TT; caption() takes the explain_tt.TtContext of the step and the
TT contract for that.

Vocabulary: "execution interval" for interval_seq (TaskMeta.run_seq of
job_fsm.h), "Job" for the Event/Job layer (libtimpani_evt and TIMPANI-N,
restated). The activation
tolerance is named (CBS_ACT_TOL_US), not restated as a number.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

import explain_caption_tt
import explain_jobs
import explain_text
import explain_tt
import rec_schema

Record = Dict[str, Any]
Context = explain_jobs.StepContext
DEFAULT_LANG = explain_text.DEFAULT_LANG
NO_CONTEXT = Context(None, None, None, None, None)
NO_TT_CONTEXT = explain_tt.TtContext()


def _say(lang: str, key: str, **values: Any) -> str:
    return explain_text.text(lang, key, **values)


def _join(parts: List[str]) -> str:
    return " ".join(p for p in parts if p)


def _us(value: Optional[int], lang: str) -> str:
    if value is None:
        return _say(lang, "not_recorded")
    return _say(lang, "cap_us", value=value)


# ---------------------------------------------------------------- scheduler

def _when(s: Record, ctx: Context, lang: str) -> str:
    prev = ctx.prev_window_end_us
    if prev is None:
        return _say(lang, "cap_when_first")
    if s["t_us"] >= prev:
        return _say(lang, "cap_when_after", prev=prev)
    return _say(lang, "cap_when_tol", gap=prev - s["t_us"], prev=prev)


def _refill(s: Record, ctx: Context, lang: str) -> str:
    return _say(lang, "cap_refill", seq=s["interval_seq"],
                when=_when(s, ctx, lang), remaining=s["remaining_us"],
                window_end=s["window_end_us"])


def _mit_kept(s: Record, ctx: Context, mit_us: Optional[int],
              lang: str) -> str:
    gap = ctx.wake_interval_us
    if gap is None or mit_us is None or gap < mit_us:
        return ""
    return _say(lang, "cap_mit_kept", interval=gap, mit=mit_us,
                window_end=s["window_end_us"])


def _carryover(s: Record, ctx: Context, mit_us: Optional[int],
               lang: str) -> str:
    prev = s["window_end_us"]
    head = _say(lang, "cap_carryover_head", seq=s["interval_seq"],
                gap=prev - s["t_us"], prev=prev)
    if s["remaining_us"] == 0:
        text = _say(lang, "cap_carryover_empty", head=head, window_end=prev)
    else:
        text = _say(lang, "cap_carryover_left", head=head,
                    remaining=s["remaining_us"])
    return _join([text, _mit_kept(s, ctx, mit_us, lang)])


ENQ_LAST_NOTES = {explain_jobs.RUN_END: "cap_enq_last_run_end",
                  explain_jobs.ACTIVATE: "cap_enq_last_wakeup",
                  explain_jobs.TT_ON_CPU: "cap_enq_last_tt"}


def _throttle_enter(s: Record, ctx: Context, lang: str) -> str:
    note = ENQ_LAST_NOTES.get(ctx.throttle_after)
    return _join([
        _say(lang, "cap_throttle_enter", window_end=s["window_end_us"]),
        _say(lang, "cap_budget_exceed"),
        _say(lang, note) if note else ""])


def _job_note(s: Record, ctx: Context, lang: str) -> str:
    if ctx.started_job is not None:
        return _say(lang, "cap_job_start", job=ctx.started_job)
    if s["job"] is not None:
        return _say(lang, "cap_job_running", job=s["job"])
    return ""


def _wait_note(s: Record, ctx: Context, lang: str) -> str:
    activated = ctx.activation_us
    if activated is None or s["t_us"] <= activated:
        return ""
    return _say(lang, "cap_first_run_wait", gap=s["t_us"] - activated)


def _run(key: str) -> Callable[[Record, Context, str], str]:
    def explain(s: Record, ctx: Context, lang: str) -> str:
        return _join([_say(lang, key, seq=s["interval_seq"]),
                      _wait_note(s, ctx, lang), _job_note(s, ctx, lang)])
    return explain


def _run_after_tt(s: Record, ctx: Context, lang: str) -> str:
    """A run after a wait for TT: the TT sentence names the wait, so the
    note that a wait stands for load the model lacks is left out."""
    key = "cap_first_run" if s["rule"] == "first_run" else "cap_resume_run"
    return _join([_say(lang, key, seq=s["interval_seq"]),
                  _job_note(s, ctx, lang)])


def _promote(s: Record, ctx: Context, lang: str) -> str:
    late = s["late_us"]
    lateness = (_say(lang, "cap_late", late=late) if late
                else _say(lang, "cap_on_time"))
    after_end = (_say(lang, "cap_promote_after_end",
                      throttled=ctx.throttle_start_us, late=late)
                 if explain_jobs.throttled_after_window_end(s, ctx) else "")
    return _join([_say(lang, "cap_promote", remaining=s["remaining_us"],
                       lateness=lateness, window_end=s["window_end_us"]),
                  after_end])


def _sleep(s: Record, lang: str) -> str:
    exact = _say(lang, "cap_sleep_exact") if s["remaining_us"] == 0 else ""
    return _join([_say(lang, "cap_sleep", seq=s["interval_seq"]), exact])


# ---------------------------------------------------------------- Event/Job

def _window_over(s: Record, lang: str) -> str:
    end = s["window_end_us"]
    if end is None or s["t_us"] < end:
        return ""
    return _say(lang, "cap_window_over")


def _left(s: Record, ctx: Context, lang: str) -> str:
    left = explain_jobs.left_in_run(s, ctx)
    if left is None:
        return ""
    return _say(lang, "cap_left", left=left[0], remaining=s["remaining_us"],
                used=left[1], run_start=ctx.run_start_us)


def _post_situation(s: Record, ctx: Context, lang: str) -> str:
    job = s["step_job"]
    if ctx.started_job == job:
        return _join([_say(lang, "cap_post_started", job=job,
                           window_end=s["window_end_us"]),
                      _left(s, ctx, lang), _window_over(s, lang)])
    if s["job"] is not None:
        return _say(lang, "cap_post_behind", current=s["job"], job=job,
                    queued=s["queued"])
    if s["interval_state"] == "waiting":
        return _say(lang, "cap_post_wakes")
    return _say(lang, "cap_post_waits", job=job)


def _post(s: Record, ctx: Context, mit_us: Optional[int], lang: str) -> str:
    violation = ""
    if rec_schema.FLAG_MIT_VIOLATION in s["flags"]:
        violation = mit_violation(ctx.post_interval_us, mit_us, lang)
    return _join([_say(lang, "cap_post", job=s["step_job"],
                       deadline=s["abs_deadline_us"]),
                  _post_situation(s, ctx, lang), violation])


def _done_timing(s: Record, lang: str) -> str:
    deadline = s["abs_deadline_us"]
    if s["job_late_us"] is not None:
        return _say(lang, "cap_done_late", late=s["job_late_us"],
                    deadline=deadline)
    if s["t_us"] == deadline:
        return _say(lang, "cap_done_exact", deadline=deadline)
    return _say(lang, "cap_done_early", deadline=deadline)


def _done(s: Record, ctx: Context, lang: str) -> str:
    if s["rule"] == "E_done_next":
        after = _join([_say(lang, "cap_done_next", next=s["job"],
                            window_end=s["window_end_us"]),
                       _left(s, ctx, lang), _window_over(s, lang)])
    else:
        after = _say(lang, "cap_done_last")
    return _join([_say(lang, "cap_done", job=s["step_job"], t=s["t_us"]),
                  _done_timing(s, lang), after])


def _deadline(s: Record, lang: str) -> str:
    flags = s["flags"]
    not_started = rec_schema.FLAG_MISS_NOT_STARTED in flags
    state = _say(lang, "cap_state_queued" if not_started
                 else "cap_state_running")
    return _join([
        _say(lang, "cap_deadline", deadline=s["abs_deadline_us"],
             job=s["step_job"], state=state),
        (_say(lang, "cap_deadline_throttled")
         if rec_schema.FLAG_MISS_THROTTLED in flags else ""),
        _say(lang, "cap_deadline_not_started") if not_started else "",
        _say(lang, "cap_deadline_monitor")])


def _simple(key: str) -> Callable[[Record, Context, str], str]:
    def explain(s: Record, ctx: Context, lang: str) -> str:
        return _say(lang, key, window_end=s["window_end_us"],
                    remaining=s["remaining_us"], charged=s["charged_us"])
    return explain


CAPTIONS: Dict[str, Callable[[Record, Context, str], str]] = {
    "R1_refill": _refill,
    "R2_ready": _simple("cap_ready"),
    "R2_throttle_enter": _throttle_enter,
    "R2_throttle_stay": _simple("cap_throttle_stay"),
    "first_run": _run("cap_first_run"),
    "resume_run": _run("cap_resume_run"),
    "R2_charge": _simple("cap_charge"),
    "R3_no_refill": _simple("cap_no_refill"),
    "R3_refill": _promote,
    "interval_end": lambda s, ctx, lang: _sleep(s, lang),
    "E_done_next": _done,
    "E_done_last": _done,
    "E_deadline_miss": lambda s, ctx, lang: _deadline(s, lang),
}
MIT_CAPTIONS = {"R1_keep_carryover": _carryover, "E_post": _post}


def mit_violation(interval_us: Optional[int], mit_us: Optional[int],
                  lang: str = DEFAULT_LANG) -> str:
    """The sentence for a post step with derived_mit_violation."""
    return _say(lang, "cap_mit_violation", interval=_us(interval_us, lang),
                mit=_us(mit_us, lang))


def _base_caption(step: Record, ctx: Context, mit_us: Optional[int],
                  lang: str, tt_ctx: explain_tt.TtContext) -> str:
    rule = step["rule"]
    if rule in MIT_CAPTIONS:
        return MIT_CAPTIONS[rule](step, ctx, mit_us, lang)
    if rule in RUN_RULES and tt_ctx.waited_for_tt is not None:
        return _run_after_tt(step, ctx, lang)
    explain = CAPTIONS.get(rule)
    if explain is None:
        return _say(lang, "cap_unknown", rule=rule)
    return explain(step, ctx, lang)


RUN_RULES = ("first_run", "resume_run")


def caption(step: Record, ctx: Context = NO_CONTEXT,
            mit_us: Optional[int] = None, lang: str = DEFAULT_LANG,
            tt_ctx: explain_tt.TtContext = NO_TT_CONTEXT,
            tt: Optional[Record] = None) -> str:
    """Plain text on what happened at this step, in lang.

    ctx comes from explain_jobs.contexts(); mit_us is the contract MIT and
    is used only on a post with an MIT violation and on a carry-over
    activation woken by an Event that kept the MIT. tt_ctx comes from
    explain_tt.tt_contexts() and tt is the TT contract (None without a TT
    task).
    """
    if explain_caption_tt.is_tt_rule(step["rule"]):
        return explain_caption_tt.tt_caption(step, tt_ctx, tt, lang)
    return _join([_base_caption(step, ctx, mit_us, lang, tt_ctx),
                  explain_caption_tt.cbs_notes(step, tt_ctx, lang)])
