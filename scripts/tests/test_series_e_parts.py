# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests of the series E parts of the runner modules: the E cases in
r_config.py, the evttask roles in r_place.py, the evttask program and
readiness in r_case_steps.py / r_case_ready.py, the evt_stats call in
r_case_record.py, the evttask files in r_precheck.py, the series choice
in r_series.py and the stop step of r_case_evt.py.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import dataclasses
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(TESTS_DIR), "target-verify"))
sys.path.insert(0, TESTS_DIR)

import r_case_evt  # noqa: E402  (path set above)
import r_case_record as rec  # noqa: E402
import r_case_steps  # noqa: E402
import r_config  # noqa: E402
import r_place  # noqa: E402
import r_precheck  # noqa: E402
import r_series  # noqa: E402
import test_r_precheck as tp  # noqa: E402

E_CASES = ("E-norm", "E-miss", "E-burst", "E-full", "E-stop")
CFG = r_config.DEFAULT_CONFIG


def option(case, name):
    args = CFG.cases[case].consumer_args
    return args[args.index(name) + 1]


# --------------------------------------------------------------- config

def test_series_e_runs_the_five_cases_once_in_order_on_every_device():
    for device in ("a", "b1", "b2"):
        assert r_config.series_for(CFG, device, "E") == tuple(
            (case, 1) for case in E_CASES)


def test_series_b_is_unchanged_by_default():
    assert r_config.series_for(CFG, "b1") == (
        ("B-smoke", 1), ("B-share", 1), ("B-norm-on", 1), ("B-lone-on", 1))


@pytest.mark.parametrize("case", E_CASES)
def test_e_cases_use_the_build_and_layout_of_b_lone_on(case):
    lone = CFG.cases["B-lone-on"]
    found = CFG.cases[case]

    assert (found.build, found.layout, found.pin_exact, found.sampler,
            found.workload) == (lone.build, lone.layout, True, False,
                                r_config.WL_BOTH)
    assert found.app == r_config.APP_EVT
    assert found.window_s <= 60
    assert option(case, "--name") == r_config.CBS_TASK


def test_only_e_stop_sends_the_recovery_stop():
    stops = {case for case in E_CASES
             if CFG.cases[case].stop_offset_s is not None}

    assert stops == {"E-stop"}
    assert "E-stop" in r_config.STOP_CASES


def test_series_of_case_names_the_series():
    assert r_config.series_of_case("E-full") == "E"
    assert r_config.series_of_case("B-smoke") == "B"
    assert r_config.series_of_case("R5") is None


def test_b_cases_keep_the_fcw_consumer():
    assert {CFG.cases[c].app for c, _ in r_config.SERIES} == \
        {r_config.APP_FCW}


def test_timpani_evt_object_is_a_shm_file_of_ours():
    assert "timpani_evt" in r_config.SHM_FILES
    assert "evttask" in r_config.OUR_BINARIES


# ------------------------------------------------------------- placement

def test_evttask_roles_are_main_poster_and_worker():
    # Arrange
    threads = [r_place.ThreadId(70, "evttask"),
               r_place.ThreadId(71, "cbs_task"),
               r_place.ThreadId(72, "evt_poster")]

    # Act
    roles = r_place.consumer_roles(70, threads, r_config.APP_EVT)

    # Assert
    assert dict(roles) == {"consumer_main": 70, "consumer_rx": 72,
                           "cbs_task": 71}


def test_evttask_without_its_worker_thread_is_refused():
    threads = [r_place.ThreadId(70, "evttask"),
               r_place.ThreadId(72, "evt_poster")]

    with pytest.raises(ValueError):
        r_place.consumer_roles(70, threads, r_config.APP_EVT)


def test_e_stop_s3_expects_the_full_mask_of_the_cbs_task():
    device = CFG.devices["b1"]
    layout = CFG.layouts["L-C"]

    allowed = r_place.expected_allowed(device, layout, "E-stop", "S3",
                                       "cbs_task", False)
    before = r_place.expected_allowed(device, layout, "E-stop", "S2",
                                      "cbs_task", False)

    assert allowed == device.isolated_cpus
    assert before == frozenset({device.cbs_cpu})


