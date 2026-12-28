// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Host tests for timpani-n/src/l2_cpu_check.h: the allowed-CPU check before
// an L2 task is bound (SRS-008 FR-N-033), its error record and its answer
// to the late binding scan.

#include <gtest/gtest.h>
#include <sys/types.h>

#include <cstdint>
#include <functional>
#include <map>
#include <set>
#include <string>
#include <vector>

#include "l2_cpu_check.h"
#include "late_binding.h"

namespace {

using timpani::node::CpuSet;
using timpani::node::format_cpu_set;
using timpani::node::l2_not_bound_line;
using timpani::node::L2CpuCheck;
using timpani::node::LateBinding;

using Names = std::set<std::string>;

constexpr pid_t TID_A = 100;
constexpr pid_t TID_B = 101;
constexpr uint32_t CPU_2 = 2;
constexpr uint32_t CPU_3 = 3;

// The allowed CPUs of each thread; a thread without an entry cannot be
// read (empty set). Counts the reads.
struct FakeAffinity {
    std::map<pid_t, CpuSet> allowed;
    int reads = 0;

    CpuSet operator()(pid_t tid)
    {
        ++reads;
        const auto it = allowed.find(tid);
        return it == allowed.end() ? CpuSet{} : it->second;
    }
};

// The thread a table apply binds for each name; -1 without an entry.
struct FakeThreads {
    std::map<std::string, pid_t> tid_of;

    pid_t operator()(const std::string& task) const
    {
        const auto it = tid_of.find(task);
        return it == tid_of.end() ? -1 : it->second;
    }
};

// A check wired to the fakes; the error records land in lines.
struct Fixture {
    FakeAffinity affinity;
    FakeThreads threads;
    std::vector<std::string> lines;
    L2CpuCheck check{std::ref(affinity), [this](const std::string& line) {
                         lines.push_back(line);
                     }};

    bool found_now(const std::string& task)
    {
        return check.found_now(task, std::cref(threads));
    }
};

}  // namespace

TEST(L2CpuCheckFormatTest, WritesRangesAndSingleCpus)
{
    EXPECT_EQ(format_cpu_set({0, 1, 2, 3, 6}), "0-3,6");
    EXPECT_EQ(format_cpu_set({2, 3}), "2-3");
    EXPECT_EQ(format_cpu_set({1, 3}), "1,3");
    EXPECT_EQ(format_cpu_set({5}), "5");
}

TEST(L2CpuCheckFormatTest, EmptySetIsADash)
{
    EXPECT_EQ(format_cpu_set({}), "-");
}

TEST(L2CpuCheckFormatTest, LineOfACpuOutsideTheAllowedSet)
{
    const std::string line = l2_not_bound_line("cbs_a", CPU_3, {0, 1});

    EXPECT_EQ(line,
              "L2 task not bound: task=cbs_a cpu=3 allowed=0-1 "
              "reason=CPU_NOT_ALLOWED");
}

TEST(L2CpuCheckFormatTest, LineOfAnAllowedSetThatCouldNotBeRead)
{
    const std::string line = l2_not_bound_line("cbs_a", CPU_3, {});

    EXPECT_EQ(line,
              "L2 task not bound: task=cbs_a cpu=3 allowed=- "
              "reason=ALLOWED_CPUS_UNKNOWN");
}

TEST(L2CpuCheckTest, AssignedCpuInTheAllowedSetMayBind)
{
    Fixture f;
    f.affinity.allowed[TID_A] = {2, 3};

    const bool may_bind = f.check.may_bind("cbs_a", TID_A, CPU_3);

    EXPECT_TRUE(may_bind);
    EXPECT_TRUE(f.lines.empty());
    EXPECT_FALSE(f.check.is_waiting("cbs_a"));
}

