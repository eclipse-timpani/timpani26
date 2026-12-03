<!--
SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
SPDX-License-Identifier: MIT
-->

# LLD-009: Data-Driven Workload — Phase 0 Low-Level Design

**Date:** 2026-10-27
**Last Updated:** 2026-12-02 (Project Leader approved Phase 0 remediation)
**Status:** Phase 0 Design Approved (2026-12-02) — Project Leader approved
`OI-DD-01`/`02`/`03`, 008 field allocation `11/12/13`, `/timpani_ttsched` v2
backward extension (`version = 2U`), and Phase 0 scope; implementation and
target verification are not yet complete.
**Parent Baseline:** [REQ-009](REQ-009-data-driven-workload.md) §1.5, §6, §7.1, §8.2, [SRS-009](SRS-009-data-driven-workload.md), [HLD-009](HLD-009-data-driven-workload.md)
**Design Decisions:** [DDR-009](DDR-009-data-driven-workload.md) `D-DD-P0-01`..`05`, [DDR-011](DDR-011-runtime-table-update.md) `D-P0-05`, `D-P0-06`

---

## 1. Design Boundary, Pre-Approval Scope, and Existing Integration Points

This document details only the common DAG data structures, ready/dispatch separation, TT/CBS execution adapters, prechecks, and test integration points for Phase 0. Phase 1 Window/mixed-`E2E` support and the Phase 2 `SKIP`/recovery state machine are excluded.

| Existing Integration Point | Phase 0 Detailed Design Intent | Approval / Compatibility Constraint |
|:---|:---|:---|
| `timpani-o/proto/*.proto` | An `optional` Task class override (`protoc >= 3.15`), structured `TaskReference` (`task_id` ↔ `TaskInfo.name`), and common DAG metadata for workload/task hash pairs (`ExecutionModel.DATA_FLOW = 2` is not used) | **`OI-DD-01` approved (2026-12-02; 008 `11/12/13` aligned)** |
| `sample-apps/src/libttsched.h/c` | Offset-12 `version = 2U` alignment, versioned Pipeline extension (`40B` header), tiered `fstat()`/`mmap(map_size)` (`784`/`1296`/`3640`), 64-bit Source `{FREE, PUBLISHED, CLAIMED}` CAS (`O_RDWR` `current_job_token`), packed Successor `ready_state` CAS, L1 `EOVERFLOW` pending check, `ENOTSUP` active-generation late attach, dispatch-only futex, read-only seqlock `wait_data()`, `pipeline_commit_alive`, `atomic_name_equals`, and VFS-free RT validation | **`OI-DD-02` approved (2026-12-02; joint `008` SHM v2 alignment deferred to `008` SHM v2 PR)** |
| `timpani-o/src/schedinfo_service.{h,cpp}` | Explicit-over-inherit resolution of `TaskInfo.temporal_class` in `ConvertToClassifiedTasks()`, safe rollback when `RegenerateAllSchedules()` fails, and Phase 0 rejection in `DDR-011` `phase0_runtime.cpp` whenever either the active or candidate table contains a Pipeline or L2 override (including active Pipeline removal/ordinary-TT replacement) | Preserve the existing API |
| `timpani-o/src/global_scheduler.*` | DAG validation, the CBS-only `hyperperiod_us > 0` guarantee, L1→L1 ordering in `place_tt_slots()` through `(topo_rank, deadline_us, ...)` + `min_start`, and separate graph metadata generation | Preserve the existing API |
| `timpani-n/src/main.cpp` | Local validation and registration of TT/CBS entries with common graph metadata, rejection of `ExecutionModel.DATA_FLOW` (`EINVAL`), routing Pipeline metadata into `phase0::NPrepared` / `TimerMaster::enable_phase0()`, and Phase 0 rejection of runtime updates whenever either the active or candidate table contains a Pipeline (including removal or ordinary-TT replacement) | No per-layer feasibility recalculation |
| `timpani-n/src/timer_master.*`, `phase0_handover.*` | Integration on the `DDR-011 Phase 0` resident RT thread (`enable_phase0()` / `phase0::RtSlot::PipelineRole` / `Phase0RtPort::fire()`, preserving `CON-DD-06` and `ttsched_shm_publish_release()`), joint `WRITER_PENDING` ↔ `tt_handover_gate` state machine, per-logical-Task L1 Source `R-01` CAS ordinal, and L1 Successor `tm_pipeline_commit_enter` `pending` gate (no `SLOT_NONE` overwrite) | No L2 release |
| `timpani-n/src/bpf/timpani.bpf.c` | Reuse the existing `SCHED_TYPE_TT`/`CBS` dispatch gates without change | No separate DSQ |

---

## 2. L-DD-P0-01 — `/timpani_ttsched` Shared-Memory Layout (`libttsched.h`)

Under [DDR-009](DDR-009-data-driven-workload.md) `D-DD-P0-01` and
[DDR-011](DDR-011-runtime-table-update.md) `D-P0-05`, preserve the complete
current legacy layout byte for byte: the existing header and
`tasks[TIMPANI_MAX_TASKS]` (offset `0..783`) plus
`releases[TIMPANI_MAX_TASKS]` (offset `784..1295`). Append a versioned Pipeline
extension header and the `pipeline[TIMPANI_MAX_TASKS]` region at byte `1296`.

```c
#define TIMPANI_TTSCHED_NAME        "/timpani_ttsched"
#define TIMPANI_TTSCHED_TASKS_ONLY_SIZE 784U
#define TIMPANI_TTSCHED_LEGACY_SIZE     1296U
#define TIMPANI_TTSCHED_PREFIX_SIZE     TIMPANI_TTSCHED_LEGACY_SIZE
#define TIMPANI_TTSCHED_PIPELINE_SIZE   3640U
#define TIMPANI_TTSCHED_MAGIC       0x54494D50U /* "TIMP" */
#define TIMPANI_TTSCHED_VERSION     2U          /* DDR-011 even/odd generation protocol version (libttsched.h) */
#define TIMPANI_PIPELINE_MAGIC      0x50495045U /* "PIPE" */
#define TIMPANI_PIPELINE_ABI_VERSION 1U
#define TIMPANI_MAX_TASKS           32
#define TIMPANI_MAX_OUT_EDGES       8

#define TIMPANI_PUB_WRITER_PENDING    0x80000000U
#define TIMPANI_PUB_ACTIVE_MASK       0x7FFFFFFFU
#define TIMPANI_PUB_DRAIN_TIMEOUT_US  5000U /* Normal publication/update drain limit: effective_pub_drain_timeout_us(H) = min(5 ms, H/4) */
#define TIMPANI_PUB_MAX_DEFERS        2U    /* Phase 1+ limit for consecutive drain-timeout deferrals */
#define TIMPANI_PUB_SHUTDOWN_DRAIN_MS 50U   /* Forced-invalidation limit during shutdown/replacement (Safe Abandonment) */

#define TIMPANI_TRIG_ALL 0U /* Sole valid trigger in Phase 0 */
#define TIMPANI_TRIG_ANY 1U /* Reserved extension value for Phase 1+; publication is prohibited in Phase 0 */

#define TIMPANI_READY_MASK             0x0000FFFFULL
#define TIMPANI_SOURCE_STATE_MASK      0x00030000ULL /* Source bits [17:16] */
#define TIMPANI_SOURCE_STATE_FREE      0x00000000ULL
#define TIMPANI_SOURCE_STATE_PUBLISHED 0x00010000ULL
#define TIMPANI_SOURCE_STATE_CLAIMED   0x00020000ULL
#define TIMPANI_SLOT_ACTIVATED         0x00040000ULL /* Bit 18: sticky once activated in this generation (wrap-safe) */
#define TIMPANI_SOURCE_HAS_TOKEN       TIMPANI_SLOT_ACTIVATED /* Source alias for bit 18 */
#define TIMPANI_READY_SEQUENCE_SHIFT   32
#define TIMPANI_READY_SEQUENCE_MASK    0xFFFFFFFFULL

/* Existing slot structure — size (24B) and field offsets remain unchanged */
struct timpani_task_slot {
    char     name[16]; /* Task comm name (PR_SET_NAME, <=15 characters + NUL) */
    uint32_t counter;  /* Timer Master periodic slot firing counter */
    uint32_t _pad;
};

struct timpani_tt_release {
    uint32_t version;
    uint32_t counter;
    uint64_t deadline_ns; /* planned absolute deadline, CLOCK_TAI */
};

struct timpani_out_edge {
    uint16_t dst_slot_idx; /* SHM index of the Successor Task (0..TIMPANI_MAX_TASKS-1) */
    uint16_t bit_idx;      /* Bit position to set in the Successor ready_mask (0..15) */
};

#define TIMPANI_EXEC_TT  0U
#define TIMPANI_EXEC_CBS 1U

struct timpani_pipeline_slot {
    /* Timpani-N records and retains this for TtSlot/CbsConfig join validation and diagnostics.
     * Phase 0 libttsched looks up the slot by the node-unique 1..15B ASCII tasks[i].name. */
    uint64_t workload_id_hash;
    uint64_t task_id_hash;
    uint64_t ready_state;
    /* Successor: [63:32] ready sequence, [31:19] reserved, [18] SLOT_ACTIVATED (sticky wrap-safe),
     * [17:16] reserved, [15:0] ready mask.
     * Source: [63:32] last released/completed token, [18] SLOT_ACTIVATED (HAS_TOKEN),
     * [17:16] state (FREE=0, PUBLISHED=1, CLAIMED=2), [15:0] = 0. */
    uint32_t required_mask;    /* Required predecessor bits (0 for a Source/ordinary Task) */
    uint32_t dispatch_counter; /* Execution count permitted by a TT slot or CBS release (the execution permission); sole futex word */
    uint16_t num_out_edges;
    uint16_t trigger_mode;     /* Phase 0: TIMPANI_TRIG_ALL */
    uint16_t execution_model;  /* TT/CBS; independent of the Source/Successor role */
    uint16_t reserved;
    struct timpani_out_edge out_edges[TIMPANI_MAX_OUT_EDGES];
};

/* Backward-compatible extension header (40B) — placed at byte 1296 */
struct timpani_pipeline_header {
    uint32_t magic;              /* TIMPANI_PIPELINE_MAGIC (0 during invalidation/shutdown) */
    uint16_t abi_version;        /* TIMPANI_PIPELINE_ABI_VERSION */
    uint16_t reserved;
    uint32_t abi_size;           /* Total struct timpani_ttsched_shm size (3640B) */
    uint32_t publication_guard;  /* bit31=writer pending; lower 31 bits=active write-commit count */
    uint64_t instance_id;        /* Unique SHM-object identifier (0 is prohibited; issue a new value on replacement/regeneration) */
    uint64_t origin_epoch_ns;    /* Publisher-recorded diagnostic/Phase 1 epoch metadata (not loaded on the RT fast path or used as the job_token source) */
    uint64_t hyperperiod_us;     /* Publisher-validated (> 0) diagnostic/Phase 1 fixed-schedule hyperperiod (us; not loaded on the RT fast path) */
};

struct timpani_ttsched_shm {
    uint32_t magic;      /* TIMPANI_TTSCHED_MAGIC after stable publication, 0 during publication/shutdown */
    uint32_t n_tasks;    /* Highest occupied slot index + 1 */
    uint32_t generation; /* Odd = publication in progress; even (>0) = stable publication state */
    uint32_t version;    /* TIMPANI_TTSCHED_VERSION (2U) — matches sample-apps/src/libttsched.h */
    struct timpani_task_slot tasks[TIMPANI_MAX_TASKS];
    struct timpani_tt_release releases[TIMPANI_MAX_TASKS];
    struct timpani_pipeline_header pipeline_header;
    struct timpani_pipeline_slot pipeline[TIMPANI_MAX_TASKS];
};

_Static_assert(offsetof(struct timpani_ttsched_shm, version) == 12,
               "align protocol version word with libttsched.h");
_Static_assert(offsetof(struct timpani_ttsched_shm, releases) ==
                   TIMPANI_TTSCHED_TASKS_ONLY_SIZE,
               "preserve the existing release-record offset");
_Static_assert(offsetof(struct timpani_ttsched_shm, pipeline_header) ==
                   TIMPANI_TTSCHED_PREFIX_SIZE,
               "append Pipeline state after the 1296-byte legacy SHM ABI");
_Static_assert(sizeof(struct timpani_pipeline_header) == 40,
               "keep the pipeline slots 8-byte aligned");
_Static_assert(sizeof(struct timpani_pipeline_slot) == 72,
               "keep the Pipeline slot size stable");
_Static_assert(sizeof(struct timpani_pipeline_slot) % sizeof(uint64_t) == 0,
               "pipeline slot must be 64-bit aligned");
_Static_assert(sizeof(struct timpani_ttsched_shm) == TIMPANI_TTSCHED_PIPELINE_SIZE,
               "keep the full Pipeline ABI size stable");
_Static_assert(__atomic_always_lock_free(sizeof(uint64_t), 0),
               "64-bit ready_state atomic access must be lock-free");
```

A new client checks the SHM size with `fstat()` only on the non-RT
initialization path in `void ttsched_init(void)` and maps only the **validated
tier size (`map_size`)** rather than blindly mapping `sizeof(struct
timpani_ttsched_shm)` (preventing `g_has_releases` misdetection or `SIGBUS` on
smaller legacy objects):
- `< 784B` (`TIMPANI_TTSCHED_TASKS_ONLY_SIZE`): do not `mmap()`, record `g_shm_init_errno = EINVAL`; subsequent Pipeline APIs return `EINVAL` and the TT path is not entered.
- `784..1295B`: `map_size = 784`, `g_has_releases = 0`, `g_shm_pipeline_capable = 0` (TT counter wait only; Pipeline APIs return `ENOTSUP`).
- `1296..3639B`: `map_size = 1296`, `g_has_releases = 1`, `g_shm_pipeline_capable = 0` (`releases[32]` preserved; Pipeline APIs return `ENOTSUP`).
- `>= 3640B` (`TIMPANI_TTSCHED_PIPELINE_SIZE`): `map_size = 3640`, `g_has_releases = 1`, `g_shm_pipeline_capable = 1`.
Both `unmap_shm()` and the `pthread_key` destructor call `munmap()` with the saved `g_shm_map_size`.
Only a `3640`-byte mapping with a valid extension enables Pipeline APIs.
Thereafter, the RT critical path (`release_source`, `signal_ready`,
`wait_data`, `current_job_token`) never invokes VFS/fd system calls such as
`shm_open`/`fstat`/`close`; it validates the ABI, generation, identity,
replacement, and invalidation solely through userspace atomic loads
(`g_shm_pipeline_capable`, `shm->magic`, even `generation`,
`pipeline_header.{magic, abi_version, abi_size, instance_id}`, and
`publication_guard`) and a 16-byte atomic name comparison (`atomic_name_equals`).
`origin_epoch_ns` and `hyperperiod_us` are diagnostic/Phase 1 metadata that the
publisher (`Timpani-N`) records in the 40B header after validating
`hyperperiod_us > 0` before publication; the RT fast path performs no
unnecessary additional loads of them.

The live SHM object has a fixed size for its lifetime. Before publishing a
full-layout mapping, `Timpani-N` creates it at the full ABI size (`3,640`B) and
SHALL NOT `ftruncate()` it below that size while clients can map it (the
no-shrink invariant). During replacement or shutdown, it sets `WRITER_PENDING`,
drains active commits (up to `TIMPANI_PUB_SHUTDOWN_DRAIN_MS = 50 ms`),
invalidates the object with `shm->magic = 0` and
`pipeline_header.magic = 0`, invokes `FUTEX_WAKE(..., INT_MAX)` for both
`tasks[i].counter` and `pipeline[i].dispatch_counter` in every slot
(`0..TIMPANI_MAX_TASKS-1`), and then unlinks the old object with
`shm_unlink()` without `ftruncate()` or an in-place overwrite. A new object is
created with `O_CREAT | O_EXCL` and a new `instance_id`. A client retaining the
old mapping immediately detects `magic == 0`, `WRITER_PENDING`, or an
`instance_id` mismatch through atomic loads on its next RT call, returns
`ESTALE`, and reconnects to the new object by invoking `ttsched_init()` again
on the non-RT control path.

The `publication_guard` in the extension header closes the TOCTOU window between a write commit (`ttsched_release_source()`, `ttsched_signal_ready()`, and the `Timer Master` L1 adapter) and a publication-generation transition. The publisher atomically sets `TIMPANI_PUB_WRITER_PENDING` to block new write commits and waits only for a bounded interval (`effective_pub_drain_timeout_us(H) = min(5 ms, H/4)`, or `50 ms` for shutdown/replacement) until the existing active commits reach `0`; it then updates the SHM with `magic = 0` and an odd `generation`. An in-flight writer that has already entered the guard checks `pipeline_commit_alive()` immediately before each CAS/wake while excluding `WRITER_PENDING`, so it can complete commit+wake during a normal drain and then terminate the drain normally through `pipeline_commit_exit()`. In contrast, pure-read consumer APIs that do not write the SHM (`ttsched_wait_data()`, `ttsched_current_job_token()`) use a **read-only seqlock** path that does not write `publication_guard`, allowing them to operate safely on `O_RDONLY` (`PROT_READ`) mappings without `SIGSEGV` or a guard leak caused by a consumer crash.

---

## 3. L-DD-P0-02 — `libttsched` Synchronization and Stable-Publication Checks (`libttsched.c`)

### 3.1 SHM Mapping, Deployment Permission Model, and Public API Contract

