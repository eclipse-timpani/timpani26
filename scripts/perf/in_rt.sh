#!/bin/sh
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
#
# Run a program in the cgroup of the run, on the given CPUs, as the given user.
# usage (as root): in_rt.sh CGROUP PIDFILE UID GID CPUS PROGRAM [ARGS...]
set -e
cgroup=$1 pidfile=$2 uid=$3 gid=$4 cpus=$5
shift 5
echo $$ > "$cgroup/cgroup.procs"
echo $$ > "$pidfile"
# The programs lock their memory; the limit is inherited across setpriv.
ulimit -l unlimited
if [ "$uid" = 0 ]; then
    exec taskset -c "$cpus" "$@"
fi
exec setpriv --reuid="$uid" --regid="$gid" --init-groups taskset -c "$cpus" "$@"
