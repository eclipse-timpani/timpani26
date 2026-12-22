<!--
SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
SPDX-License-Identifier: MIT
-->

# DDR-009: Data-Driven Workload — Phase 0 설계 결정 기록

**작성일:** 2026-10-27
**최종 수정:** 2026-12-29 (B-1 선정 path, owner 승인, M-8 report contract)
**상태:** 009-owned Phase 0 설계와 M-8은 승인됐다. 008 B-1 public record는 있고 011 owner decision은 name/date만 기록됐으며 public PR record는 pending이다. 이후 008 변경은 차단되지 않는다.
구현 및 타깃 검증은 미완료다.
**상위 기준:** [REQ-009](REQ-009-data-driven-workload.md) §1.5, §7.1, §9, [SRS-009](SRS-009-data-driven-workload.md)
**연계 설계:** [HLD-009](HLD-009-data-driven-workload.md), [LLD-009](LLD-009-data-driven-workload.md), [DDR-011](DDR-011-runtime-table-update.md)

---

## 1. 결정 범위 및 전제

단일 노드·고정 `Epoch`/`Hyperperiod`의 Phase 0 기본 Data-Driven 체인을 대상으로 한다. Task의 실행 계층은 입력 `TemporalClass`에 따라 L1 TT 또는 L2 CBS로 유지하며, DAG의 Source/Successor 역할로 결정하지 않는다.

| 전제 | 본 DDR과의 관계 |
|:---|:---|
| DAG 역할과 실행 계층은 독립 | `Source`/`Successor`는 공통 DAG 메타로만 표현한다. TT/CBS 스케줄링 표현은 기존 방식대로 유지한다 |
| O 생성 전담 / N 비재계산 | O는 DAG 검증과 TT/CBS 배치 모두 수행하고, N은 수신한 표현과 공통 ready 상태만 집행한다 |
| RT 경로 규율 | SHM 원자 연산과 계층별 adapter는 할당·블로킹·gRPC 없이 동작한다 |
| 011 안정 SHM 게시 | 공통 Pipeline 상태는 안정 세대에서만 갱신하고 제어 wake와 Data-Ready를 구분한다 |

---

## 2. D-DD-P0-01 (결정 9A) — 011과 독립된 `/timpani_data` + `futex` 및 `scx_timpani` 재사용

- **결정**:
  - `Data-Ready` 그래프 상태는 008과 같은 object 분리 원칙에 따라 Timpani-N 소유의
    별도 009 POSIX SHM object(고정 이름 `/timpani_data`)에 둔다. 011
    `struct timpani_ttsched_shm`의 1296 B layout, offset, magic, `version = 2U`,
    `tasks[]`/`releases[]`, publication protocol은 변경하지 않는다.
  - 009 object는 독립 `magic`, `abi_version`, `abi_size`, `instance_id`,
    `publication_generation`, `schedule_generation`, capacity/count와
    `pipeline[]`를 가진다. Source는 64-bit `ready_state`를 `{FREE, PUBLISHED,
    CLAIMED}` CAS로, Successor는 predecessor mask + ready sequence를 단일 CAS로
    갱신한다. `dispatch_counter`는 execution-wake futex word이고,
    `publication_guard`는 별도 owner-drain/finalization futex word다.
  - 009 Task는 hash key와 활성 011 schedule generation에 결속된다. 011/009 object의
    generation pair가 일치하지 않으면 009 wait/signal/release는 `ESTALE`로
    fail-closed한다.
  - L1 execution permission은 011 TT slot, L2 execution permission은 기존 CBS CPU/
    budget/Gap gate가 계속 소유한다. 009는 이 gate를 우회하지 않으며, 011 release
    deadline 사본을 009 object에 복제하지 않는다.
  - publication order는 **failure-capable 009 prepare/validate → DDR-011 handover
    → prevalidated non-failing role/magic/even-marker finalization**으로 고정한다.
    hidden candidate는 invalid/odd이며 final store는 성공 handover 후에만 수행한다.
    handover 전 reject는 `TableApplied(false)`, handover 시작 후는 011
    no-ACK/trial-failed/disconnect다. ordinary TT는 기존 011 path를 유지한다.
