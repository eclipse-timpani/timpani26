<!--
SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
SPDX-License-Identifier: MIT
-->

# STATUS-008: Event-Driven Workload Support — P1 Implementation and Verification Status

**Date:** 2026-12-14 (Last Updated: 2026-12-25)
**Status:** Living record, v1.3
**Author:** Human + AI
**Parent documents:** [REQ-008](REQ-008-event-driven-workload-support.md), [SRS-008](SRS-008-event-driven-workload-support.md), [DDR-008](DDR-008-event-driven-workload-support.md)

> This file records state, not scope. The scope of each item (its phase) is set by [REQ-008](REQ-008-event-driven-workload-support.md) section 0.1 and [DDR-008](DDR-008-event-driven-workload-support.md) decision D-26.
> Baseline: develop_1.0 at `35e7e6e`. All 008 pull requests are merged (PR #87, PR #104, PR #105). No target run used `35e7e6e` itself. The tree `6d81e41` of run T-5 has the same timpani-n and timpani-o source as develop_1.0, but not the changes of PR #89 to `libtimpani_evt` and `libttsched` (section 4); these changes have not run on a target.
> Method: code reading and the target runs reported on [Issue #53](https://github.com/eclipse-timpani/timpani26/issues/53). A row is not a test result unless its Target column names a run.
> This file is updated by each pull request that changes a row.

---

## Summary

- Phases in SRS-008: P1 57, `P1*` 34, P2 27, withdrawn 4 (122 IDs).
- State of the 122 IDs: Merged 69, Partly 27, Not built 14, Not checked 6, PR #122 1, PR #125 1, n/a (withdrawn) 4. The Note of each Partly row says what is missing.
- Open P1 gaps (detail in section 4): there is no CPU affinity check (FR-N-033; built in PR #122, open); the previous Event object is not closed when TIMPANI-N starts (FR-N-029, AC-008-15); a lone CBS task over budget is throttled at most once per wake-up (#84, AC-008-03); there is no NODE_UNKNOWN reject reason (FR-O-004; built in PR #125, open); a CPU whose minimum gap is too short is only warned about (FR-O-014). The admission formula, the fault time in the report to Pullpiri (DDR-008 D-29), the Job record, the `DETECTED_LATE` and `LATE_COMPLETION` flags and the trace records are P2 (SRS-008 section 1.6; REQ-008 section 5.1 for the Job record and `LATE_COMPLETION`), so they are not listed as P1 gaps. Section 4 also has one open point on the PR #89 change of `libtimpani_evt`.
- Known issues: #84 (a lone CBS task over budget is throttled at most once per wake-up), #86 (TT runnable count leak), #88 (TT job stalled behind a CBS task, seen in T-2).

---

## 1. Legend

| Column | Values |
|:--|:--|
| Phase | P1; `P1*` (basic part in P1, rest in P2; the cut is in SRS-008 section 1.6); P2; withdrawn. |
| State | Merged (in develop_1.0, by PR #87, PR #104 or PR #105); PR #122, PR #125 (only in that open pull request); Partly (the Note says what is missing); Not built; Not checked (not verified in this review); n/a (withdrawn). For a `P1*` row the State is about its P1 part. |
| Where | Files relative to the repository root, without line numbers. |
| Target | The run that shows the row on a target (see the runs below). "-" means no run shows it. |

Target runs (reported on Issue #53, three devices: x86 RT, Raspberry Pi 5 with Ubuntu, Raspberry Pi 5 with Pi OS):

| Run | What it covers | Verdict |
|:--|:--|:--|
| T-1 | Event core on source `1678138`: normal case, deadline miss, MIT burst, queue full, stop; 12 of 12 unit-test programs pass. | [7507603965](https://github.com/eclipse-timpani/timpani26/issues/53#issuecomment-7507603965) (earlier verdict 7505747691) |
| T-2 | Three-round P1 run verification on the #87 head `581bb2e`; 81 runs. Found the TT stall behind a CBS task (issue #88). | [7540824664](https://github.com/eclipse-timpani/timpani26/issues/53#issuecomment-7540824664) |
| T-3 | First run of the follow-up tree `e15c350`: five wrong L2 inputs rejected with a reason, stored workload kept, late binding 0.21 to 0.33 s after the last start, fault lines name task and node time. | [7686896750](https://github.com/eclipse-timpani/timpani26/issues/53#issuecomment-7686896750) |
| T-4 | Re-run: an event-driven task alone (no TT) is placed, registered and run on its table CPU; RT threads of the FCW sample make no write, send or socket call. | [7690852393](https://github.com/eclipse-timpani/timpani26/issues/53#issuecomment-7690852393) |
| T-5 | Confirmation run on `6d81e41`: 18 of 18 unit-test programs; FCW normal case and overrun case; BUDGET_EXCEED delivered to TIMPANI-O; one DMISS report per device. | [7696042560](https://github.com/eclipse-timpani/timpani26/issues/53#issuecomment-7696042560) |

Not shown on any target: the per-workload DMISS gate refusing a second report; NO_CPU and NON_HARMONIC rejects; any quantitative result (latency, jitter, overrun or histogram bounds).

---

## 2. Requirements (SRS-008)

### 2.1 Common (FR-G)

| ID | Phase | State | Where (code, tests) | Target | Note |
|:--|:--|:--|:--|:--|:--|
| FR-G-001 | P1 | Merged | timpani-o/src, timpani-o/proto, timpani-n/src | - | Grep review only: no middleware identifiers found. |
| FR-G-002 | P1 | Merged | sample-apps/CMakeLists.txt, timpani-n/src/evt_shm_owner.h, timpani-n/tests/test_evt_runtime.cpp | T-1 | No `ttsched_evt` identifier in the merged trees. |
| FR-G-003 | P1 | Merged | timpani-n/src/bpf/timpani.bpf.c, timpani-n/src/evt_fault_poller.cpp | - | No run of an L2 task without Events is shown on a device. |

### 2.2 TIMPANI-O (FR-O)

| ID | Phase | State | Where (code, tests) | Target | Note |
|:--|:--|:--|:--|:--|:--|
| FR-O-001 | P1 | Merged | timpani-o/proto/schedinfo.proto, timpani-o/src/schedinfo_service.cpp | T-3 | TaskInfo has no MIT field; the task period is the MIT (DDR-008 D-29). A dedicated MIT field is P2. |
| FR-O-002 | P2 | Not built | - | - | All tasks share one temporal level. |
| FR-O-003 | P1 | Merged | timpani-o/src/schedinfo_service.cpp, timpani-o/tests/test_schedinfo_service.cpp | T-3 | L2 parameter checks (name length, period as MIT, runtime, deadline, `max_dmiss`, name unique in the request and on the node) are built (PR #104). |
| FR-O-004 | P1* | PR #125 | timpani-o/src/global_scheduler.h, timpani-o/src/schedinfo_service.cpp | T-3 | Each reject writes one log line with a reason code (PARAM_INVALID, UTIL_EXCEEDED, NO_CPU, NON_HARMONIC); T-3 shows five wrong inputs rejected with a reason. In develop_1.0 there is no NODE_UNKNOWN and a node that is not in the node config gets default CPUs; PR #125 rejects such a node with NODE_UNKNOWN and a node key without CPUs with NO_CPU. The code in the response and DEADLINE_INFEASIBLE are P2. |
| FR-O-005 | P1 | Merged | timpani-o/src/schedinfo_service.cpp | T-3 | A rejected request puts the stored workload back, and the tables are replaced only on success (PR #104); T-3 shows the stored workload kept after a rejected request. Open PR #125: a removal whose regeneration fails also keeps the stored workload. |
| FR-O-010 | P1 | Merged | timpani-o/src/schedinfo_service.cpp, timpani-o/src/global_scheduler.cpp | T-4, T-5 | Runtime maps to the CBS budget; deadline defaults to the period. |
| FR-O-011 | P1 | Merged | timpani-o/src/global_scheduler.cpp, timpani-o/src/global_scheduler.h | - | Per-CPU utilisation check is in code; no target run names it. |
| FR-O-012 | P2 | Not built | - | - | No window-maximum or B_tt function. |
| FR-O-013 | P1* | Merged | timpani-o/src/schedinfo_service.cpp | T-3 | The D <= MIT check is built (PR #104). The admission formula and DEADLINE_INFEASIBLE (P2) are not built. |
| FR-O-014 | P1 | Partly | timpani-o/src/global_scheduler.cpp, timpani-o/src/global_scheduler.h | - | Worst-fit placement with a per-CPU check and the limit of 16 L2 tasks per CPU (PR #104). Not built: a CPU whose minimum gap is shorter than `CBS_MIN_EXEC_US` is only warned about, not excluded. A reject after placement was tried and dropped: it can make the removal of a TT workload fail (section 4, open points). |
| FR-O-015 | P1 | Partly | timpani-o/src/global_scheduler.cpp, timpani-o/src/phase0_runtime.cpp | - | Hyperperiod is taken from TT periods only; the table value was not read on a target. |
| FR-O-016 | P1* | Merged | timpani-o/src/global_scheduler.cpp, timpani-o/proto/node_control.proto | - | L2 entries are published in `CbsConfig` with budget, period, deadline and `current_limit`. The separate EVENT_DRIVEN layer and the MIT and CPU fields (P2) are not built; every layer is TIME_TRIGGERED. The table values were not read on a target. |
| FR-O-017 | P2 | Not built | - | - | Whether an L2-only change starts a new generation is not traced. |
| FR-O-018 | P2 | Not built | - | - | Publish step for L2 changes was not traced. |
| FR-O-020 | P1 | Merged | timpani-o/src/fault_type_map.h, timpani-o/src/orchestrator_service.cpp | T-1, T-5 | Explicit fault type map; UNKNOWN is the default. |
| FR-O-021 | P2 | Merged | timpani-o/src/fault_client.cpp, timpani-o/src/fault_client.h | - | Retry queue of 1024 entries; non-blocking reception is not checked. |
| FR-O-022 | P1 | Merged | timpani-o/src/global_scheduler.cpp | T-4 | CBS placement uses the CPUs of the node config; TT is not needed. |

### 2.3 TIMPANI-N (FR-N)

| ID | Phase | State | Where (code, tests) | Target | Note |
|:--|:--|:--|:--|:--|:--|
| FR-N-001 | P2 | Not checked | - | - | Incremental diff logic not located. |
| FR-N-002 | P1 | Merged | timpani-n/src/bpf_loader.cpp, timpani-n/tests/test_evt_runtime.cpp | T-4 | Event-driven task is placed and run on its table CPU. |
| FR-N-003 | P1 | Merged | timpani-n/src/late_binding.h, timpani-n/src/main.cpp, timpani-n/src/evt_shm_owner.h, timpani-n/tests/test_late_binding.cpp | T-3 | Names not found at table apply are kept; the 1 s main loop looks for them (threads included) and applies the stored table again, which takes a new `bind_gen` (PR #104). |
| FR-N-004 | P2 | Partly | timpani-n/src/evt_shm_owner.h | - | Generation is instance and bind counter; no check for a thread that disappears. |
| FR-N-005 | P1* | Partly | timpani-n/src/evt_runtime.cpp, timpani-n/src/main.cpp | T-1 | Stop deactivates the source (T-1); clearing of CBS state on removal is not traced. |
| FR-N-006 | P2 | Not checked | - | - | Not checked in the timer master or table apply path. |
| FR-N-025 | P2 | Not checked | - | - | Not checked. |
| FR-N-007 | P1 | Merged | timpani-n/src/task_registry.h, timpani-n/test/test_task_registry.cpp | - | Task identity from /proc comm and TID; unit tests only. |
| FR-N-029 | P1* | Partly | timpani-n/src/evt_shm_owner.cpp, sample-apps/src/timpani_evt_shm_proto.h | T-1 | Activation, closing on removal and STOP, and the generation check are built. Not built (P1): the start-up handling of the previous object; at daemon start the old `/timpani_evt` object is unlinked without invalidation, closing sweep or wake-up (HLD-008 and LLD-008, differences tables). DETECTED_LATE (P2) is not built. |
| FR-N-033 | P1 | PR #122 | timpani-n/src/l2_cpu_check.h (PR #122), timpani-n/src/main.cpp | - | No CPU affinity check in develop_1.0. PR #122 checks the allowed CPU set before an L2 task is bound and writes one error line per task and cause; host tests only, not run on Linux. |
| FR-N-010 | P1 | Merged | timpani-n/src/replenisher.h, timpani-n/src/replenish_kicker.cpp | - | Replenisher runs at SCHED_FIFO priority 98; no target run names it. |
| FR-N-011 | P1 | Partly | timpani-n/src/replenisher.h, timpani-n/src/timer_master.cpp | - | Priority 98 for the replenisher and 99 for the timer master; the no-heap and no-I/O rule is not checked. |
| FR-N-027 | P1* | Merged | timpani-n/src/deadline_monitor.h, timpani-n/src/deadline_monitor.cpp | T-1, T-5 | The scan thread detects misses and counts each once; the miss record path (P2) is not checked. |
| FR-N-028 | P1 | Partly | sample-apps/src/timpani_evt_shm_proto.h, timpani-n/src/deadline_monitor.cpp | T-1 | The compare-and-swap for MISSED and the worker-end path are in `timpani_evt_shm_proto.h`; the four-way check is not traced, and LATE_COMPLETION (P2) is not built. |
| FR-N-012 | P1* | Merged | timpani-n/src/evt_fault_poller.cpp, timpani-n/src/dmiss_report_gate.h, timpani-n/tests/test_dmiss_report_gate.cpp | T-1, T-5 | The TT path and the L2 path share one per-workload gate (PR #104). One DMISS report per device in T-5; the refusal of a second report is not shown on a target. Open PR #121: a held-back TT miss gets a log line, and a DMISS report that could not be sent gives its claim back. The flags are P2. |
| FR-N-013 | P1 | Merged | timpani-n/src/bpf/timpani.bpf.c, timpani-n/test/test_fault_monitor.cpp | T-5 | BUDGET_EXCEED is emitted once per throttle episode; delivery is shown (T-5). |
| FR-N-014 | P1 | Merged | timpani-n/src/evt_fault_poller.cpp, sample-apps/src/timpani_evt_shm.h | T-1 | MIT violations are counted per window and reported. |
| FR-N-031 | P1* | Merged | timpani-n/src/evt_fault_poller.cpp, timpani-n/src/evt_fault_poller.h | T-1, T-3, T-5 | The count path and the current-registration rule are built. The detail path, its drop count and the flags (P2) are not built. Fault identity is FR-N-015. |
| FR-N-032 | P1 | Partly | timpani-n/src/main.cpp | T-4 | Replenisher and Event runtime start independently of the table; full independence not traced. |
| FR-N-015 | P1 | Merged | timpani-n/src/main.cpp, timpani-n/src/fault_identity.h, timpani-n/src/grpc/node_client.cpp, timpani-n/tests/test_fault_identity.cpp | T-3 | Task, node and time are set when TIMPANI-N sends a fault (PR #104). The time is in the report from TIMPANI-N to TIMPANI-O only; the report to Pullpiri has no time field (DDR-008 D-29). |
| FR-N-020 | P1* | Merged | sample-apps/src/timpani_evt_shm.h | T-1, T-5 | Per-source DMISS and MIT violation counters are in the slot; BUDGET_EXCEED is reported with a count. Budget use per execution interval (P2) is not built. |
| FR-N-021 | P2 | Partly | sample-apps/src/timpani_evt_shm.h | - | Only the worst response time value exists; no histogram. |
| FR-N-022 | P2 | Not built | - | - | No trace channel. |
| FR-N-023 | P2 | Not checked | - | - | NodeStatus exists in timpani-o; L2 summary content not checked. |
| FR-N-024 | P2 | Partly | timpani-n/src/timer_master.cpp | - | Jitter statistics go to stdout; no trace output. |
| FR-N-026 | P1* | Merged | sample-apps/src/timpani_evt_shm.h | T-1 | Cumulative counters are kept; the periodic snapshot on a trace channel (P2) is not built. |
| FR-N-030 | P1* | Merged | sample-apps/src/timpani_evt_shm.h, timpani-n/src/evt_shm_owner.h | T-1 | Counters and reference values are kept. The reader-side clamp of `pending` (FR-N-030(d)) is not found; it is P2 (SRS-008 section 1.6). |

### 2.4 BPF scheduler (FR-B)

| ID | Phase | State | Where (code, tests) | Target | Note |
|:--|:--|:--|:--|:--|:--|
| FR-B-001 | P1 | Merged | timpani-n/src/bpf/job_fsm.h, timpani-n/src/bpf/maps.h | - | Job waiting and active states; unit tests only. |
| FR-B-002 | P1 | Merged | timpani-n/src/bpf/job_fsm.h, timpani-n/src/bpf/timpani.bpf.c | - | Unit tests only. |
| FR-B-003 | P1* | Merged | timpani-n/src/bpf/timpani.bpf.c, timpani-n/src/bpf/job_fsm.h | - | Sleep closes the interval (unit tests only); the t_sleep record (P2) is not built. |
| FR-B-004 | P1 | Merged | timpani-n/src/bpf/timpani.bpf.c, timpani-n/src/bpf/job_fsm.h | - | Interval boundaries come from scheduler events only; unit tests only. |
| FR-B-005 | P1 | Merged | timpani-n/src/bpf/job_fsm.h, timpani-n/src/bpf/timpani.bpf.c | - | Unit tests only. |
| FR-B-006 | withdrawn | n/a | - | - | Withdrawn; the MIT fault type is retired and never emitted. |
| FR-B-024 | P1* | Merged | timpani-n/src/bpf/timpani.bpf.c | - | BPF makes no DMISS or MIT decision (FAULT_DMISS is TT only); the interval trace record (P2) is not built. |
| FR-B-010 | P1 | Partly | timpani-n/src/bpf/timpani.bpf.c, timpani-n/src/bpf/l2_queue.h | T-4 | Per-CPU queues are used; a task goes to the global queue when no server exists, its CPU is not isolated, or it cannot move there. |
| FR-B-011 | P1 | Merged | timpani-n/src/bpf/timpani.bpf.c | - | A TT task on the CPU blocks CBS dispatch. The TT stall behind a CBS task seen in T-2 is issue #88 and is not attributed to this gate. |
| FR-B-012 | P1* | Merged | timpani-n/src/bpf/job_fsm.h | - | Charge uses nanosecond carry (unit tests); the overrun bound is not measured. |
| FR-B-013 | P1 | Partly | timpani-n/src/bpf/job_fsm.h, timpani-n/src/bpf/timpani.bpf.c | T-5 | Throttle on exhaustion is built; a lone CBS task is throttled at most once per wake-up (issue #84; option `TIMPANI_SCX_ENQ_LAST` is OFF by default). |
| FR-B-014 | P1* | Merged | timpani-n/src/bpf/job_fsm.h, timpani-n/src/bpf/maps.h | - | Replenishment rules are built with `CBS_ACT_TOL_US` 50; the consumption bound is not measured. |
| FR-B-015 | P1 | Merged | timpani-n/src/bpf/timpani.bpf.c, timpani-n/src/replenish_kicker.cpp | - | Throttled server is promoted at window end; unit tests only. |
| FR-B-016 | P1* | Merged | timpani-n/src/bpf/timpani.bpf.c, timpani-n/src/bpf/job_fsm.h | - | Requeue appends the task (FIFO). Keeping the activation order across preemption and the EDF order (P2) are not built. |
| FR-B-017 | P1* | Merged | timpani-n/src/bpf/job_fsm.h | - | Early activation keeps the remaining budget and sets CARRYOVER; unit tests only. |
| FR-B-025 | P1 | Merged | timpani-n/src/bpf/timpani.bpf.c, timpani-n/tests/test_l2_queue.cpp | T-4 | Event-driven task alone (no TT) runs on its CPU. |
| FR-B-020 | withdrawn | n/a | - | - | Withdrawn; BPF does not emit DMISS. |
| FR-B-021 | withdrawn | n/a | - | - | Withdrawn; deadline detection is in user space. |
| FR-B-022 | P1 | Merged | timpani-n/src/bpf/maps.h, timpani-n/src/main.cpp | T-5 | Fault types 0 and 1 are used, 2 is retired, 3 and 4 are reserved; BUDGET_EXCEED delivered (T-5). |
| FR-B-023 | P1 | Partly | timpani-n/src/bpf/timpani.bpf.c | - | `fault_drop_count` is kept in BPF; no user-space reader found. |

### 2.5 Application library (FR-L)

| ID | Phase | State | Where (code, tests) | Target | Note |
|:--|:--|:--|:--|:--|:--|
| FR-L-001 | P1 | Merged | sample-apps/src/timpani_evt.h, sample-apps/src/libtimpani_evt.c | T-1, T-5 | `libtimpani_evt` is the L2 interface; no `ttsched_evt` symbol remains. PR #89 added a sixth public call (section 4). |
| FR-L-002 | P1 | Merged | sample-apps/src/libtimpani_evt.c, sample-apps/src/timpani_evt.h | T-1 | Post takes no lock; accepted equals received in T-1. |
| FR-L-003 | P1 | Partly | timpani-n/src/main.cpp | - | Names of all CBS entries are collected, not only the connected ones. |
| FR-L-004 | P1* | Partly | sample-apps/src/libtimpani_evt.c | - | No heap and no mutex on the post path; the wait and done paths were not checked. The cost per call (P2) is not measured. |
| FR-L-005 | P1 | Merged | sample-apps/src/libtimpani_evt.c, timpani-n/tests/test_evt_shm_owner.cpp | T-1 | Own object `/timpani_evt`; the worker calls `timpani_evt_init()` again after E_INACTIVE. Since PR #89, `timpani_evt_init()` also opens the 011 and 009 objects read-only (section 4). |
| FR-L-006 | P1 | Merged | examples/someip/radar_based_fcw/fcw_consumer.cpp, examples/someip/src/libtimpani_rt.cpp | T-4, T-5 | The FCW sample uses the Event API, and `libtimpani_rt` is a TT adapter (its L2 functions and its own SHM header are removed, PR #105). |
| FR-L-007 | P1 | Merged | sample-apps/src/timpani_evt_shm_proto.h, timpani-n/src/evt_fault_poller.cpp | T-1 | MIT violations are counted on arrival and reported. |
| FR-L-008 | P1 | Merged | sample-apps/src/timpani_evt.h, sample-apps/src/libtimpani_evt.c | T-1 | Post before registration returns inactive. |
| FR-L-009 | P1 | Merged | sample-apps/src/timpani_evt.h, sample-apps/src/libtimpani_evt.c | T-1 | Queue-full posts are rejected and counted. |
| FR-L-010 | P1 | Merged | sample-apps/src/timpani_evt.h, sample-apps/src/libtimpani_evt.c | T-1 | Normal case: accepted equals received. |
| FR-L-011 | P1 | Merged | sample-apps/src/timpani_evt_shm_proto.h, sample-apps/src/timpani_evt.h | T-1 | Deadline miss is counted once (compare-and-swap); one DMISS report. |
| FR-L-012 | P1 | Merged | sample-apps/src/timpani_evt_shm.h, timpani-n/src/evt_shm_owner.cpp | - | Generation is instance and bind counter; unit tests only. |

### 2.6 Interfaces (IF-PO, IF-ON, IF-L, IF-V)

| ID | Phase | State | Where (code, tests) | Target | Note |
|:--|:--|:--|:--|:--|:--|
| IF-PO-001 | P2 | Not built | - | - | No MIT field in TaskInfo. |
| IF-PO-002 | P2 | Not built | - | - | No time class field in TaskInfo. |
| IF-PO-003 | P2 | Not built | - | - | Response has a status only; reasons are in the log (T-3). |
| IF-PO-004 | P1 | Merged | timpani-o/proto/schedinfo.proto, timpani-o/proto/node_control.proto | T-1, T-5 | Fault type values are in both protos. |
| IF-PO-005 | P1* | Merged | timpani-o/proto/schedinfo.proto | T-3 | `count` is merged (field 7). The schedinfo FaultInfo has no `timestamp_ns` and no flags (P2, DDR-008 D-29), so the fault time does not reach Pullpiri in P1. |
| IF-PO-006 | P1 | Merged | timpani-o/proto/schedinfo.proto | - | Existing fields kept. |
| IF-ON-001 | P2 | Not built | - | - | All layers are TIME_TRIGGERED; EVENT_DRIVEN appears only in a Phase 0 test. |
| IF-ON-002 | P2 | Not built | - | - | CbsConfig has no MIT field; `period_us` is used as MIT. |
| IF-ON-003 | P1* | Merged | timpani-o/proto/node_control.proto, timpani-n/src/main.cpp | - | CbsConfig has no CPU field (P2); the CPU comes from the partition cpuset (DDR-008 D-29). |
| IF-ON-004 | P1* | Merged | timpani-o/proto/node_control.proto, timpani-n/src/fault_identity.h, timpani-n/tests/test_evt_fault_poller.cpp | T-1, T-3, T-5 | MIT_VIOLATION and `count` are merged; TIMPANI-N fills `timestamp_ns` (PR #104). Flags, `job_seq` and `job_gen` (P2) are not built. |
| IF-ON-005 | P2 | Not built | - | - | NodeStatus has four fields. |
| IF-ON-006 | P2 | Not built | - | - | Table version name is fixed to `table_v1`. |
| IF-L-001 | P1 | Merged | timpani-n/src/evt_shm_owner.cpp, sample-apps/src/timpani_evt_shm.h | - | 32 slots; a source is pinned by name to the first free slot. |
| IF-L-002 | P1 | Partly | sample-apps/src/timpani_evt_shm.h | - | Slot layout as in DDR-008 D-25, with no kind field; the case mapping of the unit tests is not checked. |
| IF-L-003 | P1 | Merged | sample-apps/src/timpani_evt.h | T-1 | Calls and return codes as in DDR-008 D-25; 12 of 12 unit-test programs pass (T-1). PR #89 added one call and a second case of E_STATE (section 4). |
| IF-L-004 | P1* | Merged | sample-apps/src/timpani_evt_shm.h | - | The Event record layout is built; the Job log of the worker (P2) is not built. |
| IF-V-001 | P2 | Not built | - | - | No Job record or execution-interval record. |
| IF-V-002 | P1* | Merged | sample-apps/src/timpani_evt_shm.h | - | Counters are kept in the shared object; there is no trace channel, so its run-time switch (P2) is not built. |
| IF-V-003 | P1 | Partly | sample-apps/src/libtimpani_evt.c | - | The library uses CLOCK_MONOTONIC; the BPF and TIMPANI-N time source is not checked. |
| IF-V-004 | P1* | Merged | sample-apps/src/timpani_evt_shm.h, timpani-n/src/evt_fault_poller.cpp | T-1, T-5 | Counters are kept in the slot, read and reported; the exported statistics record (P2) is not built. |

### 2.7 Timing and determinism (TMG)

| ID | Phase | State | Where (code, tests) | Target | Note |
|:--|:--|:--|:--|:--|:--|
| TMG-001 | P2 | Partly | timpani-n/src/bpf/timpani.bpf.c | - | Promotion path exists; no execution-interval histogram. |
| TMG-002 | P2 | Not built | - | - | No execution-interval records or B_tt comparison. |
| TMG-003 | P1* | Merged | timpani-n/src/replenisher.cpp, timpani-n/src/bpf/timpani.bpf.c | - | Promotion statistics are kept; the 100 us bound is not measured. |
| TMG-004 | P1* | Partly | timpani-n/src/fault_monitor.h, timpani-n/src/main.cpp | T-5 | One BUDGET_EXCEED per episode is delivered (T-5). The throttling has the lone-task gap of FR-B-013 (issue #84). The overrun bound (P2) is not measured. |
| TMG-005 | withdrawn | n/a | - | - | Withdrawn. |
| TMG-006 | P1* | Merged | timpani-n/src/fault_monitor.cpp, timpani-n/src/main.cpp | T-5 | Fault path to TIMPANI-O; latency not measured. |
| TMG-007 | P1* | Merged | timpani-n/src/late_binding.h, timpani-n/src/main.cpp | T-3 | A thread that starts after the table apply is bound (PR #104); T-3 measured 0.21 to 0.33 s after the last start. |
| TMG-008 | P2 | Partly | timpani-n/src/timer_master.cpp | - | TT jitter statistics are printed; no run with L2 is shown. |
| TMG-009 | P1* | Merged | sample-apps/src/timpani_evt_shm.h, timpani-n/tests/test_timpani_evt_shm.cpp | T-1 | Arrival counters and rejects are counted; the 100,000-post run is not shown. |
| TMG-010 | P2 | Partly | timpani-n/src/bpf/schedstat.bpf.c | - | Only a generic scheduler statistics probe exists; no L2 CPU residency check. |
| TMG-011 | P2 | Not checked | - | - | Not checked. |
| TMG-012 | P1 | Merged | timpani-n/src/fault_monitor.h, timpani-n/src/fault_monitor.cpp | T-5 | BUDGET_EXCEED once per episode; other faults are always reported. No runaway rate test. |
| TMG-013 | P1* | Partly | timpani-n/src/replenish_kicker.h, timpani-n/tests/test_replenish_kicker.cpp | - | Kick after removal is built; run-time add and remove is not shown on a target. Clearing of the CBS state on removal is FR-N-005 (not traced). |
| TMG-014 | P1* | Merged | timpani-n/src/deadline_monitor.h, timpani-n/src/deadline_monitor.cpp | T-1 | Scan period is 1 ms; the 2 ms bound is not measured. |
| TMG-015 | P1* | Merged | timpani-n/src/evt_fault_poller.h | T-1, T-5 | A DMISS report reaches TIMPANI-O. The 200 ms bound (P2) is not measured. The once-per-workload gate is FR-N-012. |
| TMG-016 | P1* | Merged | sample-apps/src/libtimpani_evt.c | - | Arrival time is taken at post; no quantitative run. |

### 2.8 Non-functional (NFR)

| ID | Phase | State | Where (code, tests) | Target | Note |
|:--|:--|:--|:--|:--|:--|
| NFR-001 | P1 | Partly | sample-apps/src/timpani_evt_shm.h, timpani-n/src/evt_shm_owner.h | - | 32 slots in `/timpani_evt`; the TT slot count and per-CPU limit are not checked. |
| NFR-002 | P1 | Partly | sample-apps/src/libtimpani_evt.c, timpani-n/src/deadline_monitor.cpp | T-4 | Library calls take no lock; the RT threads of the FCW sample make no write, send or socket call (T-4, PR #105). The rest of the RT critical path is not checked. |
| NFR-003 | P1* | Merged | sample-apps/src/libttsched.h | - | The 008 work does not change `libttsched`. PR #89 (DDR-009) added functions to it; that change was not reviewed for this row. The TT jitter difference is not measured. |
| NFR-004 | P2 | Partly | timpani-n/src/deadline_monitor.cpp | - | OS-specific sleep with a host fallback; separation not reviewed. |
| NFR-005 | P1 | Not checked | - | - | Not checked. |
| NFR-006 | P1 | Partly | timpani-n/tests/test_job_fsm.cpp, timpani-n/tests/test_deadline_monitor.cpp, timpani-o/tests/test_global_scheduler.cpp | T-1, T-5 | 12 of 12 (T-1) and 18 of 18 (T-5) unit-test programs pass. |
| NFR-007 | P1 | Partly | .github/workflows/run-timpani-o-ci.yml, scripts/cpp/test.sh | - | CI runs the timpani-o tests; no timpani-n C++ job is found. |

---

## 3. Acceptance criteria (REQ-008 section 5)

| ID | Phase | P1 part shown | By |
|:--|:--|:--|:--|
| AC-008-01 | P1* | Yes for the P1 part, on the Event states and the slot counters (evttask): each accepted Event ends once and the rejection counts match. The standard path is shown as a task alone. The Job record count and the 100,000-post run are P2. | T-1, T-4 |
| AC-008-02 | P2 | No. Time-isolation guarantee. | not shown |
| AC-008-03 | P1* | Partly: throttle and CARRYOVER are built; a lone CBS task is throttled at most once per wake-up (issue #84). | unit tests |
| AC-008-04 | P1* | Partly: one DMISS report per device in T-5; the refusal of a second report is not shown. | T-1, T-5 |
| AC-008-05 | P2 | No. Quantitative latency. | not shown |
| AC-008-06 | P1* | Per-CPU queues exist; no run check shows that a task stays on its assigned CPU. | not shown |
| AC-008-07 | P1* | Yes for the P1 part: the MIT count and the report are shown. MIT_RELATED (P2) is not built. | T-1 |
| AC-008-08 | P1* | Yes for the P1 part: T-3 shows rejects for D > MIT (PARAM_INVALID) and for the per-CPU utilization bound (UTIL_EXCEEDED), and the stored workload kept. T <= MIT holds by construction (DDR-008 D-29). The deadline condition (P2) is not built. | T-3 |
| AC-008-09 | P1* | Not shown: run-time add and remove without restart is not in T-1 to T-5. | not shown |
| AC-008-10 | P1* | Yes for the P1 part: a late worker is bound in T-3 (0.21 to 0.33 s after the last start). | T-3 |
| AC-008-11 | P1 | Yes: fault type mapping and once-per-episode BUDGET_EXCEED are in code; the mock Pullpiri log is not checked. | T-1, T-5 |
| AC-008-12 | P1 | Yes for TIMPANI-O, TIMPANI-N and BPF (grep review); libttsched not checked. | not shown (grep review only) |
| AC-008-13 | P1* | Not shown on a target; unit tests exist. The two Job records with $t_{begin}$ and $t_{end}$ are P2. | unit tests |
| AC-008-14 | P1* | Partly: the once-per-Job count is shown (T-1); the race between detection and completion and the late-collection case are not shown on a target (unit tests exist). DETECTED_LATE and LATE_COMPLETION (P2 flags) are not built. | T-1, unit tests |
| AC-008-15 | P1 | Unit tests exist; the injection run is not shown. The restart case depends on the start-up handling of FR-N-029, which is not built. | unit tests |
| AC-008-16 | P1* | Not shown. Part (c) rests on the deadline condition of CBS-004, which is P2 (DDR-008 D-26); the P1 admission checks only the per-CPU utilization bound, the parameter conditions and the limit of 16 L2 tasks per CPU. Isolation not measured. | not shown |
| AC-008-17 | P1* | Partly: an event-driven task alone without TT is placed, registered and run on its table CPU (T-4); the Event counters of that run (first Event accepted and ended) are not cited. The Job record of (a) and the bounds of (b) to (d) are P2. | T-4 |
| AC-008-18 | P2 | Not shown. | not shown |
| AC-008-19 | P1* | Not built in develop_1.0: no cpuset or affinity error path in the code. PR #122 (open) builds the check and the error line; not run on a target. | not shown |

---

## 4. Open in P1

The first list gives the P1 or `P1*` rows whose P1 part is not Merged. Two rows wait for an open pull request: FR-N-033 (PR #122) and FR-O-004 (PR #125).

### Not built or partly built in develop_1.0

- Lifecycle and detection: FR-N-005 and TMG-013 (CBS state clearing on removal not traced; run-time add and remove not shown on a target); FR-N-028 (the four-way MISSED check not traced end to end); FR-N-029 (the start-up handling of the previous Event object is not built: the old object is unlinked without invalidation, closing sweep or wake-up; this is the restart case of AC-008-15); FR-N-033 (CPU affinity check: PR #122, open); FR-N-032 (independence not traced).
- Counters: IF-V-003 (time source not checked).
- BPF scheduling: FR-B-010 (global queue fallback); FR-B-013 and TMG-004 (lone CBS task, issue #84); FR-B-023 (drop counter not read).
- Other: FR-L-004 (wait and done paths not checked); FR-O-015 (table value not read on a target); FR-N-011 (priority and no-heap rule); FR-L-003 (only connected names used is not traced); IF-L-002 (case mapping not checked); NFR-001, NFR-002, NFR-005 (not checked), NFR-006, NFR-007.
- Admission (TIMPANI-O): FR-O-004 (no NODE_UNKNOWN reject reason: PR #125, open); FR-O-014 (a CPU whose minimum gap is too short is only warned about, not excluded).

### Open points

- PR #89 (DDR-009 data validation, merged 2026-12-16) changed `libtimpani_evt`. `timpani_evt_init()` now also opens `/timpani_ttsched` and `/timpani_data` read-only, to check whether the same task is bound to the Phase 0 009 Data protocol. The new public function `timpani_evt_refresh_protocol_probe()` opens them again. `timpani_evt_wait()` returns E_STATE also when the task is bound to that protocol. This is wider than DDR-008 D-25 (five calls, object `/timpani_evt` only) and touches FR-L-001, FR-L-005 and IF-L-003. No target run covers this change. Open: Project Leader decision.
- Minimum gap (FR-O-014): SRS-008 lists the row as P1, while LLD-008 section 3.3 lists the gap reject as P2 (DDR-008 D-26, reason DEADLINE_INFEASIBLE). A reject after placement can refuse the removal of a TT workload, because the remaining slots can leave a gap below `CBS_MIN_EXEC_US`; then TIMPANI-O keeps the workload while the node stops it. The rule needs the candidate-exclusion form of FR-O-014. Open: Project Leader decision on the phase.

### Known issues

- #84: a lone CBS task over budget is throttled at most once per wake-up; `TIMPANI_SCX_ENQ_LAST` is OFF by default (FR-B-013, AC-008-03).
- #86: TT runnable count leak, found in review, not fixed (not tied to a row in section 2).
- #88: a TT job stalled behind a CBS task, seen in T-2; the cause is a write or send inside the job (DDR-008 D-28; FR-B-011).

---

## 5. Revision history

| Version | Date | Change |
|:--|:--|:--|
| v1 | 2026-12-14 | First version. State of each SRS-008 ID from code reading and the target runs T-1 to T-5; acceptance criteria state; open P1 items. |
| v1.1 | 2026-12-15 | Review of PR #106. The fault time reaches TIMPANI-O only (FR-N-015, IF-PO-005; DDR-008 D-29). The Job record is P2 (AC-008-01, AC-008-13, AC-008-14, AC-008-17). The start-up handling of the previous Event object is an open P1 item (FR-N-029, AC-008-15). States of `P1*` rows follow their P1 part (FR-O-013, FR-O-016, FR-N-030, FR-N-031, IF-PO-005, TMG-004, TMG-013, TMG-015). |
| v1.2 | 2026-12-17 | Baseline moved to develop_1.0 `35e7e6e` (PR #104 and PR #105 merged 2026-12-16). Rows judged again from the code: FR-O-003, FR-O-005, FR-O-013, FR-N-003, FR-N-012, FR-N-015, FR-L-006, IF-ON-004 and TMG-007 are Merged; FR-O-004 (NODE_UNKNOWN) and FR-O-014 (minimum gap) stay Partly. AC-008-04, AC-008-08, AC-008-10 and AC-008-16 updated. Open point on the PR #89 change of `libtimpani_evt` (section 4). |
| v1.3 | 2026-12-25 | Follow-up pull requests after the urgent merges. FR-N-033 and AC-008-19 point to PR #122 (allowed-CPU check); FR-O-004 points to PR #125 (NODE_UNKNOWN); FR-N-012 notes PR #121 (DMISS gate fixes). FR-O-014: the minimum-gap reject was tried and dropped, and its phase is an open point. Counts: Partly 27, Not built 14, two rows in open pull requests. |
