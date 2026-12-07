// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Host tests for timpani-n/src/bpf/l2_queue.h: the ids of the per-CPU L2
// queues and the routing rules of enqueue() and of the promotion scan
// (LLD-008 4.2 and 4.4, SRS-008 FR-B-010). Times are in ns.

#include <set>

#include <gtest/gtest.h>

#include "l2_queue.h"

namespace
{

constexpr __u64 NS_PER_US = 1000ULL;
constexpr __u64 NS_PER_MS = 1000000ULL;
constexpr __u32 BUDGET_US = 2000;
constexpr __u32 PERIOD_US = 18000;
constexpr __u64 WINDOW_END_NS = 100 * NS_PER_MS;

// Bits 63 and 62 of a DSQ id mark the built-in queues of sched_ext
// (SCX_DSQ_FLAG_BUILTIN, SCX_DSQ_FLAG_LOCAL_ON in include/linux/sched/ext.h).
// scx_bpf_create_dsq() refuses an id with the built-in bit.
constexpr __u64 SCX_BUILTIN_BITS = (1ULL << 63) | (1ULL << 62);

constexpr __u32 THIS_CPU = 2;
constexpr __u32 OTHER_CPU = 3;
constexpr __u32 HOUSEKEEPING_CPU = 0;
constexpr __u64 ISOLATED_2_3 = (1ULL << THIS_CPU) | (1ULL << OTHER_CPU);

constexpr int ALLOWED = 1;
constexpr int NOT_ALLOWED = 0;
constexpr int MIGRATABLE = 0;
constexpr int MIGRATION_DISABLED = 1;
constexpr int MOVABLE = 1;
constexpr int NOT_MOVABLE = 0;
constexpr int HAS_SERVER = 1;
constexpr int NO_SERVER = 0;
constexpr int IS_CURRENT = 1;
constexpr int NOT_CURRENT = 0;

TaskMeta make_cbs_task(__u32 assigned_cpu)
{
    TaskMeta meta = {};
    meta.scheduling_type = SCHED_TYPE_CBS;
    meta.assigned_cpu = assigned_cpu;
    return meta;
}

// A server that used up its budget; its window ends at WINDOW_END_NS.
CbsState make_throttled_server()
{
    CbsState server = {};
    server.budget_us = BUDGET_US;
    server.period_us = PERIOD_US;
    server.remaining_us = 0;
    server.throttled = 1;
    server.replenish_at_ns = WINDOW_END_NS;
    return server;
}

int verdict_at(const TaskMeta* meta, const CbsState* server, __u64 now)
{
    return l2_scan_verdict(meta, server, THIS_CPU, ISOLATED_2_3, MOVABLE, now);
}

}  // namespace

// ---- Queue ids --------------------------------------------------------------

TEST(L2QueueIdTest, IdsFollowTheBasesOfLld)
{
    EXPECT_EQ(dsq_cbs(0), 0x100u);
    EXPECT_EQ(dsq_cbs(63), 0x13fu);
    EXPECT_EQ(dsq_throttled(0), 0x200u);
    EXPECT_EQ(dsq_throttled(63), 0x23fu);
}

TEST(L2QueueIdTest, ReadyAndThrottledIdsAreDistinctForEveryCpu)
{
    std::set<__u64> ids;

    for (__u32 cpu = 0; cpu < L2_MAX_CPUS; ++cpu) {
        ids.insert(dsq_cbs(cpu));
        ids.insert(dsq_throttled(cpu));
    }

    EXPECT_EQ(ids.size(), 2u * L2_MAX_CPUS);
}

TEST(L2QueueIdTest, IdsDoNotCollideWithBeOrTtHeldQueues)
{
    const __u64 tt_held_last = DSQ_TT_HELD_BASE + L2_MAX_CPUS - 1;

    for (__u32 cpu = 0; cpu < L2_MAX_CPUS; ++cpu) {
        for (const __u64 id : {dsq_cbs(cpu), dsq_throttled(cpu)}) {
            EXPECT_NE(id, static_cast<__u64>(DSQ_BE)) << "cpu " << cpu;
            EXPECT_FALSE(id >= DSQ_TT_HELD_BASE && id <= tt_held_last)
                << "cpu " << cpu << " id " << id;
        }
    }
}

