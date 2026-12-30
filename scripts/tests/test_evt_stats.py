# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/evt_log_parse.py and evt_stats.py.

The lines are built from the format strings of the code at 1678138
(evttask.c:556-561, timpani-n main.cpp:641-645, 765, 1201-1202, 1231,
evt_fault_poller.cpp:177-186, 221-222, timpani-o
orchestrator_service.cpp:141-145, 161-164) and fault_sink.py, each with
the runner's stamp where the runner stamps it.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import sys

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import evt_log_parse as lp  # noqa: E402  (path set above)
import evt_stats  # noqa: E402

SUMMARY = ("EVTTASK name=cbs_task posted=1200 accepted=1190 "
           "rejected_inactive=10 rejected_full=0 rejected_inval=0 "
           "received=1190 done=1190 done_inactive=0 late=0 order_errors=0 "
           "pending=0 unfinished=0 unexpected=0 poster_skipped=0 "
           "result=PASS")
N_LOG = """\
1796600000.100000 [main] Applied SCHED_EXT to CBS cbs_task tid=4242
1796600000.100100 [main] Activated L2 Event source cbs_task
1796600001.000000 [EvtFaultPoller] L2 dmiss: task=cbs_task dmiss=2/2 within limit
1796600001.100000 [EvtFaultPoller] L2 dmiss: task=cbs_task dmiss=3/2 limit exceeded, reported
1796600001.100100 [main] L2 fault: DMISS task=cbs_task count=3. Forwarding fault to Timpani-O.
1796600001.200000 [main] L2 fault: MIT_VIOLATION task=cbs_task count=2. Forwarding fault to Timpani-O.
1796600001.300000 [main] L2 fault: MIT_VIOLATION task=cbs_task count=4. Forwarding fault to Timpani-O.
1796600001.300500 [main] L2 fault: MIT_VIOLATION task=other count=9. Forwarding fault to Timpani-O.
1796600001.400000 [EvtFaultPoller] L2 queue overflow: task=cbs_task overflow +5, total 5
1796600001.500000 [EvtFaultPoller] L2 queue overflow: task=cbs_task overflow +2, total 7
1796600001.600000 [EvtFaultPoller] L2 dmiss: task=cbs_task dmiss=4/2 already reported
1796600009.000000 [main] Fault threshold exceeded! Forwarding fault to Timpani-O. workload_hash=0x1 task_hash=0x2 dmiss_count=0
"""
O_LOG = """\
1796600001.100500 [Orchestrator] Fault from t26s2 task=cbs_task type=1 count=3 dmiss_count=3 current_limit=2
1796600001.100600 [Orchestrator] DMISS limit reached: workload=verify_wl_cbs task=cbs_task dmiss_count=3 current_limit=2
1796600001.200500 [Orchestrator] Fault from t26s2 task=cbs_task type=4 count=2 dmiss_count=0 current_limit=0
1796600001.300500 [Orchestrator] Fault from t26s2 task=cbs_task type=4 count=4 dmiss_count=0 current_limit=0
1796600009.000500 [Orchestrator] Fault from t26s2 task= type=2 count=1 dmiss_count=0 current_limit=0
"""
SINK = """\
fault_sink_version=2
listening port=50071 address=127.0.0.1 t=1796600000.000000
fault t=1796600001.101 workload_id=verify_wl_cbs node_id=t26s2 task_name=cbs_task type=DMISS cumulative_dmiss=3 type_value=1 count=3
fault t=1796600001.201 workload_id=verify_wl_cbs node_id=t26s2 task_name=cbs_task type=MIT_VIOLATION cumulative_dmiss=0 type_value=4 count=2
fault t=1796600001.301 workload_id=verify_wl_cbs node_id=t26s2 task_name=cbs_task type=MIT_VIOLATION cumulative_dmiss=0 type_value=4 count=4
fault t=1796600009.001 workload_id=verify_wl_cbs node_id=t26s2 task_name=123 type=BUDGET_EXCEED cumulative_dmiss=0 type_value=2 count=1
stop signal=SIGTERM t=1796600010.000000
summary faults=4 type_UNKNOWN=0 type_DMISS=1 type_other=3 first_t=1 last_t=2
"""
SLOT = "evt_shm=ok\nevt_cnt_missed=4\nevt_cnt_overflow=7\n"


def facts(**files):
    texts = {"app": f"1796600020.000000 {SUMMARY}\n", "n": N_LOG, "o": O_LOG,
             "sink": SINK, "slot": SLOT}
    texts.update(files)
    return dict(evt_stats.collect("cbs_task", texts))


# ---------------------------------------------------------------- parsers

def test_evttask_line_gives_every_field():
    fields = lp.evttask_fields(SUMMARY)

    assert fields["posted"] == "1200"
    assert fields["result"] == "PASS"
    assert set(fields) == set(lp.EVTTASK_FIELDS)


