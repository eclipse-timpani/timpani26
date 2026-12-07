#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Make a masked copy of the results of one device for a public issue.

The tool copies the text files of SRC into the new directory DEST and
replaces with "<가림>":
  - the host name and the user name, the two lines of the mask file, where
    they stand as a word (no letter or digit touches them; "root" is not
    masked). Inside a longer word they are kept and listed as in_word;
  - every IPv4 address except 127.0.0.1 and 0.0.0.0;
  - every IPv6 address except ::1 and :: (and their IPv4-mapped forms);
  - the Reference ID of chronyc and timedatectl.
.gpdata files, binary files (a NUL byte), symbolic links and special files
are not copied. Then every copied file and every path is searched again;
anything left makes the result "left" and the exit status 1. SRC is only
read. The report is printed and written to DEST/mask_report.txt.

Usage:
    mask_out.py SRC --out DEST [--mask-file $HOME/t26s2/mask.txt]

Exit status: 0 clean; 1 something left, a file that could not be read, a
bad mask file or DEST not writable; 2 usage (SRC not a directory, DEST
exists or its parent is missing, SRC and DEST nested).
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import stat
import sys
from dataclasses import dataclass, fields
from pathlib import Path
from typing import List, Optional, Pattern, Sequence, Tuple

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2

VERSION = 1
REPLACEMENT = "<가림>"
ROOT_USER = "root"
MASK_STRING_MAX = 255
MASK_LINES = 2
KEEP_IPV4 = frozenset({"127.0.0.1", "0.0.0.0"})
KEEP_IPV6 = frozenset({ipaddress.IPv6Address("::1"),
                       ipaddress.IPv6Address("::")})
KEEP_REFID = frozenset({"00000000", "7F000001"})
SKIP_SUFFIXES = (".gpdata",)
LIST_LIMIT = 50
REPORT_NAME = "mask_report.txt"
OCTET_MAX = 255
TOKEN_CHARS = "0-9A-Za-z"
IPV6_EDGE_CHARS = frozenset(
    "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_")
IPV6_MIN_COLONS = 2
# Stage-2 order: host and user "wherever they appear". Here they are masked
# as words only; a short user name (for example "pi") would otherwise break
# "timpani", "pid" and "rpi5" in every file. True would mask inside words.
MATCH_INSIDE_WORDS = False
IPV4_RE = re.compile(r"(?<![0-9.])([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})"
                     r"\.([0-9]{1,3})(?![0-9]|\.[0-9])")
IPV6_RUN_RE = re.compile(r"[0-9A-Fa-f:.]+")
# chronyc prints the Reference ID with 8 digits; timedatectl prints it
# without leading zeros ("%" PRIX32), so 10.0.0.1 is "A000001".
REFID_RE = re.compile(r"^(\s*Reference(?: ID)?\s*:\s*)([0-9A-Fa-f]{1,8})"
                      r"(?![0-9A-Za-z])", re.MULTILINE)
REFID_DIGITS = 8
KINDS = ("host", "user", "ipv4", "ipv6", "refid")
STATUS_MASKED = "masked"
STATUS_SKIPPED = "skipped"
STATUS_ERROR = "error"
ENCODING = "utf-8"
DECODE_ERRORS = "surrogateescape"


@dataclass(frozen=True)
class MaskStrings:
    host: str
    user: Optional[str]


@dataclass(frozen=True)
class Counts:
    host: int = 0
    user: int = 0
    ipv4: int = 0
    ipv6: int = 0
    refid: int = 0

    @property
    def total(self) -> int:
        return sum(getattr(self, kind) for kind in KINDS)

    def add(self, other: "Counts") -> "Counts":
        return Counts(**{item.name: getattr(self, item.name)
                         + getattr(other, item.name)
                         for item in fields(Counts)})


@dataclass(frozen=True)
class Hit:
    rel: str
    line: int
    kind: str


@dataclass(frozen=True)
class FileResult:
    rel: str
    status: str
    reason: Optional[str] = None
    counts: Optional[Counts] = None


