<!--
SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
SPDX-License-Identifier: MIT
-->

# LLD-009: Data-Driven Workload — Phase 0 상세 설계

**작성일:** 2026-10-27  
**최종 수정:** 2026-12-02 (Project Leader 승인 Phase 0 보완 반영)
**상태:** Phase 0 설계 승인 (2026-12-02) — Project Leader가 `OI-DD-01`/`02`/`03`,
008 필드 `11/12/13`, `/timpani_ttsched` v2 후방 확장(`version = 2U`) 및 Phase 0
범위를 승인함; 구현 및 타깃 검증은 미완료.
**상위 기준:** [REQ-009](REQ-009-data-driven-workload.md) §1.5, §6, §7.1, §8.2, [SRS-009](SRS-009-data-driven-workload.md), [HLD-009](HLD-009-data-driven-workload.md)  
**설계 결정:** [DDR-009](DDR-009-data-driven-workload.md) `D-DD-P0-01`..`05`, [DDR-011](DDR-011-runtime-table-update.md) `D-P0-05`, `D-P0-06`

---

## 1. 설계 경계, 사전 승인 대상 및 기존 접점

본 문서는 Phase 0의 공통 DAG 자료구조, ready/dispatch 분리, TT/CBS 실행 어댑터, 사전 확인과 시험 접점만 상세화한다. Phase 1의 Window/혼합 `E2E` 및 Phase 2의 `SKIP`/복구 상태 기계는 포함하지 않는다.

| 기존 접점 | Phase 0 상세 설계 의도 | 승인·호환 제약 |
|:---|:---|:---|
| `timpani-o/proto/*.proto` | `optional` Task class override(`protoc >= 3.15`), 구조화 `TaskReference`(`task_id` ↔ `TaskInfo.name`), workload/task hash 쌍 공통 DAG metadata(`ExecutionModel.DATA_FLOW = 2` 미사용) | **`OI-DD-01` 승인 완료 (2026-12-02; 008 `11/12/13` 정합)** |
| `sample-apps/src/libttsched.h/c` | offset 12 `version = 2U` 정합, versioned Pipeline extension(`40B` 헤더), tier별 `fstat()`/`mmap(map_size)`(`784`/`1296`/`3640`), 64비트 Source `{FREE, PUBLISHED, CLAIMED}` CAS(`O_RDWR` `current_job_token`), packed Successor `ready_state` CAS, L1 `EOVERFLOW` pending 검사, 활성 세대 late attach `ENOTSUP`, dispatch-only futex, 읽기 전용 seqlock `wait_data()`, `pipeline_commit_alive`, `atomic_name_equals`, 무-VFS RT 검증 | **`OI-DD-02` 승인 완료 (2026-12-02; `008` SHM v2 통합 조율은 향후 `008` SHM v2 PR)** |
| `timpani-o/src/schedinfo_service.{h,cpp}` | `ConvertToClassifiedTasks()`의 `TaskInfo.temporal_class` explicit-over-inherit 해석, `RegenerateAllSchedules()` 실패 시 기존 워크로드 모델 안전 롤백, `DDR-011` `phase0_runtime.cpp`의 Phase 0 양방향 Pipeline/L2 override 갱신 거절(활성 또는 후보 중 어느 한쪽이라도 Pipeline 포함 시 거절, 활성 Pipeline 제거·일반 TT 교체 포함) | 기존 API 보존 |
| `timpani-o/src/global_scheduler.*` | DAG 검증, CBS-only `hyperperiod_us > 0` 보장, `place_tt_slots()`의 `(topo_rank, deadline_us, ...)` + `min_start` L1→L1 순서 보장 및 graph meta 분리 생성 | 기존 API 보존 |
| `timpani-n/src/main.cpp` | TT/CBS entry와 공통 graph meta 로컬 확인·등록, `ExecutionModel.DATA_FLOW` 거절(`EINVAL`), `phase0::NPrepared`·`TimerMaster::enable_phase0()`로 Pipeline 메타 전달 및 Phase 0 양방향 Pipeline 런타임 갱신 거절(활성 또는 후보 중 어느 한쪽이라도 Pipeline 포함 시 거절, 제거·일반 TT 교체 포함) | 계층별 가능성 재계산 없음 |
| `timpani-n/src/timer_master.*`, `phase0_handover.*` | `DDR-011 Phase 0` 상주 RT 스레드(`enable_phase0()` / `phase0::RtSlot::PipelineRole` / `Phase0RtPort::fire()`, `CON-DD-06` 및 `ttsched_shm_publish_release()` 보존) 통합, `WRITER_PENDING` ↔ `tt_handover_gate` 공동 상태도, 논리 Task별 L1 Source `R-01` CAS ordinal, L1 Successor `tm_pipeline_commit_enter` `pending` gate(`SLOT_NONE` 미덮어쓰기) | L2 release는 하지 않음 |
| `timpani-n/src/bpf/timpani.bpf.c` | 기존 `SCHED_TYPE_TT`/`CBS` dispatch gate 변경 없이 재사용 | 별도 DSQ 없음 |

---

## 2. L-DD-P0-01 — `/timpani_ttsched` 공유 메모리 레이아웃 (`libttsched.h`)

[DDR-009](DDR-009-data-driven-workload.md) `D-DD-P0-01` 및
[DDR-011](DDR-011-runtime-table-update.md) `D-P0-05`에 따라 현재 legacy
layout 전체를 바이트 단위로 그대로 보존한다: 기존 헤더와
`tasks[TIMPANI_MAX_TASKS]`(offset `0..783`)에 더해
`releases[TIMPANI_MAX_TASKS]`(offset `784..1295`)까지 포함한다. 그 뒤 byte
`1296`에서 버전이 있는 Pipeline extension header와
`pipeline[TIMPANI_MAX_TASKS]` 영역을 추가한다.

