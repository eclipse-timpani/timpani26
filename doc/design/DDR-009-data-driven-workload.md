<!--
SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
SPDX-License-Identifier: MIT
-->

# DDR-009: Data-Driven Workload — Phase 0 Design Decision Record

**Date:** 2026-10-27
**Last Updated:** 2026-12-02 (Project Leader approved Phase 0 remediation)
**Status:** Phase 0 Design Approved (2026-12-02) — Project Leader approved
`OI-DD-01`/`02`/`03`, 008 field allocation `11/12/13`, `/timpani_ttsched` v2
backward extension (`version = 2U`), and Phase 0 scope; implementation and
target verification are not yet complete.
**Parent Baseline:** [REQ-009](REQ-009-data-driven-workload.md) §1.5, §7.1, §9, [SRS-009](SRS-009-data-driven-workload.md)
**Related Designs:** [HLD-009](HLD-009-data-driven-workload.md), [LLD-009](LLD-009-data-driven-workload.md), [DDR-011](DDR-011-runtime-table-update.md)

---

## 1. Decision Scope and Assumptions

This DDR targets the basic Phase 0 Data-Driven chain on a single node with a fixed `Epoch`/`Hyperperiod`. A Task's execution layer is retained as L1 TT or L2 CBS according to its input `TemporalClass`; it is not determined by its Source/Successor role in the DAG.

| Assumption | Relationship to This DDR |
|:---|:---|
| DAG role and execution layer are independent | `Source`/`Successor` are represented only as common DAG metadata. The TT/CBS scheduling representation is retained as is. |
| O exclusively generates; N does not recalculate | O performs both DAG validation and TT/CBS placement, while N only enforces the received representation and the common ready state. |
| RT path discipline | SHM atomic operations and per-layer adapters operate without allocation, blocking, or gRPC. |
| 011 stable SHM publication | The common Pipeline state is updated only in a stable generation, and a control wake is distinguished from Data-Ready. |

---

## 2. D-DD-P0-01 (Decision 9A) — Backward-Extended Region of `/timpani_ttsched` + `futex` and `scx_timpani` Reuse

```mermaid
flowchart LR
    subgraph Alt1["Not Selected 1: Via Daemon IPC / gRPC"]
        A1["App -> Timpani-N IPC request"] --> A2["Unsuitable for the RT critical path due to hundreds-of-μs latency"]
    end

    subgraph Alt2["Not Selected 2: App -> Direct BPF Map Update"]
        B1["Attempt to insert into DSQ within BPF"] --> B2["sched_ext cannot directly wake a waiting thread + CAP_BPF required"]
    end

    subgraph Dec1["Selected: Common pipeline[] ready + per-layer execution adapter"]
        C1["SHM: packed ready_state ALL CAS<br/>+ dispatch_counter futex"] --> C2["L1 TT adapter: Task TT slot gate"]
        C1 --> C3["L2 CBS adapter: CBS release + budget gate"]
    end
```

- **Decision**:
  - The graph state and atomic consumption of `Data-Ready` are handled commonly in SHM.
  - Execution dispatch is delegated to the Task's layer. In Phase 0, L1 uses the Task's TT slot and L2 uses the CBS CPU/budget/Gap. Window is a Phase 1 extension.
  - Keep the complete current `011` `struct timpani_ttsched_shm` at exactly the same size and offsets: header (including offset 12 `uint32_t version = TIMPANI_TTSCHED_VERSION (2U)`), `tasks[TIMPANI_MAX_TASKS]` (offset `0..783`), and `releases[TIMPANI_MAX_TASKS]` (offset `784..1295`). Append the **40-byte `pipeline_header`** at byte `1296`, followed by `pipeline[TIMPANI_MAX_TASKS]` (full Pipeline ABI `3,640`B; joint vNext ABI/permission alignment with `008` SHM v2 is deferred to the future `008` SHM v2 PR).
  - Each Pipeline slot contains `(workload_id_hash, task_id_hash)` (for internal `Timpani-N` association and diagnostics), `ready_state`, `required_mask`, `dispatch_counter`, trigger/model, and outgoing edges. A Source transitions its 64-bit `ready_state` through `{FREE, PUBLISHED, CLAIMED}` (`HAS_TOKEN` bit 18, state bits 17:16, token bits 63:32) via lock-free 64-bit CAS; a Successor updates the high 32-bit ready sequence and low 16-bit predecessor mask with a single lock-free 64-bit CAS. Only `dispatch_counter` is a futex wait/wake word; the existing `tasks[i].counter` remains in use for TT-period wakes.
  - An L1 Source is stamped by `Timer Master` (`Phase0RtPort::fire()`) immediately before actual activation (`FREE -> PUBLISHED(k)` CAS, preserving `ttsched_shm_publish_release()`); an L2 CBS Source is stamped by an `O_RDWR` event adapter/test generator through `ttsched_release_source()` (`FREE -> PUBLISHED(k)` CAS, rejecting duplicate `EALREADY`, regression/discontinuous `ESTALE`, unconsumed/in-flight `EAGAIN`). The `O_RDWR` Source application destructively claims `k` once via `ttsched_current_job_token(&token)` (`PUBLISHED -> CLAIMED` CAS; `EACCES` on `O_RDONLY`, `EAGAIN` on repeat) and transitions `CLAIMED -> FREE` on successful `ttsched_signal_ready(k)`, without deriving the token from `origin_epoch_ns`/`hyperperiod_us` or the current wall clock. `origin_epoch_ns` and `hyperperiod_us` remain in the 40B header as diagnostic/Phase 1 schedule metadata.
