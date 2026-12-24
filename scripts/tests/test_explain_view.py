# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/explain_view.py: provenance, records,
the page and the command line. The drawing is tested in
test_explain_draw.py.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import glob
import hashlib
import json
import os
import re
import sys

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_DIR = os.path.dirname(SCRIPTS_DIR)
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import explain_view  # noqa: E402  (path set above)
import rec_schema  # noqa: E402

GOLDEN_DIR = os.path.join(REPO_DIR, "timpani-n", "tests", "explain",
                          "scenarios")
GOLDEN_FILES = sorted(glob.glob(os.path.join(GOLDEN_DIR, "*.golden")))

CONTRACT = rec_schema.contract(task="demo", task_class="cbs", budget_us=2000,
                               period_us=20000, deadline_us=5000,
                               mit_us=20000, origin="scenario")


def golden_lines(name):
    with open(os.path.join(GOLDEN_DIR, name + ".golden"),
              encoding="utf-8") as handle:
        return handle.read().splitlines()


def golden_steps(name):
    header = explain_view.model_header("0123abc", False, "f" * 40)
    records = explain_view.validate_steps_file(golden_lines(name), header)
    return explain_view.build_scenario(name, records).steps


OVERRUN = golden_steps("overrun_throttle")


def runner_lines(contract=CONTRACT, steps=OVERRUN):
    return [json.dumps(contract)] + [json.dumps(s) for s in steps]


def write_steps(tmp_path, name, lines):
    path = tmp_path / name
    path.write_text("".join(line + "\n" for line in lines))
    return str(path)


def fake_git(responses):
    """A git runner that answers from a dict keyed by the first git arg."""
    calls = []

    def runner(args, cwd):
        calls.append(tuple(args))
        answer = responses[args[0]]
        if isinstance(answer, Exception):
            raise answer
        return explain_view.GitResult(*answer)
    runner.calls = calls
    return runner


GOOD_GIT = fake_git({"rev-parse": (0, "0123abc\n"), "diff": (0, "")})


def fake_repo(tmp_path, content=b"int x;\n"):
    header = tmp_path / "timpani-n" / "src" / "bpf" / "job_fsm.h"
    header.parent.mkdir(parents=True)
    header.write_bytes(content)
    return str(tmp_path)


def a_scenario(steps=OVERRUN, contract=CONTRACT, name="late", dirty=False):
    header = explain_view.model_header("0123abc", dirty, "f" * 40)
    records = rec_schema.validate_lines(
        [json.dumps(header)] + runner_lines(contract, steps))
    return explain_view.build_scenario(name, records)


# ---------------------------------------------------------------- provenance

def test_git_blob_sha1_matches_git_hash_object():
    # Arrange: `printf 'hello\n' | git hash-object --stdin`
    expected = "ce013625030ba8dba906f756967f9e9ca394464a"

    # Act / Assert
    assert explain_view.git_blob_sha1(b"hello\n") == expected


def test_git_provenance_reads_commit_and_clean_tree():
    # Arrange
    runner = fake_git({"rev-parse": (0, "0123abc\n"), "diff": (0, "")})

    # Act
    commit, dirty = explain_view.git_provenance("/repo", runner)

    # Assert
    assert (commit, dirty) == ("0123abc", False)
    assert runner.calls[1][-1] == explain_view.HEADER_REL_PATH


def test_git_provenance_reports_a_changed_header_as_dirty():
    runner = fake_git({"rev-parse": (0, "0123abc\n"), "diff": (1, "")})

    assert explain_view.git_provenance("/repo", runner) == ("0123abc", True)


@pytest.mark.parametrize("responses", [
    {"rev-parse": FileNotFoundError("git"), "diff": (0, "")},
    {"rev-parse": (128, ""), "diff": (0, "")},
    {"rev-parse": (0, "abc\n"), "diff": (129, "")},
    {"rev-parse": (0, "abc\n"), "diff": OSError("timeout")},
])
def test_git_provenance_falls_back_to_unknown_when_git_fails(responses):
    # Arrange
    runner = fake_git(responses)

    # Act
    result = explain_view.git_provenance("/repo", runner)

    # Assert
    assert result == ("unknown", "unknown")


