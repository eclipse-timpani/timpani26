// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

/*
 * Internal protocol of the TT completion object: format and stop (daemon),
 * bind and end write (libttsched), end read (deadline monitor). LLD-013 3.3
 * to 3.6. Not installed. Pure: no system call, no lock, no allocation; the
 * clock is a callback.
 *
 * Counters and TT publication generations wrap at 32 bits, so they are
 * compared only as signed differences.
 */

#include "timpani_ttjob_shm.h"

/* CLOCK_TAI in ns, or TIMPANI_TTJOB_CLOCK_FAILED. */
typedef uint64_t (*timpani_ttjob_clock_fn)(void* ctx);

/* A failed clock read gives t_end = UINT64_MAX: the Job counts as late, no
 * hidden miss (rule of the Event object). */
#define TIMPANI_TTJOB_CLOCK_FAILED UINT64_MAX

/* A Job inside one slot. A struct, so generation and counter cannot be
 * swapped. */
struct timpani_ttjob_id {
    uint32_t tt_gen;
    uint32_t counter;
};

/* What a client remembers of its last bind; all 0 = not bound. */
struct timpani_ttjob_bind {
    uint64_t bind_word;
    uint64_t instance_id;
};

enum timpani_ttjob_end {
    TIMPANI_TTJOB_NO_END = 0,  /* open, or expired once now > t_dl */
    TIMPANI_TTJOB_IN_PROGRESS, /* no verdict in this scan: look again */
    TIMPANI_TTJOB_OVERWRITTEN, /* closed without verdict */
    TIMPANI_TTJOB_VALID,       /* judged with t_end */
};

/*
 * The five loads of one end read, in load order. The word holds the counter
 * and not the generation, so w1 == w2 alone does not show that a Job with the
 * same counter and another TT publication generation wrote its whole end
 * inside the read. The writer stores t_end before tt_gen and tt_gen before
 * DONE; the reader loads tt_gen before t_end and once more after w2. A read
 * with w1 == w2 and tt_gen == tt_gen2 therefore holds the t_end of the Job
 * that tt_gen names.
 */
struct timpani_ttjob_sample {
    uint64_t w1;
    uint32_t tt_gen;
    uint64_t t_end_ns;
    uint64_t w2;
    uint32_t tt_gen2;
};

/*
 * Full memory barrier between a store or load of shared memory and a clock
 * read (LLD-013 3.4). Two places need it: the library between its BUSY store
 * and its clock read, and the monitor between its clock reads and its record
 * loads. Without them a monitor that sees no end after the deadline could
 * still meet an end stamped before it.
 *
 * AArch64: "dsb ish", because "dmb" orders memory accesses only and a counter
 * register read is not one. Elsewhere the seq_cst fence.
 *
 * Both branches also rely on clock_gettime() in the vDSO reading the counter
 * in order: "lfence" or "rdtscp" on x86-64; on AArch64 an "isb" before the
 * read or the self-synchronized counter, because a system register read may
 * pass a "dsb". A clock callback with a raw counter read adds its own "isb"
 * (x86-64: "lfence").
 *
 * This needs a code review for each target architecture. A host test cannot
 * prove it.
 */
static inline void timpani_ttjob_full_barrier(void)
{
#if defined(__aarch64__)
    __asm__ __volatile__("dsb ish" : : : "memory");
#else
    __atomic_thread_fence(__ATOMIC_SEQ_CST);
#endif
}

/* ---- daemon (LLD-013 3.6) ---- */

/* The word goes first, so a record is EMPTY before its fields change. */
static inline void timpani_ttjob_shm_clear_slot(struct timpani_ttjob_slot* sl)
{
    size_t i, k;

    timpani_ttjob_st64(&sl->bind_word, 0);
    for (i = 0; i < sizeof sl->_pad; ++i)
        __atomic_store_n(&sl->_pad[i], (uint8_t)0, __ATOMIC_SEQ_CST);
    for (k = 0; k < TIMPANI_TTJOB_RING_DEPTH; ++k) {
        struct timpani_ttjob_rec* r = &sl->done[k];

        timpani_ttjob_st64(&r->word, 0);
        timpani_ttjob_st64(&r->t_end_ns, 0);
        timpani_ttjob_st32(&r->tt_gen, 0);
        for (i = 0; i < sizeof r->_reserved / sizeof r->_reserved[0]; ++i)
            timpani_ttjob_st32(&r->_reserved[i], 0);
    }
}

/*
 * In place, also while a client of an earlier daemon run maps the object:
 * only atomic stores, each field with its own width, and no memset. Order:
 * magic 0, all slots 0, header fields, instance_id, magic. TT publication
 * generations repeat after a restart, so no word of an earlier run may stay.
 * Returns 0, or -1 for instance_id 0 (nothing written).
 */
