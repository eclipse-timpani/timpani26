# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/r_config.py and the data files in
scripts/target-verify/r_data/.

r_config.py is pure data; the tests check the values against the bundle R
spec (runner.md section 2) and the data files against the parsers that read
them (timpani-o/src/node_config.cpp and scripts/mock_pullpiri.py at
ac9ba39). PyYAML is not in the system Python, so the workload files are
read with a small line reader.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import dataclasses
import os
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import r_config  # noqa: E402  (path set above)

DATA_DIR = Path(SCRIPTS_DIR) / "target-verify" / "r_data"
HOME = Path("/home/op")

# scripts/mock_pullpiri.yaml at ac9ba39, copied here so that the test does
# not depend on a source tree.
MOCK_PULLPIRI_YAML = """\
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT

workloads:
  - workload_id: fcw_producer_tt
    temporal_class: TEMPORAL_PERIODIC
    tasks:
      - name: tt_task
        priority: 20
        policy: FIFO
        cpu_affinity: 0x1
        period: 20000
        runtime: 2000
        deadline: 20000
        release_time: 0
        max_dmiss: 2

  - workload_id: verify_wl_cbs
    temporal_class: TEMPORAL_SPORADIC
    tasks:
      - name: cbs_task
        priority: 18
        policy: FIFO
        cpu_affinity: 0x1
        period: 20000
        runtime: 2000
        deadline: 5000
        release_time: 0
        max_dmiss: 2

"""
NODE_ID_LINE = "        node_id: t26s2"
TT_WORKLOAD_LINES = 14         # "workloads:" plus the TT workload with node_id
CBS_PERIOD_LINE = 22          # "period:" of cbs_task (design T = 18,000 us)

# scripts/mock_pullpiri.py:38-52 at ac9ba39.
WORKLOAD_KEYS = {"workload_id", "temporal_class", "tasks"}
TASK_KEYS = {"name", "priority", "policy", "cpu_affinity", "period",
             "release_time", "runtime", "deadline", "node_id", "max_dmiss"}
TOP_KEYS = {"workloads"}


def content_lines(text):
    """Lines without comments and without trailing empty lines."""
    lines = [line for line in text.split("\n")
             if not line.lstrip().startswith("#")]
    while lines and not lines[-1].strip():
        lines.pop()
    while lines and not lines[0].strip():
        lines.pop(0)
    return lines


def with_node_ids(lines):
    result = []
    for line in lines:
        result.append(line)
        if line.strip() == "max_dmiss: 2":
            result.append(NODE_ID_LINE)
    return result


def yaml_keys(text):
    keys = set()
    for line in content_lines(text):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("- "):
            stripped = stripped[2:]
        keys.add(stripped.split(":", 1)[0])
    return keys


# ----------------------------------------------------------------- paths

def test_paths_for_puts_everything_under_home_t26s2():
    paths = r_config.paths_for(HOME)

    base = HOME / "t26s2"
    assert paths.home == HOME
    assert paths.base == base
    assert paths.src == base / "src"
    assert paths.tools_tree == base / "tools"
    assert paths.tools_dir == base / "tools/scripts/target-verify"
    assert paths.data_dir == base / "tools/scripts/target-verify/r_data"
    assert paths.build == base / "build"
    assert paths.runs == base / "out/r"
    assert paths.r6_0 == base / "out/r6_0"
    assert paths.out == base / "out"
    assert paths.lock == base / "r.lock"
    assert paths.series_lock == base / "series.lock"
    assert paths.venv_dir == HOME / "verify-53-v3/patched/scripts/.venv"
    assert paths.venv_py == (
        HOME / "verify-53-v3/patched/scripts/.venv/bin/python3")
    assert paths.old_logs == HOME / "verify-53-v3/logs"


def test_run_name_matches_readme_format():
    assert r_config.run_name("b1", "R1-a", 1) == "b1_a0e6e8d_R1-a_1"


def test_code_commit_is_the_head_of_pr_127():
    # Feature 013 with develop_1.0 at 98a2a98; the short form is its prefix.
    assert r_config.CODE_COMMIT == "a0e6e8da32d1422796d4624a6aa73fb8beb29a8d"
    assert r_config.CODE_COMMIT7 == "a0e6e8d"
    assert r_config.CODE_COMMIT.startswith(r_config.CODE_COMMIT7)


