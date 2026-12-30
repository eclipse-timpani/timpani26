# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Records of the bundle R case runner (runner.md 6.4, 6.7-6.9):

- Record: result.txt, one "key=value" per line, flushed per line and also
  printed; the last value of a key counts.
- EventLog: runner.log, "t=<unix, 3 decimals> <event> [key=value ...]".
- Commands: commands.txt, one line per started process or tool.
- The scheduler keys computed from scx.txt (scx_watch.py lines
  "<event> t=<unix> state=<word> ...").
- The command lines of the statistics tools (6.8) and the irq snapshot
  writer, a thin wrapper over irq_delta (owner of that format).
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Callable, Dict, List, Optional, Sequence, Tuple

import irq_delta
from r_config import CBS_TASK, HOME_TEXT, Roots

NA = "n/a"
US_PER_S = 1_000_000
STATE_ENABLED = "enabled"
STATE_DISABLED = "disabled"
SCX_EVENT_CHANGE = "change"
SCX_STATE_EVENTS = ("start", "change", "heartbeat")
SCX_LINE_RE = re.compile(r"^(\w+) t=(\d+(?:\.\d+)?) state=(\S+)")
SCX_ENABLE_SEQ_RE = re.compile(r" enable_seq=\S+")
DISCARD_S = "10"
GPDATA_FILE = "t26s2.gpdata"
CLOCK_FILE = "clock.txt"
STAT_KEYS = ("n_stats", "o_stats", "app_stats", "irq_stats", "kmsg_stats",
             "gp_stats", "gpev_tt", "gpev_cbs")
EVT_STATS_KEY = "evt_stats"           # series E only, after STAT_KEYS
O2_STATS_KEY = "o2_stats"             # E-olost only, after EVT_STATS_KEY


def fmt3(value: Optional[float]) -> str:
    return NA if value is None else f"{value:.3f}"


def fmt6(value: Optional[float]) -> str:
    return NA if value is None else f"{value:.6f}"


def show_text(text: str, home: Path) -> str:
    """The text with the home directory printed as $HOME (C-4)."""
    return text.replace(str(home), HOME_TEXT)


def write_line(out: IO[str], line: str) -> bool:
    """Write and flush one line; False if the file refused it (a full
    disk, a closed file). A record write never raises: the stop path must
    run whatever happens to the run directory."""
    try:
        out.write(line + "\n")
        out.flush()
    except (OSError, ValueError):
        return False
    return True


class Record:
    """result.txt: key=value lines, written as the run goes. Every value
    is kept in memory too, so the exit code does not depend on the file;
    failed file writes and failed echoes are counted, never raised."""

    def __init__(self, out: IO[str], echo: Callable[[str], None]) -> None:
        self._out = out
        self._echo = echo
        self._values: Dict[str, str] = {}
        self.write_errors = 0
        self.echo_errors = 0

    def note(self, key: str, value: object) -> None:
        line = f"{key}={value}"
        self._values[key] = str(value)
        if not write_line(self._out, line):
            self.write_errors += 1
        try:
            self._echo(line)
        except (OSError, ValueError):     # e.g. EPIPE when piped to head
            self.echo_errors += 1

    def get(self, key: str) -> Optional[str]:
        return self._values.get(key)


class EventLog:
    """runner.log: one line per event; failed writes are counted."""

    def __init__(self, out: IO[str], wall: Callable[[], float]) -> None:
        self._out = out
        self._wall = wall
        self.write_errors = 0

    def event(self, event_name: str, **keys: object) -> None:
        parts = [f"t={self._wall():.3f}", event_name]
        parts += [f"{key}={value}" for key, value in keys.items()]
        if not write_line(self._out, " ".join(parts)):
            self.write_errors += 1


class Commands:
    """commands.txt: one line per started process or tool."""

    def __init__(self, out: IO[str], wall: Callable[[], float],
                 show: Callable[[str], str]) -> None:
        self._out = out
        self._wall = wall
        self._show = show

    def add(self, label: str, cwd: Path, argv: Sequence[str]) -> None:
        self._out.write(f"t={self._wall():.3f} label={label} "
                        f"cwd={self._show(str(cwd))} "
                        f"cmd={self._show(shlex.join(argv))}\n")
        self._out.flush()


