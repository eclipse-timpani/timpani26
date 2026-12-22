<!--
SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
SPDX-License-Identifier: MIT
-->

# HLD-009: Data-Driven Workload — Phase 0 High-Level Architecture Design

**Date:** 2026-10-27
**Last Updated:** 2026-12-23 (review closeout and contract clarification)
**Status:** 009-owned Phase 0 high-level design approved by the 009 Project Leader in [SRS-009](SRS-009-data-driven-workload.md) §6. Cross-document interface changes and Phase 1/2 decisions remain approval-pending under their owning documents.
Section 4 identifies current component-slice status; it is not a declaration of
whole-system implementation completion or target evidence.
**Parent Baseline:** [REQ-009](REQ-009-data-driven-workload.md) §1.5, §7.1, §8.2, [SRS-009](SRS-009-data-driven-workload.md)
**Decisions / Details:** [DDR-009](DDR-009-data-driven-workload.md), [LLD-009](LLD-009-data-driven-workload.md), [DDR-011](DDR-011-runtime-table-update.md)

---

## 1. Scope and Architecture

This document defines a **Data-Driven DAG independent of the Task's existing L1 TT/L2 CBS layer** on a single node under fixed `Epoch`/`Hyperperiod` and basic-chain conditions. A Source/Successor role does not determine the execution layer. Precise per-layer Window/Gap control, multiple periods, updates, and `SKIP` are deferred to subsequent phases.

```mermaid
flowchart LR
    subgraph ControlPlane["Control Plane (non-RT)"]
        IN["Pullpiri / Test Input<br/>(Pipeline DAG declaration)"]
        TO["Timpani-O<br/>(DAG validation + existing TT/CBS placement for each Task)"]
    end

    subgraph NodeUserspace["Timpani-N & Workload (userspace)"]
        TN_PREP["Timpani-N non-RT preparation<br/>(common DAG verification · TT/CBS representation registration · SHM publication)"]
        TM["Timer Master<br/>(L1 TT slot adapter)"]
        SHM11[("/timpani_ttsched<br/>(011 TT release)")]
        SHM09[("/timpani_data<br/>(009 Pipeline state)")]
        TASKS["Pipeline Tasks<br/>(L1 TT or L2 CBS)"]
    end

    subgraph KernelSpace["Linux Kernel (sched_ext)"]
        BPF["scx_timpani<br/>(TT adapter + CBS adapter)"]
    end

    IN -->|"schedinfo.proto"| TO
    TO -->|"node_control.proto (full_table)"| TN_PREP
    TN_PREP --> TM
    TN_PREP -->|"TT/CBS BPF Maps"| BPF
    TN_PREP -->|"011 stable publish"| SHM11
    TN_PREP -->|"009 valid publish"| SHM09
    TM -->|"L1 TT release"| SHM11
    TM -->|"pair gate + 009 dispatch"| SHM09
    SHM09 -->|"ALL ready / dispatch wake"| TASKS
    TASKS -->|"pipeline[] CAS + signal_ready"| SHM09
    TASKS -->|"Runnable: preserve Task class"| BPF
    BPF -->|"dispatch in TT slot or CBS Gap"| TASKS
```

---

## 2. Component Responsibility Separation (RT / Non-RT and O / N Boundaries)

