// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

/*
 * evttask: minimal Event (L2, CBS) test app for target verification
 * (feature 008 P1). A poster thread posts Events to the source --name on a
 * period; a worker thread named --name (the daemon finds the L2 worker by
 * this thread name) takes each Event, burns CPU time and ends the Job.
 * There is no Job log in P1, so the app itself checks that every accepted
 * Event reaches the worker exactly once and in order, and prints one
 * key=value summary line at the end.
 */

#define _GNU_SOURCE /* pthread_setname_np(), getopt_long() under -std=c11 */

#include <errno.h>
#include <getopt.h>
#include <inttypes.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>

#include "timpani_evt.h"

#define APP_NAME "evttask"
#define POSTER_THREAD_NAME "evt_poster"
#define DEFAULT_TASK_NAME "cbs_task"
#define TASK_NAME_MAX 15U
#define NS_PER_US 1000ULL
#define NS_PER_MS 1000000ULL
#define NS_PER_SEC 1000000000ULL
#define MAX_TIME_US 10000000ULL /* 10 s: bound of every *-us option */
#define MAX_COUNT 1000000000ULL /* bound of --count and --slow-every */
#define MAX_BURST 1000ULL
#define MAX_DURATION_S 86400ULL /* one day */
#define MAX_DRAIN_MS 600000ULL  /* ten minutes */
#define EXPECT_CAP 4096U        /* tracked accepted, not yet taken Events */
/* The poster records an id right after post returns. */
#define ID_WAIT_LIMIT_NS NS_PER_SEC
#define DRAIN_POLL_NS NS_PER_MS
#define DEFAULT_PERIOD_US 10000ULL
#define DEFAULT_WORK_US 1000ULL
#define DEFAULT_BURST 1ULL
#define DEFAULT_DRAIN_MS 2000ULL
#define EXIT_CHECK_FAILED 1
#define EXIT_USAGE 2
#define EXIT_NONE_ACCEPTED 3

struct opts {
    const char* name;
    uint64_t period_us, work_us, slow_every, slow_work_us, burst, burst_gap_us;
    uint64_t count, duration_s, drain_ms;
};

/* Inline payload: the poster's running number and its complement. */
struct payload {
    uint64_t num;
    uint64_t check;
};

/* Identity of one accepted Event as post returned it. */
struct expect {
    uint64_t num, gen;
    uint32_t seq;
};

static struct opts g_opt = {
    .name = DEFAULT_TASK_NAME,
    .period_us = DEFAULT_PERIOD_US,
    .work_us = DEFAULT_WORK_US,
    .burst = DEFAULT_BURST,
    .drain_ms = DEFAULT_DRAIN_MS,
};

/* What is left open when the run ends. */
struct tally {
    uint64_t pending;    /* accepted, never taken */
    uint64_t unexpected; /* taken, matching no outstanding Event of this run */
    uint64_t unfinished; /* taken, never ended */
};

struct num_opt {
    const char* name;
    uint64_t* dst;
    uint64_t min, max;
};

static const struct num_opt k_num_opts[] = {
    {"period-us", &g_opt.period_us, 1, MAX_TIME_US},
    {"work-us", &g_opt.work_us, 0, MAX_TIME_US},
    {"slow-every", &g_opt.slow_every, 0, MAX_COUNT},
    {"slow-work-us", &g_opt.slow_work_us, 0, MAX_TIME_US},
    {"burst", &g_opt.burst, 1, MAX_BURST},
    {"burst-gap-us", &g_opt.burst_gap_us, 0, MAX_TIME_US},
    {"count", &g_opt.count, 1, MAX_COUNT},
    {"duration-s", &g_opt.duration_s, 1, MAX_DURATION_S},
    {"drain-ms", &g_opt.drain_ms, 0, MAX_DRAIN_MS},
};
#define NUM_OPTS (sizeof k_num_opts / sizeof k_num_opts[0])
#define OPT_NAME ((int)NUM_OPTS)
#define OPT_HELP ((int)NUM_OPTS + 1)

