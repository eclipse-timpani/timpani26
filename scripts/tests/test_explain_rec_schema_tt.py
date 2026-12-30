# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for the TT part of scripts/target-verify/rec_schema.py: the TT
contract record, the TT fields and flags of a step record and the rules a
single record must keep (timpani-n/tests/explain/README.md, "TT layer",
"Output format").

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import json
import os
import sys

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import rec_schema  # noqa: E402  (path set above)


def model_header():
    return rec_schema.header(
        src="MODEL", run="model", clock="MODEL_US", node="model",
        tool="explain_view", version="1", commit="abc", header_blob="def",
        dirty=False, masked=True)


def a_tt_contract(**overrides):
    record = rec_schema.tt_contract(
        task="brake", period_us=10000, wcet_us=2000, deadline_us=5000,
        max_dmiss=0, derived_tt_blocking_us=2000, origin="scenario")
    return {**record, **overrides}


def tt_step(**overrides):
    """A tt_release at 10000 us: the TT task is released, tt_active 1."""
    record = rec_schema.step(
        t_us=10000, input="tt_release", origin="scenario", rule="TT_release",
        interval_state="waiting", throttled=0, remaining_us=2000,
        window_end_us=None, interval_seq=0, job=None, queued=0, flags=[],
        charged_us=None, late_us=None, step_job=None, abs_deadline_us=None,
        job_late_us=None, tt_active=1, slice_us=None,
        tt_abs_deadline_us=15000, tt_late_us=None, tt_dmiss_count=None)
    return {**record, **overrides}


def tt_sleep(**overrides):
    """A tt_sleep 500 us after the TT deadline 15000 us: a miss."""
    return tt_step(**{"t_us": 15500, "input": "tt_sleep", "rule": "TT_sleep",
                      "tt_active": 0, "flags": ["bpf_tt_dmiss"],
                      "tt_late_us": 500, "tt_dmiss_count": 1, **overrides})


def run_end(**overrides):
    """A run_end that the TT release at 10000 us preempted."""
    return tt_step(**{"input": "run_end", "rule": "R2_charge",
                      "interval_state": "active", "remaining_us": 1000,
                      "window_end_us": 29000, "interval_seq": 1,
                      "charged_us": 1000, "tt_abs_deadline_us": None,
                      "flags": ["bpf_tt_preempt"], **overrides})


def check_step(**overrides):
    """A replenish_check at the window end while TT is active."""
    return tt_step(**{"t_us": 21000, "input": "replenish_check",
                      "rule": "no_kick", "interval_state": "active",
                      "throttled": 1, "remaining_us": 0,
                      "window_end_us": 21000, "interval_seq": 1,
                      "tt_abs_deadline_us": None,
                      "flags": ["THROTTLED", "bpf_tt_holds_dispatch",
                                "node_kick_held_back"], **overrides})


def run_start(**overrides):
    return tt_step(**{"t_us": 9000, "input": "run_start",
                      "rule": "first_run", "interval_state": "active",
                      "window_end_us": 29000, "interval_seq": 1,
                      "tt_active": 0, "slice_us": 1000,
                      "tt_abs_deadline_us": None, **overrides})


def as_lines(*records):
    return [json.dumps(r) for r in records]


def accepted(*records):
    return rec_schema.validate_lines(as_lines(model_header(), *records))


def error_of(*records):
    with pytest.raises(ValueError) as info:
        rec_schema.validate_lines(as_lines(model_header(), *records))
    return str(info.value)


# ---------------------------------------------------------------- builders

def test_step_builder_keeps_the_runner_key_order_with_the_tt_fields():
    # Arrange / Act
    record = tt_step()

    # Assert
    assert list(record) == [
        "kind", "t_us", "input", "origin", "rule", "interval_state",
        "throttled", "remaining_us", "window_end_us", "interval_seq", "job",
        "queued", "tt_active", "flags", "charged_us", "late_us", "slice_us",
        "step_job", "abs_deadline_us", "job_late_us", "tt_abs_deadline_us",
        "tt_late_us", "tt_dmiss_count"]


def test_tt_contract_builder_keeps_the_runner_key_order():
    # Arrange / Act
    record = a_tt_contract()

    # Assert
    assert list(record) == ["kind", "task", "class", "period_us", "wcet_us",
                            "deadline_us", "max_dmiss",
                            "derived_tt_blocking_us", "origin"]
    assert record["class"] == "tt"


def test_schema_name_stays_timpani_rec_1():
    assert rec_schema.SCHEMA == "timpani-rec/1"


