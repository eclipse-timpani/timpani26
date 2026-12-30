<!--
SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
SPDX-License-Identifier: MIT
-->

# LLD-009: Data-Driven Workload — Phase 0 상세 설계

**작성일:** 2026-10-27
**최종 수정:** 2026-12-29 (B-1 registration path, owner 결정, M-8 result contract)
**상태:** 009-owned Phase 0 상세 설계와 M-8은 승인됐다. 008 B-1 public record는 있고 011 owner decision은 2026-12-29 name/date만 기록됐으며 public PR record는 pending이다. 이후 008 변경은 차단되지 않는다.
구현 및 타깃 검증은 미완료다.
**상위 기준:** [REQ-009](REQ-009-data-driven-workload.md) §1.5, §6, §7.1, §8.2, [SRS-009](SRS-009-data-driven-workload.md), [HLD-009](HLD-009-data-driven-workload.md)
**설계 결정:** [DDR-009](DDR-009-data-driven-workload.md) `D-DD-P0-01`..`05`, [DDR-011](DDR-011-runtime-table-update.md) `D-P0-05`, `D-P0-06`

---

## 1. 설계 경계, 승인 범위 및 기존 접점

본 문서는 Phase 0의 공통 DAG 자료구조, ready/dispatch 분리, TT/CBS 실행 어댑터, 사전 확인과 시험 접점만 상세화한다. Phase 1의 Window/혼합 `E2E` 및 Phase 2의 `SKIP`/복구 상태 기계는 포함하지 않는다.

| 기존 접점 | Phase 0 상세 설계 의도 | 승인·호환 제약 |
|:---|:---|:---|
| `timpani-o/proto/*.proto` | `optional` Task class override(`protoc >= 3.15`), 구조화 `TaskReference`(`task_id` ↔ `TaskInfo.name`), workload/task hash 쌍 공통 DAG metadata(`ExecutionModel.DATA_FLOW = 2` 미사용) | `OI-DD-01`; field 11/12/13은 제안 추가(checked-in proto 파일에 미존재, DDR-008 `D-29`도 field 11 미추가) |
| `sample-apps/src/libttsched.h/c` | 011 1296 B ABI와 API는 유지하고, 009 `/timpani_data` 독립 mapping/TLS, exact-size ABI, 011/009 pair generation validation, Source CAS, late attach, read-only `wait_data`, `timpani_data_commit_enter/exit`, held-guard pair liveness, VFS-free RT check를 추가 | `OI-DD-02`; independent object/namespace, 011 1296 B ABI 불변 |
| `timpani-o/src/schedinfo_service.{h,cpp}` | `ConvertToClassifiedTasks()` explicit-over-inherit 해석·rollback을 유지하면서 `phase0_runtime.cpp`가 CBS entry의 canonical key가 모두 009 Pipeline member인 최초 table은 수용하고 ordinary CBS는 이 mode에서 계속 거절하도록 확장 | 기존 API 보존; ordinary CBS에는 009 semantic 적용 안 함 |
| `timpani-o/src/global_scheduler.*` | DAG 검증, Pipeline table 안의 CBS-only `hyperperiod_us > 0` 보장, `place_tt_slots()`의 `(topo_rank, deadline_us, ...)` + `min_start` L1→L1 순서 보장 및 graph meta 분리 생성 | 기존 API 보존; Pipeline이 없는 CBS-only table은 변경하지 않음 |
| `timpani-n/src/main.cpp` | `phase0_prepare.cpp`가 009 Pipeline key인 CBS entry만 수용하도록 확장해 TT/Pipeline CBS를 함께 등록하고 ordinary CBS/live Pipeline update는 거절한다. Pipeline CBS에만 `EvtRuntime::bind_source()`를 생략하고 default non-Phase0 path의 ordinary CBS 008 binding은 유지한다 | 계층별 가능성 재계산 없음; 구현과 four-mode evidence는 Timpani-N implementation PR gate |
| `timpani-n/src/timer_master.*`, `phase0_handover.*` | `DDR-011 Phase 0` 상주 RT 스레드(`enable_phase0()` / `phase0::RtSlot::PipelineRole` / `Phase0RtPort::fire()`, 기존 `ttsched_shm_publish_release()` 보존)에서 011 generation과 009 `schedule_generation` pair를 확인하고 L1 Source/Successor gate를 연다. 009 `publication_guard`는 object별로 011 `tt_handover_gate`와 ordered publication protocol로 연결한다 | 011 layout 변경 및 L2 release는 하지 않음 |
| `timpani-n/src/bpf/timpani.bpf.c` | 기존 `SCHED_TYPE_TT`/`CBS` dispatch gate 변경 없이 재사용 | 별도 DSQ 없음 |

---

## 2. L-DD-P0-01 — 독립 `/timpani_data` 공유 메모리 레이아웃

008 `/timpani_evt`와 같은 소유권 원칙을 적용한다. 009 Pipeline state는 DDR-011의
`/timpani_ttsched`를 확장하지 않고, Timpani-N이 소유하는 별도 POSIX SHM object에 둔다.
011 `struct timpani_ttsched_shm`의 크기, field offset, `version = 2U`,
`tasks[]`/`releases[]`, publication protocol은 변경하지 않는다. 009 object 이름
`/timpani_data`, library namespace, ABI version, object ownership은
[SRS-009](SRS-009-data-driven-workload.md) §6의 `OI-DD-02` 승인 기록에서 009-owned
Phase 0 범위로 승인했다. 다른 feature의 object 이름·magic·version과 독립이며,
다른 문서군의 object/interface 변경은 해당 owning document의 승인이 계속 필요하다.
이 object는 동일 노드 native-endian C shared-memory object이며 node/architecture를
넘는 portable wire format이 아니다.

아래 code block은 계약의 통합 view다. fixed ABI definition, structure, static
assertion은 `timpani_data_shm.h`, drain timeout과 atomic/commit guard helper는
`timpani_data_shm_proto.h`에 둔다. 이 block은 두 header의 실제 placement를 대체하지
않는다. 실제 header의 assertion은 언어별 alias 매크로 `TIMPANI_DATA_STATIC_ASSERT`(C는
`_Static_assert`, C++은 `static_assert`)로 선언되며, 위 block의 `_Static_assert` 표기는
그 expand 결과다.

```c
#define TIMPANI_DATA_NAME        "/timpani_data" /* 승인된 OI-DD-02 009 이름 */
#define TIMPANI_DATA_MAGIC       0x44415441U     /* "DATA" */
#define TIMPANI_DATA_ABI_VERSION 1U
#define TIMPANI_DATA_MAX_TASKS        32U
#define TIMPANI_DATA_MAX_OUT_EDGES    8U

#define TIMPANI_DATA_PUB_WRITER_PENDING 0x80000000U
#define TIMPANI_DATA_PUB_SHUTDOWN_DRAIN_MS    50U
#define TIMPANI_DATA_TRIG_ALL           0U
#define TIMPANI_DATA_TRIG_ANY           1U /* Phase 0 게시 금지 */

#define TIMPANI_DATA_READY_MASK             0x0000FFFFULL
#define TIMPANI_DATA_SOURCE_STATE_FREE      0x00000000ULL
#define TIMPANI_DATA_SOURCE_STATE_PUBLISHED 0x00010000ULL
#define TIMPANI_DATA_SOURCE_STATE_CLAIMED   0x00020000ULL
#define TIMPANI_DATA_SLOT_ACTIVATED         0x00040000ULL
#define TIMPANI_DATA_SOURCE_HAS_TOKEN       TIMPANI_DATA_SLOT_ACTIVATED
#define TIMPANI_DATA_READY_SEQUENCE_SHIFT   32
#define TIMPANI_DATA_READY_SEQUENCE_MASK    0xFFFFFFFFULL

struct timpani_data_out_edge {
    uint16_t dst_slot_idx;
    uint16_t bit_idx;
};

enum timpani_data_exec_model {
    TIMPANI_DATA_EXEC_TT = 0,
    TIMPANI_DATA_EXEC_CBS = 1
};

struct timpani_data_slot {
    uint64_t workload_id_hash;
    uint64_t task_id_hash;
    uint64_t ready_state;
    uint32_t required_mask;
    uint32_t dispatch_counter; /* execution-wake futex word */
    uint16_t num_out_edges;
    uint16_t trigger_mode;
    uint16_t execution_model;
    uint16_t reserved;
    struct timpani_data_out_edge out_edges[TIMPANI_DATA_MAX_OUT_EDGES];
};

struct timpani_data_header {
    uint32_t magic;                 /* 0 = unpublished/retired */
    uint16_t abi_version;
    uint16_t reserved0;
    uint32_t abi_size;              /* sizeof(struct timpani_data_shm) */
    uint32_t publication_guard;     /* drain/finalization futex; bit31 pending */
    uint64_t instance_id;           /* object 교체마다 신규 nonzero 값 */
    uint64_t publication_generation;/* 009 object의 짝/홀 게시 세대 */
    uint64_t schedule_generation;   /* 활성 /timpani_ttsched generation binding */
    uint64_t origin_epoch_ns;       /* 진단/Phase 1 메타데이터, token 원천 아님 */
    uint64_t hyperperiod_us;        /* 진단/Phase 1 메타데이터 */
    uint32_t n_pipeline_tasks;
    uint32_t max_pipeline_tasks;
};

struct timpani_data_shm {
    struct timpani_data_header header;
    struct timpani_data_slot pipeline[TIMPANI_DATA_MAX_TASKS];
};

_Static_assert(__atomic_always_lock_free(sizeof(uint64_t), 0),
               "64-bit ready_state must be lock-free");
_Static_assert(_Alignof(struct timpani_data_header) == 8,
               "009 header must retain 8-byte alignment");
_Static_assert(sizeof(struct timpani_data_header) == 64,
               "009 header ABI size is 64 bytes");
_Static_assert(_Alignof(struct timpani_data_slot) == 8,
               "009 slot must retain 8-byte alignment");
_Static_assert(sizeof(struct timpani_data_slot) == 72,
               "009 slot ABI size is 72 bytes");
_Static_assert(offsetof(struct timpani_data_slot, ready_state) == 16,
               "ready_state offset is part of ABI v1");
_Static_assert(offsetof(struct timpani_data_slot, dispatch_counter) == 28,
               "dispatch_counter is a 4-byte aligned futex word");
_Static_assert(offsetof(struct timpani_data_slot, out_edges) == 40,
               "out_edges offset is part of ABI v1");
_Static_assert(sizeof(struct timpani_data_shm) == 2368,
               "009 total ABI size is 2368 bytes");
_Static_assert(sizeof(struct timpani_data_shm) ==
                   sizeof(struct timpani_data_header) +
                       TIMPANI_DATA_MAX_TASKS * sizeof(struct timpani_data_slot),
               "009 ABI size must be self-consistent");
```

### 승인된 ABI v1 레이아웃

`TIMPANI_DATA_ABI_VERSION = 1`은 target native-endian, `packed` attribute 없는 naturally-aligned C 표현이다. Phase 0 writer와 reader는 같은 노드에서 실행하므로 이 layout은 wire format이 아니다. field 삽입·삭제·재정렬, 크기·offset·alignment, enum 저장 표현, futex word, total size 변경은 ABI version 증가와 별도 PL 승인을 요구한다.

