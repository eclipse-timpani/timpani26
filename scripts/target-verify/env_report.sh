#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
#
# env_report.sh - record the environment of a TIMPANI target verification.
#
# The script changes no setting, creates no cgroup and moves no process. The
# only file it writes is the one given with -o. Its output is one text report
# that is kept with the results, so that two runs can be compared and a run
# can be reproduced.
#
# Run it twice per run case: once before the processes are started, and once
# while timpani-o, timpani-n and the example are running. Before the start,
# the section "processes" lists each name as "(not running)".
#
# Usage:
#   env_report.sh [-r <repo dir>] [-b <build dir>]... [-c <text file>]...
#                 [-f <file>]... [-p <process name>]... [-v <venv dir>]
#                 [-o <output file>] [-k] [-h]
#
#   -r  TIMPANI source tree (default: the tree that contains this script)
#   -b  build directory; the listed options of its CMakeCache.txt are
#       recorded (repeatable)
#   -c  text file whose content and sha256 are recorded: the timpani-o node
#       configuration, the workload YAML (repeatable)
#   -f  file whose sha256 is recorded: the binaries that are run (repeatable)
#   -p  further process to inspect: the file name of the program, or of the
#       script that an interpreter runs (repeatable). Always inspected:
#       timpani-n timpani-o fcw_consumer mock_radar_producer mock_pullpiri.py
#   -v  Python virtual environment used for scripts/mock_pullpiri.py
#   -o  write the report to this new file instead of standard output; an
#       existing file is not overwritten
#   -k  skip the kernel clock line: clock_sampler.py is not started (the
#       case runner passes it for the bundle B cases)
#   -h  print this help
#
# Run it with sudo, and keep the search path of the tools:
#   sudo env "PATH=$PATH" env_report.sh ...
# The program path and the working directory of a process that runs as root
# (timpani-n) are not readable otherwise, and sudo alone replaces PATH, so
# that the versions of other tools than the ones used could be recorded.
# A value that cannot be read is reported as "(not available)", never
# guessed.
#
# ENV_REPORT_SYSROOT=<dir> makes the script read <dir>/proc, <dir>/sys,
# <dir>/dev/shm, <dir>/etc and <dir>/boot. It exists for the tests only; the
# report then states it.

set -u

REPORT_VERSION=1
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
BUILD_DIRS=()
CONTENT_FILES=()
HASH_FILES=()
PROCESS_NAMES=(timpani-n timpani-o fcw_consumer mock_radar_producer
               mock_pullpiri.py)
VENV_DIR=""
OUTPUT_FILE=""
SKIP_KERNEL_CLOCK=0
SYSROOT="${ENV_REPORT_SYSROOT:-}"
PROC="${SYSROOT}/proc"
SYS="${SYSROOT}/sys"
CGROUP_ROOT="${SYS}/fs/cgroup"
CGROUP_SCAN_DEPTH=4
CGROUP_MEMBER_LIMIT=40
CONTENT_LINE_LIMIT=200
STATUS_LINE_LIMIT=40
THREAD_LINE_LIMIT=200
ARGV_SCAN_LIMIT=8
KERNEL_OPTIONS='CONFIG_PREEMPT_RT|CONFIG_SCHED_CLASS_EXT|CONFIG_DEBUG_INFO_BTF|CONFIG_BPF_SYSCALL|CONFIG_BPF_JIT|CONFIG_HZ|CONFIG_NO_HZ_FULL|CONFIG_IRQ_TIME_ACCOUNTING|CONFIG_CPUSETS'
CMAKE_OPTIONS='CMAKE_BUILD_TYPE|CONFIG_TRACE_BPF|CONFIG_TRACE_BPF_EVENT|TIMPANI_SCX_API|TIMPANI_SCX_ENQ_LAST|TIMPANI_KERNEL_BTF_FILE|BUILD_TESTS'
# Lines of the kernel log that are kept in the section "kernel log".
DMESG_LINE_LIMIT=60
# Variables of a process that select the libraries and Python modules it uses.
PROCESS_ENV_NAMES='LD_LIBRARY_PATH|PYTHONPATH|VIRTUAL_ENV'
# timpani-o 50052 and 50060, Pullpiri fault service 50053, the fault sink
# of bundle R (fault_sink.py) 50071, the SOME/IP mock of the example 30490
# (UDP).
LISTEN_PORTS='50052|50053|50060|50071|30490'
# Thermal zones whose temperature is read. Others are listed by type only:
# reading an ACPI zone runs firmware code.
THERMAL_READ_TYPES='cpu-thermal|x86_pkg_temp'