static inline int timpani_ttjob_shm_format(struct timpani_ttjob_shm* shm,
                                           uint64_t instance_id)
{
    struct timpani_ttjob_hdr* h = &shm->hdr;
    size_t i;

    if (instance_id == 0) return -1;
    timpani_ttjob_st32(&h->magic, 0);
    for (i = 0; i < TIMPANI_TTJOB_SLOTS; ++i)
        timpani_ttjob_shm_clear_slot(&shm->slots[i]);
    timpani_ttjob_st32(&h->version, TIMPANI_TTJOB_SHM_VERSION);
    timpani_ttjob_st32(&h->slot_count, TIMPANI_TTJOB_SLOTS);
    timpani_ttjob_st32(&h->slot_size,
                       (uint32_t)sizeof(struct timpani_ttjob_slot));
    timpani_ttjob_st32(&h->ring_depth, TIMPANI_TTJOB_RING_DEPTH);
    timpani_ttjob_st32(&h->_pad0, 0);
    for (i = 0; i < sizeof h->_pad1; ++i)
        __atomic_store_n(&h->_pad1[i], (uint8_t)0, __ATOMIC_SEQ_CST);
    timpani_ttjob_st64(&h->instance_id, instance_id);
    timpani_ttjob_st32(&h->magic, TIMPANI_TTJOB_SHM_MAGIC);
    return 0;
}

/* Only the magic: a client that kept its mapping still finds the instance. */
static inline void timpani_ttjob_shm_deactivate(struct timpani_ttjob_shm* shm)
{
    timpani_ttjob_st32(&shm->hdr.magic, 0);
}

/* ---- library: bind (LLD-013 3.3) ---- */

/*
 * Does nothing for idx >= SLOTS or a header that is not ok. Stores a new bind
 * word when @mine has another instance_id or another tt_gen than now, or when
 * the word in the slot is not mine->bind_word; then updates @mine. Returns 1
 * if it stored, else 0. The caller binds before it waits, so every release
 * that is published later is newer than the bind point.
 *
 * The header check includes the magic. It closes most of the window in which
 * a restarted daemon has cleared the slot but not yet stored the new
 * instance_id; a bind in that window would leave a word of the earlier run.
 */
static inline int timpani_ttjob_shm_bind(struct timpani_ttjob_shm* shm,
                                         uint32_t idx,
                                         struct timpani_ttjob_id snapshot,
                                         struct timpani_ttjob_bind* mine)
{
    uint64_t instance_id, in_slot, word;

    if (idx >= TIMPANI_TTJOB_SLOTS || !timpani_ttjob_shm_header_ok(shm))
        return 0;
    instance_id = timpani_ttjob_ld64(&shm->hdr.instance_id);
    in_slot = timpani_ttjob_ld64(&shm->slots[idx].bind_word);
    if (mine->instance_id == instance_id &&
        timpani_ttjob_bind_gen(mine->bind_word) == snapshot.tt_gen &&
        in_slot == mine->bind_word)
        return 0;
    word = timpani_ttjob_bind_make(snapshot.tt_gen, snapshot.counter);
    timpani_ttjob_st64(&shm->slots[idx].bind_word, word);
    mine->bind_word = word;
    mine->instance_id = instance_id;
    return 1;
}

/* ---- library: end write (LLD-013 3.4) ---- */

/*
 * End write guard: exactly two loads. 0 for idx >= SLOTS or bind_word 0. It
 * stops a client of an earlier owner of the slot and a client that took its
 * Job before a daemon restart. It is a check before the stores and not one
 * atomic step with them (LLD-013 11).
 */
static inline int timpani_ttjob_shm_guard_ok(
    const struct timpani_ttjob_shm* shm, uint32_t idx,
    const struct timpani_ttjob_bind* mine)
{
    if (idx >= TIMPANI_TTJOB_SLOTS || mine->bind_word == 0) return 0;
    return timpani_ttjob_ld64(&shm->slots[idx].bind_word) == mine->bind_word &&
           timpani_ttjob_ld64(&shm->hdr.instance_id) == mine->instance_id;
}

/* Step (1) plus the full barrier; the caller reads the clock next. */
static inline void timpani_ttjob_shm_end_begin(struct timpani_ttjob_slot* sl,
                                               uint32_t counter)
{
    timpani_ttjob_st64(&sl->done[counter & TIMPANI_TTJOB_RING_MASK].word,
                       timpani_ttjob_w_make(counter, TIMPANI_TTJOB_ST_BUSY));
    timpani_ttjob_full_barrier();
}

/* Steps (3) and (4): t_end, tt_gen, DONE. */
static inline void timpani_ttjob_shm_end_finish(struct timpani_ttjob_slot* sl,
                                                struct timpani_ttjob_id job,
                                                uint64_t t_end_ns)
{
    struct timpani_ttjob_rec* r =
        &sl->done[job.counter & TIMPANI_TTJOB_RING_MASK];

    timpani_ttjob_st64(&r->t_end_ns, t_end_ns);
    timpani_ttjob_st32(&r->tt_gen, job.tt_gen);
    timpani_ttjob_st64(
        &r->word, timpani_ttjob_w_make(job.counter, TIMPANI_TTJOB_ST_DONE));
}

/* Guard, begin, clock, finish. Returns 1 if written, 0 if the guard refused
 * (then the clock is not read). */
