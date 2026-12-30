// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Feature 013 P1: DeadlineService, the start and stop rules of the deadline
// monitor and its reporters (LLD-013 §7), with the real monitor and reporter
// threads. The completion object and the Event object are real mappings under
// test names. The tests wait for a condition (scans done, a report received),
// not for a fixed time; only "nothing more comes" uses a short quiet time.
// The test program defines clock_gettime() itself, so that a test can make the
// TAI read of the monitor fail or take long. glibc before 2.34 needs -ldl.

#include <dlfcn.h>
#include <fcntl.h>
#include <gtest/gtest.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

#include <algorithm>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <cstdint>
#include <functional>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

#include "../../sample-apps/src/timpani_evt.h"
#include "../../sample-apps/src/timpani_ttjob_shm_proto.h"
#include "deadline_service.h"
#include "tt_monitor_test_util.h"

#ifndef TIMPANI_EVT_SHM_PATH
#error "build the test with the library's TIMPANI_EVT_SHM_PATH"
#endif

namespace {

using timpani::node::DeadlineMonitor;
using timpani::node::DeadlineService;
using timpani::node::DeadlineServiceConfig;
using timpani::node::DeadlineServiceStep;
using timpani::node::EvtBinding;
using timpani::node::EvtRuntime;
using timpani::node::EvtRuntimeConfig;
using timpani::node::EvtRuntimeReport;
using timpani::node::TtJobShmOwner;
using timpani::node::TtJobShmStatus;
using timpani::node::TtOwnerTable;
using timpani::node::TtReleaseLog;
using Step = DeadlineServiceStep;

constexpr char kJobShm[] = "/ttjob_svc_ut";
constexpr char kEvtTask[] = "evt_svc";
constexpr uint32_t kIdx = 3;
constexpr uint32_t kGen = 2;
constexpr uint64_t kScanNs = 200000;     // 0.2 ms
constexpr uint64_t kReportNs = 5000000;  // 5 ms
constexpr uint64_t kSecNs = 1000000000;
constexpr uint32_t kEvtDeadlineUs = 1000;
constexpr uint32_t kEvtPeriodUs = 18000;
constexpr auto kWaitLimit = std::chrono::seconds(5);
constexpr auto kQuietWait = std::chrono::milliseconds(50);  // 10 reports

#ifdef CLOCK_TAI
constexpr clockid_t kTaiClock = CLOCK_TAI;
#else
constexpr clockid_t kTaiClock = CLOCK_REALTIME;  // as the monitor on Darwin
#endif

constexpr auto kStall = std::chrono::nanoseconds(10 * kScanNs);

// Only the monitor reads kTaiClock while one of these is set.
std::atomic<bool> g_tai_read_fails{false};
std::atomic<bool> g_stall_next_tai_read{false};

}  // namespace

// glibc declares the function noexcept, Darwin does not.
#ifdef __THROW
#define CLOCK_GETTIME_THROW __THROW
#else
#define CLOCK_GETTIME_THROW
#endif

extern "C" int clock_gettime(clockid_t clock,
                             struct timespec* ts) CLOCK_GETTIME_THROW
{
    using Function = int (*)(clockid_t, struct timespec*);
    static const Function real =
        reinterpret_cast<Function>(dlsym(RTLD_NEXT, "clock_gettime"));
    if (clock == kTaiClock) {
        if (g_tai_read_fails.load()) {
            errno = EINVAL;
            return -1;
        }
        if (g_stall_next_tai_read.exchange(false))
            std::this_thread::sleep_for(kStall);
    }
    return real(clock, ts);
}