TEST(L2CpuCheckTest, AssignedCpuOutsideTheAllowedSetIsBlockedAndRecorded)
{
    Fixture f;
    f.affinity.allowed[TID_A] = {0, 1};

    const bool may_bind = f.check.may_bind("cbs_a", TID_A, CPU_3);

    EXPECT_FALSE(may_bind);
    ASSERT_EQ(f.lines.size(), 1u);
    EXPECT_EQ(f.lines[0],
              "L2 task not bound: task=cbs_a cpu=3 allowed=0-1 "
              "reason=CPU_NOT_ALLOWED");
    EXPECT_TRUE(f.check.is_waiting("cbs_a"));
}

TEST(L2CpuCheckTest, AllowedSetThatCannotBeReadIsBlockedAndRecorded)
{
    Fixture f;  // no entry for TID_A: the read gives an empty set

    const bool may_bind = f.check.may_bind("cbs_a", TID_A, CPU_3);

    EXPECT_FALSE(may_bind);
    ASSERT_EQ(f.lines.size(), 1u);
    EXPECT_EQ(f.lines[0],
              "L2 task not bound: task=cbs_a cpu=3 allowed=- "
              "reason=ALLOWED_CPUS_UNKNOWN");
}

TEST(L2CpuCheckTest, SameCauseIsRecordedOnce)
{
    Fixture f;
    f.affinity.allowed[TID_A] = {0, 1};

    f.check.may_bind("cbs_a", TID_A, CPU_3);
    f.check.may_bind("cbs_a", TID_A, CPU_3);
    const bool may_bind = f.check.may_bind("cbs_a", TID_A, CPU_3);

    EXPECT_FALSE(may_bind);
    EXPECT_EQ(f.lines.size(), 1u);
}

TEST(L2CpuCheckTest, SameCauseOfANewThreadOfTheNameIsNotRecordedAgain)
{
    Fixture f;
    f.affinity.allowed[TID_A] = {0, 1};
    f.affinity.allowed[TID_B] = {0, 1};
    f.check.may_bind("cbs_a", TID_A, CPU_3);

    const bool may_bind = f.check.may_bind("cbs_a", TID_B, CPU_3);

    EXPECT_FALSE(may_bind);
    EXPECT_EQ(f.lines.size(), 1u);
}

TEST(L2CpuCheckTest, ChangedAllowedSetIsRecordedAgain)
{
    Fixture f;
    f.affinity.allowed[TID_A] = {0, 1};
    f.check.may_bind("cbs_a", TID_A, CPU_3);
    f.affinity.allowed[TID_A] = {0, 1, 2};

    const bool may_bind = f.check.may_bind("cbs_a", TID_A, CPU_3);

    EXPECT_FALSE(may_bind);
    ASSERT_EQ(f.lines.size(), 2u);
    EXPECT_EQ(f.lines[1],
              "L2 task not bound: task=cbs_a cpu=3 allowed=0-2 "
              "reason=CPU_NOT_ALLOWED");
}

TEST(L2CpuCheckTest, ChangedAssignedCpuIsRecordedAgain)
{
    Fixture f;
    f.affinity.allowed[TID_A] = {0, 1};
    f.check.may_bind("cbs_a", TID_A, CPU_3);

    const bool may_bind = f.check.may_bind("cbs_a", TID_A, CPU_2);

    EXPECT_FALSE(may_bind);
    ASSERT_EQ(f.lines.size(), 2u);
    EXPECT_EQ(f.lines[1],
              "L2 task not bound: task=cbs_a cpu=2 allowed=0-1 "
              "reason=CPU_NOT_ALLOWED");
}

TEST(L2CpuCheckTest, ReadFailureAfterAKnownSetIsRecordedAgain)
{
    Fixture f;
    f.affinity.allowed[TID_A] = {0, 1};
    f.check.may_bind("cbs_a", TID_A, CPU_3);
    f.affinity.allowed.erase(TID_A);

    const bool may_bind = f.check.may_bind("cbs_a", TID_A, CPU_3);

    EXPECT_FALSE(may_bind);
    ASSERT_EQ(f.lines.size(), 2u);
    EXPECT_EQ(f.lines[1],
              "L2 task not bound: task=cbs_a cpu=3 allowed=- "
              "reason=ALLOWED_CPUS_UNKNOWN");
}

