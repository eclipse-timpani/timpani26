<!--
SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
SPDX-License-Identifier: MIT
-->

# LLD-013: Deadline Miss Monitor — Low-Level Design

**Date:** 2026-12-30
**Version:** 0.4
**Status:** Draft for review. The Project Leader decided the items OI-DM-01 to OI-DM-14 (REQ-013 §11). PR [#127](https://github.com/eclipse-timpani/timpani26/pull/127) implements the P1 part, and the details here follow that code. PR [#134](https://github.com/eclipse-timpani/timpani26/pull/134) sets the TT deadline to period start + D (OI-DM-14). Missing from P1: the CPU list in the service unit (OI-DM-10). A sentence with the marker [Current] describes the baseline code, which is the code before these pull requests.
**Author:** Human + AI
**Related issue:** [Issue #59](https://github.com/eclipse-timpani/timpani26/issues/59)
**Parent documents:** [REQ-013](REQ-013-deadline-miss-monitor.md), [SRS-013](SRS-013-deadline-miss-monitor.md), [DDR-013](DDR-013-deadline-miss-monitor.md), [HLD-013](HLD-013-deadline-miss-monitor.md)
**Related documents:** [DDR-008](DDR-008-event-driven-workload-support.md), [LLD-008](LLD-008-event-driven-workload-support.md), [DDR-009](DDR-009-data-driven-workload.md), [LLD-009](LLD-009-data-driven-workload.md), [DDR-011](DDR-011-runtime-table-update.md), [LLD-011](LLD-011-runtime-table-update.md), [DDR-012](DDR-012-fault-management.md)
**Baseline code:** `develop_1.0` at `a912c6b` (`timpani-n/`, `sample-apps/`)

> This document gives the detail of the TT deadline source and of the parts around it. It covers data structures with sizes, who writes and who reads each field, the store and load order of each record, and the scan as pseudo-code. It also covers the changes in `libttsched`, Timer Master, `DeadlineMonitor`, `FaultMonitor` and the BPF scheduler, and the constants, races and test touchpoints. The decisions are in DDR-013 (D-DM-01 to D-DM-14) and are not argued again here. The requirements are in SRS-013.
>
> **Markers.** **[Current]** = the code of `develop_1.0` at `a912c6b` does this; it is the code before the implementation of this set. **(approved)** = approved by the Project Leader (REQ-013 §11); it states a decision, not that the code has it. **(candidate)** = a number that is not measured and not approved. **(open)** = left to P2 with the 009 owner (OI-DM-08).
>
> **Sketches.** The code blocks are sketches. Names of new types, functions and constants are working names, except the names that SRS-013 uses (`add_dmiss`, the counter names, the working name `/timpani_ttjob`). Coding rules: the repository style and `.github/copilot-instructions.md`.

## 1. Scope and Reading Rule

This document covers P1 of the TT deadline source: the TT release log, the owner table, the TT completion object, the scan of one TT task, the TT miss reporter, and the monitor core with its list of deadline sources. The Event record and its rule are those of LLD-008 and do not change (D-DM-01); the EVT deadline source only calls them. A chain deadline source is P2 (D-DM-12) and has no detail here.

- A sentence about the code before the implementation carries the marker [Current]. A sentence about TIMPANI code without this marker describes the design. "Job" is used for TT and Event only, and the field `tt_gen` always holds a TT publication generation.
- §2.1, §2.3, §3, §5, §6 and §8 describe items that are (approved). So do three parts of §7: the start of the monitor in the 011 Phase 0 mode, the added method `FaultMonitor::add_dmiss` and the changed constructor of `DeadlineMonitor`. The items are the TT completion object and the change inside `libttsched` (OI-DM-02); the addition to the Timer Master release path, the monitor thread in the 011 Phase 0 mode and the added methods inside TIMPANI-N (`FaultMonitor::add_dmiss`, `DeadlineMonitor` constructor, hand-over of the log and the owner table to `TimerMaster`) (OI-DM-03); and the removal of the BPF program (OI-DM-05). Every number marked (candidate) is used in P1 and gets its final value under OI-DM-06.
- The TT release log, the owner table and the monitor state are private memory of TIMPANI-N and not an ABI. The TT completion object is the only new interface; `libttsched` and TIMPANI-N are built and used together (D-DM-07). Where a field or a rule is called "a detail of this document", the higher documents do not fix it. It is named so that a review can see it.

## 2. Data Structures

### 2.1 TT Release Log Entry and Per-Task Ring

Timer Master records each TT release in the TT release log (D-DM-05) (approved). There is one ring for each task index `idx` (0 to 31). The monitor is the only reader of every field.

| Field | Type | Bytes | Writer | Meaning |
|:--|:--|:-:|:--|:--|
| `seq_word` | uint64 | 8 | Timer Master | Log sequence number << 1. The low bit is set while the entry is written. |
| `counter` | uint32 | 4 | Timer Master | Release counter of the release. It is payload: the scan uses it only to find the completion record. |
| `tt_gen` | uint32 | 4 | Timer Master | TT publication generation of the release. |
| `t_dl_ns` | uint64 | 8 | Timer Master | Absolute deadline `t_dl` on `CLOCK_TAI`: the `deadline_ns` of the release. Reference point: period start (approved), OI-DM-14; TIMPANI-O sends the matching `deadline_us` (SRS-013-FR-O-001). [Current] Slot start. |
| Entry | — | 24 | — | One release. |
| `ring[REL_LOG_DEPTH]` | entry x 16 (candidate) | 384 | Timer Master | The last 16 releases of the task. Position = log sequence number modulo `REL_LOG_DEPTH`. `REL_LOG_DEPTH` is a power of two (§4.3). |
| `head_seq` | uint32 | 4 | Timer Master | Log sequence number of the newest complete entry. |
| padding | — | 4 | — | One ring = 392 bytes. |

One task takes 392 bytes and 32 tasks take 12,544 bytes (candidate, from `REL_LOG_DEPTH`). The log sequence number is private to the log: one uint32 per task, increased by one per logged release, never reset, also not when the slot gets another owner. `head_seq` holds it; the value 0 before the first release is a detail of this document. The scan never orders entries by `counter`, because the counter is dense only inside one TT publication generation (D-DM-04).

### 2.2 Owner Table

With each TT publication Timer Master writes the owner table (D-DM-10) in its publication step, which is not on the release path (§6). The monitor and the TT miss reporter read it.

| Field | Type | Writer | Meaning |
|:--|:--|:--|:--|
| `tt_gen` (one per table) | uint32 | Timer Master | TT publication generation of the newest TT publication that the table describes. It is stored after the entries. |
| `seq_word` (per slot) | uint64 | Timer Master | Odd while the entry is written. |
| `owner_epoch` (per slot) | uint32 | Timer Master | Goes up by one when the owner of the slot changes or the slot is freed. 0 = never owned. |
| `state` (per slot) | uint32 | Timer Master | FREE, OWNED, or NOT_MONITORABLE (owned, but a precondition of §4.3 fails). |
| `since_gen` (per slot) | uint32 | Timer Master | First TT publication generation in which the current owner holds the slot. |
| `workload_hash`, `task_hash` (per slot) | uint64 each | Timer Master | Identity of the owner. |
| `retired_epoch` (per slot) | uint32 | Timer Master, not in the release path | Retire mark. It is a single word that is not under `seq_word`. |

Read rule: `seq_word`, the fields, `seq_word` again, as for a log entry (§3.2), with the store and load ordering of §3.1. The monitor does not retry; with an odd or changed word it does not scan the slot in this scan. The reporter may retry. `seq_word`, `state` and `since_gen` are details of this document: they give the monitor a consistent entry without a lock, the not-monitorable case of §4.3, and the bind rule of §3.3. Three more rules are details of this document: `owner_epoch` also goes up when a slot is freed, the monitor skips a slot whose entry is being written, and the reporter may retry. **Write rule.** A TT publication keeps `owner_epoch` and `since_gen` of a slot when the workload hash and the task hash are the same and no retire mark is set; a change between OWNED and NOT_MONITORABLE is not an owner change. A slot that is FREE and stays FREE does not change. In every other case `owner_epoch` goes up by one and `since_gen` becomes the new TT publication generation. A slot whose content does not change is not written, so the monitor does not skip it. **Retire mark.** When the legacy mode removes a workload without a new TT publication, Timer Master stores the `owner_epoch` of the removed owner in `retired_epoch` of the slot (one store). The mark holds while it equals the `owner_epoch` of the slot and this value is not 0; a slot that never had an owner has 0 in both fields and is not retired. The next TT publication gives a marked slot a new `owner_epoch`, also when the same task gets the slot again, so the mark needs no clearing. This encoding and the write rule are details of this document.

### 2.3 TT Completion Object

The object (working name `/timpani_ttjob`) is (approved), and every offset and size in this section is a (candidate) (D-DM-06, OI-DM-02). TIMPANI-N creates it and initializes it at every daemon start (§3.6); it writes the object only in this start step and when it stops, and nothing during operation. Applications map it read-write; during operation `libttsched` is the only writer of the slots, and the monitor is their only reader. The first table is the header. The second table gives offsets inside one slot, with k = 0 to 15; slot `idx` starts at offset 64 + 576 x `idx`.

| Offset | Field | Type | Bytes | Writer | Meaning |
|:-:|:--|:--|:-:|:--|:--|
| 0 | `magic` | uint32 | 4 | TIMPANI-N | Constant of the object. Set to 0 first and made valid last in the start step. 0 after TIMPANI-N stopped. |
| 4 | `version` | uint32 | 4 | TIMPANI-N | 1. |
| 8 | `slot_count` | uint32 | 4 | TIMPANI-N | 32. |
| 12 | `slot_size` | uint32 | 4 | TIMPANI-N | 576. |
| 16 | `ring_depth` | uint32 | 4 | TIMPANI-N | 16 (candidate). Precondition: `ring_depth >= REL_LOG_DEPTH`, and a power of two (§4.3). |
| 20 | padding | — | 4 | — | — |
| 24 | `instance_id` | uint64 | 8 | TIMPANI-N | Nonzero, new at every daemon start. |
| 32 | padding | — | 32 | — | Header = 64 bytes. |

| Offset | Field | Type | Bytes | Writer | Meaning |
|:-:|:--|:--|:-:|:--|:--|
| 0 | `bind_word` | uint64 | 8 | library | TT publication generation << 32, or-ed with the counter of the library's snapshot at bind. 0 = never bound in this daemon run. |
| 8 | padding | — | 56 | — | Slot header = 64 bytes. |
| 64 + 32 x k | `done[k].word` | uint64 | 8 | library | Counter << 32, or-ed with the state. State: EMPTY 0, BUSY 1, DONE 2. |
| 72 + 32 x k | `done[k].t_end_ns` | uint64 | 8 | library | End time `t_end` on `CLOCK_TAI`. |
| 80 + 32 x k | `done[k].tt_gen` | uint32 | 4 | library | TT publication generation of the release, saved when the Job was taken. |
| 84 + 32 x k | reserved | — | 12 | — | One completion record = 32 bytes. |

Slot = 64 + 16 x 32 = 576 bytes. Object = 64 + 32 x 576 = 18,496 bytes (candidate). The object has no TT publication generation of its own. `t_dl` is never taken from this object; it comes from the TT release log. One task has one worker thread; this is a precondition, and the library does not check it. The library writes the end of a Job only if the `bind_word` of its slot and the `instance_id` of the header still equal the values of its last bind (end write guard, §3.4). So a client of an earlier owner of the slot, and a client that took a Job before a daemon restart, cannot write into a slot that another owner or another daemon run uses, except in the window between the guard and the stores (§11). With this guard the statement "one slot has one writer" holds while the bind word is unchanged. Trust boundary, OI-DM-11: P1 trusts every application that maps the object (approved), and protection is P2. Such an application can write every slot, so a wrong write by a faulty or hostile application can hide or create a miss of another task.

### 2.4 Monitor Private State and Counters

The monitor keeps one state record for each task in private memory; only the monitor thread reads and writes it. The fields are: `owner_epoch` and `retired` (what the scan saw last), `bound` (yes when the scan found a valid bind word for the current owner), `cursor_seq` (next log sequence number to judge; starts at 1), `busy_scans` (scans in a row in which the record at the cursor said "end in progress"; every move of the cursor sets it to 0), `head_seen` (the `head_seq` of the last scan), the seven counters of the table for the current `owner_epoch`, and `prev` (`owner_epoch` and the seven counters of the owner that left last). `owner_epoch`, `retired`, the counters and `prev` form the view of the task. The scan of a task works on this private copy. After the scan the monitor publishes the view as a whole, and only when it changed: it writes it to a second record that the reporter reads, under the word `stat_seq` (uint64; odd while the view is written). So a reader never sees a half-finished scan, and a slot without news costs no store. The view, `head_seen`, `prev`, `stat_seq` and the start value of `cursor_seq` are details of this document. `prev` holds one owner only: when two owner changes of one slot fall into one reporter period, the counters of the first owner that left do not reach the node log.

| Counter | Raised when | DMISS |
|:--|:--|:-:|
| `released` | The scan first sees a release of the task in the log. | no |
| `on_time` | Valid end with `t_end <= t_dl`. | no |
| `late` | Valid end with `t_end > t_dl`. | yes |
| `expired` | No end at `now_tai > t_dl`. | yes |
| `unjudged` | A log entry or a completion record was overwritten before the verdict; an end stayed in progress up to the limit; a release of a not-monitorable task. | never |
| `closed_by_update` | A release that is not judged when the scan sees that its owner left the slot or was retired: the open Jobs of the old owner, and any release logged for the slot before that scan. | never |
| `unbound` | A release of a task that is not bound, or a release up to the bind point. A release that a scan counted here before it saw the bind word stays here (§3.3). | never |

`missed = late + expired`. The TT miss reporter reads `(owner_epoch, retired, missed, prev)` as one consistent view: it reads `stat_seq`, the fields, `stat_seq` again, with the ordering of §3.1, and tries at most `STATS_READ_TRIES` times, 8 (candidate); without a consistent view it looks again in its next period. The counters belong to one `owner_epoch`: they start again when a new `owner_epoch` arrives, and a retire mark does not reset them (§4.2). For one `owner_epoch`, `released` equals the sum of the six other counters plus the entries from `cursor_seq` to `head_seq`. The identity holds per monitor state period: a release that is logged between the owner change and the scan that sees it is counted for the owner that left. The monitor core keeps `scans` and `scan_overrun` (a scan that starts more than one period late) as atomic counters; `scans` exists in `DeadlineMonitor` [Current].

## 3. Protocols

### 3.1 Common Rules

- All shared fields are accessed with same-width atomic operations, as in `sample-apps/src/ttsched_shm.h` [Current]. The last store of a record (the word that makes it valid) is a release store or stronger, and the word loads of the reader are acquire loads.
- Counter comparisons use signed differences, `(int32_t)(a - b)`, so they stay correct at the 32-bit wrap. The same holds for log sequence numbers and for TT publication generations. A real-time reader never retries a read in a loop; a replaced record gives `unjudged` (D-DM-13).
- The read pattern "word, fields, word again" needs more than the first rule: nothing else orders the field loads before the second word load, or the first word store before the field stores. Every store of a record after its first word store is a release store or stronger (or a release fence follows the first word store). Every field load between the two word loads is an acquire load or stronger (or an acquire fence stands before the second word load). This is the pattern of `ttsched_shm_begin_publish()` and `ttsched_shm_read_validate()` [Current] (`sample-apps/src/ttsched_shm.h`). It holds for the release log entry (§3.2), the completion record (§3.4, §3.5), the owner table entry (§2.2) and the `stat_seq` read (§2.4). For the completion object the code uses sequentially consistent loads and stores for every field, which is stronger than this rule asks. This stricter ordering is a detail of this document. §3.4 adds the two full memory barriers around the clock reads.

### 3.2 Release Log Write and Read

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

This is the release log write of D-DM-05. It has five steps, which are six same-width atomic stores: step (2) covers the two 32-bit fields, each with its own store. `counter` is the counter that `ttsched_shm_publish_release()` returns [Current], and `t_dl` is the `deadline_ns` that the caller passed to it. There is one writer at a time per task (§6). An odd word, a word of another sequence number or a changed word means that the entry was replaced: the release is `unjudged`, and there is no retry loop.

### 3.3 Bind

- **Library.** Inside a wait call, after the snapshot of `/timpani_ttsched` gave the task index in a stable TT publication, the library checks the header of the object (`magic`, `version`, `slot_count`, `slot_size`, `ring_depth` and a nonzero `instance_id`) and reads `instance_id` and the `bind_word` of its slot; it does this at every bind, and with a header that is not valid it stores nothing. It stores `bind_word` of its slot if it has not bound yet for this `instance_id` and this TT publication generation, or if the word in the slot is not its own: `bind_word = tt_gen << 32 | counter of the snapshot`, one release store. The library remembers the `bind_word` it stored last and the `instance_id` of the header at that bind; the end write guard uses both (§3.4). The store comes before the wait, so every Job whose release is published after the bind word is stored has a counter newer than the bind counter or a newer TT publication generation. A release that is already published when the library binds (009 paths, §5) is counted in `unbound`. `ttsched_wait_next_period_internal()` repeats the bind before every sleep of the wait, because `ttsched_shm_wait()` goes on after a new TT publication or a moved slot without a return. Two clients do not bind, because they take no TT Job: a client that found no release records in `/timpani_ttsched`, and a CBS member of a 009 Pipeline in the 009 wait functions. As a bound task, each release of such a client would count as a miss. If the object is not mapped, the library stores nothing. The header check, the repeat before every sleep and these two exceptions are details of this document.
- **Monitor: valid bind word.** A bind word `b` is valid for a slot when `b != 0`, `(int32_t)(gen(b) - since_gen) >= 0` and `(int32_t)(tt_gen of the owner table - gen(b)) >= 0`. Then `gen(b)` is a TT publication generation in which the current owner holds the slot. This test with `since_gen` and with the `tt_gen` of the owner table, and one bind per `instance_id` and TT publication generation, are details of this document.
- **Monitor: bind point.** A log entry `(g, c)` is newer than the bind point when `(int32_t)(g - gen(b)) > 0`, or when `g == gen(b)` and `(int32_t)(c - counter(b)) > 0`. The monitor reads `bind_word` only while the task is unbound. A bound task stays bound while the `owner_epoch` of the slot does not change, also across a new TT publication (D-DM-07, D-DM-11). A release that a scan counted as `unbound` before it saw the bind word stays `unbound`, also when it is newer than the bind point; this can only be the first Job after a bind.

### 3.4 End Write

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

This is the end write of D-DM-06. **End write guard.** The library remembers the `bind_word` it stored last and the `instance_id` of the object header at that bind (§3.3). At the end of a Job it writes the end only if the `bind_word` of its slot still equals that word and the header `instance_id` still equals that value (two loads, no system call); otherwise it writes nothing. A thread that has not bound remembers the value 0 for both. The guard refuses the bind word 0, so this thread writes nothing; this start value is a detail of this document. The guard also refuses a task index outside the 32 slots. After the guard the write has four steps: BUSY; barrier and clock read; `t_end` and TT publication generation; DONE. `tt_gen_job` is the TT publication generation of the release, saved when the Job was taken. If the clock read fails, `t_end` is `UINT64_MAX`, so the Job counts as `late` and the failure hides no miss; this is the rule of the Event object and a detail of this document. If the object is not mapped, the library writes nothing. The write makes no blocking system call; the clock read uses the vDSO on the target kernels, which is a precondition (OI-DM-06).

**Barriers around the clock reads.** The guarantee of the end-in-progress rule needs two full memory barriers, because a sequentially consistent store alone does not make the store visible before a clock read on AArch64. (a) Library: the BUSY store, then a full memory barrier, then the clock read. (b) Monitor: the clock reads at the start of the scan, then a full memory barrier, then the record loads (§4.1). The reasoning is as follows. If the load of the monitor does not see BUSY or DONE for counter `c`, the BUSY store was not yet visible when the monitor loaded. The clock read of the library comes after its store is visible. So the `t_end` of the library is not before the `now` of the monitor, and with `now > t_dl` the end is late. A Job for which the monitor sees neither BUSY nor DONE at `now_tai > t_dl` can therefore only end with `t_end > t_dl`; this is the TT form of DDR-008 D-20 rule 6. On AArch64 the barrier is `dsb ish`: `dmb` orders memory accesses only, and the read of a counter register is not a memory access. On the other architectures it is a sequentially consistent fence. Both forms also rely on the vDSO to read the counter in order: with `lfence` or `rdtscp` on x86-64, and with an `isb` before the read or with the self-synchronized counter on AArch64. The two barriers are a rule of the code, and a code review checks them for each target architecture (§12).

### 3.5 End Read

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

The test uses the Job order, not the counter alone, because the legacy mode adds one to every counter at a new TT publication [Current]. A DONE record of a newer Job means "overwritten", and the scan counts `unjudged`. A Job is newer when its TT publication generation is newer by signed difference, or when the TT publication generation is the same and its counter is newer. A DONE record of an older Job, or EMPTY, means "no end". If the word changes while the monitor reads a DONE record, a new word with the counter `c` means "end in progress", because the library started the end write of this Job during the read; any other new word means "overwritten". **Why `tt_gen` is loaded twice.** The word holds the counter and not the TT publication generation. So an unchanged word alone does not show that the record is unchanged: a Job with the same counter and another TT publication generation, for example of the next owner of the slot, can write its whole end inside the read. The reader would then join the new `tt_gen` with the old `t_end`, and a late Job could read as `on_time`. The library stores `t_end` before `tt_gen` and `tt_gen` before DONE; the monitor loads `tt_gen` before `t_end` and again after the second word load. With `w2 == w` and `g2 == g`, `t_end` belongs to the Job that `tt_gen` names. With another `g2` the scan gives no verdict and looks again in the next scan. A word with an unknown state is "overwritten". Both rules are details of this document. A BUSY word carries no valid `tt_gen` yet, so for BUSY only the counter is compared. `c | BUSY` is "end in progress". A BUSY word with a newer counter (signed difference) is "overwritten", and the scan counts `unjudged`. A BUSY word with an older counter is "no end": it is an end of an older Job that is in progress or was left by a writer that died, and the Job `c` itself has not ended. So a writer that died in BUSY gives `unjudged` only for its own Job after the limit of 8 scans (candidate), and the later releases of the same owner are `expired`, as AC-013-06 says; the case of a new owner of the slot is in §11. Limit: the rule needs `ring_depth` to be at least `REL_LOG_DEPTH` plus the number of TT publications that can happen while one entry stays in the log. The margin of the "not monitorable" check (§4.3) covers this; there is no separate check.

### 3.6 Object Life

- **Create.** TIMPANI-N creates the object at start, before the first table. If an object with the name exists, it is reused in place: it is never unlinked, and it only grows, because a client of an earlier daemon run can still map it and an access behind a new, smaller end would kill that client. The mode is 0666, set again with `fchmod()` because the umask reduces the mode of `shm_open()`; applications of any user write their ends (trust boundary, OI-DM-11). At every daemon start TIMPANI-N initializes the object in this order: `magic` 0 first, all slots zeroed (bind words and completion records), the header fields with a new nonzero `instance_id`, then `magic` valid. All of these are atomic stores of the width of the field. The `instance_id` is `CLOCK_REALTIME` in nanoseconds; it is raised where needed, so that it is never 0, is larger than the last one of the process and differs from the one found in the object, also after the wall clock was set back. The reason for the initialization is that TT publication generation values repeat after a clean restart: a new `/timpani_ttsched` object starts again at a low value [Current]. TIMPANI-N writes the object only in this start step and when it stops; it writes nothing during operation. The mode, the growth rule and the form of the `instance_id` are details of this document. If the object cannot be created, TIMPANI-N logs it, TT and Event operation continue, every TT task is unbound and no TT deadline is judged (SRS-013-FR-N-018).
- **Stop.** TIMPANI-N sets `magic` to 0 in the object when it stops, after the monitor has stopped (§7), and unmaps the object. The object itself stays. `TimerMaster::~TimerMaster()` does the same for `/timpani_ttsched` [Current].
- **Library map and unmap.** The library maps and unmaps the object at the places where it maps and unmaps `/timpani_ttsched`: in `map_tt_shm()` and in `unmap_shm()`; today the two functions handle `/timpani_ttsched` only [Current]. `unmap_shm()` is called by `ttsched_init()` and by `ttsched_wait_next_period_internal()` only [Current]. `ttsched_wait_data()` and `ttsched_wait_data_until()` never unmap `/timpani_ttsched`, and they map it only when no mapping exists and an attach retry is allowed [Current]. Before the map the library checks the size of the object, and after the map the same header fields as at a bind (§3.3); if a check fails, the object counts as not mapped. An error of the map or unmap is silent and leaves `errno` unchanged, because a wait call works the same without the object. These points are details of this document. It reads `instance_id` again at every bind (§3.3) and in the guard of every end write (§3.4).
- **Daemon restart.** The new daemon initializes the object and writes a new `instance_id`. The library finds the new `instance_id` at its next bind, or when it maps the object again, and binds again (§3.3). A task that waits only through the 009 wait functions binds again only after the application calls `ttsched_init()`; this limit belongs to OI-DM-12. A Job that was open while the daemon was down is not judged in P1 (OI-DM-12). A client that took a Job before the restart finds another `instance_id` in the header at the end of that Job, so the end write guard fails and the client writes nothing (§3.4). Remaining limit (OI-DM-12): an end write that passes the guard before the daemon initializes the slot and stores after it (§11).

## 4. Scan

### 4.1 Monitor Loop and Deadline Sources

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

| Deadline source | In the list when | Clock of the verdict | One scan |
|:--|:--|:--|:--|
| TT deadline source | Always. | `now.tai` | `tt_scan_task(i, now.tai)` for `i` = 0 to 31 (§4.2). |
| EVT deadline source | The Event object exists. | `now.mono` | `deadline_scan(evt_object, now.mono)`, the 008 function [Current], unchanged. |
| Chain deadline source | P2 (D-DM-12). | `CLOCK_TAI` when the chain crosses nodes | Not defined. |

The loop is the loop of `DeadlineMonitor` [Current] with a second clock read, a full memory barrier after the clock reads (§3.4), the list of sources and the counter `scan_overrun`. The absolute sleep on `CLOCK_MONOTONIC`, the restart of the schedule from "now" after a late scan, and the skip of a scan when a clock read fails are as today [Current]. [Current] `DeadlineMonitor::loop()` writes one line to the error stream when a clock read or the sleep fails, once per kind. The design moves this line out of the scan path: the monitor stores the first `errno` value of each kind (`clock_error()`, `sleep_error()`), and the TT miss reporter thread writes each line once. After a failed clock read there is no plan: the monitor sleeps one period and starts the schedule again. `start()` refuses an empty list, a null source and a period of 0. These points are details of this document. The loop converts no time between clocks (D-DM-09). There is one verdict rule (REQ-013-MOD-003), and each deadline source applies it to the records of its class. The TT deadline source applies it in its scan with the two compares `dm_late(t_end, t_dl) = t_end > t_dl` and `dm_expired(now, t_dl) = now > t_dl`. The EVT deadline source applies it through the unchanged 008 function `timpani_evt_shm_mark_missed()` [Current], which holds the same strict compare (SRS-013-FR-N-004).

### 4.2 Scan of One TT Task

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

- The scan changes only the private copy `st`; the caller publishes the view after the scan when it changed (§2.4). An end that arrives after `expired` was counted is not read again, because the cursor has passed the entry (AC-013-03). The in-order cursor is correct because one worker thread ends the Jobs of a task in release order, and because `t_dl` does not decrease from one release to the next (§4.3).
- The counters start again only when a new `owner_epoch` arrives. At a retire mark the `owner_epoch` does not change: the scan closes the open entries, and the counters stay with this `owner_epoch` until the next TT publication gives the slot a new one and moves them to `prev`. So `missed` never goes down under one `owner_epoch`, and the pair `(owner_epoch, missed)` always tells the reporter which owner a count belongs to.
- The overrun count of D-DM-08 needs no rule of its own: a release that never starts has no end and becomes `expired` at its own `t_dl`. The count rule is (approved), OI-DM-04. In step 2, a release that was overwritten before the scan could read it is `unjudged`, and a release up to the bind point is `unbound`. An entry that is replaced during the bind walk is `unjudged` and does not end the walk. If the walk stopped there, step 4 would judge the later entries that are still up to the bind point; they have no end, so they would become false misses. This split between the two counters and the rule of the walk are details of this document. So is the order of the steps: NOT_MONITORABLE is handled before the bind step, so a release of a not-monitorable task that is not bound counts in `unjudged`.

### 4.3 Preconditions and the "Not Monitorable" Case

The precondition check runs in the publication step, which is not on the release path (§6). It checks two preconditions for each TT task. First, `t_dl` does not decrease from one release of the task to the next, over the slots of the task in the hyperperiod and across the hyperperiod boundary. Second, D divided by the smallest release spacing of the task, plus 4 (candidate), is at most `REL_LOG_DEPTH`; this document reads D as the largest relative deadline among the slots of the task and rounds the division up. Two releases of a task at one time have no order, and without a hyperperiod no spacing is known, so such a task fails as well. A task that fails gets the state NOT_MONITORABLE in the owner table, and the step logs it once per TT publication as "not monitorable". The scan counts its releases in `unjudged` and gives no verdict (D-DM-13). `ring_depth >= REL_LOG_DEPTH` is checked in the build and when the object is created. `REL_LOG_DEPTH` and `ring_depth` are both powers of two. The positions `s % REL_LOG_DEPTH` and `c % ring_depth` stay consistent at the 32-bit wrap only then, so a value that OI-DM-06 fixes has to keep this. A static assertion in the build checks it; for `ring_depth` the create step and the library, when it maps the object, check it as well. The reading of D, the rounding, the two extra cases, the check across the hyperperiod boundary and the checks of the two depths are details of this document. The margin also has to cover the TT publications that can happen while one entry stays in the log (§3.5); this is a limit, and no separate check exists.

### 4.4 Cost

- **Touched.** Per slot and scan: one owner table entry with its `retired_epoch`, and `head_seq`; a slot with no new release and no open Job costs nothing more. Per release from the cursor to the newest log entry: one log entry (five loads) and one completion record (five loads). The memory that the scan reads is the TT release log (12,544 bytes), the owner table and the TT completion object (18,496 bytes), all (candidate). A changed view adds the stores of one publication (§2.4).
- **Bound of the loops.** No loop retries. After step 3 the verdict loop runs at most `REL_LOG_DEPTH` times for one slot in one scan, and the bind walk runs at most `REL_LOG_DEPTH` times in the scan that binds. One scan of the TT deadline source is at most 32 x 16 = 512 verdict steps (candidate, from the capacity and `REL_LOG_DEPTH`). The usual case is one step for each release since the last scan.
- **Time.** Not measured. This document gives no time for one scan. The cost of one scan and its bound are a P2 measurement on the targets (SRS-013-NFR-005, OI-DM-06).

## 5. libttsched Changes

All changes are inside `sample-apps/src/libttsched.c` and in two internal headers: `timpani_ttjob_shm.h` with the layout and the header check, and `timpani_ttjob_shm_proto.h` with the record protocol of §3.3 to §3.6. The headers are not installed; the model of the second one is `sample-apps/src/timpani_evt_shm_proto.h` [Current], with the clock passed in as a function so that a host test can drive every step. The changes are (approved), OI-DM-02.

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

| Place in `sample-apps/src/libttsched.c` | Today [Current] | Proposed |
|:--|:--|:--|
| Start of `ttsched_wait_next_period_internal()`, of `ttsched_wait_data()` and of `ttsched_wait_data_until()` (the three marker sites) | If `g_job.deadline_ns` is not 0: the marker system call, then `g_job.deadline_ns = 0`. | `tt_job_end()`: the end write guard, then the end write (§3.4). |
| `ttsched_wait_next_period_internal()`, a release read as ready | Saves the deadline in `g_job.deadline_ns`. | Saves `{snap.idx, snap.generation, snap.counter}` and sets `open`; `snap.counter` is taken after the read of the release record, which can move it to a newer release. |
| `ttsched_wait_next_period_internal()`, a pending release of a 009 L1 Source (two assignments: before the wait and after a wake) | Saves the deadline of the release with counter token + 1. | Saves `{slot of the Source, TT publication generation of the snapshot, token + 1}`. |
| `ttsched_wait_data()`, execution model TT | Saves the deadline of the release with counter token + 1. | Saves `{idx, snap.generation, token + 1}`. |
| `ttsched_wait_data_until()`, execution model TT | Saves the deadline of the release with counter token + 1. | Saves `{idx, snap.generation, token + 1}`. |
| The three wait paths, after the snapshot gave the task index | No bind. | Check of the header, and bind; `ttsched_wait_next_period_internal()` repeats it before every sleep, and the 009 wait functions bind only for the execution model TT. The thread keeps the `bind_word` it stored and the `instance_id` of that bind (§3.3). |
| `map_tt_shm()` and `unmap_shm()` | Map `/timpani_ttsched` read-only, and unmap it. | Also map the TT completion object read-write, check it, and unmap it (§3.6). |

- The library saves the deadline of a taken Job at five assignments [Current]: three in `ttsched_wait_next_period_internal()` (row 2, and the two of row 3), one in `ttsched_wait_data()` and one in `ttsched_wait_data_until()`. The marker has three call sites (row 1). The library no longer keeps the deadline of the Job, because the monitor takes `t_dl` from the TT release log. The read of the release record stays, because it tells a release from a wake of a table publication [Current]. An open Job survives an unmap and a new map of the object, because the guard decides at its end whether the slot still belongs to the bind. The field `open`, the place of the remembered `bind_word` and `instance_id` in the thread-local Job state, the two internal headers that are not installed and the removal of the saved deadline are details of this document.
- A release that is already published when the library binds is not newer than the bind point, so the monitor counts it in `unbound`, although the library takes it as a Job and writes its end. This holds for a pending release of an L1 Source, which has the counter of the bind snapshot, and for `ttsched_wait_data()` and `ttsched_wait_data_until()`, which take a release that is already published (release counter == token + 1) [Current]. Only the first Job after a bind can be affected.
- Under D-DM-07 option B the header `sample-apps/src/tt_completion.h` and the static check of the marker operation in `libttsched.c` are removed in the same step (SRS-013-FR-L-007). `/timpani_ttsched` keeps its layout, its size (1296 bytes), its version (2) and its read-only mapping; these are the values of the code today [Current].
- Public functions of `sample-apps/src/libttsched.h`, all unchanged in name, arguments and return values: `ttsched_init`, `ttsched_refresh_protocol_probes`, `ttsched_wait_next_period`, `ttsched_wait_next_period_until`, `ttsched_release_source`, `ttsched_current_job_token`, `ttsched_signal_ready`, `ttsched_wait_data`, `ttsched_wait_data_until`, `ttsched_data_metadata`.

## 6. Timer Master Changes

The changes are in `timpani-n/src/timer_master.cpp` and `timpani-n/src/phase0_handover.cpp`. The addition to the release path, and the hand-over of the log and the owner table to `TimerMaster`, are (approved), OI-DM-03.

| Place | Today [Current] | Addition |
|:--|:--|:--|
| `TimerMaster::wake_task()` (legacy mode) | Holds `schedule_mutex_`, finds the task index, calls `ttsched_shm_publish_release()`, then the futex wake. | `log_release()` between the publish call and the futex wake, under the same mutex. The per-CPU threads are serialized by this mutex, so there is one writer at a time per task. |
| `Phase0RtPort::fire()` (Phase 0 mode) | Takes no lock. Calls `ttsched_shm_publish_release()`, then the futex wake. | `log_release()` between the two. The resident thread is the only writer. |
| `TimerMaster::set_schedule_table()` (legacy mode) | Holds `schedule_mutex_` from the start of the publication to its end. Keeps the index of a retained task, gives a new task the lowest free index with counter 0, and adds one to all 32 counters. | Writes the owner table for the new TT publication generation before `ttsched_shm_end_publish()`. An index keeps its `owner_epoch` when the workload hash and the task hash are the same and no retire mark is set. The precondition check of §4.3 runs here. |
| `phase0::arm_handover()` (Phase 0 mode, coordinator step, not on the release path) | Calls `ttsched_shm_begin_publish()` and `write_shm_image()` before the boundary. `RtEngine::apply()` calls `ttsched_shm_end_publish()` at the boundary in the resident thread. `phase0::ShmOwners` holds the task hash of each index. | Writes the owner table next to `write_shm_image()`, for the TT publication generation that `RtEngine::apply()` publishes. Nothing is added to `RtEngine::apply()`. The precondition check runs before `arm_handover()`, when Timer Master builds the content of the owner table; the time-critical window before the boundary gains only the stores of the owner table. |
| `TimerMaster::remove_workload()` (legacy mode) | Removes the slots of the workload from the slot table and restarts the threads. It starts no TT publication and does not change the task index map. | Stores the retire mark of each index that the workload owns (one store each, under `schedule_mutex_`, not in the release path). |

- The release path gains the stores of `log_release()` and one load of the TT publication generation. It gains no lock, no system call and no heap allocation (SRS-013-NFR-003). In the legacy mode the release thread also records its wake-up jitter, right before `wake_task()`; that record is not part of this design (PR [#137](https://github.com/eclipse-timpani/timpani26/pull/137)) and it, too, takes no lock, makes no system call and allocates no memory. Both release paths call one helper, `tt_publish_release()`, which publishes the release and then logs it, so the log always holds the counter and the deadline of the release record. The log is allocated once at start. The owner table for a TT publication generation is complete before that TT publication generation becomes stable in `/timpani_ttsched`. So a release of the new TT publication never meets an older owner table; this order is a detail of this document, and so is the helper. The "not monitorable" line (§4.3) is printed after the publication, in the Phase 0 mode after `arm_handover()` has returned. The publication step runs in the thread that applies the table. This thread sets no scheduling policy of its own [Current], and it is never the resident real-time thread.
- `TimerMaster` gets the TT release log and the owner table as two added constructor arguments with the default null (approved), OI-DM-03; null means no log and no owner table. The approval also allows one added public method instead; the choice of the constructor is a detail of this document. No existing public method of `TimerMaster` is deleted or renamed. LLD-011 records the same approval rule for its own additions; §7 has `add_dmiss` and the constructor of `DeadlineMonitor`, which are under the same item. The legacy race of issue #60 stays: an old-table thread can publish a release under the new TT publication generation [Current]. Such a release is logged like any other (OI-DM-13). §11 has the case of a release around a legacy table publication that the client does not take.

## 7. DeadlineMonitor, Reporter and FaultMonitor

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

**Constructor change.** The constructor of `DeadlineMonitor` takes the Event object, and `start()` returns false for a null object [Current]. In the design it takes the list of deadline sources, and a missing Event object is no error. `marked_total()` [Current] stays a public method of `DeadlineMonitor`; it returns the count of marked Event records, which the EVT deadline source keeps: `DeadlineSource` has a method `marked_total()` with the default 0, and the monitor adds the values of its sources. The added public method `FaultMonitor::add_dmiss` and the changed constructor of `DeadlineMonitor` (list of deadline sources) are (approved) items under OI-DM-03 (repository rule on new public APIs); the same item holds the hand-over of the log and the owner table to `TimerMaster` (§6). No existing public method is deleted or renamed. The interface `DeadlineSource` and the place of the count behind `marked_total()` are details of this document.

**Start and stop by `main`.** `EvtRuntime::start_threads_locked()` creates `DeadlineMonitor`, and `main` does not start the Event runtime in the 011 Phase 0 mode [Current]. In the design `main` owns the monitor in both Timer Master modes (D-DM-03), through a new class `DeadlineService` that holds the order of the steps below; `main` creates it and calls its `start()` and `stop()`. The class is a detail of this document:

1. Create and initialize the TT completion object (§3.6), and create the TT release log and the owner table, before the constructor of `TimerMaster` resets `/timpani_ttsched`, because the library maps both objects together, and before the node connects to TIMPANI-O; this place in the start is a detail of this document. `main` does this part itself. A table arrives only after the connect [Current]. Then create the Event object through the Event runtime; not in the 011 Phase 0 mode.
2. Start the monitor with the TT deadline source, and with the EVT deadline source when the Event object exists. If the monitor does not start, the Event object is removed, as the 008 rule says, and TIMPANI-N logs it.
3. Start the reporters: the Event poller (`EvtFaultPoller`) through the Event runtime, then the TT miss reporter. For steps 1 and 3 the start of the Event runtime is split into the object step and the poller step; the methods are `create_object()`, `scan_object()`, `start_poller()`, `stop_poller()` and `remove_object()`. If the Event poller does not start, nobody would report an Event miss: the monitor is stopped, the Event object is removed, and a new monitor starts with the same TT deadline source, which keeps its state. If the TT miss reporter does not start, TIMPANI-N logs it; the misses are then counted and not reported. The split and the two failure cases are details of this document.
4. Stop order (D-DM-03): the reporters (`EvtFaultPoller`, TT miss reporter), then the monitor. After the monitor has stopped, the Event object is removed and the `magic` of the TT completion object is set to 0; the higher documents do not fix the order of these two steps, and the code removes the Event object first. This keeps the order of `EvtRuntime::stop()` today: poller, monitor, object [Current]; in the design the Event runtime no longer holds the monitor. The TT miss reporter stops before the monitor, so it does not see the last counters. `DeadlineService::stop()` therefore writes the counters of every slot that has any to the node log as its last step, with `scans` and `scan_overrun`, and adds nothing to `FaultMonitor` in that step. `main` calls `stop()` after the last release and before the node disconnects from TIMPANI-O, because the reports of the reporters use this connection. These points are details of this document.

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

The TT miss reporter is the reporter of D-DM-10. It is a reporter thread that is not on the detection path; it sets no scheduling policy of its own and runs below the monitor priority. It adds a positive difference only under the owner that it knows. Counts of an owner that has left are written to the node log and are not added (SRS-013-FR-N-014); this holds for a retired owner as well: after the retire mark the reporter adds nothing for the slot, and the counters reach the node log when the next TT publication moves them to `prev`; the reporter logs `prev` when its `owner_epoch` differs from the last one that the reporter logged for the slot. The reporter also writes to the node log: one line for a task whose `unbound` count is above 0, once per owner; and a counter line for a task when `late`, `expired`, `unjudged` or `closed_by_update` differs from the last counter line of the task. Between two counter lines of one slot there are at least `COUNTER_LOG_TICKS` = 10 (candidate) reporter periods, 1 s; a change in between is written with the next line. A line names the task by the two hashes, and only when they belong to the owner of the counters. The log lines are details of this document. A report needs the names of the workload and the task, so `main` records the names and the slot of every TT entry of a table, also when it finds no process for it; a client can bind later, and the legacy removal needs the workload hash for the retire mark. The Event path keeps `EvtFaultPoller` as built.

**`FaultMonitor::add_dmiss(workload_id_hash, task_id_hash, n)`.** The method is (approved), OI-DM-03. Under `dmiss_mutex_` it adds `n` to the per-task DMISS count of the key (workload hash, task hash) and reads the limit of the key. It asks the report gate when the limit is greater than 0 and the count is greater than the limit. After it released the mutex, it calls the fault callback with a `FaultEvent` that carries the two hashes and `fault_type = FAULT_DMISS`, if the gate gave the report to this call; the other fields of the event are 0, because the monitor has no CPU number and no BPF times. A call with `n` = 0 does nothing. This is the rule that `FaultMonitor::ring_buf_callback()` applies to one `FAULT_DMISS` event [Current]: the count against `current_limit`, one report per workload through `DmissReportGate`, the callback outside the mutex. The callback sends the FaultInfo message in the calling thread [Current]; here that is the reporter thread, which is a detail of this document. No protobuf message changes. `clear_state()` clears counts, limits and the gate on every table apply [Current]; the reporter does not change this rule (OI-DM-09).

## 8. BPF Change

- Under D-DM-07 option B (approved, OI-DM-05) the program `tt_job_complete` (`SEC("fentry/futex_wake")` in `timpani-n/src/bpf/timpani.bpf.c`) is removed in the same step in which the completion record is introduced. It is the only BPF code that emits `FAULT_DMISS` [Current]. The include of `sample-apps/src/tt_completion.h` in `timpani.bpf.c` and its entry in the BPF build rule of `timpani-n/CMakeLists.txt` [Current] are removed with the header. BPF then makes no TT deadline judgment, and the dependency on `futex_wake` in kernel BTF is removed with the program.
- `FAULT_DMISS` keeps the value 0 in `timpani-n/src/bpf/maps.h` and stays reserved: the value is not reused for another fault type, and no BPF code emits it. User space still uses it as the type of the event that `add_dmiss` hands to the fault callback (§7). The layout of `struct FaultEvent` does not change (SRS-013-FR-B-002). The ring buffer path stays: `fault_ringbuf`, `emit_l2_fault()` with `FAULT_BUDGET_EXCEED`, and the poll loop and the callback of `FaultMonitor` [Current]. The `FAULT_DMISS` branch of the callback stays in the code and gets no event from BPF; it uses the same internal function as `add_dmiss` for the count and the report decision. Both points are details of this document.

## 9. Constants

| Name | Value | Marker | Where used |
|:--|:--|:--|:--|
| `REL_LOG_DEPTH` | 16 | (candidate) | TT release log ring (§2.1); steps 2 to 4 of the scan (§4.2); precondition (§4.3). A power of two (§4.3). |
| `ring_depth` | 16 | (candidate) | Completion record ring of one slot (§2.3). At least `REL_LOG_DEPTH`, and a power of two (§4.3). |
| End-in-progress limit `BUSY_SCAN_LIMIT` | 8 scans | (candidate) | Step 4 of the scan: a record that stays BUSY is closed without verdict. |
| Scan period `DeadlineMonitor::SCAN_PERIOD_NS` | 1 ms | (candidate) | Monitor loop (§4.1). The value in the code today is 1 ms [Current]. |
| Monitor priority `DeadlineMonitor::FIFO_PRIORITY` | `SCHED_FIFO` 97 | (candidate) | Monitor thread, below Timer Master 99 and Replenisher 98; the three priorities are those of the code today [Current]. |
| Reporter period | 100 ms | (candidate) | TT miss reporter (§7). `EvtFaultPoller` uses the same period [Current]. |
| `STATS_READ_TRIES` | 8 | (candidate) | Tries of the TT miss reporter for one consistent view or owner entry (§2.4). |
| `COUNTER_LOG_TICKS` | 10 reporter periods, 1 s | (candidate) | Smallest distance of two counter lines of one slot in the node log (§7). |
| Precondition margin | 4 | (candidate) | Not-monitorable check (§4.3). |
| Detection bound | 2 ms | (candidate) | One scan period plus the wake delay; SRS-013-FR-N-002. Measured and fixed in P2. |
| `slot_count`, `slot_size`, object size | 32, 576 bytes, 18,496 bytes | (candidate) for the sizes | TT completion object (§2.3). `TIMPANI_MAX_TASKS` = 32 [Current]. |

## 10. Real-Time Discipline

| Path | Allowed | Not allowed |
|:--|:--|:--|
| Monitor scan (thread `SCHED_FIFO` 97 (candidate), on a non-isolated CPU; the service unit enforces the placement (approved), OI-DM-10) | Two clock reads per scan with one full memory barrier after them, the absolute sleep, atomic loads of the log, the owner table and the TT completion object, updates of private state, the stores of a changed view (§2.4). The Event scan of 008 with its compare-and-swap. | Heap allocation, a lock, blocking I/O, gRPC, log output, a retry loop in the TT deadline source, a system call inside a deadline source. |
| Timer Master release path (`wake_task()`, `Phase0RtPort::fire()`) | The stores of `log_release()` and one load of the TT publication generation, next to the publish call. | A new lock, a system call, heap allocation, a write of the owner table. |
| Library end write (application thread, at the next `ttsched_wait_*()` call) | The two loads of the end write guard, the stores of `write_end()`, one full memory barrier and one clock read through the vDSO. | A blocking system call, a lock, a loop. The marker system call is removed under D-DM-07 option B. |
| TT miss reporter (not on the detection path; it sets no scheduling policy of its own and runs below the monitor priority) | The mutex of `FaultMonitor`, gRPC through the fault callback, log output, bounded retries of a read. | A write to the log, the owner table or the TT completion object; a wait that the monitor depends on. |

The "Not allowed" cell of the TT miss reporter is a detail of this document.

## 11. Race Analysis

| Interleaving | What each side sees | Outcome | Counter |
|:--|:--|:--|:--|
| End stamped before `t_dl`, scan after `t_dl`, BUSY visible | Library: stored BUSY, read `t_end <= t_dl`, has not stored DONE. Monitor: `now_tai > t_dl`, reads BUSY for `c`. | No verdict in this scan. A later scan reads DONE and judges with `t_end`. | `on_time` |
| Scan before the BUSY store | Monitor: `now_tai > t_dl`, reads neither BUSY nor DONE. Library: its BUSY store becomes visible after that load, and it reads the clock after the store is visible (§3.4). | Expiry. The later end has `t_end > t_dl`; it is recorded and not read again. | `expired`, once |
| Library dies in BUSY | Monitor: BUSY for `c` in every scan. | After 8 scans (candidate) the Job is closed without verdict. Later releases have no end and expire at their own `t_dl`. A later release with the same ring position (every 16th release) meets a BUSY word with an older counter. The read rule of §3.5 reads it as "no end", so this release expires as well, as AC-013-06 says. Limit: the BUSY word also stays when the slot gets another owner, because TIMPANI-N writes nothing in the object during operation. The counter of a new task starts at 0 [Current], so a Job of the new owner at this ring position meets a BUSY word with a newer counter (closed as `unjudged` at once) or with its own counter (closed as `unjudged` after the limit), until an end write of the new owner replaces the word. | `unjudged` once, then `expired`; after an owner change `unjudged` for the Jobs of the new owner at this ring position until one of them ends |
| Completion record overwritten by `c + 16` | Monitor (late): a record of a newer Job in `done[c % 16]`, or a word that changed during the read to a counter other than `c`. | Closed without verdict. | `unjudged` |
| A whole end write with the same counter inside one read | Library: a Job with the counter `c` and another TT publication generation than the record writes all four steps between the first and the last load of the monitor. Monitor: the word is the same, `tt_gen` is not. | No verdict in this scan; the next scan reads the finished record (§3.5). Without the second load of `tt_gen` the old `t_end` could be taken for the new Job. | none in this scan |
| Completion record overwritten across a TT publication | Monitor (late): the legacy mode adds one to every counter at a TT publication without a release [Current], so the ring position of `c` is reached after fewer than 16 releases. The record there has a newer TT publication generation. | Closed without verdict by the Job order of §3.5, as AC-013-09 asks. Limit: `ring_depth` has to cover `REL_LOG_DEPTH` plus the TT publications that can happen while one entry stays in the log. | `unjudged` |
| Release log entry replaced during the read | Monitor: `seq_word` odd, of another sequence number, or changed. | Closed without verdict, no retry. Step 3 moves the cursor in the next scan. | `unjudged` |
| Bind seen one scan late | Library: bound, then took Jobs and wrote ends. Monitor: sees the bind word in the next scan; the scans before it counted the logged releases as `unbound` and moved the cursor. | The bind walk starts at the cursor, not at the oldest entry in the ring, and goes on over an entry that was replaced (`unjudged`, §4.2). A release that a scan counted as `unbound` before it saw the bind word stays `unbound`, also when it is newer than the bind point; this can only be the first Job after a bind. Every later Job is judged. | `unbound` |
| Owner change with open Jobs | Monitor: `owner_epoch` changed. | The entries from the cursor to the newest entry are closed; the task is unbound. A release of the new owner that is logged before this scan is closed as well and is counted for the owner that left; this is a detail of this document. | `closed_by_update` |
| End of a Job of an old owner after an owner change | Old client: its Job was taken before the slot got another owner. `tt_job_end()` runs at its next wait call, at any later time. New owner: its client has stored its own bind word in the slot. | The end write guard fails for the old client: the `bind_word` of the slot is not the word it stored last, so it writes nothing (§3.4). While the client of the new owner has not bound, the guard can pass; the record then carries a TT publication generation of the old owner, and the read rule of §3.5 reads it as "no end" for a Job of the new owner. One slot has one writer while the bind word is unchanged (§2.3). Remaining window: the guard is a check before the stores and not one atomic step with them. An old client that passed the guard and is delayed before its stores until the client of the new owner has bound still writes its four steps. If they replace a completion record of the new owner that no scan has read yet, that Job reads as "no end" (older TT publication generation) and is counted as `expired` at its `t_dl`; while the word of the old client is BUSY with a newer counter, the Job at the cursor reads as "overwritten". At most one Job of the new owner is affected. | none; in the remaining window `expired` or `unjudged` for one Job of the new owner |
| Bind word stored late by a client of an old owner | Old client: preempted between its snapshot and its bind store, across the owner change; it then stores its bind word in the slot of the new owner. New owner: its client finds at its next bind that the word in the slot is not its own and stores its bind word again (§3.3). | An end of the new owner between the two stores fails the guard and is not written. That one Job has no end: it is counted as `expired` at its `t_dl`, or as `unbound` when the scan has not bound the new owner yet. Every later Job is judged as usual. | `expired` or `unbound` for one Job of the new owner |
| Retained task hung across a new TT publication | Monitor: `owner_epoch` unchanged; the task stays bound; the cursor continues. | The open Job expires at its `t_dl`, once. Every later release expires at its own `t_dl`. The count in `FaultMonitor` is cleared by the table apply [Current] (OI-DM-09). | `expired` |
| Release around a table publication that the client does not take | Library [Current]: a legacy TT publication makes a release that the client was woken for, but has not read yet, stale. Or, in both modes, the wait returns -1 while the object is not valid, the client maps the object again, and a release is published in that time. The release is never started. Monitor: a log entry of a retained, bound task with no end. | The entry expires at its `t_dl`: a counted miss that the application did not cause. This design adds no rule for it; it is solved together with issue #60, OI-DM-13. The library behaviour is read from the code and was not run. | `expired` |
| Daemon restart with a client that kept its mapping | Client: `magic` 0 in `/timpani_ttsched`, then a new `instance_id` at its next bind. New daemon: the TT completion object initialized with all slots zeroed, empty monitor state, every task unbound. | The client binds again; judging starts after the new bind point. Jobs open while the daemon was down are not judged (OI-DM-12). A task that waits only through the 009 wait functions binds again only after the application calls `ttsched_init()` (§3.6). | `unbound` until the bind |
| End write of a Job that was taken before a daemon restart | Client: `tt_job_end()` runs at its next wait call, after the new daemon initialized the object. The `instance_id` of the header is not the value of its bind, and the `bind_word` of its slot is not the word it stored last. | The end write guard fails, and the client writes nothing (§3.4). Remaining limit, OI-DM-12: an end write that passes the guard before the daemon initializes the slot and stores after it. Its stores can then land in the initialized object. TT publication generation values repeat after a clean restart [Current], so the record can carry the TT publication generation and the counter of a Job of the new run; if that release comes after the new bind point, a scan can read a valid end for a Job that has not ended. | none; in the remaining window `on_time` for one Job that has not ended |
| Counter wrap | Both sides compare with `(int32_t)(a - b)`; `c % ring_depth` and the log position stay consistent because both depths are powers of two (§4.3). | No effect. | none |
| Table apply between two reporter reads | Reporter: a difference that was counted before `clear_state()` [Current] and is added after it. | The misses enter the new count of `FaultMonitor`; accepted in P1, OI-DM-09. | `late`, `expired` |

- **Object after a restart.** TIMPANI-N initializes the TT completion object at every daemon start (§3.6): all bind words and completion records are zeroed, and the `instance_id` is new. So no word of an earlier daemon run stays in the object, although a clean stop removes `/timpani_ttsched` and a new object starts again at a low TT publication generation [Current]. A client that took a Job before the restart writes nothing, because the end write guard finds another `instance_id` (§3.4). The remaining limit is an end write that passes the guard before the daemon initializes the slot and stores after it (row above, OI-DM-12).
- **Record overwritten across a TT publication.** In the legacy mode a TT publication adds one to every counter without a release [Current], so the counter `c + 16` can be reached after fewer than 16 releases. The read rule of §3.5 therefore uses the Job order: a record of a newer TT publication generation in `done[c % 16]` means "overwritten", and the scan counts `unjudged`, as AC-013-09 asks. The limit of the rule is the depth of the ring (§3.5).

## 12. Test Touchpoints

This section says what the tests drive; it gives no result. The record protocol tests include the internal headers of §5 from a test, as `timpani-n/tests/test_timpani_evt_shm.cpp` and `timpani-n/tests/test_libttsched.cpp` do for the existing protocols [Current]. The scan tests call `tt_scan_task()` with the time as an input.

| Host test | What it drives | AC-013 IDs |
|:--|:--|:--|
| Release log write and read | The five steps of the write, each followed by a read; a replaced entry; the sequence number wrap. | AC-013-09 |
| End write and end read | The end write guard with a changed `bind_word`, a changed `instance_id` and no bind; the four steps with a clock that the test sets; a read after each step; a BUSY store of the Job itself between the two word loads of a read that started on a record of an older Job; a whole end write with the same counter and another TT publication generation inside one read; a clock read that fails; the four outcomes, with a record of a newer Job, of an older Job and of another TT publication generation, and with a BUSY word of a newer and of an older counter; `t_end == t_dl`. | AC-013-02, AC-013-04, AC-013-15 |
| End write against the scan | Every order of the BUSY store, the clock read, the DONE store and the scan around `t_dl`; an end after the expiry verdict. | AC-013-03, AC-013-15 |
| Scan: open Jobs and overrun | A Job with no end, a Job that blocks, one miss per release; an end after n later releases, with and without a late end of the overrunning Job. | AC-013-01, AC-013-05, AC-013-14 |
| Scan: owner table and bind | An owner kept across a TT publication, an owner changed, a slot freed. The retire mark, with the counters kept until a new `owner_epoch` arrives. A task that fails a precondition of §4.3. Bind word and bind point, a bind seen late, an entry replaced during the bind walk, a bind word that the library stores again, no object, a client that never binds. | AC-013-07, AC-013-08 |
| Scan: stalled monitor | More than `REL_LOG_DEPTH` releases between two scans; a record overwritten; the end-in-progress limit; the releases after a writer that died in BUSY. | AC-013-09, AC-013-15 |
| Scan path | The scan function links against no clock and no sleep; the monitor loop with test deadline sources. | AC-013-13 |
| `FaultMonitor::add_dmiss`, monitor core, EVT deadline source | Count against the limit, one report per workload with the common gate, no limit set; the existing Event scan cases through the source; start and stop order; start without the Event object. | AC-013-01, AC-013-11 |
| Library end path | `tt_job_end()` at the three sites; the Job state at the five assignments that save the deadline today; the 009 wait functions (SRS-013-FR-L-006). | none |

Only a target shows the following. AC-013-06 (a killed process), AC-013-10 (kernel TAI offset of 37 s set before the start), AC-013-12 (the 011 Phase 0 mode) and AC-013-16 (the 16 TT release cases of PR #58) are target runs only (SRS-013 §7). A target also has to show the two Timer Master modes with the real release threads and the load of the BPF scheduler without the `fentry/futex_wake` program. The same holds for the thread policy and placement of the monitor thread and for the vDSO path of the clock read in the library. The two full memory barriers of §3.4 are a rule of the code: a code review checks them for each target architecture, and the host test "End write against the scan" drives the orders around them. A target run of AC-013-04 and AC-013-07 in the legacy mode can show one `expired` of a retained task right after a table update. This can be the release that the client did not take around the publication (§11, OI-DM-13); it is not by itself a defect of the monitor. Detection latency, the cost of one scan and Timer Master release jitter with the release log are P2 measurements (OI-DM-06).

## 13. Traceability

Every requirement of SRS-013 appears in at least one row. The acceptance criteria are in REQ-013 §5, and §12 maps the host tests to them.

| Section | SRS-013 IDs |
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

## 14. Open Items

The items OI-DM-01 to OI-DM-14 and their decisions are in REQ-013 §11. This document defines no item. The items that decide a part of this document are listed here.

- OI-DM-02: §2.3, §3.3 to §3.6 and §5. OI-DM-03: §2.1, §3.2 and §6 (with the hand-over of the log and the owner table to `TimerMaster`); in §7 the monitor thread in the 011 Phase 0 mode, `FaultMonitor::add_dmiss` and the constructor of `DeadlineMonitor`. OI-DM-04: the overrun count in §4.2. OI-DM-05: §8 and the marker rows of §5.
- OI-DM-06: every (candidate) number of §9, among them `REL_LOG_DEPTH` and `ring_depth`. OI-DM-09: the clear of the count in §7. OI-DM-10: the placement in §10. OI-DM-11: the trust boundary in §2.3.
- OI-DM-12: the limits of a daemon restart in §3.6 and §11. OI-DM-13: issue #60 in §6 and the release around a table publication in §11. OI-DM-14: the value of `t_dl` in §2.1.

## Revision History

| Version | Date | Change |
|:--|:--|:--|
| 0.1 | 2026-12-25 | First draft for review (issue #59). |
| 0.2 | 2026-12-28 | Project Leader decisions on OI-DM-01 to OI-DM-14 recorded (REQ-013 §11). |
| 0.3 | 2026-12-28 | Details aligned with the implementation in PR #127. |
| 0.4 | 2026-12-30 | TT deadline value described as set by TIMPANI-O (period start + D, PR #134); state of the implementation updated. |
