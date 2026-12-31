# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""run_case.sh stops only the process it started, not a later one with its PID."""

import re
import subprocess
import sys
from pathlib import Path

import pytest

RUN_CASE = Path(__file__).resolve().parents[1] / "perf" / "run_case.sh"
# Field 2 of the real file can hold spaces and brackets.
STAT = "42 (tt) p 0) S " + " ".join(str(n) for n in range(4, 22)) + " {start} 23 24\n"


def alive(pidfile, proc="/proc"):
    text = RUN_CASE.read_text()
    functions = [re.search(rf"^{name}\(\) {{.*?^}}$", text, re.M | re.S).group(0)
                 for name in ("start_time", "alive")]
    script = "set -u\n" + "\n".join(functions).replace("/proc/", f"{proc}/")
    return subprocess.run(["bash", "-c", script + '\nalive "$1"', "-",
                           str(pidfile)], check=False).returncode == 0


@pytest.mark.parametrize("pid, recorded, running, expected", [
    ("42", "777", "777", True),
    ("42", "777", "778", False),   # the PID was given to a later process
    ("42", "777", None, False),    # the process is gone
    ("42", None, "777", False),
    ("42", None, None, False),
    ("", "777", "777", False),
    (None, "777", "777", False),
])
def test_alive(tmp_path, pid, recorded, running, expected):
    pidfile = tmp_path / "n.pid"
    if pid is not None:
        pidfile.write_text(pid + "\n")
    if recorded is not None:
        (tmp_path / "n.pid.start").write_text(recorded + "\n")
    if running is not None:
        (tmp_path / "proc" / "42").mkdir(parents=True)
        (tmp_path / "proc" / "42" / "stat").write_text(
            STAT.format(start=running))
    assert alive(pidfile, tmp_path / "proc") is expected


@pytest.mark.skipif(sys.platform != "linux", reason="needs /proc")
def test_alive_follows_a_real_process_across_exec(tmp_path):
    pidfile = tmp_path / "x.pid"
    process = subprocess.Popen(
        ["sh", "-c", "cut -d' ' -f22 /proc/$$/stat > \"$0.start\"; "
         "echo $$ > \"$0\"; echo ready; exec sleep 30", str(pidfile)],
        stdout=subprocess.PIPE)
    try:
        assert process.stdout.readline() == b"ready\n"
        assert alive(pidfile)
    finally:
        process.kill()
        process.wait()
    assert not alive(pidfile)
