// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

#include <atomic>
#include <cstdint>
#include <mutex>
#include <thread>

#include "../../sample-apps/src/timpani_evt_shm.h"

namespace timpani {
namespace node {

/**
 * @brief One deadline scan of the Event object (LLD-008 §5.9, P1).
 *
 * Applies the shared rule timpani_evt_shm_mark_missed to every record of
 * every pinned slot with the single time @now_ns (CLOCK_MONOTONIC). The
 * slot's active flag is not looked at: a RUNNING record of a deactivated
 * source stays monitored; records of an earlier binding are left alone by
 * the rule itself. Pure: no system call, no allocation.
 *
 * @return number of records this scan marked MISSED (each raised
 *         cnt.missed once); 0 for a null object.
 */
uint32_t deadline_scan(timpani_evt_shm* shm, uint64_t now_ns);

/**
 * @brief Thread that runs deadline_scan() every scan period on
 *        CLOCK_MONOTONIC (absolute sleeps, no signals).
 *
 * It does not wait for a completion: a miss of a queued, running,
 * preempted or throttled Job is found within one period after t_dl plus
 * the thread's wake-up jitter.
 */
class DeadlineMonitor
{
  public:
    /// Scan period. Candidate, LLD L-13 (DL_SCAN_PERIOD 1 ms).
    static constexpr uint64_t SCAN_PERIOD_NS = 1000000;
    /// SCHED_FIFO priority. Candidate, LLD L-13 (below Replenisher 98).
    static constexpr int FIFO_PRIORITY = 97;
    /// Priority that leaves the thread in the default scheduling policy.
    static constexpr int NO_RT_PRIORITY = 0;

    /**
     * @param shm           mapped Event object; must stay mapped until
     *                      stop() returns
     * @param period_ns     scan period, > 0
     * @param fifo_priority SCHED_FIFO priority, or NO_RT_PRIORITY
     */
    explicit DeadlineMonitor(timpani_evt_shm* shm,
                             uint64_t period_ns = SCAN_PERIOD_NS,
                             int fifo_priority = FIFO_PRIORITY);
    ~DeadlineMonitor();  ///< stop()

    DeadlineMonitor(const DeadlineMonitor&) = delete;
    DeadlineMonitor& operator=(const DeadlineMonitor&) = delete;

    /// Starts the scan thread. Returns false (and logs) for a null object,
    /// a zero period, a running thread or a thread that cannot be created.
    bool start();

    /// Stops the thread and waits for it (at most one period). Safe to
    /// call twice.
    void stop();

    uint64_t scans() const;         ///< scans done since construction
    uint64_t marked_total() const;  ///< records marked since construction

  private:
    void loop();
    void apply_rt_priority() const;

    timpani_evt_shm* const shm_;
    const uint64_t period_ns_;
    const int fifo_priority_;

    std::mutex control_mu_;  // serializes start() and stop(); guards thread_
    std::thread thread_;
    std::atomic<bool> running_{false};
    std::atomic<uint64_t> scans_{0};
    std::atomic<uint64_t> marked_total_{0};
};

}  // namespace node
}  // namespace timpani
