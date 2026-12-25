# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Tests that the target tools read the logs of the old source trees
(develop_1.0 up to PR #87 and its head 581bb2e) and of the new P1 tree
(develop_1.0 with PR #104 and #105) in the same way: the readiness lines
of the two example applications, their helper threads (radar_tx,
fcw_log), the tree kind, and the timpani-o fault and reject lines
(feature 008 P1, A1 to A3 of the tools order).

Old lines: examples/someip/src/libtimpani_rt.cpp:157-158 at 581bb2e.
New lines: mock_radar_producer.cpp print_banner, fcw_consumer.cpp main,
orchestrator_service.cpp handle_fault_info, schedinfo_service.cpp
RejectWorkload of the P1 tree.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import sys

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import evt_log_parse as lp  # noqa: E402  (path set above)
import o_log_stats as olog  # noqa: E402
import r_case_ready as ready  # noqa: E402
import r_config  # noqa: E402
import r_place  # noqa: E402

OLD_INIT = ("[libtimpani_rt] timpani_rt_init: Library initialized "
            "successfully. (/timpani_rt SHM: connected)")
NEW_INIT = ("[libtimpani_rt] timpani_rt_init: Library initialized "
            "successfully.")
TTSCHED = "[radar] Using ttsched futex wakeup (/timpani_ttsched SHM)..."
NEW_HEADER = ("[radar] per frame: period = wake-to-wake, jitter = period - "
              "20 ms, cpu = CPU time used, resp = wake->hand-over to "
              "radar_tx (send and print run there)")
LISTENING = ("[vsomeip-mock] Listening for SOME/IP packets on port 30490")
NEW_SOURCE = "[fcw] Event source opened: cbs_task (libtimpani_evt)"
OLD_FAULT = ("[Orchestrator] Fault from t26s2 task=cbs_task type=2 "
             "count=1 dmiss_count=0 current_limit=2")
NEW_FAULT = OLD_FAULT + " node_time_ns=1796600001100500000"
NEW_REJECT = ("10:26:43.002 [E] Workload rejected: reason=UTIL_EXCEEDED "
              "workload=verify_wl_cbs node=t26s2 task=cbs_task "
              "detail=node 't26s2': CBS utilization exceeded")
OLD_REJECT = ("10:26:43.002 [E] Scheduling infeasible after adding "
              "workload 'verify_wl_cbs': CBS utilization exceeded")


def threads(*comms):
    return [r_place.ThreadId(tid, comm)
            for tid, comm in enumerate(comms, start=40)]


def count_of(facts, key):
    return dict(facts.counts)[key]


# ------------------------------------------------------------ readiness

@pytest.mark.parametrize("texts", [
    (OLD_INIT, TTSCHED),
    (NEW_INIT, TTSCHED, NEW_HEADER)])
def test_producer_is_ready_on_the_init_line_of_old_and_new_trees(texts):
    assert ready.producer_lines_ready(texts)


def test_producer_is_not_ready_without_the_ttsched_line():
    assert not ready.producer_lines_ready((NEW_INIT,))


@pytest.mark.parametrize("texts", [
    (OLD_INIT, LISTENING),
    (NEW_SOURCE, LISTENING)])
def test_consumer_is_ready_on_the_old_shm_or_the_new_source_line(texts):
    assert ready.consumer_lines_ready(texts)


@pytest.mark.parametrize("texts", [
    (LISTENING,),
    (NEW_SOURCE,),
    (NEW_INIT, LISTENING)])
def test_consumer_is_not_ready_without_listening_and_one_source_line(texts):
    assert not ready.consumer_lines_ready(texts)


# ----------------------------------------------------------- tree kind

@pytest.mark.parametrize("producer, consumer, kind", [
    ((OLD_INIT, TTSCHED), (OLD_INIT, LISTENING), "old"),
    ((NEW_INIT, TTSCHED, NEW_HEADER), (NEW_SOURCE, LISTENING), "new"),
    ((NEW_INIT, TTSCHED, NEW_HEADER), (), "new"),
    ((), (NEW_SOURCE,), "new"),
    ((OLD_INIT,), (), "old"),
    ((), (), "unknown")])
def test_tree_kind_comes_from_the_application_logs(producer, consumer, kind):
    assert ready.tree_kind(producer, consumer) == kind


# ------------------------------------------------------- helper threads

@pytest.mark.parametrize("comms", [
    ("mock_radar_prod", "tt_task"),
    ("mock_radar_prod", "tt_task", "radar_tx")])
def test_producer_set_may_have_the_radar_tx_helper(comms):
    found = threads(*comms)

    assert r_place.thread_set_matches(found, r_place.PRODUCER_THREADS,
                                      r_place.PRODUCER_OPTIONAL)


def test_producer_set_refuses_a_second_helper_or_a_stranger():
    two = threads("mock_radar_prod", "tt_task", "radar_tx", "radar_tx")
    other = threads("mock_radar_prod", "tt_task", "vsomeip")

    for found in (two, other):
        assert not r_place.thread_set_matches(
            found, r_place.PRODUCER_THREADS, r_place.PRODUCER_OPTIONAL)


def test_producer_helper_gets_its_own_unregistered_role():
    found = threads("mock_radar_prod", "tt_task", "radar_tx")

    roles = r_place.producer_roles(40, found)

    assert roles == {"producer_main": 40, "tt_task": 41, "producer_tx": 42}


def test_consumer_helper_gets_its_own_unregistered_role():
    found = threads("fcw_consumer", "fcw_log", "cbs_task", "fcw_consumer")

    roles = r_place.consumer_roles(40, found)

    assert roles == {"consumer_main": 40, "consumer_rx": 43,
                     "cbs_task": 42, "consumer_log": 41}


def test_old_consumer_without_helper_keeps_its_three_roles():
    found = threads("fcw_consumer", "cbs_task", "fcw_consumer")

    roles = r_place.consumer_roles(40, found)

    assert roles == {"consumer_main": 40, "consumer_rx": 42, "cbs_task": 41}


def test_helper_roles_are_placed_like_the_other_unregistered_threads():
    device = r_config.DEFAULT_CONFIG.devices["a"]
    layout = r_config.LAYOUTS["L-C"]

    for role in ("producer_tx", "consumer_log"):
        assert r_place.expected_allowed(device, layout, "B-smoke", "S2",
                                        role, False) == \
            r_place.expected_allowed(device, layout, "B-smoke", "S2",
                                     "producer_main", False)


# ------------------------------------------------- timpani-o fault line

@pytest.mark.parametrize("line", [OLD_FAULT, NEW_FAULT])
def test_o_log_stats_counts_the_fault_line_of_both_trees(line):
    facts = olog.collect([line])

    assert count_of(facts, "o_faults_received_type_2") == 1
    assert facts.malformed == 0


@pytest.mark.parametrize("line", [OLD_FAULT, NEW_FAULT])
def test_evt_log_parse_reads_the_fault_line_of_both_trees(line):
    assert lp.o_fault(line) == lp.OFault("cbs_task", 2, 1, 0, 2)


# ------------------------------------------------ timpani-o reject line

def test_new_reject_line_is_counted_with_its_reason_code():
    facts = olog.collect([NEW_REJECT])

    assert count_of(facts, "o_workloads_rejected") == 1
    assert count_of(facts, "o_reject_util_exceeded") == 1
    assert facts.malformed == 0


def test_old_reject_line_is_still_counted_without_a_code():
    facts = olog.collect([OLD_REJECT])

    assert count_of(facts, "o_workloads_rejected") == 1
    assert sum(count_of(facts, key) for key in olog.REJECT_KEYS) == 0


@pytest.mark.parametrize("code, key", [
    ("PARAM_INVALID", "o_reject_param_invalid"),
    ("UTIL_EXCEEDED", "o_reject_util_exceeded"),
    ("NO_CPU", "o_reject_no_cpu"),
    ("NON_HARMONIC", "o_reject_non_harmonic"),
    ("SOMETHING_NEW", "o_reject_other")])
def test_every_reason_code_has_its_count(code, key):
    line = NEW_REJECT.replace("UTIL_EXCEEDED", code)

    assert count_of(olog.collect([line]), key) == 1


def test_report_lists_the_reason_counts():
    text = olog.format_report("o.log", olog.collect([NEW_REJECT]))

    assert "o_workloads_rejected=1\n" in text
    for key in olog.REJECT_KEYS:
        assert f"\n{key}=" in text
