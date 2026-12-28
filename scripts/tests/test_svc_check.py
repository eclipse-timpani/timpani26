# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Tests for scripts/target-verify/svc_check.py (with svc_unit.py and
svc_precheck.py): timpani-n under a runtime copy of its systemd unit.

The fake world of scripts/tests/r_fakes gives /proc, /sys, the t26s2 tree,
timpani-o and mock_pullpiri; FakeSystemd below plays systemctl, journalctl
and ldd, and with them the unit: its /proc entry, its cgroup, its journal
and its answers to timpani-o. The unit file is the real one of this
repository. What the real systemd and kernel do is not covered here.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import dataclasses
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = Path(TESTS_DIR).parent.parent
sys.path.insert(0, os.path.join(TESTS_DIR, "r_fakes"))

import world as fw  # noqa: E402  (path set above)

import svc_check  # noqa: E402  (target-verify is on the path through world)
import svc_precheck  # noqa: E402
import svc_unit as su  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX")

UNIT_SOURCE = REPO_DIR / "timpani-n" / "timpani-n.service"
CONF_SOURCE = REPO_DIR / "timpani-n" / "timpani-n.conf"
GROUP = f"system.slice/{su.UNIT}"
FIRST_PID = 990001
MEMORY_MAX = 512 * 1024 * 1024
MIB = 1024 * 1024
CAPS = "0000008001a04000"
LIMITS = ("Limit                     Soft Limit           Hard Limit"
          "           Units     \n"
          "Max stack size            8388608              unlimited"
          "            bytes     \n"
          "Max locked memory         8388608              8388608"
          "              bytes     \n")
OK = svc_precheck.CommandResult(0, "", "")


