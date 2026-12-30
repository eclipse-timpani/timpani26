<!--
SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
SPDX-License-Identifier: MIT
-->

# Event-Driven Workload Support — 개요와 문서 지도

| 항목 | 내용 |
|:--|:--|
| 목적 | 008 기능 전체가 어떻게 생겼는지, 어떤 질문에 어떤 문서가 답하는지 보여 준다 |
| 독자 | 아키텍처·스케줄러·애플리케이션·검증 담당자 |
| 기준 | 2026-12-17의 `develop_1.0`(`35e7e6e`)과 008 문서(REQ-008, SRS-008, DDR-008, HLD-008, LLD-008, STATUS-008). 이 문서들이 우선한다 |
| 상태 | P1은 구현되어 병합되었다. 현재 상태는 [STATUS-008](STATUS-008-event-driven-workload-support.md)에 있다 |
| 개정 | 2026-11-17 리뷰 진행용으로 간결하게 다시 정리했다. 2026-11-18 용어를 정식 문서와 통일하고 Project Leader(작성자)의 결정(P1/P2 범위, CBS 예산 관리와 Event/Job 관리의 책임 구분, P1 정책 경계)을 반영했다. $L_{post}$ 상한은 기준 게시자 구성에서 TIMPANI가 지키는 요구사항으로 두고, 배포가 그 구성을 만족하는 것을 가정(A-10)으로 추가했다. 2026-11-19 예산 소진과 실제 스로틀의 구분을 그림·설명·검증 계획에 반영했다. 2026-11-24 최신 문서와 동기화했다(예산 소진·스로틀 용어, 앱 개발자 가이드 연결, 근거 절 표기). 2026-11-26 게시자·생산자 용어를 정리하고 용어 절에 두 용어의 정의를 넣었다. 같은 날 정식 문서의 최종 리뷰 정정(거절 종류별 계수, 응답 시간 통계 대상, 소비 상한의 초과 실행 허용치, Job 로그 항목 등. 전체 목록은 각 문서의 변경 이력에 있다)을 기준에 포함했다. 2026-12-08 3절에 소절 [Event 경로에서 TIMPANI-N 데몬의 역할 (구현된 P1)](#event-경로에서-timpani-n의-역할)을 추가하고, P1의 제한 사항 표에 데몬 재시작 행 하나를 추가했다. 2026-12-17 P1 병합 뒤 지금의 역할(개요와 문서 지도)을 주었다: 리뷰 순서, 리뷰 안내, 결정 목록을 지우고, 이름과 동작을 병합된 코드와 DDR-008 D-25~D-29에 맞추고, 현재 상태는 STATUS-008에 맡겼다. |

## 문서 지도

| 문서 | 답하는 질문 (사실 하나는 문서 한 곳에 두고, 다른 문서는 그곳으로 연결한다) |
|:--|:--|
| [REQ-008](REQ-008-event-driven-workload-support.md) · [SRS-008](SRS-008-event-driven-workload-support.md) · [DDR-008](DDR-008-event-driven-workload-support.md) · [HLD-008](HLD-008-event-driven-workload-support.md) · [LLD-008](LLD-008-event-driven-workload-support.md) | 무엇이 성립해야 하고 왜 그런가. HLD-008과 LLD-008은 본문에 제안 때의 이름을 그대로 두며, "P1 구현 결과" 절이 병합된 이름과의 대응을 준다. DDR-008 §2.0이 D-01~D-24의 상태를 준다 |
| [STATUS-008](STATUS-008-event-driven-workload-support.md) | 무엇이 구현되었고 타깃에서 무엇을 보였는가 |
| OVERVIEW-008 (이 문서) | 전체가 어떻게 생겼는가. 문서 지도 |
| [GUIDE-008](GUIDE-008-event-driven-app-developer-guide.md) | 앱을 어떻게 작성하는가 |
| [실행 가이드](../../docs/run-guide-008-event-driven.md) | 샘플을 어떻게 실행하고, 무엇이 보이며, 어떻게 진단하는가 |
| 설명 모드 (`timpani-n/tests/explain/README.md`. 아직 `develop_1.0`에 없다) | 모델 안에서 단계별로 무슨 일이 일어나는가 |
| 타깃 검증 도구 (`scripts/target-verify/README.md`. 아직 `develop_1.0`에 없다) | 장치에서의 자동 검사 |
| [P1-008](P1-008-event-job-contract-amendment.md) | 2026-11-11의 합의 기록(이력) |
| [DDR-007 §4.3.1](DDR-007-tt-cbs-integrated-scheduling.md#431-tt-슬롯-종료-강제--2026-11-12-weekly-후속-설계) | 관련: P2 TT 시간 경계 설계 |
| [DDR-005](DDR-005-sched-ext-bpf-scheduler.md) · [DDR-011](DDR-011-runtime-table-update.md) · [DDR-012 §4.4](DDR-012-fault-management.md#44-2026-11-12-weekly-후속--피해-태스크와-원인-태스크-분리-검토용) | 관련: BPF 집행, 런타임 테이블 갱신(Phase 0은 L1 TT, CBS는 Phase 1), 원인·피해 구분 |

> **이 문서의 위상**
> - **현재 상태 (2026-12-17).** P1은 구현되어 `develop_1.0`에 병합되었다(PR #87, #104, #105). [STATUS-008](STATUS-008-event-driven-workload-support.md)이 요구사항별·인수 기준별로 무엇이 구현되었고 타깃에서 무엇을 보였는지 주며, 그 §4가 P1의 미결 항목을 나열한다. 타깃 실행은 병합 전 트리에서 했고, `develop_1.0` 자체는 아직 타깃에서 실행하지 않았다.
> - 설명용 요약이며 008 문서가 우선한다. *(후보)*를 붙인 수치는 측정으로 확정하지 않았다. 정량 상한과 그 측정은 P2다(DDR-008 D-26).
> - [FCW HTML 그림](../../../Radar-FCW-P1-event-job-contract.html)은 낡았다.
> - 논의: [Issue #53](https://github.com/eclipse-timpani/timpani26/issues/53) ·
> [DDR-008 §3.5](DDR-008-event-driven-workload-support.md#35-2026-11-12-weekly-반영-및-phase-판정) · [Discussion #4](https://github.com/eclipse-timpani/timpani26/discussions/4)

## 용어

용어와 정의는 [REQ-008 §2의 공통 정의](REQ-008-event-driven-workload-support.md#2-개념-모델-공통-eventjob-모델-common-eventjob-model)를 따른다. 개요와 상세 문서는 같은 용어를 쓰며, 별도의 번역명이나 앱 분류를 두지 않는다. 수용 판정(admission)은 배치 대상 CPU의 사전 스케줄 가능성 판정이며, 프로젝트의 승인(Project Leader 승인)과 다르다.

- **L1 / L2:** L1은 TT(Time-Triggered) 태스크, L2는 CBS(Constant Bandwidth Server) 태스크다. MIT는 같은 source의 최소 도달 간격이다.
- **P1 / P2:** Event-Job 지원의 단계(다른 DDR의 Phase와 다름). **TIMPANI-O / TIMPANI-N:** 스케줄 계산 / 노드 실행·감시.
- **CBS:** Linux `SCHED_DEADLINE`이 아니며, TIMPANI가 `sched_ext` 안에서 직접 구현한다.
- **예산 소진 / 스로틀:** 차감 뒤 잔여 예산이 0인 상태 / 잔여 예산이 0인 실행 가능 태스크의 추가 실행을 BPF가 막는 것. 소진만으로는 스로틀이 아니다(REQ-008 용어, PRT-001).
- **게시자 / 생산자:** 게시자는 Event source에 게시를 호출하는 스레드 또는 프로세스이고, 생산자는 Event source에 게시될 입력을 만들어 내는 주체다. 둘은 같을 수도 있고 다를 수도 있다.
- **그 밖의 약어:** DMISS(마감 실패), IRQ/ISR(인터럽트), CAN, SHM(공유 메모리), futex(잠들기·깨우기), CAS(조건부 원자 연산).
- PoC(시험), FCW(전방 충돌 경고), E2E(시작부터 끝까지), SOME/IP(통신 프로토콜), BPF(커널 내부 프로그램), PID/TID, cgroup, cpuset, HZ(타이머 틱), PREEMPT_RT(실시간 선점).

## 1. 목표와 책임 범위

- **무엇을·어떻게:** 소켓·CAN 입력처럼 **외부 입력이 도달해야 실행되는 앱**을 관리한다. 수락된 입력 한 건은 **Event**, 그 처리 한 건은 **Job**이며, 명시적 Event 연결은 같은 큐와 규칙(게시(post) → Event 대기(wait) → 종료(done))을 쓴다.
- **TIMPANI 경계:** 메시지 뜻(payload)은 해석하지 않는다. CPU 예산을 집행하고 Event별 마감을 감시한다.
- **P1 목표:** Event-Driven 기본 동작. Event 한 건이 Job 한 건이 되고, 마감 실패(DMISS), 예산 초과(BUDGET_EXCEED), MIT 위반을 감지·계수·보고한다. **P2:** 감지와 보고를 넘는 모든 것: 원인, 대응과 복구, 시간 격리, 진단, 정량 상한(DDR-008 D-26).

| 계층 | 책임 |
|:--|:--|
| **앱 입력 어댑터** | 입력 해석, 도달 시각 기록, Event 게시 |
| **공통 Event 계층** (`libtimpani_evt` + `/timpani_evt`) | 수락/거절, 고정 크기 큐, 데이터·식별자·시각 전달 |
| **TIMPANI** | L2 워커의 CPU 배치·CBS 예산 집행·실행 관측, Event별 마감 감시·기본 보고 |
| **범위 밖** | IRQ/ISR, 미들웨어 내부 스레드, 원격 송신~장치 반영 전체 |

### 같은 L2 워커의 두 책임과 앱 연결

두 책임은 같은 L2 워커에 적용된다. 앱의 유형·클래스·모드나 앱의 두 부분을 뜻하지 않는다. **명시적 Event 연결**은 Event/Job 관리에 필요한 정보를 제공하는 수단이다.

| 책임 | 역할 | 앱 연결 요건 |
|:--|:--|:--|
| **CBS 예산 관리** | 보충 윈도우 단위로 CPU 예산을 차감·보충하고, 잔여 예산 없이 추가로 실행하려는 태스크를 스로틀한다. CPU 고정과 BPF 실행 구간 관측은 이에 연관된 공통 메커니즘이다 | 워커 comm(스레드 이름)을 `task_id`와 맞춘다. Event API 연결은 필수가 아니다 |
| **Event/Job 관리** | Event 수락/거절·식별·큐 관리, 명시적 Job 생명주기, 도달 기준 MIT 계수·마감 감시 | 입력 어댑터에서 게시(post), 같은 워커에서 Event 대기(wait) → 처리 → 종료(done)로 연결한다 |

- **같은 API, 같은 계약:** `libtimpani_evt`의 `timpani_evt_open/post/wait/done`(DDR-008 D-25)과 HLD-008 §8.1 규칙을 쓴다. 도달 지점에서 게시하고 source당 워커 하나가 처리한 뒤 반드시 `done()`을 호출한다. 앱이 정책·우선순위·affinity를 직접 설정하지 않는 규칙은 등록된 L2 워커에 적용한다. 어디서 무엇을 부르는지와 개발 절차는 [앱 개발자 가이드](GUIDE-008-event-driven-app-developer-guide.md)에 정리했다.
- 명시적 Event 연결이 없어도 같은 워커의 CBS 예산 관리·CPU 고정·실행 구간 관측은 유지된다. 다만 Event 도달 시각·MIT 계수 등 입력 메타데이터를 얻지 못하므로 Event/Job 마감을 감시하지 않으며, BPF 관측으로 추정하지 않는다. 연결된 source의 입력이 한동안 없어도 L2를 재분류하지 않는다. 기존 호환성과 선택적 연결은 유지하며 앱 수정 없는 자동 연결은 P1 보장이 아니다.
- **게시(post)는 입력 어댑터가 한다.** 기본은 같은 앱 프로세스이며, 같은 호스트에서 SHM 쓰기 권한이 있는 프로세스도 P1에서 허용된다(HLD-008 H-1).

**Project Leader(작성자)의 P1 범위 결정:** 등록된 L2 워커는 TIMPANI-N 커널 공간의 BPF 스케줄러에서 `SCHED_EXT`/CBS로 실행한다. 입력 어댑터와 기타 앱 스레드의 스케줄링 정책 선택·관리는 P1 범위 밖이다. 이는 워커의 허용 CPU 확인이나 배치 환경 검증을 제외한다는 뜻은 아니다. `post()`는 게시자 스레드에서, `wait()`·처리·`done()`은 워커에서 실행하며 SHM은 스케줄링 대상이 아닌 공유 자료구조다.

**cgroup 배치:** cgroup·cpuset 배치는 시스템·Pullpiri의 책임이다. P1에서 TIMPANI-N은 배정 CPU가 워커의 허용 CPU 집합에 있는지 바인딩 전에 확인하고, 없으면 바인딩하지 않고 명시적 오류로 기록해야 한다(REQ-008 CBS-008). 이 확인은 구현되지 않았다(P1, 미결: STATUS-008 §4). L2 바인딩 경로는 스레드의 cgroup이나 affinity를 바꾸지 않으며, TIMPANI-N에는 스레드를 다른 cgroup으로 옮기는 기능이 없다([DDR-008 D-24](DDR-008-event-driven-workload-support.md#d-24-애플리케이션-추상화와-실행-환경-전제--p1)).

## 2. Event와 Job

| 개념 | 의미 |
|:--|:--|
| **Event source** | 입력 발생원. P1은 L2 태스크당 하나, 소비 워커 하나. `(workload_id, task_id)`로 식별하며 task_id는 노드 안에서 유일한 15바이트 이하 이름 |
| **Event** | **수락된** 입력 한 건. `(gen, seq)`, 도달 시각, 고정 절대 마감, 데이터(payload) |
| **Job** | Event 한 건의 처리. 워커가 시작하고, 워커가 끝내거나 TIMPANI가 닫는다. Event와 1:1 |

```
L2 태스크  = 스케줄 계약 (task_id, C, D, MIT, 배정 CPU, CBS 서버)   ← 테이블에 등록
 └─ L2 워커 = 계약에 바인딩된 실제 스레드 1개                         ← 오래 살아 있음
     └─ Job  = Event 한 건의 처리 (wait → 처리 → done)                ← Event마다 하나

시간 →   깨어남                                                   잠듦
워커      |=== Job #1 (seq=1) ===|=== Job #2 (seq=2) ===|  (대기 Event 없음)
BPF       |<------------------- 실행 구간 1개 ----------------------->|
CPU 예산  |<----------- 같은 CBS 예산에서 계속 차감 (Job마다 새로 주지 않음) ---->|
```

- **한 Event, 한 Job:** Job은 Event 한 건만 처리하고 묶지 않는다. 처리 중 도달한 Event는 대기열에 남고 source 안에서 FIFO(먼저 게시된 순서)로 워커에 인계된다.
- 끝낸 뒤 대기 Event가 있으면 워커는 잠들지 않고 가장 오래된 Event의 Job을 시작한다.
- 수면·선점·블로킹은 Job 경계가 아니다. 블로킹 뒤 재개는 새 Job이 아니며 그 시간은 응답 시간 R에 든다.
- **Job 결과:** `COMPLETED`(완료), `DISCARDED`(앱이 폐기), `CANCELLED`(TIMPANI가 시작 전에 닫음), `ABANDONED`(TIMPANI가 실행 중에 닫음). `MISSED`는 별도로 붙는 마감 결과다.
- $t_{dl}$ 이하의 종료는 실패가 아니고, 그 뒤의 종료는 실패이며 한 번 설정된 실패는 지워지지 않는다. 마감 전 TIMPANI 닫기를 별도 결과로 보는 것만 해석 확인 대상이다(REQ-008 OI-21, 미결).
- **`gen`:** 바인딩 회차 번호(64비트). 상위 32비트는 SHM `instance_id`의 하위 32비트, 하위 32비트는 `bind_gen`이다(DDR-008 D-03, [LLD-008](LLD-008-event-driven-workload-support.md) §5.6).
- 새 `gen`은 워커가 `SCHED_EXT`에 바인딩되어 슬롯을 활성화할 때 생기고, 테이블 적용만으로는 생기지 않는다. 모니터와 폴트 보고는 현재 `gen`만 본다(D-17 (c), D-19).
- 생기는 경우는 워커 재바인딩, 파라미터가 바뀐 테이블 재적용(재등록 뒤 재바인딩), workload 재추가, TIMPANI-N 재시작이고, 생기지 않는 경우는 같은 파라미터의 테이블 재발행, TT만의 재발행, 데몬 중단 중이다.
- 새 `gen`을 만들기 전에 이전 미완료 Event를 닫는다(대기 중이면 CANCELLED, 처리 중이면 ABANDONED).
- Event 하나의 `gen`은 바뀌지 않는다. 재바인딩 경계에서 같은 입력을 다시 게시(post)하면 새 `gen`의 **별개 Event**가 된다.
- 중복 처리 방지는 앱 책임이다(GUIDE-008 6장). 재게시가 원래 도달 시각을 쓸지는 미결이다(H-20, OI-24).

| 기호 | 뜻 |
|:--|:--|
| $t_{arr}$ / $t_{dl}$ | 도달 시각 / 절대 마감 $t_{arr}+D$. 수락할 때 고정하며 늘리지 않는다 |
| $t_{begin}$ / $t_{end}$ | Job 시작 / 워커의 명시적 종료 또는 TIMPANI 닫기 시각(완료 시점은 해석 확인, OI-20). P1은 Job별 시각을 남기지 않는다: Job 기록은 P2다(DDR-008 D-26) |
| $R=t_{end}-t_{arr}$ | 응답시간(대기·선점·스로틀 포함). 선언 필드 `runtime`과 다름 |
| $C$ / $D$ | 정상 조건에서 Job 하나의 최악 실행 시간 선언값(`runtime`). 서버 예산 $C_s=C$로 보충 윈도우마다 부여한다 / 도달부터 완료까지의 상대 마감 |
| $MIT$ / $T_s$ | 같은 source의 최소 도달 간격 / CBS 예산 보충 주기. P1에서는 $T_s = MIT$ = 태스크의 `period`다(DDR-008 D-29) |

## 3. 구조와 역할

```mermaid
flowchart TB
    A["입력 어댑터 (SOME/IP · CAN)<br/>입력 해석 · 도달 시각"]
    W["L2 워커<br/>wait → 처리 → done"]
    Q["공통 Event 계층 (libtimpani_evt · /timpani_evt)<br/>Event 큐 · Job 상태"]
    TO["TIMPANI-O<br/>수용 판정 · CPU 배치"]
    subgraph N["TIMPANI-N"]
        TN["사용자 공간<br/>바인딩 · 마감 감시 · 기본 보고"]
        B["커널 공간: BPF (sched_ext)<br/>CBS 예산 · 실행 구간 관측"]
    end
    A -->|"게시(post)"| Q
    W -->|"Event 대기(wait) · 종료(done)"| Q
    Q -.->|"futex 깨움"| W
    TO -->|"스케줄 테이블"| TN
    TN -->|"슬롯 · gen · 주기 스캔"| Q
    TN -->|"예산 · 배정 CPU"| B
    B ==>|"CPU 배정 · 실행 · 스로틀"| W
```

**선 읽는 법:** 실선 = 호출·데이터, 점선 = 깨움, 굵은 선 = BPF 스케줄링 제어.

| 구성요소 | 역할 | 하지 않는 것 |
|:--|:--|:--|
| **Pullpiri / 앱 선언** | 실행 요구·예산·마감·최소 간격·보고 임계, cgroup 배치 | 없음 |
| **TIMPANI-O** | 입력 검증·수용 판정(CPU별 이용률과 파라미터), CPU 배치, CBS 설정·스케줄 테이블 | 없음 |
| **TIMPANI-N 사용자 공간** | 워커 바인딩(늦은 바인딩 포함)·세대, BPF 초기 설정, Replenisher 깨우기, 마감 감시·기본 폴트 보고 | 자동 취소 |
| **TIMPANI-N 커널 공간 (BPF)** | CBS 예산 차감·예산 보충·스로틀·승격, CPU 고정, TT 보호, 실행 구간 관측 | Job 마감 판정, MIT 검사 |
| **libtimpani_evt + `/timpani_evt`** | 고정 크기 큐, 게시(post)·Event 대기(wait)·종료(done), 식별자·시각·데이터, MIT 위반 계수 | CPU 예산 집행·스케줄링 |
| **앱 어댑터·워커** | 도달 경계 선언·입력 해석·게시 / 한 건 처리·명시적 종료 | 등록 L2 워커의 스케줄링 정책·affinity 직접 설정 |

- **BPF는 Job을 모른다.** 깨어남·잠듦, CBS 예산, CPU 고정, TT 보호, 실행 순서를 다룬다.
- **TIMPANI-N 사용자 공간**의 DeadlineMonitor가 공통 큐를 직접 감시한다. BPF 스케줄러도 TIMPANI-N 구성요소이지만 별도 사용자 공간 프로세스가 아니라 커널에서 실행되는 프로그램이다.
- API와 객체는 DDR-008 D-25에서, protobuf 범위는 D-29에서 정했다. feature 009의 PR #89 뒤로 `timpani_evt_init()`은 009와 011 객체도 읽기 전용으로 보고, 태스크가 Phase 0 009 Data 프로토콜에 묶여 있으면 `timpani_evt_wait()`는 `E_STATE`를 돌려준다(DDR-008 D-25, GUIDE-008 5장).

### Event 경로에서 TIMPANI-N의 역할

TIMPANI-N 사용자 공간이 `/timpani_evt`를 만들고 소유한다. 앱은 `libtimpani_evt`를 통해서만 이 객체에 닿는다. 아래 표는 병합된 코드의 동작이다. libttsched와 `/timpani_ttsched`는 TT 전용으로 남는다.

| 시점 | TIMPANI-N이 하는 일 | 앱이 보는 것 |
|:--|:--|:--|
| TIMPANI-N 시작 | 남아 있는 `/timpani_evt`를 닫기 sweep 없이 지운다. 새 객체(모드 0666, 슬롯 32개, 큐 깊이 8)를 새 `instance_id`로 만든다. DeadlineMonitor와 폴트 폴러를 시작한다. `--runtime-table-update-phase0`에서는 시작하지 않는다. 객체를 만들지 못하면 그 이유를 로그로 남긴다. DeadlineMonitor나 폴러를 시작하지 못하면 객체를 다시 지운다. 두 경우 모두 모든 source는 비활성으로 남고 TT와 CBS는 그대로 돈다 | `timpani_evt_init()`은 객체가 있으면 매핑한다. source가 활성화될 때까지 `post`와 `wait`는 `E_INACTIVE`를 돌려준다 |
| 테이블 수신 | 테이블의 CBS `task_id`마다 슬롯을 고정한다. 이름은 TIMPANI-N이 살아 있는 동안 슬롯을 유지한다. 서로 다른 33번째 이름은 슬롯을 얻지 못하고 테이블 적용이 "CBS Event slot not available"을 보고한다. 16바이트 이상인 `task_id`도 같은 오류를 받는다 | 아직 변화 없음 |
| 워커 바인딩 | 테이블을 적용할 때마다 `/proc`에서 이름(= `task_id`)으로 워커를 찾는다: 프로세스 이름을 먼저, 그다음 스레드 이름을 본다. 찾지 못한 이름은 적용 오류가 아니다: TIMPANI-N은 그 이름을 보관하고 1초에 한 번 찾아보며, 나타나면 저장한 테이블을 다시 적용한다(늦은 바인딩). 그 source가 활성이었으면 제거 행과 같이 비활성화된다. BPF 갱신이나 `SCHED_EXT` 전환이 실패해도 같다. 워커를 `SCHED_EXT`로 바꾼 뒤 슬롯을 활성화한다: 새 `gen`, D = `deadline_us`(Pullpiri가 0을 주면 TIMPANI-O가 period를 쓴다), MIT = `period_us`, 그다음 슬롯을 깨운다 | 이때부터 `post`가 수락된다. 활성화 전의 게시는 `E_INACTIVE`다 |
| 실행 중 | DeadlineMonitor(스레드 하나, 스캔 1 ms, `SCHED_FIFO` 97 *(둘 다 후보)*)는 현재 `gen`의 QUEUED 또는 RUNNING 레코드에서 `now > t_dl`이면 MISSED를 설정한다. miss 계수는 Job당 한 번, MISSED를 먼저 설정한 쪽이 올린다: DeadlineMonitor, 늦은 `done()`, 또는 비활성화나 재활성화 때의 닫기 규칙. 폴트 폴러(100 ms *(후보)*)는 source마다 miss 계수를 0이 아닌 `current_limit`(Pullpiri `max_dmiss`)과 비교한다. `DMISS`는 워크로드당 한 번, 한도를 먼저 넘은 태스크(TT 또는 L2)에 대해 보낸다(DDR-008 D-27). 그 뒤의 마감 실패는 로그만 남긴다. 한도가 0이면 늘어날 때마다 로그만 남긴다. `MIT_VIOLATION`은 길이 `period_us`인 창마다 최대 한 번, 창이 끝날 때 보낸다. source가 비활성화되면 대기 중인 창은 버린다. 큐 넘침은 로그 한 줄뿐이다. `BUDGET_EXCEED`는 이 경로가 아니라 기존 BPF 폴트 경로에서 나온다 | `post`는 MIT 위반을 계수하고 Event는 그대로 수락한다. Job은 취소되지 않는다 |
| 같은 테이블 재수신 | D, period, 워커가 같으면 객체에 아무것도 쓰지 않는다. DMISS 한도와 보고 식별자(`workload_id`와 해시)만 갱신한다. 새 테이블은 워크로드별 DMISS 게이트를 다시 열지만, 이미 보고한 유지된 source는 다시 보고하지 않는다(DDR-008 D-27) | 대기 중인 Event가 남는다 |
| D, period 또는 워커가 바뀐 테이블(재시작한 워커 포함) | 새 `gen`으로 슬롯을 다시 활성화한다: QUEUED 레코드는 CANCELLED, RUNNING 레코드는 ABANDONED가 된다. DMISS 계수는 새 등록으로 시작한다 | 대기 중인 Event는 취소된다. 버려진 Job의 `done()`은 `E_INACTIVE`를 돌려준다 |
| 항목이 빠진 테이블 갱신, 또는 recovery STOP | source를 비활성화한다: 새 게시는 통과하지 못하고, QUEUED 레코드는 CANCELLED가 되고, RUNNING 레코드는 남고, 대기자를 깨운다. 이 source의 보고는 더 없다. recovery STOP 뒤에는 저장한 테이블을 버리므로 다음 테이블이 올 때까지 늦은 바인딩이 멈춘다 | `post`는 `E_INACTIVE`를 돌려준다. `wait`는 10 ms back-off 뒤 `E_INACTIVE`를 돌려준다. RUNNING Job은 `done()`으로 끝낼 수 있다 |
| 종료 | 폴러와 DeadlineMonitor를 멈추고, 활성 슬롯을 모두 위 행과 같이 비활성화하고, `/timpani_evt`를 지운다 | 모든 source에서 위 행과 같다 |
| 정상 종료 뒤 재시작 | 종료 행, 그다음 TIMPANI-N 시작 행과 같다. source는 TIMPANI-O가 테이블을 보내고 워커가 있을 때에만 다시 활성화된다 | 옛 객체의 `post`와 `wait`는 `E_INACTIVE`를 돌려준다. `timpani_evt_init()`이 프로세스를 새 객체로 옮긴다 |
| TIMPANI-N이 강제 종료된 뒤 재시작 | 중단 중에는 마감을 스캔하지 않고 아무것도 보고하지 않는다. 재시작은 옛 객체를 닫기 sweep 없이 지우고 새 `instance_id`로 새 객체를 만든다. source는 TIMPANI-O가 테이블을 보내고 워커가 있을 때에만 다시 활성화된다 | 옛 슬롯은 활성으로 남는다: 게시는 수락되지만 아무것도 감시하거나 보고하지 않고, 반환 코드에도 드러나지 않는다. 프로세스는 `timpani_evt_init()`을 부를 때에만 새 객체로 옮긴다 |

**P1에서 TIMPANI-N이 하지 않는 것**

- 옛 객체의 닫기 sweep이 없다(P1, 미결: STATUS-008 §4). 옛 객체의 열린 Job은 판정되지 않고 `DETECTED_LATE`도 설정되지 않는다(P2).
- miss 상세 레코드와 플래그(`THROTTLED`, `NOT_STARTED` 등)가 없다. 이들은 P2다(DDR-008 D-26). Event source의 FaultInfo는 종류, 식별자, 계수를 싣는다.
- 마감을 놓친 Job의 취소, 원인 분석, 대응, 복구가 없다. 계수하고 보고한다.
- 바인딩된 워커가 끝난 것을 감지하지 않는다(기록된 P1 제한, DDR-008 D-26). 재시작한 워커는 다음에 테이블을 적용할 때에만 다시 바인딩된다.
- DeadlineMonitor의 CPU 배치가 없다. 설계는 격리되지 않은 CPU에 둔다(SRS-008 FR-N-027(a)). 코드는 우선순위만 설정하므로 이 스레드는 timpani-n 프로세스에 허용된 CPU에서 실행된다. 배치에서 timpani-n을 격리되지 않은 CPU에 두어야 한다.
- 할당 CPU가 워커의 허용 CPU 집합에 있는지 검사하지 않는다(P1, 미결).
- 큐 넘침은 TIMPANI-O나 Pullpiri로 보내지 않는다.
- TimerMaster, libttsched, `/timpani_ttsched`는 Event 경로에 관여하지 않는다.

## 4. Event 한 건의 흐름과 마감 감시

```mermaid
sequenceDiagram
    box L2 앱 (사용자 공간)
        participant A as 입력 어댑터 스레드
        participant W as L2 워커 스레드
    end
    participant Q as libtimpani_evt + /timpani_evt 공통 큐
    box timpani-n (사용자 공간)
        participant DM as DeadlineMonitor
        participant FM as 폴트 폴러 / 보고 경로
    end
    box timpani-n (커널 공간)
        participant B as BPF 스케줄러 (sched_ext)
    end
    Note over W,Q: API는 호출한 앱 스레드에서 실행, SHM은 공유 자료구조
    W->>Q: Event 대기 wait(): Event 없으면 futex 대기
    A->>Q: 게시 post(t_arr, payload)
    alt 수락
        Note over A,Q: post 안에서 Event와 고정 마감 기록 (QUEUED)
        par 워커 실행
            Q-->>W: futex 깨움 요청
            Note over W,B: 커널이 워커를 실행 가능 상태로 전환
            opt 활성화 보충을 적용해도 잔여 예산 0
                B-->>W: 추가 실행 전에 스로틀<br/>진입당 BUDGET_EXCEED 한 번, 보충 후 큐 뒤로 승격
            end
            B->>W: 예산이 있는 워커 디스패치
            W->>Q: wait 내부: Job 시작 상태 전이 (CAS: QUEUED → RUNNING)
            Q-->>W: wait 반환: Event 인계, 앱 처리 시작
            opt 예산 소진 뒤에도 워커가 계속 실행 가능
                B-->>W: 추가 실행 전에 스로틀<br/>진입당 BUDGET_EXCEED 한 번, 보충 후 큐 뒤로 승격
            end
            W->>Q: 종료 done(): COMPLETED 또는 DISCARDED 기록
            Note over W,Q: 다음 wait 호출. Event가 있으면 잠들지 않고 다음 Job 시작
        and 독립된 주기적 마감 감시
            loop 각 스캔 주기에 전체 레코드 확인
                DM->>Q: 상태 워드, gen, t_dl 읽기
                Q-->>DM: 현재 레코드 값
                DM->>DM: 현재 세대이고 QUEUED 또는 RUNNING인가?<br/>MISSED 미설정이며 now > t_dl인가?
                opt 모든 조건을 만족
                    DM->>Q: 읽은 상태 워드를 예상값으로 CAS<br/>생명주기는 유지하고 MISSED 플래그 설정
                    Q-->>DM: CAS 성공 또는 실패
                    alt CAS 성공: 이 주체가 최초 감지
                        DM->>Q: missed 누적 계수 증가 (Job당 한 번)
                        Note over DM,FM: P1에는 미스 상세 기록이 없다 (P2).<br/>폴트 폴러가 폴링 주기마다 missed 계수를 읽는다
                    else CAS 실패: 다른 경로가 레코드를 변경
                        DM->>DM: 현재 값을 재조회하고 조건 재평가<br/>이 실패한 시도에서는 계수하지 않음
                    end
                end
            end
        end
    else 거절
        Q-->>A: E_INACTIVE / E_FULL / E_INVAL
    end
```

- **Event 대기(wait)**는 워커가 호출하는 라이브러리 함수다. Event가 없으면 잠들고, 있으면 같은 호출 안에서 Job 시작을 확정하고 Event를 인계한 뒤 반환한다. 이미 Event가 있으면 잠들지 않는다. 별도의 취득 API나 두 번째 큐는 없다.
- **Job 시작 상태 전이(CAS)**는 wait 내부 단계다. 읽어 둔 상태 워드와 현재 값이 같을 때만 `QUEUED → RUNNING`으로 바꾸는 원자적 조건부 갱신이며, 성공 후 식별자·시각과 payload를 반환한다. CPU를 배정하는 연산이 아니다.
- **CAS(compare-and-swap)**는 현재 값이 예상값과 같을 때만 새 값으로 바꾸는 원자적 연산이다. 비교와 변경 사이에 다른 스레드가 끼어들 수 없다. 다르면 변경하지 않고 실패하며, 호출자는 현재 값을 다시 확인한다. Job 시작 CAS와 마감 실패 표시 CAS는 같은 연산을 서로 다른 목적으로 쓰는 것이다. 둘 다 세대·식별·상태·기존 플래그의 일관성을 유지해야 한다(상세 레이아웃은 LLD-008).
- **QUEUED**는 수락되었지만 Job 처리를 아직 시작하지 않은 레코드, **RUNNING**은 워커가 Job 시작을 확정했고 아직 종료하지 않은 레코드다. BPF 실행 큐 소속이나 현재 CPU 실행 상태를 뜻하지 않는다. 선점·스로틀·Job 중 블로킹에도 RUNNING은 유지된다.
- **생명주기와 마감 결과는 별개다.** 미종료 상태는 QUEUED·RUNNING, 종료 상태는 COMPLETED·DISCARDED·CANCELLED·ABANDONED다. MISSED는 종료 상태가 아니라 별도 플래그이므로 `RUNNING + MISSED`, `COMPLETED + MISSED`가 가능하다. 미스 감지만으로 Job을 종료하지 않는다.
- 그림의 두 병렬 흐름은 워커의 실행 단계와 무관하게 감시함을 나타낸다. DeadlineMonitor는 TIMPANI-N 사용자 공간의 별도 스레드이며, QUEUED 상태에서 워커가 한 번도 실행되지 않았어도 마감 경과를 감지한다. CAS 성공은 상세 보고 전달 성공을 뜻하지 않는다. 늦은 종료·정리 경로에서도 MISSED를 설정할 수 있으며, 감시·종료 전이의 상세 경합 규칙은 HLD-008·LLD-008을 따른다.
- 깨움은 사라지지 않는다. 잠들기 직전 Event가 들어와도 깨움 번호(`counter`)가 이미 올라 있다.
- 깨움 번호는 활성화·비활성화·닫기 때도 오르므로, 깨어난 워커는 큐를 다시 확인하고 없으면 다시 잠든다.
- **큐 레코드 128 B, 깊이 8, 인라인 데이터 64 B** (승인된 P1 빌드 값이며 측정 뒤에 바뀔 수 있다, DDR-008 D-25). 앱은 `t_arr`, `payload`, `len`을 넘기고, `libtimpani_evt`가 `(gen, seq)`, 절대 마감, QUEUED를 채운다.
- **거절 코드:** `E_INACTIVE`(연결 비활성), `E_FULL`(큐 가득 참), `E_INVAL`(잘못된 입력). 거절된 입력은 Event가 아니다.
- `E_FULL`은 수락 전의 거절이며 넘침으로 계수한다. 가득 찬 큐도 수락된 Event는 버리지 않는다.
- **DeadlineMonitor**는 완료를 기다리지 않고 수락한 순간부터 대기·실행·선점·스로틀·유휴 상태를 모두 감시한다.
- 실패는 Job당 한 번 계수하며 자동 취소하지 않는다. 완료 시각 읽기와 상태 기록의 경합 규칙은 해석 확인 대상이다(DDR-008 D-20 규칙 6, REQ-008 OI-20).

**절대 마감 타이머 대안(미선택):** 위 그림과 현 설계 기준은 주기 스캔이다. 논의한 다른 방식은 고정된 $t_{dl}=t_{arr}+D$에 절대 타이머를 맞추고 만료 처리에서 같은 `(gen, seq)`의 미종료 여부를 확인하는 것이다. 최소 힙과 가장 이른 마감용 타이머 하나로도 구성할 수 있지만, 더 이른 Event 게시 때의 통지·재설정 경합이 추가로 필요하다. 타이머 만료 시각과 감시 스레드가 실제 실행되는 시각은 다르며, 현 경계 조건은 $now>t_{dl}$이다. $t_{dl}$ 이후에 끝난 Job은 만료 확인 전이라도 종료 경로에서 미스로 기록해야 한다. 타이머도 OI-20의 완료 시각·상태 게시 경합을 해결하지 않으므로, 기존 주기 스캔을 대체하는 결정이나 지연 보장으로 취급하지 않는다(DDR-008 D-20·F-10, REQ-008 OI-22).

## 5. CPU 예산과 수용 판정

### 5.1 예산 보충 규칙

기본 조건: $0<C_i\le D_i\le MIT_i$이고, P1에서는 $T_s = MIT_i$ = `period`다(DDR-008 D-29). TIMPANI-O가 앞의 조건을 검사한다(SRS-008 FR-O-003).

- 활성화 시 이전 보충 윈도우가 끝났으면(허용 오차 `tol` 포함) 예산을 $C$로 보충하고 새 윈도우를 연다.
- **예산 소진과 스로틀은 다르다.** 정확히 소진하고 잠들면 스로틀하지 않는다. 잔여 예산이 0인데 계속 실행 가능하거나, 깨어날 때 활성화 보충을 적용해도 예산이 0이면 추가 실행 전에 스로틀한다. `done()`만으로는 수면을 뜻하지 않는다. `BUDGET_EXCEED`는 실제 스로틀 진입당 한 번 발행하며 양의 초과 실행을 뜻하지 않는다(SRS-008 FR-B-013).
- 스로틀된 서버는 기존 윈도우 끝 이후 보충되며, 승격 시 실행 큐 **맨 뒤**로 간다.
- 스로틀 상태가 아닌 활성 서버는 윈도우 종료만으로 예산 보충되지 않으며, Job이 바뀌는 것도 예산 보충 계기가 아니다.
- 보충과 승격은 BPF가 수행한다.
- 다른 스케줄러 활동 없이도 이미 스로틀된 서버를 제때 승격할 수 있도록, TIMPANI-N의 Replenisher 스레드는 보충 시각에 BPF 프로그램 `timpani_replenish_kick`을 실행해 배정 CPU를 kick한다(DDR-008 D-07). 예산 상태는 직접 변경하지 않는다.

### 5.2 수용 판정: 충분조건

P1의 수용 판정은 TIMPANI-O의 CPU별 이용률 상한과 파라미터 검사다(DDR-008 §2.0, D-09). 아래 식은 DDR-008 D-09의 조건 (3), 즉 FIFO 블로킹 합을 넣은 마감 조건이다. 이는 P2이며(DDR-008 D-26, SRS-008 §1.6 FR-O-013 식 1) 코드는 계산하지 않는다. 충분조건이며 증명이 아니다: 만족하면 전제와 측정값이 성립하는 범위에서 마감이 지켜지고, 불만족이 곧 실패는 아니다.
왼쪽 네 항의 합은 $D_i$ 이하여야 하고, 함께 $D_i \le MIT_i$, $T_s \le MIT_i$가 성립해야 한다.

$$
C_i + B_{tt}(k,D_i) + L_{del\_max} + \sum_{j \ne i}\left(C_j + \delta_{ovr}\right) \le D_i
$$

| 항 | 의미 |
|:--|:--|
| $C_i$ | 검사 대상 L2 $i$의 $C$. 보충 윈도우마다 부여하는 서버 예산과 같다 |
| $B_{tt}(k,D_i)$ | 배정 CPU $k$에서 길이 $D_i$인 구간 안의 TT 최대 점유 시간 |
| $L_{del\_max}$ | 전달 및 깨움 지연, $L_{post}$와 깨움 지연의 합. $L_{post}$ 상한은 게시자 스레드가 기준 게시자 구성일 때 성립한다(A-10) *(초기 검증 후보 100 µs = 50 + 50 µs. 전체는 직접 측정: [REQ-008 TIM-011](REQ-008-event-driven-workload-support.md#46-정량-타이밍-요구사항-tim))* |
| $\sum_{j \ne i}(C_j+\delta_{ovr})$ | 같은 CPU의 다른 L2 $j$가 FIFO에서 먼저 실행할 양의 합 |
| $\delta_{ovr}$ | 예산을 넘겨 실행할 수 있는 양, 틱 해상도 때문 *(후보: HZ=1000 기준 1 ms, nohz_full CPU는 틱 재시작 지연을 더해 측정)* |

가정(D-09): TT는 선언된 범위 안에서 실행하고 입력은 MIT를 지키며 도달 직후 게시한다. Job 내부에서 블로킹하지 않고 워커는 **다음 도달 전에 실제로 잠든다**. 활성화부터 그 수면까지의 차감 시간(대기 진입 비용 포함)은 $C_i$ 이하이며, `tol`은 활성화 지터를 덮는다. 지연과 초과 실행 상한은 측정으로 확인하고 게시자 스레드는 기준 게시자 구성을 만족해야 한다(A-10).

**기준 게시자 구성:** 도달 시각 기록부터 게시 호출 반환까지 게시자 스레드가 다른 스레드에 선점되지 않는 구성이다 *(후보: 유휴이거나 전용인 CPU에 고정한 실시간 정책 스레드, 제안, 측정으로 확정)*. TIMPANI는 게시자 스레드의 정책을 관리하지 않으며 배포의 책임이다(D-24).

코드는 CPU별 이용률을 검사하고 CPU당 L2 태스크를 최대 16개까지 허용한다. 최소 Gap은 경고만 낸다(DDR-008 §2.0, D-09).

새 앱을 추가하면 그 CPU의 모든 L2를 다시 검사한다. P1에서 TT와의 공존은 조건부 보장이며, 슬롯 종료 강제는 P2다.

### 5.3 TT 없는 CPU에서의 CBS 실행: P1 필수

- TT가 없는 CPU에서는 $B_{tt}=0$이고, CBS 실행·서버별 예산 보충·마감 감시가 **TT 슬롯 신호 없이** 동작해야 한다(CBS-007).
- CBS 집행은 hyperperiod 값을 쓰지 않는다(P1 검증 대상). MIT의 최소공배수나 임의 기본값으로 TT hyperperiod를 만들지 않는다(D-22).
- L2 전용 노드의 `hyperperiod_us`는 CBS 실행 파라미터가 아니다. SRS-008 FR-O-015는 0이 아닌 정의 값을 요구하지만, 코드는 TT 태스크가 없는 노드에 0을 쓴다(선행 버그, REQ-008 §10 항목 16). 0 허용 여부와 갱신 시점은 미결이다(OI-25).
- DDR-011 Phase 0은 고정 E/H에서 L1 TT 갱신만 다루므로, CBS 갱신과 TT 없는 테이블의 표현·전환은 [DDR-011 Phase 1](DDR-011-runtime-table-update.md#10-이관과-검토-게이트)에서 함께 정한다.

### 5.4 C와 MIT 정하기

- 측정 최댓값은 최악 실행 시간의 증명이 아니므로 $C$를 선언할 때 실행 시간 산포에 대비한 여유를 권고한다(DDR-008 §3.4, [HLD-008 §8.2](HLD-008-event-driven-workload-support.md#82-새로운-종류의-event를-올리는-절차)). 대기에서 깨어난 뒤의 `wait()` 복귀 경로, 처리, `done()`, 다음 실제 수면까지의 on-CPU 비용(시스템 콜 포함)을 측정한다.
- P1에서 C를 재는 방법(`budget_used_us`가 앱에 드러나지 않으므로 Job당 CPU 시간)은 [GUIDE-008](GUIDE-008-event-driven-app-developer-guide.md) 4장 3단계에 있다. C를 바꾸면 워크로드는 수용 판정을 다시 받는다.
- 스로틀은 $C$ 과소 추정만의 증거가 아니다. 다음 도달 전에 잠들지 못한 경우나 열린 윈도우에서 예산을 이월한 경우도 살펴본다. CBS는 CPU 간섭을 제한하지만 공유 자원과 데이터는 격리하지 않는다(HLD-008 §8.2).
- MIT는 실제 송신원의 $t_{arr}$ 차로 후보를 정하며, 관측한 최소 간격이 미래 입력의 하한이라는 보장은 없다.

## 6. P1과 P2

> **한 줄 요약:** "마감을 놓쳤는가"를 **관측**하는 것이 P1, "왜 놓쳤고 누구에게 어떤 조치를 할 것인가"를 **강화**하는 것이 P2다.

| P1: 기본 Event-Driven 실행 환경 | P2: 시간 격리·진단 강화 |
|:--|:--|
| 공통 Event/Job 정의, 한 Event당 한 Job | TT 슬롯 범위·종료 강제·미완료 TT 처리, EDF 순서·정밀 수용 판정 |
| 공통 큐·식별자·도달 시각·명시적 시작/종료 | TT 초과 시 다음 TT·CBS 보호 검증 |
| 큐·통지·재등록·재시작의 일관성 | TT/CBS 기록을 엮은 마감 실패 원인 분류 |
| 같은 L2 워커의 CBS 예산 관리와 Event/Job 관리 책임 구분·바운드된 예산 보충·CPU 배치(배정 CPU의 허용 CPU 확인 포함)·TT 없는 CPU 실행 | 피해 태스크와 원인 태스크 구분·원인별 복구 |
| 도달 기준 마감 감지·계수·기본 보고, 최소 폴트 분류(DMISS·BUDGET_EXCEED·MIT_VIOLATION), source별 누적 계수 | Job 기록, Job 로그, 트레이스 채널, 정량 상한과 그 측정. 자동 분석·지능형 진단 방식 검토 |

- P1은 실제 스로틀 진입을 `BUDGET_EXCEED`로 보고한다. 이 보고도 DMISS 보고도 마감 실패의 원인을 확정하지 않는다. 마감 감지 시점의 표식(`THROTTLED`, `NOT_STARTED` 등), 원인 분류, 원인별 복구는 P2다(DDR-008 D-26). 보고는 종류, 식별자, 개수를 싣는다(DDR-008 D-29).
- TT 종료 강제와 원인 분석 없이도 P1은 완료될 수 있으나, 강한 격리·결정론은 P2 검증 전에는 주장하지 않는다.
- P1/P2 구분은 DDR-008 D-26이다(Project Leader 결정, 2026-12-07과 2026-12-09). 단계는 범위를 말할 뿐 무엇이 구현·검증되었는지는 말하지 않는다. 그것은 STATUS-008에 있다.
- EDF·다중 source·큰 데이터 같은 후속 항목의 일정은 이 구분으로 승인된 것이 아니다.

### P1의 제한 사항

| 항목 | 제한 |
|:--|:--|
| 게시자·소비 워커 | source당 하나씩. 다중 게시자는 후속 |
| 데이터 | 64바이트 이하 인라인 데이터만. 외부 데이터의 수명·해제 계약 없음 |
| 보안 | SHM 쓰기 권한이 있는 프로세스는 신뢰한다. source별 격리 없음 |
| TIMPANI-N 중단과 재시작 | TIMPANI-N이 중단된 동안에는 마감을 감지하지 않는다(기록된 P1 제한, DDR-008 D-26). 옛 `/timpani_evt`는 다음 시작 때 닫기 sweep 없이 지워지므로 그 열린 Job은 판정되지 않는다(P1, 미결: STATUS-008 §4). 정상 종료 뒤에는 옛 슬롯이 비활성이다. 강제 종료 뒤에는 옛 슬롯이 활성으로 남아 게시는 수락되지만 감시되지 않는다. 프로세스는 `timpani_evt_init()`을 부를 때에만 새 객체로 옮긴다([3절](#event-경로에서-timpani-n의-역할)) |
| 워커 종료 | 감지하지 않는다(기록된 P1 제한, DDR-008 D-26). 재시작한 워커는 다음에 테이블을 적용할 때에만 다시 바인딩된다 |
| CPU에 혼자 있는 CBS 태스크의 예산 초과 | 기본 빌드(`TIMPANI_SCX_ENQ_LAST` OFF)에서 CPU에 혼자 있는 CBS 태스크는 깨어날 때마다 많아야 한 번 스로틀되고 예산보다 많은 CPU를 쓸 수 있다(이슈 #84, P1, 미결: STATUS-008 §4) |
| 수명주기 경계 | 게시자 사망·활성화 전 `E_INACTIVE`·재등록 경계 계수는 LLD 제한을 따른다 |
| 타이밍 수치 | 감지 2 ms·보고 200 ms·스캔 1 ms·전달 및 깨움 지연 100 µs·우선순위 97 *(모두 후보)* |

## 7. 예제와 검증

두 예제는 입력 방식만 다르고 **같은 Event/Job 계약**을 쓴다.

| 구분 | FCW (전방 충돌 경고) | `evttask` (SOME/IP 없음) |
|:--|:--|:--|
| 입력 | SOME/IP 레이더 경보 | 타이머로 도는 게시자 스레드. Unix datagram source는 설계만 있고 구현되지 않았다(GUIDE-008 9장) |
| 연결 | vsomeip 수신 핸들러에서 게시(post) | 게시자 스레드에서 게시(post) |

- **FCW 도달 시각:** 콜백 직후, 잠금·메시지 해석 전에 기록한다. 콜백 스레드가 여럿이면 도달 순서를 보장하지 못하므로 하나인지 본다(H-8).
- **FCW 시작값:** C=2 ms, D=5 ms, MIT=18 ms *(후보)*. MIT 18 ms는 시작값이며 HLD-008 §8.4의 산정(§8.2 기준 적용)대로면 17 ms 이하다.
- 최종 MIT는 정상 구동에서 잰 도달 간격의 최솟값보다 작게 확정한다(HLD-008 §8.4). MIT를 낮추면 T_s도 낮추고 수용 조건을 다시 본다.
- `scripts/mock_pullpiri.yaml`에서 FCW 소비자의 period는 18 ms다. FCW 설정의 승인은 미결이다(H-15).
- **배치 구성 3가지** (HLD-008 §8): 격리 CPU별 수용·실행, 같은 CPU의 수용 가능 조합(D 6 ms, 센서 C 500 µs, 계산값 5.6 ms *(검증 전)*), 두 번째 L2의 **거부**. 거부에는 마감 조건이 필요한데, 코드는 이 조건을 계산하지 않는다(GUIDE-008 9장).
- Radar L1 → Event → FCW L2는 P1 예제다(TT/CBS 이중 모드 전환 아님). E2E 마감은 DDR-009 대상이며 정본이 없다.
- 표준 블로킹 대기만으로는 Event/Job 관리에 필요한 정보가 제공되지 않는다. 명시적 Event 연결이 없으면 같은 워커의 CBS 예산 관리·실행 구간 관측은 유지되지만 Event별 마감 검증은 할 수 없다(MOD-011).

### 검증

실행 가이드가 경우(예: EVT-NORMAL, EVT-DMISS)를 명령과 기대 로그 줄과 함께 정의한다. 인수 기준별로 무엇을 보였는지는 STATUS-008 §3에 있다. 타깃 검증 도구는 장치에서 한 실행을 자동으로 검사한다.

### 관측

P1의 관측은 `/timpani_evt`에 있는 source별 누적 계수와 TIMPANI-N·TIMPANI-O의 로그 줄이다. 계수 내보내기, Job 기록, 실행 구간 기록, 트레이스 채널은 P2다(DDR-008 D-26, SRS-008 §1.6).

### 실행 환경 주의 사항

- 실제 검증에는 Linux, sched_ext/PREEMPT_RT 설정, 권한이 필요하다. 문제 시 PID/TID, 프로세스 구성, cgroup, online CPU, 호스트·컨테이너를 확인하고 배포와 스케줄러 책임을 구분한다.
- 같은 시각 관측만으로 원인을 증명하지 않으며, `dl_server` 등의 간섭은 대상 시스템에서 측정한다.
- 어떤 스레드도 affinity를 `cpuset.cpus.effective` 밖으로 옮길 수 없다(D-24).

## 8. 미결 항목의 위치

이전 초안의 리뷰 결정 목록은 지웠다. 그 뒤 내려진 결정은 DDR-008 D-25~D-29다. 미결 항목은 각각 한 곳에 있다:

- 미결인 P1 작업과 알려진 문제: STATUS-008 §4.
- 미결 설계 항목: REQ-008(OI-xx), HLD-008(H-xx), LLD-008 §12(L-xx), DDR-008 §3.3과 §3.4.
- 앱을 바꿀 수 있는 미결 항목: GUIDE-008 12장.