- Preserve the existing public APIs: retain the `void ttsched_init(void)` signature and the `O_RDONLY` fallback for the existing TT path, and retain the `int ttsched_wait_next_period(void)` signature and exact behavior for ordinary non-Pipeline TT tasks and 784B/1296B legacy mappings (updating its remapping/shutdown `munmap` size to `g_shm_map_size` and clearing `g_shm_mapping = {NULL, 0}` to prevent a double `munmap`). When `g_shm_pipeline_capable == 1` and the caller's slot is an **L1 Pipeline Source** (`required_mask == 0U && num_out_edges > 0U && execution_model == TIMPANI_EXEC_TT`), `ttsched_wait_next_period()` switches to a **persistent, release-aware Source wait protocol** (`g_last_task_counter` / `g_task_counter_synced`) so that an L1 Source whose first release (`PUBLISHED(0)`, `tasks[idx].counter: 0 -> 1`) occurs between `ttsched_init()` and the first wait immediately consumes the release instead of snapshotting `1` and permanently stalling.
- At the start of `void ttsched_init(void)`, if `g_shm_mapping.addr != NULL` from an existing mapping, call `munmap(g_shm_mapping.addr, g_shm_mapping.size)`, then **bulk-reset the entire TLS cache** (`g_shm`, `g_shm_mapping`, `g_shm_map_size`, `g_shm_pipeline_capable`, `g_has_releases`, `g_shm_writable`, `g_shm_instance_id`, `g_shm_generation`, `g_task_idx`, `g_last_dispatch_counter`, `g_dispatch_counter_synced`, `g_last_task_counter`, `g_task_counter_synced`, `g_has_consumed_token`, `g_consumed_token`, `g_attached_before_publish`, `g_late_attach`, `g_adapter_authorized_mask`, `g_job.deadline_ns = 0`, and `g_shm_init_errno`). The non-RT path then calls `shm_open()` → `fstat()` once to verify the actual object size. If `st_size < TIMPANI_TTSCHED_TASKS_ONLY_SIZE` (784B), record the failure with `close(fd); g_shm_init_errno = EINVAL; errno = EINVAL; return;` (guaranteeing `g_shm_mapping.addr == NULL`). Otherwise map `min(st_size, sizeof(struct timpani_ttsched_shm))` and **immediately `close()` the SHM file descriptor after `mmap()`**. Set `g_has_releases = 1` when `st_size >= TIMPANI_TTSCHED_LEGACY_SIZE` (1296B), and set **`g_shm_pipeline_capable = 1` strictly from the validated mapping size (`st_size >= sizeof(struct timpani_ttsched_shm)`, 3640B)** without requiring the extension ABI to be published yet; publication and extension ABI validity are checked atomically on first RT use via `read_stable_pipeline_gen()`. The 784B and 1296B legacy mappings remain usable by `ttsched_wait_next_period()`, without any Pipeline-extension access.
- A Pipeline-capable `ttsched_init()` (`g_shm_pipeline_capable == 1`) enforces strict Phase 0 attach admission:
  - **Unpublished SHM (`read_stable_pipeline_gen()` fails with `ESTALE`, e.g., `magic == 0`, odd/0 `generation`, `pipeline_header.magic == 0`, or `WRITER_PENDING`):** Keep `g_shm_pipeline_capable = 1`, set `g_shm_generation = 0U`, `g_last_dispatch_counter = 0U`, `g_dispatch_counter_synced = 0`, `g_last_task_counter = 0U`, `g_task_counter_synced = 0`, `g_late_attach = 0`, `g_adapter_authorized_mask = 0U`, and **`g_attached_before_publish = 1`**, so entry into the first valid generation validates the extension ABI atomically and starts at cursor `0`.
  - **Published SHM with version skew or invalid extension ABI (`read_stable_pipeline_gen()` fails with `ENOTSUP`/`EINVAL`):** Keep `g_shm_pipeline_capable = 1`, `g_attached_before_publish = 0`, `g_shm_generation = 0U`; subsequent RT calls immediately re-hit `read_stable_pipeline_gen()` and return the exact `ENOTSUP`/`EINVAL`.
  - **Stable publication exists and caller's own slot `idx >= 0` is present:** Permit attachment only before any activation (`dispatch_counter == 0 && ready_state == 0` for a Successor/Sink; `(ready_state & TIMPANI_SOURCE_HAS_TOKEN) == 0 && tasks[idx].counter == 0` for a Source). If pre-activation succeeds, **immediately bind** `g_shm_generation = gen`, `g_shm_instance_id = inst`, `g_task_idx = idx`, `g_last_dispatch_counter = 0U`, `g_dispatch_counter_synced = 1`, `g_last_task_counter = 0U`, `g_task_counter_synced = 1`, `g_attached_before_publish = 0`, `g_late_attach = 0` in TLS so that a dispatch (`0 -> 1`) before the first `wait_data()` or an L1 Source release (`PUBLISHED(0)`, `tasks[idx].counter: 0 -> 1`) before the first `ttsched_wait_next_period()` still consumes token `0` without stalling or being falsely rejected with `ENOTSUP`. If the slot is already active (`dispatch_counter > 0 || ready_state != 0`, or Source `HAS_TOKEN != 0 || tasks[idx].counter != 0`), set **`g_late_attach = 1`** so all four Pipeline APIs and the L1 Source wait path reject before acquiring `publication_guard` with **`ENOTSUP`** (Phase 0 does not support active-generation late attach; chain-level resynchronization is Phase 1/2).
  - **Stable publication exists and caller has no own slot (`idx < 0`, e.g., external L2 event adapter):** Set `g_shm_generation = 0U`, `g_shm_instance_id = inst`, `g_task_idx = -1`, `g_dispatch_counter_synced = 0`, `g_task_counter_synced = 0`, `g_attached_before_publish = 0`, `g_late_attach = 0`, `g_adapter_authorized_mask = 0U`; `ttsched_release_source()` enforces per-slot late-attach admission before acquiring `publication_guard` via `pipeline_precheck_release_target()` (`0` guard writes) and revalidates inside the guard.
- **Resource release at thread termination**: Connect the thread-local mapping state (`g_shm`, `g_shm_map_size`) to a `pthread_key_create()` destructor registered once per process with `pthread_once`, so worker-thread termination automatically calls `munmap(g_shm, g_shm_map_size)` and prevents VMA/fd leaks from repeated thread creation and termination.
- The RT paths (`ttsched_release_source()`, `ttsched_signal_ready()`, `ttsched_wait_data()`, `ttsched_current_job_token()`, and the L1 Pipeline Source wait path in `ttsched_wait_next_period()`) SHALL NOT call `shm_open`/`fstat`/`close`. Every one of the four Pipeline APIs first calls the common **`pipeline_api_precheck(requires_write)`** helper before acquiring `publication_guard` (after emitting any pending L1 `TIMPANI_TT_COMPLETE_OP` completion on private TLS `&g_job` at `wait_data()` entry), returning `errno = (g_shm_init_errno != 0) ? g_shm_init_errno : ENOTSUP` for `!g_shm`, `errno = ENOTSUP` for `!g_shm_pipeline_capable || g_late_attach`, and `errno = EACCES` for `requires_write && !g_shm_writable` (`0` guard entry, `0` state mutation). In addition, `ttsched_release_source()` calls the read-only seqlock pre-guard target check **`pipeline_precheck_release_target(g_shm, task_name)`** before `pipeline_commit_enter()` so unsupported or already-active target Sources return `ENOTSUP`/`EINVAL`/`ENOENT`/`ESTALE` with `0` `publication_guard` writes, while retaining in-guard revalidation and setting `g_adapter_authorized_mask |= (1U << idx)` only after CAS succeeds. Every write CAS attempt (`release_source`, `current_job_token`, `signal_ready`) verifies `pipeline_commit_alive()` immediately before CAS, and all RT paths validate `WRITER_PENDING` in `publication_guard`, `shm->magic`, **`shm->version == TIMPANI_TTSCHED_VERSION (2U)`** (version skew logs once and returns `ENOTSUP`), an even `generation`, and `pipeline_header.{magic, abi_version, abi_size, instance_id}` through pure atomic loads and `atomic_name_equals`.
- A failed Pipeline call SHALL NOT silently remap/reopen on the RT path or implicitly adopt a new generation different from the bound generation (`g_shm_generation != 0U`). A caller receiving `ESTALE` calls `ttsched_init()` again on its non-RT control path to unmap (`g_shm_map_size`), reset all TLS, and reopen `/timpani_ttsched`.
- **Read-only (`O_RDONLY`) versus write (`O_RDWR`) permissions and the deployment model**:
  - A Pipeline Source (`num_out_edges > 0`), L2 Source event adapter/test generator, or intermediate Successor maps with `O_RDWR` + `PROT_READ|PROT_WRITE`; if write permission is unavailable, it falls back to `O_RDONLY` with `g_shm_writable = 0`.
  - Because `ttsched_current_job_token()` executes a destructive `PUBLISHED -> CLAIMED` CAS on the Source slot's `ready_state` (and every Pipeline Source already requires `O_RDWR` for `ttsched_signal_ready()`), `ttsched_current_job_token()`, `ttsched_signal_ready()`, and `ttsched_release_source()` all require `O_RDWR` and return `EACCES` on an `O_RDONLY` mapping. A read-only Pipeline Successor/Sink calls `ttsched_wait_data()` (read-only seqlock without writing `publication_guard` or SHM), and an ordinary non-Pipeline TT Task uses `ttsched_wait_next_period()`.
  - Only `Timpani-N` owns the SHM create/`ftruncate()`/`shm_unlink()` lifecycle. The standard permission model for production deployment of `/dev/shm/timpani_ttsched` is **owner UID `timpani-n` (`rw-`) plus POSIX ACL/dedicated-group separation (`g:timpani-pub:rw-` for trusted writer containers, `g:timpani-sub:r--` for ordinary TT and read-only Successor/Sink containers, and other `---`)** (or `0660` + RO bind mounts where ACLs are absent). Local regression testing permits `0666`. Joint ABI/permission reconciliation with `008` SHM v2 (`176KB`, `"TIMQ"`, `0666`) is deferred to the future `008` SHM v2 PR.
  - **Phase 0 trust boundary**: Because `O_RDWR`/`PROT_WRITE` maps the entire SHM, members of the `timpani-pub` group can modify the header and other Task slots at the OS level; this group MUST contain only mutually trusted cooperative writers, while untrusted workloads MUST use `timpani-sub` (`O_RDONLY`).
- Public API signatures *(Phase 0 design approved 2026-12-02, `OI-DD-02`)*:
  ```c
  void ttsched_init(void);                            /* Preserve existing signature (failure cause in g_shm_init_errno; tiered mmap) */
  int ttsched_wait_next_period(void);                 /* Existing TT API, unchanged */
  int ttsched_release_source(const char *task_name,
                             uint32_t job_token);     /* L2 CBS Source CAS FREE->PUBLISHED (O_RDWR required) */
  int ttsched_current_job_token(uint32_t *job_token); /* L1/L2 Source destructive CAS PUBLISHED->CLAIMED (O_RDWR required) */
  int ttsched_wait_data(uint32_t *job_token);         /* Successor read-only seqlock FIFO wait (O_RDONLY allowed; ENOTSUP late attach) */
  int ttsched_signal_ready(uint32_t job_token);       /* Commit completion + Source CLAIMED->FREE + L1 EOVERFLOW check (O_RDWR required) */
  ```
- New APIs return `-1` with `errno` on failure: `EACCES` (no write
  permission on `release_source`/`current_job_token`/`signal_ready`);
  `ENOTSUP` (a 784B/1296B legacy mapping, `shm->version != 2U` skew,
  unsupported Pipeline ABI version, or Phase 0 active-generation late
  attach); `EINVAL` (a NULL/invalid argument, `< 784B` init failure, invalid
  extension magic/ABI size, caller-name/slot identity mismatch,
  Source-role/L1 `release_source` misuse, or invalid outgoing-edge metadata);
  `ESTALE` (`magic=0`/`WRITER_PENDING`/`instance_id` change, control wake,
  bound-generation mismatch, regression/discontinuous Source token, completed
  Source repeat `signal_ready(k)` after `CLAIMED(k) -> FREE(k)`, intermediate
  Successor unreleased/future/mismatched token in `signal_ready()`, or
  nonactive Successor token); `EALREADY` (duplicate `release_source(k)` or
  active duplicate predecessor bit while caller holds valid state); `EAGAIN`
  (commit contention, Source unreleased/already claimed, intermediate Successor
  calling `signal_ready()` before any successful `wait_data()`, or
  unconsumed/in-flight Source release); `EOVERFLOW` (L1 Successor target already has `pending >= 1`
  in `signal_ready()` preflight, or `wait_data()` backlog `(uint32_t)(cur - token) > 1U`
  before cursor/output update); and `ENOENT` (absent Task slot).
- **Calling convention for `ttsched_signal_ready()` from a Sink Task**: If a Sink Task with `num_out_edges == 0` conventionally calls `ttsched_signal_ready(job_token)` immediately after completion, return `0` (a safe no-op) after normally validating write permission, SHM ABI/generation, `n_tasks`, and the caller's own slot identity (`atomic_name_equals(tasks[g_task_idx].name, g_my_name)`), without changing any outgoing edge. A Sink mapped as `O_RDONLY`, however, SHALL NOT call `signal_ready()`; if it does, return `EACCES`.
- Before the first `ready_state` modification, `ttsched_signal_ready()` snapshots and validates the entire outgoing-edge list in a bounded stack plan. Validation covers `n_tasks`, `num_out_edges`, `dst_slot_idx`, self/duplicate destinations, `bit_idx`, validity and membership of the lower 16 bits of `required_mask`, `trigger_mode`, `execution_model`, and each destination's token/duplicate-bit state. A failure in any edge returns `-1` with no predecessor mask, dispatch counter, or futex wake changed; the CBS dispatch counter and wake are performed only after all edge CAS operations have completed or have been completed by an identical concurrent call.
- **Common `job_token` domain and calling-time convention**: In Phase 0, `job_token` is the 32-bit logical activation ordinal corresponding to the current `ready_sequence`; it is neither a timestamp nor a Task-local call count. An L1 Source is stamped with a Source-specific activation ordinal `k` (`0, 1, 2, ...`, `+1` per slot firing) for its pipeline cycle after `Timer Master` establishes the single `base_cycle_start` shared by all CPU threads at `start()`. For an L2 CBS Source, an event adapter/test generator with `O_RDWR` (`timpani-pub`) permission stamps `k` through `ttsched_release_source(task_name, k)` (validated as `required_mask == 0 && num_out_edges > 0 && execution_model == TIMPANI_EXEC_CBS`) and then wakes the Task through the existing event path. **Immediately after activation**, each L1/L2 Source in the same fixed-period `H` Pipeline calls `ttsched_current_job_token(&token)` once to read this release snapshot and, after processing completes, passes it to `ttsched_signal_ready(token)` (assuming `wake_delay < Source_period`). The token SHALL NOT be recomputed from `origin_epoch_ns`, `hyperperiod_us`, `CLOCK_REALTIME`, or an app-local counter; calling `current_job_token()` without a release marker returns `EAGAIN` without changing state. A Successor passes the `token` returned in FIFO order by `ttsched_wait_data(&token)` unchanged to the next `ttsched_signal_ready(token)`. Harmonic period-to-token mapping is defined in Phase 1.
- **Application-owned payload contract**:
  - 009/libttsched does not store, copy, or parse the payload and does not own the payload location, data structure, or producer/consumer ownership-acknowledgement API.
  - The Producer SHALL write all final content to the payload slot corresponding to `job_token` and complete any required application memory barriers before calling `ttsched_signal_ready(job_token)`.
  - The release/acquire ordering of the Source/Successor ready CAS and `dispatch_counter` forms a visibility edge for the subsequent `wait_data(token)` or TT/CBS dispatch consumption. The Consumer SHALL NOT read the payload before acquiring the token.
  - The Producer SHALL NOT overwrite the same payload slot until an application-owned acknowledgement/ownership mechanism confirms that every immediate Successor that accepted the token has completed processing it. The Phase 0 PoC uses at least 2 token-addressed slots to reflect the `pending <= 1` assumption.
  - Rejection by `signal_ready()` (`EALREADY`, `ESTALE`, `EINVAL`, and so on) does not approve the new payload. The Producer SHALL isolate the rejected payload so that it cannot overwrite the approved payload for the active token.
  - 009 does not directly validate payload contents, generation agreement, or overwrites. Violation of this application contract is a departure from the Phase 0 test assumptions and a case in which payload correctness is not guaranteed.

### 3.2 Stable-Generation Checks and Detailed Logic for `ttsched_release_source()`, `ttsched_current_job_token()`, `ttsched_signal_ready()`, and `ttsched_wait_data()`