| 구조 / field 그룹 | Offset | Size | Alignment / Atomic 역할 |
|:---|---:|---:|:---|
| `timpani_data_header` | 0 | 64 B | 8 B |
| `magic`, `abi_version`, `reserved0`, `abi_size`, `publication_guard` | 0 | 16 B | 4/2 B field; `publication_guard`는 atomic writer state이자 drain/finalization futex word |
| `instance_id` | 16 | 8 B | 8 B, stable-publication 검사용 atomic load |
| `publication_generation` | 24 | 8 B | 8 B, 짝/홀 publication state |
| `schedule_generation` | 32 | 8 B | 8 B, stable 011 generation binding |
| `origin_epoch_ns`, `hyperperiod_us` | 40 | 16 B | 8 B; 진단/Phase 1 metadata, token source 아님 |
| `n_pipeline_tasks`, `max_pipeline_tasks` | 56 | 8 B | 4 B field; `n_pipeline_tasks`는 사용 slot upper bound(`최고 member index + 1`)이며 member count/prefix length가 아님 |
| `pipeline[32]` | 64 | 2304 B | 8 B, 72 B slot 32개 |
| `timpani_data_slot` | `64 + 72 * i` | 72 B | 8 B |
| `workload_id_hash`, `task_id_hash`, `ready_state` | 0 / 8 / 16 | 24 B | 8 B; `ready_state`는 lock-free 64-bit CAS state |
| `required_mask`, `dispatch_counter` | 24 / 28 | 8 B | 4 B; `dispatch_counter`는 execution-wake futex word |
| `num_out_edges`, `trigger_mode`, `execution_model`, `reserved` | 32 / 34 / 36 / 38 | 8 B | 2 B; model value는 fixed `uint16_t` ABI field |
| `out_edges[8]` | 40 | 32 B | 2 B member, edge당 4 B |
| `timpani_data_shm` | 0 | **2368 B** | 8 B; advertised `abi_size` exact match |

reader는 `magic`, `abi_version`, exact `abi_size`가 모두 같을 때만 ABI v1을 수용한다.
`publication_generation`과 `schedule_generation`은 data-state validation이지 ABI
compatibility selector가 아니다. 011 generation은 `uint32_t`, 009
`schedule_generation`은 `uint64_t`이며 binding 비교는
`(uint64_t)011_generation == 009_schedule_generation`의 zero-extension이다. 초기화 시 `ready_state = 0`, `dispatch_counter = 0`와
reserved/capacity-inconsistent zero 값은 nonvalid/odd publication generation에서만
설정하고, valid even publication은 완성된 layout을 한 번에 노출한다.

### 2.1 011 ABI 불변과 3-object 분리

| Object | 소유/내용 | 009 계약 |
|:---|:---|:---|
| `/timpani_evt` | 008 Event queue/Job/deadline | 009는 008 counter·permission·generation·layout·Event identity를 실행 상태로 공유·변경·상관·해석하지 않는다. 유일한 008 관찰은 retained mapping에 대한 bounded read-only same-Task conflict probe다 |
| `/timpani_ttsched` | 011 TT task wake/release/deadline | 크기·offset·version·API를 그대로 유지한다. 009 owner는 안정 `generation`을 binding 검사용으로 읽기만 한다 |
| `/timpani_data` | 009 DAG ready/token/dispatch state | 009 전용 object. 자체 magic/version/size/instance/publication generation/ACL/retirement을 가진다 |

008 probe는 non-RT 경로에서 read-only exact-size mapping을 한 번 attach해 유지한다.
RT 009 entry는 이 retained mapping만 읽으며 VFS/fd call, allocation, remap/unmap을
하지 않는다. 008 object 부재 또는 불량 header/size는 “008 binding 미관찰”로
처리하지만, 이 결과는 009 pair validity나 008/011 permission을 부여하지 않는다.

009 object 부재·skew·corruption은 기존 011-only client의 `ttsched_init()`와
`ttsched_wait_next_period()`를 실패시키지 않는다. Pipeline API만 fail-closed한다.
반대로 `/timpani_ttsched`가 invalid이면 TT 실행과 009 dispatch를 모두 금지한다.

### 2.2 Mapping과 API 초기화

- 기존 `libttsched` 공개 API와 011 mapping은 그대로 유지한다.
- 009 API는 별도 mapping state와 TLS cursor를 추가하며, `/timpani_data`는 Pipeline
  API 최초 사용 또는 `ttsched_init()`의 opt-in 경로에서 비RT로 한 번만 연다.
- `fstat()`은 각 object에 대해 독립 수행한다. 009 mapping은 자신의 `abi_size`와
  정확히 일치하는 크기로 `mmap()`하며 784/1296 byte 011 tier 호환은 적용하지 않는다.
- 009 init 실패는 `g_data_init_errno`에 기록하고 009 API에서 동일 오류를 반환한다.
  기존 TT API는 011 mapping이 유효하면 계속 동작한다.
- unmap은 object별 descriptor와 `map_size`를 사용하며 한 object의 unmap이 다른
  mapping state를 초기화하지 않는다.
- RT 경로는 `shm_open`/`fstat`/`close`를 수행하지 않는다. 안정 상태 검사는
  각 object의 atomic field와 Task name, generation pair만 사용한다.

### 2.3 Generation binding과 ordered publication

009 slot은 Task key와 011 `schedule_generation`에 결속된다. Pair validation은 다음을
모두 확인한다.

1. `/timpani_ttsched`: 유효 magic, `version = 2U`, nonzero even generation.
2. `/timpani_data`: 유효 magic, 009 ABI version/size, nonzero even
   `publication_generation`, 동일 `instance_id`.
3. 009 header `schedule_generation == /timpani_ttsched.generation`.
4. Task key와 execution model이 O→N metadata 및 011 TT/CBS 등록과 정확히 일치.

불일치가 하나라도 있으면 stale로 판정하고 009 work는 수행하지 않는다. 두 object를
단일 POSIX SHM transaction으로 교체할 수 없으므로 **failure-capable 009
prepare/validate → DDR-011 handover → prevalidated non-failing Timpani-N
role/magic/even-marker finalization**을 사용한다. hidden candidate는 invalid/odd로
유지한다. 011 handover commit 후에는 사전검증된 role enable, valid `magic`, final even
`publication_generation` store만 수행한다. final marker가 client activation point이고
그 전 Pipeline execution은 차단하며 ordinary TT는 011 path를 유지한다.

Pair-publication contract의 failure boundary는 다음과 같다.

1. 기존 role을 quiesce하고 011 state 변경 전 hidden 009 candidate를 create/populate/validate한다. pre-handover failure는 candidate를 폐기하며 011 state 미변경 reject는 O/N accepted state 유지와 `TableApplied(success=false)`가 가능하다.
2. DDR-011 handover 시작 후 failure는 false rollback이 아니라 011 no-ACK/trial-failed/disconnect다.
3. 011 attempt가 applied status, stable candidate generation, old-bank cleanup을 모두 확인한 뒤에만 prevalidated role/`magic`/final even marker를 store한다. `apply()` 반환만으로는 부족하며 final marker가 activation point다. Pipeline 011-only execution은 `0`, ordinary `kNone` TT는 독립 path다.
4. 명시 retry는 새 candidate/`instance_id`를 사용하고 retained planner model은 diagnostic state다. process-crash recovery/owner reclaim은 Phase 2다.
5. Phase 0는 initial 011/009 handover만 지원한다. node에 Pipeline이 active이면 ordinary-only와 recovery-STOP snapshot을 포함한 모든 후속 full-table candidate를 state 변경 전에 거절하며 Pipeline 종료는 daemon stop뿐이다. live handover는 Phase 1이다.

daemon 종료·재시작 시 009 `publication_guard`의 active commit을 drain/abandon한 뒤
object를 invalidate하고 `shm_unlink()`한다. 구 mapping client는 magic/instance
mismatch를 `ESTALE`로 관찰한 뒤 비RT 경로에서 재attach한다.

### 2.4 Permission과 failure boundary

`/timpani_data`의 `O_RDWR` 권한은 008 `/timpani_evt`나 011 `/timpani_ttsched` write
권한을 뜻하지 않는다. outgoing edge를 발행할 수 있는 Task(Source 또는 중간 Producer)는 009 `O_RDWR` mapping과 009 전용 `timpani-data-pub` ACL을 사용한다. ordinary 008 Event source가 쓰는 `timpani-pub`와 별개이며 Pipeline CBS Source의 009 release path에는 008 wake group을 사용하지 않는다. 후행 신호가 없는 Sink/terminal consumer는 `O_RDONLY`를 사용하고 008/011 write 권한을 얻지 않는다. 동일 009 group 내부 악의적 corruption isolation은 별도 capability/mediator 과제다.

---

## 3. L-DD-P0-02 — `libttsched` 동기화 및 안정 게시 확인 (`libttsched.c`)

### 3.1 SHM 매핑, 배포 권한 모델 및 공개 API 계약

- 기존 `void ttsched_init(void)`와 `int ttsched_wait_next_period(void)`는 011
  `/timpani_ttsched` 전용 ABI·동작을 유지한다. 일반 TT client는 009 object를 열지
  않아도 동일하게 동작해야 한다.
- 009 Pipeline API는 독립 관리되는 009 pointer/mapping identity(`g_data_shm`,
  `g_data_mapping_device`, `g_data_mapping_inode`)와 009 TLS state
  (`g_data_init_errno`, instance/publication binding, slot index, dispatch cursor)를
  사용한다. 초기화는 011 mapping과 009 mapping을 각각 검증·정리하며 실패한 한쪽이
  다른쪽의 정상 mapping을 리셋하지 않는다.
- Pipeline client의 009 API는 현재 `libttsched`와 같은 순서로 invalid/retired magic,
  ABI version/size, admission state, publication/instance, schedule generation,
  closing 011/009 tuple을 확인한다. code와 문서에서 `EACCES` permission, `ENOTSUP`
  ABI skew, `EAGAIN` unpublished/admission, `ESTALE` stale/retired, `ENOENT` absent
  mapping 또는 zero-hash nonmember를 동일하게 분류한다. object absence `ENOENT`만
  preactivation non-RT `ttsched_init()` remap 대상이고 final nonmember `ENOENT`는 아니다.
- fan-out을 발행할 수 있는 Task(Source 또는 중간 Producer)는 `/timpani_data`에 `O_RDWR`로 attach하되 `/timpani_evt` 또는 `/timpani_ttsched` write capability를 얻지 않는다. 후행 신호가 없는 terminal Sink는 `O_RDONLY`; 중간 Successor는 `signal_ready()`를 위해 writer mapping을 사용한다.
- 4개 core Pipeline operation과 support export를 유지한다. 모든 RT 재검증은 011/009
  pair와 final marker를 확인한다. object 부재 `ENOENT`는 activation 전 non-RT
  `ttsched_init()` 재호출로만 remap할 수 있다. 반면 index upper-bound 밖 또는 zero-hash
  nonmember `ENOENT`는 `ttsched_init()`으로 member가 되지 않는다.
- startup/test owner는 필요한 모든 Pipeline member preattach가 완료될 때까지 L1 Timer
  Master와 L2/external Source owner의 첫 release를 막는다. token `0`은 이 barrier 뒤
  첫 activation에서 claim 가능하며 preattach 누락은 assumption departure다.
- active-generation late attach는 009 Phase 0에서 `ENOTSUP`이다. 최초 publication 전에
  attach한 client만 cursor 0으로 합류하며 multi-hop chain resync는 미지원이다.
- `ttsched_wait_data()`는 read-only path로 남고 `publication_guard`에 쓰지 않는다.
  Source fan-out과 writer commit은 guard를 사용해 게시 세대 전환과 직렬화한다.
- 기존 TT client의 `unmap_shm()`와 009 client의 별도 unmap은 각 object의 stored
  `map_size`를 사용한다. 011 784/1296 byte tier 호환은 011 implementation에만
  속하며, 009 layout에 reinterpret하지 않는다.

#### 공개 009 Client API와 내부 Owner 계약의 경계

