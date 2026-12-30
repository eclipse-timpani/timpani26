# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Tests for the tool changes after the first run of the P1 order (verdict
sections 3.1, 3.2 and 3.4):

- B: a case without a time-triggered task (E-l2only) asks timpani-n only
  for the thread id of cbs_task; with tree_kind=unknown and no fault
  line of a judged type, check_fault_identity is a record with the
  reason no_fault_line_of_a_judged_type (not old_tree).
- C: E-l2only uses layout L-1 (node file with one CPU), so timpani-o can
  only place cbs_task on the TT CPU and the runner pins it there; the
  other threads of evttask go to the old CBS CPU. The new check
  check_cbs_cpu_is_table_cpu (E-l2only and B-late-t only) compares the
  CPU of timpani-n's CBS registration line (n_cbs_cpu) with the CPU the
  runner expects for cbs_task in every snapshot
  (cbs_task_expected_cpus_S0..S3).
- D: case B-late-t is B-late with layout L-T: the unregistered threads of
  both applications (main threads, the receive thread of fcw_consumer,
  the helpers radar_tx and fcw_log) on the CPU of cbs_task, not on the
  CPU of tt_task.

The fake timpani-o places cbs_task like the real one (worst-fit, ties to
the first CPU of the node file): on the CPU without the TT task when
there is one, else on the first CPU. What the real programs and a real
kernel do is not covered here.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import sys
from types import SimpleNamespace

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(TESTS_DIR), "target-verify"))
sys.path.insert(0, TESTS_DIR)
sys.path.insert(0, os.path.join(TESTS_DIR, "r_fakes"))

import r_config  # noqa: E402  (path set above)
import r_place  # noqa: E402
import r_case_stop  # noqa: E402
import r_place_report  # noqa: E402
import r_summary  # noqa: E402
import runs  # noqa: E402
import test_fault_identity as tfi  # noqa: E402
import test_r_summary_b as tb  # noqa: E402
import test_r_summary_e as te  # noqa: E402
import test_r_summary_p1 as tp1  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX")

LABELS = ("S0", "S1", "S2", "S3")
PLACEMENT_KEYS = tuple(f"placement_{label}_ok" for label in LABELS)
EXPECTED_KEYS = tuple(f"cbs_task_expected_cpus_{label}" for label in LABELS)
CPU_CHECK = "check_cbs_cpu_is_table_cpu"
LATE_T = "B-late-t"
OTHER_ROLES = ("producer_main", "producer_tx", "consumer_main",
               "consumer_rx", "consumer_log")
CONFIG = r_config.DEFAULT_CONFIG


def case_view(case_name, device_id):
    """(case, layout, device as the case sees it)."""
    case = CONFIG.cases[case_name]
    layout = CONFIG.layouts[case.layout]
    device = r_config.case_device(CONFIG.devices[device_id], layout)
    return case, layout, device


def expected(case_name, device_id, role):
    case, layout, device = case_view(case_name, device_id)
    return r_place.expected_allowed(device, layout, case.name, "S1", role,
                                    False)


# ------------------------------------------------ B: no time-triggered task

def test_case_without_tt_asks_only_for_the_cbs_registration():
    # Arrange: no TT registration line, cbs_task registered on its CPU
    _, _, device = case_view("E-l2only", "b1")
    reg = r_place_report.parse_registrations(
        ["[main] Registered CBS task in BPF: cbs_task tid=77 cpu=3 "
         "budget=2000us period=18000us"],
        ["  CBS task 'cbs_task' → CPU 3 (U_s=0.111111, residual=0.668889)"])

    # Act
    ok = r_place_report.registered_tids_ok(reg, {"cbs_task": 77}, device,
                                           with_cbs=True, with_tt=False)

    # Assert
    assert reg.n_tt_tid is None
    assert ok is True


