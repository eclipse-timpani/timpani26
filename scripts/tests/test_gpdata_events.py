# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/gpdata_events.py.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import random
import subprocess
import sys

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL_DIR = os.path.join(SCRIPTS_DIR, "target-verify")
sys.path.insert(0, TOOL_DIR)

import gpdata_events as ge  # noqa: E402  (path set above)
import gpdata_stats  # noqa: E402

P = 20_000


def gp_line(task: str, cpu: int, wake: int, start: int, stop: int) -> str:
    """One line in the format of timpani-n/src/gpdata_writer.cpp."""
    return f"{task:<16} 0 0 t26s2-C{cpu} 0 {wake} {start} {stop} 0\n"


def tt(wake, *segs):
    return [gp_line("tt_task", 3, wake, a, b) for a, b in segs]


def cbs(wake, *segs):
    return [gp_line("cbs_task", 2, wake, a, b) for a, b in segs]


def write(tmp_path, lines, name="t26s2.gpdata") -> str:
    (tmp_path / name).write_text("".join(lines))
    return str(tmp_path / name)


def run(capsys, argv):
    try:
        code = ge.main(argv)
    except SystemExit as stop:
        code = stop.code
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def keys(out) -> dict:
    return dict(line.split("=", 1) for line in out.splitlines()
                if not line.startswith("row ") and "=" in line)


def rows(out) -> list:
    return [dict(token.split("=", 1) for token in line.split()[1:])
            for line in out.splitlines() if line.startswith("row ")]


def cbs_args(path, *extra):
    return [path, "--mode", "cbs", "--discard-s", "0", *extra]


def tt_args(path, *extra):
    return [path, "--mode", "tt", "--discard-s", "0", *extra]


EX1 = (tt(1_000_000, (1_000_004, 1_001_500))
       + cbs(1_001_540, (1_001_544, 1_003_000))
       + tt(1_020_000, (1_020_004, 1_021_200))
       + cbs(1_021_240, (1_021_244, 1_022_700)))

EX2 = (tt(2_000_000, (2_000_004, 2_000_800), (2_001_000, 2_001_700))
       + cbs(2_001_740, (2_001_744, 2_003_200))
       + tt(2_020_000, (2_020_004, 2_021_600), (2_021_700, 2_021_800))
       + cbs(2_021_540, (2_021_544, 2_023_000)))

EX3_WAKES = (10_000_000, 10_020_000, 10_040_120, 10_060_000, 10_080_000,
             10_099_900, 10_119_900, 10_139_900, 10_179_900)
EX3 = [line for w in EX3_WAKES for line in tt(w, (w + 4, w + 1_504))]


def ex3_clock(tmp_path, second_offset=30_000) -> str:
    return write(tmp_path, [
        "clock_sampler_version=1\n"
        "sample t_mono_ns=9600000000 realtime_minus_monotonic_ns=5000 "
        "freq_khz_cpu3=1500000 temp_mc=50000\n"
        f"sample t_mono_ns=10050000000 realtime_minus_monotonic_ns="
        f"{second_offset} freq_khz_cpu3=2400000 temp_mc=51000\n"
        "summary samples=2\n"], "clock.txt")


def clock_of(*samples):  # (t_us, offset_ns, kHz of CPU 3) triples
    return ge.Clock(tuple(ge.ClockSample(t, off, ((3, f),), None)
                          for t, off, f in samples), 0)


# ------------------------------------------------- activations and window

def test_groups_segments_with_the_same_wake_into_one_activation():
    segments = (gpdata_stats.Segment("tt_task", 3, 10, 14, 20),
                gpdata_stats.Segment("tt_task", 3, 10, 30, 40),
                gpdata_stats.Segment("tt_task", 3, 50, 54, 60))
    acts = ge.acts_of(segments, "tt_task")
    assert [(a.wake, len(a.segments)) for a in acts] == [(10, 2), (50, 1)]


def test_orders_segments_of_an_activation_by_start_even_if_lines_are_not():
    late = gpdata_stats.Segment("tt_task", 3, 10, 30, 40)
    early = gpdata_stats.Segment("tt_task", 3, 10, 14, 20)
    acts = ge.acts_of((late, early), "tt_task")
    assert acts[0].segments == (early, late)


def test_computes_wakelat_run_and_offcpu_of_a_preempted_activation():
    act = ge.acts_of((gpdata_stats.Segment("t", 3, 100, 104, 300),
                      gpdata_stats.Segment("t", 3, 100, 500, 600)), "t")[0]
    assert ge.wakelat_of(act) == 4
    assert ge.run_of(act) == 296
    assert ge.end_of(act) == 600
    assert ge.offcpu_of(act) == 200
    assert not ge.is_overlapping(act)


