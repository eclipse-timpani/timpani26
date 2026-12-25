# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Tests for scripts/target-verify/p_reject.py (C8 of the P1 tools order) and
its workload files in r_data: timpani-o is started with the node file of
the device, the files are sent one after the other with mock_pullpiri.py,
and one line per file gives the exit status of the sender and the reason
code found in the timpani-o log; a last probe shows from outside whether
the accepted workload is still stored after the rejected update.

The fake world of scripts/tests/r_fakes gives timpani-o (fake_timpani_o.py)
and a sender that applies the P1 admission rules (fake_reject_mock.py).
What the real timpani-o does is not covered here.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import re
import sys
from pathlib import Path

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.dirname(TESTS_DIR)
REPO_DIR = os.path.dirname(SCRIPTS_DIR)
sys.path.insert(0, os.path.join(TESTS_DIR, "r_fakes"))
sys.path.insert(0, SCRIPTS_DIR)

import world as fw  # noqa: E402  (path set above)

import mock_pullpiri  # noqa: E402
import p_reject  # noqa: E402  (target-verify is on the path through world)

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX")

DATA = Path(SCRIPTS_DIR) / "target-verify" / "r_data"
HEADER = Path(REPO_DIR) / "timpani-o" / "src" / "global_scheduler.h"


def scheduler_constant(name):
    match = re.search(rf"{name}\s*=\s*([0-9.]+);", HEADER.read_text())
    return float(match.group(1))


def task_of(file_name):
    config = mock_pullpiri.load_config(str(DATA / file_name))
    (workload,) = config["workloads"]
    request = mock_pullpiri.build_request(workload, "t26s2")
    (task,) = request.tasks
    return request, task


# ------------------------------------------------------------ data files

def test_bad_deadline_file_has_deadline_above_period():
    request, task = task_of("wl_bad_deadline.yaml")

    assert (task.period, task.runtime, task.deadline) == (18000, 2000, 20000)
    assert request.workload_id == "verify_wl_cbs"


def test_over_util_file_is_clearly_above_the_per_cpu_l2_room():
    _, task = task_of("wl_over_util.yaml")
    room = scheduler_constant("U_BOUND") - scheduler_constant("U_OVERHEAD")

    assert task.runtime / task.period > room + 0.1
    assert task.deadline == task.period          # not PARAM_INVALID
    assert task.runtime <= task.deadline


def test_l2only_file_holds_only_the_event_driven_task():
    request, task = task_of("wl_l2only.yaml")

    assert request.temporal_class == mock_pullpiri.schedinfo_pb2.\
        TEMPORAL_SPORADIC
    assert (task.name, task.period, task.runtime, task.deadline,
            task.max_dmiss, task.node_id) == \
        ("cbs_task", 18000, 2000, 5000, 2, "t26s2")


def test_update_and_probe_files_target_the_accepted_workload():
    accepted, task = task_of("wl_l2only.yaml")
    update, _ = task_of("wl_over_util.yaml")
    probe, probe_task = task_of("wl_kept_probe.yaml")

    assert update.workload_id == accepted.workload_id
    assert probe.workload_id != accepted.workload_id
    assert probe_task.name == task.name


# ------------------------------------------------------------------ runs

@pytest.fixture
def home(tmp_path, monkeypatch):
    world = fw.build_world(tmp_path / "w", "", "b1")
    fw.install(Path(TESTS_DIR) / "r_fakes" / "fake_reject_mock.py",
               world.paths.src / "scripts" / "mock_pullpiri.py")
    out = tmp_path / "out"
    monkeypatch.setenv("FAKE_ROOT", str(world.base / "root"))
    monkeypatch.setenv("FAKE_SHARED", str(world.shared))
    monkeypatch.setenv("FAKE_O_LOG", str(out / "o.log"))
    monkeypatch.setenv("PYTHONPATH", str(Path(TESTS_DIR) / "r_fakes"))
    monkeypatch.setattr(p_reject, "O_READY_S", 2.0)
    monkeypatch.setattr(p_reject, "O_STOP_S", 2.0)
    return world, out, monkeypatch


