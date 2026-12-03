<!--
SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
SPDX-License-Identifier: MIT
-->

# HLD-009: Data-Driven Workload — Phase 0 High-Level Architecture Design

**Date:** 2026-10-27
**Last Updated:** 2026-12-02 (Project Leader approved Phase 0 remediation)
**Status:** Phase 0 Design Approved (2026-12-02) — Project Leader approved
`OI-DD-01`/`02`/`03`, 008 field allocation `11/12/13`, `/timpani_ttsched` v2
backward extension (`version = 2U`), and Phase 0 scope; this is not a
declaration that the current implementation satisfies the design.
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
        SHM[("/timpani_ttsched SHM<br/>(tasks[] + versioned pipeline header + pipeline[])")]
        TASKS["Pipeline Tasks<br/>(L1 TT or L2 CBS)"]
    end

    subgraph KernelSpace["Linux Kernel (sched_ext)"]
        BPF["scx_timpani<br/>(TT adapter + CBS adapter)"]
    end

    IN -->|"schedinfo.proto"| TO
    TO -->|"node_control.proto (full_table)"| TN_PREP
    TN_PREP --> TM
    TN_PREP -->|"TT/CBS BPF Maps"| BPF
    TN_PREP -->|"stable generation publication"| SHM
    TM -->|"L1 dispatch gate"| SHM
    SHM -->|"ALL ready / dispatch wake"| TASKS
    TASKS -->|"pipeline[] CAS + signal_ready"| SHM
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

Common DAG metadata transmission, the backward SHM `pipeline[]`, and new APIs are incorporated after prior approval. Each Task's existing TT/CBS entry and timing policy is preserved.

`O_RDWR` permission on `/timpani_ttsched` grants access to the entire object and is not a per-slot/header security boundary. Phase 0 `timpani-pub` includes only mutually trusted Source/intermediary writers, while read-only Consumers are restricted to a separate group. The identity checks in `libttsched` are for detecting accidental misuse and corruption; they do not guarantee integrity against a malicious writer.

---

## 3. High-Level Design Areas (H-DD-P0-01 ~ H-DD-P0-04)

### 3.1 H-DD-P0-01 — Offline Candidate Validation and Deterministic Topological Placement (`Timpani-O`)

O uses an explicit `TaskInfo.temporal_class` and otherwise inherits `SchedInfo.temporal_class` only when the optional field is absent. Explicit `TEMPORAL_PERIODIC = 0` selects L1; this supersedes the 008 placeholder `0 = inherit` and remains subject to `CON-DD-05` approval. It converts the predecessor list `TaskReference(workload_id, task_id)` into normalized Task identifiers in the same workload, validates the DAG, and creates common dependency metadata by `(workload_id_hash, task_id_hash)` key. Each Task retains the existing `TtSlot` or `CbsConfig` representation according to its resolved class, and its execution layer is not inferred from whether `predecessors` is present.

Phase 0 permits only same-workload references and `ALL` and uses the existing TT slot/CBS admission policy. Phase 1 extends cross-workload references, aggregation of per-layer response times for a mixed DAG, `E2E`, and Window/Gap conditions. On failure, the committed model is retained.

### 3.2 H-DD-P0-02 — Node-Local Suitability Verification and Stable SHM Publication (`Timpani-N`)

N verifies each Task's logical TT/CBS representation and the common DAG metadata separately. Repeated TtSlot occurrences for one L1 Task (`period < H`) are grouped into one logical Task and one Pipeline entry; TT+CBS membership for the same Task is rejected. It rejects the candidate if a name, hash, or CPU/slot/budget reference is invalid.

The accepted table is filled with the common `pipeline[]` according to the 011 contract. Adapter metadata is registered so that an L1 Task uses the TT gate and an L2 Task uses the CBS gate. Publication itself does not increment the ready/dispatch sequence. The first Source slot starts with release invalid, and only the actual wake authority may stamp the release ordinal.