def test_counts_an_activation_with_overlapping_segments_without_changing_it(
        tmp_path, capsys):
    path = write(tmp_path, tt(1_000, (1_004, 1_500), (1_400, 1_600)))
    code, out, _ = run(capsys, tt_args(path))
    assert code == 0
    assert keys(out)["activations_overlapping"] == "1"
    act = ge.acts_of(gpdata_stats.load(path).segments, "tt_task")[0]
    assert ge.offcpu_of(act) == -100
    # Whole-file count: the window does not hide it (spec 4.6.1).
    _, out, _ = run(capsys, tt_args(path, "--from-us", "1600"))
    assert keys(out)["activations_overlapping"] == "1"


def test_window_keeps_wake_at_lower_bound_and_drops_wake_at_upper_bound():
    acts = ge.acts_of(tuple(gpdata_stats.Segment("t", 3, w, w, w + 1)
                            for w in (99, 100, 199, 200)), "t")
    kept = ge.in_window(acts, gpdata_stats.Window(100, 200))
    assert [a.wake for a in kept] == [100, 199]


def test_window_lower_bound_is_the_later_of_discard_and_from_us(
        tmp_path, capsys):
    path = write(tmp_path, EX3)
    _, out_from, _ = run(capsys, tt_args(path, "--from-us", "10100000"))
    _, out_discard, _ = run(capsys, [path, "--mode", "tt", "--discard-s",
                                     "0.1", "--from-us", "10050000"])
    assert keys(out_from)["window_lower_us"] == "10100000"
    assert keys(out_from)["tt_activations"] == "3"
    assert keys(out_discard)["window_lower_us"] == "10100000"


def test_uses_default_discard_of_10_seconds(tmp_path, capsys):
    path = write(tmp_path, tt(1_000_000, (1_000_004, 1_000_500))
                 + tt(11_000_000, (11_000_004, 11_000_500)))
    _, out, _ = run(capsys, [path, "--mode", "tt"])
    assert keys(out)["discard_s"] == "10.00"
    assert keys(out)["window_lower_us"] == "11000000"
    assert keys(out)["tt_activations"] == "1"


# ----------------------------------------------------------------- mode tt

def test_example3_classifies_short_long_and_gap_spacings(tmp_path, capsys):
    path = write(tmp_path, EX3)
    code, out, _ = run(capsys, tt_args(path))
    k = keys(out)
    assert code == 0 and k["result"] == "ok"
    expected = ("tt_activations=9 tt_spacings=8 tt_split=0 tt_extra=0 "
                "tt_short=2 tt_long=1 tt_gap=1 tt_pairs_long_short=1 "
                "tt_pairs_short_long=0 tt_short_unpaired=1 tt_expected=10 "
                "tt_missing=1 short_interval_s_min=0.039900 "
                "short_interval_s_p50=0.039900 short_interval_s_max=0.039900 "
                "offset_step_near_short=n/a offset_step_unknown_short=n/a "
                "tt_short_unpaired_offset_step=n/a rows_total=4 "
                "rows_printed=4 rows_omitted=0")
    assert [f"{n}={k[n]}" for n in ge.TT_SUMMARY_KEYS] == expected.split()
    assert [r["kind"] for r in rows(out)] == ["long", "short", "short", "gap"]
    assert all(r["freq_khz"] == "n/a" for r in rows(out))


def test_example3_prints_rows_with_clock_values(tmp_path, capsys):
    path = write(tmp_path, EX3)

    code, out, _ = run(capsys, tt_args(path, "--clock", ex3_clock(tmp_path)))

    row_lines = [line for line in out.splitlines() if line.startswith("row ")]
    assert code == 0
    assert row_lines == [
        "row t_rel_s=0.040120 kind=long pair=n/a spacing_us=20120 "
        "prev_us=20000 next_us=19880 wakelat_us=4 run_us=1500 offcpu_us=0 "
        "segs=1 cpu=3 freq_khz=1500000 temp_mc=50000 offset_step_ns=25000",
        "row t_rel_s=0.060000 kind=short pair=long_short spacing_us=19880 "
        "prev_us=20120 next_us=20000 wakelat_us=4 run_us=1500 offcpu_us=0 "
        "segs=1 cpu=3 freq_khz=2400000 temp_mc=51000 offset_step_ns=25000",
        "row t_rel_s=0.099900 kind=short pair=none spacing_us=19900 "
        "prev_us=20000 next_us=20000 wakelat_us=4 run_us=1500 offcpu_us=0 "
        "segs=1 cpu=3 freq_khz=2400000 temp_mc=51000 offset_step_ns=25000",
        "row t_rel_s=0.179900 kind=gap pair=n/a spacing_us=40000 "
        "prev_us=20000 next_us=n/a wakelat_us=4 run_us=1500 offcpu_us=0 "
        "segs=1 cpu=3 freq_khz=2400000 temp_mc=51000 offset_step_ns=25000",
    ]
    k = keys(out)
    assert (k["offset_step_near_short"], k["offset_step_unknown_short"],
            k["tt_short_unpaired_offset_step"]) == ("2", "0", "1")
    assert (k["clock"], k["clock_samples"], k["clock_lines_skipped"]) == (
        "given", "2", "0")


