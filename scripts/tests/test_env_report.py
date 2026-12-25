# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Tests for scripts/target-verify/env_report.sh.

The script reads /proc and /sys. The tests give it a small copy of those
trees through ENV_REPORT_SYSROOT, so they also run on a machine that is not
Linux. The commands that ask the kernel directly (ps, ss) are replaced by
scripts that print fixed lines, so their real output is not covered here.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import hashlib
import os
import subprocess
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
ENV_REPORT = SCRIPTS_DIR / "target-verify" / "env_report.sh"

SCHED_EXT_POLICY = 7
# /proc/<pid>/task/<tid>/stat: the policy is field 41. The name (field 2)
# may contain spaces, so the fields are counted after the closing bracket.
STAT_FIELDS_AFTER_NAME = 50
POLICY_INDEX_AFTER_NAME = 41 - 3


FAKE_PS = """#!/usr/bin/env bash
case " $* " in
    *" -eL "*)
        printf '  0     1     1 TS      - systemd\\n'
        printf '  2   100   100 TS      - mock_radar_prod\\n'
        printf '  2   100   101 ?       - tt_task\\n'
        printf '  3   500   500 FF     50 irq/27-eth0\\n'
        printf ' 12   600   600 TS      - runs on cpu twelve\\n'
        ;;
    *)
        printf '    TID PSR CLS COMMAND\\n    100   2  TS one_thread_line\\n'
        ;;
esac
"""

FAKE_DMESG = """#!/usr/bin/env bash
cat << 'LINES'
[    1.000000] Linux version 6.12.87-rt
[   90.100000] sched_ext: BPF scheduler "timpani" enabled (partial)
[   95.000000] usb 1-1: new high-speed USB device
[  140.200000] sched_ext: BPF scheduler "timpani" disabled (unregistered from user space)
LINES
"""

FAKE_SS = """#!/usr/bin/env bash
cat << 'LINES'
tcp LISTEN 0 4096 0.0.0.0:50052  0.0.0.0:* users:(("timpani-o",pid=900,fd=7))
tcp LISTEN 0 4096    [::]:50060     [::]:* users:(("timpani-o",pid=900,fd=8))
udp UNCONN 0 0          *:30490        *:* users:(("fcw_consumer",pid=901,fd=3))
tcp LISTEN 0 128  0.0.0.0:22     0.0.0.0:* users:(("sshd",pid=1,fd=3))
tcp LISTEN 0 128  0.0.0.0:150052 0.0.0.0:* users:(("other",pid=2,fd=3))
LINES
"""


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def write_program(path: Path, text: str) -> None:
    write(path, text)
    path.chmod(0o755)


def stat_line(tid: int, name: str, policy: int) -> str:
    fields = ["0"] * STAT_FIELDS_AFTER_NAME
    fields[POLICY_INDEX_AFTER_NAME] = str(policy)
    return f"{tid} ({name}) " + " ".join(fields) + "\n"


def add_process(root: Path, pid: int, argv: list, comm: str,
                cgroup: str = "/", environ: tuple = (),
                threads: tuple = ()) -> None:
    proc = root / "proc" / str(pid)
    write(proc / "cmdline", "".join(arg + "\0" for arg in argv))
    write(proc / "comm", comm + "\n")
    write(proc / "cgroup", f"0::{cgroup}\n")
    write(proc / "environ", "".join(item + "\0" for item in environ))
    for tid, name, policy, cpus in threads or ((pid, comm, 0, "0-3"),):
        task = proc / "task" / str(tid)
        write(task / "comm", name + "\n")
        write(task / "status", f"Name:\t{name}\nCpus_allowed_list:\t{cpus}\n")
        write(task / "stat", stat_line(tid, name, policy))