```c
#define TIMPANI_TTSCHED_NAME        "/timpani_ttsched"
#define TIMPANI_TTSCHED_TASKS_ONLY_SIZE 784U
#define TIMPANI_TTSCHED_LEGACY_SIZE     1296U
#define TIMPANI_TTSCHED_PREFIX_SIZE     TIMPANI_TTSCHED_LEGACY_SIZE
#define TIMPANI_TTSCHED_PIPELINE_SIZE   3640U
#define TIMPANI_TTSCHED_MAGIC       0x54494D50U /* "TIMP" */
#define TIMPANI_TTSCHED_VERSION     2U          /* DDR-011 짝/홀 generation 프로토콜 버전 (libttsched.h) */
#define TIMPANI_PIPELINE_MAGIC      0x50495045U /* "PIPE" */
#define TIMPANI_PIPELINE_ABI_VERSION 1U
#define TIMPANI_MAX_TASKS           32
#define TIMPANI_MAX_OUT_EDGES       8

#define TIMPANI_PUB_WRITER_PENDING    0x80000000U
#define TIMPANI_PUB_ACTIVE_MASK       0x7FFFFFFFU
#define TIMPANI_PUB_DRAIN_TIMEOUT_US  5000U /* 정상 게시/갱신 drain 상한: effective_pub_drain_timeout_us(H) = min(5 ms, H/4) */
#define TIMPANI_PUB_MAX_DEFERS        2U    /* Phase 1+ 연속 drain 타임아웃 이연 상한 */
#define TIMPANI_PUB_SHUTDOWN_DRAIN_MS 50U   /* 종료/교체 강제 무효화(Safe Abandonment) 상한 */

#define TIMPANI_TRIG_ALL 0U /* Phase 0 유일한 유효 trigger */
#define TIMPANI_TRIG_ANY 1U /* Phase 1 이후 확장 예약값; Phase 0 게시 금지 */

#define TIMPANI_READY_MASK             0x0000FFFFULL
#define TIMPANI_SOURCE_STATE_MASK      0x00030000ULL /* Source bits [17:16] */
#define TIMPANI_SOURCE_STATE_FREE      0x00000000ULL
#define TIMPANI_SOURCE_STATE_PUBLISHED 0x00010000ULL
#define TIMPANI_SOURCE_STATE_CLAIMED   0x00020000ULL
#define TIMPANI_SLOT_ACTIVATED         0x00040000ULL /* Bit 18: 세대 내 최초 활성화 이후 sticky 1 (wrap-safe) */
#define TIMPANI_SOURCE_HAS_TOKEN       TIMPANI_SLOT_ACTIVATED /* Source용 bit 18 별칭 */
#define TIMPANI_READY_SEQUENCE_SHIFT   32
#define TIMPANI_READY_SEQUENCE_MASK    0xFFFFFFFFULL

/* 기존 슬롯 구조체 — 크기(24B) 및 필드 오프셋 변경 없음 */
struct timpani_task_slot {
    char     name[16]; /* task comm 이름 (PR_SET_NAME, <=15자 + NUL) */
    uint32_t counter;  /* Timer Master 주기 슬롯 발화 카운터 */
    uint32_t _pad;
};

struct timpani_tt_release {
    uint32_t version;
    uint32_t counter;
    uint64_t deadline_ns; /* 계획된 절대 deadline, CLOCK_TAI */
};

struct timpani_out_edge {
    uint16_t dst_slot_idx; /* 후행 태스크의 SHM 인덱스 (0..TIMPANI_MAX_TASKS-1) */
    uint16_t bit_idx;      /* 후행 ready_mask에서 켤 비트 위치 (0..15) */
};

#define TIMPANI_EXEC_TT  0U
#define TIMPANI_EXEC_CBS 1U

struct timpani_pipeline_slot {
    /* Timpani-N이 TtSlot/CbsConfig 결합 검증 및 진단용으로 기록·보관한다.
     * Phase 0 libttsched는 노드 내 유일 1..15B ASCII tasks[i].name으로 슬롯을 조회한다. */
    uint64_t workload_id_hash;
    uint64_t task_id_hash;
    uint64_t ready_state;
    /* Successor: [63:32] ready sequence, [31:19] reserved, [18] SLOT_ACTIVATED (sticky wrap-safe),
     * [17:16] reserved, [15:0] ready mask.
     * Source: [63:32] 마지막 release/완료 token, [18] SLOT_ACTIVATED (HAS_TOKEN),
     * [17:16] 상태(FREE=0, PUBLISHED=1, CLAIMED=2), [15:0] = 0. */
    uint32_t required_mask;    /* 필요한 선행 비트 (0이면 Source/일반 Task) */
    uint32_t dispatch_counter; /* TT slot 또는 CBS release가 허용한 실행 수, 유일한 futex word */
    uint16_t num_out_edges;
    uint16_t trigger_mode;     /* Phase 0: TIMPANI_TRIG_ALL */
    uint16_t execution_model;  /* TT/CBS; Source/Successor 역할과 독립 */
    uint16_t reserved;
    struct timpani_out_edge out_edges[TIMPANI_MAX_OUT_EDGES];
};

/* 후방 확장 header (40B) — byte 1296에 배치 */
struct timpani_pipeline_header {
    uint32_t magic;              /* TIMPANI_PIPELINE_MAGIC (무효화/종료 시 0) */
    uint16_t abi_version;        /* TIMPANI_PIPELINE_ABI_VERSION */
    uint16_t reserved;
    uint32_t abi_size;           /* 전체 struct timpani_ttsched_shm 크기 (3640B) */
    uint32_t publication_guard;  /* bit31=writer pending, 하위 31bit=활성 write commit 수 */
    uint64_t instance_id;        /* SHM 객체 고유 식별자 (0 불가; 교체·재생성 시 신규 발급) */
    uint64_t origin_epoch_ns;    /* 게시자 기록 진단·Phase 1 epoch 메타데이터 (RT fast-path 미로드, job_token 원천 아님) */
    uint64_t hyperperiod_us;     /* 게시자 검증(> 0) 진단·Phase 1 고정 스케줄 hyperperiod (us; RT fast-path 미로드) */
};

struct timpani_ttsched_shm {
    uint32_t magic;      /* 안정 게시 완료 시 TIMPANI_TTSCHED_MAGIC, 게시 중/종료 시 0 */
    uint32_t n_tasks;    /* 점유 슬롯 상한 인덱스 + 1 */
    uint32_t generation; /* 홀수 = 게시 중, 짝수(>0) = 안정 게시 상태 */
    uint32_t version;    /* TIMPANI_TTSCHED_VERSION (2U) — sample-apps/src/libttsched.h 정합 */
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

새 client는 비RT 초기화 경로인 `void ttsched_init(void)`에서만 `fstat()`로
SHM 크기를 확인하고 `sizeof(struct timpani_ttsched_shm)`로 맹목 매핑하는
대신 **검증된 tier 크기(`map_size`)로만 `mmap()`**한다(`1,296B` legacy 객체의
`g_has_releases` 오판 및 `SIGBUS` 방지):
- `< 784B`(`TIMPANI_TTSCHED_TASKS_ONLY_SIZE`): `mmap()` 미수행, `g_shm_init_errno = EINVAL` 기록(후속 Pipeline API `EINVAL`, TT 경로 미진입).
- `784..1295B`: `map_size = 784`, `g_has_releases = 0`, `g_shm_pipeline_capable = 0` (기존 TT counter wait만 사용, Pipeline API `ENOTSUP`).
- `1296..3639B`: `map_size = 1296`, `g_has_releases = 1`, `g_shm_pipeline_capable = 0` (`releases[32]` 보존, Pipeline API `ENOTSUP`).
- `>= 3640B`(`TIMPANI_TTSCHED_PIPELINE_SIZE`): `map_size = 3640`, `g_has_releases = 1`, `g_shm_pipeline_capable = 1` (Pipeline API 활성화).
`unmap_shm()`과 `pthread_key` destructor는 모두 저장된 `g_shm_map_size`로 `munmap()`한다. 이후 RT critical path(`release_source`, `signal_ready`,
`wait_data`, `current_job_token`)는 `shm_open`/`fstat`/`close` 같은 VFS/fd
시스템 콜을 일절 호출하지 않고 순수 사용자 공간 원자 로드
(`g_shm_pipeline_capable`, `shm->magic`, **`shm->version == TIMPANI_TTSCHED_VERSION (2U)`**, 짝수 `generation`,
`pipeline_header.{magic, abi_version, abi_size, instance_id}`,
`publication_guard`)와 16바이트 원자 이름 비교(`atomic_name_equals`)만으로
ABI·세대·신원·교체/무효화를 검증한다. `origin_epoch_ns`와
`hyperperiod_us`는 게시자(`Timpani-N`)가 게시 전 `hyperperiod_us > 0`을 검증해
40B 헤더에 기록하는 진단·Phase 1 메타데이터이며, RT fast-path에서는
불필요한 추가 로드를 하지 않는다.

live SHM object는 수명 동안 고정 크기다. `Timpani-N`은 full-layout mapping을
게시하기 전에 전체 ABI 크기(`3,640`B)로 생성하고, client가 mapping할 수 있는
동안 크기를 그 아래로 `ftruncate()`해서는 안 된다(no-shrink 불변량).
교체·종료 시에는 `WRITER_PENDING` 설정, active commit drain(최대
`TIMPANI_PUB_SHUTDOWN_DRAIN_MS = 50 ms`), `shm->magic = 0`·
`pipeline_header.magic = 0` 무효화, 모든 슬롯
(`0..TIMPANI_MAX_TASKS-1`)의 `tasks[i].counter` 및
`pipeline[i].dispatch_counter`에 대한 `FUTEX_WAKE(..., INT_MAX)` 뒤 구 object를
`ftruncate()`하거나 in-place 덮어쓰지 않고 `shm_unlink()`하며, 신규 객체는
`O_CREAT | O_EXCL`과 새 `instance_id`로 생성한다. 구 mapping을 보유한 client는
다음 RT 호출에서 `magic == 0`·`WRITER_PENDING` 또는 `instance_id` 불일치를
원자 로드로 즉시 탐지해 `ESTALE`을 반환하고, 비RT 제어 경로에서
`ttsched_init()`을 재호출해 새 객체로 재연결한다.

`publication_guard`는 extension header 안에서 쓰기 commit(`ttsched_release_source()`, `ttsched_current_job_token()`, `ttsched_signal_ready()` 및 `Timer Master` `Phase0RtPort::fire()` L1 어댑터)과 게시 세대 전환 사이의 TOCTOU를 막는다. 게시자는 `TIMPANI_PUB_WRITER_PENDING` 비트를 원자적으로 켜 새 쓰기 commit을 차단하고, 기존 활성 commit이 `0`이 될 때까지 제한된 시간(`effective_pub_drain_timeout_us(H) = min(5 ms, H/4)`, 종료/교체 시 `50 ms`)만 대기한 뒤 `magic = 0`·`version = 2U`·홀수 `generation`으로 SHM을 갱신한다. 이미 guard에 진입한 in-flight writer는 각 CAS/wake 직전 `WRITER_PENDING`을 제외한 `pipeline_commit_alive()`를 확인하므로 정상 drain 중에도 commit+wake를 온전히 완결한 뒤 `pipeline_commit_exit()`로 drain을 정상 종료한다. 반면 SHM에 쓰지 않는 `ttsched_wait_data()`는 `publication_guard`에 쓰지 않는 **읽기 전용 seqlock** 경로를 사용하여 `O_RDONLY`(`PROT_READ`) 매핑에서도 `SIGSEGV`나 소비자 크래시에 의한 guard 누수 없이 안전하게 동작한다.

---

## 3. L-DD-P0-02 — `libttsched` 동기화 및 안정 게시 확인 (`libttsched.c`)

### 3.1 SHM 매핑, 배포 권한 모델 및 공개 API 계약

- 기존 공개 API는 유지한다: `void ttsched_init(void)` 시그니처와 기존 TT 경로용 `O_RDONLY` fallback을 보존하고, 일반 비-Pipeline TT 태스크와 784B/1296B 레거시 매핑에 대한 `int ttsched_wait_next_period(void)` 시그니처 및 동작을 그대로 유지한다(단, 재매핑/종료 `munmap` 크기는 `g_shm_map_size`를 사용하고 `g_shm_mapping = {NULL, 0}`을 함께 갱신해 double-`munmap`을 방지한다). `g_shm_pipeline_capable == 1`이고 호출자 슬롯이 **L1 Pipeline Source**(`required_mask == 0U && num_out_edges > 0U && execution_model == TIMPANI_EXEC_TT`)인 경우에는 `ttsched_wait_next_period()`가 **영구 커서 기반 release-aware Source 대기 프로토콜**(`g_last_task_counter` / `g_task_counter_synced`)으로 분기하여 `ttsched_init()`과 첫 대기 사이에 첫 release(`PUBLISHED(0)`, `tasks[idx].counter: 0 -> 1`)가 먼저 발생해도 `1`을 snapshot하고 영구 교착(stall)되지 않고 즉시 소비한다.
- `void ttsched_init(void)` 시작 시 기존 `g_shm_mapping.addr != NULL`이면 `munmap(g_shm_mapping.addr, g_shm_mapping.size)`를 수행한 뒤 **전체 TLS 캐시를 일괄 리셋**한다(`g_shm`, `g_shm_mapping`, `g_shm_map_size`, `g_shm_pipeline_capable`, `g_has_releases`, `g_shm_writable`, `g_shm_instance_id`, `g_shm_generation`, `g_task_idx`, `g_last_dispatch_counter`, `g_dispatch_counter_synced`, `g_last_task_counter`, `g_task_counter_synced`, `g_has_consumed_token`, `g_consumed_token`, `g_attached_before_publish`, `g_late_attach`, `g_adapter_authorized_mask`, `g_job.deadline_ns = 0`, `g_shm_init_errno`). 이후 비RT 경로에서 `shm_open()` → `fstat()`로 실제 객체 크기를 1회 확인한다. `st_size < TIMPANI_TTSCHED_TASKS_ONLY_SIZE`(`784B`)이면 `close(fd); g_shm_init_errno = EINVAL; errno = EINVAL; return;`으로 실패를 기록한다(`g_shm_mapping.addr == NULL` 보장). 그 외에는 `min(st_size, sizeof(struct timpani_ttsched_shm))` 크기로 `mmap()`하고 **`mmap()` 직후 SHM 파일 디스크립터를 즉시 `close()`** 한다. `st_size >= TIMPANI_TTSCHED_LEGACY_SIZE`(`1296B`)이면 `g_has_releases = 1`, 그리고 **`st_size >= sizeof(struct timpani_ttsched_shm)`(`3640B`)의 검증된 매핑 크기만으로 `g_shm_pipeline_capable = 1`**을 설정한다(초기화 시점의 extension ABI 게시 완료를 요구하지 않으며, 게시·확장 ABI 유효성은 최초 RT 사용 시 `read_stable_pipeline_gen()`이 순수 원자 로드로 검증한다). 784B/1296B legacy mapping은 Pipeline extension에 접근하지 않는다.
- Pipeline-capable `ttsched_init()`(`g_shm_pipeline_capable == 1`)은 엄격한 Phase 0 attach admission을 적용한다:
  - **미게시 SHM (`read_stable_pipeline_gen()`이 `ESTALE` 반환 — `magic == 0`, 홀수/0 `generation`, `pipeline_header.magic == 0`, 또는 `WRITER_PENDING`):** `g_shm_pipeline_capable = 1`을 유지하고 `g_shm_generation = 0U`, `g_last_dispatch_counter = 0U`, `g_dispatch_counter_synced = 0`, `g_last_task_counter = 0U`, `g_task_counter_synced = 0`, `g_late_attach = 0`, `g_adapter_authorized_mask = 0U`, **`g_attached_before_publish = 1`**을 설정해 최초 유효 세대 진입 시 확장 ABI를 원자 검증하고 cursor `0`에서 시작한다.
  - **게시됐으나 version skew 또는 확장 ABI 오류 (`read_stable_pipeline_gen()`이 `ENOTSUP`/`EINVAL` 반환):** `g_shm_pipeline_capable = 1`을 유지하고 `g_attached_before_publish = 0`, `g_shm_generation = 0U`로 두어 후속 RT 호출이 `read_stable_pipeline_gen()`에서 정확한 `ENOTSUP`/`EINVAL`을 반환하게 한다.
  - **안정 게시 존재 + 자기 슬롯 `idx >= 0` 존재:** 미활성 상태(`dispatch_counter == 0 && ready_state == 0`, Source `(ready_state & TIMPANI_SOURCE_HAS_TOKEN) == 0 && tasks[idx].counter == 0`)에서만 부착을 허용한다. 미활성 합격 시 **`g_shm_generation = gen`, `g_shm_instance_id = inst`, `g_task_idx = idx`, `g_last_dispatch_counter = 0U`, `g_dispatch_counter_synced = 1`, `g_last_task_counter = 0U`, `g_task_counter_synced = 1`, `g_attached_before_publish = 0`, `g_late_attach = 0`을 즉시 TLS에 바인딩**해 첫 `wait_data()` 전 dispatch(`0 -> 1`)나 첫 `ttsched_wait_next_period()` 전 L1 Source release(`PUBLISHED(0)`, `tasks[idx].counter: 0 -> 1`)에도 교착이나 `ENOTSUP` 오거절 없이 token `0`을 정상 소비한다. 이미 활성 상태(`dispatch_counter > 0 || ready_state != 0`, 또는 Source `HAS_TOKEN != 0 || tasks[idx].counter != 0`)이면 **`g_late_attach = 1`**을 기록해 4개 Pipeline API 및 L1 Source 대기 경로 모두가 `publication_guard` 획득 전 **`ENOTSUP`**을 반환한다(Phase 0 활성 세대 late attach 미지원; chain-level resync는 Phase 1/2).
  - **안정 게시 존재 + 자기 슬롯 부재 (`idx < 0`, 외부 L2 이벤트 어댑터 등):** `g_shm_generation = 0U`, `g_shm_instance_id = inst`, `g_task_idx = -1`, `g_dispatch_counter_synced = 0`, `g_task_counter_synced = 0`, `g_attached_before_publish = 0`, `g_late_attach = 0`, `g_adapter_authorized_mask = 0U`를 설정해 `ttsched_release_source()`가 `publication_guard` 획득 전에 `pipeline_precheck_release_target()`(`0` guard 쓰기)으로 슬롯별 late-attach 검증을 수행하고 guard 내부에서 재검증하게 한다.
- **스레드 종료 시 리소스 해제**: thread-local 매핑 상태(`g_shm`, `g_shm_map_size`)는 프로세스당 1회 `pthread_once`로 등록한 `pthread_key_create()` destructor에 연결해, 워커 스레드 종료 시 자동으로 `munmap(g_shm, g_shm_map_size)`를 수행함으로써 VMA/fd 누수를 차단한다.
- RT 경로(`ttsched_release_source()`, `ttsched_signal_ready()`, `ttsched_wait_data()`, `ttsched_current_job_token()`, `ttsched_wait_next_period()`의 L1 Pipeline Source 경로)에서는 `shm_open`/`fstat`/`close`를 호출하지 않는다. 4개 Pipeline API 모두 `publication_guard` 획득 전에 공통 **`pipeline_api_precheck(requires_write)`** 헬퍼를 호출(`wait_data()` 진입 시 미보고 L1 `TIMPANI_TT_COMPLETE_OP` 완료를 TLS `&g_job`에 선행 보고한 직후)해 `!g_shm`이면 `errno = (g_shm_init_errno != 0) ? g_shm_init_errno : ENOTSUP`, `!g_shm_pipeline_capable || g_late_attach`이면 `errno = ENOTSUP`, `requires_write && !g_shm_writable`이면 `errno = EACCES`를 guard 진입 `0`회·상태 불변으로 즉시 반환한다. 또한 `ttsched_release_source()`는 `pipeline_commit_enter()` 호출 전에 읽기 전용 seqlock 사전 검사 **`pipeline_precheck_release_target(g_shm, task_name)`**를 실행해 미지원 또는 이미 활성인 대상 Source에서 `publication_guard` 쓰기 `0`회로 `ENOTSUP`/`EINVAL`/`ENOENT`/`ESTALE`을 반환하며, guard 내부 재검증과 첫 CAS 성공 후 `g_adapter_authorized_mask |= (1U << idx)` 마킹을 유지한다. 모든 쓰기 CAS 시도(`release_source`, `current_job_token`, `signal_ready`)는 CAS 직전에 `pipeline_commit_alive()`를 검증하고, 순수 원자 로드와 `atomic_name_equals`로 `publication_guard`의 `WRITER_PENDING`, `shm->magic`, **`shm->version == TIMPANI_TTSCHED_VERSION (2U)`**(skew 시 1회 진단 로그 후 `ENOTSUP`), 짝수 `generation`, `pipeline_header.{magic, abi_version, abi_size, instance_id}`를 검증한다.
- 실패한 Pipeline 호출은 RT 경로에서 silently remap/reopen하거나 바인딩된 세대(`g_shm_generation != 0U`)와 다른 새 세대를 암묵 채택하지 않는다. `ESTALE`을 받은 caller는 비RT 제어 경로에서 `ttsched_init()`을 재호출해 `g_shm_map_size`로 `munmap()`하고 전체 TLS를 리셋한 뒤 `/timpani_ttsched`를 다시 연다.
- **읽기 전용(`O_RDONLY`) vs 쓰기(`O_RDWR`) 권한 및 배포 모델**:
  - Pipeline Source(`num_out_edges > 0`), L2 Source 이벤트 어댑터/시험 생성기 및 중계 Successor는 `O_RDWR` + `PROT_READ|PROT_WRITE`로 매핑하며, 쓰기 권한이 없으면 `g_shm_writable = 0`으로 `O_RDONLY` fallback한다.
  - `ttsched_current_job_token()`은 Source 슬롯 `ready_state`에 destructive `PUBLISHED -> CLAIMED` CAS를 수행하므로(그리고 모든 Pipeline Source는 `ttsched_signal_ready()`용 `O_RDWR`이 필수이므로) `ttsched_current_job_token()`, `ttsched_signal_ready()`, `ttsched_release_source()` 모두 `O_RDWR` 필수이며 `O_RDONLY` 매핑에서 `EACCES`를 반환한다. 읽기 전용 Pipeline Successor/Sink는 SHM에 쓰지 않는 읽기 전용 seqlock 기반 `ttsched_wait_data()`를 호출하고, 일반 TT Task는 `ttsched_wait_next_period()`를 사용한다.
  - `Timpani-N`만 SHM 생성·`ftruncate()`·`shm_unlink()` 수명 주기를 소유한다. 생산 배포용 `/dev/shm/timpani_ttsched` 권한 모델은 **소유자 UID `timpani-n`(`rw-`) + POSIX ACL/전용 그룹 분리(`g:timpani-pub:rw-`, `g:timpani-sub:r--`, other `---`)**(ACL 미지원 시 `0660` + RO 바인드 마운트)를 표준으로 하며 로컬 회귀 시험은 `0666`을 허용한다. `008` SHM v2(`176KB`, `"TIMQ"`, `0666`)와의 통합 ABI/권한 조율은 향후 `008` SHM v2 PR에서 수행한다.
  - **Phase 0 trust boundary**: `timpani-pub` 그룹은 상호 신뢰된 cooperative writer만 포함해야 하며 비신뢰 workload는 반드시 `timpani-sub`(`O_RDONLY`) 경로를 사용한다.
- 공개 API 시그니처 *(2026-12-02 Phase 0 설계 승인 완료, `OI-DD-02`)*:
  ```c
  void ttsched_init(void);                            /* 기존 시그니처 유지 (g_shm_init_errno 보존, tier별 mmap) */
  int ttsched_wait_next_period(void);                 /* 기존 TT API, 변경 없음 */
  int ttsched_release_source(const char *task_name,
                             uint32_t job_token);     /* L2 CBS Source CAS FREE->PUBLISHED (O_RDWR 필수) */
  int ttsched_current_job_token(uint32_t *job_token); /* L1/L2 Source destructive CAS PUBLISHED->CLAIMED (O_RDWR 필수) */
  int ttsched_wait_data(uint32_t *job_token);         /* Successor 읽기 전용 seqlock FIFO 대기 (O_RDONLY 가능, late attach ENOTSUP) */
  int ttsched_signal_ready(uint32_t job_token);       /* 완료 commit + Source CLAIMED->FREE + L1 EOVERFLOW 검사 (O_RDWR 필수) */
  ```
- 신규 API는 실패 시 `-1`과 `errno`를 반환한다: `EACCES`(`release_source`/`current_job_token`/`signal_ready` 쓰기 권한 없음), `ENOTSUP`(784B/1296B legacy mapping, `shm->version != 2U` skew, 미지원 Pipeline ABI version, Phase 0 활성 세대 late attach), `EINVAL`(NULL/잘못된 인자, `< 784B` 초기화 실패, extension magic/ABI size, 호출자 이름·슬롯 신원 불일치, Source-role/L1 `release_source` 오호출 또는 outgoing-edge metadata 오류), `ESTALE`(`magic=0`/`WRITER_PENDING`/`instance_id` 변경, 제어 wake, 바인딩 세대 불일치, 역행·불연속 Source token, `CLAIMED(k) -> FREE(k)` 완료 이후의 반복 Source `signal_ready(k)`, 중간 Successor의 미수신·미래·불일치 `signal_ready()` token, 또는 Successor 비활성 job token), `EALREADY`(중복 `release_source(k)` 또는 호출자가 유효 상태를 유지한 채 발생하는 활성 중복 선행 비트), `EAGAIN`(commit contention, Source 미발행·중복 claim, 성공적인 `wait_data()` 이전 중간 Successor의 `signal_ready()` 호출, 미소비/진행 중 Source release), `EOVERFLOW`(L1 Successor 대상 `signal_ready()` preflight에서 이미 `pending >= 1`, 또는 `wait_data()` cursor/출력 갱신 전 `(uint32_t)(cur - token) > 1U` backlog), `ENOENT`(대상/호출자 Task 슬롯 미존재).
- **Sink 태스크의 `ttsched_signal_ready()` 호출 규약**: `num_out_edges == 0`인 Sink 태스크가 완료 직후 관행적으로 `ttsched_signal_ready(job_token)`를 호출할 경우, 쓰기 권한·SHM ABI/세대·`n_tasks`·자기 슬롯 신원(`atomic_name_equals(tasks[g_task_idx].name, g_my_name)`)을 정상 검증한 뒤 outgoing-edge 변경 없이 `0`(안전한 no-op)을 반환한다. 단, `O_RDONLY` 매핑 Sink는 `signal_ready()`를 호출하지 않으며 호출 시 `EACCES`를 반환한다.
- `ttsched_signal_ready()`는 첫 `ready_state` 변경 전에 제한된 stack plan에 전체 outgoing-edge 목록을 snapshot·검증한다. 검증 대상은 `n_tasks`, `num_out_edges`, `dst_slot_idx`, self/중복 destination, `bit_idx`, `required_mask` 하위 16비트 유효성 및 소속, `trigger_mode`, `execution_model`, 각 destination의 token/중복 bit 상태다. 어느 edge에서라도 실패하면 predecessor mask, dispatch counter, futex wake가 하나도 바뀌지 않은 채 `-1`을 반환하며, CBS dispatch counter와 wake는 모든 edge CAS가 끝나거나 동시 동일 호출에 의해 완료된 뒤에만 수행한다.
- **공통 `job_token` 도메인 및 호출 시점 규약**: Phase 0에서 `job_token`은 현재 `ready_sequence`에 대응하는 32비트 논리 activation ordinal이며 timestamp나 Task-local 호출 횟수가 아니다. L1 Source는 `Timer Master`가 `start()` 시점에 모든 CPU 스레드가 공유하는 단일 `base_cycle_start`를 확정한 뒤 Source별 파이프라인 주기 단위 activation ordinal `k`(`0, 1, 2, ...`, 슬롯 발화마다 `+1`)를 stamp하고, L2 CBS Source는 `O_RDWR`(`timpani-pub`) 권한의 이벤트 어댑터/시험 생성기가 `ttsched_release_source(task_name, k)`(`required_mask == 0 && num_out_edges > 0 && execution_model == TIMPANI_EXEC_CBS` 검증)로 `k`를 stamp한 뒤 기존 이벤트 경로로 Task를 깨운다. 같은 고정 주기 `H` Pipeline의 L1/L2 Source는 **활성화 직후** `ttsched_current_job_token(&token)`을 1회 호출해 이 release snapshot을 읽고 처리 완료 후 `ttsched_signal_ready(token)`에 전달한다(`wake_delay < Source_period` 전제). `origin_epoch_ns`, `hyperperiod_us`, `CLOCK_REALTIME` 또는 앱-local counter로 token을 다시 계산해서는 안 되며, release 표식이 없는 상태에서 `current_job_token()`을 호출하면 상태 변경 없이 `EAGAIN`을 반환한다. Successor는 `ttsched_wait_data(&token)`이 FIFO 순차로 반환한 `token`을 그대로 다음 단계 `ttsched_signal_ready(token)`에 전달한다. Harmonic 주기-token 매핑은 Phase 1에서 정의한다.
- **애플리케이션 소유 payload 계약**:
  - 009/libttsched는 payload를 저장·복사·파싱하지 않으며 payload 위치, 자료 구조, producer/consumer ownership acknowledgement API를 소유하지 않는다.
  - Producer는 `job_token`에 대응하는 payload slot에 최종 내용을 모두 기록하고 필요한 application memory barrier를 완료한 뒤에만 `ttsched_signal_ready(job_token)`을 호출한다.
  - Source/Successor의 ready CAS와 `dispatch_counter`의 release/acquire 순서가 이후 `wait_data(token)` 또는 TT/CBS dispatch 소비에 대한 visibility edge를 형성한다. Consumer는 token 취득 전 payload를 읽어서는 안 된다.
  - Producer는 해당 token을 받아 처리 중인 모든 직속 Successor가 완료됨을 애플리케이션 소유 ack/ownership 메커니즘으로 확인하기 전 동일 payload slot을 overwrite하지 않는다. Phase 0 PoC는 pending `<= 1` 전제를 반영해 최소 2개의 token-addressed slot을 사용한다.
  - `signal_ready()` 거절(`EALREADY`, `ESTALE`, `EINVAL` 등)은 새 payload를 승인하지 않는다. Producer는 거절된 payload가 활성 token의 승인된 payload를 덮어쓰지 않도록 애플리케이션 버퍼를 격리한다.
  - 009는 payload 내용·generation 일치·overwrite를 직접 검증하지 않는다. 이 애플리케이션 계약 위반은 Phase 0 시험 전제 이탈이자 payload correctness 미보장 사례다.

### 3.2 안정 세대 확인, `ttsched_release_source()`, `ttsched_current_job_token()`, `ttsched_signal_ready()` 및 `ttsched_wait_data()` 상세 로직

```c
/* 스레드 종료 시 thread-local SHM 매핑을 자동 해제하는 destructor */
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

