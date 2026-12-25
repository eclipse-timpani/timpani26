// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#include "fault_monitor.h"
#include <iostream>
#include <bpf/libbpf.h>
#include <utility>

namespace timpani {
namespace node {

FaultMonitor::FaultMonitor() : running_(false), ringbuf_fd_(-1) {
}

FaultMonitor::~FaultMonitor() {
    stop();
}

void FaultMonitor::set_ringbuf_fd(int fd) {
    ringbuf_fd_ = fd;
}

void FaultMonitor::set_callback(FaultCallback cb) {
    callback_ = cb;
}

void FaultMonitor::start() {
    running_ = true;
    poll_thread_ = std::thread(&FaultMonitor::poll_loop, this);
}

void FaultMonitor::stop() {
    running_ = false;
    if (poll_thread_.joinable()) {
        poll_thread_.join();
    }
}

void FaultMonitor::update_current_limits(
    const std::map<std::pair<uint64_t, uint64_t>, uint32_t>& limits) {
    std::lock_guard<std::mutex> lock(dmiss_mutex_);
    task_current_limits_ = limits;
}

void FaultMonitor::clear_state() {
    std::lock_guard<std::mutex> lock(dmiss_mutex_);
    task_dmiss_counts_.clear();
    task_current_limits_.clear();
    gate_->reset();
}

void FaultMonitor::set_dmiss_gate(DmissReportGate* gate)
{
    std::lock_guard<std::mutex> lock(dmiss_mutex_);
    gate_ = gate != nullptr ? gate : &own_gate_;
}

void FaultMonitor::poll_loop() {
    if (ringbuf_fd_ < 0) return;
    struct ring_buffer* rb = ring_buffer__new(ringbuf_fd_, ring_buf_callback, this, NULL);
    if (!rb) return;

    while (running_) {
        ring_buffer__poll(rb, 100);
    }
    ring_buffer__free(rb);
}

void FaultMonitor::add_dmiss(uint64_t workload_id_hash, uint64_t task_id_hash,
                             uint32_t n)
{
    if (n == 0) return;
    uint32_t dmiss_count = 0;
    if (!count_and_decide_dmiss(workload_id_hash, task_id_hash, n,
                                &dmiss_count)) {
        return;
    }
    if (!callback_) return;

    // The monitor has no CPU and no times for the callback: they stay 0.
    FaultEvent event{};
    event.workload_id_hash = workload_id_hash;
    event.task_id_hash = task_id_hash;
    event.fault_type = FAULT_DMISS;
    callback_(event, dmiss_count);
}

bool FaultMonitor::count_and_decide_dmiss(uint64_t workload_id_hash,
                                          uint64_t task_id_hash, uint32_t n,
                                          uint32_t* dmiss_count)
{
    // The gate is asked under the mutex, so that clear_state() resets counts,
    // limits and gate as one step.
    std::lock_guard<std::mutex> lock(dmiss_mutex_);
    const auto key = std::make_pair(workload_id_hash, task_id_hash);

    // Per-task cumulative dmiss counter
    uint32_t& count = task_dmiss_counts_[key];
    count += n;
    *dmiss_count = count;

    // Check threshold: only report if current_limit is set and exceeded
    const auto limit_it = task_current_limits_.find(key);
    if (limit_it == task_current_limits_.end() || limit_it->second == 0) {
        // No current_limit configured for this task — log only
        std::cout << "[FaultMonitor] Dmiss (no limit configured): "
                  << "task_hash=0x" << std::hex << task_id_hash << std::dec
                  << " dmiss=" << count << std::endl;
        return false;
    }

    const uint32_t current_limit = limit_it->second;
    if (count <= current_limit) {
        std::cout << "[FaultMonitor] Dmiss within limit: "
                  << "task_hash=0x" << std::hex << task_id_hash << std::dec
                  << " dmiss=" << count << "/" << current_limit << std::endl;
        return false;
    }

    // Workload-level policy: if any task in the workload exceeds its limit,
    // report the entire workload. Guard against duplicate reports for the same
    // workload; the gate is shared with the L2 path (DmissReportGate).
    if (!gate_->claim(workload_id_hash)) return false;
    std::cerr << "[FaultMonitor] Threshold exceeded: "
              << "workload_hash=0x" << std::hex << workload_id_hash
              << " task_hash=0x" << task_id_hash << std::dec
              << " dmiss=" << count << " limit=" << current_limit << std::endl;
    return true;
}

int FaultMonitor::ring_buf_callback(void* ctx, void* data, size_t len) {
    if (len < sizeof(FaultEvent)) return 0;
    auto* self = static_cast<FaultMonitor*>(ctx);
    auto* event = static_cast<const FaultEvent*>(data);
    uint32_t current_dmiss = 0;
    // Non-DMISS faults (e.g., BUDGET_EXCEED) are always reported
    bool should_report = true;

    if (event->fault_type == FAULT_DMISS) {
        should_report = self->count_and_decide_dmiss(
            event->workload_id_hash, event->task_id_hash, 1, &current_dmiss);
    }

    // Invoke the fault callback to send the event to Timpani-O.
    // Design Decision: This callback performs fault event transmission ONLY.
    // Workload eviction (BPF cleanup, affinity reset) is NOT performed here.
    // Eviction is exclusively triggered by Pullpiri's STOP signal, received
    // through the separate recovery_callback path in main.cpp.
    if (should_report && self->callback_) {
        self->callback_(*event, current_dmiss);
    }
    return 0;
}

} // namespace node
} // namespace timpani
