// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Host tests for timpani-n/src/replenisher.{h,cpp} with a fake kick backend.
// The loop runs on the real monotonic clock, so the tests use short times and
// wait for a condition with a generous timeout instead of sleeping a fixed
// time and hoping.

#include <gtest/gtest.h>

#include <time.h>

#include <algorithm>
#include <chrono>
#include <condition_variable>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <limits>
#include <mutex>
#include <thread>
#include <utility>
#include <vector>

#include "replenisher.h"

namespace
{

using timpani::node::ReplenishKicker;
using timpani::node::ReplenishServer;
using timpani::node::ReplenishSnapshot;
using timpani::node::Replenisher;
using timpani::node::next_fruitless_checks;
using timpani::node::next_replenish_check_ns;
using timpani::node::replenish_retry_ns;
using timpani::node::wake_lateness_ns;

constexpr uint64_t NS_PER_MS = 1000000ULL;
constexpr uint64_t RETRY_NS = Replenisher::REPLENISH_RETRY_NS;
constexpr uint64_t PERIOD_NS = 18 * NS_PER_MS;
constexpr uint64_t LONG_PERIOD_NS = 10000 * NS_PER_MS;  // never due in a test
constexpr uint32_t FAST_RETRIES = Replenisher::REPLENISH_FAST_RETRIES;
constexpr auto WAIT_TIMEOUT = std::chrono::seconds(5);
constexpr uint64_t KEY_A = 0xA;
constexpr uint64_t KEY_B = 0xB;
constexpr uint64_t KEY_C = 0xC;

uint64_t mono_now_ns()
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return static_cast<uint64_t>(ts.tv_sec) * 1000000000ULL +
           static_cast<uint64_t>(ts.tv_nsec);
}

ReplenishServer make_server(uint64_t key, uint64_t period_ns = LONG_PERIOD_NS)
{
    return ReplenishServer{key, /*cpu=*/2, period_ns, /*next_ns=*/0,
                           /*fruitless_checks=*/0};
}

// Snapshot of a server whose window ends `delay_ns` from now.
ReplenishSnapshot window_ending_in(uint64_t delay_ns)
{
    return ReplenishSnapshot{true, false, 0, mono_now_ns() + delay_ns,
                             /*kicked=*/false};
}

// Snapshot of a throttled server whose window has already ended. No kick
// was sent for it (a TT slot is active on its CPU).
ReplenishSnapshot due_but_not_promoted()
{
    return ReplenishSnapshot{true, true, 0, mono_now_ns() - NS_PER_MS,
                             /*kicked=*/false};
}

// The same, but the CPU was asked to reschedule and the task still waits.
ReplenishSnapshot kicked_but_not_promoted()
{
    ReplenishSnapshot snapshot = due_but_not_promoted();
    snapshot.kicked = true;
    return snapshot;
}

struct KickRecord {
    uint64_t key;
    uint64_t at_ns;
};

// Records every kick and answers with a scripted snapshot. A test can make
// the kick of one key block, to hold that server "in flight".
class FakeKicker : public ReplenishKicker
{
public:
    using Script = std::function<ReplenishSnapshot(const ReplenishServer&)>;

    explicit FakeKicker(Script script) : script_(std::move(script)) {}

    ReplenishSnapshot kick(const ReplenishServer& server) override
    {
        std::unique_lock<std::mutex> lock(mutex_);
        records_.push_back(KickRecord{server.cbs_key, mono_now_ns()});
        changed_.notify_all();
        if (blocking_ && server.cbs_key == blocked_key_) {
            inside_blocked_kick_ = true;
            changed_.notify_all();
            changed_.wait(lock, [this] { return !blocking_; });
            inside_blocked_kick_ = false;
        }
        lock.unlock();  // the script may call back into this object
        return script_(server);
    }

    void block_kicks_of(uint64_t key)
    {
        std::lock_guard<std::mutex> lock(mutex_);
        blocked_key_ = key;
        blocking_ = true;
    }

    void release_blocked_kick()
    {
        std::lock_guard<std::mutex> lock(mutex_);
        blocking_ = false;
        changed_.notify_all();
    }

    bool wait_until_inside_blocked_kick()
    {
        std::unique_lock<std::mutex> lock(mutex_);
        return changed_.wait_for(lock, WAIT_TIMEOUT,
                                 [this] { return inside_blocked_kick_; });
    }

    bool wait_for_kicks(size_t count)
    {
        std::unique_lock<std::mutex> lock(mutex_);
        return changed_.wait_for(lock, WAIT_TIMEOUT, [this, count] {
            return records_.size() >= count;
        });
    }

    bool wait_for_kicks_of(uint64_t key, size_t count)
    {
        std::unique_lock<std::mutex> lock(mutex_);
        return changed_.wait_for(lock, WAIT_TIMEOUT, [this, key, count] {
            return count_locked(key) >= count;
        });
    }

