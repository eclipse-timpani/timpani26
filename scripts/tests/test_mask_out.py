# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Unit tests for scripts/target-verify/mask_out.py.

The inputs use the shapes of real report lines (environment reports, ss,
chronyc, timpani-o logs). Host name "myhost" and user name "alice" unless a
test says otherwise.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SCRIPTS_DIR, "target-verify"))

import mask_out  # noqa: E402  (path set above)

R = mask_out.REPLACEMENT
STRINGS = mask_out.MaskStrings(host="myhost", user="alice")
MANY_LEFT = 60


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def mask(text: str, strings=STRINGS):
    return mask_out.mask_text(text, strings)


class Tree:
    """A source tree, a mask file and the destination path."""

    def __init__(self, tmp_path: Path, host="myhost", user="alice"):
        self.src = tmp_path / "out"
        self.dest = tmp_path / "post"
        self.mask_file = tmp_path / "mask.txt"
        self.src.mkdir()
        write(self.mask_file, f"{host}\n{user}\n")

    def run(self, *extra):
        return mask_out.main([str(self.src), "--out", str(self.dest),
                              "--mask-file", str(self.mask_file), *extra])


# --------------------------------------------------------- host and user

def test_masks_the_host_name_as_a_token_case_insensitively():
    text, counts = mask("uname_a: Linux myhost 6.18.50-rt-timpani-rpi5 #1 "
                        "SMP\nMYHOST.local\n")

    assert text == (f"uname_a: Linux {R} 6.18.50-rt-timpani-rpi5 #1 SMP\n"
                    f"{R}.local\n")
    assert counts.host == 2


def test_masks_the_user_name_in_a_home_path():
    text, counts = mask("venv: /home/alice/verify/scripts/.venv"
                        "\nalice@myhost:~$\n")

    assert text == (f"venv: /home/{R}/verify/scripts/.venv\n"
                    f"{R}@{R}:~$\n")
    assert (counts.user, counts.host) == (2, 1)


def test_does_not_mask_root_as_the_user_name(tmp_path):
    write(tmp_path / "mask.txt", "myhost\nroot\n")

    strings = mask_out.load_mask_strings(tmp_path / "mask.txt")
    text, counts = mask("user: root\nhostname: myhost\n", strings)

    assert strings.user is None
    assert text == f"user: root\nhostname: {R}\n"
    assert counts.user == 0


def test_masks_the_longer_string_first_when_one_contains_the_other():
    strings = mask_out.MaskStrings(host="alice-desktop", user="alice")

    text, counts = mask("hostname: alice-desktop\nsudo_user: alice\n",
                        strings)

    assert text == f"hostname: {R}\nsudo_user: {R}\n"
    assert (counts.host, counts.user) == (1, 1)


def test_keeps_a_user_name_inside_a_longer_word_and_reports_it_in_word(
        tmp_path, capsys):
    tree = Tree(tmp_path, user="pi")
    write(tree.src / "n.log", "start\nmain thread pid=42\n")

    status = tree.run()

    out = capsys.readouterr().out
    assert status == mask_out.EXIT_OK
    assert (tree.dest / "n.log").read_text() == (
        "start\nmain thread pid=42\n")
    assert "in_word file=n.log line=2 kind=user" in out
    assert "in_word_total=1" in out
    assert "result=clean" in out


# ------------------------------------------------------------------- IPv4

def test_masks_a_private_ipv4_and_keeps_127_0_0_1_and_0_0_0_0():
    line = ('tcp LISTEN 0 128 127.0.0.1:50053 0.0.0.0:* '
            'users:(("statemanager",pid=1,fd=3))\n'
            'Server: 192.168.0.10 (ntp.example)\nnetmask 255.255.255.0\n'
            'lo2 127.0.1.1\n')

    text, counts = mask(line)

    assert text == ('tcp LISTEN 0 128 127.0.0.1:50053 0.0.0.0:* '
                    'users:(("statemanager",pid=1,fd=3))\n'
                    f'Server: {R} (ntp.example)\nnetmask {R}\nlo2 {R}\n')
    assert counts.ipv4 == 3


def test_keeps_a_five_part_dotted_number_a_three_part_version_and_an_octet_above_255():  # noqa: E501
    line = "a 1.2.3.4.5 grpcio 1.86.0 x 300.1.1.1 y 1.2.3.256\n"

    text, counts = mask(line)

    assert text == line
    assert counts.total == 0


