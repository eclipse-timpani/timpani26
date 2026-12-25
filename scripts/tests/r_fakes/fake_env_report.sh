#!/bin/bash
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
# Fake env_report.sh: records its arguments, writes the -o file.
# Mode: env_fails (exit 2, no file).
echo "$*" >> "$FAKE_SHARED/argv_env_report.sh.txt"
out=""
while [ $# -gt 0 ]; do
    if [ "$1" = "-o" ]; then out="$2"; shift; fi
    shift
done
case ",$FAKE_MODE," in *,env_fails,*) exit 2;; esac
printf 'report_version=1\nend of report\n' > "$out"
