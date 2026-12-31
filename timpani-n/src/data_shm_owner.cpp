// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#include "data_shm_owner.h"

#include <fcntl.h>
#include <grp.h>
#include <linux/futex.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

#include <atomic>
#include <cerrno>
#include <climits>
#include <cstdio>
#include <cstring>
#include <iostream>
#include <utility>
#include <vector>

namespace timpani {
namespace node {

namespace {

constexpr mode_t kDataShmMode = 0660;
constexpr size_t kDataShmSize = sizeof(struct timpani_data_shm);
constexpr uint64_t NS_PER_SEC = 1000000000ULL;
constexpr uint64_t NS_PER_MS = 1000000ULL;

std::string shm_path(const std::string& name) { return "/dev/shm" + name; }

uint64_t clock_ns(clockid_t clock)
{
    struct timespec ts = {};
    clock_gettime(clock, &ts);
    return static_cast<uint64_t>(ts.tv_sec) * NS_PER_SEC +
           static_cast<uint64_t>(ts.tv_nsec);
}

// New nonzero instance_id that only grows inside the process.
uint64_t make_instance_id()
{
    static std::atomic<uint64_t> last{0};
    const uint64_t now = clock_ns(CLOCK_REALTIME);
    uint64_t previous = last.load();
    uint64_t id;
    do {
        id = now > previous ? now : previous + 1;
    } while (!last.compare_exchange_weak(previous, id));
    return id;
}

struct timpani_data_shm* map_object(int fd)
{
    void* address =
        mmap(nullptr, kDataShmSize, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    return address == MAP_FAILED
               ? nullptr
               : static_cast<struct timpani_data_shm*>(address);
}

// LLD-009 4.2 step 7: refuse new writers, wait for the admitted ones, then
// invalidate and wake every waiter. False: writers were abandoned after
// TIMPANI_DATA_PUB_SHUTDOWN_DRAIN_MS.
bool invalidate(volatile struct timpani_data_shm* shm)
{
    auto* guard = const_cast<uint32_t*>(&shm->header.publication_guard);
    __atomic_fetch_or(guard, TIMPANI_DATA_PUB_WRITER_PENDING, __ATOMIC_SEQ_CST);
    const uint64_t deadline = clock_ns(CLOCK_MONOTONIC) +
                              TIMPANI_DATA_PUB_SHUTDOWN_DRAIN_MS * NS_PER_MS;
    bool drained = true;
    for (;;) {
        const uint32_t word = __atomic_load_n(guard, __ATOMIC_SEQ_CST);
        if ((word & TIMPANI_DATA_PUB_ACTIVE_MASK) == 0U) break;
        const uint64_t now = clock_ns(CLOCK_MONOTONIC);
        if (now >= deadline) {
            drained = false;
            break;
        }
        const struct timespec remaining = {
            static_cast<time_t>((deadline - now) / NS_PER_SEC),
            static_cast<long>((deadline - now) % NS_PER_SEC)};
        syscall(SYS_futex, guard, FUTEX_WAIT, word, &remaining, nullptr, 0);
    }

    timpani_data_st32(&shm->header.magic, 0U);
    const uint64_t generation =
        timpani_data_ld64(&shm->header.publication_generation);
    timpani_data_st64(&shm->header.publication_generation,
                      (generation | 1ULL) + ((generation & 1ULL) ? 2ULL : 0));
    for (uint32_t i = 0; i < TIMPANI_DATA_MAX_TASKS; ++i) {
        auto* counter =
            const_cast<uint32_t*>(&shm->pipeline[i].dispatch_counter);
        __atomic_add_fetch(counter, 1U, __ATOMIC_SEQ_CST);
        timpani_data_wake(counter, INT_MAX);
    }
    return drained;
}

void set_writer_group(int fd, const std::string& group)
{
    if (group.empty()) return;
    struct group entry = {};
    struct group* found = nullptr;
    std::vector<char> buffer(16384);
    if (getgrnam_r(group.c_str(), &entry, buffer.data(), buffer.size(),
                   &found) != 0 ||
        !found) {
        std::cerr << "[DataShmOwner] group " << group
                  << " not found: /timpani_data is writable by the daemon "
                     "user and group only"
                  << std::endl;
        return;
    }
    if (fchown(fd, static_cast<uid_t>(-1), found->gr_gid) != 0) {
        std::cerr << "[DataShmOwner] fchown to group " << group
                  << " failed: " << std::strerror(errno) << std::endl;
    }
}

}  // namespace

DataShmOwner::DataShmOwner(std::string name, std::string writer_group)
    : name_(std::move(name)), writer_group_(std::move(writer_group))
{
}

DataShmOwner::~DataShmOwner() { retire(); }

void DataShmOwner::retire_stale() noexcept
{
    const int fd = shm_open(name_.c_str(), O_RDWR, 0);
    if (fd < 0) return;
    struct stat status = {};
    if (fstat(fd, &status) == 0 &&
        status.st_size == static_cast<off_t>(kDataShmSize)) {
        if (struct timpani_data_shm* stale = map_object(fd)) {
            invalidate(stale);
            munmap(stale, kDataShmSize);
        }
    }
    close(fd);
    shm_unlink(name_.c_str());
}

bool DataShmOwner::create(const phase0::PipelineImage& image,
                          uint64_t schedule_generation,
                          uint64_t origin_epoch_ns, uint64_t hyperperiod_us,
                          std::string& error, int& error_number)
{
    retire();
    retire_stale();

    // Built under a staging name and renamed, so no client sees an object
    // without its size, mode, group or contents.
    const std::string staging = name_ + ".new";
    shm_unlink(staging.c_str());
    const int fd =
        shm_open(staging.c_str(), O_CREAT | O_EXCL | O_RDWR, kDataShmMode);
    auto fail = [&](const char* what) {
        error_number = errno;
        error = std::string(what) + " " + name_ +
                " failed: " + std::strerror(error_number);
        if (fd >= 0) close(fd);
        shm_unlink(staging.c_str());
        return false;
    };
    if (fd < 0) return fail("shm_open of");
    set_writer_group(fd, writer_group_);
    if (fchmod(fd, kDataShmMode) != 0) return fail("fchmod of");
    if (ftruncate(fd, static_cast<off_t>(kDataShmSize)) != 0) {
        return fail("ftruncate of");
    }
    struct timpani_data_shm* shm = map_object(fd);
    if (!shm) return fail("mmap of");

    const uint64_t instance = make_instance_id();
    struct timpani_data_header& header = shm->header;
    header.abi_version = TIMPANI_DATA_ABI_VERSION;
    header.abi_size = kDataShmSize;
    header.instance_id = instance;
    header.publication_generation = 1;  // odd until publish()
    header.schedule_generation = schedule_generation;
    header.origin_epoch_ns = origin_epoch_ns;
    header.hyperperiod_us = hyperperiod_us;
    header.n_pipeline_tasks = image.n_tasks;
    header.max_pipeline_tasks = TIMPANI_DATA_MAX_TASKS;
    std::memcpy(shm->pipeline, image.slots.data(), sizeof(shm->pipeline));

    if (std::rename(shm_path(staging).c_str(), shm_path(name_).c_str()) != 0) {
        munmap(shm, kDataShmSize);
        return fail("rename to");
    }
    close(fd);

    shm_ = shm;
    runtime_.shm = shm;
    runtime_.instance_id = instance;
    runtime_.publication_generation = 2;
    runtime_.schedule_generation = schedule_generation;
    runtime_.source_ordinal.fill(0);
    return true;
}

void DataShmOwner::publish() noexcept
{
    if (!shm_) return;
    // The RT gate also checks the pair, so nothing fires before the marker.
    runtime_.enabled.store(true, std::memory_order_release);
    timpani_data_st32(&shm_->header.magic, TIMPANI_DATA_MAGIC);
    timpani_data_st64(&shm_->header.publication_generation,
                      runtime_.publication_generation);
}

void DataShmOwner::retire() noexcept
{
    if (!shm_) return;
    runtime_.enabled.store(false, std::memory_order_release);
    if (!invalidate(shm_)) {
        std::cerr << "[DataShmOwner] a " << name_
                  << " writer did not leave in time; abandoned" << std::endl;
    }
    shm_unlink(name_.c_str());
    munmap(const_cast<struct timpani_data_shm*>(shm_), kDataShmSize);
    shm_ = nullptr;
    runtime_.shm = nullptr;
}

}  // namespace node
}  // namespace timpani
