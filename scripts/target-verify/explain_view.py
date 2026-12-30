#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Draw explain-mode runner output as one self-contained HTML page (MODEL).

Input: one or more files written by timpani-n/tests/explain/explain_runner
(a contract line, then step lines; see timpani-n/tests/explain/README.md).
For each file this tool prepends a "timpani-rec/1" header (src MODEL, run
model, clock MODEL_US) unless the file already starts with a header, checks
the records with rec_schema.py and draws every scenario with
explain_draw.py (step table and captions from explain_table.py and
explain_caption.py; the TT lane and TT captions from explain_draw_tt.py and
explain_caption_tt.py when a scenario has a TT contract after its CBS
contract). The scenario named
"normal" is shown first, the others in the order given, and the shipped
TT scenarios last in reading order (TT_READING_ORDER). A header with
src MEASURED is refused: this page explains rules, it never shows
measurements.

The header records the git commit, the git blob SHA-1 of
timpani-n/src/bpf/job_fsm.h and whether that file differs from the commit
("unknown" when git is missing or fails).

Usage:
    explain_view.py --steps FILE [FILE ...] --out FILE [--repo DIR]
                    [--lang en|ko]

--lang picks the text catalogue (explain_text_en.py or explain_text_ko.py);
identifiers stay in English in both languages.

Exit codes: 0 ok, 1 invalid records or I/O error, 2 usage error.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from typing import (Any, Callable, Dict, NamedTuple, Optional, Sequence,
                    Tuple)

import explain_draw
import explain_sequence
import explain_style
import explain_table
import explain_text
import rec_schema

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2

TOOL = "explain_view"
VERSION = "1"
NODE = "model"
UNKNOWN = rec_schema.DIRTY_UNKNOWN
FIRST_SCENARIO = "normal"
TT_READING_ORDER = ("tt_alone", "tt_preempts_job", "tt_overrun_job_miss",
                    "tt_late_promote", "tt_rule4_window_passes")
CTEST_PREFIX = "explain_"
HEADER_REL_PATH = "timpani-n/src/bpf/job_fsm.h"
GIT_TIMEOUT_S = 10
GIT_DIFF_DIFFERS = 1
DEFAULT_REPO = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

Record = Dict[str, Any]


class GitResult(NamedTuple):
    returncode: int
    stdout: str


GitRunner = Callable[[Sequence[str], str], GitResult]


@dataclass(frozen=True)
class Scenario:
    name: str
    header: Record
    contract: Record
    steps: Tuple[Record, ...]
    tt: Optional[Record] = None


# ---------------------------------------------------------------- provenance

def git_blob_sha1(data: bytes) -> str:
    """The id `git hash-object` gives to a file with this content."""
    prefix = b"blob " + str(len(data)).encode("ascii") + b"\0"
    return hashlib.sha1(prefix + data).hexdigest()


def run_git(args: Sequence[str], cwd: str) -> GitResult:
    """Run git with a timeout; raises OSError or SubprocessError."""
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True,
                          text=True, timeout=GIT_TIMEOUT_S, check=False)
    return GitResult(done.returncode, done.stdout)


def git_provenance(repo: str, runner: GitRunner = run_git
                   ) -> Tuple[str, Any]:
    """(commit, dirty); both "unknown" when git is missing or fails."""
    try:
        head = runner(["rev-parse", "HEAD"], repo)
        diff = runner(["diff", "--quiet", "HEAD", "--", HEADER_REL_PATH],
                      repo)
    except (OSError, subprocess.SubprocessError):
        return UNKNOWN, UNKNOWN
    commit = head.stdout.strip()
    if head.returncode != 0 or not commit:
        return UNKNOWN, UNKNOWN
    if diff.returncode not in (0, GIT_DIFF_DIFFERS):
        return UNKNOWN, UNKNOWN
    return commit, diff.returncode == GIT_DIFF_DIFFERS


