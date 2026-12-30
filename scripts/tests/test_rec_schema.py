# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/rec_schema.py.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import copy
import json
import os
import sys

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import rec_schema  # noqa: E402  (path set above)


def model_header(**overrides):
    record = rec_schema.header(
        src="MODEL", run="model", clock="MODEL_US", node="model",
        tool="explain_view", version="1", commit="abc", header_blob="def",
        dirty=False, masked=True)
    return {**record, **overrides}


def a_contract(**overrides):
    record = rec_schema.contract(
        task="demo", task_class="cbs", budget_us=2000, period_us=20000,
        deadline_us=5000, mit_us=20000, origin="scenario")
    return {**record, **overrides}


def a_step(**overrides):
    """A post step: Event 1 arrives, Job 1 is queued."""
    record = rec_schema.step(
        t_us=0, input="post", origin="scenario", rule="E_post",
        interval_state="waiting", throttled=0, remaining_us=2000,
        window_end_us=None, interval_seq=0, job=None, queued=1, flags=[],
        charged_us=None, late_us=None, step_job=1, abs_deadline_us=5000,
        job_late_us=None)
    return {**record, **overrides}


def a_check(**overrides):
    record = rec_schema.check(name="attach", expected="1", actual="1",
                              verdict="PASS")
    return {**record, **overrides}


def as_lines(*records):
    return [json.dumps(r) for r in records]


def without(record, key):
    return {k: v for k, v in record.items() if k != key}


def error_of(lines):
    with pytest.raises(ValueError) as info:
        rec_schema.validate_lines(lines)
    return str(info.value)


# ---------------------------------------------------------------- builders

def swapped(record, first, second):
    """A copy of record with the places of two keys swapped."""
    keys = list(record)
    i, j = keys.index(first), keys.index(second)
    keys[i], keys[j] = keys[j], keys[i]
    return {k: record[k] for k in keys}


@pytest.mark.parametrize("record,first,second", [
    (a_step(), "tt_active", "queued"),
    (a_step(), "t_us", "kind"),
    (a_contract(), "period_us", "budget_us"),
    (model_header(), "src", "schema"),
    (a_check(), "actual", "expected"),
])
def test_rejects_a_record_whose_keys_are_out_of_the_fixed_order(record,
                                                                first,
                                                                second):
    # Arrange
    lines = as_lines(model_header(), swapped(record, first, second))
    if record["kind"] == "header":
        lines = as_lines(swapped(record, first, second))

    # Act
    message = error_of(lines)

    # Assert
    assert "keys are out of order" in message
    assert f"{record['kind']} record" in message


def test_header_builder_puts_schema_and_kind_first():
    # Arrange / Act
    record = model_header()

    # Assert
    assert list(record)[:2] == ["kind", "schema"]
    assert record["kind"] == "header"
    assert record["schema"] == rec_schema.SCHEMA == "timpani-rec/1"


def test_step_builder_keeps_the_runner_key_order():
    # Arrange / Act
    record = a_step()

    # Assert
    assert list(record) == ["kind", "t_us", "input", "origin", "rule",
                            "interval_state", "throttled", "remaining_us",
                            "window_end_us", "interval_seq", "job", "queued",
                            "tt_active", "flags", "charged_us", "late_us",
                            "slice_us", "step_job", "abs_deadline_us",
                            "job_late_us", "tt_abs_deadline_us",
                            "tt_late_us", "tt_dmiss_count"]


def test_contract_builder_writes_class_key():
    # Arrange / Act
    record = a_contract()

    # Assert
    assert record["class"] == "cbs"
    assert record["kind"] == "contract"


def test_step_builder_returns_a_new_flags_list():
    # Arrange
    flags = ["THROTTLED"]

    # Act
    record = rec_schema.step(
        t_us=0, input="enqueue", origin="scenario", rule="R2_ready",
        interval_state="active", throttled=0, remaining_us=1,
        window_end_us=None, interval_seq=1, job=None, queued=1, flags=flags,
        charged_us=None, late_us=None, step_job=None, abs_deadline_us=None,
        job_late_us=None)
    record["flags"].append("X")

    # Assert
    assert flags == ["THROTTLED"]


# ---------------------------------------------------------------- accept

def test_validate_lines_accepts_a_valid_file_and_returns_a_tuple():
    # Arrange
    lines = as_lines(model_header(), a_contract(), a_step(), a_check())

    # Act
    records = rec_schema.validate_lines(lines)

    # Assert
    assert isinstance(records, tuple)
    assert [r["kind"] for r in records] == ["header", "contract", "step",
                                            "check"]
    assert records[2]["remaining_us"] == 2000


