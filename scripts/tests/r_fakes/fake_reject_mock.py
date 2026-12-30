#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Fake scripts/mock_pullpiri.py for the p_reject.py tests. It applies the
P1 admission rules of timpani-o to the one L2 task of --config, in the
order of schedinfo_service.cpp AddSchedInfo: deadline above period ->
PARAM_INVALID, a name stored under another workload_id -> PARAM_INVALID,
runtime/period above U_BOUND - U_OVERHEAD -> UTIL_EXCEEDED (the stored
entry is kept), else accepted and stored. It appends the line timpani-o
prints to the file FAKE_O_LOG and exits 1 on a reject, 0 on success,
like the real mock. Stored workloads: FAKE_SHARED/stored ("id name").
Mode reject_drops_entry: a rejected update erases the stored entry (the
bug that p_reject's "kept" line must catch); reject_exits_0 (the sender
exits 0 on a reject); probe_other_detail (the name clash is reported with
another detail text)."""
import os
import re
import sys
from pathlib import Path

import fakelib as fk

L2_ROOM = 0.80 - 0.02            # global_scheduler.h U_BOUND - U_OVERHEAD


def field(text, name):
    return re.search(rf"{name}:\s*(\S+)", text).group(1)


def stored():
    path = fk.shared() / "stored"
    if not path.exists():
        return {}
    return dict(line.split() for line in path.read_text().splitlines())


def store(entries):
    fk.atomic_write(fk.shared() / "stored",
                    "".join(f"{k} {v}\n" for k, v in entries.items()))


def log(text):
    with open(os.environ["FAKE_O_LOG"], "a") as out:
        out.write(f"10:26:43.002 [I] {text}\n")


def reject(code, workload, task, detail):
    log(f"Workload rejected: reason={code} workload={workload} node=t26s2 "
        f"task={task} detail={detail}")
    sys.exit(0 if fk.has("reject_exits_0") else 1)


def main():
    text = Path(fk.option(sys.argv, "--config")).read_text()
    workload, name = field(text, "workload_id"), field(text, "name")
    period, runtime = int(field(text, "period")), int(field(text, "runtime"))
    deadline = int(field(text, "deadline"))
    entries = stored()
    if deadline > period:
        reject("PARAM_INVALID", workload, name, "deadline above period")
    owner = next((k for k, v in entries.items()
                  if v == name and k != workload), None)
    if owner is not None:
        reject("PARAM_INVALID", workload, name,
               "another detail" if fk.has("probe_other_detail") else
               f"task name already used by workload '{owner}' on this node")
    if runtime / period > L2_ROOM:
        if fk.has("reject_drops_entry"):
            store({k: v for k, v in entries.items() if k != workload})
        reject("UTIL_EXCEEDED", workload, name, "node 't26s2': no room")
    store({**entries, workload: name})
    log(f"Successfully scheduled workload '{workload}' (1 total workload(s),"
        " 1 node(s))")
    print(f"[mock_pullpiri] Success for '{workload}' (status=0)")


if __name__ == "__main__":
    main()
