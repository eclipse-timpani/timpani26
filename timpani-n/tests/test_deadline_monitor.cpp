// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Feature 008 P1: DeadlineMonitor (LLD-008 §5.9). The pure scan runs on an
// object on the heap with fixed times; the thread wrapper and the race with
// the library's done run on the real clock and a real mapping (the library
// is built with the test object name TIMPANI_EVT_SHM_PATH).

#include <gtest/gtest.h>
#include <pthread.h>
#include <sys/mman.h>
#include <time.h>

#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <memory>
#include <thread>

#include "../../sample-apps/src/timpani_evt.h"
#include "deadline_monitor.h"
#include "evt_shm_owner.h"
#include "timpani_evt_test_util.h"

#ifndef TIMPANI_EVT_SHM_PATH
#error "build the test with the library's TIMPANI_EVT_SHM_PATH"
#endif

namespace {

using timpani::node::deadline_scan;
using timpani::node::DeadlineMonitor;
using timpani::node::EvtShmOwner;
using timpani::node::EvtShmStatus;
using namespace evt_test;

constexpr char kName[] = "evt_dl";
constexpr char kWorker[] = "evtw";
constexpr uint64_t kLate = kT0 + kDeadlineNs + 1;  // first late time
constexpr int kEndRaceRounds = 200000;
constexpr int kSpinSpread = 64;  // end delay of 0..63 spins
constexpr int kLibRaceRounds = 300;
constexpr uint32_t kLibRaceDeadlineUs = 30;
constexpr uint64_t kTestPeriodNs = 200000;  // 0.2 ms: quick thread tests
constexpr auto kPollStep = std::chrono::milliseconds(1);
constexpr int kPollLimit = 2000;  // 2 s at kPollStep

uint64_t MonoNow()
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
}

void SetThreadName(const char* name)
{
#ifdef __APPLE__
    pthread_setname_np(name);
#else
    pthread_setname_np(pthread_self(), name);
#endif
}

// Posts one Event at kT0 and returns its seq.
uint32_t PostAtT0(timpani_evt_slot* sl)
{
    timpani_evt_id id{};
    EXPECT_EQ(timpani_evt_shm_post(sl, kT0, 0, nullptr, 0, &id), 0);
    return id.seq;
}

bool TakeAtT0(timpani_evt_slot* sl, timpani_evt_job* job)
{
    uint32_t word = 0;
    timpani_evt_event ev{};
    return timpani_evt_shm_take(sl, kT0, &word, job, &ev) ==
           TIMPANI_EVT_TAKE_OK;
}

uint64_t WordOf(timpani_evt_slot* sl, uint32_t seq)
{
    return Ld(RecOf(sl, seq).word);
}

// ---- pure scan ----

TEST(DeadlineScanTest, MarksALateQueuedRecordExactlyOnce)
{
    // Arrange
    Object obj;
    timpani_evt_slot* sl = obj.Activate(0, kName);
    ASSERT_NE(sl, nullptr);
    const uint32_t seq = PostAtT0(sl);

    // Act
    const uint32_t first = deadline_scan(obj.shm.get(), kLate);
    const uint32_t second = deadline_scan(obj.shm.get(), kLate + 1);

    // Assert
    EXPECT_EQ(first, 1u);
    EXPECT_EQ(second, 0u);
    EXPECT_TRUE(timpani_evt_w_missed(WordOf(sl, seq)));
    EXPECT_EQ(timpani_evt_w_state(WordOf(sl, seq)), TIMPANI_EVT_ST_QUEUED);
    EXPECT_EQ(Ld(sl->cnt.missed), 1u);
}

TEST(DeadlineScanTest, MarksALateRunningRecordExactlyOnce)
{
    // Arrange
    Object obj;
    timpani_evt_slot* sl = obj.Activate(0, kName);
    ASSERT_NE(sl, nullptr);
    PostAtT0(sl);
    timpani_evt_job job{};
    ASSERT_TRUE(TakeAtT0(sl, &job));

    // Act
    const uint32_t first = deadline_scan(obj.shm.get(), kLate);
    const uint32_t second = deadline_scan(obj.shm.get(), kLate);

    // Assert
    EXPECT_EQ(first, 1u);
    EXPECT_EQ(second, 0u);
    EXPECT_EQ(WordOf(sl, job.seq),
              timpani_evt_w_make(job.seq, TIMPANI_EVT_ST_RUNNING, 1));
    EXPECT_EQ(Ld(sl->cnt.missed), 1u);
}