usage() {
    sed -n '/^# env_report.sh/,/^$/p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

while getopts ':r:b:c:f:p:v:o:kh' option; do
    case "${option}" in
        r) REPO_DIR="${OPTARG}" ;;
        b) BUILD_DIRS+=("${OPTARG}") ;;
        c) CONTENT_FILES+=("${OPTARG}") ;;
        f) HASH_FILES+=("${OPTARG}") ;;
        p)
            case "${OPTARG}" in
                */*)
                    echo "error: -p takes a file name, not a path: ${OPTARG}" >&2
                    exit 2
                    ;;
            esac
            PROCESS_NAMES+=("${OPTARG}")
            ;;
        v) VENV_DIR="${OPTARG}" ;;
        o) OUTPUT_FILE="${OPTARG}" ;;
        k) SKIP_KERNEL_CLOCK=1 ;;
        h) usage; exit 0 ;;
        :) echo "error: option -${OPTARG} needs a value" >&2; exit 2 ;;
        *) echo "error: unknown option -${OPTARG}" >&2; usage >&2; exit 2 ;;
    esac
done
shift $((OPTIND - 1))
if [ "$#" -gt 0 ]; then
    echo "error: unexpected argument: $1" >&2
    exit 2
fi

if [ -n "${OUTPUT_FILE}" ]; then
    if [ -e "${OUTPUT_FILE}" ]; then
        echo "error: ${OUTPUT_FILE} exists; a report is not overwritten" >&2
        exit 2
    fi
    if ! { : > "${OUTPUT_FILE}"; } 2> /dev/null; then
        echo "error: cannot write ${OUTPUT_FILE}" >&2
        exit 2
    fi
    # Under sudo, leave the report to the user who called sudo.
    if [ -n "${SUDO_UID:-}" ] && [ -n "${SUDO_GID:-}" ]; then
        chown "${SUDO_UID}:${SUDO_GID}" "${OUTPUT_FILE}" 2> /dev/null
    fi
    exec > "${OUTPUT_FILE}"
fi

section() {
    printf '\n== %s ==\n' "$1"
}

# Print "label: value" for a one-line file, or "(not available)".
show_file() {
    local label="$1" path="$2"
    if [ -r "${path}" ]; then
        printf '%s: %s\n' "${label}" \
            "$(tr -d '\0' < "${path}" | tr '\n' ' ' | sed 's/ *$//')"
    else
        printf '%s: (not available: %s)\n' "${label}" "${path#"${SYSROOT}"}"
    fi
}

# Print "label:" and the lines of a file, indented, or "(not available)".
show_file_lines() {
    local label="$1" path="$2"
    if [ -r "${path}" ]; then
        printf '%s:\n' "${label}"
        tr -d '\0' < "${path}" | sed 's/^/  /'
    else
        printf '%s: (not available: %s)\n' "${label}" "${path#"${SYSROOT}"}"
    fi
}

# Run a command and print its output; report a missing tool or a failure.
show_cmd() {
    local label="$1"
    shift
    if ! command -v "$1" > /dev/null 2>&1; then
        printf '%s: (not available: %s not found)\n' "${label}" "$1"
        return 0
    fi
    local output status
    output="$("$@" 2>&1)"
    status=$?
    if [ "${status}" -ne 0 ]; then
        printf '%s: (failed, exit %s) %s\n' "${label}" "${status}" \
            "$(printf '%s' "${output}" | head -n 3 | tr '\n' ' ')"
        return 0
    fi
    if [ "$(printf '%s\n' "${output}" | wc -l)" -le 1 ]; then
        printf '%s: %s\n' "${label}" "${output}"
    else
        printf '%s:\n' "${label}"
        printf '%s\n' "${output}" | sed 's/^/  /'
    fi
}

# Print text indented by two spaces, or a note if the text is empty.
show_lines() {
    local text="$1" note="$2"
    if [ -n "${text}" ]; then
        printf '%s\n' "${text}" | sed 's/^/  /'
    else
        printf '  %s\n' "${note}"
    fi
}

# Like show_lines, but print at most the given number of lines.
show_limited() {
    local text="$1" limit="$2" note="$3" total
    if [ -z "${text}" ]; then
        printf '  %s\n' "${note}"
        return 0
    fi
    total="$(printf '%s\n' "${text}" | wc -l | tr -d ' ')"
    printf '%s\n' "${text}" | head -n "${limit}" | sed 's/^/  /'
    if [ "${total}" -gt "${limit}" ]; then
        printf '  (%s more not listed)\n' "$((total - limit))"
    fi
}

sha256_of() {
    local digest=""
    if command -v sha256sum > /dev/null 2>&1; then
        digest="$(sha256sum -- "$1" 2> /dev/null | cut -d' ' -f1)"
    elif command -v shasum > /dev/null 2>&1; then
        digest="$(shasum -a 256 -- "$1" 2> /dev/null | cut -d' ' -f1)"
    fi
    printf '%s' "${digest:-(not available)}"
}

# Under sudo, run a command as the user who called sudo. git refuses a
# checkout that belongs to another user, and code of that user (git hooks,
# the Python environment) is then not run as root.
as_invoker() {
    if [ "$(id -u)" -eq 0 ] && [ -n "${SUDO_USER:-}" ] \
        && command -v sudo > /dev/null 2>&1; then
        sudo -n -u "${SUDO_USER}" -- "$@"
    else
        "$@"
    fi
}

# git on the source tree, without the optional rewrite of its index.
repo_git() {
    as_invoker git --no-optional-locks -C "${REPO_DIR}" "$@"
}

report_identity() {
    section "report"
    printf 'report_version: %s\n' "${REPORT_VERSION}"
    if [ -n "${SYSROOT}" ]; then
        printf 'sysroot: %s (a test tree; only ps, ss and the tools ask this machine)\n' \
            "${SYSROOT}"
    fi
    show_cmd "date_utc" date -u '+%Y-%m-%dT%H:%M:%SZ'
    show_cmd "user" id -un
    printf 'sudo_user: %s\n' "${SUDO_USER:-(not run with sudo)}"
    show_cmd "hostname" hostname

    section "machine"
    show_cmd "uname_a" uname -a
    show_cmd "page_size" getconf PAGESIZE
    show_cmd "cpu_count" getconf _NPROCESSORS_ONLN
    if [ -r "${SYSROOT}/etc/os-release" ]; then
        printf 'os: %s\n' \
            "$(sed -n 's/^PRETTY_NAME=//p' "${SYSROOT}/etc/os-release" | tr -d '"')"
    else
        printf 'os: (not available: /etc/os-release)\n'
    fi
    show_file "model" "${PROC}/device-tree/model"
    show_file "kernel_cmdline" "${PROC}/cmdline"
    show_file "uptime_s" "${PROC}/uptime"
    show_file "loadavg" "${PROC}/loadavg"
    # Raspberry Pi only: under-voltage or thermal throttling since boot.
    show_cmd "rpi_throttled" vcgencmd get_throttled
}

report_kernel_config() {
    section "kernel config"
    local config pattern
    config="${SYSROOT}/boot/config-$(uname -r)"
    pattern="^(# )?(${KERNEL_OPTIONS})[= ]"
    if [ -r "${PROC}/config.gz" ] && command -v zcat > /dev/null 2>&1; then
        printf 'source: /proc/config.gz\n'
        zcat "${PROC}/config.gz" 2> /dev/null | grep -E "${pattern}" | sed 's/^/  /'
    elif [ -r "${config}" ]; then
        printf 'source: %s\n' "${config#"${SYSROOT}"}"
        grep -E "${pattern}" -- "${config}" | sed 's/^/  /'
    else
        printf 'source: (not available: no /proc/config.gz and no %s)\n' \
            "${config#"${SYSROOT}"}"
    fi
    if [ -r "${SYS}/kernel/btf/vmlinux" ]; then
        printf 'btf_vmlinux_sha256: %s\n' "$(sha256_of "${SYS}/kernel/btf/vmlinux")"
    else
        printf 'btf_vmlinux_sha256: (not available)\n'
    fi
}

report_cpus() {
    section "cpus"
    local cpu_dir="${SYS}/devices/system/cpu"
    show_file "online" "${cpu_dir}/online"
    show_file "present" "${cpu_dir}/present"
    show_file "isolated_boot" "${cpu_dir}/isolated"
    show_file "nohz_full" "${cpu_dir}/nohz_full"
    # timpani-n reads its isolated CPUs from this file first.
    show_file "cgroup_isolated" "${CGROUP_ROOT}/cpuset.cpus.isolated"
    show_file "cgroup_root_effective" "${CGROUP_ROOT}/cpuset.cpus.effective"
    show_file "smt_active" "${cpu_dir}/smt/active"
    show_file "clocksource" \
        "${SYS}/devices/system/clocksource/clocksource0/current_clocksource"

    printf 'scaling_governor:\n'
    local found=0 path cpu
    for path in "${cpu_dir}"/cpu[0-9]*/cpufreq/scaling_governor; do
        [ -r "${path}" ] || continue
        found=1
        cpu="${path#"${cpu_dir}/"}"
        printf '  %s %s\n' "${cpu%%/*}" "$(cat "${path}" 2> /dev/null)"
    done
    [ "${found}" -eq 1 ] || printf '  (not available)\n'
}