# ------------------------------------------------------------------- IPv6

def test_masks_ipv6_and_keeps_loopback_and_unspecified():
    line = ("tcp LISTEN 0 4096 [::]:50060 [::]:*\n"
            "tcp LISTEN 0 4096 [::1]:50052 [::]:*\n"
            "addr 2001:db8:0:1::25 via fe80::1.\n")

    text, counts = mask(line)

    assert text == ("tcp LISTEN 0 4096 [::]:50060 [::]:*\n"
                    "tcp LISTEN 0 4096 [::1]:50052 [::]:*\n"
                    f"addr {R} via {R}.\n")
    assert counts.ipv6 == 2


def test_masks_an_ipv4_mapped_ipv6_address_whole_and_keeps_mapped_loopback():
    text, counts = mask("peer [::ffff:192.168.1.5]:50052 "
                        "local [::ffff:127.0.0.1]:50052\n")

    assert text == f"peer [{R}]:50052 local [::ffff:127.0.0.1]:50052\n"
    assert (counts.ipv6, counts.ipv4) == (1, 0)


def test_masks_ipv6_with_a_zone_index_and_in_brackets():
    text, counts = mask("[fe80::1c2a:3bff:fe4d:5e6f%eth0]:22\n")

    assert text == f"[{R}%eth0]:22\n"
    assert counts.ipv6 == 1


@pytest.mark.parametrize("line, expected", [
    ("addr:2001:db8::5 up\n", f"addr:{R} up\n"),
    ("connected to 2001:db8::5: ok\n", f"connected to {R}: ok\n"),
    ("Address:fe80::1c2a:3bff:fe4d:5e6f\n", f"Address:{R}\n"),
    ("id:2001:db8::5\n", f"id:{R}\n"),
    ("peer 2001:db8::1:50052 up\n", f"peer {R}:50052 up\n"),
])
def test_masks_an_ipv6_address_that_touches_a_colon(line, expected):
    text, counts = mask(line)

    assert text == expected
    assert counts.ipv6 == 1
    assert mask_out.count_left(line, STRINGS).ipv6 == 1


def test_keeps_loopback_ipv6_that_touches_a_colon():
    line = "addr:::1 local\nlisten ::1:\n"

    text, counts = mask(line)

    assert text == line
    assert counts.total == 0


def test_keeps_time_stamps_mac_like_strings_and_pci_addresses():
    line = ("-rw-rw-r-- 1 root root 4096 Dec  1 12:05 timpani_rt\n"
            "2026-12-04 10:29:01 [I] start\n"
            "12:34:56.789 [D] x\n"
            "link/ether 02:ab:cd:01:02:03 brd ff:ff:ff:ff:ff:ff\n"
            "pci 0000:00:1f.0: [8086:7a06]\n"
            "TimeUSec=Mon 2026-12-07 09:00:00 KST\n")

    text, counts = mask(line)

    assert text == line
    assert counts.total == 0


def test_keeps_cpp_scope_operators():
    line = ("std::vector<int> FaultServiceClient::NotifyFault "
            "timpani::Fault\n")

    text, counts = mask(line)

    assert text == line
    assert counts.total == 0


# ------------------------------------------------------------ Reference

def test_masks_the_chronyc_reference_id_and_its_address():
    text, counts = mask("chronyc_tracking:\n"
                        "  Reference ID    : C0A80101 (192.168.1.1)\n"
                        "  Stratum         : 3\n")

    assert text == ("chronyc_tracking:\n"
                    f"  Reference ID    : {R} ({R})\n"
                    "  Stratum         : 3\n")
    assert (counts.refid, counts.ipv4) == (1, 1)


def test_keeps_a_zero_or_loopback_reference_id():
    line = ("  Reference ID    : 00000000 ()\n"
            "  Reference ID    : 7f000001 (127.0.0.1)\n")

    text, counts = mask(line)

    assert text == line
    assert counts.total == 0


def test_masks_the_timesync_status_reference_line():
    text, counts = mask("timesync_status:\n"
                        "         Server: 2001:db8::123 (ntp.ubuntu.com)\n"
                        "  Reference: 5F51AB01\n")

    assert text == ("timesync_status:\n"
                    f"         Server: {R} (ntp.ubuntu.com)\n"
                    f"  Reference: {R}\n")
    assert (counts.refid, counts.ipv6) == (1, 1)


