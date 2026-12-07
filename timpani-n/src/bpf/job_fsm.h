// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

/* L2 execution-interval state machine and CBS replenishment-window rules.
 *
 * Pure functions: no BPF helper, no map access, no event emission. The same
 * header is compiled into the BPF scheduler and into the host unit tests
 * (timpani-n/tests/test_job_fsm.cpp), so the rules are tested off target.
 *
 * Terms:
 *   execution interval  kernel activation -> first run -> voluntary sleep.
 *                       Not a Job; BPF neither counts Jobs nor judges L2
 *                       deadlines, and it does no inter-arrival check.
 *   window              [t, replenish_at_ns): the server may consume at most
 *                       budget_us of CPU time inside it.
 *
 * Budget rules (the only places remaining_us is refilled are 1 and 3):
 *   1. Activation: refill and open a window from t_act if the previous window
 *      has ended (within CBS_ACT_TOL_US), otherwise keep both.
 *   2. Charging saturates remaining_us at 0. A server with no budget that is
 *      still runnable is throttled at enqueue and keeps its window end;
 *      exhausting the budget and then sleeping starts no throttle episode.
 *   3. Promotion: a throttled server is refilled once now >= replenish_at_ns
 *      and its new window starts at now. That happens only in the promotion
 *      scan of dispatch, never at enqueue (SRS-008 FR-B-014(b)).
 *   4. An active, not throttled server is never refilled, even after its
 *      window end has passed.
 */

#pragma once

#include "maps.h"

#ifndef __always_inline
#define __always_inline inline __attribute__((always_inline))
#endif

#define CBS_NS_PER_US 1000ULL
#define CBS_US_MAX 0xffffffffULL

/* Result of cbs_on_enqueue() */
#define CBS_ENQ_READY 0          /* has budget: goes to the ready queue */
#define CBS_ENQ_THROTTLE_ENTER 1 /* new throttle episode: report it once */
#define CBS_ENQ_THROTTLE_STAY 2  /* already throttled: no new report */

/* Wakeup of an L2 task. Returns 1 if it starts an execution interval
 * (WAITING -> ACTIVE), 0 for a requeue inside the current interval. */
static __always_inline int job_fsm_on_runnable(struct TaskMeta* m, __u64 now)
{
    if (m->job_state != JOB_WAITING)
        return 0;

    m->job_state = JOB_ACTIVE;
    m->activation_ns = now;
    m->queue_key_ns = now;
    m->t_start_ns = 0;
    m->budget_used_us = 0;
    m->job_flags = 0;
    m->run_seq++;
    return 1;
}

/* Rule 1. Call at activation only. Returns 1 if the budget was refilled, 0 if
 * the previous window has not ended (budget and window are kept). */
static __always_inline int cbs_on_activation(struct CbsState* c, __u64 t_act)
{
    if (t_act + (__u64)CBS_ACT_TOL_US * CBS_NS_PER_US < c->replenish_at_ns)
        return 0;

    c->remaining_us = c->budget_us;
    c->exec_frac_ns = 0;
    c->throttled = 0;
    c->replenish_at_ns = t_act + (__u64)c->period_us * CBS_NS_PER_US;
    return 1;
}

/* Start of an execution interval with its server: job_fsm_on_runnable() plus
 * rule 1. An interval that starts without a refill is marked CARRYOVER.
 * `c` may be NULL (server not registered yet). Returns 1 if an interval
 * started. */
static __always_inline int job_fsm_start_interval(struct TaskMeta* m,
                                                  struct CbsState* c,
                                                  __u64 now)
{
    if (!job_fsm_on_runnable(m, now))
        return 0;

    if (c && !cbs_on_activation(c, now))
        m->job_flags |= JOB_FLAG_CARRYOVER;
    return 1;
}

/* First run of the current interval. */
static __always_inline void job_fsm_on_running(struct TaskMeta* m, __u64 now)
{
    if (m->job_state == JOB_ACTIVE && m->t_start_ns == 0)
        m->t_start_ns = now;
}

/* Rule 2, charging part. Charges the CPU time since exec_start_ns and returns
 * it in us (saturated at CBS_US_MAX). The sub-us remainder is carried to the
 * next charge inside the same window; a refill drops it, so less than 1 us
 * per window stays uncharged. Exhaustion does not start a throttle episode. */
