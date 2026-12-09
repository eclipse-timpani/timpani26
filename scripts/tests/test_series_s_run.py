# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Whole-run tests of series S (B-share with --series S) through
r_case.run_case in the fake world of scripts/tests/r_fakes, with a fake
tracefs (r_fakes/fake_tracefs.py) under the fake /sys: an even rep takes
the trace and saves it, an odd rep does not, and a trace problem never
changes the result or the exit status of the run. Also the series keys,
the stall keys, a run on the dev tree and the choice of the trace cut.

What the real programs, a real tracefs and a real kernel do is not
covered here.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import gzip
import os
import shutil
import sys

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TESTS_DIR, "r_fakes"))

import fake_tracefs as ft  # noqa: E402  (path set above)
import runs  # noqa: E402
import world as fw  # noqa: E402

import r_case  # noqa: E402
import r_case_trace  # noqa: E402
import r_config  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX")

DEV_COMMIT = "2487a6009725f7a22ecfbb4412e76690c7b2727c"


def trace_root(world):
    return world.roots.sys / "kernel/tracing"


def run_s(tmp, rep, tree="pr", tracefs=True, prepare=None, mode="",
          **fake):
    """One B-share run of series S on b1 (TT CPU 3, 4 CPUs)."""
    world = fw.build_world(tmp, mode, "b1")
    overrides = {}
    if tracefs:
        overrides["trace_ops"] = ft.make_tracefs(trace_root(world), **fake)
    if prepare is not None:
        prepare(world)
    deps = fw.make_deps(world, **overrides)
    kernel = fw.FakeKernel(world)
    kernel.start()
    try:
        code = r_case.run_case(
            r_case.CaseArgs("b1", "B-share", rep, tree, "S"), deps)
    finally:
        kernel.stop()
    run_dir = world.paths.runs / r_config.run_name("b1", "B-share", rep,
                                                   tree)
    return runs.Outcome(code, world, run_dir,
                        runs.read_lines(run_dir / "result.txt"))


def trace_dir(outcome):
    return outcome.world.paths.base / "out/trace"


def events(outcome):
    """The event words of runner.log, in order."""
    return [line.split()[1] + "".join(
        f" {part}" for part in line.split()[2:3] if part.startswith(
            ("name=", "label="))) for line in outcome.text(
                "runner.log").splitlines() if len(line.split()) > 1]


def placement_deltas(outcome):
    """{role: (run_ms, wait_ms)} of the delta S1-S3 lines."""
    found = {}
    for line in outcome.text("placement.txt").splitlines():
        if not line.startswith("delta "):
            continue
        keys = dict(part.split("=", 1) for part in line.split()[2:]
                    if "=" in part)
        found[keys["role"]] = (keys["run_ms"], keys["wait_ms"])
    return found


def header(path):
    first = path.read_text().splitlines()[0]
    return dict(part.split("=", 1) for part in first.split()[1:])


# ------------------------------------------------------------ traced rep

@pytest.fixture(scope="module")
def traced(tmp_path_factory):
    outcome = run_s(tmp_path_factory.mktemp("s_traced"), 2)
    yield outcome
    runs.kill_leftovers(outcome)


def test_traced_rep_completes_cleanly_with_trace_on(traced):
    values = traced.result

    runs.assert_clean(traced, "completed", 0)
    assert values["trace"] == "on"
    assert values["trace_cpu"] == "3"
    assert values["trace_cpu_buffer_kb"] == "32768"
    assert values["trace_events_missing"] == "ipi:ipi_entry,ipi:ipi_exit"
    assert values["trace_instances_left"] == "none"
    assert values["trace_root"].endswith("sys/kernel/tracing")
    assert r_case_trace.r_trace.leftover_instances(
        trace_root(traced.world)) == ()


def test_trace_is_set_up_before_the_tasks_start_and_armed_at_s1(traced):
    # The set-up (buffers, events) runs work on every CPU: it must be done
    # before the producer exists; at S1 only recording is turned on.
    words = events(traced)

    assert words.index("trace_prepare") < \
        words.index("step_start name=cgroup_mkdir")
    assert words.index("snapshot label=S1") < words.index("trace_start")
    assert words.index("trace_start") < words.index("s2")


def test_traced_rep_saves_both_instances_as_gzip_with_stats(traced):
    out = trace_dir(traced)
    name = "b1_e15c350_B-share_2"

    for instance in ("t26cpu", "t26wake"):
        with gzip.open(out / f"{name}.{instance}.txt.gz", "rt") as source:
            assert "sched_switch" in source.read()
        assert (out / f"{name}.{instance}.stats.txt").exists()
    assert traced.result["trace_t26cpu_entries"] == "20"
    assert traced.result["trace_t26cpu_overrun"] == "2"
    assert traced.result["trace_t26wake_dropped"] == "0"


