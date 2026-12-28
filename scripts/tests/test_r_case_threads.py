# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Tests of the CPU time records of the timpani-n threads (scripts/
target-verify/r_case_threads.py): the text of n_threads_start.txt and
n_threads_end.txt from a fake /proc, and the keys computed from them. The
runs that show the files and keys together are in test_r_case_d.py (with
a monitor thread) and at the end of this file (without one, and with a
file that cannot be written).

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import sys

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TESTS_DIR)
sys.path.insert(0, os.path.join(TESTS_DIR, "r_fakes"))

import runs  # noqa: E402  (path set above)

import r_case_threads as rt  # noqa: E402
import r_place_proc  # noqa: E402
from test_r_place import make_thread  # noqa: E402

PID = 500
MON = 502
NA_KEYS = {name: "n/a" for name in rt.KEY_NAMES}


def text_of(proc, pid=PID):
    return rt.threads_text(proc, pid, lambda: 1000.25, 100)


def line(tid, policy=0, prio=0, run=0, slices=0, cpu=1):
    return (f"tid={tid} comm=timpani-n policy={policy} rt_priority={prio} "
            f"run_ns={run} wait_ns=0 slices={slices} utime_ticks=0 "
            f"stime_ticks=0 last_cpu={cpu}")


def mon(run=0, slices=0, tid=MON, cpu=1):
    return line(tid, 1, 97, run, slices, cpu)


def keys(start, end, unix=("1000.000000", "1030.000000")):
    """The keys for two files with these thread lines."""
    files = [rt.parse_threads("\n".join(
        (f"unix={at} clk_tck=100 pid={PID}", *lines)) + "\n")
        for at, lines in zip(unix, (start, end))]
    return dict(rt.thread_keys(*files))


# ------------------------------------------------------------- the files

def test_file_has_a_head_line_and_one_line_per_thread(tmp_path):
    make_thread(tmp_path, PID, PID, "timpani-n", processor=1,
                cpu_ticks=(7, 8), schedstat=(1500, 20, 13))
    make_thread(tmp_path, PID, MON, "timpani-n", processor=2, policy=1,
                rt_priority=97, schedstat=(9000, 0, 3))

    assert text_of(tmp_path) == (
        "unix=1000.250000 clk_tck=100 pid=500\n"
        "tid=500 comm=timpani-n policy=0 rt_priority=0 run_ns=1500 "
        "wait_ns=20 slices=13 utime_ticks=7 stime_ticks=8 last_cpu=1\n"
        "tid=502 comm=timpani-n policy=1 rt_priority=97 run_ns=9000 "
        "wait_ns=0 slices=3 utime_ticks=0 stime_ticks=0 last_cpu=2\n")


def test_blank_in_a_thread_name_does_not_split_the_word(tmp_path):
    make_thread(tmp_path, PID, PID, "a b) c")

    assert "tid=500 comm=a_b)_c policy=0 " in text_of(tmp_path)


def test_thread_that_ends_while_it_is_read_gives_na(tmp_path):
    (tmp_path / str(PID) / "task" / str(PID)).mkdir(parents=True)

    assert text_of(tmp_path).splitlines()[1] == (
        "tid=500 comm=n/a policy=n/a rt_priority=n/a run_ns=n/a "
        "wait_ns=n/a slices=n/a utime_ticks=n/a stime_ticks=n/a "
        "last_cpu=n/a")


@pytest.mark.parametrize("name,content,part", [
    ("stat", "nonsense", " policy=n/a rt_priority=n/a run_ns=1500000 "),
    ("schedstat", "1 2", " policy=0 rt_priority=0 run_ns=n/a "),
    ("status", "nonsense", " policy=0 rt_priority=0 run_ns=1500000 ")])
def test_file_with_unexpected_content_gives_na_for_its_fields_only(
        tmp_path, name, content, part):
    task = make_thread(tmp_path, PID, PID, "timpani-n")
    (task / name).write_text(content)

    assert part in text_of(tmp_path)


