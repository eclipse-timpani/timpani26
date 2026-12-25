// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Feature 013 P1: FaultMonitor::add_dmiss (LLD-013 §7). No thread runs: the
// method is called directly, as the TT miss reporter does. The ring buffer
// path is covered by ../test/test_fault_monitor.cpp.

#include <bpf/libbpf.h>
#include <gtest/gtest.h>

#include <cstdint>
#include <vector>

#include "fault_monitor.h"

namespace {
// Handed to the sample callback by the ring_buffer__new() stub below. Only
// RingBufferEventAndAddDmissShareOneCount starts the poll thread.
FaultEvent g_ring_event{};
}  // namespace

extern "C" {

int bpf_map__fd(const struct bpf_map* /*map*/) { return -1; }

struct ring_buffer* ring_buffer__new(int /*map_fd*/,
                                     ring_buffer_sample_fn sample_cb, void* ctx,
                                     const struct ring_buffer_opts* /*opts*/)
{
    sample_cb(ctx, &g_ring_event, sizeof(g_ring_event));
    return nullptr;  // ends the poll loop
}

int ring_buffer__poll(struct ring_buffer* /*rb*/, int /*timeout_ms*/)
{
    return 0;
}

void ring_buffer__free(struct ring_buffer* /*rb*/) {}

}  // extern "C"

namespace timpani {
namespace node {
namespace {

constexpr uint64_t kWorkload = 0x100;
constexpr uint64_t kTask = 0x1;
constexpr uint64_t kOtherTask = 0x2;
constexpr uint32_t kLimit = 3;

struct Reported {
    FaultEvent event;
    uint32_t count;
};

class FaultMonitorDmissTest : public ::testing::Test
{
  protected:
    FaultMonitor monitor;
    std::vector<Reported> reports;

