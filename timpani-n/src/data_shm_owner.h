// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

// DDR-009 Phase 0 (LLD-009 4.2): Timpani-N owns /timpani_data. A candidate
// is created hidden (magic 0, odd generation) before the 011 handover,
// published after the handover is confirmed, and invalidated before unlink.
// Non-RT; the RT thread only uses runtime().

#include <cstdint>
#include <string>

#include "phase0_prepare.h"

namespace timpani {
namespace node {

class DataShmOwner
{
  public:
    // @writer_group: the group of Sources and intermediate Producers. The
    // object is 0660; other readers need an ACL of the deployment.
    explicit DataShmOwner(std::string name = TIMPANI_DATA_NAME,
                          std::string writer_group = "timpani-data-pub");
    ~DataShmOwner();  // retire()

    DataShmOwner(const DataShmOwner&) = delete;
    DataShmOwner& operator=(const DataShmOwner&) = delete;

    // Invalidates and unlinks an object left under this name by an earlier
    // daemon.
    void retire_stale() noexcept;

    // Creates the hidden candidate bound to @schedule_generation. A previous
    // object of this owner is retired first.
    bool create(const phase0::PipelineImage& image,
                uint64_t schedule_generation, uint64_t origin_epoch_ns,
                uint64_t hyperperiod_us, std::string& error, int& error_number);

    // Role enable, magic and the final even generation. Cannot fail.
    void publish() noexcept;

    // Discards a candidate, or drains writers and retires a published object.
    void retire() noexcept;

    phase0::PipelineRuntime* runtime() { return &runtime_; }
    uint64_t instance_id() const { return runtime_.instance_id; }
    uint64_t schedule_generation() const
    {
        return runtime_.schedule_generation;
    }

  private:
    std::string name_;
    std::string writer_group_;
    volatile struct timpani_data_shm* shm_ = nullptr;
    phase0::PipelineRuntime runtime_;
};

}  // namespace node
}  // namespace timpani