/* 참고: void ttsched_init(void)는 시작 시 기존 g_shm_mapping.addr != NULL이면
 * munmap(g_shm_mapping.addr, g_shm_mapping.size) 후 전체 TLS(g_shm,
 * g_shm_mapping, g_shm_map_size, g_has_releases, g_shm_pipeline_capable,
 * g_shm_writable, g_shm_instance_id, g_shm_generation, g_task_idx,
 * g_last_dispatch_counter, g_dispatch_counter_synced, g_last_task_counter,
 * g_task_counter_synced, g_has_consumed_token, g_consumed_token,
 * g_attached_before_publish, g_late_attach, g_adapter_authorized_mask,
 * g_job.deadline_ns = 0, g_shm_init_errno)를 일괄 리셋한다.
 * 비RT 경로에서 shm_open() -> fstat()로 크기를 1회 검증해
 * st_size < TIMPANI_TTSCHED_TASKS_ONLY_SIZE (784B)이면 close(fd);
 * g_shm_init_errno = EINVAL; errno = EINVAL; return;(g_shm_mapping.addr == NULL
 * 보장 -> double-munmap 방지). 그 외에는 min(st_size, sizeof(struct
 * timpani_ttsched_shm))로 mmap() 직후 fd를 즉시 close()하고
 * pthread_once/pthread_setspecific로 스레드 종료 해제를 등록한다.
 * 매핑 능력은 검증된 크기만으로 결정한다:
 *   g_has_releases         = (g_shm_map_size >= TIMPANI_TTSCHED_LEGACY_SIZE);
 *   g_shm_pipeline_capable = (g_shm_map_size >= sizeof(struct timpani_ttsched_shm));
 * (초기화 시 extension ABI 게시 완료를 요구하지 않고, read_stable_pipeline_gen()이
 * 최초 RT 사용 시 게시/ABI 유효성을 원자 검증한다.)
 * g_shm_pipeline_capable == 1일 때 Phase 0 attach admission을 적용한다:
 *  - Case A: SHM 미게시(read_stable_pipeline_gen()이 ESTALE 반환):
 *    g_shm_generation = 0U; g_last_dispatch_counter = 0U;
 *    g_dispatch_counter_synced = 0; g_last_task_counter = 0U;
 *    g_task_counter_synced = 0; g_attached_before_publish = 1;
 *    g_late_attach = 0; g_adapter_authorized_mask = 0U;
 *  - Case B: 게시됐으나 version skew/ABI 오류(ENOTSUP/EINVAL):
 *    g_shm_pipeline_capable = 1 유지, g_attached_before_publish = 0;
 *    후속 RT 호출이 정확한 ENOTSUP/EINVAL을 반환한다.
 *  - Case C1: 안정 게시 존재 + 자기 슬롯 idx >= 0 존재:
 *    읽기 전용 seqlock으로 미활성 여부 확인(Source: !source_has_token(st) &&
 *    tasks_counter == 0U; Successor/Sink: cur == 0U && st == 0ULL).
 *    미활성 합격 시 즉시 TLS에 바인딩:
 *      g_shm_generation = gen; g_shm_instance_id = inst; g_task_idx = idx;
 *      g_last_dispatch_counter = 0U; g_dispatch_counter_synced = 1;
 *      g_last_task_counter = 0U; g_task_counter_synced = 1;
 *      g_attached_before_publish = 0; g_late_attach = 0;
 *    (첫 wait_data() 전 dispatch나 첫 L1 Source wait_next_period() 전 release에도
 *    교착 없이 token 0 정상 소비).
 *    이미 활성이면 g_late_attach = 1을 설정해 4개 Pipeline API 및 L1 Source
 *    대기가 guard 획득 전 ENOTSUP을 반환한다.
 *  - Case C2: 안정 게시 존재 + 자기 슬롯 부재(idx < 0, 외부 L2 어댑터 등):
 *    g_shm_generation = 0U, g_shm_instance_id = inst, g_attached_before_publish = 0,
 *    g_adapter_authorized_mask = 0U 유지; release_source()가 guard 진입 전
 *    pipeline_precheck_release_target()으로 슬롯별 검증.
 * 기존 ttsched_wait_next_period()의 munmap 크기도 g_shm_map_size를 사용하고
 * g_shm_mapping = { NULL, 0 }을 함께 갱신한다. */

/* acquire 순서로 안정 게시 상태(유효 magic + version == 2U + 0이 아닌 짝수 generation) 확인 */
static inline int read_stable_gen(const volatile struct timpani_ttsched_shm* shm,
                                  uint32_t* out_gen)
{
    uint32_t magic   = __atomic_load_n(&shm->magic, __ATOMIC_ACQUIRE);
    uint32_t version = __atomic_load_n(&shm->version, __ATOMIC_ACQUIRE);
    uint32_t gen     = __atomic_load_n(&shm->generation, __ATOMIC_ACQUIRE);
    if (magic == TIMPANI_TTSCHED_MAGIC && version != TIMPANI_TTSCHED_VERSION) {
        /* sample-apps/src/libttsched.c와 동일한 1회 version-skew 진단 로그 */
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

/* RT 경로 무-VFS 순수 원자 검증: ABI·세대·WRITER_PENDING·instance_id 확인 */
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

/* 이미 publication_guard를 보유한 in-flight writer 전용 생사 확인.
 * 정상 drain(WRITER_PENDING=1) 중에는 commit+wake를 완결하고,
 * Safe Abandonment(magic=0 / pipeline_header.magic=0) 또는
 * 세대·instance_id 변경 시에만 중단한다. */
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

/* RT 경로용 16바이트 NUL padding 정확 비교. */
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

/* 4개 Pipeline API 공통 진입 사전검사 (publication_guard 획득 전) */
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

/* 쓰기 경로(release_source, current_job_token, signal_ready) 전용 commit guard 진입 (O_RDWR 필수) */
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
        pipeline_commit_exit(shm); /* Lost Wakeup 방지 */
        errno = ESTALE;
        return -1;
    }
    if ((guard_before & TIMPANI_PUB_ACTIVE_MASK) ==
            TIMPANI_PUB_ACTIVE_MASK) {
        pipeline_commit_exit(shm); /* Lost Wakeup 방지 */
        errno = EAGAIN;
        return -1;
    }

    uint32_t confirmed_gen;
    uint64_t confirmed_inst;
    if (read_stable_pipeline_gen(shm, &confirmed_gen, &confirmed_inst) != 0) {
        int saved_errno = errno;
        pipeline_commit_exit(shm); /* Lost Wakeup 방지 */
        errno = saved_errno;
        return -1;
    }
    if (confirmed_gen != expected_gen || confirmed_inst != expected_inst) {
        pipeline_commit_exit(shm); /* Lost Wakeup 방지 */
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

/* publication_guard 획득 전 읽기 전용 seqlock 타깃 사전 검사 (guard 쓰기 0회).
 * late-attached 활성 대상(ENOTSUP), 비-CBS/L1 대상(EINVAL), 부재 슬롯(ENOENT),
 * 세대 불일치(ESTALE)를 publication_guard 변경 없이 거절한다. */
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

/* L2 CBS Pipeline Source 이벤트 어댑터/시험 생성기 전용 stamp (O_RDWR 필요).
 * 기존 이벤트 wake 직전에 Source 슬롯 ready_state에 activation ordinal을 기록한다. */
int ttsched_release_source(const char* task_name, uint32_t job_token)
{
    if (!task_name || task_name[0] == '\0' || strnlen(task_name, 16) > 15U) {
        errno = EINVAL;
        return -1;
    }
    if (pipeline_api_precheck(1) != 0)
        return -1;
    if (pipeline_precheck_release_target(g_shm, task_name) != 0)
        return -1; /* late-attach / 무효 대상에서 publication_guard 쓰기 0회 */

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
    /* L1 TT Source는 Timer Master가 소유하므로 TIMPANI_EXEC_CBS만 허용 */
    if (required_mask != 0U || num_out_edges == 0U ||
        num_out_edges > TIMPANI_MAX_OUT_EDGES ||
        exec_model != TIMPANI_EXEC_CBS) {
        errno = EINVAL;
        goto out;
    }

    if (pipeline_commit_alive(g_shm, gen, inst) != 0)
        goto out;

    /* R-01: 64비트 CAS FREE -> PUBLISHED(job_token); 중복/역행/미소비 거절 */
    uint32_t slot_bit = (1U << (uint32_t)idx);
    uint64_t old_state = __atomic_load_n(
        (const uint64_t*)&src->ready_state, __ATOMIC_ACQUIRE);
    /* 외부 어댑터 슬롯·바인딩 세대 단위 late-attach 검증 (변경 전 거절) */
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
            g_adapter_authorized_mask |= slot_bit; /* 첫 CAS 성공 후에만 해당 슬롯 인가 */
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

/* L1/L2 Source 공통 job_token destructive claim — PUBLISHED -> CLAIMED CAS (O_RDWR 필수, 무-VFS) */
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
            goto out; /* 첫 시도를 포함한 모든 claim CAS 직전 무효화·abandon 거절 */
        if (!source_has_token(old_state) ||
            source_state_bits(old_state) != TIMPANI_SOURCE_STATE_PUBLISHED) {
            errno = EAGAIN; /* 미발행(FREE) 또는 이미 claim됨(CLAIMED) */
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

/* ttsched_wait_data() 전용 읽기 전용 seqlock 스냅샷 (publication_guard 미기록) */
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

/* L1 Successor deadline용 유한 lock-free 읽기 전용 seqlock (expected_counter == token + 1U 일치) */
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
            continue; /* writer seqlock 갱신 중; 유한 spin (RT 경로 usleep 금지) */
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

/* ttsched_wait_next_period() 내부 L1 Pipeline Source 대기용 읽기 전용 seqlock 스냅샷.
 * L1 Pipeline Source면 0, 일반 비-Pipeline TT fallback이면 1, 오류면 -1과 errno 반환. */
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
        return 1; /* 일반 비-Pipeline TT 태스크 */
    }

    *out_gen = gen_before;
    *out_inst = inst_before;
    *out_idx = idx;
    *out_task_counter = cur;
    *out_ready_state = st;
    return 0;
}

/* L1 Pipeline Source용 영구 커서 기반 release-aware 대기 프로토콜 (ttsched_wait_next_period()
 * 진입 시 미보고 g_job TIMPANI_TT_COMPLETE_OP 완료 보고 직후 실행).
 * 이미 발행된 첫 release(PUBLISHED(0), tasks[idx].counter: 0 -> 1)를 교착 없이 소비하고,
 * 무-timeout FUTEX_WAIT와 retired 객체 tasks[i].counter++ control kick을 결합한다. */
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
            return rc; /* -1 오류(ESTALE/ENOTSUP/...) 또는 1 일반 TT fallback */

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

/* Successor 대기 API — O_RDONLY(PROT_READ), L1 deadline/완료 보고 및 FIFO 순차 소비 지원 */
int ttsched_wait_data(uint32_t* job_token)
{
    if (!job_token) {
        errno = EINVAL;
        return -1;
    }
    /* 직전 dispatched L1 Successor job 완료 보고(O_RDONLY-safe: TLS &g_job);
     * retire/ESTALE 직전 마친 마지막 job의 deadline miss를 보존하기 위해 precheck 전 실행. */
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

        /* 이미 바인딩된 세대와 다르거나 대기 중 세대가 바뀌면 즉시 ESTALE */
        if ((has_waited && gen != wait_gen) ||
            (g_shm_generation != 0U && gen != g_shm_generation)) {
            errno = ESTALE;
            return -1;
        }

        if (g_shm_instance_id == 0ULL)
            g_shm_instance_id = inst;

        /* R-04 Phase 0 attach admission: 게시 전 부착 또는 미활성
         * (!slot_has_activated(st) && cur == 0 && st == 0; UINT32_MAX -> 0 wrap-safe)만
         * cursor 0으로 허용하며, 활성 세대 late attach는 ENOTSUP으로 거절한다. */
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
            /* R-02: cursor/출력 갱신 전에 Phase 0 pending > 1 backlog를 EOVERFLOW로 거절.
             * 직전 L1 g_job.deadline_ns는 함수 진입 시 이미 보고·0 클리어되었으므로,
             * 오류 시 cursor, *job_token, SHM 및 완료 보고 이후 상태의 g_job(0)이 불변이다. */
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
                    return -1; /* cursor, *job_token 및 완료 보고 후 g_job(0) 불변 */
                }
            }
            g_job.deadline_ns = deadline; /* L2 CBS는 0; L1 TT는 CLOCK_TAI deadline */
            g_last_dispatch_counter = token + 1U;
            g_has_consumed_token = 1;
            g_consumed_token = token;
            *job_token = token;
            return 0;
        }

        wait_gen = gen;
        has_waited = 1;
        /* 무-timeout FUTEX_WAIT로 L1 TT 대기자의 슬롯 외 주기 깨움/CBS 선점을 제거한다.
         * Retire-on-Transition 하에서 활성 Pipeline 객체는 in-place 리셋되지 않고,
         * 교체·종료 시 magic=0(tt_handover_gate = 1 또는 post-stop hold 하) + 영구 보존되는
         * kicked dispatch_counter++ + FUTEX_WAKE(..., INT_MAX) + shm_unlink()를 수행한다.
         * 따라서 cur을 snapshot한 waiter가 0 -> 1 -> 0 ABA reset-before-wait 영구 수면에
         * 빠지지 않고 EAGAIN/깨움으로 이탈해 루프 상단 안정 상태 재검증에서 ESTALE을
         * 반환한다(실행 소비 0, releases[] 미접근). */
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
    /* 최초 바인딩(g_shm_generation == 0U)만 허용; 바인딩된 세대와 다르면 즉시 ESTALE */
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
    /* 슬롯 신원(이름) 원자 재확인 (n_tasks 범위 검증 이후 안전 접근) */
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
        /* Sink 태스크(num_out_edges == 0): 신원·SHM 검증 통과 후 안전한 no-op */
        result = 0;
        goto out;
    }

    /* R-01: 호출자가 Source(required_mask == 0)이면 CLAIMED(job_token) 검증;
     * 중간 Successor(required_mask != 0)이면 첫 fan-out 변경 전에 job_token이
     * 직전 성공적인 wait_data()에서 소비한 토큰과 일치하며 실제 dispatch되었는지 검증 */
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
            errno = EAGAIN; /* 중간 Successor가 아직 wait_data()로 토큰을 소비하지 않음 */
            goto out;
        }
        uint32_t src_disp = __atomic_load_n(
            &src->dispatch_counter, __ATOMIC_ACQUIRE);
        if (job_token != g_consumed_token ||
            !counter_ahead(src_disp, job_token)) {
            errno = ESTALE; /* 미수신·미래 또는 불일치 토큰; fan-out 변경 0회 */
            goto out;
        }
    }

    struct signal_edge_plan plans[TIMPANI_MAX_OUT_EDGES];

    /* 첫 변경 전에 전체 fan-out을 검증하고 preflight한다. */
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
        /* R-02: O_RDONLY 소비자 SHM 쓰기 없이 L1 Successor의 Phase 0 pending <= 1 강제 */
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

    /* Preflight는 여기서 종료한다. 첫 CAS 이후에는 Phase 0 crash transaction을
     * 보장하지 않는다. 이미 guard를 보유한 in-flight writer는 WRITER_PENDING을
     * 제외한 pipeline_commit_alive()로 정상 drain 중 commit+wake를 완결한다. */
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
                break; /* guard 아래 reset 불가이므로 이미 commit됨. */

            uint32_t current_mask = ready_mask(old_state);
            if ((current_mask & plans[i].bit) != 0U)
                break; /* 동시 동일 호출이 이 bit를 설정했다. */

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

    /* 모든 edge CAS가 완료된 뒤에야 wake를 관측 가능하게 한다. */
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
    /* R-01: 모든 edge 성공 후 Source 슬롯 CLAIMED(job_token) -> FREE(job_token) 전이 */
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
    /* TT target: Timer Master가 허용 slot에서 dispatch_counter를 연다. */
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

