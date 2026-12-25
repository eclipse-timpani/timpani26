# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/irq_delta.py.

No recorded /proc/interrupts exists in the stage-1 data, so the rows follow
the kernel's layout (kernel/irq/proc.c show_interrupts: one 10-wide count per
online CPU after the label and ":"; arch rows such as LOC on x86, IPIn and an
"arch_timer" row on arm64; ERR/MIS/Err with one global count) and
fs/proc/softirqs.c. The proc files of the writer side come from a fake tree
under tmp_path.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import sys

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import irq_delta as irq  # noqa: E402  (path set above)

ARM_START = """\
           CPU0       CPU1       CPU2       CPU3
 11:     100000      90000       5000       6000     GICv2  30 Level     arch_timer
 30:       2000          0          3          1     GICv2 189 Level     eth0
IPI0:       500        400         20         30       Rescheduling interrupts
IPI1:       100        100          5          7       Function call interrupts
Err:          0
"""
ARM_END = """\
           CPU0       CPU1       CPU2       CPU3
 11:     100120      90110       5110       6105     GICv2  30 Level     arch_timer
 30:       2010          0          3          1     GICv2 189 Level     eth0
IPI0:       510        420         32         31       Rescheduling interrupts
IPI1:       101        102          9          7       Function call interrupts
Err:          0
"""
SOFT_START = """\
                    CPU0       CPU1       CPU2       CPU3
          HI:          0          0          0          0
       TIMER:      50000      40000        100        200
       SCHED:      30000      20000         50         60
         RCU:      70000      60000        300        400
"""
SOFT_END = """\
                    CPU0       CPU1       CPU2       CPU3
          HI:          0          0          0          0
       TIMER:      50100      40070        108        203
       SCHED:      30040      20020         62         60
         RCU:      70300      60200        320        405
"""
X86_INTERRUPTS = """\
            CPU0       CPU1       CPU2       CPU3
   0:         44          0          0          0  IR-IO-APIC    2-edge      timer
 129:          0          0       {nvme}          0  IR-PCI-MSIX-0000:01:00.0    3-edge      nvme0q3
 NMI:         10         10         10         10   Non-maskable interrupts
 LOC:    1000000     900000      {loc}      12000   Local timer interrupts
 ERR:          0
 MIS:          0
"""

EXPECTED_REPORT = """\
tool=irq_delta
tool_version=1
start_file=irq_start.txt
end_file=irq_end.txt
interval_s=120.000
cpus=2,3
irq_status=ok
softirq_status=ok
irq_rows=4
irq_rows_global=1
irq_rows_malformed=0
irq_rows_only_start=0
irq_rows_only_end=0
irq_counter_wraps=0
irq_rows_reused=0
irq_local_timer_rows=11
irq_cpu2_status=ok
irq_cpu2_total=126
irq_cpu2_local_timer=110
irq_cpu2_without_local_timer=16
irq_cpu2_top_count=3
irq_cpu2_top1_source=11
irq_cpu2_top1_delta=110
irq_cpu2_top1_desc=GICv2 30 Level arch_timer
irq_cpu2_top2_source=IPI0
irq_cpu2_top2_delta=12
irq_cpu2_top2_desc=Rescheduling interrupts
irq_cpu2_top3_source=IPI1
irq_cpu2_top3_delta=4
irq_cpu2_top3_desc=Function call interrupts
irq_cpu3_status=ok
irq_cpu3_total=106
irq_cpu3_local_timer=105
irq_cpu3_without_local_timer=1
irq_cpu3_top_count=2
irq_cpu3_top1_source=11
irq_cpu3_top1_delta=105
irq_cpu3_top1_desc=GICv2 30 Level arch_timer
irq_cpu3_top2_source=IPI0
irq_cpu3_top2_delta=1
irq_cpu3_top2_desc=Rescheduling interrupts
softirq_rows_malformed=0
softirq_counter_wraps=0
softirq_cpu2_hi=0
softirq_cpu2_timer=8
softirq_cpu2_sched=12
softirq_cpu2_rcu=20
softirq_cpu2_total=40
softirq_cpu3_hi=0
softirq_cpu3_timer=3
softirq_cpu3_sched=0
softirq_cpu3_rcu=5
softirq_cpu3_total=8
"""


def table(text):
    return irq.parse_table(tuple(text.splitlines()))


def keys_for(start_text, end_text, cpu, top=5):
    return dict(irq.cpu_keys(table(start_text), table(end_text), cpu, top))


def write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return str(path)


def snapshot(t_unix, interrupts, softirqs):
    return irq.snapshot_text(t_unix, interrupts, softirqs)


