// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

#include "proto/node_control.pb.h"
#include "proto/schedinfo.pb.h"

namespace timpani {
namespace orchestrator {

// Node fault type -> Pullpiri fault type, by meaning (LLD-008 §3.4).
// An explicit table, never an integer cast: the two enums are separate
// contracts, and a value Pullpiri does not define must arrive as UNKNOWN.
inline schedinfo::v1::FaultType map_node_fault_type(
    timpani::node::v1::FaultType node_type)
{
    switch (node_type) {
        case timpani::node::v1::FaultType::DMISS:
            return schedinfo::v1::FaultType::DMISS;
        case timpani::node::v1::FaultType::BUDGET_EXCEED:
            return schedinfo::v1::FaultType::BUDGET_EXCEED;
        case timpani::node::v1::FaultType::WATCHDOG:
            return schedinfo::v1::FaultType::WATCHDOG;
        case timpani::node::v1::FaultType::MIT_VIOLATION:
            return schedinfo::v1::FaultType::MIT_VIOLATION;
        default:
            return schedinfo::v1::FaultType::UNKNOWN;
    }
}

}  // namespace orchestrator
}  // namespace timpani
