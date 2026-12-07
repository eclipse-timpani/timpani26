// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

/*
 * Internal /timpani_evt Event protocol: post, take, end and the deadline
 * mark (library and monitor side), and the writer rules the daemon uses
 * (format, pin, activate, deactivate with the close rule). Included by
 * timpani_evt_shm.h; not installed. LLD-008 §5.6 protocols 1, 5, 6 and
 * §6.2. Pure: no system call; the caller wakes or waits on slot->counter.
 *
 * Writers per field (P1): the poster writes the record at tail, tail, the
 * arrival counters, last_arr_ns and last_viol_ns. The worker takes and ends
 * Jobs and writes started, completed, discarded and resp_max_ns. The
 * daemon writes name, active, gen, mit_us, deadline_us and closes records.
 * A deadline mark (MISSED) is set by exactly one successful CAS, and only
 * the party whose CAS set it raises cnt.missed.
 */

#include "timpani_evt_shm.h"

enum timpani_evt_close_mode {
    TIMPANI_EVT_KEEP_RUNNING = 0,    /* worker alive: it ends its own Job */
    TIMPANI_EVT_ABANDON_RUNNING = 1, /* (re)binding: close running Jobs */
};

enum timpani_evt_take {
    TIMPANI_EVT_TAKE_OK = 0,       /* Job started, *ev and *job filled */
    TIMPANI_EVT_TAKE_EMPTY = 1,    /* nothing to take: wait on the word */
    TIMPANI_EVT_TAKE_INACTIVE = 2, /* slot not active */
};

/* Worker-private copy of the open Job; the shared record is not re-read. */
struct timpani_evt_job {
    uint64_t gen;
    uint64_t t_arr_ns;
    uint64_t t_dl_ns;
    uint32_t seq;
};

/* Clock of the end transition (CLOCK_MONOTONIC in the library). */
typedef uint64_t (*timpani_evt_clock_fn)(void* ctx);

/* An end clock that cannot be read returns this: the Job counts as late
 * (no hidden miss), but its response time is not recorded. */
#define TIMPANI_EVT_CLOCK_FAILED UINT64_MAX

/* ---- close rule (LLD §5.6 protocol 5, protocol 6 case 3 and 4) ---- */

/* One CAS from @w to @new_st, keeping or adding MISSED. 1 if it won. */
static inline int timpani_evt_shm_close_word(struct timpani_evt_slot* sl,
                                             struct timpani_evt_rec* r,
                                             uint64_t w, uint32_t new_st,
                                             uint64_t now_ns)
{
    /* t_dl is read after the word; the CAS validates the occupant (R-c). */
    const uint64_t t_dl = timpani_evt_ld64(&r->t_dl_ns);
    const int miss = !timpani_evt_w_missed(w) && now_ns > t_dl;
    const uint64_t nw = timpani_evt_w_make(timpani_evt_w_seq(w), new_st,
                                           timpani_evt_w_missed(w) || miss);

    if (!timpani_evt_cas64(&r->word, &w, nw)) return 0;
    timpani_evt_inc64(new_st == TIMPANI_EVT_ST_CANCELLED ? &sl->cnt.cancelled
                                                         : &sl->cnt.abandoned);
    if (miss) timpani_evt_inc64(&sl->cnt.missed);
    return 1;
}

/* Closes one record if it is QUEUED, or RUNNING under ABANDON_RUNNING. */
static inline void timpani_evt_shm_close_rec(struct timpani_evt_slot* sl,
                                             struct timpani_evt_rec* r,
                                             enum timpani_evt_close_mode mode,
                                             uint64_t now_ns)
{
    for (;;) {
        const uint64_t w = timpani_evt_ld64(&r->word);
        const uint32_t st = timpani_evt_w_state(w);
        uint32_t new_st;

        if (st == TIMPANI_EVT_ST_QUEUED)
            new_st = TIMPANI_EVT_ST_CANCELLED;
        else if (st == TIMPANI_EVT_ST_RUNNING &&
                 mode == TIMPANI_EVT_ABANDON_RUNNING)
            new_st = TIMPANI_EVT_ST_ABANDONED;
        else
            return; /* terminal, FREE, or RUNNING kept for its worker */
        if (timpani_evt_shm_close_word(sl, r, w, new_st, now_ns)) return;
        /* A take, an end or a mark changed the word: decide again. */
    }
}