    std::vector<KickRecord> records()
    {
        std::lock_guard<std::mutex> lock(mutex_);
        return records_;
    }

    size_t count_of(uint64_t key)
    {
        std::lock_guard<std::mutex> lock(mutex_);
        return count_locked(key);
    }

private:
    size_t count_locked(uint64_t key) const
    {
        size_t count = 0;
        for (const KickRecord& record : records_)
            count += record.key == key ? 1 : 0;
        return count;
    }

    Script script_;
    std::mutex mutex_;
    std::condition_variable changed_;
    std::vector<KickRecord> records_;
    uint64_t blocked_key_ = 0;
    bool blocking_ = false;
    bool inside_blocked_kick_ = false;
};

void settle(uint64_t ns)
{
    std::this_thread::sleep_for(std::chrono::nanoseconds(ns));
}

}  // namespace

// ---- Retries without effect (pure) ----------------------------------------

// A check is fruitless when it asks for a retry although nothing held the
// kick back: the kick was sent and the task still waits, or the kick could
// not be run at all.

TEST(FruitlessChecksTest, KickWithoutPromotionCounts)
{
    const ReplenishSnapshot kicked{true, true, 0, 900, true};

    EXPECT_EQ(next_fruitless_checks(kicked, 1000, 0), 1u);
    EXPECT_EQ(next_fruitless_checks(kicked, 1000, 4), 5u);
}

TEST(FruitlessChecksTest, FailedKickCounts)
{
    const ReplenishSnapshot failed{false, false, 0, 0, /*kicked=*/false};

    EXPECT_EQ(next_fruitless_checks(failed, 1000, 2), 3u);
}

// During a TT slot no kick is sent, and the retry is what promotes the
// server when the slot ends (LLD-008 4.4): it must stay fast.
TEST(FruitlessChecksTest, KickHeldBackByTtSlotDoesNotCount)
{
    const ReplenishSnapshot held_back{true, true, 0, 900, false};

    EXPECT_EQ(next_fruitless_checks(held_back, 1000, 0), 0u);
    EXPECT_EQ(next_fruitless_checks(held_back, 1000, 5), 5u);
}

TEST(FruitlessChecksTest, PromotedServerStartsAgainFromZero)
{
    const ReplenishSnapshot promoted{true, false, 2000, 5000,
                                     /*kicked=*/false};

    EXPECT_EQ(next_fruitless_checks(promoted, 1000, 7), 0u);
}

TEST(FruitlessChecksTest, ServerWithoutOpenWindowStartsAgainFromZero)
{
    const ReplenishSnapshot idle{true, false, 2000, 900, /*kicked=*/false};

    EXPECT_EQ(next_fruitless_checks(idle, 1000, 7), 0u);
}

// Throttled inside its window: the next check is the window end, no retry.
TEST(FruitlessChecksTest, ThrottledInsideWindowStartsAgainFromZero)
{
    const ReplenishSnapshot waiting{true, true, 0, 5000, /*kicked=*/false};

    EXPECT_EQ(next_fruitless_checks(waiting, 1000, 7), 0u);
}

// The program kicks the CPU of a server it does not know (issue #82). For a
// watched server that happens only while its registration is removed; the
// answer must not count as a kick without effect.
TEST(FruitlessChecksTest, KickForUnknownServerStartsAgainFromZero)
{
    const ReplenishSnapshot unknown{true, false, 0, 0, /*kicked=*/true};

    EXPECT_EQ(next_fruitless_checks(unknown, 1000, 7), 0u);
}

TEST(FruitlessChecksTest, CountSaturates)
{
    const ReplenishSnapshot kicked{true, true, 0, 900, true};
    const uint32_t max = std::numeric_limits<uint32_t>::max();

    EXPECT_EQ(next_fruitless_checks(kicked, 1000, max), max);
}

// ---- replenish_kick_held_back ----------------------------------------------

TEST(KickHeldBackTest, DueServerWithoutKickWasHeldBack)
{
    const ReplenishSnapshot held_back{true, true, 0, 900, /*kicked=*/false};

    EXPECT_TRUE(replenish_kick_held_back(held_back, 1000));
}

TEST(KickHeldBackTest, EveryOtherStateWasNotHeldBack)
{
    const ReplenishSnapshot kicked{true, true, 0, 900, /*kicked=*/true};
    const ReplenishSnapshot failed{false, false, 0, 0, /*kicked=*/false};
    const ReplenishSnapshot promoted{true, false, 2000, 900,
                                     /*kicked=*/false};
    const ReplenishSnapshot waiting{true, true, 0, 5000, /*kicked=*/false};
    const ReplenishSnapshot unknown{true, false, 0, 0, /*kicked=*/true};

    EXPECT_FALSE(replenish_kick_held_back(kicked, 1000));
    EXPECT_FALSE(replenish_kick_held_back(failed, 1000));
    EXPECT_FALSE(replenish_kick_held_back(promoted, 1000));
    EXPECT_FALSE(replenish_kick_held_back(waiting, 1000));
    EXPECT_FALSE(replenish_kick_held_back(unknown, 1000));
}

