// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Feature 008 P1: EvtRuntime, the daemon wiring of the Event object (owner,
// fault poller). Since feature 013 P1 the DeadlineMonitor is outside; a test
// that needs a miss runs one with an EvtDeadlineSource (MonitoredRuntime).
// Runs on a real mapping under the library's test object name
// TIMPANI_EVT_SHM_PATH; Events are posted through libtimpani_evt as an
// application would.

#include <gtest/gtest.h>
#include <pthread.h>
#include <sys/mman.h>

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <future>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

#include "../../sample-apps/src/timpani_evt.h"
#include "deadline_monitor.h"
#include "dmiss_report_gate.h"
#include "evt_deadline_source.h"
#include "evt_runtime.h"
#include "timpani_evt_test_util.h"

#ifndef TIMPANI_EVT_SHM_PATH
#error "build the test with the library's TIMPANI_EVT_SHM_PATH"
#endif

namespace {

using evt_test::Ld;
using timpani::node::DeadlineMonitor;
using timpani::node::DmissReportGate;
using timpani::node::EvtBinding;
using timpani::node::EvtDeadlineSource;
using timpani::node::EvtFaultKind;
using timpani::node::EvtRuntime;
using timpani::node::EvtRuntimeConfig;
using timpani::node::EvtRuntimeReport;

constexpr char kTask[] = "evt_rt";
constexpr char kOther[] = "evt_rt2";
constexpr char kWorkload[] = "wl_evt";
constexpr char kOtherWorkload[] = "wl_other";
constexpr uint64_t kWorkloadHash = 0x1111;
constexpr uint64_t kOtherWorkloadHash = 0x3333;
constexpr uint64_t kTaskHash = 0x2222;
constexpr uint32_t kDeadlineUs = 5000;
constexpr uint32_t kPeriodUs = 18000;
constexpr uint32_t kShortDeadlineUs = 1000;    // misses within a few scans
constexpr uint32_t kLongDeadlineUs = 1000000;  // no miss during a test
constexpr uint32_t kMitWindowUs = 50000;       // all posts in one window
constexpr int32_t kWorker = 4242;
constexpr uint64_t kScanNs = 200000;   // 0.2 ms
constexpr uint64_t kPollNs = 5000000;  // 5 ms
constexpr auto kReportWait = std::chrono::seconds(2);
constexpr auto kQuietWait = std::chrono::milliseconds(100);   // 20 polls
constexpr auto kWindowWait = std::chrono::milliseconds(200);  // 4 windows

// Collects the reports of the runtime's callback.
struct Reports {
    std::mutex mu;
    std::condition_variable cv;
    std::vector<EvtRuntimeReport> items;

    void Add(const EvtRuntimeReport& r)
    {
        std::lock_guard<std::mutex> lock(mu);
        items.push_back(r);
        cv.notify_all();
    }

    // Waits until a report of @kind arrived; returns it (count 0 if none).
    EvtRuntimeReport WaitFor(EvtFaultKind kind, std::chrono::milliseconds limit)
    {
        std::unique_lock<std::mutex> lock(mu);
        EvtRuntimeReport found;
        cv.wait_for(lock, limit, [&] {
            for (const auto& r : items)
                if (r.kind == kind) {
                    found = r;
                    return true;
                }
            return false;
        });
        return found;
    }

    size_t CountOf(EvtFaultKind kind)
    {
        std::lock_guard<std::mutex> lock(mu);
        return CountLocked(kind);
    }

    // Waits until @n reports of @kind arrived; returns the last of them
    // (count 0 if fewer arrived).
    EvtRuntimeReport WaitForNth(EvtFaultKind kind, size_t n,
                                std::chrono::milliseconds limit)
    {
        std::unique_lock<std::mutex> lock(mu);
        if (!cv.wait_for(lock, limit, [&] { return CountLocked(kind) >= n; }))
            return EvtRuntimeReport();
        size_t seen = 0;
        for (const auto& r : items)
            if (r.kind == kind && ++seen == n) return r;
        return EvtRuntimeReport();
    }

  private:
    size_t CountLocked(EvtFaultKind kind) const
    {
        size_t n = 0;
        for (const auto& r : items) n += r.kind == kind ? 1u : 0u;
        return n;
    }
};

EvtRuntimeConfig TestConfig(std::vector<std::string>* logs = nullptr)
{
    EvtRuntimeConfig c;
    c.shm_name = TIMPANI_EVT_SHM_PATH;
    c.poll_period_ns = kPollNs;
    c.log = [logs](const std::string& line) {
        static std::mutex mu;  // the poller and the test thread both log
        std::lock_guard<std::mutex> lock(mu);
        if (logs) logs->push_back(line);
    };
    return c;
}

EvtBinding Binding(const std::string& task = kTask,
                   uint32_t deadline_us = kDeadlineUs,
                   uint32_t period_us = kPeriodUs, uint32_t limit = 0,
                   const std::string& workload = kWorkload)
{
    EvtBinding b;
    b.task_name = task;
    b.workload_id = workload;
    b.workload_id_hash = kWorkloadHash;
    b.task_id_hash = kTaskHash;
    b.deadline_us = deadline_us;
    b.period_us = period_us;
    b.current_limit = limit;
    b.worker_id = kWorker;
    return b;
}

const timpani_evt_slot* SlotNamed(const EvtRuntime& rt, const char* name)
{
    const timpani_evt_shm* shm = rt.object();
    if (shm == nullptr) return nullptr;
    for (const auto& sl : shm->slots)
        if (std::string(sl.name, strnlen(sl.name, sizeof sl.name)) == name)
            return &sl;
    return nullptr;
}

uint32_t BindGenOf(const timpani_evt_slot* sl)
{
    return static_cast<uint32_t>(Ld(sl->gen) & 0xFFFFFFFFu);
}

// Runs a runtime and a monitor in the order of the daemon (LLD-013 §7):
// object, monitor, poller; stop in the reverse order, so that the monitor
// never scans an unmapped object.
class MonitoredRuntime
{
  public:
    explicit MonitoredRuntime(EvtRuntime& rt) : rt_(rt) {}
    ~MonitoredRuntime() { Stop(); }

