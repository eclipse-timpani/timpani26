#!/bin/sh
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
#
# Run a program with stdout and stderr on a file or FIFO.
# usage: n_out.sh FILE PROGRAM [ARGS...]
set -e
out=$1
shift
exec "$@" >> "$out" 2>&1