def test_classifies_spacing_below_half_period_as_extra():
    assert ge.kind_of(9_999, P, 50) == "extra"
    assert ge.kind_of(10_000, P, 50) == "short"
    assert ge.kind_of(29_999, P, 50) == "long"
    assert ge.kind_of(30_000, P, 50) == "gap"


@pytest.mark.parametrize("kinds, index, pair", [
    pytest.param(("long", "short"), 1, "long_short",
                 id="short_after_long_counts_as_long_short_pair"),
    pytest.param(("short", "long"), 0, "short_long",
                 id="short_before_long_counts_as_short_long_pair"),
    pytest.param(("long", "short", "long"), 1, "long_short",
                 id="short_between_two_longs_counts_as_long_short_pair"),
    pytest.param((None, "short", None), 1, "none",
                 id="short_with_normal_neighbours_is_unpaired"),
    pytest.param(("long", "gap"), 1, "n/a", id="non_short_has_no_pair"),
])
def test_pair_rule(kinds, index, pair):
    assert ge.pair_of(kinds, index) == pair


def test_short_counts_add_up_to_pairs_plus_unpaired(tmp_path, capsys):
    wakes = (0, 20_000, 39_900, 60_100, 80_000, 99_900, 120_000, 140_100,
             159_900, 180_000)
    path = write(tmp_path, [ln for w in wakes for ln in tt(w, (w, w + 9))])
    _, out, _ = run(capsys, tt_args(path))
    k = keys(out)
    pairs = sum(int(k[n]) for n in ("tt_pairs_long_short",
                                    "tt_pairs_short_long",
                                    "tt_short_unpaired"))
    assert int(k["tt_short"]) == pairs == 4


def test_tt_missing_counts_two_missing_activations_for_a_gap_of_three_periods(
        tmp_path, capsys):
    path = write(tmp_path, tt(0, (4, 9)) + tt(60_000, (60_004, 60_009)))
    _, out, _ = run(capsys, tt_args(path))
    assert keys(out)["tt_missing"] == "2"
    assert keys(out)["tt_expected"] == "4"


def test_tt_expected_is_na_without_activations_in_the_window(tmp_path, capsys):
    path = write(tmp_path, EX3)
    code, out, _ = run(capsys, tt_args(path, "--from-us", "20000000"))
    assert code == 0
    assert keys(out)["tt_activations"] == "0"
    assert keys(out)["tt_expected"] == "n/a"


def test_short_interval_is_na_with_fewer_than_two_short_rows(
        tmp_path, capsys):
    path = write(tmp_path, tt(0, (4, 9)) + tt(19_900, (19_904, 19_909)))
    _, out, _ = run(capsys, tt_args(path))
    assert keys(out)["tt_short"] == "1"
    assert keys(out)["short_interval_s_p50"] == "n/a"


def test_spacing_exactly_at_period_minus_tol_is_normal():
    assert ge.kind_of(19_950, P, 50) is None
    assert ge.kind_of(19_949, P, 50) == "short"
    assert ge.kind_of(20_050, P, 50) is None
    assert ge.kind_of(20_051, P, 50) == "long"


def test_tt_mode_does_not_need_the_cbs_task(tmp_path, capsys):
    path = write(tmp_path, EX3)
    code, out, _ = run(capsys, tt_args(path))
    assert code == 0
    assert keys(out)["cbs_task"] == "cbs_task"
    assert keys(out)["tasks_in_file"] == "tt_task"


# ---------------------------------------------------------------- mode cbs

def test_example1_short_spacing_is_dominated_by_oncpu(tmp_path, capsys):
    path = write(tmp_path, EX1)

    code, out, _ = run(capsys, cbs_args(path))

    assert code == 0
    assert [ln for ln in out.splitlines() if ln.startswith("row ")] == [
        "row t_rel_s=0.021240 cbs_spacing_us=19700 tt_spacing_us=20000 k=1 "
        "residual_us=-300 d_tt_us=0 d_wakelat_us=0 d_oncpu_us=-300 "
        "d_offcpu_us=0 d_gap_us=0 dominant=oncpu tt_segs=1 "
        "tt_first_seg_us=1196 tt_cpu=3 gap_us=40 cbs_wakelat_us=4 "
        "cbs_run_us=1456 cbs_cpus=2 freq_khz=n/a"]
    expected = ("cbs_activations=2 cbs_spacings=1 cbs_short=1 "
                "cbs_short_paired=1 cbs_short_unpaired=0 rows_k_0=0 "
                "rows_k_1=1 rows_k_gt_1=0 dominant_tt=0 dominant_wakelat=0 "
                "dominant_oncpu=1 dominant_offcpu=0 dominant_gap=0 "
                "dominant_none=0 dominant_tt_share=0.000 "
                "dominant_wakelat_share=0.000 dominant_oncpu_share=1.000 "
                "dominant_offcpu_share=0.000 dominant_gap_share=0.000 "
                "dominant_none_share=0.000 tt_split_share=0.000 "
                "oncpu_rows_with_freq_change=n/a rows_total=1 rows_printed=1 "
                "rows_omitted=0")
    k = keys(out)
    assert [f"{n}={k[n]}" for n in ge.CBS_SUMMARY_KEYS] == expected.split()
    assert k["result"] == "ok"