def display_path(path: str) -> str:
    """The path with a leading home directory written as $HOME."""
    home = os.path.expanduser("~")
    if home not in ("", "/") and (path == home or path.startswith(home + "/")):
        return "$HOME" + path[len(home):]
    return path


def load_mask_strings(path: Path) -> MaskStrings:
    """The host and user name; ValueError with the message if invalid."""
    lines = [line.rstrip() for line in
             path.read_text(encoding=ENCODING).splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    if len(lines) != MASK_LINES or not all(lines):
        raise ValueError(f"{display_path(str(path))}: expected two lines "
                         "(host name, user name)")
    for line in lines:
        if any(character.isspace() for character in line):
            raise ValueError(f"{display_path(str(path))}: a line holds a "
                             "space")
        if len(line) > MASK_STRING_MAX or line == REPLACEMENT:
            raise ValueError(f"{display_path(str(path))}: a line is longer "
                             f"than {MASK_STRING_MAX} or is {REPLACEMENT}")
    host, user = lines
    return MaskStrings(host=host, user=None if user == ROOT_USER else user)


def token_pattern(text: str) -> Pattern[str]:
    if MATCH_INSIDE_WORDS:
        return re.compile(re.escape(text), re.IGNORECASE)
    return re.compile(f"(?<![{TOKEN_CHARS}])" + re.escape(text)
                      + f"(?![{TOKEN_CHARS}])", re.IGNORECASE)


def named_strings(strings: MaskStrings) -> Tuple[Tuple[str, str], ...]:
    """(kind, text) pairs, the longer text first."""
    pairs = [("host", strings.host)]
    if strings.user is not None:
        pairs.append(("user", strings.user))
    return tuple(sorted(pairs, key=lambda pair: -len(pair[1])))


def mask_tokens(text: str, strings: MaskStrings) -> Tuple[str, int, int]:
    """The text with host and user masked; the host and user counts."""
    counts = {"host": 0, "user": 0}
    for kind, value in named_strings(strings):
        text, counts[kind] = token_pattern(value).subn(REPLACEMENT, text)
    return text, counts["host"], counts["user"]


def is_kept_refid(match: "re.Match[str]") -> bool:
    return match.group(2).upper().zfill(REFID_DIGITS) in KEEP_REFID


def mask_refid(text: str) -> Tuple[str, int]:
    def replace(match: "re.Match[str]") -> str:
        if is_kept_refid(match):
            return match.group(0)
        return match.group(1) + REPLACEMENT

    replaced = [match for match in REFID_RE.finditer(text)
                if not is_kept_refid(match)]
    return REFID_RE.sub(replace, text), len(replaced)


def is_kept_ipv6(address: ipaddress.IPv6Address) -> bool:
    mapped = address.ipv4_mapped
    return address in KEEP_IPV6 or (
        mapped is not None and str(mapped) in KEEP_IPV4)


def candidate_spans(text: str, start: int,
                    end: int) -> Tuple[Tuple[int, int], ...]:
    """The run itself, then the run without its first group (up to and
    including the first colon), without its last group (from the last
    colon on), or without both. So "addr:2001:db8::5", "2001:db8::5:"
    and "2001:db8::1:50052" (a port) still give the address."""
    first_colon = text.find(":", start, end)
    if first_colon < 0:
        return ((start, end),)
    starts = (start, first_colon + 1)
    ends = (end, text.rfind(":", start, end))
    return tuple((first, last) for first in starts for last in ends
                 if first < last)


def run_address(text: str, start: int,
                end: int) -> Optional[Tuple[int, int, bool]]:
    """(start, end, kept) of the first candidate that parses, or None."""
    for first, last in candidate_spans(text, start, end):
        if text.count(":", first, last) < IPV6_MIN_COLONS:
            continue
        if (first > 0 and text[first - 1] in IPV6_EDGE_CHARS) or (
                last < len(text) and text[last] in IPV6_EDGE_CHARS):
            continue
        try:
            address = ipaddress.IPv6Address(text[first:last])
        except ValueError:
            continue
        return first, last, is_kept_ipv6(address)
    return None


def ipv6_spans(text: str) -> Tuple[Tuple[int, int], ...]:
    """Spans of the IPv6 addresses in the text that are to be masked."""
    spans: List[Tuple[int, int]] = []
    for match in IPV6_RUN_RE.finditer(text):
        start, end = match.span()
        while start < end and text[start] == ".":
            start += 1
        while end > start and text[end - 1] == ".":
            end -= 1
        found = run_address(text, start, end)
        if found is not None and not found[2]:
            spans.append(found[:2])
    return tuple(spans)


def mask_ipv6(text: str) -> Tuple[str, int]:
    spans = ipv6_spans(text)
    pieces: List[str] = []
    position = 0
    for start, end in spans:
        pieces += [text[position:start], REPLACEMENT]
        position = end
    pieces.append(text[position:])
    return "".join(pieces), len(spans)


def is_masked_ipv4(match: "re.Match[str]") -> bool:
    octets_valid = all(int(part) <= OCTET_MAX for part in match.groups())
    return octets_valid and match.group(0) not in KEEP_IPV4


def mask_ipv4(text: str) -> Tuple[str, int]:
    count = sum(1 for match in IPV4_RE.finditer(text)
                if is_masked_ipv4(match))
    masked = IPV4_RE.sub(
        lambda match: REPLACEMENT if is_masked_ipv4(match)
        else match.group(0), text)
    return masked, count


def mask_text(text: str, strings: MaskStrings) -> Tuple[str, Counts]:
    """The text with every detector applied in order, and the counts."""
    text, host, user = mask_tokens(text, strings)
    text, refid = mask_refid(text)
    text, ipv6 = mask_ipv6(text)
    text, ipv4 = mask_ipv4(text)
    return text, Counts(host=host, user=user, ipv4=ipv4, ipv6=ipv6,
                        refid=refid)


def count_left(text: str, strings: MaskStrings) -> Counts:
    """What each detector would still mask; independent of mask_text."""
    _, host, user = mask_tokens(text, strings)
    return Counts(host=host, user=user, ipv4=mask_ipv4(text)[1],
                  ipv6=mask_ipv6(text)[1], refid=mask_refid(text)[1])


def classify(path: Path) -> Optional[str]:
    """The reason to skip the entry without opening it, or None."""
    mode = path.lstat().st_mode
    if stat.S_ISLNK(mode):
        return "symlink"
    if not stat.S_ISREG(mode):
        return "special"
    if path.name.endswith(SKIP_SUFFIXES):
        return "gpdata"
    return None


def copy_masked(src: Path, dest: Path, rel: str,
                strings: MaskStrings) -> FileResult:
    """Copy one entry masked; OSError only if DEST cannot be written."""
    try:
        reason = classify(src / rel)
        data = None if reason else (src / rel).read_bytes()
    except OSError as error:
        return FileResult(rel, STATUS_ERROR, reason=error.strerror)
    if data is None:
        return FileResult(rel, STATUS_SKIPPED, reason=reason)
    if b"\0" in data:
        return FileResult(rel, STATUS_SKIPPED, reason="binary")
    masked, counts = mask_text(data.decode(ENCODING, DECODE_ERRORS), strings)
    target = dest / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "xb") as out:
        out.write(masked.encode(ENCODING, DECODE_ERRORS))
    return FileResult(rel, STATUS_MASKED, counts=counts)


