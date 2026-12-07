// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

#include <atomic>
#include <cstdint>
#include <mutex>
#include <string>

#include "../../sample-apps/src/timpani_evt_shm.h"

namespace timpani {
namespace node {

/// Result of an EvtShmOwner call. Anything but OK changed nothing.
enum class EvtShmStatus {
    OK,
    UNAVAILABLE,       ///< no object: create() not called or failed
    ALREADY_CREATED,   ///< create() on an owner that holds an object
    INVALID_ARGUMENT,  ///< bad shm or task name, deadline 0, bind_gen 0
    NOT_PINNED,        ///< the task name has no slot in this object
    NO_FREE_SLOT,      ///< all TIMPANI_EVT_SLOTS slots are pinned
    OS_ERROR,          ///< a system call failed (logged with errno)
};

/// Short text of a status, for log lines.
const char* evt_shm_status_text(EvtShmStatus status);

/// What an activation published, and the counter baselines of the new
/// registration (read right after publication).
struct EvtActivation {
    uint32_t slot;           ///< index of the pinned slot
    uint64_t gen;            ///< instance_id low 32 << 32 | bind_gen
    uint64_t base_missed;    ///< cnt.missed at activation
    uint64_t base_mit_viol;  ///< cnt.mit_viol at activation
};

/**
 * @brief Daemon-side owner of the L2 Event object /timpani_evt (LLD-008
 *        §5.6 protocols 1 and 5, P1).
 *
 * Creates a fresh object at start (any old object is unlinked first, no
 * closing sweep of the old one in P1), pins task names to slots, publishes
 * activation and deactivation through the pure protocol functions of
 * timpani_evt_shm.h and wakes the waiters of the slot. It is a component of
 * its own: /timpani_ttsched and TimerMaster are not involved.
 *
 * Writer calls (create, destroy, pin, activate, deactivate) are serialised
 * by an internal mutex. object() is for the DeadlineMonitor and the poller;
 * they must stop using it before destroy().
 */
class EvtShmOwner
{
  public:
    /// Name of the object the library maps (TIMPANI_EVT_SHM_PATH default).
    static constexpr const char* DEFAULT_SHM_NAME = "/timpani_evt";

    /// @param shm_name POSIX shm name; tests pass their own name so a
    ///                 running daemon's object is never touched.
    explicit EvtShmOwner(std::string shm_name = DEFAULT_SHM_NAME);
    ~EvtShmOwner();  ///< destroy()

    EvtShmOwner(const EvtShmOwner&) = delete;
    EvtShmOwner& operator=(const EvtShmOwner&) = delete;

    /// Unlinks any old object of the name, then creates, sizes, maps and
    /// formats a new one with a new nonzero instance_id. On failure the
    /// owner stays unavailable and the error is logged.
    EvtShmStatus create();

    /// Deactivates every active slot (KEEP_RUNNING: workers return from
    /// wait), unmaps and unlinks the object. Safe to call twice.
    void destroy();

    bool available() const;
    uint64_t instance_id() const;  ///< 0 when unavailable
    const std::string& shm_name() const { return shm_name_; }

    /// Mapped object, or nullptr when unavailable. Valid until destroy().
    timpani_evt_shm* object() const;

    /// Pins @task_name (1..15 bytes, no NUL) to a slot for the life of the
    /// object. Pinning a pinned name returns its slot again.
    EvtShmStatus pin(const std::string& task_name, uint32_t* slot_out);

    /// bind_gen the next activation of @task_name should use:
    /// lower 32 bits of the slot gen + 1. Reads only, publishes nothing.
    EvtShmStatus next_bind_gen(const std::string& task_name,
                               uint32_t* bind_gen_out) const;

    /// Protocol 1: closes what an earlier binding left, publishes
    /// @deadline_us (D), @mit_us (L2 period) and gen, marks the slot
    /// active and wakes its waiters. @out may be nullptr.
    EvtShmStatus activate(const std::string& task_name, uint32_t deadline_us,
                          uint32_t mit_us, uint32_t bind_gen,
                          EvtActivation* out);

    /// Protocol 5: no new post is accepted, QUEUED records are cancelled
    /// (RUNNING ones too under ABANDON_RUNNING), then waiters are woken.
    EvtShmStatus deactivate(const std::string& task_name,
                            timpani_evt_close_mode mode);

  private:
    EvtShmStatus slot_of_locked(const std::string& task_name,
                                uint32_t* slot_out) const;
    EvtShmStatus map_new_object_locked();
    void deactivate_all_locked();

    const std::string shm_name_;
    mutable std::mutex mu_;  // serializes the writer calls
    // Written under mu_; atomic so object() needs no lock.
    std::atomic<timpani_evt_shm*> shm_{nullptr};
};

}  // namespace node
}  // namespace timpani