class FakeSystemd:
    """One unit. Modes: start_fails, no_lock, crash_loop, never_connects,
    oom, no_table, table_fails, no_memcg, no_limit, limit_hit, tasks_full,
    stop_hangs, exits_1, reload_fails, bpf_refused (lock line, then the
    daemon ends, again and again), copy_fails, home_library, no_journal,
    show_drops (systemctl show without an answer now and then),
    isolation_lost, isolation_lost_late. signal_at names a command word, or
    "window", at which the tool gets signal_number."""

    def __init__(self, world, unit_dir, install_dir, modes=(),
                 signal_at="", signal_number=signal.SIGTERM):
        self.world, self.unit_file = world, unit_dir / su.UNIT
        self.install_dir, self.modes = install_dir, modes
        self.signal_at, self.signal_number = signal_at, signal_number
        self.pid = 0
        self.active, self.sub, self.result = "inactive", "dead", "success"
        self.code, self.exit_status, self.restarts = "0", "0", 0
        self.shows_after_table = self.show_calls = 0
        self.journal, self.calls, self.seen_unit = [], [], None

    # ---------------------------------------------------------- commands
    def __call__(self, argv, limit_s):
        self.calls.append(tuple(argv))
        word = argv[1] if argv[0] == "systemctl" else Path(argv[0]).name
        if word == self.signal_at:
            self.interrupt()
        action = {"show": self.show, "start": self.start, "stop": self.stop,
                  "kill": self.kill, "journalctl": self.read_journal,
                  "daemon-reload": self.reload,
                  "reset-failed": lambda _: OK,
                  "ldd": self.ldd, "timpani-n": self.version}.get(word)
        return self.program(argv, limit_s) if action is None \
            else action(argv)

    def interrupt(self):
        self.signal_at = ""
        os.kill(os.getpid(), self.signal_number)

    def program(self, argv, limit_s):
        """mock_pullpiri: the fake program of the world."""
        done = subprocess.run(argv, env=fw.make_deps(self.world).base_env,
                              capture_output=True, text=True,
                              timeout=limit_s, check=False)
        return svc_precheck.CommandResult(done.returncode, done.stdout,
                                          done.stderr)

    def ldd(self, _):
        place = self.world.paths.home if "home_library" in self.modes \
            else "/lib"
        return svc_precheck.CommandResult(
            0, f"\tlibgrpc.so => {place}/libgrpc.so (0x1)\n", "")

    def version(self, argv):
        assert argv[1:] == ("-V",)
        if "copy_fails" in self.modes:
            return svc_precheck.CommandResult(126, "", "Permission denied")
        return svc_precheck.CommandResult(
            0, "timpani-n version 1.0.0\n  Git commit: 44ef9fe\n", "")

    def lose_isolation(self):
        fw.write(self.world.roots.cgroup / "cpuset.cpus.isolated", "\n")

    def reload(self, _):
        if "isolation_lost" in self.modes:
            self.lose_isolation()
        return svc_precheck.CommandResult(1, "", "refused") \
            if "reload_fails" in self.modes else OK

    def read_journal(self, _):
        if "no_journal" in self.modes:
            return svc_precheck.CommandResult(0, "-- No entries --\n", "")
        text = "".join(f"1.5 {line}\n" for line in self.journal)
        return svc_precheck.CommandResult(0, text, "")

    def start(self, _):
        self.seen_unit = self.unit_file.read_text()
        assert (self.install_dir / su.PROGRAM).stat().st_mode & 0o111
        if "start_fails" in self.modes:
            self.fail("resources", "226")
            return svc_precheck.CommandResult(1, "", "Job failed")
        if "bpf_refused" in self.modes:
            self.journal += ["timpani-n[1]: " + su.LOCK_LINE,
                             "timpani-n[1]: Failed to load BPF programs."]
            self.active, self.sub = "activating", "auto-restart"
            self.result, self.code, self.exit_status = "exit-code", "1", "1"
            return OK
        if "crash_loop" in self.modes:
            self.journal.append(su.LOCK_FAILED + "Operation not permitted")
            self.active, self.sub = "activating", "auto-restart"
            self.result, self.code, self.exit_status = "exit-code", "1", "1"
            return OK
        self.run_process()
        return OK

    def stop(self, _):
        if "stop_hangs" in self.modes and self.pid:
            return svc_precheck.CommandResult(124, "", "no end")
        if "isolation_lost_late" in self.modes:
            self.lose_isolation()
        if self.pid:
            self.end_process()
            if "exits_1" in self.modes:
                self.fail("exit-code", "1")
            else:                       # dropped by systemd: defaults
                self.journal.append("timpani-n[1]: " + su.SHUTDOWN_LINE)
                self.journal.append(
                    "timpani-n[1]: [main] Backup replenisher stats: "
                    "running=1 runs=0 kicks=0 failed=0 slowed_down=0")
                self.active, self.sub = "inactive", "dead"
                self.result, self.code, self.exit_status = \
                    "success", "0", "0"
        elif self.active != "failed":
            self.active, self.sub = "inactive", "dead"
        return OK

    def kill(self, _):
        self.modes = tuple(m for m in self.modes if m != "stop_hangs")
        self.end_process()
        self.fail("signal", "9")
        return OK

    def show(self, argv):
        self.show_calls += 1
        if "show_drops" in self.modes and self.pid and \
                self.show_calls % 9 in (0, 1):
            return svc_precheck.CommandResult(1, "", "Connection timed out")
        if self.pid:
            self.advance()
        if self.active == "activating":
            self.restarts += 1
            if self.restarts > 3:
                self.fail("exit-code", "1")
        values = {"LoadState": "loaded" if self.unit_file.exists()
                  else "not-found", "ActiveState": self.active,
                  "SubState": self.sub, "MainPID": self.pid,
                  "NRestarts": self.restarts, "Result": self.result,
                  "ExecMainCode": self.code,
                  "ExecMainStatus": self.exit_status,
                  "ControlGroup": f"/{GROUP}" if self.pid else ""}
        wanted = argv[argv.index("-p") + 1].split(",")
        return svc_precheck.CommandResult(
            0, "".join(f"{key}={values[key]}\n" for key in wanted), "")

    # ---------------------------------------------------------- the unit
    def fail(self, result, status):
        self.active, self.sub = "failed", "failed"
        self.result, self.code, self.exit_status = result, "1", status
        self.journal.append(f"{su.UNIT}: Failed with result '{result}'.")

    def advance(self):
        """What the unit does between two looks at it."""
        shared = self.world.shared
        if (shared / "injected").exists() and "no_table" not in self.modes:
            (shared / "applied_1").touch()
        if (shared / "injected").exists():
            self.shows_after_table += 1
        if self.shows_after_table == 5:
            if self.signal_at == "window":
                self.interrupt()
            if "oom" in self.modes:
                self.end_process()
                self.restarts += 1
                self.journal.append(
                    f"{su.UNIT}: Failed with result 'oom-kill'.")
                self.run_process()

    def run_process(self):
        self.pid = FIRST_PID + self.restarts
        self.active, self.sub = "active", "running"
        self.journal.append("timpani-n[1]: " + (
            su.LOCK_FAILED + "x" if "no_lock" in self.modes
            else su.LOCK_LINE))
        self.write_proc()
        self.write_cgroup()
        scx = self.world.roots.sys / "kernel" / "sched_ext"
        fw.write(scx / "state", "enabled\n")
        fw.write(scx / "root" / "ops", "timpani\n")
        (self.world.roots.shm / "timpani_evt").write_text("")
        if "never_connects" not in self.modes:
            (self.world.shared / "n_connected").touch()

    def write_proc(self):
        base = self.world.roots.proc / str(self.pid)
        fw.write(base / "cmdline", f"{self.install_dir}/timpani-n\0-n\0")
        fw.write(base / "status",
                 "Name:\ttimpani-n\nVmPeak:\t  900000 kB\n"
                 "VmLck:\t  200000 kB\nVmRSS:\t  210000 kB\n"
                 f"Threads:\t23\nCapBnd:\t{CAPS}\nCapEff:\t{CAPS}\n")
        fw.write(base / "limits", LIMITS)
        for tid, comm in ((self.pid, "timpani-n"), (self.pid + 500, "grpc")):
            task = base / "task" / str(tid)
            fw.write(task / "stat", fw.fakelib.stat_text(tid, comm, 0, 1, 50))
            fw.write(task / "comm", comm + "\n")

    def write_cgroup(self):
        base = self.world.roots.cgroup / GROUP
        tasks = 64 if "tasks_full" in self.modes else 24
        fw.write(base / "pids.current", f"{tasks}\n")
        fw.write(base / "pids.max", "64\n")
        fw.write(base / "pids.events", "max 0\n")
        if "no_memcg" in self.modes:
            return
        hits = 7 if "limit_hit" in self.modes else 0
        kills = 1 if "oom" in self.modes and self.restarts else 0
        fw.write(base / "memory.current", f"{250 * MIB}\n")
        fw.write(base / "memory.peak", f"{256 * MIB}\n")
        fw.write(base / "memory.max", "max\n" if "no_limit" in self.modes
                 else f"{MEMORY_MAX}\n")
        fw.write(base / "memory.events", f"low 0\nhigh 0\nmax {hits}\n"
                 f"oom {kills}\noom_kill {kills}\noom_group_kill 0\n")

    def end_process(self):
        shutil.rmtree(self.world.roots.proc / str(self.pid),
                      ignore_errors=True)
        shutil.rmtree(self.world.roots.cgroup / GROUP, ignore_errors=True)
        self.pid = 0
        scx = self.world.roots.sys / "kernel" / "sched_ext"
        fw.write(scx / "state", "disabled\n")
        shutil.rmtree(scx / "root", ignore_errors=True)
        if "oom" not in self.modes:
            (self.world.roots.shm / "timpani_evt").unlink(missing_ok=True)


