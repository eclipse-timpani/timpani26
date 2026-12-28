# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/r_place.py and its helpers
(r_place_cpus.py, r_place_types.py, r_place_proc.py, r_place_report.py,
r_place_exec.py).

/proc is a tree under tmp_path in the Linux formats of proc(5) (task/<tid>/
comm, stat, status, schedstat, sched); sched_setaffinity is a recording
function. The exec test with a real affinity call needs Linux.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import dataclasses
import errno
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TV_DIR = os.path.join(SCRIPTS_DIR, "target-verify")
sys.path.insert(0, TV_DIR)

import o_log_stats  # noqa: E402  (path set above)
import r_config  # noqa: E402
import r_place  # noqa: E402
import r_place_proc  # noqa: E402
import r_place_report  # noqa: E402

PLACE_EXEC = os.path.join(TV_DIR, "r_place_exec.py")
DEVICE_A = r_config.DEFAULT_CONFIG.devices["a"]
DEVICE_B1 = r_config.DEFAULT_CONFIG.devices["b1"]
LAYOUTS = r_config.DEFAULT_CONFIG.layouts
CASES = r_config.DEFAULT_CONFIG.cases
STAT_FIELDS_AFTER_COMM = 50      # fields 3..52 of a 6.x stat line
PRODUCER_PID = 4100
CONSUMER_PID = 4200
N_PID = 4300
PAIR_A = "30-31"
ISOLATED_A = "24-31"
POLICY_EXT = 7


def make_thread(proc, pid, tid, comm, allowed=PAIR_A, policy=0,
                rt_priority=0, processor=30, nvcsw=10, nivcsw=1,
                schedstat=(1500000, 20000, 130), nr_migrations=3,
                cpu_ticks=(0, 0)):
    """One /proc/<pid>/task/<tid> directory in the Linux formats."""
    task = Path(proc) / str(pid) / "task" / str(tid)
    task.mkdir(parents=True, exist_ok=True)
    (task / "comm").write_text(comm + "\n")
    fields = ["0"] * STAT_FIELDS_AFTER_COMM
    fields[0] = "S"
    fields[11:13] = map(str, cpu_ticks)
    fields[36:39] = map(str, (processor, rt_priority, policy))
    (task / "stat").write_text(f"{tid} ({comm}) " + " ".join(fields) + "\n")
    (task / "status").write_text(
        f"Name:\t{comm}\nState:\tS (sleeping)\nTgid:\t{pid}\nPid:\t{tid}\n"
        f"Cpus_allowed:\tc0000000\nCpus_allowed_list:\t{allowed}\n"
        f"voluntary_ctxt_switches:\t{nvcsw}\n"
        f"nonvoluntary_ctxt_switches:\t{nivcsw}\n")
    if schedstat is not None:
        (task / "schedstat").write_text(" ".join(map(str, schedstat)) + "\n")
    if nr_migrations is not None:
        (task / "sched").write_text(
            f"{comm} ({tid}, #threads: 1)\n{'-' * 61}\n"
            f"se.exec_start{' ' * 32}:     12.000000\n"
            f"se.nr_migrations{' ' * 29}:{' ' * 20}{nr_migrations}\n")
    return task


def make_lt_world(proc, policy=POLICY_EXT, unregistered="30",
                  with_consumer=True, n_allowed="0-23"):
    """Producer, consumer and timpani-n placed as layout L-T on device a."""
    make_thread(proc, PRODUCER_PID, PRODUCER_PID, "mock_radar_prod",
                allowed=unregistered)
    make_thread(proc, PRODUCER_PID, PRODUCER_PID + 2, "tt_task",
                policy=policy, processor=31)
    ours = {"producer_main": (PRODUCER_PID, PRODUCER_PID),
            "tt_task": (PRODUCER_PID, PRODUCER_PID + 2)}
    if with_consumer:
        make_thread(proc, CONSUMER_PID, CONSUMER_PID, "fcw_consumer",
                    allowed=unregistered)
        make_thread(proc, CONSUMER_PID, CONSUMER_PID + 1, "fcw_consumer",
                    allowed=unregistered)
        make_thread(proc, CONSUMER_PID, CONSUMER_PID + 2, "cbs_task",
                    policy=policy)
        ours.update({"consumer_main": (CONSUMER_PID, CONSUMER_PID),
                     "consumer_rx": (CONSUMER_PID, CONSUMER_PID + 1),
                     "cbs_task": (CONSUMER_PID, CONSUMER_PID + 2)})
    for k in range(3):
        make_thread(proc, N_PID, N_PID + k, "timpani-n", allowed=n_allowed,
                    processor=1)
    return ours