- **`ttsched_wait_data()` 소비자 규약 요약**:
  1. `publication_guard`에 쓰지 않는 **읽기 전용 seqlock**(`pipeline_read_dispatch_snapshot()`)으로 스냅샷 전후 `read_stable_pipeline_gen()`(짝수 `generation > 0`, `magic`, ABI, `instance_id`, `WRITER_PENDING == 0`) 일치와 16바이트 원자 이름 비교(`atomic_name_equals()`, `n_tasks` 선행 검증 포함)를 확인한다. 따라서 `O_RDONLY`(`PROT_READ`) 매핑에서도 `SIGSEGV`나 C11 데이터 경합 없이 동작하며 소비자 크래시(`SIGKILL`)가 `publication_guard`를 영구 점유하지 않는다.
  2. `ttsched_init()`은 검증된 매핑 크기(`>= 3640B`)만으로 `g_shm_pipeline_capable`을 결정하고 SHM이 아직 미게시인 정상 기동 경로에서 `g_attached_before_publish = 1`을 기록해 최초 유효 세대 진입 시 cursor `0`으로 token `0`을 보존한다. 이미 안정 게시된 SHM에서 자기 슬롯이 존재할 때는 미활성 상태(`!slot_has_activated(st) && cur == 0 && st == 0`, sticky bit 18 `TIMPANI_SLOT_ACTIVATED`로 32비트 `UINT32_MAX -> 0` wrap-safe)만 허용하며, 합격 시 `(g_shm_generation, g_shm_instance_id, g_task_idx, g_last_dispatch_counter = 0U, g_dispatch_counter_synced = 1)`을 즉시 TLS에 바인딩해 `ttsched_init()`과 첫 `wait_data()` 사이에 dispatch가 일어나도 token `0`을 정상 소비한다. 이미 활성화된 세대에 부착하면 `g_late_attach = 1`을 기록해 4개 Pipeline API 모두 `publication_guard` 획득 전에 `ENOTSUP`을 반환한다. `wait_data()` 진입 시(`!job_token` 검증 후, `pipeline_api_precheck(0)` 전) 미보고된 `g_job.deadline_ns != 0`이 있으면 TLS `&g_job`에 `TIMPANI_TT_COMPLETE_OP`를 전송(`O_RDONLY`-safe, BPF `tt_job_complete` `FAULT_DMISS` 변경 0줄 보존)하고 `0`으로 클리어한다. `counter_ahead(cur, g_last_dispatch_counter)`가 참일 때 `wait_data()`는 먼저 `uint32_t gap = (uint32_t)(cur - token); if (gap > 1U)`를 확인해 `g_last_dispatch_counter`, `*job_token`, SHM 및 진입 시 완료 보고 이후 상태(`g_job.deadline_ns == 0`, 새 deadline 미기록) 대비 `g_job`을 변경하지 않고 `-1` / `errno = EOVERFLOW`로 거절한다. L1 TT Successor(`execution_model == TIMPANI_EXEC_TT && g_has_releases`)는 이어서 `pipeline_read_tt_deadline()`으로 `counter == token + 1U`에 일치하는 `releases[idx].deadline_ns`를 `g_job.deadline_ns`에 로드한 뒤 **FIFO 순차 소비(`token = g_last_dispatch_counter; g_last_dispatch_counter = token + 1U; g_has_consumed_token = 1; g_consumed_token = token; *job_token = token`)** 를 수행해 중간 Successor의 `ttsched_signal_ready()` 호출자 토큰 검증용 `g_has_consumed_token`/`g_consumed_token`을 기록하고 하류 `ready_sequence`와의 영구 `ESTALE` 교착을 방지한다. 재시작/복구 시 체인 단위 late-attach 재동기화 및 payload 복원은 Phase 1/2(`REQ-DD-014`) 범위다.
  3. progress가 없으면 `PROT_READ` 모드에서 무-timeout `FUTEX_WAIT(&dispatch_counter, cur, NULL, NULL, 0)`으로 대기하여 유휴 L1 TT 대기자의 슬롯 외 주기 깨움 및 `SCX_KICK_PREEMPT` CBS 선점(`timpani.bpf.c`)을 `0`으로 유지한다. **Retire-on-Transition** 하에서 활성 Pipeline SHM 객체는 in-place로 `dispatch_counter = 0` 리셋하지 않는다: 모든 교체·handover·종료는 `magic = 0` / `pipeline_header.magic = 0`을 기록(handover/교체는 `tt_handover_gate = 1` 하에서, 종료는 hold/stop 경계 이후)한 뒤 **무효화된 구세대 제어 kick**(`__atomic_add_fetch(&pipeline[i].dispatch_counter, 1U, __ATOMIC_RELEASE)` + `FUTEX_WAKE(..., INT_MAX)`)을 수행하고 retired 객체의 kicked word를 영구 보존한 채 `shm_unlink()` 및 신규 `O_CREAT|O_EXCL` 객체(`instance_id` 갱신, `dispatch_counter = 0`)로 교체한다. 따라서 `cur`을 snapshot한 waiter가 `0 -> 1 -> 0` ABA `reset-before-wait` 영구 수면에 빠지지 않고 진입 전 kick이면 `EAGAIN`, 진입 후 kick이면 즉시 깨어나며, `0`·`EAGAIN`·`EINTR` 이후 루프 상단에서 counter 해석·`releases[idx]` 읽기 전에 `magic`/`version`/`generation`/`instance_id`를 먼저 재검증해 `ESTALE`을 반환한다(`tt_handover_gate = 1` 하 제어된 인계/종료 시나리오에서 job 소비 `0`·`SCX_DSQ_LOCAL_ON`/`SCX_DSQ_GLOBAL` dispatch `0`). `tt_handover_gate == 0` 중 비제어 OS 시그널(`EINTR`)이나 커널 spurious wake는 신규 BPF 게이트 없이 사용자 공간에서 job 실행 `0`회로 안전 재대기한다. *(일반 비-Pipeline `011` TT 갱신은 in-place 유지; Phase 1 in-place Pipeline 갱신은 `OI-DD-02` 재승인을 거친 non-resetting wait sequence / `wake_epoch` 확장이 필요하며, 제어 전이 기록 없는 소유자 급사 복구는 Phase 2 범위다.)*
  4. L2 CBS Task는 `ttsched_signal_ready()`의 `pipeline_commit_enter()` guard 안에서 packed `ready_state` CAS와 `dispatch_counter` 증가·futex wake를 수행한다(정상 `WRITER_PENDING=1` drain 중에는 `pipeline_commit_alive()`로 commit+wake 완결). L1 TT Task는 `Timer Master`가 내부 경량 guard(`tm_pipeline_commit_enter()`)로 `ready_sequence > dispatch_counter`를 확인하고 허용 slot에서 `update_current_slot()`·`ttsched_shm_publish_pipeline_release()`(`releases[idx]` deadline + `dispatch_counter` release-store)·`FUTEX_WAKE`를 수행한다.

`signal_ready`의 성공은 전체 outgoing-edge 목록이 preflight를 통과하고 전달 token이 모든 destination과 일치했으며, 각 선행 비트가 이 호출에서 commit됐거나 동일 동시 호출에 의해 먼저 완료됐음을 뜻한다. CAS 재시도 중 같은 bit가 이미 설정되었거나 destination sequence가 앞선 경우 해당 edge는 수렴 완료로 처리한다. `pipeline_commit_enter()`의 모든 실패 롤백 분기는 `pipeline_commit_exit()`를 호출해 drain 대기 중인 게시자의 Lost Wakeup을 방지한다. publication guard가 정적 metadata·generation을 유지하고 edge별 CAS가 선행 경쟁을 보호한다. 모든 정적/preflight 실패는 첫 CAS 이전에 mutation-free이며, 모든 edge CAS가 끝나기 전에는 CBS `dispatch_counter`나 futex wake가 바뀌지 않는다.

첫 destination CAS가 시작된 뒤 Source process가 종료되면 일부 destination bit만 남을 수 있다. Phase 0은 이를 원자적 fan-out transaction으로 취급하지 않으며 자동 rollback, idempotent retry, quarantine 성공을 보장하지 않는다. 해당 chain run은 실패·시험 전제 이탈로 기록하고, commit marker·generation quarantine·crash recovery는 Phase 2 `REQ-DD-014`에서 설계한다. `pipeline_commit_enter()` 자체는 대기하지 않으며, 게시 대기는 게시자 쪽에서만 제한된 시간 수행한다.

---

## 4. L-DD-P0-03 — `Timpani-N` 사전 확인, 안정 게시 및 타이머 규율

### 4.1 비RT 노드 로컬 적합성 확인 (`main.cpp`)

테이블 적용 전에 비RT 경로에서 **(a) O→N 와이어 입력 검증**과 **(b) SHM 게시 직전 N 내부 빌더 불변량 자가 검증(§4.2 step 3)**을 수행한다. 실패 시 활성 상태를 바꾸지 않고 거절한다.
- **(a) O→N 와이어 입력(`HierarchicalScheduleTable`·`PipelineTaskConfig`) 검증:**
  - `LayerConfig`의 `model == ExecutionModel.DATA_FLOW (2)` 수신 시 Phase 0 미지원으로 즉시 `EINVAL` 거절
  - `hyperperiod_us > 0`, 중복 `PipelineTaskConfig` key, 선행/후행 상한, 자기 참조, 중복 선행, `trigger_mode == PIPELINE_TRIGGER_ALL` 확인
  - TT occurrence record를 `(workload_id_hash, task_id_hash)`로 묶는다. 논리 L1 Task는 `period < H`이면 같은 Task key와 동일 배정 CPU의 `TtSlot` record를 여러 개 가질 수 있으며 모든 occurrence의 Task identity·layer가 일치해야 한다. 논리 L2 Task는 단일 `CbsConfig`에 매핑한다.
  - 각 논리 Task가 TT 또는 CBS 중 정확히 하나의 실행 model에만 속하도록 요구하고 양쪽 model에 동시에 나타나는 key를 거절
  - TT entry의 CPU/slot/timing, CBS entry의 CPU/budget/period/deadline 표현 범위
  - Source/Successor 역할과 실행 계층은 서로 독립이며 클래스가 강제로 바뀌지 않았는지 확인