    bool Start()
    {
        if (!rt_.create_object()) return false;
        source_.reset(new EvtDeadlineSource(rt_.scan_object()));
        monitor_.reset(new DeadlineMonitor({source_.get()}, kScanNs,
                                           DeadlineMonitor::NO_RT_PRIORITY));
        return monitor_->start() && rt_.start_poller();
    }
    void Stop()
    {
        if (!monitor_) return;
        rt_.stop_poller();
        monitor_.reset();
        rt_.remove_object();
    }

  private:
    EvtRuntime& rt_;
    std::unique_ptr<EvtDeadlineSource> source_;
    std::unique_ptr<DeadlineMonitor> monitor_;
};

// Starts a runtime with one bound source; the fixture of most tests.
class EvtRuntimeTest : public ::testing::Test
{
  protected:
    void SetUp() override { shm_unlink(TIMPANI_EVT_SHM_PATH); }
    void TearDown() override { shm_unlink(TIMPANI_EVT_SHM_PATH); }

    void StartWith(const EvtBinding& b)
    {
        ASSERT_TRUE(rt.start());
        ApplyTableWith(b);
    }

    // The same with a deadline monitor: Jobs that turn late are marked.
    void StartMonitoredWith(const EvtBinding& b)
    {
        ASSERT_TRUE(monitored.Start());
        ApplyTableWith(b);
    }

    void ApplyTableWith(const EvtBinding& b)
    {
        rt.begin_table({b.task_name});
        ASSERT_TRUE(rt.bind_source(b));
        EXPECT_TRUE(rt.finish_table().empty());
        timpani_evt_init();  // map the new object, as an app restart would
    }

    // Posts @n Events back to back through the library.
    void Post(const char* task, int n)
    {
        const timpani_evt_t h = timpani_evt_open(task);
        ASSERT_GE(h, 0);
        for (int i = 0; i < n; ++i) {
            timpani_evt_id id{};
            ASSERT_EQ(timpani_evt_post(h, 0, nullptr, 0, &id), 0);
        }
    }

    // The report callback of the fixture: records the report and answers
    // whether it was sent, as the daemon's callback does. The answer is
    // read first, so a test that waits for the report and then changes
    // send_ok does not change the answer of this report.
    bool Receive(const EvtRuntimeReport& r)
    {
        const bool sent = send_ok.load();
        reports.Add(r);
        return sent;
    }

    // Waits until the monitor marked @n Jobs of @task late.
    static bool WaitForMissedIn(const EvtRuntime& runtime, const char* task,
                                uint64_t n)
    {
        const auto end = std::chrono::steady_clock::now() + kReportWait;
        while (std::chrono::steady_clock::now() < end) {
            const timpani_evt_slot* sl = SlotNamed(runtime, task);
            if (sl != nullptr && Ld(sl->cnt.missed) >= n) return true;
            std::this_thread::sleep_for(std::chrono::milliseconds(1));
        }
        return false;
    }

