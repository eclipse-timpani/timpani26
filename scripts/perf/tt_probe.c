// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

/*
 * tt_probe: TT timing probe of the performance runs.
 *
 * One thread per TT task name. Each job measures, against the release time
 * that TimerMaster published in /timpani_ttsched (planned deadline minus the
 * configured relative deadline):
 *   latency  = job body start - release   (CLOCK_TAI, 1 us histogram)
 *   response = job body end   - release
 * and counts skipped releases from the slot counter. The job body makes no
 * system call other than clock_gettime(); nothing is printed until the
 * process is stopped.
 */

#define _GNU_SOURCE

#include <errno.h>
#include <fcntl.h>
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
#include <sys/prctl.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#include "libttsched.h"
#include "ttsched_shm.h"

#define MAX_THREADS 8
#define HIST_US 40000
#define WORST_N 32
#define NS_PER_US 1000LL
#define NS_PER_S 1000000000LL

struct worst {
    int64_t value_ns;
    int64_t at_tai_ns;
    uint32_t counter;
};

struct probe {
    char name[TTSCHED_NAME_LEN];
    pthread_t thread;
    int cpu;
    volatile struct timpani_ttsched_shm* shm;
    uint32_t lat_hist[HIST_US];
    uint32_t resp_hist[HIST_US];
    uint64_t lat_over, resp_over, lat_neg;
    int64_t lat_max_ns, lat_min_ns, resp_max_ns;
    uint64_t samples, late, wrong_cpu, release_unreadable;
    uint64_t skipped, skip_events, max_skip;
    int64_t spacing_max_ns, spacing_min_ns;
    int64_t window_start_tai, window_end_tai;
    struct worst worst_lat[WORST_N];
    struct worst worst_spacing[WORST_N];
};

static struct probe g_probes[MAX_THREADS];
static int g_nprobes;
static int64_t g_work_ns = 1000 * NS_PER_US;
static int64_t g_deadline_ns = 20000 * NS_PER_US;
static int64_t g_warmup_ns = 10 * NS_PER_S;
static int64_t g_window_ns = 3600 * NS_PER_S;
static int g_helper_cpu = -1;
static const char* g_out_path;
static const char* g_done_path;
static atomic_int g_stop;
static atomic_int g_windows_done;
static atomic_llong g_first_job_tai;

static int64_t now_ns(clockid_t clk)
{
    struct timespec ts;
    clock_gettime(clk, &ts);
    return (int64_t)ts.tv_sec * NS_PER_S + ts.tv_nsec;
}

static void pin_self(int cpu)
{
    cpu_set_t set;
    CPU_ZERO(&set);
    CPU_SET(cpu, &set);
    if (pthread_setaffinity_np(pthread_self(), sizeof(set), &set) != 0) {
        fprintf(stderr, "tt_probe: cannot pin to cpu %d\n", cpu);
        exit(2);
    }
}

static void keep_worst(struct worst* list, int64_t value, int64_t at,
                       uint32_t counter)
{
    int lo = 0;
    for (int i = 1; i < WORST_N; ++i)
        if (list[i].value_ns < list[lo].value_ns) lo = i;
    if (value > list[lo].value_ns)
        list[lo] = (struct worst){value, at, counter};
}

static void map_shm(struct probe* p)
{
    if (p->shm) {
        munmap((void*)p->shm, sizeof(struct timpani_ttsched_shm));
        p->shm = NULL;
    }
    int fd = shm_open("/timpani_ttsched", O_RDONLY, 0);
    if (fd < 0) return;
    void* addr = mmap(NULL, sizeof(struct timpani_ttsched_shm), PROT_READ,
                      MAP_SHARED, fd, 0);
    close(fd);
    if (addr != MAP_FAILED) p->shm = addr;
}

