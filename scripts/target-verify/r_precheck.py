# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Pre-checks of the bundle R case runner (design E "Pre-checks", runner.md
section 4).

Every check reads only; none changes the machine. All checks run, in the
order of the table in runner.md 4.2; the first refusal is the reason of the
not-started record, every refusal is printed. An empty result means the run
may start.

All roots (/proc, /sys, the cgroup root, /dev/shm), the home tree, the
user ids, PATH lookups and the venv probe come in through PrecheckInput,
so the tests run on a fake tree.

Series S: the source commit and the timpani-n build keys are those of the
run's source tree (the dev tree has no TIMPANI_SCX_ENQ_LAST), and with a
trace root a leftover trace instance of an earlier run is a refusal
(trace_instance_exists), and so is a saved trace of the same run name in
out/trace (trace_file_exists); the runner never removes either itself.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, FrozenSet, List, Optional, Tuple

from r_config import (APP_EVT, BUILD_SA, CMAKE_BUILD_TYPE_KEY, DEFAULT_TREE,
                      EVT_LIB, SOURCE_TREES, EVT_REL, EXAMPLE_LIB,
                      EXAMPLE_REL_CONSUMER, EXAMPLE_REL_PRODUCER,
                      GRPC_MIN_VERSION, OPEN_1_EXAMPLE_BUILD_TYPE,
                      OUR_THREAD_NAMES, PARTITION_ISOLATED, RT_CGROUP,
                      RUN_CGROUP, SHM_FILES, STATE_DISABLED, TCP_PORTS,
                      UDP_PORTS, BUILD_EX, BUILD_O, Build, Case, Device,
                      Paths, Roots, SourceTree, show_path)
from r_place_cpus import format_cpu_list, parse_cpu_list
from r_precheck_sys import (bound_udp_ports, listening_tcp_ports,
                            our_processes, read_cmake_cache, read_git_head,
                            read_line, read_word, threads_named)
from r_trace import INSTANCES, leftover_instances, stats_file, trace_file

ROOT_UID = 0
ROOT_USER = "root"
UNREADABLE = "unreadable"
MISSING_VALUE = "(missing)"
EXECUTABLE_BITS = 0o111
PROGRAMS = ("stdbuf", "ss", "bash")
TOOLS = ("env_report.sh", "scx_watch.py", "timpani_log_stats.py",
         "gpdata_stats.py", "gpdata_events.py", "clock_sampler.py",
         "fault_sink.py", "recovery_stop.py", "app_log_stats.py",
         "o_log_stats.py", "irq_delta.py", "kmsg_delta.py",
         "r_place_exec.py", "evt_stats.py", "evt_log_parse.py")
STUBS = ("schedinfo_pb2.py", "schedinfo_pb2_grpc.py")
VERSION_RE = re.compile(r"^(\d+)\.(\d+)")
CMAKE_CACHE = "CMakeCache.txt"
ENQ_LAST_KEY = "TIMPANI_SCX_ENQ_LAST:BOOL"
N_CACHE_KEYS = ("CONFIG_TRACE_BPF:BOOL", "CONFIG_TRACE_BPF_EVENT:BOOL",
                ENQ_LAST_KEY, "TIMPANI_SCX_API:STRING")


@dataclass(frozen=True)
class Refusal:
    check_id: str
    message: str


@dataclass(frozen=True)
class ProbeResult:
    status: int
    output: str


@dataclass(frozen=True)
class PrecheckInput:
    roots: Roots
    paths: Paths
    device: Device
    case: Case
    build: Build
    run_dir: Path
    lock_acquired: bool
    euid: int
    sudo_user: Optional[str]
    runner_affinity: FrozenSet[int]
    self_dir: Path
    which: Callable[[str], Optional[str]]
    venv_probe: Callable[[], ProbeResult]
    tree: SourceTree = SOURCE_TREES[DEFAULT_TREE]
    trace_root: Optional[Path] = None     # series S: tracefs to look at


def _show(inp: PrecheckInput, path: Path) -> str:
    return show_path(path, inp.paths.home)


