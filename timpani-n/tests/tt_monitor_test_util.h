// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

// Shared helpers of the TT deadline source host tests: the memory that the
// scan reads (release log, owner table, completion object on the heap), and
// a client that writes the completion object as libttsched does.

#include <cstdint>
#include <memory>

#include "timpani_ttjob_test_util.h"
#include "tt_deadline_source.h"
#include "tt_monitor_stats.h"
#include "tt_owner_table.h"
#include "tt_release_log.h"

namespace tt_test {

constexpr uint64_t kWorkloadA = 0xA00000001ULL;
constexpr uint64_t kWorkloadB = 0xB00000001ULL;
constexpr uint64_t kTask1 = 0x100000011ULL;
constexpr uint64_t kTask2 = 0x200000022ULL;

inline timpani::node::TtSlotOwner Owned(
    uint64_t workload, uint64_t task,
    timpani::node::TtSlotState state = timpani::node::TtSlotState::OWNED)
{
    timpani::node::TtSlotOwner owner;
    owner.state = state;
    owner.workload_hash = workload;
    owner.task_hash = task;
    return owner;
}

inline timpani::node::TtOwnerImage ImageWith(
    uint32_t idx, const timpani::node::TtSlotOwner& owner)
{
    timpani::node::TtOwnerImage image{};
    image[idx] = owner;
    return image;
}

/// All memory of one monitor. The large members are on the heap.
struct Fixture {
    std::unique_ptr<timpani::node::TtReleaseLog> log{
        new timpani::node::TtReleaseLog()};
    std::unique_ptr<timpani::node::TtOwnerTable> owners{
        new timpani::node::TtOwnerTable()};
    std::unique_ptr<timpani::node::TtMonitorStats> stats{
        new timpani::node::TtMonitorStats()};
    ttjob_test::Object jobs;

    void Publish(uint32_t gen, const timpani::node::TtOwnerImage& image)
    {
        owners->publish(gen, image);
    }
    /// One release as Timer Master logs it.
    void Release(uint32_t idx, uint32_t gen, uint32_t counter, uint64_t t_dl_ns)
    {
        log->ring(idx).log_release(counter, gen, t_dl_ns);
    }
    timpani::node::TtScanInputs Inputs() const
    {
        return {*log, *owners, jobs.shm.get()};
    }
};

/// One worker thread of an application, bound to one task index.
class Client
{
  public:
    Client(Fixture& fixture, uint32_t idx)
        : shm_(fixture.jobs.shm.get()), idx_(idx)
    {
    }

    /// 1 when a bind word was stored.
    int Bind(uint32_t gen, uint32_t counter)
    {
        return timpani_ttjob_shm_bind(shm_, idx_, {gen, counter}, &mine_);
    }
    /// The whole end write. 1 when written, 0 when the guard refused.
    int End(uint32_t gen, uint32_t counter, uint64_t t_end_ns)
    {
        ttjob_test::FakeClock clock{t_end_ns};
        return timpani_ttjob_shm_write_end(shm_, idx_, {gen, counter}, &mine_,
                                           ttjob_test::FakeClock::Read, &clock);
    }
    /// Only the BUSY store: the client is then before its clock read.
    void BeginEnd(uint32_t counter)
    {
        timpani_ttjob_shm_end_begin(&shm_->slots[idx_], counter);
    }
    /// The stores after the clock read.
    void FinishEnd(uint32_t gen, uint32_t counter, uint64_t t_end_ns)
    {
        timpani_ttjob_shm_end_finish(&shm_->slots[idx_], {gen, counter},
                                     t_end_ns);
    }

  private:
    timpani_ttjob_shm* shm_;
    uint32_t idx_;
    timpani_ttjob_bind mine_{};
};

}  // namespace tt_test
