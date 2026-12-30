<!--
SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
SPDX-License-Identifier: MIT
-->

# SRS-009: Data-Driven Workload — Phase 0 소프트웨어 요구사항 명세

**작성일:** 2026-10-27
**최종 수정:** 2026-12-29 (B-1 구현·owner 결정 및 M-8 report path)
**상태:** 009-owned Phase 0 설계는 승인 완료다. §6에 2026-12-22 baseline과 2026-12-29 B-1/`OI-DD-10` 결정을 기록한다. 008 exclusion은 public owner record가 있고, 011 owner decision은 name/date 기록만 있으며 public PR record는 pending이다. 이후 008 변경은 차단되지 않는다. 관계없는 interface/Phase 1/2 결정은 owner 승인이 필요하다.
구현 완료 또는 기능안전 운용 승인이 아니다.
**상위 기준:** [SRS-000](SRS-000-timpani-system.md) §5.1 `REQ-DD-001`, [REQ-009](REQ-009-data-driven-workload.md) §1.5, §6, §7.1, §8.2, §9

**연계 문서:** [HLD-009](HLD-009-data-driven-workload.md), [DDR-009](DDR-009-data-driven-workload.md), [LLD-009](LLD-009-data-driven-workload.md), [REQ-011](REQ-011-runtime-table-update.md), [DDR-011](DDR-011-runtime-table-update.md)

**용어 기준:** [REQ-009](REQ-009-data-driven-workload.md) §2 및 [DDR-012](DDR-012-fault-management.md) §2

---

## 1. 목적과 적용 규칙

본 문서는 [REQ-009](REQ-009-data-driven-workload.md)에 정의된 Data-Driven Workload의 **Phase 0(기본 체인 동작 확인)** 달성에 필요한 소프트웨어 요구사항만 명세한다. Phase 1(`Activation Window` 통제, 오프라인 E2E 검증, Pipeline 포함 테이블의 정상 런타임 갱신) 및 Phase 2(입력 누락 `SKIP`, `DATA_TIMEOUT` 보고, 비정상 상태 안전 초기화) 요구사항은 본 문서로 자동 승계하지 않는다.

요구사항 ID는 전체 단계 요구사항(`REQ-DD-###`)과 구분되도록 `REQ-DD-P0-F-###`(기능) 및 `REQ-DD-P0-N-###`(비기능) 접두어를 사용한다. 표의 모든 활성 항목은 Phase 0 범위에서 **SHALL**(필수)이다. 복합 단계 상위 요구사항(`REQ-DD-001`, `002`, `009`, `015`, `013`)에 대한 매핑은 **[REQ-009](REQ-009-data-driven-workload.md) §1.5.3의 Phase 0 적용 부분에만 한정**되며, 해당 상위 ID 전체의 완료를 뜻하지 않는다.

---

## 2. Phase 0 시험 경계

| 구분 | Phase 0 조건 |
|:---|:---|
| **실행 대상** | 단일 노드에서 원래 `TemporalClass`가 L1 TT 또는 L2 CBS인 Task를 동일 DAG에 연결. DAG 역할로 실행 계층을 변경하지 않는다. Phase 0는 TT→TT, TT→CBS, CBS→TT, CBS→CBS 네 조합을 유지한다. 선정한 `--runtime-table-update-phase0` path는 canonical key가 009 Pipeline member인 CBS entry만 수용하고 ordinary CBS entry는 계속 거절한다. Pipeline CBS member의 automatic 008 Event bind만 억제하며 ordinary CBS는 기존 default 008 path에서 behavior를 유지한다. 011 owner의 B-1 CBS acceptance/identity-only decision은 name/date가 기록됐으나 public PR link는 pending이고, 008 owner exclusion은 public record가 있다. N 구현과 four-mode evidence는 Timpani-N implementation PR gate다. |
| **체인 구성** | 동일 주기 기본 체인과 L1/L2 혼합 Task 조합을 사용. 각 Task는 기존 계층의 TT timing 또는 CBS timing을 갖는다 |
| **시간·상태 기준** | 고정 `E/H/table`. `ALL`은 공통 ready를 만든다. L1은 허용 TT slot에서, L2는 CBS release/gate에서 실행한다. ready 상태는 원자적으로 1회 소비한다 |
| **초기 attach 경계** | 정상 Phase 0 기동에서 최초 dispatch 전에 모든 Pipeline member가 `ttsched_init()`을 완료한다. 미게시 SHM 호출은 `g_data_attached_before_publish = 1`을 기록하고 첫 valid generation에 cursor `0`으로 진입할 수 있으나 active-generation replay는 아니다. startup/test owner는 모든 member init 완료 전 첫 Pipeline table/Source release를 hold하며 Timer Master와 external Source adapter에 새 ready-report interface를 추가하지 않는다. preattach 누락은 assumption departure다. active stable-pair attach는 guard entry 전 `ENOTSUP`; `0..N-1`은 rejection oracle이고 multi-hop resync는 Phase 2다. Source wake는 `wake_delay < Source_period`를 전제로 한다. |
| **Payload 소유·수명** | payload는 애플리케이션 소유다. Producer는 token-addressed payload publish 완료 후에만 `signal_ready(token)`을 호출하고, Consumer 처리 완료 전 overwrite하지 않는다. 009는 payload 위치·구조·ack API를 정의·검증하지 않는다 |
| **SHM writer trust boundary** | 008 `/timpani_evt`, 011 `/timpani_ttsched`, 009 `/timpani_data`는 독립 object·writer/reader ACL을 가진다. 009 `O_RDWR`는 008/011 write 권한을 부여하지 않는다. outgoing edge가 있는 Source/중간 Producer는 RW, terminal Sink는 RO일 수 있다. |
| **런타임 갱신과의 경계** | 선정 mode는 최초 Pipeline table만 수용한다. node에 Pipeline이 active인 동안 Timpani-O는 ADD/REPLACE/REMOVE/CLEAR, ordinary task만 바꾸는 full-table candidate, recovery STOP full snapshot(SRS-011 F-002의 Phase 0 exception)을 포함한 모든 후속 candidate를 state 변경 전에 거절한다. ordinary 011 update 회귀는 active Pipeline이 없는 node에서 시험한다. Phase 0 Pipeline 종료는 daemon stop뿐이며 live rebind는 Phase 1; DDR-011 stable publication/control-wake 검사는 계속 필수다. |
| **입력 및 역할 분담** | `Timpani-O` 입력(또는 시험 입력 경로)으로 DAG를 제출하고 `Timpani-O`만 검증·생성하여 기존 `O → N` 경로로 전송. `Timpani-N`이나 SHM 직접 주입만으로 End-to-End 성공 판정 금지 |
| **인터페이스·승인 제약** | 기존 C++ 메서드와 011 `timpani_task_slot`/`void ttsched_init()` ABI를 보존한다. shared `.proto` 배정은 owning document에서 별도 정합한다. `OI-DD-02`는 009-owned 범위에서 독립 009 object/header/mapping namespace와 011 generation binding을 승인했으며 exact size/offset/packing/endian, ACL/lifetime, errno를 본 SRS/LLD에서 확정한다. 규범 009 surface는 4개 core operation과 2개 009 support export다. `ttsched_refresh_protocol_probes()`는 공유 non-RT integration 지원, `ttsched_wait_next_period_until()`은 011 bounded-wait 지원이며 009 API가 아니다. client-visible final marker는 Pipeline role enable 후에만 게시한다. |

Harmonic 다중 주기, 계층별 정밀 시간 창, 정량 `E2E Feasibility`, `SKIP`, `DATA_TIMEOUT`은 Phase 0 범위에서 제외한다. Phase 0의 CPU/slot 배치는 기존 TT 또는 CBS scheduler 정책을 사용한다.

---

## 3. 기능 요구사항 (Phase 0 Functional Requirements)

### 3.1 입력·생성·사전 거절 (`Timpani-O` & `Timpani-N`)

