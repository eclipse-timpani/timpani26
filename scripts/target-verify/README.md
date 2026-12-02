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

The tools need `bash`, the usual Linux tools (`ps`, `ss`, `find`, `awk`, `git`) and Python 3.9 or
later. They install nothing.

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
sudo env "PATH=$PATH" scripts/target-verify/env_report.sh -b timpani-n/build -b timpani-o/build -b examples/someip/build -c timpani-o/examples/node_configurations.yaml -c scripts/mock_pullpiri.yaml -f timpani-n/build/timpani-n -f timpani-o/build/timpani-o -f examples/someip/build/radar_based_fcw/fcw_consumer -f examples/someip/build/radar_based_fcw/mock_radar_producer -f scripts/mock_pullpiri.py -v scripts/.venv -o env_before.txt
```

- Run it from the root of the source tree that was built, or give that tree with `-r`.
- `-b` build directory, `-c` text file whose content is recorded, `-f` file whose sha256 is
  recorded. Each can be repeated. The paths in the command above are sample values, and the
  script has no default for them: give the files that are really used in the run, and every
  workload file.
- `-b` records the options of `CMakeCache.txt` that change the behaviour (`CMAKE_BUILD_TYPE`,
  `CONFIG_TRACE_BPF`, `CONFIG_TRACE_BPF_EVENT`, `TIMPANI_SCX_API`, `TIMPANI_KERNEL_BTF_FILE`,
  `BUILD_TESTS`). It does not record the `cmake` command line; that comes from the request.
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