// ---- replenish_retry_ns ----------------------------------------------------

TEST(RetryTimeTest, FirstRetriesAreFast)
{
    EXPECT_EQ(replenish_retry_ns(0, PERIOD_NS, false), RETRY_NS);
    EXPECT_EQ(replenish_retry_ns(1, PERIOD_NS, false), RETRY_NS);
    EXPECT_EQ(replenish_retry_ns(FAST_RETRIES, PERIOD_NS, false), RETRY_NS);
}

// A kick that a TT slot held back is retried fast whatever the count: this
// retry is what promotes the server when the slot ends, also for a server
// that was slowed down before.
TEST(RetryTimeTest, HeldBackKickIsRetriedFastWhateverTheCount)
{
    const uint32_t max = std::numeric_limits<uint32_t>::max();

    EXPECT_EQ(replenish_retry_ns(FAST_RETRIES + 1, PERIOD_NS, true), RETRY_NS);
    EXPECT_EQ(replenish_retry_ns(max, PERIOD_NS, true), RETRY_NS);
}

// The task is gone or its CPU does not schedule: one look per period is
// enough, instead of a kick every millisecond for as long as the server is
// registered.
TEST(RetryTimeTest, AfterTheFastRetriesOneCheckPerPeriod)
{
    EXPECT_EQ(replenish_retry_ns(FAST_RETRIES + 1, PERIOD_NS, false),
              PERIOD_NS);
    EXPECT_EQ(replenish_retry_ns(std::numeric_limits<uint32_t>::max(),
                                 PERIOD_NS, false),
              PERIOD_NS);
}

TEST(RetryTimeTest, SlowRetryIsNeverFasterThanTheFastOne)
{
    EXPECT_EQ(replenish_retry_ns(FAST_RETRIES + 1, RETRY_NS / 2, false),
              RETRY_NS);
}

// ---- Next check time (pure) -----------------------------------------------

TEST(NextCheckTest, FailedKickIsRetriedSoon)
{
    const ReplenishSnapshot failed{false, false, 0, 0, /*kicked=*/false};

    const uint64_t next =
        next_replenish_check_ns(failed, 1000, LONG_PERIOD_NS, RETRY_NS);

    EXPECT_EQ(next, 1000 + RETRY_NS);
}

TEST(NextCheckTest, DueButNotPromotedIsRetriedSoon)
{
    const ReplenishSnapshot due{true, true, 0, 900, /*kicked=*/false};
    const ReplenishSnapshot ending{true, true, 0, 1000, /*kicked=*/false};

    const uint64_t at_end =
        next_replenish_check_ns(ending, 1000, 500, RETRY_NS);
    const uint64_t after_end =
        next_replenish_check_ns(due, 1000, 500, RETRY_NS);

    EXPECT_EQ(at_end, 1000 + RETRY_NS);
    EXPECT_EQ(after_end, 1000 + RETRY_NS);
}

TEST(NextCheckTest, OpenWindowIsCheckedAtItsEnd)
{
    const ReplenishSnapshot running{true, false, 700, 5000, /*kicked=*/false};
    const ReplenishSnapshot throttled{true, true, 0, 5000, /*kicked=*/false};

    const uint64_t next_running =
        next_replenish_check_ns(running, 1000, 500, RETRY_NS);
    const uint64_t next_throttled =
        next_replenish_check_ns(throttled, 1000, 500, RETRY_NS);

    EXPECT_EQ(next_running, 5000u);
    EXPECT_EQ(next_throttled, 5000u);
}

TEST(NextCheckTest, NoOpenWindowIsCheckedAfterOnePeriod)
{
    const ReplenishSnapshot never_ran{true, false, 2000, 0, /*kicked=*/false};
    const ReplenishSnapshot ended{true, false, 300, 900, /*kicked=*/false};

    const uint64_t next_never_ran =
        next_replenish_check_ns(never_ran, 1000, PERIOD_NS, RETRY_NS);
    const uint64_t next_ended =
        next_replenish_check_ns(ended, 1000, PERIOD_NS, RETRY_NS);

    EXPECT_EQ(next_never_ran, 1000 + PERIOD_NS);
    EXPECT_EQ(next_ended, 1000 + PERIOD_NS);
}

// No fast retry for the kick of an unknown server: the loop does not spin.
TEST(NextCheckTest, KickForUnknownServerIsCheckedAfterOnePeriod)
{
    const ReplenishSnapshot unknown{true, false, 0, 0, /*kicked=*/true};

    const uint64_t next =
        next_replenish_check_ns(unknown, 1000, PERIOD_NS, RETRY_NS);

    EXPECT_EQ(next, 1000 + PERIOD_NS);
}