TEST(L2QueueIdTest, IdsAreUserQueueIds)
{
    for (__u32 cpu = 0; cpu < L2_MAX_CPUS; ++cpu) {
        EXPECT_EQ(dsq_cbs(cpu) & SCX_BUILTIN_BITS, 0u);
        EXPECT_EQ(dsq_throttled(cpu) & SCX_BUILTIN_BITS, 0u);
    }
}

// ---- Isolated CPUs ----------------------------------------------------------

TEST(L2CpuTest, CpuInsideTheMaskIsIsolated)
{
    EXPECT_EQ(l2_cpu_is_isolated(ISOLATED_2_3, THIS_CPU), 1);
    EXPECT_EQ(l2_cpu_is_isolated(1ULL << 63, 63), 1);
}

TEST(L2CpuTest, CpuOutsideTheMaskIsNotIsolated)
{
    EXPECT_EQ(l2_cpu_is_isolated(ISOLATED_2_3, HOUSEKEEPING_CPU), 0);
}

TEST(L2CpuTest, CpuOutsideTheMaskRangeIsNotIsolated)
{
    EXPECT_EQ(l2_cpu_is_isolated(~0ULL, 64), 0);
    EXPECT_EQ(l2_cpu_is_isolated(~0ULL, 0xffffffffu), 0);
}

// ---- Can the task be taken by its assigned CPU ------------------------------

// A CPU takes a task of its own run queue from a user queue without a check;
// a task of another CPU only if it may run here and may migrate.

TEST(L2MoveTest, TaskOnTheAssignedCpuCanAlwaysBeTaken)
{
    EXPECT_EQ(l2_task_can_move(THIS_CPU, THIS_CPU, NOT_ALLOWED,
                               MIGRATION_DISABLED),
              1);
}

TEST(L2MoveTest, TaskOfAnotherCpuThatMayRunHereCanBeTaken)
{
    EXPECT_EQ(l2_task_can_move(OTHER_CPU, THIS_CPU, ALLOWED, MIGRATABLE), 1);
}

TEST(L2MoveTest, TaskOfAnotherCpuOutsideItsAffinityCannotBeTaken)
{
    EXPECT_EQ(l2_task_can_move(OTHER_CPU, THIS_CPU, NOT_ALLOWED, MIGRATABLE),
              0);
}

TEST(L2MoveTest, MigrationDisabledTaskOfAnotherCpuCannotBeTaken)
{
    EXPECT_EQ(l2_task_can_move(OTHER_CPU, THIS_CPU, ALLOWED,
                               MIGRATION_DISABLED),
              0);
}

// ---- Migration-disabled state as BPF sees it -------------------------------

// A task that does not run now: its counter is the task's own.
TEST(L2MigrationDisabledTest, QueuedTaskWithoutSectionIsMigratable)
{
    const int disabled = l2_migration_disabled(0, NOT_CURRENT);

    EXPECT_EQ(disabled, 0);
}

TEST(L2MigrationDisabledTest, QueuedTaskInsideSectionIsNotMigratable)
{
    const int disabled = l2_migration_disabled(1, NOT_CURRENT);

    EXPECT_EQ(disabled, 1);
}

// The task that runs this program: one level belongs to the BPF entry
// (6.12, and 6.18 with PREEMPT_RCU), and it ends before another CPU could
// take the task.
TEST(L2MigrationDisabledTest, CurrentTaskWithOnlyTheEntryLevelIsMigratable)
{
    const int disabled = l2_migration_disabled(1, IS_CURRENT);

    EXPECT_EQ(disabled, 0);
}

TEST(L2MigrationDisabledTest, CurrentTaskInsideOwnSectionIsNotMigratable)
{
    const int disabled = l2_migration_disabled(2, IS_CURRENT);

    EXPECT_EQ(disabled, 1);
}

// 6.18 without PREEMPT_RCU: the BPF entry adds no level.
TEST(L2MigrationDisabledTest, CurrentTaskWithoutAnyLevelIsMigratable)
{
    const int disabled = l2_migration_disabled(0, IS_CURRENT);

    EXPECT_EQ(disabled, 0);
}

// ---- Promotion scan verdict (one entry of this CPU's throttled queue) ------

TEST(ScanVerdictTest, TaskWithoutMetaIsOrphan)
{
    const CbsState server = make_throttled_server();

    EXPECT_EQ(verdict_at(nullptr, &server, WINDOW_END_NS), L2_SCAN_ORPHAN);
}