- **이유**:
  1. 008처럼 feature별 object ownership을 분리하면 ABI, version, ACL, restart,
     retirement이 서로 독립되고 011 legacy client 회귀 면적이 줄어든다.
  2. 두 POSIX SHM object는 단일 원자 transaction으로 교체할 수 없으므로 generation
     binding과 ordered publication이 extension ABI보다 명시적이고 검증하기 쉽다.
  3. Data-Ready는 TT/CBS gate 앞의 논리 조건이며 별도 scheduler나 DSQ를 대체하지 않는다.
- **ABI 계약 조건 (`OI-DD-02`)**: 독립 009 object 방향에서는 009 object/API namespace,
  exact header/slot layout, field offset/alignment/packing, byte order, atomic/futex
  표현, permission, instance/publication/schedule generation, pair publication/
  retirement, mismatch errno, Source late-attach, compatibility/version rule의 단일
  규범 계약을 사용한다. 009-owned Phase 0 baseline은 2026-12-22 009 Project Leader
  Jaehyun Kim이 [SRS-009](SRS-009-data-driven-workload.md) §6에서 승인했다. 이 승인은
  011 `/timpani_ttsched` layout/public API 또는 다른 문서군의 interface 변경을 허용하지 않는다.
- **권한 경계**: `/timpani_data` `O_RDWR`는 008 `/timpani_evt`와 011
  `/timpani_ttsched` write 권한을 부여하지 않는다. Source writer와 reader ACL은
  object별로 분리한다. 동일 writer group의 악의적 corruption isolation은 별도 과제다.
- **비채택**: 011 prefix 뒤 009 extension 추가, 3,640 B combined ABI, 008 SHM v2와의
  physical ABI 통합, 009 release/deadline의 011 사본 저장, BPF에서 DAG 계산.
- **추적**: `REQ-DD-P0-F-006`, `F-007`, `N-001`, `N-002`, `N-004`; `OI-DD-02`.

---

## 3. D-DD-P0-02 (결정 9B) — `ready_state` 선행 비트 + ready sequence의 단일 CAS 갱신