| Component | Phase 0 Responsibility | Does Not Do |
|:---|:---|:---|
| **Input / Test Harness** | Submit a same-period (`100ms`) DAG through the `Timpani-O` input path, collect timestamp and overhead evidence, and abort the test if assumptions are violated. | Inject a table/graph directly into `Timpani-N` or SHM and treat that as End-to-End success, or guarantee product Fail-Safe behavior in place of the product. |
| **`Timpani-O`** | Independently validate the DAG and the Task's existing `TemporalClass`, and generate the TT/CBS representation and common DAG metadata. | Force an execution layer from the DAG role or delegate placement decisions to N. |
| **`Timpani-N` Non-RT** | Verify and publish the per-layer entries and common `pipeline[]` locally. | Recalculate DAG/TT/CBS feasibility. |
| **`Timer Master`** | At `start()`, fix a single `base_cycle_start`, stamp the Pipeline-period release ordinal for an L1 Source before the slot wake, and, when Data-Driven ready exists in an allowed slot for an L1 Successor, perform `update_current_slot()` and `dispatch_counter++`/futex wake (including SHM publication of CBS/Pipeline Task metadata). | Generate a token from the wall clock, handle L2 release, perform `update_current_slot()`/overwrite `SLOT_NONE`/wake when L1 ready is absent, or directly call `scx_bpf_kick_cpu()` from userspace. |
| **`libttsched` / App** | Update class-independent `ALL` CAS/ready sequence and verify identity (atomic name comparison); an L2 CBS Source event adapter/test generator calls `ttsched_release_source()`. The application publishes the token-addressed payload before `signal_ready()` and retains it until Consumer processing completes. | Provide payload storage, copy, or acknowledgment APIs; execute a control wake; or change the execution layer. |
| **`scx_timpani`** | Dispatch an awakened and now-Runnable L1 Task in its TT slot and an L2 Task through the existing CBS budget/Gap path. | Create a separate Data-Driven scheduling layer. |
| **`Fault Monitor`** | Retain existing system-monitoring safety mechanisms. | Collect/report new Phase 0 `DATA_TIMEOUT` (deferred to Phase 2). |

The 009-owned DAG, independent SHM, and local API contracts are approved in [SRS-009](SRS-009-data-driven-workload.md) §6. Any change owned by another document set is incorporated only after that owner's approval. The 011 ABI and each Task's existing TT/CBS entry and timing policy are preserved.

`O_RDWR` on `/timpani_data` grants no write permission on 008 `/timpani_evt` or 011 `/timpani_ttsched`. Split by capability: Tasks with outgoing Pipeline edges are 009 writers, terminal consumers may be 009 read-only, and 008/011 writer groups remain independent. A same-Task 008 conflict is observed only through the bounded read-only retained mapping described by SRS/LLD; no 008 counter or Event state is consumed. Identity checks detect accidental misuse/corruption but do not guarantee integrity against a malicious writer in the same group.

---

## 3. High-Level Design Areas (H-DD-P0-01 ~ H-DD-P0-04)

### 3.1 H-DD-P0-01 — Offline Candidate Validation and Deterministic Topological Placement (`Timpani-O`)

O uses an explicit `TaskInfo.temporal_class` and otherwise inherits `SchedInfo.temporal_class` only when the optional field is absent. Explicit `TEMPORAL_PERIODIC = 0` selects L1. The 009 Phase 0 rule is approved under `OI-DD-01`; applying it to the 008-owned `.proto` remains subject to separate `CON-DD-05` owner approval. O converts the predecessor list `TaskReference(workload_id, task_id)` into normalized Task identifiers in the same workload, validates the DAG, and creates common dependency metadata by `(workload_id_hash, task_id_hash)` key. Each Task retains the existing `TtSlot` or `CbsConfig` representation according to its resolved class, and its execution layer is not inferred from whether `predecessors` is present.

Phase 0 permits only same-workload references and `ALL` and uses the existing TT slot/CBS admission policy. It rejects a direct `L1 → L1` edge whose repeat counts differ; equal-repeat matching is the only Phase 0 occurrence arithmetic. Phase 1 extends cross-workload references, unequal-repeat matching, aggregation of per-layer response times for a mixed DAG, `E2E`, and Window/Gap conditions. On failure, the committed model is retained.

### 3.2 H-DD-P0-02 — Node-Local Validation and Independent SHM Pair Publication (`Timpani-N`)

N validates the TT/CBS execution representation and DAG metadata separately. A
periodic L1 Task with repeated slots maps to one logical Pipeline slot, and a Task
cannot simultaneously belong to TT and CBS execution entries.

Timpani-N uses two mappings:

- 011 `/timpani_ttsched`: preserve the existing 1296 B `tasks[]`/`releases[]`,
  magic/version 2, even generation, and TT publication protocol. Every Pipeline
  member, including L2, owns one `tasks[]` name entry for index binding; ordinary
  TT plus all Pipeline members share the 32-entry capacity, while an L2 entry is
  identity-only and does not use the 011 counter/release as a Data-Ready authority.
  This is the 009 Phase 0 binding contract; actual 011 publication implementation
  remains subject to the 011 owner's approval gate.
- 009 `/timpani_data`: an independent 009 header + `pipeline[]` with own ABI
  version/size, `instance_id`, `publication_generation`, and binding
  `schedule_generation`.