static atomic_int g_signalled; /* lock-free, so safe in a handler */
static atomic_int g_failed;    /* a thread hit an error that ends the run */
static struct expect g_expect[EXPECT_CAP]; /* written before g_accepted */
static atomic_ullong g_posted, g_accepted, g_rej_inactive, g_rej_full,
    g_rej_inval;
static atomic_ullong g_received, g_done, g_done_inactive, g_late,
    g_order_errors, g_unexpected, g_poster_skipped;

/* ---- clocks and the calls that differ between Linux and macOS ---- */

static uint64_t clock_ns(clockid_t id)
{
    struct timespec ts;

    if (clock_gettime(id, &ts) != 0) return 0;
    return (uint64_t)ts.tv_sec * NS_PER_SEC + (uint64_t)ts.tv_nsec;
}

static uint64_t mono_ns(void) { return clock_ns(CLOCK_MONOTONIC); }

static int set_thread_name(const char* name)
{
#ifdef __linux__
    return pthread_setname_np(pthread_self(), name);
#else
    /* Host-test fallback: macOS names only the calling thread. */
    return pthread_setname_np(name);
#endif
}

/* Sleeps until CLOCK_MONOTONIC @abs_ns; an early return on a signal is
 * fine because every caller re-checks the stop flags. */
static void sleep_until(uint64_t abs_ns)
{
#ifdef __linux__
    const struct timespec ts = {(time_t)(abs_ns / NS_PER_SEC),
                                (long)(abs_ns % NS_PER_SEC)};

    (void)clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &ts, NULL);
#else
    /* Host-test fallback: macOS has no clock_nanosleep(). */
    const uint64_t now = mono_ns();
    struct timespec ts;

    if (now == 0 || now >= abs_ns) return;
    ts.tv_sec = (time_t)((abs_ns - now) / NS_PER_SEC);
    ts.tv_nsec = (long)((abs_ns - now) % NS_PER_SEC);
    (void)nanosleep(&ts, NULL);
#endif
}

/* ---- helpers ---- */

static int should_stop(void)
{
    return atomic_load(&g_signalled) || atomic_load(&g_failed);
}

static void fail(const char* what, int rc)
{
    fprintf(stderr, "%s: %s (rc=%d)\n", APP_NAME, what, rc);
    atomic_store(&g_failed, 1);
}

/* Busy work: real CPU time of this thread, not wall time. */
static int burn_cpu_us(uint64_t us)
{
    const uint64_t start = clock_ns(CLOCK_THREAD_CPUTIME_ID);

    if (start == 0) return -1;
    while (clock_ns(CLOCK_THREAD_CPUTIME_ID) - start < us * NS_PER_US) {
    }
    return 0;
}

/* ---- poster ---- */

static void count_reject(int rc)
{
    if (rc == TIMPANI_EVT_E_INACTIVE)
        atomic_fetch_add(&g_rej_inactive, 1);
    else if (rc == TIMPANI_EVT_E_FULL)
        atomic_fetch_add(&g_rej_full, 1);
    else if (rc == TIMPANI_EVT_E_INVAL)
        atomic_fetch_add(&g_rej_inval, 1);
    else
        fail("post returned an unknown code", rc);
}

/* One post with arrival time @t_arr (0, a failed clock read, means "now");
 * a rejected post is counted and not retried. */
static void post_one(timpani_evt_t h, uint64_t num, uint64_t t_arr)
{
    const struct payload pl = {num, ~num};
    struct timpani_evt_id id = {0, 0};
    const int rc = timpani_evt_post(h, t_arr, &pl, sizeof pl, &id);
    const uint64_t k = atomic_load(&g_accepted);

    atomic_fetch_add(&g_posted, 1);
    if (rc != 0) {
        count_reject(rc);
        return;
    }
    /* Entry first, then the count the worker waits on. */
    g_expect[k % EXPECT_CAP] = (struct expect){num, id.gen, id.seq};
    atomic_store(&g_accepted, k + 1);
}

