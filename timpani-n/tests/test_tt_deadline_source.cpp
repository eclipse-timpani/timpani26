// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Feature 013 P1: scan of the TT deadline source (LLD-013 §4.2, §11). The
// time is an input of every scan, so no test here waits or sleeps.

#include <gtest/gtest.h>

#include <cstdint>
#include <memory>

#include "tt_monitor_test_util.h"

namespace {

using timpani::node::BUSY_SCAN_LIMIT;
using timpani::node::REL_LOG_DEPTH;
using timpani::node::ScanTime;
using timpani::node::tt_scan_task;
using timpani::node::TtCounters;
using timpani::node::TtDeadlineSource;
using timpani::node::TtOwnerImage;
using timpani::node::TtScanInputs;
using timpani::node::TtScanState;
using timpani::node::TtSlotState;
using timpani::node::TtTaskView;
using namespace tt_test;

constexpr uint32_t kIdx = 3;
constexpr uint32_t kGen = 2;       // first TT publication generation
constexpr uint32_t kNextGen = 4;   // stable generations are even
constexpr uint64_t kT = 10000000;  // 10 ms release period
constexpr uint64_t kBase = ttjob_test::kT0;

// Release k (from 1) at kBase + (k - 1) * kT with D = T.
constexpr uint64_t DeadlineOf(uint32_t k) { return kBase + k * kT; }

uint32_t SumOfVerdicts(const TtCounters& c)
{
    return c.on_time + c.late + c.expired + c.unjudged + c.closed_by_update +
           c.unbound;
}

class TtScanTest : public ::testing::Test
{
  protected:
    void Scan(uint64_t now_tai_ns)
    {
        tt_scan_task(f.Inputs(), kIdx, now_tai_ns, st);
        ExpectCountersAddUp();
    }

    // released = the six other counters + the entries that are still open.
    void ExpectCountersAddUp()
    {
        const uint32_t open =
            f.log->ring(kIdx).head_seq() + 1u - st.cursor_seq;
        // Releases logged after the last look at the slot are not counted.
        const uint32_t unseen = f.log->ring(kIdx).head_seq() - st.head_seen;
        EXPECT_EQ(C().released, SumOfVerdicts(C()) + open - unseen);
    }

    void PublishOwner(uint32_t gen, TtSlotState state = TtSlotState::OWNED)
    {
        f.Publish(gen, ImageWith(kIdx, Owned(kWorkloadA, kTask1, state)));
    }
    void PublishOtherOwner(uint32_t gen)
    {
        f.Publish(gen, ImageWith(kIdx, Owned(kWorkloadB, kTask2)));
    }

    // Owned from kGen and seen by one scan. A release that is logged before
    // the first scan of a new owner is closed for the owner that left.
    void StartOwned(TtSlotState state = TtSlotState::OWNED)
    {
        PublishOwner(kGen, state);
        Scan(kBase);
    }
    // The usual start: the client is bound before release 1 as well.
    void StartBound()
    {
        StartOwned();
        ASSERT_EQ(client.Bind(kGen, 0), 1);
        Scan(kBase);
        ASSERT_TRUE(st.bound);
    }

    void Release(uint32_t gen, uint32_t counter, uint64_t t_dl_ns)
    {
        f.Release(kIdx, gen, counter, t_dl_ns);
    }
    // Releases first..last of kGen with DeadlineOf().
    void ReleaseRange(uint32_t first, uint32_t last)
    {
        for (uint32_t k = first; k <= last; ++k)
            Release(kGen, k, DeadlineOf(k));
    }

    const TtCounters& C() const { return st.view.counters; }