class Bench:
    """A world, the fake systemd and one run of the tool."""

    def __init__(self, tmp_path):
        self.world = fw.build_world(tmp_path / "w", "", "b1")
        self.install_dir = self.world.base / "opt" / "t26svc"
        self.unit_dir = self.world.base / "run" / "systemd" / "system"
        self.install_dir.parent.mkdir()
        self.unit_dir.mkdir(parents=True)
        source = self.world.paths.src / "timpani-n"
        source.mkdir()
        shutil.copy(UNIT_SOURCE, source)
        shutil.copy(CONF_SOURCE, source)
        self.out = tmp_path / "out"
        self.systemd = None

    def run(self, *modes, world_mode="", signal_at="",
            signal_number=signal.SIGTERM, **overrides):
        self.world = dataclasses.replace(self.world, mode=world_mode)
        self.systemd = FakeSystemd(self.world, self.unit_dir,
                                   self.install_dir, modes, signal_at,
                                   signal_number)
        deps = svc_check.SvcDeps(
            fw.make_deps(self.world, **overrides), self.systemd,
            self.install_dir, self.unit_dir,
            svc_check.SvcLimits(window_s=0.3, sample_s=0.02))
        return svc_check.run_check(deps, "b1", self.out)

    def lines(self):
        return (self.out / "svc_result.txt").read_text().splitlines()

    def values(self):
        return dict(line.split("=", 1) for line in self.lines())

    def checks(self):
        return {key[len("check_svc_"):]: value
                for key, value in self.values().items()
                if key.startswith("check_svc_")}

    def assert_clean(self):
        assert not self.install_dir.exists()
        assert list(self.unit_dir.iterdir()) == []
        assert self.systemd.pid == 0
        assert not (self.world.roots.shm / "timpani_evt").exists()
        assert [p for p in self.world.roots.proc.glob("[0-9]*")] == []
        assert self.values()["svc_left"] == "none"
        assert self.values()["svc_cleanup"] == "done"


