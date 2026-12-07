# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Whole-run tests of the four bundle B cases (B-smoke, B-share, B-norm-on,
B-lone-on) through r_case.run_case in the fake world of scripts/tests/
r_fakes: every case completes and leaves nothing behind, the tasks are
pinned one CPU each (layout L-C) or share the TT CPU (layout L-1), timpani-o
gets the node file of the layout, the consumer gets the case's options, and
no clock_sampler.py is started (bundle B author override).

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
import world as fw  # noqa: E402

import r_case_steps  # noqa: E402
import r_case_window  # noqa: E402
import r_config  # noqa: E402
import r_place  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX")

DATA = "$HOME/t26s2/tools/scripts/target-verify/r_data/"
CONSUMER = "./radar_based_fcw/fcw_consumer"
PLACEMENT_KEYS = tuple(f"placement_S{k}_ok" for k in range(4))


def commands(outcome) -> Dict[str, str]:
    """label -> command of commands.txt (last line of a label wins)."""
    found: Dict[str, str] = {}
    for line in outcome.text("commands.txt").splitlines():
        label = line.split()[1].split("=", 1)[1]
        found[label] = line.split(" cmd=", 1)[1]
    return found


def allowed_in_s3(outcome) -> Dict[str, str]:
    """role -> allowed CPUs of our threads in snapshot S3."""
    text = outcome.text("placement.txt").split("\nsnapshot S3 ")[1]
    found: Dict[str, str] = {}
    for line in text.splitlines():
        if not line.startswith("thread "):
            continue
        fields = dict(part.split("=", 1) for part in line.split()[1:])
        found[fields["role"]] = fields["allowed"]
    return found


def assert_b_run(outcome, node_file: str, consumer_args: str) -> None:
    runs.assert_clean(outcome, "completed", 0)
    values = outcome.result
    assert [values[key] for key in PLACEMENT_KEYS] == ["1"] * 4
    assert values["registered_tids_ok"] == "1"
    assert values["tt_task_last_cpu_ok"] == "1"
    started = commands(outcome)
    assert f" -c {DATA}{node_file} " in started["o"] + " "
    assert started["consumer"].endswith(f"{CONSUMER}{consumer_args}")
    assert_no_clock_sampler(outcome)


def assert_no_clock_sampler(outcome) -> None:
    values = outcome.result
    assert not [key for key in values if key.startswith("clock_")]
    assert "clock" not in commands(outcome)
    assert "clock_sampler.py --out" not in outcome.text("commands.txt")
    assert not (outcome.run_dir / "clock.txt").exists()
    assert "step_start name=clock" not in outcome.text("runner.log")


@pytest.fixture(scope="module")
def b_smoke(tmp_path_factory):
    outcome = runs.run(tmp_path_factory.mktemp("b_smoke"), case="B-smoke")
    yield outcome
    runs.kill_leftovers(outcome)


@pytest.fixture(scope="module")
def b_share_a(tmp_path_factory):
    outcome = runs.run(tmp_path_factory.mktemp("b_share_a"), case="B-share",
                       device="a")
    yield outcome
    runs.kill_leftovers(outcome)


# ------------------------------------------------------------ the 4 cases

def test_b_smoke_completes_pinned_on_two_cpus_without_clock_sampler(
        b_smoke):
    # Assert
    assert_b_run(b_smoke, "nodes_rpi.yaml", "")
    values = b_smoke.result
    assert (values["build"], values["layout"]) == ("n-off-norm", "L-C")
    assert (values["o_tt_cpu"], values["o_cbs_cpu"], values["n_cbs_cpu"]) \
        == ("3", "2", "2")
    allowed = allowed_in_s3(b_smoke)
    assert (allowed["tt_task"], allowed["cbs_task"]) == ("3", "2")
    assert allowed["producer_main"] == allowed["consumer_main"] == "3"


def test_b_share_on_x86_completes_with_both_tasks_on_cpu_31(b_share_a):
    # Assert
    assert_b_run(b_share_a, "nodes_x86_one.yaml", " --overrun-ms 25")
    values = b_share_a.result
    assert (values["build"], values["layout"]) == ("n-off-norm", "L-1")
    assert (values["o_tt_cpu"], values["o_cbs_cpu"], values["n_cbs_cpu"]) \
        == ("31", "31", "31")
    allowed = allowed_in_s3(b_share_a)
    assert (allowed["tt_task"], allowed["cbs_task"]) == ("31", "31")
    assert allowed["producer_main"] == allowed["consumer_rx"] == "30"
    assert "Available CPUs: [31]" in b_share_a.text("o.log")