namespace {

uint64_t PastDeadline()
{
    struct timespec ts = {};
    clock_gettime(kTaiClock, &ts);
    return (static_cast<uint64_t>(ts.tv_sec) - 1) * kSecNs;
}

bool WaitUntil(const std::function<bool()>& condition)
{
    const auto limit = std::chrono::steady_clock::now() + kWaitLimit;
    while (!condition()) {
        if (std::chrono::steady_clock::now() > limit) return false;
        std::this_thread::sleep_for(std::chrono::microseconds(100));
    }
    return true;
}

// True after a scan that began after the call has ended: the scan that runs
// now, and one complete scan after it.
bool WaitForAWholeScan(const DeadlineService& service)
{
    const DeadlineMonitor* monitor = service.monitor();
    if (monitor == nullptr) return false;
    const uint64_t before = monitor->scans();
    return WaitUntil([&] { return monitor->scans() >= before + 2; });
}

// Makes one scan take several periods, so that the next one starts too late.
bool ForceAScanOverrun(const DeadlineService& service)
{
    const DeadlineMonitor* monitor = service.monitor();
    if (monitor == nullptr) return false;
    const uint64_t before = monitor->scan_overrun();
    g_stall_next_tai_read.store(true);
    return WaitUntil([&] { return monitor->scan_overrun() > before; });
}

bool ObjectNameExists(const char* name)
{
    const int fd = shm_open(name, O_RDONLY, 0);
    if (fd < 0) return false;
    close(fd);
    return true;
}

// A mapping of the test itself, as another process would have one.
template <typename T>
class Mapping
{
  public:
    explicit Mapping(const char* name)
    {
        const int fd = shm_open(name, O_RDWR, 0);
        if (fd < 0) return;
        void* p = mmap(nullptr, sizeof(T), PROT_READ | PROT_WRITE, MAP_SHARED,
                       fd, 0);
        close(fd);
        if (p != MAP_FAILED) shm_ = static_cast<T*>(p);
    }
    ~Mapping()
    {
        if (shm_ != nullptr) munmap(shm_, sizeof(T));
    }
    Mapping(const Mapping&) = delete;
    Mapping& operator=(const Mapping&) = delete;

    T* get() const { return shm_; }
    uint32_t Magic() const
    {
        return shm_ == nullptr ? 0 : ttjob_test::Ld(shm_->hdr.magic);
    }

  private:
    T* shm_ = nullptr;
};

struct Miss {
    uint64_t workload_hash;
    uint64_t task_hash;
    uint32_t n;
};

// Calls and lines that arrive from several threads.
template <typename T>
class Collected
{
  public:
    void Add(const T& item)
    {
        std::lock_guard<std::mutex> lock(mu_);
        items_.push_back(item);
    }
    std::vector<T> All() const
    {
        std::lock_guard<std::mutex> lock(mu_);
        return items_;
    }
    size_t Size() const { return All().size(); }

  private:
    mutable std::mutex mu_;
    std::vector<T> items_;
};

class DeadlineServiceTest : public ::testing::Test
{
  protected:
    void SetUp() override { UnlinkAll(); }
    void TearDown() override
    {
        service.reset();
        evt.reset();
        g_tai_read_fails.store(false);
        g_stall_next_tai_read.store(false);
        UnlinkAll();
    }

    static void UnlinkAll()
    {
        shm_unlink(kJobShm);
        shm_unlink(TIMPANI_EVT_SHM_PATH);
    }

    DeadlineServiceConfig Config()
    {
        DeadlineServiceConfig c;
        c.scan_period_ns = kScanNs;
        c.monitor_priority = DeadlineMonitor::NO_RT_PRIORITY;
        c.report_period_ns = kReportNs;
        c.log = [this](const std::string& line) { logs.Add(line); };
        c.on_step = [this](Step step) {
            steps.push_back(step);
            if (hook) hook(step);
        };
        return c;
    }

    void MakeEvtRuntime(uint64_t poll_period_ns = kReportNs)
    {
        EvtRuntimeConfig c;
        c.shm_name = TIMPANI_EVT_SHM_PATH;
        c.poll_period_ns = poll_period_ns;
        c.log = [this](const std::string& line) { logs.Add(line); };
        evt.reset(new EvtRuntime(
            [this](const EvtRuntimeReport& r) {
                evt_reports.Add(r);
                return true;
            },
            c));
    }

    void MakeService(const DeadlineServiceConfig& config)
    {
        service.reset(new DeadlineService(
            log, owners, jobs, evt.get(),
            [this](uint64_t workload, uint64_t task, uint32_t n) {
                misses.Add({workload, task, n});
            },
            config));
    }

    // Completion object, one TT owner at kIdx and its bound client. All of it
    // before the start, so the first scan takes over the owner and the bind.
    void ArrangeBoundTask()
    {
        ASSERT_EQ(jobs.create(), TtJobShmStatus::OK);
        client.reset(new Mapping<timpani_ttjob_shm>(kJobShm));
        ASSERT_NE(client->get(), nullptr);
        PublishOwner();
        ASSERT_EQ(timpani_ttjob_shm_bind(client->get(), kIdx, {kGen, 0}, &mine),
                  1);
    }
    void PublishOwner()
    {
        owners.publish(kGen, tt_test::ImageWith(
                                 kIdx, tt_test::Owned(tt_test::kWorkloadA,
                                                      tt_test::kTask1)));
    }

