// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

/*
 * Internal layout of the TT completion object /timpani_ttjob, shared by
 * libttsched and the timpani-n daemon (feature 013 P1, LLD-013 2.3). Not
 * installed. The protocol is in timpani_ttjob_shm_proto.h.
 *
 * The object is a 64-byte header followed by one slot per task index of
 * /timpani_ttsched. A slot holds the bind word of its client and a ring of
 * completion records; the end of the Job with counter c goes to
 * done[c % TIMPANI_TTJOB_RING_DEPTH].
 *
 * Writers: TIMPANI-N writes the object only when it starts (format) and when
 * it stops (magic 0). During operation libttsched is the only writer of the
 * slots and the deadline monitor their only reader. The deadline of a Job is
 * never taken from this object.
 *
 * All shared fields are accessed with same-width seq_cst __atomic
 * operations, so this header compiles as C11 and as C++17.
 */

#include <stddef.h>
#include <stdint.h>
#include <string.h>

#include "libttsched.h" /* TIMPANI_MAX_TASKS */

/* A test overrides the name, so that it never touches a live object. */
#ifndef TIMPANI_TTJOB_SHM_NAME
#define TIMPANI_TTJOB_SHM_NAME "/timpani_ttjob"
#endif

#ifdef __cplusplus
#define TIMPANI_TTJOB_STATIC_ASSERT(cond, msg) static_assert((cond), msg)
#else
#define TIMPANI_TTJOB_STATIC_ASSERT(cond, msg) _Static_assert((cond), msg)
#endif

#define TIMPANI_TTJOB_SHM_MAGIC 0x54544A42U /* "TTJB" */
#define TIMPANI_TTJOB_SHM_VERSION 1U
#define TIMPANI_TTJOB_SLOTS 32U      /* == TIMPANI_MAX_TASKS */
#define TIMPANI_TTJOB_RING_DEPTH 16U /* candidate; power of two */
#define TIMPANI_TTJOB_RING_MASK (TIMPANI_TTJOB_RING_DEPTH - 1U)

/* State in the low 32 bits of done[k].word; the counter is in the high 32.
 * EMPTY is the zero-filled initial state. */
#define TIMPANI_TTJOB_ST_EMPTY 0U
#define TIMPANI_TTJOB_ST_BUSY 1U
#define TIMPANI_TTJOB_ST_DONE 2U
#define TIMPANI_TTJOB_W_COUNTER_SHIFT 32

/* ---- layout (every offset and size is a candidate, OI-DM-02) ---- */

struct timpani_ttjob_rec {
    uint64_t word;         /*  0 counter << 32 | state */
    uint64_t t_end_ns;     /*  8 CLOCK_TAI */
    uint32_t tt_gen;       /* 16 TT publication generation of the release */
    uint32_t _reserved[3]; /* 20..31 */
};

struct timpani_ttjob_slot {
    uint64_t bind_word; /* 0 tt_gen << 32 | counter at bind, 0 = never bound */
    uint8_t _pad[56];   /* 8..63 */
    struct timpani_ttjob_rec done[TIMPANI_TTJOB_RING_DEPTH]; /* 64..575 */
};

struct timpani_ttjob_hdr {
    uint32_t magic;       /*  0 written last when the object is ready */
    uint32_t version;     /*  4 TIMPANI_TTJOB_SHM_VERSION */
    uint32_t slot_count;  /*  8 TIMPANI_TTJOB_SLOTS */
    uint32_t slot_size;   /* 12 sizeof(struct timpani_ttjob_slot) */
    uint32_t ring_depth;  /* 16 TIMPANI_TTJOB_RING_DEPTH */
    uint32_t _pad0;       /* 20 */
    uint64_t instance_id; /* 24 nonzero, new at every daemon start */
    uint8_t _pad1[32];    /* 32..63 */
};

struct timpani_ttjob_shm {
    struct timpani_ttjob_hdr hdr;
    struct timpani_ttjob_slot slots[TIMPANI_TTJOB_SLOTS];
};

TIMPANI_TTJOB_STATIC_ASSERT(sizeof(struct timpani_ttjob_rec) == 32,
                            "completion record is 32 bytes");
TIMPANI_TTJOB_STATIC_ASSERT(offsetof(struct timpani_ttjob_rec, tt_gen) == 16,
                            "tt_gen at 16");