- **Rationale**:
  1. A daemon IPC/gRPC route cannot satisfy the signal-processing requirement of `5 μs` or less (`REQ-DD-P0-N-002`) because of context switching and serialization latency.
  2. Linux `sched_ext` can schedule only threads already in the runnable state (`Runnable`); it cannot directly wake a waiting (`Sleeping`) Successor thread from inside `kernel` BPF and would require the container to have `CAP_BPF` privileges.
  3. The common graph `pipeline[]` has ready/dispatch state independent of the TT `counter`.
  4. The execution layer comes from the Task input, so it is independent of the DAG role.
- **Condition**: Approved by Project Leader on 2026-12-02 (`CON-DD-05`) for Phase 0 design: extension ABI `magic/version/abi_size/instance_id/origin_epoch_ns/hyperperiod_us` (preserving `011` offset-12 `version = 2U`); fixed-size object/replacement lifetime; retention of `void ttsched_init()`, `g_shm_init_errno`, tiered `fstat()`/`mmap(map_size)`, full TLS bulk reset (including `g_late_attach`), and strict pre-activation attach admission (`ENOTSUP` on active-generation late attach across all four Pipeline APIs); RT no-VFS pure-atomic revalidation and 16-byte atomic name comparison (`atomic_name_equals`); completion of normal in-flight drain (`pipeline_commit_alive`); read-only seqlock solely for `ttsched_wait_data()` (`O_RDONLY` supported, `EOVERFLOW` fail-stop before cursor/output update when `cur - token > 1U`, untimed `FUTEX_WAIT` paired with invalidated-old-generation control kick under `tt_handover_gate = 1`); `O_RDWR` guarded destructive `PUBLISHED -> CLAIMED` claim in `ttsched_current_job_token()` and 64-bit lock-free `{FREE, PUBLISHED, CLAIMED}` CAS on the Source (`Timer Master` and L2 `ttsched_release_source()`) plus 64-bit lock-free CAS on the Successor; exact job-token verification and immediate `ESTALE` on generation mismatch; `dispatch_counter`-only futex; token-aware new APIs/`errno`; and the DAC/POSIX ACL permission contract.
- **Permission Boundary**: `O_RDWR` is permission to write the entire `/timpani_ttsched` object. Phase 0 `timpani-pub` is operated with an allowlist of mutually trusted cooperative writers, and untrusted Tasks use only an RO mapping. Isolation against arbitrary slot/header modification within the same writer group and integrity against malicious corruption are outside the guarantees of this ABI and are subjects for a separate capability/mediator design.
- **Not Selected**: Daemon IPC, direct BPF Map manipulation by the application, and forcing the execution class from `Source/Successor`.
- **Traceability**: `REQ-DD-P0-F-006`, `F-007`, `N-001`, `N-002`, `N-004`; `OI-DD-02`.

---

## 3. D-DD-P0-02 (Decision 9B) — Single-CAS Update of the Predecessor Bit and Ready Sequence in `ready_state`