def _isolated_text(inp: PrecheckInput) -> str:
    return format_cpu_list(inp.device.isolated_cpus)


def check_not_root(inp: PrecheckInput) -> Optional[Refusal]:
    if inp.euid == ROOT_UID and inp.sudo_user and inp.sudo_user != ROOT_USER:
        return None
    return Refusal("not_root",
                   "the runner must be started with sudo by a normal user")


def check_kernel_release(inp: PrecheckInput) -> Optional[Refusal]:
    release = read_line(inp.roots.proc / "sys" / "kernel" / "osrelease")
    if release == inp.device.kernel_release:
        return None
    return Refusal("kernel_release",
                   f"kernel release is {release or UNREADABLE}, "
                   f"expected {inp.device.kernel_release}")


def _cpu_file(path: Path) -> Optional[FrozenSet[int]]:
    text = read_line(path)
    if text is None:
        return None
    try:
        return parse_cpu_list(text)
    except ValueError:
        return None


def check_isolated_set(inp: PrecheckInput) -> Optional[Refusal]:
    cpus = _cpu_file(inp.roots.cgroup / "cpuset.cpus.isolated")
    if cpus == inp.device.isolated_cpus:
        return None
    found = UNREADABLE if cpus is None else format_cpu_list(cpus)
    return Refusal("isolated_set", f"isolated CPUs are {found}, "
                                   f"expected {_isolated_text(inp)}")


def check_rt_cgroup(inp: PrecheckInput) -> Optional[Refusal]:
    base = inp.roots.cgroup / RT_CGROUP
    partition = read_line(base / "cpuset.cpus.partition")
    effective = _cpu_file(base / "cpuset.cpus.effective")
    if partition == PARTITION_ISOLATED and \
            effective == inp.device.isolated_cpus:
        return None
    shown = UNREADABLE if effective is None else format_cpu_list(effective)
    return Refusal("rt_cgroup",
                   f"{RT_CGROUP} is not an isolated partition on "
                   f"{_isolated_text(inp)}: "
                   f"partition={partition or UNREADABLE} effective={shown}")


def check_run_cgroup_exists(inp: PrecheckInput) -> Optional[Refusal]:
    if not (inp.roots.cgroup / RT_CGROUP / RUN_CGROUP).exists():
        return None
    return Refusal("run_cgroup_exists",
                   f"the cgroup {RT_CGROUP}/{RUN_CGROUP} exists; a previous "
                   "run did not clean up")


def check_lock_held(inp: PrecheckInput) -> Optional[Refusal]:
    if inp.lock_acquired:
        return None
    return Refusal("lock_held",
                   f"another runner holds {_show(inp, inp.paths.lock)}")


def check_run_dir_exists(inp: PrecheckInput) -> Optional[Refusal]:
    if not inp.run_dir.exists():
        return None
    return Refusal("run_dir_exists",
                   f"the run directory {_show(inp, inp.run_dir)} exists")


def check_sched_ext_state(inp: PrecheckInput) -> Optional[Refusal]:
    state = read_word(inp.roots.sys / "kernel" / "sched_ext" / "state")
    if state == STATE_DISABLED:
        return None
    return Refusal("sched_ext_state", f"sched_ext state is "
                   f"{state or UNREADABLE}, expected {STATE_DISABLED}")


def check_our_process_running(inp: PrecheckInput) -> Optional[Refusal]:
    found = our_processes(inp.roots.proc)
    if not found:
        return None
    name, pid = found[0]
    return Refusal("our_process_running", f"{name} runs as pid {pid}")


def check_task_thread_name_in_use(inp: PrecheckInput) -> Optional[Refusal]:
    found = threads_named(inp.roots.proc, OUR_THREAD_NAMES)
    if not found:
        return None
    comm, pid, _ = found[0]
    return Refusal("task_thread_name_in_use",
                   f"a thread named {comm} exists (pid {pid}); timpani-n "
                   "would pick the first one")


