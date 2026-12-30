#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Fake timpani-o for the case-runner tests (runner.md 8.1).

Prints the readiness lines of timpani-o with its logger prefix
"HH:MM:SS.mmm [I] " (timpani-o/src/tlog.h:79-86), adds LISTEN rows for
50052 and 50060 to the fake /proc/net/tcp, and answers the files of the
other fakes: n_connected -> "Node connected", injected -> placement lines,
applied_<k> -> "TableApplied". The CBS CPU it places goes to
shared/o_cbs_cpu, the table that the fake timpani-n reads. Like the real
worst-fit (timpani-o/src/global_scheduler.cpp:417-431 at a912c6b, ties to
the first CPU): the last CPU of the node file when the TT workload is in
the table (the TT task takes the first), else the first CPU. It ignores
SIGINT, so the tests show that the runner stops timpani-o with SIGTERM
(runner.md 6.6 step 4); SIGTERM ends it by the default action, as for
the real program (no handler, timpani-o/src/main.cpp:210).
In mode olost a second instance of the run answers as a timpani-o without a
schedule (fake_olost.py).
Modes: o_never_listens, o2_never_listens, o_bad_config, table_fails,
table_never (no TableApplied line).
"""
import os
import re
import signal
import sys
import time

import fake_olost
import fakelib as fk


def log(text):
    now = time.time()
    stamp = time.strftime("%H:%M:%S", time.localtime(now))
    fk.say(f"{stamp}.{int(now * 1000) % 1000:03d} [I] {text}")


def node_cpus(path):
    text = open(path).read()
    match = re.search(r"available_cpus:\s*\[([^\]]*)\]", text)
    return [int(x) for x in match.group(1).split(",")]


def cbs_cpu_of(cpus, with_tt):
    """Worst-fit: the CPU without the TT task, else the first one."""
    return cpus[-1] if with_tt else cpus[0]


def main():
    argv = sys.argv
    fk.write_process(argv, [(os.getpid(), "timpani-o", "0-1")])
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    fk.on_signals(lambda num: fk.die_by(num), [signal.SIGTERM])
    if fk.has("o_bad_config"):
        log("Failed to load node configuration")
        fk.exit_cleanly(1)
    second = fake_olost.is_second_o()
    if fk.has("o2_never_listens" if second else "o_never_listens"):
        fk.sleep_forever()
    cpus = node_cpus(fk.option(argv, "-c"))
    log("SchedInfoServer (with RecoveryService) listening on port 50052")
    log("OrchestratorServer listening on port 50060")
    log("Loaded node configuration")
    fk.say(f"  Node: t26s2 | CPUs: {len(cpus)} | Memory: 0MB | Arch: ")
    fk.say(f"    Available CPUs: [{', '.join(map(str, cpus))}]")
    fk.add_net_row("tcp", 50052, "0A")
    fk.add_net_row("tcp", 50060, "0A")
    state = {"connected": False, "injected": False, "applied": 0}

    if second:
        fk.atomic_write(fk.shared() / "o2_ready", "")
        fk.sleep_forever(lambda: fake_olost.second_o_tick(state))

    def tick():
        shared = fk.shared()
        if not state["connected"] and (shared / "n_connected").exists():
            state["connected"] = True
            fk.say("[Orchestrator] Node connected: t26s2")
        if not state["injected"] and (shared / "injected").exists():
            state["injected"] = True
            ids = (shared / "injected").read_text().split()
            if "fcw_producer_tt" in ids:
                fk.say(f"  TT workload 'fcw_producer_tt' → CPU {cpus[0]} "
                       "(util 0.10)")
            if "verify_wl_cbs" in ids:
                cbs_cpu = cbs_cpu_of(cpus, "fcw_producer_tt" in ids)
                fk.say(f"  CBS task 'cbs_task' → CPU {cbs_cpu} "
                       "(util 0.10)")
                # The table to timpani-n carries this CPU (partition_cpu).
                fk.atomic_write(shared / "o_cbs_cpu", str(cbs_cpu))
        while not fk.has("table_never") and \
                (shared / f"applied_{state['applied'] + 1}").exists():
            state["applied"] += 1
            failed = fk.has("table_fails") or (
                fk.has("table2_fails") and state["applied"] == 2)
            ok = 0 if failed else 1
            fk.say(f"[Orchestrator] TableApplied from t26s2 "
                   f"table=t{state['applied']} success={ok}")

    fk.sleep_forever(tick)


if __name__ == "__main__":
    main()
