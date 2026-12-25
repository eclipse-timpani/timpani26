<!--
SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
SPDX-License-Identifier: MIT
-->

# REQ-013: Deadline Miss Monitor 요구사항 정의서

**날짜:** 2026-12-25
**버전:** 0.1
**상태:** Draft — 검토용 설계 제안이다. [Current] 표시가 붙은 문장을 제외하면, 이 문서의 어떤 내용도 구현되어 있지 않다.
**작성:** Human + AI
**관련 이슈:** [Issue #59](https://github.com/eclipse-timpani/timpani26/issues/59)
**관련 문서:** [SRS-000](SRS-000-timpani-system.md), [REQ-008](REQ-008-event-driven-workload-support.md), [SRS-008](SRS-008-event-driven-workload-support.md), [DDR-008](DDR-008-event-driven-workload-support.md), [STATUS-008](STATUS-008-event-driven-workload-support.md), [REQ-009](REQ-009-data-driven-workload.md), [SRS-009](SRS-009-data-driven-workload.md), [DDR-009](DDR-009-data-driven-workload.md), [LLD-009](LLD-009-data-driven-workload.md), [REQ-011](REQ-011-runtime-table-update.md), [DDR-011](DDR-011-runtime-table-update.md), [HLD-011](HLD-011-runtime-table-update.md), [LLD-011](LLD-011-runtime-table-update.md), [DDR-012](DDR-012-fault-management.md), [DDR-005](DDR-005-sched-ext-bpf-scheduler.md), [DDR-006](DDR-006-communication-architecture.md), [DDR-007](DDR-007-tt-cbs-integrated-scheduling.md)
**하위 문서:** [SRS-013](SRS-013-deadline-miss-monitor.md) (소프트웨어 요구사항), [DDR-013](DDR-013-deadline-miss-monitor.md) (설계 결정), [HLD-013](HLD-013-deadline-miss-monitor.md) (상위 설계), [LLD-013](LLD-013-deadline-miss-monitor.md) (상세 설계)

> **이 문서의 역할.** 이 문서는 기능 013 Deadline Miss Monitor의 요구사항 정의서(REQ)다. TIMPANI가 마감 실패를 감지·계수·보고하기 위해 무엇을 해야 하는지(SHALL)와 그 이유를 밝힌다. 기록 레이아웃, 저장 순서, 알고리즘은 이 문서에 없다. SRS-013이 요구사항을 컴포넌트에 할당하고, DDR-013이 결정을 기록하며, HLD-013과 LLD-013이 메커니즘을 제시한다.
>
> **키워드 규약:** **SHALL** = 필수, **SHOULD** = 권장, **MAY** = 선택. **단위 규약:** 모든 시간 값은 단위를 명기한다. 측정되지 않았고 승인되지 않은 수치는 (candidate)로 표시한다.

## 0. 읽기 안내

### 0.1 Phase

| Phase | 이 문서에서의 의미 |
|:--|:--|
| **P1** | 기본 동작: 현재 코드에서 실행되는 모든 Job 클래스에 대해 마감 실패를 감지·계수·보고한다. |
| **P1\*** | P1에 기본 부분, P2에 나머지 부분(상한, 측정)을 가진 항목. 각 `P1*` 항목의 구분은 §8.1에 있다. |
| **P2** | 그 밖의 모든 것: 원인, 세부 정보, 반응, 측정으로 입증한 상한, 시계 스텝, 체인 마감. |

이는 REQ-008 §0.1과 DDR-008 D-26의 P1 / P2 의미와 같다. Phase는 범위이며 상태가 아니다. 무엇이 범위에 드는지를 말할 뿐, 무엇이 구현되었는지나 타깃에서 확인되었는지를 말하지 않는다.

### 0.2 표시

| 표시 | 의미 |
|:--|:--|
| **[Current]** | `a912c6b` 시점의 `develop_1.0` 코드가 현재 이렇게 동작한다. |
| **(proposal)** | 구현 전에 프로젝트 리더의 승인이 필요하다(새 공유 메모리 객체, 라이브러리 내부, Timer Master 릴리스 경로, BPF, TIMPANI-N 클래스에 추가되는 공개 메서드). |
| **(candidate)** | 측정되지 않았고 승인되지 않은 수치. |
| **(open)** | 결정되지 않음. §11에 나열한다. |

TIMPANI 코드에 관한 문장에 [Current] 표시가 없으면, 그 문장은 코드가 아니라 제안하는 설계를 기술한다.

### 0.3 ID와 용어 규칙

- 이 문서의 요구사항 ID는 `REQ-013-<GRP>-NNN` 형식이며, 그룹은 MOD, DET, TT, EVT, CHN, CLK, RPT, RTU, NFR, OBS다. 수용 기준은 `AC-013-NN`, 미결 항목은 `OI-DM-NN`, DDR-013의 결정은 `D-DM-NN`이다. ID는 항상 전체를 쓰며 번호를 다시 매기지 않는다.
- 다른 문서 세트의 ID는 항상 그 문서와 함께 쓴다. 예: "DDR-008 D-20", "REQ-008 OI-22", "REQ-011 F-052".
- "Job"은 TT와 Event에만 쓴다. 이 문서의 Job은 REQ-008 §2.2의 Job을 TT로 일반화한 것이다. 009에는 "체인 인스턴스"라는 말을 쓴다.
- "TT 마감 소스", "EVT 마감 소스", "체인 마감 소스"는 모니터에서 한 클래스의 기록을 읽는 부분을 가리킨다.
- "TT 게시 세대"는 `/timpani_ttsched`의 세대 워드다. "등록 세대(`gen`)"는 008의 용어다. 규칙에서는 "세대"라는 말을 단독으로 쓰지 않는다.
- "Timer Master"는 컴포넌트이고, `TimerMaster`는 코드상의 이름일 뿐이다. 그 밖의 고정 이름은 TIMPANI-N, TIMPANI-O, DeadlineMonitor, FaultMonitor다.

## 1. 목적과 범위

TIMPANI는 마감 실패를 일부만 감지한다 [Current] (§3.1). 이 문서는 TIMPANI-N에 두는 하나의 Deadline Miss Monitor에 대한 요구사항을 정의한다. 이 모니터는 하나의 공통 모델(§2) 위에서 모든 Job 클래스의 마감 실패(DMISS)를 감지·계수·보고한다. 이 문서는 이슈 #59의 요구사항 기준선이다. 가장 가까운 시스템 요구사항은 SRS-000 REQ-FUN-008과 SRS-000 REQ-FUN-014다. SRS-000에는 공통 모니터에 대한 행이 아직 없다. 그래서 §4의 요구사항은 DDR-013의 결정이나 기존 문서를 근거로 든다. 빠진 행은 영향 목록(DDR-013 §6)에 있다.

### 1.1 범위 내

- 공통 모델: Job, 기준 시각, 절대 마감 `t_dl`, 종료, 판정 규칙, 마감 소스(§2).
- TT (L1): TT 릴리스 하나하나가 Job이다. 만료와 늦은 종료를 감지·계수·보고한다. 종료되지 않는 Job은 `t_dl`에 감지한다.
- Event-driven (L2, 008): 감시는 008의 규칙과 기록을 그대로 쓴다. 같은 모니터 스레드가 Event 기록을 스캔한다.
- Data-driven (009): P1에서 L1 Pipeline Task는 TT 태스크로 감시한다. 체인 마감 소스가 필요로 하는 입력은 P2를 위해 명시한다.
- 판정의 시간 기준, 기존 DMISS 규칙을 통한 계수와 보고, 테이블 갱신(011)에 걸친 동작, 그리고 모니터가 무엇을 판정했고 무엇을 판정하지 못했는지 보여 주는 카운터.

### 1.2 범위 외

| 항목 | 이유 / 처리 |
|:--|:--|
| 마감 실패의 원인, 반응과 복구 | 모니터는 감지하고 세기만 한다. 원인과 반응은 DDR-008 D-23과 DDR-012 §4.4의 P2 맥락이다. |
| 종료되지 않은 TT Job에 대한 정책(중지, 건너뛰기, 계속) | DDR-007 §4.3.1(P2)에 그대로 둔다. 이 문서는 계수 규칙만 정한다(REQ-013-TT-003). |
| TT 마감의 재정의 | Timer Master는 릴리스마다 `deadline_ns`를 게시한다 [Current]. 이 설계는 그 값을 `t_dl`로 받아들이며 다시 정의하지 않는다. 그 값의 기준점은 (open)이다(OI-DM-14). |
| L1 Pipeline Task의 릴리스 누락 | 009 Phase 2의 `DATA_TIMEOUT`과 backlog 주제이며, 이 설계의 마감 실패가 아니다. |
| CBS 예산 집행, BUDGET_EXCEED, MIT 위반 | 008에 속하며 바뀌지 않는다. |
| protobuf 변경, 011 객체나 공개 함수나 009 객체의 변경 | P1에서는 §6의 제약에 따라 제외한다. |

## 2. 용어와 모델

이 절은 모든 Job 클래스의 공통 모델이다. 특정 기록이나 메커니즘에 의존하지 않는다. REQ-008 §2의 용어는 뜻이 그대로다.

### 2.1 용어

| 용어 | 정의 |
|:--|:--|
| **Job** | 마감이 하나인 작업 단위 하나. TT에서는 TT 릴리스 하나다. Event에서는 REQ-008 §2.2의 Job(수락된 Event 하나)이다. |
| **체인 인스턴스** | 009 Pipeline이 Source에서 Sink까지 한 번 실행되는 것. 여기에는 "Job"이라는 말을 쓰지 않는다. |
| **기준 시각** | Job의 마감을 세기 시작하는 시각. |
| **절대 마감 `t_dl`** | `t_dl` = 기준 시각 + D. D는 태스크의 상대 마감이다. |
| **종료, 종료 시각 `t_end`** | Job을 닫는 사건과 그 시각. Job의 종료는 많아야 하나다. "종료되었다"의 뜻은 클래스별로 정의한다(§2.2). |
| **MISSED, 마감 실패(DMISS)** | MISSED는 Job이 마감을 지키지 못했다는 판정이다(§2.2). 마감 실패(DMISS)는 세고 보고하는 단위로서의 MISSED Job 하나다. |
| **판정 없이 닫음** | 모니터가 판정할 수 없는 TT Job의 결과. 전용 카운터가 있으며 결코 DMISS로 보고하지 않는다(§2.3). |
| **마감 소스** | 모니터에서 한 클래스의 기록이 어디에 있고 어떻게 읽는지를 알며, 그 기록에 판정 규칙을 적용하는 부분: TT 마감 소스, EVT 마감 소스, 체인 마감 소스. |
| **모니터 코어** | 모니터에서 주기 스캔을 실행하고 스캔마다 각 마감 소스를 호출하는 부분. |
| **TT 게시 세대** | `/timpani_ttsched`의 세대 워드. TT 테이블을 게시할 때마다 바뀐다 [Current]. |

### 2.2 공통 모델

- **Job.** 각 Job은 식별자, 기준 시각, 절대 마감 `t_dl` = 기준 시각 + D를 가지며, 종료 시각 `t_end`가 딸린 종료를 많아야 하나 가진다.
- **고정된 마감.** `t_dl`은 Job이 만들어질 때 정해진다. 늦은 릴리스, 늦은 시작, 선점, 스로틀이 있어도 옮겨지지 않는다.
- **판정 규칙.** Job은 시각 `now > t_dl`(엄격한 초과)에 아직 열려 있거나, `t_end > t_dl`로 종료되었으면 MISSED다. `t_end <= t_dl`로 종료된 Job은 MISSED가 아니다.
- **"종료되었다"의 의미.** TT에서는 Job의 종료(완료)다. Event에서는 REQ-008 §2.5와 SRS-008 FR-N-028이 말하는 대로, REQ-008 §2.3의 종료 상태 중 어느 것이든 해당한다.
- **일관성.** 판정과 기록된 종료 시각은 결코 어긋나지 않는다. `t_end <= t_dl`이 기록된 Job은 결코 마감 실패로 세지 않는다. 클래스마다 이를 위한 자체 메커니즘이 있다(Event: DDR-008 D-20 규칙 6; TT: D-DM-06).
- **한 번.** MISSED는 Job마다 한 번 결정한다. 판정 뒤에 도착한 종료는 다시 세지 않는다.
- **MISSED에 이르는 두 경로.** 만료: 마감이 지났는데 Job이 열려 있다(큐에 있음, 실행 중, 블록됨, 시작한 적 없음, 또는 워커가 사라짐). 늦은 종료: `t_end > t_dl`. 둘 다 마감 실패(DMISS) 한 건이다. P1은 보고에서 둘을 구분하지 않는다. 노드 로그는 둘을 따로 센다.
- **감지와 계수만.** 모니터는 워크로드에 아무 조치도 하지 않는다. 보고 규칙과 Pullpiri의 FaultAction 경로는 바뀌지 않는다(REQ-011 F-010; DDR-008 D-20 규칙 8과 DDR-008 D-26; DDR-008 D-23과 DDR-012 §4.4는 P2 맥락이다).

### 2.3 마감 소스

모니터 코어는 스캔마다 각 마감 소스를 호출한다. 각 마감 소스는 자기 클래스의 기록에 §2.2의 판정 규칙을 적용한다. 클래스들이 공통으로 가지는 것은 이 모델이며, 하나의 물리적 기록이 아니다(D-DM-01).

| 마감 소스 | Job | 기준 시각 | `t_dl`의 시계 | 기록 | Phase |
|:--|:--|:--|:--|:--|:--|
| TT | TT 릴리스 하나 | Timer Master가 `t_dl`을 계산할 때 기준으로 삼는 시각([Current]: 계획된 슬롯 시작) | `CLOCK_TAI` | 신규: TT 릴리스 로그 + TT 완료 객체 | P1 (proposal) |
| EVT | 수락된 Event 하나(008) | 도달 `t_arr` | `CLOCK_MONOTONIC` | `/timpani_evt` [Current] | P1, 구현된 그대로 |
| 체인 | 체인 인스턴스 하나(009) | (open) | 체인이 노드를 넘을 때는 `CLOCK_TAI` | 009가 아직 정의하지 않음 | P2, 계약만 |

TT Job의 식별자는 (릴리스의 TT 게시 세대, 태스크 인덱스, 릴리스 카운터)다(D-DM-04). Event Job의 식별자는 REQ-008 §2.2의 `(gen, seq)`다.

판정 없이 닫음은 TT 마감 소스에만 적용된다. 모니터가 판정할 수 없는 TT Job(판정 전에 기록이 덮어쓰였거나, 종료가 "진행 중"으로 남았거나, 테이블 갱신으로 태스크가 제거된 경우)은 전용 카운터로 세며 결코 DMISS로 보고하지 않는다. Event 기록의 닫기는 SRS-008 FR-N-028과 SRS-008 FR-N-029를 그대로 따른다.

## 3. 현재 상태와 문제

### 3.1 코드 사실

아래 항목은 `a912c6b` 시점의 `develop_1.0` 코드를 기술한다. 각 항목에는 [Current] 표시가 붙어 있으며, 이 표시는 그 항목의 모든 문장에 적용된다.

1. **TT 판정은 종료 시점에만.** [Current] TT 마감 실패는 Job이 종료될 때에만 판정한다. `libttsched`는 다음 `ttsched_wait_*()` 호출에서 마커 시스템 콜(`TIMPANI_TT_COMPLETE_OP`와 `TIMPANI_TT_COMPLETE_BITSET`을 쓴 `futex`, `sample-apps/src/tt_completion.h`)을 보낸다. `sample-apps/src/libttsched.c`에 호출 지점이 세 곳 있으며, 009의 wait 함수 두 개가 여기에 포함된다. BPF 프로그램 `fentry/futex_wake`(`timpani-n/src/bpf/timpani.bpf.c`)는 `bpf_ktime_get_tai_ns()`를 애플리케이션이 되돌려 준 마감과 비교하고, 종료가 늦었을 때에만 `FaultEvent`(`FAULT_DMISS`)를 낸다. 종료되지 않는 TT Job(busy loop, 블록됨, 크래시했거나 exit한 프로세스)은 결코 보고되지 않는다.
2. **마커와 훅.** [Current] 마커의 헤더는 이 마커를 "to be replaced by #59"인 내부 계약이라고 부른다. 훅은 커널 BTF에 `futex_wake`가 있어야 하며, 훅의 본문은 시스템의 모든 `futex_wake()`에서 실행된다.
3. **TT 릴리스 기록.** [Current] Timer Master는 `/timpani_ttsched`에 태스크마다 덮어쓰기만 하는 기록 하나를 게시한다(`releases[idx]`: `version`, `counter`, `deadline_ns`; `sample-apps/src/libttsched.h`, `sample-apps/src/ttsched_shm.h`). `deadline_ns`는 `CLOCK_TAI`다: 계획된 슬롯 시작(`CLOCK_REALTIME`)에 커널 TAI 오프셋과 슬롯의 `deadline_us`를 더한 값이다(`timpani-n/src/timer_master.cpp`). Timer Master가 늦게 깨어나도 이 값은 옮겨지지 않는다. `libttsched`는 이 객체를 읽기 전용으로 매핑한다. 객체는 1296 바이트, 버전 2다.
4. **릴리스 카운터.** [Current] 한 TT 게시 세대 안에서 태스크의 카운터는 릴리스마다 1씩 올라간다. 새 게시 때 레거시 모드는 릴리스 없이 모든 카운터에 1을 더하고 새 태스크의 카운터를 0으로 둔다. Phase 0 모드는 슬롯의 소유자가 바뀔 때 카운터를 0으로 둔다. 유지되는 태스크의 슬롯 인덱스는 두 모드 모두에서 바뀌지 않는다.
5. **초과 실행.** [Current] 라이브러리는 `ttsched_wait_next_period()` 호출마다 자기 카운터의 스냅샷을 새로 뜨고 다음 변화를 기다린다. 그래서 일반 TT 태스크의 이전 Job이 아직 실행 중일 때 게시된 릴리스는 결코 시작되지 않는다. 라이브러리는 wait 호출 뒤의 다음 릴리스를 기다린다. 009 L1 Source는 wait 함수를 호출할 때 이미 게시되어 있는 릴리스를 취득하고, 009의 wait 함수들은 대기 중인 디스패치 토큰 하나를 취득한다. 이런 태스크에서는 그런 릴리스가 늦게 시작될 뿐 건너뛰어지지 않는다. 클라이언트가 테이블 게시를 처리하는 동안 게시된 릴리스도 취득되지 않는다. 이때 wait는 -1을 반환하고 객체는 다시 매핑된다. 레거시 모드에서는 여기에 더해, 게시 때 카운터가 한 번 올라가면서 아직 읽지 않은 릴리스가 낡은(stale) 것이 된다.
6. **두 기준점.** [Current] TIMPANI-O는 TT 슬롯이 주기 시작 + D 전에 끝나도록 배치한다(`timpani-o/src/global_scheduler.cpp`). TIMPANI-N은 `t_dl` = 슬롯 시작 + D를 게시한다. 슬롯이 주기 시작에서 시작하지 않으면 둘은 서로 다르다.
7. **Event-driven (L2, 008).** [Current] `DeadlineMonitor`(`timpani-n/src/deadline_monitor.cpp`)는 스레드 하나이며 `SCHED_FIFO` 97, 주기 1 ms, `CLOCK_MONOTONIC`이다. 스캔마다 `/timpani_evt`에서 이름이 있는 모든 슬롯의 모든 기록에 `timpani_evt_shm_mark_missed()`를 적용한다. 모니터의 루프는 시계 읽기나 수면이 실패하면 종류마다 한 번씩 오류 스트림에 한 줄을 쓴다. `EvtFaultPoller`(주기 100 ms, 자체 스케줄링 정책을 설정하지 않는다)는 슬롯 카운터를 DMISS 보고로 바꾼다. 모니터는 Event 객체만 받으며 Event 런타임만이 모니터를 만든다. TIMPANI-N은 011 Phase 0 모드에서 Event 런타임을 시작하지 않는다(`timpani-n/src/main.cpp`).
8. **Data-driven (009).** [Current] 코드에는 클라이언트 라이브러리 쪽과 샘플 하나만 있다(`sample-apps/src`). `timpani-n/src` 아래의 어떤 파일도 `/timpani_data`를 참조하지 않는다. 체인 기준 시각, Sink 종료 기록, 선언된 종단 간 마감을 싣는 인터페이스는 없다.
9. **보고.** [Current] `FaultMonitor`(`timpani-n/src/fault_monitor.cpp`)는 DMISS를 (워크로드 해시, 태스크 해시)별로 센다. 계수가 `current_limit`보다 크고 그 한도가 0보다 클 때 보고하며, TT와 L2가 함께 쓰는 `DmissReportGate`를 거쳐 워크로드당 한 번 보고한다. `clear_state()`는 테이블을 적용할 때마다 계수, 한도, 게이트를 지운다. FaultInfo 메시지는 Job 식별자, 마감, 종료 시각을 싣지 않는다. TIMPANI-N에서 TIMPANI-O로 가는 메시지는 보고 시각(`timestamp_ns`, 보낼 때 설정됨)을 싣는다. Pullpiri로 가는 메시지에는 시각 필드가 없다.
10. **시계와 스레드.** [Current] TT 릴리스 수면과 `epoch_ns`는 `CLOCK_REALTIME`이다. TT 마감과 BPF 타임스탬프는 `CLOCK_TAI`다. L2 도달과 마감은 `CLOCK_MONOTONIC`이다. 레거시 Timer Master는 슬롯 수면마다 그 전에 TAI 오프셋을 읽는다. Phase 0 상주 스레드는 시작할 때 한 번 읽는다. Timer Master 스레드는 `SCHED_FIFO` 99를, Replenisher는 98을, DeadlineMonitor는 97을 설정한다. 어떤 TIMPANI-N 스레드도 자기 CPU affinity를 설정하지 않는다.

### 3.2 문서 사실

- DDR-008 D-20은 L2 Event에 대해 만료 감지를 결정한다(모니터 스레드, 주기 스캔, Job당 compare-and-swap 한 번). 어느 문서에서나 TT는 BPF의 종료 시각 판정으로 남아 있다. PR #58로 실제 구현된 TT 경로를 기술한 문서는 없다.
- DDR-008 D-25는 L2에 전용 라이브러리와 전용 객체를 준다. `libttsched`와 `/timpani_ttsched`는 "그대로 두며 TT(L1) 전용이다". DDR-008 D-26은 P1을 감지·계수·보고로 정한다. 미스 기록 큐, 플래그, Job 기록, 측정된 상한은 P2다. DDR-008 D-27과 DDR-012 §4.3이 DMISS 보고 단위를 정한다.
- DDR-011 D-P0-05는 011 객체 레이아웃과, 유지되는 태스크의 인덱스와 job 카운터를 보존한다. 그 테스트는 함께 빌드한 TIMPANI-N과 `libttsched`를 쓴다. REQ-011 F-052(011 Phase 2)는 갱신이 영향받지 않는 워크로드의 폴트 감시 상태를 리셋해서는 안 된다고 말한다. 그 처리는 프로젝트 리더의 미결 결정이다(DDR-011 §10).
- 009 문서들은 공통 TT/EVT/DAG 마감 정책과 체인 기준 시각을 이슈 #59에 맡긴다(REQ-009 OI-DD-03, SRS-009, LLD-009 §4.4). 009는 종단 간 마감을 TIMPANI-O의 오프라인 검사로만 정의한다(REQ-009 REQ-DD-010, 009 Phase 1). DDR-009 D-DD-P0-01(승인 대기)은 011 객체를 바꾸지 않고 둔다.
- 이슈 #59에 기록된 결정(2026-11-20): 컴포넌트나 노드 사이에 주고받는 절대 시각은 `CLOCK_TAI`를 쓴다. 애플리케이션이 `CLOCK_TAI`를 읽을 필요는 없다. 변환 메커니즘은 캐시해 둔 노드 전체의 monotonic→TAI 오프셋이다.

### 3.3 문제

- 종료되지 않는 TT Job은 결코 보고되지 않는다 [Current] (§3.1 항목 1). L1 태스크의 hang, 블록, 크래시는 마감 모니터가 필요한 주된 경우다.
- 일반 TT 태스크의 릴리스가 시작되지 않으면 종료가 없으므로, 종료 시점의 판정은 그 릴리스를 결코 보지 못한다 [Current] (§3.1 항목 1과 5).
- TT 판정은 커널 훅과, 자기 헤더가 교체 대상으로 표시한 마커에 의존한다 [Current] (§3.1 항목 2).
- TT와 Event는 규칙이 다른 두 경로로 판정되며, 011 Phase 0 모드에서는 모니터 스레드가 실행되지 않는다 [Current] (§3.1 항목 1과 7). 공통 모델이 없고, TT 경로를 기술한 문서도 없다(§3.2).
- 노드의 어떤 코드도 009의 마감을 감시하지 않는다 [Current] (§3.1 항목 8). 009 문서들은 이 설계를 기다린다(§3.2).

## 4. 요구사항

> 표기: **Phase**는 P1, `P1*`, P2 중 하나다(§0.1). 각 `P1*` 항목의 구분은 §8.1에 있다. **근거**는 요구사항의 출처인 DDR-013의 결정(`D-DM-NN`)이나 기존 문서를 가리킨다. 표시는 §0.2의 표시다. §5의 수용 기준은 자신이 다루는 요구사항을 밝힌다.

### 4.1 모델 (MOD)

| ID | 요구사항 | Phase | 근거 |
|:--|:--|:--|:--|
| **REQ-013-MOD-001** | 모니터가 판정하는 모든 작업 단위는 식별자, 기준 시각, 절대 마감 `t_dl` = 기준 시각 + D를 가지고, 종료 시각 `t_end`가 딸린 종료를 많아야 하나 가지는 Job이어야 한다(SHALL). | P1 | D-DM-01, D-DM-04; REQ-008 §2.2 |
| **REQ-013-MOD-002** | `t_dl`은 Job이 만들어질 때 정해져야 한다(SHALL). 늦은 릴리스, 늦은 시작, 선점, 스로틀이 이를 옮기지 않아야 한다(SHALL). | P1 | D-DM-02; DDR-008 D-20 |
| **REQ-013-MOD-003** | Job은 시각 `now > t_dl`(엄격한 초과)에 아직 열려 있거나 `t_end > t_dl`로 종료되었으면 MISSED여야 한다(SHALL). `t_end <= t_dl`로 종료된 Job은 MISSED가 아니어야 한다(SHALL). "종료되었다"는 §2.2의 클래스별 의미를 가진다. | P1 | D-DM-02 |
| **REQ-013-MOD-004** | MISSED는 Job마다 한 번 결정해야 하며(SHALL), 판정 뒤에 도착한 종료는 다시 세지 않아야 한다(SHALL). 판정과 기록된 종료 시각은 결코 어긋나지 않아야 한다(SHALL). `t_end <= t_dl`이 기록된 Job은 결코 마감 실패로 세지 않는다. | P1 | D-DM-02, D-DM-06; DDR-008 D-20 규칙 6 |
| **REQ-013-MOD-005** | 각 Job 클래스는 자기 마감 소스를 가져야 한다(SHALL). 모든 마감 소스는 REQ-013-MOD-003의 판정 규칙을 적용해야 한다(SHALL). | P1 | D-DM-01, D-DM-03 |
| **REQ-013-MOD-006** | 모니터는 감지하고 세기만 해야 한다(SHALL). 워크로드에 조치를 하지 않아야 한다(SHALL). | P1 | D-DM-10; REQ-011 F-010; DDR-008 D-20 규칙 8 |

### 4.2 감지 (DET)

| ID | 요구사항 | Phase | 근거 |
|:--|:--|:--|:--|
| **REQ-013-DET-001** | 모니터는 Job의 종료를 기다리지 않고 만료를 감지해야 한다(SHALL). 이는 큐에 있거나 실행 중이거나 블록된 Job과, 종료되지 않는 Job에 대해 성립한다. | P1 | D-DM-02, D-DM-03 |
| **REQ-013-DET-002** | 모니터는 `t_dl` 뒤로 스캔 주기 하나에 모니터 스레드의 깨움 지연을 더한 시간 안에 만료를 감지해야 한다(SHALL). 상한은 2 ms (candidate)다. | P1* | D-DM-03; OI-DM-06 |
| **REQ-013-DET-003** | 늦은 종료는 스캔의 해상도가 아니라 종료 타임스탬프 `t_end`로 판정해야 한다(SHALL). | P1 | D-DM-06 |
| **REQ-013-DET-004** | 모니터는 TIMPANI-N의 모든 모드와 노드 구성, 곧 레거시 모드, 011 Phase 0 모드, TT가 없는 노드, Event 객체가 없는 노드에서 실행되어야 한다(SHALL). 011 Phase 0 모드의 모니터 스레드는 (proposal)이다(OI-DM-03). | P1 | D-DM-03 |
| **REQ-013-DET-005** | 모니터가 판정할 수 없는 Job은 판정 없이 닫고 세어야 한다(SHALL). DMISS로 보고하지 않아야 한다(SHALL). | P1 | D-DM-13 |
| **REQ-013-DET-006** | 주기 스캔이 아닌 깨움 전략(가장 이른 마감에 맞춘 타이머)은 REQ-008 OI-22의 타깃 PoC와 설계 검토를 거친 뒤에만 도입해야 한다(SHALL). P1은 주기 스캔을 쓴다. | P2 | D-DM-03; DDR-008 D-20 |

### 4.3 TT Job (TT)

| ID | 요구사항 | Phase | 근거 |
|:--|:--|:--|:--|
| **REQ-013-TT-001** | 각 TT 릴리스는 Job 하나여야 한다(SHALL). | P1 | D-DM-04 |
| **REQ-013-TT-002** | 종료되지 않는 TT Job은 `t_dl`에 MISSED여야 한다(SHALL). | P1 | D-DM-02, D-DM-06 |
| **REQ-013-TT-003** | 태스크의 이전 Job이 초과 실행하여 시작되지 않는 TT 릴리스는 자기 `t_dl`에 MISSED여야 한다(SHALL). 초과 실행의 계수 규칙은 (open)이다(OI-DM-04). | P1 | D-DM-08 |
| **REQ-013-TT-004** | `libttsched`는 Job 종료 시점에 TT Job의 종료를 보고해야 한다(SHALL). 이를 위해 `libttsched`의 공개 함수를 추가하거나 변경하지 않아야 한다(SHALL). 라이브러리 내부의 변경은 (proposal)이다(OI-DM-02). | P1 (proposal) | D-DM-06 |
| **REQ-013-TT-005** | `/timpani_ttsched`의 레이아웃, 크기, 버전, 읽기 전용 매핑은 바뀌지 않아야 한다(SHALL). | P1 | D-DM-06; DDR-011 D-P0-05; DDR-009 D-DD-P0-01 |
| **REQ-013-TT-006** | 각 TT Job의 판정 주체는 많아야 하나여야 한다(SHALL). 판정 주체가 없는 TT Job은 세어야 한다(SHALL). | P1 | D-DM-07 |
| **REQ-013-TT-007** | `fentry/futex_wake` 프로그램과 마커 시스템 콜은 완료 기록을 도입하는 것과 같은 단계에서 제거해야 한다(SHALL). 이렇게 할지, P1 동안 둘을 유지할지의 선택은 (open)이다(OI-DM-05). | P1 (proposal) | D-DM-07 옵션 B |
| **REQ-013-TT-008** | TIMPANI-N은 바인드된 클라이언트가 없는 TT 태스크를 감지해야 한다(SHALL). | P2 | D-DM-07; OI-DM-12 |

### 4.4 Event Job (EVT)

| ID | 요구사항 | Phase | 근거 |
|:--|:--|:--|:--|
| **REQ-013-EVT-001** | Event 마감 감시는 008의 규칙과 기록을 유지해야 한다(SHALL). | P1 | D-DM-01, D-DM-03; DDR-008 D-20; DDR-008 D-25 |
| **REQ-013-EVT-002** | 같은 모니터 스레드가 Event 기록을 스캔해야 한다(SHALL). | P1 | D-DM-03 |

### 4.5 Data-Driven 체인 (CHN)

| ID | 요구사항 | Phase | 근거 |
|:--|:--|:--|:--|
| **REQ-013-CHN-001** | Timer Master가 L1 Pipeline Task에 대해 게시하는 각 릴리스는 TT Job으로 감시해야 한다(SHALL). 이는 P1에서 명세한다. 타깃에서는 009의 TIMPANI-N 쪽이 생긴 뒤에만 확인할 수 있다. | P1 | D-DM-12 (a) 부분 |
| **REQ-013-CHN-002** | 체인의 종단 간 마감은 체인 마감 소스를 통해 감시해야 한다(SHALL). 이는 009 담당자와 함께 정할 사항으로 (open)이다(OI-DM-08). | P2 (open) | D-DM-12 (b) 부분 |
| **REQ-013-CHN-003** | 체인 마감 소스는 TIMPANI-O에서 다음 입력을 받아야 한다(SHALL): 체인 식별자, 체인의 Source와 Sink, 상대 종단 간 마감(protobuf 필드, 승인 필요). 또한 TT 게시 세대를 포함하는 체인 인스턴스 식별자, Sink에서의 `t_end`를 담은 종료 기록, 그리고 체인이 노드를 넘을 때는 `CLOCK_TAI`를 받아야 한다(SHALL). 기준 시각은 009 담당자와 함께 정할 사항으로 (open)이다(OI-DM-08). | P2 (open) | D-DM-12 (b) 부분, D-DM-12 (c) 부분 |
| **REQ-013-CHN-004** | 이 기능은 `/timpani_data`에 필드를 추가하지 않아야 하며(SHALL), 009의 공개 함수를 바꾸지 않아야 한다(SHALL). | P1 | D-DM-12 (d) 부분 |

### 4.6 시간 기준 (CLK)

| ID | 요구사항 | Phase | 근거 |
|:--|:--|:--|:--|
| **REQ-013-CLK-001** | 각 기록은 자신의 `t_dl`이 쓰는 시계로 판정해야 한다(SHALL). | P1 | D-DM-09 |
| **REQ-013-CLK-002** | TT Job은 `CLOCK_TAI`로, Event Job은 `CLOCK_MONOTONIC`으로 판정해야 한다(SHALL). 애플리케이션 코드가 `CLOCK_TAI`를 읽도록 요구하지 않아야 한다(SHALL). | P1 | D-DM-06, D-DM-09; 이슈 #59의 2026-11-20 결정 |
| **REQ-013-CLK-003** | 운용 중의 시계 스텝이나 커널 TAI 오프셋 변경이 잘못된 판정을 내지 않아야 한다(SHALL). | P2 | D-DM-09; OI-DM-07 |
| **REQ-013-CLK-004** | TIMPANI는 동기화 상태와, TIMPANI-O와 노드 사이의 오프셋 일관성을 고려해야 하며(SHALL), 오프셋이 과도하면 폴트를 발생시켜야 한다(SHALL). | P2 | D-DM-09; OI-DM-07 |
| **REQ-013-CLK-005** | 스케줄링 시작 전에 설정된 0이 아닌 커널 TAI 오프셋에서 올바르게 판정해야 한다(SHALL). | P1 | D-DM-09 |

### 4.7 계수와 보고 (RPT)

| ID | 요구사항 | Phase | 근거 |
|:--|:--|:--|:--|
| **REQ-013-RPT-001** | 마감 실패는 태스크별로 세어야 한다(SHALL). DDR-012 §4.3과 DDR-008 D-27의 보고 규칙을 그대로 적용해야 한다(SHALL). | P1 | D-DM-10 |
| **REQ-013-RPT-002** | 만료와 늦은 종료는 둘 다 DMISS로 보고해야 한다(SHALL). P1은 protobuf 메시지를 바꾸지 않아야 한다(SHALL). | P1 | D-DM-10 |
| **REQ-013-RPT-003** | 감지와 보고는 분리해야 한다(SHALL). 감지의 어떤 부분도 블록하지 않아야 한다(SHALL). | P1 | D-DM-10, D-DM-14; DDR-008 D-20 규칙 10 |
| **REQ-013-RPT-004** | 보고는 마감 실패 세부 정보(어느 Job인지, 감지 시각)를 실어야 한다(SHALL). Job 식별자와 Pullpiri로 가는 감지 시각에는 protobuf 변경이 필요하다. | P2 | D-DM-10 |
| **REQ-013-RPT-005** | 모든 마감 실패는 보고 경로가 끊겨 있을 때에도 세어야 한다(SHALL). | P1 | D-DM-10 |

### 4.8 테이블 갱신 (RTU)

| ID | 요구사항 | Phase | 근거 |
|:--|:--|:--|:--|
| **REQ-013-RTU-001** | 테이블 갱신이 태스크를 유지하면, 그 태스크의 열린 Job은 평소대로 정확히 한 번 판정해야 한다(SHALL). | P1 | D-DM-11 |
| **REQ-013-RTU-002** | 테이블 갱신이 태스크를 제거하거나 그 슬롯을 다른 태스크에 주면, 그 태스크의 열린 Job은 판정 없이 닫고 세어야 한다(SHALL). | P1 | D-DM-11 |
| **REQ-013-RTU-003** | 유지되는 워크로드의 보고 계수를 테이블 갱신에 걸쳐 어떻게 다룰지는 REQ-011 F-052에 대한 프로젝트 리더 결정을 따라야 한다(SHALL). 그 결정 전까지 이 항목은 (open)이다(OI-DM-09). | (open) | D-DM-11; REQ-011 F-052 |

### 4.9 비기능 요구사항 (NFR)

| ID | 요구사항 | Phase | 근거 |
|:--|:--|:--|:--|
| **REQ-013-NFR-001** | 모니터의 스캔 경로에는 힙 할당, 락, 블로킹 I/O, gRPC, 로그 출력이 없어야 한다(SHALL). | P1 | D-DM-14; DDR-006 §4 |
| **REQ-013-NFR-002** | 모니터 스레드는 Timer Master와 Replenisher보다 낮은 우선순위의 `SCHED_FIFO`여야 하며(SHALL), 비격리 CPU에서 실행되어야 한다(SHALL). 이 배치를 어떻게 강제할지는 (open)이다(OI-DM-10). | P1 | D-DM-14 |
| **REQ-013-NFR-003** | Timer Master의 릴리스 경로에는 wait-free 저장만 추가되어야 한다(SHALL). 이 추가는 (proposal)이다(OI-DM-03). | P1 (proposal) | D-DM-05, D-DM-14 |
| **REQ-013-NFR-004** | 라이브러리의 종료 쓰기는 블로킹 시스템 콜을 하지 않아야 한다(SHALL). | P1 | D-DM-06, D-DM-14 |
| **REQ-013-NFR-005** | 모니터는 TT 태스크 32개를 다뤄야 하며(SHALL), 스캔 한 번의 비용에는 상한이 있어야 한다(SHALL). | P1* | D-DM-05, D-DM-14; `TIMPANI_MAX_TASKS` = 32 [Current]; OI-DM-06 |

### 4.10 관측성 (OBS)

| ID | 요구사항 | Phase | 근거 |
|:--|:--|:--|:--|
| **REQ-013-OBS-001** | TIMPANI-N은 태스크별 카운터 `released`, `on_time`, `late`, `expired`, `unjudged`, `closed_by_update`, `unbound`와 모니터 카운터 `scans`, `scan_overrun`을 노드 로그에 써야 한다(SHALL). | P1 | D-DM-13 |
| **REQ-013-OBS-002** | 카운터는 노드 로그 밖으로 내보내야 한다(SHALL). | P2 | D-DM-13 |

## 5. 수용 기준

### 5.1 기준

"확인 위치"는 기준을 어디에서 확인할지를 말한다: 호스트 테스트, 타깃, 또는 둘 다. 이는 계획이며 결과가 아니다.

| ID | 기준 | 다루는 요구사항 | Phase | 확인 위치 (호스트 테스트 / 타깃) |
|:--|:--|:--|:--|:--|
| **AC-013-01** | 종료되지 않는 일반 TT Job(busy loop, 블록됨)은 릴리스마다 마감 실패 1건을 낸다. 계수가 `max_dmiss`를 넘으면 워크로드당 DMISS 보고 1건을 보낸다. | REQ-013-TT-001, REQ-013-TT-002, REQ-013-DET-001, REQ-013-RPT-001, REQ-013-RPT-002 | P1 | 호스트 테스트, 타깃 |
| **AC-013-02** | `t_dl` 뒤의 종료는 정확히 마감 실패 1건을 낸다. | REQ-013-MOD-003, REQ-013-DET-003, REQ-013-TT-004 | P1 | 호스트 테스트, 타깃 |
| **AC-013-03** | 만료 판정 뒤에 도착한 종료는 다시 세지 않는다. | REQ-013-MOD-004 | P1 | 호스트 테스트 |
| **AC-013-04** | 정시에 종료되는 Job은 마감 실패가 0건이다. `t_dl`에 가까운 종료도 포함한다. | REQ-013-MOD-003, REQ-013-MOD-004, REQ-013-DET-003 | P1 | 호스트 테스트, 타깃 |
| **AC-013-05** | 일반 TT 태스크의 초과 실행이 뒤따르는 릴리스 n개 뒤에 끝나면, 시작하지 못한 릴리스에 대해 마감 실패 n건이 나고, 초과 실행한 Job이 자신의 `t_dl` 뒤에 종료되었으면 1건이 더해진다. 계수 규칙은 (open)이다(OI-DM-04). | REQ-013-TT-003 | P1 | 호스트 테스트, 타깃 |
| **AC-013-06** | kill된 TT 프로세스는 kill 이후의 릴리스마다 마감 실패 1건을 낸다. | REQ-013-TT-002, REQ-013-DET-001 | P1 | 타깃 |
| **AC-013-07** | 태스크를 유지하는 테이블 갱신: 갱신에 걸쳐 열려 있는 Job의 마감 실패는 정확히 한 번 센다. 태스크를 제거하는 테이블 갱신: 그 태스크의 열린 Job은 `closed_by_update`에 나타나고 DMISS를 내지 않는다. 둘 다 Timer Master의 두 모드 모두에서 성립한다. 레거시 모드의 한계(OI-DM-13): 테이블 게시 무렵의 릴리스는 취득되지 않을 수 있으며, 그 경우 유지되는 태스크에 대해 `expired`로 센다. | REQ-013-RTU-001, REQ-013-RTU-002, REQ-013-DET-005 | P1 | 호스트 테스트, 타깃 |
| **AC-013-08** | 바인드된 클라이언트가 없는 TT 태스크는 판정하지 않는다. 그 릴리스는 `unbound`에 나타난다. 이 태스크에 대해서는 마감 실패를 보고하지 않는다. | REQ-013-TT-006, REQ-013-OBS-001 | P1 | 호스트 테스트, 타깃 |
| **AC-013-09** | 멈춘 모니터는 DMISS가 아니라 `unjudged`를 낸다. | REQ-013-DET-005, REQ-013-OBS-001 | P1 | 호스트 테스트 |
| **AC-013-10** | 시작 전에 커널 TAI 오프셋을 37 s로 설정한 상태에서 AC-013-01~AC-013-04가 성립한다. | REQ-013-CLK-001, REQ-013-CLK-002, REQ-013-CLK-005 | P1 | 타깃 |
| **AC-013-11** | Event 마감 실패에 대한 008의 수용 기준이 계속 성립한다(REQ-008 AC-008-04와 REQ-008 AC-008-14, P1 부분). | REQ-013-EVT-001, REQ-013-EVT-002 | P1 | 호스트 테스트, 타깃 |
| **AC-013-12** | TT 마감 실패는 011 Phase 0 모드에서 감지·계수·보고된다. | REQ-013-DET-004 | P1 | 타깃 |
| **AC-013-13** | 스캔 경로는 시계 읽기와 수면 외에는 시스템 콜을 하지 않는다. | REQ-013-NFR-001, REQ-013-RPT-003 | P1 | 호스트 테스트, 타깃 |
| **AC-013-14** | 중간에 블록되는 Job은 `t_dl`에 MISSED가 된다. | REQ-013-DET-001, REQ-013-TT-002 | P1 | 호스트 테스트, 타깃 |
| **AC-013-15** | 스캔 시점에 종료 진행 중이면 그 스캔에서는 판정하지 않는다. `t_end <= t_dl`이 기록된 Job은 결코 마감 실패로 세지 않는다. | REQ-013-MOD-004 | P1 | 호스트 테스트 |
| **AC-013-16** | PR #58의 TT 릴리스 사례 16개는 새 경로에서도 같은 판정을 낸다. `tai-offset` 사례는 TIMPANI-N이 시작하기 전에 커널 TAI 오프셋을 설정하고 실행한다(P1 전제 조건, §7). PR #58의 판정은 레거시 모드의 Raspberry Pi 타깃 두 대에 대해 존재한다. | REQ-013-TT-004, REQ-013-TT-005, REQ-013-TT-007 | P1 | 타깃 |

### 5.2 P1에서 확인하지 않는 것

- 측정한 감지 상한(REQ-013-DET-002)과 측정한 스캔 비용(REQ-013-NFR-005). 이들은 타깃에서 하는 P2 측정이다(§9).
- 타깃에서의 REQ-013-CHN-001. 009의 TIMPANI-N 쪽이 필요하다. 체인 마감(REQ-013-CHN-002, REQ-013-CHN-003)은 P2다.
- 운용 중의 시계 스텝이나 TAI 오프셋 변경(REQ-013-CLK-003, REQ-013-CLK-004). P1에서는 잘못된 판정이 날 수 있다(§7).
- 바인드된 클라이언트가 없는 TT 태스크의 감지(REQ-013-TT-008), 그리고 데몬이 내려가 있던 동안 열려 있던 Job의 판정. P1에서 그런 태스크의 릴리스는 세되 판정하지 않으며, 데몬이 내려가 있던 동안 열려 있던 Job은 판정하지 않는다.
- 보고의 마감 실패 세부 정보(REQ-013-RPT-004)와 카운터 내보내기(REQ-013-OBS-002).
- §5.1의 어떤 기준도 가리키지 않는 P1 요구사항(예: REQ-013-NFR-002, REQ-013-RPT-005)은 SRS-013의 검증 열이 말하는 대로 검사, 호스트 테스트 또는 타깃 실행으로 확인한다.

## 6. 제약

| 제약 | 출처 |
|:--|:--|
| P1은 protobuf를 바꾸지 않는다. 보고의 마감 실패 세부 정보는 승인된 protobuf 변경을 기다린다(REQ-013-RPT-004). | D-DM-10; REQ-008 C-03 |
| 011 객체 `/timpani_ttsched`는 바뀌지 않는다: 레이아웃, 크기, 버전, 그리고 애플리케이션의 읽기 전용 매핑. | REQ-013-TT-005; DDR-011 D-P0-05; DDR-009 D-DD-P0-01 |
| `libttsched`의 공개 함수는 추가, 변경, 제거하지 않는다. `TimerMaster`, `BpfLoader`, `TaskRegistry`, `FaultMonitor`, `GlobalScheduler`의 기존 공개 메서드는 삭제하거나 이름을 바꾸지 않는다. 추가되는 공개 메서드 `FaultMonitor::add_dmiss`, 바뀌는 `DeadlineMonitor` 생성자(마감 소스 목록), 그리고 `TimerMaster`가 TT 릴리스 로그와 소유자 표를 받는 방식(생성자 인자 또는 추가되는 공개 메서드 하나)은 OI-DM-03에 속한 (proposal) 항목이다. | D-DM-06, D-DM-10; REQ-011 CON-07 |
| 009 객체는 바뀌지 않는다: `/timpani_data`에 필드를 추가하지 않으며, 009의 공개 함수는 바뀌지 않는다. | REQ-013-CHN-004; D-DM-12 (d) 부분 |
| 008의 Event 기록(`/timpani_evt`)은 규칙과 레이아웃을 유지한다. | REQ-013-EVT-001; DDR-008 D-25 |
| (proposal)로 표시된 항목은 프로젝트 리더가 승인하기 전에는 구현하지 않는다. 여기에는 새 공유 메모리 객체, `libttsched` 내부 변경, Timer Master 릴리스 경로에 대한 추가, 011 Phase 0 모드의 모니터 스레드, TIMPANI-N 내부에 추가되는 메서드, BPF 프로그램 제거가 포함된다(OI-DM-02, OI-DM-03, OI-DM-05). protobuf 변경과 BPF 변경은 어느 Phase에서든 명시적 승인이 필요하다(DDR-008 D-26). | §0.2; DDR-008 D-26 |

## 7. 가정과 전제 조건

| 가정 또는 전제 조건 | 성립하지 않으면 |
|:--|:--|
| TT 태스크 하나에는 워커 스레드가 하나이므로, 한 태스크의 Job 종료는 한 스레드가 릴리스 순서대로 쓴다. 라이브러리는 이를 확인하지 않는다. | 그 태스크의 판정은 신뢰할 수 없다. |
| 시계 스텝과 커널 TAI 오프셋 설정은 스케줄링 시작 전에만 한다. 그 뒤에는 서서히 조정(slew)만 한다. | 운용 중의 시계 스텝이나 TAI 오프셋 변경은 P1에서 잘못된 판정을 낼 수 있다. 감지와 게이팅은 P2다(REQ-013-CLK-003, OI-DM-07). |
| Job 종료 시 라이브러리의 시계 읽기는 타깃 커널에서 vDSO를 쓰므로 블로킹 시스템 콜이 아니다. | 그 타깃에서는 REQ-013-NFR-004가 충족되지 않는다. 시계 소스는 타깃에서 확인한다(OI-DM-06). |
| `libttsched`와 TIMPANI-N은 함께 빌드하고 함께 쓴다(선례: DDR-011 D-P0-05). | 오래된 라이브러리로 빌드한 클라이언트는 마감 판정을 받지 않는다. 그 태스크는 바인드되지 않으며, 그 릴리스는 센다(D-DM-07). |
| TT 완료 객체를 매핑하는 모든 애플리케이션은 신뢰한다. REQ-008 C-09가 `/timpani_evt`에 대해 같은 규칙을 둔다. 경계는 (open)이다(OI-DM-11). | 결함이 있거나 악의적인 애플리케이션의 잘못된 쓰기가 다른 태스크의 마감 실패를 숨기거나 만들어 낼 수 있다. |

## 8. Phase 구분

| 주제 | P1 | P2 |
|:--|:--|:--|
| TT | 만료와 늦은 종료의 감지·계수·보고; 초과 실행 계수; 릴리스 로그; 완료 객체가 마커와 훅을 대체, D-DM-07 옵션 B (proposal); 바인드된 태스크와 바인드되지 않은 태스크 | 바인드된 클라이언트가 없는 태스크의 감지; 원인 플래그(시작 안 함, 실행 중, 블록됨); 데몬 다운, 워커 종료(exit) |
| Event | 008이 구현한 그대로이며, 같은 스레드가 스캔한다 | 008의 P2 항목은 008에 남는다 |
| 체인 | L1 Pipeline Task를 TT Job으로 (명세) | 체인 마감 소스, 기준 시각, 종단 간 마감, `DATA_TIMEOUT`과의 관계 |
| 시간 | `t_dl`의 시계로 판정; 시작 전에 설정된 0이 아닌 TAI 오프셋에서 올바름 | 운용 중의 시계 스텝과 오프셋 변경; 노드 전체 오프셋; 동기화 상태; TIMPANI-O와의 오프셋 일관성; TT 수면과 epoch를 `CLOCK_REALTIME`에서 떼어 냄 |
| 보고 | 기존 DMISS 규칙, protobuf 변경 없음 | 보고에 Job 식별자와 시각; 미스 기록 큐; 유실된 보고의 재시도 |
| 상한 | 메커니즘; 후보 명시 | 감지 지연, 스캔 비용, 그리고 모니터와 릴리스 로그가 있을 때의 Timer Master 릴리스 지터를 타깃에서 부하를 걸고 측정해 확정 |
| 깨움 | 주기 스캔 | PoC 뒤, 가장 이른 마감에 맞춘 타이머 |

### 8.1 `P1*` 항목의 구분

| ID | P1 부분 | P2 부분 |
|:--|:--|:--|
| **REQ-013-DET-002** | 메커니즘: 종료를 기다리지 않고 `t_dl` 뒤에 만료를 감지하는 주기 스캔. 2 ms 상한은 (candidate)로 남는다. | 타깃에서 부하를 걸고 측정해 확정한 상한. |
| **REQ-013-NFR-005** | 용량: TT 태스크 32개. | 스캔 한 번의 측정 비용과 그 상한. |

## 9. 검증 방법

- **호스트 테스트.** 기록 프로토콜(TT 릴리스 로그의 쓰기와 읽기, 종료 진행 중 규칙을 포함한 TT 완료 기록의 쓰기와 읽기, 클라이언트의 바인드와 라이브러리의 종료 쓰기 가드)과 TT 태스크 하나의 스캔 함수는 호스트에서 테스트한다. 스캔 함수는 시각을 입력으로 받고 시스템 콜을 하지 않으므로, 테스트가 쓰기 주체와 읽기 주체 단계의 모든 순서를 만들어 낼 수 있다. AC-013-03, AC-013-09, AC-013-15는 호스트 테스트 전용이다.
- **타깃 실행.** 실행에는 008 실행의 세 타깃을 쓴다: x86 실시간 타깃, Ubuntu를 올린 Raspberry Pi 5, Pi OS를 올린 Raspberry Pi 5(STATUS-008). 각 타깃은 Timer Master의 두 모드를 모두 실행한다. 폴트 사례는 TT 애플리케이션에 주입한다: busy loop, 블록, 늦은 종료, 초과 실행, kill. 그 밖의 사례는 다음과 같다: 태스크를 유지하는 테이블 갱신과 제거하는 테이블 갱신; 시작 전에 커널 TAI 오프셋을 37 s로 설정한 실행 한 번; 008의 Event 사례; PR #58의 TT 릴리스 사례 16개. 이 16개 중 `tai-offset` 사례는 TIMPANI-N이 시작하기 전에 커널 TAI 오프셋을 설정하고 실행한다(P1 전제 조건, §7). PR #58의 판정은 레거시 모드의 Raspberry Pi 타깃 두 대에 대해 존재한다. 이 16개 사례를 실행한 프로브는 저장소에 없다 [Current].
- **P2에서 측정.** 감지 지연, 스캔 비용, 그리고 모니터와 릴리스 로그가 있을 때의 Timer Master 릴리스 지터는 타깃에서 부하를 걸고 측정한다(REQ-013-DET-002, REQ-013-NFR-005, OI-DM-06). 그때까지 모든 수치는 (candidate)로 남는다. PR #58은 비격리 CPU에 부하를 건 Ubuntu Raspberry Pi 5에서 TT 태스크 시작이 드물게 2.9 ms(300 s 실행)와 약 9.8 ms(60 s 파일럿) 멈추는 것을 관측했다. 원인은 특정되지 않았다. 모니터처럼 이 CPU들에 있는 스레드는 이만큼 늦을 수 있다. 이 크기의 멈춤은 잘못된 마감 실패가 아니라 `unjudged`를 내야 한다(AC-013-09).

## 10. 기존 문서에 주는 영향

영향을 받는 곳의 목록은 DDR-013 §6에 있다. 이 단계에서는 기존 문서를 고치지 않는다.

## 11. 미결 항목

모든 항목은 (open)이다. "막는 대상"은 항목이 결정되기 전에는 확정하거나 시작할 수 없는 것을 말한다.

| ID | 항목 | 결정 주체 | 막는 대상 |
|:--|:--|:--|:--|
| **OI-DM-01** | 문서 세트의 번호와 이름(013; 012는 DDR-012가 쓰고 있다). | 프로젝트 리더 | 문서 세트 전체의 파일 이름과 ID |
| **OI-DM-02** | TT 완료 객체와 `libttsched` 내부 변경의 승인(D-DM-06). (proposal) | 프로젝트 리더 | REQ-013-TT-002, REQ-013-TT-004, REQ-013-DET-003 |
| **OI-DM-03** | 두 모드 모두에서 Timer Master 릴리스 경로에 대한 추가(D-DM-05), 011 Phase 0 모드의 모니터 스레드, TIMPANI-N 내부에 추가되는 메서드(`FaultMonitor::add_dmiss`, `DeadlineMonitor` 생성자, 로그와 소유자 표를 `TimerMaster`에 넘기는 방법)의 승인. (proposal) | 프로젝트 리더; 011 담당자의 검토 | REQ-013-NFR-003, REQ-013-DET-004; REQ-013-RPT-001의 TT 부분(`FaultMonitor::add_dmiss`) |
| **OI-DM-04** | TT 초과 실행 계수 규칙과 그 두 가지 결과(D-DM-08). D가 주기와 같으면 초과 실행은 길이와 상관없이 마감 실패를 적어도 2건 낸다(한 주기보다 오래 이어지면 더 많다). D가 릴리스 간격보다 길면 정시에 끝난 Job도 다음 릴리스를 마감 실패로 만들 수 있다. | 프로젝트 리더 | REQ-013-TT-003, AC-013-05 |
| **OI-DM-05** | 마커와 훅에 대한 옵션 A 또는 옵션 B(D-DM-07). 옵션 B가 제안이다. | 프로젝트 리더 | REQ-013-TT-006, REQ-013-TT-007 |
| **OI-DM-06** | 스캔 주기, 우선순위, 감지 상한, 종료 진행 중 한도, 그리고 두 깊이 `REL_LOG_DEPTH`(TT 릴리스 로그)와 `ring_depth`(TT 완료 객체): 타깃 PoC(REQ-008 OI-22를 이어받는다). `REL_LOG_DEPTH`와 `ring_depth`는 2의 거듭제곱이며, `ring_depth`는 `REL_LOG_DEPTH` 이상이다. vDSO 전제 조건에 대한 시계 소스 확인. | 타깃 PoC 뒤 프로젝트 리더 | REQ-013-DET-002, REQ-013-NFR-004, REQ-013-NFR-005; 모든 (candidate) 수치 |
| **OI-DM-07** | P2의 시계 항목: 운용 중의 스텝과 오프셋 변경, Timer Master 오프셋 갱신, 노드 전체 오프셋, TT 수면과 epoch를 `CLOCK_REALTIME`에서 떼어 냄. | 프로젝트 리더 | REQ-013-CLK-003, REQ-013-CLK-004 |
| **OI-DM-08** | 체인 기준 시각, 종단 간 마감 필드, Sink 쓰기 권한, 보류된 릴리스와 `DATA_TIMEOUT`의 관계. | 프로젝트 리더, 009 담당자와 함께 | REQ-013-CHN-002, REQ-013-CHN-003 |
| **OI-DM-09** | 테이블 갱신에 걸친, 유지되는 워크로드의 보고 계수(REQ-011 F-052에서 이어받음). [Current] 계수는 테이블 적용 때마다 지워진다. Phase 0 모드에서는 리셋이 전환 뒤에 실행되므로, 전환과 리셋 사이에 센 마감 실패도 지워진다. | 프로젝트 리더 | REQ-013-RTU-003 |
| **OI-DM-10** | 모니터 스레드의 비격리 배치를 강제하는 방법: TIMPANI-N이 설정하는 스레드 affinity, 또는 서비스 유닛. | 프로젝트 리더 | REQ-013-NFR-002 |
| **OI-DM-11** | TT 완료 객체의 신뢰 경계: 결함이 있거나 악의적인 애플리케이션의 잘못된 쓰기. | 프로젝트 리더 | §7의 신뢰 가정 |
| **OI-DM-12** | 바인드된 클라이언트가 없는 태스크, 데몬 다운, 워커 종료(exit); FaultType WATCHDOG(어떤 TIMPANI-N 코드도 만들지 않는다 [Current])과의 관계. 이 항목은 데몬 재시작의 두 가지 한계도 담는다. 종료 쓰기는 데몬이 TT 완료 객체의 슬롯을 초기화하기 전에 라이브러리의 종료 쓰기 가드(SRS-013-FR-L-004)를 통과하고 초기화 뒤에 저장할 수 있다. 009의 wait 함수로만 기다리는 태스크는 애플리케이션이 `ttsched_init()`을 호출한 뒤에야 다시 바인드된다. | 프로젝트 리더 | REQ-013-TT-008 |
| **OI-DM-13** | 이슈 #60의 레거시 교체 경합: 옛 테이블의 스레드가 새 TT 게시 세대에 게시할 수 있다 [Current]. 레거시 모드에서 테이블 게시 무렵의 릴리스는 취득되지 않을 수 있으며, 그 경우 유지되는 태스크에 대해 `expired`로 센다(§3.1 항목 5). | 프로젝트 리더, 011 담당자와 함께 | 레거시 모드의 REQ-013-RTU-001; AC-013-07 |
| **OI-DM-14** | TT 마감의 기준점: TIMPANI-N이 게시하는 대로 슬롯 시작 + D [Current], 또는 TIMPANI-O가 수용 판정하는 대로 주기 시작 + D [Current]. | 프로젝트 리더 | TT `t_dl`의 값; 모델은 그 답에 의존하지 않는다(D-DM-04) |

## 12. 참고 문서

- 이슈 #59(Deadline Miss Monitor; 2026-11-20의 시계 결정), 이슈 #60(레거시 교체 경합), PR #58(`CLOCK_TAI` 기준 TT 마감, 종료 마커와 훅).
- 013 문서 세트: SRS-013, DDR-013(D-DM-01~D-DM-14), HLD-013, LLD-013.
- 008: REQ-008(§0.1, §2), SRS-008(SRS-008 FR-N-027~SRS-008 FR-N-029), DDR-008(DDR-008 D-20, DDR-008 D-25, DDR-008 D-26, DDR-008 D-27), STATUS-008.
- 009: REQ-009(REQ-009 OI-DD-03, REQ-009 CON-DD-07, REQ-009 REQ-DD-010), SRS-009, DDR-009(DDR-009 D-DD-P0-01), LLD-009(§2.1, §4.4).
- 011: REQ-011(REQ-011 F-010, REQ-011 F-052, REQ-011 CON-07), DDR-011(DDR-011 D-P0-05, §10), HLD-011, LLD-011.
- 기타: DDR-012(§4.3, §4.4), DDR-007(§4.3.1), DDR-006(§4), DDR-005, SRS-000(SRS-000 REQ-FUN-008, SRS-000 REQ-FUN-014).
- 코드 [Current]: `sample-apps/src/libttsched.c`, `sample-apps/src/libttsched.h`, `sample-apps/src/ttsched_shm.h`, `sample-apps/src/tt_completion.h`, `timpani-n/src/timer_master.cpp`, `timpani-n/src/deadline_monitor.cpp`, `timpani-n/src/fault_monitor.cpp`, `timpani-n/src/dmiss_report_gate.h`, `timpani-n/src/main.cpp`, `timpani-n/src/bpf/timpani.bpf.c`, `timpani-o/src/global_scheduler.cpp`.

## 개정 이력 (Revision History)

| 버전 | 날짜 | 변경 내용 |
|:--|:--|:--|
| 0.1 | 2026-12-25 | 검토용 첫 초안(이슈 #59). |
