# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for the TT parts of the explain page
(scripts/target-verify/explain_view.py, explain_table.py and the TT text
catalogues explain_text_tt_en.py and explain_text_tt_ko.py): the TT
contract row and blocking term, the TT statements and limits, the TT
legend and table columns, the TT catalogues in both languages, escaping
and the rendering of every golden file.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import glob
import html
import os
import re
import string
import sys

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_DIR = os.path.dirname(SCRIPTS_DIR)
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import explain_table  # noqa: E402  (path set above)
import explain_text  # noqa: E402
import explain_text_tt_en  # noqa: E402
import explain_text_tt_ko  # noqa: E402
import explain_view  # noqa: E402

GOLDEN_DIR = os.path.join(REPO_DIR, "timpani-n", "tests", "explain",
                          "scenarios")
GOLDEN_FILES = sorted(glob.glob(os.path.join(GOLDEN_DIR, "*.golden")))
TT_STATEMENTS = ("tt_model", "tt_timing", "tt_priority", "tt_admission",
                 "tt_dmiss", "tt_slot", "tt_design")


def golden(name):
    header = explain_view.model_header("0123abc", False, "f" * 40)
    with open(os.path.join(GOLDEN_DIR, name + ".golden"),
              encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    return explain_view.build_scenario(
        name, explain_view.validate_steps_file(lines, header))


def fake_git(args, cwd):
    answers = {"rev-parse": (0, "0123abc\n"), "diff": (0, "")}
    return explain_view.GitResult(*answers[args[0]])


def placeholders(template):
    return sorted(name for _, name, _, _ in string.Formatter().parse(template)
                  if name is not None)


def section_of(page, name):
    start = page.index(f"Scenario: {name}")
    end = page.find("<section>", start)
    return page[start:] if end < 0 else page[start:end]


# ---------------------------------------------------------------- records

def test_build_scenario_keeps_the_tt_contract_apart_from_the_steps():
    # Arrange / Act
    s = golden("tt_alone")

    # Assert
    assert s.contract["class"] == "cbs" and s.tt["class"] == "tt"
    assert all(r["kind"] == "step" for r in s.steps)


def test_build_scenario_refuses_a_tt_contract_first():
    # Arrange
    header = explain_view.model_header("0123abc", False, "f" * 40)
    with open(os.path.join(GOLDEN_DIR, "tt_alone.golden"),
              encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    swapped = [lines[1], lines[0]] + lines[2:]
    records = explain_view.validate_steps_file(swapped, header)

    # Act / Assert
    with pytest.raises(ValueError, match="class cbs"):
        explain_view.build_scenario("tt_alone", records)


def test_build_scenario_refuses_a_wrong_blocking_term():
    # Arrange
    s = golden("tt_preempts_job")
    records = (s.header, s.contract,
               {**s.tt, "derived_tt_blocking_us": 1}) + s.steps

    # Act / Assert
    with pytest.raises(ValueError, match="derived_tt_blocking_us 1"):
        explain_view.build_scenario("x", records)


@pytest.mark.parametrize("key", ["period_us", "wcet_us", "deadline_us",
                                 "max_dmiss"])
def test_build_scenario_refuses_a_recorded_tt_contract_without_a_value(key):
    # Arrange: a recorded contract may carry null; the picture cannot
    s = golden("tt_alone")
    records = (s.header, s.contract,
               {**s.tt, "origin": "scheduler_log", key: None}) + s.steps

    # Act / Assert
    with pytest.raises(ValueError, match=f"TT contract {key}"):
        explain_view.build_scenario("x", records)


def test_main_reports_a_null_tt_period_as_an_error_not_a_traceback(
        tmp_path, capsys):
    # Arrange: tt_alone.golden with "period_us":null in the TT contract
    with open(os.path.join(GOLDEN_DIR, "tt_alone.golden"),
              encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    lines[1] = lines[1].replace('"period_us":10000', '"period_us":null')
    steps = tmp_path / "tt_alone.jsonl"
    steps.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Act
    code = explain_view.main(["--steps", str(steps), "--out",
                              str(tmp_path / "x.html"), "--repo", REPO_DIR],
                             runner=fake_git)

    # Assert
    assert code == explain_view.EXIT_ERROR
    assert "period_us" in capsys.readouterr().err


# ---------------------------------------------------------------- contract

def test_contract_table_has_a_tt_row_with_wcet_and_max_dmiss():
    # Arrange
    s = golden("tt_alone")

    # Act
    page = explain_view.render_page((s,))

    # Assert
    assert "<th>wcet_us</th>" in page and "<th>max_dmiss</th>" in page
    assert ("<tr><td>brake</td><td>tt</td><td></td><td>10000</td>"
            "<td>5000</td><td></td><td>2000</td><td>1</td>"
            "<td>scenario</td></tr>") in page


def test_blocking_term_sits_next_to_the_contracts_labelled_p2_not_built():
    # Arrange
    s = golden("tt_late_promote")

    # Act
    page = explain_view.render_page((s,))

    # Assert
    assert ("derived_tt_blocking_us = 4000 us: B_tt(L) for L = deadline_us "
            "15000 us of the CBS task") in page
    assert "P2, not built: timpani-o has no such term" in page


def test_a_scenario_without_tt_keeps_its_contract_table_and_columns():
    # Arrange
    s = golden("normal")

    # Act
    page = explain_view.render_page((s,))

    # Assert
    assert "<th>wcet_us</th>" not in page
    assert "derived_tt_blocking_us =" not in page
    assert "<th>tt_active</th>" not in page
    assert 'class="sw ttrun"' not in page


# ---------------------------------------------------------------- table

def test_step_table_adds_the_tt_columns_after_the_job_columns():
    # Arrange
    s = golden("tt_alone")

    # Act
    table = explain_table.step_table(s.steps, 20000, "en", s.tt)

    # Assert
    heads = re.findall(r"<th[^>]*>([^<]+)</th>", table)
    late = heads.index("Job late (us)")
    assert heads[late + 1:late + 6] == ["tt_active", "slice (us)",
                                        "TT deadline (us)", "TT late (us)",
                                        "TT misses"]
    rows = re.findall(r'<tr class="step[^"]*">.*?</tr>', table)
    assert all(row.count("<td") == len(heads) for row in rows)


def test_step_row_of_a_tt_miss_is_marked():
    # Arrange
    s = golden("tt_alone")

    # Act
    table = explain_table.step_table(s.steps, 20000, "en", s.tt)

    # Assert
    assert table.count('<tr class="step ttmiss">') == 3


# ---------------------------------------------------------------- page

@pytest.mark.parametrize("lang", explain_text.LANGS)
def test_tt_statements_and_limits_are_folded_in_with_the_others(lang):
    # Arrange
    page = explain_view.render_page((golden("normal"),), lang)

    # Act
    folded = page[page.index("<details"):page.index("</details>")]

    # Assert
    for name in TT_STATEMENTS:
        assert html.escape(explain_text.text(lang, f"st_{name}")) in folded
    for n in range(13, 17):
        assert html.escape(explain_text.text(lang, f"limit_{n}")) in page


def test_old_statement_that_tt_is_not_modelled_is_gone():
    # Arrange / Act
    page = explain_view.render_page((golden("tt_alone"),))

    # Assert
    assert "TT slots are not modelled" not in page
    assert "no TT slots" not in page
    assert "cbs_replenish_kick and promote_stats_add" not in page


def test_tt_legend_appears_with_tt_scenarios_only():
    # Arrange
    tt_page = explain_view.render_page((golden("normal"),
                                        golden("tt_alone")))
    plain = explain_view.render_page((golden("normal"),))

    # Act
    reading = tt_page[tt_page.index("How to read"):
                      tt_page.index("<section>")]

    # Assert
    assert 'class="sw ttslot"' in reading
    assert 'class="sw ttslot"' in section_of(tt_page, "tt_alone")
    assert 'class="sw ttslot"' not in section_of(tt_page, "normal")
    assert 'class="sw ttslot"' not in plain
    assert "TT slot (table data, nothing enforces its end)" in tt_page


def test_every_tt_legend_class_has_a_style():
    # Arrange / Act
    style = explain_view.STYLE

    # Assert
    for cls in explain_view.TT_LEGEND_CLASSES:
        assert f".sw.{cls}" in style, cls
    for cls in ("ttslot", "ttrun", "ttrel", "ttdl", "ttlate", "ttholds",
                "mk-ttpreempt", "mk-kick", "mk-nokick", "mk-ttoverrun",
                "mk-ttdmiss", "mk-ttreport"):
        assert f"svg .{cls}" in style, cls


def test_page_escapes_tt_text_taken_from_input():
    # Arrange
    s = golden("tt_alone")
    hostile = explain_view.Scenario(s.name, s.header, s.contract, s.steps,
                                    {**s.tt, "task": "<i>x</i>"})

    # Act
    page = explain_view.render_page((hostile,))

    # Assert
    assert "<i>x</i>" not in page
    assert "&lt;i&gt;x&lt;/i&gt;" in page


@pytest.mark.parametrize("lang", explain_text.LANGS)
def test_all_goldens_render_in_both_languages_without_resources(tmp_path,
                                                                lang):
    # Arrange
    out = tmp_path / f"explain-{lang}.html"

    # Act
    code = explain_view.main(["--steps", *GOLDEN_FILES, "--out", str(out),
                              "--repo", REPO_DIR, "--lang", lang],
                             runner=fake_git)

    # Assert
    page = out.read_text(encoding="utf-8")
    assert code == explain_view.EXIT_OK
    assert page.count("<svg") == len(GOLDEN_FILES) == 13
    assert page.count('class="ttrun"') == 5 + 4 + 2 + 3 + 2
    assert re.findall(r'\b(?:src|href)\s*=\s*["\']([^"\']*)', page) == []
    assert "<script" not in page and "url(" not in page


# ---------------------------------------------------------------- catalogue

def test_tt_catalogues_have_the_same_keys_and_placeholders():
    # Arrange
    en, ko = explain_text_tt_en.TEXT, explain_text_tt_ko.TEXT

    # Act
    keys = sorted(set(en) ^ set(ko))
    differing = [k for k in en if placeholders(en[k]) != placeholders(ko[k])]

    # Assert
    assert keys == [] and differing == []


def test_tt_catalogues_do_not_override_a_base_key():
    # Arrange
    import explain_text_en

    # Act
    both = sorted(set(explain_text_en.TEXT) & set(explain_text_tt_en.TEXT))

    # Assert
    assert both == []


KO_TT_TERMS = ("TT 태스크", "TT 슬롯", "슬롯 시작", "슬롯 끝", "TT 활성화",
               "선점", "TT 점유", "TT 초과 실행", "수용 판정의 블로킹 항",
               "격리 CPU", "마감 실패", "누적 마감 실패 횟수", "허용 임계치",
               "백업 보충", "승격", "디스패치", "hyperperiod")


def test_korean_tt_catalogue_uses_the_terms_of_the_korean_documents():
    # Arrange
    text = " ".join(explain_text_tt_ko.TEXT.values())

    # Act
    missing = [t for t in KO_TT_TERMS if t not in text]

    # Assert
    assert missing == []


def test_korean_tt_catalogue_never_uses_release_loanword_or_gongyu():
    # Arrange / Act
    found = [(k, w) for k, v in explain_text_tt_ko.TEXT.items()
             for w in ("릴리스", "릴리즈", "공유") if w in v]

    # Assert
    assert found == []


@pytest.mark.parametrize("key,needles", [
    ("st_tt_priority", ("CBS-002", "TIM-007", "D-09 (3)")),
    ("st_tt_admission", ("D-09 (3)", "CBS-004", "0.80",
                         "floor(L / P) * W + min(W, L mod P)")),
    ("st_tt_dmiss", ("DDR-007 §4.4", "fault_monitor.cpp", "max_dmiss")),
    ("st_tt_slot", ("DDR-007 §4.3.1", "D-23", "D-09")),
    ("st_tt_design", ("DDR-012 §4.2", "DDR-012 §4.3", "SCX_KICK_IDLE",
                      "D-06", "D-07")),
    ("st_tt_timing", ("CLOCK_REALTIME", "PTP", "DDR-011")),
    ("st_tt_model", ("cbs_replenish_kick", "bpf_*", "node_*",
                     "derived_tt_slot_overrun", "derived_tt_blocking_us",
                     "Phase 0")),
])
def test_both_languages_cite_the_same_sources_in_tt_statements(key,
                                                               needles):
    # Arrange / Act
    texts = [explain_text.text(lang, key) for lang in explain_text.LANGS]

    # Assert
    for needle in needles:
        assert all(needle in t for t in texts), needle


def test_derived_captions_say_planned_not_implemented_in_both_languages():
    # Arrange / Act
    en = explain_text.text("en", "cap_tt_overrun", over=1, slot_end=2)
    ko = explain_text.text("ko", "cap_tt_overrun", over=1, slot_end=2)

    # Assert
    assert "planned in the design" in en and "not implemented" in en
    assert "설계에 계획되어" in ko and "구현되지 않았다" in ko


# ---------------------------------------------------------------- reader

@pytest.mark.parametrize("lang", explain_text.LANGS)
def test_tt_intro_is_a_top_statement_before_scope_and_not_folded(lang):
    # Arrange
    page = explain_view.render_page((golden("normal"),), lang)

    # Act
    before = page[:page.index("<details")]

    # Assert
    top = explain_view.TOP_STATEMENTS
    assert top.index("tt_what") == top.index("scope") - 1
    assert html.escape(explain_text.text(lang, "st_tt_what")) in before
    for needle in ("TT", "L1", "L2", "Timer Master", "timpani-o"):
        assert needle in explain_text.text(lang, "st_tt_what"), needle


def test_tt_intro_spells_out_time_triggered():
    # Arrange / Act
    text = explain_text.text("en", "st_tt_what")

    # Assert
    assert "time-triggered" in text


def test_where_tt_timing_comes_from_precedes_what_is_modelled():
    # Arrange / Act
    more = explain_view.MORE_STATEMENTS

    # Assert
    assert more.index("tt_timing") < more.index("tt_model")


@pytest.mark.parametrize("key,needles", [
    ("st_tt_priority", ("kernel/sched/ext.c",)),
    ("st_tt_design", ("REQ-008 CBS-002", "DDR-007 §2.1", "D-07")),
    ("st_tt_timing", ("DDR-003 §6", "DDR-001")),
    ("st_tt_model", ("tt_active", "bpf_*")),
    ("st_scope", ("tt_active", "bpf_*")),
])
def test_tt_statements_name_their_sources_in_both_languages(key, needles):
    # Arrange / Act
    texts = [explain_text.text(lang, key) for lang in explain_text.LANGS]

    # Assert
    for needle in needles:
        assert all(needle in t for t in texts), needle


@pytest.mark.parametrize("key", ["cap_slice_tt", "cap_tt_release_preempts"])
def test_captions_that_rest_on_the_kernel_reading_say_so(key):
    # Arrange / Act
    texts = {lang: explain_text.text(lang, key, slice=1, next=2)
             for lang in explain_text.LANGS}

    # Assert
    assert "kernel/sched/ext.c" in texts["en"]
    assert "not verified on a target" in texts["en"]
    assert "kernel/sched/ext.c" in texts["ko"]
    assert "타깃에서 확인되지 않았다" in texts["ko"]


def test_tt_priority_says_the_kernel_reading_is_not_verified():
    # Arrange / Act
    en = explain_text.text("en", "st_tt_priority")
    ko = explain_text.text("ko", "st_tt_priority")

    # Assert
    assert "not verified on a target" in en
    assert "타깃에서 확인되지 않았다" in ko


@pytest.mark.parametrize("key", ["st_scope", "st_tt_model"])
def test_replenish_kick_is_called_with_a_restated_tt_active(key):
    # Arrange / Act
    en = explain_text.text("en", key)
    ko = explain_text.text("ko", key)

    # Assert
    assert "tt_active restated from the order of the TT inputs" in en
    assert "TT 입력의 순서에서 옮겨 적은 tt_active" in ko


def test_tim_007_is_stated_as_a_statistical_requirement():
    # Arrange / Act
    en = explain_text.text("en", "st_tt_priority")
    ko = explain_text.text("ko", "st_tt_priority")

    # Assert
    assert "statistically unchanged" in en
    assert "promises TT that CBS does not change its jitter" not in en
    assert "통계적으로 달라지지 않기를 요구" in ko


def test_tt_active_column_has_a_plain_tooltip():
    # Arrange
    s = golden("tt_alone")

    # Act
    tables = {lang: explain_table.step_table(s.steps, s.contract["mit_us"],
                                             lang, s.tt)
              for lang in explain_text.LANGS}

    # Assert
    for lang, table in tables.items():
        tip = html.escape(explain_text.text(lang, "tip_col_tt_active"))
        assert f'<th title="{tip}">' in table
    assert "a TT task is runnable on this CPU" in explain_text.text(
        "en", "tip_col_tt_active")


def test_korean_tt_wording_follows_the_review():
    # Arrange
    ko = explain_tt_ko_text()

    # Act / Assert
    assert "디스패치 보류" not in ko
    assert "디스패치 대기(TT 우선)" in explain_text.text("ko", "st_tt_model")
    assert "Phase 0 handover" not in ko
    assert "Phase 0 인계(handover" in explain_text.text("ko", "st_tt_model")
    assert "Phase 0 인계(handover" in explain_text.text("ko", "limit_16")
    assert "timing_ready_callback_" in explain_text.text("ko",
                                                         "st_tt_design")
    assert "TT 활성화했다" not in ko
    assert "TT 활성화된다(" not in ko


def explain_tt_ko_text():
    return " ".join(explain_text_tt_ko.TEXT.values())
