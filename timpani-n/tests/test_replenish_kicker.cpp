// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Host tests for timpani-n/src/replenish_kicker.{h,cpp} and
// bpf_replenish_port.h: the kick backend of the Replenisher that runs the
// BPF program timpani_replenish_kick. The program itself is replaced by a
// fake port; its decision rule is tested in test_job_fsm.cpp.

#include <gtest/gtest.h>

#include <time.h>

#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <functional>
#include <map>
#include <mutex>
#include <optional>
#include <utility>
#include <vector>

#include "bpf_loader.h"
#include "bpf_replenish_port.h"
#include "replenish_kicker.h"
#include "replenisher.h"

namespace
{

using timpani::node::BpfLoader;
using timpani::node::BpfReplenishKickPort;
using timpani::node::CbsServerCpus;
using timpani::node::ProgramReplenishKicker;
using timpani::node::RemovalKick;
using timpani::node::ReplenishKickPort;
using timpani::node::ReplenishServer;
using timpani::node::ReplenishSnapshot;
using timpani::node::Replenisher;
using timpani::node::kick_after_removal;
using timpani::node::kick_after_removals;
using timpani::node::make_replenish_server;

constexpr uint64_t NS_PER_US = 1000ULL;
constexpr uint64_t NS_PER_MS = 1000000ULL;
constexpr uint64_t KEY = 0xABCDEF0123456789ULL;
constexpr uint32_t CPU = 3;
constexpr uint32_t PERIOD_US = 18000;
constexpr uint64_t ISOLATED_2_3 = (1ULL << 2) | (1ULL << 3);
constexpr uint64_t LONG_PERIOD_NS = 10000 * NS_PER_MS;  // never due in a test
constexpr auto WAIT_TIMEOUT = std::chrono::seconds(5);
constexpr auto QUIET_TIME = std::chrono::milliseconds(50);

uint64_t mono_now_ns()
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return static_cast<uint64_t>(ts.tv_sec) * 1000000000ULL +
           static_cast<uint64_t>(ts.tv_nsec);
}

ReplenishServer make_server(uint64_t period_ns = PERIOD_US * NS_PER_US)
{
    return ReplenishServer{KEY, CPU, period_ns, /*next_ns=*/0,
                           /*fruitless_checks=*/0};
}

// Stands in for the BPF program: records the context it was run with and
// lets a script fill the output fields.
class FakePort : public ReplenishKickPort
{
public:
    using Script = std::function<bool(::ReplenishKickArgs&)>;

    explicit FakePort(Script script) : script_(std::move(script)) {}

    bool run_replenish_kick(::ReplenishKickArgs& args) override
    {
        std::lock_guard<std::mutex> lock(mutex_);
        seen_.push_back(args);
        run_times_ns_.push_back(mono_now_ns());
        changed_.notify_all();
        return script_(args);
    }

    std::vector<uint64_t> run_times_ns() const
    {
        std::lock_guard<std::mutex> lock(mutex_);
        return run_times_ns_;
    }

    // True if a run beyond `count` arrives within `time`.
    bool more_runs_than(size_t count, std::chrono::milliseconds time) const
    {
        std::unique_lock<std::mutex> lock(mutex_);
        return changed_.wait_for(lock, time,
                                 [&] { return seen_.size() > count; });
    }

    std::vector<::ReplenishKickArgs> seen() const
    {
        std::lock_guard<std::mutex> lock(mutex_);
        return seen_;
    }

    bool wait_for_runs(size_t count) const
    {
        std::unique_lock<std::mutex> lock(mutex_);
        return changed_.wait_for(lock, WAIT_TIMEOUT,
                                 [&] { return seen_.size() >= count; });
    }

private:
    Script script_;
    mutable std::mutex mutex_;
    mutable std::condition_variable changed_;
    std::vector<::ReplenishKickArgs> seen_;
    std::vector<uint64_t> run_times_ns_;
};

bool report_nothing(::ReplenishKickArgs&)
{
    return true;
}

}  // namespace

// ---- ProgramReplenishKicker::kick -----------------------------------------

TEST(ProgramReplenishKickerTest, RunsProgramWithKeyAndCpuOfServer)
{
    FakePort port(report_nothing);
    ProgramReplenishKicker kicker(port);

    kicker.kick(make_server());

    const std::vector<::ReplenishKickArgs> seen = port.seen();
    ASSERT_EQ(seen.size(), 1u);
    EXPECT_EQ(seen[0].cbs_key, KEY);
    EXPECT_EQ(seen[0].cpu, CPU);
}

