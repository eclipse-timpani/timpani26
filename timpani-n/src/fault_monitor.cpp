// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#include "fault_monitor.h"
#include <iostream>
#include <bpf/libbpf.h>
#include <utility>

namespace timpani {
namespace node {

namespace {

// Node log line of counted TT deadline misses, by their decision.
void log_tt_dmiss(TtDmissAction action, const FaultEvent& event,
                  uint32_t current_dmiss, uint32_t current_limit) {
    switch (action) {
        case TtDmissAction::REPORT:
            std::cerr << "[FaultMonitor] Threshold exceeded: "
                      << "workload_hash=0x" << std::hex << event.workload_id_hash
                      << " task_hash=0x" << event.task_id_hash
                      << std::dec
                      << " dmiss=" << current_dmiss
                      << " limit=" << current_limit << std::endl;
            return;
        case TtDmissAction::LOG_ONLY:
            // The workload was already reported (by a TT task or an L2
            // source): counted, written to the node log, not reported.
            std::cerr << tt_dmiss_not_reported_line(event.workload_id_hash,
                                                    event.task_id_hash,
                                                    current_dmiss,
                                                    current_limit)
                      << std::endl;
            return;
        case TtDmissAction::WITHIN_LIMIT:
            std::cout << "[FaultMonitor] Dmiss within limit: "
                      << "task_hash=0x" << std::hex << event.task_id_hash
                      << std::dec
                      << " dmiss=" << current_dmiss
                      << "/" << current_limit << std::endl;
            return;
        case TtDmissAction::NO_LIMIT:
            // No current_limit configured for this task — log only
            std::cout << "[FaultMonitor] Dmiss (no limit configured): "
                      << "task_hash=0x" << std::hex << event.task_id_hash
                      << std::dec
                      << " dmiss=" << current_dmiss << std::endl;
            return;
    }
}

}  // namespace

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
    // The monitor has no CPU and no times for the callback: they stay 0.
    FaultEvent event{};
    event.workload_id_hash = workload_id_hash;
    event.task_id_hash = task_id_hash;
    event.fault_type = FAULT_DMISS;
    handle_dmiss(event, n);
}

// The one DMISS path: the TT miss reporter comes here through add_dmiss().
// The ring buffer callback uses it too, but BPF never emits FAULT_DMISS. The
// fault callback runs outside the mutex: it may block in the send.
void FaultMonitor::handle_dmiss(const FaultEvent& event, uint32_t n)
{
    const DmissJudgement dmiss = count_and_decide_dmiss(event, n);
    if (dmiss.decision.action != TtDmissAction::REPORT) return;

    // A report that was not sent must not use up the one report of the
    // workload: its claim goes back, the next miss over a limit reports.
    const bool sent = send(event, dmiss.count);
    give_back_unsent_tt_dmiss(dmiss.decision, sent, event.workload_id_hash,
                              *dmiss.gate);
}

// Counts @n TT deadline misses of one task and decides them under the lock,
// so the count, the limit and the gate are those of one table.
FaultMonitor::DmissJudgement FaultMonitor::count_and_decide_dmiss(
    const FaultEvent& event, uint32_t n) {
    std::lock_guard<std::mutex> lock(dmiss_mutex_);
    const auto key = std::make_pair(event.workload_id_hash, event.task_id_hash);

    // Per-task cumulative dmiss counter
    uint32_t& count = task_dmiss_counts_[key];
    count += n;

    // Check threshold: only report if current_limit is set and exceeded.
    // No entry reads as 0, no current_limit configured for this task.
    const auto limit_it = task_current_limits_.find(key);
    const uint32_t current_limit =
        limit_it != task_current_limits_.end() ? limit_it->second : 0;

    // Workload-level policy: if any task in the workload exceeds its
    // limit, report the entire workload. Guard against duplicate reports
    // for the same workload; the gate is shared with the L2 path
    // (DmissReportGate).
    const TtDmissDecision decision =
        decide_tt_dmiss(count, current_limit, event.workload_id_hash, *gate_);
    log_tt_dmiss(decision.action, event, count, current_limit);
    return {count, decision, gate_};
}

// Invoke the fault callback to send the event to Timpani-O.
// Design Decision: This callback performs fault event transmission ONLY.
// Workload eviction (BPF cleanup, affinity reset) is NOT performed here.
// Eviction is exclusively triggered by Pullpiri's STOP signal, received
// through the separate recovery_callback path in main.cpp.
// Returns false when the event was not sent (the callback logged why).
// Without a callback there is nobody to send to: no send failed, so the
// answer is true and the claim of a DMISS report is kept.
bool FaultMonitor::send(const FaultEvent& event, uint32_t dmiss_count) const {
    if (!callback_) return true;
    return callback_(event, dmiss_count);
}

int FaultMonitor::ring_buf_callback(void* ctx, void* data, size_t len) {
    if (len < sizeof(FaultEvent)) return 0;
    auto* self = static_cast<FaultMonitor*>(ctx);
    auto* event = static_cast<const FaultEvent*>(data);

    if (event->fault_type == FAULT_DMISS) {
        self->handle_dmiss(*event, 1);
        return 0;
    }
    // Non-DMISS faults (e.g., BUDGET_EXCEED) are always reported.
    // One that is not sent is lost; the callback logged it.
    self->send(*event, 0);
    return 0;
}

} // namespace node
} // namespace timpani
