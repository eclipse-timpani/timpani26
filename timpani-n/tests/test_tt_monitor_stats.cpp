// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Feature 013 P1: published counters of the TT deadline source
// (LLD-013 §2.4).

#include <gtest/gtest.h>

#include <atomic>
#include <cstdint>
#include <memory>
#include <thread>

#include "tt_monitor_stats.h"

namespace {

using timpani::node::TtCounters;
using timpani::node::TtMonitorStats;
using timpani::node::TtTaskStats;
using timpani::node::TtTaskView;

TtCounters CountersFrom(uint32_t first)
{
    TtCounters c;
    c.released = first;
    c.on_time = first + 1u;
    c.late = first + 2u;
    c.expired = first + 3u;
    c.unjudged = first + 4u;
    c.closed_by_update = first + 5u;
    c.unbound = first + 6u;
    return c;
}

// Every field depends on @n; @retired alternates.
TtTaskView ViewOf(uint32_t n)
{
    TtTaskView view;
    view.owner_epoch = n;
    view.retired = (n % 2u) != 0;
    view.counters = CountersFrom(n + 10u);
    view.prev_epoch = n + 30u;
    view.prev = CountersFrom(n + 40u);
    return view;
}

TEST(TtMonitorStatsTest, NewStatsReadAsZero)
{
    const TtMonitorStats stats{};

    for (uint32_t i = 0; i < TIMPANI_MAX_TASKS; ++i) {
        TtTaskView view = ViewOf(1);
        ASSERT_TRUE(stats.task(i).read(&view));
        EXPECT_TRUE(view == TtTaskView{});
    }
}

TEST(TtMonitorStatsTest, PublishedViewReadsBackCompletely)
{
    TtMonitorStats stats;
    TtTaskView out;

    stats.task(3).publish(ViewOf(1));

    ASSERT_TRUE(stats.task(3).try_read(&out));
    EXPECT_EQ(out.owner_epoch, 1u);
    EXPECT_TRUE(out.retired);
    EXPECT_EQ(out.counters.released, 11u);
    EXPECT_EQ(out.counters.on_time, 12u);
    EXPECT_EQ(out.counters.late, 13u);
    EXPECT_EQ(out.counters.expired, 14u);
    EXPECT_EQ(out.counters.unjudged, 15u);
    EXPECT_EQ(out.counters.closed_by_update, 16u);
    EXPECT_EQ(out.counters.unbound, 17u);
    EXPECT_EQ(out.prev_epoch, 31u);
    EXPECT_EQ(out.prev.released, 41u);
    EXPECT_EQ(out.prev.on_time, 42u);
    EXPECT_EQ(out.prev.late, 43u);
    EXPECT_EQ(out.prev.expired, 44u);
    EXPECT_EQ(out.prev.unjudged, 45u);
    EXPECT_EQ(out.prev.closed_by_update, 46u);
    EXPECT_EQ(out.prev.unbound, 47u);
    ASSERT_TRUE(stats.task(2).read(&out));
    EXPECT_TRUE(out == TtTaskView{});
}

TEST(TtMonitorStatsTest, ReadFailsWhileAWriteIsOpenAndIsBounded)
{
    TtTaskStats stats;
    stats.publish(ViewOf(2));
    TtTaskView out = ViewOf(9);

    // read() has to return although the write never ends during the call.
    stats.begin_write();
    EXPECT_FALSE(stats.try_read(&out));
    EXPECT_FALSE(stats.read(&out));
    EXPECT_TRUE(out == ViewOf(9));

    stats.end_write();
    ASSERT_TRUE(stats.read(&out));
    EXPECT_TRUE(out == ViewOf(2));
}

TEST(TtMonitorStatsTest, MissedIsLatePlusExpired)
{
    TtCounters c;
    c.released = 100;
    c.on_time = 50;
    c.late = 3;
    c.expired = 4;
    c.unjudged = 20;
    c.closed_by_update = 13;
    c.unbound = 10;

    EXPECT_EQ(c.missed(), 7u);
}

TEST(TtMonitorStatsTest, EqualityLooksAtEveryField)
{
    uint32_t TtCounters::*const kFields[] = {
        &TtCounters::released, &TtCounters::on_time,
        &TtCounters::late,     &TtCounters::expired,
        &TtCounters::unjudged, &TtCounters::closed_by_update,
        &TtCounters::unbound};
    const TtTaskView base = ViewOf(2);
    for (const auto field : kFields) {
        TtTaskView current = base;
        TtTaskView previous = base;
        current.counters.*field += 1u;
        previous.prev.*field += 1u;
        EXPECT_FALSE(current == base);
        EXPECT_FALSE(previous == base);
    }
    TtTaskView epoch = base;
    TtTaskView retired = base;
    TtTaskView prev_epoch = base;
    epoch.owner_epoch += 1u;
    retired.retired = !retired.retired;
    prev_epoch.prev_epoch += 1u;

    EXPECT_TRUE(base == ViewOf(2));
    EXPECT_FALSE(epoch == base);
    EXPECT_FALSE(retired == base);
    EXPECT_FALSE(prev_epoch == base);
}

TEST(TtMonitorStatsRaceTest, ReaderNeverSeesAMixedView)
{
    // The reader stops after it has read the last view, so it always has at
    // least one good read and the test does not depend on timing.
    constexpr uint32_t kRounds = 200000;
    constexpr uint32_t kYieldEvery = 64;
    auto stats = std::make_unique<TtTaskStats>();
    std::atomic<bool> go{false};
    uint32_t mixed = 0;
    stats->publish(ViewOf(0));

    std::thread writer([&] {
        while (!go.load()) std::this_thread::yield();
        for (uint32_t n = 1; n <= kRounds; ++n) {
            stats->publish(ViewOf(n));
            if (n % kYieldEvery == 0) std::this_thread::yield();
        }
    });
    std::thread reader([&] {
        go.store(true);
        for (uint32_t n = 0; n != kRounds;) {
            TtTaskView view;
            if (!stats->read(&view)) continue;
            n = view.owner_epoch;
            if (!(view == ViewOf(n))) ++mixed;
        }
    });
    writer.join();
    reader.join();

    EXPECT_EQ(mixed, 0u);
}

}  // namespace
