<!--
SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
SPDX-License-Identifier: MIT
-->

# HLD-013: Deadline Miss Monitor — 상위 설계 (High-Level Design)

**날짜:** 2026-12-30
**버전:** 0.3
**상태:** 검토용 Draft다. 프로젝트 리더가 OI-DM-01~OI-DM-14를 결정했다(REQ-013 §11). P1 부분은 구현되어 있다. 어느 PR이 구현했고 무엇이 빠졌는지는 LLD-013 머리말에 있다. [Current] 표시가 있는 문장은 구현하기 전의 코드를 서술한다.
**작성:** Human + AI
**관련 이슈:** [Issue #59](https://github.com/eclipse-timpani/timpani26/issues/59)
**상위 문서:** [REQ-013](REQ-013-deadline-miss-monitor.md), [SRS-013](SRS-013-deadline-miss-monitor.md), [DDR-013](DDR-013-deadline-miss-monitor.md)
**관련 문서:** [HLD-008](HLD-008-event-driven-workload-support.md), [REQ-008](REQ-008-event-driven-workload-support.md), [SRS-008](SRS-008-event-driven-workload-support.md), [DDR-008](DDR-008-event-driven-workload-support.md), [STATUS-008](STATUS-008-event-driven-workload-support.md), [HLD-009](HLD-009-data-driven-workload.md), [REQ-009](REQ-009-data-driven-workload.md), [SRS-009](SRS-009-data-driven-workload.md), [DDR-009](DDR-009-data-driven-workload.md), [LLD-009](LLD-009-data-driven-workload.md), [HLD-011](HLD-011-runtime-table-update.md), [REQ-011](REQ-011-runtime-table-update.md), [DDR-011](DDR-011-runtime-table-update.md), [LLD-011](LLD-011-runtime-table-update.md), [DDR-012](DDR-012-fault-management.md), [DDR-006](DDR-006-communication-architecture.md), [DDR-007](DDR-007-tt-cbs-integrated-scheduling.md)
**하위 문서:** [LLD-013](LLD-013-deadline-miss-monitor.md) (상세 설계)

> 이 문서는 Deadline Miss Monitor(기능 013)의 상위 설계를 제시한다. 다루는 것은 컴포넌트와 그 책임, 스레드, 런타임 시퀀스, 모드, 그리고 현재 코드와 설계의 차이다. 결정을 다시 논증하지 않고, DDR-013의 결정(D-DM-NN)과 SRS-013의 요구사항을 인용한다. 바이트 레이아웃, 필드 순서, 저장 순서는 LLD-013에 있다.
>
> **표시.** **[Current]** = `a912c6b` 시점의 `develop_1.0` 코드가 이렇게 동작한다. 이 문서 세트를 구현하기 전의 코드다. **(approved)** = 프로젝트 리더가 승인했다(REQ-013 §11). 결정되었다는 뜻이며, 코드에 있다는 뜻은 아니다. **(candidate)** = 측정되지 않았고 승인되지 않은 수치다. **(open)** = 009 담당자와 함께 P2에서 정한다(OI-DM-08). TIMPANI 코드에 관한 문장에 [Current] 표시가 없으면, 그 문장은 설계를 서술한다.
>
> **Phase.** **P1** = 기본 동작: 현재 코드에서 실행되는 모든 Job 클래스에 대해 마감 실패를 감지하고 세고 보고한다. **P2** = 그 밖의 모든 것. Phase는 범위이며 상태가 아니다(REQ-013 §0.1).
>
> **ID와 용어.** 이 문서 세트의 ID는 줄이지 않고 전체를 쓴다. 다른 문서 세트의 ID는 그 문서 이름과 함께 쓴다. 예: "DDR-008 D-20". "Job"은 TT와 Event에만 쓰며, 009에는 "체인 인스턴스"라는 말을 쓴다. "TT 게시 세대"는 `/timpani_ttsched`의 세대 워드다. 용어는 REQ-013 §2의 용어다.
>
> **그림.** 모든 그림은 설계를 보여 준다. 그림 뒤의 본문이 구현하기 전의 코드에 있던 것을 밝힌다 [Current].

## 1. 개요

### 1.1 이 기능이 추가하는 것

1. TIMPANI-N의 모니터 스레드 하나가 모든 Job을 그 절대 마감 `t_dl`에 비추어 판정하며, Job의 종료를 기다리지 않는다. 기존 `DeadlineMonitor` 스레드가 모니터 코어가 되고, 스캔마다 Job 클래스별 마감 소스를 하나씩 호출한다. 각 마감 소스는 하나뿐인 판정 규칙을 자기 클래스의 기록에 적용한다(D-DM-02, D-DM-03).
2. TT의 경우 Timer Master가 각 릴리스를 TT 릴리스 로그에 기록하고, `libttsched`가 각 TT Job의 종료를 종료 시각 `t_end`와 함께 TT 완료 객체에 쓴다. 둘 다 (approved)이다(D-DM-05, D-DM-06).
3. TT 마감 소스는 이 두 기록을 읽고 각 TT Job을 한 번만 센다. 그래서 끝나지 않는 TT Job은 `t_dl`에 MISSED가 되고, 늦은 종료는 `t_end`로 판정한다(D-DM-04, D-DM-06).
4. TT 마감 실패 보고 스레드는 추가되는 메서드 하나(`add_dmiss`; (approved), OI-DM-03)로 TT 마감 실패 계수를 `FaultMonitor`에 더한다. 기존 DMISS 보고 규칙은 변경 없이 적용되며 protobuf 변경도 없다(D-DM-10). 이 스레드는 감지 경로에 있지 않은 보고 스레드다. 자체 스케줄링 정책을 설정하지 않으며 모니터 우선순위보다 낮게 실행된다.
5. Event Job은 008의 규칙과 기록을 유지하며 같은 스레드가 스캔한다(D-DM-01). D-DM-07 옵션 B (approved)에서는 마커 시스템 콜과 `fentry/futex_wake` 프로그램을 완료 기록을 도입하는 바로 그 단계에서 제거한다.

### 1.2 노드 뷰

```mermaid
flowchart TB
  subgraph Iso["격리 CPU: 애플리케이션 워커 스레드"]
    TTW["TT 워커 스레드<br/>libttsched"]
    L2W["L2 워커 스레드<br/>libtimpani_evt"]
  end
  subgraph Shm["공유 메모리"]
    TTS[("/timpani_ttsched<br/>릴리스 기록, 변경 없음")]
    CO[("TT 완료 객체<br/>가칭 /timpani_ttjob (approved)")]
    EVT[("/timpani_evt<br/>Event 기록, 변경 없음")]
  end
  subgraph NonIso["비격리 CPU: TIMPANI-N 데몬 스레드"]
    TM["Timer Master<br/>SCHED_FIFO 99"]
    RP["Replenisher<br/>SCHED_FIFO 98, 변경 없음"]
    DM["DeadlineMonitor: 모니터 코어<br/>TT 마감 소스, EVT 마감 소스<br/>SCHED_FIFO 97 (candidate)"]
    REP["TT 마감 실패 보고 스레드<br/>감지 경로에 있지 않음"]
    POL["EvtFaultPoller<br/>구현된 그대로"]
    FM["FaultMonitor"]
  end
  subgraph Priv["TIMPANI-N의 전용 메모리"]
    RL[("TT 릴리스 로그 (approved)")]
    OWN[("소유자 표")]
  end
  ORC["TIMPANI-O"]
  TM -- "릴리스 기록과 futex 깨움" --> TTS
  TTS -- "읽기 전용 매핑" --> TTW
  TM -- "릴리스마다 항목 하나" --> RL
  TM -- "각 슬롯의 소유자, TT 게시마다" --> OWN
  TTW -- "바인드 워드, t_end를 담은 종료" --> CO
  L2W -- "Event Job의 취득과 종료" --> EVT
  RL -- "읽기" --> DM
  CO -- "읽기" --> DM
  OWN -- "읽기" --> DM
  DM -- "기록을 읽고 MISSED를 설정, 008 규칙" --> EVT
  DM -- "태스크별 카운터" --> REP
  OWN -- "읽기" --> REP
  REP -- "add_dmiss" --> FM
  EVT -- "슬롯 카운터" --> POL
  POL -- "공통 게이트를 통한 DMISS 보고" --> ORC
  FM -- "DMISS 보고, 기존 규칙" --> ORC
```

다음 부분은 코드에 있다 [Current]: `/timpani_ttsched`를 가진 Timer Master, Replenisher, `/timpani_evt`를 스캔하는 `DeadlineMonitor` 스레드, `EvtFaultPoller`, `FaultMonitor`, 공통 DMISS 보고 게이트. 다음 부분은 신규다: TT 릴리스 로그, 소유자 표, TT 완료 객체, TT 마감 소스, TT 마감 실패 보고 스레드, 그리고 이 보고 스레드에서 `FaultMonitor`로 가는 경로.

CPU 배치: TT 워커 스레드와 L2 워커 스레드만 격리 CPU에서 실행된다. HLD-008 §1이 말하는 대로 데몬 스레드는 격리 CPU에 배치하지 않는다. [Current] TIMPANI-N의 어떤 스레드도 자기 CPU affinity를 설정하지 않으므로(`timpani-n/src`), 코드는 이 배치를 강제하지 않는다. 이 배치는 서비스 유닛이 강제한다 (approved, OI-DM-10). 공유 메모리와 전용 메모리는 어느 CPU 집합에도 속하지 않는다. D-DM-07 옵션 B (approved)에서는 BPF의 어떤 부분도 TT 마감을 판정하지 않는다. `FaultMonitor`는 BUDGET_EXCEED를 위해 BPF 링 버퍼를 계속 읽으며, 그림에는 이것이 나오지 않는다.

## 2. 컴포넌트와 책임

| 컴포넌트 | 하는 일 | 하지 않는 일 | 신규 / 변경 / 변경 없음 | 결정 |
|:--|:--|:--|:--|:--|
| 모니터 코어(`DeadlineMonitor` 스레드) | 주기적으로 스캔한다. 주기는 1 ms (candidate)이다. 스캔마다 `CLOCK_TAI`와 `CLOCK_MONOTONIC`을 한 번씩 읽고, 스캔마다 모든 마감 소스를 호출한다. `scans`와 `scan_overrun`을 센다. | 스캔 경로에서 보고, gRPC 호출, 로그 출력을 하지 않는다. 워크로드에 어떤 조치도 하지 않는다. 시계 사이에서 시각을 변환하지 않는다. 실행 중에는 마감 소스를 받지 않는다. | 변경: 소스 목록을 가지며 TIMPANI-N main이 시작한다. 변경된 생성자는 (approved), OI-DM-03 | D-DM-02, D-DM-03, D-DM-09, D-DM-13, D-DM-14 |
| TT 마감 소스 | TT 기록이 어디에 있고 어떻게 읽는지 안다. 슬롯마다 소유자, 바인드 워드, TT 릴리스 로그를 릴리스 순서로 따라가며, 각 Job의 종료를 TT 완료 객체에서 읽는다. 자기 스캔에서 이 기록에 판정 규칙(REQ-013-MOD-003)을 적용하고 각 Job을 `on_time`, `late`, `expired`, `unjudged`, `closed_by_update`, `unbound` 중 하나로 한 번만 센다. TT 태스크 32개를 다룬다. | `t_dl`을 TT 완료 객체에서 가져오는 일은 결코 없다. 바뀐 기록을 루프를 돌며 다시 읽지 않는다. 바인드되지 않은 태스크나 진행 중인 종료는 판정하지 않는다. 잃어버린 판정을 DMISS로 바꾸는 일은 결코 없다. 시스템 콜을 하지 않는다. | 신규 | D-DM-04, D-DM-06, D-DM-07, D-DM-08, D-DM-11, D-DM-13 |
| EVT 마감 소스 | 변경 없는 008 함수 `timpani_evt_shm_mark_missed()`를 통해 `/timpani_evt`의 Event 기록에 판정 규칙을 적용한다. 규칙과 기록은 008의 것이다(SRS-008 FR-N-027, SRS-008 FR-N-028, SRS-008 FR-N-029). | 008의 규칙, 레이아웃, 카운터를 어느 것도 바꾸지 않는다. 보고하지 않는다. | 규칙은 변경 없음. 모니터 코어가 호출한다 | D-DM-01, D-DM-03 |
| Timer Master | (approved) 두 모드 모두에서, 자신이 게시하는 릴리스마다 그와 함께 TT 릴리스 로그 항목 하나를 쓴다. TT 게시마다 소유자 표를 넘겨준다. 넘겨주는 곳은 게시 단계이며, 이 단계는 릴리스 경로에 있지 않다. 레거시 모드가 새 게시 없이 워크로드를 제거하면 은퇴 표식을 설정한다. TT 릴리스 로그와 소유자 표는 생성자 인자 또는 추가되는 공개 메서드 하나로 받는다. | `/timpani_ttsched`에 게시하는 내용을 바꾸지 않는다. 릴리스 경로에 락, 시스템 콜, 힙 할당을 추가하지 않는다. 상주 실시간 스레드에서 소유자 표를 쓰지 않는다. Job을 판정하지 않는다. 기존 공개 메서드는 삭제되거나 이름이 바뀌지 않는다. | 변경 (approved), OI-DM-03 | D-DM-05, D-DM-10, D-DM-11 |
| TT 릴리스 로그 | 태스크마다 최근 16 (candidate)개의 릴리스를 보관한다: 릴리스 카운터, TT 게시 세대, `t_dl`. 깊이(`REL_LOG_DEPTH`)는 2의 거듭제곱이다. | 공유 객체가 아니며 ABI도 아니다. | 신규 (approved) | D-DM-05 |
| 소유자 표 | 슬롯마다 소유자(워크로드 해시, 태스크 해시) 또는 "미사용"을 알려 주고, 소유자가 바뀔 때 1씩 올라가는 소유자 epoch를 알려 준다. | 공유 메모리가 아니다. Timer Master의 게시 단계에서만 기록되며, 릴리스 경로와 상주 실시간 스레드에서는 결코 기록되지 않는다. | 신규 | D-DM-10, D-DM-11 |
| TT 완료 객체(가칭 `/timpani_ttjob`) | 태스크 인덱스마다 바인드 워드 하나와 완료 기록 16 (candidate)개의 링을 보관한다. 링 깊이(`ring_depth`)는 2의 거듭제곱이고 `REL_LOG_DEPTH` 이상이다. TIMPANI-N이 이 객체를 만들거나 제자리에서 재사용하며, 데몬이 시작할 때마다 초기화한다: 모든 슬롯을 0으로 채우고 새 인스턴스 식별자를 넣는다. 애플리케이션은 이 객체를 읽기·쓰기로 매핑한다. | `t_dl`의 출처가 되는 일은 결코 없다. 운용 중에는 TIMPANI-N이 쓰지 않는다: TIMPANI-N은 시작 단계와 정지할 때에만 쓴다. 자체 TT 게시 세대가 없다. 다른 애플리케이션으로부터 슬롯을 보호하지 않는다: 이 객체를 매핑한 모든 애플리케이션이 모든 슬롯에 쓸 수 있다. P1은 이 애플리케이션들을 신뢰하며 (approved), 보호는 P2다(OI-DM-11). | 신규 (approved) | D-DM-06 |
| `libttsched` 종료 경로 | wait 호출 안에서 자기 태스크의 바인드 워드를 쓰고, 바인드할 때마다 인스턴스 식별자를 확인한다. 바인드할 때 슬롯의 워드가 자기 것이 아니면 자기 바인드 워드를 다시 저장한다. 마지막으로 저장한 바인드 워드와 그 바인드 때의 객체 헤더 인스턴스 식별자를 기억한다. 다음 `ttsched_wait_*()` 호출에서 자신이 취득한 Job의 종료를 쓴다: 종료 진행 중, 그다음 `CLOCK_TAI` 읽기, 그다음 `t_end`와 완료. 자기 슬롯의 바인드 워드가 여전히 그 워드와 같고 헤더의 인스턴스 식별자가 여전히 그 값과 같을 때에만 종료를 쓴다(종료 쓰기 가드: 로드 두 번, 시스템 콜 없음). `/timpani_ttsched`를 매핑하는 곳에서 이 객체를 매핑한다. | 공개 함수를 바꾸지 않는다. 블로킹 시스템 콜을 하지 않는다. 애플리케이션 코드에 시계 읽기나 새 호출을 요구하지 않는다. 객체가 매핑되어 있지 않거나 종료 쓰기 가드가 실패하면 아무것도 쓰지 않는다. 한 태스크에 워커 스레드가 하나인지 확인하지 않는다. | 내부 변경 (approved) | D-DM-06, D-DM-07, D-DM-12 |
| TT 마감 실패 보고 스레드 | 100 ms (candidate)마다 각 슬롯의 소유자 epoch와 마감 실패 계수(`late` + `expired`), 그리고 소유자 표를 읽고, 증가분을 `FaultMonitor`에 더한다. 떠난 소유자의 계수는 노드 로그에 쓴다. | 판정하지 않는다. 떠난 소유자의 계수는 더하지 않는다. 감지 경로에 있지 않다. 자체 스케줄링 정책을 설정하지 않으며 모니터 우선순위보다 낮게 실행된다. | 신규 | D-DM-10 |
| `FaultMonitor` | 추가되는 메서드 하나(`add_dmiss`)를 받는다. 기존 규칙을 적용한다: 계수를 `current_limit`과 비교하고, 공통 `DmissReportGate`를 통해 워크로드당 DMISS 보고를 한 번 한다. BUDGET_EXCEED를 위해 BPF 링 버퍼를 계속 읽는다. | 기존 공개 메서드는 삭제되거나 이름이 바뀌지 않는다. protobuf 메시지는 바뀌지 않는다. 보고는 Job 식별자를 싣지 않는다. | 변경: 공개 메서드 하나 추가 (approved), OI-DM-03 | D-DM-10 |
| `EvtFaultPoller` | 구현된 그대로 Event 마감 실패의 보고 경로로 남는다. | — | 변경 없음 | D-DM-10 |
| Event 런타임 | Event 객체를 만들고 Event 폴러를 시작한다. | 더 이상 모니터를 만들지 않는다. | 변경 | D-DM-03 |
| TIMPANI-N main | 시작할 때 TT 완료 객체를 만들어 초기화하고, TT 릴리스 로그와 소유자 표를 만든다. 모든 모드에서 모니터를 시작하고 그다음에 보고 스레드들을 시작한다. 정지할 때는 모니터보다 보고 스레드들을 먼저 정지한다(§4.6). | — | 변경 | D-DM-03, D-DM-06 |
| `fentry/futex_wake` 프로그램과 마커(`sample-apps/src/tt_completion.h`) | D-DM-07 옵션 B에서는 아무것도 하지 않는다. 이 프로그램과 마커는 완료 기록을 도입하는 바로 그 단계에서 제거된다. [Current] TT Job의 유일한 판정 주체이며, Job이 끝날 때 판정한다. | TT 마감 판정을 하지 않는다. | 제거 (approved): 옵션 B, OI-DM-05 | D-DM-07 |
| `/timpani_ttsched`, `/timpani_evt`, `/timpani_data`, protobuf 메시지, Pullpiri | 현재와 같다. | 레이아웃, 크기, 버전, 매핑, 필드, 공개 함수 어느 것도 바뀌지 않는다. | 변경 없음 | D-DM-01, D-DM-06, D-DM-10, D-DM-12 |
| TIMPANI-O | TT 슬롯의 `deadline_us`에 슬롯 시작부터 주기 시작 + D까지의 시간을 보낸다(§8). | protobuf 메시지와 CBS 항목을 바꾸지 않는다. | 값 변경 (approved), OI-DM-14 | D-DM-04 |

## 3. 스레드

| 스레드 | 정책과 우선순위 | 실시간 경로 규칙 | CPU |
|:--|:--|:--|:--|
| Timer Master: TT 슬롯이 있는 CPU마다 스레드 하나(레거시 모드), 또는 상주 스레드 하나(011 Phase 0 모드) | `SCHED_FIFO` 99 [Current] | 추가되는 것은 wait-free 저장뿐이다: 락, 시스템 콜, 힙 할당이 없다(approved, OI-DM-03). 레거시 모드에서는 쓰기 주체들이 기존 `schedule_mutex_`로 직렬화된다. 이 뮤텍스는 레거시 릴리스 경로가 잡는다 [Current]. 새 락은 없다. | 비격리 |
| Replenisher | `SCHED_FIFO` 98 [Current] | 변경 없음. | 비격리 |
| 모니터 스레드(`DeadlineMonitor`) | `SCHED_FIFO` 97 (candidate). Timer Master와 Replenisher보다 낮다. [Current] 스레드가 스스로 97을 설정한다. | 스캔 경로: 힙 할당, 락, 블로킹 I/O, gRPC, 로그 출력이 없다. 쓰는 커널 서비스는 스캔당 시계 읽기 두 번과 절대 시각 수면뿐이다. 주기 1 ms (candidate). | 비격리. 서비스 유닛이 강제한다 (approved), OI-DM-10 |
| TT 마감 실패 보고 스레드 | 자체 스케줄링 정책을 설정하지 않으며, 모니터 우선순위보다 낮게 실행된다. 주기 100 ms (candidate). | 감지 경로에 있지 않다. `FaultMonitor`의 뮤텍스를 잡고 노드 로그에 쓴다. | 비격리 |
| `EvtFaultPoller` | [Current] 자체 스케줄링 정책을 설정하지 않으며, 데몬 프로세스의 정책으로 실행된다. 주기 100 ms. | 감지 경로에 있지 않다. 변경 없음. | 비격리 |
| `FaultMonitor` 폴 스레드 | [Current] 자체 스케줄링 정책을 설정하지 않는다. | 감지 경로에 있지 않다. 변경 없음. | 비격리 |
| 애플리케이션의 TT 워커 스레드(`libttsched`) | 현재와 같다. 이 설계는 아무것도 설정하지 않는다. | 종료 쓰기는 블로킹 시스템 콜을 하지 않는다. 그 시계 읽기는 타깃 커널에서 vDSO를 쓴다(전제 조건. OI-DM-06으로 확인한다). | 격리 |

우선순위 99, 98, 97은 코드의 값이다 [Current] (`timpani-n/src/timer_master.cpp`, `timpani-n/src/replenisher.h`, `timpani-n/src/deadline_monitor.h`). [Current] 서비스 유닛 `timpani-n/timpani-n.service`는 `CPUSchedulingPolicy=fifo`를 우선순위 50으로 설정하며 CPU 목록은 없다. 이는 유닛 파일에서 읽은 것이며 타깃에서 확인하지 않았다. OI-DM-10의 배치에는 이 유닛에 CPU 목록이 필요하며, 목록은 노드에 따라 다르다. 자체 스케줄링 정책을 설정하지 않는 스레드는 데몬 프로세스의 정책으로 실행된다. 그래서 이 문서는 `EvtFaultPoller`나 TT 마감 실패 보고 스레드를 "비실시간"이라고 부르지 않는다. 둘 다 감지 경로에 있지 않고, 자체 스케줄링 정책을 설정하지 않으며, 모니터 우선순위보다 낮게 실행되는 보고 스레드다. Timer Master 게시 단계의 스레드도 자체 스케줄링 정책을 설정하지 않는다 [Current]. 그 단계는 릴리스 경로에 있지 않다. §9의 카운터는 스캔 경로 밖에서 노드 로그에 쓴다. [Current] `DeadlineMonitor::loop()`는 시계 읽기나 수면이 실패하면 종류마다 한 번씩 오류 스트림에 한 줄을 쓴다(`timpani-n/src/deadline_monitor.cpp`). 설계는 이 줄을 스캔 경로 밖으로 옮긴다: 스캔 경로는 플래그를 설정하고, 감지 경로 밖의 스레드가 그 줄을 쓴다. P1은 스캔 주기, 우선순위, 감지 상한에 이 문서 세트의 값을 쓴다. 최종값과 스캔 비용은 타깃 PoC(OI-DM-06) 뒤에 확정한다. 그 측정은 P2다.

## 4. 런타임 시퀀스

그림에서 "c"는 한 태스크의 릴리스 카운터다. "이후가 아님"은 `<=`를 뜻하고, "이후"는 `>`를 뜻한다.

### 4.1 정시에 끝나는 TT Job

```mermaid
sequenceDiagram
  participant TM as Timer Master
  participant RL as TT 릴리스 로그
  participant LIB as TT 워커 안의 libttsched
  participant CO as TT 완료 객체
  participant DM as TT 마감 소스를 가진 모니터
  TM->>LIB: /timpani_ttsched에 릴리스 기록 c
  TM->>RL: TT 게시 세대와 t_dl을 담은 릴리스 c의 항목
  TM->>LIB: futex 깨움
  Note over LIB: Job c를 취득하고 인덱스, TT 게시 세대, 카운터를 보관한 뒤 Job을 실행한다
  LIB->>CO: 다음 ttsched_wait 호출에서: c의 종료 진행 중
  LIB->>LIB: CLOCK_TAI 읽기
  LIB->>CO: t_end와 완료
  DM->>RL: 다음 스캔: 항목 c 읽기
  DM->>CO: Job c의 종료 읽기
  Note over DM: 유효한 종료이고 t_end가 t_dl 이후가 아님: on_time + 1, 커서는 c + 1로 옮겨 간다
```

Job의 식별자는 (릴리스의 TT 게시 세대, 태스크 인덱스, 릴리스 카운터)이며, 그 `t_dl`은 릴리스 로그 항목에서 온다(D-DM-04; SRS-013-FR-N-007). Job은 종료가 쓰인 뒤의 첫 스캔에서 판정된다. 판정은 `t_end`를 쓰므로 그 스캔의 시각은 판정을 바꾸지 않는다(SRS-013-FR-N-011). 릴리스 로그 항목은 futex 깨움보다 먼저 쓴다. 저장 하나하나의 순서는 LLD-013에 있다. 종료를 쓰기 전에 라이브러리는 종료 쓰기 가드를 확인한다. 곧 자기 슬롯의 바인드 워드와 객체 헤더의 인스턴스 식별자가 마지막 바인드 때의 값과 여전히 같아야 하며, 그렇지 않으면 아무것도 쓰지 않는다(D-DM-06). [Current] Timer Master는 릴리스 기록을 게시하고 태스크를 깨우며, 라이브러리는 자신이 취득한 Job의 마감을 스레드 로컬 메모리에 보관한다(`timpani-n/src/timer_master.cpp`, `sample-apps/src/libttsched.c`).

### 4.2 끝나지 않는 TT Job: 만료부터 DMISS 보고까지

```mermaid
sequenceDiagram
  participant TM as Timer Master
  participant LIB as TT 워커 안의 libttsched
  participant DM as TT 마감 소스를 가진 모니터
  participant REP as TT 마감 실패 보고 스레드
  participant FM as FaultMonitor
  participant O as TIMPANI-O
  TM->>LIB: 릴리스 c, TT 릴리스 로그에 항목 c도 함께
  Note over LIB: Job c가 끝나지 않는다: busy loop, 블록됨, 또는 프로세스가 사라짐. 종료는 쓰이지 않는다
  loop 스캔마다, 1 ms (candidate)
    DM->>DM: CLOCK_TAI를 한 번 읽고, 항목 c와 그 완료 기록을 읽는다
    Note over DM: 종료가 없고 now가 t_dl 이후가 아님: Job c는 열린 채로 남는다
    Note over DM: 종료가 없고 now가 t_dl 이후: expired + 1, 커서는 c + 1로 옮겨 간다
  end
  Note over TM,DM: 시작되지 않는 그 뒤의 릴리스는 각각 자기 t_dl에서 만료된다 (D-DM-08)
  loop 100 ms마다 (candidate)
    REP->>DM: 각 슬롯의 소유자 epoch와 마감 실패 계수 읽기
    REP->>FM: 워크로드 해시, 태스크 해시, 증가분으로 add_dmiss
  end
  Note over FM: 기존 규칙: 계수가 current_limit보다 크고, 한도가 0보다 크고, 워크로드가 아직 보고되지 않음
  FM->>O: FaultType이 DMISS인 FaultInfo, 기존 메시지
```

감지는 워커에 의존하지 않는다. 감지는 `t_dl` 뒤로 스캔 주기 하나에 모니터 스레드의 깨움 지연을 더한 시간 안에 일어난다. 상한 2 ms는 (candidate)다(SRS-013-FR-N-002). 보고는 계수가 한도를 넘은 뒤 보고 스레드 주기 하나 안에 뒤따른다. D-DM-08에 수치를 넣은 예가 있다. `FaultMonitor`부터의 경로는 지금의 경로 그대로다. [Current] 코드에서는 이 Job에 대해 아무 이벤트도 생기지 않는다. BPF 프로그램이 Job이 끝날 때에만 판정하기 때문이다(`timpani-n/src/bpf/timpani.bpf.c`).

### 4.3 늦은 종료, 그리고 스캔 시점의 종료 진행 중

```mermaid
sequenceDiagram
  participant LIB as TT 워커 안의 libttsched
  participant CO as TT 완료 객체
  participant DM as TT 마감 소스를 가진 모니터
  alt 스캔이 만료를 세기 전에 늦은 종료가 쓰인다
    LIB->>CO: c의 종료 진행 중, 이어서 t_dl 이후인 t_end와 완료
    DM->>CO: 스캔이 유효한 종료를 읽는다
    Note over DM: t_end가 t_dl 이후: late + 1
  else 스캔 시점에 종료가 진행 중이다
    LIB->>CO: c의 종료 진행 중
    LIB->>LIB: CLOCK_TAI 읽기: t_end가 t_dl 이후가 아님. 다음 저장 전에 스레드가 선점된다
    DM->>CO: now가 t_dl 이후인 스캔이 진행 중을 읽는다
    Note over DM: 이 스캔에서는 판정하지 않는다
    LIB->>CO: t_end와 완료
    DM->>CO: 다음 스캔이 유효한 종료를 읽는다
    Note over DM: t_end가 t_dl 이후가 아님: on_time + 1
  else 종료가 8 스캔 (candidate) 동안 진행 중으로 남는다
    Note over DM: 판정 없이 닫음: unjudged + 1, 커서는 다음으로 옮겨 간다
  else 만료 판정 뒤에 종료가 쓰인다
    LIB->>CO: t_end가 t_dl 이후인 c의 종료
    Note over DM: 다시 읽지 않는다: 커서가 항목 c를 이미 지났다
  end
```

늦은 종료와 만료는 각각 마감 실패 한 건이다. Job이 두 카운터 중 어느 쪽에 들어가는지는 `t_dl` 뒤의 첫 스캔 전에 종료가 쓰이는지에만 달려 있다. 라이브러리는 "진행 중"을 BUSY 저장으로 기록하며, BUSY 저장은 라이브러리가 시계를 읽기 전에 보이게 된다. 그래서 스캔이 `now > t_dl`에서 종료를 보지 못한 Job은 `t_end > t_dl`로만 끝날 수 있다. 그 이유와 수치를 넣은 세 가지 경우는 D-DM-06에 있다(SRS-013-FR-L-002, SRS-013-FR-N-012, SRS-013-FR-G-004). BUSY에서 죽은 쓰기 주체는 8 스캔 (candidate) 한도가 지난 뒤 자기 Job에 대해서만 `unjudged`를 내며, 그 뒤의 릴리스는 AC-013-06이 말하는 대로 `expired`가 된다.

### 4.4 시작되지 않는 릴리스가 있는 초과 실행

```mermaid
sequenceDiagram
  participant TM as Timer Master
  participant LIB as TT 워커 안의 libttsched
  participant CO as TT 완료 객체
  participant DM as TT 마감 소스를 가진 모니터
  TM->>LIB: 릴리스 c
  Note over LIB: Job c가 다음 릴리스를 지나서도 실행된다
  TM->>LIB: 릴리스 c + 1: 릴리스 로그 항목과 릴리스 기록, futex에 대기자 없음
  LIB->>CO: 다음 ttsched_wait 호출에서: t_end를 담은 c의 종료
  Note over LIB: 카운터 스냅샷을 새로 뜬다: 릴리스 c + 1은 시작되지 않는다
  Note over DM: Job c: 판정 규칙에 따라 on_time, late 또는 expired
  Note over DM: Job c + 1: 종료가 없고 now가 자기 t_dl 이후: expired + 1
  TM->>LIB: 릴리스 c + 2: 평소대로 취득한다
```

[Current] 라이브러리는 `ttsched_wait_next_period()` 호출마다 자기 카운터의 스냅샷을 새로 뜨고 다음 변화를 기다린다(`sample-apps/src/libttsched.c`). 그래서 일반 TT 태스크의 이전 Job이 아직 실행 중일 때 게시된 릴리스는 결코 시작되지 않는다. 이 설계는 그 동작을 바꾸지 않는다. 그런 릴리스는 그 릴리스의 `t_dl`에서 센다(SRS-013-FR-N-013). 한 태스크의 항목은 릴리스 순서대로 판정하므로, 항목 c + 1은 항목 c 뒤에 판정된다. 계수 규칙과 그 두 가지 결과는 (approved)이다(OI-DM-04; D-DM-08).

### 4.5 태스크를 유지하는 테이블 갱신과 태스크를 제거하는 테이블 갱신

```mermaid
sequenceDiagram
  participant TM as Timer Master 게시 단계
  participant OT as 소유자 표
  participant DM as TT 마감 소스를 가진 모니터
  participant REP as TT 마감 실패 보고 스레드
  TM->>OT: 새 TT 게시: 각 슬롯의 소유자, 소유자가 바뀐 곳은 소유자 epoch + 1
  alt 슬롯이 소유자를 유지한다
    Note over DM: 소유자 epoch 변화 없음: 바인드 상태와 커서가 이어지고, 열린 Job은 평소대로 정확히 한 번 판정된다
  else 슬롯이 다른 소유자를 받거나 해제되거나, 은퇴 표식이 설정된다
    DM->>DM: 커서부터 가장 새 항목까지의 항목: closed_by_update
    Note over DM: 태스크는 바인드되지 않은 상태가 된다. 카운터는 은퇴 표식 때가 아니라 새 소유자 epoch가 올 때 다시 시작한다
    REP->>REP: 떠난 소유자의 계수는 FaultMonitor가 아니라 노드 로그로 간다
  end
```

Timer Master는 소유자 표를 레거시 모드에서는 `set_schedule_table()` 안에서, 011 Phase 0 모드에서는 인계의 조정자 단계에서 쓰며, 상주 실시간 스레드에서는 결코 쓰지 않는다(SRS-013-FR-N-008). 은퇴 표식은 레거시 모드에서 새 게시 없이 워크로드를 제거하는 경우(복구 STOP)를 다룬다. 은퇴 표식에서는 열린 항목을 닫지만, 카운터는 슬롯의 소유자 epoch에 속한 채로 남는다. 카운터는 다음 TT 게시가 슬롯에 새 소유자 epoch를 줄 때에만 다시 시작한다. Phase 0 모드에서는 전환 시점에 실행 가능한 TT 태스크가 없지만, 블록된 Job이나 워커가 사라진 Job은 여전히 열려 있을 수 있다. 같은 규칙이 이 경우를 다룬다(D-DM-11; SRS-013-FR-N-010, SRS-013-FR-N-014). [Current] `FaultMonitor::clear_state()`는 테이블을 적용할 때마다 보고 계수, 한도, 게이트를 지운다(`timpani-n/src/fault_monitor.cpp`). P1은 유지되는 워크로드에도 이 규칙을 그대로 쓴다 (approved, OI-DM-09). 이슈 #60의 레거시 경합은 OI-DM-13으로 이어받는다. [Current] 레거시 모드에서는 테이블 게시 전후의 릴리스를 클라이언트가 취득하지 못할 수 있다(`sample-apps/src/libttsched.c`, `timpani-n/src/timer_master.cpp`; 코드에서 읽은 것이며 실행해 보지는 않았다). 게시가 일어나면 클라이언트가 아직 읽지 않은 릴리스는 라이브러리에게 낡은(stale) 것이 되므로, 그 릴리스는 결코 시작되지 않는다. 유지되고 바인드된 태스크의 그런 릴리스는 로그 항목이 있고 종료가 없으므로, 그 릴리스의 `t_dl`에서 `expired`로 센다. 이 설계는 이에 대한 규칙을 추가하지 않는다. 이 한계는 OI-DM-13에 속한다.

### 4.6 시작과 정지 순서

```mermaid
sequenceDiagram
  participant M as TIMPANI-N main
  participant CO as TT 완료 객체
  participant EV as Event 런타임
  participant DM as 모니터 스레드
  participant REP as TT 마감 실패 보고 스레드
  M->>CO: 생성하거나 제자리에서 재사용하고, 초기화한다: 매직 값 0, 모든 슬롯을 0으로 채움, 새 인스턴스 식별자, 매직 값 유효
  Note over M: TT 릴리스 로그와 소유자 표는 첫 테이블보다 먼저 존재한다
  M->>EV: Event 객체 생성, 011 Phase 0 모드에서는 하지 않는다
  M->>DM: 고정 목록으로 시작: TT 마감 소스, 그리고 Event 객체가 있으면 EVT 마감 소스
  M->>EV: Event 객체가 있으면 Event 폴러 시작
  M->>REP: TT 마감 실패 보고 스레드 시작
  Note over M,REP: 운용
  M->>EV: Event 폴러 정지
  M->>REP: TT 마감 실패 보고 스레드 정지
  M->>DM: 모니터 정지
  Note over M,REP: 모니터가 정지한 뒤: 아래 두 단계, 그 순서는 이 설계가 정하지 않는다
  M->>EV: Event 객체 제거
  M->>CO: 매직 값을 0으로 설정
```

[Current] Event 런타임은 Event 객체, 그다음 모니터, 그다음 폴러를 만들며, TIMPANI-N은 011 Phase 0 모드에서 Event 런타임을 시작하지 않는다. [Current] 정지할 때 Event 런타임은 폴러, 그다음 모니터를 정지시키고, 그 뒤에 객체를 제거한다(`timpani-n/src/evt_runtime.cpp`, `timpani-n/src/main.cpp`). 설계에서는 TIMPANI-N이 모니터를 직접 시작하고, 그다음에 보고 스레드들(`EvtFaultPoller`, TT 마감 실패 보고 스레드)을 시작한다. 정지 순서는 보고 스레드들, 그다음 모니터다. 모니터가 정지한 뒤 Event 객체를 제거하고 TT 완료 객체의 매직 값을 0으로 설정한다. 이 두 단계의 순서는 이 설계가 정하지 않는다. 폴러, 모니터, Event 객체에 대해서는 지금의 순서가 그대로 유지된다. 모니터가 시작되지 않으면 008 규칙이 말하는 대로 Event 객체를 제거한다(D-DM-03; SRS-013-FR-N-003). 데몬이 시작할 때마다 TIMPANI-N은 TT 완료 객체를 초기화한다. 먼저 매직 값을 0으로 설정하고, 모든 슬롯을 0으로 채우고, 새 인스턴스 식별자를 쓴 다음 매직 값을 유효하게 만든다. TIMPANI-N은 이 시작 단계와 정지할 때에만 객체에 쓴다. 매직 값을 0으로 설정하는 단계는 모니터가 정지한 뒤에 온다. 라이브러리는 바인드할 때마다 인스턴스 식별자를 확인하므로, 재시작 뒤에는 새 인스턴스 식별자를 보고 다시 바인드한다. 데몬이 중단된 동안 열려 있던 Job은 P1에서 판정하지 않는다(SRS-013-IF-001, SRS-013-IF-003). 종료 쓰기 가드가 있으므로, 슬롯의 이전 소유자의 클라이언트와 데몬 재시작 전에 Job을 취득한 클라이언트는 다른 소유자나 다른 데몬 실행이 사용하는 슬롯에 쓸 수 없다. 다만 가드와 저장 사이의 구간은 예외다(LLD-013 §11). 두 가지 한계는 OI-DM-12에 남는다. 하나는 데몬이 슬롯을 초기화하기 전에 가드를 통과하고 초기화한 뒤에 저장하는 종료 쓰기다. 다른 하나는 009 wait 함수로만 대기하는 태스크로, 이 태스크는 애플리케이션이 `ttsched_init()`을 호출한 뒤에야 다시 바인드한다.

## 5. 모드

| 모드 | 목록의 마감 소스 | 이 모드에 고유한 점 |
|:--|:--|:--|
| 레거시 Timer Master 스레드 | TT; Event 객체가 있으면 EVT | 릴리스 로그의 쓰기 주체는 CPU별 스레드이며, 기존 `schedule_mutex_`로 직렬화된다. [Current] 레거시 릴리스 경로는 이 락을 잡는다. 소유자 표는 `set_schedule_table()` 안에서 쓴다. 은퇴 표식은 새 게시가 없는 제거를 다룬다. [Current] TAI 오프셋은 슬롯 수면마다 그 전에 읽는다. 이슈 #60의 경합은 이어받는다(OI-DM-13). 테이블 게시 전후의 릴리스는 클라이언트가 취득하지 못할 수 있으며, 그러면 유지되는 태스크에서는 `expired`로 센다(§4.5, OI-DM-13). |
| 011 Phase 0 상주 스레드 | TT만 | 릴리스 로그의 쓰기 주체가 하나이며 락이 없다. 소유자 표는 인계의 조정자 단계에서 쓴다. [Current] 이 모드에는 Event 객체도 모니터 스레드도 없다. 이 모드의 모니터 스레드는 (approved)이다(OI-DM-03). [Current] TAI 오프셋은 상주 스레드가 시작할 때 한 번 읽는다. |
| TT가 없는 노드 | TT; Event 객체가 있으면 EVT | 모든 슬롯이 미사용이며, 미사용 슬롯은 스캔하지 않는다. Event 경로는 008과 같이 동작한다. |
| Event 객체가 없는 노드(011 Phase 0 모드이거나, 객체가 생성되지 않은 경우) | TT만 | 모니터는 TT 마감 소스로 실행된다. Event 폴러는 실행되지 않는다. |
| TT 완료 객체를 사용할 수 없는 경우 | TT; Event 객체가 있으면 EVT | TIMPANI-N은 이를 로그에 남기고, TT와 Event 동작은 계속된다. 모든 TT 태스크는 바인드되지 않은 상태다: 그 릴리스는 `unbound`로 세고, TT 마감은 판정하지 않는다(SRS-013-FR-N-018). 객체를 매핑하지 않은 라이브러리는 아무것도 쓰지 않는다(SRS-013-FR-L-004). |

TT 태스크는 그 클라이언트가 슬롯의 현재 소유자에 대해 유효한 바인드 워드를 썼을 때 바인드된 것이다(SRS-013-FR-N-009, SRS-013-FR-L-003). 바인드되지 않은 태스크(아직 프로세스가 없거나, 클라이언트가 이전 라이브러리로 빌드된 경우)는 어느 모드에서도 판정하지 않으며, TIMPANI-N은 이를 한 번 로그에 남긴다(D-DM-07). 마감 소스 목록은 모니터가 시작할 때 고정된다. 데몬이 실행되는 동안 모드는 바뀌지 않는다.

## 6. EVT 마감 소스

Event 경로는 자신의 규칙, 기록, 보고 경로를 유지한다(D-DM-01; SRS-013-FR-N-004, SRS-013-IF-005). 바뀌는 것은 누가 모니터 스레드를 시작하는가와 그 스레드가 무엇을 받는가다. [Current] 열의 모든 셀은 `a912c6b` 시점의 `develop_1.0` 코드에 관한 서술이다.

| 항목 | [Current] | 설계 |
|:--|:--|:--|
| 스캔 | `deadline_scan()`은 `/timpani_evt`에서 이름이 있는 모든 슬롯의 모든 기록에 `timpani_evt_shm_mark_missed()`를 적용하며, 스캔마다 `CLOCK_MONOTONIC` 시각 하나를 쓴다(`timpani-n/src/deadline_monitor.cpp`). | 같은 스캔이며, 모니터 코어가 EVT 마감 소스로 호출한다. |
| 판정 | MISSED는 기록 워드에 대한 compare-and-swap 한 번으로, Job당 한 번 설정된다(DDR-008 D-20 규칙 5와 6). | 변경 없음. |
| 모니터를 만드는 주체 | Event 런타임이 Event 객체로 `DeadlineMonitor`를 생성한다(`timpani-n/src/evt_runtime.cpp`). | TIMPANI-N main이 마감 소스 목록으로 모니터를 시작한다(D-DM-03). |
| Event 객체가 없을 때 | 모니터 스레드가 실행되지 않는다. | 모니터는 TT 마감 소스만으로 실행된다. |
| 보고 | `EvtFaultPoller`가 100 ms마다 슬롯 카운터를 읽고 공통 게이트를 거쳐 보고한다. | 변경 없음. |
| 자기 점검 | 모니터는 자신의 늦은 스캔을 세지 않는다. | `scans`와 `scan_overrun`은 모니터 카운터이며 스캔 전체를 다룬다(D-DM-13). |

## 7. Data-Driven (009)

- **TT Job으로 다루는 L1 Pipeline Task.** L1 Pipeline Task는 TT 태스크다. Timer Master가 그 태스크에 게시하는 릴리스 하나하나가 TT Job이며, 그 종료는 일반 TT Job과 같은 라이브러리 내부 종료 경로를 거친다(D-DM-12 (a) 부분; SRS-013-FR-L-006). [Current] 009의 wait 함수 `ttsched_wait_data`와 `ttsched_wait_data_until`은 일반 wait와 같은 마커를 보낸다(`sample-apps/src/libttsched.c`).
- **보류된 릴리스.** 009가 릴리스를 보류하는 슬롯에서는 TT Job이 생기지 않는다. 빠진 릴리스는 009 Phase 2의 `DATA_TIMEOUT`과 backlog 주제이며, 이 설계의 마감 실패가 아니다.
- **P1의 한계.** 이 부분은 명세만 한다. 타깃에서는 009의 TIMPANI-N 쪽이 생긴 뒤에야 확인할 수 있다. [Current] `timpani-n/src` 아래의 어떤 파일도 `/timpani_data`를 참조하지 않는다.
- **009 변경 없음.** 이 설계는 `/timpani_data`에 필드를 추가하지 않으며 009의 공개 함수를 바꾸지 않는다(SRS-013-FR-L-005, SRS-013-IF-005).

체인 마감 소스는 P2이며, 009 담당자와 함께 정할 (open) 항목이다(OI-DM-08). 나중에 마감 소스 목록에 들어간다. D-DM-12 (b) 부분은 체인 마감 소스에 필요한 것만 정하며, REQ-013-CHN-003이 이 입력을 나열한다. TIMPANI-O는 체인 식별자, 그 Source와 Sink, 상대 종단 간 마감을 전달한다(protobuf 필드, 승인 필요). 노드는 `t_dl` = 기준 시각 + `D_chain`을 계산한다. 체인 인스턴스 식별자에는 TT 게시 세대가 들어간다. Sink는 `t_end`가 든 종료 기록을 쓴다. terminal Sink는 `/timpani_data`를 읽기 전용으로 attach할 수 있다(LLD-009 §2.4; SRS-009 §2, SHM Writer Trust Boundary). REQ-009 CON-DD-07은 세 객체의 쓰기 권한을 서로 독립으로 유지한다. 체인이 노드를 넘으면 시각은 `CLOCK_TAI` 기준이다. 기준 시각은 (open)이다. D-DM-12 (c) 부분의 권고는 Source Job의 기준 시각(L1 Source는 그 TT Job의 기준 시각, D-DM-04; L2 Source는 도달)이다.

## 8. 시간 기준

모니터는 각 기록을 그 `t_dl`의 시계로 판정하며 아무것도 변환하지 않는다(D-DM-09; SRS-013-FR-G-009).

| 시각 | 시계 | 시계를 읽는 주체 | 표시 |
|:--|:--|:--|:--|
| TT 릴리스 수면과 `epoch_ns` | `CLOCK_REALTIME` | Timer Master | [Current]; P1에서 변경 없음 |
| TT `t_dl`(`deadline_ns`) | `CLOCK_TAI`: 주기 시작 + 커널 TAI 오프셋 + D | Timer Master | (approved), OI-DM-14. 합은 계획된 슬롯 시작 + 커널 TAI 오프셋 + 슬롯의 `deadline_us`이며, TIMPANI-O가 이에 맞는 `deadline_us`를 보낸다(D-DM-04). [Current] 계획된 슬롯 시작 + 커널 TAI 오프셋 + D |
| TT `t_end` | `CLOCK_TAI` | `libttsched`, Job이 종료할 때 | (approved). [Current] BPF 프로그램이 `bpf_ktime_get_tai_ns()`로 종료 시각을 찍는다. |
| TT 판정의 `now` | `CLOCK_TAI` | 모니터, 스캔마다 한 번 | 없음; 이 설계에서 새로 생긴다 |
| Event의 `t_arr`, `t_dl`, 종료 | `CLOCK_MONOTONIC` | `libtimpani_evt`를 통한 게시자와 워커 | [Current]; 변경 없음 |
| Event 판정의 `now` | `CLOCK_MONOTONIC` | 모니터, 스캔마다 한 번 | [Current]; 변경 없음 |
| 체인의 `t_dl`과 `t_end` | 체인이 노드를 넘으면 `CLOCK_TAI` | 정의되지 않음 | P2, (open) |

**P1 전제 조건.** 시계 스텝과 커널 TAI 오프셋 설정은 스케줄링이 시작되기 전에만 한다. 그 뒤에는 시계를 서서히 조정(slew)만 한다. 운용 중의 시계 스텝이나 TAI 오프셋 변경은 P1에서 잘못된 판정을 낼 수 있다. 감지와 게이팅은 P2이며, Timer Master의 오프셋 갱신도 함께 P2다(OI-DM-07). 시작 전에 설정한 TAI 오프셋이 0이 아니어도 P1에서 판정은 올바라야 한다(AC-013-10). 애플리케이션 코드는 TT Job의 종료를 위해 시계를 읽지 않는다.

## 9. 계수와 보고

| 카운터 | 유지 단위 | 의미 | DMISS로 보고 |
|:--|:--|:--|:--|
| `released` | TT 태스크 | 그 태스크의 TT 릴리스 | 아니오 |
| `on_time` | TT 태스크 | 유효한 종료가 있고 `t_end <= t_dl`인 Job | 아니오 |
| `late` | TT 태스크 | 유효한 종료가 있고 `t_end > t_dl`인 Job | 예 |
| `expired` | TT 태스크 | `now > t_dl`에 종료가 없는 Job | 예 |
| `unjudged` | TT 태스크 | 판정 전에 릴리스 로그 항목이나 완료 기록이 덮어쓰였거나, 종료가 종료 진행 중 상태로 남았거나, 태스크가 "not monitorable"인 경우 | 보고하지 않음 |
| `closed_by_update` | TT 태스크 | 소유자가 슬롯을 떠났거나 은퇴 표식이 설정된 것을 스캔이 볼 때 판정하지 않는 릴리스: 이전 소유자의 열린 Job과, 그 스캔 전에 그 슬롯에 대해 로그에 기록된 모든 릴리스 | 보고하지 않음 |
| `unbound` | TT 태스크 | 바인드된 클라이언트가 없는 태스크의 릴리스 | 보고하지 않음 |
| `scans`, `scan_overrun` | 모니터 | 수행한 스캔 수, 그리고 한 주기 넘게 늦게 시작한 스캔 수 | 보고하지 않음 |

- **카운터.** 카운터는 TIMPANI-N의 전용 메모리이며 노드 로그로 나간다(SRS-013-FR-N-017). 보고 경로가 끊겨 있을 때에도 모든 마감 실패를 담는다. 태스크의 카운터는 그 슬롯의 소유자 epoch가 바뀔 때에만 다시 시작한다. 은퇴 표식은 카운터를 초기화하지 않는다(§4.5). TT 릴리스 로그가 파라미터를 담을 수 없는 태스크는 TT 게시마다 한 번 "not monitorable"로 로그에 남긴다(SRS-013-FR-N-006, SRS-013-FR-N-015).
- **보고 스레드.** TT 마감 실패 보고 스레드는 슬롯의 소유자 epoch와 마감 실패 계수를 일관된 한 쌍으로 읽는다. 소유자 표가 알려 주는 소유자 아래에서 생긴 증가분에 대해, 워크로드 해시, 태스크 해시, 증가분으로 `add_dmiss`를 호출한다(SRS-013-FR-N-016).
- **FaultMonitor 진입점.** 추가되는 공개 메서드 `FaultMonitor::add_dmiss`는 (approved)이다(OI-DM-03). `add_dmiss`는 기존 뮤텍스 아래에서 증가분을 태스크별 DMISS 계수에 더한다. 그 뒤에는 지금의 규칙이 적용된다 [Current]: 계수가 `current_limit`보다 크고 한도가 0보다 크면 보고하며, TT와 L2가 함께 쓰는 `DmissReportGate`를 거쳐 워크로드당 한 번 보고한다(`timpani-n/src/fault_monitor.cpp`, `timpani-n/src/dmiss_report_gate.h`).
- **Pullpiri가 보는 것.** 새로운 것은 없다: 같은 FaultInfo 메시지, FaultType DMISS, 그리고 DDR-012 §4.3과 DDR-008 D-27의 보고 단위다. 보고는 만료와 늦은 종료를 구분하지 않으며, Job 식별자, 마감, 종료 시각을 싣지 않는다(SRS-013-FR-G-005, SRS-013-IF-004). [Current] TIMPANI-N에서 TIMPANI-O로 가는 메시지는 보고 시각을 싣는다(`timestamp_ns`, 보낼 때 설정된다). Pullpiri로 가는 메시지에는 시각 필드가 없다(`timpani-o/proto/node_control.proto`, `timpani-o/proto/schedinfo.proto`). 바뀌는 것은 어떤 Job을 세는가다. 끝나지 않는 TT Job과 시작되지 않는 릴리스를 이제 센다.
- **P2.** 보고에 싣는 마감 실패 상세, 미스 기록 큐, 유실된 보고의 재시도는 P2다(D-DM-10). Job 식별자와 Pullpiri로 가는 감지 시각에는 protobuf 변경이 필요하다. [Current] `FaultMonitor`는 테이블 적용 때마다 계수를 지운다(OI-DM-09).

## 10. 현재 코드와 이 설계

[Current] 열의 모든 셀은 `a912c6b` 시점의 `develop_1.0` 코드에 관한 서술이다.

| 영역 | [Current] | 설계 | 표시 |
|:--|:--|:--|:--|
| TT 판정 | Job이 종료할 때에만, BPF 프로그램 `fentry/futex_wake`에서 판정한다. 이벤트는 늦은 종료에만 낸다. 끝나지 않는 TT Job은 결코 보고되지 않는다(`timpani-n/src/bpf/timpani.bpf.c`). | 모니터 스레드가 `t_dl`과 종료 시점에 판정한다(§4.1~§4.4). | (approved); 아래 행 참조 |
| TT Job의 종료 | 호출 지점 세 곳의 마커 시스템 콜이며, 다음 `ttsched_wait_*()` 호출에서 보낸다. 시각은 BPF 프로그램이 읽는다(`sample-apps/src/libttsched.c`, `timpani-n/src/bpf/timpani.bpf.c`). | 라이브러리가 읽은 `t_end`가 든 완료 기록; 호출 지점 세 곳에 내부 헬퍼 하나. | (approved), OI-DM-02 |
| 마커와 훅 | `sample-apps/src/tt_completion.h`는 자신을 "to be replaced by #59"인 내부 계약이라고 부른다. 훅은 커널 BTF에 `futex_wake`가 있어야 하며, 훅의 본문은 모든 `futex_wake()`에서 실행된다. | 같은 단계에서 제거한다(D-DM-07 옵션 B). | (approved), OI-DM-05 |
| Timer Master 릴리스 경로 | 두 모드 모두에서, 덮어쓰기만 하는 기록 `releases[idx]`를 게시하고 태스크를 깨운다(`timpani-n/src/timer_master.cpp`). | 여기에 더해 릴리스마다 TT 릴리스 로그 항목 하나를 쓰며, wait-free 저장만 쓴다. `TimerMaster`는 생성자 인자나 추가되는 공개 메서드 하나로 로그와 소유자 표를 받는다. | (approved), OI-DM-03 |
| `/timpani_ttsched` | 1296 바이트, 버전 2다. 라이브러리는 이를 읽기 전용으로 매핑한다(`sample-apps/src/libttsched.h`, `sample-apps/src/libttsched.c`). | 변경 없음(SRS-013-IF-005). | 없음 |
| 모니터 스레드 | `DeadlineMonitor`는 Event 객체만 받고 Event 런타임만 이를 생성하는데, Event 런타임은 011 Phase 0 모드에서 시작되지 않는다(`timpani-n/src/deadline_monitor.h`, `timpani-n/src/evt_runtime.cpp`, `timpani-n/src/main.cpp`). | 마감 소스 목록을 받으며, 모든 모드에서 TIMPANI-N main이 시작한다. | (approved), OI-DM-03: 변경된 생성자와 Phase 0 모드 부분 |
| TT 마감 실패 계수 | `FaultMonitor`는 BPF 링 버퍼의 `FAULT_DMISS` 이벤트를 하나씩 센다(`timpani-n/src/fault_monitor.cpp`). | TT 마감 실패 보고 스레드가 `add_dmiss`로 카운터 증가분을 더한다. 링 버퍼는 BUDGET_EXCEED를 위해 남는다(SRS-013-FR-B-002). | `add_dmiss`는 (approved), OI-DM-03 |
| 보고 규칙 | 계수가 `current_limit`보다 크면, `DmissReportGate`를 거쳐 워크로드당 한 번; 테이블 적용 때마다 `clear_state()`. | 변경 없음. | P1에서는 없음 (approved), OI-DM-09; 유지되는 워크로드는 011 Phase 2 |
| 테이블 갱신 | TIMPANI-N은 TT Job의 기록을 두지 않는다. 보고 계수는 테이블 적용 때마다 지워진다. | Job은 자기 태스크에 남는다. 떠난 소유자의 Job은 판정 없이 닫힌다(§4.5). | 없음; 레거시 모드에서는 OI-DM-13 |
| 시계 | TT 릴리스 수면은 `CLOCK_REALTIME`, TT 마감과 BPF 스탬프는 `CLOCK_TAI`, Event 시각은 `CLOCK_MONOTONIC` 기준이다. | 각 기록은 그 `t_dl`의 시계로 판정한다(§8). | P1 전제 조건; P2 항목은 OI-DM-07 |
| 스레드 배치 | 자신의 CPU affinity를 설정하는 TIMPANI-N 스레드는 없다. | 모니터 스레드는 비격리 CPU에서 실행된다. | (approved), OI-DM-10: 서비스 유닛의 CPU 목록 |
| Data-driven (009) | 코드에는 클라이언트 라이브러리 쪽과 샘플 하나만 있다. `timpani-n/src` 아래의 어떤 파일도 `/timpani_data`를 참조하지 않는다. | L1 Pipeline Task를 TT Job으로 다루며, 명세만 한다. 체인 마감 소스는 P2다(§7). | 체인에 대해 (open), OI-DM-08 |
| TIMPANI-O 수용 판정과 TIMPANI-N 게시 | TIMPANI-O는 슬롯을 주기 시작 + D를 기준으로 배치한다(`timpani-o/src/global_scheduler.cpp`). TIMPANI-N은 슬롯 시작 + D를 게시한다. | 양쪽 모두 주기 시작 + D다. TIMPANI-O가 슬롯 시작부터 주기 시작 + D까지의 시간을 보낸다. 모델은 이 값에 의존하지 않는다(D-DM-04). | (approved), OI-DM-14 |

이 표는 설계의 출발점이다. 작업 목록이 아니며, 어느 행이 구현되었다는 서술도 아니다.

## 11. 추적성

| 절 | SRS-013 요구사항 | 결정 |
|:--|:--|:--|
| §2 컴포넌트 | SRS-013-FR-G-006, SRS-013-FR-G-007, SRS-013-FR-N-001, SRS-013-FR-N-006, SRS-013-IF-002, SRS-013-IF-004, SRS-013-NFR-005 | D-DM-01, D-DM-03, D-DM-05, D-DM-06, D-DM-10 |
| §3 스레드 | SRS-013-NFR-001, SRS-013-NFR-002, SRS-013-NFR-003, SRS-013-NFR-004 | D-DM-14 |
| §4.1 정시 종료 | SRS-013-FR-G-001, SRS-013-FR-G-002, SRS-013-FR-G-003, SRS-013-FR-N-005, SRS-013-FR-N-007, SRS-013-FR-N-011, SRS-013-FR-L-001 | D-DM-02, D-DM-04, D-DM-05, D-DM-06 |
| §4.2 만료와 보고 | SRS-013-FR-N-002, SRS-013-FR-N-011, SRS-013-FR-N-016 | D-DM-02, D-DM-03, D-DM-10 |
| §4.3 늦은 종료, 종료 진행 중 | SRS-013-FR-G-004, SRS-013-FR-N-012, SRS-013-FR-L-002 | D-DM-06 |
| §4.4 초과 실행 | SRS-013-FR-N-013 | D-DM-08 |
| §4.5 테이블 갱신 | SRS-013-FR-N-008, SRS-013-FR-N-010, SRS-013-FR-N-014 | D-DM-11 |
| §4.6 시작과 정지 | SRS-013-FR-N-003, SRS-013-IF-001, SRS-013-IF-003 | D-DM-03, D-DM-06 |
| §5 모드 | SRS-013-FR-N-003, SRS-013-FR-N-009, SRS-013-FR-N-018, SRS-013-FR-L-003, SRS-013-FR-L-004 | D-DM-03, D-DM-07 |
| §6 EVT 마감 소스 | SRS-013-FR-G-003, SRS-013-FR-N-001, SRS-013-FR-N-004, SRS-013-IF-005 | D-DM-01, D-DM-03 |
| §7 Data-driven | SRS-013-FR-L-005, SRS-013-FR-L-006, SRS-013-IF-005 | D-DM-12 |
| §8 시간 기준 | SRS-013-FR-G-009 | D-DM-09 |
| §9 계수와 보고 | SRS-013-FR-G-005, SRS-013-FR-G-008, SRS-013-FR-N-015, SRS-013-FR-N-016, SRS-013-FR-N-017, SRS-013-IF-004 | D-DM-10, D-DM-13 |
| §10 현재 코드와 이 설계 | SRS-013-FR-L-007, SRS-013-FR-B-001, SRS-013-FR-B-002, SRS-013-FR-O-001 | D-DM-04, D-DM-07 |

SRS-013의 모든 요구사항은 적어도 한 행에 나온다. 수용 기준은 REQ-013 §5에 있다.

## 12. 미결 항목

이 문서는 항목을 정의하지 않는다. 항목 OI-DM-01~OI-DM-14와 그 결정은 REQ-013 §11에 있다. 아래 목록은 각 항목과 관련된 이 문서의 절을 든다.

- OI-DM-02, OI-DM-03, OI-DM-05(승인; 옵션 B): §1, §2, §3, §5, §8, §9, §10에서 (approved)로 표시된 모든 부분.
- OI-DM-04(TT 초과 실행 계수 규칙): §4.4. OI-DM-06(타깃 PoC): §3과 모든 (candidate) 수치, 그 가운데 §2의 `REL_LOG_DEPTH`와 `ring_depth`. OI-DM-07(P2의 시계 항목): §8. OI-DM-08(체인, 009 담당자와 함께): §7.
- OI-DM-09와 OI-DM-13(테이블 갱신): §4.5, §5, §9. OI-DM-10(모니터 스레드의 배치): §1.2와 §3. OI-DM-11과 OI-DM-12(신뢰 경계; 바인드된 클라이언트가 없는 태스크, 데몬 중단, 워커 종료(exit)): §2, §4.6, §5.
- OI-DM-01과 OI-DM-14(문서 세트의 번호와 이름; TT 마감의 기준점): 파일 이름과 ID; §8과 §10의 TT `t_dl` 값.

## 개정 이력 (Revision History)

| 버전 | 날짜 | 변경 내용 |
|:--|:--|:--|
| 0.1 | 2026-12-25 | 검토용 첫 초안(이슈 #59). |
| 0.2 | 2026-12-28 | OI-DM-01~OI-DM-14에 대한 프로젝트 리더 결정을 기록했다(REQ-013 §11). |
| 0.3 | 2026-12-30 | TT 마감 값을 TIMPANI-O가 정하는 것으로 고쳤다(주기 시작 + D, PR #134). 구현 상태를 갱신했다. |