- **Decision**:
  - Assign each direct predecessor of a Successor exactly one distinct bit. The complete incoming-edge OR-union equals that Successor's `required_mask`; the number of incoming edges equals `popcount(required_mask)`; and a zero mask has no incoming edge. O generates this encoding deterministically, and N rejects bit aliasing, a missing required bit, or an extra incoming bit before publication.
  - `signal_ready(job_token)` changes the destination only when `job_token == ready_sequence` and the corresponding predecessor bit is not set. A duplicate `ttsched_release_source(k)` or an active duplicate predecessor bit while the caller still holds valid `CLAIMED`/Successor state returns `EALREADY`; a repeat `signal_ready(k)` from a Source that already transitioned `CLAIMED(k) -> FREE(k)`, or any stale/future token, returns `ESTALE`; neither changes state.
  - Before the first destination CAS, a Source validates and preflights the entire outgoing-edge plan. It checks edge count, index, self/duplicate destination, required-bit membership, trigger mode, execution model, and token/duplicate state of each destination. Preflight failure produces no mutation anywhere in the fan-out. This guarantee is pre-first-CAS validation atomicity, not a transaction that rolls back a process crash between multiple destination CAS operations. Because one Source cannot prove the global union that includes other predecessors, runtime preflight relies on the global bijection check performed at publication. If an identical concurrent call completes the bit/sequence first during CAS retry, it is treated as converged completion rather than a late failure.
  - If the Source process terminates after the first destination CAS, only part of the destination bits can remain. Phase 0 does not recover this as success; it records the chain run as failed or as a test-assumption departure. A commit marker, idempotent retry, and quarantine during a crash are determined by the Phase 2 recovery contract.
  - The `ALL` CAS is a single lock-free 64-bit CAS on `ready_state` that clears the predecessor mask and increments the active token/ready sequence by one. Token and bit checks are repeated after every CAS failure. After all outgoing-edge CAS operations, the CBS `dispatch_counter` update/futex wake is performed, and these operations are serialized against publication-generation transitions by the publication guard.
  - `ttsched_init()` enforces strict Phase 0 attach admission. On a normal startup path where SHM is not yet published (`magic != TIMP`, `version != 2U`, or an odd/zero `generation`) or the slot is absent, it records `g_attached_before_publish = 1` and starts at cursor `0` upon entry into the first valid generation (consistent with the `Timpani-N` `/proc` prerequisite discovery startup order). Attachment to an already stably published SHM is permitted only before any activation (`dispatch_counter == 0 && ready_state == 0`, or Source `HAS_TOKEN == 0`); active-generation late attach is rejected with `ENOTSUP` in Phase 0 (chain-level resynchronization is deferred to Phase 1/2). `ttsched_wait_data()` **consumes sequentially in FIFO order (`token = g_last_dispatch_counter++`)** and classifies `cur - token > 1U` as an explicit Phase 0 precondition violation/fail-stop diagnostic. For L1 Successor targets, `signal_ready()` preflight rejects `counter_ahead(ready_sequence, dispatch_counter)` with `EOVERFLOW` (`pending <= 1` enforcement without requiring SHM writes from `O_RDONLY` Successors). The CBS adapter increments `dispatch_counter` inside the same guard, and the TT adapter increments it only when `Timer Master` (`Phase0RtPort::fire()`) finds pending ready in an allowed slot. In cooperative execution, the same token is never dispatched twice.
- **Rationale**:
  - A mask alone has no cycle identity. Repeated OR of the predecessor bit can retain cycle `N` while a different predecessor later supplies cycle `N+1`, creating `ALL` from mixed payloads.
  - Exact token matching and duplicate-bit rejection distinguish logical instances without adding an SHM field. Including mask reset and sequence increment in one CAS prevents observation of an intermediate state. `dispatch_counter` is the sole wake word, so a ready-only L1 Task is not awakened before its TT slot.
  - Generation verification followed only by CAS cannot prevent a publication/consumption TOCTOU; the guard serializes the complete commit.
  - If mutation occurs as soon as an edge is validated, an invalid later edge leaves partial notification at an earlier Successor. Complete plan prevalidation and deferred wake prevent partial fan-out **caused by a validation/preflight failure**, while per-edge CAS continues to handle concurrent predecessor updates. This does not imply process-crash atomicity.
  - The Phase 1/2 Window and `SKIP` state machines are not implemented in advance.
