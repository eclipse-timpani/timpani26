# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for the --lang option of scripts/target-verify/explain_view.py
and the text catalogues explain_text_en.py and explain_text_ko.py.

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

import explain_caption  # noqa: E402  (path set above)
import explain_draw  # noqa: E402
import explain_jobs  # noqa: E402
import explain_text  # noqa: E402
import explain_tt  # noqa: E402
import explain_view  # noqa: E402

GOLDEN_DIR = os.path.join(REPO_DIR, "timpani-n", "tests", "explain",
                          "scenarios")
GOLDEN_FILES = sorted(glob.glob(os.path.join(GOLDEN_DIR, "*.golden")))
GOLDEN_COUNT = 13

# The page catalogues: the base texts and the TT texts merged.
EN = explain_text.CATALOGUES["en"]
KO = explain_text.CATALOGUES["ko"]

NUMBER = re.compile(r"\d+")
HANGUL = re.compile(r"[가-힣]")
# A word a Korean text may keep in English: an identifier (has _ . or a
# digit, or is all capitals), a unit, or a field name.
IDENTIFIER = re.compile(r"^[^A-Za-z]*([A-Za-z]*[_.0-9][\w.]*|[A-Z][A-Z0-9_]*"
                        r"|us|ms|git|blob|true|false|job|kick|enqueue"
                        r"|task|class|origin|input|rule|flags|throttled"
                        r"|dirty|commit|schema|src|run|clock|node|tool"
                        r"|header_blob)?[^A-Za-z]*$")


def fake_git(args, cwd):
    answers = {"rev-parse": (0, "0123abc\n"), "diff": (0, "")}
    return explain_view.GitResult(*answers[args[0]])


def page_for(tmp_path, *lang_args):
    out = tmp_path / ("page" + "".join(lang_args) + ".html")
    code = explain_view.main(["--steps", *GOLDEN_FILES, "--out", str(out),
                              "--repo", REPO_DIR, *lang_args],
                             runner=fake_git)
    assert code == explain_view.EXIT_OK
    return out.read_text(encoding="utf-8")


def golden_scenarios():
    header = explain_view.model_header("0123abc", False, "f" * 40)
    found = []
    for path in GOLDEN_FILES:
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        records = explain_view.validate_steps_file(lines, header)
        found.append(explain_view.build_scenario(
            os.path.basename(path), records))
    return tuple(found)


def placeholders(template):
    return sorted(name for _, name, _, _ in string.Formatter().parse(template)
                  if name is not None)


def english_fragments(template):
    """Literal parts of an English template that are prose, not names."""
    parts = [literal.strip() for literal, _, _, _ in
             string.Formatter().parse(template)]
    return [p for p in parts if " " in p
            and not all(IDENTIFIER.match(w) for w in p.split())]


# ---------------------------------------------------------------- catalogues

def test_both_catalogues_have_exactly_the_same_keys():
    # Arrange
    en, ko = EN, KO

    # Act
    only_en = sorted(set(en) - set(ko))
    only_ko = sorted(set(ko) - set(en))

    # Assert
    assert only_en == [] and only_ko == []


def test_both_catalogues_use_the_same_placeholders_per_key():
    # Arrange
    en, ko = EN, KO

    # Act
    differing = [k for k in en if placeholders(en[k]) != placeholders(ko[k])]

    # Assert
    assert differing == []


def test_every_catalogue_value_is_a_string():
    # Arrange / Act
    bad = [(lang, k) for lang, cat in explain_text.CATALOGUES.items()
           for k, v in cat.items() if not isinstance(v, str) or not v]

    # Assert
    assert bad == []


def test_korean_catalogue_does_not_use_gongyu_for_cpu_time():
    # Arrange / Act
    found = [k for k, v in KO.items() if "공유" in v]

    # Assert
    assert found == []


KO_LITERAL_TRANSLATIONS = (
    "옛 윈도우",       # "old window": the documents use 옛 only for gen
    "실제로는",        # an addition the English does not make
    "값의 출처",       # 출처 is reserved for the provenance heading
    "안에 떨어",       # literal "falls inside"
    "enqueue에서",     # literal "at enqueue"
)


def test_korean_catalogue_avoids_known_literal_translations():
    # Arrange / Act
    found = sorted((k, bad) for k, v in KO.items()
                   for bad in KO_LITERAL_TRANSLATIONS if bad in v)

    # Assert
    assert found == []


def test_korean_catalogue_uses_chulcheo_only_for_the_provenance_heading():
    # Arrange / Act
    found = [k for k, v in KO.items()
             if "출처" in v and k != "h_provenance"]

    # Assert
    assert found == []


def test_korean_marker_tooltip_labels_the_time_as_a_time():
    # Arrange / Act
    tip = explain_text.text("ko", "tip_marker", label="Job 2: 8000 us",
                            t=8000)

    # Assert
    assert tip == "Job 2: 8000 us (시각 8000 us)"