Publication is **011 stable → client-invisible 009 candidate validation → Pipeline
role enable → final client-visible 009 activation marker**. The first RT call of every
009 public entry validates the final marker, 011 stable generation, 009 stable
publication, `schedule_generation == 011 generation`, Task key, and execution model as
one pair. On mismatch, 009 wait/signal/release fails closed with zero execution. A
missing or skewed 009 object does not affect ordinary non-Pipeline TT. An invalid 011
object prevents both TT and 009 Pipeline execution.

The pair-atomic failure boundary applies to initial publication and restart. Before
publication, the existing Pipeline role is quiesced. A Pipeline member is a Task in
009 `pipeline[]` with role `kSource`/`kSuccessor`; an ordinary 011 `kNone` TT entry is
outside the 009 failure scope. If 009 creation, owner-side validation, role enable,
or final-marker publication fails, the Pipeline remains inactive and no earlier
Pipeline runtime pair is restored. No Pipeline member is enabled or executed through
an 011-only path, while an ordinary `kNone` TT entry retains its independent 011
behavior. A retained planner model is retry/diagnostic state only, and retry creates a
new 009 instance. See `BM-DD-P0-08`.

```mermaid
sequenceDiagram
    autonumber
    participant N as Timpani-N (non-RT)
    participant TSHM as 011 /timpani_ttsched
    participant DSHM as 009 /timpani_data
    participant R as Pipeline role state

    N->>R: quiesce and disable the existing Pipeline role
    N->>DSHM: invalidate/unlink any old object, then create/populate with magic=0 and odd generation
    N->>TSHM: publish candidate to a stable 011 generation
    N->>DSHM: validate candidate ABI, generation binding, and task graph
    alt owner-side validation and role enable succeed
        N->>R: enable the internal Pipeline role
        N->>DSHM: RELEASE-publish the final valid/even activation marker
        DSHM-->>N: client-visible active pair
    else failure before final marker
        N->>DSHM: invalidate and discard failed candidate
        N->>R: keep Pipeline role disabled
        Note over N,R: Pipeline inactive; no earlier Pipeline-pair restoration
        Note over N,TSHM: block Pipeline members on the 011-only path
        Note over N,TSHM: ordinary kNone TT keeps its independent 011 path
    end
```

The existing `ttsched_init()` retains the 011 mapping contract; 009 APIs lazy-open
separate mapping/TLS state. The 009 mapping checks only its exact own `abi_size` and
does not reuse 011's 784/1296 B tier logic. RT paths use no VFS. 009 producer `O_RDWR` (Source or intermediate with outgoing edges), terminal-consumer `O_RDONLY`, and 008/011 ACLs are independent by object/capability.

Phase 0 rejects Pipeline-bearing runtime table updates. 009 retirement sets
`WRITER_PENDING` to block new guard admission, drains already-admitted active
holders without ejecting them, then invalidates/kicks/unlinks only 009. The last
active guard exit wakes the drain waiter; a still-live held tuple cannot close as
post-CAS `EAGAIN`, and actual invalidation returns `ESTALE`. Retirement never
touches 011 `tasks[i].counter`. 011 retirement remains owned by DDR-011. Live
Pipeline handover is Phase 1; crash/pending-owner recovery is Phase 2.

### 3.3 H-DD-P0-03 — Common Ready/Dispatch State Transitions and Control-Wake Separation

```mermaid
stateDiagram-v2
    [*] --> WAITING_DATA: stable publication (active job token k, mask = 0)

    WAITING_DATA --> PARTIAL_READY: first predecessor ready for token k
    PARTIAL_READY --> PARTIAL_READY: another predecessor ready for token k
    PARTIAL_READY --> PARTIAL_READY: duplicate predecessor token -> EALREADY
    WAITING_DATA --> WAITING_DATA: nonactive token -> ESTALE
    PARTIAL_READY --> PARTIAL_READY: nonactive token -> ESTALE

    WAITING_DATA --> DISPATCHING: last predecessor for token k -> ALL CAS
    PARTIAL_READY --> DISPATCHING: last predecessor for token k -> ALL CAS

    DISPATCHING --> RUNNING: wake after D++ at L1 TT slot / L2 ALL commit
    RUNNING --> WAITING_DATA: signal k forwarded, wait for next token k+1
```