- **Not Selected**: A design that validates and mutates one edge at a time, tokenless OR of predecessor bits, bit aliasing among incoming predecessors, a required-mask bit without a corresponding incoming edge, simple decrement of a remaining counter, and intervention to reset state at a `Timer Master` period boundary in Phase 0.
- **Traceability**: `REQ-DD-P0-F-005`, `REQ-DD-P0-N-001`.

---

## 4. D-DD-P0-03 — Execution-Layer-Independent DAG and TT/CBS Execution Adapters

- **Decision**:
  - `SchedInfo.temporal_class` remains the workload default. `TaskInfo.temporal_class` is `optional`: an explicit Task value is used when present, and only an absent value inherits the workload default. Therefore explicit `TEMPORAL_PERIODIC = 0` selects L1. This presence-sensitive rule supersedes the 008 P2 placeholder `0 = inherit`; adopting that semantic change is part of `CON-DD-05` approval. The DAG role does not imply a class. A workload groups lifecycle/default classification, and a Task override is the 009 extension that determines each Task's TT/CBS execution layer.
  - A predecessor is transmitted as `TaskReference(workload_id, task_id)`. An empty `workload_id` means the current workload, and Phase 0 permits only references within the same workload. `predecessors` and `trigger_mode=ALL` do not determine the execution layer.
  - O creates the existing `TtSlot` or `CbsConfig` according to the resolved class. Common DAG metadata is separated from the execution representation and transmitted O→N as the `PipelineTaskKey(workload_id_hash, task_id_hash)` pair. The existing `ExecutionModel.DATA_FLOW = 2` in `node_control.proto` remains in the enum to preserve wire compatibility, but Phase 0 fixes its use to unused (O does not publish it; N rejects it with `EINVAL` on reception).
  - A Source may be either L1 TT or L2 CBS. At `start()`, `Timer Master` for an L1 Source fixes a single `base_cycle_start` shared by all CPU threads and stores ordinal state per logical SHM Task index, not per repeated TT occurrence `slot_idx`. Every firing of a Task with `period < H` therefore advances the same `k = 0, 1, 2, ...` stream before the existing `tasks[i].counter` wake. For an L2 CBS Source, without adding an L2 release daemon/IPC to `Timpani-N`, an event adapter/test generator with `O_RDWR` (`timpani-pub`) permission calls `ttsched_release_source(task_name, k)` (with mandatory validation that `execution_model == TIMPANI_EXEC_CBS`), stamps `k`, and then wakes the Task through the existing event path. Both Sources fix the stamped `k` with `ttsched_current_job_token(&token)` immediately after activation and call the same `ttsched_signal_ready(k)` API on completion.
  - `origin_epoch_ns` and `hyperperiod_us` are schedule/diagnostic metadata validated before publication and are not the source from which `job_token` is derived. The Source token authority is `Timer Master` for L1 and the caller of `ttsched_release_source()` for L2.
  - In a lightweight `tm_pipeline_commit_enter()` commit on `Phase0RtPort::fire()`, the L1 Timer Master transitions the Source `ready_state` via 64-bit CAS (`FREE -> PUBLISHED(k)`), increments `src_ordinal[shm_idx]++`, updates `current_slot`, calls `ttsched_shm_publish_release()` (preserving `releases[]` deadline records), and performs the futex wake on `tasks[i].counter`; it releases with `pipeline_commit_exit()` only after successful acquisition. If the Source slot is still `PUBLISHED`/`CLAIMED`, it skips overwriting and logs a Phase 0 overrun/backlog violation. If acquisition fails, the caller performs no release and no wake.
  - The payload is application-owned. `Data-Ready` is not a payload transport or payload byte-integrity guarantee. The Producer calls `signal_ready(k)` only after completely publishing the token-addressed payload, and the ready/CAS and dispatch release-acquire ordering becomes that payload's visibility edge. Payload generation/overwrite checks are PoC application preconditions (`BM-DD-P0-04`), not TIMPANI system guarantees (`AC-DD-P0-01`).
  - A Successor's `ALL` creates only a ready sequence. The actual dispatch gate is opened by the layer-specific adapter.
    - **L1 TT adapter (`Phase0RtPort::fire()`):** Aligned with `DDR-011 Phase 0` (`enable_phase0()` / `phase0::RtSlot` / `WRITER_PENDING` ↔ `tt_handover_gate` joint state machine; `prepare_table()` rejects runtime updates containing `pipeline_tasks` in Phase 0). At the Task's TT slot time, `Phase0RtPort::fire()` first updates `next_tt_start` and then acquires `tm_pipeline_commit_enter` to check `counter_ahead(ready_sequence, dispatch_counter)`. Only when acquisition succeeds and `pending ready` is true does it perform `update_current_slot(slot.cpu, slot.slot_idx)` → `ttsched_shm_publish_pipeline_release(shm_, slot.shm_idx, deadline_ns)` (writing `shm->releases[slot.shm_idx]` seqlock with `counter = next_dispatch` and `CLOCK_TAI` `deadline_ns = target_ns + tai_offset_ns_ + slot.deadline_ns`, then release-storing `pipeline[slot.shm_idx].dispatch_counter = next_dispatch`) → `FUTEX_WAKE(&dispatch_counter, 1)` → `pipeline_commit_exit()`. The L1 Successor's `ttsched_wait_data()` reports completion of the previous dispatched job at entry via `TIMPANI_TT_COMPLETE_OP` (private TLS `&g_job`, `O_RDONLY`-safe, preserving BPF `tt_job_complete` `FAULT_DMISS` with `0` BPF changes) and captures the new `releases[idx].deadline_ns` into `g_job.deadline_ns` on `gap == 1U` dispatch. After successful acquisition with `pending ready == false`, it omits dispatch, leaves `releases[slot.shm_idx]` unchanged, and releases once; after failed acquisition, it omits dispatch and does not release. It never overwrites `SLOT_NONE`.
    - **L2 CBS adapter:** After the Source call completes all outgoing-edge CAS operations, increment the `ALL` destination's `dispatch_counter` by 1 and wake the futex. Actual CPU dispatch is decided by the existing `scx_timpani` CBS DSQ, budget, and Gap gate after the awakened Task becomes Runnable. In Phase 0, mixing `008` Event queue (`ttsched_evt_wait()`) and `009` `ttsched_wait_data()` on the same L2 Task is prohibited (mutually exclusive; 1:1 `(event_seq, job_token)` integration is Phase 1). Per PR `#75`, BPF reports `BUDGET_EXCEED` only (no L2 `DMISS` until `DeadlineMonitor`), rejects `budget_us == 0 || period_us == 0` at apply, and uses `CBS_ACT_TOL_US = 50 µs` (`JOB_FLAG_CARRYOVER`).
  - N does not recalculate the DAG or schedulability and applies only the received metadata and per-layer gates. No Data-Ready dependency calculation or separate Data-Driven DSQ is added to BPF.