def value_of(out, key):
    for line in out.splitlines():
        if line.startswith(key + "="):
            return line[len(key) + 1:]
    raise AssertionError(f"no line for {key} in:\n{out}")


def run_main(capsys, argv):
    code = irq.main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


# Writer side ------------------------------------------------------------------

def test_snapshot_text_returns_blocks_in_fixed_order_when_both_sources_are_given():
    text = snapshot(1733560110.000123, "I1\nI2\n", "S1\nS2")

    assert text == ("irq_snapshot_version=1\nt_unix=1733560110.000123\n"
                    "--- /proc/interrupts\nI1\nI2\n--- /proc/softirqs\n"
                    "S1\nS2\n--- end\n")


def test_read_proc_sources_returns_not_available_line_when_softirqs_file_is_missing(
        tmp_path):
    (tmp_path / "interrupts").write_text(ARM_START, encoding="utf-8")

    interrupts, softirqs = irq.read_proc_sources(tmp_path)

    assert interrupts == ARM_START
    assert softirqs.startswith("(not available: ")
    assert "\n" not in softirqs.rstrip("\n")
    assert str(tmp_path) not in softirqs


def test_parse_snapshot_reads_back_text_when_written_by_snapshot_text(
        tmp_path):
    (tmp_path / "interrupts").write_text(ARM_START, encoding="utf-8")
    (tmp_path / "softirqs").write_text(SOFT_START, encoding="utf-8")
    text = snapshot(1733560100.25, *irq.read_proc_sources(tmp_path))

    parsed = irq.parse_snapshot(text)

    assert parsed.t_us == 1733560100250000
    assert parsed.irq.cpus == (0, 1, 2, 3) and len(parsed.irq.rows) == 4
    assert [row.label for row in parsed.soft.rows] == [
        "HI", "TIMER", "SCHED", "RCU"]


# Tables -----------------------------------------------------------------------

def test_parse_table_returns_cpu_columns_when_header_lists_cpus():
    parsed = table(ARM_START)

    assert parsed.status == "ok" and parsed.cpus == (0, 1, 2, 3)
    assert [row.label for row in parsed.rows] == ["11", "30", "IPI0", "IPI1"]


def test_parse_table_keeps_description_with_colon_when_row_has_pci_address():
    parsed = table(X86_INTERRUPTS.format(nvme=5, loc=12000))

    row = [row for row in parsed.rows if row.label == "129"][0]
    assert row.counts == (0, 0, 5, 0)
    assert row.desc == "IR-PCI-MSIX-0000:01:00.0 3-edge nvme0q3"


def test_parse_table_counts_global_row_when_row_has_one_count():
    parsed = table(X86_INTERRUPTS.format(nvme=5, loc=12000))

    assert parsed.global_rows == 2


def test_parse_table_counts_malformed_when_row_has_too_few_counts():
    parsed = table(ARM_START + " 31:       7          8     GICv2 190 Level\n")

    assert parsed.malformed == 1
    assert "31" not in [row.label for row in parsed.rows]


def test_parse_table_returns_not_available_when_block_is_error_line():
    parsed = irq.parse_table(("(not available: FileNotFoundError: "
                              "No such file or directory)",))

    assert parsed.status == "not_available"


# Per CPU keys -----------------------------------------------------------------

def test_cpu_keys_return_local_timer_from_loc_row_when_layout_is_x86():
    keys = keys_for(X86_INTERRUPTS.format(nvme=5, loc=12000),
                    X86_INTERRUPTS.format(nvme=9, loc=13000), 2)

    assert keys["irq_cpu2_local_timer"] == "1000"
    assert keys["irq_cpu2_without_local_timer"] == "4"
    assert keys["irq_cpu2_top2_desc"] == "IR-PCI-MSIX-0000:01:00.0 3-edge nvme0q3"


def test_cpu_keys_return_local_timer_from_arch_timer_row_when_layout_is_arm64():
    keys = keys_for(ARM_START, ARM_END, 2)

    assert keys["irq_cpu2_local_timer"] == "110"
    assert keys["irq_cpu2_without_local_timer"] == "16"


def test_cpu_keys_add_two_to_the_32_when_counter_wraps():
    start = X86_INTERRUPTS.format(nvme=4294967290, loc=12000)
    end = X86_INTERRUPTS.format(nvme=4, loc=12000)

    keys = keys_for(start, end, 2)

    assert keys["irq_cpu2_top1_delta"] == "10"
    assert irq.wrap_count(table(start), table(end), (2,)) == 1