def test_masks_a_timesync_reference_id_printed_without_leading_zeros():
    # systemd timedatectl prints the reference of a stratum >= 2 server
    # with "%" PRIX32, no zero padding (own knowledge of the systemd
    # source): 10.0.0.1 is "A000001", 1.2.3.4 is "1020304".
    text, counts = mask("         Reference: A000001\n"
                        "  Reference: 1020304\n")

    assert text == (f"         Reference: {R}\n"
                    f"  Reference: {R}\n")
    assert counts.refid == 2


def test_keeps_a_short_loopback_reference_id_and_a_stratum_1_name():
    line = ("  Reference: 7F000001\n"
            "  Reference: 0\n"
            "  Reference: GPS\n")

    text, counts = mask(line)

    assert text == line
    assert counts.total == 0


def test_second_search_finds_a_short_reference_id():
    counts = mask_out.count_left("  Reference: A000001\n", STRINGS)

    assert counts.refid == 1


# ------------------------------------------------------------------ files

def test_copies_into_a_new_directory_and_leaves_the_source_unchanged(
        tmp_path, capsys):
    tree = Tree(tmp_path)
    write(tree.src / "r/b1_R1-a_1/env_before.txt", "hostname: myhost\n")
    write(tree.src / "r/empty.txt", "")
    (tree.src / "r/emptydir").mkdir()
    before = {path: (path.read_bytes(), path.stat().st_mtime_ns)
              for path in tree.src.rglob("*") if path.is_file()}

    status = tree.run()

    capsys.readouterr()
    after = {path: (path.read_bytes(), path.stat().st_mtime_ns)
             for path in tree.src.rglob("*") if path.is_file()}
    assert status == mask_out.EXIT_OK
    assert before == after
    assert (tree.dest / "r/b1_R1-a_1/env_before.txt").read_text() == (
        f"hostname: {R}\n")
    assert (tree.dest / "r/empty.txt").read_text() == ""
    assert (tree.dest / "r/emptydir").is_dir()


def test_skips_gpdata_files_by_name_without_reading_them(tmp_path, capsys):
    if os.geteuid() == 0:
        pytest.skip("root reads a file without read permission")
    tree = Tree(tmp_path)
    gpdata = tree.src / "r/t26s2.gpdata"
    write(gpdata, "tt_task 0 0 x-C3 0 1 2 3 0\n")
    gpdata.chmod(0o000)
    try:
        status = tree.run()
    finally:
        gpdata.chmod(0o644)

    out = capsys.readouterr().out
    assert status == mask_out.EXIT_OK
    assert "skipped file=r/t26s2.gpdata reason=gpdata" in out
    assert not (tree.dest / "r/t26s2.gpdata").exists()


def test_skips_a_file_with_a_nul_byte_as_binary(tmp_path, capsys):
    tree = Tree(tmp_path)
    (tree.src / "r0").mkdir()
    (tree.src / "r0/timpani_rt.stale").write_bytes(b"TMPN\x00\x01myhost")

    status = tree.run()

    out = capsys.readouterr().out
    assert status == mask_out.EXIT_OK
    assert "skipped file=r0/timpani_rt.stale reason=binary" in out
    assert not (tree.dest / "r0/timpani_rt.stale").exists()


def test_skips_symlinks_and_does_not_follow_linked_directories(
        tmp_path, capsys):
    tree = Tree(tmp_path)
    outside = tmp_path / "outside"
    write(outside / "secret.txt", "hostname: myhost\n")
    write(tree.src / "real.txt", "x\n")
    (tree.src / "link.txt").symlink_to(tree.src / "real.txt")
    (tree.src / "linkdir").symlink_to(outside)

    status = tree.run()

    out = capsys.readouterr().out
    assert status == mask_out.EXIT_OK
    assert "skipped file=link.txt reason=symlink" in out
    assert "skipped file=linkdir reason=symlink" in out
    assert "secret.txt" not in out
    assert not (tree.dest / "linkdir").exists()
    assert not (tree.dest / "link.txt").exists()


def test_skips_a_fifo_as_special(tmp_path, capsys):
    tree = Tree(tmp_path)
    os.mkfifo(tree.src / "pipe")

    status = tree.run()

    assert status == mask_out.EXIT_OK
    assert "skipped file=pipe reason=special" in capsys.readouterr().out


