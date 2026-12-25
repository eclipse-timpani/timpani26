# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT
"""
Tests of what the target verification tools say about their own state:
the README against the source commit the runner pins
(r_config.CODE_COMMIT, its value is tested in test_r_config.py), the
"State" paragraph of the README, and that no file of the tools sends a
reader to a commit or branch that is not on the remote.

The README may name the old pin only as history: in the "State" paragraph
and in sections 13 and 14. No file names a branch of issue #53. The
sentences of the "State" paragraph about the host tests and the target
runs are not tested: they change with every target run.

Run from the TIMPANI root:
    .venv/bin/python -m pytest scripts/tests -v
"""

import os
import re
import sys
from pathlib import Path

SCRIPTS_DIR = Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS_DIR = SCRIPTS_DIR / "target-verify"
TESTS_DIR = SCRIPTS_DIR / "tests"
sys.path.insert(0, str(TOOLS_DIR))

import r_config  # noqa: E402  (path set above)

README = TOOLS_DIR / "README.md"
# The source of the last target run (2026-12-14): an integration commit
# whose branch is deleted, so nobody can fetch it.
OLD_PIN7 = "6d81e41"
STATE_START = "**State"
PARAGRAPH_END = "\n\n"
FIRST_SECTION = "## 1. Rules"
# The README sections that are history and may name the old pin: the tool
# changes after the first P1 run, and "History and commit names".
HISTORY_SECTIONS = ("## 13. ", "## 14. ")
SECTION_RE = re.compile(r"^## ", re.MULTILINE)
# Every branch name of issue #53 ("<type>/53-<name>"), not only the deleted
# ones: the branches the tools were written on are deleted on the remote,
# and the branch of a pull request is deleted when it is merged.
ISSUE_53_BRANCH_RE = re.compile(
    r"\b(?:verify|chore|feat|tools|fix|docs)/53-")
SCANNED_SUFFIXES = (".py", ".sh", ".yaml", ".md")
# Under scripts/tests but not part of the tools (in develop_1.0 before
# them): a change there must not fail these tests.
NOT_TOOLS = (TESTS_DIR / "phase0", TESTS_DIR / "test_mock_pullpiri.py")


def readme_text() -> str:
    return README.read_text(encoding="utf-8")


def state_paragraph() -> str:
    """The "State" paragraph of the README, joined into one line."""
    text = readme_text()
    start = text.index(STATE_START)
    return " ".join(text[start:text.index(PARAGRAPH_END, start)].split())


def section_end(text: str, start: int) -> int:
    """Where the section that starts at `start` ends: the next "## "
    heading, or the end of the text."""
    following = SECTION_RE.search(text, start + 1)
    return len(text) if following is None else following.start()


def without_section(text: str, heading: str) -> str:
    start = text.index("\n" + heading) + 1
    return text[:start] + text[section_end(text, start):]


def readme_without_history() -> str:
    """The README without the parts that may name the old pin."""
    text = readme_text()
    start = text.index(STATE_START)
    text = text[:start] + text[text.index(PARAGRAPH_END, start):]
    for heading in HISTORY_SECTIONS:
        text = without_section(text, heading)
    return text


def is_tool_file(path: Path) -> bool:
    return not any(other == path or other in path.parents
                   for other in NOT_TOOLS)


def tool_files():
    """Every code, data and text file of the tools and of their tests,
    except the README (tested with its history parts taken out) and this
    file (it has to name the old pin)."""
    skipped = (Path(os.path.abspath(__file__)), README)
    files = [path for root in (TOOLS_DIR, TESTS_DIR)
             for path in sorted(root.rglob("*"))
             if path.suffix in SCANNED_SUFFIXES and path not in skipped
             and is_tool_file(path)]
    assert files
    return files


def files_matching(pattern) -> list:
    return [str(path.relative_to(SCRIPTS_DIR)) for path in tool_files()
            if pattern.search(path.read_text(encoding="utf-8"))]


# ------------------------------------------------------------------ the pin

def test_readme_tells_the_operator_to_check_out_the_pinned_commit():
    assert f"detached at {r_config.CODE_COMMIT}" in readme_text()


def test_readme_names_the_commit_of_each_source_tree():
    text = readme_text()

    for tree in r_config.SOURCE_TREES.values():
        assert f"`{tree.commit}`" in text


def test_readme_run_names_carry_the_short_form_of_the_pin():
    text = readme_text()

    assert f"<device>_{r_config.CODE_COMMIT7}_<case>_<rep>" in text
    assert f"_{OLD_PIN7}_" not in text


# -------------------------------------------------------- the state paragraph

def test_readme_state_comes_before_the_first_numbered_section():
    text = readme_text()

    assert text.count(STATE_START) == 1
    assert text.index(STATE_START) < text.index(FIRST_SECTION)


def test_readme_state_names_the_baseline():
    state = state_paragraph()

    assert "`develop_1.0`" in state
    assert f"`{r_config.CODE_COMMIT7}`" in state


# ------------------------------------------- nothing that cannot be fetched

def test_no_tool_or_test_file_names_the_old_pin():
    assert files_matching(re.compile(re.escape(OLD_PIN7))) == []


def test_readme_names_the_old_pin_only_as_history():
    assert OLD_PIN7 not in readme_without_history()


def test_scan_reads_the_tools_and_their_tests_and_no_other_suite():
    scanned = [str(path.relative_to(SCRIPTS_DIR)) for path in tool_files()]

    assert "target-verify/r_config.py" in scanned
    assert "tests/test_r_config.py" in scanned
    assert not any(name.startswith("tests/phase0/") for name in scanned)
    assert "tests/test_mock_pullpiri.py" not in scanned


def test_no_tool_file_names_a_branch_of_issue_53():
    assert files_matching(ISSUE_53_BRANCH_RE) == []
    assert ISSUE_53_BRANCH_RE.search(readme_text()) is None
