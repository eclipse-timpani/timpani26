# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Common part of the fake example applications (runner.md 8.1).

An application lists its threads in the fake /proc with the CPUs given by
the fake exec wrapper (FAKE_CPUS), creates its /dev/shm file with the
timpani_rt magic, prints its readiness lines and one frame line per 20 ms,
and exits 0 on SIGINT.
"""
import os
import signal
import struct
import sys
import time

import fakelib as fk

FRAME_S = 0.02
TIMPANI_RT_MAGIC = 0x54525400


def create_shm(name):
    path = fk.root() / "dev" / "shm" / name
    if not path.exists():
        path.write_bytes(struct.pack("<I", TIMPANI_RT_MAGIC) + bytes(60))


def run(threads, ready_lines, prefix, dies=None, frame_text=None):
    """frame_text(seq): the text of a frame line (default: a short one)."""
    frame_text = frame_text or (lambda seq: f"{prefix} frame {seq:5d} "
                                            "cpu 0.01 ms")
    fk.write_process(sys.argv, threads)
    fk.on_signals(lambda num: fk.exit_cleanly(0), [signal.SIGINT])
    for line, stream in ready_lines:
        fk.say(line, stream)
    started = None
    seq = 0
    while True:
        seq += 1
        fk.say(frame_text(seq))
        if dies is not None and (fk.shared() / "applied_1").exists():
            started = started or time.monotonic()
            if time.monotonic() - started > dies:
                fk.exit_cleanly(3)
        time.sleep(FRAME_S)


def cpus():
    return os.environ.get("FAKE_CPUS", "0-1")
