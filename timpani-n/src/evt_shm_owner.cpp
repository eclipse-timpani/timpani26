// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#include "evt_shm_owner.h"

#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#ifdef __linux__
#include <linux/futex.h>
#include <sys/syscall.h>
#endif

#include <cerrno>
#include <climits>
#include <cstring>
#include <iostream>
#include <utility>

namespace timpani {
namespace node {

namespace {

constexpr uint64_t NS_PER_SEC = 1000000000ULL;
constexpr uint64_t LOW32_MASK = 0xFFFFFFFFULL;
// Applications of any user post into the object; shm_open's mode is
// reduced by the umask, so fchmod sets it again (LLD §5.6 protocol 7).
constexpr mode_t EVT_SHM_MODE = 0666;
constexpr size_t EVT_SHM_SIZE = sizeof(timpani_evt_shm);

void log_errno(const char* what, const std::string& name, int err)
{
    std::cerr << "[EvtShmOwner] " << what << " " << name
              << " failed: " << std::strerror(err) << std::endl;
}

// CLOCK_MONOTONIC in ns: the time base of t_arr and t_dl. false on failure.
bool mono_now_ns(uint64_t* out)
{
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) {
        log_errno("clock_gettime(CLOCK_MONOTONIC) for", "the close rule",
                  errno);
        return false;
    }
    *out = static_cast<uint64_t>(ts.tv_sec) * NS_PER_SEC +
           static_cast<uint64_t>(ts.tv_nsec);
    return true;
}

// New nonzero instance_id: CLOCK_REALTIME ns at creation (LLD §5.6). Its
// low 32 bits go into every gen, so they are kept nonzero, and ids only
// grow within the process so a re-created object never repeats one.
uint64_t make_instance_id()
{
    static std::atomic<uint64_t> last{0};
    struct timespec ts;
    uint64_t id = 1;

    if (clock_gettime(CLOCK_REALTIME, &ts) == 0) {
        id = static_cast<uint64_t>(ts.tv_sec) * NS_PER_SEC +
             static_cast<uint64_t>(ts.tv_nsec);
    } else {
        log_errno("clock_gettime(CLOCK_REALTIME) for", "instance_id", errno);
    }
    uint64_t prev = last.load();
    do {
        if (id <= prev) id = prev + 1;
        if ((id & LOW32_MASK) == 0) id |= 1;
    } while (!last.compare_exchange_weak(prev, id));
    return id;
}

#ifdef __linux__
// Shared futex (no FUTEX_PRIVATE_FLAG): waiters are in other processes.
void wake_all(uint32_t* word, const std::string& task_name)
{
    if (syscall(SYS_futex, word, FUTEX_WAKE, INT_MAX, nullptr, nullptr, 0) <
        0) {
        // The state change is already published; a waiter still sees it at
        // its next periodic re-check (100 ms in the library).
        log_errno("FUTEX_WAKE of slot", task_name, errno);
    }
}
#else
// Host-test fallback only: the library's non-Linux wait polls the word.
void wake_all(uint32_t* /*word*/, const std::string& /*task_name*/) {}
#endif

// Portable POSIX shm name: "/" and at least one more byte, no other "/".
bool valid_shm_name(const std::string& name)
{
    return name.size() > 1 && name[0] == '/' &&
           name.find('/', 1) == std::string::npos;
}

bool valid_task_name(const std::string& name)
{
    return !name.empty() && name.size() < TIMPANI_EVT_NAME_LEN &&
           name.find('\0') == std::string::npos;
}

#ifdef __linux__
bool set_shared_mode(int fd, const std::string& name)
{
    if (fchmod(fd, EVT_SHM_MODE) == 0) return true;
    log_errno("fchmod 0666 of", name, errno);
    return false;
}
#else
// Host-test fallback only: Darwin refuses fchmod() on POSIX shm (EINVAL);
// the object keeps the shm_open() mode reduced by the umask.
bool set_shared_mode(int /*fd*/, const std::string& /*name*/) { return true; }
#endif

// Sizes and maps the fresh object of @fd. nullptr (logged) on failure.
timpani_evt_shm* size_and_map(int fd, const std::string& name)
{
    if (!set_shared_mode(fd, name)) return nullptr;
    if (ftruncate(fd, static_cast<off_t>(EVT_SHM_SIZE)) != 0) {
        log_errno("ftruncate of", name, errno);
        return nullptr;
    }
    void* p =
        mmap(nullptr, EVT_SHM_SIZE, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    if (p == MAP_FAILED) {
        log_errno("mmap of", name, errno);
        return nullptr;
    }
    return static_cast<timpani_evt_shm*>(p);
}

}  // namespace

const char* evt_shm_status_text(EvtShmStatus status)
{
    switch (status) {
        case EvtShmStatus::OK:
            return "ok";
        case EvtShmStatus::UNAVAILABLE:
            return "Event object not available";
        case EvtShmStatus::ALREADY_CREATED:
            return "Event object already created";
        case EvtShmStatus::INVALID_ARGUMENT:
            return "invalid argument";
        case EvtShmStatus::NOT_PINNED:
            return "task name not pinned";
        case EvtShmStatus::NO_FREE_SLOT:
            return "no free Event slot";
        case EvtShmStatus::OS_ERROR:
            return "system call failed";
    }
    return "unknown status";
}

EvtShmOwner::EvtShmOwner(std::string shm_name) : shm_name_(std::move(shm_name))
{
}

EvtShmOwner::~EvtShmOwner() { destroy(); }

EvtShmStatus EvtShmOwner::create()
{
    std::lock_guard<std::mutex> lock(mu_);
    if (shm_.load() != nullptr) return EvtShmStatus::ALREADY_CREATED;
    if (!valid_shm_name(shm_name_)) {
        std::cerr << "[EvtShmOwner] bad shm name \"" << shm_name_
                  << "\": expected \"/name\" without another \"/\""
                  << std::endl;
        return EvtShmStatus::INVALID_ARGUMENT;
    }
    return map_new_object_locked();
}

EvtShmStatus EvtShmOwner::map_new_object_locked()
{
    // P1: an old object is dropped without a closing sweep; applications
    // still mapping it get E_INACTIVE only after their next init.
    if (shm_unlink(shm_name_.c_str()) != 0 && errno != ENOENT)
        log_errno("shm_unlink of the old", shm_name_, errno);

    const int fd =
        shm_open(shm_name_.c_str(), O_CREAT | O_EXCL | O_RDWR, EVT_SHM_MODE);
    if (fd < 0) {
        log_errno("shm_open(O_CREAT|O_EXCL) of", shm_name_, errno);
        return EvtShmStatus::OS_ERROR;
    }
    timpani_evt_shm* shm = size_and_map(fd, shm_name_);
    if (close(fd) != 0) log_errno("close of", shm_name_, errno);
    if (shm == nullptr) {
        if (shm_unlink(shm_name_.c_str()) != 0)
            log_errno("shm_unlink after a failed create of", shm_name_, errno);
        return EvtShmStatus::OS_ERROR;
    }

    const uint64_t id = make_instance_id();
    if (timpani_evt_shm_format(shm, id) != 0) {  // id is never 0
        std::cerr << "[EvtShmOwner] format of " << shm_name_ << " refused"
                  << std::endl;
        if (munmap(shm, EVT_SHM_SIZE) != 0)
            log_errno("munmap after a failed format of", shm_name_, errno);
        if (shm_unlink(shm_name_.c_str()) != 0)
            log_errno("shm_unlink after a failed format of", shm_name_, errno);
        return EvtShmStatus::OS_ERROR;
    }
    shm_.store(shm);
    std::cout << "[EvtShmOwner] shm " << shm_name_ << " created, instance_id "
              << id << std::endl;
    return EvtShmStatus::OK;
}

void EvtShmOwner::destroy()
{
    std::lock_guard<std::mutex> lock(mu_);
    timpani_evt_shm* shm = shm_.load();
    if (shm == nullptr) return;

    deactivate_all_locked();
    shm_.store(nullptr);
    if (munmap(shm, EVT_SHM_SIZE) != 0)
        log_errno("munmap of", shm_name_, errno);
    if (shm_unlink(shm_name_.c_str()) != 0)
        log_errno("shm_unlink of", shm_name_, errno);
}

void EvtShmOwner::deactivate_all_locked()
{
    timpani_evt_shm* shm = shm_.load();
    uint64_t now_ns = 0;

    // Without a clock the close rule counts no misses (now = 0); the
    // daemon is stopping, so nothing would report them anyway.
    if (!mono_now_ns(&now_ns))
        std::cerr << "[EvtShmOwner] shutdown close counts no misses"
                  << std::endl;
    for (uint32_t i = 0; i < TIMPANI_EVT_SLOTS; ++i) {
        timpani_evt_slot* sl = &shm->slots[i];
        if (timpani_evt_ld32(&sl->active) == 0) continue;
        char name[TIMPANI_EVT_NAME_LEN];
        timpani_evt_shm_load_name(sl, name);
        // KEEP_RUNNING: a live worker still ends its own Job.
        const int rc = timpani_evt_shm_deactivate(
            shm, i, TIMPANI_EVT_KEEP_RUNNING, now_ns);
        if (rc != 0) {
            std::cerr << "[EvtShmOwner] shutdown deactivation of " << name
                      << " refused (" << rc << ")" << std::endl;
            continue;
        }
        wake_all(&sl->counter, name);
    }
}

bool EvtShmOwner::available() const { return shm_.load() != nullptr; }

uint64_t EvtShmOwner::instance_id() const
{
    const timpani_evt_shm* shm = shm_.load();
    return shm == nullptr ? 0 : shm->hdr.instance_id;
}

timpani_evt_shm* EvtShmOwner::object() const { return shm_.load(); }

EvtShmStatus EvtShmOwner::slot_of_locked(const std::string& task_name,
                                         uint32_t* slot_out) const
{
    const timpani_evt_shm* shm = shm_.load();
    if (shm == nullptr) return EvtShmStatus::UNAVAILABLE;
    if (!valid_task_name(task_name)) return EvtShmStatus::INVALID_ARGUMENT;
    const int idx = timpani_evt_shm_find(shm, task_name.c_str());
    if (idx < 0) return EvtShmStatus::NOT_PINNED;
    *slot_out = static_cast<uint32_t>(idx);
    return EvtShmStatus::OK;
}

EvtShmStatus EvtShmOwner::pin(const std::string& task_name, uint32_t* slot_out)
{
    std::lock_guard<std::mutex> lock(mu_);
    timpani_evt_shm* shm = shm_.load();
    if (shm == nullptr) return EvtShmStatus::UNAVAILABLE;
    if (slot_out == nullptr || !valid_task_name(task_name))
        return EvtShmStatus::INVALID_ARGUMENT;

    const int found = timpani_evt_shm_find(shm, task_name.c_str());
    if (found >= 0) {
        *slot_out = static_cast<uint32_t>(found);
        return EvtShmStatus::OK;
    }
    for (uint32_t i = 0; i < TIMPANI_EVT_SLOTS; ++i) {
        if (__atomic_load_n(&shm->slots[i].name[0], __ATOMIC_SEQ_CST) != '\0')
            continue;
        const int rc = timpani_evt_shm_pin(shm, i, task_name.c_str());
        if (rc != 0) {
            std::cerr << "[EvtShmOwner] pin of " << task_name << " to slot "
                      << i << " refused (" << rc << ")" << std::endl;
            return EvtShmStatus::INVALID_ARGUMENT;
        }
        *slot_out = i;
        return EvtShmStatus::OK;
    }
    std::cerr << "[EvtShmOwner] no free Event slot for " << task_name << " ("
              << TIMPANI_EVT_SLOTS << " pinned)" << std::endl;
    return EvtShmStatus::NO_FREE_SLOT;
}

EvtShmStatus EvtShmOwner::next_bind_gen(const std::string& task_name,
                                        uint32_t* bind_gen_out) const
{
    std::lock_guard<std::mutex> lock(mu_);
    uint32_t idx = 0;
    const EvtShmStatus rc = slot_of_locked(task_name, &idx);
    if (rc != EvtShmStatus::OK) return rc;
    if (bind_gen_out == nullptr) return EvtShmStatus::INVALID_ARGUMENT;

    const uint64_t gen = timpani_evt_ld64(&shm_.load()->slots[idx].gen);
    const uint32_t next = static_cast<uint32_t>(gen & LOW32_MASK) + 1U;
    *bind_gen_out = next == 0 ? 1U : next;  // 0 means "never bound"
    return EvtShmStatus::OK;
}

EvtShmStatus EvtShmOwner::activate(const std::string& task_name,
                                   uint32_t deadline_us, uint32_t mit_us,
                                   uint32_t bind_gen, EvtActivation* out)
{
    std::lock_guard<std::mutex> lock(mu_);
    uint32_t idx = 0;
    const EvtShmStatus found = slot_of_locked(task_name, &idx);
    if (found != EvtShmStatus::OK) return found;
    if (deadline_us == 0 || bind_gen == 0)
        return EvtShmStatus::INVALID_ARGUMENT;
    uint64_t now_ns = 0;
    if (!mono_now_ns(&now_ns)) return EvtShmStatus::OS_ERROR;

    timpani_evt_shm* shm = shm_.load();
    const int rc = timpani_evt_shm_activate(shm, idx, deadline_us, mit_us,
                                            bind_gen, now_ns);
    if (rc != 0) {
        std::cerr << "[EvtShmOwner] activation of " << task_name << " refused ("
                  << rc << ")" << std::endl;
        return EvtShmStatus::INVALID_ARGUMENT;
    }
    timpani_evt_slot* sl = &shm->slots[idx];
    // Baselines before the wake syscall keep the window after publication
    // short (LLD §5.6 protocol 1 step 4 reads them before publication).
    if (out != nullptr) {
        out->slot = idx;
        out->gen = timpani_evt_ld64(&sl->gen);
        out->base_missed = timpani_evt_ld64(&sl->cnt.missed);
        out->base_mit_viol = timpani_evt_ld64(&sl->cnt.mit_viol);
    }
    wake_all(&sl->counter, task_name);
    return EvtShmStatus::OK;
}

EvtShmStatus EvtShmOwner::deactivate(const std::string& task_name,
                                     timpani_evt_close_mode mode)
{
    std::lock_guard<std::mutex> lock(mu_);
    uint32_t idx = 0;
    const EvtShmStatus found = slot_of_locked(task_name, &idx);
    if (found != EvtShmStatus::OK) return found;
    if (mode != TIMPANI_EVT_KEEP_RUNNING && mode != TIMPANI_EVT_ABANDON_RUNNING)
        return EvtShmStatus::INVALID_ARGUMENT;
    uint64_t now_ns = 0;
    if (!mono_now_ns(&now_ns)) return EvtShmStatus::OS_ERROR;

    timpani_evt_shm* shm = shm_.load();
    const int rc = timpani_evt_shm_deactivate(shm, idx, mode, now_ns);
    if (rc != 0) {
        std::cerr << "[EvtShmOwner] deactivation of " << task_name
                  << " refused (" << rc << ")" << std::endl;
        return EvtShmStatus::INVALID_ARGUMENT;
    }
    wake_all(&shm->slots[idx].counter, task_name);
    return EvtShmStatus::OK;
}

}  // namespace node
}  // namespace timpani
