#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Answer and record the faults that timpani-o forwards.

timpani-o forwards every fault of timpani-n to the FaultService of
Pullpiri (schedinfo.v1.FaultService/NotifyFault). Without a listener it
waits up to 1 s per fault and queues a retry. This tool is that listener
for a verification run: it answers every request at once with status 0,
which timpani-o counts as delivered, and writes one line per fault, so that
the faults that timpani-o forwarded can be counted.

The one file it writes is the one given with --out; an existing file is not
overwritten. Stop it with SIGINT or SIGTERM. It needs the Python
environment of scripts/mock_pullpiri.py (scripts/requirements.txt).

Lines of the record (one per event, each flushed):
    fault_sink_version=2
    listening port=<n> address=<host> t=<unix time>
    fault t=<unix time> workload_id=<..> node_id=<..> task_name=<..>
          type=<UNKNOWN|DMISS|BUDGET_EXCEED|WATCHDOG|MIT_VIOLATION|
          INVALID_<n>> cumulative_dmiss=<n> type_value=<n> count=<n|n/a>
    stop signal=<SIGTERM|SIGINT|n/a> t=<unix time>
    summary faults=<n> type_UNKNOWN=<n> type_DMISS=<n> type_other=<n>
            first_t=<unix time|n/a> last_t=<unix time|n/a>
Standard output carries the listening and the summary line only.

The summary line counts UNKNOWN and DMISS by name and every other type
as type_other (its format is unchanged since version 1). count is n/a when
the generated stubs have no count field (stubs older than 1678138).

Usage:
    fault_sink.py --out <new file> [--port 50071] [--host 127.0.0.1]
                  [--stubs-dir DIR]
--stubs-dir: the directory of schedinfo_pb2.py and schedinfo_pb2_grpc.py
(default: scripts/ of this tree). The case runner gives the scripts/
directory of the code under test, whose stubs know the fault types and
the count field of that code.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import signal
import sys
import threading
import time
from dataclasses import dataclass
from typing import (Any, Callable, List, Optional, Sequence, TextIO, Tuple)

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SCRIPTS_DIR)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2

VERSION = 2                  # 2: fault lines end with type_value= count=
MISSING = "n/a"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 50071
PORT_MIN = 1
PORT_MAX = 65535
WORKER_THREADS = 4
STOP_GRACE_S = 1.0
WAIT_SLICE_S = 0.2
STATUS_OK = 0
# The types counted by name in the summary line (version 1 format).
FAULT_TYPE_NAMES = {0: "UNKNOWN", 1: "DMISS"}
# schedinfo.proto enum FaultType at 1678138 (schedinfo.proto:94-106).
TYPE_NAMES = {0: "UNKNOWN", 1: "DMISS", 2: "BUDGET_EXCEED", 3: "WATCHDOG",
              4: "MIT_VIOLATION"}
# gRPC enables SO_REUSEPORT on Linux by default; then a second listener on
# the same port would not fail, and a busy port would go unnoticed.
GRPC_OPTIONS = (("grpc.so_reuseport", 0),)
PRINTABLE_MIN = 33
PRINTABLE_MAX = 126
QUOTED_CHARACTERS = frozenset('"=')
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM)


@dataclass(frozen=True)
class FaultRecord:
    t_unix: float
    workload_id: str
    node_id: str
    task_name: str
    type_value: int
    cumulative_dmiss: int
    count: Optional[int] = None       # None: the stubs have no count field


@dataclass(frozen=True)
class SinkSummary:
    faults: int
    per_type: Tuple[Tuple[str, int], ...]
    other: int
    first_t: Optional[float]
    last_t: Optional[float]


class BindError(Exception):
    """The server could not listen on the address."""


def display_path(path: str) -> str:
    """The path with a leading home directory written as $HOME."""
    home = os.path.expanduser("~")
    if home not in ("", "/") and (path == home or path.startswith(home + "/")):
        return "$HOME" + path[len(home):]
    return path


def load_modules(stubs_dir: Optional[str] = None) -> Tuple[Any, Any, Any]:
    """The gRPC package and the generated modules of scripts/ (or of
    stubs_dir, searched first).

    Loaded on demand: a wrong argument or a missing package then gives the
    error line of this tool, not a traceback.
    """
    if stubs_dir is not None:
        sys.path.insert(0, stubs_dir)
    import grpc
    import schedinfo_pb2
    import schedinfo_pb2_grpc
    return grpc, schedinfo_pb2, schedinfo_pb2_grpc


