#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Summary of the bundle B (and old bundle R) runs of one device (design F,
G with C-1; runner.md section 9; bundle B spec section 2): one row per run
with check_<name>=pass|fail|record and the recorded keys, one reading line
per R6 case, the R6-0 lines (only with r_config.RUN_R6_0, off for bundle
B) and a summary line. The checks of B cases are in r_summary_b.py, those
of E cases (series E, the Event core) in r_summary_e.py, those of D cases
(series D, the Deadline Miss Monitor) in r_summary_d.py. Only reads;
output on stdout.

Usage:
    r_summary.py --device <a|b1|b2> [--series B|D|E|S] [--tree pr|dev]
                 [--runs-dir DIR] [--r6-0-dir DIR]
With --series only the runs of the cases of that series are rows, in its
order; without it every run of the code commit is a row. --series S gives
the rows and the stall_summary line of r_summary_s.py for the tree
(--tree, default pr; dev only with series S).
Defaults: $HOME/t26s2/out/r and $HOME/t26s2/out/r6_0 of the user who
called sudo (or of the current user).

A pass/fail check whose input is missing, "n/a" or "-" gives fail and the
key is listed in missing=. Values are printed with spaces replaced by "_",
so that every row stays a list of key=value words.

Exit status: 0; 1 the runs directory cannot be read; 2 usage.
"""

from __future__ import annotations

import argparse
import os
import pwd
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import (Callable, Dict, List, Mapping, Optional, Sequence,
                    Tuple)

import r_summary_olost
import r_summary_p1
import r_summary_s
from r_config import (ALL_SERIES, CODE_COMMIT7, DEFAULT_CONFIG, DEFAULT_TREE,
                      OPEN_7_DOMINANT_SHARE, OPEN_7_R6X_MAX_FOREIGN_RUN_MS,
                      OPEN_7_R6X_MAX_IRQ, RUN_R6_0, SERIES_B, SERIES_S,
                      SOURCE_TREES, Device, paths_for, series_for,
                      series_of_case)
from r_summary_b import (B_DERIVED, B_RECORDS, KICK_SLOWED_RECORD_CASES,
                         b_checks, is_b_case)
from r_summary_core import (FAIL, NA, PASS, RECORD, UNKNOWN_VALUES, Check,
                            Run, check_keys, device_of, equals, positive,
                            read_keys, value)
from r_summary_d import (D_DERIVED, D_RECORDS, d_checks, is_d_case,
                         tt_dmiss_keys)
from r_summary_e import E_DERIVED, E_RECORDS, e_checks, is_e_case

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
SOURCES = {"R": "result.txt", "N": "n_stats.txt", "O": "o_stats.txt",
           "A": "app_stats.txt", "K": "kmsg_stats.txt",
           "I": "irq_stats.txt", "G": "gp_stats.txt", "ET": "gpev_tt.txt",
           "EC": "gpev_cbs.txt", "E": "evt_stats.txt"}
CPU_LINE_RE = re.compile(r"^cpu (\S+) (.*)$")
CPU_COUNT_RE = re.compile(r"C(\d+)=(\d+)")
TERMS = ("tt", "wakelat", "oncpu", "offcpu", "gap")
R6_CASES = ("R6-T", "R6-D", "R6-A", "R6-S", "R6-X")
N_ZERO = ("bpf_load_failed", "replenisher_probe_failed",
          "replenisher_start_failed", "replenisher_not_running",
          "replenisher_fifo_not_applied", "cbs_cpu_not_isolated",
          "cbs_entries_rejected")
PLACEMENT = tuple(f"placement_S{k}_ok" for k in range(4))
TT_KEYS = ("tt_short", "tt_long", "tt_pairs_long_short",
           "tt_pairs_short_long", "tt_short_unpaired",
           "tt_short_unpaired_offset_step", "tt_gap", "tt_missing",
           "offset_step_near_short")
CBS_KEYS = ("cbs_short", "cbs_short_paired", "rows_k_0", "rows_k_gt_1") + \
    tuple(f"dominant_{t}_share" for t in TERMS + ("none",)) + \
    ("tt_split_share",)
C1_RECORDS = ("published_not_processed", "backlog_at_window_end",
              "c_processed_by_window_end") + tuple(
    f"c_{name}_ms_{q}" for name in ("done_spacing", "cpu", "wait")
    for q in ("p50", "p99", "max"))
RECORDS: Tuple[Tuple[Callable[[str], bool], Tuple[Tuple[str, str], ...]],
               ...] = (
    (lambda c: not (is_b_case(c) or is_e_case(c) or is_d_case(c)),
     (("N", "faults_forwarded"),
                      ("N", "faults_forwarded_without_dmiss"),
                      ("O", "o_retry_queued"),
                      ("R", "cbs_task_migrations_delta"))),
    (lambda c: c in ("R1-b", "R2-b"),
     tuple(("N", k) for k in ("late_within_100us_pct",
                              "late_within_1000us_pct", "stats_late_max_us",
                              "stats_wake_late_max_us"))),
    (lambda c: c in ("R2-a", "R2-b"), tuple(("A", k) for k in C1_RECORDS)),
    (lambda c: c == "R3",
     (("K", "scx_ev_enq_skip_migration_disabled_running"),
      ("K", "scx_ev_enq_skip_migration_disabled_end"))),
    (lambda c: c == "R5",
     tuple(("R", k) for k in ("stop_sent_unix", "scx_disabled_after_stop_s",
                              "timpani_n_exited_after_stop"))
     + tuple(("K", k) for k in ("kmsg_new_lines", "kmsg_new_sched_ext",
                                "kmsg_new_stall",
                                "kmsg_after_disable_reason"))),
    (lambda c: c.startswith("R6-"), tuple(("ET", k) for k in TT_KEYS)),
    (lambda c: c.startswith("R6-") and c != "R6-T",
     tuple(("EC", k) for k in CBS_KEYS)),
) + B_RECORDS + E_RECORDS + D_RECORDS + r_summary_p1.P1_RECORDS
# Records computed from two keys: (applies to case, name, run -> text).
DERIVED = B_DERIVED + E_DERIVED + D_DERIVED


@dataclass(frozen=True)
class RunRow:
    run: Run
    checks: Tuple[Check, ...]


# ----------------------------------------------------------------- input

def parse_cpu_line(line: str) -> Optional[Tuple[str, Dict[int, int]]]:
    """"cpu tt_task C31=6000 C30=2" -> ("tt_task", {31: 6000, 30: 2})."""
    match = CPU_LINE_RE.match(line)
    if match is None:
        return None
    return match.group(1), {int(cpu): int(count) for cpu, count in
                            CPU_COUNT_RE.findall(match.group(2))}


def read_sink(path: Path) -> Dict[str, str]:
    """The last summary line and the DMISS reports of the TT workload; {}
    without a summary line (the sink did not end normally)."""
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError:
        return {}
    summaries = [line for line in lines if line.startswith("summary ")]
    if not summaries:
        return {}
    fields = dict(part.split("=", 1) for part in summaries[-1].split()[1:]
                  if "=" in part)
    return {**{f"sink_{key}": value for key, value in fields.items()},
            **tt_dmiss_keys(lines)}


def read_cpu_tt(path: Path) -> Optional[Dict[int, int]]:
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError:
        return None
    for line in lines:
        parsed = parse_cpu_line(line)
        if parsed is not None and parsed[0] == "tt_task":
            return parsed[1]
    return None


def read_run(run_dir: Path, case: str, rep: int) -> Run:
    files = {**SOURCES, **r_summary_olost.sources(case)}
    data = {source: read_keys(run_dir / name)
            for source, name in files.items()}
    data["S"] = read_sink(run_dir / "sink.txt")
    return Run(run_dir.name, case, rep, data,
               read_cpu_tt(run_dir / "gp_stats.txt"))


def find_runs(device: str, runs_dir: Path,
              series: Optional[str] = None) -> Tuple[Run, ...]:
    """Runs of the device, in series order; unknown names last by name.
    With a series, only the runs of its cases."""
    pattern = re.compile(rf"^{re.escape(device)}_{CODE_COMMIT7}_"
                         r"(?P<case>.+)_(?P<rep>\d+)$")
    order = {item: index for index, item in
             enumerate(series_for(DEFAULT_CONFIG, device,
                                  series or SERIES_B))}
    found = []
    for entry in runs_dir.iterdir():
        match = pattern.match(entry.name)
        if match is None or not entry.is_dir():
            continue
        if series is not None and \
                series_of_case(match.group("case")) != series:
            continue
        key = (match.group("case"), int(match.group("rep")))
        found.append((order.get(key, len(order)), entry.name,
                      read_run(entry, *key)))
    return tuple(run for _, _, run in sorted(found, key=lambda f: f[:2]))


# ---------------------------------------------------------------- checks

def _device(run: Run) -> Optional[Device]:
    return DEFAULT_CONFIG.devices.get(device_of(run))


def check_tt_migrations(run: Run) -> Check:
    raw = run.data["R"].get("tt_task_migrations_delta")
    if raw == NA:
        return Check("check_tt_migrations", RECORD, ())
    return check_keys("check_tt_migrations", run,
                      (("R", "tt_task_migrations_delta"),), equals("0"))


def check_replenisher(run: Run) -> Check:
    watches = "0" if run.case == "R6-T" else "1"
    return check_keys(
        "check_n_replenisher", run,
        (("N", "replenisher_started"), ("N", "stats_running"),
         ("N", "replenisher_watches_last")),
        lambda started, stats, last: (started, stats, last) ==
        ("1", "1", watches))


def check_kick(run: Run) -> Check:
    if run.case in KICK_SLOWED_RECORD_CASES:      # bundle B C5
        return Check("check_n_kick_slowed", RECORD, ())
    needs = ("kick_runs_failed_last", "slowed_down_last")
    missing = tuple(k for k in needs if k not in run.data["N"])
    if missing:
        return Check("check_n_kick_slowed", FAIL, missing)
    ok = all(run.data["N"][k] == "-" for k in needs)
    return Check("check_n_kick_slowed", PASS if ok else FAIL, ())


def check_no_promote(run: Run) -> Check:
    if not run.data["N"]:
        return Check("check_no_promote_stats", FAIL, ("stats_promote_stats",))
    ok = "stats_promote_stats" not in run.data["N"]
    return Check("check_no_promote_stats", PASS if ok else FAIL, ())


def record_unless(name: str, run: Run, record_case: str,
                  needs: Tuple[Tuple[str, str], ...]) -> Check:
    if run.case == record_case:
        return Check(name, RECORD, ())
    return check_keys(name, run, needs, equals("0"))


def check_gpdata_tt_cpu(run: Run) -> Check:
    device = _device(run)
    if run.cpu_tt is None or device is None:
        return Check("check_gpdata_tt_cpu", FAIL, ("cpu_tt_task",))
    ok = set(run.cpu_tt) == {device.tt_cpu}
    return Check("check_gpdata_tt_cpu", PASS if ok else FAIL, ())


def check_r6x_clean(run: Run) -> Check:
    device = _device(run) or DEFAULT_CONFIG.devices["a"]
    needs = tuple(("I", f"irq_cpu{cpu}_without_local_timer")
                  for cpu in (device.cbs_cpu, device.tt_cpu)) + \
        (("R", "foreign_run_ms_S1_S3"),)
    return check_keys(
        "check_r6x_clean", run, needs,
        lambda first, second, foreign:
        int(first) <= OPEN_7_R6X_MAX_IRQ and
        int(second) <= OPEN_7_R6X_MAX_IRQ and
        float(foreign) <= OPEN_7_R6X_MAX_FOREIGN_RUN_MS)


def common_checks(run: Run) -> List[Check]:
    return [
        check_keys("check_result", run, (("R", "result"),),
                   equals("completed")),
        check_keys("check_placement", run, tuple(("R", k)
                                                 for k in PLACEMENT),
                   equals("1")),
        check_keys("check_registered_tids", run,
                   (("R", "registered_tids_ok"),), equals("1")),
        check_tt_migrations(run),
        check_keys("check_tt_last_cpu", run, (("R", "tt_task_last_cpu_ok"),),
                   equals("1")),
        check_keys("check_n_zero_counts", run, tuple(("N", k)
                                                     for k in N_ZERO),
                   equals("0")),
        check_replenisher(run), check_kick(run), check_no_promote(run),
        check_keys("check_o_notify_failed", run, (("O", "o_notify_failed"),),
                   equals("0")),
        check_keys("check_sink_faults", run,
                   (("S", "sink_faults"), ("N", "faults_forwarded")),
                   lambda sink, forwarded: int(sink) == int(forwarded)),
        record_unless("check_kmsg_stall", run, "R5",
                      (("K", "kmsg_new_stall"),)),
        record_unless("check_scx_stable", run, "R5",
                      (("R", "scx_changes_before_stop"),)),
    ]


def run_checks(run: Run) -> Tuple[Check, ...]:
    """Every check of a run; B cases get theirs from r_summary_b, E cases
    from r_summary_e, D cases from r_summary_d, and r_summary_p1 adds the
    P1 changes."""
    if is_b_case(run.case):
        checks = b_checks(run, common_checks(run))
    elif is_e_case(run.case):
        checks = e_checks(run, common_checks(run))
    elif is_d_case(run.case):
        checks = d_checks(run, common_checks(run))
    else:
        checks = tuple(common_checks(run) + case_checks(run))
    return r_summary_p1.adjust(run, checks)


def case_checks(run: Run) -> List[Check]:
    checks: List[Check] = []
    if run.case.startswith("R6-"):
        checks.append(check_gpdata_tt_cpu(run))
    if run.case in ("R1-b", "R2-b"):
        checks.append(check_keys(
            "check_throttle", run,
            (("N", "faults_forwarded_without_dmiss"), ("N", "stats_refills"),
             ("N", "stats_kicks")), positive))
    if run.case == "R2-b":
        for key in ("processed_duplicates", "processed_out_of_order",
                    "processed_skipped"):
            checks.append(check_keys(f"check_{key}", run, (("A", key),),
                                     equals("0")))
        checks.append(check_keys("check_c_frames_in_window", run,
                                 (("A", "c_frames_in_window"),), positive))
    if run.case == "R3":
        checks.append(check_keys("check_scx_enabled_until_stop", run,
                                 (("R", "scx_enabled_until_stop"),),
                                 equals("1")))
    if run.case == "R6-X":
        checks.append(check_r6x_clean(run))
    return checks


# ----------------------------------------------------------------- output

def shown(text: Optional[str]) -> str:
    return NA if text is None else text.replace(" ", "_")


def row_line(row: RunRow) -> str:
    run = row.run
    parts = [f"run={run.name}", f"case={run.case}", f"rep={run.rep}",
             f"result={shown(run.data['R'].get('result'))}"]
    for check in row.checks:
        parts.append(f"{check.name}={check.verdict}")
        if check.reason:
            parts.append(f"reason_{check.name}={check.reason}")
    for applies, keys in RECORDS:
        if applies(run.case):
            parts += [f"{key}={shown(value(run, source, key))}"
                      for source, key in keys]
    parts += [f"{name}={compute(run)}" for applies, name, compute in DERIVED
              if applies(run.case)]
    missing = [key for c in row.checks for key in c.missing]
    parts.append(f"missing={','.join(missing) or 'none'}")
    return " ".join(parts)


def verdict(row: RunRow, name: str) -> Optional[str]:
    return next((c.verdict for c in row.checks if c.name == name), None)


def counted(row: RunRow) -> bool:
    return verdict(row, "check_result") == PASS and \
        verdict(row, "check_placement") == PASS and \
        verdict(row, "check_r6x_clean") in (None, PASS)


def share_mins(data: Sequence[Mapping[str, str]]) -> Dict[str, str]:
    mins: Dict[str, str] = {}
    for term in TERMS:
        raw = [d.get(f"dominant_{term}_share") for d in data]
        if not data or any(v in (None, *UNKNOWN_VALUES) for v in raw):
            mins[term] = NA
            continue
        mins[term] = f"{min(float(v) for v in raw):.3f}"
    return mins


def dominant(mins: Mapping[str, str]) -> str:
    if any(v == NA for v in mins.values()):
        return NA
    return next((t for t in TERMS
                 if float(mins[t]) >= OPEN_7_DOMINANT_SHARE), "none")


def r6_lines(rows: Sequence[RunRow]) -> List[str]:
    lines: List[str] = []
    for case in R6_CASES:
        case_rows = [r for r in rows if r.run.case == case]
        if not case_rows:
            continue
        good = [r for r in case_rows if counted(r)]
        mins = share_mins([r.run.data["EC"] for r in good])
        best = NA if case == "R6-T" or not good else dominant(mins)
        lines.append(f"r6 case={case} runs={len(case_rows)} "
                     f"counted={len(good)} dominant={best} " +
                     " ".join(f"share_min_{t}={mins[t]}" for t in TERMS))
        lines.append(r6tt_line(case, [r.run.data["ET"] for r in good]))
    return lines


def _sum(data: Sequence[Mapping[str, str]], key: str) -> Optional[int]:
    raw = [d.get(key) for d in data]
    if any(v is None or not v.isdigit() for v in raw):
        return None
    return sum(int(v) for v in raw)


def r6tt_line(case: str, data: Sequence[Mapping[str, str]]) -> str:
    sums = {key: _sum(data, key) for key in TT_KEYS}
    clock = sums["tt_short_unpaired_offset_step"]
    unpaired = sums["tt_short_unpaired"]
    unexplained = None if clock is None or unpaired is None \
        else unpaired - clock
    items = (("tt_short", sums["tt_short"]),
             ("late_release", sums["tt_pairs_long_short"]),
             ("short_long", sums["tt_pairs_short_long"]), ("clock", clock),
             ("unexplained", unexplained), ("tt_gap", sums["tt_gap"]),
             ("tt_missing", sums["tt_missing"]))
    return f"r6tt case={case} counted={len(data)} " + " ".join(
        f"{key}={NA if v is None else v}" for key, v in items)


def r6_0_lines(directory: Path) -> List[str]:
    if not directory.is_dir():
        return ["r6_0 dir=missing"]
    lines: List[str] = []
    pools: Dict[Tuple[str, str], List[Dict[str, str]]] = {}
    for path in sorted(directory.glob("*.txt")):
        parts = path.stem.rsplit("_", 2)
        if len(parts) != 3:
            continue
        set_name, _, mode = parts
        data = read_keys(path)
        keys = TT_KEYS if mode == "tt" else CBS_KEYS
        lines.append(f"r6_0 file={path.name} "
                     f"result={shown(data.get('result'))} " + " ".join(
                         f"{k}={shown(data.get(k))}" for k in keys))
        pools.setdefault((set_name, mode), []).append(data)
    for (set_name, mode), items in sorted(pools.items()):
        ok = [d for d in items if d.get("result") == "ok"]
        line = (f"r6_0_pool set={set_name} mode={mode} files={len(items)} "
                f"ok={len(ok)}")
        if mode == "cbs":
            mins = share_mins(ok)
            line += f" dominant={dominant(mins) if ok else NA} " + \
                " ".join(f"share_min_{t}={mins[t]}" for t in TERMS)
        lines.append(line)
    return lines


def summary_lines(device: str, runs_dir: Path, r6_0_dir: Path,
                  series: Optional[str] = None) -> List[str]:
    """Every output line; OSError if runs_dir cannot be read."""
    rows = [RunRow(run, run_checks(run))
            for run in find_runs(device, runs_dir, series)]
    lines = [row_line(row) for row in rows]
    lines += r6_lines(rows)
    if RUN_R6_0:                     # bundle B C7: R6-0 is off the series
        lines += r6_0_lines(r6_0_dir)
    with_fail = sum(1 for row in rows
                    if any(c.verdict == FAIL for c in row.checks))
    unclean = sum(1 for row in rows
                  if verdict(row, "check_r6x_clean") == FAIL)
    lines.append(f"summary runs={len(rows)} all_pass={len(rows) - with_fail}"
                 f" with_fail={with_fail} not_counted={unclean}")
    return lines


def default_out(environ: Mapping[str, str]) -> Path:
    user = environ.get("SUDO_USER")
    try:
        home = Path(pwd.getpwnam(user).pw_dir) if user else Path.home()
    except KeyError:
        home = Path.home()
    return paths_for(home).out


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Summarise the bundle B runs of one device.")
    parser.add_argument("--device", required=True,
                        choices=sorted(DEFAULT_CONFIG.devices))
    parser.add_argument("--series", choices=sorted(ALL_SERIES))
    parser.add_argument("--tree", default=DEFAULT_TREE,
                        choices=sorted(SOURCE_TREES))
    parser.add_argument("--runs-dir", type=Path)
    parser.add_argument("--r6-0-dir", type=Path)
    try:
        args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    except SystemExit as stop:
        return EXIT_OK if stop.code == 0 else EXIT_USAGE
    if args.tree != DEFAULT_TREE and args.series != SERIES_S:
        print(f"error: tree {args.tree} is only for series {SERIES_S}",
              file=sys.stderr)
        return EXIT_USAGE
    out = default_out(os.environ)
    runs_dir = args.runs_dir or out / "r"
    r6_0_dir = args.r6_0_dir or out / "r6_0"
    try:
        if args.series == SERIES_S:
            lines = r_summary_s.summary_lines(args.device, runs_dir,
                                              args.tree)
        else:
            lines = summary_lines(args.device, runs_dir, r6_0_dir,
                                  args.series)
    except OSError as exc:
        print(f"error: the runs directory cannot be read: {exc}",
              file=sys.stderr)
        return EXIT_ERROR
    for line in lines:
        print(line)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
