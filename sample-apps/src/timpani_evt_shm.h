// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

/*
 * Internal /timpani_evt layout and Event protocol shared by libtimpani_evt
 * and the timpani-n daemon (feature 008 P1, LLD-008 §5.6 and §6.2 for a
 * separate object). Not installed.
 *
 * The object is a 64-byte header followed by TIMPANI_EVT_SLOTS slots. A slot
 * holds one source: its pinned name, configuration published at
 * activation, counters and a ring of TIMPANI_EVT_QDEPTH Event records.
 * Every record has one state word (seq << 32 | MISSED | state); after
 * publication the state changes only by a CAS on that word.
 *
 * The protocol functions are pure: they touch only the mapped memory, take
 * the time as an argument (or a clock callback) and make no system call.
 * The caller does the futex wait and wake. All shared fields are accessed
 * with same-width seq_cst __atomic operations, so this header compiles as
 * C11 and as C++17.
 */

#include <stddef.h>
#include <stdint.h>
#include <string.h>

#include "timpani_evt.h"

#define TIMPANI_EVT_SHM_MAGIC 0x54455654U /* "TEVT" */
#define TIMPANI_EVT_SHM_VERSION 1U
#define TIMPANI_EVT_SLOTS 32U
#define TIMPANI_EVT_QDEPTH 8U /* power of two: free-running u32 indices */
#define TIMPANI_EVT_QMASK (TIMPANI_EVT_QDEPTH - 1U)
#define TIMPANI_EVT_NAME_LEN 16U /* 15 bytes of task_id and a NUL */
#define TIMPANI_EVT_NS_PER_US 1000ULL
/* MIT tolerance: 0, arrival stamps carry no wake-up jitter (LLD §6.2). */
#define TIMPANI_EVT_MIT_TOL_NS 0ULL

/* Record states. FREE is the zero-filled initial state. */
#define TIMPANI_EVT_ST_FREE 0U
#define TIMPANI_EVT_ST_QUEUED 1U
#define TIMPANI_EVT_ST_RUNNING 2U
#define TIMPANI_EVT_ST_COMPLETED 3U /* terminal from here on */
#define TIMPANI_EVT_ST_DISCARDED 4U
#define TIMPANI_EVT_ST_CANCELLED 5U /* closed by TIMPANI before the start */
#define TIMPANI_EVT_ST_ABANDONED 6U /* closed by TIMPANI while running */
#define TIMPANI_EVT_ST_REVOKED 7U   /* post rolled back: never an Event */

#define TIMPANI_EVT_W_STATE_MASK 0xFFULL
#define TIMPANI_EVT_W_MISSED (1ULL << 8) /* set once per Job, never cleared */
#define TIMPANI_EVT_W_SEQ_SHIFT 32

/* ---- layout ---- */

struct timpani_evt_rec {
    uint64_t word;     /*   0 seq << 32 | MISSED | state */
    uint64_t gen;      /*   8 registration generation at acceptance */
    uint64_t t_arr_ns; /*  16 CLOCK_MONOTONIC arrival time */
    uint64_t t_dl_ns;  /*  24 t_arr_ns + deadline, fixed at acceptance */
    uint32_t len;      /*  32 payload bytes */
    uint32_t _pad0;    /*  36 */
    uint8_t payload[TIMPANI_EVT_PAYLOAD_MAX]; /* 40..103 */
    uint8_t _reserved[24];                    /* 104..127 */
};

/* Cumulative counters over the life of the object; only ever raised. */
struct timpani_evt_cnt {
    uint64_t arrivals, accepted, overflow, revoked; /* post side */
    uint64_t started, completed, discarded;         /* worker */
    uint64_t cancelled, abandoned, missed;          /* closing and marks */
    uint64_t mit_viol;                              /* post side */
};

struct timpani_evt_slot {
    char name[TIMPANI_EVT_NAME_LEN]; /*   0 task_id, pinned for the object */
    uint32_t counter;                /*  16 futex word: posts, (de)activation */
    uint32_t active;                 /*  20 0 inactive, 1 active */
    uint64_t gen;          /*  24 instance_id low 32 << 32 | bind_gen */
    uint32_t mit_us;       /*  32 minimum inter-arrival time, 0 = none */
    uint32_t deadline_us;  /*  36 relative deadline D */
    uint32_t head;         /*  40 oldest not passed record (free-running) */
    uint32_t tail;         /*  44 next seq to post (poster-owned) */
    uint64_t last_arr_ns;  /*  48 t_arr of the latest arrival, 0 = none */
    uint64_t last_viol_ns; /*  56 t_arr of the latest MIT violation */
    struct timpani_evt_cnt cnt; /*  64..151 */
    uint64_t resp_max_ns;       /* 152 max t_end - t_arr, worker-written */
    uint8_t _pad2[32];          /* 160..191 */
    struct timpani_evt_rec ring[TIMPANI_EVT_QDEPTH]; /* 192..1215 */
};