TEST(DeadlineScanTest, LeavesARecordThatIsExactlyAtItsDeadline)
{
    // Arrange
    Object obj;
    timpani_evt_slot* sl = obj.Activate(0, kName);
    ASSERT_NE(sl, nullptr);
    const uint32_t seq = PostAtT0(sl);

    // Act: a miss needs now > t_dl
    const uint32_t marked = deadline_scan(obj.shm.get(), kT0 + kDeadlineNs);

    // Assert
    EXPECT_EQ(marked, 0u);
    EXPECT_FALSE(timpani_evt_w_missed(WordOf(sl, seq)));
    EXPECT_EQ(Ld(sl->cnt.missed), 0u);
}

TEST(DeadlineScanTest, LeavesTerminalRecordsAlone)
{
    // Arrange: one Job completed on time, one Event cancelled before D
    Object obj;
    timpani_evt_slot* sl = obj.Activate(0, kName);
    ASSERT_NE(sl, nullptr);
    PostAtT0(sl);
    timpani_evt_job job{};
    ASSERT_TRUE(TakeAtT0(sl, &job));
    FakeClock on_time{kT0 + kDeadlineNs};
    ASSERT_EQ(timpani_evt_shm_end(sl, &job, TIMPANI_EVT_COMPLETED,
                                  FakeClock::Read, &on_time),
              0);
    const uint32_t cancelled = PostAtT0(sl);
    ASSERT_EQ(timpani_evt_shm_deactivate(obj.shm.get(), 0,
                                         TIMPANI_EVT_KEEP_RUNNING, kT0),
              0);

    // Act
    const uint32_t marked = deadline_scan(obj.shm.get(), kLate);

    // Assert
    EXPECT_EQ(marked, 0u);
    EXPECT_EQ(WordOf(sl, job.seq),
              timpani_evt_w_make(job.seq, TIMPANI_EVT_ST_COMPLETED, 0));
    EXPECT_EQ(WordOf(sl, cancelled),
              timpani_evt_w_make(cancelled, TIMPANI_EVT_ST_CANCELLED, 0));
    EXPECT_EQ(Ld(sl->cnt.missed), 0u);
}

TEST(DeadlineScanTest, StillMarksARunningJobOfADeactivatedSource)
{
    // Arrange: deactivation with a live worker keeps its Job RUNNING
    Object obj;
    timpani_evt_slot* sl = obj.Activate(0, kName);
    ASSERT_NE(sl, nullptr);
    PostAtT0(sl);
    timpani_evt_job job{};
    ASSERT_TRUE(TakeAtT0(sl, &job));
    ASSERT_EQ(timpani_evt_shm_deactivate(obj.shm.get(), 0,
                                         TIMPANI_EVT_KEEP_RUNNING, kT0),
              0);

    // Act
    const uint32_t marked = deadline_scan(obj.shm.get(), kLate);

    // Assert
    EXPECT_EQ(marked, 1u);
    EXPECT_TRUE(timpani_evt_w_missed(WordOf(sl, job.seq)));
}

TEST(DeadlineScanTest, ChangesNothingInSlotsWithoutLiveRecords)
{
    // Arrange: one pinned never-activated slot, one deactivated slot, the
    // rest unpinned
    Object obj;
    ASSERT_EQ(timpani_evt_shm_pin(obj.shm.get(), 3, "pinned_only"), 0);
    ASSERT_NE(obj.Activate(5, kName), nullptr);
    ASSERT_EQ(timpani_evt_shm_deactivate(obj.shm.get(), 5,
                                         TIMPANI_EVT_KEEP_RUNNING, kT0),
              0);
    std::unique_ptr<timpani_evt_shm> before(new timpani_evt_shm());
    std::memcpy(before.get(), obj.shm.get(), sizeof(timpani_evt_shm));

    // Act
    const uint32_t marked = deadline_scan(obj.shm.get(), UINT64_MAX);

    // Assert
    EXPECT_EQ(marked, 0u);
    EXPECT_EQ(std::memcmp(before.get(), obj.shm.get(), sizeof(timpani_evt_shm)),
              0);
}

