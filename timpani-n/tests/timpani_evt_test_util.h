// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

// Shared helpers of the /timpani_evt host tests: an object on the heap that
// stands in for the mapping, a fake clock for the end transition, and
// seq_cst accessors for the shared fields.

#include <cstdint>
#include <memory>

#include "../../sample-apps/src/timpani_evt_shm.h"

namespace evt_test {

constexpr uint64_t kInstance = 0xABCD00001234ULL;
constexpr uint32_t kDeadlineUs = 5000;
constexpr uint32_t kMitUs = 1000;
constexpr uint64_t kNsPerUs = 1000;
constexpr uint64_t kDeadlineNs = kDeadlineUs * kNsPerUs;
constexpr uint64_t kMitNs = kMitUs * kNsPerUs;
constexpr uint64_t kT0 = 1000000000ULL;  // 1 s: a plausible monotonic time

inline uint64_t Ld(const uint64_t& v)
{
    return __atomic_load_n(&v, __ATOMIC_SEQ_CST);
}

inline uint32_t Ld(const uint32_t& v)
{
    return __atomic_load_n(&v, __ATOMIC_SEQ_CST);
}

inline void St(uint64_t& v, uint64_t x)
{
    __atomic_store_n(&v, x, __ATOMIC_SEQ_CST);
}

inline void St(uint32_t& v, uint32_t x)
{
    __atomic_store_n(&v, x, __ATOMIC_SEQ_CST);
}

inline timpani_evt_rec& RecOf(timpani_evt_slot* sl, uint32_t seq)
{
    return sl->ring[seq & TIMPANI_EVT_QMASK];
}

// A formatted object with value-initialised (zero) memory, as the daemon
// creates it with ftruncate().
struct Object {
    std::unique_ptr<timpani_evt_shm> shm{new timpani_evt_shm()};

    Object() { timpani_evt_shm_format(shm.get(), kInstance); }

    timpani_evt_slot* Slot(uint32_t idx) { return &shm->slots[idx]; }

    // Pins @name to @idx and activates it; the test aborts on failure.
    timpani_evt_slot* Activate(uint32_t idx, const char* name,
                               uint32_t deadline_us = kDeadlineUs,
                               uint32_t mit_us = 0, uint32_t bind_gen = 1,
                               uint64_t now_ns = kT0)
    {
        if (timpani_evt_shm_pin(shm.get(), idx, name) != 0) return nullptr;
        if (timpani_evt_shm_activate(shm.get(), idx, deadline_us, mit_us,
                                     bind_gen, now_ns) != 0)
            return nullptr;
        return Slot(idx);
    }
};

// Clock injected into the end transition. @step is added after each read.
struct FakeClock {
    uint64_t now;
    uint64_t step = 0;
    uint32_t reads = 0;

    static uint64_t Read(void* ctx)
    {
        auto* self = static_cast<FakeClock*>(ctx);
        const uint64_t t = self->now;
        self->now += self->step;
        ++self->reads;
        return t;
    }
};

}  // namespace evt_test
