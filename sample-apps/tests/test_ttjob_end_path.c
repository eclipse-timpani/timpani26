// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

/*
 * Bind and end write of libttsched (LLD-013 3.3, 3.4, 5). The test plays the
 * daemon: it creates the shared objects under test names and publishes tables
 * and releases. It runs one case at a time, each in a new thread, because the
 * library keeps its state per thread. A release is published from the wait
 * snapshot hook, which runs after the first bind and before the wait.
 */

#define _GNU_SOURCE

#include <errno.h>
#include <fcntl.h>
#include <linux/futex.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/prctl.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#include "libttsched.h"
#include "timpani_data_shm.h"
#include "timpani_data_shm_proto.h"
#include "timpani_ttjob_shm_proto.h"
#include "ttsched_shm.h"

#if !defined(TIMPANI_TEST_HOOKS) || !defined(TIMPANI_TTJOB_SHM_NAME)
#error "build with the test hooks and test object names"
#endif

#define CHECK(condition)                                                       \
    do {                                                                       \
        if (!(condition)) {                                                    \
            fprintf(stderr, "CHECK failed at %s:%d: %s\n", __FILE__, __LINE__, \
                    #condition);                                               \
            exit(1);                                                           \
        }                                                                      \
    } while (0)

#define NS_PER_SEC 1000000000ULL
#define SHORT_WAIT_NS 20000000ULL /* a wait that is meant to fail */
#define PUBLISH_DELAY_US 20000    /* lets the client reach its wait */
#define T_DL_NS 123456789ULL      /* any deadline: the library ignores it */
#define WORKLOAD_HASH 0x7711ULL
#define INSTANCE 77ULL
#define NEW_INSTANCE 78ULL
#define FIRST_COUNTER 40U /* not 0, so that a lost counter is seen */

enum {
    IDX_SOURCE = 0,   /* 009 L1 Source, TT */
    IDX_FUSION = 1,   /* 009 member, CBS */
    IDX_SINK = 2,     /* 009 member, TT */
    IDX_ORDINARY = 3, /* no 009 member */
    IDX_MOVED = 5,
    N_TASKS = 6,
    N_PIPELINE = 3,
};

void ttsched_test_set_wait_snapshot_hook(void (*hook)(void*), void* context);

static struct timpani_ttsched_shm* g_tt;
static struct timpani_data_shm* g_data;
static struct timpani_ttjob_shm* g_jobs;

#ifdef TIMPANI_COMPAT_SHM_SIZES
struct timpani_compat_shm_size timpani_compat_shm_sizes[] = {
    {TIMPANI_TTSCHED_SHM_NAME, 0},
    {TIMPANI_DATA_NAME, 0},
    {TIMPANI_TTJOB_SHM_NAME, 0},
    {NULL, 0},
};
#endif

/* ---- the daemon ---- */

static void register_size(const char* name, size_t size)
{
#ifdef TIMPANI_COMPAT_SHM_SIZES
    struct timpani_compat_shm_size* entry = timpani_compat_shm_sizes;

    while (entry->name && strcmp(entry->name, name) != 0) ++entry;
    CHECK(entry->name != NULL);
    entry->size = (off_t)size;
#else
    (void)name;
    (void)size;
#endif
}

/* @size is the size of the object, @map_size what the test maps of it. */
static void* create_object(const char* name, size_t size, size_t map_size)
{
    void* addr;
    int fd;

    shm_unlink(name);
    fd = shm_open(name, O_CREAT | O_EXCL | O_RDWR, 0660);
    CHECK(fd >= 0);
    CHECK(ftruncate(fd, (off_t)size) == 0);
    register_size(name, size);
    addr = mmap(NULL, map_size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    CHECK(addr != MAP_FAILED);
    close(fd);
    return addr;
}

static void store_names(uint32_t ordinary_idx)
{
    static const char* const names[N_TASKS] = {"source",  "fusion",  "sink",
                                               "other_3", "other_4", "other_5"};
    uint32_t i;

    for (i = 0; i < N_TASKS; ++i) ttsched_shm_store_name(g_tt, i, names[i]);
    ttsched_shm_store_name(g_tt, ordinary_idx, "ordinary");
    ttsched_shm_store_n_tasks(g_tt, N_TASKS);
}

static void create_tt(size_t size)
{
    uint32_t publishing;

    g_tt = create_object(TIMPANI_TTSCHED_SHM_NAME, size, sizeof(*g_tt));
    publishing = ttsched_shm_begin_publish(g_tt);
    store_names(IDX_ORDINARY);
    ttsched_shm_store_counter(g_tt, IDX_ORDINARY, FIRST_COUNTER);
    CHECK(ttsched_shm_end_publish(g_tt, publishing) == 2U);
}

static void create_jobs(void)
{
    g_jobs =
        create_object(TIMPANI_TTJOB_SHM_NAME, sizeof(*g_jobs), sizeof(*g_jobs));
    CHECK(timpani_ttjob_shm_format(g_jobs, INSTANCE) == 0);
}

static void create_data(void)
{
    struct timpani_data_header* h;
    uint32_t i;

    g_data = create_object(TIMPANI_DATA_NAME, sizeof(*g_data), sizeof(*g_data));
    h = &g_data->header;
    h->abi_version = TIMPANI_DATA_ABI_VERSION;
    h->abi_size = sizeof(*g_data);
    h->instance_id = 1;
    h->schedule_generation = g_tt->generation;
    h->publication_generation = 2;
    h->n_pipeline_tasks = N_PIPELINE;
    h->max_pipeline_tasks = TIMPANI_DATA_MAX_TASKS;
    /* Two hashes of 0 mean "no member" (LLD-009 4.1). */
    for (i = 0; i < N_PIPELINE; ++i) {
        g_data->pipeline[i].workload_id_hash = WORKLOAD_HASH;
        g_data->pipeline[i].task_id_hash = i + 1U;
    }
    for (i = 0; i + 1 < N_PIPELINE; ++i) {
        g_data->pipeline[i].num_out_edges = 1;
        g_data->pipeline[i].out_edges[0].dst_slot_idx = (uint16_t)(i + 1);
        g_data->pipeline[i + 1].required_mask = 1;
    }
    g_data->pipeline[IDX_SOURCE].execution_model = TIMPANI_DATA_EXEC_TT;
    g_data->pipeline[IDX_FUSION].execution_model = TIMPANI_DATA_EXEC_CBS;
    g_data->pipeline[IDX_SINK].execution_model = TIMPANI_DATA_EXEC_TT;
    timpani_data_st32(&h->magic, TIMPANI_DATA_MAGIC);
}

static void destroy_object(const char* name, void* addr, size_t size)
{
    if (addr) munmap(addr, size);
    shm_unlink(name);
}

static void destroy_objects(void)
{
    destroy_object(TIMPANI_TTSCHED_SHM_NAME, g_tt, sizeof(*g_tt));
    destroy_object(TIMPANI_DATA_NAME, g_data, sizeof(*g_data));
    destroy_object(TIMPANI_TTJOB_SHM_NAME, g_jobs, sizeof(*g_jobs));
    g_tt = NULL;
    g_data = NULL;
    g_jobs = NULL;
}

/* A table publication of the legacy mode: every counter goes up by one, and
 * no release is made. */
static void publish_table(uint32_t ordinary_idx)
{
    const uint32_t publishing = ttsched_shm_begin_publish(g_tt);
    uint32_t i;

    store_names(ordinary_idx);
    for (i = 0; i < N_TASKS; ++i)
        ttsched_shm_store_counter(g_tt, i,
                                  ttsched_shm_load_counter(g_tt, i) + 1U);
    ttsched_shm_end_publish(g_tt, publishing);
}

/* Only the release record; the counter of the task slot stays. */
static void store_release(uint32_t idx, uint32_t counter)
{
    struct timpani_tt_release* r = &g_tt->releases[idx];

    timpani_data_st32(&r->version, r->version + 1U);
    timpani_data_st32(&r->counter, counter);
    timpani_data_st64(&r->deadline_ns, T_DL_NS);
    timpani_data_st32(&r->version, r->version + 1U);
}

static void publish_source_token(uint32_t token, uint32_t state)
{
    timpani_data_st64(&g_data->pipeline[IDX_SOURCE].ready_state,
                      timpani_data_source_word(token, state));
}

static void dispatch(uint32_t idx, uint32_t counter)
{
    store_release(idx, counter);
    timpani_data_st32(&g_data->pipeline[idx].dispatch_counter, counter);
}

/* ---- the client ---- */

static uint64_t clock_ns(clockid_t id)
{
    struct timespec now;

    CHECK(clock_gettime(id, &now) == 0);
    return (uint64_t)now.tv_sec * NS_PER_SEC + (uint64_t)now.tv_nsec;
}

static void start_client(const char* name)
{
    CHECK(prctl(PR_SET_NAME, name, 0, 0, 0) == 0);
    ttsched_init();
}

static void hook_release_ordinary(void* context)
{
    (void)context;
    ttsched_shm_publish_release(g_tt, IDX_ORDINARY, T_DL_NS);
}

static int wait_with_hook(void (*hook)(void*), void* context)
{
    int result;

    ttsched_test_set_wait_snapshot_hook(hook, context);
    result =
        ttsched_wait_next_period_until(clock_ns(CLOCK_MONOTONIC) + NS_PER_SEC);
    ttsched_test_set_wait_snapshot_hook(NULL, NULL);
    return result;
}

/* One wait of the task "ordinary" that takes the next release. */
static void take_ordinary_job(void)
{
    CHECK(wait_with_hook(hook_release_ordinary, NULL) == 0);
}

/* One wait that ends the open Job and takes no other one. */
static void wait_in_vain(void)
{
    CHECK(ttsched_wait_next_period_until(clock_ns(CLOCK_MONOTONIC) +
                                         SHORT_WAIT_NS) == -1);
    CHECK(errno == EAGAIN);
}

/* ---- checks ---- */

static uint64_t bind_word(uint32_t idx)
{
    return timpani_ttjob_ld64(&g_jobs->slots[idx].bind_word);
}

static const struct timpani_ttjob_rec* record(uint32_t idx, uint32_t counter)
{
    return &g_jobs->slots[idx].done[counter & TIMPANI_TTJOB_RING_MASK];
}

static void check_end(uint32_t idx, uint32_t tt_gen, uint32_t counter)
{
    const struct timpani_ttjob_rec* r = record(idx, counter);

    CHECK(timpani_ttjob_ld64(&r->word) ==
          timpani_ttjob_w_make(counter, TIMPANI_TTJOB_ST_DONE));
    CHECK(timpani_ttjob_ld32(&r->tt_gen) == tt_gen);
    CHECK(timpani_ttjob_ld64(&r->t_end_ns) != 0);
    CHECK(timpani_ttjob_ld64(&r->t_end_ns) != TIMPANI_TTJOB_CLOCK_FAILED);
}

static uint32_t count_ends(void)
{
    uint32_t i, k, n = 0;

    for (i = 0; i < TIMPANI_TTJOB_SLOTS; ++i)
        for (k = 0; k < TIMPANI_TTJOB_RING_DEPTH; ++k)
            n += timpani_ttjob_ld64(&g_jobs->slots[i].done[k].word) != 0;
    return n;
}

/* ---- bind and end of an ordinary TT task ---- */

static void hook_save_bind_and_release(void* context)
{
    *(uint64_t*)context = bind_word(IDX_ORDINARY);
    hook_release_ordinary(NULL);
}

static void test_first_wait_binds_before_the_release(void)
{
    uint64_t bound = 0;

    start_client("ordinary");
    CHECK(bind_word(IDX_ORDINARY) == 0);

    CHECK(wait_with_hook(hook_save_bind_and_release, &bound) == 0);

    CHECK(bound == timpani_ttjob_bind_make(2U, FIRST_COUNTER));
    CHECK(bind_word(IDX_ORDINARY) == bound);
    CHECK(count_ends() == 0);
}

static void test_next_wait_writes_the_end_of_the_taken_job(void)
{
    uint64_t before, after, t_end;

    start_client("ordinary");
    take_ordinary_job();
    CHECK(count_ends() == 0);

    before = clock_ns(CLOCK_TAI);
    take_ordinary_job();
    after = clock_ns(CLOCK_TAI);

    check_end(IDX_ORDINARY, 2U, FIRST_COUNTER + 1U);
    CHECK(count_ends() == 1);
    t_end = record(IDX_ORDINARY, FIRST_COUNTER + 1U)->t_end_ns;
    CHECK(before <= t_end && t_end <= after);
}

/* The client wakes for one counter step, and the release record is already two
 * releases further. */
static void hook_step_behind_the_record(void* context)
{
    (void)context;
    store_release(IDX_ORDINARY, FIRST_COUNTER + 3U);
    ttsched_shm_store_counter(g_tt, IDX_ORDINARY, FIRST_COUNTER + 1U);
}

static void test_job_after_an_overrun_is_the_newest_release(void)
{
    start_client("ordinary");

    CHECK(wait_with_hook(hook_step_behind_the_record, NULL) == 0);
    wait_in_vain();

    check_end(IDX_ORDINARY, 2U, FIRST_COUNTER + 3U);
    CHECK(count_ends() == 1);
}

static void test_new_publication_binds_again(void)
{
    start_client("ordinary");
    take_ordinary_job();
    publish_table(IDX_ORDINARY);

    take_ordinary_job();
    /* The Job of the old publication keeps its own generation. */
    check_end(IDX_ORDINARY, 2U, FIRST_COUNTER + 1U);
    CHECK(bind_word(IDX_ORDINARY) ==
          timpani_ttjob_bind_make(4U, FIRST_COUNTER + 2U));

    wait_in_vain();
    check_end(IDX_ORDINARY, 4U, FIRST_COUNTER + 3U);
    CHECK(count_ends() == 2);
}

static void hook_publish_table(void* context)
{
    publish_table(*(const uint32_t*)context);
}

static void test_publication_during_the_wait_binds_again(void)
{
    uint32_t idx = IDX_ORDINARY;

    start_client("ordinary");
    ttsched_test_set_wait_snapshot_hook(hook_publish_table, &idx);
    wait_in_vain();
    ttsched_test_set_wait_snapshot_hook(NULL, NULL);

    CHECK(bind_word(IDX_ORDINARY) ==
          timpani_ttjob_bind_make(4U, FIRST_COUNTER + 1U));
}

static void hook_release_moved(void* context)
{
    (void)context;
    ttsched_shm_publish_release(g_tt, IDX_MOVED, T_DL_NS);
}

static void test_moved_slot_binds_in_the_new_slot(void)
{
    uint32_t idx = IDX_MOVED;

    /* The slot moves after the first bind, while the client waits. */
    start_client("ordinary");
    ttsched_test_set_wait_snapshot_hook(hook_publish_table, &idx);
    wait_in_vain();
    ttsched_test_set_wait_snapshot_hook(NULL, NULL);
    CHECK(bind_word(IDX_MOVED) == timpani_ttjob_bind_make(4U, 1U));

    CHECK(wait_with_hook(hook_release_moved, NULL) == 0);
    wait_in_vain();
    check_end(IDX_MOVED, 4U, 2U);
    CHECK(count_ends() == 1);
}

/* ---- end write guard ---- */

static void test_foreign_bind_word_stops_the_end_write(void)
{
    start_client("ordinary");
    take_ordinary_job();
    timpani_ttjob_st64(&g_jobs->slots[IDX_ORDINARY].bind_word,
                       timpani_ttjob_bind_make(2U, 7U));

    wait_in_vain();

    CHECK(count_ends() == 0);
    CHECK(bind_word(IDX_ORDINARY) ==
          timpani_ttjob_bind_make(2U, FIRST_COUNTER + 1U));
}

static void test_new_instance_stops_the_end_write_and_binds_again(void)
{
    const uint64_t old_bind = timpani_ttjob_bind_make(2U, FIRST_COUNTER);

    start_client("ordinary");
    take_ordinary_job();
    CHECK(timpani_ttjob_shm_format(g_jobs, NEW_INSTANCE) == 0);
    /* The same word again: only the instance tells the two runs apart. */
    timpani_ttjob_st64(&g_jobs->slots[IDX_ORDINARY].bind_word, old_bind);

    take_ordinary_job();
    CHECK(count_ends() == 0);
    CHECK(bind_word(IDX_ORDINARY) ==
          timpani_ttjob_bind_make(2U, FIRST_COUNTER + 1U));

    wait_in_vain();
    check_end(IDX_ORDINARY, 2U, FIRST_COUNTER + 2U);
}

/* ---- mapping ---- */

static void test_end_is_written_before_the_object_is_unmapped(void)
{
    start_client("ordinary");
    take_ordinary_job();
    timpani_data_st32(&g_tt->magic, 0U); /* the client maps again */

    CHECK(ttsched_wait_next_period() == -1);

    check_end(IDX_ORDINARY, 2U, FIRST_COUNTER + 1U);
}

static void test_init_during_a_job_keeps_the_end(void)
{
    start_client("ordinary");
    take_ordinary_job();

    ttsched_init();
    CHECK(count_ends() == 0);
    wait_in_vain();

    check_end(IDX_ORDINARY, 2U, FIRST_COUNTER + 1U);
}

static void test_without_the_object_the_wait_still_works(void)
{
    destroy_object(TIMPANI_TTJOB_SHM_NAME, g_jobs, sizeof(*g_jobs));
    g_jobs = NULL;
    start_client("ordinary");
    take_ordinary_job();

    /* The open Job was taken without a bind, so its end is not written. */
    create_jobs();
    ttsched_init();
    take_ordinary_job();
    CHECK(count_ends() == 0);
    CHECK(bind_word(IDX_ORDINARY) ==
          timpani_ttjob_bind_make(2U, FIRST_COUNTER + 1U));

    wait_in_vain();
    check_end(IDX_ORDINARY, 2U, FIRST_COUNTER + 2U);
}

static void check_object_is_not_used(void)
{
    ttsched_init();
    take_ordinary_job();
    take_ordinary_job();
    CHECK(bind_word(IDX_ORDINARY) == 0);
    CHECK(count_ends() == 0);
}

static void test_object_with_a_wrong_version_or_size_is_not_used(void)
{
    start_client("ordinary");
    timpani_ttjob_st32(&g_jobs->hdr.version, TIMPANI_TTJOB_SHM_VERSION + 1U);
    check_object_is_not_used();

    /* One byte short, with a header that is right. */
    destroy_object(TIMPANI_TTJOB_SHM_NAME, g_jobs, sizeof(*g_jobs));
    g_jobs = create_object(TIMPANI_TTJOB_SHM_NAME, sizeof(*g_jobs) - 1U,
                           sizeof(*g_jobs));
    CHECK(timpani_ttjob_shm_format(g_jobs, INSTANCE) == 0);
    check_object_is_not_used();

    /* Control: the same client uses an object that is right. */
    destroy_object(TIMPANI_TTJOB_SHM_NAME, g_jobs, sizeof(*g_jobs));
    create_jobs();
    ttsched_init();
    take_ordinary_job();
    CHECK(bind_word(IDX_ORDINARY) != 0);
}

/* ---- Job state ---- */

static void test_failed_wait_does_not_open_a_job(void)
{
    uint64_t t_end;

    start_client("ordinary");
    wait_in_vain();
    wait_in_vain();
    CHECK(count_ends() == 0);

    take_ordinary_job();
    wait_in_vain();
    check_end(IDX_ORDINARY, 2U, FIRST_COUNTER + 1U);
    t_end = record(IDX_ORDINARY, FIRST_COUNTER + 1U)->t_end_ns;

    wait_in_vain();
    CHECK(count_ends() == 1);
    CHECK(record(IDX_ORDINARY, FIRST_COUNTER + 1U)->t_end_ns == t_end);
}

static void test_client_without_release_records_does_not_bind(void)
{
    destroy_object(TIMPANI_TTSCHED_SHM_NAME, g_tt, sizeof(*g_tt));
    create_tt(sizeof(*g_tt) - 1U);
    start_client("ordinary");

    take_ordinary_job();
    take_ordinary_job();

    CHECK(bind_word(IDX_ORDINARY) == 0);
    CHECK(count_ends() == 0);
}

static void hook_release_sink(void* context)
{
    (void)context;
    ttsched_shm_publish_release(g_tt, IDX_SINK, T_DL_NS);
}

/* An index below n_pipeline_tasks can belong to an ordinary TT task: its 009
 * slot has two hashes of 0. Its Jobs are judged like those of any TT task. */
static void test_ordinary_task_in_the_pipeline_range_writes_the_end(void)
{
    create_data();
    timpani_data_st64(&g_data->pipeline[IDX_SINK].workload_id_hash, 0ULL);
    timpani_data_st64(&g_data->pipeline[IDX_SINK].task_id_hash, 0ULL);
    start_client("sink");

    CHECK(wait_with_hook(hook_release_sink, NULL) == 0);
    CHECK(bind_word(IDX_SINK) == timpani_ttjob_bind_make(2U, 0U));
    CHECK(count_ends() == 0);

    CHECK(wait_with_hook(hook_release_sink, NULL) == 0);
    check_end(IDX_SINK, 2U, 1U);
    CHECK(count_ends() == 1);
}

/* ---- 009 wait functions ---- */

/* The counter of the task slot differs from token + 1 on purpose: the Job is
 * named by the release that belongs to the token. */
#define OTHER_COUNTER 9U

static void start_sink(void)
{
    create_data();
    ttsched_shm_store_counter(g_tt, IDX_SINK, OTHER_COUNTER);
    start_client("sink");
}

static void test_wait_data_writes_the_end_with_token_plus_one(void)
{
    uint32_t token = UINT32_MAX;

    start_sink();
    dispatch(IDX_SINK, 1U);
    CHECK(ttsched_wait_data(&token) == 0);
    CHECK(token == 0U);
    CHECK(bind_word(IDX_SINK) == timpani_ttjob_bind_make(2U, OTHER_COUNTER));
    CHECK(count_ends() == 0);

    dispatch(IDX_SINK, 2U);
    CHECK(ttsched_wait_data(&token) == 0);
    CHECK(token == 1U);

    check_end(IDX_SINK, 2U, 1U);
    CHECK(count_ends() == 1);
}

static int wait_data_until(uint32_t* token, uint64_t timeout_ns)
{
    return ttsched_wait_data_until(token,
                                   clock_ns(CLOCK_MONOTONIC) + timeout_ns);
}

static void test_wait_data_until_writes_the_end_with_token_plus_one(void)
{
    uint32_t token = UINT32_MAX;

    start_sink();
    dispatch(IDX_SINK, 1U);
    CHECK(wait_data_until(&token, NS_PER_SEC) == 0);
    CHECK(token == 0U);
    CHECK(bind_word(IDX_SINK) == timpani_ttjob_bind_make(2U, OTHER_COUNTER));
    CHECK(count_ends() == 0);

    CHECK(wait_data_until(&token, SHORT_WAIT_NS) == -1);
    CHECK(errno == EAGAIN);

    check_end(IDX_SINK, 2U, 1U);
    CHECK(count_ends() == 1);
}

static void test_wait_data_with_null_does_not_end_the_job(void)
{
    uint32_t token = UINT32_MAX;

    start_sink();
    dispatch(IDX_SINK, 1U);
    CHECK(ttsched_wait_data(&token) == 0);

    CHECK(ttsched_wait_data(NULL) == -1 && errno == EINVAL);
    CHECK(wait_data_until(NULL, SHORT_WAIT_NS) == -1 && errno == EINVAL);
    CHECK(count_ends() == 0);

    CHECK(wait_data_until(&token, SHORT_WAIT_NS) == -1);
    check_end(IDX_SINK, 2U, 1U);
}

static void test_cbs_member_does_not_bind(void)
{
    uint32_t token = UINT32_MAX;

    create_data();
    start_client("fusion");
    dispatch(IDX_FUSION, 1U);
    CHECK(ttsched_wait_data(&token) == 0);
    CHECK(token == 0U);
    dispatch(IDX_FUSION, 2U);
    CHECK(wait_data_until(&token, NS_PER_SEC) == 0);
    CHECK(token == 1U);
    CHECK(wait_data_until(&token, SHORT_WAIT_NS) == -1);

    CHECK(bind_word(IDX_FUSION) == 0);
    CHECK(count_ends() == 0);
}

static void hook_release_source(void* context)
{
    (void)context;
    publish_source_token(0U, TIMPANI_DATA_SOURCE_STATE_PUBLISHED);
    ttsched_shm_publish_release(g_tt, IDX_SOURCE, T_DL_NS);
}

/* The release is published between the snapshot (counter 0) and the check for
 * a pending release: the counter of the snapshot would be wrong. */
static void test_pending_source_takes_token_plus_one(void)
{
    create_data();
    start_client("source");

    CHECK(wait_with_hook(hook_release_source, NULL) == 0);
    CHECK(bind_word(IDX_SOURCE) == timpani_ttjob_bind_make(2U, 0U));
    CHECK(count_ends() == 0);

    publish_source_token(0U, TIMPANI_DATA_SOURCE_STATE_FREE);
    wait_in_vain();
    check_end(IDX_SOURCE, 2U, 1U);
    CHECK(count_ends() == 1);
}

static atomic_int g_source_waits;

static void hook_source_waits(void* context)
{
    (void)context;
    atomic_store(&g_source_waits, 1);
}

static void* source_publisher(void* argument)
{
    while (!atomic_load(&g_source_waits)) usleep(100);
    usleep(PUBLISH_DELAY_US);
    hook_release_source(NULL);
    return argument;
}

/* The second place that takes a Source release: after a wake. If the publisher
 * is early the first place takes it (or the wait asks for a retry), and the
 * record is the same, so the result does not depend on the timing. */
static void test_source_released_during_the_wait_takes_token_plus_one(void)
{
    pthread_t publisher;
    int result;

    create_data();
    start_client("source");
    atomic_store(&g_source_waits, 0);
    CHECK(pthread_create(&publisher, NULL, source_publisher, NULL) == 0);

    do {
        result = wait_with_hook(hook_source_waits, NULL);
    } while (result != 0 && errno == EAGAIN);
    CHECK(result == 0);
    CHECK(pthread_join(publisher, NULL) == 0);

    publish_source_token(0U, TIMPANI_DATA_SOURCE_STATE_FREE);
    wait_in_vain();
    check_end(IDX_SOURCE, 2U, 1U);
    CHECK(count_ends() == 1);
}

/* ---- runner ---- */

struct test_case {
    const char* name;
    void (*run)(void);
};

#define CASE(function)      \
    {                       \
        #function, function \
    }

static const struct test_case CASES[] = {
    CASE(test_first_wait_binds_before_the_release),
    CASE(test_next_wait_writes_the_end_of_the_taken_job),
    CASE(test_job_after_an_overrun_is_the_newest_release),
    CASE(test_new_publication_binds_again),
    CASE(test_publication_during_the_wait_binds_again),
    CASE(test_moved_slot_binds_in_the_new_slot),
    CASE(test_foreign_bind_word_stops_the_end_write),
    CASE(test_new_instance_stops_the_end_write_and_binds_again),
    CASE(test_end_is_written_before_the_object_is_unmapped),
    CASE(test_init_during_a_job_keeps_the_end),
    CASE(test_without_the_object_the_wait_still_works),
    CASE(test_object_with_a_wrong_version_or_size_is_not_used),
    CASE(test_failed_wait_does_not_open_a_job),
    CASE(test_client_without_release_records_does_not_bind),
    CASE(test_ordinary_task_in_the_pipeline_range_writes_the_end),
    CASE(test_wait_data_writes_the_end_with_token_plus_one),
    CASE(test_wait_data_until_writes_the_end_with_token_plus_one),
    CASE(test_wait_data_with_null_does_not_end_the_job),
    CASE(test_cbs_member_does_not_bind),
    CASE(test_pending_source_takes_token_plus_one),
    CASE(test_source_released_during_the_wait_takes_token_plus_one),
};

static void* run_case(void* argument)
{
    ((const struct test_case*)argument)->run();
    return NULL;
}

/* With an argument only the cases whose name contains it run. */
int main(int argc, char** argv)
{
    const char* filter = argc > 1 ? argv[1] : "";
    unsigned passed = 0;
    size_t i;

    for (i = 0; i < sizeof(CASES) / sizeof(CASES[0]); ++i) {
        pthread_t thread;

        if (!strstr(CASES[i].name, filter)) continue;
        shm_unlink(TIMPANI_DATA_NAME); /* of an earlier run that failed */
        create_tt(sizeof(*g_tt));
        create_jobs();
        CHECK(pthread_create(&thread, NULL, run_case, (void*)&CASES[i]) == 0);
        CHECK(pthread_join(thread, NULL) == 0);
        destroy_objects();
        printf("ok %s\n", CASES[i].name);
        fflush(stdout);
        ++passed;
    }
    printf("libttsched end path: %u tests passed\n", passed);
    return passed != 0 ? 0 : 1;
}