```c
/* Destructor that automatically releases the thread-local SHM mapping at thread termination */
struct ttsched_tls_mapping {
    void*  addr;
    size_t size;
};

static pthread_once_t g_tls_key_once = PTHREAD_ONCE_INIT;
static pthread_key_t  g_tls_unmap_key;

static void ttsched_tls_unmap_dtor(void* arg)
{
    struct ttsched_tls_mapping* m = (struct ttsched_tls_mapping*)arg;
    if (m && m->addr && m->size > 0) {
        munmap(m->addr, m->size);
        m->addr = NULL;
        m->size = 0;
    }
}

static void ttsched_tls_key_init(void)
{
    pthread_key_create(&g_tls_unmap_key, ttsched_tls_unmap_dtor);
}

static __thread volatile struct timpani_ttsched_shm* g_shm = NULL;
static __thread struct ttsched_tls_mapping g_shm_mapping = { NULL, 0 };
static __thread size_t   g_shm_map_size = 0;
static __thread int      g_has_releases = 0;
static __thread int      g_shm_pipeline_capable = 0;
static __thread int      g_shm_writable = 0;
static __thread uint64_t g_shm_instance_id = 0;
static __thread uint32_t g_shm_generation = 0;
static __thread int      g_task_idx = -1;
static __thread char     g_my_name[16] = {};
static __thread int      g_name_cached = 0;
static __thread uint32_t g_last_dispatch_counter = 0;
static __thread int      g_dispatch_counter_synced = 0;
static __thread uint32_t g_last_task_counter = 0;
static __thread int      g_task_counter_synced = 0;
static __thread int      g_has_consumed_token = 0;
static __thread uint32_t g_consumed_token = 0;
static __thread int      g_attached_before_publish = 0;
static __thread int      g_late_attach = 0;
static __thread uint32_t g_adapter_authorized_mask = 0;
static __thread struct timpani_tt_completion g_job = { 0 };
static __thread int      g_shm_init_errno = 0;

/* Note: At entry, void ttsched_init(void) checks whether
 * g_shm_mapping.addr != NULL; if so, it calls
 * munmap(g_shm_mapping.addr, g_shm_mapping.size) and then bulk-resets all TLS
 * (g_shm, g_shm_mapping, g_shm_map_size, g_has_releases,
 * g_shm_pipeline_capable, g_shm_writable, g_shm_instance_id,
 * g_shm_generation, g_task_idx, g_last_dispatch_counter,
 * g_dispatch_counter_synced, g_last_task_counter, g_task_counter_synced,
 * g_has_consumed_token, g_consumed_token, g_attached_before_publish,
 * g_late_attach, g_adapter_authorized_mask, g_job.deadline_ns = 0,
 * g_shm_init_errno).
 * On the non-RT path, shm_open() -> fstat() validates the size once.
 * If st_size < TIMPANI_TTSCHED_TASKS_ONLY_SIZE (784B), perform close(fd);
 * g_shm_init_errno = EINVAL; errno = EINVAL; return;
 * (guaranteeing g_shm_mapping.addr == NULL to prevent a double munmap).
 * Otherwise map min(st_size, sizeof(struct timpani_ttsched_shm)), close fd
 * immediately after mmap(), and register thread-termination release through
 * pthread_once/pthread_setspecific.
 * Derive mapping capabilities strictly from validated size:
 *   g_has_releases         = (g_shm_map_size >= TIMPANI_TTSCHED_LEGACY_SIZE);
 *   g_shm_pipeline_capable = (g_shm_map_size >= sizeof(struct timpani_ttsched_shm));
 * (Do NOT require extension ABI publication at init time; read_stable_pipeline_gen()
 * validates publication/ABI atomically on first RT use.)
 * When g_shm_pipeline_capable == 1, enforce Phase 0 attach admission:
 *  - Case A: SHM unpublished (read_stable_pipeline_gen() fails with ESTALE):
 *    g_shm_generation = 0U; g_last_dispatch_counter = 0U;
 *    g_dispatch_counter_synced = 0; g_last_task_counter = 0U;
 *    g_task_counter_synced = 0; g_attached_before_publish = 1;
 *    g_late_attach = 0; g_adapter_authorized_mask = 0U;
 *  - Case B: published with version skew or bad ABI (ENOTSUP / EINVAL):
 *    keep g_shm_pipeline_capable = 1, g_attached_before_publish = 0;
 *    subsequent RT calls re-validate and return exact ENOTSUP / EINVAL.
 *  - Case C1: stable publication exists and caller's own slot idx >= 0 exists:
 *    check pre-activation under read-only seqlock (Source: !source_has_token(st) &&
 *    tasks_counter == 0U; Successor/Sink: cur == 0U && st == 0ULL).
 *    If pre-active, immediately bind in TLS:
 *      g_shm_generation = gen; g_shm_instance_id = inst; g_task_idx = idx;
 *      g_last_dispatch_counter = 0U; g_dispatch_counter_synced = 1;
 *      g_last_task_counter = 0U; g_task_counter_synced = 1;
 *      g_attached_before_publish = 0; g_late_attach = 0;
 *    (so a dispatch before first wait_data() or an L1 Source release before first
 *    ttsched_wait_next_period() still consumes token 0 without stalling).
 *    Otherwise set g_late_attach = 1 so all 4 Pipeline APIs and L1 Source wait
 *    return ENOTSUP before acquiring publication_guard.
 *  - Case C2: stable publication exists and caller has no own slot (idx < 0,
 *    e.g., external L2 adapter): keep g_shm_generation = 0U,
 *    g_shm_instance_id = inst, g_attached_before_publish = 0,
 *    g_adapter_authorized_mask = 0U; release_source() pre-checks each target slot
 *    before acquiring publication_guard.
 * The existing ttsched_wait_next_period() also uses g_shm_map_size for
 * munmap and updates g_shm_mapping = { NULL, 0 }. */

/* Check stable publication with acquire ordering (valid magic + version == 2U + nonzero even generation) */
static inline int read_stable_gen(const volatile struct timpani_ttsched_shm* shm,
                                  uint32_t* out_gen)
{
    uint32_t magic   = __atomic_load_n(&shm->magic, __ATOMIC_ACQUIRE);
    uint32_t version = __atomic_load_n(&shm->version, __ATOMIC_ACQUIRE);
    uint32_t gen     = __atomic_load_n(&shm->generation, __ATOMIC_ACQUIRE);
    if (magic == TIMPANI_TTSCHED_MAGIC && version != TIMPANI_TTSCHED_VERSION) {
        /* One-shot version-skew diagnostic matching sample-apps/src/libttsched.c */
        errno = ENOTSUP;
        return -1;
    }
    if (magic != TIMPANI_TTSCHED_MAGIC || gen == 0U || (gen & 1U) != 0U) {
        errno = ESTALE;
        return -1;
    }
    *out_gen = gen;
    return 0;
}

/* VFS-free pure atomic validation on the RT path: check ABI, generation, WRITER_PENDING, and instance_id */
static inline int read_stable_pipeline_gen(
    const volatile struct timpani_ttsched_shm* shm,
    uint32_t* out_gen, uint64_t* out_instance_id)
{
    if (!shm) {
        errno = (g_shm_init_errno != 0) ? g_shm_init_errno : ENOTSUP;
        return -1;
    }
    if (!g_shm_pipeline_capable) {
        errno = ENOTSUP;
        return -1;
    }
    uint32_t guard = __atomic_load_n(
        &shm->pipeline_header.publication_guard, __ATOMIC_ACQUIRE);
    if ((guard & TIMPANI_PUB_WRITER_PENDING) != 0U) {
        errno = ESTALE;
        return -1;
    }
    if (read_stable_gen(shm, out_gen) != 0)
        return -1;

    uint32_t pmagic = __atomic_load_n(
        &shm->pipeline_header.magic, __ATOMIC_ACQUIRE);
    if (pmagic == 0U) {
        errno = ESTALE;
        return -1;
    }
    if (pmagic != TIMPANI_PIPELINE_MAGIC) {
        errno = EINVAL;
        return -1;
    }
    if (__atomic_load_n(&shm->pipeline_header.abi_version,
                        __ATOMIC_ACQUIRE) != TIMPANI_PIPELINE_ABI_VERSION) {
        errno = ENOTSUP;
        return -1;
    }
    if (__atomic_load_n(&shm->pipeline_header.abi_size,
                        __ATOMIC_ACQUIRE) != sizeof(*shm)) {
        errno = EINVAL;
        return -1;
    }
    uint64_t inst_id = __atomic_load_n(
        &shm->pipeline_header.instance_id, __ATOMIC_ACQUIRE);
    if (inst_id == 0ULL ||
        (g_shm_instance_id != 0ULL && inst_id != g_shm_instance_id)) {
        errno = ESTALE;
        return -1;
    }
    if (out_instance_id)
        *out_instance_id = inst_id;
    return 0;
}

/* Liveness check exclusively for an in-flight writer that already holds publication_guard.
 * Complete commit+wake during a normal drain (WRITER_PENDING=1), and stop only
 * for Safe Abandonment (magic=0 / pipeline_header.magic=0) or a generation/
 * instance_id change. */
static inline int pipeline_commit_alive(
    const volatile struct timpani_ttsched_shm* shm,
    uint32_t expected_gen, uint64_t expected_inst)
{
    uint32_t magic  = __atomic_load_n(&shm->magic, __ATOMIC_ACQUIRE);
    uint32_t gen    = __atomic_load_n(&shm->generation, __ATOMIC_ACQUIRE);
    uint32_t pmagic = __atomic_load_n(
        &shm->pipeline_header.magic, __ATOMIC_ACQUIRE);
    uint64_t inst   = __atomic_load_n(
        &shm->pipeline_header.instance_id, __ATOMIC_ACQUIRE);
    if (magic != TIMPANI_TTSCHED_MAGIC ||
        pmagic != TIMPANI_PIPELINE_MAGIC ||
        gen != expected_gen || inst != expected_inst) {
        errno = ESTALE;
        return -1;
    }
    return 0;
}

/* Exact, 16-byte NUL-padded atomic name comparison for RT paths. */
static inline int atomic_name_equals(const volatile char slot_name[16],
                                     const char* expected)
{
    char actual[16];
    char wanted[16] = {};
    size_t expected_len = 0U;

    for (size_t i = 0; i < 16; i++) {
        actual[i] = __atomic_load_n(&slot_name[i], __ATOMIC_RELAXED);
    }
    if (!expected)
        return 0;
    while (expected_len < 16U && expected[expected_len] != '\0') {
        expected_len++;
    }
    if (expected_len == 0U || expected_len >= 16U)
        return 0;
    memcpy(wanted, expected, expected_len);
    return memcmp(actual, wanted, sizeof(actual)) == 0;
}

static inline void atomic_name_store(volatile char slot_name[16],
                                     const char* src)
{
    char buf[16] = {};
    if (src) {
        strncpy(buf, src, 15);
    }
    for (size_t i = 0; i < 16; i++) {
        __atomic_store_n(&slot_name[i], buf[i], __ATOMIC_RELAXED);
    }
}

static inline int find_task_slot(
    const volatile struct timpani_ttsched_shm* shm,
    uint32_t n_tasks, const char* name)
{
    if (n_tasks == 0U || n_tasks > TIMPANI_MAX_TASKS)
        return -1;
    for (uint32_t i = 0; i < n_tasks; i++) {
        if (atomic_name_equals(shm->tasks[i].name, name))
            return (int)i;
    }
    return -1;
}

static inline uint32_t ready_sequence(uint64_t state)
{
    return (uint32_t)((state >> TIMPANI_READY_SEQUENCE_SHIFT) &
                      TIMPANI_READY_SEQUENCE_MASK);
}

static inline uint32_t ready_mask(uint64_t state)
{
    return (uint32_t)(state & TIMPANI_READY_MASK);
}

static inline int slot_has_activated(uint64_t state)
{
    return (state & TIMPANI_SLOT_ACTIVATED) != 0ULL;
}

static inline uint64_t make_ready_state(uint32_t sequence, uint32_t mask)
{
    return ((uint64_t)sequence << TIMPANI_READY_SEQUENCE_SHIFT) |
           TIMPANI_SLOT_ACTIVATED |
           (uint64_t)(mask & TIMPANI_READY_MASK);
}

static inline uint64_t source_state_bits(uint64_t state)
{
    return state & TIMPANI_SOURCE_STATE_MASK;
}

static inline int source_has_token(uint64_t state)
{
    return (state & TIMPANI_SOURCE_HAS_TOKEN) != 0ULL;
}

static inline uint64_t make_source_state(uint32_t token, uint64_t state_bits)
{
    return ((uint64_t)token << TIMPANI_READY_SEQUENCE_SHIFT) |
           TIMPANI_SOURCE_HAS_TOKEN |
           (state_bits & TIMPANI_SOURCE_STATE_MASK);
}

static inline int counter_ahead(uint32_t current, uint32_t previous)
{
    return (int32_t)(current - previous) > 0;
}

static inline void pipeline_commit_exit(
    const volatile struct timpani_ttsched_shm* shm)
{
    uint32_t after = __atomic_sub_fetch(
        (uint32_t*)&shm->pipeline_header.publication_guard, 1U,
        __ATOMIC_ACQ_REL);
    if ((after & TIMPANI_PUB_WRITER_PENDING) != 0U &&
        (after & TIMPANI_PUB_ACTIVE_MASK) == 0U) {
        syscall(SYS_futex,
                (uint32_t*)&shm->pipeline_header.publication_guard,
                FUTEX_WAKE, 1, NULL, NULL, 0);
    }
}

/* Common entry precheck for all four Pipeline APIs before publication_guard acquisition */
static inline int pipeline_api_precheck(int requires_write)
{
    if (!g_shm) {
        errno = (g_shm_init_errno != 0) ? g_shm_init_errno : ENOTSUP;
        return -1;
    }
    if (!g_shm_pipeline_capable || g_late_attach) {
        errno = ENOTSUP;
        return -1;
    }
    if (requires_write && !g_shm_writable) {
        errno = EACCES;
        return -1;
    }
    return 0;
}

/* Commit-guard entry for the write paths (release_source, current_job_token, signal_ready; O_RDWR required) */
static inline int pipeline_commit_enter(
    const volatile struct timpani_ttsched_shm* shm,
    uint32_t* out_gen, uint64_t* out_inst)
{
    uint32_t expected_gen;
    uint64_t expected_inst;
    if (read_stable_pipeline_gen(shm, &expected_gen, &expected_inst) != 0)
        return -1;

    uint32_t guard_before = __atomic_fetch_add(
        (uint32_t*)&shm->pipeline_header.publication_guard, 1U,
        __ATOMIC_ACQ_REL);
    if ((guard_before & TIMPANI_PUB_WRITER_PENDING) != 0U) {
        pipeline_commit_exit(shm); /* Prevent a Lost Wakeup */
        errno = ESTALE;
        return -1;
    }
    if ((guard_before & TIMPANI_PUB_ACTIVE_MASK) ==
            TIMPANI_PUB_ACTIVE_MASK) {
        pipeline_commit_exit(shm); /* Prevent a Lost Wakeup */
        errno = EAGAIN;
        return -1;
    }

    uint32_t confirmed_gen;
    uint64_t confirmed_inst;
    if (read_stable_pipeline_gen(shm, &confirmed_gen, &confirmed_inst) != 0) {
        int saved_errno = errno;
        pipeline_commit_exit(shm); /* Prevent a Lost Wakeup */
        errno = saved_errno;
        return -1;
    }
    if (confirmed_gen != expected_gen || confirmed_inst != expected_inst) {
        pipeline_commit_exit(shm); /* Prevent a Lost Wakeup */
        errno = ESTALE;
        return -1;
    }

    *out_gen = expected_gen;
    *out_inst = expected_inst;
    return 0;
}

static inline int is_trigger_satisfied(
    uint32_t mask, uint32_t req_mask, uint16_t mode)
{
    uint32_t ready = mask & TIMPANI_READY_MASK;
    if (req_mask == 0U || (req_mask & ~TIMPANI_READY_MASK) != 0U)
        return 0;
    if (mode == TIMPANI_TRIG_ALL)
        return (ready & req_mask) == req_mask;
    return 0; /* TIMPANI_TRIG_ANY is reserved and rejected in Phase 0. */
}

/* Read-only seqlock target precheck before publication_guard acquisition (0 guard writes).
 * Rejects late-attached active targets (ENOTSUP), non-CBS/L1 targets (EINVAL), absent
 * slots (ENOENT), and generation mismatches (ESTALE) without mutating publication_guard. */
static inline int pipeline_precheck_release_target(
    const volatile struct timpani_ttsched_shm* shm,
    const char* task_name)
{
    uint32_t gen_before, gen_after;
    uint64_t inst_before, inst_after;

    if (read_stable_pipeline_gen(shm, &gen_before, &inst_before) != 0)
        return -1;
    if (g_shm_generation != 0U && gen_before != g_shm_generation) {
        errno = ESTALE;
        return -1;
    }

    uint32_t n_tasks = __atomic_load_n(&shm->n_tasks, __ATOMIC_ACQUIRE);
    if (n_tasks == 0U || n_tasks > TIMPANI_MAX_TASKS) {
        __atomic_thread_fence(__ATOMIC_ACQUIRE);
        if (read_stable_pipeline_gen(shm, &gen_after, &inst_after) != 0 ||
            gen_after != gen_before || inst_after != inst_before) {
            errno = ESTALE;
            return -1;
        }
        errno = EINVAL;
        return -1;
    }

    int idx = find_task_slot(shm, n_tasks, task_name);
    if (idx < 0) {
        __atomic_thread_fence(__ATOMIC_ACQUIRE);
        if (read_stable_pipeline_gen(shm, &gen_after, &inst_after) != 0 ||
            gen_after != gen_before || inst_after != inst_before) {
            errno = ESTALE;
            return -1;
        }
        errno = ENOENT;
        return -1;
    }

    const volatile struct timpani_pipeline_slot* src = &shm->pipeline[idx];
    uint32_t required_mask = __atomic_load_n(&src->required_mask, __ATOMIC_ACQUIRE);
    uint16_t num_out_edges = __atomic_load_n(&src->num_out_edges, __ATOMIC_ACQUIRE);
    uint16_t exec_model    = __atomic_load_n(&src->execution_model, __ATOMIC_ACQUIRE);
    uint64_t old_state     = __atomic_load_n((const uint64_t*)&src->ready_state,
                                             __ATOMIC_ACQUIRE);

    __atomic_thread_fence(__ATOMIC_ACQUIRE);
    if (read_stable_pipeline_gen(shm, &gen_after, &inst_after) != 0 ||
        gen_after != gen_before || inst_after != inst_before) {
        errno = ESTALE;
        return -1;
    }
    if (required_mask != 0U || num_out_edges == 0U ||
        num_out_edges > TIMPANI_MAX_OUT_EDGES ||
        exec_model != TIMPANI_EXEC_CBS) {
        errno = EINVAL;
        return -1;
    }
    uint32_t slot_bit = (1U << (uint32_t)idx);
    if ((g_adapter_authorized_mask & slot_bit) == 0U &&
        !g_attached_before_publish && source_has_token(old_state)) {
        errno = ENOTSUP;
        return -1;
    }
    return 0;
}

/* Stamp exclusively for an L2 CBS Pipeline Source event adapter/test generator (O_RDWR required).
 * Record the activation ordinal in the Source-slot ready_state immediately before the existing event wake. */
int ttsched_release_source(const char* task_name, uint32_t job_token)
{
    if (!task_name || task_name[0] == '\0' || strnlen(task_name, 16) > 15U) {
        errno = EINVAL;
        return -1;
    }
    if (pipeline_api_precheck(1) != 0)
        return -1;
    if (pipeline_precheck_release_target(g_shm, task_name) != 0)
        return -1; /* 0 publication_guard writes on late-attach / invalid target */

    uint32_t gen = 0U;
    uint64_t inst = 0ULL;
    if (pipeline_commit_enter(g_shm, &gen, &inst) != 0)
        return -1;

    int result = -1;
    if (g_shm_instance_id == 0ULL)
        g_shm_instance_id = inst;
    if (g_shm_generation == 0U) {
        g_shm_generation = gen;
        g_task_idx = -1;
    } else if (gen != g_shm_generation) {
        errno = ESTALE;
        goto out;
    }

    uint32_t n_tasks = __atomic_load_n(&g_shm->n_tasks, __ATOMIC_ACQUIRE);
    if (n_tasks == 0U || n_tasks > TIMPANI_MAX_TASKS) {
        errno = EINVAL;
        goto out;
    }

    int idx = find_task_slot(g_shm, n_tasks, task_name);
    if (idx < 0) {
        errno = ENOENT;
        goto out;
    }

    volatile struct timpani_pipeline_slot* src = &g_shm->pipeline[idx];
    uint32_t required_mask = __atomic_load_n(&src->required_mask, __ATOMIC_ACQUIRE);
    uint16_t num_out_edges = __atomic_load_n(&src->num_out_edges, __ATOMIC_ACQUIRE);
    uint16_t exec_model    = __atomic_load_n(&src->execution_model, __ATOMIC_ACQUIRE);
    /* L1 TT Sources are owned by Timer Master, so allow only TIMPANI_EXEC_CBS */
    if (required_mask != 0U || num_out_edges == 0U ||
        num_out_edges > TIMPANI_MAX_OUT_EDGES ||
        exec_model != TIMPANI_EXEC_CBS) {
        errno = EINVAL;
        goto out;
    }

    if (pipeline_commit_alive(g_shm, gen, inst) != 0)
        goto out;

    /* R-01: 64-bit CAS FREE -> PUBLISHED(job_token); reject duplicate/regression/unconsumed */
    uint32_t slot_bit = (1U << (uint32_t)idx);
    uint64_t old_state = __atomic_load_n(
        (const uint64_t*)&src->ready_state, __ATOMIC_ACQUIRE);
    /* Per-slot + bound-generation external-adapter late-attach check before any mutation */
    if ((g_adapter_authorized_mask & slot_bit) == 0U &&
        !g_attached_before_publish && source_has_token(old_state)) {
        errno = ENOTSUP;
        goto out;
    }
    for (;;) {
        if (!source_has_token(old_state)) {
            if (old_state != 0ULL) {
                errno = EINVAL;
                goto out;
            }
            if (job_token != 0U) {
                errno = ESTALE;
                goto out;
            }
        } else {
            uint32_t last_token = ready_sequence(old_state);
            uint64_t st = source_state_bits(old_state);
            if (job_token == last_token) {
                errno = EALREADY;
                goto out;
            }
            if (st != TIMPANI_SOURCE_STATE_FREE) {
                errno = counter_ahead(job_token, last_token) ? EAGAIN : ESTALE;
                goto out;
            }
            if (job_token != last_token + 1U) {
                errno = ESTALE;
                goto out;
            }
        }
        uint64_t next_state =
            make_source_state(job_token, TIMPANI_SOURCE_STATE_PUBLISHED);
        if (__atomic_compare_exchange_n(
                (uint64_t*)&src->ready_state, &old_state, next_state,
                0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
            g_adapter_authorized_mask |= slot_bit; /* Authorize this slot only after CAS succeeds */
            result = 0;
            break;
        }
        if (pipeline_commit_alive(g_shm, gen, inst) != 0)
            goto out;
        if ((g_adapter_authorized_mask & slot_bit) == 0U &&
            !g_attached_before_publish && source_has_token(old_state)) {
            errno = ENOTSUP;
            goto out;
        }
    }

out:
    {
        int saved_errno = result < 0 ? errno : 0;
        pipeline_commit_exit(g_shm);
        if (result < 0)
            errno = saved_errno;
    }
    return result;
}

/* Destructive L1/L2 Source job_token claim — PUBLISHED -> CLAIMED CAS (O_RDWR required, VFS-free) */
int ttsched_current_job_token(uint32_t* job_token)
{
    if (!job_token) {
        errno = EINVAL;
        return -1;
    }
    if (pipeline_api_precheck(1) != 0)
        return -1;

    uint32_t gen = 0U;
    uint64_t inst = 0ULL;
    if (pipeline_commit_enter(g_shm, &gen, &inst) != 0)
        return -1;

    int result = -1;
    if (g_shm_instance_id == 0ULL)
        g_shm_instance_id = inst;
    if (g_shm_generation == 0U) {
        g_shm_generation = gen;
        g_task_idx = -1;
    } else if (gen != g_shm_generation) {
        errno = ESTALE;
        goto out;
    }

    if (!g_name_cached) {
        prctl(PR_GET_NAME, g_my_name, 0, 0, 0);
        g_name_cached = 1;
    }
    uint32_t n_tasks = __atomic_load_n(&g_shm->n_tasks, __ATOMIC_ACQUIRE);
    if (n_tasks == 0U || n_tasks > TIMPANI_MAX_TASKS) {
        errno = EINVAL;
        goto out;
    }
    if (g_task_idx < 0 || (uint32_t)g_task_idx >= n_tasks) {
        g_task_idx = find_task_slot(g_shm, n_tasks, g_my_name);
        if (g_task_idx < 0) {
            errno = ENOENT;
            goto out;
        }
    }
    if (!atomic_name_equals(g_shm->tasks[g_task_idx].name, g_my_name)) {
        errno = EINVAL;
        goto out;
    }

    volatile struct timpani_pipeline_slot* src = &g_shm->pipeline[g_task_idx];
    uint32_t required_mask = __atomic_load_n(&src->required_mask, __ATOMIC_ACQUIRE);
    uint16_t num_out_edges = __atomic_load_n(&src->num_out_edges, __ATOMIC_ACQUIRE);
    if (required_mask != 0U || num_out_edges == 0U ||
        num_out_edges > TIMPANI_MAX_OUT_EDGES) {
        errno = EINVAL;
        goto out;
    }

    uint64_t old_state = __atomic_load_n(
        (const uint64_t*)&src->ready_state, __ATOMIC_ACQUIRE);
    for (;;) {
        if (pipeline_commit_alive(g_shm, gen, inst) != 0)
            goto out; /* Reject already-invalidated/abandoned state before EVERY claim CAS */
        if (!source_has_token(old_state) ||
            source_state_bits(old_state) != TIMPANI_SOURCE_STATE_PUBLISHED) {
            errno = EAGAIN; /* Unreleased (FREE) or already claimed (CLAIMED) */
            goto out;
        }
        uint32_t tok = ready_sequence(old_state);
        if (old_state != make_source_state(tok, TIMPANI_SOURCE_STATE_PUBLISHED)) {
            errno = EINVAL;
            goto out;
        }
        uint64_t next_state =
            make_source_state(tok, TIMPANI_SOURCE_STATE_CLAIMED);
        if (__atomic_compare_exchange_n(
                (uint64_t*)&src->ready_state, &old_state, next_state,
                0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
            *job_token = tok;
            result = 0;
            break;
        }
    }

out:
    {
        int saved_errno = result < 0 ? errno : 0;
        pipeline_commit_exit(g_shm);
        if (result < 0)
            errno = saved_errno;
    }
    return result;
}

/* Read-only seqlock snapshot used only by ttsched_wait_data() (does not write publication_guard) */
static inline int pipeline_read_dispatch_snapshot(
    const volatile struct timpani_ttsched_shm* shm,
    uint32_t* out_gen, uint64_t* out_inst,
    int* out_idx, uint32_t* out_dispatch_counter)
{
    uint32_t gen_before, gen_after;
    uint64_t inst_before, inst_after;

    if (read_stable_pipeline_gen(shm, &gen_before, &inst_before) != 0)
        return -1;

    uint32_t n_tasks = __atomic_load_n(&shm->n_tasks, __ATOMIC_ACQUIRE);
    if (n_tasks == 0U || n_tasks > TIMPANI_MAX_TASKS) {
        __atomic_thread_fence(__ATOMIC_ACQUIRE);
        if (read_stable_pipeline_gen(shm, &gen_after, &inst_after) != 0 ||
            gen_after != gen_before || inst_after != inst_before) {
            errno = ESTALE;
            return -1;
        }
        errno = EINVAL;
        return -1;
    }

    int idx = (gen_before == g_shm_generation &&
               inst_before == g_shm_instance_id)
                  ? g_task_idx
                  : -1;
    if (idx < 0 || (uint32_t)idx >= n_tasks) {
        idx = find_task_slot(shm, n_tasks, g_my_name);
        if (idx < 0) {
            __atomic_thread_fence(__ATOMIC_ACQUIRE);
            if (read_stable_pipeline_gen(shm, &gen_after, &inst_after) != 0 ||
                gen_after != gen_before || inst_after != inst_before) {
                errno = ESTALE;
                return -1;
            }
            errno = ENOENT;
            return -1;
        }
    }
    if (!atomic_name_equals(shm->tasks[idx].name, g_my_name)) {
        __atomic_thread_fence(__ATOMIC_ACQUIRE);
        if (read_stable_pipeline_gen(shm, &gen_after, &inst_after) != 0 ||
            gen_after != gen_before || inst_after != inst_before) {
            errno = ESTALE;
            return -1;
        }
        errno = EINVAL;
        return -1;
    }

    uint32_t cur = __atomic_load_n(
        &shm->pipeline[idx].dispatch_counter, __ATOMIC_ACQUIRE);

    __atomic_thread_fence(__ATOMIC_ACQUIRE);
    if (read_stable_pipeline_gen(shm, &gen_after, &inst_after) != 0)
        return -1;
    if (gen_after != gen_before || inst_after != inst_before) {
        errno = ESTALE;
        return -1;
    }

    *out_gen = gen_before;
    *out_inst = inst_before;
    *out_idx = idx;
    *out_dispatch_counter = cur;
    return 0;
}

/* Bounded lock-free read-only seqlock for L1 Successor deadline (matches expected_counter == token + 1U) */
static inline int pipeline_read_tt_deadline(
    const volatile struct timpani_ttsched_shm* shm,
    uint32_t expected_gen, uint64_t expected_inst,
    int idx, uint32_t expected_counter, uint64_t* out_deadline)
{
    const volatile struct timpani_tt_release* rel = &shm->releases[idx];
    for (int attempt = 0; attempt < 64; ++attempt) {
        uint32_t before  = __atomic_load_n(&rel->version, __ATOMIC_SEQ_CST);
        uint32_t counter = __atomic_load_n(&rel->counter, __ATOMIC_SEQ_CST);
        uint64_t dl      = __atomic_load_n(&rel->deadline_ns, __ATOMIC_SEQ_CST);
        uint32_t after   = __atomic_load_n(&rel->version, __ATOMIC_SEQ_CST);

        uint32_t g2 = 0U;
        uint64_t i2 = 0ULL;
        if (read_stable_pipeline_gen(shm, &g2, &i2) != 0 ||
            g2 != expected_gen || i2 != expected_inst) {
            errno = ESTALE;
            return -1;
        }
        if ((before & 1U) != 0U || before != after)
            continue; /* Writer mid-seqlock; bounded spin (no usleep on RT path) */
        if (before == 0U) {
            errno = ESTALE;
            return -1;
        }
        if (counter != expected_counter) {
            errno = counter_ahead(counter, expected_counter) ? EOVERFLOW : ESTALE;
            return -1;
        }
        *out_deadline = dl;
        return 0;
    }
    errno = EAGAIN;
    return -1;
}

/* Read-only seqlock snapshot for L1 Pipeline Source wait inside ttsched_wait_next_period().
 * Returns 0 for an L1 Pipeline Source, 1 to fall back to the ordinary non-Pipeline TT path,
 * or -1 with errno (ESTALE/ENOTSUP/EINVAL/ENOENT). */
static inline int pipeline_read_source_wait_snapshot(
    const volatile struct timpani_ttsched_shm* shm,
    uint32_t* out_gen, uint64_t* out_inst, int* out_idx,
    uint32_t* out_task_counter, uint64_t* out_ready_state)
{
    uint32_t gen_before, gen_after;
    uint64_t inst_before, inst_after;

    if (read_stable_pipeline_gen(shm, &gen_before, &inst_before) != 0)
        return -1;
    uint32_t n_tasks = __atomic_load_n(&shm->n_tasks, __ATOMIC_ACQUIRE);
    if (n_tasks == 0U || n_tasks > TIMPANI_MAX_TASKS) {
        errno = EINVAL;
        return -1;
    }
    int idx = (gen_before == g_shm_generation &&
               inst_before == g_shm_instance_id)
                  ? g_task_idx
                  : -1;
    if (idx < 0 || (uint32_t)idx >= n_tasks) {
        idx = find_task_slot(shm, n_tasks, g_my_name);
        if (idx < 0) {
            errno = ENOENT;
            return -1;
        }
    }
    if (!atomic_name_equals(shm->tasks[idx].name, g_my_name)) {
        errno = EINVAL;
        return -1;
    }

    const volatile struct timpani_pipeline_slot* slot = &shm->pipeline[idx];
    uint32_t req   = __atomic_load_n(&slot->required_mask, __ATOMIC_ACQUIRE);
    uint16_t edges = __atomic_load_n(&slot->num_out_edges, __ATOMIC_ACQUIRE);
    uint16_t model = __atomic_load_n(&slot->execution_model, __ATOMIC_ACQUIRE);
    uint32_t cur   = __atomic_load_n(&shm->tasks[idx].counter, __ATOMIC_ACQUIRE);
    uint64_t st    = __atomic_load_n((const uint64_t*)&slot->ready_state,
                                     __ATOMIC_ACQUIRE);

    __atomic_thread_fence(__ATOMIC_ACQUIRE);
    if (read_stable_pipeline_gen(shm, &gen_after, &inst_after) != 0 ||
        gen_after != gen_before || inst_after != inst_before) {
        errno = ESTALE;
        return -1;
    }
    if (!(req == 0U && edges > 0U && edges <= TIMPANI_MAX_OUT_EDGES &&
          model == TIMPANI_EXEC_TT)) {
        return 1; /* Ordinary non-Pipeline TT task */
    }

    *out_gen = gen_before;
    *out_inst = inst_before;
    *out_idx = idx;
    *out_task_counter = cur;
    *out_ready_state = st;
    return 0;
}

/* Persistent, release-aware wait protocol invoked by ttsched_wait_next_period() for an L1
 * Pipeline Source (after emitting any pending g_job TIMPANI_TT_COMPLETE_OP completion).
 * Consumes an already-published first release (PUBLISHED(0), tasks[idx].counter: 0 -> 1)
 * without stalling, and pairs untimed FUTEX_WAIT with retired tasks[i].counter++ control kick. */
static int ttsched_wait_l1_source_period(void)
{
    if (g_late_attach) {
        errno = ENOTSUP;
        return -1;
    }
    uint32_t wait_gen = 0U;
    int has_waited = 0;

    for (;;) {
        uint32_t gen = 0U, cur = 0U;
        uint64_t inst = 0ULL, sstate = 0ULL;
        int idx = -1;
        int rc = pipeline_read_source_wait_snapshot(
            g_shm, &gen, &inst, &idx, &cur, &sstate);
        if (rc != 0)
            return rc; /* -1 error (ESTALE/ENOTSUP/...) or 1 fallback to ordinary TT */

        if ((has_waited && gen != wait_gen) ||
            (g_shm_generation != 0U && gen != g_shm_generation)) {
            errno = ESTALE;
            return -1;
        }
        if (g_shm_instance_id == 0ULL)
            g_shm_instance_id = inst;

        if (g_shm_generation == 0U || !g_task_counter_synced) {
            if (!g_attached_before_publish &&
                (cur != 0U || source_has_token(sstate))) {
                g_late_attach = 1;
                errno = ENOTSUP;
                return -1;
            }
            g_shm_generation = gen;
            g_task_idx = idx;
            g_last_task_counter = 0U;
            g_attached_before_publish = 0;
            g_task_counter_synced = 1;
        } else {
            g_task_idx = idx;
        }

        if (counter_ahead(cur, g_last_task_counter)) {
            uint32_t next_expected = g_last_task_counter + 1U;
            uint32_t gap = (uint32_t)(cur - g_last_task_counter);
            if (gap > 1U) {
                errno = EOVERFLOW;
                return -1;
            }
            if (source_has_token(sstate) &&
                source_state_bits(sstate) == TIMPANI_SOURCE_STATE_PUBLISHED) {
                uint64_t deadline = 0ULL;
                if (g_has_releases &&
                    pipeline_read_tt_deadline(
                        g_shm, gen, inst, idx, next_expected, &deadline) != 0) {
                    return -1;
                }
                g_job.deadline_ns = deadline;
                g_last_task_counter = next_expected;
                return 0;
            }
        }

        wait_gen = gen;
        has_waited = 1;
        long frc = syscall(
            SYS_futex, (uint32_t*)&g_shm->tasks[idx].counter,
            FUTEX_WAIT, cur, NULL, NULL, 0);
        if (frc < 0 && errno != EAGAIN && errno != EINTR)
            return -1;
    }
}

/* Successor wait API — supports O_RDONLY (PROT_READ), L1 deadline/completion reporting, and FIFO consumption */
int ttsched_wait_data(uint32_t* job_token)
{
    if (!job_token) {
        errno = EINVAL;
        return -1;
    }
    /* Report completion of the previous dispatched L1 Successor job (O_RDONLY-safe: TLS &g_job)
     * before precheck so a deadline miss on the final job before retire/ESTALE is preserved. */
    if (g_job.deadline_ns) {
        syscall(SYS_futex, &g_job, TIMPANI_TT_COMPLETE_OP, 1, NULL, NULL,
                TIMPANI_TT_COMPLETE_BITSET);
        g_job.deadline_ns = 0;
    }
    if (pipeline_api_precheck(0) != 0)
        return -1;
    if (!g_name_cached) {
        prctl(PR_GET_NAME, g_my_name, 0, 0, 0);
        g_name_cached = 1;
    }

    uint32_t wait_gen = 0U;
    int has_waited = 0;

    for (;;) {
        uint32_t gen = 0U;
        uint64_t inst = 0ULL;
        int idx = -1;
        uint32_t cur = 0U;

        if (pipeline_read_dispatch_snapshot(
                g_shm, &gen, &inst, &idx, &cur) != 0) {
            return -1;
        }

        /* Immediately return ESTALE for a bound-generation mismatch or a generation change while waiting */
        if ((has_waited && gen != wait_gen) ||
            (g_shm_generation != 0U && gen != g_shm_generation)) {
            errno = ESTALE;
            return -1;
        }

        if (g_shm_instance_id == 0ULL)
            g_shm_instance_id = inst;

        /* R-04 Phase 0 attach admission: pre-publication attach or pre-activation
         * (!slot_has_activated(st) && cur == 0 && st == 0; wrap-safe across UINT32_MAX -> 0)
         * starts at cursor 0; active-generation late attach is rejected with ENOTSUP. */
        if (g_shm_generation == 0U || !g_dispatch_counter_synced) {
            uint64_t st = __atomic_load_n(
                (const uint64_t*)&g_shm->pipeline[idx].ready_state,
                __ATOMIC_ACQUIRE);
            if (!g_attached_before_publish &&
                (slot_has_activated(st) || cur != 0U || st != 0ULL)) {
                g_late_attach = 1;
                errno = ENOTSUP;
                return -1;
            }
            g_shm_generation = gen;
            g_task_idx = idx;
            g_last_dispatch_counter = 0U;
            g_attached_before_publish = 0;
            g_dispatch_counter_synced = 1;
        } else {
            g_task_idx = idx;
        }

        if (counter_ahead(cur, g_last_dispatch_counter)) {
            uint32_t token = g_last_dispatch_counter;
            uint32_t gap = (uint32_t)(cur - token);
            /* R-02: reject Phase 0 pending > 1 backlog before mutating cursor/output.
             * Any previous L1 g_job.deadline_ns was already reported and cleared to 0
             * at function entry; on error, cursor, *job_token, SHM, and g_job (relative
             * to post-completion-reporting state g_job.deadline_ns == 0) remain unchanged. */
            if (gap > 1U) {
                errno = EOVERFLOW;
                return -1;
            }
            uint16_t exec_model = __atomic_load_n(
                &g_shm->pipeline[idx].execution_model, __ATOMIC_ACQUIRE);
            uint64_t deadline = 0ULL;
            if (exec_model == TIMPANI_EXEC_TT && g_has_releases) {
                if (pipeline_read_tt_deadline(
                        g_shm, gen, inst, idx, token + 1U, &deadline) != 0) {
                    return -1; /* cursor, *job_token, and post-report g_job remain unchanged */
                }
            }
            g_job.deadline_ns = deadline; /* 0 for L2 CBS; CLOCK_TAI deadline for L1 TT */
            g_last_dispatch_counter = token + 1U;
            g_has_consumed_token = 1;
            g_consumed_token = token;
            *job_token = token;
            return 0;
        }

        wait_gen = gen;
        has_waited = 1;
        /* Untimed FUTEX_WAIT avoids periodic out-of-slot L1 TT wakeups/CBS preemption.
         * Under Retire-on-Transition, active Pipeline objects are never reset in place:
         * every replacement/shutdown writes magic=0 (under tt_handover_gate = 1 or
         * post-stop hold), increments dispatch_counter by 1 as a permanently preserved
         * kicked word, wakes INT_MAX, and unlinks the object. Thus a waiter that
         * snapshotted cur cannot hit a 0 -> 1 -> 0 ABA reset-before-wait block:
         * FUTEX_WAIT exits via EAGAIN or wake, and loop-head revalidation returns
         * ESTALE without interpreting the control kick as execution or reading releases[]. */
        long rc = syscall(
            SYS_futex,
            (uint32_t*)&g_shm->pipeline[idx].dispatch_counter,
            FUTEX_WAIT, cur, NULL, NULL, 0);
        if (rc < 0 && errno != EAGAIN && errno != EINTR) {
            return -1;
        }
    }
}

int ttsched_signal_ready(uint32_t job_token)
{
    uint32_t gen;
    uint64_t inst;
    if (pipeline_api_precheck(1) != 0)
        return -1;
    if (pipeline_commit_enter(g_shm, &gen, &inst) != 0)
        return -1;

    int result = -1;
    if (g_shm_instance_id == 0ULL)
        g_shm_instance_id = inst;

    uint32_t n_tasks = __atomic_load_n(&g_shm->n_tasks, __ATOMIC_ACQUIRE);
    if (n_tasks == 0U || n_tasks > TIMPANI_MAX_TASKS) {
        errno = EINVAL;
        goto out;
    }

    if (!g_name_cached) {
        prctl(PR_GET_NAME, g_my_name, 0, 0, 0);
        g_name_cached = 1;
    }
    /* Allow only the initial binding (g_shm_generation == 0U); return ESTALE immediately on a bound-generation mismatch */
    if (g_shm_generation == 0U) {
        g_shm_generation = gen;
        g_task_idx = -1;
    } else if (gen != g_shm_generation) {
        errno = ESTALE;
        goto out;
    }
    if (g_task_idx < 0 || (uint32_t)g_task_idx >= n_tasks) {
        g_task_idx = find_task_slot(g_shm, n_tasks, g_my_name);
        if (g_task_idx < 0) {
            errno = ENOENT;
            goto out;
        }
    }
    /* Atomically recheck the slot identity (name); the prior n_tasks range check makes this access safe */
    if (!atomic_name_equals(g_shm->tasks[g_task_idx].name, g_my_name)) {
        errno = EINVAL;
        goto out;
    }

    struct signal_edge_plan {
        uint16_t dst_slot_idx;
        uint16_t execution_model;
        uint32_t required_mask;
        uint32_t bit;
        uint64_t old_state;
        int do_wake;
    };

    const volatile struct timpani_pipeline_slot* src =
        &g_shm->pipeline[g_task_idx];
    uint16_t n_edges =
        __atomic_load_n(&src->num_out_edges, __ATOMIC_ACQUIRE);
    if (n_edges > TIMPANI_MAX_OUT_EDGES) {
        errno = EINVAL;
        goto out;
    }
    if (n_edges == 0U) {
        /* Sink Task (num_out_edges == 0): a safe no-op after passing identity and SHM validation */
        result = 0;
        goto out;
    }

    /* R-01: if caller is a Source (required_mask == 0), verify CLAIMED(job_token);
     * if caller is an intermediate Successor (required_mask != 0), verify that
     * job_token matches the token consumed by its successful wait_data() and was
     * actually dispatched on this slot (wrap-safe) before any fan-out mutation. */
    uint32_t src_req = __atomic_load_n(&src->required_mask, __ATOMIC_ACQUIRE);
    int is_source = (src_req == 0U);
    if (is_source) {
        uint64_t sstate = __atomic_load_n(
            (const uint64_t*)&src->ready_state, __ATOMIC_ACQUIRE);
        if (!source_has_token(sstate) ||
            source_state_bits(sstate) == TIMPANI_SOURCE_STATE_PUBLISHED) {
            errno = EAGAIN;
            goto out;
        }
        if (sstate != make_source_state(job_token, TIMPANI_SOURCE_STATE_CLAIMED)) {
            errno = ESTALE;
            goto out;
        }
    } else {
        if (!g_has_consumed_token) {
            errno = EAGAIN; /* Intermediate Successor has not consumed a token via wait_data() */
            goto out;
        }
        uint32_t src_disp = __atomic_load_n(
            &src->dispatch_counter, __ATOMIC_ACQUIRE);
        if (job_token != g_consumed_token ||
            !counter_ahead(src_disp, job_token)) {
            errno = ESTALE; /* Unreleased/future or mismatched token; 0 fan-out mutation */
            goto out;
        }
    }

    struct signal_edge_plan plans[TIMPANI_MAX_OUT_EDGES];

    /* Validate and preflight the complete fan-out before the first modification. */
    for (uint16_t i = 0; i < n_edges; i++) {
        uint16_t dst_idx = src->out_edges[i].dst_slot_idx;
        uint16_t bit_idx = src->out_edges[i].bit_idx;
        if (dst_idx >= TIMPANI_MAX_TASKS || dst_idx >= n_tasks ||
            bit_idx >= 16 || dst_idx == g_task_idx) {
            errno = EINVAL;
            goto out;
        }
        for (uint16_t prior = 0; prior < i; prior++) {
            if (plans[prior].dst_slot_idx == dst_idx) {
                errno = EINVAL;
                goto out;
            }
        }

        volatile struct timpani_pipeline_slot* dst =
            &g_shm->pipeline[dst_idx];
        uint32_t bit = (1U << bit_idx);
        uint32_t req = __atomic_load_n(&dst->required_mask,
                                       __ATOMIC_ACQUIRE);
        uint16_t mode = __atomic_load_n(&dst->trigger_mode,
                                        __ATOMIC_ACQUIRE);
        uint16_t model = __atomic_load_n(&dst->execution_model,
                                         __ATOMIC_ACQUIRE);
        if (mode != TIMPANI_TRIG_ALL || req == 0U ||
            (req & ~TIMPANI_READY_MASK) != 0U ||
            (req & bit) == 0U ||
            (model != TIMPANI_EXEC_TT && model != TIMPANI_EXEC_CBS)) {
            errno = EINVAL;
            goto out;
        }

        uint64_t state = __atomic_load_n(
            (const uint64_t*)&dst->ready_state, __ATOMIC_ACQUIRE);
        if (ready_sequence(state) != job_token) {
            errno = ESTALE;
            goto out;
        }
        if ((ready_mask(state) & bit) != 0U) {
            errno = EALREADY;
            goto out;
        }
        /* R-02: enforce Phase 0 pending <= 1 for L1 Successor targets without RO-Consumer SHM writes. */
        if (model == TIMPANI_EXEC_TT) {
            uint32_t dst_disp = __atomic_load_n(
                &dst->dispatch_counter, __ATOMIC_ACQUIRE);
            if (counter_ahead(ready_sequence(state), dst_disp)) {
                errno = EOVERFLOW;
                goto out;
            }
        }

        plans[i].dst_slot_idx = dst_idx;
        plans[i].execution_model = model;
        plans[i].required_mask = req;
        plans[i].bit = bit;
        plans[i].old_state = state;
        plans[i].do_wake = 0;
    }

    /* Preflight ends here. Phase 0 does not guarantee a crash transaction after
     * the first CAS. An in-flight writer that already holds the guard checks
     * pipeline_commit_alive(), excluding WRITER_PENDING, to complete commit+wake
     * during a normal drain. */
    for (uint16_t i = 0; i < n_edges; i++) {
        volatile struct timpani_pipeline_slot* dst =
            &g_shm->pipeline[plans[i].dst_slot_idx];
        uint64_t old_state = plans[i].old_state;

        while (1) {
            if (pipeline_commit_alive(g_shm, gen, inst) != 0)
                goto out;

            plans[i].do_wake = 0;
            uint32_t sequence = ready_sequence(old_state);
            if (sequence != job_token)
                break; /* No reset is possible under this guard: already committed. */

            uint32_t current_mask = ready_mask(old_state);
            if ((current_mask & plans[i].bit) != 0U)
                break; /* An identical concurrent call set this bit. */

            uint32_t merged = current_mask | plans[i].bit;
            uint64_t next_state = make_ready_state(sequence, merged);
            if (is_trigger_satisfied(
                    merged, plans[i].required_mask, TIMPANI_TRIG_ALL)) {
                next_state = make_ready_state(sequence + 1U, 0U);
                plans[i].do_wake =
                    plans[i].execution_model == TIMPANI_EXEC_CBS;
            }
            if (__atomic_compare_exchange_n(
                    (uint64_t*)&dst->ready_state, &old_state, next_state,
                    0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
                break;
            }
        }
    }

    /* Make wakes observable only after every edge CAS has completed. */
    for (uint16_t i = 0; i < n_edges; i++) {
        if (!plans[i].do_wake)
            continue;
        if (pipeline_commit_alive(g_shm, gen, inst) != 0)
            goto out;
        volatile struct timpani_pipeline_slot* dst =
            &g_shm->pipeline[plans[i].dst_slot_idx];
        __atomic_add_fetch((uint32_t*)&dst->dispatch_counter, 1U,
                           __ATOMIC_RELEASE);
        syscall(SYS_futex, (uint32_t*)&dst->dispatch_counter,
                FUTEX_WAKE, 1, NULL, NULL, 0);
    }
    /* R-01: transition Source slot CLAIMED(job_token) -> FREE(job_token) after all edges succeed. */
    if (is_source) {
        if (pipeline_commit_alive(g_shm, gen, inst) != 0)
            goto out;
        uint64_t claimed =
            make_source_state(job_token, TIMPANI_SOURCE_STATE_CLAIMED);
        uint64_t freed =
            make_source_state(job_token, TIMPANI_SOURCE_STATE_FREE);
        __atomic_compare_exchange_n(
            (uint64_t*)&g_shm->pipeline[g_task_idx].ready_state,
            &claimed, freed, 0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE);
    }
    /* TT target: Timer Master opens dispatch_counter in an allowed slot. */
    result = 0;

out:
    {
        int saved_errno = result < 0 ? errno : 0;
        pipeline_commit_exit(g_shm);
        if (result < 0)
            errno = saved_errno;
    }
    return result;
}
```