def run(home, capsys, mode=""):
    world, out, monkeypatch = home
    monkeypatch.setenv("FAKE_MODE", mode)
    code = p_reject.main(["--device", "b1", "--home", str(world.paths.home),
                          "--out-dir", str(out)])
    return code, capsys.readouterr().out.splitlines()


def fields(line):
    return dict(part.split("=", 1) for part in line.split() if "=" in part)


def timpani_o_left(world):
    return [p for p in (world.base / "root" / "proc").glob("[0-9]*")
            if b"timpani-o" in (p / "cmdline").read_bytes()]


def test_each_file_gives_its_sender_status_and_reason(home, capsys):
    # Act
    code, lines = run(home, capsys)

    # Assert
    steps = [fields(line) for line in lines if line.startswith("step=")]
    assert [(s["file"], s["mock_exit"], s["reason"], s["result"])
            for s in steps] == [
        ("wl_bad_deadline.yaml", "1", "PARAM_INVALID", "pass"),
        ("wl_over_util.yaml", "1", "UTIL_EXCEEDED", "pass"),
        ("wl_l2only.yaml", "0", "accepted", "pass"),
        ("wl_over_util.yaml", "1", "UTIL_EXCEEDED", "pass"),
        ("wl_kept_probe.yaml", "1", "PARAM_INVALID", "pass")]
    assert code == 0


def test_kept_line_when_the_probe_meets_the_stored_name(home, capsys):
    code, lines = run(home, capsys)

    kept = [line for line in lines if line.startswith("kept ")]
    assert kept == ["kept workload=verify_wl_cbs "
                    "evidence=probe_rejected_name_in_use"]
    assert lines[-1].startswith("p_reject_done steps=5 pass=5 fail=0 "
                                "kept=yes")
    assert code == 0


def test_lost_entry_is_reported_not_kept_and_fails(home, capsys):
    code, lines = run(home, capsys, mode="reject_drops_entry")

    assert "not_kept workload=verify_wl_cbs evidence=probe_accepted" in lines
    assert fields(lines[-1])["kept"] == "no"
    assert code == 1



def test_reject_with_sender_status_0_fails_the_step(home, capsys):
    # Act: the sender reports success although timpani-o rejected
    code, lines = run(home, capsys, mode="reject_exits_0")

    # Assert
    first = fields(lines[0])
    assert (first["mock_exit"], first["reason"], first["result"]) == \
        ("0", "PARAM_INVALID", "fail")
    assert code == 1


def test_probe_rejected_for_another_detail_is_kept_unknown(home, capsys):
    code, lines = run(home, capsys, mode="probe_other_detail")

    assert ("kept_unknown workload=verify_wl_cbs "
            "evidence=probe_reason_PARAM_INVALID") in lines
    assert fields(lines[-1])["kept"] == "unknown"
    assert code == 1

def test_timpani_o_is_stopped_and_logs_stay_in_the_out_dir(home, capsys):
    world, out, _ = home

    run(home, capsys)

    assert timpani_o_left(world) == []
    assert (out / "o.log").exists()
    assert sorted(p.name for p in out.glob("mock_*.log")) == \
        [f"mock_{k}.log" for k in range(1, 6)]


def test_timpani_o_that_never_listens_ends_with_status_3(home, capsys):
    world, _, _ = home

    code, lines = run(home, capsys, mode="o_never_listens")

    assert code == 3
    assert lines[-1].startswith("p_reject_done ")
    assert "timpani-o not ready" in lines[-1]
    assert timpani_o_left(world) == []


def test_existing_out_dir_is_refused(home, capsys):
    _, out, _ = home
    out.mkdir()

    code, _ = run(home, capsys)

    assert code == 2
