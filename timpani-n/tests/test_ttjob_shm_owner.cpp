// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// Feature 013 P1: TtJobShmOwner, the daemon-side owner of the TT completion
// object, on a real POSIX shared memory object with a name of its own, so a
// running timpani-n is never touched. A second mapping plays the client that
// kept the object mapped over a daemon restart.

#include <fcntl.h>
#include <gtest/gtest.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#include <cerrno>
#include <cstddef>
#include <cstdint>
#include <string>

#include "timpani_ttjob_test_util.h"
#include "ttjob_shm_owner.h"

namespace {

using timpani::node::ttjob_next_instance_id;
using timpani::node::TtJobShmOwner;
using timpani::node::TtJobShmStatus;
using ttjob_test::Ld;
using ttjob_test::RecOf;
using ttjob_test::St;

constexpr char kName[] = "/ttjob_owner_ut";
constexpr size_t kObjectSize = sizeof(timpani_ttjob_shm);
constexpr mode_t kPrivateMode = 0600;
constexpr uint32_t kGen = 7;
constexpr uint32_t kCounter = 42;

// The object as another process maps it; it stays mapped until the end of
// the test, whatever the owner does.
class ClientMapping
{
  public:
    ClientMapping()
    {
        const int fd = shm_open(kName, O_RDWR, 0);
        if (fd < 0) return;
        void* p = mmap(nullptr, kObjectSize, PROT_READ | PROT_WRITE, MAP_SHARED,
                       fd, 0);
        close(fd);
        if (p != MAP_FAILED) shm_ = static_cast<timpani_ttjob_shm*>(p);
    }
    ~ClientMapping()
    {
        if (shm_ != nullptr) munmap(shm_, kObjectSize);
    }
    ClientMapping(const ClientMapping&) = delete;
    ClientMapping& operator=(const ClientMapping&) = delete;

    timpani_ttjob_shm* get() const { return shm_; }
    uint64_t InstanceId() const { return Ld(shm_->hdr.instance_id); }

  private:
    timpani_ttjob_shm* shm_ = nullptr;
};

bool NameExists()
{
    const int fd = shm_open(kName, O_RDONLY, 0);
    if (fd < 0) return false;
    close(fd);
    return true;
}

// An object that this daemon run did not create.
bool MakeOldObject(size_t size)
{
    const int fd = shm_open(kName, O_CREAT | O_EXCL | O_RDWR, kPrivateMode);
    if (fd < 0) return false;
    const bool ok = ftruncate(fd, static_cast<off_t>(size)) == 0;
    close(fd);
    return ok;
}

bool StatObject(struct stat* st)
{
    const int fd = shm_open(kName, O_RDONLY, 0);
    if (fd < 0) return false;
    const bool ok = fstat(fd, st) == 0;
    close(fd);
    return ok;
}

// Bytes after the header that are not 0.
size_t NonZeroSlotBytes(const timpani_ttjob_shm* shm)
{
    const auto* bytes = reinterpret_cast<const uint8_t*>(shm->slots);
    size_t n = 0;
    for (size_t i = 0; i < sizeof shm->slots; ++i)
        n += __atomic_load_n(&bytes[i], __ATOMIC_SEQ_CST) != 0 ? 1 : 0;
    return n;
}

class TtJobShmOwnerTest : public ::testing::Test
{
  protected:
    void SetUp() override { shm_unlink(kName); }
    void TearDown() override
    {
        owner_.deactivate();
        shm_unlink(kName);
    }

