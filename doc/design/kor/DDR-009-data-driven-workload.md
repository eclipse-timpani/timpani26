<!--
SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
SPDX-License-Identifier: MIT
-->

# DDR-009: Data-Driven Workload — Phase 0 설계 결정 기록

**작성일:** 2026-10-27  
**최종 수정:** 2026-12-02 (Project Leader 승인 Phase 0 보완 반영)
**상태:** Phase 0 설계 승인 (2026-12-02) — Project Leader가 `OI-DD-01`/`02`/`03`,
008 필드 `11/12/13`, `/timpani_ttsched` v2 후방 확장(`version = 2U`) 및 Phase 0
범위를 승인함; 구현 및 타깃 검증은 미완료.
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

## 2. D-DD-P0-01 (결정 9A) — `/timpani_ttsched` 후방 확장 영역 + `futex` 및 `scx_timpani` 재사용

```mermaid
flowchart LR
    subgraph Alt1["비채택 1: 데몬 IPC / gRPC 경유"]
        A1["앱 -> Timpani-N IPC 요청"] --> A2["수백 μs 지연으로 RT critical path 부적합"]
    end

    subgraph Alt2["비채택 2: 앱 -> BPF Map 직접 갱신"]
        B1["BPF 내 DSQ 삽입 시도"] --> B2["sched_ext는 대기 스레드 직접 깨우기 불가 + CAP_BPF 필요"]
    end

    subgraph Dec1["채택: 공통 pipeline[] ready + 계층별 execution adapter"]
        C1["SHM: packed ready_state ALL CAS<br/>+ dispatch_counter futex"] --> C2["L1 TT adapter: Task TT slot gate"]
        C1 --> C3["L2 CBS adapter: CBS release + budget gate"]
    end
```

- **결정**:
  - `Data-Ready`의 그래프 상태·원자 소비는 SHM에서 공통 처리한다.
  - 실행 dispatch는 Task의 계층에 맡긴다. Phase 0에서 L1은 Task의 TT slot을, L2는 CBS CPU/예산/Gap을 사용한다. Window는 Phase 1 확장이다.
  - 현재 `011` `struct timpani_ttsched_shm` 전체를 크기·offset 변경 없이 보존한다: header(offset 12 `uint32_t version = TIMPANI_TTSCHED_VERSION (2U)` 포함), `tasks[TIMPANI_MAX_TASKS]`(offset `0..783`), `releases[TIMPANI_MAX_TASKS]`(offset `784..1295`). byte `1296`에 **40바이트 `pipeline_header`**와 `pipeline[TIMPANI_MAX_TASKS]`를 추가한다(full Pipeline ABI `3,640`B; `008` SHM v2와의 통합 ABI/권한 조율은 향후 `008` SHM v2 PR에서 수행).
  - 각 Pipeline slot은 `(workload_id_hash, task_id_hash)`(`Timpani-N` 내부 결합·진단용), `ready_state`, `required_mask`, `dispatch_counter`, trigger/model, outgoing edge를 가진다. Source의 64비트 `ready_state`는 `{FREE, PUBLISHED, CLAIMED}`(`HAS_TOKEN` bit 18, state bits 17:16, token bits 63:32) lock-free 64비트 CAS로 전이하고, Successor는 high 32bit ready sequence와 low 16bit predecessor mask를 단일 64비트 lock-free CAS로 갱신한다. `dispatch_counter`만 futex wait/wake word이고, 기존 `tasks[i].counter`는 TT 주기 wake에 계속 사용한다.
  - L1 Source는 `Timer Master`(`Phase0RtPort::fire()`)가, L2 CBS Source는 `O_RDWR` 이벤트 어댑터/시험 생성기가 `ttsched_release_source()`로 `FREE -> PUBLISHED(k)` CAS(중복 `EALREADY`, 역행/불연속 `ESTALE`, 미소비/진행 중 `EAGAIN` 거절)를 수행한다(L1은 `ttsched_shm_publish_release()` 보존). `O_RDWR` Source 앱은 `ttsched_current_job_token(&token)`으로 1회 destructive claim(`PUBLISHED -> CLAIMED` CAS; `O_RDONLY` 시 `EACCES`, 재호출 `EAGAIN`)하고 `ttsched_signal_ready(k)` 성공 완료 시 `CLAIMED -> FREE`로 전이하며, `origin_epoch_ns`/`hyperperiod_us`나 wall-clock으로 token을 계산하지 않는다. `origin_epoch_ns`와 `hyperperiod_us`는 진단·Phase 1 메타데이터로 40B 헤더에 유지한다.
