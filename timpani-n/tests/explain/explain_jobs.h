// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

/* Explain mode, Event/Job layer: MODEL, NOT A MEASUREMENT.
 *
 * The Job table of the Event/Job layer (REQ-008 §2.3 to §2.6, DDR-008
 * D-05, D-18, D-20): one accepted Event = one Job, queued Jobs oldest
 * first, at most one Job in progress, the MIT check at the post, the
 * absolute deadline t_dl = t_arr + D and its miss. The code has this in
 * libtimpani_evt (post, wait, done and the MIT count:
 * sample-apps/src/timpani_evt_shm_proto.h) and in TIMPANI-N (the
 * DeadlineMonitor: timpani-n/src/deadline_monitor.cpp); this header
 * restates it. The BPF scheduler has none of it.
 *
 * This header includes nothing of the scheduler on purpose: it cannot call
 * a job_fsm.h function or read scheduler state, so no budget rule can
 * depend on it. When a Job starts is decided by the caller (the Job start
 * rule in explain_engine.h). Functions take their inputs by const reference
 * and return new values; no input is changed. Times are model us.
 */

#pragma once

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <vector>

namespace explain
{

using JobNo = std::uint32_t; /* 1, 2, ... in post order */
using ModelUs = std::uint64_t;

struct Job {
    JobNo number = 0;
    ModelUs t_arr = 0;
    ModelUs t_dl = 0;               /* t_arr + deadline_us */
    std::optional<ModelUs> t_done;  /* set by done */
    bool is_missed = false;         /* marked once at t_dl, never cleared */
};

struct JobTable {
    std::vector<Job> jobs;             /* index = number - 1 */
    std::optional<JobNo> in_progress;  /* at most one */
    std::vector<JobNo> queue;          /* posted, not started; oldest first */
    std::optional<ModelUs> last_post_us;
};

struct PostOutcome {
    JobTable table;
    JobNo job = 0;
    bool is_mit_violation = false;
};

struct StartOutcome {
    JobTable table;
    std::optional<JobNo> started;
};

struct DoneOutcome {
    JobTable table;
    JobNo job = 0;
    std::optional<ModelUs> late_us; /* done time - t_dl when > 0 */
};

inline std::size_t queued_count(const JobTable& table)
{
    return table.queue.size();
}

inline const Job& job_of(const JobTable& table, JobNo number)
{
    return table.jobs.at(number - 1);
}

inline bool is_queued(const JobTable& table, JobNo number)
{
    return std::find(table.queue.begin(), table.queue.end(), number) !=
           table.queue.end();
}

/* MIT check of the posting path, strict: DDR-008 D-05 (t_arr - last_arr <
 * MIT - tol_mit, tol_mit = 0 here); code in libtimpani_evt,
 * timpani_evt_shm_count_arrival (sample-apps/src/timpani_evt_shm_proto.h:
 * t_arr - last + TIMPANI_EVT_MIT_TOL_NS < mit_ns with the tolerance 0, no
 * check on the first arrival since the bind). */
inline bool is_mit_violation(const std::optional<ModelUs>& last_post_us,
                             ModelUs t_us, ModelUs mit_us)
{
    return last_post_us && t_us - *last_post_us < mit_us;
}

/* An Event arrives and is accepted: Job k is appended to the queue. A
 * violating Event is accepted like any other (D-05). */
inline PostOutcome post_event(const JobTable& table, ModelUs t_us,
                              ModelUs deadline_us, ModelUs mit_us)
{
    PostOutcome outcome;
    outcome.table = table;
    outcome.job = static_cast<JobNo>(table.jobs.size() + 1);
    outcome.is_mit_violation =
        is_mit_violation(table.last_post_us, t_us, mit_us);

    Job job;
    job.number = outcome.job;
    job.t_arr = t_us;
    job.t_dl = t_us + deadline_us;
    outcome.table.jobs.push_back(job);
    outcome.table.queue.push_back(outcome.job);
    outcome.table.last_post_us = t_us;
    return outcome;
}

/* The worker picks up the oldest queued Job. Nothing starts when a Job is
 * in progress or none is queued. */
inline StartOutcome start_oldest(const JobTable& table)
{
    StartOutcome outcome;
    outcome.table = table;
    if (table.in_progress || table.queue.empty())
        return outcome;
    outcome.started = table.queue.front();
    outcome.table.in_progress = outcome.started;
    outcome.table.queue.erase(outcome.table.queue.begin());
    return outcome;
}

/* The worker reports completion of the Job in progress at `t_us`. The
 * caller checks that a Job is in progress. */
inline DoneOutcome finish_in_progress(const JobTable& table, ModelUs t_us)
{
    DoneOutcome outcome;
    outcome.table = table;
    outcome.job = *table.in_progress;
    Job& job = outcome.table.jobs.at(outcome.job - 1);
    job.t_done = t_us;
    if (t_us > job.t_dl)
        outcome.late_us = t_us - job.t_dl;
    outcome.table.in_progress = std::nullopt;
    return outcome;
}

inline JobTable mark_missed(const JobTable& table, JobNo number)
{
    JobTable next = table;
    next.jobs.at(number - 1).is_missed = true;
    return next;
}

/* Jobs whose deadline lies before `t_us` (strict: t_dl < t_us), that are
 * not done and not yet marked, in Job order. */
inline std::vector<JobNo> misses_before(const JobTable& table, ModelUs t_us)
{
    std::vector<JobNo> numbers;
    for (const Job& job : table.jobs) {
        if (job.t_dl < t_us && !job.t_done && !job.is_missed)
            numbers.push_back(job.number);
    }
    return numbers;
}

/* The lowest Job number that is not done, if any. */
inline std::optional<JobNo> first_not_done(const JobTable& table)
{
    for (const Job& job : table.jobs) {
        if (!job.t_done)
            return job.number;
    }
    return std::nullopt;
}

}  // namespace explain
