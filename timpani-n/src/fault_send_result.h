// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

#include <cstdint>
#include <sstream>
#include <string>

namespace timpani {
namespace node {

/// What became of a fault report handed to NodeClient::send_fault.
enum class FaultSendResult {
    SENT,           ///< written to the stream to timpani-o
    NOT_CONNECTED,  ///< no connection to timpani-o at the moment
    NO_STREAM,      ///< connected flag set, but no stream object
    WRITE_FAILED,   ///< the stream refused the write (it is broken)
};

inline const char* fault_send_result_text(FaultSendResult result)
{
    switch (result) {
        case FaultSendResult::SENT:
            return "SENT";
        case FaultSendResult::NOT_CONNECTED:
            return "NOT_CONNECTED";
        case FaultSendResult::NO_STREAM:
            return "NO_STREAM";
        case FaultSendResult::WRITE_FAILED:
            return "WRITE_FAILED";
    }
    return "UNKNOWN";
}

/// Placeholder for the task name of a fault whose task_id is empty.
constexpr const char* FAULT_TASK_WITHOUT_NAME = "-";

/**
 * @brief Node log line of a fault report that was not sent (no prefix, no
 * trailing newline).
 *
 * A template over the FaultInfo accessors, so it builds in the host tests
 * without protobuf. @fault_type is the name of FaultInfo.fault_type.
 */
template <class Fault>
std::string fault_not_sent_line(const Fault& fault,
                                const std::string& fault_type,
                                FaultSendResult result)
{
    const std::string task =
        fault.task_id().empty() ? FAULT_TASK_WITHOUT_NAME : fault.task_id();
    std::ostringstream line;
    line << "Fault report not sent: type=" << fault_type << " task=" << task
         << " workload_hash=0x" << std::hex << fault.workload_id_hash()
         << " task_hash=0x" << fault.task_id_hash() << std::dec
         << " reason=" << fault_send_result_text(result);
    return line.str();
}

/**
 * @brief Hands @fault to @send; a report that did not go out is written
 * through @log as one line, never dropped silently.
 *
 * @param send  FaultSendResult(const Fault&), NodeClient::send_fault
 * @param log   void(const std::string&), receives fault_not_sent_line()
 * @return true when the report was sent
 */
template <class Fault, class Send, class Log>
bool send_fault_or_log(const Fault& fault, const std::string& fault_type,
                       Send&& send, Log&& log)
{
    const FaultSendResult result = send(fault);
    if (result == FaultSendResult::SENT) return true;
    log(fault_not_sent_line(fault, fault_type, result));
    return false;
}

}  // namespace node
}  // namespace timpani