During non-RT client initialization (`void ttsched_init()`, `g_shm_init_errno`, `g_shm_map_size`, and full TLS reset), the client distinguishes the 784B task-only fallback, current `011` 1296B ABI (`version = 2U`, `tasks[]` + `releases[]`), and full 3640B Pipeline ABI with one `fstat()`, maps only the validated tier size (`784`/`1296`/`3640`), and closes the fd immediately after `mmap()` (`pthread_key` destructor performs `munmap` using `g_shm_map_size`). Thereafter, on RT critical paths (`release_source`, `signal_ready`, `wait_data`, `current_job_token`, and `Timer Master`), it verifies ABI, `shm->version == TIMPANI_TTSCHED_VERSION (2U)` (version skew reports once and returns `ENOTSUP`), generation, identity, and replacement/invalidation without `shm_open`/`fstat`/`close`, using only pure atomic loads and a 16-byte atomic name comparison. `Timpani-N` holds a live Pipeline object at `3,640`B while preserving the `011` 1296B region; replacement/shutdown is performed by retaining `WRITER_PENDING` + active-commit drain (Safe Abandonment after exceeding `50 ms`) + `magic=0`/`pipeline_header.magic=0` invalidation + `FUTEX_WAKE(..., INT_MAX)` on all `tasks[]`/`pipeline[]` + `shm_unlink()` without `ftruncate` + creation of a new `instance_id` object with `O_CREAT|O_EXCL`.

Safe Abandonment is namespace isolation, not forced cancellation of an active operation on the old object. A writer that has already entered the guard performs only a liveness check immediately before CAS/wake (`pipeline_commit_alive`: `magic`/`pipeline_header.magic`/generation/`instance_id`) that excludes `WRITER_PENDING`; it therefore completes the commit and wake during normal drain and stops with `ESTALE` only when invalidated by Safe Abandonment. It may complete on the old object because of a race after the last check, but cannot access a new `instance_id` object. An old-mapping Consumer stops with `ESTALE` when it revalidates stable state after the wake and does not execute. A Job that has already received a token before invalidation is not reclaimed by Safe Abandonment.

The publisher sets `WRITER_PENDING` in `pipeline_header.publication_guard` before closing `DDR-011` `tt_handover_gate`, waits for `active_count == 0` within `min(5 ms, H/4)` (or `50 ms` at shutdown), and switches the SHM generation through field-wise release-stores: `magic=0` → `pipeline_header.magic=0` → `version=2U` → odd `generation` → content and atomic-name store → field-wise `pipeline_header` release-stores → even `generation` → valid `magic` → release `WRITER_PENDING` → open `tt_handover_gate`. `signal_ready`, `release_source`, `current_job_token` (`O_RDWR` destructive `PUBLISHED -> CLAIMED` CAS), and the L1 Timer Master (`Phase0RtPort::fire()` `tm_pipeline_commit_enter`) serialize under this guard, calling `pipeline_commit_exit()` exactly once only after successful ownership acquisition. `ttsched_wait_data()` protects an `O_RDONLY` mapping with a **read-only seqlock** that does not write to `publication_guard` or SHM. A thread already bound to one generation returns `ESTALE` on any generation mismatch. Phase 0 verifies initial publication, shutdown/invalidation (Safe Abandonment), and the guard/seqlock for a fixed chain (`prepare_table()` rejects runtime updates whenever either the active or candidate table contains a Pipeline, i.e., `active_has_pipeline || !candidate.pipeline_tasks.empty()`, including removing an active Pipeline or replacing it with an ordinary TT table); Phase 1 extends the contract to normal Pipeline updates and ABI transitions; Phase 2 extends it to cleanup of state left after failure/restart.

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
    RUNNING --> WAITING_DATA: after processing token k, forward same token