TEST(L2CpuCheckTest, EachTaskHasItsOwnRecord)
{
    Fixture f;
    f.affinity.allowed[TID_A] = {0, 1};
    f.affinity.allowed[TID_B] = {0, 1};

    f.check.may_bind("cbs_a", TID_A, CPU_3);
    f.check.may_bind("cbs_b", TID_B, CPU_3);
    f.check.may_bind("cbs_a", TID_A, CPU_3);
    f.check.may_bind("cbs_b", TID_B, CPU_3);

    ASSERT_EQ(f.lines.size(), 2u);
    EXPECT_EQ(f.lines[0],
              "L2 task not bound: task=cbs_a cpu=3 allowed=0-1 "
              "reason=CPU_NOT_ALLOWED");
    EXPECT_EQ(f.lines[1],
              "L2 task not bound: task=cbs_b cpu=3 allowed=0-1 "
              "reason=CPU_NOT_ALLOWED");
}

TEST(L2CpuCheckTest, BlockedAgainAfterABindIsRecordedAgain)
{
    Fixture f;
    f.affinity.allowed[TID_A] = {0, 1};
    f.check.may_bind("cbs_a", TID_A, CPU_3);
    f.affinity.allowed[TID_A] = {2, 3};
    ASSERT_TRUE(f.check.may_bind("cbs_a", TID_A, CPU_3));
    f.affinity.allowed[TID_A] = {0, 1};

    const bool may_bind = f.check.may_bind("cbs_a", TID_A, CPU_3);

    EXPECT_FALSE(may_bind);
    EXPECT_EQ(f.lines.size(), 2u);
}

TEST(L2CpuCheckTableTest, SameCauseInANewTableIsNotRecordedAgain)
{
    Fixture f;
    f.affinity.allowed[TID_A] = {0, 1};
    f.check.may_bind("cbs_a", TID_A, CPU_3);

    f.check.begin_table({"cbs_a"});
    const bool may_bind = f.check.may_bind("cbs_a", TID_A, CPU_3);

    EXPECT_FALSE(may_bind);
    EXPECT_EQ(f.lines.size(), 1u);
}

TEST(L2CpuCheckTableTest, AnotherAssignedCpuInANewTableIsRecorded)
{
    Fixture f;
    f.affinity.allowed[TID_A] = {0, 1};
    f.check.may_bind("cbs_a", TID_A, CPU_3);

    f.check.begin_table({"cbs_a"});
    const bool may_bind = f.check.may_bind("cbs_a", TID_A, CPU_2);

    EXPECT_FALSE(may_bind);
    ASSERT_EQ(f.lines.size(), 2u);
    EXPECT_EQ(f.lines[1],
              "L2 task not bound: task=cbs_a cpu=2 allowed=0-1 "
              "reason=CPU_NOT_ALLOWED");
}

TEST(L2CpuCheckTableTest, NameThatLeftTheTableIsForgottenWithItsRecord)
{
    Fixture f;
    f.affinity.allowed[TID_A] = {0, 1};
    f.check.may_bind("cbs_a", TID_A, CPU_3);
    f.check.await_thread("cbs_b", CPU_2);

    f.check.begin_table({"cbs_b"});
    const bool a_waits = f.check.is_waiting("cbs_a");
    const bool b_waits = f.check.is_waiting("cbs_b");
    // A later table names the task again: its block is a new record.
    f.check.begin_table({"cbs_a", "cbs_b"});
    const bool may_bind = f.check.may_bind("cbs_a", TID_A, CPU_3);

    EXPECT_FALSE(a_waits);
    EXPECT_TRUE(b_waits);
    EXPECT_FALSE(may_bind);
    EXPECT_EQ(f.lines.size(), 2u);
}