Phase 0 client surface에는 4개 규범 009 core operation과 2개 009-specific
sample/verification 지원 export가 있다. header는 또한 공유 non-RT integration 지원
`ttsched_refresh_protocol_probes()`와 011 bounded-wait 지원
`ttsched_wait_next_period_until()`을 보존한다. 후자는 009 API가 아니다. pair validation,
publication guard, TT/CBS dispatch adaptation, retirement은 owner/internal 계약이며
helper 이름을 가진다고 public API가 되지는 않는다. 규범 error와 상태 전이는 SRS-009
§3.2가 소유하고 아래 pseudocode는 그 계약을 구체화한다.

| Public Entry | 분류 | SRS 계약 | LLD 상세 | Public API 규칙 |
|:---|:---|:---|:---|:---|
| `ttsched_release_source()` | Core operation | `REQ-DD-P0-F-004` | §3.2.3 Source Release와 Destructive Claim | 기존 009 API; L2 Source 전용 |
| `ttsched_current_job_token()` | Core operation | `REQ-DD-P0-F-004`, `REQ-DD-P0-F-005` | §3.2.3 | 기존 009 API; destructive Source claim |
| `ttsched_signal_ready()` | Core operation | `REQ-DD-P0-F-005` | §3.2.4 | 기존 009 API; 새 helper export 없음 |
| `ttsched_wait_data()` | Core operation | `REQ-DD-P0-F-006` | §3.2.5 | 기존 009 API; read-only wait/consume path |
| `ttsched_wait_data_until()` | 보존 009 지원 export | `REQ-DD-P0-F-006` | §3.2.5 bounded wait variant | 기존 sample-runner export; 같은 consume barrier, deadline `EAGAIN` |
| `ttsched_data_metadata()` | 보존 009 지원 export | `REQ-DD-P0-F-006` | §3.1/§3.2 pair/lifetime 검사 | 기존 sample/verification export; final marker 전 active metadata 없음 |
| `ttsched_refresh_protocol_probes()` | 공유 non-RT 지원 export | integration support | 009 RT algorithm 밖 | retained protocol probe 갱신; 009 operation 또는 RT path가 아님 |

`ttsched_wait_next_period_until()`은 별도의 기존 011 bounded-wait export이며 위 009
four-core/two-support inventory에 속하지 않는다.

| Internal / Owner 계약 | 주 소유자 | LLD 위치 |
|:---|:---|:---|
| stable 011/009 pair validation과 liveness | `libttsched` / Timpani-N | §3.2.2, §4.3.1 |
| `publication_guard`, commit entry/exit, writer drain | Timpani-N / 009 writer | §3.2.6, §4.2 |
| L1/L2 dispatch adaptation | Timer Master / CBS owner | §4.3 |
| publication, invalidation, retirement, unlink | Timpani-N | §2.3, §4.2 |

새 public function을 추가하거나 internal helper를 외부에 노출하는 것은 별도
`CON-DD-05` 결정이며 본 LLD에서 자동 승인하지 않는다.

### 3.2 안정 pair 확인과 Pipeline API 알고리즘

#### 3.2.1 독립 mapping state

```c
static __thread volatile struct timpani_ttsched_shm* g_shm;
static __thread volatile struct timpani_data_shm* g_data_shm;
static __thread int      g_data_init_errno;
static __thread int32_t  g_data_idx = -1;
static __thread uint64_t g_data_instance_id;
static __thread uint64_t g_data_publication_generation;
static __thread uint32_t g_data_dispatch_cursor;
static __thread int      g_data_dispatch_synced;
static __thread int      g_data_has_consumed_token;
static __thread uint32_t g_data_consumed_token;
```

Task name lookup은 011 `g_shm->tasks[]`에서 index를 얻고 같은 index를 009
`g_data_shm->pipeline[]`에 사용한다. 009 object에는 `tasks[]` name/counter/release
사본을 두지 않는다. owner/test section의 다음 축약명은 별도 public/internal symbol이
아니며 현재 구현에서는 아래 이름 또는 형태에 대응한다.

| 설계 축약명 / 계획 label | 현재 구현 이름 또는 형태 |
|:---|:---|
| `read_stable_tt_data_pair()` | `data_read_stable_pair()` / `data_read_stable_pair_named()` |
| `stale_errno()` | errno를 분류한 뒤 호출하는 `data_fail()` |
| `read_matching_tt_release()` | `data_read_exact_release()` |
| `g_late_attach` | `g_data_late_attach` |
| `pipeline_precheck_release_target()` | `data_preflight_named_target()` |
| `g_adapter_authorized_mask` | slot별 `g_target_bindings[]` authorization state |
| `slot_has_activated()` | packed `TIMPANI_DATA_SLOT_ACTIVATED` 확인 |
| `g_data_capable` | standalone symbol이 아닌 현재 mapping/role state |

#### 3.2.2 011/009 stable-pair check

```c
static int data_read_stable_pair(struct ttsched_snapshot* tt_snapshot,
                                 uint32_t* data_slot, uint64_t* data_generation,
                                 uint64_t* instance_id)
{
    /* 축약 pseudocode; exact attach/role/retry 분류는 구현 source가 소유한다. */
    if (!g_shm || !ttsched_shm_read(g_shm, g_name, tt_snapshot))
        return data_fail(ESTALE);

    const volatile struct timpani_data_header* h = &g_data_shm->header;
    if (timpani_data_ld32(&h->magic) != TIMPANI_DATA_MAGIC)
        return data_fail(!g_data_instance_bound &&
                                  g_data_attached_before_publish
                              ? EAGAIN
                              : ESTALE);
    if (load_acquire(&h->abi_version) != TIMPANI_DATA_ABI_VERSION)
        return data_fail(ENOTSUP);
    if (timpani_data_ld32(&h->abi_size) != sizeof(*g_data_shm))
        return data_fail(EINVAL);
    if ((timpani_data_ld32(&h->publication_guard) &
         TIMPANI_DATA_PUB_WRITER_PENDING) != 0U)
        return data_fail(EAGAIN);

    uint64_t data_gen = timpani_data_ld64(&h->publication_generation);
    uint64_t inst = timpani_data_ld64(&h->instance_id);
    if (data_gen == 0ULL || inst == 0ULL || (data_gen & 1ULL) != 0ULL ||
        timpani_data_ld64(&h->schedule_generation) != tt_snapshot->generation ||
        (g_data_instance_id != 0ULL && inst != g_data_instance_id) ||
        (g_data_publication_generation != 0ULL &&
         data_gen != g_data_publication_generation))
        return data_fail((data_gen & 1ULL) != 0ULL ? EAGAIN : ESTALE);

    /* return 전에 opening magic/generation/TT snapshot을 반복 확인한다. */
    *data_slot = (uint32_t)tt_snapshot->idx;
    *data_generation = data_gen;
    *instance_id = inst;
    return 0;
}
```

pair check는 RT VFS 없이 code 순서를 따른다. invalid/retired `magic`은 unbound
prepublication이면 `EAGAIN`, bound retired instance면 `ESTALE`; 이어서 ABI version/size,
admission `WRITER_PENDING`, nonzero publication marker/instance, schedule/binding,
closing 011/009 tuple을 확인한다. odd marker와 guard admission 전 writer-pending은
`EAGAIN`, job wake가 아니다. final magic/generation/TT compare는 snapshot 사용 전에
replacement를 거절하며 mutation 전 rejection은 SHM/cursor/output을 바꾸지 않는다.

**008 conflict observation point:** `[owner pseudocode] data_guard_enter_named()`는
stable-pair admission 전, writer-guard entry 직전, guard active 후 첫 caller mutation
전에 `timpani_event_probe_has_binding()`을 각각 호출한다. binding이 관찰되면
`EEXIST`이며 guard 획득 뒤 오류에서는 먼저 guard를 exit한다. unnamed/read-only
admission은 cached `timpani_event_probe_active()` 결과를 사용하고, `wait_data*`는
pair loop recheck마다 반복한다. 이 check는 모두 retained 008 mapping만 읽는다.

#### Held-Guard Pair Liveness

새 admission과 closing validation은 다른 계약을 사용한다. `data_guard_enter*()`가
publication guard를 획득하기 전 full stable-pair read는 `WRITER_PENDING -> EAGAIN`으로
새 writer admission을 거절한다. active count 획득 뒤에는 opening tuple의 held-guard check를
사용하며 `WRITER_PENDING` 자체는 거절하지 않는다. drain은 신규 admission만 막고,
이미 active guard slot을 보유한 writer를 퇴출하지 않는다.

```c
static int data_pair_alive_held_guard(uint64_t expected_data_gen,
                                      uint64_t expected_instance,
                                      uint32_t expected_tt_gen,
                                      uint32_t expected_slot)
{
    const volatile struct timpani_data_header* h = &g_data_shm->header;
    struct ttsched_snapshot snap;

    if (timpani_data_ld32(&h->magic) != TIMPANI_DATA_MAGIC ||
        load_acquire(&h->abi_version) != TIMPANI_DATA_ABI_VERSION ||
        load_acquire(&h->abi_size) != sizeof(struct timpani_data_shm) ||
        timpani_data_ld64(&h->publication_generation) != expected_data_gen ||
        timpani_data_ld64(&h->instance_id) != expected_instance ||
        timpani_data_ld64(&h->schedule_generation) != expected_tt_gen ||
        !g_shm || !ttsched_shm_read(g_shm, g_name, &snap) || !snap.valid ||
        snap.generation != expected_tt_gen ||
        snap.idx != (int32_t)expected_slot ||
        !ttsched_shm_read_validate(g_shm, expected_tt_gen))
        return data_fail(ESTALE);

    /* WRITER_PENDING은 admission state이며 held guard에서 무시한다. */
    return 0;
}
```

named admission은 같은 held-guard check에 exact Task-name/slot 재검증을 더한다.
`data_guard_enter*()`도 `publication_guard` 획득 직후 첫 mutation 전에 이 check를
수행한다. admitted 뒤 live opening tuple은 실제 invalidate/replacement 전까지 `0`을
반환한다. held commit에는 post-CAS `EAGAIN` transition이 없다. live pair state는 완료하고
actual invalidation은 `ESTALE`을 반환한다.

#### 3.2.3 Source release와 destructive claim

opening Source word가 유일한 release transition을 결정하며 이후 predecessor/token
검사가 이 release errno를 재해석하지 않는다.

| opening word | 요청 token `k` | 결과 |
|:---|:---|:---|
| `HAS_TOKEN=0`, `FREE` | `0` | `FREE -> PUBLISHED(0)` CAS |
| `HAS_TOKEN=0`, `FREE` | `!= 0` | `ESTALE` |
| `HAS_TOKEN=1`, `FREE`, token `p` | `(uint32_t)(p + 1U)` | CAS 허용 |
| `HAS_TOKEN=1`, `FREE`, token `p` | `p` | `EALREADY` |
| `HAS_TOKEN=1`, `FREE`, token `p` | 그 외 | `ESTALE` |
| `HAS_TOKEN=1`, `PUBLISHED/CLAIMED`, token `p` | `p` | `EALREADY` |
| `HAS_TOKEN=1`, `PUBLISHED/CLAIMED`, token `p` | `!= p` | `EAGAIN` |

모든 비교는 uint32 arithmetic이며 `p=UINT32_MAX`의 successor는 `0`이다.
첫 `data_preflight_named_target()` 결과는 provisional이다. `data_guard_enter_named()`은
guard 획득과 opening-pair 재검증 뒤 target preflight를 반복한다. 이 구간에 활성화된
target은 CAS/wake 없이 `ENOTSUP`; 이미 authorized된 binding은 기존 token-state errno를 유지한다.