- **이유**:
  1. 데몬 IPC/gRPC 경유는 컨텍스트 스위칭·직렬화 지연으로 `5 μs` 이하 신호 처리 요구사항(`REQ-DD-P0-N-002`)을 만족할 수 없다.
  2. Linux `sched_ext`는 이미 실행 가능(`Runnable`) 상태인 스레드만 스케줄링할 수 있어 대기 중인(`Sleeping`) 후행 스레드를 `kernel` BPF 안에서 직접 깨울 수 없고, 컨테이너에 `CAP_BPF` 특권을 요구하게 된다.
  3. 공통 그래프 `pipeline[]`는 TT `counter`와 독립된 ready/dispatch 상태를 가진다.
  4. 실행 계층은 Task 입력에서 가져오므로 DAG 역할과 무관하다.
- **조건**: 2026-12-02 Project Leader Phase 0 설계 승인 완료(`CON-DD-05`): extension ABI `magic/version/abi_size/instance_id/origin_epoch_ns/hyperperiod_us`(`011` offset 12 `version = 2U` 보존), object 고정 크기/교체 수명, `void ttsched_init()` 유지·`g_shm_init_errno`·tier별 `fstat()`/`mmap(map_size)`·전체 TLS 일괄 리셋(`g_late_attach` 포함)·엄격한 미활성 attach admission(4개 Pipeline API 모두 활성 세대 late attach `ENOTSUP`), RT 무-VFS 순수 원자 재검증과 16바이트 원자 이름 비교(`atomic_name_equals`), in-flight 정상 drain 완결(`pipeline_commit_alive`), `ttsched_wait_data()` 전용 읽기 전용 seqlock(`O_RDONLY` 지원, `cur - token > 1U` 시 cursor/output 불변 `EOVERFLOW` fail-stop, 주기 timeout 없는 `FUTEX_WAIT` + `tt_handover_gate = 1` 하 무효화 구세대 control kick), `O_RDWR` guarded destructive `PUBLISHED -> CLAIMED` claim(`ttsched_current_job_token()`) 및 Source 64비트 lock-free `{FREE, PUBLISHED, CLAIMED}` CAS(`Timer Master` 및 L2 `ttsched_release_source()`)와 Successor 64비트 lock-free CAS, 정확한 job token 검증 및 세대 불일치 즉시 `ESTALE`, `dispatch_counter` 전용 futex, token-aware 신규 API/`errno`, DAC/POSIX ACL 권한 계약.
- **권한 경계**: `O_RDWR`는 전체 `/timpani_ttsched` object를 쓰는 권한이다. Phase 0 `timpani-pub`은 상호 신뢰된 cooperative writer allowlist로 운영하며, 비신뢰 Task는 RO mapping만 사용한다. 동일 writer group 내부의 slot/header 임의 변경 격리나 악의적 corruption integrity는 이 ABI의 보장 범위가 아니고 별도 capability/mediator 설계 대상이다.
- **비채택**: 데몬 IPC, 앱의 BPF Map 직접 조작, `Source/Successor`로 실행 클래스를 강제하는 방식.
- **추적**: `REQ-DD-P0-F-006`, `F-007`, `N-001`, `N-002`, `N-004`; `OI-DD-02`.

---

## 3. D-DD-P0-02 (결정 9B) — `ready_state` 선행 비트 + ready sequence의 단일 CAS 갱신

