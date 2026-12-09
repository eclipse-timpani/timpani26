# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/r_trace.py (series S): the two
tracefs instances t26cpu and t26wake on a fake tracefs (r_fakes/
fake_tracefs.py) - what the set-up writes, a missing event, an error in
the middle of the set-up, the stop markers, saving and removing.

What a real kernel does with the values is not covered here.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import gzip
import os
import sys

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(TESTS_DIR), "target-verify"))
sys.path.insert(0, os.path.join(TESTS_DIR, "r_fakes"))

import fake_tracefs as ft  # noqa: E402  (path set above)

import r_config  # noqa: E402
import r_trace  # noqa: E402

RT_NS, MONO_NS = 1_700_000_000_000_000_000, 1_000_000_000_000


def text(path):
    return path.read_text().strip()


@pytest.fixture
def x86(tmp_path):
    root = tmp_path / "tracing"
    return root, ft.make_tracefs(root, n_cpus=32)


@pytest.fixture
def pi(tmp_path):
    root = tmp_path / "tracing"
    return root, ft.make_tracefs(root, n_cpus=4)


# ------------------------------------------------------------- helpers

def test_tracefs_root_is_under_sys_kernel_tracing(tmp_path):
    roots = r_config.Roots.under(tmp_path)

    assert r_trace.tracefs_root(roots) == tmp_path / "sys/kernel/tracing"


def test_tracefs_root_falls_back_to_debugfs_when_only_it_is_mounted(
        tmp_path):
    roots = r_config.Roots.under(tmp_path)
    (tmp_path / "sys/kernel/tracing").mkdir(parents=True)
    (tmp_path / "sys/kernel/debug/tracing/instances").mkdir(parents=True)

    assert r_trace.tracefs_root(roots) == \
        tmp_path / "sys/kernel/debug/tracing"


def test_tracefs_root_prefers_sys_kernel_tracing_when_both_are_there(
        tmp_path):
    roots = r_config.Roots.under(tmp_path)
    for rel in ("sys/kernel/tracing", "sys/kernel/debug/tracing"):
        (tmp_path / rel / "instances").mkdir(parents=True)

    assert r_trace.tracefs_root(roots) == tmp_path / "sys/kernel/tracing"


def test_tracefs_without_instances_is_unavailable(tmp_path):
    assert r_trace.is_available(tmp_path / "tracing") is False
    (tmp_path / "tracing/instances").mkdir(parents=True)
    assert r_trace.is_available(tmp_path / "tracing") is True


@pytest.mark.parametrize("cpu,mask", [(0, "1"), (3, "8"), (31, "80000000"),
                                      (40, "100,00000000")])
def test_cpumask_text_is_hex_in_groups_of_32_cpus(cpu, mask):
    assert r_trace.cpumask_text(cpu) == mask


@pytest.mark.parametrize("n_cpus,kb", [(4, 32768), (8, 32768),
                                       (32, 131072), (64, 131072)])
def test_cpu_buffer_comes_from_the_cpu_count(n_cpus, kb):
    assert r_trace.cpu_buffer_kb(n_cpus) == kb


def test_leftover_instances_lists_ours_only(tmp_path):
    root = tmp_path / "tracing"
    (root / "instances/t26cpu").mkdir(parents=True)
    (root / "instances/other").mkdir()

    assert r_trace.leftover_instances(root) == ("t26cpu",)
    assert r_trace.leftover_instances(tmp_path / "none") == ()


# --------------------------------------------------------------- start

def test_start_limits_t26cpu_to_the_task_cpu_with_a_big_buffer(x86):
    root, ops = x86

    started = r_trace.start(root, 31, ops)

    cpu = root / "instances/t26cpu"
    assert (started.cpu, started.n_cpus, started.cpu_kb) == (31, 32, 131072)
    assert text(cpu / "tracing_cpumask") == "80000000"
    assert text(cpu / "buffer_size_kb") == "4"
    assert text(cpu / "per_cpu/cpu31/buffer_size_kb") == "131072"
    assert text(cpu / "per_cpu/cpu30/buffer_size_kb") == "7"
    assert text(cpu / "trace_clock") == "mono"
    assert text(cpu / "options/overwrite") == "1"
    assert text(cpu / "tracing_on") == "1"
    for event in ("sched/sched_switch", "timer/tick_stop",
                  "timer/hrtimer_expire_entry", "irq/softirq_entry",
                  "irq_vectors/irq_work_entry"):
        assert text(cpu / "events" / event / "enable") == "1", event
    assert text(cpu / "events/sched_ext/enable") == "1"
    assert text(cpu / "events/sched/sched_waking/enable") == "0"
    for event in ("local_timer_entry", "call_function_entry"):
        assert text(cpu / f"events/irq_vectors/{event}/enable") == "1"