- **결정**:
  - Successor의 각 직속 선행에는 서로 다른 bit를 정확히 하나씩 배정한다. 전체 incoming-edge OR-union은 해당 Successor의 `required_mask`와 같고 incoming-edge 수는 `popcount(required_mask)`이며 zero mask에는 incoming edge가 없다. O는 이 인코딩을 결정적으로 생성하고 N은 bit alias, 누락 required bit, 여분 incoming bit가 있으면 게시 전에 거절한다.
  - `signal_ready(job_token)`는 어떤 destination도 변경하기 전에 호출자 토큰 소유권을 강제한다: Source는 `CLAIMED(job_token)`를 검증하고(`PUBLISHED`→`EAGAIN`, 기타→`ESTALE`), 중간 Successor(`required_mask != 0 && num_out_edges > 0`)는 `job_token`이 직전 성공적인 `ttsched_wait_data()`에서 소비한 토큰과 일치하며 실제 dispatch되었는지 검증한다(`!g_data_has_consumed_token`→`EAGAIN`, `job_token != g_data_consumed_token || !timpani_data_counter_ahead(src->dispatch_counter, job_token)`→`ESTALE`, 미수신·미래 토큰을 첫 fan-out 변경 전에 거절; Sink `num_out_edges == 0`은 검증 후 no-op `0` 유지). 이후 `job_token == ready_sequence`이고 해당 선행 비트가 미설정일 때만 destination을 변경한다. 중복 `ttsched_release_source(k)` 또는 유효한 `CLAIMED`·소비-토큰 Successor 상태에서 이미 설정된 활성 선행 비트의 중복 신호는 `EALREADY`를 반환하고, 이미 `CLAIMED(k) -> FREE(k)`로 완료된 Source의 반복 `signal_ready(k)`나 낡은·미래 token은 `ESTALE`을 반환하며 둘 다 상태를 바꾸지 않는다.
  - Source는 첫 destination CAS 전에 전체 outgoing-edge plan을 검증·preflight한다. edge 수, index, self/중복 destination, required-bit 소속, trigger mode, execution model, 각 destination의 token/중복 상태를 확인하며 preflight 실패는 전체 fan-out에 mutation이 없다. 이 보장은 첫 CAS 이전의 validation atomicity이며, 여러 destination CAS 사이의 process crash를 rollback하는 transaction은 아니다. 한 Source만으로는 다른 선행까지 포함한 global union을 증명할 수 없으므로 runtime preflight는 게시 시 global bijection 검사를 신뢰한다. CAS 재시도 중 동시 동일 호출이 bit/sequence를 먼저 완료하면 늦은 실패가 아니라 수렴 완료로 본다.
  - 첫 destination CAS 이후 Source process가 종료되면 일부 destination bit만 남을 수 있다. Phase 0은 이 상황을 성공으로 복구하지 않으며 해당 chain run을 실패·시험 전제 이탈로 기록한다. crash 중 commit marker, idempotent retry, quarantine은 Phase 2 recovery 계약에서 결정한다.
  - `ALL` CAS는 `ready_state`의 ready mask를 0으로 만들고 활성 token/ready sequence를 1 증가시키는 단일 lock-free 64비트 CAS다. CAS 실패 때마다 token과 bit 검사를 반복한다. 모든 outgoing-edge CAS가 끝난 뒤 CBS `dispatch_counter` 갱신/futex wake를 수행하며 이 연산들은 publication guard 안에서 게시 세대 전환과 직렬화한다.
  - `ttsched_init()`은 엄격한 Phase 0 attach admission을 적용한다. 009 `/timpani_data`가 아직 미게시이거나 011/009 pair binding이 없고 슬롯이 없는 정상 기동 경로에서는 `g_data_attached_before_publish = 1`을 기록해 최초 유효 세대 진입 시 cursor `0`에서 시작한다(`/proc` 선행 기동 순서와 정합). 이미 안정 pair-published된 009 object 부착은 slot이 pristine인 경우만 허용한다: Successor `dispatch_counter == 0 && ready_state == 0`, Source `HAS_TOKEN == 0`. wrap 후에는 Successor sticky `TIMPANI_DATA_SLOT_ACTIVATED`와 Source retained token state가 과거 activation을 계속 표시하므로 counter가 0이라는 사실만으로 retire/never-activated를 판정하지 않는다. 활성 세대 late attach는 `ENOTSUP`이며 chain resync는 Phase 2 `REQ-DD-014`다. `ttsched_wait_data()`는 **FIFO 순차 소비(`token = g_data_dispatch_cursor++`)**하며 `cur - token > 1U`는 명시적 Phase 0 전제 이탈/fail-stop 진단으로 판정한다. L1 Successor 대상 `signal_ready()` preflight는 `pending == 0`에서만 다음 완료를 허용한다. `timpani_data_counter_ahead(ready_sequence, dispatch_counter)`(`pending >= 1`)이면 mutation 전에 `EOVERFLOW`로 거절하며 terminal `O_RDONLY` consumer의 read-only 계약과 중간 Producer의 `O_RDWR` write capability를 유지한다. CBS adapter는 같은 guard 안에서 `dispatch_counter`를 증가시키고, TT adapter는 `Timer Master`(`Phase0RtPort::fire()`)가 허용 slot에서 pending ready가 있을 때만 증가시킨다. cooperative 실행에서 같은 token을 두 번 dispatch하지 않는다.
- **이유**:
  - mask 자체에는 주기 신원이 없다. 선행 비트를 반복 OR하면 cycle `N`은 유지하면서 다른 선행의 cycle `N+1` 신호가 나중에 도착해 서로 다른 payload를 섞은 `ALL`이 만들어질 수 있다.
  - 정확 token 일치와 중복 비트 거절은 SHM field 추가 없이 논리 instance를 구분한다. mask reset과 sequence 증가를 한 CAS에 넣어 중간 상태를 차단한다. `dispatch_counter`는 execution-wake futex word이므로 ready-only L1 Task를 TT slot 전에 깨우지 않으며, `publication_guard`는 별도 owner-drain/finalization futex word다.
  - 세대 확인 후 CAS만으로는 게시-소비 TOCTOU를 막지 못하므로 guard로 전체 commit을 직렬화한다.
  - edge를 검증하자마자 변경하면 뒤쪽 edge 오류 시 앞쪽 Successor에 부분 알림이 남는다. 전체 plan 사전검증과 wake 지연은 **validation/preflight 실패로 인한** 부분 fan-out을 막고 edge별 CAS가 동시 선행 갱신은 계속 처리하게 한다. 이는 process crash atomicity를 뜻하지 않는다.
  - Phase 1/2 Window·SKIP 상태 기계는 미리 구현하지 않는다.
