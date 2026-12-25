// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#include "evt_fault_poller.h"

#include <chrono>
#include <iostream>
#include <limits>
#include <sstream>
#include <system_error>
#include <utility>

namespace timpani {
namespace node {

namespace {

constexpr const char* LOG_PREFIX = "[EvtFaultPoller] ";

// FaultInfo.count is 32 bits; a larger count is sent as the maximum.
uint32_t clamp_count(uint64_t n)
{
    constexpr uint64_t MAX = std::numeric_limits<uint32_t>::max();
    return static_cast<uint32_t>(n < MAX ? n : MAX);
}

// Counters only ever grow; a value below the reference reads as 0 growth.
uint64_t growth(uint64_t now_value, uint64_t ref)
{
    return now_value > ref ? now_value - ref : 0;
}

uint64_t period_to_ns(uint32_t period_us)
{
    return static_cast<uint64_t>(period_us) * TIMPANI_EVT_NS_PER_US;
}

uint64_t steady_now_ns()
{
    const auto d = std::chrono::steady_clock::now().time_since_epoch();
    return static_cast<uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(d).count());
}

}  // namespace

const char* evt_fault_kind_text(EvtFaultKind kind)
{
    switch (kind) {
        case EvtFaultKind::DMISS:
            return "DMISS";
        case EvtFaultKind::MIT_VIOLATION:
            return "MIT_VIOLATION";
    }
    return "UNKNOWN";
}

void evt_log_to_stderr(const std::string& line)
{
    std::cerr << LOG_PREFIX << line << std::endl;
}

// ---- EvtFaultTracker ----

EvtFaultTracker::EvtFaultTracker(timpani_evt_shm* shm, EvtLogSink log)
    : shm_(shm), log_(log ? std::move(log) : EvtLogSink(evt_log_to_stderr))
{
}

bool EvtFaultTracker::on_activated(const EvtSourceParams& p)
{
    std::string why;
    if (shm_ == nullptr)
        why = "no Event object";
    else if (p.task_name.empty() ||
             timpani_evt_name_len(p.task_name.c_str()) != p.task_name.size())
        why = "task name must be 1..15 bytes";
    else if (p.slot >= TIMPANI_EVT_SLOTS)
        why = "slot out of range";
    else if (p.period_us == 0)
        why = "period_us is 0";
    if (!why.empty()) {
        log_("L2 source not tracked: task=" + p.task_name + ": " + why);
        return false;
    }

    // A new registration: every per-registration state starts again.
    Source src;
    src.slot = p.slot;
    src.period_ns = period_to_ns(p.period_us);
    src.current_limit = p.current_limit;
    src.base_missed = p.base_missed;
    src.seen_missed = p.base_missed;
    src.mit_accounted = p.base_mit_viol;
    // Overflow has no baseline in EvtActivation; read it here so earlier
    // overflows are not logged as new.
    src.seen_overflow = timpani_evt_ld64(&shm_->slots[p.slot].cnt.overflow);

    std::lock_guard<std::mutex> lock(mu_);
    sources_[p.task_name] = src;
    return true;
}

bool EvtFaultTracker::set_task_params(const std::string& task_name,
                                      uint32_t period_us,
                                      uint32_t current_limit)
{
    {
        std::lock_guard<std::mutex> lock(mu_);
        auto it = sources_.find(task_name);
        if (it != sources_.end() && period_us != 0) {
            it->second.period_ns = period_to_ns(period_us);
            it->second.current_limit = current_limit;
            return true;
        }
    }
    log_("L2 task params not set: task=" + task_name +
         (period_us == 0 ? ": period_us is 0" : ": unknown source"));
    return false;
}

void EvtFaultTracker::clear_task(const std::string& task_name)
{
    std::lock_guard<std::mutex> lock(mu_);
    sources_.erase(task_name);
}

bool EvtFaultTracker::rearm_dmiss(const std::string& task_name)
{
    std::lock_guard<std::mutex> lock(mu_);
    const auto it = sources_.find(task_name);
    if (it == sources_.end() || !it->second.dmiss_reported) return false;
    it->second.dmiss_reported = false;
    it->second.dmiss_rearmed = true;
    return true;
}

std::size_t EvtFaultTracker::source_count() const
{
    std::lock_guard<std::mutex> lock(mu_);
    return sources_.size();
}

std::vector<EvtFaultReport> EvtFaultTracker::poll_tick(uint64_t now_ns)
{
    TickOut out;
    {
        std::lock_guard<std::mutex> lock(mu_);
        if (shm_ != nullptr) {
            for (auto& entry : sources_)
                tick_source(entry.first, entry.second, now_ns, out);
        }
    }
    emit(out.logs);
    return std::move(out.reports);
}

void EvtFaultTracker::tick_source(const std::string& name, Source& src,
                                  uint64_t now_ns, TickOut& out) const
{
    // The active flag is not looked at: a Job of a deactivated source can
    // still be marked late, and its count belongs to this registration.
    const timpani_evt_cnt& cnt = shm_->slots[src.slot].cnt;
    const uint64_t missed = timpani_evt_ld64(&cnt.missed);
    const uint64_t mit_viol = timpani_evt_ld64(&cnt.mit_viol);
    const uint64_t overflow = timpani_evt_ld64(&cnt.overflow);

    check_dmiss(name, src, missed, out);
    add_mit(name, src, mit_viol, now_ns, out);
    flush_mit_if_elapsed(name, src, now_ns, out);  // LLD §5.5 step (4)
    check_overflow(name, src, overflow, out);
}

// DDR-012 as FaultMonitor applies it to TT: report once when the count of
// the registration exceeds a nonzero current_limit; no limit = log only.
// Checked every tick (LLD §5.5), so a lowered limit also takes effect.
// A re-armed source (its report was not sent) waits for its next miss.
void EvtFaultTracker::check_dmiss(const std::string& name, Source& src,
                                  uint64_t missed, TickOut& out) const
{
    const bool grew = missed > src.seen_missed;
    const uint64_t n = growth(missed, src.base_missed);
    const bool exceeded = src.current_limit != 0 && n > src.current_limit;
    const bool report_waits = src.dmiss_reported || src.dmiss_rearmed;
    if (grew) src.seen_missed = missed;
    if (!grew && (!exceeded || report_waits)) return;

    std::ostringstream line;
    line << "L2 dmiss: task=" << name << " dmiss=" << n;
    if (src.current_limit == 0) {
        line << " (no limit configured)";
    } else if (!exceeded) {
        line << "/" << src.current_limit << " within limit";
    } else if (src.dmiss_reported) {
        line << "/" << src.current_limit << " already reported";
    } else {
        src.dmiss_reported = true;
        // Not read while dmiss_reported is set; cleared so that the two
        // marks never hold together.
        src.dmiss_rearmed = false;
        line << "/" << src.current_limit << " limit exceeded, reported";
        out.reports.push_back({name, EvtFaultKind::DMISS, clamp_count(n)});
    }
    out.logs.push_back(line.str());
}

// LLD §5.5 add_mit: flush an elapsed window first, then add the growth.
void EvtFaultTracker::add_mit(const std::string& name, Source& src,
                              uint64_t mit_viol, uint64_t now_ns,
                              TickOut& out) const
{
    const uint64_t delta = growth(mit_viol, src.mit_accounted);
    if (delta == 0) return;
    src.mit_accounted = mit_viol;
    flush_mit_if_elapsed(name, src, now_ns, out);
    if (src.mit.count == 0) src.mit.start_ns = now_ns;
    src.mit.count += delta;
}

void EvtFaultTracker::flush_mit_if_elapsed(const std::string& name, Source& src,
                                           uint64_t now_ns, TickOut& out) const
{
    if (src.mit.count == 0) return;
    if (growth(now_ns, src.mit.start_ns) < src.period_ns) return;
    out.reports.push_back(
        {name, EvtFaultKind::MIT_VIOLATION, clamp_count(src.mit.count)});
    src.mit = MitWindow{};
}

// No FaultType exists for overflow: one daemon log line per growth.
void EvtFaultTracker::check_overflow(const std::string& name, Source& src,
                                     uint64_t overflow, TickOut& out) const
{
    if (overflow <= src.seen_overflow) return;
    std::ostringstream line;
    line << "L2 queue overflow: task=" << name << " overflow +"
         << overflow - src.seen_overflow << ", total " << overflow;
    src.seen_overflow = overflow;
    out.logs.push_back(line.str());
}

void EvtFaultTracker::emit(const std::vector<std::string>& lines) const
{
    for (const auto& line : lines) log_(line);
}

// ---- EvtFaultPoller ----

EvtFaultPoller::EvtFaultPoller(EvtFaultTracker& tracker,
                               ReportCallback callback, uint64_t period_ns,
                               EvtLogSink log)
    : tracker_(tracker),
      callback_(std::move(callback)),
      period_ns_(period_ns),
      log_(log ? std::move(log) : EvtLogSink(evt_log_to_stderr))
{
}

EvtFaultPoller::~EvtFaultPoller() { stop(); }

bool EvtFaultPoller::start()
{
    std::lock_guard<std::mutex> control(control_mu_);
    if (!callback_ || period_ns_ == 0 || thread_.joinable()) {
        log_(!callback_        ? "poller not started: no report callback"
             : period_ns_ == 0 ? "poller not started: poll period is 0"
                               : "poller not started: already running");
        return false;
    }
    {
        std::lock_guard<std::mutex> lock(wait_mu_);
        stop_requested_ = false;
    }
    try {
        thread_ = std::thread(&EvtFaultPoller::loop, this);
    } catch (const std::system_error& e) {
        log_(std::string("poller not started: thread creation failed: ") +
             e.what());
        return false;
    }
    return true;
}

void EvtFaultPoller::stop()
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

uint64_t EvtFaultPoller::ticks() const { return ticks_.load(); }

void EvtFaultPoller::loop()
{
    const auto period = std::chrono::nanoseconds(period_ns_);
    auto next = std::chrono::steady_clock::now();
    for (;;) {
        for (const auto& report : tracker_.poll_tick(steady_now_ns()))
            callback_(report);  // outside every lock of the tracker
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