/* Reads the release of @name: planned deadline and slot counter. */
static int read_release(struct probe* p, uint64_t* deadline, uint32_t* counter)
{
    for (int attempt = 0; attempt < 64; ++attempt) {
        struct ttsched_snapshot snap;
        if (!p->shm) map_shm(p);
        if (!p->shm) return -1;
        if (!ttsched_shm_read(p->shm, p->name, &snap) || snap.idx < 0) {
            if (!snap.magic_ok) map_shm(p);
            return -1;
        }
        const volatile struct timpani_tt_release* r =
            &p->shm->releases[snap.idx];
        uint32_t before = __atomic_load_n(&r->version, __ATOMIC_SEQ_CST);
        uint64_t dl = __atomic_load_n(&r->deadline_ns, __ATOMIC_SEQ_CST);
        uint32_t after = __atomic_load_n(&r->version, __ATOMIC_SEQ_CST);
        if (!ttsched_shm_read_validate(p->shm, snap.generation)) continue;
        if ((before & 1u) || before != after || before == 0u) continue;
        *deadline = dl;
        *counter = snap.counter;
        return 0;
    }
    return -1;
}

static void burn(int64_t cpu_ns)
{
    int64_t start = now_ns(CLOCK_THREAD_CPUTIME_ID);
    volatile uint64_t x = 1;
    while (now_ns(CLOCK_THREAD_CPUTIME_ID) - start < cpu_ns)
        for (int i = 0; i < 256; ++i)
            x = x * 2862933555777941757ULL + 3037000493ULL;
}

static void* run_probe(void* arg)
{
    struct probe* p = arg;
    int64_t prev_start = 0;
    uint32_t prev_counter = 0;
    int have_prev = 0;
    int in_window = 0;

    prctl(PR_SET_NAME, p->name, 0, 0, 0);
    pin_self(p->cpu);
    ttsched_init();

    while (!atomic_load(&g_stop)) {
        if (ttsched_wait_next_period() != 0) continue;
        int64_t start = now_ns(CLOCK_TAI);
        uint64_t dl = 0;
        uint32_t counter = 0;
        int cpu = sched_getcpu();
        int ok = read_release(p, &dl, &counter) == 0;

        burn(g_work_ns);
        int64_t end = now_ns(CLOCK_TAI);

        long long first = 0;
        if (atomic_compare_exchange_strong(&g_first_job_tai, &first, start))
            first = start;
        else
            first = atomic_load(&g_first_job_tai);
        int64_t win_start = first + g_warmup_ns;
        int64_t win_end = win_start + g_window_ns;

        if (!in_window) {
            if (start < win_start) goto next;
            in_window = 1;
            p->window_start_tai = start;
        }
        if (start >= win_end) {
            if (p->window_end_tai == 0) {
                p->window_end_tai = start;
                atomic_fetch_add(&g_windows_done, 1);
            }
            goto next;
        }

        p->samples++;
        if (cpu != p->cpu) p->wrong_cpu++;
        if (!ok) {
            p->release_unreadable++;
        } else {
            int64_t release = (int64_t)dl - g_deadline_ns;
            int64_t lat = start - release;
            int64_t resp = end - release;
            if (lat < 0) {
                p->lat_neg++;
            } else if (lat / NS_PER_US < HIST_US) {
                p->lat_hist[lat / NS_PER_US]++;
            } else {
                p->lat_over++;
            }
            if (resp >= 0 && resp / NS_PER_US < HIST_US)
                p->resp_hist[resp / NS_PER_US]++;
            else
                p->resp_over++;
            if (p->samples == 1 || lat > p->lat_max_ns) p->lat_max_ns = lat;
            if (p->samples == 1 || lat < p->lat_min_ns) p->lat_min_ns = lat;
            if (resp > p->resp_max_ns) p->resp_max_ns = resp;
            if (end > (int64_t)dl) p->late++;
            keep_worst(p->worst_lat, lat, start, counter);
        }
        if (have_prev) {
            uint32_t step = counter - prev_counter;
            if (ok && step > 1) {
                p->skipped += step - 1;
                p->skip_events++;
                if (step - 1 > p->max_skip) p->max_skip = step - 1;
            }
            int64_t spacing = start - prev_start;
            if (spacing > p->spacing_max_ns) p->spacing_max_ns = spacing;
            if (p->spacing_min_ns == 0 || spacing < p->spacing_min_ns)
                p->spacing_min_ns = spacing;
            keep_worst(p->worst_spacing, spacing, start, counter);
        }
    next:
        if (ok) {
            prev_counter = counter;
            prev_start = start;
            have_prev = in_window && p->window_end_tai == 0;
        }
    }
    return NULL;
}

