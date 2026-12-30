# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
A fake target for the case-runner tests (runner.md 8.1).

build_world() makes, under one base directory:
- root/: fake /proc (net/tcp*, net/udp*, sys/kernel/osrelease, interrupts,
  softirqs), /sys (sched_ext state), the cgroup root (cpuset.cpus.isolated,
  rt-isolated partition and effective set) and /dev/shm;
- home/: the t26s2 tree with fake programs at the real paths, the CMake
  caches, the source HEAD, the venv interpreter (a link to this Python),
  and a fake ss;
- shared/: the coordination files of the fakes.
make_deps() returns the runner's Deps for that world with short limits.
FakeKernel plays the kernel's part where a fake program cannot: when the
fake timpani-n dies (also by SIGKILL) the scheduler is detached, and the
/proc entries of dead processes disappear.
The cpuset rules that E-cpuset needs: a process that joins the run cgroup
gets the isolated CPUs for all its threads, and a thread outside it cannot
be pinned to an isolated CPU (EINVAL).
"""

from __future__ import annotations

import dataclasses
import errno
import os
import shutil
import sys
import threading
import types
from dataclasses import dataclass, field
from pathlib import Path
from typing import FrozenSet, List, Tuple

FAKES = Path(__file__).resolve().parent
SCRIPTS = FAKES.parent.parent
TV = SCRIPTS / "target-verify"
sys.path.insert(0, str(TV))

import fakelib  # noqa: E402  (path set above)
import r_config  # noqa: E402
from r_case_deps import CgroupOps, Deps  # noqa: E402
from r_place_cpus import format_cpu_list, parse_cpu_list  # noqa: E402
from r_precheck import ProbeResult  # noqa: E402
from r_precheck_sys import our_processes  # noqa: E402
from r_proc import REAL_CLOCK  # noqa: E402

TEST_WINDOW_S = 1
# app_ready_s is not short: a fake application is two interpreter starts
# (the exec wrapper, then the fake), and that took more than 2 s on a
# loaded machine. A wait that succeeds ends early, so only the tests of a
# thread set that never appears wait this long. o_ready_s for the same
# reason: with 2 s the start of the fake timpani-o timed out under load.
TEST_LIMITS = r_config.Limits(
    clock_first_sample_s=3.0, sink_ready_s=3.0, o_ready_s=10.0,
    app_ready_s=10.0, scx_first_sample_s=3.0, n_ready_s=3.0, mock_exit_s=3.0,
    table_ready_s=3.0, settle_s=0.3, s2_offset_s=0.6, poll_s=0.05,
    n_sigint_s=1.0, n_sigterm_s=1.0, kill_wait_s=3.0, detach_wait_s=2.0,
    app_sigint_s=1.0, app_sigterm_s=1.0, sigterm_s=1.0, tool_s=10.0,
    stats_tool_s=20.0, recovery_s=5.0, reader_join_s=2.0,
    late_app_delay_s=0.3, late_bind_wait_s=3.0, cpuset_hold_s=0.3,
    olost_lost_wait_s=2.0, olost_unsent_wait_s=3.0, olost_hold_s=0.3,
    olost_reconnect_s=3.0)
SUDO_IDS = (4242, 4343)
RUNNER_CPUS = frozenset({0, 1})
STAT_PROCESSOR_INDEX = 39 - 3     # field 39 (proc(5)), fields start at 3
NET_HEADER = ("  sl  local_address rem_address   st tx_queue rx_queue tr "
              "tm->when retrnsmt   uid  timeout inode\n")
PROGRAMS = (
    ("build/n-off-norm/timpani-n", "fake_timpani_n.py"),
    ("build/n-on-norm/timpani-n", "fake_timpani_n.py"),
    ("build/n-off/timpani-n", "fake_timpani_n.py"),
    ("build/o/timpani-o", "fake_timpani_o.py"),
    ("build/ex/radar_based_fcw/fcw_consumer", "fake_consumer.py"),
    ("build/ex/radar_based_fcw/mock_radar_producer", "fake_producer.py"),
    ("build/sa/evttask", "fake_evttask.py"),
    ("src/scripts/mock_pullpiri.py", "fake_mock_pullpiri.py"),
)
TOOLS = (
    ("env_report.sh", "fake_env_report.sh"),
    ("scx_watch.py", "fake_scx_watch.py"),
    ("clock_sampler.py", "fake_clock_sampler.py"),
    ("fault_sink.py", "fake_fault_sink.py"),
    ("recovery_stop.py", "fake_recovery_stop.py"),
    ("r_place_exec.py", "fake_place_exec.py"),
) + tuple((name, "fake_stat.py") for name in (
    "timpani_log_stats.py", "gpdata_stats.py", "gpdata_events.py",
    "app_log_stats.py", "o_log_stats.py", "irq_delta.py", "kmsg_delta.py",
    "evt_stats.py", "evt_log_parse.py"))
N_CACHE = {"n-off-norm": ("OFF", "OFF"), "n-on-norm": ("ON", "OFF"),
           "n-off": ("OFF", "ON")}
INTERRUPTS = ("           CPU0       CPU1       CPU2       CPU3\n"
              "LOC:        100        200        300        400   Local "
              "timer interrupts\n")
SOFTIRQS = ("                    CPU0       CPU1       CPU2       CPU3\n"
            "          HI:          0          1          0          0\n")


@dataclass(frozen=True)
class World:
    base: Path
    mode: str
    device_id: str
    roots: r_config.Roots
    paths: r_config.Paths
    shared: Path
    chowned: List[Tuple[str, int, int]] = field(default_factory=list)

    @property
    def modes(self) -> Tuple[str, ...]:
        return tuple(m for m in self.mode.split(",") if m)


def write(path: Path, text: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(mode)


def install(source: Path, target: Path) -> None:
    """Copy a fake program; Python fakes get this interpreter."""
    text = source.read_text()
    if source.suffix == ".py":
        text = f"#!{sys.executable}\n" + text.split("\n", 1)[1]
    write(target, text, 0o755)


def _roots(roots: r_config.Roots, device: r_config.Device) -> None:
    isolated = format_cpu_list(device.isolated_cpus)
    write(roots.proc / "sys/kernel/osrelease", device.kernel_release + "\n")
    for name in ("tcp", "tcp6", "udp", "udp6"):
        write(roots.proc / "net" / name, NET_HEADER)
    write(roots.proc / "interrupts", INTERRUPTS)
    write(roots.proc / "softirqs", SOFTIRQS)
    write(roots.sys / "kernel/sched_ext/state", "disabled\n")
    write(roots.cgroup / "cpuset.cpus.isolated", isolated + "\n")
    write(roots.cgroup / "rt-isolated/cpuset.cpus.partition", "isolated\n")
    write(roots.cgroup / "rt-isolated/cpuset.cpus.effective", isolated + "\n")
    roots.shm.mkdir(parents=True)


def _home(paths: r_config.Paths) -> None:
    for rel, fake in PROGRAMS:
        install(FAKES / fake, paths.base / rel)
    for rel in ("src/scripts/schedinfo_pb2.py",
                "src/scripts/schedinfo_pb2_grpc.py",
                "tools/scripts/schedinfo_pb2.py",
                "tools/scripts/schedinfo_pb2_grpc.py",
                "build/ex/libtimpani_rt.so", "build/sa/libtimpani_evt.so"):
        write(paths.base / rel, "")
    for name, fake in TOOLS:
        install(FAKES / fake, paths.tools_dir / name)
    shutil.copytree(TV / "r_data", paths.data_dir)
    for name, (enq, event) in N_CACHE.items():
        write(paths.build / name / "CMakeCache.txt",
              "CONFIG_TRACE_BPF:BOOL=ON\n"
              f"CONFIG_TRACE_BPF_EVENT:BOOL={event}\n"
              f"TIMPANI_SCX_ENQ_LAST:BOOL={enq}\n"
              "TIMPANI_SCX_API:STRING=AUTO\n")
    for name in ("o", "ex", "sa"):
        write(paths.build / name / "CMakeCache.txt",
              "CMAKE_BUILD_TYPE:STRING=\n")
    write(paths.src / ".git/HEAD", r_config.CODE_COMMIT + "\n")
    write(paths.tools_tree / ".git/HEAD", "3ca6a94" + "0" * 33 + "\n")
    paths.venv_py.parent.mkdir(parents=True)
    paths.venv_py.symlink_to(sys.executable)
    install(FAKES / "fake_ss.py", paths.home / "bin" / "ss")
    for directory in (paths.runs, paths.r6_0):
        directory.mkdir(parents=True)


def build_world(base: Path, mode: str = "", device_id: str = "b1") -> World:
    roots = r_config.Roots.under(base / "root")
    paths = r_config.paths_for(base / "home")
    device = r_config.DEFAULT_CONFIG.devices[device_id]
    _roots(roots, device)
    _home(paths)
    (base / "shared").mkdir()
    return load_world(base, mode, device_id)


def load_world(base: Path, mode: str, device_id: str) -> World:
    return World(base=base, mode=mode, device_id=device_id,
                 roots=r_config.Roots.under(base / "root"),
                 paths=r_config.paths_for(base / "home"),
                 shared=base / "shared")


def short_config(limits: r_config.Limits = TEST_LIMITS
                ) -> r_config.RunnerConfig:
    """The real cases with a window of TEST_WINDOW_S seconds."""
    base = r_config.make_config(limits=limits)
    cases = {name: dataclasses.replace(case, window_s=TEST_WINDOW_S)
             for name, case in base.cases.items()}
    test_case = dataclasses.replace(cases["R1-a"], name="R-test")
    cases["R-test"] = test_case
    return dataclasses.replace(base, cases=types.MappingProxyType(cases))


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _task_dir(world: World, tid: int) -> Path:
    found = sorted(world.roots.proc.glob(f"[0-9]*/task/{tid}"))
    if not found:
        raise OSError(errno.ESRCH, f"no thread {tid}")
    return found[0]


def _rewrite_allowed(task: Path, cpus: FrozenSet[int]) -> None:
    lines = (task / "status").read_text().splitlines()
    text = "".join(
        (f"Cpus_allowed_list:\t{format_cpu_list(cpus)}" if line.startswith(
            "Cpus_allowed_list:") else line) + "\n" for line in lines)
    tmp = task / ".status.tmp"
    tmp.write_text(text)
    os.replace(tmp, task / "status")
    head, _, rest = (task / "stat").read_text().rpartition(")")
    fields = rest.split()
    fields[STAT_PROCESSOR_INDEX] = str(max(cpus))   # last CPU: the highest
    (task / ".stat.tmp").write_text(head + ") " + " ".join(fields) + "\n")
    os.replace(task / ".stat.tmp", task / "stat")


def _isolated(world: World) -> FrozenSet[int]:
    return r_config.DEFAULT_CONFIG.devices[world.device_id].isolated_cpus


def _in_run_cgroup(world: World, pid: str) -> bool:
    procs = world.roots.cgroup / "rt-isolated/t26r/cgroup.procs"
    return procs.exists() and pid in procs.read_text().split()


def allowed_of(world: World, tid: int) -> FrozenSet[int]:
    """sched_getaffinity on the fake /proc; 0 is the runner."""
    if tid == 0:
        return RUNNER_CPUS
    for line in (_task_dir(world, tid) / "status").read_text().splitlines():
        if line.startswith("Cpus_allowed_list:"):
            return parse_cpu_list(line.split(":", 1)[1])
    raise OSError(errno.ESRCH, f"no thread {tid}")


def fake_join(world: World):
    """A write to cgroup.procs: the cpuset gives every thread its CPUs."""
    def join(directory: Path, pid: int) -> None:
        if "join_fails" in world.modes:
            raise OSError(errno.EACCES, "Permission denied")
        with open(directory / "cgroup.procs", "a") as procs:
            procs.write(f"{pid}\n")
        with fakelib.stat_lock(world.shared):
            for task in (world.roots.proc / str(pid) / "task").iterdir():
                _rewrite_allowed(task, _isolated(world))
    return join


def fake_ops(world: World):
    """setaffinity, cgroup mkdir/rmdir/join and chown on the fake tree."""
    def setaffinity(tid: int, cpus: FrozenSet[int]) -> None:
        if "setaffinity_fails" in world.modes:
            raise OSError(errno.EINVAL, "Invalid argument")
        task = _task_dir(world, tid)
        if "cbs_pin_fails" in world.modes and \
                (task / "comm").read_text().strip() == "cbs_task":
            raise OSError(errno.EINVAL, "Invalid argument")
        if cpus & _isolated(world) and \
                not _in_run_cgroup(world, task.parent.parent.name):
            raise OSError(errno.EINVAL, "Invalid argument")
        with fakelib.stat_lock(world.shared):
            _rewrite_allowed(task, cpus)

    def mkdir(path: Path) -> None:
        if "mkdir_fails" in world.modes:
            raise OSError(errno.EACCES, "Permission denied")
        os.mkdir(path)
        (path / "cgroup.procs").write_text("")

    def rmdir(path: Path) -> None:
        if "rmdir_fails" in world.modes:
            raise OSError(errno.EBUSY, "Device or resource busy")
        (path / "cgroup.procs").unlink()
        os.rmdir(path)

    def chown(path: Path, uid: int, gid: int) -> None:
        world.chowned.append((str(path), uid, gid))

    return setaffinity, CgroupOps(mkdir=mkdir, rmdir=rmdir,
                                  join=fake_join(world)), chown


def _which(world: World):
    def which(name: str):
        if name == "ss":
            return str(world.paths.home / "bin" / "ss")
        return shutil.which(name) or f"/usr/bin/{name}"
    return which


def _env(world: World, config: r_config.RunnerConfig) -> dict:
    """Environment of the fakes. The CBS CPU is not given here: the fake
    timpani-n reports the one the fake timpani-o placed from the node file
    (shared/o_cbs_cpu), not a value the runner computes."""
    device = config.devices[world.device_id]
    env = dict(os.environ)
    env.update(FAKE_ROOT=str(world.base / "root"),
               FAKE_SHARED=str(world.shared), FAKE_MODE=world.mode,
               FAKE_TT_CPU=str(device.tt_cpu), PYTHONPATH=str(FAKES))
    return env


def make_deps(world: World, config: r_config.RunnerConfig = None,
              **overrides) -> Deps:
    """Deps of the runner in the fake world."""
    config = config or short_config()
    setaffinity, cgroup, chown = fake_ops(world)

    def place_prefix(procs: Path, cpus: FrozenSet[int]):
        return (sys.executable, str(FAKES / "fake_place_exec.py"),
                "--procs", str(procs), "--cpus", format_cpu_list(cpus),
                "--")

    def scan(proc: Path):
        return tuple(m for m in our_processes(proc) if alive(m[1]))

    deps = Deps(
        roots=world.roots, home=world.paths.home, clock=REAL_CLOCK, euid=0,
        sudo_ids=SUDO_IDS, sudo_user="tester", python=sys.executable,
        stdbuf=(), place_prefix=place_prefix, setaffinity=setaffinity,
        getaffinity=lambda tid: allowed_of(world, tid), cgroup=cgroup,
        chown=chown, which=_which(world),
        venv_probe=lambda path: ProbeResult(0, "1.80.1"),
        self_dir=world.paths.tools_dir, base_env=_env(world, config),
        config=config, scan_ours=scan)
    return dataclasses.replace(deps, **overrides)


class FakeKernel(threading.Thread):
    """Detach the fake scheduler when timpani-n dies; drop dead /proc
    entries (what the kernel does and a killed fake cannot)."""

    def __init__(self, world: World) -> None:
        super().__init__(daemon=True)
        self.world = world
        self.done = threading.Event()

    def run(self) -> None:
        while not self.done.wait(0.02):
            self._detach()
            self._prune()

    def _detach(self) -> None:
        pid_file = self.world.shared / "n_pid"
        try:
            pid = int(pid_file.read_text())
        except (OSError, ValueError):
            return
        if not alive(pid):
            base = self.world.roots.sys / "kernel/sched_ext"
            # In one step: the runner reads this file at the same time,
            # and a file that is emptied first is read as "unreadable".
            (base / ".state.tmp").write_text("disabled\n")
            os.replace(base / ".state.tmp", base / "state")
            shutil.rmtree(base / "root", ignore_errors=True)
            pid_file.unlink()

    def _prune(self) -> None:
        for entry in self.world.roots.proc.glob("[0-9]*"):
            if not alive(int(entry.name)):
                shutil.rmtree(entry, ignore_errors=True)

    def stop(self) -> None:
        self.done.set()
        self.join(5)
