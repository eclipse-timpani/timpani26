// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#pragma once

#include <pthread.h>

#include <atomic>
#include <cstdint>
#include <mutex>
#include <thread>
#include <vector>

namespace timpani {
namespace node {

/// One CBS server the Replenisher watches.
struct ReplenishServer {
    uint64_t cbs_key;    ///< key of the server in the BPF cbs_map
    uint32_t cpu;        ///< CPU the server is assigned to
    uint64_t period_ns;  ///< T_s, length of a replenishment window
    uint64_t next_ns;    ///< next check time (CLOCK_MONOTONIC), set internally
    /// consecutive checks without effect, set internally
    uint32_t fruitless_checks = 0;
};

/// State of a server as seen by a kick.
struct ReplenishSnapshot {
    bool valid;                ///< false: the kick could not be run
    bool throttled;            ///< the task waits for its window end
    uint32_t remaining_us;
    uint64_t replenish_at_ns;  ///< end of the open window; 0 = none
    /// the CPU was asked to reschedule; false for a due server means that
    /// a TT slot on its CPU held the kick back
    bool kicked = false;
};

/**
 * @brief Backend that looks at one server and, if its window has ended while
 *        the task is throttled, makes the server's CPU reschedule.
 *
 * The backend only reads the server state. The budget is refilled by the BPF
 * scheduler on the assigned CPU, never from user space: a refill from another
 * CPU could overwrite a charge that is in progress.
 */
class ReplenishKicker {
public:
    virtual ~ReplenishKicker() = default;
    virtual ReplenishSnapshot kick(const ReplenishServer& server) = 0;
};

/**
 * @brief When to look at a server again after a kick.
 *
 * - kick failed, or the window has ended but the task is still throttled:
 *   soon (retry_ns), because the promotion may be pending;
 * - a window is open: at its end;
 * - no window is open: after one period. A window opened in between cannot
 *   end earlier than that.
 *
 * The result is always later than now_ns: a period shorter than retry_ns is
 * treated as retry_ns, and the additions saturate instead of wrapping, so
 * the loop cannot spin on one server.
 */
uint64_t next_replenish_check_ns(const ReplenishSnapshot& snapshot,
                                 uint64_t now_ns, uint64_t period_ns,
                                 uint64_t retry_ns);

/**
 * @brief True when the server is due and no kick was sent for it.
 *
 * The scheduler holds the kick back while a TT slot is active on the CPU of
 * the server. A failed run is not a held-back kick, and the kick program
 * reports a due server on a CPU it does not manage as a failed run.
 *
 * now_ns is read after the kick, so a window that ends between the two
 * clock reads looks held back for one check. The next check corrects it.
 */
bool replenish_kick_held_back(const ReplenishSnapshot& snapshot,
                              uint64_t now_ns);

/**
 * @brief Counts consecutive checks of one server that had no effect.
 *
 * A check has no effect when it asks for a retry although nothing held the
 * kick back: the kick could not be run, or the CPU was asked to reschedule
 * and the task still waits at this look. That happens when the task has
 * left the throttled queue, when the CPU does not schedule, and also on a
 * CPU that runs another task with slice left (that CPU promotes the server
 * on its own when the slice ends).
 *
 * A kick that a TT slot held back does not count and leaves `previous` as
 * it is. Any other state (promoted, window still open) starts again from
 * 0. The count follows what the checks see: a promotion and a new throttle
 * episode between two checks are not seen. The count saturates.
 */
uint32_t next_fruitless_checks(const ReplenishSnapshot& snapshot,
                               uint64_t now_ns, uint32_t previous);

/**
 * @brief Time to the next look at a server that asked for a retry.
 *
 * REPLENISH_RETRY_NS while the count is not above REPLENISH_FAST_RETRIES,
 * then one period (never less than REPLENISH_RETRY_NS).
 *
 * A held-back kick is retried after REPLENISH_RETRY_NS whatever the count:
 * that retry is what promotes the server when the TT slot ends. These
 * retries have no limit of their own; they go on for as long as TT is
 * active on the CPU at every look (DDR-008 D-07).
 */
uint64_t replenish_retry_ns(uint32_t fruitless_checks, uint64_t period_ns,
                            bool kick_held_back);

/// How long after its due time a check started; 0 if it was not late.
uint64_t wake_lateness_ns(uint64_t now_ns, uint64_t due_ns);

/**
 * @brief Backup replenishment: wakes the CPU of a throttled server when its
 *        window ends.
 *
 * The scheduler promotes a throttled task from its dispatch path, which does
 * not run on an idle CPU. This thread follows each server's window end and
 * asks the backend to kick the CPU at that time. It holds no scheduling
 * state of its own and never writes the server state.
 */
class Replenisher {
public:
    /// Re-check interval for a server that is due but not promoted yet.
    static constexpr uint64_t REPLENISH_RETRY_NS = 1000000;