```c
int ttsched_release_source(const char* task_name, uint32_t k)
{
    struct ttsched_snapshot opening;
    struct data_target_binding provisional = {0};
    uint64_t data_gen, inst;
    uint32_t idx;

    if (data_guard_enter_named(task_name, &opening, &idx, &data_gen, &inst,
                               &provisional) < 0)
        return -1;
    if (pipeline[idx].execution_model != TIMPANI_DATA_EXEC_CBS) {
        data_guard_exit(g_data_shm); errno = EINVAL; return -1;
    }

    uint64_t old = load_acquire(&pipeline[idx].ready_state);
    for (;;) {
        const uint32_t old_token = timpani_data_ready_sequence(old);
        const uint32_t old_state = timpani_data_source_state(old);
        const int activated = timpani_data_source_has_token(old);

        if (!activated && k != 0U) {
            data_guard_exit(g_data_shm); errno = ESTALE; return -1;
        }
        if (activated && old_state != TIMPANI_DATA_SOURCE_STATE_FREE) {
            data_guard_exit(g_data_shm);
            errno = old_token == k ? EALREADY : EAGAIN; return -1;
        }
        if (activated && k == old_token) {
            data_guard_exit(g_data_shm); errno = EALREADY; return -1;
        }
        if (activated && k != (uint32_t)(old_token + 1U)) {
            data_guard_exit(g_data_shm); errno = ESTALE; return -1;
        }

        uint64_t next = timpani_data_source_word(
            k, TIMPANI_DATA_SOURCE_STATE_PUBLISHED);
        if (!cas_acq_rel(&pipeline[idx].ready_state, &old, next)) continue;

        if (data_pair_alive_held_guard_named(task_name, data_gen, inst,
                                             opening.generation, idx) < 0) {
            data_guard_exit(g_data_shm); return -1;
        }
        data_commit_named_target(&provisional);
        data_guard_exit(g_data_shm);
        return 0;
    }
}

int ttsched_current_job_token(uint32_t* token)
{
    struct ttsched_snapshot snap;
    uint64_t data_gen, inst;
    uint32_t idx;

    if (g_data_writable == 0) return set_errno(EACCES);
    if (data_guard_enter(&snap, &idx, &data_gen, &inst) < 0) return -1;
    uint64_t old = load_acquire(&pipeline[idx].ready_state);
    if (timpani_data_source_state(old) !=
            TIMPANI_DATA_SOURCE_STATE_PUBLISHED) { /* repeated/not published */
        data_guard_exit(g_data_shm); errno = EAGAIN; return -1;
    }
    uint64_t claimed = timpani_data_source_word(
        timpani_data_ready_sequence(old), TIMPANI_DATA_SOURCE_STATE_CLAIMED);
    if (!cas_acq_rel(&pipeline[idx].ready_state, &old, claimed)) {
        data_guard_exit(g_data_shm); errno = EAGAIN; return -1;
    }
    if (data_pair_alive_held_guard(data_gen, inst, snap.generation, idx) < 0) {
        data_guard_exit(g_data_shm); return -1;
    }
    *token = timpani_data_ready_sequence(claimed);
    data_guard_exit(g_data_shm);
    return 0;
}
```

008 Event `(gen,seq)`와 009 `k` 사이에는 변환이 없다. L1 Source는 Timer Master가,
L2 Source는 transport adapter가 실제 activation 시점에만 token을 stamp한다.

#### 3.2.4 `signal_ready(k)`과 fan-out CAS

1. pair guard를 얻고 Source `CLAIMED(k)` 또는 Successor가 이전 `wait_data()`에서
   실제 소비한 token인지 확인한다.
2. 모든 outgoing edge의 destination index, required bit, trigger, execution model,
   destination sequence/duplicate state를 첫 CAS 전에 preflight한다. L1 destination은
   `timpani_data_counter_ahead(ready_sequence, dispatch_counter)`가 참이면 이미 pending item이 하나
   이상 있다는 뜻이므로 `EOVERFLOW`로 reject한다. 이 `pending >= 1` 조건은 L1 전용이며
   consumer `wait_data()`의 `gap > 1` backlog 조건과 다르다. `EOVERFLOW`에서 caller은
   token `k`를 유지한다. destination이 pending item을 소비한 뒤 동일 token으로
   `signal_ready()`를 다시 호출할 수 있고, 그 재시도가 성공할 때까지 chain job은
   미완료로 남으며 token을 버리거나 성공으로 처리해서는 안 된다.
3. 같은 token의 predecessor bit를 CAS로 설정한다. duplicate는 `EALREADY`, stale/
   future token은 `ESTALE`, 미소비 caller는 `EAGAIN`이다.
4. 모든 bit가 모이면 ready sequence 증가 + mask reset을 한 64-bit CAS로 commit한다.
5. Source는 성공 fan-out 완료 후 `CLAIMED(k) -> FREE(k)`로 전이한다.
6. L2 destination은 `ALL` commit 후 009 dispatch counter 증가와 009 futex wake를
   수행한다. L1 destination은 wake하지 않고 다음 011 TT slot의 adapter가 pending을 본다.

preflight failure는 mutation `0`을 보장한다. process crash가 edge CAS 중 발생한
partial fan-out은 Phase 0 atomic transaction이 아니며 recovery로 자동 성공하지 않는다.

#### 3.2.5 `ttsched_wait_data()`

```c
int ttsched_wait_data(uint32_t* token)
{
    uint32_t cur;
    for (;;) {
        uint32_t slot;
        uint64_t data_gen, inst;
        struct ttsched_snapshot tt_snapshot;
        if (data_read_stable_pair(&tt_snapshot, &slot, &data_gen, &inst) < 0)
            return -1;

        cur = load_acquire(
            &g_data_shm->pipeline[g_data_idx].dispatch_counter);
        if (timpani_data_counter_ahead(cur, g_data_dispatch_cursor)) {
            if (data_pair_alive(data_gen, inst, tt_snapshot.generation) < 0)
                return -1;

            uint32_t gap = (uint32_t)(cur - g_data_dispatch_cursor);
            if (gap > 1U) { errno = EOVERFLOW; return -1; }

            uint32_t k = g_data_dispatch_cursor;
            if (execution_model == TIMPANI_DATA_EXEC_TT)
                if (data_read_exact_release(g_data_idx, k, NULL) < 0)
                    return -1;

            if (data_pair_alive(data_gen, inst, tt_snapshot.generation) < 0)
                return -1;
            *token = k;
            g_data_dispatch_cursor = k + 1U;
            g_data_has_consumed_token = 1;
            g_data_consumed_token = k;
            return 0;
        }
        futex_wait_009(&g_data_shm->pipeline[g_data_idx].dispatch_counter, cur);
    }
}
```

wait는 009 counter만 사용하고 011 `tasks[].counter`를 해석하지 않는다. L1 deadline은
011 mapping의 `releases[idx]`에서 pair validation 이후 읽는다. futex helper는 실제로
관측한 `dispatch_counter` 값을 expected value로 대기한다. compare 시점 변경이나
`EAGAIN`은 job wake가 아니며 011/009 pair와 counter를 다시 읽는다. `EINTR`, spurious
wake, counter 불변 control wake도 pair/counter 검사를 반복한다. counter advance 관찰 직후
같은 `(011 generation, 009 publication generation, instance, task slot)` pair를 backlog
`EOVERFLOW` 또는 L1 release 검사보다 먼저 재검증하고, TLS cursor/output 변경 직전에 같은
pair를 다시 확인한다. retirement control kick도 counter를 advance할 수 있지만 job token이
아니므로 immediate revalidation은 overflow/release 결과보다 앞서 `ESTALE`을 반환한다.
active generation late attach는 `ENOTSUP`, 살아 있는 pair의 backlog overflow는 `EOVERFLOW`,
object skew는 `ENOTSUP/EINVAL`, pair mismatch는 `ESTALE`이다.

#### 3.2.6 commit guard와 publication

- `data_guard_enter*()`는 full admission validation 후 009 `publication_guard`만 획득한다.
  `WRITER_PENDING -> EAGAIN`은 admission 전 새로운 active-count 진입 차단에 적용한다.
- 획득 직후 첫 mutation 전 `data_guard_enter*()`는 opening tuple의 held-guard liveness
  check를 수행한다. live tuple에서는 `WRITER_PENDING`이 나중에 보이더라도 admitted
  writer를 eject하지 않으며 actual invalidation만 `ESTALE`이다.
- Source release/claim closing, fan-out commit, Timer Master의 L1 009 dispatch는 held
  guard 안에서 held-guard liveness contract를 사용한다. 이미 admitted commit을 full
  admission read로 다시 검사해 post-CAS `EAGAIN`을 만들지 않는다.
- wait는 guard에 진입하지 않는 read-only seqlock다.
- publication은 failure-capable 009 prepare/validate → DDR-011 handover →
  prevalidated non-failing Pipeline role/magic/even-marker finalization 순서다.
  handover 전 reject는 `TableApplied(success=false)`, handover 시작 후 failure는 011
  no-ACK/trial-failed/disconnect다. retire는 009 invalidate → counter kick/wake →
  unlink이며 final marker가 activation barrier다.
- 011 `tasks[].counter` kick은 009 owner가 수행하지 않는다.

---

## 4. L-DD-P0-03 — `Timpani-N` 사전 확인, 안정 게시 및 타이머 규율

### 4.1 비RT 노드 로컬 적합성 확인 (`main.cpp`)

테이블 적용 전에 비RT 경로에서 **(a) O→N 와이어 입력 검증**과 **(b) SHM 게시 직전 N 내부 빌더 불변량 자가 검증(§4.2 step 3)**을 수행한다. 실패 시 활성 상태를 바꾸지 않고 거절한다.
- **(a) O→N 와이어 입력(`HierarchicalScheduleTable`·`PipelineTaskConfig`) 검증:**
  - `--runtime-table-update-phase0`가 설정되지 않은 경우 `pipeline_tasks` 포함 table을 거절한다. default path는 기존 ordinary-CBS 008 behavior를 유지하고 009 metadata를 해석하지 않는다.
  - node에 Pipeline이 이미 active면 recovery STOP에서 온 candidate를 포함해 ordinary Task만 바꾸는 full table도 state 변경 전에 모두 거절한다.
  - `LayerConfig`의 `model == ExecutionModel.DATA_FLOW (2)` 수신 시 Phase 0 미지원으로 즉시 `EINVAL` 거절
  - `pipeline_tasks`가 있는 table에서 필수 `hyperperiod_us > 0`, 중복 `PipelineTaskConfig` key, 선행/후행 상한, 자기 참조, 중복 선행, `trigger_mode == PIPELINE_TRIGGER_ALL` 확인. Pipeline 없는 CBS-only table은 008 `D-22`/OI-25를 유지
  - TT occurrence record를 `(workload_id_hash, task_id_hash)`로 묶는다. 논리 L1 Task는 `period < H`이면 같은 Task key와 동일 배정 CPU의 `TtSlot` record를 여러 개 가질 수 있으며 모든 occurrence의 Task identity·layer가 일치해야 한다. 논리 L2 Task는 단일 `CbsConfig`에 매핑한다.
  - direct `L1 → L1` edge의 선행·후행 repeat count가 다르면 candidate를 거절한다. Phase 0 matching occurrence `k`는 equal repeat count에서만 정의하며 unequal-period mapping은 Phase 1로 이관한다.
  - 각 논리 Task가 TT 또는 CBS 중 정확히 하나의 실행 model에만 속하도록 요구하고 양쪽 model에 동시에 나타나는 key를 거절
  - TT entry의 CPU/slot/timing, CBS entry의 CPU/budget/period/deadline 표현 범위
  - Source/Successor 역할과 실행 계층은 서로 독립이며 클래스가 강제로 바뀌지 않았는지 확인