TIMPANI_TTJOB_STATIC_ASSERT(sizeof(struct timpani_ttjob_hdr) == 64,
                            "header is 64 bytes");
TIMPANI_TTJOB_STATIC_ASSERT(offsetof(struct timpani_ttjob_hdr, instance_id) ==
                                24,
                            "instance_id at 24");
TIMPANI_TTJOB_STATIC_ASSERT(offsetof(struct timpani_ttjob_slot, done) == 64,
                            "ring starts on a 64-byte boundary");
TIMPANI_TTJOB_STATIC_ASSERT(sizeof(struct timpani_ttjob_slot) == 576,
                            "slot = 64 + 16 * 32 bytes");
TIMPANI_TTJOB_STATIC_ASSERT(offsetof(struct timpani_ttjob_shm, slots) == 64,
                            "slots follow the header");
TIMPANI_TTJOB_STATIC_ASSERT(sizeof(struct timpani_ttjob_shm) == 18496,
                            "object = 64 + 32 * 576 bytes");
TIMPANI_TTJOB_STATIC_ASSERT(TIMPANI_TTJOB_SLOTS == TIMPANI_MAX_TASKS,
                            "one slot per task index of /timpani_ttsched");
TIMPANI_TTJOB_STATIC_ASSERT(
    (TIMPANI_TTJOB_RING_DEPTH & TIMPANI_TTJOB_RING_MASK) == 0,
    "ring position must survive the 32-bit wrap of the counter");

/* ---- seq_cst access to shared fields ---- */

static inline uint64_t timpani_ttjob_ld64(const uint64_t* p)
{
    return __atomic_load_n(p, __ATOMIC_SEQ_CST);
}

static inline uint32_t timpani_ttjob_ld32(const uint32_t* p)
{
    return __atomic_load_n(p, __ATOMIC_SEQ_CST);
}

static inline void timpani_ttjob_st64(uint64_t* p, uint64_t v)
{
    __atomic_store_n(p, v, __ATOMIC_SEQ_CST);
}

static inline void timpani_ttjob_st32(uint32_t* p, uint32_t v)
{
    __atomic_store_n(p, v, __ATOMIC_SEQ_CST);
}

/* ---- record word and bind word ---- */

static inline uint64_t timpani_ttjob_w_make(uint32_t counter, uint32_t state)
{
    return ((uint64_t)counter << TIMPANI_TTJOB_W_COUNTER_SHIFT) | state;
}

static inline uint32_t timpani_ttjob_w_counter(uint64_t w)
{
    return (uint32_t)(w >> TIMPANI_TTJOB_W_COUNTER_SHIFT);
}

static inline uint32_t timpani_ttjob_w_state(uint64_t w) { return (uint32_t)w; }

static inline uint64_t timpani_ttjob_bind_make(uint32_t tt_gen,
                                               uint32_t counter)
{
    return ((uint64_t)tt_gen << 32) | counter;
}

static inline uint32_t timpani_ttjob_bind_gen(uint64_t bind_word)
{
    return (uint32_t)(bind_word >> 32);
}

static inline uint32_t timpani_ttjob_bind_counter(uint64_t bind_word)
{
    return (uint32_t)bind_word;
}

/* ---- header check ---- */

/* 1 when magic, version, slot_count, slot_size and ring_depth are the compiled
 * values and instance_id is not 0. Atomic loads, magic first: it is stored
 * last, so the other fields are complete once it is valid. */
static inline int timpani_ttjob_shm_header_ok(
    const struct timpani_ttjob_shm* shm)
{
    const struct timpani_ttjob_hdr* h = &shm->hdr;

    return timpani_ttjob_ld32(&h->magic) == TIMPANI_TTJOB_SHM_MAGIC &&
           timpani_ttjob_ld32(&h->version) == TIMPANI_TTJOB_SHM_VERSION &&
           timpani_ttjob_ld32(&h->slot_count) == TIMPANI_TTJOB_SLOTS &&
           timpani_ttjob_ld32(&h->slot_size) ==
               sizeof(struct timpani_ttjob_slot) &&
           timpani_ttjob_ld32(&h->ring_depth) == TIMPANI_TTJOB_RING_DEPTH &&
           timpani_ttjob_ld64(&h->instance_id) != 0;
}
