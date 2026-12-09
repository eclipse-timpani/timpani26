# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/r_precheck.py and r_precheck_sys.py.

One fixture builds a fake machine where every pre-check passes: /proc,
/sys, the cgroup root and /dev/shm under tmp_path (r_config.Roots.under),
and a fake home with the t26s2 tree, the builds, the source checkout and the
venv. Each test breaks one thing. The /proc/net rows use the Linux format
(hex address:port, state 0A = LISTEN).

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import dataclasses
import os
import sys

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import r_config  # noqa: E402  (path set above)
import r_precheck  # noqa: E402
import r_precheck_sys  # noqa: E402

DEVICE = r_config.DEFAULT_CONFIG.devices["a"]
CASE = r_config.DEFAULT_CONFIG.cases["R2-b"]
BUILD = r_config.DEFAULT_CONFIG.builds["n-on-norm"]
NET_HEADER = ("  sl  local_address rem_address   st tx_queue rx_queue tr "
              "tm->when retrnsmt   uid  timeout inode\n")
TCP6_HEADER = ("  sl  local_address                         remote_address "
               "                       st tx_queue rx_queue tr tm->when "
               "retrnsmt   uid  timeout inode\n")
TOOLS = ("env_report.sh", "scx_watch.py", "timpani_log_stats.py",
         "gpdata_stats.py", "gpdata_events.py", "clock_sampler.py",
         "fault_sink.py", "recovery_stop.py", "app_log_stats.py",
         "o_log_stats.py", "irq_delta.py", "kmsg_delta.py",
         "r_place_exec.py", "evt_stats.py", "evt_log_parse.py")


def tcp_row(port, state="0A", address="0100007F"):
    return (f"   0: {address}:{port:04X} 00000000:0000 {state} "
            "00000000:00000000 00:00000000 00000000     0        0 12345 1 "
            "0000000000000000 100 0 0 10 0\n")


def tcp6_row(port, state="0A"):
    return (f"   0: 00000000000000000000000000000000:{port:04X} "
            f"00000000000000000000000000000000:0000 {state} "
            "00000000:00000000 00:00000000 00000000     0        0 23456 1 "
            "0000000000000000 100 0 0 10 0\n")


def udp_row(port):
    return (f"  123: 00000000:{port:04X} 00000000:0000 07 00000000:00000000 "
            "00:00000000 00000000     0        0 34567 2 0000000000000000 0\n")