TEST(ProgramReplenishKickerTest, OutputFieldsAreClearedBeforeTheRun)
{
    FakePort port(report_nothing);
    ProgramReplenishKicker kicker(port);

    kicker.kick(make_server());

    const ::ReplenishKickArgs seen = port.seen().at(0);
    EXPECT_EQ(seen.throttled, 0u);
    EXPECT_EQ(seen.remaining_us, 0u);
    EXPECT_EQ(seen.kicked, 0u);
    EXPECT_EQ(seen.replenish_at_ns, 0u);
}

TEST(ProgramReplenishKickerTest, SnapshotCarriesWhatTheProgramReported)
{
    FakePort port([](::ReplenishKickArgs& args) {
        args.throttled = 1;
        args.remaining_us = 0;
        args.replenish_at_ns = 5 * NS_PER_MS;
        args.kicked = 1;
        return true;
    });
    ProgramReplenishKicker kicker(port);

    const ReplenishSnapshot snapshot = kicker.kick(make_server());

    EXPECT_TRUE(snapshot.valid);
    EXPECT_TRUE(snapshot.throttled);
    EXPECT_EQ(snapshot.remaining_us, 0u);
    EXPECT_EQ(snapshot.replenish_at_ns, 5 * NS_PER_MS);
}

// The Replenisher counts a kick that was sent and not answered, and never
// one that was not sent: the snapshot has to say which it was.
TEST(ProgramReplenishKickerTest, SnapshotSaysWhetherTheCpuWasKicked)
{
    bool kicked = true;
    FakePort port([&kicked](::ReplenishKickArgs& args) {
        args.throttled = 1;
        args.replenish_at_ns = 5 * NS_PER_MS;
        args.kicked = kicked ? 1 : 0;
        return true;
    });
    ProgramReplenishKicker kicker(port);

    const ReplenishSnapshot with_kick = kicker.kick(make_server());
    kicked = false;
    const ReplenishSnapshot held_back = kicker.kick(make_server());

    EXPECT_TRUE(with_kick.kicked);
    EXPECT_FALSE(held_back.kicked);
}

TEST(ProgramReplenishKickerTest, SnapshotOfServerWithBudget)
{
    FakePort port([](::ReplenishKickArgs& args) {
        args.throttled = 0;
        args.remaining_us = 1500;
        args.replenish_at_ns = 7 * NS_PER_MS;
        return true;
    });
    ProgramReplenishKicker kicker(port);

    const ReplenishSnapshot snapshot = kicker.kick(make_server());

    EXPECT_TRUE(snapshot.valid);
    EXPECT_FALSE(snapshot.throttled);
    EXPECT_EQ(snapshot.remaining_us, 1500u);
    EXPECT_EQ(snapshot.replenish_at_ns, 7 * NS_PER_MS);
}

// A run that failed says nothing about the server: whatever the context
// holds must not be taken for its state.
TEST(ProgramReplenishKickerTest, FailedRunGivesInvalidSnapshot)
{
    FakePort port([](::ReplenishKickArgs& args) {
        args.throttled = 1;
        args.remaining_us = 99;
        args.replenish_at_ns = 5 * NS_PER_MS;
        return false;
    });
    ProgramReplenishKicker kicker(port);

    const ReplenishSnapshot snapshot = kicker.kick(make_server());

    EXPECT_FALSE(snapshot.valid);
    EXPECT_FALSE(snapshot.throttled);
    EXPECT_FALSE(snapshot.kicked);
    EXPECT_EQ(snapshot.remaining_us, 0u);
    EXPECT_EQ(snapshot.replenish_at_ns, 0u);
}

// The kick runs on the Replenisher thread and must not write a log there.
// Failures are counted for another thread to report.
TEST(ProgramReplenishKickerTest, FailedRunsAreCounted)
{
    bool answer = false;
    FakePort port([&answer](::ReplenishKickArgs&) { return answer; });
    ProgramReplenishKicker kicker(port);
    EXPECT_EQ(kicker.failed_runs(), 0u);

    kicker.kick(make_server());
    kicker.kick(make_server());
    answer = true;
    kicker.kick(make_server());

    EXPECT_EQ(kicker.failed_runs(), 2u);
}

// ---- ProgramReplenishKicker::probe ----------------------------------------