TEST(ScanVerdictTest, MetaOfTtTypeIsOrphan)
{
    TaskMeta meta = make_cbs_task(THIS_CPU);
    meta.scheduling_type = SCHED_TYPE_TT;
    const CbsState server = make_throttled_server();

    EXPECT_EQ(verdict_at(&meta, &server, WINDOW_END_NS), L2_SCAN_ORPHAN);
}

TEST(ScanVerdictTest, CbsTaskWithoutServerIsOrphan)
{
    const TaskMeta meta = make_cbs_task(THIS_CPU);

    EXPECT_EQ(verdict_at(&meta, nullptr, WINDOW_END_NS), L2_SCAN_ORPHAN);
}

TEST(ScanVerdictTest, AssignedCpuNotIsolatedIsOrphan)
{
    const TaskMeta meta = make_cbs_task(HOUSEKEEPING_CPU);
    const CbsState server = make_throttled_server();

    EXPECT_EQ(verdict_at(&meta, &server, WINDOW_END_NS), L2_SCAN_ORPHAN);
}

TEST(ScanVerdictTest, AssignedCpuOutsideTheMaskRangeIsOrphan)
{
    const TaskMeta meta = make_cbs_task(64);
    const CbsState server = make_throttled_server();

    EXPECT_EQ(verdict_at(&meta, &server, WINDOW_END_NS), L2_SCAN_ORPHAN);
}

// The assigned CPU could never take the task: a move there would leave it in
// that CPU's queue until the watchdog ends the scheduler.
TEST(ScanVerdictTest, TaskOfThisCpuThatThisCpuCannotTakeIsOrphan)
{
    const TaskMeta meta = make_cbs_task(THIS_CPU);
    const CbsState server = make_throttled_server();

    const int verdict = l2_scan_verdict(&meta, &server, THIS_CPU,
                                        ISOLATED_2_3, NOT_MOVABLE,
                                        WINDOW_END_NS);

    EXPECT_EQ(verdict, L2_SCAN_ORPHAN);
}

TEST(ScanVerdictTest, TaskOfOtherCpuThatItsCpuCannotTakeIsOrphan)
{
    const TaskMeta meta = make_cbs_task(OTHER_CPU);
    const CbsState server = make_throttled_server();

    const int verdict = l2_scan_verdict(&meta, &server, THIS_CPU,
                                        ISOLATED_2_3, NOT_MOVABLE,
                                        WINDOW_END_NS);

    EXPECT_EQ(verdict, L2_SCAN_ORPHAN);
}

TEST(ScanVerdictTest, ServerOfOtherIsolatedCpuInsideItsWindowIsWrongCpu)
{
    const TaskMeta meta = make_cbs_task(OTHER_CPU);
    const CbsState server = make_throttled_server();

    const int verdict = verdict_at(&meta, &server, WINDOW_END_NS - 1);

    EXPECT_EQ(verdict, L2_SCAN_WRONG_CPU);
}

// Only the assigned CPU promotes, also when the window is over.
TEST(ScanVerdictTest, DueServerOfOtherIsolatedCpuIsWrongCpu)
{
    const TaskMeta meta = make_cbs_task(OTHER_CPU);
    const CbsState server = make_throttled_server();

    const int verdict = verdict_at(&meta, &server, WINDOW_END_NS);

    EXPECT_EQ(verdict, L2_SCAN_WRONG_CPU);
}

TEST(ScanVerdictTest, DueServerOfThisCpuIsPromoted)
{
    const TaskMeta meta = make_cbs_task(THIS_CPU);
    const CbsState server = make_throttled_server();

    EXPECT_EQ(verdict_at(&meta, &server, WINDOW_END_NS), L2_SCAN_PROMOTE);
    EXPECT_EQ(verdict_at(&meta, &server, WINDOW_END_NS + 1), L2_SCAN_PROMOTE);
}

TEST(ScanVerdictTest, ServerWithBudgetLeftIsPromoted)
{
    const TaskMeta meta = make_cbs_task(THIS_CPU);
    CbsState server = make_throttled_server();
    server.remaining_us = 1;

    EXPECT_EQ(verdict_at(&meta, &server, WINDOW_END_NS - 1), L2_SCAN_PROMOTE);
}

