"""Tests for tools/planted_bugs.py: a planted bug must be caught by the test listed for it.

Run: python -m pytest tests/test_planted_bugs.py
"""

import hashlib
from pathlib import Path

from tools import planted_bugs

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent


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