def test_model_header_is_a_valid_model_header():
    # Arrange
    header = explain_view.model_header("abc", "unknown", "f" * 40)

    # Act
    records = rec_schema.validate_lines([json.dumps(header)])

    # Assert
    assert records[0]["src"] == "MODEL"
    assert records[0]["clock"] == "MODEL_US"
    assert records[0]["node"] == "model"
    assert records[0]["masked"] is True


# ---------------------------------------------------------------- scenario

def test_build_scenario_refuses_a_measured_header():
    # Arrange
    header = explain_view.model_header("a", False, "b")
    measured = {**header, "src": "MEASURED", "run": "verdict",
                "clock": "MONOTONIC"}
    records = rec_schema.validate_lines(
        [json.dumps(measured)] + runner_lines())

    # Act / Assert
    with pytest.raises(ValueError, match="MEASURED"):
        explain_view.build_scenario("x", records)


def test_build_scenario_refuses_a_file_without_steps():
    # Arrange
    header = explain_view.model_header("a", False, "b")
    records = rec_schema.validate_lines(
        [json.dumps(header), json.dumps(CONTRACT)])

    # Act / Assert
    with pytest.raises(ValueError, match="step"):
        explain_view.build_scenario("x", records)


def test_build_scenario_refuses_a_step_before_the_contract():
    # Arrange
    header = explain_view.model_header("a", False, "b")
    lines = [json.dumps(header), json.dumps(OVERRUN[0]), json.dumps(CONTRACT)]
    records = rec_schema.validate_lines(lines)

    # Act / Assert
    with pytest.raises(ValueError, match="contract"):
        explain_view.build_scenario("x", records)


def test_build_scenario_refuses_a_contract_without_budget():
    contract = {**CONTRACT, "budget_us": None}

    with pytest.raises(ValueError, match="budget_us"):
        a_scenario(contract=contract)


@pytest.mark.parametrize("key", ["t_us", "remaining_us"])
def test_build_scenario_refuses_a_step_without_a_value_it_draws(key):
    # Arrange
    steps = (OVERRUN[0], {**OVERRUN[1], key: None})

    # Act / Assert
    with pytest.raises(ValueError, match=f"step 2 .*{key}"):
        a_scenario(steps=steps)


def test_build_scenario_refuses_a_step_earlier_than_the_one_before():
    # Arrange
    steps = (OVERRUN[0], OVERRUN[1], {**OVERRUN[3], "t_us": 1000},
             {**OVERRUN[4], "t_us": 500})

    # Act / Assert
    with pytest.raises(ValueError, match="step 4 .*500.*earlier.*1000"):
        a_scenario(steps=steps)


# ---------------------------------------------------------------- page

def test_page_has_the_model_banner_provenance_and_statements():
    # Arrange
    scenario = a_scenario()

    # Act
    page = explain_view.render_page((scenario,))

    # Assert
    assert "MODEL - not a measurement" in page
    assert "0123abc" in page
    assert "f" * 40 in page
    assert "<dt>Execution interval versus Job</dt>" in page
    assert "the promote time is a scenario input" in page
    assert "Model limits" in page
    assert page.count("<svg") == 1


