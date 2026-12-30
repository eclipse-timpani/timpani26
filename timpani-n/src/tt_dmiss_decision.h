// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

#include <cstdint>
#include <sstream>
#include <string>

#include "dmiss_report_gate.h"

namespace timpani {
namespace node {

/// What FaultMonitor does with counted TT deadline misses of one task
/// (DDR-012, DDR-008 D-27).
enum class TtDmissAction {
    NO_LIMIT,      ///< no current_limit for the task: counted and logged
    WITHIN_LIMIT,  ///< count <= current_limit: counted and logged
    REPORT,        ///< first miss of the workload over a limit: report it
    LOG_ONLY,      ///< over the limit, workload already reported: log only
};

struct TtDmissDecision {
    TtDmissAction action;
    /// Claim on the gate of a REPORT, else DmissReportGate::NO_TICKET.
    uint64_t ticket;
};

/**
 * @brief Decides newly counted TT deadline misses of a task.
 *
 * @param dmiss_count    misses of the task since the table was applied,
 *                       the new ones included
 * @param current_limit  limit of the task; 0 = no limit configured
 * @param gate           the once-per-workload gate shared with the L2 path;
 *                       asked only for a miss over the limit
 *
 * Header-only and without libbpf, so the rule is tested on the host
 * (FaultMonitor itself needs a BPF ring buffer).
 */
inline TtDmissDecision decide_tt_dmiss(uint32_t dmiss_count,
                                       uint32_t current_limit,
                                       uint64_t workload_id_hash,
                                       DmissReportGate& gate)
{
    if (current_limit == 0)
        return {TtDmissAction::NO_LIMIT, DmissReportGate::NO_TICKET};
    if (dmiss_count <= current_limit)
        return {TtDmissAction::WITHIN_LIMIT, DmissReportGate::NO_TICKET};
    const uint64_t ticket = gate.claim_ticket(workload_id_hash);
    if (ticket == DmissReportGate::NO_TICKET)
        return {TtDmissAction::LOG_ONLY, DmissReportGate::NO_TICKET};
    return {TtDmissAction::REPORT, ticket};
}

/**
 * @brief Ends a decision after the send: a REPORT whose report was not
 * sent gives its claim back, so the next miss of the workload over a limit
 * is reported again. Any other decision holds no claim and changes nothing.
 *
 * @return true when the claim was given back
 */
inline bool give_back_unsent_tt_dmiss(const TtDmissDecision& decision,
                                      bool sent, uint64_t workload_id_hash,
                                      DmissReportGate& gate)
{
    if (decision.action != TtDmissAction::REPORT || sent) return false;
    return gate.release(workload_id_hash, decision.ticket);
}

/// Node log line of a LOG_ONLY miss (no trailing newline).
inline std::string tt_dmiss_not_reported_line(uint64_t workload_id_hash,
                                              uint64_t task_id_hash,
                                              uint32_t dmiss_count,
                                              uint32_t current_limit)
{
    std::ostringstream line;
    line << "[FaultMonitor] Dmiss not reported: "
         << "workload_hash=0x" << std::hex << workload_id_hash
         << " task_hash=0x" << task_id_hash << std::dec
         << " dmiss=" << dmiss_count << " limit=" << current_limit
         << ": workload already reported a deadline miss";
    return line.str();
}

}  // namespace node
}  // namespace timpani
