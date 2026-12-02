// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT
// Dual MIT/GPL is required for BPF programs to load

#include <vmlinux.h>
#include <bpf/bpf_core_read.h>
#include <bpf/bpf_helpers.h>
#include <bpf/bpf_tracing.h>

#define _LINUX_TYPES_H  // Prevent linux/types.h redefinition clash with
                        // vmlinux.h
#include "maps.h"
#include "job_fsm.h"
#include "../../../sample-apps/src/tt_completion.h"

// SCX DSQ IDs
// TT tasks use SCX_DSQ_LOCAL_ON | cpu directly — no per-CPU TT DSQs.
#define DSQ_CBS 101
#define DSQ_THROTTLED 102
#define DSQ_BE 103
#define DSQ_TT_HELD_BASE 104
#define PROMOTE_BUDGET 16
#define TT_ACTIVE_RUNNING 0xffffffffffffffffULL
#define TT_HELD_RETIRED_BASE 0x80000000U
#define TT_HELD_CPU_MASK 0x3fU

/* Isolated CPU bitmask injected by BpfLoader before attach.
 * Used by select_cpu() and enqueue() to validate assigned_cpu. */
volatile const __u64 isolated_cpu_mask = 0;

/* Load-time 2-bank mode selector injected into .rodata before load/attach.
 * Fixed for the lifetime of the attached scheduler so callbacks never race
 * a legacy-to-banked transition: 0 (legacy) skips bank ref-count atomics
 * on both acquire and release; 1 (Phase 0) takes symmetric per-bank refs. */
volatile const __u32 banking_enabled = 0;

/*
 * 2-bank handover control (DESIGN PHASE-4 / D-02).
 * Lives in .bss so BpfLoader can write it via the skeleton bss map.
 * Initialized to bank 0, gate open, no active refs.
 */
struct KernelControl kernel_control = {
    .active_bank_idx = 0,
    .tt_handover_gate = 0,
    .bank_active_refs = {0, 0},
};
volatile __u32 tt_kick_cpu_request = 64;
volatile __u64 tt_hold_failure_count = 0;
volatile __u64 tt_decrement_failure_count = 0;

/* Fault events lost because the ring buffer was full (SRS-008 FR-B-023).
 * A lost event never changes a scheduling decision. */
volatile __u64 fault_drop_count = 0;

static __always_inline void count_fault_drop(void)
{
    __sync_fetch_and_add(&fault_drop_count, 1);
}

/* Counters of the promotion scan (maps.h). Read by the daemon for its log;
 * no scheduling decision depends on them. */
struct PromoteStats promote_stats = {};

// SCX_DSQ_LOCAL and SCX_SLICE_DFL are enums in vmlinux.h
// Removing incorrect macro fallbacks that redefine them to 0

struct {
    __uint(type, BPF_MAP_TYPE_HASH);
    __uint(max_entries, 1024);
    __type(key, __u64);
    __type(value, struct PartitionInfo);
} partition_map SEC(".maps");

/*
 * 2-bank configuration maps (D-01). Each map exists as _0 and _1; the
 * active bank is selected at lookup time via kernel_control.active_bank_idx.
 * BpfLoader prepares the shadow bank, then flips active_bank_idx in .bss
 * as the single handover step (D-02).
 */
struct {
    __uint(type, BPF_MAP_TYPE_HASH);
    __uint(max_entries, 2048);
    __type(key, struct TtSlotKey);
    __type(value, struct TtSlotBpf);
} tt_table_map_0 SEC(".maps");

struct {
    __uint(type, BPF_MAP_TYPE_HASH);
    __uint(max_entries, 2048);
    __type(key, struct TtSlotKey);
    __type(value, struct TtSlotBpf);
} tt_table_map_1 SEC(".maps");

struct {
    __uint(type, BPF_MAP_TYPE_HASH);
    __uint(max_entries, 1024);
    __type(key, __u64);
    __type(value, struct CbsState);
} cbs_map_0 SEC(".maps");

struct {
    __uint(type, BPF_MAP_TYPE_HASH);
    __uint(max_entries, 1024);
    __type(key, __u64);
    __type(value, struct CbsState);
} cbs_map_1 SEC(".maps");

struct {
    __uint(type, BPF_MAP_TYPE_ARRAY);
    __uint(max_entries, 128);  // Max CPUs
    __type(key, __u32);
    __type(value, __u32);
} current_slot_map SEC(".maps");

struct {
    __uint(type, BPF_MAP_TYPE_ARRAY);
    __uint(max_entries, 128);  // Max CPUs
    __type(key, __u32);
    __type(value, __u64);
} tt_active_until_map SEC(".maps");

struct {
    __uint(type, BPF_MAP_TYPE_ARRAY);
    __uint(max_entries, 128);  // Max CPUs
    __type(key, __u32);
    __type(value, __u64);
} next_tt_start_map SEC(".maps");

struct {
    __uint(type, BPF_MAP_TYPE_ARRAY);
    __uint(max_entries, 128);  // Max CPUs
    __type(key, __u32);
    __type(value, __u64);
} tt_runnable_count_map SEC(".maps");

struct {
    __uint(type, BPF_MAP_TYPE_ARRAY);
    __uint(max_entries, 128);  // Max CPUs
    __type(key, __u32);
    __type(value, __u64);
} tt_held_count_map SEC(".maps");

struct {
    __uint(type, BPF_MAP_TYPE_ARRAY);
    __uint(max_entries, 128);  // Max CPUs
    __type(key, __u32);
    __type(value, __u64);
} tt_retired_count_map SEC(".maps");