TEST(DeadlineScanTest, LeavesARecordOfAnEarlierBindingAlone)
{
    // Arrange: a live record whose gen is not the slot's current gen
    Object obj;
    timpani_evt_slot* sl = obj.Activate(0, kName);
    ASSERT_NE(sl, nullptr);
    const uint32_t seq = PostAtT0(sl);
    St(sl->gen, Ld(sl->gen) + 1);

    // Act
    const uint32_t marked = deadline_scan(obj.shm.get(), kLate);

    // Assert
    EXPECT_EQ(marked, 0u);
    EXPECT_FALSE(timpani_evt_w_missed(WordOf(sl, seq)));
}

TEST(DeadlineScanTest, UsesOneNowForAllSlotsAndRecords)
{
    // Arrange: two late Events in slot 0, one in the last slot, one on time
    Object obj;
    timpani_evt_slot* a = obj.Activate(0, "a");
    timpani_evt_slot* z = obj.Activate(TIMPANI_EVT_SLOTS - 1, "z");
    ASSERT_NE(a, nullptr);
    ASSERT_NE(z, nullptr);
    PostAtT0(a);
    PostAtT0(a);
    PostAtT0(z);
    timpani_evt_id id{};
    ASSERT_EQ(timpani_evt_shm_post(z, kLate, 0, nullptr, 0, &id), 0);

    // Act
    const uint32_t marked = deadline_scan(obj.shm.get(), kLate);

    // Assert
    EXPECT_EQ(marked, 3u);
    EXPECT_EQ(Ld(a->cnt.missed), 2u);
    EXPECT_EQ(Ld(z->cnt.missed), 1u);
    EXPECT_FALSE(timpani_evt_w_missed(WordOf(z, id.seq)));
}

TEST(DeadlineScanTest, NullObjectMarksNothing)
{
    EXPECT_EQ(deadline_scan(nullptr, kLate), 0u);
}

// Scans an object without pause on its own thread, at the time set in now.
class ScanLoop
{
  public:
    explicit ScanLoop(timpani_evt_shm* shm)
        : thread_([this, shm] {
              while (!stop_.load()) {
                  marks_ += deadline_scan(shm, now.load());
                  ++scans_;
              }
          })
    {
    }
    ~ScanLoop() { Join(); }

    void Join()
    {
        stop_ = true;
        if (thread_.joinable()) thread_.join();
    }

    // Returns once the scan running at the call has finished. A scan sets
    // MISSED before it counts it, so only then is its count in cnt.missed.
    void WaitQuiet() const
    {
        const uint64_t seen = scans_.load();
        while (scans_.load() == seen) std::this_thread::yield();
    }

    uint64_t marks() const { return marks_.load(); }

    std::atomic<uint64_t> now{0};

  private:
    std::atomic<bool> stop_{false};
    std::atomic<uint64_t> marks_{0};
    std::atomic<uint64_t> scans_{0};
    std::thread thread_;
};

// Monitor scan against the worker's end CAS on the same Job: whichever
// sets MISSED counts it, so each Job counts at most one miss, and the
// counter equals the flags. The monitor scans without pause; the end comes
// after a varying spin so that either side wins in some rounds.
TEST(DeadlineScanTest, ScanRacingWithEndCountsOneMissPerJob)
{
    Object obj;
    timpani_evt_slot* sl = obj.Activate(0, kName);
    ASSERT_NE(sl, nullptr);
    ScanLoop monitor(obj.shm.get());
    uint64_t flags = 0;

    for (int round = 0; round < kEndRaceRounds; ++round) {
        // Arrange: even rounds end on time, odd rounds end late
        const uint64_t t_arr = kT0 + (uint64_t)round * kDeadlineNs;
        ASSERT_EQ(timpani_evt_shm_post(sl, t_arr, 0, nullptr, 0, nullptr), 0);
        uint32_t word = 0;
        timpani_evt_job job{};
        timpani_evt_event ev{};
        ASSERT_EQ(timpani_evt_shm_take(sl, t_arr, &word, &job, &ev),
                  TIMPANI_EVT_TAKE_OK);
        FakeClock end_clock{job.t_dl_ns + (uint64_t)(round & 1)};
        const uint64_t before = Ld(sl->cnt.missed);

        // Act: the monitor sees the Job late from now on
        monitor.now = job.t_dl_ns + 1;
        for (volatile int spin = 0; spin < round % kSpinSpread;
             spin = spin + 1) {
        }
        ASSERT_EQ(timpani_evt_shm_end(sl, &job, TIMPANI_EVT_COMPLETED,
                                      FakeClock::Read, &end_clock),
                  0);
        monitor.WaitQuiet();

        // Assert: the record is terminal, so nothing changes it any more
        const uint64_t w = WordOf(sl, job.seq);
        const uint64_t added = Ld(sl->cnt.missed) - before;
        ASSERT_EQ(timpani_evt_w_state(w), TIMPANI_EVT_ST_COMPLETED);
        ASSERT_EQ(added, timpani_evt_w_missed(w) ? 1u : 0u) << round;
        if (round & 1) {
            ASSERT_EQ(added, 1u) << round;
        }
        flags += added;
    }
    monitor.Join();
    EXPECT_EQ(Ld(sl->cnt.missed), flags);
    EXPECT_LE(monitor.marks(), flags);
    RecordProperty("misses", (int)flags);
    RecordProperty("marked_by_scan", (int)monitor.marks());
}

