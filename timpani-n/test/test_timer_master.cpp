// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#include <fcntl.h>
#include <gtest/gtest.h>
#include <sys/mman.h>
#include <unistd.h>

#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <cstring>
#include <functional>
#include <iostream>
#include <mutex>
#include <set>
#include <streambuf>
#include <string>
#include <thread>
#include <utility>
#include <vector>

#include "bpf_loader.h"
#include "timer_master.h"

namespace {

struct MockBpfLoaderState {
    std::mutex mutex;
    std::condition_variable cv;
    std::vector<std::pair<uint32_t, uint32_t>> current_slot_calls;
    std::vector<std::pair<uint32_t, uint64_t>> next_tt_start_calls;

    void Reset()
    {
        std::lock_guard<std::mutex> lock(mutex);
        current_slot_calls.clear();
        next_tt_start_calls.clear();
    }
};

MockBpfLoaderState g_mock_bpf;

}  // namespace

namespace timpani {
namespace node {

BpfLoader::BpfLoader() : active_map_idx_(0), skel_(nullptr) {}
BpfLoader::~BpfLoader() = default;

bool BpfLoader::update_current_slot(uint32_t cpu, uint32_t slot_idx)
{
    std::lock_guard<std::mutex> lock(g_mock_bpf.mutex);
    g_mock_bpf.current_slot_calls.emplace_back(cpu, slot_idx);
    g_mock_bpf.cv.notify_all();
    return true;
}

bool BpfLoader::update_next_tt_start(uint32_t cpu, uint64_t next_start_ns)
{
    std::lock_guard<std::mutex> lock(g_mock_bpf.mutex);
    g_mock_bpf.next_tt_start_calls.emplace_back(cpu, next_start_ns);
    g_mock_bpf.cv.notify_all();
    return true;
}

// Used by the Phase 0 mode only, which these tests do not start.
bool BpfLoader::stage_table(const phase0::NPrepared&) { return false; }
::KernelControl* BpfLoader::kernel_control() { return nullptr; }
bool BpfLoader::tt_runnable_count(uint32_t, uint64_t&) const { return false; }
bool BpfLoader::reset_tt_hold_tracking() { return false; }
bool BpfLoader::tt_hold_tracking_healthy() const { return false; }
bool BpfLoader::drain_tt_held() { return false; }
bool BpfLoader::select_staged_bank() { return false; }

namespace {

TimerMaster::SlotEntry MakeSlot(uint32_t cpu, uint32_t slot_idx,
                                uint64_t offset_ns, uint64_t duration_ns,
                                uint64_t task_hash, uint64_t workload_hash,
                                const std::string& name,
                                uint32_t deadline_us = 5000)
{
    TimerMaster::SlotEntry s{};
    s.cpu = cpu;
    s.slot_idx = slot_idx;
    s.offset_ns = offset_ns;
    s.duration_ns = duration_ns;
    s.task_id_hash = task_hash;
    s.workload_id_hash = workload_hash;
    s.task_name = name;
    s.deadline_us = deadline_us;
    return s;
}

const struct timpani_ttsched_shm* MapReadOnlyShm(int& out_fd)
{
    out_fd = shm_open("/timpani_ttsched", O_RDONLY, 0);
    if (out_fd < 0) {
        return nullptr;
    }
    void* ptr = mmap(nullptr, sizeof(struct timpani_ttsched_shm), PROT_READ,
                     MAP_SHARED, out_fd, 0);
    if (ptr == MAP_FAILED) {
        close(out_fd);
        out_fd = -1;
        return nullptr;
    }
    return static_cast<const struct timpani_ttsched_shm*>(ptr);
}

void UnmapShm(const struct timpani_ttsched_shm* shm, int fd)
{
    if (shm && shm != MAP_FAILED) {
        munmap(const_cast<struct timpani_ttsched_shm*>(shm),
               sizeof(struct timpani_ttsched_shm));
    }
    if (fd >= 0) {
        close(fd);
    }
}

/// Takes the place of std::cout and std::cerr. Keeps the text and counts the
/// writes of every thread but the one that made it.
class LogCapture : public std::streambuf
{
  public:
    LogCapture()
        : owner_(std::this_thread::get_id()),
          cout_buf_(std::cout.rdbuf(this)),
          cerr_buf_(std::cerr.rdbuf(this))
    {
    }
    ~LogCapture() override
    {
        std::cout.rdbuf(cout_buf_);
        std::cerr.rdbuf(cerr_buf_);
    }

