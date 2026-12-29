<!--
* SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
* SPDX-License-Identifier: MIT
-->

# Explain mode: CBS budget rules, TT tasks and Jobs, step by step

> **MODEL, NOT A MEASUREMENT.** Everything this tool prints is computed on
> the host from a hand-written scenario. No scheduler ran, no clock was
> read, no target was involved. A picture made from it explains the rules
> in `src/bpf/job_fsm.h`, the TT conditions of `src/bpf/timpani.bpf.c` it
> restates and the Event/Job layer of `libtimpani_evt` and TIMPANI-N it
> restates; it is never evidence of how a target behaves.

## Where this fits

This page answers one question: what happens step by step in the model.
The other questions have their own documents:

- How to run the event-driven samples, what you see and how to diagnose
  a fault on a device: the
  [run guide](../../../doc/docs/run-guide-008-event-driven.md), chapter
  "Diagnosis".
- What is built and what has been shown on a target:
  [STATUS-008](../../../doc/design/STATUS-008-event-driven-workload-support.md).
- How to write an application on the Event API:
  [GUIDE-008](../../../doc/design/GUIDE-008-event-driven-app-developer-guide.md).

Where a scenario matches a common case of the run guide, the scenario
table below names its case ID (for example `EVT-OVERRUN`). The model
shows the rules of that case, not what a device does.

## Purpose

