# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/perf. The numbers are synthetic.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests/test_perf.py -v
"""

import importlib.util
import ipaddress
import json
import re
from pathlib import Path

import pytest

PERF_DIR = Path(__file__).resolve().parent.parent / "perf"
SPEC = importlib.util.spec_from_file_location("perf_analyze",
                                              PERF_DIR / "analyze.py")
perf = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(perf)

ENV = {"device": "x1", "kernel": "6.12.0-rt", "arch": "aarch64",
       "window_s": "3600", "cpus": "tt:3", "partition": "isolated",
       "isolated": "2-3", "governor": "performance",
       "rt_runtime_us": "950000", "commit": "c1", "changed_files": "0"}


def probe(hist, **changes):
    task = {"samples": sum(hist.values()), "late": 0, "wrong_cpu": 0,
            "release_unreadable": 0, "lat_neg": 0, "lat_over": 0,
            "resp_over": 0, "lat_max_ns": max(hist) * 1000, "skipped": 0,
            "lat_hist_us": {str(k): v for k, v in hist.items()},
            "resp_hist_us": {"1010": sum(hist.values())}}
    task.update(changes)
    return {"windows_done": 1, "tasks": [task]}


def add_run(root, name, data, env=None, result="completed"):
    run = root / name
    run.mkdir()
    (run / "runner.log").write_text(f"1.0 result={result}\n")
    (run / "env.txt").write_text(
        "".join(f"{k}={v}\n" for k, v in {**ENV, **(env or {})}.items()))
    if data is not None:
        (run / "probe.json").write_text(json.dumps(data))
    return run


def hist_with_tail(tail_us, count=200000):
    # 0.02 % of the jobs in the tail puts p99.99 there.
    return {10: count - count // 5000, tail_us: count // 5000}


def test_quantile_is_nearest_rank_and_open_ended():
    assert perf.quantile({1: 5, 2: 5}, 0.5) == 1
    assert perf.quantile({1: 5, 2: 5}, 0.51) == 2
    assert perf.quantile({1: 9}, 1.0, above=1) is None
    assert perf.quantile({}, 0.5) is None


def test_p9999_needs_100k_samples():
    assert perf.quantiles({5: 99999})["p99.99"] is None
    assert perf.quantiles({5: 100000})["p99.99"] == 5


@pytest.mark.parametrize("tail, verdict", [(110, "pass"), (111, "fail"),
                                           (90, "pass")])
def test_l2_effect_limit(tmp_path, tail, verdict):
    add_run(tmp_path, "TT.timing.1", probe(hist_with_tail(100)))
    add_run(tmp_path, "L2.timing.1", probe(hist_with_tail(tail)))
    summary = perf.summarize(tmp_path)
    assert summary["l2_effect"]["L2"] == {"difference_us": tail - 100,
                                          "verdict": verdict}
    assert perf.has_failure(summary) == (verdict == "fail")


@pytest.mark.parametrize("change, failed", [
    ({"skipped": 3}, "skipped_releases=3"),
    ({"late": 1}, "late_jobs=1"),
    ({"lat_over": 2}, "jitter_ge_limit=2"),
    ({"resp_hist_us": {"2000": 4}}, "end_after_slot=4"),
    ({"lat_hist_us": {"999": 1, "1000": 1}}, "jitter_ge_limit=1"),
    ({"wrong_cpu": 1}, "unusable_jobs=1"),
])
def test_criteria_of_a_timing_run(tmp_path, change, failed):
    add_run(tmp_path, "TT.timing.1", probe({10: 10}, **change))
    summary = perf.summarize(tmp_path)
    assert summary["runs"]["TT.timing.1"]["failed"] == [failed]
    assert perf.has_failure(summary)


def test_observe_and_incomplete_runs_do_not_enter_the_result(tmp_path):
    add_run(tmp_path, "TT.timing.1", probe({10: 200000}))
    add_run(tmp_path, "TT.observe.1", probe({500: 200000}))
    add_run(tmp_path, "TT.timing.2", probe({900: 200000}), result="failed")
    summary = perf.summarize(tmp_path)
    assert summary["cases"]["TT"]["runs"] == 1
    assert summary["cases"]["TT"]["jitter_max_us"] == 10
    assert perf.has_failure(summary)  # the failed run is reported


def test_repeats_are_pooled(tmp_path):
    add_run(tmp_path, "TT.timing.1", probe({10: 60000}))
    add_run(tmp_path, "TT.timing.2", probe({20: 60000}))
    case = perf.summarize(tmp_path)["cases"]["TT"]
    assert (case["runs"], case["jobs"]) == (2, 120000)
    assert case["jitter_us"]["p99.99"] == 20


def test_mixed_conditions_are_not_judged(tmp_path):
    add_run(tmp_path, "TT.timing.1", probe(hist_with_tail(100)))
    add_run(tmp_path, "L2.timing.1", probe(hist_with_tail(100)),
            env={"kernel": "other"})
    summary = perf.summarize(tmp_path)
    assert summary["mixed_conditions"] == ["kernel"]
    assert summary["l2_effect"] == {}
    assert perf.has_failure(summary)


@pytest.mark.parametrize("env, tail, expected", [
    ({"commit": "c2"}, 110, {"TT": {"difference_us": 10, "verdict": "pass"}}),
    ({}, 111, {"TT": {"difference_us": 11, "verdict": "investigate"}}),
    ({"kernel": "other"}, 100,
     {"verdict": "not_comparable", "differs": ["kernel"]}),
])
def test_baseline(tmp_path, env, tail, expected):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir(), new.mkdir()
    add_run(old, "TT.timing.1", probe(hist_with_tail(100)))
    add_run(new, "TT.timing.1", probe(hist_with_tail(tail)), env=env)
    summary = perf.summarize(new, perf.summarize(old))
    assert summary["against_baseline"] == expected


def test_n_log_counters_and_replenishment():
    out = perf.n_log_summary(
        "[main] memory locked: mlockall(MCL_CURRENT | MCL_FUTURE)\n"
        "[TtMissReporter] TT final counters: idx=0 owner_epoch=2 released=100"
        " on_time=98 late=1 expired=1 unjudged=0 closed_by_update=0 unbound=0\n"
        "[main] Backup replenisher stats: running=1 promotions=200"
        " late_max_us=900 late_le_100us=150 final=1\n")
    assert out["memory_locked"]
    assert out["tt_counters"] == {"released": 100, "on_time": 98, "late": 1,
                                  "expired": 1, "unjudged": 0}
    assert out["replenishment"] == {"count": 200, "within_100us_pct": 75.0,
                                    "max_us": 900}
    assert perf.n_log_summary("")["tt_counters"] is None


def test_usage_of_timpani_n(tmp_path):
    (tmp_path / "usage_start.txt").write_text("uptime_s=100.0\ncpu_ns=0\n")
    end = "uptime_s=110.0\ncpu_ns=50000000\npeak_rss_kib=2048\nthreads=17\n"
    (tmp_path / "usage_end.txt").write_text(end)
    assert perf.usage_summary(tmp_path) == {
        "cpu_pct": 0.5, "peak_rss_mib": 2.0, "threads": 17}
    (tmp_path / "usage_end.txt").write_text("uptime_s=110.0\ncpu_ns=\n")
    assert perf.usage_summary(tmp_path) is None


def test_observe_bins():
    out = perf.observe_summary(
        '{"type": "attached_probes", "data": {"probes": 4}}\n'
        '{"type": "map", "data": {"@tt_wake_us": {"5": 1, "1012": 1}}}\n')
    assert out["tt_wake_us"]["samples"] == 2
    assert out["tt_wake_us"]["max_us"] == 1200


def test_cyclictest():
    rows = perf.cyclictest_summary(
        "000001 000005 000000\n000002 000000 000005\n"
        "# Max Latencies: 00001 00002\n# Histogram Overflows: 00000 00000\n")
    assert [r["samples"] for r in rows] == [5, 5]
    assert [r["max_us"] for r in rows] == [1, 2]


def test_empty_series_is_a_failure(tmp_path):
    assert perf.main([str(tmp_path)]) == 1


PRIVATE = {
    "home directory": re.compile(r"/(?:home|Users)/[A-Za-z0-9]"),
    "user at host": re.compile(r"\b[\w.-]+@[\w-]+(?:\.[\w-]+)*\b"),
    "MAC address": re.compile(r"\b(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b"),
    "disk id": re.compile(r"UUID=[0-9A-Fa-f]"),
}
IPV4 = re.compile(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])")


def private_data(text):
    found = [kind for kind, pattern in PRIVATE.items() if pattern.search(text)]
    for match in IPV4.findall(text):
        try:
            address = ipaddress.ip_address(match)
        except ValueError:
            continue
        if not address.is_loopback:
            found.append("IP address")
    return found


@pytest.mark.parametrize("path", sorted(p for p in PERF_DIR.rglob("*")
                                        if p.is_file() and p.suffix != ".pyc"),
                         ids=lambda p: p.name)
def test_no_private_data_in_the_tools(path):
    assert private_data(path.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize("text", ["/home/" + "someone/x", "10.0" + ".0.7",
                                  "someone" + "@board", "PARTUUID=" + "12ab"])
def test_private_data_is_found(text):
    assert private_data(text)