| ID | 요구사항 명세 | 상위 REQ | REQ 수용 기준 |
|:---|:---|:---|:---|
| **REQ-DD-P0-F-001** | `Timpani-O`만이 `TaskReference(workload_id, task_id)` 형식의 선행 의존성을 해석·검증해야 한다(`TaskReference.task_id`는 `TaskInfo.name`(field 1)과 1:1 정확 일치). 빈 `workload_id`는 현재 workload로 정규화하고 다른 workload 참조는 Phase 0에서 거절한다. `task_id`는 SHM 이름 조회 호환을 위해 **노드 내 유일한 `1..15`바이트 ASCII**여야 한다. 순환, 자기 참조, 미존재 참조, 동일 Task의 `predecessors` 배열 내 중복 선행 선언(`[A, A]`), Task 쌍/노드 내 `task_id` 중복, `(workload_id_hash, task_id_hash)` 충돌, 선행 최대 `16`개·후행 간선 최대 `8`개 초과, incoming predecessor-bit 중복 배정 또는 incoming bit union과 `required_mask` 불일치 입력은 사유와 함께 거절하고 기존 확정 모델과 활성 테이블을 변경하지 않아야 한다(`SchedInfoServiceImpl` 실패 시 기존 워크로드 모델 롤백 보존). | REQ-DD-001 | AC-DD-P0-01, AC-DD-P0-04 |
| **REQ-DD-P0-F-002** | O는 각 Task의 `TaskInfo.temporal_class` 명시값을 사용하고, 필드가 없는 Task만 `SchedInfo.temporal_class`를 상속해야 한다(`proto3 optional`, `protoc >= 3.15`). 명시적인 `TEMPORAL_PERIODIC = 0`은 L1을 선택한다. 009 Phase 0 presence 의미는 `OI-DD-01`로 2026-12-02 승인됐지만, 이를 008-owned 공유 `.proto`에 적용하려면 owning document의 `CON-DD-05` 별도 승인이 필요하다. resolved class를 유지한 채 `TtSlot` 또는 `CbsConfig`를 만들고, DAG 역할과 별도 공통 메타를 `(workload_id_hash, task_id_hash)` 쌍으로 전달한다(기존 `ExecutionModel.DATA_FLOW = 2`는 미발행). Phase 0 direct `L1 → L1` edge의 선행·후행 repeat 수가 다르면 거절한다. repeat가 같은 edge에는 `(topo_rank, deadline_us, workload_id, task_id)` 정렬 키, 선행 완료 시각 기준 `min_start`, 각 matching occurrence의 `offset(succ) >= offset(pred) + duration(pred)` 검증을 적용하며(비-DAG 태스크는 `topo_rank == 0`으로 기존 DM 유지), CBS-only 파이프라인에서는 CBS 주기 LCM으로 `hyperperiod_us > 0`을 보장한다. | REQ-DD-002, 009 | AC-DD-P0-01, AC-DD-P0-05, AC-DD-P0-06 |
| **REQ-DD-P0-F-003** | N은 O→N wire와 local builder를 검증한 뒤 011 TT/CBS entry와 009 Pipeline slot을 별도 등록한다. L2를 포함한 모든 Pipeline member는 하나의 011 `tasks[]` name binding과 동일 index/model의 009 `pipeline[]` slot을 1:1로 갖는다. L2의 011 slot은 identity/lookup 전용이며 task counter와 release storage는 009 Data-Ready wake authority가 아니다. 011 32-entry name capacity는 ordinary TT와 모든 Pipeline member가 공유한다. mixed TT/CBS Pipeline table은 필요하며, 동일 logical Task가 TT와 CBS 양쪽에 나타나는 경우, DATA_FLOW=2, L1/L2 name binding 누락, capacity 초과, incoming-mask bijection 위반만 거절한다. | REQ-DD-001, 002, CON-DD-03 | AC-DD-P0-04 |

### 3.2 런타임 `Data-Ready` 동기화 및 스케줄링 집행 (`Timpani-N` & `libttsched`)

| ID | 요구사항 명세 | 상위 REQ | REQ 수용 기준 |
|:---|:---|:---|:---|
| **REQ-DD-P0-F-004** | L1 Source는 pair-valid 011 slot에서 009 `ready_state FREE -> PUBLISHED(k)`를 stamp한 뒤 기존 011 `ttsched_shm_publish_release(tt_shm, ...)`와 011 task counter wake를 수행한다. L2 Pipeline Source는 automatic 008 Event source나 008 transport wake 없이 `/timpani_data` `ttsched_release_source()`를 사용한다. 이미 실행 중인 Source job의 외부 trigger는 008 Event API 밖 application/adapter owner가 담당한다. app은 009 token을 destructive claim한다. 011/009 mismatch는 011 wake와 009 claim 모두 `0`회 `ESTALE`. 009 token과 008 Event `(gen,seq)`는 별도이며 동일 Task는 `timpani_evt_wait()`와 `ttsched_wait_data()`를 혼용하지 않는다. | REQ-DD-002, 004, 005 | AC-DD-P0-01, AC-DD-P0-02 |
| **REQ-DD-P0-F-005** | Producer는 payload publish 후 009 `/timpani_data` `signal_ready(k)`를 호출한다. 첫 CAS 전에 009 mapping/ACL/late attach/Task name·pair generation·caller token·전체 fan-out을 preflight하고 실패 mutation `0`를 보장한다. Sink는 검증 후 no-op, Source는 `CLAIMED(k)->FREE(k)`, Successor token은 이전 `wait_data()` 소비와 일치해야 한다. duplicate `EALREADY`, stale/future `ESTALE`, unconsumed `EAGAIN`. 모든 edge CAS 후에만 L2 009 dispatch counter/wake를 commit한다. controlled pair loss와 Producer process crash는 별도 결과다. pair loss는 errno를 반환하고 새 wake를 만들지 않지만, crash는 partial state 또는 이미 발생한 `ALL`/wake 뒤 downstream execution을 남길 수 있으며 Phase 0 rollback/zero-execution guarantee가 아니다. | REQ-DD-004, 005, 007 | AC-DD-P0-01, AC-DD-P0-02 |
| **REQ-DD-P0-F-006** | 011 `ttsched_init()/wait_next_period()` ABI와 1296 B mapping을 보존한다. 009 API는 `/timpani_data`를 독립 exact-size mapping하고 own TLS/cursor/error/permission/lifecycle을 관리한다. pair/final marker mismatch는 fail-closed하며 `ESTALE/ENOTSUP/EINVAL/ENOENT/EAGAIN`으로 phase를 분류한다. 009 object에는 writer/drain용 `publication_guard`와 execution wake용 `dispatch_counter`라는 두 futex word가 있다. zero-hash `(workload_id_hash, task_id_hash)` slot은 ordinary/nonmember이며 009 call은 `ENOENT`를 반환하고 `ttsched_init()` 재호출로 member로 바뀌지 않는다. 009 missing/skew는 011 ordinary TT에 영향하지 않는다. publication은 **failure 가능한 009 preparation → DDR-011 handover → final role/marker**, pre-handover failure는 011 state 불변, post-handover failure는 011 no-ACK/trial-failed semantics다. retry는 새 instance를 사용한다. | REQ-DD-004, 015 | AC-DD-P0-03, AC-DD-P0-05 |
| **REQ-DD-P0-F-007** | Timer Master는 011/009 두 pointer를 사용한다. L1 Source/Successor는 예정 011 check 시각과 011/009 pair guard가 유효할 때만 동작한다. one-shot check 뒤 `ALL`이 된 readiness는 다음 허용 slot까지 pending이며 mid-slot release/wake를 만들지 않는다. check 시 pending이면 011 `update_current_slot()`/`ttsched_shm_publish_release(tt_shm, ...)`를 먼저 commit하고 009 dispatch counter/futex만 wake한다. pending/guard/pair 실패 시 011 release와 009 wake를 생략한다. L2 Successor는 009 ALL commit에서 counter를 wake하고 기존 CBS gate에 맡긴다. active Pipeline이 없는 node의 011 update는 DDR-011을 유지하되 active Pipeline node는 선정 initial candidate 후 recovery STOP을 포함한 모든 later full-table candidate를 state 변경 전에 거절한다. | REQ-DD-002, 004, 007, 015 | AC-DD-P0-02, AC-DD-P0-05 |

