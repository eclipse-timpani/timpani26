# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Readiness conditions of the start steps of the bundle R case runner
(runner.md 1.3). Each pattern is copied from the line that prints it
(code at ac9ba39); a pattern is a substring test on the text after the
runner's stamp unless a regex is given.

The example applications are read in the old form (develop_1.0 up to
PR #87 and its head 581bb2e: libtimpani_rt.cpp:157-158 with
"(/timpani_rt SHM: connected)") and in the form of the P1 sample (no SHM
part; the consumer opens an Event source and prints its own line
instead). tree_kind() tells the two apart.

A wait ends early ("abort") when the awaited process exits, when another
started process of EARLY_WATCH exits, or when a failure line appears.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Callable, Optional, Sequence, Tuple

from r_case_ctx import RunContext
from r_config import (APP_EVT, CONSUMER_OPTIONAL, CONSUMER_THREADS,
                      EVT_THREADS, NODE_NAME, PORT_ORCHESTRATOR,
                      PORT_SCHEDINFO, PORT_SINK, PORT_SOMEIP_UDP,
                      PRODUCER_OPTIONAL, PRODUCER_THREADS, STATE_ENABLED,
                      OPS_NAME, node_cpu_text, task_cpus)
from r_place import thread_set_matches, threads_of
from r_precheck_sys import (bound_udp_ports, listening_tcp_ports,
                            read_word)
from r_proc import read_stamped

# "o2": the second timpani-o of E-olost; a label that was not started, or
# that the runner ended itself (E-olost, "o"), is not in ctx.children.
EARLY_WATCH = ("sink", "o", "o2", "consumer", "producer", "n")
SAMPLE_PREFIX = "sample "
SINK_PREFIX = f"listening port={PORT_SINK} "
O_LINES = (f"SchedInfoServer (with RecoveryService) listening on port "
           f"{PORT_SCHEDINFO}",
           f"OrchestratorServer listening on port {PORT_ORCHESTRATOR}")
O_FAILURES = ("Failed to start SchedInfoServer",
              "Failed to start OrchestratorServer",
              "Failed to load node configuration")
SHM_CONNECTED = "/timpani_rt SHM: connected"
SHM_FALLBACK = "unavailable, logging-only fallback"
# Both trees print it; the old one adds "(/timpani_rt SHM: ...)".
PRODUCER_INIT = "timpani_rt_init: Library initialized successfully."
# P1 sample only: fcw_consumer.cpp main, mock_radar_producer.cpp
# print_banner.
CONSUMER_EVENT_SOURCE = "[fcw] Event source opened: cbs_task"
PRODUCER_HANDOVER = "hand-over to radar_tx"
TREE_NEW, TREE_OLD, TREE_UNKNOWN = "new", "old", "unknown"
CONSUMER_LISTENING = ("[vsomeip-mock] Listening for SOME/IP packets on port "
                      f"{PORT_SOMEIP_UDP}")
CONSUMER_FAILURES = (f"Bind failed on port {PORT_SOMEIP_UDP}", SHM_FALLBACK)
PRODUCER_TTSCHED = ("[radar] Using ttsched futex wakeup (/timpani_ttsched "
                    "SHM)...")
NODE_CONNECTED = f"[Orchestrator] Node connected: {NODE_NAME}"
GPDATA_PATH = f"[main] gpdata path: {NODE_NAME}.gpdata"
N_FAILURES = ("Failed to load BPF programs.",)
MOCK_SUCCESS = "Success for '{}' (status=0)"
TT_REG_RE = re.compile(
    r"\[main\] Registered task in BPF: tt_task (?:pid|tid)=(\d+) type=TT")
CBS_REG_RE = re.compile(
    r"\[main\] Registered CBS task in BPF: cbs_task (?:pid|tid)=(\d+) "
    r"cpu=(\d+) budget=(\d+)us period=(\d+)us")
APPLIED_RE = re.compile(
    rf"\[Orchestrator\] TableApplied from {NODE_NAME} table=(\S+) success=1")
TABLE_FAILURES_O = ("success=0",)
TABLE_FAILURES_N = ("[main] Task not found in /proc: ",
                    "[main] CBS task not found in /proc: ",
                    "[main] CBS entry rejected")

Lines = Tuple[Tuple[float, str], ...]


def lines_of(path: Path) -> Lines:
    return read_stamped(path, 0)[0]


def texts_of(path: Path) -> Tuple[str, ...]:
    return tuple(text for _, text in lines_of(path))


def has_all(texts: Sequence[str], needles: Sequence[str]) -> bool:
    return all(any(needle in text for text in texts) for needle in needles)


def has_any(texts: Sequence[str], needles: Sequence[str]) -> bool:
    return any(needle in text for text in texts for needle in needles)


def first_failure(texts: Sequence[str],
                  patterns: Sequence[str]) -> Optional[str]:
    return next((p for p in patterns if any(p in t for t in texts)), None)


def exit_reason(label: str, status: int) -> str:
    return f"{label} exited status={status}"


def abort_for(ctx: RunContext, label: Optional[str],
              failures: Sequence[Tuple[str, Sequence[str]]] = (),
              exit_ok: bool = False) -> Callable[[], Optional[str]]:
    """The abort function of a wait (runner.md 6.5): failure lines, the
    awaited process ending (unless exit_ok and status 0), others ending."""
    def abort() -> Optional[str]:
        for log_name, patterns in failures:
            found = first_failure(texts_of(ctx.run_file(log_name)),
                                  patterns)
            if found is not None:
                return f"failure line: {found}"
        status = ctx.exited(label) if label is not None else None
        if status is not None and not (exit_ok and status == 0):
            return exit_reason(label, status)
        for other in EARLY_WATCH:
            if other != label and ctx.exited(other) is not None:
                return f"{other} exited early"
        return None
    return abort