def walk(src: Path) -> Tuple[Tuple[str, ...], Tuple[str, ...],
                             Tuple[FileResult, ...]]:
    """Relative directories, relative entries to copy (files and links to
    directories), each sorted as strings, and an error row for every
    directory that could not be listed (its files are not copied)."""
    directories: List[str] = []
    entries: List[str] = []
    errors: List[FileResult] = []

    def failed(error: OSError) -> None:
        rel = Path(error.filename or src).relative_to(src).as_posix()
        errors.append(FileResult(rel, STATUS_ERROR, reason=error.strerror))

    for top, dir_names, file_names in os.walk(src, onerror=failed,
                                              followlinks=False):
        base = Path(top).relative_to(src)
        for name in dir_names:
            rel = (base / name).as_posix()
            linked = (Path(top) / name).is_symlink()
            (entries if linked else directories).append(rel)
        entries += [(base / name).as_posix() for name in file_names]
    return (tuple(sorted(directories)), tuple(sorted(entries)),
            tuple(sorted(errors, key=lambda result: result.rel)))


def kind_hits(rel: str, line: int, counts: Counts) -> Tuple[Hit, ...]:
    return tuple(Hit(rel, line, kind) for kind in KINDS
                 for _ in range(getattr(counts, kind)))


def find_left(text: str, rel: str, strings: MaskStrings) -> Tuple[Hit, ...]:
    if count_left(text, strings).total == 0:
        return ()
    hits: Tuple[Hit, ...] = ()
    for number, line in enumerate(text.split("\n"), start=1):
        hits = hits + kind_hits(rel, number, count_left(line, strings))
    return hits


