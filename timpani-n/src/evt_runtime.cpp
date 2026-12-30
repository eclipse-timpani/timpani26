// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#include "evt_runtime.h"

#include <iostream>
#include <utility>

namespace timpani {
namespace node {

namespace {

constexpr const char* LOG_PREFIX = "[EvtRuntime] ";

void runtime_log_to_stderr(const std::string& line)
{
    std::cerr << LOG_PREFIX << line << std::endl;
}

// A source keeps its activation when the Event side of its binding is the
// same (LLD §5.6 "Retained binding"); a new worker is a new binding.
bool same_activation(const EvtBinding& a, const EvtBinding& b)
{
    return a.deadline_us == b.deadline_us && a.period_us == b.period_us &&
           a.worker_id == b.worker_id;
}

std::string invalid_reason(const EvtBinding& b)
{
    if (b.task_name.empty()) return "empty task name";
    if (b.deadline_us == 0) return "deadline_us is 0";
    if (b.period_us == 0) return "period_us is 0";
    return "";
}

}  // namespace

EvtRuntime::EvtRuntime(EvtReportCallback on_report, EvtRuntimeConfig config)
    : on_report_(std::move(on_report)),
      config_(std::move(config)),
      owner_(config_.shm_name)
{
}

EvtRuntime::~EvtRuntime() { stop(); }

void EvtRuntime::log(const std::string& line) const
{
    if (config_.log) {
        config_.log(line);
        return;
    }
    runtime_log_to_stderr(line);
}

bool EvtRuntime::create_object()
{
    std::lock_guard<std::mutex> lock(mu_);
    const EvtShmStatus st = owner_.create();
    if (st == EvtShmStatus::OK) return true;
    log("L2 Event object " + config_.shm_name + " not created (" +
        evt_shm_status_text(st) +
        "): TT and CBS run on, every L2 source stays inactive");
    return false;
}

timpani_evt_shm* EvtRuntime::scan_object() const
{
    std::lock_guard<std::mutex> lock(mu_);
    return owner_.object();
}

bool EvtRuntime::start_poller()
{
    std::lock_guard<std::mutex> lock(mu_);
    if (!owner_.available() || poller_ != nullptr) {
        log(std::string("L2 Event poller not started: ") +
            (poller_ != nullptr ? "already running" : "no Event object"));
        return false;
    }
    const EvtLogSink sink = config_.log ? config_.log : evt_log_to_stderr;
    tracker_.reset(new EvtFaultTracker(owner_.object(), sink));
    poller_.reset(new EvtFaultPoller(
        *tracker_, [this](const EvtFaultReport& r) { forward(r); },
        config_.poll_period_ns, sink));
    if (poller_->start()) return true;
    log("L2 Event poller did not start: every L2 source stays inactive");
    poller_.reset();
    tracker_.reset();
    return false;
}

void EvtRuntime::stop_poller()
{
    std::unique_ptr<EvtFaultTracker> tracker;  // outlives the poller
    std::unique_ptr<EvtFaultPoller> poller;
    {
        std::lock_guard<std::mutex> lock(mu_);
        poller = std::move(poller_);
        tracker = std::move(tracker_);
    }
    // Joined unlocked: a report in flight takes mu_ in forward().
    if (poller) poller->stop();
}

void EvtRuntime::remove_object()
{
    std::lock_guard<std::mutex> lock(mu_);
    owner_.destroy();
    for (auto& entry : sources_) entry.second.active = false;
}

bool EvtRuntime::start()
{
    if (!create_object()) return false;
    if (start_poller()) return true;
    remove_object();
    log("L2 Event object " + config_.shm_name + " removed");
    return false;
}

void EvtRuntime::stop()
{
    stop_poller();
    remove_object();
}

bool EvtRuntime::available() const
{
    std::lock_guard<std::mutex> lock(mu_);
    return owner_.available() && tracker_ != nullptr;
}

std::vector<std::string> EvtRuntime::begin_table(
    const std::vector<std::string>& cbs_task_names)
{
    std::vector<std::string> unpinned;
    std::lock_guard<std::mutex> lock(mu_);
    for (auto& entry : sources_) entry.second.bound_in_round = false;
    if (!owner_.available() || tracker_ == nullptr) return unpinned;
    for (const std::string& name : cbs_task_names) {
        uint32_t slot = 0;
        const EvtShmStatus st = owner_.pin(name, &slot);
        if (st == EvtShmStatus::OK) continue;
        log("pin failed for L2 source " + name + " (" +
            evt_shm_status_text(st) + "): it stays inactive");
        unpinned.push_back(name);
    }
    return unpinned;
}

bool EvtRuntime::bind_source(const EvtBinding& binding)
{
    const std::string reason = invalid_reason(binding);
    if (!reason.empty()) {
        log("L2 source " + binding.task_name + " not activated: " + reason);
        return false;
    }
    std::lock_guard<std::mutex> lock(mu_);
    if (!owner_.available() || tracker_ == nullptr) {
        log("L2 source " + binding.task_name +
            " stays inactive: no Event object");
        return false;
    }
    Source& src = sources_[binding.task_name];
    if (src.active && same_activation(src.binding, binding)) {
        // Retained: only the identity and the DMISS limit may change.
        src.binding = binding;
        src.bound_in_round = true;
        tracker_->set_task_params(binding.task_name, binding.period_us,
                                  binding.current_limit);
        return true;
    }
    if (!activate_locked(binding, src)) return false;
    src.bound_in_round = true;
    return true;
}

bool EvtRuntime::activate_locked(const EvtBinding& binding, Source& src)
{
    const std::string& name = binding.task_name;
    uint32_t slot = 0;
    uint32_t bind_gen = 0;
    EvtActivation act{};
    EvtShmStatus st = owner_.pin(name, &slot);
    if (st == EvtShmStatus::OK) st = owner_.next_bind_gen(name, &bind_gen);
    if (st == EvtShmStatus::OK)
        st = owner_.activate(name, binding.deadline_us, binding.period_us,
                             bind_gen, &act);
    if (st != EvtShmStatus::OK) {
        log("L2 source " + name + " not activated (" + evt_shm_status_text(st) +
            ")");
        if (src.active) deactivate_locked(name, src);
        return false;
    }
    src.binding = binding;
    src.active = true;
    const EvtSourceParams params{name,
                                 act.slot,
                                 binding.period_us,
                                 binding.current_limit,
                                 act.base_missed,
                                 act.base_mit_viol};
    if (!tracker_->on_activated(params))
        log("L2 source " + name + " active but not tracked for reports");
    return true;
}

void EvtRuntime::deactivate_locked(const std::string& name, Source& src)
{
    src.active = false;
    if (tracker_ != nullptr) tracker_->clear_task(name);
    // Worker alive: its running Job may still finish (LLD §5.6 protocol 5).
    const EvtShmStatus st = owner_.deactivate(name, TIMPANI_EVT_KEEP_RUNNING);
    if (st != EvtShmStatus::OK)
        log("deactivation of L2 source " + name + " failed (" +
            evt_shm_status_text(st) + ")");
}

std::vector<std::string> EvtRuntime::finish_table()
{
    std::lock_guard<std::mutex> lock(mu_);
    std::vector<std::string> removed;
    for (auto& entry : sources_) {
        Source& src = entry.second;
        if (!src.active || src.bound_in_round) continue;
        deactivate_locked(entry.first, src);
        removed.push_back(entry.first);
    }
    return removed;
}

std::vector<std::string> EvtRuntime::remove_workload(
    const std::string& workload_id)
{
    std::lock_guard<std::mutex> lock(mu_);
    std::vector<std::string> removed;
    for (auto& entry : sources_) {
        Source& src = entry.second;
        if (!src.active || src.binding.workload_id != workload_id) continue;
        deactivate_locked(entry.first, src);
        removed.push_back(entry.first);
    }
    return removed;
}

bool EvtRuntime::is_active(const std::string& task_name) const
{
    std::lock_guard<std::mutex> lock(mu_);
    const auto it = sources_.find(task_name);
    return it != sources_.end() && it->second.active;
}

const timpani_evt_shm* EvtRuntime::object() const
{
    std::lock_guard<std::mutex> lock(mu_);
    return owner_.object();
}

// One DMISS report per workload (DmissReportGate): only a DMISS report of
// a runtime with a gate asks it.
bool EvtRuntime::is_gated(const EvtRuntimeReport& report) const
{
    return report.kind == EvtFaultKind::DMISS && config_.dmiss_gate != nullptr;
}

// A miss of a workload that a TT slot or another L2 source already
// reported is logged only.
void EvtRuntime::log_dmiss_held_back(const EvtRuntimeReport& report) const
{
    log("L2 DMISS not reported: task=" + report.task_name +
        " count=" + std::to_string(report.count) + ": workload " +
        report.workload_id + " already reported a deadline miss");
}

// Hands the report to the receiver. False: it was not sent; the receiver
// (or the line below) has written that to the node log.
bool EvtRuntime::deliver(const EvtRuntimeReport& report) const
{
    if (on_report_) return on_report_(report);
    log(std::string("L2 fault without a receiver: ") +
        evt_fault_kind_text(report.kind) + " task=" + report.task_name +
        " count=" + std::to_string(report.count));
    return false;
}

// A DMISS report that was not sent must not use up the one report of its
// workload: the source reports again at its next miss and the claim goes
// back to the gate. @ticket is NO_TICKET when the gate was not asked;
// release() then changes nothing, like for a claim from before a reset.
void EvtRuntime::give_back_dmiss(const EvtRuntimeReport& report,
                                 uint64_t ticket) const
{
    {
        std::lock_guard<std::mutex> lock(mu_);
        if (tracker_ != nullptr) tracker_->rearm_dmiss(report.task_name);
    }
    if (config_.dmiss_gate != nullptr)
        config_.dmiss_gate->release(report.workload_id_hash, ticket);
}

void EvtRuntime::forward(const EvtFaultReport& report) const
{
    EvtRuntimeReport out;
    out.kind = report.kind;
    out.count = report.count;
    out.task_name = report.task_name;
    bool known = false;
    {
        // The identity stays known after removal, for a report in flight.
        std::lock_guard<std::mutex> lock(mu_);
        const auto it = sources_.find(report.task_name);
        if (it != sources_.end()) {
            const EvtBinding& b = it->second.binding;
            out.workload_id = b.workload_id;
            out.workload_id_hash = b.workload_id_hash;
            out.task_id_hash = b.task_id_hash;
            out.current_limit = b.current_limit;
            known = true;
        }
    }
    uint64_t ticket = DmissReportGate::NO_TICKET;
    if (known && is_gated(out)) {
        ticket = config_.dmiss_gate->claim_ticket(out.workload_id_hash);
        if (ticket == DmissReportGate::NO_TICKET) {
            log_dmiss_held_back(out);
            return;
        }
    }
    // Outside mu_: the receiver may block in the send.
    if (deliver(out) || out.kind != EvtFaultKind::DMISS) return;
    give_back_dmiss(out, ticket);
}

}  // namespace node
}  // namespace timpani
