#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""Fake recovery_stop.py: the lines of TV/recovery_stop.py:111-133 and the
file FAKE_SHARED/recovery."""
import sys
import time

import fakelib as fk


def main():
    fk.say("target=127.0.0.1:50052")
    fk.say(f"workload_id={fk.option(sys.argv, '--workload-id')}")
    fk.say("recovery_policy=RECOVERY_STOP")
    fk.say(f"sent_unix={time.time():.3f}")
    (fk.shared() / "recovery").write_text("")
    fk.say("answer_ms=1.0")
    fk.say("status=0")


if __name__ == "__main__":
    main()
