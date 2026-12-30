<!--
SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
SPDX-License-Identifier: MIT
-->

# Target verification tools

Tools and rules for verifying TIMPANI on a target machine (x86 RT Linux, Raspberry Pi 5).

**State (2026-12-30).** This branch (`chore/59-verify-tools`) is for the verification of
feature 013 (issue #59). The runner pins `0b50297` as the source under test (section 9.3), a merge
for verification only (branch `verify/59-dm-lock`): the head `a0e6e8d` of PR #127 (the Deadline Miss
Monitor merged with `develop_1.0` at `98a2a98`) plus the memory lock of PR #128. The branch holds the tools of two earlier orders: series D (section 18; run on source
`4ae62c2`) and the cases `E-cpuset`, `E-olost` and the tool `svc_check.py` (sections 15 to 17; run
on source `44ef9fe`), each on the three devices on 2026-12-28 or 2026-12-29. timpani-n, `evttask`
and the two SOME/IP examples lock their memory with `mlockall` at start. Device `b1` is expected on kernel
`6.12.115-rt-timpani-rpi5`. The host unit tests of the tools (`scripts/tests`) run on macOS. Not
yet run on a target against `0b50297`. Section 14 lists what the commit names in this file mean.

The person who writes a verification request usually cannot see the target, and the person who
runs it did not write the code. Each side then fills gaps with its own reading, and the results
cannot be compared or reproduced. The rules below remove those gaps:

- the **request** fixes the environment, and the operator does not choose it;
- the **tools** record what was really used, and compute the numbers in one way.

| File | What it does | Changes the machine |
|:--|:--|:--|
| `env_report.sh` | Writes one text report of the environment: kernel, CPU isolation, cgroups, IRQ affinity, the running processes with their threads, the source commit, build options, file hashes | No. It writes only its report file |
| `gpdata_stats.py` | Computes the statistics of one timpani-n trace file (`<node>.gpdata`) | No |
| `timpani_log_stats.py` | Counts the fixed lines of one timpani-n log and reads its last line with the counters of the backup replenishment | No |
| `scx_watch.py` | Records the state of sched_ext once per second during a run, so that a lost scheduler is seen | No. It writes only its record file |
| `recovery_stop.py` | Sends one recovery STOP for a workload to timpani-o, in place of Pullpiri | **Yes**: timpani-o removes the workload from the node. Use it only where a request says so |
| `load_check.py` | Starts one timpani-n alone for a short time, stops it and keeps the record: does the kernel accept the BPF programs, does the backup replenisher start, does the scheduler attach and detach cleanly | **Yes**, while it runs: timpani-n attaches its BPF scheduler. Use it only where a request says so |
| `app_log_stats.py` | Computes the frame statistics of the stamped logs of the two example applications | No |
| `o_log_stats.py` | Counts the fixed lines of one timpani-o log: placement, node connection, tables, faults | No |
| `gpdata_events.py` | Lists the single events of a trace file behind the short TT and CBS spacings | No |
| `irq_delta.py` | Computes the interrupts and softirqs on the task CPUs between two snapshots | No |
| `kmsg_delta.py` | Finds the new sched_ext kernel log lines and event counters between environment reports | No |
| `clock_sampler.py` | Records realtime minus monotonic, the CPU frequency and the temperature once per second | No. It writes only its record file |
| `fault_sink.py` | Answers and records the faults that timpani-o forwards, in place of Pullpiri | No. It listens on one local port |
| `mask_out.py` | Makes a masked copy of the results of one device for a public place | No. It writes only the new directory |
| `r_case.py` | Runner: one run of one case (bundle B, or an old bundle R case), from the checks to the statistics | **Yes**: cgroup, scheduler, processes. Use it only where a request says so |
| `r_series.py` | Runner: the four bundle B runs (or with `--series E` the five series E runs, section 10) of one device in a fixed order, with the stop rules (`--series D`: section 15) | **Yes**, through `r_case.py` |
| `r_summary.py` | Runner: one row per run with the checks | No |
| `evt_stats.py` | Series E: reads the evttask summary line, the Event lines of timpani-n and timpani-o, the fault sink record and the slot counters of one run (`evt_log_parse.py`, `evt_slot.py` are its modules) | No |
| `p_reject.py` | P1: starts timpani-o and sends the reject workloads one after the other; one line per file with the sender status and the reason code (section 12) | **Yes**: it starts timpani-o. Use it only where a request says so |
| `p_rt_syscalls.py` | P1: counts every system call of `tt_task` and `cbs_task` with strace for 10 s and judges the output and network calls; keeps the strace outputs (section 13.1) | **Yes**: strace attaches to the two threads. Use it only where a request says so |
| `svc_check.py` | Runs timpani-n under a runtime copy of its systemd unit with a timpani-o of its own and watches memory and tasks against the limits of the unit (section 17; `svc_unit.py` and `svc_precheck.py` are its modules) | **Yes**: a runtime unit, `/opt/t26svc`, scheduler, processes. Use it only where a request says so |

The tools need `bash`, the usual Linux tools (`ps`, `ss`, `find`, `awk`, `git`, `dmesg`) and
Python 3.9 or later. `recovery_stop.py` and `fault_sink.py` also need the Python environment of
`scripts/mock_pullpiri.py` (`scripts/requirements.txt`). They install nothing.
The `r_*.py` files other than `r_case.py`, `r_series.py` and `r_summary.py` are modules of the
runner, and `r_data/` holds its node and workload files.

---

## 1. Rules

### 1.1 The request fixes the environment

A verification request states every item of this table. The operator uses the stated value.

| Item | The request states |
|:--|:--|
| Target | The machine and its kernel release (`uname -r`) |
| Source | The full commit hash of every tree that is built (baseline, change) |
| Build | The full `cmake` command line of timpani-n, timpani-o and the example, with the value of `TIMPANI_SCX_API` |
| Node configuration | The file given to `timpani-o -c`, with `available_cpus` of the node |
| Names | The node name of timpani-n, the key in the node configuration and the `node_id` of the workload. The three are equal |
| CPU layout | Which CPUs are isolated, and on which CPU each task is expected |
| Process placement | In which cgroup each process is started, and with which command |
| Run cases | The command line of every process, per case |
| Order | The start order, the stop order and the signal that stops each process |
| State before a run | Which processes are stopped and which files are removed before every run |
| Length | The run time, the time dropped at the start, the number of repetitions |
| Numbers | Which tool and which log line produce each reported number |

If the request does not state an item, or the stated value cannot be used on the machine:
**stop and ask.** Do not choose a value, and do not continue with "the way we usually do it".
A question costs an hour. A run in an unknown environment costs the whole series.

The same holds when the environment report shows a value that differs from the request, for
example another kernel release, another commit or another CPU list.

### 1.2 Do not change the machine

During a verification the operator does **not**, unless the request gives the exact command:

- create, change or remove a cgroup, or move a process or a thread between cgroups or CPUs;
- change a kernel setting (`sysctl`, files under `/proc/sys` or `/sys`), the CPU governor or an
  IRQ affinity;
- install or remove a package;
- change the source, the build options or the commit between the runs of one series.

If one of these is needed to make a run possible, stop and ask.

### 1.3 One series, one environment

- All runs that are compared with each other use the same binaries, apart from the one binary
  under test. The report shows it with the file hashes (`env_report.sh -f`).
- The baseline commit and the commit under test do not change within a series. If a new commit
  must be tested, a new series starts, and its baseline is measured again.
- Every run starts from the same state. The processes of the previous run are stopped and
  started again; nothing is carried over from one run to the next.
- A value from one series is not placed next to a value from another series in one table.

### 1.4 Record every run

For every run case, keep in one directory:

1. `env_before.txt`: the environment report before the processes are started;
2. `env_running.txt`: the environment report while all processes are running;
3. the complete, unfiltered log of every process;
4. the trace file `<node>.gpdata`, if the request asks for it;
5. `commands.txt`: every command that was typed, in order, with the time.

Name the directory `<machine>_<commit, 7 characters>_<case>_<repetition>`, for example
`rpi5-ubuntu_7019a7c_normal_1`.

### 1.5 Report numbers with their source

- A number in the report comes from a tool of this directory or from a command that the request
  gives. The report names the input file.
- If another script is needed, attach the script. A number without its script is not used.
- "Could not check" with the reason is a valid answer. A guess is marked as a guess.
- A result that differs from the expectation is reported as it is. Do not repeat a run until it
  fits, and do not drop a run without stating which and why.

### 1.6 Deviations

Every difference between the request and what was done is listed at the top of the report, even
if it looks harmless: another directory, another order, an extra process, a restarted run.

---

## 2. `env_report.sh`

```bash
sudo env "PATH=$PATH" scripts/target-verify/env_report.sh -b timpani-n/build -b timpani-o/build -b examples/someip/build -c timpani-o/examples/node_configurations.yaml -c scripts/mock_pullpiri.yaml -f timpani-n/build/timpani-n -f timpani-o/build/timpani-o -f examples/someip/build/radar_based_fcw/fcw_consumer -f examples/someip/build/radar_based_fcw/mock_radar_producer -f scripts/mock_pullpiri.py -v .venv -o env_before.txt
```

- Run it from the root of the source tree that was built, or give that tree with `-r`.
- `-b` build directory, `-c` text file whose content is recorded, `-f` file whose sha256 is
  recorded. Each can be repeated. The paths in the command above are sample values, and the
  script has no default for them: give the files that are really used in the run, and every
  workload file.
- `-b` records the options of `CMakeCache.txt` that change the behaviour (`CMAKE_BUILD_TYPE`,
  `CONFIG_TRACE_BPF`, `CONFIG_TRACE_BPF_EVENT`, `TIMPANI_SCX_API`, `TIMPANI_SCX_ENQ_LAST`,
  `TIMPANI_KERNEL_BTF_FILE`, `BUILD_TESTS`). It does not record the `cmake` command line; that comes from the request.
- `-o` must name a new file. The script does not overwrite a report.
- `-k` skips the line `kernel_clock` of the section `time` (it prints
  `kernel_clock: (skipped, -k)`), so `clock_sampler.py --once` is not started. The case runner
  passes it for the bundle B cases.
- Use `sudo`: the program path and the working directory of timpani-n (a root process) are not
  readable otherwise, and the list of listening ports shows no process. Under `sudo`, the
  script runs `git` and the Python of `-v` as the user who called `sudo`, not as root.
- Keep `env "PATH=$PATH"` after `sudo`. `sudo` alone replaces the search path, and the section
  `toolchain` could then show another `clang` or `bpftool` than the one that built the binaries.
  The line `path` of that section shows which directories were searched.
- Run it a second time, with the same options and another `-o`, while all processes are running.
  The section `processes` then lists, for timpani-n, timpani-o, `fcw_consumer`,
  `mock_radar_producer` and `mock_pullpiri.py`: the command line, the cgroup, the variables
  `LD_LIBRARY_PATH`, `PYTHONPATH` and `VIRTUAL_ENV`, and for every thread its scheduling policy,
  the CPUs it may use and the CPU it last ran on (`psr`). Name any other process of the run,
  for example a script that stamps log lines, with `-p`.
- A value that cannot be read is printed as `(not available)`. That is a result; do not fill it in
  by hand.
- The report contains the host name, the user name, paths (which can hold the user name), the
  command line of every inspected process and the first 200 lines of every `-c` file. Read it
  before it is posted to a public place.

What to look at first in a report:

| Line | Why |
|:--|:--|
| `cgroup_isolated` | The CPUs that timpani-n treats as isolated |
| `file contents`, `available_cpus` | The CPUs that timpani-o may assign. They must be among the CPUs of the line above. Outside the Phase 0 path, nothing rejects a list that is not |
| `file contents`, key under `nodes:` | It must be the node name of timpani-n. If the name is not a key of the loaded file, timpani-o gives no error and uses CPUs 0 to 3 |
| `threads on the isolated cpus` | Threads that are not registered tasks but run on the CPU of a task disturb the measurement |
| `bpf_stats_enabled` | `1` adds cost to every BPF program and changes the timing |
| `sched_ext_state`, `sched_ext_ops` | `enabled` and `timpani` while the scheduler of timpani-n is attached. `sched_ext_ops` is `(not available: ...)` when none is attached |
| `sched_ext_events` | Counters of the attached scheduler. Only kernels that have the file show them (6.18 does, 6.12 does not). `SCX_EV_ENQ_SKIP_MIGRATION_DISABLED` counts tasks that the kernel queued without asking the scheduler |
| section `kernel log` | The `sched_ext` lines of `dmesg`: when a scheduler was enabled and disabled, and why. A scheduler that the kernel ends, for example with `runnable task stall`, shows only here |
| section `time` | `timedatectl show`, `timedatectl timesync-status`, `chronyc -n tracking`, the kernel clock state (`clock_sampler.py --once`, not with `-k`), `scaling_cur_freq` per CPU and the temperature of the zones of type `cpu-thermal` or `x86_pkg_temp` (other zones are listed, not read). The TT timer sleeps on `CLOCK_REALTIME`, so a clock step moves TT releases |
| `modified_tracked_files` | The build is not the stated commit if this is not `(none)` |

Tests: `python -m pytest scripts/tests/test_env_report.py` from the TIMPANI root (needs `pytest`).
The tests give the script a copy of `/proc` and `/sys`, and scripts in place of `ps` and `ss`. So
they do not cover the real output of `ps` and `ss` on a target.

---

## 3. `gpdata_stats.py`

timpani-n writes the trace when it is built with `-DCONFIG_TRACE_BPF_EVENT=ON` and started with
`-g`. The file `<node>.gpdata` is created in the directory where timpani-n was started, at the
first recorded event. An older file of the same name is replaced at that moment, but a run that
records no event leaves it in place. So move the file away after every run, and check
`lines_total` of the new one.

```bash
python3 scripts/target-verify/gpdata_stats.py <node>.gpdata --discard-s 10
```

| Option | Default | Meaning |
|:--|:--|:--|
| `--tt` | `tt_task` | Name of the TT task |
| `--cbs` | `cbs_task` | Name of the CBS task |
| `--window-us` | `20000` | CBS window (the `period` of the CBS task). The default is the old period. The runner workload `r_data/wl_both.yaml` now has 18000, so give `--window-us 18000` for a trace of it |
| `--tol-us` | `50` | Threshold of the `below` count. The default is the value of `CBS_ACT_TOL_US` |
| `--discard-s` | `0` | Seconds dropped after the earliest wakeup of the file (of any task) |
| `--from-us`, `--to-us` | none | Keep only wakeups in [from, to), on the time scale of the file (epoch microseconds). The lower bound is the later of `--from-us` and the end of the dropped seconds |

All times are microseconds. Percentiles use the nearest-rank method.

| Output line | Meaning |
|:--|:--|
| `lines_total`, `lines_skipped` | Lines of the file, and lines that are not a valid trace line |
| `cpu <task> C<n>=<count>` | On which CPUs the task really ran (number of execution segments, after the dropped seconds) |
| `activations <task> count= split=` | Wakeups of the task; `split` counts the wakeups after which the task was preempted at least once |
| `spacing <task> ... below_<limit>=` | Time between consecutive wakeups; `below` counts the spacings shorter than window minus threshold |
| `wake_latency <task>` | Time from the wakeup to the first execution |
| `run_time <task>` | Execution time per wakeup |
| `chain <tt>-><cbs>` | For every wakeup of the CBS task, the time since the latest wakeup of the TT task. A CBS wakeup before the first TT wakeup is not counted |

Limits of the trace, to keep in mind when reading the numbers:

- The times are rounded up to 1 µs, and the wakeup time is the `sched_waking` tracepoint.
- The CPU of a line is the CPU on which the segment ended.
- When the ring buffer of timpani-n is full, events are dropped without a mark. Compare
  `lines_total` between runs of the same length.
- `below` is a count of wakeup spacings. It is not the decision of the scheduler: the scheduler
  compares each activation with the end of the window that it last started, and the trace does
  not record that.
- `chain` pairs wakeups by time only. It is the delay from producer to consumer only if every
  wakeup of the CBS task is caused by an event that the TT task sent after its latest wakeup,
  and only while that delay is shorter than the period of the TT task.
- A task name with a space breaks the line format. Such lines are counted in `lines_skipped`.

Tests: `python -m pytest scripts/tests/test_gpdata_stats.py` from the TIMPANI root (needs
`pytest`).

---

## 4. `timpani_log_stats.py`

```bash
python3 scripts/target-verify/timpani_log_stats.py <timpani-n log> [--window START END]
```

The log is the complete output of timpani-n, standard output and standard error in one file
(`> n.log 2>&1`). The tool prints one fact per line and judges nothing. It needs only the Python standard library
and no other file of this directory.

