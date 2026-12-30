#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Send one recovery STOP for a workload to timpani-o.

In a full system Pullpiri sends this request (RecoveryService,
EnforceRecoveryPolicy). scripts/mock_pullpiri.py only adds workloads, so a
verification that needs a STOP uses this tool. timpani-o serves the request
on the port of its SchedInfo service (option -s, default 50052).

The tool sends the request once and prints what it sent and the answer, one
fact per line. It needs the Python environment of scripts/mock_pullpiri.py
(scripts/requirements.txt).

Usage:
    recovery_stop.py --workload-id <id> [--host localhost] [--port 50052]
                     [--timeout-s 5]
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from typing import Optional, Sequence

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SCRIPTS_DIR)


EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2

DEFAULT_HOST = "localhost"
DEFAULT_PORT = 50052
DEFAULT_TIMEOUT_S = 5.0
STATUS_OK = 0
MS_PER_S = 1000.0


def load_modules():
    """The gRPC package and the generated modules of scripts/.

    Loaded on demand: a wrong argument or a missing package then gives the
    error line of this tool, not a traceback.
    """
    import grpc
    import schedinfo_pb2
    import schedinfo_pb2_grpc
    return grpc, schedinfo_pb2, schedinfo_pb2_grpc


def build_command(workload_id: str) -> "schedinfo_pb2.RecoveryCommand":
    if not workload_id:
        raise ValueError("the workload id is empty")
    _, schedinfo_pb2, _ = load_modules()
    return schedinfo_pb2.RecoveryCommand(
        workload_id=workload_id,
        recovery_policy=schedinfo_pb2.RECOVERY_STOP)


def send_stop(stub, workload_id: str, timeout_s: float) -> int:
    """Send the STOP and return the status of the answer."""
    response = stub.EnforceRecoveryPolicy(build_command(workload_id),
                                          timeout=timeout_s)
    return response.status


def positive(text: str) -> float:
    value = float(text)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be greater than 0")
    return value


def port_number(text: str) -> int:
    value = int(text)
    if not 0 < value < 65536:
        raise argparse.ArgumentTypeError("must be a port number")
    return value


def main(argv: Optional[Sequence[str]] = None, make_stub=None) -> int:
    parser = argparse.ArgumentParser(
        description="Send one recovery STOP for a workload to timpani-o.")
    parser.add_argument("--workload-id", required=True)
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=port_number, default=DEFAULT_PORT)
    parser.add_argument("--timeout-s", type=positive,
                        default=DEFAULT_TIMEOUT_S)
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:
        return EXIT_OK if stop.code == 0 else EXIT_USAGE
    if not args.workload_id:
        print("error: the workload id is empty", file=sys.stderr)
        return EXIT_USAGE

    try:
        grpc, _, schedinfo_pb2_grpc = load_modules()
    except ImportError as error:
        print(f"error: the Python environment of scripts/mock_pullpiri.py "
              f"is needed (scripts/requirements.txt): {error}",
              file=sys.stderr)
        return EXIT_ERROR

    target = f"{args.host}:{args.port}"
    print(f"target={target}")
    print(f"workload_id={args.workload_id}")
    print("recovery_policy=RECOVERY_STOP")
    channel = None
    try:
        if make_stub is None:
            channel = grpc.insecure_channel(target)
            stub = schedinfo_pb2_grpc.RecoveryServiceStub(channel)
        else:
            stub = make_stub(target)
        print(f"sent_unix={time.time():.3f}", flush=True)
        started_s = time.monotonic()
        status = send_stop(stub, args.workload_id, args.timeout_s)
        elapsed_ms = (time.monotonic() - started_s) * MS_PER_S
    except grpc.RpcError as error:
        print(f"error: the request failed: {error}", file=sys.stderr)
        return EXIT_ERROR
    finally:
        if channel is not None:
            channel.close()

    print(f"answer_ms={elapsed_ms:.1f}")
    print(f"status={status}")
    return EXIT_OK if status == STATUS_OK else EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