    std::string text()
    {
        std::lock_guard<std::mutex> lock(mutex_);
        return text_;
    }
    size_t writes_of_other_threads()
    {
        std::lock_guard<std::mutex> lock(mutex_);
        return foreign_writes_;
    }

  protected:
    int_type overflow(int_type ch) override
    {
        const char c = traits_type::to_char_type(ch);
        add(&c, 1);
        return traits_type::not_eof(ch);
    }
    std::streamsize xsputn(const char* data, std::streamsize size) override
    {
        add(data, static_cast<size_t>(size));
        return size;
    }

  private:
    void add(const char* data, size_t size)
    {
        std::lock_guard<std::mutex> lock(mutex_);
        text_.append(data, size);
        if (std::this_thread::get_id() != owner_) ++foreign_writes_;
    }

    const std::thread::id owner_;
    std::mutex mutex_;
    std::string text_;
    size_t foreign_writes_ = 0;
    std::streambuf* const cout_buf_;
    std::streambuf* const cerr_buf_;
};

class TimerMasterTest : public ::testing::Test
{
  protected:
    void SetUp() override
    {
        g_mock_bpf.Reset();
        shm_unlink("/timpani_ttsched");
    }

    void TearDown() override
    {
        shm_unlink("/timpani_ttsched");
        g_mock_bpf.Reset();
    }