def snapshot(proc, ours, label="S1", n_pid=N_PID):
    return r_place.take_snapshot(proc, label, 1796347700.123, ours, n_pid,
                                 r_config.task_cpus(DEVICE_A))


def check(snap, case="R1-a", layout="L-T", device=DEVICE_A):
    case_obj = CASES[case]
    return r_place.check_snapshot(snap, device, LAYOUTS[layout], case_obj,
                                  True, case_obj.consumer)


def sample(role, tid, run_ns=None, nr_migrations=None, last_cpu=None):
    return r_place.ThreadSample(
        role=role, pid=tid, tid=tid, comm=role, policy=POLICY_EXT,
        rt_priority=0, allowed=frozenset({30, 31}), last_cpu=last_cpu,
        nr_migrations=nr_migrations, nvcsw=1, nivcsw=0, run_ns=run_ns,
        wait_ns=None, slices=None)


def snap_of(label, threads):
    return r_place.Snapshot(label=label, at_unix=1.0, threads=tuple(threads),
                            vanished=0)


def keys_of(snapshots, checks=(), device=DEVICE_A):
    reg = r_place_report.Registrations(None, None, None, 0, 0, None, None)
    pairs = r_place.placement_keys(checks, snapshots, reg, False, device)
    return dict(pairs)


# ----------------------------------------------------------- CPU lists

def test_parse_cpu_list_reads_ranges_and_singles():
    assert r_place.parse_cpu_list("24-31") == frozenset(range(24, 32))
    assert r_place.parse_cpu_list("2,3") == frozenset({2, 3})
    assert r_place.parse_cpu_list("0-1,4\n") == frozenset({0, 1, 4})


def test_parse_cpu_list_returns_empty_set_for_empty_text():
    assert r_place.parse_cpu_list("") == r_place.parse_cpu_list(" \n") == set()


@pytest.mark.parametrize("text", ["a", "3-1", "1,,2", "-", "1-", "0x3"])
def test_parse_cpu_list_raises_on_garbage(text):
    with pytest.raises(ValueError):
        r_place.parse_cpu_list(text)


def test_format_cpu_list_uses_kernel_ranges():
    assert r_place.format_cpu_list({30, 31}) == "30-31"
    assert r_place.format_cpu_list({29}) == "29"
    assert r_place.format_cpu_list(set()) == "-"
    assert r_place.format_cpu_list(range(24, 32)) == "24-31"
    assert r_place.format_cpu_list({0, 1, 4, 6, 7}) == "0-1,4,6-7"


def test_join_and_pin_writes_pid_before_setting_affinity(tmp_path):
    calls = []
    procs = tmp_path / "cgroup.procs"

    r_place.join_and_pin(
        procs, frozenset({30}), 777,
        write_text=lambda path, text: calls.append(("write", path, text)),
        setaffinity=lambda pid, cpus: calls.append(("affinity", pid, cpus)))

    assert calls == [("write", procs, "777\n"),
                     ("affinity", 777, frozenset({30}))]


def test_join_and_pin_raises_when_procs_write_fails(tmp_path):
    def failing_write(path, text):
        raise PermissionError(errno.EACCES, "Permission denied")

    with pytest.raises(OSError):
        r_place.join_and_pin(tmp_path / "cgroup.procs", frozenset({30}), 1,
                             write_text=failing_write,
                             setaffinity=lambda *a: pytest.fail("pinned"))


@pytest.mark.skipif(not hasattr(os, "sched_setaffinity"),
                    reason="needs os.sched_setaffinity (Linux)")
def test_place_exec_writes_pid_and_execs_program(tmp_path):
    procs = tmp_path / "cgroup.procs"
    procs.write_text("")
    own = r_place.format_cpu_list(os.sched_getaffinity(0))

    done = subprocess.run(
        [sys.executable, PLACE_EXEC, "--procs", str(procs), "--cpus", own,
         "--", sys.executable, "-c", "import os; print(os.getpid())"],
        capture_output=True, text=True, timeout=30)

    assert done.returncode == 0, done.stderr
    assert procs.read_text() == done.stdout


