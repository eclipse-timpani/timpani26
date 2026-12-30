# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
The allowed-CPU check of the fake timpani-n (mode l2_check: the source at
2b75c7e, timpani-n/src/l2_cpu_check.h and main.cpp): before cbs_task is
bound, its allowed CPUs in the fake /proc must contain the CPU of the
table; if not, one line per cause goes to stderr and the name stays
unresolved.

Modes that break the behaviour the tests of E-cpuset look for:
l2_silent (no line), l2_twice (the line comes a second time), l2_binds
(the task is bound although it may not run there), l2_policy (SCHED_EXT
is set without a binding), l2_reason (the allowed set cannot be read),
l2_never_binds (no binding after the move), l2_apply_error (the
re-apply fails), l2_activates (the Event source of the blocked task is
activated), l2_reapplies (the table is applied again by every scan after
the binding).
Mode l2_two_tables breaks nothing: a table with the TT workload alone
comes first (fake_timpani_n.py).
"""
import sys

import fakelib as fk

SCHED_EXT = 7
NOT_BOUND = "[main] L2 task not bound: task=cbs_task cpu={} allowed={} " \
            "reason={}"


def cpus_of(text):
    """"0-1,4" -> {0, 1, 4}."""
    found = set()
    for part in text.split(","):
        first, _, last = part.partition("-")
        found.update(range(int(first), int(last or first) + 1))
    return found


def allowed_text(cbs):
    status = fk.proc() / str(cbs[0]) / "task" / str(cbs[1]) / "status"
    for line in status.read_text().splitlines():
        if line.startswith("Cpus_allowed_list:"):
            return line.split(":", 1)[1].strip()
    raise ValueError(f"no Cpus_allowed_list in {status}")


def say_not_bound(cpu, allowed, state):
    """Once per cause, as L2CpuCheck::may_bind."""
    if state.get("cause") == (cpu, allowed) or fk.has("l2_silent"):
        return
    state["cause"] = (cpu, allowed)
    line = NOT_BOUND.format(cpu, allowed, "CPU_NOT_ALLOWED")
    if fk.has("l2_reason"):
        line = NOT_BOUND.format(cpu, "-", "ALLOWED_CPUS_UNKNOWN")
    for _ in range(2 if fk.has("l2_twice") else 1):
        fk.say(line, sys.stderr)


def may_bind(cbs, cpu, state):
    """True when cbs_task (pid, tid) may be bound to the CPU."""
    allowed = allowed_text(cbs)
    if int(cpu) in cpus_of(allowed):
        return not fk.has("l2_never_binds")
    if fk.has("l2_binds"):
        return True
    say_not_bound(cpu, allowed, state)
    if fk.has("l2_activates") and not state.get("activated"):
        state["activated"] = True
        fk.say("[main] Activated L2 Event source cbs_task")
    if fk.has("l2_policy"):
        fk.set_policy(cbs[0], cbs[1], SCHED_EXT)
    return False