/* Scans all QDEPTH records, not head..tail, so a moving head is harmless. */
static inline void timpani_evt_shm_close_all(struct timpani_evt_slot* sl,
                                             enum timpani_evt_close_mode mode,
                                             uint64_t now_ns)
{
    uint32_t i;

    for (i = 0; i < TIMPANI_EVT_QDEPTH; ++i)
        timpani_evt_shm_close_rec(sl, &sl->ring[i], mode, now_ns);
}

/* ---- writer side (daemon) ---- */

/*
 * Formats a fresh, not yet shared object: slots cleared, header written,
 * magic last. Returns TIMPANI_EVT_E_INVAL for a zero @instance_id.
 */
static inline int timpani_evt_shm_format(struct timpani_evt_shm* shm,
                                         uint64_t instance_id)
{
    if (instance_id == 0) return TIMPANI_EVT_E_INVAL;
    timpani_evt_st32(&shm->hdr.magic, 0U);
    memset(shm->slots, 0, sizeof shm->slots);
    memset(shm->hdr._pad, 0, sizeof shm->hdr._pad);
    shm->hdr.version = TIMPANI_EVT_SHM_VERSION;
    shm->hdr.slot_count = TIMPANI_EVT_SLOTS;
    shm->hdr.slot_size = (uint32_t)sizeof(struct timpani_evt_slot);
    shm->hdr.instance_id = instance_id;
    timpani_evt_st32(&shm->hdr.magic, TIMPANI_EVT_SHM_MAGIC);
    return 0;
}

/*
 * Pins @name to slot @idx for the life of the object. Pinning the same name
 * again is a no-op; another name on a pinned slot is TIMPANI_EVT_E_STATE.
 */
static inline int timpani_evt_shm_pin(struct timpani_evt_shm* shm, uint32_t idx,
                                      const char* name)
{
    const size_t len = timpani_evt_name_len(name);
    struct timpani_evt_slot* sl;
    char pinned[TIMPANI_EVT_NAME_LEN];
    size_t i;

    if (idx >= TIMPANI_EVT_SLOTS || len == 0) return TIMPANI_EVT_E_INVAL;
    sl = &shm->slots[idx];
    timpani_evt_shm_load_name(sl, pinned);
    if (pinned[0] != '\0')
        return strncmp(pinned, name, TIMPANI_EVT_NAME_LEN) == 0
                   ? 0
                   : TIMPANI_EVT_E_STATE;
    for (i = 0; i < TIMPANI_EVT_NAME_LEN; ++i)
        __atomic_store_n(&sl->name[i], i < len ? name[i] : '\0',
                         __ATOMIC_SEQ_CST);
    return 0;
}

/*
 * Activation at binding time (LLD §5.6 protocol 1): closes what an earlier
 * binding left, publishes D, MIT and the new generation, then marks the
 * slot active and raises the wake word. The caller then does
 * FUTEX_WAKE(&slot->counter, INT_MAX) and may read the counter baselines.
 */
static inline int timpani_evt_shm_activate(struct timpani_evt_shm* shm,
                                           uint32_t idx, uint32_t deadline_us,
                                           uint32_t mit_us, uint32_t bind_gen,
                                           uint64_t now_ns)
{
    struct timpani_evt_slot* sl;

    if (idx >= TIMPANI_EVT_SLOTS || deadline_us == 0)
        return TIMPANI_EVT_E_INVAL;
    sl = &shm->slots[idx];
    if (__atomic_load_n(&sl->name[0], __ATOMIC_SEQ_CST) == '\0')
        return TIMPANI_EVT_E_STATE;
    timpani_evt_st32(&sl->active, 0U);
    timpani_evt_shm_close_all(sl, TIMPANI_EVT_ABANDON_RUNNING, now_ns);
    timpani_evt_shm_help_head(sl);
    timpani_evt_st32(&sl->mit_us, mit_us);
    timpani_evt_st32(&sl->deadline_us, deadline_us);
    timpani_evt_st64(&sl->last_arr_ns, 0U);
    timpani_evt_st64(&sl->gen,
                     timpani_evt_shm_gen(shm->hdr.instance_id, bind_gen));
    timpani_evt_st32(&sl->active, 1U);
    timpani_evt_inc32(&sl->counter);
    return 0;
}