# ------------------------------------------------------------ conditions

def clock_ready(ctx: RunContext) -> bool:
    try:
        text = ctx.run_file("clock.txt").read_text(errors="replace")
    except OSError:
        return False
    return any(line.startswith(SAMPLE_PREFIX) for line in text.splitlines())


def sink_ready(ctx: RunContext) -> bool:
    texts = texts_of(ctx.run_file("sink.log"))
    return any(t.startswith(SINK_PREFIX) for t in texts) and \
        PORT_SINK in listening_tcp_ports(ctx.deps.roots.proc)


def o_ready(ctx: RunContext, label: str = "o") -> bool:
    node = (f"Node: {NODE_NAME} | CPUs: {len(task_cpus(ctx.device))} |")
    cpus = f"Available CPUs: {node_cpu_text(ctx.device)}"
    ports = listening_tcp_ports(ctx.deps.roots.proc)
    return has_all(texts_of(ctx.run_file(f"{label}.log")),
                   O_LINES + (node, cpus)) and \
        PORT_SCHEDINFO in ports and PORT_ORCHESTRATOR in ports


def _threads_ok(ctx: RunContext, label: str,
                expected: Sequence[Tuple[str, int]],
                optional: Sequence[Tuple[str, int]] = ()) -> bool:
    child = ctx.children[label]
    return thread_set_matches(threads_of(ctx.deps.roots.proc,
                                         child.popen.pid), expected, optional)


def consumer_lines_ready(texts: Sequence[str]) -> bool:
    """Listening, and the source of the old tree (libtimpani_rt SHM) or of
    the new one (the Event source)."""
    return has_any(texts, (SHM_CONNECTED, CONSUMER_EVENT_SOURCE)) and \
        has_all(texts, (CONSUMER_LISTENING,))


def producer_lines_ready(texts: Sequence[str]) -> bool:
    return has_all(texts, (PRODUCER_TTSCHED, PRODUCER_INIT))


def tree_kind(producer_texts: Sequence[str],
              consumer_texts: Sequence[str]) -> str:
    """"new" if a line of the P1 sample is there, "old" if the libtimpani_rt
    SHM line is, else "unknown" (no FCW application ran, as in E-l2only)."""
    texts = tuple(producer_texts) + tuple(consumer_texts)
    if has_any(texts, (CONSUMER_EVENT_SOURCE, PRODUCER_HANDOVER)):
        return TREE_NEW
    if has_any(texts, (SHM_CONNECTED,)):
        return TREE_OLD
    return TREE_UNKNOWN


def consumer_ready(ctx: RunContext) -> bool:
    if ctx.case.app == APP_EVT:
        return evt_ready(ctx)
    texts = texts_of(ctx.run_file("consumer.log"))
    return _threads_ok(ctx, "consumer", CONSUMER_THREADS,
                       CONSUMER_OPTIONAL) and \
        consumer_lines_ready(texts) and \
        PORT_SOMEIP_UDP in bound_udp_ports(ctx.deps.roots.proc)


def evt_ready(ctx: RunContext) -> bool:
    """evttask prints only its memory lock line before its summary line:
    ready when its three threads (evttask, cbs_task, evt_poster) exist."""
    return _threads_ok(ctx, "consumer", EVT_THREADS)


def consumer_failures(app: str) -> Tuple[str, ...]:
    """Failure lines of the consumer; evttask has none before it exits
    (an exit of the awaited process ends the wait anyway)."""
    return () if app == APP_EVT else CONSUMER_FAILURES


def producer_ready(ctx: RunContext) -> bool:
    texts = texts_of(ctx.run_file("producer.log"))
    return _threads_ok(ctx, "producer", PRODUCER_THREADS,
                       PRODUCER_OPTIONAL) and producer_lines_ready(texts)


def scx_ready(ctx: RunContext) -> bool:
    path = ctx.run_file("scx.txt")
    return path.exists() and path.stat().st_size > 0


def sched_ext_state(ctx: RunContext) -> Optional[str]:
    return read_word(ctx.deps.roots.sys / "kernel" / "sched_ext" / "state")


def n_ready(ctx: RunContext) -> bool:
    ops = read_word(ctx.deps.roots.sys / "kernel" / "sched_ext" / "root" /
                    "ops")
    if sched_ext_state(ctx) != STATE_ENABLED or ops != OPS_NAME:
        return False
    if not has_all(texts_of(ctx.run_file("o.log")), (NODE_CONNECTED,)):
        return False
    return not ctx.build.gpdata or \
        has_all(texts_of(ctx.run_file("n.log")), (GPDATA_PATH,))


def mock_ready(ctx: RunContext, workload_ids: Sequence[str]) -> bool:
    if ctx.exited("mock") != 0:
        return False
    needles = tuple(MOCK_SUCCESS.format(w) for w in workload_ids)
    return has_all(texts_of(ctx.run_file("mock.log")), needles)


def table_t0(ctx: RunContext, with_cbs: bool,
             with_tt: bool = True) -> Optional[float]:
    """Stamp of the first TableApplied success=1 at or after the last
    registration line, once every needed registration is there."""
    n_lines = lines_of(ctx.run_file("n.log"))
    tt = [t for t, text in n_lines if TT_REG_RE.search(text)]
    cbs = [t for t, text in n_lines if CBS_REG_RE.search(text)]
    if (with_tt and not tt) or (with_cbs and not cbs) or not tt + cbs:
        return None
    last = max(tt + cbs)
    applied = [t for t, text in lines_of(ctx.run_file("o.log"))
               if APPLIED_RE.search(text) and t >= last]
    return applied[0] if applied else None