def test_place_exec_exits_2_on_usage_error(tmp_path):
    for argv in ([], ["--procs", "x", "--cpus", "1"],
                 ["--procs", "x", "--cpus", "zz", "--", "true"]):
        done = subprocess.run([sys.executable, PLACE_EXEC, *argv],
                              capture_output=True, text=True, timeout=30)
        assert done.returncode == 2, argv


def test_place_exec_exits_126_when_procs_cannot_be_written(tmp_path):
    missing = tmp_path / "no-such-cgroup" / "cgroup.procs"

    done = subprocess.run(
        [sys.executable, PLACE_EXEC, "--procs", str(missing), "--cpus", "0",
         "--", sys.executable, "-c", "print('ran')"],
        capture_output=True, text=True, timeout=30)

    assert done.returncode == 126
    assert done.stdout == ""
    assert done.stderr.startswith("r_place_exec: error: ")


# ------------------------------------------------------- procfs reading

def test_read_stat_fields_handles_comm_with_spaces_and_parentheses(tmp_path):
    task = make_thread(tmp_path, 9, 9, "a) (b c", processor=5,
                       rt_priority=99, policy=1)

    fields = r_place_proc.read_stat_fields(task)

    assert (fields.last_cpu, fields.rt_priority, fields.policy) == (5, 99, 1)


def test_read_stat_fields_returns_processor_rt_priority_and_policy(tmp_path):
    task = make_thread(tmp_path, 9, 10, "tt_task", processor=31,
                       rt_priority=0, policy=7, cpu_ticks=(12, 34))

    fields = r_place_proc.read_stat_fields(task)

    assert fields == r_place_proc.StatFields(
        last_cpu=31, rt_priority=0, policy=7, utime_ticks=12, stime_ticks=34)
    assert r_place_proc.read_stat_fields(tmp_path / "gone") is None


def test_read_status_fields_returns_allowed_list_and_context_switches(
        tmp_path):
    task = make_thread(tmp_path, 9, 9, "x", allowed="24-31", nvcsw=120,
                       nivcsw=2)

    fields = r_place_proc.read_status_fields(task)

    assert fields == r_place_proc.StatusFields(
        allowed=frozenset(range(24, 32)), nvcsw=120, nivcsw=2)


def test_read_schedstat_returns_none_when_file_is_missing(tmp_path):
    task = make_thread(tmp_path, 9, 9, "x", schedstat=None)
    other = make_thread(tmp_path, 9, 11, "y", schedstat=(5, 6, 7))

    assert r_place_proc.read_schedstat(task) is None
    assert r_place_proc.read_schedstat(other) == (5, 6, 7)


def test_read_nr_migrations_reads_se_nr_migrations_line(tmp_path):
    task = make_thread(tmp_path, 9, 9, "x", nr_migrations=42)

    assert r_place_proc.read_nr_migrations(task) == 42


def test_read_nr_migrations_returns_none_without_sched_file(tmp_path):
    task = make_thread(tmp_path, 9, 9, "x", nr_migrations=None)

    assert r_place_proc.read_nr_migrations(task) is None


def test_threads_of_lists_comms_sorted_by_tid(tmp_path):
    make_thread(tmp_path, 50, 52, "cbs_task")
    make_thread(tmp_path, 50, 50, "fcw_consumer")
    make_thread(tmp_path, 50, 51, "fcw_consumer")

    threads = r_place.threads_of(tmp_path, 50)

    assert threads == (r_place.ThreadId(50, "fcw_consumer"),
                       r_place.ThreadId(51, "fcw_consumer"),
                       r_place.ThreadId(52, "cbs_task"))
    (tmp_path / "net").mkdir()
    make_thread(tmp_path, 3, 3, "b")
    assert r_place_proc.list_pids(tmp_path) == (3, 50)


def test_threads_of_returns_empty_for_missing_pid(tmp_path):
    assert r_place.threads_of(tmp_path, 50) == ()


def test_thread_set_matches_requires_exact_multiset():
    one = [r_place.ThreadId(1, "fcw_consumer"),
           r_place.ThreadId(2, "cbs_task")]
    two = one + [r_place.ThreadId(3, "fcw_consumer")]
    extra = two + [r_place.ThreadId(4, "vsomeip")]

    assert not r_place.thread_set_matches(one, r_config.CONSUMER_THREADS)
    assert r_place.thread_set_matches(two, r_config.CONSUMER_THREADS)
    assert not r_place.thread_set_matches(extra, r_config.CONSUMER_THREADS)