TEST(L2CpuCheckTableTest, NameThatIsNoLongerAnL2TaskIsFoundByItsThread)
{
    Fixture f;
    f.affinity.allowed[TID_A] = {0, 1};
    f.threads.tid_of["task_a"] = TID_A;
    f.check.may_bind("task_a", TID_A, CPU_3);
    const int reads_before = f.affinity.reads;

    f.check.begin_table({});  // the new table has no L2 task of that name
    const bool found = f.found_now("task_a");

    EXPECT_TRUE(found);
    EXPECT_EQ(f.affinity.reads, reads_before);
}

TEST(L2CpuCheckScanTest, NameWithoutAThreadIsNotFound)
{
    Fixture f;
    f.check.await_thread("cbs_a", CPU_3);

    const bool found = f.found_now("cbs_a");

    EXPECT_FALSE(found);
    EXPECT_EQ(f.affinity.reads, 0);
    EXPECT_TRUE(f.lines.empty());
}

TEST(L2CpuCheckScanTest, NameThatIsNotAWaitingL2TaskIsNotFoundWithoutAThread)
{
    Fixture f;  // a TT name without a thread: the check holds nothing for it

    const bool found = f.found_now("tt_a");

    EXPECT_FALSE(found);
    EXPECT_EQ(f.affinity.reads, 0);
    EXPECT_TRUE(f.lines.empty());
}

TEST(L2CpuCheckScanTest, NameThatIsNotAWaitingL2TaskIsFoundByItsThread)
{
    Fixture f;  // a TT name: the check holds nothing for it
    f.threads.tid_of["tt_a"] = TID_A;

    const bool found = f.found_now("tt_a");

    EXPECT_TRUE(found);
    EXPECT_EQ(f.affinity.reads, 0);
}

TEST(L2CpuCheckScanTest, BlockedNameIsNotFoundWhileItsCpuIsNotAllowed)
{
    Fixture f;
    f.affinity.allowed[TID_A] = {0, 1};
    f.threads.tid_of["cbs_a"] = TID_A;
    f.check.may_bind("cbs_a", TID_A, CPU_3);

    const bool first = f.found_now("cbs_a");
    const bool second = f.found_now("cbs_a");

    EXPECT_FALSE(first);
    EXPECT_FALSE(second);
    EXPECT_EQ(f.lines.size(), 1u);
}

TEST(L2CpuCheckScanTest, BlockedNameIsFoundOnceItsCpuIsAllowed)
{
    Fixture f;
    f.affinity.allowed[TID_A] = {0, 1};
    f.threads.tid_of["cbs_a"] = TID_A;
    f.check.may_bind("cbs_a", TID_A, CPU_3);
    f.affinity.allowed[TID_A] = {2, 3};

    const bool found = f.found_now("cbs_a");

    EXPECT_TRUE(found);
    EXPECT_EQ(f.lines.size(), 1u);
}

TEST(L2CpuCheckScanTest, AwaitedNameThatAppearsOnAnAllowedCpuIsFound)
{
    Fixture f;
    f.check.await_thread("cbs_a", CPU_3);
    f.affinity.allowed[TID_A] = {2, 3};
    f.threads.tid_of["cbs_a"] = TID_A;

    const bool found = f.found_now("cbs_a");

    EXPECT_TRUE(found);
    EXPECT_TRUE(f.lines.empty());
}

TEST(L2CpuCheckScanTest, AwaitedNameThatAppearsOutsideItsCpuIsRecordedOnce)
{
    Fixture f;
    f.check.await_thread("cbs_a", CPU_3);
    f.affinity.allowed[TID_A] = {0, 1};
    f.threads.tid_of["cbs_a"] = TID_A;

    const bool first = f.found_now("cbs_a");
    const bool second = f.found_now("cbs_a");

    EXPECT_FALSE(first);
    EXPECT_FALSE(second);
    ASSERT_EQ(f.lines.size(), 1u);
    EXPECT_EQ(f.lines[0],
              "L2 task not bound: task=cbs_a cpu=3 allowed=0-1 "
              "reason=CPU_NOT_ALLOWED");
}

