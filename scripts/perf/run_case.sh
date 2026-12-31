#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
#
# Run one performance case on a target device. See README.md.
# usage: run_case.sh CASE MODE REP OUT_ROOT
#   CASE  BASE     cyclictest, no TIMPANI
#         TT       four TT tasks
#         L2       TT plus one L2 task within its budget
#         L2-OVER  TT plus one L2 task that overruns its budget
#   MODE  timing   no tracing
#         observe  wake-up latency and run time aggregated with bpftrace
# N_STDOUT (environment): where timpani-n writes its log (issue #130)
#   journal  the systemd journal (default)
#   file     n.log in the run directory
#   stuck    a pipe that nobody reads for HOLD_S seconds of the window
# exit: 0 completed, 1 failed, 2 usage, 3 not started (precheck)
set -u

usage() { sed -n '6,17s/^# \{0,1\}//p' "$0" >&2; exit 2; }
[[ $# == 4 ]] || usage
CASE=$1 MODE=$2 REP=$3 ROOT=$4

BLD=${BLD:?set BLD to the build directory of build.sh}
PYTHON=${PYTHON:-python3}
WINDOW_S=${WINDOW_S:-3600}
WARMUP_S=${WARMUP_S:-10}
TT_CPU=${TT_CPU:-3}          # isolated: TT tasks and the L2 worker
AUX_CPU=${AUX_CPU:-2}        # isolated: helper threads
HK_CPUS=${HK_CPUS:-0-1}      # not isolated: load, timpani-o
N_CPU=${N_CPU:-1}            # not isolated: timpani-n
OBS_CPU=${OBS_CPU:-0}        # not isolated: bpftrace
RT_CGROUP=${RT_CGROUP:-/sys/fs/cgroup/rt-isolated}
N_STDOUT=${N_STDOUT:-journal}
HOLD_AFTER_S=10              # stuck: seconds from the window start to the hold
HOLD_S=${HOLD_S:-60}

TOOLS=$(cd "$(dirname "$0")" && pwd)
SCRIPTS=$(cd "$TOOLS/.." && pwd)
RUN_CG=$RT_CGROUP/timpani-perf
NODE=perf
PORTS='50052|50060|50071'
PROGRAMS='timpani-n|timpani-o|evttask|tt_probe|cyclictest|stress-ng'
TT_NAMES=tt_p0,tt_p1,tt_p2,tt_p3

EVT_ARGS=()
case $CASE in
    BASE) [[ $MODE == timing ]] || usage ;;
    TT) WORKLOAD=workload_tt.yaml ;;
    L2) WORKLOAD=workload_tt_l2.yaml
        EVT_ARGS=(--period-us 20000 --work-us 1000) ;;
    L2-OVER) WORKLOAD=workload_tt_l2.yaml
        EVT_ARGS=(--period-us 20000 --work-us 25000) ;;
    *) usage ;;
esac
[[ $MODE == timing || $MODE == observe ]] || usage
[[ $REP =~ ^[0-9]+$ ]] || usage
[[ $N_STDOUT == journal || $N_STDOUT == file || $N_STDOUT == stuck ]] || usage
[[ $N_STDOUT != stuck ]] || (( WINDOW_S >= HOLD_AFTER_S + HOLD_S + 20 )) || usage

mkdir -p "$ROOT" || exit 2
OUT=$(cd "$ROOT" && pwd)/$CASE.$MODE.$REP
mkdir "$OUT" || { echo "run directory exists" >&2; exit 2; }
BLD=$(cd "$BLD" && pwd) || exit 2
UNIT=timpani-perf-n-$$
UNIT_STARTED=0
STARTED=()
HELD=0

log() { printf '%s %s\n' "$(date +%s.%N)" "$*" | tee -a "$OUT/runner.log"; }

wait_for() {  # seconds, description, command...
    local limit=$1 what=$2 i
    shift 2
    for ((i = 0; i < limit * 5; i++)); do
        "$@" && return 0
        sleep 0.2
    done
    log "timeout waiting for $what"
    return 1
}

# Start time in clock ticks: with the PID it names one process. An exec keeps it.
start_time() {  # pid
    sed 's/^.*) //' "/proc/$1/stat" 2>/dev/null | cut -d' ' -f20
}