def test_evttask_line_without_a_field_is_not_a_summary():
    assert lp.evttask_fields(SUMMARY.replace(" pending=0", "")) is None


def test_other_line_is_not_a_summary():
    assert lp.evttask_fields("evttask: order error: got gen=1") is None


@pytest.mark.parametrize("text, expected", [
    ("[main] Activated L2 Event source cbs_task", "activated"),
    ("[main] Deactivated L2 Event source cbs_task", "deactivated"),
    ("[main] Activated L2 Event source cbs_task2", None),
    ("[EvtRuntime] L2 source cbs_task not activated (NOT_PINNED)", None),
])
def test_source_event_matches_only_the_exact_task(text, expected):
    assert lp.source_event(text, "cbs_task") == expected


def test_l2_fault_line_gives_kind_task_and_count():
    fault = lp.l2_fault("[main] L2 fault: MIT_VIOLATION task=cbs_task "
                        "count=12. Forwarding fault to Timpani-O.")

    assert fault == lp.L2Fault("MIT_VIOLATION", "cbs_task", 12)


def test_bpf_fault_line_is_not_an_l2_fault():
    assert lp.l2_fault("[main] Fault threshold exceeded! Forwarding fault "
                       "to Timpani-O. workload_hash=0x1") is None


@pytest.mark.parametrize("suffix, reported", [
    ("/2 limit exceeded, reported", True), ("/2 within limit", False),
    ("/2 already reported", False), (" (no limit configured)", False)])
def test_dmiss_line_is_reported_only_when_the_limit_is_passed(suffix,
                                                              reported):
    line = lp.dmiss_line("[EvtFaultPoller] L2 dmiss: task=cbs_task "
                         f"dmiss=3{suffix}")

    assert line == lp.DmissLine("cbs_task", 3, reported)


def test_overflow_line_gives_added_and_total():
    line = lp.overflow_line("[EvtFaultPoller] L2 queue overflow: "
                            "task=cbs_task overflow +4, total 11")

    assert line == lp.OverflowLine("cbs_task", 4, 11)


def test_o_fault_line_with_count_is_parsed():
    fault = lp.o_fault("[Orchestrator] Fault from t26s2 task=cbs_task type=4 "
                       "count=2 dmiss_count=0 current_limit=0")

    assert fault == lp.OFault("cbs_task", 4, 2, 0, 0)


def test_o_fault_line_without_count_has_none():
    fault = lp.o_fault("[Orchestrator] Fault from t26s2 task= type=2 "
                       "dmiss_count=0 current_limit=0")

    assert fault == lp.OFault("", 2, None, 0, 0)


def test_sink_line_without_type_value_has_none():
    fault = lp.sink_fault("fault t=1 workload_id=w node_id=n task_name=t "
                          "type=DMISS cumulative_dmiss=0")

    assert fault == lp.SinkFault("t", "DMISS", None, None)


def test_sink_record_lines_other_than_fault_are_skipped():
    assert lp.sink_fault("summary faults=0 type_UNKNOWN=0") is None


# ----------------------------------------------------------------- stats

def test_app_keys_come_from_the_summary_line():
    found = facts()

    assert (found["app_line"], found["app_posted"], found["app_result"]) \
        == ("1", "1200", "PASS")


def test_missing_summary_line_gives_app_line_0_and_na():
    found = facts(app="1796600020.000000 evttask: something\n")

    assert (found["app_line"], found["app_posted"]) == ("0", "n/a")


def test_activation_time_and_counts_of_the_source():
    found = facts()

    assert found["n_activated"] == "1"
    assert found["n_activated_first_unix"] == "1796600000.100100"
    assert (found["n_deactivated"], found["n_deactivated_first_unix"]) == \
        ("0", "n/a")


def test_activation_after_the_deactivation_is_counted():
    n_log = N_LOG + ("1796600002.000000 [main] Deactivated L2 Event source "
                     "cbs_task\n1796600003.000000 [main] Activated L2 Event "
                     "source cbs_task\n")

    found = facts(n=n_log)

    assert (found["n_activated"], found["n_deactivated"],
            found["n_activated_after_deactivated"]) == ("2", "1", "1")


def test_reports_of_the_task_are_counted_and_summed():
    found = facts()

    assert (found["n_l2_reports"], found["n_dmiss_reports"],
            found["n_dmiss_report_counts"]) == ("3", "1", "3")
    assert (found["n_mit_reports"], found["n_mit_count_sum"],
            found["n_mit_count_min"]) == ("2", "6", "2")
    assert found["n_mit_gap_min_ms"] == "100.000"
    assert found["n_l2_other_reports"] == "0"


def test_poller_lines_give_the_reported_value_and_overflow_totals():
    found = facts()

    assert (found["n_dmiss_lines"], found["n_dmiss_last"],
            found["n_dmiss_reported_lines"],
            found["n_dmiss_reported_value"]) == ("3", "4", "1", "3")
    assert (found["n_overflow_lines"], found["n_overflow_added_sum"],
            found["n_overflow_total_last"]) == ("2", "7", "7")


