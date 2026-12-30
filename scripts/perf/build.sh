#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
#
# Build the programs of a performance run. usage: build.sh BUILD_DIR
# SRC selects another source tree (default: the tree of this script).
set -euo pipefail

BLD=${1:?usage: build.sh BUILD_DIR}
TOOLS=$(cd "$(dirname "$0")" && pwd)
SRC=${SRC:-$(cd "$TOOLS/../.." && pwd)}
mkdir -p "$BLD"
BLD=$(cd "$BLD" && pwd)

cmake -S "$SRC/timpani-o" -B "$BLD/o"
cmake --build "$BLD/o" -j"$(nproc)"
cmake -S "$SRC/timpani-n" -B "$BLD/n" -DCONFIG_TRACE_BPF:BOOL=ON \
    -DCONFIG_TRACE_BPF_EVENT:BOOL=OFF -DTIMPANI_SCX_API:STRING=AUTO \
    -DTIMPANI_SCX_ENQ_LAST:BOOL=OFF
cmake --build "$BLD/n" -j"$(nproc)"
cmake -S "$SRC/sample-apps" -B "$BLD/sa"
cmake --build "$BLD/sa" --target evttask -j"$(nproc)"
"${CC:-cc}" -std=gnu11 -O2 -Wall -Wextra -Werror -I"$SRC/sample-apps/src" \
    -o "$BLD/tt_probe" "$TOOLS/tt_probe.c" \
    "$SRC/sample-apps/src/libttsched.c" -lpthread -lrt

{
    echo "commit=$(git -C "$SRC" rev-parse HEAD)"
    echo "changed_files=$(git -C "$SRC" status --porcelain --untracked-files=no | wc -l)"
    grep -E '^(CONFIG_TRACE_BPF|CONFIG_TRACE_BPF_EVENT|TIMPANI_SCX_API|TIMPANI_SCX_ENQ_LAST):' \
        "$BLD/n/CMakeCache.txt"
    (cd "$BLD" && sha256sum o/timpani-o n/timpani-n sa/evttask tt_probe)
} | tee "$BLD/build_info.txt"