TEST(NextCheckTest, WindowEndingNowWithoutThrottleCountsAsNoOpenWindow)
{
    const ReplenishSnapshot ending_now{true, false, 0, 1000, /*kicked=*/false};

    const uint64_t next =
        next_replenish_check_ns(ending_now, 1000, 500, RETRY_NS);

    EXPECT_EQ(next, 1000 + RETRY_NS);  // period 500 ns < retry: see below
}

// A period of 0 (or shorter than the retry interval) must not make the loop
// spin on one server.
TEST(NextCheckTest, ResultIsAlwaysLaterThanNow)
{
    const ReplenishSnapshot no_window{true, false, 2000, 0, /*kicked=*/false};

    const uint64_t zero_period =
        next_replenish_check_ns(no_window, 1000, 0, RETRY_NS);
    const uint64_t long_period =
        next_replenish_check_ns(no_window, 1000, 5 * RETRY_NS, RETRY_NS);

    EXPECT_EQ(zero_period, 1000 + RETRY_NS);
    EXPECT_EQ(long_period, 1000 + 5 * RETRY_NS);
}

TEST(NextCheckTest, HugeValuesSaturateInsteadOfWrapping)
{
    constexpr uint64_t MAX = std::numeric_limits<uint64_t>::max();
    const ReplenishSnapshot no_window{true, false, 2000, 0, /*kicked=*/false};
    const ReplenishSnapshot failed{false, false, 0, 0, /*kicked=*/false};

    const uint64_t huge_period =
        next_replenish_check_ns(no_window, 1000, MAX - 10, RETRY_NS);
    const uint64_t late_now =
        next_replenish_check_ns(failed, MAX - 10, 500, RETRY_NS);

    EXPECT_EQ(huge_period, MAX);
    EXPECT_EQ(late_now, MAX);
}

// ---- Loop -----------------------------------------------------------------

TEST(ReplenisherTest, EmptyHeapSleeps)
{
    FakeKicker kicker([](const ReplenishServer&) {
        return window_ending_in(LONG_PERIOD_NS);
    });
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);

    const bool started = replenisher.start();
    settle(30 * NS_PER_MS);
    replenisher.stop();

    EXPECT_TRUE(started);
    EXPECT_EQ(kicker.records().size(), 0u);
}

TEST(ReplenisherTest, StartTwiceIsRefused)
{
    FakeKicker kicker([](const ReplenishServer&) {
        return window_ending_in(LONG_PERIOD_NS);
    });
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);
    replenisher.start();

    const bool started_again = replenisher.start();
    replenisher.stop();

    EXPECT_FALSE(started_again);
}

TEST(ReplenisherTest, StopWakesEmptyLoop)
{
    FakeKicker kicker([](const ReplenishServer&) {
        return window_ending_in(LONG_PERIOD_NS);
    });
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);
    replenisher.start();
    settle(10 * NS_PER_MS);

    const uint64_t before_ns = mono_now_ns();
    replenisher.stop();
    const uint64_t stop_ns = mono_now_ns() - before_ns;

    EXPECT_LT(stop_ns, 1000 * NS_PER_MS);
}

TEST(ReplenisherTest, StopWakesLoopWaitingForFarWindowEnd)
{
    FakeKicker kicker([](const ReplenishServer&) {
        return window_ending_in(LONG_PERIOD_NS);
    });
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);
    replenisher.start();
    replenisher.set_servers({make_server(KEY_A)});
    ASSERT_TRUE(kicker.wait_for_kicks(1));

    const uint64_t before_ns = mono_now_ns();
    replenisher.stop();
    const uint64_t stop_ns = mono_now_ns() - before_ns;

    EXPECT_LT(stop_ns, 1000 * NS_PER_MS);
    EXPECT_EQ(kicker.records().size(), 1u);
}

TEST(ReplenisherTest, EveryServerIsCheckedOnceRightAway)
{
    FakeKicker kicker([](const ReplenishServer&) {
        return window_ending_in(LONG_PERIOD_NS);
    });
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);
    replenisher.start();

    replenisher.set_servers(
        {make_server(KEY_A), make_server(KEY_B), make_server(KEY_C)});
    const bool all_checked = kicker.wait_for_kicks(3);
    settle(20 * NS_PER_MS);
    replenisher.stop();

    EXPECT_TRUE(all_checked);
    EXPECT_EQ(kicker.count_of(KEY_A), 1u);
    EXPECT_EQ(kicker.count_of(KEY_B), 1u);
    EXPECT_EQ(kicker.count_of(KEY_C), 1u);
}