X86_REUSE = """\
            CPU0       CPU1       CPU2       CPU3
 129:          0          0       {cpu2}       {cpu3}  IR-PCI-MSIX-0000:{owner}
 LOC:    1000000     900000      12000      12120   Local timer interrupts
"""
NIC_OWNER = "02:00.0    0-edge      enp2s0-rx-0"
NVME_OWNER = "03:00.0    0-edge      nvme0q1"


def test_cpu_keys_take_zero_start_when_irq_number_gets_new_owner():
    # IRQ 129 was freed in the window and handed to another device: its
    # count drops and its description changes. Not a 32-bit wrap.
    start = X86_REUSE.format(cpu2=7, cpu3=5000, owner=NIC_OWNER)
    end = X86_REUSE.format(cpu2=9, cpu3=3, owner=NVME_OWNER)

    keys = keys_for(start, end, 3)

    assert keys["irq_cpu3_without_local_timer"] == "3"
    assert irq.wrap_count(table(start), table(end), (3,)) == 0
    assert irq.reused_rows(table(start), table(end)) == 1


def test_cpu_keys_take_zero_start_on_every_cpu_when_irq_number_is_reused():
    start = X86_REUSE.format(cpu2=7, cpu3=5000, owner=NIC_OWNER)
    end = X86_REUSE.format(cpu2=9, cpu3=3, owner=NVME_OWNER)

    keys = keys_for(start, end, 2)

    assert keys["irq_cpu2_without_local_timer"] == "9"


def test_cpu_keys_keep_wrap_rule_when_description_is_unchanged():
    start = X86_REUSE.format(cpu2=7, cpu3=4294967290, owner=NIC_OWNER)
    end = X86_REUSE.format(cpu2=9, cpu3=4, owner=NIC_OWNER)

    keys = keys_for(start, end, 3)

    assert keys["irq_cpu3_without_local_timer"] == "10"
    assert irq.wrap_count(table(start), table(end), (3,)) == 1
    assert irq.reused_rows(table(start), table(end)) == 0


def test_cpu_keys_take_difference_when_description_changes_without_drop():
    start = X86_REUSE.format(cpu2=7, cpu3=5000, owner=NIC_OWNER)
    end = X86_REUSE.format(cpu2=9, cpu3=5004, owner=NVME_OWNER)

    keys = keys_for(start, end, 3)

    assert keys["irq_cpu3_without_local_timer"] == "4"
    assert irq.reused_rows(table(start), table(end)) == 0


def test_report_counts_reused_row_when_irq_number_gets_new_owner(
        tmp_path, capsys):
    start = write(tmp_path, "s.txt", snapshot(
        100.0, X86_REUSE.format(cpu2=7, cpu3=5000, owner=NIC_OWNER), ""))
    end = write(tmp_path, "e.txt", snapshot(
        220.0, X86_REUSE.format(cpu2=9, cpu3=3, owner=NVME_OWNER), ""))

    code, out, _ = run_main(capsys, [start, end, "--cpus", "3"])

    assert code == 0
    assert value_of(out, "irq_rows_reused") == "1"
    assert value_of(out, "irq_counter_wraps") == "0"
    assert value_of(out, "irq_cpu3_total") == "3"  # LOC unchanged


def test_cpu_keys_take_zero_start_when_row_is_only_in_end():
    start = ARM_START.replace(" 30:       2000          0          3          1"
                              "     GICv2 189 Level     eth0\n", "")

    keys = keys_for(start, ARM_END, 2)

    assert keys["irq_cpu2_total"] == "129"
    assert irq.row_presence(table(start), table(ARM_END)) == (0, 1)


def test_cpu_keys_ignore_row_when_row_is_only_in_start():
    end = ARM_END.replace("IPI1:       101        102          9          7"
                          "       Function call interrupts\n", "")

    keys = keys_for(ARM_START, end, 2)

    assert keys["irq_cpu2_total"] == "122"
    assert irq.row_presence(table(ARM_START), table(end)) == (1, 0)


def test_cpu_keys_return_not_listed_when_cpu_is_not_a_column():
    keys = keys_for(ARM_START, ARM_END, 7)

    assert keys["irq_cpu7_status"] == "not_listed"
    assert keys["irq_cpu7_total"] == "n/a"
    assert "irq_cpu7_top1_source" not in keys


def test_cpu_keys_order_top_sources_by_delta_then_label_when_deltas_tie():
    start = ARM_START
    end = ARM_END.replace("IPI0:       510        420         32",
                          "IPI0:       510        420         24")

    keys = keys_for(start, end, 2)

    assert keys["irq_cpu2_top2_source"] == "IPI0"
    assert keys["irq_cpu2_top3_source"] == "IPI1"
    assert keys["irq_cpu2_top2_delta"] == keys["irq_cpu2_top3_delta"] == "4"


