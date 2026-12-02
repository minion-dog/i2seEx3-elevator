"""Tests for tools/planted_bugs.py: a planted bug must be caught by the test listed for it.

Run: python -m pytest tests/test_planted_bugs.py
     python -m pytest tests/test_planted_bugs.py -m "not slow"   (leaves out the one C bug run)
"""

import hashlib
import re
from pathlib import Path

import pytest

from tools import planted_bugs

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
AREAS = {  # the five areas of PLAN M2b "Check, planted bugs", by the file a bug changes
    "sim/motion.py": "motion",
    "sim/engine.py": "engine",
    "sim/elevator_machine.py": "elevator rules",
    "sim/contract_io.py": "contract adapter",
    "allocator/core/methods.c": "C cost code",
    "allocator/core/model.c": "C cost code",
}
LEAST_PER_AREA = 2  # PLAN M2b: at least 2 planted bugs in each area
LEAST_BUILDER_BUGS = 10  # PLAN M2b: at least 10 planted bugs by the builders
TEST_DEFINITION = "def {name}("  # how a test function starts in its file


# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


def test_tc_tool_5_every_planted_bug_names_text_that_exists_once() -> None:
    """TC-TOOL-5: each bug's original text is in its file exactly once, so the plant cannot miss."""
    for bug in planted_bugs.BUGS:
        content = (REPO_ROOT / bug.file).read_text(encoding="utf-8")
        assert content.count(bug.original) == 1, f"{bug.bug_id}: original text not found once in {bug.file}"


def test_tc_tool_6_first_planted_bug_is_caught_and_real_files_stay_unchanged() -> None:
    """TC-TOOL-6: PB-1 (a changed contract file) is caught by TC-CON-1, in a copy; the repo is untouched."""
    bug = planted_bugs.BUGS[0]
    before = hashlib.sha256((REPO_ROOT / bug.file).read_bytes()).hexdigest()

    result = planted_bugs.run_bug(bug, REPO_ROOT)

    assert result.caught, result.detail
    assert bug.test_name in result.detail
    assert hashlib.sha256((REPO_ROOT / bug.file).read_bytes()).hexdigest() == before


def test_tc_tool_30_the_builders_plant_at_least_two_bugs_in_each_area_of_m2b() -> None:
    """TC-TOOL-30: at least 10 bugs in the five areas of PLAN M2b, at least 2 in each; every id is new."""
    ids = [bug.bug_id for bug in planted_bugs.BUGS]
    assert len(ids) == len(set(ids)), "a bug id is used twice"
    counts: dict[str, int] = {}
    for area in AREAS.values():
        counts[area] = 0
    for bug in planted_bugs.BUGS:
        if bug.file in AREAS:
            counts[AREAS[bug.file]] += 1
    assert sum(counts.values()) >= LEAST_BUILDER_BUGS, counts
    for area in sorted(counts):
        assert counts[area] >= LEAST_PER_AREA, f"{area}: only {counts[area]} planted bugs"


def test_tc_tool_31_each_planted_bug_changes_one_line_and_names_a_real_test() -> None:
    """TC-TOOL-31: a bug changes exactly one line of its file, and its test file defines its test."""
    for bug in planted_bugs.BUGS:
        old_lines = bug.original.split("\n")
        new_lines = bug.planted.split("\n")
        assert len(old_lines) == len(new_lines), f"{bug.bug_id}: the planted text adds or drops lines"
        changed = 0
        for old, new in zip(old_lines, new_lines, strict=True):
            if old != new:
                changed += 1
        assert changed == 1, f"{bug.bug_id}: {changed} lines change, not 1"
        test_text = (REPO_ROOT / bug.test_file).read_text(encoding="utf-8")
        assert TEST_DEFINITION.format(name=bug.test_name) in test_text, f"{bug.bug_id}: no {bug.test_name}"
        assert re.fullmatch(r"test_tc_[a-z]+_\d+[a-z]?_\w+", bug.test_name), bug.test_name


@pytest.mark.slow
def test_tc_tool_32_a_planted_c_bug_is_rebuilt_and_caught_in_the_copy() -> None:
    """TC-TOOL-32: a bug in the C cost code is built fresh in the copy and caught by the C unit tests."""
    c_bugs = [bug for bug in planted_bugs.BUGS if bug.file == "allocator/core/methods.c"]
    assert len(c_bugs) > 0

    result = planted_bugs.run_bug(c_bugs[0], REPO_ROOT)

    assert result.caught, result.detail