@pytest.mark.parametrize("needle", [
    # B1: vocabulary and scope
    "An execution interval runs from a kernel activation of the sleeping "
    "worker to its voluntary sleep",
    "A Job is the processing of one Event (one Event = one Job, D-18)",
    "ends when the worker reports done",
    "the BPF scheduler knows nothing about Jobs",
    "(1) Rules executed from job_fsm.h",
    "(2) Behaviour built in the code and restated by this tool",
    "(3) P2, not built: derived_miss_throttled, derived_miss_not_started",
    "it does not say whether code exists",
    "Rejected posts such as a full queue",
    "are built in the code but not modelled",
    "No budget rule reads the Event/Job layer, the MIT or the deadline",
    # B2: deadline miss
    "(arrival + D, strict: now &gt; t_dl)",
    "whatever the scheduler state: running, preempted, throttled or CPU idle",
    "marked once and never cleared",
    "a done exactly at the deadline is on time",
    "the DeadlineMonitor of TIMPANI-N scans the Jobs every 1 ms",
    "the detection latency is not modelled",
    "these flags are P2 and not built",
    "once per workload (D-27)",
    # B3: BUDGET_EXCEED and ENQ_LAST
    "once per episode (DDR-008 D-10)",
    "needs a build with TIMPANI_SCX_ENQ_LAST=1",
    "A throttle at wake-up happens in the default build too",
    "TIMPANI_SCX_ENQ_LAST=1 is not verified on a target",
    "throttled at most once per wake-up (issue #84, open)",
    # P-a and admission
    "A server that keeps its declaration is never throttled",
    "the next Job starts without a kernel activation on what is left of "
    "the window",
    "recommends a margin between D and the MIT",
    "0 &lt; runtime &lt;= deadline &lt;= period, where the period is the "
    "MIT, DDR-008 D-29",
    "U_tt + U_cbs + 0.02 &lt;= 0.80",
    "the CPU holds at most 16 L2 tasks",
    "This formula is P2 and not built in timpani-o (D-26)",
    "checks period_us &lt;= mit_us, deadline_us &lt;= mit_us and "
    "budget_us &lt;= deadline_us",
    # late promotion, TT
    "again 1 ms later (DDR-008 D-07)",
    "retries at 1 ms only REPLENISH_FAST_RETRIES (8) times and then once "
    "per period",
    "It does not kick while a TT task is active on that CPU",
    # P-a boundary, time line
    "(in this one-task model only with TIMPANI_SCX_ENQ_LAST=1)",
    "remaining_us changes only at run_end (cbs_charge in stopping)",
    "the promote time is a scenario input",
    # TT
    "One TT task on the CPU of the CBS task, released every period",
    "it blocks only in its wait call",
    "Code called directly: cbs_replenish_kick of job_fsm.h",
    "A TT release preempts a running CBS task at once (bpf_tt_preempt;",
    "This formula is P2: timpani-o has no such term",
    "it is judged only when the TT task returns to its wait call",
    "sends one report per workload when the count exceeds max_dmiss",
    "No code compares the slot end with a running TT task",
    "planned in the design, not implemented",
    "timpani-n has no time synchronisation code between nodes",
    "the page shows the code",
])
def test_page_carries_the_statements_of_the_readme(needle):
    # Arrange / Act
    page = explain_view.render_page((a_scenario(),))

    # Assert
    statements = page.split("<section>")[0]
    assert needle in statements


def test_page_does_not_claim_that_no_deadline_monitor_exists():
    # Arrange / Act
    page = explain_view.render_page((a_scenario(),))

    # Assert
    assert "has no deadline monitor" not in page
    assert "no BUDGET_EXCEED fault is emitted" not in page


def test_page_has_the_model_banner_at_the_top_and_at_the_end():
    # Arrange
    top = '<div class="banner" role="note">MODEL - not a measurement</div>'
    end = '<p class="muted">MODEL - not a measurement.</p></body></html>'

    # Act
    page = explain_view.render_page((a_scenario(),))

    # Assert
    assert top in page
    assert page.index(top) < page.index("<h2>")
    assert page.rstrip().endswith(end)


@pytest.mark.parametrize("dirty,text", [
    (True, "true (job_fsm.h differs from the commit)"),
    (False, "false"),
    ("unknown", "unknown"),
])
def test_page_provenance_row_shows_the_dirty_value(dirty, text):
    # Arrange
    scenario = a_scenario(dirty=dirty)

    # Act
    page = explain_view.render_page((scenario,))

    # Assert
    assert f'<tr><th>dirty</th><td class="mono">{text}</td></tr>' in page