def test_traced_rep_chowns_the_trace_files(traced):
    chowned = runs.chowned_paths(traced)
    out = trace_dir(traced)

    assert str(out) in chowned
    assert str(out / "b1_e15c350_B-share_2.t26cpu.txt.gz") in chowned


def test_series_s_run_records_series_tree_and_commit(traced):
    values = traced.result

    assert (values["series"], values["tree"], values["tree_commit"]) == (
        "S", "pr", r_config.CODE_COMMIT)
    assert values["trace_planned"] == "1"


def test_series_s_run_records_the_stall_keys(traced):
    values = traced.result

    deltas = placement_deltas(traced)

    assert (values["tt_run_ms_s1_s3"], values["tt_wait_ms_s1_s3"]) == \
        deltas["tt_task"]
    assert values["cbs_run_ms_s1_s3"] == deltas["cbs_task"][0]
    assert "be_gap_ms_max_in_window" in values


def _snap(label, tt_run, tt_wait, cbs_run):
    from r_place_types import Snapshot, ThreadSample

    def thread(role, tid, run_ns, wait_ns):
        return ThreadSample(role, 1, tid, role, None, None, None, None,
                            None, None, None, run_ns, wait_ns, None)
    return Snapshot(label, 0.0, (thread("tt_task", 11, tt_run, tt_wait),
                                 thread("cbs_task", 12, cbs_run, 0)), 0)


def test_delta_keys_take_wait_and_run_of_the_right_task():
    first = _snap("S1", 0, 0, 0)
    last = _snap("S3", 5_000_000, 240_000_000, 70_000_000)

    keys = r_case_trace.delta_keys((first, last))

    assert keys == {"tt_wait_ms_s1_s3": "240.000",
                    "tt_run_ms_s1_s3": "5.000",
                    "cbs_run_ms_s1_s3": "70.000"}


def test_delta_keys_without_s3_are_not_available():
    keys = r_case_trace.delta_keys((_snap("S1", 0, 0, 0),))

    assert set(keys.values()) == {"n/a"}


def test_failed_cut_keeps_the_trace_and_says_why(traced):
    # The fake statistics give no stall keys, so the rule fails and the gap
    # cut is tried; the fake trace file of this run has no marker line (no
    # live fake tracefs), so the cut fails.
    values = traced.result

    assert values["trace_cut"] == "failed"
    assert values["trace_cut_reason"] == "no_marker"
    assert (trace_dir(traced) / "b1_e15c350_B-share_2.t26cpu.txt.gz").exists()


# ------------------------------------------------------- cuts of whole runs

def test_traced_run_that_fails_the_stall_rule_gets_the_gap_excerpts(
        tmp_path):
    # No stall keys from the fake statistics: the rule fails.
    outcome = run_s(tmp_path, 2, mode="producer_frames", live=True)

    runs.assert_clean(outcome, "completed", 0)
    assert outcome.result["trace_cut"] == "gap", outcome.result.get(
        "trace_cut_reason")
    assert int(outcome.result["trace_cut_lines"]) > 0
    assert outcome.result["trace_cut_capped"] == "0"
    for instance in ("t26cpu", "t26wake"):
        excerpt = outcome.run_dir / f"trace_gap_{instance}.txt"
        assert header(excerpt)["trace_cut"] == "gap"
        assert "sched_switch" in excerpt.read_text()
    assert not (outcome.run_dir / "trace_ref_t26cpu.txt").exists()


def test_traced_run_that_passes_gets_the_reference_from_s2(tmp_path):
    outcome = run_s(tmp_path, 2, mode="producer_frames,stats_no_stall",
                    live=True)

    runs.assert_clean(outcome, "completed", 0)
    assert outcome.result["trace_cut"] == "ref", outcome.result.get(
        "trace_cut_reason")
    found = header(outcome.run_dir / "trace_ref_t26cpu.txt")
    start_rt = float(found["trace_from"]) + float(found["rt_offset_s"])
    assert abs(start_rt - float(outcome.result["s2_unix"])) < 0.002
    assert (outcome.run_dir / "trace_ref_t26wake.txt").exists()
    assert not (outcome.run_dir / "trace_gap_t26cpu.txt").exists()


def test_failed_end_marker_keeps_the_saved_trace(tmp_path):
    outcome = run_s(tmp_path, 2, mode="producer_frames", live=True,
                    end_marker_fails=True)

    runs.assert_clean(outcome, "completed", 0)
    assert outcome.result["trace"] == "failed"
    assert outcome.result["trace_reason"] == "write_trace_marker_EISDIR"
    assert "trace_t26cpu_entries" in outcome.result
    assert outcome.result["trace_cut"] == "gap"
    assert outcome.result["trace_instances_left"] == "none"