// What the daemon logs about the backend: how often the program ran and
// how often it asked a CPU to reschedule.
TEST(ProgramReplenishKickerTest, RunsAndSentKicksAreCounted)
{
    bool kicked = true;
    FakePort port([&kicked](::ReplenishKickArgs& args) {
        args.throttled = 1;
        args.kicked = kicked ? 1 : 0;
        return true;
    });
    ProgramReplenishKicker kicker(port);

    kicker.kick(make_server());
    kicked = false;
    kicker.kick(make_server());
    kicker.kick(make_server());

    EXPECT_EQ(kicker.runs(), 3u);
    EXPECT_EQ(kicker.kicks_sent(), 1u);
}

TEST(ProgramReplenishKickerTest, FailedRunIsARunWithoutAKick)
{
    FakePort port([](::ReplenishKickArgs& args) {
        args.kicked = 1;  // not valid when the run fails
        return false;
    });
    ProgramReplenishKicker kicker(port);

    kicker.kick(make_server());

    EXPECT_EQ(kicker.runs(), 1u);
    EXPECT_EQ(kicker.kicks_sent(), 0u);
    EXPECT_EQ(kicker.failed_runs(), 1u);
}

TEST(ProgramReplenishKickerTest, ProbeIsNotCountedAsARun)
{
    FakePort port([](::ReplenishKickArgs&) { return true; });
    ProgramReplenishKicker kicker(port);

    kicker.probe();

    EXPECT_EQ(kicker.runs(), 0u);
    EXPECT_EQ(kicker.kicks_sent(), 0u);
}

TEST(ProgramReplenishKickerTest, ProbeRunsProgramOnceForNoServer)
{
    FakePort port(report_nothing);
    ProgramReplenishKicker kicker(port);

    EXPECT_TRUE(kicker.probe());

    const std::vector<::ReplenishKickArgs> seen = port.seen();
    ASSERT_EQ(seen.size(), 1u);
    EXPECT_EQ(seen[0].cbs_key, ProgramReplenishKicker::PROBE_CBS_KEY);
    EXPECT_EQ(seen[0].cpu, ProgramReplenishKicker::PROBE_CPU);
}

TEST(ProgramReplenishKickerTest, ProbeFailsWhenProgramCannotRun)
{
    FakePort port([](::ReplenishKickArgs&) { return false; });
    ProgramReplenishKicker kicker(port);

    EXPECT_FALSE(kicker.probe());
}

// The probe must not kick: it names a CPU number no machine has.
TEST(ProgramReplenishKickerTest, ProbeCpuIsOutsideTheCpuMaskRange)
{
    EXPECT_GE(ProgramReplenishKicker::PROBE_CPU, 64u);
}

// ---- kick_after_removal (issue #82) ---------------------------------------

// After a CBS registration is deleted, the program is run once for the
// removed server so that its CPU scans its throttled queue again.

TEST(KickAfterRemovalTest, RunsProgramOnceWithKeyAndCpu)
{
    FakePort port(report_nothing);

    kick_after_removal(port, KEY, CPU);

    const std::vector<::ReplenishKickArgs> seen = port.seen();
    ASSERT_EQ(seen.size(), 1u);
    EXPECT_EQ(seen[0].cbs_key, KEY);
    EXPECT_EQ(seen[0].cpu, CPU);
    EXPECT_EQ(seen[0].kicked, 0u);
}

TEST(KickAfterRemovalTest, ReportsTheKick)
{
    FakePort port([](::ReplenishKickArgs& args) {
        args.kicked = 1;
        return true;
    });

    EXPECT_EQ(kick_after_removal(port, KEY, CPU), RemovalKick::Kicked);
}

// The program sends no kick to a CPU without L2 queues, or for a key that
// is registered again.
TEST(KickAfterRemovalTest, RunWithoutKickIsReportedAsNotKicked)
{
    FakePort port(report_nothing);

    EXPECT_EQ(kick_after_removal(port, KEY, CPU), RemovalKick::NotKicked);
}

TEST(KickAfterRemovalTest, FailedRunIsReported)
{
    FakePort port([](::ReplenishKickArgs& args) {
        args.kicked = 1;  // not valid after a failed run
        return false;
    });

    EXPECT_EQ(kick_after_removal(port, KEY, CPU), RemovalKick::RunFailed);
}

// The counters of the backup replenisher stay about the servers it watches.
TEST(KickAfterRemovalTest, IsNotCountedAsARunOfTheKicker)
{
    FakePort port([](::ReplenishKickArgs& args) {
        args.kicked = 1;
        return true;
    });
    ProgramReplenishKicker kicker(port);

    kick_after_removal(port, KEY, CPU);

    EXPECT_EQ(kicker.runs(), 0u);
    EXPECT_EQ(kicker.kicks_sent(), 0u);
    EXPECT_EQ(kicker.failed_runs(), 0u);
}