def test_example2_preempted_previous_tt_makes_offcpu_dominant(
        tmp_path, capsys):
    path = write(tmp_path, EX2)
    _, out, _ = run(capsys, cbs_args(path))
    row = rows(out)[0]
    assert (row["d_oncpu_us"], row["d_offcpu_us"], row["d_gap_us"]) == (
        "40", "-200", "-40")
    assert (row["dominant"], row["tt_segs"], row["tt_first_seg_us"],
            row["gap_us"], row["t_rel_s"]) == ("offcpu", "1", "1536", "0",
                                               "0.021540")
    assert keys(out)["tt_split_share"] == "1.000"


def test_example4_lost_tt_activation_gives_k_0_and_dominant_none(
        tmp_path, capsys):
    path = write(tmp_path, EX1[:2] + EX1[3:])
    _, out, _ = run(capsys, cbs_args(path))
    row = rows(out)[0]
    assert (row["k"], row["residual_us"], row["d_gap_us"], row["gap_us"],
            row["dominant"]) == ("0", "19700", "19700", "19740", "none")
    k = keys(out)
    assert (k["rows_k_0"], k["dominant_none"], k["dominant_none_share"]) == (
        "1", "1", "1.000")


def test_pairs_cbs_wake_with_latest_tt_activation_started_before_it():
    starts = (100, 200, 300)
    assert ge.pair_index(starts, 250) == 1
    assert ge.pair_index(starts, 301) == 2


def test_skips_tt_activation_that_woke_but_had_not_started_at_the_cbs_wake():
    # TT 2 woke at 200 but starts at 210; a CBS wake at 205 pairs with TT 1.
    starts = (104, 210)
    assert ge.pair_index(starts, 205) == 0
    assert ge.pair_index(starts, 210) == 0


@pytest.mark.parametrize("spans, expected", [
    pytest.param(((4, 1_000),), (1, 596, 0, 0),
                 id="clips_a_tt_segment_that_spans_the_cbs_wake"),
    pytest.param(((4, 100), (200, 300)), (1, 96, 0, 100),
                 id="drops_tt_segments_that_start_at_or_after_the_cbs_wake"),
    pytest.param(((4, 100), (150, 300)), (2, 146, 50, 0),
                 id="gap_is_zero_when_tt_runs_at_the_cbs_wake"),
])
def test_clip_at_the_cbs_wake_200_or_600(spans, expected):
    act = ge.acts_of(tuple(gpdata_stats.Segment("t", 3, 0, a, b)
                           for a, b in spans), "t")[0]
    cut = ge.clip(act, 600 if len(spans) == 1 else 200)
    assert (cut.segs, cut.oncpu, cut.offcpu, cut.gap) == expected
    assert (cut.wakelat, cut.cpu, cut.wake) == (4, 3, 0)
    assert cut.first_seg == min(spans[0][1], 600) - 4


def test_pairs_first_window_row_with_tt_activation_before_the_window(
        tmp_path, capsys):
    path = write(tmp_path, EX1)
    _, out, _ = run(capsys, cbs_args(path, "--from-us", "1001000"))
    k = keys(out)
    assert (k["cbs_short"], k["cbs_short_paired"]) == ("1", "1")
    assert rows(out)[0]["dominant"] == "oncpu"


def test_row_is_unpaired_when_no_tt_activation_started_before_the_cbs_wake(
        tmp_path, capsys):
    path = write(tmp_path, cbs(500_000, (500_004, 500_100))
                 + cbs(519_000, (519_004, 519_100))
                 + tt(530_000, (530_004, 530_500)))
    _, out, _ = run(capsys, cbs_args(path))
    row = rows(out)[0]
    assert (row["k"], row["dominant"], row["tt_segs"]) == ("n/a",) * 3
    assert (keys(out)["cbs_short_unpaired"], keys(out)["result"]) == (
        "1", "ok")


@pytest.mark.parametrize("tt_spacing, k", [
    (29_999, 1), (30_000, 2), (9_999, 0), (10_000, 1)])
def test_k_is_tt_spacing_rounded_half_up_to_periods(tt_spacing, k):
    prev, cur = (ge.Part(w, 0, 0, 0, 0, 1, 0, 3) for w in (0, tt_spacing))
    terms = ge.decompose(prev, cur, 19_000, P)
    assert terms.k == k
    assert terms.d_tt == tt_spacing - k * P


