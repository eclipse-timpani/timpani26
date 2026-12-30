# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/clock_sampler.py.

The clocks are scripted lists and the loop runs on a monotonic clock that
the fake sleep moves, so no test waits. The files under /sys are replaced
by a small copy through CLOCK_SAMPLER_SYSROOT. adjtimex is replaced by
fixed values; the real call is Linux only and is not covered here.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import clock_sampler  # noqa: E402  (path set above)

SUBPROCESS_WAIT_S = 10.0
SIGTERM_EXIT_LIMIT_S = 2.0
TIMEX_SYNCED = clock_sampler.TimexValues(
    state=0, status=0x2001, offset=-1520, freq=-809042, maxerror=16000,
    esterror=12, tick=10000, tai=37)


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def scripted_clock(values):
    """A clock_gettime_ns that returns the values in order."""
    remaining = list(values)

    def clock_ns(_clock_id):
        return remaining.pop(0)
    return clock_ns


class FakeTime:
    """A monotonic clock that only the fake sleep (or a sample) moves."""

    def __init__(self):
        self.now = 0.0
        self.slept = []
        self.taken_at = []

    def mono(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        # Rounded, so that slices of 0.1 s add up to whole seconds.
        self.now = round(self.now + seconds, 9)

    def take(self, cost_s=0.0):
        self.taken_at.append(self.now)
        self.now = round(self.now + cost_s, 9)
        return clock_sampler.Sample(clock=None, freqs=(), temp_mc=None)


def run_loop(fake, duration_s=None, should_stop=lambda: False,
             take=None, interval_s=1.0):
    lines = []
    result = clock_sampler.sample_loop(
        take=take or fake.take, mono=fake.mono, sleep=fake.sleep,
        emit=lines.append, should_stop=should_stop, interval_s=interval_s,
        duration_s=duration_s)
    return result, lines


def thermal_zone(root: Path, number: int, zone_type: str, temp) -> None:
    zone = root / "sys/class/thermal" / f"thermal_zone{number}"
    write(zone / "type", zone_type + "\n")
    if isinstance(temp, str):
        write(zone / "temp", temp + "\n")
    else:
        (zone / "temp").mkdir(parents=True)


def cpufreq(root: Path, cpu: int, text: str) -> None:
    write(root / f"sys/devices/system/cpu/cpu{cpu}/cpufreq/scaling_cur_freq",
          text)


def reading(offset_ns, window_ns=800):
    return clock_sampler.ClockReading(t_rt_ns=offset_ns + 5, t_mono_ns=5,
                                      offset_ns=offset_ns,
                                      window_ns=window_ns)


def sample_with(offset_ns, window_ns=800):
    return clock_sampler.Sample(clock=reading(offset_ns, window_ns),
                                freqs=(), temp_mc=None)


# ------------------------------------------------------------------ clock

def test_read_clock_keeps_the_try_with_the_smallest_window():
    # Tries of (realtime, monotonic, realtime): windows 900, 300, 500.
    clock_ns = scripted_clock([1000, 50, 1900,
                               3000, 60, 3300,
                               5000, 70, 5500])

    result = clock_sampler.read_clock(clock_ns, tries=3)

    assert result.window_ns == 300
    assert result.t_mono_ns == 60


def test_offset_is_the_realtime_midpoint_minus_monotonic():
    clock_ns = scripted_clock([10_000, 400, 10_200])

    result = clock_sampler.read_clock(clock_ns, tries=1)

    assert result == clock_sampler.ClockReading(
        t_rt_ns=10_100, t_mono_ns=400, offset_ns=9_700, window_ns=200)


def test_read_clock_is_none_when_the_clock_fails():
    def failing(_clock_id):
        raise OSError("no clock")

    assert clock_sampler.read_clock(failing) is None


# ---------------------------------------------------------- sysfs values

def test_reads_the_frequency_of_each_given_cpu_in_khz_in_the_given_order(
        tmp_path):
    cpufreq(tmp_path, 30, "2400000\n")
    cpufreq(tmp_path, 31, "1800000\n")

    freqs = clock_sampler.read_freqs(tmp_path, (31, 30))

    assert freqs == ((31, 1800000), (30, 2400000))


def test_frequency_is_na_when_the_file_is_missing(tmp_path):
    freqs = clock_sampler.read_freqs(tmp_path, (3,))

    assert freqs == ((3, None),)


def test_frequency_is_na_when_the_file_is_not_a_number(tmp_path):
    cpufreq(tmp_path, 3, "<unknown>\n")

    assert clock_sampler.read_freqs(tmp_path, (3,)) == ((3, None),)


def test_picks_the_cpu_thermal_zone_on_a_raspberry_pi_tree(tmp_path):
    thermal_zone(tmp_path, 0, "cpu-thermal", "52300")

    zone = clock_sampler.find_thermal_zone(tmp_path)

    assert (zone.name, zone.type) == ("thermal_zone0", "cpu-thermal")
    assert clock_sampler.read_int_file(zone.temp_path) == 52300


def test_picks_x86_pkg_temp_and_never_reads_an_acpi_zone(tmp_path,
                                                         monkeypatch):
    thermal_zone(tmp_path, 0, "acpitz", temp=None)  # temp is a directory
    thermal_zone(tmp_path, 1, "INT3400 Thermal", "20000")
    thermal_zone(tmp_path, 2, "x86_pkg_temp", "48000")
    thermal_zone(tmp_path, 10, "x86_pkg_temp", "1")
    read_paths = []
    original = clock_sampler.read_int_file

    def recording(path):
        read_paths.append(path)
        return original(path)
    monkeypatch.setattr(clock_sampler, "read_int_file", recording)

    zone = clock_sampler.find_thermal_zone(tmp_path)
    sample = clock_sampler.take_sample(scripted_clock([1, 1, 1] * 5),
                                       tmp_path, (), zone)

    assert zone.name == "thermal_zone2"
    assert sample.temp_mc == 48000
    assert read_paths == [zone.temp_path]


def test_temperature_is_na_when_no_preferred_zone_exists(tmp_path):
    thermal_zone(tmp_path, 0, "acpitz", "30000")

    zone = clock_sampler.find_thermal_zone(tmp_path)
    sample = clock_sampler.take_sample(scripted_clock([1, 1, 1] * 5),
                                       tmp_path, (), zone)

    assert zone is None
    assert sample.temp_mc is None
    assert clock_sampler.format_sample(sample).endswith(" temp_mc=n/a")


# ------------------------------------------------------------------ lines

def test_sample_line_has_the_keys_in_the_fixed_order():
    sample = clock_sampler.Sample(
        clock=clock_sampler.ClockReading(t_rt_ns=1796347680150123456,
                                         t_mono_ns=5000216150123456,
                                         offset_ns=1791347464000000000,
                                         window_ns=812),
        freqs=((31, 2400000), (30, None)), temp_mc=52300)

    line = clock_sampler.format_sample(sample)

    assert line == ("sample t_rt_ns=1796347680150123456 "
                    "t_mono_ns=5000216150123456 "
                    "realtime_minus_monotonic_ns=1791347464000000000 "
                    "read_window_ns=812 freq_khz_cpu31=2400000 "
                    "freq_khz_cpu30=n/a temp_mc=52300")


def test_sample_line_without_a_clock_reading_has_na_values():
    sample = clock_sampler.Sample(clock=None, freqs=((3, 2400000),),
                                  temp_mc=None)

    assert clock_sampler.format_sample(sample) == (
        "sample t_rt_ns=n/a t_mono_ns=n/a realtime_minus_monotonic_ns=n/a "
        "read_window_ns=n/a freq_khz_cpu3=2400000 temp_mc=n/a")


def test_header_states_the_sysroot_when_set(tmp_path):
    zone = clock_sampler.ThermalZone("thermal_zone0", "cpu-thermal",
                                     tmp_path / "temp")

    header = clock_sampler.format_header((3, 2), 1.0, zone, "/fake")

    assert header == ("clock_sampler_version=1", "sysroot=/fake",
                      "cpus=3,2", "interval_s=1.000",
                      "thermal_zone=thermal_zone0",
                      "thermal_type=cpu-thermal")


def test_header_without_sysroot_and_zone():
    header = clock_sampler.format_header((31, 30), 1.0, None, "")

    assert header == ("clock_sampler_version=1", "cpus=31,30",
                      "interval_s=1.000", "thermal_zone=n/a",
                      "thermal_type=n/a")


# ------------------------------------------------------------------- loop

def test_takes_the_first_sample_at_once_and_then_one_per_interval_on_the_monotonic_clock():  # noqa: E501
    fake = FakeTime()

    (samples, missed, watched_s, reason), lines = run_loop(
        fake, duration_s=3.0)

    assert fake.taken_at == [0.0, 1.0, 2.0]
    assert len(samples) == 3 and len(lines) == 3
    assert missed == 0
    assert reason == "duration"
    assert watched_s == pytest.approx(3.0)
    assert all(step <= clock_sampler.SLEEP_SLICE_S + 1e-9
               for step in fake.slept)


def test_counts_missed_ticks_when_a_sample_is_late_and_does_not_catch_up():
    fake = FakeTime()
    costs = iter([0.0, 2.5, 0.0, 0.0, 0.0])

    (samples, missed, _, _), _ = run_loop(
        fake, duration_s=6.0, take=lambda: fake.take(next(costs)))

    # The sample at 1 s ends at 3.5 s: ticks 2 and 3 are missed, the next
    # sample is at tick 4, not at once.
    assert fake.taken_at == [0.0, 1.0, 4.0, 5.0]
    assert missed == 2
    assert len(samples) == 4


def test_next_tick_skips_ticks_that_have_passed():
    assert clock_sampler.next_tick(0.0, 1.0, 1, 3.5) == (4, 2)
    assert clock_sampler.next_tick(0.0, 1.0, 0, 0.2) == (1, 0)
    assert clock_sampler.next_tick(0.0, 1.0, 0, 1.0) == (2, 1)


def test_stops_within_one_sleep_slice_after_a_stop_request():
    fake = FakeTime()
    stop_at_s = 2.35

    (samples, _, watched_s, reason), _ = run_loop(
        fake, should_stop=lambda: fake.now >= stop_at_s)

    assert reason == "signal"
    assert len(samples) == 3
    assert stop_at_s <= watched_s <= stop_at_s + clock_sampler.SLEEP_SLICE_S


def test_stops_after_the_duration_with_reason_duration():
    fake = FakeTime()

    (samples, _, _, reason), _ = run_loop(fake, duration_s=1.5)

    assert reason == "duration"
    assert fake.taken_at == [0.0, 1.0]


# ---------------------------------------------------------------- summary

def test_summary_counts_offset_steps_above_20_us_only():
    samples = (sample_with(1_000_000), sample_with(1_020_000),
               sample_with(1_040_001, window_ns=2100), sample_with(1_040_001))

    summary = clock_sampler.summarize(samples, missed=1, watched_s=4.0004)

    assert summary.offset_steps == 1
    assert clock_sampler.format_summary(summary) == (
        "summary samples=4 missed_ticks=1 offset_min_ns=1000000 "
        "offset_max_ns=1040001 offset_span_ns=40001 offset_steps_gt_20us=1 "
        "max_read_window_ns=2100 watched_s=4.000")


def test_summary_values_are_na_without_samples():
    summary = clock_sampler.summarize((), missed=0, watched_s=0.0)

    assert clock_sampler.format_summary(summary) == (
        "summary samples=0 missed_ticks=0 offset_min_ns=n/a "
        "offset_max_ns=n/a offset_span_ns=n/a offset_steps_gt_20us=n/a "
        "max_read_window_ns=n/a watched_s=0.000")


def test_summary_steps_are_na_with_one_sample():
    summary = clock_sampler.summarize((sample_with(5),), missed=0,
                                      watched_s=0.5)

    assert summary.offset_steps is None
    assert summary.offset_min_ns == summary.offset_max_ns == 5


# ----------------------------------------------------------- kernel clock

def test_kernel_clock_decodes_state_status_and_a_nanosecond_offset():
    clock = clock_sampler.to_kernel_clock(TIMEX_SYNCED)

    lines = clock_sampler.format_kernel_clock(clock, "start_")

    assert lines == ("start_adjtimex_state=TIME_OK",
                     "start_adjtimex_status=0x2001",
                     "start_adjtimex_unsync=0",
                     "start_adjtimex_offset_ns=-1520",
                     "start_adjtimex_freq_ppb=-12345",
                     "start_adjtimex_maxerror_us=16000",
                     "start_adjtimex_esterror_us=12",
                     "start_adjtimex_tick_us=10000",
                     "start_adjtimex_tai_s=37")


def test_kernel_clock_converts_a_microsecond_offset_without_sta_nano():
    values = clock_sampler.TimexValues(state=5, status=0x0041, offset=-3,
                                       freq=0, maxerror=0, esterror=0,
                                       tick=10000, tai=0)

    clock = clock_sampler.to_kernel_clock(values)

    assert clock.offset_ns == -3000
    assert clock.unsync == 1
    assert clock.state == "TIME_ERROR"
    assert clock.status_hex == "0x0041"


def test_kernel_clock_converts_scaled_ppm_to_ppb():
    values = clock_sampler.TimexValues(state=0, status=0, offset=0,
                                       freq=65536 * 3, maxerror=0,
                                       esterror=0, tick=10000, tai=0)

    assert clock_sampler.to_kernel_clock(values).freq_ppb == 3000


def test_kernel_clock_is_na_when_adjtimex_is_unavailable():
    lines = clock_sampler.format_kernel_clock(
        clock_sampler.to_kernel_clock(None), "")

    assert len(lines) == 9
    assert all(line.endswith("=n/a") for line in lines)
    assert lines[0] == "adjtimex_state=n/a"


def test_kernel_clock_state_out_of_range_is_na():
    values = clock_sampler.TimexValues(state=9, status=0, offset=0, freq=0,
                                       maxerror=0, esterror=0, tick=10000,
                                       tai=0)

    clock = clock_sampler.to_kernel_clock(values)

    assert clock.state is None
    assert clock.tick_us == 10000


def test_adjtimex_is_none_off_linux(monkeypatch):
    monkeypatch.setattr(clock_sampler.sys, "platform", "darwin")

    assert clock_sampler.call_adjtimex() is None


# ------------------------------------------------------------------- main

def test_once_prints_the_kernel_clock_keys_and_returns_0():
    lines = []

    status = clock_sampler.print_once(
        lines.append, scripted_clock([10_000, 400, 10_200] * 5),
        lambda: TIMEX_SYNCED)

    assert status == clock_sampler.EXIT_OK
    assert lines[:3] == ["realtime_minus_monotonic_ns=9700",
                         "read_window_ns=200",
                         "adjtimex_state=TIME_OK"]
    assert len(lines) == 11


def test_once_from_the_command_line_prints_every_key(capsys):
    status = clock_sampler.main(["--once"])

    keys = [line.split("=")[0] for line in capsys.readouterr().out.split()]
    assert status == clock_sampler.EXIT_OK
    assert keys[:3] == ["realtime_minus_monotonic_ns", "read_window_ns",
                        "adjtimex_state"]
    assert keys[-1] == "adjtimex_tai_s"


def test_once_with_out_returns_2(tmp_path, capsys):
    status = clock_sampler.main(["--once", "--out", str(tmp_path / "c.txt")])

    capsys.readouterr()
    assert status == clock_sampler.EXIT_USAGE
    assert not (tmp_path / "c.txt").exists()


def test_main_returns_1_when_the_out_file_exists(tmp_path, capsys):
    out = tmp_path / "clock.txt"
    out.write_text("earlier record\n")

    status = clock_sampler.main(["--out", str(out), "--cpus", "3,2",
                                 "--duration-s", "0.01"])

    assert status == clock_sampler.EXIT_ERROR
    assert out.read_text() == "earlier record\n"
    assert "exists; give a new file" in capsys.readouterr().err


@pytest.mark.parametrize("cpus", ["", "3,x", "3,3", "-1", "3,"])
def test_main_returns_2_for_an_invalid_cpu_list(tmp_path, capsys, cpus):
    status = clock_sampler.main(["--out", str(tmp_path / "c.txt"),
                                 f"--cpus={cpus}", "--duration-s", "0.01"])

    capsys.readouterr()
    assert status == clock_sampler.EXIT_USAGE
    assert not (tmp_path / "c.txt").exists()


@pytest.mark.parametrize("args", [["--cpus", "3,2"], ["--out", "c.txt"], []])
def test_main_returns_2_without_out_or_cpus(capsys, args):
    status = clock_sampler.main(args)

    capsys.readouterr()
    assert status == clock_sampler.EXIT_USAGE


@pytest.mark.parametrize("option", ["--interval-s", "--duration-s"])
def test_main_returns_2_for_a_time_that_is_not_positive(tmp_path, capsys,
                                                        option):
    status = clock_sampler.main(["--out", str(tmp_path / "c.txt"),
                                 "--cpus", "3", option, "0"])

    capsys.readouterr()
    assert status == clock_sampler.EXIT_USAGE


def test_main_writes_header_samples_stop_and_summary(tmp_path, monkeypatch):
    root = tmp_path / "root"
    cpufreq(root, 3, "2400000\n")
    thermal_zone(root, 0, "cpu-thermal", "52300")
    monkeypatch.setenv(clock_sampler.SYSROOT_VARIABLE, str(root))
    out = tmp_path / "clock.txt"

    status = clock_sampler.main(["--out", str(out), "--cpus", "3,2",
                                 "--interval-s", "0.01",
                                 "--duration-s", "0.035"])

    lines = out.read_text().splitlines()
    samples = [line for line in lines if line.startswith("sample ")]
    assert status == clock_sampler.EXIT_OK
    assert lines[:6] == ["clock_sampler_version=1", f"sysroot={root}",
                         "cpus=3,2", "interval_s=0.010",
                         "thermal_zone=thermal_zone0",
                         "thermal_type=cpu-thermal"]
    assert lines[6].startswith("start_adjtimex_state=")
    assert len(samples) >= 2
    assert "freq_khz_cpu3=2400000 freq_khz_cpu2=n/a temp_mc=52300" in (
        samples[0])
    assert any(line.startswith("stop reason=duration t_rt_ns=")
               for line in lines)
    assert any(line.startswith("end_adjtimex_tai_s=") for line in lines)
    assert lines[-1].startswith(f"summary samples={len(samples)} ")


def test_main_restores_the_signal_handlers(tmp_path):
    before = signal.getsignal(signal.SIGTERM)

    clock_sampler.main(["--out", str(tmp_path / "c.txt"), "--cpus", "3",
                        "--duration-s", "0.01"])

    assert signal.getsignal(signal.SIGTERM) is before


def test_main_prints_home_as_dollar_home(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    out = tmp_path / "clock.txt"
    out.write_text("")

    clock_sampler.main(["--out", str(out), "--cpus", "3",
                        "--duration-s", "0.01"])

    assert "error: $HOME/clock.txt exists" in capsys.readouterr().err


def test_sigterm_ends_the_record_with_stop_summary_and_exit_0(tmp_path):
    root = tmp_path / "root"
    cpufreq(root, 3, "2400000\n")
    out = tmp_path / "clock.txt"
    environment = dict(os.environ)
    environment[clock_sampler.SYSROOT_VARIABLE] = str(root)
    program = subprocess.Popen(
        [sys.executable, clock_sampler.__file__, "--out", str(out),
         "--cpus", "3,2", "--interval-s", "0.2"], env=environment)
    try:
        deadline = time.monotonic() + SUBPROCESS_WAIT_S
        while time.monotonic() < deadline and not (
                out.is_file() and "\nsample " in out.read_text()):
            time.sleep(0.02)
        program.send_signal(signal.SIGTERM)
        status = program.wait(timeout=SIGTERM_EXIT_LIMIT_S)
    finally:
        program.kill()

    lines = out.read_text().splitlines()
    assert status == clock_sampler.EXIT_OK
    assert any(line.startswith("stop reason=signal ") for line in lines)
    assert lines[-1].startswith("summary samples=")