#### 공개 009 Client API 계약 요약

Phase 0에는 새 public symbol을 추가하지 않는다. 아래 4개는 규범 **core operation**이다.
`ttsched_wait_data_until()`과 `ttsched_data_metadata()`는 기존 009 sample/verification
지원 export 2개다. `ttsched_refresh_protocol_probes()`는 별도 공유 non-RT integration
export이고 `ttsched_wait_next_period_until()`은 011 bounded-wait export다. pair
validation, publication guard, dispatch adapter, retirement은 LLD-009의
owner/internal contract다.

| Core API | 선행 조건 | 성공 상태 / 출력 | 관찰 가능한 오류 및 mutation 경계 | RT / 동시성 경계 |
|:---|:---|:---|:---|:---|
| `ttsched_release_source()` | final marker, valid 011/009 pair, external L2 Source target, admitted generation, O_RDWR, 요청 sequence에 admissible `FREE` state(최초 token은 `HAS_TOKEN=0`, 이후는 완료된 prior token의 `FREE`) | `FREE -> PUBLISHED(k)`만 CAS; caller가 이후 claim | `EINVAL` 인자/model/edge meta; `EACCES`; 008 Event 충돌 `EEXIST`; attach/pair `ENOENT`, `ENOTSUP`, `EAGAIN`, `ESTALE`; outstanding `PUBLISHED`/`CLAIMED`는 `EALREADY` 또는 `EAGAIN`; 불연속·stale `ESTALE`. CAS 전 거절은 mutation `0`. 성공 CAS 후 held-guard check는 exact opening tuple을 비교하고 `WRITER_PENDING`을 무시한다. pair가 live이면 `0`, actual invalidation/replacement이면 `ESTALE`을 반환하며 output은 없고 invalidated pair를 revive하지 않는다. admitted mutation은 mutation-free post-CAS `EAGAIN`이 될 수 없다. | VFS/allocation/blocking lock 없음; publication guard 아래 CAS retry |
| `ttsched_current_job_token()` | final marker, valid pair, Source `PUBLISHED`, O_RDWR | `PUBLISHED(k) -> CLAIMED(k)` 1회 CAS, `k` 반환 | null output/wrong role `EINVAL`; O_RDONLY `EACCES`; 008/009 충돌 `EEXIST`; common attach/pair error; 미발행·claimed/CAS conflict `EAGAIN`; actual post-CAS pair/lifetime loss `ESTALE`. held-guard closing check는 `WRITER_PENDING`을 무시하므로 post-CAS `EAGAIN`을 반환하지 않는다. exact opening tuple live 확인 전 output은 불변이며 실패 시 `CLAIMED` residue는 invalidated pair에만 남고 executable success가 되지 않는다. | pair/liveness atomic check와 CAS; destructive single claim |
| `ttsched_signal_ready()` | final marker, valid pair, Source `CLAIMED(k)` 또는 Producer가 `k` 소비, 전체 fan-out preflight-valid | predecessor bit, packed `ALL`, L2 counter/wake, Source `CLAIMED(k) -> FREE(k)` | malformed edge/mask/mode/model `EINVAL`; `EACCES`, `EEXIST`; 미소비 `EAGAIN`; 중복 bit/release `EALREADY`; stale/future/unowned/pair `ESTALE`; L1 destination의 `timpani_data_counter_ahead(ready_sequence, dispatch_counter)`(`pending >= 1`)은 첫 mutation 전에 `EOVERFLOW`다. mapping permission은 Sink 처리보다 앞선다. `O_RDONLY` Sink는 no-op branch 전 `EACCES`를 반환하고, `O_RDWR` Sink만 identity/token 검증 후 mutation-free `0`을 반환할 수 있다. argument/preflight/CAS conflict 거절은 caller mutation `0`. **detected** post-CAS pair loss는 `ESTALE`이고 새 wake를 만들지 않으며 이전 mutation을 rollback하지 않는다. Producer process crash는 controlled error가 아니며 `ALL`/wake 후 downstream execution이 이미 가능할 수 있다. Phase 0는 rollback/quarantine/zero-execution을 보장하지 않는다. | 첫 CAS 전 fan-out validation; per-edge CAS 수렴; process-crash atomicity 비보장 |
| `ttsched_wait_data()` | final marker, valid 011/009 pair, admitted attach/cursor/model | counter advance 관찰 직후 pair 재검증하고 token 소비 전 다시 재검증; L1은 011 release/deadline 확인 | null output `EINVAL`; 008/009 conflict `EEXIST`; attach/pair/ABI/lifetime `ENOENT`, `EACCES`, `ENOTSUP`, `EAGAIN`, `ESTALE`; live-pair consumer gap `> 1`은 `EOVERFLOW`다. 단일 pending item(`gap == 1`)은 소비 가능하며 immediate retirement revalidation은 backlog/L1 release보다 먼저 `ESTALE`을 반환한다. `EINTR`, compare-time `EAGAIN`, job advance 없는 spurious/control wake는 재시도한다. error에서 cursor/output/job state는 진입 completion-report 부작용을 제외하고 불변이다. | read-only path; exact futex expected value; control wake는 job이 아니며 immediate/final pair revalidation 필수 |

| 보존 Public Export | Phase 0 계약 | 오류 / 경계 |
|:---|:---|:---|
| `ttsched_wait_data_until()` | `ttsched_wait_data()` bounded sample-runner variant; final marker·pair/lifetime·gap·cursor/output·L1 release 검사 동일 | absolute deadline 만료 `EAGAIN`; 별도 production contract나 token state를 만들지 않음 |
| `ttsched_data_metadata()` | read-only sample/verification metadata; immutable 009 execution model과 요청 시 현재 011 deadline 반환 | 필수 output null `EINVAL`; final marker 전에는 active metadata를 성공 반환하지 않으며 attach/pair/lifetime 오류로 실패 |
| `ttsched_refresh_protocol_probes()` | integration/sample code가 사용하는 기존 공유 non-RT probe refresh | 009 RT operation이 아니며 four-core/two-009-support count에 포함되지 않음 |

`ttsched_wait_next_period_until()`은 계속 011 bounded-wait 계약에 속한다.

아래 공통 `errno` 분류는 해당 조건을 관찰할 수 있는 모든 entry에 적용한다.
operation별 state 오류는 위 core table을 따른다.

| 오류 분류 | `errno` | 적용 대상 | mutation 경계 |
|:---|:---|:---|:---|
| 누락/null/invalid argument 또는 metadata | `EINVAL` | argument, role, edge, model, 필수 output | output·TLS cursor·영향 009 state mutation `0` |
| missing/unsupported/invalid object | `ENOENT`, `ENOTSUP`, `EINVAL` | attach, ABI version, exact size, capacity/model | output/cursor/SHM mutation `0`; 011 mapping 독립 유지 |
| Pipeline member 아님 | `ENOENT` | 유효 011 Task의 index가 `n_pipeline_tasks` 밖이거나 hash pair가 `(0, 0)` | output/cursor/SHM mutation `0`; `ttsched_init()`으로 nonmember가 member가 되지 않음 |
| permission denied | `EACCES` | O_RDONLY writer API 또는 denied attach | output/cursor/SHM mutation `0` |
| 008 binding conflict | `EEXIST` | same-Task conflict probe가 active 008 binding을 관찰한 모든 009 entry | 009 mutation/job result `0`. probe는 non-RT 경로에서 한 번 attach하고, RT check는 retained read-only mapping에서만 동작하며 32 slot × 16-byte name 이하로 bounded다. 008 mapping missing·malformed·unavailable은 “conflict 미관찰”이며 pair validity나 permission을 부여하지 않는다. |
| publication/final marker 미준비 | `EAGAIN` | admission 전 `WRITER_PENDING`, odd generation, unpublished preattach, timed wait retry/expiry | output/cursor/SHM mutation `0`; `WRITER_PENDING`은 admission state이며 held guard가 이미 확보된 뒤 failure로 다시 읽지 않는다. bounded expiry가 `EAGAIN`을 반환하지 않는 한 internal transient wake는 재시도 |
| stale/replaced/mismatched pair | `ESTALE` | generation, instance, binding, retired object, future/discontinuous token | CAS 전 validation failure는 mutation `0`; immediate/final `wait_data` revalidation은 cursor/output 불변; held-guard/post-CAS Producer check는 actual invalidation에만 `ESTALE`을 반환하며 이전 mutation을 rollback하거나 새 wake를 만들지 않는다. process crash에는 errno가 없으며 이 guarantee로 변환하지 않는다 |
| duplicate active state | `EALREADY` | 중복 release/active predecessor bit | rejected caller의 mutation `0` |
| consumer backlog overflow | `EOVERFLOW` | `wait_data*`가 genuine live-pair consumer `gap > 1`을 관측 | rejected call의 dispatch/cursor/output mutation `0`; `gap == 1`은 유효하며 retirement-induced advance는 먼저 `ESTALE`로 판정 |
| L1 pending preflight overflow | `EOVERFLOW` | L1 `signal_ready()`가 `timpani_data_counter_ahead(ready_sequence, dispatch_counter)`(`pending >= 1`)을 관측 | fan-out/counter/dispatch/wake mutation `0`; 다음 job 생성 때 L1 destination에 기존 pending item이 없어야 함; `EOVERFLOW`에서 caller은 token `k`를 유지하고 destination 해소 후 동일 token으로 재호출할 수 있으며, 이후 시도가 성공할 때까지 chain job은 미완료로 남는다 |

