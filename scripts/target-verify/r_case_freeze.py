# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
The fault of case D-hang (feature 013, stage 2): at S2 the runner stops
the whole TT producer with SIGSTOP, so tt_task ends no further Job while
timpani-n goes on with its releases. The stop path sends SIGCONT after
timpani-n has stopped and before the applications are stopped, because a
stopped process handles SIGINT and SIGTERM only when it goes on.

Keys of result.txt: freeze_sent_unix and resume_sent_unix, the wall clock
read right before the signal call, so that every effect of the signal is
later (6 decimals, like the stamps of the logs they are compared with).
A signal that could not be sent gives freeze_error=<reason> or
resume_error=<reason> in place of the time and raises nothing; the
summary check then fails for the missing key.
"""

from __future__ import annotations

import signal

from r_case_ctx import RunContext
from r_case_record import fmt6
from r_proc import signal_child, signal_name

PRODUCER_LABEL = "producer"


def _send(ctx: RunContext, word: str, sig: int) -> None:
    sent = fmt6(ctx.wall())
    error = signal_child(ctx.children.get(PRODUCER_LABEL), sig)
    if error is not None:
        ctx.note(f"{word}_error", error)
        ctx.events.event(f"producer_{word}", ok=0, error=error)
        return
    ctx.note(f"{word}_sent_unix", sent)
    ctx.events.event(f"producer_{word}", ok=1, signal=signal_name(sig),
                     sent_unix=sent)


def freeze_producer(ctx: RunContext) -> None:
    """S2 of a case with freeze_producer; nothing for the other cases."""
    if ctx.case.freeze_producer:
        _send(ctx, "freeze", signal.SIGSTOP)


def resume_producer(ctx: RunContext) -> None:
    """The stop path of a case with freeze_producer, also when the run
    ended before S2: SIGCONT does nothing to a process that runs."""
    if ctx.case.freeze_producer:
        _send(ctx, "resume", signal.SIGCONT)
