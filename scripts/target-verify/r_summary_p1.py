# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Summary parts of the P1 tools order (feature 008 stage P1), applied by
r_summary.run_checks to the checks of every run:

- A4: checks whose meaning changes with the P1 sample become records on a
  new tree, with the reason as reason_<check>. The tree kind is the
  result.txt key tree_kind that the runner takes from the application logs
  (r_case_ready.tree_kind); a run without it counts as an old tree.
- B5: check_fault_identity in the overrun cases of series B and in series
  E: every BUDGET_EXCEED, DMISS and MIT_VIOLATION line of timpani-o names
  the task and has node_time_ns above 0 (o_log_stats identity keys). Every
  task of these cases is bound, so every such line must. Record on an old
  tree (no node time there) and when no such line exists. A run without
  FCW application (E-l2only: tree_kind unknown) counts as new when a
  judged timpani-o line carries a node time (only the P1 tree prints it).
- C6: a case without the TT producer (E-l2only) does not judge the last
  CPU of tt_task.
- C7: the late binding checks of B-late (the normal checks come from
  r_summary_b, which treats B-late as a quiet case).
"""

from __future__ import annotations

from typing import Callable, Dict, List, Sequence, Tuple

from o_log_stats import IDENTITY_TYPES
from r_config import DEFAULT_CONFIG, LATE_CASE
from r_summary_b import BUDGET_CASES, is_b_case
from r_summary_core import (PASS, RECORD, Check, Run, check_keys, equals,
                            value)
from r_summary_e import is_e_case

TREE_NEW = "new"
TREE_UNKNOWN = "unknown"
LATE_MAX_S = 3.0          # late binding done within 3 s of the last start
SINK_CHECK = "check_sink_faults"
SKIPPED_CHECK = "check_processed_skipped"
TT_LAST_CPU_CHECK = "check_tt_last_cpu"
IDENTITY_CHECK = "check_fault_identity"
REASON_SINK = ("new_tree:the_sink_also_gets_the_L2_Event_reports,"
               "N_faults_forwarded_counts_BPF_faults_only")
REASON_SKIPPED = ("new_tree:the_Event_queue_of_8_rejects_posts_in_an_"
                  "overrun_case,_so_skipped_frames_are_expected")
REASON_NO_TT = "no_tt_task_in_this_case"
REASON_OLD_TREE = "old_tree:the_fault_line_has_no_node_time"
REASON_NO_LINE = "no_fault_line_of_a_judged_type"
Key = Tuple[str, str]

# check name -> (cases it applies to, reason) of the A4 records.
NEW_TREE_RECORDS: Dict[str, Tuple[Callable[[str], bool], str]] = {
    SINK_CHECK: (is_b_case, REASON_SINK),
    SKIPPED_CHECK: (lambda case: case == "R2-b", REASON_SKIPPED),
}


def is_new_tree(run: Run) -> bool:
    return value(run, "R", "tree_kind") == TREE_NEW


def _has_producer(run: Run) -> bool:
    case = DEFAULT_CONFIG.cases.get(run.case)
    return case is None or case.producer


def _record(check: Check, reason: str) -> Check:
    return Check(check.name, RECORD, (), reason)


def _new_tree_record(run: Run, check: Check) -> Check:
    rule = NEW_TREE_RECORDS.get(check.name)
    if rule is None or not rule[0](run.case) or not is_new_tree(run):
        return check
    return _record(check, rule[1])


def _no_tt_record(run: Run, check: Check) -> Check:
    if check.name != TT_LAST_CPU_CHECK or _has_producer(run):
        return check
    return _record(check, REASON_NO_TT)


def _node_time_seen(run: Run) -> bool:
    return any(value(run, "O", f"o_fault_type_{t}_node_time_ns_last")
               is not None for t in IDENTITY_TYPES)


def _identity_tree_new(run: Run) -> bool:
    kind = value(run, "R", "tree_kind")
    return kind == TREE_NEW or (kind == TREE_UNKNOWN and
                                _node_time_seen(run))


def check_fault_identity(run: Run) -> Check:
    if not _identity_tree_new(run):
        return Check(IDENTITY_CHECK, RECORD, (), REASON_OLD_TREE)
    judged = check_keys(IDENTITY_CHECK, run,
                        (("O", "o_fault_identity_lines"),
                         ("O", "o_fault_identity_ok")),
                        lambda lines, ok: int(lines) == int(ok))
    if judged.verdict == PASS and \
            value(run, "O", "o_fault_identity_lines") == "0":
        return Check(IDENTITY_CHECK, RECORD, (), REASON_NO_LINE)
    return judged


def _late_in_time(unresolved: str, found: str, order: str,
                  after: str) -> bool:
    return (int(unresolved) == 1 and int(found) >= 1 and order == "1"
            and 0.0 <= float(after) <= LATE_MAX_S)


def late_checks(run: Run) -> List[Check]:
    """C7: one "Table applied with unresolved" line, then "Late binding:
    found", then "done: unresolved=-" within LATE_MAX_S of the start of
    the last application; the table apply was a success at timpani-o."""
    return [
        check_keys("check_late_binding", run,
                   tuple(("R", k) for k in (
                       "late_unresolved_lines", "late_found_lines",
                       "late_order_ok", "late_done_after_app_s")),
                   _late_in_time),
        check_keys("check_late_table_applied", run,
                   (("R", "late_table_applied_ok"),), equals("1")),
    ]


def adjust(run: Run, checks: Sequence[Check]) -> Tuple[Check, ...]:
    """The checks of a run with the P1 changes applied."""
    adjusted = [_no_tt_record(run, _new_tree_record(run, c)) for c in checks]
    if run.case in BUDGET_CASES or is_e_case(run.case):
        adjusted.append(check_fault_identity(run))
    if run.case == LATE_CASE:
        adjusted += late_checks(run)
    return tuple(adjusted)


# ---------------------------------------------------------------- records

IDENTITY_RECORDS: Tuple[Key, ...] = tuple(
    ("O", f"o_fault_type_{t}_{part}") for t in IDENTITY_TYPES
    for part in ("tasks", "node_time_ns_last"))
LATE_RECORDS: Tuple[Key, ...] = tuple(("R", k) for k in (
    "late_unresolved_lines", "late_found_lines", "late_done_after_app_s"))
P1_RECORDS: Tuple[Tuple[Callable[[str], bool], Tuple[Key, ...]], ...] = (
    (lambda c: is_b_case(c) or is_e_case(c), (("R", "tree_kind"),)),
    (lambda c: c in BUDGET_CASES or is_e_case(c), IDENTITY_RECORDS),
    (lambda c: c == LATE_CASE, LATE_RECORDS),
)