def test_preserves_bytes_that_are_not_utf8(tmp_path, capsys):
    tree = Tree(tmp_path)
    (tree.src / "raw.txt").write_bytes(b"\xff\xfe host myhost\r\nend\xc3\n")

    status = tree.run()

    capsys.readouterr()
    assert status == mask_out.EXIT_OK
    assert (tree.dest / "raw.txt").read_bytes() == (
        b"\xff\xfe host " + R.encode("utf-8") + b"\r\nend\xc3\n")


def test_prints_counts_per_file(tmp_path, capsys):
    tree = Tree(tmp_path)
    write(tree.src / "env_before.txt",
          "hostname: myhost\nuname_a: Linux myhost x\nsudo_user: alice\n"
          "Server: 10.0.0.1\n")

    tree.run()

    out = capsys.readouterr().out.splitlines()
    assert ("masked file=env_before.txt host=2 user=1 ipv4=1 ipv6=0 "
            "refid=0 total=4") in out
    assert "masked_total=4" in out
    assert "files_masked=1" in out


def test_returns_1_when_a_name_in_a_path_is_left(tmp_path, capsys):
    tree = Tree(tmp_path)
    write(tree.src / "myhost.txt", "nothing\n")

    status = tree.run()

    out = capsys.readouterr().out
    assert status == mask_out.EXIT_ERROR
    assert f"left file={R}.txt line=0 kind=host" in out
    assert "result=left" in out
    assert "myhost" not in out


def test_returns_1_when_the_masker_leaves_a_string(tmp_path, capsys,
                                                   monkeypatch):
    tree = Tree(tmp_path)
    write(tree.src / "env.txt", "a\nhostname: myhost\nServer: 10.1.2.3\n")
    monkeypatch.setattr(mask_out, "mask_text",
                        lambda text, strings: (text, mask_out.Counts()))

    status = tree.run()

    out = capsys.readouterr().out
    assert status == mask_out.EXIT_ERROR
    assert "left file=env.txt line=2 kind=host" in out
    assert "left file=env.txt line=3 kind=ipv4" in out
    assert "left_total=2" in out


def test_lists_at_most_50_left_rows_and_counts_the_rest(tmp_path, capsys,
                                                        monkeypatch):
    tree = Tree(tmp_path)
    write(tree.src / "ips.txt", "10.0.0.1\n" * MANY_LEFT)
    monkeypatch.setattr(mask_out, "mask_text",
                        lambda text, strings: (text, mask_out.Counts()))

    tree.run()

    out = capsys.readouterr().out.splitlines()
    rows = [line for line in out if line.startswith("left file=")]
    assert len(rows) == mask_out.LIST_LIMIT
    assert f"left_more={MANY_LEFT - mask_out.LIST_LIMIT}" in out
    assert f"left_total={MANY_LEFT}" in out


# ----------------------------------------------------------------- errors

def test_returns_1_when_the_mask_file_is_missing(tmp_path, capsys):
    tree = Tree(tmp_path)
    tree.mask_file.unlink()

    status = tree.run()

    assert status == mask_out.EXIT_ERROR
    assert "mask.txt" in capsys.readouterr().err
    assert not tree.dest.exists()


@pytest.mark.parametrize("content", ["myhost\n", "myhost\nalice\nthird\n",
                                     "my host\nalice\n", "\nalice\n",
                                     f"myhost\n{R}\n"])
def test_returns_1_when_the_mask_file_has_not_two_lines(tmp_path, capsys,
                                                        content):
    tree = Tree(tmp_path)
    write(tree.mask_file, content)

    status = tree.run()

    assert status == mask_out.EXIT_ERROR
    assert "error:" in capsys.readouterr().err


def test_mask_file_ignores_trailing_whitespace_and_empty_lines(tmp_path):
    write(tmp_path / "mask.txt", "myhost  \nalice\r\n\n\n")

    strings = mask_out.load_mask_strings(tmp_path / "mask.txt")

    assert strings == mask_out.MaskStrings(host="myhost", user="alice")


