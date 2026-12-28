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
- C7: the late binding checks of B-late and B-late-t (the normal checks
  come from r_summary_b, which treats both as quiet cases).
- After the first P1 run: with tree_kind=unknown and no fault line of a
  judged type, check_fault_identity is a record with the reason
  no_fault_line_of_a_judged_type, not old_tree (verdict 3.2). The cases
  of TABLE_CPU_CASES (E-l2only, B-late-t) get
  check_cbs_cpu_is_table_cpu: the CPU of timpani-n's line "Registered CBS
  task in BPF: cbs_task ... cpu=<n>" (result.txt n_cbs_cpu) equals the
  CPU the runner expects for cbs_task in every snapshot
  (cbs_task_expected_cpus_S0..S3), so the run shows cbs_task on the CPU
  of the table (verdict 3.4). E-olost has it too (layout of B-late-t).
- The allowed-CPU check of timpani-n: r_summary_l2.py.
"""

from __future__ import annotations

from typing import Callable, Dict, List, Sequence, Tuple

from o_log_stats import IDENTITY_TYPES
from r_config import DEFAULT_CONFIG, LATE_CASES, TABLE_CPU_CASES
from r_summary_b import BUDGET_CASES, is_b_case
from r_summary_core import (PASS, RECORD, Check, Run, check_keys, equals,
                            value)
from r_summary_e import is_e_case
from r_summary_l2 import L2_RECORDS, l2_checks
from r_summary_olost import OLOST_RECORDS

TREE_NEW = "new"
TREE_UNKNOWN = "unknown"
LATE_MAX_S = 3.0          # late binding done within 3 s of the last start
SINK_CHECK = "check_sink_faults"
SKIPPED_CHECK = "check_processed_skipped"
TT_LAST_CPU_CHECK = "check_tt_last_cpu"
IDENTITY_CHECK = "check_fault_identity"
TABLE_CPU_CHECK = "check_cbs_cpu_is_table_cpu"
SNAPSHOT_LABELS = ("S0", "S1", "S2", "S3")
N_CBS_CPU: Tuple[str, str] = ("R", "n_cbs_cpu")
EXPECTED_CBS_CPUS: Tuple[Tuple[str, str], ...] = tuple(
    ("R", f"cbs_task_expected_cpus_{label}") for label in SNAPSHOT_LABELS)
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


def _no_judged_line(run: Run) -> bool:
    return value(run, "O", "o_fault_identity_lines") == "0"


def _not_new_reason(run: Run) -> str:
    """A run without FCW application and without any judged line cannot
    tell its tree; that is not an old tree."""
    if value(run, "R", "tree_kind") == TREE_UNKNOWN and _no_judged_line(run):
        return REASON_NO_LINE
    return REASON_OLD_TREE


def check_fault_identity(run: Run) -> Check:
    if not _identity_tree_new(run):
        return Check(IDENTITY_CHECK, RECORD, (), _not_new_reason(run))
    judged = check_keys(IDENTITY_CHECK, run,
                        (("O", "o_fault_identity_lines"),
                         ("O", "o_fault_identity_ok")),
                        lambda lines, ok: int(lines) == int(ok))
    if judged.verdict == PASS and _no_judged_line(run):
        return Check(IDENTITY_CHECK, RECORD, (), REASON_NO_LINE)
    return judged


def _same_single_cpu(cpu: str, *expected: str) -> bool:
    return cpu.isdigit() and all(text == cpu for text in expected)


def check_cbs_cpu_is_table_cpu(run: Run) -> Check:
    """The CPU timpani-n registered cbs_task for (from the table) is the
    one CPU the runner pinned it to in every snapshot."""
    return check_keys(TABLE_CPU_CHECK, run, (N_CBS_CPU,) + EXPECTED_CBS_CPUS,
                      _same_single_cpu)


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
    if run.case in LATE_CASES:
        adjusted += late_checks(run)
    if run.case in TABLE_CPU_CASES:
        adjusted.append(check_cbs_cpu_is_table_cpu(run))
    return tuple(adjusted + l2_checks(run))


# ---------------------------------------------------------------- records

IDENTITY_RECORDS: Tuple[Key, ...] = tuple(
    ("O", f"o_fault_type_{t}_{part}") for t in IDENTITY_TYPES
    for part in ("tasks", "node_time_ns_last"))
LATE_RECORDS: Tuple[Key, ...] = tuple(("R", k) for k in (
    "late_unresolved_lines", "late_found_lines", "late_done_after_app_s"))
# The memory lock line of each program (r_case_steps.note_memory_lock) and
# the lines of a report that was not sent or held back (timpani-n).
RUN_RECORDS: Tuple[Key, ...] = (("R", "tree_kind"),) + tuple(
    ("R", f"memory_locked_lines_{label}")
    for label in ("n", "producer", "consumer")) + (
    ("N", "fault_reports_not_sent"), ("N", "tt_dmiss_not_reported"))
P1_RECORDS: Tuple[Tuple[Callable[[str], bool], Tuple[Key, ...]], ...] = (
    (lambda c: is_b_case(c) or is_e_case(c), RUN_RECORDS),
    (lambda c: c in BUDGET_CASES or is_e_case(c), IDENTITY_RECORDS),
    (lambda c: c in LATE_CASES, LATE_RECORDS),
    (lambda c: c in TABLE_CPU_CASES, (N_CBS_CPU,)),
) + L2_RECORDS + OLOST_RECORDS