| Output line | Meaning |
|:--|:--|
| `bpf_isolated_mask` | The isolated CPUs that timpani-n found, as a bit mask |
| `bpf_load_failed` | `1` if the BPF programs were not loaded (this includes a program that the verifier rejects) |
| `replenisher_started` | `1` if the backup replenisher started. It starts only after the kick program ran once on this kernel |
| `replenisher_probe_failed`, `replenisher_start_failed`, `replenisher_not_running`, `replenisher_fifo_not_applied` | Count of the matching failure line |
| `tt_tasks_registered`, `cbs_tasks_registered` | Registration lines. A table that is applied twice counts twice |
| `l2_not_bound_lines` | Lines `[main] L2 task not bound: ` over the whole log: timpani-n found the thread of an L2 task, but the thread may not run on the CPU of the table, so the task was not bound. One line per task and cause. 0 for a source without the check |
| `late_binding_found_lines` | Lines `[main] Late binding: found ` over the whole log: how often timpani-n applied the stored table again |
| `cbs_task <name> cpu= budget_us= period_us=` | One line per CBS task, without repeats |
| `cbs_budget_us_last`, `cbs_period_us_last` | Budget and period of the last CBS registration line. `n/a` without one |
| `replenisher_watches_last` | CBS servers that the replenisher watches after the last table |
| `faults_forwarded`, `faults_forwarded_without_dmiss` | Faults sent to timpani-o. A `BUDGET_EXCEED` has `dmiss_count=0`, so the second line counts it; the log does not name the fault type. Only lines that also carry `dmiss_count=` are counted |
| `tt_dmiss_not_reported` | Lines `[FaultMonitor] Dmiss not reported: `: TT misses over the limit whose workload was already reported. Not part of the two window keys below. 0 for a source before PR #121 |
| `fault_reports_not_sent` | Lines `[main] Fault report not sent: `, every fault type. 0 for a source before PR #121 |
| `fault_lines` | Lines with `Fault threshold exceeded!`, also a line that was cut before `dmiss_count=`. A value above `faults_forwarded` shows such a cut line |
| `tt_dmiss_within_limit`, `tt_dmiss_no_limit`, `tt_dmiss_threshold` | The three DMISS lines of FaultMonitor (`Dmiss within limit:`, `Dmiss (no limit configured):`, `Threshold exceeded:`), counted over the whole log. After a `Threshold exceeded` whose report was sent, a workload prints none of the three until its state is cleared (from PR #121 on it prints `Dmiss not reported:` instead); after one that was not sent the next miss prints `Threshold exceeded` again |
| `tt_dmiss_lines_in_window`, `tt_dmiss_threshold_before_window` | Only with `--window START END` (unix seconds), otherwise `n/a`. The first counts the three DMISS lines stamped in [START, END], both ends included; the second counts the `Threshold exceeded` lines stamped before START and not before the last `Received table` line stamped before START (a table apply clears the DMISS state of FaultMonitor, so an earlier crossing hides nothing in the window). The stamp is the one the runner writes in front of each line (section 8); lines without it are not used. A window that is not two numbers with START <= END is a usage error (exit status 2) |
| `tt_final_lines`, `tt_released`, `tt_on_time`, `tt_late`, `tt_expired`, `tt_unjudged`, `tt_closed_by_update`, `tt_unbound` | Deadline Miss Monitor (feature 013): the number of `TT final counters:` lines (one per task, printed at stop) and the sums of their counters. The sums are `-` without such a line |
| `tt_missed`, `tt_open` | `tt_late` + `tt_expired`; `tt_released` minus every other counter, so the releases without a verdict at the stop. `-` without a final line |
| `tt_scans`, `tt_scan_overrun` | Scans of the monitor and scans that came late, from the line `TT monitor:`. `-` without it |
| `tt_counter_lines` | Lines `TT counters:` printed during the run (at most one per second and task) |
| `memory_locked` | Number of lines `memory locked: mlockall(`: 1 in a normal run, 0 if timpani-n did not lock its memory |
| `tt_dmiss_first_unix`, `tt_dmiss_threshold_first_unix` | The runner's stamp of the first of the three DMISS lines, and of the first `Threshold exceeded` line, over the whole log (no `--window` needed). `n/a` without a stamped line |
| `kick_runs_failed_last`, `slowed_down_last` | The count of the last matching message, `-` if there is none |
| `stats_<key>` | Every value of the last line `Backup replenisher stats:`. `stats_final=1` only if it is the line printed at shutdown |
| `late_within_100us_pct`, `late_within_1000us_pct` | Share of the refills at a window end that came at most 100 µs and 1,000 µs after that end: `late_le_100us` and `late_le_1000us` over `refills`. `-` without a refill or without that key |

The keys of the stats line, as timpani-n prints them:

| Key | Meaning |
|:--|:--|
| `running` | `1` if the replenisher thread was started, `0` if timpani-n runs without it. With `0` the next four counters stay 0 |
| `runs`, `kicks`, `failed` | Runs of the kick program, runs that asked a CPU to reschedule, runs that failed |
| `slowed_down` | Times a server was put on one check per period because fast retries brought nothing |
| `wake_late_max_us` | Largest lateness of the replenisher thread against the time it asked for |
| `promotions`, `refills` | Tasks moved from the throttled to the ready queue, and how many of them got their budget refilled at a window end |
| `late_avg_us`, `late_max_us` | Time from the window end to the promotion, over the refills. It contains everything that kept the CPU from scheduling: a TT slot, a task with slice left, a late kick. `late_max_us` can miss a value when two CPUs promote at the same moment |
| `late_le_<n>us` | Refills that came at most n µs after the window end. Each key includes the smaller limits, so the values never fall from left to right, and `late_le_5000us` + `late_gt_5000us` = `refills`. timpani-n copies the counters while the scheduler keeps counting, so in a line printed during a run the sum can differ from `refills` by the promotions of that moment |
| `late_gt_<n>us` | Refills that came later than n µs |
| `promote_stats=unreadable` | In place of the keys from `promotions` on, when timpani-n could not read the counters of the scheduler. The counters are then not known; they are not 0 |

Tests: `python -m pytest scripts/tests/test_timpani_log_stats.py` from the TIMPANI root.

---

## 5. `scx_watch.py`

```bash
python3 scripts/target-verify/scx_watch.py --out scx.txt
```

Start it before timpani-n and stop it with `SIGINT` (or `SIGTERM`) after timpani-n has stopped.
It reads `/sys/kernel/sched_ext/state`, `root/ops`, `enable_seq` and `nr_rejected` once per
second and writes a line at the start, at every change, every 10 s and at the end, then a
`summary` line. It takes one more sample when it is told to stop, so a change just before the
stop is in the record. `--out` must name a new file.

A normal run of timpani-n shows `disabled` to `enabled` with `ops=timpani` at its start, and
back to `disabled` at its end. A sample can also catch the kernel on the way (`enabling`,
`disabling`), which adds a `change` line. A change to `disabled` while timpani-n is still running
means that the kernel ended the scheduler; the reason is in the section `kernel log` of the
environment report. That section lists the lines of the whole boot, so compare it with the
report taken before the run to find the lines of this run.

Tests: `python -m pytest scripts/tests/test_scx_watch.py` from the TIMPANI root. The loop is
tested with a scripted reader and clock, and the files with a copy of `/sys`, so the real files
of a kernel are not covered.

---

## 6. `recovery_stop.py`

```bash
.venv/bin/python scripts/target-verify/recovery_stop.py --workload-id verify_wl_cbs
```

Run it with the Python of the environment that runs `scripts/mock_pullpiri.py` (above: `.venv`
in the TIMPANI root). Without the gRPC package it prints an error line and sends nothing.

Sends one `EnforceRecoveryPolicy` request with `RECOVERY_STOP` to timpani-o (`--host`, default
`localhost`; `--port`, default 50052, the port of option `-s` of timpani-o) and prints the
time it was sent and the status of the answer. timpani-o then removes the workload and tells
the nodes to stop it. Use it only in a run case whose request names it.

Tests: `python -m pytest scripts/tests/test_recovery_stop.py` from the TIMPANI root. The request
and the handling of the answer are tested with a stand-in for the gRPC stub; no request was
sent to a timpani-o.

---

## 7. `load_check.py`

```bash
sudo env "PATH=$PATH" python3 scripts/target-verify/load_check.py --build <timpani-n build> --repo <source tree> --out <new directory>
```

Starts the `timpani-n` of the build alone, waits `--run-s` (default 30), stops it with `SIGINT`
and waits until it has ended (`--stop-wait-s`, default 120; timpani-n needs up to about 30 s,
because it finishes a reconnect wait first). No timpani-o, no example and no workload is
needed: timpani-n is started as `timpani-n -n t26s2 -p 50069 127.0.0.1`, a local port where
nothing listens, so it receives no table and registers no task.

**The tool changes the machine while it runs.** timpani-n attaches its BPF scheduler and, as
always without a table, runs one `SCHED_FIFO` 99 thread (the idle poll of its TimerMaster) that
wakes every millisecond. Do not run it while a measurement runs on the same machine. It creates
no cgroup: timpani-n itself needs an isolated CPU partition that exists already, and ends with
`No isolated CPUs detected` without one.

It starts nothing (`result=not_started`, exit status 3) unless `/sys/kernel/sched_ext/state`
reads `disabled`, no process named `timpani-n` runs, nothing accepts a connection on the port,
and `scx_watch.py` has written its first sample.

Once timpani-n is started the tool always tries to stop it, also when one of its steps fails
or when the tool itself gets `SIGINT`, `SIGTERM` or `SIGHUP`. It sends `SIGINT` once and never
another signal. A timpani-n that does not end is left running and reported
(`timpani_n_left_running=1`, exit status 4). The other tools it calls are given up after 120 s.

| `result` | Exit status | Meaning |
|:--|:--|:--|
| `completed` | 0 | timpani-n ran `--run-s` and ended after `SIGINT` |
| `exited_early` | 0 | timpani-n ended by itself with an exit status, for example because the BPF programs were not loaded. That is a result of the check |
| `crashed` | 1 | timpani-n was ended by a signal that this tool did not send |
| `interrupted`, `error` | 1 | The tool got a signal, or one of its steps failed. timpani-n was asked to stop |
| `not_started` | 3 | Nothing was started; `reason=` says why |
| `still_running` | 4 | timpani-n did not end within `--stop-wait-s` and is left running |

Files in the new directory:

| File | Content |
|:--|:--|
| `load_check.txt` | What the tool did, one `key=value` per line; the last line is `result=`. A record without that line is from a run that was killed. `tool_errors` counts the other tools that failed |
| `n.log`, `n_stats.txt` | Output of timpani-n, and `timpani_log_stats.py` of it |
| `scx.txt` | `scx_watch.py` record, started before timpani-n and stopped after it |
| `env_before.txt`, `env_running.txt`, `env_after.txt` | `env_report.sh` before the start, before the stop and after the end |
| `tools.log` | What the other tools printed |

What a good run shows, per build option and kernel:

| Where | Line | Expected |
|:--|:--|:--|
| `load_check.txt` | `result`, `tool_errors` | `completed`, `0` |
| `load_check.txt` | `sched_ext_state_after_exit` | `disabled` |
| `n_stats.txt` | `bpf_load_failed` | `0`: the verifier accepted every program |
| `n_stats.txt` | `replenisher_started` | `1`: the kick program ran once on this kernel |
| `n_stats.txt` | `replenisher_probe_failed`, `replenisher_start_failed`, `replenisher_not_running`, `replenisher_fifo_not_applied` | `0` |
| `n_stats.txt` | `stats_final`, `stats_running` | `1`, `1` |
| `n_stats.txt` | `stats_runs`, `stats_failed`, `stats_promotions` | `0`: no task is registered |
| `scx.txt` | `change` lines | To `state=enabled ops=timpani`, later to `state=disabled` (`enabling` or `disabling` can show up between); `summary ... last_state=disabled` |
| `env_running.txt` | `sched_ext_state`, `sched_ext_ops` | `enabled`, `timpani` |
| `env_after.txt` | section `kernel log`, lines that `env_before.txt` does not have | `BPF scheduler "timpani" enabled (partial)`, then `disabled (unregistered from user space)` |

Tests: `python -m pytest scripts/tests/test_load_check.py` from the TIMPANI root. A small
program stands in for timpani-n, and `/proc` and `/sys` are a copy, so no scheduler is loaded:
what a real timpani-n and a real kernel do is not covered.

---

## 8. Statistics tools of bundle R

The case runner (section 9) calls these tools on the files of one run directory. For a bundle B
run it calls `app_log_stats.py`, `o_log_stats.py`, `irq_delta.py` and `kmsg_delta.py` (with
`timpani_log_stats.py` of section 4), and it starts `fault_sink.py`. It does not start
`clock_sampler.py`, and it skips `gpdata_events.py` (and `gpdata_stats.py`), because the bundle B
builds write no trace. They can also
be run by hand with the same arguments. Each prints `key=value` lines on standard output, one key
per line (rows of `gpdata_events.py` excepted), and judges nothing. A value that cannot be
computed is `n/a`, never `0`. Percentiles use the nearest-rank method. Exit status for all of
them: `0` report written, `1` an input cannot be read or is not of the expected kind, `2` usage
error.

The runner stamps every line of a process with the time it read it: `<unix seconds, 6 decimals>
<original line>`. `app_log_stats.py` and `o_log_stats.py` read that format.

### 8.1 `app_log_stats.py`

```bash
python3 scripts/target-verify/app_log_stats.py --producer producer.log --consumer consumer.log --from-unix <window start> --to-unix <window end>
```

Reads the frame lines of `mock_radar_producer` (`[radar] frame ...`) and `fcw_consumer`
(`[fcw] frame ...`). `--consumer` is optional.

| Output keys | Meaning |
|:--|:--|
| `p_frames`, `p_published`, `p_seq_gaps`, `p_period_ms_*`, `p_period_below_19.95`, `p_absjitter_ms_*`, `p_cpu_ms_*`, `p_resp_ms_*`, `p_flag_*` | Producer frames whose stamp is in the window. The printed values have a resolution of 0.01 ms |
| `c_frames_in_window`, `c_wait_ms_*`, `c_cpu_ms_*`, `c_resp_ms_*`, `c_flag_*` | Consumer frames whose stamp is in the window |
| `c_done_spacing_ms_*` | Time between consecutive consumer frame lines in the window, from the stamps |
| `published_not_processed`, `processed_not_published`, `processed_duplicates`, `processed_out_of_order`, `processed_skipped` | Checks by sequence number over the whole logs. `processed_skipped` counts published numbers below the last processed one that were never processed |
| `c_processed_by_window_end`, `backlog_at_window_end`, `processed_after_window` | Frames processed up to the window end, frames published but not processed at that moment, frames processed after it |
| `*_lines_total`, `*_unstamped_lines`, `*_malformed_lines`, `*_stamp_backwards` | Quality of the input |

The consumer stops at `SIGINT` after the frame it is working on and drops its queue
(`fcw_consumer.cpp:70`). So `published_not_processed` is not 0 when the queue grows, and it is
recorded only.

### 8.2 `o_log_stats.py`

```bash
python3 scripts/target-verify/o_log_stats.py o.log
```

| Output keys | Meaning |
|:--|:--|
| `o_tt_cpu`, `o_cbs_cpu` (and `_lines`, `_distinct`) | The CPU that timpani-o gave the TT workload and the CBS task, from the last placement line (`n/a` without one). `_distinct` above 1 means the placement changed during the run |
| `o_node_connected`, `o_node_disconnected` | Node connection lines |
| `o_table_applied_ok`, `o_table_applied_failed`, `o_push_ok`, `o_push_failed` | Table delivery and the answer of the node |
| `o_faults_received`, `o_faults_received_type_<n>` | Faults that timpani-o got from the node |
| `o_notify_attempts`, `o_notify_failed`, `o_notify_type_*`, `o_retry_queued`, `o_retry_queue_full`, `o_fault_queue_full` | Faults forwarded to the fault service, failures and the retry queue |
| `o_no_cpu_config_warn`, `o_node_config_failed`, `o_node_config_missing` | timpani-o did not find the CPUs of the node and used its default |

### 8.3 `gpdata_events.py`

```bash
python3 scripts/target-verify/gpdata_events.py <node>.gpdata --mode tt --discard-s 10 [--from-us N --to-us N] [--clock clock.txt] [--limit 200]
python3 scripts/target-verify/gpdata_events.py <node>.gpdata --mode cbs --discard-s 10 [--from-us N --to-us N] [--clock clock.txt]
```

Prints a header, a summary and up to `--limit` rows `row t_rel_s=... ...`. Options `--tt`,
`--cbs`, `--period-us` (20000) and `--tol-us` (50) as in `gpdata_stats.py`.

- Mode `tt`: one row per TT spacing outside 20,000 ± 50 µs. Summary `tt_short`, `tt_long`,
  `tt_gap`, `tt_pairs_long_short` (a short spacing after a long one: a late release),
  `tt_pairs_short_long`, `tt_short_unpaired`, `tt_expected`, `tt_missing`,
  `short_interval_s_{min,p50,max}`. With `--clock`, `offset_step_near_short` counts short
  spacings within 1 s of a change of realtime minus monotonic larger than 20 µs.
- Mode `cbs`: one row per CBS spacing below 19,950 µs, paired with the latest TT activation that
  started before the CBS wakeup. The row splits the spacing exactly:
  `cbs_spacing - k*20000 = d_tt + d_wakelat + d_oncpu + d_offcpu + d_gap`. The most negative term
  is `dominant`. Summary `cbs_short`, `rows_k_0`, `rows_k_gt_1`, `dominant_<term>` and
  `dominant_<term>_share`, `tt_split_share`, `oncpu_rows_with_freq_change`, `rows_omitted`.

Pairing is by time only. Lost trace events leave no mark; `tt_gap`, `tt_missing`, `rows_k_0` and
`rows_k_gt_1` are their only visible traces.

### 8.4 `irq_delta.py`

```bash
python3 scripts/target-verify/irq_delta.py irq_start.txt irq_end.txt --cpus 31,30 [--top 5]
```

The two inputs are snapshots of `/proc/interrupts` and `/proc/softirqs` that the runner writes at
the window start and end. Per CPU of `--cpus`: `irq_cpu<n>_total`, `irq_cpu<n>_local_timer`
(row `LOC` on x86, the `arch_timer` row on arm64), `irq_cpu<n>_without_local_timer`, the top
sources (`irq_cpu<n>_top<k>_source`, `_delta`, `_desc`) and `softirq_cpu<n>_<name>`. A 32-bit
counter that wrapped once is counted correctly (`irq_counter_wraps`).

### 8.5 `kmsg_delta.py`

```bash
python3 scripts/target-verify/kmsg_delta.py env_before.txt env_end.txt [env_running.txt] [--after env_after.txt]
```

Compares the sections `kernel log` and `kernel settings` of environment reports. `kmsg_new_lines`,
`kmsg_new_sched_ext`, `kmsg_new_enabled`, `kmsg_new_disabled`, `kmsg_new_disabled_abnormal`,
`kmsg_new_stall` count the sched_ext lines that are new in `env_end.txt`;
`kmsg_after_disable_reason` is the reason of the last disable line in `env_after.txt`.
`scx_ev_<counter>_running` and `scx_ev_<counter>_end` are the event counters of the scheduler
(only kernels that have `/sys/kernel/sched_ext/root/events`, otherwise `n/a`). The new lines
cannot be found when the last line of the earlier report is no longer listed; they are then
`n/a`.

### 8.6 `clock_sampler.py`

```bash
python3 scripts/target-verify/clock_sampler.py --out clock.txt --cpus 3,2 [--interval-s 1.0] [--duration-s N]
python3 scripts/target-verify/clock_sampler.py --once
```

Writes one `sample` line per interval: `realtime_minus_monotonic_ns` (it changes only when the
realtime clock is stepped), `read_window_ns`, `freq_khz_cpu<n>` of the given CPUs and `temp_mc`
of the zone of type `cpu-thermal` or `x86_pkg_temp`. At the end a `stop` line, the kernel clock
state (`end_adjtimex_*`) and a `summary` line with `offset_min_ns`, `offset_max_ns`,
`offset_steps`. Stop it with `SIGINT` or `SIGTERM`. `--out` must name a new file. `--once`
prints the kernel clock state only. Exit status `0`, `1` the file cannot be written, `2` usage.

### 8.7 `fault_sink.py`

```bash
.venv/bin/python scripts/target-verify/fault_sink.py --out sink.txt [--port 50071] [--host 127.0.0.1]
```

Listens as the fault service of Pullpiri (`NotifyFault`), answers every request at once with
status 0 and writes one `fault t= workload_id= node_id= task_name= type= cumulative_dmiss=` line
per request. Start timpani-o with `-f 127.0.0.1 -p 50071` to use it. It prints
`listening port=<n> ...` when it is ready and, after `SIGINT` or `SIGTERM`, a line
`summary faults= type_UNKNOWN= type_DMISS= type_other= first_t= last_t=`. timpani-o maps a budget
fault to `UNKNOWN`. Run it with the Python of `scripts/mock_pullpiri.py`. Exit status `0`, `1`
the port is in use, the file exists or the gRPC package is missing, `2` usage.
Each fault line also carries `type_value=<n> count=<n|n/a>`: the type number of the request
(`0` UNKNOWN, `1` DMISS, `2` BUDGET_EXCEED, `3` WATCHDOG, `4` MIT_VIOLATION) and its `count`
field (`n/a` when the stubs have none). `--stubs-dir <dir>` loads the gRPC stubs from that
directory (series E uses `src/scripts`, generated from the proto of the code commit).

### 8.8 `mask_out.py`

```bash
python3 scripts/target-verify/mask_out.py <results directory> --out <new directory> [--mask-file $HOME/t26s2/mask.txt]
```

Copies the text files and replaces the host name and the user name (the two lines of the mask
file, as whole words), every IPv4 address except `127.0.0.1` and `0.0.0.0`, every IPv6 address
except `::1` and `::`, and the Reference ID of `chronyc` and `timedatectl`. `.gpdata` files,
binary files and links are not copied. Then it searches the copy again. The report goes to
standard output and to `mask_report.txt` in the copy. Exit status `0` nothing left, `1` something
left or a file could not be read, `2` usage (the source is not a directory, the copy exists).
Read the copy before it is posted.

Tests: `python -m pytest scripts/tests/test_<tool>.py` from the TIMPANI root for each tool. The
inputs are written by the tests in the formats of the code; no target output was used except
the recorded environment reports.

---

## 9. Bundle B runner: `r_case.py`, `r_series.py`, `r_summary.py`

The runner was written for bundle R. Its series now runs the four cases of bundle B. They verify
the basic behaviour of design stage P1 of feature 008:

1. A CBS task that uses up its budget is throttled and reports a `BUDGET_EXCEED`, about one per
   throttle. A CBS task that stays within its budget is not throttled and reports no fault.
2. A throttled CBS task alone on a CPU without TT gets its budget back and runs again.
3. A CBS task that overruns on the CPU of the TT task does not make the TT task miss its
   deadline in the window.
4. The runner works on the target: the smoke run and its stop rule.

**The runner changes the machine while it runs.** It creates the cgroup
`rt-isolated/t26r`, starts timpani-o, timpani-n (which attaches its BPF scheduler), the example
applications, `fault_sink.py` and the measuring tools, and moves `tt_task` and `cbs_task` to the
task CPUs. At the end it removes the cgroup and the files `/dev/shm/timpani_rt` and
`/dev/shm/timpani_ttsched` (recorded first). Use it only where a request says so.

Every value (builds, CPUs, ports, layouts, windows, limits, stop order) comes from `r_config.py`.
The operator gives only the device; `r_case.py` alone also takes the case and the repetition.

### 9.1 Cases and order

The series runs these four runs, in this order, on each device `a`, `b1` and `b2`:

| Order | Case | Build | Layout | Consumer options | Window | Shows |
|:--|:--|:--|:--|:--|:--|:--|
| 1 | `B-smoke` | `n-off-norm` | L-C | none | 20 s | Behaviour 4; the within-budget side of behaviour 1 |
| 2 | `B-share` | `n-off-norm` | L-1 | `--overrun-ms 25` | 60 s | Behaviour 3; about one `BUDGET_EXCEED` per throttle |
| 3 | `B-norm-on` | `n-on-norm` | L-C | none | 60 s | The within-budget side of behaviour 1 in the ON build |
| 4 | `B-lone-on` | `n-on-norm` | L-C | `--overrun-ms 10` | 60 s | Behaviours 1 and 2 |

- Every case has one repetition and the workload `r_data/wl_both.yaml`: `tt_task` with period
  20,000 µs, runtime 2,000 µs, deadline 20,000 µs, `max_dmiss: 2`; `cbs_task` with period
  18,000 µs and runtime 2,000 µs.
- Build `n-off-norm` has `TIMPANI_SCX_ENQ_LAST=OFF`, build `n-on-norm` has `ON`. Both have
  `CONFIG_TRACE_BPF=ON` and `CONFIG_TRACE_BPF_EVENT=OFF`, and timpani-n is started without `-g`.
  So no case writes a trace.
- No case starts `clock_sampler.py`, neither the sampling process nor the one-shot
  `clock_sampler.py --once` of `env_report.sh` (section 9.9).
- Each case pins `tt_task` to one CPU and `cbs_task` to one CPU. The R cases allow both tasks
  on both task CPUs.
- The window starts 10 s after T0 (the table line of timpani-o).
- Expected from the code, not yet seen on a target: in the OFF build the kernel keeps a CBS task
  that is alone on its CPU running when its slice ends, without asking the scheduler. So in
  `B-share` a 25 ms job is throttled when a TT release preempts it, and the throttle holds
  nothing back. `B-share` therefore does not show that a throttled task waits; only
  `B-lone-on` (ON build) does.

### 9.2 Layouts and CPUs

| Layout | Device | `tt_task` | `cbs_task` | Other threads of the applications | Node file for timpani-o |
|:--|:--|:--|:--|:--|:--|
| L-C | `a` | 31 | 30 | 31 | `nodes_x86.yaml`, `available_cpus: [31, 30]` |
| L-C | `b1`, `b2` | 3 | 2 | 3 | `nodes_rpi.yaml`, `available_cpus: [3, 2]` |
| L-1 | `a` | 31 | 31 | 30 | `nodes_x86_one.yaml`, `available_cpus: [31]` |
| L-1 | `b1`, `b2` | 3 | 3 | 2 | `nodes_rpi_one.yaml`, `available_cpus: [3]` |
| L-T | `a` | 31 | 30 | 30 | `nodes_x86.yaml`, `available_cpus: [31, 30]` |
| L-T | `b1`, `b2` | 3 | 2 | 2 | `nodes_rpi.yaml`, `available_cpus: [3, 2]` |

The node files are in `r_data/`; the node name is `t26s2` in all of them. timpani-o counts as
ready only when its log shows `Node: t26s2 | CPUs: <n> |` and `Available CPUs: [...]` with the
CPUs of the table (`[31]` or `[3]` for L-1).

| Device | Kernel release | Isolated CPUs |
|:--|:--|:--|
| `a` | `6.12.77-rt-timpani` | 24-31 |
| `b1` | `6.12.115-rt-timpani-rpi5` | 2-3 |
| `b2` | `6.18.50-rt-timpani-rpi5` | 2-3 |

### 9.3 Directory tree

```
$HOME/t26s2/
  src/              sources: a git clone (.git is a directory), detached at 0b5029771046ec8d99f81b64425d814ab7d326b0
                    (branch verify/59-dm-lock: PR #127 plus PR #128)
  build/n-off-norm/ timpani-n, TIMPANI_SCX_ENQ_LAST=OFF
  build/n-on-norm/  timpani-n, TIMPANI_SCX_ENQ_LAST=ON
  build/o/          timpani-o
  build/ex/         examples/someip: radar_based_fcw/fcw_consumer, radar_based_fcw/mock_radar_producer, libtimpani_rt.so
  tools/            a second clone of this repository, detached at the tools commit that the request names
                    (the pin of the tools must be the commit of src/, so for 0b50297 a commit of this branch:
                    the tools of develop_1.0 pin another source and refuse src/ with source_commit);
                    the runner runs from tools/scripts/target-verify
  out/r/            the run directories; it must exist before the series starts
  r.lock, series.lock   lock files, made by the runner
$HOME/verify-53-v3/patched/scripts/.venv/bin/python3   Python that imports grpc (1.80 or later), yaml and google.protobuf
```

`src/` and `tools/` are both detached, not on a branch: `result.txt` records the first line of
`.git/HEAD` of each (`code_head`, `tools_head`), and on a branch that line is the branch name, so
the run would not record which commit was used. The pre-checks compare the commit of `src/` with
the pin; of `tools/` they check only the place (`tools_location`), not the commit.

The directory name of the venv (`verify-53-v3/patched`) is historical: it is where the three
devices have that Python. The runner asks for exactly this path (`r_config.VENV_REL`).

Bundle B does not need `build/n-off` or `out/r6_0`.

### 9.4 Pre-checks

Before each run `r_case.py` checks the machine. It reads only. If one check refuses, the run does
not start (`result=not_started`, exit status 3), and every refusal is printed as
`precheck_failed=<id> <message>`. The checks, in this order:

| Id | Refuses when |
|:--|:--|
| `not_root` | The runner is not root through `sudo` by a normal user |
| `kernel_release` | The kernel release is not the one of the device (section 9.2) |
| `isolated_set` | `/sys/fs/cgroup/cpuset.cpus.isolated` is not the isolated set of the device |
| `rt_cgroup` | `rt-isolated` is not an isolated partition whose effective CPUs are that set |
| `run_cgroup_exists` | `rt-isolated/t26r` exists |
| `lock_held` | Another runner holds `$HOME/t26s2/r.lock` |
| `run_dir_exists` | The run directory exists |
| `sched_ext_state` | `/sys/kernel/sched_ext/state` is not `disabled` |
| `our_process_running` | timpani-n, timpani-o, `fcw_consumer` or `mock_radar_producer` runs, or Python runs `mock_pullpiri.py`, `fault_sink.py`, `recovery_stop.py`, `clock_sampler.py` or `scx_watch.py` |
| `task_thread_name_in_use` | A thread named `tt_task` or `cbs_task` exists |
| `port_in_use` | TCP 50052, 50060, 50071 or UDP 30490 is in use |
| `shm_exists` | `/dev/shm/timpani_rt`, `/dev/shm/timpani_ttsched`, `/dev/shm/timpani_evt` or `/dev/shm/timpani_ttjob` exists |
| `missing_file` | A file is missing: `timpani-n` of the case build, `timpani-o`, the two example programs (executable), `libtimpani_rt.so`, `src/scripts/mock_pullpiri.py`, `schedinfo_pb2.py` and `schedinfo_pb2_grpc.py` in `src/scripts` and in `tools/scripts`, the node file of the case (section 9.2), `r_data/wl_both.yaml`, the venv Python, or one of these tools: `env_report.sh`, `scx_watch.py`, `timpani_log_stats.py`, `gpdata_stats.py`, `gpdata_events.py`, `clock_sampler.py`, `fault_sink.py`, `recovery_stop.py`, `app_log_stats.py`, `o_log_stats.py`, `irq_delta.py`, `kmsg_delta.py`, `r_place_exec.py` |
| `missing_program` | `stdbuf`, `ss` or `bash` is not in PATH |
| `build_config` | The `CMakeCache.txt` of the case build does not have `CONFIG_TRACE_BPF=ON`, `CONFIG_TRACE_BPF_EVENT` and `TIMPANI_SCX_ENQ_LAST` of section 9.1, and `TIMPANI_SCX_API=AUTO`; or `build/o` or `build/ex` has a `CMAKE_BUILD_TYPE` that is not empty |
| `source_commit` | `src/.git/HEAD` is not the full hash above |
| `tools_location` | The runner does not run from `$HOME/t26s2/tools/scripts/target-verify` |
| `venv` | The venv Python cannot import grpc, yaml and google.protobuf, or grpc is older than 1.80 |
| `runner_on_isolated_cpu` | The CPU affinity of the runner contains an isolated CPU |

The tool files of later orders (`gpdata_*.py`, `clock_sampler.py`, `recovery_stop.py`) must exist,
although bundle B does not run them. A leftover `clock_sampler.py` process refuses the run.

### 9.5 One run: `r_case.py`

```bash
sudo -n env "PATH=$PATH" python3 $HOME/t26s2/tools/scripts/target-verify/r_case.py --device <a|b1|b2> --case <case> --rep 1
```

The series calls it; by hand it is used only where a request says so. The bundle B cases are
`B-smoke`, `B-share`, `B-norm-on`, `B-lone-on`. The R cases of section 9.9 are still accepted.

1. **Pre-checks**, section 9.4.
2. **Start**, each step with a time limit: environment report `env_before.txt`, cgroup, fault
   sink, timpani-o, consumer, producer, placement and snapshot S0, `scx_watch.py`, timpani-n,
   `mock_pullpiri.py`, the table. T0 is the stamp of the table line of timpani-o. A missed limit
   gives `result=setup_failed` and the stop path. (An R case starts `clock_sampler.py` after the
   cgroup; a B case does not.)
3. **Window**: it starts at T0+10 s with `irq_start.txt` and `n_threads_start.txt`. Snapshot S2,
   `env_running.txt` and `ss_running.txt` come at T0+60 s or at the middle of the window if that is
   earlier: T0+20 s for `B-smoke`, T0+40 s for the other B cases. At the window end come snapshot
   S3, `irq_end.txt`, `n_threads_end.txt` and `env_end.txt`, and the result becomes `completed`. If
   the fault sink, timpani-o, the consumer, the producer or timpani-n ends before that, the result
   is `exited_early`. If `scx_watch.py` ends, or an irq snapshot or a thread record cannot be
   written, the run goes on and the event counts as a tool error (`scx_exited_unix`,
   `irq_start_error`, `irq_end_error`, `n_threads_start_error`, `n_threads_end_error`).
4. **Stop path**, always, only what was started: timpani-n (`SIGINT` 60 s, `SIGTERM` 30 s, then
   `SIGKILL`), wait for `disabled`, producer and consumer (`SIGINT` 15 s, `SIGTERM` 10 s,
   `SIGKILL`), the other processes (`SIGTERM`, `SIGKILL`), `env_after.txt`, cgroup, `/dev/shm`
   files. Then the statistics tools:
   - `timpani_log_stats.py n.log --window <window start> <window end>` into `n_stats.txt`;
   - `o_log_stats.py o.log` into `o_stats.txt`;
   - `app_log_stats.py` over the window into `app_stats.txt`;
   - `irq_delta.py irq_start.txt irq_end.txt --cpus 31,30` (`3,2` on `b1`, `b2`) into
     `irq_stats.txt`;
   - `kmsg_delta.py` over the environment reports into `kmsg_stats.txt`.

   `gpdata_stats.py` and `gpdata_events.py` are skipped (`gp_stats_exit_status=skipped`,
   `gpev_tt_exit_status=skipped`, `gpev_cbs_exit_status=skipped`).

Files in `$HOME/t26s2/out/r/<device>_0b50297_<case>_<rep>`:

| File | Content |
|:--|:--|
| `result.txt` | One `key=value` per line, written as the run goes; the last line is `result=`. A file without that line is from a runner that was killed |
| `runner.log`, `commands.txt` | Events with unix times; every started command line |
| `{o,n,producer,consumer,mock}.log`, `sink.log`, `scx.log`, `tools.log` | Stamped output of each process and tool |
| `sink.txt`, `scx.txt` | Records of `fault_sink.py` and `scx_watch.py` |
| `env_{before,running,end,after}.txt`, `ss_running.txt`, `irq_{start,end}.txt` | Environment reports, the peers of the timpani-o ports, interrupt snapshots |
| `placement.txt` | Snapshots S0 to S3 per thread on a task CPU and per timpani-n thread: policy, priority, allowed CPUs, last CPU, migrations, context switches, schedstat; deltas S1 to S3 |
| `n_threads_{start,end}.txt` | The threads of timpani-n at the window start and end: a first line `unix= clk_tck= pid=`, then per thread `tid= comm= policy= rt_priority= run_ns= wait_ns= slices= utime_ticks= stime_ticks= last_cpu=`; `n/a` for a value that could not be read or is not measured; one line `error=<reason>` without the process |
| `{n,o,app,irq,kmsg}_stats.txt` | Output of the statistics tools |
| `o2.log`, `o2_stats.txt` | Only `E-olost`: the second timpani-o (section 16) |

A B run has no `clock.txt`, `clock.log`, `.gpdata`, `gp_stats.txt` or `gpev_*.txt`.

Important keys of `result.txt`: `placement_S0_ok` to `placement_S3_ok`, `registered_tids_ok`,
`tt_task_last_cpu_ok`, `tt_task_migrations_delta`, `cbs_task_migrations_delta`,
`window_start_unix`, `window_end_unix`, `scx_changes_before_stop`, `scx_enabled_until_stop`,
`foreign_run_ms_S1_S3`, `<process>_stop_signal`, `<process>_exit_status`, `timpani_n_sigkill`,
`left_running`, `cgroup_removed`, `shm_left`, `sched_ext_state_final`, `<tool>_exit_status`,
`tool_errors`, `cleanup`, `reason`, `result`.

Keys from the two `n_threads_*.txt` files, in every run (records, no check; `n/a` if a value they
need is missing). The monitor thread of timpani-n has no name of its own: it is the one thread with
`SCHED_FIFO` and priority 97, and with two such threads its keys are `n/a`.

| Key | Meaning |
|:--|:--|
| `n_mon_tid`, `n_mon_last_cpu` | The monitor thread, and its last CPU at the window end |
| `n_mon_interval_s` | Seconds between the two files; also the base of `n_all_cpu_pct` |
| `n_mon_run_ns_delta`, `n_mon_slices_delta` | CPU time and number of times on a CPU (schedstat) in that interval |
| `n_mon_cpu_pct`, `n_mon_run_ns_per_slice` | CPU time in percent of one CPU; CPU time per slice |
| `n_all_run_ns_delta`, `n_all_cpu_pct` | The same for all threads of timpani-n that are in both files |
| `n_threads_unmatched` | Threads that are in one file only, left out of `n_all_*` |

| `result` | Exit status | Meaning |
|:--|:--|:--|
| `completed`, `exited_early` | 0 | The run ended normally, or a process ended by itself (a result) |
| `setup_failed`, `error`, `interrupted` | 1 | The run did not reach the window end; it was cleaned up |
| usage error | 2 | Unknown device, case or repetition |
| `not_started` | 3 | A pre-check refused; nothing was changed |
| any, with `timpani_n_sigkill=1` or something left | 4 | A process, the cgroup, a `/dev/shm` file or the scheduler is left, or the cleanup could not be checked |

### 9.6 The series: `r_series.py`

```bash
mkdir -p $HOME/t26s2/out/r
setsid nohup sudo -n env "PATH=$PATH" python3 $HOME/t26s2/tools/scripts/target-verify/r_series.py --device <d> > $HOME/t26s2/out/series_<d>.log 2>&1 < /dev/null &
tail -n 1 $HOME/t26s2/out/series_<d>.log
```

Before the first run the series checks that it runs as root through `sudo` by a normal user,
that `out/r` exists and that no other series holds `series.lock`. Then it runs the four runs of
section 9.1 with `r_case.py`. The output of each run goes to `out/r/<run>.console.txt`. At the
end it writes `r_summary.py` into `out/summary_<d>.txt`, also when a stop rule ended the list
early. It writes no summary when it did not start, or after `series_error`.

The log has one line per event. Each line starts with the event name and `t=<unix time>`:

| Line | When |
|:--|:--|
| `run_start index=<i>/4 case= rep=` | A run starts |
| `run_end case= rep= exit= result= reason= placement= console=` | A run ended. `placement` has one character per snapshot S0 to S3: `1` good, `0` bad, `n` unknown. `exit=4` also stands for a case that timed out |
| `series_stop reason=` | The series stops early; the reasons are in the table below |
| `series_error error=` | An internal error of the series |
| `summary exit= out=` | The summary was written (`summary skipped=exists` if the file existed) |
| `series_done exit=<n>` | Always the last line |

The series is done when the last line is `series_done exit=<n>`.

Stop rules, applied by the tool:

| `series_stop reason=` | `series_done exit=` | Cause |
|:--|:--|:--|
| `not_root`, `missing_dir`, `series_lock_unreadable`, `series_lock_held` | 3 | The series did not start a run |
| `console_exists` | 3 | The console file of the next run exists |
| `case_not_started` | 3 | A run exited with 3 (a pre-check refused) |
| `case_usage` | 2 | A run exited with 2 |
| `dirty` | 4 | A run exited with 4 |
| `case_timeout` | 4 | A run took longer than 900 s plus its window plus 10 s. The series sent `SIGTERM`, and `SIGKILL` 400 s later |
| `smoke_failed` | 4 | `B-smoke` did not end with all of: exit 0, `result=completed`, placement `1111`, `registered_tids_ok=1`, `scx_changes_before_stop=0`. A missing key also fails |
| `two_errors_in_a_row` | 1 | Two runs in a row exited with 1 |
| `interrupted` | 1 | The series got `SIGINT`, `SIGTERM` or `SIGHUP`. It passes `SIGTERM` to the running case |
| `case_exit_<n>` | 4 | A run exited with another code |

| `series_done exit=` | Meaning |
|:--|:--|
| 0 | The list ran to its end |
| 1 | Two errors in a row, interrupted, or an internal error (`series_error`) |
| 2 | Usage error, or a run had a usage error |
| 3 | Not started, or a run was not started |
| 4 | A run left something, timed out, or `B-smoke` failed: stop the device and report at once |

Exit 0 says only that every run ran. Whether the behaviours hold is in the summary.

### 9.7 Summary: `r_summary.py`

```bash
python3 scripts/target-verify/r_summary.py --device <a|b1|b2> [--runs-dir DIR] [--r6-0-dir DIR]
```

`--runs-dir` defaults to `$HOME/t26s2/out/r`. `--r6-0-dir` is read only when `RUN_R6_0` in
`r_config.py` is on; it is off for bundle B. Exit status `0`, `1` the runs directory cannot be
read, `2` usage.

The file has one row per run directory `<device>_0b50297_<case>_<rep>`, in series order
(unknown names last, by name), then one last line:

```
run=<dir> case=<case> rep=<n> result=<result> check_<name>=pass|fail|record ... <key>=<value> ... missing=<keys>|none
summary runs=<n> all_pass=<rows without a fail> with_fail=<rows with a fail> not_counted=<n>
```

- A `pass`/`fail` check whose input is missing, `n/a` or `-` gives `fail`, and the key is listed
  in `missing=`. Exception: in `check_n_kick_slowed`, `-` is the value that passes.
- `record` is never a failure. `all_pass` counts rows without any `fail`.
- `not_counted` counts R6-X rows only, so it is 0 for bundle B.
- Values have spaces replaced by `_`.
- The inputs are `result.txt` (R), `n_stats.txt` (N), `o_stats.txt` (O), `app_stats.txt` (A),
  `kmsg_stats.txt` (K) and the `summary` line of `sink.txt` (S, keys with the prefix `sink_`).
  No B check reads a clock, trace or irq file.

Named constants: `FAULT_TEARDOWN_TOL = 3`, `BE_EPISODE_TOL_LOW = 1`, `BE_EPISODE_TOL_HIGH = 3`
(in `r_summary_b.py`). BE below is N `faults_forwarded_without_dmiss`.

**Checks of every B case:**

| Check | Class | Passes when |
|:--|:--|:--|
| `check_result` | pass/fail | R `result=completed` |
| `check_placement` | pass/fail | R `placement_S0_ok` to `placement_S3_ok` are all 1 |
| `check_registered_tids` | pass/fail | R `registered_tids_ok=1`: timpani-n registered the thread ids of `tt_task` and `cbs_task`, each once, and timpani-n and timpani-o name the CPUs of section 9.2 |
| `check_tt_migrations` | pass/fail; record if `n/a` | R `tt_task_migrations_delta=0` |
| `check_tt_last_cpu` | pass/fail | R `tt_task_last_cpu_ok=1` |
| `check_n_zero_counts` | pass/fail | N `bpf_load_failed`, `replenisher_probe_failed`, `replenisher_start_failed`, `replenisher_not_running`, `replenisher_fifo_not_applied`, `cbs_cpu_not_isolated`, `cbs_entries_rejected` are all 0 |
| `check_n_replenisher` | pass/fail | N `replenisher_started=1`, `stats_running=1`, `replenisher_watches_last=1` |
| `check_n_kick_slowed` | pass/fail; record in `B-share` | N `kick_runs_failed_last=-` and `slowed_down_last=-` |
| `check_no_promote_stats` | pass/fail | N has no `stats_promote_stats` (the counters were readable) |
| `check_o_notify_failed` | pass/fail | O `o_notify_failed=0` |
| `check_sink_faults` | pass/fail | 0 <= N `faults_forwarded` - S `sink_faults` <= `FAULT_TEARDOWN_TOL` |
| `check_kmsg_stall` | pass/fail | K `kmsg_new_stall=0` |
| `check_scx_stable` | pass/fail | R `scx_changes_before_stop=0` |
| `check_scx_enabled_until_stop` | pass/fail | R `scx_enabled_until_stop=1` |
| `check_kmsg_abnormal` | pass/fail | K `kmsg_new_disabled_abnormal=0` |
| `check_stats_final` | pass/fail | N `stats_final=1` (the stats line printed at shutdown, so the counters are whole-run totals) |
| `check_cbs_registered` | pass/fail | N `cbs_period_us_last=18000` and `cbs_budget_us_last=2000` |
| `check_tt_dmiss_window` | pass/fail | N `tt_dmiss_lines_in_window=0` and `tt_dmiss_threshold_before_window=0`. A threshold line after the last table and before the window fails the check, because later misses print nothing; a crossing before the last table is cleared by that table and does not count |

**Checks per case:**

| Check | Case | Class | Passes when |
|:--|:--|:--|:--|
| `check_no_fault` | `B-smoke`, `B-norm-on` | pass/fail | N `faults_forwarded`, O `o_faults_received` and S `sink_faults` are all 0 |
| `check_no_throttle` | `B-smoke`, `B-norm-on` | pass/fail | N `stats_promotions=0` and `stats_refills=0` |
| `check_no_kick` | `B-smoke`, `B-norm-on` | pass/fail | N `stats_kicks=0` |
| `check_frames` | `B-smoke`, `B-norm-on` | pass/fail | A `p_published` > 0 and `c_frames_in_window` > 0. Without it a run in which the consumer received nothing would pass the three checks above |
| `check_budget_exceeded` | `B-share`, `B-lone-on` | pass/fail | BE > 0, O `o_faults_received_type_2` > 0, and 0 <= BE - `o_faults_received_type_2` <= `FAULT_TEARDOWN_TOL` |
| `check_be_per_episode` | `B-share`, `B-lone-on` | pass/fail | -`BE_EPISODE_TOL_LOW` <= BE - N `stats_promotions` <= `BE_EPISODE_TOL_HIGH` |
| `check_promoted` | `B-share` | pass/fail | N `stats_promotions` > 0 |
| `check_replenished` | `B-lone-on` | pass/fail | N `stats_promotions` > 0 and `stats_refills` > 0 |
| `check_kick_ok` | `B-lone-on` | pass/fail | N `stats_failed=0` |
| `check_runs_again` | `B-lone-on` | pass/fail | A `c_frames_in_window` > 0 |

**Device `b2`, case `B-lone-on`:** these checks are `record`, not `pass`/`fail`:
`check_budget_exceeded`, `check_be_per_episode`, `check_replenished`, `check_kick_ok`,
`check_runs_again`, `check_n_kick_slowed`, `check_scx_stable`, `check_scx_enabled_until_stop`,
`check_kmsg_stall`, `check_kmsg_abnormal`. On kernel 6.18 a migration-disabled task does not
reach enqueue(), and in the ON build nothing then asks the idle CPU to schedule
(`timpani-n/src/bpf/timpani.bpf.c:232-238`), so the run can stall. A pass on `b2` is still weak:
K `scx_ev_enq_skip_migration_disabled_*` shows whether that path was hit.

**Recorded keys** (printed after the checks, never judged):

- Every B case: N `faults_forwarded`, `faults_forwarded_without_dmiss`, `fault_lines`,
  `tt_dmiss_within_limit`, `tt_dmiss_no_limit`, `tt_dmiss_threshold`, `stats_runs`,
  `stats_kicks`, `stats_promotions`, `stats_refills`; O `o_faults_received_type_1`; S
  `sink_type_DMISS`; O `o_retry_queued`, `o_fault_queue_full`; R `cbs_task_migrations_delta`; A
  `p_published`, `p_frames`, `c_frames_in_window`, `c_cpu_ms_{p50,p99,max}`,
  `p_resp_ms_{p50,p99,max}`, `p_period_ms_min`, `p_period_ms_max`, `p_flag_deadline_miss`; K
  `scx_ev_enq_skip_migration_disabled_running`, `scx_ev_enq_skip_migration_disabled_end`
  (`n/a` on a kernel without the event file).
- `B-share`: N `slowed_down_last`, `kick_runs_failed_last`, `stats_failed` (a failing kick
  program shows here, because `check_n_kick_slowed` is `record` in this case), A
  `backlog_at_window_end`.
- `B-lone-on`: N `stats_late_avg_us`, `stats_late_max_us`, `stats_late_le_{50,100,500,1000,5000}us`,
  `late_within_100us_pct`, `late_within_1000us_pct`, `stats_wake_late_max_us`; A
  `backlog_at_window_end`, `published_not_processed`.
- Computed, `n/a` if an input is missing or not a whole number: `fault_n_minus_sink` (N
  `faults_forwarded` - S `sink_faults`) for every B case; `be_minus_promotions` (BE - N
  `stats_promotions`) and `fault_n_minus_o` (BE - O `o_faults_received_type_2`) for `B-share`
  and `B-lone-on`.

How to read a fault or a throttle on `b1` or `b2` in `B-smoke` or `B-norm-on`: if A
`c_cpu_ms_max` is 1.8 or more, a job may really have used its 2 ms budget (the scheduler charges
wall time, the application measures thread CPU time). Report it as "condition not induced", not
as a defect. (In the OFF build of `B-smoke` such a job throttles only if it also blocks and wakes
again inside its 18 ms window, so it is rarer there.)

### 9.8 What the series cannot check

- **The throttle count.** timpani-n does not print the BPF counter of throttle episodes. One
  `BUDGET_EXCEED` per throttle is judged through the promotions, with the tolerance above.
- **Lost `BUDGET_EXCEED` events.** Ring buffer drops are counted in BPF, but nothing prints them.
  FaultMonitor does not drain the ring buffer when it stops.
- **A TT job that never completes.** No case of the series has one. With feature 013 timpani-n
  counts such a job as expired; case `D-hang` checks it (section 18).
- **The backup kick path alone.** Any CPU that enters dispatch can promote a throttled task.
  `stats_kicks` is recorded, not judged, and may be near 0.
- **The fault type at Pullpiri.** timpani-o forwards a `BUDGET_EXCEED` as `UNKNOWN`.
- **Per-throttle latency, overrun per window, "no run while throttled".** These need a trace or
  a counter that timpani-n does not export. Only the late buckets of the replenisher are
  recorded.
- **Counters per window.** Faults and stats are whole-run totals. A table that is applied again
  resets the counters of timpani-n. Only the DMISS check uses the window.

### 9.9 Kept for a later order

These parts stay in the tools, but the series does not run them:

- The R cases `R-smoke`, `R1-a`, `R1-b`, `R2-a`, `R2-b`, `R3`, `R5`, `R6-T`, `R6-D`, `R6-A`,
  `R6-S`, `R6-X` stay defined in `r_config.py`, and `r_case.py` still runs one of them. Their
  checks stay in `r_summary.py`. The R6 cases need `build/n-off`.
- `clock_sampler.py`: no B case starts it, not even the one-shot `--once` of `env_report.sh`:
  the runner passes `-k` to `env_report.sh` for B cases, and the section `time` then shows
  `kernel_clock: (skipped, -k)`. No B check reads `clock.txt`.
- `gpdata_stats.py`, `gpdata_events.py`, and R6-0 (`gpdata_events.py` over the old stage-1
  traces): `RUN_R6_0 = False` in `r_config.py`, so the series makes no R6-0 call, does not need
  `out/r6_0`, and the summary has no `r6_0` lines.
- The irq-based readings of the R6 cases (`check_r6x_clean`, the `r6` and `r6tt` lines). A B
  run still writes `irq_stats.txt`, but the summary does not use it.

Tests: `python -m pytest scripts/tests/test_r_*.py` from the TIMPANI root. They run the runner
against fake `/proc`, `/sys`, cgroup and `/dev/shm` trees with small programs in place of
timpani-n, timpani-o and the applications. No cgroup, affinity call, BPF scheduler or real
process of TIMPANI was used, so the first run on a target is `B-smoke`.

## 10. Series E: Event core (feature 008 P1)

`r_series.py --series E` runs five cases of the Event core of the pinned source. In place of the FCW
consumer each case starts `build/sa/evttask --name cbs_task ...` (sample-apps), whose worker thread
`cbs_task` runs one Job per Event that its thread `evt_poster` posts. The TT producer runs as in
`B-lone-on`. Build `n-on-norm`, layout `L-C`, one run per case, window 30 s. (The P1 case
`E-l2only`, run alone, uses layout L-1: section 13.3. The cases `E-cpuset` and `E-olost`, also
run alone, are in sections 15 and 16.)

| Case | evttask options after `--name cbs_task --drain-ms 5000` | What it shows |
|:--|:--|:--|
| `E-norm` | `--period-us 25000 --work-us 500` | every post becomes one Job; no DMISS, MIT, overflow, budget fault |
| `E-miss` | `E-norm` + `--slow-every 10 --slow-work-us 8000` | every 10th Job misses D = 5000 us; DMISS counted and reported once |
| `E-burst` | `--period-us 40000 --work-us 500 --burst 3 --burst-gap-us 1000` | MIT violations counted (2 of 3 posts per burst) and reported |
| `E-full` | `--period-us 40000 --work-us 10000 --burst 12 --burst-gap-us 0` | queue of 8 full: `E_FULL`, overflow counted and logged; MIT and DMISS too |
| `E-stop` | as `E-norm`, recovery STOP at T0+25 s | source deactivated once; later posts rejected `E_INACTIVE` |

Build (on top of section 9.3; `build/ex` is unchanged):

```bash
cmake -S "$HOME/t26s2/src/timpani-o" -B "$HOME/t26s2/build/o" && cmake --build "$HOME/t26s2/build/o" -j"$(nproc)"
cmake -S "$HOME/t26s2/src/timpani-n" -B "$HOME/t26s2/build/n-on-norm" -DCONFIG_TRACE_BPF:BOOL=ON \
  -DCONFIG_TRACE_BPF_EVENT:BOOL=OFF -DTIMPANI_SCX_API:STRING=AUTO -DTIMPANI_SCX_ENQ_LAST:BOOL=ON \
  && cmake --build "$HOME/t26s2/build/n-on-norm" -j"$(nproc)"
cmake -S "$HOME/t26s2/src/sample-apps" -B "$HOME/t26s2/build/sa" \
  && cmake --build "$HOME/t26s2/build/sa" --target evttask -j"$(nproc)"
```

The pre-check needs `build/sa/evttask` and `build/sa/libtimpani_evt.so`, and refuses a run while
`/dev/shm/timpani_evt` exists.

Start (one fixed command per device):

```bash
mkdir -p $HOME/t26s2/out/r
setsid nohup sudo -n env "PATH=$PATH" python3 $HOME/t26s2/tools/scripts/target-verify/r_series.py \
  --device <d> --series E > $HOME/t26s2/out/series_<d>_E.log 2>&1 < /dev/null &
```

The log ends with one `run` line per case and `series_done`. `E-norm` is the smoke case: if its
placement, thread or scheduler checks fail, the series stops (as `B-smoke`). The summary is `out/summary_<d>_E.txt` (`r_summary.py --series E`).

Stop path of an E run: SIGINT to evttask first, then 1 s for the fault poller of timpani-n
(100 ms period), then `evt_slot.txt` (the slot of `cbs_task` in `/dev/shm/timpani_evt`), then
timpani-n, which removes the object. `evt_stats.py` writes `evt_stats.txt`. At S2 (middle of the
window, before the STOP of `E-stop`) the runner also reads the slot once while evttask still posts
(`evt_slot_mid.txt`, keys `evt_mid_*`): in `E-full` the queue is full then, so more misses than
completed Jobs + 1 show that the DeadlineMonitor marked queued Jobs (`check_evt_monitor_marked`).

One activation is judged from the slot (bind generation 1 in the low 32 bits of `gen`), not from
the number of `Activated` lines: a re-pushed table that keeps the binding prints the line again.

Checks (`check_evt_*`, from `r_summary_e*.py`): every number is compared with an exact identity
of two counters or with a bound derived from the case options (`r_summary_e_rules.py`, stamp
tolerance 0.5 s, sink tolerance 0..3 reports in flight at teardown). Counters, response time and
the L2 report lines are also printed as records; what the code does not guarantee is a record,
not a check. On `b2`, `E-miss` and `E-full` treat the throttling checks as records, like
`B-lone-on`.

## 11. Series S: TT stall, PR head against develop_1.0

**History.** Series S was written for the comparison before the merge of PR #87 and was run once
(2026-12-09): `pr` was the PR #87 head `581bb2e`, `dev` was develop_1.0 as it was then,
`2487a60`. The stall was seen on both trees (issue #88). The tree names stay. `pr` is now the
pinned source of section 9.3, and `dev` is still `2487a60`, which is develop_1.0 before PR #87
and not the present develop_1.0. The pinned source has the P1 example applications, so
`examples/` is no longer the same in the two trees, and the shared `build/ex` does not fit
`dev`. A new series S on `dev` needs a request that says how the example programs of that tree
are built and used. Series S on `pr` is not affected.

Purpose: count how often the TT task of `B-share` stalls (runnable, but not run for about 240 ms
while the CBS task keeps the CPU) on two source trees, and record what the CPU did in half of the
runs. Series S is `B-share` with rep 1 to 20 (`S_REPS`). It has no smoke case. The stop rules of a
series stay: two errors in a row stop it, and so does a dirty run (exit 4).

Source trees (`r_config.SOURCE_TREES`, option `--tree`, default `pr`):

| Tree | Commit | Source | Builds |
|:--|:--|:--|:--|
| `pr` | `0b5029771046ec8d99f81b64425d814ab7d326b0` (PR #127 plus PR #128, the pinned source of section 9.3) | `$HOME/t26s2/src` | `$HOME/t26s2/build` |
| `dev` | `2487a6009725f7a22ecfbb4412e76690c7b2727c` (develop_1.0 before PR #87) | `$HOME/t26s2/src-dev` | `$HOME/t26s2/build-dev` (`o`, `n-off-norm`) |

Both trees take the example programs from `$HOME/t26s2/build/ex`. That was right for the run of
2026-12-09 (`examples/` was the same in `581bb2e` and `2487a60`) and is not right for the present
pin (history note above). Tools, `out`, locks and the venv are shared. The pre-check compares the
source commit with the commit of the tree. `dev` has no `TIMPANI_SCX_ENQ_LAST` key, so the
pre-check does not ask for it there. Series B and E run only on `pr`; their command lines do not
change.

Start, one series per tree and device (each one about 30 min):

```bash
mkdir -p $HOME/t26s2/out/r
setsid nohup sudo -n env "PATH=$PATH" python3 $HOME/t26s2/tools/scripts/target-verify/r_series.py \
  --device <d> --series S --tree dev > $HOME/t26s2/out/series_<d>_S_2487a60.log 2>&1 < /dev/null &
# after series_done exit=0 of the first one:
setsid nohup sudo -n env "PATH=$PATH" python3 $HOME/t26s2/tools/scripts/target-verify/r_series.py \
  --device <d> --series S --tree pr > $HOME/t26s2/out/series_<d>_S_0b50297.log 2>&1 < /dev/null &
```

`r_series.py` calls `r_case.py ... --case B-share --rep <k> --series S --tree <t>` and at the end
`r_summary.py --device <d> --series S --tree <t>`. Run names carry the short commit of the tree:
`<d>_0b50297_B-share_<k>` or `<d>_2487a60_B-share_<k>`. The `pr` names of rep 1 meet the
`B-share_1` run of series B, so series S needs an `out/r` without a series B run. To repeat a
series, move `out/r` and `out/trace` aside together: the pre-check refuses a run whose saved
trace is still in `out/trace` (`trace_file_exists`).

Files:

| File | What |
|:--|:--|
| `out/r/<run>/` | The run directory as in section 9.5, plus the trace excerpts below |
| `out/r/<run>/trace_gap_t26cpu.txt`, `trace_gap_t26wake.txt` | Excerpt of a traced run that fails the stall rule |
| `out/r/<run>/trace_ref_t26cpu.txt`, `trace_ref_t26wake.txt` | Reference excerpt of the first traced run that passes |
| `out/trace/<run>.<instance>.txt.gz` | The whole trace of each instance, gzip text |
| `out/trace/<run>.<instance>.stats.txt` | Per CPU: `entries`, `overrun`, `dropped` |
| `out/summary_<d>_S_<commit7>.txt` | The summary of the series |

Keys of `result.txt` (series S only):

| Key | Meaning |
|:--|:--|
| `series`, `tree`, `tree_commit`, `trace_planned` | `S`, the tree, its commit; `1` for an even rep |
| `trace` | `on`, `off` (odd rep, or an even rep whose set-up failed before S1), `unavailable` (no tracefs) or `failed` |
| `trace_reason` | Short reason of the first trace failure, for example `write_tracing_cpumask_EACCES` |
| `trace_root` | The tracefs used (`/sys/kernel/tracing`, else `/sys/kernel/debug/tracing`) |
| `trace_cpu`, `trace_cpu_buffer_kb`, `trace_events_missing` | The traced CPU, its buffer, the events and output options this kernel does not have (`none` if all are there) |
| `trace_start_unix`, `trace_stop_unix` | When recording was turned on (S1) and off (S3, or the stop path) |
| `trace_<instance>_entries`, `_overrun`, `_dropped`, `trace_dir` | Sums over the CPUs of the instance, written once the trace is saved. `overrun` above 0 means the buffer wrapped |
| `trace_instances_left` | Instances the stop path could not remove (`none`) |
| `tt_wait_ms_s1_s3`, `tt_run_ms_s1_s3`, `cbs_run_ms_s1_s3` | Run-queue wait and run time from S1 to S3 (the `delta S1-S3` lines of `placement.txt`) |
| `be_gap_ms_max_in_window` | Longest time between two BUDGET_EXCEED fault lines of timpani-n in the window (from `n_stats.txt`; `n/a` with fewer than two) |
| `trace_cut`, `trace_cut_reason`, `trace_cut_lines`, `trace_cut_capped` | `gap`, `ref`, `none` or `failed`; why it failed; lines in both excerpts; `1` if an excerpt was capped |

Stall rule (`check_no_stall`, `r_summary_s.py`): pass when `p_period_ms_max < 40` and
`tt_wait_ms_s1_s3 < 100` and `tt_dmiss_lines_in_window = 0`. A missing key gives fail. The basis
is the three-round run of PR #87: normal runs had a period of 20.06 to 20.11 ms and a wait of
6.8 to 15 ms; the two stalls had 239.99 ms / 232.1 ms and 259.99 ms / 254.7 ms. The B checks are
not judged in series S: several cannot pass on the `dev` tree, which has no backup replenisher.

The summary has one row per run (`run tree commit rep result trace check_no_stall p_frames
p_period_ms_max tt_wait_ms_s1_s3 tt_dmiss_lines_in_window be_gap_ms_max_in_window be_count
placement trace_cut missing`; `be_count` is `faults_forwarded_without_dmiss`). It takes only the
runs of the tree that have `series=S` in `result.txt`. The last line is
`stall_summary tree= commit= runs= completed= stalls= stalls_traced= stalls_untraced=
max_period_ms= max_tt_wait_ms=`. `stalls` counts completed runs that fail the rule. A stall is
"traced" when its trace was saved (`trace_dir` in `result.txt`). The rule fails on any one of
the three values, so it counts every disturbance of the TT task, not only the 240 ms stall. On
the `dev` tree a DMISS line or a period of 40 to 100 ms can have another cause. Read the rows, not
only `stalls=`, before you compare the two trees.

`timpani_log_stats.py` writes `be_gap_ms_max_in_window` into `n_stats.txt` of every run, also in
series B and E. No B or E summary reads it.

The trace (`r_trace.py`, every even rep): right after the settings, before any task of the run
starts, the runner makes and sets up two tracefs instances with recording off. It uses
`/sys/kernel/tracing`, or `/sys/kernel/debug/tracing` if only that one has `instances`. Both
instances get the clock `mono` and the default line format (options `raw`, `hex`, `bin`,
`latency-format` off, `context-info` and `markers` on), whatever the top level has. At snapshot
S1 the runner only turns recording on and writes the start marker:

- `t26cpu` records only the TT CPU (`tracing_cpumask`). Its buffer is 131072 KB on that CPU on a
  machine with 16 CPUs or more, else 32768 KB, and 4 KB on every other CPU. Events: `sched_switch`,
  `timer:tick_stop`, `timer:hrtimer_expire_entry`, and where the kernel has them the softirq,
  `irq_vectors` (irq_work, reschedule, call_function, call_function_single, local_timer), `ipi`
  and all `sched_ext` events.
- `t26wake` records all CPUs, 4096 KB each, with `sched_waking`, `sched_wakeup` and
  `sched_migrate_task` filtered to the TT CPU. It also gets a marker line at start and at stop:
  `t26sync <start|end> rt_ns=<CLOCK_REALTIME> mono_ns=<CLOCK_MONOTONIC>`.

Recording stops at the end of the window (S3), or in the first stop-path step if the window did
not end normally. The stop path saves both buffers as gzip text (also after a trace failure, if
recording was on) and then removes both instances, also after an error or an interrupt. A trace
problem never changes the result or the exit status of a run: it gives `trace=failed`. The
pre-check of a series S run refuses to start while `t26cpu` or `t26wake` exists
(`trace_instance_exists`). The runner never removes an instance it did not make. Do not open any
file under `instances/t26cpu` or `instances/t26wake` during a series (an open file makes the
removal fail), and do not run `trace-cmd reset`. If a run reports `trace_instances_left` other
than `none`, the next run is refused and the series stops. Remove only these two directories
with `sudo -n rmdir`, report it, move the outputs of that series aside and start the series
again. The runner cannot resume: it always starts at rep 1.

Excerpt (`r_trace_cut.py`): for a traced run that fails the stall rule it cuts both traces from
1.5 s before the start of the longest producer period to 1.5 s after its end. The end is the
runner stamp of that producer line; the start is the end minus the period. Realtime becomes trace
time with the start marker. Lines are chosen only by their timestamp. For the first traced run of
the series that passes the rule it cuts 1.0 s from snapshot S2 instead (`trace_ref_*`). Each
excerpt has at most 20,000 lines; a longer one keeps the lines nearest to the period. The first
line of an excerpt says what it covers and what the whole saved file covers (`file_first`,
`file_last`). The excerpts are in the run directory, so they go into the per-run record file.

Limits of the trace:

- Tracing adds work on the traced CPU (a fraction of a microsecond per event). It may make the
  stall rarer or more frequent. That is why only even reps are traced; compare stalls with and
  without trace in `stall_summary`.
- The set-up (buffer allocation, event enables) runs a short work item on every CPU, the isolated
  ones too. It is done before the tasks start; at S1 only recording is turned on. The trace
  starts right after the S1 snapshot. The window starts 10 s after T0, so the window itself is
  covered. It ends at S3.
- Overwrite is on: if a buffer wraps (`overrun` above 0), the oldest events are gone. A short
  excerpt is then explained by `file_first` in its first line.
- `t26cpu` drops events raised on other CPUs; wake-ups aimed at the TT CPU are in `t26wake`.
- tracefs does not show the sched_ext queues. A TT task that was never put on the CPU's queue can
  only be inferred.
- The producer stamp is the time the frame line was printed, a little after the wake-up. The
  excerpt margins (1.5 s) are much larger than that.

## 12. P1 order: new tree, new checks, new cases

Feature 008 stage P1 (basic operation of the event-driven function). The same tools read the old
trees (develop_1.0 up to PR #87 and its head `581bb2e`: the example applications without an Event
source) and the P1 tree (develop_1.0 with PR #104 and PR #105, so also the pinned source).

**Both trees.**

- Readiness: the producer is ready on `timpani_rt_init: Library initialized successfully.` (both
  trees print it; the old one adds `(/timpani_rt SHM: connected)`) and the ttsched line. The
  consumer is ready on the listening line and on `/timpani_rt SHM: connected` (old) or
  `[fcw] Event source opened: cbs_task` (new).
- Thread sets: the helper threads `radar_tx` (producer) and `fcw_log` (consumer) may be there.
  They get the roles `producer_tx` and `consumer_log` and must have the CPUs of the other
  unregistered threads of the layout (section 9.2). Without them (old tree) nothing changes.
- `o_log_stats.py` (version 3): the fault line may end with ` node_time_ns=<n>`. A reject is
  counted in `o_workloads_rejected` for the old line and for
  `Workload rejected: reason=<CODE> workload=<id> node=<node> task=<task> detail=<text>`; the new
  line is also counted per code: `o_reject_param_invalid`, `o_reject_util_exceeded`,
  `o_reject_no_cpu`, `o_reject_non_harmonic`, `o_reject_other`. `evt_log_parse.py` reads both
  fault lines.
- `evt_stats.py` (version 3): the P1 tree names the task of a BUDGET_EXCEED too. It is a BPF
  fault, not an Event report, so the `o_l2_*` and `sink_l2_*` keys leave it out by type, as the
  old trees did by its missing name.
- Tree kind: at the stop path (all logs complete), `result.txt` gets `tree_kind=new` (a line of the P1
  sample: the Event source line or the producer header `hand-over to radar_tx`), `old` (the
  `/timpani_rt SHM: connected` line) or `unknown` (no FCW application, as in `E-l2only`). The
  summary treats a missing key and `unknown` as old, except for `check_fault_identity` below.

**Checks whose meaning changes with the P1 sample.** On a new tree they are `record`, and the row
has `reason_<check>=<why>`:

| Check | Cases | Why |
|:--|:--|:--|
| `check_sink_faults` | every B case | the sink also gets the Event reports (DMISS, MIT_VIOLATION) of `cbs_task`, which `faults_forwarded` (BPF faults) does not count |
| `check_processed_skipped` | `R2-b` | with the Event queue of 8 an overrun case rejects posts, so skipped frames are expected |

**New check** `check_fault_identity` (`B-share`, `B-lone-on`, every E case): pass when every
BUDGET_EXCEED, DMISS and MIT_VIOLATION line of timpani-o names the task (not a number) and has
`node_time_ns` above 0 (O `o_fault_identity_ok` = `o_fault_identity_lines`). Every task of these
cases is bound. `record` on an old tree, and when there is no such line. With `tree_kind=unknown`
(`E-l2only`) it is judged when a judged line has a node time (only the P1 timpani-o prints it);
without any judged line the reason is `no_fault_line_of_a_judged_type` (section 13.2).
A hash line after the STOP of `E-stop` (task unbound) fails the check: read it by hand. Recorded per type 1, 2
and 4: `o_fault_type_<t>_tasks` and `o_fault_type_<t>_node_time_ns_last`. `o_stats.txt` also has
`o_fault_type_<t>_task_counts`, the lines of each task as `<task>:<n>` (`none` without one).

**New cases.** They are not in the run order of a series, so series B, E and S run as before on
the old trees. Run each with `r_case.py` (section 9.5), then the summary of its series lists it:

```bash
sudo -n env "PATH=$PATH" python3 $HOME/t26s2/tools/scripts/target-verify/r_case.py --device <d> --case E-l2only --rep 1
sudo -n env "PATH=$PATH" python3 $HOME/t26s2/tools/scripts/target-verify/r_case.py --device <d> --case B-late --rep 1
sudo -n env "PATH=$PATH" python3 $HOME/t26s2/tools/scripts/target-verify/r_case.py --device <d> --case B-late-t --rep 1
python3 $HOME/t26s2/tools/scripts/target-verify/r_summary.py --device <d> --series E
python3 $HOME/t26s2/tools/scripts/target-verify/r_summary.py --device <d> --series B
```

| Case | Like | Difference | Checks |
|:--|:--|:--|:--|
| `E-l2only` | `E-norm` | workload `r_data/wl_l2only.yaml` (`cbs_task` only: period 18000, runtime 2000, deadline 5000, `max_dmiss` 2); no producer, no TT task; layout L-1 (section 13.3) | those of `E-norm`; `check_tt_last_cpu` is `record` (no TT task); `check_cbs_cpu_is_table_cpu` |
| `B-late` | `B-norm-on` | the applications start 5 s after the table was applied (`Limits.late_app_delay_s`) | the normal checks, `check_late_binding`, `check_late_table_applied` |
| `B-late-t` | `B-late` | layout L-T in place of L-C (section 13.4) | those of `B-late`, `check_cbs_cpu_is_table_cpu` |

`B-late` start order: fault sink, timpani-o, `scx_watch.py`, timpani-n, `mock_pullpiri.py`; then
`table_first` waits for `TableApplied ... success=1` at timpani-o and
`[main] Table applied with unresolved task(s): ` at timpani-n; 5 s later consumer, producer,
placement and S0; then `late_binding` waits (10 s) for
`[main] Late binding done: unresolved=-` after the start of the last application, with the
registration lines. That line is T0 (no second TableApplied comes). Keys: `late_table_applied_ok`,
`late_table_applied_unix`, `late_unresolved_lines`, `late_found_lines`, `late_done_unix`,
`late_done_after_app_s`, `late_order_ok`. `check_late_binding` passes when there is one
unresolved line, at least one `[main] Late binding: found ` line, the order is unresolved, found,
done, and the done line came 0 to 3 s after the start of the last application.
`check_late_table_applied` passes on `late_table_applied_ok=1`. On an old tree timpani-n fails
the apply of a table without its tasks, so `B-late` ends at `table_first` (`setup_failed`).

**`p_reject.py`** (not a runner case; nothing else of TIMPANI may run):

```bash
python3 $HOME/t26s2/tools/scripts/target-verify/p_reject.py --device <d> --out-dir $HOME/t26s2/out/p_reject_<d>
```

It starts timpani-o with the node file of the device and sends, with `mock_pullpiri.py`:
`wl_bad_deadline.yaml` (deadline 20000 above period 18000: `PARAM_INVALID`), `wl_over_util.yaml`
(runtime 17000, period and deadline 18000: 0.94, above the 0.78 an L2 task may use on one CPU:
`UTIL_EXCEEDED`), `wl_l2only.yaml` (accepted), `wl_over_util.yaml` again as an update of the
accepted workload (`UTIL_EXCEEDED`), and `wl_kept_probe.yaml` (`cbs_task` under another
workload_id: `PARAM_INVALID` because the name is still stored). One line per file:
`step= file= workload= mock_exit= reason= expected= result=`. Then `kept` (the probe was refused
with `task name already used by workload 'verify_wl_cbs'`: the accepted workload is still
stored), `not_kept` (the probe was accepted) or `kept_unknown`, and
`p_reject_done steps= pass= fail= kept= o_log=`. No request reads the stored state of timpani-o,
so the probe is the only way to see it from outside. Exit 0 all as expected and kept, 1
otherwise, 2 usage (the out directory exists), 3 timpani-o did not start or a file is missing.
It stops timpani-o (SIGTERM, then SIGKILL) and writes only into the out directory.

**`p_rt_syscalls.py`**: version 2, section 13.1.

## 13. P1 re-run: tool changes after the first P1 run

The first run of the P1 order (source `e15c350`, tools `f1ecfe7`) showed four errors or limits
of these tools (verdict sections 3.1 to 3.4). The source under test was the same
(`r_config.CODE_COMMIT` stayed `e15c350` for that re-run; the run of 2026-12-14 used `6d81e41`,
which is `e15c350` plus the commit `50cbfd7`, one DMISS report per workload; the pin is now
`0b50297`, section 14). The series B, E and S and the other cases do not
change, except for the key `cbs_task_expected_cpus_S0` to `_S3` that every run with `cbs_task`
now writes into `result.txt` (no other case judges it).

### 13.1 `p_rt_syscalls.py` version 2

Version 1 traced only `write`, `sendto`, `socket` and `close` (`strace -c -e trace=...`).
strace writes no table when it counted no call, so a quiet thread looked like a failed trace
(`result=error` on all three devices), and the tool deleted the strace outputs.

Version 2 traces every system call of each thread (`strace -c -o <file> -p <tid>`, no `-e`, no
`-f`) for 10 s. `tt_task` and `cbs_task` wait in a `futex` call every period or Event, so a table
exists whenever the trace worked: "table present" is the control of the trace.

```bash
sudo python3 $HOME/t26s2/tools/scripts/target-verify/p_rt_syscalls.py --producer-pid <pid> --consumer-pid <pid> --out-dir <new dir>
```

`--out-dir` is required and must not exist; the tool creates it (with its parents) and writes
only there: `strace_tt_task.txt`, `strace_cbs_task.txt` (the strace outputs, kept) and
`result.txt` (the printed lines). It prints:

```
tool=p_rt_syscalls tool_version=2 trace_s=10
thread=tt_task pid=<pid> tid=<tid> write=<n> sendto=<n> socket=<n> close=<n> other_io=<n> total_calls=<n> calls=<name>:<n>,... result=pass|fail|error[ detail=<why>]
thread=cbs_task ...
```

- `other_io` is the sum of `writev`, `pwrite64`, `pwritev`, `sendmsg`, `sendmmsg`, `connect`,
  `openat` and `open`. `calls` lists every row of the table, most frequent first (a record).
- `pass`: a table with `total_calls` at least 1, and `write`, `sendto`, `socket`, `close` and
  `other_io` all 0. `fail`: one of them above 0.
- `error`: no readable table. The keys are `n/a` and the detail is
  `no_table:the_thread_made_no_call_or_the_trace_failed,strace_exit_<n>`
  (`empty_table:total_calls_0,...` for a table without a call). The table is read strictly:
  header, dashed line, rows, dashed line, a `total` row equal to the sum of the rows, nothing
  after it. Lines before the header are ignored; `% time` may be `nan` or `-nan` (not judged).
  Anything else is `error`; the kept strace output shows what strace wrote.
- Exit status: 0 both threads pass, 1 a count is not 0 (also when the other thread is an
  error), 2 usage, `--out-dir` exists, a thread not found or no table, 3 strace is not installed.
  strace's own error text (for example no permission to attach) is shown on the terminal.

### 13.2 A case without a time-triggered task

`registered_tids_ok` asks only for the tasks of the workload: in `E-l2only` only for the thread
id and CPU of `cbs_task` (this was already so). The failed `check_registered_tids` of the first
run came from the CPU: timpani-n registered `cbs_task` on CPU 31 / 3, the case expected 30 / 2
(section 13.3). `tree_kind` stays `unknown` (no FCW application). With `tree_kind=unknown` and no
fault line of a judged type, `check_fault_identity` is `record` with the reason
`no_fault_line_of_a_judged_type` (it said `old_tree:...` before).

### 13.3 `E-l2only` on layout L-1, new check `check_cbs_cpu_is_table_cpu`

Without a time-triggered task timpani-o places `cbs_task` on the first CPU of the node file
(worst-fit, ties to the first CPU), so with L-C (`[31, 30]`, `[3, 2]`) it chose 31 / 3, while the
runner pinned the thread to 30 / 2, and `check_placement` compared with that pin. `E-l2only` now
uses L-1 (`nodes_x86_one.yaml` `[31]`, `nodes_rpi_one.yaml` `[3]`): timpani-o can only choose
31 / 3, the runner pins `cbs_task` there, and the other threads of evttask (`evttask`,
`evt_poster`) are on 30 / 2. timpani-o is ready on `Available CPUs: [31]` / `[3]`.

`check_cbs_cpu_is_table_cpu` (only `E-l2only`, `B-late-t` and `E-olost`) passes when R `n_cbs_cpu` (the
CPU of timpani-n's line `Registered CBS task in BPF: cbs_task ... cpu=<n>`) is one CPU and
equals each of R `cbs_task_expected_cpus_S0` to `_S3` (the CPU list the runner expects for
`cbs_task` in that snapshot, `n/a` for a snapshot not taken). A missing key fails it. With
`check_placement` (the thread had exactly that CPU list in every snapshot) and
`check_registered_tids` it shows the task on the CPU of the table. `n_cbs_cpu` is recorded in
both rows. In the rows of the first run the check fails (`missing=` names the expected keys).

### 13.4 Case `B-late-t`

`B-late` with layout L-T in place of L-C. Everything else is the same: build `n-on-norm`,
workload `wl_both.yaml`, window 60 s, start order and late binding steps of section 12.

Why (verdict 3.1): in `B-late` on `a` one MIT violation was seen without an injected fault. L-C
pins both application processes with all their unregistered threads to the CPU of `tt_task`:
the sender `radar_tx`, the receive thread of `fcw_consumer` (it stamps the Event arrival time),
the log thread `fcw_log` and the main threads. That placement cannot be told apart from a cause
in the code. L-T moves these threads to the CPU of `cbs_task` (30 / 2); `tt_task` stays alone on
31 / 3.

| Device | `tt_task` | `cbs_task` | `radar_tx`, `fcw_log`, receive and main threads | Node file |
|:--|:--|:--|:--|:--|
| `a` | 31 | 30 | 30 | `nodes_x86.yaml`, `available_cpus: [31, 30]` |
| `b1`, `b2` | 3 | 2 | 2 | `nodes_rpi.yaml`, `available_cpus: [3, 2]` |

The applications run in the cgroup `rt-isolated/t26r`, inside the isolated cpuset partition, so
their threads can only be on isolated CPUs: 24-31 on `a`, 2-3 on `b1` and `b2`. On the Raspberry
Pis the other threads are therefore either on the CPU of `tt_task` (L-C) or on the CPU of
`cbs_task` (L-T); there is no third place. The three devices use L-T alike. The helper threads
get the roles `producer_tx` and `consumer_log` and the expected CPU of the other unregistered
threads, as in section 12.

`B-late-t` is run alone with `r_case.py --case B-late-t --rep 1`; it is not in the run order of
series B. `r_summary.py --series B` lists it with the checks of `B-late` plus
`check_cbs_cpu_is_table_cpu`.

### 13.5 What only a device run shows

- The table of the real strace (6.8 on `a` and `b1`, 6.13 on `b2`) without `-e`, and that both
  threads made calls in the 10 s.
- That timpani-o really places `cbs_task` on 31 / 3 with the one-CPU node file and no TT task,
  and that the L2 path of timpani-n works there.
- Whether an MIT violation appears in `B-late-t`. One run says nothing about how often.

## 14. History and commit names

The tools were written on branches of issue #53 that are deleted on the remote. This section is
history: it keeps what a reader of this file and of the comments in the tools needs from that
time. The present state is the paragraph at the top.

### 14.1 From the last target run to the baseline

The last target run (2026-12-14, devices `a`, `b1` and `b2`, all checks pass) built the source
`6d81e41`. That commit was the head of an integration branch and cannot be fetched any more. Its
changes are in `develop_1.0` (PR #104 and PR #105). The baseline `a912c6b` differs from it as
follows:

| Part | Difference | What it means for a run |
|:--|:--|:--|
| `timpani-n/src`, `timpani-o/src`, the proto files, the sources and CMake files of `examples/someip`, `sample-apps/src/evttask.c`, `scripts/mock_pullpiri.py`, `scripts/mock_pullpiri.yaml` | none | timpani-n and timpani-o are built from the same sources. The log lines, ports, thread names and shared memory objects that the tools read are the same |
| `sample-apps/src/libttsched.c`, `libttsched.h` (PR #89) | data validation and the feature 009 mapping | `build/ex/libtimpani_rt.so` is built from this file, so `tt_task` of `mock_radar_producer` runs new library code. `ttsched_init()` now also tries to open `/timpani_evt` and `/timpani_data`; it creates neither |
| `sample-apps/src/libtimpani_evt.c`, `timpani_evt.h`, `timpani_protocol_exclusion.h` (PR #89) | `timpani_evt_init()` probes `/timpani_ttsched` and `/timpani_data` read-only; a wait returns `TIMPANI_EVT_E_STATE` if the same task is bound to the 009 protocol | `cbs_task` of `fcw_consumer` and of `evttask` runs new library code |
| `sample-apps/CMakeLists.txt` (PR #89) | new target `datatask`; two test programs behind `BUILD_TESTS` | The build command of section 10 (`--target evttask`) is unchanged |
| Unit tests of timpani-n and timpani-o (PR #94) | more test cases in programs that were there | The number of test programs (`add_test`) is the same: timpani-n 18 in `tests/`, 6 in `test/` and 5 in its top `CMakeLists.txt`; timpani-o 9 in `tests/` |
| `examples/someip/README.md`, `timpani-o/README.md`, the container scripts | text and the registry path | none |

What only a target run on `develop_1.0` can show:

- that `build/ex` and `build/sa` build on the three devices with the new library sources;
- the series B and E results, and the P1 cases of section 12, with the new library code in the
  applications;
- `p_rt_syscalls.py`: by reading of the code the new probes open their files in the init calls
  and not in the wait of a running task, so `tt_task` and `cbs_task` should still show no `openat`
  and no `close` in the 10 s; no device has confirmed it.

The source `44ef9fe` (an earlier pin) is `a912c6b` with three pull requests merged. timpani-o, the proto
files, the BPF programs and the libraries are the same. What the table above says about `a912c6b`
holds for it too. timpani-n has 21 test programs in `tests/` (18 in `a912c6b`). New for a run:

| Pull request | What a log of a run can show | What it means for the cases |
|:--|:--|:--|
| #121 (`25716fa`) | `[main] Fault report not sent: type=<T> task=<t> workload_hash=0x<h> task_hash=0x<h> reason=<NOT_CONNECTED, WRITE_FAILED or NO_STREAM>`: a report did not go out. `[FaultMonitor] Dmiss not reported: ...: workload already reported a deadline miss`: a TT miss over the limit after the report of its workload; before, such a miss wrote no line | No rule of the runner reads either line as a failure. They are counted (`fault_reports_not_sent`, `tt_dmiss_not_reported`, section 4). `E-olost` is for the first one (section 16) |
| #122 (`2b75c7e`) | `[main] L2 task not bound: ...` | Section 15 |
| #128 (`3191a5a`) | `memory locked: mlockall(MCL_CURRENT \| MCL_FUTURE)` after the prefix `[main]` (timpani-n), `[mock_radar_producer]`, `[fcw]` or `evttask:`. A program that cannot lock its memory ends at start; the runner starts all of them as root | Counted per program in `result.txt`: `memory_locked_lines_n`, `memory_locked_lines_producer`, `memory_locked_lines_consumer`. 1 is expected for each started program of a source with #128, 0 for one without it (`a0e6e8d`, `a912c6b`), `n/a` for one that was not started. A record of every B and E case, not judged |

### 14.2 Commit names

Line references in the comments of the tools (`file:line at <commit>`) give the line numbers of
the commit they name.

| Name | What it is | In `develop_1.0` |
|:--|:--|:--|
| `a912c6b` | The baseline | yes |
| `0b50297` | `a0e6e8d` plus the memory lock (`3191a5a`). The pinned source | no, it is a merge for verification only |
| `a0e6e8d` | Head of PR #127: feature 013 merged with `develop_1.0` at `98a2a98` | not yet |
| `98a2a98` | `develop_1.0` with PR #114, #118, #119, #121 to #126 and #129 | yes |
| `4ae62c2` | Feature 013 before that merge (`b7e6770`) plus the memory lock (`3191a5a`) on `a912c6b` | no |
| `44ef9fe` | `a912c6b` plus PR #121, PR #122 and PR #128 | no, it was a merge for one order |
| `25716fa` | `a912c6b` plus the retry of an unsent DMISS report, head of PR #121 | yes |
| `2b75c7e` | `a912c6b` plus the allowed-CPU check, head of PR #122 | yes |
| `3191a5a` | `a912c6b` plus the memory lock, head of PR #128 | not yet |
| `ac9ba39` | timpani-n with the backup replenisher (PR #85). Line references of the runner | yes |
| `1678138` | The Event core on top of `ac9ba39`. Line references of the series E tools | no. Its changes came with PR #87, where some line numbers differ |
| `581bb2e` | Head of PR #87. The `pr` tree of the series S run | yes |
| `2487a60` | develop_1.0 before PR #87. The `dev` tree of series S | yes |
| `e15c350` | The P1 basic units with the Event sample. Source of the first P1 run | no |
| `50cbfd7` | One DMISS report per workload, head of PR #104 | yes |
| `6d81e41` | `e15c350` plus `50cbfd7`. Source of the last target run | no |
| `f1ecfe7` | Tools commit of the first P1 run | no |

`runner.md`, `NOTES`, "design" with a letter, `D-<n>`, `C-<n>` and `OPEN-<n>` in the comments
name the design notes of the tools. They are not files of this repository. "Verdict" names a
verdict comment on issue #53.

## 15. Case `E-cpuset`: allowed-CPU check before an L2 task is bound

Since PR #122 (`2b75c7e`, part of the pinned source) timpani-n binds an L2 task only when its
thread may run on the CPU of the table (SRS-008 FR-N-033, AC-008-19). If not, it writes one error
line per task and cause, leaves the thread as it is, and binds it by the late binding scan (1 s)
once the thread may run there. `E-cpuset` shows both halves. It is `E-norm` with one difference: evttask starts outside
the isolated cpuset, and the runner moves it in later. Build `n-on-norm`, layout L-C,
`wl_both.yaml`, window 30 s. Build as in section 10. It is not in the run order of a series:

```bash
sudo -n env "PATH=$PATH" python3 $HOME/t26s2/tools/scripts/target-verify/r_case.py --device <d> --case E-cpuset --rep 1
python3 $HOME/t26s2/tools/scripts/target-verify/r_summary.py --device <d> --series E
```

### 15.1 Steps

A missed step gives `result=setup_failed` with the step name as `reason`; the stop path always
runs.

| Step | What |
|:--|:--|
| `consumer`, `producer`, `placement_move` | evttask starts as a plain child: not in `rt-isolated/t26r`, no affinity call, so it has the CPUs of the runner (a pre-check refuses a runner that may use an isolated CPU). Producer and `tt_task` as in `E-norm` |
| `scx`, `n`, `mock` | As in `E-norm` |
| `blocked` (20 s) | Waits for one `TableApplied ... success=1` at timpani-o for each table timpani-n has received (timpani-o can push a table with the TT workload alone first) and, at timpani-n, `[main] Table applied with unresolved task(s): cbs_task` and `[main] L2 task not bound: task=cbs_task cpu=<CBS CPU> allowed=<list> reason=CPU_NOT_ALLOWED`. A CBS registration line ends the step at once |
| `blocked_hold` | Holds 5 s (`Limits.cpuset_hold_s`, five scans), then reads the facts below. A wrong fact, or a `success=0` at timpani-o, fails the step and is named in `setup_failed_detail` |
| `cpuset_move` | Writes the pid of evttask to `cgroup.procs` of the run cgroup, then pins `cbs_task` to the CBS CPU first and the other two threads to the TT CPU |
| `placement_S0` | Snapshot S0 with the rules of every case |
| `cpuset_binding` (10 s) | Waits for `Late binding: found` with `cbs_task`, the CBS registration line and `Late binding done: unresolved=-`, in this order. The done line is T0 |

Then S1, the window, S2, S3 and the stop path of series E.

### 15.2 Keys and checks

Keys of `result.txt`, facts at the end of the hold: `cpuset_cbs_cpu` (the CBS CPU of the layout),
`cpuset_unresolved`, `cpuset_not_bound_lines`, `cpuset_not_bound_cpu`,
`cpuset_not_bound_allowed`, `cpuset_not_bound_reason`, `cpuset_found_lines`,
`cpuset_cbs_registered_lines`, `cpuset_evt_activated_lines` (lines `[main] Activated L2 Event
source cbs_task`), `cpuset_cbs_policy`, `cpuset_cbs_allowed` (read with `sched_getaffinity`, the
call of timpani-n), `cpuset_tt_registered_lines`, `cpuset_tt_policy`.
After the move: `cpuset_move_start_unix`, `cpuset_move_end_unix`,
`cpuset_found_before_move_lines`, `cpuset_found_unix`, `cpuset_registered_unix`,
`cpuset_done_unix`, `cpuset_done_after_move_s` (from the last pin; it can be below 0, see below).

| Check | Cases | Passes when |
|:--|:--|:--|
| `check_l2_blocked` | `E-cpuset` | One "not bound" line with the CBS CPU and `CPU_NOT_ALLOWED`; only `cbs_task` unresolved; no `Late binding: found` line; no CBS registration line; no activation line of its Event source; `cbs_task` not SCHED_EXT (policy 7); its CPU list equals the one in the line and does not have the CBS CPU; `tt_task` registered and SCHED_EXT |
| `check_l2_bound_after_move` | `E-cpuset` | No found line before the move; found, registered and done in this order after the move began; done at most 3 s after the last pin |
| `check_l2_not_bound` | every B and E case | N `l2_not_bound_lines` is 0 in `E-norm`, `B-late-t` and `E-olost` and 1 in `E-cpuset`; `record` in the others. In `B-late` (L-C) `cbs_task` is on the TT CPU until the runner pins it, so the line can appear there |
| `check_late_found_count` | every B and E case | N `late_binding_found_lines` is 0 in `E-norm`, 1 in `E-cpuset`, 1 or 2 in `B-late-t` and `E-olost` (one scan can find both applications, or two scans one each); `record` in the others. More lines mean that timpani-n goes on applying the table after the binding |

The cgroup move alone already allows `cbs_task` on every isolated CPU, so a scan between the
move and the last pin binds it a moment earlier. That is a good run.

Records: `cpuset_cbs_allowed_proc` (the same list from `/proc`; it can have more CPUs, because it
also names CPUs that are not online), and the DMISS lines of `tt_task` in the 3 s before and
after the found line, `cpuset_tt_dmiss_3s_before` and `cpuset_tt_dmiss_3s_after`. The late
binding applies the whole table again, so the TT slots are written again too; these two numbers
record what that does to `tt_task`. They are not judged. After a `Threshold exceeded` line a
workload prints no more of these DMISS lines until the next apply (`Dmiss not reported:` is not
counted here).

### 15.3 The checks of `E-norm` in this case

All of them are applied unchanged. Where the late binding could have broken one:

| Rule | Why it holds |
|:--|:--|
| Posts before the binding | They are rejected `E_INACTIVE` and are no arrivals. `E-norm` has them too, only fewer. `check_evt_post_sum` counts them by reason; no check of `E-norm` limits them |
| `check_evt_posts_min` | Counts from the first `Activated` line, which comes with the binding |
| `check_evt_posts_max` | Counts from the start of evttask; the poster keeps its period also outside the cpuset |
| `check_evt_binding`, `check_evt_source_state` | The source was never active before, so this is bind generation 1, and nothing is deactivated |
| `check_registered_tids` | The TT registration line comes twice with the same thread id; distinct ids are counted |
| `check_tt_dmiss_window` | The window starts 10 s after T0, and the second `Received table` line resets the threshold count |
| `check_n_replenisher` | Reads the last `watches` line, 1 after the second apply |
| `check_placement`, migrations, foreign threads | S0 is taken after the move, and the deltas are S1 to S3, both after the binding |
| `check_late_binding` and the `late_*` keys | Only for `B-late` and `B-late-t`; this case has its own keys |

One limit is the same as in `E-norm`. An unbound worker looks at its source every 10 ms
(`EVT_BACKOFF_NS` in `sample-apps/src/libtimpani_evt.c`), which is longer than D = 5 ms, and
posts are accepted from the activation on. So the first Event after the binding can be taken too
late, and `check_evt_no_dmiss` then fails with correct code. Expect this in about 6 % of the runs
of `E-norm` and of `E-cpuset`: with 0.5 ms of work the Job is late when the worker still sleeps
more than 4.5 ms, which with uniform phases and a period of 25 ms is 5.5² / (2 × 10 × 25). That
is a calculation, not a measurement. The check stays as it is. Read a failure this way:

- `evt_cnt_missed=1` and the record `evt_first_dmiss_after_active_s` below 0.2 (the time from the
  activation of the source to the first line `[EvtFaultPoller] L2 dmiss: task=cbs_task dmiss=1`;
  the poller looks every 100 ms): the start effect above, not an error of the allowed-CPU check.
- Anything else, that is more misses or a later one: a finding.

To repeat the case, first move its run directory out of `out/r` (the runner takes rep 1 only and
refuses an existing directory), keep it, and report both runs.

### 15.4 What only a device run shows

- That a thread started by the runner really has no isolated CPU, and that a write to
  `cgroup.procs` gives all three threads the isolated CPUs.
- That the found line comes within 3 s of the move, and what the second apply does to `tt_task`.
- That the first Events after the binding cause no DMISS or MIT violation.

## 16. Case `E-olost`: a DMISS report while timpani-o is gone

timpani-n reports a deadline miss once per workload. Before PR #121 a report that could not be
sent still counted as the one report: when timpani-o was gone at that moment, the workload was never
reported until a new table. Now an unsent report writes a line and the next miss over the limit
reports again. `E-olost` shows it: timpani-o is ended, both tasks miss their deadlines without it,
a second timpani-o starts, and each workload must then be reported exactly once.

The process must end. A second timpani-o has no schedule and sends no table; one that lived on
would send its table again, which resets the miss counts and would bring the report by itself.

Build `n-on-norm`, layout L-T, `wl_both.yaml`, window 15 s. evttask has the options of `E-miss`
(every 10th Job burns 8 ms, D = 5 ms); the producer has `--tt-overrun-ms 25`, so every Job of
`tt_task` ends after its 20 ms deadline. Layout L-T as in `B-late-t`: `cbs_task` starts on its own
CPU, so the late binding writes no `L2 task not bound` line. It needs the builds of section 10 and
`build/ex`, and is not in the run order of a series:

```bash
sudo -n env "PATH=$PATH" python3 $HOME/t26s2/tools/scripts/target-verify/r_case.py --device <d> --case E-olost --rep 1
python3 $HOME/t26s2/tools/scripts/target-verify/r_summary.py --device <d> --series E
```

### 16.1 Steps

A missed step gives `result=setup_failed` with the step name as `reason`; the stop path always
runs. The time in brackets is the limit.

| Step | What |
|:--|:--|
| `sink`, `o`, `scx`, `n`, `mock` | As in `B-late`: no application runs yet |
| `olost_table` (20 s) | Waits for `[main] Table applied with unresolved task(s): cbs_task,tt_task` and one `TableApplied ... success=1` for each table timpani-n has received |
| `olost_kill` (10 s) | SIGKILL to timpani-o no. 1 (`o.log` ends here), then waits for `[NodeClient] Connection lost` in `n.log` |
| `consumer`, `producer`, `placement_move`, `placement_S0` | evttask starts on the CPU of `cbs_task`, the producer on the CPU of `tt_task`; then the main thread and `radar_tx` of the producer move to the CPU of `cbs_task` (L-T) |
| `olost_binding` (10 s) | Waits for the registration lines of both tasks and `[main] Late binding done: unresolved=-` |
| `olost_unsent` (20 s) | Waits for one `[main] Fault report not sent: type=DMISS task=<task>` line of `tt_task` and one of `cbs_task` |
| `olost_hold` | Until 5 s after the later one of the two |
| `olost_restart` (20 s) | Starts timpani-o no. 2 with the same command, log `o2.log`, and waits until it listens |
| `olost_reconnect` (150 s) | Waits for `[Orchestrator] Node connected: t26s2` in `o2.log`. Its stamp is T0. timpani-n tries at about 1, 3, 7, 15, 31 s after the kill and then every 30 s, and the gRPC channel has its own growing pause, so about 15 s, 31 s or 61 s after the kill is expected. `r_case_olost.py` derives the limit |

The producer starts on the CPU of `tt_task`, other than in `B-late-t`, because timpani-n already has
the table and its 1 s scan can bind a task before the runner has placed it. Bound while it may only
run on the other CPU, `tt_task` can end the scheduler (timpani-n checks the allowed CPUs of an L2
task only). And the start of the producer (libraries, memory lock) would hold the CPU of a
`cbs_task` that is already bound and throttled, which can fail `check_n_kick_slowed`.

The window starts at T0, not 10 s later: the reports come right after the connection. Then S1, S2
(middle of the window), S3 and the stop path of series E, which stops timpani-o no. 2 (`o2_*` keys).
timpani-n can need up to 30 s for SIGINT while it is not connected: its connection thread sleeps
between two tries.

### 16.2 Keys and checks

Keys of `result.txt`, written by the stop path from the complete logs (`r_olost_facts.py`).
`<p>` is `tt` or `cbs`; an attempt is a report that timpani-n wanted to send.

| Key | Meaning |
|:--|:--|
| `olost_kill_unix`, `olost_lost_unix`, `olost_restart_unix`, `olost_connected_unix` | Times of the kill, the first `Connection lost`, the second start, the connection. `olost_connected_after_kill_s`, `olost_connected_after_restart_s`: spans. `olost_lost_lines`: tries that ended |
| `olost_kill_signal`, `olost_kill_exit_status` | `SIGKILL`, `-9`. There is no `o_exit_status` in this case |
| `olost_<p>_unsent`, `olost_<p>_unsent_in_outage` | Unsent DMISS reports of the task: all, and those between kill and restart. `olost_<p>_unsent_not_connected`, `_write_failed`, `_no_stream`: by reason. `_first_unix`, `_last_unix`: stamps |
| `olost_<p>_attempts`, `olost_<p>_attempts_after_report` | Attempts of the task: all, and those with a higher miss count than the report that arrived |
| `olost_<p>_o2_dmiss`, `olost_<p>_sink_dmiss` (`_counts`) | DMISS of the task at timpani-o no. 2 and at the sink (there with its workload), and their miss counts. `olost_<p>_report_unix`, `_report_after_connect_s`, `_sink_after_connect_s`: times |
| `olost_o2_dmiss_all`, `olost_sink_dmiss_all`, `olost_sink_dmiss_before_restart` | Every DMISS there, and those at the sink before the second start |
| `olost_tables_before_kill`, `olost_tables_after_kill` | Tables from timpani-o: `Received table` lines without those of the late binding, which applies the stored table again |
| `olost_o2_push_lines`, `olost_o2_table_applied_lines` | Table lines in `o2.log` |
| `olost_unsent_lines`, `olost_budget_unsent`, `olost_mit_unsent` | Unsent reports of every type, and of BUDGET_EXCEED and MIT_VIOLATION |

| Check | Passes when |
|:--|:--|
| `check_olost_unsent` | Both tasks have an unsent DMISS report between kill and restart, and each has one of the three reasons |
| `check_olost_none_before_restart` | No DMISS at the sink before timpani-o no. 2 was started |
| `check_olost_reported_once` | Exactly one DMISS of `tt_task` (`fcw_producer_tt`) and one of `cbs_task` (`verify_wl_cbs`), at timpani-o no. 2 and at the sink, with the same miss count, and no other DMISS |
| `check_olost_unsent_ended` | No attempt after the report of the workload (so no unsent line either), and 0 <= unsent + 1 - attempts <= 3. More attempts than unsent + 1 never pass; up to 3 fewer are allowed, because two threads of timpani-n write the attempt lines in pieces and two lines of the same moment can be mixed |
| `check_olost_no_new_table` | No table after the kill, no table line in `o2.log`, and 1 or 2 tables before the kill. `mock_pullpiri.py` sends the two workloads in two calls, so timpani-o can send the first one alone and then both |

The other checks are those of `E-miss`, with these differences. Every `O` key is read from
`o2_stats.txt`, and `evt_stats.txt` from `o2.log`: the first timpani-o ended before an application
ran, so it has no fault line.

| Check | Difference |
|:--|:--|
| `check_sink_faults` | The unsent reports are taken off, and up to 3 mixed lines are allowed: -3 <= N `faults_forwarded` + E `n_l2_reports` - R `olost_unsent_lines` - E `sink_faults_all` <= 3 |
| `check_evt_dmiss_count` | Without the lines of timpani-n, which list every attempt |
| `check_tt_dmiss_window` | record: every Job of `tt_task` misses on purpose |
| `check_evt_dmiss_once`, `check_evt_o_reports` | record: the reports of the outage are not sent; the `check_olost_` checks judge them |
| `check_evt_no_mit` | record: MIT reports are not the subject of this case (`n_mit_reports`, `o_l2_mit`) |
| `check_evt_posts_min` | record: its tolerance is made for 30 s, and here the source is active for the outage too. `evt_posts_margin` shows the number |
| `check_l2_not_bound`, `check_late_found_count`, `check_cbs_cpu_is_table_cpu` | As in `B-late-t` |

On `b2` the throttling checks are records, as for `E-miss`.

### 16.3 What only a device run shows

- That the closed connection is seen at once, how long the connection to timpani-o no. 2 takes, and
  that timpani-o no. 2 can listen on the ports right after the kill.
- Which reasons other than `NOT_CONNECTED` appear: a report during a try can meet `WRITE_FAILED`.
- That a report that gRPC accepted for sending really arrives. No report is made before the kill (the
  applications start after it), so this can only concern a report made during one of the tries. Then
  timpani-n sees it as sent: `check_olost_reported_once` fails, the attempts of the task stop before
  `olost_connected_unix`, and there is one attempt more than unsent lines.
- That `tt_task` with 25 ms more work per Job and the event-driven task on the other CPU keep the
  placement checks and the scheduler checks clean over the whole outage.

## 17. `svc_check.py`: timpani-n under its systemd unit

PR #128 locks all memory of timpani-n at start (`mlockall(MCL_CURRENT | MCL_FUTURE)`) and adds
`CAP_IPC_LOCK` to `timpani-n/timpani-n.service`. The runner starts timpani-n as a plain root
process, so it does not show whether the daemon starts with the capability set and the hardening
of the unit, and whether `MemoryMax=512M` and `TasksMax=64` still fit when every thread stack is
locked. This tool shows that. It is not a case of the runner and has no row in `r_summary.py`.

```bash
sudo -n env "PATH=$PATH" python3 $HOME/t26s2/tools/scripts/target-verify/svc_check.py --device <d> --out $HOME/t26s2/out/svc
```

It needs `build/n-on-norm/timpani-n`, `build/o/timpani-o` and the source tree. `--out` must not
exist; its parent must. A refused start (exit 3) leaves only `svc_result.txt` there, and the same
command can then be given again. The tool takes the lock of the runner, so no case runs beside it.

### 17.1 Steps

| Step | What |
|:--|:--|
| pre-checks | From section 9.4: `not_root`, `kernel_release`, `isolated_set`, `lock_held`, `sched_ext_state`, `our_process_running`, `task_thread_name_in_use`, `port_in_use`, `shm_exists`, `source_commit`, `tools_location`, `venv`, `runner_on_isolated_cpu`. With a content of its own: `missing_file`, `missing_program` (`systemctl`, `journalctl`, `ldd`, `stdbuf`), `build_config` (`n-on-norm`). New: `out_dir`, `no_systemd`, `left_over` |
| `install` | Makes `/opt/t26svc` with the binary and a copy of `timpani-n.conf` (`NODE_ID=t26s2`), and `/run/systemd/system/t26-timpani-n.service`: the unit of the source with only the `ExecStart` and the `EnvironmentFile` path changed. The place is `/opt` because `ProtectHome` hides `$HOME`, `PrivateTmp` hides `/tmp`, and `/run` can be mounted `noexec` |
| `copy` | Runs `ldd` on the copy and `/opt/t26svc/timpani-n -V` (prints the version only). A copy that does not run, or a library of it under `$HOME`, would fail in the unit for a reason that is not the unit: `setup_failed` |
| `o` | Starts timpani-o as the runner does, without a fault sink |
| `daemon_reload` | `systemctl daemon-reload`, then the isolated CPUs must still be those of the device |
| start | `systemctl start`, then at most 30 s until the unit is `active`/`running`, sched_ext is `enabled` with ops `timpani`, and timpani-o has printed `Node connected`. If the unit is not ready, the isolated CPUs are looked at again: lost ones give `setup_failed reason=isolation` |
| `mock` | Sends `wl_both.yaml` with `mock_pullpiri.py`. No application runs, so both tasks stay unresolved; then at most 20 s until `TableApplied ... success=1` |
| window | 30 s, one sample per second |
| clean-up | In every ending, also after SIGINT, SIGTERM or SIGHUP: `systemctl stop`, journal, runtime unit, `daemon-reload`, `reset-failed`, `/opt/t26svc`, timpani-o, `/dev/shm` objects that a killed timpani-n left (named in `svc_shm_left_by_unit`) |

The tool writes nothing under `/etc` and never names a unit `timpani-n.service`. The unit wants
`network-online.target`: if that target is not active yet, systemd starts it, and `svc_start_s` is
long.

### 17.2 Results

| Last line | Exit | Meaning |
|:--|:--|:--|
| `result=completed` | 0 | The unit was started and watched. **The checks can still say `fail`**: a unit that does not start, starts again and again, or is killed for memory is a result, not an error of the tool |
| `result=setup_failed reason=<step>` | 1 | The question was not reached: `install`, `copy`, `o` (also when timpani-o ends later), `daemon_reload`, `isolation`, `mock`, `interrupted`, `error`, `judge`. The checks are `n/a`, the numbers are kept |
| `result=not_started` | 3 | A pre-check refused; each reason is a line `precheck_failed=<id> <message>` |

Exit 1 with `result=completed` means that something is left: see `svc_left` and `svc_cleanup`.
`cpu_isolation` in `svc_left` means that `/sys/fs/cgroup/cpuset.cpus.isolated` is not the set of the
device any more: restore the isolation before anything else runs. No run has shown this; the tool
looks because systemd manages the same cgroup tree.

To end the tool early: `sudo -n pkill -TERM -f 'target-verify/svc_chec[k][.]py --device <d>'` (it runs as root). It
then stops the unit and cleans up, which can take some minutes.

| Check | `pass` when |
|:--|:--|
| `check_svc_started` | `systemctl start` gave 0 and the unit became ready within 30 s |
| `check_svc_lock` | The journal has `[main] memory locked: mlockall(MCL_CURRENT \| MCL_FUTURE)`, no `... failed:` line, and, for a unit that became ready, `VmLck` was above 0. A daemon that locks its memory and then ends for another reason passes here and fails `check_svc_started`. `n/a` without a readable journal |
| `check_svc_no_restart` | `NRestarts` stayed 0, one main process, running in every sample after the start |
| `check_svc_no_oom` | No `oom-kill` result in the journal or in a sample, and `oom_kill` stayed 0. `n/a` without `memory.events` or without a readable journal |
| `check_svc_table_applied` | At least one `TableApplied` with `success=1`, none with `success=0`. `n/a` if no table was sent |
| `check_svc_memory_fits` | The highest `memory.peak` is below `memory.max`, the limit was never hit (`max` in `memory.events`), no OOM kill. `n/a` without a limit in force, and instead of `pass` when the unit never became ready |
| `check_svc_tasks_fit` | The highest `pids.current` is below `pids.max`, and `max` in `pids.events` stayed 0. `n/a` instead of `pass` when the unit never became ready |
| `check_svc_stop` | `systemctl stop` gave 0, the unit is `inactive` with `Result=success` and exit status 0, and the daemon printed `Shutting down...`. `n/a` if the unit was not running before the stop, or if neither the journal nor `ExecMainCode` shows how it ended |

Read these too; they are not checks. `svc_trouble_lines` counts journal lines about a part of the
daemon that does not work while the daemon runs on (for example `[TimerMaster] shm_open failed`,
`[EvtRuntime] ... not created`); above 0, read those lines in `svc_journal.txt`: the checks can all
say `pass`. `svc_shm_while_running` should name `timpani_ttsched` and `timpani_evt`.
`svc_samples_without_answer` counts looks at which `systemctl show` gave no answer; they are not
judged. `svc_program_commit` is the commit the copied program prints.

`memory.peak` counts everything charged to the unit, also page cache and kernel memory such as BPF
maps; `VmLck` and `VmRSS` are the process alone. After a clean stop systemd can drop the unit and
then shows `ExecMainCode=0`; that is why the shutdown line is part of the check.

`n/a` in both memory checks means that the memory controller is off on that kernel (for example
`cgroup_disable=memory` on its command line), so `MemoryMax` was not in force. Compare
`svc_vmrss_peak_kb` with 524288 (512 MiB) by hand then.

### 17.3 Files

`svc_result.txt`, `svc_samples.txt` (one line per second), `svc_journal.txt`, `svc_threads.txt`
(policy 1 is `SCHED_FIFO`), `svc_limits.txt`, `svc_ldd.txt`, `svc_commands.txt`, `o.log`,
`mock.log`, the unit and conf as used, `unit.diff`, `conf.diff`.

### 17.4 After a SIGKILL of the tool

Only then something stays, and the next start is refused (`our_process_running`, `left_over`):

```bash
sudo -n systemctl stop t26-timpani-n.service; sudo -n rm -f /run/systemd/system/t26-timpani-n.service; sudo -n systemctl daemon-reload; sudo -n systemctl reset-failed t26-timpani-n.service; sudo -n rm -f /opt/t26svc/timpani-n /opt/t26svc/timpani-n.conf; sudo -n rmdir /opt/t26svc; sudo -n pkill -TERM -x timpani-o
```

`reset-failed` may say that the unit is not loaded; that is fine.

## 18. Series D: Deadline Miss Monitor, faults made on purpose (feature 013)

Two cases make `tt_task` miss its deadline and check that timpani-n detects, counts and reports
the misses. The source stays the pinned one; only the TT producer is disturbed. Both cases: build
`n-off-norm`, layout L-C, workload `r_data/wl_both.yaml` (`tt_task` period and deadline 20,000 us,
`max_dmiss` 2), FCW consumer without options, window 30 s (T0+10 s to T0+40 s), one run on each
device.

| Case | Fault | What must be seen |
|:--|:--|:--|
| `D-late` | the producer runs with `--tt-overrun-ms 25` from its start: every TT job needs more CPU time than its deadline allows | no release on time, every release counted as missed, one report |
| `D-hang` | normal start; at the end of the S2 work (S2 is T0+25 s, the work before it takes about 3 s) the runner sends `SIGSTOP` to the producer, so no TT job ends any more while timpani-n goes on with its releases | on time until the freeze, missed after it, one report within 1 s of the freeze |

In `D-hang` the stop path sends `SIGCONT` to the producer after timpani-n has stopped and before
the applications get `SIGINT`, also when the run was interrupted or failed. Keys of `result.txt`:
`freeze_sent_unix`, `resume_sent_unix` (wall clock right before the signal call), or `freeze_error`,
`resume_error` with the reason when a signal could not be sent.

Run the cases one by one, then the summary:

```bash
sudo -n env "PATH=$PATH" python3 $HOME/t26s2/tools/scripts/target-verify/r_case.py --device <d> --case D-late --rep 1
sudo -n env "PATH=$PATH" python3 $HOME/t26s2/tools/scripts/target-verify/r_case.py --device <d> --case D-hang --rep 1
python3 $HOME/t26s2/tools/scripts/target-verify/r_summary.py --device <d> --series D
```

`r_series.py --series D` runs the same two commands in this order and writes
`out/summary_<d>_D.txt`. It has no smoke case, so no smoke rule stops it.

The row has the checks of every B case (section 9.7) without `check_sink_faults`,
`check_cbs_registered` and `check_tt_dmiss_window`, and the checks below. T0 is R `t0_unix`, 10 s
before the window start; the first release comes about 0.5 s after it. A check with a missing key
or an empty interval fails.

| Check | Case | Passes when |
|:--|:--|:--|
| `check_tt_final` | both | N `tt_final_lines=1` |
| `check_tt_identity` | both | 0 <= N `tt_open` <= 2, `tt_closed_by_update` and `tt_unbound` are 0, and `tt_unjudged` is 0 (`D-hang`: at most 1) |
| `check_dmiss_reported_once` | both | one `Threshold exceeded` line, one forwarded fault with a DMISS count, one DMISS line of `tt_task` at timpani-o (O `o_fault_type_1_task_counts`), one DMISS of `fcw_producer_tt` at the sink (`sink_tt_dmiss_reports`) and its count (`sink_tt_dmiss_count`) above `max_dmiss` 2 |
| `check_scan` | both | N `tt_scans` >= 0.9 x 1000 scans/s x (window end - T0) |
| `check_memory_locked` | both | N `memory_locked=1` |
| `check_tt_none_on_time` | `D-late` | N `tt_on_time=0` |
| `check_tt_missed_rate` | `D-late` | N `tt_missed` >= 50 jobs/s x (window end - T0 - 1 s) |
| `check_report_delay` | `D-late` | the `Threshold exceeded` line comes more than 0 s and at most 2 s after T0 |
| `check_freeze` | `D-hang` | both signal times are there, the resume after the freeze |
| `check_tt_on_time_before` | `D-hang` | 50 jobs/s x (freeze - T0 - 1 s) <= N `tt_on_time` <= 50 jobs/s x (freeze - T0) |
| `check_tt_missed_after` | `D-hang` | 50 jobs/s x (window end - freeze) - 2 <= N `tt_missed` <= 50 jobs/s x (resume - freeze) + 4. A freeze after the window end fails |
| `check_no_miss_before_freeze` | `D-hang` | N `tt_dmiss_first_unix` is not before the freeze; otherwise `record` |
| `check_report_delay` | `D-hang` | the `Threshold exceeded` line comes more than 0 s and at most 1 s after the freeze |

How to read it:

- The `tt_*` counters are totals of the whole run, from the first release to the stop of timpani-n.
- After the report further misses are counted on the node and not reported again. A large
  `tt_missed` with one report is the expected result. The count in the report is normally 3 to 7,
  because the misses are handed on every 100 ms; `tt_dmiss_within_limit` is 0 or 1 for that reason.
- **`D-late` does not test the `late` counter.** A job ends about 5 ms or more after its deadline,
  and the monitor scans every 1 ms, so it counts the release as expired before the job ends. Expect
  `tt_late` of about 0. The late path is covered by the unit tests only. The report is sent before
  the window starts.
- `tt_unjudged=1` in `D-hang`: the stop signal hit `tt_task` while it wrote an end record. The
  monitor counts that release as unjudged by design.
- `tt_scan_overrun` is a record. A late scan is a finding about the platform; it changes no count
  of these cases. Stage 1 had 0.
- `check_no_miss_before_freeze=record`: a TT job missed its deadline before the fault. That does not
  show a monitor defect; read `n.log` and `producer.log`. If the limit was passed before the freeze,
  `check_report_delay` fails and the run does not show the case. Report it; whoever ordered the
  run decides whether it is run again.
- `tables_received` above 1: timpani-n got the table again, which clears the miss counts, so a
  second report is correct.
- `sink_minus_dmiss` counts the other reports at the sink, for example MIT_VIOLATION reports of
  `cbs_task`. A DMISS of `cbs_task` is a report of another workload; it is in `sink_type_DMISS` and
  `o_fault_type_1_task_counts` and changes no check.
- If the runner itself was killed, the producer can stay stopped. Continue it with `SIGCONT`
  first, then stop it with `SIGINT`; while it is stopped, only `SIGKILL` ends it.
- `dmiss_report_after_t0_s` (`D-late`) is the time from T0 to the `Threshold exceeded` line.
- `dmiss_first_after_freeze_s` and `dmiss_report_after_freeze_s` (`D-hang`) are the delays from the
  freeze to the two lines of timpani-n, by the runner's stamps.
- `n_mon_*` and `n_all_*` are records of the CPU time that the monitor thread, and timpani-n as a
  whole, used in the window (section 9.5); no check reads them.
