#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Fake mock_radar_producer: threads mock_radar_prod and tt_task
(libtimpani_rt.cpp:165), the lines of mock_radar_producer.cpp:137 and
libtimpani_rt.cpp:157-158. Modes: producer_no_shm; producer_frames (frame
lines in the format of mock_radar_producer.cpp, period 20.00 ms, which
app_log_stats.py and the series S trace cut read)."""
import os

import fake_apps
import fakelib as fk


FULL_FRAME = ("[radar] frame {:5d} |  10.00 m | PUBLISH | period  20.00 ms "
              "| jitter +0.00 ms | cpu   0.01 ms | resp   0.02 ms")


def main():
    pid = os.getpid()
    allowed = fake_apps.cpus()
    threads = [(pid, "mock_radar_prod", allowed),
               (pid * 10 + 1, "tt_task", allowed)]
    shm = ("unavailable, logging-only fallback" if fk.has("producer_no_shm")
           else "connected")
    lines = [("[libtimpani_rt] timpani_rt_init: Library initialized "
              f"successfully. (/timpani_rt SHM: {shm})", None),
             ("[radar] Using ttsched futex wakeup (/timpani_ttsched "
              "SHM)...", None)]
    fake_apps.create_shm("timpani_ttsched")
    fake_apps.run(threads, lines, "[radar]",
                  frame_text=FULL_FRAME.format if fk.has("producer_frames")
                  else None)


if __name__ == "__main__":
    main()