`explain_runner` reads a scenario file (`.scn`): one CBS server contract,
optionally one time-triggered (TT) task on the same CPU, and a list of
timed inputs. Inputs of the scheduler layer are applied to a
`TaskMeta` and a `CbsState` by calling the functions of `src/bpf/job_fsm.h`,
the header that is also compiled into the BPF scheduler
(`src/bpf/timpani.bpf.c`). Inputs of the Event/Job layer (an Event arrival,
a Job completion) are applied to a small Job table kept by the tool and
call nothing in `job_fsm.h`. Inputs of the TT layer (a release by the
Timer Master, a TT run, the TT task's return to its wait call) are applied
to a small TT state kept by the tool; they call nothing in `job_fsm.h` and
change no `TaskMeta` or `CbsState` field. After each input the runner
prints one line that says which rule decided the outcome and what the
state is afterwards. The runner also inserts one generated line per Job
that is not done at its deadline.

TT timing is scenario input, like the promote time: the model cannot say
when a TT task is released or how long it runs, only what follows from it.

`scripts/target-verify/explain_view.py` adds a `header` line (src `MODEL`,
clock `MODEL_US`) to the runner output and draws the steps in one
self-contained HTML file.

## Terms

| Term | Meaning here |
|---|---|
| execution interval | kernel activation of the sleeping worker -> first run -> voluntary sleep (`job_fsm.h` header comment, DDR-008 D-02). The header calls it a "job" in identifiers (`job_state`, `job_flags`, `JOB_ACTIVE`); the meaning is an execution interval. **An execution interval is not a Job.** |
| window | `[t, replenish_at_ns)`: the server may consume at most `budget_us` of CPU time inside it (`job_fsm.h` rules 1 to 4) |
| Event | one accepted arrival, created by `post` (REQ-008 §2.3) |
| Job | the processing of one Event (one Event = one Job, DDR-008 D-18). It starts when the worker picks the Event up in its wait call and ends when the worker reports completion (`done`) |
| activation | `activate`: the kernel wakes the sleeping worker (`runnable`), the only place where an execution interval starts |
| TT task | an L1 task with `scheduling_type` `SCHED_TYPE_TT`, released by the Timer Master of timpani-n from the table timpani-o builds (DDR-007 §3.4, §4.3). Not a CBS server: it has no `CbsState` and no `job_fsm.h` state |
| release | the Timer Master's wake-up of the TT task at its slot start: it publishes the TT deadline and wakes the task (`src/timer_master.cpp`, release loop and `wake_task`). The Korean documents have no dedicated word; the catalogue uses "TT 활성화" or "슬롯 시작", never "릴리스" |
| slot | `[release, release + wcet_us)`: the reserved time of one release in the table (`duration_us = wcet_us`, timpani-o `place_tt_slots`). The scheduler does not read or enforce it |
| TT active | `tt_active_on_cpu` of `timpani.bpf.c`: a TT task of the CPU is runnable. From the TT enqueue (release) until the TT task stops while not runnable: in the model only in its wait call, in the code at any blocking (see Model limits). Runnable state, not the slot interval (DDR-008 D-07 says the same) |

One execution interval can serve several Jobs (consecutive Jobs without
sleep, DDR-008 D-02, LLD-008 §4.5 "Limitation of the execution interval"),
and one Job can span several runs. The budget belongs to the window, not to
the Job (DDR-008 D-04).

## Scope: executed, restated, not built

Every output belongs to one of three classes:

1. **Executed**: a rule of `src/bpf/job_fsm.h`, called directly. The
   same header is compiled into the BPF scheduler.
2. **Built, restated**: behaviour that is built in the code (the BPF
   scheduler, TIMPANI-N, `libtimpani_evt`) and that the tool restates.
   The model does not run that code.
3. **P2, not built**: a design decision of phase P2 (DDR-008 D-26) that
   has no code. The tool computes it to show where it would apply.

| Output | Source | Class |
|---|---|---|
| `rule` names `R1_*`, `R2_*`, `R3_*`, `first_run`, `resume_run`, `interval_end`; `interval_state`, `throttled`, `remaining_us`, `window_end_us`, `interval_seq`, `charged_us`, `late_us`; flags `THROTTLED`, `CARRYOVER` | functions and state of `src/bpf/job_fsm.h` | 1, executed |
| flags `bpf_budget_exceed`, `bpf_needs_enq_last` | `src/bpf/timpani.bpf.c` (`enqueue`, the `TIMPANI_SCX_ENQ_LAST` note); not in `job_fsm.h`, so the tool restates the condition | 2, built, restated |
| rule names `kick`, `no_kick` (`replenish_check`) | `cbs_replenish_kick(c, now, tt_active, &out)` of `job_fsm.h`, called with the restated `tt_active` | 1, executed |
| field `tt_active`; field `slice_us`; rule names `TT_release`, `TT_run`, `TT_sleep`; fields `tt_abs_deadline_us`, `tt_late_us`; flags `bpf_tt_preempt`, `bpf_tt_holds_dispatch`, `bpf_tt_dmiss` | `src/bpf/timpani.bpf.c` (`tt_active_on_cpu`, `mark_tt_runnable`, `mark_tt_not_runnable`, `enqueue` TT branch, `dispatch`, `running` slice cap with `us_until_next_tt`, `tt_job_complete`) and `src/timer_master.cpp` (release target, published deadline, `next_tt_start_map`); no TT logic is in `job_fsm.h`, so the tool restates the conditions | 2, built, restated |
| field `tt_dmiss_count`; flags `node_kick_held_back`, `node_tt_dmiss_reported` | timpani-n user space: `src/replenisher.cpp` (`replenish_kick_held_back`), `src/fault_monitor.cpp` (`ring_buf_callback`, with the `DmissReportGate` of `src/dmiss_report_gate.h`) | 2, built, restated |
| rule names `E_*`; fields `job`, `queued`, `step_job`, `abs_deadline_us`, `job_late_us`; flags `derived_mit_violation`, `derived_deadline_miss`, `derived_done_late`; the generated `deadline` step | the Event/Job layer: `libtimpani_evt` (`sample-apps/src/timpani_evt.h`, `timpani_evt_shm.h`, `timpani_evt_shm_proto.h`: post with the MIT count, wait, done) and the DeadlineMonitor of TIMPANI-N (`src/deadline_monitor.cpp`); design: REQ-008 §2.3 to §2.6, DDR-008 D-05, D-18, D-20, GUIDE-008 worker loop | 2, built, restated; the BPF scheduler has none of it |
| flags `derived_miss_throttled`, `derived_miss_not_started` | the report flags `THROTTLED` and `NOT_STARTED` of DDR-008 D-10 | 3, P2, not built (D-26): a DMISS report carries no flags |
| flag `derived_tt_slot_overrun`; contract field `derived_tt_blocking_us` | DDR-007 §4.3.1 (TT slot end); DDR-008 D-09 (3) (`B_tt`) | 3, P2, not built: no code compares the slot end with a running TT task, and timpani-o has no `B_tt` term |

Rule of the flag names: upper-case flags are `job_flags` bits of
`job_fsm.h` (scheduler state). Lower-case flags are computed by this tool
and are not scheduler state: `bpf_*` restates a condition of
`timpani.bpf.c`, `node_*` restates a condition of timpani-n user space (the
file is named in the flag table), `derived_*` marks the Event/Job layer and
P2 design. The prefix `derived_` is an older name kept as an interface: it
does not say whether code exists. The table above and the flag table give
the class of each flag. `derived_tt_blocking_us` is a P2 design value.

**Independence.** No decision of a `job_fsm.h` function depends on the
Event/Job layer, the MIT, the Job deadline or anything `derived_*`. `post`,
`done` and the generated `deadline` step call no `job_fsm.h` function and
change no `TaskMeta` or `CbsState` field; nor do `tt_release`,
`tt_run_start` and `tt_sleep`. The only value from outside `job_fsm.h` that
reaches a `job_fsm.h` function is `tt_active`, passed to
`cbs_replenish_kick` by `replenish_check` exactly as
`timpani_replenish_kick` passes `tt_active_on_cpu(cpu, now)`; `tt_active`
is a restated BPF condition computed only from the order of the
`tt_release` and `tt_sleep` inputs (see TT layer). TT inputs otherwise only
gate preconditions, which decide nothing. A test pins this in two ways
for every shipped scenario, and in a third way with a scenario of its own:

- It takes only the scheduler inputs of the scenario (`activate`,
  `enqueue`, `run_start`, `run_end`, `promote`, `sleep`,
  `replenish_check`), in file order and at their times, and applies them
  straight to a fresh `TaskMeta` and `CbsState` through the `job_fsm.h`
  calls of the rules table below; for `replenish_check` it passes the
  `tt_active` value of the step before it in the full run. It
  does not go through the runner, because the runner's Job preconditions
  would reject the stripped input list (an `activate` needs a queued Job).
  It also computes `tt_active` from the `tt_release` and `tt_sleep`
  inputs alone (1 after a `tt_release`, 0 after a `tt_sleep`, 0 before the
  first `tt_release`, in file order, ignoring every other input) and finds
  that value on every step of the full run, generated deadline steps
  included; so the `tt_active` passed to `cbs_replenish_kick` does not
  depend on the Event/Job layer or on the scheduler state.
  The `rule`, `interval_state`, `throttled`, `remaining_us`,
  `window_end_us`, `interval_seq`, `charged_us`, `late_us` and upper-case
  flags of each call equal those of the same input's step in the full run.
  Because the TT inputs are left out, this also shows that they change no
  scheduler state.
- It runs the scenario again with other valid `deadline_us` and `mit_us`
  values of the CBS contract (the pairs (`budget_us`, `period_us`),
  (4294967295, 4294967295) and (`period_us`, `period_us` + margin)) and,
  when the scenario has a TT task, with two other TT lines that keep
  `task` and `period_us` (`period_us` fixes the release times):
  (`wcet_us` 1, `deadline_us` = `period_us`, `max_dmiss` + 1, or 0 when
  `max_dmiss` is 4294967295) and (`wcet_us` unchanged, `deadline_us` =
  `wcet_us`, `max_dmiss` 0). It finds the same values of those fields, of
  `tt_active` and of `slice_us` on every step with `origin` `"scenario"`
  whose input is a scheduler input. A further test shows that a TT
  variant really changes the TT layer: `tt_alone` with `deadline_us` =
  `period_us` has no `bpf_tt_dmiss` step, against three in the shipped
  file, and a self-check finds three variants for every scenario and five
  for every scenario with a TT task.
- No shipped scenario has a scheduler input after a FaultMonitor report,
  so the test adds one scenario of its own: two TT misses, then a CBS Job
  that is throttled, gets a `kick` while the TT task sleeps and is
  promoted. With `max_dmiss` 1 the second miss is reported, with
  `max_dmiss` 0 nothing is; every scheduler input decides the same in
  both runs, and the direct `job_fsm.h` replay matches the reported run.

Not modelled from the Event/Job layer, although built in the code:
rejected posts (`E_FULL`, `E_INACTIVE`, `E_INVAL`), REVOKED, DISCARDED,
CANCELLED, ABANDONED, the `E_STATE` errors of the wait call (a scenario
that would need them is a scenario error instead), the `mit_viol` counter
and the `MIT_VIOLATION` report, and the DMISS report of the CBS task. Not
modelled either: blocking inside a Job. P2 and not built: the `MIT_RELATED`
flag and `DETECTED_LATE`.

## Files

| Path | Content |
|---|---|
| `explain_parse.h` | pure functions: parse a scenario line (contract and input lines, `mit_us` resolution, contract checks) |
| `explain_sched.h` | the scheduler layer: the only code that calls `job_fsm.h`; scheduler preconditions, task place, `bpf_*` flags of the CBS task, `replenish_check`, `slice_us` |
| `explain_tt.h` | the TT layer: TT contract checks, release times, TT place, `tt_active`, TT deadline miss, FaultMonitor count; includes nothing of `job_fsm.h` and nothing of the Job layer |
| `explain_jobs.h` | the Event/Job layer: Job table, post (MIT check), Job start, done, miss marks; includes nothing of the scheduler |
| `explain_engine.h` | pure functions: apply one input (both layers, then the Job start rule), build a deadline step |
| `explain_scenario.h` | run a whole scenario: parse, apply, insert the deadline steps, end-of-file check |
| `explain_format.h` | one output line in the fixed key and flag order |
| `explain_runner.cpp` | `main`: reads a `.scn` file, prints JSON Lines to stdout |
| `CMakeLists.txt` | the targets and tests of this directory (see Build and run) |
| `test_explain_*.cpp` | GoogleTest of the engine (one binary, `test_explain_engine`) |
| `explain_test_util.h` | helpers shared by the test files |
| `scenarios/NAME.scn` | scenario inputs |
| `scenarios/NAME.golden` | expected runner output, derived by hand from the header rules and the rules below |

Every `scenarios/*.scn` file is a scenario: `CMakeLists.txt` globs the
directory and stops at configure time when a `.scn` file has no `.golden`;
the independence test reads the same directory, and one test compares that
list with the scenario table of this README.

The golden files are written by hand from the rules below, never copied
from runner output. When a rule in `job_fsm.h` or a constant in `maps.h`
(`CBS_ACT_TOL_US` = 50) changes, the golden files change with it; that is
intended.

The golden files are JSON Lines, which has no comments, so they carry no
SPDX header. They are under the MIT license like the rest of the directory.

## Time

Scenario time `t_us` is model microseconds from an arbitrary origin. It is
not `CLOCK_MONOTONIC`.

The header works in ns and uses 0 as "unset" in `exec_start_ns` and
`replenish_at_ns`. The runner therefore passes

    now_ns = MODEL_ORIGIN_NS + t_us * 1000,  MODEL_ORIGIN_NS = 1000000000

to the header, and converts back for output:

    window_end_us = (replenish_at_ns - MODEL_ORIGIN_NS) / 1000
    late_us       = late_ns / 1000

All inputs are whole microseconds, so both divisions are exact and
`exec_frac_ns` stays 0. Job times (`t_arr`, `t_dl`, done time) are kept in
model microseconds and never passed to the header.

TT times are model microseconds too and are never passed to the header.
The code uses three clocks for TT: the Timer Master sleeps on
`CLOCK_REALTIME`, the TT deadline is compared on `CLOCK_TAI`, and
`next_tt_start_map` and the CBS slice are on `CLOCK_MONOTONIC`. The model
has one time axis, so the conversions between them (and the release jitter
the REALTIME-to-MONOTONIC conversion carries, `timer_master.cpp`) are not
modelled.

All time arithmetic is unsigned 64-bit. `t_dl = t_arr + deadline_us` and
`window_end_us` can exceed 4294967295 (the input bound of `t_us`); so can
the `t_us` of a generated deadline step. Output numbers are therefore
printed as 64-bit values.

## Scenario file format (`.scn`)

- UTF-8 text, one item per line. A trailing `\r` is removed.
- Leading and trailing spaces and tabs are ignored. Tokens are separated by
  one or more spaces or tabs.
- A line whose first non-blank character is `#` is a comment. Blank lines
  are ignored. There are no comments at the end of a line.
- The first other line is the contract line. Exactly one contract line.
- The line after it may be a `tt` line (at most one, see TT line). A `tt`
  line anywhere else is an error: before the contract line
  (`tt line before the contract line`), after an input
  (`tt line after an input: it must follow the contract line`), or a
  second one (`a second tt line: the model has one TT task`).
- Every following line is one input. At least one input is required.

### Contract line

    contract task=<name> budget_us=<C> period_us=<T> deadline_us=<D> [mit_us=<M>]

The first four keys appear exactly once, in this order. `mit_us` is
optional; if present it is the last key, exactly once. Any other token
after `deadline_us` is an error.

| Key | Rule |
|---|---|
| `task` | 1 to 64 characters from `A-Z a-z 0-9 _ . -` |
| `budget_us` | integer, 1 <= C <= T |
| `period_us` | integer, 1 <= T <= 4294967295 |
| `deadline_us` | integer, 1 <= D <= 4294967295; relative to the Event arrival |
| `mit_us` | optional integer, 1 <= M <= 4294967295; absent means M = T |

An integer is one or more decimal digits, with no sign. `period_us` and
`budget_us` are the server's `CbsState.period_us` and `budget_us`.
`deadline_us` is used only for the Job deadlines below; BPF does not use it
(`maps.h`, `CbsState.deadline_us`). `mit_us` is the Minimum Inter-arrival
Time (MIT) of the task's Event source; no scheduler state holds it and no
rule reads it. When absent it is the period, as in P1, where the MIT of an
L2 source is the task period (DDR-008 D-29; the field
`min_inter_arrival_us` of D-11 is not added). In the code the MIT reaches
the slot of the source as `mit_us` (`timpani_evt_shm.h`).

Contract checks, after each key is valid on its own, in this order (the
admission premises of REQ-008 CBS-004: `D_i <= MIT_i` and `T_i <= MIT_i`;
REQ-008 MOD-004 and DDR-008 D-09 (4): `0 < C_i <= D_i <= MIT_i`). The
budget is the declared WCET: REQ-008 §2.9 derives the server budget as
`C_s = C`, so `budget_us <= deadline_us` is the premise `C <= D`:

| Check | Error message |
|---|---|
| `period_us <= mit_us` | `contract: mit_us <M> is below period_us <T>: the design assumes T_s <= MIT (period_us <= mit_us)` |
| `deadline_us <= mit_us` | `contract: deadline_us <D> is above mit_us <M>: the design assumes D <= MIT (REQ-008 CBS-004)` |
| `budget_us <= deadline_us` | `contract: budget_us <C> is above deadline_us <D>: the design assumes C <= D (REQ-008 MOD-004, DDR-008 D-09; budget C_s = C)` |

With `budget_us <= period_us <= mit_us` already checked, the last two
checks cannot both fail. These are the premises the model can check on one
contract; the admission formula itself (REQ-008 CBS-004, DDR-008 D-09 (3))
needs measured bounds and the other tasks of the CPU and is not checked.
That formula is P2 and not built in timpani-o (D-26). In P1 timpani-o
checks each L2 task for `0 < runtime <= deadline <= period`, where the
period is the MIT (`schedinfo_service.cpp`, `ValidateL2Task`), the
per-CPU bound `U_tt + U_cbs + 0.02 <= 0.80` and at most 16 L2 tasks per
CPU (`global_scheduler.h`, `MAX_L2_PER_CPU`); otherwise it rejects the
workload and logs the reason. A scenario contract with `mit_us` above
`period_us` therefore shows a rule but cannot be declared to timpani-o in
P1.

### TT line

    tt task=<name> period_us=<P> wcet_us=<W> deadline_us=<D> [max_dmiss=<N>]

Optional; it declares the one TT task of the CPU. The first four keys
appear exactly once, in this order; `max_dmiss` is optional and, if
present, the last key, exactly once. Any other token is an error.

Key errors, in this order (the first failing row is the error; `<k>` is a
key name, `<x>` the raw text):

| Check | Error message |
|---|---|
| each required key in order present | `tt: missing key <k>` |
| each required key in order named right | `tt: expected key <k>, found '<x>'` (`<x>` the whole token) |
| nothing after `deadline_us` but one `max_dmiss` | `tt: extra token '<x>'` |
| `task` valid | `tt: invalid task '<x>': 1 to 64 characters of A-Z a-z 0-9 _ . -` |
| `period_us` valid | `tt: invalid period_us '<x>': expected an integer 1..4294967295` |
| `wcet_us` valid | `tt: invalid wcet_us '<x>': expected an integer 1..4294967295` |
| `deadline_us` valid | `tt: invalid deadline_us '<x>': expected an integer 1..4294967295` |
| `max_dmiss` (if present) valid | `tt: invalid max_dmiss '<x>': expected an integer 0..4294967295` |

| Key | Rule |
|---|---|
| `task` | as for the contract line |
| `period_us` | integer, 1 <= P <= 4294967295. With one TT task on this CPU the table holds one slot per period, at offsets `kP` (`place_tt_slots`: the first free gap of each frame `[kP, kP+D)` starts at `kP`). The table may be longer than P: timpani-o computes one node-wide hyperperiod, the LCM of the TT periods on all CPUs, and expands every CPU's slots over it (`global_scheduler.cpp`, DDR-011); the releases still come every P |
| `wcet_us` | integer, 1 <= W <= 4294967295; the slot length (`duration_us = wcet_us`) |
| `deadline_us` | integer, 1 <= D <= 4294967295; relative to the release (see TT deadline miss) |
| `max_dmiss` | optional integer, 0 <= N <= 4294967295; absent means 0. The user's `FaultPolicy.max_dmiss`, which timpani-o passes as `current_limit` (`global_scheduler.cpp`, `set_current_limit`); 0 means no limit is configured |

TT checks, after each key is valid on its own, in this order:

| Check | Error message |
|---|---|
| `wcet_us <= deadline_us` | `tt: wcet_us <W> is above deadline_us <D>: timpani-o cannot place the slot in its frame (TtSlotConflict, place_tt_slots)` |
| `deadline_us <= period_us` | `tt: deadline_us <D> is above period_us <P>: the model assumes one run per period (D <= P)` |

The first check is what timpani-o enforces when it places the slot. The
second is a premise of this model only: timpani-o does not reject `D > P`
(it clips the placement frame at the hyperperiod) and the deadline it
publishes is not clipped. Admission (`U_tt + U_cbs + 0.02 <= 0.80` in
timpani-o, the `B_tt` term of the design, which is P2 and not built) is
not checked.

### Input line

    <t_us> <op>

`t_us` is an integer, 0 <= t_us <= 4294967295. Times never decrease; several
inputs may share a time and are applied in file order. No op takes an
argument; any further token is an error. `deadline` is not a scenario op
(the tool generates it); in a scenario it is an unknown op.

### Initial state

As the daemon writes it (`src/main.cpp`, CBS state setup): `remaining_us =
budget_us`, `replenish_at_ns = 0` (no window yet), `exec_start_ns = 0`,
`throttled = 0`; `TaskMeta` all zero, so `job_state = JOB_WAITING`,
`run_seq = 0`, `job_flags = 0`. The Job table is empty: no Job in progress,
0 queued, no previous Event arrival. The TT task (if declared) is asleep in
its wait call, `tt_active = 0`, its miss count is 0 and its workload has
not been reported: the run of the release before the scenario finished
before the first input (a premise).

## Inputs

"running" below means `exec_start_ns != 0`. "In progress" is the Job the
worker has started and not yet done (at most one). "Queued" Jobs are posted
and not started (REQ-008 QUEUED), oldest first.

| Op | Layer | Meaning | Call site |
|---|---|---|---|
| `post` | Event/Job | an Event arrives and is accepted: Job k is created, queued, with `t_arr` = `t_us` and `t_dl` = `t_us + deadline_us`; the MIT check runs here | none in the scheduler: `timpani_evt_post` of `libtimpani_evt` -> `timpani_evt_shm_post` (`sample-apps/src/timpani_evt_shm_proto.h`; the MIT count in `timpani_evt_shm_count_arrival`, DDR-008 D-05) |
| `activate` | scheduler | the kernel wakes the sleeping worker | `runnable` -> `job_fsm_start_interval` |
| `enqueue` | scheduler | the task is queued (after the wake-up, after a stop while still runnable, or again while it waits) | `enqueue` -> `cbs_on_enqueue` |
| `run_start` | scheduler | the task starts to run on the CPU | `running` -> `job_fsm_on_running` |
| `run_end` | scheduler | the task stops running (preemption, slice end, or before a sleep) | `stopping` -> `cbs_charge` |
| `promote` | scheduler | the promotion scan of dispatch looks at the throttled task | `promote_throttled_if_replenished` |
| `done` | Event/Job | the worker reports completion of the Job in progress; it does so on the CPU | none in the scheduler: `timpani_evt_done(TIMPANI_EVT_COMPLETED)` -> `timpani_evt_shm_end` (`timpani_evt_shm_proto.h`; GUIDE-008 §5) |
| `sleep` | scheduler | the worker blocks in its wait call (no Job in progress, none queued) | `quiescent` with `SCX_DEQ_SLEEP` -> `job_fsm_on_quiescent` |
| `replenish_check` | scheduler | the backup replenisher looks at the server and asks for a kick | `Replenisher` (`src/replenisher.cpp`) runs `timpani_replenish_kick` -> `cbs_replenish_kick(c, now, tt_active_on_cpu(cpu, now), &out)` |
| `tt_release` | TT | the Timer Master releases the TT task at its slot start: deadline published, task woken, TT enqueue (`tt_active` becomes 1, the running task of the CPU is preempted) | `timer_master.cpp` release loop and `wake_task`; `enqueue` TT branch -> `mark_tt_runnable`, insert into the local DSQ with `SCX_ENQ_PREEMPT`, `scx_bpf_kick_cpu(cpu, SCX_KICK_PREEMPT)` |
| `tt_run_start` | TT | the TT task starts to run | `running` (nothing is written for a TT task) |
| `tt_sleep` | TT | the TT task returns to its wait call: completion signal (TT deadline check), then it blocks (`tt_active` becomes 0) | `ttsched_wait_next_period` (`FUTEX_WAKE_BITSET`) -> `tt_job_complete`; `stopping` with `runnable == 0` -> `mark_tt_not_runnable` |
| `deadline` | Event/Job, generated | Job k is not done at its absolute deadline | none in BPF: the DeadlineMonitor of TIMPANI-N (`src/deadline_monitor.cpp`, `deadline_scan` -> `timpani_evt_shm_mark_missed`, one scan every 1 ms; DDR-008 D-20), or `timpani_evt_done` if it comes first (see Deadline steps) |

### Job start rule

The worker loop is wait -> process -> `done` -> wait (GUIDE-008 §1.1 and
chapter 4 step 5, LLD-008 §7.2). The wait call (`timpani_evt_wait`)
returns at once when a Job is queued and blocks otherwise (a futex wait on
the slot's wake word); a post wakes a blocked worker (that wake-up is the
kernel activation). A Job starts inside the wait call, when the worker runs
there (DDR-008 D-02).

After every input, the tool applies this rule once: **if no Job is in
progress, `job_state` is `JOB_ACTIVE`, the task is running and at least one
Job is queued, the oldest queued Job starts at this input's time.** In a
valid scenario this happens at:

1. the first `run_start` after an `activate` (the woken worker returns from
   its wait call);
2. a `done` while another Job is queued (consecutive Job, REQ-008 R3; no
   activation, no sleep);
3. a `post` while the worker is on the CPU between its last `done` and its
   `sleep` (its wait call finds the Event before it blocks: the boundary of
   DDR-008 D-04 (P-a); no activation);
4. a `run_start` after such a post found the worker preempted between
   `done` and `sleep`.

The shipped scenarios show cases 1 to 3 (case 3 in `arrival_during_job`,
part 2); case 4 is allowed but not shown.

The rule reads `job_state` and `exec_start_ns` and writes nothing in them.

### Task place (consistency only)

For the checks only, the runner also tracks where the task is (its
*place*). The place is not a scheduler state, is never printed and decides
no rule; it only rejects input orders the kernel cannot produce.

| Place | Entered by |
|---|---|
| asleep | initial state, `sleep` |
| woken | `activate` |
| ready | `enqueue` with `R2_ready`, `promote` with `R3_refill` |
| throttled | `enqueue` with `R2_throttle_enter` or `R2_throttle_stay` (`promote` with `R3_no_refill` keeps it) |
| running | `run_start` |
| stopped | `run_end` while `tt_active == 0` |
| preempted | `run_end` while `tt_active == 1` (a TT enqueue preempted the run, see TT layer) |

`post`, `done`, `deadline`, `replenish_check` and the TT inputs do not
change the place.

### Preconditions and error messages

The checks are made in the order of the rows; the first failing one is the
error. `<k>` and `<n>` are decimal numbers. Before the rows, every
scenario input passes two checks of the TT layer, in this order: the
release time rule (see TT release times), then the preemption rule: while
`tt_active == 1` and the CBS task is running, an input with `t_us > t_rel`
is an error,
`<op> at <t> while the CBS task still runs: the TT enqueue at <t_rel>
preempts it at once (run_end at <t_rel> first)`. Inputs at `t_rel` itself
(the `run_end` and `enqueue` of the preemption, a `post`) pass.

| Op | Precondition | Error message |
|---|---|---|
| `post` | none | - |
| `activate` | `job_state` is waiting | `activate needs a sleeping worker (the execution interval is active)` |
| | at least one Job queued | `activate needs a queued Job: in this model only a post wakes the worker` |
| `enqueue` | `job_state` is active and not running | `enqueue needs an active execution interval that is not running` |
| `run_start` | `job_state` active, not running, `throttled == 0`, place ready | `run_start needs a queued task that may run: enqueue it (R2_ready) or promote it (R3_refill) first` |
| | `tt_active == 0` | `run_start while a TT task is active: dispatch runs no CBS task until the TT task sleeps (tt_sleep first)` |
| `run_end` | running | `run_end needs a running task` |
| `promote` | not running, `throttled == 1` | `promote needs a throttled task that is not running` |
| | `tt_active == 0` | `promote while a TT task is active: dispatch skips the promotion scan until the TT task sleeps (tt_sleep first)` |
| `done` | a Job in progress | `done needs a Job in progress` |
| | running | `done needs the worker on the CPU (run_start first)` |
| | `tt_active == 0` | `done while a TT task is active: the TT enqueue preempts the worker (run_end first)` |
| `sleep` | place is not preempted | `sleep after a run that a TT task preempted: the worker is still runnable (enqueue it)` |
| | `job_state` active, not running, `throttled == 0`, place stopped | `sleep needs a task that has just stopped running (run_end)` |
| | no Job in progress | `sleep with Job <k> in progress: the worker sleeps only in its wait call, after done (blocking inside a Job is not modelled)` |
| | no Job queued | `sleep with <n> Job(s) queued: the wait call returns at once (run_start to let the worker pick it up)` |
| `replenish_check` | none | - |
| `tt_release` | a `tt` line exists | `tt_release needs a tt line` |
| | the release time rule (see TT release times) | see there |
| | TT place asleep | `tt_release while the TT task has not slept (tt_sleep): a TT run into its next release is not modelled` |
| `tt_run_start` | a `tt` line exists | `tt_run_start needs a tt line` |
| | TT place released | `tt_run_start needs a released TT task that is not running (tt_release first)` |
| | the CBS task is not running | `tt_run_start while the CBS task is running: the TT enqueue preempts it (run_end first)` |
| | place is not preempted | `tt_run_start before the preempted CBS task is enqueued: the kernel calls enqueue for it before the TT task runs (enqueue first)` |
| `tt_sleep` | a `tt` line exists | `tt_sleep needs a tt line` |
| | TT place running | `tt_sleep needs a running TT task (tt_run_start first)` |
| end of file | every Job done | `Job <k> is not done at the end of the scenario` (k is the lowest Job number not done; reported at the line of the `post` that created Job k) |

The end-of-file check asks only that every Job is done. A scenario may end
with the worker still on the CPU or with the execution interval still
active (for example `post`, `activate`, `enqueue`, `run_start`, `done` and
nothing after it); that is intended: the scenario stops observing there,
and the picture draws an open span up to the end of the axis.

Why: a woken task passes `enqueue` before it can run, and a task that
stops while still runnable with no budget left gets slice 0 in `stopping`
and goes through `enqueue` again (`timpani.bpf.c`, `stopping`), where it is
throttled. A task sleeps only from the CPU, so `sleep` follows `run_end`.
To run again after `run_end`, a scenario enqueues the task again. `done` is
a call of the worker thread, so it needs the CPU.

With a TT task: a TT enqueue puts the TT task on the local DSQ with
`SCX_ENQ_PREEMPT` and kicks the CPU with `SCX_KICK_PREEMPT`
(`timpani.bpf.c`, `enqueue`), so a running CBS task stops (`run_end`, at
the release time: the preemption rule above) and,
being still runnable, goes through `enqueue` before the TT task runs; the
CBS task cannot sleep or report `done` from there. While `tt_active` is 1,
`dispatch` returns before the promotion scan and before it consumes the
ready queue `dsq_cbs(cpu)` (`timpani.bpf.c`, `dispatch`), so the CBS task
neither runs nor is promoted: only its assigned CPU consumes its queues
(`l2_queue.h`). The stop-then-enqueue order is a reading of
the kernel's `kernel/sched/ext.c` (`SCX_ENQ_PREEMPT` clears the slice of
the running task; `put_prev_task_scx` calls `stopping` and then
`enqueue`, without `SCX_ENQ_LAST` because the local DSQ holds the TT
task), not verified on a target.

