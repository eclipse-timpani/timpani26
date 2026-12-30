// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

#include <linux/types.h>

#ifdef __cplusplus
extern "C" {
#endif

#define SLOT_NONE 0xFFFFFFFF

#define SCHED_TYPE_TT 0
#define SCHED_TYPE_CBS 1
#define SCHED_TYPE_BEST_EFFORT 2

/* L2 execution-interval state (TaskMeta.job_state). An execution interval is
 * kernel activation -> first run -> voluntary sleep. It is not a Job: Job
 * boundaries are reported by the worker, not observed by BPF.
 * JOB_WAITING = outside an interval (asleep), JOB_ACTIVE = inside one. */
#define JOB_WAITING 0
#define JOB_ACTIVE 1

/* Flags of the current execution interval (TaskMeta.job_flags).
 * Bits 0, 2, 3 and 4 are retired and must not be reused (LLD-008 4.1): MIT
 * violation, early deadline miss, marker and deadline miss. BPF judges no
 * L2 deadline and no inter-arrival time. Bit 5 is reserved for the task-exit
 * record. */
#define JOB_FLAG_THROTTLED (1u << 1) /* server was throttled in this interval */
#define JOB_FLAG_CARRYOVER (1u << 6) /* interval started without a refill */

/* Tolerance of the activation refill rule only (see cbs_on_activation() in
 * job_fsm.h). Candidate value, to be confirmed by measurement. */
#define CBS_ACT_TOL_US 50u

struct PartitionInfo {
    __u64 task_id_hash;
    __u64 cgroup_id;
    __u8  layer;
    __u8  asil_level;
    __u64 cpu_mask;
};

struct TtSlotKey {
    __u32 cpu;
    __u32 slot_idx;
};

struct TtSlotBpf {
    __u64 workload_id_hash;
    __u64 task_id_hash;
    __u32 offset_us;
    __u32 duration_us;
    __u32 deadline_us;
    __u32 cpu;
};

struct CbsState {
    __u64 task_id_hash;
    __u32 budget_us;
    __u32 period_us;          /* T_s: length of a replenishment window */
    __u32 remaining_us;
    __u32 deadline_us;        /* kept for user space; BPF does not use it */
    __u64 exec_start_ns;
    __u64 replenish_at_ns;    /* end of the current window; 0 = none yet */
    __u32 exec_frac_ns;       /* sub-us carry between charges (0..999) */
    __u32 throttle_episodes;  /* entries into the throttled state */
    __u32 throttled;          /* 1 while the task waits for the window end */
    __u32 _pad;
};

struct TaskMeta {
    __u64 workload_id_hash;
    __u64 task_id_hash;
    __u32 assigned_cpu;       /* CPU this TT/CBS task is scheduled on */
    __u32 slot_duration_us;   /* TT slot duration; 0 for non-TT tasks */
    __u8  scheduling_type;
    __u8  layer;
    __u8  tt_runnable;
    __u8  job_state;          /* L2 only: JOB_WAITING / JOB_ACTIVE */
    __u64 activation_ns;      /* L2: t_act of the current interval */
    __u64 cgroup_id;
    /* L2 execution-interval bookkeeping, written by job_fsm.h */
    __u32 job_flags;          /* JOB_FLAG_*, reset at interval start */
    __u32 run_seq;            /* interval counter */
    __u64 t_start_ns;         /* first run after activation; 0 until set */
    __u64 queue_key_ns;       /* t_act, or promotion time (FIFO queue today) */
    __u32 budget_used_us;     /* per interval */
    __u32 _pad;
};

/* FaultEvent.fault_type. Values are never reused (SRS-008 FR-B-022). */
/* Reserved: BPF judges no deadline and never emits it. User space uses it as
 * the type of the event that FaultMonitor::add_dmiss() hands on (LLD-013 8). */
#define FAULT_DMISS 0
#define FAULT_BUDGET_EXCEED 1
#define FAULT_MIT_VIOLATION 2         /* retired: never emitted by BPF */
#define FAULT_WAKEUP_LATENCY_EXCEED 3 /* reserved */
#define FAULT_WATCHDOG 4              /* reserved */

/* Layout of LLD-008 4.1. The last three fields say which execution interval
 * an L2 event belongs to; they are 0 in a TT event. */
struct FaultEvent {
    __u64 workload_id_hash;
    __u64 task_id_hash;
    __u32 cpu;
    __u8  fault_type;
    __u8  _pad[3];
    __u64 expected_deadline_ns; /* BUDGET_EXCEED: window end; DMISS: 0 */
    __u64 actual_completion_ns; /* BUDGET_EXCEED: throttle entry; DMISS: 0 */
    __u32 run_seq;              /* TaskMeta.run_seq of the interval */
    __u32 flags;                /* JOB_FLAG_* of the interval */
    __u64 activation_ns;        /* t_act of the interval */
};

/* Context of the BPF program timpani_replenish_kick (LLD-008 4.4). User
 * space fills cbs_key and cpu; the program fills the other fields and the
 * kernel copies the context back. The program reads the server state and
 * never writes it. */
struct ReplenishKickArgs {
    __u64 cbs_key;          /* in: key of the server in the CBS map */
    __u32 cpu;              /* in: CPU the server is assigned to */
    __u32 throttled;        /* out: 1 while the task waits for the window end */
    __u32 remaining_us;     /* out */
    __u32 kicked;           /* out: 1 if the CPU was asked to reschedule */
    __u64 replenish_at_ns;  /* out: end of the current window; 0 = none */
};

/* Counters of the CBS promotion scan, kept in .bss for the daemon to read.
 * They change no scheduling decision; they exist so that a target run can
 * show that throttled servers are promoted and how long after their window
 * end (SRS-008 TMG-003).
 *
 * "late" is the time from the window end to the promotion of a server that
 * had no budget left. It contains everything that kept the CPU from
 * running the scan: a TT slot, a task with slice left, a late kick.
 * Buckets: up to each PROMOTE_LATE_LIMIT<n>_US, and above the last. */
#define PROMOTE_LATE_LIMIT0_US 50
#define PROMOTE_LATE_LIMIT1_US 100 /* candidate limit of SRS-008 TMG-003 */
#define PROMOTE_LATE_LIMIT2_US 500
#define PROMOTE_LATE_LIMIT3_US 1000
#define PROMOTE_LATE_LIMIT4_US 5000
#define PROMOTE_LATE_BUCKETS 6

struct PromoteStats {
    __u64 promotions;   /* tasks moved from the throttled to the ready queue */
    __u64 refills;      /* of these: budget refilled at a window end */
    __u64 late_sum_ns;  /* over the refills */
    __u64 late_max_ns;  /* may miss a value when two CPUs promote at once */
    __u64 late_bucket[PROMOTE_LATE_BUCKETS];
};

/*
 * KernelControl — 2-bank handover state, placed in .bss by the BPF program
 * and written by BpfLoader (userspace) via the skeleton bss map.
 *
 *   active_bank_idx   : 0 or 1 — which bank the BPF program reads from.
 *                       BpfLoader writes the shadow bank index here as the
 *                       single atomic handover step (D-02).
 *   tt_handover_gate  : 1 while a handover is in progress. BPF enqueue()
 *                       holds new TT activations on their assigned-CPU
 *                       private queues while the gate is set; CBS and
 *                       best-effort dispatches are unaffected.
 *   bank_active_refs  : per-bank callback reference count. Each banked
 *                       callback acquires and revalidates one reference
 *                       before its lookups and releases it on every return
 *                       when the load-time .rodata flag banking_enabled is
 *                       set (Phase 0). In legacy single-bank mode
 *                       (banking_enabled == 0) both acquire and release
 *                       skip the reference count atomics entirely.
 *                       The old bank is cleaned only after its ref count
 *                       reaches 0 after the handover.
 *
 * All fields are volatile: the BPF program reads them, userspace writes
 * them. Not `volatile const` — D-02 requires userspace-writable .bss.
 */
struct KernelControl {
    volatile __u32 active_bank_idx;
    volatile __u32 tt_handover_gate;
    /* 64-bit: the BPF target has no 32-bit atomic patterns, so the
     * callback-wide __sync_fetch_and_add/sub requires a 64-bit operand
     * (clang -target bpf crashes on s32). */
    volatile __u64 bank_active_refs[2];
};

#ifdef __cplusplus
}
#endif