def model_header(commit: str, dirty: Any, header_blob: str) -> Record:
    """The header this tool puts in front of runner output."""
    return rec_schema.header(
        src=rec_schema.SRC_MODEL, run=rec_schema.RUN_MODEL,
        clock=rec_schema.CLOCK_MODEL_US, node=NODE, tool=TOOL,
        version=VERSION, commit=commit, header_blob=header_blob,
        dirty=dirty, masked=True)


# ---------------------------------------------------------------- records

def _starts_with_header(lines: Sequence[str]) -> bool:
    try:
        first = json.loads(lines[0]) if lines else None
    except json.JSONDecodeError:
        return False
    return isinstance(first, dict) and first.get("kind") == "header"


def validate_steps_file(lines: Sequence[str], header: Record
                        ) -> Tuple[Record, ...]:
    """Records of one runner output, with the header added if missing."""
    if _starts_with_header(lines):
        return rec_schema.validate_lines(lines)
    return rec_schema.validate_lines([json.dumps(header), *lines],
                                     first_number=0)


def _check_contract(contract: Record) -> None:
    for key in ("budget_us", "period_us"):
        if not contract[key]:
            raise ValueError(f"contract {key} must be a positive integer "
                             "to draw the budget")


TT_DRAWN_TIMES = ("period_us", "wcet_us", "deadline_us")


def _check_tt_contract(tt: Optional[Record]) -> None:
    """A recorded TT contract may carry null or 0; the TT lane and the TT
    checks need positive times and a max_dmiss."""
    if tt is None:
        return
    for key in TT_DRAWN_TIMES:
        if not tt[key]:
            raise ValueError(f"TT contract {key} must be a positive integer "
                             "to draw the TT lane")
    if tt["max_dmiss"] is None:
        raise ValueError("TT contract max_dmiss is null: the TT checks "
                         "need it")


DRAWN_STEP_KEYS = ("t_us", "remaining_us")


def _check_steps(steps: Sequence[Record]) -> None:
    """Every step has the values the picture needs, in time order."""
    previous = None
    for number, s in enumerate(steps, start=1):
        missing = [key for key in DRAWN_STEP_KEYS if s[key] is None]
        if missing:
            raise ValueError(f"step {number} has no {', '.join(missing)}: "
                             "the picture needs it")
        if previous is not None and s["t_us"] < previous:
            raise ValueError(f"step {number} at {s['t_us']} us is earlier "
                             f"than the step before it ({previous} us)")
        previous = s["t_us"]


def _is_contract(record: Record, task_class: str) -> bool:
    return (record["kind"] == "contract"
            and record["class"] == task_class)


def _split_contracts(records: Sequence[Record]
                     ) -> Tuple[Record, Optional[Record], Sequence[Record]]:
    """The CBS contract, the TT contract or None, and the rest."""
    if len(records) < 2 or not _is_contract(records[1],
                                            rec_schema.CLASS_CBS):
        raise ValueError("the record after the header must be a contract "
                         "of class cbs")
    if len(records) > 2 and _is_contract(records[2], rec_schema.CLASS_TT):
        return records[1], records[2], records[3:]
    return records[1], None, records[2:]


def build_scenario(name: str, records: Sequence[Record]) -> Scenario:
    """Split validated records into header, contracts and steps."""
    header = records[0]
    if header["src"] != rec_schema.SRC_MODEL:
        raise ValueError(f"header src {header['src']} is refused: "
                         "explain_view draws MODEL records only")
    contract, tt, rest = _split_contracts(records)
    others = sorted({r["kind"] for r in rest if r["kind"] != "step"})
    if others:
        raise ValueError("only step records may follow the contracts, "
                         f"found: {', '.join(others)}")
    if not rest:
        raise ValueError("no step records after the contract")
    _check_contract(contract)
    _check_tt_contract(tt)
    _check_steps(rest)
    problem = (explain_sequence.contracts_error(contract, tt)
               or explain_sequence.sequence_error(rest, tt))
    if problem:
        raise ValueError(problem)
    return Scenario(name, header, contract, tuple(rest), tt)