report_settings() {
    section "kernel settings"
    show_file "sched_rt_runtime_us" "${PROC}/sys/kernel/sched_rt_runtime_us"
    show_file "sched_rt_period_us" "${PROC}/sys/kernel/sched_rt_period_us"
    show_file "bpf_stats_enabled" "${PROC}/sys/kernel/bpf_stats_enabled"
    show_file "timer_migration" "${PROC}/sys/kernel/timer_migration"
    show_file "sched_ext_state" "${SYS}/kernel/sched_ext/state"
    show_file "sched_ext_enable_seq" "${SYS}/kernel/sched_ext/enable_seq"
    show_file "sched_ext_nr_rejected" "${SYS}/kernel/sched_ext/nr_rejected"
    show_file "sched_ext_switch_all" "${SYS}/kernel/sched_ext/switch_all"
    show_file "sched_ext_ops" "${SYS}/kernel/sched_ext/root/ops"
    # Counters of the attached scheduler. The file exists only on kernels
    # that have it (6.18 does, 6.12 does not) and only while a scheduler is
    # attached.
    show_file_lines "sched_ext_events" "${SYS}/kernel/sched_ext/root/events"
}

# The clocks: the TT timer of timpani-n sleeps on CLOCK_REALTIME, gpdata
# stamps are CLOCK_MONOTONIC plus an offset, so time synchronisation, the
# kernel clock state, the CPU frequency and the temperature are recorded.
# kernel_clock asks this machine's clocks, also under ENV_REPORT_SYSROOT.
report_time() {
    section "time"
    show_cmd "timedatectl" timedatectl show
    show_cmd "timesync_status" timedatectl timesync-status
    show_cmd "chronyc_tracking" chronyc -n tracking
    if [ "${SKIP_KERNEL_CLOCK}" -eq 1 ]; then
        printf 'kernel_clock: (skipped, -k)\n'
    else
        show_cmd "kernel_clock" python3 "${SCRIPT_DIR}/clock_sampler.py" --once
    fi
    report_cur_freq
    report_thermal
}