### 3.3 시험 관측 및 전제 이탈 처리

| ID | 요구사항 명세 | 상위 REQ | REQ 수용 기준 |
|:---|:---|:---|:---|
| **REQ-DD-P0-F-008** | 시험 로그는 테이블 식별자, job token, payload generation/token, 태스크별 시작·완료 `CLOCK_MONOTONIC` 타임스탬프, `ttsched_signal_ready()` 소요 시간, 사전 거절 사유를 연결할 수 있어야 한다. 중복 token/token 불일치 거절은 `EALREADY`/`ESTALE`을 기록한다. 첫 CAS 후 Source process crash가 관측되면 부분 commit 가능 지점을 기록하고 chain run을 실패 처리해야 하며, 자동 rollback/retry 성공으로 판정해서는 안 된다. 연결 단절·시계 이상 등 Phase 0 시험 전제가 깨진 경우에도 성공으로 판정하지 않고 시험을 중단해 원인을 기록하며, 자동 복구나 타임아웃 `SKIP`이 동작한다고 가정해서는 안 된다. | REQ-DD-013 | AC-DD-P0-01..06 |
| **REQ-DD-P0-F-009** | Pipeline Task job에서는 file, stdout/stderr, network, IPC 또는 logging middleware로 application log record를 생성·write·send하지 않으며 DDR-008 `D-28`를 따른다. REQ-DD-P0-F-008 상관관계는 대역 외 observer가 생성한다. | REQ-DD-007, 008, 013; REQ-DD-P0-N-001 | TC-DD-P0-001/004, BM-DD-P0-07에서 job 귀속 log line·write/send·logging syscall `0`; observer 상관관계로 AC-DD-P0-01..06 유지 |

---

## 4. 비기능 요구사항 (Phase 0 Non-Functional Requirements)

| ID | 요구사항 명세 | 상위 REQ | REQ 수용 기준 |
|:---|:---|:---|:---|
| **REQ-DD-P0-N-001** | 변경한 RT critical path(`Timer Master` 루프, `libttsched` `release_source`/`signal_ready`/`wait_data`/`current_job_token` 경로, `scx_timpani` 콜백)에 동적 메모리 할당, 블로킹 IPC/gRPC, 데이터 파일/네트워크 I/O, **`shm_open`/`fstat`/`close` VFS/fd 시스템 콜**, 무한 busy-spin, 스케줄된 slot 외부에서 작업을 실행·입대하는 L1 대기자의 주기적 타이머 깨움 또는 블로킹 lock을 추가해서는 안 된다. 입대·실행·큐잉을 수행하지 않는 `ttsched_wait_data()` 내부의 bounded 재확인 주기(`libtimpani_evt` 선례와 동일한 100 ms)는 허용된다. SHM 크기 `fstat()` 검증은 비RT `ttsched_init()`에서만 수행한다. `publication_guard` writer는 active count/WRITER_PENDING이 결합된 단일 word에 대한 bounded 비대기 CAS admission만 사용하고, 획득 후 실패 롤백을 포함한 모든 소유 해제 경로에서 `timpani_data_commit_exit()`로 Lost Wakeup을 방지하며, 내부 rollback된 실패 획득에는 다시 release하지 않는다. 게시자는 active commit을 무한 대기하지 않고 정상 게시/갱신 시 `effective_pub_drain_timeout_us(H) = min(5 ms, H/4)` 초과 시 이연(Phase 1+ 최대 `2`회), 종료/교체 시 `TIMPANI_DATA_PUB_SHUTDOWN_DRAIN_MS`(`50 ms`) 초과 시 Safe Abandonment로 강제 무효화한다. `ttsched_wait_data()`(및 L1 Source 대기 경로)는 위에서 허용한 100 ms timeout `FUTEX_WAIT`와 retired-object 제어 kick(`tt_handover_gate = 1` 또는 post-stop hold 하에서 `magic=0` 후 폐기 대상 009 object의 `dispatch_counter++`를 수행한다. 011 `tasks[].counter++`는 `tt_handover_gate = 1` 하의 DDR-011 제어 인계에만 속하고 009 mutation 경로에서는 발생하지 않는다 + `FUTEX_WAKE(..., INT_MAX)`)을 결합해 제어된 대기/인계/종료 시나리오에서 주기적 또는 슬롯 외 TT enqueue/kick을 `0`으로 유지하면서 기록된 제어 전이를 놓치지 않는다(`tt_handover_gate == 0` 중 비제어 `EINTR`/spurious wake는 신규 BPF 게이트 없이 사용자 공간 실행 `0`회 보장). `ready_state` 64비트 원자 연산은 대상 아키텍처에서 lock-free여야 하며, 워크로드 컨테이너는 `CAP_BPF` 특권 없이 동작해야 한다. | REQ-DD-007, CON-DD-04 | AC-DD-P0-06 |
| **REQ-DD-P0-N-002** | Isolated CPU + `PREEMPT_RT`에서 warm-up 후 연속 `10,000`회 이상 `ttsched_signal_ready()` 단일 간선과 fan-out 8의 mean/p99/p99.99/max 및 contention 조건을 기록하고 **provisional design target** p99 5 µs/10 µs와 비교한다. target 미달만으로 correctness criterion을 실패시키지 않으며, 기존 TT/CBS timing criterion 회귀 또는 correctness/wake/mutation 위반만 수용 gate를 실패시킨다. fixed acceptance limit 승격은 target-platform/workload-budget 근거와 새 승인 기록이 필요하다. | REQ-DD-007, 008, 013 | AC-DD-P0-01, AC-DD-P0-05 |
| **REQ-DD-P0-N-003** | DAG 순서·공통 의존성 메타·계층별 TT/CBS 배치가 입력 순서와 무관해야 한다. 실행 계층은 `predecessors` 유무로 결정되지 않는다. | REQ-DD-001, 002, 009, CON-DD-04 | AC-DD-P0-05, AC-DD-P0-06 |
| **REQ-DD-P0-N-004** | 인터페이스 변경은 승인 후 반영하며 TT/CBS/SHM/간선 상한을 넘는 입력은 사전 거절한다. | REQ-DD-001, 015, CON-DD-05, CON-DD-06 | AC-DD-P0-04, AC-DD-P0-05 |

---

## 5. Phase 0 검증 시나리오

고정 `Epoch`/`Hyperperiod`(`100ms`)와 사전 지정 Isolated CPU에서 `Timpani-O` 생성 결과를 사용한다. host 단위 시험과 Linux 6.12+ `sched_ext` 목표 환경의 End-to-End 실행 증거를 구분하여 기록한다.