    Reports reports;
    std::atomic<bool> send_ok{true};  // false: the report cannot be sent
    std::vector<std::string> logs;
    EvtRuntime rt{[this](const EvtRuntimeReport& r) { return Receive(r); },
                  TestConfig(&logs)};
    MonitoredRuntime monitored{rt};  // after rt: it stops first
};

// ---- table apply ----

TEST_F(EvtRuntimeTest, BeginTableReturnsTheNamesThatGotNoSlot)
{
    // Arrange: one name more than the object has slots
    ASSERT_TRUE(rt.start());
    std::vector<std::string> names;
    for (uint32_t i = 0; i <= TIMPANI_EVT_SLOTS; ++i)
        names.push_back("l2_" + std::to_string(i));

    // Act
    const std::vector<std::string> unpinned = rt.begin_table(names);

    // Assert: only the name past the last slot is reported
    ASSERT_EQ(unpinned.size(), 1u);
    EXPECT_EQ(unpinned[0], names.back());
    EXPECT_NE(SlotNamed(rt, names.front().c_str()), nullptr);
    EXPECT_EQ(SlotNamed(rt, names.back().c_str()), nullptr);
}

TEST_F(EvtRuntimeTest, BeginTableReportsNothingWhenThereIsNoObject)
{
    // Arrange: the runtime was never started, so it holds no object

    // Act
    const std::vector<std::string> unpinned = rt.begin_table({kTask});

    // Assert: no object is not a slot shortage of this table
    EXPECT_TRUE(unpinned.empty());
}

TEST_F(EvtRuntimeTest, TableWithOneCbsEntryPinsThenActivatesTheSlot)
{
    // Arrange
    ASSERT_TRUE(rt.start());

    // Act: pin at the start of the apply
    rt.begin_table({kTask});
    const timpani_evt_slot* sl = SlotNamed(rt, kTask);

    // Assert: pinned, not active before the worker is bound
    ASSERT_NE(sl, nullptr);
    EXPECT_EQ(Ld(sl->active), 0u);
    EXPECT_FALSE(rt.is_active(kTask));

    // Act: the worker was switched to SCHED_EXT
    ASSERT_TRUE(rt.bind_source(Binding()));
    const std::vector<std::string> removed = rt.finish_table();

    // Assert: active with D, MIT = period and a fresh generation
    EXPECT_TRUE(removed.empty());
    EXPECT_EQ(Ld(sl->active), 1u);
    EXPECT_EQ(Ld(sl->deadline_us), kDeadlineUs);
    EXPECT_EQ(Ld(sl->mit_us), kPeriodUs);
    EXPECT_EQ(BindGenOf(sl), 1u);
    EXPECT_TRUE(rt.is_active(kTask));
}

TEST_F(EvtRuntimeTest, SecondTableWithoutTheEntryDeactivatesTheSource)
{
    // Arrange
    StartWith(Binding());
    const timpani_evt_slot* sl = SlotNamed(rt, kTask);
    ASSERT_NE(sl, nullptr);

    // Act
    rt.begin_table({});
    const std::vector<std::string> removed = rt.finish_table();

    // Assert: inactive, and an application's post is refused
    ASSERT_EQ(removed.size(), 1u);
    EXPECT_EQ(removed[0], kTask);
    EXPECT_EQ(Ld(sl->active), 0u);
    EXPECT_FALSE(rt.is_active(kTask));
    const timpani_evt_t h = timpani_evt_open(kTask);
    ASSERT_GE(h, 0);
    EXPECT_EQ(timpani_evt_post(h, 0, nullptr, 0, nullptr),
              TIMPANI_EVT_E_INACTIVE);
}

TEST_F(EvtRuntimeTest, SourceRemovedByATableIsActivatedAgainWhenItReturns)
{
    // Arrange: removed by a table without it
    StartWith(Binding());
    const timpani_evt_slot* sl = SlotNamed(rt, kTask);
    ASSERT_NE(sl, nullptr);
    rt.begin_table({});
    ASSERT_EQ(rt.finish_table().size(), 1u);

    // Act: the same entry, parameters and worker come back
    rt.begin_table({kTask});
    const bool bound = rt.bind_source(Binding());
    rt.finish_table();

    // Assert: a fresh activation, not a retained one
    EXPECT_TRUE(bound);
    EXPECT_TRUE(rt.is_active(kTask));
    EXPECT_EQ(Ld(sl->active), 1u);
    EXPECT_EQ(BindGenOf(sl), 2u);
}

TEST_F(EvtRuntimeTest, SourceStoppedByRecoveryIsActivatedAgainWhenItReturns)
{
    // Arrange: removed by Recovery STOP of its workload
    StartWith(Binding());
    const timpani_evt_slot* sl = SlotNamed(rt, kTask);
    ASSERT_NE(sl, nullptr);
    ASSERT_EQ(rt.remove_workload(kWorkload).size(), 1u);

    // Act
    rt.begin_table({kTask});
    const bool bound = rt.bind_source(Binding());
    rt.finish_table();

    // Assert
    EXPECT_TRUE(bound);
    EXPECT_TRUE(rt.is_active(kTask));
    EXPECT_EQ(Ld(sl->active), 1u);
    EXPECT_EQ(BindGenOf(sl), 2u);
}

// Worker thread named as the source: takes one Event, signals, then ends it
// once allowed to.
void TakeOneThenEnd(std::promise<void>* taken, std::future<void> may_end,
                    int* done_rc)
{
#ifdef __APPLE__
    pthread_setname_np(kTask);
#else
    pthread_setname_np(pthread_self(), kTask);
#endif
    timpani_evt_init();
    timpani_evt_event ev{};
    const int wait_rc = timpani_evt_wait(&ev);
    taken->set_value();
    if (wait_rc != 0) {
        *done_rc = wait_rc;
        return;
    }
    may_end.wait();
    *done_rc = timpani_evt_done(TIMPANI_EVT_COMPLETED);
}

TEST_F(EvtRuntimeTest, RemovalLetsTheRunningJobOfALiveWorkerFinish)
{
    // Arrange: one Event taken by the worker
    StartWith(Binding(kTask, kLongDeadlineUs));
    const timpani_evt_slot* sl = SlotNamed(rt, kTask);
    ASSERT_NE(sl, nullptr);
    Post(kTask, 1);
    std::promise<void> taken;
    std::promise<void> may_end;
    int done_rc = -100;
    std::thread worker(TakeOneThenEnd, &taken, may_end.get_future(), &done_rc);
    taken.get_future().wait();

    // Act: the entry leaves the table while the Job runs
    rt.begin_table({});
    rt.finish_table();
    may_end.set_value();
    worker.join();

    // Assert: KEEP_RUNNING (LLD §5.6 protocol 5): not abandoned, done works
    EXPECT_EQ(Ld(sl->active), 0u);
    EXPECT_EQ(done_rc, 0);
    EXPECT_EQ(Ld(sl->cnt.abandoned), 0u);
    EXPECT_EQ(Ld(sl->cnt.completed), 1u);
}

TEST_F(EvtRuntimeTest, EntryKeptButNotBoundAgainIsDeactivated)
{
    // Arrange: the worker is not found or not switched in the next apply
    StartWith(Binding());

    // Act
    rt.begin_table({kTask});
    const std::vector<std::string> removed = rt.finish_table();

    // Assert
    ASSERT_EQ(removed.size(), 1u);
    EXPECT_FALSE(rt.is_active(kTask));
}

TEST_F(EvtRuntimeTest, RetainedSourceWithSameParametersKeepsItsGeneration)
{
    // Arrange
    StartWith(Binding());
    const timpani_evt_slot* sl = SlotNamed(rt, kTask);
    ASSERT_NE(sl, nullptr);
    Post(kTask, 1);

    // Act: the same entry and worker again
    rt.begin_table({kTask});
    ASSERT_TRUE(rt.bind_source(Binding()));
    EXPECT_TRUE(rt.finish_table().empty());

    // Assert: no re-activation, the queued Event is not cancelled
    EXPECT_EQ(BindGenOf(sl), 1u);
    EXPECT_EQ(Ld(sl->cnt.cancelled), 0u);
    EXPECT_TRUE(rt.is_active(kTask));
}

TEST_F(EvtRuntimeTest, ChangedDeadlineActivatesWithAFreshGeneration)
{
    // Arrange
    StartWith(Binding());
    const timpani_evt_slot* sl = SlotNamed(rt, kTask);
    ASSERT_NE(sl, nullptr);

    // Act
    rt.begin_table({kTask});
    ASSERT_TRUE(rt.bind_source(Binding(kTask, kDeadlineUs * 2)));
    rt.finish_table();

    // Assert
    EXPECT_EQ(BindGenOf(sl), 2u);
    EXPECT_EQ(Ld(sl->deadline_us), kDeadlineUs * 2);
}

TEST_F(EvtRuntimeTest, NewWorkerOfTheSameNameActivatesWithAFreshGeneration)
{
    // Arrange
    StartWith(Binding());
    const timpani_evt_slot* sl = SlotNamed(rt, kTask);
    ASSERT_NE(sl, nullptr);
    EvtBinding restarted = Binding();
    restarted.worker_id = kWorker + 1;

    // Act
    rt.begin_table({kTask});
    ASSERT_TRUE(rt.bind_source(restarted));
    rt.finish_table();

    // Assert
    EXPECT_EQ(BindGenOf(sl), 2u);
}

TEST_F(EvtRuntimeTest, RecoveryStopDeactivatesOnlyTheSourcesOfItsWorkload)
{
    // Arrange: two sources of two workloads
    ASSERT_TRUE(rt.start());
    rt.begin_table({kTask, kOther});
    ASSERT_TRUE(rt.bind_source(Binding()));
    ASSERT_TRUE(rt.bind_source(
        Binding(kOther, kDeadlineUs, kPeriodUs, 0, kOtherWorkload)));
    rt.finish_table();

    // Act
    const std::vector<std::string> removed = rt.remove_workload(kWorkload);

    // Assert
    ASSERT_EQ(removed.size(), 1u);
    EXPECT_EQ(removed[0], kTask);
    EXPECT_FALSE(rt.is_active(kTask));
    EXPECT_TRUE(rt.is_active(kOther));
    const timpani_evt_slot* sl = SlotNamed(rt, kTask);
    ASSERT_NE(sl, nullptr);
    EXPECT_EQ(Ld(sl->active), 0u);
}

TEST_F(EvtRuntimeTest, BindingWithoutDeadlineStaysInactive)
{
    // Arrange
    ASSERT_TRUE(rt.start());
    rt.begin_table({kTask});

    // Act
    const bool bound = rt.bind_source(Binding(kTask, 0));

    // Assert
    EXPECT_FALSE(bound);
    EXPECT_FALSE(rt.is_active(kTask));
    EXPECT_FALSE(logs.empty());
}

TEST_F(EvtRuntimeTest, StopRemovesTheObjectAndIsSafeTwice)
{
    // Arrange
    StartWith(Binding());

    // Act
    rt.stop();
    rt.stop();

    // Assert
    EXPECT_FALSE(rt.available());
    EXPECT_EQ(rt.object(), nullptr);
    EXPECT_FALSE(rt.is_active(kTask));
    EXPECT_LT(shm_unlink(TIMPANI_EVT_SHM_PATH), 0);  // already unlinked
}

// ---- object cannot be created ----

TEST(EvtRuntimeNoObjectTest, FailedCreateLeavesTheRuntimeUsable)
{
    // Arrange: a name the owner refuses
    std::vector<std::string> logs;
    EvtRuntimeConfig config = TestConfig(&logs);
    config.shm_name = "no_leading_slash";
    int reports = 0;
    EvtRuntime rt(
        [&reports](const EvtRuntimeReport&) {
            ++reports;
            return true;
        },
        config);

    // Act
    const bool started = rt.start();
    rt.begin_table({kTask});
    const bool bound = rt.bind_source(Binding());
    const std::vector<std::string> removed = rt.finish_table();
    const std::vector<std::string> stopped = rt.remove_workload(kWorkload);
    rt.stop();

    // Assert: refused and logged, every source inactive, nothing reported
    EXPECT_FALSE(started);
    EXPECT_FALSE(rt.available());
    EXPECT_EQ(rt.object(), nullptr);
    EXPECT_FALSE(bound);
    EXPECT_FALSE(rt.is_active(kTask));
    EXPECT_TRUE(removed.empty());
    EXPECT_TRUE(stopped.empty());
    EXPECT_EQ(reports, 0);
    EXPECT_FALSE(logs.empty());
}

TEST(EvtRuntimeNoObjectTest, PollerWithoutAnObjectIsRefused)
{
    // Arrange: the object step was not done
    std::vector<std::string> logs;
    EvtRuntime rt([](const EvtRuntimeReport&) { return true; },
                  TestConfig(&logs));

    // Act
    const bool started = rt.start_poller();
    rt.stop_poller();
    rt.remove_object();

    // Assert
    EXPECT_FALSE(started);
    EXPECT_EQ(rt.scan_object(), nullptr);
    EXPECT_FALSE(rt.available());
    EXPECT_FALSE(logs.empty());
}

TEST(EvtRuntimeNoObjectTest, PollerThatCannotStartLeavesNoObjectAfterStart)
{
    // Arrange: a zero poll period, which the poller refuses
    shm_unlink(TIMPANI_EVT_SHM_PATH);
    std::vector<std::string> logs;
    EvtRuntimeConfig config = TestConfig(&logs);
    config.poll_period_ns = 0;
    EvtRuntime rt([](const EvtRuntimeReport&) { return true; }, config);

    // Act
    const bool started = rt.start();
    rt.begin_table({kTask});
    const bool bound = rt.bind_source(Binding());

    // Assert: no object is left whose faults nobody reports
    EXPECT_FALSE(started);
    EXPECT_FALSE(rt.available());
    EXPECT_EQ(rt.object(), nullptr);
    EXPECT_FALSE(bound);
    EXPECT_LT(shm_unlink(TIMPANI_EVT_SHM_PATH), 0);
    EXPECT_FALSE(logs.empty());
}

// ---- object step and poller step ----

TEST_F(EvtRuntimeTest, ObjectStepAndPollerStepCanBeCalledApart)
{
    // Act + Assert: with the object alone the runtime is not available yet
    ASSERT_TRUE(rt.create_object());
    EXPECT_NE(rt.scan_object(), nullptr);
    EXPECT_EQ(rt.scan_object(), rt.object());
    EXPECT_FALSE(rt.available());

    // Act + Assert: the poller step completes the start
    ASSERT_TRUE(rt.start_poller());
    EXPECT_TRUE(rt.available());
    rt.begin_table({kTask});
    EXPECT_TRUE(rt.bind_source(Binding()));
    rt.finish_table();

    // Act + Assert: the object outlives the poller, for a running monitor
    rt.stop_poller();
    rt.stop_poller();
    EXPECT_NE(rt.scan_object(), nullptr);
    EXPECT_FALSE(rt.available());

    // Act + Assert
    rt.remove_object();
    rt.remove_object();
    EXPECT_EQ(rt.scan_object(), nullptr);
    EXPECT_FALSE(rt.is_active(kTask));
    EXPECT_LT(shm_unlink(TIMPANI_EVT_SHM_PATH), 0);  // already unlinked
}

TEST_F(EvtRuntimeTest, FailedPollerStepKeepsTheObjectForTheCaller)
{
    // Arrange: a monitor may already scan the object
    EvtRuntimeConfig config = TestConfig(&logs);
    config.poll_period_ns = 0;
    EvtRuntime broken([](const EvtRuntimeReport&) { return true; }, config);
    ASSERT_TRUE(broken.create_object());

    // Act
    const bool started = broken.start_poller();

    // Assert: only remove_object() unmaps it
    EXPECT_FALSE(started);
    EXPECT_FALSE(broken.available());
    EXPECT_NE(broken.scan_object(), nullptr);
}

TEST_F(EvtRuntimeTest, SecondPollerStepIsRefusedAndTheFirstPollerRunsOn)
{
    // Arrange
    StartMonitoredWith(Binding(kTask, kShortDeadlineUs, kPeriodUs, 1));

    // Act
    const bool again = rt.start_poller();
    Post(kTask, 2);

    // Assert
    EXPECT_FALSE(again);
    EXPECT_TRUE(rt.available());
    EXPECT_EQ(reports.WaitFor(EvtFaultKind::DMISS, kReportWait).count, 2u);
}

// ---- reports ----

TEST_F(EvtRuntimeTest, MissesAboveTheLimitComeOutAsOneDmissReport)
{
    // Arrange: limit 1, D = 1 ms, no worker takes the Events
    StartMonitoredWith(Binding(kTask, kShortDeadlineUs, kPeriodUs, 1));

    // Act: two Events turn late and the monitor marks them
    Post(kTask, 2);
    const EvtRuntimeReport r =
        reports.WaitFor(EvtFaultKind::DMISS, kReportWait);
    std::this_thread::sleep_for(kQuietWait);

    // Assert: count 2 (> limit) with the source's identity, once
    EXPECT_EQ(r.count, 2u);
    EXPECT_EQ(r.task_name, kTask);
    EXPECT_EQ(r.workload_id, kWorkload);
    EXPECT_EQ(r.workload_id_hash, kWorkloadHash);
    EXPECT_EQ(r.task_id_hash, kTaskHash);
    EXPECT_EQ(r.current_limit, 1u);
    EXPECT_EQ(reports.CountOf(EvtFaultKind::DMISS), 1u);
    const timpani_evt_slot* sl = SlotNamed(rt, kTask);
    ASSERT_NE(sl, nullptr);
    EXPECT_EQ(Ld(sl->cnt.missed), 2u);
}

TEST_F(EvtRuntimeTest, RetainedSourceTakesTheNewDmissLimit)
{
    // Arrange: bound with limit 5, then the same binding with limit 1
    StartMonitoredWith(Binding(kTask, kShortDeadlineUs, kPeriodUs, 5));
    rt.begin_table({kTask});
    ASSERT_TRUE(rt.bind_source(Binding(kTask, kShortDeadlineUs, kPeriodUs, 1)));
    rt.finish_table();

    // Act
    Post(kTask, 2);
    const EvtRuntimeReport r =
        reports.WaitFor(EvtFaultKind::DMISS, kReportWait);

    // Assert: 2 > the new limit 1
    EXPECT_EQ(r.count, 2u);
    EXPECT_EQ(r.current_limit, 1u);
}

TEST_F(EvtRuntimeTest, MissesAtTheLimitAreNotReported)
{
    // Arrange: limit 2
    StartMonitoredWith(Binding(kTask, kShortDeadlineUs, kPeriodUs, 2));

    // Act
    Post(kTask, 2);
    const EvtRuntimeReport r = reports.WaitFor(EvtFaultKind::DMISS, kQuietWait);

    // Assert: both counted, none reported
    EXPECT_EQ(r.count, 0u);
    const timpani_evt_slot* sl = SlotNamed(rt, kTask);
    ASSERT_NE(sl, nullptr);
    EXPECT_EQ(Ld(sl->cnt.missed), 2u);
    EXPECT_EQ(reports.CountOf(EvtFaultKind::DMISS), 0u);
}

TEST_F(EvtRuntimeTest, MitViolationsComeOutAsMitViolationWithTheirCount)
{
    // Arrange: MIT = period 50 ms, D long enough to never miss
    StartMonitoredWith(Binding(kTask, kLongDeadlineUs, kMitWindowUs, 1));

    // Act: three Events back to back, two of them violate the MIT
    Post(kTask, 3);
    const EvtRuntimeReport r =
        reports.WaitFor(EvtFaultKind::MIT_VIOLATION, kReportWait);

    // Assert: all accepted, one report with count 2
    EXPECT_EQ(r.count, 2u);
    EXPECT_EQ(r.task_name, kTask);
    EXPECT_EQ(r.workload_id, kWorkload);
    const timpani_evt_slot* sl = SlotNamed(rt, kTask);
    ASSERT_NE(sl, nullptr);
    EXPECT_EQ(Ld(sl->cnt.mit_viol), 2u);
    EXPECT_EQ(Ld(sl->cnt.accepted), 3u);
    EXPECT_EQ(reports.CountOf(EvtFaultKind::DMISS), 0u);
}

TEST_F(EvtRuntimeTest, RemovedSourceIsNoLongerReported)
{
    // Arrange: two MIT violations wait in an open 50 ms window
    StartMonitoredWith(Binding(kTask, kLongDeadlineUs, kMitWindowUs, 1));
    Post(kTask, 3);

    // Act: removed before the window closes
    rt.begin_table({});
    rt.finish_table();
    const EvtRuntimeReport r =
        reports.WaitFor(EvtFaultKind::MIT_VIOLATION, kWindowWait);

    // Assert: counted in the slot, never reported
    const timpani_evt_slot* sl = SlotNamed(rt, kTask);
    ASSERT_NE(sl, nullptr);
    EXPECT_EQ(Ld(sl->cnt.mit_viol), 2u);
    EXPECT_EQ(r.count, 0u);
    EXPECT_EQ(reports.CountOf(EvtFaultKind::MIT_VIOLATION), 0u);
}

// ---- a report that could not be sent ----

TEST_F(EvtRuntimeTest, UnsentDmissReportIsMadeAgainAtTheNextMiss)
{
    // Arrange: limit 1; the first report cannot be sent
    send_ok = false;
    StartMonitoredWith(Binding(kTask, kShortDeadlineUs, kPeriodUs, 1));
    Post(kTask, 2);
    const EvtRuntimeReport first =
        reports.WaitForNth(EvtFaultKind::DMISS, 1, kReportWait);

    // Act: the link is back and the source misses once more
    send_ok = true;
    Post(kTask, 1);
    ASSERT_TRUE(WaitForMissedIn(rt, kTask, 3));
    const EvtRuntimeReport second =
        reports.WaitForNth(EvtFaultKind::DMISS, 2, kReportWait);
    std::this_thread::sleep_for(kQuietWait);

    // Assert: the second report carries the whole count; then silence
    EXPECT_EQ(first.count, 2u);
    EXPECT_EQ(second.count, 3u);
    EXPECT_EQ(second.task_name, kTask);
    EXPECT_EQ(reports.CountOf(EvtFaultKind::DMISS), 2u);
}

TEST_F(EvtRuntimeTest, UnsentDmissReportIsNotRepeatedWithoutANewMiss)
{
    // Arrange
    send_ok = false;
    StartMonitoredWith(Binding(kTask, kShortDeadlineUs, kPeriodUs, 1));

    // Act: one report attempt, then 20 polls without a new miss
    Post(kTask, 2);
    reports.WaitForNth(EvtFaultKind::DMISS, 1, kReportWait);
    std::this_thread::sleep_for(kQuietWait);

    // Assert: the poll period is no retry timer
    EXPECT_EQ(reports.CountOf(EvtFaultKind::DMISS), 1u);
}

TEST_F(EvtRuntimeTest, SentDmissReportIsNotMadeAgainAtTheNextMiss)
{
    // Arrange: the report went out
    StartMonitoredWith(Binding(kTask, kShortDeadlineUs, kPeriodUs, 1));
    Post(kTask, 2);
    reports.WaitForNth(EvtFaultKind::DMISS, 1, kReportWait);

    // Act
    Post(kTask, 1);
    ASSERT_TRUE(WaitForMissedIn(rt, kTask, 3));
    std::this_thread::sleep_for(kQuietWait);

    // Assert
    EXPECT_EQ(reports.CountOf(EvtFaultKind::DMISS), 1u);
}

TEST_F(EvtRuntimeTest, UnsentMitViolationReportIsNotMadeAgain)
{
    // Arrange: MIT = period 50 ms, D long enough to never miss
    send_ok = false;
    StartMonitoredWith(Binding(kTask, kLongDeadlineUs, kMitWindowUs, 1));

    // Act: one window with two violations, then windows without any
    Post(kTask, 3);
    const EvtRuntimeReport r =
        reports.WaitFor(EvtFaultKind::MIT_VIOLATION, kReportWait);
    std::this_thread::sleep_for(kWindowWait);

    // Assert: only DMISS is given back; the next window reports for itself
    EXPECT_EQ(r.count, 2u);
    EXPECT_EQ(reports.CountOf(EvtFaultKind::MIT_VIOLATION), 1u);
}

TEST_F(EvtRuntimeTest, UnsentMitViolationReportLeavesASentDmissReportAlone)
{
    // Arrange: D = 1 ms, MIT = period 50 ms, limit 1. The DMISS report and
    // the MIT report of the first window went out; no window is open.
    StartMonitoredWith(Binding(kTask, kShortDeadlineUs, kMitWindowUs, 1));
    Post(kTask, 2);
    reports.WaitForNth(EvtFaultKind::DMISS, 1, kReportWait);
    reports.WaitForNth(EvtFaultKind::MIT_VIOLATION, 1, kReportWait);

    // Act: the MIT report of a second window cannot be sent; after it the
    // source misses once more
    send_ok = false;
    Post(kTask, 2);
    const EvtRuntimeReport unsent_mit =
        reports.WaitForNth(EvtFaultKind::MIT_VIOLATION, 2, kReportWait);
    Post(kTask, 1);
    ASSERT_TRUE(WaitForMissedIn(rt, kTask, 5));
    std::this_thread::sleep_for(kQuietWait);

    // Assert: only an unsent DMISS report is made again
    EXPECT_EQ(unsent_mit.count, 1u);
    EXPECT_EQ(reports.CountOf(EvtFaultKind::DMISS), 1u);
}

// ---- one DMISS report per workload (DmissReportGate) ----

// A source that misses within a few scans: D = 1 ms, DMISS limit 1.
EvtBinding MissingSource(const std::string& task, const std::string& workload,
                         uint64_t workload_hash)
{
    EvtBinding b = Binding(task, kShortDeadlineUs, kPeriodUs, 1, workload);
    b.workload_id_hash = workload_hash;
    return b;
}

// A runtime that asks a gate before it forwards a DMISS report.
class EvtRuntimeGateTest : public EvtRuntimeTest
{
  protected:
    EvtRuntimeConfig GatedConfig()
    {
        EvtRuntimeConfig c = TestConfig(&logs);
        c.dmiss_gate = &gate;
        return c;
    }

