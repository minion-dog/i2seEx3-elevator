"""Plants known bugs, one at a time, in a copy of the project and checks that a test catches each one.

Why: the teacher's rule is that tests must find and locate a planted bug. A test suite that stays
green with a bug inside is not protecting anything.

How: for every bug in BUGS the whole project is copied to a temporary folder, one line is changed
there, and the test listed for that bug is run in the copy. The real files are never changed.
Every milestone adds its own bugs to BUGS (PLAN M2b asks for at least 10).

Run: python tools/planted_bugs.py
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
TEST_TIMEOUT_S = 120.0  # one planted-bug test run never needs longer than this
PYTEST_FAILED = 1  # pytest's exit code for "tests ran and some failed"
NOT_COPIED = (
    ".git",
    ".venv",
    ".python",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "build",
    "out",
    ".pio",
)


@dataclass(frozen=True)
class PlantedBug:
    """One known bug and the test that must catch it.

    bug_id: a short id, like "PB-1". what: what the bug breaks, in plain words.
    file: the file to change, relative to the repo root. original: text that is in the file exactly once.
    planted: the text that replaces it. test_file, test_name: the test that must fail.
    """

    bug_id: str
    what: str
    file: str
    original: str
    planted: str
    test_file: str
    test_name: str


BUGS: tuple[PlantedBug, ...] = (
    PlantedBug(
        bug_id="PB-1",
        what="someone edits a class contract file (the seed of the example)",
        file="contract/example.config.json",
        original='"seed": 42,',
        planted='"seed": 43,',
        test_file="tests/test_contract_files.py",
        test_name="test_tc_con_1_contract_file_matches_its_pinned_hash",
    ),
    PlantedBug(
        bug_id="PB-2",
        what="the word count starts counting table rows as prose",
        file="tools/word_count.py",
        original='if stripped.startswith("|"):',
        planted='if stripped.startswith("||"):',
        test_file="tests/test_word_count.py",
        test_name="test_tc_doc_2_tables_code_blocks_and_tags_are_not_counted",
    ),
)


# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BugResult:
    """What happened when one bug was planted.

    bug_id: the bug's id. caught: True if its test failed. detail: one line that names the failing test.
    """

    bug_id: str
    caught: bool
    detail: str


def run_bug(bug: PlantedBug, repo_root: Path = REPO_ROOT) -> BugResult:
    """Plants one bug in a temporary copy of the project and runs the test listed for it.

    bug: the bug to plant. repo_root: the project to copy; it is only read.
    Returns whether the test caught the bug, with the line that names the failing test.
    """
    with tempfile.TemporaryDirectory(prefix="planted_bug_", ignore_cleanup_errors=True) as temp_dir:
        copy_root = Path(temp_dir) / "project"
        shutil.copytree(repo_root, copy_root, ignore=shutil.ignore_patterns(*NOT_COPIED))
        target = copy_root / bug.file
        # newline="" keeps every line end as it is, so only the planted text differs.
        with target.open(encoding="utf-8", newline="") as handle:
            content = handle.read()
        if content.count(bug.original) != 1:
            return BugResult(
                bug.bug_id, False, f"cannot plant: the original text is not in {bug.file} exactly once"
            )
        with target.open("w", encoding="utf-8", newline="") as handle:
            handle.write(content.replace(bug.original, bug.planted))
        done = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                bug.test_file,
                "-k",
                bug.test_name,
            ],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=TEST_TIMEOUT_S,
            cwd=copy_root,
            check=False,
        )
    failed_lines = [
        line for line in done.stdout.splitlines() if line.startswith("FAILED") and bug.test_name in line
    ]
    if done.returncode == PYTEST_FAILED and failed_lines:
        return BugResult(
            bug.bug_id, True, "caught by " + failed_lines[0].removeprefix("FAILED ").split(" - ")[0]
        )
    return BugResult(
        bug.bug_id, False, f"NOT caught: {bug.test_name} did not fail (pytest exit code {done.returncode})"
    )


def run_all(repo_root: Path = REPO_ROOT) -> list[BugResult]:
    """Plants every bug of BUGS, one after another.

    repo_root: the project to copy.
    Returns one result per bug, in the order of BUGS.
    """
    return [run_bug(bug, repo_root) for bug in BUGS]


def main() -> int:
    """Prints one line per planted bug.

    Returns 0 when every bug was caught, 1 otherwise.
    """
    results = run_all()
    for bug, result in zip(BUGS, results, strict=True):
        print(f"  {bug.bug_id}: {bug.what}")
        print(f"        {result.detail}")
    caught = sum(1 for result in results if result.caught)
    verdict = "PASS" if caught == len(results) else "FAIL"
    print(f"planted bugs: {verdict}, {caught} of {len(results)} caught")
    return 0 if caught == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
