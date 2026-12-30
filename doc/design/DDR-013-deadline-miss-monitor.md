<!--
SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
SPDX-License-Identifier: MIT
-->

# DDR-013: Deadline Miss Monitor — Design Decision Record

**Date:** 2026-12-30
**Version:** 0.3
**Status:** Draft for review. The Project Leader decided the items OI-DM-01 to OI-DM-14 (REQ-013 §11). The P1 part is implemented; the header of LLD-013 names the pull requests and what is missing. A sentence with the marker [Current] describes the code before the implementation.
**Author:** Human + AI
**Related requirements:** [REQ-013](REQ-013-deadline-miss-monitor.md), [SRS-013](SRS-013-deadline-miss-monitor.md); related sets: [REQ-008](REQ-008-event-driven-workload-support.md), [SRS-008](SRS-008-event-driven-workload-support.md), [REQ-009](REQ-009-data-driven-workload.md), [SRS-009](SRS-009-data-driven-workload.md), [REQ-011](REQ-011-runtime-table-update.md); SRS-000 REQ-FUN-008
**Related issue:** [Issue #59](https://github.com/eclipse-timpani/timpani26/issues/59)
**Related DDR:** [DDR-005](DDR-005-sched-ext-bpf-scheduler.md), [DDR-006](DDR-006-communication-architecture.md), [DDR-007](DDR-007-tt-cbs-integrated-scheduling.md), [DDR-008](DDR-008-event-driven-workload-support.md), [DDR-009](DDR-009-data-driven-workload.md), [DDR-011](DDR-011-runtime-table-update.md), [DDR-012](DDR-012-fault-management.md)
**Child documents:** [HLD-013](HLD-013-deadline-miss-monitor.md), [LLD-013](LLD-013-deadline-miss-monitor.md)

> This document records the decisions of the Deadline Miss Monitor (feature set 013). Each decision has a number **D-DM-NN** and records its phase, its rationale, the rejected alternatives and the consequences. HLD-013 and LLD-013 refer to D-DM-NN and do not argue the decisions again. Requirement tables are in REQ-013 and SRS-013. Field layouts are in LLD-013.
>
> **Markers.** **[Current]** = the code of `develop_1.0` at `a912c6b` does this; it is the code before the implementation of this set. **(approved)** = approved by the Project Leader (REQ-013 §11); it states a decision, not that the code has it. **(proposal)** = needs Project Leader approval before implementation (new shared memory object, library internals, Timer Master release path, BPF, an added public method of a TIMPANI-N class). **(candidate)** = a number that is not measured and not approved. **(open)** = left to P2 with the 009 owner (OI-DM-08).
>
> **Phases.** **P1** = basic operation: detect, count and report a deadline miss for every job class that runs in the code today. **P2** = everything else (cause, detail, reaction, bounds proven by measurement, clock steps, chain deadlines). A phase is scope, not state. This is the P1 and P2 meaning of REQ-008 §0.1 and DDR-008 D-26.
>
> **IDs and words.** IDs of this set are written in full: `REQ-013-MOD-001`, `SRS-013-FR-N-001`, `AC-013-01`, `D-DM-01`, `OI-DM-01`. An ID of another set is written with its document, for example "DDR-008 D-20". "Job" is used for TT and Event only; for 009 the word is "chain instance". "TT publication generation" is the generation word of `/timpani_ttsched`.

## 1. Context

### 1.1 What Exists Today

Each item below describes the code of `develop_1.0` at `a912c6b`. Each item carries the marker [Current], and the marker covers every sentence of the item. The items have the numbers of REQ-013 §3.1.

1. **TT judgment only at the end.** [Current] A TT deadline miss is judged only when the Job ends. `libttsched` sends a marker system call (`futex` with `TIMPANI_TT_COMPLETE_OP` and `TIMPANI_TT_COMPLETE_BITSET`, `sample-apps/src/tt_completion.h`) at the next `ttsched_wait_*()` call; there are three call sites in `sample-apps/src/libttsched.c`, including the two 009 wait functions. The BPF program `fentry/futex_wake` (`timpani-n/src/bpf/timpani.bpf.c`) compares `bpf_ktime_get_tai_ns()` with the deadline that the application passes back, and it emits a `FaultEvent` (`FAULT_DMISS`) only when the end is late. A TT Job that never ends (busy loop, blocked, crashed or exited process) is never reported.
2. **Marker and hook.** [Current] The header of the marker calls it an internal contract "to be replaced by #59". The hook needs `futex_wake` in kernel BTF, and its body runs on every `futex_wake()` in the system.
3. **TT release record.** [Current] Timer Master publishes one overwrite-only record per task in `/timpani_ttsched` (`releases[idx]` with `version`, `counter` and `deadline_ns`; `sample-apps/src/libttsched.h`, `sample-apps/src/ttsched_shm.h`). `deadline_ns` is on `CLOCK_TAI`: the planned slot start on `CLOCK_REALTIME`, plus the kernel TAI offset, plus `deadline_us` of the slot. A late Timer Master wake does not move it. Applications map the object read-only. The object is 1296 bytes and has version 2.
4. **Release counter.** [Current] Inside one TT publication generation the counter of a task goes up by one per release. At a new publication the legacy mode adds one to every counter without a release and sets the counter of a new task to 0; the Phase 0 mode sets the counter to 0 when a slot changes its owner. The slot index of a retained task is stable in both modes.
5. **Overrun.** [Current] At every `ttsched_wait_next_period()` call the library takes a fresh snapshot of its counter and waits for the next change. A release that is published while the previous Job of an ordinary TT task still runs is therefore never started. A 009 L1 Source takes a release that is already published when it calls the wait function, and the 009 wait functions take one pending dispatch token; for these tasks such a release starts late and is not skipped. A release is also not taken when it is published while the client handles a table publication: the wait returns -1 and the object is mapped again. In the legacy mode the counter step of the publication also makes a release that was not read yet stale.
6. **Two reference points.** [Current] TIMPANI-O places a TT slot so that it ends before period start + D (`timpani-o/src/global_scheduler.cpp`). TIMPANI-N publishes `t_dl` = slot start + D. The two differ when the slot does not start at the period start; D-DM-04 removes this difference.
7. **Event-driven (L2, 008).** [Current] `DeadlineMonitor` (`timpani-n/src/deadline_monitor.cpp`) is one thread with `SCHED_FIFO` 97, a period of 1 ms and `CLOCK_MONOTONIC`. Each scan applies `timpani_evt_shm_mark_missed()` to every record of every slot of `/timpani_evt` that has a name. `EvtFaultPoller` (period 100 ms; it sets no scheduling policy of its own) turns the slot counter into a DMISS report. The monitor takes only the Event object and is created only by the Event runtime, which TIMPANI-N does not start in the 011 Phase 0 mode.
8. **Data-driven (009).** [Current] Only the client library side and a sample are in the code. No file under `timpani-n/src` refers to `/timpani_data`. No interface carries a chain anchor time, a Sink end record or a declared end-to-end deadline.
9. **Report.** [Current] `FaultMonitor` counts DMISS per (workload hash, task hash). It reports when the count is greater than `current_limit` and the limit is greater than 0, once per workload through `DmissReportGate`, which TT and L2 use together. `clear_state()` clears counts, limits and the gate on every table apply. The FaultInfo message carries no Job identity, no deadline and no end time. The message from TIMPANI-N to TIMPANI-O carries the time of the report (`timestamp_ns`, set when it is sent); the message to Pullpiri has no time field.
10. **Clocks and threads.** [Current] TT release sleeps and `epoch_ns` are on `CLOCK_REALTIME`. The TT deadline and the BPF stamp are on `CLOCK_TAI`. L2 arrival and deadline are on `CLOCK_MONOTONIC`. The legacy Timer Master reads the TAI offset before every slot sleep; the Phase 0 resident thread reads it once when it starts. Timer Master runs at `SCHED_FIFO` 99, the Replenisher at 98 and `DeadlineMonitor` at 97. No TIMPANI-N thread sets its own CPU affinity.

No design document describes the as-built TT path of PR #58. DDR-008 D-20 decides expiry detection for L2 Events only (monitor thread, periodic scan, one compare-and-swap per Job). Every document keeps TT on end-time judgment in BPF.

### 1.2 What Issue #59 Asks

Issue #59 asks for a Deadline Monitor in TIMPANI-N that detects deadline expiry for every workload class: TT, event-driven and data-driven. Its proposal names an independent component with a real-time placement, without gRPC, heap allocation or blocking I/O. The component uses a common job record with a `kind` field, and `libttsched` writes the end, which replaces the marker of PR #58. Detection does not wait for the end, and MISSED is set once per Job. Chain deadlines are checked in the same loop, and misses are reported to FaultMonitor through a fixed-size queue. The issue lists five open decisions (document structure, end-to-end anchor time, wake strategy, write access of applications to shared memory, TT overrun policy) and two validation targets. A comment of 2026-11-20 records the clock decision (`CLOCK_TAI` for absolute times that are exchanged across components or nodes) with its open items. A second comment records the kernel dependency of the `fentry/futex_wake` hook of PR #58 and the checks after a kernel upgrade. §4 answers each item.

### 1.3 What Later Decisions Changed

Issue #59 was written in 2026-11. Three Project Leader decisions of 2026-12 changed the frame of its proposal.

- **DDR-008 D-25.** L2 gets its own library and its own object. `libttsched` and `/timpani_ttsched` "stay as they are and serve TT (L1) only". Effect: one common record for TT, Events and chains is no longer possible (D-DM-01), and the TT end is not written into the TT object (D-DM-06).
- **DDR-008 D-26.** P1 is detect, count and report. The miss record queue, flags, the Job record and measured bounds are P2. Effect: the queue from the monitor to FaultMonitor is P2 (D-DM-10), and the numbers of this set stay candidates.
- **DDR-008 D-27 and DDR-012 §4.3.** A deadline miss is judged per task and reported once per workload. Effect: a TT miss that the monitor finds ends in the same count and the same gate (D-DM-10).

Two more statements limit the design. DDR-011 D-P0-05 preserves the layout of the 011 object, and "the indices and job counters of retained tasks are preserved"; its tests use TIMPANI-N and `libttsched` built together. DDR-009 D-DD-P0-01 (approval pending) keeps the 011 object unchanged.

### 1.4 Why Now

- A TT Job that never ends is never reported [Current] (§1.1 item 1). This is the gap that issue #59 names.
- The marker and the hook are a transitional contract with a kernel dependency [Current] (§1.1 item 2).
- The 009 documents leave the common TT/EVT/DAG deadline policy and the chain anchor time to #59 (REQ-009 OI-DD-03, SRS-009, LLD-009 §4.4). 009 defines the end-to-end deadline only as an offline check in TIMPANI-O (REQ-009 REQ-DD-010, 009 Phase 1).
- In the 011 Phase 0 mode no `DeadlineMonitor` thread runs [Current] (§1.1 item 7). REQ-011 F-052 (Phase 2) asks that an update does not reset the fault-monitoring state of unaffected workloads; DDR-011 §10 leaves its treatment to the Project Leader; the decision for P1 is in OI-DM-09.
- DDR-008 D-25, DDR-008 D-26 and DDR-008 D-27 now fix the frame that the monitor must fit, so the decisions can be written against it.

## 2. Decision Summary

The Marker column gives the marker of the decision as a whole. A part of a decision can carry its own marker; the Status part of each decision in §3 names it. The Phase column gives the phase of the decision; a P2 requirement that §5 maps to the decision belongs to the part of the decision that the text marks as P2. The requirements and open items of each decision are in §5.

| ID | Decision in one line | Marker | Phase |
|:--|:--|:--|:-:|
| D-DM-01 | Own document set 013; the common part is a model (logical Job and verdict rule), with one deadline source per class | none; number and name (approved) | P1 |
| D-DM-02 | Verdict rule: MISSED when open at `now > t_dl` or ended with `t_end > t_dl`; once per Job | none | P1 |
| D-DM-03 | One monitor thread with a fixed list of deadline sources; periodic scan; started by TIMPANI-N in every mode | none; Phase 0 mode part and `DeadlineMonitor` constructor (approved) | P1 |
| D-DM-04 | One TT release is one Job; identity (TT publication generation, `idx`, `counter`); `t_dl` is the published `deadline_ns` | none; reference point (approved) | P1 |
| D-DM-05 | Timer Master records every release in a TT release log, private to TIMPANI-N | (approved) | P1 |
| D-DM-06 | `libttsched` writes a completion record with `t_end` into a new object; end-in-progress rule | (approved) | P1 |
| D-DM-07 | The completion record replaces the marker and the hook in the same step (option B) | (approved), option B | P1 |
| D-DM-08 | TT overrun: every release counts | (approved) | P1 |
| D-DM-09 | Each record is judged on the clock of its `t_dl`; nothing is converted | none; answer on DDR-008 D-20 (proposal) | P1 |
| D-DM-10 | Per-task counters; a reporter adds TT misses to `FaultMonitor`; existing report rule | none; (approved) for `add_dmiss`, OI-DM-03 | P1 |
| D-DM-11 | Table replacement: a Job stays with its task | none; report count of a retained workload (approved) | P1 |
| D-DM-12 | 009: an L1 Pipeline Task is a TT Task; chain deadlines are a contract only | none for the TT part; chain part (open) | P1 and P2 |
| D-DM-13 | The monitor counts what it could not judge and its own late scans | none | P1 |
| D-DM-14 | Monitor thread `SCHED_FIFO` below Timer Master and Replenisher; no blocking work in the scan path | none; placement (approved) | P1 |

## 3. Decisions

Each decision has five parts in the same order: Decision, Rationale, Alternatives rejected, Consequences, Status. "None is recorded" under Alternatives rejected means that no alternative was considered.

### D-DM-01. Dedicated Document Set; Common Model with Deadline Sources — P1

- **Decision.** The Deadline Miss Monitor gets its own document set (013). The sets 008, 009, 011 and 012 refer to it. The common part of the job classes is a model: a logical Job with an identity, an anchor time, an absolute deadline `t_dl` and at most one end, and one verdict rule (D-DM-02). The common part is not one physical record. Each class keeps its own records. A deadline source is the part of the monitor that knows where the records of one class are and how to read them: the TT deadline source, the EVT deadline source and, later, a chain deadline source. Every deadline source applies the one verdict rule to the records of its class: the TT deadline source in its scan, and the EVT deadline source through the unchanged 008 function `timpani_evt_shm_mark_missed()`.
- **Rationale.** 008 is the Event feature, so a decision for TT and chains does not belong in it. DDR-008 D-25 gives L2 its own object and keeps the TT object as it is. One model with records per class keeps the verified `/timpani_evt` layout.
- **Alternatives rejected.**
  - (a) Extend DDR-008 D-20 to TT. Reason: 008 is the Event feature.
  - (b) One common shared-memory record with a `kind` field for TT, EVT and DAG, as first proposed in issue #59. Reason: it changes the verified `/timpani_evt` layout; DDR-008 D-25 gives L2 its own object and keeps the TT object as it is.
- **Consequences.** Five documents are added: REQ-013, SRS-013, DDR-013, HLD-013, LLD-013. Existing documents need forward references (§6); no existing document is edited in this step. `/timpani_evt` and `/timpani_ttsched` keep their layouts. DDR-008 D-20 stays the decision for Events.
- **Status.** No marker on the decision. The number and the name of the set are (approved): OI-DM-01. The number 012 is taken by DDR-012.

### D-DM-02. Verdict Rule — P1

- **Decision.** `t_dl` = anchor time + D, where D is the relative deadline of the task. `t_dl` is fixed when the Job is created; a late release, a late start, preemption or throttling does not move it. A Job is MISSED when it is still open at a time `now > t_dl` (strict), or when it ended with `t_end > t_dl`. A Job that ended with `t_end <= t_dl` is not MISSED. What "ended" means is defined per class: for TT it is the end of the Job (completion); for Events it is any of the terminal states of REQ-008 §2.3, as REQ-008 §2.5 and SRS-008 FR-N-028 say. MISSED is decided once per Job, and an end that arrives after the verdict is not counted again. The verdict and the recorded end time never disagree: a Job with a recorded `t_end <= t_dl` is never counted as a miss. There are two ways to reach MISSED: expiry (the deadline passed and the Job is open: queued, running, blocked, never started, or its worker is gone) and late end (`t_end > t_dl`). Both are one deadline miss (DMISS). P1 does not tell them apart in a report; the node log counts them separately.
- **Rationale.** This is the rule of DDR-008 D-20 for Events, stated for every class. Each class brings its own meaning of "ended" and its own mechanism for consistency: for Events one compare-and-swap on the record word (DDR-008 D-20 rule 6), for TT the end-in-progress rule of D-DM-06.
- **Alternatives rejected.**
  - (a) End-time-only judgment. Reason: it cannot see a Job that never ends; DDR-008 D-20 rejected it for L2.
  - (b) Judgment inside BPF for all classes. Reason: there is no L2 deadline judgment in BPF by DDR-008 D-02 and DDR-008 D-20.
- **Consequences.** The TT judgment changes from end-time-only [Current] to this rule; the mechanism is in D-DM-05 and D-DM-06. The rule for Events does not change. The 013 Job generalizes the Job of REQ-008 §2.2 to TT. Documents that describe the TT judgment at the end of the Job need a forward reference (§6).
- **Status.** No marker. No open item.

### D-DM-03. One Monitor Thread with Deadline Sources; Periodic Scan — P1

- **Decision.** The existing `DeadlineMonitor` thread becomes the monitor core. It gets a list of deadline sources that is fixed when it starts: the TT deadline source; the EVT deadline source when the Event object exists; later a chain deadline source. No source is added to a running monitor. The core calls each source in every scan. The baseline wake strategy is the periodic scan of DDR-008 D-20, with a period of 1 ms (candidate). TIMPANI-N starts the monitor itself, so it runs in the legacy mode, in the 011 Phase 0 mode, on a node without TT and on a node without the Event object. Start order: the Event object (not in the Phase 0 mode), then the monitor, then the reporters (`EvtFaultPoller` and the TT miss reporter). Stop order: the reporters, then the monitor. After the monitor has stopped, the Event object is removed and the `magic` of the TT completion object is set to 0; the order of these two steps is not fixed by this design. The order of the reporters, the monitor and the Event object keeps the order of `EvtRuntime::stop()` today (poller, monitor, object) [Current]. The 008 rule stays: if the monitor does not start, the Event object is removed.
- **Rationale.** The monitor is created only by the Event runtime, which TIMPANI-N does not start in the 011 Phase 0 mode [Current]; so no deadline is monitored there by this thread. One thread for all classes adds no real-time thread on the non-isolated CPUs. The periodic scan is the baseline of DDR-008 D-20; a change of the wake strategy needs the target PoC of REQ-008 OI-22 first.
- **Alternatives rejected.**
  - (a) One thread per class. Reason: more real-time threads on the non-isolated CPUs, and no benefit.
  - (b) A single timer at the earliest deadline (an option of issue #59; DDR-008 F-10). Reason: it needs the REQ-008 OI-22 target PoC first; it is P2.
  - (c) Merging with the Replenisher thread. Reason: DDR-008 D-20 alternative (vi) rejected it.
- **Consequences.** `timpani-n/src/deadline_monitor.*` changes: it takes a list of sources and is started by main. The Event runtime no longer creates the monitor; the EVT deadline source reads `/timpani_evt` with the rule and the record of 008. The statements of HLD-011 and LLD-011 that no `DeadlineMonitor` runs in the Phase 0 mode become untrue (§6). Detection happens within one scan period plus the wake delay after `t_dl`; the bound of 2 ms is a candidate, and the measured and fixed bound is P2.
- **Status.** No marker on the decision. Starting the monitor thread in the 011 Phase 0 mode is (approved) and still needs a review by the 011 owner: OI-DM-03. The changed constructor of `DeadlineMonitor` (list of deadline sources) is (approved) under the same item. The scan period of 1 ms and the detection bound are candidates for the target PoC: OI-DM-06, which inherits REQ-008 OI-22.

### D-DM-04. TT Job — P1

- **Decision.** One TT release is one Job. Its identity is (TT publication generation of the release, task index `idx`, release `counter`). The counter is dense only inside one TT publication generation. The anchor time is the start of the period of the release, so `t_dl` = period start + D (approved), OI-DM-14. The monitor takes `t_dl` from the `deadline_ns` that Timer Master publishes on `CLOCK_TAI` and computes no deadline itself. TIMPANI-O sends the matching `deadline_us` (see Consequences). [Current] Timer Master publishes slot start + D.
- **Rationale.** Timer Master already publishes a counter and a deadline for each release, and a late Timer Master wake does not move the deadline [Current]; this fits the rule that `t_dl` is fixed when the Job is created. The counter alone is not an identity, because a new publication changes counters without a release [Current]. Period start + D is the deadline that TIMPANI-O admits a slot against [Current], so admission and monitoring then use one deadline.
- **Alternatives rejected.** Slot start + D as the TT deadline. Reason: when the slot does not start at the period start, a Job that ends after period start + D but before slot start + D is not seen as a miss. Example: with a period and a D of 10 ms and a slot at 8 ms, the Job has to end by 10 ms, but it would count as on time until 18 ms.
- **Consequences.** The layout of `/timpani_ttsched` does not change. TIMPANI-O sends in `deadline_us` of a slot the time from the slot start to period start + D (PR [#134](https://github.com/eclipse-timpani/timpani26/pull/134), `timpani-o/src/global_scheduler.cpp`); a CBS entry keeps the D of the task. Timer Master adds the value to the planned slot start, as before, and so publishes period start + D in the legacy mode and in the 011 Phase 0 mode. No protobuf message and no TIMPANI-N code changes for this. Two slots of one task can have different `deadline_us` values. A slot that ends exactly at period start + D has no margin, so a small delay is a miss. [Current] TIMPANI-O admits a slot against period start + D and TIMPANI-N publishes slot start + D. The model does not depend on this value.
- **Status.** No marker on the decision. The reference point of the TT deadline is period start + D (approved): OI-DM-14.

### D-DM-05. TT Release Log — P1 (approved)

- **Decision.** Timer Master records every release in a TT release log inside TIMPANI-N: per task a ring of the last `REL_LOG_DEPTH` = 16 (candidate) releases. `REL_LOG_DEPTH` is a power of two; this is needed for the position in the ring after the 32-bit wrap. The log is private memory of TIMPANI-N. It is not a shared object and not an ABI. The write is a small fixed number of wait-free stores next to the existing `ttsched_shm_publish_release()` call, in both Timer Master modes. The entry gets the same counter and deadline as the release record, and the TT publication generation of the release. There is one writer at a time per task: the resident thread in the Phase 0 mode; in the legacy mode the writers are serialized by the existing `schedule_mutex_`, with no new lock.
- **Rationale.** `releases[idx]` is overwritten by the next release and carries no TT publication generation of its own [Current]. A monitor that only reads it cannot count exactly once per release when it is late. PR #58 observed rare stalls of the TT task start of 2.9 ms (300 s run) and about 9.8 ms (60 s pilot) on the Ubuntu Raspberry Pi 5 with load on the non-isolated CPUs; the source is not attributed. A thread on these CPUs, such as the monitor, can be late by this much.
- **Alternatives rejected.**
  - (a) The monitor keeps a shadow copy of `releases[idx]`. Reason: it needs no Timer Master change, but it is inexact when the monitor stalls.
  - (b) The monitor computes releases from the table and the epoch. Reason: the release counter cannot be matched to a slot safely.
- **Consequences.** The Timer Master release path in `timpani-n/src/timer_master.cpp` gains wait-free stores in both modes and nothing else. `/timpani_ttsched` does not change. An entry that is overwritten before the verdict is counted as `unjudged` and is never a DMISS (D-DM-13). A task whose parameters the log cannot hold is "not monitorable" (D-DM-13). The Timer Master release jitter with the release log is measured in P2.
- **Status.** (approved): the addition to the Timer Master release path in both modes, OI-DM-03. The review by the 011 owner is still needed. The way `TimerMaster` gets the TT release log and the owner table (a constructor argument or one added public method) is (approved) under the same item. The depth of 16 (`REL_LOG_DEPTH`) is a candidate: OI-DM-06.

### D-DM-06. TT Completion Record — P1 (approved)

- **Decision.** `libttsched` reports the end of a TT Job by writing a completion record into a new shared memory object owned by TIMPANI-N (working name `/timpani_ttjob`), which applications map read-write. `t_end` is on `CLOCK_TAI` and is read by the library; the application code reads no clock. The write happens where the marker system call is today: at the next `ttsched_wait_*()` call. One internal helper replaces the three marker call sites. The library keeps thread-local `{index, TT publication generation, counter}` of the Job it took, saved where it saves the deadline today; in the 009 paths the counter is token + 1. No public function of `libttsched` changes. `/timpani_ttsched` keeps its layout, size, version and read-only mapping. `t_dl` is never taken from the new object; it comes from the release log. **End write guard:** the library remembers the `bind_word` it stored last (the bind word of D-DM-07) and the `instance_id` of the object header at that bind. At the end of a Job it writes the end only if the `bind_word` of its slot still equals that word and the header `instance_id` still equals that value (two loads, no system call); otherwise it writes nothing. At a bind the library stores its bind word again when the word in the slot is not its own. **End in progress:** the library first stores "end of counter c in progress" (BUSY), then executes a full memory barrier, then reads the clock, then stores `t_end` and DONE. The monitor reads its clocks at the start of the scan, then executes a full memory barrier, then loads the records. The monitor does not judge a Job whose record says BUSY; it looks again in the next scan. Both barriers are needed, because a sequentially consistent store alone does not make the store visible before a clock read on AArch64. The reasoning has three steps. If the load of the monitor does not see BUSY or DONE for counter c, the BUSY store was not yet visible when the monitor loaded. The clock read of the library comes after its store is visible. So the `t_end` of the library is not before the `now` of the monitor, and with `now > t_dl` the end is late. A Job for which the monitor sees neither BUSY nor DONE at `now > t_dl` can therefore only end with `t_end > t_dl`: the expiry verdict is always consistent with the record. A record that stays BUSY for 8 scans (candidate) is closed without verdict. A BUSY word with an older counter means "no end" for a later Job. So a writer that died in BUSY gives `unjudged` only for its own Job after the limit of 8 scans, and the later releases are `expired`, as AC-013-06 says. The three cases below use example values: `t_dl` = 10.000 ms and scans at 0.400 ms after each full millisecond.
  - Case 1, end well before `t_dl`: the library stores BUSY at 6.000 ms, reads `t_end` = 6.001 ms and stores DONE. The scan at 6.400 ms reads DONE with `t_end <= t_dl` and counts the Job as on time.
  - Case 2, end in progress at the scan: the library stores BUSY at 9.998 ms and reads `t_end` = 9.999 ms, and it is preempted before it stores DONE. The scan at 10.400 ms has `now > t_dl` and reads BUSY, so it gives no verdict. The library stores DONE at 10.700 ms. The scan at 11.400 ms reads DONE with `t_end` = 9.999 ms and counts the Job as on time. Without the rule the scan at 10.400 ms would count an expiry for a Job whose recorded end is on time.
  - Case 3, no end at the scan: the scan at 10.400 ms reads its clock (`now > t_dl`) and then reads neither BUSY nor DONE, so it counts an expiry. No BUSY store was visible at that read, and the library reads its clock only after its BUSY store is visible, so any later end has `t_end > t_dl`. An end at 12.300 ms is recorded with `t_end` = 12.300 ms and is not counted again.
- **Rationale.** The monitor must know at `t_dl` whether the Job has ended, and it needs the exact `t_end` for an end close to the deadline. The pattern follows DDR-008 D-25: an own object per class. The protocol can be tested on a host. The end-in-progress rule is the TT form of DDR-008 D-20 rule 6.
- **Alternatives rejected.**
  - (a) BPF writes the end into a memory-mapped BPF array. Reason: no library change, but it keeps the hook and its kernel dependency, adds BPF logic and cannot be tested on a host.
  - (b) Write access for applications to `/timpani_ttsched`. Reason: it changes the 011 object (DDR-011 D-P0-05, DDR-009 D-DD-P0-01).
  - (c) A ring-buffer event for every end. Reason: the reader of the ring buffer is not on the detection path and can run after the scan, so an on-time Job could look open at `t_dl`.
  - (d) Inferring the end from scheduler state. Reason: a blocked Job looks ended; this caused the false reports of issue #57.
  - (e) The compare-and-swap on a common record that issue #59 first named. Reason: it needs the common record rejected in D-DM-01; the end-in-progress rule gives the same guarantee with plain stores and memory barriers.
- **Consequences.** TIMPANI-N creates one new shared memory object; its layout is in LLD-013 and is a candidate. The depth of the completion record ring of one slot (`ring_depth`, 16, candidate) is a power of two for the same reason as `REL_LOG_DEPTH` (D-DM-05), and `ring_depth` is at least `REL_LOG_DEPTH`. A clean restart of the daemon creates a new `/timpani_ttsched` object, so TT publication generation values repeat after the restart [Current]. TIMPANI-N therefore initializes the completion object at every daemon start: `magic` 0 first, then all slots zeroed (bind words and completion records), then a new `instance_id`, then a valid `magic`. TIMPANI-N writes the object only in this start step and when it stops (`magic` 0); it writes nothing during operation. The library checks `instance_id` at every bind. With the end write guard, a client of an earlier owner of the slot, and a client that took a Job before a daemon restart, cannot write into a slot that another owner or another daemon run uses, except in the window between the guard and the stores (LLD-013 §11). Two limits stay under OI-DM-12: an end write that passes the guard before the daemon initializes the slot and stores after that initialization, and a task that waits only through the 009 wait functions, which binds again only after the application calls `ttsched_init()`. The end path inside `sample-apps/src/libttsched.c` changes; this goes beyond the "stay as they are" of DDR-008 D-25 for the library internals, which is why the decision is a proposal. One task has one worker thread; this is a precondition, as in the TT model today, and the library does not check it. With the end write guard, the statement "one slot has one writer" holds while the bind word is unchanged. Every application that maps the object can write every slot, so a wrong write by a faulty or hostile application can hide or create a miss of another task; this is the trust boundary item OI-DM-11, and REQ-008 C-09 states the same trust for `/timpani_evt`. If the object cannot be created, TIMPANI-N logs it, TT and Event operation continue, every TT task is unbound and no TT deadline is judged. The public functions of `libttsched` and the 011 object stay as they are.
- **Status.** (approved): the completion object and the library change, OI-DM-02. P1 trusts every application that maps the object (approved); protection against a wrong write by a faulty or hostile application is P2: OI-DM-11. The end-in-progress limit of 8 scans and the depth of 16 (`ring_depth`) are candidates: OI-DM-06. Two limits of a daemon restart stay, OI-DM-12: an end write that passes the guard before the daemon initializes the slot and stores after that initialization, and a task that waits only through the 009 wait functions.

### D-DM-07. The Completion Record Replaces the Marker and the Hook — P1 (approved)

- **Decision.** Option B is chosen. A TT task becomes **bound** when its client has written a bind word in the completion object. An unbound task (no process yet, or a client built with an older library) is not judged; its releases are counted (`unbound`), and TIMPANI-N logs it once. A bound task stays bound while the slot keeps its owner, also across a new TT publication, so a task that hangs is still judged after a table update.
  - Option B (chosen): with the completion record, the marker system call, `tt_completion.h` and the `fentry/futex_wake` program are removed in the same step. `libttsched` and TIMPANI-N are built and used together (precedent DDR-011 D-P0-05). The monitor is then the only judge of a TT Job. Cost of B: a BPF program is removed, which needed approval, and a client built with an older library gets no deadline judgment.
  - Option A (rejected): keep the hook and the marker for unbound clients in P1 and remove them in P2. Cost of A: two judges with a hand-over rule per Job; the kernel BTF dependency and the per-`futex_wake` cost stay; the issue #59 item "remove or replace this hook" is deferred.
- **Rationale.** With option B each TT Job has one judge and no hand-over rule. Option B removes the kernel BTF dependency and the per-`futex_wake()` cost of the hook, and it replaces the marker, which its own header marks for replacement (the marker and the hook: §1.1 item 2).
- **Alternatives rejected.** Option A. Reason: two judges per Job, and the kernel dependency of the hook stays.
- **Consequences.** With option B, `sample-apps/src/tt_completion.h` and the `fentry/futex_wake` program in `timpani-n/src/bpf/timpani.bpf.c` are removed, and the three marker call sites in `sample-apps/src/libttsched.c` call the end helper of D-DM-06. `FaultMonitor` keeps reading the BPF ring buffer for L2 BUDGET_EXCEED. The 16 TT release cases of PR #58 are run again through the new path (AC-013-16). Detection of a TT task with no bound client is P2.
- **Status.** (approved): the Project Leader chose option B, OI-DM-05. A task with no bound client, a daemon that is down and a worker that exits are P2: OI-DM-12.

### D-DM-08. TT Overrun: Every Release Counts — P1 (approved)

- **Decision.** A release whose Job has no on-time end is one miss. Under the current library behaviour a release that is published while the previous Job of an ordinary TT task still runs never starts [Current] (§1.1 item 5); it becomes MISSED at its own `t_dl`.
  - Count rule: an overrun of an ordinary TT task that ends after n later releases gives n misses for the releases that never started, plus one if the overrunning Job itself ended after its `t_dl`.
  - Consequence 1: with `t_dl` = period start + D (OI-DM-14) an overrun that ends before the next slot of the task starts gives one miss. An overrun that lasts longer gives at least two misses: the overrunning Job and the next release. It gives more when it runs past further releases. With D equal to the period and every slot of the task at its period start, every overrun gives at least two. [Current] With `t_dl` = slot start + D, D equal to the period and slots of the task at equal distances, an overrun of any length gives at least two.
  - Consequence 2: with `t_dl` = period start + D (OI-DM-14) and D not longer than the period, an on-time Job does not make the next release a miss, because `t_dl` is never after the start of the next slot of the task. TIMPANI-O rejects a longer D of a TT task only in the 011 Phase 0 mode; the legacy mode does not check it. [Current] With `t_dl` = slot start + D and D longer than the release spacing, an on-time Job can still make the next release a miss.
  - Example of one overrun: with a period and a D of 10 ms and a slot at the period start, one Job runs for 12 ms. Its release is a miss at 10 ms. The release at 10 ms never starts and is a miss at 20 ms. The release at 20 ms starts normally. One overrun gives two misses, so `max_dmiss` is chosen as a number of releases with no on-time end, and not as a number of overruns. Example of a hang: a hung task with a period of 10 ms and `max_dmiss` 10 passes the limit at about 110 ms, and the report follows within one reporter period (100 ms, candidate).
- **Rationale.** This is a counting rule under the current library behaviour. A release that never starts is an open Job at its `t_dl`, so the verdict rule of D-DM-02 applies to it. Timer Master writes the release into the release log and the application takes no part in it, so a release that an overrun suppresses is still seen.
- **Alternatives rejected.**
  - (a) Count only the overrunning Job. Reason: the releases that the overrun suppresses stay unseen, and a hang gives one miss in total and never passes a `max_dmiss` of 1 or more.
- **Consequences.** The library behaviour at an overrun does not change. The policy for an unfinished TT Job stays with DDR-007 §4.3.1 (P2). The Project Leader accepted the two consequences above. AC-013-05 states the count rule as a test.
- **Status.** (approved): the count rule and its two consequences, OI-DM-04.

### D-DM-09. Time Base — P1

- **Decision.** The monitor judges each record on the clock of its `t_dl`: TT on `CLOCK_TAI`, Events on `CLOCK_MONOTONIC`. It reads both clocks once per scan and converts nothing. **P1 precondition:** the clocks are stepped, and the kernel TAI offset is set, only before scheduling starts; after that they are slewed only. Issue #59 names the same rule. A clock step or a TAI offset change during operation can give false verdicts in P1. Detection and gating are P2, together with the Timer Master offset refresh; the Phase 0 thread reads the offset once [Current]. A nonzero TAI offset that is set before the start must give correct verdicts in P1 (AC-013-10). The table gives the relation to the clock decision recorded on issue #59 (2026-11-20), point by point.

| Point of the issue #59 clock decision | Kept / changed / deferred | Where |
|:--|:--|:--|
| 1. Absolute times that are exchanged use `CLOCK_TAI` | Kept | TT `t_dl`, TT `t_end`, chain contract (D-DM-04, D-DM-06, D-DM-12) |
| 2. Applications are not required to read `CLOCK_TAI` | Kept | The library reads it for the TT end. Event times stay on `CLOCK_MONOTONIC` inside the node; this is the proposed answer to the open item "revisit DDR-008 D-20" of the issue (proposal) |
| 3. Cached node-wide monotonic-to-TAI offset, refreshed on a clock-set notice | Deferred to P2 | P1 converts nothing. The offset is the conversion mechanism for a chain with an L2 Source (OI-DM-07) |
| 4. PR #58 uses `CLOCK_TAI` for TT deadlines | Kept | D-DM-04 |
| 5. Moving TT sleeps and TIMPANI-O epochs from `CLOCK_REALTIME` | Deferred to P2 | OI-DM-07 |

- **Rationale.** Each record already has its `t_dl` on one clock: the TT deadline on `CLOCK_TAI`, the L2 deadline on `CLOCK_MONOTONIC` [Current]. A verdict on that clock needs no conversion, so P1 needs no offset.
- **Alternatives rejected.**
  - (a) For P1, a per-scan clock pair comparison as step detector. Reason: a preemption between the two reads looks like a step; and Jobs released after the step would still carry a wrong `t_dl`.
- **Consequences.** The scan reads two clocks (D-DM-14). The TT release sleeps and `epoch_ns` stay on `CLOCK_REALTIME`. The clock rule of DDR-008 D-20 stays for Events. P2 holds the other clock items: a step or an offset change during operation, the synchronization state, the offset consistency between TIMPANI-O and the node (a protobuf field), and a fault on excessive offset.
- **Status.** No marker on the judging rule. The answer in point 2 is a (proposal). The clock items of P2 are in OI-DM-07.

### D-DM-10. Counting and Reporting — P1

- **Decision.** The monitor keeps per-task counters in private memory of TIMPANI-N. A reporter thread that is not on the detection path (period 100 ms, candidate, as in the Event path) reads the miss count of each TT task and adds the difference to the per-task DMISS count of `FaultMonitor` through one added method (`add_dmiss`). The reporter sets no scheduling policy of its own and runs below the monitor priority. The existing rule then applies unchanged: the count against `current_limit`, one DMISS report per workload through the common `DmissReportGate`, FaultType DMISS. There is no protobuf change. Expiry and late end are both DMISS. The reporter gets the identity of a slot (workload hash, task hash) from an owner table that Timer Master writes with each TT publication. Counts of an owner that has left are written to the node log and are not added. The Event path keeps `EvtFaultPoller` as built. The monitor only detects and counts; it takes no action on a workload. The report rule and the FaultAction path of Pullpiri are unchanged (REQ-011 F-010; DDR-008 D-20 rule 8 and DDR-008 D-26; DDR-008 D-23 and DDR-012 §4.4 are P2 context).
- **Rationale.** DDR-008 D-26 puts the miss record queue in P2, and the count path loses no miss: the counters hold every miss, also when the report path is down. Detection and reporting stay separate, so nothing in detection blocks. The report unit stays the one of DDR-012 §4.3 and DDR-008 D-27.
- **Alternatives rejected.**
  - (a) For P1, a fixed-size queue of miss records from the monitor to FaultMonitor (the proposal of issue #59). Reason: DDR-008 D-26 puts the miss record queue in P2; the count path loses no miss.
- **Consequences.** `timpani-n/src/fault_monitor.*` gets one added public method (`FaultMonitor::add_dmiss`); no existing public method is deleted or renamed. A TT miss reporter and an owner table are added in `timpani-n/src`; Timer Master writes the owner table in the publication step, which is not on the release path. `TimerMaster` gets the TT release log and the owner table through a constructor argument or one added public method. `FaultMonitor` keeps reading the BPF ring buffer for L2 BUDGET_EXCEED. Miss detail in the report is P2: the Job identity, and a detection time towards Pullpiri, need a protobuf change.
- **Status.** No marker on the decision. (approved) for `add_dmiss`, OI-DM-03: the added public method `FaultMonitor::add_dmiss` needed approval before implementation (repository rule on new public APIs). The same item holds the changed constructor of `DeadlineMonitor` (D-DM-03) and the hand-over of the log and the owner table to `TimerMaster` (D-DM-05). No existing public method is deleted or renamed. The reporter period of 100 ms is a candidate: OI-DM-06.

### D-DM-11. Table Replacement: a Job Stays with Its Task — P1

- **Decision.** When a new TT publication keeps the owner of a slot (same workload and task), the open Jobs of that task stay open and are judged as usual, exactly once; the bound state and the cursor of the task continue. When the slot gets another owner or is freed, and when the legacy mode removes a workload without a new publication (recovery STOP), the open Jobs of the old owner are closed without verdict and counted (`closed_by_update`). The counters of a task start again only when the `owner_epoch` of its slot changes; the owner table of D-DM-10 holds the `owner_epoch`, which goes up by one when the owner of the slot changes. A retire mark (legacy removal without a new TT publication) closes the open entries as `closed_by_update` and sets the task unbound, but does not reset the counters. In the Phase 0 mode no TT task is runnable at the switch, but a Job that is blocked, or whose worker is gone, can still be open; the same rule covers it. The report count of `FaultMonitor` follows the existing rule: it is cleared on every table apply [Current].
- **Rationale.** A Job belongs to its task, not to a table. A task that hangs is then still judged after a table update. The Jobs of a task that leaves can no longer be judged, and a Job without a verdict is never a DMISS (D-DM-13).
- **Alternatives rejected.** None is recorded.
- **Consequences.** The monitor follows the owner of each slot through the owner table of D-DM-10. Keeping the report count of a retained workload is 011 Phase 2 work (REQ-011 F-052, §1.4). In P1 the count is cleared on every apply (approved), OI-DM-09; in the Phase 0 mode the fault reset comes after the switch, so the counts from the time between the switch and the reset are cleared too [Current]. In the legacy mode an old-table thread can publish into the new TT publication generation (issue #60) [Current]; this race is inherited. Also in the legacy mode a release around a table publication may not be taken and is then counted as `expired` for a retained task (§1.1 item 5). This second limit comes from reading the code; it was not run on a target. AC-013-07 covers both Timer Master modes, with this limit in the legacy mode.
- **Status.** No marker on the decision. The report count of retained workloads across a table update is cleared in P1 (approved) and is a subject of 011 Phase 2: OI-DM-09, inherited from REQ-011 F-052. The legacy replacement race of issue #60, and the release that is not taken around a table publication in the legacy mode, are inherited as OI-DM-13 and are solved together with issue #60.

### D-DM-12. Data-Driven (009) — P1 for the TT Part, P2 for Chains

- **Decision.** The decision has four parts.
  - (a) An L1 Pipeline Task is a TT Task. Each release that Timer Master publishes for it is a TT Job, and its end goes through the same library helper as an ordinary TT Job; the 009 wait functions use the same end path [Current]. A slot at which 009 withholds the release creates no TT Job. A missing release is the `DATA_TIMEOUT` and backlog topic of 009 Phase 2, not a deadline miss of this design. The count rule of D-DM-08 is stated for ordinary TT tasks: a 009 L1 Source takes a release that is already published when it calls the wait function [Current] (§1.1 item 5), so such a release starts late and is not skipped. This part is specified here and cannot be shown on a target until the TIMPANI-N side of 009 exists.
  - (b) Chain (end-to-end) deadlines are P2 and (open, with the 009 owner). This design fixes only what a chain deadline source needs. TIMPANI-O delivers the chain identity, its Source and Sink and the relative end-to-end deadline (a protobuf field, needs approval). The node computes `t_dl` = anchor time + `D_chain`. The chain instance identity includes the TT publication generation. The Sink writes an end record with `t_end`; a terminal Sink may attach `/timpani_data` read-only (LLD-009 §2.4; SRS-009 §2, SHM Writer Trust Boundary); REQ-009 CON-DD-07 keeps the write permissions of the three objects independent. The times are on `CLOCK_TAI` when the chain crosses nodes.
  - (c) Recommendation for the anchor time (open, OI-DM-08): the anchor time of the Source Job (for an L1 Source the anchor time of its TT Job, D-DM-04; for an L2 Source the arrival), consistent with 008 (`t_arr + D`).
  - (d) This design adds no field to `/timpani_data` and changes no public 009 function. Only the internal end write of the 009 wait functions changes with D-DM-06.
- **Rationale.** Only the client library side of 009 and a sample are in the code, and no interface has a chain anchor time, a Sink end record or a declared end-to-end deadline [Current]. The 009 documents leave the common deadline policy and the chain anchor time to #59. P1 can therefore cover only the part of a chain that is a TT Job.
- **Alternatives rejected.** None is recorded. The choice of the anchor time is open.
- **Consequences.** `/timpani_data` and the public 009 functions stay as they are. A chain deadline source is added later to the list of D-DM-03. The end-to-end deadline field needs a protobuf approval, and a Sink end record needs a place that a terminal Sink can write, because a terminal Sink may attach `/timpani_data` read-only (LLD-009 §2.4). REQ-009, SRS-009 and LLD-009 need forward references (§6).
- **Status.** No marker on parts (a) and (d). Parts (b) and (c) are (open), with the 009 owner: the chain anchor time, the end-to-end deadline field, Sink write access and the relation of a withheld release to `DATA_TIMEOUT`, OI-DM-08.

### D-DM-13. Monitor Self-Check — P1

- **Decision.** The monitor counts what it could not judge (`unjudged`: a release log entry or a completion record was overwritten before the verdict, or an end stayed in progress) and its own late scans (`scan_overrun`: a scan that starts more than one period late). A lost verdict is never turned into DMISS. A TT Job that the monitor cannot judge is closed without verdict and counted in its own counter; this applies to the TT deadline source only, and closing of Event records follows SRS-008 FR-N-028 and SRS-008 FR-N-029 unchanged. A task whose parameters the release log cannot hold is logged once per TT publication as "not monitorable", and its releases are counted in `unjudged`. The check is made when a table is applied, and it has two conditions. First, `t_dl` does not decrease from one release of a task to the next. Second, D divided by the smallest release spacing of the task, plus 4 (candidate), is at most the depth of the release log (`REL_LOG_DEPTH`).
- **Rationale.** A monitor that reports false misses or silently loses misses is worse than no monitor. The Event path has no such check today [Current]; it does not count its own late scans.
- **Alternatives rejected.** None is recorded.
- **Consequences.** The node log gets the per-task counters `released`, `on_time`, `late`, `expired`, `unjudged`, `closed_by_update`, `unbound` and the monitor counters `scans`, `scan_overrun`. Export of the counters outside the node log is P2. A stalled monitor gives `unjudged`, not DMISS (AC-013-09). The Event path does not change.
- **Status.** No marker. The margin of 4 is a candidate: OI-DM-06.

### D-DM-14. Thread and Real-Time Discipline — P1

- **Decision.** The monitor thread is `SCHED_FIFO`, below Timer Master (99) and Replenisher (98): 97 (candidate), on a non-isolated CPU. In the scan path there is no heap allocation, no lock, no blocking I/O, no gRPC and no log output; the only kernel services are two clock reads per scan and the absolute sleep. The Timer Master addition is wait-free stores only. The library end write makes no blocking system call; its clock read uses the vDSO on the target kernels (precondition).
- **Rationale.** The monitor must not disturb the Timer Master release path or the Replenisher, so it runs below both. The priorities 99, 98 and 97 are those of the code today [Current]. A scan path without blocking work keeps the detection delay within one scan period plus the wake delay.
- **Alternatives rejected.** None is recorded.
- **Consequences.** The code does not enforce the non-isolated placement, because no TIMPANI-N thread sets its own CPU affinity [Current] (§1.1 item 10). `DeadlineMonitor::loop()` writes one line to the error stream when a clock read or the sleep fails, once per kind [Current]. The design moves this line out of the scan path: the loop sets a flag, and a thread outside the detection path writes the log line. The scan cost and the detection latency are measured under load on the targets in P2; the capacity of 32 TT tasks is P1. The vDSO precondition needs a clock source check on the targets.
- **Status.** No marker on the decision. The priority 97 is a candidate. The service unit enforces the non-isolated placement, and TIMPANI-N sets no thread affinity for it (approved): OI-DM-10. P1 uses the scan period, the priority and the detection bound of this set; their final values and the clock source check follow the target PoC: OI-DM-06.

## 4. Issue #59 Items and Their Answer

The table lists every item of issue #59 and of its two comments. The first word of an item names its group: Proposal, Open decision, Validation, Clock, Clock open item, PR #58.

| Item of issue #59 | Answer | Decision or ID |
|:--|:--|:--|
| Proposal: independent component | Adopted. It has its own thread: the existing `DeadlineMonitor` thread, generalized | D-DM-03 |
| Proposal: common job record with `kind` | Changed. Common model, records per class | D-DM-01 |
| Proposal: end written by `libttsched` with `t_end` and compare-and-swap; replaces the marker | Adopted with a change. Plain stores with the end-in-progress rule | D-DM-06, D-DM-07 |
| Proposal: detection on `CLOCK_MONOTONIC`, MISSED once, later end not counted again | Adopted with a change. Each record is judged on the clock of its `t_dl` | D-DM-02, D-DM-09 |
| Proposal: end-to-end chain instance ID from Source to Sink, checked in the same loop | Deferred. P2, contract only | D-DM-12 |
| Proposal: reporting through a fixed-size SPSC queue to FaultMonitor | Changed for P1. Count path; the queue is P2 | D-DM-10 |
| Proposal: placement, no gRPC, heap allocation or blocking I/O | Adopted. The service unit enforces the non-isolated placement | D-DM-14, OI-DM-10 |
| Open decision: document structure | Dedicated set 013 | D-DM-01, OI-DM-01 |
| Open decision: end-to-end anchor time | Recommendation: the anchor time of the Source Job; open with the 009 owner | D-DM-12 part (c), OI-DM-08 |
| Open decision: wake strategy | Periodic scan; a timer at the earliest deadline is P2 | D-DM-03 |
| Open decision: shared memory write access for applications | A new object, not the 011 object (DDR-008 D-03 is superseded in part by DDR-008 D-25) | D-DM-06, OI-DM-02 |
| Open decision: TT overrun policy | Every release counts | D-DM-08, OI-DM-04 |
| Validation: detection latency bound and its interaction with Timer Master release jitter under load | Mechanism in P1; measurement in P2 | REQ-013-DET-002, OI-DM-06 |
| Validation: a Job that never ends, a late end, mid-job blocking and table replacement are each reported exactly once | Acceptance criteria | AC-013-01, AC-013-02, AC-013-14, AC-013-07 |
| Clock: `CLOCK_TAI` for absolute times that are exchanged | Kept | D-DM-09 |
| Clock: applications are not required to read `CLOCK_TAI` | Kept | D-DM-09 |
| Clock: cached node-wide offset | P2 | D-DM-09, OI-DM-07 |
| Clock: PR #58 values on `CLOCK_TAI` | Kept | D-DM-04, D-DM-09 |
| Clock: moving sleeps and epochs from `CLOCK_REALTIME` | P2 | OI-DM-07 |
| Clock open item: clock steps | P1 precondition; handling is P2 | D-DM-09, OI-DM-07 |
| Clock open item: holdover and loss of synchronization | P2 | REQ-013-CLK-004 |
| Clock open item: TAI offset consistency | P2 (a protobuf field) | REQ-013-CLK-004 |
| Clock open item: revisit DDR-008 D-20 | Answered (proposal) | D-DM-09 |
| Clock open item: nonzero-TAI-offset regression case | Acceptance criterion | AC-013-10 |
| PR #58: BTF dependency of the hook | Removed with option B | D-DM-07 |
| PR #58: remove or replace the hook | Option B removes it; the Project Leader chose it | D-DM-07, OI-DM-05 |
| PR #58: after a kernel upgrade before this issue lands, check `futex_wake` in BTF and that the hook attaches, and rerun the release probe (16 cases) and the timing mode | It stays an operator step while the hook exists; the BTF check ends with option B. This set reruns the 16 cases because the end path changes (AC-013-16). The timing mode is part of the P2 measurement (OI-DM-06) | D-DM-07, OI-DM-05, AC-013-16, OI-DM-06 |

## 5. Traceability

| Decision | REQ-013 requirements | Open items |
|:--|:--|:--|
| D-DM-01 | REQ-013-MOD-001, REQ-013-MOD-005, REQ-013-EVT-001 | OI-DM-01 |
| D-DM-02 | REQ-013-MOD-002, REQ-013-MOD-003, REQ-013-MOD-004, REQ-013-DET-001, REQ-013-TT-002 | none |
| D-DM-03 | REQ-013-MOD-005, REQ-013-DET-001, REQ-013-DET-002, REQ-013-DET-004, REQ-013-DET-006, REQ-013-EVT-001, REQ-013-EVT-002 | OI-DM-03, OI-DM-06 |
| D-DM-04 | REQ-013-MOD-001, REQ-013-TT-001 | OI-DM-14 |
| D-DM-05 | REQ-013-NFR-003, REQ-013-NFR-005 | OI-DM-03, OI-DM-06 |
| D-DM-06 | REQ-013-MOD-004, REQ-013-DET-003, REQ-013-TT-002, REQ-013-TT-004, REQ-013-TT-005, REQ-013-CLK-002, REQ-013-NFR-004 | OI-DM-02, OI-DM-06, OI-DM-11, OI-DM-12 |
| D-DM-07 | REQ-013-TT-006, REQ-013-TT-007, REQ-013-TT-008 | OI-DM-05, OI-DM-12 |
| D-DM-08 | REQ-013-TT-003 | OI-DM-04 |
| D-DM-09 | REQ-013-CLK-001, REQ-013-CLK-002, REQ-013-CLK-003, REQ-013-CLK-004, REQ-013-CLK-005 | OI-DM-07 |
| D-DM-10 | REQ-013-MOD-006, REQ-013-RPT-001, REQ-013-RPT-002, REQ-013-RPT-003, REQ-013-RPT-004, REQ-013-RPT-005 | (approved) for `add_dmiss`, OI-DM-03; OI-DM-06 |
| D-DM-11 | REQ-013-RTU-001, REQ-013-RTU-002, REQ-013-RTU-003 | OI-DM-09, OI-DM-13 |
| D-DM-12 | REQ-013-CHN-001, REQ-013-CHN-002, REQ-013-CHN-003, REQ-013-CHN-004 | OI-DM-08 |
| D-DM-13 | REQ-013-DET-005, REQ-013-OBS-001, REQ-013-OBS-002 | OI-DM-06 |
| D-DM-14 | REQ-013-RPT-003, REQ-013-NFR-001, REQ-013-NFR-002, REQ-013-NFR-003, REQ-013-NFR-004, REQ-013-NFR-005 | OI-DM-06, OI-DM-10 |

Every requirement of REQ-013 and every open item OI-DM-01 to OI-DM-14 appears in at least one row. The acceptance criteria are in REQ-013 §5, and the open items are in REQ-013 §11.

## 6. Impact on Existing Documents

This is a list only. No existing document is edited in this step; version 0.3 corrects only the TT `deadline_us` in the pseudo code of DDR-004 and DDR-007 (D-DM-04). A place gets a dated note with a forward reference to this set after the decisions of 2026-12-28 (REQ-013 §11); these notes are a separate change.

| Document and place | What becomes untrue or needs a forward reference |
|:--|:--|
| DDR-008 D-02, DDR-008 D-10, SRS-008 FR-N-012, SRS-008 FR-B-020, SRS-008 FR-B-024 | The statement that the TT deadline-miss path is not changed. Forward reference |
| DDR-008 D-20, SRS-008 FR-N-027 | The DeadlineMonitor is defined for L2 Events only. Forward reference |
| SRS-008 FR-B-022 | It says that the value of the TT deadline miss is used only in the TT path. With D-DM-07 option B, BPF no longer emits this value |
| DDR-008 D-27 | Forward reference for the TT count path (D-DM-10) |
| SRS-008 NFR-003 | It says that a TT application needs no rebuild because `libttsched` and `/timpani_ttsched` are not changed. D-DM-06 changes the library internals, and D-DM-07 option B requires clients built with the new library |
| HLD-008 §5.1 and §6.1, LLD-008 §4.1 and §4.4, DDR-008 §6 (row DDR-012) | The statements that the TT DMISS path is unchanged, and the thread table of HLD-008 §5.1. Forward reference |
| STATUS-008 | The rows of the requirements named above. Forward reference |
| DDR-012 §3 and §4.2 | The TT detection path of DDR-012 §3 (BPF, at the end of the Job) becomes untrue with D-DM-07 option B. DDR-012 §4.2 describes a transition gate that is not in the code [Current] |
| SRS-000 | The text of SRS-000 REQ-FUN-008 names the fault ring buffer as the TT path. There is no row for the common monitor |
| DDR-005 and DDR-007 | The TT miss detection text predates PR #58. D-DM-08 fixes only a count rule and leaves the unfinished-TT policy of DDR-007 §4.3.1 unchanged; forward reference |
| DDR-006 §4 | The thread table does not list the monitor thread |
| HLD-011 §2 and LLD-011 §4 | They state that no `DeadlineMonitor` runs in the Phase 0 mode. This becomes untrue with D-DM-03 |
| DDR-011 and REQ-011 | DDR-011 D-P0-05 stays true for the 011 object; forward reference for the new object. REQ-011 F-052 and DDR-011 §10: the decision is inherited as OI-DM-09 |
| REQ-009 OI-DD-03, REQ-009 CON-DD-07 and LLD-009 §2.4 | REQ-009 OI-DD-03 points to #59; forward reference. A terminal Sink may attach `/timpani_data` read-only (LLD-009 §2.4; SRS-009 §2, SHM Writer Trust Boundary); REQ-009 CON-DD-07 keeps the write permissions of the three objects independent. The Sink end record of D-DM-12 part (b) touches this rule of LLD-009 §2.4; Sink write access is open (OI-DM-08) |
| SRS-009 | SRS-009 BM-DD-P0-04 tests the marker, which D-DM-07 option B removes. The open item on #59 needs a forward reference |
| LLD-009 §2.1 and §4.4 | LLD-009 §2.1 lists three objects; D-DM-06 adds one for the TT end. LLD-009 §4.4 states that TT keeps the existing `FAULT_DMISS` path and leaves the common monitor to #59 |

## 7. References

- [Issue #59](https://github.com/eclipse-timpani/timpani26/issues/59) with its comments of 2026-11-20; PR #58; issue #57; issue #60.
- 013 set: [REQ-013](REQ-013-deadline-miss-monitor.md), [SRS-013](SRS-013-deadline-miss-monitor.md), [HLD-013](HLD-013-deadline-miss-monitor.md), [LLD-013](LLD-013-deadline-miss-monitor.md).
- 008 set: [DDR-008](DDR-008-event-driven-workload-support.md) (DDR-008 D-02, DDR-008 D-03, DDR-008 D-10, DDR-008 D-20, DDR-008 D-23, DDR-008 D-25, DDR-008 D-26, DDR-008 D-27, DDR-008 F-10), [REQ-008](REQ-008-event-driven-workload-support.md) (§0.1, §2.2, §2.3, §2.5, REQ-008 C-09, REQ-008 OI-22), [SRS-008](SRS-008-event-driven-workload-support.md), [HLD-008](HLD-008-event-driven-workload-support.md) (§5.1, §6.1), [LLD-008](LLD-008-event-driven-workload-support.md) (§4.1, §4.4), [STATUS-008](STATUS-008-event-driven-workload-support.md).
- 009 set: [DDR-009](DDR-009-data-driven-workload.md) (DDR-009 D-DD-P0-01), [REQ-009](REQ-009-data-driven-workload.md), [SRS-009](SRS-009-data-driven-workload.md), [LLD-009](LLD-009-data-driven-workload.md) (§2.1, §2.4, §4.4).
- 011 set: [DDR-011](DDR-011-runtime-table-update.md) (DDR-011 D-P0-05, §10), [REQ-011](REQ-011-runtime-table-update.md) (REQ-011 F-010, REQ-011 F-052), [HLD-011](HLD-011-runtime-table-update.md), [LLD-011](LLD-011-runtime-table-update.md).
- Other: [DDR-012](DDR-012-fault-management.md) (§3, §4.2, §4.3, §4.4), [DDR-005](DDR-005-sched-ext-bpf-scheduler.md), [DDR-006](DDR-006-communication-architecture.md) (§4), [DDR-007](DDR-007-tt-cbs-integrated-scheduling.md) (§4.3.1), [SRS-000](SRS-000-timpani-system.md).
- Code read for the [Current] statements: `sample-apps/src/libttsched.c`, `sample-apps/src/libttsched.h`, `sample-apps/src/ttsched_shm.h`, `sample-apps/src/tt_completion.h`, `timpani-n/src/bpf/timpani.bpf.c`, `timpani-n/src/timer_master.cpp`, `timpani-n/src/phase0_handover.cpp`, `timpani-n/src/deadline_monitor.cpp`, `timpani-n/src/deadline_monitor.h`, `timpani-n/src/evt_runtime.cpp`, `timpani-n/src/evt_fault_poller.h`, `timpani-n/src/fault_monitor.cpp`, `timpani-n/src/fault_identity.h`, `timpani-n/src/dmiss_report_gate.h`, `timpani-n/src/main.cpp`, `timpani-o/src/global_scheduler.cpp`, `timpani-o/proto/node_control.proto`, `timpani-o/proto/schedinfo.proto`.

## Revision History

| Version | Date | Change |
|:--|:--|:--|
| 0.1 | 2026-12-25 | First draft for review: decisions D-DM-01 to D-DM-14, answer to the items of issue #59, impact list. |
| 0.2 | 2026-12-28 | Project Leader decisions on OI-DM-01 to OI-DM-14 recorded (REQ-013 §11). |
| 0.3 | 2026-12-30 | TT deadline value described as set by TIMPANI-O (period start + D, PR #134); state of the implementation updated. |