def check_port_in_use(inp: PrecheckInput) -> Optional[Refusal]:
    tcp = listening_tcp_ports(inp.roots.proc)
    busy_tcp = [port for port in TCP_PORTS if port in tcp]
    if busy_tcp:
        return Refusal("port_in_use", f"TCP port {busy_tcp[0]} is in use")
    udp = bound_udp_ports(inp.roots.proc)
    busy_udp = [port for port in UDP_PORTS if port in udp]
    if busy_udp:
        return Refusal("port_in_use", f"UDP port {busy_udp[0]} is in use")
    return None


def check_shm_exists(inp: PrecheckInput) -> Optional[Refusal]:
    found = [inp.roots.shm / name for name in SHM_FILES
             if (inp.roots.shm / name).exists()]
    if not found:
        return None
    return Refusal("shm_exists", f"{found[0]} exists; remove it as the work "
                                 "order says (R0)")


def _required_files(inp: PrecheckInput) -> Tuple[List[Path], List[Path]]:
    """(executables, plain files) that must exist (precheck 13)."""
    build, src, tools = inp.paths.build, inp.paths.src, inp.paths.tools_dir
    example = inp.paths.example
    executables = [build / inp.build.directory / "timpani-n",
                   build / BUILD_O / "timpani-o",
                   example / EXAMPLE_REL_CONSUMER,
                   example / EXAMPLE_REL_PRODUCER]
    files = [example / EXAMPLE_LIB, src / "scripts" / "mock_pullpiri.py"]
    files += [src / "scripts" / stub for stub in STUBS]
    files += [inp.paths.tools_tree / "scripts" / stub for stub in STUBS]
    files += [inp.paths.data_dir / inp.device.node_file,
              inp.paths.data_dir / inp.case.workload]
    files += [tools / tool for tool in TOOLS]
    files.append(inp.paths.venv_py)
    if inp.case.app == APP_EVT:
        executables.append(build / BUILD_SA / EVT_REL)
        files.append(build / BUILD_SA / EVT_LIB)
    return executables, files


def _is_executable(path: Path) -> bool:
    try:
        return path.is_file() and bool(path.stat().st_mode & EXECUTABLE_BITS)
    except OSError:
        return False


def check_missing_file(inp: PrecheckInput) -> Optional[Refusal]:
    executables, files = _required_files(inp)
    missing = [p for p in executables if not _is_executable(p)]
    missing += [p for p in files if not p.exists()]
    if not missing:
        return None
    shown = ", ".join(_show(inp, path) for path in missing)
    return Refusal("missing_file", f"missing {shown}")


def check_missing_program(inp: PrecheckInput) -> Optional[Refusal]:
    missing = [name for name in PROGRAMS if inp.which(name) is None]
    if not missing:
        return None
    return Refusal("missing_program",
                   f"program {', '.join(missing)} not found in PATH")


def _cache_problems(name: str, path: Path,
                    expected: Tuple[Tuple[str, str], ...]) -> List[str]:
    values = read_cmake_cache(path, [key for key, _ in expected])
    if values is None:
        return [f"{name} has no readable {CMAKE_CACHE}"]
    return [f"{name} has {key}={values.get(key, MISSING_VALUE)}, "
            f"expected {wanted}"
            for key, wanted in expected if values.get(key) != wanted]


def _plain_builds(inp: PrecheckInput) -> Tuple[Tuple[str, Path], ...]:
    """(name, directory) of the builds whose CMAKE_BUILD_TYPE must be
    empty (OPEN-1): timpani-o, the example (shared by every tree), and
    sample-apps for a series E case."""
    builds = ((BUILD_O, inp.paths.build / BUILD_O),
              (BUILD_EX, inp.paths.example))
    if inp.case.app == APP_EVT:
        builds += ((BUILD_SA, inp.paths.build / BUILD_SA),)
    return builds


def _n_expected(inp: PrecheckInput) -> Tuple[Tuple[str, str], ...]:
    """The timpani-n cache keys; no ENQ_LAST key for a tree without it."""
    build = inp.build
    expected = tuple(zip(N_CACHE_KEYS, ("ON", build.trace_event,
                                        build.enq_last, "AUTO")))
    return tuple(item for item in expected
                 if inp.tree.has_enq_last or item[0] != ENQ_LAST_KEY)