def test_run_that_ends_early_in_the_window_still_stops_and_saves_the_trace(
        tmp_path):
    # The window end (S3) is never reached: the first stop-path step turns
    # the recording off with the end marker.
    outcome = run_s(tmp_path, 2, mode="consumer_dies_in_window")

    runs.assert_clean(outcome, "exited_early", 0)
    assert outcome.result["trace"] == "on"
    assert "trace_stop_unix" in outcome.result
    assert "s3_unix" not in outcome.result
    assert outcome.result["trace_instances_left"] == "none"
    assert (trace_dir(outcome) / "b1_e15c350_B-share_2.t26cpu.txt.gz").exists()


# ------------------------------------------------------- untraced and others

def test_odd_rep_takes_no_trace(tmp_path):
    outcome = run_s(tmp_path, 1)

    runs.assert_clean(outcome, "completed", 0)
    assert outcome.result["trace"] == "off"
    assert outcome.result["trace_planned"] == "0"
    assert outcome.result["trace_cut"] == "none"
    assert not trace_dir(outcome).exists()


def test_no_tracefs_gives_trace_unavailable(tmp_path):
    outcome = run_s(tmp_path, 4, tracefs=False)

    runs.assert_clean(outcome, "completed", 0)
    assert outcome.result["trace"] == "unavailable"
    assert outcome.result["trace_cut"] == "none"


def test_error_in_the_trace_set_up_changes_nothing_of_the_run(tmp_path):
    outcome = run_s(tmp_path, 6, broken=("tracing_cpumask",))

    runs.assert_clean(outcome, "completed", 0)
    assert outcome.result["trace"] == "failed"
    assert outcome.result["trace_reason"] == "write_tracing_cpumask_EISDIR"
    assert outcome.result["trace_instances_left"] == "none"
    assert outcome.result["trace_cut"] == "none"


def test_unexpected_error_in_the_set_up_changes_nothing_of_the_run(
        tmp_path):
    outcome = run_s(tmp_path, 6, mkdir_error=RuntimeError("boom"))

    runs.assert_clean(outcome, "completed", 0)
    assert outcome.result["trace"] == "failed"
    assert outcome.result["trace_reason"] == "trace_prepare_RuntimeError"
    assert outcome.result["trace_instances_left"] == "none"
    assert r_case_trace.r_trace.leftover_instances(
        trace_root(outcome.world)) == ()


def test_set_up_failure_before_s1_removes_the_prepared_instances(tmp_path):
    outcome = run_s(tmp_path, 2, mode="mock_fails")

    assert outcome.result["result"] == "setup_failed"
    assert outcome.result["trace"] == "off"
    assert outcome.result["trace_instances_left"] == "none"
    assert r_case_trace.r_trace.leftover_instances(
        trace_root(outcome.world)) == ()
    assert not trace_dir(outcome).exists()


def test_instance_that_cannot_be_removed_is_reported_not_dirty(tmp_path):
    outcome = run_s(tmp_path, 8, rmdir_fails=True)

    runs.assert_clean(outcome, "completed", 0)
    assert outcome.result["trace"] == "failed"
    assert outcome.result["trace_reason"] == "rmdir_t26cpu_EBUSY"
    assert outcome.result["trace_instances_left"] == "t26cpu,t26wake"


def test_leftover_instance_is_a_refusal(tmp_path):
    def prepare(world):
        (trace_root(world) / "instances/t26cpu").mkdir()

    outcome = run_s(tmp_path, 2, prepare=prepare)

    assert outcome.exit_code == 3
    assert not outcome.run_dir.exists()


def test_trace_file_of_an_earlier_attempt_is_a_refusal(tmp_path):
    def prepare(world):
        out = world.paths.base / "out/trace"
        out.mkdir(parents=True)
        (out / "b1_e15c350_B-share_2.t26cpu.txt.gz").write_bytes(b"")

    outcome = run_s(tmp_path, 2, prepare=prepare)

    assert outcome.exit_code == 3
    assert not outcome.run_dir.exists()


def test_series_b_run_ignores_a_leftover_trace_instance(tmp_path):
    def prepare(world):
        (trace_root(world) / "instances/t26cpu").mkdir(parents=True)

    outcome = runs.run(tmp_path, case="B-share", prepare=prepare)

    runs.assert_clean(outcome, "completed", 0)


