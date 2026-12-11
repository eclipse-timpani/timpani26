// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Feature 008 P1: libtimpani_evt through a real POSIX shared memory mapping.
// The test plays the daemon with the writer rules of timpani_evt_shm.h on
// its own mapping of the object. The library is built with a test object
// name (TIMPANI_EVT_SHM_PATH) so a running timpani-n is never disturbed.
// The library keeps process-wide state, so the tests run in file order;
// the handle-table test is last on purpose.

#include <fcntl.h>
#include <gtest/gtest.h>
#include <pthread.h>
#include <sys/mman.h>
#include <unistd.h>

#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <string>
#include <thread>

#include "../../sample-apps/src/timpani_evt.h"
#include "timpani_evt_test_util.h"

#ifndef TIMPANI_EVT_SHM_PATH
#error "build the test with the library's TIMPANI_EVT_SHM_PATH"
#endif

namespace {

using namespace evt_test;

constexpr char kWorker[] = "evtw";
constexpr uint32_t kIdx = 0;
constexpr uint32_t kExchangeEvents = 2000;
constexpr auto kWaitHeadStart = std::chrono::milliseconds(20);

void SetThreadName(const char* name)
{
#ifdef __APPLE__
    pthread_setname_np(name);
#else
    pthread_setname_np(pthread_self(), name);
#endif
}

class EvtLibTest : public ::testing::Test
{
  protected:
    void SetUp() override { shm_unlink(TIMPANI_EVT_SHM_PATH); }

    void TearDown() override
    {
        Unmap();
        shm_unlink(TIMPANI_EVT_SHM_PATH);
    }

    void Unmap()
    {
        if (shm_ != nullptr) munmap(shm_, size_);
        shm_ = nullptr;
    }

    // Creates a fresh object of @size bytes, formatted with a new instance
    // id, as the daemon does at start-up.
    timpani_evt_shm* Create(size_t size = sizeof(timpani_evt_shm))
    {
        static uint64_t next_instance = kInstance;
        Unmap();
        shm_unlink(TIMPANI_EVT_SHM_PATH);
        const int fd =
            shm_open(TIMPANI_EVT_SHM_PATH, O_CREAT | O_EXCL | O_RDWR, 0600);
        if (fd < 0) return nullptr;
        size_ = sizeof(timpani_evt_shm);
        const bool sized = ftruncate(fd, (off_t)size) == 0;
        void* p = sized && size >= size_
                      ? mmap(nullptr, size_, PROT_READ | PROT_WRITE, MAP_SHARED,
                             fd, 0)
                      : MAP_FAILED;
        close(fd);
        if (p == MAP_FAILED) return nullptr;
        shm_ = static_cast<timpani_evt_shm*>(p);
        timpani_evt_shm_format(shm_, ++next_instance);
        return shm_;
    }

    timpani_evt_slot* CreateActive(const char* name = kWorker)
    {
        if (Create() == nullptr) return nullptr;
        if (timpani_evt_shm_pin(shm_, kIdx, name) != 0) return nullptr;
        if (timpani_evt_shm_activate(shm_, kIdx, kDeadlineUs, 0, 1, 0) != 0)
            return nullptr;
        return &shm_->slots[kIdx];
    }

