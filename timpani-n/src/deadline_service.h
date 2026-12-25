// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

#include <cstdint>
#include <functional>
#include <memory>
#include <string>

#include "deadline_monitor.h"
#include "evt_deadline_source.h"
#include "evt_runtime.h"
#include "tt_deadline_source.h"
#include "tt_miss_reporter.h"
#include "tt_monitor_stats.h"
#include "tt_owner_table.h"
#include "tt_release_log.h"
#include "ttjob_shm_owner.h"

namespace timpani {
namespace node {

/// One completed step of DeadlineService::start() or stop().
enum class DeadlineServiceStep {
    EVENT_OBJECT_CREATED,
    MONITOR_STARTED,
    POLLER_STARTED,
    MISS_REPORTER_STARTED,
    POLLER_STOPPED,
    MISS_REPORTER_STOPPED,
    MONITOR_STOPPED,
    EVENT_OBJECT_REMOVED,
    COMPLETION_OBJECT_DEACTIVATED,
};

/// Settings of a DeadlineService; the defaults are the daemon's.
struct DeadlineServiceConfig {
    uint64_t scan_period_ns = DeadlineMonitor::SCAN_PERIOD_NS;
    int monitor_priority = DeadlineMonitor::FIFO_PRIORITY;
    uint64_t report_period_ns = TtMissReporter::REPORT_PERIOD_NS;
    EvtLogSink log;  ///< empty = stderr
    /// Called after each completed step, in the thread that called start()
    /// or stop(), with no lock held. Empty = none; for the test of the order.
    std::function<void(DeadlineServiceStep)> on_step;
};

/**
 * @brief Start and stop rules of the deadline monitor and its reporters
 *        (feature 013 P1, LLD-013 §7), in both Timer Master modes.
 *
 * Start: Event object, monitor, then the Event poller and the TT miss
 * reporter. Stop: the reporters, the monitor, then both objects, because the
 * monitor reads the raw mappings. The last counters go to the node log after
 * the monitor has stopped; nothing goes to the sink then.
 *
 * Not thread-safe: one thread calls start(), stop() and monitor().
 */
class DeadlineService
{
  public:
    /// All references must outlive this object. @p jobs may hold no object:
    /// every TT task is then unbound. Nothing is owned except the sources,
    /// the statistics, the monitor and the reporter.
    /// @param evt  null: no Event runtime (011 Phase 0 mode)
    /// @param sink called in the thread of the TT miss reporter
    DeadlineService(const TtReleaseLog& log, const TtOwnerTable& owners,
                    TtJobShmOwner& jobs, EvtRuntime* evt, TtDmissSink sink,
                    DeadlineServiceConfig config = DeadlineServiceConfig());
    ~DeadlineService();  ///< stop()

    DeadlineService(const DeadlineService&) = delete;
    DeadlineService& operator=(const DeadlineService&) = delete;

    /// True when the monitor runs; a missing Event object, Event poller or
    /// miss reporter is only logged. Call once, after the completion object
    /// was created and before the first table can arrive.
    bool start();

    /// Stops the threads and removes or deactivates both objects. Safe to
    /// call twice.
    void stop();

    /// For inspection. Null before start() and after stop().
    const DeadlineMonitor* monitor() const { return monitor_.get(); }

  private:
    void create_event_object();
    void remove_event_object();
    bool start_monitor();
    void stop_monitor();
    bool start_event_poller();
    void start_miss_reporter();
    void stop_reporters();
    void log_monitor_errors();
    void log(const std::string& line) const;
    void step_done(DeadlineServiceStep step) const;

    const TtReleaseLog& release_log_;
    const TtOwnerTable& owners_;
    TtJobShmOwner& jobs_;
    EvtRuntime* const evt_;
    const DeadlineServiceConfig config_;

    TtMonitorStats stats_;
    TtMissTracker tracker_;
    std::unique_ptr<TtDeadlineSource> tt_source_;
    std::unique_ptr<EvtDeadlineSource> evt_source_;  // null: no Event object
    std::unique_ptr<DeadlineMonitor> monitor_;       // uses the sources
    std::unique_ptr<TtMissReporter> reporter_;  // uses tracker_ and monitor_
    bool start_called_ = false;
    bool poller_running_ = false;
    // Totals of the stopped monitors: start() can replace the first one.
    uint64_t scans_ = 0;
    uint64_t scan_overrun_ = 0;
    // Used by the reporter thread while it runs, else by the caller of stop().
    bool clock_error_logged_ = false;
    bool sleep_error_logged_ = false;
};

}  // namespace node
}  // namespace timpani