struct {
    __uint(type, BPF_MAP_TYPE_HASH);
    __uint(max_entries, 4096);
    __type(key, __u32);
    __type(value, __u32);  // assigned CPU, or encoded retired CPU
} tt_held_cpu_map SEC(".maps");

struct {
    __uint(type, BPF_MAP_TYPE_HASH);
    __uint(max_entries, 4096);
    __type(key, __u32);  // pid
    __type(value, struct TaskMeta);
} task_meta_map_0 SEC(".maps");

struct {
    __uint(type, BPF_MAP_TYPE_HASH);
    __uint(max_entries, 4096);
    __type(key, __u32);  // pid
    __type(value, struct TaskMeta);
} task_meta_map_1 SEC(".maps");

struct {
    __uint(type, BPF_MAP_TYPE_RINGBUF);
    __uint(max_entries, 4096 * 16);
} fault_ringbuf SEC(".maps");

// SCX helpers (kfuncs) usually predefined if correctly linked, or we can
// declare them as extern
extern s32 scx_bpf_create_dsq(__u64 dsq_id, __s32 node) __ksym;
/* 1: a CBS task that is alone on its CPU is throttled too (see the note
 * above emit_l2_fault()). Selected by the CMake option of the same name;
 * off by default until it is verified on a target. */
#ifndef TIMPANI_SCX_ENQ_LAST
#define TIMPANI_SCX_ENQ_LAST 0
#endif
#ifndef TIMPANI_SCX_USE_NEW_DSQ_API
#error "TIMPANI_SCX_USE_NEW_DSQ_API must be selected by CMake"
#endif
#if TIMPANI_SCX_USE_NEW_DSQ_API
extern void scx_bpf_dsq_insert(struct task_struct* p, __u64 dsq_id, u64 slice,
                               u64 enq_flags) __ksym;
extern bool scx_bpf_dsq_move(struct bpf_iter_scx_dsq* it,
                             struct task_struct* p, __u64 dsq_id,
                             __u64 enq_flags) __ksym;
extern bool scx_bpf_dsq_move_to_local(__u64 dsq_id) __ksym;
#define scx_bpf_dispatch scx_bpf_dsq_insert
#define scx_bpf_dispatch_from_dsq scx_bpf_dsq_move
#define scx_bpf_consume scx_bpf_dsq_move_to_local
#else
extern void scx_bpf_dispatch(struct task_struct* p, __u64 dsq_id, u64 slice,
                             u64 enq_flags) __ksym;
extern bool scx_bpf_dispatch_from_dsq(struct bpf_iter_scx_dsq* it,
                                      struct task_struct* p, __u64 dsq_id,
                                      __u64 enq_flags) __ksym;
extern bool scx_bpf_consume(__u64 dsq_id) __ksym;
#endif
extern void scx_bpf_kick_cpu(__s32 cpu, u64 flags) __ksym;
extern int bpf_iter_scx_dsq_new(struct bpf_iter_scx_dsq* it, __u64 dsq_id,
                                __u64 flags) __ksym;
extern struct task_struct* bpf_iter_scx_dsq_next(
    struct bpf_iter_scx_dsq* it) __ksym;
extern void bpf_iter_scx_dsq_destroy(struct bpf_iter_scx_dsq* it) __ksym;

static __always_inline __u64 cbs_key_from_meta(const struct TaskMeta* meta)
{
    return meta->workload_id_hash ^ meta->task_id_hash;
}

/* CBS budget rules live in job_fsm.h (activation-based replenishment
 * window). BPF refills the budget only at an activation (runnable) and at a
 * promotion (promotion scan of dispatch). Enqueue never refills.
 * User space writes the server state only when it registers the task.
 *
 * A task that is alone on its CPU is kept running by the kernel without
 * going through enqueue(), so by default it is neither throttled nor
 * reported while it overruns. Built with TIMPANI_SCX_ENQ_LAST=1, the
 * scheduler sets SCX_OPS_ENQ_LAST: the kernel then passes such a task to
 * enqueue() when its slice ends, and it is throttled like any other task.
 * Its CPU goes idle and dispatch() does not run there, so the daemon's
 * backup replenisher runs timpani_replenish_kick at the window end to make
 * the CPU schedule again (LLD-008 4.4, DDR-008 D-07).
 *
 * TIMPANI_SCX_ENQ_LAST=1 is not verified on a target. Open points, from
 * the kernel sources:
 * - From the kernel version that has SCX_OPS_ENQ_MIGRATION_DISABLED on
 *   (6.18 has it, 6.12 does not), a migration-disabled task does not reach
 *   enqueue(): the kernel puts it on the local DSQ, and with
 *   SCX_OPS_ENQ_LAST nothing then asks the idle CPU to schedule. That flag
 *   and a local dispatch of such tasks are needed before the option is
 *   used there. Exiting tasks have the same bypass; SCX_OPS_ENQ_EXITING is
 *   set together with SCX_OPS_ENQ_LAST for them.
 * - The option applies to every SCHED_EXT task: a TT task that uses up its
 *   slice while it is alone goes through enqueue() as well.
 *
 * Known limits, until the per-CPU ordered queues of LLD-008 4.2 and 4.4:
 * - DSQ_CBS and DSQ_THROTTLED are one queue each for the node, so the CPU
 *   that runs the promotion scan or consumes a ready task need not be the
 *   assigned CPU of the task.
 * - DSQ_THROTTLED is FIFO and the promotion scan looks at PROMOTE_BUDGET
 *   entries. With more throttled servers than that on a node, a server
 *   whose window has ended can wait behind servers that are not due yet. */