# --------------------------------------------------------- start steps

def test_evttask_starts_from_the_sample_apps_build():
    case = CFG.cases["E-norm"]

    directory, rel = r_case_steps.app_program(Path("/B"), case, "consumer")

    assert (directory, rel) == (Path("/B/sa"), "evttask")


def test_fcw_consumer_and_producer_keep_the_example_build():
    case = CFG.cases["B-lone-on"]

    assert r_case_steps.app_program(Path("/B"), case, "consumer") == \
        (Path("/B/ex"), "radar_based_fcw/fcw_consumer")
    assert r_case_steps.app_program(Path("/B"), CFG.cases["E-norm"],
                                    "producer") == \
        (Path("/B/ex"), "radar_based_fcw/mock_radar_producer")


# -------------------------------------------------------------- stats

def test_e_case_adds_the_evt_stats_call_after_the_others(tmp_path):
    inputs = rec.StatInputs(python="PY", tools_dir=Path("/TV"),
                            run_dir=tmp_path, window=(1.0, 2.0),
                            gpdata=False, consumer=False, cpus="3,2",
                            evt=True)

    calls = rec.stat_calls(inputs)

    assert [c.key for c in calls] == list(rec.STAT_KEYS) + ["evt_stats"]
    assert calls[-1].out == "evt_stats.txt"
    assert calls[-1].argv == (
        "PY", "/TV/evt_stats.py", "--task", "cbs_task", "--app",
        "consumer.log", "--n", "n.log", "--o", "o.log", "--sink",
        "sink.txt", "--slot", "evt_slot.txt",
        "--slot-mid", "evt_slot_mid.txt")


def test_b_case_has_no_evt_stats_call(tmp_path):
    inputs = rec.StatInputs(python="PY", tools_dir=Path("/TV"),
                            run_dir=tmp_path, window=None, gpdata=False,
                            consumer=True, cpus="3,2")

    assert [c.key for c in rec.stat_calls(inputs)] == list(rec.STAT_KEYS)


# ------------------------------------------------------------ prechecks

def e_input(tmp_path):
    roots = r_config.Roots.under(tmp_path / "root")
    paths = r_config.paths_for(tmp_path / "home")
    tp.make_roots(roots)
    tp.make_home(paths)
    case = CFG.cases["E-norm"]
    return r_precheck.PrecheckInput(
        roots=roots, paths=paths, device=tp.DEVICE, case=case,
        build=CFG.builds[case.build],
        run_dir=paths.runs / r_config.run_name("a", case.name, 1),
        lock_acquired=True, euid=0, sudo_user="op",
        runner_affinity=frozenset(range(24)), self_dir=paths.tools_dir,
        which=lambda name: f"/usr/bin/{name}",
        venv_probe=lambda: r_precheck.ProbeResult(0, "1.86.0"))


def test_e_case_needs_evttask_and_its_library(tmp_path):
    # Arrange
    inp = e_input(tmp_path)

    # Act
    refusal = r_precheck.check_missing_file(inp)

    # Assert
    assert refusal is not None
    assert "build/sa/evttask" in refusal.message
    assert "build/sa/libtimpani_evt.so" in refusal.message


def test_e_case_needs_an_empty_build_type_in_build_sa(tmp_path):
    inp = e_input(tmp_path)
    sa = inp.paths.build / "sa"
    tp.write(sa / "evttask", "", 0o755)
    tp.write(sa / "libtimpani_evt.so", "")
    tp.write(sa / "CMakeCache.txt", "CMAKE_BUILD_TYPE:STRING=Release\n")

    assert r_precheck.check_missing_file(inp) is None
    refusal = r_precheck.check_build_config(inp)
    assert refusal is not None and "sa has CMAKE_BUILD_TYPE" in \
        refusal.message


def test_e_case_with_build_sa_passes_the_build_checks(tmp_path):
    inp = e_input(tmp_path)
    sa = inp.paths.build / "sa"
    tp.write(sa / "evttask", "", 0o755)
    tp.write(sa / "libtimpani_evt.so", "")
    tp.write(sa / "CMakeCache.txt", "CMAKE_BUILD_TYPE:STRING=\n")

    assert r_precheck.check_build_config(inp) is None