- **Summary of the `ttsched_wait_data()` consumer contract**:
  1. A **read-only seqlock** (`pipeline_read_dispatch_snapshot()`) that does not write `publication_guard` verifies that `read_stable_pipeline_gen()` (even `generation > 0`, `magic`, ABI, `instance_id`, and `WRITER_PENDING == 0`) and the 16-byte atomic name comparison (`atomic_name_equals()`, including the preceding `n_tasks` validation) agree before and after the snapshot. It therefore operates on `O_RDONLY` (`PROT_READ`) mappings without `SIGSEGV` or C11 data races, and a consumer crash (`SIGKILL`) cannot permanently occupy `publication_guard`.
  2. `ttsched_init()` derives `g_shm_pipeline_capable` strictly from validated mapping size (`>= 3640B`) and records `g_attached_before_publish = 1` for the normal startup path in which the SHM is not yet published, preserving token `0` from cursor `0` on entry into the first valid generation. If a stable publication already exists and the caller's slot is present, Phase 0 permits attachment only before any activation (`!slot_has_activated(st) && cur == 0 && st == 0`, wrap-safe across 32-bit `UINT32_MAX -> 0` via sticky bit 18 `TIMPANI_SLOT_ACTIVATED`) and immediately binds `(g_shm_generation, g_shm_instance_id, g_task_idx, g_last_dispatch_counter = 0U, g_dispatch_counter_synced = 1)` in TLS so a dispatch occurring between `ttsched_init()` and the first `wait_data()` still consumes token `0`; attaching to an already-active generation sets `g_late_attach = 1` and returns `ENOTSUP` across all four Pipeline APIs before acquiring `publication_guard`. At `wait_data()` entry (after `!job_token` validation and before `pipeline_api_precheck(0)`), any pending `g_job.deadline_ns != 0` emits `TIMPANI_TT_COMPLETE_OP` on private TLS `&g_job` (`O_RDONLY`-safe, preserving BPF `tt_job_complete` `FAULT_DMISS` with `0` BPF changes) and clears `g_job.deadline_ns = 0`. When `counter_ahead(cur, g_last_dispatch_counter)` is true, `wait_data()` first verifies `uint32_t gap = (uint32_t)(cur - token); if (gap > 1U)` and rejects with `-1` / `errno = EOVERFLOW` without modifying `g_last_dispatch_counter`, `*job_token`, SHM, or `g_job` relative to the post-completion-reporting state (`g_job.deadline_ns == 0`, no new deadline recorded). For an L1 TT Successor (`execution_model == TIMPANI_EXEC_TT && g_has_releases`), it then reads `releases[idx].deadline_ns` matching `counter == token + 1U` via `pipeline_read_tt_deadline()` into `g_job.deadline_ns` before committing **FIFO-sequential consumption (`token = g_last_dispatch_counter; g_last_dispatch_counter = token + 1U; g_has_consumed_token = 1; g_consumed_token = token; *job_token = token`)** (recording `g_has_consumed_token`/`g_consumed_token` for intermediate Successor caller-token verification in `ttsched_signal_ready()`, and preventing permanent `ESTALE` deadlock with downstream `ready_sequence`). Chain-level late-attach resynchronization and payload restoration on restart/recovery are Phase 1/2 (`REQ-DD-014`) scope.
  3. When no progress is available, it waits in `PROT_READ` mode using untimed `FUTEX_WAIT(&dispatch_counter, cur, NULL, NULL, 0)` so idle L1 TT waiters incur `0` periodic out-of-slot wakeups or `SCX_KICK_PREEMPT` CBS preemptions (`timpani.bpf.c`). Under **Retire-on-Transition**, an active Pipeline SHM object is never reset to `dispatch_counter = 0` in place: every replacement, handover, or shutdown writes `magic = 0` / `pipeline_header.magic = 0` (under `tt_handover_gate = 1` or after the shutdown hold/stop boundary), emits an **invalidated-old-generation control kick** (`__atomic_add_fetch(&pipeline[i].dispatch_counter, 1U, __ATOMIC_RELEASE)` + `FUTEX_WAKE(..., INT_MAX)`) while permanently preserving the kicked word on the retired object, calls `shm_unlink()`, and creates a fresh `O_CREAT|O_EXCL` object (`instance_id` changed, `dispatch_counter = 0`). Thus a waiter that snapshotted `cur` before the transition cannot hit a `0 -> 1 -> 0` ABA reset-before-wait block: a kick before `FUTEX_WAIT` exits immediately with `EAGAIN`, and a kick after wakes immediately; after `0`, `EAGAIN`, or `EINTR`, the loop head revalidates `magic`/`version`/`generation`/`instance_id` before interpreting any counter change or reading `releases[idx]` and returns `ESTALE` (`0` jobs consumed, `0` `SCX_DSQ_LOCAL_ON`/`SCX_DSQ_GLOBAL` dispatches for controlled handover/retirement wakes under `tt_handover_gate = 1`). An uncontrolled OS signal (`EINTR`) or kernel spurious wakeup while `tt_handover_gate == 0` waits again with `0` job executions in userspace without adding a new BPF gate to suppress kernel `ops.enqueue()`. *(Ordinary non-Pipeline `011` TT updates remain in-place; Phase 1 in-place Pipeline updates require a non-resetting wait sequence / `wake_epoch` under `OI-DD-02` re-approval; abrupt owner crash without control-transition recording belongs to Phase 2 recovery.)*
  4. An L2 CBS Task performs the packed `ready_state` CAS and the `dispatch_counter` increment/futex wake inside the `pipeline_commit_enter()` guard of `ttsched_signal_ready()` (during a normal `WRITER_PENDING=1` drain, it completes commit+wake through `pipeline_commit_alive()`). For an L1 TT Task, `Timer Master` checks `ready_sequence > dispatch_counter` with its internal lightweight guard (`tm_pipeline_commit_enter()`), then performs `update_current_slot()`, calls `ttsched_shm_publish_pipeline_release()` (`releases[idx]` deadline + `dispatch_counter` release-store), and invokes `FUTEX_WAKE` in an allowed slot.