- **Rationale**: Separating ready from execution permission prevents early L1 wake while reusing the existing CBS admission, budget, and Gap path for L2. `Timer Master` owns the TT slot and BPF owns execution of a Runnable CBS Task, so responsibility does not overlap.
- **Not Selected**: Inferring a Task class from the presence of `predecessors`, forcing every Successor into either CBS or TT, waking an L1 Successor early with `tasks[i].counter`, or creating a separate Data-Driven DSQ for an L2 Successor.
- **Phase 0 Test Precondition**: A normal test has the L1 Successor's `ALL` ready satisfied once before its TT slot. If there is no ready at the slot, there are `0` wakes; ready that arrives after the slot remains pending until the next TT slot. A backlog of two or more pending items is not a normal Phase 0 acceptance condition. Cross-workload references, `Activation Window`, missed-slot expiry, and `SKIP` are deferred to Phase 1/2.
- **Traceability**: `REQ-DD-P0-F-001`..`F-004`, `F-007`, `N-003` (parents `REQ-DD-001`..`009`, `013`); `OI-DD-01`, `OI-DD-03` *(Phase 1 deferral: `OI-DD-05`)*.

---

## 5. D-DD-P0-04 — Compliance with `DDR-011` Phase 0 Stable Publication (`magic`, Even `generation`) and Separation of the Control Wake