def test_counts_k_gt_1_rows(tmp_path, capsys):
    path = write(tmp_path, tt(1_000_000, (1_000_004, 1_001_000))
                 + cbs(1_015_000, (1_015_004, 1_016_000))
                 + tt(1_030_000, (1_030_004, 1_031_000))
                 + cbs(1_030_100, (1_030_104, 1_031_000)))
    _, out, _ = run(capsys, cbs_args(path))
    assert keys(out)["rows_k_gt_1"] == "1"
    assert rows(out)[0]["k"] == "2"


def test_dominant_tie_is_broken_by_fixed_term_order():
    def terms(*d):
        return ge.Terms(0, 1, sum(d), *d)
    assert ge.dominant_of(terms(-5, 0, -5, 0, 0)) == "tt"
    assert ge.dominant_of(terms(0, 0, -5, 0, -5)) == "oncpu"
    assert ge.dominant_of(terms(0, 0, 0, 0, 0)) == "none"
    assert ge.dominant_of(terms(3, 1, 0, 0, 2)) == "none"


def test_selects_only_cbs_spacings_below_period_minus_tol(tmp_path, capsys):
    path = write(tmp_path, tt(999_000, (999_004, 999_100))
                 + cbs(1_000_000, (1_000_004, 1_000_100))
                 + cbs(1_019_949, (1_019_953, 1_020_000))
                 + cbs(1_039_899, (1_039_903, 1_040_000)))
    _, out, _ = run(capsys, cbs_args(path))
    assert keys(out)["cbs_short"] == "1"
    assert rows(out)[0]["cbs_spacing_us"] == "19949"


def random_trace(seed=53, count=600):
    """Lines of a TT/CBS trace with preemptions, lost TT activations and
    CBS wakes during, after and before the TT run."""
    rng = random.Random(seed)
    lines = []
    for i in range(count):
        w = 1_000_000 + i * P + rng.randint(-300, 300)
        start = w + rng.randint(1, 60)
        segs, at = [], start
        for _ in range(rng.choice((1, 1, 2, 3))):
            stop = at + rng.randint(100, 1_500)
            segs.append((at, stop))
            at = stop + rng.randint(1, 800)
        if rng.random() > 0.05:
            lines += tt(w, *segs)
        c = start + rng.randint(-200, segs[-1][1] - start + 3_000)
        if rng.random() > 0.03:
            lines += cbs(c, (c + rng.randint(1, 80), c + 2_000))
    return lines


def test_decomposition_terms_sum_to_residual_for_every_row(tmp_path, capsys):
    path = write(tmp_path, random_trace())

    code, out, _ = run(capsys, cbs_args(path, "--limit", "100000"))

    found = rows(out)
    paired = [r for r in found if r["k"] != "n/a"]
    assert code == 0 and int(keys(out)["cbs_activations"]) >= 500
    assert len(found) == int(keys(out)["cbs_short"]) and len(paired) > 100
    for r in paired:
        terms = sum(int(r[n]) for n in ("d_tt_us", "d_wakelat_us",
                                        "d_oncpu_us", "d_offcpu_us",
                                        "d_gap_us"))
        spacing, k = int(r["cbs_spacing_us"]), int(r["k"])
        assert spacing - k * P == int(r["residual_us"]) == terms
        assert int(r["gap_us"]) >= 0
        assert abs(int(r["d_tt_us"])) <= P // 2
    assert {r["k"] for r in paired} >= {"0", "1"}


def test_cbs_short_equals_gpdata_stats_below_count(tmp_path, capsys):
    path = write(tmp_path, random_trace(seed=7, count=300))
    window = ["--discard-s", "0.5", "--from-us", "1100000",
              "--to-us", "6000000"]
    gpdata_stats.main([path, *window])
    stats_out = capsys.readouterr().out
    _, out, _ = run(capsys, [path, "--mode", "cbs", *window])
    line = next(ln for ln in stats_out.splitlines()
                if ln.startswith("spacing cbs_task"))
    assert line.endswith(f"below_19950={keys(out)['cbs_short']}")


def test_tt_split_share_counts_rows_with_a_split_previous_or_current_tt_job(
        tmp_path, capsys):
    cur_split = tt(1_020_000, (1_020_004, 1_020_600), (1_020_700, 1_021_200))
    late_split = tt(1_020_000, (1_020_004, 1_021_000), (1_021_300, 1_021_400))
    path_cur = write(tmp_path, EX1[:2] + cur_split + EX1[3:], "a.gpdata")
    path_late = write(tmp_path, EX1[:2] + late_split + EX1[3:], "b.gpdata")
    _, out_cur, _ = run(capsys, cbs_args(path_cur))
    _, out_late, _ = run(capsys, cbs_args(path_late))
    assert keys(out_cur)["tt_split_share"] == "1.000"
    assert keys(out_late)["tt_split_share"] == "0.000"