def test_cpu_keys_print_fewer_top_keys_when_fewer_rows_have_delta():
    keys = keys_for(ARM_START, ARM_END, 3, top=5)

    assert keys["irq_cpu3_top_count"] == "2"
    assert "irq_cpu3_top3_source" not in keys


def test_cpu_keys_limit_top_sources_when_top_is_one():
    keys = keys_for(ARM_START, ARM_END, 2, top=1)

    assert keys["irq_cpu2_top_count"] == "1"
    assert "irq_cpu2_top2_source" not in keys


def test_softirq_keys_return_lower_case_names_in_file_order():
    pairs = irq.softirq_keys(table(SOFT_START), table(SOFT_END), 2)

    assert [key for key, _ in pairs] == [
        "softirq_cpu2_hi", "softirq_cpu2_timer", "softirq_cpu2_sched",
        "softirq_cpu2_rcu", "softirq_cpu2_total"]


# Reports and main ---------------------------------------------------------------

def test_report_prints_interval_na_when_t_unix_line_is_missing(
        tmp_path, capsys):
    start = snapshot(1733560100.0, ARM_START, SOFT_START).replace(
        "t_unix=1733560100.000000\n", "")
    end = snapshot(1733560220.0, ARM_END, SOFT_END)

    code, out, _ = run_main(capsys, [
        write(tmp_path, "irq_start.txt", start),
        write(tmp_path, "irq_end.txt", end), "--cpus", "2"])

    assert code == 0
    assert value_of(out, "interval_s") == "n/a"


def test_report_prints_softirq_na_when_softirqs_were_not_readable(
        tmp_path, capsys):
    start = snapshot(1733560100.0, ARM_START,
                     "(not available: PermissionError: Permission denied)")
    end = snapshot(1733560220.0, ARM_END, SOFT_END)

    code, out, _ = run_main(capsys, [
        write(tmp_path, "irq_start.txt", start),
        write(tmp_path, "irq_end.txt", end), "--cpus", "2"])

    assert code == 0
    assert value_of(out, "softirq_status") == "not_available"
    assert value_of(out, "softirq_cpu2_total") == "n/a"
    assert value_of(out, "irq_cpu2_total") == "126"


def test_report_matches_worked_example_when_given_example_snapshots(
        tmp_path, capsys):
    start = write(tmp_path, "irq_start.txt",
                  snapshot(1733560100.0, ARM_START, SOFT_START))
    end = write(tmp_path, "irq_end.txt",
                snapshot(1733560220.0, ARM_END, SOFT_END))

    code, out, err = run_main(capsys, [start, end, "--cpus", "3,2"])

    assert (code, err) == (0, "")
    assert out == EXPECTED_REPORT


def test_main_returns_1_when_version_line_is_missing(tmp_path, capsys):
    start = write(tmp_path, "irq_start.txt", "t_unix=1.000000\n")
    end = write(tmp_path, "irq_end.txt",
                snapshot(1733560220.0, ARM_END, SOFT_END))

    code, out, err = run_main(capsys, [start, end, "--cpus", "2"])

    assert (code, out) == (1, "")
    assert err.startswith("error: irq_start.txt")


def test_main_returns_1_when_interrupts_header_has_no_cpu_column(
        tmp_path, capsys):
    start = write(tmp_path, "irq_start.txt",
                  snapshot(1733560100.0, "garbage\n", SOFT_START))
    end = write(tmp_path, "irq_end.txt",
                snapshot(1733560220.0, ARM_END, SOFT_END))

    code, out, err = run_main(capsys, [start, end, "--cpus", "2"])

    assert (code, out) == (1, "")
    assert "no CPU header in /proc/interrupts" in err


def test_main_returns_1_when_end_file_is_missing(tmp_path, capsys):
    start = write(tmp_path, "irq_start.txt",
                  snapshot(1733560100.0, ARM_START, SOFT_START))

    code, out, _ = run_main(capsys, [start, str(tmp_path / "irq_end.txt"),
                                     "--cpus", "2"])

    assert (code, out) == (1, "")


def test_main_returns_2_when_cpus_option_is_not_a_list_of_numbers(capsys):
    code, out, _ = run_main(capsys, ["a", "b", "--cpus", "2-3"])

    assert (code, out) == (2, "")


def test_main_returns_2_when_top_is_zero(capsys):
    code, out, _ = run_main(capsys, ["a", "b", "--cpus", "2", "--top", "0"])

    assert (code, out) == (2, "")