def write(path, text, mode=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    if mode is not None:
        path.chmod(mode)


def make_process(proc, pid, argv, comms=None):
    """A /proc/<pid> with cmdline (NUL separated) and one comm per thread."""
    base = proc / str(pid)
    base.mkdir(parents=True, exist_ok=True)
    (base / "cmdline").write_bytes(
        b"".join(arg.encode() + b"\0" for arg in argv))
    for offset, comm in enumerate(comms or ["proc"]):
        write(base / "task" / str(pid + offset) / "comm", comm + "\n")


def make_roots(roots):
    write(roots.proc / "sys/kernel/osrelease", DEVICE.kernel_release + "\n")
    write(roots.cgroup / "cpuset.cpus.isolated", "24-31\n")
    write(roots.cgroup / "rt-isolated/cpuset.cpus.partition", "isolated\n")
    write(roots.cgroup / "rt-isolated/cpuset.cpus.effective", "24-31\n")
    write(roots.sys / "kernel/sched_ext/state", "disabled\n")
    write(roots.proc / "net/tcp", NET_HEADER + tcp_row(22, address="00000000"))
    write(roots.proc / "net/tcp6", TCP6_HEADER)
    write(roots.proc / "net/udp", NET_HEADER)
    write(roots.proc / "net/udp6", TCP6_HEADER)
    make_process(roots.proc, 1, ["/sbin/init", "splash"], ["systemd"])
    make_process(roots.proc, 2, [], ["kthreadd"])
    roots.shm.mkdir(parents=True)


def make_home(paths):
    build = paths.build
    for rel in ("n-on-norm/timpani-n", "o/timpani-o",
                "ex/radar_based_fcw/fcw_consumer",
                "ex/radar_based_fcw/mock_radar_producer"):
        write(build / rel, "#!/bin/sh\n", 0o755)
    write(build / "ex/libtimpani_rt.so", "")
    for rel in ("scripts/mock_pullpiri.py", "scripts/schedinfo_pb2.py",
                "scripts/schedinfo_pb2_grpc.py"):
        write(paths.src / rel, "")
    for rel in ("scripts/schedinfo_pb2.py", "scripts/schedinfo_pb2_grpc.py"):
        write(paths.tools_tree / rel, "")
    for name in TOOLS + ("r_data/nodes_x86.yaml", "r_data/wl_both.yaml"):
        write(paths.tools_dir / name, "")
    write(build / "n-on-norm/CMakeCache.txt",
          "# This is the CMakeCache file.\n"
          "CMAKE_BUILD_TYPE:STRING=\nCONFIG_TRACE_BPF:BOOL=ON\n"
          "CONFIG_TRACE_BPF_EVENT:BOOL=OFF\nTIMPANI_SCX_ENQ_LAST:BOOL=ON\n"
          "TIMPANI_SCX_API:STRING=AUTO\n")
    for name in ("o", "ex"):
        write(build / name / "CMakeCache.txt",
              "CMAKE_BUILD_TYPE:STRING=\nBUILD_TESTS:BOOL=OFF\n")
    write(paths.src / ".git/HEAD", r_config.CODE_COMMIT + "\n")
    write(paths.venv_py, "", 0o755)


@pytest.fixture
def world(tmp_path):
    roots = r_config.Roots.under(tmp_path / "root")
    paths = r_config.paths_for(tmp_path / "home")
    make_roots(roots)
    make_home(paths)
    run_dir = paths.runs / r_config.run_name("a", CASE.name, 1)
    return r_precheck.PrecheckInput(
        roots=roots, paths=paths, device=DEVICE, case=CASE, build=BUILD,
        run_dir=run_dir, lock_acquired=True, euid=0, sudo_user="op",
        runner_affinity=frozenset(range(24)), self_dir=paths.tools_dir,
        which=lambda name: f"/usr/bin/{name}",
        venv_probe=lambda: r_precheck.ProbeResult(0, "1.86.0"))


def ids(inp):
    return tuple(r.check_id for r in r_precheck.run_prechecks(inp))


def only(inp):
    refusals = r_precheck.run_prechecks(inp)
    assert len(refusals) == 1, refusals
    return refusals[0]


# ------------------------------------------------------------ all good

def test_run_prechecks_returns_nothing_when_everything_is_ready(world):
    assert r_precheck.run_prechecks(world) == ()


def test_run_prechecks_changes_nothing(world, tmp_path):
    before = sorted(str(p) for p in tmp_path.rglob("*"))

    r_precheck.run_prechecks(world)

    assert sorted(str(p) for p in tmp_path.rglob("*")) == before


# --------------------------------------------------------- one by one

def test_refuses_when_not_root(world):
    refusal = only(dataclasses.replace(world, euid=1000))

    assert refusal == r_precheck.Refusal(
        "not_root", "the runner must be started with sudo by a normal user")


@pytest.mark.parametrize("user", [None, "", "root"])
def test_refuses_when_sudo_user_is_missing_or_root(world, user):
    assert ids(dataclasses.replace(world, sudo_user=user)) == ("not_root",)


def test_refuses_when_kernel_release_differs(world):
    write(world.roots.proc / "sys/kernel/osrelease",
          "6.12.77-rt-timpani-rpi5\n")

    refusal = only(world)

    assert refusal.check_id == "kernel_release"
    assert refusal.message == ("kernel release is 6.12.77-rt-timpani-rpi5, "
                               "expected 6.12.77-rt-timpani")


def test_refuses_when_isolated_set_differs(world):
    write(world.roots.cgroup / "cpuset.cpus.isolated", "24-30\n")

    refusal = only(world)

    assert refusal.check_id == "isolated_set"
    assert refusal.message == "isolated CPUs are 24-30, expected 24-31"


def test_refuses_when_isolated_file_is_missing(world):
    (world.roots.cgroup / "cpuset.cpus.isolated").unlink()

    refusal = only(world)

    assert refusal.check_id == "isolated_set"
    assert refusal.message == "isolated CPUs are unreadable, expected 24-31"


def test_refuses_when_isolated_file_holds_garbage(world):
    write(world.roots.cgroup / "cpuset.cpus.isolated", "x\n")

    assert ids(world) == ("isolated_set",)


def test_refuses_when_rt_isolated_is_not_an_isolated_partition(world):
    write(world.roots.cgroup / "rt-isolated/cpuset.cpus.partition",
          "isolated invalid (Cpu list in cpuset.cpus not exclusive)\n")

    refusal = only(world)

    assert refusal.check_id == "rt_cgroup"
    assert refusal.message.startswith(
        "rt-isolated is not an isolated partition on 24-31: "
        "partition=isolated invalid")


def test_refuses_when_rt_isolated_effective_set_differs(world):
    (world.roots.cgroup / "rt-isolated/cpuset.cpus.effective").unlink()

    refusal = only(world)

    assert refusal.message == ("rt-isolated is not an isolated partition on "
                               "24-31: partition=isolated "
                               "effective=unreadable")


def test_refuses_when_run_cgroup_exists(world):
    (world.roots.cgroup / "rt-isolated/t26r").mkdir()

    assert ids(world) == ("run_cgroup_exists",)


def test_refuses_when_lock_is_held(world):
    refusal = only(dataclasses.replace(world, lock_acquired=False))

    assert refusal == r_precheck.Refusal(
        "lock_held", "another runner holds $HOME/t26s2/r.lock")


def test_refuses_when_run_directory_exists(world):
    world.run_dir.mkdir(parents=True)

    refusal = only(world)

    assert refusal.message == (
        "the run directory $HOME/t26s2/out/r/a_e15c350_R2-b_1 exists")


def test_refuses_when_sched_ext_is_enabled(world):
    write(world.roots.sys / "kernel/sched_ext/state", "enabled\n")

    refusal = only(world)

    assert refusal.message == "sched_ext state is enabled, expected disabled"


def test_refuses_when_sched_ext_state_is_missing(world):
    (world.roots.sys / "kernel/sched_ext/state").unlink()

    assert ids(world) == ("sched_ext_state",)


def test_refuses_when_timpani_n_runs(world):
    make_process(world.roots.proc, 900,
                 ["/home/op/t26s2/build/n-off/timpani-n", "-n", "t26s2",
                  "127.0.0.1"], ["timpani-n"])

    refusal = only(world)

    assert refusal == r_precheck.Refusal("our_process_running",
                                         "timpani-n runs as pid 900")


def test_refuses_when_python_runs_mock_pullpiri_with_options_before_script(
        world):
    make_process(world.roots.proc, 901,
                 ["/home/op/.venv/bin/python3.12", "-u",
                  "/home/op/t26s2/src/scripts/mock_pullpiri.py", "--host",
                  "127.0.0.1"], ["python3.12"])

    refusal = only(world)

    assert refusal.message == "mock_pullpiri.py runs as pid 901"


def test_ignores_kernel_threads_with_empty_cmdline(world):
    make_process(world.roots.proc, 30, [], ["ksoftirqd/31"])

    assert ids(world) == ()


def test_ignores_python_running_other_scripts(world):
    make_process(world.roots.proc, 902,
                 ["python3", "-m", "pytest", "fault_sink.py"], ["python3"])
    make_process(world.roots.proc, 903,
                 ["/usr/bin/python3", "r_case.py", "--case", "R1-a"],
                 ["python3"])
    make_process(world.roots.proc, 904, ["bash", "fault_sink.py"], ["bash"])

    assert ids(world) == ()


def test_our_processes_lists_every_match_by_pid(world):
    make_process(world.roots.proc, 920, ["./radar_based_fcw/fcw_consumer"],
                 ["fcw_consumer"])
    make_process(world.roots.proc, 910, ["python3", "scx_watch.py"],
                 ["python3"])

    found = r_precheck_sys.our_processes(world.roots.proc)

    assert found == (("scx_watch.py", 910), ("fcw_consumer", 920))


def test_refuses_when_a_thread_named_tt_task_exists(world):
    make_process(world.roots.proc, 700, ["/opt/other/app"],
                 ["other", "tt_task"])

    refusal = only(world)

    assert refusal == r_precheck.Refusal(
        "task_thread_name_in_use",
        "a thread named tt_task exists (pid 700); timpani-n would pick the "
        "first one")


def test_refuses_when_tcp_port_listens_in_tcp6(world):
    write(world.roots.proc / "net/tcp6", TCP6_HEADER + tcp6_row(50060))

    refusal = only(world)

    assert refusal == r_precheck.Refusal("port_in_use",
                                         "TCP port 50060 is in use")


def test_ignores_tcp_port_that_is_not_listening(world):
    write(world.roots.proc / "net/tcp",
          NET_HEADER + tcp_row(50052, state="06") + tcp_row(50071, "01"))

    assert ids(world) == ()


def test_refuses_when_udp_30490_is_bound(world):
    write(world.roots.proc / "net/udp", NET_HEADER + udp_row(30490))

    refusal = only(world)

    assert refusal.message == "UDP port 30490 is in use"


def test_refuses_when_timpani_rt_shm_exists(world):
    write(world.roots.shm / "timpani_rt", "")

    refusal = only(world)

    assert refusal.check_id == "shm_exists"
    assert refusal.message == (
        f"{world.roots.shm / 'timpani_rt'} exists; remove it as the work "
        "order says (R0)")


def test_refuses_when_timpani_ttsched_shm_exists(world):
    write(world.roots.shm / "timpani_ttsched", "")

    assert ids(world) == ("shm_exists",)


def test_refuses_when_a_binary_is_missing_or_not_executable(world):
    (world.paths.build / "n-on-norm/timpani-n").unlink()
    (world.paths.build / "o/timpani-o").chmod(0o644)

    refusal = only(world)

    assert refusal == r_precheck.Refusal(
        "missing_file", "missing $HOME/t26s2/build/n-on-norm/timpani-n, "
        "$HOME/t26s2/build/o/timpani-o")


def test_refuses_when_a_tool_script_is_missing(world):
    (world.paths.tools_dir / "gpdata_events.py").unlink()

    refusal = only(world)

    assert refusal.message == (
        "missing $HOME/t26s2/tools/scripts/target-verify/gpdata_events.py")


def test_refuses_when_the_venv_interpreter_is_missing(world):
    world.paths.venv_py.unlink()

    assert ids(world) == ("missing_file",)


def test_refuses_when_stdbuf_is_not_in_path(world):
    which = lambda name: None if name == "stdbuf" else f"/usr/bin/{name}"

    refusal = only(dataclasses.replace(world, which=which))

    assert refusal == r_precheck.Refusal("missing_program",
                                         "program stdbuf not found in PATH")


def replace_cache_line(path, old, new):
    path.write_text(path.read_text().replace(old, new))


def test_refuses_when_enq_last_differs_from_build(world):
    cache = world.paths.build / "n-on-norm/CMakeCache.txt"
    replace_cache_line(cache, "TIMPANI_SCX_ENQ_LAST:BOOL=ON",
                       "TIMPANI_SCX_ENQ_LAST:BOOL=OFF")

    refusal = only(world)

    assert refusal == r_precheck.Refusal(
        "build_config", "n-on-norm has TIMPANI_SCX_ENQ_LAST:BOOL=OFF, "
        "expected ON")


def test_refuses_when_trace_event_differs_from_build(world):
    cache = world.paths.build / "n-on-norm/CMakeCache.txt"
    replace_cache_line(cache, "CONFIG_TRACE_BPF_EVENT:BOOL=OFF\n", "")

    refusal = only(world)

    assert refusal.message == ("n-on-norm has CONFIG_TRACE_BPF_EVENT:BOOL="
                               "(missing), expected OFF")


def test_refuses_when_example_build_type_is_not_empty(world):
    replace_cache_line(world.paths.build / "ex/CMakeCache.txt",
                       "CMAKE_BUILD_TYPE:STRING=",
                       "CMAKE_BUILD_TYPE:STRING=Release")

    refusal = only(world)

    assert refusal.message == ("ex has CMAKE_BUILD_TYPE:STRING=Release, "
                               "expected ")


def test_refuses_when_a_cmake_cache_is_missing(world):
    (world.paths.build / "o/CMakeCache.txt").unlink()

    refusal = only(world)

    assert refusal.message == "o has no readable CMakeCache.txt"


def test_refuses_when_source_tree_is_at_another_commit(world):
    write(world.paths.src / ".git/HEAD", "0" * 40 + "\n")

    refusal = only(world)

    assert refusal.message == (f"the source tree is at {'0' * 40}, expected "
                               f"{r_config.CODE_COMMIT}")


def test_refuses_when_runner_is_not_in_the_tools_tree(world, tmp_path):
    refusal = only(dataclasses.replace(world, self_dir=tmp_path / "copy"))

    assert refusal == r_precheck.Refusal(
        "tools_location",
        "the runner must run from $HOME/t26s2/tools/scripts/target-verify")


def test_refuses_when_venv_probe_fails(world):
    probe = lambda: r_precheck.ProbeResult(1, "")

    refusal = only(dataclasses.replace(world, venv_probe=probe))

    assert refusal == r_precheck.Refusal(
        "venv", "the venv cannot import grpc, yaml and protobuf")


def test_refuses_when_grpc_is_older_than_1_80(world):
    probe = lambda: r_precheck.ProbeResult(0, "1.79.2")

    refusal = only(dataclasses.replace(world, venv_probe=probe))

    assert refusal.message == "grpcio 1.79.2 is older than 1.80"


def test_refuses_when_grpc_version_cannot_be_read(world):
    probe = lambda: r_precheck.ProbeResult(0, "unknown")

    assert ids(dataclasses.replace(world, venv_probe=probe)) == ("venv",)


def test_refuses_when_runner_may_run_on_isolated_cpu(world):
    refusal = only(dataclasses.replace(world,
                                       runner_affinity=frozenset(range(32))))

    assert refusal == r_precheck.Refusal(
        "runner_on_isolated_cpu",
        "the runner may run on isolated CPUs 24-31; start it from a normal "
        "login shell")


def test_reports_every_failed_check_in_table_order(world):
    write(world.roots.sys / "kernel/sched_ext/state", "enabled\n")
    write(world.roots.shm / "timpani_rt", "")
    write(world.roots.proc / "net/tcp", NET_HEADER + tcp_row(50052))
    broken = dataclasses.replace(world, euid=1000, lock_acquired=False,
                                 runner_affinity=frozenset({31}))

    assert ids(broken) == ("not_root", "lock_held", "sched_ext_state",
                           "port_in_use", "shm_exists",
                           "runner_on_isolated_cpu")


# --------------------------------------------------------------- readers

def test_listening_tcp_ports_reads_hex_ports(tmp_path):
    write(tmp_path / "net/tcp",
          NET_HEADER + tcp_row(50052) + tcp_row(22, "01"))
    write(tmp_path / "net/tcp6", TCP6_HEADER + tcp6_row(50071))

    assert r_precheck_sys.listening_tcp_ports(tmp_path) == frozenset(
        {50052, 50071})


def test_bound_udp_ports_reads_hex_ports(tmp_path):
    write(tmp_path / "net/udp", NET_HEADER + udp_row(30490))

    assert r_precheck_sys.bound_udp_ports(tmp_path) == frozenset({30490})


def test_read_cmake_cache_returns_requested_keys_only(tmp_path):
    cache = tmp_path / "CMakeCache.txt"
    write(cache, "// comment\n# header\nA:BOOL=ON\nB:STRING=\nC:PATH=/x=y\n")

    values = r_precheck_sys.read_cmake_cache(cache, ("B:STRING", "C:PATH",
                                                     "D:BOOL"))

    assert values == {"B:STRING": "", "C:PATH": "/x=y"}
    assert r_precheck_sys.read_cmake_cache(tmp_path / "none", ("A",)) is None


def test_read_word_distinguishes_empty_from_unreadable(tmp_path):
    write(tmp_path / "empty", "\n")
    write(tmp_path / "state", "disabled\n")

    assert r_precheck_sys.read_word(tmp_path / "empty") == ""
    assert r_precheck_sys.read_word(tmp_path / "state") == "disabled"
    assert r_precheck_sys.read_word(tmp_path / "none") is None


def test_read_git_head_returns_the_first_line(tmp_path):
    write(tmp_path / ".git/HEAD", "ref: refs/heads/main\n")

    assert r_precheck_sys.read_git_head(tmp_path) == "ref: refs/heads/main"
    assert r_precheck_sys.read_git_head(tmp_path / "x") is None
