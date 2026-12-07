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
With mode evt_object it also creates /dev/shm/timpani_evt with the slot
of cbs_task (layout of sample-apps/src/timpani_evt_shm.h), prints the
activation line of main.cpp:1201-1202 and removes the object on exit,
as the real one does (evt_runtime.cpp EvtRuntime::stop).
Modes: n_ignores_sigint, n_ignores_sigterm, n_no_enable, n_bpf_fails,
task_not_found, two_tables, n_no_gpdata_file, n_exits_on_recovery,
evt_object.
"""
import os
import signal
import struct
import sys
import time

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
EVT_SLOT = 3
# arrivals, accepted, overflow, revoked, started, completed, discarded,
# cancelled, abandoned, missed, mit_viol: the counts of the fake evttask.
EVT_COUNTS = (10, 10, 0, 0, 10, 10, 0, 0, 0, 0, 0)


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
    remove_evt_object()
    fk.exit_cleanly(status, lambda: fk.set_sched_ext("disabled", None))


def table_cbs_cpu():
    """The CBS CPU that the fake timpani-o placed (its table, as the real
    timpani-n prints partition_cpu, main.cpp:1120-1122); "-" if none."""
    path = fk.shared() / "o_cbs_cpu"
    if not fk.wait_file(path, TABLE_WAIT_S):
        return "-"
    return path.read_text().strip()


def register(ids):
    tt = fk.find_tid("tt_task")
    cbs = fk.find_tid("cbs_task") if "verify_wl_cbs" in ids else None
    if tt is None or fk.has("task_not_found"):
        fk.say("[main] Task not found in /proc: tt_task", sys.stderr)
        return
    fk.say(f"[main] Registered task in BPF: tt_task tid={tt[1]} type=TT "
           "hash=0x1")
    fk.set_policy(tt[0], tt[1], 7)
    if fk.has("two_tables") and cbs is not None:
        (fk.shared() / "applied_1").write_text("")
        time.sleep(0.3)
        fk.say(f"[main] Registered task in BPF: tt_task tid={tt[1]} "
               "type=TT hash=0x1")
    if cbs is not None:
        cpu = table_cbs_cpu()
        fk.say(f"[main] Registered CBS task in BPF: cbs_task tid={cbs[1]} "
               f"cpu={cpu} budget=2000us period=18000us hash=0x2")
        fk.set_policy(cbs[0], cbs[1], 7)
        if fk.has("evt_object"):
            fk.say("[main] Activated L2 Event source cbs_task")
    name = "applied_2" if fk.has("two_tables") and cbs else "applied_1"
    (fk.shared() / name).write_text("")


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
    if fk.has("n_bpf_fails"):
        fk.say("Failed to load BPF programs.", sys.stderr)
        fk.exit_cleanly(1)
    if not fk.has("n_no_enable"):
        fk.set_sched_ext("enabled", "timpani")
    if "-g" in sys.argv:
        fk.say("[main] gpdata path: t26s2.gpdata")
        if not fk.has("n_no_gpdata_file"):
            open("t26s2.gpdata", "w").write(
                "tt_task          0 0 t26s2-C3 0 1 2 3 0\n")
    fk.say(EARLY_DMISS)
    if fk.has("evt_object"):
        write_evt_object()
    (fk.shared() / "n_connected").write_text("")
    if fk.wait_file(fk.shared() / "injected", 60):
        register((fk.shared() / "injected").read_text().split())

    def tick():
        if fk.has("n_exits_on_recovery") and \
                (fk.shared() / "recovery").exists():
            detach_and_exit(0)

    fk.sleep_forever(tick)


if __name__ == "__main__":
    main()