def find_in_word(text: str, rel: str,
                 strings: MaskStrings) -> Tuple[Hit, ...]:
    hits: Tuple[Hit, ...] = ()
    for kind, value in named_strings(strings):
        anywhere = re.compile(re.escape(value), re.IGNORECASE)
        if not anywhere.search(text):
            continue
        token = token_pattern(value)
        for number, line in enumerate(text.split("\n"), start=1):
            inside = (len(anywhere.findall(line))
                      - len(token.findall(line)))
            hits = hits + tuple(Hit(rel, number, kind)
                                for _ in range(max(inside, 0)))
    return hits


def path_hits(rels: Sequence[str], strings: MaskStrings) -> Tuple[Hit, ...]:
    hits: Tuple[Hit, ...] = ()
    for rel in rels:
        _, host, user = mask_tokens(rel, strings)
        hits = hits + kind_hits(rel, 0, Counts(host=host, user=user))
    return hits


def second_search(dest: Path, results: Sequence[FileResult],
                  strings: MaskStrings, rels: Sequence[str]
                  ) -> Tuple[Tuple[Hit, ...], Tuple[Hit, ...]]:
    """Search the copies and every path again: (left, in_word)."""
    left = path_hits(rels, strings)
    in_word: Tuple[Hit, ...] = ()
    for result in results:
        if result.status != STATUS_MASKED:
            continue
        text = (dest / result.rel).read_bytes().decode(ENCODING,
                                                       DECODE_ERRORS)
        left = left + find_left(text, result.rel, strings)
        in_word = in_word + find_in_word(text, result.rel, strings)
    return left, in_word


def format_reason(text: str) -> str:
    return text if text and " " not in text else json.dumps(text)


def format_result(result: FileResult) -> str:
    if result.status == STATUS_MASKED and result.counts is not None:
        counts = " ".join(f"{kind}={getattr(result.counts, kind)}"
                          for kind in KINDS)
        return (f"masked file={result.rel} {counts} "
                f"total={result.counts.total}")
    return (f"{result.status} file={result.rel} "
            f"reason={format_reason(result.reason or '')}")


def format_hits(word: str, hits: Sequence[Hit]) -> Tuple[str, ...]:
    rows = tuple(f"{word} file={hit.rel} line={hit.line} kind={hit.kind}"
                 for hit in hits[:LIST_LIMIT])
    more = len(hits) - LIST_LIMIT
    return rows + ((f"{word}_more={more}",) if more > 0 else ())


def summary_lines(results: Sequence[FileResult], left: Sequence[Hit],
                  in_word: Sequence[Hit]) -> Tuple[str, ...]:
    def count(status: str) -> int:
        return sum(1 for result in results if result.status == status)

    total = Counts()
    for result in results:
        total = total.add(result.counts or Counts())
    failed = count(STATUS_ERROR)
    outcome = "error" if failed else ("left" if left else "clean")
    return ((f"files_masked={count(STATUS_MASKED)}",
             f"files_skipped={count(STATUS_SKIPPED)}",
             f"files_failed={failed}")
            + tuple(f"masked_{kind}={getattr(total, kind)}" for kind in KINDS)
            + (f"masked_total={total.total}", f"left_total={len(left)}",
               f"in_word_total={len(in_word)}", f"result={outcome}"))


