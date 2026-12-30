// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

#include <atomic>
#include <cstdint>

#include "deadline_monitor.h"
#include "deadline_source.h"

namespace timpani {
namespace node {

/**
 * @brief Deadline source of the Event Jobs (feature 013 P1, LLD-013 §4.1):
 *        the unchanged deadline_scan() of feature 008 on CLOCK_MONOTONIC.
 */
class EvtDeadlineSource final : public DeadlineSource
{
  public:
    /// @shm must stay mapped until the monitor has stopped. A null object
    /// marks nothing.
    explicit EvtDeadlineSource(timpani_evt_shm* shm) : shm_(shm) {}

    void scan(const ScanTime& now) noexcept override
    {
        marked_total_.fetch_add(deadline_scan(shm_, now.mono_ns),
                                std::memory_order_relaxed);
    }
    uint64_t marked_total() const noexcept override
    {
        return marked_total_.load(std::memory_order_relaxed);
    }

  private:
    timpani_evt_shm* const shm_;
    std::atomic<uint64_t> marked_total_{0};
};

}  // namespace node
}  // namespace timpani