@pytest.fixture
def sysroot(tmp_path) -> Path:
    root = tmp_path / "sysroot"
    write_program(tmp_path / "bin" / "ps", FAKE_PS)
    write_program(tmp_path / "bin" / "ss", FAKE_SS)
    write_program(tmp_path / "bin" / "dmesg", FAKE_DMESG)
    write(root / "proc/cmdline", "console=ttyAMA0 isolcpus=2-3\n")
    write(root / "proc/sys/kernel/bpf_stats_enabled", "0\n")
    write(root / "proc/sys/kernel/sched_rt_runtime_us", "950000\n")
    write(root / "sys/devices/system/cpu/online", "0-3\n")
    write(root / "sys/devices/system/cpu/isolated", "2-3\n")
    write(root / "sys/devices/system/cpu/cpu2/cpufreq/scaling_governor",
          "performance\n")
    write(root / "sys/kernel/sched_ext/state", "enabled\n")

    cgroup = root / "sys/fs/cgroup"
    write(cgroup / "cpuset.cpus.isolated", "2-3\n")
    write(cgroup / "cgroup.controllers", "cpuset cpu memory\n")
    write(cgroup / "rt-isolated/cpuset.cpus", "2-3\n")
    write(cgroup / "rt-isolated/cpuset.cpus.effective", "2-3\n")
    write(cgroup / "rt-isolated/cpuset.cpus.partition", "isolated\n")
    write(cgroup / "rt-isolated/cgroup.procs", "100\n")
    write(cgroup / "a/b/c/d/cpuset.cpus", "1\n")
    write(cgroup / "a/b/c/d/e/cpuset.cpus", "1\n")

    write(root / "proc/irq/10/smp_affinity_list", "0-1\n")
    write(root / "proc/irq/11/smp_affinity_list", "0-1\n")
    write(root / "proc/irq/12/smp_affinity_list", "2\n")

    add_process(root, 100,
                ["./radar_based_fcw/mock_radar_producer", "--burst-ms", "5"],
                comm="mock_radar_prod", cgroup="/rt-isolated",
                environ=("LD_LIBRARY_PATH=.", "API_TOKEN=do-not-print"),
                threads=((100, "mock_radar_prod", 0, "2-3"),
                         (101, "tt_task", SCHED_EXT_POLICY, "2-3")))
    add_process(root, 200, ["sudo", "./timpani-n", "-g"], comm="sudo")
    add_process(root, 201, ["./timpani-n", "-g"], comm="timpani-n")
    add_process(root, 300,
                ["python3", "-u", "mock_pullpiri.py", "--config", "x.yaml"],
                comm="python3")
    add_process(root, 400, ["vim", "notes/timpani-o"], comm="vim")
    return root


def run_report(sysroot: Path, *args: str) -> subprocess.CompletedProcess:
    fake_bin = sysroot.parent / "bin"
    env = dict(os.environ, ENV_REPORT_SYSROOT=str(sysroot),
               PATH=f"{fake_bin}{os.pathsep}{os.environ['PATH']}")
    return subprocess.run(["bash", str(ENV_REPORT), *args], env=env,
                          capture_output=True, text=True, check=False)


def section(report: str, title: str) -> str:
    """The text of one '== title ==' section."""
    start = report.index(f"== {title} ==")
    end = report.find("\n== ", start + 1)
    return report[start:end if end >= 0 else len(report)]


# ----------------------------------------------------------------- header

def test_report_states_that_a_sysroot_was_used(sysroot):
    result = run_report(sysroot)

    assert result.returncode == 0
    assert f"sysroot: {sysroot}" in section(result.stdout, "report")


def test_report_ends_with_the_end_marker(sysroot):
    result = run_report(sysroot)

    assert result.stdout.rstrip().endswith("== end of report ==")


def test_report_prints_the_isolation_and_kernel_settings(sysroot):
    report = run_report(sysroot).stdout

    assert "cgroup_isolated: 2-3" in section(report, "cpus")
    assert "isolated_boot: 2-3" in section(report, "cpus")
    assert "scaling_governor:\n  cpu2 performance" in section(report, "cpus")
    assert "bpf_stats_enabled: 0" in section(report, "kernel settings")
    assert "sched_ext_state: enabled" in section(report, "kernel settings")
    assert ("timer_migration: (not available: "
            "/proc/sys/kernel/timer_migration)") in section(
                report, "kernel settings")


def test_report_prints_the_search_path_of_the_tools(sysroot):
    toolchain = section(run_report(sysroot).stdout, "toolchain")

    assert f"path: {sysroot.parent / 'bin'}{os.pathsep}" in toolchain


# -------------------------------------------------------------- processes

def test_finds_a_process_whose_name_is_longer_than_15_characters(sysroot):
    # The kernel cuts the process name to 15 characters.
    processes = section(run_report(sysroot).stdout, "processes")

    assert "-- pid 100 (mock_radar_prod)" in processes
    assert "mock_radar_producer --burst-ms 5" in processes


