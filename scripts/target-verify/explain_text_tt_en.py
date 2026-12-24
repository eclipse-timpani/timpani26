# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
English texts of the TT parts of the explain page (explain_draw_tt.py,
explain_caption_tt.py, the TT statements, limits and summaries of
explain_view.py). explain_text_tt_ko.py has the same keys and the same
str.format placeholders per key; explain_text.py merges both into the page
catalogues. Identifiers stay in English.

Every sentence about code or design restates
timpani-n/tests/explain/README.md ("TT layer", "Statements the page must
carry", "Model limits", "TT: code versus design").
"""

from typing import Dict

TEXT: Dict[str, str] = {
    # ------------------------------------------------------------ statements
    "st_tt_what_title": "TT tasks (time-triggered, L1)",
    "st_tt_what": (
        "A TT (time-triggered, L1) task is released by the Timer Master of "
        "timpani-n at fixed slot starts from the hyperperiod table that "
        "timpani-o builds. On its CPU it has priority over the CBS (L2) "
        "task, which runs in the time TT leaves. The scenarios named tt_* "
        "add one TT task; the first eight have none."),
    "st_tt_model_title": "TT: what is modelled",
    "st_tt_model": (
        "One TT task on the CPU of the CBS task, released every period from "
        "the table (one slot per period). Its release and run times are "
        "scenario inputs, and it blocks only in its wait call. Code called "
        "directly: cbs_replenish_kick of job_fsm.h, with tt_active restated "
        "from the order of the TT inputs (bpf_*). Code restated: the bpf_* "
        "flags (tt_active, the preemption, dispatch held, the slice cap, the "
        "TT deadline miss) and the node_* flags of timpani-n user space (the "
        "held-back kick, the FaultMonitor report). P2, not built: "
        "derived_tt_slot_overrun (the slot end) and derived_tt_blocking_us "
        "(B_tt). Not modelled: other CPUs, several TT tasks and the slots of "
        "other tasks in the node-wide hyperperiod table, Timer Master jitter "
        "and its effect on the CBS slice, a TT task that blocks inside a run, "
        "TT wake-ups that are not releases, a TT CPU that is not isolated, "
        "higher scheduling classes and the Phase 0 handover."),
    "st_tt_timing_title": "Where TT timing comes from",
    "st_tt_timing": (
        "On a target, timpani-o builds the hyperperiod table (one slot per "
        "period at offsets kP for one TT task; the table may span the longer "
        "node-wide hyperperiod, the LCM of the TT periods on all CPUs, "
        "DDR-011), and the Timer Master of timpani-n releases the task at "
        "each slot start on CLOCK_REALTIME from the common epoch of the "
        "table. timpani-n has no time synchronisation code between nodes; "
        "the design relies on a CLOCK_REALTIME synchronised by PTP and a "
        "common epoch_ns (DDR-003 §6, DDR-001). The model has one time "
        "axis: release and run times are inputs, at the slot start exactly, "
        "and the three clocks of the code (REALTIME, TAI, MONOTONIC) and the "
        "release jitter are not modelled."),
    "st_tt_priority_title": "TT priority",
    "st_tt_priority": (
        "A TT release preempts a running CBS task at once (bpf_tt_preempt; "
        "SCX_ENQ_PREEMPT and SCX_KICK_PREEMPT in timpani.bpf.c enqueue); "
        "while the TT task is runnable, dispatch neither runs nor promotes a "
        "CBS task (bpf_tt_holds_dispatch). The CBS slice is capped at the "
        "next TT start (slice_us, REQ-008 CBS-002). Two points are a reading "
        "of kernel/sched/ext.c, not verified on a target: a lone CBS task "
        "whose slice ends keeps running in the default build, so the "
        "preemption is what stops it there, and its run_end and enqueue "
        "follow the TT enqueue at the same time. The design requires that L2 "
        "leaves the L1 TT activation jitter statistically unchanged within a "
        "bound (REQ-008 TIM-007) and promises the CBS task the admission term "
        "B_tt (DDR-008 D-09 (3)), which is P2 and not built in timpani-o."),
    "st_tt_admission_title": "Admission term for TT blocking",
    "st_tt_admission": (
        "The design adds the TT blocking B_tt(k, D_i) to the FIFO admission "
        "of every L2 task on the CPU: C_i + B_tt(k, D_i) + L_del_max + sum "
        "over the other L2 tasks of (C_j + delta_ovr) <= D_i (DDR-008 D-09 "
        "(3), REQ-008 CBS-004), where B_tt(k, L) is the most TT time in any "
        "window of length L. This formula is P2: timpani-o has no such term "
        "and checks for the TT share only U_tt + U_cbs + 0.02 <= 0.80 per "
        "CPU. With one slot of W per period P, B_tt(L) = floor(L / P) * W + "
        "min(W, L mod P); each TT scenario shows it for L = the CBS "
        "deadline_us as derived_tt_blocking_us (P2, not built). The tool does "
        "not check the formula."),
    "st_tt_dmiss_title": "TT deadline miss and report",
    "st_tt_dmiss": (
        "The TT deadline is the release (slot start) plus deadline_us; it is "
        "judged only when the TT task returns to its wait call (bpf_tt_dmiss, "
        "tt_job_complete in timpani.bpf.c). FaultMonitor counts every miss "
        "and sends one report per workload when the count exceeds max_dmiss "
        "(node_tt_dmiss_reported, fault_monitor.cpp); otherwise it logs, and "
        "max_dmiss 0 means no limit is configured. The report gate "
        "(DmissReportGate, DDR-008 D-27) is shared with the event-driven "
        "tasks of the same workload; the model has one TT task and no DMISS "
        "report of the CBS task, so the gate sees only the TT task here. "
        "Nothing in the scheduler changes after a miss. The design sketch "
        "(DDR-007 §4.4) judges in stopping from the last run start instead; "
        "the page shows the code."),
    "st_tt_slot_title": "TT slot end is not enforced",
    "st_tt_slot": (
        "No code compares the slot end with a running TT task (only the Phase "
        "0 table handover reads slot ends, to find the time of a table "
        "change); a TT run past it (derived_tt_slot_overrun) delays the CBS "
        "task and can make its Job miss. The design asks for enforcement and "
        "a separate record (DDR-007 §4.3.1, P2), planned in the design, not "
        "implemented, and keeps the CBS miss as a fact without blaming the "
        "CBS task (DDR-008 D-23, P2); the admission formula assumes TT stays "
        "in its declared range (D-09 assumption 1)."),
    "st_tt_design_title": "TT: code versus design",
    "st_tt_design": (
        "Where code and design differ, the page shows the code. TT active: a "
        "runnable TT task in the code and in D-07; the slot interval in "
        "DDR-007 §2.1 (step C) and REQ-008 CBS-002 (the TT Gap), under which "
        "the CBS task could run at the slot end while the TT task still runs. "
        "TT deadline: code uses the release target + deadline_us, judged at "
        "the completion signal; the DDR-007 §4.4 sketch uses the last run "
        "start, judged in stopping. Slot end: written into the table and not "
        "enforced in the code; enforcement is planned (DDR-007 §4.3.1, P2). "
        "Kick flag: 0 in the code and in D-07, SCX_KICK_IDLE in DDR-007 §4.3. "
        "TT miss report: same threshold as DDR-012 §4.3 and once per workload "
        "as in DDR-008 D-27, but the code has no timing-ready gate "
        "(timing_ready_callback_, DDR-012 §4.2). B_tt: P2, absent in "
        "timpani-o. CBS queues: one ready queue and one throttled queue per "
        "isolated CPU in the code (l2_queue.h) and in the design (D-06)."),
    # ------------------------------------------------------------ scenarios
    "scn_tt_alone": (
        "The TT task on its own (max_dmiss 1; the CBS server receives no "
        "Event), five releases. Run 1 ends inside its slot; run 2 ends after "
        "its slot end but before its deadline (derived_tt_slot_overrun only: "
        "no code checks the slot); run 3 ends 500 us after its deadline "
        "(bpf_tt_dmiss, count 1, within the limit: logged only); run 4 ends "
        "1000 us late (count 2 > 1: node_tt_dmiss_reported); run 5 ends "
        "200 us late (count 3, no second report for the workload). Nothing "
        "in the scheduler changes after a miss."),
    "scn_tt_preempts_job": (
        "Part 1: Job 1 starts at 9000 us with its slice capped at the release "
        "at 10000 us (slice_us 1000); the release preempts it "
        "(bpf_tt_preempt), it waits in the ready queue of its CPU while the "
        "TT task runs (bpf_tt_holds_dispatch), resumes at 12000 us and is "
        "done at 13000 us: response 4000 us = 2000 us own run + 2000 us TT, "
        "inside D = 5000 us (B_tt = 2000 us). Part 2: Event 2 arrives at "
        "30500 us while the TT task runs; the activation refills, the task "
        "waits until the TT task sleeps at 32000 us and is done at 33500 us."),
    "scn_tt_overrun_job_miss": (
        "As part 1 of tt_preempts_job, but the TT run lasts until 14500 us, "
        "past its slot end 12000 us (derived_tt_slot_overrun) and before its "
        "own deadline 15000 us (no TT miss). Job 1's deadline 14000 us passes "
        "while the task waits for TT (a miss with bpf_tt_holds_dispatch, not "
        "THROTTLED); it is done late at 15500 us. The miss is counted without "
        "a cause: finding the cause is P2 (DDR-008 D-23), and the design does "
        "not blame the CBS task for it."),
    "scn_tt_late_promote": (
        "C = 2000 us, T = 13000 us (so that the window ends inside a TT "
        "run), D = 15000 us, MIT = 20000 us; Job 1 needs 2500 us. Its run "
        "from 8000 us is preempted by the release at 10000 us exactly when "
        "the budget is used up: the throttle at the enqueue reports "
        "BUDGET_EXCEED without needing TIMPANI_SCX_ENQ_LAST (the TT task is "
        "on the CPU). The window ends at 21000 us during the TT run "
        "20000-21500 us: the replenisher's check there sends no kick "
        "(node_kick_held_back), the promotion comes at the TT task's sleep, "
        "500 us after the window end (TT time after the window end), and "
        "the retry 1 ms later finds nothing to do. Job 1 is done on time at "
        "22000 us."),
    "scn_tt_rule4_window_passes": (
        "Header rule 4 with TT as the reason the server waited: TT wcet "
        "4000 us (deadline 5000 us), CBS C = 1500 us, T = 4000 us, D = "
        "6000 us, MIT = 10000 us (B_tt = 4000 us; 1500 + 4000 + 100 <= "
        "6000). Job 1 runs 9000-10000 us, is preempted with 500 us left and "
        "waits for the TT run 10000-14000 us. Its window ends at 13000 us "
        "while it waits: the replenisher's check there sends no kick and is "
        "not held back (the server is not throttled), and nothing refills "
        "it. It resumes at 14000 us on the 500 us left and is done at "
        "14500 us, on time."),
    # ------------------------------------------------------------ limits
    "limit_13": (
        "TT: one TT task, so one slot per period at offsets kP; the "
        "node-wide hyperperiod may make the table longer, which changes no "
        "release time here. Several TT tasks, a table with slots of several "
        "tasks on this CPU, DM placement conflicts and other CPUs are not "
        "modelled. Release and run times are inputs; Timer Master jitter, "
        "the TT wake-up latency, the three clocks and the time "
        "synchronisation between nodes are not modelled. A TT run that "
        "reaches its next release is a scenario error; in the code the wake "
        "is not lost and the next wait returns at once."),
    "limit_14": (
        "TT behaviour of the code that the model leaves out: a TT task that "
        "blocks inside a run (stopping with runnable 0 calls "
        "mark_tt_not_runnable, so tt_active falls to 0 and the CBS task can "
        "run inside the TT job); TT wake-ups that are not releases (the 100 "
        "ms recheck of libttsched, a table publication), each a TT enqueue; a "
        "late release, after which a CBS run gets a slice of 1 us "
        "(us_until_next_tt); a TT CPU that is not isolated (no preemption, no "
        "tt_active); higher scheduling classes (the SCHED_FIFO threads of "
        "timpani-n, SCHED_DEADLINE, the fair server), which can preempt both "
        "tasks (DDR-007 §4.3.1 item 5). Two open issues are not modelled "
        "either: a leak of the TT runnable count (issue #86), which can keep "
        "tt_active at 1, and a TT job stalled behind a CBS task (issue #88, "
        "seen on a target)."),
    "limit_15": (
        "Each isolated CPU has its own ready queue dsq_cbs(cpu) and throttled "
        "queue dsq_throttled(cpu) (l2_queue.h, DDR-008 D-06), so only the "
        "assigned CPU runs or promotes the CBS task, as in this one-CPU "
        "model. Not modelled: the FIFO order of several CBS tasks in a queue, "
        "the scan limit of 16 entries (PROMOTE_BUDGET), and a CBS task that "
        "cannot use these queues (no server, its CPU is not isolated, or it "
        "may not run there), which goes to the global queue and runs without "
        "its budget."),
    "limit_16": (
        "The FaultMonitor count is cumulative and reset only by a new table, "
        "which also opens the report gate again; this is not modelled. No "
        "eviction follows a report (only a Pullpiri STOP evicts). The Phase 0 "
        "handover (held TT tasks), TIMPANI_SCX_ENQ_LAST for a lone TT task, "
        "the TT slice (SCX_SLICE_DFL), the completion path's replacement "
        "(#59) and the release race (#60) are not modelled."),
    # ------------------------------------------------------------ tables
    "contract_wcet_us": "wcet_us",
    "contract_max_dmiss": "max_dmiss",
    "contract_tt_blocking": (
        "derived_tt_blocking_us = {value} us: B_tt(L) for L = deadline_us "
        "{deadline} us of the CBS task, the TT blocking term of the design's "
        "admission (DDR-008 D-09 (3)). P2, not built: timpani-o has no such "
        "term, and the tool checks no admission."),
    "col_tt_active": "tt_active",
    "tip_col_tt_active": (
        "1: a TT task is runnable on this CPU (tt_active_on_cpu of "
        "timpani.bpf.c, restated from the order of tt_release and "
        "tt_sleep); 0: none is"),
    "col_slice": "slice (us)",
    "col_tt_deadline": "TT deadline (us)",
    "col_tt_late": "TT late (us)",
    "col_tt_dmiss": "TT misses",
    # ------------------------------------------------------------ legend
    "legend_ttslot": "TT slot (table data, nothing enforces its end)",
    "legend_ttrun": "TT run (tt_run_start to tt_sleep)",
    "legend_ttrel": "TT release (slot start)",
    "legend_ttdl": "TT deadline (release + deadline_us)",
    "legend_ttlate": "TT run after its deadline (bpf_tt_dmiss)",
    "legend_ttholds": "CBS task waits for TT (bpf_tt_holds_dispatch)",
    "legend_ttpreempt": "TT release preempts the CBS run (bpf_tt_preempt)",
    "legend_kick": "replenish check: kick (cbs_replenish_kick returns 1)",
    "legend_nokick": "replenish check: no kick",
    "legend_ttoverrun": "derived_tt_slot_overrun (P2, not built)",
    "legend_ttdmiss": "TT deadline miss (bpf_tt_dmiss)",
    "legend_ttreport": "FaultMonitor report (node_tt_dmiss_reported)",
    # ------------------------------------------------------------ picture
    "tt_lane_title": "TT {task}",
    "tip_tt_slot": "TT slot {start}-{end} us: table data, not enforced",
    "tip_tt_release": "TT release (slot start) {t} us",
    "tip_tt_deadline": "TT deadline {t} us",
    "tip_tt_run": "TT run {start}-{end} us",
    "tip_tt_late": "TT run ended {late} us after its deadline",
    "tip_tt_holds": "CBS task waits for TT {start}-{end} us",
    "mk_tt_preempt": "TT preempts",
    "mk_kick": "kick",
    "mk_no_kick": "no kick",
    "mk_no_kick_held": "no kick: held back (TT active)",
    "mk_tt_overrun": "slot end +{over} us (P2)",
    "mk_tt_dmiss": "TT miss +{late} us (count {count})",
    "mk_tt_report": "DMISS report ({count} > max_dmiss {limit})",
    # ------------------------------------------------------------ captions
    "cap_tt_release": (
        "The Timer Master released TT task {task} at its slot start {t} us "
        "(timer_master.cpp, release loop and wake_task): it published the "
        "TT deadline {deadline} us (release + deadline_us) and woke the "
        "task, and the TT enqueue sets tt_active to 1 (timpani.bpf.c, "
        "mark_tt_runnable). The slot runs to {slot_end} us in the table; "
        "nothing enforces its end."),
    "cap_tt_release_preempts": (
        "The CBS task is running, so the TT enqueue preempts it at once "
        "(SCX_ENQ_PREEMPT and SCX_KICK_PREEMPT in timpani.bpf.c enqueue). "
        "That its run_end and enqueue follow at this time is a reading of "
        "kernel/sched/ext.c, not verified on a target."),
    "cap_tt_run": (
        "TT task {task} started to run (running writes nothing for a TT "
        "task)."),
    "cap_tt_run_after": (
        "It started {gap} us after its release; in the model this wait "
        "stands for load the model does not have."),
    "cap_tt_sleep": (
        "TT task {task} returned to its wait call at {t} us "
        "(ttsched_wait_next_period): this is its completion signal, and "
        "tt_job_complete (timpani.bpf.c) compares it with the TT deadline "
        "{deadline} us."),
    "cap_tt_on_time": "It is not later than the deadline: no miss.",
    "cap_tt_dmiss": (
        "It is {late} us after the deadline, so timpani.bpf.c emits "
        "FAULT_DMISS (bpf_tt_dmiss, restated by this tool). FaultMonitor "
        "counts it: {count} miss(es) of this task so far."),
    "cap_tt_no_limit": (
        "max_dmiss is 0, so no limit is configured and FaultMonitor only "
        "logs the miss (fault_monitor.cpp)."),
    "cap_tt_logged": (
        "The count is not above max_dmiss {limit}, so FaultMonitor only "
        "logs the miss (fault_monitor.cpp)."),
    "cap_tt_reported": (
        "The count is above max_dmiss {limit}, so FaultMonitor sends the "
        "fault to timpani-o, once for this workload (node_tt_dmiss_reported, "
        "fault_monitor.cpp ring_buf_callback)."),
    "cap_tt_report_once": (
        "The count is above max_dmiss {limit}, but this workload was already "
        "reported: the report gate (DmissReportGate) lets one report per "
        "workload pass, and FaultMonitor does not report this miss again."),
    "cap_tt_no_action": (
        "Nothing in the scheduler changes after a miss or a report."),
    "cap_tt_in_slot": "It ended inside its slot (slot end {slot_end} us).",
    "cap_tt_overrun": (
        "It ended {over} us after its slot end {slot_end} us "
        "(derived_tt_slot_overrun): no code checks the slot end at run "
        "time. Slot-end enforcement and a separate overrun record are "
        "planned in the design (DDR-007 §4.3.1, P2), not implemented."),
    "cap_tt_inactive": (
        "The TT task blocks there, so tt_active becomes 0 "
        "(mark_tt_not_runnable in stopping)."),
    "cap_tt_hold_end": (
        "From now on dispatch of this CPU may run or promote the CBS task "
        "again."),
    "cap_tt_holds": (
        "A TT task is active, so the CBS task waits: dispatch of this CPU "
        "returns before the promotion scan and before it consumes its ready "
        "queue dsq_cbs(cpu) (bpf_tt_holds_dispatch, timpani.bpf.c dispatch)."),
    "cap_tt_preempted": (
        "The TT release ended this run (bpf_tt_preempt); cbs_charge charges "
        "it like any other stop, and the task is still runnable."),
    "cap_enq_last_tt": (
        "This throttle needs no TIMPANI_SCX_ENQ_LAST: the TT task is on the "
        "CPU's local DSQ, so the CBS task is not the last runnable task and "
        "enqueue is called in the default build too."),
    "cap_run_after_tt": (
        "It waited for the TT task from {start} us to {end} us."),
    "cap_rule4_tt": (
        "Its window ended at {window_end} us while it waited; a server that "
        "is active and not throttled gets no new budget at the window end "
        "(job_fsm.h rule 4, DDR-008 D-04), so it runs on the {remaining} us "
        "that are left."),
    "cap_slice_tt": (
        "running caps its slice at {slice} us, the time to the next TT "
        "start at {next} us (us_until_next_tt, timpani.bpf.c). That a lone "
        "CBS task whose slice ends keeps running in the default build, so "
        "that the TT release is what stops it, is a reading of "
        "kernel/sched/ext.c, not verified on a target."),
    "cap_promote_tt": (
        "The promotion comes only now because a TT task was active from "
        "{start} us to {end} us, past the window end: dispatch skips the "
        "promotion scan while a TT task is active (timpani.bpf.c dispatch), "
        "so these {late} us are TT time after the window end."),
    "cap_promote_held": (
        "The backup replenisher's check at {checks} us sent no kick for the "
        "same reason (node_kick_held_back)."),
    "cap_deadline_tt": (
        "At this moment the CBS task waits for the TT task "
        "(bpf_tt_holds_dispatch). The miss is counted like any other and "
        "without a cause; finding the cause is P2, and the design does not "
        "attribute the miss to the CBS task (DDR-008 D-23)."),
    "cap_kick": (
        "The backup replenisher's check: cbs_replenish_kick (job_fsm.h) "
        "returns 1 (throttled, no TT task active, promotion due), so it "
        "kicks the CPU. The kick is not applied in the model: the promote "
        "time is an input."),
    "cap_kick_held": (
        "The backup replenisher's check: the server is throttled and its "
        "window has ended, but a TT task is active, so cbs_replenish_kick "
        "(job_fsm.h, called with tt_active 1) returns 0 and no kick is "
        "sent. replenisher.cpp calls this held back (node_kick_held_back) "
        "and retries after REPLENISH_RETRY_NS = 1 ms without counting a "
        "fruitless check."),
    "cap_no_kick_idle": (
        "The backup replenisher's check: the server is not throttled, so "
        "cbs_replenish_kick (job_fsm.h) returns 0 and there is nothing to "
        "do."),
    "cap_no_kick_rule4": (
        "Its window ended at {window_end} us, but an active server that is "
        "not throttled is not refilled at the window end (job_fsm.h rule "
        "4); the check is not held back, because the server is not "
        "throttled."),
    "cap_no_kick_window": (
        "The backup replenisher's check: the server is throttled, but its "
        "window runs to {window_end} us, so cbs_replenish_kick (job_fsm.h) "
        "returns 0."),
}
