<!--
* SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
* SPDX-License-Identifier: MIT
-->

# Performance measurement

Tools and procedure for the measurements tracked in issue
[#131](https://github.com/eclipse-timpani/timpani26/issues/131). The issue owns
the metrics, the criteria, the times to measure and the results. All criteria
are candidates until the Project Leader agrees them.

## What is covered

| Metric of #131 | Here | Source |
|:--|:--|:--|
| TT execution jitter, late jobs, skipped releases, jobs that end after their slot | yes | `tt_probe` |
| L2 effect on TT (TIM-007) | yes | `TT` against `L2` and `L2-OVER` |
| TT deadline misses judged by timpani-n | with #127 | final counters in the log |
| L2 rejected Events, late jobs | yes | `evttask` |
| Wake-up latency of TT and L2 | observe runs | `tt_metrics.bt` |
| Replenishment latency (TIM-003) | share within 100 us and maximum, no p99.99 | timpani-n log |
| CPU time, peak resident memory, threads of timpani-n | yes | systemd unit, `/proc` |
| Platform without TIMPANI | yes | `cyclictest` |
| L2 arrival to start and to runnable, budget overrun, capacity, schedule replacement, detection and reporting latency, data-driven | not yet | - |

Wake-up latency of L2 is one value for all states. It does not separate the gap
state (TIM-001) from TT occupation (TIM-002).

## Cases

| Case | Workload |
|:--|:--|
| `BASE` | `cyclictest` on the two isolated CPUs, no TIMPANI |
| `TT` | four TT tasks, period 20 ms, slot 2 ms, 1 ms of work |
| `L2` | `TT` plus one L2 task on the same CPU, 1 ms of work, budget 2 ms |
| `L2-OVER` | `TT` plus the L2 task with 25 ms of work, so it overruns its budget |

The L2 task gets an Event every 20 ms, while its MIT is 18 ms. The difference is
on purpose: a post that is a little early is then not an MIT violation.

`stress-ng` loads the non-isolated CPUs in every case. A `timing` run has no
tracing and is the only one that is judged. An `observe` run adds bpftrace,
which itself adds a few microseconds.

## Requirements

- PREEMPT_RT kernel with sched_ext, and an isolated cpuset partition with two
  CPUs (default `/sys/fs/cgroup/rt-isolated`).
- `cyclictest`, `stress-ng`, `setpriv`, systemd, and `bpftrace` for observe runs.
- Python with the packages of `scripts/requirements.txt`.
- `sudo` without a password. The runner starts a transient unit, creates one
  cgroup below the partition and removes both. It changes no system setting.
- No other TIMPANI program on the device. The runner refuses to start otherwise
  and stops nothing it did not start.

## Procedure

1. Open a sub-issue of #131 with the template below. Fill in everything above
   "Result" **before** the run.
2. Build, from a clean checkout of the commit to measure:

   ```bash
   git submodule update --init libbpf
   scripts/perf/build.sh ~/perf-build
   ```

3. Run. `DEVICE` is the public id of the device, never its host name:

   ```bash
   export BLD=~/perf-build PYTHON=~/venv/bin/python DEVICE=b1
   # Pull request: run this for the base and for the head
   WINDOW_S=600 scripts/perf/run_series.sh ~/perf-out/pr-head \
       TT:timing:1 L2:timing:1
   # Feature merged, or before a release (add repeats: TT:timing:2 ...)
   scripts/perf/run_series.sh ~/perf-out/full \
       BASE:timing:1 TT:timing:1 L2:timing:1 L2-OVER:timing:1 \
       TT:observe:1 L2:observe:1
   ```

   The CPUs are set with `TT_CPU`, `AUX_CPU`, `HK_CPUS`, `N_CPU` and `OBS_CPU`
   (defaults: 3, 2, 0-1, 1, 0).

4. Analyze, with the summary of the baseline of the same device if there is one:

   ```bash
   scripts/perf/analyze.py ~/perf-out/full --baseline ~/perf-out/base/summary.json
   ```

5. Post the printed table and `summary.json` in the sub-issue, add one row to
   the results of #131, and close the sub-issue.

A window of 600 s shows a shift of the distribution. It can miss rare stalls,
so it does not replace the 1 h runs.

## Slow or stuck log output

A thread that releases TT tasks must not wait for the log (issue #130). Two
settings of `N_STDOUT` check that, with case `TT` in timing mode:

| `N_STDOUT` | Log of timpani-n |
|:--|:--|
| `journal` | systemd journal (default) |
| `file` | `n.log` in the run directory, which has to be on ext4 |
| `stuck` | a pipe that nobody reads for `HOLD_S` seconds (default 60), from 10 s after the start of the window |

```bash
N_STDOUT=stuck WINDOW_S=120 scripts/perf/run_series.sh ~/perf-out/stuck TT:timing:1
N_STDOUT=file scripts/perf/run_series.sh ~/perf-out/file TT:timing:1
scripts/perf/check_log_target.py ~/perf-out/stuck/TT.timing.1 ~/perf-out/file/TT.timing.1
```

## Reading the result

- `failed criteria`: what a timing run missed. A failed or stopped run stays in
  the table.
- `tt_late`, `tt_expired`, `l2_late` and `l2_rejected_full` count the whole run
  with its start. All other values are from the window after the warm-up.
- `None`: fewer samples than the quantile needs (100,000 for p99.99), or the
  quantile lies outside the histogram.
- `mixed_conditions`: the runs differ in device, kernel, setup or source. The L2
  effect is then not judged.
- `not_comparable`: the baseline was taken under other conditions.
- `investigate`: p99.99 is more than 10 us above the baseline. Repeat before
  calling it a regression.

## What may be published

`summary.json` and `env.txt` hold no host name, user name, address, boot id or
disk id. **The other files can.** Do not post them as they are. Mask a copy
first and read its report:

```bash
scripts/target-verify/mask_out.py ~/perf-out/full --out ~/perf-pub --mask-file FILE
```

`FILE` has the host name on the first line and the user name on the second.

## Sub-issue template

```markdown
## Purpose
<PR, feature, release tag or configuration change>. Part of #131.

## Fixed before the run
- Source commit, tools commit:
- Device, kernel:
- Differences from the default setup: none / ...
- Runs (`CASE:MODE:REP`) and window:
- Baseline: <sub-issue> / none
- Criteria: the candidates of #131 / ...

## Result
<table printed by analyze.py>

- Verdict:
- Failed, stopped or repeated runs, with the reason:
- Limits of this result:
- `summary.json`: <attached>
```