def test_prepare_sets_up_both_instances_with_recording_off(pi):
    root, ops = pi

    started = r_trace.prepare(root, 3, ops)

    base = root / "instances"
    assert started.cpu_kb == 32768
    assert text(base / "t26cpu/per_cpu/cpu3/buffer_size_kb") == "32768"
    assert text(base / "t26cpu/events/sched/sched_switch/enable") == "1"
    assert text(base / "t26wake/events/sched/sched_waking/enable") == "1"
    assert text(base / "t26cpu/tracing_on") == "0"
    assert text(base / "t26wake/tracing_on") == "0"
    assert text(base / "t26wake/trace_marker") == "0"


def test_arm_only_turns_recording_on_and_writes_the_marker(pi):
    # At S1 nothing but flags and the marker may be written: buffer sizes,
    # filters and event enables (work on every CPU) belong to prepare().
    root, ops = pi
    r_trace.prepare(root, 3, ops)
    base = root / "instances"
    probes = (base / "t26cpu/per_cpu/cpu3/buffer_size_kb",
              base / "t26wake/buffer_size_kb",
              base / "t26cpu/events/sched/sched_switch/enable",
              base / "t26wake/events/sched/sched_waking/filter")
    for path in probes:
        path.write_text("untouched\n")

    r_trace.arm(root, ops)

    assert [text(path) for path in probes] == ["untouched"] * len(probes)
    assert text(base / "t26cpu/tracing_on") == "1"
    assert text(base / "t26wake/tracing_on") == "1"
    assert text(base / "t26wake/trace_marker").startswith("t26sync start")


def test_prepare_sets_the_default_line_format_options(pi):
    root, ops = pi

    r_trace.prepare(root, 3, ops)

    for name in ("t26cpu", "t26wake"):
        options = root / "instances" / name / "options"
        assert [text(options / o) for o in
                ("raw", "hex", "bin", "latency-format")] == ["0"] * 4
        assert text(options / "context-info") == "1"
        assert text(options / "markers") == "1"


def test_missing_option_is_skipped_and_listed_once(tmp_path):
    root = tmp_path / "tracing"
    ops = ft.make_tracefs(root, absent=("options/latency-format",))

    started = r_trace.prepare(root, 3, ops)

    assert started.missing.count("options:latency-format") == 1
    assert text(root / "instances/t26cpu/options/raw") == "0"


def test_start_filters_t26wake_to_the_task_cpu_on_all_cpus(pi):
    root, ops = pi

    started = r_trace.start(root, 3, ops)

    wake = root / "instances/t26wake"
    assert started.cpu_kb == 32768
    assert text(root / "instances/t26cpu/tracing_cpumask") == "8"
    assert text(wake / "buffer_size_kb") == "4096"
    assert text(wake / "trace_clock") == "mono"
    for name in ("sched_waking", "sched_wakeup"):
        assert text(wake / f"events/sched/{name}/filter") == \
            "target_cpu == 3"
        assert text(wake / f"events/sched/{name}/enable") == "1"
    assert text(wake / "events/sched/sched_migrate_task/filter") == \
        "orig_cpu == 3 || dest_cpu == 3"
    assert text(wake / "events/sched/sched_switch/enable") == "0"
    assert text(wake / "tracing_on") == "1"


def test_start_writes_a_marker_with_realtime_and_monotonic_ns(pi):
    root, ops = pi

    r_trace.start(root, 3, ops)

    assert text(root / "instances/t26wake/trace_marker") == \
        f"t26sync start rt_ns={RT_NS} mono_ns={MONO_NS}"


def test_missing_event_is_skipped_and_listed(tmp_path):
    root = tmp_path / "tracing"
    events = tuple(e for e in ft.ALL_EVENTS
                   if not e.startswith(("timer/tick_stop", "irq_vectors/",
                                        "sched_ext/")))
    ops = ft.make_tracefs(root, n_cpus=4, events=events)

    started = r_trace.start(root, 3, ops)

    assert "timer:tick_stop" in started.missing
    assert "irq_vectors:irq_work_entry" in started.missing
    assert "sched_ext:*" in started.missing
    assert "ipi:ipi_entry" in started.missing
    assert "sched:sched_switch" not in started.missing
    assert text(root / "instances/t26cpu/tracing_on") == "1"


def test_error_in_the_set_up_raises_and_remove_still_cleans(tmp_path):
    root = tmp_path / "tracing"
    ops = ft.make_tracefs(root, broken=("tracing_cpumask",))

    with pytest.raises(r_trace.TraceError) as caught:
        r_trace.start(root, 3, ops)
    errors = r_trace.remove(root, ops)

    assert caught.value.reason == "write_tracing_cpumask_EISDIR"
    assert caught.value.made == ("t26cpu", "t26wake")
    assert errors == ()
    assert r_trace.leftover_instances(root) == ()