static int post_limit_reached(void)
{
    return g_opt.count != 0 && atomic_load(&g_posted) >= g_opt.count;
}

/* Start of the next period after one that was due at @due and started at
 * @t_start. Never less than one period after @t_start, so the app's own
 * pacing never makes an MIT violation; periods missed by a stalled poster
 * are skipped and counted, not posted back to back. */
static uint64_t next_due(uint64_t due, uint64_t t_start)
{
    const uint64_t period_ns = g_opt.period_us * NS_PER_US;

    if (t_start <= due) return due + period_ns;
    atomic_fetch_add(&g_poster_skipped, (t_start - due) / period_ns);
    return t_start + period_ns;
}

/* One period: the first post uses @t_start, the rest of a burst read their
 * own arrival time. */
static void post_burst(timpani_evt_t h, uint64_t* num, uint64_t t_start)
{
    uint64_t b;

    for (b = 0; b < g_opt.burst && !should_stop() && !post_limit_reached();
         ++b) {
        if (b > 0) sleep_until(mono_ns() + g_opt.burst_gap_us * NS_PER_US);
        post_one(h, (*num)++, b == 0 ? t_start : mono_ns());
    }
}

static void* poster_main(void* arg)
{
    const timpani_evt_t h = timpani_evt_open(g_opt.name);
    uint64_t due = mono_ns(), num = 0, t_start;
    const uint64_t end =
        g_opt.duration_s ? due + g_opt.duration_s * NS_PER_SEC : 0;

    (void)arg;
    if (set_thread_name(POSTER_THREAD_NAME) != 0)
        fprintf(stderr, "%s: cannot name the poster thread\n", APP_NAME);
    if (h < 0) fail("timpani_evt_open failed", h);
    while (h >= 0 && !should_stop() && !post_limit_reached()) {
        t_start = mono_ns(); /* t_arr of this period's first Event */
        post_burst(h, &num, t_start);
        due = next_due(due, t_start);
        if (post_limit_reached() || (end != 0 && due >= end)) break;
        sleep_until(due);
    }
    return NULL;
}

/* ---- worker ---- */

static int matches(const struct expect* e, const struct timpani_evt_event* ev)
{
    struct payload pl;

    if (ev->len != sizeof pl) return 0;
    memcpy(&pl, ev->payload, sizeof pl);
    return pl.check == ~pl.num && pl.num == e->num && ev->gen == e->gen &&
           ev->seq == e->seq;
}

/* Waits until the poster has recorded Event @k (post returns after the
 * Event is visible, so the worker can be first). 0: recorded. */
static int wait_recorded(uint64_t k)
{
    const uint64_t limit = mono_ns() + ID_WAIT_LIMIT_NS;

    while (atomic_load(&g_accepted) <= k) {
        if (mono_ns() > limit) return -1;
        (void)sched_yield();
    }
    return 0;
}

/* Checks @ev against the next expected Event. A gap resyncs to the matching
 * later Event; a duplicate or an Event this run did not post keeps the
 * expectation and is counted as unexpected. Each mismatch is one order
 * error. */
static void check_order(const struct timpani_evt_event* ev, uint64_t* next)
{
    uint64_t j;

    if (wait_recorded(*next) == 0 &&
        matches(&g_expect[*next % EXPECT_CAP], ev)) {
        ++*next;
        return;
    }
    atomic_fetch_add(&g_order_errors, 1);
    fprintf(stderr,
            "%s: order error: got gen=%" PRIu64 " seq=%" PRIu32
            ", expected Event %" PRIu64 "\n",
            APP_NAME, ev->gen, ev->seq, *next);
    for (j = *next + 1; j < atomic_load(&g_accepted); ++j) {
        if (matches(&g_expect[j % EXPECT_CAP], ev)) {
            *next = j + 1;
            return;
        }
    }
    atomic_fetch_add(&g_unexpected, 1);
}