def test_validate_lines_accepts_trailing_newlines():
    # Arrange
    lines = [line + "\n" for line in as_lines(model_header(), a_step())]

    # Act
    records = rec_schema.validate_lines(lines)

    # Assert
    assert len(records) == 2


def test_validate_lines_accepts_a_measured_verdict_header():
    # Arrange
    header = model_header(src="MEASURED", run="verdict", clock="MONOTONIC")

    # Act
    records = rec_schema.validate_lines(as_lines(header))

    # Assert
    assert records[0]["src"] == "MEASURED"


def test_validate_lines_accepts_null_contract_values():
    # Arrange
    contract = a_contract(budget_us=None, period_us=None, deadline_us=None)

    # Act
    records = rec_schema.validate_lines(as_lines(model_header(), contract))

    # Assert
    assert records[1]["budget_us"] is None


def test_validate_lines_does_not_modify_its_input():
    # Arrange
    lines = as_lines(model_header(), a_contract(), a_step())
    before = copy.deepcopy(lines)

    # Act
    records = rec_schema.validate_lines(lines)
    records[1]["task"] = "changed"

    # Assert
    assert lines == before
    assert rec_schema.validate_lines(lines)[1]["task"] == "demo"


def test_validate_lines_accepts_a_tuple_input():
    # Arrange
    lines = tuple(as_lines(model_header()))

    # Act
    records = rec_schema.validate_lines(lines)

    # Assert
    assert records[0]["kind"] == "header"


# ---------------------------------------------------------------- reject

def test_rejects_an_empty_file():
    assert "no records" in error_of([])


def test_rejects_a_first_line_that_is_not_a_header():
    # Arrange
    lines = as_lines(a_contract(), model_header())

    # Act
    message = error_of(lines)

    # Assert
    assert "line 1" in message
    assert "header" in message


def test_error_line_numbers_follow_first_number():
    # Arrange
    lines = as_lines(model_header(), a_step(t_us=-1))

    # Act
    with pytest.raises(ValueError) as info:
        rec_schema.validate_lines(lines, first_number=0)

    # Assert
    assert str(info.value).startswith("line 1:")


def test_rejects_a_second_header():
    message = error_of(as_lines(model_header(), model_header()))

    assert "line 2" in message


def test_rejects_a_line_that_is_not_json():
    message = error_of([json.dumps(model_header()), "{not json"])

    assert "line 2" in message
    assert "JSON" in message


def test_rejects_a_line_that_is_not_an_object():
    message = error_of([json.dumps(model_header()), "[1, 2]"])

    assert "line 2" in message


def test_rejects_a_blank_line():
    message = error_of([json.dumps(model_header()), "   "])

    assert "line 2" in message


def test_rejects_an_unknown_kind():
    # Arrange
    lines = as_lines(model_header(), {"kind": "segment", "t_us": 1})

    # Act
    message = error_of(lines)

    # Assert
    assert "line 2" in message
    assert "segment" in message


def test_rejects_a_record_without_kind():
    message = error_of(as_lines(model_header(), without(a_step(), "kind")))

    assert "line 2" in message


@pytest.mark.parametrize("key,value", [
    ("src", "SIMULATED"),
    ("run", "replay"),
    ("clock", "BOOTTIME"),
    ("schema", "timpani-rec/2"),
])
def test_rejects_an_unknown_header_enum_value(key, value):
    # Arrange
    header = model_header(**{key: value})

    # Act
    message = error_of(as_lines(header))

    # Assert
    assert "line 1" in message
    assert key in message


@pytest.mark.parametrize("record", [
    a_contract(**{"class": "rt"}),
    a_contract(origin="guess"),
    a_check(verdict="MAYBE"),
    a_step(interval_state="running"),
])
def test_rejects_an_unknown_enum_value_in_other_kinds(record):
    message = error_of(as_lines(model_header(), record))

    assert "line 2" in message


@pytest.mark.parametrize("src,run,clock", [
    ("MODEL", "verdict", "MODEL_US"),
    ("MODEL", "trace", "MODEL_US"),
    ("MODEL", "model", "MONOTONIC"),
    ("MODEL", "model", "NONE"),
    ("MEASURED", "model", "MONOTONIC"),
    ("MEASURED", "verdict", "MODEL_US"),
])
def test_rejects_a_src_run_clock_combination_that_does_not_fit(src, run,
                                                                clock):
    # Arrange
    header = model_header(src=src, run=run, clock=clock)

    # Act
    message = error_of(as_lines(header))

    # Assert
    assert "line 1" in message
    assert "MODEL" in message