Phase 0는 다음 4-tier evidence method를 사용한다. 본 문서는 방법을 정의하며 구현 검증은 이후 증거를 제공한다.

1. **Invariant review**: token, predecessor mask, ready sequence, dispatch counter, pair generation, guard/lifetime invariant
2. **Deterministic interleaving/fault injection specification**: `BM-DD-P0-01`~`08` boundary case
3. **Host concurrency/stress evidence**: contention, duplicate convergence, futex ordering, wrap/backlog, latency distribution
4. **Target evidence**: Linux 6.12+ `sched_ext` + `PREEMPT_RT`의 RT/futex/lost-wakeup 관찰

Phase 0 구현 완료에는 Tier 1-4 `PASSED`가 필요하다. `SKIPPED_WITH_REASON`과
`UNVERIFIED`는 비합격 evidence state로 남는다. risk acceptance는 일정·운용 결정과
잔여 risk만 기록하며, 미실행 항목을 `PASSED`로 바꾸거나 Phase 0 완료 또는 구현 merge
gate를 충족시키지 않는다.

**B-1 선정 검증 전략(2026-12-29):** `TC-DD-P0-001`의 TT→TT, TT→CBS, CBS→TT,
CBS→CBS에 동일 canonical mixed DAG를 사용한다. deterministic boundary/fault case는
`sample-apps` CTest surface에서 실행하고 같은 TC/BM ID를 Linux 6.12+ `sched_ext` +
`PREEMPT_RT` target에서도 실행한다. 수동 target 실행도 허용하되 환경·입력·반복 횟수·raw
artifact를 같은 TC/BM ID에 연결해야 하며, host evidence가 Tier 4를 대체할 수는 없다.

| 시험 ID | 입력·조작 | 관측 및 성공 판정 | REQ 수용 기준 |
|:---|:---|:---|:---|
| **TC-DD-P0-001** | 고정 DAG에서 명시/상속 class를 섞어 TT→TT, TT→CBS, CBS→TT, CBS→CBS를 반복한다. attach 경계는 (a) 미게시 `/timpani_data` 선행 attach 후 최초 011/009 pair publication, (b) stable pair의 미활성 slot attach 후 첫 wait 전 dispatch, (c) 활성 009 generation late attach `ENOTSUP`, (d) 011/009 schedule generation mismatch `ESTALE`, (e) 009-only missing/skew가 ordinary 011 TT에 영향 없음으로 시험한다. L1은 예정 check의 011 release/deadline + 009 pair-validated dispatch, L2는 009 ALL commit + 기존 CBS gate를 사용한다. 008 Event와 009 token namespace 분리, wrap/FIFO/backlog, Source claim, fan-out 1/8 overhead를 포함한다. | 실행 0/1, token·ALL·dispatch 순서 위반 0, 011 ordinary TT 회귀 0, stale 실행 0, class 회귀 0. fan-out 1/8의 mean/p99/p99.99/max를 기록해 5/10 µs provisional target과 비교하되 target miss만으로 correctness 판정은 바꾸지 않는다. | AC-DD-P0-01 |
| **TC-DD-P0-002** | L1/L2 Successor 각각에 선행 A(Source A)만 token `k`로 유효 완료하고 destination을 관측한 뒤, B가 미신호인 동안 네 가지 오류 케이스를 구분해 시험한다: **(a)** claim이 이미 `CLAIMED(k) -> FREE(k)`로 종료된 Source A의 반복 `signal_ready(k)`, **(b)** 중복 `ttsched_release_source(k)` 및 소비한 token `k`를 보유한 중간 Successor(`B + D → C`) 또는 fault-injected 활성 bit의 활성 중복 predecessor bit, **(c)** `A → B → C`에서 중간 Successor B가 `wait_data()` 성공 전 `signal_ready(0)`을 호출하는 경우와 token `0` 전달(C의 `ready_sequence == 1`) 후 job `1`을 `wait_data()`로 수신하지 않고 `signal_ready(1)`을 호출하는 경우, **(d)** 미래 `A(k+1)`/`B(k+1)`, L1 slot, 게시/종료 제어 wake 및 상태 불변 spurious futex wake. 이어서 두 outgoing edge를 가진 Source의 뒤쪽 edge만 각각 손상(`num_out_edges`, index, `required_mask` 상위비트/소속, mode/model, 중복 destination)시키거나 그 destination을 `ESTALE`/`EALREADY` 상태로 만든 뒤 유효한 `B(k)`를 보낸다 | 유효 A 완료는 A의 predecessor bit만 정확히 설정하고 ready sequence·dispatch·wake·실행을 불변(`0`)으로 둔다. 완료된 Source A의 반복 `signal_ready(k)`는 `ESTALE`, 중복 `release_source(k)` 및 소비 토큰 `k` 보유 중간 Successor의 활성 중복 predecessor bit 제출은 `EALREADY`, `wait_data()` 이전 B의 `signal_ready(0)`은 `EAGAIN`, job `1` 미수신 상태의 `signal_ready(1)`은 `ESTALE`로 C를 완전 불변(mask·sequence·dispatch·wake 변경 `0`)으로 두고, 비활성 token은 `ESTALE`이다. 각 거절 preflight/CAS 호출 직전 snapshot을 기준으로 뒤쪽 edge validation 실패 시 전체 영향 fan-out이 불변이고 부분 알림은 `0`건이다. 각 CAS 사이·CAS 직후·first wake 전후 failpoint에서 Source를 종료시키면 Phase 0가 자동 rollback/retry를 약속하지 않으며, 부분 상태를 관측하고 chain run을 실패·전제 이탈로 판정한다. 이후 유효 `B(k)`가 token `k`의 `ALL`을 정확히 1회 완성하고, 유효 multi-edge CBS fan-out은 첫 wake 전에 모든 CAS를 끝내며, 게시/종료/세대 변경 제어 wake는 `ESTALE` 반환·상태 불변 spurious wake는 실행 `0`회 및 안전 재대기한다 | AC-DD-P0-02 |
| **TC-DD-P0-003** | **(a) O 및 O→N 와이어 검증:** `period < H`인 유효 L1 Task의 다수 TtSlot occurrence가 동일 CPU에서 하나의 논리 Pipeline entry로 등록되는 후보를 시험하고, 같은 논리 key가 TT와 CBS 양쪽에 나타나는 충돌 후보를 제출한다. 순환(`A → B → A`), 자기 참조, 미존재 참조, 다른 workload를 가리키는 Phase 0 참조, 동일 Task `predecessors` 중복(`[A, A]`), 선행·후행 repeat 수가 다른 direct `L1 → L1` edge(예: `H=100ms`의 `10ms → 100ms`), 노드 내 `task_id` 중복 또는 `1..15`B ASCII 위반, 중복 Pipeline key/hash 충돌, 용량·간선 상한 초과, `ExecutionModel.DATA_FLOW = 2` 수신 입력, L2 Pipeline member를 011 `tasks[]` name slot에 bind할 수 없는 mixed table, ordinary-TT + Pipeline name-slot 합계 `32` 초과도 제출한다. **(b) N 내부 SHM 빌더 불변량 자가 검증(fault-injection 단위 시험):** 두 incoming predecessor의 동일 bit 배정, incoming edge 없는 required bit, `required_mask` 밖 또는 상위 16비트 오염(`0x10003`) incoming edge를 N 게시 전 빌더 검증에 주입 | 반복 TT 후보는 하나의 논리 Task로 등록되어 통과하고 TT+CBS 충돌과 모든 무효 후보는 활성화 전에 사유와 함께 거절한다(`DATA_FLOW`는 `EINVAL`). `Timpani-O` 확정 모델(실패 롤백 보존)과 `Timpani-N` 활성 테이블·SHM 상태는 불변이고 유효 후보는 exact union/equality를 만족해 통과한다 | AC-DD-P0-04 |
| **TC-DD-P0-004** | ordinary 011 `kNone` TT entry와 009 Pipeline member가 함께 있는 mixed table의 3-object SHM 초기화·ABI·ACL·publication pair를 시험한다: 011 1296 B exact layout/legacy client, 009 exact-size mapping, missing/skew/ABI mismatch, 011↔009 mismatch, final marker 전 Pipeline execution `0`, pair-atomic failure(`BM-DD-P0-08`), activation gap preattach, ACL separation, retire/late attach/old wake, 011 counter 불변 | 011-only TT 회귀 `0`. 009 failure 시 Pipeline member의 011-only execution은 `0`, 모든 009 entry는 차단, Pipeline inactive, 이전 Pipeline pair는 restore하지 않는다. ordinary `kNone` TT는 독립 011 path 기준으로 별도 관측한다. pair mismatch/retire stale execution `0`, 문서 errno, 009 retire의 011 counter 변경 `0`, publication 순서 일치 | AC-DD-P0-03 |
| **TC-DD-P0-005** | mixed DAG/TT/CBS 회귀를 실행한다. 선정 mode가 최초 Pipeline candidate만 수용하고 option 없는 Pipeline·mode 내 ordinary CBS를 거절하며 default 008 path를 유지하는지 본다. active Pipeline node는 ordinary-only/recovery-STOP을 포함한 모든 후속 full table을 거절하고 ordinary 011 update 회귀는 active Pipeline 없는 node에서 시험한다. | TT/CBS 회귀 `0`; rejected update의 table/SHM 불변; initial handover와 ordinary update `AC-P0-01..08` 통과; 008 Event monitor를 009 monitor로 해석하지 않음; isolation은 008 disposition 종속 | AC-DD-P0-05 |
| **TC-DD-P0-006** | 제출 순서를 섞고 동일 DAG 반복 생성 | 위상 순서·공통 의존성 메타·계층별 배치 100% 일치 | AC-DD-P0-06 |