// Windows end at +300 ms (A), +100 ms (B) and +200 ms (C): the second round
// of checks comes in that order of window ends, not in insertion order.
TEST(ReplenisherTest, HeapOrder)
{
    std::mutex script_mutex;
    std::vector<uint64_t> seen;
    FakeKicker kicker([&](const ReplenishServer& server) {
        std::lock_guard<std::mutex> lock(script_mutex);
        const bool first = std::count(seen.begin(), seen.end(),
                                      server.cbs_key) == 0;
        seen.push_back(server.cbs_key);
        if (!first)
            return window_ending_in(LONG_PERIOD_NS);
        if (server.cbs_key == KEY_A)
            return window_ending_in(300 * NS_PER_MS);
        if (server.cbs_key == KEY_B)
            return window_ending_in(100 * NS_PER_MS);
        return window_ending_in(200 * NS_PER_MS);
    });
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);
    replenisher.start();

    replenisher.set_servers(
        {make_server(KEY_A), make_server(KEY_B), make_server(KEY_C)});
    const bool six_kicks = kicker.wait_for_kicks(6);
    replenisher.stop();

    ASSERT_TRUE(six_kicks);
    const std::vector<KickRecord> records = kicker.records();
    EXPECT_EQ(records[3].key, KEY_B);
    EXPECT_EQ(records[4].key, KEY_C);
    EXPECT_EQ(records[5].key, KEY_A);
}

TEST(ReplenisherTest, RearmsFromReturnedReplenishAt)
{
    constexpr uint64_t WINDOW_NS = 60 * NS_PER_MS;
    uint64_t window_end_ns = 0;
    FakeKicker kicker([&](const ReplenishServer&) {
        if (window_end_ns != 0)
            return window_ending_in(LONG_PERIOD_NS);
        const ReplenishSnapshot snapshot = window_ending_in(WINDOW_NS);
        window_end_ns = snapshot.replenish_at_ns;
        return snapshot;
    });
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);
    replenisher.start();

    replenisher.set_servers({make_server(KEY_A)});
    const bool second_check = kicker.wait_for_kicks(2);
    replenisher.stop();

    ASSERT_TRUE(second_check);
    const std::vector<KickRecord> records = kicker.records();
    EXPECT_GE(records[1].at_ns, window_end_ns);  // not before the window end
    EXPECT_LT(records[1].at_ns, window_end_ns + 1000 * NS_PER_MS);
}

TEST(ReplenisherTest, RetriesWhileDueButNotPromoted)
{
    constexpr size_t RETRIES = 10;
    FakeKicker kicker(
        [](const ReplenishServer&) { return due_but_not_promoted(); });
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);
    replenisher.start();

    replenisher.set_servers({make_server(KEY_A)});  // period: 10 s
    const bool retried = kicker.wait_for_kicks(RETRIES);
    replenisher.stop();

    ASSERT_TRUE(retried);  // far sooner than one period
    const std::vector<KickRecord> records = kicker.records();
    for (size_t i = 1; i < RETRIES; i++)
        EXPECT_GE(records[i].at_ns - records[i - 1].at_ns, RETRY_NS) << i;
    // 9 retries at 1 ms each; the bound leaves room for a loaded machine
    EXPECT_LT(records[RETRIES - 1].at_ns - records[0].at_ns, 500 * NS_PER_MS);
}

TEST(ReplenisherTest, SwapOnTableChangeWakesLoop)
{
    FakeKicker kicker([](const ReplenishServer&) {
        return window_ending_in(LONG_PERIOD_NS);
    });
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);
    replenisher.start();
    replenisher.set_servers({make_server(KEY_A)});
    ASSERT_TRUE(kicker.wait_for_kicks_of(KEY_A, 1));  // now waits ~10 s

    replenisher.set_servers({make_server(KEY_B)});
    const bool new_server_checked = kicker.wait_for_kicks_of(KEY_B, 1);
    settle(20 * NS_PER_MS);
    replenisher.stop();

    EXPECT_TRUE(new_server_checked);
    EXPECT_EQ(kicker.count_of(KEY_A), 1u);  // the old table is gone
}

TEST(ReplenisherTest, SwapDropsServersWaitingInTheHeap)
{
    FakeKicker kicker([](const ReplenishServer& server) {
        return server.cbs_key == KEY_A ? window_ending_in(300 * NS_PER_MS)
                                       : due_but_not_promoted();
    });
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);
    replenisher.start();
    replenisher.set_servers({make_server(KEY_A)});
    ASSERT_TRUE(kicker.wait_for_kicks_of(KEY_A, 1));

    replenisher.set_servers({make_server(KEY_B)});
    const bool b_keeps_going = kicker.wait_for_kicks_of(KEY_B, 400);
    replenisher.stop();

    EXPECT_TRUE(b_keeps_going);  // at 1 ms per retry, past A's 300 ms
    EXPECT_EQ(kicker.count_of(KEY_A), 1u);
}