The four mixed-mode combinations use the same 009 ready state and differ only at the
existing layer-specific dispatch adapter:

| Dependency | 009 Ready Condition | Dispatch Permission | Result Before/Without Permission |
|:---|:---|:---|:---|
| TT → TT | predecessor token reaches `ALL` | valid 011/009 final marker **and** the successor's scheduled TT readiness check | no release/wake; ready committed after that check waits for the next allowed slot |
| TT → CBS | TT predecessor completes and commits `ALL` for token `k` | existing CBS CPU/budget/Gap gate after the 009 dispatch wake | remains runnable/throttled or waits for replenishment; 009 does not bypass CBS |
| CBS → TT | CBS predecessor completes and commits `ALL` | successor's scheduled TT check plus valid 011/009 final marker | no TT release/wake before/after the check boundary; late ready remains pending |
| CBS → CBS | CBS predecessor commits `ALL` | successor's existing CBS CPU/budget/Gap gate | waits for CBS budget/replenishment while preserving the 009 ready identity |

- CAS updates to 009 `/timpani_data` `ready_state`, predecessor bits, and ready
  sequence occur under the 009 publication guard. No 008 Event queue state or
  counter is shared.
- Full fan-out guarantees only pre-CAS validation/preflight atomicity. A process
  crash after a partial edge commit is not recovered as Phase 0 success.
- `ALL` creates only the 009 ready sequence. An L1 Successor requires both an 011
  scheduled slot and a valid 011/009 generation pair, then publishes the 011
  release/deadline before incrementing the 009 dispatch counter. An L2 Successor
  increments its 009 counter at `ALL` commit and then passes the existing CBS gate.
- If an L1 slot has no pending ready, omit the 011 release, 009 wake, and `SLOT_NONE`
  overwrite. A late ready remains pending until the next slot; Phase 0 permits at
  most one pending item.
- Active-generation 009 late attach returns `ENOTSUP`. `ttsched_wait_data()` uses a
  read-only seqlock to validate the exact 009 ABI, the 011/009 generation pair, and
  FIFO token gap.
- 009 retirement kicks/unlinks only 009 dispatch counters/object. The DDR-011 path
  owns 011 Task counters. Old mappings check the pair mismatch first and return
  `ESTALE`.
- A skewed/missing 009 object does not affect ordinary non-Pipeline 011 TT but fails
  the Pipeline role closed. An invalid 011 object blocks both TT and 009 dispatch.

### 3.4 H-DD-P0-04 — End-to-End Execution Sequence

#### (a) Normal Chain

```mermaid
sequenceDiagram
    autonumber
    participant P as Source A/B
    participant DSHM as /timpani_data (009)
    participant TSHM as /timpani_ttsched (011)
    participant D as Successor
    participant A as TT/CBS adapter
    participant BPF as scx_timpani

    Note over P: Timer Master stamps an L1 Source ordinal; the transport adapter stamps an L2 Source ordinal
    P->>DSHM: release_source(k) / current_job_token()
    P->>DSHM: signal_ready(k)
    DSHM->>DSHM: preflight + predecessor bit + ALL CAS
    alt D is L1 TT Successor
        A->>TSHM: validate stable 011 generation
        A->>DSHM: validate schedule-generation pair + pending
        A->>TSHM: publish existing release/deadline
        A->>DSHM: dispatch_counter++
        DSHM->>D: 009 futex dispatch wake
    else D is L2 CBS Successor
        DSHM->>DSHM: dispatch_counter++ after ALL commit
        DSHM->>D: 009 futex CBS release wake
    end
    D->>TSHM: read release/deadline if L1; unused for L2
    D->>DSHM: wait_data(pair validation + FIFO token)
    D->>BPF: Runnable, retain original Task class
    BPF-->>D: execute by TT slot or CBS budget/Gap
    D->>DSHM: signal_ready(k) to the next Successor
```

`/timpani_data` duplicates neither the TT/CBS schedule table nor 011
release/deadline. An 008 Event sequence and a 009 job token are not correlated.

#### (b) Partial Input and Control Wake