- **결정**:
  - Successor의 각 직속 선행에는 서로 다른 bit를 정확히 하나씩 배정한다. 전체 incoming-edge OR-union은 해당 Successor의 `required_mask`와 같고 incoming-edge 수는 `popcount(required_mask)`이며 zero mask에는 incoming edge가 없다. O는 이 인코딩을 결정적으로 생성하고 N은 bit alias, 누락 required bit, 여분 incoming bit가 있으면 게시 전에 거절한다.
  - `signal_ready(job_token)`는 어떤 destination도 변경하기 전에 호출자 토큰 소유권을 강제한다: Source는 `CLAIMED(job_token)`를 검증하고(`PUBLISHED`→`EAGAIN`, 기타→`ESTALE`), 중간 Successor(`required_mask != 0 && num_out_edges > 0`)는 `job_token`이 직전 성공적인 `ttsched_wait_data()`에서 소비한 토큰과 일치하며 실제 dispatch되었는지 검증한다(`!g_has_consumed_token`→`EAGAIN`, `job_token != g_consumed_token || !counter_ahead(src->dispatch_counter, job_token)`→`ESTALE`, 미수신·미래 토큰을 첫 fan-out 변경 전에 거절; Sink `num_out_edges == 0`은 검증 후 no-op `0` 유지). 이후 `job_token == ready_sequence`이고 해당 선행 비트가 미설정일 때만 destination을 변경한다. 중복 `ttsched_release_source(k)` 또는 유효한 `CLAIMED`·소비-토큰 Successor 상태에서 이미 설정된 활성 선행 비트의 중복 신호는 `EALREADY`를 반환하고, 이미 `CLAIMED(k) -> FREE(k)`로 완료된 Source의 반복 `signal_ready(k)`나 낡은·미래 token은 `ESTALE`을 반환하며 둘 다 상태를 바꾸지 않는다.
  - Source는 첫 destination CAS 전에 전체 outgoing-edge plan을 검증·preflight한다. edge 수, index, self/중복 destination, required-bit 소속, trigger mode, execution model, 각 destination의 token/중복 상태를 확인하며 preflight 실패는 전체 fan-out에 mutation이 없다. 이 보장은 첫 CAS 이전의 validation atomicity이며, 여러 destination CAS 사이의 process crash를 rollback하는 transaction은 아니다. 한 Source만으로는 다른 선행까지 포함한 global union을 증명할 수 없으므로 runtime preflight는 게시 시 global bijection 검사를 신뢰한다. CAS 재시도 중 동시 동일 호출이 bit/sequence를 먼저 완료하면 늦은 실패가 아니라 수렴 완료로 본다.
  - 첫 destination CAS 이후 Source process가 종료되면 일부 destination bit만 남을 수 있다. Phase 0은 이 상황을 성공으로 복구하지 않으며 해당 chain run을 실패·시험 전제 이탈로 기록한다. crash 중 commit marker, idempotent retry, quarantine은 Phase 2 recovery 계약에서 결정한다.
  - `ALL` CAS는 `ready_state`의 ready mask를 0으로 만들고 활성 token/ready sequence를 1 증가시키는 단일 lock-free 64비트 CAS다. CAS 실패 때마다 token과 bit 검사를 반복한다. 모든 outgoing-edge CAS가 끝난 뒤 CBS `dispatch_counter` 갱신/futex wake를 수행하며 이 연산들은 publication guard 안에서 게시 세대 전환과 직렬화한다.
  - `ttsched_init()`은 엄격한 Phase 0 attach admission을 적용한다. SHM이 아직 미게시(`magic != TIMP`, `version != 2U`, 또는 홀수/0 `generation`)이거나 슬롯이 없는 정상 기동 경로에서는 `g_attached_before_publish = 1`을 기록해 최초 유효 세대 진입 시 cursor `0`에서 시작한다(`/proc` 선행 기동 순서와 정합). 이미 안정 게시된 SHM 부착은 미활성(`dispatch_counter == 0 && ready_state == 0`, Source `HAS_TOKEN == 0`) 상태에서만 허용하며, 활성 세대 late attach는 Phase 0에서 `ENOTSUP`으로 거절한다(chain-level resync는 Phase 1/2 이관). `ttsched_wait_data()`는 **FIFO 순차 소비(`token = g_last_dispatch_counter++`)**하며 `cur - token > 1U`는 명시적 Phase 0 전제 이탈/fail-stop 진단으로 판정한다. L1 Successor 대상 `signal_ready()` preflight는 `counter_ahead(ready_sequence, dispatch_counter)`이면 `EOVERFLOW`로 거절한다(`O_RDONLY` Successor를 깨지 않는 `pending <= 1` 강제). CBS adapter는 같은 guard 안에서 `dispatch_counter`를 증가시키고, TT adapter는 `Timer Master`(`Phase0RtPort::fire()`)가 허용 slot에서 pending ready가 있을 때만 증가시킨다. cooperative 실행에서 같은 token을 두 번 dispatch하지 않는다.
