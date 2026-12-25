// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#ifndef TIMPANI_N_L2_CPU_CHECK_H
#define TIMPANI_N_L2_CPU_CHECK_H

#ifdef __linux__
#include <sched.h>
#endif
#include <sys/types.h>

#include <cstdint>
#include <functional>
#include <map>
#include <optional>
#include <set>
#include <string>
#include <utility>
#include <vector>

namespace timpani {
namespace node {

/// CPU numbers a thread may run on.
using CpuSet = std::set<uint32_t>;

/// "0-3,6" for the log, as the kernel writes a CPU list; "-" for an empty
/// set, so the field is never empty for the tools that read the log.
inline std::string format_cpu_set(const CpuSet& cpus)
{
    if (cpus.empty()) return "-";
    std::string text;
    auto it = cpus.begin();
    while (it != cpus.end()) {
        const uint32_t first = *it;
        uint32_t last = first;
        for (++it; it != cpus.end() && *it == last + 1; ++it) last = *it;
        if (!text.empty()) text += ",";
        text += std::to_string(first);
        if (last != first) text += "-" + std::to_string(last);
    }
    return text;
}

/// The error record of an L2 task that was not bound (SRS-008 FR-N-033),
/// one line without the "[main] " prefix. An empty @p allowed means the
/// allowed set could not be read.
inline std::string l2_not_bound_line(const std::string& task, uint32_t cpu,
                                     const CpuSet& allowed)
{
    const char* reason =
        allowed.empty() ? "ALLOWED_CPUS_UNKNOWN" : "CPU_NOT_ALLOWED";
    return "L2 task not bound: task=" + task + " cpu=" + std::to_string(cpu) +
           " allowed=" + format_cpu_set(allowed) + " reason=" + reason;
}

/**
 * @brief The allowed-CPU check before an L2 task is bound (SRS-008
 * FR-N-033, REQ-008 CBS-008).
 *
 * An L2 task is bound only when its assigned CPU is in the allowed CPU set
 * of its thread. The check only reads: it never changes affinity or cgroup.
 * A blocked task is not an apply error; main.cpp leaves its name with the
 * unresolved names, and found_now() answers the late binding scan, so the
 * stored table is applied again only when the binding would succeed.
 *
 * The check keeps the assigned CPU of every L2 name a table apply left
 * unbound, and the cause it last recorded for the name: the same cause
 * (assigned CPU and allowed set) is recorded once, also across tables
 * while the name stays an L2 task (begin_table()).
 *
 * Not thread-safe: main.cpp guards it with its late binding mutex.
 */
class L2CpuCheck
{
  public:
    /// The allowed CPUs of a thread; an empty set when they cannot be read.
    using AllowedCpusFn = std::function<CpuSet(pid_t tid)>;
    /// Writes one error record.
    using RecordFn = std::function<void(const std::string& line)>;
    /// The thread a table apply binds for a task name; -1 when none exists.
    using ResolveFn = std::function<pid_t(const std::string& task)>;

    L2CpuCheck(AllowedCpusFn allowed_cpus, RecordFn record)
        : allowed_cpus_(std::move(allowed_cpus)), record_(std::move(record))
    {
    }

    /// An apply found no thread for L2 task @p task: keeps its assigned
    /// CPU for found_now(). A cause recorded for the name stays.
    void await_thread(const std::string& task, uint32_t cpu)
    {
        waiting_[task].cpu = cpu;
    }

    /// Before any write for L2 task @p task: true when thread @p tid may
    /// run on @p cpu. False: the task must not be bound; the name is kept
    /// and a new cause is recorded. An allowed set that cannot be read
    /// blocks too.
    bool may_bind(const std::string& task, pid_t tid, uint32_t cpu)
    {
        Cause cause{cpu, allowed_cpus_(tid)};
        if (cause.allowed.count(cpu) > 0) {
            waiting_.erase(task);
            return true;
        }
        Waiting& waiting = waiting_[task];
        waiting.cpu = cpu;
        if (!waiting.recorded || !(*waiting.recorded == cause)) {
            record_(l2_not_bound_line(task, cpu, cause.allowed));
            waiting.recorded = std::move(cause);
        }
        return false;
    }

    /// The late binding lookup of one unresolved name. A waiting L2 name
    /// is found only when its thread exists and may run on the assigned
    /// CPU now; any other name is found when its thread exists.
    bool found_now(const std::string& task, const ResolveFn& resolve)
    {
        const pid_t tid = resolve(task);
        if (tid < 0) return false;
        const auto it = waiting_.find(task);
        if (it == waiting_.end()) return true;
        return may_bind(task, tid, it->second.cpu);
    }

    /// True while an apply left L2 task @p task unbound.
    bool is_waiting(const std::string& task) const
    {
        return waiting_.count(task) > 0;
    }

    /// A new table with the L2 task names @p l2_names: a name that is not
    /// among them is forgotten. A name that stays keeps its recorded cause,
    /// so the same assigned CPU and allowed set are not recorded again; the
    /// apply of the new table gives it its CPU again.
    void begin_table(const std::vector<std::string>& l2_names)
    {
        std::map<std::string, Waiting> kept;
        for (const std::string& name : l2_names) {
            const auto it = waiting_.find(name);
            if (it != waiting_.end()) kept.insert(*it);
        }
        waiting_ = std::move(kept);
    }

  private:
    struct Cause {
        uint32_t cpu = 0;
        CpuSet allowed;

        bool operator==(const Cause& other) const
        {
            return cpu == other.cpu && allowed == other.allowed;
        }
    };
    struct Waiting {
        uint32_t cpu = 0;
        std::optional<Cause> recorded;
    };

    AllowedCpusFn allowed_cpus_;
    RecordFn record_;
    std::map<std::string, Waiting> waiting_;
};

#ifdef __linux__
/// The allowed CPU set of thread @p tid (sched_getaffinity; 0 is the
/// calling thread). Empty when the read fails, e.g. the thread ended.
inline CpuSet read_allowed_cpus(pid_t tid)
{
    cpu_set_t mask;
    CPU_ZERO(&mask);
    if (sched_getaffinity(tid, sizeof(mask), &mask) != 0) return {};
    CpuSet allowed;
    for (int cpu = 0; cpu < CPU_SETSIZE; ++cpu) {
        if (CPU_ISSET(cpu, &mask)) allowed.insert(static_cast<uint32_t>(cpu));
    }
    return allowed;
}
#endif  // __linux__

}  // namespace node
}  // namespace timpani

#endif  // TIMPANI_N_L2_CPU_CHECK_H