TEST(ScanVerdictTest, ServerInsideItsWindowStays)
{
    const TaskMeta meta = make_cbs_task(THIS_CPU);
    const CbsState server = make_throttled_server();

    EXPECT_EQ(verdict_at(&meta, &server, WINDOW_END_NS - 1), L2_SCAN_STAY);
}

// The scan promotes exactly when the promotion itself succeeds.
TEST(ScanVerdictTest, PromoteVerdictAgreesWithTryPromote)
{
    const TaskMeta meta = make_cbs_task(THIS_CPU);
    const __u64 times[] = {WINDOW_END_NS - NS_PER_MS, WINDOW_END_NS - 1,
                           WINDOW_END_NS, WINDOW_END_NS + NS_PER_US};

    for (const __u64 now : times) {
        const CbsState server = make_throttled_server();
        CbsState promoted = server;

        const int verdict = verdict_at(&meta, &server, now);

        EXPECT_EQ(verdict == L2_SCAN_PROMOTE, cbs_try_promote(&promoted, now) == 1)
            << "now - window_end = "
            << static_cast<long long>(now - WINDOW_END_NS);
    }
}

// ---- enqueue() route of a CBS task -------------------------------------------

TEST(EnqueueRouteTest, RegisteredTaskOfIsolatedCpuIsNotGlobal)
{
    EXPECT_EQ(l2_enqueue_is_global(HAS_SERVER, ISOLATED_2_3, THIS_CPU,
                                   MOVABLE),
              0);
}

TEST(EnqueueRouteTest, TaskWithoutServerGoesGlobal)
{
    EXPECT_EQ(l2_enqueue_is_global(NO_SERVER, ISOLATED_2_3, THIS_CPU, MOVABLE),
              1);
}

TEST(EnqueueRouteTest, TaskOfCpuThatIsNotIsolatedGoesGlobal)
{
    EXPECT_EQ(l2_enqueue_is_global(HAS_SERVER, ISOLATED_2_3, HOUSEKEEPING_CPU,
                                   MOVABLE),
              1);
}

TEST(EnqueueRouteTest, TaskTheAssignedCpuCannotTakeGoesGlobal)
{
    EXPECT_EQ(l2_enqueue_is_global(HAS_SERVER, ISOLATED_2_3, THIS_CPU,
                                   NOT_MOVABLE),
              1);
}

TEST(EnqueueRouteTest, ReadyTaskGoesToReadyQueueOfItsCpu)
{
    EXPECT_EQ(l2_enqueue_dsq(CBS_ENQ_READY, OTHER_CPU), dsq_cbs(OTHER_CPU));
}

TEST(EnqueueRouteTest, ThrottledTaskGoesToThrottledQueueOfItsCpu)
{
    EXPECT_EQ(l2_enqueue_dsq(CBS_ENQ_THROTTLE_ENTER, OTHER_CPU),
              dsq_throttled(OTHER_CPU));
    EXPECT_EQ(l2_enqueue_dsq(CBS_ENQ_THROTTLE_STAY, OTHER_CPU),
              dsq_throttled(OTHER_CPU));
}

TEST(EnqueueRouteTest, ReadyTaskForOtherCpuKicksIt)
{
    EXPECT_EQ(l2_enqueue_kicks_cpu(CBS_ENQ_READY, OTHER_CPU, THIS_CPU), 1);
}

TEST(EnqueueRouteTest, ReadyTaskForThisCpuKicksNothing)
{
    EXPECT_EQ(l2_enqueue_kicks_cpu(CBS_ENQ_READY, THIS_CPU, THIS_CPU), 0);
}

// A throttled task becomes runnable only through the promotion scan of its
// CPU, which a kick now would not make happen any sooner.
TEST(EnqueueRouteTest, TaskEnteringThrottleKicksNothing)
{
    const int kicks = l2_enqueue_kicks_cpu(CBS_ENQ_THROTTLE_ENTER, OTHER_CPU,
                                           THIS_CPU);

    EXPECT_EQ(kicks, 0);
}

TEST(EnqueueRouteTest, TaskStayingThrottledKicksNothing)
{
    const int kicks = l2_enqueue_kicks_cpu(CBS_ENQ_THROTTLE_STAY, OTHER_CPU,
                                           THIS_CPU);

    EXPECT_EQ(kicks, 0);
}