The preconditions only keep a scenario consistent; they decide nothing.

### TT release times

With one TT task on the CPU the table has one slot per period, at offsets
`kP` (the table may span a longer node-wide hyperperiod, see TT line), and
the Timer Master releases the task every P (`timer_master.cpp` release
loop; timpani-o `place_tt_slots`). The model therefore takes the release
times from the scenario but checks that none is missing:

- `next_release_us` is the time of the first `tt_release` in the file
  until that input is applied, and `t + period_us` after a `tt_release` at
  `t`.
- A scenario with a `tt` line must have at least one `tt_release`; else the
  error is `tt line without a tt_release: the model needs the first release
  time`, at the `tt` line.
- The first `tt_release` at `t1` must satisfy `t1 < t_first + period_us`,
  where `t_first` is the time of the first input of the file; else the error
  is `first tt_release at <t1> leaves out the release at <t1 - P>: the Timer
  Master releases the TT task every period_us`, at that `tt_release`.
  These two checks look at the whole file: they run after every line has
  been parsed and before the first input is applied.
- For every scenario input, before its other preconditions: a
  `tt_release` must be at exactly `next_release_us`
  (`tt_release at <t>: the next release of the table is at <n>`); any other
  input must have `t_us <= next_release_us`
  (`tt_release at <n> is missing: the Timer Master releases the TT task
  every period_us`). An input at the release time itself may come before the
  `tt_release` in the file and is then applied first.
