# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""A fake t26s2 tree for the series tests (runner.md 7.6, 8.3): the out
directories, a tools directory with a fake r_case.py, gpdata_events.py and
r_summary.py, and old stage-1 run directories with .gpdata files."""
from __future__ import annotations

import dataclasses
import os
import sys
from pathlib import Path
from typing import List, Tuple

import world as fw

import r_config  # noqa: E402  (path set by world)
import r_series  # noqa: E402

TEST_SERIES_LIMITS = dataclasses.replace(fw.TEST_LIMITS, stats_tool_s=10.0)


def build(base: Path, device: str = "b1", gpdata: Tuple[str, ...] = ()
          ) -> r_config.Paths:
    """gpdata: "<set>/<run>" (one file) or "<set>/<run>:<n>" (n files)."""
    paths = r_config.paths_for(base / "home")
    for directory in (paths.runs, paths.r6_0):
        directory.mkdir(parents=True)
    for name, fake in (("r_case.py", "fake_r_case.py"),
                       ("gpdata_events.py", "fake_gpdata_events.py"),
                       ("r_summary.py", "fake_r_summary.py")):
        fw.install(fw.FAKES / fake, paths.tools_dir / name)
    for item in gpdata:
        rel, _, count = item.partition(":")
        run_dir = paths.old_logs / rel
        run_dir.mkdir(parents=True)
        for index in range(int(count or 1)):
            (run_dir / f"t26s{index}.gpdata").write_text("x\n")
    (base / "shared").mkdir()
    return paths


def deps(base: Path, **overrides) -> r_series.SeriesDeps:
    lines: List[str] = []
    calls: List[tuple] = []
    env = dict(os.environ, FAKE_SHARED=str(base / "shared"))

    def run_as(argv, stdout, stderr, limit_s, ids):
        calls.append((tuple(argv), ids))
        return r_series.run_as_user(argv, stdout, stderr, limit_s, None, env)

    values = dict(
        home=base / "home", euid=0, sudo_user="tester",
        sudo_ids=fw.SUDO_IDS, python=sys.executable,
        config=fw.short_config(TEST_SERIES_LIMITS), clock=fw.REAL_CLOCK,
        chown=lambda path, uid, gid: None, base_env=env, emit=lines.append,
        run_as=run_as, outer_margin_s=30.0, case_grace_s=2.0, poll_s=0.02)
    values.update(overrides)
    made = r_series.SeriesDeps(**values)
    return dataclasses.replace(made), lines, calls


def plan(base: Path, *entries: str) -> None:
    (base / "shared" / "plan.txt").write_text("\n".join(entries) + "\n")


def cases_run(base: Path) -> List[str]:
    path = base / "shared" / "cases.txt"
    if not path.exists():
        return []
    return [" ".join(line.split()[:2]) for line in
            path.read_text().splitlines()]