def test_consumer_roles_finds_main_rx_and_cbs_task():
    threads = [r_place.ThreadId(50, "fcw_consumer"),
               r_place.ThreadId(51, "cbs_task"),
               r_place.ThreadId(52, "fcw_consumer")]

    roles = r_place.consumer_roles(50, threads)

    assert dict(roles) == {"consumer_main": 50, "consumer_rx": 52,
                           "cbs_task": 51}


def test_consumer_roles_raises_when_set_differs():
    threads = [r_place.ThreadId(50, "fcw_consumer"),
               r_place.ThreadId(51, "cbs_task")]

    with pytest.raises(ValueError):
        r_place.consumer_roles(50, threads)


def test_producer_roles_finds_main_and_tt_task():
    threads = [r_place.ThreadId(40, "mock_radar_prod"),
               r_place.ThreadId(42, "tt_task")]

    roles = r_place.producer_roles(40, threads)

    assert dict(roles) == {"producer_main": 40, "tt_task": 42}
    with pytest.raises(ValueError):
        r_place.producer_roles(40, threads[:1])


# ------------------------------------------------------------- moves

def recording_affinity(calls, fail_tid=None):
    def setaffinity(tid, cpus):
        if tid == fail_tid:
            raise ProcessLookupError(errno.ESRCH, "No such process")
        calls.append((tid, cpus))
    return setaffinity


ROLES_ALL = {"producer_main": 40, "tt_task": 42, "consumer_main": 50,
             "consumer_rx": 52, "cbs_task": 51}


def test_move_tasks_moves_only_tt_and_cbs_to_the_pair():
    calls = []

    results = r_place.move_tasks(ROLES_ALL, DEVICE_A, LAYOUTS["L-T"], True,
                                 recording_affinity(calls))

    pair = frozenset({30, 31})
    assert calls == [(42, pair), (51, pair)]
    assert results == (r_place.MoveResult("tt_task", 42, pair, None),
                       r_place.MoveResult("cbs_task", 51, pair, None))
    tt_only = r_place.move_tasks({"tt_task": 42}, DEVICE_A, LAYOUTS["L-T"],
                                 True, recording_affinity([]))
    assert [r.role for r in tt_only] == ["tt_task"]


def test_move_tasks_uses_single_cpus_when_open2_is_false():
    calls = []

    r_place.move_tasks(ROLES_ALL, DEVICE_B1, LAYOUTS["L-C"], False,
                       recording_affinity(calls))

    assert calls == [(42, frozenset({3})), (51, frozenset({2}))]


def test_move_tasks_does_nothing_in_layout_ls():
    calls = []

    results = r_place.move_tasks(ROLES_ALL, DEVICE_A, LAYOUTS["L-S"], True,
                                 recording_affinity(calls))

    assert results == () and calls == []


def test_move_tasks_reports_oserror_per_thread():
    calls = []

    results = r_place.move_tasks(ROLES_ALL, DEVICE_A, LAYOUTS["L-T"], True,
                                 recording_affinity(calls, fail_tid=42))

    assert results[0].error == "No such process"
    assert results[1].error is None
    assert calls == [(51, frozenset({30, 31}))]


# --------------------------------------------------------- snapshots

def test_take_snapshot_includes_foreign_threads_on_task_cpus_only(tmp_path):
    ours = make_lt_world(tmp_path)
    make_thread(tmp_path, 171, 171, "migration/31", allowed="31",
                policy=1, rt_priority=99)
    make_thread(tmp_path, 200, 200, "sshd", allowed="0-23")
    make_thread(tmp_path, 210, 210, "idle_inject/24", allowed="24")

    snap = snapshot(tmp_path, ours)

    foreign = [t for t in snap.threads if t.role == "foreign"]
    assert [(t.tid, t.comm) for t in foreign] == [(171, "migration/31")]
    assert foreign[0].policy == 1 and foreign[0].rt_priority == 99


def test_take_snapshot_includes_all_timpani_n_threads(tmp_path):
    ours = make_lt_world(tmp_path)

    snap = snapshot(tmp_path, ours)

    n_threads = [t for t in snap.threads if t.role == "timpani_n"]
    assert [t.tid for t in n_threads] == [N_PID, N_PID + 1, N_PID + 2]
    assert all(t.pid == N_PID for t in n_threads)
    # The world has no helper thread (old tree): the five roles it has
    assert [t.role for t in snap.threads][:5] == list(r_place.ROLES[:5])
    assert snap.label == "S1" and snap.at_unix == 1796347700.123


