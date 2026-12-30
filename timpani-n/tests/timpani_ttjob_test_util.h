// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

// Shared helpers of the TT completion object host tests: an object on the
// heap that stands in for the mapping, a fake clock for the end write, and
// seq_cst accessors for the shared fields.

#include <cstdint>
#include <memory>

#include "../../sample-apps/src/timpani_ttjob_shm_proto.h"

namespace ttjob_test {

constexpr uint64_t kInstance = 0xABCD00001234ULL;
constexpr uint64_t kT0 = 1000000000ULL;  // 1 s: a plausible time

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

inline timpani_ttjob_rec& RecOf(timpani_ttjob_slot* sl, uint32_t counter)
{
    return sl->done[counter % TIMPANI_TTJOB_RING_DEPTH];
}

// A formatted object with value-initialised (zero) memory, as the daemon
// creates it with ftruncate().
struct Object {
    std::unique_ptr<timpani_ttjob_shm> shm{new timpani_ttjob_shm()};

    Object() { timpani_ttjob_shm_format(shm.get(), kInstance); }

    timpani_ttjob_slot* Slot(uint32_t idx) { return &shm->slots[idx]; }
};

// Clock injected into the end write. @step is added after each read.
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

}  // namespace ttjob_test