def test_show_path_replaces_home_with_dollar_home():
    path = HOME / "t26s2/out/r"

    assert r_config.show_path(path, HOME) == "$HOME/t26s2/out/r"
    assert r_config.show_path(HOME, HOME) == "$HOME"


def test_show_path_keeps_paths_outside_home():
    assert r_config.show_path(Path("/sys/fs/cgroup"), HOME) == (
        "/sys/fs/cgroup")
    assert r_config.show_path(Path("/home/operator"), HOME) == (
        "/home/operator")


def test_roots_under_puts_the_four_roots_below_the_base(tmp_path):
    roots = r_config.Roots.under(tmp_path)

    assert roots.proc == tmp_path / "proc"
    assert roots.sys == tmp_path / "sys"
    assert roots.shm == tmp_path / "dev/shm"
    assert roots.cgroup == tmp_path / "sys/fs/cgroup"
    assert r_config.Roots.real().cgroup == Path("/sys/fs/cgroup")


# ----------------------------------------------------------- usage errors

def test_usage_error_returns_none_for_valid_case_and_rep():
    config = r_config.DEFAULT_CONFIG

    assert r_config.usage_error(config, "b1", "R1-a", 2) is None
    assert r_config.usage_error(config, "a", "R6-X", 3) is None


def test_usage_error_returns_message_when_device_is_unknown():
    message = r_config.usage_error(r_config.DEFAULT_CONFIG, "c", "R1-a", 1)

    assert message == "unknown device c"


def test_usage_error_returns_message_when_case_is_unknown():
    message = r_config.usage_error(r_config.DEFAULT_CONFIG, "a", "R4", 1)

    assert message == "unknown case R4"


def test_usage_error_returns_message_when_r6x_is_asked_on_a_pi():
    message = r_config.usage_error(r_config.DEFAULT_CONFIG, "b2", "R6-X", 1)

    assert message == "case R6-X is not run on device b2"


@pytest.mark.parametrize("rep", [0, 3])
def test_usage_error_returns_message_when_rep_is_out_of_range(rep):
    message = r_config.usage_error(r_config.DEFAULT_CONFIG, "a", "R1-a", rep)

    assert message == "rep must be 1..2 for case R1-a"


# ----------------------------------------------------------------- series

B_ORDER = ("B-smoke", "B-share", "B-norm-on", "B-lone-on")


@pytest.mark.parametrize("device", ["a", "b1", "b2"])
def test_series_is_the_four_b_cases_in_order_with_one_rep(device):
    series = r_config.series_for(r_config.DEFAULT_CONFIG, device)

    assert series == tuple((name, 1) for name in B_ORDER)


def test_series_has_length_4_and_every_case_is_defined():
    config = r_config.DEFAULT_CONFIG

    assert len(r_config.SERIES) == 4
    assert all(case in config.cases for case, _ in r_config.SERIES)


def test_series_holds_no_r_case():
    assert not [case for case, _ in r_config.SERIES
                if case.startswith("R")]


def test_series_omits_nothing_when_open6_is_false():
    config = r_config.make_config(r6_s_control=False)

    series = r_config.series_for(config, "b1")

    assert "R6-S" not in config.cases
    assert series == tuple((name, 1) for name in B_ORDER)


def test_r6_0_is_off_the_series_path_by_default():
    assert r_config.RUN_R6_0 is False


def test_series_is_empty_for_an_unknown_device():
    assert r_config.series_for(r_config.DEFAULT_CONFIG, "c") == ()


# ------------------------------------------------------------ consistency

def test_every_case_refers_to_a_known_build_layout_and_workload_file():
    config = r_config.DEFAULT_CONFIG

    for case in config.cases.values():
        assert case.build in config.builds, case.name
        assert case.layout in config.layouts, case.name
        assert case.workload in r_config.WORKLOAD_IDS, case.name
        assert case.devices <= set(config.devices), case.name


def test_workload_and_node_files_exist_in_r_data():
    config = r_config.DEFAULT_CONFIG
    names = {case.workload for case in config.cases.values()}
    names |= {device.node_file for device in config.devices.values()}
    names |= set(r_config.ONE_CPU_NODE_FILES.values())

    for name in names:
        assert (DATA_DIR / name).is_file(), name