/*
 * Deactivation (LLD §5.6 protocol 5): no new post passes the active check,
 * queued records are cancelled (running ones too under ABANDON_RUNNING),
 * head passes the closed records and the wake word is raised. The caller
 * then does FUTEX_WAKE(&slot->counter, INT_MAX).
 */
static inline int timpani_evt_shm_deactivate(struct timpani_evt_shm* shm,
                                             uint32_t idx,
                                             enum timpani_evt_close_mode mode,
                                             uint64_t now_ns)
{
    struct timpani_evt_slot* sl;

    if (idx >= TIMPANI_EVT_SLOTS || (mode != TIMPANI_EVT_KEEP_RUNNING &&
                                     mode != TIMPANI_EVT_ABANDON_RUNNING))
        return TIMPANI_EVT_E_INVAL;
    sl = &shm->slots[idx];
    timpani_evt_st32(&sl->active, 0U);
    timpani_evt_shm_close_all(sl, mode, now_ns);
    timpani_evt_shm_help_head(sl);
    timpani_evt_inc32(&sl->counter);
    return 0;
}

/*
 * Deadline mark (LLD §5.9, protocol 6 case 1): sets MISSED on the QUEUED or
 * RUNNING record ring[@i] of the current generation when @now_ns > t_dl.
 * Returns 1 only when this call set the mark (and raised cnt.missed).
 */
static inline int timpani_evt_shm_mark_missed(struct timpani_evt_slot* sl,
                                              uint32_t i, uint64_t now_ns)
{
    struct timpani_evt_rec* r;

    if (i >= TIMPANI_EVT_QDEPTH) return 0;
    r = &sl->ring[i];
    for (;;) {
        uint64_t w = timpani_evt_ld64(&r->word);
        uint64_t t_dl, gen;

        if (!timpani_evt_st_live(timpani_evt_w_state(w)) ||
            timpani_evt_w_missed(w))
            return 0;
        t_dl = timpani_evt_ld64(&r->t_dl_ns);
        gen = timpani_evt_ld64(&r->gen);
        if (timpani_evt_ld64(&r->word) != w) continue; /* R-c: re-read */
        /* An earlier binding's record changes no state (LLD A9). */
        if (gen != timpani_evt_ld64(&sl->gen) || now_ns <= t_dl) return 0;
        if (timpani_evt_cas64(&r->word, &w, w | TIMPANI_EVT_W_MISSED)) {
            timpani_evt_inc64(&sl->cnt.missed);
            return 1;
        }
    }
}

/* ---- post (LLD §6.2 post steps a-f) ---- */

static inline int timpani_evt_shm_accepted(struct timpani_evt_id* id_out,
                                           uint64_t gen, uint32_t seq)
{
    if (id_out != NULL) {
        id_out->gen = gen;
        id_out->seq = seq;
    }
    return 0;
}

/* (c) From here on the post is an arrival: accepted, full or revoked. */
static inline void timpani_evt_shm_count_arrival(struct timpani_evt_slot* sl,
                                                 uint64_t t_arr, uint64_t last)
{
    const uint64_t mit_ns =
        (uint64_t)timpani_evt_ld32(&sl->mit_us) * TIMPANI_EVT_NS_PER_US;

    timpani_evt_st64(&sl->last_arr_ns, t_arr);
    timpani_evt_inc64(&sl->cnt.arrivals);
    if (last != 0 && mit_ns != 0 &&
        t_arr - last + TIMPANI_EVT_MIT_TOL_NS < mit_ns) {
        /* Counted only: the violating Event is still accepted. */
        timpani_evt_st64(&sl->last_viol_ns, t_arr);
        timpani_evt_inc64(&sl->cnt.mit_viol);
    }
}

/* (d) Recovers a record a dead poster published without advancing tail
 * (R-b), then checks for room. Returns 0 with *tail_out or E_FULL. */
static inline int timpani_evt_shm_reserve(struct timpani_evt_slot* sl,
                                          uint32_t* tail_out)
{
    uint32_t tail = timpani_evt_ld32(&sl->tail);
    const uint64_t w = timpani_evt_ld64(&timpani_evt_rec_of(sl, tail)->word);

    if (timpani_evt_w_state(w) != TIMPANI_EVT_ST_FREE &&
        timpani_evt_w_seq(w) == tail) {
        timpani_evt_st32(&sl->tail, ++tail);
        timpani_evt_inc64(&sl->cnt.accepted);
    }
    if (tail - timpani_evt_ld32(&sl->head) >= TIMPANI_EVT_QDEPTH) {
        timpani_evt_shm_help_head(sl);
        if (tail - timpani_evt_ld32(&sl->head) >= TIMPANI_EVT_QDEPTH) {
            timpani_evt_inc64(&sl->cnt.overflow);
            return TIMPANI_EVT_E_FULL;
        }
    }
    *tail_out = tail;
    return 0;
}