def test_start_on_a_leftover_instance_fails(pi):
    root, ops = pi
    (root / "instances/t26cpu").mkdir()

    with pytest.raises(r_trace.TraceError) as caught:
        r_trace.start(root, 3, ops)

    assert caught.value.reason == "mkdir_t26cpu_EEXIST"
    assert caught.value.made == ()


def test_start_names_only_the_instances_it_made(pi):
    root, ops = pi
    (root / "instances/t26wake").mkdir()

    with pytest.raises(r_trace.TraceError) as caught:
        r_trace.start(root, 3, ops)
    errors = r_trace.remove(root, ops, caught.value.made)

    assert caught.value.reason == "mkdir_t26wake_EEXIST"
    assert caught.value.made == ("t26cpu",)
    assert errors == ()
    assert r_trace.leftover_instances(root) == ("t26wake",)


def test_unknown_cpu_fails(pi):
    root, ops = pi

    with pytest.raises(r_trace.TraceError) as caught:
        r_trace.start(root, 31, ops)

    assert caught.value.reason == "no_cpu31"


# ---------------------------------------------------------------- stop

def test_stop_writes_the_end_marker_and_turns_both_off(pi):
    root, ops = pi
    r_trace.start(root, 3, ops)

    r_trace.stop(root, ops)

    base = root / "instances"
    assert text(base / "t26wake/trace_marker") == \
        f"t26sync end rt_ns={RT_NS} mono_ns={MONO_NS}"
    assert text(base / "t26cpu/tracing_on") == "0"
    assert text(base / "t26wake/tracing_on") == "0"


def test_failed_end_marker_still_turns_both_off(tmp_path):
    root = tmp_path / "tracing"
    ops = ft.make_tracefs(root, live=True, end_marker_fails=True)
    r_trace.start(root, 3, ops)

    with pytest.raises(r_trace.TraceError) as caught:
        r_trace.stop(root, ops)

    assert caught.value.reason == "write_trace_marker_EISDIR"
    base = root / "instances"
    assert text(base / "t26cpu/tracing_on") == "0"
    assert text(base / "t26wake/tracing_on") == "0"


# ---------------------------------------------------------------- save

def test_save_writes_gzip_text_and_per_cpu_stats(pi, tmp_path):
    root, ops = pi
    r_trace.start(root, 3, ops)
    out = tmp_path / "out/trace"
    out.mkdir(parents=True)

    saved = r_trace.save(root, out, "b1_e15c350_B-share_2")

    gz = out / "b1_e15c350_B-share_2.t26cpu.txt.gz"
    with gzip.open(gz, "rt") as source:
        assert "sched_switch: prev_comm=tt_task" in source.read()
    assert (out / "b1_e15c350_B-share_2.t26wake.txt.gz").exists()
    stats = (out / "b1_e15c350_B-share_2.t26cpu.stats.txt").read_text()
    assert "cpu3 entries=5 overrun=1 dropped=0" in stats
    assert saved.stats["t26cpu"] == (20, 2, 0)
    assert saved.files == (
        out / "b1_e15c350_B-share_2.t26cpu.txt.gz",
        out / "b1_e15c350_B-share_2.t26cpu.stats.txt",
        out / "b1_e15c350_B-share_2.t26wake.txt.gz",
        out / "b1_e15c350_B-share_2.t26wake.stats.txt")


def test_save_never_overwrites_a_trace_file(pi, tmp_path):
    root, ops = pi
    r_trace.start(root, 3, ops)
    (tmp_path / "b1_x.t26cpu.txt.gz").write_text("old")

    with pytest.raises(r_trace.TraceError) as caught:
        r_trace.save(root, tmp_path, "b1_x")

    assert caught.value.reason == "save_t26cpu_EEXIST"
    assert (tmp_path / "b1_x.t26cpu.txt.gz").read_text() == "old"


# -------------------------------------------------------------- remove

def test_remove_turns_off_and_removes_both_instances(pi):
    root, ops = pi
    r_trace.start(root, 3, ops)

    assert r_trace.remove(root, ops) == ()
    assert list((root / "instances").iterdir()) == []


def test_remove_reports_an_instance_it_could_not_remove(tmp_path):
    root = tmp_path / "tracing"
    ops = ft.make_tracefs(root, rmdir_fails=True)
    r_trace.start(root, 3, ops)

    errors = r_trace.remove(root, ops)

    assert errors == ("rmdir_t26cpu_EBUSY", "rmdir_t26wake_EBUSY")
    assert r_trace.leftover_instances(root) == ("t26cpu", "t26wake")
    assert text(root / "instances/t26cpu/tracing_on") == "0"
    assert text(root / "instances/t26cpu/events/enable") == "0"


def test_remove_with_nothing_there_is_no_error(pi):
    root, ops = pi

    assert r_trace.remove(root, ops) == ()