static __always_inline void emit_l2_fault(const struct TaskMeta* meta,
                                          __u8 fault_type,
                                          __u64 expected_deadline_ns,
                                          __u64 actual_completion_ns)
{
    struct FaultEvent* fault;

    fault = bpf_ringbuf_reserve(&fault_ringbuf, sizeof(*fault), 0);
    if (!fault) {
        count_fault_drop();
        return;
    }

    /* Reserved memory is not zeroed: every byte is written here. */
    fault->workload_id_hash = meta->workload_id_hash;
    fault->task_id_hash = meta->task_id_hash;
    fault->cpu = bpf_get_smp_processor_id();
    fault->fault_type = fault_type;
    __builtin_memset(fault->_pad, 0, sizeof(fault->_pad));
    fault->expected_deadline_ns = expected_deadline_ns;
    fault->actual_completion_ns = actual_completion_ns;
    fault->run_seq = meta->run_seq;
    fault->flags = meta->job_flags;
    fault->activation_ns = meta->activation_ns;
    bpf_ringbuf_submit(fault, 0);
}

static __always_inline __u64 tt_runnable_load(__u64* count)
{
    return count ? __sync_fetch_and_add(count, 0) : 0;
}

static __always_inline bool tt_runnable_decrement(__u64* count)
{
    __u64 current;

    if (!count)
        return false;
    current = tt_runnable_load(count);
#pragma unroll
    for (int attempt = 0; attempt < 8; ++attempt) {
        if (current == 0)
            return false;
        if (__sync_val_compare_and_swap(count, current, current - 1) == current)
            return true;
        current = tt_runnable_load(count);
    }
    /* Exhausted retries while count > 0: record in a sticky counter that is
     * never cleared by reset_tt_hold_tracking(), so a counter leak between
     * attempts cannot pass the next handover health check silently. */
    __sync_fetch_and_add(&tt_decrement_failure_count, 1);
    return false;
}

static __always_inline bool tt_active_on_cpu(__u32 cpu, __u64 now)
{
    __u64* runnable_count = bpf_map_lookup_elem(&tt_runnable_count_map, &cpu);
    __u64* active_until = bpf_map_lookup_elem(&tt_active_until_map, &cpu);

    if (tt_runnable_load(runnable_count) > 0)
        return true;

    return active_until && *active_until > now;
}

static __always_inline bool tt_held_is_retired(__u32 value)
{
    return (value & TT_HELD_RETIRED_BASE) != 0;
}

static __always_inline __u32 tt_held_retired_cpu(__u32 value)
{
    return value & TT_HELD_CPU_MASK;
}

static __always_inline void mark_tt_runnable(struct TaskMeta* meta, __u32 cpu)
{
    __u64* runnable_count;
    __u64 active_until = TT_ACTIVE_RUNNING;

    if (!meta->tt_runnable) {
        runnable_count = bpf_map_lookup_elem(&tt_runnable_count_map, &cpu);
        if (runnable_count) {
            __sync_fetch_and_add(runnable_count, 1);
            meta->tt_runnable = 1;
        }
    }

    bpf_map_update_elem(&tt_active_until_map, &cpu, &active_until, BPF_ANY);
}

static __always_inline void mark_tt_not_runnable(struct TaskMeta* meta,
                                                 __u32 cpu)
{
    __u64* runnable_count;
    __u64 inactive = 0;

    if (!meta->tt_runnable)
        return;

    runnable_count = bpf_map_lookup_elem(&tt_runnable_count_map, &cpu);
    if (tt_runnable_decrement(runnable_count))
        meta->tt_runnable = 0;

    if (tt_runnable_load(runnable_count) == 0)
        bpf_map_update_elem(&tt_active_until_map, &cpu, &inactive, BPF_ANY);
}

static __always_inline bool mark_tt_held(__u32 pid, struct TaskMeta* meta,
                                         __u32 cpu)
{
    __u32* held_cpu = bpf_map_lookup_elem(&tt_held_cpu_map, &pid);
    __u64* held_count;
    __u64* runnable_count;
    __u64 active_until = TT_ACTIVE_RUNNING;

    if (held_cpu)
        return !tt_held_is_retired(*held_cpu);
    held_count = bpf_map_lookup_elem(&tt_held_count_map, &cpu);
    runnable_count = bpf_map_lookup_elem(&tt_runnable_count_map, &cpu);
    if (!held_count || !runnable_count ||
        bpf_map_update_elem(&tt_held_cpu_map, &pid, &cpu, BPF_ANY) != 0) {
        __sync_fetch_and_add(&tt_hold_failure_count, 1);
        return false;
    }
    __sync_fetch_and_add(held_count, 1);
    if (!meta->tt_runnable)
        __sync_fetch_and_add(runnable_count, 1);
    meta->tt_runnable = 1;
    bpf_map_update_elem(&tt_active_until_map, &cpu, &active_until, BPF_ANY);
    return true;
}

static __always_inline bool release_tt_held(__u32 pid,
                                            struct TaskMeta* meta,
                                            __u32 cpu)
{
    __u32* held_cpu = bpf_map_lookup_elem(&tt_held_cpu_map, &pid);
    __u64 active_until = TT_ACTIVE_RUNNING;

    if (!held_cpu || tt_held_is_retired(*held_cpu))
        return false;
    meta->tt_runnable = 1;
    bpf_map_update_elem(&tt_active_until_map, &cpu, &active_until, BPF_ANY);
    return true;
}