def format_report(paths: Tuple[Path, Path, Path], strings: MaskStrings,
                  results: Sequence[FileResult], left: Sequence[Hit],
                  in_word: Sequence[Hit]) -> Tuple[str, ...]:
    """Every line of the report. Host and user are masked in every line,
    so that no path printed here shows them."""
    src, dest, mask_file = paths
    lines = ((f"mask_out_version={VERSION}",
              f"src={display_path(str(src))}",
              f"dest={display_path(str(dest))}",
              f"mask_file={display_path(str(mask_file))}",
              f"user_masked={0 if strings.user is None else 1}")
             + tuple(format_result(result) for result in results)
             + format_hits("left", left) + format_hits("in_word", in_word)
             + summary_lines(results, left, in_word))
    return tuple(mask_tokens(line, strings)[0] for line in lines)


def check_paths(src: Path, dest: Path) -> Optional[str]:
    """The usage error for SRC and DEST, or None."""
    if not src.is_dir():
        return f"{display_path(str(src))} is not a directory"
    if dest.exists() or dest.is_symlink():
        return f"{display_path(str(dest))} exists; give a new directory"
    if not dest.parent.is_dir():
        return f"the parent of {display_path(str(dest))} does not exist"
    real_src, real_dest = src.resolve(), dest.resolve()
    if real_dest == real_src or real_src in real_dest.parents:
        return "DEST is inside SRC"
    if real_dest in real_src.parents:
        return "SRC is inside DEST"
    return None


def parse_args(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Make a masked copy of the results of one device.")
    parser.add_argument("src", type=Path, help="directory to copy")
    parser.add_argument("--out", type=Path, required=True,
                        help="new directory for the masked copy")
    parser.add_argument("--mask-file", type=Path,
                        default=Path.home() / "t26s2" / "mask.txt")
    return parser.parse_args(argv)


def mask_tree(src: Path, dest: Path, mask_file: Path,
              strings: MaskStrings) -> Tuple[str, ...]:
    """Copy SRC masked into the new DEST; the report lines."""
    dest.mkdir()
    directories, entries, unlisted = walk(src)
    for rel in directories:
        (dest / rel).mkdir(parents=True, exist_ok=True)
    results = unlisted + tuple(copy_masked(src, dest, rel, strings)
                               for rel in entries)
    left, in_word = second_search(dest, results, strings,
                                  directories + entries)
    lines = format_report((src, dest, mask_file), strings, results, left,
                          in_word)
    # "x": the report is the last file and never replaces a copied one.
    with open(dest / REPORT_NAME, "x", encoding=ENCODING) as report:
        report.write("".join(line + "\n" for line in lines))
    return lines


def main(argv: Optional[Sequence[str]] = None) -> int:
    try:
        args = parse_args(argv)
    except SystemExit as stop:
        return EXIT_OK if stop.code == 0 else EXIT_USAGE
    problem = check_paths(args.src, args.out)
    if problem is not None:
        print(f"error: {problem}", file=sys.stderr)
        return EXIT_USAGE
    try:
        strings = load_mask_strings(args.mask_file)
    except OSError as error:
        print(f"error: {display_path(str(args.mask_file))}: "
              f"{error.strerror}", file=sys.stderr)
        return EXIT_ERROR
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_ERROR
    try:
        lines = mask_tree(args.src, args.out, args.mask_file, strings)
    except OSError as error:
        print(f"error: cannot write {display_path(str(args.out))}: "
              f"{error.strerror}", file=sys.stderr)
        return EXIT_ERROR
    for line in lines:
        print(line)
    return EXIT_OK if lines[-1] == "result=clean" else EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