def test_b_share_on_pi_completes_with_both_tasks_on_cpu_3(tmp_path):
    # Act
    outcome = runs.run(tmp_path, case="B-share", device="b1")

    # Assert
    try:
        assert_b_run(outcome, "nodes_rpi_one.yaml", " --overrun-ms 25")
        values = outcome.result
        assert (values["o_tt_cpu"], values["o_cbs_cpu"],
                values["n_cbs_cpu"]) == ("3", "3", "3")
        allowed = allowed_in_s3(outcome)
        assert (allowed["tt_task"], allowed["cbs_task"]) == ("3", "3")
        assert allowed["producer_main"] == "2"
    finally:
        runs.kill_leftovers(outcome)


def test_b_norm_on_completes_with_on_build_and_no_consumer_options(
        tmp_path):
    # Act
    outcome = runs.run(tmp_path, case="B-norm-on")

    # Assert
    try:
        assert_b_run(outcome, "nodes_rpi.yaml", "")
        assert outcome.result["build"] == "n-on-norm"
        assert "/build/n-on-norm/timpani-n -n t26s2" in commands(outcome)["n"]
        allowed = allowed_in_s3(outcome)
        assert (allowed["tt_task"], allowed["cbs_task"]) == ("3", "2")
    finally:
        runs.kill_leftovers(outcome)


@pytest.mark.parametrize("device", ["b1", "b2"])
def test_b_lone_on_completes_with_overrun_10_and_cbs_alone_on_cpu_2(
        tmp_path, device):
    # Act
    outcome = runs.run(tmp_path, case="B-lone-on", device=device)

    # Assert
    try:
        assert_b_run(outcome, "nodes_rpi.yaml", " --overrun-ms 10")
        values = outcome.result
        assert values["device"] == device
        assert (values["build"], values["layout"]) == ("n-on-norm", "L-C")
        assert values["n_cbs_cpu"] == "2"
        allowed = allowed_in_s3(outcome)
        assert (allowed["tt_task"], allowed["cbs_task"]) == ("3", "2")
        assert allowed["producer_main"] == allowed["consumer_rx"] == "3"
    finally:
        runs.kill_leftovers(outcome)


def stat_values(outcome, name: str) -> Dict[str, str]:
    values: Dict[str, str] = {}
    for line in outcome.text(name).splitlines():
        key, sep, value = line.partition("=")
        if sep and " " not in key:
            values[key] = value
    return values


def test_b_smoke_n_log_goes_through_the_real_log_stats_tool(tmp_path):
    # Arrange: the real timpani_log_stats.py replaces fake_stat.py
    def prepare(world):
        shutil.copy(TV_DIR / "timpani_log_stats.py",
                    world.paths.tools_dir / "timpani_log_stats.py")

    # Act
    outcome = runs.run(tmp_path, case="B-smoke", prepare=prepare)

    # Assert
    try:
        runs.assert_clean(outcome, "completed", 0)
        assert outcome.result["n_stats_exit_status"] == "0"
        n = stat_values(outcome, "n_stats.txt")
        assert (n["stats_final"], n["stats_promotions"]) == ("1", "0")
        assert (n["cbs_period_us_last"], n["cbs_budget_us_last"]) == (
            "18000", "2000")
        assert n["tt_dmiss_within_limit"] == "1"
        assert n["tt_dmiss_lines_in_window"] == "0"
        assert n["tt_dmiss_threshold_before_window"] == "0"
    finally:
        runs.kill_leftovers(outcome)


def test_b_share_precheck_needs_the_one_cpu_node_file(tmp_path, capsys):
    # Arrange
    def prepare(world):
        (world.paths.data_dir / "nodes_rpi_one.yaml").unlink()

    # Act
    outcome = runs.run(tmp_path, case="B-share", prepare=prepare)

    # Assert
    out = capsys.readouterr().out
    assert outcome.exit_code == 3
    assert "precheck_failed=missing_file missing " in out
    assert "r_data/nodes_rpi_one.yaml" in out


@pytest.mark.parametrize("label", ["S0", "S1", "S3"])
def test_l1_allowed_sets_put_both_tasks_on_tt_and_the_rest_on_old_cbs(
        label):
    layout = r_config.LAYOUTS["L-1"]
    device = r_config.case_device(r_config.DEVICES["a"], layout)

    def allowed(role):
        return r_place.expected_allowed(device, layout, "B-share", label,
                                        role, False)

    assert allowed("tt_task") == allowed("cbs_task") == frozenset({31})
    for role in ("producer_main", "consumer_main", "consumer_rx"):
        assert allowed(role) == frozenset({30})


