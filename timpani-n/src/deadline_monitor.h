// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

#include <atomic>
#include <cstdint>
#include <mutex>
#include <thread>
#include <vector>

#include "../../sample-apps/src/timpani_evt_shm.h"
#include "deadline_source.h"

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

/// True for a scan that starts more than one period late. next_ns 0 = no plan
/// (the first scan, and the first one after a failed clock read).
constexpr bool dm_scan_overran(uint64_t next_ns, uint64_t now_ns,
                               uint64_t period_ns)
{
    return next_ns != 0 && now_ns > next_ns + period_ns;
}

/**
 * @brief Thread that scans a list of deadline sources every scan period on
 *        CLOCK_MONOTONIC (absolute sleeps, no signals). LLD-013 §4.1.
 *
 * It does not wait for a completion: a miss of a queued, running,
 * preempted or throttled Job is found within one period after t_dl plus
 * the thread's wake-up jitter. One scan passes one pair of clock reads
 * (CLOCK_MONOTONIC, CLOCK_TAI) to every source. The scan path writes no log
 * line; see clock_error() and sleep_error().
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
     * @param sources       scanned in this order; not owned, must outlive the
     *                      monitor. An Event source is not needed: a node
     *                      without the Event object has the TT source only.
     * @param period_ns     scan period, > 0
     * @param fifo_priority SCHED_FIFO priority, or NO_RT_PRIORITY
     */
    explicit DeadlineMonitor(std::vector<DeadlineSource*> sources,
                             uint64_t period_ns = SCAN_PERIOD_NS,
                             int fifo_priority = FIFO_PRIORITY);
    ~DeadlineMonitor();  ///< stop()

    DeadlineMonitor(const DeadlineMonitor&) = delete;
    DeadlineMonitor& operator=(const DeadlineMonitor&) = delete;

    /// Starts the scan thread. Returns false (and logs) for an empty list, a
    /// null source, a zero period, a running thread or a thread that cannot
    /// be created.
    bool start();

    /// Stops the thread and waits for it (at most one period). Safe to
    /// call twice.
    void stop();

    uint64_t scans() const;         ///< scans done since construction
    uint64_t scan_overrun() const;  ///< scans that started > 1 period late
    uint64_t marked_total() const;  ///< sum of marked_total() of the sources

    /// errno of the first failed clock read / sleep, 0 = none. The scan thread
    /// only stores them; a thread outside the detection path (the TT miss
    /// reporter) writes the log line.
    int clock_error() const;
    int sleep_error() const;

  private:
    void loop();
    uint64_t scan_once(uint64_t next_ns);
    void wait_until(uint64_t next_ns);
    void apply_rt_priority() const;

    const std::vector<DeadlineSource*> sources_;
    const uint64_t period_ns_;
    const int fifo_priority_;

    std::mutex control_mu_;  // serializes start() and stop(); guards thread_
    std::thread thread_;
    std::atomic<bool> running_{false};
    std::atomic<uint64_t> scans_{0};
    std::atomic<uint64_t> scan_overrun_{0};
    std::atomic<int> clock_error_{0};
    std::atomic<int> sleep_error_{0};
};

}  // namespace node
}  // namespace timpani
