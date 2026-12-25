# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Summary of series S (B-share repeated on one source tree, stall
comparison of PR #87 against the develop_1.0 before it, the dev tree);
r_summary.py calls it for "--series S --tree <tree>". Only reads.

One row per run of the tree, in rep order:
    run= tree= commit= rep= result= trace= check_no_stall=pass|fail
    p_frames= p_period_ms_max= tt_wait_ms_s1_s3= tt_dmiss_lines_in_window=
    be_gap_ms_max_in_window= be_count= placement= trace_cut= missing=
The B-series checks are not judged here: several cannot pass on the dev
tree, which has no backup replenisher.

Stall rule (r_config STALL_*): check_no_stall=pass when p_period_ms_max <
40 and tt_wait_ms_s1_s3 < 100 and tt_dmiss_lines_in_window == 0; a missing
key gives fail and is listed in missing=. Last line:
    stall_summary tree= commit= runs= completed= stalls= stalls_traced=
    stalls_untraced= max_period_ms= max_tt_wait_ms=
stalls counts the completed runs that fail the rule; a stall is "traced"
when its trace was saved (trace_dir in result.txt: trace=on, or
trace=failed after recording, for example a failed end marker); the maxima
are over the completed runs. stalls= counts every failure of the rule
(period, wait or one DMISS line): read the rows for the reason.

The rows are exactly the series S runs of the tree: the directory name
<device>_<commit7>_B-share_<rep> with rep 1..S_REPS, and series=S and
tree=<tree> in result.txt (series B also has a run named ..._B-share_1).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import List, Mapping, Optional, Sequence, Tuple

from r_config import (S_CASE, S_REPS, SERIES_S, SOURCE_TREES,
                      STALL_MAX_DMISS_LINES, STALL_MAX_PERIOD_MS,
                      STALL_MAX_TT_WAIT_MS)
from r_summary_core import (FAIL, NA, PASS, Check, Run, check_keys,
                            read_keys, value)

SOURCES = {"R": "result.txt", "N": "n_stats.txt", "A": "app_stats.txt"}
PLACEMENT = tuple(f"placement_S{k}_ok" for k in range(4))
STALL_NEEDS = (("A", "p_period_ms_max"), ("R", "tt_wait_ms_s1_s3"),
               ("N", "tt_dmiss_lines_in_window"))
SAVED_KEY = "trace_dir"            # written once the trace is saved
COMPLETED = "completed"
# (shown name, source, key) of the recorded values of a row, in order.
ROW_VALUES = (
    ("p_frames", "A", "p_frames"), ("p_period_ms_max", "A", "p_period_ms_max"),
    ("tt_wait_ms_s1_s3", "R", "tt_wait_ms_s1_s3"),
    ("tt_dmiss_lines_in_window", "N", "tt_dmiss_lines_in_window"),
    ("be_gap_ms_max_in_window", "N", "be_gap_ms_max_in_window"),
    ("be_count", "N", "faults_forwarded_without_dmiss"))


# ----------------------------------------------------------------- rule

def no_stall(period_ms: str, wait_ms: str, dmiss_lines: str) -> bool:
    """The stall rule on the three values; ValueError if one is not a
    number."""
    return (float(period_ms) < STALL_MAX_PERIOD_MS
            and float(wait_ms) < STALL_MAX_TT_WAIT_MS
            and int(dmiss_lines) <= STALL_MAX_DMISS_LINES)


def no_stall_verdict(values: Mapping[str, Optional[str]]) -> bool:
    """True only if all three keys are there and pass the rule."""
    raw = [values.get(key) for _, key in STALL_NEEDS]
    if any(item in (None, "", NA, "-") for item in raw):
        return False
    try:
        return no_stall(*raw)
    except ValueError:
        return False


def stall_check(run: Run) -> Check:
    return check_keys("check_no_stall", run, STALL_NEEDS, no_stall)


# ---------------------------------------------------------------- input