    void StartGated(const std::vector<EvtBinding>& bindings)
    {
        std::vector<std::string> names;
        for (const auto& b : bindings) names.push_back(b.task_name);
        ASSERT_TRUE(gated_monitored.Start());
        gated.begin_table(names);
        for (const auto& b : bindings) ASSERT_TRUE(gated.bind_source(b));
        EXPECT_TRUE(gated.finish_table().empty());
        timpani_evt_init();  // map the new object, as an app restart would
    }

    // Waits until the monitor marked @n Jobs of @task late.
    bool WaitForMissed(const char* task, uint64_t n)
    {
        return WaitForMissedIn(gated, task, n);
    }

    // Stops the runtime first: its threads write the log lines.
    bool LoggedAfterStop(const std::string& part)
    {
        gated_monitored.Stop();
        for (const auto& line : logs)
            if (line.find(part) != std::string::npos) return true;
        return false;
    }

    DmissReportGate gate;
    EvtRuntime gated{[this](const EvtRuntimeReport& r) { return Receive(r); },
                     GatedConfig()};
    MonitoredRuntime gated_monitored{gated};  // after gated: it stops first
};

TEST_F(EvtRuntimeGateTest, SecondSourceOfAReportedWorkloadIsNotReported)
{
    // Arrange: two sources of one workload, each with limit 1
    StartGated({MissingSource(kTask, kWorkload, kWorkloadHash),
                MissingSource(kOther, kWorkload, kWorkloadHash)});

    // Act: both pass their limit
    Post(kTask, 2);
    Post(kOther, 2);
    ASSERT_TRUE(WaitForMissed(kTask, 2));
    ASSERT_TRUE(WaitForMissed(kOther, 2));
    const EvtRuntimeReport r =
        reports.WaitFor(EvtFaultKind::DMISS, kReportWait);
    std::this_thread::sleep_for(kQuietWait);

    // Assert: one report for the workload; the other miss is only logged
    EXPECT_EQ(r.workload_id_hash, kWorkloadHash);
    EXPECT_EQ(reports.CountOf(EvtFaultKind::DMISS), 1u);
    EXPECT_TRUE(gate.is_reported(kWorkloadHash));
    EXPECT_TRUE(LoggedAfterStop("already reported"));
}

TEST_F(EvtRuntimeGateTest, SourcesOfDifferentWorkloadsAreReportedEach)
{
    // Arrange
    StartGated({MissingSource(kTask, kWorkload, kWorkloadHash),
                MissingSource(kOther, kOtherWorkload, kOtherWorkloadHash)});

    // Act
    Post(kTask, 2);
    Post(kOther, 2);
    ASSERT_TRUE(WaitForMissed(kTask, 2));
    ASSERT_TRUE(WaitForMissed(kOther, 2));
    reports.WaitFor(EvtFaultKind::DMISS, kReportWait);
    std::this_thread::sleep_for(kQuietWait);

    // Assert
    EXPECT_EQ(reports.CountOf(EvtFaultKind::DMISS), 2u);
    EXPECT_FALSE(LoggedAfterStop("already reported"));
}

TEST_F(EvtRuntimeGateTest, WorkloadReportedByTheTtPathIsNotReportedAgain)
{
    // Arrange: a TT task of the workload already reported its DMISS
    ASSERT_TRUE(gate.claim(kWorkloadHash));
    StartGated({MissingSource(kTask, kWorkload, kWorkloadHash)});

    // Act: the L2 source of the same workload passes its limit
    Post(kTask, 2);
    ASSERT_TRUE(WaitForMissed(kTask, 2));
    std::this_thread::sleep_for(kQuietWait);

    // Assert: counted on the node, not reported
    EXPECT_EQ(reports.CountOf(EvtFaultKind::DMISS), 0u);
    EXPECT_TRUE(LoggedAfterStop("already reported"));
}

TEST_F(EvtRuntimeGateTest, MitViolationOfAReportedWorkloadIsStillReported)
{
    // Arrange: the gate is for DMISS only
    ASSERT_TRUE(gate.claim(kWorkloadHash));
    StartGated({Binding(kTask, kLongDeadlineUs, kMitWindowUs, 1)});

    // Act: three Events back to back, two of them violate the MIT
    Post(kTask, 3);
    const EvtRuntimeReport r =
        reports.WaitFor(EvtFaultKind::MIT_VIOLATION, kReportWait);

    // Assert
    EXPECT_EQ(r.count, 2u);
    EXPECT_EQ(r.task_name, kTask);
}

// ---- a DMISS report that could not be sent gives the workload back ----

TEST_F(EvtRuntimeGateTest, UnsentDmissReportGivesTheWorkloadBack)
{
    // Arrange
    send_ok = false;
    StartGated({MissingSource(kTask, kWorkload, kWorkloadHash)});

    // Act: the source passes its limit, the report cannot be sent
    Post(kTask, 2);
    const EvtRuntimeReport r =
        reports.WaitForNth(EvtFaultKind::DMISS, 1, kReportWait);
    std::this_thread::sleep_for(kQuietWait);

    // Assert: tried once, and the workload is open for the next miss
    EXPECT_EQ(r.count, 2u);
    EXPECT_EQ(reports.CountOf(EvtFaultKind::DMISS), 1u);
    EXPECT_FALSE(gate.is_reported(kWorkloadHash));
}

TEST_F(EvtRuntimeGateTest, WorkloadGivenBackIsReportedAtTheNextMiss)
{
    // Arrange: the first report could not be sent
    send_ok = false;
    StartGated({MissingSource(kTask, kWorkload, kWorkloadHash)});
    Post(kTask, 2);
    reports.WaitForNth(EvtFaultKind::DMISS, 1, kReportWait);

    // Act: the link is back; the source misses again, twice
    send_ok = true;
    Post(kTask, 1);
    const EvtRuntimeReport second =
        reports.WaitForNth(EvtFaultKind::DMISS, 2, kReportWait);
    Post(kTask, 1);
    ASSERT_TRUE(WaitForMissed(kTask, 4));
    std::this_thread::sleep_for(kQuietWait);

    // Assert: reported once more, then the workload stays reported
    EXPECT_EQ(second.count, 3u);
    EXPECT_EQ(second.workload_id_hash, kWorkloadHash);
    EXPECT_EQ(reports.CountOf(EvtFaultKind::DMISS), 2u);
    EXPECT_TRUE(gate.is_reported(kWorkloadHash));
}

TEST_F(EvtRuntimeGateTest, WorkloadGivenBackAndTakenByTheTtPathIsLoggedOnly)
{
    // Arrange: the L2 report could not be sent
    send_ok = false;
    StartGated({MissingSource(kTask, kWorkload, kWorkloadHash)});
    Post(kTask, 2);
    reports.WaitForNth(EvtFaultKind::DMISS, 1, kReportWait);
    std::this_thread::sleep_for(kQuietWait);

    // Act: a TT task of the workload reports it; then the source misses
    send_ok = true;
    ASSERT_TRUE(gate.claim(kWorkloadHash));
    Post(kTask, 1);
    ASSERT_TRUE(WaitForMissed(kTask, 3));
    std::this_thread::sleep_for(kQuietWait);

    // Assert: one report of the workload went out (the TT one), not two
    EXPECT_EQ(reports.CountOf(EvtFaultKind::DMISS), 1u);
    EXPECT_TRUE(gate.is_reported(kWorkloadHash));
    EXPECT_TRUE(LoggedAfterStop("already reported a deadline miss"));
}

TEST_F(EvtRuntimeGateTest, UnsentReportOfOneWorkloadLeavesAnotherReported)
{
    // Arrange: the other workload was reported by its TT task
    send_ok = false;
    ASSERT_TRUE(gate.claim(kOtherWorkloadHash));
    StartGated({MissingSource(kTask, kWorkload, kWorkloadHash)});

    // Act
    Post(kTask, 2);
    reports.WaitForNth(EvtFaultKind::DMISS, 1, kReportWait);
    std::this_thread::sleep_for(kQuietWait);

    // Assert
    EXPECT_FALSE(gate.is_reported(kWorkloadHash));
    EXPECT_TRUE(gate.is_reported(kOtherWorkloadHash));
}

TEST_F(EvtRuntimeGateTest, SourceHeldBackByTheGateKeepsTheClaimOfTheOtherPath)
{
    // Arrange: a TT task reported the workload; sends would fail now
    send_ok = false;
    ASSERT_TRUE(gate.claim(kWorkloadHash));
    StartGated({MissingSource(kTask, kWorkload, kWorkloadHash)});

    // Act: the source passes its limit and is held back by the gate
    Post(kTask, 2);
    ASSERT_TRUE(WaitForMissed(kTask, 2));
    std::this_thread::sleep_for(kQuietWait);

    // Assert: nothing was sent for it, so nothing is given back
    EXPECT_EQ(reports.CountOf(EvtFaultKind::DMISS), 0u);
    EXPECT_TRUE(gate.is_reported(kWorkloadHash));
}

}  // namespace