- **(b) N 내부 빌더 불변량 자가 검증 (§4.2 step 3):** `predecessor_keys`로부터 결정적으로 빌드한 `required_mask`·`out_edges`에 대해 `required_mask` 상위 16비트 0, `dst != src`, incoming-bit OR-union == `required_mask`, `incoming_edges == popcount(required_mask)` bijection을 게시 전 확인한다(단위 시험에서는 빌더 출력에 fault injection으로 검증).
- *(N은 DAG 또는 TT/CBS 스케줄 가능성을 재계산하지 않는다.)*

### 4.2 비RT 공통 SHM 그래프 및 계층 등록

1. SHM 게시자는 TT/CBS entry의 `(workload_id_hash, task_id_hash)` 쌍을 정규 key로 사용해 공통 `pipeline[]` 인덱스를 만들고, 해당 해시 쌍을 `pipeline[i].{workload_id_hash, task_id_hash}`에 기록한다. 이 해시 쌍은 **`Timpani-N` 내부 결합 검증 및 진단 도구 소비용**이며, Phase 0 `libttsched`는 `prctl(PR_GET_NAME)`과 `tasks[i].name`(노드 내 유일 `1..15`바이트 ASCII)으로 슬롯을 조회한다. `write_tasks_and_pipeline_slots()`는 `tasks[i].name` 기록 시 C11 데이터 경합 방지를 위해 `atomic_name_store()`(16바이트 `__ATOMIC_RELAXED` 저장 + 후속 `even_gen` `__ATOMIC_RELEASE`)를 사용한다.
2. 신규 미게시 `O_CREAT | O_EXCL` SHM 객체에서 각 pipeline slot의 `workload_id_hash`, `task_id_hash`, `execution_model`, `trigger_mode`, `required_mask`, `out_edges`를 초기화하고 `ready_state=0`, `dispatch_counter=0`, `releases[i] = {0, 0, 0}`을 설정한다. 새 게시 generation마다 모든 논리 Source의 `src_ordinal[task_shm_idx]`도 `0`으로 reset해 최초 release와 reset된 Successor `ready_sequence`의 domain이 같게 한다. Source의 `ready_state=0`은 `HAS_TOKEN=0, state=FREE` 상태이며, release authority가 64비트 CAS로 `make_source_state(k, TIMPANI_SOURCE_STATE_PUBLISHED)`를 기록할 때 token `k`가 유효해진다. Successor의 `ready_state=0`은 active `ready_sequence == 0`을 뜻한다. 게시자는 게시 전 `hyperperiod_us > 0`을 검증한 뒤 `pipeline_header`에 신규 `instance_id`, `origin_epoch_ns`, `hyperperiod_us`를 진단·Phase 1 메타데이터로 기록하되 이 값들은 `job_token` 계산이나 RT fast-path 검증에 사용하지 않는다.
3. 게시 직전 **N 내부 빌더 불변량 자가 검증**으로 destination-indexed incoming-bit map과 슬롯 메타데이터(`n_tasks`, `dst == src` 자기 참조, `trigger_mode`, `execution_model`, `required_mask` 상위 16비트 오염 여부)를 함께 생성·검증한다.
   - 공통 DAG metadata의 predecessor key를 순회해 Successor의 직속 선행마다 서로 다른 bit position `0..15`를 배정한다. 이 배정으로 `required_mask`를 만들고 각 선행에 대응하는 `out_edge`를 하나 생성한다.
   - 고정 배열 `incoming_masks[TIMPANI_MAX_TASKS]`와 `incoming_edges[TIMPANI_MAX_TASKS]`를 0으로 초기화한다. 전체 슬롯 순회에서 `trigger_mode == TIMPANI_TRIG_ALL`, `execution_model ∈ {TIMPANI_EXEC_TT, TIMPANI_EXEC_CBS}`, `(required_mask & ~TIMPANI_READY_MASK) == 0U`를 확인하고, 전체 outgoing-edge 순회에서 `dst_slot_idx < n_tasks`, `dst_slot_idx != src`(자기 참조 금지), `bit_idx < 16`, destination `required_mask` 소속, Source/destination 간 중복 간선 부재를 확인한다. `incoming_masks[dst]`에 이미 같은 bit가 있으면 중복 incoming-bit assignment로 거절하고, 없으면 bit를 설정하고 `incoming_edges[dst]`를 증가시킨다.
   - 모든 활성 Source 순회 후 각 활성 Pipeline slot에 대해 `incoming_masks[i] == required_mask[i]`와 `incoming_edges[i] == popcount(required_mask[i])`를 요구한다. 따라서 `ALL`의 모든 required bit에는 정확히 하나의 incoming edge가 존재하며 edge 없는 required bit는 없다. bit alias, 여분 required bit, required-mask 밖 edge bit, 상위 16비트 오염은 게시 전에 거절한다. `required_mask == 0`인 Task는 `incoming_edges == 0`이어야 한다.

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

   이 전체 테이블 검사는 N 게시 사전조건이다. RT `signal_ready()`의 Source-local plan만으로는 global bijection을 증명할 수 없으므로 게시 generation 수명 동안 검증된 불변 metadata를 사용한다.
4. TT Task는 `phase0::NPrepared` / `TimerMaster`(`enable_phase0()` / `apply_phase0_table()`, 기존 `TimerMaster::set_schedule_table()` 시그니처는 `CON-DD-06`에 따라 미변경 보존)에, CBS Task는 기존 `CbsConfig`/`CbsState`에 등록한다. `build_context()`가 각 `phase0::RtSlot`에 불변 `PipelineRole`(`kNone`/`kSource`/`kSuccessor`)을 채우며, Phase 0 `prepare_table()`은 활성 테이블 또는 후보 테이블 중 어느 한쪽이라도 Pipeline을 포함하는 런타임 갱신(`active_has_pipeline || !candidate.pipeline_tasks.empty()`, 활성 Pipeline 제거 및 일반 TT 교체 포함; Phase 1 `REQ-DD-016`)을 거절하고 양쪽 모두 비-Pipeline인 일반 `011` TT 갱신은 무회귀로 게시한다.
5. **Drain 상수 및 `publication_guard` 직렬화**:
   실제 게시 직전 `pipeline_header.publication_guard`에 `TIMPANI_PUB_WRITER_PENDING` 비트를 원자적으로 설정해 새 쓰기 commit 진입을 차단하고, 이미 시작된 활성 commit이 `0`이 될 때까지 제한된 시간 동안 `FUTEX_WAIT`로 대기한다. 정상 게시/갱신 drain 상한은 `effective_pub_drain_timeout_us(hyperperiod_us)` 헬퍼로 `min(5 ms, hyperperiod_us / 4)`를 적용한다. 마지막 writer는 `pipeline_commit_exit()`(실패 롤백 분기 포함)에서 `WRITER_PENDING`과 `active == 0`을 감지해 guard futex wake를 수행한다.

   ```c
   static inline uint32_t effective_pub_drain_timeout_us(uint64_t hyperperiod_us)
   {
       uint64_t quarter_hp = hyperperiod_us / 4U;
       if (quarter_hp > 0U && quarter_hp < TIMPANI_PUB_DRAIN_TIMEOUT_US)
           return (uint32_t)quarter_hp;
       return TIMPANI_PUB_DRAIN_TIMEOUT_US;
   }
   ```

   | 상수명 | 값 | 적용 상황 | 타임아웃 초과 시 동작 |
   |:--|:--:|:--|:--|
   | `TIMPANI_PUB_DRAIN_TIMEOUT_US` | **`5,000 µs` (`5 ms`)**<br/>*(실제 적용: `effective_pub_drain_timeout_us(H) = min(5 ms, H/4)`)* | 정상 게시 및 런타임 테이블 갱신 | `WRITER_PENDING` 즉시 해제 후 적용 거절/이연 (**in-place 덮어쓰기 금지**) |
   | `TIMPANI_PUB_MAX_DEFERS` | **`2`회** *(Phase 1+)* | 연속 drain 타임아웃 이연 상한 | 상한 초과 시 갱신 최종 실패(`TableApplied{success=false}`) 보고 |
   | `TIMPANI_PUB_SHUTDOWN_DRAIN_MS` | **`50 ms`** | 데몬 종료, SHM 객체 교체, 기동 시 잔존 SHM 정리 | 아래 **Safe Abandonment** 절차로 강제 무효화 |

6. **최초 게시 전용 필드별 Release-Store 순서 (신규 미게시 객체 전용 — 활성 객체 in-place 리셋 금지)**:
   `struct timpani_pipeline_header`를 통째로 복사 대입하면 `WRITER_PENDING` 비트가 유효화 완료 전에 `0`으로 덮여 reader가 미완성 테이블에 진입할 수 있다. Phase 0에서 `dispatch_counter = 0` 초기화는 **신규 미게시 `O_CREAT | O_EXCL` 객체(`magic == 0`으로 어떤 waiter도 `cur` snapshot이나 `FUTEX_WAIT` 진입 불가 → 제어 kick/ABA 불필요)**에서만 허용되며, 한 번이라도 게시된 활성 Pipeline 객체의 모든 교체·handover·종료는 반드시 step 7의 **Retire-on-Transition**을 따른다(구 객체의 `dispatch_counter`를 절대 `0`으로 리셋 금지). 최초 게시 시 아래 **필드별 `__atomic_store_n(..., __ATOMIC_RELEASE)`** 순서를 준수한다:

   ```c
   /* 신규 미게시 O_CREAT|O_EXCL SHM 객체 (magic == 0; FUTEX_WAIT 진입 waiter 없음).
    * 게시 완료 전까지 TIMPANI_PUB_WRITER_PENDING 유지 상태. */
   __atomic_store_n(&shm->magic, 0U, __ATOMIC_RELEASE);
   __atomic_store_n(&shm->pipeline_header.magic, 0U, __ATOMIC_RELEASE);
   __atomic_store_n(&shm->version, TIMPANI_TTSCHED_VERSION, __ATOMIC_RELEASE);
   __atomic_store_n(&shm->generation, odd_gen, __ATOMIC_RELEASE);

   /* 신규 미게시 객체에 tasks[](atomic_name_store), n_tasks, releases[i]={0,0,0},
    * pipeline[](ready_state=0, dispatch_counter=0) 초기 기록 */
   write_tasks_and_pipeline_slots(shm, candidate);

   /* pipeline_header 개별 필드 기록 (publication_guard 미접근) */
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

   /* 짝수 generation -> 상위 magic -> 마지막에 WRITER_PENDING 해제 */
   __atomic_store_n(&shm->generation, even_gen, __ATOMIC_RELEASE);
   __atomic_store_n(&shm->magic, TIMPANI_TTSCHED_MAGIC, __ATOMIC_RELEASE);
   __atomic_and_fetch((uint32_t*)&shm->pipeline_header.publication_guard,
                      ~TIMPANI_PUB_WRITER_PENDING, __ATOMIC_RELEASE);
   ```

7. **Retire-on-Transition 및 강제 무효화 절차 (교체·종료·Safe Abandonment)**:
   활성 Pipeline 세대에서 벗어나는 **모든** 전이—정상 교체, 데몬 종료, 기동 시 잔존 SHM 정리, 또는 `TIMPANI_PUB_SHUTDOWN_DRAIN_MS`(`50 ms`) 경과 후에도 `active_count > 0`이 남은 강제 포기(예: writer 프로세스가 `pipeline_commit_enter`와 `exit` 사이에서 `SIGKILL` 종료; 잔여 `active_count` 경고 로그)—는 반드시 다음 순서로 구 SHM 객체를 retire한다:
   1. 스케줄러 hold/stop 경계(교체/handover 시 `tt_handover_gate = 1`, 데몬 종료 시 스케줄러 stop/hold)를 먼저 확정한 뒤, `TIMPANI_PUB_WRITER_PENDING`을 **유지**한 채 `shm->magic = 0`과 `shm->pipeline_header.magic = 0`(`__ATOMIC_RELEASE`)을 기록한다.
   2. retired SHM 객체에 `ftruncate()`, `pipeline[]` 메타데이터 in-place 덮어쓰기, 또는 **`dispatch_counter = 0` / `tasks[].counter = 0` 리셋을 절대 수행하지 않는다**(생존 Successor·L1 Source reader의 `SIGBUS`, 상태 손상, `0 -> 1 -> 0` ABA `reset-before-wait` 영구 수면 차단).
   3. 모든 슬롯(`for (uint32_t i = 0; i < TIMPANI_MAX_TASKS; i++)`)에 대해 **무효화된 구세대 제어 kick**을 수행한다: `pipeline[i].dispatch_counter`와 `tasks[i].counter` **양쪽 모두**를 `1U` 원자 release-증가(retired 객체에 영구 보존되는 wake-only kick; 절대 `0`으로 리셋하지 않으며 `magic == 0`이 안정 상태 재검증에서 먼저 실패하므로 실행으로 해석되지 않음)한 뒤 양쪽 모두 `FUTEX_WAKE(..., INT_MAX)`를 호출하고, 이어서 `shm_unlink(TIMPANI_TTSCHED_NAME)`으로 이름 공간만 회수한다. 교체·재기동 시에는 `O_CREAT | O_EXCL`로 새 inode, 새 `instance_id`, 카운터 `0`을 가진 신규 3640B SHM 객체를 생성하고 step 6으로 게시한다. *(retired 객체의 양쪽 kicked word가 `cur + 1 != cur`로 영구 유지되므로, kick 전에 `cur`을 snapshot한 Successor·L1 Source waiter가 이후 무-timeout `FUTEX_WAIT(expected = cur, NULL)`에 진입해도 무기한 수면 없이 즉시 `EAGAIN` → `ESTALE`로 이탈하며, 일반 비-Pipeline TT도 `magic == 0`을 먼저 확인해 실행 `0`회로 안전 이탈한다.)*

   Safe Abandonment는 active writer를 원자적으로 취소하거나 실행 중인 스레드를 중단시키는 연산이 아니다. 구 mapping에 이미 진입한 writer가 50 ms 초과 후 resume될 수 있으므로, writer는 각 destination CAS와 각 wake 직전에 `pipeline_commit_alive()`(`shm->magic`, `pipeline_header.magic`, `generation`, `instance_id` 확인)로 무효화를 재확인하고 탐지되면 `pipeline_commit_exit()` 후 `ESTALE`로 중단한다. 마지막 재확인과 이후 CAS/wake 사이의 짧은 race까지 제거하는 cancellation guarantee는 Phase 0에 없다.

   invalidation+unlink 이후의 late CAS/wake는 **새 SHM object로 전달될 수 없으며**, 구 object를 보유한 consumer도 wake 후 stable-state 재검증에서 `magic=0`/`instance_id` 불일치를 보고 `ESTALE`를 반환한다. 따라서 Phase 0 보장은 "구 mapping의 연산이 무조건 취소됨"이 아니라 "구 object가 재사용되지 않고 late operation이 active generation 실행으로 소비되지 않음"이다. 무효화 전에 `ttsched_wait_data()`가 token을 반환받아 이미 실행 중인 Job은 Safe Abandonment가 취소하지 않는다. 정상 운영 중 publisher 종료/교체 없이 writer가 멈춘 active-count 누수나 제어 전이를 기록하지 못한 소유자 급사는 Phase 0 자동 timeout/Safe Abandonment trigger가 아니며 전제 이탈/Phase 2 recovery 대상이다.