@pytest.mark.parametrize("value", [1.5, "100", True, [1]])
def test_rejects_a_time_field_that_is_not_an_integer_or_null(value):
    # Arrange
    record = a_step(t_us=0, late_us=value)

    # Act
    message = error_of(as_lines(model_header(), record))

    # Assert
    assert "line 2" in message
    assert "late_us" in message


def test_rejects_a_negative_time_field():
    message = error_of(as_lines(model_header(), a_step(t_us=-1)))

    assert "t_us" in message


def test_rejects_a_contract_time_that_is_not_an_integer():
    message = error_of(as_lines(model_header(), a_contract(period_us=2e4)))

    assert "period_us" in message


@pytest.mark.parametrize("kind_record,key", [
    (a_step(), "remaining_us"),
    (a_step(), "flags"),
    (a_contract(), "deadline_us"),
    (a_check(), "verdict"),
])
def test_rejects_a_missing_required_key(kind_record, key):
    # Arrange
    record = without(kind_record, key)

    # Act
    message = error_of(as_lines(model_header(), record))

    # Assert
    assert "line 2" in message
    assert key in message


def test_rejects_a_header_without_masked():
    message = error_of(as_lines(without(model_header(), "masked")))

    assert "masked" in message


def test_rejects_an_unknown_key():
    message = error_of(as_lines(model_header(), a_step(extra=1)))

    assert "extra" in message


def test_rejects_flags_that_are_not_a_list_of_strings():
    message = error_of(as_lines(model_header(), a_step(flags=[1])))

    assert "flags" in message


def test_rejects_a_throttled_value_other_than_zero_or_one():
    message = error_of(as_lines(model_header(), a_step(throttled=2)))

    assert "throttled" in message


def test_rejects_a_dirty_value_that_is_not_bool_or_unknown():
    message = error_of(as_lines(model_header(dirty="maybe")))

    assert "dirty" in message


def test_rejects_a_string_field_with_a_number():
    message = error_of(as_lines(model_header(), a_step(rule=3)))

    assert "rule" in message


# ---------------------------------------------------------------- mit_us

def test_contract_builder_puts_mit_us_right_after_deadline_us():
    # Arrange / Act
    record = a_contract()

    # Assert
    assert list(record) == ["kind", "task", "class", "budget_us",
                            "period_us", "deadline_us", "mit_us", "origin"]
    assert record["mit_us"] == 20000


@pytest.mark.parametrize("value", [20000, 4294967295, None])
def test_validate_lines_accepts_an_integer_or_null_mit_us(value):
    # Arrange
    contract = a_contract(mit_us=value)

    # Act
    records = rec_schema.validate_lines(as_lines(model_header(), contract))

    # Assert
    assert records[1]["mit_us"] == value


@pytest.mark.parametrize("value", ["20000", 2e4, True, [20000], -1, 0])
def test_rejects_a_mit_us_that_is_not_a_positive_integer_or_null(value):
    # Arrange
    contract = a_contract(mit_us=value)

    # Act
    message = error_of(as_lines(model_header(), contract))

    # Assert
    assert "line 2" in message
    assert "mit_us" in message


def test_zero_is_still_a_valid_time_for_the_other_contract_times():
    # Arrange: only mit_us has the 1.. range of the runner (budget_us 0
    # too, so that the premise C <= D holds)
    contract = a_contract(budget_us=0, deadline_us=0)

    # Act
    records = rec_schema.validate_lines(as_lines(model_header(), contract))

    # Assert
    assert (records[1]["budget_us"], records[1]["deadline_us"]) == (0, 0)


def test_rejects_a_contract_without_mit_us():
    message = error_of(as_lines(model_header(), without(a_contract(),
                                                        "mit_us")))

    assert "mit_us" in message


def test_validate_lines_accepts_the_derived_mit_violation_flag_on_a_post():
    # Arrange
    step = a_step(t_us=15000, flags=["CARRYOVER", "derived_mit_violation"])

    # Act
    records = rec_schema.validate_lines(as_lines(model_header(), step))

    # Assert
    assert records[1]["flags"] == ["CARRYOVER", "derived_mit_violation"]


# ---------------------------------------------------------------- step fields

