<!--
SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
SPDX-License-Identifier: MIT
-->

# HLD-013: Deadline Miss Monitor — High-Level Design

**Date:** 2026-12-30
**Version:** 0.3
**Status:** Draft for review. The Project Leader decided the items OI-DM-01 to OI-DM-14 (REQ-013 §11). The P1 part is implemented; the header of LLD-013 names the pull requests and what is missing. A sentence with the marker [Current] describes the code before the implementation.
**Author:** Human + AI
**Related issue:** [Issue #59](https://github.com/eclipse-timpani/timpani26/issues/59)
**Parent documents:** [REQ-013](REQ-013-deadline-miss-monitor.md), [SRS-013](SRS-013-deadline-miss-monitor.md), [DDR-013](DDR-013-deadline-miss-monitor.md)
**Related documents:** [HLD-008](HLD-008-event-driven-workload-support.md), [REQ-008](REQ-008-event-driven-workload-support.md), [SRS-008](SRS-008-event-driven-workload-support.md), [DDR-008](DDR-008-event-driven-workload-support.md), [STATUS-008](STATUS-008-event-driven-workload-support.md), [HLD-009](HLD-009-data-driven-workload.md), [REQ-009](REQ-009-data-driven-workload.md), [SRS-009](SRS-009-data-driven-workload.md), [DDR-009](DDR-009-data-driven-workload.md), [LLD-009](LLD-009-data-driven-workload.md), [HLD-011](HLD-011-runtime-table-update.md), [REQ-011](REQ-011-runtime-table-update.md), [DDR-011](DDR-011-runtime-table-update.md), [LLD-011](LLD-011-runtime-table-update.md), [DDR-012](DDR-012-fault-management.md), [DDR-006](DDR-006-communication-architecture.md), [DDR-007](DDR-007-tt-cbs-integrated-scheduling.md)
**Child documents:** [LLD-013](LLD-013-deadline-miss-monitor.md) (low-level design)

> This document gives the high-level design of the Deadline Miss Monitor (feature set 013): the components and their responsibilities, the threads, the runtime sequences, the modes, and the difference between the code of today and the design. It does not argue a decision again; it cites the decision of DDR-013 (D-DM-NN) and the requirement of SRS-013. Byte layouts, field orders and store orders are in LLD-013.
>
> **Markers.** **[Current]** = the code of `develop_1.0` at `a912c6b` does this; it is the code before the implementation of this set. **(approved)** = approved by the Project Leader (REQ-013 §11); it states a decision, not that the code has it. **(candidate)** = a number that is not measured and not approved. **(open)** = left to P2 with the 009 owner (OI-DM-08). A sentence about TIMPANI code without the marker [Current] describes the design.
>
> **Phases.** **P1** = basic operation: detect, count and report a deadline miss for every job class that runs in the code today. **P2** = everything else. A phase is scope, not state (REQ-013 §0.1).
>
> **IDs and words.** IDs of this set are written in full. An ID of another set is written with its document, for example "DDR-008 D-20". "Job" is used for TT and Event only; for 009 the word is "chain instance". "TT publication generation" is the generation word of `/timpani_ttsched`. The terms are those of REQ-013 §2.
>
> **Diagrams.** Every diagram shows the design. The text after a diagram names what was in the code before the implementation [Current].

## 1. Overview

### 1.1 What the Feature Adds

1. One monitor thread in TIMPANI-N judges every Job against its absolute deadline `t_dl` without waiting for the end of the Job. The existing `DeadlineMonitor` thread becomes the monitor core and calls one deadline source per job class in every scan; each deadline source applies the one verdict rule to the records of its class (D-DM-02, D-DM-03).
2. For TT, Timer Master records each release in a TT release log, and `libttsched` writes the end of each TT Job with its end time `t_end` into a TT completion object; both are (approved) (D-DM-05, D-DM-06).
3. The TT deadline source reads these two records and counts each TT Job once, so a TT Job that never ends is MISSED at `t_dl`, and a late end is judged with `t_end` (D-DM-04, D-DM-06).
4. The TT miss reporter adds the TT miss counts to `FaultMonitor` through one added method (`add_dmiss`; (approved), OI-DM-03), and the existing DMISS report rule applies without a change and without a protobuf change (D-DM-10). It is a reporter thread that is not on the detection path; it sets no scheduling policy of its own and runs below the monitor priority.
5. Event Jobs keep the rule and the record of 008 and are scanned by the same thread (D-DM-01). Under D-DM-07 option B (approved) the marker system call and the `fentry/futex_wake` program are removed in the same step in which the completion record is introduced.

### 1.2 Node View

```mermaid
flowchart TB
  subgraph Iso["Isolated CPUs: application worker threads"]
    TTW["TT worker thread<br/>libttsched"]
    L2W["L2 worker thread<br/>libtimpani_evt"]
  end
  subgraph Shm["Shared memory"]
    TTS[("/timpani_ttsched<br/>release records, unchanged")]
    CO[("TT completion object<br/>working name /timpani_ttjob (approved)")]
    EVT[("/timpani_evt<br/>Event records, unchanged")]
  end
  subgraph NonIso["Non-isolated CPUs: TIMPANI-N daemon threads"]
    TM["Timer Master<br/>SCHED_FIFO 99"]
    RP["Replenisher<br/>SCHED_FIFO 98, unchanged"]
    DM["DeadlineMonitor: monitor core<br/>TT deadline source, EVT deadline source<br/>SCHED_FIFO 97 (candidate)"]
    REP["TT miss reporter<br/>not on the detection path"]
    POL["EvtFaultPoller<br/>as built"]
    FM["FaultMonitor"]
  end
  subgraph Priv["Private memory of TIMPANI-N"]
    RL[("TT release log (approved)")]
    OWN[("Owner table")]
  end
  ORC["TIMPANI-O"]
  TM -- "release record and futex wake" --> TTS
  TTS -- "read-only mapping" --> TTW
  TM -- "one entry per release" --> RL
  TM -- "owner of each slot, with each TT publication" --> OWN
  TTW -- "bind word, end with t_end" --> CO
  L2W -- "take and end of Event Jobs" --> EVT
  RL -- "read" --> DM
  CO -- "read" --> DM
  OWN -- "read" --> DM
  DM -- "reads the records and sets MISSED, 008 rule" --> EVT
  DM -- "per-task counters" --> REP
  OWN -- "read" --> REP
  REP -- "add_dmiss" --> FM
  EVT -- "slot counters" --> POL
  POL -- "DMISS report through the common gate" --> ORC
  FM -- "DMISS report, existing rule" --> ORC
```

These parts are in the code [Current]: Timer Master with `/timpani_ttsched`, the Replenisher, the `DeadlineMonitor` thread with its scan of `/timpani_evt`, `EvtFaultPoller`, `FaultMonitor` and the common DMISS report gate. These parts are new: the TT release log, the owner table, the TT completion object, the TT deadline source, the TT miss reporter and the path from the reporter to `FaultMonitor`.

CPU placement: only the TT worker threads and the L2 worker threads run on isolated CPUs. The daemon threads are not placed on isolated CPUs, as HLD-008 §1 says. [Current] No TIMPANI-N thread sets its own CPU affinity (`timpani-n/src`), so the code does not enforce this placement; the service unit enforces it (approved), OI-DM-10. Shared memory and private memory belong to no CPU set. Under D-DM-07 option B (approved) no BPF part judges a TT deadline; `FaultMonitor` keeps reading the BPF ring buffer for BUDGET_EXCEED, which the diagram does not show.

## 2. Components and Responsibilities

| Component | Does | Does not | New / changed / unchanged | Decision |
|:--|:--|:--|:--|:--|
| Monitor core (`DeadlineMonitor` thread) | Scans periodically, 1 ms (candidate). Reads `CLOCK_TAI` and `CLOCK_MONOTONIC` once per scan and calls every deadline source in every scan. Counts `scans` and `scan_overrun`. | Makes no report, no gRPC call and no log output in the scan path. Takes no action on a workload. Converts no time between clocks. Gets no deadline source while it runs. | Changed: a list of sources, started by TIMPANI-N main. The changed constructor is (approved), OI-DM-03 | D-DM-02, D-DM-03, D-DM-09, D-DM-13, D-DM-14 |
| TT deadline source | Knows where the TT records are and how to read them. For each slot it follows the owner, the bind word and the TT release log in release order and reads the end of each Job from the TT completion object. It applies the verdict rule (REQ-013-MOD-003) to these records in its scan and counts each Job once: `on_time`, `late`, `expired`, `unjudged`, `closed_by_update` or `unbound`. Covers 32 TT tasks. | Never takes `t_dl` from the TT completion object. Does not retry a changed record in a loop. Does not judge an unbound task or an end in progress. Never turns a lost verdict into DMISS. Makes no system call. | New | D-DM-04, D-DM-06, D-DM-07, D-DM-08, D-DM-11, D-DM-13 |
| EVT deadline source | Applies the verdict rule to the Event records of `/timpani_evt` through the unchanged 008 function `timpani_evt_shm_mark_missed()`. The rule and the record are those of 008 (SRS-008 FR-N-027, SRS-008 FR-N-028, SRS-008 FR-N-029). | Changes no rule, no layout and no counter of 008. Does not report. | Unchanged rule; called by the monitor core | D-DM-01, D-DM-03 |
| Timer Master | (approved) Writes one TT release log entry next to each release that it publishes, in both modes. Hands over the owner table with each TT publication, in the publication step, which is not on the release path. Sets a retire mark when the legacy mode removes a workload without a new publication. Gets the TT release log and the owner table through a constructor argument or one added public method. | Does not change what it publishes in `/timpani_ttsched`. Adds no lock, no system call and no heap allocation to the release path. Does not write the owner table in the resident real-time thread. Does not judge a Job. No existing public method is deleted or renamed. | Changed (approved), OI-DM-03 | D-DM-05, D-DM-10, D-DM-11 |
| TT release log | Holds for each task the last 16 (candidate) releases: release counter, TT publication generation and `t_dl`. The depth (`REL_LOG_DEPTH`) is a power of two. | Is not a shared object and not an ABI. | New (approved) | D-DM-05 |
| Owner table | Gives for each slot the owner (workload hash, task hash) or "free", and an owner epoch that goes up by one when the owner changes. | Is not shared memory. Is written only in the publication step of Timer Master, never in the release path and never in the resident real-time thread. | New | D-DM-10, D-DM-11 |
| TT completion object (working name `/timpani_ttjob`) | Holds for each task index a bind word and a ring of 16 (candidate) completion records. The ring depth (`ring_depth`) is a power of two and at least `REL_LOG_DEPTH`. TIMPANI-N creates it, or reuses it in place, and initializes it at every daemon start: all slots zeroed and a new instance identifier. Applications map it read-write. | Is never the source of `t_dl`. Is not written by TIMPANI-N during operation: TIMPANI-N writes it only in the start step and when it stops. Has no TT publication generation of its own. Does not protect a slot from another application: every application that maps the object can write every slot; P1 trusts these applications (approved), and protection is P2, OI-DM-11. | New (approved) | D-DM-06 |
| `libttsched` end path | Writes the bind word of its task inside the wait call and checks the instance identifier at every bind. At a bind it stores its bind word again when the word in the slot is not its own. It remembers the bind word it stored last and the instance identifier of the object header at that bind. At the next `ttsched_wait_*()` call it writes the end of the Job it took: end in progress, then a `CLOCK_TAI` read, then `t_end` and done. It writes the end only if the bind word of its slot still equals that word and the instance identifier of the header still equals that value (end write guard: two loads, no system call). Maps the object where it maps `/timpani_ttsched`. | Changes no public function. Makes no blocking system call. Requires no clock read and no new call from application code. Writes nothing when the object is not mapped or the end write guard fails. Does not check that a task has one worker thread. | Changed inside (approved) | D-DM-06, D-DM-07, D-DM-12 |
| TT miss reporter | Every 100 ms (candidate) it reads the owner epoch and the miss count (`late` + `expired`) of each slot and the owner table, and adds the increase to `FaultMonitor`. Writes the counts of an owner that has left to the node log. | Does not judge. Does not add the counts of an owner that has left. Is not on the detection path; it sets no scheduling policy of its own and runs below the monitor priority. | New | D-DM-10 |
| `FaultMonitor` | Gets one added method (`add_dmiss`). Applies the existing rule: the count against `current_limit`, one DMISS report per workload through the common `DmissReportGate`. Keeps reading the BPF ring buffer for BUDGET_EXCEED. | No existing public method is deleted or renamed. No protobuf message changes. The report carries no Job identity. | Changed: one public method added (approved), OI-DM-03 | D-DM-10 |
| `EvtFaultPoller` | Stays the report path of an Event miss, as built. | — | Unchanged | D-DM-10 |
| Event runtime | Creates the Event object and starts the Event poller. | Does not create the monitor any more. | Changed | D-DM-03 |
| TIMPANI-N main | Creates and initializes the TT completion object, and creates the TT release log and the owner table, at start. Starts the monitor in every mode and then the reporters; stops the reporters before the monitor (§4.6). | — | Changed | D-DM-03, D-DM-06 |
| `fentry/futex_wake` program and marker (`sample-apps/src/tt_completion.h`) | Under D-DM-07 option B: nothing; the program and the marker are removed in the same step in which the completion record is introduced. [Current] It is the only judge of a TT Job, at the end of the Job. | Makes no TT deadline judgment. | Removed (approved): option B, OI-DM-05 | D-DM-07 |
| `/timpani_ttsched`, `/timpani_evt`, `/timpani_data`, protobuf messages, Pullpiri | As today. | No layout, size, version, mapping, field or public function changes. | Unchanged | D-DM-01, D-DM-06, D-DM-10, D-DM-12 |
| TIMPANI-O | Sends in `deadline_us` of a TT slot the time from the slot start to period start + D (§8). | Does not change a protobuf message or a CBS entry. | Changed value (approved), OI-DM-14 | D-DM-04 |

## 3. Threads

| Thread | Policy and priority | Real-time path rules | CPU |
|:--|:--|:--|:--|
| Timer Master: one thread per CPU that has TT slots (legacy mode), or one resident thread (011 Phase 0 mode) | `SCHED_FIFO` 99 [Current] | The addition is wait-free stores only: no lock, no system call, no heap allocation (approved, OI-DM-03). In the legacy mode the writers are serialized by the existing `schedule_mutex_`, which the legacy release path takes [Current]; no new lock. | Non-isolated |
| Replenisher | `SCHED_FIFO` 98 [Current] | Unchanged. | Non-isolated |
| Monitor thread (`DeadlineMonitor`) | `SCHED_FIFO` 97 (candidate), below Timer Master and Replenisher. [Current] The thread sets 97 for itself. | Scan path: no heap allocation, no lock, no blocking I/O, no gRPC, no log output. The only kernel services are two clock reads per scan and the absolute sleep. Period 1 ms (candidate). | Non-isolated; enforced by the service unit (approved), OI-DM-10 |
| TT miss reporter | Sets no scheduling policy of its own; runs below the monitor priority. Period 100 ms (candidate). | Not on the detection path. It takes the mutex of `FaultMonitor` and writes to the node log. | Non-isolated |
| `EvtFaultPoller` | [Current] Sets no scheduling policy of its own; it runs with the policy of the daemon process. Period 100 ms. | Not on the detection path. Unchanged. | Non-isolated |
| `FaultMonitor` poll thread | [Current] Sets no scheduling policy of its own. | Not on the detection path. Unchanged. | Non-isolated |
| TT worker thread of the application (`libttsched`) | As today; this design sets nothing. | The end write makes no blocking system call. Its clock read uses the vDSO on the target kernels (precondition; checked by OI-DM-06). | Isolated |

The priorities 99, 98 and 97 are those of the code [Current] (`timpani-n/src/timer_master.cpp`, `timpani-n/src/replenisher.h`, `timpani-n/src/deadline_monitor.h`). [Current] The service unit `timpani-n/timpani-n.service` sets `CPUSchedulingPolicy=fifo` with priority 50 and no CPU list; this is read from the unit file and was not checked on a target. The placement of OI-DM-10 needs a CPU list in this unit; the list depends on the node. A thread that sets no scheduling policy of its own runs with the policy of the daemon process. This document therefore does not call `EvtFaultPoller` or the TT miss reporter "not real-time": each is a reporter thread that is not on the detection path, sets no scheduling policy of its own and runs below the monitor priority. The thread of the Timer Master publication step also sets no scheduling policy of its own [Current]; that step is not on the release path. The counters of §9 are written to the node log outside the scan path. [Current] `DeadlineMonitor::loop()` writes one line to the error stream when a clock read or the sleep fails, once per kind (`timpani-n/src/deadline_monitor.cpp`). The design moves this line out of the scan path: the scan path sets a flag, and a thread outside the detection path writes the line. P1 uses the values of this set for scan period, priority and detection bound; the final values and the scan cost follow the target PoC (OI-DM-06); the measurement is P2.

## 4. Runtime Sequences

In the diagrams "c" is the release counter of one task. "Not after" means `<=`, and "after" means `>`.

### 4.1 TT Job That Ends on Time

```mermaid
sequenceDiagram
  participant TM as Timer Master
  participant RL as TT release log
  participant LIB as libttsched in the TT worker
  participant CO as TT completion object
  participant DM as Monitor with TT deadline source
  TM->>LIB: release record c in /timpani_ttsched
  TM->>RL: entry of release c with TT publication generation and t_dl
  TM->>LIB: futex wake
  Note over LIB: takes Job c, keeps index, TT publication generation and counter, runs the Job
  LIB->>CO: at the next ttsched_wait call: end of c in progress
  LIB->>LIB: read CLOCK_TAI
  LIB->>CO: t_end and done
  DM->>RL: next scan: read entry c
  DM->>CO: read the end of Job c
  Note over DM: valid end with t_end not after t_dl: on_time + 1, the cursor moves to c + 1
```

The identity of the Job is (TT publication generation of the release, task index, release counter), and its `t_dl` comes from the release log entry (D-DM-04; SRS-013-FR-N-007). The Job is judged at the first scan after its end is written. The verdict uses `t_end`, so the time of that scan does not change it (SRS-013-FR-N-011). The release log entry is written before the futex wake; the order of the single stores is in LLD-013. Before the end write the library checks the end write guard: the bind word of its slot and the instance identifier of the object header still equal the values of its last bind; otherwise it writes nothing (D-DM-06). [Current] Timer Master publishes the release record and wakes the task, and the library keeps the deadline of the Job it took in thread-local memory (`timpani-n/src/timer_master.cpp`, `sample-apps/src/libttsched.c`).

### 4.2 TT Job That Never Ends: Expiry up to the DMISS Report

```mermaid
sequenceDiagram
  participant TM as Timer Master
  participant LIB as libttsched in the TT worker
  participant DM as Monitor with TT deadline source
  participant REP as TT miss reporter
  participant FM as FaultMonitor
  participant O as TIMPANI-O
  TM->>LIB: release c, with entry c in the TT release log
  Note over LIB: Job c never ends: busy loop, blocked, or the process is gone. No end is written
  loop every scan, 1 ms (candidate)
    DM->>DM: read CLOCK_TAI once, read entry c and its completion record
    Note over DM: no end and now not after t_dl: Job c stays open
    Note over DM: no end and now after t_dl: expired + 1, the cursor moves to c + 1
  end
  Note over TM,DM: each later release that never starts expires at its own t_dl (D-DM-08)
  loop every 100 ms (candidate)
    REP->>DM: read owner epoch and miss count of each slot
    REP->>FM: add_dmiss with workload hash, task hash and the increase
  end
  Note over FM: existing rule: count greater than current_limit, limit greater than 0, workload not yet reported
  FM->>O: FaultInfo with FaultType DMISS, existing message
```

Detection does not depend on the worker. It happens within one scan period plus the wake delay of the monitor thread after `t_dl`; the bound of 2 ms is a (candidate) (SRS-013-FR-N-002). The report follows within one reporter period after the count passes the limit; D-DM-08 gives an example with numbers. From `FaultMonitor` on, the path is the path of today. [Current] In the code no event arises for this Job, because the BPF program judges only at the end of a Job (`timpani-n/src/bpf/timpani.bpf.c`).

### 4.3 Late End, and End in Progress at the Scan

```mermaid
sequenceDiagram
  participant LIB as libttsched in the TT worker
  participant CO as TT completion object
  participant DM as Monitor with TT deadline source
  alt a late end is written before a scan counts an expiry
    LIB->>CO: end of c in progress, then t_end after t_dl and done
    DM->>CO: scan reads a valid end
    Note over DM: t_end after t_dl: late + 1
  else the end is in progress at the scan
    LIB->>CO: end of c in progress
    LIB->>LIB: read CLOCK_TAI: t_end not after t_dl. The thread is preempted before the next store
    DM->>CO: scan with now after t_dl reads in progress
    Note over DM: no verdict in this scan
    LIB->>CO: t_end and done
    DM->>CO: next scan reads a valid end
    Note over DM: t_end not after t_dl: on_time + 1
  else the end stays in progress for 8 scans (candidate)
    Note over DM: closed without verdict: unjudged + 1, the cursor moves on
  else the end is written after the expiry verdict
    LIB->>CO: end of c with t_end after t_dl
    Note over DM: not read again: the cursor has passed entry c
  end
```

A late end and an expiry are each one deadline miss. Which of the two counters gets the Job depends only on whether the end is written before the first scan after `t_dl`. The library records "in progress" with a BUSY store, and the BUSY store becomes visible before the library reads the clock. So a Job for which a scan sees no end at `now > t_dl` can only end with `t_end > t_dl`; the reason and three cases with numbers are in D-DM-06 (SRS-013-FR-L-002, SRS-013-FR-N-012, SRS-013-FR-G-004). A writer that died in BUSY gives `unjudged` only for its own Job after the limit of 8 scans (candidate), and the later releases are `expired`, as AC-013-06 says.

### 4.4 Overrun with a Release That Never Starts

```mermaid
sequenceDiagram
  participant TM as Timer Master
  participant LIB as libttsched in the TT worker
  participant CO as TT completion object
  participant DM as Monitor with TT deadline source
  TM->>LIB: release c
  Note over LIB: Job c runs past the next release
  TM->>LIB: release c + 1: release log entry and release record, no waiter on the futex
  LIB->>CO: at the next ttsched_wait call: end of c with t_end
  Note over LIB: fresh counter snapshot: release c + 1 is never started
  Note over DM: Job c: on_time, late or expired by the verdict rule
  Note over DM: Job c + 1: no end and now after its t_dl: expired + 1
  TM->>LIB: release c + 2: taken as usual
```

[Current] At every `ttsched_wait_next_period()` call the library takes a fresh snapshot of its counter and waits for the next change (`sample-apps/src/libttsched.c`). So a release that is published while the previous Job of an ordinary TT task still runs is never started. This design does not change that behaviour. It counts such a release at its own `t_dl` (SRS-013-FR-N-013). The entries of one task are judged in release order, so entry c + 1 is judged after entry c. The count rule and its two consequences are (approved), OI-DM-04 (D-DM-08).

### 4.5 Table Update That Keeps a Task, and One That Removes a Task

```mermaid
sequenceDiagram
  participant TM as Timer Master publication step
  participant OT as Owner table
  participant DM as Monitor with TT deadline source
  participant REP as TT miss reporter
  TM->>OT: new TT publication: owner of each slot, owner epoch + 1 where the owner changed
  alt the slot keeps its owner
    Note over DM: owner epoch unchanged: bound state and cursor continue, open Jobs are judged as usual, exactly once
  else the slot gets another owner or is freed, or the retire mark is set
    DM->>DM: entries from the cursor to the newest entry: closed_by_update
    Note over DM: the task becomes unbound. The counters start again when a new owner epoch arrives, not at the retire mark
    REP->>REP: counts of the owner that has left go to the node log, not to FaultMonitor
  end
```

Timer Master writes the owner table inside `set_schedule_table()` in the legacy mode and in the coordinator step of the handover in the 011 Phase 0 mode, never in the resident real-time thread (SRS-013-FR-N-008). The retire mark covers the legacy removal of a workload without a new publication (recovery STOP). At a retire mark the open entries are closed, but the counters stay with the owner epoch of the slot; they start again only when the next TT publication gives the slot a new owner epoch. In the Phase 0 mode no TT task is runnable at the switch, but a Job that is blocked, or whose worker is gone, can still be open; the same rule covers it (D-DM-11; SRS-013-FR-N-010, SRS-013-FR-N-014). [Current] `FaultMonitor::clear_state()` clears the report counts, the limits and the gate on every table apply (`timpani-n/src/fault_monitor.cpp`); P1 keeps this rule for a retained workload too (approved), OI-DM-09. The legacy race of issue #60 is inherited as OI-DM-13. [Current] In the legacy mode a release around a table publication may not be taken by the client (`sample-apps/src/libttsched.c`, `timpani-n/src/timer_master.cpp`; read from the code, not run). The publication makes a release that the client has not read yet stale for the library, so the release is never started. Such a release of a retained, bound task has a log entry and no end, so it is counted as `expired` at its `t_dl`. This design adds no rule for it; the limit belongs to OI-DM-13.

### 4.6 Start and Stop Order

```mermaid
sequenceDiagram
  participant M as TIMPANI-N main
  participant CO as TT completion object
  participant EV as Event runtime
  participant DM as Monitor thread
  participant REP as TT miss reporter
  M->>CO: create, or reuse in place, and initialize: magic value 0, all slots zeroed, new instance identifier, magic value valid
  Note over M: TT release log and owner table exist before the first table
  M->>EV: create the Event object, not in the 011 Phase 0 mode
  M->>DM: start with the fixed list: TT deadline source, and EVT deadline source if the Event object exists
  M->>EV: start the Event poller, if the Event object exists
  M->>REP: start the TT miss reporter
  Note over M,REP: operation
  M->>EV: stop the Event poller
  M->>REP: stop the TT miss reporter
  M->>DM: stop the monitor
  Note over M,REP: after the monitor has stopped: the two steps below, and their order is not fixed by this design
  M->>EV: remove the Event object
  M->>CO: set the magic value to 0
```

[Current] The Event runtime creates the Event object, then the monitor, then the poller, and TIMPANI-N does not start it in the 011 Phase 0 mode. [Current] At stop it stops the poller, then the monitor, and then removes the object (`timpani-n/src/evt_runtime.cpp`, `timpani-n/src/main.cpp`). In the design TIMPANI-N starts the monitor itself, and then the reporters (`EvtFaultPoller`, TT miss reporter). The stop order is the reporters, then the monitor. After the monitor has stopped, the Event object is removed and the magic value of the TT completion object is set to 0; the order of these two steps is not fixed by this design. For the poller, the monitor and the Event object this keeps the order of today. If the monitor does not start, the Event object is removed, as the 008 rule says (D-DM-03; SRS-013-FR-N-003). At every daemon start TIMPANI-N initializes the TT completion object: it sets the magic value to 0 first, zeroes all slots, writes a new instance identifier and then makes the magic value valid. TIMPANI-N writes the object only in this start step and when it stops; the step that sets the magic value to 0 comes after the monitor has stopped. The library checks the instance identifier at every bind, so after a restart it finds the new instance identifier and binds again. A Job that was open while the daemon was down is not judged in P1 (SRS-013-IF-001, SRS-013-IF-003). With the end write guard, a client of an earlier owner of the slot, and a client that took a Job before a daemon restart, cannot write into a slot that another owner or another daemon run uses, except in the window between the guard and the stores (LLD-013 §11). Two limits stay under OI-DM-12: an end write that passes the guard before the daemon initializes the slot and stores after it, and a task that waits only through the 009 wait functions, which binds again only after the application calls `ttsched_init()`.

## 5. Modes

| Mode | Deadline sources in the list | What is specific |
|:--|:--|:--|
| Legacy Timer Master threads | TT; EVT when the Event object exists | The release log writers are the per-CPU threads, serialized by the existing `schedule_mutex_`; [Current] the legacy release path takes this lock. The owner table is written inside `set_schedule_table()`. The retire mark covers a removal without a new publication. [Current] The TAI offset is read before every slot sleep. The race of issue #60 is inherited (OI-DM-13). A release around a table publication may not be taken by the client and is then counted as `expired` for a retained task (§4.5, OI-DM-13). |
| 011 Phase 0 resident thread | TT only | One writer of the release log, no lock. The owner table is written in the coordinator step of the handover. [Current] No Event object and no monitor thread exist in this mode; the monitor thread in this mode is (approved), OI-DM-03. [Current] The TAI offset is read once, when the resident thread starts. |
| Node without TT | TT; EVT when the Event object exists | Every slot is free, and a free slot is not scanned. The Event path runs as in 008. |
| Node without the Event object (the 011 Phase 0 mode, or the object was not created) | TT only | The monitor runs with the TT deadline source. No Event poller runs. |
| TT completion object not available | TT; EVT when the Event object exists | TIMPANI-N logs it, and the TT and Event operation continue. Every TT task is unbound: its releases are counted in `unbound`, and no TT deadline is judged (SRS-013-FR-N-018). A library that has not mapped the object writes nothing (SRS-013-FR-L-004). |

A TT task is bound when its client has written a bind word that is valid for the current owner of the slot (SRS-013-FR-N-009, SRS-013-FR-L-003). An unbound task (no process yet, or a client built with an older library) is not judged in any mode, and TIMPANI-N logs it once (D-DM-07). The list of deadline sources is fixed when the monitor starts; a mode does not change while the daemon runs.

## 6. EVT Deadline Source

The Event path keeps its rule, its record and its report path (D-DM-01; SRS-013-FR-N-004, SRS-013-IF-005). What moves is who starts the monitor thread and what the thread is given. Every cell of the column [Current] is a statement about the code of `develop_1.0` at `a912c6b`.

| Aspect | [Current] | Design |
|:--|:--|:--|
| Scan | `deadline_scan()` applies `timpani_evt_shm_mark_missed()` to every record of every slot of `/timpani_evt` that has a name, with one `CLOCK_MONOTONIC` time per scan (`timpani-n/src/deadline_monitor.cpp`). | The same scan, called by the monitor core as the EVT deadline source. |
| Verdict | MISSED is set by one compare-and-swap on the record word, once per Job (DDR-008 D-20 rules 5 and 6). | Unchanged. |
| Who creates the monitor | The Event runtime constructs `DeadlineMonitor` with the Event object (`timpani-n/src/evt_runtime.cpp`). | TIMPANI-N main starts it with a list of deadline sources (D-DM-03). |
| When there is no Event object | No monitor thread runs. | The monitor runs with the TT deadline source only. |
| Report | `EvtFaultPoller` reads the slot counters every 100 ms and reports through the common gate. | Unchanged. |
| Self-check | The monitor does not count its own late scans. | `scans` and `scan_overrun` are monitor counters and cover the whole scan (D-DM-13). |

## 7. Data-Driven (009)

- **L1 Pipeline Task as TT Job.** An L1 Pipeline Task is a TT Task. Each release that Timer Master publishes for it is a TT Job, and its end goes through the same internal end path of the library as an ordinary TT Job (D-DM-12 part (a); SRS-013-FR-L-006). [Current] The 009 wait functions `ttsched_wait_data` and `ttsched_wait_data_until` send the same marker as the ordinary wait (`sample-apps/src/libttsched.c`).
- **Withheld release.** A slot at which 009 withholds the release creates no TT Job. A missing release is the `DATA_TIMEOUT` and backlog topic of 009 Phase 2, not a deadline miss of this design.
- **Limit of P1.** This part is specified only. It can be shown on a target after the TIMPANI-N side of 009 exists. [Current] No file under `timpani-n/src` refers to `/timpani_data`.
- **No 009 change.** This design adds no field to `/timpani_data` and changes no public 009 function (SRS-013-FR-L-005, SRS-013-IF-005).

A chain deadline source is P2 and (open) with the 009 owner, OI-DM-08; it joins the list of deadline sources later. D-DM-12 part (b) fixes only what it will need, and REQ-013-CHN-003 lists these inputs. TIMPANI-O delivers the chain identity, its Source and Sink and the relative end-to-end deadline (a protobuf field, needs approval). The node computes `t_dl` = anchor time + `D_chain`. The chain instance identity includes the TT publication generation. The Sink writes an end record with `t_end`. A terminal Sink may attach `/timpani_data` read-only (LLD-009 §2.4; SRS-009 §2, SHM Writer Trust Boundary); REQ-009 CON-DD-07 keeps the write permissions of the three objects independent. The times are on `CLOCK_TAI` when the chain crosses nodes. The anchor time is (open); the recommendation of D-DM-12 part (c) is the anchor time of the Source Job (for an L1 Source the anchor time of its TT Job, D-DM-04; for an L2 Source the arrival).

## 8. Time Base

The monitor judges each record on the clock of its `t_dl` and converts nothing (D-DM-09; SRS-013-FR-G-009).

| Time | Clock | Who reads the clock | Marker |
|:--|:--|:--|:--|
| TT release sleep and `epoch_ns` | `CLOCK_REALTIME` | Timer Master | [Current]; unchanged in P1 |
| TT `t_dl` (`deadline_ns`) | `CLOCK_TAI`: period start + kernel TAI offset + D | Timer Master | (approved), OI-DM-14. The sum is planned slot start + kernel TAI offset + `deadline_us` of the slot; TIMPANI-O sends the matching `deadline_us` (D-DM-04). [Current] Planned slot start + kernel TAI offset + D |
| TT `t_end` | `CLOCK_TAI` | `libttsched`, at the end of the Job | (approved). [Current] The BPF program stamps the end with `bpf_ktime_get_tai_ns()`. |
| `now` of a TT verdict | `CLOCK_TAI` | Monitor, once per scan | None; new in this design |
| Event `t_arr`, `t_dl` and end | `CLOCK_MONOTONIC` | Poster and worker through `libtimpani_evt` | [Current]; unchanged |
| `now` of an Event verdict | `CLOCK_MONOTONIC` | Monitor, once per scan | [Current]; unchanged |
| Chain `t_dl` and `t_end` | `CLOCK_TAI` when the chain crosses nodes | Not defined | P2, (open) |

**P1 precondition.** The clocks are stepped, and the kernel TAI offset is set, only before scheduling starts; after that they are slewed only. A clock step or a change of the TAI offset during operation can give a false verdict in P1; detection and gating are P2, together with the Timer Master offset refresh (OI-DM-07). A nonzero TAI offset that is set before the start must give correct verdicts in P1 (AC-013-10). Application code reads no clock for the end of a TT Job.

## 9. Counting and Reporting

| Counter | Kept per | Meaning | Reported as DMISS |
|:--|:--|:--|:--|
| `released` | TT task | TT releases of the task | No |
| `on_time` | TT task | Jobs with a valid end and `t_end <= t_dl` | No |
| `late` | TT task | Jobs with a valid end and `t_end > t_dl` | Yes |
| `expired` | TT task | Jobs with no end at `now > t_dl` | Yes |
| `unjudged` | TT task | A release log entry or a completion record was overwritten before the verdict, an end stayed in progress, or the task is "not monitorable" | Never |
| `closed_by_update` | TT task | The releases that are not judged when the scan sees that the owner left its slot or that the retire mark is set: the open Jobs of the old owner, and any release logged for the slot before that scan | Never |
| `unbound` | TT task | Releases of a task with no bound client | Never |
| `scans`, `scan_overrun` | Monitor | Scans done, and scans that start more than one period late | Never |

- **Counters.** The counters are private memory of TIMPANI-N and go to the node log (SRS-013-FR-N-017). They hold every miss, also when the report path is down. The counters of a task start again only when the owner epoch of its slot changes; a retire mark does not reset them (§4.5). A task whose parameters the TT release log cannot hold is logged once per TT publication as "not monitorable" (SRS-013-FR-N-006, SRS-013-FR-N-015).
- **Reporter.** The TT miss reporter reads the owner epoch and the miss count of a slot as one consistent pair. For an increase under the owner that the owner table gives, it calls `add_dmiss` with the workload hash, the task hash and the increase (SRS-013-FR-N-016).
- **FaultMonitor entry.** The added public method `FaultMonitor::add_dmiss` is (approved), OI-DM-03. `add_dmiss` adds the increase to the per-task DMISS count under the existing mutex. After that the rule of today applies [Current]: a report when the count is greater than `current_limit` and the limit is greater than 0, once per workload through `DmissReportGate`, which TT and L2 use together (`timpani-n/src/fault_monitor.cpp`, `timpani-n/src/dmiss_report_gate.h`).
- **What Pullpiri sees.** Nothing new: the same FaultInfo message, FaultType DMISS, and the report unit of DDR-012 §4.3 and DDR-008 D-27. A report does not tell expiry and late end apart, and it carries no Job identity, no deadline and no end time (SRS-013-FR-G-005, SRS-013-IF-004). [Current] The message from TIMPANI-N to TIMPANI-O carries the time of the report (`timestamp_ns`, set when it is sent); the message to Pullpiri has no time field (`timpani-o/proto/node_control.proto`, `timpani-o/proto/schedinfo.proto`). What changes is which Jobs are counted: a TT Job that never ends and a release that never starts now count.
- **P2.** Miss detail in the report, a miss record queue and a retry of a lost report are P2 (D-DM-10). The Job identity, and a detection time towards Pullpiri, need a protobuf change. [Current] `FaultMonitor` clears its counts on every table apply (OI-DM-09).

## 10. Current Code and This Design

Every cell of the column [Current] is a statement about the code of `develop_1.0` at `a912c6b`.

| Area | [Current] | Design | Marker |
|:--|:--|:--|:--|
| TT judgment | Only at the end of a Job, in the BPF program `fentry/futex_wake`; an event only for a late end. A TT Job that never ends is never reported (`timpani-n/src/bpf/timpani.bpf.c`). | The monitor thread judges at `t_dl` and at the end (§4.1 to §4.4). | (approved); see the rows below |
| End of a TT Job | A marker system call at three call sites, at the next `ttsched_wait_*()` call; the BPF program reads the time (`sample-apps/src/libttsched.c`, `timpani-n/src/bpf/timpani.bpf.c`). | A completion record with `t_end` read by the library; one internal helper at the three call sites. | (approved), OI-DM-02 |
| Marker and hook | `sample-apps/src/tt_completion.h` calls itself an internal contract "to be replaced by #59". The hook needs `futex_wake` in kernel BTF, and its body runs on every `futex_wake()`. | Removed in the same step (D-DM-07 option B). | (approved), OI-DM-05 |
| Timer Master release path | Publishes the overwrite-only record `releases[idx]` and wakes the task, in both modes (`timpani-n/src/timer_master.cpp`). | Also one TT release log entry per release, wait-free stores only. `TimerMaster` gets the log and the owner table through a constructor argument or one added public method. | (approved), OI-DM-03 |
| `/timpani_ttsched` | 1296 bytes, version 2; the library maps it read-only (`sample-apps/src/libttsched.h`, `sample-apps/src/libttsched.c`). | Unchanged (SRS-013-IF-005). | None |
| Monitor thread | `DeadlineMonitor` takes only the Event object and is created only by the Event runtime, which is not started in the 011 Phase 0 mode (`timpani-n/src/deadline_monitor.h`, `timpani-n/src/evt_runtime.cpp`, `timpani-n/src/main.cpp`). | It takes a list of deadline sources and is started by TIMPANI-N main in every mode. | (approved), OI-DM-03: the changed constructor and the Phase 0 mode part |
| TT miss count | `FaultMonitor` counts each `FAULT_DMISS` event of the BPF ring buffer (`timpani-n/src/fault_monitor.cpp`). | The TT miss reporter adds counter increases through `add_dmiss`. The ring buffer stays for BUDGET_EXCEED (SRS-013-FR-B-002). | (approved) for `add_dmiss`, OI-DM-03 |
| Report rule | Count greater than `current_limit`, once per workload through `DmissReportGate`; `clear_state()` on every table apply. | Unchanged. | None in P1 (approved), OI-DM-09; a retained workload is 011 Phase 2 |
| Table update | TIMPANI-N keeps no record of a TT Job; the report counts are cleared on every table apply. | A Job stays with its task; the Jobs of an owner that left are closed without verdict (§4.5). | None; OI-DM-13 in the legacy mode |
| Clocks | TT release sleeps on `CLOCK_REALTIME`, TT deadline and BPF stamp on `CLOCK_TAI`, Event times on `CLOCK_MONOTONIC`. | Each record is judged on the clock of its `t_dl` (§8). | P1 precondition; P2 items in OI-DM-07 |
| Thread placement | No TIMPANI-N thread sets its own CPU affinity. | The monitor thread runs on a non-isolated CPU. | (approved), OI-DM-10: a CPU list in the service unit |
| Data-driven (009) | Only the client library side and a sample are in the code; no file under `timpani-n/src` refers to `/timpani_data`. | L1 Pipeline Task as TT Job, specified; chain deadline source in P2 (§7). | (open), OI-DM-08, for chains |
| TIMPANI-O admission and TIMPANI-N publication | TIMPANI-O places a slot against period start + D (`timpani-o/src/global_scheduler.cpp`); TIMPANI-N publishes slot start + D. | Period start + D in both: TIMPANI-O sends the time from the slot start to period start + D. The model does not depend on the value (D-DM-04). | (approved), OI-DM-14 |

The table is a starting point for the design. It is not a task list and not a statement that any row is built.

## 11. Traceability

| Section | SRS-013 requirements | Decision |
|:--|:--|:--|
| §2 Components | SRS-013-FR-G-006, SRS-013-FR-G-007, SRS-013-FR-N-001, SRS-013-FR-N-006, SRS-013-IF-002, SRS-013-IF-004, SRS-013-NFR-005 | D-DM-01, D-DM-03, D-DM-05, D-DM-06, D-DM-10 |
| §3 Threads | SRS-013-NFR-001, SRS-013-NFR-002, SRS-013-NFR-003, SRS-013-NFR-004 | D-DM-14 |
| §4.1 On-time end | SRS-013-FR-G-001, SRS-013-FR-G-002, SRS-013-FR-G-003, SRS-013-FR-N-005, SRS-013-FR-N-007, SRS-013-FR-N-011, SRS-013-FR-L-001 | D-DM-02, D-DM-04, D-DM-05, D-DM-06 |
| §4.2 Expiry and report | SRS-013-FR-N-002, SRS-013-FR-N-011, SRS-013-FR-N-016 | D-DM-02, D-DM-03, D-DM-10 |
| §4.3 Late end, end in progress | SRS-013-FR-G-004, SRS-013-FR-N-012, SRS-013-FR-L-002 | D-DM-06 |
| §4.4 Overrun | SRS-013-FR-N-013 | D-DM-08 |
| §4.5 Table update | SRS-013-FR-N-008, SRS-013-FR-N-010, SRS-013-FR-N-014 | D-DM-11 |
| §4.6 Start and stop | SRS-013-FR-N-003, SRS-013-IF-001, SRS-013-IF-003 | D-DM-03, D-DM-06 |
| §5 Modes | SRS-013-FR-N-003, SRS-013-FR-N-009, SRS-013-FR-N-018, SRS-013-FR-L-003, SRS-013-FR-L-004 | D-DM-03, D-DM-07 |
| §6 EVT deadline source | SRS-013-FR-G-003, SRS-013-FR-N-001, SRS-013-FR-N-004, SRS-013-IF-005 | D-DM-01, D-DM-03 |
| §7 Data-driven | SRS-013-FR-L-005, SRS-013-FR-L-006, SRS-013-IF-005 | D-DM-12 |
| §8 Time base | SRS-013-FR-G-009 | D-DM-09 |
| §9 Counting and reporting | SRS-013-FR-G-005, SRS-013-FR-G-008, SRS-013-FR-N-015, SRS-013-FR-N-016, SRS-013-FR-N-017, SRS-013-IF-004 | D-DM-10, D-DM-13 |
| §10 Current code and this design | SRS-013-FR-L-007, SRS-013-FR-B-001, SRS-013-FR-B-002, SRS-013-FR-O-001 | D-DM-04, D-DM-07 |

Every requirement of SRS-013 appears in at least one row. The acceptance criteria are in REQ-013 §5.

## 12. Open Items

This document defines no item. The items OI-DM-01 to OI-DM-14 and their decisions are in REQ-013 §11. The list names the sections of this document that an item touches.

- OI-DM-02, OI-DM-03 and OI-DM-05 (approvals; option B): every part marked (approved) in §1, §2, §3, §5, §8, §9 and §10.
- OI-DM-04 (TT overrun count rule): §4.4. OI-DM-06 (target PoC): §3 and every (candidate) number, among them `REL_LOG_DEPTH` and `ring_depth` in §2. OI-DM-07 (clock items of P2): §8. OI-DM-08 (chains, with the 009 owner): §7.
- OI-DM-09 and OI-DM-13 (table update): §4.5, §5 and §9. OI-DM-10 (placement of the monitor thread): §1.2 and §3. OI-DM-11 and OI-DM-12 (trust boundary; task with no bound client, daemon down, worker exit): §2, §4.6 and §5.
- OI-DM-01 and OI-DM-14 (number and name of the set; reference point of the TT deadline): the file name and the IDs; the value of the TT `t_dl` in §8 and §10.

## Revision History

| Version | Date | Change |
|:--|:--|:--|
| 0.1 | 2026-12-25 | First draft for review (issue #59). |
| 0.2 | 2026-12-28 | Project Leader decisions on OI-DM-01 to OI-DM-14 recorded (REQ-013 §11). |
| 0.3 | 2026-12-30 | TT deadline value described as set by TIMPANI-O (period start + D, PR #134); state of the implementation updated. |
