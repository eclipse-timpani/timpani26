# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
The step table of the explain page: one row per step record (the "step"
format of rec_schema.py), with the scheduler columns (execution interval,
throttled, remaining budget, window end), the Event/Job columns (Job in
progress, queued Jobs, the Job of the step, its absolute deadline, how late
its done was), the flags and the caption of explain_caption.py. A scenario
with a TT task adds the TT columns (tt_active, slice, TT deadline, TT
lateness, TT miss count) after the Event/Job columns.

Every value is HTML-escaped; nothing here modifies its input.
"""

from __future__ import annotations

import html
from typing import Any, Dict, Optional, Sequence, Tuple

import explain_caption
import explain_jobs
import explain_text
import explain_tt
import rec_schema

Record = Dict[str, Any]

NUMBER = "num"
NAME = "name"
FLAGS = "flags"
TEXT = "text"

# (catalogue key of the header, record key or None for the caption, kind)
COLUMNS: Tuple[Tuple[str, Optional[str], str], ...] = (
    ("col_t", "t_us", NUMBER),
    ("col_input", "input", NAME),
    ("col_origin", "origin", NAME),
    ("col_rule", "rule", NAME),
    ("col_interval", "interval_seq", NUMBER),
    ("col_job", "job", NUMBER),
    ("col_queued", "queued", NUMBER),
    ("col_throttled", "throttled", NUMBER),
    ("col_remaining", "remaining_us", NUMBER),
    ("col_window_end", "window_end_us", NUMBER),
    ("col_step_job", "step_job", NUMBER),
    ("col_deadline", "abs_deadline_us", NUMBER),
    ("col_job_late", "job_late_us", NUMBER),
    ("col_flags", "flags", FLAGS),
    ("col_caption", None, TEXT),
)
COLUMN_KEYS = tuple(c[0] for c in COLUMNS)
TT_COLUMNS: Tuple[Tuple[str, Optional[str], str], ...] = (
    ("col_tt_active", "tt_active", NUMBER),
    ("col_slice", "slice_us", NUMBER),
    ("col_tt_deadline", "tt_abs_deadline_us", NUMBER),
    ("col_tt_late", "tt_late_us", NUMBER),
    ("col_tt_dmiss", "tt_dmiss_count", NUMBER),
)
TT_AFTER = "col_job_late"


def columns(has_tt: bool) -> Tuple[Tuple[str, Optional[str], str], ...]:
    """The columns of the table; the TT columns only with a TT task."""
    if not has_tt:
        return COLUMNS
    cut = COLUMN_KEYS.index(TT_AFTER) + 1
    return COLUMNS[:cut] + TT_COLUMNS + COLUMNS[cut:]


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def row_class(step: Record) -> str:
    """step, plus miss for a deadline step, late for a late done, mit for
    an MIT violation and tool for a step the tool generated."""
    flags = step["flags"]
    extra = [name for name, present in (
        ("miss", rec_schema.FLAG_DEADLINE_MISS in flags),
        ("late", rec_schema.FLAG_DONE_LATE in flags),
        ("mit", rec_schema.FLAG_MIT_VIOLATION in flags),
        ("ttmiss", rec_schema.FLAG_TT_DMISS in flags),
        ("tool", step["origin"] == rec_schema.ORIGIN_TOOL)) if present]
    return " ".join(["step"] + extra)


def _cell(kind: str, value: Any) -> str:
    if kind == NUMBER:
        shown = "" if value is None else value
        return f'<td class="num">{_esc(shown)}</td>'
    if kind == NAME:
        return f'<td class="nowrap"><code>{_esc(value)}</code></td>'
    if kind == FLAGS:
        return f'<td class="flags"><code>{_esc(" ".join(value))}</code></td>'
    return f"<td>{_esc(value)}</td>"


def _row(step: Record, ctx: explain_jobs.StepContext,
         tt_ctx: explain_tt.TtContext, mit_us: Optional[int], lang: str,
         tt: Optional[Record]) -> str:
    text = explain_caption.caption(step, ctx, mit_us, lang, tt_ctx, tt)
    cells = "".join(_cell(kind, text if key is None else step[key])
                    for _, key, kind in columns(tt is not None))
    return f'<tr class="{row_class(step)}">{cells}</tr>'


TIP_PREFIX = "tip_"


def _head_cell(key: str, lang: str) -> str:
    """A column header, with a tooltip when the catalogue has tip_<key>."""
    label = _esc(explain_text.text(lang, key))
    tip_key = TIP_PREFIX + key
    if tip_key not in explain_text.CATALOGUES[lang]:
        return f"<th>{label}</th>"
    return f'<th title="{_esc(explain_text.text(lang, tip_key))}">{label}</th>'


def step_table(steps: Sequence[Record], mit_us: Optional[int],
               lang: str, tt: Optional[Record] = None) -> str:
    """The whole table, header row first; tt is the TT contract or None."""
    head = "<tr>" + "".join(_head_cell(k, lang)
                            for k, _, _ in columns(tt is not None))
    rows = "".join(_row(s, ctx, tt_ctx, mit_us, lang, tt)
                   for s, ctx, tt_ctx in zip(
                       steps, explain_jobs.contexts(steps),
                       explain_tt.tt_contexts(steps, tt)))
    return f'<table class="steps">{head}</tr>{rows}</table>'