- **(b) N 내부 빌더 불변량 자가 검증 (§4.2 step 3):** `predecessor_keys`로부터 결정적으로 빌드한 `required_mask`·`out_edges`에 대해 `required_mask` 상위 16비트 0, `dst != src`, incoming-bit OR-union == `required_mask`, `incoming_edges == popcount(required_mask)` bijection을 게시 전 확인한다(단위 시험에서는 빌더 출력에 fault injection으로 검증).
- *(N은 DAG 또는 TT/CBS 스케줄 가능성을 재계산하지 않는다.)*

### 4.2 비RT 009 graph 등록과 011 TT/CBS 결속

1. SHM 게시자는 TT/CBS entry의 `(workload_id_hash, task_id_hash)` 쌍을 정규 key로 사용해 공통 `pipeline[]` 인덱스를 만들고 해당 해시 쌍을 `pipeline[i].{workload_id_hash, task_id_hash}`에 기록한다. L2를 포함한 모든 Pipeline member는 011 `tasks[i].name` entry 하나를 받고 009에서 같은 index를 사용한다. `n_pipeline_tasks`는 `최고 member index + 1`이어야 하며 member 수나 연속 prefix 길이가 아니라 reader가 검사할 slot의 upper bound다. slot `i`는 `i < n_pipeline_tasks`이고 `(workload_id_hash, task_id_hash)`가 `(0, 0)`이 아닐 때만 Pipeline member다. `(0, 0)`은 ordinary/nonmember sentinel이므로 ordinary TT와 Pipeline member는 인덱스 공간에서 섞일 수 있다. 두 hash 중 하나라도 0이 아니면 member로 취급한다. Phase 0 `libttsched`는 `prctl(PR_GET_NAME)`과 `tasks[i].name`(노드 내 유일 `1..15`바이트 ASCII)으로 슬롯을 조회하며, L2 011 entry는 identity 전용이고 counter/release field가 Data-Ready를 구동하지 않는다. ordinary TT entry와 모든 L1/L2 Pipeline member는 011 32-entry name capacity를 공유한다. 011 owner의 2026-12-29 decision은 ABI 불변의 identity-only 사용을 기록하지만 public PR record는 pending이다. B-1용 008 Pipeline member exclusion은 PR #114 comment `8172340490`에서 승인됐다. 이후 008 Event/Job 변경은 독립 진행될 수 있고 009/011이 결과 baseline을 평가·적응한다. owner pseudocode `write_tasks_and_pipeline_slots()`는 final even-generation publication 전에 `ttsched_shm_store_name()` 또는 동일 atomic owner helper로 `tasks[i].name`을 기록한다.
2. 신규 미게시 object에서 `shm_open(..., O_CREAT | O_EXCL | O_RDWR, ...)`, `ftruncate(fd, sizeof(struct timpani_data_shm))`, `mmap()` 순서로 exact-size mapping을 만든다. `magic=0`·odd publication generation에서 모든 `pipeline[]` slot을 먼저 0으로 초기화한 뒤 해당 011 index의 member identity와 metadata만 채운다. `n_pipeline_tasks` 미만 ordinary/nonmember slot은 `(0, 0)` identity와 zero Pipeline metadata를 유지해야 한다. `ready_state=0`, `dispatch_counter=0`도 설정한다. 새 게시 generation마다 모든 논리 Source의 `src_ordinal[task_shm_idx]`를 `0`으로 reset해 최초 release와 reset된 Successor `ready_sequence`의 domain이 같게 한다. release/deadline tuple은 011 `releases[]`에만 존재하며 009에 중복 release field를 만들지 않는다. Source의 `ready_state=0`은 `HAS_TOKEN=0, state=FREE` 상태이며, release authority가 64비트 CAS로 `timpani_data_source_word(k, TIMPANI_DATA_SOURCE_STATE_PUBLISHED)`를 기록할 때 token `k`가 유효해진다. Successor의 `ready_state=0`은 active `ready_sequence == 0`을 뜻한다. 게시자는 게시 전 `hyperperiod_us > 0`을 검증한 뒤 `data_header`에 신규 `instance_id`, `origin_epoch_ns`, `hyperperiod_us`를 진단·Phase 1 메타데이터로 기록하되 이 값들은 `job_token` 계산이나 RT fast-path 검증에 사용하지 않는다.
3. 게시 직전 **N 내부 빌더 불변량 자가 검증**으로 destination-indexed incoming-bit map과 슬롯 메타데이터(`n_tasks = n_pipeline_tasks`, `dst == src` 자기 참조, nonmember slot, `trigger_mode`, `execution_model`, `required_mask` 상위 16비트 오염 여부)를 함께 생성·검증한다.
   - 공통 DAG metadata의 predecessor key를 순회해 Successor의 직속 선행마다 서로 다른 bit position `0..15`를 배정한다. 이 배정으로 `required_mask`를 만들고 각 선행에 대응하는 `out_edge`를 하나 생성한다.
   - 고정 배열 `incoming_masks[TIMPANI_DATA_MAX_TASKS]`와 `incoming_edges[TIMPANI_DATA_MAX_TASKS]`를 0으로 초기화한다. 전체 슬롯 순회에서 `trigger_mode == TIMPANI_DATA_TRIG_ALL`, `execution_model ∈ {TIMPANI_DATA_EXEC_TT, TIMPANI_DATA_EXEC_CBS}`, `(required_mask & ~TIMPANI_DATA_READY_MASK) == 0U`를 확인하고, 전체 outgoing-edge 순회에서 `dst_slot_idx < n_tasks`, `dst_slot_idx != src`(자기 참조 금지), `bit_idx < 16`, destination `required_mask` 소속, Source/destination 간 중복 간선 부재를 확인한다. `incoming_masks[dst]`에 이미 같은 bit가 있으면 중복 incoming-bit assignment로 거절하고, 없으면 bit를 설정하고 `incoming_edges[dst]`를 증가시킨다.
   - 모든 활성 Source 순회 후 각 활성 Pipeline slot에 대해 `incoming_masks[i] == required_mask[i]`와 `incoming_edges[i] == popcount(required_mask[i])`를 요구한다. 따라서 `ALL`의 모든 required bit에는 정확히 하나의 incoming edge가 존재하며 edge 없는 required bit는 없다. bit alias, 여분 required bit, required-mask 밖 edge bit, 상위 16비트 오염은 게시 전에 거절한다. `required_mask == 0`인 Task는 `incoming_edges == 0`이어야 한다.

   ```c
   static inline bool pipeline_slot_is_member(const struct timpani_data_slot* slot)
   {
       return slot->workload_id_hash != 0ULL || slot->task_id_hash != 0ULL;
   }

   uint32_t incoming_masks[TIMPANI_DATA_MAX_TASKS] = {};
   uint16_t incoming_edges[TIMPANI_DATA_MAX_TASKS] = {};

   if (n_tasks == 0U || n_tasks > TIMPANI_DATA_MAX_TASKS)
       return EINVAL;
   for (uint16_t i = 0; i < n_tasks; i++) {
       if (!pipeline_slot_is_member(&pipeline[i])) {
           if (pipeline[i].trigger_mode != 0U ||
               pipeline[i].execution_model != 0U ||
               pipeline[i].required_mask != 0U ||
               pipeline[i].num_out_edges != 0U)
               return EINVAL;
           continue;
       }
       if (pipeline[i].trigger_mode != TIMPANI_DATA_TRIG_ALL)
           return EINVAL;
       if (pipeline[i].execution_model != TIMPANI_DATA_EXEC_TT &&
           pipeline[i].execution_model != TIMPANI_DATA_EXEC_CBS)
           return EINVAL;
       if ((pipeline[i].required_mask & ~TIMPANI_DATA_READY_MASK) != 0U)
           return EINVAL;
   }
   for (uint16_t src = 0; src < n_tasks; src++) {
       if (!pipeline_slot_is_member(&pipeline[src]))
           continue;
       uint16_t n_edges = pipeline[src].num_out_edges;
       if (n_edges > TIMPANI_DATA_MAX_OUT_EDGES)
           return EINVAL;
       for (uint16_t edge = 0; edge < n_edges; edge++) {
           uint16_t dst = pipeline[src].out_edges[edge].dst_slot_idx;
           uint16_t bit_idx = pipeline[src].out_edges[edge].bit_idx;

           if (dst >= n_tasks || dst == src || bit_idx >= 16 ||
               !pipeline_slot_is_member(&pipeline[dst]))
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
       if (!pipeline_slot_is_member(&pipeline[dst]))
           continue;
       uint32_t required = pipeline[dst].required_mask;
       if ((required & ~TIMPANI_DATA_READY_MASK) != 0U ||
           incoming_masks[dst] != required ||
           incoming_edges[dst] != __builtin_popcount(required))
           return EINVAL;
   }
   ```

   이 전체 테이블 검사는 N 게시 사전조건이다. RT `signal_ready()`의 Source-local plan만으로는 global bijection을 증명할 수 없으므로 게시 generation 수명 동안 검증된 불변 metadata를 사용한다. publisher와 client는 동일한 `(0, 0)` nonmember 규칙을 적용하며, 낮은 index의 ordinary TT slot 때문에 Pipeline index를 이동하거나 compact해서는 안 된다.
4. **선정 B-1 registration path(2026-12-29 승인):** default path를 바꾸지 않고 `--runtime-table-update-phase0`를 확장한다. 최초 table의 모든 CBS key가 009 Pipeline member인 경우만 수용하고, option 없는 Pipeline candidate와 option 안의 ordinary CBS는 거절한다. N은 TT/`TimerMaster`, Pipeline CBS/`CbsConfig`/`CbsState`에 등록하고 Pipeline CBS만 008 bind를 생략한다. Pipeline active 후에는 ordinary-only/recovery-STOP snapshot을 포함한 node full table을 모두 Timpani-O가 거절한다. 모든 handover가 011 generation을 진행하지만 Phase 0에는 009 live rebind가 없기 때문이다.
5. **독립 object publication 순서와 generation binding**:
   최초 Phase 0 activation은 pre-handover/handover/finalization 순서를 따른다.

   1. O→N table/DAG metadata, 011 TT entry, Pipeline CBS entry, 009 slot을 사전 검증하고 011 state를 바꾸기 전에 failure는 reason과 함께 거절한다.
   2. 비활성 009 candidate를 `O_CREAT|O_EXCL`로 만들고 `magic=0`·odd generation에서 header/slot을 채운 뒤, 011이 아직 불변인 동안 failure 가능한 owner validation을 모두 끝낸다.
   3. 011 candidate 표현과 예정/승인 stable `schedule_generation` binding을 검증하고 role enable을 non-failing finalization으로 준비한다. client-visible marker는 쓰지 않는다.
   4. 기존 DDR-011 `phase0_attempt`/`phase0_handover`로 011 schedule을 승인 boundary에서 게시한다. 011 state 변경 전 reject는 `TableApplied(success=false)`이고 O/N accepted state는 불변이다.
   5. 011 handover 시작 후에는 011 LLD의 no-ACK/trial-failed/disconnect rule을 따른다. rollback-safe rejection으로 `TableApplied(false)`를 다시 보내지 않는다.
   6. `phase0_attempt`가 stable 011 generation과 old-bank cleanup을 포함한 applied result에 도달하고 applied generation이 candidate `schedule_generation`과 같은지 확인한 뒤에만 prevalidated non-failing role/magic/even-marker store를 수행한다. 단순 `apply()` 반환 뒤 marker를 쓰지 않으며 marker 확인 후 `TableApplied(success=true)`를 보낸다.

   **선정 M-8 log-result 계약(2026-12-29):** 기존 `TableApplied` field를 사용하며 새 panel/protobuf/polling path는 없다. pre-handover rejection의 `error`에는 사람이 읽을 log format `Pipeline inactive; errno=<decimal>; retryable=<true/false>; instance_id=<0x16-lower-hex-or-unallocated>; reason=<text>`를 쓸 수 있으나 parsed wire convention은 아니다. Phase 0 automatic retry는 없고 O accepted model을 보존한다. 이전 Pipeline pair는 restore하지 않으며 Pipeline member의 011-only 실행은 `0`회다. ordinary `kNone` TT는 독립 011 path를 유지한다.