static __always_inline bool resolve_tt_held(__u32 pid)
{
    __u32* held_cpu = bpf_map_lookup_elem(&tt_held_cpu_map, &pid);
    __u64* held_count;

    if (!held_cpu || tt_held_is_retired(*held_cpu))
        return false;
    held_count = bpf_map_lookup_elem(&tt_held_count_map, held_cpu);
    if (!held_count || bpf_map_delete_elem(&tt_held_cpu_map, &pid) != 0)
        return false;
    tt_runnable_decrement(held_count);
    return true;
}

static __always_inline bool finish_tt_revalidation(__u32 pid)
{
    __u32* held_cpu = bpf_map_lookup_elem(&tt_held_cpu_map, &pid);
    __u64* retired_count;
    __u32 cpu;

    if (!held_cpu || !tt_held_is_retired(*held_cpu))
        return false;
    cpu = tt_held_retired_cpu(*held_cpu);
    retired_count = bpf_map_lookup_elem(&tt_retired_count_map, &cpu);
    if (!retired_count ||
        bpf_map_delete_elem(&tt_held_cpu_map, &pid) != 0)
        return false;
    tt_runnable_decrement(retired_count);
    return true;
}

static __always_inline bool retire_tt_held(__u32 pid)
{
    __u32* held_cpu = bpf_map_lookup_elem(&tt_held_cpu_map, &pid);
    __u64* held_count;
    __u64* runnable_count;
    __u64* retired_count;
    __u32 cpu;
    __u32 retired;
    __u64 inactive = 0;

    if (!held_cpu || tt_held_is_retired(*held_cpu))
        return true;
    cpu = *held_cpu;
    retired = TT_HELD_RETIRED_BASE | cpu;
    held_count = bpf_map_lookup_elem(&tt_held_count_map, &cpu);
    runnable_count = bpf_map_lookup_elem(&tt_runnable_count_map, &cpu);
    retired_count = bpf_map_lookup_elem(&tt_retired_count_map, &cpu);
    if (!held_count || !runnable_count || !retired_count ||
        bpf_map_update_elem(&tt_held_cpu_map, &pid, &retired, BPF_ANY) != 0)
        return false;
    tt_runnable_decrement(held_count);
    tt_runnable_decrement(runnable_count);
    __sync_fetch_and_add(retired_count, 1);
    if (tt_runnable_load(runnable_count) == 0)
        bpf_map_update_elem(&tt_active_until_map, &cpu, &inactive, BPF_ANY);
    return true;
}

static __always_inline void cleanup_tt_held(__u32 pid)
{
    __u32* held_cpu = bpf_map_lookup_elem(&tt_held_cpu_map, &pid);

    if (!held_cpu)
        return;
    if (tt_held_is_retired(*held_cpu)) {
        finish_tt_revalidation(pid);
        return;
    }

    __u64* held_count = bpf_map_lookup_elem(&tt_held_count_map, held_cpu);
    __u64* runnable_count =
        bpf_map_lookup_elem(&tt_runnable_count_map, held_cpu);
    __u64 inactive = 0;
    tt_runnable_decrement(held_count);
    tt_runnable_decrement(runnable_count);
    if (tt_runnable_load(runnable_count) == 0)
        bpf_map_update_elem(&tt_active_until_map, held_cpu, &inactive,
                            BPF_ANY);
    bpf_map_delete_elem(&tt_held_cpu_map, &pid);
}

static __always_inline __u32 us_until_next_tt(__u32 cpu, __u64 now)
{
    __u64* next_tt_start = bpf_map_lookup_elem(&next_tt_start_map, &cpu);

    if (!next_tt_start || *next_tt_start == 0)
        return 0xffffffffU;
    if (*next_tt_start <= now)
        return 1;

    __u64 delta_us = (*next_tt_start - now) / 1000ULL;

    if (delta_us == 0)
        return 1;
    if (delta_us > 0xffffffffULL)
        return 0xffffffffU;

    return (__u32)delta_us;
}

static __always_inline __u64 cbs_enqueue_flags(__u64 enq_flags)
{
    return enq_flags & ~(SCX_ENQ_PREEMPT | SCX_ENQ_HEAD | SCX_ENQ_LAST);
}

static __always_inline bool cpu_is_isolated(__u32 cpu)
{
    return cpu < 64 && (isolated_cpu_mask & (1ULL << cpu));
}

/* SCX_ENQ_LAST (passed by the kernel only with TIMPANI_SCX_ENQ_LAST=1):
 * the task was the last one runnable on this CPU, and the CPU goes idle
 * after this enqueue. Ask it to schedule once more, so that it looks at
 * its queues again. Flag 0: no preemption, also not idle-only, because the
 * CPU is not idle yet. */
static __always_inline void resched_this_cpu(void)
{
    scx_bpf_kick_cpu((__s32)bpf_get_smp_processor_id(), 0);
}

/* Tasks this scheduler has no queue for. The global DSQ is consumed by the
 * kernel before dispatch(), on the next scheduling cycle. */
static __always_inline void enqueue_global(struct task_struct* p,
                                           __u64 enq_flags)
{
    scx_bpf_dispatch(p, SCX_DSQ_GLOBAL, SCX_SLICE_DFL, enq_flags);
    if (enq_flags & SCX_ENQ_LAST)
        resched_this_cpu();
}