@pytest.fixture
def bench(tmp_path):
    before = {n: signal.getsignal(n) for n in (signal.SIGINT,
                                               signal.SIGTERM)}
    yield Bench(tmp_path)
    assert {n: signal.getsignal(n) for n in before} == before


ALL_CHECKS = {name[len("check_svc_"):] for name in su.CHECK_NAMES}


# -------------------------------------------------------------- good run

def test_good_run_passes_every_check_and_leaves_nothing(bench, capsys):
    code = bench.run()

    assert code == 0
    assert bench.checks() == {name: "pass" for name in ALL_CHECKS}
    assert bench.lines()[-1] == "result=completed"
    assert capsys.readouterr().out.splitlines() == bench.lines()
    bench.assert_clean()


def test_good_run_records_the_numbers(bench):
    bench.run()

    values = bench.values()
    expected = {"svc_memory_peak": str(256 * MIB),
                "svc_memory_max": str(MEMORY_MAX),
                "svc_memory_peak_percent": "50.0", "svc_pids_peak": "24",
                "svc_pids_max": "64", "svc_vmlck_peak_kb": "200000",
                "svc_vmrss_peak_kb": "210000", "svc_vmpeak_kb": "900000",
                "svc_threads_peak": "23", "svc_restarts": "0",
                "svc_cap_eff": CAPS, "svc_cap_eff_ipc_lock": "1",
                "svc_limit_stack": "8388608:unlimited",
                "svc_libs_under_home": "0", "svc_table_applied_ok": "1",
                "svc_after_stop_Result": "success",
                "svc_program_commit": "44ef9fe", "svc_trouble_lines": "0",
                "svc_samples_without_answer": "0",
                "svc_shm_while_running": "timpani_evt"}
    assert {key: values[key] for key in expected} == expected
    assert int(values["svc_window_samples"]) >= 2


def test_good_run_saves_the_files(bench):
    bench.run()

    names = {p.name for p in bench.out.iterdir()}
    assert names == {
        "svc_result.txt", "svc_samples.txt", "svc_threads.txt",
        "svc_limits.txt", "svc_ldd.txt", "svc_journal.txt",
        "svc_commands.txt", "o.log", "mock.log", su.UNIT, su.CONF,
        "unit.diff", "conf.diff"}
    threads = (bench.out / "svc_threads.txt").read_text().splitlines()
    assert threads[0] == (f"tid={FIRST_PID} policy=1 rt_priority=50 "
                          "name=timpani-n")
    assert su.LOCK_LINE in (bench.out / "svc_journal.txt").read_text()
    assert str(bench.world.paths.home) not in "".join(
        (bench.out / name).read_text() for name in names - {"o.log"})


def test_no_command_names_the_installed_unit(bench):
    bench.run()

    words = [word for call in bench.systemd.calls for word in call
             if word.endswith(".service")]
    assert words and set(words) == {"t26-timpani-n.service"}
    assert all("/etc" not in word for call in bench.systemd.calls
               for word in call)


def owned(bench):
    return {(Path(path).name, uid, gid)
            for path, uid, gid in bench.world.chowned}


def test_output_goes_to_the_user_who_called_sudo(bench):
    bench.run()

    assert {("out", *fw.SUDO_IDS), ("svc_result.txt", *fw.SUDO_IDS),
            ("svc_journal.txt", *fw.SUDO_IDS)} <= owned(bench)