```

- The packed `ready_state` `ALL` CAS, the per-layer `dispatch_counter` update, and the futex wake are performed inside the publication commit guard. At publication, first prove that each Successor's direct incoming edges map one-to-one to `required_mask`. Reject two edges that alias one bit, a required bit without a corresponding edge, or an edge bit outside the mask. Before any state change, `signal_ready(k)` verifies caller-token ownership (Source `CLAIMED(k)`, or for an intermediate Successor matching the token consumed by its successful `ttsched_wait_data()` via `g_has_consumed_token`/`g_consumed_token` and `counter_ahead(src->dispatch_counter, k)`, rejecting unconsumed callers with `EAGAIN` and unreleased/future tokens with `ESTALE`; Sink `num_out_edges == 0` remains a validated no-op `0`), then validates and preflights the complete outgoing-edge list, so if malformed metadata or one duplicate/stale destination is found before the first CAS, the entire fan-out remains unchanged. A valid partial completion records exactly that predecessor bit while leaving ready sequence, dispatch, and wake unchanged. If the same `(predecessor, k)` is already set at preflight, return `EALREADY`; if it is another token, return `ESTALE`. If a concurrent identical commit gets ahead during CAS, treat it as convergence. A single 64-bit CAS atomically resets the destination mask and increments the ready sequence/job token.
- The complete fan-out guarantees **preflight failure atomicity** only. If the Source process terminates after the first CAS, only part of a destination's bit may remain. Phase 0 classifies that chain run as failed/a test-assumption departure; crash transactions, rollback, and idempotent retry belong to Phase 2 recovery.
- `ALL` creates only a ready sequence. For an L1 Successor, only when `Timer Master` updates `next_tt_start` at its own TT slot and then checks `pending` through its internal lightweight guard does it perform `update_current_slot()`, `ttsched_shm_publish_pipeline_release()` (publishing `releases[idx]` seqlock with `CLOCK_TAI` `deadline_ns` and `counter = next_dispatch`, then release-storing `dispatch_counter = next_dispatch`), and `FUTEX_WAKE` (then kernel BPF `ops.enqueue()` inserts `SCX_DSQ_LOCAL_ON` and performs `scx_bpf_kick_cpu`). In `ttsched_wait_data()`, an L1 Successor reports previous job completion at entry via `TIMPANI_TT_COMPLETE_OP` (TLS `&g_job`, preserving BPF `tt_job_complete` `FAULT_DMISS` with `0` BPF changes) and captures the new `releases[idx].deadline_ns`. An L2 Successor increments `dispatch_counter` by 1 in an `ALL` commit after all outgoing-edge CAS operations are complete. Only `dispatch_counter` is a futex word.
- If there is no `pending ready` at an L1 slot, omit `update_current_slot()`, `ttsched_shm_publish_pipeline_release()`, and `FUTEX_WAKE`, and do not actively overwrite `SLOT_NONE` (`wake 0`, `releases[]` unchanged, zero kernel enqueue/kick operations). Ready that arrives after the slot remains pending until the next TT slot, and a normal Phase 0 test includes at most one pending item.
- `ttsched_init()` derives `g_shm_pipeline_capable` solely from validated mapping size (`>= 3640B`, deferring extension ABI checks to RT atomic validation), permits attachment during pre-publication startup (`g_attached_before_publish = 1`, cursor `0`) or before any activation (`!slot_has_activated(ready_state)` via wrap-safe sticky bit 18 `TIMPANI_SLOT_ACTIVATED`, `dispatch_counter == 0 && ready_state == 0`, Source `tasks[idx].counter == 0`, immediately binding `(gen, inst, idx, cursor=0, synced=1)` in TLS so a dispatch before first `wait_data()` or an L1 Source release before first `ttsched_wait_next_period()` via persistent `g_last_task_counter` still consumes token `0`), and rejects active-generation late attach (including across 32-bit `UINT32_MAX -> 0` wrap) with `ENOTSUP` across all Pipeline APIs before acquiring `publication_guard` (including read-only seqlock pre-guard target checks via `g_adapter_authorized_mask` in `release_source()` and full TLS bulk reset of `g_late_attach`, `g_adapter_authorized_mask`, `g_last_task_counter`, `g_task_counter_synced`, and `g_job.deadline_ns` on reinitialization). `ttsched_wait_data()` uses a read-only seqlock (`O_RDONLY` supported), verifies unsigned `(uint32_t)(cur - token) <= 1U` before updating cursor/output (returning `EOVERFLOW` without mutation on backlog `> 1U`), and returns `job_token` sequentially in FIFO order (`g_last_dispatch_counter++`).
- The existing BPF path runs only after a futex wake makes the Task Runnable. L1 receives actual CPU dispatch at its TT slot, and L2 at the CBS budget/Gap gate.
- A control wake accompanying publication, shutdown, or generation transition; invalidated/replaced SHM (`magic=0`/`instance_id` mismatch); or writer-pending/ABI mismatch is rejected with `ESTALE`. To avoid out-of-slot L1 TT preemption of CBS from periodic timer wakeups and prevent `0 -> 1 -> 0` ABA reset-before-wait blocking, both `ttsched_wait_data()` and the L1 Pipeline Source wait path in `ttsched_wait_next_period()` use an untimed `FUTEX_WAIT` paired with **Retire-on-Transition**: active Pipeline objects are never reset in place; every invalidation, replacement, or shutdown writes `magic=0` under `tt_handover_gate = 1` (or post-stop hold), emits an invalidated-old-generation **control kick** (`dispatch_counter++` and `tasks[i].counter++` + `FUTEX_WAKE(..., INT_MAX)`) while permanently preserving both kicked words on the retired object, unlinks `/timpani_ttsched`, and creates a fresh `O_CREAT|O_EXCL` object (`instance_id` changed, counters `0`). Waiters always revalidate stable state before interpreting any counter advance, so controlled handover/retirement kicks yield `ESTALE` with `0` executions and `0` out-of-slot TT dispatches under `tt_handover_gate = 1`; uncontrolled OS signal (`EINTR`) or kernel spurious wakeups while `tt_handover_gate == 0` wait again with `0` job executions in userspace (without claiming kernel-level suppression of uncontrolled `ops.enqueue()` wakes in Phase 0).

### 3.4 H-DD-P0-04 — End-to-End (E2E) Execution Sequence

#### (a) Normal Chain Sequence (Task Class Is Independently Selected as TT/CBS from Input)

```mermaid
sequenceDiagram
    autonumber
    participant P as Source A/B
    participant SHM as /timpani_ttsched
    participant D as Successor
    participant A as TT/CBS adapter
    participant BPF as scx_timpani

    Note over P: L1 Timer Master or L2 event adapter (ttsched_release_source) stamps ordinal k in the Source slot before wake
    Note over P: Even when app activation is delayed, Source acquires the stamped k through ttsched_current_job_token(&k)
    Note over P: Publish the final result to the app-owned token-k payload store
    P->>SHM: signal_ready(k)
    SHM->>SHM: validate/preflight complete outgoing-edge list
    SHM->>SHM: reject failed plan unchanged or commit each predecessor bit
    SHM->>SHM: packed ALL CAS + ready_sequence++ on last matching input
    alt D is L1 TT Successor
        A->>SHM: at own TT slot, update next_tt_start then check pending = counter_ahead(R, D)
        A->>SHM: if pending, update_current_slot + publish_pipeline_release(releases[idx], deadline) + dispatch_counter++
        A->>D: futex dispatch wake (kernel BPF ops.enqueue inserts SCX_DSQ_LOCAL_ON + kick)
    else D is L2 CBS Successor
        SHM->>SHM: after all outgoing-edge CAS, dispatch_counter++
        SHM->>D: futex CBS release wake
    end
    D->>D: wait_data (O_RDONLY seqlock, FIFO; L1 reports TIMPANI_TT_COMPLETE_OP + loads releases[idx]) returns token k
    D->>BPF: Runnable, preserve original Task class
    BPF-->>D: execute according to TT slot or CBS budget/Gap
    D->>SHM: after processing, signal_ready(k) to the next Successor