def test_series_b_run_has_no_series_s_keys(tmp_path):
    outcome = runs.run(tmp_path, case="B-share")

    runs.assert_clean(outcome, "completed", 0)
    for key in ("series", "tree", "trace", "trace_cut", "tt_wait_ms_s1_s3"):
        assert key not in outcome.result, key


# ------------------------------------------------------------- dev tree

def make_dev_tree(world):
    base = world.paths.base
    shutil.copytree(base / "src", base / "src-dev")
    (base / "src-dev/.git/HEAD").write_text(DEV_COMMIT + "\n")
    for name in ("n-off-norm", "o"):
        shutil.copytree(base / "build" / name, base / "build-dev" / name)
    (base / "build-dev/n-off-norm/CMakeCache.txt").write_text(
        "CONFIG_TRACE_BPF:BOOL=ON\nCONFIG_TRACE_BPF_EVENT:BOOL=OFF\n"
        "TIMPANI_SCX_API:STRING=AUTO\n")


def test_dev_tree_runs_its_own_builds_with_the_shared_examples(tmp_path):
    outcome = run_s(tmp_path, 3, tree="dev", prepare=make_dev_tree)

    runs.assert_clean(outcome, "completed", 0)
    assert outcome.run_dir.name == "b1_2487a60_B-share_3"
    assert outcome.result["code_head"] == DEV_COMMIT
    commands = outcome.text("commands.txt")
    assert "$HOME/t26s2/build-dev/n-off-norm/timpani-n" in commands
    assert "$HOME/t26s2/build-dev/o/timpani-o" in commands
    assert "cwd=$HOME/t26s2/build/ex" in commands


def test_dev_tree_without_its_source_is_refused(tmp_path):
    outcome = run_s(tmp_path, 3, tree="dev")

    assert outcome.exit_code == 3


# ------------------------------------------------------------ cut choice

@pytest.mark.parametrize("saved,passes,earlier,kind", [
    (False, False, False, "none"), (True, False, False, "gap"),
    (True, False, True, "gap"), (True, True, False, "ref"),
    (True, True, True, "none")])
def test_cut_kind(saved, passes, earlier, kind):
    assert r_case_trace.cut_kind(saved, passes, earlier) == kind


def test_earlier_reference_is_found_in_a_lower_rep_of_the_same_tree(
        tmp_path):
    paths = r_config.paths_for(tmp_path)
    ref = paths.runs / "b1_2487a60_B-share_4"
    ref.mkdir(parents=True)

    assert not r_case_trace.earlier_ref(paths, "b1", "dev", 6)
    (ref / "trace_ref_t26cpu.txt").write_text("# x\n")
    assert r_case_trace.earlier_ref(paths, "b1", "dev", 6)
    assert not r_case_trace.earlier_ref(paths, "b1", "dev", 4)
    assert not r_case_trace.earlier_ref(paths, "b1", "pr", 6)


# ------------------------------------------------- signals during the trace

class GateProbe:
    """A signal gate that records whether a critical section is open."""

    def __init__(self):
        self.depth = 0

    def critical(self):
        import contextlib

        @contextlib.contextmanager
        def section():
            self.depth += 1
            try:
                yield
            finally:
                self.depth -= 1
        return section()


def probe_ctx(tmp_path, gate, seen):
    from types import SimpleNamespace
    root = tmp_path / "sys/kernel/tracing"
    ops = ft.make_tracefs(root)

    def mkdir(path):
        seen.append(gate.depth)
        ops.mkdir(path)

    notes = {}
    return SimpleNamespace(
        options=r_config.RunOptions("pr", "S"), rep=2,
        deps=SimpleNamespace(roots=r_config.Roots.under(tmp_path),
                             trace_ops=r_case_trace.r_trace.TraceOps(
                                 mkdir=mkdir, rmdir=ops.rmdir,
                                 clock_pair=ops.clock_pair)),
        device=SimpleNamespace(tt_cpu=3), gate=gate, trace=None,
        events=SimpleNamespace(event=lambda *a, **k: None),
        note=notes.__setitem__, wall=lambda: 0.0, notes=notes)


def test_trace_start_holds_a_signal_back_until_the_instances_are_known(
        tmp_path):
    # An interrupt in the middle of the set-up must not leave instances
    # that the stop path does not know of.
    gate, seen = GateProbe(), []
    ctx = probe_ctx(tmp_path, gate, seen)

    r_case_trace.prepare(ctx)

    assert seen == [1, 1]
    assert ctx.trace.made == ("t26cpu", "t26wake")
    assert ctx.trace.recording is False

    r_case_trace.begin(ctx)

    assert ctx.trace.recording is True
    assert ctx.trace.started is True
