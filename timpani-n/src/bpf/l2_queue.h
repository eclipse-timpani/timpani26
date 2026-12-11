// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

/* Per-CPU L2 (CBS) queues of the scheduler and the rules that route a task
 * to them (LLD-008 4.2 and 4.4, SRS-008 FR-B-010: an L2 task runs only on
 * its assigned CPU).
 *
 * Pure functions, like job_fsm.h: no BPF helper, no map access. The same
 * header is compiled into the BPF scheduler and into the host unit tests
 * (timpani-n/tests/test_l2_queue.cpp).
 *
 * Each isolated CPU has a ready queue dsq_cbs(cpu) and a throttled queue
 * dsq_throttled(cpu). Only that CPU consumes its ready queue and scans its
 * throttled queue. Other CPUs only insert into them.
 */

#pragma once

#include "job_fsm.h"

/* SCX DSQ ids. TT tasks use SCX_DSQ_LOCAL_ON | cpu directly; the TT-held
 * queue of a CPU is DSQ_TT_HELD_BASE + cpu. */
#define DSQ_BE 103
#define DSQ_TT_HELD_BASE 104
#define DSQ_CBS_BASE 0x100ULL
#define DSQ_THROTTLED_BASE 0x200ULL

/* isolated_cpu_mask has one bit per CPU. */
#define L2_MAX_CPUS 64U

/* Verdict of the promotion scan for one entry of a throttled queue. */
#define L2_SCAN_STAY 0      /* registered here, window not over: wait */
#define L2_SCAN_PROMOTE 1   /* registered here and due: to the ready queue */
#define L2_SCAN_WRONG_CPU 2 /* registered on another isolated CPU */
#define L2_SCAN_ORPHAN 3    /* no usable registration: to the global queue */

static __always_inline int l2_cpu_is_isolated(__u64 mask, __u32 cpu)
{
    return cpu < L2_MAX_CPUS && (mask & (1ULL << cpu)) != 0;
}

/* Ready queue of an isolated CPU. */
static __always_inline __u64 dsq_cbs(__u32 cpu)
{
    return DSQ_CBS_BASE + cpu;
}

/* Throttled queue of an isolated CPU. */
static __always_inline __u64 dsq_throttled(__u32 cpu)
{
    return DSQ_THROTTLED_BASE + cpu;
}

/* 1 if the task has migration disabled, from `migration_disabled` of its
 * task_struct as this BPF program reads it. For the task that runs this
 * program (`is_current`), the BPF entry has most likely added one level
 * itself: the trampoline calls migrate_disable() on 6.12, and on 6.18 with
 * PREEMPT_RCU (all -rt targets). That level ends before another CPU could
 * take the task, so it is not counted. A real section of the task gives one
 * more. On 6.18 the kernel does not pass a task with a real section to
 * enqueue() (SCX_OPS_ENQ_MIGRATION_DISABLED is not set), so a 0 there is
 * read as migratable too. */
static __always_inline int l2_migration_disabled(unsigned int migration_disabled,
                                                 int is_current)
{
    if (is_current)
        return migration_disabled > 1;
    return migration_disabled != 0;
}

/* 1 if `cpu` can take the task from one of its user queues. The kernel
 * takes a task of the CPU's own run queue without a check; a task whose run
 * queue is another CPU only if the task may run on `cpu` and may migrate.
 * Otherwise the task stays in the queue until the watchdog ends the
 * scheduler. */
static __always_inline int l2_task_can_move(__u32 task_cpu, __u32 cpu,
                                            int cpu_allowed,
                                            int migration_disabled)
{
    if (task_cpu == cpu)
        return 1;
    return cpu_allowed && !migration_disabled;
}

/* 1 if enqueue() puts a CBS task into the global queue instead of the
 * queues of its assigned CPU: it has no server, its CPU has no L2 queues,
 * or that CPU could not take it. Its budget is not enforced then. */
static __always_inline int l2_enqueue_is_global(int has_server, __u64 mask,
                                                __u32 assigned_cpu,
                                                int movable)
{
    return !has_server || !l2_cpu_is_isolated(mask, assigned_cpu) || !movable;
}

/* Queue of the assigned CPU for the result of cbs_on_enqueue(). */
static __always_inline __u64 l2_enqueue_dsq(int cbs_verdict,
                                            __u32 assigned_cpu)
{
    if (cbs_verdict == CBS_ENQ_READY)
        return dsq_cbs(assigned_cpu);
    return dsq_throttled(assigned_cpu);
}

/* 1 if the assigned CPU must be kicked (SCX_KICK_IDLE) after the enqueue: a
 * ready task was queued there from another CPU, and an idle CPU does not
 * look at its queues by itself. */
static __always_inline int l2_enqueue_kicks_cpu(int cbs_verdict,
                                                __u32 assigned_cpu,
                                                __u32 this_cpu)
{
    return cbs_verdict == CBS_ENQ_READY && assigned_cpu != this_cpu;
}

/* Verdict of the promotion scan of `cpu` for one task of its throttled
 * queue. `m` and `c` may be NULL. `movable` says whether the assigned CPU
 * can take the task (l2_task_can_move()); it is not looked at without a
 * registration. ORPHAN matches what enqueue() does with such a task
 * (issue #82). Reads its arguments only. */
static __always_inline int l2_scan_verdict(const struct TaskMeta* m,
                                           const struct CbsState* c,
                                           __u32 cpu, __u64 mask,
                                           int movable, __u64 now)
{
    if (!m || m->scheduling_type != SCHED_TYPE_CBS || !c)
        return L2_SCAN_ORPHAN;
    if (!l2_cpu_is_isolated(mask, m->assigned_cpu) || !movable)
        return L2_SCAN_ORPHAN;
    if (m->assigned_cpu != cpu)
        return L2_SCAN_WRONG_CPU;
    if (cbs_promote_due(c, now))
        return L2_SCAN_PROMOTE;
    return L2_SCAN_STAY;
}
