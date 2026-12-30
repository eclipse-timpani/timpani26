
<!--
* SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
* SPDX-License-Identifier: MIT
-->

# Run guide: event-driven samples (feature 008, P1)

How to run the two event-driven samples by hand on one Linux node, what you see, and how to
diagnose it: `evttask` (no SOME/IP) and the radar FCW sample (`mock_radar_producer`,
`fcw_consumer`). Each case has a case ID (EVT-...). The [case table](#6-case-table) defines the
IDs, the [signal table](#7-signal-table) lists the log lines and counters, and
[Diagnosis](#8-diagnosis) says where to look when a run differs.

- Event: one `timpani_evt_post()` call that is accepted. Job: one run of the event-driven task
  `cbs_task` for one Event.
- `cbs_task`: period T 18,000 us (also the MIT), runtime C 2,000 us, deadline D 5,000 us,
  `max_dmiss` 2. The time-triggered task `tt_task` of the FCW producer runs every 20 ms.
- The quoted lines are from target runs in December 2026 (x86, 6.12 RT), unless a source file is
  named. `<...>` marks a value that changes per run. `node1` stands for the node name.
- Source of the quoted runs (runs T-1 to T-5 of STATUS-008): the `evttask` fault cases EVT-DMISS,
  EVT-MIT and EVT-FULL were run on the Event core `1678138` (2026-12-08, three devices); the
  later trees up to `6d81e41` were run with the normal `evttask` cases only. `6d81e41` has the
  same TIMPANI-N and TIMPANI-O source as `develop_1.0` (`35e7e6e`), but not the PR #89 change of
  `libtimpani_evt`. `develop_1.0` itself has had no target run.
- PR #89 changed `libtimpani_evt`: `timpani_evt_init()` also maps the 009 and 011 objects
  read-only, and `timpani_evt_wait()` returns `TIMPANI_EVT_E_STATE` when the same task is bound
  to the Phase 0 009 Data protocol. This guide describes the merged behaviour; its state is in
  STATUS-008.

## 1. Prerequisites and build

- Linux with sched_ext (`/sys/kernel/sched_ext/state`) and BTF at `/sys/kernel/btf/vmlinux`.
  Run on: 6.12 RT (x86, Raspberry Pi 5) and 6.18 RT (Raspberry Pi 5).
- Isolated CPUs (`/sys/fs/cgroup/cpuset.cpus.isolated`); `available_cpus` in the node file lists
  only those. The application threads must be allowed to run on the CPU that TIMPANI-O assigns. In
  the target runs each application was put into the cgroup of the isolated CPUs and its affinity
  was set to them before it started.
- Clone with `git clone --recurse-submodules` (libbpf is a submodule) and install the build
  dependencies named in `timpani-n/README.md` (bpftool, clang, libelf, zlib, gRPC, protobuf) and
  in the TIMPANI-O README.
- TIMPANI-N runs as root. In the target runs every program was started as root. `<venv>` below is a Python environment with `scripts/requirements.txt`.

From the repository root. `TIMPANI_SCX_ENQ_LAST` is `OFF` by default; `ON` makes the BPF scheduler
throttle a CBS task that is alone on its CPU. `ON` is a test option (see the option text in
`timpani-n/CMakeLists.txt`). Each case names the build it uses.

```bash
cmake -S timpani-o -B build/o && cmake --build build/o -j"$(nproc)"
```

```bash
cmake -S timpani-n -B build/n-off -DTIMPANI_SCX_ENQ_LAST:BOOL=OFF && cmake --build build/n-off -j"$(nproc)"
```

```bash
cmake -S timpani-n -B build/n-on -DTIMPANI_SCX_ENQ_LAST:BOOL=ON && cmake --build build/n-on -j"$(nproc)"
```

```bash
cmake -S examples/someip -B build/ex && cmake --build build/ex -j"$(nproc)"
```

```bash
cmake -S sample-apps -B build/sa && cmake --build build/sa --target evttask -j"$(nproc)"
```

## 2. Configuration

Node file for TIMPANI-O. The key is the node name of TIMPANI-N (`-n`, default: host name):

```yaml
nodes:
  node1:
    available_cpus: [3, 2]     # one-CPU variant: [3]
```

Workload: `scripts/mock_pullpiri.yaml` (`fcw_producer_tt`/`tt_task`, `verify_wl_cbs`/`cbs_task`).
A task without `node_id` gets the host name of the machine that runs `mock_pullpiri.py`; add
`node_id: node1` when the node name differs.

```yaml
  - workload_id: verify_wl_cbs
    temporal_class: TEMPORAL_SPORADIC
    tasks:
      - name: cbs_task          # = thread name of the worker
        priority: 18
        policy: FIFO
        cpu_affinity: 0x1
        period: 18000           # also the MIT in P1
        runtime: 2000
        deadline: 5000
        release_time: 0
        max_dmiss: 2
        node_id: node1
```

## 3. Start order

Applications first (all cases except EVT-LATE-START):

| Step | Command (repository root unless `cd` is shown) | Check |
|:--|:--|:--|
| 1. TIMPANI-O | `build/o/timpani-o -c <node file>` | `OrchestratorServer listening on port 50060` |
| 2. Application | `cd build/sa && sudo env LD_LIBRARY_PATH=. ./evttask ...`, or `cd build/ex && sudo env LD_LIBRARY_PATH=. ./radar_based_fcw/fcw_consumer` and `sudo env LD_LIBRARY_PATH=. ./radar_based_fcw/mock_radar_producer` (as root: each locks its memory with `mlockall` at start; without `CAP_IPC_LOCK` or an unlimited memlock limit it ends at the lock or at its first thread) | All three: `memory locked: mlockall(MCL_CURRENT \| MCL_FUTURE)`. FCW consumer: `[fcw] Event source opened: cbs_task (libtimpani_evt)`; producer: `[radar] Using ttsched futex wakeup (/timpani_ttsched SHM)...`; `evttask` prints nothing else before it ends |
| 3. TIMPANI-N | `sudo build/n-on/timpani-n -n node1 127.0.0.1` | `[EvtShmOwner] shm /timpani_evt created, instance_id <n>`; TIMPANI-O: `[Orchestrator] Node connected: node1` |
| 4. Workload | `<venv>/bin/python3 -u scripts/mock_pullpiri.py --host 127.0.0.1 --port 50052 --config <workload file>` | `[mock_pullpiri] ✓ Success for 'verify_wl_cbs' (status=0)`; TIMPANI-O: `[Orchestrator] TableApplied from node1 table=table_v1 success=1` |

- After step 3: `/sys/kernel/sched_ext/state` is `enabled`, `/sys/kernel/sched_ext/root/ops` is `timpani`.
- After step 4, TIMPANI-N: `[main] Activated L2 Event source cbs_task` and
  `[main] Registered CBS task in BPF: cbs_task tid=<tid> cpu=<cpu> budget=2000us period=18000us hash=0x<hash>`.
- Faults: TIMPANI-O prints `Notifying Pullpiri - ...` when it sends a fault. The target runs had a
  receiver for the fault service of Pullpiri (`fault_sink.py` of the verification tools named in
  [section 6](#6-case-table); TIMPANI-O option `-f <host> -p <port>`, default port 50053).
  Without one each send fails (`NotifyFault failed: ...`, `Fault queued for retry. queue_size=<n>`)
  and is tried again before the next fault, so the same `Notifying Pullpiri` line repeats (source
  `fault_client.cpp`). Count reports then with the TIMPANI-N lines (`L2 fault:`,
  `Fault threshold exceeded!`) or the TIMPANI-O line `[Orchestrator] Fault from`, which is
  printed once per report.

### EVT-LATE-START: late start (late binding)

Order 1, 3, 4, then 2. TIMPANI-N applies the table with the tasks missing and scans for them once
per second:

```text
[main] CBS task not found in /proc: cbs_task
[main] Task not found in /proc: tt_task
[main] Table applied with unresolved task(s): cbs_task,tt_task
[main] Late binding: found cbs_task,tt_task; applying the stored table again
[main] Late binding done: unresolved=-
```

Expected: one `TableApplied ... success=1` line in TIMPANI-O (no second one), `Late binding done:
unresolved=-` within a few seconds of the last application start (measured 0.2 to 0.4 s), no
`Late binding apply error` line.

**Stop.** `SIGINT` to `evttask` first (it prints its summary line). About a second later (TIMPANI-N
then has logged the last counts) `SIGINT` to TIMPANI-N; wait
until `/sys/kernel/sched_ext/state` is `disabled`. Then `SIGINT` to the FCW applications and
`SIGTERM` to TIMPANI-O. Afterwards no `/dev/shm/timpani_*` file is left.

## 4. `evttask` (no SOME/IP)

Build `build/n-on`, two-CPU node file, both workloads (the target runs also started
`mock_radar_producer` for `tt_task`). Every case starts `./evttask --name cbs_task --drain-ms 5000`
(with the prefix of section 3, step 2) plus:

| Case | Extra options | What it does |
|:--|:--|:--|
| EVT-NORMAL | `--period-us 25000 --work-us 500` | one Event every 25 ms, 0.5 ms work |
| EVT-DMISS | EVT-NORMAL, plus `--slow-every 10 --slow-work-us 8000` | every 10th Job takes 8 ms CPU (> D 5 ms) |
| EVT-MIT | `--period-us 40000 --work-us 500 --burst 3 --burst-gap-us 1000` | 3 Events 1 ms apart (< MIT 18 ms) |
| EVT-FULL | `--period-us 40000 --work-us 10000 --burst 12 --burst-gap-us 0` | 12 Events at once; the queue holds 8 |

`evttask` ends on `SIGINT` with one summary line.

### EVT-NORMAL (evttask)

Posts before the table is applied count as `rejected_inactive`:

```text
EVTTASK name=cbs_task posted=1766 accepted=1714 rejected_inactive=52 rejected_full=0 rejected_inval=0 received=1714 done=1714 done_inactive=0 late=0 order_errors=0 pending=0 unfinished=0 unexpected=0 poster_skipped=0 result=PASS
```

Expected: `result=PASS` (each accepted Event became one Job, in order; exit code 0), `late=0`, no
`L2 fault:` line in TIMPANI-N, no `[Orchestrator] Fault from` line in TIMPANI-O.

### EVT-DMISS: deadline miss

TIMPANI-N counts each late Job and reports once, when the count exceeds `max_dmiss`:

```text
[EvtFaultPoller] L2 dmiss: task=cbs_task dmiss=2/2 within limit
[EvtFaultPoller] L2 dmiss: task=cbs_task dmiss=3/2 limit exceeded, reported
[main] L2 fault: DMISS task=cbs_task count=3. Forwarding fault to Timpani-O.
[EvtFaultPoller] L2 dmiss: task=cbs_task dmiss=<n>/2 already reported
```

TIMPANI-O: `[Orchestrator] DMISS limit reached: workload=verify_wl_cbs task=cbs_task dmiss_count=3 current_limit=2`
and `Notifying Pullpiri - Workload: verify_wl_cbs, Node: node1, Task: cbs_task, Fault Type: DMISS, Count: 3`.
Expected: exactly one DMISS report, `late=` above 0 (measured: 173 late of 1714 Jobs), `result=PASS`.
The 8 ms Jobs also exceed the budget, so a few BUDGET_EXCEED reports appear (measured: 4, 12 and 24 on the three devices).

### EVT-MIT: MIT violation

A post closer than the MIT is counted and still accepted. TIMPANI-N collects the violations in a
window of at least one period and reports each closed window (it checks every 100 ms). There is
no report-once rule for this fault.

```text
[main] L2 fault: MIT_VIOLATION task=cbs_task count=<n>. Forwarding fault to Timpani-O.
[Orchestrator] Fault from node1 task=cbs_task type=4 count=<n> dmiss_count=0 current_limit=0 node_time_ns=<ns>
Notifying Pullpiri - Workload: verify_wl_cbs, Node: node1, Task: cbs_task, Fault Type: MIT_VIOLATION, Count: <n>
```

Expected: the counts add up to two of every three accepted Events (measured: 431 reports with counts
2 to 6, sum 2148 for 3222 accepted Events), `rejected_full=0`, `late=0`, `result=PASS`.

### EVT-FULL: queue full

A post to a full queue returns `TIMPANI_EVT_E_FULL` and creates no Job. TIMPANI-N logs the
overflow and sends no fault report for it:

```text
[EvtFaultPoller] L2 queue overflow: task=cbs_task overflow +<d>, total <n>
```

Expected: `rejected_full=` above 0 and equal to the `total` of the last overflow line, `result=PASS`.
The 10 ms Jobs and the 0 ms gap also give one DMISS report, MIT_VIOLATION reports and BUDGET_EXCEED
reports.

### EVT-ALONE: event-driven task alone

The EVT-NORMAL options, but send only `verify_wl_cbs` and start no producer. TIMPANI-N:
`[main] Received table: table_v1 hyperperiod=0us partitions=1`. Expected as in EVT-NORMAL.

## 5. SOME/IP FCW sample on the Event API

`fcw_consumer` posts one Event per received frame; its worker `cbs_task` runs one Job per Event.
`examples/someip/README.md` describes the sample and the fault options `--burst-ms`,
`--wakeup-delay-ms` and `--tt-overrun-ms`.

### EVT-NORMAL (FCW)

`build/n-on`, two-CPU node file, both workloads, no options. Frame lines have no flags:

```text
[fcw] frame    30 | 14.50 m | ALERT | wait  0.01 ms | cpu  0.18 ms | resp   0.18 ms
```

Expected: no `L2 fault:` and no `Fault threshold exceeded!` line in TIMPANI-N, no
`[Orchestrator] Fault from` line in TIMPANI-O. Measured: every received frame processed (1032 of 1032) on three devices.

### EVT-OVERRUN: budget overrun

`build/n-off`, one-CPU node file (both tasks on one CPU; see [section 9](#9-known-limits-p1) for
a CBS task alone on its CPU), `./radar_based_fcw/fcw_consumer --overrun-ms 25` (25 ms CPU per Job):

```text
[fcw] Overrun: every event burns 25 ms CPU (budget 2 ms)
[fcw] frame    31 | 14.00 m | ALERT | wait  5.11 ms | cpu 25.00 ms | resp  30.30 ms | INJECTED | OVER_BUDGET | DEADLINE_MISS
```

TIMPANI-N (one `Fault threshold exceeded!` line per budget fault, the DMISS report once), then TIMPANI-O:

```text
[main] Fault threshold exceeded! Forwarding fault to Timpani-O. workload_hash=0x<hash> task_hash=0x<hash> dmiss_count=0
[EvtFaultPoller] L2 dmiss: task=cbs_task dmiss=6/2 limit exceeded, reported
[main] L2 fault: DMISS task=cbs_task count=6. Forwarding fault to Timpani-O.
[EvtFaultPoller] L2 dmiss: task=cbs_task dmiss=11/2 already reported
[EvtFaultPoller] L2 queue overflow: task=cbs_task overflow +1, total 88

[Orchestrator] Fault from node1 task=cbs_task type=2 count=1 dmiss_count=0 current_limit=0 node_time_ns=<ns>
Notifying Pullpiri - Workload: verify_wl_cbs, Node: node1, Task: cbs_task, Fault Type: BUDGET_EXCEED, Count: 1
[Orchestrator] DMISS limit reached: workload=verify_wl_cbs task=cbs_task dmiss_count=6 current_limit=2
Notifying Pullpiri - Workload: verify_wl_cbs, Node: node1, Task: cbs_task, Fault Type: DMISS, Count: 6
```

Expected: many BUDGET_EXCEED reports (1489 in about 70 s on x86), exactly one DMISS report, every
TIMPANI-O fault line names the task. Frames refused by the full queue are not processed; their
number equals the `total` of the last overflow line.

### EVT-REJECT: rejected workload

TIMPANI-O checks the event-driven task before it builds a table and logs one
line per reject; the sender gets status -1 (`[mock_pullpiri] ✗ Failed for 'verify_wl_cbs' (status=-1)`).
Send these changed copies of `verify_wl_cbs` with step 4 (TIMPANI-N is not needed):

| Input (rest as in section 2) | TIMPANI-O line |
|:--|:--|
| `deadline: 20000` (> period 18000) | `Workload rejected: reason=PARAM_INVALID workload=verify_wl_cbs node=node1 task=cbs_task detail=deadline must not exceed period (MIT)` |
| `runtime: 17000`, `deadline: 18000` (U = 0.94) | `Workload rejected: reason=UTIL_EXCEEDED workload=verify_wl_cbs node=node1 task=cbs_task detail=node 'node1': No CPU can accommodate CBS task 'cbs_task' (U_s=0.944444)` |
| `cbs_task` under another `workload_id` while `verify_wl_cbs` is stored | `Workload rejected: reason=PARAM_INVALID workload=<new id> node=node1 task=cbs_task detail=task name already used by workload 'verify_wl_cbs' on this node` |

Other PARAM_INVALID details of an event-driven task (`schedinfo_service.cpp`): `task name must be 1..15 bytes`, `period (MIT) must be > 0`,
`runtime must be > 0`, `deadline and max_dmiss must be >= 0`, `runtime must not exceed deadline`, `task name used twice`.
A rejected update keeps the stored workload.

### EVT-LATE-START (FCW)

EVT-NORMAL (FCW) with the start order of [EVT-LATE-START](#evt-late-start-late-start-late-binding).
Measured: every frame processed (1044 of 1044 on x86), no DMISS, no BUDGET_EXCEED.

## 6. Case table

This table defines the case IDs; other documents link here.

- Model scenario: a file of the explain mode, `timpani-n/tests/explain/scenarios/<name>.scn`, that
  shows the expected order of steps of a similar case ([section 8.3](#83-level-3-compare-with-the-model)).
  The explain mode is not yet in `develop_1.0` (PR #119).
- Automatic check: series and case of the target verification tools (`r_series.py`, `r_case.py`)
  and the checks of `r_summary*.py` that judge the case; the workloads and node files are in
  `r_data/`. These tools (`scripts/target-verify/`) are not yet in `develop_1.0` (PR #123). Their README
  gives the commands.
- IDs: the acceptance criteria of REQ-008 section 5 (P1 part in section 5.1) and the SRS-008
  requirements that the case shows.

| Case | Model scenario | Start | Expected signals | Automatic check | IDs |
|:--|:--|:--|:--|:--|:--|
| EVT-NORMAL: each accepted Event is one Job, no fault | `normal` | [evttask](#evt-normal-evttask), [FCW](#evt-normal-fcw) | `result=PASS`, `late=0`; no `L2 fault:`, no `Fault threshold exceeded!` | Series E `E-norm`: `check_evt_post_sum`, `check_evt_slot_posts`, `check_evt_slot_jobs`, `check_evt_delivery`, `check_evt_no_dmiss`, `check_evt_no_mit`, `check_evt_no_full`, `check_evt_no_budget`. Series B `B-norm-on`, `B-smoke`: `check_no_fault`, `check_no_throttle`, `check_frames` | AC-008-01; FR-L-009, FR-L-010, FR-L-011 |
| EVT-DMISS: deadline miss | `overrun_throttle` | [evttask](#evt-dmiss-deadline-miss) | `L2 dmiss: ... limit exceeded, reported` and `L2 fault: DMISS` once; TIMPANI-O `DMISS limit reached` once; `late=` above 0 | Series E `E-miss`: `check_evt_missed_min`, `check_evt_late_marked`, `check_evt_dmiss_once`, `check_evt_dmiss_count`, `check_evt_sink_reports` | AC-008-04, AC-008-11; FR-N-012, FR-N-027 |
| EVT-MIT: MIT violation | `mit_violation` | [evttask](#evt-mit-mit-violation) | `L2 fault: MIT_VIOLATION ... count=<n>` per closed window; TIMPANI-O `type=4` | Series E `E-burst`: `check_evt_mit_count`, `check_evt_mit_reported`, `check_evt_o_reports` | AC-008-07, AC-008-11; FR-L-007, FR-N-014 |
| EVT-FULL: queue full | - | [evttask](#evt-full-queue-full) | `rejected_full=` equal to `total` of the last `L2 queue overflow` line; no report for it | Series E `E-full`: `check_evt_slot_posts`, `check_evt_full_bound`, `check_evt_overflow_logged`, `check_evt_monitor_marked` | AC-008-15 (b); FR-L-009, FR-N-027 |
| EVT-OVERRUN: budget overrun, TT and CBS on one CPU | `tt_late_promote` | [FCW](#evt-overrun-budget-overrun) | `Fault threshold exceeded! ... dmiss_count=0` per throttle; TIMPANI-O `Fault Type: BUDGET_EXCEED`; one DMISS report; overflow lines | Series B `B-share`: `check_budget_exceeded`, `check_be_per_episode`, `check_promoted`, `check_fault_identity`. Series S (`B-share` 20 times): `check_no_stall` | AC-008-03, AC-008-11; FR-B-013, FR-N-013, FR-N-015 |
| EVT-ALONE: event-driven task alone, no TT task | `normal` (it has no TT task) | [evttask](#evt-alone-event-driven-task-alone) | `Received table: ... hyperperiod=0us`; then as EVT-NORMAL | Case `E-l2only` (one-CPU node file, run with `r_case.py`): the checks of `E-norm` and `check_cbs_cpu_is_table_cpu` | AC-008-17; FR-O-022, FR-B-025 |
| EVT-LATE-START: applications start after the table | - | [order](#evt-late-start-late-start-late-binding), [FCW](#evt-late-start-fcw) | `Table applied with unresolved task(s):`, `Late binding: found`, `Late binding done: unresolved=-`; one `TableApplied` | Cases `B-late`, `B-late-t`: `check_late_binding`, `check_late_table_applied` | AC-008-10; FR-N-003 |
| EVT-REJECT: invalid or too large workload | - | [FCW](#evt-reject-rejected-workload) | `Workload rejected: reason=<CODE> ...`; sender status -1 | `p_reject.py` (not a runner case): `result=` per input file and `kept` | AC-008-08; FR-O-003, FR-O-004, FR-O-005 |

## 7. Signal table

TIMPANI-N and TIMPANI-O write some lines to standard output and others (every `[EvtFaultPoller]`
and `[EvtRuntime]` line, most `[EvtShmOwner]` lines, several `[main]` lines, the
`[Orchestrator] Fault from` and `DMISS limit reached` lines) to standard error: keep both (`2>&1`). Step is
the step of the Event/Job model: post, accept, wait, start, deadline, done, throttle, replenish,
report.

**Slot counters of `/timpani_evt`** (`struct timpani_evt_cnt` in `sample-apps/src/timpani_evt_shm.h`,
raised by the rules of `timpani_evt_shm_proto.h`). One slot per task name. They only grow, over
the life of the object; TIMPANI-N makes a new object (new `instance_id`) at every start and
removes it at stop. The fault poller of TIMPANI-N reads `missed`, `mit_viol` and `overflow` every
100 ms. The reader is in [section 8.1](#81-level-1-count).

| Counter | Raised by | Meaning | Step |
|:--|:--|:--|:--|
| `arrivals` | `timpani_evt_post()` | a post to an active source with a valid payload and arrival time; a post to an inactive source is not counted | post |
| `mit_viol` | `timpani_evt_post()` | arrival closer than the MIT (`mit_us`, the period) to the previous one; the Event is still accepted; tolerance 0 | post |
| `accepted` | `timpani_evt_post()` | Event created (the call returned 0) | accept |
| `overflow` | `timpani_evt_post()` | rejected with `TIMPANI_EVT_E_FULL` (8 Events in the queue); also an arrival | post |
| `revoked` | `timpani_evt_post()` | source deactivated or bound again during the post: rolled back, `TIMPANI_EVT_E_INACTIVE`; also an arrival | post |
| `started` | `timpani_evt_wait()` | the worker took an Event: Job started | wait, start |
| `completed`, `discarded` | `timpani_evt_done()` | Job ended with `TIMPANI_EVT_COMPLETED` or `TIMPANI_EVT_DISCARDED` | done |
| `missed` | `timpani_evt_done()` (end after `t_arr + D`), DeadlineMonitor of TIMPANI-N (1 ms scan of queued and running Events), closing | Job judged late; at most once per Job | deadline |
| `cancelled`, `abandoned` | TIMPANI-N (deactivation, new binding), `timpani_evt_wait()` (Event of an older binding), `timpani_evt_post()` (`cancelled`: a rolled-back post that was already marked missed) | Event closed before its Job started, or while it ran | done |
| `resp_max_ns` | `timpani_evt_done()` | largest `t_end - t_arr` | done |

The slot also has `active` (1 = Events are accepted), `gen` (instance and bind generation),
`mit_us`, `deadline_us`, `head` and `tail`.

**Log lines.** "Repeats" says when a line comes again.

| Signal | Printed by | Meaning | Step | Repeats |
|:--|:--|:--|:--|:--|
| `[EvtShmOwner] shm /timpani_evt created, instance_id <n>` | `timpani-n/src/evt_shm_owner.cpp` | Event object made | accept | once per TIMPANI-N start |
| `[EvtRuntime] L2 Event object /timpani_evt not created (`, `L2 Event monitor or poller did not start` | `timpani-n/src/evt_runtime.cpp` | no Event object: every source stays inactive | accept | once at start |
| `[main] Activated L2 Event source <t>` | `timpani-n/src/main.cpp` | worker bound: Events are accepted from now | accept | per apply that binds or keeps the binding |
| `[EvtRuntime] L2 source <t> not activated`, `pin failed for L2 source`, `[EvtShmOwner] no free Event slot for` | `evt_runtime.cpp`, `evt_shm_owner.cpp` | source stays inactive | accept | per apply |
| `[main] Deactivated L2 Event source <t>` | `timpani-n/src/main.cpp` | source removed by a new table or a STOP | accept | per removal |
| `[main] CBS task not found in /proc: <t>`, `[main] Task not found in /proc: <t>` | `timpani-n/src/main.cpp` | no thread with that name when the table was applied | accept | per apply |
| `[main] Table applied with unresolved task(s): <names>` | `timpani-n/src/main.cpp` | late binding waits for these names | accept | per table from TIMPANI-O |
| `[main] Late binding: found <names>; applying the stored table again`, `[main] Late binding done: unresolved=<names or ->`, `[main] Late binding apply error:` | `timpani-n/src/main.cpp` | a missing name appeared; the table is applied again | accept | per scan (1 s) that finds a name |
| `[main] Registered CBS task in BPF: <t> tid=<tid> cpu=<cpu> budget=<C>us period=<T>us hash=0x<h>` | `timpani-n/src/main.cpp` | CBS server registered on its CPU | throttle, replenish | per apply |
| `[main] CBS cpu=<n> is not an isolated CPU, no window-end kick and no budget enforcement for: <t>` | `timpani-n/src/main.cpp` | the CPU of the task has no L2 queue (the `ON` build refuses the entry) | throttle | per apply |
| `[EvtFaultPoller] L2 dmiss: task=<t> dmiss=<n>/<limit> within limit` (or `limit exceeded, reported`, `already reported`; `(no limit configured)` when `max_dmiss` is 0) | `timpani-n/src/evt_fault_poller.cpp` | late Jobs of this binding | deadline, report | each 100 ms check in which `missed` grew; `reported` once per binding |
| `[EvtRuntime] L2 DMISS not reported: task=<t> count=<n>: workload <id> already reported a deadline miss` | `timpani-n/src/evt_runtime.cpp` | limit exceeded, but the workload has reported already (one DMISS report per workload, TT and CBS together) | report | once per binding |
| `[main] L2 fault: DMISS task=<t> count=<n>. Forwarding fault to Timpani-O.` | `timpani-n/src/main.cpp` | DMISS report sent | report | once per workload until a new table |
| `[main] L2 fault: MIT_VIOLATION task=<t> count=<n>. Forwarding fault to Timpani-O.` | `timpani-n/src/main.cpp` | violations of one closed window (at least one period) sent | report | per closed window |
| `[EvtFaultPoller] L2 queue overflow: task=<t> overflow +<d>, total <n>` | `timpani-n/src/evt_fault_poller.cpp` | posts rejected with `E_FULL`; not sent to TIMPANI-O | post | each 100 ms check in which `overflow` grew |
| `[main] Fault threshold exceeded! Forwarding fault to Timpani-O. workload_hash=0x<h> task_hash=0x<h> dmiss_count=<n>` | `timpani-n/src/main.cpp` | BPF fault sent: BUDGET_EXCEED (`dmiss_count=0`) or a TT deadline miss (`dmiss_count` above 0) | throttle, report | BUDGET_EXCEED per throttle; TT DMISS once per workload |
| `[FaultMonitor] Dmiss within limit: task_hash=0x<h> dmiss=<n>/<limit>`, `[FaultMonitor] Threshold exceeded:` | `timpani-n/src/fault_monitor.cpp` | deadline miss of a TT task (not an Event) | deadline | per TT miss within the limit; once when exceeded |
| `[main] Backup replenisher started: the kick program passed its probe.`, `[main] Running without backup replenishment.` | `timpani-n/src/main.cpp` | backup path for throttled servers on or off | replenish | once at start |
| `[main] Backup replenisher stats: running=<0/1> runs=<n> kicks=<n> failed=<n> slowed_down=<n> wake_late_max_us=<n> promotions=<n> refills=<n> late_avg_us=<n> late_max_us=<n> late_le_<x>us=<n> ...` | `main.cpp`, `replenish_report.cpp` | `promotions`: throttled servers put back in their queue; `refills`: budgets refilled; `late_*`: refill after the window end | throttle, replenish | at most every 10 s while it changes; at stop with ` final=1` |
| `[main] Backup replenisher: <n> time(s) since start a throttled CBS server was not promoted after`, `<n> kick run(s) failed since start` | `timpani-n/src/main.cpp` | the backup path could not promote or kick | replenish | when the count changes |
| `[Orchestrator] Fault from <node> task=<t> type=<n> count=<n> dmiss_count=<n> current_limit=<n> node_time_ns=<ns>` | `timpani-o/src/orchestrator_service.cpp` | fault received; type 1 DMISS, 2 BUDGET_EXCEED, 4 MIT_VIOLATION | report | once per report |
| `[Orchestrator] DMISS limit reached: workload=<w> task=<t> dmiss_count=<n> current_limit=<n>` | `timpani-o/src/orchestrator_service.cpp` | a DMISS report with a limit (event-driven tasks; a TT report carries no limit) | report | once per such report |
| `Notifying Pullpiri - Workload: <w>, Node: <n>, Task: <t>, Fault Type: <TYPE>, Count: <n>` | `timpani-o/src/fault_client.cpp` | send to Pullpiri | report | per send attempt, again on retry |
| `NotifyFault failed:`, `Fault queued for retry. queue_size=<n>`, `[Orchestrator] Fault queue full (` | `fault_client.cpp`, `orchestrator_service.cpp` | no receiver; retry queue; oldest fault dropped | report | per failed send |
| `Workload rejected: reason=<CODE> workload=<w> node=<n> task=<t> detail=<text>` | `timpani-o/src/schedinfo_service.cpp` | admission refused; the sender gets -1; stored workloads kept | before accept | once per rejected request |
| `[Orchestrator] TableApplied from <node> table=<id> success=<0/1>` | `timpani-o/src/orchestrator_service.cpp` | the node applied a table | accept | once per table (late binding sends none) |
| `EVTTASK name=<t> posted=<n> accepted=<n> ... late=<n> ... result=PASS` (or `FAIL`, `NONE`) | `sample-apps/src/evttask.c` | the app's own count of posts and Jobs | post to done | once at the end |
| `evttask: no Event was accepted (inactive=<n> full=<n> inval=<n>)` | `sample-apps/src/evttask.c` | every post rejected (`result=NONE`) | post | once at the end |
| `evttask: timpani_evt_wait failed (rc=<n>)`, `[fcw] timpani_evt_wait failed: <n>, worker stops` | `evttask.c`, `examples/someip/radar_based_fcw/fcw_consumer.cpp` | the worker stopped (for example `-4`, `TIMPANI_EVT_E_STATE`) | wait | once |
| `[fcw] frame ...` with ` OVER_BUDGET`, ` DEADLINE_MISS` | `fcw_consumer.cpp` | the app's own view of one Job (CPU time above 2 ms, response above 5 ms) | done | per processed frame |

Faults in short: a deadline miss of an Event is counted in the slot and reported by TIMPANI-N
once per workload; an MIT violation per closed window; a budget overrun is a BPF fault, reported
per throttle; a full queue and a post to an inactive source show only in the log and in the app.

## 8. Diagnosis

Three levels: count (did it happen, how often), trace (when, on which CPU), and compare with the
model (in which order the steps should come).

### 8.1 Level 1: count

Read the logs of section 7 and the slot counters. TIMPANI-N removes `/timpani_evt` at stop, so
read the slot while it runs (after the application has stopped posting, the counters stand
still). The reader `evt_slot.py` and the run summary `evt_stats.py` are in the verification tools
(`scripts/target-verify/`, not yet in `develop_1.0`, PR #123). From a checkout that has them:

```bash
cd scripts/target-verify
python3 -c 'import evt_slot, pathlib; print("\n".join(evt_slot.slot_lines(evt_slot.read_slot_file(pathlib.Path("/dev/shm/timpani_evt"), "cbs_task"))))' > evt_slot.txt
```

It writes `evt_shm=ok`, `evt_instance_id`, `evt_active`, `evt_gen`, `evt_mit_us`,
`evt_deadline_us`, `evt_head`, `evt_tail`, `evt_counter`, `evt_cnt_<counter>` and
`evt_resp_max_ns` (only `evt_shm=missing` when the object is gone). `evt_stats.py --task cbs_task
--app <app log> --n <TIMPANI-N log> --o <TIMPANI-O log> --sink <fault sink file> --slot evt_slot.txt`
puts the app line, the log lines and the slot into one key=value list. These relations hold in
every run (checks of `r_summary_e_jobs.py`): `arrivals = accepted + overflow + revoked`,
`started` = Events the worker took, `completed` = `done=` of `evttask`, `missed` >= `late=`.

### 8.2 Level 2: trace

**Tracing changes timing.** A run with strace, a kernel trace or gpdata is a trace run; make the
verdict on a separate run without them.

- **System calls of one thread.** `sudo strace -c -p <tid>` for some seconds, then `Ctrl-C`: the
  count of each call. `tid=` is in the registration lines, or use `ps -L -o tid,comm -p <pid>`. A
  real-time thread should only wait (`futex`) and read clocks; a `write`, `sendto` or `socket`
  call breaks DDR-008 D-28. `p_rt_syscalls.py` of the tools does this for `tt_task` and `cbs_task`.
- **Kernel scheduling events.** In tracefs (`/sys/kernel/tracing`) enable `sched/sched_switch`,
  `sched/sched_waking`, `sched/sched_wakeup` and `sched/sched_migrate_task`, or run
  `sudo trace-cmd record -e sched:sched_switch -e sched:sched_waking -e sched:sched_wakeup`
  during the run (stop it with `Ctrl-C`) and then `trace-cmd report`. This shows when each thread woke, ran and stopped, and on which CPU. The
  series S tools (`r_trace.py`) trace the TT CPU this way.
- **gpdata of TIMPANI-N.** Build TIMPANI-N with `-DCONFIG_TRACE_BPF_EVENT:BOOL=ON` (it needs
  `CONFIG_TRACE_BPF`, which is ON by default) and start it with `-g`. It prints
  `[main] gpdata path: <node>.gpdata` and writes the file in its start directory: for each run of
  a registered TT or CBS task the wake-up, start and stop time and the CPU (`schedstat.bpf.c`,
  from `sched_waking` and `sched_switch`). Without the option, `-g` only prints
  `[main] -g was requested but this binary was built without CONFIG_TRACE_BPF_EVENT=ON.`
  Convert with `python3 timpani-n/scripts/perfetto/perfetto.py -i <node>.gpdata -o <node>.json`
  and open the JSON in the Perfetto UI; `gpdata_stats.py` of the tools gives numbers.

### 8.3 Level 3: compare with the model

The explain mode (`timpani-n/tests/explain/README.md`, not yet in `develop_1.0`, PR #119) prints the
expected steps of a scenario, one line per step with the rule that decided it, and draws them.
From a checkout that has it (the build needs GoogleTest):

```bash
cmake -S timpani-n/tests -B build-tests && cmake --build build-tests
build-tests/explain/explain_runner timpani-n/tests/explain/scenarios/overrun_throttle.scn > steps.jsonl
python3 scripts/target-verify/explain_view.py --steps steps.jsonl --out explain.html
```

This is a model, not a measurement. The device writes no per-Job record (Job and trace records
are P2, DDR-008 D-26), so today the comparison is by hand: take the steps of the scenario of the
case (section 6) and check each against the counters (accept: `accepted`, start: `started`, done:
`completed`, deadline: `missed`), the report lines and, in a trace run, the times and CPUs. For
EVT-DMISS: in the model `overrun_throttle` the run ends when the budget is used up, the task is
throttled (BUDGET_EXCEED), the deadline passes while it is throttled, it is promoted at the
window end and the Job is done late. On the device look for `missed` growing, for
`Fault threshold exceeded! ... dmiss_count=0` lines, for `promotions` and `refills` in the
replenisher statistics, and in gpdata for the stop of `cbs_task` and its next start.

### 8.4 Symptoms

"Possible" marks a cause that no code path or target result proves for that symptom.

| Symptom | First look | Likely cause | Next step |
|:--|:--|:--|:--|
| No Event accepted (`no Event was accepted`, every post `rejected_inactive`) | TIMPANI-N: `shm /timpani_evt created`, `Activated L2 Event source <t>`; slot `evt_active` | No object: TIMPANI-N not running, or started with `--runtime-table-update-phase0` (the Event part does not start then). Source not bound: workload not sent or rejected; `CBS task not found in /proc` (thread name not equal to the task name, or set after `timpani_evt_init()`); `L2 source <t> not activated` | Start order of section 3; `ps -L -o tid,comm -p <pid>` |
| Events rejected after binding | `rejected_full`, `rejected_inactive`, `rejected_inval`; slot `overflow`, `revoked` | `E_FULL`: 8 Events wait (see queue overflow). `E_INACTIVE`: source deactivated (new table, STOP, TIMPANI-N stopping; `Deactivated L2 Event source`). `E_INVAL`: payload above 64 bytes, `t_arr_ns` in the future or before the previous arrival, bad handle | Fix the input, or the start and stop order |
| DMISS reported | `L2 dmiss:` lines, `missed`, `resp_max_ns`, `late=` or FCW `resp` | A Job ended after `t_arr + D`: work longer than D or than the budget (throttled while late); waiting behind a TT task on the same CPU (models `tt_preempts_job`, `tt_overrun_job_miss`); a post later than its arrival stamp (`--wakeup-delay-ms`); Events queued behind a long Job | Trace run (8.2): where did the time go |
| DMISS not reported though Jobs are late | text of the `L2 dmiss:` lines; `L2 DMISS not reported`; `L2 source not tracked` | Count not above `max_dmiss` yet (`within limit`); `max_dmiss: 0` (`no limit configured`, log only); one report per workload: another task of the workload, or its TT task, reported first; a binding that a new table keeps does not report again; the app posts into an old object after a TIMPANI-N restart (see below); reported, but no receiver at Pullpiri (`NotifyFault failed`) | Compare slot `missed` with `late=`; section 9 |
| MIT violations without an injected fault | `L2 fault: MIT_VIOLATION`, `mit_viol` | Two arrival stamps closer than the MIT; the tolerance is 0. The FCW sample has 2 ms margin (MIT 18 ms, frames 20 ms), so a frame stamped more than 2 ms early counts. Seen once in a late-start run on x86. Possible: a delay of the sender `radar_tx` or of the receive thread, which shared the TT CPU in that run | Trace run of `radar_tx` and the receive thread; a layout with these threads off the TT CPU (case `B-late-t`) |
| Queue overflow | `L2 queue overflow`, `rejected_full`, `accepted` against `started`; budget lines | The worker is slower than the arrivals: Jobs longer than the arrival spacing, the worker throttled (EVT-OVERRUN) or blocked in a call; bursts of more than 8 Events | Shorten the Job or keep the MIT; the overflow is never sent to TIMPANI-O |
| Budget overrun without report | build option (`TIMPANI_SCX_ENQ_LAST` in `CMakeCache.txt` of the build directory); `Registered CBS task ... cpu=`; a TT task on the same CPU?; `promotions=`, `refills=`; FCW `OVER_BUDGET` | `OFF` build: a CBS task alone on its CPU is neither throttled nor reported. `ON` build: such a task is throttled at most once per wake-up, so it can use more than its share (issue #84). `CBS cpu=<n> is not an isolated CPU`: no budget enforcement | Known limit (section 9); the `ON` build for a lone-task check (case `B-lone-on`) |
| Workload rejected | TIMPANI-O `Workload rejected: reason=` | `PARAM_INVALID` (checks of `schedinfo_service.cpp`), `UTIL_EXCEEDED` (no CPU has room under the per-CPU bound), `NO_CPU`, `NON_HARMONIC` (the last two not shown on a target) | Fix the input; the stored workload stays (EVT-REJECT) |
| Task not found, late binding does not end | `CBS task not found in /proc`, `Table applied with unresolved task(s)`, no `Late binding done: unresolved=-` | Thread name differs from the task name (15 bytes at most); thread not started; an application restarted after its task was bound: TIMPANI-N does not see a thread that ends (FR-N-004, P2), so it does not look for the name again | Check the names; after an application restart, restart TIMPANI-N (TIMPANI-O replays the table) |
| TT and CBS on one CPU, the TT task stalls | `[FaultMonitor] Dmiss` lines, `Fault threshold exceeded! ... dmiss_count=<n>` of `tt_task`; producer `period` | Issue #88: a TT job stalled behind a CBS task (seen in run T-2); the cause is a write or send inside the TT job (DDR-008 D-28) | `strace -c` of the real-time threads (8.2); move output and sends to a helper thread (`radar_tx`, `fcw_log`); trace run with the series S tools |
| Application after a restart of TIMPANI-N | new `instance_id` in `shm /timpani_evt created`; slot `evt_instance_id`; posts `rejected_inactive` | After a clean stop (`SIGINT`) every source is inactive: `timpani_evt_wait()` returns `E_INACTIVE`, and a worker that then calls `timpani_evt_init()` (both samples do) maps the new object. After a kill the old object stays active in the app: posts are accepted there and nobody watches them (P1 gap, FR-N-029) | Stop TIMPANI-N with `SIGINT`; call `timpani_evt_init()` on every `E_INACTIVE` (GUIDE-008) |
| `TIMPANI_EVT_E_STATE` (-4) from `timpani_evt_wait()` | `timpani_evt_wait failed (rc=-4)` or `timpani_evt_wait failed: -4` | The previous Job was not ended with `timpani_evt_done()`; or the same task is bound to the Phase 0 009 Data protocol (check added by PR #89) | End every Job with `timpani_evt_done()`; do not bind one task to both protocols |

## 9. Known limits (P1)

- The MIT is the period of the task; there is no separate MIT field. The FCW sample has 2 ms margin
  (MIT 18 ms, frames 20 ms): a frame that arrives more than 2 ms early gives a MIT violation. One
  such report was seen in a late-start run without an injected fault.
- With the default build (`TIMPANI_SCX_ENQ_LAST` OFF) a CBS task alone on its CPU is neither
  throttled nor reported while it overruns. With ON it can still use more than its budget share
  (issue #84), and BUDGET_EXCEED is reported per throttle, not per over-budget Job.
- DMISS is reported once per workload, for time-triggered and event-driven tasks together. Applying
  a table resets the time-triggered counters and the per-workload record; an event-driven task that
  the new table keeps registered does not report again. Later misses are logged on the node only (`already reported`, or
  `L2 DMISS not reported: task=<t> count=<n>: workload <id> already reported a deadline miss`).
- Queue overflow is not sent to TIMPANI-O.
- A CBS task that is not allowed to run on its assigned CPU runs without its budget; the per-CPU
  queues of event-driven tasks are FIFO, not priority ordered.
- After a TIMPANI-N restart an application must call `timpani_evt_init()` again; until then it posts
  into the old object, which nobody monitors (after a clean stop those posts are rejected).
- Deactivation of an Event source by a recovery STOP is implemented. The tree has no sender for
  that request, so this guide has no case for it; the verification tools send it with
  `recovery_stop.py` (case `E-stop`).
- There is no Job record in P1 ([section 8.3](#83-level-3-compare-with-the-model)); `evttask`
  checks Events and Jobs itself.