- **비채택**: edge별 검증과 변경을 한 번에 하는 방식, token 없는 선행 비트 OR, incoming 선행 간 bit alias, 대응 edge 없는 required-mask bit, 단순 잔여 카운터 감소, Phase 0에서의 `Timer Master` 주기 경계 상태 리셋 개입.
- **추적**: `REQ-DD-P0-F-005`, `REQ-DD-P0-N-001`.

---

## 4. D-DD-P0-03 — 실행 계층 독립 DAG 및 TT/CBS 실행 어댑터

- **결정**:
  - `SchedInfo.temporal_class`는 workload 기본값으로 유지한다. `TaskInfo.temporal_class`는 `optional`이며 Task 값이 있으면 이를 사용하고 필드가 없을 때만 workload 기본값을 상속한다. 따라서 명시적 `TEMPORAL_PERIODIC = 0`은 L1을 선택한다. 009 Phase 0 presence rule은 `OI-DD-01`로 2026-12-02 승인됐지만, `0 = inherit`를 대체하는 의미를 008-owned `.proto`에 적용하려면 owning document의 `CON-DD-05` 별도 승인이 필요하다. DAG 역할로 계층을 추론하지 않는다. workload는 생명주기·기본 분류를 묶고 Task override는 각 Task의 TT/CBS 실행 계층을 정하는 009 확장이다.
  - 선행은 `TaskReference(workload_id, task_id)`로 전달한다. 빈 `workload_id`는 현재 workload를 뜻하며 Phase 0에는 같은 workload 내부 참조만 허용한다. `predecessors`와 `trigger_mode=ALL`은 실행 계층을 결정하지 않는다.
  - O는 resolved class에 따라 기존 `TtSlot` 또는 `CbsConfig`를 생성한다. Phase 0 direct `L1 → L1` edge의 repeat 수가 다르면 candidate activation 전에 거절하고, equal-repeat occurrence `k`만 이 단계의 matching arithmetic으로 정의한다. 공통 DAG 메타는 실행 표현과 분리해 `PipelineTaskKey(workload_id_hash, task_id_hash)` 쌍으로 O→N에 전달한다. `node_control.proto`의 기존 `ExecutionModel.DATA_FLOW = 2`는 와이어 호환 보존을 위해 enum에 유지하되 Phase 0에서는 미사용(O 미발행, N 수신 시 `EINVAL` 거절)으로 고정한다.
  - **선정 B-1 구현(2026-12-29 승인):** default path를 바꾸지 않고 `--runtime-table-update-phase0`를 확장한다. 최초 candidate의 모든 CBS key가 009 Pipeline member일 때만 수용하고 option 없는 Pipeline table은 거절한다. ordinary CBS는 default 008 path를 유지하며 승인 Pipeline CBS member만 `EvtRuntime::bind_source()`를 생략한다. node에 Pipeline이 active면 ordinary-only와 recovery-STOP snapshot을 포함한 모든 full table을 state 변경 전에 거절한다. Phase 0에는 009 generation rebind가 없다.
  - Source는 L1 TT 또는 L2 CBS일 수 있다. L1 Source의 token authority는 `Timer Master`다. L2 CBS Pipeline Source에는 별도 L2 release daemon/IPC를 신설하지 않고 승인된 external release adapter/test owner가 009 `O_RDWR`/`timpani-data-pub`로 `ttsched_release_source(task_name, k)`를 호출해 token을 stamp한다. 이 009 호출은 008 Event wake가 아니며 `/timpani_evt` 접근 권한을 부여하지 않는다. 이미 실행 중인 Source job의 외부 trigger는 008 Event API 밖에서 application/adapter owner가 담당한다. 두 Source 모두 활성화 후 `ttsched_current_job_token(&token)`으로 `k`를 고정하고 완료 시 `ttsched_signal_ready(k)`를 호출한다.
  - `origin_epoch_ns`와 `hyperperiod_us`는 게시 전 검증되는 schedule/diagnostic 메타데이터이며 `job_token` 산출 원천이 아니다. Source token authority는 L1의 `Timer Master`와 L2의 `ttsched_release_source()` 호출 주체다.
  - `Phase0RtPort::fire()`에서 `timpani_data_commit_enter()`를 감싸는 **[owner pseudocode]** `tm_pipeline_commit_enter()` commit 안에 L1 Timer Master는 Source `ready_state`를 64비트 CAS(`FREE -> PUBLISHED(k)`)로 전이하고 `src_ordinal[shm_idx]++`, `update_current_slot()`, `ttsched_shm_publish_release()`(`releases[]` deadline 보존 및 `tasks[i].counter` release-store), `tasks[i].counter` futex wake를 수행하며 획득 성공 시에만 `timpani_data_commit_exit()`로 해제한다. Source 슬롯이 아직 `PUBLISHED`/`CLAIMED`이면 덮어쓰지 않고 overrun/backlog 전제 이탈을 기록하며 해당 주기 stamp를 생략한다. 획득 실패 시 caller release와 wake를 모두 생략한다. `ttsched_init()`과 첫 `ttsched_wait_next_period()` 사이 release race는 011 ordinary TT 경로를 바꾸지 않고 `ttsched_wait_next_period_internal()`이 stable snapshot/counter 대기를 `ttsched_shm_wait()`에 위임해 닫는다. L1 Pipeline Source에서는 `data_pending_tt_source()`가 paired `PUBLISHED` state, 정확한 011 release/deadline, task-counter 관계, pair liveness를 확인한 뒤 이미 pending인 release를 반환한다. 별도 `g_last_task_counter` state는 추가하지 않는다.
  - Payload는 애플리케이션 소유이며 `Data-Ready`는 payload 전송 및 payload byte 무결성 보증이 아니다. Producer는 payload publish 후 `signal_ready(k)`를 호출하고 ready/CAS 및 dispatch release-acquire 순서가 visibility edge가 된다. payload generation/overwrite 검증은 시스템 수용 기준(`AC-DD-P0-01`)이 아니라 PoC 애플리케이션 전제 진단(`BM-DD-P0-04`)으로 분리한다.
  - Successor의 `ALL`은 ready sequence만 만든다. 실제 dispatch gate는 계층별로 연다.
    - **L1 TT adapter (`Phase0RtPort::fire()`):** 011 scheduled slot 시각에 011/009 pair guard를 얻고 `timpani_data_counter_ahead(ready_sequence, dispatch_counter)`로 pending을 확인한다. 성공 + pending이면 011 `update_current_slot()`과 `ttsched_shm_publish_release(tt_shm, ...)`로 release/deadline을 기존 011 object에 게시한 뒤, 009 `pipeline[idx].dispatch_counter`만 release-store하고 009 futex를 wake한다. 009가 011 `releases[]` 사본을 저장하지 않으며, pair mismatch·011 publish 실패 시 009 dispatch increment는 `0`회다. pending=false이면 011 release와 009 wake 없이 guard를 해제한다.
    - **L2 CBS adapter:** Source 호출의 모든 outgoing-edge CAS가 완료된 뒤 `ALL` destination의 `dispatch_counter`를 1 증가시키고 futex wake한다. 실제 CPU dispatch는 wake된 Task가 Runnable이 된 뒤 기존 `scx_timpani` CBS DSQ·budget·Gap gate가 결정한다. Phase 0에서 동일 L2 Task가 `008` Event 큐(`timpani_evt_wait()`)와 `009` `ttsched_wait_data()`를 혼용하는 것을 금지하며(`(event_seq, job_token)` 1:1 통합은 Phase 1), 병합된 008 PR #87 기준을 반영한다: 008 Event-only `DeadlineMonitor`는 009 chain/TT deadline을 감시하지 않으며, BPF/CBS 쪽은 `BUDGET_EXCEED`와 entry validation(`budget_us > 0`, `period_us > 0`)을 유지한다. 공통 TT/EVT/DAG monitor는 #59, #84/#86/#88 isolation risk는 008 disposition에 종속된다.
  - N은 DAG나 스케줄 가능성을 다시 계산하지 않고 수신한 metadata와 계층별 gate만 적용한다. BPF에 Data-Ready 의존성 계산이나 별도 Data-Driven DSQ를 추가하지 않는다.
