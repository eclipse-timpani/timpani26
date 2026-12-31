#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Reader of the log FIFO of timpani-n that can stop reading (issue #130).

Usage:
    stuck_reader.py --fifo FIFO --out FILE --hold HOLD_FILE

Copies what arrives in FIFO to FILE. While HOLD_FILE exists it reads nothing.
It first fills the pipe with filler lines, so that the next write of timpani-n
blocks at once and not only after the 64 KiB of the pipe. The filler lines are
left out of FILE. SIGTERM: copies what is left, then ends.
"""

import argparse
import os
import signal
import sys
import time

FILLER = b"#pipe-filler\n"
POLL_S = 0.05
CHUNK = 65536


def fill(fd):
    """Write filler lines until the pipe takes no more. Returns the bytes."""
    total = 0
    while True:
        try:
            total += os.write(fd, FILLER)
        except BlockingIOError:
            return total


def say(text):
    print(f"{time.time():.3f} {text}", flush=True)


def run(fifo, out_path, hold):
    stop = []
    signal.signal(signal.SIGTERM, lambda *_: stop.append(1))
    # Both ends: the FIFO is ready before timpani-n opens it, and there is no
    # end of file. Non-blocking for this process only (own open file).
    fd = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)
    held = False
    rest = b""
    say("ready")
    with open(out_path, "wb", buffering=0) as out:
        while True:
            if os.path.exists(hold) and not stop:
                if not held:
                    held = True
                    say(f"hold filled={fill(fd)}")
                time.sleep(POLL_S)
                continue
            if held:
                held = False
                say("resume")
            try:
                data = os.read(fd, CHUNK)
            except BlockingIOError:
                if stop:
                    break
                time.sleep(POLL_S)
                continue
            lines = (rest + data).split(b"\n")
            rest = lines.pop()
            out.write(b"".join(line + b"\n" for line in lines
                               if line + b"\n" != FILLER))
        out.write(rest)
    say("end")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fifo", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--hold", required=True)
    args = parser.parse_args(argv)
    return run(args.fifo, args.out, args.hold)


if __name__ == "__main__":
    sys.exit(main())
