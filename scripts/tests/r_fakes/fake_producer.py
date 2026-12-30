#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Fake mock_radar_producer: threads mock_radar_prod and tt_task
(libtimpani_rt.cpp:165), the lines of mock_radar_producer.cpp:137 and
libtimpani_rt.cpp:157-158. Modes: producer_no_shm; producer_frames (frame
lines in the format of mock_radar_producer.cpp, period 20.00 ms, which
app_log_stats.py and the series S trace cut read); new_tree (the P1 sample:
the helper thread radar_tx, the init line without the SHM part and the
header of print_banner); late_header (new_tree, but the header comes
LATE_HEADER_FRAME frames after the ready lines). With --tt-overrun-ms <ms>
it prints the line of mock_radar_producer.cpp:257. It handles no SIGSTOP or
SIGCONT: a stop shows as a gap in its frame lines, and it can end on
SIGINT only after a SIGCONT."""
import os
import sys

import fake_apps
import fakelib as fk


NEW_HEADER = ("[radar] per frame: period = wake-to-wake, jitter = period - "
              "20 ms, cpu = CPU time used, resp = wake->hand-over to "
              "radar_tx (send and print run there)")
FULL_FRAME = ("[radar] frame {:5d} |  10.00 m | PUBLISH | period  20.00 ms "
              "| jitter +0.00 ms | cpu   0.01 ms | resp   0.02 ms")
LATE_HEADER_FRAME = 50     # about 1 s after the ready lines


def main():
    pid = os.getpid()
    allowed = fake_apps.cpus()
    threads = [(pid, "mock_radar_prod", allowed),
               (pid * 10 + 1, "tt_task", allowed)]
    shm = ("unavailable, logging-only fallback" if fk.has("producer_no_shm")
           else "connected")
    init = ("[libtimpani_rt] timpani_rt_init: Library initialized "
            "successfully.")
    lines = [(init if fk.has("new_tree") else
              f"{init} (/timpani_rt SHM: {shm})", None),
             ("[radar] Using ttsched futex wakeup (/timpani_ttsched "
              "SHM)...", None)]
    if fk.has("new_tree"):
        threads.append((pid * 10 + 2, "radar_tx", allowed))
        if not fk.has("late_header"):
            lines.append((NEW_HEADER, None))
    overrun = fk.option(sys.argv, "--tt-overrun-ms")
    if overrun:
        lines.insert(0, (f"[mock_radar_producer] Injected TT overrun: "
                         f"+{overrun} ms CPU per period", None))
    fk.say_memory_locked("[mock_radar_producer]")
    fake_apps.create_shm("timpani_ttsched")
    fake_apps.run(threads, lines, "[radar]", frame_text=frame_text())


def frame_text():
    full = FULL_FRAME.format if fk.has("producer_frames") else None
    if not fk.has("late_header"):
        return full
    short = full or (lambda seq: f"[radar] frame {seq:5d} cpu 0.01 ms")
    return lambda seq: NEW_HEADER if seq == LATE_HEADER_FRAME else short(seq)


if __name__ == "__main__":
    main()
