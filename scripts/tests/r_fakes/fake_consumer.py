#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Fake fcw_consumer: threads fcw_consumer x2 and cbs_task (fcw_consumer.cpp
:66, vsomeip.hpp:168), the readiness lines of vsomeip.hpp:167 and
libtimpani_rt.cpp:157-158, a UDP row for 30490.
Modes: consumer_wrong_threads, consumer_bind_fails, consumer_rx_on_tt,
consumer_dies_in_window, new_tree (the P1 sample: the helper thread
fcw_log, the Event source line in place of the libtimpani_rt line, no
/dev/shm/timpani_rt)."""
import os
import sys

import fake_apps
import fakelib as fk

DIES_AFTER_S = 0.45


def main():
    pid = os.getpid()
    allowed = fake_apps.cpus()
    rx_cpus = os.environ["FAKE_TT_CPU"] if fk.has("consumer_rx_on_tt") \
        else allowed
    threads = [(pid, "fcw_consumer", allowed),
               (pid * 10 + 1, "fcw_consumer", rx_cpus)]
    if not fk.has("consumer_wrong_threads"):
        threads.append((pid * 10 + 2, "cbs_task", allowed))
    if fk.has("new_tree"):
        threads.append((pid * 10 + 3, "fcw_log", allowed))
        lines = [("[fcw] Event source opened: cbs_task (libtimpani_evt)",
                  None)]
    else:
        lines = [("[libtimpani_rt] timpani_rt_init: Library initialized "
                  "successfully. (/timpani_rt SHM: connected)", None)]
    if fk.has("consumer_bind_fails"):
        lines.append(("[vsomeip-mock] Bind failed on port 30490. Starting "
                      "in client-only mode.", sys.stderr))
    else:
        lines.append(("[vsomeip-mock] Listening for SOME/IP packets on "
                      "port 30490", None))
        fk.add_net_row("udp", 30490, "07")
    if not fk.has("new_tree"):
        fake_apps.create_shm("timpani_rt")
    dies = DIES_AFTER_S if fk.has("consumer_dies_in_window") else None
    fake_apps.run(threads, lines, "[fcw]", dies)


if __name__ == "__main__":
    main()