def type_name(value: int) -> str:
    return TYPE_NAMES.get(value, f"INVALID_{value}")


def format_value(text: str) -> str:
    """The text as is if it is one plain word, else quoted and escaped."""
    plain = bool(text) and all(
        PRINTABLE_MIN <= ord(character) <= PRINTABLE_MAX
        and character not in QUOTED_CHARACTERS for character in text)
    return text if plain else json.dumps(text)


def record_from_request(request: Any, now: Callable[[], float]) -> FaultRecord:
    return FaultRecord(t_unix=now(), workload_id=str(request.workload_id),
                       node_id=str(request.node_id),
                       task_name=str(request.task_name),
                       type_value=int(request.type),
                       cumulative_dmiss=int(request.cumulative_dmiss),
                       count=request_count(request))


def request_count(request: Any) -> Optional[int]:
    """The count field, None if the generated stubs do not have it."""
    value = getattr(request, "count", None)
    return None if value is None else int(value)


def format_fault(record: FaultRecord) -> str:
    return (f"fault t={record.t_unix:.6f} "
            f"workload_id={format_value(record.workload_id)} "
            f"node_id={format_value(record.node_id)} "
            f"task_name={format_value(record.task_name)} "
            f"type={type_name(record.type_value)} "
            f"cumulative_dmiss={record.cumulative_dmiss} "
            f"type_value={record.type_value} "
            f"count={MISSING if record.count is None else record.count}")


def format_listening(port: int, host: str, t_unix: float) -> str:
    return f"listening port={port} address={host} t={t_unix:.6f}"


def format_stop(signal_name: str, t_unix: float) -> str:
    return f"stop signal={signal_name} t={t_unix:.6f}"


def summarize(records: Sequence[FaultRecord]) -> SinkSummary:
    per_type = tuple(
        (name, sum(1 for item in records if item.type_value == value))
        for value, name in sorted(FAULT_TYPE_NAMES.items()))
    other = sum(1 for item in records
                if item.type_value not in FAULT_TYPE_NAMES)
    return SinkSummary(
        faults=len(records), per_type=per_type, other=other,
        first_t=records[0].t_unix if records else None,
        last_t=records[-1].t_unix if records else None)


def format_time(t_unix: Optional[float]) -> str:
    return MISSING if t_unix is None else f"{t_unix:.6f}"


def format_summary(summary: SinkSummary) -> str:
    counts = " ".join(f"type_{name}={count}"
                      for name, count in summary.per_type)
    return (f"summary faults={summary.faults} {counts} "
            f"type_other={summary.other} "
            f"first_t={format_time(summary.first_t)} "
            f"last_t={format_time(summary.last_t)}")


class FaultLog:
    """The faults received so far; each is emitted as one line at once."""

    def __init__(self, emit: Callable[[str], None]) -> None:
        self._emit = emit
        self._lock = threading.Lock()
        self._records: Tuple[FaultRecord, ...] = ()

    def add(self, record: FaultRecord) -> None:
        with self._lock:
            # Emit first: a line that cannot be written is not counted.
            self._emit(format_fault(record))
            self._records = self._records + (record,)

    def records(self) -> Tuple[FaultRecord, ...]:
        with self._lock:
            return self._records


class SinkServicer:
    """NotifyFault of schedinfo.v1.FaultService: record, answer status 0."""

    def __init__(self, make_response: Callable[..., Any], log: FaultLog,
                 now: Callable[[], float]) -> None:
        self._make_response = make_response
        self._log = log
        self._now = now

    def NotifyFault(self, request: Any, context: Any) -> Any:  # noqa: N802
        self._log.add(record_from_request(request, self._now))
        return self._make_response(status=STATUS_OK)


def listen_address(host: str, port: int) -> str:
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def start_server(grpc_module: Any, stubs_grpc: Any, servicer: SinkServicer,
                 host: str, port: int,
                 make_server: Optional[Callable[..., Any]] = None
                 ) -> Tuple[Any, int]:
    """Start the server; return it and the port it listens on."""
    executor = concurrent.futures.ThreadPoolExecutor(
        max_workers=WORKER_THREADS)
    if make_server is None:
        server = grpc_module.server(executor, options=GRPC_OPTIONS)
    else:
        server = make_server(executor, GRPC_OPTIONS)
    stubs_grpc.add_FaultServiceServicer_to_server(servicer, server)
    try:
        bound = server.add_insecure_port(listen_address(host, port))
    except RuntimeError as error:
        executor.shutdown(wait=False)
        raise BindError(str(error)) from error
    if bound == 0:
        executor.shutdown(wait=False)
        raise BindError("port in use")
    server.start()
    return server, bound