- **이유**:
  - mask 자체에는 주기 신원이 없다. 선행 비트를 반복 OR하면 cycle `N`은 유지하면서 다른 선행의 cycle `N+1` 신호가 나중에 도착해 서로 다른 payload를 섞은 `ALL`이 만들어질 수 있다.
  - 정확 token 일치와 중복 비트 거절은 SHM 필드 추가 없이 논리 instance를 구분한다. mask reset과 sequence 증가를 한 CAS에 넣어 중간 상태의 관측을 차단한다. `dispatch_counter`가 유일한 wake word이므로 ready만 충족된 L1 Task를 TT slot 전에 깨우지 않는다.
  - 세대 확인 후 CAS만으로는 게시-소비 TOCTOU를 막지 못하므로 guard로 전체 commit을 직렬화한다.
  - edge를 검증하자마자 변경하면 뒤쪽 edge 오류 시 앞쪽 Successor에 부분 알림이 남는다. 전체 plan 사전검증과 wake 지연은 **validation/preflight 실패로 인한** 부분 fan-out을 막고 edge별 CAS가 동시 선행 갱신은 계속 처리하게 한다. 이는 process crash atomicity를 뜻하지 않는다.
  - Phase 1/2 Window·SKIP 상태 기계는 미리 구현하지 않는다.
- **비채택**: edge별 검증과 변경을 한 번에 하는 방식, token 없는 선행 비트 OR, incoming 선행 간 bit alias, 대응 edge 없는 required-mask bit, 단순 잔여 카운터 감소, Phase 0에서의 `Timer Master` 주기 경계 상태 리셋 개입.
- **추적**: `REQ-DD-P0-F-005`, `REQ-DD-P0-N-001`.

---

## 4. D-DD-P0-03 — 실행 계층 독립 DAG 및 TT/CBS 실행 어댑터