// Six servers with window ends 100 ms apart. After the one with the earliest
// end is removed, the others must still be checked in window-end order.
TEST(ReplenisherTest, RemoveKeepsCheckOrderOfTheOthers)
{
    constexpr size_t SERVERS = 6;
    constexpr uint64_t SPACING_NS = 100 * NS_PER_MS;
    std::mutex script_mutex;
    std::vector<uint64_t> seen;
    FakeKicker kicker([&](const ReplenishServer& server) {
        std::lock_guard<std::mutex> lock(script_mutex);
        const bool first = std::count(seen.begin(), seen.end(),
                                      server.cbs_key) == 0;
        seen.push_back(server.cbs_key);
        // key k (1..6): window ends k * 100 ms after its first check
        return first ? window_ending_in(server.cbs_key * SPACING_NS)
                     : window_ending_in(LONG_PERIOD_NS);
    });
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);
    replenisher.start();
    replenisher.set_servers({make_server(4), make_server(1), make_server(6),
                             make_server(3), make_server(5), make_server(2)});
    ASSERT_TRUE(kicker.wait_for_kicks(SERVERS));

    replenisher.remove(1);
    const bool second_round = kicker.wait_for_kicks(2 * SERVERS - 1);
    replenisher.stop();

    ASSERT_TRUE(second_round);
    const std::vector<KickRecord> records = kicker.records();
    for (size_t i = 0; i < SERVERS - 1; i++)
        EXPECT_EQ(records[SERVERS + i].key, i + 2) << "check " << i;
}

TEST(ReplenisherTest, ConcurrentStartAndStopLeaveAConsistentState)
{
    constexpr int ROUNDS = 200;
    FakeKicker kicker(
        [](const ReplenishServer&) { return due_but_not_promoted(); });
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);
    replenisher.set_servers({make_server(KEY_A)});

    std::thread starter([&] {
        for (int i = 0; i < ROUNDS; i++)
            replenisher.start();
    });
    std::thread stopper([&] {
        for (int i = 0; i < ROUNDS; i++)
            replenisher.stop();
    });
    starter.join();
    stopper.join();
    replenisher.stop();
    const size_t kicks_after_stop = kicker.records().size();
    settle(20 * NS_PER_MS);

    EXPECT_EQ(kicker.records().size(), kicks_after_stop);  // loop is gone
    EXPECT_TRUE(replenisher.start());                      // and restartable
    replenisher.stop();
}

TEST(ReplenisherTest, SwapDuringKickDropsTheInflightServer)
{
    FakeKicker kicker(
        [](const ReplenishServer&) { return due_but_not_promoted(); });
    kicker.block_kicks_of(KEY_A);
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);
    replenisher.start();
    replenisher.set_servers({make_server(KEY_A)});
    ASSERT_TRUE(kicker.wait_until_inside_blocked_kick());

    replenisher.set_servers({make_server(KEY_B)});
    kicker.release_blocked_kick();
    const bool new_server_checked = kicker.wait_for_kicks_of(KEY_B, 3);
    replenisher.stop();

    EXPECT_TRUE(new_server_checked);
    EXPECT_EQ(kicker.count_of(KEY_A), 1u);  // not pushed back into the new set
}

TEST(ReplenisherTest, RemoveDuringKickDoesNotPushBack)
{
    FakeKicker kicker(
        [](const ReplenishServer&) { return due_but_not_promoted(); });
    kicker.block_kicks_of(KEY_A);
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);
    replenisher.start();
    replenisher.set_servers({make_server(KEY_A), make_server(KEY_B)});
    ASSERT_TRUE(kicker.wait_until_inside_blocked_kick());

    replenisher.remove(KEY_A);
    kicker.release_blocked_kick();
    // B is retried every ms; a pushed-back A would be retried in between.
    const bool loop_went_on = kicker.wait_for_kicks_of(KEY_B, 10);
    replenisher.stop();

    EXPECT_TRUE(loop_went_on);
    EXPECT_EQ(kicker.count_of(KEY_A), 1u);
}

TEST(ReplenisherTest, RemoveOfOtherServerKeepsInflightServer)
{
    FakeKicker kicker([](const ReplenishServer& server) {
        return server.cbs_key == KEY_A ? due_but_not_promoted()
                                       : window_ending_in(LONG_PERIOD_NS);
    });
    kicker.block_kicks_of(KEY_A);
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);
    replenisher.start();
    replenisher.set_servers({make_server(KEY_A), make_server(KEY_B)});
    ASSERT_TRUE(kicker.wait_until_inside_blocked_kick());

    replenisher.remove(KEY_B);
    kicker.release_blocked_kick();
    const bool a_retried = kicker.wait_for_kicks_of(KEY_A, 3);
    replenisher.stop();

    EXPECT_TRUE(a_retried);  // A kept its schedule
    EXPECT_LE(kicker.count_of(KEY_B), 1u);
}

TEST(ReplenisherTest, RemovedServerIsNotCheckedAgain)
{
    FakeKicker kicker([](const ReplenishServer& server) {
        return server.cbs_key == KEY_A ? window_ending_in(300 * NS_PER_MS)
                                       : due_but_not_promoted();
    });
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);
    replenisher.start();
    replenisher.set_servers({make_server(KEY_A), make_server(KEY_B)});
    ASSERT_TRUE(kicker.wait_for_kicks_of(KEY_A, 1));

    replenisher.remove(KEY_A);  // waiting in the heap for its window end
    const bool b_keeps_going = kicker.wait_for_kicks_of(KEY_B, 400);
    replenisher.stop();

    EXPECT_TRUE(b_keeps_going);  // at 1 ms per retry, past A's 300 ms
    EXPECT_EQ(kicker.count_of(KEY_A), 1u);
}