안정 운영 중 최초 게시 자체는 실행 dispatch를 발행하지 않는다(`dispatch_counter`는 신규 미게시 `O_CREAT | O_EXCL` 객체에서 `0`으로 시작하며, wake-only 제어 증가는 `dispatch_counter`가 영구 보존·미리셋되는 retired `magic = 0` 객체에서만 발생한다). Source release stamp는 게시가 아니라 실제 L1/L2 release 경로에서만 수행한다. 이 순서는 Phase 0의 미완성 상태 관측 구간과 `0 -> 1 -> 0` `reset-before-wait` ABA 구간을 동시에 제거한다. 일반 비-Pipeline `011` TT 갱신(`phase0_handover.cpp`)은 `pipeline[].dispatch_counter` 대기자가 없으므로 기존 in-place를 유지하며, Phase 1에서 `pipeline_tasks` 포함 동일 객체 in-place 런타임 갱신을 도입할 경우 `OI-DD-02` 재승인을 거쳐 non-resetting wait sequence(`dispatch_base` 또는 별도 `wake_epoch`)를 추가하고, Phase 2는 publish 실패·rollback·재시작 시 잔여 상태 회수 정책을 추가한다.

### 4.3 RT TT/CBS 실행 어댑터

- **`Timer Master` 내부 경량 guard 정의 (`tm_pipeline_commit_enter()` / `pipeline_commit_exit()`):**
  `Timer Master`는 SHM 객체의 유일한 생명주기 소유자이므로 RT 슬롯 루프에서 `shm_open`/`fstat`/`close`나 TLS 변수에 의존하지 않고, `shm` 포인터만으로 동작하는 경량 guard `tm_pipeline_commit_enter(shm, &gen)`을 사용하며 모든 해제 경로는 기존 `pipeline_commit_exit(shm)` 단일 함수로 통일한다.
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
          pipeline_commit_exit(shm); /* Lost Wakeup 방지 */
          return -1;
      }

      uint32_t confirmed_gen = 0U;
      if (read_stable_gen(shm, &confirmed_gen) != 0 ||
          confirmed_gen != expected_gen ||
          __atomic_load_n(&shm->pipeline_header.magic, __ATOMIC_ACQUIRE) !=
              TIMPANI_PIPELINE_MAGIC) {
          pipeline_commit_exit(shm); /* Lost Wakeup 방지 */
          return -1;
      }

      *out_gen = expected_gen;
      return 0;
  }
  ```
- **L1 TT Source 또는 일반 TT (`Phase0RtPort::fire()` — `DDR-011 Phase 0` 상주 RT 스레드):** `TimerMaster`를 `DDR-011 Phase 0` 단일 상주 RT 스레드(`enable_phase0()` / `phase0::RtSlot` / `Phase0RtPort::fire()`, `CON-DD-06` 보존; 구형 `set_schedule_table()` + `cpu_threads_`는 Phase 0에서 미사용)로 단일화한다. 비RT 빌드 시점(`build_context()`)에서 각 `phase0::RtSlot`에 불변 `PipelineRole { kNone, kSource, kSuccessor }`를 설정하고, `next_start_ns > target_ns`이면 항상 `update_next_tt_start()`를 먼저 갱신한다.
  - `kNone`(일반 TT): 기존 `Phase0RtPort::fire()` 동작(`update_current_slot()` → `ttsched_shm_publish_release()` → `FUTEX_WAKE(&tasks[shm_idx].counter, 1)`) 100% 불변.
  - `kSource`(L1 Pipeline Source): `tm_pipeline_commit_enter(shm_, &gen)` 획득 성공 시 `pipeline[slot.shm_idx].ready_state`를 64비트 `R-01` CAS(`FREE -> PUBLISHED(k)`, `k = src_ordinal[slot.shm_idx]`, `period < H` 반복 TtSlot 공유)로 전이한다. 슬롯이 아직 `PUBLISHED`/`CLAIMED`이면 덮어쓰지 않고 overrun/backlog 전제 이탈을 기록한 뒤 wake 없이 `pipeline_commit_exit()` 1회 호출한다. CAS 성공 시 `src_ordinal[slot.shm_idx]++` → `update_current_slot()` → `ttsched_shm_publish_release()`(`releases[]` deadline 보존) → `FUTEX_WAKE(&tasks[slot.shm_idx].counter, 1)` → `pipeline_commit_exit(shm_)`를 수행한다. 획득 실패 시에는 작업을 모두 생략하고 `pipeline_commit_exit(shm_)`를 호출하지 않는다.
- **L1 TT Successor (`Phase0RtPort::fire()`의 `kSuccessor` + `ttsched_shm_publish_pipeline_release()`):**
  - `sample-apps/src/ttsched_shm.h`에 기존 `ttsched_shm_publish_release()`와 동일한 `shm->releases[idx]` seqlock 규약을 따르되 `tasks[idx].counter` 대신 `pipeline[idx].dispatch_counter`를 갱신하는 인라인 헬퍼 `ttsched_shm_publish_pipeline_release(shm, idx, deadline_ns)`를 추가한다(3640B SHM ABI 변경 `0`바이트):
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
  - `next_tt_start` 갱신 후 `tm_pipeline_commit_enter(shm_, &gen)`을 획득해 `pending = counter_ahead(ready_sequence(ready_state), dispatch_counter)`를 확인한다.
  - **획득 성공 후 `pending == true`일 때만** ① `update_current_slot(slot.cpu, slot.slot_idx)`, ② `const uint64_t deadline_ns = target_ns + tai_offset_ns_ + slot.deadline_ns;` 산출 후 `ttsched_shm_publish_pipeline_release(shm_, slot.shm_idx, deadline_ns)`(`releases[slot.shm_idx]`에 `counter = next_dispatch`·`deadline_ns` 기록 후 `pipeline[slot.shm_idx].dispatch_counter = next_dispatch` release-store), ③ `FUTEX_WAKE(&pipeline[slot.shm_idx].dispatch_counter, 1)`, ④ `pipeline_commit_exit(shm_)`를 수행한다. 깨어난 L1 Successor는 `ttsched_wait_data()`에서 `releases[idx].deadline_ns`를 TLS `g_job.deadline_ns`에 저장하고 다음 `ttsched_wait_data()` 진입 시 `TIMPANI_TT_COMPLETE_OP`로 완료를 보고하여 BPF `tt_job_complete` `FAULT_DMISS`를 BPF 변경 `0`줄로 보존한다.
  - **`pending == false`이면** dispatch와 `releases[slot.shm_idx]` 갱신 없이 1회 해제하고, **guard 획득 실패 시** dispatch 없이 `pipeline_commit_exit(shm_)`를 호출하지 않는다. 어느 경우에도 `SLOT_NONE`을 능동 덮어쓰기하지 않는다.
- **`WRITER_PENDING` ↔ `tt_handover_gate` 공동 상태 전이 (`C-06`):**
  1. `kIdle → kCommitting`: Coordinator가 `pipeline_header.publication_guard`에 `WRITER_PENDING = 1` 설정 후 `effective_pub_drain_timeout_us(H) = min(5 ms, H/4)` 이내에 `active_count == 0` drain(신규 `pipeline_commit_enter`/`tm_pipeline_commit_enter` 차단, in-flight writer는 `pipeline_commit_alive()`로 완결).
  2. `kCommitting → kReady`:
     - **일반 비-Pipeline `011` TT 갱신(`pipeline_tasks` 비어 있음):** Coordinator가 `tt_handover_gate = 1` 설정 → `ttsched_shm_begin_publish()`(`magic = 0`, `version = 2U`, 홀수 `gen`) → 비활성 BPF 뱅크·SHM 이미지 in-place 기록(`phase0_handover.cpp`; `pipeline[].dispatch_counter` 대기자 없음).
     - **활성 Pipeline 교체·종료(Phase 0 Retire-on-Transition):** Coordinator가 `tt_handover_gate = 1`(또는 종료 stop/hold 경계) 확정 → §4.2 step 7 절차로 구 SHM 객체 retire(`magic = 0`, `pipeline_header.magic = 0`, 영구 보존되는 kicked `dispatch_counter++` + `FUTEX_WAKE(..., INT_MAX)`로 깨어난 L1 대기자는 `DSQ_TT_HELD_BASE + acpu`에 보류되어 `SCX_DSQ_LOCAL_ON`/`SCX_DSQ_GLOBAL` dispatch `0` 및 `0 -> 1 -> 0` ABA 영구 수면 `0`, 이어서 `shm_unlink()`) → 교체 시 신규 `O_CREAT | O_EXCL` 객체에 §4.2 step 6으로 게시.
  3. `kReady → kApplying` (경계 `T`): `RtEngine::apply()`가 BPF 뱅크 전환 → `ttsched_shm_end_publish()`(짝수 `gen`, `magic = "TIMP"`) → `WRITER_PENDING = 0` 해제 → `open_tt_gate()`(`tt_handover_gate = 0`).
  4. 제어 kick으로 깨어난 old consumer는 `dispatch_counter` 해석·`releases[idx]` 읽기 전에 `magic = 0` 또는 `gen != g_shm_generation`을 확인해 즉시 `ESTALE` 반환(job 소비 `0`). Phase 0에서 `prepare_table()`은 활성 테이블 또는 후보 테이블 중 어느 한쪽이라도 Pipeline을 포함하는 런타임 갱신(`active_has_pipeline || !candidate.pipeline_tasks.empty()`, 활성 Pipeline 제거 및 일반 TT 교체 포함; Phase 1 `REQ-DD-016`에서 in-place Pipeline handover 추가 시 `OI-DD-02` 재승인을 통한 non-resetting wait sequence / `wake_epoch` 필요)을 거절하며, 양쪽 모두 비-Pipeline인 일반 `011` TT 갱신은 무회귀 통과한다.
- **L2 CBS Source 또는 일반 CBS:** `Timpani-N`에 별도 L2 release 데몬/IPC를 신설하지 않고 기존 이벤트 경로를 유지한다. L2 CBS Pipeline Source(`required_mask == 0 && num_out_edges > 0 && execution_model == TIMPANI_EXEC_CBS`)는 `O_RDWR`(`timpani-pub`) 권한으로 L2 Source를 깨우는 앱 측 이벤트 어댑터/시험 생성기가 기존 이벤트 wake(socket/pipe/eventfd/futex) 직전에 `ttsched_release_source(task_name, k)`를 호출해 activation ordinal `k`를 `pipeline[i].ready_state`에 stamp한다. 이후 깨어난 L2 Source는 L1 Source와 동일하게 `ttsched_current_job_token(&token)` → `ttsched_signal_ready(token)`을 호출한다. Phase 0 혼합 fan-in(`CAM(L1) + LIDAR(L2) → FUSION`)에서는 게시 직후 공통 시작 위상에서 양쪽 모두 `k = 0, 1, 2, ...`을 순차 발행한다.
- **L2 CBS Successor:** `signal_ready`의 commit guard 안에서 packed `ready_state` CAS로 해당 `ALL`을 확정한다. 모든 outgoing-edge CAS가 완료된 뒤 `dispatch_counter`를 1 증가시키고 해당 futex wake를 수행한다. BPF는 wake된 thread가 Runnable이 된 뒤 기존 CBS CPU·budget·Gap 규칙만 적용하며, OI-DD-03이 별도 CBS DSQ나 BPF release API를 추가하지 않는다.

Phase 0 L1 slot에 ready가 늦게 도착하면 해당 slot에서는 `update_current_slot()` 및 `FUTEX_WAKE`를 생략하고 pending ready를 유지한다. 다음 TT slot에서 ready sequence를 1회 소비한다. 정상 Phase 0 시험은 modulo 비교 결과 pending ready가 최대 1개(`wake_delay < Source_period`)인 것을 전제로 하며, 2개 이상이면 backlog/slot-miss 시험 전제 이탈로 기록한다. pending 만료, deadline miss 처리, `Activation Window`, `SKIP`는 Phase 1/2에서 결정한다.

| 경로 | 소유 주체 | 허용 | 금지 |
|:---|:---|:---|:---|
| **L1 Source** | Timer Master | 단일 `base_cycle_start` 확정, source `ready_state`에 task별 ordinal `k` stamp 후 `tasks[i].counter` slot wake | 스레드별 개별 catch-up, wall-clock token 계산, Pipeline pending 확인 |
| **L2 Source** | 앱 측 이벤트 어댑터 / 시험 생성기 (`O_RDWR`) | 기존 이벤트 wake 직전 `ttsched_release_source(task_name, k)` 호출(`TIMPANI_EXEC_CBS` 전용) | L1 Source 대상 호출(`EINVAL`), 별도 Timpani-N L2 데몬/IPC, wall-clock token 계산 |
| **L1 Successor adapter** | Timer Master | `next_tt_start` 갱신 → `tm_pipeline_commit_enter` 획득 성공 후 `pending` 확인, 성공 소유 경로에서 1회 release (`pending == true`일 때만 dispatch) | 획득 실패 후 release, `pending == false` 시 `update_current_slot()`/wake/`SLOT_NONE` 덮어쓰기, userspace `scx_bpf_kick_cpu`, RT VFS 호출, `Window` 적용 |
| **L2 Successor adapter** | `signal_ready` | 전체 outgoing-edge CAS 집합에서 `ALL` 형성 후 `dispatch_counter++`·`FUTEX_WAKE` | CAS 전 wake, TT slot 대기, 별도 release daemon |
| **CBS CPU execution** | `scx_timpani` | Runnable 후 기존 budget/Gap gate | Data-Ready 그래프 계산 |
| **libttsched** | Application API | 무-VFS 원자 commit(`pipeline_commit_alive`)·16B 원자 이름 비교·읽기 전용 seqlock·dispatch futex | RT `shm_open`/`fstat`, `O_RDONLY` 쓰기, 세대 불일치 암묵 채택, control wake 실행 소비 |
| **BPF** | Kernel scheduler | 기존 TT/CBS DSQ(`ops.enqueue()` 내 `scx_bpf_kick_cpu`), budget/slot 규칙 변경 없이 재사용 | 별도 Data-Driven DSQ |

### 4.4 `scx_timpani` 계층별 집행 (PR `#66` 및 PR `#75` 정합)

- TT Successor는 `dispatch_counter` futex wake 전에는 Runnable이 되지 않는다. `Phase0RtPort::fire()`가 `pending ready`를 확인해 `update_current_slot()`과 `FUTEX_WAKE`를 수행하면 커널이 기존 `timpani.bpf.c` `ops.enqueue()`(PR `#66` 2-bank lookup `acquire_current_bank()`/`release_bank_ref()`, `SCX_DSQ_LOCAL_ON | acpu` + `scx_bpf_kick_cpu(acpu, SCX_KICK_PREEMPT)`)로 집행한다.
- CBS Successor는 `ALL` commit wake로 Runnable이 되고 기존 `SCHED_TYPE_CBS` 경로에 enqueue된다. Phase 0에서 동일 L2 Task가 `008` Event 큐(`ttsched_evt_wait()`)와 `009` `ttsched_wait_data()`를 혼용하는 것은 금지한다(상호 배타; `(event_seq, job_token)` 1:1 통합은 Phase 1).
- **PR `#75` (`feat/53-cbs-job-fsm`) 기반 장애/CBS 런타임 동작:**
  1. **TT vs L2 장애 보고:** TT는 기존대로 `FAULT_DMISS`를 보고하며, BPF는 L2 `DMISS` 검사를 제거(`bb37e07`)하여 `LLD-008 §5.9` `DeadlineMonitor` 도입 전까지 L2는 throttle episode당 `BUDGET_EXCEED`만 보고한다.
  2. **CBS 엔트리 검증:** `timpani-n`은 `budget_us == 0 || period_us == 0`인 CBS 엔트리를 적용 시 거절하고 `apply_sched_ext()` 전에 `CbsState`(`replenish_at_ns = 0`)를 선기록한다. 따라서 Phase 0 CBS 스로틀 시험은 설정값 `budget=0`이 아니라 실행 중 예산 소진(throttled) 상태로 유도한다.
  3. **단독 L2 스로틀·idle 승격 전제:** `SCX_OPS_ENQ_LAST` 및 `Replenisher` 데몬 연결 전에는 단독 실행 L2 미스로틀 및 idle CPU 승격 지연이 발생할 수 있으므로 시험 전제 조건으로 명시 기록한다.
  4. **조기 활성화 carryover (`CBS_ACT_TOL_US = 50 µs`):** 50 µs 이상 조기 깨움은 이전 window 잔여 예산을 승계(`JOB_FLAG_CARRYOVER`, RPi5 실측 최대 304 µs)하므로 L2 체인 시험에서 carryover/throttle 횟수를 함께 관측한다.
  5. **2-bank 정합:** 모든 L2 BPF 콜백(`runnable`, `quiescent`, `enqueue`)은 PR `#66` 2-bank lookup을 사용해 `C-06`의 `enable_phase0()` 경로와 일관성을 유지한다.