def find_s_runs(device: str, runs_dir: Path, tree: str) -> Tuple[Run, ...]:
    """The series S runs of the device and tree, in rep order."""
    commit7 = SOURCE_TREES[tree].commit7
    pattern = re.compile(rf"^{re.escape(device)}_{commit7}_"
                         rf"{re.escape(S_CASE)}_(?P<rep>\d+)$")
    found: List[Tuple[int, Run]] = []
    for entry in runs_dir.iterdir():
        match = pattern.match(entry.name)
        if match is None or not entry.is_dir():
            continue
        rep = int(match.group("rep"))
        data = {source: read_keys(entry / name)
                for source, name in SOURCES.items()}
        if not 1 <= rep <= S_REPS or data["R"].get("series") != SERIES_S \
                or data["R"].get("tree") != tree:
            continue
        found.append((rep, Run(entry.name, S_CASE, rep, data, None)))
    return tuple(run for _, run in sorted(found, key=lambda item: item[0]))


# --------------------------------------------------------------- output

def _shown(text: Optional[str]) -> str:
    return NA if text is None else text.replace(" ", "_")


def _placement(run: Run) -> str:
    flags = ""
    for key in PLACEMENT:
        found = run.data["R"].get(key, "")
        flags += found if found in ("0", "1") else "n"
    return flags


def row_line(run: Run, tree: str, check: Check) -> str:
    parts = [f"run={run.name}", f"tree={tree}",
             f"commit={SOURCE_TREES[tree].commit7}", f"rep={run.rep}",
             f"result={_shown(value(run, 'R', 'result'))}",
             f"trace={_shown(value(run, 'R', 'trace'))}",
             f"{check.name}={check.verdict}"]
    parts += [f"{name}={_shown(value(run, source, key))}"
              for name, source, key in ROW_VALUES]
    parts += [f"placement={_placement(run)}",
              f"trace_cut={_shown(value(run, 'R', 'trace_cut'))}",
              f"missing={','.join(check.missing) or 'none'}"]
    return " ".join(parts)


def _number(text: Optional[str]) -> Optional[float]:
    if text is None:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _maximum(runs: Sequence[Run], source: str, key: str) -> str:
    """The largest value as it is written, n/a if no run has a number."""
    pairs = [(_number(value(run, source, key)), value(run, source, key))
             for run in runs]
    numbers = [(number, text) for number, text in pairs if number is not None]
    if not numbers:
        return NA
    return str(max(numbers, key=lambda pair: pair[0])[1])


def stall_summary(rows: Sequence[Tuple[Run, Check]], tree: str) -> str:
    completed = [(run, check) for run, check in rows
                 if value(run, "R", "result") == COMPLETED]
    stalls = [run for run, check in completed if check.verdict == FAIL]
    traced = [run for run in stalls
              if value(run, "R", SAVED_KEY) is not None]
    done = [run for run, _ in completed]
    return (f"stall_summary tree={tree} "
            f"commit={SOURCE_TREES[tree].commit7} runs={len(rows)} "
            f"completed={len(completed)} stalls={len(stalls)} "
            f"stalls_traced={len(traced)} "
            f"stalls_untraced={len(stalls) - len(traced)} "
            f"max_period_ms={_maximum(done, 'A', 'p_period_ms_max')} "
            f"max_tt_wait_ms={_maximum(done, 'R', 'tt_wait_ms_s1_s3')}")


def summary_lines(device: str, runs_dir: Path, tree: str) -> List[str]:
    """Every output line; OSError if runs_dir cannot be read."""
    rows = [(run, stall_check(run))
            for run in find_s_runs(device, runs_dir, tree)]
    return [row_line(run, tree, check) for run, check in rows] + \
        [stall_summary(rows, tree)]


__all__ = ("no_stall", "no_stall_verdict", "stall_check", "find_s_runs",
           "summary_lines", "PASS", "FAIL")