    void Release(uint32_t counter, uint64_t t_dl_ns)
    {
        log.ring(kIdx).log_release(counter, kGen, t_dl_ns);
    }
    // A Job that ended late. The end is written before the release is logged,
    // so no scan can see the release without its end.
    void LateJob(uint32_t counter)
    {
        const uint64_t t_dl = PastDeadline();
        ttjob_test::FakeClock clock{t_dl + 1};
        ASSERT_EQ(timpani_ttjob_shm_write_end(
                      client->get(), kIdx, {kGen, counter}, &mine,
                      ttjob_test::FakeClock::Read, &clock),
                  1);
        Release(counter, t_dl);
    }

    void ExpectOneMissOfTheTask()
    {
        ASSERT_TRUE(WaitUntil([this] { return misses.Size() > 0; }));
        std::this_thread::sleep_for(kQuietWait);
        const std::vector<Miss> all = misses.All();
        ASSERT_EQ(all.size(), 1u);
        EXPECT_EQ(all[0].workload_hash, tt_test::kWorkloadA);
        EXPECT_EQ(all[0].task_hash, tt_test::kTask1);
        EXPECT_EQ(all[0].n, 1u);
    }

    size_t LinesWith(const std::string& text) const
    {
        size_t n = 0;
        for (const std::string& line : logs.All())
            if (line.find(text) != std::string::npos) ++n;
        return n;
    }
    bool Logged(const std::string& text) const { return LinesWith(text) > 0; }

    // Adds the counters of a monitor that has just stopped. For the hook at
    // MONITOR_STOPPED, where the stopped monitor still exists.
    void AddMonitorCounters()
    {
        scans += service->monitor()->scans();
        overruns += service->monitor()->scan_overrun();
    }
    void ExpectFinalMonitorLine() const
    {
        const std::string text = "TT monitor: scans=" + std::to_string(scans) +
                                 " scan_overrun=" + std::to_string(overruns);
        bool found = false;
        for (const std::string& line : logs.All()) {
            const size_t at = line.find(text);
            // The last number must end where the line ends.
            found = found || (at != std::string::npos &&
                              at + text.size() == line.size());
        }
        EXPECT_TRUE(found) << "no line ends with: " << text;
    }
    // Position of the only call for @step, or -1.
    int StepAt(Step step) const
    {
        if (std::count(steps.begin(), steps.end(), step) != 1) return -1;
        return static_cast<int>(
            std::find(steps.begin(), steps.end(), step) - steps.begin());
    }