### 5.1 Phase 0 경계 검증 매트릭스

아래 `BM-DD-P0-*`는 독립 러너 ID가 아니라 기존 `TC-DD-P0-001/002/004`에 포함되어야 하는 필수 boundary/failure 조합이다. host 단위 시험과 Linux 6.12+ `sched_ext` 목표 시험에서 각각 실행 여부를 기록하며, 목표 환경 미실행 항목은 성공이 아니라 미검증으로 판정한다.

| ID | 기존 TC | 입력·관측 조건 | 합격 / 전제 이탈 판정 |
|:---|:---|:---|:---|
| **BM-DD-P0-01** | TC-001 | L1(`Phase0RtPort::fire()`)·L2(`ttsched_release_source`, L1 대상 `EINVAL`) Source 64비트 `{FREE, PUBLISHED, CLAIMED}` CAS: `HAS_TOKEN=0` 최초 token `0` release는 1회 성공하고 최초 token `1`은 `ESTALE`; current token 중복 release는 `EALREADY`, 역행·불연속 `ESTALE`, in-flight different-token request `EAGAIN`, `current_job_token()` 반복 호출 `EAGAIN`. `period=10ms`/`H=100ms` L1 Task 10개 반복 TtSlot의 단일 논리 Task index ordinal(`0..9`), Hyperperiod 횡단 지연(`offset=80ms`→`105ms`), mocked `CLOCK_REALTIME` step, `0xFFFFFFFF→0`도 포함한다 | ordinal 재사용 `0`, 중복 claim `0`, token/domain 불일치·wall-clock 조회 `0`건; exact errno는 source release table과 같고 거절 call은 payload/ready/dispatch mutation `0`; before-release `EAGAIN`, L1 대상 `release_source` `EINVAL` |
| **BM-DD-P0-02** | TC-001/004 | 011 task/release counter와 009 dispatch/ready counter·generation을 분리 기록한다. 011 `generation`, 009 `publication_generation`/`schedule_generation`/`instance_id`, preattach/late-attach flag, pair validation 결과, 009 old wake, 011 task counter 불변, 009 TLS reset/remap을 수집한다. | 009 publish/retire가 011 counter를 변경하지 않음; mismatch stale execution `0`; independent remap/ACL/reset 성공 |
| **BM-DD-P0-03** | TC-002 | 유효 A 부분 완료, 완료 Source 반복(`ESTALE`), 중복 release/active bit(`EALREADY`), 중간 caller-token, multi-edge preflight failpoint, `pending == 0`에서 첫 완료 허용 후 `pending >= 1`에서 두 번째 완료를 첫 mutation 전에 `EOVERFLOW`로 거절하는 L1 boundary, concurrent A/B writer 순서, edge CAS 전후 종료, final `ALL` 후 종료, CBS wake 후 종료, L1 ready 후 scheduled TT check 전·후 종료; L1/L2 mask/sequence/dispatch/wake를 분리 기록 | 부분 A는 A bit만 변경하고 sequence/dispatch/wake 불변. L1은 counter가 같을 때 첫 pending item을 수용하고 `timpani_data_counter_ahead(...)`가 참인 두 번째는 새 fan-out/ready/dispatch/wake mutation `0`으로 거절한다. final `ALL`에서 L2는 모든 edge CAS 후 counter/wake 1회; L1은 ready sequence만 진행하고 counter/wake는 예정 TT check까지 0이다. controlled pair loss는 `ESTALE`이며 새 wake `0`; process crash는 실제 시점에 downstream execution이 이미 가능할 수 있으므로 failed/partial로 기록하고 Phase 0 rollback/quarantine으로 간주하지 않는다. |
| **BM-DD-P0-04** | TC-001/002 | *(시스템 `AC-DD-P0-01`과 분리된 PoC 애플리케이션 전제 진단)* token-addressed 최소 2-slot payload, generation marker/pattern, publish-before-signal, Consumer 처리 중 overwrite, `wait_data()` 단일 item(`cur = 1, cursor = 0` 및 wrap `cur = 0, cursor = 0xFFFFFFFF`)과 overflow(`cur = 2, cursor = 0` 및 wrap `cur = 1, cursor = 0xFFFFFFFF`) case, L1 Successor의 `g_job.deadline_ns != 0` 상태 포함 | payload token/generation 일치와 overwrite 부재를 PoC 전제로 관측·기록한다. `gap == 1` case는 단일 pending item을 소비하고, `wait_data()`는 진입 시 미보고 `g_job.deadline_ns`를 `TIMPANI_TT_COMPLETE_OP`로 보고 후 `0`으로 클리어한다. `(uint32_t)(cur - token) > 1U`만 `g_data_dispatch_cursor`·`*job_token`·SHM 및 완료 보고 이후 `g_job` 상태(`g_job.deadline_ns == 0`, 새 deadline 미기록)를 불변으로 두고 `-1` / `errno = EOVERFLOW` 거절하며 Phase 0 fail-stop 진단으로 분류한다. |
| **BM-DD-P0-05** | TC-004 | 008/011/009 object별 ACL manifest, outgoing edge Source/중간 Producer의 009 `O_RDWR`, terminal Sink의 `O_RDONLY`, `/timpani_data` object 자기 보호(`O_CREAT\|O_EXCL` 생성, `0660` mode, owner-only publication) 주변 누수 `0`를 시험한다. object 간 write 억제는 environment permission policy이며 `/timpani_evt`는 design상 `0666`이다. active·missing·wrong-size·malformed-header 008 object의 same-Task conflict detection은 별도로 시험한다. | active 008 binding 없이는 Source claim이 1회 성공하고 active same-Task binding은 mutation/job result `0`의 `EEXIST`다. missing/malformed probe는 conflict 미관찰로 분류하며 pair validity/permission을 부여하지 않는다. 중간 Producer는 wait 후 downstream signal, terminal RO writer API는 `EACCES`; 009 ACL이 008/011 writer 권한을 부여하지 않는다. 같은 009 group의 arbitrary slot/header isolation은 Phase 0 비보장 |
| **BM-DD-P0-06** | TC-004 | 최초 publication preattach, visible even marker의 신규 admission 전 `WRITER_PENDING`, release·claim의 active-count admission 후 `WRITER_PENDING`, admission 후 actual invalidation, 011 generation skew, 009 generation/instance mismatch, counter advance 직후 retire, immediate/final read-only pair revalidation 사이 retire를 fault-inject한다. | 최초 preattach와 신규 admission writer-pending은 active-count 증가 없이 `EAGAIN`이다. admission 후 writer-pending만 있으면 held guard를 reject하지 않으므로 opening tuple live 시 release/claim post-CAS가 성공하며 post-CAS `EAGAIN`은 없다. actual generation/instance/magic/binding invalidation은 대신 `ESTALE`이다. 이미 bind된 retired invalid magic은 pending/ABI보다 먼저 `ESTALE`; retirement-induced advance는 backlog/L1 release보다 먼저 pair check하여 token/cursor/output 불변 `ESTALE`; final recheck 실패도 `ESTALE`. stale execution과 011 counter mutation은 0이다. |
| **BM-DD-P0-07** | TC-001/002/004 | `num_out_edges=8`, concurrent writer 경합, `timpani_data_commit_enter()` 실패 후 caller 정리, full 32-slot × 16-byte-name bound의 same-Task 008 probe scan, FUTEX wake/order, mean/p99/p99.99/max, timeout/`EAGAIN` count 기록 | provisional 5/10 µs target과 비교·기록하되 target miss만으로 correctness를 실패시키지 않는다. RT probe는 retained read-only mapping만 사용하며 VFS/fd/allocation/remap call `0`; 실패 guard 획득의 `active_count` 불변, caller 추가 release `0`; wake 중복/누락 `0`, 부분 CAS·control wake 실행 `0`, 환경·경합 수준 기록 |
| **BM-DD-P0-08** | TC-004 | mixed 011/009 table에서 **handover 전** candidate creation/population/owner validation failure를 inject하고 marker-hidden client의 모든 public entry를 호출한다. **011 handover 시작 후**에는 test port로 trial-failed/no-ACK/disconnect를 관측하며 prevalidated role/magic/marker store 자체를 failure injection 대상으로 삼지 않는다. active guard retirement/pending drain은 별도 시험한다. | pre-handover failure는 011/O accepted state 불변, `success=false`, hidden candidate 폐기, later new-instance retry다. post-start failure는 011 no-ACK/trial-failed/disconnect이며 false rollback이나 same-trial retry가 아니다. marker는 applied 011 result와 candidate generation이 확인된 후에만 관측한다. marker-hidden entry는 mutation/success `0`, bounded drain과 ordinary `kNone` 독립 관측을 유지한다. |

