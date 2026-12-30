# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Helpers of the fake programs used by the case-runner tests (runner.md 8).

A fake program writes its own entries into a fake /proc tree under
FAKE_ROOT (cmdline, one directory per thread with comm, stat, status,
schedstat and sched in the Linux formats of proc(5)), prints the lines the
real program prints, and coordinates with the other fakes through files in
FAKE_SHARED. FAKE_MODE is a comma list of behaviours. These variables are
read only by the fakes, never by production code.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import shutil
import signal
import sys
import time
from pathlib import Path
from typing import (Callable, Iterable, Iterator, List, Optional, Sequence,
                    Tuple)

FIELDS_AFTER_COMM = 50          # stat fields 3..52
FIELD_PROCESSOR = 39
FIELD_RT_PRIORITY = 40
FIELD_POLICY = 41
FIRST_FIELD = 3
POLL_S = 0.02


def root() -> Path:
    return Path(os.environ["FAKE_ROOT"])


def shared() -> Path:
    return Path(os.environ["FAKE_SHARED"])


def modes() -> Tuple[str, ...]:
    return tuple(m for m in os.environ.get("FAKE_MODE", "").split(",") if m)


def has(mode: str) -> bool:
    return mode in modes()


def proc() -> Path:
    return root() / "proc"


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


def say(text: str, stream=None) -> None:
    out = stream or sys.stdout
    out.write(text + "\n")
    out.flush()


def say_memory_locked(prefix: str, stream=None) -> None:
    """Mode mem_lock: the line of the source with PR #128 (main.cpp of
    timpani-n, memory_lock.h, evttask.c)."""
    if has("mem_lock"):
        say(f"{prefix} memory locked: mlockall(MCL_CURRENT | MCL_FUTURE)",
            stream)


def stat_text(tid: int, comm: str, last_cpu: int, policy: int = 0,
              rt_priority: int = 0) -> str:
    fields = ["0"] * FIELDS_AFTER_COMM
    fields[0] = "S"
    fields[FIELD_PROCESSOR - FIRST_FIELD] = str(last_cpu)
    fields[FIELD_RT_PRIORITY - FIRST_FIELD] = str(rt_priority)
    fields[FIELD_POLICY - FIRST_FIELD] = str(policy)
    return f"{tid} ({comm}) " + " ".join(fields) + "\n"


def status_text(comm: str, allowed: str) -> str:
    return (f"Name:\t{comm}\nState:\tS (sleeping)\n"
            f"Cpus_allowed_list:\t{allowed}\n"
            "voluntary_ctxt_switches:\t10\n"
            "nonvoluntary_ctxt_switches:\t1\n")


def first_cpu(allowed: str) -> int:
    return int(allowed.split(",")[0].split("-")[0])


def write_thread(pid: int, tid: int, comm: str, allowed: str) -> None:
    task = proc() / str(pid) / "task" / str(tid)
    atomic_write(task / "stat", stat_text(tid, comm, first_cpu(allowed)))
    atomic_write(task / "status", status_text(comm, allowed))
    atomic_write(task / "schedstat", "1000 200 3\n")
    atomic_write(task / "sched", f"{comm} ({tid}, #threads: 1)\n"
                                 "se.nr_migrations : 0\n")
    atomic_write(task / "comm", comm + "\n")      # last: thread is listed


def write_process(argv: Sequence[str],
                  threads: Iterable[Tuple[int, str, str]]) -> None:
    pid = os.getpid()
    base = proc() / str(pid)
    base.mkdir(parents=True, exist_ok=True)
    (base / "cmdline").write_bytes(
        b"".join(arg.encode() + b"\0" for arg in argv))
    for tid, comm, allowed in threads:
        write_thread(pid, tid, comm, allowed)


def remove_process() -> None:
    shutil.rmtree(proc() / str(os.getpid()), ignore_errors=True)


def add_net_row(name: str, port: int, state: str) -> None:
    path = proc() / "net" / name
    row = (f"   9: 0100007F:{port:04X} 00000000:0000 {state} "
           "00000000:00000000 00:00000000 00000000     0        0 1 1\n")
    with open(path, "a") as out:
        out.write(row)


def set_sched_ext(state: str, ops: Optional[str]) -> None:
    base = root() / "sys" / "kernel" / "sched_ext"
    atomic_write(base / "state", state + "\n")
    if ops is None:
        shutil.rmtree(base / "root", ignore_errors=True)
    else:
        atomic_write(base / "root" / "ops", ops + "\n")


def find_tid(comm: str) -> Optional[Tuple[int, int]]:
    for task in sorted(proc().glob("[0-9]*/task/[0-9]*")):
        try:
            if (task / "comm").read_text().strip() == comm:
                return int(task.parent.parent.name), int(task.name)
        except OSError:
            continue
    return None


@contextlib.contextmanager
def stat_lock(shared_dir: Path) -> Iterator[None]:
    """One writer at a time for the stat files of the fake /proc: the fake
    timpani-n sets a policy while the fake kernel (world.py) changes the
    CPUs of the same thread, and each rewrites the whole file."""
    with open(shared_dir / "stat.lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def set_policy(pid: int, tid: int, policy: int,
               rt_priority: int = 0) -> None:
    task = proc() / str(pid) / "task" / str(tid)
    with stat_lock(shared()):
        head, _, rest = (task / "stat").read_text().rpartition(")")
        fields = rest.split()
        fields[FIELD_POLICY - FIRST_FIELD] = str(policy)
        fields[FIELD_RT_PRIORITY - FIRST_FIELD] = str(rt_priority)
        atomic_write(task / "stat", head + ") " + " ".join(fields) + "\n")


def add_run_time(pid: int, tid: int, run_ns: int) -> None:
    """One more slice of run_ns in the schedstat of a thread."""
    path = proc() / str(pid) / "task" / str(tid) / "schedstat"
    run, wait, slices = map(int, path.read_text().split())
    atomic_write(path, f"{run + run_ns} {wait} {slices + 1}\n")


def wait_file(path: Path, timeout_s: float) -> bool:
    deadline = time.monotonic() + timeout_s
    while not path.exists():
        if time.monotonic() > deadline:
            return False
        time.sleep(POLL_S)
    return True


def option(argv: Sequence[str], name: str, default: str = "") -> str:
    if name in argv:
        return argv[list(argv).index(name) + 1]
    return default


def on_signals(handler: Callable[[int], None],
               numbers: Iterable[int]) -> None:
    for number in numbers:
        signal.signal(number, lambda signum, _frame: handler(signum))


def exit_cleanly(status: int, extra: Optional[Callable[[], None]] = None
                 ) -> None:
    if extra is not None:
        extra()
    remove_process()
    sys.stdout.flush()
    os._exit(status)


def die_by(number: int) -> None:
    """End like the real program would: by the default action."""
    remove_process()
    signal.signal(number, signal.SIG_DFL)
    os.kill(os.getpid(), number)


def ignore(names: List[str]) -> None:
    for name in names:
        signal.signal(getattr(signal, name), signal.SIG_IGN)


def sleep_forever(tick: Optional[Callable[[], None]] = None) -> None:
    while True:
        if tick is not None:
            tick()
        time.sleep(POLL_S)