def test_text_raises_for_an_unknown_language():
    with pytest.raises(KeyError):
        explain_text.text("fr", "banner")


# ---------------------------------------------------------------- option

def test_main_returns_usage_error_for_an_unknown_language(tmp_path, capsys):
    # Arrange
    out = tmp_path / "x.html"

    # Act
    code = explain_view.main(["--steps", *GOLDEN_FILES, "--out", str(out),
                              "--repo", REPO_DIR, "--lang", "fr"],
                             runner=fake_git)

    # Assert
    assert code == explain_view.EXIT_USAGE == 2
    assert "--lang" in capsys.readouterr().err
    assert not out.exists()


def test_english_is_the_default_and_equals_lang_en(tmp_path):
    # Arrange / Act
    default = page_for(tmp_path)
    english = page_for(tmp_path, "--lang", "en")

    # Assert
    assert default == english
    assert '<html lang="en">' in english
    assert "MODEL - not a measurement" in english


def test_render_page_without_lang_equals_render_page_in_english():
    # Arrange
    scenarios = golden_scenarios()

    # Act
    plain = explain_view.render_page(scenarios)
    english = explain_view.render_page(scenarios, lang="en")

    # Assert
    assert plain == english


# ---------------------------------------------------------------- Korean page

def test_korean_page_has_lang_ko_banner_and_statements(tmp_path):
    # Arrange
    ko = explain_text.CATALOGUES["ko"]

    # Act
    page = page_for(tmp_path, "--lang", "ko")

    # Assert
    assert len(GOLDEN_FILES) == GOLDEN_COUNT
    assert '<html lang="ko">' in page
    assert f'<div class="banner" role="note">{html.escape(ko["banner"])}' \
        "</div>" in page
    statements = [k for k in ko if k.startswith("st_")]
    assert len(statements) == 2 * len(explain_view.STATEMENT_KEYS)
    for key in statements + [k for k in ko if k.startswith("limit_")]:
        assert html.escape(ko[key]) in page, key


def test_korean_page_has_no_english_sentence_from_the_catalogue(tmp_path):
    # Arrange
    page = html.unescape(page_for(tmp_path, "--lang", "ko"))

    # Act
    left = sorted({frag for value in EN.values()
                   for frag in english_fragments(value) if frag in page})

    # Assert
    assert left == []


def test_korean_page_keeps_no_script_and_no_external_resource(tmp_path):
    # Arrange / Act
    page = page_for(tmp_path, "--lang", "ko")

    # Assert
    assert re.findall(r'\b(?:src|href)\s*=\s*["\']([^"\']*)', page) == []
    assert "<script" not in page and "url(" not in page


def test_every_korean_prose_value_contains_hangul():
    # Arrange / Act
    english_only = [k for k, v in KO.items()
                    if english_fragments(EN[k])
                    and not HANGUL.search(v)]

    # Assert
    assert english_only == []


# ---------------------------------------------------------------- numbers

def test_korean_captions_carry_the_same_numbers_as_english():
    # Arrange
    scenarios = golden_scenarios()
    assert len(scenarios) == GOLDEN_COUNT

    # Act
    differing = []
    for s in scenarios:
        mit = s.contract["mit_us"]
        ctxs = explain_jobs.contexts(s.steps)
        tt_ctxs = explain_tt.tt_contexts(s.steps, s.tt)
        for step, ctx, tt_ctx in zip(s.steps, ctxs, tt_ctxs):
            en = explain_caption.caption(step, ctx, mit, "en", tt_ctx, s.tt)
            ko = explain_caption.caption(step, ctx, mit, "ko", tt_ctx, s.tt)
            if sorted(NUMBER.findall(en)) != sorted(NUMBER.findall(ko)):
                differing.append((s.name, step["t_us"], en, ko))

    # Assert
    assert differing == []


def test_korean_marker_labels_carry_the_same_numbers_as_english():
    # Arrange
    scenarios = golden_scenarios()

    # Act
    differing = []
    for s in scenarios:
        en = explain_draw.markers(s.steps, s.contract["mit_us"])
        ko = explain_draw.markers(s.steps, s.contract["mit_us"], lang="ko")
        for a, b in zip(en, ko):
            same = (a.kind, a.t_us) == (b.kind, b.t_us) and sorted(
                NUMBER.findall(a.label)) == sorted(NUMBER.findall(b.label))
            if not same:
                differing.append((s.name, a, b))
        if len(en) != len(ko):
            differing.append((s.name, len(en), len(ko)))

    # Assert
    assert differing == []


@pytest.mark.parametrize("index", range(GOLDEN_COUNT))
def test_korean_svg_has_the_same_numbers_and_shapes_as_english(index):
    # Arrange
    s = golden_scenarios()[index]
    args = (s.steps, s.contract["budget_us"], s.contract["period_us"],
            "x (MODEL)", s.contract["mit_us"])

    # Act
    en = explain_draw.render_svg(*args)
    ko = explain_draw.render_svg(*args, lang="ko")

    # Assert
    assert sorted(NUMBER.findall(en)) == sorted(NUMBER.findall(ko))
    assert re.findall(r"<(\w+) class", en) == re.findall(r"<(\w+) class", ko)
    assert KO["axis_title"] in ko


