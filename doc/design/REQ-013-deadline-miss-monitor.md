<!--
SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
SPDX-License-Identifier: MIT
-->

# REQ-013: Deadline Miss Monitor — Requirements Definition

**Date:** 2026-12-30
**Version:** 0.3
**Status:** Draft for review. The Project Leader decided the items OI-DM-01 to OI-DM-14 (REQ-013 §11). The P1 part is implemented; the header of LLD-013 names the pull requests and what is missing. A sentence with the marker [Current] describes the code before the implementation.
**Author:** Human + AI
**Related issue:** [Issue #59](https://github.com/eclipse-timpani/timpani26/issues/59)
**Related documents:** [SRS-000](SRS-000-timpani-system.md), [REQ-008](REQ-008-event-driven-workload-support.md), [SRS-008](SRS-008-event-driven-workload-support.md), [DDR-008](DDR-008-event-driven-workload-support.md), [STATUS-008](STATUS-008-event-driven-workload-support.md), [REQ-009](REQ-009-data-driven-workload.md), [SRS-009](SRS-009-data-driven-workload.md), [DDR-009](DDR-009-data-driven-workload.md), [LLD-009](LLD-009-data-driven-workload.md), [REQ-011](REQ-011-runtime-table-update.md), [DDR-011](DDR-011-runtime-table-update.md), [HLD-011](HLD-011-runtime-table-update.md), [LLD-011](LLD-011-runtime-table-update.md), [DDR-012](DDR-012-fault-management.md), [DDR-005](DDR-005-sched-ext-bpf-scheduler.md), [DDR-006](DDR-006-communication-architecture.md), [DDR-007](DDR-007-tt-cbs-integrated-scheduling.md)
**Child documents:** [SRS-013](SRS-013-deadline-miss-monitor.md) (software requirements), [DDR-013](DDR-013-deadline-miss-monitor.md) (design decisions), [HLD-013](HLD-013-deadline-miss-monitor.md) (high-level design), [LLD-013](LLD-013-deadline-miss-monitor.md) (low-level design)

> **Role of this document.** This document is the requirements definition (REQ) of feature 013, the Deadline Miss Monitor. It says what TIMPANI SHALL do to detect, count and report a deadline miss, and why. Record layouts, store orders and algorithms are not in this document: SRS-013 allocates the requirements to components, DDR-013 records the decisions, and HLD-013 and LLD-013 give the mechanism.
>
> **Keyword convention:** **SHALL** = mandatory, **SHOULD** = recommended, **MAY** = optional. **Unit convention:** every time value states its unit; a number that is not measured and not approved is marked (candidate).

## 0. Reading Guide

### 0.1 Phases

| Phase | Meaning in this document |
|:--|:--|
| **P1** | Basic operation: detect, count and report a deadline miss for every job class that runs in the code today. |
| **P1\*** | An item with a basic part in P1 and a remaining part in P2 (a bound, a measurement). The cut of each `P1*` item is in §8.1. |
| **P2** | Everything else: cause, detail, reaction, bounds proven by measurement, clock steps, chain deadlines. |

This is the P1 / P2 meaning of REQ-008 §0.1 and DDR-008 D-26. A phase is scope, not state: it says what is in scope, not what is built or shown on a target.

### 0.2 Markers

| Marker | Meaning |
|:--|:--|
| **[Current]** | The code of `develop_1.0` at `a912c6b` does this. It is the code before the implementation of this set. |
| **(proposal)** | Needs Project Leader approval before implementation (new shared memory object, library internals, Timer Master release path, BPF, an added public method of a TIMPANI-N class). |
| **(approved)** | Approved by the Project Leader (§11). The marker states a decision, not that the code has it. |
| **(candidate)** | A number that is not measured and not approved. |
| **(open)** | Left to P2 with the 009 owner (OI-DM-08). |

A sentence about TIMPANI code that does not carry the marker [Current] describes the design.

### 0.3 ID and Word Rules

- Requirement IDs of this document are `REQ-013-<GRP>-NNN` with the groups MOD, DET, TT, EVT, CHN, CLK, RPT, RTU, NFR and OBS. Acceptance criteria are `AC-013-NN`, open items are `OI-DM-NN`, and decisions of DDR-013 are `D-DM-NN`. An ID is always written in full and is never renumbered.
- An ID of another document set is always written with its document, for example "DDR-008 D-20", "REQ-008 OI-22", "REQ-011 F-052".
- "Job" is used for TT and Event only. The Job of this document generalizes the Job of REQ-008 §2.2 to TT. For 009 the word is "chain instance".
- "TT deadline source", "EVT deadline source" and "chain deadline source" name the parts of the monitor that read the records of one class.
- "TT publication generation" is the generation word of `/timpani_ttsched`; "registration generation (`gen`)" is the term of 008. A rule never uses the word "generation" alone.
- "Timer Master" is the component, and `TimerMaster` is only a code name. Other fixed names are TIMPANI-N, TIMPANI-O, DeadlineMonitor and FaultMonitor.

## 1. Purpose and Scope

TIMPANI detects a deadline miss only in part [Current] (§3.1). This document defines the requirements for one Deadline Miss Monitor in TIMPANI-N that detects, counts and reports a deadline miss (DMISS) for every job class, on one common model (§2). It is the requirement baseline for issue #59. The nearest system requirements are SRS-000 REQ-FUN-008 and SRS-000 REQ-FUN-014. SRS-000 has no row for the common monitor yet, so the requirements of §4 name a decision of DDR-013 or an existing document as their basis; the missing row is in the impact list (DDR-013 §6).

### 1.1 In Scope

- The common model: Job, anchor time, absolute deadline `t_dl`, end, verdict rule and deadline sources (§2).
- TT (L1): each TT release is a Job; expiry and late end are detected, counted and reported; a Job that never ends is detected at `t_dl`.
- Event-driven (L2, 008): monitoring keeps the rule and the record of 008; the same monitor thread scans the Event records.
- Data-driven (009): an L1 Pipeline Task is monitored as a TT task in P1; the inputs that a chain deadline source needs are stated for P2.
- The time base of the verdict, counting and reporting through the existing DMISS rule, behaviour across a table update (011), and counters by which the monitor shows what it judged and what it could not judge.

### 1.2 Out of Scope

| Item | Reason / handling |
|:--|:--|
| Cause of a miss, reaction and recovery | The monitor only detects and counts. Cause and reaction are P2 context of DDR-008 D-23 and DDR-012 §4.4. |
| Policy for an unfinished TT Job (stop, skip, continue) | It stays with DDR-007 §4.3.1 (P2). This document fixes only a counting rule (REQ-013-TT-003). |
| Redefinition of the TT deadline | Timer Master publishes `deadline_ns` for each release [Current]. This design takes that value as `t_dl`. Its reference point is the period start (approved), OI-DM-14; TIMPANI-O sets the value (SRS-013-FR-O-001), and TIMPANI-N computes no deadline of its own. |
| A missing release of an L1 Pipeline Task | It is the `DATA_TIMEOUT` and backlog topic of 009 Phase 2, not a deadline miss of this design. |
| CBS budget enforcement, BUDGET_EXCEED, MIT violation | They belong to 008 and are unchanged. |
| A protobuf change, a change of the 011 object, of a public function or of a 009 object | Excluded in P1 by the constraints of §6. |

## 2. Terms and Model

This section is the common model for all job classes. It does not depend on a record or a mechanism. The terms of REQ-008 §2 keep their meaning.

### 2.1 Terms

| Term | Definition |
|:--|:--|
| **Job** | One unit of work with one deadline. For TT it is one TT release. For Events it is the Job of REQ-008 §2.2 (one accepted Event). |
| **Chain instance** | One run of a 009 Pipeline from its Source to its Sink. The word "Job" is not used for it. |
| **Anchor time** | The time from which the deadline of a Job is counted. |
| **Absolute deadline `t_dl`** | `t_dl` = anchor time + D, where D is the relative deadline of the task. |
| **End, end time `t_end`** | The event that closes a Job, and its time. A Job has at most one end. What "ended" means is defined per class (§2.2). |
| **MISSED, deadline miss (DMISS)** | MISSED is the verdict that a Job did not meet its deadline (§2.2). A deadline miss (DMISS) is one MISSED Job, as it is counted and reported. |
| **Closed without verdict** | The result for a TT Job that the monitor cannot judge. It has its own counter and is never reported as DMISS (§2.3). |
| **Deadline source** | The part of the monitor that knows where the records of one class are and how to read them, and that applies the verdict rule to them: TT deadline source, EVT deadline source, chain deadline source. |
| **Monitor core** | The part of the monitor that runs the periodic scan and calls each deadline source in every scan. |
| **TT publication generation** | The generation word of `/timpani_ttsched`. It changes with each publication of a TT table [Current]. |

### 2.2 Common Model

- **Job.** Each Job has an identity, an anchor time, an absolute deadline `t_dl` = anchor time + D, and at most one end with an end time `t_end`.
- **Fixed deadline.** `t_dl` is fixed when the Job is created. A late release, a late start, preemption or throttling does not move it.
- **Verdict rule.** A Job is MISSED when it is still open at a time `now > t_dl` (strict), or when it ended with `t_end > t_dl`. A Job that ended with `t_end <= t_dl` is not MISSED.
- **Meaning of "ended".** For TT it is the end of the Job (completion). For Events it is any of the terminal states of REQ-008 §2.3, as REQ-008 §2.5 and SRS-008 FR-N-028 say.
- **Consistency.** The verdict and the recorded end time never disagree: a Job with a recorded `t_end <= t_dl` is never counted as a miss. Each class has its own mechanism for this (Events: DDR-008 D-20 rule 6; TT: D-DM-06).
- **Once.** MISSED is decided once per Job. An end that arrives after the verdict is not counted again.
- **Two ways to reach MISSED.** Expiry: the deadline passed and the Job is open (queued, running, blocked, never started, or its worker is gone). Late end: `t_end > t_dl`. Both are one deadline miss (DMISS). P1 does not tell them apart in a report; the node log counts them separately.
- **Detect and count only.** The monitor takes no action on a workload. The report rule and the FaultAction path of Pullpiri are unchanged (REQ-011 F-010; DDR-008 D-20 rule 8 and DDR-008 D-26; DDR-008 D-23 and DDR-012 §4.4 are P2 context).

### 2.3 Deadline Sources

The monitor core calls each deadline source in every scan. Each deadline source applies the verdict rule of §2.2 to the records of its class. The common part of the classes is this model, not one physical record (D-DM-01).

| Deadline source | Job | Anchor time | Clock of `t_dl` | Records | Phase |
|:--|:--|:--|:--|:--|:--|
| TT | one TT release | the start of the period of the release (approved), OI-DM-14 ([Current]: planned slot start) | `CLOCK_TAI` | new: TT release log + TT completion object | P1 (approved) |
| EVT | one accepted Event (008) | arrival `t_arr` | `CLOCK_MONOTONIC` | `/timpani_evt` [Current] | P1, as built |
| Chain | one chain instance (009) | (open) | `CLOCK_TAI` when the chain crosses nodes | not defined by 009 yet | P2, contract only |

The identity of a TT Job is (TT publication generation of the release, task index, release counter) (D-DM-04). The identity of an Event Job is the `(gen, seq)` of REQ-008 §2.2.

Closed without verdict applies to the TT deadline source only. A TT Job that the monitor cannot judge (a record was overwritten before the verdict, the end stayed "in progress", or the task was removed by a table update) is counted in its own counter and is never reported as DMISS. Closing of Event records follows SRS-008 FR-N-028 and SRS-008 FR-N-029 unchanged.

## 3. Current State and Problem

### 3.1 Code Facts

The items below describe the code of `develop_1.0` at `a912c6b`. Each item carries the marker [Current], and the marker covers every sentence of the item.

1. **TT judgment only at the end.** [Current] A TT deadline miss is judged only when the Job ends. `libttsched` sends a marker system call (`futex` with `TIMPANI_TT_COMPLETE_OP` and `TIMPANI_TT_COMPLETE_BITSET`, `sample-apps/src/tt_completion.h`) at the next `ttsched_wait_*()` call; there are three call sites in `sample-apps/src/libttsched.c`, including the two 009 wait functions. The BPF program `fentry/futex_wake` (`timpani-n/src/bpf/timpani.bpf.c`) compares `bpf_ktime_get_tai_ns()` with the deadline that the application passes back, and emits a `FaultEvent` (`FAULT_DMISS`) only when the end is late. A TT Job that never ends (busy loop, blocked, crashed or exited process) is never reported.
2. **Marker and hook.** [Current] The header of the marker calls it an internal contract "to be replaced by #59". The hook needs `futex_wake` in kernel BTF, and its body runs on every `futex_wake()` in the system.
3. **TT release record.** [Current] Timer Master publishes one overwrite-only record per task in `/timpani_ttsched` (`releases[idx]`: `version`, `counter`, `deadline_ns`; `sample-apps/src/libttsched.h`, `sample-apps/src/ttsched_shm.h`). `deadline_ns` is `CLOCK_TAI`: planned slot start (`CLOCK_REALTIME`) plus the kernel TAI offset plus `deadline_us` of the slot (`timpani-n/src/timer_master.cpp`). A late Timer Master wake does not move it. `libttsched` maps the object read-only. The object is 1296 bytes, version 2.
4. **Release counter.** [Current] Inside one TT publication generation the counter of a task goes up by one per release. At a new publication the legacy mode adds one to every counter without a release and sets the counter of a new task to 0; the Phase 0 mode sets the counter to 0 when a slot changes its owner. The slot index of a retained task is stable in both modes.
5. **Overrun.** [Current] At every `ttsched_wait_next_period()` call the library takes a fresh snapshot of its counter and waits for the next change. A release that is published while the previous Job of an ordinary TT task still runs is therefore never started; the library waits for the next release after its wait call. A 009 L1 Source takes a release that is already published when it calls the wait function, and the 009 wait functions take one pending dispatch token; for these tasks such a release starts late and is not skipped. A release is also not taken when it is published while the client handles a table publication: the wait returns -1 and the object is mapped again. In the legacy mode the counter step of the publication also makes a release that was not read yet stale.
6. **Two reference points.** [Current] TIMPANI-O places a TT slot so that it ends before period start + D (`timpani-o/src/global_scheduler.cpp`); TIMPANI-N publishes `t_dl` = slot start + D. The two differ when the slot does not start at the period start; D-DM-04 removes this difference.
7. **Event-driven (L2, 008).** [Current] `DeadlineMonitor` (`timpani-n/src/deadline_monitor.cpp`) is one thread, `SCHED_FIFO` 97, period 1 ms, `CLOCK_MONOTONIC`. Each scan applies `timpani_evt_shm_mark_missed()` to every record of every slot of `/timpani_evt` that has a name. The loop of the monitor writes one line to the error stream when a clock read or the sleep fails, once per kind. `EvtFaultPoller` (period 100 ms; it sets no scheduling policy of its own) turns the slot counter into a DMISS report. The monitor takes only the Event object and is created only by the Event runtime, which TIMPANI-N does not start in the 011 Phase 0 mode (`timpani-n/src/main.cpp`).
8. **Data-driven (009).** [Current] Only the client library side and a sample are in the code (`sample-apps/src`). No file under `timpani-n/src` refers to `/timpani_data`. No interface carries a chain anchor time, a Sink end record or a declared end-to-end deadline.
9. **Report.** [Current] `FaultMonitor` (`timpani-n/src/fault_monitor.cpp`) counts DMISS per (workload hash, task hash). It reports when the count is greater than `current_limit` and the limit is greater than 0, once per workload through `DmissReportGate`, which TT and L2 use together. `clear_state()` clears counts, limits and the gate on every table apply. The FaultInfo message carries no Job identity, no deadline and no end time. The message from TIMPANI-N to TIMPANI-O carries the time of the report (`timestamp_ns`, set when it is sent); the message to Pullpiri has no time field.
10. **Clocks and threads.** [Current] TT release sleeps and `epoch_ns` are `CLOCK_REALTIME`; the TT deadline and the BPF stamp are `CLOCK_TAI`; L2 arrival and deadline are `CLOCK_MONOTONIC`. The legacy Timer Master reads the TAI offset before every slot sleep; the Phase 0 resident thread reads it once when it starts. The Timer Master threads set `SCHED_FIFO` 99, the Replenisher 98 and the DeadlineMonitor 97. No TIMPANI-N thread sets its own CPU affinity.

### 3.2 Document Facts

- DDR-008 D-20 decides expiry detection for L2 Events (monitor thread, periodic scan, one compare-and-swap per Job). Every document keeps TT on end-time judgment in BPF. No document describes the as-built TT path of PR #58.
- DDR-008 D-25 gives L2 its own library and its own object; `libttsched` and `/timpani_ttsched` "stay as they are and serve TT (L1) only". DDR-008 D-26 sets P1 to detect, count and report; the miss record queue, flags, Job record and measured bounds are P2. DDR-008 D-27 and DDR-012 §4.3 give the DMISS report unit.
- DDR-011 D-P0-05 preserves the 011 object layout and the indices and job counters of retained tasks; its tests use TIMPANI-N and `libttsched` built together. REQ-011 F-052 (011 Phase 2) says that an update shall not reset the fault-monitoring state of unaffected workloads; DDR-011 §10 leaves the treatment to the Project Leader; the decision for P1 is in OI-DM-09.
- The 009 documents leave the common TT/EVT/DAG deadline policy and the chain anchor time to issue #59 (REQ-009 OI-DD-03, SRS-009, LLD-009 §4.4). 009 defines the end-to-end deadline only as an offline check in TIMPANI-O (REQ-009 REQ-DD-010, 009 Phase 1). DDR-009 D-DD-P0-01 (approval pending) keeps the 011 object unchanged.
- A decision recorded on issue #59 (2026-11-20): absolute times exchanged across components or nodes use `CLOCK_TAI`; applications are not required to read `CLOCK_TAI`; a cached node-wide monotonic-to-TAI offset is the conversion mechanism.

### 3.3 Problem

- A TT Job that never ends is never reported [Current] (§3.1 item 1). A hang, a block or a crash of an L1 task is the main case that a deadline monitor is needed for.
- A release of an ordinary TT task that never starts has no end, so a judgment at the end never sees it [Current] (§3.1 items 1 and 5).
- The TT judgment depends on a kernel hook and on a marker that its own header marks for replacement [Current] (§3.1 item 2).
- TT and Events are judged by two paths with different rules, and in the 011 Phase 0 mode no monitor thread runs [Current] (§3.1 items 1 and 7). No common model exists, and no document describes the TT path (§3.2).
- No code on the node monitors a deadline for 009 [Current] (§3.1 item 8). The 009 documents wait for this design (§3.2).

## 4. Requirements

> Notation: **Phase** is P1, `P1*` or P2 (§0.1); the cut of each `P1*` item is in §8.1. **Basis** names the decision of DDR-013 (`D-DM-NN`) or the existing document that the requirement comes from. The markers are those of §0.2. The acceptance criteria of §5 name the requirements that they cover.

### 4.1 Model (MOD)

| ID | Requirement | Phase | Basis |
|:--|:--|:--|:--|
| **REQ-013-MOD-001** | Every unit of work that the monitor judges SHALL be a Job with an identity, an anchor time, an absolute deadline `t_dl` = anchor time + D, and at most one end with an end time `t_end`. | P1 | D-DM-01, D-DM-04; REQ-008 §2.2 |
| **REQ-013-MOD-002** | `t_dl` SHALL be fixed when the Job is created. A late release, a late start, preemption or throttling SHALL NOT move it. | P1 | D-DM-02; DDR-008 D-20 |
| **REQ-013-MOD-003** | A Job SHALL be MISSED when it is still open at a time `now > t_dl` (strict), or when it ended with `t_end > t_dl`; a Job that ended with `t_end <= t_dl` SHALL NOT be MISSED. "Ended" has the class-specific meaning of §2.2. | P1 | D-DM-02 |
| **REQ-013-MOD-004** | MISSED SHALL be decided once per Job, and an end that arrives after the verdict SHALL NOT be counted again. The verdict and the recorded end time SHALL never disagree: a Job with a recorded `t_end <= t_dl` is never counted as a miss. | P1 | D-DM-02, D-DM-06; DDR-008 D-20 rule 6 |
| **REQ-013-MOD-005** | Each job class SHALL have its own deadline source; every deadline source SHALL apply the verdict rule of REQ-013-MOD-003. | P1 | D-DM-01, D-DM-03 |
| **REQ-013-MOD-006** | The monitor SHALL only detect and count. It SHALL NOT take an action on a workload. | P1 | D-DM-10; REQ-011 F-010; DDR-008 D-20 rule 8 |

### 4.2 Detection (DET)

| ID | Requirement | Phase | Basis |
|:--|:--|:--|:--|
| **REQ-013-DET-001** | The monitor SHALL detect expiry without waiting for the end of the Job. This holds for a Job that is queued, running or blocked, and for a Job that never ends. | P1 | D-DM-02, D-DM-03 |
| **REQ-013-DET-002** | The monitor SHALL detect expiry within one scan period plus the wake delay of the monitor thread after `t_dl`. The bound is 2 ms (candidate). | P1* | D-DM-03; OI-DM-06 |
| **REQ-013-DET-003** | A late end SHALL be judged with the end time stamp `t_end`, not with the granularity of the scan. | P1 | D-DM-06 |
| **REQ-013-DET-004** | The monitor SHALL run in every mode and node configuration of TIMPANI-N: in the legacy mode, in the 011 Phase 0 mode, on a node without TT and on a node without the Event object. The monitor thread in the 011 Phase 0 mode is (approved), OI-DM-03. | P1 | D-DM-03 |
| **REQ-013-DET-005** | A Job that the monitor cannot judge SHALL be closed without verdict and counted. It SHALL NOT be reported as DMISS. | P1 | D-DM-13 |
| **REQ-013-DET-006** | A wake strategy other than the periodic scan (a timer at the earliest deadline) SHALL be introduced only after the target PoC of REQ-008 OI-22 and a design review. P1 uses the periodic scan. | P2 | D-DM-03; DDR-008 D-20 |

### 4.3 TT Jobs (TT)

| ID | Requirement | Phase | Basis |
|:--|:--|:--|:--|
| **REQ-013-TT-001** | Each TT release SHALL be one Job. | P1 | D-DM-04 |
| **REQ-013-TT-002** | A TT Job that never ends SHALL be MISSED at `t_dl`. | P1 | D-DM-02, D-DM-06 |
| **REQ-013-TT-003** | A TT release that never starts because the previous Job of the task overruns SHALL be MISSED at its own `t_dl`. The count rule for an overrun is (approved), OI-DM-04. | P1 | D-DM-08 |
| **REQ-013-TT-004** | `libttsched` SHALL report the end of a TT Job at job end. No public function of `libttsched` SHALL be added or changed for this; the change inside the library is (approved), OI-DM-02. | P1 (approved) | D-DM-06 |
| **REQ-013-TT-005** | The layout, the size, the version and the read-only mapping of `/timpani_ttsched` SHALL stay unchanged. | P1 | D-DM-06; DDR-011 D-P0-05; DDR-009 D-DD-P0-01 |
| **REQ-013-TT-006** | Each TT Job SHALL have at most one judge. A TT Job without a judge SHALL be counted. | P1 | D-DM-07 |
| **REQ-013-TT-007** | The `fentry/futex_wake` program and the marker system call SHALL be removed in the same step in which the completion record is introduced. The Project Leader chose this and not keeping them for P1, OI-DM-05. | P1 (approved) | D-DM-07 option B |
| **REQ-013-TT-008** | TIMPANI-N SHALL detect a TT task that has no bound client. | P2 | D-DM-07; OI-DM-12 |

### 4.4 Event Jobs (EVT)

| ID | Requirement | Phase | Basis |
|:--|:--|:--|:--|
| **REQ-013-EVT-001** | Event deadline monitoring SHALL keep the rule and the record of 008. | P1 | D-DM-01, D-DM-03; DDR-008 D-20; DDR-008 D-25 |
| **REQ-013-EVT-002** | The same monitor thread SHALL scan the Event records. | P1 | D-DM-03 |

### 4.5 Data-Driven Chains (CHN)

| ID | Requirement | Phase | Basis |
|:--|:--|:--|:--|
| **REQ-013-CHN-001** | Each release that Timer Master publishes for an L1 Pipeline Task SHALL be monitored as a TT Job. This is specified in P1; it can be shown on a target only after the TIMPANI-N side of 009 exists. | P1 | D-DM-12 part (a) |
| **REQ-013-CHN-002** | The end-to-end deadline of a chain SHALL be monitored through a chain deadline source. This is (open) with the 009 owner, OI-DM-08. | P2 (open) | D-DM-12 part (b) |
| **REQ-013-CHN-003** | A chain deadline source SHALL get these inputs from TIMPANI-O: the chain identity, its Source and Sink, and the relative end-to-end deadline (a protobuf field, needs approval). It SHALL also get a chain instance identity that includes the TT publication generation, an end record with `t_end` at the Sink, and `CLOCK_TAI` when the chain crosses nodes. The anchor time is (open) with the 009 owner, OI-DM-08. | P2 (open) | D-DM-12 part (b), D-DM-12 part (c) |
| **REQ-013-CHN-004** | This feature SHALL NOT add a field to `/timpani_data` and SHALL NOT change a public 009 function. | P1 | D-DM-12 part (d) |

### 4.6 Time Base (CLK)

| ID | Requirement | Phase | Basis |
|:--|:--|:--|:--|
| **REQ-013-CLK-001** | Each record SHALL be judged on the clock of its `t_dl`. | P1 | D-DM-09 |
| **REQ-013-CLK-002** | TT Jobs SHALL be judged on `CLOCK_TAI` and Event Jobs on `CLOCK_MONOTONIC`. Application code SHALL NOT be required to read `CLOCK_TAI`. | P1 | D-DM-06, D-DM-09; issue #59 decision of 2026-11-20 |
| **REQ-013-CLK-003** | A clock step or a change of the kernel TAI offset during operation SHALL NOT give a false verdict. | P2 | D-DM-09; OI-DM-07 |
| **REQ-013-CLK-004** | TIMPANI SHALL take the synchronization state and the consistency of the offset between TIMPANI-O and the node into account, and SHALL raise a fault on an excessive offset. | P2 | D-DM-09; OI-DM-07 |
| **REQ-013-CLK-005** | Verdicts SHALL be correct with a nonzero kernel TAI offset that is set before scheduling starts. | P1 | D-DM-09 |

### 4.7 Counting and Reporting (RPT)

| ID | Requirement | Phase | Basis |
|:--|:--|:--|:--|
| **REQ-013-RPT-001** | A deadline miss SHALL be counted per task. The report rule of DDR-012 §4.3 and DDR-008 D-27 SHALL apply unchanged. | P1 | D-DM-10 |
| **REQ-013-RPT-002** | Expiry and late end SHALL both be reported as DMISS. P1 SHALL NOT change a protobuf message. | P1 | D-DM-10 |
| **REQ-013-RPT-003** | Detection and reporting SHALL be separate. Nothing in detection SHALL block. | P1 | D-DM-10, D-DM-14; DDR-008 D-20 rule 10 |
| **REQ-013-RPT-004** | The report SHALL carry miss detail (which Job, detection time). The Job identity, and a detection time towards Pullpiri, need a protobuf change. | P2 | D-DM-10 |
| **REQ-013-RPT-005** | Every miss SHALL be counted, also when the report path is down. | P1 | D-DM-10 |

### 4.8 Table Update (RTU)

| ID | Requirement | Phase | Basis |
|:--|:--|:--|:--|
| **REQ-013-RTU-001** | When a table update keeps a task, the open Jobs of that task SHALL be judged as usual, exactly once. | P1 | D-DM-11 |
| **REQ-013-RTU-002** | When a table update removes a task or gives its slot to another task, the open Jobs of that task SHALL be closed without verdict and counted. | P1 | D-DM-11 |
| **REQ-013-RTU-003** | The report count of a retained workload across a table update SHALL follow REQ-011 F-052 (011 Phase 2). In P1 the count is cleared on every table apply, as today [Current] (approved), OI-DM-09. | P2 | D-DM-11; REQ-011 F-052 |

### 4.9 Non-Functional Requirements (NFR)

| ID | Requirement | Phase | Basis |
|:--|:--|:--|:--|
| **REQ-013-NFR-001** | The scan path of the monitor SHALL NOT contain heap allocation, a lock, blocking I/O, gRPC or log output. | P1 | D-DM-14; DDR-006 §4 |
| **REQ-013-NFR-002** | The monitor thread SHALL be `SCHED_FIFO` with a priority below Timer Master and Replenisher, and SHALL run on a non-isolated CPU. The service unit enforces the placement (approved), OI-DM-10. | P1 | D-DM-14 |
| **REQ-013-NFR-003** | The release path of Timer Master SHALL gain wait-free stores only. The addition is (approved), OI-DM-03. | P1 (approved) | D-DM-05, D-DM-14 |
| **REQ-013-NFR-004** | The end write of the library SHALL NOT make a blocking system call. | P1 | D-DM-06, D-DM-14 |
| **REQ-013-NFR-005** | The monitor SHALL cover 32 TT tasks, and the cost of one scan SHALL be bounded. | P1* | D-DM-05, D-DM-14; `TIMPANI_MAX_TASKS` = 32 [Current]; OI-DM-06 |

### 4.10 Observability (OBS)

| ID | Requirement | Phase | Basis |
|:--|:--|:--|:--|
| **REQ-013-OBS-001** | TIMPANI-N SHALL write to the node log the per-task counters `released`, `on_time`, `late`, `expired`, `unjudged`, `closed_by_update` and `unbound`, and the monitor counters `scans` and `scan_overrun`. | P1 | D-DM-13 |
| **REQ-013-OBS-002** | The counters SHALL be exported outside the node log. | P2 | D-DM-13 |

## 5. Acceptance Criteria

### 5.1 Criteria

"Where shown" says where a criterion is to be shown: in a host test, on a target, or both. It is a plan, not a result.

| ID | Criterion | Covers | Phase | Where shown (host test / target) |
|:--|:--|:--|:--|:--|
| **AC-013-01** | An ordinary TT Job that never ends (busy loop, blocked) gives one miss per release. One DMISS report per workload is sent when the count passes `max_dmiss`. | REQ-013-TT-001, REQ-013-TT-002, REQ-013-DET-001, REQ-013-RPT-001, REQ-013-RPT-002 | P1 | host test, target |
| **AC-013-02** | An end after `t_dl` gives exactly one miss. | REQ-013-MOD-003, REQ-013-DET-003, REQ-013-TT-004 | P1 | host test, target |
| **AC-013-03** | An end that arrives after the expiry verdict is not counted again. | REQ-013-MOD-004 | P1 | host test |
| **AC-013-04** | Jobs that end on time give zero misses, including ends close to `t_dl`. | REQ-013-MOD-003, REQ-013-MOD-004, REQ-013-DET-003 | P1 | host test, target |
| **AC-013-05** | An overrun of an ordinary TT task that ends after n later releases gives n misses for the releases that never started, plus one if the overrunning Job ended after its `t_dl`. The count rule is (approved), OI-DM-04. | REQ-013-TT-003 | P1 | host test, target |
| **AC-013-06** | A killed TT process gives one miss per release after the kill. | REQ-013-TT-002, REQ-013-DET-001 | P1 | target |
| **AC-013-07** | A table update that keeps a task: a miss of a Job that is open across the update is counted exactly once. A table update that removes a task: its open Jobs appear in `closed_by_update` and give no DMISS. Both hold in both Timer Master modes. Limit in the legacy mode (OI-DM-13): a release around a table publication may not be taken and is then counted as `expired` for a retained task. | REQ-013-RTU-001, REQ-013-RTU-002, REQ-013-DET-005 | P1 | host test, target |
| **AC-013-08** | A TT task with no bound client is not judged; its releases appear in `unbound`; no miss is reported for it. | REQ-013-TT-006, REQ-013-OBS-001 | P1 | host test, target |
| **AC-013-09** | A stalled monitor gives `unjudged`, not DMISS. | REQ-013-DET-005, REQ-013-OBS-001 | P1 | host test |
| **AC-013-10** | With a kernel TAI offset of 37 s set before the start, AC-013-01 to AC-013-04 hold. | REQ-013-CLK-001, REQ-013-CLK-002, REQ-013-CLK-005 | P1 | target |
| **AC-013-11** | The 008 acceptance criteria for Event deadline misses still hold (REQ-008 AC-008-04 and REQ-008 AC-008-14, P1 part). | REQ-013-EVT-001, REQ-013-EVT-002 | P1 | host test, target |
| **AC-013-12** | TT deadline misses are detected, counted and reported in the 011 Phase 0 mode. | REQ-013-DET-004 | P1 | target |
| **AC-013-13** | The scan path makes no system call other than the clock reads and the sleep. | REQ-013-NFR-001, REQ-013-RPT-003 | P1 | host test, target |
| **AC-013-14** | A Job that blocks in the middle is MISSED at `t_dl`. | REQ-013-DET-001, REQ-013-TT-002 | P1 | host test, target |
| **AC-013-15** | An end in progress at the scan is not judged in that scan. A Job with a recorded `t_end <= t_dl` is never counted as a miss. | REQ-013-MOD-004 | P1 | host test |
| **AC-013-16** | The 16 TT release cases of PR #58 give the same verdicts through the new path. The `tai-offset` case is run with the kernel TAI offset set before TIMPANI-N starts (P1 precondition, §7). The verdicts of PR #58 exist for the two Raspberry Pi targets in the legacy mode. | REQ-013-TT-004, REQ-013-TT-005, REQ-013-TT-007 | P1 | target |

### 5.2 What Is Not Shown in P1

- The measured detection bound (REQ-013-DET-002) and the measured scan cost (REQ-013-NFR-005). They are P2 measurements on the targets (§9).
- REQ-013-CHN-001 on a target. It needs the TIMPANI-N side of 009. Chain deadlines (REQ-013-CHN-002, REQ-013-CHN-003) are P2.
- A clock step or a TAI offset change during operation (REQ-013-CLK-003, REQ-013-CLK-004). In P1 it can give a false verdict (§7).
- Detection of a TT task with no bound client (REQ-013-TT-008), and judgment of Jobs that were open while the daemon was down. In P1 the releases of such a task are counted and not judged, and a Job that was open while the daemon was down is not judged.
- Miss detail in the report (REQ-013-RPT-004) and export of the counters (REQ-013-OBS-002).
- A P1 requirement that no criterion of §5.1 names (for example REQ-013-NFR-002 or REQ-013-RPT-005) is to be shown by inspection, by a host test or by a target run, as the Verification column of SRS-013 says.

## 6. Constraints

| Constraint | Source |
|:--|:--|
| P1 makes no protobuf change. Miss detail in the report waits for an approved protobuf change (REQ-013-RPT-004). | D-DM-10; REQ-008 C-03 |
| The 011 object `/timpani_ttsched` is unchanged: layout, size, version and the read-only mapping by applications. | REQ-013-TT-005; DDR-011 D-P0-05; DDR-009 D-DD-P0-01 |
| No public function of `libttsched` is added, changed or removed. No existing public method of `TimerMaster`, `BpfLoader`, `TaskRegistry`, `FaultMonitor` or `GlobalScheduler` is deleted or renamed. The added public method `FaultMonitor::add_dmiss`, the changed constructor of `DeadlineMonitor` (list of deadline sources), and the way `TimerMaster` gets the TT release log and the owner table (a constructor argument or one added public method) are (approved) items under OI-DM-03. | D-DM-06, D-DM-10; REQ-011 CON-07 |
| The 009 objects are unchanged: no field is added to `/timpani_data`, and no public 009 function changes. | REQ-013-CHN-004; D-DM-12 part (d) |
| The Event record of 008 (`/timpani_evt`) keeps its rule and its layout. | REQ-013-EVT-001; DDR-008 D-25 |
| An item that needs approval is not implemented before the Project Leader approves it. The items of this set are (approved): the new shared memory object, the change inside `libttsched`, the addition to the Timer Master release path, the monitor thread in the 011 Phase 0 mode, the added methods inside TIMPANI-N, and the removal of the BPF program (OI-DM-02, OI-DM-03, OI-DM-05). A protobuf change and a BPF change need explicit approval in either phase (DDR-008 D-26). | §0.2; DDR-008 D-26 |

## 7. Assumptions and Preconditions

| Assumption or precondition | If it does not hold |
|:--|:--|
| One TT task has one worker thread, so the end of the Jobs of one task is written by one thread, in release order. The library does not check this. | The verdicts for that task are not reliable. |
| The clocks are stepped, and the kernel TAI offset is set, only before scheduling starts. After that they are slewed only. | A clock step or a TAI offset change during operation can give false verdicts in P1. Detection and gating are P2 (REQ-013-CLK-003, OI-DM-07). |
| The clock read of the library at the end of a Job uses the vDSO on the target kernels, so it is not a blocking system call. | REQ-013-NFR-004 is not met on that target. The clock source is checked on the targets (OI-DM-06). |
| `libttsched` and TIMPANI-N are built and used together (precedent: DDR-011 D-P0-05). | A client built with an older library gets no deadline judgment. Its task is not bound, and its releases are counted (D-DM-07). |
| Every application that maps the TT completion object is trusted; REQ-008 C-09 states the same rule for `/timpani_evt`. This trust is the P1 rule (approved); protection against such a write is P2, OI-DM-11. | A wrong write by a faulty or hostile application can hide or create a miss of another task. |

## 8. Phase Cut

| Topic | P1 | P2 |
|:--|:--|:--|
| TT | Expiry and late end detected, counted, reported; overrun counting; release log; completion object replaces marker and hook, D-DM-07 option B (approved); bound and unbound tasks | Detection of a task with no bound client; cause flags (never started, running, blocked); daemon down, worker exit |
| Event | As built by 008, scanned by the same thread | The 008 P2 items stay in 008 |
| Chain | L1 Pipeline Task as TT Job (specified) | Chain deadline source, anchor time, end-to-end deadline, relation to `DATA_TIMEOUT` |
| Time | Judge on the clock of `t_dl`; correct with a nonzero TAI offset set before start | Clock step and offset change during operation; node-wide offset; synchronization state; offset consistency with TIMPANI-O; TT sleeps and epochs off `CLOCK_REALTIME` |
| Report | Existing DMISS rule, no protobuf change | Job identity and times in the report; miss record queue; retry of a lost report |
| Bounds | Mechanism; candidates named | Detection latency, scan cost and Timer Master release jitter with the monitor and the release log, measured under load on the targets and fixed |
| Wake | Periodic scan | Timer at the earliest deadline after the PoC |

### 8.1 Cut of the `P1*` Items

| ID | P1 part | P2 part |
|:--|:--|:--|
| **REQ-013-DET-002** | The mechanism: a periodic scan that detects expiry after `t_dl` without waiting for the end. The bound of 2 ms stays a (candidate). | The bound, measured under load on the targets and fixed. |
| **REQ-013-NFR-005** | The capacity: 32 TT tasks. | The measured cost of one scan and its bound. |

## 9. Verification Approach

- **Host tests.** The record protocols (the write and the read of the TT release log, the write and the read of a TT completion record with the end-in-progress rule, the bind of a client and the end write guard of the library) and the scan function of one TT task are tested on a host. The scan function gets the time as an input and makes no system call, so a test can drive every order of writer and reader steps. AC-013-03, AC-013-09 and AC-013-15 are host tests only.
- **Target runs.** The runs use the three targets of the 008 runs: the x86 real-time target, Raspberry Pi 5 with Ubuntu and Raspberry Pi 5 with Pi OS (STATUS-008). Each target runs both Timer Master modes. The fault cases are injected in a TT application: busy loop, block, late end, overrun, kill. The other cases are: table updates that keep and remove a task; one run with a kernel TAI offset of 37 s set before the start; the Event cases of 008; the 16 TT release cases of PR #58. The `tai-offset` case of these 16 is run with the kernel TAI offset set before TIMPANI-N starts (P1 precondition, §7). The verdicts of PR #58 exist for the two Raspberry Pi targets in the legacy mode. The probe that ran these 16 cases is not in the repository [Current].
- **Measured in P2.** Detection latency, scan cost, and Timer Master release jitter with the monitor and the release log are measured under load on the targets (REQ-013-DET-002, REQ-013-NFR-005, OI-DM-06). Every number stays a (candidate) until then. PR #58 observed rare stalls of the TT task start of 2.9 ms (300 s run) and about 9.8 ms (60 s pilot) on the Ubuntu Raspberry Pi 5 with load on the non-isolated CPUs; the source is not attributed. A thread on these CPUs, such as the monitor, can be late by this much. A stall of this size must give `unjudged` and not a false miss (AC-013-09).

## 10. Impact on Existing Documents

The list of affected places is in DDR-013 §6. No existing document is edited in this step.

## 11. Open Items and Their Decisions

The Project Leader decided the items of this table on 2026-12-28; OI-DM-05 had been decided before that date. An item keeps its ID after the decision. "Affects" names what the decision fixes, or what stays unfixed where the decision moves a part to P2. A decision does not say that the code has it.

| ID | Item | Decision | Who decides | Affects |
|:--|:--|:--|:--|:--|
| **OI-DM-01** | Number and name of the set (013; 012 is taken by DDR-012). | **Approved.** The set is 013, Deadline Miss Monitor. | Project Leader | File names and IDs of the whole set |
| **OI-DM-02** | Approval of the TT completion object and of the change inside `libttsched` (D-DM-06). | **Approved.** | Project Leader | REQ-013-TT-002, REQ-013-TT-004, REQ-013-DET-003 |
| **OI-DM-03** | Approval of the addition to the Timer Master release path in both modes (D-DM-05), of the monitor thread in the 011 Phase 0 mode, and of the added methods inside TIMPANI-N (`FaultMonitor::add_dmiss`, `DeadlineMonitor` constructor, hand-over of the log and the owner table to `TimerMaster`). | **Approved.** The review by the 011 owner is still needed. | Project Leader; review by the 011 owner | REQ-013-NFR-003, REQ-013-DET-004; the TT part of REQ-013-RPT-001 (`FaultMonitor::add_dmiss`) |
| **OI-DM-04** | TT overrun count rule and its two consequences (D-DM-08). With `t_dl` = slot start + D [Current] and D equal to the period, an overrun of any length gives at least two misses (more when it lasts longer than one period); with D longer than the release spacing, an on-time Job can still make the next release a miss. OI-DM-14 narrows both (D-DM-08). | **Approved.** Every release counts. So `max_dmiss` is compared with the number of releases that have no on-time end, and not with the number of overruns. | Project Leader | REQ-013-TT-003, AC-013-05 |
| **OI-DM-05** | Option A or option B for the marker and the hook (D-DM-07). Option A keeps both in P1; option B removes both. | **Option B.** | Project Leader | REQ-013-TT-006, REQ-013-TT-007 |
| **OI-DM-06** | Scan period, priority, detection bound, end-in-progress limit, and the two depths `REL_LOG_DEPTH` (TT release log) and `ring_depth` (TT completion object): target PoC (inherits REQ-008 OI-22). `REL_LOG_DEPTH` and `ring_depth` are powers of two, and `ring_depth` is at least `REL_LOG_DEPTH`. Clock source check of the vDSO precondition. | **P1 uses the values of this set.** They stay (candidate); the final values follow a measurement under load on the targets (P2). | Project Leader, after the target PoC | REQ-013-DET-002, REQ-013-NFR-004, REQ-013-NFR-005; every (candidate) number |
| **OI-DM-07** | Clock items of P2: step and offset change during operation, Timer Master offset refresh, node-wide offset, TT sleeps and epochs off `CLOCK_REALTIME`. | **P2.** P1 keeps the clock precondition of §7. | Project Leader | REQ-013-CLK-003, REQ-013-CLK-004 |
| **OI-DM-08** | Chain anchor time, the end-to-end deadline field, Sink write access, relation of a withheld release to `DATA_TIMEOUT`. | **P2**, with the 009 owner. The chain parts stay (open) until then. | Project Leader, with the 009 owner | REQ-013-CHN-002, REQ-013-CHN-003 |
| **OI-DM-09** | Report count of retained workloads across a table update (inherited from REQ-011 F-052). [Current] The count is cleared on every table apply. In the Phase 0 mode the reset runs after the switch, so a miss that is counted between the switch and the reset is cleared as well. | **P1 keeps the rule of today:** the count is cleared on every table apply. Keeping the count of an unaffected workload is 011 Phase 2 work (REQ-011 F-052). | Project Leader | REQ-013-RTU-003 |
| **OI-DM-10** | How the non-isolated placement of the monitor thread is enforced: thread affinity set by TIMPANI-N, or the service unit. | **The service unit.** TIMPANI-N sets no thread affinity for this. The CPU list depends on the node; the unit file has none today [Current]. | Project Leader | REQ-013-NFR-002 |
| **OI-DM-11** | Trust boundary of the TT completion object: a wrong write by a faulty or hostile application. | **P1 trusts every application that maps the object** (§7). Protection is P2. | Project Leader | The trust assumption of §7 |
| **OI-DM-12** | Task with no bound client, daemon down, worker exit; relation to FaultType WATCHDOG, which no TIMPANI-N code produces [Current]. The item also holds two limits of a daemon restart. An end write can pass the end write guard of the library (SRS-013-FR-L-004) before the daemon initializes the slot of the TT completion object and store after it. A task that waits only through the 009 wait functions binds again only after the application calls `ttsched_init()`. | **P2.** The two limits of a daemon restart stay known limits of P1. | Project Leader | REQ-013-TT-008 |
| **OI-DM-13** | Legacy replacement race of issue #60: an old-table thread can publish into the new TT publication generation [Current]. In the legacy mode a release around a table publication may not be taken and is then counted as `expired` for a retained task (§3.1 item 5). | **Solved together with issue #60.** The limit stays in the legacy mode until then. | Project Leader, with the 011 owner | REQ-013-RTU-001 in the legacy mode; AC-013-07 |
| **OI-DM-14** | Reference point of the TT deadline: slot start + D, as TIMPANI-N publishes it [Current], or period start + D, as TIMPANI-O admits it [Current]. | **Period start + D.** TIMPANI-O sets the value (PR [#134](https://github.com/eclipse-timpani/timpani26/pull/134)); without that change `t_dl` is slot start + D (D-DM-04). | Project Leader | The value of the TT `t_dl`; the model does not depend on the answer (D-DM-04) |

## 12. References

- Issue #59 (Deadline Miss Monitor; clock decision of 2026-11-20), issue #60 (legacy replacement race), PR #58 (TT deadline on `CLOCK_TAI`, end marker and hook).
- The 013 set: SRS-013, DDR-013 (D-DM-01 to D-DM-14), HLD-013, LLD-013.
- 008: REQ-008 (§0.1, §2), SRS-008 (SRS-008 FR-N-027 to SRS-008 FR-N-029), DDR-008 (DDR-008 D-20, DDR-008 D-25, DDR-008 D-26, DDR-008 D-27), STATUS-008.
- 009: REQ-009 (REQ-009 OI-DD-03, REQ-009 CON-DD-07, REQ-009 REQ-DD-010), SRS-009, DDR-009 (DDR-009 D-DD-P0-01), LLD-009 (§2.1, §4.4).
- 011: REQ-011 (REQ-011 F-010, REQ-011 F-052, REQ-011 CON-07), DDR-011 (DDR-011 D-P0-05, §10), HLD-011, LLD-011.
- Other: DDR-012 (§4.3, §4.4), DDR-007 (§4.3.1), DDR-006 (§4), DDR-005, SRS-000 (SRS-000 REQ-FUN-008, SRS-000 REQ-FUN-014).
- Code [Current]: `sample-apps/src/libttsched.c`, `sample-apps/src/libttsched.h`, `sample-apps/src/ttsched_shm.h`, `sample-apps/src/tt_completion.h`, `timpani-n/src/timer_master.cpp`, `timpani-n/src/deadline_monitor.cpp`, `timpani-n/src/fault_monitor.cpp`, `timpani-n/src/dmiss_report_gate.h`, `timpani-n/src/main.cpp`, `timpani-n/src/bpf/timpani.bpf.c`, `timpani-o/src/global_scheduler.cpp`.

## Revision History

| Version | Date | Change |
|:--|:--|:--|
| 0.1 | 2026-12-25 | First draft for review (issue #59). |
| 0.2 | 2026-12-28 | Project Leader decisions on OI-DM-01 to OI-DM-14 recorded (REQ-013 §11). |
| 0.3 | 2026-12-30 | TT deadline value described as set by TIMPANI-O (period start + D, PR #134); state of the implementation updated. |
