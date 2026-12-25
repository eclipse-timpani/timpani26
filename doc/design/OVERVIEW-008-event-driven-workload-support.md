<!--
SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
SPDX-License-Identifier: MIT
-->

# Event-Driven Workload Support — Overview and Document Map

| Item | Content |
|:--|:--|
| Purpose | Show how feature 008 looks as a whole, and which document answers which question |
| Audience | Owners of architecture, scheduler, application, and verification |
| Basis | `develop_1.0` at `35e7e6e` (2026-12-17) and the 008 documents (REQ-008, SRS-008, DDR-008, HLD-008, LLD-008, STATUS-008). These documents take precedence |
| Status | P1 is implemented and merged. The present state is in [STATUS-008](STATUS-008-event-driven-workload-support.md) |
| Revision | On 2026-11-17, the document was reorganized concisely for the review. On 2026-11-18, the terms were aligned with the formal documents, and the decisions of the Project Leader (author) were reflected: the P1/P2 scope, the division of responsibility between CBS budget management and Event/Job management, and the P1 policy boundary. The $L_{post}$ upper bound was kept as a requirement that TIMPANI enforces in the reference poster configuration, and the assumption that the deployment satisfies that configuration was added as A-10. On 2026-11-19, the distinction between budget exhaustion and actual throttling was reflected in the figure, the explanation, and the verification plan. On 2026-11-24, the document was synchronized with the latest documents (budget exhaustion and throttle terms, the link to the App Developer Guide, and the notation of the rationale section). On 2026-11-26, the poster and producer terms were cleaned up and the definitions of the two terms were added to the Terms section. On the same day, the final review corrections of the formal documents (counting by kind of rejection, the Jobs covered by the response time statistics, the overrun allowance in the consumption bounds, the Job log entry, and others; the full list is in the change history of each document) were included in the basis. On 2026-12-08, the subsection [Role of the TIMPANI-N daemon in the Event path (P1 as implemented)](#role-of-timpani-n-in-the-event-path) was added to §3, with one row on daemon restart in the P1 Limitations table. On 2026-12-17, after the merge of P1, the document got its present role (overview and map of the documents): the review order, the review notes and the decision list were removed, the names and the behaviour were aligned with the merged code and DDR-008 D-25 to D-29, and the present state is left to STATUS-008 |

## Document Map

| Document | Question it answers (one fact lives in one document, the others link to it) |
|:--|:--|
| [REQ-008](REQ-008-event-driven-workload-support.md) · [SRS-008](SRS-008-event-driven-workload-support.md) · [DDR-008](DDR-008-event-driven-workload-support.md) · [HLD-008](HLD-008-event-driven-workload-support.md) · [LLD-008](LLD-008-event-driven-workload-support.md) | What must hold, and why. HLD-008 and LLD-008 keep the proposal names in their body; their section "P1 as Implemented" maps them to the merged names. DDR-008 §2.0 gives the state of D-01 to D-24 |
| [STATUS-008](STATUS-008-event-driven-workload-support.md) | What is built, and what has been shown on a target |
| OVERVIEW-008 (this document) | How the whole looks; map of the documents |
| [GUIDE-008](GUIDE-008-event-driven-app-developer-guide.md) | How to write an application |
| [Run guide](../docs/run-guide-008-event-driven.md) | How to run the samples, what you see, how to diagnose |
| Explain mode (`timpani-n/tests/explain/README.md`; not yet in `develop_1.0`) | What happens step by step in the model |
| Target verification tools (`scripts/target-verify/README.md`; not yet in `develop_1.0`) | Automatic checks on a device |
| [P1-008](P1-008-event-job-contract-amendment.md) | The agreement record of 2026-11-11 (history) |
| [DDR-007 §4.3.1](DDR-007-tt-cbs-integrated-scheduling.md#431-tt-slot-end-enforcement--2026-11-12-weekly-follow-up-design) | Related: P2 TT time boundary design |
| [DDR-005](DDR-005-sched-ext-bpf-scheduler.md) · [DDR-011](DDR-011-runtime-table-update.md) · [DDR-012 §4.4](DDR-012-fault-management.md#44-2026-11-12-weekly-follow-up--separating-affected-task-and-causing-task-for-review) | Related: BPF enforcement, runtime table update (Phase 0 is L1 TT, CBS is Phase 1), distinction between cause and affected task |

> **Status of This Document**
> - **Present state (2026-12-17).** P1 is implemented and merged in `develop_1.0` (PR #87, #104 and #105). [STATUS-008](STATUS-008-event-driven-workload-support.md) gives, per requirement and per acceptance criterion, what is built and what was shown on a target, and its §4 lists what is open in P1. The target runs ran on trees before the merge; `develop_1.0` itself has had no target run.
> - Explanatory summary. The 008 documents take precedence. Numbers marked *(candidate)* are not fixed by measurement; the quantitative bounds and their measurement are P2 (DDR-008 D-26).
> - The [FCW HTML figure](../../Radar-FCW-P1-event-job-contract.html) is outdated.
> - Discussion: [Issue #53](https://github.com/eclipse-timpani/timpani26/issues/53) ·
> [DDR-008 §3.5](DDR-008-event-driven-workload-support.md#35-reflection-of-the-2026-11-12-weekly-and-phase-determination) · [Discussion #4](https://github.com/eclipse-timpani/timpani26/discussions/4)

## Terms

The terms and definitions follow the [common definitions in REQ-008 §2](REQ-008-event-driven-workload-support.md#2-conceptual-model-common-eventjob-model). This overview and the detailed documents use the same terms and do not define separate translated names or app categories. Admission is the pre-scheduling schedulability check on the target CPU for placement, and it differs from the project approval (Project Leader approval).

- **L1 / L2:** L1 is a TT (Time-Triggered) task, and L2 is a CBS (Constant Bandwidth Server) task. MIT is the minimum inter-arrival time of the same source.
- **P1 / P2:** Stages of Event-Job support (different from the Phase in other DDRs). **TIMPANI-O / TIMPANI-N:** schedule computation / node execution and monitoring.
- **CBS:** It is not Linux `SCHED_DEADLINE`; TIMPANI implements it directly inside `sched_ext`.
- **Budget exhaustion / throttle:** The state in which the remaining budget is 0 after a charge / BPF preventing additional execution of a runnable task whose remaining budget is 0. Exhaustion alone is not throttling (REQ-008 terms, PRT-001).
- **Poster / producer:** The poster is the thread or process that calls post for an Event source, and the producer is the party that creates the input to be posted to an Event source. The two can be the same or different.
- **Other abbreviations:** DMISS (deadline miss), IRQ/ISR (interrupt), CAN, SHM (shared memory), futex (sleep and wake-up), CAS (conditional atomic operation).
- PoC (trial), FCW (forward collision warning), E2E (end to end), SOME/IP (communication protocol), BPF (in-kernel program), PID/TID, cgroup, cpuset, HZ (timer tick), PREEMPT_RT (real-time preemption).

## 1. Goals and Scope of Responsibility

- **What and how:** Manages **apps that run only when an external input arrives**, such as socket or CAN input. Each accepted input is an **Event**, and the processing of one Event is a **Job**. The explicit Event connection uses the same queue and rules (post → Event wait → done).
- **TIMPANI boundary:** It does not interpret the message meaning (payload). It enforces the CPU budget and monitors the deadline of each Event.
- **P1 goal:** basic event-driven operation. One Event gives one Job, and a deadline miss (DMISS), a budget exceed (BUDGET_EXCEED) and an MIT violation are detected, counted and reported. **P2:** everything beyond detecting and reporting: cause, reaction and recovery, time isolation, diagnosis, and quantitative bounds (DDR-008 D-26).

| Layer | Responsibility |
|:--|:--|
| **App input adapter** | Interprets input, records arrival time, posts Events |
| **Common Event layer** (`libtimpani_evt` + `/timpani_evt`) | Accept or reject, fixed-size queue, delivery of data, identifiers, and times |
| **TIMPANI** | CPU placement of L2 workers·CBS budget enforcement·execution observation; per-Event deadline monitoring·basic reporting |
| **Out of scope** | IRQ/ISR, middleware internal threads, the whole path from remote transmission to device reflection |

### Two Responsibilities of the Same L2 Worker and App Connection

Both responsibilities apply to the same L2 worker. They do not mean the type, class, or mode of an app, or two parts of an app. **Explicit Event connection** is the means of providing the information needed for Event/Job management.

| Responsibility | Role | App connection requirement |
|:--|:--|:--|
| **CBS budget management** | Charges and replenishes CPU budget per replenishment window, and throttles a task that tries to run further without remaining budget. CPU pinning and BPF execution-interval observation are common mechanisms related to this | Match the worker comm (thread name) with `task_id`. Event API connection is not required |
| **Event/Job management** | Event acceptance/rejection·identification·queue management·explicit Job lifecycle·arrival-based MIT counting·deadline monitoring | Post from the input adapter, and connect Event wait → processing → done on the same worker |

- **Same API, same contract:** Uses `timpani_evt_open/post/wait/done` of `libtimpani_evt` (DDR-008 D-25) and the rules of HLD-008 §8.1. Posts happen at the arrival point. One worker per source processes the Event and must always call `done()` afterward. The rule that the app does not directly set policy, priority, or affinity applies to the registered L2 worker. Where and what to call, and the development procedure, are summarized in the [App Developer Guide](GUIDE-008-event-driven-app-developer-guide.md).
- Even without an explicit Event connection, the CBS budget management, CPU pinning, and execution-interval observation of the same worker are kept. However, the Event arrival time, the MIT count, and other input metadata cannot be obtained, so the Event/Job deadline is not monitored, and it is not estimated from BPF observation. Even when a connected source has no input for a while, L2 is not reclassified. Existing compatibility and optional connection are kept, and automatic connection without app changes is not a P1 guarantee.
- **Posting (post) is done by the input adapter.** The default is the same app process, and a process with SHM write permission on the same host is also allowed in P1 (HLD-008 H-1).

**Project Leader (author) decision on P1 scope:** A registered L2 worker runs under the BPF scheduler in TIMPANI-N kernel space as `SCHED_EXT`/CBS. Selection and management of the scheduling policy of the input adapter and other app threads are outside the P1 scope. This does not mean that checking the allowed CPUs of the worker or verifying the placement environment is excluded. `post()` runs on the poster thread, and `wait()`, processing, and `done()` run on the worker. SHM is a shared data structure, not a scheduling target.

**cgroup placement:** cgroup and cpuset placement is the responsibility of the system and Pullpiri. In P1, TIMPANI-N must check before binding that the assigned CPU is in the worker's allowed CPU set, and if it is not, it must not bind and must record an explicit error (REQ-008 CBS-008). This check is not built (P1, open: STATUS-008 §4). The L2 binding path does not change the cgroup or the affinity of a thread, and TIMPANI-N has no function that moves a thread to another cgroup ([DDR-008 D-24](DDR-008-event-driven-workload-support.md#d-24-application-abstraction-and-execution-environment-assumptions--p1)).

## 2. Event and Job

| Concept | Meaning |
|:--|:--|
| **Event source** | Input source. P1 has one per L2 task and one consuming worker. It is identified by `(workload_id, task_id)`, and task_id is a name of 15 B or less that is unique within the node |
| **Event** | One **accepted** input. `(gen, seq)`, arrival time, fixed absolute deadline, payload |
| **Job** | Processing of one Event. The worker starts it, and the worker ends it or TIMPANI closes it. One-to-one with the Event |

```
L2 task    = scheduling contract (task_id, C, D, MIT, assigned CPU, CBS server)   ← registered in the table
 └─ L2 worker = one actual thread bound to the contract                            ← long-lived
     └─ Job    = processing of one Event (wait → processing → done)                ← one per Event

time →   wake-up                                                 sleep
Worker   |=== Job #1 (seq=1) ===|=== Job #2 (seq=2) ===|  (no waiting Event)
BPF      |<------------------- one execution interval ----------------------->|
CPU budget|<----------- continuously charged against the same CBS budget (not granted anew for each Job) ---->|
```

- **One Event, one Job:** A Job processes only one Event and does not batch Events together. An Event that arrives during processing remains in the queue and is handed to the worker in FIFO order (order of posting) within the source.
- After finishing, if there is a waiting Event, the worker does not sleep and starts the Job for the oldest Event.
- Sleep, preemption, and blocking are not Job boundaries. Resuming after blocking is not a new Job, and that time is included in response time R.
- **Job results:** `COMPLETED` (completed), `DISCARDED` (discarded by the app), `CANCELLED` (closed by TIMPANI before start), `ABANDONED` (closed by TIMPANI during execution). `MISSED` is a deadline result attached separately.
- Termination at or before $t_{dl}$ is not a failure, and termination after it is a failure. A failure once set is not cleared. Only treating a close by TIMPANI before the deadline as a separate result is subject to interpretation check (REQ-008 OI-21, open).
- **`gen`:** Binding generation number (64-bit). The upper 32 bits are the lower 32 bits of the SHM `instance_id`, and the lower 32 bits are `bind_gen` (DDR-008 D-03, [LLD-008](LLD-008-event-driven-workload-support.md) §5.6).
- A new `gen` arises when the worker is bound to `SCHED_EXT` and activates a slot, and it does not arise from table application alone. The monitor and fault report look only at the current `gen` (D-17 (c), D-19).
- A new `gen` arises in these cases: worker rebinding, re-application of a table whose parameters changed (rebinding after re-registration), re-adding a workload, and TIMPANI-N restart. It does not arise in these cases: republication of a table with the same parameters, republication of TT only, and during a daemon outage.
- Before creating a new `gen`, close the previous unfinished Events (CANCELLED if waiting, ABANDONED if processing).
- The `gen` of one Event does not change. If the same input is posted again at a rebinding boundary, it becomes a **separate Event** with a new `gen`.
- Preventing duplicate processing is the responsibility of the app (GUIDE-008 Chapter 6). Whether a re-post keeps the original arrival time is open (H-20, OI-24).

| Symbol | Meaning |
|:--|:--|
| $t_{arr}$ / $t_{dl}$ | Arrival time / absolute deadline $t_{arr}+D$. Fixed when accepted, and not extended |
| $t_{begin}$ / $t_{end}$ | Job start / time of the worker's explicit termination or of TIMPANI's close (the completion point is subject to interpretation check, OI-20). P1 keeps no per-Job times: Job records are P2 (DDR-008 D-26) |
| $R=t_{end}-t_{arr}$ | Response time (including waiting, preemption, and throttling). Differs from the declared field `runtime` |
| $C$ / $D$ | Declared worst-case execution time of one Job under normal conditions (`runtime`). Granted as the server budget $C_s=C$ in every replenishment window / relative deadline from arrival to completion |
| $MIT$ / $T_s$ | Minimum inter-arrival time of the same source / CBS budget replenishment period. In P1, $T_s = MIT$ = the task `period` (DDR-008 D-29) |

## 3. Structure and Roles

```mermaid
flowchart TB
    A["Input adapter (SOME/IP · CAN)<br/>Input interpretation · arrival time"]
    W["L2 worker<br/>wait → processing → done"]
    Q["Common Event layer (libtimpani_evt · /timpani_evt)<br/>Event queue · Job state"]
    TO["TIMPANI-O<br/>Admission · CPU placement"]
    subgraph N["TIMPANI-N"]
        TN["Userspace<br/>Binding · deadline monitoring · basic reporting"]
        B["Kernel space: BPF (sched_ext)<br/>CBS budget · execution-interval observation"]
    end
    A -->|"post"| Q
    W -->|"Event wait · done"| Q
    Q -.->|"futex wake-up"| W
    TO -->|"schedule table"| TN
    TN -->|"slot · gen · periodic scan"| Q
    TN -->|"budget · assigned CPU"| B
    B ==>|"CPU assignment · execution · throttle"| W
```

**How to read the lines:** Solid line = call and data, dotted line = wake-up, thick line = BPF scheduling control.

| Component | Role | What It Does Not Do |
|:--|:--|:--|
| **Pullpiri / app declaration** | Execution requirements·budget·deadline·minimum interval·reporting threshold, cgroup placement | None |
| **TIMPANI-O** | Input validation·admission (per-CPU utilization and parameters), CPU placement, CBS configuration·schedule table | None |
| **TIMPANI-N userspace** | Worker binding (late binding included)·generation, BPF initial setup, waking the Replenisher, deadline monitoring·basic fault reporting | Automatic cancellation |
| **TIMPANI-N kernel space (BPF)** | CBS budget charge·budget replenishment·throttle·promotion, CPU pinning, TT protection, execution-interval observation | Job deadline determination, MIT check |
| **libtimpani_evt + `/timpani_evt`** | Fixed-size queue, post·Event wait·done, identifiers·times·payload, MIT violation count | CPU budget enforcement·scheduling |
| **App adapter and worker** | Declaration of the arrival boundary·input interpretation·post / processing of one Event·explicit termination | Direct setting of the scheduling policy·affinity of the registered L2 worker |

- **BPF does not know about Jobs.** It handles wake-up and sleep transitions, CBS budget, CPU pinning, TT protection, and execution order.
- The DeadlineMonitor in **TIMPANI-N userspace** directly monitors the common queue. The BPF scheduler is also a TIMPANI-N component, but it is a program that runs in the kernel, not a separate userspace process.
- The API and the object are decided in DDR-008 D-25, and the protobuf scope in D-29. Since PR #89 of feature 009, `timpani_evt_init()` also looks read-only at the 009 and 011 objects, and `timpani_evt_wait()` returns `E_STATE` when the task is bound to the Phase 0 009 Data protocol (DDR-008 D-25, GUIDE-008 Chapter 5).

### Role of TIMPANI-N in the Event Path

TIMPANI-N userspace creates and owns `/timpani_evt`. The app reaches it only through `libtimpani_evt`. The table below is the behaviour of the merged code. libttsched and `/timpani_ttsched` stay TT-only.

| Moment | What TIMPANI-N does | What the app sees |
|:--|:--|:--|
| TIMPANI-N start | Removes a leftover `/timpani_evt` without a closing sweep. Creates a new one (mode 0666, 32 slots, queue depth 8) with a new `instance_id`. Starts DeadlineMonitor and the fault poller. Not started with `--runtime-table-update-phase0`. If the object cannot be created, it logs the reason. If DeadlineMonitor or the poller cannot start, the object is removed again. In both cases every source stays inactive, and TT and CBS run on | `timpani_evt_init()` maps the object if it exists. `post` and `wait` return `E_INACTIVE` until the source is active |
| Table receipt | Pins each CBS `task_id` of the table to a slot. A name keeps its slot for the life of TIMPANI-N. A 33rd distinct name gets no slot, and the table apply reports "CBS Event slot not available". A `task_id` of 16 bytes or more gets the same error | No change yet |
| Worker bound | At each table apply, looks up the worker by name (= `task_id`) in `/proc`: a process name first, then a thread name. A name that is not found is not an apply error: TIMPANI-N keeps it, looks for it once per second, and applies the stored table again when it appears (late binding). If that source was active, it is deactivated as in the removal row; the same holds when the BPF update or the switch to `SCHED_EXT` fails. After the worker is switched to `SCHED_EXT`, it activates the slot: new `gen`, D = `deadline_us` (TIMPANI-O uses the period when Pullpiri gives 0), MIT = `period_us`, then wakes the slot | `post` is accepted from now. A post before activation returns `E_INACTIVE` |
| While running | DeadlineMonitor (one thread, scan 1 ms, `SCHED_FIFO` 97 *(both candidates)*) sets MISSED on a QUEUED or RUNNING record of the current `gen` when `now > t_dl`. The miss count rises once per Job, by whoever sets MISSED first: DeadlineMonitor, a late `done()`, or the close rule at deactivation or re-activation. The fault poller (100 ms *(candidate)*) compares the miss count of each source with its nonzero `current_limit` (Pullpiri `max_dmiss`). `DMISS` is sent once per workload, for the first task, TT or L2, that passes its limit (DDR-008 D-27); later misses are only logged. With limit 0 it only logs each growth. It sends at most one `MIT_VIOLATION` per window of length `period_us`, when the window ends; a pending window is dropped when the source is deactivated. Queue overflow is a log line only. `BUDGET_EXCEED` comes from the existing BPF fault path, not from this path | `post` counts an MIT violation and still accepts the Event. The Job is not cancelled |
| Same table again | Same D, period and worker: nothing is written to the object. Only the DMISS limit and the report identity (`workload_id` and hashes) are updated. A new table opens the per-workload DMISS gate again, but a retained source that already reported does not report again (DDR-008 D-27) | Queued Events stay |
| Table with a new D, period or worker (a restarted worker included) | Re-activates the slot with a new `gen`: QUEUED records become CANCELLED, a RUNNING record becomes ABANDONED. DMISS counting starts a new registration | Queued Events are cancelled. `done()` of the abandoned Job returns `E_INACTIVE` |
| Table update without the entry, or recovery STOP | Deactivates the source: no new post passes, QUEUED records become CANCELLED, a RUNNING record is kept, waiters are woken. No further report for this source. After a recovery STOP the stored table is dropped, so late binding ends until the next table | `post` returns `E_INACTIVE`. `wait` returns `E_INACTIVE` after a 10 ms back-off. A RUNNING Job can still end with `done()` |
| Shutdown | Stops the poller and DeadlineMonitor, deactivates every active slot as in the row above, and removes `/timpani_evt` | Same as the row above, for every source |
| Clean stop, then restart | As in Shutdown, then as in TIMPANI-N start. A source is active again only after TIMPANI-O sends a table and the worker exists | `post` and `wait` on the old object return `E_INACTIVE`. `timpani_evt_init()` moves the process to the new object |
| TIMPANI-N killed, then restarted | While it is down, no deadline is scanned and nothing is reported. The restart removes the old object without a closing sweep and creates a new one with a new `instance_id`. A source is active again only after TIMPANI-O sends a table and the worker exists | The old slots stay active: posts are accepted, but nothing is monitored or reported, and the return codes do not show it. A process moves to the new object only when it calls `timpani_evt_init()` |

**What TIMPANI-N does not do in P1**

- No closing sweep of an old object (P1, open: STATUS-008 §4). Open Jobs of the old object are not determined, and no `DETECTED_LATE` is set (P2).
- No miss detail record and no flags (`THROTTLED`, `NOT_STARTED` and others); they are P2 (DDR-008 D-26). The FaultInfo of an Event source carries the type, the identity and the count.
- No cancel of a missed Job, no cause analysis, no reaction and no recovery. It counts and reports.
- No detection that a bound worker has ended (recorded P1 limit, DDR-008 D-26). A restarted worker is bound again only at the next table apply.
- No CPU placement of DeadlineMonitor. The design puts it on a non-isolated CPU (SRS-008 FR-N-027(a)); the code sets only the priority, so the thread runs on the CPUs the timpani-n process is allowed to use. The deployment must keep timpani-n on non-isolated CPUs.
- No check that the assigned CPU is in the worker's allowed CPU set (P1, open).
- Queue overflow is not sent to TIMPANI-O or Pullpiri.
- TimerMaster, libttsched and `/timpani_ttsched` take no part in the Event path.

## 4. Flow of One Event and Deadline Monitoring

```mermaid
sequenceDiagram
    box L2 app (userspace)
        participant A as Input adapter thread
        participant W as L2 worker thread
    end
    participant Q as libtimpani_evt + /timpani_evt common queue
    box timpani-n (userspace)
        participant DM as DeadlineMonitor
        participant FM as fault poller / reporting path
    end
    box timpani-n (kernel space)
        participant B as BPF scheduler (sched_ext)
    end
    Note over W,Q: API runs on the calling app thread, SHM is a shared data structure
    W->>Q: Event wait wait(): if no Event, futex wait
    A->>Q: post(t_arr, payload)
    alt accept
        Note over A,Q: Event and fixed deadline recorded inside post (QUEUED)
        par Worker execution
            Q-->>W: futex wake-up request
            Note over W,B: Kernel switches the worker to runnable state
            opt Remaining budget is 0 even after applying activation replenishment
                B-->>W: Throttle before additional execution<br/>BUDGET_EXCEED once per entry, then promotion to the back of the queue after replenishment
            end
            B->>W: Dispatch worker that has budget
            W->>Q: Inside wait: Job-start state transition (CAS: QUEUED → RUNNING)
            Q-->>W: wait returns: Event handed over, app processing starts
            opt Worker is still runnable after budget exhaustion
                B-->>W: Throttle before additional execution<br/>BUDGET_EXCEED once per entry, then promotion to the back of the queue after replenishment
            end
            W->>Q: Termination done(): record COMPLETED or DISCARDED
            Note over W,Q: Next wait call. If an Event exists, the next Job starts without sleeping
        and Independent periodic deadline monitoring
            loop Check all records in each scan period
                DM->>Q: Read state word, gen, t_dl
                Q-->>DM: Current record values
                DM->>DM: Is it the current generation and QUEUED or RUNNING?<br/>Is MISSED unset and now > t_dl?
                opt All conditions are met
                    DM->>Q: CAS the state word read, as the expected value<br/>Keep the lifecycle and set the MISSED flag
                    Q-->>DM: CAS success or failure
                    alt CAS success: this party is the first to detect
                        DM->>Q: Increment cumulative missed count (once per Job)
                        Note over DM,FM: No miss detail record in P1 (P2).<br/>The fault poller reads the missed count each poll period
                    else CAS failure: another path changed the record
                        DM->>DM: Re-read the current values and re-evaluate the conditions<br/>Not counted in this failed attempt
                    end
                end
            end
        end
    else rejection
        Q-->>A: E_INACTIVE / E_FULL / E_INVAL
    end
```

- **Event wait (wait)** is a library function that the worker calls. If no Event exists, it sleeps. If an Event exists, it confirms the Job start within the same call, hands over the Event, and then returns. If an Event already exists, it does not sleep. There is no separate acquisition API or second queue.
- **Job-start state transition (CAS)** is a step inside wait. It is an atomic conditional update that changes `QUEUED → RUNNING` only when the state word read earlier equals the current value. After success, it returns the identifier, the time, and the payload. It is not an operation that assigns a CPU.
- **CAS(compare-and-swap)** is an atomic operation that changes the current value to a new value only when the current value equals the expected value. No other thread can intervene between the comparison and the change. If the values differ, it does not change anything and fails, and the caller checks the current value again. The Job-start CAS and the deadline-miss marking CAS use the same operation for different purposes. Both must maintain the consistency of generation, identity, state, and existing flags (detailed layout is in LLD-008).
- **QUEUED** is a record that has been accepted but whose Job processing has not yet started. **RUNNING** is a record for which the worker has confirmed the Job start and has not yet ended. Neither means membership of a BPF run queue or the current CPU execution state. RUNNING is still kept during preemption, throttling, or blocking within a Job.
- **The lifecycle and the deadline result are separate.** The non-terminal states are QUEUED and RUNNING. The terminal states are COMPLETED, DISCARDED, CANCELLED, and ABANDONED. MISSED is not a terminal state but a separate flag, so `RUNNING + MISSED` and `COMPLETED + MISSED` are possible. Detecting a miss alone does not end a Job.
- The two parallel flows in the figure show that monitoring is independent of the execution stage of the worker. The DeadlineMonitor is a separate thread in TIMPANI-N userspace, and it detects the passing of the deadline even if the worker has never run in the QUEUED state. CAS success does not mean that the detailed report was delivered successfully. MISSED can also be set on a late termination or cleanup path, and the detailed race rules for monitoring and termination transitions follow HLD-008 and LLD-008.
- A wake-up does not disappear. Even if an Event arrives just before sleeping, the wake-up counter (`counter`) has already been raised.
- The wake-up counter is also raised on activation, deactivation, and close, so a woken worker checks the queue again and sleeps again if there is none.
- **Queue record 128 B, depth 8, inline payload 64 B** (approved P1 build values that can change after measurement, DDR-008 D-25). The app passes `t_arr`, `payload`, and `len`, and `libtimpani_evt` fills in `(gen, seq)`, the absolute deadline, and QUEUED.
- **Rejection codes:** `E_INACTIVE` (connection inactive), `E_FULL` (queue full), `E_INVAL` (invalid input). A rejected input is not an Event.
- `E_FULL` is a rejection before acceptance and is counted as overflow. Even when the queue is full, an accepted Event is not dropped.
- **DeadlineMonitor** does not wait for completion. From the moment of acceptance, it monitors waiting, execution, preemption, throttling, and idle states alike.
- A failure is counted once per Job, and it is not automatically cancelled. The race rule between reading the completion time and recording the state is subject to interpretation check (DDR-008 D-20 rule 6, REQ-008 OI-20).

**Absolute deadline timer alternative (not selected):** The figure above and the current design baseline are the periodic scan. The other method discussed sets an absolute timer at the fixed $t_{dl}=t_{arr}+D$, and at expiry it checks whether the same `(gen, seq)` is still unfinished. It can also be built with a min-heap and one timer for the earliest deadline, but it additionally requires handling a notification and reset race when an earlier Event is posted. The timer expiry time and the time when the monitoring thread actually runs are different, and the current boundary condition is $now>t_{dl}$. A Job that ends after $t_{dl}$ must be recorded as a miss on the termination path even before the expiry check. The timer also does not resolve the race of completion time and state publication in OI-20, so it is not treated as a decision that replaces the existing periodic scan or as a delay guarantee (DDR-008 D-20·F-10, REQ-008 OI-22).

## 5. CPU Budget and Admission

### 5.1 Budget Replenishment Rules

Basic conditions: $0<C_i\le D_i\le MIT_i$, and in P1 $T_s = MIT_i$ = `period` (DDR-008 D-29). TIMPANI-O checks the first condition (SRS-008 FR-O-003).

- At activation, if the previous replenishment window has ended (including the tolerance `tol`), the budget is replenished to $C$ and a new window is opened.
- **Budget exhaustion and throttling are different.** Exhausting the budget exactly and then sleeping does not throttle. If the remaining budget is 0 and the server can still run, or if the budget is still 0 after the activation replenishment is applied on wake-up, the server is throttled before any additional execution. `done()` alone does not mean sleep. `BUDGET_EXCEED` is emitted once per actual throttle entry, and it does not mean a positive overrun (SRS-008 FR-B-013).
- A throttled server is replenished after the end of the existing window, and on promotion it moves to the **back** of the run queue.
- An active server that is not in the throttled state is not replenished merely because its window ends, and a change of Job is also not a trigger for budget replenishment.
- Replenishment and promotion are performed by BPF.
- So that an already throttled server can be promoted in time even without other scheduler activity, the Replenisher thread of TIMPANI-N runs the BPF program `timpani_replenish_kick` at the replenishment time, which kicks the assigned CPU (DDR-008 D-07). It does not change the budget state directly.

### 5.2 Admission: Sufficient Condition

In P1, admission is the per-CPU utilization bound and the parameter checks of TIMPANI-O (DDR-008 §2.0, D-09). The formula below is condition (3) of DDR-008 D-09, the deadline condition with the FIFO blocking sum. It is P2 (DDR-008 D-26; SRS-008 §1.6 FR-O-013, formula 1), and the code does not compute it. It is a sufficient condition, not a proof: when it is satisfied, deadlines are kept within the range in which the preconditions and measured values hold, and failing it does not by itself mean failure.
The sum of the four terms on the left must be less than or equal to $D_i$, and $D_i \le MIT_i$ and $T_s \le MIT_i$ must also hold.

$$
C_i + B_{tt}(k,D_i) + L_{del\_max} + \sum_{j \ne i}\left(C_j + \delta_{ovr}\right) \le D_i
$$

| Term | Meaning |
|:--|:--|
| $C_i$ | $C$ of the L2 $i$ under check. Equal to the server budget granted in each replenishment window |
| $B_{tt}(k,D_i)$ | Maximum TT occupancy time within an interval of length $D_i$ on the assigned CPU $k$ |
| $L_{del\_max}$ | Delivery and wake-up delay, the sum of $L_{post}$ and the wake-up delay. The upper bound of $L_{post}$ holds when the poster thread is in the reference poster configuration (A-10) *(initial verification candidate 100 µs = 50 + 50 µs. The whole is measured directly: [REQ-008 TIM-011](REQ-008-event-driven-workload-support.md#46-quantitative-timing-requirements-tim))* |
| $\sum_{j \ne i}(C_j+\delta_{ovr})$ | The sum of the amounts that other L2 $j$ on the same CPU execute first in FIFO order |
| $\delta_{ovr}$ | The amount by which execution can exceed the budget, due to tick resolution *(candidate: 1 ms based on HZ=1000; on nohz_full CPUs, measure with the tick restart delay added)* |

Assumption (D-09): TT runs within the declared range, inputs keep the MIT and are posted immediately after arrival. Within a Job the worker does not block, and the worker **actually sleeps before the next arrival**. The budget charged from activation to that sleep (including the cost of entering the wait) is $C_i$ or less, and `tol` covers the activation jitter. The delay and excess-execution upper bounds are to be confirmed by measurement, and the poster thread must satisfy the reference poster configuration (A-10).

**Reference poster configuration:** A configuration in which the poster thread is not preempted by other threads from the time the arrival time is recorded until the post call returns *(candidate: a real-time policy thread pinned to an idle or dedicated CPU, proposal, to be fixed by measurement)*. TIMPANI does not manage the policy of the poster thread, and it is the responsibility of the deployment (D-24).

The code checks the per-CPU utilization and allows at most 16 L2 tasks per CPU. The minimum gap only gives a warning (DDR-008 §2.0, D-09).

When a new app is added, all L2 tasks on that CPU are checked again. In P1, coexistence with TT is a conditional guarantee, and enforcement of slot termination is P2.

### 5.3 CBS Execution on CPUs Without TT: Required for P1

- On a CPU without TT, $B_{tt}=0$, and CBS execution, per-server budget replenishment, and deadline monitoring must work **without a TT slot signal** (CBS-007).
- CBS enforcement does not use the hyperperiod value (P1 verification target). Do not make the TT hyperperiod from the least common multiple of the MIT values or from an arbitrary default value (D-22).
- The `hyperperiod_us` of an L2-only node is not a CBS execution parameter. SRS-008 FR-O-015 asks for a defined value other than 0, but the code writes 0 for a node without TT tasks (pre-existing bug, REQ-008 §10 item 16). Whether to allow 0, and when the value is updated, is open (OI-25).
- DDR-011 Phase 0 covers only the L1 TT update on a fixed E/H, so the representation and transition of CBS updates and of tables without TT are decided together in [DDR-011 Phase 1](DDR-011-runtime-table-update.md#10-deferrals-and-review-gate).

### 5.4 Setting C and MIT

- The measured maximum is not a proof of the worst-case execution time, so when declaring $C$, a margin for execution-time scatter is recommended (DDR-008 §3.4, [HLD-008 §8.2](HLD-008-event-driven-workload-support.md#82-procedure-for-raising-a-new-kind-of-event)). Measure the on-CPU cost (including system calls) from the `wait()` return path after waking from the wait, through processing and `done()`, to the next actual sleep.
- How to measure C in P1 (CPU time per Job, because `budget_used_us` is not exposed to the app) is in [GUIDE-008](GUIDE-008-event-driven-app-developer-guide.md) Chapter 4, step 3. If C is changed, the workload goes through admission again.
- Throttling is not evidence of underestimating $C$ alone. The cases in which sleep did not occur before the next arrival, or where budget was carried over in an open window, are also examined. CBS limits CPU interference, but it does not isolate shared resources and data (HLD-008 §8.2).
- The MIT candidate is set from the differences in $t_{arr}$ of the actual sender, and there is no guarantee that the observed minimum interval is a lower bound on future input.

## 6. P1 and P2

> **One-line summary:** **Observing** "whether the deadline was missed" is P1, and **strengthening** "why it was missed and what action to take for whom" is P2.

| P1: Basic Event-Driven execution environment | P2: Time isolation and diagnosis strengthening |
|:--|:--|
| Common Event/Job definition, one Job per Event | TT slot range·termination enforcement·incomplete TT handling, EDF order·precise admission |
| Common queue·identifiers·arrival time·explicit start/termination | TT overrun: verification of the next TT and CBS protection |
| Consistency of queue·notification·re-registration·restart | Classification of deadline-miss causes, combining TT and CBS records |
| Separation of responsibilities between CBS budget management and Event/Job management in the same L2 worker·bounded budget replenishment·CPU placement (including checking the allowed CPUs of the assigned CPU)·execution on CPUs without TT | Distinction between affected task and causing task·recovery by cause |
| Arrival-based deadline detection·counting·basic reporting, minimum fault classification (DMISS·BUDGET_EXCEED·MIT_VIOLATION), cumulative counters per source | Job record, Job log, trace channel, quantitative bounds and their measurement; review of automatic analysis and intelligent diagnosis methods |

- P1 reports an actual throttle entry as `BUDGET_EXCEED`. Neither this report nor a DMISS report determines the cause of a deadline miss. The flags at deadline detection (`THROTTLED`, `NOT_STARTED` and others), cause classification and cause-specific recovery are P2 (DDR-008 D-26). The report carries the type, the identity and the count (DDR-008 D-29).
- P1 can be completed without TT termination enforcement and cause analysis, but strong isolation and determinism are not claimed before P2 verification.
- The P1/P2 division is DDR-008 D-26 (Project Leader decisions of 2026-12-07 and 2026-12-09). A phase says what is in scope, not what is built or verified; that is in STATUS-008.
- The schedule of follow-up items such as EDF, multiple sources, and large data is not approved by this division.

### P1 Limitations

| Item | Limitation |
|:--|:--|
| Poster and consuming worker | One each per source. Multiple posters are a follow-up |
| Payload | Only an inline payload of at most 64 bytes. No lifetime or release contract for external payload |
| Security | Processes with SHM write permission are trusted. No isolation per source |
| TIMPANI-N outage and restart | No deadline is detected while TIMPANI-N is down (recorded P1 limit, DDR-008 D-26). The old `/timpani_evt` is removed at the next start without a closing sweep, so its open Jobs are not determined (P1, open: STATUS-008 §4). After a clean stop the old slots are inactive. After a kill they stay active, and posts are accepted but not monitored. A process moves to the new object only when it calls `timpani_evt_init()` ([§3](#role-of-timpani-n-in-the-event-path)) |
| Worker exit | Not detected (recorded P1 limit, DDR-008 D-26). A restarted worker is bound again only at the next table apply |
| Lone CBS task over budget | With the default build (`TIMPANI_SCX_ENQ_LAST` OFF), a CBS task alone on its CPU is throttled at most once per wake-up and can use more CPU than its budget (issue #84; P1, open: STATUS-008 §4) |
| Lifecycle boundary | Poster death, `E_INACTIVE` before activation, and counting at the re-registration boundary follow the LLD limitations |
| Timing values | Detection 2 ms·report 200 ms·scan 1 ms·delivery and wake-up delay 100 µs·priority 97 *(all candidates)* |

## 7. Examples and Verification

The two examples differ only in the input method and use the **same Event/Job contract**.

| Category | FCW (forward collision warning) | `evttask` (no SOME/IP) |
|:--|:--|:--|
| Input | SOME/IP radar alert | A poster thread on a timer. A Unix datagram source is designed but not built (GUIDE-008 Chapter 9) |
| Connection | Post in the vsomeip receive handler | Post from the poster thread |

- **FCW arrival time:** Recorded right after the callback, before locking and message interpretation. If there are several callback threads, the arrival order cannot be guaranteed, so check whether there is only one (H-8).
- **FCW starting values:** C=2 ms, D=5 ms, MIT=18 ms *(candidate)*. MIT 18 ms is a starting value, and by the calculation in HLD-008 §8.4 (with the §8.2 basis applied), it is 17 ms or less.
- The final MIT is fixed to be smaller than the minimum of the arrival intervals measured in normal operation (HLD-008 §8.4). If the MIT is lowered, T_s is also lowered, and the admission conditions are reviewed again.
- `scripts/mock_pullpiri.yaml` has period 18 ms for the FCW consumer. The approval of the FCW configuration is open (H-15).
- **Three placement configurations** (HLD-008 §8): admission and execution per isolated CPU, an admissible combination on the same CPU (D 6 ms, sensor C 500 µs, calculated value 5.6 ms *(before verification)*), and **rejection** of a second L2 task. The rejection needs the deadline condition, which the code does not compute (GUIDE-008 Chapter 9).
- Radar L1 → Event → FCW L2 is a P1 example (not a TT/CBS dual-mode switch). The E2E deadline is a subject of DDR-009, and there is no canonical document for it.
- The standard blocking wait does not provide the information needed for Event/Job management. Without an explicit Event connection, the CBS budget management and execution-interval observation of the same worker are kept, but per-Event deadline verification cannot be performed (MOD-011).

### Verification

The run guide defines the cases (for example EVT-NORMAL and EVT-DMISS) with their commands and expected log lines. STATUS-008 §3 says, per acceptance criterion, what has been shown. The target verification tools check a run on a device automatically.

### Observation

In P1 the observation is the cumulative counters of each source in `/timpani_evt` and the log lines of TIMPANI-N and TIMPANI-O. The export of the counters, the Job record, the execution-interval record and the trace channel are P2 (DDR-008 D-26; SRS-008 §1.6).

### Execution Environment Notes

- Actual verification requires Linux, sched_ext/PREEMPT_RT configuration, and permissions. When a problem occurs, check the PID/TID, the process composition, cgroup, online CPUs, and the host/container, and distinguish between deployment and scheduler responsibility.
- Observation at the same time does not prove the cause, and interference such as `dl_server` is to be measured on the target system.
- No thread can move its affinity outside `cpuset.cpus.effective` (D-24).

## 8. Where the Open Items Are

The review decision list of the earlier drafts was removed. The decisions taken since then are DDR-008 D-25 to D-29. Each open item lives in one place:

- Open P1 work and the known issues: STATUS-008 §4.
- Open design items: REQ-008 (OI-xx), HLD-008 (H-xx), LLD-008 §12 (L-xx), and DDR-008 §3.3 and §3.4.
- Open items that can change an application: GUIDE-008 Chapter 12.
