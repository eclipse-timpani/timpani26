// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

#include <cstdint>
#include <map>
#include <mutex>

namespace timpani {
namespace node {

/**
 * @brief One DMISS report per workload, for TT slots and L2 sources alike.
 *
 * A deadline miss is judged per task: each task has its own count and its
 * own limit (current_limit). The report is gated per workload, because
 * Pullpiri handles a deadline-miss fault per workload: once one task of a
 * workload reported, a report of another task of the same workload has no
 * use while Pullpiri handles the first one. Such a miss is still counted
 * and logged on the node.
 *
 * FaultMonitor (TT path) and EvtRuntime (L2 path) ask the same gate, so a
 * workload with both kinds of task is reported once. reset() opens the
 * gate again when a new table starts a fresh monitoring cycle.
 *
 * A report that could not be sent gives its claim back with release(), so
 * the next miss of the workload over a limit is reported again. Only the
 * path that holds the claim sends, and a sent report keeps the claim: at
 * most one report of a workload is sent per cycle.
 *
 * Safe to call from several threads.
 */
class DmissReportGate
{
  public:
    /// claim_ticket() of a refused claim; never the ticket of a claim.
    static constexpr uint64_t NO_TICKET = 0;

    /// The first claim of the workload since the last reset or release is
    /// granted: the caller sends the report, and the returned ticket names
    /// this claim for release(). NO_TICKET: the workload was already
    /// reported, the caller only logs.
    uint64_t claim_ticket(uint64_t workload_id_hash)
    {
        std::lock_guard<std::mutex> lock(mu_);
        if (reported_.count(workload_id_hash) != 0) return NO_TICKET;
        const uint64_t ticket = ++last_ticket_;
        reported_[workload_id_hash] = ticket;
        return ticket;
    }

    /// claim_ticket() for a caller that never gives the claim back. True:
    /// the caller sends the report.
    bool claim(uint64_t workload_id_hash)
    {
        return claim_ticket(workload_id_hash) != NO_TICKET;
    }

    /// Gives the claim of @ticket back: its report was not sent. Returns
    /// false and changes nothing when the workload is not held by this
    /// ticket (NO_TICKET, a claim from before a reset, a claim already
    /// released), so a claim made later by another path is never dropped.
    bool release(uint64_t workload_id_hash, uint64_t ticket)
    {
        std::lock_guard<std::mutex> lock(mu_);
        const auto it = reported_.find(workload_id_hash);
        if (it == reported_.end() || it->second != ticket) return false;
        reported_.erase(it);
        return true;
    }

    bool is_reported(uint64_t workload_id_hash) const
    {
        std::lock_guard<std::mutex> lock(mu_);
        return reported_.count(workload_id_hash) != 0;
    }

    /// Forgets every report (a new table replaces the old one). Tickets
    /// handed out before stay invalid.
    void reset()
    {
        std::lock_guard<std::mutex> lock(mu_);
        reported_.clear();
    }

  private:
    mutable std::mutex mu_;
    std::map<uint64_t, uint64_t> reported_;  // workload hash -> ticket
    uint64_t last_ticket_ = NO_TICKET;       // tickets are never reused
};

}  // namespace node
}  // namespace timpani