def test_sudo_wrapper_is_not_reported_as_the_program(sysroot):
    processes = section(run_report(sysroot).stdout, "processes")

    assert "-- pid 201 (timpani-n)" in processes
    assert "-- pid 200" not in processes


def test_finds_a_script_started_with_an_interpreter_option(sysroot):
    processes = section(run_report(sysroot).stdout, "processes")

    assert "-- pid 300 (python3)" in processes


def test_an_argument_of_another_program_is_not_a_match(sysroot):
    # "vim notes/timpani-o" is not timpani-o.
    processes = section(run_report(sysroot).stdout, "processes")

    assert "-- pid 400" not in processes
    assert "-- timpani-o: (not running)" in processes


def test_prints_the_cgroup_of_a_process_and_its_cpus(sysroot):
    processes = section(run_report(sysroot).stdout, "processes")

    assert "cgroup: 0::/rt-isolated" in processes
    assert "cgroup_cpuset_effective: 2-3" in processes


def test_p_option_rejects_a_path(sysroot):
    # The name is compared with file names, so a path would never match.
    result = run_report(sysroot, "-p", "./timpani-o")

    assert result.returncode == 2
    assert "file name" in result.stderr


def test_lists_only_the_threads_that_ran_on_an_isolated_cpu(sysroot):
    threads = section(run_report(sysroot).stdout,
                      "threads on the isolated cpus")

    assert "cpus: 2-3" in threads
    assert "tt_task" in threads
    assert "irq/27-eth0" in threads
    assert "systemd" not in threads
    assert "runs on cpu twelve" not in threads


def test_lists_only_the_ports_of_timpani_and_the_example(sysroot):
    ports = section(run_report(sysroot).stdout, "listening ports")

    assert ":50052 " in ports
    assert "]:50060 " in ports
    assert "*:30490 " in ports
    assert "sshd" not in ports
    assert "150052" not in ports


def test_reports_a_name_that_is_not_running(sysroot):
    processes = section(run_report(sysroot).stdout, "processes")

    assert "-- fcw_consumer: (not running)" in processes


def test_prints_only_the_named_environment_variables(sysroot):
    report = run_report(sysroot).stdout

    assert "LD_LIBRARY_PATH=." in section(report, "processes")
    assert "do-not-print" not in report


def test_prints_the_policy_number_of_every_thread(sysroot):
    processes = section(run_report(sysroot).stdout, "processes")

    assert "101 tt_task policy=7 cpus=2-3" in processes
    assert "100 mock_radar_prod policy=0 cpus=2-3" in processes


def test_p_option_adds_a_name_to_the_default_names(sysroot):
    processes = section(run_report(sysroot, "-p", "vim").stdout, "processes")

    assert "-- pid 400 (vim)" in processes
    assert "-- pid 201 (timpani-n)" in processes


# ---------------------------------------------------------------- cgroups

def test_lists_a_cpuset_cgroup_with_its_members(sysroot):
    cgroups = section(run_report(sysroot).stdout, "cgroups with a cpuset")

    assert "/sys/fs/cgroup/rt-isolated\n" in cgroups
    assert "cpuset.cpus.partition: isolated" in cgroups
    assert "100 mock_radar_prod" in cgroups


def test_scans_cgroups_down_to_the_stated_depth_and_not_below(sysroot):
    cgroups = section(run_report(sysroot).stdout, "cgroups with a cpuset")

    assert "scan_depth: 4" in cgroups
    assert "/sys/fs/cgroup/a/b/c/d\n" in cgroups
    assert "/sys/fs/cgroup/a/b/c/d/e\n" not in cgroups


# ------------------------------------------------------------------- irqs

def test_groups_irqs_by_their_cpu_list(sysroot):
    irqs = section(run_report(sysroot).stdout, "irq affinity")

    assert "cpus 0-1: 2 irqs: 10 11" in irqs
    assert "cpus 2: 1 irqs: 12" in irqs


def test_skips_an_irq_whose_cpu_list_is_empty(sysroot):
    write(sysroot / "proc/irq/13/smp_affinity_list", "")

    irqs = section(run_report(sysroot).stdout, "irq affinity")

    assert "cpus 13" not in irqs


# ------------------------------------------------------------------ files