# ---------------------------------------------------------------- page

TOP_STATEMENTS = ("model", "interval", "tt_what", "scope")
MORE_STATEMENTS = ("deadline", "budget_exceed", "mit", "mit_us", "violation",
                   "moved", "pa", "admission", "late_promote", "tt_timing",
                   "tt_model", "tt_priority", "tt_admission", "tt_dmiss",
                   "tt_slot", "tt_design")
READING_STATEMENTS = ("time", "throttled_flag")
STATEMENT_NAMES = TOP_STATEMENTS + MORE_STATEMENTS + READING_STATEMENTS
STATEMENT_KEYS = tuple(f"st_{n}" for n in STATEMENT_NAMES)
SUMMARY_PREFIX = "scn_"
LIMIT_COUNT = 16
LIMIT_KEYS = tuple(f"limit_{n}" for n in range(1, LIMIT_COUNT + 1))
LEGEND_CLASSES = ("budget", "throttled", "running", "window", "jobq",
                  "jobrun", "jobdl", "miss", "late", "post", "mit",
                  "activate", "promote", "norefill", "exceed")
TT_LEGEND_CLASSES = ("ttslot", "ttrun", "ttrel", "ttdl", "ttlate", "ttholds",
                     "ttpreempt", "kick", "nokick", "ttoverrun", "ttdmiss",
                     "ttreport")
CONTRACT_KEYS = ("task", "class", "budget_us", "period_us", "deadline_us",
                 "mit_us", "origin")
TT_CONTRACT_KEYS = ("task", "class", "budget_us", "period_us",
                    "deadline_us", "mit_us", "wcet_us", "max_dmiss",
                    "origin")
DEFAULT_LANG = explain_text.DEFAULT_LANG

STYLE = explain_style.STYLE


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _dirty_text(dirty: Any, lang: str) -> str:
    if dirty is True:
        return explain_text.text(lang, "dirty_true")
    if dirty is False:
        return "false"
    return str(dirty)


def _value(value: Any, lang: str) -> str:
    if value is None:
        return explain_text.text(lang, "not_recorded")
    return str(value)


def _provenance(header: Record, lang: str) -> str:
    rows = (("commit", header["commit"]),
            (explain_text.text(lang, "prov_header_blob",
                               path=HEADER_REL_PATH), header["header_blob"]),
            ("dirty", _dirty_text(header["dirty"], lang)),
            (explain_text.text(lang, "prov_record_header"),
             f"schema {header['schema']}, src {header['src']}, run "
             f"{header['run']}, clock {header['clock']}, node "
             f"{header['node']}, tool {header['tool']} {header['version']}"))
    body = "".join(f'<tr><th>{_esc(k)}</th><td class="mono">{_esc(v)}</td>'
                   "</tr>" for k, v in rows)
    return f"<table>{body}</table>"


def _statements(names: Sequence[str], lang: str) -> str:
    items = "".join(
        f"<dt>{_esc(explain_text.text(lang, f'st_{n}_title'))}</dt>"
        f"<dd>{_esc(explain_text.text(lang, f'st_{n}'))}</dd>"
        for n in names)
    return f'<dl class="statements">{items}</dl>'


def _bullets(keys: Sequence[str], lang: str) -> str:
    return "<ul>" + "".join(f"<li>{_esc(explain_text.text(lang, k))}</li>"
                            for k in keys) + "</ul>"


def _legend(lang: str, classes: Sequence[str] = LEGEND_CLASSES) -> str:
    return ('<p class="legend">' + "".join(
        f'<span><i class="sw {cls}"></i>'
        f'{_esc(explain_text.text(lang, "legend_" + cls))}</span>'
        for cls in classes) + "</p>")


def _cell(contract: Record, key: str, lang: str) -> str:
    """A contract value; empty where the key does not belong to it."""
    if key not in contract:
        return "<td></td>"
    return f"<td>{_esc(_value(contract[key], lang))}</td>"