report_cur_freq() {
    local cpu_dir="${SYS}/devices/system/cpu" found=0 path cpu
    printf 'scaling_cur_freq_khz:\n'
    for path in "${cpu_dir}"/cpu[0-9]*/cpufreq/scaling_cur_freq; do
        [ -r "${path}" ] || continue
        found=1
        cpu="${path#"${cpu_dir}/"}"
        printf '  %s %s\n' "${cpu%%/*}" "$(cat "${path}" 2> /dev/null)"
    done
    [ "${found}" -eq 1 ] || printf '  (not available)\n'
}

report_thermal() {
    local dir="${SYS}/class/thermal" found=0 zone type temp
    printf 'thermal_zones:\n'
    for zone in "${dir}"/thermal_zone[0-9]*; do
        [ -d "${zone}" ] || continue
        found=1
        type="$(cat "${zone}/type" 2> /dev/null)"
        if printf '%s\n' "${type}" | grep -q -x -E "${THERMAL_READ_TYPES}"; then
            temp="$(cat "${zone}/temp" 2> /dev/null)"
            temp="${temp:-(not available)}"
        else
            temp="(not read)"
        fi
        printf '  %s type=%s temp_mc=%s\n' "${zone##*/}" \
            "${type:-(not available)}" "${temp}"
    done
    [ "${found}" -eq 1 ] || printf '  (not available)\n'
}