/* (e) Fills the record (the poster is its only writer while head has
 * passed it), publishes the word, then advances tail. */
static inline void timpani_evt_shm_publish(struct timpani_evt_slot* sl,
                                           uint32_t seq, uint64_t gen,
                                           uint64_t t_arr, const void* payload,
                                           uint32_t len)
{
    struct timpani_evt_rec* r = timpani_evt_rec_of(sl, seq);
    const uint64_t d_ns =
        (uint64_t)timpani_evt_ld32(&sl->deadline_us) * TIMPANI_EVT_NS_PER_US;

    timpani_evt_st64(&r->gen, gen);
    timpani_evt_st64(&r->t_arr_ns, t_arr);
    timpani_evt_st64(&r->t_dl_ns, t_arr + d_ns);
    timpani_evt_st32(&r->len, len);
    if (len > 0) memcpy(r->payload, payload, len);
    timpani_evt_st64(&r->word,
                     timpani_evt_w_make(seq, TIMPANI_EVT_ST_QUEUED, 0));
    timpani_evt_st32(&sl->tail, seq + 1U);
}

/*
 * (f) failed: the slot was deactivated or re-bound after publication.
 * Revokes a still QUEUED record (never an Event). A record someone else
 * already took or closed stays an accepted Event; a record the monitor
 * marked MISSED is closed as CANCELLED so the counted miss keeps its Job.
 */
static inline int timpani_evt_shm_rollback(struct timpani_evt_slot* sl,
                                           uint32_t seq, uint64_t gen,
                                           struct timpani_evt_id* id_out)
{
    struct timpani_evt_rec* r = timpani_evt_rec_of(sl, seq);

    for (;;) {
        uint64_t w = timpani_evt_ld64(&r->word);
        const int missed = timpani_evt_w_missed(w);
        const uint32_t to =
            missed ? TIMPANI_EVT_ST_CANCELLED : TIMPANI_EVT_ST_REVOKED;

        if (timpani_evt_w_seq(w) != seq ||
            timpani_evt_w_state(w) != TIMPANI_EVT_ST_QUEUED) {
            timpani_evt_inc64(&sl->cnt.accepted);
            return timpani_evt_shm_accepted(id_out, gen, seq);
        }
        if (!timpani_evt_cas64(&r->word, &w,
                               timpani_evt_w_make(seq, to, missed)))
            continue; /* the word changed under us: read it again */
        if (!missed) {
            timpani_evt_inc64(&sl->cnt.revoked);
            return TIMPANI_EVT_E_INACTIVE;
        }
        timpani_evt_inc64(&sl->cnt.accepted);
        timpani_evt_inc64(&sl->cnt.cancelled);
        return timpani_evt_shm_accepted(id_out, gen, seq);
    }
}

/*
 * (f) Re-check after publication: store (publication) then load (active,
 * gen), so a deactivation that stores active = 0 then scans the words, or a
 * re-binding that changes gen, cannot miss this record. Returns 0 (accepted,
 * wake word raised) or TIMPANI_EVT_E_INACTIVE (revoked).
 */
static inline int timpani_evt_shm_post_finish(struct timpani_evt_slot* sl,
                                              uint32_t seq, uint64_t gen,
                                              struct timpani_evt_id* id_out)
{
    if (timpani_evt_ld32(&sl->active) == 0 || timpani_evt_ld64(&sl->gen) != gen)
        return timpani_evt_shm_rollback(sl, seq, gen, id_out);
    timpani_evt_inc64(&sl->cnt.accepted);
    timpani_evt_inc32(&sl->counter); /* after publication */
    return timpani_evt_shm_accepted(id_out, gen, seq);
}

/*
 * Posts one Event (single poster per source). @now_ns is CLOCK_MONOTONIC
 * read by the caller; @t_arr_ns == 0 means @now_ns. Returns 0 (accepted:
 * one QUEUED record with t_dl = t_arr + D, wake word raised; the caller
 * wakes the worker) or a negative TIMPANI_EVT_E_* (nothing created).
 */