// ---- thread wrapper ----

TEST(DeadlineMonitorTest, StartedMonitorMarksALateRecordWithinAFewPeriods)
{
    // Arrange: an Event that arrived two deadlines ago
    Object obj;
    timpani_evt_slot* sl = obj.Activate(0, kName);
    ASSERT_NE(sl, nullptr);
    const uint64_t now = MonoNow();
    ASSERT_GT(now, 2 * kDeadlineNs);
    ASSERT_EQ(timpani_evt_shm_post(sl, now, now - 2 * kDeadlineNs, nullptr, 0,
                                   nullptr),
              0);
    DeadlineMonitor monitor(obj.shm.get(), kTestPeriodNs,
                            DeadlineMonitor::NO_RT_PRIORITY);

    // Act
    ASSERT_TRUE(monitor.start());
    for (int i = 0; i < kPollLimit && Ld(sl->cnt.missed) == 0; ++i)
        std::this_thread::sleep_for(kPollStep);
    monitor.stop();

    // Assert
    EXPECT_EQ(Ld(sl->cnt.missed), 1u);
    EXPECT_EQ(monitor.marked_total(), 1u);
    EXPECT_GT(monitor.scans(), 0u);
}

TEST(DeadlineMonitorTest, KeepsScanningAndMarksAnEventThatTurnsLateLater)
{
    // Arrange: the monitor runs before the Event even arrives
    Object obj;
    timpani_evt_slot* sl = obj.Activate(0, kName);
    ASSERT_NE(sl, nullptr);
    DeadlineMonitor monitor(obj.shm.get(), kTestPeriodNs,
                            DeadlineMonitor::NO_RT_PRIORITY);
    ASSERT_TRUE(monitor.start());
    std::this_thread::sleep_for(std::chrono::milliseconds(5));
    const uint64_t now = MonoNow();

    // Act: an on-time Event that is late only D after now
    ASSERT_EQ(timpani_evt_shm_post(sl, now, 0, nullptr, 0, nullptr), 0);
    const bool on_time_at_post = Ld(sl->cnt.missed) == 0;
    for (int i = 0; i < kPollLimit && Ld(sl->cnt.missed) == 0; ++i)
        std::this_thread::sleep_for(kPollStep);
    monitor.stop();

    // Assert
    EXPECT_TRUE(on_time_at_post);
    EXPECT_EQ(Ld(sl->cnt.missed), 1u);
    EXPECT_GT(monitor.scans(), 1u);
}

TEST(DeadlineMonitorTest, StartRejectsANullObjectAndAZeroPeriod)
{
    // Arrange
    Object obj;
    DeadlineMonitor no_object(nullptr, kTestPeriodNs);
    DeadlineMonitor no_period(obj.shm.get(), 0);

    // Act + Assert
    EXPECT_FALSE(no_object.start());
    EXPECT_FALSE(no_period.start());
}