def test_schedstat_zero_with_sched_info_off_is_not_measured(tmp_path):
    make_thread(tmp_path, PID, PID, "timpani-n", schedstat=(0, 0, 0))
    make_thread(tmp_path, PID, MON, "timpani-n", schedstat=(0, 0, 0),
                nvcsw=0, nivcsw=0)

    _, ran, never_ran = text_of(tmp_path).splitlines()

    assert " run_ns=n/a wait_ns=n/a slices=n/a " in ran
    assert " run_ns=0 wait_ns=0 slices=0 " in never_ran


def test_schedstat_zero_without_a_switch_count_is_not_measured(tmp_path):
    task = make_thread(tmp_path, PID, PID, "x", schedstat=(0, 0, 0))

    assert r_place_proc.read_measured_schedstat(task, None) is None


@pytest.mark.parametrize("pid,reason", [
    (None, "not_started"), (PID, "no_process")])
def test_missing_process_gives_one_error_line(tmp_path, pid, reason):
    assert text_of(tmp_path, pid) == f"error={reason}\n"


# -------------------------------------------------------------- the keys

def test_keys_of_the_monitor_thread_and_of_all_threads():
    found = keys([line(500, run=1000), mon(run=2_000_000, slices=10)],
                 [line(500, run=61_000_000),
                  mon(run=302_000_000, slices=30_010, cpu=3)])

    assert found == {
        "n_mon_tid": "502", "n_mon_run_ns_delta": "300000000",
        "n_mon_slices_delta": "30000", "n_mon_interval_s": "30.000000",
        "n_mon_cpu_pct": "1.000", "n_mon_run_ns_per_slice": "10000",
        "n_mon_last_cpu": "3", "n_all_run_ns_delta": "360999000",
        "n_all_cpu_pct": "1.203", "n_threads_unmatched": "0"}
    assert tuple(found) == rt.KEY_NAMES


def test_thread_in_one_file_only_is_left_out_and_counted():
    found = keys([mon(run=10), line(503, run=99)],
                 [mon(run=30), line(504, run=77), line(505, run=77)])

    assert found["n_all_run_ns_delta"] == "20"
    assert found["n_threads_unmatched"] == "3"


@pytest.mark.parametrize("start,end", [
    ([mon()], [mon(), mon(tid=503)]),
    ([mon(), mon(tid=503)], [mon(), mon(tid=503)]),
    ([mon()], [mon(tid=503)]),
    ([line(MON)], [mon()]),
    ([line(MON, 1, 98)], [line(MON, 1, 98)]),
    ([line(MON, 2, 97)], [line(MON, 2, 97)])])
def test_monitor_keys_are_na_without_exactly_one_monitor_thread(start, end):
    found = keys([line(500, run=5), *start], [line(500, run=9), *end])

    mon_keys = {name for name in rt.KEY_NAMES if name.startswith("n_mon_")
                and name != "n_mon_interval_s"}
    assert {found[name] for name in mon_keys} == {"n/a"}
    assert found["n_mon_interval_s"] == "30.000000"
    assert found["n_all_run_ns_delta"] == "4"


def test_missing_field_makes_only_the_keys_that_need_it_na():
    found = keys([mon(run="n/a", slices="n/a")], [mon(run=5, slices=5)])

    assert (found["n_mon_tid"], found["n_mon_last_cpu"]) == ("502", "1")
    for name in ("n_mon_run_ns_delta", "n_mon_slices_delta",
                 "n_mon_cpu_pct", "n_mon_run_ns_per_slice",
                 "n_all_run_ns_delta", "n_all_cpu_pct"):
        assert found[name] == "n/a", name


def test_sum_is_na_if_one_thread_of_both_files_is_not_known():
    found = keys([mon(run=1), line(500, run=1)],
                 [mon(run=9), line(500, run="n/a")])

    assert found["n_mon_run_ns_delta"] == "8"
    assert found["n_all_run_ns_delta"] == "n/a"


def test_monitor_without_a_new_slice_has_no_time_per_slice():
    found = keys([mon(run=5, slices=5)], [mon(run=5, slices=5)])

    assert found["n_mon_cpu_pct"] == "0.000"
    assert found["n_mon_run_ns_per_slice"] == "n/a"