struct timpani_evt_hdr {
    uint32_t magic;       /*  0 written last when the object is ready */
    uint32_t version;     /*  4 TIMPANI_EVT_SHM_VERSION */
    uint32_t slot_count;  /*  8 TIMPANI_EVT_SLOTS */
    uint32_t slot_size;   /* 12 sizeof(struct timpani_evt_slot) */
    uint64_t instance_id; /* 16 nonzero, new for every daemon start */
    uint8_t _pad[40];     /* 24..63 */
};

struct timpani_evt_shm {
    struct timpani_evt_hdr hdr;
    struct timpani_evt_slot slots[TIMPANI_EVT_SLOTS];
};

TIMPANI_EVT_STATIC_ASSERT(sizeof(struct timpani_evt_rec) == 128,
                          "Event record is 128 bytes");
TIMPANI_EVT_STATIC_ASSERT(offsetof(struct timpani_evt_rec, payload) == 40,
                          "payload follows len");
TIMPANI_EVT_STATIC_ASSERT(sizeof(struct timpani_evt_cnt) == 88,
                          "11 counters of 8 bytes");
TIMPANI_EVT_STATIC_ASSERT(sizeof(struct timpani_evt_hdr) == 64,
                          "header is 64 bytes");
TIMPANI_EVT_STATIC_ASSERT(offsetof(struct timpani_evt_hdr, instance_id) == 16,
                          "instance_id at 16");
TIMPANI_EVT_STATIC_ASSERT(offsetof(struct timpani_evt_slot, counter) == 16,
                          "futex word at 16");
TIMPANI_EVT_STATIC_ASSERT(offsetof(struct timpani_evt_slot, gen) == 24,
                          "gen at 24");
TIMPANI_EVT_STATIC_ASSERT(offsetof(struct timpani_evt_slot, cnt) == 64,
                          "counters at 64");
TIMPANI_EVT_STATIC_ASSERT(offsetof(struct timpani_evt_slot, ring) == 192,
                          "ring starts on a 64-byte boundary");
TIMPANI_EVT_STATIC_ASSERT(sizeof(struct timpani_evt_slot) == 1216,
                          "slot is 1216 bytes (19 cache lines)");
TIMPANI_EVT_STATIC_ASSERT(offsetof(struct timpani_evt_shm, slots) == 64,
                          "slots follow the header");
TIMPANI_EVT_STATIC_ASSERT(sizeof(struct timpani_evt_shm) == 38976,
                          "object = 64 + 32 * 1216 bytes");
TIMPANI_EVT_STATIC_ASSERT((TIMPANI_EVT_QDEPTH & TIMPANI_EVT_QMASK) == 0,
                          "queue depth is a power of two");

/* ---- seq_cst access to shared fields ---- */

static inline uint64_t timpani_evt_ld64(const uint64_t* p)
{
    return __atomic_load_n(p, __ATOMIC_SEQ_CST);
}

static inline uint32_t timpani_evt_ld32(const uint32_t* p)
{
    return __atomic_load_n(p, __ATOMIC_SEQ_CST);
}

static inline void timpani_evt_st64(uint64_t* p, uint64_t v)
{
    __atomic_store_n(p, v, __ATOMIC_SEQ_CST);
}

static inline void timpani_evt_st32(uint32_t* p, uint32_t v)
{
    __atomic_store_n(p, v, __ATOMIC_SEQ_CST);
}

static inline void timpani_evt_inc64(uint64_t* p)
{
    __atomic_fetch_add(p, 1, __ATOMIC_SEQ_CST);
}

static inline void timpani_evt_inc32(uint32_t* p)
{
    __atomic_fetch_add(p, 1, __ATOMIC_SEQ_CST);
}

/* On failure *expected holds the value read. */
static inline int timpani_evt_cas64(uint64_t* p, uint64_t* expected,
                                    uint64_t desired)
{
    return __atomic_compare_exchange_n(p, expected, desired, 0,
                                       __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST);
}

static inline int timpani_evt_cas32(uint32_t* p, uint32_t expected,
                                    uint32_t desired)
{
    return __atomic_compare_exchange_n(p, &expected, desired, 0,
                                       __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST);
}

/* ---- state word ---- */

static inline uint32_t timpani_evt_w_state(uint64_t w)
{
    return (uint32_t)(w & TIMPANI_EVT_W_STATE_MASK);
}

static inline uint32_t timpani_evt_w_seq(uint64_t w)
{
    return (uint32_t)(w >> TIMPANI_EVT_W_SEQ_SHIFT);
}

static inline int timpani_evt_w_missed(uint64_t w)
{
    return (w & TIMPANI_EVT_W_MISSED) != 0;
}