static void write_hist(FILE* f, const char* key, const uint32_t* hist)
{
    int first = 1;
    fprintf(f, "\"%s\":{", key);
    for (int i = 0; i < HIST_US; ++i) {
        if (!hist[i]) continue;
        fprintf(f, "%s\"%d\":%u", first ? "" : ",", i, hist[i]);
        first = 0;
    }
    fprintf(f, "}");
}

static void write_worst(FILE* f, const char* key, const struct worst* list)
{
    int first = 1;
    fprintf(f, "\"%s\":[", key);
    for (int i = 0; i < WORST_N; ++i) {
        if (!list[i].at_tai_ns) continue;
        fprintf(f, "%s[%" PRId64 ",%" PRId64 ",%u]", first ? "" : ",",
                list[i].value_ns, list[i].at_tai_ns, list[i].counter);
        first = 0;
    }
    fprintf(f, "]");
}

static int write_result(void)
{
    char tmp[4096];
    snprintf(tmp, sizeof(tmp), "%s.tmp", g_out_path);
    FILE* f = fopen(tmp, "w");
    if (!f) return -1;
    fprintf(f,
            "{\"work_ns\":%" PRId64 ",\"deadline_ns\":%" PRId64
            ",\"warmup_ns\":%" PRId64 ",\"window_ns\":%" PRId64
            ",\"windows_done\":%d,\"tasks\":[",
            g_work_ns, g_deadline_ns, g_warmup_ns, g_window_ns,
            atomic_load(&g_windows_done));
    for (int i = 0; i < g_nprobes; ++i) {
        const struct probe* p = &g_probes[i];
        fprintf(f,
                "%s{\"name\":\"%s\",\"cpu\":%d,\"samples\":%" PRIu64
                ",\"late\":%" PRIu64 ",\"wrong_cpu\":%" PRIu64
                ",\"release_unreadable\":%" PRIu64 ",\"lat_neg\":%" PRIu64
                ",\"lat_over\":%" PRIu64 ",\"resp_over\":%" PRIu64
                ",\"lat_min_ns\":%" PRId64 ",\"lat_max_ns\":%" PRId64
                ",\"resp_max_ns\":%" PRId64 ",\"skipped\":%" PRIu64
                ",\"skip_events\":%" PRIu64 ",\"max_skip\":%" PRIu64
                ",\"spacing_min_ns\":%" PRId64 ",\"spacing_max_ns\":%" PRId64
                ",\"window_start_tai\":%" PRId64 ",\"window_end_tai\":%" PRId64
                ",",
                i ? "," : "", p->name, p->cpu, p->samples, p->late,
                p->wrong_cpu, p->release_unreadable, p->lat_neg, p->lat_over,
                p->resp_over, p->lat_min_ns, p->lat_max_ns, p->resp_max_ns,
                p->skipped, p->skip_events, p->max_skip, p->spacing_min_ns,
                p->spacing_max_ns, p->window_start_tai, p->window_end_tai);
        write_hist(f, "lat_hist_us", p->lat_hist);
        fputc(',', f);
        write_hist(f, "resp_hist_us", p->resp_hist);
        fputc(',', f);
        write_worst(f, "worst_lat", p->worst_lat);
        fputc(',', f);
        write_worst(f, "worst_spacing", p->worst_spacing);
        fputc('}', f);
    }
    fprintf(f, "]}\n");
    if (fclose(f) != 0) return -1;
    return rename(tmp, g_out_path);
}

static void usage(void)
{
    fprintf(stderr,
            "usage: tt_probe --names a,b,.. --cpu N --helper-cpu N --out FILE\n"
            "       [--done FILE] [--work-us 1000] [--deadline-us 20000]\n"
            "       [--warmup-s 10] [--window-s 3600]\n");
    exit(2);
}