# PIDFILE.start holds the start time and is written before PIDFILE. A later
# process with the same PID is not ours and must not be stopped.
alive() {  # pidfile
    local pid start
    pid=$(cat "$1" 2>/dev/null) && [[ -n $pid ]] || return 1
    start=$(start_time "$pid")
    [[ -n $start && $start == "$(cat "$1.start" 2>/dev/null)" ]]
}

stop_pidfile() {  # pidfile seconds
    local sig limit i
    for sig in INT TERM KILL; do
        alive "$1" || return 0
        [[ $sig == INT ]] || log "stop: ${1##*/} needs SIG$sig"
        sudo -n kill "-$sig" "$(cat "$1")" 2>/dev/null
        limit=$2
        for ((i = 0; i < limit * 5; i++)); do
            alive "$1" || return 0
            sleep 0.2
        done
    done
    log "finding: ${1##*/} still runs"
}

tids_named() {  # pidfile name
    local t
    for t in /proc/"$(cat "$1" 2>/dev/null)"/task/*; do
        [[ $(cat "$t/comm" 2>/dev/null) == "$2" ]] && echo "${t##*/}"
    done
    return 0
}

has_l2_worker() { [[ -n $(tids_named "$OUT/evt.pid" cbs_task) ]]; }
port_listening() { ss -Htanl | awk '{print $4}' | grep -q ":$1\$"; }
scx_state() { cat /sys/kernel/sched_ext/state 2>/dev/null; }
scx_enabled() { [[ $(scx_state) == enabled ]]; }
unit_value() { systemctl show -p "$1" --value "$UNIT"; }
unit_running() { [[ $(unit_value MainPID) != 0 ]]; }