- Generated deadline steps are not checked by this rule or by the
  preemption rule. In a valid file they cannot break either: a deadline
  step exists only for a Job that is done later, and the scenario input
  after the step (with `t_us > t_dl`) fails the same rule first.

These checks only keep the picture from hiding a TT run; they decide
nothing. The release before the first `tt_release` (at `t1 - P`) lies
before the first input, and its run is over (Initial state). Release
jitter of the Timer Master is not modelled: a `tt_release` is at the slot
start exactly.

### Scenario errors

The runner checks the whole file, including the generated deadline steps
and the end-of-file check, before it prints anything. On the first error it
prints nothing to stdout, prints one line

    explain_runner: <file>:<line>: <message>

to stderr and exits with 1. Errors: no contract line, a second contract
line, a contract line with a missing, extra, misordered or invalid key, a
failed contract check, an input before the contract line, a misplaced or
second `tt` line, a `tt` line with a missing, extra, misordered or invalid
key, a failed TT check, an unknown op
(including `deadline` and the former `arrive`), a missing or invalid
`t_us`, an extra token, a time earlier than the previous input, no inputs,
a broken release time rule or preemption rule, a broken precondition, a Job not done at the
end. A wrong command line (not
exactly one file argument, or the file cannot be read) prints a usage line
to stderr and exits with 2. Success exits with 0.

## Rules: which function decides

Scheduler layer (`job_fsm.h`; line numbers of the file as of this README):

| Op | Function(s) of `job_fsm.h`, in order | `rule` printed |
|---|---|---|
| `activate` | `job_fsm_start_interval(m, c, now)` (`job_fsm_on_runnable`, then `cbs_on_activation`, lines 81-91) | `R1_refill` if `JOB_FLAG_CARRYOVER` is not set afterwards, `R1_keep_carryover` if it is |
| `enqueue` | `cbs_on_enqueue(c, m)` (lines 164-179) | `CBS_ENQ_READY` -> `R2_ready`, `CBS_ENQ_THROTTLE_ENTER` -> `R2_throttle_enter`, `CBS_ENQ_THROTTLE_STAY` -> `R2_throttle_stay` |
| `run_start` | `job_fsm_on_running(m, now)` (lines 94-98); then the runner sets `c->exec_start_ns = now` as `running` does | `first_run` if `t_start_ns` was 0 before the call, `resume_run` otherwise |
| `run_end` | `cbs_charge(c, now)` (lines 104-126) | `R2_charge` |
| `promote` | `cbs_promote_due(c, now)`; if 1: `cbs_promote_is_refill(c, now, &late_ns)`, `cbs_try_promote(c, now)`, `job_fsm_on_promote(m, now)` (the order of `promote_throttled_if_replenished`) | due 0 -> `R3_no_refill`, nothing changes; due 1 and refill 1 -> `R3_refill` |
| `sleep` | `job_fsm_on_quiescent(m)` (lines 306-313) | `interval_end` |
| `replenish_check` | `cbs_replenish_kick(c, now, tt_active, &out)` (lines 240-255), `tt_active` as before the input; reads the server only | returns 1 -> `kick`; returns 0 -> `no_kick`. Nothing changes |

`replenish_check` details. The header returns 1 iff the server is
throttled, `tt_active` is 0 and `cbs_promote_due` holds. The model assumes
the assigned CPU is an isolated CPU of this scheduler, so a return of 1 is a
kick (`timpani_replenish_kick`: `out.kicked = 1`, `scx_bpf_kick_cpu(cpu,
0)`). The kick itself is not applied: the promote time stays an input (a
`promote` usually follows a `kick`). After the call the tool restates the
user-space classification `replenish_kick_held_back`
(`src/replenisher.cpp`): `throttled == 1 && replenish_at_ns <= now &&
kicked == 0`, flag `node_kick_held_back`. With the preconditions of the
model this holds exactly when the server is throttled, its window has
ended and a TT task is active. The replenisher then retries after
`REPLENISH_RETRY_NS` = 1 ms whatever its count of fruitless checks
(`replenish_retry_ns`) and does not count the check as fruitless
(`next_fruitless_checks`). The model does not compute check times: like
the promote time, they are inputs. In the code the replenisher checks a
server at its `replenish_at_ns` when that is in the future and 1 ms after a
check that finds the server throttled with its window ended
(`next_replenish_check_ns`).

`slice_us` on `run_start`. After `job_fsm_on_running` the tool restates
the slice `running` sets: `max(1, min(remaining_us, us_until_next_tt))`,
where `us_until_next_tt` is 4294967295 without a `tt` line
(`next_tt_start_map` is 0), 1 if `next_release_us <= t_us`, and
`next_release_us - t_us` otherwise (`timpani.bpf.c`, `us_until_next_tt`;
the Timer Master writes the next slot start into `next_tt_start_map` at
every release, `timer_master.cpp`). `slice_us` is printed and checked by
nothing: as before, the scenario ends every run itself. A lone CBS task
whose slice ends is kept running by the kernel without `stopping` or
`enqueue` unless the scheduler is built with `TIMPANI_SCX_ENQ_LAST=1` (see
`bpf_needs_enq_last`), so in the default build the run before a TT release
ends by the TT enqueue's preemption, not by the slice cap; the shipped
scenarios show it that way.

Under the preconditions a throttled server has `remaining_us == 0` and an
open window, so a due promotion is always a refill. If the header ever
returns due 1 with refill 0, the runner stops with an internal error
(exit 3) instead of inventing a rule name.

The activation tolerance is `CBS_ACT_TOL_US` (50 us, `maps.h`), applied by
the header itself (line 67): an activation at `t` refills when
`t + 50 >= window end`, so 40 us before the window end is a refill and 51 us
before is a carry-over. The promotion applies no tolerance.

Event/Job layer (restated from `libtimpani_evt` and TIMPANI-N; no
`job_fsm.h` call):

| Op | Effect | `rule` printed |
|---|---|---|
| `post` | Job k = (number of posts so far) + 1 is appended to the queue with `t_arr`, `t_dl`; MIT check; then the Job start rule | `E_post` |
| `done` | the Job in progress ends at `t_us`; then the Job start rule | `E_done_next` if another Job started at this step, `E_done_last` if none was queued |
| `deadline` | nothing changes; see below | `E_deadline_miss` |

## TT layer

The TT layer keeps, beside the scheduler state and never inside it: the TT
place (asleep, released, running), the time of the current release
`t_rel`, `next_release_us`, the miss count and whether the workload was
reported. It calls no `job_fsm.h` function. Every value is restated from
code (file named below) except where it says P2 (design, not built).

| Op | Effect | `rule` printed |
|---|---|---|
| `tt_release` | `t_rel = t_us`; TT place released; `tt_active = 1`; `next_release_us = t_us + period_us` | `TT_release` |
| `tt_run_start` | TT place running | `TT_run` |
| `tt_sleep` | TT deadline check, miss count, report check, slot check (below); TT place asleep; `tt_active = 0` | `TT_sleep` |

**`tt_active`.** `tt_active_on_cpu` (`timpani.bpf.c`) is true while
`tt_runnable_count[cpu] > 0` or `tt_active_until[cpu] > now`.
`tt_active_until` only ever holds `TT_ACTIVE_RUNNING` (all ones) or 0, so
it is a flag, not a time. Both are set when the TT task is enqueued
(`mark_tt_runnable`) and cleared when the TT task stops while not runnable
and the count reaches 0 (`mark_tt_not_runnable` in `stopping`). With one TT
task this is: `tt_active = 1` from `tt_release` to `tt_sleep`, whether the
TT task is running or waiting for the CPU, and not tied to the slot.
Without a `tt` line `tt_active` is 0 on every step, which is what the code
computes on a CPU without TT. The Phase 0 handover path (`tt_handover_gate`,
the held-TT queue, `banking_enabled`) also sets `tt_active` while a TT task
is held; it is not modelled.

**Preemption, `bpf_tt_preempt`.** On a `run_end` while `tt_active == 1`:
the run was ended by the TT enqueue (`SCX_ENQ_PREEMPT`,
`SCX_KICK_PREEMPT`, `timpani.bpf.c` `enqueue`). `cbs_charge` charges it as
any other stop. The following `enqueue` (place preempted) gets
`bpf_budget_exceed` if `cbs_on_enqueue` returns `CBS_ENQ_THROTTLE_ENTER`,
but never `bpf_needs_enq_last`: the TT task is on the CPU's local DSQ, so
the CBS task is not the last runnable task and `enqueue` is called in the
default build too.

**Waiting for TT, `bpf_tt_holds_dispatch`.** On every step (including the
generated deadline steps) after which `tt_active == 1` and the CBS task's
place is ready or throttled: the task waits in the ready queue
`dsq_cbs(cpu)` or the throttled queue `dsq_throttled(cpu)` of its CPU
(`l2_queue.h`), and `dispatch` of this CPU returns before the promotion
scan and before it consumes `dsq_cbs(cpu)` (`timpani.bpf.c` `dispatch`).
Only the assigned CPU consumes these queues (DDR-008 D-06), so nothing
else can run or promote the task.

**TT deadline miss, `bpf_tt_dmiss`.** The Timer Master publishes the
deadline `target + deadline_us` with the release (`timer_master.cpp`,
`planned_deadline_ns`, on `CLOCK_TAI`), where `target` is the slot start,
not the actual wake-up or run start; in the model `tt_abs_deadline_us =
t_rel + deadline_us`. The TT task signals completion when it calls its
wait again (`ttsched_wait_next_period`, `FUTEX_WAKE_BITSET` with
`TIMPANI_TT_COMPLETE_BITSET`), and `tt_job_complete` (`fentry/futex_wake`)
emits `FAULT_DMISS` iff the completion time is later than the deadline
(strict: `now <= deadline_ns` is no miss). In the model: on `tt_sleep`,
miss iff `t_us > tt_abs_deadline_us`; then `tt_late_us = t_us -
tt_abs_deadline_us`. A miss is judged only at completion: a TT run that
never returns to its wait call is not reported by this path, and a late
start is not judged by itself, only the completion time is. The event carries no run identity (`run_seq = 0`, `flags = 0`,
`activation_ns = 0`).