Success from `signal_ready` means that the complete outgoing-edge list passed preflight, the supplied token matched every destination, and every predecessor bit was committed by this call or had already been completed by an identical concurrent call. If a CAS retry sees that the same bit is already set or that the destination sequence has advanced, that edge is treated as converged. Every failure rollback branch in `pipeline_commit_enter()` invokes `pipeline_commit_exit()` to prevent a Lost Wakeup for a publisher waiting for drain. The publication guard keeps static metadata and the generation stable, while the per-edge CAS protects competing predecessor updates. Every static/preflight failure occurs mutation-free before the first CAS, and the CBS `dispatch_counter` and futex wake remain unchanged until all edge CAS operations have completed.

If the Source process terminates after the first destination CAS begins, only some destination bits may remain. Phase 0 does not treat this as an atomic fan-out transaction and does not guarantee automatic rollback, an idempotent retry, or successful quarantine. The affected chain run is recorded as failed/a departure from the test assumptions; commit markers, generation quarantine, and crash recovery are designed in Phase 2 `REQ-DD-014`. `pipeline_commit_enter()` itself does not wait; only the publisher performs a bounded wait for publication.

---

## 4. L-DD-P0-03 — `Timpani-N` Prechecks, Stable Publication, and Timer Discipline

### 4.1 Non-RT Node-Local Suitability Checks (`main.cpp`)

Before applying a table, perform **(a) validation of the O→N wire input** and **(b) self-validation of the N-internal builder invariants immediately before SHM publication (§4.2 step 3)** on the non-RT path. On failure, reject the execution candidate without changing active state.
- **(a) Validate the O→N wire input (`HierarchicalScheduleTable` and `PipelineTaskConfig`):**
  - On receiving `model == ExecutionModel.DATA_FLOW (2)` in `LayerConfig`, immediately reject it as unsupported in Phase 0 with `EINVAL`.
  - Verify `hyperperiod_us > 0`, duplicate `PipelineTaskConfig` keys, predecessor/Successor limits, self-references, duplicate predecessors, and `trigger_mode == PIPELINE_TRIGGER_ALL`.
  - Group TT occurrence records by `(workload_id_hash, task_id_hash)`. A logical L1 Task may have one or more repeated `TtSlot` records on the same assigned CPU when `period < H`; all occurrences must use consistent Task identity and layer. A logical L2 Task maps to one `CbsConfig`.
  - Require every logical Task to map to exactly one execution model and reject a Task that appears in both TT and CBS representations.
  - Validate the representation ranges for TT-entry CPU/slot/timing and CBS-entry CPU/budget/period/deadline.
  - Verify that the Source/Successor role and execution layer are independent and that the class was not forcibly changed.
- **(b) Self-validate N-internal builder invariants (§4.2 step 3):** For `required_mask` and `out_edges` deterministically built from `predecessor_keys`, verify before publication that the upper 16 bits of `required_mask` are 0, `dst != src`, the incoming-bit OR-union equals `required_mask`, and the bijection `incoming_edges == popcount(required_mask)` holds (unit tests validate this through fault injection into the builder output).
- *(N does not recalculate DAG or TT/CBS schedulability.)*

### 4.2 Non-RT Common SHM Graph and Layer Registration