# The sched_ext lines of the kernel log: when a BPF scheduler was enabled
# and disabled, and why. A scheduler that the kernel ends (for example
# "runnable task stall") leaves its reason here and nowhere in the logs of
# timpani-n. dmesg is asked directly, also under ENV_REPORT_SYSROOT.
report_kernel_log() {
    section "kernel log"
    printf 'sched_ext lines of dmesg (the latest %s at most):\n' \
        "${DMESG_LINE_LIMIT}"
    if ! command -v dmesg > /dev/null 2>&1; then
        printf '  (not available: dmesg not found)\n'
        return 0
    fi
    local output status lines total
    output="$(dmesg 2>&1)"
    status=$?
    if [ "${status}" -ne 0 ]; then
        printf '  (failed, exit %s) %s\n' "${status}" \
            "$(printf '%s' "${output}" | head -n 3 | tr '\n' ' ')"
        return 0
    fi
    lines="$(printf '%s\n' "${output}" | grep -i 'sched_ext' || true)"
    if [ -z "${lines}" ]; then
        printf '  (no sched_ext line)\n'
        return 0
    fi
    total="$(printf '%s\n' "${lines}" | wc -l | tr -d ' ')"
    if [ "${total}" -gt "${DMESG_LINE_LIMIT}" ]; then
        printf '  (%s earlier not listed)\n' "$((total - DMESG_LINE_LIMIT))"
    fi
    printf '%s\n' "${lines}" | tail -n "${DMESG_LINE_LIMIT}" | sed 's/^/  /'
}

# The processes of one cgroup as "pid name", at most CGROUP_MEMBER_LIMIT.
show_cgroup_members() {
    local dir="$1" total pid shown=0
    if [ ! -r "${dir}/cgroup.procs" ]; then
        printf '  processes: (not available)\n'
        return 0
    fi
    total="$(wc -l < "${dir}/cgroup.procs" | tr -d ' ')"
    printf '  processes: %s\n' "${total}"
    while IFS= read -r pid; do
        if [ "${shown}" -ge "${CGROUP_MEMBER_LIMIT}" ]; then
            printf '    (%s more not listed)\n' "$((total - shown))"
            break
        fi
        printf '    %s %s\n' "${pid}" "$(cat "${PROC}/${pid}/comm" 2> /dev/null)"
        shown=$((shown + 1))
    done < "${dir}/cgroup.procs"
}

report_cgroups() {
    section "cgroups with a cpuset"
    if [ ! -d "${CGROUP_ROOT}" ]; then
        printf '(not available: /sys/fs/cgroup)\n'
        return 0
    fi
    show_file "root_controllers" "${CGROUP_ROOT}/cgroup.controllers"
    show_file "root_subtree_control" "${CGROUP_ROOT}/cgroup.subtree_control"
    # Cgroups deeper than this below the root are not listed.
    printf 'scan_depth: %s\n' "${CGROUP_SCAN_DEPTH}"
    local file dir
    # Every cgroup below the root that has a cpuset file. An empty
    # cpuset.cpus means "inherited"; cpuset.cpus.effective shows the result.
    # The file is one level below its cgroup, hence the depth plus one.
    while IFS= read -r file; do
        dir="$(dirname "${file}")"
        printf '%s\n' "${dir#"${SYSROOT}"}"
        show_file "  cpuset.cpus" "${dir}/cpuset.cpus"
        show_file "  cpuset.cpus.effective" "${dir}/cpuset.cpus.effective"
        show_file "  cpuset.cpus.partition" "${dir}/cpuset.cpus.partition"
        show_file "  cgroup.subtree_control" "${dir}/cgroup.subtree_control"
        show_cgroup_members "${dir}"
    done < <(find "${CGROUP_ROOT}" -mindepth 2 \
                 -maxdepth "$((CGROUP_SCAN_DEPTH + 1))" \
                 -name cpuset.cpus 2> /dev/null | sort)
}