- **Decision**:
  - The Pipeline client retains `void ttsched_init(void)` with `g_shm_init_errno`, full TLS bulk reset, and **tiered `fstat()`/`mmap(map_size)`** (`< 784B` → `EINVAL` no `mmap`; `784..1295B` → `784B`; `1296..3639B` → `1296B` with `g_has_releases = 1`; `>= 3640B` → `3640B` with `g_shm_pipeline_capable = 1`; `unmap_shm()` and `pthread_key` destructor use `g_shm_map_size`). On RT critical paths (`release_source`, `signal_ready`, `wait_data`, `current_job_token`, and `Timer Master`), it does not call `shm_open`/`fstat`/`close`; it verifies ABI, `shm->version == TIMPANI_TTSCHED_VERSION (2U)` (version skew reports once and returns `ENOTSUP`), generation, identity, and replacement/invalidation only with pure userspace atomic loads and `atomic_name_equals`. Once first bound (`g_shm_generation == 0U`), all four Pipeline APIs immediately return `ESTALE` on `gen != g_shm_generation`.
  - The publisher sets `WRITER_PENDING` in `pipeline_header.publication_guard` before closing `DDR-011` `tt_handover_gate` (`kIdle -> kCommitting`), drains `active_count == 0` within `effective_pub_drain_timeout_us(H) = min(5 ms, H/4)` (or `50 ms` Safe Abandonment on shutdown/replacement), and publishes in field-wise release-store order: `magic=0 → pipeline_header.magic=0 → version=2U → odd generation → content update → field-wise pipeline_header release-stores → even generation → shm->magic=valid → WRITER_PENDING=0 → tt_handover_gate=0`.
  - For an in-flight writer already inside `publication_guard`, revalidation before each CAS/wake uses `pipeline_commit_alive()`, excluding `WRITER_PENDING`, so normal drain completes in-flight commit+wake with `0` Lost Wakeup.
  - Safe Abandonment is not fencing that forcibly cancels an active writer; `magic=0` + `unlink` + new-`instance_id` object isolates late operations from the active generation, and old-mapping Consumers stop with `ESTALE`.
  - Write paths (`release_source`, `current_job_token` destructive `PUBLISHED -> CLAIMED` CAS requiring `O_RDWR`, `signal_ready`, and `Timer Master` `tm_pipeline_commit_enter`) serialize under `publication_guard`, calling `pipeline_commit_exit()` exactly once only when acquisition succeeded. `ttsched_wait_data()`, in contrast, uses a **read-only seqlock** that does not write to `publication_guard` or SHM, supporting `O_RDONLY` (`PROT_READ`) mappings without `SIGSEGV` or guard leaks.
  - `ttsched_wait_data()` uses `dispatch_counter` as the sole futex wait/wake word and returns `0` and the corresponding job token only when `counter_ahead(cur, token)` is true and unsigned `(uint32_t)(cur - token) == 1U` (if `> 1U`, it returns `-1` with `errno = EOVERFLOW` without modifying cursor or output). For L1 TT Successors, `ttsched_wait_data()` also preserves the existing `011` deadline-miss reporting path (`TIMPANI_TT_COMPLETE_OP` on private TLS `&g_job` at entry before precheck, plus bounded lock-free `releases[idx]` seqlock capture before cursor/output update on `gap == 1U`). To avoid waking an L1 waiter out-of-slot as Runnable every 5 ms (which would trigger `timpani.bpf.c` TT `enqueue()` / `SCX_KICK_PREEMPT` against CBS), `ttsched_wait_data()` does **not** use a periodic `FUTEX_WAIT` timer timeout (`timeout = NULL`). Instead, initial publication initializes `dispatch_counter = 0` only on a brand-new unpublished `O_CREAT|O_EXCL` object, and **every transition out of an active Pipeline generation** (invalidation, replacement, handover, or shutdown) follows **Retire-on-Transition**: first establish the hold/stop boundary (`tt_handover_gate = 1` for handover/replacement, or scheduler stop/hold for shutdown), write `magic = 0` / `pipeline_header.magic = 0`, and emit an **invalidated-old-generation control kick** (`dispatch_counter` release-increment by `1` followed by `FUTEX_WAKE(..., INT_MAX)`), **permanently preserving the kicked `dispatch_counter` on the retired object without ever resetting it to `0`**, then `shm_unlink()` and create a fresh `O_CREAT|O_EXCL` object (`instance_id` changed, `dispatch_counter = 0`). A waiter that snapshotted `cur` before the transition therefore cannot hit a `0 -> 1 -> 0` ABA reset-before-wait block: it gets `EAGAIN` or an immediate wake, revalidates stable state (`magic`, `version`, `generation`, `instance_id`) first, and stops with `ESTALE` without consuming the control kick as a job or touching `releases[idx]`. Stable-state spurious wakes (`EINTR`/`EAGAIN`) loop safely with `0` executions. *(Ordinary non-Pipeline `011` TT updates continue in-place since no waiter sleeps on `pipeline[].dispatch_counter`; Phase 1 in-place Pipeline updates require a non-resetting wait sequence / `wake_epoch` under `OI-DD-02` re-approval; an abrupt owner crash that records no control transition belongs to Phase 2 recovery.)*
  - **Phase 0:** Apply the guard and read-only seqlock to initial publication, invalidation/shutdown, and serialization of a fixed Pipeline commit, but do not perform normal runtime updates of tables containing a Pipeline. **Phase 1:** Use the same guard for normal-update boundaries and ABI transitions with `min(5 ms, H/4)` drain and a maximum of `2` deferrals. **Phase 2:** Add reclamation rules for state remaining after update failure, rollback, or process restart.