# ------------------------------------------------- results of the unit

def test_start_that_fails_is_a_result_with_the_journal(bench):
    code = bench.run("start_fails")

    checks = bench.checks()
    assert code == 0 and bench.lines()[-1] == "result=completed"
    assert (checks["started"], checks["lock"], checks["no_restart"]) == \
        ("fail", "fail", "fail")
    assert (checks["table_applied"], checks["memory_fits"],
            checks["stop"]) == ("n/a", "n/a", "n/a")
    assert bench.values()["svc_failed_results"] == "resources"
    assert "Failed with result" in (bench.out /
                                    "svc_journal.txt").read_text()
    assert not (bench.out / "mock.log").exists()
    bench.assert_clean()


def test_crash_loop_ends_at_the_start_limit(bench):
    code = bench.run("crash_loop")

    checks, values = bench.checks(), bench.values()
    assert code == 0
    assert (checks["started"], checks["lock"], checks["no_restart"]) == \
        ("fail", "fail", "fail")
    assert values["svc_lock_failed_lines"] == "1"
    assert int(values["svc_restarts"]) >= 3
    bench.assert_clean()


def test_oom_kill_with_restart_fails_the_memory_checks(bench):
    code = bench.run("oom")

    checks, values = bench.checks(), bench.values()
    assert code == 0
    assert (checks["no_oom"], checks["memory_fits"],
            checks["no_restart"]) == ("fail", "fail", "fail")
    assert checks["started"] == "pass"
    assert values["svc_failed_results"] == "oom-kill"
    assert (values["svc_oom_kills"], values["svc_main_pids"]) == ("1", "2")
    assert values["svc_shm_left_by_unit"] == "timpani_evt"
    bench.assert_clean()


def test_bpf_refused_is_not_a_failed_lock_and_no_memory_result(bench):
    code = bench.run("bpf_refused")

    checks, values = bench.checks(), bench.values()
    assert code == 0
    assert (checks["started"], checks["lock"], checks["no_restart"]) == \
        ("fail", "pass", "fail")
    assert (checks["memory_fits"], checks["tasks_fit"]) == ("n/a", "n/a")
    assert int(values["svc_trouble_lines"]) >= 1
    bench.assert_clean()


def test_without_a_journal_what_needs_it_is_na(bench):
    code = bench.run("no_journal")

    checks, values = bench.checks(), bench.values()
    assert code == 0
    assert values["svc_journal_lines"] == "0"
    assert {name for name, word in checks.items() if word == "n/a"} == \
        {"lock", "no_oom", "stop"}
    assert set(checks.values()) == {"pass", "n/a"}


def test_missing_answer_of_systemctl_show_is_not_a_restart(bench):
    code = bench.run("show_drops")

    values = bench.values()
    assert code == 0
    assert int(values["svc_samples_without_answer"]) >= 1
    assert bench.checks() == {name: "pass" for name in ALL_CHECKS}


def test_unit_that_never_connects_is_not_started(bench):
    code = bench.run("never_connects")

    checks = bench.checks()
    assert code == 0
    assert (checks["memory_fits"], checks["tasks_fit"]) == ("n/a", "n/a")
    assert (checks["started"], checks["lock"], checks["stop"],
            checks["table_applied"]) == ("fail", "pass", "pass", "n/a")
    bench.assert_clean()


@pytest.mark.parametrize("mode", ["no_table", "table_fails"])
def test_table_not_applied_fails_only_that_check(bench, mode):
    code = bench.run(mode, world_mode=mode)

    checks = bench.checks()
    assert code == 0
    assert checks.pop("table_applied") == "fail"
    assert set(checks.values()) == {"pass"}
    bench.assert_clean()


@pytest.mark.parametrize("mode, check, word", [
    ("no_lock", "lock", "fail"), ("tasks_full", "tasks_fit", "fail"),
    ("limit_hit", "memory_fits", "fail"), ("exits_1", "stop", "fail"),
    ("no_limit", "memory_fits", "n/a")])
def test_one_wrong_thing_changes_only_its_check(bench, mode, check, word):
    code = bench.run(mode)

    checks = bench.checks()
    assert code == 0
    assert checks.pop(check) == word
    assert set(checks.values()) == {"pass"}
    bench.assert_clean()