```mermaid
sequenceDiagram
    autonumber
    participant TM as Timer Master (RT)
    participant CAM as cam_100ms (Source)
    participant LIDAR as lidar_100ms (incomplete)
    participant DSHM as /timpani_data (009)
    participant TSHM as /timpani_ttsched (011)
    participant FUSION as fusion_all (ALL)

    TM->>CAM: L1 Source slot or L2 Source transport release
    CAM->>DSHM: Source claim -> signal_ready(k), predecessor bit=1
    Note over LIDAR: No other predecessor signal
    Note over DSHM,FUSION: ALL is false; TT/CBS dispatch count is zero
    CAM->>DSHM: stale/duplicate signal -> ESTALE/EALREADY
    Note over TSHM,DSHM: 011 generation mismatch makes every 009 API return ESTALE
    Note over FUSION: token-k ALL is false; zero execution regardless of class
```

---

## 4. Differences Between the Current Code and the Phase 0 Design

| Source to Inspect | Current-Code Observation and Difference Required by the Phase 0 Design |
|:---|:---|
| `timpani-o/src/schedinfo_service.{h,cpp}` | Explicit-over-inherit resolution of `TaskInfo.temporal_class` and safe rollback of the existing workload model when candidate validation fails are required. |
| `timpani-o/src/global_scheduler.{h,cpp}` | DAG validation and common metadata generation are required, as are `hyperperiod_us > 0` for CBS-only operation and `L1→L1` ordering by `(topo_rank, deadline_us, ...)` + `min_start` in `place_tt_slots()`. |
| `timpani-n/src/main.cpp` | Per-TT/CBS-entry registration, rejection of `ExecutionModel.DATA_FLOW`, and routing Pipeline metadata into `phase0::NPrepared` / `TimerMaster` `enable_phase0()` (rejecting Phase 0 runtime updates whenever either the active or candidate table contains a Pipeline, including removal or ordinary-TT replacement) are required. |
| `timpani-n/src/timer_master.{h,cpp}` | On the DDR-011 resident RT thread, preserve the 011 slot/release and use an 011/009 pair guard for L1 Source ready CAS and Successor pending gate. Keep release in 011 and ready/dispatch in 009, with publication 011 stable → owner-valid candidate → role enable → final marker. |
| `sample-apps/src/libttsched.{h,c}` | The current implementation preserves the 011 1296 B ABI and offset-12 `version = 2U`, and provides the independent 009 `/timpani_data` mapping/TLS, exact `abi_size`, final-marker pair validation, Source CAS, late attach, four core operations, two 009 support exports, `timpani_data_commit_enter/exit`, and held-guard pair liveness. `ttsched_refresh_protocol_probes()` remains shared non-RT support; `ttsched_wait_next_period_until()` remains 011 support *(009-owned decision scope approved on 2026-12-22; cross-document interface changes and target evidence remain separate)*. |
| `timpani-n/src/bpf/timpani.bpf.c` | Reuse the existing `SCHED_TYPE_TT`/`CBS` dispatch rules unchanged (no Data-Ready awareness or separate Data-Driven DSQ). |

The table above is the approved 009-owned design and identifies current
implementation status without claiming target evidence or cross-document interface
approval.

---

## 5. SRS Traceability Matrix

| HLD Area | Active SRS Requirements | Verification Scenarios |
|:---|:---|:---|
| **H-DD-P0-01** | `REQ-DD-P0-F-001`, `REQ-DD-P0-F-002`, `REQ-DD-P0-N-003`, `REQ-DD-P0-N-004` | `TC-DD-P0-001`, `TC-DD-P0-003`, `TC-DD-P0-005`, `TC-DD-P0-006` |
| **H-DD-P0-02** | `REQ-DD-P0-F-003`, `REQ-DD-P0-F-004`, `REQ-DD-P0-F-006`, `REQ-DD-P0-N-004` | `TC-DD-P0-003`, `TC-DD-P0-004`, `TC-DD-P0-005` |
| **H-DD-P0-03** | `REQ-DD-P0-F-005`, `REQ-DD-P0-F-006`, `REQ-DD-P0-N-001`, `REQ-DD-P0-N-002` | `TC-DD-P0-001`, `TC-DD-P0-002`, `TC-DD-P0-004`, `TC-DD-P0-005` |
| **H-DD-P0-04** | `REQ-DD-P0-F-004`..`F-008`, `REQ-DD-P0-N-002` | `TC-DD-P0-001`, `TC-DD-P0-002`, `TC-DD-P0-004` |