def test_c_option_prints_content_and_hash(sysroot, tmp_path):
    config = tmp_path / "node.yaml"
    config.write_text("nodes:\n  node1:\n    available_cpus: [2, 3]\n")

    contents = section(run_report(sysroot, "-c", str(config)).stdout,
                       "file contents")

    digest = hashlib.sha256(config.read_bytes()).hexdigest()
    assert "available_cpus: [2, 3]" in contents
    assert f"{config} (sha256 {digest}, 3 lines)" in contents


def test_c_option_prints_at_most_200_lines(sysroot, tmp_path):
    workload = tmp_path / "workload.yaml"
    workload.write_text("".join(f"line-{n}\n" for n in range(1, 206)))

    contents = section(run_report(sysroot, "-c", str(workload)).stdout,
                       "file contents")

    assert "| line-200\n" in contents
    assert "line-201" not in contents
    assert "(5 more lines not shown)" in contents


def test_f_option_prints_the_sha256_of_the_file(sysroot, tmp_path):
    binary = tmp_path / "timpani-n"
    binary.write_bytes(b"\x7fELF not a real binary")
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()

    hashes = section(run_report(sysroot, "-f", str(binary)).stdout,
                     "file hashes")

    assert f"{digest}  {binary}" in hashes


def test_v_option_prints_the_packages_of_the_environment(sysroot, tmp_path):
    venv = tmp_path / "venv"
    write_program(venv / "bin" / "python",
                  "#!/usr/bin/env bash\n"
                  "printf 'Package Version\\npytest 8.3.0\\nPyYAML 6.0\\n"
                  "requests 2.0\\n'\n")

    toolchain = section(run_report(sysroot, "-v", str(venv)).stdout,
                        "toolchain")

    assert f"venv: {venv}" in toolchain
    assert "  pytest 8.3.0" in toolchain
    assert "  PyYAML 6.0" in toolchain
    assert "requests" not in toolchain


def test_v_option_reports_a_directory_without_python(sysroot, tmp_path):
    toolchain = section(run_report(sysroot, "-v", str(tmp_path)).stdout,
                        "toolchain")

    assert f"(not available: {tmp_path}/bin/python)" in toolchain


def test_missing_files_are_reported_as_not_available(sysroot, tmp_path):
    missing = str(tmp_path / "missing")

    report = run_report(sysroot, "-c", missing, "-f", missing,
                        "-b", missing).stdout

    assert f"{missing}: (not available)" in section(report, "file contents")
    assert f"(not available)  {missing}" in section(report, "file hashes")
    assert "(not available: CMakeCache.txt)" in section(
        report, "build directories")


def test_b_option_prints_the_listed_cmake_options(sysroot, tmp_path):
    build = tmp_path / "build"
    write(build / "CMakeCache.txt",
          "CONFIG_TRACE_BPF_EVENT:BOOL=ON\nCMAKE_BUILD_TYPE:STRING=Release\n"
          "CMAKE_INSTALL_PREFIX:PATH=/usr/local\n")

    builds = section(run_report(sysroot, "-b", str(build)).stdout,
                     "build directories")

    assert "CONFIG_TRACE_BPF_EVENT:BOOL=ON" in builds
    assert "CMAKE_BUILD_TYPE:STRING=Release" in builds
    assert "CMAKE_INSTALL_PREFIX" not in builds


def test_b_option_prints_the_enq_last_option(sysroot, tmp_path):
    build = tmp_path / "build"
    write(build / "CMakeCache.txt", "TIMPANI_SCX_ENQ_LAST:BOOL=ON\n")

    builds = section(run_report(sysroot, "-b", str(build)).stdout,
                     "build directories")

    assert "TIMPANI_SCX_ENQ_LAST:BOOL=ON" in builds


# -------------------------------------------------------------- sched_ext

def test_kernel_settings_list_the_sched_ext_counters(sysroot):
    write(sysroot / "sys/kernel/sched_ext/enable_seq", "5\n")
    write(sysroot / "sys/kernel/sched_ext/nr_rejected", "0\n")
    write(sysroot / "sys/kernel/sched_ext/switch_all", "0\n")
    write(sysroot / "sys/kernel/sched_ext/root/ops", "timpani\n")

    settings = section(run_report(sysroot).stdout, "kernel settings")

    assert "sched_ext_enable_seq: 5" in settings
    assert "sched_ext_nr_rejected: 0" in settings
    assert "sched_ext_switch_all: 0" in settings
    assert "sched_ext_ops: timpani" in settings


