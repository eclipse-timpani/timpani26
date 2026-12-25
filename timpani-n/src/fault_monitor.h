// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

#include <cstdint>
#include <functional>
#include <map>
#include <mutex>
#include <thread>
#include <utility>

#include "bpf/maps.h"
#include "dmiss_report_gate.h"
#include "tt_dmiss_decision.h"

namespace timpani {
namespace node {

/// BPF emits one BUDGET_EXCEED per throttle episode (LLD-008 §2.1, §5.5).
constexpr uint32_t kBudgetExceedReportCount = 1;

/// Value for FaultInfo.count of a report of this BPF fault type; 0 = unset.
/// TT DMISS stays unset: LLD-008 defines a per-report count only for L2.
inline uint32_t fault_report_count(uint8_t bpf_fault_type) {
    return bpf_fault_type == FAULT_BUDGET_EXCEED ? kBudgetExceedReportCount : 0;
}

class FaultMonitor {
public:
    /// Sends the fault to timpani-o and answers whether it was sent.
    /// After false the callback has written the failure to the node log;
    /// FaultMonitor then gives the claim of a DMISS report back to the
    /// gate, so the next miss of the workload over a limit is reported
    /// again. Any other fault that was not sent is lost.
    using FaultCallback = std::function<bool(const FaultEvent&, uint32_t dmiss_count)>;

    FaultMonitor();
    ~FaultMonitor();

    void set_ringbuf_fd(int fd);
    void set_callback(FaultCallback cb);
    void start();
    void stop();

    /**
     * @brief Update the per-task dmiss thresholds (current_limit).
     *
     * Called when a new schedule table is received from O.
     * Key: (workload_id_hash, task_id_hash), Value: max allowed dmiss count.
     * When a task's cumulative dmiss exceeds its current_limit, the fault
     * callback is invoked for the workload (workload-level policy): once
     * per workload, decided by the DmissReportGate. A later miss over the
     * limit of a reported workload is counted and written to the node log
     * only (tt_dmiss_decision.h).
     */
    void update_current_limits(
        const std::map<std::pair<uint64_t, uint64_t>, uint32_t>& limits);

    /**
     * @brief Clear all dmiss counters and current_limit entries.
     *
     * Called when a new table replaces the old one (full table update),
     * resetting the fault state for a fresh monitoring cycle.
     */
    void clear_state();

    /**
     * @brief Share the once-per-workload DMISS decision with the L2 path.
     *
     * Call before start(). The gate is not owned and must outlive this
     * object; without a call FaultMonitor uses a gate of its own. A
     * workload that an L2 source already reported is then not reported
     * again by a TT task, and the other way round. clear_state() resets
     * the gate.
     */
    void set_dmiss_gate(DmissReportGate* gate);

  private:
    /// One counted TT deadline miss: the count of its task, what to do
    /// with it, and the gate that was asked.
    struct DmissJudgement {
        uint32_t count;
        TtDmissDecision decision;
        DmissReportGate* gate;
    };

    void poll_loop();
    static int ring_buf_callback(void* ctx, void* data, size_t len);
    DmissJudgement count_and_decide_dmiss(const FaultEvent& event);
    bool send(const FaultEvent& event, uint32_t dmiss_count) const;

    FaultCallback callback_;
    bool running_;
    int ringbuf_fd_;
    std::thread poll_thread_;

    /// Per-task cumulative dmiss counts. Key: (workload_id_hash, task_id_hash)
    std::map<std::pair<uint64_t, uint64_t>, uint32_t> task_dmiss_counts_;

    /// Per-task dmiss thresholds from schedule table. Key: (workload_id_hash, task_id_hash)
    std::map<std::pair<uint64_t, uint64_t>, uint32_t> task_current_limits_;

    /// Tracks which workloads have already been reported as exceeding the
    /// threshold, preventing duplicate fault reports for the same workload.
    DmissReportGate own_gate_;
    DmissReportGate* gate_ = &own_gate_;

    std::mutex dmiss_mutex_;
};

} // namespace node
} // namespace timpani
