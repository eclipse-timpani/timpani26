# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Run the case runner in a fake world and check what every run must leave
behind (runner.md 6.14): nothing running, the cgroup removed, result.txt
complete with result= as its last line.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import world as fw

import r_case  # noqa: E402  (path set by world)
import r_config  # noqa: E402

PROCESS_LABELS = ("clock", "sink", "o", "o2", "consumer", "producer", "scx",
                  "n", "mock", "recovery")
ALWAYS_KEYS = (
    "runner_version", "device", "case", "rep", "build", "layout",
    "workload", "gpdata", "window_s", "run_dir", "code_head", "tools_head",
    "euid", "start_unix", "stop_started_unix", "timpani_n_sigkill",
    "sched_ext_state_after", "env_after_exit_status", "cgroup_removed",
    "left_running", "shm_found", "shm_removed", "shm_left",
    "sched_ext_state_final", "run_cgroup_final", "placement_S0_ok",
    "registered_tids_ok", "n_stats_exit_status", "gpev_cbs_exit_status",
    "scx_changes_before_stop", "owner", "end_unix", "tool_errors",
    "cleanup", "reason", "result")
HARNESS = Path(__file__).resolve().parent / "case_harness.py"


@dataclass(frozen=True)
class Outcome:
    exit_code: int
    world: fw.World
    run_dir: Path
    lines: Tuple[str, ...]

    @property
    def result(self) -> Dict[str, str]:
        values: Dict[str, str] = {}
        for line in self.lines:
            key, _, value = line.partition("=")
            values[key] = value
        return values

    def text(self, name: str) -> str:
        return (self.run_dir / name).read_text()


def run_dir_of(world: fw.World, case: str, rep: int = 1) -> Path:
    return world.paths.runs / r_config.run_name(world.device_id, case, rep)


def read_lines(path: Path) -> Tuple[str, ...]:
    if not path.exists():
        return ()
    return tuple(path.read_text().splitlines())


def run(tmp: Path, mode: str = "", case: str = "R-test",
        device: str = "b1", rep: int = 1, prepare=None,
        **overrides) -> Outcome:
    world = fw.build_world(tmp, mode, device)
    if prepare is not None:
        prepare(world)
    deps = fw.make_deps(world, **overrides)
    kernel = fw.FakeKernel(world)
    kernel.start()
    try:
        code = r_case.run_case(r_case.CaseArgs(device, case, rep), deps)
    finally:
        kernel.stop()
    run_dir = run_dir_of(world, case, rep)
    return Outcome(code, world, run_dir, read_lines(run_dir / "result.txt"))


def started_pids(outcome: Outcome) -> List[int]:
    values = outcome.result
    return [int(values[f"{p}_pid"]) for p in PROCESS_LABELS
            if values.get(f"{p}_pid", "").isdigit()]


def kill_leftovers(outcome: Outcome) -> None:
    for pid in started_pids(outcome):
        if fw.alive(pid):
            os.kill(pid, signal.SIGKILL)


def assert_clean(outcome: Outcome, result: str, exit_code: int) -> None:
    """What every run must leave: the asserts of runner.md 6.14."""
    values = outcome.result
    assert outcome.lines[-1] == f"result={result}", outcome.lines[-12:]
    assert outcome.exit_code == exit_code, values.get("reason")
    missing = [key for key in ALWAYS_KEYS if key not in values]
    assert not missing, missing
    alive = [pid for pid in started_pids(outcome) if fw.alive(pid)]
    assert not alive, alive
    assert values["left_running"] == "none"
    assert not (outcome.world.roots.cgroup / "rt-isolated/t26r").exists()
    assert values["run_cgroup_final"] == "absent"
    assert values["cleanup"] == "done", values["cleanup"]


def harness(tmp: Path, mode: str, case: str, device: str = "b1"
            ) -> Tuple[fw.World, subprocess.Popen]:
    world = fw.build_world(tmp, mode, device)
    process = subprocess.Popen(
        [sys.executable, str(HARNESS), str(tmp), mode, case, device],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return world, process


def wait_for_text(path: Path, text: str, timeout_s: float = 30.0) -> None:
    deadline = time.monotonic() + timeout_s
    while text not in (path.read_text() if path.exists() else ""):
        assert time.monotonic() < deadline, f"no {text!r} in {path}"
        time.sleep(0.02)


def harness_outcome(world: fw.World, process: subprocess.Popen, case: str,
                    timeout_s: float = 60.0) -> Outcome:
    _, err = process.communicate(timeout=timeout_s)
    run_dir = run_dir_of(world, case)
    assert process.returncode in (0, 1, 3, 4), err.decode()
    return Outcome(process.returncode, world, run_dir,
                   read_lines(run_dir / "result.txt"))


def chowned_paths(outcome: Outcome) -> List[str]:
    return [path for path, _, _ in outcome.world.chowned]


def optional_int(text: Optional[str]) -> Optional[int]:
    return int(text) if text and text.lstrip("-").isdigit() else None
