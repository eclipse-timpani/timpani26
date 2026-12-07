// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#include "replenish_kicker.h"

namespace timpani {
namespace node {

namespace {

constexpr uint64_t NS_PER_US = 1000ULL;
constexpr uint32_t CPU_MASK_BITS = 64;

::ReplenishKickArgs make_args(uint64_t cbs_key, uint32_t cpu)
{
    ::ReplenishKickArgs args = {};
    args.cbs_key = cbs_key;
    args.cpu = cpu;
    return args;
}

}  // namespace

ProgramReplenishKicker::ProgramReplenishKicker(ReplenishKickPort& port)
    : port_(port)
{
}

ReplenishSnapshot ProgramReplenishKicker::kick(const ReplenishServer& server)
{
    ::ReplenishKickArgs args = make_args(server.cbs_key, server.cpu);

    runs_.fetch_add(1, std::memory_order_relaxed);
    if (!port_.run_replenish_kick(args)) {
        failed_runs_.fetch_add(1, std::memory_order_relaxed);
        return ReplenishSnapshot{false, false, 0, 0, false};
    }
    if (args.kicked != 0)
        kicks_sent_.fetch_add(1, std::memory_order_relaxed);

    return ReplenishSnapshot{true, args.throttled != 0, args.remaining_us,
                             args.replenish_at_ns, args.kicked != 0};
}

bool ProgramReplenishKicker::probe()
{
    ::ReplenishKickArgs args = make_args(PROBE_CBS_KEY, PROBE_CPU);
    return port_.run_replenish_kick(args);
}

uint64_t ProgramReplenishKicker::failed_runs() const
{
    return failed_runs_.load(std::memory_order_relaxed);
}

uint64_t ProgramReplenishKicker::runs() const
{
    return runs_.load(std::memory_order_relaxed);
}

uint64_t ProgramReplenishKicker::kicks_sent() const
{
    return kicks_sent_.load(std::memory_order_relaxed);
}

std::optional<ReplenishServer> make_replenish_server(
    uint64_t cbs_key, uint32_t cpu, uint32_t period_us,
    uint64_t isolated_cpu_mask)
{
    if (period_us == 0)
        return std::nullopt;
    if (cpu >= CPU_MASK_BITS || (isolated_cpu_mask & (1ULL << cpu)) == 0)
        return std::nullopt;

    return ReplenishServer{cbs_key, cpu,
                           static_cast<uint64_t>(period_us) * NS_PER_US,
                           /*next_ns=*/0, /*fruitless_checks=*/0};
}

RemovalKick kick_after_removal(ReplenishKickPort& port, uint64_t cbs_key,
                               uint32_t cpu)
{
    ::ReplenishKickArgs args = make_args(cbs_key, cpu);

    if (!port.run_replenish_kick(args))
        return RemovalKick::RunFailed;
    return args.kicked != 0 ? RemovalKick::Kicked : RemovalKick::NotKicked;
}

CbsServerCpus kick_after_removals(ReplenishKickPort& port,
                                  const CbsServerCpus& removed)
{
    CbsServerCpus failed;

    for (const auto& [cbs_key, cpu] : removed) {
        if (kick_after_removal(port, cbs_key, cpu) == RemovalKick::RunFailed)
            failed.emplace(cbs_key, cpu);
    }
    return failed;
}

}  // namespace node
}  // namespace timpani
