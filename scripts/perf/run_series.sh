#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
#
# Run cases one after the other. usage: run_series.sh OUT_ROOT CASE:MODE:REP...
# A failed case is recorded and the series goes on; a refused one ends it.
set -u
(( $# >= 2 )) || { echo "usage: run_series.sh OUT_ROOT CASE:MODE:REP..." >&2; exit 2; }
ROOT=$1
shift
TOOLS=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$ROOT" || exit 2
exec 9> "$ROOT/series.lock"
flock -n 9 || { echo "a series already runs in this directory" >&2; exit 2; }

failed=0
for item in "$@"; do
    IFS=: read -r name mode rep <<< "$item"
    # 9>&-: a program that survives the run must not keep the lock.
    "$TOOLS/run_case.sh" "$name" "$mode" "$rep" "$ROOT" 9>&- > "$ROOT/$name.$mode.$rep.console" 2>&1
    rc=$?
    echo "$(date +%s) $item exit=$rc" | tee -a "$ROOT/series.log"
    (( rc == 0 )) || failed=1
    (( rc == 2 || rc == 3 )) && exit "$rc"
    sleep "${PAUSE_S:-30}"
done
echo "$(date +%s) series_done" | tee -a "$ROOT/series.log"
exit $failed
