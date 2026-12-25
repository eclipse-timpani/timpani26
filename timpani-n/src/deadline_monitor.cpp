// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#include "deadline_monitor.h"

#include <pthread.h>
#include <sched.h>
#include <time.h>

#include <algorithm>
#include <cerrno>
#include <cstring>
#include <iostream>
#include <limits>
#include <system_error>
#include <utility>

#include "../../sample-apps/src/timpani_ttjob_shm_proto.h"

namespace timpani {
namespace node {

namespace {

constexpr uint64_t NS_PER_SEC = 1000000000ULL;

#ifdef CLOCK_TAI
constexpr clockid_t TAI_CLOCK = CLOCK_TAI;
#else
// Host-test fallback only: Darwin has no CLOCK_TAI.
constexpr clockid_t TAI_CLOCK = CLOCK_REALTIME;
#endif

struct timespec to_timespec(uint64_t ns)
{
    constexpr time_t SEC_MAX = std::numeric_limits<time_t>::max();
    struct timespec ts;
    if (ns / NS_PER_SEC > static_cast<uint64_t>(SEC_MAX)) {
        ts.tv_sec = SEC_MAX;
        ts.tv_nsec = static_cast<long>(NS_PER_SEC - 1);
        return ts;
    }
    ts.tv_sec = static_cast<time_t>(ns / NS_PER_SEC);
    ts.tv_nsec = static_cast<long>(ns % NS_PER_SEC);
    return ts;
}

// errno value or 0; *out is set only on success.
int read_clock_ns(clockid_t clock, uint64_t* out)
{
    struct timespec ts;
    if (clock_gettime(clock, &ts) != 0) return errno;
    *out = static_cast<uint64_t>(ts.tv_sec) * NS_PER_SEC +
           static_cast<uint64_t>(ts.tv_nsec);
    return 0;
}

// CLOCK_MONOTONIC: scan schedule and Event Jobs. CLOCK_TAI: TT Jobs.
int read_scan_time(ScanTime* out)
{
    const int rc = read_clock_ns(CLOCK_MONOTONIC, &out->mono_ns);
    return rc != 0 ? rc : read_clock_ns(TAI_CLOCK, &out->tai_ns);
}

#ifdef __linux__
// Absolute sleep, so the scan period does not drift with the scan time.
int sleep_until_mono(uint64_t deadline_ns)
{
    const struct timespec ts = to_timespec(deadline_ns);
    int rc;
    do {
        rc = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &ts, nullptr);
    } while (rc == EINTR);
    return rc;
}
#else
// Host-test fallback only: Darwin has no clock_nanosleep().
int sleep_until_mono(uint64_t deadline_ns)
{
    uint64_t now_ns = 0;
    const int rc = read_clock_ns(CLOCK_MONOTONIC, &now_ns);
    if (rc != 0) return rc;
    if (deadline_ns <= now_ns) return 0;
    const struct timespec ts = to_timespec(deadline_ns - now_ns);
    return nanosleep(&ts, nullptr) == 0 || errno == EINTR ? 0 : errno;
}
#endif

// Next scan time; prev_ns 0 = no plan. After an overrun the schedule restarts
// from now, so a late thread does not run a burst of catch-up scans.
uint64_t next_scan_ns(uint64_t prev_ns, uint64_t now_ns, uint64_t period_ns)
{
    const uint64_t planned = prev_ns + period_ns;
    return prev_ns != 0 && planned > now_ns ? planned : now_ns + period_ns;
}

// Keeps the first error for a thread that may log. One writer: the scan thread.
void store_first(std::atomic<int>& slot, int err)
{
    if (slot.load() == 0) slot.store(err);
}

}  // namespace

uint32_t deadline_scan(timpani_evt_shm* shm, uint64_t now_ns)
{
    if (shm == nullptr) return 0;
    uint32_t marked = 0;
    for (uint32_t idx = 0; idx < TIMPANI_EVT_SLOTS; ++idx) {
        timpani_evt_slot* sl = &shm->slots[idx];
        // An unpinned slot never held a record.
        if (__atomic_load_n(&sl->name[0], __ATOMIC_SEQ_CST) == '\0') continue;
        // active is not checked: a RUNNING Job of a deactivated source
        // stays monitored until it is terminal (LLD §5.9).
        for (uint32_t i = 0; i < TIMPANI_EVT_QDEPTH; ++i)
            marked += static_cast<uint32_t>(
                timpani_evt_shm_mark_missed(sl, i, now_ns));
    }
    return marked;
}

DeadlineMonitor::DeadlineMonitor(std::vector<DeadlineSource*> sources,
                                 uint64_t period_ns, int fifo_priority)
    : sources_(std::move(sources)),
      period_ns_(period_ns),
      fifo_priority_(fifo_priority)
{
}

DeadlineMonitor::~DeadlineMonitor() { stop(); }

bool DeadlineMonitor::start()
{
    std::lock_guard<std::mutex> control(control_mu_);
    const bool has_null =
        std::find(sources_.begin(), sources_.end(), nullptr) != sources_.end();
    if (sources_.empty() || has_null || period_ns_ == 0) {
        std::cerr << "[DeadlineMonitor] not started: "
                  << (sources_.empty() ? "no deadline source"
                      : has_null       ? "null deadline source"
                                       : "zero period")
                  << std::endl;
        return false;
    }
    if (thread_.joinable()) {
        std::cerr << "[DeadlineMonitor] not started: already running"
                  << std::endl;
        return false;
    }

    running_.store(true);
    try {
        thread_ = std::thread(&DeadlineMonitor::loop, this);
    } catch (const std::system_error& error) {
        running_.store(false);
        std::cerr << "[DeadlineMonitor] scan thread not started: "
                  << error.what() << std::endl;
        return false;
    }
    return true;
}

void DeadlineMonitor::stop()
{
    std::lock_guard<std::mutex> control(control_mu_);
    running_.store(false);
    if (thread_.joinable()) thread_.join();
}

uint64_t DeadlineMonitor::scans() const { return scans_.load(); }

uint64_t DeadlineMonitor::scan_overrun() const { return scan_overrun_.load(); }

uint64_t DeadlineMonitor::marked_total() const
{
    uint64_t total = 0;
    for (const DeadlineSource* source : sources_) {
        if (source != nullptr) total += source->marked_total();
    }
    return total;
}

int DeadlineMonitor::clock_error() const { return clock_error_.load(); }

int DeadlineMonitor::sleep_error() const { return sleep_error_.load(); }

#ifdef __linux__
void DeadlineMonitor::apply_rt_priority() const
{
    if (fifo_priority_ == NO_RT_PRIORITY) return;

    struct sched_param param = {};
    param.sched_priority = fifo_priority_;
    const int rc = pthread_setschedparam(pthread_self(), SCHED_FIFO, &param);
    if (rc != 0) {
        std::cerr << "[DeadlineMonitor] SCHED_FIFO priority " << fifo_priority_
                  << " not applied (" << std::strerror(rc)
                  << "); scanning with the default policy, misses may be"
                     " detected late"
                  << std::endl;
    }
}
#else
// Host-test fallback only: the RT priority is a Linux target property.
void DeadlineMonitor::apply_rt_priority() const
{
    if (fifo_priority_ == NO_RT_PRIORITY) return;
    std::cerr << "[DeadlineMonitor] SCHED_FIFO priority " << fifo_priority_
              << " not requested: not a Linux build" << std::endl;
}
#endif

void DeadlineMonitor::loop()
{
    apply_rt_priority();  // the only log output, before the first scan
    uint64_t next_ns = 0;
    while (running_.load()) {
        next_ns = scan_once(next_ns);
        wait_until(next_ns);
    }
}

// One scan of every source. Returns the next scan time, 0 when a clock read
// failed.
uint64_t DeadlineMonitor::scan_once(uint64_t next_ns)
{
    ScanTime now;
    const int clock_rc = read_scan_time(&now);
    if (clock_rc != 0) {
        // No time, no verdict: skip this scan instead of guessing.
        store_first(clock_error_, clock_rc);
        return 0;
    }
    // Between the clock reads and the record loads of the sources: a Job
    // without a visible end must not have an end stamped before now.
    timpani_ttjob_full_barrier();
    if (dm_scan_overran(next_ns, now.mono_ns, period_ns_))
        scan_overrun_.fetch_add(1);
    for (DeadlineSource* source : sources_) source->scan(now);
    scans_.fetch_add(1);
    return next_scan_ns(next_ns, now.mono_ns, period_ns_);
}

void DeadlineMonitor::wait_until(uint64_t next_ns)
{
    if (next_ns != 0) {
        const int sleep_rc = sleep_until_mono(next_ns);
        if (sleep_rc == 0) return;
        store_first(sleep_error_, sleep_rc);
    }
    // Back off one period instead of spinning at RT priority.
    const struct timespec ts = to_timespec(period_ns_);
    if (nanosleep(&ts, nullptr) != 0 && errno != EINTR)
        store_first(sleep_error_, errno);
}

}  // namespace node
}  // namespace timpani