# ---------------------------------------------------------------- statements

KO_DESIGN_TERMS = ("실행 구간", "도달", "마감", "윈도우", "보충", "승격",
                   "예산 이월", "스로틀", "게시")


def test_korean_catalogue_uses_the_terms_of_the_korean_design_documents():
    # Arrange
    text = " ".join(KO.values())

    # Act
    missing = [term for term in KO_DESIGN_TERMS if term not in text]

    # Assert
    assert missing == []


@pytest.mark.parametrize("lang", explain_text.LANGS)
@pytest.mark.parametrize("key", explain_view.STATEMENT_KEYS)
def test_every_statement_is_on_the_page_in_both_languages(tmp_path, key,
                                                          lang):
    # Arrange
    scenarios = golden_scenarios()[:1]

    # Act
    page = explain_view.render_page(scenarios, lang=lang)

    # Assert
    for k in (key, key + "_title"):
        assert html.escape(explain_text.text(lang, k)) in page


@pytest.mark.parametrize("key,needles", [
    ("st_deadline", ("D-20", "D-10", "now > t_dl", "DeadlineMonitor")),
    ("st_budget_exceed", ("D-10", "TIMPANI_SCX_ENQ_LAST=1")),
    ("st_mit", ("D-05", "timpani_evt_shm_proto.h", "evt_fault_poller.cpp")),
    ("st_pa", ("D-04", "BUDGET_EXCEED")),
    ("st_admission", ("CBS-004", "D-09")),
    ("st_late_promote", ("D-07", "replenisher.h", "REPLENISH_FAST_RETRIES",
                         "(8)", "1 ms")),
    ("st_admission", ("MOD", "C_s = C", "§2.9", "budget_us <= deadline_us")),
])
def test_both_languages_cite_the_same_design_sections(key, needles):
    # Arrange / Act
    texts = [explain_text.text(lang, key) for lang in explain_text.LANGS]

    # Assert
    for needle in needles:
        assert all(needle in t for t in texts), needle


def test_korean_deadline_statement_names_the_built_monitor_and_p2_flags():
    # Arrange / Act
    text = KO["st_deadline"]

    # Assert
    assert "deadline_monitor.cpp" in text
    assert "P2이며 구현되지 않았으므로" in text
    assert "계획되어 있고 구현되지 않았" not in text


# Names and statements of the time before the Event core was merged. The
# Event/Job layer is built (libtimpani_evt, DeadlineMonitor of TIMPANI-N),
# the old API names are gone and the CBS queues are per CPU.
STALE_PHRASES = (
    "ttsched_evt",
    "libtimpani_rt",
    "timpani_evt_mark_arrival",
    "DSQ_CBS",
    "DSQ_THROTTLED",
    "per node",
    "no code in the scheduler",
    "Design only",
    "design only",
    "planned (D-20)",
    "planned in the design (D-20)",
)


@pytest.mark.parametrize("lang", explain_text.LANGS)
def test_catalogues_carry_no_statement_of_the_time_before_the_event_core(
        lang):
    # Arrange
    texts = explain_text.CATALOGUES[lang].values()

    # Act
    found = sorted({p for p in STALE_PHRASES for t in texts if p in t})

    # Assert
    assert found == []


def test_readme_carries_no_statement_of_the_time_before_the_event_core():
    # Arrange
    path = os.path.join(REPO_DIR, "timpani-n", "tests", "explain",
                        "README.md")
    with open(path, encoding="utf-8") as handle:
        readme = handle.read()

    # Act
    found = sorted(p for p in STALE_PHRASES if p in readme)

    # Assert
    assert found == []


def test_readme_says_where_it_fits_and_names_the_case_ids():
    # Arrange
    path = os.path.join(REPO_DIR, "timpani-n", "tests", "explain",
                        "README.md")
    with open(path, encoding="utf-8") as handle:
        readme = handle.read()

    # Act
    fits = readme.split("## Where this fits")[1].split("\n## ")[0]
    rows = dict(re.findall(r"^\| `(\w+)` \| (`EVT-[A-Z-]+`|-) \|", readme,
                           re.M))

    # Assert
    assert "../../../doc/docs/run-guide-008-event-driven.md" in fits
    assert '"Diagnosis"' in fits
    assert "STATUS-008-event-driven-workload-support.md" in fits
    assert "GUIDE-008-event-driven-app-developer-guide.md" in fits
    assert rows["normal"] == "`EVT-NORMAL`"
    assert rows["mit_violation"] == "`EVT-MIT`"
    assert rows["overrun_throttle"] == "`EVT-DMISS`"
    assert rows["tt_late_promote"] == "`EVT-OVERRUN`"
    assert len(rows) == GOLDEN_COUNT