static inline int timpani_evt_shm_post(struct timpani_evt_slot* sl,
                                       uint64_t now_ns, uint64_t t_arr_ns,
                                       const void* payload, uint32_t len,
                                       struct timpani_evt_id* id_out)
{
    uint64_t gen, last;
    uint32_t seq = 0;
    int rc;

    if (!timpani_evt_payload_ok(payload, len))
        return TIMPANI_EVT_E_INVAL;         /* nothing counted */
    if (timpani_evt_ld32(&sl->active) == 0) /* (a) not counted */
        return TIMPANI_EVT_E_INACTIVE;
    gen = timpani_evt_ld64(&sl->gen); /* (b) */
    last = timpani_evt_ld64(&sl->last_arr_ns);
    if (t_arr_ns == 0) t_arr_ns = now_ns;
    if (t_arr_ns > now_ns || (last != 0 && t_arr_ns < last))
        return TIMPANI_EVT_E_INVAL;
    timpani_evt_shm_count_arrival(sl, t_arr_ns, last); /* (c) */
    rc = timpani_evt_shm_reserve(sl, &seq);            /* (d) */
    if (rc != 0) return rc;
    timpani_evt_shm_publish(sl, seq, gen, t_arr_ns, payload, len); /* (e) */
    return timpani_evt_shm_post_finish(sl, seq, gen, id_out);      /* (f) */
}

/* ---- take (LLD §6.2 wait) ---- */

/* QUEUED record of an earlier binding: closed, never processed (§6.4). */
static inline void timpani_evt_shm_close_stale(struct timpani_evt_slot* sl,
                                               struct timpani_evt_rec* r,
                                               uint32_t seq, uint64_t now_ns)
{
    const uint64_t w = timpani_evt_ld64(&r->word);

    if (timpani_evt_w_seq(w) != seq ||
        timpani_evt_w_state(w) != TIMPANI_EVT_ST_QUEUED)
        return;
    /* A lost CAS means the record changed; the caller scans again. */
    (void)timpani_evt_shm_close_word(sl, r, w, TIMPANI_EVT_ST_CANCELLED,
                                     now_ns);
}

/* The record is RUNNING: R-a keeps it unchanged until the end transition. */
static inline void timpani_evt_shm_copy_out(struct timpani_evt_slot* sl,
                                            const struct timpani_evt_rec* r,
                                            uint32_t seq, uint64_t gen,
                                            struct timpani_evt_job* job,
                                            struct timpani_evt_event* ev)
{
    uint32_t len = timpani_evt_ld32(&r->len);

    if (len > TIMPANI_EVT_PAYLOAD_MAX) len = TIMPANI_EVT_PAYLOAD_MAX;
    job->gen = gen;
    job->seq = seq;
    job->t_arr_ns = timpani_evt_ld64(&r->t_arr_ns);
    job->t_dl_ns = timpani_evt_ld64(&r->t_dl_ns);
    timpani_evt_inc64(&sl->cnt.started);
    ev->gen = gen;
    ev->seq = seq;
    ev->len = len;
    ev->t_arr_ns = job->t_arr_ns;
    ev->t_deadline_ns = job->t_dl_ns;
    if (len > 0) memcpy(ev->payload, r->payload, len);
}

/*
 * Worker: takes the oldest QUEUED record as its Job (QUEUED -> RUNNING by
 * CAS, MISSED kept). EMPTY stores in *@wait_word the wake word read BEFORE
 * the scan; the caller waits while slot->counter still equals it, so a post
 * that the scan missed cannot be lost.
 */