report_irqs() {
    section "irq affinity"
    if [ ! -d "${PROC}/irq" ]; then
        printf '(not available: /proc/irq)\n'
        return 0
    fi
    show_file "default_smp_affinity" "${PROC}/irq/default_smp_affinity"
    local path irq cpus
    # One line per CPU list: how many IRQs may be delivered there, and which.
    for path in "${PROC}"/irq/[0-9]*/smp_affinity_list; do
        cpus="$(cat "${path}" 2> /dev/null)"
        [ -n "${cpus}" ] || continue
        irq="${path#"${PROC}/irq/"}"
        printf '%s %s\n' "${cpus}" "${irq%%/*}"
    done | sort -k1,1 -k2,2n | awk '
        { list[$1] = list[$1] " " $2; count[$1]++ }
        END {
            for (cpus in count)
                printf "cpus %s: %d irqs:%s\n", cpus, count[cpus], list[cpus]
        }' | sort
}

# Print the PIDs that run the named program. A process matches when the
# file name of its program is the name, or when its program is an
# interpreter and one of its first arguments has that file name.
# `pgrep -x` is not used: the kernel cuts the process name to 15 characters
# (mock_radar_producer has 19).
pids_named() {
    local name="$1" dir arg program
    local -a argv
    for dir in "${PROC}"/[0-9]*; do
        argv=()
        while IFS= read -r -d '' arg; do
            argv+=("${arg}")
            [ "${#argv[@]}" -lt "${ARGV_SCAN_LIMIT}" ] || break
        done 2> /dev/null < "${dir}/cmdline"
        [ "${#argv[@]}" -gt 0 ] || continue
        program="${argv[0]##*/}"
        if [ "${program}" = "${name}" ]; then
            printf '%s\n' "${dir##*/}"
            continue
        fi
        case "${program}" in
            python*|bash|sh|dash|perl) ;;
            *) continue ;;
        esac
        for arg in "${argv[@]}"; do
            if [ "${arg##*/}" = "${name}" ]; then
                printf '%s\n' "${dir##*/}"
                break
            fi
        done
    done
}

# One line per thread: id, name, scheduling policy number, allowed CPUs.
show_threads() {
    local pid="$1" task policy
    printf 'threads (policy: 0 normal, 1 FIFO, 2 RR, 6 deadline, 7 sched_ext):\n'
    for task in "${PROC}/${pid}/task"/[0-9]*; do
        [ -r "${task}/status" ] || continue
        # The policy is field 41 of stat. The name (field 2) may contain
        # spaces, so the fields are counted after the closing bracket.
        policy="$(sed 's/^.*) //' "${task}/stat" 2> /dev/null | awk '{ print $39 }')"
        printf '  %s %s policy=%s cpus=%s\n' "${task##*/}" \
            "$(cat "${task}/comm" 2> /dev/null)" "${policy:-?}" \
            "$(sed -n 's/^Cpus_allowed_list:[[:space:]]*//p' "${task}/status" 2> /dev/null)"
    done
}

# Everything about one process: command line, cgroup, environment, threads.
report_process() {
    local pid="$1" dir="${PROC}/$1" cgroup_path found
    printf '\n-- pid %s (%s)\n' "${pid}" "$(cat "${dir}/comm" 2> /dev/null)"
    if [ -r "${dir}/cmdline" ]; then
        printf 'cmdline: %s\n' "$(tr '\0' ' ' < "${dir}/cmdline" | sed 's/ *$//')"
    else
        printf 'cmdline: (not available)\n'
    fi
    printf 'exe: %s\n' "$(readlink "${dir}/exe" 2> /dev/null || echo '(not available)')"
    printf 'cwd: %s\n' "$(readlink "${dir}/cwd" 2> /dev/null || echo '(not available)')"
    show_file "cgroup" "${dir}/cgroup"
    cgroup_path="$(sed -n 's/^0:://p' "${dir}/cgroup" 2> /dev/null | head -n 1)"
    if [ -n "${cgroup_path}" ]; then
        show_file "cgroup_cpuset_effective" \
            "${CGROUP_ROOT}${cgroup_path}/cpuset.cpus.effective"
    fi
    # Only the named variables: the rest of the environment is not printed.
    printf 'environment:\n'
    if [ -r "${dir}/environ" ]; then
        found="$(tr '\0' '\n' < "${dir}/environ" 2> /dev/null \
            | grep -E "^(${PROCESS_ENV_NAMES})=")"
        show_lines "${found}" "(none of ${PROCESS_ENV_NAMES} is set)"
    else
        printf '  (not available)\n'
    fi
    show_threads "${pid}"
    # psr = CPU the thread last ran on, cls = scheduling class.
    show_cmd "ps" ps -L -o tid,psr,cls,rtprio,pri,ni,comm -p "${pid}"
}