def test_take_snapshot_counts_vanished_threads(tmp_path):
    ours = make_lt_world(tmp_path)
    gone = tmp_path / str(PRODUCER_PID) / "task" / str(PRODUCER_PID + 2)
    for name in ("comm", "stat", "status", "schedstat", "sched"):
        (gone / name).unlink()

    snap = snapshot(tmp_path, ours)

    assert snap.vanished == 1
    assert "tt_task" not in [t.role for t in snap.threads]


def test_take_snapshot_reads_zero_schedstat_as_not_measured(tmp_path):
    ours = make_lt_world(tmp_path)
    make_thread(tmp_path, PRODUCER_PID, PRODUCER_PID + 2, "tt_task",
                policy=POLICY_EXT, schedstat=(0, 0, 0), nvcsw=5)

    snap = snapshot(tmp_path, ours)

    tt = [t for t in snap.threads if t.role == "tt_task"][0]
    assert (tt.run_ns, tt.wait_ns, tt.slices) == (None, None, None)


# --------------------------------------------------- expected and checks

ROLE_KINDS = (("tt_task", "task"), ("producer_main", "unregistered"))
EXPECTED = {
    ("a", "L-T", "task"): {30, 31}, ("a", "L-T", "unregistered"): {30},
    ("a", "L-C", "task"): {30, 31}, ("a", "L-C", "unregistered"): {31},
    ("a", "L-X", "task"): {30, 31}, ("a", "L-X", "unregistered"): {29},
    ("a", "L-S", "task"): set(range(24, 32)),
    ("a", "L-S", "unregistered"): set(range(24, 32)),
    ("b1", "L-T", "task"): {2, 3}, ("b1", "L-T", "unregistered"): {2},
    ("b1", "L-C", "task"): {2, 3}, ("b1", "L-C", "unregistered"): {3},
    ("b1", "L-S", "task"): {2, 3}, ("b1", "L-S", "unregistered"): {2, 3},
}


@pytest.mark.parametrize("device", [DEVICE_A, DEVICE_B1],
                         ids=["a", "b1"])
@pytest.mark.parametrize("layout", ["L-T", "L-C", "L-X", "L-S"])
@pytest.mark.parametrize("role,kind", ROLE_KINDS)
def test_expected_allowed_per_layout(device, layout, role, kind):
    key = (device.device_id, layout, kind)
    if key not in EXPECTED:
        with pytest.raises(ValueError):
            r_place.expected_allowed(device, LAYOUTS[layout], "R6-X", "S1",
                                     role, True)
        return

    allowed = r_place.expected_allowed(device, LAYOUTS[layout], "R1-a",
                                       "S1", role, True)

    assert allowed == frozenset(EXPECTED[key])


def test_expected_allowed_gives_isolated_set_for_cbs_task_in_r5_s3():
    lt = LAYOUTS["L-T"]

    assert r_place.expected_allowed(DEVICE_A, lt, "R5", "S3", "cbs_task",
                                    True) == frozenset(range(24, 32))
    assert r_place.expected_allowed(DEVICE_B1, lt, "R5", "S3", "cbs_task",
                                    True) == frozenset({2, 3})
    assert r_place.expected_allowed(DEVICE_A, lt, "R5", "S2", "cbs_task",
                                    True) == frozenset({30, 31})
    assert r_place.expected_allowed(DEVICE_A, lt, "R5", "S3", "tt_task",
                                    True) == frozenset({30, 31})


def test_check_snapshot_passes_for_correct_lt_placement(tmp_path):
    ours = make_lt_world(tmp_path)

    result = check(snapshot(tmp_path, ours))

    assert result == r_place.SnapshotCheck("S1", True, ())


def test_check_snapshot_fails_when_unregistered_thread_is_on_tt_cpu(
        tmp_path):
    ours = make_lt_world(tmp_path)
    make_thread(tmp_path, CONSUMER_PID, CONSUMER_PID + 1, "fcw_consumer",
                allowed="31")

    result = check(snapshot(tmp_path, ours))

    assert not result.ok
    assert result.failures == ("consumer_rx allowed=31 expected=30",)


def test_check_snapshot_fails_when_task_policy_is_not_7_from_s1(tmp_path):
    ours = make_lt_world(tmp_path, policy=0)

    result = check(snapshot(tmp_path, ours, label="S2"))

    assert result.failures == ("tt_task policy=0 expected=7",
                               "cbs_task policy=0 expected=7")