static __always_inline __u32 cbs_charge(struct CbsState* c, __u64 now)
{
    __u64 total_ns;
    __u64 used_us;

    if (c->exec_start_ns == 0)
        return 0;
    if (now <= c->exec_start_ns) {
        c->exec_start_ns = 0;
        return 0;
    }

    total_ns = (now - c->exec_start_ns) + c->exec_frac_ns;
    used_us = total_ns / CBS_NS_PER_US;
    c->exec_frac_ns = (__u32)(total_ns % CBS_NS_PER_US);
    c->exec_start_ns = 0;

    if (used_us >= c->remaining_us)
        c->remaining_us = 0;
    else
        c->remaining_us -= (__u32)used_us;
    return used_us > CBS_US_MAX ? (__u32)CBS_US_MAX : (__u32)used_us;
}

/* Rule 3 check without side effects: 1 if cbs_try_promote() would succeed. */
static __always_inline int cbs_promote_due(const struct CbsState* c, __u64 now)
{
    return c->remaining_us != 0 || now >= c->replenish_at_ns;
}

/* Rule 3. Returns 1 if the server may run again. No tolerance is applied. */
static __always_inline int cbs_try_promote(struct CbsState* c, __u64 now)
{
    if (c->remaining_us != 0) {
        c->throttled = 0;
        return 1;
    }
    if (now < c->replenish_at_ns)
        return 0;

    c->remaining_us = c->budget_us;
    c->exec_frac_ns = 0;
    c->throttled = 0;
    c->replenish_at_ns = now + (__u64)c->period_us * CBS_NS_PER_US;
    return 1;
}

/* Records the promotion time as the task's queue key. A promoted task goes
 * behind the tasks already waiting. The ready queue is FIFO today, so the
 * caller gets that order by appending; the key is for a ranked queue. */
static __always_inline void job_fsm_on_promote(struct TaskMeta* m, __u64 now)
{
    m->queue_key_ns = now;
}

/* Rule 2, enforcement part. Call when the task is about to be queued.
 * Returns CBS_ENQ_*; CBS_ENQ_THROTTLE_ENTER is returned once per throttle
 * episode. Nothing is refilled here, also when the window has already
 * ended: the task goes to the throttled queue and the next promotion scan
 * refills it (rule 3). */
static __always_inline int cbs_on_enqueue(struct CbsState* c,
                                          struct TaskMeta* m)
{
    if (c->remaining_us != 0) {
        c->throttled = 0;
        return CBS_ENQ_READY;
    }

    m->job_flags |= JOB_FLAG_THROTTLED;
    if (c->throttled)
        return CBS_ENQ_THROTTLE_STAY;

    c->throttled = 1;
    c->throttle_episodes++;
    return CBS_ENQ_THROTTLE_ENTER;
}

/* 1 if cbs_try_promote(c, now) refills the budget at a window end. Then
 * *late_ns is the time since that window end, otherwise 0. A server that
 * still has budget is promoted without a refill, and a server that never
 * opened a window has no window end to be late for. Reads the server only;
 * call it before cbs_try_promote(). */
static __always_inline int cbs_promote_is_refill(const struct CbsState* c,
                                                 __u64 now, __u64* late_ns)
{
    *late_ns = 0;
    if (c->remaining_us != 0 || c->replenish_at_ns == 0 ||
        now < c->replenish_at_ns)
        return 0;
    *late_ns = now - c->replenish_at_ns;
    return 1;
}

/* Bucket of PromoteStats.late_bucket for one lateness. */
static __always_inline __u32 promote_late_bucket(__u64 late_ns)
{
    if (late_ns <= PROMOTE_LATE_LIMIT0_US * CBS_NS_PER_US)
        return 0;
    if (late_ns <= PROMOTE_LATE_LIMIT1_US * CBS_NS_PER_US)
        return 1;
    if (late_ns <= PROMOTE_LATE_LIMIT2_US * CBS_NS_PER_US)
        return 2;
    if (late_ns <= PROMOTE_LATE_LIMIT3_US * CBS_NS_PER_US)
        return 3;
    if (late_ns <= PROMOTE_LATE_LIMIT4_US * CBS_NS_PER_US)
        return 4;
    return 5;
}