def test_l2only_without_any_fault_line_gives_the_no_line_reason(tmp_path):
    # Arrange: the timpani-o log of E-l2only on the three devices
    keys = {"o_fault_identity_lines": "0", "o_fault_identity_ok": "0",
            "o_fault_type_2_tasks": "none",
            "o_fault_type_2_node_time_ns_last": "n/a"}

    # Act
    fields = tfi.e_row(tmp_path, "E-l2only", {"tree_kind": "unknown"}, keys)

    # Assert
    assert fields["check_fault_identity"] == "record"
    assert fields["reason_check_fault_identity"] == \
        "no_fault_line_of_a_judged_type"


def test_unknown_tree_with_a_line_without_node_time_stays_old_tree(
        tmp_path):
    keys = dict(tfi.identity(3, 0), o_fault_type_2_node_time_ns_last="n/a")

    fields = tfi.e_row(tmp_path, "E-l2only", {"tree_kind": "unknown"}, keys)

    assert fields["check_fault_identity"] == "record"
    assert fields["reason_check_fault_identity"].startswith("old_tree")


def test_old_tree_without_any_fault_line_keeps_the_old_tree_reason(
        tmp_path):
    keys = {"o_fault_identity_lines": "0", "o_fault_identity_ok": "0"}

    fields = tfi.e_row(tmp_path, "E-norm", {"tree_kind": "old"}, keys)

    assert fields["reason_check_fault_identity"].startswith("old_tree")


# --------------------------------------------------- C: E-l2only on L-1

@pytest.mark.parametrize("device_id, task_cpu, other_cpu, node_file", [
    ("a", 31, 30, "nodes_x86_one.yaml"),
    ("b1", 3, 2, "nodes_rpi_one.yaml"),
    ("b2", 3, 2, "nodes_rpi_one.yaml")])
def test_l2only_puts_cbs_task_on_the_only_cpu_of_the_node_file(
        device_id, task_cpu, other_cpu, node_file):
    # Act
    case, layout, device = case_view("E-l2only", device_id)

    # Assert
    assert case.layout == "L-1"
    assert device.node_file == node_file
    assert r_config.node_cpu_text(device) == f"[{task_cpu}]"
    assert expected("E-l2only", device_id, "cbs_task") == {task_cpu}
    for role in ("consumer_main", "consumer_rx"):
        assert expected("E-l2only", device_id, role) == {other_cpu}, role


def test_l2only_node_files_hold_the_one_task_cpu():
    data = os.path.join(os.path.dirname(TESTS_DIR), "target-verify",
                        "r_data")
    for name, cpu in (("nodes_x86_one.yaml", 31), ("nodes_rpi_one.yaml", 3)):
        with open(os.path.join(data, name)) as source:
            assert f"available_cpus: [{cpu}]" in source.read(), name


@pytest.fixture(scope="module")
def l2only_run(tmp_path_factory):
    outcome = runs.run(tmp_path_factory.mktemp("l2only"), mode="evt_object",
                       case="E-l2only")
    yield outcome
    runs.kill_leftovers(outcome)


def test_l2only_run_registers_cbs_task_on_the_cpu_it_is_pinned_to(
        l2only_run):
    values = l2only_run.result

    runs.assert_clean(l2only_run, "completed", 0)
    assert values["layout"] == "L-1"
    assert [values[key] for key in PLACEMENT_KEYS] == ["1"] * 4
    assert values["registered_tids_ok"] == "1"
    assert (values["n_cbs_cpu"], values["o_cbs_cpu"]) == ("3", "3")
    assert [values[key] for key in EXPECTED_KEYS] == ["3"] * 4


def test_l2only_run_keeps_the_other_evttask_threads_off_the_task_cpu(
        l2only_run):
    placement = l2only_run.text("placement.txt")
    rows = [line for line in placement.splitlines()
            if line.startswith("thread role=consumer_")]

    assert rows
    assert all(" allowed=2 expected=2 ok=1 " in line for line in rows)


def test_expected_cpu_key_is_na_for_a_snapshot_not_taken():
    # Arrange: S0 to S2 taken, S3 not (the run ended before it)
    case, layout, device = case_view("E-l2only", "b1")
    ctx = SimpleNamespace(
        case=case, layout=layout, device=device, open2=False,
        snapshots=[SimpleNamespace(label=label) for label in LABELS[:3]])

    # Act
    keys = dict(r_case_stop.expected_cbs_keys(ctx))

    # Assert
    assert [keys[key] for key in EXPECTED_KEYS] == ["3", "3", "3", "n/a"]


