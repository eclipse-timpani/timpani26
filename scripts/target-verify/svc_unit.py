# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
The unit side of svc_check.py: the runtime unit and conf file made from
those of the source tree, the numbers of one sample (systemctl show,
/proc/<MainPID>/status, the cgroup of the unit), and the judgement.

Pure text functions, and readers that take their root as a parameter, so
the tests give a fake tree. Source references: timpani-n/timpani-n.service,
timpani-n.conf and src/main.cpp at the pinned commit.

A number that could not be read is None and printed as n/a; nothing is
guessed. The memory files of the cgroup do not exist when the kernel runs
without the memory controller (cgroup_disable=memory); MemoryMax is then not
in force and the memory checks are n/a.
"""

from __future__ import annotations

import difflib
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from r_case_record import NA
from r_config import NODE_NAME, Roots
from r_place_proc import list_tids, read_comm, read_stat_fields

UNIT = "t26-timpani-n.service"        # never timpani-n.service
PROGRAM = "timpani-n"
CONF = "timpani-n.conf"
EXEC_OLD = "ExecStart=/usr/bin/timpani-n "
ENV_OLD = "EnvironmentFile=-/etc/timpani/timpani-n.conf"
NODE_OLD = "NODE_ID="
ACTIVE, FAILED_STATE, INACTIVE = "active", "failed", "inactive"
RUNNING = "running"
SUCCESS, OOM_KILL = "success", "oom-kill"
CLD_EXITED = "1"                      # ExecMainCode of a normal exit
CODE_FORGOTTEN = "0"
SHOW_KEYS = ("LoadState", "ActiveState", "SubState", "MainPID", "NRestarts",
             "Result", "ExecMainCode", "ExecMainStatus", "ControlGroup")
# main.cpp lock_process_memory() and the end of main().
LOCK_LINE = "[main] memory locked: mlockall(MCL_CURRENT | MCL_FUTURE)"
LOCK_FAILED = "[main] mlockall(MCL_CURRENT | MCL_FUTURE) failed: "
SHUTDOWN_LINE = "Shutting down..."
RESULT_RE = re.compile(re.escape(UNIT) + r": Failed with result '([^']+)'")
UNKNOWN_KEY = "Unknown key"
JOURNAL_META = "-- "                  # "-- No entries --", "-- Boot ..."
# What the daemon prints when a part of it does not work and it runs on
# (main, timer_master, evt_runtime, evt_shm_owner, deadline_monitor,
# replenisher), and the failure lines of systemd. The stats line of the
# replenisher (replenish_report.cpp) always has "failed=<n>".
TROUBLE_RE = re.compile(
    r"fail(?!ed=0\b)|fatal|refused|cannot|could not|did not start|"
    r"without backup|not (?:started|applied|created|activated|available)",
    re.IGNORECASE)
CAP_IPC_LOCK = 14                     # linux/capability.h
PASS, FAIL = "pass", "fail"
UNLIMITED = "max"
HEX = 16
STATUS_KEYS = (("vmlck_kb", "VmLck"), ("vmrss_kb", "VmRSS"),
               ("vmpeak_kb", "VmPeak"), ("threads", "Threads"))
CGROUP_FILES = (("mem_current", "memory.current"),
                ("mem_peak", "memory.peak"), ("mem_max", "memory.max"),
                ("pids_current", "pids.current"), ("pids_max", "pids.max"))
CGROUP_EVENTS = (("mem_max_hits", "memory.events", "max"),
                 ("oom", "memory.events", "oom"),
                 ("oom_kill", "memory.events", "oom_kill"),
                 ("pids_max_hits", "pids.events", "max"))
NUMBERS = tuple(k for k, _ in STATUS_KEYS) + \
    tuple(k for k, _ in CGROUP_FILES) + tuple(k for k, _, _ in CGROUP_EVENTS)
CHECK_NAMES = ("check_svc_started", "check_svc_lock", "check_svc_no_restart",
               "check_svc_no_oom", "check_svc_table_applied",
               "check_svc_memory_fits", "check_svc_tasks_fit",
               "check_svc_stop")
Number = Optional[float]              # an int, or math.inf for "max"
Pairs = Tuple[Tuple[str, object], ...]


# ------------------------------------------------------------ unit files

def _replace_start(text: str, old: str, new: str) -> str:
    """Replace the start of the one line that starts with old."""
    lines = text.splitlines(keepends=True)
    hits = [i for i, line in enumerate(lines) if line.startswith(old)]
    if len(hits) != 1:
        raise ValueError(f"{len(hits)} lines start with {old.strip()!r}, "
                         "expected 1")
    at = hits[0]
    return "".join(lines[:at] + [new + lines[at][len(old):]] +
                   lines[at + 1:])


def make_unit(text: str, install_dir: Path) -> str:
    """The unit of the source with the two paths changed, nothing else."""
    text = _replace_start(text, EXEC_OLD,
                          f"ExecStart={install_dir / PROGRAM} ")
    return _replace_start(text, ENV_OLD,
                          f"EnvironmentFile=-{install_dir / CONF}")


def make_conf(text: str) -> str:
    """The conf of the source with the node name of the node files."""
    return _replace_start(text, NODE_OLD + "\n",
                          f"{NODE_OLD}{NODE_NAME}\n")


def diff_text(old: str, new: str, name: str) -> str:
    return "".join(difflib.unified_diff(
        old.splitlines(keepends=True), new.splitlines(keepends=True),
        f"src/{name}", f"used/{name}"))


# ---------------------------------------------------------------- samples

@dataclass(frozen=True)
class Sample:
    at_unix: float
    phase: str
    show: Mapping[str, str]
    numbers: Mapping[str, Number]

    @property
    def active(self) -> str:
        return self.show.get("ActiveState", "")

    @property
    def is_known(self) -> bool:
        """False if systemctl show gave no answer."""
        return self.active != ""

    @property
    def main_pid(self) -> int:
        text = self.show.get("MainPID", "")
        return int(text) if text.isdigit() else 0

    @property
    def is_running(self) -> bool:
        return self.active == ACTIVE and \
            self.show.get("SubState") == RUNNING and self.main_pid > 0


def parse_show(text: str) -> Dict[str, str]:
    pairs = (line.partition("=") for line in text.splitlines())
    return {key: value for key, sep, value in pairs if sep}


def _read(path: Path) -> str:
    try:
        return path.read_text(errors="replace")
    except OSError:
        return ""


def _number(text: Optional[str]) -> Number:
    if text == UNLIMITED:
        return math.inf
    return int(text) if text is not None and text.isdigit() else None


def _fields(text: str) -> Dict[str, str]:
    """name -> first value of "name: value kB" and "name value" lines."""
    rows = (line.replace(":", " ", 1).split() for line in text.splitlines())
    return {row[0]: row[1] for row in rows if len(row) > 1}


def read_numbers(roots: Roots, show: Mapping[str, str],
                 pid: int) -> Dict[str, Number]:
    status = _fields(_read(roots.proc / str(pid) / "status")) if pid else {}
    group = show.get("ControlGroup", "").strip("/")
    base = roots.cgroup / group
    numbers = {key: _number(status.get(name)) for key, name in STATUS_KEYS}
    for key, name in CGROUP_FILES:
        numbers[key] = _number(_read(base / name).strip()) if group else None
    for key, name, field in CGROUP_EVENTS:
        numbers[key] = _number(_fields(_read(base / name)).get(field)) \
            if group else None
    return numbers


def take_sample(roots: Roots, show: Mapping[str, str], phase: str,
                at_unix: float) -> Sample:
    shown = Sample(at_unix, phase, show, {})
    return Sample(at_unix, phase, show,
                  read_numbers(roots, show, shown.main_pid))


def fmt(value: Number) -> str:
    if value is None:
        return NA
    return UNLIMITED if value == math.inf else str(value)


def sample_line(sample: Sample) -> str:
    parts = [f"t={sample.at_unix:.3f}", f"phase={sample.phase}"]
    parts += [f"{key}={sample.show.get(key) or NA}" for key in
              ("ActiveState", "SubState", "MainPID", "NRestarts", "Result")]
    parts += [f"{key}={fmt(sample.numbers.get(key))}" for key in NUMBERS]
    return " ".join(parts)


def peak(samples: Sequence[Sample], key: str) -> Number:
    values = [s.numbers.get(key) for s in samples]
    return max((v for v in values if v is not None), default=None)


# ------------------------------------------------- one look at the process

def thread_lines(proc: Path, pid: int) -> Tuple[str, ...]:
    """tid, name, policy number (sched(7): 0 OTHER, 1 FIFO), priority."""
    lines: List[str] = []
    for tid in list_tids(proc, pid):
        task = proc / str(pid) / "task" / str(tid)
        try:
            stat = read_stat_fields(task)
        except ValueError:
            stat = None
        if stat is not None:
            lines.append(f"tid={tid} policy={stat.policy} "
                         f"rt_priority={stat.rt_priority} "
                         f"name={read_comm(task) or NA}")
    return tuple(lines)


def _limit(text: str, name: str) -> str:
    """"<soft>:<hard>" of one row of /proc/<pid>/limits."""
    row = next((line[len(name):].split() for line in text.splitlines()
                if line.startswith(name)), [])
    return f"{row[0]}:{row[1]}" if len(row) > 1 else NA


def process_keys(proc: Path, pid: int) -> Pairs:
    base = proc / str(pid)
    limits, status = _read(base / "limits"), _fields(_read(base / "status"))
    eff = status.get("CapEff", NA)
    has_lock = NA if eff == NA else (int(eff, HEX) >> CAP_IPC_LOCK) & 1
    return (("svc_limit_stack", _limit(limits, "Max stack size")),
            ("svc_limit_memlock", _limit(limits, "Max locked memory")),
            ("svc_cap_eff", eff), ("svc_cap_bnd", status.get("CapBnd", NA)),
            ("svc_cap_eff_ipc_lock", has_lock),
            ("svc_threads_listed", len(thread_lines(proc, pid))))


# -------------------------------------------------------------- judgement

@dataclass(frozen=True)
class StopFacts:
    status: int
    show: Mapping[str, str]           # systemctl show after the stop
    forced: bool = False


@dataclass(frozen=True)
class Facts:
    start_status: Optional[int]       # None: the unit was never started
    ready: bool
    table_sent: bool
    applied_ok: int
    applied_failed: int
    samples: Tuple[Sample, ...]
    stop: Optional[StopFacts]
    journal: Optional[Tuple[str, ...]]    # None: it could not be read


def journal_lines(text: str) -> Optional[Tuple[str, ...]]:
    """None without one entry: systemd itself logs the start of a unit, so
    an empty journal is one that could not be read or does not store."""
    lines = tuple(line for line in text.splitlines()
                  if line and not line.startswith(JOURNAL_META))
    return lines or None


def _count(lines: Optional[Sequence[str]], needle: str) -> int:
    return sum(needle in line for line in lines or ())


def _restarts(facts: Facts) -> Number:
    values = [_number(s.show.get("NRestarts")) for s in facts.samples]
    return max((v for v in values if v is not None), default=None)


def failed_results(facts: Facts) -> Tuple[str, ...]:
    """Results other than success, from the journal and the samples."""
    found = [m.group(1) for m in map(RESULT_RE.search,
                                     facts.journal or ()) if m]
    shown = [s.show for s in facts.samples]
    if facts.stop is not None:
        shown.append(facts.stop.show)
    found += [show["Result"] for show in shown
              if show.get("Result") not in (None, "", SUCCESS)]
    return tuple(dict.fromkeys(found))


def _is_oom(facts: Facts) -> bool:
    return OOM_KILL in failed_results(facts) or \
        (peak(facts.samples, "oom_kill") or 0) > 0


def _lock_ok(facts: Facts) -> Optional[bool]:
    """The line of the daemon and, once it is up, its VmLck. A daemon that
    ends just after the lock (BPF load refused) can be sampled before the
    mlockall or not at all; its line is then the only witness."""
    if facts.journal is None:
        return None
    return _count(facts.journal, LOCK_LINE) > 0 and \
        _count(facts.journal, LOCK_FAILED) == 0 and \
        (not facts.ready or (peak(facts.samples, "vmlck_kb") or 0) > 0)


def _no_restart(facts: Facts) -> bool:
    later = [s for s in facts.samples if s.phase != "ready"]
    pids = {s.main_pid for s in facts.samples if s.main_pid}
    return _restarts(facts) == 0 and len(pids) == 1 and \
        all(s.is_running for s in later) and \
        all(s.active != FAILED_STATE for s in facts.samples)


def _fits(facts: Facts, used: str, limit: str, hits: str) -> Optional[bool]:
    """Below the limit in every sample and the limit never hit; None
    without a readable number or without a limit in force, and when the
    daemon never was up: small numbers of a daemon that ended at once say
    nothing about the limit."""
    top, bound = peak(facts.samples, used), peak(facts.samples, limit)
    if top is None or bound is None or bound == math.inf:
        return None
    if top >= bound or peak(facts.samples, hits):
        return False
    return True if facts.ready else None


def _memory_fits(facts: Facts) -> Optional[bool]:
    return False if _is_oom(facts) else \
        _fits(facts, "mem_peak", "mem_max", "mem_max_hits")


def _no_oom(facts: Facts) -> Optional[bool]:
    if _is_oom(facts):
        return False
    # The cgroup of a killed run is gone; only the journal still tells.
    if facts.journal is None or peak(facts.samples, "oom_kill") is None:
        return None
    return True


def _stop_ok(facts: Facts) -> Optional[bool]:
    """None if the unit was not running when it was stopped. systemd drops
    a cleanly stopped unit that nothing refers to and then shows
    ExecMainCode=0 and Result=success; a failed one stays with its true
    values. The shutdown line of the daemon must be there in any case."""
    if facts.stop is None or not facts.stop.show or not facts.samples or \
            not facts.samples[-1].is_running:
        return None
    show = facts.stop.show
    is_clean = facts.stop.status == 0 and not facts.stop.forced and \
        show.get("ActiveState") == INACTIVE and \
        show.get("Result") == SUCCESS and \
        show.get("ExecMainStatus") == "0" and \
        show.get("ExecMainCode") in (CLD_EXITED, CODE_FORGOTTEN)
    if is_clean and facts.journal is None:
        return True if show.get("ExecMainCode") == CLD_EXITED else None
    return is_clean and _count(facts.journal, SHUTDOWN_LINE) > 0


def _word(value: Optional[bool]) -> str:
    return NA if value is None else (PASS if value else FAIL)


def checks(facts: Facts, is_complete: bool = True) -> Pairs:
    """All n/a when the unit was never started, the run was cut short or
    systemctl show never answered: what was not seen is not judged."""
    if facts.start_status is None or not is_complete or not facts.samples:
        return tuple((name, NA) for name in CHECK_NAMES)
    table = facts.applied_ok > 0 and facts.applied_failed == 0
    values = (facts.start_status == 0 and facts.ready, _lock_ok(facts),
              _no_restart(facts), _no_oom(facts),
              table if facts.table_sent else None, _memory_fits(facts),
              _fits(facts, "pids_current", "pids_max", "pids_max_hits"),
              _stop_ok(facts))
    return tuple(zip(CHECK_NAMES, map(_word, values)))


def _percent(top: Number, bound: Number) -> str:
    if top is None or not bound or bound == math.inf:
        return NA
    return f"{100 * top / bound:.1f}"


def _last(samples: Sequence[Sample], key: str) -> str:
    return next((fmt(s.numbers[key]) for s in reversed(samples)
                 if s.numbers.get(key) is not None), NA)


def record_keys(facts: Facts) -> Pairs:
    """The recorded numbers behind the checks."""
    samples, journal = facts.samples, facts.journal
    top, bound = peak(samples, "mem_peak"), peak(samples, "mem_max")
    pids = {s.main_pid for s in samples if s.main_pid}
    return (
        ("svc_samples", len(samples)),
        ("svc_window_samples", sum(s.phase == "window" for s in samples)),
        ("svc_main_pids", len(pids)), ("svc_restarts", fmt(_restarts(facts))),
        ("svc_failed_results", ",".join(failed_results(facts)) or "none"),
        ("svc_lock_lines", _count(journal, LOCK_LINE)),
        ("svc_lock_failed_lines", _count(journal, LOCK_FAILED)),
        ("svc_unknown_key_lines", _count(journal, UNKNOWN_KEY)),
        ("svc_shutdown_lines", _count(journal, SHUTDOWN_LINE)),
        ("svc_trouble_lines", sum(TROUBLE_RE.search(line) is not None
                                  for line in journal or ())),
        ("svc_table_applied_ok", facts.applied_ok),
        ("svc_table_applied_failed", facts.applied_failed),
        ("svc_vmlck_peak_kb", fmt(peak(samples, "vmlck_kb"))),
        ("svc_vmrss_peak_kb", fmt(peak(samples, "vmrss_kb"))),
        ("svc_vmpeak_kb", fmt(peak(samples, "vmpeak_kb"))),
        ("svc_threads_peak", fmt(peak(samples, "threads"))),
        ("svc_memory_current_last", _last(samples, "mem_current")),
        ("svc_memory_peak", fmt(top)), ("svc_memory_max", fmt(bound)),
        ("svc_memory_peak_percent", _percent(top, bound)),
        ("svc_memory_max_hits", fmt(peak(samples, "mem_max_hits"))),
        ("svc_oom_kills", fmt(peak(samples, "oom_kill"))),
        ("svc_pids_peak", fmt(peak(samples, "pids_current"))),
        ("svc_pids_max", fmt(peak(samples, "pids_max"))),
        ("svc_pids_max_hits", fmt(peak(samples, "pids_max_hits"))))