    Fixture f;
    TtScanState st;
    Client client{f, kIdx};
};

// ---- verdict rule ----

TEST_F(TtScanTest, JobWithNoEndExpiresOnceAfterItsDeadline)
{
    // Arrange
    StartBound();
    ReleaseRange(1, 1);

    // Act + Assert: exactly at the deadline the Job is still open
    Scan(DeadlineOf(1));
    EXPECT_EQ(C().released, 1u);
    EXPECT_EQ(SumOfVerdicts(C()), 0u);

    // Act + Assert: one nanosecond later it is a miss
    Scan(DeadlineOf(1) + 1);
    EXPECT_EQ(C().expired, 1u);

    // Act + Assert: later scans add nothing
    Scan(DeadlineOf(1) + 2);
    Scan(DeadlineOf(9));
    EXPECT_EQ(C().expired, 1u);
    EXPECT_EQ(SumOfVerdicts(C()), 1u);
}

TEST_F(TtScanTest, EndAtTheDeadlineIsOnTime)
{
    StartBound();
    ReleaseRange(1, 1);
    ASSERT_EQ(client.End(kGen, 1, DeadlineOf(1)), 1);

    Scan(DeadlineOf(1));

    EXPECT_EQ(C().on_time, 1u);
    EXPECT_EQ(C().missed(), 0u);
}

TEST_F(TtScanTest, EndAfterTheDeadlineIsLate)
{
    StartBound();
    ReleaseRange(1, 1);
    ASSERT_EQ(client.End(kGen, 1, DeadlineOf(1) + 1), 1);

    Scan(DeadlineOf(1) + 1);

    EXPECT_EQ(C().late, 1u);
    EXPECT_EQ(SumOfVerdicts(C()), 1u);
}

TEST_F(TtScanTest, OnTimeEndSeenAfterTheDeadlineIsOnTime)
{
    StartBound();
    ReleaseRange(1, 1);
    ASSERT_EQ(client.End(kGen, 1, DeadlineOf(1) - 1), 1);

    Scan(DeadlineOf(5));

    EXPECT_EQ(C().on_time, 1u);
    EXPECT_EQ(C().missed(), 0u);
}

enum class ScanPoint { BEFORE_BUSY, AFTER_BUSY, AFTER_CLOCK, AFTER_DONE };

struct OrderCase {
    const char* name;
    ScanPoint point;
    int64_t scan_after_dl_ns;  // time of the scan, relative to t_dl
    int64_t end_after_dl_ns;   // t_end, relative to t_dl
    uint32_t verdicts_in_scan;
    TtCounters final;
};

TtCounters OneJob(uint32_t on_time, uint32_t late, uint32_t expired)
{
    TtCounters c;
    c.released = 1;
    c.on_time = on_time;
    c.late = late;
    c.expired = expired;
    return c;
}

// The clock read follows the BUSY store, so a scan before BUSY at time s
// implies t_end >= s; the impossible combinations are not listed.
const OrderCase kOrders[] = {
    {"no BUSY, before t_dl, on-time end", ScanPoint::BEFORE_BUSY, 0, 0, 0,
     OneJob(1, 0, 0)},
    {"no BUSY, before t_dl, late end", ScanPoint::BEFORE_BUSY, 0, 1, 0,
     OneJob(0, 1, 0)},
    {"no BUSY, after t_dl", ScanPoint::BEFORE_BUSY, 1, 1, 1, OneJob(0, 0, 1)},
    {"BUSY, before t_dl, on-time end", ScanPoint::AFTER_BUSY, -1, 0, 0,
     OneJob(1, 0, 0)},
    {"BUSY, before t_dl, late end", ScanPoint::AFTER_BUSY, 0, 5, 0,
     OneJob(0, 1, 0)},
    {"BUSY, after t_dl", ScanPoint::AFTER_BUSY, 1, 1, 0, OneJob(0, 1, 0)},
    {"clock read, before t_dl, on time", ScanPoint::AFTER_CLOCK, 0, 0, 0,
     OneJob(1, 0, 0)},
    {"clock read on time, scan after t_dl", ScanPoint::AFTER_CLOCK, 1, 0, 0,
     OneJob(1, 0, 0)},
    {"clock read late, scan after t_dl", ScanPoint::AFTER_CLOCK, 2, 1, 0,
     OneJob(0, 1, 0)},
    {"DONE on time, scan before t_dl", ScanPoint::AFTER_DONE, 0, 0, 1,
     OneJob(1, 0, 0)},
    {"DONE on time, scan after t_dl", ScanPoint::AFTER_DONE, 1, 0, 1,
     OneJob(1, 0, 0)},
    {"DONE late", ScanPoint::AFTER_DONE, 1, 1, 1, OneJob(0, 1, 0)},
};

TEST_F(TtScanTest, EveryOrderOfEndWriteAndScanAroundTheDeadline)
{
    for (const OrderCase& order : kOrders) {
        SCOPED_TRACE(order.name);
        // Arrange: an own monitor state and object for each order
        Fixture own;
        Client worker(own, kIdx);
        TtScanState state;
        const uint64_t t_dl = DeadlineOf(1);
        own.Publish(kGen, ImageWith(kIdx, Owned(kWorkloadA, kTask1)));
        ASSERT_EQ(worker.Bind(kGen, 0), 1);
        tt_scan_task(own.Inputs(), kIdx, kBase, state);
        own.Release(kIdx, kGen, 1, t_dl);
        const auto scan_at = [&](ScanPoint point) {
            if (point != order.point) return;
            tt_scan_task(own.Inputs(), kIdx, t_dl + order.scan_after_dl_ns,
                         state);
            EXPECT_EQ(SumOfVerdicts(state.view.counters),
                      order.verdicts_in_scan);
        };

        // Act: the steps of the end write with one scan at the given point.
        // The clock read is a value here; it changes no shared memory.
        scan_at(ScanPoint::BEFORE_BUSY);
        worker.BeginEnd(1);
        scan_at(ScanPoint::AFTER_BUSY);
        const uint64_t t_end = t_dl + order.end_after_dl_ns;
        scan_at(ScanPoint::AFTER_CLOCK);
        worker.FinishEnd(kGen, 1, t_end);
        scan_at(ScanPoint::AFTER_DONE);
        tt_scan_task(own.Inputs(), kIdx, t_dl + kT, state);

        // Assert: exactly one verdict
        EXPECT_TRUE(state.view.counters == order.final);
    }
}

TEST_F(TtScanTest, EndAfterTheExpiryVerdictIsNotCountedAgain)
{
    // Arrange: expired
    StartBound();
    ReleaseRange(1, 1);
    Scan(DeadlineOf(1) + 1);
    ASSERT_EQ(C().expired, 1u);

    // Act: the late end arrives, then the next Job ends on time
    ASSERT_EQ(client.End(kGen, 1, DeadlineOf(1) + 5), 1);
    Scan(DeadlineOf(1) + 6);
    ReleaseRange(2, 2);
    ASSERT_EQ(client.End(kGen, 2, DeadlineOf(2)), 1);
    Scan(DeadlineOf(2));

    // Assert
    EXPECT_EQ(C().expired, 1u);
    EXPECT_EQ(C().late, 0u);
    EXPECT_EQ(C().on_time, 1u);
}

// ---- overrun and order ----

TEST_F(TtScanTest, EveryReleaseOfABlockedTaskIsOneMiss)
{
    StartBound();
    constexpr uint32_t kReleases = 5;

    for (uint32_t k = 1; k <= kReleases; ++k) {
        ReleaseRange(k, k);
        Scan(DeadlineOf(k));  // still open
        EXPECT_EQ(C().expired, k - 1);
        Scan(DeadlineOf(k) + 1);
        EXPECT_EQ(C().expired, k);
    }

    EXPECT_EQ(SumOfVerdicts(C()), kReleases);
}

// Job 1 runs over 3 later releases, which never start.
// D is 4.5 periods, so the Job can overrun its period and still be on time.
struct Overrun {
    static constexpr uint32_t kSkipped = 3;
    static constexpr uint64_t kD = 4 * kT + kT / 2;
    static constexpr uint64_t Dl(uint32_t k)
    {
        return kBase + (k - 1) * kT + kD;
    }
};

TEST_F(TtScanTest, OverrunCountsEachReleaseThatNeverStarted)
{
    // Arrange: Job 1 ends on time, but after three later releases
    StartBound();
    for (uint32_t k = 1; k <= 1 + Overrun::kSkipped; ++k)
        Release(kGen, k, Overrun::Dl(k));
    ASSERT_EQ(client.End(kGen, 1, Overrun::Dl(1) - 1), 1);

    // Act: time passes the deadline of each release
    for (uint32_t k = 1; k <= 1 + Overrun::kSkipped; ++k)
        Scan(Overrun::Dl(k) + 1);

    // Assert: n misses
    EXPECT_EQ(C().on_time, 1u);
    EXPECT_EQ(C().missed(), Overrun::kSkipped);
    EXPECT_EQ(C().expired, Overrun::kSkipped);
}

TEST_F(TtScanTest, OverrunWithALateEndCountsOneMissMore)
{
    // Arrange: the end of Job 1 is late and visible before the scan
    StartBound();
    for (uint32_t k = 1; k <= 1 + Overrun::kSkipped; ++k)
        Release(kGen, k, Overrun::Dl(k));
    ASSERT_EQ(client.End(kGen, 1, Overrun::Dl(1) + 1), 1);

    // Act
    for (uint32_t k = 1; k <= 1 + Overrun::kSkipped; ++k)
        Scan(Overrun::Dl(k) + 1);

    // Assert: n + 1 misses
    EXPECT_EQ(C().late, 1u);
    EXPECT_EQ(C().missed(), Overrun::kSkipped + 1);
}

TEST_F(TtScanTest, AnOpenJobHoldsBackLaterReleases)
{
    // Arrange: Job 1 is open, a record of Job 2 is already complete
    StartBound();
    ReleaseRange(1, 2);
    ASSERT_EQ(client.End(kGen, 2, DeadlineOf(1)), 1);

    // Act + Assert: no verdict out of release order
    Scan(DeadlineOf(1));
    EXPECT_EQ(SumOfVerdicts(C()), 0u);

    // Act + Assert: once Job 1 is closed, Job 2 follows in the same scan
    Scan(DeadlineOf(1) + 1);
    EXPECT_EQ(C().expired, 1u);
    EXPECT_EQ(C().on_time, 1u);
}

// ---- owner of the slot ----

TEST_F(TtScanTest, SlotThatWasNeverOwnedCountsNoVerdict)
{
    Scan(DeadlineOf(1));

    EXPECT_TRUE(st.view == TtTaskView());
}

TEST_F(TtScanTest, ReleaseBeforeTheFirstScanOfANewOwnerIsClosed)
{
    // Arrange: published, bound and released between two scans
    PublishOwner(kGen);
    ASSERT_EQ(client.Bind(kGen, 0), 1);
    ReleaseRange(1, 1);

    // Act
    Scan(DeadlineOf(1) + 1);
    ReleaseRange(2, 2);
    Scan(DeadlineOf(2) + 1);

    // Assert: release 1 goes to the owner that left, release 2 is judged
    EXPECT_EQ(st.view.prev.closed_by_update, 1u);
    EXPECT_EQ(C().released, 1u);
    EXPECT_EQ(C().expired, 1u);
}

TEST_F(TtScanTest, RetainedOwnerKeepsCursorAndBindAcrossAPublication)
{
    // Arrange: one Job judged, one open
    StartBound();
    ReleaseRange(1, 2);
    ASSERT_EQ(client.End(kGen, 1, DeadlineOf(1)), 1);
    Scan(DeadlineOf(1));
    const uint32_t cursor = st.cursor_seq;

    // Act: the same owner in the next publication
    PublishOwner(kNextGen);
    Scan(DeadlineOf(1));

    // Assert: nothing is closed; the open Job is judged as usual
    EXPECT_TRUE(st.bound);
    EXPECT_EQ(st.cursor_seq, cursor);
    EXPECT_EQ(C().closed_by_update, 0u);
    ASSERT_EQ(client.End(kGen, 2, DeadlineOf(2)), 1);
    Scan(DeadlineOf(2) + 1);
    EXPECT_EQ(C().on_time, 2u);
    EXPECT_EQ(C().missed(), 0u);
}

TEST_F(TtScanTest, HungTaskIsStillJudgedAfterATableUpdate)
{
    // Arrange: Job 1 hangs, and the client never binds again
    StartBound();
    ReleaseRange(1, 1);
    Scan(DeadlineOf(1));

    // Act: the counter goes up by one without a release (legacy mode)
    PublishOwner(kNextGen);
    Release(kNextGen, 3, DeadlineOf(2));
    Scan(DeadlineOf(1) + 1);
    Scan(DeadlineOf(2) + 1);

    // Assert
    EXPECT_EQ(C().expired, 2u);
    EXPECT_EQ(SumOfVerdicts(C()), 2u);
}

TEST_F(TtScanTest, OwnerChangeClosesOpenJobsAndMovesCountersToPrev)
{
    // Arrange: one miss and two open Jobs under the first owner
    StartBound();
    ReleaseRange(1, 1);
    Scan(DeadlineOf(1) + 1);
    ReleaseRange(2, 3);
    Scan(DeadlineOf(1) + 2);
    const uint32_t old_epoch = st.view.owner_epoch;

    // Act
    PublishOtherOwner(kNextGen);
    Scan(DeadlineOf(3) + 1);

    // Assert
    EXPECT_NE(st.view.owner_epoch, old_epoch);
    EXPECT_EQ(st.view.prev_epoch, old_epoch);
    EXPECT_EQ(st.view.prev.released, 3u);
    EXPECT_EQ(st.view.prev.expired, 1u);
    EXPECT_EQ(st.view.prev.closed_by_update, 2u);
    EXPECT_TRUE(C() == TtCounters());
    EXPECT_FALSE(st.bound);
}

TEST_F(TtScanTest, FreedSlotClosesOpenJobs)
{
    // Arrange
    StartBound();
    ReleaseRange(1, 2);
    Scan(DeadlineOf(1));

    // Act: the slot is free after the publication
    f.Publish(kNextGen, TtOwnerImage{});
    Scan(DeadlineOf(9));

    // Assert
    EXPECT_EQ(st.view.prev.closed_by_update, 2u);
    EXPECT_EQ(st.view.prev.missed(), 0u);
    EXPECT_EQ(C().missed(), 0u);
    EXPECT_FALSE(st.bound);
}

TEST_F(TtScanTest, RetireMarkClosesOpenJobsAndKeepsTheCounters)
{
    // Arrange: one miss, one open Job
    StartBound();
    ReleaseRange(1, 2);
    Scan(DeadlineOf(1) + 1);
    const uint32_t epoch = st.view.owner_epoch;

    // Act: recovery STOP without a publication
    ASSERT_EQ(f.owners->retire_workload(kWorkloadA), 1u);
    Scan(DeadlineOf(2) + 1);

    // Assert
    EXPECT_TRUE(st.view.retired);
    EXPECT_FALSE(st.bound);
    EXPECT_EQ(st.view.owner_epoch, epoch);
    EXPECT_EQ(C().expired, 1u);
    EXPECT_EQ(C().closed_by_update, 1u);

    // Act + Assert: the next publication moves the counters to prev
    PublishOwner(kNextGen);
    Scan(DeadlineOf(2) + 2);
    EXPECT_FALSE(st.view.retired);
    EXPECT_EQ(st.view.prev_epoch, epoch);
    EXPECT_EQ(st.view.prev.expired, 1u);
    EXPECT_EQ(st.view.prev.closed_by_update, 1u);
}

TEST_F(TtScanTest, NewEpochWithoutASeenRetireMark)
{
    // Arrange: one open Job
    StartBound();
    ReleaseRange(1, 1);
    Scan(DeadlineOf(1));

    // Act: retired and published again (same task) between two scans
    ASSERT_EQ(f.owners->retire_workload(kWorkloadA), 1u);
    PublishOwner(kNextGen);
    Scan(DeadlineOf(1) + 1);

    // Assert: handled as an owner change
    EXPECT_EQ(st.view.prev.closed_by_update, 1u);
    EXPECT_EQ(st.view.prev.missed(), 0u);
    EXPECT_FALSE(st.view.retired);
    EXPECT_FALSE(st.bound);
}

TEST_F(TtScanTest, ReleaseAfterTheRetireMarkIsNotJudged)
{
    // Arrange
    StartBound();
    ASSERT_EQ(f.owners->retire_workload(kWorkloadA), 1u);
    Scan(kBase);

    // Act: a release that was already on its way
    ReleaseRange(1, 1);
    Scan(DeadlineOf(1) + 1);

    // Assert: seen, no verdict; the next owner change closes it
    EXPECT_EQ(C().released, 1u);
    EXPECT_EQ(SumOfVerdicts(C()), 0u);
    PublishOtherOwner(kNextGen);
    Scan(DeadlineOf(1) + 2);
    EXPECT_EQ(st.view.prev.closed_by_update, 1u);
}

TEST_F(TtScanTest, OwnerEntryBeingWrittenSkipsTheSlot)
{
    // Arrange
    StartBound();
    ReleaseRange(1, 1);
    const TtTaskView before = st.view;

    // Act + Assert: no look at the slot, not even at the new release
    f.owners->begin_slot_write(kIdx);
    Scan(DeadlineOf(1) + 1);
    EXPECT_TRUE(st.view == before);

    // Act + Assert: the next scan catches up
    f.owners->end_slot_write(kIdx);
    Scan(DeadlineOf(1) + 1);
    EXPECT_EQ(C().expired, 1u);
}

// ---- bind ----

TEST_F(TtScanTest, UnboundTaskIsCountedAndNeverJudged)
{
    StartOwned();
    ReleaseRange(1, 2);

    Scan(DeadlineOf(9));

    EXPECT_EQ(C().unbound, 2u);
    EXPECT_EQ(SumOfVerdicts(C()), 2u);
    EXPECT_FALSE(st.bound);
}

TEST_F(TtScanTest, NoObjectMeansUnbound)
{
    // Arrange: the completion object could not be created
    StartOwned();
    ReleaseRange(1, 1);
    const TtScanInputs no_object{*f.log, *f.owners, nullptr};

    // Act
    tt_scan_task(no_object, kIdx, DeadlineOf(1) + 1, st);

    // Assert
    EXPECT_EQ(C().unbound, 1u);
    EXPECT_EQ(C().missed(), 0u);
}

TEST_F(TtScanTest, BindWordOfAnEarlierGenerationThanTheOwnerIsInvalid)
{
    // Arrange: the word of the old owner stays in the slot
    StartBound();
    PublishOtherOwner(kNextGen);
    Release(kNextGen, 1, DeadlineOf(1));

    // Act: owner change in this scan, then a release of the new owner
    Scan(DeadlineOf(1));
    Release(kNextGen, 2, DeadlineOf(2));
    Scan(DeadlineOf(2) + 1);

    // Assert
    EXPECT_FALSE(st.bound);
    EXPECT_EQ(C().unbound, 1u);
    EXPECT_EQ(C().missed(), 0u);
}

TEST_F(TtScanTest, BindWordNewerThanTheTableIsInvalid)
{
    // Arrange: a word of a generation that the table does not describe yet
    StartOwned();
    ASSERT_EQ(client.Bind(kNextGen, 0), 1);
    ReleaseRange(1, 1);

    // Act + Assert
    Scan(DeadlineOf(1) + 1);
    EXPECT_FALSE(st.bound);
    EXPECT_EQ(C().unbound, 1u);

    // Act + Assert: valid as soon as the table has the generation
    PublishOwner(kNextGen);
    Scan(DeadlineOf(1) + 2);
    EXPECT_TRUE(st.bound);
}

TEST_F(TtScanTest, ReleasesUpToTheBindPointAreUnbound)
{
    // Arrange: bound after release 2 and before release 3
    StartOwned();
    ReleaseRange(1, 2);
    ASSERT_EQ(client.Bind(kGen, 2), 1);
    ReleaseRange(3, 3);

    // Act: the first scan sees all of it at once
    Scan(DeadlineOf(3) + 1);

    // Assert
    EXPECT_EQ(C().unbound, 2u);
    EXPECT_EQ(C().expired, 1u);
}

TEST_F(TtScanTest, ReleaseOfANewerGenerationThanTheBindPointIsJudged)
{
    // Arrange: a smaller counter, but a newer publication
    StartOwned();
    ASSERT_EQ(client.Bind(kGen, 7), 1);
    PublishOwner(kNextGen);
    Release(kNextGen, 1, DeadlineOf(1));

    // Act
    Scan(DeadlineOf(1) + 1);

    // Assert
    EXPECT_EQ(C().unbound, 0u);
    EXPECT_EQ(C().expired, 1u);
}

TEST_F(TtScanTest, BindSeenOneScanLateLosesOnlyTheReleasesBefore)
{
    // Arrange: a scan counts release 1 before the bind word is visible
    StartOwned();
    ReleaseRange(1, 1);
    Scan(kBase);
    ASSERT_EQ(C().unbound, 1u);

    // Act: the word says "bound before release 1"
    ASSERT_EQ(client.Bind(kGen, 0), 1);
    ASSERT_EQ(client.End(kGen, 1, DeadlineOf(1) + 1), 1);
    ReleaseRange(2, 2);
    Scan(DeadlineOf(2) + 1);

    // Assert: release 1 stays unbound, release 2 is judged
    EXPECT_EQ(C().unbound, 1u);
    EXPECT_EQ(C().late, 0u);
    EXPECT_EQ(C().expired, 1u);
}

TEST_F(TtScanTest, BindWordStoredAgainKeepsTheTaskBound)
{
    // Arrange: an open Job, then a publication and a new bind word
    StartBound();
    ReleaseRange(1, 1);
    Scan(kBase);
    PublishOwner(kNextGen);
    ASSERT_EQ(client.Bind(kNextGen, 5), 1);

    // Act: release 1 is older than the new bind point
    Scan(DeadlineOf(1) + 1);

    // Assert: still judged, the word is read only while unbound
    EXPECT_TRUE(st.bound);
    EXPECT_EQ(C().unbound, 0u);
    EXPECT_EQ(C().expired, 1u);
}

// ---- not monitorable ----

TEST_F(TtScanTest, NotMonitorableReleasesAreUnjudgedAlsoWhenUnbound)
{
    StartOwned(TtSlotState::NOT_MONITORABLE);
    ReleaseRange(1, 3);

    Scan(DeadlineOf(9));

    EXPECT_EQ(C().unjudged, 3u);
    EXPECT_EQ(C().unbound, 0u);
    EXPECT_EQ(C().missed(), 0u);
}

TEST_F(TtScanTest, BackToMonitorableJudgesNewReleases)
{
    // Arrange: bound, then one publication that cannot be monitored
    StartBound();
    PublishOwner(kNextGen, TtSlotState::NOT_MONITORABLE);
    Release(kNextGen, 2, DeadlineOf(1));
    Scan(DeadlineOf(1) + 1);
    ASSERT_EQ(C().unjudged, 1u);

    // Act: monitorable again; the client does not bind a second time
    PublishOwner(kNextGen + 2);
    Release(kNextGen + 2, 4, DeadlineOf(2));
    Scan(DeadlineOf(2) + 1);

    // Assert
    EXPECT_TRUE(st.bound);
    EXPECT_EQ(C().unjudged, 1u);
    EXPECT_EQ(C().expired, 1u);
}

// ---- overwritten entries and records ----

TEST_F(TtScanTest, MoreThanDepthReleasesBetweenTwoScansAreUnjudged)
{
    // Arrange: a scan that comes 4 releases too late
    constexpr uint32_t kLost = 4;
    constexpr uint32_t kReleases = REL_LOG_DEPTH + kLost;
    StartBound();
    ReleaseRange(1, kReleases);

    // Act
    Scan(DeadlineOf(kReleases) + 1);

    // Assert: the lost ones are no misses, the kept ones are judged
    EXPECT_EQ(C().released, kReleases);
    EXPECT_EQ(C().unjudged, kLost);
    EXPECT_EQ(C().expired, REL_LOG_DEPTH);
}

TEST_F(TtScanTest, OverflowBeforeTheBindIsSeenIsUnjudged)
{
    // Arrange: bound before release 1, but nothing was scanned until now
    StartOwned();
    ASSERT_EQ(client.Bind(kGen, 0), 1);
    ReleaseRange(1, REL_LOG_DEPTH + 1);

    // Act
    Scan(DeadlineOf(1));

    // Assert
    EXPECT_EQ(C().unjudged, 1u);
    EXPECT_EQ(C().unbound, 0u);
    EXPECT_EQ(C().missed(), 0u);
}

TEST_F(TtScanTest, OverflowDoesNotHideTheBindPoint)
{
    // Arrange: 4 entries are lost, and the bind point is behind them
    constexpr uint32_t kLost = 4;
    constexpr uint32_t kReleases = REL_LOG_DEPTH + kLost;
    StartOwned();
    ASSERT_EQ(client.Bind(kGen, kReleases - 2), 1);
    ReleaseRange(1, kReleases);

    // Act
    Scan(DeadlineOf(kReleases) + 1);

    // Assert: only the two releases after the bind point are judged
    EXPECT_EQ(C().unjudged, kLost);
    EXPECT_EQ(C().unbound, REL_LOG_DEPTH - 2);
    EXPECT_EQ(C().expired, 2u);
}

TEST_F(TtScanTest, GapOfAnySizeIsClosedInOneScan)
{
    // Arrange: more releases than a signed difference can hold
    constexpr uint32_t kGap = 0x90000000U;
    StartBound();
    f.log->ring(kIdx).store_head(kGap);

    // Act
    Scan(DeadlineOf(1));

    // Assert
    EXPECT_EQ(C().unjudged, kGap);
    EXPECT_EQ(st.cursor_seq, kGap + 1);
}

TEST_F(TtScanTest, CompletionRecordOfANewerJobIsUnjudged)
{
    // Arrange: Job 17 has taken the ring position of Job 1
    StartBound();
    ReleaseRange(1, 1);
    ASSERT_EQ(client.End(kGen, 1 + TIMPANI_TTJOB_RING_DEPTH, DeadlineOf(1)), 1);

    Scan(DeadlineOf(1) + 1);

    EXPECT_EQ(C().unjudged, 1u);
    EXPECT_EQ(C().missed(), 0u);
}

TEST_F(TtScanTest, RecordOverwrittenAcrossAPublicationIsUnjudged)
{
    // Arrange: the publication added one to the counter without a release
    StartBound();
    ReleaseRange(1, 1);
    Scan(kBase);
    PublishOwner(kNextGen);
    ASSERT_EQ(client.Bind(kNextGen, 2), 1);
    ASSERT_EQ(client.End(kNextGen, 1 + TIMPANI_TTJOB_RING_DEPTH, DeadlineOf(1)),
              1);

    // Act
    Scan(DeadlineOf(1) + 1);

    // Assert
    EXPECT_EQ(C().unjudged, 1u);
    EXPECT_EQ(C().missed(), 0u);
}

TEST_F(TtScanTest, EntryBeingWrittenIsUnjudgedWithoutARetry)
{
    // Arrange: the log is full and Timer Master begins to replace entry 1
    StartBound();
    ReleaseRange(1, REL_LOG_DEPTH);
    f.log->ring(kIdx).begin_entry(1 + REL_LOG_DEPTH);

    // Act: one scan before every deadline
    Scan(kBase);

    // Assert: entry 1 is closed, the others are open
    EXPECT_EQ(C().unjudged, 1u);
    EXPECT_EQ(SumOfVerdicts(C()), 1u);
    EXPECT_EQ(st.cursor_seq, 2u);
}

TEST_F(TtScanTest, EntryReplacedDuringTheBindWalkDoesNotHideTheBindPoint)
{
    // Arrange: a full log, a bind point at release 10, and every later Job
    // ended on time; Timer Master begins to replace entry 1
    constexpr uint32_t kBindCounter = 10;
    StartOwned();
    ReleaseRange(1, REL_LOG_DEPTH);
    ASSERT_EQ(client.Bind(kGen, kBindCounter), 1);
    for (uint32_t k = kBindCounter + 1; k <= REL_LOG_DEPTH; ++k)
        ASSERT_EQ(client.End(kGen, k, DeadlineOf(k)), 1);
    f.log->ring(kIdx).begin_entry(1 + REL_LOG_DEPTH);

    // Act: one scan after every deadline
    Scan(DeadlineOf(REL_LOG_DEPTH) + 1);

    // Assert: no release up to the bind point became a miss
    EXPECT_EQ(C().unjudged, 1u);
    EXPECT_EQ(C().unbound, kBindCounter - 1);
    EXPECT_EQ(C().on_time, REL_LOG_DEPTH - kBindCounter);
    EXPECT_EQ(C().missed(), 0u);
}

// ---- end in progress ----

TEST_F(TtScanTest, BusyIsWaitedForUpToTheLimitThenUnjudged)
{
    // Arrange: the client stops after its BUSY store
    StartBound();
    ReleaseRange(1, 1);
    client.BeginEnd(1);

    // Act + Assert: no verdict below the limit, also after the deadline
    for (uint32_t scan = 1; scan < BUSY_SCAN_LIMIT; ++scan) {
        Scan(DeadlineOf(1) + scan);
        EXPECT_EQ(SumOfVerdicts(C()), 0u) << scan;
    }
    Scan(DeadlineOf(1) + BUSY_SCAN_LIMIT);
    EXPECT_EQ(BUSY_SCAN_LIMIT, 8u);
    EXPECT_EQ(C().unjudged, 1u);
    EXPECT_EQ(C().missed(), 0u);
}

TEST_F(TtScanTest, BusyScansStartAgainForTheNextJob)
{
    // Arrange: Job 1 uses up all but one scan, then completes
    StartBound();
    ReleaseRange(1, 1);
    client.BeginEnd(1);
    for (uint32_t scan = 1; scan < BUSY_SCAN_LIMIT; ++scan) Scan(kBase);
    client.FinishEnd(kGen, 1, DeadlineOf(1));
    Scan(DeadlineOf(1));
    ASSERT_EQ(C().on_time, 1u);

    // Act: Job 2 is in progress in one scan
    ReleaseRange(2, 2);
    client.BeginEnd(2);
    Scan(DeadlineOf(2));

    // Assert
    EXPECT_EQ(st.busy_scans, 1u);
    EXPECT_EQ(C().unjudged, 0u);
}

TEST_F(TtScanTest, ReleasesAfterADeadWriterExpire)
{
    // Arrange: the writer dies in the end write of Job 1
    StartBound();
    ReleaseRange(1, 1);
    client.BeginEnd(1);
    for (uint32_t scan = 0; scan < BUSY_SCAN_LIMIT; ++scan) Scan(kBase);
    ASSERT_EQ(C().unjudged, 1u);

    // Act: up to the release with the ring position of Job 1
    constexpr uint32_t kSamePosition = 1 + TIMPANI_TTJOB_RING_DEPTH;
    for (uint32_t k = 2; k <= kSamePosition; ++k) {
        ReleaseRange(k, k);
        Scan(DeadlineOf(k) + 1);
        EXPECT_EQ(C().expired, k - 1) << k;
    }

    // Assert
    EXPECT_EQ(C().unjudged, 1u);
}

TEST_F(TtScanTest, BusyWordOfAnOldOwnerGivesUnjudgedForTheNewOwner)
{
    // Arrange: dead writers left BUSY words with counters 1 and 18
    StartBound();
    client.BeginEnd(1);
    client.BeginEnd(2 + TIMPANI_TTJOB_RING_DEPTH);
    PublishOtherOwner(kNextGen);
    Scan(kBase);
    Client next(f, kIdx);
    ASSERT_EQ(next.Bind(kNextGen, 0), 1);
    for (uint32_t k = 1; k <= 3; ++k) Release(kNextGen, k, DeadlineOf(k));

    // Act + Assert: Job 1 meets its own counter and waits for the limit
    for (uint32_t scan = 1; scan < BUSY_SCAN_LIMIT; ++scan) Scan(kBase);
    EXPECT_EQ(C().unjudged, 0u);

    // Act + Assert: then Job 2, with a newer counter, is closed at once
    Scan(kBase);
    EXPECT_EQ(C().unjudged, 2u);
    EXPECT_EQ(C().missed(), 0u);

    // Act + Assert: Job 3 is judged as usual
    ASSERT_EQ(next.End(kNextGen, 3, DeadlineOf(3)), 1);
    Scan(DeadlineOf(3));
    EXPECT_EQ(C().on_time, 1u);
}

TEST_F(TtScanTest, EndOfAnOldOwnerInTheGuardWindowAffectsOneJobOnly)
{
    // Arrange: the new owner has ended its Job 1 on time
    StartBound();
    PublishOtherOwner(kNextGen);
    Scan(kBase);
    Client next(f, kIdx);
    ASSERT_EQ(next.Bind(kNextGen, 0), 1);
    Release(kNextGen, 1, DeadlineOf(1));
    ASSERT_EQ(next.End(kNextGen, 1, DeadlineOf(1)), 1);

    // Act: the old client passed its guard before that bind and stores now
    client.BeginEnd(1);
    client.FinishEnd(kGen, 1, DeadlineOf(1));
    Scan(DeadlineOf(1) + 1);
    Release(kNextGen, 2, DeadlineOf(2));
    ASSERT_EQ(next.End(kNextGen, 2, DeadlineOf(2)), 1);
    Scan(DeadlineOf(2) + 1);

    // Assert: the record of the old generation is no end for Job 1
    EXPECT_EQ(C().expired, 1u);
    EXPECT_EQ(C().on_time, 1u);
    EXPECT_EQ(SumOfVerdicts(C()), 2u);
}

// ---- bookkeeping ----

TEST_F(TtScanTest, CountersAddUpToReleased)
{
    // Arrange: two releases before the bind (Scan() checks the sum each time)
    StartOwned();
    ReleaseRange(1, 2);
    Scan(kBase);
    ASSERT_EQ(client.Bind(kGen, 2), 1);

    // Act: on time, late, expired, in progress to the limit, overflow, open
    ReleaseRange(3, 5);
    ASSERT_EQ(client.End(kGen, 3, DeadlineOf(3)), 1);
    ASSERT_EQ(client.End(kGen, 4, DeadlineOf(4) + 1), 1);
    Scan(DeadlineOf(5) + 1);
    ReleaseRange(6, 6);
    client.BeginEnd(6);
    for (uint32_t scan = 0; scan < BUSY_SCAN_LIMIT; ++scan)
        Scan(DeadlineOf(6));
    ReleaseRange(7, 7 + REL_LOG_DEPTH);
    Scan(DeadlineOf(8));

    // Assert
    EXPECT_EQ(C().unbound, 2u);
    EXPECT_EQ(C().on_time, 1u);
    EXPECT_EQ(C().late, 1u);
    EXPECT_EQ(C().expired, 1u);
    EXPECT_EQ(C().unjudged, 2u);
    EXPECT_EQ(C().released, 7u + REL_LOG_DEPTH);
    ASSERT_EQ(f.owners->retire_workload(kWorkloadA), 1u);
    Scan(DeadlineOf(8));
    EXPECT_EQ(C().closed_by_update, REL_LOG_DEPTH);
    EXPECT_EQ(SumOfVerdicts(C()), C().released);
}

TEST_F(TtScanTest, CounterAndSequenceNumberWrap)
{
    // Arrange: both numbers are three steps before their 32-bit wrap
    constexpr uint32_t kBefore = UINT32_MAX - 3;
    f.log->ring(kIdx).store_head(kBefore);
    st.cursor_seq = kBefore + 1;
    st.head_seen = kBefore;
    PublishOwner(kGen);
    ASSERT_EQ(client.Bind(kGen, kBefore), 1);
    Scan(kBase);

    // Act: 8 Jobs across the wrap, every second one without an end
    for (uint32_t k = 1; k <= 8; ++k) {
        const uint32_t counter = kBefore + k;
        Release(kGen, counter, DeadlineOf(k));
        if (k % 2 == 1) {
            ASSERT_EQ(client.End(kGen, counter, DeadlineOf(k)), 1);
        }
        Scan(DeadlineOf(k) + 1);
    }

    // Assert
    EXPECT_EQ(C().released, 8u);
    EXPECT_EQ(C().on_time, 4u);
    EXPECT_EQ(C().expired, 4u);
    EXPECT_EQ(SumOfVerdicts(C()), 8u);
}

TEST_F(TtScanTest, GenerationWrapKeepsBindAndJobOrder)
{
    // Arrange: owned since the last even generation, bound after the wrap
    constexpr uint32_t kLastGen = UINT32_MAX - 1;
    PublishOwner(kLastGen);
    Scan(kBase);
    Release(kLastGen, 1, DeadlineOf(1));
    PublishOwner(0);
    ASSERT_EQ(client.Bind(0, 2), 1);
    Release(0, 3, DeadlineOf(2));
    ASSERT_EQ(client.End(0, 3, DeadlineOf(2)), 1);

    // Act
    Scan(DeadlineOf(2) + 1);

    // Assert: release 1 is before the bind point, release 3 after it
    EXPECT_TRUE(st.bound);
    EXPECT_EQ(C().unbound, 1u);
    EXPECT_EQ(C().on_time, 1u);
}

// ---- the source with all slots ----

TEST(TtDeadlineSourceTest, VerdictUsesTheTaiTimeOnly)
{
    // Arrange: CLOCK_TAI is 37 s ahead, the deadline is in CLOCK_TAI
    constexpr uint64_t kTaiAhead = 37000000000ULL;
    Fixture f;
    Client client(f, kIdx);
    TtDeadlineSource source(*f.log, *f.owners, f.jobs.shm.get(), *f.stats);
    f.Publish(kGen, ImageWith(kIdx, Owned(kWorkloadA, kTask1)));
    ASSERT_EQ(client.Bind(kGen, 0), 1);
    source.scan(ScanTime{kBase, kBase + kTaiAhead});
    const uint64_t t_dl = DeadlineOf(1) + kTaiAhead;
    f.Release(kIdx, kGen, 1, t_dl);
    TtTaskView view;

    // Act + Assert: a late monotonic time alone is no miss
    source.scan(ScanTime{t_dl + 1, t_dl});
    ASSERT_TRUE(f.stats->task(kIdx).read(&view));
    EXPECT_EQ(view.counters.released, 1u);
    EXPECT_EQ(view.counters.expired, 0u);

    // Act + Assert: the TAI time decides
    source.scan(ScanTime{t_dl + 1 - kTaiAhead, t_dl + 1});
    ASSERT_TRUE(f.stats->task(kIdx).read(&view));
    EXPECT_EQ(view.counters.expired, 1u);
}

TEST(TtDeadlineSourceTest, SourceScansAll32SlotsAndPublishesTheStats)
{
    // Arrange: every slot owned and bound; the even ones end on time
    Fixture f;
    TtDeadlineSource source(*f.log, *f.owners, f.jobs.shm.get(), *f.stats);
    TtOwnerImage image{};
    for (uint32_t i = 0; i < TIMPANI_MAX_TASKS; ++i)
        image[i] = Owned(kWorkloadA, kTask1 + i);
    f.Publish(kGen, image);
    source.scan(ScanTime{0, kBase});
    for (uint32_t i = 0; i < TIMPANI_MAX_TASKS; ++i) {
        Client client(f, i);
        ASSERT_EQ(client.Bind(kGen, 0), 1);
        f.Release(i, kGen, 1, DeadlineOf(1));
        if (i % 2 == 0) {
            ASSERT_EQ(client.End(kGen, 1, DeadlineOf(1)), 1);
        }
    }

    // Act
    source.scan(ScanTime{0, DeadlineOf(1) + 1});

    // Assert
    for (uint32_t i = 0; i < TIMPANI_MAX_TASKS; ++i) {
        TtTaskView view;
        ASSERT_TRUE(f.stats->task(i).read(&view)) << i;
        EXPECT_EQ(view.owner_epoch, 1u) << i;
        EXPECT_EQ(view.counters.released, 1u) << i;
        EXPECT_EQ(view.counters.on_time, i % 2 == 0 ? 1u : 0u) << i;
        EXPECT_EQ(view.counters.expired, i % 2 == 0 ? 0u : 1u) << i;
    }
}

TEST(TtDeadlineSourceTest, SourceWithoutAnObjectJudgesNothing)
{
    // Arrange
    Fixture f;
    TtDeadlineSource source(*f.log, *f.owners, nullptr, *f.stats);
    f.Publish(kGen, ImageWith(kIdx, Owned(kWorkloadA, kTask1)));
    source.scan(ScanTime{0, kBase});
    f.Release(kIdx, kGen, 1, DeadlineOf(1));

    // Act
    source.scan(ScanTime{0, DeadlineOf(1) + 1});

    // Assert
    TtTaskView view;
    ASSERT_TRUE(f.stats->task(kIdx).read(&view));
    EXPECT_EQ(view.counters.unbound, 1u);
    EXPECT_EQ(view.counters.missed(), 0u);
    EXPECT_EQ(source.marked_total(), 0u);
}

}  // namespace