- **결정**:
  - `SchedInfo.temporal_class`는 workload 기본값으로 유지한다. `TaskInfo.temporal_class`는 `optional`이며 Task 값이 있으면 이를 사용하고 필드가 없을 때만 workload 기본값을 상속한다. 따라서 명시적 `TEMPORAL_PERIODIC = 0`은 L1을 선택한다. 이 presence 기반 규칙은 008 P2 placeholder `0 = inherit`를 대체하며 의미 변경 채택은 `CON-DD-05` 승인 대상이다. DAG 역할로 계층을 추론하지 않는다. workload는 생명주기·기본 분류를 묶고 Task override는 각 Task의 TT/CBS 실행 계층을 정하는 009 확장이다.
  - 선행은 `TaskReference(workload_id, task_id)`로 전달한다. 빈 `workload_id`는 현재 workload를 뜻하며 Phase 0에는 같은 workload 내부 참조만 허용한다. `predecessors`와 `trigger_mode=ALL`은 실행 계층을 결정하지 않는다.
  - O는 resolved class에 따라 기존 `TtSlot` 또는 `CbsConfig`를 생성한다. 공통 DAG 메타는 실행 표현과 분리해 `PipelineTaskKey(workload_id_hash, task_id_hash)` 쌍으로 O→N에 전달한다. `node_control.proto`의 기존 `ExecutionModel.DATA_FLOW = 2`는 와이어 호환 보존을 위해 enum에 유지하되 Phase 0에서는 미사용(O 미발행, N 수신 시 `EINVAL` 거절)으로 고정한다.
  - Source도 L1 TT 또는 L2 CBS일 수 있다. L1 Source는 `Timer Master`가 `start()` 시점에 모든 CPU 스레드가 공유하는 단일 `base_cycle_start`를 확정하고 ordinal 상태를 반복 TT occurrence `slot_idx`가 아니라 논리 SHM Task index별로 보관한다. 따라서 `period < H`인 Task의 모든 발화가 같은 `k = 0, 1, 2, ...` stream을 진행한 뒤 기존 `tasks[i].counter` wake를 수행한다. L2 CBS Source는 `Timpani-N`에 별도 L2 release 데몬/IPC를 신설하지 않고, `O_RDWR`(`timpani-pub`) 권한의 이벤트 어댑터/시험 생성기가 `ttsched_release_source(task_name, k)`(`execution_model == TIMPANI_EXEC_CBS` 강제 검증)로 `k`를 stamp한 뒤 기존 이벤트 경로로 Task를 깨운다. 두 Source 모두 활성화 직후 `ttsched_current_job_token(&token)`으로 stamp된 `k`를 고정하고 완료 시 동일 `ttsched_signal_ready(k)` API를 호출한다.
  - `origin_epoch_ns`와 `hyperperiod_us`는 게시 전 검증되는 schedule/diagnostic 메타데이터이며 `job_token` 산출 원천이 아니다. Source token authority는 L1의 `Timer Master`와 L2의 `ttsched_release_source()` 호출 주체다.
  - `Phase0RtPort::fire()`의 경량 `tm_pipeline_commit_enter()` commit 안에서 L1 Timer Master는 Source `ready_state`를 64비트 CAS(`FREE -> PUBLISHED(k)`)로 전이하고 `src_ordinal[shm_idx]++`, `update_current_slot()`, `ttsched_shm_publish_release()`(`releases[]` deadline 보존 및 `tasks[i].counter` release-store), `tasks[i].counter` futex wake를 수행하며 획득 성공 시에만 `pipeline_commit_exit()`로 해제한다. Source 슬롯이 아직 `PUBLISHED`/`CLAIMED`이면 덮어쓰지 않고 overrun/backlog 전제 이탈을 기록하며 해당 주기 stamp를 생략한다. 획득 실패 시 caller release와 wake를 모두 생략한다. `ttsched_init()` 이후 첫 `ttsched_wait_next_period()` 호출 전에 첫 release(`PUBLISHED(0)`, `tasks[i].counter: 0 -> 1`)가 먼저 발생해 L1 Source가 영구 교착(stall)에 빠지는 것을 막기 위해, `ttsched_wait_next_period()`는 기존 공개 시그니처와 일반 비-Pipeline TT 경로를 그대로 유지하되 L1 Pipeline Source에는 **영구 커서 기반 release-aware 대기 프로토콜**(`ttsched_init()`에서 초기화·pre-activation 바인딩되는 `g_last_task_counter`/`g_task_counter_synced`, `counter_ahead(cur, g_last_task_counter)`·`gap == 1U`·`PUBLISHED` 상태·`releases[idx]` deadline 검증 후 `g_last_task_counter` 진행, 그리고 retired 객체의 영구 보존 `tasks[i].counter += 1` control kick과 결합한 무-timeout `FUTEX_WAIT(&tasks[idx].counter, cur, NULL)`)을 적용한다.
  - Payload는 애플리케이션 소유이며 `Data-Ready`는 payload 전송 및 payload byte 무결성 보증이 아니다. Producer는 payload publish 후 `signal_ready(k)`를 호출하고 ready/CAS 및 dispatch release-acquire 순서가 visibility edge가 된다. payload generation/overwrite 검증은 시스템 수용 기준(`AC-DD-P0-01`)이 아니라 PoC 애플리케이션 전제 진단(`BM-DD-P0-04`)으로 분리한다.
  - Successor의 `ALL`은 ready sequence만 만든다. 실제 dispatch gate는 계층별로 연다.
    - **L1 TT adapter (`Phase0RtPort::fire()`):** `DDR-011 Phase 0`(`enable_phase0()` / `phase0::RtSlot` / `WRITER_PENDING` ↔ `tt_handover_gate` 공동 상태도; Phase 0 `prepare_table()`은 활성 테이블 또는 후보 테이블 중 어느 한쪽이라도 Pipeline을 포함하는 런타임 갱신, 즉 `active_has_pipeline || !candidate.pipeline_tasks.empty()`—활성 Pipeline 제거 및 일반 TT 교체 포함—을 거절)에 통합한다. TT slot 시각에 먼저 `next_tt_start`를 갱신하고 `tm_pipeline_commit_enter`로 `counter_ahead(ready_sequence, dispatch_counter)`를 확인해 획득 성공·`pending == true`일 때만 `update_current_slot(slot.cpu, slot.slot_idx)` → `ttsched_shm_publish_pipeline_release(shm_, slot.shm_idx, deadline_ns)`(`shm->releases[slot.shm_idx]` seqlock에 `counter = next_dispatch`와 `CLOCK_TAI` `deadline_ns = target_ns + tai_offset_ns_ + slot.deadline_ns` 기록 후 `pipeline[slot.shm_idx].dispatch_counter = next_dispatch` release-store) → `FUTEX_WAKE(&dispatch_counter, 1)` → `pipeline_commit_exit()`를 수행한다. L1 Successor의 `ttsched_wait_data()`는 진입 시 직전 dispatched job 완료를 `TIMPANI_TT_COMPLETE_OP`(TLS `&g_job`, `O_RDONLY`-safe, BPF `tt_job_complete` `FAULT_DMISS` 변경 0줄 보존)로 보고하고 `gap == 1U` 소비 시 새 `releases[idx].deadline_ns`를 `g_job.deadline_ns`에 저장한다. `pending == false`이면 dispatch·`releases[]` 갱신 없이 1회 해제하고 획득 실패 시 해제하지 않으며 `SLOT_NONE`을 덮어쓰기하지 않는다.
    - **L2 CBS adapter:** Source 호출의 모든 outgoing-edge CAS가 완료된 뒤 `ALL` destination의 `dispatch_counter`를 1 증가시키고 futex wake한다. 실제 CPU dispatch는 wake된 Task가 Runnable이 된 뒤 기존 `scx_timpani` CBS DSQ·budget·Gap gate가 결정한다. Phase 0에서 동일 L2 Task가 `008` Event 큐(`ttsched_evt_wait()`)와 `009` `ttsched_wait_data()`를 혼용하는 것을 금지하며(`(event_seq, job_token)` 1:1 통합은 Phase 1), PR `#75` 동작(`DeadlineMonitor` 전까지 BPF는 `BUDGET_EXCEED`만 보고·L2 `DMISS` 미보고, `budget_us == 0 || period_us == 0` 적용 시 거절, `CBS_ACT_TOL_US = 50 µs` `JOB_FLAG_CARRYOVER`)을 반영한다.
  - N은 DAG나 스케줄 가능성을 다시 계산하지 않고 수신한 metadata와 계층별 gate만 적용한다. BPF에 Data-Ready 의존성 계산이나 별도 Data-Driven DSQ를 추가하지 않는다.
