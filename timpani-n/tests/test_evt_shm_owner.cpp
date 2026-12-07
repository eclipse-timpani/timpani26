// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Feature 008 P1: EvtShmOwner, the daemon-side owner of the Event object,
// on a real POSIX shared memory mapping. The owner uses the test object
// name the library is built with (TIMPANI_EVT_SHM_PATH), so a running
// timpani-n is never touched and the library sees the owner's object.

#include <fcntl.h>
#include <gtest/gtest.h>
#include <pthread.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#include <cerrno>
#include <cstdint>
#include <string>
#include <thread>

#include "../../sample-apps/src/timpani_evt.h"
#include "evt_shm_owner.h"
#include "timpani_evt_test_util.h"

#ifndef TIMPANI_EVT_SHM_PATH
#error "build the test with the library's TIMPANI_EVT_SHM_PATH"
#endif

namespace {

using timpani::node::EvtActivation;
using timpani::node::EvtShmOwner;
using timpani::node::EvtShmStatus;
using namespace evt_test;

constexpr char kWorker[] = "evtw";
constexpr uint32_t kBindGen = 1;
#ifdef __linux__
constexpr mode_t kSharedMode = 0666;
constexpr mode_t kPermMask = 0777;
#endif
constexpr uint64_t kLowMask = 0xFFFFFFFFULL;

void SetThreadName(const char* name)
{
#ifdef __APPLE__
    pthread_setname_np(name);
#else
    pthread_setname_np(pthread_self(), name);
#endif
}

class EvtShmOwnerTest : public ::testing::Test
{
  protected:
    void SetUp() override { shm_unlink(TIMPANI_EVT_SHM_PATH); }
    void TearDown() override
    {
        owner_.destroy();
        shm_unlink(TIMPANI_EVT_SHM_PATH);
    }

    // Creates the object, pins kWorker and activates it.
    timpani_evt_slot* CreateActive(uint32_t mit_us = 0)
    {
        uint32_t idx = 0;
        if (owner_.create() != EvtShmStatus::OK) return nullptr;
        if (owner_.pin(kWorker, &idx) != EvtShmStatus::OK) return nullptr;
        if (owner_.activate(kWorker, kDeadlineUs, mit_us, kBindGen, nullptr) !=
            EvtShmStatus::OK)
            return nullptr;
        return &owner_.object()->slots[idx];
    }

