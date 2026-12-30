<!--
SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
SPDX-License-Identifier: MIT
-->

# SRS-013: Deadline Miss Monitor — Software Requirements Specification

**Date:** 2026-12-30
**Version:** 0.3
**Status:** Draft for review. The Project Leader decided the items OI-DM-01 to OI-DM-14 (REQ-013 §11). The P1 part is implemented; the header of LLD-013 names the pull requests and what is missing. A sentence with the marker [Current] describes the code before the implementation.
**Author:** Human + AI
**Related issue:** [Issue #59](https://github.com/eclipse-timpani/timpani26/issues/59)
**Parent documents:** [REQ-013](REQ-013-deadline-miss-monitor.md), [SRS-000](SRS-000-timpani-system.md)
**Related documents:** [REQ-008](REQ-008-event-driven-workload-support.md), [SRS-008](SRS-008-event-driven-workload-support.md), [DDR-008](DDR-008-event-driven-workload-support.md), [STATUS-008](STATUS-008-event-driven-workload-support.md), [REQ-009](REQ-009-data-driven-workload.md), [SRS-009](SRS-009-data-driven-workload.md), [DDR-009](DDR-009-data-driven-workload.md), [REQ-011](REQ-011-runtime-table-update.md), [SRS-011](SRS-011-runtime-table-update.md), [DDR-011](DDR-011-runtime-table-update.md), [DDR-012](DDR-012-fault-management.md)
**Child documents:** [DDR-013](DDR-013-deadline-miss-monitor.md) (design decisions), [HLD-013](HLD-013-deadline-miss-monitor.md) (high-level design), [LLD-013](LLD-013-deadline-miss-monitor.md) (low-level design)

> **Role of this document.** This document refines the requirements of REQ-013 to a level that can be allocated to a software component and checked. It says what must hold. It does not say how: DDR-013 records the decisions, HLD-013 and LLD-013 give the mechanism, and byte layouts and store orders are in LLD-013. This document does not record a state of implementation or of a target run.
>
> **Keyword convention:** **SHALL** = mandatory, **SHOULD** = recommended, **MAY** = optional. **Unit convention:** every time value states its unit; a number that is not measured and not approved is marked (candidate). **Verification words:** **host test** = a test that runs on a development host without a target kernel; **target run** = a run on a target device; **inspection** = review of code or of an interface file; **measurement** = a timing measurement under load on a target.

## 1. Introduction

### 1.1 Purpose

This document gives each requirement of the Deadline Miss Monitor an owning component, its parent requirement in REQ-013, its phase, the way it is to be checked, and the acceptance criterion of REQ-013 §5 that shows it. The audience is the people who write and review HLD-013, LLD-013, the code and the tests.

### 1.2 Scope and Components

The scope is the scope of REQ-013 §1, and the items of REQ-013 §1.2 are out of scope. The table gives the components and the ID group of each. Pullpiri, the protobuf messages, `libtimpani_evt` and the 009 objects get no requirement that changes them. Each group is numbered from 001. An ID is always written in full and is never renumbered. An ID of another document set is written with its document, for example "SRS-008 FR-N-027".

| Component | ID group | Responsibility in this feature |
|:--|:--|:--|
| General | `SRS-013-FR-G-NNN` | The common model and the verdict rule |
| TIMPANI-N | `SRS-013-FR-N-NNN` | Monitor core, deadline sources, TT release log, owner table, TT miss reporter, start and stop, node log |
| `libttsched` | `SRS-013-FR-L-NNN` | Bind, end write, mapping of the TT completion object; no change of a public function |
| BPF scheduler | `SRS-013-FR-B-NNN` | Removal of the `fentry/futex_wake` program under D-DM-07 option B (approved) |
| TIMPANI-O | `SRS-013-FR-O-NNN` | The value of the TT deadline that it sends for each slot |
| Interfaces | `SRS-013-IF-NNN` | The TT completion object (approved); the added methods inside TIMPANI-N (approved); what does not change |
| Non-functional | `SRS-013-NFR-NNN` | Real-time discipline and capacity |

### 1.3 Definitions

The terms and the common model are those of REQ-013 §2: Job, chain instance, anchor time, absolute deadline `t_dl`, end and end time `t_end`, MISSED, deadline miss (DMISS), closed without verdict, deadline source, monitor core and TT publication generation. The word rules of REQ-013 §0.3 apply. The requirements also use the names below; the layouts of these records are in LLD-013.

- **TT release log** (approved): private memory of TIMPANI-N in which Timer Master records each TT release with its release counter, its TT publication generation and its `t_dl`.
- **TT completion object** (approved): a shared memory object created by TIMPANI-N (working name `/timpani_ttjob`) into which `libttsched` writes a bind word and completion records. A completion record is the record of the end of one TT Job: the release counter, a state (empty, end in progress, done), `t_end` and the TT publication generation of the release.
- **Valid end**: a completion record in the state done whose counter and TT publication generation are those of the Job, and that did not change while the monitor read it.
- **Bind word, bound**: the bind word is the word by which a client says from which release on it reports the end of its Jobs. A TT task is bound when its slot holds a bind word that is valid for the current owner of the slot.
- **Owner table**: private memory of TIMPANI-N that gives for each slot its owner (workload hash, task hash) or "free".

### 1.4 Markers

The markers are those of REQ-013 §0.2. **[Current]** = the code of `develop_1.0` at `a912c6b` does this; it is the code before the implementation of this set. **(approved)** = approved by the Project Leader (REQ-013 §11); it states a decision, not that the code has it. **(candidate)** = a number that is not measured and not approved. **(open)** = left to P2 with the 009 owner (OI-DM-08). A sentence about TIMPANI code that does not carry the marker [Current] describes the design. The marker (approved) stands at the requirement that introduces an item, and its Phase cell repeats it. Where only a part of a requirement needed the approval, the marker stands at that part in the text and the Phase cell does not repeat it (SRS-013-FR-N-003, SRS-013-FR-N-016, SRS-013-IF-004). A requirement that only uses such an item (for example one that reads the TT completion object) depends on the same approval.

### 1.5 Phase Cut

The phases P1, `P1*` and P2 have the meaning of REQ-013 §0.1, and the cut between P1 and P2 is the table of REQ-013 §8. A phase is scope, not state. The P2 requirements of REQ-013 get no requirement in this version of this document (§6). Two requirements of this document are `P1*`; their cut follows REQ-013 §8.1.

| ID | Parent | In P1 | In P2 |
|:--|:--|:--|:--|
| **SRS-013-FR-N-002** | REQ-013-DET-002 | The mechanism: a periodic scan that detects expiry after `t_dl` without waiting for the end. The period of 1 ms and the bound of 2 ms stay (candidate). | The bound, measured under load on the targets and fixed. |
| **SRS-013-NFR-005** | REQ-013-NFR-005 | The capacity: 32 TT tasks. | The measured cost of one scan and its bound. |

## 2. Context

```mermaid
flowchart LR
  subgraph N["TIMPANI-N"]
    TM["Timer Master"]
    RL[("TT release log<br/>private memory, approved")]
    subgraph M["Monitor thread: the monitor core calls each deadline source in every scan"]
      TTS["TT deadline source"]
      EVS["EVT deadline source"]
    end
    REP["TT miss reporter<br/>not on the detection path"]
    POL["EvtFaultPoller"]
    FM["FaultMonitor"]
  end
  TM -- "writes one entry per release" --> RL
  TM -- "publishes the release in /timpani_ttsched" --> APP["libttsched client<br/>TT application"]
  APP -- "writes the bind word and the end with t_end" --> CO[("TT completion object<br/>shared memory, approved")]
  RL -- "read by" --> TTS
  CO -- "read by" --> TTS
  EVS -- "reads the records and sets MISSED, 008 rule" --> EO[("Event object<br/>/timpani_evt")]
  TTS -- "per-task counters, read by" --> REP
  TM -- "owner table with each TT publication" --> REP
  REP -- "adds the TT miss counts" --> FM
  EO -- "slot counters, read by" --> POL
  POL -- "DMISS report through the common gate" --> O["TIMPANI-O"]
  FM -- "DMISS report, existing rule" --> O
```

The diagram shows the design. These parts were in the code before the implementation [Current]: Timer Master with its publication in `/timpani_ttsched`, the monitor thread (`DeadlineMonitor`) with its scan of the Event object, `EvtFaultPoller`, `FaultMonitor` and the common DMISS report gate. These parts are new: the TT release log, the owner table, the TT completion object, the TT deadline source, the TT miss reporter and the path from the reporter to `FaultMonitor`. The TT deadline source reads the owner table as well; the diagram shows the table only at the reporter. Under D-DM-07 option B (approved) the diagram has no BPF part for a TT deadline; `FaultMonitor` still reads the BPF ring buffer for BUDGET_EXCEED, which the diagram does not show.

## 3. Functional Requirements

> **Columns.** **Parent** is the REQ-013 ID that the requirement refines. **Phase** is P1 or `P1*` (§1.5), with (approved) where §1.4 says so. **Verification** uses the words of the header. **AC** names the acceptance criteria of REQ-013 §5 that show the requirement; "none" means that no criterion of REQ-013 §5 names the requirement, and that it is shown by the means of its Verification cell.
>
> **Preconditions (REQ-013 §7).** One TT task has one worker thread. `libttsched` and TIMPANI-N are built and used together. The clocks are stepped, and the kernel TAI offset is set, only before scheduling starts; after that they are slewed only. A clock step or a change of the TAI offset during operation can give a false verdict in P1 (REQ-013-CLK-003 is P2).

### 3.1 General (G)

| ID | Requirement | Parent | Phase | Verification | AC |
|:--|:--|:--|:--|:--|:--|
| **SRS-013-FR-G-001** | Every unit of work that the monitor judges SHALL be a Job with an identity, an anchor time, an absolute deadline `t_dl` = anchor time + D, and at most one end with an end time `t_end`. `t_dl` SHALL be fixed when the Job is created; a late release, a late start, preemption or throttling SHALL NOT move it. | REQ-013-MOD-001, REQ-013-MOD-002 | P1 | inspection, host test | none |
| **SRS-013-FR-G-002** | A Job SHALL be MISSED when it is still open at a time `now > t_dl` (strict), or when it ended with `t_end > t_dl`. A Job that ended with `t_end <= t_dl` SHALL NOT be MISSED. | REQ-013-MOD-003 | P1 | host test, target run | AC-013-02, AC-013-04 |
| **SRS-013-FR-G-003** | "Ended" SHALL mean, for a TT Job, the end of the Job that `libttsched` reports, and, for an Event Job, any of the terminal states of REQ-008 §2.3, as REQ-008 §2.5 and SRS-008 FR-N-028 say. | REQ-013-MOD-003 | P1 | inspection | none |
| **SRS-013-FR-G-004** | MISSED SHALL be decided once per Job, and an end that arrives after the verdict SHALL NOT be counted again. A Job with a recorded `t_end <= t_dl` SHALL never be counted as a miss. | REQ-013-MOD-004 | P1 | host test, target run | AC-013-03, AC-013-04, AC-013-15 |
| **SRS-013-FR-G-005** | Expiry and late end SHALL each be one deadline miss (DMISS), and a report in P1 SHALL NOT tell them apart. The node log SHALL count them separately (`expired`, `late`). | REQ-013-RPT-002, REQ-013-OBS-001 | P1 | host test, target run | AC-013-01 |
| **SRS-013-FR-G-006** | Each job class SHALL have its own deadline source. Every deadline source SHALL apply the one verdict rule of SRS-013-FR-G-002 to the records of its class: the TT deadline source in its scan, and the EVT deadline source through the unchanged 008 function `timpani_evt_shm_mark_missed()`. | REQ-013-MOD-005 | P1 | inspection | none |
| **SRS-013-FR-G-007** | The monitor SHALL only detect and count. No part of this feature SHALL take an action on a workload; the report rule and the FaultAction path of Pullpiri stay as they are. | REQ-013-MOD-006 | P1 | inspection | none |
| **SRS-013-FR-G-008** | A TT Job that the monitor cannot judge SHALL be closed without verdict and counted in a counter of its own. The cases are: its release log entry or its completion record was overwritten before the verdict, its end stayed in progress, or its task was removed by a table update. Such a Job SHALL NOT be counted or reported as DMISS. | REQ-013-DET-005 | P1 | host test, target run | AC-013-07, AC-013-09 |
| **SRS-013-FR-G-009** | Each record SHALL be judged on the clock of its `t_dl`, TT Jobs on `CLOCK_TAI` and Event Jobs on `CLOCK_MONOTONIC`, and no time SHALL be converted between clocks for a verdict. Verdicts SHALL be correct with a nonzero kernel TAI offset that is set before scheduling starts. | REQ-013-CLK-001, REQ-013-CLK-002, REQ-013-CLK-005 | P1 | host test, target run | AC-013-10 |

### 3.2 TIMPANI-N (N)

[Current] `DeadlineMonitor` takes only the Event object and is created only by the Event runtime (`timpani-n/src/deadline_monitor.h`, `timpani-n/src/evt_runtime.cpp`), and TIMPANI-N does not start the Event runtime in the 011 Phase 0 mode (`timpani-n/src/main.cpp`). The requirements below describe the design.

| ID | Requirement | Parent | Phase | Verification | AC |
|:--|:--|:--|:--|:--|:--|
| **SRS-013-FR-N-001** | TIMPANI-N SHALL run one monitor thread, the `DeadlineMonitor` thread, as the monitor core with a list of deadline sources that is fixed when the thread starts: the TT deadline source, and the EVT deadline source when the Event object exists. No deadline source SHALL be added to a running monitor. | REQ-013-MOD-005, REQ-013-EVT-002 | P1 | inspection, host test | AC-013-11 |
| **SRS-013-FR-N-002** | The monitor SHALL scan periodically, with a period of 1 ms (candidate), and SHALL call every deadline source in every scan. It SHALL detect the expiry of an open Job without waiting for its end; this holds for a Job that is queued, running or blocked and for a Job that never ends. Detection SHALL happen within one scan period plus the wake delay of the monitor thread after `t_dl`; the bound is 2 ms (candidate). | REQ-013-DET-001, REQ-013-DET-002 | P1* | host test, target run; measurement in P2 | AC-013-01, AC-013-06, AC-013-14 |
| **SRS-013-FR-N-003** | TIMPANI-N SHALL start the monitor itself, so that the monitor runs in the legacy mode, in the 011 Phase 0 mode, on a node without TT and on a node without the Event object. The monitor thread in the 011 Phase 0 mode is (approved), OI-DM-03. The start order SHALL be: the Event object (not in the 011 Phase 0 mode), the monitor, then the reporters (`EvtFaultPoller`, TT miss reporter). The stop order SHALL be: the reporters, then the monitor, then the removal of the Event object; this keeps the order of `EvtRuntime::stop()` [Current]. The magic value of the TT completion object SHALL be set to 0 only after the monitor has stopped; the order of this step and of the removal of the Event object is not fixed by this design. If the monitor does not start, the Event object SHALL be removed, as the 008 rule says. | REQ-013-DET-004, REQ-013-EVT-001 | P1 | host test, target run | AC-013-11, AC-013-12 |
| **SRS-013-FR-N-004** | The EVT deadline source SHALL apply the rule and the record of 008 to `/timpani_evt` without a change (SRS-008 FR-N-027, SRS-008 FR-N-028, SRS-008 FR-N-029). `EvtFaultPoller` SHALL stay the report path of an Event miss, as built. | REQ-013-EVT-001, REQ-013-EVT-002 | P1 | host test, target run | AC-013-11 |
| **SRS-013-FR-N-005** | (approved, OI-DM-03) Timer Master SHALL record every TT release in the TT release log, in the legacy mode and in the Phase 0 mode. The entry SHALL carry the counter and the deadline that the release record in `/timpani_ttsched` gets, and the TT publication generation of the release. | REQ-013-TT-001, REQ-013-NFR-003 | P1 (approved) | host test, target run | AC-013-01 |
| **SRS-013-FR-N-006** | (approved, OI-DM-03) The TT release log SHALL be private memory of TIMPANI-N, not a shared object and not an ABI, and SHALL hold the last 16 (candidate) releases of each task; its depth SHALL be a power of two. A release whose log entry or completion record was overwritten before the verdict SHALL be counted in `unjudged`, and the scan SHALL NOT retry in a loop. Whether a completion record belongs to a newer Job (overwritten) or to an older Job (no end) SHALL be decided by the Job order, and not by the counter alone. The Job order is the TT publication generation first and then the counter. The reason is that the legacy mode adds one to every counter at a new TT publication [Current]. A record in progress carries no valid TT publication generation yet, so for it only the counter SHALL be compared (signed difference): a record in progress with a newer counter is overwritten (`unjudged`), and a record in progress with an older counter is no end. The read rule is in LLD-013. | REQ-013-DET-005, REQ-013-NFR-005 | P1 (approved) | host test | AC-013-09 |
| **SRS-013-FR-N-007** | The identity of a TT Job SHALL be (TT publication generation of the release, task index, release counter), and its `t_dl` SHALL be the `deadline_ns` that Timer Master publishes for the release on `CLOCK_TAI`. Its reference point is the period start (approved), OI-DM-14; TIMPANI-O sends the matching `deadline_us` (SRS-013-FR-O-001). [Current] Timer Master publishes slot start + D. The TT deadline source SHALL take `t_dl` from the TT release log and never from the TT completion object. | REQ-013-MOD-001, REQ-013-MOD-002, REQ-013-TT-001 | P1 | host test | AC-013-01 |
| **SRS-013-FR-N-008** | With each TT publication Timer Master SHALL hand over an owner table: for each slot the owner (workload hash, task hash) or "free", and an owner epoch that goes up by one when the owner of the slot changes. The table SHALL be written in the step that applies a table (legacy mode: the table apply of Timer Master; Phase 0 mode: the coordinator step of the handover), which is not on the release path, and never in the resident real-time thread. | REQ-013-RPT-001, REQ-013-RTU-001, REQ-013-RTU-002 | P1 | host test, target run | AC-013-07 |
| **SRS-013-FR-N-009** | A TT task SHALL be bound when its client has written a bind word that is valid for the current owner of the slot. Judging SHALL start with the first release that is newer than the bind point and that the scan has not yet counted as `unbound`; at most the first Job after a bind is not judged. The releases of an unbound task SHALL be counted in `unbound` and SHALL NOT be judged, and TIMPANI-N SHALL log the unbound task once. | REQ-013-TT-006 | P1 | host test, target run | AC-013-08 |
| **SRS-013-FR-N-010** | A bound task SHALL stay bound while the slot keeps its owner (same workload and task), also across a new TT publication. Its open Jobs SHALL stay open across the publication and SHALL be judged as usual, exactly once. | REQ-013-RTU-001, REQ-013-TT-002 | P1 | host test, target run | AC-013-07 |
| **SRS-013-FR-N-011** | For a bound task the TT deadline source SHALL judge the releases in release order, each exactly once. A valid end with `t_end <= t_dl` counts in `on_time`, a valid end with `t_end > t_dl` counts in `late`, and no end at `now > t_dl` counts in `expired`. With no end at `now <= t_dl` the Job SHALL stay open, and no later release of the task SHALL be judged before it. | REQ-013-MOD-003, REQ-013-DET-001, REQ-013-DET-003, REQ-013-TT-002 | P1 | host test, target run | AC-013-01, AC-013-02, AC-013-04, AC-013-06, AC-013-14 |
| **SRS-013-FR-N-012** | A TT Job whose completion record says that the end of this Job is in progress SHALL NOT be judged in that scan; the monitor SHALL look again in the next scan. A record that stays in progress for 8 scans (candidate) SHALL be closed without verdict and counted in `unjudged`. A record in progress with an older counter is an end of an older Job that is in progress or was left by a writer that died; the Job itself has not ended (SRS-013-FR-N-006). A writer that died while its end was in progress therefore gives `unjudged` only for its own Job, after the limit of 8 scans, and the later releases are `expired`, as AC-013-06 says. | REQ-013-MOD-004, REQ-013-DET-005 | P1 | host test | AC-013-15 |
| **SRS-013-FR-N-013** | A TT release that never starts because the previous Job of the task overruns SHALL become `expired` at its own `t_dl`. An overrun of an ordinary TT task that ends after n later releases gives n misses for the releases that never started, plus one if the overrunning Job ended after its `t_dl`. The count rule is (approved), OI-DM-04. | REQ-013-TT-003 | P1 | host test, target run | AC-013-05 |
| **SRS-013-FR-N-014** | This requirement covers three cases: a slot gets another owner, a slot is freed, and the legacy mode removes a workload without a new publication (recovery STOP). In each case the releases that are not judged when the scan sees the change SHALL be closed without verdict and counted in `closed_by_update`. These releases are the open Jobs of the old owner and any release logged for the slot before that scan. The task SHALL become unbound. The counters of a task SHALL start again only when the owner epoch of its slot changes. A removal in the legacy mode without a new TT publication (the retire mark of LLD-013) closes the open entries as `closed_by_update` and sets the task unbound, but SHALL NOT reset the counters; until the owner epoch changes they stay with the old owner. The miss counts of an owner that has left SHALL be written to the node log and SHALL NOT be added to `FaultMonitor`; this holds for a workload removed in the legacy mode as well. Limit: the monitor keeps the counters of one owner that left; when two owner changes of one slot fall into one reporter period, the counters of the first owner that left are not written to the node log (LLD-013). | REQ-013-RTU-002, REQ-013-RPT-001 | P1 | host test, target run | AC-013-07 |
| **SRS-013-FR-N-015** | When a table is applied, TIMPANI-N SHALL check two things for each TT task. First, `t_dl` does not decrease from one release to the next. Second, D divided by the smallest release spacing of the task, plus 4 (candidate), is at most the depth of the TT release log. A task that fails SHALL be logged once per TT publication as "not monitorable", and its releases SHALL be counted in `unjudged`. | REQ-013-DET-005 | P1 | host test | none |
| **SRS-013-FR-N-016** | The TT miss reporter SHALL be a reporter thread that is not on the detection path, with a period of 100 ms (candidate); it sets no scheduling policy of its own and runs below the monitor priority. It SHALL add the increase of `late` + `expired` of each TT task to the per-task DMISS count of `FaultMonitor` through one added method, `FaultMonitor::add_dmiss` (approved, OI-DM-03), under the owner that the owner table gives. After that the existing rule SHALL apply without a change: the count against `current_limit`, one DMISS report per workload through the common `DmissReportGate`, and FaultType DMISS. | REQ-013-RPT-001, REQ-013-RPT-002, REQ-013-RPT-003 | P1 | host test, target run | AC-013-01 |
| **SRS-013-FR-N-017** | TIMPANI-N SHALL keep for each TT task the counters `released`, `on_time`, `late`, `expired`, `unjudged`, `closed_by_update` and `unbound`, and for the monitor the counters `scans` and `scan_overrun` (a scan that starts more than one period late), and SHALL write them to the node log. The counters SHALL hold every miss, also when the report path is down, and a verdict that the monitor lost SHALL appear in `unjudged` and SHALL NOT be turned into DMISS. | REQ-013-OBS-001, REQ-013-DET-005, REQ-013-RPT-005 | P1 | host test, target run | AC-013-08, AC-013-09 |
| **SRS-013-FR-N-018** | If the TT completion object cannot be created, TIMPANI-N SHALL log it and SHALL continue the TT and Event operation. Every TT task is then unbound, and no TT deadline is judged. | REQ-013-DET-004, REQ-013-TT-006 | P1 | host test | none |

### 3.3 libttsched (L)

| ID | Requirement | Parent | Phase | Verification | AC |
|:--|:--|:--|:--|:--|:--|
| **SRS-013-FR-L-001** | (approved, OI-DM-02) `libttsched` SHALL report the end of each TT Job that it took by writing a completion record into the TT completion object at the next `ttsched_wait_*()` call, which is where it sends the marker system call today [Current] (`sample-apps/src/libttsched.c`). The record SHALL carry the identity of the Job (task index, TT publication generation of the release, release counter) and the end time `t_end` on `CLOCK_TAI`, read by the library. | REQ-013-TT-004, REQ-013-DET-003, REQ-013-CLK-002 | P1 (approved) | host test, target run | AC-013-02, AC-013-04, AC-013-16 |
| **SRS-013-FR-L-002** | (approved, OI-DM-02) At the end of a Job the library SHALL first record that the end of this Job is in progress, then read the clock, and then record `t_end` and mark the end as done. The store of the in-progress mark (BUSY in LLD-013) SHALL become visible before the library reads the clock. A Job for which the monitor sees neither mark at `now > t_dl` can then only end with `t_end > t_dl`. | REQ-013-MOD-004 | P1 (approved) | host test | AC-013-15 |
| **SRS-013-FR-L-003** | (approved, OI-DM-02) The library SHALL write the bind word of its task inside the wait call, after it has found its task index in a stable TT publication, and again at every TT publication generation that it sees. At a bind the library SHALL store its bind word again when the word in the slot is not its own. Every Job whose release is published after the bind word is stored SHALL be newer than the bind point. A release that is already published when the library binds (the 009 paths: a pending release of an L1 Source, and the two 009 wait functions) is counted in `unbound`. This is a limit of the bind rule, which is part of OI-DM-02. | REQ-013-TT-006 | P1 (approved) | host test, target run | AC-013-08 |
| **SRS-013-FR-L-004** | (approved, OI-DM-02) The library SHALL map and unmap the TT completion object at the same places where it maps and unmaps `/timpani_ttsched`, and SHALL check the magic value, the version and the instance identifier of the object. It SHALL check the instance identifier again at every bind. If the object is not mapped, the library SHALL write nothing, and its task stays unbound. The library SHALL remember the bind word that it stored last and the instance identifier of the object header at that bind. At the end of a Job it SHALL write the end only if the bind word of its slot still equals that word and the instance identifier of the header still equals that value (two loads, no system call); otherwise it SHALL write nothing. A client of an earlier owner of the slot, and a client that took a Job before a daemon restart, then cannot write into a slot that another owner or another daemon run uses, except in the window between the guard and the stores (LLD-013 §11). | REQ-013-TT-004, REQ-013-TT-006 | P1 (approved) | host test, target run | AC-013-08 |
| **SRS-013-FR-L-005** | No public function of `libttsched` SHALL be added, changed or removed; this includes the 009 functions of `sample-apps/src/libttsched.h`. Application code SHALL NOT be required to read a clock or to call a new function for the end of a Job. | REQ-013-TT-004, REQ-013-CLK-002, REQ-013-CHN-004 | P1 | inspection, target run | AC-013-16 |
| **SRS-013-FR-L-006** | (approved, OI-DM-02) The 009 wait functions (`ttsched_wait_data`, `ttsched_wait_data_until`) SHALL report the end of a Job of an L1 Pipeline Task through the same internal end path as an ordinary TT Job; they send the same marker today [Current]. A schedule slot at which 009 withholds the release SHALL create no TT Job and no deadline miss of this feature. | REQ-013-CHN-001 | P1 (approved) | host test | none |
| **SRS-013-FR-L-007** | (approved, OI-DM-05) Under D-DM-07 option B the marker system call and the header `sample-apps/src/tt_completion.h` SHALL be removed in the same step in which the completion record is introduced. The three marker call sites [Current] (the wait for the next period and the two 009 wait functions) SHALL call one internal end helper instead. | REQ-013-TT-007 | P1 (approved) | inspection, target run | AC-013-16 |

### 3.4 BPF (B)

| ID | Requirement | Parent | Phase | Verification | AC |
|:--|:--|:--|:--|:--|:--|
| **SRS-013-FR-B-001** | (approved, OI-DM-05) Under D-DM-07 option B the BPF program `fentry/futex_wake` (`timpani-n/src/bpf/timpani.bpf.c`), which is the only BPF code that emits `FAULT_DMISS` [Current], SHALL be removed in the same step in which the completion record is introduced. After the removal the monitor SHALL be the only judge of a TT Job, and BPF SHALL make no TT deadline judgment. | REQ-013-TT-006, REQ-013-TT-007 | P1 (approved) | inspection, target run | AC-013-16 |
| **SRS-013-FR-B-002** | The layout of `FaultEvent` and the existing `fault_type` values (`timpani-n/src/bpf/maps.h`) SHALL NOT change, and the value of the TT deadline miss (`FAULT_DMISS`, 0 [Current]) SHALL NOT be reused for another fault type. BPF SHALL keep emitting BUDGET_EXCEED through the fault ring buffer, and `FaultMonitor` SHALL keep reading it. | REQ-013-TT-007 | P1 | inspection, target run | none |

### 3.5 TIMPANI-O (O)

| ID | Requirement | Parent | Phase | Verification | AC |
|:--|:--|:--|:--|:--|:--|
| **SRS-013-FR-O-001** | (approved, OI-DM-14) TIMPANI-O SHALL send in `deadline_us` of each TT slot the time from the slot start to period start + D, where the period is the one that the slot belongs to. The `deadline_us` of a CBS entry SHALL stay the D of the task. | REQ-013-MOD-001 | P1 (approved) | host test | none |

## 4. Interface Requirements

| ID | Requirement | Parent | Phase | Verification | AC |
|:--|:--|:--|:--|:--|:--|
| **SRS-013-IF-001** | (approved, OI-DM-02) TIMPANI-N SHALL create one shared memory object for the ends of TT Jobs, the TT completion object (working name `/timpani_ttjob`), at start and before the first table, and SHALL reuse it in place if it exists. TIMPANI-N SHALL initialize the object at every daemon start: the magic value 0 first, then all slots zeroed (bind words and completion records), then a new instance identifier, then the valid magic value. TIMPANI-N SHALL write the object only in this start step and when it stops (magic value 0), and SHALL write nothing during operation. Applications SHALL map it read-write. | REQ-013-TT-004 | P1 (approved) | host test, target run | none |
| **SRS-013-IF-002** | (approved, OI-DM-02) The object SHALL have a header with a magic value, a version, the slot count (32), the ring depth and an instance identifier, and for each task index one slot with a bind word and a ring of completion records. The ring depth (16, candidate) SHALL be a power of two and at least the depth of the TT release log, which is a power of two as well (SRS-013-FR-N-006); the powers of two are needed for the position in the ring after the 32-bit wrap. The sizes and the byte layout are candidates in LLD-013. Limit: the legacy mode adds one to every counter at a new TT publication [Current]. The margin of SRS-013-FR-N-015 (4, candidate) therefore also has to cover the TT publications that can happen while one entry stays in the log. No separate check exists for this, and a completion record that is overwritten in spite of the margin is counted in `unjudged`. | REQ-013-TT-004, REQ-013-MOD-004, REQ-013-NFR-005 | P1 (approved) | inspection, host test | none |
| **SRS-013-IF-003** | (approved, OI-DM-02) The object SHALL NOT be reset during operation. Its instance identifier SHALL be nonzero and new at every daemon start, and TIMPANI-N SHALL set the magic value to 0 when it stops, after the monitor has stopped. After a daemon restart the library SHALL find the new instance identifier, when it maps the object again or at its next bind, and SHALL bind again. A task that waits only through the 009 wait functions binds again only after the application calls `ttsched_init()`, because these functions never unmap or map `/timpani_ttsched` [Current]; this limit belongs to OI-DM-12. A Job that was open while the daemon was down is not judged in P1. An end write that passes the guard of SRS-013-FR-L-004 before the daemon initializes the slot and stores after it is a remaining limit (OI-DM-12). | REQ-013-TT-004, REQ-013-TT-006 | P1 (approved) | host test, target run | none |
| **SRS-013-IF-004** | P1 SHALL NOT change a protobuf message: a TT miss SHALL be reported with the existing FaultInfo message and FaultType DMISS. No existing public method of `TimerMaster`, `BpfLoader`, `TaskRegistry`, `FaultMonitor` or `GlobalScheduler` SHALL be deleted or renamed, and no public function of `libttsched` SHALL change (SRS-013-FR-L-005). `FaultMonitor` SHALL get one added public method, `FaultMonitor::add_dmiss`; this part is (approved), OI-DM-03. The changed constructor of `DeadlineMonitor` (list of deadline sources) and the way `TimerMaster` gets the TT release log and the owner table (a constructor argument or one added public method) are (approved) items under OI-DM-03 as well. | REQ-013-RPT-001, REQ-013-RPT-002, REQ-013-TT-004 | P1 | inspection | none |
| **SRS-013-IF-005** | The layout, the size, the version and the read-only mapping of `/timpani_ttsched` SHALL NOT change (1296 bytes, version 2 [Current]). The rule and the layout of `/timpani_evt` SHALL NOT change, and no field SHALL be added to `/timpani_data`. | REQ-013-TT-005, REQ-013-EVT-001, REQ-013-CHN-004 | P1 | inspection, target run | AC-013-11, AC-013-16 |

The only new interface between components is the TT completion object. SRS-013-IF-004 names the additions inside TIMPANI-N that needed approval; the other rows say what does not change. Trust boundary of the object, OI-DM-11: P1 trusts every application that maps the TT completion object (approved), and protection is P2. Such an application can write every slot, so a wrong write by a faulty or hostile application can hide or create a miss of another task. The guard of SRS-013-FR-L-004 covers a client of an earlier owner of the slot and a client of an earlier daemon run; it is not a protection against such an application. REQ-008 C-09 states the same trust for `/timpani_evt`. `t_dl` is never taken from this object (SRS-013-FR-N-007).

## 5. Non-Functional Requirements

| ID | Requirement | Parent | Phase | Verification | AC |
|:--|:--|:--|:--|:--|:--|
| **SRS-013-NFR-001** | The scan path of the monitor SHALL contain no heap allocation, no lock, no blocking I/O, no gRPC and no log output; its only kernel services SHALL be two clock reads per scan and the absolute sleep. The scan of one TT task SHALL take the time as an input and SHALL make no system call. `DeadlineMonitor::loop()` writes one line to the error stream when a clock read or the sleep fails [Current]. This line SHALL move out of the scan path: the scan path sets a flag, and a thread outside the detection path writes the line. | REQ-013-NFR-001, REQ-013-RPT-003 | P1 | host test, inspection, target run | AC-013-13 |
| **SRS-013-NFR-002** | The monitor thread SHALL be `SCHED_FIFO` with a priority below Timer Master (99 [Current]) and Replenisher (98 [Current]): 97 (candidate). It SHALL run on a non-isolated CPU; the service unit enforces the placement (approved), OI-DM-10. | REQ-013-NFR-002 | P1 | inspection, target run | none |
| **SRS-013-NFR-003** | (approved, OI-DM-03) The addition to the release path of Timer Master SHALL be wait-free stores only, in both Timer Master modes. It SHALL add no lock, no system call and no heap allocation to that path. | REQ-013-NFR-003 | P1 (approved) | inspection | none |
| **SRS-013-NFR-004** | The end write of the library SHALL make no blocking system call. Its clock read SHALL use the vDSO on the target kernels; this is a precondition that the clock source check of OI-DM-06 confirms on each target. | REQ-013-NFR-004 | P1 | inspection, target run | none |
| **SRS-013-NFR-005** | The monitor, the TT release log, the owner table and the TT completion object SHALL cover 32 TT tasks (`TIMPANI_MAX_TASKS` = 32 [Current]). The cost of one scan SHALL be bounded. | REQ-013-NFR-005 | P1* | host test; measurement in P2 | none |

## 6. Traceability

The table goes from each requirement of REQ-013 to the requirements of this document and to the acceptance criteria of REQ-013 §5.1 that name the REQ-013 ID. Every P1 requirement of REQ-013 has at least one requirement here. "none" in the AC column means that no criterion of REQ-013 §5.1 names the ID; such a requirement is shown by inspection, by a host test or by a target run, as its Verification cell says (REQ-013 §5.2).

| REQ-013 ID | Phase | SRS-013 IDs | AC |
|:--|:--|:--|:--|
| REQ-013-MOD-001 | P1 | SRS-013-FR-G-001, SRS-013-FR-N-007, SRS-013-FR-O-001 | none |
| REQ-013-MOD-002 | P1 | SRS-013-FR-G-001, SRS-013-FR-N-007 | none |
| REQ-013-MOD-003 | P1 | SRS-013-FR-G-002, SRS-013-FR-G-003, SRS-013-FR-N-011 | AC-013-02, AC-013-04 |
| REQ-013-MOD-004 | P1 | SRS-013-FR-G-004, SRS-013-FR-N-012, SRS-013-FR-L-002, SRS-013-IF-002 | AC-013-03, AC-013-04, AC-013-15 |
| REQ-013-MOD-005 | P1 | SRS-013-FR-G-006, SRS-013-FR-N-001 | none |
| REQ-013-MOD-006 | P1 | SRS-013-FR-G-007 | none |
| REQ-013-DET-001 | P1 | SRS-013-FR-N-002, SRS-013-FR-N-011 | AC-013-01, AC-013-06, AC-013-14 |
| REQ-013-DET-002 | P1* | SRS-013-FR-N-002 (P1 part: the periodic scan, §1.5) | none in P1; the bound is a P2 measurement |
| REQ-013-DET-003 | P1 | SRS-013-FR-N-011, SRS-013-FR-L-001 | AC-013-02, AC-013-04 |
| REQ-013-DET-004 | P1 | SRS-013-FR-N-003, SRS-013-FR-N-018 | AC-013-12 |
| REQ-013-DET-005 | P1 | SRS-013-FR-G-008, SRS-013-FR-N-006, SRS-013-FR-N-012, SRS-013-FR-N-015, SRS-013-FR-N-017 | AC-013-07, AC-013-09 |
| REQ-013-DET-006 | P2 | P2, no P1 requirement | none |
| REQ-013-TT-001 | P1 | SRS-013-FR-N-005, SRS-013-FR-N-007 | AC-013-01 |
| REQ-013-TT-002 | P1 | SRS-013-FR-N-010, SRS-013-FR-N-011 | AC-013-01, AC-013-06, AC-013-14 |
| REQ-013-TT-003 | P1 | SRS-013-FR-N-013 | AC-013-05 |
| REQ-013-TT-004 | P1 (approved) | SRS-013-FR-L-001, SRS-013-FR-L-004, SRS-013-FR-L-005, SRS-013-IF-001, SRS-013-IF-002, SRS-013-IF-003, SRS-013-IF-004 | AC-013-02, AC-013-16 |
| REQ-013-TT-005 | P1 | SRS-013-IF-005 | AC-013-16 |
| REQ-013-TT-006 | P1 | SRS-013-FR-N-009, SRS-013-FR-N-018, SRS-013-FR-L-003, SRS-013-FR-L-004, SRS-013-FR-B-001, SRS-013-IF-003 | AC-013-08 |
| REQ-013-TT-007 | P1 (approved) | SRS-013-FR-L-007, SRS-013-FR-B-001, SRS-013-FR-B-002 | AC-013-16 |
| REQ-013-TT-008 | P2 | P2, no P1 requirement | none |
| REQ-013-EVT-001 | P1 | SRS-013-FR-N-003, SRS-013-FR-N-004, SRS-013-IF-005 | AC-013-11 |
| REQ-013-EVT-002 | P1 | SRS-013-FR-N-001, SRS-013-FR-N-004 | AC-013-11 |
| REQ-013-CHN-001 | P1 | SRS-013-FR-L-006 | none; not shown on a target in P1 (§7) |
| REQ-013-CHN-002 | P2 (open) | P2, no P1 requirement | none |
| REQ-013-CHN-003 | P2 (open) | P2, no P1 requirement | none |
| REQ-013-CHN-004 | P1 | SRS-013-FR-L-005, SRS-013-IF-005 | none |
| REQ-013-CLK-001 | P1 | SRS-013-FR-G-009 | AC-013-10 |
| REQ-013-CLK-002 | P1 | SRS-013-FR-G-009, SRS-013-FR-L-001, SRS-013-FR-L-005 | AC-013-10 |
| REQ-013-CLK-003 | P2 | P2, no P1 requirement | none |
| REQ-013-CLK-004 | P2 | P2, no P1 requirement | none |
| REQ-013-CLK-005 | P1 | SRS-013-FR-G-009 | AC-013-10 |
| REQ-013-RPT-001 | P1 | SRS-013-FR-N-008, SRS-013-FR-N-014, SRS-013-FR-N-016, SRS-013-IF-004 | AC-013-01 |
| REQ-013-RPT-002 | P1 | SRS-013-FR-G-005, SRS-013-FR-N-016, SRS-013-IF-004 | AC-013-01 |
| REQ-013-RPT-003 | P1 | SRS-013-FR-N-016, SRS-013-NFR-001 | AC-013-13 |
| REQ-013-RPT-004 | P2 | P2, no P1 requirement | none |
| REQ-013-RPT-005 | P1 | SRS-013-FR-N-017 | none |
| REQ-013-RTU-001 | P1 | SRS-013-FR-N-008, SRS-013-FR-N-010 | AC-013-07 |
| REQ-013-RTU-002 | P1 | SRS-013-FR-N-008, SRS-013-FR-N-014 | AC-013-07 |
| REQ-013-RTU-003 | P2 | P2 (REQ-011 F-052, 011 Phase 2), no P1 requirement. In P1 the report count of `FaultMonitor` is cleared on every table apply [Current] (approved), OI-DM-09 | none |
| REQ-013-NFR-001 | P1 | SRS-013-NFR-001 | AC-013-13 |
| REQ-013-NFR-002 | P1 | SRS-013-NFR-002 | none |
| REQ-013-NFR-003 | P1 (approved) | SRS-013-FR-N-005, SRS-013-NFR-003 | none |
| REQ-013-NFR-004 | P1 | SRS-013-NFR-004 | none |
| REQ-013-NFR-005 | P1* | SRS-013-NFR-005 (P1 part: the capacity, §1.5), SRS-013-FR-N-006, SRS-013-IF-002 | none in P1; the scan cost is a P2 measurement |
| REQ-013-OBS-001 | P1 | SRS-013-FR-G-005, SRS-013-FR-N-017 | AC-013-08, AC-013-09 |
| REQ-013-OBS-002 | P2 | P2, no P1 requirement | none |

## 7. Verification Boundary

| Level | What it can show | What it cannot show |
|:--|:--|:--|
| **Host test** | The record protocols (write and read of the TT release log, write and read of a completion record with the end-in-progress rule, the bind of a client and the end write guard of the library). The scan of one TT task with the time as an input, in every order of writer and reader steps. Owner change, log overflow and the preconditions of a table. The add to `FaultMonitor` with the existing report rule. The start and stop order. AC-013-03, AC-013-09 and AC-013-15 are host tests only. | The behaviour of the real threads under load, the kernel TAI offset, the two Timer Master modes on a target kernel, and the removal of the BPF program. |
| **Target run** | The three targets of the 008 runs (the x86 real-time target, Raspberry Pi 5 with Ubuntu, Raspberry Pi 5 with Pi OS; STATUS-008), each in both Timer Master modes. The fault cases are injected in a TT application: busy loop, block, late end, overrun, kill. The other cases are: table updates that keep and remove a task; one run with a kernel TAI offset of 37 s set before the start; the Event cases of 008; the 16 TT release cases of PR #58. The `tai-offset` case of these 16 is run with the kernel TAI offset set before TIMPANI-N starts (P1 precondition, REQ-013 §7). AC-013-06, AC-013-10, AC-013-12 and AC-013-16 are target runs only. | Every order of writer and reader steps, and a bound. A target run shows a count, not a worst case. |
| **Inspection** | What does not change (the existing objects, the public functions and methods, the protobuf messages, `FaultEvent`), the content of the scan path and of the Timer Master release path, and the thread policy. | Behaviour at run time. |
| **Measurement (P2)** | Detection latency, the cost of one scan, and Timer Master release jitter with the monitor and the TT release log, under load on the targets (SRS-013-FR-N-002, SRS-013-NFR-005, OI-DM-06). | Nothing in P1: every number stays a (candidate) until the measurement. |

This section is a plan, not a result. SRS-013-FR-L-006 can be shown only by a host test in P1: no file under `timpani-n/src` refers to `/timpani_data` [Current], so a target run needs the TIMPANI-N side of 009 first. The items that REQ-013 §5.2 lists are not shown in P1. They include a clock step or a change of the TAI offset during operation, a TT task with no bound client as a fault, and a Job that was open while the daemon was down. Miss detail in the report and export of the counters are not shown either.

## 8. Open Items

The items OI-DM-01 to OI-DM-14 and their decisions are in REQ-013 §11. This document defines no item. A requirement that rests on an approval or on the count rule, or that states a limit, names its item in its text (OI-DM-02, OI-DM-03, OI-DM-04, OI-DM-05, OI-DM-10, OI-DM-12, OI-DM-14), and every (candidate) number gets its final value under OI-DM-06. OI-DM-12 holds the daemon restart limits of SRS-013-IF-003 and the unbound task of SRS-013-FR-N-009. OI-DM-14 sets the value of `t_dl` in SRS-013-FR-N-007 and SRS-013-FR-O-001. Three more items touch a requirement without a change of its text: OI-DM-09 (the report count that SRS-013-FR-N-016 adds to), OI-DM-11 (the trust boundary of SRS-013-IF-001, §4) and OI-DM-13 (SRS-013-FR-N-010 in the legacy mode; the limit is in REQ-013 AC-013-07). OI-DM-01 holds the IDs and the file name of this document. OI-DM-07 and OI-DM-08 hold only P2 requirements of REQ-013.

## Revision History

| Version | Date | Change |
|:--|:--|:--|
| 0.1 | 2026-12-25 | First draft for review (issue #59). |
| 0.2 | 2026-12-28 | Project Leader decisions on OI-DM-01 to OI-DM-14 recorded (REQ-013 §11). |
| 0.3 | 2026-12-30 | TT deadline value described as set by TIMPANI-O (period start + D, PR #134); state of the implementation updated. SRS-013-FR-O-001 added. |