/*
 * 2-bank lookup helpers (D-01 / DESIGN PHASE-4).
 *
 * A callback acquires one bank reference before any lookup, then re-reads the
 * selector. A successful revalidation pins that bank for the callback even
 * if userspace switches the selector immediately afterwards. If a switch
 * races the first acquisition, the mismatched reference is released and the
 * callback retries before touching a banked map.
 */
static __always_inline __u32 current_bank(void)
{
    __u32 bank = kernel_control.active_bank_idx;
    return bank < 2 ? bank : 0;
}

static __always_inline void release_bank_ref(__u32 bank)
{
    if (!banking_enabled)
        return;
    if (bank < 2)
        __sync_fetch_and_sub(&kernel_control.bank_active_refs[bank], 1);
}

static __always_inline bool acquire_current_bank(__u32* bank)
{
    /* Legacy single-bank mode: banking_enabled is fixed at 0 in .rodata
     * before attach, so no bank flip can race the callback and both acquire
     * and release skip the per-bank reference count atomics. */
    if (!banking_enabled) {
        *bank = current_bank();
        return true;
    }

#pragma unroll
    for (int attempt = 0; attempt < 4; ++attempt) {
        __u32 selected = current_bank();

        __sync_fetch_and_add(&kernel_control.bank_active_refs[selected], 1);
        if (current_bank() == selected) {
            *bank = selected;
            return true;
        }
        release_bank_ref(selected);
    }
    return false;
}

static __always_inline struct TaskMeta* lookup_task_meta(__u32 pid, __u32 bank)
{
    if (bank >= 2)
        return NULL;
    if (bank == 0)
        return bpf_map_lookup_elem(&task_meta_map_0, &pid);
    return bpf_map_lookup_elem(&task_meta_map_1, &pid);
}

static __always_inline struct CbsState* lookup_cbs(__u64 key, __u32 bank)
{
    if (bank >= 2)
        return NULL;
    if (bank == 0)
        return bpf_map_lookup_elem(&cbs_map_0, &key);
    return bpf_map_lookup_elem(&cbs_map_1, &key);
}

static __always_inline void release_held_tt_tasks(__u32 bank, __u32 cpu)
{
    struct bpf_iter_scx_dsq it;
    struct task_struct* p;
    __u64* held_count;
    int scanned = 0;

    if (!banking_enabled)
        return;
    if (cpu >= 64 || !(isolated_cpu_mask & (1ULL << cpu)))
        return;
    held_count = bpf_map_lookup_elem(&tt_held_count_map, &cpu);
    if (tt_runnable_load(held_count) == 0 && tt_hold_failure_count == 0)
        return;
    bpf_iter_scx_dsq_new(&it, DSQ_TT_HELD_BASE + cpu, 0);
    while ((p = bpf_iter_scx_dsq_next(&it))) {
        struct TaskMeta* meta;
        __u32 pid;

        if (scanned++ >= PROMOTE_BUDGET)
            break;
        pid = p->pid;
        meta = lookup_task_meta(pid, bank);
        if (meta && meta->scheduling_type == SCHED_TYPE_TT) {
            __u32 assigned_cpu = meta->assigned_cpu;

            if (assigned_cpu == cpu &&
                (isolated_cpu_mask & (1ULL << cpu)) &&
                release_tt_held(pid, meta, assigned_cpu)) {
                if (scx_bpf_dispatch_from_dsq(
                        &it, p, SCX_DSQ_LOCAL_ON | assigned_cpu,
                        SCX_ENQ_PREEMPT)) {
                    if (!resolve_tt_held(pid))
                        __sync_fetch_and_add(&tt_hold_failure_count, 1);
                    scx_bpf_kick_cpu(assigned_cpu, SCX_KICK_PREEMPT);
                    continue;
                }
                __sync_fetch_and_add(&tt_hold_failure_count, 1);
                continue;
            }
        }
        if (retire_tt_held(pid)) {
            /* The SHM generation and task mapping are already published.
             * Wake a removed task only so libttsched can revalidate that map;
             * the wake must not become a TT job, and the task must leave the
             * held queue before the update can be acknowledged. */
            if (scx_bpf_dispatch_from_dsq(
                    &it, p, SCX_DSQ_LOCAL_ON | cpu, SCX_ENQ_PREEMPT)) {
                scx_bpf_kick_cpu(cpu, SCX_KICK_PREEMPT);
                continue;
            }
        }
        __sync_fetch_and_add(&tt_hold_failure_count, 1);
    }
    bpf_iter_scx_dsq_destroy(&it);
}

static __always_inline void promote_throttled_if_replenished(
    __u64 now, __u32 bank)
{
    struct bpf_iter_scx_dsq it;
    struct task_struct* p;
    int scanned = 0;

    bpf_iter_scx_dsq_new(&it, DSQ_THROTTLED, 0);
    while ((p = bpf_iter_scx_dsq_next(&it))) {
        struct TaskMeta* meta;
        struct CbsState* cbs;
        __u32 pid;
        __u64 key;

        if (scanned++ >= PROMOTE_BUDGET)
            break;

        pid = p->pid;
        meta = lookup_task_meta(pid, bank);
        if (!meta || meta->scheduling_type != SCHED_TYPE_CBS)
            continue;

        key = cbs_key_from_meta(meta);
        cbs = lookup_cbs(key, bank);
        if (!cbs)
            continue;

        /* Rule 3: refill once the window has ended; the new window starts
         * now and the task is appended behind the ones already waiting.
         * Every CPU scans DSQ_THROTTLED: only the one whose move succeeds
         * touches the server. */
        if (cbs_promote_due(cbs, now) &&
            scx_bpf_dispatch_from_dsq(&it, p, DSQ_CBS, 0)) {
            __u64 late_ns;
            int is_refill = cbs_promote_is_refill(cbs, now, &late_ns);

            cbs_try_promote(cbs, now);
            promote_stats_add(&promote_stats, is_refill, late_ns);
            job_fsm_on_promote(meta, now);
            scx_bpf_kick_cpu(meta->assigned_cpu, SCX_KICK_IDLE);
        }
    }
    bpf_iter_scx_dsq_destroy(&it);
}