- **이유**: ready와 실제 실행 허가를 분리하면 L1의 조기 wake를 막으면서 L2의 기존 CBS admission·budget·Gap 경로를 그대로 재사용할 수 있다. Timer Master가 TT slot을 소유하고 BPF가 runnable Task의 CBS 집행을 소유하므로 책임 중복이 없다.
- **비채택**: `predecessors` 유무로 Task class를 추론하는 방식, 모든 Successor를 CBS/TT 중 하나로 강제하는 방식, L1 Successor를 기존 `tasks[i].counter`로 조기 wake하는 방식, L2 Successor에 별도 Data-Driven DSQ를 만드는 방식.
- **Phase 0 시험 전제**: 정상 시험은 L1 Successor의 `ALL` ready가 해당 TT slot 전에 1회 충족되는 경우다. slot에 ready가 없으면 wake `0`; slot 후 도착한 ready는 다음 TT slot까지 pending으로 유지한다. pending이 2개 이상인 backlog는 Phase 0 정상 수용 조건이 아니다. cross-workload 참조, `Activation Window`, slot miss 만료, `SKIP`은 Phase 1/2로 이관한다.
- **추적**: `REQ-DD-P0-F-001`..`F-004`, `F-007`, `N-003` (상위 `REQ-DD-001`..`009`, `013`); `OI-DD-01`, `OI-DD-03` *(Phase 1 이관: `OI-DD-05`)*.

