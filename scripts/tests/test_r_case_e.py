# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Whole-run tests of series E cases through r_case.run_case in the fake
world of scripts/tests/r_fakes: evttask (fake) starts from build/sa with
the case options in place of the FCW consumer, its threads get the
consumer roles, the stop path ends evttask before timpani-n and reads the
slot of cbs_task, and the real evt_stats.py turns the run files into
evt_stats.txt.

What the real programs and a real kernel do is not covered here.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import shutil
import sys
from pathlib import Path
from typing import Dict

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
TV_DIR = Path(TESTS_DIR).parent / "target-verify"
sys.path.insert(0, os.path.join(TESTS_DIR, "r_fakes"))

import runs  # noqa: E402  (path set above)

import r_config  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX")

REAL_TOOLS = ("evt_stats.py", "evt_log_parse.py")


def real_evt_stats(world) -> None:
    for name in REAL_TOOLS:
        shutil.copy(TV_DIR / name, world.paths.tools_dir / name)


def keys_of(text: str) -> Dict[str, str]:
    return dict(line.split("=", 1) for line in text.splitlines()
                if "=" in line)


def events_of(outcome):
    return [line.split()[1:3] for line in
            outcome.text("runner.log").splitlines()]


@pytest.fixture(scope="module")
def e_norm(tmp_path_factory):
    outcome = runs.run(tmp_path_factory.mktemp("e_norm"), mode="evt_object",
                       case="E-norm", prepare=real_evt_stats)
    yield outcome
    runs.kill_leftovers(outcome)


def test_e_norm_completes_and_leaves_nothing(e_norm):
    runs.assert_clean(e_norm, "completed", 0)
    values = e_norm.result
    assert [values[f"placement_S{k}_ok"] for k in range(4)] == ["1"] * 4
    assert values["registered_tids_ok"] == "1"
    assert values["shm_left"] == "0"


def test_e_norm_starts_evttask_from_build_sa_with_the_case_options(e_norm):
    commands = e_norm.text("commands.txt")
    line = next(text for text in commands.splitlines()
                if " label=consumer " in text)

    assert "/build/sa" in line
    assert line.endswith("./evttask " + " ".join(r_config.EVT_NORM))


def test_e_norm_gives_evttask_threads_the_consumer_roles(e_norm):
    placement = e_norm.text("placement.txt")

    assert "role=consumer_main" in placement and "comm=evttask" in placement
    assert "role=consumer_rx" in placement and "comm=evt_poster" in placement


def test_stop_path_ends_evttask_before_timpani_n(e_norm):
    stops = [fields[1] for fields in events_of(e_norm)
             if fields[0] == "stop"]

    assert stops[:2] == ["name=evt_app", "name=n"]
    assert e_norm.result["evt_app_exit_status"] == "0"
    assert e_norm.result["evt_app_stop_signal"] == "SIGINT"


def test_slot_of_cbs_task_is_read_before_timpani_n_removes_it(e_norm):
    slot = keys_of(e_norm.text("evt_slot.txt"))

    assert e_norm.result["evt_shm"] == "ok"
    assert (slot["evt_slot_name"], slot["evt_deadline_us"],
            slot["evt_mit_us"], slot["evt_cnt_accepted"]) == \
        ("cbs_task", "5000", "18000", "10")
    assert not (e_norm.world.roots.shm / "timpani_evt").exists()


def test_slot_is_also_read_at_s2_while_evttask_runs(e_norm):
    mid = keys_of(e_norm.text("evt_slot_mid.txt"))
    events = [fields[0] for fields in events_of(e_norm)]

    assert (mid["evt_mid_shm"], mid["evt_mid_slot_name"]) == \
        ("ok", "cbs_task")
    assert e_norm.result["evt_mid_shm"] == "ok"
    assert float(e_norm.result["evt_slot_mid_read_unix"]) < \
        float(e_norm.result["evt_app_stop_unix"])
    assert events.index("s2") < events.index("stop")


def test_real_evt_stats_reads_the_run_files(e_norm):
    stats = keys_of(e_norm.text("evt_stats.txt"))

    assert e_norm.result["evt_stats_exit_status"] == "0"
    assert (stats["app_line"], stats["app_accepted"], stats["app_result"]) \
        == ("1", "10", "PASS")
    assert (stats["n_activated"], stats["evt_shm"],
            stats["evt_cnt_accepted"]) == ("1", "ok", "10")
    assert stats["evt_mid_shm"] == "ok"


def test_e_case_without_the_object_records_it_missing(tmp_path):
    # Act: the fake timpani-n creates no /dev/shm/timpani_evt here
    outcome = runs.run(tmp_path, case="E-burst")

    # Assert
    try:
        runs.assert_clean(outcome, "completed", 0)
        assert outcome.result["evt_shm"] == "missing"
        assert outcome.text("evt_slot.txt") == "evt_shm=missing\n"
        assert outcome.text("evt_slot_mid.txt") == "evt_mid_shm=missing\n"
    finally:
        runs.kill_leftovers(outcome)


def test_evttask_without_its_worker_thread_fails_the_setup(tmp_path):
    outcome = runs.run(tmp_path, mode="evttask_wrong_threads",
                       case="E-norm")

    try:
        assert outcome.result["result"] == "setup_failed"
        assert outcome.result["reason"] == "consumer"
    finally:
        runs.kill_leftovers(outcome)


def test_b_case_takes_no_evttask_stop_step(tmp_path):
    outcome = runs.run(tmp_path, case="B-smoke")

    try:
        runs.assert_clean(outcome, "completed", 0)
        assert "evt_app_stop_signal" not in outcome.result
        assert not (outcome.run_dir / "evt_slot.txt").exists()
        assert not (outcome.run_dir / "evt_slot_mid.txt").exists()
        assert "evt_stats_exit_status" not in outcome.result
    finally:
        runs.kill_leftovers(outcome)