```

Even when the graph is the same, Task classes may differ. Phase 0 tests include TT→TT, TT→CBS, CBS→TT, and CBS→CBS connections.

#### (b) Wait-State Retention Scenario for Partial Input and a Control Wake (`UC-DD-02`)

```mermaid
sequenceDiagram
    autonumber
    participant TM as Timer Master (RT)
    participant CAM as cam_100ms (Source)
    participant LIDAR as lidar_100ms (incomplete)
    participant SHM as /timpani_ttsched SHM
    participant FUSION as fusion_all (ALL)
    participant PLAN as plan_all (ALL)

    TM->>CAM: L1 Source slot or L2 Source release for token k (FREE -> PUBLISHED)
    CAM->>SHM: current_job_token() (O_RDWR CLAIMED) -> signal_ready(k) -> mask = 0b01, Source -> FREE(k)
    Note over LIDAR: no signal_ready(k) from other predecessor
    Note over SHM,FUSION: ALL is not satisfied, so do not open TT/CBS dispatch gate
    CAM->>SHM: repeat signal_ready(k) after Source FREE(k) -> ESTALE, mask remains 0b01
    Note over SHM: duplicate release_source(k) or active predecessor-bit duplicate -> EALREADY, state unchanged
    CAM->>SHM: future signal_ready(k+1) -> ESTALE, state unchanged
    Note over SHM,FUSION: invalidated-generation control kick yields ESTALE under tt_handover_gate = 1
    Note over FUSION,PLAN: token-k ALL incomplete -> execution count remains 0 regardless of class