// ---- kick_after_removals (issue #82, all removed servers of a table) ------

namespace
{

constexpr uint64_t OTHER_KEY = 0x1122334455667788ULL;
constexpr uint32_t OTHER_CPU = 2;

}  // namespace

TEST(KickAfterRemovalsTest, RunsProgramOncePerServerWithItsOwnCpu)
{
    FakePort port(report_nothing);
    const CbsServerCpus removed = {{KEY, CPU}, {OTHER_KEY, OTHER_CPU}};

    kick_after_removals(port, removed);

    const std::vector<::ReplenishKickArgs> seen = port.seen();
    ASSERT_EQ(seen.size(), 2u);
    CbsServerCpus seen_cpus;
    for (const ::ReplenishKickArgs& args : seen) {
        seen_cpus[args.cbs_key] = args.cpu;
    }
    EXPECT_EQ(seen_cpus, removed);
}

TEST(KickAfterRemovalsTest, NoServerRunsNothing)
{
    FakePort port(report_nothing);

    const CbsServerCpus failed = kick_after_removals(port, {});

    EXPECT_TRUE(port.seen().empty());
    EXPECT_TRUE(failed.empty());
}

// A run that sends no kick is no failure: the CPU may not be isolated.
TEST(KickAfterRemovalsTest, RunsThatWorkedAreNotListed)
{
    bool kick_next = true;
    FakePort port([&kick_next](::ReplenishKickArgs& args) {
        args.kicked = kick_next ? 1 : 0;
        kick_next = !kick_next;
        return true;
    });

    const CbsServerCpus failed =
        kick_after_removals(port, {{KEY, CPU}, {OTHER_KEY, OTHER_CPU}});

    EXPECT_TRUE(failed.empty());
}

TEST(KickAfterRemovalsTest, ListsServersWhoseRunFailed)
{
    FakePort port(
        [](::ReplenishKickArgs& args) { return args.cbs_key != OTHER_KEY; });

    const CbsServerCpus failed =
        kick_after_removals(port, {{KEY, CPU}, {OTHER_KEY, OTHER_CPU}});

    const CbsServerCpus expected = {{OTHER_KEY, OTHER_CPU}};
    EXPECT_EQ(failed, expected);
}

// ---- make_replenish_server -------------------------------------------------

TEST(MakeReplenishServerTest, ConvertsPeriodToNanoseconds)
{
    const std::optional<ReplenishServer> server =
        make_replenish_server(KEY, CPU, PERIOD_US, ISOLATED_2_3);

    ASSERT_TRUE(server.has_value());
    EXPECT_EQ(server->cbs_key, KEY);
    EXPECT_EQ(server->cpu, CPU);
    EXPECT_EQ(server->period_ns, 18 * NS_PER_MS);
}

TEST(MakeReplenishServerTest, LongestPeriodDoesNotOverflow)
{
    const std::optional<ReplenishServer> server =
        make_replenish_server(KEY, CPU, 0xffffffffu, ISOLATED_2_3);

    ASSERT_TRUE(server.has_value());
    EXPECT_EQ(server->period_ns, 0xffffffffULL * NS_PER_US);
}

// The BPF program kicks isolated CPUs only; a server elsewhere would be
// looked at for ever without effect.
TEST(MakeReplenishServerTest, RejectsCpuThatIsNotIsolated)
{
    EXPECT_FALSE(
        make_replenish_server(KEY, 1, PERIOD_US, ISOLATED_2_3).has_value());
}

TEST(MakeReplenishServerTest, RejectsCpuOutsideTheMaskRange)
{
    EXPECT_FALSE(
        make_replenish_server(KEY, 64, PERIOD_US, ~0ULL).has_value());
    EXPECT_FALSE(
        make_replenish_server(KEY, 0xffffffffu, PERIOD_US, ~0ULL).has_value());
}

TEST(MakeReplenishServerTest, AcceptsHighestCpuOfTheMask)
{
    EXPECT_TRUE(
        make_replenish_server(KEY, 63, PERIOD_US, 1ULL << 63).has_value());
}

// Without a window length there is no time to look at the server again.
TEST(MakeReplenishServerTest, RejectsZeroPeriod)
{
    EXPECT_FALSE(make_replenish_server(KEY, CPU, 0, ISOLATED_2_3).has_value());
}

// ---- BpfReplenishKickPort --------------------------------------------------