- **이유**: ready와 실제 실행 허가를 분리하면 L1의 조기 wake를 막으면서 L2의 기존 CBS admission·budget·Gap 경로를 그대로 재사용할 수 있다. Timer Master가 TT slot을 소유하고 BPF가 runnable Task의 CBS 집행을 소유하므로 책임 중복이 없다.
- **비채택**: `predecessors` 유무로 Task class를 추론하는 방식, 모든 Successor를 CBS/TT 중 하나로 강제하는 방식, L1 Successor를 기존 `tasks[i].counter`로 조기 wake하는 방식, L2 Successor에 별도 Data-Driven DSQ를 만드는 방식.
- **Phase 0 시험 전제**: 정상 시험은 L1 Successor의 `ALL` ready가 해당 TT slot 전에 1회 충족되는 경우다. slot에 ready가 없으면 wake `0`; slot 후 도착한 ready는 다음 TT slot까지 pending으로 유지한다. pending이 2개 이상인 backlog는 Phase 0 정상 수용 조건이 아니다. cross-workload 참조, `Activation Window`, slot miss 만료, `SKIP`은 Phase 1/2로 이관한다.
- **추적**: `REQ-DD-P0-F-001`..`F-004`, `F-007`, `N-003` (상위 `REQ-DD-001`..`009`, `013`); `OI-DD-01`, `OI-DD-03` *(Phase 1 이관: `OI-DD-05`)*.

---

## 5. D-DD-P0-04 — `DDR-011` Phase 0 안정 게시(`magic`, 짝수 `generation`) 준수 및 제어 wake 분리