def a_throttle_enter(**overrides):
    """The enqueue step that enters a throttle episode after a run_end."""
    return a_step(**{
        "t_us": 2000, "input": "enqueue", "rule": "R2_throttle_enter",
        "interval_state": "active", "throttled": 1, "remaining_us": 0,
        "window_end_us": 20000, "interval_seq": 1, "job": 1, "queued": 0,
        "flags": ["THROTTLED", "bpf_budget_exceed", "bpf_needs_enq_last"],
        "step_job": None, "abs_deadline_us": None, **overrides})


def a_deadline_step(**overrides):
    """The step the tool generates at the deadline of a throttled Job."""
    return a_step(**{
        "t_us": 5000, "input": "deadline", "origin": "tool",
        "rule": "E_deadline_miss", "interval_state": "active",
        "throttled": 1, "remaining_us": 0, "window_end_us": 20000,
        "interval_seq": 1, "job": 1, "queued": 0,
        "flags": ["THROTTLED", "derived_deadline_miss",
                  "derived_miss_throttled"], **overrides})


def a_late_done(**overrides):
    """A done 16000 us after the deadline of Job 1."""
    return a_step(**{
        "t_us": 21000, "input": "done", "rule": "E_done_last",
        "interval_state": "active", "remaining_us": 2000,
        "window_end_us": 40000, "interval_seq": 1, "job": None, "queued": 0,
        "flags": ["THROTTLED", "derived_done_late"], "job_late_us": 16000,
        **overrides})


def accepted(*steps):
    return rec_schema.validate_lines(as_lines(model_header(), a_contract(),
                                              *steps))


def test_step_flag_order_lists_scheduler_flags_then_tool_flags():
    # Arrange / Act
    order = rec_schema.FLAG_ORDER

    # Assert
    assert order == ("THROTTLED", "CARRYOVER", "bpf_budget_exceed",
                     "bpf_needs_enq_last", "bpf_tt_preempt",
                     "bpf_tt_holds_dispatch", "bpf_tt_dmiss",
                     "node_kick_held_back", "node_tt_dmiss_reported",
                     "derived_mit_violation", "derived_deadline_miss",
                     "derived_miss_throttled", "derived_miss_not_started",
                     "derived_done_late", "derived_tt_slot_overrun")


@pytest.mark.parametrize("step", [
    a_step(), a_throttle_enter(), a_deadline_step(), a_late_done(),
    a_throttle_enter(flags=["THROTTLED", "CARRYOVER", "bpf_budget_exceed"]),
    a_deadline_step(throttled=0, queued=1, flags=[
        "derived_deadline_miss", "derived_miss_not_started"]),
    a_late_done(flags=[], job_late_us=None, t_us=5000),
])
def test_validate_lines_accepts_the_step_kinds_of_the_runner(step):
    # Arrange / Act
    records = accepted(step)

    # Assert
    assert records[2] == step


@pytest.mark.parametrize("key,value", [
    ("job", 0), ("job", -1), ("job", "1"), ("step_job", 0),
    ("queued", -1), ("queued", None), ("interval_seq", -1),
    ("interval_seq", None), ("origin", "runner"),
])
def test_rejects_a_step_field_out_of_its_range(key, value):
    # Arrange
    step = a_step(**{key: value})

    # Act
    message = error_of(as_lines(model_header(), step))

    # Assert
    assert "line 2" in message
    assert key in message


@pytest.mark.parametrize("step,needle", [
    (a_step(input="deadline"), "origin"),
    (a_deadline_step(origin="scenario"), "origin"),
    (a_step(origin="tool"), "origin"),
    (a_step(abs_deadline_us=None), "abs_deadline_us"),
    (a_step(step_job=None), "abs_deadline_us"),
])
def test_rejects_a_step_whose_origin_or_job_fields_do_not_fit(step, needle):
    # Arrange / Act
    message = error_of(as_lines(model_header(), step))

    # Assert
    assert needle in message


@pytest.mark.parametrize("flags,needle", [
    (["mystery"], "unknown flag"),
    (["THROTTLED", "THROTTLED"], "twice"),
    (["CARRYOVER", "THROTTLED"], "order"),
    (["derived_mit_violation", "CARRYOVER"], "order"),
    (["throttled"], "unknown flag"),
])
def test_rejects_flags_with_unknown_names_duplicates_or_wrong_order(flags,
                                                                    needle):
    # Arrange
    step = a_step(flags=flags)

    # Act
    message = error_of(as_lines(model_header(), step))

    # Assert
    assert needle in message


def test_accepts_an_unknown_upper_case_scheduler_flag():
    # Arrange: job_fsm.h may grow a bit (D-10 names TASK_EXIT)
    step = a_step(flags=["TASK_EXIT"])

    # Act
    records = accepted(step)

    # Assert
    assert records[2]["flags"] == ["TASK_EXIT"]