    /// Retries at REPLENISH_RETRY_NS after the first check without effect.
    /// When they bring nothing either, the server is looked at once per
    /// period. An idle CPU answers the first kick, and a busy one schedules
    /// on its own when the running task's slice ends, so more retries would
    /// only load that CPU. Candidate value.
    static constexpr uint32_t REPLENISH_FAST_RETRIES = 8;

    /// Priority that leaves the thread in the default scheduling policy.
    static constexpr int NO_RT_PRIORITY = 0;

    /**
     * @param kicker        backend, must outlive this object
     * @param fifo_priority SCHED_FIFO priority of the loop thread, or
     *                      NO_RT_PRIORITY to keep the default policy
     */
    explicit Replenisher(ReplenishKicker& kicker, int fifo_priority = 98);
    ~Replenisher();

    Replenisher(const Replenisher&) = delete;
    Replenisher& operator=(const Replenisher&) = delete;

    /// Replaces the whole server set. Every server is checked once right
    /// away, then at the time its window state asks for.
    void set_servers(std::vector<ReplenishServer> servers);

    /// Stops watching one server. Other servers keep their schedule.
    void remove(uint64_t cbs_key);

    /// Starts the loop thread. Returns false if it is already running, the
    /// mutex or the condition variable could not be set up, or the thread
    /// could not be created.
    bool start();

    /// Stops the loop thread and waits for it. Safe to call twice, and
    /// safe to call concurrently with start().
    void stop();

    /// Number of times a server went from fast retries to one check per
    /// period. The loop writes no log; another thread can report this.
    uint64_t slowed_down_servers() const;

    /// Largest time between the due time of a check and its start, since
    /// the object was made. It tells a late loop thread from a late
    /// scheduler when a promotion is late.
    uint64_t max_wake_late_ns() const;

private:
    void loop();
    void apply_rt_priority() const;

    ReplenishKicker& kicker_;
    const int fifo_priority_;

    std::mutex control_mu_;  // serializes start() and stop(); guards thread_

    pthread_mutex_t mu_;  // priority inheritance: the loop may run SCHED_FIFO
    pthread_cond_t cv_;   // waits on CLOCK_MONOTONIC
    bool mutex_ok_ = false;
    bool cond_ok_ = false;

    // All fields below are read and written under mu_ only.
    std::vector<ReplenishServer> heap_;  // min-heap by next_ns
    uint64_t epoch_ = 0;                 // bumped by set_servers() only
    uint64_t inflight_key_ = 0;          // server being kicked right now
    bool inflight_valid_ = false;
    bool inflight_removed_ = false;
    bool running_ = false;

    std::atomic<uint64_t> slowed_down_servers_{0};
    std::atomic<uint64_t> max_wake_late_ns_{0};  // written by the loop only

    std::thread thread_;  // guarded by control_mu_
};

}  // namespace node
}  // namespace timpani