---

## 5. D-DD-P0-04 — 011 안정 게시 준수 + 독립 009 object publication/retirement

- **결정**:
  - 기존 011 client는 `void ttsched_init(void)`와 `ttsched_wait_next_period()`를
    `/timpani_ttsched`에만 사용한다. 009 API는 011 mapping과 독립된 009 mapping/TLS
    cursor를 열고 정리한다. 009 object 미존재·skew가 011-only client를 깨지 않는다.
  - 각 009 RT call은 011 stable generation과 009 `schedule_generation` pair, 009
    object magic/ABI/instance/even publication generation, final activation marker를
    원자적으로 확인한다.
  - publication은 **failure 가능한 009 preparation → DDR-011 handover → non-failing
    009 role/marker finalization** 순서다. 011 state 변경 전에 hidden 009 candidate를
    create/populate/validate하고 011 generation binding까지 준비한다. 011 handover 후에는
    prevalidated atomic final store만 남는다: role enable, valid `magic`, final even marker.
    client API는 marker 전 fail-closed다.
  - **Pair-atomic publication failure rule**: 011 handover 전 009 생성·채움·owner 검증·role
    준비 실패는 hidden candidate를 폐기하는 rejection이며 O/N accepted state는 불변이다.
    Pipeline member의 011-only execution은 `0`, ordinary `kNone` TT는 독립 011 path를
    유지한다. 011 handover 시작 후 failure는 rollback-safe `TableApplied(false)`가 아니라
    DDR-011/LDD-011 trial-failed/no-ACK/disconnect로 처리한다. process-crash recovery는 Phase 2다.
  - **M-8 result contract(2026-12-29 승인):** 기존 `TableApplied(table_id, success, error)`를
    쓰고 새 protobuf field/panel을 만들지 않는다. pre-handover rejection은 `success=false`
    와 O accepted-model 유지를 뜻한다. `error`는 human-readable log format
    `Pipeline inactive; errno=<decimal>; retryable=<true/false>; instance_id=<0x16-lower-hex-or-unallocated>; reason=<text>`를
    사용할 수 있으나 parsed wire convention은 아니다. Phase 0 automatic retry는 없다.
  - active commit drain 후 Safe Abandonment는 009 magic과 publication generation을
    invalidate하고 009 dispatch counter를 kick한 뒤 `/timpani_data`만 unlink한다.
    011 `tasks[i].counter`는 이 절차에서 증가시키지 않는다.
  - `ttsched_wait_data()`는 009 object에 쓰지 않는 read-only seqlock이며, 009
    `dispatch_counter`만 futex wait/wake word로 사용한다. 011 release/deadline은 011
    mapping에서 읽는다.
  - 011 generation이 009 binding보다 새로 바뀌면 Pipeline Task 실행·signal·wait는
    전부 `0`회이고 `ESTALE`이다. 009 object가 invalid여도 non-Pipeline TT는 기존
    011 path로 유지된다.
  - Phase 0는 initial Pipeline 011/009 handover를 수용하고 이후 live Pipeline table
    update는 거절한다. live handover, wake_epoch/non-resetting sequence,
    recovery owner reclaim은 Phase 1/2다.
- **비채택**: 011 `pipeline_header` extension, 011/009 combined generation,
  009 writer의 011 object update, 009 retire에서 011 task counter kick,
  old/new object auto-adoption, 새 N panel/polling API, 새 protobuf status field,
  automatic Phase 0 retry loop.