// bpf_loader.cpp needs the BPF skeleton and libbpf, so the members used here
// are defined in this file. They record the call and answer as scripted.
namespace
{

struct LoaderCalls {
    int runs = 0;
    ::ReplenishKickArgs last = {};
    bool answer = true;
};

LoaderCalls g_loader_calls;

}  // namespace

namespace timpani
{
namespace node
{

BpfLoader::BpfLoader()
    : active_map_idx_(0),
      isolated_cpu_mask_(0),
      banking_enabled_(false),
      skel_(nullptr)
{
}

BpfLoader::~BpfLoader() = default;

bool BpfLoader::run_replenish_kick(::ReplenishKickArgs& args)
{
    ++g_loader_calls.runs;
    g_loader_calls.last = args;
    args.throttled = 1;
    args.replenish_at_ns = 42;
    return g_loader_calls.answer;
}

}  // namespace node
}  // namespace timpani

TEST(BpfReplenishKickPortTest, ForwardsContextAndResultOfTheLoader)
{
    g_loader_calls = LoaderCalls{};
    BpfLoader loader;
    BpfReplenishKickPort port(loader);
    ::ReplenishKickArgs args = {};
    args.cbs_key = KEY;
    args.cpu = CPU;

    const bool ok = port.run_replenish_kick(args);

    EXPECT_TRUE(ok);
    EXPECT_EQ(g_loader_calls.runs, 1);
    EXPECT_EQ(g_loader_calls.last.cbs_key, KEY);
    EXPECT_EQ(g_loader_calls.last.cpu, CPU);
    EXPECT_EQ(args.throttled, 1u);
    EXPECT_EQ(args.replenish_at_ns, 42u);
}

TEST(BpfReplenishKickPortTest, ForwardsFailureOfTheLoader)
{
    g_loader_calls = LoaderCalls{};
    g_loader_calls.answer = false;
    BpfLoader loader;
    BpfReplenishKickPort port(loader);
    ::ReplenishKickArgs args = {};

    EXPECT_FALSE(port.run_replenish_kick(args));
}

// ---- Replenisher with the program backend ----------------------------------

// A throttled server whose window has ended is looked at again after the
// retry time, not after its period (10 s here, so a period-based check
// could not produce the runs in time), and no longer once the program
// reports that it was promoted.
TEST(ReplenisherWithProgramKickerTest, DueServerIsRunAgainUntilPromoted)
{
    constexpr size_t RUNS_UNTIL_PROMOTED = 3;
    size_t runs = 0;
    FakePort port([&runs](::ReplenishKickArgs& args) {
        ++runs;  // under the lock of FakePort
        const bool promoted = runs >= RUNS_UNTIL_PROMOTED;
        args.throttled = promoted ? 0 : 1;
        args.remaining_us = promoted ? 2000 : 0;
        args.replenish_at_ns = 1;  // long ago on the monotonic clock
        return true;
    });
    ProgramReplenishKicker kicker(port);
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);
    ASSERT_TRUE(replenisher.start());

    replenisher.set_servers({make_server(LONG_PERIOD_NS)});

    ASSERT_TRUE(port.wait_for_runs(RUNS_UNTIL_PROMOTED));
    EXPECT_FALSE(port.more_runs_than(RUNS_UNTIL_PROMOTED, QUIET_TIME));
    replenisher.stop();
    const std::vector<uint64_t> times = port.run_times_ns();
    ASSERT_EQ(times.size(), RUNS_UNTIL_PROMOTED);
    EXPECT_GE(times[1] - times[0], Replenisher::REPLENISH_RETRY_NS);
    EXPECT_GE(times[2] - times[1], Replenisher::REPLENISH_RETRY_NS);
    for (const ::ReplenishKickArgs& args : port.seen()) {
        EXPECT_EQ(args.cbs_key, KEY);
        EXPECT_EQ(args.cpu, CPU);
    }
}

// A run that fails is tried again after the retry time as well.
TEST(ReplenisherWithProgramKickerTest, FailedRunIsTriedAgain)
{
    size_t runs = 0;
    FakePort port([&runs](::ReplenishKickArgs&) {
        ++runs;  // under the lock of FakePort
        return runs >= 3;
    });
    ProgramReplenishKicker kicker(port);
    Replenisher replenisher(kicker, Replenisher::NO_RT_PRIORITY);
    ASSERT_TRUE(replenisher.start());

    replenisher.set_servers({make_server(LONG_PERIOD_NS)});

    ASSERT_TRUE(port.wait_for_runs(3));
    EXPECT_FALSE(port.more_runs_than(3, QUIET_TIME));
    replenisher.stop();
    EXPECT_EQ(kicker.failed_runs(), 2u);
}
