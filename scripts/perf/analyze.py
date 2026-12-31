#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Summarize and judge the runs of one series directory (see README.md).

Usage:
    analyze.py SERIES_DIR [--baseline OTHER/summary.json]

Writes SERIES_DIR/summary.json and prints a table. The criteria are the
candidates of issue #131. Exit status: 0 no criterion failed, 1 a criterion
failed or a run is incomplete, 2 usage.
"""

import argparse
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

QUANTILES = {"p50": 0.5, "p99": 0.99, "p99.9": 0.999, "p99.99": 0.9999}
MIN_SAMPLES = {"p50": 1, "p99": 1000, "p99.9": 10000, "p99.99": 100000}
JITTER_MAX_US = 1000
SLOT_US = 2000
L2_EFFECT_US = 10
REGRESSION_US = 10
# A baseline is comparable only when all of these are the same.
CONDITIONS = ("device", "kernel", "arch", "window_s", "cpus", "partition",
              "isolated", "governor", "rt_runtime_us")
L2_CASES = ("L2", "L2-OVER")
RUN_DIR = re.compile(r"^(BASE|TT|L2|L2-OVER)\.(timing|observe)\.(\d+)$")
VMSTAT_KEYS = ("compact_daemon_migrate_scanned", "pgmigrate_success")


def quantile(hist, q, below=0, above=0):
    """Nearest-rank quantile of {value: count}; None in an open end."""
    total = below + sum(hist.values()) + above
    if total == 0:
        return None
    rank = math.ceil(q * total)
    seen = below
    if seen >= rank:
        return None
    for value in sorted(hist):
        seen += hist[value]
        if seen >= rank:
            return value
    return None


def quantiles(hist, below=0, above=0):
    """The quantiles for which there are enough samples; None for the rest."""
    total = below + sum(hist.values()) + above
    return {name: quantile(hist, q, below, above)
            if total >= MIN_SAMPLES[name] else None
            for name, q in QUANTILES.items()}


def int_keys(raw):
    return Counter({int(k): v for k, v in raw.items()})


def key_values(path):
    if not path.exists():
        return {}
    return dict(line.split("=", 1) for line in path.read_text().splitlines()
                if "=" in line)


def probe_summary(data):
    tasks = data["tasks"]
    jitter, response = Counter(), Counter()
    for task in tasks:
        jitter.update(int_keys(task["lat_hist_us"]))
        response.update(int_keys(task["resp_hist_us"]))

    def total(key):
        return sum(task[key] for task in tasks)

    return {
        "complete": data["windows_done"] == len(tasks),
        "jobs": total("samples"),
        "jitter_us": quantiles(jitter, total("lat_neg"), total("lat_over")),
        "jitter_max_us": max(t["lat_max_ns"] for t in tasks) / 1000,
        "jitter_ge_limit": total("lat_over") + sum(
            n for us, n in jitter.items() if us >= JITTER_MAX_US),
        "late_jobs": total("late"),
        "skipped_releases": total("skipped"),
        "end_after_slot": total("resp_over") + sum(
            n for us, n in response.items() if us >= SLOT_US),
        "unusable_jobs": total("release_unreadable") + total("lat_neg")
        + total("wrong_cpu"),
        "_jitter": jitter, "_below": total("lat_neg"),
        "_above": total("lat_over"),
    }


def n_log_summary(text):
    """TT counters of the deadline monitor and the replenisher statistics."""
    tt = Counter()
    for line in text.splitlines():
        if "TT final counters: idx=" in line or \
                "TT counters of the owner that left:" in line:
            tt.update({k: int(v) for k, v in re.findall(
                r"\b(released|on_time|late|expired|unjudged)=(\d+)", line)})
    out = {"memory_locked": "[main] memory locked" in text,
           "tt_counters": dict(tt) or None, "replenishment": None}
    final = [ln for ln in text.splitlines()
             if "replenisher stats" in ln and "final=1" in ln]
    if final:
        stats = {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", final[-1])}
        if stats.get("promotions"):
            out["replenishment"] = {
                "count": stats["promotions"],
                "within_100us_pct": round(
                    100 * stats["late_le_100us"] / stats["promotions"], 2),
                "max_us": stats["late_max_us"]}
    return out


def observe_summary(text):
    """Maps of tt_metrics.bt; keys from 1,000 on are 100 us bins."""
    maps = {}
    for line in text.splitlines():
        if line.startswith("{"):
            row = json.loads(line)
            if row.get("type") == "map":
                maps.update(row["data"])
    out = {}
    for name, raw in maps.items():
        hist = Counter()
        for key, count in int_keys(raw).items():
            hist[key if key < 1000 else (key - 1000) * 100] += count
        out[name.lstrip("@")] = {"samples": sum(hist.values()),
                                 **quantiles(hist),
                                 "max_us": max(hist, default=None)}
    return out


def cyclictest_summary(text):
    hists, overflow, maxima = (Counter(), Counter()), [0, 0], [None, None]
    for line in text.splitlines():
        if line.startswith("# Histogram Overflows:"):
            overflow = [int(x) for x in line.split(":")[1].split()]
        elif line.startswith("# Max Latencies:"):
            maxima = [int(x) for x in line.split(":")[1].split()]
        elif line[:1].isdigit():
            us, *counts = (int(x) for x in line.split())
            for hist, count in zip(hists, counts):
                if count:
                    hist[us] += count
    return [{"samples": sum(h.values()) + o, **quantiles(h, 0, o), "max_us": m}
            for h, o, m in zip(hists, overflow, maxima)]


def usage_summary(run_dir):
    """CPU share, peak memory and task count of timpani-n in the window."""
    start = key_values(run_dir / "usage_start.txt")
    end = key_values(run_dir / "usage_end.txt")
    try:
        seconds = float(end["uptime_s"]) - float(start["uptime_s"])
        cpu_ns = int(end["cpu_ns"]) - int(start["cpu_ns"])
        return {"cpu_pct": round(cpu_ns / seconds / 1e7, 2),
                "peak_rss_mib": round(int(end["peak_rss_kib"]) / 1024, 1),
                "threads": int(end["threads"])}
    except (KeyError, ValueError, ZeroDivisionError):
        return None


def vmstat_growth(run_dir):
    values = []
    for name in ("vmstat_start.txt", "vmstat_end.txt"):
        path = run_dir / name
        if not path.exists():
            return None
        values.append(dict(ln.split() for ln in path.read_text().splitlines()))
    return {k: int(values[1][k]) - int(values[0][k])
            for k in VMSTAT_KEYS if k in values[0] and k in values[1]}


def event_counts(text):
    lines = [ln for ln in text.splitlines() if ln.startswith("EVTTASK ")]
    if not lines:
        return None
    found = dict(re.findall(r"(\w+)=(\w+)", lines[-1]))
    return {k: int(found[k]) for k in
            ("posted", "accepted", "rejected_full", "done", "late") if k in found}


def run_summary(run_dir):
    def text(name):
        path = run_dir / name
        return path.read_text(errors="replace") if path.exists() else None

    log = text("runner.log") or ""
    results = re.findall(r"result=(\S+)", log)
    run = {"result": results[-1] if results else "unfinished",
           "findings": re.findall(r"finding: (.*)", log),
           "env": key_values(run_dir / "env.txt"),
           "timpani_n": usage_summary(run_dir),
           "vmstat": vmstat_growth(run_dir)}
    if (raw := text("probe.json")) is not None:
        run["tt"] = probe_summary(json.loads(raw))
    if (raw := text("n.log")) is not None:
        run["n"] = n_log_summary(raw)
    if (raw := text("observe.json")) is not None:
        run["observe"] = observe_summary(raw)
    if (raw := text("evt.log")) is not None:
        run["l2"] = event_counts(raw)
    if (raw := text("cyclictest.hist")) is not None:
        run["platform"] = cyclictest_summary(raw)
    return run


def pooled(runs):
    """TT jitter over the completed timing runs of one case."""
    hist, below, above = Counter(), 0, 0
    for run in runs:
        hist.update(run["tt"]["_jitter"])
        below += run["tt"]["_below"]
        above += run["tt"]["_above"]
    return {"runs": len(runs), "jobs": below + sum(hist.values()) + above,
            "jitter_us": quantiles(hist, below, above),
            "jitter_max_us": max(r["tt"]["jitter_max_us"] for r in runs)}


def judge_run(name, run):
    """Failed criteria of one timing run. L2-OVER is judged like the others."""
    tt, failed = run["tt"], []
    for key in ("jitter_ge_limit", "late_jobs", "skipped_releases",
                "end_after_slot", "unusable_jobs"):
        if tt[key]:
            failed.append(f"{key}={tt[key]}")
    counters = (run.get("n") or {}).get("tt_counters") or {}
    for key in ("late", "expired"):
        if counters.get(key):
            failed.append(f"tt_{key}={counters[key]}")
    if name == "L2" and run.get("l2"):
        for key in ("late", "rejected_full"):
            if run["l2"].get(key):
                failed.append(f"l2_{key}={run['l2'][key]}")
    return failed


def judge_difference(value, base, limit):
    if value is None or base is None:
        return {"difference_us": None, "verdict": "not_judged: too few samples"}
    diff = value - base
    return {"difference_us": diff, "verdict": "pass" if diff <= limit else "fail"}


def compare(cases, env, baseline):
    """Compare p99.99 with a baseline summary of the same conditions."""
    differing = [k for k in CONDITIONS
                 if env.get(k) != baseline["conditions"].get(k)]
    if differing:
        return {"verdict": "not_comparable", "differs": differing}
    out = {}
    for name, case in cases.items():
        if name not in baseline["cases"]:
            continue
        row = judge_difference(case["jitter_us"]["p99.99"],
                               baseline["cases"][name]["jitter_us"]["p99.99"],
                               REGRESSION_US)
        if row["verdict"] == "fail":
            row["verdict"] = "investigate"
        out[name] = row
    return out


def summarize(root, baseline=None):
    runs, by_case, envs = {}, {}, []
    for path in sorted(p for p in root.iterdir() if RUN_DIR.match(p.name)):
        case, mode, _ = RUN_DIR.match(path.name).groups()
        run = runs[path.name] = run_summary(path)
        complete = run["result"] == "completed"
        if case != "BASE":
            complete = complete and run.get("tt", {}).get("complete", False)
        run["complete"] = complete
        if not complete:
            continue
        envs.append(run["env"])
        if case != "BASE" and mode == "timing":
            run["failed"] = judge_run(case, run)
            by_case.setdefault(case, []).append(run)

    keys = CONDITIONS + ("commit", "changed_files")
    mixed = [k for k in keys if len({env.get(k) for env in envs}) > 1]
    cases = {name: pooled(group) for name, group in by_case.items()}
    out = {"conditions": {k: envs[0].get(k) for k in keys} if envs else {},
           "mixed_conditions": mixed, "cases": cases, "l2_effect": {},
           "runs": runs}
    if "TT" in cases and not mixed:
        for name in L2_CASES:
            if name in cases:
                out["l2_effect"][name] = judge_difference(
                    cases[name]["jitter_us"]["p99.99"],
                    cases["TT"]["jitter_us"]["p99.99"], L2_EFFECT_US)
    if baseline is not None and envs:
        out["against_baseline"] = compare(cases, envs[0], baseline)
    for run in runs.values():
        for key in [k for k in run.get("tt", {}) if k.startswith("_")]:
            del run["tt"][key]
    return out


def has_failure(summary):
    return (not summary["runs"] or bool(summary["mixed_conditions"])
            or any(not r["complete"] or r.get("failed")
                   for r in summary["runs"].values())
            or any(row["verdict"] == "fail"
                   for row in summary["l2_effect"].values()))


def print_summary(summary):
    print(f"{'run':20} {'result':12} {'jobs':>8} {'p50':>5} {'p99.99':>7} "
          f"{'max':>9} {'skips':>6}  failed criteria")
    for name, run in summary["runs"].items():
        tt = run.get("tt")
        if tt:
            q = tt["jitter_us"]
            print(f"{name:20} {run['result']:12} {tt['jobs']:8d} {q['p50']!s:>5} "
                  f"{q['p99.99']!s:>7} {tt['jitter_max_us']:9.1f} "
                  f"{tt['skipped_releases']:6d}  "
                  f"{' '.join(run.get('failed', [])) or '-'}")
        else:
            print(f"{name:20} {run['result']:12}")
        for finding in run["findings"]:
            print(f"{'':20} finding: {finding}")
    for title in ("mixed_conditions", "cases", "l2_effect", "against_baseline"):
        if summary.get(title):
            print(f"{title}: {json.dumps(summary[title])}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("series_dir", type=Path)
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args(argv)
    if not args.series_dir.is_dir():
        parser.error("SERIES_DIR is not a directory")
    baseline = json.loads(args.baseline.read_text()) if args.baseline else None
    summary = summarize(args.series_dir, baseline)
    (args.series_dir / "summary.json").write_text(
        json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print_summary(summary)
    return 1 if has_failure(summary) else 0


if __name__ == "__main__":
    sys.exit(main())
