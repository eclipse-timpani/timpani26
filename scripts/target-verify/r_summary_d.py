# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Series D checks of the run summary (feature 013, stage 2: faults made on
purpose, does the Deadline Miss Monitor detect, count and report them).
r_summary.py hands every case whose name starts with "D-" here, with its
common checks.

- D-late: every TT Job needs more CPU time than its deadline allows, so
  no release may be on time and every release is a miss.
- D-hang: the producer is stopped at S2 (r_case_freeze.py), so every
  release after freeze_sent_unix is a miss and none before it.
- Both: one DMISS report of the TT workload at timpani-n, timpani-o and
  the sink, however many misses follow it.

The common checks of r_summary.py stay, without check_sink_faults: the
sink also gets the Event reports of cbs_task. A DMISS of cbs_task is a
report of another workload, so check_dmiss_reported_once counts the
reports of tt_task only; the totals are records. check_tt_dmiss_window and
check_cbs_registered of series B are left out: misses in the window are
the purpose here.

Sources: R result.txt, N timpani_log_stats, O o_log_stats, A
app_log_stats, S sink.txt (the fault_sink summary line and tt_dmiss_keys,
keys with the prefix sink_). The tt_* counters are totals from the first
release (START_LAG_S) to the stop of timpani-n, so the counts are compared
with the releases since T0, not since the window start.
"""

from __future__ import annotations

from typing import Callable, Dict, List, Sequence, Tuple

from r_config import D_HANG_CASE, D_LATE_CASE, TT_WORKLOAD_ID
from r_summary_b import b_common_checks, difference
from r_summary_core import (NA, PASS, RECORD, Check, Run, check_keys, equals,
                            in_range, value)

D_PREFIX = "D-"
SINK_CHECK = "check_sink_faults"
# The checks of r_summary_b.b_common_checks that also hold for a D case.
B_COMMON_NAMES = ("check_scx_enabled_until_stop", "check_kmsg_abnormal",
                  "check_stats_final")
JOBS_PER_S = 50                  # tt_task period 20,000 us, wl_both.yaml
MAX_DMISS = 2                    # tt_task, wl_both.yaml
TT_TASK = "tt_task"
SCANS_PER_S = 1000               # deadline_monitor.h SCAN_PERIOD_NS
SCAN_SHARE = 0.9                 # set for this order; stage 1 had 1.0
# The first release comes 0.46 to 0.49 s after T0 (stage 1; timpani-o puts
# the epoch 500 ms ahead). 1 s leaves room for about 25 releases.
START_LAG_S = 1.0
# Releases without a verdict when timpani-n stops: the last one, and one
# more that the last scan did not reach (deadline = period).
OPEN_MAX = 2
# Releases that the two ends of an interval can add or take away.
EDGE_JOBS = 2
# SIGSTOP between the two stores of an end record leaves one record "in
# progress"; the monitor counts that release as unjudged, as designed.
HANG_UNJUDGED_MAX = 1
# From the freeze to the report: max_dmiss 2 is passed at the third miss
# (3 periods and the deadline, 80 ms), found by a 1 ms scan and handed on
# by a 100 ms tick; the rest is room for the log path. In D-late the same
# starts at T0, with START_LAG_S for the first release. Set for this order.
REPORT_DELAY_MAX_S = 1.0
LATE_REPORT_MAX_S = START_LAG_S + REPORT_DELAY_MAX_S
EARLY_MISS_CHECK = "check_no_miss_before_freeze"
REASON_EARLY_MISS = ("a_TT_miss_came_before_the_fault,which_does_not_show_a_"
                     "monitor_defect:read_n.log_and_producer.log")

Key = Tuple[str, str]
T0: Key = ("R", "t0_unix")
WINDOW_END: Key = ("R", "window_end_unix")
FREEZE: Key = ("R", "freeze_sent_unix")
RESUME: Key = ("R", "resume_sent_unix")
ON_TIME: Key = ("N", "tt_on_time")
MISSED: Key = ("N", "tt_missed")
FIRST_DMISS: Key = ("N", "tt_dmiss_first_unix")
FIRST_REPORT: Key = ("N", "tt_dmiss_threshold_first_unix")
SINK_FAULTS: Key = ("S", "sink_faults")
SINK_DMISS: Key = ("S", "sink_type_DMISS")
SINK_TT_REPORTS: Key = ("S", "sink_tt_dmiss_reports")
SINK_TT_COUNT: Key = ("S", "sink_tt_dmiss_count")


def is_d_case(case: str) -> bool:
    return case.startswith(D_PREFIX)


def releases(start: str, end: str) -> float:
    """Releases of tt_task from start to end; ValueError for an interval
    that is empty or turned round, because it proves nothing."""
    seconds = float(end) - float(start)
    if seconds <= 0:
        raise ValueError("empty interval")
    return JOBS_PER_S * seconds


def _delay_within(limit_s: float) -> Callable[[str, str], bool]:
    return lambda report, start: 0 < float(report) - float(start) <= limit_s


def _identity(unjudged_max: int) -> Callable[..., bool]:
    return lambda open_jobs, unjudged, closed, unbound: (
        in_range(int(open_jobs), 0, OPEN_MAX)
        and in_range(int(unjudged), 0, unjudged_max)
        and (int(closed), int(unbound)) == (0, 0))


# -------------------------------------------------- the reports of tt_task

def tt_dmiss_keys(sink_lines: Sequence[str]) -> Dict[str, str]:
    """From the fault lines of sink.txt: the number of DMISS reports of the
    TT workload and the miss count of the last one (0 without one)."""
    faults = [dict(word.split("=", 1) for word in line.split()[1:]
                   if "=" in word)
              for line in sink_lines if line.startswith("fault ")]
    counts = [fault.get("cumulative_dmiss", NA) for fault in faults
              if (fault.get("workload_id"), fault.get("type")) ==
              (TT_WORKLOAD_ID, "DMISS")]
    return {"sink_tt_dmiss_reports": str(len(counts)),
            "sink_tt_dmiss_count": counts[-1] if counts else "0"}


def task_count(text: str, task: str) -> int:
    """"cbs_task:1,tt_task:2", "tt_task" -> 2; 0 for a task not listed."""
    found = dict(item.rsplit(":", 1) for item in text.split(",")
                 if ":" in item)
    return int(found.get(task, "0"))


def _reported_once(threshold: str, forwarded: str, without_dmiss: str,
                   at_o: str, at_sink: str, count: str) -> bool:
    return (int(threshold), int(forwarded) - int(without_dmiss),
            task_count(at_o, TT_TASK), int(at_sink)) == (1, 1, 1, 1) and \
        int(count) > MAX_DMISS


# ---------------------------------------------------------------- checks

def monitor_checks(run: Run) -> List[Check]:
    """The checks of both cases: every release has a verdict, one report,
    a monitor that scanned all the time, locked memory."""
    unjudged_max = HANG_UNJUDGED_MAX if run.case == D_HANG_CASE else 0
    return [
        check_keys("check_tt_final", run, (("N", "tt_final_lines"),),
                   equals("1")),
        check_keys("check_tt_identity", run,
                   (("N", "tt_open"), ("N", "tt_unjudged"),
                    ("N", "tt_closed_by_update"), ("N", "tt_unbound")),
                   _identity(unjudged_max)),
        check_keys("check_dmiss_reported_once", run,
                   (("N", "tt_dmiss_threshold"), ("N", "faults_forwarded"),
                    ("N", "faults_forwarded_without_dmiss"),
                    ("O", "o_fault_type_1_task_counts"), SINK_TT_REPORTS,
                    SINK_TT_COUNT), _reported_once),
        check_keys("check_scan", run, (("N", "tt_scans"), T0, WINDOW_END),
                   lambda scans, t0, end: int(scans) >=
                   SCAN_SHARE * SCANS_PER_S * (float(end) - float(t0))),
        check_keys("check_memory_locked", run, (("N", "memory_locked"),),
                   equals("1")),
    ]


def late_checks(run: Run) -> List[Check]:
    return [
        check_keys("check_tt_none_on_time", run, (ON_TIME,), equals("0")),
        check_keys("check_tt_missed_rate", run, (MISSED, T0, WINDOW_END),
                   lambda missed, t0, end: int(missed) >=
                   releases(t0, end) - JOBS_PER_S * START_LAG_S),
        check_keys("check_report_delay", run, (FIRST_REPORT, T0),
                   _delay_within(LATE_REPORT_MAX_S)),
    ]


def _on_time_until_freeze(on_time: str, t0: str, freeze: str) -> bool:
    most = releases(t0, freeze)
    return most - JOBS_PER_S * START_LAG_S <= int(on_time) <= most


def _missed_from_freeze(missed: str, freeze: str, window_end: str,
                        resume: str) -> bool:
    """Every release from the freeze to the stop of timpani-n, which is
    between the window end and the resume. The upper side leaves room for
    MAX_DMISS misses before the freeze (check_no_miss_before_freeze)."""
    return releases(freeze, window_end) - EDGE_JOBS <= int(missed) <= \
        releases(freeze, resume) + EDGE_JOBS + MAX_DMISS


def check_no_miss_before_freeze(run: Run) -> Check:
    """pass, or a record: a real miss before the fault is a finding about
    the platform, and the monitor is right to count it."""
    needs = (FIRST_DMISS, FREEZE)
    early = check_keys(EARLY_MISS_CHECK, run, needs,
                       lambda first, freeze: float(first) < float(freeze))
    if early.verdict == PASS:
        return Check(EARLY_MISS_CHECK, RECORD, (), REASON_EARLY_MISS)
    return check_keys(EARLY_MISS_CHECK, run, needs,
                      lambda first, freeze: float(first) >= float(freeze))


def hang_checks(run: Run) -> List[Check]:
    return [
        check_keys("check_freeze", run, (FREEZE, RESUME),
                   lambda freeze, resume: float(resume) > float(freeze)),
        check_keys("check_tt_on_time_before", run, (ON_TIME, T0, FREEZE),
                   _on_time_until_freeze),
        check_keys("check_tt_missed_after", run,
                   (MISSED, FREEZE, WINDOW_END, RESUME),
                   _missed_from_freeze),
        check_no_miss_before_freeze(run),
        check_keys("check_report_delay", run, (FIRST_REPORT, FREEZE),
                   _delay_within(REPORT_DELAY_MAX_S)),
    ]


def case_checks(run: Run) -> List[Check]:
    if run.case == D_LATE_CASE:
        return late_checks(run)
    if run.case == D_HANG_CASE:
        return hang_checks(run)
    return []


def d_checks(run: Run, common: Sequence[Check]) -> Tuple[Check, ...]:
    """The common checks without the sink check, the three checks taken
    from series B, then the series D ones."""
    base = [c for c in common if c.name != SINK_CHECK]
    from_b = [c for c in b_common_checks(run) if c.name in B_COMMON_NAMES]
    return tuple(base + from_b + monitor_checks(run) + case_checks(run))


# ---------------------------------------------------------------- records

# CPU time of the monitor thread (n_mon_*) and of all threads of timpani-n
# (n_all_*) from the window start to its end: r_case_threads.py.
THREAD_RECORD_KEYS: Tuple[Key, ...] = tuple(("R", k) for k in (
    "n_mon_tid", "n_mon_run_ns_delta", "n_mon_slices_delta",
    "n_mon_interval_s", "n_mon_cpu_pct", "n_mon_run_ns_per_slice",
    "n_mon_last_cpu", "n_all_run_ns_delta", "n_all_cpu_pct",
    "n_threads_unmatched"))
D_RECORD_KEYS: Tuple[Key, ...] = (
    tuple(("N", k) for k in (
        "tt_final_lines", "tt_released", "tt_on_time", "tt_late",
        "tt_expired", "tt_missed", "tt_open", "tt_unjudged",
        "tt_closed_by_update", "tt_unbound", "tt_scans", "tt_scan_overrun",
        "tt_counter_lines", "tt_dmiss_within_limit", "tt_dmiss_no_limit",
        "tt_dmiss_threshold", "tt_dmiss_lines_in_window",
        "tt_dmiss_threshold_before_window", "tt_dmiss_first_unix",
        "tt_dmiss_threshold_first_unix", "faults_forwarded",
        "faults_forwarded_without_dmiss", "tables_received",
        "tt_dmiss_not_reported", "memory_locked"))
    + tuple(("O", f"o_faults_received_type_{t}")
            for t in ("0", "1", "2", "3", "4", "other"))
    + (("O", "o_fault_type_1_task_counts"), SINK_FAULTS, SINK_DMISS,
       SINK_TT_REPORTS, SINK_TT_COUNT)
    + tuple(("A", k) for k in ("p_frames", "p_published",
                               "c_frames_in_window"))
    + THREAD_RECORD_KEYS)
HANG_RECORD_KEYS: Tuple[Key, ...] = (FREEZE, RESUME, ("R", "freeze_error"),
                                     ("R", "resume_error"),
                                     ("R", "producer_stop_signal"))

D_RECORDS: Tuple[Tuple[Callable[[str], bool], Tuple[Key, ...]], ...] = (
    (is_d_case, D_RECORD_KEYS),
    (lambda c: c == D_HANG_CASE, HANG_RECORD_KEYS),
)


def _sink_minus_dmiss(run: Run) -> str:
    """Other reports at the sink, for example those of the Event path."""
    number = difference(run, SINK_FAULTS, SINK_DMISS)
    return NA if number is None else str(number)


def _seconds_after(start_key: Key, key: Key) -> Callable[[Run], str]:
    """Seconds from a time of result.txt to a stamped line of timpani-n."""
    def compute(run: Run) -> str:
        stamp, start = value(run, *key), value(run, *start_key)
        if stamp is None or start is None:
            return NA
        try:
            return f"{float(stamp) - float(start):.6f}"
        except ValueError:
            return NA
    return compute


D_DERIVED: Tuple[Tuple[Callable[[str], bool], str,
                       Callable[[Run], str]], ...] = (
    (is_d_case, "sink_minus_dmiss", _sink_minus_dmiss),
    (lambda c: c == D_LATE_CASE, "dmiss_report_after_t0_s",
     _seconds_after(T0, FIRST_REPORT)),
    (lambda c: c == D_HANG_CASE, "dmiss_first_after_freeze_s",
     _seconds_after(FREEZE, FIRST_DMISS)),
    (lambda c: c == D_HANG_CASE, "dmiss_report_after_freeze_s",
     _seconds_after(FREEZE, FIRST_REPORT)),
)