`BM-DD-P0-03`에는 같은 Successor token에서 A/B 선행이 반대 writer 순서로 동시 완료되는
경우도 포함한다. CAS retry는 각 predecessor bit를 정확히 1회 설정하고 completed mask에
다른 token bit를 섞지 않는다. final `ALL`에서 ready sequence는 양 class 모두 1회 진행한다.
L2는 모든 edge CAS 후 dispatch counter/wake를 1회 진행하고, L1은 예정 TT check까지
counter/wake가 불변이며 check 후 ready는 mid-slot 실행 없이 다음 slot을 기다린다.
duplicate 수렴을 validation/liveness 오류가 성공으로 바뀌는 근거로 사용하지 않는다.

공통 관측 필드는 `table_id`, SHM `generation`/`instance_id`, marker visibility,
Pipeline-role state, `task_id`, `job_token`, `dispatch_counter` 전후값, `payload_generation`, failpoint 이름, `errno`, 실행 시작/완료 시각, wake count다. 결과는 `PASSED`, `FAILED`, `SKIPPED_WITH_REASON`, `UNVERIFIED` 중 하나로 기록하며, 미실행 target case를 pass로 치환하지 않는다. 성공 판정 외의 결과는 **실패**와 **시험 전제 이탈(비보장 영역)**로 구분한다.

---

## 6. 미결·승인 항목의 Phase 0 처리

009-local Phase 0 설계 승인 기록은 다음과 같다.

- **승인자:** Jaehyun Kim `<jehn.kim@lge.com>` — 009 Project Leader.
- **승인일:** 2026-12-22.
- **승인 범위:** 009-owned `OI-DD-02` Phase 0 baseline과 2026-12-21 dependent decision.
  독립 `/timpani_data` ABI/ACL/lifetime, pair publication/retirement, held-guard drain
  liveness와 post-CAS errno 처리, 경로별 overflow threshold, 기존 009 core operation 4개
  (`ttsched_release_source()`, `ttsched_current_job_token()`,
  `ttsched_signal_ready()`, `ttsched_wait_data()`), 보존 support export 2개
  (`ttsched_wait_data_until()`, `ttsched_data_metadata()`), pair-atomic publication
  failure, 검증 방법, provisional latency/phase boundary를 포함한다. 공유
  `ttsched_refresh_protocol_probes()`와 011 `ttsched_wait_next_period_until()`은 이
  009 count 밖에 둔다.