/* Counts one promotion. Several CPUs run the promotion scan, so the
 * counters are added atomically; late_max_ns is a plain compare and store
 * and can miss a value in a race, which a diagnostic value may. */
static __always_inline void promote_stats_add(struct PromoteStats* s,
                                              int is_refill, __u64 late_ns)
{
    __u32 bucket;

    __sync_fetch_and_add(&s->promotions, 1);
    if (!is_refill)
        return;

    __sync_fetch_and_add(&s->refills, 1);
    __sync_fetch_and_add(&s->late_sum_ns, late_ns);
    if (late_ns > s->late_max_ns)
        s->late_max_ns = late_ns;
    bucket = promote_late_bucket(late_ns);
    if (bucket < PROMOTE_LATE_BUCKETS)
        __sync_fetch_and_add(&s->late_bucket[bucket], 1);
}

/* Backup replenishment (DDR-008 D-07): what the kick program reports about a
 * server, and whether its CPU must be asked to reschedule. Returns 1 if a
 * task waits in the throttled queue, its window has ended and no TT slot is
 * active on the CPU, which is when the promotion scan of dispatch would
 * promote it. Reads the server only. `c` may be NULL (unknown key): nothing
 * is reported then. cbs_key and cpu of `a` are left as they are. */
static __always_inline int cbs_replenish_kick(const struct CbsState* c,
                                              __u64 now, int tt_active,
                                              struct ReplenishKickArgs* a)
{
    a->throttled = 0;
    a->remaining_us = 0;
    a->kicked = 0;
    a->replenish_at_ns = 0;
    if (!c)
        return 0;

    a->throttled = c->throttled;
    a->remaining_us = c->remaining_us;
    a->replenish_at_ns = c->replenish_at_ns;
    return c->throttled && !tt_active && cbs_promote_due(c, now);
}

/* Whether the kick program asks the CPU to reschedule for a server it does
 * not know (issue #82). After a registration is removed, a throttled task
 * of that server can still wait in the throttled queue of its CPU, and an
 * idle CPU does not scan that queue by itself. The scan then moves the task
 * out. Returns 1 only if the bank was acquired (the lookup was made), the
 * key is not registered and the CPU has L2 queues (isolated). */
static __always_inline int cbs_replenish_rescan(const struct CbsState* c,
                                                int banked, int cpu_isolated)
{
    return banked && !c && cpu_isolated;
}

/* Whether the kick program sends its kick (flag 0): for a server that is
 * due on an isolated CPU (`due` from cbs_replenish_kick()), or for a rescan
 * (cbs_replenish_rescan()). A due server on another CPU gets no kick; the
 * program reports it as unmanaged instead. */
static __always_inline int cbs_replenish_sends_kick(int due, int cpu_isolated,
                                                    int rescan)
{
    return (due && cpu_isolated) || rescan;
}

/* Whether the CPU must be asked to schedule once more after this enqueue.
 * `verdict` is the result of cbs_on_enqueue() for it. `is_last` says that
 * the task was the last one runnable on its CPU (SCX_ENQ_LAST): the CPU
 * goes idle after the enqueue, and dispatch does not run on an idle CPU.
 * Returns 1 only for a last task, and then the assigned CPU of the task is
 * asked, because only it looks at the task's queues:
 * - ready task: dispatch must pick it up from the ready queue;
 * - throttled task whose window has already ended: dispatch must run the
 *   promotion scan now. The backup replenisher would find it only at its
 *   next look at the server, up to one period later.
 * A throttled task inside its window needs nothing here: the backup
 * replenisher wakes the CPU at the window end. */
static __always_inline int cbs_enqueue_needs_resched(const struct CbsState* c,
                                                     int verdict, int is_last,
                                                     __u64 now)
{
    if (!is_last)
        return 0;
    if (verdict == CBS_ENQ_READY)
        return 1;
    return cbs_promote_due(c, now);
}

/* Voluntary sleep. Returns 1 when an execution interval ended. No deadline
 * is judged here or anywhere else in BPF: the L2 deadline is arrival time +
 * D and belongs to the node-side deadline monitor (DDR-008 D-20, SRS-008
 * FR-B-024). */
static __always_inline int job_fsm_on_quiescent(struct TaskMeta* m)
{
    if (m->job_state != JOB_ACTIVE)
        return 0;

    m->job_state = JOB_WAITING;
    return 1;
}