TEST(ReplenisherTest, StopWhileKickIsInFlightReturns)
{
    FakeKicker kicker(
        [](const ReplenishServer&) { return due_but_not_promoted(); });
    kicker.block_kicks_of(KEY_A);
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);
    replenisher.start();
    replenisher.set_servers({make_server(KEY_A)});
    ASSERT_TRUE(kicker.wait_until_inside_blocked_kick());

    std::thread stopper([&] { replenisher.stop(); });
    settle(10 * NS_PER_MS);
    kicker.release_blocked_kick();
    stopper.join();

    EXPECT_EQ(kicker.count_of(KEY_A), 1u);
}

TEST(ReplenisherTest, DestructorStopsRunningLoop)
{
    FakeKicker kicker(
        [](const ReplenishServer&) { return due_but_not_promoted(); });
    {
        Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);
        replenisher.start();
        replenisher.set_servers({make_server(KEY_A)});
        ASSERT_TRUE(kicker.wait_for_kicks(2));
    }
    const size_t kicks_at_destruction = kicker.records().size();

    settle(20 * NS_PER_MS);

    EXPECT_EQ(kicker.records().size(), kicks_at_destruction);
}

TEST(ReplenisherTest, CanBeRestartedAfterStop)
{
    FakeKicker kicker([](const ReplenishServer&) {
        return window_ending_in(LONG_PERIOD_NS);
    });
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);
    replenisher.start();
    replenisher.stop();

    const bool restarted = replenisher.start();
    replenisher.set_servers({make_server(KEY_A)});
    const bool checked = kicker.wait_for_kicks(1);
    replenisher.stop();

    EXPECT_TRUE(restarted);
    EXPECT_TRUE(checked);
}

// ---- How late the loop thread wakes up ---------------------------------------

TEST(WakeLatenessTest, TimeAfterTheDueTimeIsTheLateness)
{
    EXPECT_EQ(wake_lateness_ns(/*now_ns=*/1500, /*due_ns=*/1000), 500u);
}

TEST(WakeLatenessTest, WakeAtOrBeforeTheDueTimeIsNotLate)
{
    EXPECT_EQ(wake_lateness_ns(/*now_ns=*/1000, /*due_ns=*/1000), 0u);
    EXPECT_EQ(wake_lateness_ns(/*now_ns=*/900, /*due_ns=*/1000), 0u);
}

TEST(ReplenisherTest, NoCheckMeansNoWakeLateness)
{
    FakeKicker kicker(
        [](const ReplenishServer&) { return window_ending_in(NS_PER_MS); });
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);

    EXPECT_EQ(replenisher.max_wake_late_ns(), 0u);
}

// The value separates "the thread woke up late" from "the kernel promoted
// late" when a target run shows a late promotion.
TEST(ReplenisherTest, ReportsTheLargestWakeLatenessOfItsChecks)
{
    constexpr size_t CHECKS = 3;
    FakeKicker kicker(
        [](const ReplenishServer&) { return window_ending_in(NS_PER_MS); });
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);
    replenisher.start();

    replenisher.set_servers({make_server(KEY_A)});
    const bool seen = kicker.wait_for_kicks(CHECKS);
    replenisher.stop();

    ASSERT_TRUE(seen);
    EXPECT_GT(replenisher.max_wake_late_ns(), 0u);
    EXPECT_LT(replenisher.max_wake_late_ns(), 5000 * NS_PER_MS);
}

// ---- Slowing down retries without effect -----------------------------------

TEST(ReplenisherTest, UnansweredKicksSlowDownToOneCheckPerPeriod)
{
    constexpr uint64_t SLOW_PERIOD_NS = 300 * NS_PER_MS;
    constexpr size_t FAST_CHECKS = FAST_RETRIES + 1;  // first check + retries
    FakeKicker kicker(
        [](const ReplenishServer&) { return kicked_but_not_promoted(); });
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);
    replenisher.start();

    replenisher.set_servers({make_server(KEY_A, SLOW_PERIOD_NS)});
    const bool fast_checks_seen = kicker.wait_for_kicks(FAST_CHECKS);
    const bool slow_check_seen = kicker.wait_for_kicks(FAST_CHECKS + 1);
    replenisher.stop();

    ASSERT_TRUE(fast_checks_seen);
    ASSERT_TRUE(slow_check_seen);
    const std::vector<KickRecord> records = kicker.records();
    for (size_t i = 1; i < FAST_CHECKS; i++)
        EXPECT_GE(records[i].at_ns - records[i - 1].at_ns, RETRY_NS) << i;
    const uint64_t slow_gap_ns =
        records[FAST_CHECKS].at_ns - records[FAST_CHECKS - 1].at_ns;
    EXPECT_GE(slow_gap_ns, SLOW_PERIOD_NS);
    // Upper bound with room for a loaded machine. The exact value is pinned
    // by RetryTimeTest.AfterTheFastRetriesOneCheckPerPeriod.
    EXPECT_LT(slow_gap_ns, 3 * SLOW_PERIOD_NS);
    EXPECT_EQ(replenisher.slowed_down_servers(), 1u);
}