def _contract_table(contract: Record, lang: str,
                    tt: Optional[Record] = None) -> str:
    """One row per contract; a TT contract adds a row and its columns."""
    keys = CONTRACT_KEYS if tt is None else TT_CONTRACT_KEYS
    head = "".join(
        f"<th>{_esc(explain_text.text(lang, 'contract_' + k))}</th>"
        for k in keys)
    rows = "".join("<tr>" + "".join(_cell(c, k, lang) for k in keys)
                   + "</tr>" for c in (contract, tt) if c is not None)
    blocking = _blocking(contract, tt, lang)
    return f"<table><tr>{head}</tr>{rows}</table>{blocking}"


def _blocking(contract: Record, tt: Optional[Record], lang: str) -> str:
    """derived_tt_blocking_us next to the contracts, labelled P2, not built."""
    if tt is None:
        return ""
    note = explain_text.text(lang, "contract_tt_blocking",
                             value=_value(tt["derived_tt_blocking_us"], lang),
                             deadline=_value(contract["deadline_us"], lang))
    return f'<p class="note muted">{_esc(note)}</p>'


def _what(lang: str) -> str:
    """The first statements, the rest folded into a details element."""
    more = _esc(explain_text.text(lang, "more_statements"))
    return (f"{_statements(TOP_STATEMENTS, lang)}"
            f'<details class="more"><summary>{more}</summary>'
            f"{_statements(MORE_STATEMENTS, lang)}</details>")


def _summary(name: str, lang: str) -> str:
    """The catalogue summary of a shipped scenario, or nothing."""
    key = SUMMARY_PREFIX + _base_name(name)
    if key not in explain_text.CATALOGUES[lang]:
        return ""
    return f'<p class="summary">{_esc(explain_text.text(lang, key))}</p>'


def _scenario_legend(s: Scenario, lang: str) -> str:
    tt_legend = "" if s.tt is None else _legend(lang, TT_LEGEND_CLASSES)
    return _legend(lang) + tt_legend


def _scenario_section(s: Scenario, lang: str) -> str:
    svg = explain_draw.render_svg(s.steps, s.contract["budget_us"],
                                  s.contract["period_us"],
                                  f"{s.name} (MODEL)",
                                  s.contract["mit_us"], lang, s.tt)
    heading = explain_text.text(lang, "scenario_heading", name=s.name)
    table = explain_table.step_table(s.steps, s.contract["mit_us"], lang,
                                     s.tt)
    return (f"<section><h2>{_esc(heading)} "
            '<span class="muted">(MODEL)</span></h2>'
            f"{_summary(s.name, lang)}"
            f"{_contract_table(s.contract, lang, s.tt)}"
            f'<p class="muted mono">commit {_esc(s.header["commit"])}, '
            f'header_blob {_esc(s.header["header_blob"])}, dirty '
            f'{_esc(_dirty_text(s.header["dirty"], lang))}</p>'
            f'<div class="wrap">{svg}</div>{_scenario_legend(s, lang)}'
            f'<div class="wrap">{table}</div></section>')


def _base_name(name: str) -> str:
    """The scenario name without the explain_ prefix of ctest output."""
    return name[len(CTEST_PREFIX):] if name.startswith(CTEST_PREFIX) else name


def _is_first(name: str) -> bool:
    """normal, or explain_normal as the ctest output file names it."""
    return _base_name(name) == FIRST_SCENARIO


def _rank(name: str) -> int:
    """0 for normal, 1 for a scenario outside TT_READING_ORDER, then the
    TT scenarios in reading order (each builds on the one before)."""
    base = _base_name(name)
    if base == FIRST_SCENARIO:
        return 0
    if base in TT_READING_ORDER:
        return 2 + TT_READING_ORDER.index(base)
    return 1


def order_scenarios(scenarios: Sequence[Scenario]) -> Tuple[Scenario, ...]:
    """A new tuple: the "normal" scenario first, the others in the order
    given, then the shipped TT scenarios in reading order."""
    return tuple(sorted(scenarios, key=lambda s: _rank(s.name)))