def test_flag_order_is_the_order_of_the_readme():
    assert rec_schema.FLAG_ORDER == (
        "THROTTLED", "CARRYOVER", "bpf_budget_exceed", "bpf_needs_enq_last",
        "bpf_tt_preempt", "bpf_tt_holds_dispatch", "bpf_tt_dmiss",
        "node_kick_held_back", "node_tt_dmiss_reported",
        "derived_mit_violation", "derived_deadline_miss",
        "derived_miss_throttled", "derived_miss_not_started",
        "derived_done_late", "derived_tt_slot_overrun")


# ---------------------------------------------------------------- accept

@pytest.mark.parametrize("record", [
    a_tt_contract(), tt_step(), tt_sleep(), run_end(), check_step(),
    run_start(),
    tt_step(input="tt_run_start", rule="TT_run"),
    tt_sleep(t_us=15000, flags=[], tt_late_us=None, tt_dmiss_count=0),
    tt_sleep(flags=["bpf_tt_dmiss", "node_tt_dmiss_reported",
                    "derived_tt_slot_overrun"], tt_dmiss_count=2),
    check_step(rule="no_kick", throttled=0, remaining_us=500,
               window_end_us=13000, t_us=13000,
               flags=["bpf_tt_holds_dispatch"]),
    check_step(rule="kick", tt_active=0, flags=["THROTTLED"]),
    a_tt_contract(origin="scheduler_log", max_dmiss=None),
])
def test_validate_lines_accepts_the_tt_records_of_the_runner(record):
    # Arrange / Act
    records = accepted(record)

    # Assert
    assert records[1] == record


def test_validate_lines_accepts_a_tt_contract_after_the_cbs_contract():
    # Arrange
    cbs = rec_schema.contract(task="demo", task_class="cbs", budget_us=2000,
                              period_us=20000, deadline_us=5000,
                              mit_us=20000, origin="scenario")

    # Act
    records = accepted(cbs, a_tt_contract())

    # Assert
    assert [r["class"] for r in records[1:]] == ["cbs", "tt"]


# ---------------------------------------------------------------- contract

@pytest.mark.parametrize("record,needle", [
    (a_tt_contract(budget_us=1), "unknown key"),
    ({k: v for k, v in a_tt_contract().items() if k != "wcet_us"},
     "wcet_us"),
    (a_tt_contract(max_dmiss=-1), "max_dmiss"),
    (a_tt_contract(max_dmiss="0"), "max_dmiss"),
    (a_tt_contract(wcet_us=1.5), "wcet_us"),
    (a_tt_contract(derived_tt_blocking_us=-1), "derived_tt_blocking_us"),
])
def test_rejects_a_tt_contract_with_a_wrong_key_or_value(record, needle):
    # Arrange / Act
    message = error_of(record)

    # Assert
    assert needle in message


@pytest.mark.parametrize("overrides,needle", [
    ({"wcet_us": 6000},
     "tt: wcet_us 6000 is above deadline_us 5000: timpani-o cannot place "
     "the slot in its frame (TtSlotConflict, place_tt_slots)"),
    ({"deadline_us": 12000},
     "tt: deadline_us 12000 is above period_us 10000: the model assumes "
     "one run per period (D <= P)"),
])
def test_rejects_a_scenario_tt_contract_that_breaks_a_tt_check(overrides,
                                                               needle):
    # Arrange / Act
    message = error_of(a_tt_contract(**overrides))

    # Assert
    assert needle in message


@pytest.mark.parametrize("overrides,needle", [
    ({"period_us": None}, "tt: period_us must be a positive integer"),
    ({"period_us": 0}, "tt: period_us must be a positive integer"),
    ({"wcet_us": 0}, "tt: wcet_us must be a positive integer"),
    ({"wcet_us": None}, "tt: wcet_us must be a positive integer"),
    ({"deadline_us": None}, "tt: deadline_us must be a positive integer"),
    ({"max_dmiss": None}, "tt: max_dmiss must be a non-negative integer"),
])
def test_rejects_a_scenario_tt_contract_without_a_value_the_runner_needs(
        overrides, needle):
    # Arrange: the runner reads 1..4294967295 for the times and 0.. for
    # max_dmiss, so a scenario contract always has them

    # Act
    message = error_of(a_tt_contract(**overrides))

    # Assert
    assert needle in message


def test_a_recorded_tt_contract_is_not_held_to_the_tt_checks():
    # Arrange
    record = a_tt_contract(origin="scheduler_log", wcet_us=6000)

    # Act
    records = accepted(record)

    # Assert
    assert records[1]["wcet_us"] == 6000


# ---------------------------------------------------------------- fields