    TtJobShmOwner owner_{kName};
};

// ---- create ----

TEST_F(TtJobShmOwnerTest, DefaultNameIsTheNameOfTheLibrary)
{
    // Arrange: create() is not called, so no live object is touched
    TtJobShmOwner owner;

    // Act + Assert
    EXPECT_EQ(owner.shm_name(), TIMPANI_TTJOB_SHM_NAME);
    EXPECT_EQ(owner.object(), nullptr);
}

TEST_F(TtJobShmOwnerTest, CreateGivesAValidEmptyObject)
{
    // Act
    const TtJobShmStatus rc = owner_.create();

    // Assert
    ASSERT_EQ(rc, TtJobShmStatus::OK);
    ASSERT_NE(owner_.object(), nullptr);
    const ClientMapping client;
    ASSERT_NE(client.get(), nullptr);
    EXPECT_TRUE(timpani_ttjob_shm_header_ok(client.get()));
    EXPECT_NE(client.InstanceId(), 0u);
    EXPECT_EQ(client.InstanceId(), Ld(owner_.object()->hdr.instance_id));
    EXPECT_EQ(NonZeroSlotBytes(client.get()), 0u);
}

TEST_F(TtJobShmOwnerTest, ReuseKeepsTheObjectInPlace)
{
    // Arrange: a client of the first run holds a bind word and a record; the
    // first run ends without deactivate(), as after a crash
    TtJobShmOwner first(kName);
    ASSERT_EQ(first.create(), TtJobShmStatus::OK);
    const ClientMapping client;
    ASSERT_NE(client.get(), nullptr);
    const uint64_t first_id = client.InstanceId();
    timpani_ttjob_slot* sl = &client.get()->slots[TIMPANI_TTJOB_SLOTS - 1];
    timpani_ttjob_rec& rec = RecOf(sl, kCounter);
    St(sl->bind_word, timpani_ttjob_bind_make(kGen, kCounter));
    St(rec.word, timpani_ttjob_w_make(kCounter, TIMPANI_TTJOB_ST_DONE));
    St(rec.t_end_ns, ttjob_test::kT0);
    St(rec.tt_gen, kGen);
    ASSERT_NE(NonZeroSlotBytes(client.get()), 0u);

    // Act
    const TtJobShmStatus rc = owner_.create();

    // Assert: the old mapping shows the new run
    ASSERT_EQ(rc, TtJobShmStatus::OK);
    EXPECT_TRUE(timpani_ttjob_shm_header_ok(client.get()));
    EXPECT_NE(client.InstanceId(), first_id);
    EXPECT_EQ(client.InstanceId(), Ld(owner_.object()->hdr.instance_id));
    EXPECT_EQ(NonZeroSlotBytes(client.get()), 0u);
}

TEST_F(TtJobShmOwnerTest, ReuseRepairsAnObjectWithAForeignHeader)
{
    // Arrange: right size, but nothing in the header is valid
    ASSERT_TRUE(MakeOldObject(kObjectSize));
    const ClientMapping client;
    ASSERT_NE(client.get(), nullptr);
    St(client.get()->hdr.magic, 0x12345678U);
    St(client.get()->hdr.version, TIMPANI_TTJOB_SHM_VERSION + 1);
    St(client.get()->hdr.slot_size, 1U);

    // Act
    const TtJobShmStatus rc = owner_.create();

    // Assert
    ASSERT_EQ(rc, TtJobShmStatus::OK);
    EXPECT_TRUE(timpani_ttjob_shm_header_ok(client.get()));
}

TEST_F(TtJobShmOwnerTest, LargerObjectIsNotShrunk)
{
    // Arrange
    constexpr off_t kLarger = 4 * 65536;
    ASSERT_TRUE(MakeOldObject(static_cast<size_t>(kLarger)));

    // Act
    const TtJobShmStatus rc = owner_.create();

    // Assert: a client that maps all of it would get SIGBUS otherwise
    ASSERT_EQ(rc, TtJobShmStatus::OK);
    struct stat st;
    ASSERT_TRUE(StatObject(&st));
    EXPECT_EQ(st.st_size, kLarger);
}

TEST_F(TtJobShmOwnerTest, TooSmallObjectIsGrown)
{
#ifdef __APPLE__
    GTEST_SKIP() << "Darwin sizes a shared memory object only once";
#endif
    // Arrange
    constexpr size_t kSmall = 64;
    ASSERT_TRUE(MakeOldObject(kSmall));

    // Act
    const TtJobShmStatus rc = owner_.create();

    // Assert
    ASSERT_EQ(rc, TtJobShmStatus::OK);
    struct stat st;
    ASSERT_TRUE(StatObject(&st));
    EXPECT_EQ(st.st_size, static_cast<off_t>(kObjectSize));
    EXPECT_TRUE(timpani_ttjob_shm_header_ok(owner_.object()));
}

TEST_F(TtJobShmOwnerTest, ObjectIsWritableForOtherUsers)
{
#ifndef __linux__
    GTEST_SKIP() << "Darwin refuses fchmod() on shared memory";
#endif
    // Arrange: an old object that only its owner may open
    constexpr mode_t kPermMask = 0777;
    constexpr mode_t kSharedMode = 0666;
    ASSERT_TRUE(MakeOldObject(kObjectSize));

    // Act
    const TtJobShmStatus rc = owner_.create();

    // Assert
    ASSERT_EQ(rc, TtJobShmStatus::OK);
    struct stat st;
    ASSERT_TRUE(StatObject(&st));
    EXPECT_EQ(st.st_mode & kPermMask, kSharedMode);
}

// ---- instance_id ----

TEST_F(TtJobShmOwnerTest, EveryCreateHasANewInstanceId)
{
    // Arrange
    constexpr int kRuns = 20;
    uint64_t last = 0;

    for (int i = 0; i < kRuns; ++i) {
        // Act
        TtJobShmOwner owner(kName);
        ASSERT_EQ(owner.create(), TtJobShmStatus::OK);

        // Assert
        const uint64_t id = Ld(owner.object()->hdr.instance_id);
        EXPECT_GT(id, last);
        last = id;
    }
}

TEST(TtJobInstanceIdTest, FollowsTheClockAndGrowsWhenItDoesNotAdvance)
{
    // Arrange
    constexpr uint64_t kPrev = 1000;
    constexpr uint64_t kNoId = 0;

    // Act + Assert: clock later, equal, and set back
    EXPECT_EQ(ttjob_next_instance_id(kPrev + 5, kPrev, kNoId), kPrev + 5);
    EXPECT_EQ(ttjob_next_instance_id(kPrev, kPrev, kNoId), kPrev + 1);
    EXPECT_EQ(ttjob_next_instance_id(kPrev - 5, kPrev, kNoId), kPrev + 1);
}

TEST(TtJobInstanceIdTest, SkipsTheIdFoundInTheObject)
{
    // Arrange
    constexpr uint64_t kPrev = 1000;
    constexpr uint64_t kNow = 2000;

    // Act + Assert: found is the clock value, then the value after prev
    EXPECT_EQ(ttjob_next_instance_id(kNow, kPrev, kNow), kNow + 1);
    EXPECT_EQ(ttjob_next_instance_id(kPrev, kPrev, kPrev + 1), kPrev + 2);
}

TEST(TtJobInstanceIdTest, IsNeverZeroAtTheWrap)
{
    // Act + Assert: the wrap comes from prev, from found, and from prev with
    // the first value after the wrap already in the object
    EXPECT_EQ(ttjob_next_instance_id(5, UINT64_MAX, 0), 1u);
    EXPECT_EQ(ttjob_next_instance_id(UINT64_MAX, 5, UINT64_MAX), 1u);
    EXPECT_EQ(ttjob_next_instance_id(5, UINT64_MAX, 1), 2u);
    EXPECT_EQ(ttjob_next_instance_id(0, 0, 0), 1u);
}

TEST_F(TtJobShmOwnerTest, ReuseDiffersFromAnIdAheadOfTheClock)
{
    // Arrange: the id of a run before the wall clock was set back, and the
    // largest value. The object gets an id from the clock in both cases; the
    // case of an equal id is in TtJobInstanceIdTest.
    constexpr uint64_t kOneHourNs = 3600ULL * 1000000000ULL;
    ASSERT_EQ(owner_.create(), TtJobShmStatus::OK);
    const ClientMapping client;
    ASSERT_NE(client.get(), nullptr);
    const uint64_t ahead[] = {client.InstanceId() + kOneHourNs, UINT64_MAX};

    for (const uint64_t old_id : ahead) {
        owner_.deactivate();
        St(client.get()->hdr.instance_id, old_id);

        // Act
        ASSERT_EQ(owner_.create(), TtJobShmStatus::OK);

        // Assert
        EXPECT_NE(client.InstanceId(), old_id);
        EXPECT_NE(client.InstanceId(), 0u);
        EXPECT_TRUE(timpani_ttjob_shm_header_ok(client.get()));
    }
}

// ---- deactivate ----

TEST_F(TtJobShmOwnerTest, DeactivateSetsMagicZeroAndKeepsTheName)
{
    // Arrange
    ASSERT_EQ(owner_.create(), TtJobShmStatus::OK);
    const ClientMapping client;
    ASSERT_NE(client.get(), nullptr);
    const uint64_t id = client.InstanceId();

    // Act
    owner_.deactivate();

    // Assert
    EXPECT_EQ(owner_.object(), nullptr);
    EXPECT_EQ(Ld(client.get()->hdr.magic), 0u);
    EXPECT_EQ(client.InstanceId(), id);
    EXPECT_TRUE(NameExists());
}

TEST_F(TtJobShmOwnerTest, DeactivateTwiceIsSafe)
{
    // Arrange
    ASSERT_EQ(owner_.create(), TtJobShmStatus::OK);
    owner_.deactivate();
    TtJobShmOwner next(kName);
    ASSERT_EQ(next.create(), TtJobShmStatus::OK);

    // Act
    owner_.deactivate();

    // Assert: the second call does not stop the object of the next owner
    EXPECT_EQ(owner_.object(), nullptr);
    EXPECT_TRUE(timpani_ttjob_shm_header_ok(next.object()));
}

TEST_F(TtJobShmOwnerTest, DestructorDeactivates)
{
    // Arrange
    ASSERT_EQ(owner_.create(), TtJobShmStatus::OK);
    const ClientMapping client;
    ASSERT_NE(client.get(), nullptr);
    owner_.deactivate();

    // Act
    {
        TtJobShmOwner scoped(kName);
        ASSERT_EQ(scoped.create(), TtJobShmStatus::OK);
        ASSERT_TRUE(timpani_ttjob_shm_header_ok(client.get()));
    }

    // Assert
    EXPECT_EQ(Ld(client.get()->hdr.magic), 0u);
    EXPECT_TRUE(NameExists());
}

// ---- refused and failed calls ----

TEST_F(TtJobShmOwnerTest, CreateTwiceIsRefused)
{
    // Arrange
    ASSERT_EQ(owner_.create(), TtJobShmStatus::OK);
    const timpani_ttjob_shm* const shm = owner_.object();
    const uint64_t id = Ld(shm->hdr.instance_id);

    // Act
    const TtJobShmStatus rc = owner_.create();

    // Assert: the running object is not formatted again
    EXPECT_EQ(rc, TtJobShmStatus::ALREADY_CREATED);
    EXPECT_EQ(owner_.object(), shm);
    EXPECT_EQ(Ld(shm->hdr.instance_id), id);
    EXPECT_TRUE(timpani_ttjob_shm_header_ok(shm));
}

TEST_F(TtJobShmOwnerTest, BadNameIsRefusedAndLeavesNoObject)
{
    // Arrange: a portable name is "/" plus at least one byte without "/"
    const std::string bad_names[] = {"", "/", "ttjob_owner_ut", "/a/b"};

    for (const std::string& name : bad_names) {
        TtJobShmOwner bad(name);

        // Act
        const TtJobShmStatus rc = bad.create();

        // Assert
        EXPECT_EQ(rc, TtJobShmStatus::INVALID_ARGUMENT) << name;
        EXPECT_EQ(bad.object(), nullptr) << name;
    }
    EXPECT_FALSE(NameExists());
}

TEST_F(TtJobShmOwnerTest, FailedSystemCallLeavesNoObject)
{
    // Arrange: longer than any limit (Darwin 31, Linux 255)
    constexpr size_t kTooLong = 300;
    TtJobShmOwner bad("/" + std::string(kTooLong, 'x'));

    // Act
    const TtJobShmStatus rc = bad.create();

    // Assert
    EXPECT_EQ(rc, TtJobShmStatus::OS_ERROR);
    EXPECT_EQ(bad.object(), nullptr);
    bad.deactivate();  // nothing to undo, must not crash
}

TEST_F(TtJobShmOwnerTest, EveryStatusHasItsOwnText)
{
    // Arrange
    const TtJobShmStatus all[] = {
        TtJobShmStatus::OK, TtJobShmStatus::ALREADY_CREATED,
        TtJobShmStatus::INVALID_ARGUMENT, TtJobShmStatus::OS_ERROR};

    // Act + Assert
    for (const TtJobShmStatus a : all) {
        const std::string text = timpani::node::ttjob_shm_status_text(a);
        EXPECT_FALSE(text.empty());
        for (const TtJobShmStatus b : all) {
            if (a != b) {
                EXPECT_NE(text, timpani::node::ttjob_shm_status_text(b));
            }
        }
    }
}

}  // namespace