def test_sched_ext_events_are_listed_when_the_kernel_has_them(sysroot):
    write(sysroot / "sys/kernel/sched_ext/root/events",
          "SCX_EV_DISPATCH_KEEP_LAST 12\n"
          "SCX_EV_ENQ_SKIP_MIGRATION_DISABLED 3\n")

    settings = section(run_report(sysroot).stdout, "kernel settings")

    assert ("sched_ext_events:\n"
            "  SCX_EV_DISPATCH_KEEP_LAST 12\n"
            "  SCX_EV_ENQ_SKIP_MIGRATION_DISABLED 3\n") in settings


def test_sched_ext_events_of_an_older_kernel_are_reported_as_missing(sysroot):
    settings = section(run_report(sysroot).stdout, "kernel settings")

    assert ("sched_ext_events: (not available: "
            "/sys/kernel/sched_ext/root/events)") in settings


def test_kernel_log_lists_only_the_sched_ext_lines(sysroot):
    log = section(run_report(sysroot).stdout, "kernel log")

    assert 'sched_ext: BPF scheduler "timpani" enabled (partial)' in log
    assert "disabled (unregistered from user space)" in log
    assert "usb 1-1" not in log
    assert "Linux version" not in log


def test_kernel_log_without_a_sched_ext_line_says_so(sysroot, tmp_path):
    write_program(tmp_path / "bin" / "dmesg",
                  "#!/usr/bin/env bash\necho '[ 1.0] usb 1-1: new device'\n")

    log = section(run_report(sysroot).stdout, "kernel log")

    assert "  (no sched_ext line)" in log
    assert "usb 1-1" not in log


def test_kernel_log_reports_a_dmesg_that_fails(sysroot, tmp_path):
    write_program(tmp_path / "bin" / "dmesg",
                  "#!/usr/bin/env bash\n"
                  "echo 'dmesg: read kernel buffer failed' >&2\nexit 1\n")

    log = section(run_report(sysroot).stdout, "kernel log")

    assert "(failed, exit 1) dmesg: read kernel buffer failed" in log


def test_kernel_log_keeps_the_latest_lines_when_there_are_too_many(
        sysroot, tmp_path):
    limit = 60
    extra = 5
    write_program(tmp_path / "bin" / "dmesg",
                  "#!/usr/bin/env bash\n"
                  f"for i in $(seq 1 {limit + extra}); do\n"
                  "    echo \"[ $i.0] sched_ext: line $i end\"\ndone\n")

    log = section(run_report(sysroot).stdout, "kernel log")

    assert f"sched_ext: line {limit + extra} end" in log
    assert f"sched_ext: line {extra + 1} end" in log
    assert f"sched_ext: line {extra} end" not in log
    assert f"({extra} earlier not listed)" in log


# ----------------------------------------------------------------- output

def test_o_option_writes_the_report_to_the_file(sysroot, tmp_path):
    output = tmp_path / "env_before.txt"

    result = run_report(sysroot, "-o", str(output))

    assert result.returncode == 0
    assert result.stdout == ""
    assert "== end of report ==" in output.read_text()


def test_o_option_refuses_to_overwrite_a_report(sysroot, tmp_path):
    output = tmp_path / "env_before.txt"
    output.write_text("first report\n")

    result = run_report(sysroot, "-o", str(output))

    assert result.returncode == 2
    assert "exists" in result.stderr
    assert output.read_text() == "first report\n"


def test_o_option_reports_a_directory_that_does_not_exist(sysroot, tmp_path):
    result = run_report(sysroot, "-o", str(tmp_path / "missing" / "x.txt"))

    assert result.returncode == 2
    assert "cannot write" in result.stderr


@pytest.mark.parametrize("args", [["-z"], ["extra"], ["-o"]])
def test_wrong_arguments_return_2(sysroot, args):
    result = run_report(sysroot, *args)

    assert result.returncode == 2
    assert "error:" in result.stderr


def test_h_option_prints_the_usage(sysroot):
    result = run_report(sysroot, "-h")

    assert result.returncode == 0
    assert "Usage:" in result.stdout
    assert "-o  write the report" in result.stdout
    assert "-h  print this help" in result.stdout
    assert "ENV_REPORT_SYSROOT" in result.stdout


# ----------------------------------------------------------------- source

def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=test",
                    "-c", "user.email=test@example.invalid", *args],
                   check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "-q")
    write(path / "timpani-n" / "main.cpp", "int main() {}\n")
    git(path, "add", ".")
    git(path, "commit", "-q", "-m", "first")
    return path


