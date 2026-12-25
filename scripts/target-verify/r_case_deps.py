# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Everything the bundle R case runner takes from the machine, in one frozen
record (runner.md 6.13): the roots of /proc, /sys, /dev/shm and the cgroup
tree, the home of the user who called sudo, the clock, the user ids, the
CPU affinity calls, the cgroup calls, chown, PATH lookups, the venv probe
and the configuration.

real_deps() builds the record for a run on a target. Its base_env sets
PYTHONDONTWRITEBYTECODE=1: the Python children run as root and must not
leave root-owned __pycache__ folders in the user's trees (C-4). The tests build their
own record with fake trees and fake programs; there is no environment
variable test hook in production code, so nothing can steer a root run.
"""

from __future__ import annotations

import errno
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, FrozenSet, Mapping, Optional, Tuple

from r_config import (ALLOW_SIGKILL_TIMPANI_N, DEFAULT_CONFIG, Roots,
                      RunnerConfig, paths_for)
from r_place_cpus import format_cpu_list
from r_place_exec import write_procs
from r_precheck import ProbeResult
from r_precheck_sys import our_processes
from r_proc import REAL_CLOCK, Clock
from r_trace import REAL_TRACE_OPS, TraceOps

STDBUF = ("stdbuf", "-oL", "-eL")
VENV_PROBE_CODE = ("import grpc, yaml, google.protobuf; "
                   "print(grpc.__version__)")
PROBE_FAILED = -1
PLACE_EXEC = "r_place_exec.py"
NO_BYTECODE_ENV = (("PYTHONDONTWRITEBYTECODE", "1"),)


ScanFn = Callable[[Path], Tuple[Tuple[str, int], ...]]


def join_cgroup(directory: Path, pid: int) -> None:
    """Move the process pid with all its threads into the cgroup."""
    write_procs(directory / "cgroup.procs", f"{pid}\n")


@dataclass(frozen=True)
class CgroupOps:
    mkdir: Callable[[Path], None]
    rmdir: Callable[[Path], None]
    join: Callable[[Path, int], None] = join_cgroup


@dataclass(frozen=True)
class Deps:
    roots: Roots
    home: Path
    clock: Clock
    euid: int
    sudo_ids: Optional[Tuple[int, int]]
    sudo_user: Optional[str]
    python: str
    stdbuf: Tuple[str, ...]
    place_prefix: Callable[[Path, FrozenSet[int]], Tuple[str, ...]]
    setaffinity: Callable[[int, FrozenSet[int]], None]
    getaffinity: Callable[[int], FrozenSet[int]]
    cgroup: CgroupOps
    chown: Callable[[Path, int, int], None]
    which: Callable[[str], Optional[str]]
    venv_probe: Callable[[Path], ProbeResult]
    self_dir: Path
    base_env: Mapping[str, str]
    config: RunnerConfig
    scan_ours: ScanFn = our_processes
    allow_sigkill_n: bool = ALLOW_SIGKILL_TIMPANI_N
    trace_ops: TraceOps = REAL_TRACE_OPS      # series S tracefs mkdir/rmdir


def sudo_ids_from(environ: Mapping[str, str]) -> Optional[Tuple[int, int]]:
    """(uid, gid) of the user who called sudo, or None."""
    try:
        return int(environ["SUDO_UID"]), int(environ["SUDO_GID"])
    except (KeyError, ValueError):
        return None


def set_affinity(pid: int, cpus: FrozenSet[int]) -> None:
    if not hasattr(os, "sched_setaffinity"):
        raise OSError(errno.ENOSYS, "sched_setaffinity is not available")
    os.sched_setaffinity(pid, cpus)


def get_affinity(pid: int) -> FrozenSet[int]:
    if not hasattr(os, "sched_getaffinity"):
        raise OSError(errno.ENOSYS, "sched_getaffinity is not available")
    return frozenset(os.sched_getaffinity(pid))


def probe_venv(venv_py: Path, limit_s: float) -> ProbeResult:
    """Run the import probe of precheck 18 with the venv interpreter."""
    try:
        done = subprocess.run([str(venv_py), "-c", VENV_PROBE_CODE],
                              stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=limit_s,
                              check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ProbeResult(PROBE_FAILED, "")
    return ProbeResult(done.returncode,
                       done.stdout.decode(errors="replace").strip())


def place_prefix_for(python: str, tools_dir: Path
                     ) -> Callable[[Path, FrozenSet[int]], Tuple[str, ...]]:
    """The exec wrapper in front of an application (runner.md 1.4)."""
    def prefix(procs: Path, cpus: FrozenSet[int]) -> Tuple[str, ...]:
        return (python, str(tools_dir / PLACE_EXEC), "--procs", str(procs),
                "--cpus", format_cpu_list(cpus), "--")
    return prefix


def real_deps(environ: Mapping[str, str], home: Path) -> Deps:
    """The record for a run on a target, home = the sudo user's home."""
    limits = DEFAULT_CONFIG.limits
    tools_dir = paths_for(home).tools_dir
    return Deps(
        roots=Roots.real(), home=home, clock=REAL_CLOCK, euid=os.geteuid(),
        sudo_ids=sudo_ids_from(environ), sudo_user=environ.get("SUDO_USER"),
        python=sys.executable, stdbuf=STDBUF,
        place_prefix=place_prefix_for(sys.executable, tools_dir),
        setaffinity=set_affinity, getaffinity=get_affinity,
        cgroup=CgroupOps(mkdir=os.mkdir, rmdir=os.rmdir), chown=os.chown,
        which=shutil.which,
        venv_probe=lambda path: probe_venv(path, limits.tool_s),
        self_dir=Path(__file__).resolve().parent,
        base_env={**environ, **dict(NO_BYTECODE_ENV)}, config=DEFAULT_CONFIG)