- **결정 anchor:** [Issue #113](https://github.com/eclipse-timpani/timpani26/issues/113)이
  009 승인을 기록한다. 본 기록을 담당한 [PR #114](https://github.com/eclipse-timpani/timpani26/pull/114)는 open review history이고
  [PR #115](https://github.com/eclipse-timpani/timpani26/pull/115)는 closed-unmerged review history이며,
  둘 다 merge 또는 approval evidence가 아니다.
- **제외 범위:** 본 기록은 009 이외의 문서군이 소유한 변경을 승인하지 않는다.
  여기에는 001/004/007/008/011 연계, protobuf schema edit, 011 SHM/public API 변경,
  008 Event 통합, 외부 의존성, Phase 1/2 interface가 포함된다. 이런 항목은 각 owning
  document에서 계속 승인이 필요하다. 구현 완료와 target evidence는 별도 gate다.

| REQ 항목 | Phase 0 결정 / 계약 | 상세 근거 |
|:---|:---|:---|
| **OI-DD-01** | `TaskInfo.temporal_class`는 optional(`protoc >= 3.15`) explicit-over-inherit 규칙(명시 `TEMPORAL_PERIODIC = 0` → L1, 부재 시 상속)을 따르며 009-owned 의미에서 008 P2 placeholder `0 = inherit`를 대체한다. `DDR-001`/`004`/`007`·`LLD-008` 반영은 owner 승인 대기다. `min_inter_arrival_us = 11`, `temporal_class = 12`, `predecessors = 13`, `HierarchicalScheduleTable.pipeline_tasks = 6`(제안 추가; checked-in proto 파일에 미존재, DDR-008 `D-29`도 field 11 미추가)를 사용하고 동일 workload `TaskReference`·`(workload_id_hash, task_id_hash)`·`ExecutionModel.DATA_FLOW = 2` 거절(`EINVAL`)·`ALL` 전용을 적용한다(`E2E`는 Phase 1 `OI-DD-05`). **(009-owned semantic 승인 — 2026-12-02; shared proto 및 다른 문서 반영은 별도 승인 대기.)** | DDR-009 `D-DD-P0-03` |
| **OI-DD-02** | **009-owned Phase 0 범위 승인 완료 — 2026-12-22.** 011 1296 B ABI를 유지하며 독립 009 object/API namespace에 fixed name/magic, exact header/slot/total size, offset/alignment/packing/endian, enum/futex/atomic 표현, ABI compatibility, ACL/errno, 011 generation binding, owner-side candidate validation, role enable, final client-visible marker, held-guard drain semantics, 009-only retirement, late-attach/old-object lifetime, marker 전 explicit inactive failure를 둔다. 009 surface는 4 core operation과 기존 `ttsched_wait_data_until()`/`ttsched_data_metadata()` support export다. internal helper는 새 API가 아니다. 공유 `ttsched_refresh_protocol_probes()`와 011 `ttsched_wait_next_period_until()`은 별도 ownership이다. 다른 문서군의 interface 변경은 이 승인의 범위 밖이다. | DDR-009 `D-DD-P0-01`, `D-DD-P0-04`; LLD-009 §2/§3 |
| **OI-DD-03** | DDR-011 상주 RT thread와 011 ABI를 유지한다. L1은 011 slot + 011/009 pair를 검증하고 release/deadline 후 009 dispatch를 wake한다. L2는 009 ALL 후 CBS gate를 따른다. 동일 Task의 008 Event/009 Data-Ready 혼용은 금지한다. PR #87 DeadlineMonitor는 Event 전용이며 공통 deadline/anchor는 #59, isolation은 008 #53/#84/#86/#88에 종속한다. `--runtime-table-update-phase0`는 최초 candidate의 CBS key가 모두 009 Pipeline member일 때만 수용하며 option 없는 Pipeline candidate와 mode 안의 ordinary CBS는 거절한다. active Pipeline node의 ordinary-only/recovery-STOP을 포함한 모든 later full table은 O가 state 변경 전에 거절한다. N은 member만 `EvtRuntime::bind_source()`에서 제외하고 ordinary CBS default 008 behavior는 유지한다. 008 승인 기록은 [PR #114 comment 8172340490](https://github.com/eclipse-timpani/timpani26/pull/114#issuecomment-8172340490)이며 011 B-1 acceptance/identity lookup 결정은 Jaehyun Kim의 2026-12-29 owner decision이며 public PR comment/link는 아직 pending이다. SRS-011 exception은 local Phase 0 정합이지 게시된 owner approval record가 아니다. | DDR-009 `D-DD-P0-03`, `D-DD-P0-05` |
| **OI-DD-09** | L2 Pipeline의 `/timpani_ttsched` `tasks[]` name lookup은 DDR-008 D-25와 SRS-008 FR-L-001의 TT-only 문구에 대한 **Pipeline member-only exception**이다. entry는 identity-only이며 011 counter/release semantics를 구동하지 않는다. 이 exception은 Seokhee Han이 [PR #114 comment 8172340490](https://github.com/eclipse-timpani/timpani26/pull/114#issuecomment-8172340490)에서 현재 008 설계 기준으로 승인했고, 011 identity/CBS acceptance는 011 owner Jaehyun Kim의 2026-12-29 decision이며 public PR comment/link는 pending이다. 이후 008이 identity·binding·naming·conflict·permission/lifecycle·wake ownership을 바꾸면 008은 먼저 변경될 수 있으며 009/011은 새 008 baseline에 따라 영향 평가·적응한다. 009 승인이 008 변경을 gate하지 않는다. | DDR-009 `D-DD-P0-03`; DDR-008 D-25; SRS-008 FR-L-001 |
| **OI-DD-10** | M-8은 기존 `TableApplied(table_id, success, error)`를 사용한다. 011 state 변경 전 failure는 `success=false`이며, 011 handover 시작 후에는 011 LLD의 no-ACK/trial-failed/disconnect rule을 따른다. false result에서는 O가 accepted model을 유지하고 N은 Pipeline inactive를 기록한다. `error`는 다음 human-readable **log format**을 사용할 수 있다: `Pipeline inactive; errno=<decimal>; retryable=<true/false>; instance_id=<0x16-lower-hex-or-unallocated>; reason=<text>`. parsed wire convention은 아니다. panel·polling path·proto field·automatic retry는 추가하지 않는다. **2026-12-29 승인.** | DDR-009 `D-DD-P0-04`; LLD-009 §4.2; LLD-011 L-P0-06 |
| **검증 방법** | **009 Phase 0 승인 — 2026-12-22, B-1 선정 전략 — 2026-12-29.** canonical mixed DAG 하나, deterministic CTest fault injection, host concurrency/stress와 동일 TC/BM ID의 Linux 6.12+ `sched_ext` + `PREEMPT_RT` target execution을 사용한다. Tier 1-4는 pass해야 한다. 수동 target evidence는 environment/input/repetition/raw artifact 연결이 있어야 유효하며 risk acceptance는 `UNVERIFIED`/`SKIPPED_WITH_REASON`을 `PASSED`나 Phase 0 완료로 바꾸지 않는다. | `REQ-DD-P0-N-001/002`; `TC-DD-P0-001..006`; `BM-DD-P0-01..08` |
| **Latency target** | **009 Phase 0 provisional target 승인 완료 — 2026-12-22.** 1-edge p99 ≤ 5 µs와 8-edge p99 ≤ 10 µs를 관측 target으로 사용한다. 측정·비교를 기록하되 미달만으로 correctness failure가 아니다. fixed acceptance limit 승격에는 target derivation/rationale와 새 승인 기록이 필요하다. | `REQ-DD-P0-N-002`; `BM-DD-P0-07` |

009 승인은 관계없는 owning document 변경으로 이전되지 않는다. B-1 전용 008/011
결정은 아래에 기록하고 다른 cross-document 항목은 계속 approval-pending으로 둔다.

| owning 영역 | 009-limited 위치 | 승인 상태 |
|:---|:---|:---|
| shared protobuf / 008 field ownership | Phase 0 009 semantic은 009 사용 범위에서 승인 | shared/008-owned `.proto`의 field allocation·semantic 적용·schema edit에 대한 `CON-DD-05` 승인은 계속 필요 |
| `DDR-001` / `DDR-004` / `DDR-007` / `LLD-008` | 009 requirement·integration intent는 승인 | 각 문서 반영 owner 승인과 DDR-004 `place_tt_slots()` ordering/`min_start` 변경 승인은 계속 필요 |
| B-1용 008 Event/Job boundary | Pipeline member에는 automatic 008 Event bind를 만들지 않고 ordinary CBS Task는 기존 default path의 008 behavior를 유지 | **Seokhee Han, 008 Project Leader, 2026-12-29 승인:** [record](https://github.com/eclipse-timpani/timpani26/pull/114#issuecomment-8172340490). 008은 독립적으로 변경될 수 있다. 이후 identity, binding, naming, conflict, permission/lifecycle 또는 wake ownership 변경이 있으면 009/011은 영향 평가 후 follow/adapt하고 009 승인으로 008 변경을 block하지 않는다 |
| B-1용 011 / `DDR-011` | 선정 path는 009 Pipeline member인 CBS entry만 수용하고 name lookup은 identity-only/ABI 불변이다 | **2026-12-29 owner decision: Jaehyun Kim. public PR record/link pending.** 관계없는 011 interface 변경은 별도 승인 필요 |
| CBS Pipeline deadline miss | 008 Event source가 없는 Pipeline CBS member는 008 DeadlineMonitor가 관측하지 않음 | **Open:** 008 Event/Job owner와 Timpani-N/009 integration owner가 누가 miss를 판단·보고할지 결정. Phase 0에서 coverage/`DATA_TIMEOUT` 구현을 주장하지 않는다 |
| Phase 1/2 (`OI-DD-04`~`08`) | Phase 0에서 이관 | 각 owning follow-on document의 Project Leader/owner 승인은 계속 필요 |

---

## 7. 추적성 및 후속 단계 이관

§3·§4의 모든 활성 요구사항은 상위 [REQ-009](REQ-009-data-driven-workload.md) ID와 `AC-DD-P0-01` ~ `06`을 인용하며, 역방향으로 `AC-DD-P0-01` ~ `06`은 §5의 `TC-DD-P0-001` ~ `006`에 대응한다. `BM-DD-P0-01`~`08`은 해당 TC의 필수 경계 조합이므로 별도 수용 기준을 추가하지 않고 기존 AC의 fail/pass 판정을 더 엄격히 구체화한다. [HLD-009](HLD-009-data-driven-workload.md)는 컴포넌트 책임과 흐름, [DDR-009](DDR-009-data-driven-workload.md)는 핵심 설계 결정, [LLD-009](LLD-009-data-driven-workload.md)는 내부 자료·동기화·검증 접점을 명세하며 본 SRS의 활성 ID를 인용한다.

| 후속 단계 | 이관 범위 (본 문서 비포함) |
|:---|:---|
| **Phase 1** | Window, Harmonic 주기, L1/L2 혼합 DAG의 `E2E Feasibility`, 계층별 CPU/slot/예산 간섭 정밀화, Pipeline 갱신 |
| **Phase 2** | `SKIP`, 최초 원인 `DATA_TIMEOUT`, Sink Fallback, writer-pending/활성 commit을 포함한 클래스 공통 복구 상태 초기화 |

이관 범위의 상태 플래그·타이머 훅·복구 상태 기계를 Phase 0에 선행 구현하지 않는다.