def test_check_snapshot_ignores_policy_at_s0(tmp_path):
    ours = make_lt_world(tmp_path, policy=0)

    result = check(snapshot(tmp_path, ours, label="S0", n_pid=None))

    assert result.ok


def test_check_snapshot_ignores_cbs_task_policy_in_r5_s3(tmp_path):
    ours = make_lt_world(tmp_path)
    make_thread(tmp_path, CONSUMER_PID, CONSUMER_PID + 2, "cbs_task",
                policy=0, allowed=ISOLATED_A)

    result = check(snapshot(tmp_path, ours, label="S3"), case="R5")

    assert result.ok, result.failures


def test_check_snapshot_fails_when_timpani_n_thread_may_run_on_isolated_cpu(
        tmp_path):
    ours = make_lt_world(tmp_path, n_allowed="0-31")

    result = check(snapshot(tmp_path, ours))

    assert not result.ok
    assert result.failures[0] == (
        f"timpani_n tid={N_PID} allowed=0-31 touches isolated")
    assert len(result.failures) == 3


def test_check_snapshot_fails_when_timpani_n_is_missing_from_s1(tmp_path):
    ours = make_lt_world(tmp_path)

    snap = snapshot(tmp_path, ours, n_pid=None)
    result = check(snap)

    assert result.failures == ("timpani_n missing",)
    assert not [t for t in snap.threads if t.role == "timpani_n"]


def test_check_snapshot_fails_when_a_role_is_missing(tmp_path):
    ours = make_lt_world(tmp_path)
    reduced = {k: v for k, v in ours.items() if k != "consumer_rx"}

    result = check(snapshot(tmp_path, reduced))

    assert result.failures == ("consumer_rx missing",)


def test_check_snapshot_never_judges_foreign_threads(tmp_path):
    ours = make_lt_world(tmp_path)
    make_thread(tmp_path, 171, 171, "ksoftirqd/31", allowed="31", policy=1)
    make_thread(tmp_path, 172, 172, "irq/120-nvme", allowed="24-31")

    result = check(snapshot(tmp_path, ours))

    assert result.ok


def test_check_snapshot_skips_consumer_roles_for_r6t(tmp_path):
    ours = make_lt_world(tmp_path, with_consumer=False)

    result = check(snapshot(tmp_path, ours), case="R6-T")
    bad = dataclasses.replace(sample("tt_task", 1), allowed=None)
    unreadable = check(snap_of("S0", [bad]), case="R6-T")

    assert result.ok, result.failures
    assert unreadable.failures == ("producer_main missing",
                                   "tt_task allowed=n/a")


# ------------------------------------------- registrations, keys, text

N_LINES = [
    "1796347681.100000 [main] Received table: 1 hyperperiod=20000us",
    "1796347681.150123 [main] Registered task in BPF: tt_task tid=4102 "
    "type=TT hash=0xabc",
    "1796347681.650000 [main] Registered task in BPF: tt_task tid=4102 "
    "type=TT hash=0xabc",
    "1796347681.650100 [main] Registered CBS task in BPF: cbs_task tid=4202 "
    "cpu=30 budget=2000us period=20000us hash=0xdef",
]
O_LINES = [
    "1796347681.000000 12:34:56.789 [I]   TT workload 'fcw_producer_tt' "
    "→ CPU 31 (1 tasks, U_wl=0.1, U_tt=0.1)",
    "1796347681.000100 12:34:56.790 [I]   CBS task 'cbs_task' → CPU 30 "
    "(U_s=0.1, residual=0.85)",
]
LT_ROLES = {"tt_task": 4102, "cbs_task": 4202}


def test_parse_registrations_reads_tids_cpu_and_o_cpus_from_stamped_text():
    reg = r_place_report.parse_registrations(N_LINES, O_LINES)

    assert reg == r_place_report.Registrations(
        n_tt_tid=4102, n_cbs_tid=4202, n_cbs_cpu=30, n_tt_tids_distinct=1,
        n_cbs_tids_distinct=1, o_tt_cpu=31, o_cbs_cpu=30)


def test_parse_registrations_uses_the_o_log_stats_patterns():
    assert r_place_report.O_TT_CPU is o_log_stats.TT_PLACEMENT_RE
    assert r_place_report.O_CBS_CPU is o_log_stats.CBS_PLACEMENT_RE
    replaced = [line.replace("\u2192", "\ufffd") for line in O_LINES]
    reg = r_place_report.parse_registrations([], replaced)
    assert (reg.o_tt_cpu, reg.o_cbs_cpu) == (31, 30)