def rows_of(page):
    return re.findall(r'<tr class="step[^"]*">.*?</tr>', page)


def test_step_table_has_the_scheduler_and_the_job_columns():
    # Arrange / Act
    page = explain_view.render_page((a_scenario(),))

    # Assert
    heads = re.findall(r"<th>([^<]*)</th>", page.split('class="steps"')[1])
    assert heads == ["t (us)", "input", "origin", "rule",
                     "execution interval", "Job in progress", "queued Jobs",
                     "throttled", "remaining (us)", "window end (us)",
                     "Job of the step", "its absolute deadline (us)",
                     "Job late (us)", "flags", "what happened"]


def test_step_row_of_the_deadline_step_is_marked_as_a_tool_miss():
    # Arrange
    page = explain_view.render_page((a_scenario(),))

    # Act
    rows = rows_of(page)

    # Assert: post, activate, enqueue, run_start, run_end, enqueue, deadline
    row = rows[6]
    assert row.startswith('<tr class="step miss tool">')
    assert ('<td class="num">5000</td><td class="nowrap"><code>deadline'
            '</code></td><td class="nowrap"><code>tool</code></td>' in row)
    assert ('<td class="num">1</td><td class="num">1</td>'
            '<td class="num">0</td><td class="num">1</td>'
            '<td class="num">0</td><td class="num">20000</td>'
            '<td class="num">1</td><td class="num">5000</td>'
            '<td class="num"></td>' in row)
    assert ("<code>THROTTLED derived_deadline_miss derived_miss_throttled"
            "</code>" in row)


def test_step_row_of_a_late_done_shows_how_late_the_job_was():
    # Arrange
    rows = rows_of(explain_view.render_page((a_scenario(),)))

    # Act
    row = rows[9]

    # Assert
    assert row.startswith('<tr class="step late">')
    assert '<td class="num">5000</td><td class="num">16000</td>' in row


def test_step_table_keeps_input_origin_and_rule_names_on_one_line():
    # Arrange
    page = explain_view.render_page((a_scenario(),))

    # Act
    rows = rows_of(page)

    # Assert
    assert "td.nowrap{white-space:nowrap}" in page
    for row in rows:
        assert len(re.findall(r'<td class="nowrap"><code>', row)) == 3


def test_page_has_one_table_row_per_step():
    # Arrange
    scenario = a_scenario()

    # Act
    page = explain_view.render_page((scenario,))

    # Assert
    assert page.count('<tr class="step') == len(OVERRUN)


def test_page_escapes_every_text_taken_from_input():
    # Arrange
    contract = {**CONTRACT, "task": "<b>t</b>"}
    steps = ({**OVERRUN[1], "rule": "<i>rule</i>"},)
    scenario = a_scenario(steps=steps, contract=contract, name="<s>n")

    # Act
    page = explain_view.render_page((scenario,))

    # Assert
    for raw in ("<b>t</b>", "<i>rule</i>", "<s>n"):
        assert raw not in page
    assert "&lt;b&gt;t&lt;/b&gt;" in page
    assert "&lt;i&gt;rule&lt;/i&gt;" in page


def test_page_loads_no_external_resource_and_no_script():
    # Arrange
    page = explain_view.render_page((a_scenario(),))

    # Act
    refs = re.findall(r'\b(?:src|href)\s*=\s*["\']([^"\']*)', page)

    # Assert
    assert refs == []
    assert "<script" not in page
    assert "@import" not in page
    assert "url(" not in page


# ---------------------------------------------------------------- main

def test_main_writes_one_html_file_and_returns_ok(tmp_path):
    # Arrange
    repo = fake_repo(tmp_path / "repo")
    steps = write_steps(tmp_path, "late.jsonl", runner_lines())
    out = tmp_path / "explain.html"

    # Act
    code = explain_view.main(["--steps", steps, "--out", str(out),
                              "--repo", repo], runner=GOOD_GIT)

    # Assert
    assert code == explain_view.EXIT_OK == 0
    page = out.read_text()
    assert explain_view.git_blob_sha1(b"int x;\n") in page
    assert "0123abc" in page


