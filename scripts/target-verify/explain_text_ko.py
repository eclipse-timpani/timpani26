# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Korean texts of the explain page; same keys and placeholders as
explain_text_en.py. Terms follow the Korean 008 design documents
(doc/design/kor/DDR-008, LLD-008, REQ-008): 예산, 잔여 예산, 주기, 절대 마감,
(보충) 윈도우, 스로틀, 보충, 승격, 예산 이월, 도달, 게시, 활성화, 커널 활성화,
실행 구간, 최소 도달 간격, 위반, 차감, 마감 실패, 늦은 완료, 감지 지연,
경계 조건, 연속 Job, 수용, 전제, 백업 보충, 폴트, 에피소드, wait 호출.
Identifiers stay in English. CPU time is never described with 공유.
"""

from typing import Dict

TEXT: Dict[str, str] = {
    # ------------------------------------------------------------ page
    "page_title": "설명 모드 (MODEL)",
    "banner": "MODEL - 측정값이 아니다",
    "h_what": "이 페이지가 보여 주는 것",
    "h_provenance": "출처",
    "h_limits": "모델의 한계",
    "h_reading": "그림 읽는 법",
    "more_statements": "규칙, 코드, 모델에 없는 것에 대한 더 많은 설명",
    "scenario_heading": "시나리오: {name}",
    # ------------------------------------------------------------ statements
    "st_model_title": "모델",
    "st_model": (
        "아래 내용은 모두 손으로 쓴 시나리오로 호스트에서 계산한 것이다. "
        "스케줄러는 실행되지 않았고, 시계를 읽지 않았으며, 타깃 장비도 쓰지 "
        "않았다."),
    "st_interval_title": "실행 구간과 Job",
    "st_interval": (
        "실행 구간은 잠든 워커의 커널 활성화에서 시작해 자발적 수면에서 "
        "끝나며, job_fsm.h의 예산 규칙은 실행 구간 위에서 동작한다(DDR-008 "
        "D-02). job_fsm.h는 식별자에서 이것을 \"job\"이라고 부른다. Job은 Event "
        "하나의 처리다(Event 하나 = Job 하나, D-18). 워커가 wait 호출에서 "
        "Event를 받아 갈 때 시작하고, 워커가 done을 보고할 때 끝난다. 실행 "
        "구간 하나가 여러 Job을 처리할 수 있고, Job 하나가 여러 번의 실행에 "
        "걸칠 수 있으며, BPF 스케줄러는 Job을 전혀 모른다."),
    "st_scope_title": "세 가지 분류: 직접 실행, 옮겨 적음, 구현되지 않음",
    "st_scope": (
        "(1) job_fsm.h에서 직접 실행한 규칙: 예산 그림의 규칙 이름, 잔여 "
        "예산, 윈도우, 스로틀, 승격, 대문자 플래그는 그 함수를 직접 호출해 "
        "받은 값이다. 백업 보충의 kick 결정은 job_fsm.h의 "
        "cbs_replenish_kick을 TT 입력의 순서에서 옮겨 적은 tt_active(bpf_*)로 "
        "직접 호출한 값이다. (2) 코드에 구현되어 있고 이 도구가 옮겨 적은 "
        "동작: bpf_* 플래그(timpani.bpf.c), node_* 플래그(timpani-n 사용자 "
        "공간), TT 레인, 그리고 Event/Job 계층(REQ-008 §2, DDR-008 D-05, "
        "D-18, D-20)이다. Event/Job 계층은 libtimpani_evt의 post, wait 호출, "
        "done, MIT 검사(sample-apps/src/timpani_evt_shm_proto.h)와, "
        "TIMPANI-N의 DeadlineMonitor 또는 done이 표시하는 마감 실패다. 그 "
        "플래그는 derived_mit_violation, derived_deadline_miss, "
        "derived_done_late다. (3) P2이며 구현되지 않은 것: "
        "derived_miss_throttled, derived_miss_not_started, "
        "derived_tt_slot_overrun, derived_tt_blocking_us. 접두사 derived_는 "
        "인터페이스로 유지하는 옛 이름이며, 코드가 있는지를 말하지 않는다. "
        "큐가 가득 찬 경우 같은 게시 거부, 폐기·취소·포기된 Job, wait 호출의 "
        "오류는 코드에 구현되어 있지만 모델에 없다. 어떤 예산 규칙도 "
        "Event/Job 계층, MIT, 마감을 읽지 않는다."),
    "st_deadline_title": "마감 실패",
    "st_deadline": (
        "Job이 대기 중이거나 처리 중인 채로 절대 마감(도달 + D)을 넘기면 마감 "
        "실패다. 비교는 엄격하다(now > t_dl). 스케줄러 상태(실행, 선점, "
        "스로틀, CPU 유휴)와 상관없다(REQ-008 §2.5, DDR-008 D-20). 코드에서는 "
        "TIMPANI-N의 DeadlineMonitor가 1 ms마다 Job을 스캔해 마감 실패를 "
        "표시한다(deadline_monitor.cpp). 마감 뒤의 done은 DeadlineMonitor가 "
        "아직 표시하지 않았을 때 직접 표시한다. 마감 실패는 한 번만 표시되고 "
        "지워지지 않는다. 이 도구는 정확히 그 마감 시각에 단계 하나를 "
        "넣으며(derived_deadline_miss), 감지 지연은 모델에 없다. 그 뒤의 "
        "done은 늦은 완료(derived_done_late)이고, 마감 시각과 정확히 같은 "
        "done은 마감을 지킨 것이다. derived_miss_throttled와 "
        "derived_miss_not_started는 D-10의 보고 플래그 THROTTLED와 "
        "NOT_STARTED를 나타낸다. 이 보고 플래그는 P2이며 구현되지 않았으므로 "
        "P1의 보고에는 플래그가 없다. TIMPANI-N은 태스크별로 마감 실패를 "
        "세고, 횟수가 max_dmiss를 넘으면 워크로드당 한 번 DMISS를 "
        "보고한다(D-27). CBS 태스크의 이 보고는 모델에 없다."),
    "st_budget_exceed_title": "BUDGET_EXCEED와 TIMPANI_SCX_ENQ_LAST",
    "st_budget_exceed": (
        "bpf_budget_exceed는 timpani.bpf.c가 BUDGET_EXCEED 폴트를 내는 자리를 "
        "표시한다. enqueue 시점에 스로틀 에피소드에 들어갈 때 에피소드당 한 "
        "번 낸다(DDR-008 D-10). 스로틀된 채 다시 큐에 들어갈 때는 내지 "
        "않는다. 예산을 다 쓴 실행 뒤의 스로틀(bpf_needs_enq_last)은 태스크가 "
        "CPU에 혼자 있으면 TIMPANI_SCX_ENQ_LAST=1로 빌드해야 일어난다. 기본 "
        "빌드(0)에서는 커널이 enqueue 없이 태스크를 계속 실행하므로, 태스크는 "
        "스로틀도 폴트도 없이 예산을 넘겨 실행한다. 깨울 때의 스로틀은 기본 "
        "빌드에서도 일어난다. TIMPANI_SCX_ENQ_LAST=1은 타깃에서 검증되지 "
        "않았다. 예산을 넘긴 혼자인 CBS 태스크는 깨어날 때마다 많아야 한 번 "
        "스로틀된다(이슈 #84, 미결). 따라서 여기서 규칙이 주는 스로틀이 "
        "타깃에서는 빠질 수 있다."),
    "st_mit_title": "Event 도달 시점의 MIT 검사",
    "st_mit": (
        "직전 도달 뒤 mit_us가 지나기 전에 도달한 Event는 MIT "
        "위반이다(derived_mit_violation, 엄격한 <). 이 검사는 스케줄러가 "
        "아니라 게시 경로에 있다(DDR-008 D-05). libtimpani_evt의 "
        "timpani_evt_post가 source의 슬롯에 위반을 "
        "센다(sample-apps/src/timpani_evt_shm_proto.h의 "
        "timpani_evt_shm_count_arrival). TIMPANI-N은 100 ms마다 그 횟수를 "
        "읽고, 한 주기 이상인 윈도우의 위반 수를 담아 MIT_VIOLATION을 "
        "보고한다(evt_fault_poller.cpp). 이 보고는 모델에 없다. 위반한 "
        "Event도 수락되어 Job을 받으며, 어떤 예산 규칙도 MIT에 의존하지 "
        "않는다."),
    "st_mit_us_title": "mit_us와 period_us",
    "st_mit_us": (
        "mit_us는 Event source의 MIT이며 서버 주기 period_us(T_s)가 아니다. "
        "설계는 T_s <= MIT를 전제로 하며, 시나리오가 mit_us를 주지 않으면 "
        "period_us 값을 쓴다. P1에서는 태스크 주기가 곧 MIT이므로(DDR-008 "
        "D-29), mit_us가 더 큰 계약은 규칙을 보여 줄 뿐 지금의 timpani-o에 "
        "선언할 수 없다."),
    "st_violation_title": "위반의 비용",
    "st_violation": (
        "집행은 윈도우 상태만 보므로 MIT 위반의 비용은 위반한 태스크가 "
        "지며, 그 비용은 윈도우에 따라 다르다. 활성화가 남은 예산을 그대로 "
        "쓸 수 있고(예산 이월, CARRYOVER), 남은 예산이 없으면 윈도우 끝 또는 "
        "그 뒤에 일어나는 승격까지 스로틀되었다가 다음 윈도우의 예산으로 "
        "실행된다. "
        "예산을 보충받거나 곧바로 실행될 수도 있다(DDR-008 D-04)."),
    "st_moved_title": "위반 뒤에 옮겨진 윈도우",
    "st_moved": (
        "위반 뒤에는 윈도우가 옮겨져 있다. 그 뒤의 Event는 MIT를 지켜도 "
        "그 활성화가 승격이 연 윈도우 안에 들어오면 예산 이월(CARRYOVER)을 "
        "받을 수 있다(DDR-008 D-04)."),
    "st_pa_title": "보장 P-a와 그 경계 조건",
    "st_pa": (
        "선언을 지키는 서버는 스로틀되지 않는다. 모든 도달이 MIT를 지키고 "
        "T_s <= MIT이며, D <= MIT이고, 활성화부터 실제 수면까지 차감된 "
        "실행 시간이 C 이하이고, Job이 블로킹하지 않고, 각 Job이 다음 도달 "
        "전에 끝나 워커가 잠들어 있으면, 규칙 1이 매 활성화에 온전한 예산을 "
        "준다(DDR-008 D-04, P-a). 경계 조건에서는 다음 도달 때 워커가 아직 "
        "잠들지 못해, 다음 Job이 커널 활성화 없이 윈도우에 남은 예산으로 "
        "시작하며 BUDGET_EXCEED가 날 수 있다(태스크 하나인 이 모델에서는 "
        "TIMPANI_SCX_ENQ_LAST=1일 때만). 그래서 설계는 D와 MIT 사이에 "
        "여유를 둘 것을 권고한다. arrival_during_job이 이 경계 조건을 "
        "보여 준다."),
    "st_admission_title": "수용의 전제",
    "st_admission": (
        "P1의 timpani-o는 파라미터가 유효하고(0 < runtime <= deadline <= "
        "period, 이때 period가 MIT다, DDR-008 D-29), CPU의 이용률이 상한 "
        "안이고(U_tt + U_cbs + 0.02 <= 0.80), CPU의 L2 태스크가 16개 이하이면 "
        "L2 태스크를 수용한다. 그렇지 않으면 워크로드를 거절하고 사유를 "
        "로그에 남긴다(schedinfo_service.cpp, global_scheduler.cpp). REQ-008 "
        "CBS-004와 DDR-008 D-09 (3)은 그 CPU의 모든 L2 태스크에 대한 마감 "
        "식을 더한다. C_i + B_tt(k, D_i) + L_del_max + 다른 L2 태스크들의 "
        "(C_j + delta_ovr) 합 <= D_i이다. 이 식은 P2이며 timpani-o에 구현되지 "
        "않았다(D-26). 이 식은 전제가 성립할 때만 충분 조건이며, 전제에는 "
        "MIT를 지키는 도달, 블로킹하지 않는 Job, 활성화당 C_i 이내의 차감 "
        "시간, 다음 도달 전에 잠드는 워커가 들어 있다. 이 페이지는 각 "
        "시나리오 계약의 period_us <= mit_us, deadline_us <= mit_us, "
        "budget_us <= deadline_us(REQ-008 MOD-004, D-09 (4). 예산은 C_s = C, "
        "REQ-008 §2.9)만 검사하고, 수용 판정의 나머지는 검사하지 않는다."),
    "st_late_promote_title": "승격이 늦을 수 있는 이유",
    "st_late_promote": (
        "승격은 윈도우 끝보다 늦을 수 있다. 백업 보충(Replenisher) 스레드는 "
        "윈도우 끝의 확인에서 CPU를 kick하고, 서버가 아직 스로틀되어 있으면 "
        "1 ms 뒤에 다시 kick한다(DDR-008 D-07). 지금의 코드"
        "(timpani-n/src/replenisher.h)는 1 ms 재시도를 "
        "REPLENISH_FAST_RETRIES(8)번만 하고, 그 뒤에는 주기마다 한 번 "
        "살핀다. 그 CPU에서 TT 태스크가 활성이면 kick하지 않는다. "
        "cbs_replenish_kick이 0을 반환하고, replenisher.cpp는 이것을 보류로 "
        "분류해(node_kick_held_back) 1 ms마다 다시 시도하며, 승격은 TT "
        "태스크가 잠든 뒤의 첫 디스패치에서 일어난다(tt_late_promote). 확인 "
        "시각과 승격 시각은 시나리오 입력이다. 모델은 각 확인과 승격이 "
        "무엇을 정하는지를 보여 줄 뿐, 언제 일어나는지는 말하지 않는다. "
        "윈도우가 끝난 뒤에야 스로틀된 경우 그 늦음은 승격 지연이 아니다."),
    "st_time_title": "시간과 예산 선",
    "st_time": (
        "시간은 임의의 원점에서 센 모델 마이크로초이며 CLOCK_MONOTONIC이 "
        "아니다. remaining_us는 run_end(stopping의 cbs_charge)에서만 바뀌므로 "
        "그림은 예산을 run_end에서 한 번에 줄인다. CPU 시간은 실행하는 "
        "동안 쓰이지만, 선은 그것을 보여 주지 않는다."),
    "st_throttled_flag_title": "THROTTLED 플래그",
    "st_throttled_flag": (
        "THROTTLED 플래그는 다음 실행 구간이 시작될 때까지 Job이 바뀌어도 "
        "켜져 있다. throttled 열은 그 단계에서 태스크가 스로틀 상태인지를 "
        "보여 준다."),
    # ------------------------------------------------------------ scenarios
    "scn_normal": (
        "Event 둘이 주기마다 하나씩 도달한다. 각 Event가 잠든 워커를 윈도우 "
        "끝이나 그 뒤에 깨우므로 활성화마다 예산이 보충된다. Job 2의 처리는 "
        "한 번 선점되었다가 재개된다. 두 Job 모두 마감보다 훨씬 일찍 "
        "done이 된다."),
    "scn_overrun_throttle": (
        "Job 1에는 3000 us의 CPU 시간이 필요하지만 예산은 2000 us다. 이 "
        "태스크는 2000 us에 스로틀된다. CPU에 혼자 있으면 "
        "TIMPANI_SCX_ENQ_LAST=1일 때만 이 스로틀에 이르며, 기본 빌드에서는 "
        "예산을 넘겨 계속 실행되어 이 그림의 나머지는 일어나지 않는다. "
        "스로틀된 채 5000 us에 마감 실패가 되고, 윈도우 끝 20000 us에 "
        "승격되어 21000 us에 늦게 done이 된다."),
    "scn_late_promote": (
        "overrun_throttle과 같고(2000 us부터 TIMPANI_SCX_ENQ_LAST=1 전제), "
        "MIT 위반인 Event 2가 4000 us에 도달해 스로틀된 Job 1 뒤의 큐에서 "
        "기다린다. Job 1은 5000 us에(THROTTLED), Job 2는 9000 us에"
        "(THROTTLED, NOT_STARTED) 마감 실패가 된다. 19000 us의 승격 스캔은 "
        "윈도우 끝 전이라 아무것도 하지 않고, 20300 us의 승격은 300 us "
        "늦다. Job 2의 처리는 활성화 없이 Job 1의 done에서 시작하고, 두 Job "
        "모두 늦게 done이 되며, 수면 직전에 예산을 정확히 다 써서 스로틀은 "
        "시작되지 않는다."),
    "scn_early_arrival_carryover": (
        "Event 2가 20000 us까지인 윈도우 안의 8000 us에 도달한다(MIT 위반). "
        "활성화는 남은 500 us를 그대로 쓰고(예산 이월, CARRYOVER) Job 2는 "
        "그 예산으로 끝난다. 20000 us의 Event 3도 MIT 위반이지만(Event 2 뒤 "
        "12000 us) 그 활성화는 윈도우 끝에 일어나 예산을 보충한다. 어떤 "
        "예산 규칙도 MIT를 보지 않는다."),
    "scn_mit_violation": (
        "DDR-008 D-04 예시의 첫 부분이다(T_s = MIT = 18000 us, C = 2000 us, "
        "D = 5000 us는 고른 값). Event 2가 15000 us에 3000 us 일찍 "
        "도달한다. 활성화는 빈 예산을 그대로 두고(CARRYOVER) 태스크는 깨울 "
        "때 스로틀되며, 이것은 기본 빌드에서도 일어난다. 윈도우 끝 "
        "18000 us에 승격되고 Job 2는 20000 us, 정확히 마감 시각에 done이 "
        "된다. 마감 실패는 없다."),
    "scn_mit_conforming_carryover": (
        "D-04 예시 전체다. 18000 us의 승격 뒤 윈도우는 36000 us까지이므로, "
        "MIT를 지킨(Event 2 뒤 18000 us) 33000 us의 Event 3도 예산 없이 "
        "예산 이월(CARRYOVER)을 받고 36000 us까지 스로틀된다. Job 3은 "
        "38000 us, 정확히 마감 시각에 done이 된다. 마감 실패는 없다."),
    "scn_activation_tolerance": (
        "Event 여섯 개가 20000 us 간격으로 도달한다(MIT를 지킨다). 윈도우 "
        "끝보다 40 us 앞선 활성화는 예산을 보충하고(CBS_ACT_TOL_US 이내), "
        "51 us 앞선 활성화는 남은 예산을 그대로 쓰며(CARRYOVER), 정확히 "
        "50 us 앞선 활성화는 보충한다. 허용 오차는 경계를 포함한다."),
    "scn_arrival_during_job": (
        "D = MIT = 20000 us이며, 두 스로틀 모두 run_end 뒤에 일어나므로 "
        "태스크가 혼자이면 TIMPANI_SCX_ENQ_LAST=1이 필요하다. 1부: Job 1은 "
        "18500 us에 처음 실행되고 아직 실행 중인 20000 us에 Event 2가 "
        "도달하므로, Job 1은 20000 us에 마감 실패가 되고 20300 us에 늦게 "
        "done이 된다. Job 2의 처리는 그 done에서 활성화 없이 남은 200 us로 "
        "시작해 20500 us에 스로틀되고(BUDGET_EXCEED) 마감을 지킨다. 2부, "
        "DDR-008 D-04의 P-a 경계 조건: Job 3은 마감 시각 80000 us에 정확히 "
        "done이 되고, 그 순간 워커가 잠들기 전에 Event 4가 도달하며, Job 4의 "
        "처리는 게시에서 남은 300 us로 시작해 스로틀되고(BUDGET_EXCEED) "
        "마감을 지킨다. 마감 실패는 없다."),
    # ------------------------------------------------------------ limits
    "limit_1": (
        "CPU 하나에 CBS 태스크 하나가 있고, 같은 CPU에 TT 태스크 하나가 "
        "있을 수 있다. 다른 태스크도 다른 CPU도 없다. 늦은 첫 실행처럼 입력 "
        "사이에 둔 시간은 모델에 없는 부하를 대신한다."),
    "limit_2": (
        "커널 지연이 없다. 시나리오가 사이에 시간을 두지 않으면 깨움, "
        "enqueue, 디스패치, 문맥 전환에 시간이 걸리지 않는다."),
    "limit_3": (
        "승격 시각은 입력이다. 백업 보충 스레드의 kick과 승격 스캔을 "
        "실행하는 디스패치는 모델에 없다."),
    "limit_4": (
        "슬라이스 길이는 모델에 없다. 시나리오가 각 실행을 직접 끝내며, "
        "예산보다 긴 실행도 전부 차감된다. slice_us는 running이 정할 "
        "슬라이스를 보여 줄 뿐 아무것도 그것을 검사하지 않는다."),
    "limit_5": (
        "budget_used_us, queue_key_ns, DSQ 소속은 보이지 않는다. 모델에서는 "
        "run_end 뒤의 모든 실행에 enqueue가 필요하다."),
    "limit_6": (
        "cbs_enqueue_needs_resched와 promote_stats_add는 호출하지 않는다. "
        "cbs_replenish_kick은 replenish_check에서만 호출하며, 그 kick은 "
        "적용하지 않고 CPU는 이 스케줄러의 격리 CPU라고 가정한다. 폴트 "
        "이벤트 스트림은 없다. bpf_budget_exceed와 bpf_tt_dmiss는 "
        "timpani.bpf.c가 폴트를 내는 자리만 표시한다."),
    "limit_7": (
        "Event/Job 계층에서는 수락된 게시, 완료된 Job의 done, 마감 실패만 "
        "모델에 있다. 거부된 게시(source의 Job 8개가 끝나지 않았을 때의 "
        "E_FULL, E_INACTIVE, E_INVAL), REVOKED, DISCARDED, CANCELLED, "
        "ABANDONED, wait 호출의 오류, mit_viol 카운터, MIT_VIOLATION 보고, "
        "CBS 태스크의 DMISS 보고는 코드에 구현되어 있지만 모델에 없다. Job "
        "안의 블로킹도 모델에 없다. MIT_RELATED와 DETECTED_LATE는 P2이며 "
        "구현되지 않았다. 여기서 워커를 깨우는 것은 게시뿐이다. 코드에서는 "
        "wait 호출도 다시 확인하려고 100 ms마다 깨며(EVT_WAIT_RECHECK_NS), "
        "이때 Job 없는 실행 구간이 시작된다."),
    "limit_8": (
        "마감 실패는 마감 시각에 정확히 놓인다. DeadlineMonitor의 감지 지연(1 "
        "ms마다 한 번 스캔)은 모델에 없다."),
    "limit_9": (
        "모델 시간은 마이크로초 정수이므로 cbs_charge의 마이크로초 미만 "
        "이월은 언제나 0이다."),
    "limit_10": (
        "함께 제공된 시나리오의 계약 값은 예시 값이며 배포된 구성이 아니다. "
        "TT 시나리오의 계약은 모두 timpani-o의 이용률 검사와, L_del_max = 100 "
        "us이고 다른 L2 태스크가 없을 때의 설계의 FIFO 수용 판정 식(P2)을 "
        "통과한다(손으로 계산했으며, 이 도구는 둘 다 검사하지 않는다). "
        "tt_late_promote와 tt_rule4_window_passes의 CBS 계약은 deadline_us가 "
        "period_us보다 크다. P1의 timpani-o는 주기를 MIT로 쓰므로 이 계약을 "
        "거절한다."),
    "limit_11": (
        "bpf_needs_enq_last가 붙은 단계는 TIMPANI_SCX_ENQ_LAST=1로 빌드한 "
        "경우(또는 CPU에 runnable 태스크가 하나 더 있는 경우)를 보여 준다. "
        "그 순간의 기본 빌드 경로, 즉 스로틀도 BUDGET_EXCEED도 없는 예산 "
        "초과 실행은 그려지지 않으므로, overrun_throttle, late_promote, "
        "arrival_during_job의 그 뒤 승격 시각과 done 시각은 "
        "TIMPANI_SCX_ENQ_LAST=1을 전제로 한다."),
    "limit_12": (
        "시나리오마다 Event source는 하나다. MIT 검사는 각 게시를 바로 앞의 "
        "게시와 비교한다. 코드는 source마다 직전 도달을 따로 "
        "두며(/timpani_evt 슬롯의 last_arr_ns), 여러 source는 모델에 없다."),
    # ------------------------------------------------------------ provenance
    "prov_header_blob": "header_blob ({path}의 git blob SHA-1)",
    "prov_record_header": "레코드 헤더",
    "dirty_true": "true (job_fsm.h가 커밋과 다르다)",
    "not_recorded": "기록 없음",
    # ------------------------------------------------------------ tables
    "contract_task": "task (태스크)",
    "contract_class": "class (분류)",
    "contract_budget_us": "budget_us (예산)",
    "contract_period_us": "period_us (주기)",
    "contract_deadline_us": "deadline_us (상대 마감)",
    "contract_mit_us": "mit_us (최소 도달 간격)",
    "contract_origin": "origin (값을 정한 곳)",
    "col_t": "시각 (us)",
    "col_input": "input (입력)",
    "col_origin": "origin (단계를 만든 곳)",
    "col_rule": "rule (규칙)",
    "col_interval": "실행 구간",
    "col_job": "처리 중인 Job",
    "col_queued": "대기 중인 Job 수",
    "col_throttled": "throttled (스로틀)",
    "col_remaining": "잔여 예산 (us)",
    "col_window_end": "윈도우 끝 (us)",
    "col_step_job": "이 단계의 Job",
    "col_deadline": "그 Job의 절대 마감 (us)",
    "col_job_late": "Job 늦음 (us)",
    "col_flags": "flags (플래그)",
    "col_caption": "일어난 일",
    # ------------------------------------------------------------ legend
    "legend_budget": "잔여 예산 (각 단계 뒤의 상태)",
    "legend_throttled": "스로틀",
    "legend_running": "실행 중",
    "legend_window": "CBS 윈도우 경계",
    "legend_jobq": "대기 중인 Job (Event 도달, 시작 전)",
    "legend_jobrun": "처리 중인 Job (시작함, done 전)",
    "legend_jobdl": "Job의 절대 마감",
    "legend_miss": "마감 시각의 derived_deadline_miss",
    "legend_late": "늦은 완료 (마감 뒤의 done)",
    "legend_post": "Event 도달 (post)",
    "legend_mit": ("derived_mit_violation: 직전 도달 뒤 MIT가 지나기 전에 "
                   "온 Event 도달"),
    "legend_activate": "커널 활성화 (실행 구간 시작)",
    "legend_promote": "승격 (보충)",
    "legend_norefill": "승격 스캔, 보충 없음",
    "legend_exceed": "BUDGET_EXCEED 발생 (스로틀 에피소드 시작)",
    # ------------------------------------------------------------ picture
    "axis_title": "시간 (ms, 모델)",
    "tip_throttled": "스로틀 {start}-{end} us",
    "tip_running": "실행 {start}-{end} us",
    "tip_window": "윈도우 경계 {t} us",
    "tip_budget": "잔여 예산",
    "tip_marker": "{label} (시각 {t} us)",
    "jobs_title": "Job",
    "job_label": "Job {job}",
    "job_late_label": "{late} us 늦음",
    "tip_job_queued": "Job {job} 대기 {start}-{end} us",
    "tip_job_running": "Job {job} 처리 중 {start}-{end} us",
    "tip_job_deadline": "Job {job}: 절대 마감 {t} us",
    "tip_job_miss": "Job {job} 마감 실패 (마감 {t} us)",
    "tip_job_late": "Job {job}: 마감보다 {late} us 늦게 done",
    "mk_post": "Event {job}",
    "mk_activate_refill": "활성화, 보충",
    "mk_activate_carryover": "활성화, CARRYOVER",
    "mk_promote": "승격",
    "mk_promote_late": "승격, {late} us 늦음",
    "mk_promote_window_ended": "승격 (윈도우는 {late} us 전에 끝남)",
    "mk_no_refill": "승격, 보충 없음",
    "mk_budget_exceed": "BUDGET_EXCEED",
    "mk_budget_exceed_enq": "BUDGET_EXCEED (ENQ_LAST=1)",
    "mk_mit": "Event {event}: Event {prev} 뒤 {gap} us{mit}",
    "mk_mit_limit": " < MIT {mit} us",
    "mk_mit_none": ", MIT 기록 없음",
    # ------------------------------------------------------------ captions
    "cap_post": (
        "Event {job}의 도달이 수락되었다. Job {job}의 절대 마감은 "
        "{deadline} us(도달 + D)이며, 이 Job은 큐에 들어갔다(QUEUED)."),
    "cap_post_started": (
        "워커가 마지막 done 뒤에도 아직 CPU에 있으므로, wait 호출이 곧바로 "
        "이 Event를 받아 간다. Job {job}의 처리는 커널 활성화 없이 시작되며 "
        "현재 윈도우(윈도우 끝 {window_end} us)에 남은 예산으로 실행된다. "
        "이것이 DDR-008 D-04의 경계 조건이다."),
    "cap_post_behind": (
        "Job {current}의 처리가 진행 중이므로 Job {job}의 처리는 큐에서 "
        "기다린다(REQ-008 R2). 큐에 있는 Job 수: {queued}."),
    "cap_post_wakes": (
        "워커는 wait 호출에서 잠들어 있다. 이 게시가 워커를 깨우고, 커널 "
        "활성화가 뒤따른다."),
    "cap_post_waits": (
        "워커가 CPU에 없다. 워커가 다시 실행되면 wait 호출이 Job {job}의 "
        "Event를 받아 간다."),
    "cap_mit_violation": (
        "이 Event와 직전 도달의 간격({interval})이 MIT({mit})보다 짧으므로 "
        "MIT 위반이다(derived_mit_violation, timpani_evt_post의 검사를 옮겨 "
        "적은 것, DDR-008 D-05). 그래도 Event는 수락되어 Job을 받는다. 어떤 "
        "예산 규칙도 MIT를 보지 않는다."),
    "cap_us": "{value} us",
    "cap_refill": (
        "커널 활성화가 {seq}번 실행 구간을 시작했다. 활성화가 {when} "
        "일어났으므로 예산을 {remaining} us로 보충했고, 새 윈도우는 "
        "{window_end} us까지다."),
    "cap_when_first": "아직 윈도우가 없을 때",
    "cap_when_after": "직전 윈도우의 끝({prev} us)이나 그 뒤에",
    "cap_when_tol": (
        "열린 윈도우의 끝({prev} us)보다 {gap} us 앞서, 즉 CBS_ACT_TOL_US "
        "이내에"),
    "cap_carryover_head": (
        "커널 활성화가 {seq}번 실행 구간을, 열린 윈도우의 끝({prev} us)보다 "
        "{gap} us 앞서, 즉 CBS_ACT_TOL_US보다 더 일찍 시작했으므로 예산을 "
        "보충하지 않았다(예산 이월, CARRYOVER)"),
    "cap_carryover_empty": (
        "{head}. 남은 예산이 없으므로 enqueue 시점에 스로틀되어 윈도우 끝"
        "({window_end} us) 또는 그 뒤에 일어나는 승격까지 스로틀된다."),
    "cap_carryover_left": (
        "{head}. 태스크는 남은 {remaining} us로 실행된다."),
    "cap_mit_kept": (
        "워커를 깨운 Event와 직전 도달의 간격({interval} us)은 MIT({mit} us)"
        "보다 짧지 않다. 그래도 활성화가 {window_end} us까지인 열린 윈도우 "
        "안에 들어왔으므로 예산 이월을 받았다."),
    "cap_ready": "태스크가 예산이 남은 채로 큐에 들어갔으므로 실행할 준비가 "
                 "되었다.",
    "cap_throttle_enter": (
        "태스크가 남은 예산 없이 큐에 들어갔으므로 스로틀되었다. 윈도우 "
        "끝({window_end} us) 또는 그 뒤에 처음 도는 승격 스캔이 예산을 보충할 "
        "수 있다."),
    "cap_budget_exceed": (
        "여기서 스로틀 에피소드가 시작되며, timpani.bpf.c는 이 자리에서 "
        "BUDGET_EXCEED 폴트를 에피소드당 한 번 낸다(bpf_budget_exceed, 이 "
        "도구가 옮겨 적은 것)."),
    "cap_enq_last_run_end": (
        "CPU에 혼자 있으면 이 스로틀에는 TIMPANI_SCX_ENQ_LAST=1이 "
        "필요하다(타깃에서 검증되지 않았다). 위의 \"BUDGET_EXCEED와 "
        "TIMPANI_SCX_ENQ_LAST\"를 보라."),
    "cap_enq_last_wakeup": (
        "이 스로틀은 활성화가 예산을 남기지 않아 깨울 때 일어난다. 기본 "
        "빌드에서도 일어난다."),
    "cap_throttle_stay": (
        "태스크가 스로틀된 상태에서 다시 큐에 들어갔으므로 계속 스로틀된다. "
        "같은 에피소드이므로 BUDGET_EXCEED를 새로 내지 않는다."),
    "cap_first_run": "{seq}번 실행 구간이 처음으로 실행을 시작했다.",
    "cap_first_run_wait": (
        "활성화 뒤 {gap} us를 기다렸다. 모델에서 이 기다림은 모델에 없는 "
        "부하(다른 태스크)를 대신한다."),
    "cap_job_start": (
        "워커가 wait 호출에서 Event를 받아 돌아왔다. Job {job}의 처리가 "
        "여기서 시작한다."),
    "cap_resume_run": "태스크가 {seq}번 실행 구간에서 실행을 재개했다.",
    "cap_job_running": "Job {job}의 처리는 아직 진행 중이다.",
    "cap_charge": (
        "실행이 끝나 {charged} us를 차감했고, 잔여 예산은 {remaining} us다."),
    "cap_no_refill": (
        "승격 스캔이 윈도우 끝({window_end} us) 전에 스로틀된 태스크를 "
        "살폈으므로 아무것도 바뀌지 않았다."),
    "cap_late": "이전 윈도우 끝보다 {late} us 늦게",
    "cap_on_time": "이전 윈도우 끝 시각에",
    "cap_promote": (
        "승격 스캔이 윈도우가 끝난 것을 확인했다. {lateness} 예산을 "
        "{remaining} us로 보충하고 스로틀을 해제했다. 새 윈도우는 "
        "{window_end} us까지다."),
    "cap_promote_after_end": (
        "태스크가 {throttled} us에 스로틀될 때 윈도우는 이미 끝나 있었으므로, "
        "이 {late} us는 승격 지연이 아니다. 승격 시각은 입력이다. 타깃에서는 "
        "유휴 CPU가 백업 보충 스레드의 kick을 기다리며(DDR-008 D-07), 이것은 "
        "모델에 없다."),
    "cap_sleep": (
        "대기 중인 Job이 없어 워커가 wait 호출에서 잠들었다. {seq}번 실행 "
        "구간이 끝났다(수면)."),
    "cap_sleep_exact": (
        "예산을 정확히 다 쓰고 잠들었으므로 스로틀 에피소드는 시작되지 "
        "않는다(DDR-008 D-04 규칙 2)."),
    "cap_done": "워커가 {t} us에 Job {job}의 done을 보고했다.",
    "cap_done_early": "절대 마감 {deadline} us보다 이르므로 마감을 지켰다.",
    "cap_done_exact": (
        "절대 마감 {deadline} us와 정확히 같다. now > t_dl만 마감 실패이므로 "
        "마감을 지켰다."),
    "cap_done_late": (
        "절대 마감 {deadline} us보다 {late} us 늦었으므로 늦은 완료다"
        "(derived_done_late). 마감 실패는 마감 시각에 이미 표시되었으며 다시 "
        "세지 않는다(DDR-008 D-20 규칙 5)."),
    "cap_done_next": (
        "Job {next}의 Event가 대기 중이었으므로 워커는 곧바로 그 Job을 "
        "처리한다(REQ-008 R3, 연속 Job). 활성화도 새 예산도 없으며, "
        "Job {next}의 처리는 현재 윈도우(윈도우 끝 {window_end} us)에 남은 "
        "예산으로 실행되고 다음 run_end에서 차감된다."),
    "cap_left": (
        "모델에서 남은 예산은 {left} us다. {remaining} us에서 {run_start} us "
        "이후 실행한 {used} us를 뺀 값이며, 다음 run_end에서 차감된다."),
    "cap_window_over": (
        "그 윈도우는 이미 끝났지만, 활성 상태이고 스로틀되지 않은 서버는 "
        "윈도우가 끝나도 새 예산을 받지 않는다(DDR-008 D-04 규칙 4)."),
    "cap_done_last": "대기 중인 Job이 없다. 워커는 wait 호출로 돌아간다.",
    "cap_deadline": (
        "시나리오 입력이 아니라 이 도구가 만든 단계다. 절대 마감 "
        "{deadline} us에 Job {job}의 상태가 아직 {state}이므로, 이때부터 "
        "마감 실패다(now > t_dl; REQ-008 §2.5, DDR-008 D-20). 마감 실패는 한 번만 "
        "표시되고 지워지지 않는다."),
    "cap_state_queued": "대기(시작 전)",
    "cap_state_running": "처리 중",
    "cap_deadline_throttled": (
        "이 순간 서버가 스로틀되어 있다(derived_miss_throttled). 보고의 "
        "THROTTLED 플래그는 P2이며 구현되지 않았다(DDR-008 D-10, D-26)."),
    "cap_deadline_not_started": (
        "Job이 시작되지 않았다(derived_miss_not_started). 보고의 NOT_STARTED "
        "플래그는 P2이며 구현되지 않았다(D-10, D-26)."),
    "cap_deadline_monitor": (
        "코드에서는 TIMPANI-N의 DeadlineMonitor가 다음 스캔에서 이 마감 "
        "실패를 표시한다(1 ms마다 한 번 스캔, deadline_monitor.cpp). 워커의 "
        "done이 먼저 오면 done이 표시한다. 이 감지 지연은 모델에 없다."),
    "cap_unknown": "규칙 {rule}에 대한 설명이 이 뷰어에 없다.",
}
