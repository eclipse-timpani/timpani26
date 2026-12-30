// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#include "deadline_service.h"

#include <cstring>
#include <iostream>
#include <utility>
#include <vector>

namespace timpani {
namespace node {

namespace {

constexpr const char* LOG_PREFIX = "[DeadlineService] ";

}  // namespace

DeadlineService::DeadlineService(const TtReleaseLog& log,
                                 const TtOwnerTable& owners,
                                 TtJobShmOwner& jobs, EvtRuntime* evt,
                                 TtDmissSink sink, DeadlineServiceConfig config)
    : release_log_(log),
      owners_(owners),
      jobs_(jobs),
      evt_(evt),
      config_(std::move(config)),
      tracker_(stats_, owners_, std::move(sink), config_.log)
{
}

DeadlineService::~DeadlineService() { stop(); }

bool DeadlineService::start()
{
    if (start_called_) {
        log("not started: start() was already called");
        return false;
    }
    start_called_ = true;

    tt_source_.reset(new TtDeadlineSource(release_log_, owners_, jobs_.object(),
                                          stats_));
    create_event_object();
    if (!start_monitor()) {
        // An Event object without a monitor would hide every Event miss.
        remove_event_object();
        return false;
    }
    if (evt_source_ != nullptr && !start_event_poller()) {
        // Nobody would report the Event misses, so the object has to go. The
        // source list of a running monitor is fixed: a new monitor goes on
        // with the same TT source, which keeps its state.
        stop_monitor();
        remove_event_object();
        if (!start_monitor()) return false;
    }
    start_miss_reporter();
    return true;
}

void DeadlineService::stop()
{
    stop_reporters();
    const bool had_monitor = monitor_ != nullptr;
    if (had_monitor) stop_monitor();
    remove_event_object();
    if (jobs_.object() != nullptr) {
        jobs_.deactivate();
        step_done(DeadlineServiceStep::COMPLETION_OBJECT_DEACTIVATED);
    }
    // The reporter did not see the last scans. This only logs.
    if (had_monitor) tracker_.log_final(scans_, scan_overrun_);
}

void DeadlineService::create_event_object()
{
    // The runtime logs a failure; the monitor then has the TT source only.
    if (evt_ == nullptr || !evt_->create_object()) return;
    evt_source_.reset(new EvtDeadlineSource(evt_->scan_object()));
    step_done(DeadlineServiceStep::EVENT_OBJECT_CREATED);
}

// Only without a running monitor and poller: both use the raw mapping.
void DeadlineService::remove_event_object()
{
    if (evt_source_ == nullptr) return;
    evt_source_.reset();
    evt_->remove_object();
    step_done(DeadlineServiceStep::EVENT_OBJECT_REMOVED);
}

bool DeadlineService::start_monitor()
{
    std::vector<DeadlineSource*> sources{tt_source_.get()};
    if (evt_source_ != nullptr) sources.push_back(evt_source_.get());
    monitor_.reset(new DeadlineMonitor(
        std::move(sources), config_.scan_period_ns, config_.monitor_priority));
    if (!monitor_->start()) {
        monitor_.reset();
        log("deadline monitor did not start: no deadline is judged, TT and CBS"
            " run on");
        return false;
    }
    step_done(DeadlineServiceStep::MONITOR_STARTED);
    return true;
}

void DeadlineService::stop_monitor()
{
    monitor_->stop();
    scans_ += monitor_->scans();
    scan_overrun_ += monitor_->scan_overrun();
    log_monitor_errors();
    step_done(DeadlineServiceStep::MONITOR_STOPPED);
    monitor_.reset();
}

bool DeadlineService::start_event_poller()
{
    if (!evt_->start_poller()) return false;  // logged by the runtime
    poller_running_ = true;
    step_done(DeadlineServiceStep::POLLER_STARTED);
    return true;
}

void DeadlineService::start_miss_reporter()
{
    reporter_.reset(new TtMissReporter(
        [this] {
            tracker_.tick();
            log_monitor_errors();
        },
        config_.report_period_ns, config_.log));
    if (!reporter_->start()) {
        reporter_.reset();
        log("TT miss reporter did not start: TT misses are counted, but not"
            " reported");
        return;
    }
    step_done(DeadlineServiceStep::MISS_REPORTER_STARTED);
}

void DeadlineService::stop_reporters()
{
    if (poller_running_) {
        evt_->stop_poller();
        poller_running_ = false;
        step_done(DeadlineServiceStep::POLLER_STOPPED);
    }
    if (reporter_ != nullptr) {
        reporter_->stop();
        reporter_.reset();
        step_done(DeadlineServiceStep::MISS_REPORTER_STOPPED);
    }
}

// The scan thread only stores its errors, so that it never writes a line.
void DeadlineService::log_monitor_errors()
{
    const int clock_error = monitor_->clock_error();
    if (clock_error != 0 && !clock_error_logged_) {
        clock_error_logged_ = true;
        log(std::string("deadline monitor: clock read failed (") +
            std::strerror(clock_error) + "), scans are skipped while it fails");
    }
    const int sleep_error = monitor_->sleep_error();
    if (sleep_error != 0 && !sleep_error_logged_) {
        sleep_error_logged_ = true;
        log(std::string("deadline monitor: sleep failed (") +
            std::strerror(sleep_error) + "), the scan period is not exact");
    }
}

void DeadlineService::log(const std::string& line) const
{
    if (config_.log) {
        config_.log(LOG_PREFIX + line);
        return;
    }
    std::cerr << LOG_PREFIX + line + "\n" << std::flush;
}

void DeadlineService::step_done(DeadlineServiceStep step) const
{
    if (config_.on_step) config_.on_step(step);
}

}  // namespace node
}  // namespace timpani
