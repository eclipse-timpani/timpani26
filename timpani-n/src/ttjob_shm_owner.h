// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

#include <cstdint>
#include <string>

#include "../../sample-apps/src/timpani_ttjob_shm.h"

namespace timpani {
namespace node {

/// Result of TtJobShmOwner::create().
enum class TtJobShmStatus {
    OK,
    ALREADY_CREATED,   ///< this owner already holds the object
    INVALID_ARGUMENT,  ///< bad shm name
    OS_ERROR,          ///< a system call failed (logged with errno)
};

/// Short text of a status, for log lines.
const char* ttjob_shm_status_text(TtJobShmStatus status);

/// Choice of a new instance_id, without the clock read, for create() and its
/// test. The result is @p now when that is later than @p prev, else the value
/// after @p prev; it is never 0 and never @p found.
/// @param now   CLOCK_REALTIME in ns
/// @param prev  last id given out by this process, 0 if none
/// @param found id in the reused object, 0 if none
uint64_t ttjob_next_instance_id(uint64_t now, uint64_t prev, uint64_t found);

/**
 * @brief Daemon-side owner of the TT completion object /timpani_ttjob
 *        (LLD-013 3.6).
 *
 * Writes the object only in create() and in deactivate(). An object that is
 * left from an earlier daemon run is reused in place and the name is never
 * unlinked: a client that kept its mapping has to see the new instance_id,
 * or its end write guard would still accept its old bind.
 *
 * Not thread-safe: one thread calls create() before and deactivate() after
 * the deadline monitor runs. The monitor uses object() only in between.
 */
class TtJobShmOwner
{
  public:
    /// Name of the object the library maps.
    static constexpr const char* DEFAULT_SHM_NAME = TIMPANI_TTJOB_SHM_NAME;

    /// @param shm_name POSIX shm name; tests pass their own name so a
    ///                 running daemon's object is never touched.
    explicit TtJobShmOwner(std::string shm_name = DEFAULT_SHM_NAME);
    ~TtJobShmOwner();  ///< deactivate()

    TtJobShmOwner(const TtJobShmOwner&) = delete;
    TtJobShmOwner& operator=(const TtJobShmOwner&) = delete;

    /// Creates or reuses the object, maps it and formats it with a new
    /// nonzero instance_id. On failure object() stays null and the error is
    /// logged; the daemon goes on and every TT task is unbound.
    TtJobShmStatus create();

    /// Sets magic to 0 and unmaps; the name stays. Safe to call twice.
    void deactivate();

    /// Mapped object, or nullptr when unavailable. Valid until deactivate().
    const timpani_ttjob_shm* object() const { return shm_; }
    const std::string& shm_name() const { return shm_name_; }

  private:
    const std::string shm_name_;
    timpani_ttjob_shm* shm_ = nullptr;
};

}  // namespace node
}  // namespace timpani