report_processes() {
    section "processes"
    printf 'looked_for: %s\n' "${PROCESS_NAMES[*]}"
    local name pid pids
    for name in "${PROCESS_NAMES[@]}"; do
        pids="$(pids_named "${name}")"
        if [ -z "${pids}" ]; then
            printf '\n-- %s: (not running)\n' "${name}"
            continue
        fi
        for pid in ${pids}; do
            report_process "${pid}"
        done
    done
}

# Every thread of the machine that last ran on an isolated CPU. Threads that
# are not registered tasks but run there disturb the measurement.
report_isolated_threads() {
    section "threads on the isolated cpus"
    local cpus
    cpus="$(cat "${CGROUP_ROOT}/cpuset.cpus.isolated" 2> /dev/null)"
    [ -n "${cpus}" ] || cpus="$(cat "${SYS}/devices/system/cpu/isolated" 2> /dev/null)"
    if [ -z "${cpus}" ]; then
        printf '(not available: no isolated cpu list)\n'
        return 0
    fi
    printf 'cpus: %s\n' "${cpus}"
    if ! command -v ps > /dev/null 2>&1; then
        printf '(not available: ps not found)\n'
        return 0
    fi
    printf 'psr pid tid cls rtprio comm (psr = CPU the thread last ran on)\n'
    ps -eL -o psr=,pid=,tid=,cls=,rtprio=,comm= 2> /dev/null \
        | sort -n -k1,1 -k3,3 \
        | awk -v cpus="${cpus}" -v limit="${THREAD_LINE_LIMIT}" '
            BEGIN {
                count = split(cpus, parts, ",")
                for (i = 1; i <= count; i++) {
                    bounds = split(parts[i], range, "-")
                    last = (bounds > 1) ? range[2] : range[1]
                    for (cpu = range[1] + 0; cpu <= last + 0; cpu++)
                        wanted[cpu] = 1
                }
            }
            (($1 + 0) in wanted) {
                total++
                if (total <= limit)
                    print "  " $0
            }
            END {
                if (total == 0)
                    print "  (none)"
                if (total > limit)
                    printf "  (%d more not listed)\n", total - limit
            }'
}

report_sockets() {
    section "listening ports"
    local found
    if command -v ss > /dev/null 2>&1; then
        # TCP and UDP; without sudo the process column is empty.
        # -n: a port with an entry in /etc/services is printed as a number.
        found="$(ss -H -n -ltup 2> /dev/null | grep -E ":(${LISTEN_PORTS})[[:space:]]")"
        show_lines "${found}" "(none of ${LISTEN_PORTS})"
    else
        printf '(not available: ss not found)\n'
    fi

    section "shared memory"
    if [ -d "${SYSROOT}/dev/shm" ]; then
        found="$(ls -l "${SYSROOT}/dev/shm" 2> /dev/null | grep -i timpani)"
        show_lines "${found}" "(no timpani object in /dev/shm)"
    else
        printf '(not available: /dev/shm)\n'
    fi
}

report_toolchain() {
    section "toolchain"
    local tool found
    # The versions below are those of the tools found on this path.
    printf 'path: %s\n' "${PATH}"
    for tool in clang gcc cmake make bpftool python3 git; do
        if command -v "${tool}" > /dev/null 2>&1; then
            printf '%s: %s\n' "${tool}" "$("${tool}" --version 2>&1 | head -n 1)"
        else
            printf '%s: (not available)\n' "${tool}"
        fi
    done
    [ -n "${VENV_DIR}" ] || return 0
    printf 'venv: %s\n' "${VENV_DIR}"
    if [ ! -x "${VENV_DIR}/bin/python" ]; then
        printf '  (not available: %s/bin/python)\n' "${VENV_DIR}"
        return 0
    fi
    found="$(as_invoker env PYTHONDONTWRITEBYTECODE=1 \
        "${VENV_DIR}/bin/python" -m pip list 2> /dev/null \
        | grep -i -E '^(grpcio|grpcio-tools|protobuf|pyyaml|pytest) ')"
    show_lines "${found}" "(not available: pip list)"
}

