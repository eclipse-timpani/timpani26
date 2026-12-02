// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

#include "bpf_loader.h"
#include "replenish_kicker.h"

namespace timpani {
namespace node {

/// Binds the kick backend of the Replenisher to the loaded BPF programs.
class BpfReplenishKickPort final : public ReplenishKickPort {
public:
    /// @param loader must outlive this object
    explicit BpfReplenishKickPort(BpfLoader& loader) : loader_(loader) {}

    bool run_replenish_kick(::ReplenishKickArgs& args) override
    {
        return loader_.run_replenish_kick(args);
    }

private:
    BpfLoader& loader_;
};

}  // namespace node
}  // namespace timpani