6. **009 publication guard와 초기화**:
   009 object에는 `data_header.publication_guard`만 존재한다. writer commit과 009
   publication을 직렬화하며 normal drain `5 ms`/H quarter, shutdown `50 ms` 상한을
   유지한다. candidate 초기화는 population·owner validation 동안 `magic=0`과 odd
   generation을 유지한다. `magic=DATA`는 odd generation에서 설정하고 final even generation
   RELEASE store를 client activation barrier로 사용한다. `schedule_generation`은 011
   stable generation과 같아야 한다.

   011 `tasks[]`, `releases[]`, `task counter`, 011 `magic/generation/version`에는
   009 owner가 쓰지 않는다. 011 wake/release deadline은 existing Timer Master가
   existing 011 seqlock protocol로 게시하고, 009 L1 adapter는 pair validation 후 009
   `pipeline[idx].dispatch_counter`만 허용 slot에서 증가시킨다.

7. **009 object retirement/restart**:
   Timpani-N은 009 Pipeline role을 먼저 disable하고, 009 `WRITER_PENDING`을 설정해
   active commit을 제한된 시간 drain한다. timeout이면 Safe Abandonment로 009
   `magic=0`, odd/retired publication generation을 기록하고 모든 009
   `dispatch_counter`에 wake-only kick을 수행한 뒤 `/timpani_data` name만 unlink한다.
   011 `tasks[i].counter`는 이 절차에서 읽거나 증가시키지 않는다. 새 009 object는
   `O_CREAT|O_EXCL`과 새 `instance_id`로 생성한다.

8. **구 object waiter와 non-RT remap**:
   구 mapping waiter는 009 magic/instance/publication generation 불일치와 011
   schedule generation mismatch를 FUTEX_WAIT 후 루프 첫 단계에서 확인해 `ESTALE`한다.
   011 generation이 바뀌었지만 009 object가 아직 old binding이면 009 API는 실행 `0`회다.
   비RT control path가 `ttsched_init()` 또는 009-specific reattach를 호출하면
   009 mapping만 교체하고 011 mapping은 유효하면 보존한다.

Phase 0에서는 011 table과 009 object의 bind된 snapshot이 활성화되는 단일 시점과
generation pair만 인정한다. daemon crash, process crash partial fan-out,
owner-pending 회수, multi-instance rolling update는 Phase 1/2 scope의 별도 상태
기계로 유지한다.

### 4.3 RT TT/CBS 실행 어댑터

Timer Master와 application adapter는 두 object pointer를 역할별로 사용한다.

- `tt_shm`: 011 `/timpani_ttsched`; 기존 Task slot, release/deadline, TT generation.
- `data_shm`: 009 `/timpani_data`; Pipeline ready/token/dispatch state, 009
  publication generation, 011 schedule binding.

#### 4.3.1 Pair validation과 guard

RT admission의 첫 단계는 `data_read_stable_pair()`(external Source는 named-target
variant)다. 011은 `TIMP`/version 2/nonzero even generation, 009는 DATA
magic/ABI/instance/final even `publication_generation` marker를 확인하고
`data_header.schedule_generation == tt generation`이어야 한다. final marker는
Pipeline role enable 후에만 게시되므로 011/009 content가
일치해도 barrier 전에는 활성화되지 않는다. 하나라도 mismatch이면 dispatch/wake/signal
`0`회이며 failure phase에 따라 `ESTALE`, `ENOTSUP`, `EAGAIN`으로 실패한다.
**[owner pseudocode]** `tm_pipeline_commit_enter()`는 009 guard 획득을
`timpani_data_commit_enter()`에 위임한다. guard 진입 전에는 full stable-pair read로
검증하고, 획득 후에는 opening tuple의 held-guard liveness check
(`data_pair_alive_held_guard()`, exact Task name이 tuple에 포함된 경로는 `_named`)으로만
재검증한다. 획득 후 full admission read(`data_pair_alive()`)는 `WRITER_PENDING`을
읽어 이미 admitted된 commit을 post-acquisition `EAGAIN`으로 바꾸고 admitted writer를
eject하므로 금지한다. 어느 경로도 011 state를 변경하지 않는다.

#### 4.3.2 L1 Source

- `kNone`: 기존 `Phase0RtPort::fire()`를 그대로 수행한다.
- `kSource`: pair guard를 얻은 뒤 009 `pipeline[slot].ready_state`에서만
  `FREE -> PUBLISHED(k)` CAS를 수행한다. CAS 성공 후 source ordinal을 증가하고 기존
  011 `update_current_slot()` → `ttsched_shm_publish_release(tt_shm, idx, deadline)` →
  `FUTEX_WAKE(&tt_shm->tasks[idx].counter)`를 호출한다. 009 object가 011 release
  record를 복제하지 않는다.
- 009 CAS/validation 실패 시 011 TT wake는 수행하지 않는다. guard 획득 실패 시
  `timpani_data_commit_exit()`도 호출하지 않는다.

#### 4.3.3 L1 Successor

1. Timer Master가 011 scheduled slot 시각에 pair guard를 얻는다.
2. `timpani_data_counter_ahead(ready_sequence, dispatch_counter)`로 009
   pending을 확인한다. 이 wrap-aware helper가 단순 `>` 비교를 대체한다.
3. pending이 false이면 009/011 wake 없이 guard를 release한다. `fire()`는 release를
   skip하는 slot을 포함해 매 scheduled slot에서 `next_tt_start`를 갱신한다. 과거에
   남아지면 BPF가 다음 slot까지 그 CPU의 CBS Task에 1 µs slice를 준다.
4. true이면 기존 `update_current_slot()`과 011
   `ttsched_shm_publish_release(tt_shm, idx, deadline)`를 먼저 commit하여 release
   deadline을 게시한다.
5. 009 `pipeline[idx].dispatch_counter`를 `next_dispatch`로 RELEASE-store하고 009
   futex만 wake한다. 이 두 단계 중 011 publish 실패·pair lost가 있으면 009 dispatch를
   increment하지 않는다.
6. Successor `ttsched_wait_data()`는 011/009 pair validation 후 011
   `releases[idx].counter == token + 1`과 deadline을 읽는다. 009는 자체 deadline 사본을
   갖지 않는다.

#### 4.3.4 L2 Source/Successor

L2 Source publisher는 기존 transport wake 직전에 `/timpani_data`에
`ttsched_release_source(task_name, k)`를 수행해 009 ready state만 stamp한다. 011
`timpani_ttsched` write나 008 `timpani_evt_post()`가 아니다. L2 Source app은
`ttsched_current_job_token()` → `ttsched_signal_ready(token)`을 호출한다. L2
Successor는 009 ready ALL commit 후 자신의 009 `dispatch_counter` futex를 wake하며,
BPF CBS gate가 기존 CPU/budget/Gap을 그대로 집행한다.

#### 4.3.5 Publication transition과 failure

- Pair enable/disable은 N 내부 Pipeline-role state가 제어하며 client-visible 증거는
  final valid/even marker다.
- 011 handover 전 준비 실패/state 미변경 reject는 Pipeline inactive와 선택적
  `TableApplied(success=false)`다. handover 시작 후는 011 no-ACK/trial-failed/disconnect,
  성공 후 role/magic/marker finalization은 prevalidated/non-failing이다.
- 011-only table update는 기존 handover protocol을 유지한다.
- Phase 0는 initial Pipeline-CBS candidate만 수용하고 이후 active/candidate live
  Pipeline reapplication은 거절한다.
- daemon stop/retire는 §4.2의 순서로 009 guard drain→009 invalidation/kick/unlink를
  수행하고, 011 object retirement은 011 owner가 기존 규칙으로 수행한다.
- 011 generation 변경 후 009 `schedule_generation` update가 아직 없으면 009 wait/signal/
  release는 모두 `ESTALE`한다. 반대로 009 object가 skew이면 ordinary non-Pipeline TT는
  영향받지 않고 Pipeline role만 실행되지 않는다.

### 4.4 `scx_timpani` 계층별 집행 (PR `#66` 및 병합된 008 PR `#87` 기준)