**Count and report, `tt_dmiss_count`, `node_tt_dmiss_reported`.**
FaultMonitor (`src/fault_monitor.cpp`, `ring_buf_callback`) counts every
`FAULT_DMISS` per (workload, task), cumulatively (reset only by a new
table, `clear_state`, which also opens the report gate again; not
modelled). It sends the fault to timpani-o only when `current_limit > 0`,
the count is above `current_limit`, and the workload has not been reported
before; the last check is the `DmissReportGate` (`src/dmiss_report_gate.h`),
which the L2 path of the same workload shares (DDR-008 D-27). A miss within
the limit or with no limit is only logged. In the model: on `tt_sleep`
with a miss the count grows by 1; `tt_dmiss_count` is the count after the
step; `node_tt_dmiss_reported` iff `max_dmiss > 0`, count `> max_dmiss`
and no earlier step had the flag (one TT task and no DMISS report of the
CBS task, so the gate sees only the TT task). Nothing changes in the scheduler after a miss or a report: an
eviction comes only from a Pullpiri STOP, which is not modelled.

**Slot end, `derived_tt_slot_overrun`.** On `tt_sleep` iff `t_us > t_rel +
wcet_us`: the run went past the end of its slot. No code checks this: the
slot length is written into the table (`tt_table_map`, the Timer Master's
`duration_ns`), and the only code that reads slot ends is the Phase 0
table handover, to find the time of a table change
(`src/phase0_handover.cpp`); no code compares the slot end with a running
TT task, and the TT slice is `SCX_SLICE_DFL`. The design asks for slot-end
enforcement and a separate record of the TT overrun (DDR-007 §4.3.1 items
1 and 4): P2, not built. The flag marks where that record would be;
nothing in the model stops the run.

**Admission term, `derived_tt_blocking_us`** (TT contract line only). The
design adds the TT blocking `B_tt(k, D_i)` to the FIFO admission of every
L2 task on the CPU: `C_i + B_tt(k, D_i) + L_del_max + Σ_{j≠i}(C_j +
δ_ovr) <= D_i` (DDR-008 D-09 (3), REQ-008 CBS-004), where `B_tt(k, L)` is
the most TT time in any window of length L (merged slots, wrap-aware;
LLD-008 `occupancy_within_us`). This term is P2 and not built (DDR-008
D-26): timpani-o has no such term (for the TT share it checks only
`U_tt + U_cbs + 0.02 <= 0.80` per CPU). With one slot of W per period P:
`B_tt(L) = floor(L / P) * W + min(W, L mod P)`, printed for `L` = the CBS
`deadline_us`. The tool does not check the formula: `L_del_max` and
`δ_ovr` are candidate values and the other L2 tasks are not modelled.

## Deadline steps (generated)

DDR-008 D-20 and REQ-008 §2.5: a Job misses its deadline when, at a time
`t > t_dl` (strict), it is still queued or in progress, whatever the
scheduler state (running, preempted, throttled, CPU idle). It is marked
once and never cleared. A Job done at or before `t_dl` is not a miss.

In the code the mark is the bit `MISSED` in the state word of the Job's
record in `/timpani_evt`. Two parties set it, each with one CAS, and only
the party whose CAS set it raises the counter `cnt.missed`: the
DeadlineMonitor of TIMPANI-N (`src/deadline_monitor.cpp`, `deadline_scan`
-> `timpani_evt_shm_mark_missed`, for a queued or running record with
`now > t_dl`) and the worker's `done` (`timpani_evt_shm_end`, when
`t_end > t_dl`). TIMPANI-N reads `cnt.missed` every 100 ms and reports
DMISS when the count of the source exceeds its limit, once per workload
(`src/evt_fault_poller.cpp`, `src/evt_runtime.cpp`, DDR-008 D-27); that
report is not modelled.

The engine inserts one step for each Job that is not done at its deadline:

- `input` `"deadline"`, `origin` `"tool"`, `rule` `"E_deadline_miss"`,
  `t_us` = `t_dl` of that Job.
- Place: after every scenario input with `t_us <= t_dl` and before the
  first scenario input with `t_us > t_dl`. The step shows the state just
  after `t_dl`. A `done` at exactly `t_dl` is applied first, so that Job
  gets no deadline step. Several deadline steps at the same place are in
  Job order (deadlines grow with the Job number, because arrivals never go
  back and `D` is one value).
- "Not done" is judged after the scenario inputs with `t_us <= t_dl` have
  been applied.
- Fields: the state at that moment (`interval_state`, `throttled`,
  `remaining_us`, `window_end_us`, `interval_seq`, `job`, `queued`),
  `step_job` = k, `abs_deadline_us` = `t_dl`; `charged_us`, `late_us`,
  `job_late_us` null.
- Fields of the TT layer: `tt_active` as at that moment; `slice_us`,
  `tt_abs_deadline_us`, `tt_late_us`, `tt_dmiss_count` null.
- Flags: the upper-case flags as they are at that moment;
  `bpf_tt_holds_dispatch` if it holds at that moment; no other `bpf_*` or
  `node_*` flag and no `derived_mit_violation`; then
  `derived_deadline_miss` always (the mark `MISSED`, built);
  `derived_miss_throttled` if `CbsState.throttled == 1` at that moment
  and `derived_miss_not_started` if Job k is still queued. These two stand
  for the report flags `THROTTLED` and `NOT_STARTED` of DDR-008 D-10,
  which are P2 and not built (D-26): a DMISS report of the code carries no
  flags.
- A later `done` of that Job is a late completion: the Job ended after
  `t_dl` (REQ-008 §2.5), the miss is not counted again (D-20 rule 5) and a
  termination after the deadline is a miss (D-20 rule 7). Flag
  `derived_done_late` and `job_late_us` = done time - `t_dl` (> 0). In the
  code `timpani_evt_shm_end` keeps a `MISSED` that is already set and
  raises `cnt.missed` only when its own CAS sets it. In this model the
  deadline step always marks the miss first, so a late `done` never counts
  it. `derived_done_late` is not the D-10 `LATE_COMPLETION` flag: report
  flags are P2 and not built (D-26).

A Job that misses because a TT task held the CPU is marked like any other
miss, and the code counts it without a cause. The design keeps the fact
and does not attribute it to the CBS task or to TT in P1; cause analysis
and cause-aware recovery are P2 (DDR-008 D-23, DDR-012 §4.4). The model adds no cause flag; `bpf_tt_holds_dispatch`
on the deadline step only says what the scheduler was doing at that moment.

Detection latency is not modelled: the DeadlineMonitor scans every 1 ms
(`DeadlineMonitor::SCAN_PERIOD_NS`, the candidate `DL_SCAN_PERIOD_US` of
D-20 rule 3) at `SCHED_FIFO` priority 97 and can find the miss up to one
period plus its wake-up jitter after `t_dl` (latency bound candidate 2 ms,
D-20 rule 4); the model puts the step at `t_dl`. BPF judges no Job
deadline (`job_fsm.h` lines 302-305).

## MIT check (at the Event arrival)

- On a `post` step, if an earlier `post` exists in the scenario and
  `t_us - t_us(previous post) < mit_us`, the flag `derived_mit_violation`
  is added. The comparison is strict: an interval equal to the MIT is not a
  violation. The previous post is the one just before in the file, whether
  or not it was itself a violation. The first post is never a violation.
- Design: DDR-008 D-05 (check on the posting path, `t_arr - last_arr_ns <
  MIT - tol_mit`, candidate `tol_mit` = 0, which this model uses); in P1
  the MIT is the task period (D-29). Code: `timpani_evt_post` of
  `libtimpani_evt` -> `timpani_evt_shm_count_arrival`
  (`sample-apps/src/timpani_evt_shm_proto.h`): a violation iff
  `t_arr - last + TIMPANI_EVT_MIT_TOL_NS < mit_ns` with
  `TIMPANI_EVT_MIT_TOL_NS` = 0, no check when the source has no earlier
  arrival since it was bound (`last_arr_ns` = 0, reset by
  `timpani_evt_shm_activate`) or no MIT; it is counted in `cnt.mit_viol` of
  the slot. TIMPANI-N reads that counter every 100 ms and
  sends MIT_VIOLATION with the number of violations of a window of at
  least one period `T_s` (`src/evt_fault_poller.cpp`); that report is not
  modelled. BPF does no inter-arrival check (`job_fsm.h` header comment).
- A violating Event is accepted and gets a Job like any other (D-05). No
  rule depends on the MIT: enforcement looks only at the window state, so a
  violation costs only what the window rules give (`CARRYOVER`, throttling
  until the window end).

## Output format

JSON Lines on stdout: one object per line, `\n` after every line, no spaces
outside strings, keys in the fixed order below. Numbers are decimal
integers, never negative. A field that does not apply is `null`. The record
schema name stays `timpani-rec/1`.

First line, the contract:

    {"kind":"contract","task":"<name>","class":"cbs","budget_us":C,"period_us":T,"deadline_us":D,"mit_us":M,"origin":"scenario"}

`mit_us` is always printed with the resolved value.

If the scenario has a `tt` line, the second line is the TT contract:

    {"kind":"contract","task":"<name>","class":"tt","period_us":P,"wcet_us":W,"deadline_us":D,"max_dmiss":N,"derived_tt_blocking_us":B,"origin":"scenario"}

`max_dmiss` is always printed with the resolved value (0 when absent).
`derived_tt_blocking_us` is `B_tt(L)` for `L` = the CBS `deadline_us` (TT
layer, P2, not built).

`rec_schema.py` checks every record against this key order (a record with
its keys in another order is refused) and holds a TT contract with origin
`"scenario"` to the values the runner reads: `period_us`, `wcet_us` and
`deadline_us` 1..4294967295, `max_dmiss` 0..4294967295, never `null`. A
recorded TT contract may carry `null`; `explain_view.py` refuses to draw
one whose times are `null` or 0 or whose `max_dmiss` is `null`.

Then one step line per input and per generated deadline step, in the
order they are applied, state read afterwards:

    {"kind":"step","t_us":..,"input":"<op>","origin":"scenario|tool","rule":"<rule>","interval_state":"waiting|active","throttled":0|1,"remaining_us":..,"window_end_us":..,"interval_seq":..,"job":..,"queued":..,"tt_active":0|1,"flags":[..],"charged_us":..,"late_us":..,"slice_us":..,"step_job":..,"abs_deadline_us":..,"job_late_us":..,"tt_abs_deadline_us":..,"tt_late_us":..,"tt_dmiss_count":..}

| Field | Source |
|---|---|
| `t_us` | the input time (`t_dl` for a deadline step) |
| `input` | the op |
| `origin` | `"scenario"` for an input of the file, `"tool"` for a generated deadline step |
| `rule` | the tables above |
| `interval_state` | `TaskMeta.job_state`: `JOB_WAITING` -> `"waiting"`, `JOB_ACTIVE` -> `"active"` (the execution-interval state) |
| `throttled` | `CbsState.throttled` |
| `remaining_us` | `CbsState.remaining_us` (CPU time is charged at `run_end`, so it does not fall while the task runs) |
| `window_end_us` | from `CbsState.replenish_at_ns` (see Time); `null` while it is 0 |
| `interval_seq` | `TaskMeta.run_seq`: number of execution intervals started |
| `job` | the Job in progress after the step, or `null` |
| `queued` | number of queued Jobs after the step |
| `tt_active` | `tt_active_on_cpu` after the step, restated (TT layer); 0 on every step without a `tt` line |
| `flags` | see below; `[]` if none |
| `charged_us` | return value of `cbs_charge`; `run_end` only, else `null` |
| `late_us` | `late_ns / 1000` from `cbs_promote_is_refill`; `R3_refill` only (`0` for a promotion exactly at the window end), else `null`. Promotion lateness, not Job lateness |
| `slice_us` | the CBS slice `running` sets, restated (see `slice_us` on `run_start`); `run_start` only, else `null`. Without a `tt` line it equals `remaining_us` |
| `step_job` | the Job this step concerns: the finished Job on `done`, the missed Job on `deadline`, the new Job on `post`; otherwise the Job that started at this step; otherwise `null` |
| `abs_deadline_us` | `t_dl` of `step_job`; `null` when `step_job` is `null` |
| `job_late_us` | on a `done` with `t_us > t_dl`: `t_us - t_dl`; else `null` |
| `tt_abs_deadline_us` | on `tt_release`, `tt_run_start` and `tt_sleep`: `t_rel + deadline_us` of the TT task for the current release; else `null` |
| `tt_late_us` | on a `tt_sleep` with `bpf_tt_dmiss`: `t_us - tt_abs_deadline_us` (> 0); else `null` |
| `tt_dmiss_count` | on `tt_sleep`: the FaultMonitor count of TT misses after the step; else `null` |