# ------------------------------------------------------------ scx.txt

@dataclass(frozen=True)
class ScxLine:
    event: str
    t: float
    state: str
    # The sample fields after t=, without enable_seq; not part of ==.
    sample: str = field(default="", compare=False)


def _sample_of(line: str, time_end: int) -> str:
    """The sample text of a line without its enable_seq field: the kernel
    can raise enable_seq just after the state became enabled, so a change
    of enable_seq alone is no scheduler change (bundle B review T1)."""
    return SCX_ENABLE_SEQ_RE.sub("", line[time_end:])


def parse_scx(text: str) -> Tuple[ScxLine, ...]:
    """The lines of scx_watch.py that carry a time and a state."""
    found: List[ScxLine] = []
    for line in text.splitlines():
        match = SCX_LINE_RE.match(line)
        if match is not None:
            found.append(ScxLine(match.group(1), float(match.group(2)),
                                 match.group(3),
                                 _sample_of(line, match.end(2))))
    return tuple(found)


def scx_changes_before_stop(lines: Sequence[ScxLine],
                            stop_started: float) -> str:
    """Changes after the first change to enabled and before the stop path,
    not counting that change (deviation 14). A change line whose sample
    equals the previous one apart from enable_seq is not counted."""
    changes = [line for line in lines if line.event == SCX_EVENT_CHANGE]
    first = next((line for line in changes if line.state == STATE_ENABLED),
                 None)
    if first is None:
        return NA
    later = [line for line in changes
             if first.t <= line.t < stop_started and line is not first]
    counted = 0
    previous = first.sample
    for line in later:
        if line.sample != previous:
            counted += 1
        previous = line.sample
    return str(counted)


def scx_enabled_until_stop(lines: Sequence[ScxLine],
                           stop_started: float) -> str:
    before = [line for line in lines if line.event in SCX_STATE_EVENTS
              and line.t < stop_started]
    if not before:
        return NA
    return str(int(before[-1].state == STATE_ENABLED))


def scx_disabled_after_stop_s(lines: Sequence[ScxLine],
                              stop_sent: Optional[float],
                              stop_started: float) -> str:
    if stop_sent is None:
        return NA
    first = next((line for line in lines
                  if line.event == SCX_EVENT_CHANGE
                  and line.state == STATE_DISABLED
                  and stop_sent <= line.t < stop_started), None)
    return NA if first is None else fmt3(first.t - stop_sent)


# --------------------------------------------------------- statistics

@dataclass(frozen=True)
class StatInputs:
    python: str
    tools_dir: Path
    run_dir: Path
    window: Optional[Tuple[float, float]]   # (window start, window end)
    gpdata: bool
    consumer: bool
    cpus: str                                # "<TT>,<CBS>[,<extra>]"
    evt: bool = False                        # a series E case
    o_restart: bool = False                  # E-olost: there is an o2.log


@dataclass(frozen=True)
class StatCall:
    key: str
    out: str
    argv: Optional[Tuple[str, ...]]          # None: skipped


def _tool(inputs: StatInputs, name: str, *args: str) -> Tuple[str, ...]:
    return (inputs.python, str(inputs.tools_dir / name)) + args


def _have(inputs: StatInputs, *names: str) -> bool:
    return all((inputs.run_dir / name).exists() for name in names)


def _optional(inputs: StatInputs, name: str,
              *prefix: str) -> Tuple[str, ...]:
    return prefix + (name,) if _have(inputs, name) else ()


def _app_call(inputs: StatInputs) -> Optional[Tuple[str, ...]]:
    if inputs.window is None or not _have(inputs, "producer.log"):
        return None
    consumer = (_optional(inputs, "consumer.log", "--consumer")
                if inputs.consumer else ())
    start, end = inputs.window
    return _tool(inputs, "app_log_stats.py", "--producer", "producer.log",
                 *consumer, "--from-unix", fmt6(start), "--to-unix",
                 fmt6(end))