TEST(L2CpuCheckScanTest, AwaitKeepsTheRecordOfABlockedName)
{
    Fixture f;
    f.affinity.allowed[TID_A] = {0, 1};
    f.affinity.allowed[TID_B] = {0, 1};
    f.check.may_bind("cbs_a", TID_A, CPU_3);
    // The thread ended, a later apply did not find the name, and a new
    // thread of that name starts in the same wrong set.
    f.check.await_thread("cbs_a", CPU_3);
    f.threads.tid_of["cbs_a"] = TID_B;

    const bool found = f.found_now("cbs_a");

    EXPECT_FALSE(found);
    EXPECT_EQ(f.lines.size(), 1u);
}

TEST(L2CpuCheckScanTest, SeveralThreadsOfOneNameFollowTheThreadTheApplyBinds)
{
    Fixture f;
    f.affinity.allowed[TID_A] = {0, 1};  // the thread an apply resolves
    f.affinity.allowed[TID_B] = {2, 3};  // same name, never resolved
    f.threads.tid_of["cbs_a"] = TID_A;
    f.check.may_bind("cbs_a", TID_A, CPU_3);

    const bool while_first_is_resolved = f.found_now("cbs_a");
    f.threads.tid_of["cbs_a"] = TID_B;  // TID_A ended
    const bool once_second_is_resolved = f.found_now("cbs_a");

    EXPECT_FALSE(while_first_is_resolved);
    EXPECT_TRUE(once_second_is_resolved);
    EXPECT_EQ(f.lines.size(), 1u);
}

// The scan of late_binding.h with found_now() as its lookup: a blocked name
// causes no apply; the stored table is applied again once the set is right.
TEST(L2CpuCheckScanTest, BlockedNameCausesNoReapplyUntilItsCpuIsAllowed)
{
    Fixture f;
    f.affinity.allowed[TID_A] = {0, 1};
    f.threads.tid_of["cbs_a"] = TID_A;
    f.check.may_bind("cbs_a", TID_A, CPU_3);
    LateBinding<int> late;
    late.on_table(7, {"cbs_a"});
    int reapplies = 0;
    const auto lookup = [&f](const std::string& name) {
        return f.found_now(name);
    };
    const auto reapply = [&reapplies](const int&, const Names&) {
        ++reapplies;
        return Names{};
    };

    const Names while_blocked_1 = late.scan(lookup, reapply);
    const Names while_blocked_2 = late.scan(lookup, reapply);
    const int reapplies_while_blocked = reapplies;
    f.affinity.allowed[TID_A] = {2, 3};
    const Names once_allowed = late.scan(lookup, reapply);

    EXPECT_TRUE(while_blocked_1.empty());
    EXPECT_TRUE(while_blocked_2.empty());
    EXPECT_EQ(reapplies_while_blocked, 0);
    EXPECT_EQ(once_allowed, (Names{"cbs_a"}));
    EXPECT_EQ(reapplies, 1);
    EXPECT_EQ(f.lines.size(), 1u);
}

#ifdef __linux__
// The real read (sched_getaffinity), on Linux only.
TEST(L2CpuCheckLinuxTest, AllowedSetOfTheCallingThreadIsNotEmpty)
{
    const CpuSet allowed = timpani::node::read_allowed_cpus(0);

    EXPECT_FALSE(allowed.empty());
}

TEST(L2CpuCheckLinuxTest, AllowedSetOfAMissingThreadIsEmpty)
{
    // Above the largest pid_max of Linux (4194304): no such thread.
    constexpr pid_t NO_SUCH_TID = 0x7ffffff0;

    const CpuSet allowed = timpani::node::read_allowed_cpus(NO_SUCH_TID);

    EXPECT_TRUE(allowed.empty());
}
#endif  // __linux__
