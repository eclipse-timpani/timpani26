# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Korean texts of the TT parts of the explain page; same keys and
placeholders as explain_text_tt_en.py. Terms follow the Korean design
documents (doc/design/kor): TT 태스크, TT 슬롯, 슬롯 시작, 슬롯 끝, TT
활성화 (release; never 릴리스), 선점, TT 점유, TT 초과 실행, 수용 판정의
블로킹 항 (B_tt), 격리 CPU, 마감 실패, 누적 마감 실패 횟수, 허용 임계치
(max_dmiss), 백업 보충, 승격, 디스패치, hyperperiod (kept in English).
Identifiers stay in English. CPU time is never described with 공유.
"""

from typing import Dict

TEXT: Dict[str, str] = {
    # ------------------------------------------------------------ statements
    "st_tt_what_title": "TT 태스크 (time-triggered, L1)",
    "st_tt_what": (
        "TT(time-triggered, L1) 태스크는 timpani-o가 만든 hyperperiod "
        "테이블에 따라 timpani-n의 Timer Master가 정해진 슬롯 시작마다 "
        "활성화한다. TT 태스크는 그 CPU에서 CBS(L2) 태스크보다 우선하며, "
        "CBS 태스크는 TT가 남긴 시간에 실행된다. 이름이 tt_로 시작하는 "
        "시나리오에는 TT 태스크가 하나 있고, 처음 여덟 시나리오에는 없다."),
    "st_tt_model_title": "TT: 모델에 있는 것",
    "st_tt_model": (
        "CBS 태스크의 CPU에 TT 태스크 하나가 있고, 테이블에 따라 주기마다 한 "
        "번 활성화된다(TT 활성화, 주기마다 슬롯 하나). TT 활성화 시각과 실행 "
        "시각은 시나리오 입력이며, TT 태스크는 wait 호출에서만 블로킹한다. "
        "직접 호출하는 코드는 job_fsm.h의 cbs_replenish_kick이며, TT 입력의 "
        "순서에서 옮겨 적은 tt_active(bpf_*)로 호출한다. 옮겨 적은 코드는 "
        "bpf_* 플래그(tt_active, 선점, 디스패치 대기(TT 우선), 슬라이스 제한, "
        "TT 마감 실패)와 timpani-n 사용자 공간의 node_* 플래그(보류된 kick, "
        "FaultMonitor 보고)다. P2이며 구현되지 않은 것은 "
        "derived_tt_slot_overrun(슬롯 끝)과 derived_tt_blocking_us(B_tt)다. "
        "다른 CPU, 여러 TT 태스크와 노드 전체 hyperperiod 테이블에 있는 다른 "
        "태스크의 슬롯, Timer Master 지터와 그것이 CBS 슬라이스에 주는 영향, "
        "실행 도중 블로킹하는 TT 태스크, TT 활성화가 아닌 TT 깨움, 격리 CPU가 "
        "아닌 TT CPU, 더 높은 스케줄링 클래스, Phase 0 인계(handover)는 "
        "모델에 없다."),
    "st_tt_timing_title": "TT 시각은 어디에서 오는가",
    "st_tt_timing": (
        "타깃에서는 timpani-o가 hyperperiod 테이블을 만든다(TT 태스크 "
        "하나면 오프셋 kP마다 슬롯 하나이며, 테이블은 모든 CPU의 TT 주기의 "
        "최소공배수인 더 긴 노드 전체 hyperperiod에 걸칠 수 있다, DDR-011). "
        "timpani-n의 Timer Master는 테이블의 공통 기준 시각(epoch)에서 "
        "CLOCK_REALTIME으로 각 슬롯 시작에 태스크를 TT 활성화한다. "
        "timpani-n에는 노드 사이의 시간 동기화 코드가 없으며, 설계는 PTP로 "
        "동기화된 CLOCK_REALTIME과 공통 epoch_ns에 의존한다(DDR-003 §6, "
        "DDR-001). 모델에는 시간 축이 하나뿐이다. TT 활성화 "
        "시각과 실행 시각은 입력이고 정확히 슬롯 시작에 놓이며, 코드의 세 "
        "시계(REALTIME, TAI, MONOTONIC)와 TT 활성화 지터는 모델에 없다."),
    "st_tt_priority_title": "TT 우선순위",
    "st_tt_priority": (
        "TT 활성화는 실행 중인 CBS 태스크를 곧바로 선점한다(bpf_tt_preempt, "
        "timpani.bpf.c enqueue의 SCX_ENQ_PREEMPT와 SCX_KICK_PREEMPT). TT "
        "태스크가 runnable인 동안 디스패치는 CBS 태스크를 실행하지도 "
        "승격하지도 않는다(bpf_tt_holds_dispatch). CBS 슬라이스는 다음 TT "
        "시작에서 잘린다(slice_us, REQ-008 CBS-002). 다음 두 가지는 "
        "kernel/sched/ext.c를 읽은 해석이며 타깃에서 확인되지 않았다. CPU에 "
        "혼자인 CBS 태스크는 슬라이스가 끝나도 기본 빌드에서 계속 실행되므로 "
        "그 자리에서 태스크를 멈추는 것은 선점이라는 점, 그리고 그 run_end와 "
        "enqueue가 같은 시각에 TT enqueue 뒤에 온다는 점이다. 설계는 L2가 "
        "있어도 L1 TT 활성화 지터가 통계적으로 달라지지 않기를 "
        "요구하고(REQ-008 TIM-007), CBS 태스크에게 수용 판정의 블로킹 항 "
        "B_tt를 약속한다(DDR-008 D-09 (3)). B_tt는 P2이며 timpani-o에 "
        "구현되지 않았다."),
    "st_tt_admission_title": "TT 블로킹의 수용 판정 항",
    "st_tt_admission": (
        "설계는 그 CPU의 모든 L2 태스크의 FIFO 수용 판정에 TT 블로킹 B_tt(k, "
        "D_i)를 더한다. C_i + B_tt(k, D_i) + L_del_max + 다른 L2 태스크들의 "
        "(C_j + delta_ovr) 합 <= D_i(DDR-008 D-09 (3), REQ-008 CBS-004)이며, "
        "B_tt(k, L)은 길이 L인 임의 윈도우 안의 TT 점유 시간의 최댓값이다. 이 "
        "식은 P2다. timpani-o에는 이 항이 없고, TT 몫에 대해서는 CPU별로 U_tt "
        "+ U_cbs + 0.02 <= 0.80만 검사한다. 주기 P마다 길이 W인 슬롯 하나가 "
        "있으면 B_tt(L) = floor(L / P) * W + min(W, L mod P)이다. TT "
        "시나리오마다 L = CBS의 deadline_us일 때의 값을 "
        "derived_tt_blocking_us로 보여 준다(P2, 구현되지 않음). 이 도구는 "
        "식을 검사하지 않는다."),
    "st_tt_dmiss_title": "TT 마감 실패와 보고",
    "st_tt_dmiss": (
        "TT 마감은 TT 활성화 시각(슬롯 시작)에 deadline_us를 더한 값이며, TT "
        "태스크가 wait 호출로 돌아올 때만 판정한다(bpf_tt_dmiss, "
        "timpani.bpf.c의 tt_job_complete). FaultMonitor는 모든 마감 실패를 "
        "세고, 누적 마감 실패 횟수가 허용 임계치(max_dmiss)를 넘으면 "
        "워크로드당 한 번 보고한다(node_tt_dmiss_reported, "
        "fault_monitor.cpp). 그렇지 않으면 로그만 남기며, max_dmiss 0은 "
        "임계치가 설정되지 않았다는 뜻이다. 보고 게이트(DmissReportGate, "
        "DDR-008 D-27)는 같은 워크로드의 이벤트 구동 태스크에도 함께 "
        "적용된다. 모델에는 TT 태스크가 하나뿐이고 CBS 태스크의 DMISS 보고가 "
        "없으므로, 여기서 게이트가 보는 것은 TT 태스크뿐이다. 마감 실패 "
        "뒤에도 스케줄러에서는 아무것도 바뀌지 않는다. 설계 스케치(DDR-007 "
        "§4.4)는 대신 마지막 실행 시작을 기준으로 stopping에서 판정한다. 이 "
        "페이지는 코드를 보여 준다."),
    "st_tt_slot_title": "TT 슬롯 끝은 강제되지 않는다",
    "st_tt_slot": (
        "슬롯 끝을 실행 중인 TT 태스크와 비교하는 코드는 없다(Phase 0 테이블 "
        "인계(handover)만 테이블을 바꿀 시각을 찾으려고 슬롯 끝을 읽는다). "
        "슬롯 끝을 넘는 TT 실행(derived_tt_slot_overrun)은 CBS 태스크를 "
        "늦추고 그 Job을 마감 실패로 만들 수 있다. 설계는 슬롯 끝 강제와 별도 "
        "기록을 요구하며(DDR-007 §4.3.1, P2), 이것은 설계에 계획되어 있고 "
        "구현되지 않았다. 설계는 CBS의 마감 실패를 사실로 남기되 CBS 태스크의 "
        "결함으로 단정하지 않는다(DDR-008 D-23, P2). 수용 판정 식은 TT가 "
        "선언한 범위 안에 머문다는 가정에 기댄다(D-09 가정 1)."),
    "st_tt_design_title": "TT: 코드와 설계",
    "st_tt_design": (
        "코드와 설계가 다르면 이 페이지는 코드를 보여 준다. TT 활성: 코드와 "
        "D-07에서는 runnable TT 태스크이고, DDR-007 §2.1(Step C)과 REQ-008 "
        "CBS-002(TT Gap 구간)에서는 슬롯 구간이다. 슬롯 구간을 따르면 TT "
        "태스크가 아직 실행 중이어도 슬롯 끝에서 CBS 태스크가 실행될 수 있다. "
        "TT 마감: 코드는 TT 활성화 목표 시각 + deadline_us를 완료 신호에서 "
        "판정하고, DDR-007 §4.4 스케치는 마지막 실행 시작을 기준으로 "
        "stopping에서 판정한다. 슬롯 끝: 코드는 테이블에 쓰지만 강제하지 "
        "않으며, 강제는 계획되어 있다(DDR-007 §4.3.1, P2). kick 플래그: "
        "코드와 D-07에서는 0, DDR-007 §4.3에서는 SCX_KICK_IDLE이다. TT 마감 "
        "실패 보고: 임계치는 DDR-012 §4.3과 같고 DDR-008 D-27처럼 워크로드당 "
        "한 번이지만, 코드에는 타이밍 준비 관문(timing_ready_callback_, "
        "DDR-012 §4.2)이 없다. B_tt: P2이며 timpani-o에 없다. CBS 큐: "
        "코드(l2_queue.h)와 설계(D-06) 모두 격리 CPU마다 준비 큐 하나와 "
        "스로틀 큐 하나를 둔다."),
    # ------------------------------------------------------------ scenarios
    "scn_tt_alone": (
        "TT 태스크 혼자 실행된다(max_dmiss 1, CBS 서버는 Event를 받지 "
        "않는다). TT 활성화는 다섯 번이다. 실행 1은 슬롯 안에서 끝난다. "
        "실행 2는 슬롯 끝 뒤, 마감 전에 끝난다(derived_tt_slot_overrun만 "
        "붙는다. 슬롯을 검사하는 코드는 없다). 실행 3은 마감보다 500 us "
        "늦게 끝난다(bpf_tt_dmiss, 횟수 1, 임계치 이내라 로그만 남긴다). "
        "실행 4는 1000 us 늦다(횟수 2 > 1, node_tt_dmiss_reported). 실행 "
        "5는 200 us 늦다(횟수 3, 같은 워크로드는 다시 보고하지 않는다). "
        "마감 실패 뒤에도 스케줄러에서는 아무것도 바뀌지 않는다."),
    "scn_tt_preempts_job": (
        "1부: Job 1의 처리는 9000 us에 시작하며, 슬라이스는 10000 us의 TT "
        "활성화에서 잘린다(slice_us 1000). TT 활성화가 이 실행을 "
        "선점하고(bpf_tt_preempt), 태스크는 TT 태스크가 실행되는 동안 그 "
        "CPU의 준비 큐에서 기다린다(bpf_tt_holds_dispatch). 12000 us에 "
        "재개하고 13000 us에 done이 된다. 응답 시간 4000 us = 자기 실행 2000 "
        "us + TT 2000 us이며, D = 5000 us 안이다(B_tt = 2000 us). 2부: TT "
        "태스크가 실행 중인 30500 us에 Event 2가 도달한다. 활성화는 예산을 "
        "보충하고, 태스크는 TT 태스크가 32000 us에 잠들 때까지 기다린 뒤 "
        "33500 us에 done이 된다."),
    "scn_tt_overrun_job_miss": (
        "tt_preempts_job의 1부와 같지만, TT 실행이 슬롯 끝 12000 us를 넘어 "
        "14500 us까지 이어진다(derived_tt_slot_overrun). 자기 마감 15000 us "
        "전에 끝나므로 TT 마감 실패는 아니다. Job 1의 마감 14000 us는 "
        "태스크가 TT를 기다리는 동안 지나간다(THROTTLED가 아니라 "
        "bpf_tt_holds_dispatch가 붙은 마감 실패). Job 1은 15500 us에 늦게 "
        "done이 된다. 마감 실패는 원인 없이 계수된다. 원인 분석은 "
        "P2이며(DDR-008 D-23), 설계는 그 책임을 CBS 태스크에 돌리지 않는다."),
    "scn_tt_late_promote": (
        "C = 2000 us, T = 13000 us(윈도우가 TT 실행 도중에 끝나도록 고른 "
        "값), D = 15000 us, MIT = 20000 us이며, Job 1에는 2500 us가 "
        "필요하다. 8000 us부터의 실행은 예산을 정확히 다 쓴 순간인 "
        "10000 us의 TT 활성화에 선점된다. enqueue 시점의 스로틀은 "
        "TIMPANI_SCX_ENQ_LAST 없이 BUDGET_EXCEED를 낸다(TT 태스크가 그 CPU에 "
        "있다). 윈도우는 TT 실행 20000-21500 us 도중인 21000 us에 끝난다. "
        "그때 백업 보충의 확인은 kick하지 않고(node_kick_held_back), 승격은 "
        "TT 태스크가 잠들 때, 윈도우 끝보다 500 us 늦게 일어난다(윈도우 끝 "
        "뒤의 TT 점유 시간). 1 ms 뒤의 재시도에는 할 일이 없다. Job 1은 "
        "22000 us에 마감을 지켜 done이 된다."),
    "scn_tt_rule4_window_passes": (
        "서버가 TT 때문에 기다리는 경우의 헤더 규칙 4다. TT wcet 4000 us"
        "(마감 5000 us), CBS C = 1500 us, T = 4000 us, D = 6000 us, MIT = "
        "10000 us이다(B_tt = 4000 us, 1500 + 4000 + 100 <= 6000). Job 1은 "
        "9000-10000 us에 실행되고, 500 us를 남긴 채 선점되어 TT 실행 "
        "10000-14000 us를 기다린다. 기다리는 동안 13000 us에 윈도우가 "
        "끝난다. 그때 백업 보충의 확인은 kick하지 않으며 보류도 아니다"
        "(서버가 스로틀되지 않았다). 아무것도 예산을 보충하지 않는다. "
        "태스크는 14000 us에 남은 500 us로 재개하고 14500 us에 마감을 지켜 "
        "done이 된다."),
    # ------------------------------------------------------------ limits
    "limit_13": (
        "TT: TT 태스크가 하나이므로 오프셋 kP마다 슬롯이 하나다. 노드 전체 "
        "hyperperiod 때문에 테이블이 더 길어질 수 있지만, 여기서는 TT 활성화 "
        "시각이 바뀌지 않는다. 여러 TT 태스크, 이 CPU에 여러 태스크의 슬롯이 "
        "있는 테이블, DM 배치 충돌, 다른 CPU는 모델에 없다. TT 활성화 시각과 "
        "실행 시각은 입력이며, Timer Master 지터, TT 깨움 지연, 세 시계, 노드 "
        "사이의 시간 동기화는 모델에 없다. 다음 TT 활성화까지 이어지는 TT "
        "실행은 시나리오 오류다. 코드에서는 깨움이 사라지지 않고 다음 wait "
        "호출이 곧바로 돌아온다."),
    "limit_14": (
        "모델에 없는 코드의 TT 동작: 실행 도중 블로킹하는 TT 태스크(runnable "
        "0인 stopping이 mark_tt_not_runnable을 불러 tt_active가 0이 되고, CBS "
        "태스크가 TT 작업 도중에 실행될 수 있다), TT 활성화가 아닌 TT "
        "깨움(libttsched의 100 ms 재확인, 테이블 게시)이며 각각이 TT "
        "enqueue다, 늦은 TT 활성화(그 뒤 CBS 실행은 1 us 슬라이스를 받는다, "
        "us_until_next_tt), 격리 CPU가 아닌 TT CPU(선점도 tt_active도 없다), "
        "두 태스크를 모두 선점할 수 있는 더 높은 스케줄링 클래스(timpani-n의 "
        "SCHED_FIFO 스레드, SCHED_DEADLINE, fair server, DDR-007 §4.3.1 항목 "
        "5). 열린 이슈 두 개도 모델에 없다. TT runnable 계수의 누수(이슈 "
        "#86)는 tt_active를 1에 머물게 할 수 있고, TT 작업이 CBS 태스크 "
        "뒤에서 멈출 수 있다(이슈 #88, 타깃에서 관측)."),
    "limit_15": (
        "격리 CPU마다 준비 큐 dsq_cbs(cpu)와 스로틀 큐 dsq_throttled(cpu)가 "
        "따로 있으므로(l2_queue.h, DDR-008 D-06), CPU 하나의 이 모델처럼 "
        "배정된 CPU만 CBS 태스크를 실행하거나 승격한다. 한 큐에 있는 여러 CBS "
        "태스크의 FIFO 순서, 16개라는 스캔 상한(PROMOTE_BUDGET), 이 큐를 쓸 "
        "수 없는 CBS 태스크(서버가 없거나, CPU가 격리 CPU가 아니거나, 그 "
        "CPU에서 실행될 수 없는 경우. 전역 큐로 가서 예산 없이 실행된다)는 "
        "모델에 없다."),
    "limit_16": (
        "FaultMonitor의 횟수는 누적되며 새 테이블에서만 초기화된다. 그때 보고 "
        "게이트도 다시 열린다. 이것은 모델에 없다. 보고 뒤에 퇴출은 "
        "없다(Pullpiri STOP만 퇴출한다). Phase 0 인계(handover, holding "
        "queue에 보관된 TT 태스크), 혼자인 TT 태스크의 TIMPANI_SCX_ENQ_LAST, "
        "TT 슬라이스(SCX_SLICE_DFL), 완료 경로의 교체(#59), TT 활성화 "
        "경쟁(#60)은 모델에 없다."),
    # ------------------------------------------------------------ tables
    "contract_wcet_us": "wcet_us (최악 실행 시간)",
    "contract_max_dmiss": "max_dmiss (허용 임계치)",
    "contract_tt_blocking": (
        "derived_tt_blocking_us = {value} us: CBS 태스크의 deadline_us "
        "{deadline} us를 L로 둔 B_tt(L)이며, 설계의 수용 판정의 블로킹 "
        "항이다(DDR-008 D-09 (3)). P2이며 구현되지 않았다. timpani-o에는 이 "
        "항이 없고, 이 도구는 수용 판정을 검사하지 않는다."),
    "col_tt_active": "tt_active (TT 활성)",
    "tip_col_tt_active": (
        "1: 이 CPU에 runnable TT 태스크가 있다(timpani.bpf.c의 "
        "tt_active_on_cpu, tt_release와 tt_sleep의 순서에서 옮겨 적은 값). "
        "0: 없다"),
    "col_slice": "슬라이스 (us)",
    "col_tt_deadline": "TT 마감 (us)",
    "col_tt_late": "TT 늦음 (us)",
    "col_tt_dmiss": "TT 마감 실패 수",
    # ------------------------------------------------------------ legend
    "legend_ttslot": "TT 슬롯 (테이블 값, 슬롯 끝은 강제되지 않음)",
    "legend_ttrun": "TT 실행 (tt_run_start에서 tt_sleep까지)",
    "legend_ttrel": "TT 활성화 (슬롯 시작)",
    "legend_ttdl": "TT 마감 (TT 활성화 + deadline_us)",
    "legend_ttlate": "마감 뒤의 TT 실행 (bpf_tt_dmiss)",
    "legend_ttholds": "CBS 태스크가 TT를 기다림 (bpf_tt_holds_dispatch)",
    "legend_ttpreempt": "TT 활성화가 CBS 실행을 선점 (bpf_tt_preempt)",
    "legend_kick": "보충 확인: kick (cbs_replenish_kick이 1 반환)",
    "legend_nokick": "보충 확인: kick 없음",
    "legend_ttoverrun": "derived_tt_slot_overrun (P2, 구현되지 않음)",
    "legend_ttdmiss": "TT 마감 실패 (bpf_tt_dmiss)",
    "legend_ttreport": "FaultMonitor 보고 (node_tt_dmiss_reported)",
    # ------------------------------------------------------------ picture
    "tt_lane_title": "TT {task}",
    "tip_tt_slot": "TT 슬롯 {start}-{end} us: 테이블 값, 강제되지 않음",
    "tip_tt_release": "TT 활성화 (슬롯 시작) {t} us",
    "tip_tt_deadline": "TT 마감 {t} us",
    "tip_tt_run": "TT 실행 {start}-{end} us",
    "tip_tt_late": "TT 실행이 마감보다 {late} us 늦게 끝남",
    "tip_tt_holds": "CBS 태스크가 TT를 기다림 {start}-{end} us",
    "mk_tt_preempt": "TT 선점",
    "mk_kick": "kick",
    "mk_no_kick": "kick 없음",
    "mk_no_kick_held": "kick 없음: 보류 (TT 활성)",
    "mk_tt_overrun": "슬롯 끝 +{over} us (P2)",
    "mk_tt_dmiss": "TT 마감 실패 +{late} us (횟수 {count})",
    "mk_tt_report": "DMISS 보고 ({count} > max_dmiss {limit})",
    # ------------------------------------------------------------ captions
    "cap_tt_release": (
        "Timer Master가 슬롯 시작 {t} us에 TT 태스크 {task}를 활성화했다"
        "(TT 활성화, timer_master.cpp의 TT 활성화 루프와 wake_task). TT 마감 "
        "{deadline} us(TT 활성화 + deadline_us)를 게시하고 태스크를 깨웠으며, "
        "TT enqueue가 tt_active를 1로 만든다(timpani.bpf.c, "
        "mark_tt_runnable). 테이블에서 슬롯은 {slot_end} us까지이며, 슬롯 "
        "끝을 강제하는 것은 없다."),
    "cap_tt_release_preempts": (
        "CBS 태스크가 실행 중이므로 TT enqueue가 곧바로 선점한다"
        "(timpani.bpf.c enqueue의 SCX_ENQ_PREEMPT와 SCX_KICK_PREEMPT). "
        "같은 시각에 그 run_end와 enqueue가 뒤따른다는 점은 "
        "kernel/sched/ext.c를 읽은 해석이며 타깃에서 확인되지 않았다."),
    "cap_tt_run": (
        "TT 태스크 {task}가 실행을 시작했다(running은 TT 태스크에 대해 "
        "아무것도 쓰지 않는다)."),
    "cap_tt_run_after": (
        "TT 활성화 뒤 {gap} us 만에 시작했다. 모델에서 이 기다림은 모델에 "
        "없는 부하를 대신한다."),
    "cap_tt_sleep": (
        "TT 태스크 {task}가 {t} us에 wait 호출로 돌아왔다"
        "(ttsched_wait_next_period). 이것이 완료 신호이며, tt_job_complete"
        "(timpani.bpf.c)가 이 시각을 TT 마감 {deadline} us와 비교한다."),
    "cap_tt_on_time": "마감보다 늦지 않으므로 마감 실패가 아니다.",
    "cap_tt_dmiss": (
        "마감보다 {late} us 늦으므로 timpani.bpf.c가 FAULT_DMISS를 낸다"
        "(bpf_tt_dmiss, 이 도구가 옮겨 적은 것). FaultMonitor가 이것을 "
        "센다. 이 태스크의 누적 마감 실패 횟수는 지금까지 {count}이다."),
    "cap_tt_no_limit": (
        "max_dmiss가 0이므로 임계치가 설정되지 않았고, FaultMonitor는 "
        "마감 실패를 로그로만 남긴다(fault_monitor.cpp)."),
    "cap_tt_logged": (
        "횟수가 허용 임계치 max_dmiss {limit}을 넘지 않으므로 FaultMonitor는 "
        "로그만 남긴다(fault_monitor.cpp)."),
    "cap_tt_reported": (
        "횟수가 허용 임계치 max_dmiss {limit}을 넘으므로 FaultMonitor가 "
        "이 워크로드에 대해 한 번 timpani-o로 폴트를 보낸다"
        "(node_tt_dmiss_reported, fault_monitor.cpp ring_buf_callback)."),
    "cap_tt_report_once": (
        "횟수가 허용 임계치 max_dmiss {limit}을 넘지만 이 워크로드는 이미 "
        "보고되었다. 보고 게이트(DmissReportGate)는 워크로드당 보고 하나만 "
        "통과시키므로, FaultMonitor는 이 마감 실패를 다시 보고하지 않는다."),
    "cap_tt_no_action": (
        "마감 실패나 보고 뒤에도 스케줄러에서는 아무것도 바뀌지 않는다."),
    "cap_tt_in_slot": "슬롯 안에서 끝났다(슬롯 끝 {slot_end} us).",
    "cap_tt_overrun": (
        "슬롯 끝 {slot_end} us보다 {over} us 늦게 끝났다"
        "(derived_tt_slot_overrun). 실행 중에 슬롯 끝을 검사하는 코드는 "
        "없다. 슬롯 끝 강제와 별도의 TT 초과 실행 기록은 설계에 계획되어 "
        "있고(DDR-007 §4.3.1, P2) 구현되지 않았다."),
    "cap_tt_inactive": (
        "TT 태스크가 거기서 블로킹하므로 tt_active가 0이 된다(stopping의 "
        "mark_tt_not_runnable)."),
    "cap_tt_hold_end": (
        "이제 이 CPU의 디스패치가 CBS 태스크를 다시 실행하거나 승격할 수 "
        "있다."),
    "cap_tt_holds": (
        "TT 태스크가 활성이므로 CBS 태스크는 기다린다. 이 CPU의 디스패치는 "
        "승격 스캔 전에, 그리고 준비 큐 dsq_cbs(cpu)를 꺼내기 전에 "
        "돌아간다(bpf_tt_holds_dispatch, timpani.bpf.c dispatch)."),
    "cap_tt_preempted": (
        "TT 활성화가 이 실행을 끝냈다(bpf_tt_preempt). cbs_charge는 이것을 "
        "다른 멈춤과 똑같이 차감하며, 태스크는 여전히 runnable이다."),
    "cap_enq_last_tt": (
        "이 스로틀에는 TIMPANI_SCX_ENQ_LAST가 필요 없다. TT 태스크가 그 "
        "CPU의 로컬 DSQ에 있으므로 CBS 태스크는 마지막 runnable 태스크가 "
        "아니며, 기본 빌드에서도 enqueue가 불린다."),
    "cap_run_after_tt": (
        "{start} us부터 {end} us까지 TT 태스크를 기다렸다."),
    "cap_rule4_tt": (
        "기다리는 동안 윈도우가 {window_end} us에 끝났다. 활성 상태이고 "
        "스로틀되지 않은 서버는 윈도우가 끝나도 새 예산을 받지 않으므로"
        "(job_fsm.h 규칙 4, DDR-008 D-04), 남은 {remaining} us로 실행된다."),
    "cap_slice_tt": (
        "running이 슬라이스를 다음 TT 시작 {next} us까지의 시간인 {slice} us로 "
        "자른다(us_until_next_tt, timpani.bpf.c). CPU에 혼자인 CBS 태스크는 "
        "슬라이스가 끝나도 기본 빌드에서 계속 실행되므로 태스크를 멈추는 "
        "것은 TT 활성화라는 점은 kernel/sched/ext.c를 읽은 해석이며 "
        "타깃에서 확인되지 않았다."),
    "cap_promote_tt": (
        "승격이 이제야 일어난 것은 TT 태스크가 {start} us부터 {end} us까지, "
        "즉 윈도우 끝을 넘어서까지 활성이었기 때문이다. TT 태스크가 활성인 "
        "동안 디스패치는 승격 스캔을 건너뛰므로(timpani.bpf.c dispatch), 이 "
        "{late} us는 윈도우 끝 뒤의 TT 점유 시간이다."),
    "cap_promote_held": (
        "{checks} us에 백업 보충의 확인도 같은 이유로 kick하지 않았다"
        "(node_kick_held_back)."),
    "cap_deadline_tt": (
        "이 순간 CBS 태스크는 TT 태스크를 기다리고 "
        "있다(bpf_tt_holds_dispatch). 이 마감 실패도 다른 마감 실패와 똑같이 "
        "원인 없이 계수된다. 원인 분석은 P2이며, 설계는 그 책임을 CBS "
        "태스크에 돌리지 않는다(DDR-008 D-23)."),
    "cap_kick": (
        "백업 보충의 확인이다. cbs_replenish_kick(job_fsm.h)이 1을 "
        "반환하므로(스로틀됨, 활성 TT 태스크 없음, 승격 시점 도래) CPU를 "
        "kick한다. 모델은 kick을 적용하지 않는다. 승격 시각은 입력이다."),
    "cap_kick_held": (
        "백업 보충의 확인이다. 서버는 스로틀되어 있고 윈도우도 끝났지만 TT "
        "태스크가 활성이므로, cbs_replenish_kick(job_fsm.h, tt_active 1로 "
        "호출)이 0을 반환하고 kick을 보내지 않는다. replenisher.cpp는 이것을 "
        "보류로 분류하고(node_kick_held_back), 헛된 확인으로 세지 않은 채 "
        "REPLENISH_RETRY_NS = 1 ms 뒤에 다시 시도한다."),
    "cap_no_kick_idle": (
        "백업 보충의 확인이다. 서버가 스로틀되지 않았으므로 "
        "cbs_replenish_kick(job_fsm.h)이 0을 반환하고, 할 일이 없다."),
    "cap_no_kick_rule4": (
        "윈도우는 {window_end} us에 끝났지만, 활성 상태이고 스로틀되지 않은 "
        "서버는 윈도우가 끝나도 보충되지 않는다(job_fsm.h 규칙 4). 서버가 "
        "스로틀되지 않았으므로 이 확인은 보류가 아니다."),
    "cap_no_kick_window": (
        "백업 보충의 확인이다. 서버는 스로틀되어 있지만 윈도우가 "
        "{window_end} us까지이므로 cbs_replenish_kick(job_fsm.h)이 0을 "
        "반환한다."),
}