def wait_for_stop(should_stop: Callable[[], bool],
                  sleep: Callable[[float], None]) -> None:
    while not should_stop():
        sleep(WAIT_SLICE_S)


def port_number(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a port number") from None
    if not PORT_MIN <= value <= PORT_MAX:
        raise argparse.ArgumentTypeError(
            f"must be {PORT_MIN} to {PORT_MAX}")
    return value


def host_text(text: str) -> str:
    if not text:
        raise argparse.ArgumentTypeError("must not be empty")
    return text


def parse_args(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Answer and record the faults that timpani-o forwards.")
    parser.add_argument("--out", required=True,
                        help="new file for the record")
    parser.add_argument("--port", type=port_number, default=DEFAULT_PORT)
    parser.add_argument("--host", type=host_text, default=DEFAULT_HOST)
    parser.add_argument("--stubs-dir", type=host_text, default=None)
    return parser.parse_args(argv)


def run_sink(out: TextIO, args: argparse.Namespace, modules: Tuple[Any, ...],
             make_server: Optional[Callable[..., Any]],
             should_stop: Callable[[], bool], now: Callable[[], float],
             received: List[str]) -> int:
    """Serve until a stop is requested; write every line of the record."""
    grpc_module, schedinfo_pb2, stubs_grpc = modules

    def emit(line: str) -> None:
        out.write(line + "\n")
        out.flush()

    emit(f"fault_sink_version={VERSION}")
    log = FaultLog(emit)
    servicer = SinkServicer(
        lambda **fields: schedinfo_pb2.Response(**fields), log, now)
    try:
        server, port = start_server(grpc_module, stubs_grpc, servicer,
                                    args.host, args.port, make_server)
    except BindError as error:
        print(f"error: cannot listen on {args.host}:{args.port}: {error}",
              file=sys.stderr)
        return EXIT_ERROR
    listening = format_listening(port, args.host, now())
    emit(listening)
    print(listening, flush=True)
    wait_for_stop(should_stop, time.sleep)
    stop_t = now()
    server.stop(grace=STOP_GRACE_S).wait()
    emit(format_stop(received[0] if received else MISSING, stop_t))
    summary = format_summary(summarize(log.records()))
    emit(summary)
    print(summary, flush=True)
    return EXIT_OK


def main(argv: Optional[Sequence[str]] = None,
         modules: Optional[Callable[[], Tuple[Any, Any, Any]]] = None,
         make_server: Optional[Callable[..., Any]] = None,
         should_stop: Optional[Callable[[], bool]] = None,
         now: Callable[[], float] = time.time) -> int:
    try:
        args = parse_args(argv)
    except SystemExit as stop:
        return EXIT_OK if stop.code == 0 else EXIT_USAGE
    try:
        loaded = (modules or (lambda: load_modules(args.stubs_dir)))()
    except (ImportError, RuntimeError) as error:
        # RuntimeError: the generated module refuses a grpcio that is older
        # than the one it was generated with.
        print(f"error: the Python environment of scripts/mock_pullpiri.py "
              f"is needed (scripts/requirements.txt): {error}",
              file=sys.stderr)
        return EXIT_ERROR
    received: List[str] = []

    def request_stop(signum: int, _frame: Any) -> None:
        received.append(signal.Signals(signum).name)

    previous = {number: signal.signal(number, request_stop)
                for number in STOP_SIGNALS}
    try:
        # "x": fail if the file exists, so a record is never overwritten.
        with open(args.out, "x", encoding="utf-8") as out:
            return run_sink(out, args, loaded, make_server,
                            should_stop or (lambda: bool(received)), now,
                            received)
    except FileExistsError:
        print(f"error: {display_path(args.out)} exists; give a new file",
              file=sys.stderr)
        return EXIT_ERROR
    except OSError as error:
        print(f"error: cannot write {display_path(args.out)}: "
              f"{error.strerror}", file=sys.stderr)
        return EXIT_ERROR
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


if __name__ == "__main__":
    sys.exit(main())