- **결정**:
  - Pipeline client는 `void ttsched_init(void)` 시그니처를 유지하되 `g_shm_init_errno`, 전체 TLS 일괄 리셋, **tier별 `fstat()`/`mmap(map_size)`**(`< 784B`→`EINVAL` no `mmap`; `784..1295B`→`784B`; `1296..3639B`→`1296B` `g_has_releases = 1`; `>= 3640B`→`3640B` `g_shm_pipeline_capable = 1`; `unmap_shm()`·`pthread_key` destructor는 `g_shm_map_size` 사용)을 적용한다. RT critical path에서는 `shm_open`/`fstat`/`close` 없이 순수 원자 로드(`shm->version == TIMPANI_TTSCHED_VERSION (2U)` 포함, skew 시 1회 진단 로그 후 `ENOTSUP`)와 `atomic_name_equals`로 검증한다. 최초 세대 바인딩 후 4개 Pipeline API 모두 `gen != g_shm_generation` 시 즉시 `ESTALE`을 반환한다.
  - 게시자는 `DDR-011` `tt_handover_gate` 닫기 전(`kIdle -> kCommitting`) `pipeline_header.publication_guard`에 `WRITER_PENDING`을 설정하고 `active_count == 0`을 제한 시간(`effective_pub_drain_timeout_us(H) = min(5 ms, H/4)` / 종료 `50 ms` Safe Abandonment) 동안 drain한 뒤 `magic=0 → pipeline_header.magic=0 → version=2U → 홀수 generation → 내용 갱신 → pipeline_header 필드별 release-store → 짝수 generation → shm->magic=유효 → WRITER_PENDING=0 → tt_handover_gate=0` 순으로 게시한다.
  - 이미 `publication_guard`를 보유한 in-flight writer는 각 CAS/wake 직전 `WRITER_PENDING`을 제외한 `pipeline_commit_alive()`로 정상 drain 중 commit+wake를 완결한다(Lost Wakeup `0`).
  - Safe Abandonment는 active writer 강제 취소가 아니라 `magic=0` + `unlink` + 새 `instance_id` object 생성으로 late operation을 active generation에서 격리하며 old consumer는 `ESTALE`로 중단한다.
  - 쓰기 경로(`release_source`, `O_RDWR` 필수 destructive `PUBLISHED -> CLAIMED` CAS `current_job_token`, `signal_ready`, `Timer Master` `tm_pipeline_commit_enter`)는 `publication_guard`로 직렬화하고 획득 성공 시에만 `pipeline_commit_exit()`를 1회 호출한다. `ttsched_wait_data()`는 `publication_guard`나 SHM에 쓰지 않는 **읽기 전용 seqlock**을 사용해 `O_RDONLY`(`PROT_READ`) 매핑에서 `SIGSEGV`나 guard 누수 없이 동작한다.
  - `ttsched_wait_data()`는 `dispatch_counter`만 futex wait/wake word로 사용하며 `counter_ahead(cur, token)`이고 unsigned `(uint32_t)(cur - token) == 1U`일 때만 `0`과 해당 job token을 반환한다(`> 1U`이면 cursor·output 및 진입 완료 보고 후 상태의 `g_job`을 변경하지 않고 `-1`과 `errno = EOVERFLOW` 반환). L1 TT Successor의 경우 기존 `011` deadline-miss 보고 경로도 보존한다(진입 시 precheck 전 TLS `&g_job` 대상 `TIMPANI_TT_COMPLETE_OP` 보고, `gap == 1U` 소비 시 cursor/output 갱신 전 유한 lock-free `releases[idx]` seqlock 로드). 5 ms 주기 `FUTEX_WAIT` timeout이 L1 waiter를 slot 밖에서 Runnable로 만들어 `timpani.bpf.c` TT `enqueue()` / `SCX_KICK_PREEMPT`로 CBS를 선점하는 부작용을 막기 위해 `ttsched_wait_data()`와 `ttsched_wait_next_period()`의 L1 Pipeline Source 대기 경로는 모두 **주기 timer timeout을 사용하지 않는다(`timeout = NULL`)**. 대신 최초 게시는 신규 미게시 `O_CREAT|O_EXCL` 객체에서만 `dispatch_counter = 0`과 `tasks[].counter = 0`을 초기화하고, **활성 Pipeline 세대의 모든 종료·교체·인계·무효화**는 **Retire-on-Transition**을 따른다: 먼저 hold/stop 경계(인계·교체는 `tt_handover_gate = 1`, 종료는 scheduler stop/hold)를 확정한 뒤 `magic = 0` / `pipeline_header.magic = 0` 기록 및 **무효화 구세대 control kick**(`dispatch_counter`와 `tasks[i].counter` 각각 1 release-증가 후 `FUTEX_WAKE(..., INT_MAX)`)을 수행하고 **retired 객체의 양쪽 kicked word를 절대 `0`으로 리셋하지 않고 영구 보존**한 뒤 `shm_unlink()` 및 `O_CREAT|O_EXCL` 신규 객체(`instance_id` 갱신, 카운터 `0`)로 교체한다. 따라서 `cur`을 snapshot한 waiter가 `0 -> 1 -> 0` ABA `reset-before-wait` 영구 수면에 빠지지 않고 `EAGAIN` 또는 즉시 wake로 루프 상단 안정 상태(`magic`·`version`·`generation`·`instance_id`)를 먼저 재검증해 control kick을 job으로 소비하거나 `releases[idx]`에 접근하지 않은 채 `ESTALE`로 종료한다. 슬롯 외 TT enqueue/kick `0`건 보장은 이러한 제어된 시나리오(주기 timeout 없는 유휴 대기, `pending == false` 미발화 슬롯, `tt_handover_gate = 1` 또는 post-stop hold 하 제어 kick)에 한정되며, `tt_handover_gate == 0` 중 비제어 OS 시그널(`EINTR`)이나 커널 spurious futex wakeup은 사용자 공간 재검증으로 job 실행 `0`회를 보장하되 `timpani.bpf.c` 무변경 원칙상 일시적 커널 `ops.enqueue()` 진입 자체를 차단하지는 않는다. *(일반 비-Pipeline `011` TT 갱신은 `pipeline[].dispatch_counter` 대기자가 없으므로 기존 in-place를 유지하며, Phase 1 in-place Pipeline 갱신은 `OI-DD-02` 재승인을 거친 non-resetting wait sequence / `wake_epoch` 확장이 필요하고, 제어 전이 기록 자체가 없는 소유자 급사는 Phase 2 복구 범위다.)*
  - **Phase 0:** 최초 게시·무효화/종료와 고정 Pipeline commit 직렬화에 guard 및 읽기 전용 seqlock을 적용하며, 활성 테이블 또는 후보 테이블 중 어느 한쪽이라도 Pipeline을 포함하는 런타임 갱신(`active_has_pipeline || !candidate.pipeline_tasks.empty()`, 활성 Pipeline 제거 및 일반 TT 교체 포함)은 모두 거절한다. **Phase 1:** 정상 갱신의 적용 경계와 ABI transition에 같은 guard와 `min(5 ms, H/4)` drain/`2`회 이연 상한을 사용한다. **Phase 2:** 갱신 실패·rollback·프로세스 재시작 시 남은 상태 회수 규칙을 추가한다.