def test_main_uses_unknown_when_git_is_missing(tmp_path):
    # Arrange
    repo = fake_repo(tmp_path / "repo")
    steps = write_steps(tmp_path, "late.jsonl", runner_lines())
    out = tmp_path / "explain.html"
    runner = fake_git({"rev-parse": FileNotFoundError("git"),
                       "diff": FileNotFoundError("git")})

    # Act
    code = explain_view.main(["--steps", steps, "--out", str(out),
                              "--repo", repo], runner=runner)

    # Assert
    assert code == explain_view.EXIT_OK
    assert "unknown" in out.read_text()


def test_main_returns_usage_error_for_a_missing_steps_file(tmp_path):
    # Arrange
    repo = fake_repo(tmp_path / "repo")
    out = tmp_path / "explain.html"

    # Act
    code = explain_view.main(["--steps", str(tmp_path / "none.jsonl"),
                              "--out", str(out), "--repo", repo],
                             runner=GOOD_GIT)

    # Assert
    assert code == explain_view.EXIT_USAGE == 2
    assert not out.exists()


def test_main_returns_usage_error_without_arguments(capsys):
    # Arrange / Act
    code = explain_view.main([], runner=GOOD_GIT)

    # Assert
    assert code == explain_view.EXIT_USAGE
    assert "usage" in capsys.readouterr().err


def test_main_returns_error_for_invalid_records(tmp_path, capsys):
    # Arrange
    repo = fake_repo(tmp_path / "repo")
    bad = runner_lines()[:1] + ['{"kind":"step","t_us":1.5}']
    steps = write_steps(tmp_path, "bad.jsonl", bad)
    out = tmp_path / "explain.html"

    # Act
    code = explain_view.main(["--steps", steps, "--out", str(out),
                              "--repo", repo], runner=GOOD_GIT)

    # Assert
    assert code == explain_view.EXIT_ERROR == 1
    err = capsys.readouterr().err
    assert "bad.jsonl:" in err and "line 2:" in err  # the file's own line
    assert not out.exists()


def test_main_refuses_a_measured_header_in_a_steps_file(tmp_path, capsys):
    # Arrange
    repo = fake_repo(tmp_path / "repo")
    header = {**explain_view.model_header("a", False, "b"),
              "src": "MEASURED", "run": "verdict", "clock": "MONOTONIC"}
    steps = write_steps(tmp_path, "m.jsonl",
                        [json.dumps(header)] + runner_lines())
    out = tmp_path / "explain.html"

    # Act
    code = explain_view.main(["--steps", steps, "--out", str(out),
                              "--repo", repo], runner=GOOD_GIT)

    # Assert
    assert code == explain_view.EXIT_ERROR
    assert "MEASURED" in capsys.readouterr().err


def test_main_returns_error_when_the_fsm_header_is_missing(tmp_path):
    # Arrange
    steps = write_steps(tmp_path, "late.jsonl", runner_lines())
    out = tmp_path / "explain.html"

    # Act
    code = explain_view.main(["--steps", steps, "--out", str(out),
                              "--repo", str(tmp_path)], runner=GOOD_GIT)

    # Assert
    assert code == explain_view.EXIT_ERROR


def test_main_returns_error_when_the_output_cannot_be_written(tmp_path):
    # Arrange
    repo = fake_repo(tmp_path / "repo")
    steps = write_steps(tmp_path, "late.jsonl", runner_lines())
    out = tmp_path / "no-such-dir" / "explain.html"

    # Act
    code = explain_view.main(["--steps", steps, "--out", str(out),
                              "--repo", repo], runner=GOOD_GIT)

    # Assert
    assert code == explain_view.EXIT_ERROR