def test_expected_cpu_keys_follow_the_layout_in_a_b_case(tmp_path):
    outcome = runs.run(tmp_path, case="B-smoke")
    try:
        runs.assert_clean(outcome, "completed", 0)
        assert [outcome.result[key] for key in EXPECTED_KEYS] == ["2"] * 4
    finally:
        runs.kill_leftovers(outcome)


# ------------------------------------------------------ D: case B-late-t

def test_late_t_is_b_late_with_layout_l_t():
    late = CONFIG.cases["B-late"]
    late_t = CONFIG.cases[LATE_T]

    assert late_t.layout == "L-T" and late.layout == "L-C"
    assert late_t == late.__class__(**{**late.__dict__, "name": LATE_T,
                                       "layout": "L-T"})


def test_late_t_is_listed_by_series_b_but_not_run_by_it():
    assert r_config.series_of_case(LATE_T) == "B"
    for series in ("B", "E"):
        cases = [case for case, _ in r_config.SERIES_BY_NAME[series]]
        assert LATE_T not in cases


@pytest.mark.parametrize("device_id, tt_cpu, cbs_cpu, node_file", [
    ("a", 31, 30, "nodes_x86.yaml"), ("b1", 3, 2, "nodes_rpi.yaml"),
    ("b2", 3, 2, "nodes_rpi.yaml")])
def test_late_t_puts_every_other_thread_on_the_cbs_cpu(
        device_id, tt_cpu, cbs_cpu, node_file):
    # Act
    _, _, device = case_view(LATE_T, device_id)

    # Assert
    assert device.node_file == node_file
    assert r_config.node_cpu_text(device) == f"[{tt_cpu}, {cbs_cpu}]"
    assert expected(LATE_T, device_id, "tt_task") == {tt_cpu}
    assert expected(LATE_T, device_id, "cbs_task") == {cbs_cpu}
    for role in OTHER_ROLES:
        assert expected(LATE_T, device_id, role) == {cbs_cpu}, role


@pytest.fixture(scope="module")
def late_t_run(tmp_path_factory):
    outcome = runs.run(tmp_path_factory.mktemp("late_t"),
                       mode="new_tree,late_binding", case=LATE_T)
    yield outcome
    runs.kill_leftovers(outcome)


def test_late_t_run_binds_late_and_keeps_tt_cpu_free_of_other_threads(
        late_t_run):
    values = late_t_run.result
    rows = [line for line in late_t_run.text("placement.txt").splitlines()
            if line.startswith("thread role=")
            and "role=timpani_n" not in line and "role=foreign" not in line]

    runs.assert_clean(late_t_run, "completed", 0)
    assert values["layout"] == "L-T"
    assert [values[key] for key in PLACEMENT_KEYS] == ["1"] * 4
    assert values["registered_tids_ok"] == "1"
    assert values["late_order_ok"] == "1"
    assert [values[key] for key in EXPECTED_KEYS] == ["2"] * 4
    on_tt_cpu = [line for line in rows if " allowed=3 " in line]
    assert len(on_tt_cpu) == 4 and all("role=tt_task" in line
                                       for line in on_tt_cpu)
    for role in ("producer_tx", "consumer_log", "consumer_rx"):
        assert any(f"role={role} " in line and " allowed=2 " in line
                   for line in rows), role


# ------------------------------------------- summary: the new CPU check

def late_t_row(tmp_path, found="2", **result):
    run_dir = tb.make_b_run(tmp_path / "r", "B-norm-on", result={
        **tp1.NEW, **tp1.LATE_OK, "n_cbs_cpu": "2",
        **{key: "2" for key in EXPECTED_KEYS}, **result},
        n={"late_binding_found_lines": found})
    run_dir.rename(run_dir.with_name(run_dir.name.replace("B-norm-on",
                                                          LATE_T)))
    return tb.row(tb.summarise(tmp_path), LATE_T)