@pytest.mark.parametrize("lines, second, count", [
    (EX1, "2000", "1"),
    (EX1, "1000", "0"),
    (EX1, "n/a", "0"),
    (EX2, "2000", "0"),
])
def test_oncpu_rows_with_freq_change_counts_only_oncpu_rows_with_known_different_frequency(  # noqa: E501
        tmp_path, capsys, lines, second, count):
    first_wake = 1_000_000 if lines is EX1 else 2_000_000
    clock = tmp_path / "clock.txt"
    clock.write_text(
        f"sample t_mono_ns={(first_wake - 1_000) * 1000} "
        "realtime_minus_monotonic_ns=0 freq_khz_cpu3=1000\n"
        f"sample t_mono_ns={(first_wake + 10_000) * 1000} "
        f"realtime_minus_monotonic_ns=0 freq_khz_cpu3={second}\n")
    path = write(tmp_path, lines)
    _, out, _ = run(capsys, cbs_args(path, "--clock", str(clock)))
    assert keys(out)["oncpu_rows_with_freq_change"] == count


# ------------------------------------------------------------------- clock

def write_clock(tmp_path, text) -> str:
    return write(tmp_path, [text], "clock.txt")


def test_parses_sample_lines_and_ignores_header_and_summary_lines(tmp_path):
    path = ex3_clock(tmp_path)
    clock = ge.load_clock(path)
    assert clock.lines_skipped == 0
    assert clock.samples == (
        ge.ClockSample(9_600_005, 5_000, ((3, 1_500_000),), 50_000),
        ge.ClockSample(10_050_030, 30_000, ((3, 2_400_000),), 51_000))


def test_counts_malformed_sample_lines_as_skipped(tmp_path):
    path = write_clock(tmp_path, (
        "sample realtime_minus_monotonic_ns=0\n"
        "sample t_mono_ns=abc realtime_minus_monotonic_ns=0\n"
        "sample t_mono_ns=1000 realtime_minus_monotonic_ns=0 "
        "freq_khz_cpu3=abc\n"
        "sample t_mono_ns=1000 realtime_minus_monotonic_ns=0 broken\n"
        "sample t_mono_ns=2000 realtime_minus_monotonic_ns=0\n"))
    clock = ge.load_clock(path)
    assert clock.lines_skipped == 4
    assert [s.t_us for s in clock.samples] == [2]


def test_accepts_na_for_frequency_and_temperature():
    sample = ge.parse_sample("sample t_mono_ns=5000 "
                             "realtime_minus_monotonic_ns=-1000 "
                             "freq_khz_cpu2=n/a freq_khz_cpu3=100 temp_mc=n/a")
    assert sample == ge.ClockSample(4, -1000, ((2, None), (3, 100)), None)


def test_joins_an_event_with_the_latest_sample_not_after_it():
    clock = clock_of((100, 0, 1), (200, 0, 2), (300, 0, 3))
    assert ge.sample_at(clock, 299).t_us == 200
    assert ge.sample_at(clock, 300).t_us == 300
    assert ge.sample_at(clock, 99) is None


def test_returns_na_when_the_latest_sample_is_older_than_two_seconds():
    clock = clock_of((1_000, 0, 1))
    assert ge.sample_at(clock, 2_001_000).t_us == 1_000
    assert ge.sample_at(clock, 2_001_001) is None


def test_returns_na_frequency_when_the_cpu_key_is_missing(tmp_path, capsys):
    clock = write_clock(tmp_path, "sample t_mono_ns=9000000000 "
                        "realtime_minus_monotonic_ns=0 freq_khz_cpu7=1\n")
    path = write(tmp_path, EX3)
    _, out, _ = run(capsys, tt_args(path, "--clock", clock))
    assert {r["freq_khz"] for r in rows(out)} == {"n/a"}
    assert rows(out)[0]["temp_mc"] == "n/a"


def test_offset_step_uses_the_sample_before_the_one_second_window():
    t = 10_000_000
    clock = clock_of((t - 2_500_000, 1_000_000, 1), (t - 1_500_000, 0, 1),
                     (t - 500_000, 30_000, 1))
    assert ge.offset_step(clock, t) == 30_000


def test_offset_step_is_na_with_fewer_than_two_samples():
    t = 10_000_000
    assert ge.offset_step(clock_of((t, 0, 1)), t) is None
    assert ge.offset_step(clock_of((t - 3_000_000, 0, 1),
                                   (t + 1_500_000, 9, 1)), t) is None


@pytest.mark.parametrize("second_offset, near", [(25_000, "0"),
                                                 (25_001, "2")])
def test_offset_step_near_short_counts_steps_above_20000_ns_only(
        tmp_path, capsys, second_offset, near):
    # First offset 5,000: a step of 20,000 is not near, 20,001 is.
    path = write(tmp_path, EX3)
    clock = ex3_clock(tmp_path, second_offset)
    _, out, _ = run(capsys, tt_args(path, "--clock", clock))
    assert keys(out)["offset_step_near_short"] == near


