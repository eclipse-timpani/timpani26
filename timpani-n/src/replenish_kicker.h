// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

#include <atomic>
#include <cstdint>
#include <map>
#include <optional>

#include "bpf/maps.h"
#include "replenisher.h"

namespace timpani {
namespace node {

/// Runs the BPF program timpani_replenish_kick (LLD-008 4.4).
class ReplenishKickPort {
public:
    virtual ~ReplenishKickPort() = default;

    /// Runs the program once with `args` as its context. The program fills
    /// the output fields. Returns false if it could not be run; the output
    /// fields are then not valid.
    virtual bool run_replenish_kick(::ReplenishKickArgs& args) = 0;
};

/**
 * @brief Kick backend of the Replenisher that uses the BPF program
 *        (DDR-008 D-07, option 1).
 *
 * The program decides in the kernel whether the CPU must reschedule and
 * reports the server state; this class only passes the server in and the
 * state out. It allocates nothing and writes no log: kick() runs on the
 * Replenisher thread. Failed runs are counted for another thread to report.
 */
class ProgramReplenishKicker final : public ReplenishKicker {
public:
    /// Key and CPU of the start-up probe. No server has to exist under the
    /// key, and the CPU is outside the range the program accepts, so the
    /// probe can never kick.
    static constexpr uint64_t PROBE_CBS_KEY = 0;
    static constexpr uint32_t PROBE_CPU = 0xffffffffu;

    /// @param port must outlive this object
    explicit ProgramReplenishKicker(ReplenishKickPort& port);

    ReplenishSnapshot kick(const ReplenishServer& server) override;

    /// Runs the program once without a server. Returns false if the program
    /// cannot be run on this kernel. It checks nothing else: no CPU is
    /// kicked and the reported state is not looked at.
    bool probe();

    /// Number of kick() calls whose program run failed. Each of them is
    /// tried again by the Replenisher after its retry time.
    uint64_t failed_runs() const;

    /// Number of kick() calls, failed ones included. The probe is not one.
    uint64_t runs() const;

    /// Number of kick() calls in which the program asked a CPU to
    /// reschedule.
    uint64_t kicks_sent() const;

private:
    ReplenishKickPort& port_;
    std::atomic<uint64_t> failed_runs_{0};
    std::atomic<uint64_t> runs_{0};
    std::atomic<uint64_t> kicks_sent_{0};
};

/**
 * @brief Builds the Replenisher entry of one registered CBS server.
 *
 * Returns no value if the server cannot be watched: the period is 0, or the
 * CPU is not one of the isolated CPUs (the program kicks only those).
 */
std::optional<ReplenishServer> make_replenish_server(
    uint64_t cbs_key, uint32_t cpu, uint32_t period_us,
    uint64_t isolated_cpu_mask);

/// Result of kick_after_removal().
enum class RemovalKick {
    Kicked,     ///< the CPU was asked to reschedule
    NotKicked,  ///< no kick needed: CPU not isolated, or key known again
    RunFailed,  ///< the program could not be run
};

/**
 * @brief Runs the kick program once for a CBS server whose registration was
 *        just deleted (issue #82).
 *
 * The program does not know the key any more and asks the isolated `cpu`
 * to reschedule, so that its promotion scan moves a throttled task of the
 * removed server out of the throttled queue. Call it after the CbsState of
 * the key is deleted from the map that BPF reads. Not counted by any
 * ProgramReplenishKicker on the same port.
 */
RemovalKick kick_after_removal(ReplenishKickPort& port, uint64_t cbs_key,
                               uint32_t cpu);

/// Assigned CPU of each CBS server, by its key.
using CbsServerCpus = std::map<uint64_t, uint32_t>;

/**
 * @brief Runs kick_after_removal() once for each server in `removed`, with
 *        the CPU the server was assigned to.
 *
 * Call it after the CbsState of all these keys is deleted, and before any
 * of them is registered again: the program kicks only for a key it does
 * not know.
 *
 * @return the servers whose run failed; their CPU was not asked to scan.
 */
CbsServerCpus kick_after_removals(ReplenishKickPort& port,
                                  const CbsServerCpus& removed);

}  // namespace node
}  // namespace timpani