1. The SHM publisher uses the `(workload_id_hash, task_id_hash)` pair from each TT/CBS entry as the canonical key for the common `pipeline[]` index and records that pair in `pipeline[i].{workload_id_hash, task_id_hash}`. This hash pair is **for internal `Timpani-N` join validation and consumption by diagnostic tools**; Phase 0 `libttsched` looks up a slot with `prctl(PR_GET_NAME)` and `tasks[i].name` (node-unique `1..15`-byte ASCII). When recording `tasks[i].name`, `write_tasks_and_pipeline_slots()` uses `atomic_name_store()` (16-byte `__ATOMIC_RELAXED` stores followed by the later `even_gen` `__ATOMIC_RELEASE`) to prevent C11 data races.
2. On a brand-new unpublished `O_CREAT | O_EXCL` SHM object, initialize `workload_id_hash`, `task_id_hash`, `execution_model`, `trigger_mode`, `required_mask`, and `out_edges` for every pipeline slot, and set `ready_state=0`, `dispatch_counter=0`, and `releases[i] = {0, 0, 0}`. Reset every logical Source's `src_ordinal[task_shm_idx]` to `0` for this newly published generation so the initial release and the reset Successor `ready_sequence` start from the same domain. `ready_state=0` for a Source means `HAS_TOKEN=0, state=FREE`; token `k` becomes valid when the release authority transitions `ready_state` via 64-bit CAS to `make_source_state(k, TIMPANI_SOURCE_STATE_PUBLISHED)`. `ready_state=0` for a Successor means active `ready_sequence == 0`. Before publication, the publisher validates `hyperperiod_us > 0`, then records a new `instance_id`, `origin_epoch_ns`, and `hyperperiod_us` in `pipeline_header` as diagnostic/Phase 1 metadata; these values are not used to calculate `job_token` or validate the RT fast path.
3. Immediately before publication, **self-validate the N-internal builder invariants** while constructing and checking the destination-indexed incoming-bit map and slot metadata (`n_tasks`, `dst == src` self-reference, `trigger_mode`, `execution_model`, and contamination of the upper 16 bits of `required_mask`).
   - Traverse the common DAG metadata's predecessor keys and assign a distinct bit position from `0..15` to every immediate predecessor of each Successor. Build `required_mask` from these assignments and create one corresponding `out_edge` for every predecessor.
   - Initialize the fixed arrays `incoming_masks[TIMPANI_MAX_TASKS]` and `incoming_edges[TIMPANI_MAX_TASKS]` to 0. During the complete slot traversal, validate `trigger_mode == TIMPANI_TRIG_ALL`, `execution_model ∈ {TIMPANI_EXEC_TT, TIMPANI_EXEC_CBS}`, and `(required_mask & ~TIMPANI_READY_MASK) == 0U`. During the complete outgoing-edge traversal, validate `dst_slot_idx < n_tasks`, `dst_slot_idx != src` (no self-reference), `bit_idx < 16`, membership in the destination `required_mask`, and absence of a duplicate edge between a Source and destination. Reject the execution candidate as a duplicate incoming-bit assignment if `incoming_masks[dst]` already contains the bit; otherwise set the bit and increment `incoming_edges[dst]`.
   - After traversing every active Source, require `incoming_masks[i] == required_mask[i]` and `incoming_edges[i] == popcount(required_mask[i])` for every active Pipeline slot. Thus, every required bit in `ALL` has exactly one incoming edge and no required bit lacks an edge. Reject bit aliases, an extra required bit, an edge bit outside the required mask, or contamination of the upper 16 bits before publication. A Task with `required_mask == 0` SHALL have `incoming_edges == 0`.

   ```c
   uint32_t incoming_masks[TIMPANI_MAX_TASKS] = {};
   uint16_t incoming_edges[TIMPANI_MAX_TASKS] = {};

   if (n_tasks == 0U || n_tasks > TIMPANI_MAX_TASKS)
       return EINVAL;
   for (uint16_t i = 0; i < n_tasks; i++) {
       if (pipeline[i].trigger_mode != TIMPANI_TRIG_ALL)
           return EINVAL;
       if (pipeline[i].execution_model != TIMPANI_EXEC_TT &&
           pipeline[i].execution_model != TIMPANI_EXEC_CBS)
           return EINVAL;
       if ((pipeline[i].required_mask & ~TIMPANI_READY_MASK) != 0U)
           return EINVAL;
   }
   for (uint16_t src = 0; src < n_tasks; src++) {
       uint16_t n_edges = pipeline[src].num_out_edges;
       if (n_edges > TIMPANI_MAX_OUT_EDGES)
           return EINVAL;
       for (uint16_t edge = 0; edge < n_edges; edge++) {
           uint16_t dst = pipeline[src].out_edges[edge].dst_slot_idx;
           uint16_t bit_idx = pipeline[src].out_edges[edge].bit_idx;

           if (dst >= n_tasks || dst == src || bit_idx >= 16)
               return EINVAL;
           for (uint16_t prior = 0; prior < edge; prior++) {
               if (pipeline[src].out_edges[prior].dst_slot_idx == dst)
                   return EINVAL;
           }
           uint32_t bit = 1U << bit_idx;
           if ((pipeline[dst].required_mask & bit) == 0U ||
               (incoming_masks[dst] & bit) != 0U)
               return EINVAL;
           incoming_masks[dst] |= bit;
           incoming_edges[dst]++;
       }
   }

   for (uint16_t dst = 0; dst < n_tasks; dst++) {
       uint32_t required = pipeline[dst].required_mask;
       if ((required & ~TIMPANI_READY_MASK) != 0U ||
           incoming_masks[dst] != required ||
           incoming_edges[dst] != __builtin_popcount(required))
           return EINVAL;
   }
   ```

   This full-table check is a precondition for N publication. A Source-local plan in RT `signal_ready()` cannot prove global bijection by itself, so it relies on validated immutable metadata for the lifetime of the publication generation.
4. Register TT Tasks with `phase0::NPrepared` / `TimerMaster` (`enable_phase0()` / `apply_phase0_table()`, preserving the existing `TimerMaster::set_schedule_table()` signature untouched per `CON-DD-06`) and CBS Tasks with the existing `CbsConfig`/`CbsState`. `build_context()` populates immutable `PipelineRole` (`kNone` / `kSource` / `kSuccessor`) on each `phase0::RtSlot`, while `prepare_table()` rejects runtime table updates in Phase 0 whenever either the active or candidate table contains a Pipeline (`active_has_pipeline || !candidate.pipeline_tasks.empty()`, including removing an active Pipeline or replacing it with an ordinary TT table; Phase 1 `REQ-DD-016`) and publishes non-Pipeline `011` TT updates (when neither table contains a Pipeline) without regression.
5. **Drain constants and `publication_guard` serialization**:
   Immediately before the actual publication, atomically set `TIMPANI_PUB_WRITER_PENDING` in `pipeline_header.publication_guard` to block new write-commit entries, and wait with `FUTEX_WAIT` for a bounded interval until already-started active commits reach `0`. The normal publication/update drain limit is `min(5 ms, hyperperiod_us / 4)`, applied by the `effective_pub_drain_timeout_us(hyperperiod_us)` helper. The last writer detects `WRITER_PENDING` with `active == 0` in `pipeline_commit_exit()` (including failure-rollback branches) and wakes the guard futex.

   ```c
   static inline uint32_t effective_pub_drain_timeout_us(uint64_t hyperperiod_us)
   {
       uint64_t quarter_hp = hyperperiod_us / 4U;
       if (quarter_hp > 0U && quarter_hp < TIMPANI_PUB_DRAIN_TIMEOUT_US)
           return (uint32_t)quarter_hp;
       return TIMPANI_PUB_DRAIN_TIMEOUT_US;
   }
   ```

   | Constant | Value | Applies To | Action on Timeout |
   |:--|:--:|:--|:--|
   | `TIMPANI_PUB_DRAIN_TIMEOUT_US` | **`5,000 µs` (`5 ms`)**<br/>*(effective: `effective_pub_drain_timeout_us(H) = min(5 ms, H/4)`)* | Normal publication and runtime table updates | Immediately clear `WRITER_PENDING`, then reject or defer application (**in-place overwrite prohibited**) |
   | `TIMPANI_PUB_MAX_DEFERS` | **`2` times** *(Phase 1+)* | Limit on consecutive drain-timeout deferrals | If exceeded, report final update failure (`TableApplied{success=false}`) |
   | `TIMPANI_PUB_SHUTDOWN_DRAIN_MS` | **`50 ms`** | Daemon shutdown, SHM-object replacement, and cleanup of residual SHM at startup | Force invalidation with the **Safe Abandonment** procedure below |

6. **Initial Per-Field Release-Store Publication Order (Fresh Unpublished Object Only — Do Not Reset Active Objects In Place)**:
   Copy-assigning the entire `struct timpani_pipeline_header` would overwrite the `WRITER_PENDING` bit with `0` before validation is complete, allowing a reader to enter an incomplete table. In Phase 0, initializing `dispatch_counter = 0` is permitted **only on a brand-new unpublished `O_CREAT | O_EXCL` object** (where `magic == 0` so no waiter can have snapshotted `cur` or entered `FUTEX_WAIT`; therefore no control kick or ABA reset is possible). Any subsequent replacement, handover, or shutdown of a published Pipeline object MUST follow **Retire-on-Transition** in step 7 (never resetting `dispatch_counter` to `0` on a previously published Pipeline object). Follow the **per-field `__atomic_store_n(..., __ATOMIC_RELEASE)`** order below for initial publication:

   ```c
   /* Brand-new unpublished O_CREAT|O_EXCL SHM object (magic == 0; no waiter in FUTEX_WAIT).
    * TIMPANI_PUB_WRITER_PENDING remains set until publication finishes. */
   __atomic_store_n(&shm->magic, 0U, __ATOMIC_RELEASE);
   __atomic_store_n(&shm->pipeline_header.magic, 0U, __ATOMIC_RELEASE);
   __atomic_store_n(&shm->version, TIMPANI_TTSCHED_VERSION, __ATOMIC_RELEASE);
   __atomic_store_n(&shm->generation, odd_gen, __ATOMIC_RELEASE);

   /* Populate tasks[] (names via atomic_name_store), n_tasks, releases[i]={0,0,0},
    * and pipeline[] (ready_state=0, dispatch_counter=0) on the fresh unpublished object. */
   write_tasks_and_pipeline_slots(shm, candidate);

   /* Record individual pipeline_header fields (do not access publication_guard) */
   __atomic_store_n(&shm->pipeline_header.abi_version,
                    TIMPANI_PIPELINE_ABI_VERSION, __ATOMIC_RELEASE);
   __atomic_store_n(&shm->pipeline_header.reserved, 0U, __ATOMIC_RELEASE);
   __atomic_store_n(&shm->pipeline_header.abi_size,
                    (uint32_t)sizeof(*shm), __ATOMIC_RELEASE);
   __atomic_store_n(&shm->pipeline_header.instance_id,
                    shm_instance_id, __ATOMIC_RELEASE);
   __atomic_store_n(&shm->pipeline_header.origin_epoch_ns,
                    origin_epoch_ns, __ATOMIC_RELEASE);
   __atomic_store_n(&shm->pipeline_header.hyperperiod_us,
                    hyperperiod_us, __ATOMIC_RELEASE);
   __atomic_store_n(&shm->pipeline_header.magic,
                    TIMPANI_PIPELINE_MAGIC, __ATOMIC_RELEASE);

   /* Even generation -> outer magic -> clear WRITER_PENDING last */
   __atomic_store_n(&shm->generation, even_gen, __ATOMIC_RELEASE);
   __atomic_store_n(&shm->magic, TIMPANI_TTSCHED_MAGIC, __ATOMIC_RELEASE);
   __atomic_and_fetch((uint32_t*)&shm->pipeline_header.publication_guard,
                      ~TIMPANI_PUB_WRITER_PENDING, __ATOMIC_RELEASE);
   ```

7. **Retire-on-Transition & Forced Invalidation Procedure (Replacement, Shutdown, and Safe Abandonment)**:
   For **every** transition out of an active Pipeline generation—normal replacement, daemon shutdown, startup cleanup of residual SHM, or forced abandonment when `active_count > 0` remains after `TIMPANI_PUB_SHUTDOWN_DRAIN_MS` (`50 ms`) (e.g., a writer exits with `SIGKILL` between `pipeline_commit_enter` and `exit`; log remaining `active_count` as a warning)—retire the old SHM object in the following exact order:
   1. Establish the scheduler hold/stop boundary (`tt_handover_gate = 1` for replacement/handover, or scheduler stop/hold for daemon shutdown) and, while **retaining** `TIMPANI_PUB_WRITER_PENDING`, store `shm->magic = 0` and `shm->pipeline_header.magic = 0` (`__ATOMIC_RELEASE`).
   2. **Never perform** `ftruncate()`, an in-place `pipeline[]` metadata overwrite, or a **`dispatch_counter = 0` / `tasks[].counter = 0` reset** on the retired SHM object (preventing `SIGBUS`, state corruption, and `0 -> 1 -> 0` ABA reset-before-wait blocking for surviving Successor and L1 Source waiters).
   3. Perform an **invalidated-old-generation control kick** on every slot (`for (uint32_t i = 0; i < TIMPANI_MAX_TASKS; i++)`): atomically increment **both** `pipeline[i].dispatch_counter` and `tasks[i].counter` by `1U` (`__ATOMIC_RELEASE`) as permanently preserved wake-only kicks (never reset to `0`, and never interpreted as execution because `magic == 0` fails stable-state validation first), call `FUTEX_WAKE(..., INT_MAX)` on **both** `pipeline[i].dispatch_counter` and `tasks[i].counter`, and then reclaim only the name namespace with `shm_unlink(TIMPANI_TTSCHED_NAME)`. On replacement/restart, create a brand-new 3640B SHM object with a new inode, new `instance_id`, and fresh counters `0` using `O_CREAT | O_EXCL` and publish via step 6. *(Because both kicked words stay `cur + 1 != cur` permanently on the retired object, any Successor or L1 Source waiter that snapshotted `cur` before the kick and enters untimed `FUTEX_WAIT(expected = cur, NULL)` afterward is guaranteed to exit immediately with `EAGAIN` → `ESTALE` rather than sleeping indefinitely, while ordinary non-Pipeline TT tasks also observe `magic == 0` first and exit with `0` executions.)*

   Safe Abandonment is not an operation that atomically cancels an active writer or stops a running thread. Because a writer that has already entered the old mapping can resume after 50 ms, the writer rechecks invalidation through `pipeline_commit_alive()` (`shm->magic`, `pipeline_header.magic`, `generation`, and `instance_id`) immediately before every destination CAS and every wake; if invalidation is detected, it stops with `ESTALE` after `pipeline_commit_exit()`. Phase 0 provides no cancellation guarantee that eliminates even the short race between the final recheck and the subsequent CAS/wake.

   A late CAS/wake after invalidation+unlink **cannot propagate to the new SHM object**; a consumer retaining the old object also observes `magic=0` or an `instance_id` mismatch during stable-state revalidation after the wake and returns `ESTALE`. The Phase 0 guarantee is therefore not "every operation on the old mapping is unconditionally canceled," but rather "the old object is not reused and a late operation is not consumed as execution in the active generation." Safe Abandonment does not cancel a Job that is already executing after receiving a token from `ttsched_wait_data()` before invalidation. During normal operation, an active-count leak from a stalled writer or an abrupt publisher crash that never records a control transition is not an automatic Phase 0 timeout/Safe Abandonment trigger; it is a departure from assumptions/Phase 2 recovery scope.

During stable operation, initial publication itself does not emit execution dispatches (`dispatch_counter` starts at `0` on a fresh unpublished `O_CREAT | O_EXCL` object, and the wake-only control increment occurs exclusively on a retired `magic = 0` object whose `dispatch_counter` is permanently preserved and never reset). A Source release stamp is made only in the actual L1/L2 release path, not during publication. This ordering removes both the concurrent incomplete-state window and the `0 -> 1 -> 0` reset-before-wait ABA window in Phase 0. Ordinary non-Pipeline `011` TT updates continue in-place (`phase0_handover.cpp`) because no waiter sleeps on `pipeline[].dispatch_counter`; if Phase 1 introduces same-object in-place runtime updates for tables containing `pipeline_tasks`, it MUST add a non-resetting wait sequence (e.g., `dispatch_base` or separate `wake_epoch`) under `OI-DD-02` re-approval, while Phase 2 adds residual-state reclamation on failure, rollback, and restart.

### 4.3 RT TT/CBS Execution Adapters

- **Lightweight `Timer Master` internal guard definition (`tm_pipeline_commit_enter()` / `pipeline_commit_exit()`):**
  Because `Timer Master` is the sole lifecycle owner of the SHM object, it uses the lightweight guard `tm_pipeline_commit_enter(shm, &gen)` in the RT slot loop; the guard operates only on the `shm` pointer and does not depend on `shm_open`/`fstat`/`close` or TLS variables. All release paths are unified through the existing `pipeline_commit_exit(shm)` function.
  ```c
  static inline int tm_pipeline_commit_enter(
      const volatile struct timpani_ttsched_shm* shm, uint32_t* out_gen)
  {
      if (!shm)
          return -1;
      uint32_t guard = __atomic_load_n(
          &shm->pipeline_header.publication_guard, __ATOMIC_ACQUIRE);
      if ((guard & TIMPANI_PUB_WRITER_PENDING) != 0U)
          return -1;

      uint32_t expected_gen = 0U;
      if (read_stable_gen(shm, &expected_gen) != 0)
          return -1;
      if (__atomic_load_n(&shm->pipeline_header.magic, __ATOMIC_ACQUIRE) !=
          TIMPANI_PIPELINE_MAGIC)
          return -1;

      uint32_t before = __atomic_fetch_add(
          (uint32_t*)&shm->pipeline_header.publication_guard, 1U,
          __ATOMIC_ACQ_REL);
      if ((before & TIMPANI_PUB_WRITER_PENDING) != 0U ||
          (before & TIMPANI_PUB_ACTIVE_MASK) == TIMPANI_PUB_ACTIVE_MASK) {
          pipeline_commit_exit(shm); /* Prevent a Lost Wakeup */
          return -1;
      }

      uint32_t confirmed_gen = 0U;
      if (read_stable_gen(shm, &confirmed_gen) != 0 ||
          confirmed_gen != expected_gen ||
          __atomic_load_n(&shm->pipeline_header.magic, __ATOMIC_ACQUIRE) !=
              TIMPANI_PIPELINE_MAGIC) {
          pipeline_commit_exit(shm); /* Prevent a Lost Wakeup */
          return -1;
      }

      *out_gen = expected_gen;
      return 0;
  }
  ```
- **L1 TT Source or ordinary TT (`Phase0RtPort::fire()` — `DDR-011 Phase 0` resident RT thread):** Align `TimerMaster` onto the `DDR-011 Phase 0` single resident RT thread (`enable_phase0()` / `phase0::RtSlot` / `Phase0RtPort::fire()`, preserving `CON-DD-06`; legacy `set_schedule_table()` + `cpu_threads_` is not used for Phase 0). `build_context()` populates an immutable `PipelineRole { kNone, kSource, kSuccessor }` on each `phase0::RtSlot` off the RT path. Always update `next_tt_start` first when `next_start_ns > target_ns`.
  - For `kNone` (ordinary TT): retain exact existing `Phase0RtPort::fire()` behavior (`update_current_slot()` → `ttsched_shm_publish_release()` → `FUTEX_WAKE(&tasks[shm_idx].counter, 1)`).
  - For `kSource` (L1 Pipeline Source): acquire `tm_pipeline_commit_enter(shm_, &gen)`. If acquired, transition `pipeline[slot.shm_idx].ready_state` via 64-bit `R-01` CAS (`FREE -> PUBLISHED(k)`, where `k = src_ordinal[slot.shm_idx]`, shared across repeated TtSlots for `period < H`). If the slot is still `PUBLISHED`/`CLAIMED`, do not overwrite it (log a Phase 0 overrun/backlog violation, skip wake, and call `pipeline_commit_exit()` once). On CAS success, advance `src_ordinal[slot.shm_idx]++`, call `update_current_slot()`, `ttsched_shm_publish_release()` (preserving `releases[]` deadline records), `FUTEX_WAKE(&tasks[slot.shm_idx].counter, 1)`, and `pipeline_commit_exit(shm_)`. If acquisition failed, omit all work and do **not** call `pipeline_commit_exit(shm_)`.