def test_parse_registrations_counts_distinct_tids():
    lines = N_LINES + [N_LINES[1].replace("4102", "4999")]

    reg = r_place_report.parse_registrations(lines, O_LINES)

    assert reg.n_tt_tids_distinct == 2
    assert reg.n_tt_tid == 4999


def test_parse_registrations_returns_none_when_lines_are_absent():
    reg = r_place_report.parse_registrations([], [])

    assert reg == r_place_report.Registrations(None, None, None, 0, 0,
                                               None, None)


def test_registered_tids_ok_false_when_tid_differs_from_discovered_thread():
    reg = r_place_report.parse_registrations(N_LINES, O_LINES)
    roles = {"tt_task": 4103, "cbs_task": 4202}

    assert r_place_report.registered_tids_ok(reg, LT_ROLES, DEVICE_A, True)
    assert not r_place_report.registered_tids_ok(reg, roles, DEVICE_A, True)


def test_registered_tids_ok_false_when_o_puts_tt_on_wrong_cpu():
    lines = [O_LINES[0].replace("CPU 31", "CPU 30"), O_LINES[1]]
    reg = r_place_report.parse_registrations(N_LINES, lines)

    assert not r_place_report.registered_tids_ok(reg, LT_ROLES, DEVICE_A,
                                                 True)


def test_registered_tids_ok_ignores_cbs_for_tt_only_workload():
    reg = r_place_report.parse_registrations(N_LINES[:2], O_LINES[:1])

    assert r_place_report.registered_tids_ok(reg, {"tt_task": 4102},
                                             DEVICE_A, False)
    assert not r_place_report.registered_tids_ok(reg, {"tt_task": 4102},
                                                 DEVICE_A, True)


def test_placement_keys_gives_na_for_missing_snapshot():
    s0 = snap_of("S0", [sample("tt_task", 1, last_cpu=30)])
    checks = [r_place.SnapshotCheck("S0", True, ())]

    keys = keys_of([s0], checks)

    assert list(keys)[:5] == ["placement_S0_ok", "placement_S1_ok",
                              "placement_S2_ok", "placement_S3_ok",
                              "registered_tids_ok"]
    assert keys["placement_S0_ok"] == "1"
    assert keys["placement_S1_ok"] == "n/a"
    assert keys["registered_tids_ok"] == "0"
    assert keys["tt_task_last_cpu_S0"] == "30"
    assert keys["tt_task_last_cpu_S1"] == "n/a"
    assert keys["foreign_threads_S0"] == "0"
    assert keys["foreign_threads_S3"] == "n/a"
    assert keys["n_tt_tid"] == "n/a"
    assert list(keys_of([])) == (
        [f"placement_S{k}_ok" for k in range(4)]
        + ["registered_tids_ok", "n_tt_tid", "n_cbs_tid", "n_cbs_cpu",
           "o_tt_cpu", "o_cbs_cpu"]
        + [f"{t}_task_last_cpu_S{k}" for t in ("tt", "cbs") for k in range(4)]
        + ["tt_task_last_cpu_ok", "tt_task_migrations_delta",
           "cbs_task_migrations_delta"]
        + [f"foreign_threads_S{k}" for k in range(4)]
        + ["foreign_run_ms_S1_S3"])


def test_migrations_delta_is_na_when_sched_file_is_missing():
    s1 = snap_of("S1", [sample("tt_task", 1, nr_migrations=None),
                        sample("cbs_task", 2, nr_migrations=4)])
    s3 = snap_of("S3", [sample("tt_task", 1, nr_migrations=None),
                        sample("cbs_task", 2, nr_migrations=9)])

    keys = keys_of([s1, s3])

    assert keys["tt_task_migrations_delta"] == "n/a"
    assert keys["cbs_task_migrations_delta"] == "5"


def test_tt_task_last_cpu_ok_uses_s1_to_s3_only():
    on_tt = [snap_of(f"S{k}", [sample("tt_task", 1, last_cpu=31)])
             for k in (1, 2, 3)]
    s0_elsewhere = snap_of("S0", [sample("tt_task", 1, last_cpu=30)])
    s2_elsewhere = snap_of("S2", [sample("tt_task", 1, last_cpu=30)])

    assert keys_of([s0_elsewhere] + on_tt)["tt_task_last_cpu_ok"] == "1"
    assert keys_of([on_tt[0], s2_elsewhere, on_tt[2]])[
        "tt_task_last_cpu_ok"] == "0"
    assert keys_of(on_tt[:2])["tt_task_last_cpu_ok"] == "n/a"


