# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
English texts of the explain page (explain_view.py, explain_draw.py,
explain_caption.py). explain_text_ko.py has the same keys and the same
str.format placeholders per key. Identifiers (rule, flag, field, input,
function, constant and file names) are not translated.

Vocabulary: an "execution interval" runs from a kernel activation to a
sleep (job_fsm.h, DDR-008 D-02); a "Job" is the processing of one Event,
from the worker's pick-up in its wait call to done (D-18). They are never
used for each other.
"""

from typing import Dict

TEXT: Dict[str, str] = {
    # ------------------------------------------------------------ page
    "page_title": "Explain mode (MODEL)",
    "banner": "MODEL - not a measurement",
    "h_what": "What this page shows",
    "h_provenance": "Provenance",
    "h_limits": "Model limits",
    "h_reading": "How to read the pictures",
    "more_statements": "More on the rules, the code and what is not modelled",
    "scenario_heading": "Scenario: {name}",
    # ------------------------------------------------------------ statements
    "st_model_title": "Model",
    "st_model": (
        "Everything below is computed on the host from hand-written "
        "scenarios. No scheduler ran, no clock was read, no target was "
        "involved."),
    "st_interval_title": "Execution interval versus Job",
    "st_interval": (
        "An execution interval runs from a kernel activation of the sleeping "
        "worker to its voluntary sleep, and the budget rules of job_fsm.h "
        "work on it (DDR-008 D-02); job_fsm.h calls it \"job\" in its "
        "identifiers. A Job is the processing of one Event (one Event = one "
        "Job, D-18): it starts when the worker picks the Event up in its wait "
        "call and ends when the worker reports done. One execution interval "
        "can serve several Jobs, one Job can span several runs, and the BPF "
        "scheduler knows nothing about Jobs."),
    "st_scope_title": "Three classes: executed, restated, not built",
    "st_scope": (
        "(1) Rules executed from job_fsm.h: the rule names of the budget "
        "picture, the remaining budget, the window, throttling, promotion and "
        "the upper-case flags are what its functions return, called directly. "
        "The replenisher's kick decision is cbs_replenish_kick of job_fsm.h, "
        "called directly with tt_active restated from the order of the TT "
        "inputs (bpf_*). (2) Behaviour built in the code and restated by this "
        "tool: the bpf_* flags (timpani.bpf.c), the node_* flags (timpani-n "
        "user space), the TT lane, and the Event/Job layer (REQ-008 §2, "
        "DDR-008 D-05, D-18, D-20), that is post, the wait call, done and the "
        "MIT check of libtimpani_evt "
        "(sample-apps/src/timpani_evt_shm_proto.h) and the deadline miss "
        "marked by the DeadlineMonitor of TIMPANI-N or by done. Its flags are "
        "derived_mit_violation, derived_deadline_miss and derived_done_late. "
        "(3) P2, not built: derived_miss_throttled, derived_miss_not_started, "
        "derived_tt_slot_overrun and derived_tt_blocking_us. The prefix "
        "derived_ is an old name that is kept as an interface; it does not "
        "say whether code exists. Rejected posts such as a full queue, "
        "discarded, cancelled and abandoned Jobs and the errors of the wait "
        "call are built in the code but not modelled. No budget rule reads "
        "the Event/Job layer, the MIT or the deadline."),
    "st_deadline_title": "Deadline miss",
    "st_deadline": (
        "A Job misses its deadline when the time passes its absolute deadline "
        "(arrival + D, strict: now > t_dl) while it is queued or in progress, "
        "whatever the scheduler state: running, preempted, throttled or CPU "
        "idle (REQ-008 §2.5, DDR-008 D-20). In the code the DeadlineMonitor "
        "of TIMPANI-N scans the Jobs every 1 ms and marks the miss "
        "(deadline_monitor.cpp); a done after the deadline marks it when the "
        "monitor has not yet done so. The miss is marked once and never "
        "cleared. This tool adds one step exactly at the deadline "
        "(derived_deadline_miss); the detection latency is not modelled. A "
        "later done is a late completion (derived_done_late), and a done "
        "exactly at the deadline is on time. derived_miss_throttled and "
        "derived_miss_not_started stand for the report flags THROTTLED and "
        "NOT_STARTED of D-10; these flags are P2 and not built, so a P1 "
        "report has no flags. TIMPANI-N counts the misses per task and "
        "reports DMISS when the count exceeds max_dmiss, once per workload "
        "(D-27); for the CBS task this report is not modelled."),
    "st_budget_exceed_title": "BUDGET_EXCEED and TIMPANI_SCX_ENQ_LAST",
    "st_budget_exceed": (
        "bpf_budget_exceed marks where timpani.bpf.c emits the BUDGET_EXCEED "
        "fault: at enqueue, when a throttle episode is entered, once per "
        "episode (DDR-008 D-10), not when the task is queued again while "
        "throttled. A throttle that follows a run which used up the budget "
        "(bpf_needs_enq_last) needs a build with TIMPANI_SCX_ENQ_LAST=1 when "
        "the task is alone on its CPU: in the default build (0) the kernel "
        "keeps the task running without enqueue, so it overruns its budget "
        "with no throttle and no fault. A throttle at wake-up happens in the "
        "default build too. TIMPANI_SCX_ENQ_LAST=1 is not verified on a "
        "target. A lone CBS task over budget is throttled at most once per "
        "wake-up (issue #84, open), so a target can leave out a throttle that "
        "the rules give here."),
    "st_mit_title": "MIT check at the Event arrival",
    "st_mit": (
        "An Event that arrives less than mit_us after the previous arrival is "
        "an MIT violation (derived_mit_violation, strict <). The check is on "
        "the posting path (DDR-008 D-05), not in the scheduler: "
        "timpani_evt_post of libtimpani_evt counts the violation in the slot "
        "of the source (timpani_evt_shm_count_arrival in "
        "sample-apps/src/timpani_evt_shm_proto.h). TIMPANI-N reads the count "
        "every 100 ms and reports MIT_VIOLATION with the number of violations "
        "of a window of at least one period (evt_fault_poller.cpp); the "
        "report is not modelled. A violating Event is accepted and gets a "
        "Job, and no budget rule depends on the MIT."),
    "st_mit_us_title": "mit_us and period_us",
    "st_mit_us": (
        "mit_us is the MIT of the Event source, not the server period "
        "period_us (T_s). The design assumes T_s <= MIT, and mit_us is "
        "period_us when the scenario gives none. In P1 the task period is the "
        "MIT (DDR-008 D-29), so a contract with a larger mit_us shows a rule "
        "and cannot be declared to timpani-o today."),
    "st_violation_title": "Cost of a violation",
    "st_violation": (
        "Enforcement looks only at the window state, so the cost of an MIT "
        "violation is borne by the violating task, and what it costs "
        "depends on the window: the activation may keep the leftover budget "
        "(CARRYOVER) and, with none left, be throttled until a promotion at "
        "or after the window end and then run on the budget of the next "
        "window; it may also be refilled or run at once (DDR-008 D-04)."),
    "st_moved_title": "The window moves after a violation",
    "st_moved": (
        "After a violation the window has moved: a later Event that keeps "
        "the MIT can still get CARRYOVER when its activation falls inside "
        "the window opened by the promotion (DDR-008 D-04)."),
    "st_pa_title": "Guarantee P-a and its boundary",
    "st_pa": (
        "A server that keeps its declaration is never throttled: rule 1 "
        "gives the full budget at every activation if every arrival keeps "
        "the MIT with T_s <= MIT, D <= MIT, the CPU time charged from "
        "activation to the actual sleep is at most C, Jobs do not block, "
        "and each Job ends before the next arrival so that the worker is "
        "asleep (DDR-008 D-04, P-a). At the boundary, when the worker is "
        "not yet asleep at the next arrival, the next Job starts without a "
        "kernel activation on what is left of the window, and "
        "BUDGET_EXCEED can follow (in this one-task model only with "
        "TIMPANI_SCX_ENQ_LAST=1); the design therefore recommends a margin "
        "between D and the MIT. arrival_during_job shows this boundary."),
    "st_admission_title": "Admission premises",
    "st_admission": (
        "In P1 timpani-o admits an L2 task when its parameters are valid (0 < "
        "runtime <= deadline <= period, where the period is the MIT, DDR-008 "
        "D-29), the utilization of the CPU stays in the bound (U_tt + U_cbs + "
        "0.02 <= 0.80) and the CPU holds at most 16 L2 tasks; otherwise it "
        "rejects the workload and logs the reason (schedinfo_service.cpp, "
        "global_scheduler.cpp). REQ-008 CBS-004 and DDR-008 D-09 (3) add a "
        "deadline formula for every L2 task on the CPU: C_i + B_tt(k, D_i) + "
        "L_del_max + sum over the other L2 tasks of (C_j + delta_ovr) <= D_i. "
        "This formula is P2 and not built in timpani-o (D-26). It is "
        "sufficient only under premises that include arrivals that keep the "
        "MIT, Jobs that do not block, charged time per activation within C_i "
        "and a worker that sleeps before the next arrival. This page checks "
        "period_us <= mit_us, deadline_us <= mit_us and budget_us <= "
        "deadline_us of each scenario contract (REQ-008 MOD-004, D-09 (4); "
        "the budget is C_s = C, REQ-008 §2.9) and nothing else of the "
        "admission."),
    "st_late_promote_title": "Why a promotion can be late",
    "st_late_promote": (
        "A promotion can come after the window end: the backup replenisher "
        "thread kicks the CPU at its check at the window end and, when the "
        "server is still throttled, again 1 ms later (DDR-008 D-07); today's "
        "code (timpani-n/src/replenisher.h) retries at 1 ms only "
        "REPLENISH_FAST_RETRIES (8) times and then once per period. It does "
        "not kick while a TT task is active on that CPU: cbs_replenish_kick "
        "returns 0, replenisher.cpp calls that held back "
        "(node_kick_held_back) and retries every 1 ms, and the promotion "
        "comes at the first dispatch after the TT task sleeps "
        "(tt_late_promote). The check times are inputs and the promote time "
        "is a scenario input: the model shows what each check and promotion "
        "decides, not when it happens. When the task was throttled only "
        "after the window had ended, the lateness is not a promotion "
        "delay."),
    "st_time_title": "Time and budget line",
    "st_time": (
        "Time is model microseconds from an arbitrary origin, not "
        "CLOCK_MONOTONIC. remaining_us changes only at run_end (cbs_charge "
        "in stopping), so the picture drops the budget there in one step; "
        "the CPU time is used during the run, which the line does not "
        "show."),
    "st_throttled_flag_title": "THROTTLED flag",
    "st_throttled_flag": (
        "The THROTTLED flag stays set until the next execution interval "
        "starts, across Jobs; the throttled column says whether the task is "
        "throttled at that step."),
    # ------------------------------------------------------------ scenarios
    "scn_normal": (
        "Two Events, one per period. Each wakes the sleeping worker at or "
        "after the window end, so each activation refills the budget; Job 2 "
        "is preempted once and resumes. Both Jobs are done well before "
        "their deadlines."),
    "scn_overrun_throttle": (
        "Job 1 needs 3000 us of CPU time but the budget is 2000 us. It is "
        "throttled at 2000 us; alone on its CPU it reaches that throttle "
        "only with TIMPANI_SCX_ENQ_LAST=1, and in the default build it runs "
        "on past its budget and the rest of this picture does not happen. "
        "It misses its deadline at 5000 us while throttled, is promoted at "
        "the window end 20000 us and is done late at 21000 us."),
    "scn_late_promote": (
        "As overrun_throttle (TIMPANI_SCX_ENQ_LAST=1 assumed from 2000 us "
        "on), with Event 2 at 4000 us, an MIT violation, queued behind the "
        "throttled Job 1. Job 1 misses at 5000 us (THROTTLED), Job 2 at "
        "9000 us (THROTTLED, NOT_STARTED); the promotion scan at 19000 us "
        "comes before the window end and does nothing, the promotion at "
        "20300 us is 300 us late. Job 2 starts at Job 1's done without an "
        "activation, both are done late, and the budget is used up exactly "
        "before the sleep, which starts no throttle."),
    "scn_early_arrival_carryover": (
        "Event 2 arrives at 8000 us, inside the window that runs to "
        "20000 us (an MIT violation): the activation keeps the 500 us left "
        "(CARRYOVER) and Job 2 finishes on them. Event 3 at 20000 us also "
        "violates the MIT (12000 us after Event 2), but its activation comes "
        "at the window end and refills. No budget rule looks at the MIT."),
    "scn_mit_violation": (
        "The first part of the DDR-008 D-04 worked example (T_s = MIT = "
        "18000 us, C = 2000 us; D = 5000 us is chosen). Event 2 arrives at "
        "15000 us, 3000 us too early: the activation keeps the empty budget "
        "(CARRYOVER) and the task is throttled at wake-up, in the default "
        "build too. It is promoted at the window end 18000 us and Job 2 is "
        "done at 20000 us, exactly at its deadline: no miss."),
    "scn_mit_conforming_carryover": (
        "The whole D-04 worked example. After the promotion at 18000 us the "
        "window runs to 36000 us, so Event 3 at 33000 us, which keeps the "
        "MIT (18000 us after Event 2), still gets CARRYOVER with no budget "
        "and is throttled until 36000 us. Job 3 is done at 38000 us, exactly "
        "at its deadline: no miss."),
    "scn_activation_tolerance": (
        "Six Events, each 20000 us after the one before (the MIT is kept). "
        "An activation 40 us before the window end refills (not more than "
        "CBS_ACT_TOL_US), one 51 us before keeps the leftover budget "
        "(CARRYOVER), and one exactly 50 us before refills: the tolerance is "
        "included."),
    "scn_arrival_during_job": (
        "D = MIT = 20000 us; both throttles follow a run_end and need "
        "TIMPANI_SCX_ENQ_LAST=1 when the task is alone. Part 1: Job 1 first "
        "runs at 18500 us and Event 2 arrives at 20000 us while it still "
        "runs, so Job 1 misses at 20000 us and is done late at 20300 us; "
        "Job 2 starts at that done without an activation on the 200 us left, "
        "is throttled at 20500 us (BUDGET_EXCEED) and is done on time. Part "
        "2, the P-a boundary of DDR-008 D-04: Job 3 is done exactly at its "
        "deadline 80000 us, Event 4 arrives at that moment before the worker "
        "sleeps, and Job 4 starts at the post on the 300 us left, is "
        "throttled (BUDGET_EXCEED) and is done on time: no Job misses."),
    # ------------------------------------------------------------ limits
    "limit_1": (
        "One CBS task on one CPU, optionally with one TT task on the same "
        "CPU: no other tasks, no other CPUs. A wait between inputs, such as "
        "a late first run, stands for load the model does not have."),
    "limit_2": (
        "No kernel latency: wake-up, enqueue, dispatch and the context "
        "switch take no time unless the scenario puts time between them."),
    "limit_3": (
        "The promote time is an input: the kick of the backup replenisher "
        "and the dispatch that runs the promotion scan are not modelled."),
    "limit_4": (
        "Slice length is not modelled: the scenario ends each run itself; a "
        "run longer than the budget is charged in full. slice_us shows the "
        "slice running would set and is checked by nothing."),
    "limit_5": (
        "budget_used_us, queue_key_ns and DSQ membership are not shown; "
        "every run after a run_end needs an enqueue in the model."),
    "limit_6": (
        "cbs_enqueue_needs_resched and promote_stats_add are not called. "
        "cbs_replenish_kick is called by replenish_check only; its kick is "
        "not applied and the CPU is assumed to be an isolated CPU of this "
        "scheduler. No fault event stream exists: bpf_budget_exceed and "
        "bpf_tt_dmiss only mark where timpani.bpf.c emits the fault."),
    "limit_7": (
        "Event/Job layer: only accepted posts, done with a completed Job and "
        "deadline misses are modelled. Built in the code but not modelled: "
        "rejected posts (E_FULL when 8 Jobs of the source are not done, "
        "E_INACTIVE, E_INVAL), REVOKED, DISCARDED, CANCELLED, ABANDONED, "
        "errors of the wait call, the mit_viol counter, the MIT_VIOLATION "
        "report and the DMISS report of the CBS task. Blocking inside a Job "
        "is not modelled. MIT_RELATED and DETECTED_LATE are P2 and not built. "
        "Only a post wakes the worker here; in the code the wait call also "
        "wakes every 100 ms to look again (EVT_WAIT_RECHECK_NS), which starts "
        "an execution interval without a Job."),
    "limit_8": (
        "A deadline miss is put exactly at the deadline: the detection "
        "latency of the DeadlineMonitor (one scan every 1 ms) is not "
        "modelled."),
    "limit_9": (
        "Model time is whole microseconds, so the sub-microsecond carry of "
        "cbs_charge is always 0."),
    "limit_10": (
        "The contract values of the shipped scenarios are example values, not "
        "a deployed configuration. Every contract of a TT scenario passes the "
        "timpani-o utilization check and the FIFO admission formula of the "
        "design (P2) with L_del_max = 100 us and no other L2 task (worked out "
        "by hand; the tool checks neither). The CBS contracts of "
        "tt_late_promote and tt_rule4_window_passes have deadline_us above "
        "period_us: timpani-o takes the period as the MIT in P1 and would "
        "reject them."),
    "limit_11": (
        "A step with bpf_needs_enq_last shows a build with "
        "TIMPANI_SCX_ENQ_LAST=1 (or a CPU with another runnable task). The "
        "default-build path of that moment, an overrun with no throttle and "
        "no BUDGET_EXCEED, is never drawn, so the later promotion and done "
        "times of overrun_throttle, late_promote and arrival_during_job "
        "assume TIMPANI_SCX_ENQ_LAST=1."),
    "limit_12": (
        "One Event source per scenario: the MIT check compares each post with "
        "the post before it. The code keeps the previous arrival per source "
        "(last_arr_ns of its slot in /timpani_evt); several sources are not "
        "modelled."),
    # ------------------------------------------------------------ provenance
    "prov_header_blob": "header_blob (git blob SHA-1 of {path})",
    "prov_record_header": "record header",
    "dirty_true": "true (job_fsm.h differs from the commit)",
    "not_recorded": "not recorded",
    # ------------------------------------------------------------ tables
    "contract_task": "task",
    "contract_class": "class",
    "contract_budget_us": "budget_us",
    "contract_period_us": "period_us",
    "contract_deadline_us": "deadline_us",
    "contract_mit_us": "mit_us",
    "contract_origin": "origin",
    "col_t": "t (us)",
    "col_input": "input",
    "col_origin": "origin",
    "col_rule": "rule",
    "col_interval": "execution interval",
    "col_job": "Job in progress",
    "col_queued": "queued Jobs",
    "col_throttled": "throttled",
    "col_remaining": "remaining (us)",
    "col_window_end": "window end (us)",
    "col_step_job": "Job of the step",
    "col_deadline": "its absolute deadline (us)",
    "col_job_late": "Job late (us)",
    "col_flags": "flags",
    "col_caption": "what happened",
    # ------------------------------------------------------------ legend
    "legend_budget": "remaining budget (state after each step)",
    "legend_throttled": "throttled",
    "legend_running": "running",
    "legend_window": "CBS window boundary",
    "legend_jobq": "Job queued (Event arrived, not started)",
    "legend_jobrun": "Job in progress (started, not done)",
    "legend_jobdl": "absolute deadline of the Job",
    "legend_miss": "derived_deadline_miss at the deadline",
    "legend_late": "late completion (done after the deadline)",
    "legend_post": "Event arrival (post)",
    "legend_mit": ("derived_mit_violation: Event arrival less than the MIT "
                   "after the previous one"),
    "legend_activate": "kernel activation (execution interval starts)",
    "legend_promote": "promotion (refill)",
    "legend_norefill": "promotion scan, no refill",
    "legend_exceed": "BUDGET_EXCEED emitted (throttle episode entered)",
    # ------------------------------------------------------------ picture
    "axis_title": "time (ms, model)",
    "tip_throttled": "throttled {start}-{end} us",
    "tip_running": "running {start}-{end} us",
    "tip_window": "window boundary {t} us",
    "tip_budget": "remaining budget",
    "tip_marker": "{label} at {t} us",
    "jobs_title": "Jobs",
    "job_label": "Job {job}",
    "job_late_label": "late {late} us",
    "tip_job_queued": "Job {job} queued {start}-{end} us",
    "tip_job_running": "Job {job} in progress {start}-{end} us",
    "tip_job_deadline": "Job {job}: absolute deadline {t} us",
    "tip_job_miss": "Job {job} misses its deadline {t} us",
    "tip_job_late": "Job {job} done {late} us after its deadline",
    "mk_post": "Event {job}",
    "mk_activate_refill": "activate, refill",
    "mk_activate_carryover": "activate, CARRYOVER",
    "mk_promote": "promote",
    "mk_promote_late": "promote, late {late} us",
    "mk_promote_window_ended": "promote (window ended {late} us before)",
    "mk_no_refill": "promote, no refill",
    "mk_budget_exceed": "BUDGET_EXCEED",
    "mk_budget_exceed_enq": "BUDGET_EXCEED (ENQ_LAST=1)",
    "mk_mit": "Event {event}: {gap} us after Event {prev}{mit}",
    "mk_mit_limit": " < MIT {mit} us",
    "mk_mit_none": ", MIT not recorded",
    # ------------------------------------------------------------ captions
    "cap_post": (
        "Event {job} arrived and was accepted: Job {job} is queued (QUEUED) "
        "with absolute deadline {deadline} us (arrival + D)."),
    "cap_post_started": (
        "The worker is still on the CPU after its last done, so its wait "
        "call picks this Event up at once: Job {job} starts without a kernel "
        "activation and runs on what is left of the budget of the current "
        "window (window end {window_end} us), the boundary of DDR-008 D-04."),
    "cap_post_behind": (
        "Job {current} is in progress, so Job {job} waits in the queue "
        "(REQ-008 R2). Jobs queued: {queued}."),
    "cap_post_wakes": (
        "The worker is asleep in its wait call; this post wakes it, and the "
        "kernel activation follows."),
    "cap_post_waits": (
        "The worker is off the CPU; its wait call picks Job {job} up when it "
        "runs again."),
    "cap_mit_violation": (
        "This Event arrived {interval} after the previous one, less than the "
        "MIT of {mit}: an MIT violation (derived_mit_violation, restated from "
        "the check in timpani_evt_post, DDR-008 D-05). The Event is still "
        "accepted and gets a Job; no budget rule looks at the MIT."),
    "cap_us": "{value} us",
    "cap_refill": (
        "A kernel activation started execution interval {seq}, {when}, so "
        "the budget was refilled to {remaining} us and a new window runs to "
        "{window_end} us."),
    "cap_when_first": "with no window yet",
    "cap_when_after": "at or after the end of the previous window ({prev} us)",
    "cap_when_tol": (
        "{gap} us before the end of the open window ({prev} us), not more "
        "than CBS_ACT_TOL_US"),
    "cap_carryover_head": (
        "A kernel activation started execution interval {seq}, {gap} us "
        "before the end of the open window ({prev} us), more than "
        "CBS_ACT_TOL_US, so the budget was not refilled (CARRYOVER)"),
    "cap_carryover_empty": (
        "{head}; no budget is left, so it will be throttled at enqueue until "
        "a promotion at or after the window end ({window_end} us)."),
    "cap_carryover_left": (
        "{head} and the task runs on the {remaining} us that are left."),
    "cap_mit_kept": (
        "The Event that woke the worker arrived {interval} us after the "
        "previous one, not less than the MIT of {mit} us; the activation "
        "still got CARRYOVER because it fell inside the open window that "
        "runs to {window_end} us."),
    "cap_ready": (
        "The task was queued with budget left, so it is ready to run."),
    "cap_throttle_enter": (
        "The task was queued with no budget left, so it was throttled; the "
        "next promotion scan at or after the window end ({window_end} us) "
        "can refill it."),
    "cap_budget_exceed": (
        "A throttle episode starts here, and timpani.bpf.c emits the "
        "BUDGET_EXCEED fault at this point, once per episode "
        "(bpf_budget_exceed, restated by this tool)."),
    "cap_enq_last_run_end": (
        "Alone on its CPU this throttle needs TIMPANI_SCX_ENQ_LAST=1 (not "
        "verified on a target); see \"BUDGET_EXCEED and "
        "TIMPANI_SCX_ENQ_LAST\" above."),
    "cap_enq_last_wakeup": (
        "This throttle happens at wake-up, after the activation left no "
        "budget; it happens in the default build too."),
    "cap_throttle_stay": (
        "The task was queued again while throttled, so it stays throttled: "
        "same episode, no new BUDGET_EXCEED."),
    "cap_first_run": (
        "Execution interval {seq} started to run for the first time."),
    "cap_first_run_wait": (
        "It waited {gap} us after the activation; in the model this wait "
        "stands for load the model does not have (other tasks)."),
    "cap_job_start": (
        "The worker returned from its wait call with the Event: Job {job} "
        "starts here."),
    "cap_resume_run": "The task resumed running in execution interval {seq}.",
    "cap_job_running": "Job {job} is still in progress.",
    "cap_charge": (
        "The run ended and {charged} us were charged, leaving "
        "{remaining} us."),
    "cap_no_refill": (
        "The promotion scan looked at the throttled task before the window "
        "end at {window_end} us, so nothing changed."),
    "cap_late": "{late} us after the old window end",
    "cap_on_time": "at the old window end",
    "cap_promote": (
        "The promotion scan found the window over: the budget was refilled "
        "to {remaining} us and the task was unthrottled, {lateness}; the new "
        "window runs to {window_end} us."),
    "cap_promote_after_end": (
        "The window had already ended when the task was throttled at "
        "{throttled} us, so these {late} us are not a promotion delay. The "
        "promote time is an input; on a target an idle CPU waits for the "
        "kick of the backup replenisher (DDR-008 D-07), which is not "
        "modelled."),
    "cap_sleep": (
        "The worker blocked in its wait call with no Job queued: execution "
        "interval {seq} ended (sleep)."),
    "cap_sleep_exact": (
        "The budget was used up exactly and the task sleeps, so no throttle "
        "episode starts (DDR-008 D-04 rule 2)."),
    "cap_done": "The worker reported Job {job} done at {t} us.",
    "cap_done_early": (
        "That is before its absolute deadline {deadline} us: on time."),
    "cap_done_exact": (
        "That is exactly its absolute deadline {deadline} us: on time, "
        "because only now > t_dl is a miss."),
    "cap_done_late": (
        "That is {late} us after its absolute deadline {deadline} us: a late "
        "completion (derived_done_late). The miss was marked at the "
        "deadline and is not counted again (DDR-008 D-20 rule 5)."),
    "cap_done_next": (
        "Job {next} was queued, so the worker goes on with it at once "
        "(REQ-008 R3, consecutive Job): no activation and no new budget; "
        "Job {next} runs on "
        "what is left of the budget of the current window (window end "
        "{window_end} us), charged at the next run_end."),
    "cap_left": (
        "In the model {left} us of it are left: {remaining} us minus the "
        "{used} us run since {run_start} us, charged at the next run_end."),
    "cap_window_over": (
        "That window has already ended, but a server that is active and "
        "not throttled gets no new budget at the window end (DDR-008 D-04 "
        "rule 4)."),
    "cap_done_last": (
        "No Job is queued; the worker goes back to its wait call."),
    "cap_deadline": (
        "Generated by this tool, not a scenario input: at its absolute "
        "deadline {deadline} us Job {job} is still {state}, so it misses its "
        "deadline from then on (now > t_dl; REQ-008 §2.5, DDR-008 D-20). "
        "The miss is marked once and never cleared."),
    "cap_state_queued": "queued (not started)",
    "cap_state_running": "in progress",
    "cap_deadline_throttled": (
        "The server is throttled at this moment (derived_miss_throttled); a "
        "THROTTLED flag in the report is P2 and not built (DDR-008 D-10, "
        "D-26)."),
    "cap_deadline_not_started": (
        "The Job has not started (derived_miss_not_started); a NOT_STARTED "
        "flag in the report is P2 and not built (D-10, D-26)."),
    "cap_deadline_monitor": (
        "In the code the DeadlineMonitor of TIMPANI-N marks this miss at its "
        "next scan (one scan every 1 ms, deadline_monitor.cpp), or the "
        "worker's done marks it if it comes first; this detection latency is "
        "not modelled."),
    "cap_unknown": "Rule {rule} has no caption in this viewer.",
}