static inline int timpani_ttjob_shm_write_end(
    struct timpani_ttjob_shm* shm, uint32_t idx, struct timpani_ttjob_id job,
    const struct timpani_ttjob_bind* mine, timpani_ttjob_clock_fn clock,
    void* ctx)
{
    struct timpani_ttjob_slot* sl;
    uint64_t t_end_ns;

    if (!timpani_ttjob_shm_guard_ok(shm, idx, mine)) return 0;
    sl = &shm->slots[idx];
    timpani_ttjob_shm_end_begin(sl, job.counter);
    t_end_ns = clock(ctx);
    timpani_ttjob_shm_end_finish(sl, job, t_end_ns);
    return 1;
}

/* ---- monitor: end read (LLD-013 3.5) ---- */

/* A BUSY word has no valid tt_gen yet: only the counter is compared. An older
 * counter is the end of an older Job, also of a writer that died in it. */
static inline enum timpani_ttjob_end timpani_ttjob_classify_busy(
    uint32_t word_counter, uint32_t counter)
{
    if (word_counter == counter) return TIMPANI_TTJOB_IN_PROGRESS;
    return (int32_t)(word_counter - counter) > 0 ? TIMPANI_TTJOB_OVERWRITTEN
                                                 : TIMPANI_TTJOB_NO_END;
}

/*
 * Pure decision of LLD-013 3.5. A state other than EMPTY, BUSY, DONE is
 * OVERWRITTEN (closed without verdict, never a miss). A DONE record is
 * compared in Job order, generation first: the legacy mode adds one to every
 * counter at a new TT publication, so the counter alone does not decide.
 */
static inline enum timpani_ttjob_end timpani_ttjob_classify_end(
    const struct timpani_ttjob_sample* s, struct timpani_ttjob_id job)
{
    const uint32_t state = timpani_ttjob_w_state(s->w1);
    const uint32_t word_counter = timpani_ttjob_w_counter(s->w1);
    int32_t gen_diff, counter_diff;

    if (state == TIMPANI_TTJOB_ST_EMPTY) return TIMPANI_TTJOB_NO_END;
    if (state == TIMPANI_TTJOB_ST_BUSY)
        return timpani_ttjob_classify_busy(word_counter, job.counter);
    if (state != TIMPANI_TTJOB_ST_DONE) return TIMPANI_TTJOB_OVERWRITTEN;
    if (s->w2 != s->w1) /* this Job began its end write, or a newer one did */
        return timpani_ttjob_w_counter(s->w2) == job.counter
                   ? TIMPANI_TTJOB_IN_PROGRESS
                   : TIMPANI_TTJOB_OVERWRITTEN;
    if (s->tt_gen2 != s->tt_gen) /* a whole end write fell inside the read */
        return TIMPANI_TTJOB_IN_PROGRESS;
    gen_diff = (int32_t)(s->tt_gen - job.tt_gen);
    counter_diff = (int32_t)(word_counter - job.counter);
    if (gen_diff == 0 && counter_diff == 0) return TIMPANI_TTJOB_VALID;
    if (gen_diff > 0 || (gen_diff == 0 && counter_diff > 0))
        return TIMPANI_TTJOB_OVERWRITTEN;
    return TIMPANI_TTJOB_NO_END;
}

/* First part of one end read: w1, then tt_gen. Split from the second part so
 * that a host test can put an end write between the two. */
static inline void timpani_ttjob_shm_read_begin(
    const struct timpani_ttjob_rec* r, struct timpani_ttjob_sample* s)
{
    s->w1 = timpani_ttjob_ld64(&r->word);
    s->tt_gen = timpani_ttjob_ld32(&r->tt_gen);
}

/* Second part of one end read: t_end, w2, then tt_gen once more. */
static inline void timpani_ttjob_shm_read_finish(
    const struct timpani_ttjob_rec* r, struct timpani_ttjob_sample* s)
{
    s->t_end_ns = timpani_ttjob_ld64(&r->t_end_ns);
    s->w2 = timpani_ttjob_ld64(&r->word);
    s->tt_gen2 = timpani_ttjob_ld32(&r->tt_gen);
}

/* Loads w1, tt_gen, t_end, w2, tt_gen once, then classifies. @t_end_ns is set
 * only for VALID. No retry: a record that changed is settled by the next
 * scan. */
static inline enum timpani_ttjob_end timpani_ttjob_shm_read_end(
    const struct timpani_ttjob_slot* sl, struct timpani_ttjob_id job,
    uint64_t* t_end_ns)
{
    const struct timpani_ttjob_rec* r =
        &sl->done[job.counter & TIMPANI_TTJOB_RING_MASK];
    struct timpani_ttjob_sample s;
    enum timpani_ttjob_end end;

    timpani_ttjob_shm_read_begin(r, &s);
    timpani_ttjob_shm_read_finish(r, &s);
    end = timpani_ttjob_classify_end(&s, job);
    if (end == TIMPANI_TTJOB_VALID) *t_end_ns = s.t_end_ns;
    return end;
}