def test_l_c_allowed_sets_pin_each_task_to_one_cpu_without_the_pair():
    layout = r_config.LAYOUTS["L-C"]
    device = r_config.DEVICES["a"]

    def allowed(role):
        return r_place.expected_allowed(device, layout, "B-lone-on", "S2",
                                        role, False)

    assert allowed("tt_task") == frozenset({31})
    assert allowed("cbs_task") == frozenset({30})
    assert allowed("producer_main") == frozenset({31})


# ------------------------------------------- no clock sampler, its places

def test_b_case_env_reports_do_not_look_for_clock_sampler(b_smoke):
    lines = (b_smoke.world.shared / "argv_env_report.sh.txt").read_text() \
        .splitlines()
    assert len(lines) == 4
    assert all("clock_sampler.py" not in line for line in lines)
    assert all("-p scx_watch.py" in line for line in lines)
    assert all("-k" in line.split() for line in lines)


def test_b_case_stop_path_stops_no_clock_sampler(b_smoke):
    stops = [line.split()[2].split("=")[1]
             for line in b_smoke.text("runner.log").splitlines()
             if line.split()[1] == "stop"]
    assert stops == ["n", "producer", "consumer", "mock", "o", "sink",
                     "scx"]
    assert b_smoke.result["tool_errors"] == "0"


def test_b_case_statistics_get_the_one_cpu_list_and_no_clock_file(
        b_share_a):
    shared = b_share_a.world.shared
    assert (shared / "argv_irq_delta.py.txt").read_text() == \
        "irq_start.txt irq_end.txt --cpus 31,30\n"
    for key in ("gp_stats", "gpev_tt", "gpev_cbs"):
        assert b_share_a.result[f"{key}_exit_status"] == "skipped"


def test_watched_tools_leave_out_the_clock_sampler_for_b_cases():
    cases = r_config.DEFAULT_CONFIG.cases

    assert r_case_window.watched_tools(cases["B-smoke"]) == ("scx",)
    assert r_case_window.watched_tools(cases["R1-a"]) == ("clock", "scx")


def test_env_processes_leave_out_the_clock_sampler_for_b_cases():
    cases = r_config.DEFAULT_CONFIG.cases

    assert "clock_sampler.py" not in r_case_steps.env_processes(
        cases["B-share"])
    assert "clock_sampler.py" in r_case_steps.env_processes(cases["R1-a"])
    assert "scx_watch.py" in r_case_steps.env_processes(cases["B-share"])


@pytest.mark.parametrize("device_id,shared,text", [
    ("a", False, "31,30"), ("a", True, "31"), ("b1", True, "3")])
def test_clock_cpus_text_lists_each_cpu_once(device_id, shared, text):
    layout = r_config.LAYOUTS["L-1" if shared else "L-C"]
    device = r_config.case_device(r_config.DEVICES[device_id], layout)

    assert r_case_steps.clock_cpus_text(device) == text


# ----------------------------------------------------- irq snapshot errors

def test_failed_irq_snapshot_write_is_a_tool_error_not_a_failed_b_run(
        tmp_path, monkeypatch):
    # Arrange: the irq snapshot cannot be written (a full disk)
    def refuse(path, roots, wall):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(r_case_steps, "write_irq", refuse)

    # Act
    outcome = runs.run(tmp_path, case="B-smoke")

    # Assert
    try:
        runs.assert_clean(outcome, "completed", 0)
        values = outcome.result
        assert values["irq_start_error"] == "No space left on device"
        assert values["irq_end_error"] == "No space left on device"
        assert values["tool_errors"] == "2"
        assert values["irq_stats_exit_status"] == "skipped"
    finally:
        runs.kill_leftovers(outcome)


def test_unreadable_proc_interrupts_does_not_fail_a_b_run(tmp_path):
    # Arrange
    def prepare(world):
        (world.roots.proc / "interrupts").unlink()
        (world.roots.proc / "softirqs").unlink()

    # Act
    outcome = runs.run(tmp_path, case="B-smoke", prepare=prepare)

    # Assert
    try:
        runs.assert_clean(outcome, "completed", 0)
        assert "(not available: FileNotFoundError" in outcome.text(
            "irq_end.txt")
    finally:
        runs.kill_leftovers(outcome)


def test_short_config_keeps_b_cases_with_the_test_window():
    config = fw.short_config()

    for name in ("B-smoke", "B-share", "B-norm-on", "B-lone-on"):
        assert config.cases[name].window_s == fw.TEST_WINDOW_S
        assert config.cases[name].sampler is False
