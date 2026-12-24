# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for the Minimum Inter-arrival Time (MIT) in the explain viewer
(scripts/target-verify/explain_view.py, explain_draw.py, explain_caption.py)
and for the scenario order of the page. The MIT check sits on the Event
arrival (post), as DDR-008 D-05 puts it on the posting path; the MIT
scenarios use the numbers of the DDR-008 D-04 worked example.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import json
import os
import re
import sys

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_DIR = os.path.dirname(SCRIPTS_DIR)
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import explain_caption  # noqa: E402  (path set above)
import explain_draw  # noqa: E402
import explain_jobs  # noqa: E402
import explain_view  # noqa: E402
import rec_schema  # noqa: E402

GOLDEN_DIR = os.path.join(REPO_DIR, "timpani-n", "tests", "explain",
                          "scenarios")
MIT_US = 18000


def golden_records(name):
    header = explain_view.model_header("0123abc", False, "f" * 40)
    with open(os.path.join(GOLDEN_DIR, name + ".golden"),
              encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    return explain_view.validate_steps_file(lines, header)


def golden(name):
    return explain_view.build_scenario(name, golden_records(name))


MIT_STEPS = golden("mit_conforming_carryover").steps
CONTRACT = golden("mit_conforming_carryover").contract


def a_scenario(name, steps=MIT_STEPS, contract=CONTRACT):
    header = explain_view.model_header("0123abc", False, "f" * 40)
    lines = [json.dumps(header), json.dumps(contract)]
    lines += [json.dumps(s) for s in steps]
    return explain_view.build_scenario(name,
                                       rec_schema.validate_lines(lines))


def rows_of(page):
    return re.findall(r'<tr class="step[^"]*">.*?</tr>', page)


def index_of(steps, t_us, op):
    return next(i for i, s in enumerate(steps)
                if s["t_us"] == t_us and s["input"] == op)


# ---------------------------------------------------------------- golden

def test_mit_goldens_use_the_numbers_of_the_ddr_worked_example():
    # Arrange / Act
    contract = golden("mit_violation").contract
    posts = [s["t_us"] for s in MIT_STEPS if s["input"] == "post"]

    # Assert: T_s = MIT = 18 ms, C = 2 ms, D = 5 ms (DDR-008 D-04)
    assert (contract["budget_us"], contract["period_us"],
            contract["deadline_us"], contract["mit_us"]) == (2000, 18000,
                                                             5000, 18000)
    assert posts == [0, 15000, 33000]


def test_mit_violation_flag_sits_on_the_post_not_on_the_activation():
    # Arrange / Act
    flagged = [(s["t_us"], s["input"]) for s in MIT_STEPS
               if rec_schema.FLAG_MIT_VIOLATION in s["flags"]]

    # Assert
    assert flagged == [(15000, "post")]


def test_later_jobs_of_the_worked_example_end_exactly_at_their_deadlines():
    # Arrange / Act
    dones = [(s["step_job"], s["t_us"], s["abs_deadline_us"])
             for s in MIT_STEPS if s["input"] == "done"]

    # Assert: no miss with the strict comparison now > t_dl
    assert dones == [(1, 2000, 5000), (2, 20000, 20000), (3, 38000, 38000)]
    assert all(s["input"] != "deadline" for s in MIT_STEPS)


# ---------------------------------------------------------------- markers

def test_mit_marker_gives_the_interval_and_the_mit():
    # Arrange / Act
    found = explain_draw.markers(MIT_STEPS, MIT_US)

    # Assert
    assert [m for m in found if m.kind == "mit"] == [explain_draw.Marker(
        "mit", 15000, "Event 2: 15000 us after Event 1 < MIT 18000 us")]


def test_conforming_arrival_inside_an_open_window_gets_no_mit_marker():
    # Arrange / Act
    found = explain_draw.markers(MIT_STEPS, MIT_US)

    # Assert
    assert explain_draw.Marker("post", 33000, "Event 3") in found
    assert explain_draw.Marker("activate", 33000, "activate, CARRYOVER") \
        in found
    assert [m.t_us for m in found if m.kind == "mit"] == [15000]


def test_mit_marker_says_not_recorded_when_the_contract_has_no_mit():
    # Arrange / Act
    found = explain_draw.markers(MIT_STEPS, None)

    # Assert
    assert [m for m in found if m.kind == "mit"][0].label.endswith(
        "MIT not recorded")


def test_svg_escapes_the_less_than_sign_of_the_mit_marker_everywhere():
    # Arrange / Act
    svg = explain_draw.render_svg(MIT_STEPS, 2000, 18000, "mit", MIT_US)

    # Assert
    assert ("<title>Event 2: 15000 us after Event 1 &lt; MIT 18000 us at "
            "15000 us</title>" in svg)
    assert "< MIT" not in svg


def test_svg_draws_the_mit_marker_as_a_diamond_not_a_circle():
    # Arrange / Act
    svg = explain_draw.render_svg(MIT_STEPS, 2000, 18000, "mit", MIT_US)

    # Assert
    assert svg.count('<polygon class="mk-mit"') == 1
    assert '<circle class="mk-mit"' not in svg
    assert svg.count('<circle class="mk-post"') == 3
    assert svg.count('<circle class="mk-activate"') == 3


# ---------------------------------------------------------------- caption

def test_violation_caption_states_interval_mit_acceptance_and_no_rule():
    # Arrange
    index = index_of(MIT_STEPS, 15000, "post")
    ctx = explain_jobs.contexts(MIT_STEPS)[index]

    # Act
    text = explain_caption.caption(MIT_STEPS[index], ctx, MIT_US)

    # Assert
    assert "15000 us after the previous one" in text
    assert "less than the MIT of 18000 us" in text
    assert "restated from the check in timpani_evt_post, DDR-008 D-05" in text
    assert "still accepted and gets a Job" in text
    assert "no budget rule looks at the MIT" in text


def test_violation_caption_without_an_interval_says_not_recorded():
    # Arrange / Act
    text = explain_caption.mit_violation(None, None)

    # Assert
    assert text.count("not recorded") == 2


# ---------------------------------------------------------------- page

def test_contract_table_shows_the_mit():
    # Arrange / Act
    page = explain_view.render_page((a_scenario("mit_violation"),))

    # Assert
    assert "<th>deadline_us</th><th>mit_us</th>" in page
    assert "<td>5000</td><td>18000</td>" in page


def test_step_table_marks_the_violating_post_and_gives_the_interval():
    # Arrange
    index = index_of(MIT_STEPS, 15000, "post")

    # Act
    rows = rows_of(explain_view.render_page((a_scenario("mit"),)))

    # Assert
    assert rows[index].startswith('<tr class="step mit">')
    assert "15000 us after the previous one" in rows[index]
    conforming = rows[index_of(MIT_STEPS, 33000, "activate")]
    assert "18000 us after the previous one, not less than" in conforming
    assert "violation" not in conforming


@pytest.mark.parametrize("needle", [
    "An Event that arrives less than mit_us after the previous arrival is "
    "an MIT violation",
    "The check is on the posting path (DDR-008 D-05), not in the "
    "scheduler",
    "timpani_evt_shm_count_arrival in "
    "sample-apps/src/timpani_evt_shm_proto.h",
    "reports MIT_VIOLATION with the number of violations",
    "a later Event that keeps the MIT can still get CARRYOVER",
    "the window has moved",
    "depends on the window",
    "it may also be refilled or run at once",
    "mit_us is the MIT of the Event source, not the server period "
    "period_us (T_s)",
    "The design assumes T_s &lt;= MIT",
])
def test_page_states_where_mit_violations_come_from(needle):
    # Arrange / Act
    page = explain_view.render_page((a_scenario("mit_violation"),))

    # Assert
    assert needle in page


@pytest.mark.parametrize("needle", ["MIT_RELATED", "MIT_VIOLATION report",
                                    "Only a post wakes the worker"])
def test_model_limits_name_what_the_mit_model_leaves_out(needle):
    # Arrange / Act
    page = explain_view.render_page((a_scenario("mit_violation"),))

    # Assert
    limits = page.split("<h2>Model limits</h2>")[1].split("</ul>")[0]
    assert needle in limits


def test_model_limits_no_longer_say_arrival_and_activation_coincide():
    # Arrange / Act
    page = explain_view.render_page((a_scenario("mit_violation"),))

    # Assert
    assert "the event arrival and the activation coincide" not in page


def test_legend_has_the_mit_violation_entry():
    # Arrange / Act
    page = explain_view.render_page((a_scenario("mit_violation"),))

    # Assert
    assert '<i class="sw mit"></i>derived_mit_violation' in page


@pytest.mark.parametrize("var", ["--mit:", "--miss:", "--post:", "--act:",
                                 "--exceed:", "--jobq:", "--jobrun:"])
def test_style_colours_every_marker_in_light_and_dark_mode(var):
    # Arrange
    light, dark = explain_view.STYLE.split(
        "@media (prefers-color-scheme:dark)")

    # Act / Assert
    assert var in light and var in dark


# ---------------------------------------------------------------- order

def test_order_scenarios_puts_normal_first_and_keeps_the_rest_in_order():
    # Arrange
    names = ("overrun", "mit_violation", "normal", "late")
    scenarios = tuple(a_scenario(n) for n in names)

    # Act
    ordered = explain_view.order_scenarios(scenarios)

    # Assert
    assert [s.name for s in ordered] == ["normal", "overrun",
                                         "mit_violation", "late"]
    assert [s.name for s in scenarios] == list(names)


def test_order_scenarios_keeps_the_order_when_there_is_no_normal():
    # Arrange
    scenarios = tuple(a_scenario(n) for n in ("b", "a"))

    # Act / Assert
    assert [s.name for s in explain_view.order_scenarios(scenarios)] == [
        "b", "a"]


def test_order_scenarios_accepts_the_ctest_output_name_for_normal():
    # Arrange: ctest writes explain_<name>.jsonl
    names = ("explain_overrun", "explain_normal", "explain_late")
    scenarios = tuple(a_scenario(n) for n in names)

    # Act
    ordered = explain_view.order_scenarios(scenarios)

    # Assert
    assert [s.name for s in ordered] == ["explain_normal",
                                         "explain_overrun", "explain_late"]


def test_page_does_not_claim_a_fixed_cost_for_every_violation():
    # Arrange / Act
    page = explain_view.render_page((a_scenario("mit_violation"),))

    # Assert
    assert "(carry-over, throttling until the window end, then" not in page


def test_main_shows_the_normal_golden_first(tmp_path):
    # Arrange
    files = [os.path.join(GOLDEN_DIR, f"{n}.golden")
             for n in ("overrun_throttle", "normal", "mit_violation")]
    out = tmp_path / "explain.html"
    git = lambda args, cwd: explain_view.GitResult(  # noqa: E731
        0, "0123abc\n" if args[0] == "rev-parse" else "")

    # Act
    code = explain_view.main(["--steps", *files, "--out", str(out),
                              "--repo", REPO_DIR], runner=git)

    # Assert
    assert code == explain_view.EXIT_OK
    titles = re.findall(r"<h2>Scenario: ([a-z_]+) ", out.read_text())
    assert titles == ["normal", "overrun_throttle", "mit_violation"]


def test_mit_goldens_draw_one_mit_marker_each(tmp_path):
    # Arrange
    files = [os.path.join(GOLDEN_DIR, f"{n}.golden")
             for n in ("mit_violation", "mit_conforming_carryover")]
    out = tmp_path / "explain.html"
    git = lambda args, cwd: explain_view.GitResult(1, "")  # noqa: E731

    # Act
    code = explain_view.main(["--steps", *files, "--out", str(out),
                              "--repo", REPO_DIR], runner=git)

    # Assert
    assert code == explain_view.EXIT_OK
    page = out.read_text()
    assert page.count('<polygon class="mk-mit"') == 2
    label = ">Event 2: 15000 us after Event 1 &lt; MIT 18000 us</text>"
    assert page.count(label) == 2
    assert 'class="mk-miss"' not in page


def test_order_scenarios_puts_the_tt_scenarios_in_reading_order():
    # Arrange: the glob order of the scenario files
    names = ("normal", "overrun", "tt_alone", "tt_late_promote",
             "tt_overrun_job_miss", "tt_preempts_job",
             "tt_rule4_window_passes")
    scenarios = tuple(a_scenario(n) for n in names)

    # Act
    ordered = explain_view.order_scenarios(scenarios)

    # Assert: tt_overrun_job_miss builds on tt_preempts_job
    assert [s.name for s in ordered] == [
        "normal", "overrun", "tt_alone", "tt_preempts_job",
        "tt_overrun_job_miss", "tt_late_promote", "tt_rule4_window_passes"]


def test_order_scenarios_reads_tt_names_through_the_ctest_prefix():
    # Arrange
    names = ("explain_tt_late_promote", "explain_tt_preempts_job",
             "explain_normal")
    scenarios = tuple(a_scenario(n) for n in names)

    # Act
    ordered = explain_view.order_scenarios(scenarios)

    # Assert
    assert [s.name for s in ordered] == [
        "explain_normal", "explain_tt_preempts_job",
        "explain_tt_late_promote"]
