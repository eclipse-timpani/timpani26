// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#include "tt_miss_reporter.h"

#include <chrono>
#include <iostream>
#include <sstream>
#include <system_error>
#include <utility>

namespace timpani {
namespace node {

namespace {

constexpr const char* LOG_PREFIX = "[TtMissReporter] ";

// evt_log_to_stderr() puts the name of the Event poller before the line, so an
// empty sink gets a writer of its own; the lines carry their prefix already.
EvtLogSink sink_or_stderr(EvtLogSink log)
{
    if (log) return log;
    return [](const std::string& line) { std::cerr << line << std::endl; };
}

// The counters that show a miss or a lost verdict. released and on_time grow
// all the time, and unbound has a line of its own.
bool has_new_finding(const TtCounters& now, const TtCounters& logged)
{
    return now.late != logged.late || now.expired != logged.expired ||
           now.unjudged != logged.unjudged ||
           now.closed_by_update != logged.closed_by_update;
}

bool is_zero(const TtCounters& counters) { return counters == TtCounters{}; }

}  // namespace

// ---- TtMissTracker ----

TtMissTracker::TtMissTracker(const TtMonitorStats& stats,
                             const TtOwnerTable& owners, TtDmissSink sink,
                             EvtLogSink log)
    : stats_(stats),
      owners_(owners),
      sink_(std::move(sink)),
      log_(sink_or_stderr(std::move(log)))
{
}

void TtMissTracker::tick()
{
    for (uint32_t i = 0; i < TIMPANI_MAX_TASKS; ++i) tick_slot(i, slots_[i]);
    ++ticks_;
}

void TtMissTracker::tick_slot(uint32_t idx, Slot& slot)
{
    TtTaskView view;
    if (!stats_.task(idx).read(&view)) return;  // look again in the next tick

    // Before the new owner is taken over: the slot may still hold the hashes
    // of the owner that left.
    log_prev(idx, view, slot);
    if (!adopt_owner(idx, view.owner_epoch, slot)) return;
    add_growth(view, slot);
    log_unbound(idx, view, slot);
    log_changed(idx, view, slot);
}

// True when the slot holds the identity of @owner_epoch. False while the owner
// table shows another owner than the scan saw, or is being written.
bool TtMissTracker::adopt_owner(uint32_t idx, uint32_t owner_epoch,
                                Slot& slot) const
{
    if (slot.owner_epoch == owner_epoch) return true;

    TtOwnerView owner;
    bool has_entry = false;
    for (uint32_t i = 0; i < STATS_READ_TRIES && !has_entry; ++i) {
        has_entry = owners_.read(idx, &owner);
    }
    if (!has_entry || owner.owner_epoch != owner_epoch) return false;

    Slot next;
    next.owner_epoch = owner_epoch;
    next.workload_hash = owner.workload_hash;
    next.task_hash = owner.task_hash;
    // These two belong to the slot, not to the owner.
    next.logged_epoch = slot.logged_epoch;
    next.next_line_tick = slot.next_line_tick;
    slot = next;
    return true;
}

void TtMissTracker::add_growth(const TtTaskView& view, Slot& slot) const
{
    if (view.retired) return;  // the owner left; prev brings its counters
    const uint32_t missed = view.counters.missed();
    const auto growth = static_cast<int32_t>(missed - slot.added);
    if (growth <= 0) return;
    slot.added = missed;
    if (sink_) {
        sink_(slot.workload_hash, slot.task_hash,
              static_cast<uint32_t>(growth));
    }
}

void TtMissTracker::log_prev(uint32_t idx, const TtTaskView& view,
                             Slot& slot) const
{
    if (view.prev_epoch == slot.logged_epoch) return;
    slot.logged_epoch = view.prev_epoch;
    if (is_zero(view.prev)) return;
    log_counters("TT counters of the owner that left:", idx, slot,
                 view.prev_epoch, view.prev);
}

void TtMissTracker::log_unbound(uint32_t idx, const TtTaskView& view,
                                Slot& slot) const
{
    if (slot.unbound_logged || view.counters.unbound == 0) return;
    slot.unbound_logged = true;
    log_counters("TT task unbound:", idx, slot, view.owner_epoch,
                 view.counters);
}

// Compares with the last line, not with the last tick, so a change that the
// rate limit holds back is written as soon as the next line is allowed.
void TtMissTracker::log_changed(uint32_t idx, const TtTaskView& view,
                                Slot& slot) const
{
    if (ticks_ < slot.next_line_tick) return;
    if (!has_new_finding(view.counters, slot.logged)) return;
    slot.logged = view.counters;
    slot.next_line_tick = ticks_ + COUNTER_LOG_TICKS;
    log_counters("TT counters:", idx, slot, view.owner_epoch, view.counters);
}

void TtMissTracker::log_counters(const char* what, uint32_t idx,
                                 const Slot& slot, uint32_t owner_epoch,
                                 const TtCounters& counters) const
{
    std::ostringstream line;
    line << LOG_PREFIX << what << " idx=" << idx;
    // Never the hashes of another owner.
    if (slot.owner_epoch == owner_epoch) {
        line << std::hex << " workload_hash=0x" << slot.workload_hash
             << " task_hash=0x" << slot.task_hash << std::dec;
    }
    line << " owner_epoch=" << owner_epoch << " released=" << counters.released
         << " on_time=" << counters.on_time << " late=" << counters.late
         << " expired=" << counters.expired << " unjudged=" << counters.unjudged
         << " closed_by_update=" << counters.closed_by_update
         << " unbound=" << counters.unbound;
    log_(line.str());
}

void TtMissTracker::log_final(uint64_t scans, uint64_t scan_overrun)
{
    for (uint32_t i = 0; i < TIMPANI_MAX_TASKS; ++i) {
        Slot& slot = slots_[i];
        TtTaskView view;
        if (!stats_.task(i).read(&view)) {
            log_(std::string(LOG_PREFIX) +
                 "TT final counters not readable: idx=" + std::to_string(i));
            continue;
        }
        log_prev(i, view, slot);
        // Without the owner the counters are still logged, without hashes.
        adopt_owner(i, view.owner_epoch, slot);
        if (is_zero(view.counters)) continue;
        log_counters("TT final counters:", i, slot, view.owner_epoch,
                     view.counters);
    }
    log_(std::string(LOG_PREFIX) + "TT monitor: scans=" +
         std::to_string(scans) +
         " scan_overrun=" + std::to_string(scan_overrun));
}

// ---- TtMissReporter ----

TtMissReporter::TtMissReporter(std::function<void()> tick, uint64_t period_ns,
                               EvtLogSink log)
    : tick_(std::move(tick)),
      period_ns_(period_ns),
      log_(sink_or_stderr(std::move(log)))
{
}

TtMissReporter::~TtMissReporter() { stop(); }

bool TtMissReporter::start()
{
    std::lock_guard<std::mutex> control(control_mu_);
    const std::string refused = std::string(LOG_PREFIX) + "not started: ";
    if (!tick_ || period_ns_ == 0 || thread_.joinable()) {
        log_(refused + (!tick_            ? "no tick function"
                        : period_ns_ == 0 ? "report period is 0"
                                          : "already running"));
        return false;
    }
    {
        std::lock_guard<std::mutex> lock(wait_mu_);
        stop_requested_ = false;
    }
    try {
        thread_ = std::thread(&TtMissReporter::loop, this);
    } catch (const std::system_error& e) {
        log_(refused + "thread creation failed: " + e.what());
        return false;
    }
    return true;
}

void TtMissReporter::stop()
{
    std::lock_guard<std::mutex> control(control_mu_);
    if (!thread_.joinable()) return;
    {
        std::lock_guard<std::mutex> lock(wait_mu_);
        stop_requested_ = true;
    }
    wait_cv_.notify_all();
    thread_.join();
}

uint64_t TtMissReporter::ticks() const { return ticks_.load(); }

void TtMissReporter::loop()
{
    const auto period = std::chrono::nanoseconds(period_ns_);
    auto next = std::chrono::steady_clock::now();
    for (;;) {
        tick_();
        ticks_.fetch_add(1);

        // Fixed schedule; after an overrun it restarts from now.
        next += period;
        const auto now = std::chrono::steady_clock::now();
        if (next < now) next = now + period;
        std::unique_lock<std::mutex> lock(wait_mu_);
        if (wait_cv_.wait_until(lock, next, [this] { return stop_requested_; }))
            return;
    }
}

}  // namespace node
}  // namespace timpani
