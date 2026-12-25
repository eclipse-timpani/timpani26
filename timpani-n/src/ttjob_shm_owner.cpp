// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#include "ttjob_shm_owner.h"

#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#include <atomic>
#include <cerrno>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <iostream>
#include <utility>

#include "../../sample-apps/src/timpani_ttjob_shm_proto.h"

namespace timpani {
namespace node {

namespace {

constexpr uint64_t NS_PER_SEC = 1000000000ULL;
// Applications of any user write their end records; the mode of shm_open() is
// reduced by the umask, so fchmod() sets it again.
constexpr mode_t TTJOB_SHM_MODE = 0666;
constexpr size_t TTJOB_SHM_SIZE = sizeof(timpani_ttjob_shm);

void log_errno(const char* what, const std::string& name, int err)
{
    std::cerr << "[TtJobShmOwner] " << what << " " << name
              << " failed: " << std::strerror(err) << std::endl;
}

// New nonzero instance_id: CLOCK_REALTIME in ns. It grows inside the process
// and differs from @found, the id in a reused object: after the wall clock
// was set back, a client of the earlier run must still see a change.
uint64_t make_instance_id(uint64_t found)
{
    static std::atomic<uint64_t> last{0};
    struct timespec ts;
    uint64_t now = 1;

    if (clock_gettime(CLOCK_REALTIME, &ts) == 0) {
        now = static_cast<uint64_t>(ts.tv_sec) * NS_PER_SEC +
              static_cast<uint64_t>(ts.tv_nsec);
    } else {
        log_errno("clock_gettime(CLOCK_REALTIME) for", "instance_id", errno);
    }
    uint64_t prev = last.load();
    uint64_t id;
    do {
        id = ttjob_next_instance_id(now, prev, found);
    } while (!last.compare_exchange_weak(prev, id));
    return id;
}

// Portable POSIX shm name: "/" and at least one more byte, no other "/".
bool valid_shm_name(const std::string& name)
{
    return name.size() > 1 && name[0] == '/' &&
           name.find('/', 1) == std::string::npos;
}

#ifdef __linux__
bool set_shared_mode(int fd, const std::string& name)
{
    if (fchmod(fd, TTJOB_SHM_MODE) == 0) return true;
    log_errno("fchmod 0666 of", name, errno);
    return false;
}
#else
// Host-test fallback only: Darwin refuses fchmod() on POSIX shm (EINVAL);
// the object keeps the shm_open() mode reduced by the umask.
bool set_shared_mode(int /*fd*/, const std::string& /*name*/) { return true; }
#endif

// Grows only. A client may still map the object of an earlier run, and an
// access behind a new, smaller end would kill it with SIGBUS.
bool ensure_size(int fd, const std::string& name)
{
    struct stat st;
    if (fstat(fd, &st) != 0) {
        log_errno("fstat of", name, errno);
        return false;
    }
    if (st.st_size >= static_cast<off_t>(TTJOB_SHM_SIZE)) return true;
    if (ftruncate(fd, static_cast<off_t>(TTJOB_SHM_SIZE)) == 0) return true;
    log_errno("ftruncate of", name, errno);
    return false;
}

// Mode, size and mapping of the object of @fd. nullptr (logged) on failure.
timpani_ttjob_shm* prepare_and_map(int fd, const std::string& name)
{
    if (!set_shared_mode(fd, name) || !ensure_size(fd, name)) return nullptr;
    void* p = mmap(nullptr, TTJOB_SHM_SIZE, PROT_READ | PROT_WRITE, MAP_SHARED,
                   fd, 0);
    if (p == MAP_FAILED) {
        log_errno("mmap of", name, errno);
        return nullptr;
    }
    return static_cast<timpani_ttjob_shm*>(p);
}

}  // namespace

const char* ttjob_shm_status_text(TtJobShmStatus status)
{
    switch (status) {
        case TtJobShmStatus::OK:
            return "ok";
        case TtJobShmStatus::ALREADY_CREATED:
            return "TT completion object already created";
        case TtJobShmStatus::INVALID_ARGUMENT:
            return "invalid argument";
        case TtJobShmStatus::OS_ERROR:
            return "system call failed";
    }
    return "unknown status";
}

uint64_t ttjob_next_instance_id(uint64_t now, uint64_t prev, uint64_t found)
{
    uint64_t id = now > prev ? now : prev + 1;
    while (id == 0 || id == found) ++id;  // at most two steps
    return id;
}

TtJobShmOwner::TtJobShmOwner(std::string shm_name)
    : shm_name_(std::move(shm_name))
{
}

TtJobShmOwner::~TtJobShmOwner() { deactivate(); }

TtJobShmStatus TtJobShmOwner::create()
{
    if (shm_ != nullptr) return TtJobShmStatus::ALREADY_CREATED;
    if (!valid_shm_name(shm_name_)) {
        std::cerr << "[TtJobShmOwner] bad shm name \"" << shm_name_
                  << "\": expected \"/name\" without another \"/\""
                  << std::endl;
        return TtJobShmStatus::INVALID_ARGUMENT;
    }

    // No unlink and no O_EXCL: an existing object is reused in place.
    const int fd =
        shm_open(shm_name_.c_str(), O_CREAT | O_RDWR, TTJOB_SHM_MODE);
    if (fd < 0) {
        log_errno("shm_open(O_CREAT) of", shm_name_, errno);
        return TtJobShmStatus::OS_ERROR;
    }
    timpani_ttjob_shm* shm = prepare_and_map(fd, shm_name_);
    if (close(fd) != 0) log_errno("close of", shm_name_, errno);
    if (shm == nullptr) return TtJobShmStatus::OS_ERROR;

    const uint64_t id =
        make_instance_id(timpani_ttjob_ld64(&shm->hdr.instance_id));
    if (timpani_ttjob_shm_format(shm, id) != 0) {  // id is never 0
        std::cerr << "[TtJobShmOwner] format of " << shm_name_ << " refused"
                  << std::endl;
        if (munmap(shm, TTJOB_SHM_SIZE) != 0)
            log_errno("munmap after a failed format of", shm_name_, errno);
        return TtJobShmStatus::OS_ERROR;
    }
    shm_ = shm;
    std::cout << "[TtJobShmOwner] shm " << shm_name_ << " ready, instance_id "
              << id << std::endl;
    return TtJobShmStatus::OK;
}

void TtJobShmOwner::deactivate()
{
    if (shm_ == nullptr) return;
    timpani_ttjob_shm_deactivate(shm_);
    if (munmap(shm_, TTJOB_SHM_SIZE) != 0)
        log_errno("munmap of", shm_name_, errno);
    shm_ = nullptr;
}

}  // namespace node
}  // namespace timpani