def check_build_config(inp: PrecheckInput) -> Optional[Refusal]:
    build = inp.build
    plain = ((CMAKE_BUILD_TYPE_KEY, OPEN_1_EXAMPLE_BUILD_TYPE),)
    problems = _cache_problems(
        build.directory, inp.paths.build / build.directory / CMAKE_CACHE,
        _n_expected(inp))
    for name, directory in _plain_builds(inp):
        problems += _cache_problems(name, directory / CMAKE_CACHE, plain)
    if not problems:
        return None
    return Refusal("build_config", "; ".join(problems))


def check_source_commit(inp: PrecheckInput) -> Optional[Refusal]:
    head = read_git_head(inp.paths.src)
    if head == inp.tree.commit:
        return None
    return Refusal("source_commit", f"the source tree is at "
                   f"{head or UNREADABLE}, expected {inp.tree.commit}")


def check_tools_location(inp: PrecheckInput) -> Optional[Refusal]:
    if inp.self_dir.resolve() == inp.paths.tools_dir.resolve():
        return None
    return Refusal("tools_location", "the runner must run from "
                   f"{_show(inp, inp.paths.tools_dir)}")


def check_venv(inp: PrecheckInput) -> Optional[Refusal]:
    probe = inp.venv_probe()
    if probe.status != 0:
        return Refusal("venv",
                       "the venv cannot import grpc, yaml and protobuf")
    match = VERSION_RE.match(probe.output)
    if match is None:
        return Refusal("venv", f"the venv printed no grpcio version: "
                               f"{probe.output!r}")
    version = (int(match.group(1)), int(match.group(2)))
    if version >= GRPC_MIN_VERSION:
        return None
    minimum = ".".join(map(str, GRPC_MIN_VERSION))
    return Refusal("venv",
                   f"grpcio {probe.output} is older than {minimum}")


def check_runner_on_isolated_cpu(inp: PrecheckInput) -> Optional[Refusal]:
    overlap = inp.runner_affinity & inp.device.isolated_cpus
    if not overlap:
        return None
    return Refusal("runner_on_isolated_cpu",
                   f"the runner may run on isolated CPUs "
                   f"{format_cpu_list(overlap)}; start it from a normal "
                   "login shell")


def check_trace_instance(inp: PrecheckInput) -> Optional[Refusal]:
    """Series S: a trace instance of an earlier run is still there."""
    if inp.trace_root is None:
        return None
    left = leftover_instances(inp.trace_root)
    if not left:
        return None
    return Refusal("trace_instance_exists",
                   f"the trace instance {', '.join(left)} exists under "
                   f"{inp.trace_root}; an earlier run did not remove it")


def check_trace_file(inp: PrecheckInput) -> Optional[Refusal]:
    """Series S: a saved trace of this run name is still in out/trace (an
    earlier attempt; move out/trace aside together with out/r)."""
    if inp.trace_root is None:
        return None
    run = inp.run_dir.name
    found = [path for name in INSTANCES
             for path in (trace_file(inp.paths.trace, run, name),
                          stats_file(inp.paths.trace, run, name))
             if path.exists()]
    if not found:
        return None
    return Refusal("trace_file_exists",
                   f"{_show(inp, found[0])} exists; an earlier attempt "
                   f"saved a trace under this run name")


CHECKS: Tuple[Callable[[PrecheckInput], Optional[Refusal]], ...] = (
    check_not_root, check_kernel_release, check_isolated_set,
    check_rt_cgroup, check_run_cgroup_exists, check_lock_held,
    check_run_dir_exists, check_sched_ext_state, check_our_process_running,
    check_task_thread_name_in_use, check_port_in_use, check_shm_exists,
    check_missing_file, check_missing_program, check_build_config,
    check_source_commit, check_tools_location, check_venv,
    check_runner_on_isolated_cpu, check_trace_instance, check_trace_file,
)


def run_prechecks(inp: PrecheckInput) -> Tuple[Refusal, ...]:
    """All checks in table order; an empty tuple means the run may start."""
    results = (check(inp) for check in CHECKS)
    return tuple(refusal for refusal in results if refusal is not None)