- TT Successor는 `dispatch_counter` futex wake 전에는 Runnable이 되지 않는다. `Phase0RtPort::fire()`가 `pending ready`를 확인해 `update_current_slot()`과 `FUTEX_WAKE`를 수행하면 커널이 기존 `timpani.bpf.c` `ops.enqueue()`(PR `#66` 2-bank lookup `acquire_current_bank()`/`release_bank_ref()`, `SCX_DSQ_LOCAL_ON | acpu` + `scx_bpf_kick_cpu(acpu, SCX_KICK_PREEMPT)`)로 집행한다.
- CBS Successor는 `ALL` commit wake로 Runnable이 되고 기존 `SCHED_TYPE_CBS` 경로에 enqueue된다. Phase 0에서 동일 L2 Task가 `008` Event 큐(`timpani_evt_wait()`)와 `009` `ttsched_wait_data()`를 혼용하는 것은 금지한다(상호 배타; `(event_seq, job_token)` 1:1 통합은 Phase 1).
- **008 후속 구현 병합 후 현재 CBS/fault 기준 (PR #75/#87 merged):**
  1. **TT와 009 Data-Ready fault:** TT는 기존 `FAULT_DMISS` 경로를 유지한다.
     008 PR #87의 `DeadlineMonitor`는 `/timpani_evt` Event Job만 감시하며 009
     `Data-Ready` chain, `DATA_TIMEOUT`, TT job을 감시하지 않는다. 따라서 009
     Phase 0는 별도 deadline/timeout fault를 생성하지 않고 기존 TT/CBS execution
     fault만 관찰한다. 공통 TT/EVT/DAG monitor와 chain deadline anchor는 #59에서
     Phase 1/2 설계로 결정한다.
  2. **CBS fault와 entry validation:** BPF는 기존 CBS throttle episode의
     `BUDGET_EXCEED` 보고를 유지하고 009 ready state로 L2 DMISS를 판정하지 않는다.
     `budget_us == 0 || period_us == 0` entry는 적용 시 거절하며 runtime budget
     exhaustion으로 throttling을 시험한다.
  3. **Replenisher/queue baseline:** PR #87은 PR #75 replenisher/L2 queue 기반과
     Event runtime을 결합하지만 #84 lone-CBS budget enforcement와 #88 intermittent
     TT wait/stall은 008 disposition 항목이며 #53은 parent feature/risk epic이다.
     009 target 문서는 TT/CBS isolation을 독립 검증한 것으로 주장하지 않고 008
     baseline disposition에 종속된다고 기록한다.
  4. **Carryover:** `CBS_ACT_TOL_US = 50 µs`와 `JOB_FLAG_CARRYOVER` 관측은 유지하되,
     이는 009 token/timing semantics가 아니라 기존 CBS release behavior다.
  5. **2-bank alignment:** 모든 L2 BPF callback은 PR #66 2-bank lookup에 정합해야
     하며 009 SHM state를 BPF map/DSQ에 복제하지 않는다.

---

## 5. L-DD-P0-04 — `Timpani-O` 후보 검증 및 결정적 위상 배치 (`schedinfo_service.{h,cpp}`, `global_scheduler.{h,cpp}`)

1. **확정 모델 보호·Task class 해석 (`schedinfo_service.{h,cpp}`, `phase0_runtime.cpp`)**:
   - `ConvertToClassifiedTasks()`에서 `grpc_task.has_temporal_class()`이면 그 명시값을 사용하고 미지정이면 `request->temporal_class()`를 상속해 `ct.mechanism`을 결정한다. resolved class가 `predecessors`나 Source/Successor 역할로 바뀌지 않는지 검증한다.
   - 선정 Phase 0 path는 `--runtime-table-update-phase0` 없이는 Pipeline table을 거절하고, 최초 candidate의 모든 CBS key가 009 member일 때만 수용한다. mode 안의 ordinary CBS는 거절하고 default 008 path는 유지한다. node에 Pipeline이 active면 ordinary-only 변경·CLEAR/removal·recovery STOP을 포함한 모든 full-table candidate를 state 변경 전에 거절한다. active Pipeline이 없는 node의 ordinary 011 update만 기존 behavior; live reapplication은 Phase 1 `REQ-DD-016`다.
   - `AddSchedInfo()`에서 `workload_tasks_[wid]` 갱신 전에 기존 엔트리가 존재하면 백업(`auto prev_it = workload_tasks_.find(wid);`)하고, `RegenerateAllSchedules()` 실패 시 백업이 있으면 복원(`workload_tasks_[wid] = std::move(prev_entry);`), 없으면 `erase(wid)`로 롤백해 기존 확정 모델을 손상 없이 유지한다.
2. **Task 참조 정규화 및 결정적 DAG 검증 (`ValidateAndSortDag`)**:
   - 내부 식별자는 `TaskNameKey = std::pair<std::string, std::string>` `(workload_id, task_id)`로 통일한다. `TaskReference.task_id`는 `TaskInfo.name`(field 1)과 1:1 정확 일치로 해석한다. `std::map`과 사전순 `std::set`만 사용한다(`std::unordered_map` 금지).
   - `TaskReference.workload_id`가 빈 문자열이면 현재 `SchedInfo.workload_id`로 채운다. Phase 0에서는 정규화 결과가 현재 workload와 다르면 `InfeasibleReason::InvalidDag`로 거절한다.
   - Task name(`task_id`)은 기존 SHM lookup 호환을 위해 노드 단위로 유일해야 하며 길이는 `1..15`바이트 ASCII다(`REQ-DD-001`, `ASM-DD-01`). 정규화 Task key 중복, 노드 내 `task_id` 중복/길이 위반, 자기 참조, 미존재 참조, **동일 Task의 `predecessors` 배열 내 중복 선행 선언(예: `[CAM, CAM]` — 암묵적 중복 제거 금지)**, `(fnv1a(workload_id), fnv1a(task_id))` hash 쌍 충돌을 모두 `InfeasibleReason::InvalidDag`로 거절한다.
   - 직속 선행 최대 `16`개와 정점별 후행 간선 최대 `8`개를 확인한다. 사전순 ready queue 기반 Kahn's Algorithm 종료 후 `out_topo_rank.size() != task_index.size()`이면 순환 의존성으로 거절한다.
3. **클래스 독립 테이블 생성 및 L1→L1·CBS-only 배치 보정 (`build_table`, `place_tt_slots`)**:
   - `PipelineTaskConfig`는 실행 계층 필드를 갖지 않고 `PipelineTaskKey(workload_id_hash, task_id_hash)`와 선행 key 목록만 갖는다. 각 Successor의 정규화 선행 key를 결정적으로 정렬하고 오름차순으로 서로 다른 bit position을 배정한다. 선행 수가 `n`이면 생성 `required_mask`는 정확히 `(1U << n) - 1U`이고 `n == 0`이면 `0`이다. TT/CBS entry는 resolved class에 따라 별도로 만들며 기존 `ExecutionModel.DATA_FLOW = 2`는 발행하지 않는다.
   - **CBS-only `hyperperiod_us > 0` 보장(Pipeline 테이블 한정):** 입력 테이블에 `pipeline_tasks`가 있고 `all_periods.empty()`이며 `!cbs_tasks.empty()`이면, `cbs_tasks`의 양수 `period_us`들로 `calculate_hyperperiod()`를 계산해 `global_hp`로 사용한다(모든 CBS `period_us == 0`이면 `InfeasibleReason::InvalidDag` 거절). TT 태스크가 1개라도 있으면 기존 동작 불변. `pipeline_tasks`가 없는 CBS-only 테이블은 DDR-008(`D-22`) 동작을 유지하며 `hyperperiod_us` 처리는 OI-25에서 open으로 남는다.
   - **L1 → L1 슬롯 오프셋 순서 보장 (`place_tt_slots()`):** 정렬 키를 `(topo_rank, deadline_us, workload_id, task_id)`로 적용한다(비-DAG 태스크는 모두 `topo_rank == 0`이므로 기존 DM 정렬 + 결정적 tie-break로 회귀 `0`). 배치 전에 direct `L1 → L1` edge의 선행·후행 `repeats = hyperperiod_us / period_us`가 다르면 거절한다. 그 check를 통과한 뒤 `place_tt_slots()`는 선행 태스크의 occurrence 완료 시각을 matching activation ordinal `k`별로 기록(`placed_end[pred][k]`, `k = 0..repeats-1`)한다. admitted L1 Task의 각 occurrence `k` 배치 시 `min_start(k) = std::max(frame_start(k), max_placed_l1_pred_end(k))`(`max_placed_l1_pred_end(k) = max_{pred in L1_preds} placed_end[pred][k]`)부터 `find_free_slot(min_start(k), task.wcet_us, frame_end(k))`를 탐색하고, 배치 완료 후 모든 `L1(pred) → L1(succ)` 간선 및 모든 매칭 occurrence `k`에 대해 `offset(succ, k) >= offset(pred, k) + duration(pred, k)`를 검증해 위반 시 `InfeasibleReason::TtSlotConflict`로 사전 거절한다.
   - L1 Task는 입력 timing으로 `TtSlot`을, L2 Task는 입력 timing으로 `CbsConfig`를 만든다. Source/Successor는 이 분기를 결정하지 않는다. 배정한 predecessor/destination 쌍마다 outgoing edge를 하나 생성하고, 후보를 반환하기 전 §4.2와 같은 incoming-mask exact equality 검사를 실행한다.
4. **Phase 0 배치와 이관**:
   - 같은 workload 안에서 명시/상속 class가 혼합된 Task를 지원하고 기존 TT placement(위 L1→L1 순서 보정 포함) 및 CBS admission/worst-fit을 각각 사용한다.
   - Phase 1은 cross-workload `TaskReference`(서로 다른 workload 간 `task_id` 충돌 해소 규칙 포함, `OI-DD-06`)와 혼합 DAG의 TT Window/CBS Gap·예산 지연, `E2E` 검증, Pipeline 갱신으로 확장한다. `E2E` 필드는 Phase 0 OI-DD-01 protobuf에 포함하지 않는다.

---

## 6. Protobuf 인터페이스 명세 (`OI-DD-01`)

> **승인 기록:** [SRS-009](SRS-009-data-driven-workload.md) §6. `OI-DD-01`은
> `min_inter_arrival_us = 11`, `optional TemporalClass
> temporal_class = 12` 명시 `0 = L1` / 부재 시 상속, `predecessors = 13`,
> `HierarchicalScheduleTable.pipeline_tasks = 6`, **`protoc >= 3.15`**)을 승인된
> 009 Phase 0 semantic으로 적용한다. `DDR-001`/`004`/`007` 및 `LLD-008` 반영은
> owner 승인 대기이며, 실제 shared `.proto` edit는 해당 `CON-DD-05` 승인 후
> implementation PR에서 반영한다.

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

공유 interface의 `TaskInfo` 필드 배정은 `11`/`12`/`13`으로 제안한다. field 11은
008의 `min_inter_arrival_us`, field 12는 008이 `temporal_class`용으로 예약한 위치,
field 13은 `predecessors`로 사용한다. `HierarchicalScheduleTable.pipeline_tasks = 6`은 checked-in field가 아니라 proposed
allocation이다. 009 Phase 0 의미는 `OI-DD-01`에서 승인했지만, 008/shared `.proto`
field allocation과 실제 schema 적용은 `CON-DD-05`의 별도 owner 승인이 필요하다.