def test_tt_short_unpaired_offset_step_counts_only_unpaired_short_rows_with_a_step(  # noqa: E501
        tmp_path, capsys):
    path = write(tmp_path, EX3)
    _, out, _ = run(capsys, tt_args(path, "--clock", ex3_clock(tmp_path)))
    assert keys(out)["tt_short_unpaired_offset_step"] == "1"


def test_reads_the_sample_lines_clock_sampler_writes(tmp_path):
    path = write_clock(tmp_path, (
        "clock_sampler_version=1\ncpus=31,30\n"
        "start_adjtimex_offset_ns=-1520\n"
        "sample t_rt_ns=1796347680150123456 t_mono_ns=5000216150123456 "
        "realtime_minus_monotonic_ns=1791347464000000000 read_window_ns=812 "
        "freq_khz_cpu31=2400000 freq_khz_cpu30=2400000 temp_mc=52300\n"
        "stop reason=signal t_rt_ns=1796347830002511000\n"
        "end_adjtimex_state=TIME_OK\n"
        "summary samples=1 missed_ticks=0\n"))
    clock = ge.load_clock(path)
    assert clock.lines_skipped == 0
    assert clock.samples == (ge.ClockSample(
        1_796_347_680_150_123, 1_791_347_464_000_000_000,
        ((30, 2_400_000), (31, 2_400_000)), 52_300),)


def test_clock_values_are_na_without_clock_option(tmp_path, capsys):
    path = write(tmp_path, EX3)
    _, out, _ = run(capsys, tt_args(path))
    k = keys(out)
    assert (k["clock"], k["clock_samples"], k["clock_lines_skipped"]) == (
        "none", "n/a", "n/a")
    assert {r["offset_step_ns"] for r in rows(out)} == {"n/a"}


def test_returns_1_and_result_clock_unusable_when_no_sample_line_is_valid(
        tmp_path, capsys):
    path = write(tmp_path, EX3)
    clock = write_clock(tmp_path, "clock_sampler_version=1\nsample x\n")
    code, out, _ = run(capsys, tt_args(path, "--clock", clock))
    k = keys(out)
    assert code == 1
    assert (k["result"], k["clock_samples"], k["clock_lines_skipped"]) == (
        "clock_unusable", "0", "1")
    assert k["offset_step_near_short"] == "n/a" and k["tt_short"] == "2"
    assert {r["freq_khz"] for r in rows(out)} == {"n/a"}


# ------------------------------------------------------ output, errors, CLI

HEADER_KEYS = (
    "tool version mode tt_task cbs_task period_us tol_us discard_s from_us "
    "to_us clock limit percentile_method unit lines_total lines_skipped "
    "last_line_complete tasks_in_file origin_us window_lower_us "
    "window_upper_us activations_overlapping clock_samples "
    "clock_lines_skipped result").split()


@pytest.mark.parametrize("mode, lines, row_key", [
    ("tt", EX3, "t_rel_s kind pair spacing_us prev_us next_us wakelat_us "
     "run_us offcpu_us segs cpu freq_khz temp_mc offset_step_ns"),
    ("cbs", EX1, "t_rel_s cbs_spacing_us tt_spacing_us k residual_us d_tt_us "
     "d_wakelat_us d_oncpu_us d_offcpu_us d_gap_us dominant tt_segs "
     "tt_first_seg_us tt_cpu gap_us cbs_wakelat_us cbs_run_us cbs_cpus "
     "freq_khz"),
])
def test_prints_header_summary_then_rows_in_fixed_key_order(
        tmp_path, capsys, mode, lines, row_key):
    path = write(tmp_path, lines)
    summary = ge.TT_SUMMARY_KEYS if mode == "tt" else ge.CBS_SUMMARY_KEYS
    _, out, _ = run(capsys, [path, "--mode", mode, "--discard-s", "0"])
    out_lines = out.splitlines()
    plain = [ln.split("=", 1)[0] for ln in out_lines
             if not ln.startswith("row ")]
    assert plain == HEADER_KEYS + list(summary)
    first_row = next(ln for ln in out_lines if ln.startswith("row "))
    assert [t.split("=")[0] for t in first_row.split()[1:]] == row_key.split()
    assert out_lines[:3] == ["tool=gpdata_events", "version=1",
                             f"mode={mode}"]


@pytest.mark.parametrize("limit, kinds", [
    pytest.param("2", ["long", "short"],
                 id="limit_prints_the_first_rows_and_counts_the_omitted"),
    pytest.param("0", [], id="limit_0_prints_no_rows_but_keeps_the_summary")])
def test_limit(tmp_path, capsys, limit, kinds):
    path = write(tmp_path, EX3)
    _, out, _ = run(capsys, tt_args(path, "--limit", limit))
    k = keys(out)
    assert [r["kind"] for r in rows(out)] == kinds
    assert (k["rows_total"], k["rows_printed"], k["rows_omitted"]) == (
        "4", limit, str(4 - int(limit)))
    assert k["tt_short"] == "2"