---

## 5. L-DD-P0-04 — `Timpani-O` 후보 검증 및 결정적 위상 배치 (`schedinfo_service.{h,cpp}`, `global_scheduler.{h,cpp}`)

1. **확정 모델 보호·Task class 해석 (`schedinfo_service.{h,cpp}`, `phase0_runtime.cpp`)**:
   - `ConvertToClassifiedTasks()`에서 `grpc_task.has_temporal_class()`이면 그 명시값을 사용하고 미지정이면 `request->temporal_class()`를 상속해 `ct.mechanism`을 결정한다. resolved class가 `predecessors`나 Source/Successor 역할로 바뀌지 않는지 검증한다.
   - `DDR-011 Phase 0` 런타임 갱신 경로(`phase0_runtime.cpp`, L1-TT 전용)는 Phase 0에서 활성 테이블 또는 후보 테이블 중 어느 한쪽이라도 Pipeline 또는 L2 override를 포함하는 런타임 갱신(`active_has_pipeline || !candidate.pipeline_tasks.empty()`, 활성 Pipeline 제거 및 일반 TT-only 테이블 교체 포함)을 명시 거절하여 양쪽 모두 비-Pipeline인 일반 `011` L1 TT 갱신 무회귀를 보장한다(Pipeline 런타임 갱신은 Phase 1 `REQ-DD-016`).
   - `AddSchedInfo()`에서 `workload_tasks_[wid]` 갱신 전에 기존 엔트리가 존재하면 백업(`auto prev_it = workload_tasks_.find(wid);`)하고, `RegenerateAllSchedules()` 실패 시 백업이 있으면 복원(`workload_tasks_[wid] = std::move(prev_entry);`), 없으면 `erase(wid)`로 롤백해 기존 확정 모델을 손상 없이 유지한다.
2. **Task 참조 정규화 및 결정적 DAG 검증 (`ValidateAndSortDag`)**:
   - 내부 식별자는 `TaskNameKey = std::pair<std::string, std::string>` `(workload_id, task_id)`로 통일한다. `TaskReference.task_id`는 `TaskInfo.name`(field 1)과 1:1 정확 일치로 해석한다. `std::map`과 사전순 `std::set`만 사용한다(`std::unordered_map` 금지).
   - `TaskReference.workload_id`가 빈 문자열이면 현재 `SchedInfo.workload_id`로 채운다. Phase 0에서는 정규화 결과가 현재 workload와 다르면 `InfeasibleReason::InvalidDag`로 거절한다.
   - Task name(`task_id`)은 기존 SHM lookup 호환을 위해 노드 단위로 유일해야 하며 길이는 `1..15`바이트 ASCII다(`REQ-DD-001`, `ASM-DD-01`). 정규화 Task key 중복, 노드 내 `task_id` 중복/길이 위반, 자기 참조, 미존재 참조, **동일 Task의 `predecessors` 배열 내 중복 선행 선언(예: `[CAM, CAM]` — 암묵적 중복 제거 금지)**, `(fnv1a(workload_id), fnv1a(task_id))` hash 쌍 충돌을 모두 `InfeasibleReason::InvalidDag`로 거절한다.
   - 직속 선행 최대 `16`개와 정점별 후행 간선 최대 `8`개를 확인한다. 사전순 ready queue 기반 Kahn's Algorithm 종료 후 `out_topo_rank.size() != task_index.size()`이면 순환 의존성으로 거절한다.
3. **클래스 독립 테이블 생성 및 L1→L1·CBS-only 배치 보정 (`build_table`, `place_tt_slots`)**:
   - `PipelineTaskConfig`는 실행 계층 필드를 갖지 않고 `PipelineTaskKey(workload_id_hash, task_id_hash)`와 선행 key 목록만 갖는다. 각 Successor의 정규화 선행 key를 결정적으로 정렬하고 오름차순으로 서로 다른 bit position을 배정한다. 선행 수가 `n`이면 생성 `required_mask`는 정확히 `(1U << n) - 1U`이고 `n == 0`이면 `0`이다. TT/CBS entry는 resolved class에 따라 별도로 만들며 기존 `ExecutionModel.DATA_FLOW = 2`는 발행하지 않는다.
   - **CBS-only `hyperperiod_us > 0` 보장:** `all_periods.empty()`이고 `!cbs_tasks.empty()`이면, `cbs_tasks`의 양수 `period_us`들로 `calculate_hyperperiod()`를 계산해 `global_hp`로 사용한다(모든 CBS `period_us == 0`이면 `InfeasibleReason::InvalidDag` 거절). TT 태스크가 1개라도 있으면 기존 동작 불변.
   - **L1 → L1 슬롯 오프셋 순서 보장 (`place_tt_slots()`):** 정렬 키를 `(topo_rank, deadline_us, workload_id, task_id)`로 적용한다(비-DAG 태스크는 모두 `topo_rank == 0`이므로 기존 DM 정렬 + 결정적 tie-break로 회귀 `0`). `place_tt_slots()`는 선행 태스크의 모든 반복 발화(`repeats = hyperperiod_us / period_us`)를 후행보다 먼저 배치하므로, 배치된 L1 선행의 완료 시각을 매칭 activation ordinal `k`별로 기록(`placed_end[pred][k]`, `k = 0..repeats-1`)한다. 각 L1 태스크의 occurrence `k` 배치 시 `min_start(k) = std::max(frame_start(k), max_placed_l1_pred_end(k))`(`max_placed_l1_pred_end(k) = max_{pred in L1_preds} placed_end[pred][k]`)부터 `find_free_slot(min_start(k), task.wcet_us, frame_end(k))`를 탐색하고, 배치 완료 후 모든 `L1(pred) → L1(succ)` 간선 및 모든 매칭 occurrence `k`에 대해 `offset(succ, k) >= offset(pred, k) + duration(pred, k)`를 검증해 위반 시 `InfeasibleReason::TtSlotConflict`로 사전 거절한다.
   - L1 Task는 입력 timing으로 `TtSlot`을, L2 Task는 입력 timing으로 `CbsConfig`를 만든다. Source/Successor는 이 분기를 결정하지 않는다. 배정한 predecessor/destination 쌍마다 outgoing edge를 하나 생성하고, 후보를 반환하기 전 §4.2와 같은 incoming-mask exact equality 검사를 실행한다.
4. **Phase 0 배치와 이관**:
   - 같은 workload 안에서 명시/상속 class가 혼합된 Task를 지원하고 기존 TT placement(위 L1→L1 순서 보정 포함) 및 CBS admission/worst-fit을 각각 사용한다.
   - Phase 1은 cross-workload `TaskReference`(서로 다른 workload 간 `task_id` 충돌 해소 규칙 포함, `OI-DD-06`)와 혼합 DAG의 TT Window/CBS Gap·예산 지연, `E2E` 검증, Pipeline 갱신으로 확장한다. `E2E` 필드는 Phase 0 OI-DD-01 protobuf에 포함하지 않는다.

---

## 6. Protobuf 인터페이스 명세 (`OI-DD-01`, 2026-12-02 승인 완료)

> **승인 상태 (2026-12-02):** Project Leader가 `CON-DD-05`에 따라
> `OI-DD-01`(`min_inter_arrival_us = 11`, `optional TemporalClass
> temporal_class = 12` 명시 `0 = L1` / 부재 시 상속, `predecessors = 13`,
> `HierarchicalScheduleTable.pipeline_tasks = 6`, **`protoc >= 3.15`**)을
> Phase 0 설계로 승인함(`DDR-001`/`004`/`007` 및 `LLD-008` 보충 정합). 실제
> `.proto` 파일 반영은 구현 PR에서 수행한다.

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
  // 008 Event-Driven 확장이 사용하는 field 11.
  uint32 min_inter_arrival_us = 11;
  // 008이 Task 단위 override용으로 예약한 field 12.
  // 명시적 0은 L1 선택; 필드 부재 때만 상속.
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

`TaskInfo` 필드 배정은 `11`/`12`/`13`으로 제안한다. field 11은 008의
`min_inter_arrival_us`, field 12는 008이 `temporal_class`용으로 예약한 위치,
field 13은 `predecessors`로 사용한다.
`HierarchicalScheduleTable.pipeline_tasks = 6` 배정은 유지한다. 이 정합은
wire 번호 충돌을 해소하며 Task 단위 class override의 Phase 0 도입 승인이나 실제
schema 반영 승인을 뜻하지 않는다.

`TaskReference.task_id`는 `TaskInfo.name`(field 1)과 1:1 정확 일치로
해석한다. `SchedInfo.temporal_class`는 기존 workload 기본값으로 유지한다.
O는 `TaskInfo.temporal_class`의 presence를 확인해야 하므로 단순 enum
대신 `proto3 optional`(`protoc >= 3.15`)을 사용한다. 제안하는 presence 규칙은
008 P2 placeholder `0 = inherit`를 대체한다. 즉 명시적
`TEMPORAL_PERIODIC = 0`은 L1을 선택하고 필드가 없을 때만 상속하며, 이 의미
변경은 `CON-DD-05` 승인 대상이다.

Phase 0에서 trigger enum의 유효값은 `PIPELINE_TRIGGER_ALL`뿐이다.
`node_control.proto`에 기존 정의된 `ExecutionModel.DATA_FLOW = 2`는 wire
호환을 위해 enum에 유지하되 Phase 0에서는 미사용한다(O 미발행, N 수신 시
`EINVAL` 거절).

TT/CBS entry 자체에는 dependency를 중복하지 않는다. O→N DAG metadata는 `PipelineTaskConfig`에만 두고, N은 key 쌍을 `TtSlot` 또는 `CbsConfig` 중 정확히 하나와 연결한다. node-level SHM 이름 조회는 `REQ-DD-001` 및 `ASM-DD-01`의 `1..15`바이트 ASCII `task_id` 노드 유일성 제약을 Phase 0에도 유지한다.

---

## 7. L-DD-P0-05 — 시험 접점

단위 시험은 실행 계층 추론 없이 DAG를 처리하고, L1/L2 연결을 계층별 gate로 실행하는지 검증한다.