def test_devices_have_task_cpus_inside_the_isolated_set():
    for device in r_config.DEFAULT_CONFIG.devices.values():
        assert r_config.task_cpus(device) <= device.isolated_cpus
        assert device.tt_cpu != device.cbs_cpu


def test_extra_cpu_is_isolated_and_not_a_task_cpu():
    devices = r_config.DEFAULT_CONFIG.devices

    assert devices["a"].extra_cpu == 29
    assert devices["b1"].extra_cpu is None
    assert devices["b2"].extra_cpu is None
    extra = devices["a"].extra_cpu
    assert extra in devices["a"].isolated_cpus
    assert extra not in r_config.task_cpus(devices["a"])


def test_r6x_runs_only_where_an_extra_cpu_exists():
    config = r_config.DEFAULT_CONFIG

    for device_id in config.cases["R6-X"].devices:
        assert config.devices[device_id].extra_cpu is not None


def test_config_mappings_are_read_only():
    config = r_config.DEFAULT_CONFIG

    with pytest.raises(TypeError):
        config.cases["R9"] = config.cases["R1-a"]
    with pytest.raises(TypeError):
        config.devices["c"] = config.devices["a"]
    with pytest.raises(dataclasses.FrozenInstanceError):
        config.limits.poll_s = 1.0


def test_r5_window_ends_150_s_after_t0():
    config = r_config.DEFAULT_CONFIG
    r5 = config.cases["R5"]

    assert config.limits.settle_s + r5.window_s == 150
    assert r5.stop_offset_s == 60
    assert r5.reps == 3


def test_open_point_constants_have_the_recommended_defaults():
    assert r_config.OPEN_1_EXAMPLE_BUILD_TYPE == ""
    assert r_config.OPEN_2_TASKS_ON_PAIR is True
    assert r_config.ALLOW_SIGKILL_TIMPANI_N is True
    assert r_config.OPEN_4_ACCEPT_D18 is True
    assert r_config.OPEN_5_DEFAULT_LAYOUT == "L-T"
    assert r_config.OPEN_6_R6_S_CONTROL is True
    assert r_config.OPEN_7_DOMINANT_SHARE == 0.7
    assert r_config.OPEN_7_R6X_MAX_IRQ == 120
    assert r_config.OPEN_7_R6X_MAX_FOREIGN_RUN_MS == 120.0


def test_cases_match_the_spec_table():
    cases = r_config.DEFAULT_CONFIG.cases
    overrun = ("--overrun-ms", "10")

    assert cases["R-smoke"].window_s == 20
    assert cases["R-smoke"].consumer_args == ()
    assert cases["R1-b"].consumer_args == overrun
    assert cases["R2-b"].build == "n-on-norm"
    assert cases["R2-b"].layout == "L-C"
    assert cases["R3"].window_s == 1800
    assert cases["R6-T"].consumer is False
    assert cases["R6-T"].workload == "wl_tt.yaml"
    assert cases["R6-S"].layout == "L-S"
    assert cases["R6-X"].devices == frozenset({"a"})
    # Every Job of tt_task ends after its 20 ms deadline
    assert {name: case.producer_args for name, case in cases.items()
            if case.producer_args} == {
                "D-late": ("--tt-overrun-ms", "25"),
                "E-olost": ("--tt-overrun-ms", "25")}


def test_kernel_releases_of_the_three_devices():
    releases = {name: device.kernel_release for name, device
                in r_config.DEFAULT_CONFIG.devices.items()}

    assert releases["b1"] == "6.12.115-rt-timpani-rpi5"
    assert set(releases) == {"a", "b1", "b2"}


def test_b_cases_match_the_spec_table():
    cases = r_config.DEFAULT_CONFIG.cases
    expected = {
        "B-smoke": ("n-off-norm", "L-C", (), 20),
        "B-share": ("n-off-norm", "L-1", ("--overrun-ms", "25"), 60),
        "B-norm-on": ("n-on-norm", "L-C", (), 60),
        "B-lone-on": ("n-on-norm", "L-C", ("--overrun-ms", "10"), 60),
    }

    for name, (build, layout, args, window_s) in expected.items():
        case = cases[name]
        assert (case.build, case.layout, case.consumer_args,
                case.window_s) == (build, layout, args, window_s), name
        assert case.workload == "wl_both.yaml"
        assert case.consumer is True and case.reps == 1
        assert case.stop_offset_s is None
        assert case.devices == frozenset({"a", "b1", "b2"})


