# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/evt_slot.py.

C_WORDS are the non-zero 8-byte words of the header and of slot 3 of an
object that a C program built with sample-apps/src/timpani_evt_shm.h at
1678138 (format, pin "cbs_task" to slot 3, activate D 5000 us, MIT
18000 us, then 5 bursts of 3 posts 1 ms apart every 40 ms with no
worker): 15 arrivals, 8 accepted, 7 full, 10 MIT violations. So the
offsets are those of the C compiler, not a second copy of the Python
format strings.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import struct
import sys

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import evt_slot  # noqa: E402  (path set above)

C_WORDS = (
    (0, "5456455401000000"), (8, "20000000c0040000"),
    (16, "5544332211000000"), (3712, "6362735f7461736b"),
    (3728, "0900000001000000"), (3736, "0100000055443322"),
    (3744, "5046000088130000"), (3752, "0000000008000000"),
    (3760, "80b6424500000000"), (3768, "80b6424500000000"),
    (3776, "0f00000000000000"), (3784, "0800000000000000"),
    (3792, "0700000000000000"), (3856, "0a00000000000000"),
)


def c_object() -> bytes:
    data = bytearray(evt_slot.EVT_OBJECT_SIZE)
    for offset, word in C_WORDS:
        data[offset:offset + 8] = bytes.fromhex(word)
    return bytes(data)


def counters(read):
    return dict(read.slot.counters)


def test_object_size_is_the_one_of_the_c_struct():
    assert evt_slot.EVT_OBJECT_SIZE == 38976


def test_finds_cbs_task_in_slot_3_of_the_c_object():
    # Arrange
    data = c_object()

    # Act
    read = evt_slot.find_slot(data, "cbs_task")

    # Assert
    assert read.status == evt_slot.OK
    assert read.instance_id == 0x1122334455
    assert (read.slot.index, read.slot.active) == (3, 1)
    assert (read.slot.deadline_us, read.slot.mit_us) == (5000, 18000)
    assert (read.slot.head, read.slot.tail) == (0, 8)


def test_reads_the_counters_the_c_protocol_wrote():
    read = evt_slot.find_slot(c_object(), "cbs_task")

    found = counters(read)

    assert (found["arrivals"], found["accepted"], found["overflow"],
            found["mit_viol"], found["missed"]) == (15, 8, 7, 10, 0)


def test_gen_is_instance_low_bits_and_bind_gen():
    read = evt_slot.find_slot(c_object(), "cbs_task")

    assert read.slot.gen == (0x22334455 << 32) | 1


def test_other_task_gives_no_slot_with_the_instance():
    read = evt_slot.find_slot(c_object(), "other")

    assert (read.status, read.slot) == (evt_slot.NO_SLOT, None)
    assert read.instance_id == 0x1122334455


def test_short_image_is_reported_short():
    read = evt_slot.find_slot(c_object()[:100], "cbs_task")

    assert read.status == evt_slot.SHORT


def test_wrong_magic_is_a_bad_header():
    data = bytearray(c_object())
    struct.pack_into("<I", data, 0, 0x54525400)

    read = evt_slot.find_slot(bytes(data), "cbs_task")

    assert read.status == evt_slot.BAD_HEADER


def test_wrong_slot_size_is_a_bad_header():
    data = bytearray(c_object())
    struct.pack_into("<I", data, 12, 1215)

    assert evt_slot.find_slot(bytes(data), "cbs_task").status == \
        evt_slot.BAD_HEADER


def test_missing_file_is_reported_missing(tmp_path):
    read = evt_slot.read_slot_file(tmp_path / "timpani_evt", "cbs_task")

    assert read.status == evt_slot.MISSING


def test_file_is_read_like_the_image(tmp_path):
    path = tmp_path / "timpani_evt"
    path.write_bytes(c_object())

    read = evt_slot.read_slot_file(path, "cbs_task")

    assert counters(read)["arrivals"] == 15


def test_lines_give_every_counter_with_the_evt_prefix():
    # Arrange
    read = evt_slot.find_slot(c_object(), "cbs_task")

    # Act
    lines = evt_slot.slot_lines(read)

    # Assert
    assert lines[0] == "evt_shm=ok"
    assert "evt_slot_name=cbs_task" in lines
    assert "evt_cnt_mit_viol=10" in lines
    assert "evt_cnt_overflow=7" in lines
    assert lines[-1] == "evt_resp_max_ns=0"
    assert len([line for line in lines if line.startswith("evt_cnt_")]) == \
        len(evt_slot.CNT_NAMES)


def test_lines_take_the_mid_window_prefix():
    read = evt_slot.find_slot(c_object(), "cbs_task")

    lines = evt_slot.slot_lines(read, evt_slot.MID_PREFIX)

    assert lines[0] == "evt_mid_shm=ok"
    assert "evt_mid_cnt_overflow=7" in lines
    assert all(line.startswith("evt_mid_") for line in lines)


def test_lines_of_a_missing_object_hold_only_the_status():
    lines = evt_slot.slot_lines(evt_slot.SlotRead(evt_slot.MISSING))

    assert lines == ("evt_shm=missing",)


def test_name_stops_at_the_first_nul():
    data = bytearray(c_object())
    data[3712:3712 + 16] = b"cbs\0task" + bytes(8)

    assert evt_slot.find_slot(bytes(data), "cbs").status == evt_slot.OK