def _gpdata_args(inputs: StatInputs) -> Optional[Tuple[str, ...]]:
    if not inputs.gpdata or inputs.window is None or \
            not _have(inputs, GPDATA_FILE):
        return None
    start, end = inputs.window
    return ("--discard-s", DISCARD_S,
            "--from-us", str(int(round(start * US_PER_S))),
            "--to-us", str(int(round(end * US_PER_S))))


def _gpev(inputs: StatInputs, mode: str) -> Optional[Tuple[str, ...]]:
    window = _gpdata_args(inputs)
    if window is None:
        return None
    return _tool(inputs, "gpdata_events.py", GPDATA_FILE, "--mode", mode,
                 *window, *_optional(inputs, CLOCK_FILE, "--clock"))


def _n_call(inputs: StatInputs) -> Optional[Tuple[str, ...]]:
    """timpani_log_stats with the window of the run (bundle B, C2)."""
    if not _have(inputs, "n.log"):
        return None
    window: Tuple[str, ...] = ()
    if inputs.window is not None:
        window = ("--window", fmt6(inputs.window[0]),
                  fmt6(inputs.window[1]))
    return _tool(inputs, "timpani_log_stats.py", "n.log", *window)


def stat_calls(inputs: StatInputs) -> Tuple[StatCall, ...]:
    """The statistics tools of runner.md 6.8, in STAT_KEYS order."""
    window = _gpdata_args(inputs)
    kmsg = None
    if _have(inputs, "env_before.txt", "env_end.txt"):
        kmsg = _tool(inputs, "kmsg_delta.py", "env_before.txt",
                     "env_end.txt", *_optional(inputs, "env_running.txt"),
                     *_optional(inputs, "env_after.txt", "--after"))
    argvs = {
        "n_stats": _n_call(inputs),
        "o_stats": (_tool(inputs, "o_log_stats.py", "o.log")
                    if _have(inputs, "o.log") else None),
        "app_stats": _app_call(inputs),
        "irq_stats": (_tool(inputs, "irq_delta.py", "irq_start.txt",
                            "irq_end.txt", "--cpus", inputs.cpus)
                      if _have(inputs, "irq_start.txt", "irq_end.txt")
                      else None),
        "kmsg_stats": kmsg,
        "gp_stats": (None if window is None else
                     _tool(inputs, "gpdata_stats.py", GPDATA_FILE, *window)),
        "gpev_tt": _gpev(inputs, "tt"),
        "gpev_cbs": _gpev(inputs, "cbs") if inputs.consumer else None,
    }
    outs = {"gpev_tt": "gpev_tt.txt", "gpev_cbs": "gpev_cbs.txt"}
    calls = tuple(StatCall(key, outs.get(key, f"{key}.txt"), argvs[key])
                  for key in STAT_KEYS)
    if not inputs.evt:
        return calls
    calls += (StatCall(EVT_STATS_KEY, f"{EVT_STATS_KEY}.txt",
                       _evt_call(inputs)),)
    if not inputs.o_restart:
        return calls
    return calls + (StatCall(O2_STATS_KEY, f"{O2_STATS_KEY}.txt",
                             _tool(inputs, "o_log_stats.py", "o2.log")
                             if _have(inputs, "o2.log") else None),)


def _evt_call(inputs: StatInputs) -> Tuple[str, ...]:
    """evt_stats.py over the run files; a missing file gives n/a keys. In
    E-olost every fault goes to the second timpani-o."""
    o_log = "o2.log" if inputs.o_restart else "o.log"
    return _tool(inputs, "evt_stats.py", "--task", CBS_TASK,
                 "--app", "consumer.log", "--n", "n.log", "--o", o_log,
                 "--sink", "sink.txt", "--slot", "evt_slot.txt",
                 "--slot-mid", "evt_slot_mid.txt")


# ----------------------------------------------------------------- irq

def write_irq(path: Path, roots: Roots, wall: Callable[[], float]) -> None:
    """irq_start.txt / irq_end.txt in the format owned by irq_delta."""
    interrupts, softirqs = irq_delta.read_proc_sources(roots.proc)
    with open(path, "x", encoding="utf-8") as out:
        out.write(irq_delta.snapshot_text(wall(), interrupts, softirqs))
