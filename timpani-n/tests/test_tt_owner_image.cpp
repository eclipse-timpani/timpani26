// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Feature 013 P1: owner image of one TT publication and the preconditions of
// the deadline monitor (LLD-013 §4.3 and §6).

#include <gtest/gtest.h>

#include <algorithm>
#include <cstdint>
#include <string>
#include <vector>

#include "tt_owner_image.h"

namespace {

using timpani::node::tt_build_owner_image;
using timpani::node::tt_not_monitorable_text;
using timpani::node::tt_task_monitorable;
using timpani::node::TtOwnerImage;
using timpani::node::TtSlotState;
using timpani::node::TtTableSlot;

constexpr uint64_t kMs = 1000000ULL;
constexpr uint64_t kH = 20 * kMs;
// REL_LOG_DEPTH 16 minus PRECONDITION_MARGIN 4 (both candidates).
constexpr uint64_t kMaxSpacings = 12;
constexpr uint64_t kWorkloadA = 0xA1ULL;
constexpr uint64_t kWorkloadB = 0xB2ULL;
constexpr uint64_t kTask1 = 0x1111ULL;
constexpr uint64_t kTask2 = 0x2222ULL;
constexpr uint64_t kTask3 = 0x3333ULL;

TtTableSlot Slot(uint32_t idx, uint64_t offset_ns, uint64_t deadline_ns,
                 uint64_t workload, uint64_t task)
{
    TtTableSlot slot;
    slot.shm_idx = idx;
    slot.offset_ns = offset_ns;
    slot.deadline_ns = deadline_ns;
    slot.workload_hash = workload;
    slot.task_hash = task;
    return slot;
}

size_t CountOf(const std::string& text, const std::string& part)
{
    size_t count = 0;
    for (size_t at = text.find(part); at != std::string::npos;
         at = text.find(part, at + part.size())) {
        ++count;
    }
    return count;
}

// ---------------------------------------------------------------------------
// Preconditions of one task
// ---------------------------------------------------------------------------

TEST(TtTaskMonitorable, OneSlotHasTheHyperperiodAsSpacing)
{
    EXPECT_TRUE(tt_task_monitorable({{5 * kMs, kMaxSpacings * kH}}, kH));
    EXPECT_FALSE(tt_task_monitorable({{5 * kMs, kMaxSpacings * kH + 1}}, kH));
}

TEST(TtTaskMonitorable, DeadlineUpToTwelveSpacingsIsMonitorable)
{
    // Arrange: spacings 4 ms and 16 ms, so the smallest one decides.
    const uint64_t limit = kMaxSpacings * 4 * kMs;

    // Act / Assert
    EXPECT_TRUE(tt_task_monitorable({{0, limit}, {4 * kMs, limit}}, kH));
    EXPECT_FALSE(
        tt_task_monitorable({{0, limit + 1}, {4 * kMs, limit + 1}}, kH));
}

TEST(TtTaskMonitorable, SpacingAcrossTheBoundaryCounts)
{
    // Arrange: 16 ms inside the hyperperiod, 4 ms across its boundary.
    const uint64_t limit = kMaxSpacings * 4 * kMs;

    // Act / Assert
    EXPECT_TRUE(tt_task_monitorable({{0, limit}, {16 * kMs, limit}}, kH));
    EXPECT_FALSE(
        tt_task_monitorable({{0, limit + 1}, {16 * kMs, limit + 1}}, kH));
}

TEST(TtTaskMonitorable, LargestDeadlineOfTheTaskCounts)
{
    const uint64_t limit = kMaxSpacings * 4 * kMs;

    EXPECT_FALSE(tt_task_monitorable({{0, limit}, {4 * kMs, limit + 1}}, kH));
}

TEST(TtTaskMonitorable, DivisionRoundsUp)
{
    // 11.5 spacings count as 12 (allowed), 12.5 spacings as 13.
    EXPECT_TRUE(tt_task_monitorable({{0, 11 * kH + kH / 2}}, kH));
    EXPECT_FALSE(tt_task_monitorable({{0, 12 * kH + kH / 2}}, kH));
}

TEST(TtTaskMonitorable, DecreasingDeadlineInsideTheHyperperiodFails)
{
    // t_dl: 12 ms, then 11 ms.
    EXPECT_FALSE(
        tt_task_monitorable({{0, 12 * kMs}, {10 * kMs, 1 * kMs}}, kH));
}

TEST(TtTaskMonitorable, DecreasingDeadlineAcrossTheBoundaryFails)
{
    // t_dl: 1 ms, then 22 ms, then 20 + 1 = 21 ms.
    EXPECT_FALSE(
        tt_task_monitorable({{0, 1 * kMs}, {10 * kMs, 12 * kMs}}, kH));
}

TEST(TtTaskMonitorable, EqualDeadlinesPass)
{
    // t_dl: 11 ms and 11 ms; and 1 ms, 21 ms, 20 + 1 = 21 ms.
    EXPECT_TRUE(tt_task_monitorable({{0, 11 * kMs}, {10 * kMs, 1 * kMs}}, kH));
    EXPECT_TRUE(tt_task_monitorable({{0, 1 * kMs}, {10 * kMs, 11 * kMs}}, kH));
}

TEST(TtTaskMonitorable, TwoSlotsAtOneOffsetFailWithoutADivisionByZero)
{
    EXPECT_FALSE(tt_task_monitorable({{3 * kMs, kMs}, {3 * kMs, kMs}}, kH));
    // The same case across the boundary: offsets 0 and H.
    EXPECT_FALSE(tt_task_monitorable({{0, kMs}, {kH, kMs}}, kH));
}

TEST(TtTaskMonitorable, SlotBeyondTheNextHyperperiodFails)
{
    EXPECT_FALSE(tt_task_monitorable({{0, kH}, {kH + kMs, 0}}, kH));
}

TEST(TtTaskMonitorable, HyperperiodZeroFails)
{
    EXPECT_FALSE(tt_task_monitorable({{0, kMs}}, 0));
}

TEST(TtTaskMonitorable, EmptySlotListFails)
{
    EXPECT_FALSE(tt_task_monitorable({}, kH));
}

// ---------------------------------------------------------------------------
// Image of one publication
// ---------------------------------------------------------------------------

TEST(TtOwnerImageBuild, ImageGivesOwnerPerIndexAndFreeElsewhere)
{
    // Arrange: index 7 has two slots at one offset and is not monitorable.
    const std::vector<TtTableSlot> slots = {
        Slot(2, 0, kMs, kWorkloadA, kTask1),
        Slot(7, 1 * kMs, kMs, kWorkloadB, kTask2),
        Slot(7, 1 * kMs, kMs, kWorkloadB, kTask2),
        Slot(2, 10 * kMs, kMs, kWorkloadA, kTask1)};

    // Act
    const TtOwnerImage image = tt_build_owner_image(slots, kH);

    // Assert
    EXPECT_EQ(image[2].state, TtSlotState::OWNED);
    EXPECT_EQ(image[2].workload_hash, kWorkloadA);
    EXPECT_EQ(image[2].task_hash, kTask1);
    EXPECT_EQ(image[7].state, TtSlotState::NOT_MONITORABLE);
    EXPECT_EQ(image[7].workload_hash, kWorkloadB);
    EXPECT_EQ(image[7].task_hash, kTask2);
    for (uint32_t i = 0; i < image.size(); ++i) {
        if (i == 2 || i == 7) continue;
        EXPECT_EQ(image[i].state, TtSlotState::FREE) << i;
        EXPECT_EQ(image[i].workload_hash, 0u) << i;
        EXPECT_EQ(image[i].task_hash, 0u) << i;
    }
}

TEST(TtOwnerImageBuild, FirstSlotDecidesAnAmbiguousOwner)
{
    const TtOwnerImage image =
        tt_build_owner_image({Slot(0, 0, kMs, kWorkloadB, kTask1),
                              Slot(0, 10 * kMs, kMs, kWorkloadA, kTask1)},
                             kH);

    EXPECT_EQ(image[0].workload_hash, kWorkloadB);
    EXPECT_EQ(image[0].state, TtSlotState::OWNED);
}

TEST(TtOwnerImageBuild, IndexOutsideTheTableIsIgnored)
{
    const TtOwnerImage image = tt_build_owner_image(
        {Slot(TIMPANI_MAX_TASKS, 0, kMs, kWorkloadA, kTask1)}, kH);

    for (const auto& owner : image) {
        EXPECT_EQ(owner.state, TtSlotState::FREE);
    }
}

TEST(TtOwnerImageText, TextNamesEveryFailedTaskOnceOnOneLine)
{
    // Arrange: tasks 1 and 3 fail, task 2 passes.
    const TtOwnerImage image =
        tt_build_owner_image({Slot(0, 0, kMs, kWorkloadA, kTask1),
                              Slot(0, 0, kMs, kWorkloadA, kTask1),
                              Slot(1, 1 * kMs, kMs, kWorkloadA, kTask2),
                              Slot(2, 2 * kMs, kMs, kWorkloadB, kTask3),
                              Slot(2, 2 * kMs, kMs, kWorkloadB, kTask3)},
                             kH);

    // Act
    const std::string text = tt_not_monitorable_text(image);

    // Assert
    EXPECT_EQ(CountOf(text, "not monitorable"), 1u) << text;
    EXPECT_EQ(CountOf(text, "task=0x1111"), 1u) << text;
    EXPECT_EQ(CountOf(text, "task=0x3333"), 1u) << text;
    EXPECT_EQ(CountOf(text, "0x2222"), 0u) << text;
    EXPECT_EQ(std::count(text.begin(), text.end(), '\n'), 0) << text;
}

TEST(TtOwnerImageText, TextIsEmptyWhenAllPass)
{
    const TtOwnerImage image =
        tt_build_owner_image({Slot(0, 0, kMs, kWorkloadA, kTask1)}, kH);

    EXPECT_EQ(tt_not_monitorable_text(image), "");
    EXPECT_EQ(tt_not_monitorable_text(TtOwnerImage{}), "");
}

}  // namespace
