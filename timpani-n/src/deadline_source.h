// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

#include <cstdint>

namespace timpani {
namespace node {

/// The two clock reads of one scan. No code converts one into the other.
struct ScanTime {
    uint64_t mono_ns = 0;  ///< CLOCK_MONOTONIC
    uint64_t tai_ns = 0;   ///< CLOCK_TAI
};

/// Verdict rule of D-DM-02 (feature 013 P1): both compares are strict, so an
/// end exactly at the deadline is on time.
constexpr bool dm_late(uint64_t t_end_ns, uint64_t t_dl_ns)
{
    return t_end_ns > t_dl_ns;
}
constexpr bool dm_expired(uint64_t now_ns, uint64_t t_dl_ns)
{
    return now_ns > t_dl_ns;
}

/// One per job class. scan() runs on the monitor thread: no system call, no
/// allocation, no lock, no log output.
struct DeadlineSource {
    virtual ~DeadlineSource() = default;
    virtual void scan(const ScanTime& now) noexcept = 0;
    /// Records this source marked in shared memory (Event source); else 0.
    /// Safe to call from any thread.
    virtual uint64_t marked_total() const noexcept { return 0; }
};

}  // namespace node
}  // namespace timpani