def _head(lang: str) -> str:
    title = _esc(explain_text.text(lang, "page_title"))
    return (f"<!doctype html><html lang=\"{_esc(lang)}\"><head>"
            "<meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,"
            f"initial-scale=1\"><title>{title}</title>"
            f"<style>{STYLE}</style></head>")


def _reading_tt_legend(scenarios: Sequence[Scenario], lang: str) -> str:
    """The TT legend in the reading part when any scenario has a TT task."""
    if all(s.tt is None for s in scenarios):
        return ""
    return _legend(lang, TT_LEGEND_CLASSES)


def render_page(scenarios: Sequence[Scenario],
                lang: str = DEFAULT_LANG) -> str:
    """The whole HTML page in lang; no script and no external resource."""
    def say(key: str) -> str:
        return _esc(explain_text.text(lang, key))
    banner = say("banner")
    return (_head(lang) + "<body>"
            f'<div class="banner" role="note">{banner}</div>'
            f"<h2>{say('h_what')}</h2>{_what(lang)}"
            f"<h2>{say('h_provenance')}</h2>"
            f"{_provenance(scenarios[0].header, lang)}"
            f"<h2>{say('h_limits')}</h2>{_bullets(LIMIT_KEYS, lang)}"
            f"<h2>{say('h_reading')}</h2>{_legend(lang)}"
            f"{_reading_tt_legend(scenarios, lang)}"
            f"{_statements(READING_STATEMENTS, lang)}"
            + "".join(_scenario_section(s, lang) for s in scenarios)
            + f'<p class="muted">{banner}.</p></body></html>\n')


# ---------------------------------------------------------------- main

def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="explain_view.py",
        description="Draw explain_runner output as one HTML page (MODEL).")
    parser.add_argument("--steps", nargs="+", required=True, metavar="FILE",
                        help="runner output files (contract + step lines)")
    parser.add_argument("--out", required=True, metavar="FILE",
                        help="HTML file to write")
    parser.add_argument("--repo", default=DEFAULT_REPO, metavar="DIR",
                        help="TIMPANI checkout (default: from this script)")
    parser.add_argument("--lang", default=DEFAULT_LANG,
                        choices=explain_text.LANGS,
                        help="language of the page (default: en)")
    return parser


def _read_header_blob(repo: str) -> str:
    path = os.path.join(repo, HEADER_REL_PATH)
    try:
        with open(path, "rb") as handle:
            return git_blob_sha1(handle.read())
    except OSError as err:
        raise OSError(f"cannot read {path}: {err.strerror}") from None


def _load_scenario(path: str, header: Record) -> Scenario:
    name = os.path.splitext(os.path.basename(path))[0]
    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        return build_scenario(name, validate_steps_file(lines, header))
    except (OSError, ValueError) as err:
        raise ValueError(f"{path}: {err}") from None


def _build_page(args: argparse.Namespace, runner: GitRunner) -> str:
    blob = _read_header_blob(args.repo)
    commit, dirty = git_provenance(args.repo, runner)
    header = model_header(commit, dirty, blob)
    loaded = tuple(_load_scenario(p, header) for p in args.steps)
    return render_page(order_scenarios(loaded), args.lang)


def _write(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def main(argv: Optional[Sequence[str]] = None,
         runner: GitRunner = run_git) -> int:
    try:
        args = _parser().parse_args(argv)
    except SystemExit as stop:
        return EXIT_OK if stop.code == 0 else EXIT_USAGE
    missing = [p for p in args.steps if not os.path.isfile(p)]
    if missing:
        print(f"{TOOL}: no such steps file: {missing[0]}", file=sys.stderr)
        return EXIT_USAGE
    try:
        _write(args.out, _build_page(args, runner))
    except (OSError, ValueError) as err:
        print(f"{TOOL}: {err}", file=sys.stderr)
        return EXIT_ERROR
    print(f"{TOOL}: wrote {args.out} ({len(args.steps)} scenario(s), MODEL)")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
