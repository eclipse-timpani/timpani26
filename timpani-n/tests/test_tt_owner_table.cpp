// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Feature 013 P1: owner table and retire mark (LLD-013 §2.2, §6).

#include <gtest/gtest.h>

#include <atomic>
#include <cstdint>
#include <memory>
#include <thread>

#include "tt_owner_table.h"

namespace {

using timpani::node::TtOwnerImage;
using timpani::node::TtOwnerTable;
using timpani::node::TtOwnerView;
using timpani::node::TtSlotOwner;
using timpani::node::TtSlotState;

constexpr uint32_t kIdx = 3;
constexpr uint32_t kOtherIdx = 5;
constexpr uint64_t kWorkloadA = 0xA00000001ULL;
constexpr uint64_t kWorkloadB = 0xB00000001ULL;
constexpr uint64_t kTask1 = 0x100000011ULL;
constexpr uint64_t kTask2 = 0x200000022ULL;

TtSlotOwner Owned(uint64_t workload, uint64_t task,
                  TtSlotState state = TtSlotState::OWNED)
{
    TtSlotOwner owner;
    owner.state = state;
    owner.workload_hash = workload;
    owner.task_hash = task;
    return owner;
}

TtOwnerImage ImageWith(uint32_t idx, const TtSlotOwner& owner)
{
    TtOwnerImage image{};
    image[idx] = owner;
    return image;
}

TtOwnerView View(const TtOwnerTable& table, uint32_t idx)
{
    TtOwnerView view;
    EXPECT_TRUE(table.read(idx, &view));
    return view;
}

TEST(TtOwnerTableTest, NewTableIsFreeWithEpochZeroAndNotRetired)
{
    const TtOwnerTable table{};

    EXPECT_EQ(table.tt_gen(), 0u);
    for (uint32_t i = 0; i < TIMPANI_MAX_TASKS; ++i) {
        const TtOwnerView view = View(table, i);
        EXPECT_EQ(view.owner_epoch, 0u);
        EXPECT_EQ(view.state, TtSlotState::FREE);
        EXPECT_FALSE(table.is_retired(i, view.owner_epoch));
    }
}

TEST(TtOwnerTableTest, FirstOwnerGetsEpochOneAndSinceGen)
{
    TtOwnerTable table;

    table.publish(4, ImageWith(kIdx, Owned(kWorkloadA, kTask1)));

    const TtOwnerView view = View(table, kIdx);
    EXPECT_EQ(table.tt_gen(), 4u);
    EXPECT_EQ(view.owner_epoch, 1u);
    EXPECT_EQ(view.state, TtSlotState::OWNED);
    EXPECT_EQ(view.since_gen, 4u);
    EXPECT_EQ(view.workload_hash, kWorkloadA);
    EXPECT_EQ(view.task_hash, kTask1);
    EXPECT_FALSE(table.is_retired(kIdx, 1));
    EXPECT_EQ(View(table, kOtherIdx).owner_epoch, 0u);
}

TEST(TtOwnerTableTest, SameOwnerKeepsEpochAndSinceGenAcrossPublications)
{
    TtOwnerTable table;
    const TtOwnerImage image = ImageWith(kIdx, Owned(kWorkloadA, kTask1));
    table.publish(4, image);

    table.publish(6, image);
    table.publish(8, image);

    const TtOwnerView view = View(table, kIdx);
    EXPECT_EQ(table.tt_gen(), 8u);
    EXPECT_EQ(view.owner_epoch, 1u);
    EXPECT_EQ(view.since_gen, 4u);
}

TEST(TtOwnerTableTest, NewTaskHashRaisesTheEpoch)
{
    TtOwnerTable table;
    table.publish(4, ImageWith(kIdx, Owned(kWorkloadA, kTask1)));

    table.publish(6, ImageWith(kIdx, Owned(kWorkloadA, kTask2)));

    const TtOwnerView view = View(table, kIdx);
    EXPECT_EQ(view.owner_epoch, 2u);
    EXPECT_EQ(view.since_gen, 6u);
    EXPECT_EQ(view.task_hash, kTask2);
}

TEST(TtOwnerTableTest, NewWorkloadHashWithTheSameTaskRaisesTheEpoch)
{
    TtOwnerTable table;
    table.publish(4, ImageWith(kIdx, Owned(kWorkloadA, kTask1)));

    table.publish(6, ImageWith(kIdx, Owned(kWorkloadB, kTask1)));

    const TtOwnerView view = View(table, kIdx);
    EXPECT_EQ(view.owner_epoch, 2u);
    EXPECT_EQ(view.since_gen, 6u);
    EXPECT_EQ(view.workload_hash, kWorkloadB);
}

TEST(TtOwnerTableTest, FreedSlotRaisesTheEpochOnce)
{
    TtOwnerTable table;
    table.publish(4, ImageWith(kIdx, Owned(kWorkloadA, kTask1)));

    table.publish(6, TtOwnerImage{});
    table.publish(8, TtOwnerImage{});

    const TtOwnerView view = View(table, kIdx);
    EXPECT_EQ(table.tt_gen(), 8u);
    EXPECT_EQ(view.owner_epoch, 2u);
    EXPECT_EQ(view.state, TtSlotState::FREE);
    EXPECT_EQ(view.since_gen, 6u);
    EXPECT_EQ(view.workload_hash, 0u);
    EXPECT_EQ(view.task_hash, 0u);
}

TEST(TtOwnerTableTest, OwnerThatComesBackToAFreedSlotGetsANewEpoch)
{
    TtOwnerTable table;
    const TtOwnerImage image = ImageWith(kIdx, Owned(kWorkloadA, kTask1));
    table.publish(4, image);
    table.publish(6, TtOwnerImage{});

    table.publish(8, image);

    EXPECT_EQ(View(table, kIdx).owner_epoch, 3u);
    EXPECT_EQ(View(table, kIdx).since_gen, 8u);
}

TEST(TtOwnerTableTest, StateChangeOfTheSameOwnerKeepsTheEpoch)
{
    TtOwnerTable table;
    const TtSlotOwner failed =
        Owned(kWorkloadA, kTask1, TtSlotState::NOT_MONITORABLE);
    table.publish(4, ImageWith(kIdx, Owned(kWorkloadA, kTask1)));

    table.publish(6, ImageWith(kIdx, failed));
    const TtOwnerView not_monitorable = View(table, kIdx);
    table.publish(8, ImageWith(kIdx, Owned(kWorkloadA, kTask1)));
    const TtOwnerView owned_again = View(table, kIdx);

    EXPECT_EQ(not_monitorable.state, TtSlotState::NOT_MONITORABLE);
    EXPECT_EQ(not_monitorable.owner_epoch, 1u);
    EXPECT_EQ(not_monitorable.since_gen, 4u);
    EXPECT_EQ(owned_again.state, TtSlotState::OWNED);
    EXPECT_EQ(owned_again.owner_epoch, 1u);
    EXPECT_EQ(owned_again.since_gen, 4u);
}

TEST(TtOwnerTableTest, RetireMarksOnlyTheSlotsOfTheWorkload)
{
    // Arrange: slots 0 and 1 of A (one not monitorable), slot 2 of B
    TtOwnerTable table;
    TtOwnerImage image{};
    image[0] = Owned(kWorkloadA, kTask1);
    image[1] = Owned(kWorkloadA, kTask2, TtSlotState::NOT_MONITORABLE);
    image[2] = Owned(kWorkloadB, kTask1);
    table.publish(4, image);

    // Act and assert
    EXPECT_EQ(table.retire_workload(0x9999), 0u);
    EXPECT_FALSE(table.is_retired(0, 1));

    EXPECT_EQ(table.retire_workload(kWorkloadA), 2u);
    EXPECT_TRUE(table.is_retired(0, 1));
    EXPECT_TRUE(table.is_retired(1, 1));
    EXPECT_FALSE(table.is_retired(2, 1));

    // The mark changes neither the epoch nor the entry nor the generation.
    EXPECT_EQ(View(table, 0).owner_epoch, 1u);
    EXPECT_EQ(View(table, 0).state, TtSlotState::OWNED);
    EXPECT_EQ(table.tt_gen(), 4u);
}

TEST(TtOwnerTableTest, RetireOfHashZeroDoesNotMarkFreeSlots)
{
    TtOwnerTable table;
    table.publish(4, ImageWith(kIdx, Owned(kWorkloadA, kTask1)));
    table.publish(6, TtOwnerImage{});

    EXPECT_EQ(table.retire_workload(0), 0u);

    EXPECT_FALSE(table.is_retired(kIdx, View(table, kIdx).owner_epoch));
}

TEST(TtOwnerTableTest, RetiredSlotGetsANewEpochAlsoForTheSameOwner)
{
    TtOwnerTable table;
    const TtOwnerImage image = ImageWith(kIdx, Owned(kWorkloadA, kTask1));
    table.publish(4, image);
    ASSERT_EQ(table.retire_workload(kWorkloadA), 1u);

    table.publish(6, image);

    const TtOwnerView view = View(table, kIdx);
    EXPECT_EQ(view.owner_epoch, 2u);
    EXPECT_EQ(view.since_gen, 6u);
    EXPECT_FALSE(table.is_retired(kIdx, view.owner_epoch));

    // The mark is used up: the next publication keeps the epoch.
    table.publish(8, image);
    EXPECT_EQ(View(table, kIdx).owner_epoch, 2u);
}

TEST(TtOwnerTableTest, MarkOfTheOldEpochDoesNotRetireTheNewOwner)
{
    TtOwnerTable table;
    table.publish(4, ImageWith(kIdx, Owned(kWorkloadA, kTask1)));
    ASSERT_EQ(table.retire_workload(kWorkloadA), 1u);

    table.publish(6, ImageWith(kIdx, Owned(kWorkloadB, kTask2)));

    EXPECT_TRUE(table.is_retired(kIdx, 1));
    EXPECT_FALSE(table.is_retired(kIdx, 2));
    EXPECT_EQ(View(table, kIdx).owner_epoch, 2u);
}

TEST(TtOwnerTableTest, ReadFailsWhileTheEntryIsWritten)
{
    TtOwnerTable table;
    table.publish(4, ImageWith(kIdx, Owned(kWorkloadA, kTask1)));
    TtOwnerView view;
    view.owner_epoch = 77;

    table.begin_slot_write(kIdx);
    EXPECT_FALSE(table.read(kIdx, &view));
    EXPECT_EQ(view.owner_epoch, 77u);
    EXPECT_TRUE(table.read(kOtherIdx, &view));

    table.end_slot_write(kIdx);
    ASSERT_TRUE(table.read(kIdx, &view));
    EXPECT_EQ(view.owner_epoch, 1u);
}

// Publication number n gives epoch n and fields that depend on n only.
uint32_t GenOf(uint32_t n) { return n * 2u; }
uint64_t WorkloadOf(uint32_t n) { return n * 0x100000003ULL; }
uint64_t TaskOf(uint32_t n) { return n * 0x500000007ULL; }
TtSlotState StateOf(uint32_t n)
{
    if (n == 0) return TtSlotState::FREE;  // read before the first publication
    return n % 2u == 0 ? TtSlotState::OWNED : TtSlotState::NOT_MONITORABLE;
}

TEST(TtOwnerTableRaceTest, ReaderNeverSeesAMixedEntry)
{
    // The reader stops after it has read the last owner, so it always has at
    // least one good read and the test does not depend on timing.
    constexpr uint32_t kPublications = 50000;
    constexpr uint32_t kYieldEvery = 64;
    auto table = std::make_unique<TtOwnerTable>();
    std::atomic<bool> go{false};
    uint32_t mixed = 0;
    uint32_t older_than_tt_gen = 0;

    std::thread writer([&] {
        while (!go.load()) std::this_thread::yield();
        for (uint32_t n = 1; n <= kPublications; ++n) {
            table->publish(
                GenOf(n), ImageWith(kIdx, Owned(WorkloadOf(n), TaskOf(n),
                                                StateOf(n))));
            if (n % kYieldEvery == 0) std::this_thread::yield();
        }
    });
    std::thread reader([&] {
        go.store(true);
        for (uint32_t epoch = 0; epoch != kPublications;) {
            const uint32_t gen = table->tt_gen();
            TtOwnerView view;
            if (!table->read(kIdx, &view)) continue;
            epoch = view.owner_epoch;
            if (view.state != StateOf(epoch) ||
                view.since_gen != GenOf(epoch) ||
                view.workload_hash != WorkloadOf(epoch) ||
                view.task_hash != TaskOf(epoch)) {
                ++mixed;
            }
            // tt_gen is stored after the entries that it describes.
            if (static_cast<int32_t>(view.since_gen - gen) < 0) {
                ++older_than_tt_gen;
            }
        }
    });
    writer.join();
    reader.join();

    EXPECT_EQ(mixed, 0u);
    EXPECT_EQ(older_than_tt_gen, 0u);
}

}  // namespace