def test_value_that_goes_back_is_na():
    found = keys([mon(run=9)], [mon(run=5)])

    assert found["n_mon_run_ns_delta"] == "n/a"


@pytest.mark.parametrize("unix", [
    ("1000.0", "1000.0"), ("1000.0", "999.0"), ("n/a", "1000.0")])
def test_percent_needs_an_interval(unix):
    found = keys([mon(run=1)], [mon(run=9)], unix)

    assert found["n_mon_run_ns_delta"] == "8"
    assert (found["n_mon_cpu_pct"], found["n_all_cpu_pct"]) == ("n/a",
                                                                "n/a")


@pytest.mark.parametrize("value", ["9" * 400, "-1", "1e3", "x", ""])
def test_value_that_no_counter_can_have_is_na_and_raises_nothing(value):
    found = keys([mon()], [mon(run=value, slices=1)])

    assert {found[name] for name in (
        "n_mon_run_ns_delta", "n_mon_cpu_pct", "n_mon_run_ns_per_slice",
        "n_all_run_ns_delta", "n_all_cpu_pct")} == {"n/a"}


@pytest.mark.parametrize("unix", ["nan", "inf", "-1.0", "x"])
def test_time_that_is_not_a_clock_value_is_na(unix):
    found = keys([mon()], [mon(run=8, slices=1)], ("1.0", unix))

    assert (found["n_mon_interval_s"], found["n_mon_cpu_pct"]) == ("n/a",
                                                                   "n/a")
    assert found["n_mon_run_ns_delta"] == "8"


@pytest.mark.parametrize("text", [
    "", "error=no_process\n", "unix=1.0 clk_tck=100 pid=5\n",
    "unix=1.0\ngarbage\n"])
def test_file_without_threads_makes_every_key_na(text):
    good = rt.parse_threads(f"unix=1.0 clk_tck=100 pid=5\n{mon()}\n")

    assert rt.parse_threads(text) is None
    assert dict(rt.thread_keys(None, good)) == NA_KEYS
    assert dict(rt.thread_keys(good, None)) == NA_KEYS


# ------------------------------------------------------------- whole runs

def thread_values(outcome):
    return {name: outcome.result[name] for name in rt.KEY_NAMES}


def test_older_case_without_a_monitor_thread_has_the_files_and_na_keys(
        tmp_path):
    outcome = runs.run(tmp_path, case="B-smoke")

    try:
        runs.assert_clean(outcome, "completed", 0)
        values = thread_values(outcome)
        assert len(outcome.text("n_threads_end.txt").splitlines()) == 4
        assert values["n_mon_tid"] == values["n_mon_cpu_pct"] == "n/a"
        assert values["n_all_run_ns_delta"] == "0"
        assert outcome.result["tool_errors"] == "0"
    finally:
        runs.kill_leftovers(outcome)


def test_run_without_a_window_has_na_keys_and_a_clean_stop_path(tmp_path):
    outcome = runs.run(tmp_path, "o_never_listens", case="D-late")

    runs.assert_clean(outcome, "setup_failed", 1)
    assert thread_values(outcome) == NA_KEYS
    assert not (outcome.run_dir / "n_threads_start.txt").exists()


def test_file_that_cannot_be_written_is_a_tool_error_not_a_failed_run(
        tmp_path, monkeypatch):
    # Arrange: a name in a directory that does not exist
    real = rt.RunContext.run_file
    monkeypatch.setattr(
        rt.RunContext, "run_file", lambda ctx, name: real(
            ctx, f"gone/{name}" if name == "n_threads_end.txt" else name))

    # Act
    outcome = runs.run(tmp_path, "tt_monitor", case="D-late")

    # Assert
    try:
        runs.assert_clean(outcome, "completed", 0)
        assert outcome.result["n_threads_end_error"] == \
            "No such file or directory"
        assert outcome.result["tool_errors"] == "1"
        assert thread_values(outcome) == NA_KEYS
    finally:
        runs.kill_leftovers(outcome)