def test_foreign_run_ms_sums_run_time_deltas():
    s1 = snap_of("S1", [sample("foreign", 10, run_ns=1000000),
                        sample("foreign", 11, run_ns=500000),
                        sample("foreign", 12, run_ns=None)])
    s3 = snap_of("S3", [sample("foreign", 10, run_ns=3500000),
                        sample("foreign", 11, run_ns=1000000),
                        sample("foreign", 12, run_ns=9),
                        sample("foreign", 13, run_ns=7000000)])

    keys = keys_of([s1, s3])

    assert keys["foreign_run_ms_S1_S3"] == "3.000"
    assert keys["foreign_threads_S3"] == "4"
    assert keys_of([s1])["foreign_run_ms_S1_S3"] == "n/a"


def test_deltas_pair_threads_present_in_both_snapshots(tmp_path):
    s1 = snap_of("S1", [sample("tt_task", 1, run_ns=1000000,
                               nr_migrations=2),
                        sample("foreign", 7, run_ns=5)])
    s3 = snap_of("S3", [sample("tt_task", 1, run_ns=3500000,
                               nr_migrations=2),
                        sample("foreign", 8, run_ns=5)])

    result = r_place.deltas(s1, s3)

    assert result == (r_place_report.ThreadDelta(
        role="tt_task", tid=1, comm="tt_task", run_ms=2.5, wait_ms=None,
        slices=None, nr_migrations=0, nvcsw=0, nivcsw=0),)


def expected_for_lt(label, role):
    if role in ("timpani_n", "foreign"):
        return DEVICE_A.isolated_cpus if role == "timpani_n" else None
    return r_place.expected_allowed(DEVICE_A, LAYOUTS["L-T"], "R1-a", label,
                                    role, True)


def test_format_placement_puts_comm_last_and_na_for_unknown(tmp_path):
    ours = make_lt_world(tmp_path)
    make_thread(tmp_path, 171, 171, "migration/31 x", allowed="31",
                schedstat=None, nr_migrations=None)
    snap = snapshot(tmp_path, ours, label="S0")

    text = r_place_report.format_placement([snap], [check(snap)],
                                           expected_for_lt, ())

    lines = text.splitlines()
    assert lines[0] == "placement_version=1"
    assert lines[1] == "snapshot S0 t=1796347700.123"
    assert lines[2] == (
        f"thread role=tt_task pid={PRODUCER_PID} tid={PRODUCER_PID + 2} "
        "policy=7 rt_priority=0 allowed=30-31 expected=30-31 ok=1 "
        "last_cpu=31 nr_migrations=3 nvcsw=10 nivcsw=1 run_ns=1500000 "
        "wait_ns=20000 slices=130 comm=tt_task")
    foreign = [line for line in lines if "role=foreign" in line][0]
    assert foreign.endswith("comm=migration/31 x")
    assert "expected=- ok=- " in foreign
    assert "nr_migrations=n/a" in foreign and "run_ns=n/a" in foreign
    n_line = [line for line in lines if "role=timpani_n" in line][0]
    assert "expected=not:24-31 ok=1" in n_line
    assert text.endswith("\n")


def test_format_placement_check_lines_join_failures_with_semicolons():
    snap = snap_of("S3", [])
    failing = r_place.SnapshotCheck(
        "S3", False, ("cbs_task allowed=24-31 expected=30-31",
                      "tt_task policy=0 expected=7"))
    passing = r_place.SnapshotCheck("S3", True, ())
    delta = r_place_report.ThreadDelta("tt_task", 4102, "tt_task", 2400.0,
                                       12.5, 6000, 0, 6000, 0)

    text = r_place_report.format_placement([snap], [failing], lambda *a: None,
                                           [delta])
    ok_text = r_place_report.format_placement([snap], [passing],
                                              lambda *a: None, [])

    assert ("check S3 ok=0 vanished=0 failures=cbs_task allowed=24-31 "
            "expected=30-31;tt_task policy=0 expected=7") in text
    assert "check S3 ok=1 vanished=0 failures=none" in ok_text
    assert ("delta S1-S3 role=tt_task tid=4102 run_ms=2400.000 "
            "wait_ms=12.500 slices=6000 nr_migrations=0 nvcsw=6000 "
            "nivcsw=0 comm=tt_task") in text