static int run_job(const struct timpani_evt_event* ev, uint64_t* next)
{
    uint64_t n;
    int slow, rc;

    check_order(ev, next); /* before received: drain() relies on it */
    n = atomic_fetch_add(&g_received, 1) + 1;
    slow = g_opt.slow_every != 0 && n % g_opt.slow_every == 0;
    if (burn_cpu_us(slow ? g_opt.slow_work_us : g_opt.work_us) != 0) {
        fail("cannot read CLOCK_THREAD_CPUTIME_ID", errno);
        return -1;
    }
    if (mono_ns() > ev->t_deadline_ns) atomic_fetch_add(&g_late, 1);
    rc = timpani_evt_done(TIMPANI_EVT_COMPLETED);
    if (rc == 0)
        atomic_fetch_add(&g_done, 1);
    else if (rc == TIMPANI_EVT_E_INACTIVE) /* closed by TIMPANI */
        atomic_fetch_add(&g_done_inactive, 1);
    else {
        fail("timpani_evt_done failed", rc);
        return -1;
    }
    return 0;
}

static void* worker_main(void* arg)
{
    struct timpani_evt_event ev;
    uint64_t next = 0;
    int rc;

    (void)arg;
    /* The name must be set before init: it selects the slot. */
    rc = set_thread_name(g_opt.name);
    if (rc != 0) {
        fail("cannot set the worker thread name", rc);
        return NULL;
    }
    timpani_evt_init();
    for (;;) {
        rc = timpani_evt_wait(&ev);
        if (rc == TIMPANI_EVT_E_INACTIVE) {
            timpani_evt_init(); /* daemon down, not bound yet or replaced */
            continue;
        }
        if (rc != 0) {
            fail("timpani_evt_wait failed", rc);
            return NULL;
        }
        if (run_job(&ev, &next) != 0) return NULL;
    }
}

/* ---- options ---- */

static void usage(void)
{
    fprintf(stderr,
            "usage: %s [--name ID] [--period-us N] [--work-us N]\n"
            "       [--slow-every N --slow-work-us N] [--burst N] "
            "[--burst-gap-us N]\n"
            "       [--count N] [--duration-s N] [--drain-ms N]\n"
            "  --name: task id = worker thread name, 1..%u chars "
            "(default %s)\n"
            "  without --count and --duration-s it runs until SIGINT/SIGTERM\n"
            "  exit: 0 pass, 1 check failed, 2 usage, 3 no Event accepted\n",
            APP_NAME, TASK_NAME_MAX, DEFAULT_TASK_NAME);
}

static int parse_u64(const struct num_opt* o, const char* s)
{
    char* end = NULL;
    unsigned long long v;

    errno = 0;
    if (s[0] < '0' || s[0] > '9') return -1; /* no sign, no blanks */
    v = strtoull(s, &end, 10);
    if (errno != 0 || *end != '\0' || v < o->min || v > o->max) {
        fprintf(stderr, "%s: --%s must be %" PRIu64 "..%" PRIu64 "\n", APP_NAME,
                o->name, o->min, o->max);
        return -1;
    }
    *o->dst = v;
    return 0;
}

static int check_opts(void)
{
    const size_t len = strlen(g_opt.name);

    if (len == 0 || len > TASK_NAME_MAX ||
        strcmp(g_opt.name, POSTER_THREAD_NAME) == 0 ||
        strcmp(g_opt.name, APP_NAME) == 0) {
        fprintf(stderr, "%s: --name must be 1..%u chars and not %s or %s\n",
                APP_NAME, TASK_NAME_MAX, APP_NAME, POSTER_THREAD_NAME);
        return -1;
    }
    if ((g_opt.slow_every != 0) != (g_opt.slow_work_us != 0)) {
        fprintf(stderr, "%s: --slow-every and --slow-work-us go together\n",
                APP_NAME);
        return -1;
    }
    if ((g_opt.burst - 1) * g_opt.burst_gap_us >= g_opt.period_us) {
        fprintf(stderr, "%s: a burst must fit in one period\n", APP_NAME);
        return -1;
    }
    return 0;
}