# ---------------------------------------------------------------- series

def test_summary_file_of_series_e_does_not_meet_the_b_summary():
    assert r_series.summary_name("b1", "B") == "summary_b1.txt"
    assert r_series.summary_name("b1", "E") == "summary_b1_E.txt"


def test_first_case_of_each_series_is_a_smoke_case():
    for name, runs in r_config.SERIES_BY_NAME.items():
        assert runs[0][0] in r_series.SMOKE_CASES, name


def test_e_norm_that_did_not_place_well_stops_the_series():
    bad = r_series.RunEnd(0, "completed", "none", "1101", "1", "0")

    assert r_series.rule("E-norm", bad, 0) == (("smoke_failed", 4), 0)
    assert r_series.rule("E-miss", bad, 0) == (None, 0)


def test_unknown_series_is_a_usage_error(capsys):
    assert r_series.main(["--device", "b1", "--series", "Z"]) == 2
    assert capsys.readouterr().out.strip().endswith("series_done exit=2")


# ------------------------------------------------------------ stop step

class FakeClock:
    def __init__(self):
        self.slept = []

    def mono(self):
        return 0.0

    def wall(self):
        return 1040.0

    def sleep(self, seconds):
        self.slept.append(seconds)


class FakeRecord:
    def __init__(self):
        self.notes = {}

    def note(self, key, value):
        self.notes[key] = str(value)


def stop_ctx(tmp_path, children, case="E-norm"):
    clock = FakeClock()
    record = FakeRecord()
    roots = r_config.Roots.under(tmp_path / "root")
    roots.shm.mkdir(parents=True)
    limits = dataclasses.replace(r_config.Limits(), evt_flush_s=0.25)
    ctx = SimpleNamespace(
        case=CFG.cases[case], children=children, limits=limits,
        deps=SimpleNamespace(clock=clock, roots=roots), record=record,
        note=record.note, wall=clock.wall,
        run_file=lambda name: tmp_path / name,
        events=SimpleNamespace(event=lambda *a, **k: None),
        exited=lambda label: children[label].popen.poll()
        if label in children else None)
    return ctx, clock, record


class EndedChild:
    def __init__(self, status):
        self.popen = SimpleNamespace(poll=lambda: status,
                                     returncode=status)


class RunningN:
    def __init__(self):
        self.popen = SimpleNamespace(poll=lambda: None)


def test_stop_step_waits_for_the_poller_then_reads_the_slot(tmp_path):
    # Arrange: evttask has already ended (status 0), timpani-n runs
    ctx, clock, record = stop_ctx(
        tmp_path, {"consumer": EndedChild(0), "n": RunningN()})

    # Act
    r_case_evt.stop_evt_app(ctx, ())

    # Assert
    assert clock.slept == [0.25]
    assert record.notes["evt_app_exit_status"] == "0"
    assert record.notes["evt_app_stop_unix"] == "1040.000"
    assert record.notes["evt_shm"] == "missing"
    assert (tmp_path / "evt_slot.txt").read_text() == "evt_shm=missing\n"


def test_stop_step_skips_the_wait_when_timpani_n_ended(tmp_path):
    ctx, clock, _ = stop_ctx(tmp_path, {"consumer": EndedChild(1),
                                        "n": EndedChild(0)})

    r_case_evt.stop_evt_app(ctx, ())

    assert clock.slept == []


def test_stop_step_without_evttask_writes_no_slot(tmp_path):
    ctx, _, record = stop_ctx(tmp_path, {})

    r_case_evt.stop_evt_app(ctx, ())

    assert record.notes["evt_app_stop_signal"] == "not_started"
    assert not (tmp_path / "evt_slot.txt").exists()


def test_only_e_cases_take_the_evttask_stop_step(tmp_path):
    e_ctx, _, _ = stop_ctx(tmp_path, {}, "E-full")
    b_ctx, _, _ = stop_ctx(tmp_path / "b", {}, "B-lone-on")

    assert r_case_evt.is_evt_case(e_ctx)
    assert not r_case_evt.is_evt_case(b_ctx)