| 시험 | 확인 |
|:---|:---|
| class 해석 및 롤백 | `SchedInfoServiceImpl`에서 Task 명시 class는 workload 기본값보다 우선하고, 미지정 Task는 기본값을 상속한다(`predecessors` 유무는 class에 영향 없음). `RegenerateAllSchedules()` 실패 시 기존 확정 워크로드 엔트리가 원복·보존된다 |
| 참조 정규화/거절 | `TaskReference.task_id` ↔ `TaskInfo.name` 1:1 매핑, 빈 `workload_id`는 현재 workload로 해석되고, Phase 0 cross-workload 참조·중복 key·노드 내 `task_id` 중복/`1..15`B ASCII 위반·동일 Task `predecessors` 중복(`[CAM, CAM]`)·hash-pair 충돌·미존재 참조는 활성화 전에 거절된다 |
| O DAG/배치 | 정규화 key, 위상 순서, TT/CBS 배치가 입력 순서와 무관하며 실행 class는 명시/상속값과 일치한다. `L1 → L1`은 `(topo_rank, deadline_us, workload_id, task_id)` + 매칭 occurrence `k`별 `min_start(k) = max(frame_start(k), max_placed_l1_pred_end(k))`로 모든 매칭 activation ordinal `k`에 대해 `offset(succ, k) >= offset(pred, k) + duration(pred, k)`를 보장(`H = 100 ms` 내 `10 ms` 주기 `A → B` `k = 0..9` 체인이 오거절 없이 배치되고 비-DAG 회귀 `0`)하고, CBS-only 체인은 CBS 주기 LCM으로 `hyperperiod_us > 0`을 생성한다 |
| N 와이어 등록 | 각 논리 `(workload_id_hash, task_id_hash)`는 정확히 하나의 실행 model에 속하고 class는 변하지 않는다. L1 Task는 `period < H`일 때 동일 CPU의 다수 TtSlot occurrence를 가질 수 있고 L2 Task는 단일 CbsConfig를 가지며, key는 `tasks[]`/`pipeline[]`에 1회 등록한다. 한 key의 TT+CBS 혼합과 `ExecutionModel.DATA_FLOW = 2`는 거절한다. `phase0::NPrepared` / `build_context()`가 `phase0::RtSlot`에 불변 `PipelineRole`을 채우며, `phase0_runtime.cpp`와 `prepare_table()` 모두 Phase 0에서 활성 테이블 또는 후보 테이블 중 어느 한쪽이라도 Pipeline을 포함하는 런타임 갱신(`active_has_pipeline \|\| !candidate.pipeline_tasks.empty()`)을 거절하고(후보 `pipeline_tasks` 포함 갱신, 및 활성 Pipeline 제거/`CLEAR`·후보 `pipeline_tasks` 빈 일반 TT 교체 양방향 명시 검증) 활성 테이블·SHM 불변을 보존한다 |
| N 내부 빌더 bijection (fault-injection) | 게시 직전 N 내부 빌더 출력에 대해 선행 2개 Successor의 bit `0`, `1` 및 `required_mask=0b11` 정상 후보는 승인한다. 별도 fault-injection 단위 시험으로 `n_tasks` 범위, `dst == src`, 두 incoming edge가 모두 bit `0`, 세 번째 edge 없이 mask `0b111`, mask 밖 edge bit, 상위 16비트 오염(`0x10003`)을 주입해 거절 및 committed candidate/active SHM 불변을 확인한다 |
| SHM ABI 및 초기화 | `void ttsched_init()` 시그니처를 유지하며 비RT `fstat() < 784B`는 `mmap()` 없이 `g_shm_init_errno = EINVAL`(후속 Pipeline API `EINVAL`, `g_shm_mapping = {NULL, 0}`으로 double-`munmap` 방지). 784B 객체는 `784B` 매핑(`g_has_releases = 0`), 1296B `011` 객체는 `1296B` 매핑(`g_has_releases = 1`, `releases[32]` 보존)하며 둘 다 `SIGBUS` 없이 Pipeline API `ENOTSUP`. `shm->version != 2U` skew는 1회 진단 로그 후 `ENOTSUP`. `>= 3640B` 객체는 미게시 상태(`magic = 0`, `pipeline_header.magic = 0`)라도 매핑 크기만으로 `g_shm_pipeline_capable = 1`을 설정하고, 최초 RT 사용 시 extension(`pipeline_header` offset 1296, ABI size `3640`, `version = 2U`)을 원자 검증한다. `ttsched_init()`이 `g_late_attach`·`g_adapter_authorized_mask`·`g_has_consumed_token`·`g_consumed_token`·`g_job.deadline_ns = 0`을 일괄 리셋하고 `unmap_shm()` 및 `pthread_key` destructor가 `g_shm_map_size`를 사용해 누수 `0`건 확인 |
| Task 이름 정확 일치 | `task`와 `task2`라는 서로 다른 슬롯이 있을 때 `find_task_slot("task")`는 `task`만 선택하고, `find_task_slot("task3")`는 `task`/`task2` prefix에 묶이지 않고 `-1`을 반환한다. 기존에 묶인 슬롯 이름이 다른 유효 이름으로 바뀌면 `atomic_name_equals()` 재검증은 `EINVAL`을 반환한다. 16바이트 안에 NUL이 없거나 빈 이름이거나 종료 NUL 뒤에 0이 아닌 바이트가 있는 슬롯은 malformed로 간주해 유효 expected name과 일치하지 않는다 |
| 무-VFS 교체/종료 감지 | RT 경로(`release_source`, `signal_ready`, `wait_data`, `current_job_token`, L1 Source `wait_next_period`, `Timer Master`)에서 `shm_open`/`fstat`/`close` 호출 `0`회 및 16바이트 원자 이름 비교(`atomic_name_equals`/`atomic_name_store`, TSAN 경합 `0`건) 확인. mock 동일 SHM 세대 불일치(`g → g+2`) 시 암묵 채택 없이 `signal_ready`/`wait_data`/`current_job_token`/`release_source` 및 L1 Source `wait_next_period` 모두 즉시 `ESTALE`을 반환한다. 안정 세대에서 `>= 50 ms` 유휴 L1 `wait_data()`·L1 Source `wait_next_period()` 동안 timeout 깨움 `0`, TT enqueue `0`, 선점 kick `0`을 확인한다. `dispatch_counter`와 L1 Source `tasks[].counter` 양쪽의 **`reset-before-wait` Retire-on-Transition 인터리빙**을 명시 시험한다: snapshot(`cur = 0`) 후 `FUTEX_WAIT` 직전 pause → `tt_handover_gate = 1` 또는 post-stop hold 하에서 `magic=0` 무효화 + 영구 보존되는 kicked `dispatch_counter = 1`·`tasks[].counter = 1` + `FUTEX_WAKE(..., INT_MAX)` + `shm_unlink` 후 카운터 `0`인 신규 `O_CREAT\|O_EXCL` 객체 생성 → retired 매핑에서 `FUTEX_WAIT(expected = 0, NULL)` 재개 시 영구 수면 없이 `EAGAIN` → `ESTALE`(token 소비 `0`, 신 객체 접근 `0`, `tt_handover_gate = 1` 하 `SCX_DSQ_LOCAL_ON`/`SCX_DSQ_GLOBAL` dispatch `0`). **Safe Abandonment pause-before-claim**을 시험한다: `ttsched_current_job_token()`이 `pipeline_commit_enter()` 후 비경합 첫 claim CAS 전 pause → Safe Abandonment 수행 → resume 시 `pipeline_commit_alive()`가 `ESTALE`로 즉시 거절(retired token 반환 `0`, `ready_state` 불변). 비RT `ttsched_init()` 후 새 객체 재연결, pause/resume 시 신 object 변경 `0`·old 실행 `0`·old API `ESTALE`을 검증한다 |
| 권한 및 읽기 전용 seqlock | `O_RDWR` Source의 `ttsched_current_job_token()`은 1회 성공(`PUBLISHED -> CLAIMED` CAS, 재호출 `EAGAIN`)하고, `O_RDONLY` Successor의 `ttsched_wait_data()`는 `publication_guard`/SHM 쓰기·`SIGSEGV` 없이 성공한다(L1의 TLS `&g_job` `TIMPANI_TT_COMPLETE_OP` 및 읽기 전용 `releases[idx]` seqlock 포함). Successor `ttsched_current_job_token()`은 `EINVAL`, 일반 TT는 `ttsched_wait_next_period()`, `O_RDONLY`의 `ttsched_current_job_token()`·`ttsched_signal_ready()`·`ttsched_release_source()`는 `EACCES`다. `O_RDWR` Sink(`num_out_edges == 0`) `signal_ready()`는 신원 검증 후 no-op `0` 반환. 배포 manifest의 `timpani-pub` allowlist 및 `timpani-sub` RO 그룹 소속을 검증한다 |
| 공통 `job_token` 취득 | L1 Source(`Phase0RtPort::fire()`, 논리 Task별 `src_ordinal[shm_idx]++`, `R-01` CAS, `ttsched_shm_publish_release()` 보존)와 L2 CBS Source(`ttsched_release_source()`, `TIMPANI_EXEC_CBS` 강제·L1 대상 `EINVAL`)가 `FREE -> PUBLISHED(k)` 전이를 수행하며 중복(`EALREADY`), 역행/불연속(`ESTALE`), 미소비/진행 중(`EAGAIN`)을 거절한다. **L1 Source `release-before-first-wait`**를 시험한다: `ttsched_init()` 후 첫 `ttsched_wait_next_period()` 전에 slot 0 발화(`PUBLISHED(0)`, `tasks[].counter: 0 -> 1`) 시 영구 커서 `g_last_task_counter`가 교착 없이 즉시 `0`을 반환하고 `ttsched_current_job_token()`이 `tok = 0`을 정상 claim한다. `O_RDWR` `ttsched_current_job_token()`은 모든 CAS 시도 직전에 `pipeline_commit_alive()`를 확인하며 `PUBLISHED -> CLAIMED` 1회 claim(`FREE`/중복 `CLAIMED` 시 `EAGAIN`), `ttsched_signal_ready(k)` 성공 시 `CLAIMED -> FREE` 전이한다(완료 후 반복 `signal_ready(k)`는 `ESTALE`). `period < H` 반복 TtSlot 10개는 단일 ordinal stream(`0..9`)을 공유하며 `< 1`주기 지연·`CLOCK_REALTIME` step·`0xFFFFFFFF → 0` wrap에 일관된다 |
| fan-out 사전검증 | 다중 edge Source에서 `n_tasks` 경계 오염 및 뒤쪽 edge 손상(`dst_idx`, `bit_idx`, `required_mask` 상위비트/소속, `trigger_mode`, `execution_model`, 중복 destination, `num_out_edges` overflow, L1 Successor `pending >= 1` → `EOVERFLOW`)시켜 `signal_ready`를 호출한다. 정확한 `errno`(`EINVAL`/`EOVERFLOW`/`ESTALE`/`EALREADY`)와 첫 CAS 전 전체 fan-out 변경 `0`건이어야 한다. 유효 fan-out은 모든 CAS 완료 후 첫 CBS wake 발생. 첫 CAS 이후 Source 종료 failpoint는 cooperative-only 전제 이탈/chain run 실패로 관측 기록(복구 Phase 2) |
| payload visibility/retention | *(시스템 `AC-DD-P0-01`과 분리된 PoC 애플리케이션 전제 진단 `BM-DD-P0-04`)* 최소 2-slot PoC로 publish-before-signal과 `wait_data(token)` 후 동일 payload 읽기·미덮어쓰기를 관측한다. payload 위치·ack·byte 무결성은 TIMPANI API 소유가 아닌 애플리케이션 계약이다 |
| 동시성 및 drain/Lost Wakeup | 64비트 `ready_state` CAS lock-free, 마지막 선행 CAS의 mask reset+sequence 증가 원자성, cooperative 실행에서 동시 경합 시 1회 dispatch 확인. 정상 `WRITER_PENDING=1` drain 중 `pipeline_commit_alive()`로 commit+wake 완결(Lost Wakeup `0`) 및 `DDR-011` `tt_handover_gate` 직렬화 확인. `pipeline_commit_enter()` 실패 롤백은 drain waiter를 깨우고, 실패한 `tm_pipeline_commit_enter()`는 caller release `0`회다. `min(5 ms, H/4)` 이연과 50 ms 종료 Safe Abandonment 검증 |
| 주기 신원 및 FIFO 소비 | 활성 token `k`에서 A 부분 완료는 A bit만 기록하고 ready sequence·dispatch·wake 불변. 별도 케이스로 검증한다: 완료된 Source A의 반복 `signal_ready(k)`(`CLAIMED(k) -> FREE(k)` 이후)는 `ESTALE`, 중복 `release_source(k)` 및 호출자가 유효한 `CLAIMED` 또는 소비-토큰 Successor 상태를 보유한 활성 중복 predecessor bit는 `EALREADY`, `A → B → C`에서 중간 Successor B가 성공적인 `wait_data()` 전 `signal_ready(0)` 호출 시 `EAGAIN`·token `0`만 전달 후 job `1` 미수신 상태에서 `signal_ready(1)` 호출 시 `ESTALE`(C 변경 `0`, `UINT32_MAX -> 0` wrap 포함), `A(k+1)`/`B(k+1)`는 `ESTALE`, 거절 호출은 fan-out 불변. 미게시 3640B SHM 부착(`g_shm_pipeline_capable = 1`, `g_attached_before_publish = 1`)은 게시 후 FIFO로 token `0`을 소비하고, 미활성 부착(`!slot_has_activated(st) && cur == 0 && st == 0`)은 `(gen, inst, idx, cursor = 0, synced = 1)`을 즉시 바인딩해 첫 `wait_data()` 전 dispatch(`0 -> 1`)나 첫 L1 Source `ttsched_wait_next_period()` 전 release(`PUBLISHED(0)`, `tasks[].counter: 0 -> 1`)에서도 교착 없이 token `0`을 정상 소비한다. `UINT32_MAX -> 0` wrap 후(`dispatch_counter == 0`, `ready_sequence == 0`, `ready_mask == 0`, sticky bit 18 `TIMPANI_SLOT_ACTIVATED == 1`)를 포함한 활성 세대 late attach는 모든 Pipeline API에서 `publication_guard` 획득 전 `ENOTSUP`(guard 진입 `0`, replay `0`, 상태 불변)을 반환하며, `release_source()` 외부 어댑터는 `pipeline_precheck_release_target()` + `g_adapter_authorized_mask` 격리를 검증한다(미사용 Source A release 후 이미 활성인 Source B 호출 시 **`publication_guard` 쓰기·진입 `0`회**로 `ENOTSUP`·변경 `0`, 동시 TOCTOU는 guard 내부 재검증이 차단, 첫 호출 실패 `job_token = 1`→`ESTALE` 시 비트 미마킹, 유효 `ttsched_init()` 시 `g_late_attach`·`g_adapter_authorized_mask`·`g_last_task_counter`·`g_task_counter_synced`·`g_job.deadline_ns` 리셋). `wait_data()` 경계값 `(cur=1, cursor=0) -> 0`, `(cur=2, cursor=0) -> EOVERFLOW`, `(cur=0, cursor=0xFFFFFFFF) -> 0xFFFFFFFF`, `(cur=1, cursor=0xFFFFFFFF) -> EOVERFLOW`(L1 Successor가 미보고 `g_job.deadline_ns != 0`으로 진입한 경우 포함: 진입 시 완료 보고 및 `0` 클리어 후 `EOVERFLOW`에서 cursor/출력/SHM 및 완료 보고 후 `g_job`(`0`) 불변)를 확인한다 |
| wake 계약 | 안정 세대의 `dispatch_counter` 증가(L1 Source는 `PUBLISHED`와 결합된 `tasks[].counter` 증가)만 실행 wake로 취급한다. Retire-on-Transition 하에서 무효화된 구세대 제어 kick(`tt_handover_gate = 1` 또는 post-stop hold 하 `magic=0` 후 영구 보존되는 `dispatch_counter++` 및 `tasks[].counter++` + `FUTEX_WAKE(..., INT_MAX)` + `shm_unlink`)은 무-timeout `FUTEX_WAIT`를 `EAGAIN` 또는 깨움으로 이탈시켜 `ESTALE`을 반환(`reset-before-wait` 영구 수면 `0`, job 소비 `0`, `releases[]` 미접근, `tt_handover_gate = 1` 하 `SCX_DSQ_LOCAL_ON`/`SCX_DSQ_GLOBAL` dispatch `0`)하고 교체 시 신규 `O_CREAT\|O_EXCL` 객체(카운터 `0`)를 사용한다. 상태·세대 불변인 비제어 OS 시그널(`EINTR`)·커널 spurious wake는 사용자 공간에서 job 실행 `0`회·비RT 재매핑 없이 안전 재대기한다(Phase 0는 `timpani.bpf.c` 무변경 원칙상 zero-enqueue/kick 보장을 제어된 유휴·미발화·게이트 시나리오로 한정한다). 제어된 `>= 50 ms` 유휴 L1 대기 중 주기 timeout 깨움/TT enqueue/kick은 `0`건이다. `0x7fffffff` 경계 modulo 비교는 중복/누락이 없다 |
| L1 gate | `Phase0RtPort::fire()`에서 항상 `next_tt_start`를 먼저 갱신하고 `ALL` 전 또는 `pending == false`일 때 `update_current_slot()`·`ttsched_shm_publish_pipeline_release()`·`FUTEX_WAKE`를 생략한다(`releases[]`·`SLOT_NONE` 미덮어쓰기, Runnable 전환/BPF kick/fault `0`). `tm_pipeline_commit_enter()` 성공 시에만 1회 release(실패 시 `0`회). slot 전 ready는 `releases[idx]`(`counter = next_dispatch`, `CLOCK_TAI` `deadline_ns`)와 함께 1회 dispatch하며, `wait_data()`가 `g_job.deadline_ns`를 로드해 다음 진입 시 `TIMPANI_TT_COMPLETE_OP`로 완료를 보고(중간 노드 및 `O_RDONLY` Sink L1 Successor의 overrun 시 BPF `tt_job_complete` `FAULT_DMISS` 방출, retire/`ESTALE` 직전 마지막 job 포함, BPF 변경 `0`줄, L2 CBS 미호출)하고 `pending == 1` 상태에서 재호출된 L1 `signal_ready()`는 `EOVERFLOW`를 반환한다 |
| L2 gate | packed `ALL` CAS 뒤 즉시 `dispatch_counter+1`과 futex wake `1`; 실제 CPU 실행은 CBS budget/Gap에 따라 지연 가능. Phase 0 동일 L2 Task의 `008` `ttsched_evt_wait()`와 `009` `ttsched_wait_data()` 혼용 금지 |
| CBS BPF 경계 | TT active 또는 실행 중 예산 소진(throttled 상태; PR `#75` 기준 `budget_us > 0 && period_us > 0`)일 때 CBS Task는 즉시 dispatch되지 않고 release가 유지되어 승격 후 집행된다(PR `#75`의 L2 `BUDGET_EXCEED` 단독 보고, `SCX_OPS_ENQ_LAST`/replenisher 전제, `CBS_ACT_TOL_US = 50 µs` `JOB_FLAG_CARRYOVER` 함께 기록) |
| 조합 | Source/Successor 역할을 섞어 TT→TT, TT→CBS, CBS→TT, CBS→CBS 각 최소 1회 통과 |

SRS-009 §5.1의 boundary matrix는 위 시험 행을 다음과 같이 역추적한다.

| BM | LLD 시험 접점 | 최소 관측 필드 |
|:---|:---|:---|
| **BM-DD-P0-01** | `공통 job_token 취득`, `wake 계약` | source release state, token, downstream ready sequence, `clock_gettime` call count |
| **BM-DD-P0-02** | `주기 신원 및 FIFO 소비`, `SHM ABI 및 초기화` | `dispatch_counter`, `g_attached_before_publish`, init cursor, first returned token, replay count |
| **BM-DD-P0-03** | `fan-out 사전검증`, `동시성 및 drain/Lost Wakeup` | failpoint, destination별 mask/sequence, wake count, partial-state/disposition |
| **BM-DD-P0-04** | `payload visibility/retention` | payload token/generation/pattern, producer reuse event, consumer completion |
| **BM-DD-P0-05** | `권한 및 읽기 전용 seqlock` | UID/GID/ACL, allowlist membership, API `errno` |
| **BM-DD-P0-06** | `무-VFS 교체/종료 감지`, `동시성 및 drain/Lost Wakeup`, `wake 계약` | normal drain `WRITER_PENDING` wake completion, `g→g+2` `ESTALE`, pause/resume point, old/new instance, late CAS/wake, old API result |
| **BM-DD-P0-07** | `fan-out 사전검증`, `동시성 및 drain/Lost Wakeup` | fan-out=8, concurrent writers, latency distribution, wake order/count, timeout/`EAGAIN` |

타깃 미실행 시 하드웨어 검증은 미수행으로 기록한다.