/* 0: options valid, 1: --help, -1: bad option. */
static int parse_opts(int argc, char** argv)
{
    struct option lo[NUM_OPTS + 3];
    size_t i;
    int c;

    for (i = 0; i < NUM_OPTS; ++i)
        lo[i] = (struct option){k_num_opts[i].name, required_argument, NULL,
                                (int)i};
    lo[NUM_OPTS] = (struct option){"name", required_argument, NULL, OPT_NAME};
    lo[NUM_OPTS + 1] = (struct option){"help", no_argument, NULL, OPT_HELP};
    lo[NUM_OPTS + 2] = (struct option){NULL, 0, NULL, 0};
    while ((c = getopt_long(argc, argv, "", lo, NULL)) != -1) {
        if (c == OPT_NAME)
            g_opt.name = optarg;
        else if (c == OPT_HELP)
            return 1;
        else if (c >= 0 && c < (int)NUM_OPTS) {
            if (parse_u64(&k_num_opts[c], optarg) != 0) return -1;
        } else
            return -1; /* unknown option or missing value */
    }
    if (optind != argc) return -1;
    return check_opts();
}

/* ---- main ---- */

static void on_signal(int sig)
{
    (void)sig;
    atomic_store(&g_signalled, 1);
}

static int install_signals(void)
{
    struct sigaction sa;

    memset(&sa, 0, sizeof sa);
    sa.sa_handler = on_signal;
    (void)sigemptyset(&sa.sa_mask);
    if (sigaction(SIGINT, &sa, NULL) != 0) return -1;
    return sigaction(SIGTERM, &sa, NULL);
}

static uint64_t ended(void)
{
    return atomic_load(&g_done) + atomic_load(&g_done_inactive);
}

/* Received Events of this run. received is read first: unexpected grows
 * before received, so a race can only undercount and keep drain waiting. */
static uint64_t own_received(void)
{
    const uint64_t rcv = atomic_load(&g_received);
    const uint64_t unx = atomic_load(&g_unexpected);

    return rcv > unx ? rcv - unx : 0;
}

/* Waits, with a time limit, until the worker took and ended every accepted
 * Event, then counts what is left open. */
static struct tally drain(void)
{
    const uint64_t limit = mono_ns() + g_opt.drain_ms * NS_PER_MS;
    uint64_t acc, own, rcv, end;

    while (!atomic_load(&g_failed) && mono_ns() < limit &&
           (own_received() < atomic_load(&g_accepted) ||
            ended() < atomic_load(&g_received)))
        sleep_until(mono_ns() + DRAIN_POLL_NS);
    acc = atomic_load(&g_accepted);
    own = own_received();
    rcv = atomic_load(&g_received);
    end = ended();
    return (struct tally){acc > own ? acc - own : 0, atomic_load(&g_unexpected),
                          rcv > end ? rcv - end : 0};
}

/* NONE: nothing posted or nothing accepted, so nothing was checked. */
static int verdict_none(void)
{
    if (atomic_load(&g_posted) == 0) {
        fprintf(stderr, "%s: no Event was posted\n", APP_NAME);
        return EXIT_NONE_ACCEPTED;
    }
    if (atomic_load(&g_accepted) != 0) return 0;
    fprintf(stderr,
            "%s: no Event was accepted (inactive=%llu full=%llu "
            "inval=%llu): is timpani-n running and task '%s' "
            "registered and bound?\n",
            APP_NAME, atomic_load(&g_rej_inactive), atomic_load(&g_rej_full),
            atomic_load(&g_rej_inval), g_opt.name);
    return EXIT_NONE_ACCEPTED;
}

