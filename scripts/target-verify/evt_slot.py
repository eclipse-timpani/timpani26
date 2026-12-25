# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Read one source slot of the L2 Event object /dev/shm/timpani_evt (feature
008 P1) and print its counters as key=value lines.

The layout is the one of sample-apps/src/timpani_evt_shm.h at 1678138
(static asserts at lines 112-135): a 64-byte header (magic "TEVT"
0x54455654, version 1, slot_count 32, slot_size 1216, instance_id at 16),
then 32 slots of 1216 bytes. A slot starts with name[16], counter,
active, gen, mit_us, deadline_us, head, tail, last_arr_ns, last_viol_ns;
the 11 counters (arrivals .. mit_viol) are at 64; resp_max_ns at 152.
Both targets are little-endian (x86_64, aarch64).

The case runner reads the file after evttask has ended and before
timpani-n stops (timpani-n removes the object at shutdown), so the
counters no longer move; and once at S2 while evttask still posts
(prefix evt_mid_), to see the marks of the DeadlineMonitor. Pure
functions; reading the file is one call.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple

EVT_MAGIC = 0x54455654
EVT_VERSION = 1
EVT_SLOTS = 32
EVT_SLOT_SIZE = 1216
EVT_HDR_SIZE = 64
EVT_OBJECT_SIZE = EVT_HDR_SIZE + EVT_SLOTS * EVT_SLOT_SIZE   # 38976
EVT_NAME_LEN = 16
HDR_FORMAT = "<IIIIQ"            # magic, version, slot_count, slot_size, id
HEAD_FORMAT = "<16sIIQIIIIQQ"    # name .. last_viol_ns, bytes 0..63
CNT_OFFSET = 64
CNT_NAMES = ("arrivals", "accepted", "overflow", "revoked", "started",
             "completed", "discarded", "cancelled", "abandoned", "missed",
             "mit_viol")
CNT_FORMAT = "<" + "Q" * len(CNT_NAMES)
RESP_OFFSET = 152
PREFIX = "evt_"
MID_PREFIX = "evt_mid_"          # the read at S2 (r_case_evt.write_mid_slot)

# Status words of the evt_shm key.
OK = "ok"
MISSING = "missing"
UNREADABLE = "unreadable"
SHORT = "short"
BAD_HEADER = "bad_header"
NO_SLOT = "no_slot"


@dataclass(frozen=True)
class SlotView:
    index: int
    name: str
    counter: int
    active: int
    gen: int
    mit_us: int
    deadline_us: int
    head: int
    tail: int
    counters: Tuple[Tuple[str, int], ...]
    resp_max_ns: int


@dataclass(frozen=True)
class SlotRead:
    status: str
    instance_id: Optional[int] = None
    slot: Optional[SlotView] = None


def _name(raw: bytes) -> str:
    return raw.split(b"\0", 1)[0].decode("utf-8", errors="replace")


def parse_slot(data: bytes, index: int) -> SlotView:
    base = EVT_HDR_SIZE + index * EVT_SLOT_SIZE
    head = struct.unpack_from(HEAD_FORMAT, data, base)
    counts = struct.unpack_from(CNT_FORMAT, data, base + CNT_OFFSET)
    (resp,) = struct.unpack_from("<Q", data, base + RESP_OFFSET)
    name, counter, active, gen, mit_us, deadline_us, q_head, q_tail = \
        head[:8]
    return SlotView(index=index, name=_name(name), counter=counter,
                    active=active, gen=gen, mit_us=mit_us,
                    deadline_us=deadline_us, head=q_head, tail=q_tail,
                    counters=tuple(zip(CNT_NAMES, counts)), resp_max_ns=resp)


def header_ok(data: bytes) -> Tuple[bool, Optional[int]]:
    """(the header is the one of version 1, instance_id)."""
    magic, version, count, size, instance = struct.unpack_from(
        HDR_FORMAT, data, 0)
    good = (magic, version, count, size) == (EVT_MAGIC, EVT_VERSION,
                                             EVT_SLOTS, EVT_SLOT_SIZE)
    return good, instance


def find_slot(data: bytes, task: str) -> SlotRead:
    """The slot pinned to task in an object image."""
    if len(data) < EVT_OBJECT_SIZE:
        return SlotRead(SHORT)
    good, instance = header_ok(data)
    if not good:
        return SlotRead(BAD_HEADER, instance)
    for index in range(EVT_SLOTS):
        base = EVT_HDR_SIZE + index * EVT_SLOT_SIZE
        if _name(data[base:base + EVT_NAME_LEN]) == task:
            return SlotRead(OK, instance, parse_slot(data, index))
    return SlotRead(NO_SLOT, instance)


def read_slot_file(path: Path, task: str) -> SlotRead:
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return SlotRead(MISSING)
    except OSError:
        return SlotRead(UNREADABLE)
    return find_slot(data, task)


def slot_lines(read: SlotRead, prefix: str = PREFIX) -> Tuple[str, ...]:
    """key=value lines; only <prefix>shm when no slot was found."""
    lines = [f"{prefix}shm={read.status}"]
    if read.instance_id is not None:
        lines.append(f"{prefix}instance_id={read.instance_id}")
    slot = read.slot
    if slot is None:
        return tuple(lines)
    lines += [f"{prefix}slot={slot.index}", f"{prefix}slot_name={slot.name}",
              f"{prefix}active={slot.active}", f"{prefix}gen={slot.gen}",
              f"{prefix}mit_us={slot.mit_us}",
              f"{prefix}deadline_us={slot.deadline_us}",
              f"{prefix}head={slot.head}", f"{prefix}tail={slot.tail}",
              f"{prefix}counter={slot.counter}"]
    lines += [f"{prefix}cnt_{name}={value}" for name, value in slot.counters]
    lines.append(f"{prefix}resp_max_ns={slot.resp_max_ns}")
    return tuple(lines)