- **L1 TT Successor (`Phase0RtPort::fire()` with `kSuccessor` + `ttsched_shm_publish_pipeline_release()`):**
  - Add an inline helper `ttsched_shm_publish_pipeline_release(shm, idx, deadline_ns)` in `sample-apps/src/ttsched_shm.h` mirroring `ttsched_shm_publish_release()`'s seqlock protocol on `shm->releases[idx]`, targeting `pipeline[idx].dispatch_counter` instead of `tasks[idx].counter` (preserving the 3640B SHM ABI with `0` extra bytes):
    ```c
    static inline uint32_t ttsched_shm_publish_pipeline_release(
        volatile struct timpani_ttsched_shm* shm, uint32_t idx,
        uint64_t deadline_ns)
    {
        volatile struct timpani_tt_release* release = &shm->releases[idx];
        uint32_t* counter = (uint32_t*)&shm->pipeline[idx].dispatch_counter;
        const uint32_t next_counter =
            __atomic_load_n(counter, __ATOMIC_RELAXED) + 1u;
        const uint32_t base_version =
            __atomic_load_n(&release->version, __ATOMIC_RELAXED) & ~1u;

        __atomic_store_n(&release->version, base_version + 1u, __ATOMIC_SEQ_CST);
        __atomic_store_n(&release->counter, next_counter, __ATOMIC_SEQ_CST);
        __atomic_store_n(&release->deadline_ns, deadline_ns, __ATOMIC_SEQ_CST);
        __atomic_store_n(&release->version, base_version + 2u, __ATOMIC_SEQ_CST);
        __atomic_store_n(counter, next_counter, __ATOMIC_RELEASE);
        return next_counter;
    }
    ```
  - After updating `next_tt_start`, acquire `tm_pipeline_commit_enter(shm_, &gen)` and check `pending = counter_ahead(ready_sequence(ready_state), dispatch_counter)`.
  - **Only when `pending == true` after successful acquisition**, ① `update_current_slot(slot.cpu, slot.slot_idx)`, ② compute `const uint64_t deadline_ns = target_ns + tai_offset_ns_ + slot.deadline_ns;` and call `ttsched_shm_publish_pipeline_release(shm_, slot.shm_idx, deadline_ns)` (publishing `releases[slot.shm_idx]` with `counter = next_dispatch`, then release-storing `pipeline[slot.shm_idx].dispatch_counter = next_dispatch`), ③ `FUTEX_WAKE(&pipeline[slot.shm_idx].dispatch_counter, 1)`, and ④ `pipeline_commit_exit(shm_)`. The awakened L1 Successor reads `releases[idx].deadline_ns` into TLS `g_job.deadline_ns` inside `ttsched_wait_data()` and reports completion at the next `ttsched_wait_data()` entry via `TIMPANI_TT_COMPLETE_OP`, preserving BPF `tt_job_complete` `FAULT_DMISS` with `0` BPF changes.
  - When **`pending == false` after successful acquisition**, omit dispatch, leave `releases[slot.shm_idx]` unchanged, and release once; when **guard acquisition fails**, omit dispatch and do **not** call `pipeline_commit_exit(shm_)`. Never actively overwrite `SLOT_NONE`.
- **Joint `WRITER_PENDING` ↔ `tt_handover_gate` State Transition (`C-06`):**
  1. `kIdle → kCommitting`: Coordinator sets `WRITER_PENDING = 1` in `pipeline_header.publication_guard` and drains `active_count == 0` within `effective_pub_drain_timeout_us(H) = min(5 ms, H/4)` (blocking new `pipeline_commit_enter` / `tm_pipeline_commit_enter` while in-flight commits complete under `pipeline_commit_alive()`).
  2. `kCommitting → kReady`:
     - **Ordinary non-Pipeline `011` TT updates (`pipeline_tasks` empty):** Coordinator closes `tt_handover_gate = 1`, calls `ttsched_shm_begin_publish()` (`magic = 0`, `version = 2U`, odd `gen`), and writes the inactive BPF bank and SHM image in place (`phase0_handover.cpp`; no waiter sleeps on `pipeline[].dispatch_counter`).
     - **Active Pipeline replacement/shutdown (Phase 0 Retire-on-Transition):** Coordinator closes `tt_handover_gate = 1` (or confirms shutdown stop/hold), retires the old SHM object via §4.2 step 7 (`magic = 0`, `pipeline_header.magic = 0`, permanently preserved kicked `dispatch_counter++` + `FUTEX_WAKE(..., INT_MAX)` so woken L1 waiters stay in `DSQ_TT_HELD_BASE + acpu` with `0` `SCX_DSQ_LOCAL_ON`/`SCX_DSQ_GLOBAL` dispatches and never hit `0 -> 1 -> 0` ABA reset-before-wait blocking, followed by `shm_unlink()`), and publishes any replacement onto a fresh `O_CREAT | O_EXCL` object via §4.2 step 6.
  3. `kReady → kApplying` (at boundary `T`): `RtEngine::apply()` flips the BPF bank, calls `ttsched_shm_end_publish()` (even `gen`, `magic = "TIMP"`), clears `WRITER_PENDING = 0`, and calls `open_tt_gate()` (`tt_handover_gate = 0`).
  4. Any old-generation consumer woken by the control kick observes `magic = 0` or `gen != g_shm_generation` before interpreting `dispatch_counter` or reading `releases[idx]` and returns `ESTALE` (`0` jobs consumed). In Phase 0, `prepare_table()` rejects runtime updates whenever either the active or candidate table contains a Pipeline (`active_has_pipeline || !candidate.pipeline_tasks.empty()`, including removing an active Pipeline or replacing it with an ordinary TT table; Phase 1 `REQ-DD-016` requires a non-resetting wait sequence / `wake_epoch` under `OI-DD-02` re-approval if in-place Pipeline handover is added), while ordinary non-Pipeline `011` TT updates (when neither active nor candidate contains a Pipeline) pass with zero regression.
- **L2 CBS Source or ordinary CBS:** Do not add a separate L2 release daemon/IPC to `Timpani-N`; retain the existing event path. For an L2 CBS Pipeline Source (`required_mask == 0 && num_out_edges > 0 && execution_model == TIMPANI_EXEC_CBS`), an application-side event adapter/test generator with `O_RDWR` (`timpani-pub`) permission calls `ttsched_release_source(task_name, k)` immediately before the existing event wake (socket/pipe/eventfd/futex) used to wake the L2 Source, stamping activation ordinal `k` into `pipeline[i].ready_state`. The awakened L2 Source then calls `ttsched_current_job_token(&token)` → `ttsched_signal_ready(token)` exactly as an L1 Source does. In the Phase 0 mixed fan-in `CAM(L1) + LIDAR(L2) → FUSION`, both sources publish `k = 0, 1, 2, ...` sequentially from the common start phase immediately after publication.
- **L2 CBS Successor:** Finalize `ALL` through the packed `ready_state` CAS inside the `signal_ready` commit guard. After all outgoing-edge CAS operations have completed, increment `dispatch_counter` by 1 and perform the corresponding futex wake. Once the awakened thread becomes Runnable, BPF applies only the existing CBS CPU, budget, and Gap rules; OI-DD-03 adds neither a separate CBS DSQ nor a BPF release API.

If ready arrives late for a Phase 0 L1 slot, omit `update_current_slot()` and `FUTEX_WAKE` in that slot and retain the pending ready. Consume the ready sequence once in the next TT slot. A normal Phase 0 test assumes at most 1 pending ready under the modulo comparison (`wake_delay < Source_period`); 2 or more pending ready sequences are recorded as a departure from the backlog/slot-miss test assumption. Pending expiration, deadline-miss handling, `Activation Window`, and `SKIP` are determined in Phase 1/2.

| Path | Owner | Allowed | Prohibited |
|:---|:---|:---|:---|
| **L1 Source** | Timer Master | Establish the single `base_cycle_start`; stamp each Task's ordinal `k` into the Source `ready_state`, then perform the `tasks[i].counter` slot wake | Per-thread catch-up, wall-clock token calculation, Pipeline pending check |
| **L2 Source** | Application-side event adapter / test generator (`O_RDWR`) | Call `ttsched_release_source(task_name, k)` immediately before the existing event wake (for `TIMPANI_EXEC_CBS` only) | Calling for an L1 Source (`EINVAL`), a separate Timpani-N L2 daemon/IPC, wall-clock token calculation |
| **L1 Successor adapter** | Timer Master | Update `next_tt_start` → use `tm_pipeline_commit_enter`; after successful ownership, check `pending` and release once on that path (dispatch only if true) | Release after failed acquisition; when `pending == false`, call `update_current_slot()`/wake or overwrite `SLOT_NONE`; call `scx_bpf_kick_cpu` from userspace; make an RT VFS call; or enforce `Window` |
| **L2 Successor adapter** | `signal_ready` | After the complete outgoing-edge CAS set forms `ALL`, perform `dispatch_counter++`·`FUTEX_WAKE` | Wake before CAS, wait for a TT slot, or use a separate release daemon |
| **CBS CPU execution** | `scx_timpani` | Apply the existing budget/Gap gate after Runnable | Evaluate the Data-Ready graph |
| **libttsched** | Application API | VFS-free atomic commit (`pipeline_commit_alive`), 16B atomic name comparison, read-only seqlock, dispatch futex | RT `shm_open`/`fstat`, writes on `O_RDONLY`, implicit adoption of generation mismatches, consuming a control wake as execution |
| **BPF** | Kernel scheduler | Reuse the existing TT/CBS DSQ (`scx_bpf_kick_cpu` inside `ops.enqueue()`) and the budget/slot rules unchanged | A separate Data-Driven DSQ |

### 4.4 Per-Layer Enforcement in `scx_timpani` (Aligned with PR `#66` & PR `#75`)

- A TT Successor does not become Runnable before the `dispatch_counter` futex wake. After `Phase0RtPort::fire()` verifies `pending ready` and performs `update_current_slot()` and `FUTEX_WAKE`, the kernel dispatches it through the existing `ops.enqueue()` in `timpani.bpf.c` (using PR `#66` 2-bank lookup `acquire_current_bank()`/`release_bank_ref()`, `SCX_DSQ_LOCAL_ON | acpu`, and `scx_bpf_kick_cpu(acpu, SCX_KICK_PREEMPT)`).
- A CBS Successor becomes Runnable from the `ALL` commit wake and is enqueued on the existing `SCHED_TYPE_CBS` path. `ALL` only adds a release condition; it does not change BPF's budget/Gap/TT-active decisions. In Phase 0, mixing `008` Event queue (`ttsched_evt_wait()`) and `009` `ttsched_wait_data()` on the same L2 Task is prohibited (mutually exclusive; 1:1 `(event_seq, job_token)` integration is Phase 1).
- **Fault/CBS runtime behavior per PR `#75` (`feat/53-cbs-job-fsm`):**
  1. **TT vs L2 fault reporting:** TT tasks emit `FAULT_DMISS` as before; BPF no longer checks or emits L2 `DMISS` (`bb37e07`) and instead reports `BUDGET_EXCEED` once per throttle episode until the userspace `DeadlineMonitor` (`LLD-008 §5.9`) exists.
  2. **CBS entry validation:** `timpani-n` rejects CBS entries with `budget_us == 0 || period_us == 0` at table apply time and writes `CbsState` with `replenish_at_ns = 0` before `apply_sched_ext()`. Phase 0 tests exercising CBS throttling must induce runtime budget exhaustion rather than configuring `budget_us = 0`.
  3. **Single-task throttle & idle promotion prerequisites:** Until `SCX_OPS_ENQ_LAST` and `Replenisher` daemon wiring land, a task alone on its CPU is not throttled on overrun and throttled-server promotion waits for a non-TT `dispatch()`; L2 throttle/backlog tests record this prerequisite explicitly.
  4. **Early activation carryover (`CBS_ACT_TOL_US = 50 µs`):** Early wakes beyond 50 µs inherit remaining window budget (`JOB_FLAG_CARRYOVER`, observed up to 304 µs on RPi5); L2 chain tests record carryover/throttle counts.
  5. **2-bank alignment:** All L2 BPF callbacks (`runnable`, `quiescent`, `enqueue`) use PR `#66` 2-bank lookups, matching `C-06` alignment on `enable_phase0()`.

---

## 5. L-DD-P0-04 — `Timpani-O` Execution Candidate Validation and Deterministic Topological Placement (`schedinfo_service.{h,cpp}`, `global_scheduler.{h,cpp}`)

1. **Protect the committed model and resolve the Task class (`schedinfo_service.{h,cpp}`, `phase0_runtime.cpp`)**:
   - In `ConvertToClassifiedTasks()`, use the explicit value when `grpc_task.has_temporal_class()` is true; otherwise inherit `request->temporal_class()` to determine `ct.mechanism`. Verify that the resolved class is not changed by `predecessors` or the Source/Successor role.
   - In `DDR-011 Phase 0` runtime update mode (`phase0_runtime.cpp`, L1-TT-only path), explicitly reject runtime updates in Phase 0 whenever either the active or candidate table contains a Pipeline or L2 override (`active_has_pipeline || !candidate.pipeline_tasks.empty()`, including removing an active Pipeline or replacing it with an ordinary TT-only table) so ordinary `011` L1 TT updates (when neither table contains a Pipeline) have zero regression (Pipeline runtime updates are Phase 1 `REQ-DD-016`).
   - In `AddSchedInfo()`, before updating `workload_tasks_[wid]`, back up an existing entry (`auto prev_it = workload_tasks_.find(wid);`). If `RegenerateAllSchedules()` fails, restore the backup when one exists (`workload_tasks_[wid] = std::move(prev_entry);`); otherwise roll back with `erase(wid)`, preserving the existing committed model intact.
2. **Normalize Task references and validate/sort the DAG deterministically (`ValidateAndSortDag`)**:
   - Standardize the internal identity as `TaskNameKey = std::pair<std::string, std::string>` `(workload_id, task_id)`. Interpret `TaskReference.task_id` as an exact 1:1 match with `TaskInfo.name` (field 1). Use only `std::map` and lexicographically ordered `std::set` (prohibit `std::unordered_map`).
   - If `TaskReference.workload_id` is an empty string, fill it with the current `SchedInfo.workload_id`. In Phase 0, reject the reference with `InfeasibleReason::InvalidDag` if the normalized result differs from the current workload.
   - For compatibility with the existing SHM lookup, the Task name (`task_id`) MUST be node-unique and `1..15` bytes of ASCII (`REQ-DD-001`, `ASM-DD-01`). Reject duplicate normalized Task keys, duplicate `task_id` values or length violations within the node, self-references, nonexistent references, **duplicate predecessor declarations within the same Task's `predecessors` array (for example, `[CAM, CAM]` — implicit deduplication is prohibited)**, and collisions of the `(fnv1a(workload_id), fnv1a(task_id))` hash pair with `InfeasibleReason::InvalidDag`.
   - Enforce a maximum of `16` immediate predecessors and `8` outgoing edges per vertex. If `out_topo_rank.size() != task_index.size()` after Kahn's Algorithm terminates using a lexicographically ordered ready queue, reject the cyclic dependency.
3. **Class-independent table construction and correction of L1→L1/CBS-only placement (`build_table`, `place_tt_slots`)**:
   - `PipelineTaskConfig` has no execution-layer field; it contains only `PipelineTaskKey(workload_id_hash, task_id_hash)` and the predecessor-key list. Deterministically sort the normalized predecessor keys of every Successor and assign distinct bit positions in ascending order. With `n` predecessors, the generated `required_mask` is exactly `(1U << n) - 1U`; with `n == 0`, it is `0`. Create TT/CBS entries separately according to the resolved class and do not publish the existing `ExecutionModel.DATA_FLOW = 2`.
   - **Guarantee CBS-only `hyperperiod_us > 0`:** When `all_periods.empty()` and `!cbs_tasks.empty()`, calculate `calculate_hyperperiod()` from the positive `period_us` values in `cbs_tasks` and use it as `global_hp` (reject with `InfeasibleReason::InvalidDag` if every CBS `period_us == 0`). Existing behavior remains unchanged if there is at least 1 TT Task.
   - **Guarantee L1 → L1 slot-offset ordering (`place_tt_slots()`):** Apply the sort key `(topo_rank, deadline_us, workload_id, task_id)` (this produces 0 regressions for non-DAG Tasks because they all have `topo_rank == 0`, preserving the existing DM ordering plus a deterministic tie-break). Because `place_tt_slots()` places all `repeats = hyperperiod_us / period_us` occurrences of a predecessor before its Successor, record each placed L1 predecessor occurrence end time by matching activation ordinal `k` (`placed_end[pred][k]`, `k = 0..repeats-1`). For each occurrence `k` of an L1 Task, search `find_free_slot(min_start(k), task.wcet_us, frame_end(k))` from `min_start(k) = std::max(frame_start(k), max_placed_l1_pred_end(k))` (where `max_placed_l1_pred_end(k) = max_{pred in L1_preds} placed_end[pred][k]`). After placement, verify `offset(succ, k) >= offset(pred, k) + duration(pred, k)` for every `L1(pred) → L1(succ)` edge and every matching occurrence `k`, and reject a violation in advance with `InfeasibleReason::TtSlotConflict`.
   - Build a `TtSlot` from the input timing for an L1 Task and a `CbsConfig` from the input timing for an L2 Task. Source/Successor does not determine this branch. Emit one outgoing edge for every assigned predecessor/destination pair and perform the same exact incoming-mask equality check as in §4.2 before returning the execution candidate.
4. **Phase 0 placement and deferral**:
   - Support mixtures of Tasks with explicit/inherited classes in the same workload, using the existing TT placement (including the L1→L1 ordering correction above) and CBS admission/worst-fit, respectively.
   - Phase 1 extends support to cross-workload `TaskReference` (including collision-resolution rules for `task_id` values across different workloads, `OI-DD-06`), TT Window/CBS Gap and budget-delay aggregation in mixed DAGs, `E2E` validation, and Pipeline updates. Do not include an `E2E` field in the Phase 0 OI-DD-01 protobuf.

---

## 6. Protobuf Interface Specification (`OI-DD-01`, Approved 2026-12-02)

> **Approval Status (2026-12-02):** Project Leader approved `OI-DD-01`
> (`min_inter_arrival_us = 11`, `optional TemporalClass temporal_class = 12`
> explicit `0 = L1` / absent = inherit, `predecessors = 13`, and
> `HierarchicalScheduleTable.pipeline_tasks = 6`, requiring **`protoc >= 3.15`**)
> for Phase 0 design under `CON-DD-05` (reflected in `DDR-001`/`004`/`007` and
> `LLD-008` supplements). Actual `.proto` schema edits are applied in the
> implementation PR.

```protobuf
// timpani-o/proto/schedinfo.proto (package schedinfo.v1)
message TaskReference {
  // Phase 0: empty means the enclosing SchedInfo.workload_id.
  string workload_id = 1;
  // Matches TaskInfo.name (field 1) 1:1.
  string task_id = 2;
}

message TaskInfo {
  // ... existing fields 1..10 (field 1: string name) ...
  // Field 11 is owned by the 008 Event-Driven extension.
  uint32 min_inter_arrival_us = 11;
  // 008 reserved field 12 for this per-Task override.
  // Explicit value 0 selects L1; only absence inherits.
  optional TemporalClass temporal_class = 12;
  repeated TaskReference predecessors = 13;
}

// timpani-o/proto/node_control.proto (package timpani.node.v1)
enum PipelineTriggerMode {
  PIPELINE_TRIGGER_ALL = 0;
}

message PipelineTaskKey {
  uint64 workload_id_hash = 1;
  uint64 task_id_hash = 2;
}

message PipelineTaskConfig {
  PipelineTaskKey task_key = 1;
  repeated PipelineTaskKey predecessor_keys = 2;
  PipelineTriggerMode trigger_mode = 3;
}

message HierarchicalScheduleTable {
  // ... existing fields 1..5 ...
  repeated PipelineTaskConfig pipeline_tasks = 6;
}
```

The `TaskInfo` allocation is proposed as `11`/`12`/`13`. Field `11` remains the
008-owned `min_inter_arrival_us`, field `12` uses the 008 reservation for the
per-Task `temporal_class`, and field `13` holds `predecessors`. Keep
`HierarchicalScheduleTable.pipeline_tasks = 6`. This resolves the wire-number
collision but does not by itself approve moving the Task-level class override
into Phase 0 or applying the schema change.

Interpret `TaskReference.task_id` as an exact 1:1 match with
`TaskInfo.name` (field 1). Retain `SchedInfo.temporal_class` as the existing
workload default. Because O must detect the presence of
`TaskInfo.temporal_class`, use `proto3 optional` (`protoc >= 3.15`) rather
than a plain enum. The proposed presence rule supersedes the 008 P2 placeholder
`0 = inherit`: explicit `TEMPORAL_PERIODIC = 0` selects L1, while only an absent
field inherits. Adopting that semantic change is part of the required
`CON-DD-05` approval.