def test_source_section_prints_the_commit(sysroot, repo):
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                          capture_output=True, text=True,
                          check=True).stdout.strip()

    source = section(run_report(sysroot, "-r", str(repo)).stdout, "source")

    assert f"head: {head}" in source
    assert "modified_tracked_files:\n  (none)" in source


def test_report_file_inside_the_tree_is_not_a_modified_file(sysroot, repo):
    output = repo / "env_before.txt"

    run_report(sysroot, "-r", str(repo), "-o", str(output))

    source = section(output.read_text(), "source")
    assert "modified_tracked_files:\n  (none)" in source
    assert "untracked_files: 1" in source


def test_source_section_lists_a_modified_tracked_file(sysroot, repo):
    write(repo / "timpani-n" / "main.cpp", "int main() { return 1; }\n")

    source = section(run_report(sysroot, "-r", str(repo)).stdout, "source")

    assert "modified_tracked_files:\n   M timpani-n/main.cpp" in source


def test_source_section_rejects_a_directory_inside_another_checkout(sysroot,
                                                                   repo):
    # git would answer with the commit of the enclosing repository.
    source = section(run_report(sysroot, "-r", str(repo / "timpani-n")).stdout,
                     "source")

    assert "(not available: not the top directory of a git checkout)" in source
    assert "head:" not in source


def test_source_section_reports_a_directory_that_is_no_checkout(sysroot,
                                                                tmp_path):
    source = section(run_report(sysroot, "-r", str(tmp_path)).stdout,
                     "source")

    assert "(not available:" in source
    assert "head:" not in source


# --------------------------------------------------------- bundle R: time

def write_fake(tmp_path: Path, name: str, text: str) -> None:
    write_program(tmp_path / "bin" / name, text)


def test_lists_the_fault_sink_port(sysroot, tmp_path):
    write_fake(tmp_path, "ss",
               "#!/usr/bin/env bash\n"
               "echo 'tcp LISTEN 0 4096 127.0.0.1:50071 0.0.0.0:* "
               "users:((\"python3\",pid=950,fd=6))'\n")

    ports = section(run_report(sysroot).stdout, "listening ports")

    assert "127.0.0.1:50071 " in ports


def test_listening_ports_note_names_the_fault_sink_port(sysroot, tmp_path):
    write_fake(tmp_path, "ss", "#!/usr/bin/env bash\nexit 0\n")

    ports = section(run_report(sysroot).stdout, "listening ports")

    assert "(none of 50052|50053|50060|50071|30490)" in ports


def test_time_section_comes_after_kernel_settings_and_before_kernel_log(
        sysroot):
    report = run_report(sysroot).stdout

    settings = report.index("== kernel settings ==")
    time_section = report.index("== time ==")
    kernel_log = report.index("== kernel log ==")
    assert settings < time_section < kernel_log


def test_time_section_prints_timedatectl_show(sysroot, tmp_path):
    write_fake(tmp_path, "timedatectl",
               "#!/usr/bin/env bash\n"
               "if [ \"$1\" = show ]; then\n"
               "    printf 'NTP=yes\\nNTPSynchronized=yes\\n"
               "TimeUSec=Mon 2026-12-07 09:00:00 KST\\n'\n"
               "else\n    echo other\nfi\n")

    time_section = section(run_report(sysroot).stdout, "time")

    assert ("timedatectl:\n  NTP=yes\n  NTPSynchronized=yes\n"
            "  TimeUSec=Mon 2026-12-07 09:00:00 KST\n") in time_section


def test_time_section_prints_timesync_status(sysroot, tmp_path):
    write_fake(tmp_path, "timedatectl",
               "#!/usr/bin/env bash\n"
               "if [ \"$1\" = timesync-status ]; then\n"
               "    printf '       Server: 192.168.0.10 (ntp.example)\\n"
               "Poll interval: 34min 8s\\n'\n"
               "else\n    echo NTP=yes\nfi\n")

    time_section = section(run_report(sysroot).stdout, "time")

    assert ("timesync_status:\n         Server: 192.168.0.10 (ntp.example)\n"
            "  Poll interval: 34min 8s\n") in time_section


