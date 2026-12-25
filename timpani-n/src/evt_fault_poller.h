// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

#include <atomic>
#include <condition_variable>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <map>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

#include "../../sample-apps/src/timpani_evt_shm.h"

namespace timpani {
namespace node {

/// Kind of an L2 fault report; the wiring maps it to node_control FaultType
/// DMISS or MIT_VIOLATION.
enum class EvtFaultKind { DMISS, MIT_VIOLATION };

const char* evt_fault_kind_text(EvtFaultKind kind);

/// One report to send to timpani-o (FaultInfo with this count).
struct EvtFaultReport {
    std::string task_name;
    EvtFaultKind kind;
    uint32_t count;
};

/// One active L2 source (LLD-008 §5.5 set_task_params plus on_activated).
struct EvtSourceParams {
    std::string task_name;   ///< task_id pinned in the slot
    uint32_t slot;           ///< EvtActivation.slot
    uint32_t period_us;      ///< CbsConfig.period_us = T_s, MIT window, > 0
    uint32_t current_limit;  ///< DMISS limit; 0 = no limit configured
    uint64_t base_missed;    ///< EvtActivation.base_missed
    uint64_t base_mit_viol;  ///< EvtActivation.base_mit_viol
};

/// Receives one log line (no trailing newline).
using EvtLogSink = std::function<void(const std::string&)>;

/// Default sink: writes the line to std::cerr.
void evt_log_to_stderr(const std::string& line);

/**
 * @brief Count path of FaultMonitor for L2 sources (LLD-008 §5.5, P1).
 *
 * Reads the cumulative slot counters cnt.missed, cnt.mit_viol and
 * cnt.overflow of the mapped Event object and turns their growth since
 * activation into reports. Clock-injected and without threads, so a test
 * can drive it tick by tick; safe to call from several threads.
 *
 * - DMISS: n = missed - base_missed. One report {DMISS, n} when n exceeds
 *   a nonzero current_limit, once per registration (DDR-012, the rule of
 *   FaultMonitor for TT). Without a limit misses are only logged. A report
 *   that could not be sent is made again at the next miss (rearm_dmiss()).
 * - MIT_VIOLATION: at most one report per T_s window per source, carrying
 *   the number of violations counted in that window.
 * - Queue overflow: one log line per tick in which cnt.overflow grew,
 *   never a report (node_control has no fault type for it).
 */
class EvtFaultTracker
{
  public:
    /// @param shm mapped Event object; must stay mapped while ticks run
    explicit EvtFaultTracker(timpani_evt_shm* shm,
                             EvtLogSink log = evt_log_to_stderr);

    EvtFaultTracker(const EvtFaultTracker&) = delete;
    EvtFaultTracker& operator=(const EvtFaultTracker&) = delete;

    /// Starts (or restarts, for a new generation) the registration of a
    /// source: baselines, window and DMISS state are reset. Returns false
    /// (and logs) for a null object, a bad name, slot or period.
    bool on_activated(const EvtSourceParams& params);

    /// Changes T_s and the DMISS limit of a known source (table update).
    /// Returns false (and logs) for an unknown source or a zero period.
    bool set_task_params(const std::string& task_name, uint32_t period_us,
                         uint32_t current_limit);

    /// Removes the source; no report is made for it afterwards, and an
    /// open MIT window is dropped. Unknown names are ignored.
    void clear_task(const std::string& task_name);

    /// The DMISS report of the source was not sent: the source reports
    /// again at its next miss while it is over its limit. A tick without
    /// a new miss reports nothing, so this is no retry timer. Returns
    /// false and changes nothing for an unknown source or one that has
    /// not reported in its registration.
    bool rearm_dmiss(const std::string& task_name);

    std::size_t source_count() const;

    /// One poll tick at @now_ns (any monotonic ns clock, used only for the
    /// MIT windows). Returns the reports to send, in source-name order.
    std::vector<EvtFaultReport> poll_tick(uint64_t now_ns);

  private:
    struct MitWindow {
        uint64_t start_ns = 0;
        uint64_t count = 0;
    };
    struct Source {
        uint32_t slot = 0;
        uint64_t period_ns = 0;
        uint32_t current_limit = 0;
        uint64_t base_missed = 0;
        uint64_t seen_missed = 0;    // last cnt.missed read, for the log
        uint64_t mit_accounted = 0;  // cnt.mit_viol already put in a window
        uint64_t seen_overflow = 0;  // last cnt.overflow read
        MitWindow mit;
        bool dmiss_reported = false;  // once per registration (DDR-012)
        bool dmiss_rearmed = false;   // report again, at the next miss
    };
    struct TickOut {
        std::vector<EvtFaultReport> reports;
        std::vector<std::string> logs;
    };

    void tick_source(const std::string& name, Source& src, uint64_t now_ns,
                     TickOut& out) const;
    void check_dmiss(const std::string& name, Source& src, uint64_t missed,
                     TickOut& out) const;
    void add_mit(const std::string& name, Source& src, uint64_t mit_viol,
                 uint64_t now_ns, TickOut& out) const;
    void flush_mit_if_elapsed(const std::string& name, Source& src,
                              uint64_t now_ns, TickOut& out) const;
    void check_overflow(const std::string& name, Source& src, uint64_t overflow,
                        TickOut& out) const;
    void emit(const std::vector<std::string>& lines) const;

    timpani_evt_shm* const shm_;
    const EvtLogSink log_;
    mutable std::mutex mu_;  // guards sources_; the sink runs unlocked
    std::map<std::string, Source> sources_;
};

/**
 * @brief Thread that runs EvtFaultTracker::poll_tick() every poll period
 *        on the steady clock and hands each report to a callback.
 *
 * Not a real-time path: the default scheduling policy is kept.
 */
class EvtFaultPoller
{
  public:
    /// Poll period. Candidate, LLD L-13 (FaultMonitor poll 100 ms).
    static constexpr uint64_t POLL_PERIOD_NS = 100000000;

    using ReportCallback = std::function<void(const EvtFaultReport&)>;

    EvtFaultPoller(EvtFaultTracker& tracker, ReportCallback callback,
                   uint64_t period_ns = POLL_PERIOD_NS,
                   EvtLogSink log = evt_log_to_stderr);
    ~EvtFaultPoller();  ///< stop()

    EvtFaultPoller(const EvtFaultPoller&) = delete;
    EvtFaultPoller& operator=(const EvtFaultPoller&) = delete;

    /// Returns false (and logs) without a callback, for a zero period, a
    /// running thread or a thread that cannot be created.
    bool start();

    /// Wakes the thread and waits for it. Safe to call twice.
    void stop();

    uint64_t ticks() const;  ///< ticks run since construction

  private:
    void loop();

    EvtFaultTracker& tracker_;
    const ReportCallback callback_;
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
