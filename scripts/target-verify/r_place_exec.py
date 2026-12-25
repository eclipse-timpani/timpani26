#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Exec wrapper of the bundle R runner: join a cgroup, set the CPU affinity,
then exec a program (runner.md 3.3, deviation 1).

The runner starts the example applications through this script instead of
a preexec_fn, because preexec_fn is not safe while the runner has threads.
The wrapper writes its own PID into the cgroup.procs file, sets its
affinity and execs, so the program keeps the PID, cgroup and affinity.

Usage:
    r_place_exec.py --procs <cgroup.procs> --cpus <cpu list>
                    -- <program> [args...]

Exit status (only when the exec does not happen): 126 the process could not
be placed, 127 the exec failed, 2 usage error.
"""

from __future__ import annotations

import argparse
import errno
import os
import sys
from pathlib import Path
from typing import FrozenSet, List, Optional, Sequence, Tuple

from r_place_cpus import join_and_pin, parse_cpu_list

EXIT_USAGE = 2
EXIT_CANNOT_PLACE = 126
EXIT_EXEC_FAILED = 127
SEPARATOR = "--"


def write_procs(path: Path, text: str) -> None:
    """Write without creating: cgroup.procs always exists in a cgroup."""
    fd = os.open(path, os.O_WRONLY)
    try:
        os.write(fd, text.encode())
    finally:
        os.close(fd)


def set_affinity(pid: int, cpus: FrozenSet[int]) -> None:
    if not hasattr(os, "sched_setaffinity"):
        raise OSError(errno.ENOSYS, "sched_setaffinity is not available")
    os.sched_setaffinity(pid, cpus)


def parse_args(argv: Sequence[str]
               ) -> Tuple[Path, FrozenSet[int], List[str]]:
    parser = argparse.ArgumentParser(
        description="Join a cgroup, set the CPU affinity, exec a program.",
        usage="%(prog)s --procs FILE --cpus LIST -- PROGRAM [ARGS...]")
    parser.add_argument("--procs", required=True, type=Path)
    parser.add_argument("--cpus", required=True)
    if SEPARATOR not in argv:
        parser.parse_args(argv)
        parser.error(f"missing '{SEPARATOR} PROGRAM'")
    split = list(argv).index(SEPARATOR)
    args = parser.parse_args(argv[:split])
    command = list(argv[split + 1:])
    if not command:
        parser.error("missing PROGRAM")
    try:
        cpus = parse_cpu_list(args.cpus)
    except ValueError as exc:
        parser.error(str(exc))
    if not cpus:
        parser.error("--cpus is empty")
    return args.procs, cpus, command


def fail(status: int, text: str) -> int:
    print(f"r_place_exec: error: {text}", file=sys.stderr)
    return status


def main(argv: Optional[Sequence[str]] = None) -> int:
    procs, cpus, command = parse_args(
        sys.argv[1:] if argv is None else argv)
    try:
        join_and_pin(procs, cpus, os.getpid(), write_procs, set_affinity)
    except OSError as exc:
        return fail(EXIT_CANNOT_PLACE, f"cannot place: {exc}")
    try:
        os.execvp(command[0], command)
    except OSError as exc:
        return fail(EXIT_EXEC_FAILED, f"cannot exec {command[0]}: {exc}")
    return EXIT_EXEC_FAILED         # not reached: execvp returns only by error


if __name__ == "__main__":
    sys.exit(main())
