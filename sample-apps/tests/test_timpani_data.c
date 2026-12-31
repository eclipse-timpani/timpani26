// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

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
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

#include "libttsched.h"
#include "timpani_data_shm.h"
#include "timpani_data_shm_proto.h"
#include "timpani_evt.h"
#include "timpani_evt_shm_proto.h"
#include "timpani_protocol_exclusion.h"
#include "ttsched_shm.h"

#define CHECK(condition)                                                       \
    do {                                                                       \
        if (!(condition)) {                                                    \
            fprintf(stderr, "CHECK failed at %s:%d: %s\n", __FILE__, __LINE__, \
                    #condition);                                               \
            exit(1);                                                           \
        }                                                                      \
    } while (0)

struct consumer_context {
    const char* name;
    uint32_t expected_token;
    int wait_only;
    atomic_int initialized;
    int result;
    int error_number;
};

struct tt_context {
    const char* name;
    atomic_int initialized;
    atomic_int snapshot_ready;
    atomic_int continue_wait;
    atomic_int error_seen;
    int result;
    int error_number;
};

struct publication_reattach_context {
    atomic_int initialized;
    atomic_int start;
    int result;
    int error_number;
};

struct zero_hash_prepublication_context {
    atomic_int initialized;
    atomic_int start;
    uint16_t model;
    int result;
    int error_number;
};

struct role_promotion_context {
    atomic_int initialized;
    atomic_int zero_hash_start;
    atomic_int zero_hash_done;
    atomic_int member_start;
    uint16_t model;
    int zero_hash_result;
    int zero_hash_error;
    int member_result;
    int member_error;
};

struct signal_context {
    atomic_int initialized;
    atomic_int start;
    atomic_int winner_paused;
    atomic_int allow_winner;
    int use_hook;
    int result;
};

#ifdef TIMPANI_TEST_HOOKS
void ttsched_test_set_wait_snapshot_hook(void (*hook)(void*), void* context);
void ttsched_test_set_source_after_cas_hook(void (*hook)(void*), void* context);
void ttsched_test_set_claim_after_cas_hook(void (*hook)(void*), void* context);
void ttsched_test_set_fanout_before_publish_hook(void (*hook)(void*),
                                                 void* context);
void ttsched_test_set_fanout_before_mutation_hook(void (*hook)(void*),
                                                  void* context);
void ttsched_test_set_before_commit_enter_hook(void (*hook)(void*),
                                               void* context);
void ttsched_test_set_wait_before_counter_hook(void (*hook)(void*),
                                               void* context);
#endif

static struct timpani_ttsched_shm* g_tt_shm;
static struct timpani_data_shm* g_data_shm;
static int g_tt_fd = -1;
static int g_data_fd = -1;
static struct timpani_evt_shm* g_evt_shm;
static int g_evt_fd = -1;
static atomic_int g_adapter_publish;

static uint64_t monotonic_ns_test(void);

static int wait_for_atomic(atomic_int* flag)
{
    const uint64_t deadline = monotonic_ns_test() + 2000000000ULL;

    while (!atomic_load(flag)) {
        if (monotonic_ns_test() >= deadline) return -1;
        usleep(100);
    }
    return 0;
}

static int join_thread_bounded(pthread_t thread)
{
    struct timespec deadline;

    CHECK(clock_gettime(CLOCK_REALTIME, &deadline) == 0);
    deadline.tv_sec += 2;
    return pthread_timedjoin_np(thread, NULL, &deadline);
}

static uint64_t monotonic_ns_test(void)
{
    struct timespec now;

    CHECK(clock_gettime(CLOCK_MONOTONIC, &now) == 0);
    return (uint64_t)now.tv_sec * 1000000000ULL + (uint64_t)now.tv_nsec;
}

static void create_objects(void)
{
    uint32_t publishing;

    shm_unlink(TIMPANI_TTSCHED_SHM_NAME);
    shm_unlink(TIMPANI_DATA_NAME);
    shm_unlink(TIMPANI_EVT_SHM_PATH);
    g_tt_fd =
        shm_open(TIMPANI_TTSCHED_SHM_NAME, O_CREAT | O_EXCL | O_RDWR, 0660);
    CHECK(g_tt_fd >= 0);
    CHECK(ftruncate(g_tt_fd, sizeof(struct timpani_ttsched_shm)) == 0);
    g_tt_shm = mmap(NULL, sizeof(*g_tt_shm), PROT_READ | PROT_WRITE, MAP_SHARED,
                    g_tt_fd, 0);
    CHECK(g_tt_shm != MAP_FAILED);
    memset(g_tt_shm, 0, sizeof(*g_tt_shm));
    publishing = ttsched_shm_begin_publish(g_tt_shm);
    ttsched_shm_store_name(g_tt_shm, 0, "source");
    ttsched_shm_store_name(g_tt_shm, 1, "fusion");
    ttsched_shm_store_name(g_tt_shm, 2, "sink");
    ttsched_shm_store_name(g_tt_shm, 3, "ordinary");
    ttsched_shm_store_n_tasks(g_tt_shm, 4);
    CHECK(ttsched_shm_end_publish(g_tt_shm, publishing) == 2U);

    g_data_fd = shm_open(TIMPANI_DATA_NAME, O_CREAT | O_EXCL | O_RDWR, 0660);
    CHECK(g_data_fd >= 0);
    CHECK(ftruncate(g_data_fd, sizeof(struct timpani_data_shm)) == 0);
    g_data_shm = mmap(NULL, sizeof(*g_data_shm), PROT_READ | PROT_WRITE,
                      MAP_SHARED, g_data_fd, 0);
    CHECK(g_data_shm != MAP_FAILED);
    memset(g_data_shm, 0, sizeof(*g_data_shm));
    g_data_shm->header.abi_version = TIMPANI_DATA_ABI_VERSION;
    g_data_shm->header.abi_size = sizeof(*g_data_shm);
    g_data_shm->header.instance_id = 1;
    g_data_shm->header.schedule_generation = 2;
    g_data_shm->header.publication_generation = 2;
    g_data_shm->header.n_pipeline_tasks = 3;
    g_data_shm->header.max_pipeline_tasks = TIMPANI_DATA_MAX_TASKS;

    g_data_shm->pipeline[0].workload_id_hash = 0x7711;
    g_data_shm->pipeline[0].task_id_hash = 0x7001;
    g_data_shm->pipeline[1].workload_id_hash = 0x7711;
    g_data_shm->pipeline[1].task_id_hash = 0x7002;
    g_data_shm->pipeline[2].workload_id_hash = 0x7711;
    g_data_shm->pipeline[2].task_id_hash = 0x7003;
    g_data_shm->pipeline[3].workload_id_hash = 0x7711;
    g_data_shm->pipeline[3].task_id_hash = 0x7004;
    g_data_shm->pipeline[0].execution_model = TIMPANI_DATA_EXEC_CBS;
    g_data_shm->pipeline[0].num_out_edges = 1;
    g_data_shm->pipeline[0].out_edges[0].dst_slot_idx = 1;
    g_data_shm->pipeline[0].out_edges[0].bit_idx = 0;
    g_data_shm->pipeline[1].required_mask = 1U;
    g_data_shm->pipeline[1].execution_model = TIMPANI_DATA_EXEC_CBS;
    g_data_shm->pipeline[1].num_out_edges = 1;
    g_data_shm->pipeline[1].out_edges[0].dst_slot_idx = 2;
    g_data_shm->pipeline[1].out_edges[0].bit_idx = 0;
    g_data_shm->pipeline[2].required_mask = 1U;
    g_data_shm->pipeline[2].execution_model = TIMPANI_DATA_EXEC_TT;

    __atomic_store_n(&g_data_shm->header.magic, TIMPANI_DATA_MAGIC,
                     __ATOMIC_RELEASE);
}

static void destroy_objects(void)
{
    if (g_evt_shm && g_evt_shm != MAP_FAILED)
        munmap(g_evt_shm, sizeof(*g_evt_shm));
    if (g_evt_fd >= 0) close(g_evt_fd);
    shm_unlink(TIMPANI_EVT_SHM_PATH);
    if (g_data_shm && g_data_shm != MAP_FAILED)
        munmap(g_data_shm, sizeof(*g_data_shm));
    if (g_tt_shm && g_tt_shm != MAP_FAILED) munmap(g_tt_shm, sizeof(*g_tt_shm));
    if (g_data_fd >= 0) close(g_data_fd);
    if (g_tt_fd >= 0) close(g_tt_fd);
    shm_unlink(TIMPANI_DATA_NAME);
    shm_unlink(TIMPANI_TTSCHED_SHM_NAME);
}

static void* consumer_thread(void* argument)
{
    struct consumer_context* ctx = argument;
    uint32_t token;

    CHECK(prctl(PR_SET_NAME, ctx->name, 0, 0, 0) == 0);
    ttsched_init();
    atomic_store(&ctx->initialized, 1);
    ctx->result = ttsched_wait_data(&token);
    ctx->error_number = errno;
    if (ctx->result == 0) {
        CHECK(token == ctx->expected_token);
        if (!ctx->wait_only) {
            ctx->result = ttsched_signal_ready(token);
            ctx->error_number = errno;
        }
    }
    return NULL;
}

static void* authorized_adapter_thread(void* argument)
{
    struct consumer_context* ctx = argument;

    CHECK(prctl(PR_SET_NAME, "adapter", 0, 0, 0) == 0);
    ttsched_init();
    atomic_store(&ctx->initialized, 1);
    while (!atomic_load(&g_adapter_publish)) usleep(100);
    ctx->result = ttsched_release_source("source", 1);
    CHECK(ctx->result == 0);
    CHECK(ttsched_release_source("fusion", 1) == -1);
    CHECK(errno == EINVAL);
    CHECK(ttsched_release_source("source_1234567890", 2) == -1);
    CHECK(errno == EINVAL);
    ctx->error_number = errno;
    return NULL;
}

static void invalidate_pair_after_source_cas(void* context);

static void pause_fanout_winner(void* context)
{
    struct signal_context* ctx = context;

    atomic_store(&ctx->winner_paused, 1);
    CHECK(wait_for_atomic(&ctx->allow_winner) == 0);
}

static void* signal_source_thread(void* argument)
{
    struct signal_context* ctx = argument;

    CHECK(prctl(PR_SET_NAME, "source", 0, 0, 0) == 0);
    ttsched_init();
    atomic_store(&ctx->initialized, 1);
#ifdef TIMPANI_TEST_HOOKS
    if (ctx->use_hook == 1)
        ttsched_test_set_fanout_before_publish_hook(pause_fanout_winner, ctx);
    else if (ctx->use_hook == 2)
        ttsched_test_set_fanout_before_mutation_hook(pause_fanout_winner, ctx);
#endif
    CHECK(wait_for_atomic(&ctx->start) == 0);
    ctx->result = ttsched_signal_ready(0);
    return NULL;
}

static void* provisional_adapter_thread(void* argument)
{
    struct consumer_context* ctx = argument;

    CHECK(prctl(PR_SET_NAME, "provisional_adapter", 0, 0, 0) == 0);
    ttsched_init();
    ctx->result = ttsched_release_source("source", 1);
    ctx->error_number = errno;
    CHECK(ctx->result == -1 && ctx->error_number == ESTALE);
    g_data_shm->pipeline[0].ready_state =
        timpani_data_source_word(0, TIMPANI_DATA_SOURCE_STATE_FREE);
    ctx->result = ttsched_release_source("source", 1);
    ctx->error_number = errno;
    return NULL;
}

static void* post_cas_adapter_thread(void* argument)
{
    struct consumer_context* ctx = argument;

    CHECK(prctl(PR_SET_NAME, "post_cas_adapter", 0, 0, 0) == 0);
    ttsched_init();
#ifdef TIMPANI_TEST_HOOKS
    ttsched_test_set_source_after_cas_hook(invalidate_pair_after_source_cas,
                                           NULL);
#endif
    ctx->result = ttsched_release_source("source", 0);
    ctx->error_number = errno;
#ifdef TIMPANI_TEST_HOOKS
    ttsched_test_set_source_after_cas_hook(NULL, NULL);
#endif
    __atomic_store_n(&g_data_shm->header.schedule_generation,
                     __atomic_load_n(&g_tt_shm->generation, __ATOMIC_ACQUIRE),
                     __ATOMIC_RELEASE);
    g_data_shm->pipeline[0].ready_state = TIMPANI_DATA_SOURCE_STATE_FREE;
    return NULL;
}

static void* read_only_adapter_thread(void* argument)
{
    struct consumer_context* ctx = argument;

    CHECK(prctl(PR_SET_NAME, "sink", 0, 0, 0) == 0);
    ttsched_init();
    ctx->result = ttsched_release_source("source", 0);
    ctx->error_number = errno;
    CHECK(ctx->result == -1 && ctx->error_number == EACCES);
    ctx->result = ttsched_signal_ready(0);
    ctx->error_number = errno;
    return NULL;
}

static void* late_adapter_thread(void* argument)
{
    struct consumer_context* ctx = argument;

    CHECK(prctl(PR_SET_NAME, "late_adapter", 0, 0, 0) == 0);
    ttsched_init();
    ctx->result = ttsched_release_source("source", 2);
    ctx->error_number = errno;
    return NULL;
}

static void ordinary_wait_snapshot_hook(void* context)
{
    struct tt_context* ctx = context;

    atomic_store(&ctx->snapshot_ready, 1);
}

static void* retrying_tt_thread(void* argument)
{
    struct tt_context* ctx = argument;
    const char* name = ctx->name ? ctx->name : "ordinary";

    CHECK(prctl(PR_SET_NAME, name, 0, 0, 0) == 0);
    ttsched_init();
#ifdef TIMPANI_TEST_HOOKS
    ttsched_test_set_wait_snapshot_hook(ordinary_wait_snapshot_hook, ctx);
#endif
    atomic_store(&ctx->initialized, 1);
    ctx->result = ttsched_wait_next_period();
    ctx->error_number = errno;
    atomic_store(&ctx->error_seen, 1);
    if (ctx->result != 0 && ctx->error_number == EAGAIN) {
        CHECK(wait_for_atomic(&ctx->continue_wait) == 0);
        ctx->result = ttsched_wait_next_period();
        ctx->error_number = errno;
    }
    return NULL;
}

static void* ordinary_tt_thread(void* argument)
{
    struct tt_context* ctx = argument;
    const char* name = ctx->name ? ctx->name : "ordinary";

    CHECK(prctl(PR_SET_NAME, name, 0, 0, 0) == 0);
    ttsched_init();
#ifdef TIMPANI_TEST_HOOKS
    ttsched_test_set_wait_snapshot_hook(ordinary_wait_snapshot_hook, ctx);
#endif
    atomic_store(&ctx->initialized, 1);
    ctx->result = ttsched_wait_next_period();
    ctx->error_number = errno;
    return NULL;
}

static void* publication_reattach_thread(void* argument)
{
    struct publication_reattach_context* ctx = argument;

    CHECK(prctl(PR_SET_NAME, "source", 0, 0, 0) == 0);
    ttsched_init();
    atomic_store(&ctx->initialized, 1);
    CHECK(wait_for_atomic(&ctx->start) == 0);
    ttsched_init();
    ctx->result = ttsched_release_source("source", 0);
    ctx->error_number = errno;
    return NULL;
}

static void* zero_hash_prepublication_thread(void* argument)
{
    struct zero_hash_prepublication_context* ctx = argument;

    CHECK(prctl(PR_SET_NAME, "sink", 0, 0, 0) == 0);
    ttsched_init();
    atomic_store(&ctx->initialized, 1);
    CHECK(wait_for_atomic(&ctx->start) == 0);
    ctx->result = ttsched_data_metadata(&ctx->model, NULL);
    ctx->error_number = errno;
    return NULL;
}

static void test_layout(void)
{
    CHECK(sizeof(struct timpani_data_shm) ==
          sizeof(struct timpani_data_header) +
              TIMPANI_DATA_MAX_TASKS * sizeof(struct timpani_data_slot));
    CHECK(__atomic_always_lock_free(sizeof(uint64_t), 0));
    CHECK(sizeof(struct timpani_data_slot) == 72);
}

struct preattach_context {
    atomic_int initialized;
    atomic_int start;
    uint32_t token;
    int result;
    int error_number;
};

static void* preattached_thread(void* argument)
{
    struct preattach_context* ctx = argument;
    uint16_t model;

    CHECK(prctl(PR_SET_NAME, "fusion", 0, 0, 0) == 0);
    ttsched_init(); /* before the object exists */
    atomic_store(&ctx->initialized, 1);
    CHECK(wait_for_atomic(&ctx->start) == 0);
    ctx->result = ttsched_data_metadata(&model, NULL); /* maps it */
    if (ctx->result == 0)
        ctx->result = ttsched_wait_data_until(
            &ctx->token, monotonic_ns_test() + 1000000000ULL);
    ctx->error_number = errno;
    return NULL;
}

/* SRS-009: a task initialized before the publication enters the first
 * generation at cursor 0, also when it maps the object only after the first
 * Source release. */
static void test_preattached_thread_joins_after_first_release(void)
{
    static const char name[] = "/dev/shm" TIMPANI_DATA_NAME;
    static const char hidden[] = "/dev/shm" TIMPANI_DATA_NAME ".hidden";
    struct preattach_context ctx = {.token = UINT32_MAX, .result = -999};
    pthread_t thread;

    CHECK(rename(name, hidden) == 0);
    CHECK(pthread_create(&thread, NULL, preattached_thread, &ctx) == 0);
    CHECK(wait_for_atomic(&ctx.initialized) == 0);
    /* Job 0 of the predecessor is pending when the object appears. */
    g_data_shm->pipeline[1].ready_state =
        ((uint64_t)1U << TIMPANI_DATA_READY_SEQUENCE_SHIFT) |
        TIMPANI_DATA_SLOT_ACTIVATED;
    g_data_shm->pipeline[1].dispatch_counter = 1U;
    CHECK(rename(hidden, name) == 0);
    atomic_store(&ctx.start, 1);
    CHECK(join_thread_bounded(thread) == 0);
    if (ctx.result != 0)
        fprintf(stderr, "preattached result=%d errno=%d\n", ctx.result,
                ctx.error_number);
    CHECK(ctx.result == 0 && ctx.token == 0U);
    g_data_shm->pipeline[1].ready_state = 0ULL;
    g_data_shm->pipeline[1].dispatch_counter = 0U;
}

/* A first table is being handed over: the 009 candidate exists, hidden, and
 * the 011 object is not published yet. Polling is retryable. */
static void test_preattached_poll_during_handover_is_retryable(void)
{
    static const char name[] = "/dev/shm" TIMPANI_DATA_NAME;
    static const char hidden[] = "/dev/shm" TIMPANI_DATA_NAME ".hidden";
    struct preattach_context ctx = {.token = UINT32_MAX, .result = -999};
    pthread_t thread;

    CHECK(rename(name, hidden) == 0);
    CHECK(pthread_create(&thread, NULL, preattached_thread, &ctx) == 0);
    CHECK(wait_for_atomic(&ctx.initialized) == 0);
    __atomic_store_n(&g_data_shm->header.magic, 0U, __ATOMIC_RELEASE);
    __atomic_store_n(&g_tt_shm->magic, 0U, __ATOMIC_RELEASE);
    CHECK(rename(hidden, name) == 0);
    atomic_store(&ctx.start, 1);
    CHECK(join_thread_bounded(thread) == 0);
    if (ctx.error_number != EAGAIN)
        fprintf(stderr, "handover poll result=%d errno=%d\n", ctx.result,
                ctx.error_number);
    CHECK(ctx.result == -1 && ctx.error_number == EAGAIN);
    __atomic_store_n(&g_tt_shm->magic, TIMPANI_TTSCHED_MAGIC, __ATOMIC_RELEASE);
    __atomic_store_n(&g_data_shm->header.magic, TIMPANI_DATA_MAGIC,
                     __ATOMIC_RELEASE);
}

static void test_source_and_successor(void)
{
    struct consumer_context fusion = {
        .name = "fusion", .expected_token = 0, .wait_only = 0, .result = -999};
    struct consumer_context sink = {
        .name = "sink", .expected_token = 0, .wait_only = 0, .result = -999};
    pthread_t fusion_thread;
    pthread_t sink_thread;
    uint32_t token = UINT32_MAX;

    CHECK(prctl(PR_SET_NAME, "source", 0, 0, 0) == 0);
    ttsched_init();
    CHECK(pthread_create(&fusion_thread, NULL, consumer_thread, &fusion) == 0);
    CHECK(pthread_create(&sink_thread, NULL, consumer_thread, &sink) == 0);
    CHECK(wait_for_atomic(&fusion.initialized) == 0);
    CHECK(wait_for_atomic(&sink.initialized) == 0);
    CHECK(ttsched_release_source("source", 0) == 0);
    CHECK(ttsched_current_job_token(&token) == 0 && token == 0);
    CHECK(ttsched_signal_ready(token) == 0);
    CHECK(timpani_data_ld32(&g_data_shm->pipeline[1].dispatch_counter) == 1U);

    CHECK(ttsched_release_source("source", 0) == -1);
    CHECK(errno == EALREADY || errno == ESTALE);

    CHECK(pthread_join(fusion_thread, NULL) == 0);
    CHECK(fusion.result == 0);
    CHECK(timpani_data_ready_sequence(
              timpani_data_ld64(&g_data_shm->pipeline[2].ready_state)) == 1U);

    CHECK(ttsched_shm_publish_release(g_tt_shm, 2, 123456789ULL) == 1U);
    __atomic_store_n(&g_data_shm->pipeline[2].dispatch_counter, 1U,
                     __ATOMIC_RELEASE);
    CHECK(syscall(SYS_futex,
                  (uint32_t*)&g_data_shm->pipeline[2].dispatch_counter,
                  FUTEX_WAKE, 1, NULL, NULL, 0) >= 0);
    CHECK(pthread_join(sink_thread, NULL) == 0);
    if (sink.result != 0)
        fprintf(stderr, "sink result=%d errno=%d\n", sink.result,
                sink.error_number);
    CHECK(sink.result == 0);
}

static void test_stale_pair(void)
{
    uint32_t token;

    __atomic_store_n(&g_data_shm->header.schedule_generation, 4ULL,
                     __ATOMIC_RELEASE);
    CHECK(prctl(PR_SET_NAME, "fusion", 0, 0, 0) == 0);
    ttsched_init();
    CHECK(ttsched_wait_data(&token) == -1);
    CHECK(errno == ESTALE);
    __atomic_store_n(&g_data_shm->header.schedule_generation, 2ULL,
                     __ATOMIC_RELEASE);
}

static void test_ordinary_tt_ignores_data(void)
{
    struct tt_context ctx = {.result = -999};
    pthread_t thread;
    CHECK(pthread_create(&thread, NULL, ordinary_tt_thread, &ctx) == 0);
    CHECK(wait_for_atomic(&ctx.snapshot_ready) == 0);
    CHECK(ttsched_shm_publish_release(g_tt_shm, 3, 333333333ULL) == 1U);
    CHECK(syscall(SYS_futex, (uint32_t*)&g_tt_shm->tasks[3].counter, FUTEX_WAKE,
                  1, NULL, NULL, 0) >= 0);
    CHECK(join_thread_bounded(thread) == 0);
    CHECK(ctx.result == 0);
}

static void test_ordinary_tt_with_hidden_data_header(void)
{
    volatile struct timpani_tt_release* release = &g_tt_shm->releases[3];
    struct tt_context ctx = {.result = -999};
    const uint32_t saved_counter =
        __atomic_load_n(&g_tt_shm->tasks[3].counter, __ATOMIC_ACQUIRE);
    const uint32_t saved_release_version =
        __atomic_load_n(&release->version, __ATOMIC_ACQUIRE);
    const uint32_t saved_release_counter =
        __atomic_load_n(&release->counter, __ATOMIC_ACQUIRE);
    const uint64_t saved_deadline =
        __atomic_load_n(&release->deadline_ns, __ATOMIC_ACQUIRE);
    pthread_t thread;

    __atomic_store_n(&g_data_shm->header.magic, 0U, __ATOMIC_RELEASE);
    CHECK(pthread_create(&thread, NULL, ordinary_tt_thread, &ctx) == 0);
    CHECK(wait_for_atomic(&ctx.snapshot_ready) == 0);
    CHECK(ttsched_shm_publish_release(g_tt_shm, 3, 333333334ULL) ==
          saved_counter + 1U);
    CHECK(syscall(SYS_futex, (uint32_t*)&g_tt_shm->tasks[3].counter, FUTEX_WAKE,
                  1, NULL, NULL, 0) >= 0);
    CHECK(join_thread_bounded(thread) == 0);
    CHECK(ctx.result == 0);

    __atomic_store_n(&release->version, saved_release_version,
                     __ATOMIC_RELEASE);
    __atomic_store_n(&release->counter, saved_release_counter,
                     __ATOMIC_RELEASE);
    __atomic_store_n(&release->deadline_ns, saved_deadline, __ATOMIC_RELEASE);
    __atomic_store_n(&g_tt_shm->tasks[3].counter, saved_counter,
                     __ATOMIC_RELEASE);
    __atomic_store_n(&g_data_shm->header.magic, TIMPANI_DATA_MAGIC,
                     __ATOMIC_RELEASE);
}

static void test_pending_tt_source(void)
{
    uint32_t token;

    g_data_shm->pipeline[0].execution_model = TIMPANI_DATA_EXEC_TT;
    g_data_shm->pipeline[0].ready_state = TIMPANI_DATA_SOURCE_STATE_FREE;
    g_data_shm->pipeline[1].ready_state = 0;
    g_data_shm->pipeline[1].dispatch_counter = 0;
    CHECK(prctl(PR_SET_NAME, "source", 0, 0, 0) == 0);
    ttsched_init();
    g_data_shm->pipeline[0].ready_state =
        timpani_data_source_word(0, TIMPANI_DATA_SOURCE_STATE_PUBLISHED);
    g_tt_shm->releases[0].version = 2U;
    g_tt_shm->releases[0].counter = 1U;
    g_tt_shm->releases[0].deadline_ns = 222222222ULL;
    CHECK(ttsched_wait_next_period_until(monotonic_ns_test() + 10000000ULL) ==
          -1);
    if (errno != EAGAIN) fprintf(stderr, "pending release errno=%d\n", errno);
    CHECK(errno == EAGAIN);
    CHECK(ttsched_shm_publish_release(g_tt_shm, 0, 222222222ULL) == 1U);
    CHECK(ttsched_wait_next_period() == 0);
    CHECK(ttsched_current_job_token(&token) == 0);
    CHECK(token == 0U);
    CHECK(ttsched_signal_ready(token) == 0);
}

static void test_invalid_arguments_and_mask(void)
{
    uint32_t token = 1;
    uint64_t before;

    CHECK(prctl(PR_SET_NAME, "source", 0, 0, 0) == 0);
    g_data_shm->pipeline[0].execution_model = TIMPANI_DATA_EXEC_CBS;
    g_data_shm->pipeline[0].ready_state = TIMPANI_DATA_SOURCE_STATE_FREE;
    ttsched_init();
    CHECK(ttsched_release_source(NULL, 0) == -1);
    CHECK(errno == EINVAL);
    before = timpani_data_ld64(&g_data_shm->pipeline[1].ready_state);
    g_data_shm->pipeline[1].required_mask |= 0x10000U;
    if (ttsched_release_source("source", 0) != 0) {
        fprintf(stderr, "release mask test failed: errno=%d\n", errno);
        exit(1);
    }
    CHECK(ttsched_current_job_token(&token) == 0);
    CHECK(ttsched_signal_ready(token) == -1);
    CHECK(errno == EINVAL);
    CHECK(timpani_data_ld64(&g_data_shm->pipeline[1].ready_state) == before);
    g_data_shm->pipeline[1].required_mask &= ~0x10000U;
}

/* Issue #76 isolation: a latched ordinary TT task keeps running on 011
 * even when the independent 009 object is retired underneath it. */
static void test_ordinary_survives_retired_overlay(void)
{
    struct tt_context ctx = {.result = -999};
    pthread_t thread;
    uint32_t saved_magic;

    saved_magic = timpani_data_ld32(&g_data_shm->header.magic);
    CHECK(pthread_create(&thread, NULL, ordinary_tt_thread, &ctx) == 0);
    CHECK(wait_for_atomic(&ctx.snapshot_ready) == 0);
    __atomic_store_n(&g_data_shm->header.magic, 0U, __ATOMIC_RELEASE);
    CHECK(ttsched_shm_publish_release(g_tt_shm, 3, 999999999ULL) == 2U);
    CHECK(syscall(SYS_futex, (uint32_t*)&g_tt_shm->tasks[3].counter, FUTEX_WAKE,
                  1, NULL, NULL, 0) >= 0);
    CHECK(join_thread_bounded(thread) == 0);
    if (ctx.result != 0)
        fprintf(stderr, "ordinary retired-overlay result=%d errno=%d\n",
                ctx.result, ctx.error_number);
    CHECK(ctx.result == 0);
    __atomic_store_n(&g_data_shm->header.magic, saved_magic, __ATOMIC_RELEASE);
}

static void test_initial_publication_is_retryable(void)
{
    struct publication_reattach_context reattach = {0};
    uint32_t n_pipeline_tasks;
    uint16_t model;
    pthread_t thread;

    CHECK(prctl(PR_SET_NAME, "source", 0, 0, 0) == 0);
    __atomic_store_n(&g_data_shm->header.magic, 0U, __ATOMIC_RELEASE);
    ttsched_init();
    CHECK(ttsched_data_metadata(&model, NULL) == -1);
    CHECK(errno == EAGAIN);
    __atomic_store_n(&g_data_shm->header.magic, TIMPANI_DATA_MAGIC,
                     __ATOMIC_RELEASE);
    CHECK(ttsched_data_metadata(&model, NULL) == 0);
    __atomic_store_n(&g_data_shm->header.magic, 0U, __ATOMIC_RELEASE);
    CHECK(ttsched_data_metadata(&model, NULL) == -1);
    CHECK(errno == ESTALE);
    __atomic_store_n(&g_data_shm->header.magic, TIMPANI_DATA_MAGIC,
                     __ATOMIC_RELEASE);

    CHECK(pthread_create(&thread, NULL, publication_reattach_thread,
                         &reattach) == 0);
    CHECK(wait_for_atomic(&reattach.initialized) == 0);
    n_pipeline_tasks = g_data_shm->header.n_pipeline_tasks;
    g_data_shm->header.n_pipeline_tasks = 0U;
    __atomic_store_n(&g_data_shm->header.magic, 0U, __ATOMIC_RELEASE);
    atomic_store(&reattach.start, 1);
    CHECK(join_thread_bounded(thread) == 0);
    CHECK(reattach.result == -1 && reattach.error_number == EAGAIN);
    g_data_shm->header.n_pipeline_tasks = n_pipeline_tasks;
    __atomic_store_n(&g_data_shm->header.magic, TIMPANI_DATA_MAGIC,
                     __ATOMIC_RELEASE);
}

static void test_zero_hash_prepublication_stays_nonmember(void)
{
    struct zero_hash_prepublication_context ctx = {0};
    const uint64_t workload_id_hash = g_data_shm->pipeline[2].workload_id_hash;
    const uint64_t task_id_hash = g_data_shm->pipeline[2].task_id_hash;
    const uint32_t generation =
        __atomic_load_n(&g_tt_shm->generation, __ATOMIC_ACQUIRE);
    pthread_t thread;

    __atomic_store_n(&g_data_shm->header.magic, 0U, __ATOMIC_RELEASE);
    CHECK(pthread_create(&thread, NULL, zero_hash_prepublication_thread,
                         &ctx) == 0);
    CHECK(wait_for_atomic(&ctx.initialized) == 0);
    g_data_shm->pipeline[2].workload_id_hash = 0ULL;
    g_data_shm->pipeline[2].task_id_hash = 0ULL;
    g_data_shm->header.schedule_generation = generation;
    g_data_shm->header.publication_generation = generation;
    __atomic_store_n(&g_data_shm->header.magic, TIMPANI_DATA_MAGIC,
                     __ATOMIC_RELEASE);
    atomic_store(&ctx.start, 1);
    CHECK(join_thread_bounded(thread) == 0);
    CHECK(ctx.result == -1 && ctx.error_number == ENOENT);

    g_data_shm->pipeline[2].workload_id_hash = workload_id_hash;
    g_data_shm->pipeline[2].task_id_hash = task_id_hash;
}

static void test_tt_wait_retries_behind_release(void)
{
    struct consumer_context sink = {
        .name = "sink", .expected_token = 0, .wait_only = 1, .result = -999};
    pthread_t thread;

    g_tt_shm->releases[2].version = 2U;
    g_tt_shm->releases[2].counter = 0U;
    g_tt_shm->tasks[2].counter = 0U;
    g_data_shm->pipeline[2].dispatch_counter = 0U;
    g_data_shm->pipeline[2].ready_state = 0ULL;
    CHECK(pthread_create(&thread, NULL, consumer_thread, &sink) == 0);
    while (!atomic_load(&sink.initialized)) usleep(100);
    __atomic_store_n(&g_data_shm->pipeline[2].dispatch_counter, 1U,
                     __ATOMIC_RELEASE);
    CHECK(syscall(SYS_futex,
                  (uint32_t*)&g_data_shm->pipeline[2].dispatch_counter,
                  FUTEX_WAKE, 1, NULL, NULL, 0) >= 0);
    usleep(20000);
    CHECK(ttsched_shm_publish_release(g_tt_shm, 2, 777777777ULL) == 1U);
    CHECK(pthread_join(thread, NULL) == 0);
    CHECK(sink.result == 0);
}

static void test_wait_rechecks_pair(void)
{
    struct consumer_context sink = {
        .name = "sink", .expected_token = 0, .wait_only = 1, .result = -999};
    pthread_t thread;

    __atomic_store_n(&g_data_shm->pipeline[2].ready_state, 0ULL,
                     __ATOMIC_RELEASE);
    __atomic_store_n(&g_data_shm->pipeline[2].dispatch_counter, 0U,
                     __ATOMIC_RELEASE);
    CHECK(pthread_create(&thread, NULL, consumer_thread, &sink) == 0);
    while (!atomic_load(&sink.initialized)) usleep(100);
    usleep(10000);
    __atomic_store_n(&g_data_shm->header.schedule_generation, 4ULL,
                     __ATOMIC_RELEASE);
    CHECK(pthread_join(thread, NULL) == 0);
    CHECK(sink.result == -1);
    if (sink.error_number != ESTALE)
        fprintf(stderr, "wait recheck errno=%d\n", sink.error_number);
    CHECK(sink.error_number == ESTALE);
    __atomic_store_n(&g_data_shm->header.schedule_generation, 2ULL,
                     __ATOMIC_RELEASE);
}

static void test_invalid_pipeline_pair_fails_closed(void)
{
    uint16_t model;
    uint64_t saved = timpani_data_ld64(&g_data_shm->header.schedule_generation);

    CHECK(prctl(PR_SET_NAME, "source", 0, 0, 0) == 0);
    g_data_shm->pipeline[0].execution_model = TIMPANI_DATA_EXEC_TT;
    g_data_shm->pipeline[0].required_mask = 0U;
    g_data_shm->pipeline[0].num_out_edges = 1U;
    ttsched_init();
    __atomic_store_n(&g_data_shm->header.schedule_generation, 4ULL,
                     __ATOMIC_RELEASE);
    CHECK(ttsched_data_metadata(&model, NULL) == -1);
    CHECK(errno == ESTALE);
    __atomic_store_n(&g_data_shm->header.schedule_generation, saved,
                     __ATOMIC_RELEASE);
}

static void test_same_generation_role_publication(void)
{
    struct tt_context ctx = {.result = -999};
    pthread_t thread;

    __atomic_store_n(&g_data_shm->header.magic, 0U, __ATOMIC_RELEASE);
    CHECK(pthread_create(&thread, NULL, retrying_tt_thread, &ctx) == 0);
    CHECK(wait_for_atomic(&ctx.snapshot_ready) == 0);
    g_data_shm->header.n_pipeline_tasks = 4;
    g_data_shm->header.schedule_generation = 2;
    g_data_shm->header.publication_generation = 2;
    g_data_shm->pipeline[3].execution_model = TIMPANI_DATA_EXEC_TT;
    g_data_shm->pipeline[3].num_out_edges = 1;
    g_data_shm->pipeline[3].required_mask = 0;
    g_data_shm->pipeline[3].out_edges[0].dst_slot_idx = 1;
    g_data_shm->pipeline[3].out_edges[0].bit_idx = 0;
    g_data_shm->pipeline[3].ready_state =
        timpani_data_source_word(2, TIMPANI_DATA_SOURCE_STATE_PUBLISHED);
    __atomic_store_n(&g_data_shm->header.magic, TIMPANI_DATA_MAGIC,
                     __ATOMIC_RELEASE);
    CHECK(ttsched_shm_publish_release(g_tt_shm, 3, 555555555ULL) == 3U);
    CHECK(syscall(SYS_futex, (uint32_t*)&g_tt_shm->tasks[3].counter, FUTEX_WAKE,
                  1, NULL, NULL, 0) >= 0);
    CHECK(wait_for_atomic(&ctx.error_seen) == 0);
    atomic_store(&ctx.continue_wait, 1);
    CHECK(join_thread_bounded(thread) == 0);
    if (ctx.result != 0)
        fprintf(stderr, "role publication result errno=%d\n", ctx.error_number);
    CHECK(ctx.result == 0);
    g_data_shm->header.n_pipeline_tasks = 3;
    g_data_shm->pipeline[3].ready_state = 0;
}

static void test_missing_opposite_probe_retry(void)
{
    struct timpani_evt_event event;
    uint16_t model;

    shm_unlink(TIMPANI_EVT_SHM_PATH);
    CHECK(prctl(PR_SET_NAME, "source", 0, 0, 0) == 0);
    g_data_shm->pipeline[0].ready_state = TIMPANI_DATA_SOURCE_STATE_FREE;
    ttsched_init();
    CHECK(ttsched_data_metadata(&model, NULL) == 0);

    g_evt_fd = shm_open(TIMPANI_EVT_SHM_PATH, O_CREAT | O_EXCL | O_RDWR, 0660);
    CHECK(g_evt_fd >= 0);
    CHECK(ftruncate(g_evt_fd, sizeof(struct timpani_evt_shm)) == 0);
    g_evt_shm = mmap(NULL, sizeof(*g_evt_shm), PROT_READ | PROT_WRITE,
                     MAP_SHARED, g_evt_fd, 0);
    CHECK(g_evt_shm != MAP_FAILED);
    CHECK(timpani_evt_shm_format(g_evt_shm, 1) == 0);
    CHECK(timpani_evt_shm_pin(g_evt_shm, 1, "source") == 0);
    CHECK(timpani_evt_shm_activate(g_evt_shm, 1, 1000, 0, 1, 1) == 0);
    ttsched_init();
    CHECK(ttsched_data_metadata(&model, NULL) == -1);
    CHECK(errno == EEXIST);
    timpani_evt_init();
    CHECK(timpani_evt_wait(&event) == TIMPANI_EVT_E_STATE);
    munmap(g_evt_shm, sizeof(*g_evt_shm));
    g_evt_shm = NULL;
    close(g_evt_fd);
    g_evt_fd = -1;
    shm_unlink(TIMPANI_EVT_SHM_PATH);
}

static void test_missing_data_probe_retry(void)
{
    struct timpani_evt_event event;
    struct timpani_data_shm* replacement;
    int replacement_fd;

    CHECK(shm_unlink(TIMPANI_DATA_NAME) == 0);
    CHECK(prctl(PR_SET_NAME, "source", 0, 0, 0) == 0);
    timpani_evt_init();

    replacement_fd =
        shm_open(TIMPANI_DATA_NAME, O_CREAT | O_EXCL | O_RDWR, 0660);
    CHECK(replacement_fd >= 0);
    CHECK(ftruncate(replacement_fd, sizeof(struct timpani_data_shm)) == 0);
    replacement = mmap(NULL, sizeof(*replacement), PROT_READ | PROT_WRITE,
                       MAP_SHARED, replacement_fd, 0);
    CHECK(replacement != MAP_FAILED);
    memcpy(replacement, g_data_shm, sizeof(*replacement));
    timpani_evt_refresh_protocol_probe();
    CHECK(timpani_evt_wait(&event) == TIMPANI_EVT_E_STATE);

    munmap(replacement, sizeof(*replacement));
    close(replacement_fd);
    shm_unlink(TIMPANI_DATA_NAME);
}

/* Replace the Event object under a distinct instance id so the library
 * re-attaches instead of keeping an equal-instance retired mapping. */
static void reset_evt_object(uint32_t instance)
{
    if (g_evt_shm && g_evt_shm != MAP_FAILED)
        munmap(g_evt_shm, sizeof(*g_evt_shm));
    if (g_evt_fd >= 0) close(g_evt_fd);
    CHECK(shm_unlink(TIMPANI_EVT_SHM_PATH) == 0 || errno == ENOENT);
    g_evt_fd = shm_open(TIMPANI_EVT_SHM_PATH, O_CREAT | O_EXCL | O_RDWR, 0660);
    CHECK(g_evt_fd >= 0);
    CHECK(ftruncate(g_evt_fd, sizeof(struct timpani_evt_shm)) == 0);
    g_evt_shm = mmap(NULL, sizeof(*g_evt_shm), PROT_READ | PROT_WRITE,
                     MAP_SHARED, g_evt_fd, 0);
    CHECK(g_evt_shm != MAP_FAILED);
    CHECK(timpani_evt_shm_format(g_evt_shm, instance) == 0);
}

static atomic_int g_idle_started;
static atomic_int g_idle_finished;
static int g_idle_wait_rc;
static int g_idle_done_rc;

static void* idle_wait_thread(void* argument)
{
    struct timpani_evt_event event;

    (void)argument;
    CHECK(prctl(PR_SET_NAME, "idletask", 0, 0, 0) == 0);
    timpani_evt_init();
    atomic_store(&g_idle_started, 1);
    g_idle_wait_rc = timpani_evt_wait(&event);
    if (g_idle_wait_rc == 0)
        g_idle_done_rc = timpani_evt_done(TIMPANI_EVT_COMPLETED);
    atomic_store(&g_idle_finished, 1);
    return NULL;
}

/* An idle wait is not source inactivity: passing the recheck timeout
 * while the source stays active must keep blocking, not return
 * E_INACTIVE into the caller's back-off and re-attach path. */
static void test_idle_wait_is_not_inactive(void)
{
    pthread_t thread;
    timpani_evt_t handle;
    struct timpani_evt_id id;
    uint64_t payload = 0x5eed;

    reset_evt_object(11);
    CHECK(timpani_evt_shm_pin(g_evt_shm, 2, "idletask") == 0);
    CHECK(timpani_evt_shm_activate(g_evt_shm, 2, 1000, 0, 1, 1) == 0);
    CHECK(pthread_create(&thread, NULL, idle_wait_thread, NULL) == 0);
    CHECK(wait_for_atomic(&g_idle_started) == 0);
    /* Longer than two recheck periods (100 ms each): the old behaviour
     * surfaced the timeout as E_INACTIVE and ended the wait. */
    usleep(300000);
    CHECK(atomic_load(&g_idle_finished) == 0);
    handle = timpani_evt_open("idletask");
    CHECK((int)handle >= 0);
    CHECK(timpani_evt_post(handle, 0, &payload, sizeof payload, &id) == 0);
    CHECK(join_thread_bounded(thread) == 0);
    CHECK(g_idle_wait_rc == 0);
    CHECK(g_idle_done_rc == 0);
}

/* The explicit non-RT init is the refresh boundary: after the 009
 * object is replaced underneath the process, the probe must re-attach
 * and see the new pipeline membership instead of the retired mapping. */
static void test_replaced_data_object_rebinds_probe(void)
{
    struct timpani_data_shm* fresh;
    struct timpani_evt_event event;
    struct timpani_evt_id id;
    struct ttsched_snapshot snap;
    timpani_evt_t handle;
    uint64_t payload = 7;
    int fresh_fd;

    CHECK(prctl(PR_SET_NAME, "ordinary", 0, 0, 0) == 0);
    g_data_shm->header.n_pipeline_tasks = 3;
    CHECK(ttsched_shm_read(g_tt_shm, "ordinary", &snap) && snap.valid);
    reset_evt_object(12);
    CHECK(timpani_evt_shm_pin(g_evt_shm, 3, "ordinary") == 0);
    CHECK(timpani_evt_shm_activate(g_evt_shm, 3, 1000, 0, 1, 1) == 0);

    fresh_fd = shm_open(TIMPANI_DATA_NAME, O_CREAT | O_EXCL | O_RDWR, 0660);
    CHECK(fresh_fd >= 0);
    CHECK(ftruncate(fresh_fd, sizeof(struct timpani_data_shm)) == 0);
    fresh = mmap(NULL, sizeof(*fresh), PROT_READ | PROT_WRITE, MAP_SHARED,
                 fresh_fd, 0);
    CHECK(fresh != MAP_FAILED);
    memcpy(fresh, g_data_shm, sizeof(*fresh));
    fresh->header.n_pipeline_tasks = 3; /* outside: no binding */
    CHECK(fresh->header.magic == TIMPANI_DATA_MAGIC);
    CHECK(fresh->header.schedule_generation == snap.generation);

    timpani_evt_init(); /* probe attaches to this object */
    handle = timpani_evt_open("ordinary");
    CHECK((int)handle >= 0);
    CHECK(timpani_evt_post(handle, 0, &payload, sizeof payload, &id) == 0);
    CHECK(timpani_evt_wait(&event) == 0);
    CHECK(timpani_evt_done(TIMPANI_EVT_COMPLETED) == 0);

    /* Daemon restart: the replacement object moves this task into the
     * pipeline. The next explicit init must observe the new binding. */
    CHECK(shm_unlink(TIMPANI_DATA_NAME) == 0);
    munmap(fresh, sizeof(*fresh));
    close(fresh_fd);
    fresh_fd = shm_open(TIMPANI_DATA_NAME, O_CREAT | O_EXCL | O_RDWR, 0660);
    CHECK(fresh_fd >= 0);
    CHECK(ftruncate(fresh_fd, sizeof(struct timpani_data_shm)) == 0);
    fresh = mmap(NULL, sizeof(*fresh), PROT_READ | PROT_WRITE, MAP_SHARED,
                 fresh_fd, 0);
    CHECK(fresh != MAP_FAILED);
    memcpy(fresh, g_data_shm, sizeof(*fresh));
    fresh->header.n_pipeline_tasks = 4; /* inside: Data binding */
    fresh->header.instance_id += 1;
    CHECK(fresh->header.schedule_generation == snap.generation);

    timpani_evt_init();
    CHECK(timpani_evt_post(handle, 0, &payload, sizeof payload, &id) == 0);
    CHECK(timpani_evt_wait(&event) == TIMPANI_EVT_E_STATE);

    munmap(fresh, sizeof(*fresh));
    close(fresh_fd);
    CHECK(shm_unlink(TIMPANI_DATA_NAME) == 0);
}

static void test_protocol_exclusion(void)
{
    struct timpani_evt_event event;
    uint32_t publishing;
    uint16_t model;

    g_data_shm->pipeline[0].ready_state = TIMPANI_DATA_SOURCE_STATE_FREE;
    CHECK(prctl(PR_SET_NAME, "source", 0, 0, 0) == 0);
    ttsched_init();
    CHECK(ttsched_data_metadata(&model, NULL) == 0);

    shm_unlink(TIMPANI_EVT_SHM_PATH);
    g_evt_fd = shm_open(TIMPANI_EVT_SHM_PATH, O_CREAT | O_EXCL | O_RDWR, 0660);
    CHECK(g_evt_fd >= 0);
    CHECK(ftruncate(g_evt_fd, sizeof(struct timpani_evt_shm)) == 0);
    g_evt_shm = mmap(NULL, sizeof(*g_evt_shm), PROT_READ | PROT_WRITE,
                     MAP_SHARED, g_evt_fd, 0);
    CHECK(g_evt_shm != MAP_FAILED);
    ttsched_init();
    CHECK(ttsched_data_metadata(&model, NULL) == 0);
    CHECK(timpani_evt_shm_format(g_evt_shm, 1) == 0);
    CHECK(timpani_evt_shm_pin(g_evt_shm, 0, "eventonly") == 0);
    CHECK(timpani_evt_shm_activate(g_evt_shm, 0, 1000, 0, 1, 1) == 0);

    CHECK(timpani_evt_shm_pin(g_evt_shm, 1, "source") == 0);
    CHECK(timpani_evt_shm_activate(g_evt_shm, 1, 1000, 0, 1, 1) == 0);
    CHECK(ttsched_wait_next_period_until(monotonic_ns_test() + 100000000ULL) ==
          -1);
    CHECK(errno == EEXIST);
    publishing = ttsched_shm_begin_publish(g_tt_shm);
    timpani_evt_init();
    CHECK(ttsched_shm_end_publish(g_tt_shm, publishing) == 4U);
    __atomic_store_n(&g_data_shm->header.schedule_generation, 4ULL,
                     __ATOMIC_RELEASE);
    CHECK(timpani_evt_wait(&event) == TIMPANI_EVT_E_STATE);

    ttsched_init();
    CHECK(ttsched_data_metadata(&model, NULL) == -1);
    CHECK(errno == EEXIST);
    CHECK(ttsched_release_source("source", 0) == -1);
    CHECK(errno == EEXIST);
}

static void test_later_task_reuses_retained_protocol_probe(void)
{
    struct timpani_evt_event event;
    uint32_t generation;
    uint32_t publishing;

    reset_evt_object(2);
    CHECK(timpani_evt_shm_pin(g_evt_shm, 0, "eventonly") == 0);
    CHECK(timpani_evt_shm_activate(g_evt_shm, 0, 1000, 0, 1, 1) == 0);
    CHECK(timpani_evt_shm_pin(g_evt_shm, 1, "source") == 0);
    CHECK(timpani_evt_shm_activate(g_evt_shm, 1, 1000, 0, 1, 1) == 0);

    CHECK(prctl(PR_SET_NAME, "eventonly", 0, 0, 0) == 0);
    timpani_evt_init();

    publishing = ttsched_shm_begin_publish(g_tt_shm);
    ttsched_shm_store_name(g_tt_shm, 3, "eventonly");
    generation = ttsched_shm_end_publish(g_tt_shm, publishing);
    g_data_shm->pipeline[3].workload_id_hash = 0x7711;
    g_data_shm->pipeline[3].task_id_hash = 0x7004;
    g_data_shm->pipeline[3].required_mask = 0U;
    g_data_shm->pipeline[3].num_out_edges = 1U;
    g_data_shm->pipeline[3].execution_model = TIMPANI_DATA_EXEC_TT;
    g_data_shm->pipeline[3].ready_state = 0ULL;
    g_data_shm->pipeline[3].dispatch_counter = 0U;
    g_data_shm->header.n_pipeline_tasks = 4;
    g_data_shm->header.schedule_generation = generation;
    g_data_shm->header.publication_generation = generation;
    CHECK(timpani_evt_wait(&event) == TIMPANI_EVT_E_STATE);

    publishing = ttsched_shm_begin_publish(g_tt_shm);
    ttsched_shm_store_name(g_tt_shm, 3, "ordinary");
    generation = ttsched_shm_end_publish(g_tt_shm, publishing);
    g_data_shm->header.n_pipeline_tasks = 3;
    g_data_shm->header.schedule_generation = generation;
    g_data_shm->header.publication_generation = generation;
}

static void* role_promotion_thread(void* argument)
{
    struct role_promotion_context* ctx = argument;

    CHECK(prctl(PR_SET_NAME, "ordinary", 0, 0, 0) == 0);
    ttsched_init();
    atomic_store(&ctx->initialized, 1);
    CHECK(wait_for_atomic(&ctx->zero_hash_start) == 0);
    ctx->zero_hash_result = ttsched_data_metadata(&ctx->model, NULL);
    ctx->zero_hash_error = errno;
    atomic_store(&ctx->zero_hash_done, 1);
    CHECK(wait_for_atomic(&ctx->member_start) == 0);
    ctx->member_result = ttsched_data_metadata(&ctx->model, NULL);
    ctx->member_error = errno;
    return NULL;
}

static void test_role_promotion_after_ordinary_classification(void)
{
    struct role_promotion_context ctx = {0};
    uint32_t generation;
    uint32_t publishing;
    pthread_t thread;

    g_data_shm->header.n_pipeline_tasks = 3;
    g_data_shm->header.schedule_generation =
        __atomic_load_n(&g_tt_shm->generation, __ATOMIC_ACQUIRE);
    g_data_shm->header.publication_generation =
        __atomic_load_n(&g_tt_shm->generation, __ATOMIC_ACQUIRE);
    g_data_shm->pipeline[3].workload_id_hash = 0ULL;
    g_data_shm->pipeline[3].task_id_hash = 0ULL;
    g_data_shm->pipeline[3].ready_state = 0ULL;
    g_data_shm->pipeline[3].dispatch_counter = 0U;
    __atomic_store_n(&g_data_shm->header.magic, TIMPANI_DATA_MAGIC,
                     __ATOMIC_RELEASE);

    CHECK(pthread_create(&thread, NULL, role_promotion_thread, &ctx) == 0);
    CHECK(wait_for_atomic(&ctx.initialized) == 0);
    publishing = ttsched_shm_begin_publish(g_tt_shm);
    generation = ttsched_shm_end_publish(g_tt_shm, publishing);
    g_data_shm->header.n_pipeline_tasks = 4;
    g_data_shm->header.schedule_generation = generation;
    g_data_shm->header.publication_generation = generation;
    atomic_store(&ctx.zero_hash_start, 1);
    CHECK(wait_for_atomic(&ctx.zero_hash_done) == 0);
    CHECK(ctx.zero_hash_result == -1 && ctx.zero_hash_error == ENOENT);

    publishing = ttsched_shm_begin_publish(g_tt_shm);
    generation = ttsched_shm_end_publish(g_tt_shm, publishing);
    g_data_shm->pipeline[3].workload_id_hash = 0x7711;
    g_data_shm->pipeline[3].task_id_hash = 0x7004;
    g_data_shm->pipeline[3].required_mask = 0U;
    g_data_shm->pipeline[3].num_out_edges = 1U;
    g_data_shm->pipeline[3].execution_model = TIMPANI_DATA_EXEC_TT;
    g_data_shm->header.schedule_generation = generation;
    g_data_shm->header.publication_generation = generation;
    atomic_store(&ctx.member_start, 1);
    CHECK(join_thread_bounded(thread) == 0);
    CHECK(ctx.member_result == 0);
    CHECK(ctx.model == TIMPANI_DATA_EXEC_TT);
}

static void test_role_reclassification(void)
{
    struct tt_context ctx = {.result = -999};
    uint32_t publishing;
    pthread_t thread;

    g_data_shm->header.n_pipeline_tasks = 4;
    g_data_shm->header.publication_guard = 0U;
    g_data_shm->header.schedule_generation =
        __atomic_load_n(&g_tt_shm->generation, __ATOMIC_ACQUIRE);
    g_data_shm->header.publication_generation =
        __atomic_load_n(&g_tt_shm->generation, __ATOMIC_ACQUIRE);
    g_data_shm->pipeline[3].execution_model = TIMPANI_DATA_EXEC_TT;
    g_data_shm->pipeline[3].num_out_edges = 1;
    g_data_shm->pipeline[3].required_mask = 0;
    g_data_shm->pipeline[3].out_edges[0].dst_slot_idx = 1;
    g_data_shm->pipeline[3].out_edges[0].bit_idx = 0;
    g_data_shm->pipeline[3].ready_state = TIMPANI_DATA_SOURCE_STATE_FREE;
    CHECK(pthread_create(&thread, NULL, retrying_tt_thread, &ctx) == 0);
    CHECK(wait_for_atomic(&ctx.snapshot_ready) == 0);
    publishing = ttsched_shm_begin_publish(g_tt_shm);
    g_data_shm->header.n_pipeline_tasks = 4;
    g_data_shm->header.publication_guard = TIMPANI_DATA_PUB_WRITER_PENDING;
    g_data_shm->header.schedule_generation = 6;
    g_data_shm->header.publication_generation = 6;
    g_data_shm->pipeline[3].execution_model = TIMPANI_DATA_EXEC_TT;
    g_data_shm->pipeline[3].num_out_edges = 1;
    g_data_shm->pipeline[3].required_mask = 0;
    g_data_shm->pipeline[3].out_edges[0].dst_slot_idx = 1;
    g_data_shm->pipeline[3].out_edges[0].bit_idx = 0;
    g_data_shm->pipeline[3].ready_state =
        timpani_data_source_word(1, TIMPANI_DATA_SOURCE_STATE_FREE);
    CHECK(ttsched_shm_end_publish(g_tt_shm, publishing) == 6U);
    CHECK(ttsched_shm_publish_release(g_tt_shm, 3, 444444444ULL) == 4U);
    CHECK(syscall(SYS_futex, (uint32_t*)&g_tt_shm->tasks[3].counter, FUTEX_WAKE,
                  1, NULL, NULL, 0) >= 0);
    CHECK(wait_for_atomic(&ctx.error_seen) == 0);
    CHECK(ctx.error_number == EAGAIN);

    g_data_shm->header.publication_guard = 0U;
    g_data_shm->pipeline[3].ready_state =
        timpani_data_source_word(3, TIMPANI_DATA_SOURCE_STATE_PUBLISHED);
    atomic_store(&ctx.continue_wait, 1);
    CHECK(join_thread_bounded(thread) == 0);
    CHECK(ctx.result == 0);
}

static void invalidate_pair_after_source_cas(void* context)
{
    (void)context;
    __atomic_store_n(&g_data_shm->header.schedule_generation, 0ULL,
                     __ATOMIC_RELEASE);
}

static void pend_commit_after_cas(void* context)
{
    (void)context;
    __atomic_fetch_or(&g_data_shm->header.publication_guard,
                      TIMPANI_DATA_PUB_WRITER_PENDING, __ATOMIC_RELEASE);
}

static void* pending_held_guard_adapter_thread(void* argument)
{
    struct consumer_context* ctx = argument;
    uint32_t token = UINT32_MAX;

    CHECK(prctl(PR_SET_NAME, "source", 0, 0, 0) == 0);
    ttsched_init();

    ttsched_test_set_source_after_cas_hook(pend_commit_after_cas, NULL);
    CHECK(ttsched_release_source("source", 0) == 0);
    ttsched_test_set_source_after_cas_hook(NULL, NULL);
    CHECK((g_data_shm->header.publication_guard &
           TIMPANI_DATA_PUB_WRITER_PENDING) != 0U);
    __atomic_fetch_and(&g_data_shm->header.publication_guard,
                       ~TIMPANI_DATA_PUB_WRITER_PENDING, __ATOMIC_RELEASE);

    ttsched_test_set_claim_after_cas_hook(pend_commit_after_cas, NULL);
    CHECK(ttsched_current_job_token(&token) == 0);
    ttsched_test_set_claim_after_cas_hook(NULL, NULL);
    CHECK(token == 0U);
    CHECK((g_data_shm->header.publication_guard &
           TIMPANI_DATA_PUB_WRITER_PENDING) != 0U);
    __atomic_fetch_and(&g_data_shm->header.publication_guard,
                       ~TIMPANI_DATA_PUB_WRITER_PENDING, __ATOMIC_RELEASE);

    ttsched_test_set_fanout_before_mutation_hook(pend_commit_after_cas, NULL);
    CHECK(ttsched_signal_ready(0) == 0);
    ttsched_test_set_fanout_before_mutation_hook(NULL, NULL);
    CHECK((g_data_shm->header.publication_guard &
           TIMPANI_DATA_PUB_WRITER_PENDING) != 0U);
    __atomic_fetch_and(&g_data_shm->header.publication_guard,
                       ~TIMPANI_DATA_PUB_WRITER_PENDING, __ATOMIC_RELEASE);

    ctx->result = 0;
    return NULL;
}

static void activate_named_target_before_commit(void* context)
{
    (void)context;
    __atomic_store_n(
        &g_data_shm->pipeline[0].ready_state,
        timpani_data_source_word(0U, TIMPANI_DATA_SOURCE_STATE_PUBLISHED),
        __ATOMIC_RELEASE);
}

static void* concurrent_named_target_adapter_thread(void* argument)
{
    struct consumer_context* ctx = argument;

    CHECK(prctl(PR_SET_NAME, "concurrent_adapter", 0, 0, 0) == 0);
    ttsched_init();
#ifdef TIMPANI_TEST_HOOKS
    ttsched_test_set_before_commit_enter_hook(
        activate_named_target_before_commit, NULL);
#endif
    ctx->result = ttsched_release_source("source", 0);
    ctx->error_number = errno;
#ifdef TIMPANI_TEST_HOOKS
    ttsched_test_set_before_commit_enter_hook(NULL, NULL);
#endif
    return NULL;
}

static void test_named_target_rechecks_after_guard(void)
{
#ifdef TIMPANI_TEST_HOOKS
    struct consumer_context ctx = {.result = -999};
    pthread_t thread;

    g_data_shm->pipeline[0].ready_state = TIMPANI_DATA_SOURCE_STATE_FREE;
    CHECK(pthread_create(&thread, NULL, concurrent_named_target_adapter_thread,
                         &ctx) == 0);
    CHECK(join_thread_bounded(thread) == 0);
    CHECK(ctx.result == -1 && ctx.error_number == ENOTSUP);
    CHECK(timpani_data_source_state(g_data_shm->pipeline[0].ready_state) ==
          TIMPANI_DATA_SOURCE_STATE_PUBLISHED);
    g_data_shm->pipeline[0].ready_state = TIMPANI_DATA_SOURCE_STATE_FREE;
#endif
}

static void test_release_authorization_commit_and_liveness(void)
{
    struct consumer_context provisional = {.result = -999};
    struct consumer_context post_cas = {.result = -999};
    struct consumer_context pending_only = {.result = -999};
    pthread_t provisional_thread;
    pthread_t post_cas_thread;
    pthread_t pending_only_thread;

    g_data_shm->pipeline[0].ready_state = TIMPANI_DATA_SOURCE_STATE_FREE;
    CHECK(pthread_create(&provisional_thread, NULL, provisional_adapter_thread,
                         &provisional) == 0);
    CHECK(join_thread_bounded(provisional_thread) == 0);
    CHECK(provisional.result == -1);
    CHECK(provisional.error_number == ENOTSUP);

    g_data_shm->pipeline[0].ready_state = TIMPANI_DATA_SOURCE_STATE_FREE;
    CHECK(pthread_create(&post_cas_thread, NULL, post_cas_adapter_thread,
                         &post_cas) == 0);
    CHECK(join_thread_bounded(post_cas_thread) == 0);
    CHECK(post_cas.result == -1);
    CHECK(post_cas.error_number == ESTALE);

    g_data_shm->header.publication_guard = 0U;
    g_data_shm->pipeline[0].ready_state = TIMPANI_DATA_SOURCE_STATE_FREE;
    g_data_shm->pipeline[1].ready_state = 0ULL;
    g_data_shm->pipeline[1].dispatch_counter = 0U;
    CHECK(pthread_create(&pending_only_thread, NULL,
                         pending_held_guard_adapter_thread,
                         &pending_only) == 0);
    CHECK(join_thread_bounded(pending_only_thread) == 0);
    CHECK(pending_only.result == 0);
    CHECK(timpani_data_source_state(g_data_shm->pipeline[0].ready_state) ==
          TIMPANI_DATA_SOURCE_STATE_FREE);
    CHECK(timpani_data_ready_sequence(g_data_shm->pipeline[0].ready_state) ==
          0U);
    CHECK(timpani_data_ready_sequence(g_data_shm->pipeline[1].ready_state) ==
          1U);
    CHECK(g_data_shm->pipeline[1].dispatch_counter == 1U);

    g_data_shm->pipeline[1].ready_state = 0ULL;
    g_data_shm->pipeline[1].dispatch_counter = 0U;
}

static void test_read_only_lazy_release(void)
{
    struct consumer_context adapter = {.result = -999};
    pthread_t thread;

    g_data_shm->pipeline[0].ready_state = TIMPANI_DATA_SOURCE_STATE_FREE;
    CHECK(fchmod(g_data_fd, 0440) == 0);
    CHECK(pthread_create(&thread, NULL, read_only_adapter_thread, &adapter) ==
          0);
    CHECK(join_thread_bounded(thread) == 0);
    CHECK(adapter.result == -1);
    CHECK(adapter.error_number == EACCES);
    CHECK(fchmod(g_data_fd, 0660) == 0);
}

static void test_concurrent_fanout_preserves_dispatch(void)
{
    struct signal_context winner = {.result = -999, .use_hook = 1};
    struct signal_context loser = {.result = -999};
    pthread_t winner_thread;
    pthread_t loser_thread;
    uint32_t token;

    CHECK(prctl(PR_SET_NAME, "source", 0, 0, 0) == 0);
    ttsched_init();
    g_data_shm->pipeline[0].ready_state = TIMPANI_DATA_SOURCE_STATE_FREE;
    g_data_shm->pipeline[1].ready_state = 0ULL;
    g_data_shm->pipeline[1].dispatch_counter = 0U;
    CHECK(pthread_create(&winner_thread, NULL, signal_source_thread, &winner) ==
          0);
    CHECK(pthread_create(&loser_thread, NULL, signal_source_thread, &loser) ==
          0);
    CHECK(wait_for_atomic(&winner.initialized) == 0);
    CHECK(wait_for_atomic(&loser.initialized) == 0);
    CHECK(ttsched_release_source("source", 0) == 0);
    CHECK(ttsched_current_job_token(&token) == 0);
    CHECK(token == 0U);
    atomic_store(&winner.start, 1);
    CHECK(wait_for_atomic(&winner.winner_paused) == 0);
    atomic_store(&loser.start, 1);
    CHECK(join_thread_bounded(loser_thread) == 0);
    CHECK(loser.result == 0);
    CHECK(timpani_data_ld32(&g_data_shm->pipeline[1].dispatch_counter) == 1U);
    atomic_store(&winner.allow_winner, 1);
    CHECK(join_thread_bounded(winner_thread) == 0);
    CHECK(winner.result == 0);
    CHECK(timpani_data_ld32(&g_data_shm->pipeline[1].dispatch_counter) == 1U);
}

/* A duplicate fan-out that converges on sequence job_token+1 must not
 * complete ALL from, and must not overwrite, the next cycle's ready
 * bits observed mid-mutation. */
static void test_fanout_convergence_next_cycle(void)
{
    struct signal_context staller = {.result = -999, .use_hook = 2};
    const uint64_t next_cycle_ready =
        ((uint64_t)1 << TIMPANI_DATA_READY_SEQUENCE_SHIFT) |
        TIMPANI_DATA_SLOT_ACTIVATED | 1U;
    pthread_t staller_thread;
    uint32_t token;

    g_data_shm->pipeline[0].ready_state = TIMPANI_DATA_SOURCE_STATE_FREE;
    CHECK(prctl(PR_SET_NAME, "source", 0, 0, 0) == 0);
    ttsched_init();
    g_data_shm->pipeline[1].ready_state = 0ULL;
    g_data_shm->pipeline[1].dispatch_counter = 0U;
    CHECK(pthread_create(&staller_thread, NULL, signal_source_thread,
                         &staller) == 0);
    CHECK(wait_for_atomic(&staller.initialized) == 0);
    CHECK(ttsched_release_source("source", 0) == 0);
    CHECK(ttsched_current_job_token(&token) == 0);
    atomic_store(&staller.start, 1);
    CHECK(wait_for_atomic(&staller.winner_paused) == 0);
    /* Another identical call completes token 0 and publishes dispatch. */
    CHECK(ttsched_signal_ready(0) == 0);
    CHECK(timpani_data_ld32(&g_data_shm->pipeline[1].dispatch_counter) == 1U);
    /* The next cycle signals the destination while the stalled caller
     * has observed (and must not use) sequence job_token+1. */
    timpani_data_st64(&g_data_shm->pipeline[1].ready_state, next_cycle_ready);
    atomic_store(&staller.allow_winner, 1);
    CHECK(join_thread_bounded(staller_thread) == 0);
    CHECK(staller.result == 0);
    CHECK(timpani_data_ld64(&g_data_shm->pipeline[1].ready_state) ==
          next_cycle_ready);
    CHECK(timpani_data_ld32(&g_data_shm->pipeline[1].dispatch_counter) == 1U);
}

/* With a quiescent pipeline the duplicate call is the only writer, so
 * its idempotent convergence must leave the destination state and every
 * dispatch counter unchanged (zero-mutation contract). */
static void test_duplicate_signal_zero_mutation(void)
{
    uint64_t ready_before;
    uint32_t token;
    int rc;

    g_data_shm->pipeline[0].ready_state = TIMPANI_DATA_SOURCE_STATE_FREE;
    CHECK(prctl(PR_SET_NAME, "source", 0, 0, 0) == 0);
    ttsched_init();
    g_data_shm->pipeline[1].ready_state = 0ULL;
    g_data_shm->pipeline[1].dispatch_counter = 0U;
    CHECK(ttsched_release_source("source", 0) == 0);
    CHECK(ttsched_current_job_token(&token) == 0);
    CHECK(ttsched_signal_ready(token) == 0);
    CHECK(timpani_data_ld32(&g_data_shm->pipeline[1].dispatch_counter) == 1U);
    ready_before = timpani_data_ld64(&g_data_shm->pipeline[1].ready_state);
    rc = ttsched_signal_ready(token);
    CHECK(rc == 0 || errno == EALREADY || errno == ESTALE);
    CHECK(timpani_data_ld64(&g_data_shm->pipeline[1].ready_state) ==
          ready_before);
    CHECK(timpani_data_ld32(&g_data_shm->pipeline[1].dispatch_counter) == 1U);
    CHECK(timpani_data_source_state(
              timpani_data_ld64(&g_data_shm->pipeline[0].ready_state)) ==
          TIMPANI_DATA_SOURCE_STATE_FREE);
}

static void test_source_authorization(void)
{
    struct consumer_context authorized = {.result = -999};
    struct consumer_context late_adapter = {.result = -999};
    pthread_t authorized_thread;
    pthread_t late_thread;

    g_data_shm->pipeline[0].ready_state =
        timpani_data_source_word(0, TIMPANI_DATA_SOURCE_STATE_FREE);
    __atomic_store_n(&g_data_shm->header.magic, 0U, __ATOMIC_RELEASE);
    atomic_store(&g_adapter_publish, 0);
    CHECK(pthread_create(&authorized_thread, NULL, authorized_adapter_thread,
                         &authorized) == 0);
    CHECK(wait_for_atomic(&authorized.initialized) == 0);
    __atomic_store_n(&g_data_shm->header.magic, TIMPANI_DATA_MAGIC,
                     __ATOMIC_RELEASE);
    atomic_store(&g_adapter_publish, 1);
    CHECK(pthread_join(authorized_thread, NULL) == 0);
    CHECK(authorized.result == 0);
    g_data_shm->pipeline[0].ready_state =
        timpani_data_source_word(1, TIMPANI_DATA_SOURCE_STATE_FREE);
    CHECK(pthread_create(&late_thread, NULL, late_adapter_thread,
                         &late_adapter) == 0);
    CHECK(pthread_join(late_thread, NULL) == 0);
    CHECK(late_adapter.result == -1);
    CHECK(late_adapter.error_number == ENOTSUP);
}

static void recreate_data_object(void)
{
    uint32_t generation =
        __atomic_load_n(&g_tt_shm->generation, __ATOMIC_ACQUIRE);
    void* addr;
    int fd;

    fd = shm_open(TIMPANI_DATA_NAME, O_CREAT | O_EXCL | O_RDWR, 0660);
    CHECK(fd >= 0);
    CHECK(ftruncate(fd, sizeof(*g_data_shm)) == 0);
    addr = mmap(NULL, sizeof(*g_data_shm), PROT_READ | PROT_WRITE, MAP_SHARED,
                fd, 0);
    CHECK(addr != MAP_FAILED);
    munmap(g_data_shm, sizeof(*g_data_shm));
    g_data_shm = (struct timpani_data_shm*)addr;
    g_data_fd = fd;
    memset(g_data_shm, 0, sizeof(*g_data_shm));
    g_data_shm->header.abi_version = TIMPANI_DATA_ABI_VERSION;
    g_data_shm->header.abi_size = sizeof(*g_data_shm);
    g_data_shm->header.instance_id = 1;
    g_data_shm->header.schedule_generation = generation;
    g_data_shm->header.publication_generation = generation;
    g_data_shm->header.n_pipeline_tasks = 3;
    g_data_shm->header.max_pipeline_tasks = TIMPANI_DATA_MAX_TASKS;
    g_data_shm->pipeline[0].workload_id_hash = 0x7711;
    g_data_shm->pipeline[0].task_id_hash = 0x7001;
    g_data_shm->pipeline[1].workload_id_hash = 0x7711;
    g_data_shm->pipeline[1].task_id_hash = 0x7002;
    g_data_shm->pipeline[2].workload_id_hash = 0x7711;
    g_data_shm->pipeline[2].task_id_hash = 0x7003;
    g_data_shm->pipeline[3].workload_id_hash = 0x7711;
    g_data_shm->pipeline[3].task_id_hash = 0x7004;
    g_data_shm->pipeline[0].execution_model = TIMPANI_DATA_EXEC_CBS;
    g_data_shm->pipeline[0].num_out_edges = 1;
    g_data_shm->pipeline[0].out_edges[0].dst_slot_idx = 1;
    g_data_shm->pipeline[0].out_edges[0].bit_idx = 0;
    g_data_shm->pipeline[1].required_mask = 1U;
    g_data_shm->pipeline[1].execution_model = TIMPANI_DATA_EXEC_CBS;
    g_data_shm->pipeline[1].num_out_edges = 1;
    g_data_shm->pipeline[1].out_edges[0].dst_slot_idx = 2;
    g_data_shm->pipeline[1].out_edges[0].bit_idx = 0;
    g_data_shm->pipeline[2].required_mask = 1U;
    g_data_shm->pipeline[2].execution_model = TIMPANI_DATA_EXEC_TT;
    __atomic_store_n(&g_data_shm->header.magic, TIMPANI_DATA_MAGIC,
                     __ATOMIC_RELEASE);
}

static void test_pending_admission_returns_eagain(void)
{
    __atomic_fetch_or(&g_data_shm->header.publication_guard,
                      TIMPANI_DATA_PUB_WRITER_PENDING, __ATOMIC_RELEASE);
    CHECK(ttsched_release_source("sink", 7) == -1);
    CHECK(errno == EAGAIN);
    __atomic_fetch_and(&g_data_shm->header.publication_guard,
                       ~TIMPANI_DATA_PUB_WRITER_PENDING, __ATOMIC_RELEASE);
    CHECK(ttsched_release_source("sink", 7) == -1);
    CHECK(errno != EAGAIN);
}

#ifdef TIMPANI_TEST_HOOKS
static void set_writer_pending_before_commit(void* context)
{
    (void)context;
    __atomic_fetch_or(&g_data_shm->header.publication_guard,
                      TIMPANI_DATA_PUB_WRITER_PENDING, __ATOMIC_RELEASE);
}
#endif

static void test_pending_admission_race_returns_eagain(void)
{
#ifdef TIMPANI_TEST_HOOKS
    uint32_t token;

    CHECK(prctl(PR_SET_NAME, "source", 0, 0, 0) == 0);
    g_data_shm->pipeline[0].ready_state = TIMPANI_DATA_SOURCE_STATE_FREE;
    g_data_shm->header.publication_guard = 0U;
    ttsched_init();

    ttsched_test_set_before_commit_enter_hook(set_writer_pending_before_commit,
                                              NULL);
    CHECK(ttsched_release_source("source", 0) == -1);
    CHECK(errno == EAGAIN);
    ttsched_test_set_before_commit_enter_hook(NULL, NULL);
    CHECK((g_data_shm->header.publication_guard &
           TIMPANI_DATA_PUB_ACTIVE_MASK) == 0U);
    __atomic_fetch_and(&g_data_shm->header.publication_guard,
                       ~TIMPANI_DATA_PUB_WRITER_PENDING, __ATOMIC_RELEASE);

    g_data_shm->pipeline[0].ready_state =
        timpani_data_source_word(0U, TIMPANI_DATA_SOURCE_STATE_PUBLISHED);
    ttsched_test_set_before_commit_enter_hook(set_writer_pending_before_commit,
                                              NULL);
    CHECK(ttsched_current_job_token(&token) == -1);
    CHECK(errno == EAGAIN);
    ttsched_test_set_before_commit_enter_hook(NULL, NULL);
    CHECK((g_data_shm->header.publication_guard &
           TIMPANI_DATA_PUB_ACTIVE_MASK) == 0U);
    __atomic_fetch_and(&g_data_shm->header.publication_guard,
                       ~TIMPANI_DATA_PUB_WRITER_PENDING, __ATOMIC_RELEASE);
    g_data_shm->pipeline[0].ready_state = TIMPANI_DATA_SOURCE_STATE_FREE;
#endif
}

#ifdef TIMPANI_TEST_HOOKS
static void kick_pair_before_counter(void* context)
{
    (void)context;
    __atomic_store_n(&g_data_shm->header.magic, 0U, __ATOMIC_RELEASE);
    __atomic_store_n(&g_data_shm->header.schedule_generation, 0ULL,
                     __ATOMIC_RELEASE);
    __atomic_fetch_add(&g_data_shm->pipeline[1].dispatch_counter, 2U,
                       __ATOMIC_RELEASE);
}

static void* retire_kick_waiter(void* argument)
{
    struct consumer_context* ctx = argument;
    uint32_t token = UINT32_MAX;

    CHECK(prctl(PR_SET_NAME, "fusion", 0, 0, 0) == 0);
    ttsched_init();
    atomic_store(&ctx->initialized, 1);
    ttsched_test_set_wait_before_counter_hook(kick_pair_before_counter, NULL);
    ctx->result = ttsched_wait_data(&token);
    ctx->error_number = errno;
    return NULL;
}

static void* retire_kick_waiter_until(void* argument)
{
    struct consumer_context* ctx = argument;
    uint32_t token = UINT32_MAX;

    CHECK(prctl(PR_SET_NAME, "fusion", 0, 0, 0) == 0);
    ttsched_init();
    atomic_store(&ctx->initialized, 1);
    ttsched_test_set_wait_before_counter_hook(kick_pair_before_counter, NULL);
    ctx->result =
        ttsched_wait_data_until(&token, monotonic_ns_test() + 1000000000ULL);
    ctx->error_number = errno;
    return NULL;
}
#endif

static void test_retirement_kick_reports_estale(void)
{
#ifdef TIMPANI_TEST_HOOKS
    struct consumer_context ctx = {
        .name = "fusion", .expected_token = 0, .wait_only = 1, .result = -999};
    struct consumer_context until_ctx = {
        .name = "fusion", .expected_token = 0, .wait_only = 1, .result = -999};
    pthread_t thread;

    recreate_data_object();
    CHECK(pthread_create(&thread, NULL, retire_kick_waiter, &ctx) == 0);
    CHECK(wait_for_atomic(&ctx.initialized) == 0);
    CHECK(join_thread_bounded(thread) == 0);
    CHECK(ctx.result == -1 && ctx.error_number == ESTALE);

    __atomic_store_n(&g_data_shm->pipeline[1].dispatch_counter, 0U,
                     __ATOMIC_RELEASE);
    __atomic_store_n(&g_data_shm->header.schedule_generation,
                     __atomic_load_n(&g_data_shm->header.publication_generation,
                                     __ATOMIC_ACQUIRE),
                     __ATOMIC_RELEASE);
    __atomic_store_n(&g_data_shm->header.magic, TIMPANI_DATA_MAGIC,
                     __ATOMIC_RELEASE);

    CHECK(pthread_create(&thread, NULL, retire_kick_waiter_until, &until_ctx) ==
          0);
    CHECK(wait_for_atomic(&until_ctx.initialized) == 0);
    CHECK(join_thread_bounded(thread) == 0);
    CHECK(until_ctx.result == -1 && until_ctx.error_number == ESTALE);

    __atomic_store_n(&g_data_shm->pipeline[1].dispatch_counter, 0U,
                     __ATOMIC_RELEASE);
    __atomic_store_n(&g_data_shm->header.schedule_generation,
                     __atomic_load_n(&g_data_shm->header.publication_generation,
                                     __ATOMIC_ACQUIRE),
                     __ATOMIC_RELEASE);
    __atomic_store_n(&g_data_shm->header.magic, TIMPANI_DATA_MAGIC,
                     __ATOMIC_RELEASE);
#endif
}

static uint32_t g_mixed_token = UINT32_MAX;
static int g_mixed_errno;

static void* mixed_source_claimer(void* argument)
{
    struct signal_context* s = argument;
    uint32_t token = UINT32_MAX;

    CHECK(prctl(PR_SET_NAME, "fusion", 0, 0, 0) == 0);
    ttsched_init();
    atomic_store(&s->initialized, 1);
    while (!atomic_load(&s->start)) usleep(100);
    s->result = ttsched_current_job_token(&token);
    g_mixed_token = token;
    g_mixed_errno = errno;
    return NULL;
}

/* Losing the pair between a claim CAS (or one fan-out destination CAS)
 * and the following revalidation must report ESTALE: the CAS already
 * committed survives without rollback, but nothing beyond it advances.
 * The whole publication_guard word, not a mask, must end back at zero. */
static void invalidate_pair_now(void* context)
{
    (void)context;
    __atomic_store_n(&g_data_shm->header.magic, 0U, __ATOMIC_RELEASE);
}

static int g_fanout_errno;

static void* claim_invalidation_thread(void* argument)
{
    struct signal_context* s = argument;
    uint32_t token = UINT32_MAX;
    uint32_t probe = UINT32_MAX;

    CHECK(prctl(PR_SET_NAME, "source", 0, 0, 0) == 0);
    ttsched_init();
    (void)ttsched_current_job_token(&probe);
    /* The probe call above attaches while slot 0 is still FREE: an
     * active-generation late attach would be rejected with ENOTSUP. */
    atomic_store(&s->initialized, 1);
    while (!atomic_load(&s->start)) usleep(100);

    ttsched_test_set_claim_after_cas_hook(invalidate_pair_now, NULL);
    s->result = ttsched_current_job_token(&token);
    s->use_hook = errno;
    ttsched_test_set_claim_after_cas_hook(NULL, NULL);
    atomic_store(&s->winner_paused, 1);
    while (!atomic_load(&s->allow_winner)) usleep(100);

    ttsched_test_set_fanout_before_mutation_hook(invalidate_pair_now, NULL);
    s->result = ttsched_signal_ready(0U);
    g_fanout_errno = errno;
    ttsched_test_set_fanout_before_mutation_hook(NULL, NULL);
    return NULL;
}

static void test_claim_and_fanout_invalidation_reports_estale(void)
{
    struct signal_context claimer = {.result = -999, .use_hook = 0};
    const uint64_t claimed_word =
        timpani_data_source_word(0U, TIMPANI_DATA_SOURCE_STATE_CLAIMED);
    pthread_t thread;

    g_data_shm->header.publication_guard = 0U;
    g_data_shm->pipeline[0].ready_state = TIMPANI_DATA_SOURCE_STATE_FREE;
    g_data_shm->pipeline[1].ready_state = 0ULL;
    g_data_shm->pipeline[1].dispatch_counter = 0U;

    CHECK(pthread_create(&thread, NULL, claim_invalidation_thread, &claimer) ==
          0);
    CHECK(wait_for_atomic(&claimer.initialized) == 0);
    g_data_shm->pipeline[0].ready_state =
        timpani_data_source_word(0U, TIMPANI_DATA_SOURCE_STATE_PUBLISHED);
    atomic_store(&claimer.start, 1);
    CHECK(wait_for_atomic(&claimer.winner_paused) == 0);
    if (claimer.result != -1 || claimer.use_hook != ESTALE)
        fprintf(stderr, "claim res=%d errno=%d ", claimer.result,
                claimer.use_hook);
    CHECK(claimer.result == -1);
    CHECK(claimer.use_hook == ESTALE);
    CHECK(timpani_data_ld64(&g_data_shm->pipeline[0].ready_state) ==
          claimed_word);

    __atomic_store_n(&g_data_shm->header.magic, TIMPANI_DATA_MAGIC,
                     __ATOMIC_RELEASE);
    atomic_store(&claimer.allow_winner, 1);
    CHECK(join_thread_bounded(thread) == 0);
    if (claimer.result != -1 || g_fanout_errno != ESTALE)
        fprintf(stderr, "fanout res=%d errno=%d ", claimer.result,
                g_fanout_errno);
    CHECK(claimer.result == -1);
    CHECK(g_fanout_errno == ESTALE);
    /* The invalidation lands after ALL completed for the destination:
     * the sequence advance survives (no rollback in Phase 0) but the
     * dispatch counter never advances and no wake is issued. */
    CHECK(timpani_data_ld64(&g_data_shm->pipeline[1].ready_state) ==
          (((uint64_t)1U << TIMPANI_DATA_READY_SEQUENCE_SHIFT) |
           TIMPANI_DATA_SLOT_ACTIVATED));
    CHECK(g_data_shm->pipeline[1].dispatch_counter == 0U);
    CHECK(timpani_data_ld64(&g_data_shm->pipeline[0].ready_state) ==
          claimed_word);
    CHECK(g_data_shm->header.publication_guard == 0U);

    g_data_shm->pipeline[0].ready_state =
        timpani_data_source_word(0U, TIMPANI_DATA_SOURCE_STATE_FREE);
    g_data_shm->pipeline[1].ready_state = 0ULL;
}

/* EOVERFLOW zero-mutation contract for an L1 destination that is still
 * pending when the next token is signaled, plus retry of the kept
 * token (runs detached: the current thread carries a sticky late-attach
 * flag from the mixed test). */
struct eob_context {
    atomic_int initialized;
    atomic_int allow_retry;
    int release0;
    int claim0;
    int signal0;
    int release1;
    int claim1;
    int signal1;
    int signal1_errno;
    int retry;
    int retry_errno;
};

static void* eob_source_thread(void* arg)
{
    struct eob_context* ctx = (struct eob_context*)arg;
    uint32_t token;

    if (prctl(PR_SET_NAME, "source", 0, 0, 0) != 0) return NULL;
    ttsched_init();
    atomic_store(&ctx->initialized, 1);
    ctx->release0 = ttsched_release_source("source", 0U);
    ctx->claim0 = ttsched_current_job_token(&token);
    if (ctx->claim0 == 0) ctx->signal0 = ttsched_signal_ready(token);
    ctx->release1 = ttsched_release_source("source", 1U);
    ctx->claim1 = ttsched_current_job_token(&token);
    if (ctx->claim1 == 0) {
        ctx->signal1 = ttsched_signal_ready(token);
        if (ctx->signal1 != 0) ctx->signal1_errno = errno;
        while (!atomic_load(&ctx->allow_retry)) {
            struct timespec pause = {.tv_sec = 0, .tv_nsec = 1000000};
            nanosleep(&pause, NULL);
        }
        ctx->retry = ttsched_signal_ready(token);
        if (ctx->retry != 0) ctx->retry_errno = errno;
    }
    return NULL;
}

static void test_eoverflow_retry_keeps_token(void)
{
    struct eob_context ctx = {0};
    const uint64_t pending_word =
        ((uint64_t)1U << TIMPANI_DATA_READY_SEQUENCE_SHIFT) |
        TIMPANI_DATA_SLOT_ACTIVATED;
    pthread_t thread;
    uint32_t publishing;
    uint32_t generation;

    /* Realign the Event table generation with the Data headers so the
     * named source path is pair-valid again after the mixed test. */
    publishing = ttsched_shm_begin_publish(g_tt_shm);
    ttsched_shm_store_name(g_tt_shm, 0, "source");
    generation = ttsched_shm_end_publish(g_tt_shm, publishing);
    __atomic_store_n(&g_data_shm->header.schedule_generation, generation,
                     __ATOMIC_RELEASE);
    __atomic_store_n(&g_data_shm->header.publication_generation, generation,
                     __ATOMIC_RELEASE);

    g_data_shm->header.publication_guard = 0U;
    g_data_shm->header.n_pipeline_tasks = 3;
    g_data_shm->pipeline[0].workload_id_hash = 0x7711;
    g_data_shm->pipeline[0].task_id_hash = 0x7001;
    g_data_shm->pipeline[0].execution_model = TIMPANI_DATA_EXEC_CBS;
    g_data_shm->pipeline[0].required_mask = 0U;
    g_data_shm->pipeline[0].num_out_edges = 1U;
    g_data_shm->pipeline[0].out_edges[0].dst_slot_idx = 2U;
    g_data_shm->pipeline[0].out_edges[0].bit_idx = 0U;
    g_data_shm->pipeline[0].ready_state = 0ULL;
    g_data_shm->pipeline[1].workload_id_hash = 0x7711;
    g_data_shm->pipeline[1].task_id_hash = 0x7002;
    g_data_shm->pipeline[1].ready_state = 0ULL;
    g_data_shm->pipeline[2].workload_id_hash = 0x7711;
    g_data_shm->pipeline[2].task_id_hash = 0x7003;
    g_data_shm->pipeline[2].required_mask = 1U;
    g_data_shm->pipeline[2].execution_model = TIMPANI_DATA_EXEC_TT;
    g_data_shm->pipeline[2].num_out_edges = 0U;
    g_data_shm->pipeline[2].ready_state = 0ULL;
    g_data_shm->pipeline[2].dispatch_counter = 0U;

    CHECK(pthread_create(&thread, NULL, eob_source_thread, &ctx) == 0);
    CHECK(wait_for_atomic(&ctx.initialized) == 0);
    /* The destination is stamped but not dispatched yet: release token 1
     * and let the thread observe the EOVERFLOW. */
    {
        int spins = 0;
        while (!ctx.signal1 && ctx.retry == 0 && spins++ < 500) {
            struct timespec pause = {.tv_sec = 0, .tv_nsec = 2000000};
            nanosleep(&pause, NULL);
        }
    }
    CHECK(ctx.release0 == 0);
    CHECK(ctx.claim0 == 0);
    CHECK(ctx.signal0 == 0);
    CHECK(timpani_data_ld64(&g_data_shm->pipeline[2].ready_state) ==
          pending_word);
    CHECK(g_data_shm->pipeline[2].dispatch_counter == 0U);
    CHECK(ctx.release1 == 0);
    CHECK(ctx.claim1 == 0);
    if (ctx.signal1 == 0 || ctx.signal1_errno != EOVERFLOW)
        fprintf(stderr, "m10 signal1=%d errno=%d ", ctx.signal1,
                ctx.signal1_errno);
    /* Zero mutation on the rejected signal. */
    CHECK(ctx.signal1 == -1);
    CHECK(ctx.signal1_errno == EOVERFLOW);
    CHECK(timpani_data_ld64(&g_data_shm->pipeline[2].ready_state) ==
          pending_word);
    CHECK(g_data_shm->pipeline[2].dispatch_counter == 0U);
    CHECK(timpani_data_ld64(&g_data_shm->pipeline[0].ready_state) ==
          timpani_data_source_word(1U, TIMPANI_DATA_SOURCE_STATE_CLAIMED));

    /* The Timer Master dispatches the pending destination job. */
    __atomic_store_n(&g_data_shm->pipeline[2].dispatch_counter, 1U,
                     __ATOMIC_RELEASE);
    atomic_store(&ctx.allow_retry, 1);
    CHECK(join_thread_bounded(thread) == 0);
    /* Retry of the kept token succeeds. */
    if (ctx.retry != 0) fprintf(stderr, "m10 retry errno=%d ", ctx.retry_errno);
    CHECK(ctx.retry == 0);
    CHECK(timpani_data_ld64(&g_data_shm->pipeline[2].ready_state) ==
          (((uint64_t)2U << TIMPANI_DATA_READY_SEQUENCE_SHIFT) |
           TIMPANI_DATA_SLOT_ACTIVATED));
}

static void test_mixed_index_slot_membership(void)
{
    struct signal_context claimer = {.result = -999};
    struct timpani_data_probe probe = {.slot = -1};
    struct tt_context active_ordinary = {.name = "sink", .result = -999};
    struct tt_context retired_ordinary = {.name = "sink", .result = -999};
    uint16_t model;
    uint32_t publishing;
    uint32_t generation;
    uint32_t ordinary_counter;
    pthread_t active_thread;
    pthread_t retired_thread;
    pthread_t thread;

    CHECK(prctl(PR_SET_NAME, "late_adapter", 0, 0, 0) == 0);
    publishing = ttsched_shm_begin_publish(g_tt_shm);
    ttsched_shm_store_name(g_tt_shm, 0, "sink");
    ttsched_shm_store_name(g_tt_shm, 1, "fusion");
    ttsched_shm_store_name(g_tt_shm, 2, "late2");
    ttsched_shm_store_name(g_tt_shm, 3, "late3");
    generation = ttsched_shm_end_publish(g_tt_shm, publishing);

    __atomic_store_n(&g_data_shm->header.magic, 0U, __ATOMIC_RELEASE);
    memset((void*)g_data_shm->pipeline, 0,
           TIMPANI_DATA_MAX_TASKS * sizeof(struct timpani_data_slot));
    g_data_shm->header.schedule_generation = generation;
    g_data_shm->header.publication_generation = generation;
    g_data_shm->header.n_pipeline_tasks = 2U;
    g_data_shm->header.publication_guard = 0U;
    g_data_shm->pipeline[1].workload_id_hash = 0x9911;
    g_data_shm->pipeline[1].task_id_hash = 0x9001;
    g_data_shm->pipeline[1].num_out_edges = 1U;
    g_data_shm->pipeline[1].out_edges[0].dst_slot_idx = 2U;
    g_data_shm->pipeline[1].out_edges[0].bit_idx = 0U;
    g_data_shm->pipeline[1].execution_model = TIMPANI_DATA_EXEC_TT;
    __atomic_store_n(&g_data_shm->header.magic, TIMPANI_DATA_MAGIC,
                     __ATOMIC_RELEASE);

    CHECK(prctl(PR_SET_NAME, "sink", 0, 0, 0) == 0);
    ttsched_init();
    CHECK(ttsched_release_source("sink", 0) == -1);
    CHECK(errno == ENOENT);
    CHECK(ttsched_data_metadata(&model, NULL) == -1);
    CHECK(errno == ENOENT);
    CHECK(timpani_data_probe_attach(&probe, "sink") == 0);
    CHECK(timpani_data_probe_active(&probe) == 0);
    timpani_data_probe_reset(&probe);

    ordinary_counter =
        __atomic_load_n(&g_tt_shm->tasks[0].counter, __ATOMIC_ACQUIRE);
    CHECK(pthread_create(&active_thread, NULL, ordinary_tt_thread,
                         &active_ordinary) == 0);
    CHECK(wait_for_atomic(&active_ordinary.snapshot_ready) == 0);
    CHECK(ttsched_shm_publish_release(g_tt_shm, 0, 777777777ULL) ==
          ordinary_counter + 1U);
    CHECK(syscall(SYS_futex, (uint32_t*)&g_tt_shm->tasks[0].counter, FUTEX_WAKE,
                  1, NULL, NULL, 0) >= 0);
    CHECK(join_thread_bounded(active_thread) == 0);
    CHECK(active_ordinary.result == 0);

    __atomic_store_n(&g_data_shm->header.magic, 0U, __ATOMIC_RELEASE);
    CHECK(ttsched_release_source("sink", 0) == -1);
    CHECK(errno == ENOENT);
    CHECK(ttsched_data_metadata(&model, NULL) == -1);
    CHECK(errno == ENOENT);

    CHECK(pthread_create(&retired_thread, NULL, ordinary_tt_thread,
                         &retired_ordinary) == 0);
    CHECK(wait_for_atomic(&retired_ordinary.snapshot_ready) == 0);
    CHECK(ttsched_shm_publish_release(g_tt_shm, 0, 777777778ULL) ==
          ordinary_counter + 2U);
    CHECK(syscall(SYS_futex, (uint32_t*)&g_tt_shm->tasks[0].counter, FUTEX_WAKE,
                  1, NULL, NULL, 0) >= 0);
    CHECK(join_thread_bounded(retired_thread) == 0);
    CHECK(retired_ordinary.result == 0);
    __atomic_store_n(&g_data_shm->header.magic, TIMPANI_DATA_MAGIC,
                     __ATOMIC_RELEASE);

    CHECK(pthread_create(&thread, NULL, mixed_source_claimer, &claimer) == 0);
    CHECK(wait_for_atomic(&claimer.initialized) == 0);
    __atomic_store_n(
        &g_data_shm->pipeline[1].ready_state,
        timpani_data_source_word(0U, TIMPANI_DATA_SOURCE_STATE_PUBLISHED),
        __ATOMIC_RELEASE);
    atomic_store(&claimer.start, 1);
    CHECK(join_thread_bounded(thread) == 0);
    if (claimer.result != 0 || g_mixed_token != 0U)
        fprintf(stderr, "mixed claim res=%d errno=%d token=%u ", claimer.result,
                g_mixed_errno, g_mixed_token);
    CHECK(claimer.result == 0 && g_mixed_token == 0U);
}

int main(void)
{
    create_objects();
    test_layout();
    test_preattached_thread_joins_after_first_release();
    test_preattached_poll_during_handover_is_retryable();
    test_source_and_successor();
    test_pending_admission_returns_eagain();
    test_pending_admission_race_returns_eagain();
    test_ordinary_tt_ignores_data();
    test_ordinary_tt_with_hidden_data_header();
    test_pending_tt_source();
    test_invalid_arguments_and_mask();
    test_named_target_rechecks_after_guard();
    test_release_authorization_commit_and_liveness();
    test_read_only_lazy_release();
    test_concurrent_fanout_preserves_dispatch();
    test_fanout_convergence_next_cycle();
    test_duplicate_signal_zero_mutation();
    test_source_authorization();
    test_stale_pair();
    test_ordinary_survives_retired_overlay();
    test_initial_publication_is_retryable();
    test_zero_hash_prepublication_stays_nonmember();
    test_tt_wait_retries_behind_release();
    test_wait_rechecks_pair();
    test_same_generation_role_publication();
    test_invalid_pipeline_pair_fails_closed();
    test_missing_opposite_probe_retry();
    test_protocol_exclusion();
    test_role_reclassification();
    test_role_promotion_after_ordinary_classification();
    test_later_task_reuses_retained_protocol_probe();
    test_missing_data_probe_retry();
    test_idle_wait_is_not_inactive();
    test_replaced_data_object_rebinds_probe();
    test_retirement_kick_reports_estale();
    test_claim_and_fanout_invalidation_reports_estale();
    test_mixed_index_slot_membership();
    test_eoverflow_retry_keeps_token();
    destroy_objects();
    puts("sample-apps 009 protocol tests passed");
    return 0;
}