- **Rationale**: Calling `shm_open`/`fstat`/`close` on every RT critical-path invocation would destroy the `signal_ready <= 5 µs` and L1 TT timer-jitter requirements through VFS/inode lock contention. Combining the `live-object fixed size / no-shrink` ownership contract and the `magic=0`/`WRITER_PENDING`/`instance_id` invalidation contract allows replacement and shutdown to be detected safely using only one non-RT `ttsched_init()` `fstat()` and pure atomic loads on the RT path. Separating `wait_data()` into a read-only seqlock also prevents both `SIGSEGV` for an `O_RDONLY` Successor and a permanent guard leak if a Consumer crashes.
- **Traceability**: `REQ-DD-P0-F-005`, `REQ-DD-P0-F-006`, `REQ-DD-P0-N-004`, `OI-DD-02`.

---

## 6. D-DD-P0-05 — Retaining Per-Execution-Layer Placement Policy

- **Phase 0 Decision**: A DAG role does not force a CPU/slot. An L1 Task follows the existing TT slot placement, and an L2 Task follows the existing CBS admission/CPU placement. No separate layer or CPU rule is created for either L1 or L2 merely because the Task is a `Source/Successor`. However, for Phase 0 `L1 → L1` slot placement, apply the sort key `(topo_rank, deadline_us, workload_id, task_id)` and `min_start` based on predecessor completion time so that predecessor completion within the same period (`ASM-DD-03`) is not broken (non-DAG Tasks use `topo_rank == 0`, preserving the existing DM ordering). For a CBS-only Pipeline, guarantee `hyperperiod_us > 0` using the LCM of the CBS periods.
- **CBS Enhancement Possibility**: The existing CBS worst-fit policy may choose a lightly loaded CPU, but this is a CBS placement policy, not a Data-Driven rule applied to all Successors.
- **Phase 1**: Include per-layer slot/Window/Gap, TT preemption, and CBS interference in E2E analysis of a mixed DAG.
- **Phase 2**: Do not automatically migrate during execution. CPU/slot changes are made only when O applies a new table.
- **Traceability**: `REQ-DD-P0-F-002`, `F-007`, `N-003` (parents `REQ-DD-008`, `REQ-DD-009`), `AC-DD-P0-05`; `OI-DD-03` *(Phase 1 deferral: `AC-DD-01`, `OI-DD-05`)*.

---

## 7. Deferrals and Design Review Gates

- **Phase 1**: `Activation Window`, Harmonic periods, `E2E` analysis for mixed L1/L2 DAGs, normal updates, and SHM version management.
- **Phase 2**: `SKIP`, root-cause `DATA_TIMEOUT`, Sink Fallback, and initialization of recovery state common across layers.
- **Phase 0 Review Gates**:
  1. Project Leader approved `OI-DD-01`, `OI-DD-02`, and `OI-DD-03` Phase 0
     design on 2026-12-02; pass all implementation and target verification tests
     prior to code merge.
  2. Represent Source/Successor and L1/L2 independently and connect them to the common SHM graph.
  3. Ensure that an L1 Successor obeys the TT gate and an L2 Successor obeys the CBS gate.
  4. Verify the minimum TT→TT, TT→CBS, CBS→TT, and CBS→CBS combinations.
  5. Verify that duplicate, stale, and future token rejection leaves ready/dispatch state unchanged and produces `0` mixed-cycle executions.
  6. Verify O→N End-to-End operation and existing TT/CBS regressions.