registered() {
    (( $(grep -c 'Registered task in BPF: tt_p' "$OUT/n.log") >= 4 &&
       $(grep -c 'Registered CBS task in BPF: cbs_task' "$OUT/n.log") >= (${#EVT_ARGS[@]} > 0) ))
}

snapshot() {  # label
    local pf t
    {
        for pf in "$OUT/probe.pid" "$OUT/evt.pid" "$OUT/n.pid"; do
            [[ -f $pf ]] || continue
            for t in /proc/"$(cat "$pf")"/task/*; do
                [[ -r $t/comm ]] || continue
                # stat: 18 prio, 39 processor, 41 policy
                echo "thread name=$(cat "$t/comm")" \
                    "$(awk '{print "cpu="$39" prio="$18" policy="$41}' "$t/stat")" \
                    "allowed=$(awk '/Cpus_allowed_list/ {print $2}' "$t/status")" \
                    "schedstat=$(tr ' ' ',' < "$t/schedstat")"
            done
        done
    } > "$OUT/snap_$1.txt" 2>/dev/null
}

placement_ok() {
    local bad
    bad=$(awk -v tt="allowed=$TT_CPU" -v aux="allowed=$AUX_CPU" '
        / name=(tt_p[0-9]|cbs_task) / && !(/ policy=7 / && index($0, " " tt " ")) {print}
        / name=evt_poster / && !index($0, " " aux " ") {print}' "$OUT/snap_start.txt")
    [[ -z $bad ]] || { log "placement wrong: $bad"; return 1; }
}

# Only what a comparison needs: no host name, boot id, or full command line.
record_env() {
    local arg
    {
        echo "case=$CASE"
        echo "mode=$MODE"
        echo "rep=$REP"
        echo "window_s=$WINDOW_S"
        echo "warmup_s=$WARMUP_S"
        echo "device=${DEVICE:-unnamed}"
        echo "n_stdout=$N_STDOUT"
        echo "out_fs=$(findmnt -n -o FSTYPE -T "$OUT")"
        echo "kernel=$(uname -r)"
        echo "arch=$(uname -m)"
        echo "cpus=tt:$TT_CPU,aux:$AUX_CPU,hk:$HK_CPUS,n:$N_CPU"
        echo "partition=$(cat "$RT_CGROUP/cpuset.cpus.partition")"
        echo "isolated=$(cat "$RT_CGROUP/cpuset.cpus.effective")"
        for arg in $(cat /proc/cmdline); do
            case $arg in
                isolcpus=* | nohz_full=* | rcu_nocbs=* | irqaffinity=* | threadirqs | preempt=*)
                    echo "boot_$arg" ;;
            esac
        done
        echo "governor=$(cat "/sys/devices/system/cpu/cpu$TT_CPU/cpufreq/scaling_governor" 2>/dev/null)"
        echo "rt_runtime_us=$(cat /proc/sys/kernel/sched_rt_runtime_us)"
        echo "compaction_proactiveness=$(cat /proc/sys/vm/compaction_proactiveness)"
        echo "compact_unevictable_allowed=$(cat /proc/sys/vm/compact_unevictable_allowed)"
        echo "tools_commit=$(git -C "$TOOLS" rev-parse HEAD 2>/dev/null)"
        cat "$BLD/build_info.txt"
    } > "$OUT/env.txt" 2>/dev/null
}

precheck() {
    local bad=0 name
    refuse() { log "precheck: $*"; bad=1; }
    sudo -n true 2>/dev/null || refuse "sudo needs a password"
    for name in stress-ng taskset setpriv; do
        command -v "$name" > /dev/null || refuse "$name not found"
    done
    [[ $CASE != BASE ]] || command -v cyclictest > /dev/null || refuse "cyclictest not found"
    [[ $MODE == timing ]] || command -v bpftrace > /dev/null || refuse "bpftrace not found"
    [[ -s $BLD/build_info.txt ]] || refuse "no build_info.txt in BLD"
    "$PYTHON" -c 'import grpc, yaml' 2>/dev/null || refuse "PYTHON has no grpc or yaml"
    [[ $(scx_state) == disabled ]] || refuse "sched_ext is not disabled"
    [[ $(cat "$RT_CGROUP/cpuset.cpus.partition" 2>/dev/null) == isolated ]] ||
        refuse "RT_CGROUP is not an isolated partition"
    [[ -e $RUN_CG ]] && refuse "cgroup of an earlier run exists"
    pgrep -x "$PROGRAMS" > /dev/null && refuse "a program of the run is already running"
    compgen -G '/dev/shm/timpani_*' > /dev/null && refuse "/dev/shm/timpani_* exists"
    ss -Htanl | awk '{print $4}' | grep -qE ":($PORTS)\$" && refuse "a TIMPANI port is in use"
    return $bad
}

cleanup() {
    trap - EXIT INT TERM
    local pf pid left
    rm -f "$OUT/hold"
    [[ -f $OUT/observe.pid ]] && stop_pidfile "$OUT/observe.pid" 30
    # timpani-n first: releases to a stopped application count as misses.
    [[ -f $OUT/n.pid ]] && stop_pidfile "$OUT/n.pid" 60
    for pf in probe evt cyclictest; do
        [[ -f $OUT/$pf.pid ]] && stop_pidfile "$OUT/$pf.pid" 30
    done
    if (( UNIT_STARTED )); then
        sudo -n systemctl stop "$UNIT" 2>/dev/null
        if [[ $N_STDOUT == journal ]]; then
            sudo -n journalctl --sync 2>/dev/null
            for pid in "${STARTED[@]}"; do kill -TERM "$pid" 2>/dev/null; done
            sudo -n journalctl -u "$UNIT" -o cat --no-pager > "$OUT/n.log" 2>&1
        fi
        sudo -n systemctl reset-failed "$UNIT" 2>/dev/null
    fi
    for pid in "${STARTED[@]}"; do kill -TERM "$pid" 2>/dev/null; done
    for pid in "${STARTED[@]}"; do wait "$pid" 2>/dev/null; done
    rm -f "$OUT/n.fifo"
    [[ -d $RUN_CG ]] && { sudo -n rmdir "$RUN_CG" || log "finding: cannot remove the run cgroup"; }
    [[ $(scx_state) == disabled ]] || log "finding: sched_ext is $(scx_state) after the run"
    if compgen -G '/dev/shm/timpani_*' > /dev/null; then
        # timpani-n keeps the name timpani_ttjob on purpose.
        left=$(cd /dev/shm && printf '%s\n' timpani_* | grep -vx timpani_ttjob | tr '\n' ' ')
        [[ -z $left ]] || log "finding: left in /dev/shm: $left"
        sudo -n sh -c 'rm -f /dev/shm/timpani_*'
    fi
}

fail() {
    log "result=failed reason=$*"
    cleanup
    exit 1
}

run_base() {
    sudo -n "$TOOLS/in_rt.sh" "$RUN_CG" "$OUT/cyclictest.pid" 0 0 "$AUX_CPU,$TT_CPU" \
        cyclictest -m -t 2 -a "$AUX_CPU,$TT_CPU" -p 95 --policy=fifo -i 1000 \
        -D "$((WARMUP_S + WINDOW_S))s" -h 4000 --histfile="$OUT/cyclictest.hist" -q \
        > "$OUT/cyclictest.log" 2>&1 && [[ -s $OUT/cyclictest.hist ]]
}

start_control() {
    taskset -c "$HK_CPUS" "$PYTHON" -u "$SCRIPTS/target-verify/fault_sink.py" \
        --port 50071 --out "$OUT/sink.txt" --stubs-dir "$SCRIPTS" > "$OUT/sink.log" 2>&1 &
    STARTED+=($!)
    wait_for 20 "fault sink" port_listening 50071 || return 1

    printf 'nodes:\n  %s:\n    available_cpus: [%s]\n' "$NODE" "$TT_CPU" > "$OUT/nodes.yaml"
    taskset -c "$HK_CPUS" stdbuf -oL -eL "$BLD/o/timpani-o" -c "$OUT/nodes.yaml" \
        -f 127.0.0.1 -p 50071 > "$OUT/o.log" 2>&1 &
    STARTED+=($!)
    wait_for 30 timpani-o grep -q 'SchedInfoServer (with RecoveryService) listening' "$OUT/o.log"
}

start_apps() {
    local uid gid tid
    uid=$(id -u) gid=$(id -g)
    sudo -n "$TOOLS/in_rt.sh" "$RUN_CG" "$OUT/probe.pid" "$uid" "$gid" "$AUX_CPU,$TT_CPU" \
        "$BLD/tt_probe" --names "$TT_NAMES" --cpu "$TT_CPU" --helper-cpu "$AUX_CPU" \
        --out "$OUT/probe.json" --done "$OUT/probe.done" --work-us 1000 \
        --deadline-us 20000 --warmup-s "$WARMUP_S" --window-s "$WINDOW_S" \
        > "$OUT/probe.log" 2>&1 &
    STARTED+=($!)
    wait_for 20 tt_probe grep -q 'tt_probe ready' "$OUT/probe.log" || return 1

    (( ${#EVT_ARGS[@]} )) || return 0
    sudo -n "$TOOLS/in_rt.sh" "$RUN_CG" "$OUT/evt.pid" "$uid" "$gid" "$AUX_CPU" \
        env LD_LIBRARY_PATH="$BLD/sa" "$BLD/sa/evttask" --name cbs_task \
        "${EVT_ARGS[@]}" --duration-s $((WARMUP_S + WINDOW_S + 900)) > "$OUT/evt.log" 2>&1 &
    STARTED+=($!)
    wait_for 20 "L2 worker" has_l2_worker || return 1
    for tid in $(tids_named "$OUT/evt.pid" cbs_task); do
        sudo -n taskset -pc "$TT_CPU" "$tid" > /dev/null || return 1
    done
}

start_stuck_reader() {
    mkfifo "$OUT/n.fifo" || return 1
    taskset -c "$HK_CPUS" "$PYTHON" -u "$TOOLS/stuck_reader.py" --fifo "$OUT/n.fifo" \
        --out "$OUT/n.log" --hold "$OUT/hold" > "$OUT/reader.log" 2>&1 &
    STARTED+=($!)
    wait_for 10 "log reader" grep -q ready "$OUT/reader.log"
}

start_timpani_n() {
    local pid n_cmd=("$BLD/n/timpani-n" -n "$NODE" 127.0.0.1)
    case $N_STDOUT in
        file) : > "$OUT/n.log"
            n_cmd=("$TOOLS/n_out.sh" "$OUT/n.log" "${n_cmd[@]}") ;;
        stuck) start_stuck_reader || return 1
            n_cmd=("$TOOLS/n_out.sh" "$OUT/n.fifo" "${n_cmd[@]}") ;;
    esac
    UNIT_STARTED=1
    sudo -n systemd-run --unit="$UNIT" --collect -p KillSignal=SIGINT -p TimeoutStopSec=90 \
        -p CPUAffinity="$N_CPU" -p CPUSchedulingPolicy=fifo -p CPUSchedulingPriority=25 \
        -p LimitMEMLOCK=infinity -p LogRateLimitIntervalSec=0 \
        -p CPUAccounting=yes \
        "${n_cmd[@]}" > "$OUT/unit.log" 2>&1 || return 1
    if [[ $N_STDOUT == journal ]]; then
        sudo -n journalctl -u "$UNIT" -f -n all -o cat --no-pager > "$OUT/n.log" 2>&1 &
        STARTED+=($!)
    fi
    wait_for 10 timpani-n unit_running || return 1
    pid=$(unit_value MainPID)
    start_time "$pid" > "$OUT/n.pid.start"
    echo "$pid" > "$OUT/n.pid"
    wait_for 30 sched_ext scx_enabled
}

record_usage() {  # start|end
    cp /proc/vmstat "$OUT/vmstat_$1.txt"
    {
        echo "uptime_s=$(cut -d' ' -f1 /proc/uptime)"
        echo "cpu_ns=$(unit_value CPUUsageNSec)"
        # Not MemoryPeak of the unit: it needs the memory cgroup controller.
        awk '/^VmHWM:/ {print "peak_rss_kib=" $2} /^Threads:/ {print "threads=" $2}' \
            "/proc/$(cat "$OUT/n.pid")/status"
    } > "$OUT/usage_$1.txt"
}

window_open() {
    record_usage start
    if [[ $MODE == observe ]]; then
        sudo -n sh -c "cut -d' ' -f22 /proc/\$\$/stat > '$OUT/observe.pid.start'; \
            echo \$\$ > '$OUT/observe.pid'; exec taskset -c '$OBS_CPU' \
            env BPFTRACE_MAX_MAP_KEYS=65536 bpftrace -f json '$TOOLS/tt_metrics.bt'" \
            > "$OUT/observe.json" 2> "$OUT/observe.err" &
        STARTED+=($!)
        wait_for 30 bpftrace grep -q attached_probes "$OUT/observe.json" || return 1
    fi
    log "window open"
}

window_close() {
    [[ $MODE == observe ]] && stop_pidfile "$OUT/observe.pid" 60
    record_usage end
    snapshot end
    log "window closed"
}

# Stop the reader of the log for HOLD_S seconds, then let it go on.
hold_log() {  # seconds since the window opened
    if (( !HELD && $1 >= HOLD_AFTER_S )); then
        touch "$OUT/hold"
        HELD=1
        log "log held"
    elif (( HELD == 1 && $1 >= HOLD_AFTER_S + HOLD_S )); then
        rm -f "$OUT/hold"
        HELD=2
        log "log released"
    fi
}

watch_window() {
    local begin now opened=0
    begin=$(date +%s)
    while :; do
        now=$(date +%s)
        if (( !opened && now >= begin + WARMUP_S )); then
            window_open || return 1
            opened=1
        fi
        (( opened )) && [[ $N_STDOUT == stuck ]] && hold_log $((now - begin - WARMUP_S))
        [[ -f $OUT/probe.done ]] && { window_close; return 0; }
        (( now > begin + WARMUP_S + WINDOW_S + 300 )) && { log "window timeout"; return 1; }
        alive "$OUT/n.pid" || { log "timpani-n exited"; return 1; }
        alive "$OUT/probe.pid" || { log "tt_probe exited"; return 1; }
        [[ ! -f $OUT/evt.pid ]] || alive "$OUT/evt.pid" || { log "evttask exited"; return 1; }
        scx_enabled || { log "sched_ext is $(scx_state)"; return 1; }
        sleep 2
    done
}

run_timpani() {
    start_control && start_apps && start_timpani_n || return 1
    sleep 3
    "$PYTHON" -u "$SCRIPTS/mock_pullpiri.py" --host 127.0.0.1 --port 50052 \
        --config "$TOOLS/$WORKLOAD" > "$OUT/mock.log" 2>&1 || { log "schedule not sent"; return 1; }
    wait_for 60 registration registered || return 1
    snapshot start
    placement_ok || return 1
    watch_window
}

log "case=$CASE mode=$MODE rep=$REP window_s=$WINDOW_S"
precheck || { log "result=not_started reason=precheck"; exit 3; }
record_env
trap cleanup EXIT
trap 'fail signal' INT TERM
sudo -n mkdir "$RUN_CG" || fail cgroup
taskset -c "$HK_CPUS" stress-ng --cpu 2 --cpu-load 80 --cpu-method int64 > "$OUT/stress.log" 2>&1 &
STARTED+=($!)
sleep 5

if [[ $CASE == BASE ]]; then
    run_base || fail cyclictest
else
    run_timpani || fail setup_or_run
fi
cleanup
if [[ $CASE != BASE ]] && ! grep -q 'windows_done=4' "$OUT/probe.log"; then
    log "result=failed reason=probe_incomplete"
    exit 1
fi
log "result=completed"