Jobs are numbered 1, 2, ... in post order. Job k starts at the first step
whose `job` is k. `job_flags` (the upper-case flags) are reset only when the
next execution interval starts, so `THROTTLED` stays on the steps after a
promotion up to the `sleep` of that interval, across Jobs.

### Flags, in this order

| Flag | On | Condition | Source |
|---|---|---|---|
| `THROTTLED` | every step | `JOB_FLAG_THROTTLED` set in `job_flags` | `job_fsm.h` line 172 |
| `CARRYOVER` | every step | `JOB_FLAG_CARRYOVER` set | `job_fsm.h` line 89 |
| `bpf_budget_exceed` | `enqueue` step | rule `R2_throttle_enter`: `timpani.bpf.c` `enqueue` emits `FAULT_BUDGET_EXCEED` here, once per throttle episode (not on `R2_throttle_stay`, not at exhaustion in `stopping`) | `timpani.bpf.c` `enqueue` (verdict `CBS_ENQ_THROTTLE_ENTER` -> `emit_l2_fault`), DDR-008 D-10 |
| `bpf_needs_enq_last` | `enqueue` step | rule `R2_throttle_enter`, the place before the input was stopped and `tt_active == 0` (a throttle after a run that used up the budget, the task still runnable and alone on its CPU; not after a TT preemption, place preempted, and not while a released TT task is on the CPU's local DSQ) | `timpani.bpf.c` note above `emit_l2_fault()` and `SCX_OPS_ENQ_LAST` in the ops flags |
| `bpf_tt_preempt` | `run_end` step | `tt_active == 1` before the step: the TT enqueue preempted the run | `timpani.bpf.c` `enqueue` TT branch (`SCX_ENQ_PREEMPT`, `SCX_KICK_PREEMPT`) |
| `bpf_tt_holds_dispatch` | every step | after the step `tt_active == 1` and the CBS task's place is ready or throttled | `timpani.bpf.c` `dispatch` (return while `tt_active_on_cpu`) |
| `bpf_tt_dmiss` | `tt_sleep` step | `t_us > tt_abs_deadline_us` | `timpani.bpf.c` `tt_job_complete` (`FAULT_DMISS`); deadline from `timer_master.cpp` |
| `node_kick_held_back` | `replenish_check` step | `throttled == 1`, `replenish_at_ns <= now`, no kick | `src/replenisher.cpp` `replenish_kick_held_back` |
| `node_tt_dmiss_reported` | `tt_sleep` step | a miss, `max_dmiss > 0`, count `> max_dmiss`, first time in the scenario | `src/fault_monitor.cpp` `ring_buf_callback` |
| `derived_mit_violation` | `post` step | see MIT check | built, restated: `timpani_evt_shm_count_arrival` (`cnt.mit_viol`, `sample-apps/src/timpani_evt_shm_proto.h`), DDR-008 D-05 |
| `derived_deadline_miss` | `deadline` step | always | built, restated: the DeadlineMonitor (`src/deadline_monitor.cpp`, `timpani_evt_shm_mark_missed`), DDR-008 D-20 |
| `derived_miss_throttled` | `deadline` step | `CbsState.throttled == 1` | P2, not built: DDR-008 D-10 `THROTTLED` (D-26) |
| `derived_miss_not_started` | `deadline` step | the Job is still queued | P2, not built: DDR-008 D-10 `NOT_STARTED` (D-26) |
| `derived_done_late` | `done` step | `t_us > t_dl` of the finished Job | built, restated: `timpani_evt_shm_end` (`t_end > t_dl`), REQ-008 §2.5, DDR-008 D-20 rules 5 and 7 (not the D-10 `LATE_COMPLETION` flag, see Deadline steps) |
| `derived_tt_slot_overrun` | `tt_sleep` step | `t_us > t_rel + wcet_us` | P2, not built: DDR-007 §4.3.1 |

Without a `tt` line none of the `bpf_tt_*`, `node_*` or
`derived_tt_slot_overrun` flags can appear (`node_kick_held_back` needs an
active TT task under the preconditions).

Why `bpf_needs_enq_last`: the model has one task alone on its CPU. A task
that is alone is kept running by the kernel without `enqueue()` when its
slice ends, unless the scheduler is built with `TIMPANI_SCX_ENQ_LAST=1`
(default 0); so in the default build that throttle (and its
`BUDGET_EXCEED`) does not happen and the task overruns its budget. With
another runnable task on the CPU it happens in the default build too. A
throttle at wake-up (`enqueue` from place woken) happens in the default
build. `TIMPANI_SCX_ENQ_LAST=1` is not verified on a target. A lone CBS
task over budget is throttled at most once per wake-up (issue #84, open),
so a target can leave out a throttle that the rules give here.

## Statements the page must carry

`explain_view.py` shows these in plain words (two or three sentences each,
English and Korean catalogues in step). Statements 1, 0 and 2 (with
"Model", in this order) come first, unfolded; the others are folded into
one `details` element, statement 8b ("Where TT timing comes from") before
statement 8; the time line and the `THROTTLED` flag are explained next to
a legend before the first scenario. Each shipped scenario also gets a
short summary under its heading (catalogue key `scn_<name>`). The page
draws `normal` first, the other scenarios in the order given, and the
shipped TT scenarios last, in reading order: `tt_alone`,
`tt_preempts_job`, `tt_overrun_job_miss` (it builds on `tt_preempts_job`),
`tt_late_promote`, `tt_rule4_window_passes`. The `tt_active` column header
has a tooltip: 1 means a TT task is runnable on this CPU.

0. **TT tasks (time-triggered, L1).** A TT task is released by the Timer
   Master of timpani-n at fixed slot starts from the hyperperiod table
   that timpani-o builds; on its CPU it has priority over the CBS (L2)
   task, which runs in the time TT leaves. The `tt_*` scenarios add one
   TT task.
1. **Job versus execution interval** (DDR-008 D-02, D-18). An execution
   interval runs from a kernel activation to a sleep; the budget rules work
   on it. A Job is the processing of one Event and ends at `done`. One
   interval can serve several Jobs, and the BPF scheduler knows nothing
   about Jobs.
2. **Three classes: executed, restated, not built** (see Scope). Executed:
   the budget picture (rules, remaining budget, window, throttling,
   promotion, the replenisher's kick decision) comes from `job_fsm.h`,
   called directly; `cbs_replenish_kick` is called with `tt_active`
   restated from the order of the TT inputs (`bpf_*`). Built and restated:
   the `bpf_*` and `node_*` flags, the TT lane, and the Event/Job layer
   (post, the wait call, `done` and the MIT check of `libtimpani_evt`, the
   deadline miss marked by the DeadlineMonitor of TIMPANI-N or by `done`).
   P2, not built: `derived_miss_throttled`, `derived_miss_not_started`,
   `derived_tt_slot_overrun`, `derived_tt_blocking_us`. The prefix
   `derived_` is kept as an interface and does not say whether code
   exists. Rejected posts such as a full queue and the other Job outcomes
   are built in the code but not modelled.
3. **Deadline miss** (D-20, D-10). A Job misses when the time passes its
   absolute deadline (arrival + D) while it is queued or in progress, in any
   state; it is marked once at the deadline and never cleared, and a later
   `done` is a late completion. In the code the DeadlineMonitor of
   TIMPANI-N marks the miss (one scan every 1 ms), or `done` marks it if it
   comes first; detection latency is not modelled. The report flags
   `THROTTLED` and `NOT_STARTED` are P2 and not built. TIMPANI-N reports
   DMISS once per workload when a task's count exceeds `max_dmiss` (D-27);
   for the CBS task this report is not modelled.
4. **ENQ_LAST** (see above). Which throttles depend on
   `TIMPANI_SCX_ENQ_LAST=1` (`bpf_needs_enq_last`), that a throttle at
   wake-up does not, that the option is not verified on a target, and that
   a lone CBS task over budget is throttled at most once per wake-up
   (issue #84).
5. **P-a** (DDR-008 D-04). A server that keeps its declaration gets the
   full budget at every activation and is never throttled, if every arrival
   keeps the MIT with `T_s <= MIT`, `D <= MIT`, the charged time per
   activation is at most `C`, Jobs do not block, and the worker sleeps
   before the next arrival. If it does not sleep in time, the next Job
   starts without activation on what is left of the window, and
   `BUDGET_EXCEED` can follow (in this one-task model only with
   `TIMPANI_SCX_ENQ_LAST=1`).
6. **Admission premises** (REQ-008 CBS-004, MOD-004, DDR-008 D-04, D-09).
   In P1 `timpani-o` admits an L2 task when `0 < runtime <= deadline <=
   period` (the period is the MIT, D-29), the per-CPU utilization bound
   holds and the CPU holds at most 16 L2 tasks; otherwise it rejects the
   workload. The deadline formula of CBS-004 and D-09 (3) is P2 and not
   built (D-26). The model checks the three contract premises above and
   none of the formula.
7. **Late promotion.** A promotion can come after the window end because
   the backup replenisher kicks the CPU only at its check at the window end
   or a retry (D-07: 1 ms; `src/replenisher.h` today: 1 ms for
   `REPLENISH_FAST_RETRIES` = 8 retries, then once per period) or because a
   TT task is active on the CPU: then `cbs_replenish_kick` sends no kick
   (`node_kick_held_back`), the replenisher retries every 1 ms, and the
   promotion comes at the first dispatch after the TT task sleeps. The
   check times and the promote time are inputs; the model shows what each
   check and promotion decides, not when it happens. When the task was
   throttled only after the window had ended, the page says that the
   lateness is not a promotion delay.
8. **TT: what is modelled.** One TT task on the CPU of the CBS task,
   released every period from the table (one slot per period). Its
   release and run times are inputs, and it blocks only in its wait call.
   The page says which parts are code called directly
   (`cbs_replenish_kick`, with `tt_active` restated from the order of the
   TT inputs), code restated (`bpf_*`:
   `tt_active`, preemption, dispatch held, slice cap, TT deadline miss;
   `node_*`: held-back kick, FaultMonitor report) and P2, not built
   (`derived_tt_slot_overrun`: slot end; `derived_tt_blocking_us`: `B_tt`). Not modelled: other CPUs, several TT
   tasks and the slots of other tasks in the node-wide hyperperiod table,
   Timer Master jitter and its effect on the CBS slice, the time
   synchronisation between nodes (timpani-n releases on `CLOCK_REALTIME`
   from the common epoch of the table and has no synchronisation code; the
   design relies on a `CLOCK_REALTIME` synchronised by PTP and a common
   `epoch_ns`, DDR-003 §6, DDR-001), a TT task that blocks inside a
   run, TT wake-ups that are not releases, a TT CPU that is not isolated,
   higher scheduling classes, the Phase 0 handover.
   8b. **Where TT timing comes from** (shown before statement 8): the
   table of timpani-o, the Timer Master release on `CLOCK_REALTIME`, the
   missing synchronisation code, one time axis in the model.
9. **TT priority.** A TT release preempts a running CBS task at once
   (`bpf_tt_preempt`); while the TT task is runnable, dispatch neither runs
   nor promotes a CBS task (`bpf_tt_holds_dispatch`). The CBS slice is
   capped at the next TT start (`slice_us`, REQ-008 CBS-002). That a lone
   CBS task whose slice ends keeps running in the default build, so the
   preemption is what stops it there, and that its `run_end` and `enqueue`
   follow the TT enqueue at the same time, is a reading of
   `kernel/sched/ext.c`, not verified on a target; the page says so here
   and in the captions that rest on it (the slice note on `run_start`, the
   preemption note on `tt_release`). The design requires that L2 leaves
   the L1 TT activation jitter statistically unchanged within a bound
   (REQ-008 TIM-007: p99.99 difference of 10 us or less as a candidate,
   checked by an A/B comparison) and promises the CBS task the admission
   term `B_tt` (DDR-008 D-09 (3)), which is P2 and not built in timpani-o.
10. **TT deadline miss and report.** The TT deadline is the release (slot
    start) plus `deadline_us`; it is judged only when the TT task returns to
    its wait call (`bpf_tt_dmiss`). FaultMonitor counts every miss and
    sends one report per workload when the count exceeds `max_dmiss`
    (`node_tt_dmiss_reported`); otherwise it logs. The report gate
    (`DmissReportGate`, DDR-008 D-27) is shared with the event-driven
    tasks of the same workload. Nothing in the scheduler changes after a
    miss. The design sketch (DDR-007 §4.4) judges in
    `stopping` from the last run start instead; the page shows the code.
11. **TT slot end is not enforced.** No code compares the slot end with a
    running TT task (only the Phase 0 table handover reads slot ends); a
    TT run past it (`derived_tt_slot_overrun`) delays the CBS task and can
    make its Job miss. The design asks for enforcement and a separate
    record (DDR-007 §4.3.1, P2) and keeps the CBS miss as a fact without
    blaming the CBS task (DDR-008 D-23, P2); the admission formula assumes
    TT stays in its declared range (D-09 assumption 1).

### Page parts for TT

- A TT lane above the Job lane when the scenario has a `tt` line: one bar
  per TT run, from `tt_run_start` to `tt_sleep` (open to the end of the
  axis if the scenario ends while it runs); a release marker at each
  `tt_release`; the slot `[t_rel, t_rel + wcet_us)` drawn as an outline and
  labelled as table data that nothing enforces; the TT deadline as a
  marker. A shaded band on the Job lane where `bpf_tt_holds_dispatch` is
  set.
- Markers and captions for `bpf_tt_preempt`, `bpf_tt_holds_dispatch`,
  `bpf_tt_dmiss`, `node_kick_held_back`, `node_tt_dmiss_reported`,
  `derived_tt_slot_overrun`, and for `kick` / `no_kick`. The caption of
  `derived_tt_slot_overrun` says "planned in the design (DDR-007 §4.3.1,
  P2), not implemented"; a `bpf_*` or `node_*` caption names the code it
  restates.
- The TT contract as a second row of the contract table (class `tt`,
  `period_us`, `wcet_us`, `deadline_us`, `max_dmiss`) and the
  `derived_tt_blocking_us` value next to the admission statement, labelled
  P2, not built.
- Catalogue terms in Korean (from `doc/design/kor`): TT 태스크, TT 슬롯,
  슬롯 시작, 슬롯 종료, TT 활성화 (release; never 릴리스), 선점 (preemption),
  양보 (yield), 블로킹 and 수용 판정의 블로킹 항 (`B_tt`), TT 점유,
  TT 초과 실행 (overrun), 마감 실패 (deadline miss), 백업 보충 (backup
  replenisher), 승격 (promotion), Gap 구간, 격리 CPU, hyperperiod (kept in
  English), 디스패치 대기(TT 우선) for `bpf_tt_holds_dispatch` (보류 stays
  for the held-back kick), 인계(handover) for the Phase 0 handover (DDR-011
  §5), 타이밍 준비 관문 for the timing-ready gate. CPU time is divided, never 공유: use 시간 분할 or 점유.
  Identifiers stay in English.

## Model limits

- One CBS task on one CPU, optionally with one TT task on the same CPU: no
  other tasks, no other CPUs. A wait between inputs (for example a late
  first run) stands for load the model does not have.
- TT: one TT task, so one slot per period at offsets `kP`; the node-wide
  hyperperiod (the LCM of the TT periods on all CPUs, DDR-011) may make
  the table longer, which changes no release time here. Several TT tasks,
  a table with slots of several tasks on this CPU, DM placement conflicts
  and other CPUs are not modelled. Release and run times are inputs; Timer
  Master jitter, the TT wake-up latency, the three clocks and the time
  synchronisation between nodes are not modelled. A TT run that reaches
  its next release (an overrun past the period) is a scenario error; in
  the code the wake is not lost (futex counter) and the next wait returns
  at once, which the model does not show. The Phase 0 handover (held TT
  tasks), `TIMPANI_SCX_ENQ_LAST` for a lone TT task, the TT slice
  (`SCX_SLICE_DFL`), the completion path's replacement (#59) and the
  release race (#60) are not modelled.
- TT behaviour of the code that the model leaves out (each would change
  the picture on a target):
  - A TT task that blocks inside a run (a mutex, I/O): `stopping` with
    `runnable == 0` calls `mark_tt_not_runnable` (`timpani.bpf.c`), so
    `tt_active` falls to 0, the CBS task can run inside the TT job, and no
    completion check happens for that block; the next wake-up is a TT
    enqueue again. In the model the TT task blocks only in its wait call
    (`tt_sleep`).
  - TT wake-ups that are not releases: the wait call of `libttsched`
    (`sample-apps/src/libttsched.c`) wakes every
    `TTSCHED_WAIT_RECHECK_NS` = 100 ms to recheck the publication (it
    matters only for periods above 100 ms), and a table publication can
    wake it without a release. Each such wake-up is a TT enqueue: it sets
    `tt_active` and preempts the CBS task until the TT task blocks again.
  - A late release by the Timer Master: `next_tt_start_map` still holds
    the slot start the Timer Master has not reached yet, now in the past,
    so a CBS run that starts between the slot start and the late release
    gets a slice of 1 us (`us_until_next_tt` returns 1). The model has no
    release jitter, so it never shows this.
  - A TT task whose assigned CPU is not an isolated CPU of the scheduler:
    the `enqueue` TT branch falls back to the global DSQ, with no
    preemption and no `tt_active`. The model assumes an isolated CPU for
    the TT task as for the replenisher's kick.
  - Higher scheduling classes: the `SCHED_FIFO` threads of timpani-n (the
    Timer Master, the Replenisher), `SCHED_DEADLINE` tasks and the fair
    server (`dl_server`) can preempt both the TT task and the CBS task
    (DDR-007 §4.3.1 item 5). The model has no other tasks of any class.
  - Two open issues: a leak of the TT runnable count (issue #86), which
    can keep `tt_active` at 1, and a TT job stalled behind a CBS task
    (issue #88, seen on a target).
- The CBS queues are per CPU: each isolated CPU has a ready queue
  `dsq_cbs(cpu)` and a throttled queue `dsq_throttled(cpu)`, and only that
  CPU consumes them (`l2_queue.h`, `timpani.bpf.c`, DDR-008 D-06), as in
  this one-CPU model. Not modelled: the order of several CBS tasks in one
  queue (insertion order in the code, not the activation-time order of
  D-08), the promotion
  scan limit of 16 entries (`PROMOTE_BUDGET`), and a CBS task that cannot
  use these queues (no server, its CPU is not isolated, or it may not run
  there), which goes to the global queue and runs without its budget.
- No kernel latency: wake-up, enqueue, dispatch and the context switch take
  no time unless the scenario puts time between them.
- The promote time is an input. The kick of the backup replenisher and the
  dispatch that runs the promotion scan are not modelled, so the model
  cannot say when a promotion happens, only what it does when it happens.
- Slice length is not modelled: the scenario ends every run (`run_end`)
  itself. In the kernel the slice is at most `remaining_us`, so a run
  normally ends at exhaustion. The runner does not check this: a `run_end`
  later than the budget allows models a slice that ended late, which
  `cbs_charge` charges in full while `remaining_us` saturates at 0.
- `budget_used_us` and `queue_key_ns` are updated by the header where it
  does so, but are not printed. DSQ membership is not modelled; the task
  place is a consistency check, not a DSQ. A task that is preempted with
  slice left and put back on its CPU's local DSQ without `enqueue` is not
  modelled: in the model every run after a `run_end` needs an `enqueue`.
- `cbs_enqueue_needs_resched` is not called: it depends on `SCX_ENQ_LAST`,
  which the model does not have. `cbs_replenish_kick` is called by
  `replenish_check` only; its kick is not applied (the promote time is an
  input) and the CPU is assumed to be an isolated CPU of this scheduler.
  `promote_stats_add` is not called. No fault event stream exists;
  `bpf_budget_exceed` and `bpf_tt_dmiss` only mark where `timpani.bpf.c`
  emits the fault.
- Model time is whole microseconds, so the sub-microsecond carry of
  `cbs_charge` is always 0.
- Event/Job layer: only accepted posts, `done` with outcome COMPLETED and
  misses are modelled. Built in the code but not modelled: rejected posts
  (`E_FULL` when 8 Jobs of the source are not done, `E_INACTIVE`,
  `E_INVAL`), REVOKED, DISCARDED, CANCELLED, ABANDONED, wait-call errors,
  the `mit_viol` counter, the `MIT_VIOLATION` report and the DMISS report
  of the CBS task. Not modelled: blocking inside a Job. P2 and not built:
  `MIT_RELATED`, `DETECTED_LATE`. Only a post wakes the worker here; in
  the code the wait call also wakes every 100 ms to look again
  (`EVT_WAIT_RECHECK_NS`, `libtimpani_evt.c`), which starts an execution
  interval without a Job. The deadline is detected at `t_dl` exactly (no
  detection latency); the race rule of D-20 rule 6 does not arise.
- `TIMPANI_SCX_ENQ_LAST`: a step with `bpf_needs_enq_last` shows the
  behaviour of a build with `TIMPANI_SCX_ENQ_LAST=1` (or of a CPU with
  another runnable task). The default-build path of that moment, an
  overrun with no throttle and no `BUDGET_EXCEED`, is never drawn, so every
  later step of such a scenario (promotion, `done` times) assumes
  `TIMPANI_SCX_ENQ_LAST=1`: `overrun_throttle`, `late_promote`,
  `arrival_during_job`.
- One Event source per scenario: the MIT check compares each post with the
  post before it (P1 has one Event source per L2 task, DDR-008 D-01
  item 5). The code keeps the previous arrival per source (`last_arr_ns`
  of its slot in `/timpani_evt`); several sources are not modelled.
- The contract values in the shipped scenarios are example values, not a
  deployed configuration. Every contract of a TT scenario passes the
  timpani-o utilization check and the FIFO admission formula of the design
  (P2) with `L_del_max` = 100 us and no other L2 task (worked out by hand;
  the tool checks neither). The CBS contracts of `tt_late_promote` and
  `tt_rule4_window_passes` have `deadline_us` above `period_us`: timpani-o
  takes the period as the MIT in P1 and would reject them.

## TT: code versus design

Where they differ, the model shows the code and the page states the
difference.

| Point | Code (what the model shows) | Design |
|---|---|---|
| TT active | runnable TT task: `tt_runnable_count`, `tt_active_until` as a flag (`timpani.bpf.c`) | same in DDR-008 D-07 ("not the slot interval in the schedule table"); the slot interval in DDR-007 §2.1 step C and REQ-008 CBS-002 (the TT Gap), under which the CBS task could run at the slot end while the TT task still runs (in `tt_overrun_job_miss` from 12000 us instead of 14500 us). The page states this row in "TT: code versus design" |
| TT deadline base and check | release target + `deadline_us`, judged at the completion signal in `fentry/futex_wake` (`tt_job_complete`) | DDR-007 §4.4 sketch: `activation_ns` (last run start) + deadline, judged in `ops.stopping()` |
| Slot end | written (`tt_table_map`, `current_slot_map`, `duration_ns`); read only by the Phase 0 table handover, to find the time of a table change; not enforced | enforcement and an overrun record planned (DDR-007 §4.3.1, P2, not built); TT_END in DDR-007 §4.3 and §5.3 is a sketch |
| CBS slice cap | `min(remaining_us, us_until_next_tt)`, at least 1 us (`running`) | same (DDR-007 §4.4, REQ-008 CBS-002) |
| Kick while TT active | none (`cbs_replenish_kick`), user space retries after 1 ms | same (D-07, LLD-008) |
| Kick flag | 0 (`timpani_replenish_kick`) | 0 in D-07; `SCX_KICK_IDLE` in DDR-007 §4.3 |
| TT miss report | count per task, report once per workload when count > `current_limit` (`fault_monitor.cpp`), through the `DmissReportGate` that the L2 path shares | same threshold (DDR-012 §4.3) and once per workload (DDR-008 D-27), counted only after a timing-ready gate (DDR-012 §4.2), which the code does not have |
| `B_tt` admission term | absent; timpani-o checks `U_tt + U_cbs + 0.02 <= 0.80` per CPU | `C_i + B_tt(k, D_i) + L_del_max + Σ(C_j + δ_ovr) <= D_i` (D-09 (3)); P2, not built (D-26) |
| CBS miss caused by TT | no L2 deadline in BPF; the DeadlineMonitor of TIMPANI-N marks the miss and TIMPANI-N counts it, with no cause | recorded, not attributed to the CBS task; cause policy P2 (D-23, DDR-012 §4.4) |
| CBS queues | one ready queue `dsq_cbs(cpu)` and one throttled queue `dsq_throttled(cpu)` per isolated CPU (`l2_queue.h`), in insertion order | per CPU (D-06); in P1 ordered by activation time (`vtime = t_act`, D-08), which is not built: the code uses insertion order |

## Scenarios

Example contract: C = 2000 us, T = 20000 us, D = 5000 us, MIT = T, unless
the table says otherwise. Example TT task (`brake`, DDR-007 §5): period
10000 us, wcet 2000 us, deadline 5000 us, `max_dmiss` 0, released at 0,
10000, 20000, ..., unless the table says otherwise. The first eight
scenarios have no TT task.

The column Case names the common case of the
[run guide](../../../doc/docs/run-guide-008-event-driven.md) (its case
table) whose rule the
scenario shows, or `-` when none applies. The model shows the rules of the
case, never what a device reports for it.

| Scenario | Case | Shows |
|---|---|---|
| `normal` | `EVT-NORMAL` | one Job per period inside budget and deadline; a preemption inside a Job; each activation is at or after the window end, so it refills |
| `overrun_throttle` | `EVT-DMISS` | a Job needs 3000 us: throttled when its budget is used up (`BUDGET_EXCEED`, needs `TIMPANI_SCX_ENQ_LAST=1` when alone), its deadline passes while throttled (miss at 5000 us), promoted at the window end, late completion |
| `late_promote` | `EVT-DMISS` | as `overrun_throttle`, with a second Event at 4000 us (MIT violation) that stays queued behind the throttled Job (REQ-008 R2), a re-enqueue while throttled (no new episode, no new fault), two misses (Job 1 `THROTTLED`; Job 2 `THROTTLED` and `NOT_STARTED`), an early promote attempt, a promotion 300 us after the window end, and Job 2 started at Job 1's `done` (R3); both done late, and the budget used up exactly before the sleep starts no new throttle |
| `early_arrival_carryover` | `EVT-MIT` | an Event arrives inside the current window: the activation keeps the 500 us left (`CARRYOVER`) and the Job finishes on it; both later arrivals violate the MIT and the rules are unchanged by it |
| `mit_violation` | `EVT-MIT` | DDR-008 D-04 worked example, first part (T_s = MIT = 18000, C = 2000). The example states no D, only response times of 5 ms; D = 5000 is chosen so that those response times equal D. Job 2 arrives 15000 us after Job 1 (MIT violation), keeps the empty budget, is throttled at wake-up until the window end, promoted at 18000, runs 18000-20000 and is done exactly at its deadline: no miss (REQ-008 §2.3, `t_end <= t_dl`) |
| `mit_conforming_carryover` | `EVT-MIT` | the whole worked example (same D as `mit_violation`): Job 3 arrives at 33000, 18000 us after Job 2 (MIT kept), but inside the window opened by the promotion; `CARRYOVER` with no budget, throttled until 36000, done exactly at its deadline 38000 (no miss) |
| `activation_tolerance` | - | `CBS_ACT_TOL_US`: an activation 40 us before the window end (the previous one was 40 us late) is a refill; an activation 51 us before the window end is a carry-over, although every arrival keeps the MIT; an activation exactly 50 us before the window end is a refill (the tolerance is included) |
| `arrival_during_job` | `EVT-DMISS` | D = MIT = 20000, two parts. Part 1: Event 2 arrives while Job 1 still runs; with D <= MIT and the MIT kept it arrives at or after Job 1's deadline, so Job 1 misses unless it is done exactly at its deadline (here it misses; REQ-008 §2.4: R2 indicates an MIT violation or an overrun of the preceding Job). Job 2 starts at Job 1's `done` without an activation, runs on the 200 us left of a window that has already ended, is throttled (`BUDGET_EXCEED`), promoted at once and is done on time; two Jobs in one execution interval. Part 2, the D-04 (P-a) boundary itself: Job 3 is done exactly at its deadline, Event 4 arrives at that moment before the worker sleeps, Job 4 starts at the post on the 300 us left of the window, `BUDGET_EXCEED` and an immediate promotion follow, and no Job misses |
| `tt_alone` | - | the TT task on its own (`max_dmiss` 1; the CBS server is declared and receives no Event): five releases. Run 1 ends inside its slot; run 2 ends after its slot end but before its deadline (`derived_tt_slot_overrun` only: no code checks the slot); run 3 ends 500 us after its deadline (`bpf_tt_dmiss`, count 1, within the limit: logged only); run 4 ends 1000 us late (count 2 > 1: `node_tt_dmiss_reported`); run 5 ends 200 us late (count 3, no second report for the workload). Nothing in the scheduler changes after a miss |
| `tt_preempts_job` | `EVT-NORMAL` | part 1: Job 1 starts at 9000 us with its slice capped at the release at 10000 us (`slice_us` 1000); the release preempts it (`bpf_tt_preempt`), it waits in the ready queue of its CPU while the TT task runs (`bpf_tt_holds_dispatch`), resumes at 12000 us and is done at 13000 us: response 4000 us = 2000 us own run + 2000 us TT, inside D = 5000 (admission term `B_tt` = 2000). Part 2: Event 2 arrives at 30500 us while the TT task runs; the activation refills, the task waits until the TT task sleeps at 32000 us and is done at 33500 us |
| `tt_overrun_job_miss` | `EVT-DMISS` | as part 1 of `tt_preempts_job`, but the TT run lasts until 14500 us, past its slot end 12000 us (`derived_tt_slot_overrun`) and before its own deadline 15000 us (no TT miss). Job 1's deadline 14000 us passes while the task waits for TT (miss with `bpf_tt_holds_dispatch`, not `THROTTLED`); done late at 15500 us. The miss is counted without a cause: finding the cause is P2 (D-23), and the design does not blame the CBS task for it |
| `tt_late_promote` | `EVT-OVERRUN` | C = 2000, T = 13000 (chosen so that the window ends inside a TT run), D = 15000, MIT = 20000. Job 1 needs 2500 us (more than C). Its run from 8000 us is preempted by the release at 10000 us exactly when the budget is used up: the throttle at the enqueue reports `BUDGET_EXCEED` without needing `TIMPANI_SCX_ENQ_LAST` (the TT task is on the CPU). The window ends at 21000 us during the TT run 20000-21500: the replenisher's check at the window end sends no kick (`node_kick_held_back`); the promotion comes at the TT task's sleep, 500 us after the window end (`late_us` 500 = TT time after the window end); the retry 1 ms later finds nothing to do. Job 1 is done on time at 22000 us |
| `tt_rule4_window_passes` | - | header rule 4 with TT as the reason the server waited: TT wcet 4000 us (deadline 5000), CBS C = 1500, T = 4000, D = 6000, MIT = 10000 (`B_tt` = 4000; 1500 + 4000 + 100 <= 6000). Job 1 runs 9000-10000 us, is preempted with 500 us left and waits for the TT run 10000-14000. Its window ends at 13000 us while it waits: the replenisher's check there sends no kick and is not held back (the server is not throttled), and nothing refills it. It resumes at 14000 us on the 500 us left (window end in the past) and is done at 14500 us, on time |

## Build and run

The runner and its tests build with the other host tests of timpani-n (a
C++17 compiler and GoogleTest; no BPF toolchain). From the repository
root:

    cmake -S timpani-n/tests -B build-tests
    cmake --build build-tests
    ctest --test-dir build-tests --output-on-failure

`timpani-n/tests/CMakeLists.txt` adds this directory with
`add_subdirectory(explain)`. The targets and tests are in
`timpani-n/tests/explain/CMakeLists.txt`:

| Name | Kind | What it does |
|---|---|---|
| `test_explain_engine` | executable, test `ExplainEngineTest` | the GoogleTest binary of all `test_explain_*.cpp` files |
| `explain_runner` | executable | reads one `.scn` file and prints JSON Lines |
| `ExplainScenario.<name>` | test, one per `scenarios/<name>.scn` | runs `explain_runner` on the scenario and compares its output with `<name>.golden` (`cmake -E compare_files`); on a mismatch it prints the first differing line of both files |
| `ExplainRunner.missing_file`, `ExplainRunner.bad_line` | tests | the exit status and the error line of a missing file and of a bad line |

Configuring stops when a `.scn` file has no `.golden`. Both executables
are built into `build-tests/explain/`. To run only the explain tests:

    ctest --test-dir build-tests -R Explain --output-on-failure

Run one scenario by hand:

    build-tests/explain/explain_runner timpani-n/tests/explain/scenarios/normal.scn

Draw it with `scripts/target-verify/explain_view.py` (Python 3.9 or later,
standard library only; see `--help` there for its options), reading the
saved runner output:

    build-tests/explain/explain_runner timpani-n/tests/explain/scenarios/normal.scn > normal.jsonl
    python3 scripts/target-verify/explain_view.py --steps normal.jsonl --out explain.html

The runner never prints a header line. `explain_view.py` puts a
`timpani-rec/1` header (src `MODEL`) in front of each file; a file that
already starts with a header is used as it is, and a header with src
`MEASURED` is refused. The golden files can be drawn directly in the same
way (`--steps timpani-n/tests/explain/scenarios/*.golden`).
