<!--
SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
SPDX-License-Identifier: MIT
-->

# Target verification tools

Tools and rules for verifying TIMPANI on a target machine (x86 RT Linux, Raspberry Pi 5).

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

The tools need `bash`, the usual Linux tools (`ps`, `ss`, `find`, `awk`, `git`, `dmesg`) and
Python 3.9 or later. `recovery_stop.py` also needs the Python environment of
`scripts/mock_pullpiri.py` (`scripts/requirements.txt`). They install nothing.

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
| `--window-us` | `20000` | CBS window (the `period` of the CBS task) |
| `--tol-us` | `50` | Threshold of the `below` count. The default is the value of `CBS_ACT_TOL_US` |
| `--discard-s` | `0` | Seconds dropped after the earliest wakeup of the file (of any task) |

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
python3 scripts/target-verify/timpani_log_stats.py <timpani-n log>
```

The log is the complete output of timpani-n, standard output and standard error in one file
(`> n.log 2>&1`). The tool prints one fact per line and judges nothing.

| Output line | Meaning |
|:--|:--|
| `bpf_isolated_mask` | The isolated CPUs that timpani-n found, as a bit mask |
| `bpf_load_failed` | `1` if the BPF programs were not loaded (this includes a program that the verifier rejects) |
| `replenisher_started` | `1` if the backup replenisher started. It starts only after the kick program ran once on this kernel |
| `replenisher_probe_failed`, `replenisher_start_failed`, `replenisher_not_running`, `replenisher_fifo_not_applied` | Count of the matching failure line |
| `tt_tasks_registered`, `cbs_tasks_registered` | Registration lines. A table that is applied twice counts twice |
| `cbs_task <name> cpu= budget_us= period_us=` | One line per CBS task, without repeats |
| `replenisher_watches_last` | CBS servers that the replenisher watches after the last table |
| `faults_forwarded`, `faults_forwarded_without_dmiss` | Faults sent to timpani-o. A `BUDGET_EXCEED` has `dmiss_count=0`, so the second line counts it; the log does not name the fault type |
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