- **시험**: 011-only 784/1296 B client 회귀 `0`, 009 exact ABI mismatch `ENOTSUP/EINVAL`,
  generation mismatch stale 실행 `0`, final marker 전 client 접근/state mutation `0`,
  mixed-table failure에서 Pipeline member execution/wake `0`·Pipeline inactive 및
  ordinary `kNone` TT의 독립 011 path, pre-handover rejection의 `TableApplied(false)`에서
  O/N accepted state가 불변이고 post-handover failure는 011 no-ACK/trial-failed로 처리,
  009 restart/late attach, ACL separation, old-object wake leak `0`.
- **추적**: `REQ-DD-P0-F-004`..`F-008`, `REQ-DD-015`; `OI-DD-02`, `OI-DD-03`, `OI-DD-10`; LLD-011 L-P0-06.

---

## 6. D-DD-P0-05 — 실행 계층별 배치 정책 유지

- **Phase 0 결정**: DAG 역할은 CPU/slot 계층을 강제하지 않는다. L1 Task는 기존 TT slot 배치, L2 Task는 기존 CBS admission/CPU 배치를 따른다. L1/L2 어느 쪽에도 `Source/Successor`라는 이유로 별도 계층이나 CPU 규칙을 만들지 않는다. 단, Phase 0의 `L1 → L1` 슬롯 배치에서는 `period < H` 반복 발화에서도 동일 주기 내 선행 완료(`ASM-DD-03`)가 깨지지 않도록 정렬 키 `(topo_rank, deadline_us, workload_id, task_id)`와 매칭 occurrence `k`별 선행 하한 `min_start(k) = max(frame_start(k), max_placed_l1_pred_end(k))`(`offset(succ, k) >= offset(pred, k) + duration(pred, k)`)을 적용한다(비-DAG 태스크는 `topo_rank == 0`으로 기존 DM 정렬과 동일). CBS-only 파이프라인에서는 CBS 주기 LCM으로 `hyperperiod_us > 0`을 보장한다.
- **CBS 보강 가능성**: 기존 CBS worst-fit 정책으로 저부하 CPU를 선택할 수 있으나 이는 CBS 배치 정책이며 모든 Successor에 적용하는 Data-Driven 규칙은 아니다.
- **Phase 1**: 혼합 DAG의 E2E 분석에 계층별 slot/Window/Gap, TT 선점, CBS 간섭을 포함한다.
- **Phase 2**: 실행 중 자동 마이그레이션은 하지 않는다. CPU/slot 변경은 O의 새 테이블 적용에서만 수행한다.
- **추적**: `REQ-DD-P0-F-002`, `F-007`, `N-003` (상위 `REQ-DD-008`, `REQ-DD-009`), `AC-DD-P0-05`; `OI-DD-03` *(Phase 1 이관: `AC-DD-01`, `OI-DD-05`)*.

---

## 7. 이관 및 설계 검토 게이트

- **Phase 1**: `Activation Window`, Harmonic 주기, L1/L2 혼합 DAG `E2E` 분석, 정상 갱신, SHM 버전 관리.
- **Phase 2**: `SKIP`, 최초 원인 `DATA_TIMEOUT`, Sink Fallback, 계층 공통 복구 상태 초기화.
- **Phase 0 검토 게이트**:
  1. `OI-DD-01`과 `OI-DD-03`은 2026-12-02 승인 기록을 유지한다. `OI-DD-02`와
     2026-12-21 009-local dependent decision은 [SRS-009](SRS-009-data-driven-workload.md)
     §6에서 2026-12-22 009-owned 범위로 승인했다. 001/004/007/008/011 소유 변경과
     Phase 1/2 결정은 각 approval gate를 유지하며, 구현 병합 전 target evidence는
     통과해야 한다.
  2. Source/Successor와 L1/L2를 독립적으로 표현해 별도 009 SHM 그래프에 연결
  3. L1 Successor가 TT gate, L2 Successor가 CBS gate를 준수
  4. TT→TT, TT→CBS, CBS→TT, CBS→CBS 최소 조합 검증
  5. 중복·낡은·미래 token 거절 시 ready/dispatch 상태 불변 및 cycle 혼합 실행 `0`건 검증
  6. O→N End-to-End 및 기존 TT/CBS 회귀 확인