- **이유**: RT critical path에서 매 호출 `shm_open`/`fstat`/`close`를 수행하면 VFS/inode 락 경합으로 `signal_ready <= 5 µs`와 L1 TT 타이머 지터 요구를 파괴한다. `live object 고정 크기 / no-shrink` 소유 규약과 `magic=0`/`WRITER_PENDING`/`instance_id` 무효화 계약을 결합하면 비RT `ttsched_init()`의 1회 `fstat()`와 RT 순수 원자 로드만으로 교체·종료를 안전하게 탐지할 수 있다. 또한 `wait_data()`를 읽기 전용 seqlock으로 분리해야 `O_RDONLY` Successor의 `SIGSEGV`와 소비자 크래시에 의한 guard 영구 누수를 함께 차단할 수 있다.
- **추적**: `REQ-DD-P0-F-005`, `REQ-DD-P0-F-006`, `REQ-DD-P0-N-004`, `OI-DD-02`.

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
  1. Project Leader가 2026-12-02에 `OI-DD-01`, `OI-DD-02`, `OI-DD-03` Phase 0
     설계를 승인함; 코드 병합 전 구현 및 타깃 검증 시험 통과 필수
  2. Source/Successor와 L1/L2를 독립적으로 표현해 공통 SHM 그래프에 연결
  3. L1 Successor가 TT gate, L2 Successor가 CBS gate를 준수
  4. TT→TT, TT→CBS, CBS→TT, CBS→CBS 최소 조합 검증
  5. 중복·낡은·미래 token 거절 시 ready/dispatch 상태 불변 및 cycle 혼합 실행 `0`건 검증
  6. O→N End-to-End 및 기존 TT/CBS 회귀 확인