    void SetUp() override
    {
        monitor.update_current_limits(
            {{{kWorkload, kTask}, kLimit}, {{kWorkload, kOtherTask}, kLimit}});
        monitor.set_callback([this](const FaultEvent& event, uint32_t count) {
            reports.push_back({event, count});
        });
    }
};

TEST_F(FaultMonitorDmissTest, CountAboveTheLimitReportsOnceWithTheCount)
{
    monitor.add_dmiss(kWorkload, kTask, 2);
    monitor.add_dmiss(kWorkload, kTask, 2);
    monitor.add_dmiss(kWorkload, kTask, 1);

    ASSERT_EQ(reports.size(), 1u);
    EXPECT_EQ(reports[0].count, 4u);
}

TEST_F(FaultMonitorDmissTest, CountAtTheLimitDoesNotReport)
{
    monitor.add_dmiss(kWorkload, kTask, kLimit);

    EXPECT_TRUE(reports.empty());
}

TEST_F(FaultMonitorDmissTest, OneCallCanPassTheLimitByMoreThanOne)
{
    monitor.add_dmiss(kWorkload, kTask, kLimit + 5);

    ASSERT_EQ(reports.size(), 1u);
    EXPECT_EQ(reports[0].count, kLimit + 5);
}

TEST_F(FaultMonitorDmissTest, WithoutALimitNothingIsReported)
{
    monitor.update_current_limits({{{kWorkload, kTask}, 0}});

    monitor.add_dmiss(kWorkload, kTask, 100);       // limit 0
    monitor.add_dmiss(kWorkload, kOtherTask, 100);  // no entry

    EXPECT_TRUE(reports.empty());
}

TEST_F(FaultMonitorDmissTest, ZeroIsIgnored)
{
    ::testing::internal::CaptureStdout();

    monitor.add_dmiss(kWorkload, kTask, 0);

    EXPECT_TRUE(::testing::internal::GetCapturedStdout().empty());
    EXPECT_TRUE(reports.empty());
}

TEST_F(FaultMonitorDmissTest, SecondTaskOfAReportedWorkloadIsNotReported)
{
    monitor.add_dmiss(kWorkload, kTask, kLimit + 1);
    monitor.add_dmiss(kWorkload, kOtherTask, kLimit + 1);

    ASSERT_EQ(reports.size(), 1u);
    EXPECT_EQ(reports[0].event.task_id_hash, kTask);
}

TEST_F(FaultMonitorDmissTest, WorkloadReportedByTheEventPathIsNotReportedAgain)
{
    DmissReportGate gate;
    monitor.set_dmiss_gate(&gate);
    ASSERT_TRUE(gate.claim(kWorkload));  // as EvtRuntime does

    monitor.add_dmiss(kWorkload, kTask, kLimit + 1);

    EXPECT_TRUE(reports.empty());
}

TEST_F(FaultMonitorDmissTest, ClearStateStartsANewCount)
{
    monitor.add_dmiss(kWorkload, kTask, kLimit + 1);
    reports.clear();
    monitor.clear_state();
    monitor.update_current_limits({{{kWorkload, kTask}, kLimit}});

    monitor.add_dmiss(kWorkload, kTask, kLimit);
    EXPECT_TRUE(reports.empty());
    monitor.add_dmiss(kWorkload, kTask, 1);

    ASSERT_EQ(reports.size(), 1u);
    EXPECT_EQ(reports[0].count, kLimit + 1);
}

TEST_F(FaultMonitorDmissTest, EventCarriesHashesAndTypeOnly)
{
    monitor.add_dmiss(kWorkload, kTask, kLimit + 1);

    ASSERT_EQ(reports.size(), 1u);
    const FaultEvent& event = reports[0].event;
    EXPECT_EQ(event.workload_id_hash, kWorkload);
    EXPECT_EQ(event.task_id_hash, kTask);
    EXPECT_EQ(event.fault_type, FAULT_DMISS);
    EXPECT_EQ(event.cpu, 0u);
    EXPECT_EQ(event.expected_deadline_ns, 0u);
    EXPECT_EQ(event.actual_completion_ns, 0u);
}

TEST_F(FaultMonitorDmissTest, CallbackRunsWithoutTheMutex)
{
    // clear_state() takes the mutex: this call would hang under it.
    int calls = 0;
    monitor.set_callback([&](const FaultEvent&, uint32_t) {
        ++calls;
        monitor.clear_state();
    });

    monitor.add_dmiss(kWorkload, kTask, kLimit + 1);

    EXPECT_EQ(calls, 1);
}

TEST_F(FaultMonitorDmissTest, WithoutACallbackNothingIsCalled)
{
    monitor.set_callback(nullptr);

    monitor.add_dmiss(kWorkload, kTask, kLimit + 1);

    EXPECT_TRUE(reports.empty());
}

TEST_F(FaultMonitorDmissTest, WithinLimitLineKeepsTheFormatThatScriptsRead)
{
    ::testing::internal::CaptureStdout();

    monitor.add_dmiss(kWorkload, kTask, 2);

    EXPECT_EQ(::testing::internal::GetCapturedStdout(),
              "[FaultMonitor] Dmiss within limit: task_hash=0x1 dmiss=2/3\n");
}

TEST_F(FaultMonitorDmissTest, RingBufferEventAndAddDmissShareOneCount)
{
    monitor.add_dmiss(kWorkload, kTask, kLimit);
    g_ring_event = FaultEvent{};
    g_ring_event.workload_id_hash = kWorkload;
    g_ring_event.task_id_hash = kTask;
    g_ring_event.fault_type = FAULT_DMISS;
    g_ring_event.cpu = 7;
    monitor.set_ringbuf_fd(1);

    monitor.start();
    monitor.stop();

    ASSERT_EQ(reports.size(), 1u);
    EXPECT_EQ(reports[0].count, kLimit + 1);
    EXPECT_EQ(reports[0].event.cpu, 7u);  // the original event
}

}  // namespace
}  // namespace node
}  // namespace timpani