    EvtShmOwner owner_{TIMPANI_EVT_SHM_PATH};
};

std::string NameOf(int i) { return "evt" + std::to_string(i); }

// ---- create / destroy ----

TEST_F(EvtShmOwnerTest, CreateMakesAFormattedSharedObject)
{
    // Act
    const EvtShmStatus rc = owner_.create();

    // Assert
    ASSERT_EQ(rc, EvtShmStatus::OK);
    EXPECT_TRUE(owner_.available());
    ASSERT_NE(owner_.object(), nullptr);
    EXPECT_TRUE(timpani_evt_shm_header_ok(owner_.object()));
    EXPECT_EQ(owner_.object()->hdr.instance_id, owner_.instance_id());
    EXPECT_NE(owner_.instance_id() & kLowMask, 0u);
    const int fd = shm_open(TIMPANI_EVT_SHM_PATH, O_RDONLY, 0);
    ASSERT_GE(fd, 0);
    struct stat st;
    ASSERT_EQ(fstat(fd, &st), 0);
    close(fd);
    EXPECT_GE(st.st_size, (off_t)sizeof(timpani_evt_shm));
#ifdef __linux__
    // Darwin refuses fchmod() on POSIX shm, so only Linux sets 0666.
    EXPECT_EQ(st.st_mode & kPermMask, kSharedMode);
#endif
}

TEST_F(EvtShmOwnerTest, CreateReplacesAnOldObjectOfTheSameName)
{
    // Arrange: an old object of another size with no valid header
    const int fd =
        shm_open(TIMPANI_EVT_SHM_PATH, O_CREAT | O_EXCL | O_RDWR, 0600);
    ASSERT_GE(fd, 0);
    ASSERT_EQ(ftruncate(fd, 4096), 0);
    close(fd);

    // Act
    const EvtShmStatus rc = owner_.create();

    // Assert
    ASSERT_EQ(rc, EvtShmStatus::OK);
    EXPECT_TRUE(timpani_evt_shm_header_ok(owner_.object()));
}

TEST_F(EvtShmOwnerTest, NewOwnerGetsANewInstanceId)
{
    // Arrange
    ASSERT_EQ(owner_.create(), EvtShmStatus::OK);
    const uint64_t first = owner_.instance_id();
    owner_.destroy();

    // Act
    ASSERT_EQ(owner_.create(), EvtShmStatus::OK);

    // Assert
    EXPECT_NE(owner_.instance_id(), first);
}

TEST_F(EvtShmOwnerTest, CreateTwiceIsRefusedAndKeepsTheObject)
{
    // Arrange
    ASSERT_EQ(owner_.create(), EvtShmStatus::OK);
    const uint64_t id = owner_.instance_id();
    timpani_evt_shm* const shm = owner_.object();

    // Act
    const EvtShmStatus rc = owner_.create();

    // Assert
    EXPECT_EQ(rc, EvtShmStatus::ALREADY_CREATED);
    EXPECT_EQ(owner_.object(), shm);
    EXPECT_EQ(owner_.instance_id(), id);
    EXPECT_TRUE(timpani_evt_shm_header_ok(owner_.object()));
}

TEST_F(EvtShmOwnerTest, CreateWithABadlyFormedNameIsRefused)
{
    // Arrange: a portable POSIX shm name is "/" plus a name without "/"
    EvtShmOwner no_slash("timpani_evt_d1");
    EvtShmOwner inner_slash("/a/b");

    // Act + Assert
    EXPECT_EQ(no_slash.create(), EvtShmStatus::INVALID_ARGUMENT);
    EXPECT_EQ(inner_slash.create(), EvtShmStatus::INVALID_ARGUMENT);
    EXPECT_FALSE(no_slash.available());
    EXPECT_FALSE(inner_slash.available());
}

TEST_F(EvtShmOwnerTest, FailedCreateLeavesTheOwnerUnavailable)
{
    // Arrange: a name longer than any shm name limit (Darwin 31, Linux 255)
    EvtShmOwner bad("/" + std::string(300, 'x'));
    uint32_t idx = 0;

    // Act
    const EvtShmStatus rc = bad.create();

    // Assert
    EXPECT_EQ(rc, EvtShmStatus::OS_ERROR);
    EXPECT_FALSE(bad.available());
    EXPECT_EQ(bad.object(), nullptr);
    EXPECT_EQ(bad.instance_id(), 0u);
    EXPECT_EQ(bad.pin(kWorker, &idx), EvtShmStatus::UNAVAILABLE);
    bad.destroy();  // nothing to undo, must not crash
}

TEST_F(EvtShmOwnerTest, DestroyUnlinksTheObjectAndIsSafeTwice)
{
    // Arrange
    ASSERT_EQ(owner_.create(), EvtShmStatus::OK);

    // Act
    owner_.destroy();
    owner_.destroy();

    // Assert
    EXPECT_FALSE(owner_.available());
    EXPECT_EQ(owner_.object(), nullptr);
    errno = 0;
    EXPECT_LT(shm_open(TIMPANI_EVT_SHM_PATH, O_RDONLY, 0), 0);
    EXPECT_EQ(errno, ENOENT);
}

TEST_F(EvtShmOwnerTest, CallsOnAnUnavailableOwnerReturnUnavailable)
{
    // Arrange: create() never called
    uint32_t out = 7;
    EvtActivation act{};

    // Act + Assert
    EXPECT_FALSE(owner_.available());
    EXPECT_EQ(owner_.object(), nullptr);
    EXPECT_EQ(owner_.instance_id(), 0u);
    EXPECT_EQ(owner_.pin(kWorker, &out), EvtShmStatus::UNAVAILABLE);
    EXPECT_EQ(owner_.next_bind_gen(kWorker, &out), EvtShmStatus::UNAVAILABLE);
    EXPECT_EQ(owner_.activate(kWorker, kDeadlineUs, 0, kBindGen, &act),
              EvtShmStatus::UNAVAILABLE);
    EXPECT_EQ(owner_.deactivate(kWorker, TIMPANI_EVT_KEEP_RUNNING),
              EvtShmStatus::UNAVAILABLE);
    EXPECT_EQ(out, 7u);
}

TEST_F(EvtShmOwnerTest, CallsAfterDestroyReturnUnavailable)
{
    // Arrange
    ASSERT_NE(CreateActive(), nullptr);
    owner_.destroy();
    uint32_t out = 0;

    // Act + Assert
    EXPECT_EQ(owner_.pin(kWorker, &out), EvtShmStatus::UNAVAILABLE);
    EXPECT_EQ(owner_.deactivate(kWorker, TIMPANI_EVT_KEEP_RUNNING),
              EvtShmStatus::UNAVAILABLE);
}

// ---- pin ----

TEST_F(EvtShmOwnerTest, PinGivesEachNameItsOwnSlotAndTheSameSlotAgain)
{
    // Arrange
    ASSERT_EQ(owner_.create(), EvtShmStatus::OK);
    uint32_t a = 99, b = 99, again = 99;

    // Act
    ASSERT_EQ(owner_.pin("alpha", &a), EvtShmStatus::OK);
    ASSERT_EQ(owner_.pin("beta", &b), EvtShmStatus::OK);
    ASSERT_EQ(owner_.pin("alpha", &again), EvtShmStatus::OK);

    // Assert
    EXPECT_NE(a, b);
    EXPECT_EQ(again, a);
    EXPECT_EQ(timpani_evt_shm_find(owner_.object(), "alpha"), (int)a);
    EXPECT_EQ(timpani_evt_shm_find(owner_.object(), "beta"), (int)b);
}

TEST_F(EvtShmOwnerTest, PinRejectsBadNames)
{
    // Arrange
    ASSERT_EQ(owner_.create(), EvtShmStatus::OK);
    uint32_t idx = 0;
    const std::string with_nul("ab\0cd", 5);

    // Act + Assert
    EXPECT_EQ(owner_.pin("", &idx), EvtShmStatus::INVALID_ARGUMENT);
    EXPECT_EQ(owner_.pin("0123456789abcdef", &idx),
              EvtShmStatus::INVALID_ARGUMENT);
    EXPECT_EQ(owner_.pin(with_nul, &idx), EvtShmStatus::INVALID_ARGUMENT);
    EXPECT_EQ(owner_.pin(kWorker, nullptr), EvtShmStatus::INVALID_ARGUMENT);
    EXPECT_EQ(timpani_evt_shm_find(owner_.object(), "ab"), -1);
}

TEST_F(EvtShmOwnerTest, PinOfMoreNamesThanSlotsReportsNoFreeSlot)
{
    // Arrange
    ASSERT_EQ(owner_.create(), EvtShmStatus::OK);
    uint32_t idx = 0;
    for (uint32_t i = 0; i < TIMPANI_EVT_SLOTS; ++i)
        ASSERT_EQ(owner_.pin(NameOf((int)i), &idx), EvtShmStatus::OK);

    // Act
    const EvtShmStatus rc = owner_.pin("one_too_many", &idx);

    // Assert
    EXPECT_EQ(rc, EvtShmStatus::NO_FREE_SLOT);
    EXPECT_EQ(timpani_evt_shm_find(owner_.object(), "one_too_many"), -1);
    EXPECT_EQ(owner_.pin(NameOf(0), &idx), EvtShmStatus::OK);
}

// ---- activate ----

TEST_F(EvtShmOwnerTest, ActivateOfAnUnpinnedNameIsNotPinned)
{
    // Arrange
    ASSERT_EQ(owner_.create(), EvtShmStatus::OK);

    // Act
    const EvtShmStatus rc =
        owner_.activate("ghost", kDeadlineUs, kMitUs, kBindGen, nullptr);

    // Assert
    EXPECT_EQ(rc, EvtShmStatus::NOT_PINNED);
    EXPECT_EQ(timpani_evt_shm_find(owner_.object(), "ghost"), -1);
}

TEST_F(EvtShmOwnerTest, ActivateRejectsZeroDeadlineAndZeroBindGen)
{
    // Arrange
    uint32_t idx = 0;
    ASSERT_EQ(owner_.create(), EvtShmStatus::OK);
    ASSERT_EQ(owner_.pin(kWorker, &idx), EvtShmStatus::OK);
    const timpani_evt_slot* sl = &owner_.object()->slots[idx];

    // Act + Assert
    EXPECT_EQ(owner_.activate(kWorker, 0, kMitUs, kBindGen, nullptr),
              EvtShmStatus::INVALID_ARGUMENT);
    EXPECT_EQ(owner_.activate(kWorker, kDeadlineUs, kMitUs, 0, nullptr),
              EvtShmStatus::INVALID_ARGUMENT);
    EXPECT_EQ(Ld(sl->active), 0u);
    EXPECT_EQ(Ld(sl->counter), 0u);
}

TEST_F(EvtShmOwnerTest, ActivatePublishesDeadlineMitAndGenThenRaisesCounter)
{
    // Arrange
    uint32_t idx = 0;
    ASSERT_EQ(owner_.create(), EvtShmStatus::OK);
    ASSERT_EQ(owner_.pin(kWorker, &idx), EvtShmStatus::OK);
    const timpani_evt_slot* sl = &owner_.object()->slots[idx];
    const uint64_t want_gen = ((owner_.instance_id() & kLowMask) << 32) | 3u;
    EvtActivation act{};

    // Act
    const EvtShmStatus rc =
        owner_.activate(kWorker, kDeadlineUs, kMitUs, 3, &act);

    // Assert
    ASSERT_EQ(rc, EvtShmStatus::OK);
    EXPECT_EQ(Ld(sl->active), 1u);
    EXPECT_EQ(Ld(sl->deadline_us), kDeadlineUs);
    EXPECT_EQ(Ld(sl->mit_us), kMitUs);
    EXPECT_EQ(Ld(sl->gen), want_gen);
    EXPECT_EQ(Ld(sl->counter), 1u);
    EXPECT_EQ(act.slot, idx);
    EXPECT_EQ(act.gen, want_gen);
    EXPECT_EQ(act.base_missed, 0u);
    EXPECT_EQ(act.base_mit_viol, 0u);
}

TEST_F(EvtShmOwnerTest, NextBindGenIsLowerGenPlusOneAndPublishesNothing)
{
    // Arrange
    uint32_t idx = 0, before = 0, after = 0;
    ASSERT_EQ(owner_.create(), EvtShmStatus::OK);
    ASSERT_EQ(owner_.pin(kWorker, &idx), EvtShmStatus::OK);
    const timpani_evt_slot* sl = &owner_.object()->slots[idx];

    // Act
    ASSERT_EQ(owner_.next_bind_gen(kWorker, &before), EvtShmStatus::OK);
    const uint64_t gen_unchanged = Ld(sl->gen);
    ASSERT_EQ(owner_.activate(kWorker, kDeadlineUs, 0, before, nullptr),
              EvtShmStatus::OK);
    ASSERT_EQ(owner_.next_bind_gen(kWorker, &after), EvtShmStatus::OK);

    // Assert
    EXPECT_EQ(before, 1u);
    EXPECT_EQ(gen_unchanged, 0u);
    EXPECT_EQ(after, 2u);
    EXPECT_EQ(owner_.next_bind_gen("ghost", &after), EvtShmStatus::NOT_PINNED);
}

TEST_F(EvtShmOwnerTest, ReactivationBaselinesIncludeMissesOfTheCloseRule)
{
    // Arrange: a QUEUED Event of the first binding, long past its deadline
    timpani_evt_slot* sl = CreateActive(kMitUs);
    ASSERT_NE(sl, nullptr);
    ASSERT_EQ(timpani_evt_shm_post(sl, kT0, kT0, nullptr, 0, nullptr), 0);
    ASSERT_EQ(timpani_evt_shm_post(sl, kT0 + 1, kT0 + 1, nullptr, 0, nullptr),
              0);  // MIT violation
    EvtActivation act{};

    // Act: the owner's clock is far past kT0 + D
    const EvtShmStatus rc =
        owner_.activate(kWorker, kDeadlineUs, kMitUs, kBindGen + 1, &act);

    // Assert
    ASSERT_EQ(rc, EvtShmStatus::OK);
    EXPECT_EQ(Ld(sl->cnt.cancelled), 2u);
    EXPECT_EQ(Ld(sl->cnt.missed), 2u);
    EXPECT_EQ(act.base_missed, 2u);
    EXPECT_EQ(act.base_mit_viol, 1u);
}

// ---- deactivate ----

TEST_F(EvtShmOwnerTest, DeactivateKeepRunningCancelsQueuedAndKeepsRunning)
{
    // Arrange: one RUNNING Job, one QUEUED Event
    timpani_evt_slot* sl = CreateActive();
    ASSERT_NE(sl, nullptr);
    ASSERT_EQ(timpani_evt_shm_post(sl, kT0, 0, nullptr, 0, nullptr), 0);
    ASSERT_EQ(timpani_evt_shm_post(sl, kT0, 0, nullptr, 0, nullptr), 0);
    uint32_t word = 0;
    timpani_evt_job job{};
    timpani_evt_event ev{};
    ASSERT_EQ(timpani_evt_shm_take(sl, kT0, &word, &job, &ev),
              TIMPANI_EVT_TAKE_OK);
    const uint32_t counter = Ld(sl->counter);

    // Act
    const EvtShmStatus rc =
        owner_.deactivate(kWorker, TIMPANI_EVT_KEEP_RUNNING);

    // Assert
    ASSERT_EQ(rc, EvtShmStatus::OK);
    EXPECT_EQ(Ld(sl->active), 0u);
    EXPECT_EQ(timpani_evt_w_state(Ld(RecOf(sl, job.seq).word)),
              TIMPANI_EVT_ST_RUNNING);
    EXPECT_EQ(timpani_evt_w_state(Ld(RecOf(sl, job.seq + 1).word)),
              TIMPANI_EVT_ST_CANCELLED);
    EXPECT_EQ(Ld(sl->cnt.cancelled), 1u);
    EXPECT_EQ(Ld(sl->counter), counter + 1);
}

TEST_F(EvtShmOwnerTest, DeactivateAbandonRunningClosesTheRunningJob)
{
    // Arrange
    timpani_evt_slot* sl = CreateActive();
    ASSERT_NE(sl, nullptr);
    ASSERT_EQ(timpani_evt_shm_post(sl, kT0, 0, nullptr, 0, nullptr), 0);
    uint32_t word = 0;
    timpani_evt_job job{};
    timpani_evt_event ev{};
    ASSERT_EQ(timpani_evt_shm_take(sl, kT0, &word, &job, &ev),
              TIMPANI_EVT_TAKE_OK);

    // Act
    const EvtShmStatus rc =
        owner_.deactivate(kWorker, TIMPANI_EVT_ABANDON_RUNNING);

    // Assert
    ASSERT_EQ(rc, EvtShmStatus::OK);
    EXPECT_EQ(timpani_evt_w_state(Ld(RecOf(sl, job.seq).word)),
              TIMPANI_EVT_ST_ABANDONED);
    EXPECT_EQ(Ld(sl->cnt.abandoned), 1u);
}

TEST_F(EvtShmOwnerTest, DeactivateRejectsAnUnpinnedNameAndABadMode)
{
    // Arrange
    ASSERT_NE(CreateActive(), nullptr);

    // Act + Assert
    EXPECT_EQ(owner_.deactivate("ghost", TIMPANI_EVT_KEEP_RUNNING),
              EvtShmStatus::NOT_PINNED);
    EXPECT_EQ(owner_.deactivate(kWorker, (timpani_evt_close_mode)7),
              EvtShmStatus::INVALID_ARGUMENT);
}

TEST_F(EvtShmOwnerTest, DestroyDeactivatesActiveSlotsBeforeUnlinking)
{
    // Arrange: keep a second mapping, as an application would
    ASSERT_NE(CreateActive(), nullptr);
    const int fd = shm_open(TIMPANI_EVT_SHM_PATH, O_RDWR, 0);
    ASSERT_GE(fd, 0);
    void* p = mmap(nullptr, sizeof(timpani_evt_shm), PROT_READ | PROT_WRITE,
                   MAP_SHARED, fd, 0);
    close(fd);
    ASSERT_NE(p, MAP_FAILED);
    auto* app_view = static_cast<timpani_evt_shm*>(p);
    const int idx = timpani_evt_shm_find(app_view, kWorker);
    ASSERT_GE(idx, 0);

    // Act
    owner_.destroy();

    // Assert: a post through the old mapping is no longer accepted
    EXPECT_EQ(Ld(app_view->slots[idx].active), 0u);
    EXPECT_EQ(timpani_evt_shm_post(&app_view->slots[idx], kT0, 0, nullptr, 0,
                                   nullptr),
              TIMPANI_EVT_E_INACTIVE);
    munmap(p, sizeof(timpani_evt_shm));
}

// ---- with the library ----

TEST_F(EvtShmOwnerTest, LibraryPostIsAcceptedOnlyWhileTheSlotIsActive)
{
    // Arrange
    ASSERT_NE(CreateActive(), nullptr);
    timpani_evt_init();
    const timpani_evt_t h = timpani_evt_open(kWorker);
    ASSERT_GE(h, 0);

    // Act
    const int accepted = timpani_evt_post(h, 0, nullptr, 0, nullptr);
    ASSERT_EQ(owner_.deactivate(kWorker, TIMPANI_EVT_KEEP_RUNNING),
              EvtShmStatus::OK);
    const int after = timpani_evt_post(h, 0, nullptr, 0, nullptr);

    // Assert
    EXPECT_EQ(accepted, 0);
    EXPECT_EQ(after, TIMPANI_EVT_E_INACTIVE);
}

TEST_F(EvtShmOwnerTest, DeactivationEndsALibraryWaitWithInactive)
{
    // Arrange: a worker sleeping in wait on an active, empty slot
    ASSERT_NE(CreateActive(), nullptr);
    int rc = 0;
    std::thread worker([&] {
        SetThreadName(kWorker);
        timpani_evt_init();
        timpani_evt_event ev{};
        rc = timpani_evt_wait(&ev);
    });
    std::this_thread::sleep_for(std::chrono::milliseconds(20));

    // Act
    const EvtShmStatus st =
        owner_.deactivate(kWorker, TIMPANI_EVT_KEEP_RUNNING);
    worker.join();

    // Assert
    EXPECT_EQ(st, EvtShmStatus::OK);
    EXPECT_EQ(rc, TIMPANI_EVT_E_INACTIVE);
}

}  // namespace