def test_main_renders_every_real_golden_file(tmp_path):
    # Arrange
    out = tmp_path / "explain.html"
    assert len(GOLDEN_FILES) == 13

    # Act
    code = explain_view.main(["--steps", *GOLDEN_FILES, "--out", str(out),
                              "--repo", REPO_DIR], runner=GOOD_GIT)

    # Assert: misses: overrun_throttle 1, late_promote 2,
    # arrival_during_job 1, tt_overrun_job_miss 1; BUDGET_EXCEED: overrun
    # 1, late_promote 1, mit_violation 1, mit_conforming 2,
    # arrival_during_job 2, tt_late_promote 1
    assert code == explain_view.EXIT_OK
    page = out.read_text()
    assert page.count("<svg") == 13
    assert page.count('<circle class="mk-miss"') == 5
    assert page.count('<circle class="mk-budgetexceed"') == 8
    assert page.count('<tr class="step') == sum(
        sum('"kind":"step"' in line for line in golden_lines(
            os.path.splitext(os.path.basename(p))[0]))
        for p in GOLDEN_FILES)
    with open(os.path.join(REPO_DIR, explain_view.HEADER_REL_PATH),
              "rb") as handle:
        blob = explain_view.git_blob_sha1(handle.read())
    assert blob in page
    assert hashlib.sha1(b"").hexdigest() not in page


# ---------------------------------------------------------------- layout

def golden_scenario(name):
    header = explain_view.model_header("0123abc", False, "f" * 40)
    records = explain_view.validate_steps_file(golden_lines(name), header)
    return explain_view.build_scenario(name, records)


def test_only_the_first_statements_come_before_the_details_element():
    # Arrange
    page = explain_view.render_page((golden_scenario("normal"),))

    # Act
    before = page[:page.index("<details")]

    # Assert
    assert [n for n in explain_view.TOP_STATEMENTS] == ["model", "interval",
                                                        "tt_what", "scope"]
    assert "Execution interval versus Job" in before
    assert "Deadline miss" not in before
    assert page.index("<details") < page.index("<dt>Deadline miss</dt>")


def test_time_and_throttled_flag_statements_sit_with_the_reading_legend():
    # Arrange
    page = explain_view.render_page((golden_scenario("normal"),))

    # Act
    reading = page[page.index("How to read the pictures"):
                   page.index("<section>")]

    # Assert
    assert "Time and budget line" in reading
    assert "THROTTLED flag" in reading
    assert 'class="legend"' in reading


def test_every_statement_is_on_the_page_once():
    # Arrange / Act
    page = explain_view.render_page((golden_scenario("normal"),))

    # Assert
    names = (explain_view.TOP_STATEMENTS + explain_view.MORE_STATEMENTS
             + explain_view.READING_STATEMENTS)
    assert sorted(names) == sorted(explain_view.STATEMENT_NAMES)
    for name in names:
        assert page.count(f"<dt>{html_title(name)}</dt>") == 1, name


def html_title(name):
    import explain_text
    import html
    return html.escape(explain_text.text("en", f"st_{name}_title"))


@pytest.mark.parametrize("path", GOLDEN_FILES)
def test_every_shipped_scenario_has_a_summary_under_its_heading(path):
    # Arrange
    name = os.path.splitext(os.path.basename(path))[0]

    # Act
    page = explain_view.render_page((golden_scenario(name),))

    # Assert
    import explain_text
    import html
    summary = html.escape(explain_text.text("en", f"scn_{name}"))
    assert f'<p class="summary">{summary}</p>' in page


def test_ctest_output_name_finds_the_summary_and_unknown_names_have_none():
    # Arrange
    base = golden_scenario("normal")
    ctest = explain_view.Scenario("explain_normal", base.header,
                                  base.contract, base.steps)
    other = explain_view.Scenario("my_run", base.header, base.contract,
                                  base.steps)

    # Act
    pages = [explain_view.render_page((s,)) for s in (ctest, other)]

    # Assert
    assert pages[0].count('<p class="summary">') == 1
    assert pages[1].count('<p class="summary">') == 0
