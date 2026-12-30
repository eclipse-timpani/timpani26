#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Fake timpani-n for the case-runner tests (runner.md 8.1).

Attaches a fake scheduler (writes "enabled"/"timpani" into the fake
sched_ext files), lists three threads in the fake /proc allowed on 0-1,
creates n_connected, and after "injected" registers the tasks it finds by
comm in the fake /proc: prints the registration lines of
timpani-n/src/main.cpp:922-926 and 1120-1125 (the CBS CPU is the one the
fake timpani-o placed, shared/o_cbs_cpu), sets their policy to 7 and
creates applied_<k>. With -g it writes t26s2.gpdata into its cwd.
On SIGINT/SIGTERM it detaches (writes "disabled") and exits 0.
With mode n_bpf_fails it prints the failure line and exits 1, also when
a stop signal arrives in between.
With mode evt_object it also creates /dev/shm/timpani_evt with the slot
of cbs_task (layout of sample-apps/src/timpani_evt_shm.h), prints the
activation line of main.cpp:1201-1202 and removes the object on exit,
as the real one does (evt_runtime.cpp EvtRuntime::stop).
A table of the CBS workload alone (wl_l2only.yaml) registers cbs_task
only. With mode late_binding (P1 tree) a table whose tasks do not exist
yet is applied with the lines of main.cpp apply_table_from_o
("Table applied with unresolved task(s): "), and each tick binds the
tasks that appeared ("Late binding: found ", the registration lines,
"Late binding done: unresolved=<names or ->"), with no second
TableApplied, as run_late_binding_scan does. With mode l2_check (the
source at 0b50297) every table goes that way, tasks that exist are bound
at once, and cbs_task only when it may run on its CPU (fake_l2_check.py,
which has the modes l2_*). Mode olost: fake_olost.py.
Modes: n_ignores_sigint, n_ignores_sigterm, n_no_enable, n_bpf_fails,
task_not_found, two_tables, n_no_gpdata_file, n_exits_on_recovery,
evt_object, late_binding, l2_check, tt_monitor (a SCHED_FIFO 97 thread that
uses CPU time, and the final lines of the Deadline Miss Monitor at stop,
tt_miss_reporter.cpp:141-180).
"""
import os
import signal
import struct
import sys
import time

import fake_l2_check
import fake_olost
import fakelib as fk

N_ALLOWED = "0-1"
TABLE_WAIT_S = 5
# replenish_report.cpp:31-55 with " final=1" (main.cpp:497), and one
# DMISS line of fault_monitor.cpp:100 printed before the tables.
FINAL_STATS = ("[main] Backup replenisher stats: running=1 runs=3 kicks=0 "
               "failed=0 slowed_down=0 wake_late_max_us=12 promotions=0 "
               "refills=0 late_avg_us=0 late_max_us=0 late_le_50us=0 "
               "late_le_100us=0 late_le_500us=0 late_le_1000us=0 "
               "late_le_5000us=0 late_gt_5000us=0 final=1")
EARLY_DMISS = "[FaultMonitor] Dmiss within limit: task_hash=0x1 dmiss=1/2"
TT_FINAL = ("[TtMissReporter] TT final counters: idx=0 workload_hash=0x1 "
            "task_hash=0x2 owner_epoch=1 released=100 on_time=60 late=1 "
            "expired=38 unjudged=0 closed_by_update=0 unbound=0")
TT_SCANS = "[TtMissReporter] TT monitor: scans=2000 scan_overrun=0"
MONITOR_POLICY, MONITOR_PRIORITY = 1, 97    # deadline_monitor.h
MONITOR_SLICE_NS = 5000
EVT_SLOT = 3
# arrivals, accepted, overflow, revoked, started, completed, discarded,
# cancelled, abandoned, missed, mit_viol: the counts of the fake evttask.
EVT_COUNTS = (10, 10, 0, 0, 10, 10, 0, 0, 0, 0, 0)
TT_ID, CBS_ID = "fcw_producer_tt", "verify_wl_cbs"
NOT_FOUND = {"tt_task": "[main] Task not found in /proc: tt_task",
             "cbs_task": "[main] CBS task not found in /proc: cbs_task"}


def evt_path():
    return fk.root() / "dev" / "shm" / "timpani_evt"


def write_evt_object():
    data = bytearray(64 + 32 * 1216)
    struct.pack_into("<IIIIQ", data, 0, 0x54455654, 1, 32, 1216, 77)
    base = 64 + EVT_SLOT * 1216
    struct.pack_into("<16sIIQIIII", data, base, b"cbs_task", 9, 1,
                     (77 << 32) | 1, 18000, 5000, 10, 10)
    struct.pack_into("<11Q", data, base + 64, *EVT_COUNTS)
    evt_path().write_bytes(bytes(data))


def remove_evt_object():
    if fk.has("evt_object"):
        try:
            evt_path().unlink()
        except FileNotFoundError:
            pass


def detach_and_exit(status):
    fk.say("Shutting down...")
    fk.say(FINAL_STATS)
    if fk.has("tt_monitor"):
        fk.say(TT_FINAL, sys.stderr)
        fk.say(TT_SCANS, sys.stderr)
    remove_evt_object()
    fk.exit_cleanly(status, lambda: fk.set_sched_ext("disabled", None))


def table_cbs_cpu():
    """The CBS CPU that the fake timpani-o placed (its table, as the real
    timpani-n prints partition_cpu, main.cpp:1120-1122); "-" if none."""
    path = fk.shared() / "o_cbs_cpu"
    if not fk.wait_file(path, TABLE_WAIT_S):
        return "-"
    return path.read_text().strip()


def say_tt(tt):
    fk.say(f"[main] Registered task in BPF: tt_task tid={tt[1]} type=TT "
           "hash=0x1")
    fk.set_policy(tt[0], tt[1], 7)


def say_cbs(cbs):
    cpu = table_cbs_cpu()
    fk.say(f"[main] Registered CBS task in BPF: cbs_task tid={cbs[1]} "
           f"cpu={cpu} budget=2000us period=18000us hash=0x2")
    fk.set_policy(cbs[0], cbs[1], 7)
    if fk.has("evt_object"):
        fk.say("[main] Activated L2 Event source cbs_task")


def register(ids):
    with_tt = TT_ID in ids
    tt = fk.find_tid("tt_task") if with_tt else None
    cbs = fk.find_tid("cbs_task") if CBS_ID in ids else None
    if with_tt and (tt is None or fk.has("task_not_found")):
        fk.say(NOT_FOUND["tt_task"], sys.stderr)
        return
    if tt is not None:
        say_tt(tt)
    if fk.has("two_tables") and tt is not None and cbs is not None:
        (fk.shared() / "applied_1").write_text("")
        time.sleep(0.3)
        fk.say(f"[main] Registered task in BPF: tt_task tid={tt[1]} "
               "type=TT hash=0x1")
    if cbs is not None:
        say_cbs(cbs)
    name = "applied_2" if fk.has("two_tables") and cbs else "applied_1"
    (fk.shared() / name).write_text("")


def wanted(ids):
    return [name for name, wid in (("cbs_task", CBS_ID), ("tt_task", TT_ID))
            if wid in ids]


def bind_present(names, state):
    """Bind the tasks that exist (and, with l2_check, may run on their
    CPU); the names left over."""
    left = []
    for name in names:
        task = fk.find_tid(name)
        if task is None:
            fk.say(NOT_FOUND[name], sys.stderr)
            left.append(name)
        elif name == "tt_task":
            say_tt(task)
        elif fk.has("l2_check") and not fake_l2_check.may_bind(
                task, table_cbs_cpu(), state):
            left.append(name)
        else:
            say_cbs(task)
    return left


def apply_checked(ids, state, number=1):
    """A table of the source with the allowed-CPU check."""
    fk.say("[main] Received table: 1 hyperperiod=180000us partitions=2")
    left = bind_present(wanted(ids), state)
    if left:
        fk.say("[main] Table applied with unresolved task(s): " +
               ",".join(left))
    state["ids"], state["unresolved"] = ids, left
    (fk.shared() / f"applied_{number}").write_text("")


def apply_tables(ids, state):
    """One table, or with l2_two_tables the TT workload alone first (the
    two calls of mock_pullpiri on both sides of a poll of timpani-o)."""
    if not fk.has("l2_two_tables"):
        apply_checked(ids, state)
        return
    apply_checked([TT_ID], state)
    time.sleep(0.3)
    apply_checked(ids, state, 2)


def is_found(name, state):
    task = fk.find_tid(name)
    if task is None or name != "cbs_task" or not fk.has("l2_check"):
        return task is not None
    return fake_l2_check.may_bind(task, table_cbs_cpu(), state)


def apply_late(ids, state):
    """A table before its tasks: unresolved names, TableApplied success."""
    names = [name for name in wanted(ids) if fk.find_tid(name) is None]
    for name in names:
        fk.say(NOT_FOUND[name], sys.stderr)
    fk.say("[main] Table applied with unresolved task(s): " + ",".join(names))
    state["ids"], state["unresolved"] = ids, names
    (fk.shared() / "applied_1").write_text("")


def late_scan(state):
    found = [n for n in state.get("unresolved", ()) if is_found(n, state)]
    if fk.has("l2_reapplies") and state.get("bound"):
        found = ["cbs_task"]
    if not found:
        return
    fk.say(f"[main] Late binding: found {','.join(found)}; applying the "
           "stored table again")
    if fk.has("olost"):       # main.cpp apply_full_table, every apply
        fk.say(fake_olost.RECEIVED)
    if fk.has("l2_apply_error"):
        fk.say("[main] Late binding apply error: CBS state update failed: "
               "cbs_task", sys.stderr)
    state["unresolved"] = bind_present(wanted(state["ids"]), state)
    state["bound"] = not state["unresolved"]
    fk.say("[main] Late binding done: unresolved=" +
           (",".join(state["unresolved"]) or "-"))


def start_monitor(pid, tid):
    if fk.has("tt_monitor"):
        fk.set_policy(pid, tid, MONITOR_POLICY, MONITOR_PRIORITY)


def main():
    pid = os.getpid()
    fk.write_process(sys.argv, [(pid, "timpani-n", N_ALLOWED),
                                (pid * 10 + 1, "timpani-n", N_ALLOWED),
                                (pid * 10 + 2, "timpani-n", N_ALLOWED)])
    (fk.shared() / "n_pid").write_text(str(pid))
    fk.ignore([name for name, mode in (("SIGINT", "n_ignores_sigint"),
                                       ("SIGTERM", "n_ignores_sigterm"))
               if fk.has(mode)])
    for number, mode in ((signal.SIGINT, "n_ignores_sigint"),
                         (signal.SIGTERM, "n_ignores_sigterm")):
        if not fk.has(mode):
            fk.on_signals(lambda num: detach_and_exit(0), [number])
    fk.say_memory_locked("[main]")
    if fk.has("n_bpf_fails"):
        # The runner answers the line with its stop signal: the status
        # stays 1 also when the signal arrives before the exit.
        fk.ignore(["SIGINT", "SIGTERM"])
        fk.say("Failed to load BPF programs.", sys.stderr)
        fk.exit_cleanly(1)
    if not fk.has("n_no_enable"):
        fk.set_sched_ext("enabled", "timpani")
    if "-g" in sys.argv:
        fk.say("[main] gpdata path: t26s2.gpdata")
        if not fk.has("n_no_gpdata_file"):
            open("t26s2.gpdata", "w").write(
                "tt_task          0 0 t26s2-C3 0 1 2 3 0\n")
    monitor = pid * 10 + 2
    start_monitor(pid, monitor)
    fk.say(EARLY_DMISS)
    if fk.has("evt_object"):
        write_evt_object()
    (fk.shared() / "n_connected").write_text("")
    state = {}
    if fk.wait_file(fk.shared() / "injected", 60):
        ids = (fk.shared() / "injected").read_text().split()
        if fk.has("l2_check"):
            apply_tables(ids, state)
        elif fk.has("late_binding"):
            apply_late(ids, state)
        else:
            register(ids)

    def tick():
        if fk.has("n_exits_on_recovery") and \
                (fk.shared() / "recovery").exists():
            detach_and_exit(0)
        late_scan(state)
        if fk.has("tt_monitor"):
            fk.add_run_time(pid, monitor, MONITOR_SLICE_NS)
        if fk.has("olost"):
            fake_olost.n_tick(state)

    fk.sleep_forever(tick)


if __name__ == "__main__":
    main()