SEC("struct_ops.s/init_task")
int BPF_PROG(init_task, struct task_struct* p, struct scx_init_task_args* args)
{
    return 0;
}

SEC("struct_ops/select_cpu")
s32 BPF_PROG(select_cpu, struct task_struct* p, s32 prev_cpu, u64 wake_flags)
{
    __u32 pid = p->pid;
    __u32 bank;
    struct TaskMeta* meta;

    if (!acquire_current_bank(&bank))
        return prev_cpu;
    meta = lookup_task_meta(pid, bank);
    if (meta && (meta->scheduling_type == SCHED_TYPE_TT ||
                 meta->scheduling_type == SCHED_TYPE_CBS)) {
        /* The CBS activation time is recorded in runnable(). */
        /* Steer to the CPU assigned in the schedule table */
        __u32 cpu = meta->assigned_cpu;
        if (cpu < 64 && (isolated_cpu_mask & (1ULL << cpu))) {
            release_bank_ref(bank);
            return (s32)cpu;
        }
    }
    release_bank_ref(bank);
    return prev_cpu;
}

/* A wakeup of an L2 task starts an execution interval. Rule 1: the budget is
 * refilled here if the previous window has ended; otherwise the interval
 * runs on what is left and is marked CARRYOVER. Called before enqueue(). */
SEC("struct_ops/runnable")
void BPF_PROG(runnable, struct task_struct* p, u64 enq_flags)
{
    __u32 pid = p->pid;
    __u32 bank;
    struct TaskMeta* meta;

    if (!acquire_current_bank(&bank))
        return;
    meta = lookup_task_meta(pid, bank);
    if (meta && meta->scheduling_type == SCHED_TYPE_CBS &&
        meta->job_state == JOB_WAITING)
        job_fsm_start_interval(meta, lookup_cbs(cbs_key_from_meta(meta), bank),
                               bpf_ktime_get_ns());
    release_bank_ref(bank);
}

SEC("struct_ops/enqueue")
void BPF_PROG(enqueue, struct task_struct* p, u64 enq_flags)
{
    __u32 pid = p->pid;
    __u32 bank;
    struct TaskMeta* meta;

    if (!acquire_current_bank(&bank)) {
        enqueue_global(p, enq_flags);
        return;
    }
    meta = lookup_task_meta(pid, bank);
    if (!meta) {
        release_bank_ref(bank);
        enqueue_global(p, enq_flags);
        return;
    }

    if (meta->scheduling_type == SCHED_TYPE_TT) {
        if (kernel_control.tt_handover_gate) {
            __u32 acpu = meta->assigned_cpu;

            if (acpu < 64 && (isolated_cpu_mask & (1ULL << acpu))) {
                if (!mark_tt_held(pid, meta, acpu))
                    __sync_fetch_and_add(&tt_hold_failure_count, 1);
                scx_bpf_dispatch(p, DSQ_TT_HELD_BASE + acpu, SCX_SLICE_DFL,
                                 enq_flags);
                scx_bpf_kick_cpu(acpu, SCX_KICK_IDLE);
            } else {
                enqueue_global(p, enq_flags);
            }
        } else {
            /* Dispatch directly to the assigned CPU's local DSQ, then kick
             * that CPU with preemption so TT always wins over running CBS
             * work. */
            __u32 acpu = meta->assigned_cpu;
            if (acpu < 64 && (isolated_cpu_mask & (1ULL << acpu))) {
                mark_tt_runnable(meta, acpu);
                scx_bpf_dispatch(p, SCX_DSQ_LOCAL_ON | acpu, SCX_SLICE_DFL,
                                 enq_flags | SCX_ENQ_PREEMPT);
                scx_bpf_kick_cpu(acpu, SCX_KICK_PREEMPT);
            } else {
                /* Fallback: global DSQ (should not happen in normal
                 * operation) */
                enqueue_global(p, enq_flags);
            }
        }
    } else if (meta->scheduling_type == SCHED_TYPE_CBS) {
        /* N1: CBS budget check — throttle if budget exhausted */
        __u64 key = cbs_key_from_meta(meta);
        __u64 cbs_flags = cbs_enqueue_flags(enq_flags);
        struct CbsState* cbs = lookup_cbs(key, bank);
        if (cbs) {
            /* Rule 2: a server without budget that is still runnable
             * waits in DSQ_THROTTLED; BUDGET_EXCEED is reported once per
             * throttle episode. No refill here, also when the window is
             * already over: the next promotion scan refills it (rule 3). */
            __u64 now = bpf_ktime_get_ns();
            int verdict = cbs_on_enqueue(cbs, meta);

            if (verdict != CBS_ENQ_READY) {
                if (verdict == CBS_ENQ_THROTTLE_ENTER)
                    emit_l2_fault(meta, FAULT_BUDGET_EXCEED,
                                  cbs->replenish_at_ns, now);
                scx_bpf_dispatch(p, DSQ_THROTTLED, SCX_SLICE_DFL,
                                 cbs_flags);
            } else {
                scx_bpf_dispatch(p, DSQ_CBS, SCX_SLICE_DFL, cbs_flags);
            }
            /* The last task of this CPU: a ready one must be picked up
             * again by dispatch(); a throttled one runs again only through
             * replenishment, which this CPU does itself if the window has
             * already ended and the backup replenisher triggers
             * otherwise. */
            if (cbs_enqueue_needs_resched(cbs, verdict,
                                          (enq_flags & SCX_ENQ_LAST) != 0,
                                          now))
                resched_this_cpu();
        } else {
            scx_bpf_dispatch(p, SCX_DSQ_GLOBAL, SCX_SLICE_DFL, cbs_flags);
            if (enq_flags & SCX_ENQ_LAST)
                resched_this_cpu();
        }
    } else {
        scx_bpf_dispatch(p, DSQ_BE, SCX_SLICE_DFL, enq_flags);
    }
    release_bank_ref(bank);
}

