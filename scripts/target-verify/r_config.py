# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Fixed settings of the bundle R/B runner: devices, builds, layouts, cases,
series, time limits and paths. Series B runs the bundle B cases (P1
basic behaviour), series E the Event core cases (P1, evttask in place of
the FCW consumer); the R cases stay defined for their tests.

Pure data and small pure functions; this module reads and writes nothing.
r_case.py and r_series.py take every value from here, so the operator
chooses nothing. The open points of the design (OPEN-1 .. OPEN-7) are named
constants; a decision of the project leader changes one line.

Sources: bundle R design (sections A-I), the author's corrections (C-1 ..
C-4) and the runner spec (runner.md section 2). Code references are to
commit ac9ba39; those of the E cases to commit 1678138.

Series S (stall comparison before the merge of PR #87): B-share S_REPS
times on one source tree, "pr" (the pinned source CODE_COMMIT, the
default of every tool; it was the PR head when the series was run) or
"dev" (DEV_COMMIT, develop_1.0 before PR #87, with its own source and
build directories); every even rep records a scheduler trace
(r_trace.py).

Series D (Deadline Miss Monitor, feature 013, faults made on purpose):
D-late and D-hang, run one by one with r_case.py. Their code references
are to commit a0e6e8d.
"""

from __future__ import annotations

import dataclasses
import types
from dataclasses import dataclass
from pathlib import Path
from typing import FrozenSet, Mapping, Optional, Tuple

RUNNER_VERSION = 1
# The source under test: the head a0e6e8d of PR #127 (feature 013 merged with
# develop_1.0 at 98a2a98) plus the memory lock of PR #128. The branch
# verify/59-dm-lock is for verification only.
# The tools are checked out apart from it (Paths.tools_tree), at their own
# commit.
CODE_COMMIT = "0b5029771046ec8d99f81b64425d814ab7d326b0"
CODE_COMMIT7 = "0b50297"
# develop_1.0 before PR #87 (the "dev" tree of series S).
DEV_COMMIT = "2487a6009725f7a22ecfbb4412e76690c7b2727c"
COMMIT7_LEN = 7
BASE_DIR_NAME = "t26s2"
NODE_NAME = "t26s2"                       # D-3
LOCAL_HOST = "127.0.0.1"
PORT_SCHEDINFO = 50052                    # timpani-o/src/main.cpp:139
PORT_ORCHESTRATOR = 50060                 # hardcoded, main.cpp:188
PORT_SINK = 50071                         # D-5, D-10
PORT_SOMEIP_UDP = 30490                   # vsomeip.hpp:159
TCP_PORTS = (PORT_SCHEDINFO, PORT_ORCHESTRATOR, PORT_SINK)
UDP_PORTS = (PORT_SOMEIP_UDP,)
RT_CGROUP = "rt-isolated"                 # cgroup_setup_x86.txt:30
RUN_CGROUP = "t26r"                       # D-7
PARTITION_ISOLATED = "isolated"
EVT_SHM_FILE = "timpani_evt"              # evt_shm_owner.h DEFAULT_SHM_NAME
TTJOB_SHM_FILE = "timpani_ttjob"           # timpani_ttjob_shm.h (feature 013)
SHM_FILES = ("timpani_rt", "timpani_ttsched", EVT_SHM_FILE,
             TTJOB_SHM_FILE)
TIMPANI_RT_MAGIC = 0x54525400             # timpani_rt_shm.h:24
SHM_MAGIC_BYTES = 4                       # first field uint32 magic
POLICY_SCHED_EXT = 7                      # Linux SCHED_EXT
STATE_DISABLED = "disabled"
STATE_ENABLED = "enabled"
OPS_NAME = "timpani"                      # timpani.bpf.c:1098
GRPC_MIN_VERSION = (1, 80)                # schedinfo_pb2_grpc.py:8
VENV_REL = "verify-53-v3/patched/scripts/.venv"
VENV_PY_REL = VENV_REL + "/bin/python3"
OLD_LOGS_REL = "verify-53-v3/logs"
OLD_RUN_COUNT = 5
OLD_BPFSTATS_RUN_COUNT = 2
OLD_VARIANTS = ("base", "verify")
OLD_RUNS = tuple(f"s9-r{r}-{v}" for r in range(1, OLD_RUN_COUNT + 1)
                 for v in OLD_VARIANTS)
OLD_BPFSTATS_SET = "bpfstats-runs"
OLD_BPFSTATS_RUNS = tuple(f"s9-r{r}-{v}"
                          for r in range(1, OLD_BPFSTATS_RUN_COUNT + 1)
                          for v in OLD_VARIANTS)
EXAMPLE_REL_CONSUMER = "radar_based_fcw/fcw_consumer"
EXAMPLE_REL_PRODUCER = "radar_based_fcw/mock_radar_producer"
EXAMPLE_LIB = "libtimpani_rt.so"
BUILD_O = "o"
BUILD_EX = "ex"
PRODUCER_THREADS = (("mock_radar_prod", 1), ("tt_task", 1))
CONSUMER_THREADS = (("fcw_consumer", 2), ("cbs_task", 1))
# Helper threads of the P1 sample (mock_radar_producer.cpp TX_THREAD_NAME,
# fcw_consumer.cpp LOG_THREAD_NAME): not real-time, may be absent (older
# trees), placed like the other unregistered threads of their process.
PRODUCER_HELPER = "radar_tx"
CONSUMER_HELPER = "fcw_log"
PRODUCER_OPTIONAL = ((PRODUCER_HELPER, 1),)
CONSUMER_OPTIONAL = ((CONSUMER_HELPER, 1),)
TT_TASK = "tt_task"
CBS_TASK = "cbs_task"
CBS_WORKLOAD_ID = "verify_wl_cbs"         # scripts/mock_pullpiri.yaml:18
TT_WORKLOAD_ID = "fcw_producer_tt"        # scripts/mock_pullpiri.yaml:5
OUR_BINARIES = ("timpani-n", "timpani-o", "fcw_consumer",
                "mock_radar_producer", "evttask")
OUR_SCRIPTS = ("mock_pullpiri.py", "fault_sink.py", "recovery_stop.py",
               "clock_sampler.py", "scx_watch.py")
OUR_THREAD_NAMES = (TT_TASK, CBS_TASK)
# Series E: evttask (sample-apps/src/evttask.c) in place of the consumer.
APP_FCW = "fcw"
APP_EVT = "evt"
BUILD_SA = "sa"                           # sample-apps build directory
EVT_REL = "evttask"                       # CMake target evttask
EVT_LIB = "libtimpani_evt.so"             # CMake target timpani_evt
EVT_MAIN = "evttask"                      # main thread (process name)
EVT_POSTER = "evt_poster"                 # evttask.c:32
EVT_THREADS = ((EVT_MAIN, 1), (CBS_TASK, 1), (EVT_POSTER, 1))
CMAKE_BUILD_TYPE_KEY = "CMAKE_BUILD_TYPE:STRING"
# Open points (C-3); one line each changes a decision.
OPEN_1_EXAMPLE_BUILD_TYPE = ""            # unoptimised build/ex and build/o
OPEN_2_TASKS_ON_PAIR = True               # tt_task, cbs_task on {TT, CBS}
ALLOW_SIGKILL_TIMPANI_N = True            # OPEN-3 (name fixed by C-3)
OPEN_4_ACCEPT_D18 = True                  # content superseded by C-1
OPEN_5_DEFAULT_LAYOUT = "L-T"
OPEN_6_R6_S_CONTROL = True                # R6-S is defined (not in SERIES)
OPEN_7_DOMINANT_SHARE = 0.7
OPEN_7_R6X_MAX_IRQ = 120
OPEN_7_R6X_MAX_FOREIGN_RUN_MS = 120.0
RUN_NAME_FORMAT = "{device}_{commit7}_{case}_{rep}"
CONSOLE_SUFFIX = ".console.txt"

HOME_TEXT = "$HOME"
WL_BOTH = "wl_both.yaml"
WL_TT = "wl_tt.yaml"
WL_L2ONLY = "wl_l2only.yaml"              # cbs_task alone, no TT task
OVERRUN_LONE = ("--overrun-ms", "10")     # fcw_consumer.cpp:157-160
OVERRUN_SHARE = ("--overrun-ms", "25")    # bundle B D2: > 20 ms TT period
OVERRUN = OVERRUN_LONE
ALL_DEVICES = frozenset({"a", "b1", "b2"})
X86_ONLY = frozenset({"a"})
SMOKE_WINDOW_S = 20                       # C-2
WINDOW_S = 120                            # design G
R3_WINDOW_S = 1800                        # design G
R5_WINDOW_S = 140                         # [T0+10, T0+150], deviation 13
R5_STOP_OFFSET_S = 60                     # design E
R12_REPS = 2
R6_REPS = 3
R5_REPS = 3
B_WINDOW_S = 60                           # bundle B D6
B_REPS = 1
E_WINDOW_S = 30
E_STOP_OFFSET_S = 25                      # S2 = window middle = T0+25 s
OLOST_WINDOW_S = 15                       # E-olost: from "Node connected"
# evttask options of the E cases (NOTES "case table"). The worker thread is
# named cbs_task, so r_data/wl_both.yaml stays unchanged.
EVT_BASE = ("--name", CBS_TASK, "--drain-ms", "5000")
EVT_NORM = EVT_BASE + ("--period-us", "25000", "--work-us", "500")
EVT_MISS = EVT_NORM + ("--slow-every", "10", "--slow-work-us", "8000")
EVT_BURST = EVT_BASE + ("--period-us", "40000", "--work-us", "500",
                        "--burst", "3", "--burst-gap-us", "1000")
EVT_FULL = EVT_BASE + ("--period-us", "40000", "--work-us", "10000",
                       "--burst", "12", "--burst-gap-us", "0")
# Series D (feature 013, stage 2). Every TT Job of D-late needs more CPU
# time than the 20 ms period and deadline of tt_task (r_data/wl_both.yaml):
# mock_radar_producer.cpp:255, the option adds CPU time to every TT Job. E-olost
# uses it too.
TT_OVERRUN = ("--tt-overrun-ms", "25")
D_WINDOW_S = 30                           # as series E; S2 = T0+25 s
D_REPS = 1
RUN_R6_0 = False                          # bundle B C7: R6-0 not in series
# Series S: B-share repeated on one source tree, every even rep traced.
S_REPS = 20
S_CASE = "B-share"
TRACED_REP_EVERY = 2
# The stall rule of series S (r_summary_s.py): two TT periods, the stall
# of the three-round run was 232-255 ms of TT wait.
STALL_MAX_PERIOD_MS = 40.0
STALL_MAX_TT_WAIT_MS = 100.0
STALL_MAX_DMISS_LINES = 0


@dataclass(frozen=True)
class SourceTree:
    """A source tree of the runner: its commit, the source and build
    directories under $HOME/t26s2, and whether its timpani-n CMake knows
    TIMPANI_SCX_ENQ_LAST (the dev tree, develop_1.0 before PR #87, does
    not)."""
    name: str
    commit: str
    src_rel: str
    build_rel: str
    has_enq_last: bool

    @property
    def commit7(self) -> str:
        return self.commit[:COMMIT7_LEN]


TREE_PR = "pr"
TREE_DEV = "dev"
DEFAULT_TREE = TREE_PR
SOURCE_TREES: Mapping[str, SourceTree] = types.MappingProxyType({
    TREE_PR: SourceTree(TREE_PR, CODE_COMMIT, "src", "build", True),
    TREE_DEV: SourceTree(TREE_DEV, DEV_COMMIT, "src-dev", "build-dev", False),
})


@dataclass(frozen=True)
class RunOptions:
    """What r_series.py tells one run beyond device, case and rep."""
    tree: str = DEFAULT_TREE
    series: Optional[str] = None


DEFAULT_OPTIONS = RunOptions()


@dataclass(frozen=True)
class Roots:
    proc: Path
    sys: Path
    shm: Path
    cgroup: Path

    @staticmethod
    def real() -> "Roots":
        return Roots.under(Path("/"))

    @staticmethod
    def under(base: Path) -> "Roots":
        return Roots(proc=base / "proc", sys=base / "sys",
                     shm=base / "dev" / "shm",
                     cgroup=base / "sys" / "fs" / "cgroup")


@dataclass(frozen=True)
class Device:
    device_id: str
    kernel_release: str
    isolated_cpus: FrozenSet[int]
    tt_cpu: int
    cbs_cpu: int
    extra_cpu: Optional[int]
    node_file: str
    old_prefix: str
    old_sets: Tuple[str, ...]


@dataclass(frozen=True)
class Build:
    name: str
    directory: str
    enq_last: str
    trace_event: str
    gpdata: bool


@dataclass(frozen=True)
class Layout:
    name: str
    unregistered: str
    moves: bool
    shared: bool = False      # tt_task and cbs_task share the TT CPU (L-1)


@dataclass(frozen=True)
class Case:
    name: str
    build: str
    layout: str
    workload: str
    consumer: bool
    consumer_args: Tuple[str, ...]
    producer_args: Tuple[str, ...]
    window_s: int
    reps: int
    stop_offset_s: Optional[int]
    devices: FrozenSet[str]
    pin_exact: bool = False   # each task on its own CPU, not on the pair
    sampler: bool = True      # start clock_sampler.py (P2 tool, not in B)
    app: str = APP_FCW        # consumer program: FCW consumer or evttask
    producer: bool = True     # start the TT producer (E-l2only: no)
    late_apps: bool = False   # start the applications after the table
    # SIGSTOP to the producer at S2, SIGCONT in the stop path (D-hang)
    freeze_producer: bool = False
    # Start the consumer outside the run cgroup, without an affinity call,
    # and move it in after the table (E-cpuset, r_case_cpuset.py).
    consumer_outside: bool = False
    # End timpani-o after the table, start the applications without it and
    # start a second one later (E-olost, r_case_olost.py).
    o_restart: bool = False


@dataclass(frozen=True)
class ConsumerThreads:
    """Thread set of a consumer program: (comm, count) pairs, the comm of
    the main thread and of the other unregistered thread (role rx), and
    the threads it may have in addition (helper, role log)."""
    threads: Tuple[Tuple[str, int], ...]
    main_comm: str
    rx_comm: str
    optional: Tuple[Tuple[str, int], ...] = ()


CONSUMER_SPECS: Mapping[str, ConsumerThreads] = types.MappingProxyType({
    APP_FCW: ConsumerThreads(CONSUMER_THREADS, CONSUMER_THREADS[0][0],
                             CONSUMER_THREADS[0][0], CONSUMER_OPTIONAL),
    APP_EVT: ConsumerThreads(EVT_THREADS, EVT_MAIN, EVT_POSTER)})
# Cases that send the recovery STOP of the CBS workload at S2: cbs_task is
# not judged on its mask and policy at S3 (r_place.py).
STOP_CASES = ("R5", "E-stop")


@dataclass(frozen=True)
class Limits:
    clock_first_sample_s: float = 5.0
    sink_ready_s: float = 10.0
    o_ready_s: float = 20.0
    app_ready_s: float = 10.0
    scx_first_sample_s: float = 10.0
    n_ready_s: float = 30.0
    mock_exit_s: float = 30.0
    table_ready_s: float = 20.0
    settle_s: float = 10.0
    s2_offset_s: float = 60.0
    poll_s: float = 0.2
    n_sigint_s: float = 60.0
    n_sigterm_s: float = 30.0
    kill_wait_s: float = 10.0
    detach_wait_s: float = 10.0
    app_sigint_s: float = 15.0
    app_sigterm_s: float = 10.0
    sigterm_s: float = 10.0
    tool_s: float = 120.0
    stats_tool_s: float = 300.0
    recovery_s: float = 30.0
    reader_join_s: float = 5.0
    # Series E: wait after evttask ended, before the slot is read and
    # timpani-n is stopped. The fault poller ticks every 100 ms
    # (evt_fault_poller.h:146 POLL_PERIOD_NS) and closes an MIT window at
    # the first tick T_s (18 ms) or more after it opened, so every report
    # is out after 2 ticks (200 ms); 1 s leaves room for a late tick.
    evt_flush_s: float = 1.0
    # B-late: the applications start this long after the table was
    # applied; the late binding (1 s scan of timpani-n) is awaited this
    # long after the last start. The 3 s judgement is in r_summary_b.py.
    late_app_delay_s: float = 5.0
    late_bind_wait_s: float = 10.0
    # E-cpuset: how long the task stays blocked after the table, five
    # scans of the 1 s late binding period of timpani-n.
    cpuset_hold_s: float = 5.0
    # E-olost. lost: timpani-n sees the closed connection at once. unsent:
    # three misses of each task (tt_task one per 40 ms, cbs_task one per
    # 250 ms) and the 100 ms tick of the fault poller. reconnect: its
    # derivation is in r_case_olost.py.
    olost_lost_wait_s: float = 10.0
    olost_unsent_wait_s: float = 20.0
    olost_hold_s: float = 5.0
    olost_reconnect_s: float = 150.0


@dataclass(frozen=True)
class Paths:
    home: Path
    base: Path
    src: Path
    tools_tree: Path
    tools_dir: Path
    data_dir: Path
    build: Path
    example: Path         # build/ex of the pr tree, shared by every tree
    trace: Path           # out/trace: gzip trace files of series S
    runs: Path
    r6_0: Path
    out: Path
    lock: Path
    series_lock: Path
    venv_py: Path
    venv_dir: Path
    old_logs: Path


@dataclass(frozen=True)
class RunnerConfig:
    devices: Mapping[str, Device]
    builds: Mapping[str, Build]
    layouts: Mapping[str, Layout]
    cases: Mapping[str, Case]
    limits: Limits


def _read_only(items: Tuple[object, ...], key: str) -> Mapping[str, object]:
    return types.MappingProxyType({getattr(item, key): item
                                   for item in items})


DEVICES: Mapping[str, Device] = _read_only((
    Device("a", "6.12.77-rt-timpani", frozenset(range(24, 32)), 31, 30, 29,
           "nodes_x86.yaml", "x86",
           ("x86-s9-tt", "x86-s9-both", OLD_BPFSTATS_SET)),
    Device("b1", "6.12.115-rt-timpani-rpi5", frozenset({2, 3}), 3, 2, None,
           "nodes_rpi.yaml", "b1", ("b1-s9-tt", "b1-s9-both")),
    Device("b2", "6.18.50-rt-timpani-rpi5", frozenset({2, 3}), 3, 2, None,
           "nodes_rpi.yaml", "b2", ("b2-s9-tt", "b2-s9-both")),
), "device_id")

BUILDS: Mapping[str, Build] = _read_only((
    Build("n-off-norm", "n-off-norm", "OFF", "OFF", False),
    Build("n-on-norm", "n-on-norm", "ON", "OFF", False),
    Build("n-off", "n-off", "OFF", "ON", True),
), "name")

LAYOUTS: Mapping[str, Layout] = _read_only((
    Layout("L-T", "cbs", True),
    Layout("L-C", "tt", True),
    Layout("L-X", "extra", True),
    Layout("L-S", "isolated", False),
    Layout("L-1", "extra", True, shared=True),
), "name")

# timpani-o node files with the one shared CPU (bundle B C3).
ONE_CPU_NODE_FILES: Mapping[str, str] = types.MappingProxyType({
    "a": "nodes_x86_one.yaml", "b1": "nodes_rpi_one.yaml",
    "b2": "nodes_rpi_one.yaml"})


def _case(name: str, build: str, layout: str, consumer_args: Tuple[str, ...],
          window_s: int, reps: int, workload: str = WL_BOTH,
          consumer: bool = True, stop_offset_s: Optional[int] = None,
          devices: FrozenSet[str] = ALL_DEVICES, pin_exact: bool = False,
          sampler: bool = True, app: str = APP_FCW,
          producer: bool = True, late_apps: bool = False,
          consumer_outside: bool = False,
          producer_args: Tuple[str, ...] = (),
          o_restart: bool = False,
          freeze_producer: bool = False) -> Case:
    return Case(name=name, build=build, layout=layout, workload=workload,
                consumer=consumer, consumer_args=consumer_args,
                producer_args=producer_args, window_s=window_s, reps=reps,
                stop_offset_s=stop_offset_s, devices=devices,
                pin_exact=pin_exact, sampler=sampler, app=app,
                producer=producer, late_apps=late_apps,
                consumer_outside=consumer_outside, o_restart=o_restart,
                freeze_producer=freeze_producer)


def _b_case(name: str, build: str, layout: str,
            consumer_args: Tuple[str, ...], window_s: int,
            late_apps: bool = False) -> Case:
    """A bundle B case: tasks pinned one CPU each, no clock sampler."""
    return _case(name, build, layout, consumer_args, window_s, B_REPS,
                 pin_exact=True, sampler=False, late_apps=late_apps)


B_CASES: Tuple[Case, ...] = (
    _b_case("B-smoke", "n-off-norm", "L-C", (), SMOKE_WINDOW_S),
    _b_case("B-share", "n-off-norm", "L-1", OVERRUN_SHARE, B_WINDOW_S),
    _b_case("B-norm-on", "n-on-norm", "L-C", (), B_WINDOW_S),
    _b_case("B-lone-on", "n-on-norm", "L-C", OVERRUN_LONE, B_WINDOW_S),
)


def _e_case(name: str, evt_args: Tuple[str, ...],
            stop_offset_s: Optional[int] = None, workload: str = WL_BOTH,
            producer: bool = True, layout: str = "L-C",
            consumer_outside: bool = False, window_s: int = E_WINDOW_S,
            producer_args: Tuple[str, ...] = (),
            o_restart: bool = False) -> Case:
    """An E case: build and layout of B-lone-on (ON build, cbs_task alone
    on its CPU), evttask in place of the FCW consumer."""
    return _case(name, "n-on-norm", layout, evt_args, window_s, B_REPS,
                 workload=workload, stop_offset_s=stop_offset_s,
                 pin_exact=True, sampler=False, app=APP_EVT,
                 producer=producer, consumer_outside=consumer_outside,
                 producer_args=producer_args, o_restart=o_restart)


E_CASES: Tuple[Case, ...] = (
    _e_case("E-norm", EVT_NORM),
    _e_case("E-miss", EVT_MISS),
    _e_case("E-burst", EVT_BURST),
    _e_case("E-full", EVT_FULL),
    _e_case("E-stop", EVT_NORM, stop_offset_s=E_STOP_OFFSET_S),
)

# Cases of the P1 order, run one by one with r_case.py (not in the run
# order of their series, so series B and E stay as they were on the old
# trees): B-late, the normal ON case with the applications started after
# the table (late binding of the P1 tree); E-l2only, E-norm with the
# event-driven task alone (no TT task, no producer).
# After the first P1 run (verdict 3.1, 3.4): E-l2only runs on layout L-1,
# whose node file has one CPU, so timpani-o can only place cbs_task on the
# CPU the runner pins it to; B-late-t is B-late on layout L-T (the other
# threads of the applications on the CPU of cbs_task, not of tt_task).
# For the allowed-CPU check of timpani-n (FR-N-033, AC-008-19): E-cpuset is
# E-norm with evttask outside the isolated cpuset when the table comes; the
# runner moves it in cpuset_hold_s after the table (r_case_cpuset.py).
# For the DMISS report that could not be sent (PR #121): E-olost ends
# timpani-o after the table, lets both tasks miss their deadlines without
# it, and starts a second timpani-o (r_case_olost.py). Layout L-T as in
# B-late-t: evttask starts on the CPU of cbs_task, so the late binding
# finds cbs_task where it may run and writes no "not bound" line.
LATE_CASE = "B-late"
LATE_T_CASE = "B-late-t"
LATE_CASES = (LATE_CASE, LATE_T_CASE)
L2ONLY_CASE = "E-l2only"
L2ONLY_LAYOUT = "L-1"
CPUSET_CASE = "E-cpuset"
OLOST_CASE = "E-olost"
LATE_T_LAYOUT = "L-T"
# The P1 cases whose summary row judges the CPU of the CBS registration
# against the runner's pin (r_summary_p1.check_cbs_cpu_is_table_cpu).
TABLE_CPU_CASES = (L2ONLY_CASE, LATE_T_CASE, OLOST_CASE)
P1_CASES: Tuple[Case, ...] = (
    _b_case(LATE_CASE, "n-on-norm", "L-C", (), B_WINDOW_S, late_apps=True),
    _e_case(L2ONLY_CASE, EVT_NORM, workload=WL_L2ONLY, producer=False,
            layout=L2ONLY_LAYOUT),
    _b_case(LATE_T_CASE, "n-on-norm", LATE_T_LAYOUT, (), B_WINDOW_S,
            late_apps=True),
    _e_case(CPUSET_CASE, EVT_NORM, consumer_outside=True),
    _e_case(OLOST_CASE, EVT_MISS, layout=LATE_T_LAYOUT,
            window_s=OLOST_WINDOW_S, producer_args=TT_OVERRUN, o_restart=True),
)


def _d_case(name: str, producer_args: Tuple[str, ...] = (),
            freeze_producer: bool = False) -> Case:
    """A D case: the default build and the layout of B-smoke, the FCW
    consumer without options; only the TT producer is disturbed."""
    return _case(name, "n-off-norm", "L-C", (), D_WINDOW_S, D_REPS,
                 pin_exact=True, sampler=False, producer_args=producer_args,
                 freeze_producer=freeze_producer)


# D-late: no TT Job ends in time. D-hang: from S2 on no TT Job ends.
D_LATE_CASE = "D-late"
D_HANG_CASE = "D-hang"
D_CASES: Tuple[Case, ...] = (
    _d_case(D_LATE_CASE, producer_args=TT_OVERRUN),
    _d_case(D_HANG_CASE, freeze_producer=True),
)


def make_cases(r6_s_control: bool) -> Mapping[str, Case]:
    """The cases of runner.md 2.6; R6-S only with the OPEN-6 control run."""
    default = OPEN_5_DEFAULT_LAYOUT
    cases = (
        _case("R-smoke", "n-off-norm", default, (), SMOKE_WINDOW_S, 1),
        _case("R1-a", "n-off-norm", default, (), WINDOW_S, R12_REPS),
        _case("R1-b", "n-off-norm", default, OVERRUN, WINDOW_S, R12_REPS),
        _case("R2-a", "n-off-norm", "L-C", OVERRUN, WINDOW_S, R12_REPS),
        _case("R2-b", "n-on-norm", "L-C", OVERRUN, WINDOW_S, R12_REPS),
        _case("R3", "n-on-norm", "L-C", OVERRUN, R3_WINDOW_S, 1),
        _case("R5", "n-off-norm", default, OVERRUN, R5_WINDOW_S, R5_REPS,
              stop_offset_s=R5_STOP_OFFSET_S),
        _case("R6-T", "n-off", default, (), WINDOW_S, R6_REPS,
              workload=WL_TT, consumer=False),
        _case("R6-D", "n-off", default, (), WINDOW_S, R6_REPS),
        _case("R6-A", "n-off", "L-C", (), WINDOW_S, R6_REPS),
        _case("R6-X", "n-off", "L-X", (), WINDOW_S, R6_REPS,
              devices=X86_ONLY),
    )
    if r6_s_control:
        cases += (_case("R6-S", "n-off", "L-S", (), WINDOW_S, R6_REPS),)
    return _read_only(cases + B_CASES + E_CASES + P1_CASES + D_CASES,
                      "name")


def make_config(r6_s_control: bool = OPEN_6_R6_S_CONTROL,
                limits: Limits = Limits()) -> RunnerConfig:
    return RunnerConfig(devices=DEVICES, builds=BUILDS, layouts=LAYOUTS,
                        cases=make_cases(r6_s_control), limits=limits)


DEFAULT_CONFIG: RunnerConfig = make_config()

# Order of the series (bundle B section 1). Runs whose case is not in the
# config or not allowed on the device are left out. The R cases are not in
# the series any more.
def _series_of(cases: Tuple[Case, ...]) -> Tuple[Tuple[str, int], ...]:
    return tuple((case.name, rep) for case in cases
                 for rep in range(1, case.reps + 1))


SERIES_B = "B"
SERIES_E = "E"
SERIES_S = "S"
SERIES_D = "D"
SERIES: Tuple[Tuple[str, int], ...] = _series_of(B_CASES)
# The series that start with a smoke case (r_series.SMOKE_CASES).
SERIES_BY_NAME: Mapping[str, Tuple[Tuple[str, int], ...]] = \
    types.MappingProxyType({SERIES_B: SERIES, SERIES_E: _series_of(E_CASES)})
SERIES_S_RUNS: Tuple[Tuple[str, int], ...] = tuple(
    (S_CASE, rep) for rep in range(1, S_REPS + 1))
SERIES_D_RUNS: Tuple[Tuple[str, int], ...] = _series_of(D_CASES)
# Every series the runner can run: series S and D have no smoke case.
ALL_SERIES: Mapping[str, Tuple[Tuple[str, int], ...]] = \
    types.MappingProxyType({**SERIES_BY_NAME, SERIES_S: SERIES_S_RUNS,
                            SERIES_D: SERIES_D_RUNS})


def paths_for(home: Path, tree: str = DEFAULT_TREE) -> Paths:
    """The paths of a tree: only src and build depend on it."""
    base = home / BASE_DIR_NAME
    tools_dir = base / "tools" / "scripts" / "target-verify"
    source = SOURCE_TREES[tree]
    shared_build = base / SOURCE_TREES[DEFAULT_TREE].build_rel
    return Paths(home=home, base=base, src=base / source.src_rel,
                 tools_tree=base / "tools", tools_dir=tools_dir,
                 data_dir=tools_dir / "r_data", build=base / source.build_rel,
                 example=shared_build / BUILD_EX,
                 trace=base / "out" / "trace",
                 runs=base / "out" / "r", r6_0=base / "out" / "r6_0",
                 out=base / "out", lock=base / "r.lock",
                 series_lock=base / "series.lock",
                 venv_py=home / VENV_PY_REL, venv_dir=home / VENV_REL,
                 old_logs=home / OLD_LOGS_REL)


def run_name(device_id: str, case_name: str, rep: int,
             tree: str = DEFAULT_TREE) -> str:
    return RUN_NAME_FORMAT.format(device=device_id,
                                  commit7=SOURCE_TREES[tree].commit7,
                                  case=case_name, rep=rep)


def show_path(path: Path, home: Path) -> str:
    """The path with the home directory printed as $HOME (C-4)."""
    try:
        relative = path.relative_to(home)
    except ValueError:
        return str(path)
    if relative == Path("."):
        return HOME_TEXT
    return f"{HOME_TEXT}/{relative}"


def _tree_error(series: Optional[str], tree: str) -> Optional[str]:
    if tree not in SOURCE_TREES:
        return f"unknown tree {tree}"
    if tree != DEFAULT_TREE and series != SERIES_S:
        return f"tree {tree} is only for series {SERIES_S}"
    return None


def usage_error(config: RunnerConfig, device_id: str, case_name: str,
                rep: int, series: Optional[str] = None,
                tree: str = DEFAULT_TREE) -> Optional[str]:
    """None if the run may be asked for. A run of series S (B-share only)
    may have rep 1..S_REPS; any other run keeps 1..case.reps."""
    if device_id not in config.devices:
        return f"unknown device {device_id}"
    case = config.cases.get(case_name)
    if case is None:
        return f"unknown case {case_name}"
    if device_id not in case.devices:
        return f"case {case_name} is not run on device {device_id}"
    tree_error = _tree_error(series, tree)
    if tree_error is not None:
        return tree_error
    if series == SERIES_S:
        if case_name != S_CASE:
            return f"case {case_name} is not in series {SERIES_S}"
        if not 1 <= rep <= S_REPS:
            return (f"rep must be 1..{S_REPS} for case {case_name} "
                    f"in series {SERIES_S}")
        return None
    if not 1 <= rep <= case.reps:
        return f"rep must be 1..{case.reps} for case {case_name}"
    return None


def series_for(config: RunnerConfig, device_id: str,
               series: str = SERIES_B) -> Tuple[Tuple[str, int], ...]:
    return tuple((case, rep) for case, rep in ALL_SERIES[series]
                 if usage_error(config, device_id, case, rep, series) is None)


def is_traced(series: Optional[str], rep: int) -> bool:
    """Every even rep of series S records a scheduler trace."""
    return series == SERIES_S and rep % TRACED_REP_EVERY == 0


# The series whose summary lists a run of a P1 case.
P1_CASE_SERIES: Mapping[str, str] = types.MappingProxyType({
    LATE_CASE: SERIES_B, LATE_T_CASE: SERIES_B, L2ONLY_CASE: SERIES_E,
    CPUSET_CASE: SERIES_E, OLOST_CASE: SERIES_E})


def series_of_case(case_name: str) -> Optional[str]:
    """The name of the series that runs the case (or, for a P1 case, lists
    it in its summary), None for an R case."""
    if case_name in P1_CASE_SERIES:
        return P1_CASE_SERIES[case_name]
    if any(case_name == case for case, _ in SERIES_D_RUNS):
        return SERIES_D
    return next((name for name, runs in SERIES_BY_NAME.items()
                 if any(case == case_name for case, _ in runs)), None)


# The workload ids that mock_pullpiri sends from each workload file.
WORKLOAD_IDS: Mapping[str, Tuple[str, ...]] = types.MappingProxyType({
    WL_BOTH: (TT_WORKLOAD_ID, CBS_WORKLOAD_ID), WL_TT: (TT_WORKLOAD_ID,),
    WL_L2ONLY: (CBS_WORKLOAD_ID,)})


def case_device(device: Device, layout: Layout) -> Device:
    """The device as a case sees it: for a shared layout (L-1) cbs_task
    shares the TT CPU, the old CBS CPU takes the unregistered threads and
    timpani-o gets the one-CPU node file; otherwise the device itself."""
    if not layout.shared:
        return device
    return dataclasses.replace(
        device, cbs_cpu=device.tt_cpu, extra_cpu=device.cbs_cpu,
        node_file=ONE_CPU_NODE_FILES[device.device_id])


def task_cpus(device: Device) -> FrozenSet[int]:
    return frozenset({device.tt_cpu, device.cbs_cpu})


def ordered_task_cpus(device: Device) -> Tuple[int, ...]:
    """TT CPU first, then the CBS CPU if it is another one."""
    return tuple(dict.fromkeys((device.tt_cpu, device.cbs_cpu)))


def node_cpu_text(device: Device) -> str:
    """The CPU list as timpani-o logs it (node_config.cpp:53), TT first,
    each CPU once."""
    return "[" + ", ".join(map(str, ordered_task_cpus(device))) + "]"