    bool WaitUntil(
        const std::function<bool()>& pred,
        std::chrono::milliseconds timeout = std::chrono::milliseconds(1500))
    {
        std::unique_lock<std::mutex> lock(g_mock_bpf.mutex);
        return g_mock_bpf.cv.wait_for(lock, timeout, pred);
    }
};

TEST_F(TimerMasterTest, ConstructAndDestructCreatesAndUnlinksShm)
{
    BpfLoader bpf;
    {
        TimerMaster tm(bpf);
        int fd = -1;
        const auto* shm = MapReadOnlyShm(fd);
        ASSERT_NE(shm, nullptr);
        EXPECT_EQ(shm->magic, 0u);
        EXPECT_EQ(shm->n_tasks, 0u);
        EXPECT_EQ(shm->generation, 2u);
        UnmapShm(shm, fd);
    }

    // After ~TimerMaster(), /timpani_ttsched should be unlinked.
    int fd_after = shm_open("/timpani_ttsched", O_RDONLY, 0);
    EXPECT_LT(fd_after, 0);
    if (fd_after >= 0) {
        close(fd_after);
    }
}

TEST_F(TimerMasterTest, SetScheduleTablePublishesUniqueTasksToShm)
{
    BpfLoader bpf;
    TimerMaster tm(bpf);

    // Unsorted offsets, with task_a appearing in two slots.
    std::vector<TimerMaster::SlotEntry> slots = {
        MakeSlot(0, 1, 2000000ULL, 500000ULL, 0xA1, 0x101, "task_b"),
        MakeSlot(0, 0, 500000ULL, 500000ULL, 0xA0, 0x101, "task_a"),
        MakeSlot(1, 0, 1000000ULL, 500000ULL, 0xA0, 0x101, "task_a"),
    };
    tm.set_schedule_table(slots, 5000, 0);

    int fd = -1;
    const auto* shm = MapReadOnlyShm(fd);
    ASSERT_NE(shm, nullptr);
    EXPECT_EQ(shm->magic, TIMPANI_TTSCHED_MAGIC);
    EXPECT_EQ(shm->n_tasks, 2u);
    EXPECT_EQ(shm->generation, 4u);
    EXPECT_STREQ(const_cast<const char*>(shm->tasks[0].name), "task_a");
    EXPECT_STREQ(const_cast<const char*>(shm->tasks[1].name), "task_b");
    UnmapShm(shm, fd);
}

TEST_F(TimerMasterTest, SetScheduleTablePreservesStableShmIndicesAcrossUpdates)
{
    BpfLoader bpf;
    TimerMaster tm(bpf);

    tm.set_schedule_table(
        {
            MakeSlot(0, 0, 0ULL, 500000ULL, 0x10, 0x1, "alpha"),
            MakeSlot(0, 1, 1000000ULL, 500000ULL, 0x20, 0x1, "beta"),
        },
        5000, 0);

    // Remove alpha, keep beta, add gamma -> beta should retain slot 1, gamma
    // takes slot 0.
    tm.set_schedule_table(
        {
            MakeSlot(0, 0, 0ULL, 500000ULL, 0x20, 0x1, "beta"),
            MakeSlot(0, 1, 1000000ULL, 500000ULL, 0x30, 0x1, "gamma"),
        },
        5000, 0);

    int fd = -1;
    const auto* shm = MapReadOnlyShm(fd);
    ASSERT_NE(shm, nullptr);
    EXPECT_EQ(shm->magic, TIMPANI_TTSCHED_MAGIC);
    EXPECT_EQ(shm->n_tasks, 2u);
    EXPECT_EQ(shm->generation, 6u);
    EXPECT_STREQ(const_cast<const char*>(shm->tasks[0].name), "gamma");
    EXPECT_STREQ(const_cast<const char*>(shm->tasks[1].name), "beta");
    UnmapShm(shm, fd);
}

TEST_F(TimerMasterTest, SetScheduleTableCapsAtMaxTasksWithoutOverflow)
{
    BpfLoader bpf;
    TimerMaster tm(bpf);

    std::vector<TimerMaster::SlotEntry> slots;
    for (uint32_t i = 0; i < TIMPANI_MAX_TASKS + 4; ++i) {
        slots.push_back(MakeSlot(0, i, static_cast<uint64_t>(i) * 100000ULL,
                                 50000ULL, 0x1000 + i, 0x1,
                                 "t_" + std::to_string(i)));
    }
    tm.set_schedule_table(slots, 10000, 0);

    int fd = -1;
    const auto* shm = MapReadOnlyShm(fd);
    ASSERT_NE(shm, nullptr);
    EXPECT_EQ(shm->magic, TIMPANI_TTSCHED_MAGIC);
    EXPECT_EQ(shm->n_tasks, static_cast<uint32_t>(TIMPANI_MAX_TASKS));
    UnmapShm(shm, fd);
}

TEST_F(TimerMasterTest, StartAndStopInIdleModeExitsCleanly)
{
    BpfLoader bpf;
    TimerMaster tm(bpf);

    tm.stop();  // Idempotent before start
    tm.start();
    std::this_thread::sleep_for(std::chrono::milliseconds(15));
    tm.stop();
    tm.stop();  // Idempotent after stop

    std::lock_guard<std::mutex> lock(g_mock_bpf.mutex);
    EXPECT_TRUE(g_mock_bpf.current_slot_calls.empty());
}

TEST_F(TimerMasterTest, SingleCpuSlotDispatchesBpfUpdatesAndWakesShmTask)
{
    BpfLoader bpf;
    TimerMaster tm(bpf);

    tm.set_schedule_table(
        {MakeSlot(2, 0, 500000ULL, 500000ULL, 0x55, 0x10, "worker_tt", 2000)},
        2000 /* 2ms hyperperiod */, 0);

    tm.start();
    ASSERT_TRUE(WaitUntil([]() {
        return !g_mock_bpf.current_slot_calls.empty() &&
               !g_mock_bpf.next_tt_start_calls.empty();
    }));
    tm.stop();

    {
        std::lock_guard<std::mutex> lock(g_mock_bpf.mutex);
        EXPECT_EQ(g_mock_bpf.current_slot_calls[0].first, 2u);
        EXPECT_EQ(g_mock_bpf.current_slot_calls[0].second, 0u);
        EXPECT_EQ(g_mock_bpf.next_tt_start_calls[0].first, 2u);
        EXPECT_GT(g_mock_bpf.next_tt_start_calls[0].second, 0u);
    }

    int fd = -1;
    const auto* shm = MapReadOnlyShm(fd);
    ASSERT_NE(shm, nullptr);
    EXPECT_GE(shm->tasks[0].counter, 1u);
    EXPECT_EQ(shm->releases[0].version % 2u, 0u);
    EXPECT_GE(shm->releases[0].version, 2u);
    EXPECT_EQ(shm->releases[0].counter, shm->tasks[0].counter);
    EXPECT_GT(shm->releases[0].deadline_ns, 0u);
    UnmapShm(shm, fd);
}

TEST_F(TimerMasterTest, MultiCpuSlotsDispatchIndependentPerCpuThreads)
{
    BpfLoader bpf;
    TimerMaster tm(bpf);

    tm.set_schedule_table(
        {
            MakeSlot(0, 0, 500000ULL, 500000ULL, 0x11, 0x1, "cpu0_task"),
            MakeSlot(1, 0, 500000ULL, 500000ULL, 0x22, 0x1, "cpu1_task"),
        },
        3000 /* 3ms hyperperiod */, 0);

    tm.start();
    ASSERT_TRUE(WaitUntil([]() {
        bool saw_cpu0 = false;
        bool saw_cpu1 = false;
        for (const auto& call : g_mock_bpf.current_slot_calls) {
            if (call.first == 0) saw_cpu0 = true;
            if (call.first == 1) saw_cpu1 = true;
        }
        return saw_cpu0 && saw_cpu1;
    }));
    tm.stop();
}

TEST_F(TimerMasterTest, SetScheduleTableWhileRunningRespawnsWithNewTable)
{
    BpfLoader bpf;
    TimerMaster tm(bpf);

    tm.set_schedule_table(
        {MakeSlot(0, 0, 500000ULL, 500000ULL, 0x11, 0x1, "old_task")}, 2000, 0);
    tm.start();

    ASSERT_TRUE(
        WaitUntil([]() { return !g_mock_bpf.current_slot_calls.empty(); }));

    tm.set_schedule_table(
        {MakeSlot(3, 1, 500000ULL, 500000ULL, 0x33, 0x2, "new_task")}, 2000, 0);

    ASSERT_TRUE(WaitUntil([]() {
        for (const auto& call : g_mock_bpf.current_slot_calls) {
            if (call.first == 3 && call.second == 1) return true;
        }
        return false;
    }));
    tm.stop();
}

TEST_F(TimerMasterTest, RemoveWorkloadWhileRunningStopsDispatchingRemovedSlots)
{
    BpfLoader bpf;
    TimerMaster tm(bpf);

    const uint64_t wid1 = 0x1111;
    const uint64_t wid2 = 0x2222;
    tm.set_schedule_table(
        {
            MakeSlot(0, 0, 500000ULL, 500000ULL, 0x11, wid1, "w1_task"),
            MakeSlot(1, 0, 500000ULL, 500000ULL, 0x22, wid2, "w2_task"),
        },
        2000, 0);
    tm.start();

    ASSERT_TRUE(WaitUntil([]() {
        bool saw_cpu0 = false;
        bool saw_cpu1 = false;
        for (const auto& call : g_mock_bpf.current_slot_calls) {
            if (call.first == 0) saw_cpu0 = true;
            if (call.first == 1) saw_cpu1 = true;
        }
        return saw_cpu0 && saw_cpu1;
    }));

    // Unknown workload hash should be a no-op.
    tm.remove_workload(0x9999);

    // Remove wid1 (CPU 0) and clear recorded calls; only CPU 1 should continue
    // firing.
    tm.remove_workload(wid1);
    {
        std::lock_guard<std::mutex> lock(g_mock_bpf.mutex);
        g_mock_bpf.current_slot_calls.clear();
    }

    ASSERT_TRUE(WaitUntil([]() {
        for (const auto& call : g_mock_bpf.current_slot_calls) {
            if (call.first == 1) return true;
        }
        return false;
    }));
    tm.stop();

    std::lock_guard<std::mutex> lock(g_mock_bpf.mutex);
    for (const auto& call : g_mock_bpf.current_slot_calls) {
        EXPECT_EQ(call.first, 1u);
    }
}

TEST_F(TimerMasterTest, PastEpochTriggersCatchUpAndDispatchesPromptly)
{
    BpfLoader bpf;
    TimerMaster tm(bpf);

    struct timespec now_ts {
    };
    clock_gettime(CLOCK_REALTIME, &now_ts);
    uint64_t now_ns = static_cast<uint64_t>(now_ts.tv_sec) * 1000000000ULL +
                      static_cast<uint64_t>(now_ts.tv_nsec);
    // Epoch 20ms in the past with a 2ms hyperperiod -> catches up to future
    // period.
    uint64_t past_epoch_ns = now_ns - 20000000ULL;

    tm.set_schedule_table(
        {MakeSlot(0, 0, 500000ULL, 500000ULL, 0x77, 0x7, "catchup_task")}, 2000,
        past_epoch_ns);
    tm.start();

    ASSERT_TRUE(
        WaitUntil([]() { return !g_mock_bpf.current_slot_calls.empty(); }));
    tm.stop();
}

// Issue #130: a log write that blocks must not be able to stop the releases.
TEST_F(TimerMasterTest, TimerThreadWritesNoLogAndReportJitterPrintsForIt)
{
    LogCapture log;
    BpfLoader bpf;
    TimerMaster tm(bpf);
    // 10 releases per ms, so that the 1000 samples of a report take 0.1 s.
    std::vector<TimerMaster::SlotEntry> slots;
    for (uint32_t i = 0; i < 10; ++i) {
        slots.push_back(MakeSlot(4, i, i * 100000ULL, 50000ULL, 0x100 + i, 0x1,
                                 "tt" + std::to_string(i)));
    }
    tm.set_schedule_table(slots, 1000 /* 1 ms hyperperiod */, 1);
    tm.start();

    ASSERT_TRUE(
        WaitUntil([]() { return g_mock_bpf.current_slot_calls.size() > 1100; },
                  std::chrono::milliseconds(10000)));
    tm.stop();

    EXPECT_EQ(log.writes_of_other_threads(), 0u);
    EXPECT_EQ(log.text().find("Wakeup Jitter"), std::string::npos);
    tm.report_jitter();
    const std::string text = log.text();
    EXPECT_NE(text.find("[TimerMaster:CPU4] Catch-up applied"),
              std::string::npos);
    EXPECT_NE(text.find("[CPU4] Timer Master Wakeup Jitter"),
              std::string::npos);
    EXPECT_NE(text.find("  Samples: 1000\n"), std::string::npos);
}

TEST_F(TimerMasterTest, ReportJitterPrintsNothingWithoutNewSamples)
{
    BpfLoader bpf;
    TimerMaster tm(bpf);
    tm.start();
    LogCapture log;

    tm.report_jitter();

    EXPECT_EQ(log.text(), "");
    tm.stop();
}

}  // namespace
}  // namespace node
}  // namespace timpani
