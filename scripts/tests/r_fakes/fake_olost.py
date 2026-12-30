# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Case E-olost in the fakes (mode olost: the source with PR #121), in the
exact lines of the real programs at a0e6e8d.

- fake timpani-o: the second instance has no schedule; it says "Node
  connected" when the node comes back, and prints and forwards the faults
  that the fake timpani-n sends (shared/o2_faults -> shared/sink_faults).
- fake timpani-n: "Connection lost" when the first timpani-o is dead, a
  connection when the second one listens, and after the late binding the
  misses of both tasks: within the limit, then an attempt per miss, unsent
  without a connection, sent once with one (node_client.cpp,
  fault_monitor.cpp, evt_fault_poller.cpp, fault_send_result.h).

Modes that break the behaviour the tests look for: olost_not_lost (no
"Connection lost" line), olost_silent (no "not sent" line), olost_claim_lost
(the claim of an unsent report stays taken, as before PR #121),
olost_twice (a workload is reported twice), olost_no_reconnect,
olost_second_table (the second timpani-o sends a table).
"""
import os
import sys
import time

import fakelib as fk

LIMIT = 2
RECONNECT_S = 0.2
MISS_EVERY = {"tt": 2, "cbs": 5}      # ticks of 20 ms between two misses
WORKLOADS = {"tt": ("fcw_producer_tt", "tt_task", "0xa1", "0x1"),
             "cbs": ("verify_wl_cbs", "cbs_task", "0xb2", "0x2")}
RECEIVED = "[main] Received table: 1 hyperperiod=180000us partitions=2"
LOST = "[NodeClient] Connection lost. Reconnecting in 1s..."


def append(name, line):
    with open(fk.shared() / name, "a") as out:
        out.write(line + "\n")


def new_lines(name, state):
    """The complete lines of a shared file that were not read yet."""
    path = fk.shared() / name
    lines = path.read_text().split("\n")[:-1] if path.exists() else []
    start = state.get(name, 0)
    state[name] = len(lines)
    return lines[start:]


# ------------------------------------------------------------- timpani-o

def is_second_o():
    """True for the second fake timpani-o of a run in mode olost."""
    if not fk.has("olost"):
        return False
    path = fk.shared() / "o_pid"
    if path.exists():
        return True
    fk.atomic_write(path, str(os.getpid()))
    return False


def second_o_tick(state):
    if not state["connected"] and (fk.shared() / "n_reconnected").exists():
        state["connected"] = True
        fk.say("[Orchestrator] Node connected: t26s2")
        fk.say("[Orchestrator] NodeReady from t26s2: CPUs=4 RAM=4096MB")
        if fk.has("olost_second_table"):
            fk.say('push_full_table("t26s2") => OK')
            fk.say("[Orchestrator] TableApplied from t26s2 table=2 success=1")
    for line in new_lines("o2_faults", state):
        workload, task, limit, count, dmiss = line.split()
        fk.say(f"[Orchestrator] Fault from t26s2 task={task} type=1 "
               f"count={count} dmiss_count={dmiss} current_limit={limit} "
               f"node_time_ns={time.time_ns()}", sys.stderr)
        append("sink_faults", f"workload_id={workload} node_id=t26s2 "
               f"task_name={task} type=DMISS cumulative_dmiss={dmiss} "
               f"type_value=1 count={count}")


# ------------------------------------------------------------- timpani-n

def _first_o_is_dead():
    try:
        os.kill(int((fk.shared() / "o_pid").read_text()), 0)
    except (OSError, ValueError):
        return True
    return False


def _connection(state):
    if not state.get("lost"):
        if _first_o_is_dead():
            state["lost"] = True
            if not fk.has("olost_not_lost"):
                fk.say(LOST, sys.stderr)
        return
    listening = fk.shared() / "o2_ready"
    if state.get("connected") or not listening.exists() or \
            fk.has("olost_no_reconnect") or \
            time.time() - listening.stat().st_mtime < RECONNECT_S:
        return
    state["connected"] = True
    if fk.has("olost_second_table"):
        fk.say(RECEIVED)
        for part in WORKLOADS:        # clear_state(): counts and claims
            state[part] = 0
            state["claimed_" + part] = False
    fk.atomic_write(fk.shared() / "n_reconnected", "")


def _attempt_line(part, count):
    _, task, workload_hash, task_hash = WORKLOADS[part]
    if part == "tt":
        fk.say(f"[FaultMonitor] Threshold exceeded: workload_hash="
               f"{workload_hash} task_hash={task_hash} dmiss={count} "
               f"limit={LIMIT}", sys.stderr)
        fk.say("[main] Fault threshold exceeded! Forwarding fault to "
               f"Timpani-O. workload_hash={workload_hash} "
               f"task_hash={task_hash} dmiss_count={count}")
        return
    fk.say(f"[EvtFaultPoller] L2 dmiss: task={task} dmiss={count}/{LIMIT} "
           "limit exceeded, reported", sys.stderr)
    fk.say(f"[main] L2 fault: DMISS task={task} count={count}. Forwarding "
           "fault to Timpani-O.")


def _held_line(part, count):
    """A miss over the limit of a workload that was reported."""
    _, task, workload_hash, task_hash = WORKLOADS[part]
    if part == "tt":
        fk.say(f"[FaultMonitor] Dmiss not reported: workload_hash="
               f"{workload_hash} task_hash={task_hash} dmiss={count} "
               f"limit={LIMIT}: workload already reported a deadline miss",
               sys.stderr)
        return
    fk.say(f"[EvtFaultPoller] L2 dmiss: task={task} dmiss={count}/{LIMIT} "
           "already reported", sys.stderr)


def _within_line(part, count):
    task, task_hash = WORKLOADS[part][1], WORKLOADS[part][3]
    fk.say(f"[FaultMonitor] Dmiss within limit: task_hash={task_hash} "
           f"dmiss={count}/{LIMIT}" if part == "tt" else
           f"[EvtFaultPoller] L2 dmiss: task={task} dmiss={count}/{LIMIT} "
           "within limit")


def _send(part, count, state):
    """An attempt: sent, or unsent with its line and the claim back."""
    workload, task, workload_hash, task_hash = WORKLOADS[part]
    _attempt_line(part, count)
    if state.get("connected"):
        limit, number = (0, 1) if part == "tt" else (LIMIT, count)
        append("o2_faults", f"{workload} {task} {limit} {number} {count}")
        state["sent_" + part] = state.get("sent_" + part, 0) + 1
        return
    if not fk.has("olost_silent"):
        fk.say(f"[main] Fault report not sent: type=DMISS task={task} "
               f"workload_hash={workload_hash} task_hash={task_hash} "
               "reason=NOT_CONNECTED", sys.stderr)
    state["claimed_" + part] = fk.has("olost_claim_lost")


def _miss(part, state):
    count = state[part] = state.get(part, 0) + 1
    if count <= LIMIT:
        _within_line(part, count)
        return
    reports = 2 if fk.has("olost_twice") else 1
    if state.get("sent_" + part, 0) >= reports or \
            state.get("claimed_" + part):
        _held_line(part, count)
        return
    _send(part, count, state)


def n_tick(state):
    """One tick of the fake timpani-n in mode olost."""
    _connection(state)
    if not state.get("bound"):
        return
    state["ticks"] = state.get("ticks", 0) + 1
    for part, every in MISS_EVERY.items():
        if state["ticks"] % every == 0:
            _miss(part, state)


# ------------------------------------------------------------ fault sink

def sink_tick(out, state):
    for line in new_lines("sink_faults", state):
        with open(out, "a") as sink:
            sink.write(f"fault t={time.time():.6f} {line}\n")
