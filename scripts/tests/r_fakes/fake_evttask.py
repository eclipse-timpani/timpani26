#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Fake evttask (sample-apps/src/evttask.c): threads evttask, cbs_task
(--name) and evt_poster, no output until SIGINT (with mode mem_lock the
memory lock line first), then the EVTTASK summary line (evttask.c:556-561)
and exit 0. Mode: evttask_wrong_threads."""
import os
import signal
import sys

import fake_apps
import fakelib as fk

SUMMARY = ("EVTTASK name={name} posted=12 accepted=10 rejected_inactive=2 "
           "rejected_full=0 rejected_inval=0 received=10 done=10 "
           "done_inactive=0 late=0 order_errors=0 pending=0 unfinished=0 "
           "unexpected=0 poster_skipped=0 result=PASS")


def main():
    pid = os.getpid()
    allowed = fake_apps.cpus()
    name = fk.option(sys.argv, "--name", "cbs_task")
    threads = [(pid, "evttask", allowed),
               (pid * 10 + 1, "evt_poster", allowed)]
    if not fk.has("evttask_wrong_threads"):
        threads.append((pid * 10 + 2, name, allowed))
    fk.say_memory_locked("evttask:", sys.stderr)
    fk.write_process(sys.argv, threads)
    fk.on_signals(lambda num: (fk.say(SUMMARY.format(name=name)),
                               fk.exit_cleanly(0)), [signal.SIGINT])
    fk.sleep_forever()


if __name__ == "__main__":
    main()