TEST(ReplenisherTest, KicksHeldBackByTtSlotNeverSlowDown)
{
    constexpr size_t CHECKS = FAST_RETRIES + 5;
    FakeKicker kicker(
        [](const ReplenishServer&) { return due_but_not_promoted(); });
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);
    replenisher.start();

    replenisher.set_servers({make_server(KEY_A)});  // period: 10 s
    const bool all_fast = kicker.wait_for_kicks(CHECKS);
    replenisher.stop();

    EXPECT_TRUE(all_fast);  // a slow check would come after 10 s
    EXPECT_EQ(replenisher.slowed_down_servers(), 0u);
}

// A server that was slowed down gets its fast retries back once it has been
// promoted: the next throttle episode is a new one.
TEST(ReplenisherTest, PromotionGivesTheFastRetriesBack)
{
    constexpr uint64_t SLOW_PERIOD_NS = 400 * NS_PER_MS;
    constexpr size_t SLOW_CHECK = FAST_RETRIES + 2;  // 1-based index
    std::mutex mutex;
    size_t checks = 0;
    FakeKicker kicker([&](const ReplenishServer&) {
        std::lock_guard<std::mutex> lock(mutex);
        ++checks;
        if (checks == SLOW_CHECK)
            return window_ending_in(20 * NS_PER_MS);  // promoted meanwhile
        return kicked_but_not_promoted();
    });
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);
    replenisher.start();

    replenisher.set_servers({make_server(KEY_A, SLOW_PERIOD_NS)});
    const bool seen = kicker.wait_for_kicks(SLOW_CHECK + 2);
    replenisher.stop();

    ASSERT_TRUE(seen);
    const std::vector<KickRecord> records = kicker.records();
    // records[SLOW_CHECK] is the check at the new window end; the one after
    // it is a fast retry again, not a check one period later.
    EXPECT_LT(records[SLOW_CHECK + 1].at_ns - records[SLOW_CHECK].at_ns,
              SLOW_PERIOD_NS / 2);
}

// A server that was slowed down and whose window then ends during a TT
// slot: the retry is what promotes it when the slot ends, so it comes after
// REPLENISH_RETRY_NS and not after one period.
TEST(ReplenisherTest, SlowedServerHeldBackByTtSlotIsRetriedFast)
{
    constexpr uint64_t SLOW_PERIOD_NS = 400 * NS_PER_MS;
    constexpr size_t SLOW_CHECK = FAST_RETRIES + 2;  // 1-based index
    std::mutex mutex;
    size_t checks = 0;
    FakeKicker kicker([&](const ReplenishServer&) {
        std::lock_guard<std::mutex> lock(mutex);
        ++checks;
        if (checks >= SLOW_CHECK)
            return due_but_not_promoted();  // a TT slot holds the kick back
        return kicked_but_not_promoted();
    });
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);
    replenisher.start();

    replenisher.set_servers({make_server(KEY_A, SLOW_PERIOD_NS)});
    const bool seen = kicker.wait_for_kicks(SLOW_CHECK + 1);
    replenisher.stop();

    ASSERT_TRUE(seen);
    const std::vector<KickRecord> records = kicker.records();
    // records[SLOW_CHECK - 1] is the held-back check of the slowed server.
    EXPECT_LT(records[SLOW_CHECK].at_ns - records[SLOW_CHECK - 1].at_ns,
              SLOW_PERIOD_NS / 2);
    EXPECT_EQ(replenisher.slowed_down_servers(), 1u);
}

// The count belongs to the loop, like the next check time: whatever a
// caller passes in is replaced.
TEST(ReplenisherTest, NewTableStartsEveryServerWithFastRetries)
{
    constexpr uint64_t SLOW_PERIOD_NS = 10000 * NS_PER_MS;
    constexpr size_t FAST_CHECKS = FAST_RETRIES + 1;
    FakeKicker kicker(
        [](const ReplenishServer&) { return kicked_but_not_promoted(); });
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);
    replenisher.start();
    ReplenishServer server = make_server(KEY_A, SLOW_PERIOD_NS);
    server.fruitless_checks = FAST_RETRIES + 5;

    replenisher.set_servers({server});
    const bool fast = kicker.wait_for_kicks(FAST_CHECKS);
    replenisher.stop();

    EXPECT_TRUE(fast);  // a slow check would come after 10 s
}
