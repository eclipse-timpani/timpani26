# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Read-only probes of the machine for the bundle R runner (runner.md 4.1-4.2):
small files, listening ports, our processes, thread names, CMake caches and
the git HEAD of the source tree.

Every function takes the root it reads (proc root, file or directory) as a
parameter, so the tests give a fake tree. Formats (Linux, proc(5)):
- /proc/net/tcp, tcp6, udp, udp6: a header line, then rows whose
  whitespace-separated field 2 is "<hex address>:<hex port>" and field 4
  the state in hex (0A = LISTEN). The files are per network namespace; the
  runner runs in the initial one. A missing file has no rows (tcp6 and
  udp6 do not exist without IPv6).
- /proc/<pid>/cmdline: the arguments, each ended by NUL; empty for kernel
  threads.
A pid or file that vanishes during a scan is skipped.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import (Dict, FrozenSet, Iterable, List, Mapping, Optional,
                    Sequence, Tuple)

from r_config import OUR_BINARIES, OUR_SCRIPTS
from r_place_proc import list_pids, list_tids, read_comm

TCP_FILES = ("tcp", "tcp6")
UDP_FILES = ("udp", "udp6")
TCP_LISTEN = "0A"
NET_LOCAL_FIELD = 1
NET_STATE_FIELD = 3
NET_MIN_FIELDS = 4
HEX = 16
PYTHON_RE = re.compile(r"^python[0-9.]*$")
OPTION_PREFIX = "-"


def read_word(path: Path) -> Optional[str]:
    """First word of a file; "" for an empty file; None if unreadable."""
    try:
        words = path.read_text(errors="replace").split()
    except OSError:
        return None
    return words[0] if words else ""


def read_line(path: Path) -> Optional[str]:
    """First line without surrounding spaces; None if unreadable."""
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError:
        return None
    return lines[0].strip() if lines else ""


def _net_rows(proc: Path, names: Sequence[str]) -> List[List[str]]:
    rows: List[List[str]] = []
    for name in names:
        try:
            lines = (proc / "net" / name).read_text().splitlines()[1:]
        except OSError:
            continue
        rows.extend(fields for fields in (line.split() for line in lines)
                    if len(fields) >= NET_MIN_FIELDS)
    return rows


def _local_port(fields: Sequence[str]) -> int:
    return int(fields[NET_LOCAL_FIELD].rsplit(":", 1)[1], HEX)


def listening_tcp_ports(proc: Path) -> FrozenSet[int]:
    return frozenset(_local_port(fields)
                     for fields in _net_rows(proc, TCP_FILES)
                     if fields[NET_STATE_FIELD].upper() == TCP_LISTEN)


def bound_udp_ports(proc: Path) -> FrozenSet[int]:
    return frozenset(_local_port(fields)
                     for fields in _net_rows(proc, UDP_FILES))


def _cmdline(proc: Path, pid: int) -> Tuple[str, ...]:
    try:
        raw = (proc / str(pid) / "cmdline").read_bytes()
    except OSError:
        return ()
    return tuple(arg.decode(errors="replace")
                 for arg in raw.split(b"\0") if arg)


def _basename(arg: str) -> str:
    return arg.rsplit("/", 1)[-1]


def match_ours(argv: Sequence[str]) -> Optional[str]:
    """Name of our program in argv, or None (precheck 9 matcher).

    argv[0] is one of our binaries, or a python interpreter whose first
    argument that is not an option is one of our scripts.
    """
    if not argv:
        return None
    program = _basename(argv[0])
    if program in OUR_BINARIES:
        return program
    if not PYTHON_RE.match(program):
        return None
    script = next((arg for arg in argv[1:]
                   if not arg.startswith(OPTION_PREFIX)), None)
    if script is not None and _basename(script) in OUR_SCRIPTS:
        return _basename(script)
    return None


def our_processes(proc: Path) -> Tuple[Tuple[str, int], ...]:
    """(name, pid) of every process of ours, by pid."""
    found: List[Tuple[str, int]] = []
    for pid in list_pids(proc):
        name = match_ours(_cmdline(proc, pid))
        if name is not None:
            found.append((name, pid))
    return tuple(found)


def threads_named(proc: Path,
                  names: Iterable[str]) -> Tuple[Tuple[str, int, int], ...]:
    """(comm, pid, tid) of every thread whose comm is one of names."""
    wanted = frozenset(names)
    found: List[Tuple[str, int, int]] = []
    for pid in list_pids(proc):
        for tid in list_tids(proc, pid):
            comm = read_comm(proc / str(pid) / "task" / str(tid))
            if comm in wanted:
                found.append((comm, pid, tid))
    return tuple(found)


def read_cmake_cache(path: Path,
                     keys: Iterable[str]) -> Optional[Mapping[str, str]]:
    """Values of the requested "NAME:TYPE" keys found in a CMakeCache.txt;
    None if the file cannot be read."""
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError:
        return None
    wanted = frozenset(keys)
    values: Dict[str, str] = {}
    for line in lines:
        key, sep, value = line.partition("=")
        if sep and key in wanted:
            values[key] = value
    return values


def read_git_head(repo: Path) -> Optional[str]:
    """First line of <repo>/.git/HEAD (a detached checkout: the commit)."""
    return read_line(repo / ".git" / "HEAD")