```

---

## 4. Differences Between the Current Code and the Phase 0 Design

| Source to Inspect | Current-Code Observation and Difference Required by the Phase 0 Design |
|:---|:---|
| `timpani-o/src/schedinfo_service.{h,cpp}` | Explicit-over-inherit resolution of `TaskInfo.temporal_class` and safe rollback of the existing workload model when candidate validation fails are required. |
| `timpani-o/src/global_scheduler.{h,cpp}` | DAG validation and common metadata generation are required, as are `hyperperiod_us > 0` for CBS-only operation and `L1→L1` ordering by `(topo_rank, deadline_us, ...)` + `min_start` in `place_tt_slots()`. |
| `timpani-n/src/main.cpp` | Per-TT/CBS-entry registration, rejection of `ExecutionModel.DATA_FLOW`, and routing Pipeline metadata into `phase0::NPrepared` / `TimerMaster` `enable_phase0()` (rejecting Phase 0 runtime updates whenever either the active or candidate table contains a Pipeline, including removal or ordinary-TT replacement) are required. |
| `timpani-n/src/timer_master.{h,cpp}` | Integration on the `DDR-011 Phase 0` resident RT thread (`enable_phase0()` / `phase0::RtSlot` / `Phase0RtPort::fire()`, preserving `CON-DD-06` and `ttsched_shm_publish_release()`), joint `WRITER_PENDING` ↔ `tt_handover_gate` state machine, per-logical-Task L1 Source `R-01` CAS ordinal, and L1 Successor `pending` gate under `tm_pipeline_commit_enter` (no `SLOT_NONE` overwrite) are required. |
| `sample-apps/src/libttsched.{h,c}` | Offset-12 `version = 2U` alignment, `40B` extension header, tiered `fstat()`/`mmap(map_size)` (`784`/`1296`/`3640`), RT no-VFS atomic validation, `R-01` Source `{FREE, PUBLISHED, CLAIMED}` CAS (`O_RDWR` `current_job_token`), `R-02` L1 `EOVERFLOW`/L2 fail-stop, `R-04` late-attach `ENOTSUP`, read-only seqlock `wait_data()`, and `pipeline_commit_alive` are required *(Phase 0 design approved 2026-12-02)*. |
| `timpani-n/src/bpf/timpani.bpf.c` | Reuse the existing `SCHED_TYPE_TT`/`CBS` dispatch rules unchanged (no Data-Ready awareness or separate Data-Driven DSQ). |

The table above is the design starting point and does not signify actual code changes or completed approval.

---

## 5. SRS Traceability Matrix

| HLD Area | Active SRS Requirements | Verification Scenarios |
|:---|:---|:---|
| **H-DD-P0-01** | `REQ-DD-P0-F-001`, `REQ-DD-P0-F-002`, `REQ-DD-P0-N-003`, `REQ-DD-P0-N-004` | `TC-DD-P0-001`, `TC-DD-P0-003`, `TC-DD-P0-005`, `TC-DD-P0-006` |
| **H-DD-P0-02** | `REQ-DD-P0-F-003`, `REQ-DD-P0-F-004`, `REQ-DD-P0-F-006`, `REQ-DD-P0-N-004` | `TC-DD-P0-003`, `TC-DD-P0-004`, `TC-DD-P0-005` |
| **H-DD-P0-03** | `REQ-DD-P0-F-005`, `REQ-DD-P0-F-006`, `REQ-DD-P0-N-001`, `REQ-DD-P0-N-002` | `TC-DD-P0-001`, `TC-DD-P0-002`, `TC-DD-P0-004`, `TC-DD-P0-005` |
| **H-DD-P0-04** | `REQ-DD-P0-F-004`..`F-008`, `REQ-DD-P0-N-002` | `TC-DD-P0-001`, `TC-DD-P0-002`, `TC-DD-P0-004` |