@pytest.mark.parametrize("lines, header", [
    pytest.param([], ("0", "0", "1", "(none)", "n/a", "empty"),
                 id="result_empty_for_an_empty_file"),
    pytest.param(["garbage\n", "tt_task 0 0 x 0 1 2 3 0\n"],
                 ("2", "2", "1", "(none)", "n/a", "no_valid_lines"),
                 id="result_no_valid_lines_when_every_line_is_malformed")])
def test_returns_1_without_valid_lines(tmp_path, capsys, lines, header):
    path = write(tmp_path, lines)
    code, out, _ = run(capsys, cbs_args(path))
    k = keys(out)
    assert code == 1 and rows(out) == []
    assert (k["lines_total"], k["lines_skipped"], k["last_line_complete"],
            k["tasks_in_file"], k["origin_us"], k["result"]) == header
    assert {k[n] for n in ge.CBS_SUMMARY_KEYS} == {"n/a"}


def test_reports_a_truncated_last_line_as_skipped_and_incomplete(
        tmp_path, capsys):
    cut = "tt_task          0 0 t26s2-C3 0 1040000 1040004 10415"
    path = write(tmp_path, EX1 + [cut])
    code, out, _ = run(capsys, cbs_args(path))
    k = keys(out)
    assert code == 0
    assert (k["lines_total"], k["lines_skipped"], k["last_line_complete"],
            k["result"]) == ("5", "1", "0", "ok")
    assert rows(out)[0]["dominant"] == "oncpu"


@pytest.mark.parametrize("lines, mode", [
    pytest.param(cbs(1_000, (1_004, 1_100)), "tt",
                 id="tt_task_is_absent"),
    pytest.param(EX3, "cbs", id="cbs_task_is_absent_in_cbs_mode")])
def test_returns_1_and_result_task_not_found(tmp_path, capsys, lines, mode):
    path = write(tmp_path, lines)
    code, out, _ = run(capsys, [path, "--mode", mode, "--discard-s", "0"])
    assert code == 1
    assert keys(out)["result"] == "task_not_found"
    assert keys(out)["rows_total"] == "n/a"


def test_lists_unknown_task_names_without_using_them(tmp_path, capsys):
    path = write(tmp_path, EX1 + [gp_line("other", 1, 1_000_100, 1_000_101,
                                          1_000_200)])
    code, out, _ = run(capsys, cbs_args(path))
    assert code == 0
    assert keys(out)["tasks_in_file"] == "cbs_task,other,tt_task"
    assert keys(out)["cbs_short"] == "1"


@pytest.mark.parametrize("missing, message", [
    ("gpdata", "error: cannot read the gpdata file: "),
    ("clock", "error: cannot read the clock file: ")])
def test_returns_1_when_the_gpdata_or_clock_file_cannot_be_read(
        tmp_path, capsys, missing, message):
    path = write(tmp_path, EX3)
    target = str(tmp_path / "none.txt")
    argv = (tt_args(target) if missing == "gpdata"
            else tt_args(path, "--clock", target))
    code, out, err = run(capsys, argv)
    assert code == 1 and out == ""
    assert err.startswith(message)


@pytest.mark.parametrize("options", [
    "--discard-s -1", "--discard-s nan", "--discard-s inf", "--from-us -1",
    "--to-us -1", "--from-us 5 --to-us 5", "--from-us 6 --to-us 5",
    "--limit -1", "--period-us 0", "--tol-us -1", "--tol-us 20000",
    "--limit abc", "--mode cbs --tt x --cbs x", "--tt x",
    "--mode both"])
def test_returns_2_for_bad_option_values(tmp_path, capsys, options):
    path = write(tmp_path, EX3)
    mode = [] if "--mode" in options or "--tt" in options else ["--mode", "tt"]
    code, out, err = run(capsys, [path, *mode, *options.split()])
    assert code == 2 and out == ""
    assert "error:" in err


def test_does_not_print_the_file_path(tmp_path, capsys):
    folder = tmp_path / "secret-host-name"
    folder.mkdir()
    path = write(folder, EX1, "secret-host-name.gpdata")
    _, out, _ = run(capsys, cbs_args(path))
    _, _, err = run(capsys, tt_args(str(folder / "gone.gpdata")))
    assert "secret-host-name" not in out + err


def test_uses_the_reader_of_gpdata_stats():
    assert ge.load is gpdata_stats.load


def test_runs_as_a_script_from_another_working_directory(tmp_path):
    path = write(tmp_path, EX1)
    done = subprocess.run(
        [sys.executable, "-I", os.path.join(TOOL_DIR, "gpdata_events.py"),
         path, "--mode", "cbs", "--discard-s", "0"],
        cwd=str(tmp_path), capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    assert "result=ok" in done.stdout


def test_does_not_modify_the_input_file(tmp_path, capsys):
    path = write(tmp_path, EX1)
    before = (open(path, "rb").read(), os.stat(path).st_mtime_ns)
    run(capsys, cbs_args(path))
    assert (open(path, "rb").read(), os.stat(path).st_mtime_ns) == before