@pytest.mark.parametrize("record,needle", [
    (tt_step(tt_active=2), "tt_active"),
    (tt_step(tt_active=None), "tt_active"),
    (tt_step(tt_dmiss_count=-1), "tt_dmiss_count"),
    (run_start(slice_us=0), "slice_us"),
    (run_start(slice_us=None), "slice_us"),
    (tt_step(slice_us=10), "slice_us"),
    (tt_step(tt_abs_deadline_us=None), "tt_abs_deadline_us"),
    (run_end(tt_abs_deadline_us=15000), "tt_abs_deadline_us"),
    (tt_step(tt_dmiss_count=0), "tt_dmiss_count"),
    (tt_sleep(tt_dmiss_count=None), "tt_dmiss_count"),
])
def test_rejects_a_tt_field_out_of_its_range_or_on_the_wrong_step(record,
                                                                  needle):
    # Arrange / Act
    message = error_of(record)

    # Assert
    assert needle in message


@pytest.mark.parametrize("record,needle", [
    (tt_step(rule="TT_sleep"), "TT_release"),
    (tt_step(input="post", rule="TT_release"), "TT_release"),
    (check_step(rule="R2_ready"), "kick"),
    (run_end(rule="kick"), "replenish_check"),
    (tt_step(tt_active=0), "tt_active"),
    (tt_sleep(tt_active=1), "tt_active"),
])
def test_rejects_a_tt_input_with_the_wrong_rule_or_tt_active(record, needle):
    # Arrange / Act
    message = error_of(record)

    # Assert
    assert needle in message


# ---------------------------------------------------------------- flags

@pytest.mark.parametrize("record,needle", [
    (tt_sleep(flags=[], tt_late_us=None), "bpf_tt_dmiss"),
    (tt_sleep(t_us=15000), "bpf_tt_dmiss"),
    (tt_step(flags=["bpf_tt_dmiss"]), "bpf_tt_dmiss"),
    (tt_sleep(tt_late_us=400), "tt_late_us"),
    (tt_sleep(tt_late_us=None), "tt_late_us"),
    (tt_sleep(flags=["node_tt_dmiss_reported"], tt_late_us=None, t_us=15000,
              tt_dmiss_count=0), "node_tt_dmiss_reported"),
    (tt_step(flags=["derived_tt_slot_overrun"]), "derived_tt_slot_overrun"),
    (run_end(flags=[]), "bpf_tt_preempt"),
    (run_end(tt_active=0), "bpf_tt_preempt"),
    (tt_step(flags=["bpf_tt_preempt"]), "bpf_tt_preempt"),
    (tt_sleep(flags=["bpf_tt_dmiss", "bpf_tt_holds_dispatch"]),
     "bpf_tt_holds_dispatch"),
    (check_step(flags=["THROTTLED", "bpf_tt_holds_dispatch"]),
     "node_kick_held_back"),
    (check_step(t_us=20000, flags=["THROTTLED", "bpf_tt_holds_dispatch",
                                   "node_kick_held_back"]),
     "node_kick_held_back"),
    (tt_step(flags=["node_kick_held_back"]), "node_kick_held_back"),
    (check_step(rule="kick"), "kick"),
    (check_step(tt_active=0, flags=["THROTTLED", "node_kick_held_back"]),
     "kick"),
    (tt_step(input="enqueue", rule="R2_throttle_enter", throttled=1,
             tt_abs_deadline_us=None, interval_state="active",
             flags=["THROTTLED", "bpf_budget_exceed", "bpf_needs_enq_last"]),
     "bpf_needs_enq_last"),
])
def test_rejects_a_tt_flag_that_does_not_fit_its_step(record, needle):
    # Arrange / Act
    message = error_of(record)

    # Assert
    assert needle in message


def test_rejects_tt_flags_out_of_order():
    # Arrange
    record = tt_sleep(flags=["derived_tt_slot_overrun", "bpf_tt_dmiss"])

    # Act
    message = error_of(record)

    # Assert
    assert "order" in message


def test_a_deadline_step_keeps_tt_active_and_the_hold_flag_only():
    # Arrange
    record = tt_step(
        t_us=14000, input="deadline", origin="tool", rule="E_deadline_miss",
        interval_state="active", window_end_us=29000, interval_seq=1, job=1,
        step_job=1, abs_deadline_us=14000, tt_abs_deadline_us=None,
        flags=["bpf_tt_holds_dispatch", "derived_deadline_miss"])

    # Act
    records = accepted(record)

    # Assert
    assert records[1]["tt_active"] == 1


def test_validate_lines_does_not_modify_a_tt_record():
    # Arrange
    record = tt_sleep()
    lines = as_lines(model_header(), record)
    before = list(lines)

    # Act
    rec_schema.validate_lines(lines)

    # Assert
    assert lines == before
    assert record["flags"] == ["bpf_tt_dmiss"]