SEC("struct_ops/dispatch")
void BPF_PROG(dispatch, s32 cpu, struct task_struct* prev)
{
    /* TT tasks: dispatched via SCX_DSQ_LOCAL_ON in enqueue() — already on
     * this CPU's local DSQ, no additional consume needed here. */
    __u64 now = bpf_ktime_get_ns();
    __u32 bank;

    if (!acquire_current_bank(&bank))
        return;
    if (!kernel_control.tt_handover_gate)
        release_held_tt_tasks(bank, (__u32)cpu);
    if (tt_active_on_cpu((__u32)cpu, now)) {
        release_bank_ref(bank);
        return;
    }
    promote_throttled_if_replenished(now, bank);
    release_bank_ref(bank);

    /* 2nd priority: CBS */
    if (scx_bpf_consume(DSQ_CBS))
        return;
}

SEC("struct_ops/running")
void BPF_PROG(running, struct task_struct* p)
{
    __u32 pid = p->pid;
    __u32 bank;
    struct TaskMeta* meta;

    finish_tt_revalidation(pid);
    if (!acquire_current_bank(&bank))
        return;
    meta = lookup_task_meta(pid, bank);
    if (meta) {
        __u64 now = bpf_ktime_get_ns();
        /* N1: Record CBS execution start */
        if (meta->scheduling_type == SCHED_TYPE_CBS) {
            __u64 key = cbs_key_from_meta(meta);
            struct CbsState* cbs = lookup_cbs(key, bank);
            if (cbs) {
                __u32 effective_us;
                __u32 next_tt_us;

                job_fsm_on_running(meta, now);
                effective_us = cbs->remaining_us;
                next_tt_us = us_until_next_tt((__u32)bpf_get_smp_processor_id(),
                                              now);
                if (next_tt_us < effective_us)
                    effective_us = next_tt_us;
                if (effective_us == 0)
                    effective_us = 1;

                cbs->exec_start_ns = now;
                p->scx.slice = (__u64)effective_us * 1000ULL;
            }
        }
    }
    release_bank_ref(bank);
}

SEC("struct_ops/stopping")
void BPF_PROG(stopping, struct task_struct* p, bool runnable)
{
    __u32 pid = p->pid;
    __u32 bank;
    struct TaskMeta* meta;

    if (!acquire_current_bank(&bank))
        return;
    meta = lookup_task_meta(pid, bank);
    if (!meta) {
        release_bank_ref(bank);
        return;
    }

    __u64 now = bpf_ktime_get_ns();

    /* N1: CBS budget deduction */
    if (meta->scheduling_type == SCHED_TYPE_CBS) {
        __u64 key = cbs_key_from_meta(meta);
        struct CbsState* cbs = lookup_cbs(key, bank);
        if (cbs && cbs->exec_start_ns > 0) {
            /* Rule 2: charge only. Running out of budget is not reported
             * here; the report belongs to the throttle entry in enqueue(),
             * so a task that uses its budget and then sleeps raises
             * nothing. The window end is left untouched. No L2 deadline
             * is judged here (DDR-008 D-20). */
            meta->budget_used_us += cbs_charge(cbs, now);
            /* Go through enqueue() to be throttled, not back to the local
             * DSQ (LLD-008 4.4). */
            if (runnable && cbs->remaining_us == 0)
                p->scx.slice = 0;
        }
    }

    if (meta->scheduling_type == SCHED_TYPE_TT && !runnable)
        mark_tt_not_runnable(meta, bpf_get_smp_processor_id());
    release_bank_ref(bank);
}

/* A voluntary sleep ends the execution interval of an L2 task. Dequeues for
 * other reasons (attribute change, migration) do not. */
SEC("struct_ops/quiescent")
void BPF_PROG(quiescent, struct task_struct* p, u64 deq_flags)
{
    __u32 pid = p->pid;
    __u32 bank;
    struct TaskMeta* meta;

    if (!(deq_flags & SCX_DEQ_SLEEP))
        return;
    if (!acquire_current_bank(&bank))
        return;
    meta = lookup_task_meta(pid, bank);
    if (meta && meta->scheduling_type == SCHED_TYPE_CBS)
        job_fsm_on_quiescent(meta);
    release_bank_ref(bank);
}

