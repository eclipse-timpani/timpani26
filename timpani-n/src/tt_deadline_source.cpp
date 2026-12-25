// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

#include "tt_deadline_source.h"

#include "../../sample-apps/src/timpani_ttjob_shm_proto.h"

// This file is the TT detection path. It must not include a clock, thread or
// stream header: the time is an input (LLD-013 §10).

namespace timpani {
namespace node {

static_assert(TIMPANI_TTJOB_RING_DEPTH >= REL_LOG_DEPTH,
              "a completion record must live at least as long as the log "
              "entry of its release (LLD-013 §4.3)");
static_assert(TIMPANI_TTJOB_SLOTS == TIMPANI_MAX_TASKS,
              "one completion slot per task index");

namespace {

// Every move of the cursor starts the count of "end in progress" again.
void set_cursor(TtScanState& st, uint32_t seq)
{
    st.cursor_seq = seq;
    st.busy_scans = 0;
}

void advance(TtScanState& st) { set_cursor(st, st.cursor_seq + 1u); }

bool has_entry(const TtScanState& st, uint32_t head)
{
    return static_cast<int32_t>(head - st.cursor_seq) >= 0;
}

// Closes every entry up to @head without a verdict, on one counter.
void close_entries(TtScanState& st, uint32_t head, uint32_t& counter)
{
    counter += head + 1u - st.cursor_seq;
    set_cursor(st, head + 1u);
}

// Entries that the ring no longer holds: their verdict is lost, not missed.
void drop_overwritten(TtScanState& st, uint32_t head)
{
    const uint32_t pending = head + 1u - st.cursor_seq;
    if (pending <= REL_LOG_DEPTH) return;
    const uint32_t lost = pending - REL_LOG_DEPTH;
    st.view.counters.unjudged += lost;
    set_cursor(st, st.cursor_seq + lost);
}

// Step 1. The counters start again only with a new owner_epoch; a retire mark
// keeps them, so missed() never goes down under one owner_epoch.
void follow_owner(TtScanState& st, const TtOwnerView& owner, bool retired,
                  uint32_t head)
{
    TtTaskView& view = st.view;
    const bool is_new_owner = owner.owner_epoch != view.owner_epoch;
    if (!is_new_owner && (!retired || view.retired)) return;

    close_entries(st, head, view.counters.closed_by_update);
    st.bound = false;
    view.retired = retired;
    if (!is_new_owner) return;
    view.prev_epoch = view.owner_epoch;
    view.prev = view.counters;
    view.counters = TtCounters{};
    view.owner_epoch = owner.owner_epoch;
}

// Valid when the word was stored in a TT publication generation in which the
// current owner holds the slot (LLD-013 §3.3).
bool bind_valid(uint64_t bind_word, const TtOwnerView& owner,
                uint32_t table_gen)
{
    const uint32_t gen = timpani_ttjob_bind_gen(bind_word);
    return bind_word != 0 && static_cast<int32_t>(gen - owner.since_gen) >= 0 &&
           static_cast<int32_t>(table_gen - gen) >= 0;
}

bool newer_than_bind(const TtReleaseEntry& entry, uint64_t bind_word)
{
    const int32_t gen_diff = static_cast<int32_t>(
        entry.tt_gen - timpani_ttjob_bind_gen(bind_word));
    if (gen_diff != 0) return gen_diff > 0;
    return static_cast<int32_t>(
               entry.counter - timpani_ttjob_bind_counter(bind_word)) > 0;
}

// Step 2. True when the task is bound; its cursor is then behind the bind
// point. An entry that is replaced during the walk is unjudged and does not
// end the walk: the entries after it can still be at or before the bind point,
// and judging those would give false misses.
bool follow_bind(TtScanState& st, const TtScanInputs& in, uint32_t idx,
                 const TtOwnerView& owner, uint32_t head)
{
    if (st.bound) return true;
    const uint64_t bind_word =
        in.jobs == nullptr ? 0
                           : timpani_ttjob_ld64(&in.jobs->slots[idx].bind_word);
    if (!bind_valid(bind_word, owner, in.owners.tt_gen())) {
        close_entries(st, head, st.view.counters.unbound);
        return false;
    }
    st.bound = true;
    drop_overwritten(st, head);
    while (has_entry(st, head)) {
        TtReleaseEntry entry;
        if (!in.log.ring(idx).read(st.cursor_seq, &entry)) {
            ++st.view.counters.unjudged;
        } else if (newer_than_bind(entry, bind_word)) {
            break;
        } else {
            ++st.view.counters.unbound;
        }
        advance(st);
    }
    return true;
}

// The counter that the entry at the cursor goes to, or null while it has no
// verdict in this scan.
uint32_t* judge_entry(TtScanState& st, const TtReleaseEntry& entry,
                      const timpani_ttjob_slot& slot, uint64_t now_tai_ns)
{
    TtCounters& counters = st.view.counters;
    uint64_t t_end_ns = 0;
    switch (timpani_ttjob_shm_read_end(&slot, {entry.tt_gen, entry.counter},
                                       &t_end_ns)) {
        case TIMPANI_TTJOB_VALID:
            return dm_late(t_end_ns, entry.t_dl_ns) ? &counters.late
                                                    : &counters.on_time;
        case TIMPANI_TTJOB_IN_PROGRESS:
            ++st.busy_scans;
            return st.busy_scans < BUSY_SCAN_LIMIT ? nullptr
                                                   : &counters.unjudged;
        case TIMPANI_TTJOB_NO_END:
            return dm_expired(now_tai_ns, entry.t_dl_ns) ? &counters.expired
                                                         : nullptr;
        case TIMPANI_TTJOB_OVERWRITTEN:
            break;
    }
    return &counters.unjudged;
}

// Step 4, in release order. An open Job holds back the later ones: one worker
// ends the Jobs in this order and t_dl does not decrease (LLD-013 §4.3).
void judge_entries(TtScanState& st, const TtReleaseRing& ring,
                   const timpani_ttjob_slot& slot, uint32_t head,
                   uint64_t now_tai_ns)
{
    while (has_entry(st, head)) {
        TtReleaseEntry entry;
        uint32_t* const counter =
            ring.read(st.cursor_seq, &entry)
                ? judge_entry(st, entry, slot, now_tai_ns)
                : &st.view.counters.unjudged;
        if (counter == nullptr) return;
        ++*counter;
        advance(st);
    }
}

}  // namespace

void tt_scan_task(const TtScanInputs& in, uint32_t idx, uint64_t now_tai_ns,
                  TtScanState& st) noexcept
{
    TtOwnerView owner;
    if (!in.owners.read(idx, &owner)) return;  // being written: next scan

    const TtReleaseRing& ring = in.log.ring(idx);
    const uint32_t head = ring.head_seq();
    const bool retired = in.owners.is_retired(idx, owner.owner_epoch);
    st.view.counters.released += head - st.head_seen;
    st.head_seen = head;

    follow_owner(st, owner, retired, head);
    if (owner.state == TtSlotState::FREE || retired) return;
    if (owner.state == TtSlotState::NOT_MONITORABLE) {
        close_entries(st, head, st.view.counters.unjudged);
        return;
    }
    if (!follow_bind(st, in, idx, owner, head)) return;
    drop_overwritten(st, head);  // step 3
    judge_entries(st, ring, in.jobs->slots[idx], head, now_tai_ns);
}

TtDeadlineSource::TtDeadlineSource(const TtReleaseLog& log,
                                   const TtOwnerTable& owners,
                                   const timpani_ttjob_shm* jobs,
                                   TtMonitorStats& stats)
    : in_{log, owners, jobs}, stats_(stats)
{
}

void TtDeadlineSource::scan(const ScanTime& now) noexcept
{
    for (uint32_t idx = 0; idx < TIMPANI_MAX_TASKS; ++idx) {
        TtScanState& st = states_[idx];
        const TtTaskView before = st.view;
        tt_scan_task(in_, idx, now.tai_ns, st);
        if (!(st.view == before)) stats_.task(idx).publish(st.view);
    }
}

}  // namespace node
}  // namespace timpani