def test_time_section_reports_a_timedatectl_that_fails(sysroot, tmp_path):
    write_fake(tmp_path, "timedatectl",
               "#!/usr/bin/env bash\n"
               "echo 'System has not been booted with systemd' >&2\nexit 1\n")

    time_section = section(run_report(sysroot).stdout, "time")

    assert ("timedatectl: (failed, exit 1) System has not been booted "
            "with systemd") in time_section
    assert "timesync_status: (failed, exit 1)" in time_section


def test_time_section_prints_chronyc_tracking_with_numeric_addresses(
        sysroot, tmp_path):
    write_fake(tmp_path, "chronyc",
               "#!/usr/bin/env bash\n"
               "[ \"$*\" = '-n tracking' ] || { echo \"args: $*\"; exit 3; }\n"
               "printf 'Reference ID    : C0A80101 (192.168.1.1)\\n"
               "System time     : 0.000001234 seconds fast of NTP time\\n'\n")

    time_section = section(run_report(sysroot).stdout, "time")

    assert ("chronyc_tracking:\n"
            "  Reference ID    : C0A80101 (192.168.1.1)\n"
            "  System time     : 0.000001234 seconds fast of NTP time\n"
            ) in time_section


def test_time_section_reports_a_chronyc_that_fails(sysroot, tmp_path):
    write_fake(tmp_path, "chronyc",
               "#!/usr/bin/env bash\necho '506 Cannot talk to daemon'\n"
               "exit 1\n")

    time_section = section(run_report(sysroot).stdout, "time")

    assert ("chronyc_tracking: (failed, exit 1) 506 Cannot talk to daemon"
            in time_section)


def test_time_section_prints_the_kernel_clock_keys(sysroot):
    time_section = section(run_report(sysroot).stdout, "time")

    kernel_clock = time_section[time_section.index("kernel_clock:"):]
    assert "\n  realtime_minus_monotonic_ns=" in kernel_clock
    assert "\n  adjtimex_state=" in kernel_clock
    assert "\n  adjtimex_tai_s=" in kernel_clock


def test_option_k_skips_the_kernel_clock_and_runs_no_clock_sampler(
        sysroot, tmp_path):
    # Arrange: a python3 that leaves a mark if anything starts it
    mark = tmp_path / "python3_started"
    write_fake(tmp_path, "python3",
               f"#!/usr/bin/env bash\necho \"$*\" >> {mark}\nexit 0\n")

    # Act
    result = run_report(sysroot, "-k")

    # Assert
    time_section = section(result.stdout, "time")
    assert "kernel_clock: (skipped, -k)" in time_section
    assert "realtime_minus_monotonic_ns=" not in time_section
    assert not mark.exists() or "clock_sampler.py" not in mark.read_text()


def test_time_section_lists_the_current_frequency_of_every_cpu(sysroot):
    cpu_dir = sysroot / "sys/devices/system/cpu"
    write(cpu_dir / "cpu0/cpufreq/scaling_cur_freq", "1500000\n")
    write(cpu_dir / "cpu3/cpufreq/scaling_cur_freq", "2400000\n")

    time_section = section(run_report(sysroot).stdout, "time")

    assert ("scaling_cur_freq_khz:\n  cpu0 1500000\n  cpu3 2400000\n"
            in time_section)


def test_time_section_reports_missing_frequency_files(sysroot):
    time_section = section(run_report(sysroot).stdout, "time")

    assert "scaling_cur_freq_khz:\n  (not available)\n" in time_section


def test_time_section_reads_the_temperature_of_a_preferred_zone_only(
        sysroot):
    thermal = sysroot / "sys/class/thermal"
    write(thermal / "thermal_zone0/type", "acpitz\n")
    write(thermal / "thermal_zone0/temp", "27800\n")
    write(thermal / "thermal_zone1/type", "cpu-thermal\n")
    write(thermal / "thermal_zone1/temp", "52300\n")
    write(thermal / "thermal_zone2/type", "x86_pkg_temp\n")

    time_section = section(run_report(sysroot).stdout, "time")

    assert ("thermal_zones:\n"
            "  thermal_zone0 type=acpitz temp_mc=(not read)\n"
            "  thermal_zone1 type=cpu-thermal temp_mc=52300\n"
            "  thermal_zone2 type=x86_pkg_temp temp_mc=(not available)\n"
            ) in time_section
    assert "27800" not in time_section


def test_time_section_reports_no_thermal_zone(sysroot):
    time_section = section(run_report(sysroot).stdout, "time")

    assert "thermal_zones:\n  (not available)" in time_section