report_source() {
    section "source"
    printf 'repo: %s\n' "${REPO_DIR}"
    if ! command -v git > /dev/null 2>&1; then
        printf '(not available: git not found)\n'
        return 0
    fi
    local head dir status untracked
    if ! head="$(repo_git rev-parse --verify HEAD 2>&1)"; then
        printf '(not available: %s)\n' "$(printf '%s' "${head}" | head -n 1)"
        return 0
    fi
    # Inside a directory without its own .git, git answers for the checkout
    # that encloses it. The prefix is empty only at the top of a checkout.
    if [ -n "$(repo_git rev-parse --show-prefix 2> /dev/null)" ]; then
        printf '(not available: not the top directory of a git checkout)\n'
        return 0
    fi
    printf 'head: %s\n' "${head}"
    printf 'branch: %s\n' "$(repo_git rev-parse --abbrev-ref HEAD 2> /dev/null)"
    for dir in timpani-n timpani-o examples scripts; do
        printf 'tree_%s: %s\n' "${dir}" \
            "$(repo_git rev-parse --verify -q "HEAD:${dir}" 2> /dev/null \
                || echo '(not available)')"
    done
    # A modified tracked file means that the build is not the commit above.
    if status="$(repo_git status --porcelain --untracked-files=no 2> /dev/null)"; then
        printf 'modified_tracked_files:\n'
        show_limited "${status}" "${STATUS_LINE_LIMIT}" "(none)"
    else
        printf 'modified_tracked_files: (not available: git status failed)\n'
    fi
    # Untracked files are listed apart: logs and reports kept in the tree
    # are untracked, and so is an added source file.
    if untracked="$(repo_git ls-files --others --exclude-standard 2> /dev/null)"; then
        printf 'untracked_files: %s\n' \
            "$(printf '%s' "${untracked}" | grep -c . | tr -d ' ')"
        [ -z "${untracked}" ] \
            || show_limited "${untracked}" "${STATUS_LINE_LIMIT}" "(none)"
    else
        printf 'untracked_files: (not available: git ls-files failed)\n'
    fi
}

report_builds() {
    section "build directories"
    if [ "${#BUILD_DIRS[@]}" -eq 0 ]; then
        printf '(none given with -b)\n'
    fi
    local build
    for build in ${BUILD_DIRS[@]+"${BUILD_DIRS[@]}"}; do
        printf '%s\n' "${build}"
        if [ -r "${build}/CMakeCache.txt" ]; then
            grep -E "^(${CMAKE_OPTIONS})(:[A-Z]+)?=" -- "${build}/CMakeCache.txt" \
                | sed 's/^/  /'
        else
            printf '  (not available: CMakeCache.txt)\n'
        fi
    done
}

report_files() {
    section "file hashes"
    if [ "${#HASH_FILES[@]}" -eq 0 ]; then
        printf '(none given with -f)\n'
    fi
    local file total
    for file in ${HASH_FILES[@]+"${HASH_FILES[@]}"}; do
        if [ -r "${file}" ]; then
            printf '%s  %s\n' "$(sha256_of "${file}")" "${file}"
        else
            printf '(not available)  %s\n' "${file}"
        fi
    done

    section "file contents"
    if [ "${#CONTENT_FILES[@]}" -eq 0 ]; then
        printf '(none given with -c)\n'
    fi
    for file in ${CONTENT_FILES[@]+"${CONTENT_FILES[@]}"}; do
        if [ ! -r "${file}" ]; then
            printf '%s: (not available)\n' "${file}"
            continue
        fi
        total="$(wc -l < "${file}" | tr -d ' ')"
        printf '%s (sha256 %s, %s lines)\n' "${file}" "$(sha256_of "${file}")" "${total}"
        head -n "${CONTENT_LINE_LIMIT}" -- "${file}" | sed 's/^/  | /'
        if [ "${total}" -gt "${CONTENT_LINE_LIMIT}" ]; then
            printf '  (%s more lines not shown)\n' "$((total - CONTENT_LINE_LIMIT))"
        fi
    done
}

main() {
    report_identity
    report_kernel_config
    report_cpus
    report_settings
    report_time
    report_kernel_log
    report_cgroups
    report_irqs
    report_processes
    report_isolated_threads
    report_sockets
    report_toolchain
    report_source
    report_builds
    report_files
    section "end of report"
}

main