def test_b_constants_have_the_spec_values():
    assert r_config.B_WINDOW_S == 60
    assert r_config.B_REPS == 1
    assert r_config.OVERRUN_LONE == ("--overrun-ms", "10")
    assert r_config.OVERRUN_SHARE == ("--overrun-ms", "25")


def test_b_cases_pin_exact_and_start_no_clock_sampler():
    cases = r_config.DEFAULT_CONFIG.cases

    for name in B_ORDER:
        assert cases[name].pin_exact is True, name
        assert cases[name].sampler is False, name


D_ORDER = ("D-late", "D-hang")


def test_d_cases_are_the_smoke_set_up_with_a_30_s_window():
    cases = r_config.DEFAULT_CONFIG.cases

    for name in D_ORDER:
        case = cases[name]
        smoke = dataclasses.replace(
            cases["B-smoke"], name=name, window_s=30,
            producer_args=case.producer_args,
            freeze_producer=case.freeze_producer)
        assert case == smoke, name


def test_each_d_case_disturbs_the_producer_in_its_own_way():
    late, hang = (r_config.DEFAULT_CONFIG.cases[name] for name in D_ORDER)

    assert (late.producer_args, late.freeze_producer) == (
        ("--tt-overrun-ms", "25"), False)
    assert (hang.producer_args, hang.freeze_producer) == ((), True)


def test_only_d_hang_freezes_the_producer():
    cases = r_config.DEFAULT_CONFIG.cases

    assert [name for name, case in cases.items()
            if case.freeze_producer] == ["D-hang"]


def test_tt_overrun_is_longer_than_the_deadline_of_tt_task():
    text = (DATA_DIR / "wl_both.yaml").read_text()
    first = next(line for line in content_lines(text)
                 if line.strip().startswith("deadline:"))

    assert int(r_config.TT_OVERRUN[1]) * 1000 > int(first.split(":")[1])


@pytest.mark.parametrize("device", ["a", "b1", "b2"])
def test_series_d_lists_the_two_d_cases_in_order(device):
    config = r_config.DEFAULT_CONFIG

    assert r_config.series_for(config, device, "D") == tuple(
        (name, 1) for name in D_ORDER)
    assert [r_config.series_of_case(name) for name in D_ORDER] == ["D", "D"]


def test_series_d_is_not_one_of_the_series_with_a_smoke_case():
    assert "D" not in r_config.SERIES_BY_NAME


def test_r_cases_keep_the_pair_and_the_clock_sampler():
    cases = r_config.DEFAULT_CONFIG.cases

    r_cases = [case for name, case in cases.items() if name.startswith("R")]
    assert r_cases
    assert all(case.pin_exact is False for case in r_cases)
    assert all(case.sampler is True for case in r_cases)


def test_layout_l1_is_shared_and_puts_unregistered_threads_on_extra():
    layout = r_config.LAYOUTS["L-1"]

    assert (layout.unregistered, layout.moves, layout.shared) == (
        "extra", True, True)
    assert not any(other.shared for name, other in r_config.LAYOUTS.items()
                   if name != "L-1")


@pytest.mark.parametrize("device_id,tt,extra,node_file", [
    ("a", 31, 30, "nodes_x86_one.yaml"),
    ("b1", 3, 2, "nodes_rpi_one.yaml"),
    ("b2", 3, 2, "nodes_rpi_one.yaml")])
def test_case_device_for_l1_puts_cbs_on_tt_cpu_and_extra_on_old_cbs(
        device_id, tt, extra, node_file):
    base = r_config.DEVICES[device_id]

    derived = r_config.case_device(base, r_config.LAYOUTS["L-1"])

    assert (derived.tt_cpu, derived.cbs_cpu, derived.extra_cpu) == (
        tt, tt, extra)
    assert derived.node_file == node_file
    assert derived.isolated_cpus == base.isolated_cpus
    assert derived.kernel_release == base.kernel_release
    assert base.cbs_cpu != tt          # the input is not changed