`PIPELINE_TRIGGER_ALL` is the sole valid trigger-enum value in Phase 0.
Retain `ExecutionModel.DATA_FLOW = 2`, already defined in
`node_control.proto`, in the enum to preserve wire compatibility, but keep
it unused in Phase 0. O does not publish it, and N rejects receipt with
`EINVAL`.

Do not duplicate dependencies in the TT/CBS entries themselves. Place O→N DAG metadata only in `PipelineTaskConfig`, and require N to connect each key pair to exactly one `TtSlot` or `CbsConfig`. For node-level SHM name lookup, retain the `REQ-DD-001` and `ASM-DD-01` constraint that the `1..15`-byte ASCII `task_id` be node-unique in Phase 0 as well.

---

## 7. L-DD-P0-05 — Test Integration Points

Unit tests SHALL verify that the DAG is processed without inferring an execution layer and that L1/L2 connections execute through the gate for each layer.

| Test | Verification |
|:---|:---|
| Class resolution and rollback | In `SchedInfoServiceImpl`, an explicit Task class takes precedence over the workload default, while an omitted Task class inherits the default (`predecessors` do not affect the class). If `RegenerateAllSchedules()` fails, the existing committed workload entry is restored and preserved. |
| Reference normalization/rejection | Verify the 1:1 mapping `TaskReference.task_id` ↔ `TaskInfo.name`; resolve an empty `workload_id` to the current workload; and reject, before activation, Phase 0 cross-workload references, duplicate keys, duplicate node-local `task_id` values or `1..15`B ASCII violations, duplicate `predecessors` within the same Task (`[CAM, CAM]`), hash-pair collisions, and nonexistent references. |
| O DAG/placement | Normalized keys, topological order, and TT/CBS placement are input-order independent, and the execution class equals the explicit/inherited value. `L1 → L1` uses `(topo_rank, deadline_us, workload_id, task_id)` + per-occurrence `min_start(k) = max(frame_start(k), max_placed_l1_pred_end(k))` to guarantee `offset(succ, k) >= offset(pred, k) + duration(pred, k)` across every matching activation ordinal `k` (e.g., a feasible `10 ms` `A → B` chain in `H = 100 ms` with `k = 0..9` is placed without false conflict, and non-DAG cases have `0` regressions), while a CBS-only chain creates `hyperperiod_us > 0` from the LCM of the CBS periods. |
| N wire registration | Each logical `(workload_id_hash, task_id_hash)` is in exactly one execution model and the class is unchanged. An L1 Task may have multiple TtSlot occurrences on one CPU when `period < H`, while an L2 Task has one CbsConfig; the key is registered once in `tasks[]`/`pipeline[]`. Mixed TT+CBS records for one key and `ExecutionModel.DATA_FLOW = 2` are rejected. `phase0::NPrepared` / `build_context()` populates immutable `PipelineRole` on `phase0::RtSlot`, while both `phase0_runtime.cpp` and `prepare_table()` reject Phase 0 runtime updates whenever either the active or candidate table contains a Pipeline (`active_has_pipeline \|\| !candidate.pipeline_tasks.empty()`), explicitly testing both directions (candidate containing `pipeline_tasks`, and removing/clearing an active Pipeline or replacing it with an ordinary TT table whose candidate `pipeline_tasks` is empty) and preserving the active table/SHM unchanged. |
| N-internal builder bijection (fault injection) | Immediately before publication, accept a normal N-internal builder output for a Successor with two predecessors represented by bits `0` and `1` and `required_mask=0b11`. In separate fault-injection unit tests, inject an out-of-range `n_tasks`, `dst == src`, two incoming edges both on bit `0`, mask `0b111` without a third edge, an edge bit outside the mask, and upper-16-bit contamination (`0x10003`); verify rejection and immutability of the committed execution candidate/active SHM. |
| SHM ABI and initialization | Retain `void ttsched_init()`. Non-RT `fstat() < 784B` skips `mmap()` and sets `g_shm_init_errno = EINVAL` (Pipeline APIs return `EINVAL`; `g_shm_mapping = {NULL, 0}` prevents double `munmap`). A 784B object maps `784B` (`g_has_releases = 0`), a 1296B `011` object maps `1296B` (`g_has_releases = 1`, preserving `releases[32]`), and both return `ENOTSUP` for Pipeline APIs with no `SIGBUS`. `shm->version != 2U` reports skew once and returns `ENOTSUP`. Any `>= 3640B` object maps `3640B` and sets `g_shm_pipeline_capable = 1` strictly from mapping size—even while unpublished (`magic = 0`, `pipeline_header.magic = 0`)—validating the extension (`pipeline_header` at 1296, ABI size `3640`, `version = 2U`) atomically on first RT use. Verify `ttsched_init()` bulk-resets `g_late_attach`, `g_adapter_authorized_mask`, `g_has_consumed_token`, `g_consumed_token`, and `g_job.deadline_ns = 0`, and `unmap_shm()` / `pthread_key` destructor use `g_shm_map_size` with 0 leaks. |
| Exact Task-name identity | Given distinct slots named `task` and `task2`, `find_task_slot("task")` selects only `task`, and `find_task_slot("task3")` returns `-1` rather than binding the `task`/`task2` prefix. If a previously bound slot is replaced by another valid name, the `atomic_name_equals()` recheck returns `EINVAL`. A slot with no NUL in 16 bytes, an empty name, or nonzero bytes after the terminating NUL is malformed and cannot match a valid expected name. |
| VFS-free replacement/shutdown detection | Verify 0 calls to `shm_open`/`fstat`/`close` on the RT paths (`release_source`, `signal_ready`, `wait_data`, `current_job_token`, L1 Source `wait_next_period`, and `Timer Master`) and the 16-byte atomic name comparisons (`atomic_name_equals`/`atomic_name_store`, with 0 TSAN races). On a mock same-SHM generation mismatch (`g → g+2`), every one of `signal_ready`/`wait_data`/`current_job_token`/`release_source` and L1 Source `wait_next_period` returns `ESTALE` immediately without implicit adoption. During `>= 50 ms` idle L1 `wait_data()` and L1 Source `wait_next_period()` in a stable generation, verify `0` timeout wakeups, `0` TT enqueues, and `0` preemptive kicks. Test the **reset-before-wait Retire-on-Transition interleaving** on both `dispatch_counter` and L1 Source `tasks[].counter`: pause after snapshot (`cur = 0`) before `FUTEX_WAIT`, retire the object (`magic=0` under `tt_handover_gate = 1` or post-stop hold, kicked `dispatch_counter = 1` and `tasks[].counter = 1` permanently preserved without reset, `FUTEX_WAKE(..., INT_MAX)`, `shm_unlink`) and create a new `O_CREAT\|O_EXCL` object (`instance_id_new`, counters `0`), then resume `FUTEX_WAIT(expected = 0, NULL)` on the retired mapping and verify immediate `EAGAIN` → `ESTALE` with `0` indefinite block, `0` job tokens consumed, `0` new-object access, and `0` `SCX_DSQ_LOCAL_ON`/`SCX_DSQ_GLOBAL` dispatches under `tt_handover_gate = 1`. Test **Safe Abandonment pause-before-claim**: pause `ttsched_current_job_token()` after `pipeline_commit_enter()` before its first uncontended claim CAS, run Safe Abandonment, resume, and verify `pipeline_commit_alive()` rejects with `ESTALE` (`0` retired token returned, `0` `ready_state` mutation). Verify normal reconnection after non-RT `ttsched_init()`, 0 new-object modifications and 0 old executions on late resume, and an old-API `ESTALE`. |
| Permissions and read-only seqlock | `O_RDWR` Source `ttsched_current_job_token()` succeeds once (`PUBLISHED -> CLAIMED` CAS, `EAGAIN` on repeat); `O_RDONLY` Successor `ttsched_wait_data()` succeeds via read-only seqlock (including L1 `TIMPANI_TT_COMPLETE_OP` on private TLS `&g_job` and read-only `releases[idx]` seqlock) without a `publication_guard` write or `SIGSEGV`. A Successor call to `ttsched_current_job_token()` returns `EINVAL`; ordinary TT uses `ttsched_wait_next_period()`. `O_RDONLY` calls to `ttsched_current_job_token()`, `ttsched_signal_ready()`, or `ttsched_release_source()` return `EACCES`. After identity validation, `signal_ready()` from an `O_RDWR` Sink (`num_out_edges == 0`) returns no-op `0`. Verify `timpani-pub` allowlist and `timpani-sub` RO group membership in deployment manifests. |
| Common `job_token` acquisition | L1 Source (`Phase0RtPort::fire()`, per-logical-Task `src_ordinal[shm_idx]++`, `R-01` CAS, preserving `ttsched_shm_publish_release()`) and L2 CBS Source (`ttsched_release_source()`, `TIMPANI_EXEC_CBS` only, `EINVAL` on L1) transition `FREE -> PUBLISHED(k)`, rejecting duplicate (`EALREADY`), regression/discontinuous (`ESTALE`), and unconsumed/in-flight (`EAGAIN`). Test **L1 Source release-before-first-wait**: fire slot 0 (`PUBLISHED(0)`, `tasks[].counter: 0 -> 1`) after `ttsched_init()` and before the L1 Source's first `ttsched_wait_next_period()`, verifying persistent `g_last_task_counter` returns `0` immediately without stalling and `ttsched_current_job_token()` claims `tok = 0`. `O_RDWR` `ttsched_current_job_token()` checks `pipeline_commit_alive()` before every CAS attempt and destructively claims `PUBLISHED -> CLAIMED` once (`EAGAIN` on `FREE`/repeat `CLAIMED`), and `ttsched_signal_ready(k)` transitions `CLAIMED -> FREE` on success (any repeat `signal_ready(k)` after `FREE(k)` returns `ESTALE`). Repeated TtSlots for `period < H` share one ordinal stream (`0..9`); `< 1`-period delay, `CLOCK_REALTIME` steps, and `0xFFFFFFFF → 0` wrap remain consistent. |
| Fan-out preflight | On a Source with multiple edges, contaminate `n_tasks` and corrupt a later edge (`dst_idx`, `bit_idx`, upper bits/membership of `required_mask`, `trigger_mode`, `execution_model`, duplicate destination, `num_out_edges` overflow, or L1 Successor `pending >= 1` → `EOVERFLOW`), then call `signal_ready`. Require `-1` with exact `errno` (`EINVAL`/`EOVERFLOW`/`ESTALE`/`EALREADY`) and 0 changes across the complete fan-out before the first CAS. For a valid fan-out, the first CBS wake occurs only after all CAS operations finish. On a Source crash failpoint after the first CAS, Phase 0 records the chain run as failed/partial-state observation (cooperative-only; recovery is Phase 2). |
| Payload visibility/retention | *(PoC application precondition diagnostic `BM-DD-P0-04`, separated from system `AC-DD-P0-01`)* Verify with a minimum 2-slot PoC that Producer publish-before-signal and Consumer read-after-`wait_data(token)` match without overwrite; payload location, acknowledgement, and byte integrity are application contracts not owned by TIMPANI. |
| Concurrency and drain/Lost Wakeup | Verify that the 64-bit `ready_state` CAS is lock-free on the target, the final predecessor CAS atomically resets the mask and increments the sequence, and concurrent predecessor contention produces 1 dispatch in cooperative execution. Normal `WRITER_PENDING=1` drain completes in-flight commit+wake via `pipeline_commit_alive()` (`0` Lost Wakeup) and synchronizes cleanly with `DDR-011` `tt_handover_gate`. `pipeline_commit_enter()` failure rollback wakes drain waiters; failed `tm_pipeline_commit_enter()` performs 0 caller releases. Verify `min(5 ms, H/4)` deferral and 50 ms shutdown Safe Abandonment. |
| Cycle identity and FIFO consumption | With active token `k`, valid partial completion A records bit A without advancing ready sequence, dispatch, or wake. Separately verify: completed Source A repeat `signal_ready(k)` (after `CLAIMED(k) -> FREE(k)`) returns `ESTALE`; duplicate `release_source(k)` and active duplicate predecessor bit (while caller holds valid `CLAIMED` or consumed-token Successor state) return `EALREADY`; in `A → B → C`, intermediate Successor B calling `signal_ready(0)` before any successful `wait_data()` returns `EAGAIN`, and calling `signal_ready(1)` after only forwarding `0` (without consuming job `1`) returns `ESTALE` with `0` mutation to C (including `UINT32_MAX -> 0` wrap); `A(k+1)`/`B(k+1)` return `ESTALE`; rejected calls leave fan-out unchanged. Attachment while 3640B SHM is unpublished (`g_shm_pipeline_capable = 1`, `g_attached_before_publish = 1`) succeeds once published and consumes token `0` via FIFO; pre-activation attachment (`!slot_has_activated(st) && cur == 0 && st == 0`) immediately binds `(gen, inst, idx, cursor = 0, synced = 1)` and still consumes token `0` even when a dispatch (`0 -> 1`) occurs before first `wait_data()` or an L1 Source release (`PUBLISHED(0)`, `tasks[].counter: 0 -> 1`) occurs before first `ttsched_wait_next_period()`; active-generation late attach—including after `UINT32_MAX -> 0` wrap where `dispatch_counter == 0`, `ready_sequence == 0`, `ready_mask == 0`, and sticky bit 18 `TIMPANI_SLOT_ACTIVATED == 1`—returns `ENOTSUP` across all Pipeline APIs before acquiring `publication_guard` (`0` guard entry, `0` replay, unchanged state). For external adapters in `release_source()`, verify `pipeline_precheck_release_target()` + `g_adapter_authorized_mask` isolation: after releasing unused Source A, targeting already-active Source B returns `ENOTSUP` with **`0` `publication_guard` writes/entry** and `0` mutation (with in-guard revalidation catching concurrent TOCTOU), a failed first call (`job_token = 1` → `ESTALE`) does not mark the slot bit, and `ttsched_init()` resets `g_late_attach`, `g_adapter_authorized_mask`, `g_last_task_counter`, `g_task_counter_synced`, and `g_job.deadline_ns`. In `wait_data()`, verify boundary cases `(cur=1, cursor=0) -> 0`, `(cur=2, cursor=0) -> EOVERFLOW`, `(cur=0, cursor=0xFFFFFFFF) -> 0xFFFFFFFF`, and `(cur=1, cursor=0xFFFFFFFF) -> EOVERFLOW` (including an L1 Successor entering with pending `g_job.deadline_ns != 0`: completion is reported and cleared to `0` at entry, then on `EOVERFLOW` cursor/output/SHM and post-report `g_job` (`0`) remain unchanged). |
| Wake contract | Treat only a stable-generation increment of `dispatch_counter` (or `tasks[].counter` paired with `PUBLISHED` for an L1 Source) as an execution wake. Under Retire-on-Transition, an invalidated-old-generation control kick (`magic=0` under `tt_handover_gate = 1` or post-stop hold, then permanently preserved `dispatch_counter++` and `tasks[].counter++` + `FUTEX_WAKE(..., INT_MAX)` + `shm_unlink`) exits untimed `FUTEX_WAIT` via `EAGAIN` or wake and returns `ESTALE` (`0` indefinite block in reset-before-wait interleaving, `0` jobs consumed, `0` `releases[]` reads, `0` `SCX_DSQ_LOCAL_ON`/`SCX_DSQ_GLOBAL` dispatches under `tt_handover_gate = 1`), while any replacement uses a fresh `O_CREAT\|O_EXCL` object (counters `0`). Uncontrolled OS signals (`EINTR`) or kernel spurious wakeups with unchanged state and generation wait again safely with `0` job executions in userspace and without non-RT remapping (Phase 0 limits its zero-enqueue/kick guarantee to controlled idle/non-dispatched/gated wake scenarios without modifying `timpani.bpf.c`). Controlled idle L1 wait for `>= 50 ms` incurs `0` periodic timeout wakes/TT enqueues/kicks. Modulo comparison at the `0x7fffffff` boundary has no duplication or loss. |
| L1 gate | On `Phase0RtPort::fire()`, always update `next_tt_start` first; before `ALL` or when `pending ready == false`, omit `update_current_slot()`, `ttsched_shm_publish_pipeline_release()`, and `FUTEX_WAKE` (no `releases[]` or `SLOT_NONE` overwrite, 0 Runnable transitions/BPF kicks/faults). Release the guard once only after `tm_pipeline_commit_enter()` succeeds; failed acquisition performs 0 caller releases. When ready is present before the slot, dispatch once with `releases[idx]` (`counter = next_dispatch`, `CLOCK_TAI` `deadline_ns`), verify `wait_data()` captures `g_job.deadline_ns` and reports completion via `TIMPANI_TT_COMPLETE_OP` on next entry (emitting BPF `tt_job_complete` `FAULT_DMISS` on overrun for both intermediate and `O_RDONLY` Sink L1 Successors, including final job before retire/`ESTALE`, with `0` BPF changes and `0` calls on L2 CBS); a second L1 `signal_ready()` while `pending == 1` returns `EOVERFLOW`. |
| L2 gate | Immediately after the packed `ALL` CAS, increment `dispatch_counter` by 1 and perform 1 futex wake; actual CPU execution may be delayed by CBS budget/Gap. Same-Task mixing of `008` `ttsched_evt_wait()` and `009` `ttsched_wait_data()` is prohibited in Phase 0. |
| CBS BPF boundary | Under TT active or runtime budget exhaustion (throttled state; `budget_us > 0 && period_us > 0` per PR `#75`), the CBS Task is not dispatched immediately, its release is retained, and execution resumes after promotion (recording PR `#75` `BUDGET_EXCEED`-only L2 fault reporting, `SCX_OPS_ENQ_LAST`/replenisher prerequisites, and `CBS_ACT_TOL_US = 50 µs` `JOB_FLAG_CARRYOVER`). |
| Combinations | Mix Source/Successor roles and pass TT→TT, TT→CBS, CBS→TT, and CBS→CBS at least once each. |

The boundary matrix in SRS-009 §5.1 traces backward to the test rows above as follows.

| BM | LLD Test Integration Point | Minimum Observed Fields |
|:---|:---|:---|
| **BM-DD-P0-01** | `Common job_token acquisition`, `Wake contract` | source release state, token, downstream ready sequence, `clock_gettime` call count |
| **BM-DD-P0-02** | `Cycle identity and FIFO consumption`, `SHM ABI and initialization` | `dispatch_counter`, `g_attached_before_publish`, init cursor, first returned token, replay count |
| **BM-DD-P0-03** | `Fan-out preflight`, `Concurrency and drain/Lost Wakeup` | failpoint, destination-specific mask/sequence, wake count, partial-state/disposition |
| **BM-DD-P0-04** | `payload visibility/retention` | payload token/generation/pattern, producer reuse event, consumer completion |
| **BM-DD-P0-05** | `Permissions and read-only seqlock` | UID/GID/ACL, allowlist membership, API `errno` |
| **BM-DD-P0-06** | `VFS-free replacement/shutdown detection`, `Concurrency and drain/Lost Wakeup`, `Wake contract` | normal drain `WRITER_PENDING` wake completion, `g→g+2` `ESTALE`, pause/resume point, old/new instance, late CAS/wake, old API result |
| **BM-DD-P0-07** | `Fan-out preflight`, `Concurrency and drain/Lost Wakeup` | fan-out=8, concurrent writers, latency distribution, wake order/count, timeout/`EAGAIN` |

Record hardware verification as not performed when target execution is not performed.
