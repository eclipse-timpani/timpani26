#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Fake fault_sink.py (misc.md 1.6): LISTEN row for --port, the stdout line
"listening port=<p> address=127.0.0.1 t=<unix>", a summary line in --out on
SIGTERM; in mode olost the fault lines of fake_olost.py. Mode:
sink_never_listens."""
import os
import signal
import sys
import time

import fake_olost
import fakelib as fk


def main():
    port = int(fk.option(sys.argv, "--port"))
    out = fk.option(sys.argv, "--out")
    fk.write_process(["python3", "-u"] + sys.argv,
                     [(os.getpid(), "python3", "0-1")])

    def finish(_num):
        with open(out, "a") as sink:
            sink.write("stop t=1.0\nsummary faults=0 type_UNKNOWN=0 "
                       "type_DMISS=0 type_other=0 first_t=n/a last_t=n/a\n")
        fk.exit_cleanly(0)

    fk.on_signals(finish, [signal.SIGTERM, signal.SIGINT])
    with open(out, "x") as sink:
        sink.write("fault_sink_version=1\n")
    if fk.has("sink_never_listens"):
        fk.sleep_forever()
    fk.add_net_row("tcp", port, "0A")
    fk.say(f"listening port={port} address=127.0.0.1 t={time.time():.3f}")
    state = {}
    fk.sleep_forever(lambda: fake_olost.sink_tick(out, state))


if __name__ == "__main__":
    main()