def test_first_dmiss_line_of_the_task_gives_its_stamp():
    assert facts()["n_dmiss_first_unix"] == "1796600001.000000"
    assert facts(n="")["n_dmiss_first_unix"] == "n/a"


def test_runtime_problem_lines_are_counted():
    n_log = N_LOG + ("1796600002.000000 [EvtRuntime] pin failed for L2 source cbs_task "
                     "(NO_FREE_SLOT): it stays inactive\n")

    assert facts(n=n_log)["n_runtime_problem_lines"] == "1"


def test_monitor_and_owner_failure_lines_are_counted():
    # deadline_monitor.cpp:157-162, evt_shm_owner.cpp:296-297; the
    # "created" line of evt_shm_owner.cpp:210 is not a failure.
    n_log = N_LOG + (
        "1796600000.050000 [EvtShmOwner] shm /timpani_evt created, "
        "instance_id 4242\n"
        "1796600000.060000 [DeadlineMonitor] SCHED_FIFO priority 90 not "
        "applied (Operation not permitted); scanning with the default "
        "policy, misses may be detected late\n"
        "1796600000.070000 [EvtShmOwner] pin of cbs_task to slot 0 refused "
        "(-22)\n")

    found = facts(n=n_log)

    assert (found["n_monitor_problem_lines"],
            found["n_owner_problem_lines"]) == ("1", "1")
    assert found["n_owner_created_lines"] == "1"


def test_no_failure_line_gives_zero_problem_counts():
    found = facts()

    assert (found["n_monitor_problem_lines"], found["n_owner_problem_lines"],
            found["n_owner_created_lines"]) == ("0", "0", "0")


def test_o_keys_cover_the_task_only():
    found = facts()

    assert (found["o_l2_faults"], found["o_l2_dmiss"],
            found["o_l2_dmiss_counts"], found["o_l2_dmiss_dmiss_count"],
            found["o_l2_dmiss_current_limit"]) == ("3", "1", "3", "3", "2")
    assert (found["o_l2_mit"], found["o_l2_mit_sum"], found["o_l2_other"],
            found["o_l2_count_missing"], found["o_l2_limit_reached"]) == \
        ("2", "6", "0", "0", "1")


def test_sink_keys_cover_the_task_and_check_type_numbers():
    found = facts()

    assert (found["sink_faults_all"], found["sink_l2_faults"],
            found["sink_l2_dmiss"], found["sink_l2_dmiss_counts"]) == \
        ("4", "3", "1", "3")
    assert (found["sink_l2_mit"], found["sink_l2_mit_sum"],
            found["sink_l2_other"]) == ("2", "6", "0")
    assert (found["sink_count_missing"],
            found["sink_type_value_mismatch"]) == ("0", "0")


def test_sink_type_number_that_differs_from_the_name_is_counted():
    sink = SINK.replace("type=DMISS cumulative_dmiss=3 type_value=1",
                        "type=DMISS cumulative_dmiss=3 type_value=4")

    assert facts(sink=sink)["sink_type_value_mismatch"] == "1"


def test_slot_lines_are_passed_through():
    found = facts()

    assert (found["evt_shm"], found["evt_cnt_missed"]) == ("ok", "4")


def test_missing_slot_file_gives_evt_shm_na():
    assert facts(slot=None)["evt_shm"] == "n/a"


def test_mid_window_slot_lines_are_passed_through():
    found = facts(slot_mid="evt_mid_shm=ok\nevt_mid_cnt_missed=9\n")

    assert (found["evt_mid_shm"], found["evt_mid_cnt_missed"]) == ("ok", "9")
    assert found["evt_cnt_missed"] == "4"


def test_missing_mid_window_slot_gives_evt_mid_shm_na():
    assert facts()["evt_mid_shm"] == "n/a"


def test_main_prints_key_lines_and_marks_missing_files(tmp_path, capsys):
    # Arrange
    (tmp_path / "n.log").write_text(N_LOG)
    args = ["--task", "cbs_task", "--app", str(tmp_path / "consumer.log"),
            "--n", str(tmp_path / "n.log"), "--o", str(tmp_path / "o.log"),
            "--sink", str(tmp_path / "sink.txt"),
            "--slot", str(tmp_path / "evt_slot.txt"),
            "--slot-mid", str(tmp_path / "evt_slot_mid.txt")]

    # Act
    status = evt_stats.main(args)

    # Assert
    out = capsys.readouterr().out.splitlines()
    assert status == evt_stats.EXIT_OK
    assert out[0] == "tool=evt_stats"
    assert "n_activated=1" in out
    assert "app_file=missing" in out and "n_file=missing" not in out
    assert "slot_mid_file=missing" in out


def test_main_without_task_is_a_usage_error():
    assert evt_stats.main(["--app", "a"]) == evt_stats.EXIT_USAGE
