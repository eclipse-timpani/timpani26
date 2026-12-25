# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/r_case_deps.py: the record of what
the case runner takes from the machine, built by real_deps() for a target.
Nothing here runs as root or touches /proc.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import sys
from pathlib import Path

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import r_case_deps  # noqa: E402  (path set above)
import r_config  # noqa: E402
import r_precheck_sys  # noqa: E402


def test_real_deps_uses_real_roots_and_the_sudo_users_ids(tmp_path):
    # Act
    deps = r_case_deps.real_deps({"SUDO_UID": "1000", "SUDO_GID": "1001",
                                  "SUDO_USER": "op", "PATH": "/bin"},
                                 tmp_path)

    # Assert
    assert deps.roots == r_config.Roots.real()
    assert deps.sudo_ids == (1000, 1001)
    assert deps.sudo_user == "op"
    assert deps.home == tmp_path
    assert deps.stdbuf == ("stdbuf", "-oL", "-eL")
    assert deps.config is r_config.DEFAULT_CONFIG
    assert deps.scan_ours is r_precheck_sys.our_processes
    assert deps.allow_sigkill_n is r_config.ALLOW_SIGKILL_TIMPANI_N
    assert deps.base_env["PATH"] == "/bin"
    assert deps.self_dir == Path(r_case_deps.__file__).resolve().parent


def test_sudo_ids_are_none_without_numbers():
    assert r_case_deps.sudo_ids_from({}) is None
    assert r_case_deps.sudo_ids_from({"SUDO_UID": "x",
                                      "SUDO_GID": "1"}) is None


def test_place_prefix_calls_the_exec_wrapper_with_kernel_cpu_list(tmp_path):
    prefix = r_case_deps.place_prefix_for("/usr/bin/python3", tmp_path)
    assert prefix(Path("/cg/t26r/cgroup.procs"), frozenset({30, 31})) == (
        "/usr/bin/python3", str(tmp_path / "r_place_exec.py"), "--procs",
        "/cg/t26r/cgroup.procs", "--cpus", "30-31", "--")


def test_probe_venv_reports_status_and_version(tmp_path):
    script = tmp_path / "python3"
    script.write_text(f"#!{sys.executable}\nprint('1.86.0')\n")
    script.chmod(0o755)
    assert r_case_deps.probe_venv(script, 10) == \
        r_case_deps.ProbeResult(0, "1.86.0")


def test_probe_venv_gives_minus_1_when_the_interpreter_is_missing(tmp_path):
    result = r_case_deps.probe_venv(tmp_path / "none", 10)
    assert result.status == r_case_deps.PROBE_FAILED


def test_affinity_calls_raise_oserror_where_the_os_lacks_them(monkeypatch):
    monkeypatch.delattr(os, "sched_setaffinity", raising=False)
    monkeypatch.delattr(os, "sched_getaffinity", raising=False)
    for call in (lambda: r_case_deps.set_affinity(0, frozenset({1})),
                 lambda: r_case_deps.get_affinity(0)):
        try:
            call()
        except OSError:
            continue
        raise AssertionError("no OSError")


def test_real_deps_base_env_stops_python_children_writing_bytecode(tmp_path):
    # Act
    deps = r_case_deps.real_deps({"SUDO_UID": "1000", "SUDO_GID": "1001",
                                  "PATH": "/bin"}, tmp_path)

    # Assert
    assert deps.base_env["PYTHONDONTWRITEBYTECODE"] == "1"