def test_without_the_memory_controller_the_memory_checks_are_na(bench):
    bench.run("no_memcg")

    checks = bench.checks()
    assert (checks["memory_fits"], checks["no_oom"]) == ("n/a", "n/a")
    assert checks["tasks_fit"] == "pass"
    assert bench.values()["svc_memory_peak"] == "n/a"


def test_stop_that_hangs_ends_with_a_kill(bench):
    code = bench.run("stop_hangs")

    assert code == 0
    assert bench.checks()["stop"] == "fail"
    assert bench.values()["svc_stop_forced"] == "1"
    bench.assert_clean()


# ------------------------------------------------------ setup failures

@pytest.mark.parametrize("modes, world_mode, reason", [
    (("reload_fails",), "", "daemon_reload"),
    ((), "o_bad_config", "o"), ((), "mock_fails", "mock")])
def test_setup_failure_names_the_step_and_cleans_up(bench, modes,
                                                    world_mode, reason):
    code = bench.run(*modes, world_mode=world_mode)

    assert code == 1
    assert bench.lines()[-1] == f"result=setup_failed reason={reason}"
    assert set(bench.checks().values()) == {"n/a"}
    assert "setup_failed_detail" in bench.values()
    bench.assert_clean()


def test_changed_source_unit_is_refused_and_removed(bench):
    (bench.world.paths.src / "timpani-n" / "timpani-n.service").write_text(
        "[Service]\nExecStart=/usr/sbin/other\n")

    code = bench.run()

    assert code == 1
    assert bench.lines()[-1] == "result=setup_failed reason=install"
    bench.assert_clean()


def test_copy_failure_removes_the_half_made_directory(bench, monkeypatch):
    def full(_source, _target):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(svc_check.shutil, "copyfile", full)

    code = bench.run()

    assert code == 1
    assert bench.lines()[-1] == "result=setup_failed reason=install"
    bench.assert_clean()


@pytest.mark.parametrize("signal_number, word", [
    (signal.SIGTERM, "ldd"), (signal.SIGINT, "daemon-reload"),
    (signal.SIGTERM, "start"), (signal.SIGHUP, "window"),
    (signal.SIGINT, "window")])
def test_signal_at_any_point_cleans_up(bench, signal_number, word):
    code = bench.run(signal_at=word, signal_number=signal_number)

    assert code == 1
    assert bench.lines()[-1] == "result=setup_failed reason=interrupted"
    assert bench.values()["interrupted_by"] == \
        signal.Signals(signal_number).name
    assert set(bench.checks().values()) == {"n/a"}
    bench.assert_clean()


def test_signal_during_the_clean_up_does_not_cut_it(bench):
    code = bench.run(signal_at="stop")

    assert code == 0
    assert bench.lines()[-1] == "result=completed"
    assert bench.values()["late_signal"] == "SIGTERM"
    bench.assert_clean()


def test_foreign_file_in_the_install_dir_is_kept_and_reported(
        bench, monkeypatch):
    real = svc_check.stop_unit

    def stop_and_drop(run):
        real(run)
        (bench.install_dir / "foreign").write_text("")
    monkeypatch.setattr(svc_check, "CLEANUP", tuple(
        (name, stop_and_drop if name == "stop_unit" else action)
        for name, action in svc_check.CLEANUP))

    code = bench.run()

    assert code == 1
    assert (bench.install_dir / "foreign").exists()
    assert bench.values()["svc_cleanup"] == "partial:remove_install"
    assert str(bench.install_dir) in bench.values()["svc_left"]
    assert list(bench.unit_dir.iterdir()) == []


@pytest.mark.parametrize("mode, detail", [
    ("copy_fails", "does not run"), ("home_library", "under $HOME")])
def test_program_that_cannot_run_in_the_unit_is_no_result(bench, mode,
                                                          detail):
    code = bench.run(mode)

    assert code == 1
    assert bench.lines()[-1] == "result=setup_failed reason=copy"
    assert detail in bench.values()["setup_failed_detail"]
    assert bench.systemd.seen_unit is None
    bench.assert_clean()