def test_returns_1_when_a_file_cannot_be_read(tmp_path, capsys):
    if os.geteuid() == 0:
        pytest.skip("root reads a file without read permission")
    tree = Tree(tmp_path)
    locked = tree.src / "locked.txt"
    write(locked, "x\n")
    locked.chmod(0o000)
    try:
        status = tree.run()
    finally:
        locked.chmod(0o644)

    out = capsys.readouterr().out
    assert status == mask_out.EXIT_ERROR
    assert 'error file=locked.txt reason="Permission denied"' in out
    assert "files_failed=1" in out
    assert "result=error" in out


def test_returns_1_when_a_subdirectory_cannot_be_read(tmp_path, capsys):
    if os.geteuid() == 0:
        pytest.skip("root reads a directory without read permission")
    tree = Tree(tmp_path)
    write(tree.src / "r1" / "n.log", "timpani-n log\n")
    write(tree.src / "ok.txt", "fine\n")
    (tree.src / "r1").chmod(0o000)
    try:
        status = tree.run()
    finally:
        (tree.src / "r1").chmod(0o755)

    out = capsys.readouterr().out
    assert status == mask_out.EXIT_ERROR
    assert 'error file=r1 reason="Permission denied"' in out
    assert "files_failed=1" in out
    assert "result=error" in out


def test_returns_2_when_dest_exists(tmp_path, capsys):
    tree = Tree(tmp_path)
    tree.dest.mkdir()

    status = tree.run()

    assert status == mask_out.EXIT_USAGE
    assert "exists" in capsys.readouterr().err


def test_returns_2_when_dest_is_inside_src(tmp_path, capsys):
    tree = Tree(tmp_path)

    status = mask_out.main([str(tree.src), "--out", str(tree.src / "post"),
                            "--mask-file", str(tree.mask_file)])

    assert status == mask_out.EXIT_USAGE
    assert "inside" in capsys.readouterr().err


def test_returns_2_when_src_is_inside_dest(tmp_path, capsys):
    tree = Tree(tmp_path)

    status = mask_out.main([str(tree.src), "--out", str(tmp_path),
                            "--mask-file", str(tree.mask_file)])

    capsys.readouterr()
    assert status == mask_out.EXIT_USAGE


def test_returns_2_when_the_parent_of_dest_is_missing(tmp_path, capsys):
    tree = Tree(tmp_path)

    status = mask_out.main([str(tree.src), "--out",
                            str(tmp_path / "no" / "post"),
                            "--mask-file", str(tree.mask_file)])

    assert status == mask_out.EXIT_USAGE
    assert "parent" in capsys.readouterr().err


def test_returns_2_when_src_is_not_a_directory(tmp_path, capsys):
    tree = Tree(tmp_path)

    status = mask_out.main([str(tree.mask_file), "--out", str(tree.dest),
                            "--mask-file", str(tree.mask_file)])

    assert status == mask_out.EXIT_USAGE
    assert "not a directory" in capsys.readouterr().err


def test_returns_2_for_an_unknown_option(tmp_path, capsys):
    status = Tree(tmp_path).run("--in-place")

    capsys.readouterr()
    assert status == mask_out.EXIT_USAGE


# ----------------------------------------------------------------- report

def test_writes_the_report_into_dest_last(tmp_path, capsys):
    tree = Tree(tmp_path)
    write(tree.src / "a.txt", "hostname: myhost\n")

    status = tree.run()

    out = capsys.readouterr().out
    report = tree.dest / mask_out.REPORT_NAME
    newest = max(tree.dest.rglob("*"), key=lambda p: p.stat().st_mtime_ns)
    assert status == mask_out.EXIT_OK
    assert report.read_text(encoding="utf-8") == out
    assert newest == report
    assert out.splitlines()[0] == "mask_out_version=1"
    assert out.splitlines()[-1] == "result=clean"
    assert "user_masked=1" in out.splitlines()


def test_prints_home_as_dollar_home(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    tree = Tree(tmp_path)

    tree.run()

    out = capsys.readouterr().out.splitlines()
    assert "src=$HOME/out" in out
    assert "dest=$HOME/post" in out
    assert "mask_file=$HOME/mask.txt" in out


def test_default_mask_file_is_under_home(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    write(tmp_path / "t26s2" / "mask.txt", "myhost\nalice\n")
    (tmp_path / "out").mkdir()

    status = mask_out.main([str(tmp_path / "out"), "--out",
                            str(tmp_path / "post")])

    assert status == mask_out.EXIT_OK
    assert "mask_file=$HOME/t26s2/mask.txt" in capsys.readouterr().out