def l2only_row(tmp_path, **result):
    runs_dir = tmp_path / "r"
    run_dir = te.make_e_run(runs_dir, "E-norm", result={
        "tt_task_last_cpu_ok": "n/a", "tt_task_migrations_delta": "n/a",
        "n_cbs_cpu": "3", **{key: "3" for key in EXPECTED_KEYS}, **result})
    run_dir.rename(run_dir.with_name(run_dir.name.replace("E-norm",
                                                          "E-l2only")))
    lines = r_summary.summary_lines("b1", runs_dir, tmp_path / "r6_0", "E")
    return dict(part.split("=", 1) for part in lines[0].split())


def test_late_t_row_has_the_b_late_checks_and_the_cpu_check(tmp_path):
    values = late_t_row(tmp_path)

    assert tb.has_no_fail(values), tb.checks_of(values)
    for name in ("check_late_binding", "check_late_table_applied",
                 "check_no_fault", "check_no_throttle", "check_frames",
                 "check_placement", "check_registered_tids", CPU_CHECK):
        assert values[name] == "pass", name
    assert values["n_cbs_cpu"] == "2"


def test_late_t_row_lists_the_same_checks_as_b_late_plus_one(tmp_path):
    late_t = set(tb.checks_of(late_t_row(tmp_path / "t")))
    late = set(tb.checks_of(tp1.make_late_run(tmp_path / "l")))

    assert late_t - late == {CPU_CHECK}
    assert late - late_t == set()


def test_l2only_row_passes_the_cpu_check_on_the_table_cpu(tmp_path):
    fields = l2only_row(tmp_path)

    assert fields[CPU_CHECK] == "pass"
    assert fields["check_registered_tids"] == "pass"
    assert fields["missing"] == "none"


@pytest.mark.parametrize("label", LABELS)
def test_cpu_check_fails_when_one_snapshot_expects_another_cpu(tmp_path,
                                                                label):
    fields = l2only_row(tmp_path, **{f"cbs_task_expected_cpus_{label}": "2"})

    assert fields[CPU_CHECK] == "fail"


def test_cpu_check_fails_when_the_registration_cpu_is_not_the_pinned_cpu(
        tmp_path):
    # Arrange: the first-run shape, registered on 31, pinned to 30
    pinned = {key: "30" for key in EXPECTED_KEYS}

    # Act
    fields = l2only_row(tmp_path, n_cbs_cpu="31", **pinned)

    # Assert
    assert fields[CPU_CHECK] == "fail"
    assert fields["n_cbs_cpu"] == "31"


def test_cpu_check_fails_on_the_first_run_where_the_keys_are_missing(
        tmp_path):
    # Arrange: the first P1 run had n_cbs_cpu=31 and no expected keys
    run_dir = te.make_e_run(tmp_path / "r", "E-norm",
                            result={"n_cbs_cpu": "31"})
    run_dir.rename(run_dir.with_name(run_dir.name.replace("E-norm",
                                                          "E-l2only")))

    # Act
    lines = r_summary.summary_lines("b1", tmp_path / "r", tmp_path / "r6_0",
                                    "E")
    fields = dict(part.split("=", 1) for part in lines[0].split())

    # Assert
    assert fields[CPU_CHECK] == "fail"
    assert "cbs_task_expected_cpus_S0" in fields["missing"]


def test_cpu_check_fails_when_the_expected_value_is_a_cpu_list(tmp_path):
    fields = l2only_row(tmp_path, cbs_task_expected_cpus_S1="2-3")

    assert fields[CPU_CHECK] == "fail"


@pytest.mark.parametrize("case", ["B-smoke", "B-share", "B-norm-on",
                                  "B-lone-on"])
def test_other_b_cases_have_no_cpu_check(tmp_path, case):
    values = tb.row_for(tmp_path, case)

    assert CPU_CHECK not in values
    assert "cbs_task_expected_cpus_S0" not in values


def test_b_late_and_e_norm_have_no_cpu_check(tmp_path):
    late = tp1.make_late_run(tmp_path / "l")
    norm = te.row_of(tmp_path / "n", "E-norm")

    assert CPU_CHECK not in late
    assert CPU_CHECK not in norm
