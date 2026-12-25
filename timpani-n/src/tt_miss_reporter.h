// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

#include <array>
#include <atomic>
#include <condition_variable>
#include <cstdint>
#include <functional>
#include <mutex>
#include <string>
#include <thread>

#include "evt_fault_poller.h"  // EvtLogSink
#include "tt_monitor_stats.h"
#include "tt_owner_table.h"

namespace timpani {
namespace node {

/// Receives @n new deadline misses of one TT task; the wiring calls
/// FaultMonitor::add_dmiss().
using TtDmissSink = std::function<void(uint64_t workload_hash,
                                       uint64_t task_hash, uint32_t n)>;

/// Counter line of one slot at most every this many ticks (1 s at 100 ms).
/// Candidate.
constexpr uint32_t COUNTER_LOG_TICKS = 10;

/**
 * @brief Count path of the TT miss reporter (feature 013 P1, LLD-013 §7).
 *
 * Hands the growth of late + expired of every TT task to the sink, under the
 * owner that the owner table gives, and writes the counters to the node log.
 * Counts of an owner that left, or that is retired, are only logged. It only
 * reads the statistics and the owner table, so the monitor never waits for it.
 *
 * No thread, no clock and no lock: the caller serializes tick() and
 * log_final(). An empty @log writes to std::cerr.
 */
class TtMissTracker
{
  public:
    /// @param stats, owners must outlive this object
    TtMissTracker(const TtMonitorStats& stats, const TtOwnerTable& owners,
                  TtDmissSink sink, EvtLogSink log = EvtLogSink());

    TtMissTracker(const TtMissTracker&) = delete;
    TtMissTracker& operator=(const TtMissTracker&) = delete;

    /// One reporter period over all slots.
    void tick();

    /// All counters after the monitor stopped. Never calls the sink.
    void log_final(uint64_t scans, uint64_t scan_overrun);

  private:
    /// What the tracker knows about one slot.
    struct Slot {
        uint32_t owner_epoch = 0;  // the hashes belong to this owner
        uint64_t workload_hash = 0;
        uint64_t task_hash = 0;
        uint32_t added = 0;           // part of missed() the sink already got
        uint32_t logged_epoch = 0;    // last prev owner that was handled
        bool unbound_logged = false;  // once per owner
        TtCounters logged;            // counters of the last counter line
        uint64_t next_line_tick = 0;  // no counter line before this tick
    };

    void tick_slot(uint32_t idx, Slot& slot);
    bool adopt_owner(uint32_t idx, uint32_t owner_epoch, Slot& slot) const;
    void add_growth(const TtTaskView& view, Slot& slot) const;
    void log_prev(uint32_t idx, const TtTaskView& view, Slot& slot) const;
    void log_unbound(uint32_t idx, const TtTaskView& view, Slot& slot) const;
    void log_changed(uint32_t idx, const TtTaskView& view, Slot& slot) const;
    void log_counters(const char* what, uint32_t idx, const Slot& slot,
                      uint32_t owner_epoch, const TtCounters& counters) const;

    const TtMonitorStats& stats_;
    const TtOwnerTable& owners_;
    const TtDmissSink sink_;
    const EvtLogSink log_;
    uint64_t ticks_ = 0;
    std::array<Slot, TIMPANI_MAX_TASKS> slots_{};
};

/**
 * @brief Thread that calls a tick function every period on the steady clock
 *        (model: EvtFaultPoller).
 *
 * Not on the detection path: the default scheduling policy is kept, so it runs
 * below the monitor. An empty @log writes to std::cerr.
 */
class TtMissReporter
{
  public:
    static constexpr uint64_t REPORT_PERIOD_NS = 100000000;  // candidate

    TtMissReporter(std::function<void()> tick,
                   uint64_t period_ns = REPORT_PERIOD_NS,
                   EvtLogSink log = EvtLogSink());
    ~TtMissReporter();  ///< stop()

    TtMissReporter(const TtMissReporter&) = delete;
    TtMissReporter& operator=(const TtMissReporter&) = delete;

    /// Returns false (and logs) without a tick function, for a zero period, a
    /// running thread or a thread that cannot be created.
    bool start();

    /// Wakes the thread and waits for it. Safe to call twice.
    void stop();

    uint64_t ticks() const;  ///< ticks run since construction

  private:
    void loop();

    const std::function<void()> tick_;
    const uint64_t period_ns_;
    const EvtLogSink log_;

    std::mutex control_mu_;  // serializes start() and stop(); guards thread_
    std::thread thread_;
    std::mutex wait_mu_;  // guards stop_requested_ for the wait
    std::condition_variable wait_cv_;
    bool stop_requested_ = false;
    std::atomic<uint64_t> ticks_{0};
};

}  // namespace node
}  // namespace timpani
