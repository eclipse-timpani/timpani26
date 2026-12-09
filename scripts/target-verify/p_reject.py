#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Rejects of timpani-o for event-driven workloads (feature 008 P1). Starts
timpani-o with the node file of the device, sends the workload files of
STEPS one after the other with src/scripts/mock_pullpiri.py, and prints one
line per file: the exit status of the sender and the reason code that
timpani-o logged for it ("Workload rejected: reason=<CODE> workload=<id>
..." of the P1 tree, or "accepted" for "Successfully scheduled workload
'<id>'"). It stops timpani-o at the end. Not a runner case: no timpani-n,
no application, no cgroup.

    step=<k> file=<file> workload=<id> mock_exit=<n> reason=<CODE|accepted|
        none> expected=<...> result=pass|fail
    kept|not_kept|kept_unknown workload=verify_wl_cbs evidence=<...>
    p_reject_done steps=<n> pass=<n> fail=<n> kept=yes|no|unknown
        o_log=<path>

How the kept line is known from outside: step 4 sends wl_over_util.yaml as
an update of the accepted workload (expected UTIL_EXCEEDED). timpani-o
keeps the previous entry on such a reject; no request reads its stored
state, so step 5 sends wl_kept_probe.yaml, the same task name under another
workload_id. timpani-o refuses a name that another stored workload uses on
the node (PARAM_INVALID, detail "task name already used by workload
'verify_wl_cbs'"): that reject is the evidence that the entry is still
stored ("kept"). If the probe is accepted, the entry was lost ("not_kept").

THIS TOOL CHANGES THE SYSTEM while it runs: it starts timpani-o (TCP ports
50052 and 50060). Stop every other timpani-o first. It writes only into
--out-dir, which must not exist.

Usage:
    p_reject.py --device <a|b1|b2> --out-dir DIR [--home DIR]

--home defaults to the home of the user who called sudo, else $HOME; the
programs are taken from $HOME/t26s2 as by the runner (build/o/timpani-o,
src/scripts/mock_pullpiri.py, the venv Python, tools/.../r_data).

Exit status: 0 every file as expected and kept, 1 otherwise, 2 usage,
3 timpani-o did not start or a program is missing.
"""

from __future__ import annotations

import argparse
import os
import pwd
import re
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Mapping, Optional, Sequence, Tuple

from r_case_ready import O_LINES, has_all
from r_config import (BUILD_O, CBS_WORKLOAD_ID, DEFAULT_CONFIG, LOCAL_HOST,
                      PORT_SCHEDINFO, PORT_SINK, Paths, paths_for)

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_USAGE = 2
EXIT_SETUP = 3
O_READY_S = 20.0
O_STOP_S = 10.0
MOCK_S = 30.0
REASON_WAIT_S = 3.0
POLL_S = 0.1
ACCEPTED = "accepted"
NONE = "none"
PROBE_FILE = "wl_kept_probe.yaml"
NAME_IN_USE = "task name already used by workload '{}'"
STDBUF = ("stdbuf", "-oL", "-eL")
REJECT_RE = re.compile(r"Workload rejected: reason=(\S+) workload=(\S+) ")
ACCEPT_RE = re.compile(r"Successfully scheduled workload '([^']+)'")
WORKLOAD_RE = re.compile(r"workload_id:\s*(\S+)")


@dataclass(frozen=True)
class Step:
    file: str
    expected: str


STEPS = (Step("wl_bad_deadline.yaml", "PARAM_INVALID"),
         Step("wl_over_util.yaml", "UTIL_EXCEEDED"),
         Step("wl_l2only.yaml", ACCEPTED),
         Step("wl_over_util.yaml", "UTIL_EXCEEDED"),   # update, kept
         Step(PROBE_FILE, "PARAM_INVALID"))


@dataclass(frozen=True)
class Outcome:
    reason: str            # reason code, ACCEPTED or NONE
    line: str


@dataclass(frozen=True)
class Programs:
    o_argv: Tuple[str, ...]
    mock_argv: Tuple[str, ...]
    data_dir: Path


# ---------------------------------------------------------------- reading

def outcome_of(lines: Sequence[str], workload: str) -> Optional[Outcome]:
    """The first reject or success line of the workload, None if none."""
    for line in lines:
        reject = REJECT_RE.search(line)
        if reject is not None and reject.group(2) == workload:
            return Outcome(reject.group(1), line)
        accept = ACCEPT_RE.search(line)
        if accept is not None and accept.group(1) == workload:
            return Outcome(ACCEPTED, line)
    return None


def kept_line(probe: Outcome) -> Tuple[str, str]:
    """(yes|no|unknown, the kept line) from the outcome of the probe."""
    head = f"workload={CBS_WORKLOAD_ID} evidence="
    if probe.reason == ACCEPTED:
        return "no", f"not_kept {head}probe_accepted"
    if NAME_IN_USE.format(CBS_WORKLOAD_ID) in probe.line:
        return "yes", f"kept {head}probe_rejected_name_in_use"
    return "unknown", f"kept_unknown {head}probe_reason_{probe.reason}"


def workload_of(path: Path) -> str:
    match = WORKLOAD_RE.search(path.read_text())
    return match.group(1) if match else NONE


def _log_lines(path: Path, offset: int) -> List[str]:
    try:
        with open(path, "rb") as source:
            source.seek(offset)
            data = source.read()
    except OSError:
        return []
    return data.decode("utf-8", errors="replace").splitlines()


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


# ---------------------------------------------------------------- running

def start_o(programs: Programs, log: Path) -> subprocess.Popen:
    with open(log, "ab") as out:
        return subprocess.Popen(programs.o_argv, stdout=out,
                                stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL,
                                start_new_session=True)


def wait_o_ready(process: subprocess.Popen, log: Path) -> Optional[str]:
    deadline = time.monotonic() + O_READY_S
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return f"exited status={process.returncode}"
        if has_all(_log_lines(log, 0), O_LINES):
            return None
        time.sleep(POLL_S)
    return "timeout"


def stop_o(process: subprocess.Popen) -> None:
    """SIGTERM (timpani-o has no handler, as in the runner), then
    SIGKILL; always waits, so nothing is left."""
    if process.poll() is None:
        process.send_signal(signal.SIGTERM)
    try:
        process.wait(timeout=O_STOP_S)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def send(programs: Programs, step: Step, out: Path) -> int:
    argv = programs.mock_argv + (str(programs.data_dir / step.file),)
    with open(out, "wb") as log:
        try:
            return subprocess.run(argv, stdout=log, stderr=subprocess.STDOUT,
                                  stdin=subprocess.DEVNULL,
                                  timeout=MOCK_S).returncode
        except subprocess.TimeoutExpired:
            return -signal.SIGKILL


def wait_outcome(log: Path, offset: int, workload: str) -> Outcome:
    deadline = time.monotonic() + REASON_WAIT_S
    while True:
        found = outcome_of(_log_lines(log, offset), workload)
        if found is not None or time.monotonic() >= deadline:
            return found or Outcome(NONE, "")
        time.sleep(POLL_S)


def run_step(programs: Programs, out_dir: Path, index: int, step: Step
             ) -> Tuple[bool, Outcome]:
    log = out_dir / "o.log"
    workload = workload_of(programs.data_dir / step.file)
    offset = _size(log)
    status = send(programs, step, out_dir / f"mock_{index}.log")
    outcome = wait_outcome(log, offset, workload)
    ok = outcome.reason == step.expected and \
        (status == 0) == (step.expected == ACCEPTED)
    print(f"step={index} file={step.file} workload={workload} "
          f"mock_exit={status} reason={outcome.reason} "
          f"expected={step.expected} result={'pass' if ok else 'fail'}",
          flush=True)
    return ok, outcome


def run_steps(programs: Programs, out_dir: Path) -> int:
    results = [run_step(programs, out_dir, index, step)
               for index, step in enumerate(STEPS, start=1)]
    kept, line = kept_line(results[-1][1])
    print(line, flush=True)
    passed = sum(1 for ok, _ in results if ok)
    print(f"p_reject_done steps={len(results)} pass={passed} "
          f"fail={len(results) - passed} kept={kept} "
          f"o_log={out_dir / 'o.log'}", flush=True)
    return EXIT_PASS if passed == len(results) and kept == "yes" \
        else EXIT_FAIL


def run(programs: Programs, out_dir: Path) -> int:
    log = out_dir / "o.log"
    process = start_o(programs, log)
    try:
        detail = wait_o_ready(process, log)
        if detail is not None:
            print(f"p_reject_done error=timpani-o not ready ({detail}) "
                  f"o_log={log}", flush=True)
            return EXIT_SETUP
        return run_steps(programs, out_dir)
    finally:
        stop_o(process)


# ------------------------------------------------------------------ main

def programs_for(paths: Paths, node_file: str) -> Programs:
    stdbuf = STDBUF if shutil.which(STDBUF[0]) else ()
    o_argv = stdbuf + (str(paths.build / BUILD_O / "timpani-o"), "-c",
                       str(paths.data_dir / node_file), "-f", LOCAL_HOST,
                       "-p", str(PORT_SINK))
    mock_argv = (str(paths.venv_py), "-u",
                 str(paths.src / "scripts" / "mock_pullpiri.py"), "--host",
                 LOCAL_HOST, "--port", str(PORT_SCHEDINFO), "--config")
    return Programs(o_argv, mock_argv, paths.data_dir)


def missing_files(paths: Paths, node_file: str) -> List[Path]:
    needed = [paths.build / BUILD_O / "timpani-o", paths.venv_py,
              paths.src / "scripts" / "mock_pullpiri.py",
              paths.data_dir / node_file]
    needed += [paths.data_dir / step.file for step in STEPS]
    return [path for path in needed if not path.exists()]


def default_home(environ: Mapping[str, str]) -> Path:
    user = environ.get("SUDO_USER")
    try:
        return Path(pwd.getpwnam(user).pw_dir) if user else Path.home()
    except KeyError:
        return Path.home()


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Send the P1 reject workloads to a new timpani-o.")
    parser.add_argument("--device", required=True,
                        choices=sorted(DEFAULT_CONFIG.devices))
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--home", type=Path)
    try:
        args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    except SystemExit as stop:
        return EXIT_PASS if stop.code == 0 else EXIT_USAGE
    if args.out_dir.exists():
        print(f"error: {args.out_dir} exists", file=sys.stderr)
        return EXIT_USAGE
    paths = paths_for(args.home or default_home(os.environ))
    node_file = DEFAULT_CONFIG.devices[args.device].node_file
    missing = missing_files(paths, node_file)
    if missing:
        print("error: missing " + ", ".join(map(str, missing)),
              file=sys.stderr)
        return EXIT_SETUP
    args.out_dir.mkdir(parents=True)
    return run(programs_for(paths, node_file), args.out_dir)


if __name__ == "__main__":
    sys.exit(main())