static inline enum timpani_evt_take timpani_evt_shm_take(
    struct timpani_evt_slot* sl, uint64_t now_ns, uint32_t* wait_word,
    struct timpani_evt_job* job, struct timpani_evt_event* ev)
{
    for (;;) {
        const uint32_t c = timpani_evt_ld32(&sl->counter);
        uint32_t s, st;
        struct timpani_evt_rec* r;
        uint64_t w, rec_gen;

        if (timpani_evt_ld32(&sl->active) == 0)
            return TIMPANI_EVT_TAKE_INACTIVE;
        s = timpani_evt_ld32(&sl->head);
        r = timpani_evt_rec_of(sl, s);
        w = timpani_evt_ld64(&r->word);
        st = timpani_evt_w_state(w);
        if (timpani_evt_w_seq(w) != s || st == TIMPANI_EVT_ST_FREE ||
            st == TIMPANI_EVT_ST_RUNNING) {
            *wait_word = c;
            return TIMPANI_EVT_TAKE_EMPTY;
        }
        if (timpani_evt_st_terminal(st)) {
            timpani_evt_shm_advance_head(sl, s);
            continue;
        }
        rec_gen = timpani_evt_ld64(&r->gen);
        if (rec_gen != timpani_evt_ld64(&sl->gen)) {
            timpani_evt_shm_close_stale(sl, r, s, now_ns);
            continue;
        }
        if (!timpani_evt_cas64(&r->word, &w,
                               timpani_evt_w_make(s, TIMPANI_EVT_ST_RUNNING,
                                                  timpani_evt_w_missed(w))))
            continue; /* lost to a close or a mark: scan again */
        timpani_evt_shm_copy_out(sl, r, s, rec_gen, job, ev);
        /* A re-binding may abandon the Job during the copy and let a new
         * poster reuse the record; then the copy may be torn: drop it. */
        w = timpani_evt_ld64(&r->word);
        if (timpani_evt_w_seq(w) != s ||
            timpani_evt_w_state(w) != TIMPANI_EVT_ST_RUNNING)
            continue;
        return TIMPANI_EVT_TAKE_OK;
    }
}

/* ---- end (LLD §6.2 done: read word, then clock, then CAS; retry) ---- */

static inline void timpani_evt_shm_note_response(struct timpani_evt_slot* sl,
                                                 uint64_t t_arr, uint64_t t_end)
{
    const uint64_t resp = t_end > t_arr ? t_end - t_arr : 0;

    /* Single writer (the worker), so load and store are enough. */
    if (resp > timpani_evt_ld64(&sl->resp_max_ns))
        timpani_evt_st64(&sl->resp_max_ns, resp);
}

/*
 * Worker: ends the open Job @job with @outcome. A bad outcome ends it as
 * DISCARDED and returns TIMPANI_EVT_E_INVAL. Returns TIMPANI_EVT_E_INACTIVE
 * when TIMPANI already closed the Job (the record is no longer RUNNING with
 * this seq). MISSED is set in the same CAS when t_end > t_dl.
 */
static inline int timpani_evt_shm_end(struct timpani_evt_slot* sl,
                                      const struct timpani_evt_job* job,
                                      int outcome,
                                      timpani_evt_clock_fn clock_fn,
                                      void* clock_ctx)
{
    const int bad =
        outcome != TIMPANI_EVT_COMPLETED && outcome != TIMPANI_EVT_DISCARDED;
    const uint32_t st_end = outcome == TIMPANI_EVT_COMPLETED
                                ? TIMPANI_EVT_ST_COMPLETED
                                : TIMPANI_EVT_ST_DISCARDED;
    struct timpani_evt_rec* r = timpani_evt_rec_of(sl, job->seq);
    uint64_t t_end;
    int added;

    for (;;) {
        uint64_t w = timpani_evt_ld64(&r->word); /* (i) */
        int late;

        if (timpani_evt_w_seq(w) != job->seq ||
            timpani_evt_w_state(w) != TIMPANI_EVT_ST_RUNNING)
            return TIMPANI_EVT_E_INACTIVE; /* closed, maybe reused (A6) */
        t_end = clock_fn(clock_ctx);       /* (ii) clock after the word */
        late = t_end > job->t_dl_ns;       /* strict: t > t_dl */
        added = late && !timpani_evt_w_missed(w);
        if (timpani_evt_cas64(&r->word, &w,
                              timpani_evt_w_make(job->seq, st_end,
                                                 timpani_evt_w_missed(w) ||
                                                     late))) /* (iii), (iv) */
            break;
        /* A mark or a close changed the word: read it and the clock again. */
    }
    if (added) timpani_evt_inc64(&sl->cnt.missed);
    timpani_evt_inc64(st_end == TIMPANI_EVT_ST_COMPLETED ? &sl->cnt.completed
                                                         : &sl->cnt.discarded);
    if (t_end != TIMPANI_EVT_CLOCK_FAILED)
        timpani_evt_shm_note_response(sl, job->t_arr_ns, t_end);
    timpani_evt_shm_advance_head(sl, job->seq);
    return bad ? TIMPANI_EVT_E_INVAL : 0;
}
