// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

// DDR-009 Phase 0 host end-to-end test: the Phase 0 table pre-check, the 011
// image, the /timpani_data owner, the Timer Master L1 gate and the client
// library (libttsched, built here with test object names), with one thread
// per task named like it. The DAG covers TT->TT, TT->CBS, CBS->CBS and
// CBS->TT:
//
//   camera (TT source) -> detect (TT) --+
//          |                            +-> fusion (CBS) -> brake (TT sink)
//          +-----------> depth (CBS) ---+
//
// Not covered: sched_ext, BPF slot enforcement and CBS budgets (target only).

#include <fcntl.h>
#include <gtest/gtest.h>
#include <linux/futex.h>
#include <sys/mman.h>
#include <sys/prctl.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

#include <atomic>
#include <cerrno>
#include <chrono>
#include <climits>
#include <cstdint>
#include <functional>
#include <map>
#include <memory>
#include <set>
#include <string>
#include <thread>
#include <vector>

#include "data_shm_owner.h"
#include "phase0_handover.h"
#include "phase0_prepare.h"
#include "tt_release_publish.h"

extern "C" {
#include "../../sample-apps/src/libttsched.h"
}

namespace p0 = timpani::node::phase0;
using timpani::node::DataShmOwner;

namespace {

constexpr uint32_t kCpu = 2;
constexpr uint32_t kHyperperiodUs = 100000;
constexpr uint64_t kClientTimeoutNs = 200000000ULL;

uint64_t fnv1a(const std::string& text)
{
    uint64_t hash = 1469598103934665603ULL;
    for (unsigned char ch : text) {
        hash ^= ch;
        hash *= 1099511628211ULL;
    }
    return hash;
}

uint64_t monotonic_ns()
{
    struct timespec now = {};
    clock_gettime(CLOCK_MONOTONIC, &now);
    return static_cast<uint64_t>(now.tv_sec) * 1000000000ULL +
           static_cast<uint64_t>(now.tv_nsec);
}

bool wait_until(const std::function<bool()>& done)
{
    for (int i = 0; i < 5000; ++i) {
        if (done()) return true;
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
    return done();
}

void set_key(timpani::node::v1::PipelineTaskKey* key, const std::string& task)
{
    key->set_workload_id_hash(fnv1a("wl"));
    key->set_task_id_hash(fnv1a(task));
}

// The O layout: one TT layer per isolated CPU with the TT slots and the CBS
// entries of the L2 tasks, and one Pipeline config per member.
p0::Table make_pipeline_table()
{
    p0::Table table;
    table.set_table_id("e2e");
    table.set_node_id("node1");
    table.set_hyperperiod_us(kHyperperiodUs);
    table.set_epoch_ns(1000000000ULL);
    auto* partition = table.add_partitions();
    partition->set_partition_id("p0");
    partition->mutable_cpuset()->add_cpus(kCpu);
    partition->mutable_cpuset()->set_isolated(true);
    auto* layer = partition->add_layers();
    layer->set_layer_index(1);
    layer->set_model(timpani::node::v1::TIME_TRIGGERED);

    const std::vector<std::pair<std::string, uint32_t>> tt = {
        {"camera", 0}, {"detect", 10000}, {"brake", 80000}};
    for (const auto& [task, offset_us] : tt) {
        auto* slot = layer->add_tt_slots();
        slot->set_workload_id("wl");
        slot->set_task_id(task);
        slot->set_offset_us(offset_us);
        slot->set_duration_us(5000);
        slot->set_deadline_us(20000);
        slot->set_cpu(kCpu);
        slot->set_workload_id_hash(fnv1a("wl"));
        slot->set_task_id_hash(fnv1a(task));
    }
    for (const std::string task : {"depth", "fusion"}) {
        auto* entry = layer->add_cbs_entries();
        entry->set_workload_id("wl");
        entry->set_task_id(task);
        entry->set_budget_us(5000);
        entry->set_period_us(kHyperperiodUs);
        entry->set_deadline_us(kHyperperiodUs);
        entry->set_workload_id_hash(fnv1a("wl"));
        entry->set_task_id_hash(fnv1a(task));
    }

    const std::map<std::string, std::vector<std::string>> predecessors = {
        {"camera", {}},
        {"detect", {"camera"}},
        {"depth", {"camera"}},
        {"fusion", {"detect", "depth"}},
        {"brake", {"fusion"}}};
    for (const auto& [task, preds] : predecessors) {
        auto* config = table.add_pipeline_tasks();
        set_key(config->mutable_task_key(), task);
        for (const auto& pred : preds) {
            set_key(config->add_predecessor_keys(), pred);
        }
    }
    return table;
}

// One task thread. It waits for its input, then publishes its token. A
// Source claims the token the Timer Master released.
struct Task {
    std::string name;
    std::atomic<int> attached{-1};
    std::atomic<uint32_t> jobs{0};
    std::atomic<uint32_t> last_token{UINT32_MAX};
    std::atomic<int> error{0};
    std::atomic<bool> hold{false};
    std::atomic<bool> held{false};
    uint16_t model = 0;
    std::thread thread;
};

void run_task(Task& task, bool source, std::atomic<bool>& stop)
{
    prctl(PR_SET_NAME, task.name.c_str(), 0, 0, 0);
    ttsched_init();
    uint64_t deadline = 0;
    task.attached =
        ttsched_data_metadata(&task.model, &deadline) == 0 ? 0 : errno;
    while (!stop) {
        uint32_t token = 0;
        const uint64_t until = monotonic_ns() + kClientTimeoutNs;
        const int waited = source ? ttsched_wait_next_period_until(until)
                                  : ttsched_wait_data_until(&token, until);
        if (waited != 0) {
            if (errno == EAGAIN) continue;
            task.error = errno;
            return;
        }
        if (task.hold) {
            task.held = true;
            while (task.hold && !stop) {
                std::this_thread::sleep_for(std::chrono::milliseconds(1));
            }
        }
        if (source && ttsched_current_job_token(&token) != 0) {
            task.error = errno;
            return;
        }
        if (ttsched_signal_ready(token) != 0) {
            task.error = errno;
            return;
        }
        task.last_token = token;
        ++task.jobs;
    }
}

class PipelineEndToEnd : public ::testing::Test
{
  protected:
    virtual p0::Table table() const { return make_pipeline_table(); }

    void SetUp() override
    {
        shm_unlink(TIMPANI_TTSCHED_SHM_NAME);
        const int fd =
            shm_open(TIMPANI_TTSCHED_SHM_NAME, O_CREAT | O_RDWR, 0600);
        ASSERT_GE(fd, 0);
        ASSERT_EQ(ftruncate(fd, sizeof(timpani_ttsched_shm)), 0);
        void* address = mmap(nullptr, sizeof(timpani_ttsched_shm),
                             PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
        close(fd);
        ASSERT_NE(address, MAP_FAILED);
        shm_ = static_cast<volatile timpani_ttsched_shm*>(address);

        p0::NodeEnvironment env;
        env.node_id = "node1";
        env.isolated_cpu_mask = 1ULL << kCpu;
        env.now_ns = 2000000000ULL;
        env.shm_generation = ttsched_shm_reset(shm_);
        env.resolve_pids = [](const std::set<std::string>& names) {
            std::map<std::string, std::vector<int32_t>> found;
            int32_t pid = 1000;
            for (const auto& name : names) found[name] = {++pid};
            return found;
        };
        env.allowed_cpus = [](int32_t) { return std::set<uint32_t>{kCpu}; };
        std::string error;
        ASSERT_TRUE(p0::prepare_table(table(), {}, env, prepared_, error))
            << error;

        // Stale counters and release records of an earlier table that had
        // the same tasks: a member restarts at release counter 0.
        for (uint32_t i = 0; i < TIMPANI_MAX_TASKS; ++i) {
            ttsched_shm_store_counter(shm_, i, 56);
            ttsched_shm_publish_release(shm_, i, 1);
        }

        // As in an attempt: hidden 009 candidate, 011 switch, then marker.
        int error_number = 0;
        owner_ = std::make_unique<DataShmOwner>(TIMPANI_DATA_NAME, "");
        ASSERT_TRUE(owner_->create(
            prepared_.pipeline, prepared_.shm.next_generation,
            prepared_.epoch_ns, prepared_.hyperperiod_us, error, error_number))
            << error;
        prepared_.pipeline_runtime = owner_->runtime();
        ASSERT_TRUE(p0::build_context(prepared_, 1, context_, error)) << error;
        const uint32_t publishing = ttsched_shm_begin_publish(shm_);
        p0::write_shm_image(shm_, prepared_.shm,
                            p0::owners_from(prepared_.shm));
        ASSERT_EQ(ttsched_shm_end_publish(shm_, publishing),
                  prepared_.shm.next_generation);
        owner_->publish();
    }

    void TearDown() override
    {
        stop_ = true;
        for (auto& [name, task] : tasks_) {
            (void)name;
            task.hold = false;
            if (task.thread.joinable()) task.thread.join();
        }
        owner_.reset();
        if (shm_) {
            munmap(const_cast<timpani_ttsched_shm*>(shm_),
                   sizeof(timpani_ttsched_shm));
        }
        shm_unlink(TIMPANI_TTSCHED_SHM_NAME);
    }

    void start_tasks()
    {
        for (const std::string name :
             {"camera", "detect", "depth", "fusion", "brake"}) {
            Task& task = tasks_[name];
            task.name = name;
            task.thread = std::thread(run_task, std::ref(task),
                                      name == "camera", std::ref(stop_));
        }
        for (auto& [name, task] : tasks_) {
            ASSERT_TRUE(wait_until([&] { return task.attached >= 0; }));
            ASSERT_EQ(task.attached, 0) << name;
        }
    }

    const p0::RtSlot& slot(const std::string& name) const
    {
        for (const auto& slot : context_.slots) {
            if (slot.task_id_hash == fnv1a(name)) return slot;
        }
        ADD_FAILURE() << "no TT slot: " << name;
        return context_.slots.front();
    }

    // What Phase0RtPort::fire() does for a Pipeline TT slot.
    void fire(const std::string& name)
    {
        const p0::RtSlot& rt = slot(name);
        ASSERT_NE(rt.role, p0::PipelineRole::kNone);
        p0::pipeline_fire(*rt.pipeline, shm_, rt.role, rt.shm_idx, [&] {
            timpani::node::tt_publish_release(shm_, nullptr, rt.shm_idx,
                                              rt.deadline_ns);
            if (rt.role == p0::PipelineRole::kSource) {
                syscall(SYS_futex, &shm_->tasks[rt.shm_idx].counter, FUTEX_WAKE,
                        1, nullptr, nullptr, 0);
            }
        });
    }

    uint32_t releases(const std::string& name) const
    {
        return __atomic_load_n(&shm_->tasks[slot(name).shm_idx].counter,
                               __ATOMIC_ACQUIRE);
    }

    bool done(const std::string& name, uint32_t jobs)
    {
        Task& task = tasks_.at(name);
        return wait_until(
                   [&] { return task.jobs >= jobs || task.error != 0; }) &&
               task.jobs == jobs && task.error == 0;
    }

    std::string errors() const
    {
        std::string text;
        for (const auto& [name, task] : tasks_) {
            text += name + "=" + std::to_string(task.error.load()) + " ";
        }
        return text;
    }

    volatile timpani_ttsched_shm* shm_ = nullptr;
    p0::NPrepared prepared_;
    p0::Context context_;
    std::unique_ptr<DataShmOwner> owner_;
    std::map<std::string, Task> tasks_;
    std::atomic<bool> stop_{false};
};

TEST_F(PipelineEndToEnd, FourEdgeKindsAllTriggerAndJobTokens)
{
    ASSERT_NO_FATAL_FAILURE(start_tasks());
    EXPECT_EQ(tasks_.at("camera").model, TIMPANI_DATA_EXEC_TT);
    EXPECT_EQ(tasks_.at("depth").model, TIMPANI_DATA_EXEC_CBS);
    EXPECT_EQ(slot("camera").role, p0::PipelineRole::kSource);
    EXPECT_EQ(slot("brake").role, p0::PipelineRole::kSuccessor);

    for (uint32_t k = 0; k < 4; ++k) {
        SCOPED_TRACE("job " + std::to_string(k));
        // A Successor slot without complete input releases nothing.
        fire("detect");
        fire("brake");
        EXPECT_EQ(releases("detect"), k);
        EXPECT_EQ(releases("brake"), k);

        fire("camera");
        ASSERT_TRUE(done("camera", k + 1)) << errors();
        ASSERT_TRUE(done("depth", k + 1)) << errors();  // TT -> CBS
        // ALL: fusion also needs detect, which waits for its TT slot.
        EXPECT_EQ(tasks_.at("detect").jobs, k);
        EXPECT_EQ(tasks_.at("fusion").jobs, k);

        fire("detect");  // TT -> TT, then TT -> CBS
        ASSERT_TRUE(done("detect", k + 1)) << errors();
        ASSERT_TRUE(done("fusion", k + 1)) << errors();  // CBS -> CBS
        EXPECT_EQ(tasks_.at("brake").jobs, k);

        fire("brake");  // CBS -> TT
        ASSERT_TRUE(done("brake", k + 1)) << errors();
        for (const auto& [name, task] : tasks_) {
            EXPECT_EQ(task.last_token, k) << name;
        }
        EXPECT_EQ(releases("camera"), k + 1);
        EXPECT_EQ(releases("detect"), k + 1);
        EXPECT_EQ(releases("brake"), k + 1);
    }
    EXPECT_EQ(owner_->runtime()->source_overruns.load(), 0u);
}

TEST_F(PipelineEndToEnd, BusySourceSkipsItsReleaseAndRetireEndsWaits)
{
    ASSERT_NO_FATAL_FAILURE(start_tasks());
    Task& camera = tasks_.at("camera");
    camera.hold = true;
    fire("camera");
    ASSERT_TRUE(wait_until([&] { return camera.held.load(); }));
    fire("camera");  // job 0 is still open
    EXPECT_EQ(owner_->runtime()->source_overruns.load(), 1u);
    EXPECT_EQ(releases("camera"), 1u);
    camera.hold = false;
    ASSERT_TRUE(done("camera", 1)) << errors();
    ASSERT_TRUE(done("depth", 1)) << errors();
    fire("detect");
    ASSERT_TRUE(done("fusion", 1)) << errors();
    fire("brake");
    ASSERT_TRUE(done("brake", 1)) << errors();
    fire("camera");
    ASSERT_TRUE(done("camera", 2)) << errors();
    EXPECT_EQ(camera.last_token, 1u);

    // Retirement ends every wait with ESTALE and stops the gate.
    owner_->retire();
    for (auto& [name, task] : tasks_) {
        EXPECT_TRUE(wait_until([&] { return task.error != 0; })) << name;
        EXPECT_EQ(task.error, ESTALE) << name;
    }
    fire("camera");
    EXPECT_EQ(releases("camera"), 2u);
}

// LLD-009: a TT Successor that has not run job k makes the Predecessor's
// signal for job k+1 fail with EOVERFLOW and change nothing; the same token
// succeeds once the Successor consumed job k.
TEST_F(PipelineEndToEnd, UnconsumedTtSuccessorRejectsTheNextSignal)
{
    std::thread([this] {  // its own thread: libttsched state is per thread
        prctl(PR_SET_NAME, "camera", 0, 0, 0);
        ttsched_init();
        uint16_t model = 0;
        ASSERT_EQ(ttsched_data_metadata(&model, nullptr), 0);

        uint32_t token = 0;
        fire("camera");
        ASSERT_EQ(ttsched_current_job_token(&token), 0);
        ASSERT_EQ(ttsched_signal_ready(token), 0);
        fire("camera");
        ASSERT_EQ(ttsched_current_job_token(&token), 0);
        ASSERT_EQ(token, 1u);
        errno = 0;
        ASSERT_EQ(ttsched_signal_ready(token), -1);
        EXPECT_EQ(errno, EOVERFLOW);

        fire("detect");  // releases job 0 of detect
        EXPECT_EQ(releases("detect"), 1u);
        EXPECT_EQ(ttsched_signal_ready(token), 0);
    })
        .join();
}

// A Pipeline of only L2 tasks: no TT slot, the hyperperiod is the LCM of the
// CBS periods, and an external adapter releases the Source.
class CbsOnlyPipelineEndToEnd : public PipelineEndToEnd
{
  protected:
    p0::Table table() const override
    {
        p0::Table table = make_pipeline_table();
        auto* layer = table.mutable_partitions(0)->mutable_layers(0);
        layer->clear_tt_slots();
        layer->clear_cbs_entries();
        table.clear_pipeline_tasks();
        for (const std::string task : {"radar", "track"}) {
            auto* entry = layer->add_cbs_entries();
            entry->set_workload_id("wl");
            entry->set_task_id(task);
            entry->set_budget_us(5000);
            entry->set_period_us(kHyperperiodUs);
            entry->set_deadline_us(kHyperperiodUs);
            entry->set_workload_id_hash(fnv1a("wl"));
            entry->set_task_id_hash(fnv1a(task));
            set_key(table.add_pipeline_tasks()->mutable_task_key(), task);
        }
        set_key(table.mutable_pipeline_tasks(1)->add_predecessor_keys(),
                "radar");
        return table;
    }
};

TEST_F(CbsOnlyPipelineEndToEnd, ExternalReleasesDriveTheL2Chain)
{
    EXPECT_TRUE(context_.slots.empty());
    EXPECT_EQ(context_.cpus, std::set<uint32_t>{kCpu});

    Task& track = tasks_["track"];
    track.name = "track";
    track.thread =
        std::thread(run_task, std::ref(track), false, std::ref(stop_));
    ASSERT_TRUE(wait_until([&] { return track.attached >= 0; }));
    ASSERT_EQ(track.attached, 0);

    std::thread([this] {
        prctl(PR_SET_NAME, "radar", 0, 0, 0);
        ttsched_init();
        uint16_t model = 0;
        ASSERT_EQ(ttsched_data_metadata(&model, nullptr), 0);
        EXPECT_EQ(model, TIMPANI_DATA_EXEC_CBS);
        for (uint32_t k = 0; k < 3; ++k) {
            uint32_t token = UINT32_MAX;
            ASSERT_EQ(ttsched_release_source("radar", k), 0) << errno;
            ASSERT_EQ(ttsched_current_job_token(&token), 0);
            ASSERT_EQ(token, k);
            ASSERT_EQ(ttsched_signal_ready(token), 0);
            ASSERT_TRUE(done("track", k + 1)) << errors();
            EXPECT_EQ(tasks_.at("track").last_token, k);
        }
    }).join();
}

}  // namespace