@pytest.mark.parametrize("step,needle", [
    (a_step(flags=["bpf_budget_exceed"]), "bpf_budget_exceed"),
    (a_throttle_enter(flags=["THROTTLED"]), "bpf_budget_exceed"),
    (a_throttle_enter(rule="R2_throttle_stay"), "bpf_budget_exceed"),
    (a_throttle_enter(flags=["THROTTLED", "bpf_needs_enq_last"]),
     "bpf_budget_exceed"),
    (a_throttle_enter(input="done", rule="E_done_last", flags=[
        "THROTTLED", "derived_mit_violation"]), "derived_mit_violation"),
    (a_deadline_step(flags=["THROTTLED", "derived_miss_throttled"]),
     "derived_deadline_miss"),
    (a_late_done(flags=["derived_deadline_miss"], job_late_us=None),
     "derived_deadline_miss"),
    (a_deadline_step(flags=["THROTTLED", "derived_deadline_miss"]),
     "derived_miss_throttled"),
    (a_deadline_step(throttled=0, flags=["derived_deadline_miss",
                                         "derived_miss_throttled"]),
     "derived_miss_throttled"),
    (a_step(flags=["derived_miss_not_started"]), "derived_miss_not_started"),
    (a_step(flags=["derived_done_late"]), "derived_done_late"),
])
def test_rejects_a_tool_flag_on_a_step_it_does_not_belong_to(step, needle):
    # Arrange / Act
    message = error_of(as_lines(model_header(), step))

    # Assert
    assert "line 2" in message
    assert needle in message


@pytest.mark.parametrize("step", [
    a_late_done(job_late_us=None),
    a_late_done(flags=["THROTTLED"]),
    a_late_done(job_late_us=15999),
    a_late_done(t_us=5000, job_late_us=0),
    a_step(job_late_us=3),
])
def test_rejects_a_late_completion_whose_lateness_does_not_add_up(step):
    # Arrange / Act
    message = error_of(as_lines(model_header(), step))

    # Assert
    assert "job_late_us" in message or "derived_done_late" in message


def test_validate_lines_accepts_times_beyond_32_bits():
    # Arrange: t_dl and window_end_us may exceed 4294967295 (README, Time)
    step = a_step(t_us=4294967295, abs_deadline_us=4294967295 + 5000)

    # Act
    records = accepted(step)

    # Assert
    assert records[2]["abs_deadline_us"] == 4294972295


# ---------------------------------------------------------------- contract

@pytest.mark.parametrize("overrides,needle", [
    ({"mit_us": 19999}, "mit_us 19999 is below period_us 20000"),
    ({"deadline_us": 20001}, "deadline_us 20001 is above mit_us 20000"),
    ({"budget_us": 5001}, "budget_us 5001 is above deadline_us 5000"),
    ({"budget_us": 5001, "mit_us": None},
     "budget_us 5001 is above deadline_us 5000"),
])
def test_rejects_a_scenario_contract_that_breaks_a_design_premise(overrides,
                                                                  needle):
    # Arrange
    contract = a_contract(**overrides)

    # Act
    message = error_of(as_lines(model_header(), contract))

    # Assert
    assert "line 2" in message
    assert needle in message


def test_period_is_checked_before_deadline_against_the_mit():
    # Arrange
    contract = a_contract(mit_us=4000)

    # Act
    message = error_of(as_lines(model_header(), contract))

    # Assert
    assert "period_us" in message


@pytest.mark.parametrize("overrides", [
    {"mit_us": 20000, "deadline_us": 20000},
    {"budget_us": 5000, "deadline_us": 5000},
    {"budget_us": None, "deadline_us": 1},
    {"mit_us": None, "deadline_us": 30000},
    {"period_us": None, "deadline_us": None, "mit_us": 1},
])
def test_accepts_a_contract_at_the_premise_boundary_or_with_unknowns(
        overrides):
    # Arrange
    contract = a_contract(**overrides)

    # Act
    records = rec_schema.validate_lines(as_lines(model_header(), contract))

    # Assert
    assert records[1]["kind"] == "contract"


def test_a_recorded_contract_is_not_held_to_the_design_premises():
    # Arrange: a scheduler log records what was deployed, premise or not
    contract = a_contract(origin="scheduler_log", mit_us=1000)

    # Act
    records = rec_schema.validate_lines(as_lines(model_header(), contract))

    # Assert
    assert records[1]["mit_us"] == 1000