@pytest.mark.parametrize("layout", ["L-C", "L-T", "L-X", "L-S"])
def test_case_device_keeps_the_device_for_other_layouts(layout):
    base = r_config.DEVICES["a"]

    assert r_config.case_device(base, r_config.LAYOUTS[layout]) is base


def test_one_cpu_node_files_cover_every_device():
    assert set(r_config.ONE_CPU_NODE_FILES) == set(r_config.DEVICES)


def test_node_cpu_text_lists_tt_cpu_first():
    devices = r_config.DEFAULT_CONFIG.devices

    assert r_config.node_cpu_text(devices["a"]) == "[31, 30]"
    assert r_config.node_cpu_text(devices["b2"]) == "[3, 2]"


@pytest.mark.parametrize("device_id,text", [("a", "[31]"), ("b1", "[3]")])
def test_node_cpu_text_lists_a_shared_cpu_once(device_id, text):
    shared = r_config.case_device(r_config.DEVICES[device_id],
                                  r_config.LAYOUTS["L-1"])

    assert r_config.node_cpu_text(shared) == text
    assert r_config.task_cpus(shared) == frozenset({shared.tt_cpu})


def test_ports_in_hex_match_the_spec_values():
    assert ["%04X" % port for port in r_config.TCP_PORTS] == [
        "C384", "C38C", "C397"]
    assert "%04X" % r_config.PORT_SOMEIP_UDP == "771A"


# ------------------------------------------------------------- data files

@pytest.mark.parametrize("name,cpus", [("nodes_x86.yaml", "[31, 30]"),
                                       ("nodes_rpi.yaml", "[3, 2]"),
                                       ("nodes_x86_one.yaml", "[31]"),
                                       ("nodes_rpi_one.yaml", "[3]")])
def test_node_files_follow_the_timpani_o_parser_rules(name, cpus):
    text = (DATA_DIR / name).read_text()

    assert "\t" not in text and "\r" not in text
    assert text.endswith("\n") and not text.endswith("\n\n")
    lines = [line for line in text.split("\n")[:-1]
             if not line.startswith("#")]
    assert lines == ["nodes:", "  t26s2:",
                     "    available_cpus: " + cpus]


def test_node_files_list_tt_cpu_first_then_cbs_cpu():
    devices = r_config.DEFAULT_CONFIG.devices

    for device in devices.values():
        text = (DATA_DIR / device.node_file).read_text()
        assert ("available_cpus: " + r_config.node_cpu_text(device)) in text


def test_one_cpu_node_files_hold_the_shared_cpu_of_every_device():
    layout = r_config.LAYOUTS["L-1"]

    for base in r_config.DEVICES.values():
        device = r_config.case_device(base, layout)
        text = (DATA_DIR / device.node_file).read_text()
        assert ("available_cpus: " + r_config.node_cpu_text(device)) in text


def test_wl_both_matches_mock_pullpiri_yaml_plus_node_id_with_cbs_t_18000():
    text = (DATA_DIR / "wl_both.yaml").read_text()

    expected = with_node_ids(content_lines(MOCK_PULLPIRI_YAML))
    lines = content_lines(text)
    changed = [i for i, (got, want) in enumerate(zip(lines, expected))
               if got != want]
    assert len(lines) == len(expected)
    assert changed == [CBS_PERIOD_LINE]
    assert lines[CBS_PERIOD_LINE] == "        period: 18000"
    assert expected[CBS_PERIOD_LINE] == "        period: 20000"
    assert "verify_wl_cbs" in "\n".join(lines[:CBS_PERIOD_LINE])
    assert text.endswith("\n") and "\t" not in text


def test_wl_tt_holds_only_the_tt_workload():
    text = (DATA_DIR / "wl_tt.yaml").read_text()

    full = with_node_ids(content_lines(MOCK_PULLPIRI_YAML))
    assert content_lines(text) == full[:TT_WORKLOAD_LINES]
    assert "verify_wl_cbs" not in text and "TT workload only" in text


@pytest.mark.parametrize("name", ["wl_both.yaml", "wl_tt.yaml"])
def test_workload_files_use_only_known_mock_pullpiri_keys(name):
    keys = yaml_keys((DATA_DIR / name).read_text())

    assert keys <= WORKLOAD_KEYS | TASK_KEYS | TOP_KEYS
    assert "node_id" in keys