static inline uint64_t timpani_evt_w_make(uint32_t seq, uint32_t state,
                                          int missed)
{
    return ((uint64_t)seq << TIMPANI_EVT_W_SEQ_SHIFT) |
           (missed ? TIMPANI_EVT_W_MISSED : 0ULL) | (uint64_t)state;
}

static inline int timpani_evt_st_terminal(uint32_t state)
{
    return state >= TIMPANI_EVT_ST_COMPLETED;
}

static inline int timpani_evt_st_live(uint32_t state)
{
    return state == TIMPANI_EVT_ST_QUEUED || state == TIMPANI_EVT_ST_RUNNING;
}

static inline struct timpani_evt_rec* timpani_evt_rec_of(
    struct timpani_evt_slot* sl, uint32_t seq)
{
    return &sl->ring[seq & TIMPANI_EVT_QMASK];
}

/* ---- object, names, lookup ---- */

/* Returns 1 when the header describes this layout and is ready. */
static inline int timpani_evt_shm_header_ok(const struct timpani_evt_shm* shm)
{
    return timpani_evt_ld32(&shm->hdr.magic) == TIMPANI_EVT_SHM_MAGIC &&
           shm->hdr.version == TIMPANI_EVT_SHM_VERSION &&
           shm->hdr.slot_count == TIMPANI_EVT_SLOTS &&
           shm->hdr.slot_size == sizeof(struct timpani_evt_slot) &&
           shm->hdr.instance_id != 0;
}

/* Payload check of a post: at most PAYLOAD_MAX bytes, never NULL with data. */
static inline int timpani_evt_payload_ok(const void* payload, uint32_t len)
{
    return len <= TIMPANI_EVT_PAYLOAD_MAX && (len == 0 || payload != NULL);
}

/* Length of a valid task_id (1..15 bytes), or 0. */
static inline size_t timpani_evt_name_len(const char* name)
{
    size_t n = 0;

    if (name == NULL) return 0;
    while (n < TIMPANI_EVT_NAME_LEN && name[n] != '\0') ++n;
    return n < TIMPANI_EVT_NAME_LEN ? n : 0;
}

/* Copies the pinned name byte by byte; @out holds TIMPANI_EVT_NAME_LEN. */
static inline void timpani_evt_shm_load_name(const struct timpani_evt_slot* sl,
                                             char* out)
{
    size_t i;

    for (i = 0; i < TIMPANI_EVT_NAME_LEN; ++i)
        out[i] = __atomic_load_n(&sl->name[i], __ATOMIC_RELAXED);
    out[TIMPANI_EVT_NAME_LEN - 1] = '\0';
}

static inline int timpani_evt_shm_name_is(const struct timpani_evt_slot* sl,
                                          const char* name)
{
    char pinned[TIMPANI_EVT_NAME_LEN];

    timpani_evt_shm_load_name(sl, pinned);
    return pinned[0] != '\0' &&
           strncmp(pinned, name, TIMPANI_EVT_NAME_LEN) == 0;
}

/* Index of the slot pinned to @name, or -1. Bounded scan, no syscall. */
static inline int timpani_evt_shm_find(const struct timpani_evt_shm* shm,
                                       const char* name)
{
    uint32_t i;

    if (timpani_evt_name_len(name) == 0) return -1;
    for (i = 0; i < TIMPANI_EVT_SLOTS; ++i)
        if (timpani_evt_shm_name_is(&shm->slots[i], name)) return (int)i;
    return -1;
}

static inline uint64_t timpani_evt_shm_gen(uint64_t instance_id,
                                           uint32_t bind_gen)
{
    return ((uint64_t)(uint32_t)instance_id << 32) | bind_gen;
}

/* ---- ring head (R-a: head passes only a terminal record of its seq) ---- */

static inline void timpani_evt_shm_advance_head(struct timpani_evt_slot* sl,
                                                uint32_t seq)
{
    /* A failure means another party already passed this record. */
    (void)timpani_evt_cas32(&sl->head, seq, seq + 1U);
}

static inline void timpani_evt_shm_help_head(struct timpani_evt_slot* sl)
{
    uint32_t i;

    /* Bounded: head can pass at most QDEPTH records per call. */
    for (i = 0; i < TIMPANI_EVT_QDEPTH; ++i) {
        const uint32_t h = timpani_evt_ld32(&sl->head);
        const uint64_t w = timpani_evt_ld64(&timpani_evt_rec_of(sl, h)->word);
        if (timpani_evt_w_seq(w) != h ||
            !timpani_evt_st_terminal(timpani_evt_w_state(w)))
            return;
        timpani_evt_shm_advance_head(sl, h);
    }
}

/* The protocol is split out only to keep each file short. */
#include "timpani_evt_shm_proto.h"