/* fentry instead of a syscall tracepoint, which slows every syscall system-wide */
SEC("fentry/futex_wake")
int BPF_PROG(tt_job_complete, u32* uaddr, unsigned int flags, int nr_wake,
             u32 bitset)
{
    if (bitset != TIMPANI_TT_COMPLETE_BITSET || nr_wake != 1)
        return 0;

    __u32 tid = (__u32)bpf_get_current_pid_tgid();
    __u32 bank;
    struct TaskMeta* meta;

    if (!acquire_current_bank(&bank))
        return 0;
    meta = lookup_task_meta(tid, bank);
    if (!meta || meta->scheduling_type != SCHED_TYPE_TT) {
        release_bank_ref(bank);
        return 0;
    }

    struct timpani_tt_completion completion;
    __u64 now = bpf_ktime_get_tai_ns();
    if (bpf_probe_read_user(&completion, sizeof(completion), uaddr) ||
        !completion.deadline_ns || now <= completion.deadline_ns) {
        release_bank_ref(bank);
        return 0;
    }

    struct FaultEvent fault = {};
    fault.fault_type = FAULT_DMISS;
    fault.task_id_hash = meta->task_id_hash;
    fault.workload_id_hash = meta->workload_id_hash;
    fault.cpu = bpf_get_smp_processor_id();
    fault.expected_deadline_ns = completion.deadline_ns;
    fault.actual_completion_ns = now;
    if (bpf_ringbuf_output(&fault_ringbuf, &fault, sizeof(fault), 0))
        count_fault_drop();
    release_bank_ref(bank);
    return 0;
}

SEC("syscall")
int BPF_PROG(kick_tt_cpu)
{
    __u32 cpu = tt_kick_cpu_request;

    if (cpu < 64)
        scx_bpf_kick_cpu((__s32)cpu, SCX_KICK_PREEMPT);
    return 0;
}

/* Kick of the backup replenisher (LLD-008 4.4, DDR-008 D-07), run from user
 * space with the context copied in and out. Reports the state of one server
 * and asks its CPU to reschedule if a throttled task is due for promotion.
 * Reads the server state, never writes it.
 *
 * Flag 0, not SCX_KICK_IDLE: a CPU that is just going idle must not miss
 * the kick. Flag 0 does not preempt: on an idle CPU the kick leads to
 * dispatch() and its promotion scan; on a CPU that runs a task with slice
 * left, the kernel keeps that task and dispatch() runs only when its slice
 * ends. The promotion then waits that long (at most the running server's
 * remaining budget); the caller looks at the server again meanwhile.
 *
 * Result: 0, or 1 when the server is due on a CPU this scheduler does not
 * manage. No kick is sent then, and the caller must see that as a failed
 * run and not as a kick that a TT slot held back. */
SEC("syscall")
int timpani_replenish_kick(struct ReplenishKickArgs* args)
{
    struct ReplenishKickArgs out = {};
    struct CbsState* cbs = NULL;
    __u64 now = bpf_ktime_get_ns();
    __u64 key = args->cbs_key;
    __u32 cpu = args->cpu;
    __u32 bank;
    bool banked;
    int due;
    int unmanaged_cpu;

    banked = acquire_current_bank(&bank);
    if (banked)
        cbs = lookup_cbs(key, bank);
    due = cbs_replenish_kick(cbs, now, tt_active_on_cpu(cpu, now), &out);
    if (banked)
        release_bank_ref(bank);

    unmanaged_cpu = due && !cpu_is_isolated(cpu);
    if (due && !unmanaged_cpu) {
        scx_bpf_kick_cpu((__s32)cpu, 0);
        out.kicked = 1;
    }

    args->throttled = out.throttled;
    args->remaining_us = out.remaining_us;
    args->kicked = out.kicked;
    args->replenish_at_ns = out.replenish_at_ns;
    return unmanaged_cpu;
}

SEC("struct_ops.s/init")
s32 BPF_PROG(init)
{
    scx_bpf_create_dsq(DSQ_CBS, -1);
    scx_bpf_create_dsq(DSQ_THROTTLED, -1);
    scx_bpf_create_dsq(DSQ_BE, -1);
    #pragma unroll
    for (int cpu = 0; cpu < 64; ++cpu) {
        if (isolated_cpu_mask & (1ULL << cpu))
            scx_bpf_create_dsq(DSQ_TT_HELD_BASE + (__u32)cpu, -1);
    }

    return 0;
}

SEC("struct_ops/exit_task")
void BPF_PROG(exit_task, struct task_struct* p,
              struct scx_exit_task_args* args)
{
    cleanup_tt_held(p->pid);
}

SEC(".struct_ops.link")
/* See the note on a task that is alone on its CPU above emit_l2_fault(). */
#if TIMPANI_SCX_ENQ_LAST
#define TIMPANI_OPS_FLAGS \
    (SCX_OPS_SWITCH_PARTIAL | SCX_OPS_ENQ_LAST | SCX_OPS_ENQ_EXITING)
#else
#define TIMPANI_OPS_FLAGS SCX_OPS_SWITCH_PARTIAL
#endif

struct sched_ext_ops timpani_ops = {.flags = TIMPANI_OPS_FLAGS,
                                    .init = (void*)init,
                                    .init_task = (void*)init_task,
                                    .exit_task = (void*)exit_task,
                                    .select_cpu = (void*)select_cpu,
                                    .runnable = (void*)runnable,
                                    .enqueue = (void*)enqueue,
                                    .dispatch = (void*)dispatch,
                                    .running = (void*)running,
                                    .stopping = (void*)stopping,
                                    .quiescent = (void*)quiescent,
                                    .name = "timpani"};

char _license[] SEC("license") = "Dual MIT/GPL";