`TaskReference.task_id`는 `TaskInfo.name`(field 1)과 1:1 정확 일치로
해석한다. `SchedInfo.temporal_class`는 기존 workload 기본값으로 유지한다.
O는 `TaskInfo.temporal_class`의 presence를 확인해야 하므로 단순 enum
대신 `proto3 optional`(`protoc >= 3.15`)을 사용한다. 승인된 009 presence rule은
008 P2 placeholder `0 = inherit`를 대체한다. 즉 명시적
`TEMPORAL_PERIODIC = 0`은 L1을 선택하고 필드가 없을 때만 상속한다. 승인된 009 의미를
008-owned `.proto`에 적용하는 일은 별도 `CON-DD-05` 승인의 대상이다.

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
| O DAG/배치 | 정규화 key, 위상 순서, TT/CBS 배치가 입력 순서와 무관하며 실행 class는 명시/상속값과 일치한다. `L1 → L1`은 `(topo_rank, deadline_us, workload_id, task_id)` + 매칭 occurrence `k`별 `min_start(k) = max(frame_start(k), max_placed_l1_pred_end(k))`로 모든 매칭 activation ordinal `k`에 대해 `offset(succ, k) >= offset(pred, k) + duration(pred, k)`를 보장(`H = 100 ms` 내 `10 ms` 주기 `A → B` `k = 0..9` 체인이 오거절 없이 배치되고 비-DAG 회귀 `0`)하고, Pipeline 테이블의 CBS-only 체인은 CBS 주기 LCM으로 `hyperperiod_us > 0`을 생성한다(`pipeline_tasks` 없는 CBS-only 테이블은 DDR-008 `D-22`를 따른다) |
| N 와이어 등록 | TT/CBS는 011에, Pipeline metadata는 009에 한 번 등록하고 같은 name index/candidate generation을 결속한다. TT/CBS 중복, DATA_FLOW, pair mismatch, option 없는 Pipeline table을 거절한다. Pipeline active 후에는 모든 후속 node full table을 거절하고 ordinary 011-only 회귀는 active Pipeline 없는 node에서 시험한다. |
| N 내부 빌더 bijection (fault-injection) | 게시 직전 N 내부 빌더 출력에 대해 선행 2개 Successor의 bit `0`, `1` 및 `required_mask=0b11` 정상 후보는 승인한다. 별도 fault-injection 단위 시험으로 `n_tasks` 범위, `dst == src`, 두 incoming edge가 모두 bit `0`, 세 번째 edge 없이 mask `0b111`, mask 밖 edge bit, 상위 16비트 오염(`0x10003`)을 주입해 거절 및 committed candidate/active SHM 불변을 확인한다 |
| SHM ABI 및 초기화 | 011 `void ttsched_init()`은 기존 1296 B exact layout/version 2와 784 B fallback contract를 유지한다. 009는 `/timpani_data`를 별도 exact `abi_size` mapping하며 009 TLS/error/map-size/unmap을 independent 관리한다. 009 missing/skew는 011 ordinary TT API에 영향 없이 `ENOTSUP/ESTALE/EINVAL`, 011 invalid는 TT/009 dispatch `0`. 011/009 object별 double-unmap, fd close, TLS reset, ACL leak을 `0`으로 확인한다. |
| Task 이름 정확 일치 | `task`와 `task2`라는 서로 다른 슬롯이 있을 때 `ttsched_shm_read(..., "task")`는 `task`만 선택하고 `task3` lookup은 prefix에 묶이지 않아 valid snapshot이 없다. stable snapshot은 `ttsched_shm_read()`로 다시 검증하며 name/slot replacement는 `ESTALE`, publication 진행 중에는 `EAGAIN`이다. 16바이트 안에 NUL이 없거나 빈 이름이거나 종료 NUL 뒤에 0이 아닌 바이트가 있는 슬롯은 malformed로 간주해 유효 expected name과 일치하지 않는다 |
| 무-VFS pair 교체/종료 감지 | 009 RT 경로의 `shm_open/fstat/close`는 `0`회다. 이미 bind된 instance의 invalid magic은 pending/ABI 해석 전 `ESTALE`, 최초 unbound prepublication은 `EAGAIN`인지 확인한다. dispatch counter advance 관찰 직후 immediate pair check 전과 immediate/final check 사이 retire/replace를 주입해 backlog/L1 release보다 앞서 pair/lifetime errno, cursor/output/job token mutation `0`을 확인한다. 011 `tasks[].counter`는 불변이다. |
| Pair-atomic publication failure (`BM-DD-P0-08`) | mixed table에서 handover 전 candidate create/populate/owner-validation failure만 inject하고 marker-hidden entry 전체를 호출한다. handover 시작 후에는 trial-failed/no-ACK/disconnect를 별도 관측하며 role/magic/marker store는 fault target이 아닌 applied postcondition이다. pre-handover는 false/unchanged/new-instance retry, post-start는 false rollback/same-trial retry 없음이다. ordinary `kNone` TT는 별도 관측하고 marker는 applied candidate generation 확인 후에만 게시한다. |
| 권한 및 읽기 전용 seqlock | outgoing edge를 가진 Source 또는 중간 Producer는 `/timpani_data` `O_RDWR`를 사용한다. Source는 token claim, 중간 Producer는 downstream bit commit을 할 수 있다. outgoing edge가 없는 terminal Sink만 `wait_data()`용 `O_RDONLY`를 사용하고 writer API에서는 `EACCES`를 받는다. 일반 TT는 `ttsched_wait_next_period()`를 유지한다. 중간 Successor가 reader capability로 wait 후 writer capability로 signal할 수 있고 008/011 permission은 없음을 manifest/test에서 확인한다. Sink `O_RDWR` `signal_ready()`는 identity/token 검증 후 no-op이다. |
| 공통 `job_token` 취득 | 008 Event `(gen,seq)`와 독립된 009 L1/L2 Source token stream을 011/009 pair validation 후에만 stamp·claim한다. 011 L1 release는 `ttsched_shm_publish_release(tt_shm, ...)`, 009 Source claim은 `/timpani_data` `ready_state` CAS만 변경한다. duplicate/regression/in-flight/late attach/wrap 시 동일 errno와 mutation `0`를 확인한다. |
| fan-out 사전검증 | 다중 edge Source에서 `n_tasks` 경계 오염 및 뒤쪽 edge 손상(`dst_idx`, `bit_idx`, `required_mask` 상위비트/소속, `trigger_mode`, `execution_model`, 중복 destination, `num_out_edges` overflow, L1 Successor `pending >= 1` → `EOVERFLOW`)시켜 `signal_ready`를 호출한다. 정확한 `errno`(`EINVAL`/`EOVERFLOW`/`ESTALE`/`EALREADY`)와 첫 CAS 전 전체 fan-out 변경 `0`건이어야 한다. 유효 fan-out은 모든 CAS 완료 후 첫 CBS wake 발생. 첫 CAS 이후 Source 종료 failpoint는 cooperative-only 전제 이탈/chain run 실패로 관측 기록(복구 Phase 2) |
| payload visibility/retention | *(시스템 `AC-DD-P0-01`과 분리된 PoC 애플리케이션 전제 진단 `BM-DD-P0-04`)* 최소 2-slot PoC로 publish-before-signal과 `wait_data(token)` 후 동일 payload 읽기·미덮어쓰기를 관측한다. payload 위치·ack·byte 무결성은 TIMPANI API 소유가 아닌 애플리케이션 계약이다 |
| 동시성 및 drain/Lost Wakeup | 64-bit 009 ready CAS lock-free, 009 `WRITER_PENDING` normal drain, commit+wake Lost Wakeup `0`, 011/009 pair validation과 ordered publication을 확인한다. 009 guard 실패 rollback은 drain waiter만 깨우고 011 state는 변경하지 않는다. 011 task counter retirement은 009 guard가 소유하지 않는다. min(5 ms,H/4) drain과 50 ms shutdown Safe Abandonment를 적용한다. |
| 주기 신원 및 FIFO 소비 | 활성 token `k`에서 A 부분 완료는 A bit만 기록하고 ready sequence·dispatch·wake 불변. 별도 케이스로 검증한다: 완료된 Source A의 반복 `signal_ready(k)`(`CLAIMED(k) -> FREE(k)` 이후)는 `ESTALE`, 중복 `release_source(k)` 및 호출자가 유효한 `CLAIMED` 또는 소비-토큰 Successor 상태를 보유한 활성 중복 predecessor bit는 `EALREADY`, `A → B → C`에서 중간 Successor B가 성공적인 `wait_data()` 전 `signal_ready(0)` 호출 시 `EAGAIN`·token `0`만 전달 후 job `1` 미수신 상태에서 `signal_ready(1)` 호출 시 `ESTALE`(C 변경 `0`, `UINT32_MAX -> 0` wrap 포함), `A(k+1)`/`B(k+1)`는 `ESTALE`, 거절 호출은 fan-out 불변. 미게시 `/timpani_data` object 부착(009 mapping state의 `g_data_attached_before_publish = 1`과 011 stable generation binding 확인)은 최초 pair publication 후 FIFO로 token `0`을 소비하고, 미활성 부착(`!(st & TIMPANI_DATA_SLOT_ACTIVATED) && cur == 0 && st == 0`)은 `(gen, inst, idx, cursor = 0, synced = 1)`을 즉시 바인딩해 첫 `wait_data()` 전 dispatch(`0 -> 1`)나 첫 L1 Source `ttsched_wait_next_period()` 전 release(`PUBLISHED(0)`, `tasks[].counter: 0 -> 1`)에서도 교착 없이 token `0`을 정상 소비한다. `UINT32_MAX -> 0` wrap 후(`dispatch_counter == 0`, `ready_sequence == 0`, `ready_mask == 0`, sticky bit 18 `TIMPANI_DATA_SLOT_ACTIVATED == 1`)를 포함한 활성 세대 late attach는 모든 Pipeline API에서 `publication_guard` 획득 전 `ENOTSUP`(guard 진입 `0`, replay `0`, 상태 불변)을 반환하며, `release_source()` 외부 어댑터의 첫 `data_preflight_named_target()`은 provisional snapshot이다. `data_guard_enter_named()`가 guard 획득과 opening-pair liveness 후 target preflight를 반복하므로 첫 read 뒤 concurrent activation은 CAS/mutation 전 `ENOTSUP`다. authorized binding은 token-state errno를 유지하며 slot별 `g_target_bindings[]`를 격리한다(미사용 Source A release 후 이미 활성인 Source B 호출은 `ENOTSUP`·변경 `0`, 동시 TOCTOU는 guard 내부 재검증이 차단, 첫 호출 실패 `job_token = 1`→`ESTALE` 시 비트 미마킹, `ttsched_init()`은 `reset_data_tls()`로 `g_data_late_attach`와 dispatch/consumption cursor를 포함한 009 mapping TLS를 리셋하며 별도 `g_last_task_counter` state는 없고 `g_job.deadline_ns`는 init이 아니라 wait entry에서 완료·클리어한다). `wait_data()` 경계값 `(cur=1, cursor=0) -> 0`, `(cur=2, cursor=0) -> EOVERFLOW`, `(cur=0, cursor=0xFFFFFFFF) -> 0xFFFFFFFF`, `(cur=1, cursor=0xFFFFFFFF) -> EOVERFLOW`(L1 Successor가 미보고 `g_job.deadline_ns != 0`으로 진입한 경우 포함: 진입 시 완료 보고 및 `0` 클리어 후 `EOVERFLOW`에서 cursor/출력/SHM 및 완료 보고 후 `g_job`(`0`) 불변)를 확인한다 |
| wake 계약 | 실행 wake는 009 stable pair의 dispatch-counter advance(L1은 011 TT release와 결합, L2는 009 ALL commit)만 인정한다. 009 retire는 009 dispatch counter kick→futex wake→unlink만 수행하고 old waiter는 generation/instance mismatch를 확인해 `ESTALE`한다. 011 `tasks[].counter`는 011 owner protocol 외 009가 변경하지 않는다. `0` stale execution/reset-before-wait 영구 수면, 011-only TT no-regression. |
| L1 gate | `Phase0RtPort::fire()`는 011 scheduled slot에서 011/009 pair guard를 확인한다. pending이면 기존 011 `ttsched_shm_publish_release(tt_shm, ...)`를 commit한 뒤 009 dispatch counter/futex만 증가한다. pending/guard/pair 실패 시 011 release·009 wake·`SLOT_NONE` overwrite를 생략한다. L1 `wait_data()`는 pair validation 후 011 `releases[idx]` deadline을 읽는다. 009 object는 deadline 사본을 갖지 않는다. |
| L2 gate | packed `ALL` CAS 뒤 즉시 `dispatch_counter+1`과 futex wake `1`; 실제 CPU 실행은 CBS budget/Gap에 따라 지연 가능. Phase 0 동일 L2 Task의 `008` `timpani_evt_wait()`와 `009` `ttsched_wait_data()` 혼용 금지 |
| CBS BPF 경계 | TT active 또는 runtime 예산 소진 시 CBS Task는 즉시 dispatch되지 않고 release가 유지된 뒤 promotion 후 집행된다. 병합된 008 PR #87 baseline, open known issues #84/#86/#88, positive budget/period, `SCX_OPS_ENQ_LAST`/replenisher(`TIMPANI_SCX_ENQ_LAST` 기본 OFF), carryover, TT/CBS isolation risk를 기록한다. 009 SHM은 BPF L2 DMISS monitor를 만들지 않는다. |
| 조합 | Source/Successor 역할을 섞어 TT→TT, TT→CBS, CBS→TT, CBS→CBS 각 최소 1회 통과 |

SRS-009 §5.1의 boundary matrix는 위 시험 행을 다음과 같이 역추적한다.

| BM | LLD 시험 접점 | 최소 관측 필드 |
|:---|:---|:---|
| **BM-DD-P0-01** | `공통 job_token 취득`, `wake 계약` | source release state, token, downstream ready sequence, `clock_gettime` call count |
| **BM-DD-P0-02** | `주기 신원 및 FIFO 소비`, `SHM ABI 및 초기화` | `dispatch_counter`, `g_data_attached_before_publish`, init cursor, first returned token, replay count |
| **BM-DD-P0-03** | `fan-out 사전검증`, `동시성 및 drain/Lost Wakeup` | failpoint, destination별 mask/sequence, wake count, partial-state/disposition |
| **BM-DD-P0-04** | `payload visibility/retention` | payload token/generation/pattern, producer reuse event, consumer completion |
| **BM-DD-P0-05** | `권한 및 읽기 전용 seqlock` | UID/GID/ACL, allowlist membership, API `errno` |
| **BM-DD-P0-06** | `무-VFS 교체/종료 감지`, `동시성 및 drain/Lost Wakeup`, `wake 계약` | bind/unbound attach state, marker/ABI/pending errno order, counter-advance failpoint, immediate/final revalidation result, cursor/output/job-token mutation, old/new instance |
| **BM-DD-P0-07** | `fan-out 사전검증`, `동시성 및 drain/Lost Wakeup` | fan-out=8, concurrent writers, latency distribution, wake order/count, timeout/`EAGAIN` |
| **BM-DD-P0-08** | `Pair-atomic publication failure` | candidate/active Pipeline pair, planner/model state, Pipeline-role state, marker visibility, ordinary-`kNone` 011 observation, Pipeline-member execution count, generation/instance, `errno`, retry disposition |

타깃 미실행 시 하드웨어 검증은 미수행으로 기록한다.