    TtReleaseLog log;
    TtOwnerTable owners;
    TtJobShmOwner jobs{kJobShm};
    std::unique_ptr<Mapping<timpani_ttjob_shm>> client;
    timpani_ttjob_bind mine{};
    Collected<Miss> misses;
    Collected<EvtRuntimeReport> evt_reports;
    Collected<std::string> logs;
    std::vector<Step> steps;  // start() and stop() run in the test thread
    std::function<void(Step)> hook;
    uint64_t scans = 0;     // see AddMonitorCounters()
    uint64_t overruns = 0;
    std::unique_ptr<EvtRuntime> evt;
    std::unique_ptr<DeadlineService> service;
};

// ---- TT Jobs ----

TEST_F(DeadlineServiceTest, LateTtJobReachesTheSinkOnce)
{
    // Arrange
    ArrangeBoundTask();
    MakeEvtRuntime();
    MakeService(Config());
    ASSERT_TRUE(service->start());
    ASSERT_TRUE(WaitForAWholeScan(*service));

    // Act
    LateJob(1);

    // Assert
    ExpectOneMissOfTheTask();
}

TEST_F(DeadlineServiceTest, ExpiredTtJobReachesTheSinkWithoutAnEnd)
{
    // Arrange
    ArrangeBoundTask();
    MakeEvtRuntime();
    MakeService(Config());
    ASSERT_TRUE(service->start());
    ASSERT_TRUE(WaitForAWholeScan(*service));

    // Act: the worker never ends the Job
    Release(1, PastDeadline());

    // Assert
    ExpectOneMissOfTheTask();
}

TEST_F(DeadlineServiceTest, WithoutACompletionObjectTheTaskIsUnbound)
{
    // Arrange: a name that the owner refuses
    TtJobShmOwner no_jobs("no_leading_slash");
    ASSERT_NE(no_jobs.create(), TtJobShmStatus::OK);
    PublishOwner();
    DeadlineService without(
        log, owners, no_jobs, nullptr,
        [this](uint64_t w, uint64_t t, uint32_t n) { misses.Add({w, t, n}); },
        Config());

    // Act
    const bool started = without.start();
    ASSERT_TRUE(WaitForAWholeScan(without));
    Release(1, PastDeadline());

    // Assert: the monitor runs, the release has no judge, nothing is reported
    EXPECT_TRUE(started);
    EXPECT_TRUE(WaitUntil([this] { return Logged("TT task unbound:"); }));
    without.stop();
    EXPECT_TRUE(Logged("expired=0 unjudged=0 closed_by_update=0 unbound=1"));
    EXPECT_EQ(misses.Size(), 0u);
    EXPECT_EQ(StepAt(Step::COMPLETION_OBJECT_DEACTIVATED), -1);
}

TEST_F(DeadlineServiceTest, AllFreeOwnerTableIsQuiet)
{
    // Arrange: Phase 0 mode before the first table
    ASSERT_EQ(jobs.create(), TtJobShmStatus::OK);
    MakeService(Config());

    // Act
    ASSERT_TRUE(service->start());
    ASSERT_TRUE(WaitForAWholeScan(*service));
    std::this_thread::sleep_for(kQuietWait);
    const size_t lines_while_running = logs.Size();
    service->stop();

    // Assert: only the line with the monitor counters at the stop
    EXPECT_EQ(lines_while_running, 0u);
    EXPECT_EQ(logs.Size(), 1u);
    EXPECT_TRUE(Logged("scan_overrun="));
    EXPECT_EQ(misses.Size(), 0u);
}

// ---- Event Jobs ----

TEST_F(DeadlineServiceTest, LateEventIsMarkedAndReported)
{
    // Arrange: DMISS limit 1; no worker takes the Events
    ASSERT_EQ(jobs.create(), TtJobShmStatus::OK);
    MakeEvtRuntime();
    MakeService(Config());
    ASSERT_TRUE(service->start());
    EvtBinding binding;
    binding.task_name = kEvtTask;
    binding.workload_id = "wl_svc";
    binding.deadline_us = kEvtDeadlineUs;
    binding.period_us = kEvtPeriodUs;
    binding.current_limit = 1;
    binding.worker_id = 4242;
    evt->begin_table({kEvtTask});
    ASSERT_TRUE(evt->bind_source(binding));
    evt->finish_table();
    timpani_evt_init();  // map the new object, as an app restart would
    const timpani_evt_t handle = timpani_evt_open(kEvtTask);
    ASSERT_GE(handle, 0);

    // Act
    for (int i = 0; i < 2; ++i)
        ASSERT_EQ(timpani_evt_post(handle, 0, nullptr, 0, nullptr), 0);
    const bool reported = WaitUntil([this] {
        for (const EvtRuntimeReport& r : evt_reports.All())
            if (r.kind == timpani::node::EvtFaultKind::DMISS) return true;
        return false;
    });

    // Assert: on the Event path only. The scan adds its marks to the total
    // when it ends, so the report can come first.
    EXPECT_TRUE(reported);
    EXPECT_TRUE(WaitUntil(
        [this] { return service->monitor()->marked_total() == 2u; }));
    EXPECT_EQ(misses.Size(), 0u);
}

TEST_F(DeadlineServiceTest, RunsWithoutAnEventRuntime)
{
    // Arrange: 011 Phase 0 mode
    ArrangeBoundTask();
    MakeService(Config());

    // Act
    ASSERT_TRUE(service->start());
    ASSERT_TRUE(WaitForAWholeScan(*service));
    LateJob(1);

    // Assert
    ExpectOneMissOfTheTask();
    service->stop();
    EXPECT_FALSE(ObjectNameExists(TIMPANI_EVT_SHM_PATH));
    EXPECT_EQ(steps,
              (std::vector<Step>{
                  Step::MONITOR_STARTED, Step::MISS_REPORTER_STARTED,
                  Step::MISS_REPORTER_STOPPED, Step::MONITOR_STOPPED,
                  Step::COMPLETION_OBJECT_DEACTIVATED}));
}

TEST_F(DeadlineServiceTest, RunsWhenTheEventObjectCannotBeCreated)
{
    // Arrange: a name that the Event object owner refuses
    ArrangeBoundTask();
    EvtRuntimeConfig config;
    config.shm_name = "no_leading_slash";
    config.log = [this](const std::string& line) { logs.Add(line); };
    evt.reset(new EvtRuntime([](const EvtRuntimeReport&) { return true; },
                             config));
    MakeService(Config());

    // Act
    ASSERT_TRUE(service->start());
    ASSERT_TRUE(WaitForAWholeScan(*service));
    LateJob(1);

    // Assert: no Event step and no try to start the poller
    ExpectOneMissOfTheTask();
    EXPECT_EQ(steps, (std::vector<Step>{Step::MONITOR_STARTED,
                                        Step::MISS_REPORTER_STARTED}));
    EXPECT_FALSE(Logged("poller"));
}

// ---- failed starts ----

TEST_F(DeadlineServiceTest, MonitorThatCannotStartLeavesNoEventObject)
{
    // Arrange: a zero scan period, which the monitor refuses
    ASSERT_EQ(jobs.create(), TtJobShmStatus::OK);
    MakeEvtRuntime();
    DeadlineServiceConfig config = Config();
    config.scan_period_ns = 0;
    MakeService(config);

    // Act
    const bool started = service->start();

    // Assert: no Event object is left whose misses nobody marks
    EXPECT_FALSE(started);
    EXPECT_EQ(service->monitor(), nullptr);
    EXPECT_EQ(evt->object(), nullptr);
    EXPECT_FALSE(ObjectNameExists(TIMPANI_EVT_SHM_PATH));
    EXPECT_TRUE(Logged("[DeadlineService]"));
    EXPECT_EQ(steps, (std::vector<Step>{Step::EVENT_OBJECT_CREATED,
                                        Step::EVENT_OBJECT_REMOVED}));

    // Act + Assert: the stop has only the completion object left to do
    service->stop();
    EXPECT_EQ(jobs.object(), nullptr);
    ASSERT_EQ(steps.size(), 3u);
    EXPECT_EQ(steps.back(), Step::COMPLETION_OBJECT_DEACTIVATED);
    EXPECT_FALSE(Logged("scan_overrun="));
}

TEST_F(DeadlineServiceTest, PollerThatCannotStartLeavesTheTtMonitorRunning)
{
    // Arrange: a zero poll period, which the poller refuses
    ArrangeBoundTask();
    MakeEvtRuntime(0);
    MakeService(Config());
    int overrun_monitors = 0;
    hook = [&](Step step) {
        if (step == Step::MONITOR_STARTED)
            overrun_monitors += ForceAScanOverrun(*service) ? 1 : 0;
        if (step == Step::MONITOR_STOPPED) AddMonitorCounters();
    };

    // Act
    const bool started = service->start();
    ASSERT_TRUE(WaitForAWholeScan(*service));
    LateJob(1);

    // Assert: no Event object is left, and a TT miss is still found
    EXPECT_TRUE(started);
    EXPECT_EQ(evt->object(), nullptr);
    EXPECT_FALSE(ObjectNameExists(TIMPANI_EVT_SHM_PATH));
    ExpectOneMissOfTheTask();
    EXPECT_EQ(steps, (std::vector<Step>{
                         Step::EVENT_OBJECT_CREATED, Step::MONITOR_STARTED,
                         Step::MONITOR_STOPPED, Step::EVENT_OBJECT_REMOVED,
                         Step::MONITOR_STARTED, Step::MISS_REPORTER_STARTED}));

    // Act + Assert: the final line has the sums over both monitors
    EXPECT_EQ(overrun_monitors, 2);
    service->stop();
    ExpectFinalMonitorLine();
}

TEST_F(DeadlineServiceTest, ReporterThatCannotStartLeavesTheMonitorRunning)
{
    // Arrange: a zero report period, which the reporter refuses
    ArrangeBoundTask();
    DeadlineServiceConfig config = Config();
    config.report_period_ns = 0;
    MakeService(config);

    // Act
    const bool started = service->start();
    ASSERT_TRUE(WaitForAWholeScan(*service));
    LateJob(1);
    ASSERT_TRUE(WaitForAWholeScan(*service));
    service->stop();

    // Assert: the miss is not reported, but it is in the node log
    EXPECT_TRUE(started);
    EXPECT_EQ(misses.Size(), 0u);
    EXPECT_TRUE(Logged("late=1"));
    EXPECT_EQ(StepAt(Step::MISS_REPORTER_STARTED), -1);
    EXPECT_EQ(StepAt(Step::MISS_REPORTER_STOPPED), -1);
}

TEST_F(DeadlineServiceTest, SecondStartIsRefusedAndTheMonitorRunsOn)
{
    // Arrange
    ASSERT_EQ(jobs.create(), TtJobShmStatus::OK);
    MakeEvtRuntime();
    MakeService(Config());
    ASSERT_TRUE(service->start());
    const std::vector<Step> steps_before = steps;

    // Act
    const bool again = service->start();

    // Assert
    EXPECT_FALSE(again);
    EXPECT_TRUE(WaitForAWholeScan(*service));
    EXPECT_TRUE(evt->available());
    EXPECT_EQ(steps, steps_before);
}

// ---- errors of the scan thread ----

TEST_F(DeadlineServiceTest, FailedClockReadIsLoggedOnceWhileTheServiceRuns)
{
    // Arrange: every scan is skipped
    const std::string text = "deadline monitor: clock read failed (";
    ASSERT_EQ(jobs.create(), TtJobShmStatus::OK);
    MakeService(Config());
    g_tai_read_fails.store(true);

    // Act
    ASSERT_TRUE(service->start());
    const bool logged_while_running =
        WaitUntil([&] { return Logged(text); });
    std::this_thread::sleep_for(kQuietWait);
    service->stop();

    // Assert: neither the later reports nor the stop repeat the line
    EXPECT_TRUE(logged_while_running);
    EXPECT_EQ(LinesWith(text), 1u);
    EXPECT_TRUE(Logged("TT monitor: scans=0 "));
}

// ---- order of the start and of the stop (SRS-013-FR-N-003) ----

TEST_F(DeadlineServiceTest, StartOrderIsEventObjectMonitorReporters)
{
    // Arrange
    ASSERT_EQ(jobs.create(), TtJobShmStatus::OK);
    MakeEvtRuntime();
    MakeService(Config());
    EXPECT_EQ(service->monitor(), nullptr);
    bool object_at_monitor_start = false;
    bool poller_at_monitor_start = true;
    hook = [&](Step step) {
        if (step != Step::MONITOR_STARTED) return;
        object_at_monitor_start = evt->object() != nullptr;
        poller_at_monitor_start = evt->available();
    };

    // Act
    ASSERT_TRUE(service->start());

    // Assert: the order of the two reporters is not fixed
    ASSERT_EQ(steps.size(), 4u);
    EXPECT_EQ(StepAt(Step::EVENT_OBJECT_CREATED), 0);
    EXPECT_EQ(StepAt(Step::MONITOR_STARTED), 1);
    EXPECT_GT(StepAt(Step::POLLER_STARTED), 1);
    EXPECT_GT(StepAt(Step::MISS_REPORTER_STARTED), 1);
    EXPECT_TRUE(object_at_monitor_start);
    EXPECT_FALSE(poller_at_monitor_start);
}

TEST_F(DeadlineServiceTest, StopOrderIsReportersMonitorThenObjects)
{
    // Arrange: the test looks at both objects through its own mappings
    ASSERT_EQ(jobs.create(), TtJobShmStatus::OK);
    MakeEvtRuntime();
    MakeService(Config());
    ASSERT_TRUE(service->start());
    const Mapping<timpani_ttjob_shm> job_view(kJobShm);
    const Mapping<timpani_evt_shm> evt_view(TIMPANI_EVT_SHM_PATH);
    ASSERT_EQ(job_view.Magic(), TIMPANI_TTJOB_SHM_MAGIC);
    ASSERT_EQ(evt_view.Magic(), TIMPANI_EVT_SHM_MAGIC);
    steps.clear();
    int reporter_stops_with_a_running_monitor = 0;
    bool objects_valid_at_monitor_stop = false;
    hook = [&](Step step) {
        if (step == Step::POLLER_STOPPED ||
            step == Step::MISS_REPORTER_STOPPED) {
            reporter_stops_with_a_running_monitor +=
                WaitForAWholeScan(*service) ? 1 : 0;
        }
        if (step == Step::MONITOR_STOPPED) {
            objects_valid_at_monitor_stop =
                ObjectNameExists(TIMPANI_EVT_SHM_PATH) &&
                evt_view.Magic() == TIMPANI_EVT_SHM_MAGIC &&
                job_view.Magic() == TIMPANI_TTJOB_SHM_MAGIC;
        }
    };

    // Act
    service->stop();

    // Assert: neither the order of the two reporters nor that of the last two
    // steps is fixed
    ASSERT_EQ(steps.size(), 5u);
    EXPECT_EQ(StepAt(Step::MONITOR_STOPPED), 2);
    EXPECT_GT(StepAt(Step::EVENT_OBJECT_REMOVED), 2);
    EXPECT_GT(StepAt(Step::COMPLETION_OBJECT_DEACTIVATED), 2);
    EXPECT_EQ(reporter_stops_with_a_running_monitor, 2);
    EXPECT_TRUE(objects_valid_at_monitor_stop);
}

TEST_F(DeadlineServiceTest, StopRemovesTheEventObjectAndSetsMagicZero)
{
    // Arrange
    ArrangeBoundTask();
    MakeEvtRuntime();
    MakeService(Config());
    ASSERT_TRUE(service->start());

    // Act
    service->stop();

    // Assert: the name of the completion object stays, for its next owner
    EXPECT_EQ(service->monitor(), nullptr);
    EXPECT_EQ(evt->object(), nullptr);
    EXPECT_FALSE(ObjectNameExists(TIMPANI_EVT_SHM_PATH));
    EXPECT_EQ(client->Magic(), 0u);
    EXPECT_EQ(jobs.object(), nullptr);
    EXPECT_TRUE(ObjectNameExists(kJobShm));
}

TEST_F(DeadlineServiceTest, StopLogsTheFinalCountersAndAddsNothing)
{
    // Arrange: a late Job that the monitor judges after the reporter stopped
    ArrangeBoundTask();
    MakeEvtRuntime();
    MakeService(Config());
    ASSERT_TRUE(service->start());
    ASSERT_TRUE(WaitForAWholeScan(*service));
    ASSERT_TRUE(ForceAScanOverrun(*service));
    bool judged = false;
    hook = [&](Step step) {
        if (step == Step::MONITOR_STOPPED) AddMonitorCounters();
        if (step != Step::MISS_REPORTER_STOPPED) return;
        LateJob(1);
        judged = WaitForAWholeScan(*service);
    };

    // Act
    service->stop();

    // Assert
    EXPECT_TRUE(judged);
    EXPECT_TRUE(Logged("TT final counters: idx=3"));
    EXPECT_TRUE(Logged("released=1 on_time=0 late=1 expired=0"));
    ExpectFinalMonitorLine();
    EXPECT_EQ(misses.Size(), 0u);
}

TEST_F(DeadlineServiceTest, StopTwiceIsSafe)
{
    // Arrange
    ASSERT_EQ(jobs.create(), TtJobShmStatus::OK);
    MakeEvtRuntime();
    MakeService(Config());
    ASSERT_TRUE(service->start());
    service->stop();
    const size_t steps_before = steps.size();
    const size_t lines_before = logs.Size();

    // Act
    service->stop();

    // Assert: no step and no second final log
    EXPECT_EQ(steps.size(), steps_before);
    EXPECT_EQ(logs.Size(), lines_before);
}

TEST_F(DeadlineServiceTest, DestructorStopsEverything)
{
    // Arrange
    ArrangeBoundTask();
    MakeEvtRuntime();
    MakeService(Config());
    ASSERT_TRUE(service->start());

    // Act
    service.reset();

    // Assert
    EXPECT_EQ(steps.size(), 9u);
    EXPECT_FALSE(evt->available());
    EXPECT_FALSE(ObjectNameExists(TIMPANI_EVT_SHM_PATH));
    EXPECT_EQ(client->Magic(), 0u);
}

}  // namespace
