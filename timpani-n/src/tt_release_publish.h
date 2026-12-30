// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

#include <cstdint>

#include "tt_release_log.h"

#include "../../sample-apps/src/ttsched_shm.h"

namespace timpani {
namespace node {

/**
 * @brief One TT release: publishes it to the clients, then logs it for the
 * deadline monitor (feature 013 P1, LLD-013 §3.2 and §6).
 *
 * Both release paths call this, so the log always holds the counter and the
 * deadline of the release record. The caller does the futex wake after it and
 * makes sure that no table publication is in progress and that only one
 * thread at a time releases @idx. No lock, system call or allocation.
 *
 * @param log null: publish only
 * @param idx must be < TIMPANI_MAX_TASKS
 * @param deadline_ns absolute, CLOCK_TAI, from the planned release time
 * @return release counter
 */
inline uint32_t tt_publish_release(volatile timpani_ttsched_shm* shm,
                                   TtReleaseLog* log, uint32_t idx,
                                   uint64_t deadline_ns) noexcept
{
    const uint32_t counter = ttsched_shm_publish_release(shm, idx, deadline_ns);
    if (log) {
        const uint32_t tt_gen =
            __atomic_load_n(&shm->generation, __ATOMIC_ACQUIRE);
        log->ring(idx).log_release(counter, tt_gen, deadline_ns);
    }
    return counter;
}

}  // namespace node
}  // namespace timpani
