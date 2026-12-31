<!--
SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
SPDX-License-Identifier: MIT
-->

# LLD-013: Deadline Miss Monitor — 상세 설계 (Low-Level Design)

**날짜:** 2026-12-30
**버전:** 0.4
**상태:** 검토용 Draft다. 프로젝트 리더가 OI-DM-01~OI-DM-14를 결정했다(REQ-013 §11). PR [#127](https://github.com/eclipse-timpani/timpani26/pull/127)이 P1 부분을 구현하며, 여기의 세부 사항은 그 코드를 따른다. PR [#134](https://github.com/eclipse-timpani/timpani26/pull/134)는 TT 마감을 주기 시작 + D로 정한다(OI-DM-14). P1에서 빠진 것: 서비스 유닛의 CPU 목록(OI-DM-10). [Current] 표시가 있는 문장은 기준 코드, 즉 이 PR들 이전의 코드를 서술한다.
**작성:** Human + AI
**관련 이슈:** [Issue #59](https://github.com/eclipse-timpani/timpani26/issues/59)
**상위 문서:** [REQ-013](REQ-013-deadline-miss-monitor.md), [SRS-013](SRS-013-deadline-miss-monitor.md), [DDR-013](DDR-013-deadline-miss-monitor.md), [HLD-013](HLD-013-deadline-miss-monitor.md)
**관련 문서:** [DDR-008](DDR-008-event-driven-workload-support.md), [LLD-008](LLD-008-event-driven-workload-support.md), [DDR-009](DDR-009-data-driven-workload.md), [LLD-009](LLD-009-data-driven-workload.md), [DDR-011](DDR-011-runtime-table-update.md), [LLD-011](LLD-011-runtime-table-update.md), [DDR-012](DDR-012-fault-management.md)
**기준 코드:** `a912c6b` 시점의 `develop_1.0` (`timpani-n/`, `sample-apps/`)

> 이 문서는 TT 마감 소스와 그 주변 부분의 상세를 다룬다. 크기를 포함한 자료 구조, 각 필드를 누가 쓰고 누가 읽는지, 각 기록의 저장과 로드 순서, 의사 코드로 적은 스캔을 다룬다. `libttsched`, Timer Master, `DeadlineMonitor`, `FaultMonitor`, BPF 스케줄러의 변경과 상수, 경합, 테스트 접점도 다룬다. 결정은 DDR-013(D-DM-01~D-DM-14)에 있으며 여기서 다시 논하지 않는다. 요구사항은 SRS-013에 있다.
>
> **표시.** **[Current]** = `a912c6b` 시점의 `develop_1.0` 코드가 이렇게 동작한다. 이 문서 세트를 구현하기 전의 코드다. **(approved)** = 프로젝트 리더가 승인했다(REQ-013 §11). 결정되었다는 뜻이며, 코드에 있다는 뜻은 아니다. **(candidate)** = 측정하지 않았고 승인되지 않은 수치다. **(open)** = 009 담당자와 함께 P2에서 정한다(OI-DM-08).
>
> **스케치.** 코드 블록은 스케치다. 새 타입, 함수, 상수의 이름은 가칭이다. 다만 SRS-013이 쓰는 이름(`add_dmiss`, 카운터 이름, 가칭 `/timpani_ttjob`)은 예외다. 코딩 규칙: 저장소 스타일과 `.github/copilot-instructions.md`.

## 1. 범위와 읽는 법

이 문서는 TT 마감 소스의 P1을 다룬다: TT 릴리스 로그, 소유자 표, TT 완료 객체, TT 태스크 하나의 스캔, TT 마감 실패 보고 스레드, 그리고 마감 소스 목록을 가진 모니터 코어다. Event 기록과 그 규칙은 LLD-008의 것이며 바뀌지 않는다(D-DM-01). EVT 마감 소스는 그것들을 호출하기만 한다. 체인 마감 소스는 P2이며(D-DM-12) 여기에 상세가 없다.

- 구현하기 전의 코드에 관한 문장에는 [Current] 표시가 붙는다. TIMPANI 코드에 관한 문장에 이 표시가 없으면 그 문장은 설계를 서술한다. "Job"은 TT와 Event에만 쓰며, 필드 `tt_gen`은 항상 TT 게시 세대를 담는다.
- §2.1, §2.3, §3, §5, §6, §8은 (approved)인 항목을 서술한다. §7의 세 부분도 그렇다: 011 Phase 0 모드에서의 모니터 시작, 추가하는 메서드 `FaultMonitor::add_dmiss`, 바뀌는 `DeadlineMonitor` 생성자다. 항목은 다음과 같다. TT 완료 객체와 `libttsched` 내부의 변경(OI-DM-02). Timer Master 릴리스 경로에 더하는 것, 011 Phase 0 모드의 모니터 스레드, TIMPANI-N 내부에 추가하는 메서드(`FaultMonitor::add_dmiss`, `DeadlineMonitor` 생성자, 로그와 소유자 표를 `TimerMaster`에 넘겨주는 것)(OI-DM-03). 그리고 BPF 프로그램의 제거(OI-DM-05). (candidate)로 표시한 모든 수치는 P1에서 그대로 쓰며, 최종값은 OI-DM-06에서 정한다.
- TT 릴리스 로그, 소유자 표, 모니터 상태는 TIMPANI-N의 전용 메모리이며 ABI가 아니다. TT 완료 객체가 유일한 새 인터페이스다. `libttsched`와 TIMPANI-N은 함께 빌드하고 함께 쓴다(D-DM-07). 필드나 규칙을 "이 문서의 세부 사항"이라고 부른 곳은 상위 문서가 정하지 않은 것이다. 검토에서 알아볼 수 있도록 그렇게 이름 붙였다.

## 2. 자료 구조

### 2.1 TT 릴리스 로그 항목과 태스크별 링

Timer Master는 TT 릴리스마다 TT 릴리스 로그에 기록한다(D-DM-05) (approved). 태스크 인덱스 `idx`(0~31)마다 링이 하나 있다. 모든 필드의 읽기 주체는 모니터뿐이다.

| 필드 | 타입 | 바이트 | 쓰기 주체 | 의미 |
|:--|:--|:-:|:--|:--|
| `seq_word` | uint64 | 8 | Timer Master | 로그 순서 번호 << 1. 항목을 쓰는 동안 최하위 비트가 설정된다. |
| `counter` | uint32 | 4 | Timer Master | 그 릴리스의 릴리스 카운터. 페이로드다: 스캔은 완료 기록을 찾는 데에만 쓴다. |
| `tt_gen` | uint32 | 4 | Timer Master | 그 릴리스의 TT 게시 세대. |
| `t_dl_ns` | uint64 | 8 | Timer Master | `CLOCK_TAI` 기준 절대 마감 `t_dl`: 그 릴리스의 `deadline_ns`. 기준점: 주기 시작 (approved), OI-DM-14; TIMPANI-O가 이에 맞는 `deadline_us`를 보낸다(SRS-013-FR-O-001). [Current] 슬롯 시작. |
| 항목 | — | 24 | — | 릴리스 하나. |
| `ring[REL_LOG_DEPTH]` | 항목 x 16 (candidate) | 384 | Timer Master | 태스크의 최근 릴리스 16개. 위치 = 로그 순서 번호를 `REL_LOG_DEPTH`로 나눈 나머지. `REL_LOG_DEPTH`는 2의 거듭제곱이다(§4.3). |
| `head_seq` | uint32 | 4 | Timer Master | 가장 최근에 완성된 항목의 로그 순서 번호. |
| 패딩 | — | 4 | — | 링 하나 = 392 바이트. |

태스크 하나가 392 바이트를 쓰고, 태스크 32개는 12,544 바이트를 쓴다(candidate, `REL_LOG_DEPTH`에서 나온 값). 로그 순서 번호는 로그 안에서만 쓴다: 태스크마다 uint32 하나이고, 기록한 릴리스마다 1씩 늘며, 리셋하지 않는다. 슬롯이 다른 소유자를 얻을 때에도 리셋하지 않는다. `head_seq`가 이 번호를 담는다. 첫 릴리스 전의 값 0은 이 문서의 세부 사항이다. 스캔은 항목의 순서를 `counter`로 정하지 않는다. 카운터는 한 TT 게시 세대 안에서만 빈틈없이 이어지기 때문이다(D-DM-04).

### 2.2 소유자 표

Timer Master는 TT 게시마다 게시 단계에서 소유자 표(D-DM-10)를 쓴다. 게시 단계는 릴리스 경로에 있지 않다(§6). 모니터와 TT 마감 실패 보고 스레드가 이 표를 읽는다.

| 필드 | 타입 | 쓰기 주체 | 의미 |
|:--|:--|:--|:--|
| `tt_gen` (표마다 하나) | uint32 | Timer Master | 표가 서술하는 가장 최근 TT 게시의 TT 게시 세대. 항목들 뒤에 저장한다. |
| `seq_word` (슬롯별) | uint64 | Timer Master | 항목을 쓰는 동안 홀수다. |
| `owner_epoch` (슬롯별) | uint32 | Timer Master | 슬롯의 소유자가 바뀌거나 슬롯이 해제될 때 1 올라간다. 0 = 소유된 적 없음. |
| `state` (슬롯별) | uint32 | Timer Master | FREE, OWNED, 또는 NOT_MONITORABLE(소유자가 있지만 §4.3의 전제 조건 하나가 성립하지 않는다). |
| `since_gen` (슬롯별) | uint32 | Timer Master | 현재 소유자가 슬롯을 가진 첫 TT 게시 세대. |
| `workload_hash`, `task_hash` (슬롯별) | 각각 uint64 | Timer Master | 소유자의 식별자. |
| `retired_epoch` (슬롯별) | uint32 | Timer Master, 릴리스 경로 밖에서 | 은퇴 표식. `seq_word`가 감싸지 않는 워드 하나다. |

읽기 규칙: 로그 항목(§3.2)과 같이 `seq_word`, 필드들, 다시 `seq_word` 순으로 읽으며, 저장과 로드의 순서는 §3.1을 따른다. 모니터는 재시도하지 않는다. 워드가 홀수이거나 바뀌었으면 이번 스캔에서 그 슬롯을 스캔하지 않는다. 보고 스레드는 재시도해도 된다. `seq_word`, `state`, `since_gen`은 이 문서의 세부 사항이다: 모니터가 락 없이 일관된 항목을 얻게 하고, §4.3의 감시 불가 경우와 §3.3의 바인드 규칙을 가능하게 한다. 규칙 세 가지도 이 문서의 세부 사항이다: 슬롯이 해제될 때에도 `owner_epoch`가 올라가는 것, 항목이 쓰이는 중인 슬롯을 모니터가 건너뛰는 것, 보고 스레드가 재시도해도 되는 것이다. **쓰기 규칙.** TT 게시는 워크로드 해시와 태스크 해시가 같고 은퇴 표식이 설정되어 있지 않으면 슬롯의 `owner_epoch`와 `since_gen`을 유지한다. OWNED와 NOT_MONITORABLE 사이의 변경은 소유자 변경이 아니다. FREE였고 계속 FREE인 슬롯은 바뀌지 않는다. 그 밖의 모든 경우에는 `owner_epoch`가 1 올라가고 `since_gen`이 새 TT 게시 세대가 된다. 내용이 바뀌지 않는 슬롯은 쓰지 않으므로, 모니터가 그 슬롯을 건너뛰지 않는다. **은퇴 표식.** 레거시 모드가 새 TT 게시 없이 워크로드를 제거하면 Timer Master는 제거된 소유자의 `owner_epoch`를 그 슬롯의 `retired_epoch`에 저장한다(저장 한 번). 표식은 그 값이 슬롯의 `owner_epoch`와 같고 0이 아닌 동안 유효하다. 소유된 적이 없는 슬롯은 두 필드가 모두 0이며 은퇴한 것이 아니다. 다음 TT 게시는 표식이 있는 슬롯에 새 `owner_epoch`를 주며, 같은 태스크가 그 슬롯을 다시 받을 때에도 그렇다. 그래서 표식은 지울 필요가 없다. 이 인코딩과 쓰기 규칙은 이 문서의 세부 사항이다.

### 2.3 TT 완료 객체

이 객체(가칭 `/timpani_ttjob`)는 (approved)이며, 이 절의 모든 오프셋과 크기는 (candidate)다(D-DM-06, OI-DM-02). TIMPANI-N이 객체를 만들고 데몬을 시작할 때마다 초기화한다(§3.6). TIMPANI-N은 이 시작 단계와 정지할 때에만 객체에 쓰며, 운용 중에는 아무것도 쓰지 않는다. 애플리케이션은 객체를 읽기-쓰기로 매핑한다. 운용 중에 슬롯의 쓰기 주체는 `libttsched`뿐이고, 읽기 주체는 모니터뿐이다. 첫 번째 표는 헤더다. 두 번째 표는 슬롯 하나 안의 오프셋이며 k = 0~15다. 슬롯 `idx`는 오프셋 64 + 576 x `idx`에서 시작한다.

| 오프셋 | 필드 | 타입 | 바이트 | 쓰기 주체 | 의미 |
|:-:|:--|:--|:-:|:--|:--|
| 0 | `magic` | uint32 | 4 | TIMPANI-N | 객체의 상수. 시작 단계에서 먼저 0으로 설정하고 마지막에 유효한 값으로 만든다. TIMPANI-N이 정지한 뒤에는 0이다. |
| 4 | `version` | uint32 | 4 | TIMPANI-N | 1. |
| 8 | `slot_count` | uint32 | 4 | TIMPANI-N | 32. |
| 12 | `slot_size` | uint32 | 4 | TIMPANI-N | 576. |
| 16 | `ring_depth` | uint32 | 4 | TIMPANI-N | 16 (candidate). 전제 조건: `ring_depth >= REL_LOG_DEPTH`이고 2의 거듭제곱이다(§4.3). |
| 20 | 패딩 | — | 4 | — | — |
| 24 | `instance_id` | uint64 | 8 | TIMPANI-N | 0이 아니며, 데몬을 시작할 때마다 새 값이다. |
| 32 | 패딩 | — | 32 | — | 헤더 = 64 바이트. |

| 오프셋 | 필드 | 타입 | 바이트 | 쓰기 주체 | 의미 |
|:-:|:--|:--|:-:|:--|:--|
| 0 | `bind_word` | uint64 | 8 | 라이브러리 | TT 게시 세대 << 32에, 바인드할 때 라이브러리가 뜬 스냅샷의 카운터를 OR한 값. 0 = 이번 데몬 실행에서 바인드된 적 없음. |
| 8 | 패딩 | — | 56 | — | 슬롯 헤더 = 64 바이트. |
| 64 + 32 x k | `done[k].word` | uint64 | 8 | 라이브러리 | 카운터 << 32에 상태를 OR한 값. 상태: EMPTY 0, BUSY 1, DONE 2. |
| 72 + 32 x k | `done[k].t_end_ns` | uint64 | 8 | 라이브러리 | `CLOCK_TAI` 기준 종료 시각 `t_end`. |
| 80 + 32 x k | `done[k].tt_gen` | uint32 | 4 | 라이브러리 | 그 릴리스의 TT 게시 세대. Job을 취득할 때 저장해 둔 값이다. |
| 84 + 32 x k | 예약 | — | 12 | — | 완료 기록 하나 = 32 바이트. |

슬롯 = 64 + 16 x 32 = 576 바이트. 객체 = 64 + 32 x 576 = 18,496 바이트 (candidate). 객체는 자체 TT 게시 세대를 갖지 않는다. `t_dl`은 이 객체에서 가져오지 않는다. TT 릴리스 로그에서 온다. 태스크 하나에는 워커 스레드가 하나 있다. 이것은 전제 조건이며 라이브러리는 확인하지 않는다. 라이브러리는 자기 슬롯의 `bind_word`와 헤더의 `instance_id`가 자신의 마지막 바인드 때 값과 여전히 같을 때에만 Job의 종료를 쓴다(종료 쓰기 가드, §3.4). 그래서 슬롯 이전 소유자의 클라이언트와, 데몬 재시작 전에 Job을 취득한 클라이언트는 다른 소유자나 다른 데몬 실행이 쓰는 슬롯에 쓸 수 없다. 다만 가드와 저장 사이의 구간은 예외다(§11). 이 가드가 있으므로 "슬롯 하나에는 쓰기 주체가 하나다"라는 명제는 바인드 워드가 바뀌지 않는 동안 성립한다. 신뢰 경계, OI-DM-11: P1은 객체를 매핑한 모든 애플리케이션을 신뢰하며 (approved), 보호는 P2다. 그런 애플리케이션은 모든 슬롯에 쓸 수 있으므로, 결함이 있거나 악의적인 애플리케이션의 잘못된 쓰기가 다른 태스크의 마감 실패를 숨기거나 만들어 낼 수 있다.

### 2.4 모니터 전용 상태와 카운터

모니터는 태스크마다 상태 기록 하나를 전용 메모리에 둔다. 이 기록은 모니터 스레드만 읽고 쓴다. 필드는 다음과 같다: `owner_epoch`와 `retired`(스캔이 마지막으로 본 값), `bound`(스캔이 현재 소유자에 대해 유효한 바인드 워드를 찾았으면 참), `cursor_seq`(다음에 판정할 로그 순서 번호. 1에서 시작한다), `busy_scans`(커서 위치의 기록이 "종료 진행 중"이라고 한 스캔이 연속된 횟수. 커서가 움직일 때마다 0이 된다), `head_seen`(지난 스캔의 `head_seq`), 현재 `owner_epoch`에 대한 아래 표의 카운터 일곱 개, `prev`(마지막으로 떠난 소유자의 `owner_epoch`와 카운터 일곱 개). `owner_epoch`, `retired`, 카운터, `prev`가 태스크의 뷰를 이룬다. 태스크의 스캔은 이 전용 사본에서 일한다. 스캔이 끝난 뒤 모니터는 뷰가 바뀌었을 때에만 뷰 전체를 한 번에 게시한다: 보고 스레드가 읽는 두 번째 기록에, 워드 `stat_seq`(uint64. 뷰를 쓰는 동안 홀수다) 아래에서 쓴다. 그래서 읽는 쪽은 끝나지 않은 스캔을 보는 일이 없고, 새 소식이 없는 슬롯에는 저장이 들지 않는다. 뷰, `head_seen`, `prev`, `stat_seq`와 `cursor_seq`의 시작 값은 이 문서의 세부 사항이다. `prev`는 소유자 하나만 담는다: 한 슬롯의 소유자 변경 두 번이 보고 스레드 주기 하나 안에 들어오면, 먼저 떠난 소유자의 카운터는 노드 로그에 도달하지 않는다.

| 카운터 | 올리는 때 | DMISS |
|:--|:--|:-:|
| `released` | 스캔이 로그에서 태스크의 릴리스를 처음 볼 때. | 아니오 |
| `on_time` | `t_end <= t_dl`인 유효한 종료. | 아니오 |
| `late` | `t_end > t_dl`인 유효한 종료. | 예 |
| `expired` | `now_tai > t_dl`에 종료가 없음. | 예 |
| `unjudged` | 판정 전에 로그 항목이나 완료 기록이 덮어쓰인 경우. 종료가 한도까지 진행 중으로 남은 경우. 감시 불가 태스크의 릴리스. | 보고하지 않음 |
| `closed_by_update` | 릴리스의 소유자가 슬롯을 떠났거나 은퇴 처리된 것을 스캔이 볼 때 판정되지 않은 릴리스: 이전 소유자의 열린 Job, 그리고 그 스캔 전에 그 슬롯에 대해 기록된 모든 릴리스. | 보고하지 않음 |
| `unbound` | 바인드되지 않은 태스크의 릴리스, 또는 바인드 시점까지의 릴리스. 스캔이 바인드 워드를 보기 전에 여기에 센 릴리스는 여기에 남는다(§3.3). | 보고하지 않음 |

`missed = late + expired`. TT 마감 실패 보고 스레드는 `(owner_epoch, retired, missed, prev)`를 하나의 일관된 뷰로 읽는다: `stat_seq`, 필드들, 다시 `stat_seq` 순으로 §3.1의 순서에 따라 읽고, 최대 `STATS_READ_TRIES`번, 8 (candidate)번 시도한다. 일관된 뷰를 얻지 못하면 다음 주기에 다시 본다. 카운터는 하나의 `owner_epoch`에 속한다: 새 `owner_epoch`가 오면 다시 시작하고, 은퇴 표식은 카운터를 리셋하지 않는다(§4.2). 하나의 `owner_epoch`에 대해 `released`는 나머지 여섯 카운터의 합에 `cursor_seq`부터 `head_seq`까지의 항목 수를 더한 것과 같다. 이 등식은 모니터 상태 기간별로 성립한다: 소유자 변경과 그것을 보는 스캔 사이에 기록된 릴리스는 떠난 소유자의 것으로 센다. 모니터 코어는 `scans`와 `scan_overrun`(한 주기 넘게 늦게 시작한 스캔)을 원자 카운터로 둔다. `scans`는 `DeadlineMonitor`에 있다 [Current].

## 3. 프로토콜

### 3.1 공통 규칙

- 모든 공유 필드는 같은 폭의 원자 연산으로 접근하며, 이는 `sample-apps/src/ttsched_shm.h`와 같다 [Current]. 기록의 마지막 저장(기록을 유효하게 만드는 워드)은 release 저장 이상이고, 읽기 주체의 워드 로드는 acquire 로드다.
- 카운터 비교는 부호 있는 차이 `(int32_t)(a - b)`를 쓰므로 32비트 순환(wrap)에서도 올바르다. 로그 순서 번호와 TT 게시 세대도 마찬가지다. 실시간 읽기 주체는 루프를 돌며 읽기를 재시도하지 않는다. 교체된 기록은 `unjudged`가 된다(D-DM-13).
- 읽기 패턴 "워드, 필드들, 다시 워드"에는 첫 규칙만으로는 부족하다. 필드 로드가 두 번째 워드 로드보다 앞서도록, 또는 첫 워드 저장이 필드 저장보다 앞서도록 순서를 정해 주는 것이 달리 없기 때문이다. 기록의 첫 워드 저장 뒤의 모든 저장은 release 저장 이상이다(또는 첫 워드 저장 뒤에 release 펜스가 온다). 두 워드 로드 사이의 모든 필드 로드는 acquire 로드 이상이다(또는 두 번째 워드 로드 앞에 acquire 펜스가 있다). 이것은 `ttsched_shm_begin_publish()`와 `ttsched_shm_read_validate()`의 패턴이다 [Current] (`sample-apps/src/ttsched_shm.h`). 릴리스 로그 항목(§3.2), 완료 기록(§3.4, §3.5), 소유자 표 항목(§2.2), `stat_seq` 읽기(§2.4)에 적용된다. 완료 객체에 대해 코드는 모든 필드에 순차 일관 로드와 저장을 쓰며, 이는 이 규칙이 요구하는 것보다 강하다. 이 더 엄격한 순서는 이 문서의 세부 사항이다. §3.4는 시계 읽기 앞뒤의 full 메모리 배리어 두 개를 더한다.

### 3.2 릴리스 로그 쓰기와 읽기

```text
log_release(i, counter, t_dl):               // Timer Master: after ttsched_shm_publish_release(), before the futex wake
  s = head_seq[i] + 1; e = &ring[i][s % REL_LOG_DEPTH]     // s: log sequence number of this release (uint32)
  g = load_acquire(ttsched.generation)       // one load; the TT publication is stable at a release in both modes
  (1) store(e.seq_word, (u64)s << 1 | 1)     // odd: the entry is being written
  (2) store_release(e.counter, counter); store_release(e.tt_gen, g)
  (3) store_release(e.t_dl_ns, t_dl)
  (4) store_release(e.seq_word, (u64)s << 1) // even: the entry is complete
  (5) store_release(head_seq[i], s)
read_entry(i, s):                            // monitor
  e = &ring[i][s % REL_LOG_DEPTH]; w = load_acquire(e.seq_word); c = load_acquire(e.counter); g = load_acquire(e.tt_gen); d = load_acquire(e.t_dl_ns)
  if w != (u64)s << 1 or load_acquire(e.seq_word) != w: return REPLACED
  return (c, g, d)
```

이것은 D-DM-05의 릴리스 로그 쓰기다. 다섯 단계이며 같은 폭의 원자 저장 여섯 번이다: 단계 (2)는 32비트 필드 두 개를 다루고 각각 따로 저장한다. `counter`는 `ttsched_shm_publish_release()`가 반환하는 카운터이고 [Current], `t_dl`은 호출자가 그 함수에 넘긴 `deadline_ns`다. 태스크마다 한 시점에 쓰기 주체는 하나다(§6). 워드가 홀수이거나, 다른 순서 번호의 워드이거나, 바뀐 워드이면 항목이 교체되었다는 뜻이다: 그 릴리스는 `unjudged`이며 재시도 루프는 없다.

### 3.3 바인드

- **라이브러리.** wait 호출 안에서, `/timpani_ttsched`의 스냅샷이 안정된 TT 게시에서 태스크 인덱스를 준 뒤에, 라이브러리는 객체의 헤더(`magic`, `version`, `slot_count`, `slot_size`, `ring_depth`, 0이 아닌 `instance_id`)를 검사하고 `instance_id`와 자기 슬롯의 `bind_word`를 읽는다. 바인드할 때마다 이렇게 하며, 헤더가 유효하지 않으면 아무것도 저장하지 않는다. 이 `instance_id`와 이 TT 게시 세대에 대해 아직 바인드하지 않았거나 슬롯의 워드가 자기 것이 아니면 자기 슬롯의 `bind_word`를 저장한다: `bind_word = tt_gen << 32 | counter of the snapshot`, release 저장 한 번이다. 라이브러리는 마지막으로 저장한 `bind_word`와 그 바인드 때 헤더의 `instance_id`를 기억한다. 종료 쓰기 가드가 둘 다 쓴다(§3.4). 이 저장은 대기보다 먼저 온다. 그래서 바인드 워드가 저장된 뒤에 릴리스가 게시되는 모든 Job은 바인드 카운터보다 새로운 카운터나 더 새로운 TT 게시 세대를 가진다. 라이브러리가 바인드할 때 이미 게시되어 있는 릴리스(009 경로, §5)는 `unbound`로 센다. `ttsched_wait_next_period_internal()`은 대기 중 잠들기 전마다 바인드를 반복한다. `ttsched_shm_wait()`가 새 TT 게시나 옮겨진 슬롯 뒤에 반환하지 않고 계속 대기하기 때문이다. 두 가지 클라이언트는 TT Job을 취득하지 않으므로 바인드하지 않는다: `/timpani_ttsched`에서 릴리스 기록을 찾지 못한 클라이언트, 그리고 009 wait 함수를 쓰는 009 Pipeline의 CBS 멤버다. 바인드된 태스크라면 그런 클라이언트의 릴리스마다 마감 실패로 세게 된다. 객체가 매핑되어 있지 않으면 라이브러리는 아무것도 저장하지 않는다. 헤더 검사, 잠들기 전마다 하는 반복, 이 두 예외는 이 문서의 세부 사항이다.
- **모니터: 유효한 바인드 워드.** 바인드 워드 `b`는 `b != 0`, `(int32_t)(gen(b) - since_gen) >= 0`, `(int32_t)(tt_gen of the owner table - gen(b)) >= 0`일 때 슬롯에 대해 유효하다. 그러면 `gen(b)`는 현재 소유자가 슬롯을 가진 TT 게시 세대다. `since_gen`과 소유자 표의 `tt_gen`을 쓰는 이 검사, 그리고 `instance_id`와 TT 게시 세대마다 바인드 한 번이라는 것은 이 문서의 세부 사항이다.
- **모니터: 바인드 시점.** 로그 항목 `(g, c)`는 `(int32_t)(g - gen(b)) > 0`일 때, 또는 `g == gen(b)`이고 `(int32_t)(c - counter(b)) > 0`일 때 바인드 시점보다 새롭다. 모니터는 태스크가 바인드되지 않은 동안에만 `bind_word`를 읽는다. 바인드된 태스크는 슬롯의 `owner_epoch`가 바뀌지 않는 동안 바인드된 상태로 남으며, 새 TT 게시를 넘어서도 그렇다(D-DM-07, D-DM-11). 스캔이 바인드 워드를 보기 전에 `unbound`로 센 릴리스는 `unbound`로 남으며, 바인드 시점보다 새로운 경우에도 그렇다. 이런 릴리스는 바인드 뒤의 첫 Job일 수밖에 없다.

### 3.4 종료 쓰기

```text
write_end(obj, i, c, tt_gen_job, my_bind, my_instance, clock_tai):   // library, in the next ttsched_wait_*() call
  slot = &obj.slot[i]                                // my_bind, my_instance: the bind_word stored last and the instance_id at that bind (§3.3)
  if my_bind == 0 or load_acquire(slot.bind_word) != my_bind or load_acquire(obj.instance_id) != my_instance: return   // end write guard: two loads, no system call; nothing is written
  e = &slot.done[c % ring_depth]
  (1) store_seq_cst(e.word, (u64)c << 32 | BUSY)     // "end of counter c in progress"
  (2) full_barrier(); t = clock_tai()                // full memory barrier, then CLOCK_TAI, read by the library; UINT64_MAX when the read fails
  (3) store_release(e.t_end_ns, t); store_release(e.tt_gen, tt_gen_job)
  (4) store_release(e.word, (u64)c << 32 | DONE)
```

이것은 D-DM-06의 종료 쓰기다. **종료 쓰기 가드.** 라이브러리는 마지막으로 저장한 `bind_word`와 그 바인드 때 객체 헤더의 `instance_id`를 기억한다(§3.3). Job이 끝날 때, 자기 슬롯의 `bind_word`가 여전히 그 워드와 같고 헤더의 `instance_id`가 여전히 그 값과 같을 때에만 종료를 쓴다(로드 두 번, 시스템 콜 없음). 그렇지 않으면 아무것도 쓰지 않는다. 바인드하지 않은 스레드는 둘 다 값 0으로 기억한다. 가드는 바인드 워드 0을 거부하므로 이 스레드는 아무것도 쓰지 않는다. 이 시작 값은 이 문서의 세부 사항이다. 가드는 슬롯 32개 밖의 태스크 인덱스도 거부한다. 가드 뒤의 쓰기는 네 단계다: BUSY, 배리어와 시계 읽기, `t_end`와 TT 게시 세대, DONE. `tt_gen_job`은 그 릴리스의 TT 게시 세대이며 Job을 취득할 때 저장해 둔 값이다. 시계 읽기가 실패하면 `t_end`는 `UINT64_MAX`가 된다. 그래서 그 Job은 `late`로 세고, 실패가 마감 실패를 가리지 않는다. 이것은 Event 객체의 규칙이며 이 문서의 세부 사항이다. 객체가 매핑되어 있지 않으면 라이브러리는 아무것도 쓰지 않는다. 이 쓰기는 블로킹 시스템 콜을 하지 않는다. 시계 읽기는 타깃 커널에서 vDSO를 쓰며, 이것은 전제 조건이다(OI-DM-06).

**시계 읽기 앞뒤의 배리어.** 종료 진행 중 규칙의 보장에는 full 메모리 배리어 두 개가 필요하다. AArch64에서는 순차 일관(sequentially consistent) 저장만으로는 시계 읽기 전에 그 저장이 보이게 되지 않기 때문이다. (a) 라이브러리: BUSY 저장, 이어서 full 메모리 배리어, 이어서 시계 읽기. (b) 모니터: 스캔 시작의 시계 읽기, 이어서 full 메모리 배리어, 이어서 기록 로드(§4.1). 논거는 다음과 같다. 모니터의 로드가 카운터 `c`에 대해 BUSY도 DONE도 보지 못하면, 모니터가 로드했을 때 BUSY 저장은 아직 보이지 않았다. 라이브러리의 시계 읽기는 자기 저장이 보인 뒤에 온다. 그래서 라이브러리의 `t_end`는 모니터의 `now`보다 앞서지 않으며, `now > t_dl`이면 그 종료는 늦다. 따라서 모니터가 `now_tai > t_dl`에 BUSY도 DONE도 보지 못한 Job은 `t_end > t_dl`로만 끝날 수 있다. 이것이 DDR-008 D-20 규칙 6의 TT 형태다. AArch64에서 이 배리어는 `dsb ish`다: `dmb`는 메모리 접근의 순서만 정하는데, 카운터 레지스터 읽기는 메모리 접근이 아니다. 다른 아키텍처에서는 순차 일관 펜스다. 두 형태 모두 vDSO가 카운터를 순서대로 읽는 것에도 의존한다: x86-64에서는 `lfence`나 `rdtscp`, AArch64에서는 읽기 앞의 `isb`나 자체 동기화 카운터다. 두 배리어는 코드의 규칙이며, 코드 검토가 타깃 아키텍처마다 확인한다(§12).

### 3.5 종료 읽기

```text
read_end(slot, tt_gen_job, c):                       // monitor: the end of Job (tt_gen_job, c); four outcomes
  e = &slot.done[c % ring_depth]                     // five loads, in this order, once each
  w = load_acquire(e.word); g = load_acquire(e.tt_gen); t = load_acquire(e.t_end_ns); w2 = load_acquire(e.word); g2 = load_acquire(e.tt_gen)
  cw = (uint32_t)(w >> 32)                           // cw: the counter in the word
  if state(w) == EMPTY: return NO_END
  if state(w) == BUSY: return cw == c ? IN_PROGRESS : ((int32_t)(cw - c) > 0 ? OVERWRITTEN : NO_END)   // a BUSY word has no valid tt_gen yet: only the counter is compared
  if state(w) != DONE: return OVERWRITTEN                            // unknown state: closed without verdict, never a miss
  if w2 != w: return (uint32_t)(w2 >> 32) == c ? IN_PROGRESS : OVERWRITTEN   // the word changed during the read: a new word with counter c is the end write of this Job (look again in the next scan); any other new word is a newer Job
  if g2 != g: return IN_PROGRESS                                     // a whole end write fell inside the read: look again in the next scan
  dg = (int32_t)(g - tt_gen_job); dc = (int32_t)(cw - c)             // Job order: TT publication generation first, then counter
  if dg == 0 and dc == 0: return VALID(t)                            // verdict on_time or late with t_end
  if dg > 0 or (dg == 0 and dc > 0): return OVERWRITTEN              // record of a newer Job: unjudged
  return NO_END                                                      // record of an older Job: expired when now_tai > t_dl, else open
```

이 검사는 카운터만이 아니라 Job 순서를 쓴다. 레거시 모드가 새 TT 게시 때 모든 카운터에 1을 더하기 때문이다 [Current]. 더 새로운 Job의 DONE 기록은 "덮어쓰임"을 뜻하며, 스캔은 `unjudged`로 센다. Job은 TT 게시 세대가 부호 있는 차이로 더 새롭거나, TT 게시 세대가 같고 카운터가 더 새로울 때 더 새로운 Job이다. 더 오래된 Job의 DONE 기록이나 EMPTY는 "종료 없음"을 뜻한다. 모니터가 DONE 기록을 읽는 동안 워드가 바뀌면, 카운터가 `c`인 새 워드는 "종료 진행 중"을 뜻한다. 라이브러리가 읽는 동안 이 Job의 종료 쓰기를 시작했기 때문이다. 그 밖의 새 워드는 "덮어쓰임"을 뜻한다. **`tt_gen`을 두 번 로드하는 이유.** 워드에는 카운터만 있고 TT 게시 세대는 없다. 그래서 워드가 그대로라는 것만으로는 기록이 그대로임을 알 수 없다: 카운터가 같고 TT 게시 세대가 다른 Job, 예를 들어 슬롯의 다음 소유자의 Job이 읽는 동안 종료 쓰기 전체를 마칠 수 있다. 그러면 읽는 쪽이 새 `tt_gen`과 옛 `t_end`를 묶게 되어, 늦은 Job이 `on_time`으로 읽힐 수 있다. 라이브러리는 `t_end`를 `tt_gen`보다 먼저, `tt_gen`을 DONE보다 먼저 저장한다. 모니터는 `tt_gen`을 `t_end`보다 먼저 로드하고, 두 번째 워드 로드 뒤에 다시 로드한다. `w2 == w`이고 `g2 == g`이면 `t_end`는 `tt_gen`이 가리키는 Job의 것이다. `g2`가 다르면 이번 스캔은 판정을 내지 않고 다음 스캔에서 다시 본다. 상태를 알 수 없는 워드는 "덮어쓰임"이다. 두 규칙은 이 문서의 세부 사항이다. BUSY 워드에는 아직 유효한 `tt_gen`이 없으므로, BUSY에서는 카운터만 비교한다. `c | BUSY`는 "종료 진행 중"이다. 카운터가 더 새로운(부호 있는 차이) BUSY 워드는 "덮어쓰임"이며, 스캔은 `unjudged`로 센다. 카운터가 더 오래된 BUSY 워드는 "종료 없음"이다: 이는 더 오래된 Job의 종료이며, 그 종료는 진행 중이거나 죽은 쓰기 주체가 남긴 것이고, Job `c` 자체는 종료하지 않았다. 따라서 BUSY에서 죽은 쓰기 주체는 한도인 8 스캔 (candidate) 뒤에 자기 Job에 대해서만 `unjudged`를 내고, 같은 소유자의 이후 릴리스는 AC-013-06이 말하는 대로 `expired`가 된다. 슬롯이 새 소유자를 받는 경우는 §11에 있다. 한계: 이 규칙은 `ring_depth`가 `REL_LOG_DEPTH`에 한 항목이 로그에 남아 있는 동안 일어날 수 있는 TT 게시 횟수를 더한 값 이상이어야 성립한다. "not monitorable" 검사(§4.3)의 여유가 이를 덮는다. 별도의 검사는 없다.

### 3.6 객체 수명

- **생성.** TIMPANI-N은 시작할 때 첫 테이블보다 먼저 객체를 만든다. 같은 이름의 객체가 있으면 제자리에서 재사용한다: 결코 unlink하지 않으며 크기는 늘리기만 한다. 이전 데몬 실행의 클라이언트가 아직 매핑하고 있을 수 있고, 더 작아진 새 끝을 넘는 접근은 그 클라이언트를 죽이기 때문이다. 모드는 0666이며, umask가 `shm_open()`의 모드를 줄이므로 `fchmod()`로 다시 설정한다. 어떤 사용자의 애플리케이션이든 자기 종료를 쓴다(신뢰 경계, OI-DM-11). 데몬이 시작할 때마다 TIMPANI-N은 객체를 다음 순서로 초기화한다: 먼저 `magic`을 0으로 두고, 모든 슬롯(바인드 워드와 완료 기록)을 0으로 채우고, 0이 아닌 새 `instance_id`와 함께 헤더 필드를 쓰고, 그다음 `magic`을 유효 값으로 둔다. 이 저장은 모두 필드 폭의 원자적 저장이다. `instance_id`는 나노초 단위의 `CLOCK_REALTIME`이다. 필요하면 값을 올려서, 벽시계를 뒤로 돌린 뒤에도 결코 0이 아니고, 그 프로세스의 마지막 값보다 크며, 객체에서 발견한 값과 다르게 한다. 초기화하는 이유는 정상 재시작 뒤에 TT 게시 세대 값이 반복되기 때문이다: 새 `/timpani_ttsched` 객체는 다시 낮은 값에서 시작한다 [Current]. TIMPANI-N은 이 시작 단계와 정지할 때에만 객체에 쓴다. 운용 중에는 아무것도 쓰지 않는다. 모드, 크기를 늘리기만 하는 규칙, `instance_id`의 형태는 이 문서의 세부 사항이다. 객체를 만들 수 없으면 TIMPANI-N은 이를 로그에 남기고, TT와 Event 동작은 계속되며, 모든 TT 태스크는 바인드되지 않은 상태가 되고 어떤 TT 마감도 판정하지 않는다(SRS-013-FR-N-018).
- **정지.** TIMPANI-N은 정지할 때, 모니터가 멈춘 뒤에 객체의 `magic`을 0으로 두고(§7) 매핑을 해제한다. 객체 자체는 남는다. `TimerMaster::~TimerMaster()`가 `/timpani_ttsched`에 같은 일을 한다 [Current].
- **라이브러리의 매핑과 매핑 해제.** 라이브러리는 `/timpani_ttsched`를 매핑하고 매핑 해제하는 곳에서 이 객체를 매핑하고 매핑 해제한다: `map_tt_shm()`과 `unmap_shm()`이다. 지금 두 함수는 `/timpani_ttsched`만 다룬다 [Current]. `unmap_shm()`을 호출하는 것은 `ttsched_init()`과 `ttsched_wait_next_period_internal()`뿐이다 [Current]. `ttsched_wait_data()`와 `ttsched_wait_data_until()`은 `/timpani_ttsched`를 결코 매핑 해제하지 않으며, 매핑이 없고 attach 재시도가 허용될 때에만 매핑한다 [Current]. 라이브러리는 매핑하기 전에 객체의 크기를, 매핑한 뒤에 바인드 때와 같은 헤더 필드(§3.3)를 검사한다. 검사가 실패하면 객체는 매핑되지 않은 것으로 친다. 매핑이나 매핑 해제의 오류는 알리지 않으며 `errno`를 바꾸지 않는다. wait 호출은 객체가 없어도 똑같이 동작하기 때문이다. 이 사항들은 이 문서의 세부 사항이다. 라이브러리는 바인드할 때마다(§3.3), 그리고 종료 쓰기마다 그 가드에서(§3.4) `instance_id`를 다시 읽는다.
- **데몬 재시작.** 새 데몬은 객체를 초기화하고 새 `instance_id`를 쓴다. 라이브러리는 다음 바인드 때 또는 객체를 다시 매핑할 때 새 `instance_id`를 발견하고, 다시 바인드한다(§3.3). 009 wait 함수로만 대기하는 태스크는 애플리케이션이 `ttsched_init()`을 호출한 뒤에만 다시 바인드한다. 이 한계는 OI-DM-12에 속한다. 데몬이 내려가 있는 동안 열려 있던 Job은 P1에서 판정하지 않는다(OI-DM-12). 재시작 전에 Job을 취득한 클라이언트는 그 Job의 종료 때 헤더에서 다른 `instance_id`를 보게 되므로, 종료 쓰기 가드가 실패하고 클라이언트는 아무것도 쓰지 않는다(§3.4). 남는 한계(OI-DM-12): 데몬이 슬롯을 초기화하기 전에 가드를 통과하고 초기화한 뒤에 저장하는 종료 쓰기(§11).

## 4. 스캔

### 4.1 모니터 루프와 마감 소스

```text
monitor_loop(sources):                               // sources: fixed when the thread starts
  set SCHED_FIFO, priority 97 (candidate); next = 0
  while running:
      now.mono = clock(CLOCK_MONOTONIC); now.tai = clock(CLOCK_TAI)    // the two clock reads of one scan; if one fails: no scan, next = 0, sleep one period, continue
      full_barrier()                                                   // full memory barrier between the clock reads and the record loads (§3.4)
      if next != 0 and now.mono > next + period: scan_overrun += 1
      for src in sources: src.scan(now)
      scans += 1; next = (next != 0 and next + period > now.mono) ? next + period : now.mono + period
      sleep until next on CLOCK_MONOTONIC (absolute)
```

| 마감 소스 | 목록에 들어가는 조건 | 판정의 시계 | 스캔 한 번 |
|:--|:--|:--|:--|
| TT 마감 소스 | 항상. | `now.tai` | `i` = 0~31에 대해 `tt_scan_task(i, now.tai)`(§4.2). |
| EVT 마감 소스 | Event 객체가 있을 때. | `now.mono` | `deadline_scan(evt_object, now.mono)`, 008의 함수 [Current], 변경 없음. |
| 체인 마감 소스 | P2 (D-DM-12). | 체인이 노드를 넘을 때는 `CLOCK_TAI` | 정의하지 않았다. |

이 루프는 `DeadlineMonitor`의 루프 [Current]에 두 번째 시계 읽기, 시계 읽기 뒤의 full 메모리 배리어(§3.4), 소스 목록, 카운터 `scan_overrun`을 더한 것이다. `CLOCK_MONOTONIC` 기준의 절대 시각 수면, 늦은 스캔 뒤에 일정을 "지금"부터 다시 시작하는 것, 시계 읽기가 실패하면 스캔을 건너뛰는 것은 지금과 같다 [Current]. [Current] `DeadlineMonitor::loop()`는 시계 읽기나 수면이 실패하면 오류 스트림에 한 줄을 쓰며, 종류별로 한 번이다. 이 설계는 그 줄을 스캔 경로 밖으로 옮긴다: 모니터는 종류별로 첫 `errno` 값을 저장하고(`clock_error()`, `sleep_error()`), TT 마감 실패 보고 스레드가 각 줄을 한 번 쓴다. 시계 읽기가 실패한 뒤에는 일정이 없다: 모니터는 한 주기를 자고 일정을 다시 시작한다. `start()`는 빈 목록, null 소스, 주기 0을 거부한다. 이 사항들은 이 문서의 세부 사항이다. 루프는 시계 사이에서 시각을 변환하지 않는다(D-DM-09). 판정 규칙은 하나이며(REQ-013-MOD-003), 각 마감 소스가 자기 클래스의 기록에 이를 적용한다. TT 마감 소스는 자기 스캔에서 두 비교 `dm_late(t_end, t_dl) = t_end > t_dl`과 `dm_expired(now, t_dl) = now > t_dl`로 이를 적용한다. EVT 마감 소스는 바뀌지 않는 008 함수 `timpani_evt_shm_mark_missed()` [Current]를 통해 이를 적용하며, 이 함수에는 같은 엄격한 비교가 들어 있다(SRS-013-FR-N-004).

### 4.2 TT 태스크 하나의 스캔

```text
tt_scan_task(i, now_tai):                            // pure: no system call, no allocation, no lock
  o = read_owner(i); if o == REPLACED: return        // §2.2: look again in the next scan
  head = load_acquire(head_seq[i]); retired = (o.owner_epoch != 0 and load_acquire(owner_table[i].retired_epoch) == o.owner_epoch)
  st.released += (uint32)(head - st.head_seen); st.head_seen = head
  // step 1: owner
  if o.owner_epoch != st.owner_epoch:                 // a new owner_epoch: the counters start again
      st.closed_by_update += (uint32)(head + 1 - st.cursor_seq)
      st.prev = {st.owner_epoch, counters}; counters = 0
      st.owner_epoch = o.owner_epoch; st.retired = retired; st.bound = no; set_cursor(head + 1)
  elif retired and not st.retired:                    // retire mark: the counters stay with this owner_epoch
      st.closed_by_update += (uint32)(head + 1 - st.cursor_seq)
      st.retired = yes; st.bound = no; set_cursor(head + 1)
  if o.state == FREE or retired: return               // a free slot and a retired slot are not scanned
  if o.state == NOT_MONITORABLE: st.unjudged += (uint32)(head + 1 - st.cursor_seq); set_cursor(head + 1); return
  // step 2: bind
  if not st.bound:
      b = load_acquire(slot[i].bind_word)             // 0 when the object is not there
      if not bind_valid(b, o): st.unbound += (uint32)(head + 1 - st.cursor_seq); set_cursor(head + 1); return
      st.bound = yes; drop_overwritten(head)
      while (int32)(head - st.cursor_seq) >= 0:       // releases up to the bind point
          e = read_entry(i, st.cursor_seq)
          if e == REPLACED: st.unjudged += 1; advance(); continue   // the entries after it can still be up to the bind point
          if newer_than_bind(e, b): break
          st.unbound += 1; advance()
  drop_overwritten(head)                              // step 3: log overflow
  // step 4: verdicts, in release order
  while (int32)(head - st.cursor_seq) >= 0:
      e = read_entry(i, st.cursor_seq)                // §3.2
      if e == REPLACED: st.unjudged += 1; advance(); continue
      r = read_end(slot[i], e.tt_gen, e.counter)      // §3.5
      if r == VALID: (dm_late(r.t_end, e.t_dl) ? st.late : st.on_time) += 1; advance()
      elif r == IN_PROGRESS and ++st.busy_scans < BUSY_SCAN_LIMIT: return   // no verdict; look again in the next scan
      elif r == IN_PROGRESS or r == OVERWRITTEN: st.unjudged += 1; advance()
      elif dm_expired(now_tai, e.t_dl): st.expired += 1; advance()     // NO_END after t_dl
      else: return                                    // NO_END at now_tai <= t_dl: the Job is open
drop_overwritten(head): n = (uint32)(head + 1 - st.cursor_seq); if n > REL_LOG_DEPTH: st.unjudged += n - REL_LOG_DEPTH; set_cursor(st.cursor_seq + n - REL_LOG_DEPTH)
advance(): set_cursor(st.cursor_seq + 1)
set_cursor(s): st.cursor_seq = s; st.busy_scans = 0  // every move of the cursor resets busy_scans
```

- 스캔은 전용 사본 `st`만 바꾼다. 호출하는 쪽은 스캔이 끝난 뒤 뷰가 바뀌었으면 게시한다(§2.4). `expired`를 센 뒤에 도착한 종료는 다시 읽지 않는다. 커서가 그 항목을 지나갔기 때문이다(AC-013-03). 순서대로 나아가는 커서가 올바른 이유는, 워커 스레드 하나가 한 태스크의 Job을 릴리스 순서로 종료하고, `t_dl`이 한 릴리스에서 다음 릴리스로 가며 줄어들지 않기 때문이다(§4.3).
- 카운터는 새 `owner_epoch`가 올 때에만 다시 시작한다. 은퇴 표식에서는 `owner_epoch`가 바뀌지 않는다: 스캔은 열린 항목을 닫고, 카운터는 다음 TT 게시가 슬롯에 새 값을 주고 카운터를 `prev`로 옮길 때까지 이 `owner_epoch`에 남는다. 따라서 `missed`는 한 `owner_epoch` 아래에서 결코 줄어들지 않으며, `(owner_epoch, missed)` 쌍은 계수가 어느 소유자의 것인지를 보고 스레드에 항상 알려 준다.
- D-DM-08의 초과 실행 계수에는 따로 규칙이 필요 없다: 시작되지 않는 릴리스는 종료가 없으며 자기 `t_dl`에 `expired`가 된다. 계수 규칙은 (approved)이다(OI-DM-04). 2단계에서, 스캔이 읽기 전에 덮어쓰인 릴리스는 `unjudged`이고, 바인드 시점까지의 릴리스는 `unbound`다. 바인드 순회 중에 교체된 항목은 `unjudged`이며 순회를 끝내지 않는다. 순회가 거기서 멈추면 4단계가 아직 바인드 시점까지에 속하는 뒤쪽 항목들을 판정하게 되고, 그 항목들은 종료가 없으므로 거짓 마감 실패가 된다. 두 카운터 사이의 이 구분과 순회의 규칙은 이 문서의 세부 사항이다. 단계의 순서도 그렇다: NOT_MONITORABLE을 바인드 단계보다 먼저 처리하므로, 바인드되지 않은 감시 불가 태스크의 릴리스는 `unjudged`로 센다.

### 4.3 전제 조건과 "not monitorable" 경우

전제 조건 검사는 게시 단계에서 실행되며, 이 단계는 릴리스 경로에 있지 않다(§6). 검사는 TT 태스크마다 두 전제 조건을 확인한다. 첫째, `t_dl`은 hyperperiod 안의 그 태스크 슬롯들에 걸쳐서도 hyperperiod 경계를 넘어서도, 그 태스크의 한 릴리스에서 다음 릴리스로 가며 줄어들지 않는다. 둘째, D를 그 태스크의 가장 작은 릴리스 간격으로 나눈 값에 4 (candidate)를 더한 값이 `REL_LOG_DEPTH` 이하다. 이 문서는 D를 그 태스크 슬롯들의 상대 마감 가운데 가장 큰 값으로 읽고, 나눗셈은 올림한다. 한 태스크의 두 릴리스가 같은 시각이면 순서가 없고, hyperperiod가 없으면 간격을 알 수 없으므로, 그런 태스크도 실패한다. 검사에 실패한 태스크는 소유자 표에서 NOT_MONITORABLE 상태를 받고, 이 단계는 TT 게시당 한 번 이를 "not monitorable"로 로그에 남긴다. 스캔은 그 태스크의 릴리스를 `unjudged`로 세고 판정을 내지 않는다(D-DM-13). `ring_depth >= REL_LOG_DEPTH`는 빌드에서, 그리고 객체를 만들 때 검사한다. `REL_LOG_DEPTH`와 `ring_depth`는 둘 다 2의 거듭제곱이다. 그래야만 위치 `s % REL_LOG_DEPTH`와 `c % ring_depth`가 32비트 순환(wrap)에서도 일관되므로, OI-DM-06이 확정하는 값은 이를 지켜야 한다. 빌드의 정적 단언이 이를 검사한다. `ring_depth`는 생성 단계에서도, 라이브러리가 객체를 매핑할 때에도 검사한다. D를 읽는 방식, 올림, 추가된 두 경우, hyperperiod 경계를 넘는 검사, 두 깊이의 검사는 이 문서의 세부 사항이다. 여유는 한 항목이 로그에 남아 있는 동안 일어날 수 있는 TT 게시도 덮어야 한다(§3.5). 이는 한계이며 별도의 검사는 없다.

### 4.4 비용

- **접근하는 메모리.** 슬롯마다, 스캔마다: 소유자 표 항목 하나와 그 `retired_epoch`, 그리고 `head_seq`. 새 릴리스도 열린 Job도 없는 슬롯은 그 이상 비용이 들지 않는다. 커서부터 가장 새 로그 항목까지의 릴리스마다: 로그 항목 하나(로드 다섯 번)와 완료 기록 하나(로드 다섯 번). 스캔이 읽는 메모리는 TT 릴리스 로그(12,544 바이트), 소유자 표, TT 완료 객체(18,496 바이트)이며, 모두 (candidate)다. 바뀐 뷰는 게시 한 번의 저장을 더한다(§2.4).
- **루프의 상한.** 어떤 루프도 재시도하지 않는다. 3단계 뒤에 판정 루프는 한 스캔에서 한 슬롯에 대해 최대 `REL_LOG_DEPTH`번 돌고, 바인드 순회는 바인드하는 스캔에서 최대 `REL_LOG_DEPTH`번 돈다. TT 마감 소스의 스캔 한 번은 최대 32 x 16 = 512 판정 단계다(candidate, 용량과 `REL_LOG_DEPTH`에서 나온 값). 보통은 지난 스캔 이후의 릴리스마다 한 단계다.
- **시간.** 측정하지 않았다. 이 문서는 스캔 한 번의 시간을 제시하지 않는다. 스캔 한 번의 비용과 그 상한은 타깃에서 하는 P2 측정이다(SRS-013-NFR-005, OI-DM-06).

## 5. libttsched 변경

모든 변경은 `sample-apps/src/libttsched.c` 안과, 내부 헤더 두 개에 있다: 레이아웃과 헤더 검사를 담는 `timpani_ttjob_shm.h`, 그리고 §3.3부터 §3.6까지의 기록 프로토콜을 담는 `timpani_ttjob_shm_proto.h`다. 두 헤더는 설치하지 않는다. 두 번째 헤더의 본보기는 `sample-apps/src/timpani_evt_shm_proto.h` [Current]이며, 호스트 테스트가 모든 단계를 구동할 수 있도록 시계를 함수로 넘겨받는다. 이 변경은 (approved)이다(OI-DM-02).

```c
struct tt_job_state {                 /* replaces g_job (struct timpani_tt_completion); one per thread */
    uint32_t open, idx;                /* open: 1 while a taken Job has no end write yet; task index */
    struct timpani_ttjob_id job;       /* {tt_gen, counter}: TT publication generation and counter of the release */
    struct timpani_ttjob_bind bind;    /* {bind_word, instance_id}: the bind word that this thread stored last, and the instance_id of the header at that bind; 0 before the first bind */
};
static __thread struct tt_job_state g_tt_job;
static void tt_job_end(void)          /* the one helper that replaces the three marker sites */
{
    if (!g_tt_job.open) return;
    g_tt_job.open = 0;
    if (g_ttjob) timpani_ttjob_shm_write_end(g_ttjob, g_tt_job.idx, g_tt_job.job, &g_tt_job.bind, tai_ns, NULL);   /* end write guard and the four steps of §3.4 */
}
```

| `sample-apps/src/libttsched.c`의 위치 | 지금 [Current] | 제안 |
|:--|:--|:--|
| `ttsched_wait_next_period_internal()`, `ttsched_wait_data()`, `ttsched_wait_data_until()`의 시작 부분(마커 호출 지점 세 곳) | `g_job.deadline_ns`가 0이 아니면: 마커 시스템 콜, 그다음 `g_job.deadline_ns = 0`. | `tt_job_end()`: 종료 쓰기 가드, 그다음 종료 쓰기(§3.4). |
| `ttsched_wait_next_period_internal()`, 준비된 것으로 읽은 릴리스 | 마감을 `g_job.deadline_ns`에 저장한다. | `{snap.idx, snap.generation, snap.counter}`를 저장하고 `open`을 설정한다. `snap.counter`는 릴리스 기록을 읽은 뒤의 값을 쓴다. 그 읽기가 값을 더 새로운 릴리스로 옮길 수 있기 때문이다. |
| `ttsched_wait_next_period_internal()`, 009 L1 Source의 대기 중인 릴리스(대입 두 곳: 대기 전과 깨어난 뒤) | 카운터가 토큰 + 1인 릴리스의 마감을 저장한다. | `{slot of the Source, TT publication generation of the snapshot, token + 1}`을 저장한다. |
| `ttsched_wait_data()`, 실행 모델 TT | 카운터가 토큰 + 1인 릴리스의 마감을 저장한다. | `{idx, snap.generation, token + 1}`을 저장한다. |
| `ttsched_wait_data_until()`, 실행 모델 TT | 카운터가 토큰 + 1인 릴리스의 마감을 저장한다. | `{idx, snap.generation, token + 1}`을 저장한다. |
| 세 wait 경로, 스냅샷이 태스크 인덱스를 준 뒤 | 바인드 없음. | 헤더 검사와 바인드. `ttsched_wait_next_period_internal()`은 잠들기 전마다 이를 반복하고, 009 wait 함수는 실행 모델 TT에 대해서만 바인드한다. 스레드는 자기가 저장한 `bind_word`와 그 바인드 때의 `instance_id`를 보관한다(§3.3). |
| `map_tt_shm()`과 `unmap_shm()` | `/timpani_ttsched`를 읽기 전용으로 매핑하고, 매핑 해제한다. | TT 완료 객체도 읽기-쓰기로 매핑하고, 검사하고, 매핑 해제한다(§3.6). |

- 라이브러리는 취득한 Job의 마감을 대입 다섯 곳에서 저장한다 [Current]: `ttsched_wait_next_period_internal()`에 세 곳(행 2, 그리고 행 3의 두 곳), `ttsched_wait_data()`에 한 곳, `ttsched_wait_data_until()`에 한 곳이다. 마커의 호출 지점은 세 곳이다(행 1). 라이브러리는 더 이상 Job의 마감을 보관하지 않는다. 모니터가 `t_dl`을 TT 릴리스 로그에서 가져오기 때문이다. 릴리스 기록 읽기는 남는다. 이 읽기가 릴리스와 테이블 게시의 깨움을 구별하기 때문이다 [Current]. 열린 Job은 객체를 매핑 해제하고 다시 매핑해도 남는다. 슬롯이 아직 그 바인드의 것인지는 종료할 때 가드가 정하기 때문이다. `open` 필드, 기억해 둔 `bind_word`와 `instance_id`를 스레드 로컬 Job 상태에 두는 것, 설치하지 않는 내부 헤더 두 개, 저장하던 마감의 제거는 이 문서의 세부 사항이다.
- 라이브러리가 바인드할 때 이미 게시되어 있는 릴리스는 바인드 시점보다 새롭지 않으므로, 라이브러리가 이를 Job으로 취득해 그 종료를 쓰더라도 모니터는 `unbound`로 센다. 이는 바인드 스냅샷의 카운터를 가진 L1 Source의 대기 중인 릴리스에 해당하고, 이미 게시되어 있는 릴리스(릴리스 카운터 == 토큰 + 1)를 취득하는 `ttsched_wait_data()`와 `ttsched_wait_data_until()`에도 해당한다 [Current]. 바인드 뒤의 첫 Job만 영향을 받을 수 있다.
- D-DM-07 옵션 B에서는 헤더 `sample-apps/src/tt_completion.h`와 `libttsched.c`에 있는 마커 연산의 정적 검사를 같은 단계에서 제거한다(SRS-013-FR-L-007). `/timpani_ttsched`는 레이아웃, 크기(1296 바이트), 버전(2), 읽기 전용 매핑을 그대로 유지한다. 이는 지금 코드의 값이다 [Current].
- `sample-apps/src/libttsched.h`의 공개 함수이며, 모두 이름, 인자, 반환값이 바뀌지 않는다: `ttsched_init`, `ttsched_refresh_protocol_probes`, `ttsched_wait_next_period`, `ttsched_wait_next_period_until`, `ttsched_release_source`, `ttsched_current_job_token`, `ttsched_signal_ready`, `ttsched_wait_data`, `ttsched_wait_data_until`, `ttsched_data_metadata`.

## 6. Timer Master 변경

변경은 `timpani-n/src/timer_master.cpp`와 `timpani-n/src/phase0_handover.cpp`에 있다. 릴리스 경로에 더하는 것, 그리고 로그와 소유자 표를 `TimerMaster`에 넘겨주는 것은 (approved)이다(OI-DM-03).

| 위치 | 지금 [Current] | 추가 |
|:--|:--|:--|
| `TimerMaster::wake_task()` (레거시 모드) | `schedule_mutex_`를 잡고, 태스크 인덱스를 찾고, `ttsched_shm_publish_release()`를 호출한 다음 futex 깨움을 한다. | 게시 호출과 futex 깨움 사이에, 같은 뮤텍스 아래에서 `log_release()`. CPU별 스레드는 이 뮤텍스로 직렬화되므로, 태스크마다 한 시점에 쓰기 주체는 하나다. |
| `Phase0RtPort::fire()` (Phase 0 모드) | 락을 잡지 않는다. `ttsched_shm_publish_release()`를 호출한 다음 futex 깨움을 한다. | 둘 사이에 `log_release()`. 쓰기 주체는 상주 스레드뿐이다. |
| `TimerMaster::set_schedule_table()` (레거시 모드) | 게시의 시작부터 끝까지 `schedule_mutex_`를 잡는다. 유지되는 태스크의 인덱스는 그대로 두고, 새 태스크에는 가장 낮은 미사용 인덱스를 카운터 0으로 주며, 32개 카운터 모두에 1을 더한다. | `ttsched_shm_end_publish()` 전에 새 TT 게시 세대의 소유자 표를 쓴다. 워크로드 해시와 태스크 해시가 같고 은퇴 표식이 설정되어 있지 않으면 인덱스는 자기 `owner_epoch`를 유지한다. §4.3의 전제 조건 검사는 여기서 실행된다. |
| `phase0::arm_handover()` (Phase 0 모드, 조정자 단계, 릴리스 경로에 있지 않다) | 경계 전에 `ttsched_shm_begin_publish()`와 `write_shm_image()`를 호출한다. `RtEngine::apply()`는 경계에서 상주 스레드 안에서 `ttsched_shm_end_publish()`를 호출한다. `phase0::ShmOwners`는 각 인덱스의 태스크 해시를 담는다. | `RtEngine::apply()`가 게시하는 TT 게시 세대의 소유자 표를 `write_shm_image()` 옆에서 쓴다. `RtEngine::apply()`에는 아무것도 더하지 않는다. 전제 조건 검사는 Timer Master가 소유자 표의 내용을 만들 때, `arm_handover()` 앞에서 실행된다. 경계 앞의 시간이 빠듯한 구간에는 소유자 표의 저장만 더해진다. |
| `TimerMaster::remove_workload()` (레거시 모드) | 슬롯 테이블에서 그 워크로드의 슬롯을 제거하고 스레드를 다시 시작한다. TT 게시를 시작하지 않으며 태스크 인덱스 맵을 바꾸지 않는다. | 그 워크로드가 소유한 인덱스마다 은퇴 표식을 저장한다(인덱스마다 저장 한 번, `schedule_mutex_` 아래에서, 릴리스 경로 밖에서). |

- 릴리스 경로에는 `log_release()`의 저장들과 TT 게시 세대 로드 한 번이 더해진다. 락, 시스템 콜, 힙 할당은 더해지지 않는다(SRS-013-NFR-003). 레거시 모드에서는 릴리스 스레드가 `wake_task()` 직전에 자신의 깨어남 지터도 기록한다. 이 기록은 이 설계에 속하지 않으며(PR [#137](https://github.com/eclipse-timpani/timpani26/pull/137)), 역시 락, 시스템 콜, 힙 할당을 쓰지 않는다. 두 릴리스 경로는 도우미 함수 하나, `tt_publish_release()`를 호출한다. 이 함수가 릴리스를 게시한 다음 로그에 기록하므로, 로그에는 항상 릴리스 기록의 카운터와 마감이 담긴다. 로그는 시작할 때 한 번 할당한다. 한 TT 게시 세대의 소유자 표는 그 TT 게시 세대가 `/timpani_ttsched`에서 안정되기 전에 완성된다. 따라서 새 TT 게시의 릴리스는 더 오래된 소유자 표를 만나는 일이 없다. 이 순서는 이 문서의 세부 사항이며, 도우미 함수도 그렇다. "not monitorable" 줄(§4.3)은 게시한 뒤에, Phase 0 모드에서는 `arm_handover()`가 반환한 뒤에 출력한다. 게시 단계는 테이블을 적용하는 스레드에서 실행된다. 이 스레드는 자체 스케줄링 정책을 설정하지 않으며 [Current], 결코 상주 실시간 스레드가 아니다.
- `TimerMaster`는 TT 릴리스 로그와 소유자 표를, 기본값이 null인 추가 생성자 인자 두 개로 받는다 (approved)(OI-DM-03). null은 로그와 소유자 표가 없다는 뜻이다. 승인은 대신 추가 공개 메서드 하나를 쓰는 것도 허용한다. 생성자를 고른 것은 이 문서의 세부 사항이다. `TimerMaster`의 기존 공개 메서드는 하나도 삭제하거나 이름을 바꾸지 않는다. LLD-011은 자기 추가 사항에 대해 같은 승인 규칙을 기록한다. §7에는 같은 항목에 속하는 `add_dmiss`와 `DeadlineMonitor`의 생성자가 있다. 이슈 #60의 레거시 경합은 남는다: 옛 테이블의 스레드가 새 TT 게시 세대 아래에서 릴리스를 게시할 수 있다 [Current]. 그런 릴리스도 다른 릴리스와 똑같이 로그에 기록한다(OI-DM-13). 레거시 테이블 게시 전후의 릴리스를 클라이언트가 취득하지 않는 경우는 §11에 있다.

## 7. DeadlineMonitor, 보고 스레드, FaultMonitor

```cpp
struct ScanTime { uint64_t mono_ns; uint64_t tai_ns; };                          // read once per scan by the monitor core
constexpr bool dm_late(uint64_t t_end, uint64_t t_dl) { return t_end > t_dl; }   // the two compares of the TT deadline source; verdict rule of D-DM-02
constexpr bool dm_expired(uint64_t now, uint64_t t_dl) { return now > t_dl; }
struct DeadlineSource {                                                          // one per job class; scan(): no system call, allocation, lock or log output
    virtual ~DeadlineSource() = default; virtual void scan(const ScanTime& now) noexcept = 0;
    virtual uint64_t marked_total() const { return 0; }                          // only the EVT deadline source overrides it
};
class TtDeadlineSource;                                                          // final, derives from DeadlineSource; §4.2, with now.tai_ns
class EvtDeadlineSource;                                                         // final, derives from DeadlineSource; deadline_scan(shm, now.mono_ns), unchanged
class DeadlineMonitor {                                                          // public part
    explicit DeadlineMonitor(std::vector<DeadlineSource*> sources, uint64_t period_ns = SCAN_PERIOD_NS, int fifo_priority = FIFO_PRIORITY);
    bool start(); void stop();                                                   // the list of sources is fixed at start()
    uint64_t scans() const; uint64_t scan_overrun() const; uint64_t marked_total() const;   // marked_total(): kept; the sum over the sources
    int clock_error() const; int sleep_error() const;                            // first errno of each kind, 0 = none; for a thread that may log (§4.1)
};
void add_dmiss(uint64_t workload_id_hash, uint64_t task_id_hash, uint32_t n);    // the one added public method of FaultMonitor; (approved), OI-DM-03
```

**생성자 변경.** `DeadlineMonitor`의 생성자는 Event 객체를 받으며, 객체가 null이면 `start()`는 false를 반환한다 [Current]. 설계에서는 생성자가 마감 소스 목록을 받으며, Event 객체가 없는 것은 오류가 아니다. `marked_total()` [Current]은 `DeadlineMonitor`의 공개 메서드로 남는다. 이 메서드는 표시된 Event 기록의 수를 반환하며, 그 수는 EVT 마감 소스가 유지한다: `DeadlineSource`에는 기본값이 0인 메서드 `marked_total()`이 있고, 모니터는 자기 소스들의 값을 더한다. 추가되는 공개 메서드 `FaultMonitor::add_dmiss`와 `DeadlineMonitor`의 바뀐 생성자(마감 소스 목록)는 OI-DM-03(새 공개 API에 대한 저장소 규칙)의 (approved) 항목이다. 같은 항목에 로그와 소유자 표를 `TimerMaster`에 넘겨주는 방식(§6)도 들어 있다. 기존 공개 메서드는 삭제되거나 이름이 바뀌지 않는다. 인터페이스 `DeadlineSource`와 `marked_total()` 뒤에 있는 계수의 위치는 이 문서의 세부 사항이다.

**`main`이 하는 시작과 정지.** `EvtRuntime::start_threads_locked()`가 `DeadlineMonitor`를 만들며, `main`은 011 Phase 0 모드에서 Event 런타임을 시작하지 않는다 [Current]. 설계에서는 두 Timer Master 모드 모두에서 `main`이 모니터를 소유한다(D-DM-03). 이를 위해 아래 단계의 순서를 담는 새 클래스 `DeadlineService`를 둔다. `main`은 이 클래스를 만들고 `start()`와 `stop()`을 호출한다. 이 클래스는 이 문서의 세부 사항이다:

1. TT 완료 객체를 만들어 초기화하고(§3.6), TT 릴리스 로그와 소유자 표를 만든다. 시점은 `TimerMaster`의 생성자가 `/timpani_ttsched`를 초기화하기 전이며(라이브러리가 두 객체를 함께 매핑하기 때문이다), 노드가 TIMPANI-O에 연결하기 전이다. 시작 과정에서의 이 위치는 이 문서의 세부 사항이다. 이 부분은 `main`이 직접 한다. 테이블은 연결한 뒤에야 도착한다 [Current]. 그다음 Event 런타임을 통해 Event 객체를 만든다. 011 Phase 0 모드에서는 만들지 않는다.
2. TT 마감 소스로 모니터를 시작하며, Event 객체가 있으면 EVT 마감 소스도 함께 넣는다. 모니터가 시작되지 않으면 008 규칙이 말하는 대로 Event 객체를 제거하고, TIMPANI-N은 이를 로그에 남긴다.
3. 보고 스레드들을 시작한다: Event 런타임을 통해 Event 폴러(`EvtFaultPoller`)를 시작하고, 그다음 TT 마감 실패 보고 스레드를 시작한다. 1단계와 3단계를 위해 Event 런타임의 시작을 객체 단계와 폴러 단계로 나눈다. 메서드는 `create_object()`, `scan_object()`, `start_poller()`, `stop_poller()`, `remove_object()`다. Event 폴러가 시작되지 않으면 Event 마감 실패를 보고할 주체가 없다: 모니터를 정지하고, Event 객체를 제거하고, 자기 상태를 유지하는 같은 TT 마감 소스로 새 모니터를 시작한다. TT 마감 실패 보고 스레드가 시작되지 않으면 TIMPANI-N은 이를 로그에 남긴다. 그때 마감 실패는 세지만 보고하지 않는다. 이 분할과 두 실패 경우는 이 문서의 세부 사항이다.
4. 정지 순서(D-DM-03): 보고 스레드들(`EvtFaultPoller`, TT 마감 실패 보고 스레드), 그다음 모니터다. 모니터가 정지한 뒤 Event 객체를 제거하고 TT 완료 객체의 `magic`을 0으로 설정한다. 상위 문서는 이 두 단계의 순서를 정하지 않으며, 코드는 Event 객체를 먼저 제거한다. 이렇게 하면 지금의 `EvtRuntime::stop()` 순서가 유지된다: 폴러, 모니터, 객체 [Current]. 설계에서는 Event 런타임이 더 이상 모니터를 갖지 않는다. TT 마감 실패 보고 스레드는 모니터보다 먼저 정지하므로 마지막 카운터를 보지 못한다. 그래서 `DeadlineService::stop()`은 마지막 단계로, 카운터가 있는 모든 슬롯의 카운터를 `scans`, `scan_overrun`과 함께 노드 로그에 쓰며, 이 단계에서 `FaultMonitor`에는 아무것도 더하지 않는다. `main`은 마지막 릴리스 뒤, 노드가 TIMPANI-O와의 연결을 끊기 전에 `stop()`을 호출한다. 보고 스레드들의 보고가 이 연결을 쓰기 때문이다. 이 사항들은 이 문서의 세부 사항이다.

```text
tt_miss_reporter():                                  // TT miss reporter: reporter thread that is not on the detection path; period 100 ms (candidate)
  each period, for each slot i:
      s = read_stats(i); if not consistent: continue  // (owner_epoch, retired, missed, prev) as one consistent view, §2.4
      if s.prev.owner_epoch != rep[i].logged_epoch:  // an owner that left and is not logged yet; nothing is added
          write the counters of s.prev to the node log, unless all are 0; rep[i].logged_epoch = s.prev.owner_epoch
      if s.owner_epoch != rep[i].owner_epoch:
          o = read_owner(i); if o.owner_epoch != s.owner_epoch: continue    // look again in the next period
          rep[i].owner_epoch = s.owner_epoch; rep[i].workload_hash = o.workload_hash; rep[i].task_hash = o.task_hash; rep[i].added = 0
      n = (int32_t)(s.missed - rep[i].added)         // signed difference; never negative under one owner_epoch (§4.2)
      if n > 0 and not s.retired: fault_monitor.add_dmiss(rep[i].workload_hash, rep[i].task_hash, (uint32_t)n); rep[i].added = s.missed   // a retired owner has left: nothing is added; its counters reach the node log through prev
```

TT 마감 실패 보고 스레드는 D-DM-10의 보고 스레드다. 감지 경로에 있지 않은 보고 스레드이며, 자체 스케줄링 정책을 설정하지 않고 모니터 우선순위보다 낮게 실행된다. 자신이 아는 소유자 아래에서만 양의 차이를 더한다. 떠난 소유자의 계수는 노드 로그에 쓰고 더하지 않는다(SRS-013-FR-N-014). 은퇴한 소유자에게도 마찬가지다: 은퇴 표식 뒤에 보고 스레드는 그 슬롯에 대해 아무것도 더하지 않으며, 카운터는 다음 TT 게시가 `prev`로 옮길 때 노드 로그에 도달한다. 보고 스레드는 `prev`를, 그 `owner_epoch`가 자신이 그 슬롯에 대해 마지막으로 로그에 남긴 것과 다를 때 로그에 남긴다. 보고 스레드는 노드 로그에 다음도 쓴다: `unbound` 계수가 0보다 큰 태스크에 대해 소유자당 한 번 한 줄, 그리고 `late`, `expired`, `unjudged`, `closed_by_update`가 그 태스크의 마지막 카운터 줄과 다를 때 그 태스크의 카운터 줄. 한 슬롯의 두 카운터 줄 사이에는 최소 `COUNTER_LOG_TICKS` = 10 (candidate) 보고 스레드 주기, 곧 1 s를 둔다. 그 사이의 변경은 다음 줄에 쓴다. 줄은 태스크를 두 해시로 나타내며, 해시가 그 카운터의 소유자 것일 때에만 적는다. 로그 줄은 이 문서의 세부 사항이다. 보고에는 워크로드와 태스크의 이름이 필요하므로, `main`은 테이블의 모든 TT 항목에 대해 프로세스를 찾지 못했을 때에도 이름과 슬롯을 기록한다. 클라이언트가 나중에 바인드할 수 있고, 레거시 제거에는 은퇴 표식을 위한 워크로드 해시가 필요하기 때문이다. Event 경로는 `EvtFaultPoller`를 구현된 그대로 유지한다.

**`FaultMonitor::add_dmiss(workload_id_hash, task_id_hash, n)`.** 이 메서드는 (approved)이다(OI-DM-03). `dmiss_mutex_`를 잡은 상태에서 키(워크로드 해시, 태스크 해시)의 태스크별 DMISS 계수에 `n`을 더하고 그 키의 한도를 읽는다. 한도가 0보다 크고 계수가 한도보다 크면 보고 게이트에 묻는다. 뮤텍스를 놓은 뒤, 게이트가 이 호출에 보고를 주었으면 두 해시와 `fault_type = FAULT_DMISS`를 담은 `FaultEvent`로 폴트 콜백을 호출한다. 이벤트의 다른 필드는 0이다. 모니터에는 CPU 번호도 BPF 시각도 없기 때문이다. `n`이 0인 호출은 아무것도 하지 않는다. 이것은 `FaultMonitor::ring_buf_callback()`이 `FAULT_DMISS` 이벤트 하나에 적용하는 규칙이다 [Current]: 계수를 `current_limit`과 비교하고, `DmissReportGate`를 통해 워크로드당 보고를 한 번 하고, 콜백은 뮤텍스 밖에서 호출한다. 콜백은 호출한 스레드에서 FaultInfo 메시지를 보낸다 [Current]. 여기서는 그 스레드가 보고 스레드이며, 이는 이 문서의 세부 사항이다. protobuf 메시지는 바뀌지 않는다. `clear_state()`는 테이블을 적용할 때마다 계수, 한도, 게이트를 지운다 [Current]. 보고 스레드는 이 규칙을 바꾸지 않는다(OI-DM-09).

## 8. BPF 변경

- D-DM-07 옵션 B (approved, OI-DM-05)에서는 완료 기록을 도입하는 바로 그 단계에서 프로그램 `tt_job_complete`(`timpani-n/src/bpf/timpani.bpf.c`의 `SEC("fentry/futex_wake")`)를 제거한다. 이것은 `FAULT_DMISS`를 내보내는 유일한 BPF 코드다 [Current]. `timpani.bpf.c`에 있는 `sample-apps/src/tt_completion.h`의 include와 `timpani-n/CMakeLists.txt`의 BPF 빌드 규칙에 있는 그 항목 [Current]은 헤더와 함께 제거한다. 그러면 BPF는 TT 마감 판정을 하지 않으며, 커널 BTF의 `futex_wake`에 대한 의존성도 프로그램과 함께 없어진다.
- `FAULT_DMISS`는 `timpani-n/src/bpf/maps.h`에서 값 0을 유지하고 예약된 채로 남는다: 이 값은 다른 폴트 유형에 다시 쓰지 않으며, 어떤 BPF 코드도 이 값을 내보내지 않는다. 사용자 공간은 `add_dmiss`가 폴트 콜백에 넘기는 이벤트의 유형으로 이 값을 계속 쓴다(§7). `struct FaultEvent`의 레이아웃은 바뀌지 않는다(SRS-013-FR-B-002). 링 버퍼 경로는 남는다: `fault_ringbuf`, `FAULT_BUDGET_EXCEED`를 쓰는 `emit_l2_fault()`, 그리고 `FaultMonitor`의 폴 루프와 콜백 [Current]. 콜백의 `FAULT_DMISS` 분기는 코드에 남고 BPF로부터 이벤트를 받지 않는다. 이 분기는 계수와 보고 결정에 `add_dmiss`와 같은 내부 함수를 쓴다. 두 가지 모두 이 문서의 세부 사항이다.

## 9. 상수

| 이름 | 값 | 표시 | 쓰이는 곳 |
|:--|:--|:--|:--|
| `REL_LOG_DEPTH` | 16 | (candidate) | TT 릴리스 로그 링(§2.1); 스캔의 2~4단계(§4.2); 전제 조건(§4.3). 2의 거듭제곱이다(§4.3). |
| `ring_depth` | 16 | (candidate) | 한 슬롯의 완료 기록 링(§2.3). `REL_LOG_DEPTH` 이상이며 2의 거듭제곱이다(§4.3). |
| 종료 진행 중 한도 `BUSY_SCAN_LIMIT` | 8 스캔 | (candidate) | 스캔의 4단계: BUSY로 남아 있는 기록은 판정 없이 닫는다. |
| 스캔 주기 `DeadlineMonitor::SCAN_PERIOD_NS` | 1 ms | (candidate) | 모니터 루프(§4.1). 지금 코드의 값은 1 ms다 [Current]. |
| 모니터 우선순위 `DeadlineMonitor::FIFO_PRIORITY` | `SCHED_FIFO` 97 | (candidate) | 모니터 스레드. Timer Master 99와 Replenisher 98보다 낮다. 세 우선순위는 지금 코드의 값이다 [Current]. |
| 보고 스레드 주기 | 100 ms | (candidate) | TT 마감 실패 보고 스레드(§7). `EvtFaultPoller`는 같은 주기를 쓴다 [Current]. |
| `STATS_READ_TRIES` | 8 | (candidate) | TT 마감 실패 보고 스레드가 일관된 뷰나 소유자 항목 하나를 얻기 위해 시도하는 횟수(§2.4). |
| `COUNTER_LOG_TICKS` | 보고 스레드 주기 10번, 1 s | (candidate) | 노드 로그에서 한 슬롯의 두 카운터 줄 사이의 최소 간격(§7). |
| 전제 조건 여유 | 4 | (candidate) | 감시 불가 검사(§4.3). |
| 감지 상한 | 2 ms | (candidate) | 스캔 주기 하나에 깨움 지연을 더한 값; SRS-013-FR-N-002. P2에서 측정하여 확정한다. |
| `slot_count`, `slot_size`, 객체 크기 | 32, 576 바이트, 18,496 바이트 | 크기에 대해 (candidate) | TT 완료 객체(§2.3). `TIMPANI_MAX_TASKS` = 32 [Current]. |

## 10. 실시간 규율

| 경로 | 허용 | 허용하지 않음 |
|:--|:--|:--|
| 모니터 스캔(스레드 `SCHED_FIFO` 97 (candidate), 비격리 CPU에서 실행; 배치는 서비스 유닛이 강제한다 (approved), OI-DM-10) | 스캔당 시계 읽기 두 번과 그 뒤의 full 메모리 배리어 한 번, 절대 시각 수면, 로그·소유자 표·TT 완료 객체의 원자적 로드, 자기 전용 상태의 갱신, 바뀐 뷰의 저장(§2.4). compare-and-swap을 쓰는 008의 Event 스캔. | 힙 할당, 락, 블로킹 I/O, gRPC, 로그 출력, TT 마감 소스 안의 재시도 루프, 마감 소스 안의 시스템 콜. |
| Timer Master 릴리스 경로(`wake_task()`, `Phase0RtPort::fire()`) | 게시 호출 옆에서 하는 `log_release()`의 저장들과 TT 게시 세대의 로드 한 번. | 새 락, 시스템 콜, 힙 할당, 소유자 표 쓰기. |
| 라이브러리 종료 쓰기(애플리케이션 스레드, 다음 `ttsched_wait_*()` 호출에서) | 종료 쓰기 가드의 로드 두 번, `write_end()`의 저장들, full 메모리 배리어 한 번, vDSO를 통한 시계 읽기 한 번. | 블로킹 시스템 콜, 락, 루프. 마커 시스템 콜은 D-DM-07 옵션 B에서 제거된다. |
| TT 마감 실패 보고 스레드(감지 경로에 있지 않다. 자체 스케줄링 정책을 설정하지 않으며 모니터 우선순위보다 낮게 실행된다) | `FaultMonitor`의 뮤텍스, 폴트 콜백을 통한 gRPC, 로그 출력, 횟수가 제한된 읽기 재시도. | 로그, 소유자 표, TT 완료 객체에 쓰는 것. 모니터가 의존하는 대기. |

TT 마감 실패 보고 스레드의 "허용하지 않음" 칸은 이 문서의 세부 사항이다.

## 11. 경합 분석

| 인터리빙 | 각 쪽이 보는 것 | 결과 | 카운터 |
|:--|:--|:--|:--|
| 종료 시각은 `t_dl` 전에 찍히고 스캔은 `t_dl` 뒤이며, BUSY가 보인다 | 라이브러리: BUSY를 저장했고, `t_end <= t_dl`을 읽었고, 아직 DONE을 저장하지 않았다. 모니터: `now_tai > t_dl`이고, `c`에 대해 BUSY를 읽는다. | 이 스캔에서는 판정이 없다. 뒤의 스캔이 DONE을 읽고 `t_end`로 판정한다. | `on_time` |
| BUSY 저장 전의 스캔 | 모니터: `now_tai > t_dl`이고, BUSY도 DONE도 읽지 못한다. 라이브러리: BUSY 저장은 그 로드 뒤에 보이게 되며, 라이브러리는 저장이 보이게 된 뒤에 시계를 읽는다(§3.4). | 만료. 뒤에 오는 종료는 `t_end > t_dl`이다. 이 종료는 기록되지만 다시 읽히지 않는다. | `expired`, 한 번 |
| 라이브러리가 BUSY에서 죽는다 | 모니터: 스캔마다 `c`에 대해 BUSY다. | 8 스캔 (candidate) 뒤에 Job을 판정 없이 닫는다. 이후의 릴리스는 종료가 없으며 자기 `t_dl`에서 만료된다. 링 위치가 같은 이후의 릴리스(16번째 릴리스마다)는 더 오래된 카운터의 BUSY 워드를 만난다. §3.5의 읽기 규칙은 이를 "종료 없음"으로 읽으므로, AC-013-06이 말하는 대로 이 릴리스도 만료된다. 한계: 슬롯이 다른 소유자를 받아도 BUSY 워드는 남는다. TIMPANI-N이 운용 중에는 객체에 아무것도 쓰지 않기 때문이다. 새 태스크의 카운터는 0에서 시작하므로 [Current], 이 링 위치에 있는 새 소유자의 Job은 더 새로운 카운터의 BUSY 워드(즉시 `unjudged`로 닫힌다) 또는 자기 카운터의 BUSY 워드(한도 뒤에 `unjudged`로 닫힌다)를 만난다. 이는 새 소유자의 종료 쓰기가 그 워드를 대체할 때까지 이어진다. | `unjudged` 한 번, 그다음 `expired`; 소유자 변경 뒤에는 이 링 위치에 있는 새 소유자의 Job에 대해, 그중 하나가 종료할 때까지 `unjudged` |
| 완료 기록이 `c + 16`에 의해 덮어쓰인다 | 모니터(늦음): `done[c % 16]`에 더 새로운 Job의 기록이 있거나, 읽는 동안 워드가 `c`가 아닌 카운터로 바뀌었다. | 판정 없이 닫는다. | `unjudged` |
| 한 번의 읽기 안에서 같은 카운터의 종료 쓰기 전체가 끝난다 | 라이브러리: 카운터가 `c`이고 TT 게시 세대가 기록과 다른 Job이 모니터의 첫 로드와 마지막 로드 사이에 네 단계를 모두 쓴다. 모니터: 워드는 같고 `tt_gen`은 다르다. | 이 스캔에서는 판정이 없다. 다음 스캔이 완성된 기록을 읽는다(§3.5). `tt_gen`의 두 번째 로드가 없으면 옛 `t_end`를 새 Job의 것으로 여길 수 있다. | 이 스캔에서는 없음 |
| TT 게시를 사이에 두고 완료 기록이 덮어쓰인다 | 모니터(늦음): 레거시 모드는 TT 게시 때 릴리스 없이 모든 카운터에 1을 더하므로 [Current], `c`의 링 위치에는 16번보다 적은 릴리스 뒤에 도달한다. 거기에 있는 기록은 더 새로운 TT 게시 세대를 가진다. | AC-013-09가 요구하는 대로, §3.5의 Job 순서에 따라 판정 없이 닫는다. 한계: `ring_depth`는 `REL_LOG_DEPTH`에 더해, 한 항목이 로그에 남아 있는 동안 일어날 수 있는 TT 게시까지 감당해야 한다. | `unjudged` |
| 읽는 동안 릴리스 로그 항목이 교체된다 | 모니터: `seq_word`가 홀수이거나, 다른 순서 번호의 것이거나, 바뀌었다. | 판정 없이 닫으며 재시도하지 않는다. 3단계가 다음 스캔에서 커서를 옮긴다. | `unjudged` |
| 바인드를 한 스캔 늦게 본다 | 라이브러리: 바인드했고, 그 뒤 Job을 취득하고 종료를 썼다. 모니터: 다음 스캔에서 바인드 워드를 본다. 그 전의 스캔들은 로그에 기록된 릴리스를 `unbound`로 세고 커서를 옮겼다. | 바인드 순회는 링의 가장 오래된 항목이 아니라 커서에서 시작하며, 교체된 항목은 넘어서 계속한다(`unjudged`, §4.2). 스캔이 바인드 워드를 보기 전에 `unbound`로 센 릴리스는 바인드 시점보다 새로워도 `unbound`로 남는다. 이런 릴리스는 바인드 뒤의 첫 Job일 수밖에 없다. 이후의 모든 Job은 판정된다. | `unbound` |
| 열린 Job이 있는 채로 소유자가 바뀐다 | 모니터: `owner_epoch`가 바뀌었다. | 커서부터 가장 새 항목까지의 항목들을 닫는다. 태스크는 바인드되지 않은 상태가 된다. 이 스캔 전에 로그에 기록된 새 소유자의 릴리스도 닫히며 떠난 소유자의 것으로 센다. 이는 이 문서의 세부 사항이다. | `closed_by_update` |
| 소유자 변경 뒤에 이전 소유자의 Job이 종료한다 | 이전 클라이언트: 슬롯이 다른 소유자를 받기 전에 자기 Job을 취득했다. `tt_job_end()`는 그 클라이언트의 다음 wait 호출에서, 그 뒤 어느 시각에든 실행된다. 새 소유자: 그 클라이언트가 슬롯에 자기 바인드 워드를 저장했다. | 이전 클라이언트에게는 종료 쓰기 가드가 실패한다: 슬롯의 `bind_word`가 자신이 마지막으로 저장한 워드가 아니므로 아무것도 쓰지 않는다(§3.4). 새 소유자의 클라이언트가 아직 바인드하지 않은 동안에는 가드가 통과할 수 있다. 그때 기록은 이전 소유자의 TT 게시 세대를 싣고, §3.5의 읽기 규칙은 새 소유자의 Job에 대해 이를 "종료 없음"으로 읽는다. 바인드 워드가 바뀌지 않는 동안 슬롯 하나에는 쓰기 주체가 하나다(§2.3). 남는 구간: 가드는 저장 전의 검사이며, 저장과 하나의 원자적 단계가 아니다. 가드를 통과한 뒤 새 소유자의 클라이언트가 바인드할 때까지 저장이 지연된 이전 클라이언트는 그래도 네 단계를 쓴다. 그 쓰기가 아직 어떤 스캔도 읽지 않은 새 소유자의 완료 기록을 대체하면, 그 Job은 "종료 없음"으로 읽히고(더 오래된 TT 게시 세대) 자기 `t_dl`에서 `expired`로 센다. 이전 클라이언트의 워드가 더 새로운 카운터의 BUSY인 동안에는 커서에 있는 Job이 "덮어쓰임"으로 읽힌다. 영향을 받는 새 소유자의 Job은 많아야 하나다. | 없음; 남는 구간에서는 새 소유자의 Job 하나에 대해 `expired` 또는 `unjudged` |
| 이전 소유자의 클라이언트가 바인드 워드를 늦게 저장한다 | 이전 클라이언트: 스냅샷과 바인드 저장 사이에서 선점되었고, 그 사이에 소유자가 바뀌었다. 그 뒤 새 소유자의 슬롯에 자기 바인드 워드를 저장한다. 새 소유자: 그 클라이언트가 다음 바인드 때 슬롯의 워드가 자기 것이 아님을 발견하고 자기 바인드 워드를 다시 저장한다(§3.3). | 두 저장 사이에 있는 새 소유자의 종료는 가드에 실패하여 쓰이지 않는다. 그 Job 하나는 종료가 없다: 자기 `t_dl`에서 `expired`로 세거나, 스캔이 아직 새 소유자를 바인드하지 않았으면 `unbound`로 센다. 이후의 모든 Job은 평소대로 판정된다. | 새 소유자의 Job 하나에 대해 `expired` 또는 `unbound` |
| 유지되는 태스크가 새 TT 게시를 사이에 두고 멈춰 있다 | 모니터: `owner_epoch`가 바뀌지 않는다. 태스크는 바인드된 채로 남고 커서는 이어진다. | 열린 Job은 자기 `t_dl`에서 한 번 만료된다. 이후의 모든 릴리스는 자기 `t_dl`에서 만료된다. `FaultMonitor`의 계수는 테이블 적용으로 지워진다 [Current] (OI-DM-09). | `expired` |
| 테이블 게시 전후의 릴리스를 클라이언트가 취득하지 않는다 | 라이브러리 [Current]: 레거시 TT 게시는, 클라이언트가 그 때문에 깨워졌지만 아직 읽지 않은 릴리스를 낡은(stale) 것으로 만든다. 또는 두 모드 모두에서, 객체가 유효하지 않은 동안 wait 호출이 -1을 반환하고 클라이언트가 객체를 다시 매핑하는데, 그 사이에 릴리스가 게시된다. 그 릴리스는 결코 시작되지 않는다. 모니터: 유지되고 바인드된 태스크의 로그 항목이 있고 종료가 없다. | 그 항목은 자기 `t_dl`에서 만료된다: 애플리케이션이 일으키지 않았는데도 세는 마감 실패다. 이 설계는 이에 대한 규칙을 추가하지 않는다. 이슈 #60과 함께 해결한다(OI-DM-13). 라이브러리 동작은 코드에서 읽은 것이며 실행해 보지는 않았다. | `expired` |
| 클라이언트가 매핑을 유지한 채 데몬이 재시작한다 | 클라이언트: `/timpani_ttsched`의 `magic`이 0이고, 그 뒤 다음 바인드 때 새 `instance_id`를 본다. 새 데몬: TT 완료 객체는 모든 슬롯이 0으로 채워진 채 초기화되어 있고, 모니터 상태는 비어 있으며, 모든 태스크가 바인드되지 않은 상태다. | 클라이언트가 다시 바인드하고, 판정은 새 바인드 시점 뒤에 시작한다. 데몬이 내려가 있는 동안 열려 있던 Job은 판정하지 않는다(OI-DM-12). 009 wait 함수로만 대기하는 태스크는 애플리케이션이 `ttsched_init()`을 호출한 뒤에야 다시 바인드한다(§3.6). | 바인드할 때까지 `unbound` |
| 데몬 재시작 전에 취득한 Job의 종료 쓰기 | 클라이언트: `tt_job_end()`는 새 데몬이 객체를 초기화한 뒤, 클라이언트의 다음 wait 호출에서 실행된다. 헤더의 `instance_id`는 바인드 때의 값이 아니고, 자기 슬롯의 `bind_word`는 자신이 마지막으로 저장한 워드가 아니다. | 종료 쓰기 가드가 실패하고 클라이언트는 아무것도 쓰지 않는다(§3.4). 남는 한계, OI-DM-12: 데몬이 슬롯을 초기화하기 전에 가드를 통과하고 초기화한 뒤에 저장하는 종료 쓰기다. 그 저장은 초기화된 객체에 들어갈 수 있다. 정상 재시작 뒤에는 TT 게시 세대 값이 반복되므로 [Current], 그 기록이 새 실행의 어떤 Job의 TT 게시 세대와 카운터를 실을 수 있다. 그 릴리스가 새 바인드 시점 뒤에 오면, 스캔은 종료하지 않은 Job에 대해 유효한 종료를 읽을 수 있다. | 없음; 남는 구간에서는 종료하지 않은 Job 하나에 대해 `on_time` |
| 카운터 순환(wrap) | 양쪽 모두 `(int32_t)(a - b)`로 비교한다. 두 깊이가 모두 2의 거듭제곱이므로 `c % ring_depth`와 로그 위치는 일관되게 유지된다(§4.3). | 영향 없음. | 없음 |
| 보고 스레드의 두 읽기 사이에 테이블이 적용된다 | 보고 스레드: `clear_state()` [Current] 전에 세었고 그 뒤에 더해지는 차이. | 그 마감 실패는 `FaultMonitor`의 새 계수에 들어간다. P1에서는 받아들인다(OI-DM-09). | `late`, `expired` |

- **재시작 뒤의 객체.** TIMPANI-N은 데몬이 시작할 때마다 TT 완료 객체를 초기화한다(§3.6): 모든 바인드 워드와 완료 기록을 0으로 채우고, `instance_id`는 새 값이다. 그래서 이전 데몬 실행의 워드는 객체에 하나도 남지 않는다. 정상 정지가 `/timpani_ttsched`를 제거하고 새 객체가 낮은 TT 게시 세대에서 다시 시작하는데도 그렇다 [Current]. 재시작 전에 Job을 취득한 클라이언트는 아무것도 쓰지 않는다. 종료 쓰기 가드가 다른 `instance_id`를 발견하기 때문이다(§3.4). 남는 한계는 데몬이 슬롯을 초기화하기 전에 가드를 통과하고 초기화한 뒤에 저장하는 종료 쓰기다(위의 행, OI-DM-12).
- **TT 게시를 사이에 두고 덮어쓰인 기록.** 레거시 모드에서 TT 게시는 릴리스 없이 모든 카운터에 1을 더하므로 [Current], 카운터 `c + 16`에는 16번보다 적은 릴리스 뒤에 도달할 수 있다. 그래서 §3.5의 읽기 규칙은 Job 순서를 쓴다: `done[c % 16]`에 있는 더 새로운 TT 게시 세대의 기록은 "덮어쓰임"을 뜻하고, 스캔은 AC-013-09가 요구하는 대로 `unjudged`로 센다. 이 규칙의 한계는 링의 깊이다(§3.5).

## 12. 테스트 접점

이 절은 테스트가 무엇을 구동하는지를 말하며, 결과를 제시하지 않는다. 기록 프로토콜 테스트는 §5의 내부 헤더들을 테스트에서 include한다. `timpani-n/tests/test_timpani_evt_shm.cpp`와 `timpani-n/tests/test_libttsched.cpp`가 기존 프로토콜에 대해 하는 것과 같다 [Current]. 스캔 테스트는 시각을 입력으로 주어 `tt_scan_task()`를 호출한다.

| 호스트 테스트 | 구동하는 것 | AC-013 ID |
|:--|:--|:--|
| 릴리스 로그 쓰기와 읽기 | 쓰기의 다섯 단계와 각 단계 뒤의 읽기; 교체된 항목; 순서 번호 순환(wrap). | AC-013-09 |
| 종료 쓰기와 종료 읽기 | 바뀐 `bind_word`, 바뀐 `instance_id`, 바인드 없음에 대한 종료 쓰기 가드; 테스트가 설정하는 시계로 하는 네 단계; 각 단계 뒤의 읽기; 더 오래된 Job의 기록에서 시작한 읽기의 두 워드 로드 사이에 들어오는, 해당 Job 자신의 BUSY 저장; 읽기 한 번 안에 들어오는, 카운터가 같고 TT 게시 세대가 다른 종료 쓰기 전체; 실패하는 시계 읽기; 네 가지 결과: 더 새로운 Job의 기록, 더 오래된 Job의 기록, 다른 TT 게시 세대의 기록이 있을 때, 그리고 더 새로운 카운터의 BUSY 워드와 더 오래된 카운터의 BUSY 워드가 있을 때; `t_end == t_dl`. | AC-013-02, AC-013-04, AC-013-15 |
| 종료 쓰기 대 스캔 | `t_dl` 전후에서 BUSY 저장, 시계 읽기, DONE 저장, 스캔의 모든 순서; 만료 판정 뒤의 종료. | AC-013-03, AC-013-15 |
| 스캔: 열린 Job과 초과 실행 | 종료가 없는 Job, 블록되는 Job, 릴리스당 마감 실패 하나; n번의 이후 릴리스 뒤의 종료, 초과 실행한 Job의 늦은 종료가 있는 경우와 없는 경우. | AC-013-01, AC-013-05, AC-013-14 |
| 스캔: 소유자 표와 바인드 | TT 게시를 사이에 두고 유지된 소유자, 바뀐 소유자, 해제된 슬롯. 은퇴 표식과, 새 `owner_epoch`가 올 때까지 유지되는 카운터. §4.3의 전제 조건을 충족하지 못하는 태스크. 바인드 워드와 바인드 시점, 늦게 본 바인드, 바인드 순회 중에 교체된 항목, 라이브러리가 다시 저장하는 바인드 워드, 객체 없음, 결코 바인드하지 않는 클라이언트. | AC-013-07, AC-013-08 |
| 스캔: 멈춘 모니터 | 두 스캔 사이에 `REL_LOG_DEPTH`보다 많은 릴리스; 덮어쓰인 기록; 종료 진행 중 한도; 쓰기 주체가 BUSY에서 죽은 뒤의 릴리스. | AC-013-09, AC-013-15 |
| 스캔 경로 | 스캔 함수는 시계에도 수면에도 링크되지 않는다; 테스트용 마감 소스를 넣은 모니터 루프. | AC-013-13 |
| `FaultMonitor::add_dmiss`, 모니터 코어, EVT 마감 소스 | 한도와 비교하는 계수, 공통 게이트를 통한 워크로드당 보고 한 번, 한도가 설정되지 않은 경우; 소스를 거친 기존 Event 스캔 사례; 시작과 정지 순서; Event 객체 없이 하는 시작. | AC-013-01, AC-013-11 |
| 라이브러리 종료 경로 | 세 지점의 `tt_job_end()`; 지금 마감을 저장하는 다섯 대입 지점의 Job 상태; 009 wait 함수(SRS-013-FR-L-006). | 없음 |

다음은 타깃에서만 확인할 수 있다. AC-013-06(kill된 프로세스), AC-013-10(시작 전에 커널 TAI 오프셋을 37 s로 설정), AC-013-12(011 Phase 0 모드), AC-013-16(PR #58의 TT 릴리스 사례 16개)은 타깃 실행으로만 확인한다(SRS-013 §7). 실제 릴리스 스레드가 있는 두 Timer Master 모드와, `fentry/futex_wake` 프로그램 없이 BPF 스케줄러가 로드되는 것도 타깃에서 확인해야 한다. 모니터 스레드의 스레드 정책과 배치, 그리고 라이브러리 시계 읽기의 vDSO 경로도 마찬가지다. §3.4의 두 full 메모리 배리어는 코드의 규칙이다: 코드 검토가 타깃 아키텍처마다 이를 확인하고, 호스트 테스트 "종료 쓰기 대 스캔"이 그 전후의 순서들을 구동한다. 레거시 모드에서 AC-013-04와 AC-013-07의 타깃 실행에서는 테이블 갱신 직후에 유지되는 태스크의 `expired` 하나가 나올 수 있다. 이는 게시 전후에 클라이언트가 취득하지 않은 릴리스일 수 있다(§11, OI-DM-13). 그 자체로 모니터의 결함은 아니다. 감지 지연, 스캔 한 번의 비용, 릴리스 로그가 있을 때의 Timer Master 릴리스 지터는 P2 측정이다(OI-DM-06).

## 13. 추적성

SRS-013의 모든 요구사항은 적어도 한 행에 나온다. 수용 기준은 REQ-013 §5에 있으며, §12가 호스트 테스트를 수용 기준에 대응시킨다.

| 절 | SRS-013 ID |
|:--|:--|
| §2.1, §3.2 | SRS-013-FR-G-001, SRS-013-FR-N-005, SRS-013-FR-N-006, SRS-013-FR-N-007, SRS-013-FR-O-001, SRS-013-NFR-003 |
| §2.2, §2.4 | SRS-013-FR-N-008, SRS-013-FR-N-014, SRS-013-FR-G-005, SRS-013-FR-N-017, SRS-013-NFR-005 |
| §2.3, §3.6 | SRS-013-IF-001, SRS-013-IF-002, SRS-013-IF-003, SRS-013-FR-L-004, SRS-013-FR-N-018 |
| §3.3, §3.4, §3.5 | SRS-013-FR-L-003, SRS-013-FR-N-009, SRS-013-FR-N-010, SRS-013-FR-L-001, SRS-013-FR-L-002, SRS-013-FR-G-003, SRS-013-FR-G-004, SRS-013-FR-N-011, SRS-013-FR-N-012, SRS-013-NFR-004 |
| §4.1 | SRS-013-FR-N-001, SRS-013-FR-N-002, SRS-013-FR-N-004, SRS-013-FR-G-006, SRS-013-FR-G-009, SRS-013-NFR-001 |
| §4.2, §4.3, §4.4 | SRS-013-FR-G-002, SRS-013-FR-G-004, SRS-013-FR-G-008, SRS-013-FR-N-009, SRS-013-FR-N-010, SRS-013-FR-N-011, SRS-013-FR-N-012, SRS-013-FR-N-013, SRS-013-FR-N-014, SRS-013-FR-N-015, SRS-013-NFR-005 |
| §5 | SRS-013-FR-L-001, SRS-013-FR-L-003, SRS-013-FR-L-004, SRS-013-FR-L-005, SRS-013-FR-L-006, SRS-013-FR-L-007, SRS-013-IF-005 |
| §6 | SRS-013-FR-N-005, SRS-013-FR-N-008, SRS-013-FR-N-014, SRS-013-FR-N-015, SRS-013-NFR-003 |
| §7 | SRS-013-FR-N-001, SRS-013-FR-N-003, SRS-013-FR-N-004, SRS-013-FR-N-016, SRS-013-FR-N-017, SRS-013-FR-G-007, SRS-013-IF-004 |
| §8, §9, §10 | SRS-013-FR-B-001, SRS-013-FR-B-002, SRS-013-FR-L-007, SRS-013-NFR-001, SRS-013-NFR-002, SRS-013-NFR-003, SRS-013-NFR-004 |

## 14. 미결 항목

항목 OI-DM-01~OI-DM-14와 그 결정은 REQ-013 §11에 있다. 이 문서는 항목을 정의하지 않는다. 이 문서의 일부를 결정하는 항목을 여기에 나열한다.

- OI-DM-02: §2.3, §3.3~§3.6, §5. OI-DM-03: §2.1, §3.2, §6(로그와 소유자 표를 `TimerMaster`에 넘겨주는 방식 포함); §7에서는 011 Phase 0 모드의 모니터 스레드, `FaultMonitor::add_dmiss`, `DeadlineMonitor`의 생성자. OI-DM-04: §4.2의 초과 실행 계수. OI-DM-05: §8과 §5의 마커 행.
- OI-DM-06: §9의 모든 (candidate) 수치. `REL_LOG_DEPTH`와 `ring_depth`도 여기에 든다. OI-DM-09: §7의 계수 지우기. OI-DM-10: §10의 배치. OI-DM-11: §2.3의 신뢰 경계.
- OI-DM-12: §3.6과 §11의 데몬 재시작 한계. OI-DM-13: §6의 이슈 #60, 그리고 §11의 테이블 게시 전후의 릴리스. OI-DM-14: §2.1의 `t_dl` 값.

## 개정 이력 (Revision History)

| 버전 | 날짜 | 변경 내용 |
|:--|:--|:--|
| 0.1 | 2026-12-25 | 검토용 첫 초안 (이슈 #59). |
| 0.2 | 2026-12-28 | OI-DM-01~OI-DM-14에 대한 프로젝트 리더 결정을 기록했다(REQ-013 §11). |
| 0.3 | 2026-12-28 | 세부 사항을 PR #127의 구현에 맞췄다. |
| 0.4 | 2026-12-30 | TT 마감 값을 TIMPANI-O가 정하는 것으로 고쳤다(주기 시작 + D, PR #134). 구현 상태를 갱신했다. |