int main(int argc, char** argv)
{
    static const struct option opts[] = {
        {"names", required_argument, NULL, 'n'},
        {"cpu", required_argument, NULL, 'c'},
        {"helper-cpu", required_argument, NULL, 'h'},
        {"out", required_argument, NULL, 'o'},
        {"done", required_argument, NULL, 'd'},
        {"work-us", required_argument, NULL, 'w'},
        {"deadline-us", required_argument, NULL, 'D'},
        {"warmup-s", required_argument, NULL, 'u'},
        {"window-s", required_argument, NULL, 'W'},
        {NULL, 0, NULL, 0},
    };
    char* names = NULL;
    int cpu = -1;
    int c;

    while ((c = getopt_long(argc, argv, "", opts, NULL)) != -1) {
        switch (c) {
            case 'n':
                names = optarg;
                break;
            case 'c':
                cpu = atoi(optarg);
                break;
            case 'h':
                g_helper_cpu = atoi(optarg);
                break;
            case 'o':
                g_out_path = optarg;
                break;
            case 'd':
                g_done_path = optarg;
                break;
            case 'w':
                g_work_ns = atoll(optarg) * NS_PER_US;
                break;
            case 'D':
                g_deadline_ns = atoll(optarg) * NS_PER_US;
                break;
            case 'u':
                g_warmup_ns = atoll(optarg) * NS_PER_S;
                break;
            case 'W':
                g_window_ns = atoll(optarg) * NS_PER_S;
                break;
            default:
                usage();
        }
    }
    if (!names || cpu < 0 || g_helper_cpu < 0 || !g_out_path ||
        g_work_ns <= 0 || g_deadline_ns <= 0 || g_window_ns <= 0)
        usage();

    if (mlockall(MCL_CURRENT | MCL_FUTURE) != 0) {
        perror("tt_probe: mlockall");
        return 1;
    }
    pin_self(g_helper_cpu);

    sigset_t set;
    sigemptyset(&set);
    sigaddset(&set, SIGINT);
    sigaddset(&set, SIGTERM);
    pthread_sigmask(SIG_BLOCK, &set, NULL);

    for (char* tok = strtok(names, ","); tok; tok = strtok(NULL, ",")) {
        if (g_nprobes == MAX_THREADS || strlen(tok) >= TTSCHED_NAME_LEN)
            usage();
        struct probe* p = &g_probes[g_nprobes++];
        snprintf(p->name, sizeof(p->name), "%s", tok);
        p->cpu = cpu;
    }
    for (int i = 0; i < g_nprobes; ++i) {
        if (pthread_create(&g_probes[i].thread, NULL, run_probe,
                           &g_probes[i])) {
            fprintf(stderr, "tt_probe: pthread_create failed\n");
            return 1;
        }
    }
    printf("tt_probe ready pid=%d tasks=%d cpu=%d helper_cpu=%d\n", getpid(),
           g_nprobes, cpu, g_helper_cpu);
    fflush(stdout);

    int done_written = 0;
    for (;;) {
        struct timespec poll = {1, 0};
        int sig = sigtimedwait(&set, NULL, &poll);
        if (sig == SIGINT || sig == SIGTERM) break;
        if (!done_written && g_done_path &&
            atomic_load(&g_windows_done) == g_nprobes) {
            FILE* f = fopen(g_done_path, "w");
            if (f) {
                fprintf(f, "window_done\n");
                fclose(f);
            }
            done_written = 1;
        }
    }
    atomic_store(&g_stop, 1);
    for (int i = 0; i < g_nprobes; ++i) pthread_join(g_probes[i].thread, NULL);
    if (write_result() != 0) {
        perror("tt_probe: write result");
        return 1;
    }
    printf("tt_probe result=%s windows_done=%d\n", g_out_path,
           atomic_load(&g_windows_done));
    return atomic_load(&g_windows_done) == g_nprobes ? 0 : 3;
}