def test_lost_cpu_isolation_stops_the_run_and_is_reported(bench):
    code = bench.run("isolation_lost")

    assert code == 1
    assert bench.lines()[-1] == "result=setup_failed reason=daemon_reload"
    assert bench.values()["svc_left"] == "cpu_isolation"
    assert bench.systemd.seen_unit is None


def test_cpu_isolation_lost_later_is_left_behind(bench):
    code = bench.run("isolation_lost_late")

    assert code == 1
    assert bench.lines()[-1] == "result=completed"
    assert bench.values()["svc_left"] == "cpu_isolation"


# ---------------------------------------------------------- pre-checks

def refused(bench):
    return [line.split("=", 1)[1].split()[0] for line in bench.lines()
            if line.startswith("precheck_failed=")]


def test_left_over_directory_is_refused_and_kept(bench):
    bench.install_dir.mkdir()

    code = bench.run()

    assert code == 3
    assert refused(bench) == ["left_over"]
    assert bench.lines()[-1] == "result=not_started"
    assert bench.install_dir.is_dir()
    assert {name for name, _, _ in owned(bench)} == \
        {"out", "svc_result.txt", "r.lock"}
    assert {call[1] for call in bench.systemd.calls} == {"show"}


def test_left_over_unit_is_refused(bench):
    (bench.unit_dir / su.UNIT).write_text("[Service]\n")

    assert bench.run() == 3
    assert refused(bench) == ["left_over"]
    assert (bench.unit_dir / su.UNIT).exists()


def test_refused_start_can_be_repeated_with_the_same_out(bench):
    bench.install_dir.mkdir()
    assert bench.run() == 3
    bench.install_dir.rmdir()

    assert bench.run() == 0
    assert bench.lines()[-1] == "result=completed"
    assert refused(bench) == []


def test_finished_run_is_never_overwritten(bench, capsys):
    bench.run()
    before = bench.lines()
    capsys.readouterr()

    assert bench.run() == 3
    assert bench.lines() == before
    assert "precheck_failed=out_dir" in capsys.readouterr().out


@pytest.mark.parametrize("change, check_id", [
    (lambda w: (w.roots.proc / "sys/kernel/osrelease").write_text("6.1\n"),
     "kernel_release"),
    (lambda w: (w.roots.sys / "kernel/sched_ext/state").write_text(
        "enabled\n"), "sched_ext_state"),
    (lambda w: fw.write(w.roots.proc / "77/cmdline",
                        "/usr/bin/timpani-n\0"), "our_process_running"),
    (lambda w: (w.roots.shm / "timpani_evt").write_text(""), "shm_exists"),
    (lambda w: (w.paths.build / "o/timpani-o").unlink(), "missing_file"),
    (lambda w: (w.paths.src / "scripts/schedinfo_pb2.py").unlink(),
     "missing_file"),
    (lambda w: (w.paths.build / "n-on-norm/timpani-n").chmod(0o644),
     "missing_file"),
    (lambda w: (w.paths.build / "n-on-norm/CMakeCache.txt").write_text(""),
     "build_config"),
    (lambda w: (w.paths.src / ".git/HEAD").write_text("0\n"),
     "source_commit")])
def test_each_precheck_refuses_without_a_change(bench, change, check_id):
    change(bench.world)

    assert bench.run() == 3
    assert refused(bench) == [check_id]
    assert not bench.install_dir.exists()


def test_not_root_missing_program_and_no_systemd_are_all_named(bench):
    bench.unit_dir.rmdir()

    code = bench.run(euid=1000, which=lambda name: None)

    assert code == 3
    assert refused(bench) == ["not_root", "missing_program", "no_systemd"]


def test_unused_builds_are_not_needed(bench):
    shutil.rmtree(bench.world.paths.example)

    assert bench.run() == 0


def test_main_without_sudo_is_not_started(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("SUDO_USER", raising=False)

    code = svc_check.main(["--device", "a", "--out", str(tmp_path / "o")])

    out = capsys.readouterr().out.splitlines()
    assert code == 3
    assert out[-1] == "result=not_started"
    assert any(line.startswith("precheck_failed=not_root") for line in out)


@pytest.mark.parametrize("argv", [[], ["--device", "zz", "--out", "x"]])
def test_usage_errors(argv, capsys):
    assert svc_check.main(argv) == 2
