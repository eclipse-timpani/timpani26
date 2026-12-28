# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Pre-checks of svc_check.py: those of the case runner that also hold here
(r_precheck.py), the files and programs this tool needs, and that nothing
of an earlier run of it is left. They only read. Every refusal is
returned; an empty result means the run may start.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple

import r_precheck as rp
import svc_unit as su
from r_case_deps import Deps
from r_config import (BUILD_O, E_CASES, WL_BOTH, Device, Paths, paths_for,
                      show_path)
from r_precheck import PrecheckInput, Refusal
from r_precheck_sys import read_cmake_cache

BUILD_NAME = "n-on-norm"
PROGRAMS = ("systemctl", "journalctl", "ldd", "stdbuf")
SHOW_LIMIT_S = 30.0
RUNNER_CHECKS = (
    rp.check_not_root, rp.check_kernel_release, rp.check_isolated_set,
    rp.check_lock_held, rp.check_sched_ext_state,
    rp.check_our_process_running, rp.check_task_thread_name_in_use,
    rp.check_port_in_use, rp.check_shm_exists, rp.check_source_commit,
    rp.check_tools_location, rp.check_venv, rp.check_runner_on_isolated_cpu)


@dataclass(frozen=True)
class CommandResult:
    status: int
    stdout: str
    stderr: str


RunCommand = Callable[[Sequence[str], float], CommandResult]


def load_state(run: RunCommand) -> str:
    """LoadState of the unit: loaded, not-found, ... or "" if unknown."""
    done = run(("systemctl", "show", su.UNIT, "--no-pager", "-p",
                "LoadState"), SHOW_LIMIT_S)
    return su.parse_show(done.stdout).get("LoadState", "")


def _input(base: Deps, device: Device, out: Path,
           acquired: bool) -> PrecheckInput:
    paths = paths_for(base.home)
    try:
        affinity = base.getaffinity(0)
    except OSError:
        affinity = frozenset()
    return PrecheckInput(
        roots=base.roots, paths=paths, device=device, case=E_CASES[0],
        build=base.config.builds[BUILD_NAME], run_dir=out,
        lock_acquired=acquired, euid=base.euid, sudo_user=base.sudo_user,
        runner_affinity=affinity, self_dir=base.self_dir, which=base.which,
        venv_probe=lambda: base.venv_probe(paths.venv_py))


def check_files(paths: Paths, device: Device) -> Optional[Refusal]:
    programs = (paths.build / BUILD_NAME / su.PROGRAM,
                paths.build / BUILD_O / "timpani-o")
    files = programs + (
        paths.src / "timpani-n" / "timpani-n.service",
        paths.src / "timpani-n" / su.CONF,
        paths.src / "scripts" / "mock_pullpiri.py",
        *(paths.src / "scripts" / stub for stub in rp.STUBS),
        paths.data_dir / device.node_file, paths.data_dir / WL_BOTH,
        paths.venv_py)
    missing = [p for p in files if not p.is_file()]
    missing += [p for p in programs
                if p.is_file() and not os.access(p, os.X_OK)]
    if not missing:
        return None
    shown = ", ".join(show_path(p, paths.home) for p in missing)
    return Refusal("missing_file", f"missing or not executable: {shown}")


def check_programs(which: Callable[[str], Optional[str]]
                   ) -> Optional[Refusal]:
    missing = [name for name in PROGRAMS if which(name) is None]
    return Refusal("missing_program", f"program {', '.join(missing)} not "
                                      "found in PATH") if missing else None


def check_n_build(base: Deps, paths: Paths) -> Optional[Refusal]:
    build = base.config.builds[BUILD_NAME]
    expected = dict(zip(rp.N_CACHE_KEYS, ("ON", build.trace_event,
                                          build.enq_last, "AUTO")))
    found = read_cmake_cache(paths.build / BUILD_NAME / rp.CMAKE_CACHE,
                             expected)
    wrong = [f"{key}={(found or {}).get(key, rp.MISSING_VALUE)}"
             for key, value in expected.items()
             if (found or {}).get(key) != value]
    return Refusal("build_config", f"{BUILD_NAME} has {', '.join(wrong)}") \
        if wrong else None


def check_left_over(run: RunCommand, install_dir: Path,
                    unit_dir: Path) -> Optional[Refusal]:
    """Of an earlier run of this tool that was killed."""
    left: List[str] = [str(p) for p in (install_dir, unit_dir / su.UNIT)
                       if os.path.lexists(p)]
    state = load_state(run)
    if state != "not-found":
        left.append(f"{su.UNIT} LoadState={state or 'unknown'}")
    return Refusal("left_over", f"{', '.join(left)}: remove it as the "
                                "README says") if left else None


def refusals(base: Deps, run: RunCommand, device: Device, out: Path,
             acquired: bool, is_out_usable: bool, install_dir: Path,
             unit_dir: Path) -> Tuple[Refusal, ...]:
    paths = paths_for(base.home)
    inp = _input(base, device, out, acquired)
    found = [check(inp) for check in RUNNER_CHECKS]
    found += [check_files(paths, device), check_programs(base.which),
              check_n_build(base, paths)]
    if not is_out_usable:
        found.append(Refusal("out_dir", "--out exists, or its parent does "
                                        "not"))
    if not unit_dir.is_dir():
        found.append(Refusal("no_systemd", f"{unit_dir} does not exist"))
    else:
        found.append(check_left_over(run, install_dir, unit_dir))
    return tuple(refusal for refusal in found if refusal is not None)