    timpani_evt_shm* shm_ = nullptr;
    size_t size_ = 0;
};

TEST_F(EvtLibTest, PostWithoutAnObjectIsInactive)
{
    timpani_evt_init();
    const timpani_evt_t h = timpani_evt_open(kWorker);
    ASSERT_GE(h, 0);

    EXPECT_EQ(timpani_evt_post(h, 0, nullptr, 0, nullptr),
              TIMPANI_EVT_E_INACTIVE);
}

TEST_F(EvtLibTest, OpenRejectsBadTaskIds)
{
    EXPECT_EQ(timpani_evt_open(nullptr), TIMPANI_EVT_E_INVAL);
    EXPECT_EQ(timpani_evt_open(""), TIMPANI_EVT_E_INVAL);
    EXPECT_EQ(timpani_evt_open("0123456789abcdef"), TIMPANI_EVT_E_INVAL);
}

TEST_F(EvtLibTest, OpenOfTheSameTaskIdReturnsTheSameHandle)
{
    const timpani_evt_t a = timpani_evt_open(kWorker);

    const timpani_evt_t b = timpani_evt_open(kWorker);

    ASSERT_GE(a, 0);
    EXPECT_EQ(a, b);
}

TEST_F(EvtLibTest, PostWithABadHandleIsInval)
{
    ASSERT_NE(CreateActive(), nullptr);

    EXPECT_EQ(timpani_evt_post(-1, 0, nullptr, 0, nullptr),
              TIMPANI_EVT_E_INVAL);
    EXPECT_EQ(timpani_evt_post(1000, 0, nullptr, 0, nullptr),
              TIMPANI_EVT_E_INVAL);
}

TEST_F(EvtLibTest, PostWaitDoneRoundTrip)
{
    timpani_evt_slot* sl = CreateActive();
    ASSERT_NE(sl, nullptr);
    const timpani_evt_t h = timpani_evt_open(kWorker);
    const char payload[] = "hello";
    timpani_evt_id id{};
    ASSERT_EQ(timpani_evt_post(h, 0, payload, sizeof payload, &id), 0);
    timpani_evt_event ev{};
    int wait_rc = -100;
    int done_rc = -100;

    std::thread worker([&] {
        SetThreadName(kWorker);
        timpani_evt_init();
        wait_rc = timpani_evt_wait(&ev);
        done_rc = timpani_evt_done(TIMPANI_EVT_COMPLETED);
    });
    worker.join();

    EXPECT_EQ(wait_rc, 0);
    EXPECT_EQ(done_rc, 0);
    EXPECT_EQ(ev.gen, id.gen);
    EXPECT_EQ(ev.seq, id.seq);
    EXPECT_EQ(ev.len, sizeof payload);
    EXPECT_STREQ(reinterpret_cast<const char*>(ev.payload), payload);
    EXPECT_EQ(ev.t_deadline_ns, ev.t_arr_ns + kDeadlineNs);
    EXPECT_EQ(Ld(sl->cnt.accepted), 1u);
    EXPECT_EQ(Ld(sl->cnt.completed), 1u);
}

TEST_F(EvtLibTest, WaitBlocksUntilAPostWakesIt)
{
    timpani_evt_slot* sl = CreateActive();
    ASSERT_NE(sl, nullptr);
    const timpani_evt_t h = timpani_evt_open(kWorker);
    std::atomic<int> wait_rc{-100};

    std::thread worker([&] {
        SetThreadName(kWorker);
        timpani_evt_init();
        timpani_evt_event ev{};
        wait_rc.store(timpani_evt_wait(&ev));
        timpani_evt_done(TIMPANI_EVT_COMPLETED);
    });
    std::this_thread::sleep_for(kWaitHeadStart);
    EXPECT_EQ(wait_rc.load(), -100);
    ASSERT_EQ(timpani_evt_post(h, 0, nullptr, 0, nullptr), 0);
    worker.join();

    EXPECT_EQ(wait_rc.load(), 0);
    EXPECT_EQ(Ld(sl->cnt.completed), 1u);
}

TEST_F(EvtLibTest, WaitWithAnOpenJobAndDoneWithoutOneAreEState)
{
    ASSERT_NE(CreateActive(), nullptr);
    const timpani_evt_t h = timpani_evt_open(kWorker);
    ASSERT_EQ(timpani_evt_post(h, 0, nullptr, 0, nullptr), 0);
    int rc[5] = {-100, -100, -100, -100, -100};

    std::thread worker([&] {
        SetThreadName(kWorker);
        timpani_evt_init();
        timpani_evt_event ev{};
        rc[0] = timpani_evt_done(TIMPANI_EVT_COMPLETED);
        rc[1] = timpani_evt_wait(&ev);
        rc[2] = timpani_evt_wait(&ev);
        rc[3] = timpani_evt_done(TIMPANI_EVT_COMPLETED);
        rc[4] = timpani_evt_wait(nullptr);
    });
    worker.join();

    EXPECT_EQ(rc[0], TIMPANI_EVT_E_STATE);
    EXPECT_EQ(rc[1], 0);
    EXPECT_EQ(rc[2], TIMPANI_EVT_E_STATE);
    EXPECT_EQ(rc[3], 0);
    EXPECT_EQ(rc[4], TIMPANI_EVT_E_INVAL);
}

TEST_F(EvtLibTest, DoneAfterAnAbandoningDeactivationIsInactive)
{
    timpani_evt_slot* sl = CreateActive();
    ASSERT_NE(sl, nullptr);
    const timpani_evt_t h = timpani_evt_open(kWorker);
    ASSERT_EQ(timpani_evt_post(h, 0, nullptr, 0, nullptr), 0);
    int wait_rc = -100;
    int done_rc = -100;
    int second_done_rc = -100;

    std::thread worker([&] {
        SetThreadName(kWorker);
        timpani_evt_init();
        timpani_evt_event ev{};
        wait_rc = timpani_evt_wait(&ev);
        timpani_evt_shm_deactivate(shm_, kIdx, TIMPANI_EVT_ABANDON_RUNNING,
                                   ev.t_arr_ns);
        done_rc = timpani_evt_done(TIMPANI_EVT_COMPLETED);
        second_done_rc = timpani_evt_done(TIMPANI_EVT_COMPLETED);
    });
    worker.join();

    EXPECT_EQ(wait_rc, 0);
    EXPECT_EQ(done_rc, TIMPANI_EVT_E_INACTIVE);
    EXPECT_EQ(second_done_rc, TIMPANI_EVT_E_STATE);
    EXPECT_EQ(Ld(sl->cnt.abandoned), 1u);
}

TEST_F(EvtLibTest, WaitOnAnInactiveOrUnknownSourceIsInactive)
{
    ASSERT_NE(Create(), nullptr);
    ASSERT_EQ(timpani_evt_shm_pin(shm_, kIdx, kWorker), 0);
    int pinned_rc = -100;
    int unknown_rc = -100;

    std::thread pinned([&] {
        SetThreadName(kWorker);
        timpani_evt_init();
        timpani_evt_event ev{};
        pinned_rc = timpani_evt_wait(&ev);
    });
    std::thread unknown([&] {
        SetThreadName("nobody");
        timpani_evt_init();
        timpani_evt_event ev{};
        unknown_rc = timpani_evt_wait(&ev);
    });
    pinned.join();
    unknown.join();

    EXPECT_EQ(pinned_rc, TIMPANI_EVT_E_INACTIVE);
    EXPECT_EQ(unknown_rc, TIMPANI_EVT_E_INACTIVE);
}

void ExpectRejectedObject(const char* what)
{
    timpani_evt_init();
    const timpani_evt_t h = timpani_evt_open(kWorker);

    EXPECT_EQ(timpani_evt_post(h, 0, nullptr, 0, nullptr),
              TIMPANI_EVT_E_INACTIVE)
        << what;
}

TEST_F(EvtLibTest, ObjectOfAnotherMagicOrVersionOrTooSmallIsNotMapped)
{
    timpani_evt_slot* sl = CreateActive();
    ASSERT_NE(sl, nullptr);
    St(shm_->hdr.magic, 0x54494D50u);
    ExpectRejectedObject("magic");

    sl = CreateActive();
    ASSERT_NE(sl, nullptr);
    shm_->hdr.version = TIMPANI_EVT_SHM_VERSION + 1;
    ExpectRejectedObject("version");

    ASSERT_EQ(Create(64), nullptr);
    ExpectRejectedObject("size");
}

TEST_F(EvtLibTest, InitMapsTheReplacedObjectAndPostsLandThere)
{
    timpani_evt_slot* old_sl = CreateActive();
    ASSERT_NE(old_sl, nullptr);
    const timpani_evt_t h = timpani_evt_open(kWorker);
    ASSERT_EQ(timpani_evt_post(h, 0, nullptr, 0, nullptr), 0);
    timpani_evt_shm* old_shm = shm_;
    shm_ = nullptr;  // keep the old mapping to read its counters

    timpani_evt_slot* new_sl = CreateActive();
    ASSERT_NE(new_sl, nullptr);
    // A post does not map again by itself: it still lands in the old object.
    ASSERT_EQ(timpani_evt_post(h, 0, nullptr, 0, nullptr), 0);
    timpani_evt_init();
    const int rc = timpani_evt_post(h, 0, nullptr, 0, nullptr);

    EXPECT_EQ(rc, 0);
    EXPECT_EQ(Ld(old_sl->cnt.accepted), 2u);
    EXPECT_EQ(Ld(new_sl->cnt.accepted), 1u);
    munmap(old_shm, sizeof(timpani_evt_shm));
}

TEST_F(EvtLibTest, PosterAndWorkerExchangeThroughTheFutexWithoutLoss)
{
    timpani_evt_slot* sl = CreateActive();
    ASSERT_NE(sl, nullptr);
    const timpani_evt_t h = timpani_evt_open(kWorker);
    uint32_t received = 0;
    uint32_t out_of_order = 0;
    int last_rc = 0;

    std::thread worker([&] {
        SetThreadName(kWorker);
        timpani_evt_init();
        for (; received < kExchangeEvents; ++received) {
            timpani_evt_event ev{};
            last_rc = timpani_evt_wait(&ev);
            if (last_rc != 0) return;
            uint32_t n = 0;
            std::memcpy(&n, ev.payload, sizeof n);
            if (n != received) ++out_of_order;
            last_rc = timpani_evt_done(TIMPANI_EVT_COMPLETED);
            if (last_rc != 0) return;
        }
    });
    for (uint32_t n = 0; n < kExchangeEvents; ++n) {
        int rc;
        while ((rc = timpani_evt_post(h, 0, &n, sizeof n, nullptr)) ==
               TIMPANI_EVT_E_FULL)
            std::this_thread::yield();
        ASSERT_EQ(rc, 0) << "event " << n;
    }
    worker.join();

    EXPECT_EQ(last_rc, 0);
    EXPECT_EQ(received, kExchangeEvents);
    EXPECT_EQ(out_of_order, 0u);
    EXPECT_EQ(Ld(sl->cnt.completed), (uint64_t)kExchangeEvents);
}

// Last: fills the process-wide handle table.
TEST_F(EvtLibTest, HandleTableHoldsSixteenSources)
{
    const timpani_evt_t worker = timpani_evt_open(kWorker);
    int opened = 0;
    int full = 0;

    for (int i = 0; i < 20; ++i) {
        const std::string name = "src" + std::to_string(i);
        const timpani_evt_t h = timpani_evt_open(name.c_str());
        if (h >= 0) ++opened;
        if (h == TIMPANI_EVT_E_FULL) ++full;
    }

    EXPECT_EQ(opened, 15);  // kWorker holds the 16th entry
    EXPECT_EQ(full, 5);
    EXPECT_EQ(timpani_evt_open(kWorker), worker);
}

}  // namespace