TEST(DeadlineMonitorTest, StartTwiceIsRefusedAndStopIsSafeTwice)
{
    // Arrange
    Object obj;
    DeadlineMonitor monitor(obj.shm.get(), kTestPeriodNs,
                            DeadlineMonitor::NO_RT_PRIORITY);

    // Act + Assert
    monitor.stop();  // never started
    ASSERT_TRUE(monitor.start());
    EXPECT_FALSE(monitor.start());
    monitor.stop();
    monitor.stop();
    const uint64_t scans = monitor.scans();
    std::this_thread::sleep_for(std::chrono::milliseconds(5));
    EXPECT_EQ(monitor.scans(), scans);
    EXPECT_TRUE(monitor.start());  // restartable after stop
    monitor.stop();
}

TEST(DeadlineMonitorTest, RefusedRtPriorityStillScans)
{
    // Arrange: an impossible SCHED_FIFO priority is refused and logged
    Object obj;
    DeadlineMonitor monitor(obj.shm.get(), kTestPeriodNs, 1000);

    // Act
    ASSERT_TRUE(monitor.start());
    for (int i = 0; i < kPollLimit && monitor.scans() == 0; ++i)
        std::this_thread::sleep_for(kPollStep);
    monitor.stop();

    // Assert
    EXPECT_GT(monitor.scans(), 0u);
}

// ---- monitor thread against the library's done ----

// Worker thread body: takes each Job through the library and ends it close
// to its deadline, so that the end and the monitor race for MISSED.
void RunLibraryWorker(std::atomic<int>* done_rc_errors)
{
    SetThreadName(kWorker);
    timpani_evt_init();
    for (int i = 0; i < kLibRaceRounds; ++i) {
        timpani_evt_event ev{};
        if (timpani_evt_wait(&ev) != 0) return;
        while (MonoNow() < ev.t_deadline_ns - (uint64_t)(i % 3) * 1000) {
        }
        if (timpani_evt_done(TIMPANI_EVT_COMPLETED) != 0) ++*done_rc_errors;
    }
}

// Posts one Event at a time and waits for its end; returns the MISSED flags.
uint64_t PostEachAndCountFlags(timpani_evt_slot* sl)
{
    timpani_evt_init();
    const timpani_evt_t h = timpani_evt_open(kWorker);
    EXPECT_GE(h, 0);
    if (h < 0) return 0;
    uint64_t flags = 0;
    for (int i = 0; i < kLibRaceRounds; ++i) {
        timpani_evt_id id{};
        while (timpani_evt_post(h, 0, nullptr, 0, &id) != 0)
            std::this_thread::yield();
        while (Ld(sl->cnt.completed) < (uint64_t)i + 1)
            std::this_thread::yield();
        flags += timpani_evt_w_missed(WordOf(sl, id.seq)) ? 1u : 0u;
    }
    return flags;
}

TEST(DeadlineMonitorTest, LibraryDoneRacingWithTheMonitorCountsOneMissPerJob)
{
    // Arrange: owner object, a worker that ends each Job near its deadline
    shm_unlink(TIMPANI_EVT_SHM_PATH);
    EvtShmOwner owner(TIMPANI_EVT_SHM_PATH);
    uint32_t idx = 0;
    ASSERT_EQ(owner.create(), EvtShmStatus::OK);
    ASSERT_EQ(owner.pin(kWorker, &idx), EvtShmStatus::OK);
    ASSERT_EQ(owner.activate(kWorker, kLibRaceDeadlineUs, 0, 1, nullptr),
              EvtShmStatus::OK);
    timpani_evt_slot* sl = &owner.object()->slots[idx];
    std::atomic<int> done_rc_errors{0};
    std::thread worker(RunLibraryWorker, &done_rc_errors);
    std::atomic<bool> stop{false};
    uint64_t scan_marks = 0;
    std::thread monitor([&] {
        while (!stop.load())
            scan_marks += deadline_scan(owner.object(), MonoNow());
    });

    // Act: one Event at a time; check each Job once it is completed
    const uint64_t flags = PostEachAndCountFlags(sl);
    worker.join();
    stop = true;
    monitor.join();

    // Assert
    EXPECT_EQ(done_rc_errors.load(), 0);
    EXPECT_EQ(Ld(sl->cnt.completed), (uint64_t)kLibRaceRounds);
    EXPECT_EQ(Ld(sl->cnt.missed), flags);
    EXPECT_LE(scan_marks, flags);
    RecordProperty("misses", (int)flags);
    RecordProperty("marked_by_scan", (int)scan_marks);
    owner.destroy();
}

}  // namespace