static int verdict(const struct tally* t)
{
    const int none = verdict_none();

    if (atomic_load(&g_failed)) return EXIT_CHECK_FAILED;
    if (none != 0) return none;
    if (t->pending != 0)
        fprintf(stderr,
                "%s: %" PRIu64 " accepted Events not taken within %" PRIu64
                " ms\n",
                APP_NAME, t->pending, g_opt.drain_ms);
    if (t->unfinished != 0)
        fprintf(stderr,
                "%s: %" PRIu64 " Jobs not ended within %" PRIu64 " ms\n",
                APP_NAME, t->unfinished, g_opt.drain_ms);
    if (t->unexpected != 0)
        fprintf(stderr,
                "%s: %" PRIu64
                " Events taken that match no Event this run "
                "posted (stale or duplicate)\n",
                APP_NAME, t->unexpected);
    return atomic_load(&g_order_errors) == 0 && t->pending == 0 &&
                   t->unfinished == 0 && t->unexpected == 0
               ? 0
               : EXIT_CHECK_FAILED;
}

static void print_summary(const struct tally* t, int code)
{
    printf(
        "EVTTASK name=%s posted=%llu accepted=%llu rejected_inactive=%llu "
        "rejected_full=%llu rejected_inval=%llu received=%llu done=%llu "
        "done_inactive=%llu late=%llu order_errors=%llu pending=%" PRIu64
        " unfinished=%" PRIu64 " unexpected=%" PRIu64
        " poster_skipped=%llu result=%s\n",
        g_opt.name, atomic_load(&g_posted), atomic_load(&g_accepted),
        atomic_load(&g_rej_inactive), atomic_load(&g_rej_full),
        atomic_load(&g_rej_inval), atomic_load(&g_received),
        atomic_load(&g_done), atomic_load(&g_done_inactive),
        atomic_load(&g_late), atomic_load(&g_order_errors), t->pending,
        t->unfinished, t->unexpected, atomic_load(&g_poster_skipped),
        code == 0                    ? "PASS"
        : code == EXIT_NONE_ACCEPTED ? "NONE"
                                     : "FAIL");
    (void)fflush(stdout);
}

int main(int argc, char** argv)
{
    pthread_t worker, poster;
    struct tally t;
    int rc, code;

    rc = parse_opts(argc, argv);
    if (rc != 0) {
        usage();
        return rc > 0 ? 0 : EXIT_USAGE;
    }
    if (install_signals() != 0) {
        perror(APP_NAME ": sigaction");
        return EXIT_CHECK_FAILED;
    }
    /* Before the threads start: their stacks are locked as they are
     * mapped. A page fault in a Job is a delay that no deadline accounts
     * for, so the program does not run without the lock (CAP_IPC_LOCK or
     * an unlimited memlock limit is needed; without them it ends here or
     * at its first thread). */
    if (mlockall(MCL_CURRENT | MCL_FUTURE) != 0) {
        fprintf(stderr, "%s: mlockall(MCL_CURRENT | MCL_FUTURE) failed: %s\n",
                APP_NAME, strerror(errno));
        return EXIT_CHECK_FAILED;
    }
    fprintf(stderr, "%s: memory locked: mlockall(MCL_CURRENT | MCL_FUTURE)\n",
            APP_NAME);
    rc = pthread_create(&worker, NULL, worker_main, NULL);
    if (rc == 0) rc = pthread_create(&poster, NULL, poster_main, NULL);
    if (rc != 0) {
        fprintf(stderr, "%s: pthread_create: %s\n", APP_NAME, strerror(rc));
        return EXIT_CHECK_FAILED;
    }
    rc = pthread_join(poster, NULL);
    if (rc != 0) fail("pthread_join of the poster failed", rc);
    t = drain();
    code = verdict(&t);
    print_summary(&t, code);
    /* The worker may sit in wait with nothing queued; exit ends it. */
    return code;
}
