<!--
SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
SPDX-License-Identifier: MIT
-->

# OVERVIEW-009: Data-Driven Workload Support Overview

| Item | Details |
|:--|:--|
| Purpose | Explain at a glance what problem Data-Driven Workload solves, how it works, and what Phase 0 supports |
| Audience | Architecture, scheduler, application, and verification personnel |
| Baseline | `REQ`/`SRS`/`DDR`/`HLD`/`LLD-009` Phase 0 design (approved by Project Leader on 2026-12-02) and related documents `008` and `011` |
| Status | **Phase 0 Design Approved (2026-12-02)** — `OI-DD-01`/`02`/`03` and Phase 0 scope approved (implementation and target verification pending) |

> **One-Sentence Summary:** Once all required predecessor work completes, a successor Task becomes an **execution candidate**, while the Task's original **L1(TT) or L2(CBS) scheduler rules** determine actual CPU execution. `Data-Ready` coordinates data dependencies and execution ordering; it is not a payload transport or payload byte-integrity guarantee.

| Key Question | Summary Answer |
|:--|:--|
| **Why is it needed?** | Fixed timing alone cannot simultaneously avoid unnecessary idle waits when an earlier stage finishes early and premature execution before predecessor data is ready |
| **What changes?** | `Data-Ready` communicates predecessor data completion while existing TT/CBS schedulers keep final execution permission. This introduces **4 explicit overrides that conflict with prior assumptions** (per-task layer mixing, Phase 0 Pipeline update blocking/retire-on-transition, DAG-aware L1 slot order, and gated L1 wait/permissions) alongside **3 additive supplements** (backward SHM extension, DAG validation, and zero-change BPF reuse) ([§2 Detailed Comparison](#2-what-changes-from-the-existing-design-conflicts-vs-supplements)) |
| **How much is supported now?** | The current baseline is **Phase 0** (single-node, fixed-table, mixed L1/L2 basic `ALL` chains). Time windows (`Window`), quantitative `E2E`, runtime updates, and fault recovery are staged in Phase 1/2 |

> This document is an introductory summary of the 009 design chain. Detailed protocol fields, shared-memory layouts, state machines, and test criteria are governed by the normative documents in [§8 Detailed Document Guide](#8-detailed-document-guide).

---

## Key Terms

| Term | Meaning in This Document |
|:--|:--|
| **DAG** | An acyclic graph representing predecessor-to-successor data dependencies among Tasks |
| **Source / Successor / Sink** | A starting Task / a downstream Task waiting on predecessors / the final Task in a chain |
| **`Data-Ready` / `ALL`** | The state in which all required direct predecessors have completed for the same execution cycle |
| **Execution Candidate vs. Execution Permission** | Satisfying data dependencies (`Data-Ready`) vs. the scheduler permitting actual CPU execution (`Dispatch`) |
| **L1(TT) / L2(CBS)** | Periodic layer executing in reserved time slots / sporadic layer controlled by CPU budget and replenishment rules |
| **TIMPANI-O / N / App** | Graph validation & placement (O) / plan enforcement (N) / actual data publication & completion signaling (Application) |

---

## 1. What Problem Does It Solve?

Workloads such as `Camera & Lidar Acquisition → Sensor Fusion → Collision Decision → Control` form a data pipeline where each stage depends on results from earlier stages.

Driving such a pipeline with fixed timing (Time-Triggered) alone creates two limitations:

- **Unnecessary delay:** When an earlier stage finishes early, the next stage still waits idly until its next reserved time.
- **Premature execution:** When an earlier stage runs late, a successor waking at its fixed slot can read incomplete data.

Data-Driven Workload addresses these constraints according to each Task's execution layer by **making a successor Task an execution candidate only after all required predecessor data is ready**, while delegating actual CPU execution to its existing **L1(TT) or L2(CBS)** rules:

- **Readiness and order protection (both L1 and L2):** A successor Task never executes before every direct predecessor completes, eliminating premature execution on incomplete data when an earlier stage runs late.
- **Layer-specific timing behavior:** An **L1(TT) successor** still waits for its reserved TT slot even when predecessors finish early (preserving TT slot determinism and omitting execution only when data is not ready). An **L2(CBS) successor** becomes Runnable immediately upon `ALL` completion under its existing CBS budget, CPU, and Gap rules, so early predecessor completion can reduce waiting delay for CBS stages.
- **Preserved scheduling rules and data boundary:** Graph roles (`Source`/`Successor`) do not change a Task's L1/L2 layer, `Data-Ready` never bypasses TT slots or CBS budgets, and payload storage, transfer, and ownership remain the application's responsibility.

---

## 2. What Changes from the Existing Design? (Conflicts vs. Supplements)

Rather than rebuilding TIMPANI (`001`, `004`, `007`, `008`, `011`) from scratch, 009 **explicitly overrides only the assumptions that conflict with data pipelines (Conflicts / Overrides)** while **building additively on top of everything else (Supplements / Extensions)**. All items below are ordered from **highest to lowest importance and change volatility (1 → 7)**.

### Change Ranking at a Glance (Highest Importance & Volatility First)

| Rank | Type | Importance / Volatility | Area | Key Change vs. Existing Design |
|:-:|:--|:--:|:--|:--|
| **1** | **Conflict / Override** | Critical / High | Workload & Task classification (`001`, `007`, `008`) | Replaces single-layer-per-workload assumption with per-task L1/L2 mixing inside one chain; supersedes `0 = inherit` with `explicit 0 = L1, absent = inherit` |
| **2** | **Conflict / Override** | Critical / High | Runtime table updates & SHM replacement (`011`) | Rejects Phase 0 runtime updates whenever either active or candidate table has a Pipeline; retires active Pipeline SHM objects instead of resetting counters in place |
| **3** | **Conflict / Override** | High / High | L1 slot ordering & `DATA_FLOW` model (`004`, `007`) | Replaces pure Deadline-Monotonic (DM) order on L1→L1 edges with per-occurrence DAG predecessor-after placement; fixes `DATA_FLOW` as unused/rejected in Phase 0 |
| **4** | **Conflict / Override** | High / Medium–High | L1 waiting, wakeups & permissions (`libttsched`, `Timer Master`) | Gates L1 successors on `Data-Ready`, adds a persistent cursor so L1 sources never miss their first release, and separates writer (`O_RDWR`) from reader (`O_RDONLY`) permissions |
| **5** | **Supplement / Extension** | High / Medium | Shared memory & `libttsched` API (`011`) | Appends Pipeline state behind the existing `011` SHM layout without shifting existing fields; preserves existing API signatures and L1 deadline-miss (`FAULT_DMISS`) reporting |
| **6** | **Supplement / Extension** | Medium / Low–Medium | Offline planning (`Timpani-O`) | Adds DAG validation with failure rollback, separates common dependency metadata from TT/CBS configs, and computes positive hyperperiods for CBS-only chains |
| **7** | **Supplement / Extension** | Medium / Low | Kernel scheduler (`scx_timpani`) & `008` Event boundary | Reuses kernel BPF TT/CBS paths with zero code changes; keeps `008` Event queues and `009` Data-Ready mutually exclusive per L2 Task in Phase 0 |

### 2.1 Parts That Conflict with and Override the Existing Design (Ranks 1–4)

Keeping these prior rules unchanged would make mixed pipelines impossible or introduce deadlocks and premature executions; 009 therefore explicitly supersedes them.

1. **[Rank 1] Single-Layer Workload Assumption → Per-Task L1/L2 Mixing & Replacing `0 = inherit`**
   - **Existing → 009 Change:** Prior designs assumed all Tasks in one workload share one temporal layer (all L1 or all L2), and `008`'s reserved placeholder treated Task class value `0` as "inherit workload default." 009 allows per-task optional overrides so L1(TT) and L2(CBS) Tasks can coexist inside one pipeline: an **explicit `0` (Periodic) selects L1**, while **only an absent field** inherits the workload default.
   - **Why 009 changes it:** Real sensor-fusion pipelines mix periodic sensing/control (L1 TT) with variable-cost processing (L2 CBS). If `0` meant "inherit," there would be no way to mark an L1 Task inside an L2-default workload.

2. **[Rank 2] In-Place Table Updates → Phase 0 Pipeline Update Blocking & Retire-on-Transition**
   - **Existing → 009 Change:** `011` ordinary TT runtime updates overwrite the same `/timpani_ttsched` shared memory object in place and reset counters. In Phase 0, 009 rejects runtime updates whenever **either the active or candidate table contains a Pipeline** (covering addition, replacement, and removal), and when an active Pipeline object is retired or replaced, it preserves the retired object's kicked counter without resetting it to `0` and switches to a brand-new SHM object. *(Ordinary `011` TT updates where neither table has a Pipeline remain unchanged.)*
   - **Why 009 changes it:** Overwriting an active Pipeline in place risks mixing completion signals across generations or causing a waiting Task to miss a wakeup after a counter reset and block indefinitely.

3. **[Rank 3] Pure Deadline-Monotonic (DM) L1 Placement → Per-Occurrence DAG Ordering & Unused `DATA_FLOW`**
   - **Existing → 009 Change:** `Timpani-O` previously ordered all L1 TT slots purely by shortest deadline (DM), and the protocol enum contained an `ExecutionModel.DATA_FLOW` entry that looked like a separate scheduling layer. 009 orders L1→L1 edges by **DAG topological rank and places each successor occurrence after the matching predecessor occurrence completes** (leaving non-DAG L1 Tasks in pure DM order), and fixes `DATA_FLOW` as unused/rejected in Phase 0.
   - **Why 009 changes it:** Pure DM ordering can schedule a downstream L1 slot earlier than its predecessor in the same period, making same-period delivery impossible. Treating `DATA_FLOW` as a separate scheduling layer would break existing L1 TT and L2 CBS timing guarantees instead of reusing them.

4. **[Rank 4] Unconditional Periodic Wakes → `Data-Ready` Gating, Persistent Source Cursor & R/W Permission Split**
   - **Existing → 009 Change:** Previously, `Timer Master` woke L1 Tasks every period unconditionally, apps waited relative to the counter read at call time, and a single read-only (`O_RDONLY`) mapping covered all `libttsched` calls. In 009, L1 successors wake in their TT slot only when `ALL` data is ready (skipping execution when unready), L1 sources use a persistent cursor so the first release right after init is never missed, and producer writes (`O_RDWR`) are separated from read-only consumer waits (`O_RDONLY`).
   - **Why 009 changes it:** Waking an unready L1 successor causes it to read incomplete data, and missing an L1 source's first release stalls the entire chain behind an unconsumed token. Splitting writer and reader permissions allows atomic completion updates without letting untrusted consumers corrupt shared state.

### 2.2 Parts That Preserve and Supplement the Existing Design (Ranks 5–7)

These areas keep existing contracts intact and either extend them additively or reuse them directly.

5. **[Rank 5] Backward Extension of `/timpani_ttsched` SHM & New `libttsched` Pipeline APIs**
   - **Existing → 009 Supplement:** Keeps the entire existing `011` `/timpani_ttsched` prefix (`tasks`, `releases`, protocol version) and existing `ttsched_init()` / `ttsched_wait_next_period()` signatures untouched, appending Pipeline state behind it along with 4 Pipeline APIs. Preserves existing L1 deadline-miss (`FAULT_DMISS`) reporting for L1 successors as well.
   - **Why 009 supplements it:** Maintains full backward compatibility with existing TT workloads and `011` tooling while delivering microsecond-scale completion signaling on real-time paths without gRPC, daemon IPC, or VFS calls.

6. **[Rank 6] DAG Validation, Separated Common Metadata & CBS-Only Hyperperiod in `Timpani-O`**
   - **Existing → 009 Supplement:** Adds upfront DAG validation (rejecting cycles, self-references, and duplicate predecessors) with safe rollback on failure, emits dependency metadata separately from TT/CBS execution configs, and computes a positive hyperperiod (LCM of CBS periods) even for CBS-only pipelines.
   - **Why 009 supplements it:** Blocks invalid graphs before they ever reach real-time nodes and keeps `Timpani-N` focused on fast enforcement without recalculating DAGs or schedulability.

7. **[Rank 7] Zero-Change Kernel BPF (`scx_timpani`) Reuse & `008` Event Boundary**
   - **Existing → 009 Supplement:** Adds zero Data-Driven queues or dependency logic to kernel BPF (`scx_timpani`), reusing existing L1 TT and L2 CBS dispatch paths unchanged. In Phase 0, `008` Event queues and `009` Data-Ready waits are simply kept separate per L2 Task (unified in Phase 1).
   - **Why 009 keeps it unchanged:** Linux `sched_ext` BPF cannot directly wake sleeping threads and application containers must not require `CAP_BPF`. Handling readiness and wakeups in userspace SHM while letting BPF focus strictly on proven TT/CBS execution is the safest path with zero scheduler regression risk.

---

## 3. Core Principle: Separating `Data-Ready` from `Dispatch`

| Activation Model | When a Task Becomes a Candidate | What Grants Final Execution |
|:--|:--|:--|
| **Time-Triggered** | Reserved periodic time | L1 TT slot |
| **Event-Triggered (`008`)** | External event arrival | L2 CBS budget, CPU, and Gap |
| **Data-Triggered (`009`)** | All direct predecessors complete (`ALL`) | The Task's original L1 TT or L2 CBS rules |

### Representative Example: Camera + Lidar Sensor Fusion

```mermaid
flowchart LR
    CAM["Camera<br/>Source"] -->|"Complete"| FUSION["Sensor Fusion<br/>Successor"]
    LIDAR["Lidar<br/>Source"] -->|"Complete"| FUSION
    FUSION -->|"Complete"| PLAN["Collision Decision<br/>Successor / Sink"]
```

- When only the camera completes, sensor fusion continues waiting for lidar.
- Once both camera and lidar complete in the same execution cycle, sensor fusion becomes an **execution candidate**.
- If sensor fusion is L1, it runs in its next allowed TT slot; if L2, it runs under CBS budget and Gap rules.
- When sensor fusion finishes and signals completion, collision decision follows the same rule.

Phase 0 uses **`ALL`** (all direct predecessors required) as its sole trigger mode; `ANY` is reserved for future extension.

### Avoiding Time-Concept Confusion

| Term | Meaning |
|:--|:--|
| **Hyperperiod** | Repeating base period of the L1(TT) slot schedule |
| **Activation Window** | Allowed execution time interval for a Task (Phase 1 onward) |
| **Application Boundary** | Boundary instant where a runtime table update switches from old to new table ([DDR-011](DDR-011-runtime-table-update.md)) |
| **E2E deadline** | Total allowed latency from chain start (Source) to final completion (Sink) (Phase 1 onward) |

---

## 4. Phases (Phase 0 / 1 / 2) and Component Responsibilities

To manage complexity, Data-Driven support is staged across three phases:

| Phase | Core Objective | Key Scope |
|:--|:--|:--|
| **Phase 0 (Current Baseline)** | **Basic chain operation** | Single-node, fixed-table mixed L1/L2 `ALL` chains (`TT→TT`, `TT→CBS`, `CBS→TT`, `CBS→CBS`), pre-rejection of invalid graphs/signals, zero regression on existing TT/CBS and `011` ordinary TT updates |
| **Phase 1** | **Timing, periods & updates** | `Activation Window`, Harmonic multi-period chains, quantitative mixed-DAG `E2E`, runtime updates of Pipeline-containing tables, multi-sink completion ack, and `008` Event/Job integration |
| **Phase 2** | **Fault isolation & recovery** | Missing-input `SKIP`, root-cause `DATA_TIMEOUT`, Sink Fallback, and post-crash/restart state recovery |

### Component Responsibilities

```mermaid
flowchart LR
    P["Pullpiri / Input<br/>Declare DAG & task layers"] --> O["TIMPANI-O<br/>DAG validation & TT/CBS placement"]
    O --> N["TIMPANI-N<br/>Local checks, publication & L1 gate"]
    N --> APP["Application (libttsched)<br/>Write payload, signal & wait"]
    APP --> SCHED["Existing TT/CBS Scheduler (BPF)<br/>Final CPU dispatch"]
```

- **TIMPANI-O (Sole planner):** Rejects invalid graphs (cycles, self-references, duplicate predecessors, capacity violations) up front and deterministically generates TT slots (respecting L1 predecessor order) and CBS allocations. On failure, the committed model remains untouched.
- **TIMPANI-N (Enforcer):** Does not recalculate DAGs or schedulability. Validates local consistency, publishes graph state to shared memory, and enforces the L1 execution gate on the existing `011` resident timer path.
- **Application (`libttsched`):** Writes result data to its own storage and signals completion via shared memory. No gRPC, daemon IPC, or VFS calls are placed on real-time paths.
- **TT/CBS Scheduler (`scx_timpani`):** Reuses existing L1 TT and L2 CBS execution paths unchanged without adding a separate Data-Driven queue.

---

## 5. How Execution Flows Once Data Is Ready

```mermaid
sequenceDiagram
    participant CAM as Camera (Source)
    participant LIDAR as Lidar (Source)
    participant SHM as Shared Memory
    participant FUSION as Sensor Fusion (Successor)
    participant PLAN as Collision Decision (Sink)
    participant SCHED as TT/CBS Scheduler

    CAM->>CAM: Write current-cycle result data
    CAM->>SHM: Mark camera complete
    SHM-->>FUSION: Lidar incomplete — keep waiting

    LIDAR->>LIDAR: Write current-cycle result data
    LIDAR->>SHM: Mark lidar complete
    SHM-->>FUSION: All predecessors complete (ALL) — create 1 candidate
    FUSION->>SCHED: L1 checks TT slot; L2 checks CBS budget & Gap
    SCHED-->>FUSION: Layer-specific execution permission
    FUSION->>FUSION: Process inputs & write result
    FUSION->>SHM: Mark fusion complete
    SHM-->>PLAN: Create next-stage execution candidate
```

Execution proceeds in four steps:

1. **Write Data:** A predecessor Task writes its current-cycle result to application-owned storage first.
2. **Signal Completion:** After writing data, it signals completion via shared memory. Multi-successor delivery validates the full outgoing plan before changing any state so validation errors never leave partial notifications.
3. **Create One Candidate:** Each direct predecessor has an independent completion mark, so an execution candidate is created exactly once only when every predecessor completes for the same execution cycle.
4. **Enforce Layer Gate:** An L1 successor executes in its allowed TT slot; an L2 successor executes under existing CBS budget and Gap rules.

---

## 6. Core Safety Principles and Phase 0 Boundaries

### Core Safety Principles Guaranteed in Phase 0

- **Cycle Identity:** Each Source activation issues and consumes a unique cycle token (`job_token`) once, and `ALL` combines only completions from the same cycle. Duplicate, stale, and future signals are rejected without changing state.
- **Strict Separation of Control Wakes and Data Completion:** Control wakes from table publication, shutdown, or generation switches—as well as spurious wakes—are never consumed as Task execution.
- **Real-Time Path Purity:** Completion signaling and waiting avoid dynamic allocation, blocking locks, gRPC/IPC, and VFS system calls, and serialize publication against real-time writers with bounded drain guards.
- **Zero Regression:** Mixed L1/L2 DAGs within a workload coexist with zero regression on non-DAG TT/CBS workloads and `011` ordinary TT runtime table updates.

### Explicit Phase 0 Exclusions (Not Guaranteed)

- **Payload Byte Integrity:** TIMPANI guarantees `token`, `ALL`, and `dispatch` ordering only. Payload location, format, and overwrite protection remain application contracts observed as PoC diagnostics.
- **Cooperative Execution Only:** Automatic rollback, retry, or quarantine after a Source process crashes mid-commit belongs to Phase 2 recovery.
- **No Late Attach:** Attaching mid-stream to an already active generation is explicitly rejected in Phase 0; chain-level resynchronization belongs to Phase 1/2.
- **Phase Boundaries:** Runtime updates of tables containing a Pipeline (Phase 1) and mixing `008` Event queues with `009` Data-Ready on the same L2 Task (Phase 1) are outside Phase 0.

---

## 7. Phase 0 Verification Objectives and Approval Status

### Verification Objectives

Using the 4-Task sensor-fusion chain (`Camera + Lidar → Sensor Fusion → Collision Decision`) with each node varied between L1(TT) and L2(CBS), Phase 0 verifies all four combinations—**`TT→TT`, `TT→CBS`, `CBS→TT`, and `CBS→CBS`**—against three criteria:

- **Correct Ordering:** Successors execute only after all predecessors complete, obeying their L1 TT or L2 CBS rules.
- **Zero False Execution:** Missing predecessors, duplicate/mismatched cycle tokens, invalid graphs, and control wakes cause `0` erroneous executions.
- **Regression & Determinism:** Existing TT/CBS and `011` ordinary TT updates have `0` regressions, and identical inputs produce identical plans regardless of submission order.

*(Host unit tests and Linux `sched_ext` target tests are reported separately.)*

### Design Approval Status (as of 2026-12-02)

| Decision Area | Status | Summary Direction |
|:--|:--|:--|
| **Declaration Interface (`OI-DD-01`)** | **Phase 0 Design Approved** | Preserves existing `008` field allocations while adding per-task execution-layer override and same-workload DAG predecessor declarations |
| **Shared Memory & API (`OI-DD-02`)** | **Phase 0 Design Approved** | Extends the `011` `/timpani_ttsched` layout backward with single-claim Source activation, read-only Successor wait, and active-generation late-attach rejection *(joint ABI reconciliation deferred to the future `008` SHM v2 PR)* |
| **TT/CBS Execution Connection (`OI-DD-03`)** | **Phase 0 Design Approved** | Integrates with the `011` resident timer path for L1 slot gating and reuses BPF CBS gating for L2 while keeping `008` Event queues separate per Task in Phase 0 |
| **Follow-On Extensions (`OI-DD-04`–`08`)** | **Open (Phase 1/2)** | `Activation Window`, quantitative `E2E`, Pipeline runtime updates, `008` Event/Job integration, `SKIP`/`DATA_TIMEOUT`/recovery |

---

## 8. Detailed Document Guide

| Document | When to Read It |
|:--|:--|
| [REQ-009](REQ-009-data-driven-workload.md) | Overall objectives, Phase 0/1/2 scope, requirements, and acceptance criteria |
| [SRS-009](SRS-009-data-driven-workload.md) | Phase 0 software requirements, verification scenarios (`TC-DD-P0-001`–`006`), and boundary matrix |
| [DDR-009](DDR-009-data-driven-workload.md) | Core architecture decisions (`D-DD-P0-01`–`05`), alternatives, and rationale |
| [HLD-009](HLD-009-data-driven-workload.md) | Component responsibilities and end-to-end execution flow across O, N, App, and BPF |
| [LLD-009](LLD-009-data-driven-workload.md) | `.proto` schemas, shared-memory layouts, CAS algorithms, and Timer Master integration details |
| [OVERVIEW-008](OVERVIEW-008-event-driven-workload-support.md) | Boundary comparison with the Event-Driven model |
| [REQ-011](REQ-011-runtime-table-update.md) / [DDR-011](DDR-011-runtime-table-update.md) | Runtime table update and shared-memory publication stability contracts |

**Recommended Reading Order:** Overview → REQ → DDR → HLD → SRS → LLD
