"""Runs every check of the project with one command and writes a short test report.

What it runs: the Python tests (the C echo test is one of them), ruff, mypy, the word count of the
Hebrew spec, the right-to-left check, and the planted bugs.
What it writes: one new row in docs/test-reports/history.json (old rows are kept) and a fresh
docs/test-reports/README.md that shows the last run, what changed since the run before, and all runs.

Run: python tools/test_report.py             (everything; Run Tests.bat does this)
     python tools/test_report.py --quick     (skips the planted bugs)
     python tools/test_report.py --no-save   (prints only; used in CI)
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ElementTree
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))  # lets "python tools/test_report.py" import the other tools

from tools import line_budget, planted_bugs, rtl_check, word_count  # noqa: E402

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPORT_DIR = REPO_ROOT / "docs" / "test-reports"
HISTORY_FILE = REPORT_DIR / "history.json"
README_FILE = REPORT_DIR / "README.md"
SLOWER_FACTOR = 1.5  # a suite is called slower when it takes this many times longer than before...
SLOWER_MIN_SECONDS = 1.0  # ...and at least this many seconds longer (small jitter is not news)
SUITE_TIMEOUT_S = 900.0  # no suite may run longer than this
STRESS_RUN_PROPERTY = "stress_run_s"  # TC-STR-1 stores the 1,000-request run's time under this name, s
PAGE_FRAME_PROPERTY = "page_frame_ms"  # TC-WEB-14 stores the race page's mean frame time under this name, ms
MEASURED_NOTES = (  # the measured numbers the python-tests note shows, in this order: (property, its text)
    (STRESS_RUN_PROPERTY, "stress run {} s"),
    (PAGE_FRAME_PROPERTY, "page frame {} ms"),
)
NOTE_GLUE = "; "  # between two parts of one note
Run = dict[str, Any]  # one row of history.json


@dataclass(frozen=True)
class SuiteResult:
    """The outcome of one suite of checks.

    name: the suite's name. ok: True when nothing failed.
    passed, failed, skipped: how many checks. seconds: the run time. note: one short line of detail.
    """

    name: str
    ok: bool
    passed: int
    failed: int
    skipped: int
    seconds: float
    note: str


# ---------------------------------------------------------------------------
# PUBLIC: the history and the report page
# ---------------------------------------------------------------------------


def make_run(suites: list[SuiteResult], when: str, commit: str, mode: str) -> Run:
    """Returns one history row for a finished run.

    suites: the results. when: the time as text. commit: the git commit id, or "none". mode: "all" or "quick".
    """
    return {
        "when": when,
        "commit": commit,
        "mode": mode,
        "ok": all(suite.ok for suite in suites),
        "suites": [asdict(suite) for suite in suites],
    }


def append_run(history_file: Path, run: Run) -> list[Run]:
    """Adds one run to the history file and keeps every earlier run.

    history_file: the JSON file; it is created if missing. run: the row to add.
    Returns the whole history, oldest first.
    """
    history: list[Run] = []
    if history_file.exists():
        history = json.loads(history_file.read_text(encoding="utf-8"))
    history.append(run)
    history_file.parent.mkdir(parents=True, exist_ok=True)
    history_file.write_text(json.dumps(history, indent=2) + "\n", encoding="utf-8")
    return history


def compare_runs(previous: Run, current: Run) -> list[str]:
    """Returns plain lines that say what got worse since the run before.

    previous, current: two history rows.
    Returns an empty list when nothing got worse.
    """
    notes: list[str] = []
    before = {suite["name"]: suite for suite in previous["suites"]}
    for suite in current["suites"]:
        old = before.get(suite["name"])
        if old is None:
            continue
        name = suite["name"]
        if old["ok"] and not suite["ok"]:
            notes.append(f"{name}: failed now, passed in the run before")
        if suite["passed"] < old["passed"]:
            notes.append(f"{name}: fewer checks passed, {old['passed']} before and {suite['passed']} now")
        got_slower = suite["seconds"] > old["seconds"] * SLOWER_FACTOR
        if got_slower and suite["seconds"] - old["seconds"] > SLOWER_MIN_SECONDS:
            notes.append(f"{name}: slower, {old['seconds']:.1f} s before and {suite['seconds']:.1f} s now")
    return notes


def render_readme(history: list[Run]) -> str:
    """Returns the text of the report page for a history.

    history: every run, oldest first; at least one run.
    """
    last = history[-1]
    lines = [
        "# Test reports",
        "",
        "Written by `tools/test_report.py` (double-click `Run Tests.bat`). Do not edit by hand.",
        "Every run adds a row; old rows are kept in `history.json`.",
        "",
        f"## Last run: {_verdict(last)}",
        "",
        f"{last['when']}, commit `{last['commit']}`, mode `{last['mode']}`.",
        "",
        "| Suite | Result | Passed | Failed | Skipped | Seconds | Note |",
        "|---|---|---|---|---|---|---|",
    ]
    for suite in last["suites"]:
        result = "pass" if suite["ok"] else "FAIL"
        lines.append(
            f"| {suite['name']} | {result} | {suite['passed']} | {suite['failed']} | {suite['skipped']} "
            f"| {suite['seconds']:.1f} | {suite['note']} |"
        )
    lines += ["", "## Compared with the run before", ""]
    if len(history) < 2:
        lines.append("- This is the first run.")
    else:
        notes = compare_runs(history[-2], last)
        lines += [f"- {note}" for note in notes] if notes else ["- Nothing got worse."]
    lines += [
        "",
        "## All runs, newest first",
        "",
        "| When | Commit | Mode | Result | Passed | Failed | Seconds |",
        "|---|---|---|---|---|---|---|",
    ]
    for run in reversed(history):
        passed = sum(suite["passed"] for suite in run["suites"])
        failed = sum(suite["failed"] for suite in run["suites"])
        seconds = sum(suite["seconds"] for suite in run["suites"])
        lines.append(
            f"| {run['when']} | `{run['commit']}` | {run['mode']} | {_verdict(run)} "
            f"| {passed} | {failed} | {seconds:.1f} |"
        )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# PUBLIC: the suites
# ---------------------------------------------------------------------------


def run_python_tests(quick: bool = False) -> SuiteResult:
    """Runs pytest on tests/ and returns its counts.

    quick: True leaves out the tests marked slow (BUILD_SPEC 12); the note says how many.
    """
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="test_report_") as temp_dir:
        result_file = Path(temp_dir) / "pytest.xml"
        command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
        command.append(f"--junitxml={result_file}")
        if quick:
            command += ["-m", "not slow"]
        done = subprocess.run(
            command,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=SUITE_TIMEOUT_S,
            cwd=REPO_ROOT,
            check=False,
        )
        seconds = time.monotonic() - started
        if not result_file.exists():
            return SuiteResult(
                "python tests", False, 0, 1, 0, seconds, "pytest did not run: " + _last_line(done)
            )
        suite = ElementTree.parse(result_file).getroot().find("testsuite")
    assert suite is not None
    failed = int(suite.get("failures", "0")) + int(suite.get("errors", "0"))
    skipped = int(suite.get("skipped", "0"))
    passed = int(suite.get("tests", "0")) - failed - skipped
    note = "" if failed == 0 else _first_failure(done.stdout)
    left_out = re.search(r"(\d+) deselected", done.stdout)
    if quick and left_out is not None and note == "":
        note = f"{left_out.group(1)} slow tests left out (--quick)"
    note = join_notes([note, measured_note(suite)])
    return SuiteResult("python tests", done.returncode == 0, passed, failed, skipped, seconds, note)


def measured_note(suite: ElementTree.Element) -> str:
    """Returns the numbers that tests measured and stored in a pytest JUnit test suite as properties, in
    the order of MEASURED_NOTES: "stress run N s" (TC-STR-1, the 1,000-request run) and "page frame N ms"
    (TC-WEB-14, the race page's mean frame time, PLAN M3); "" when there are none (--quick leaves both
    out, they are slow tests).

    suite: the <testsuite> element of the JUnit file.
    """
    properties = suite.find("properties")
    if properties is None:
        return ""
    stored = {item.get("name"): item.get("value") for item in properties.findall("property")}
    parts = [text.format(stored[name]) for name, text in MEASURED_NOTES if name in stored]
    return join_notes(parts)


def join_notes(parts: list[str]) -> str:
    """Returns the non-empty parts of a note joined into one line. parts: the parts, in order."""
    return NOTE_GLUE.join(part for part in parts if part != "")


def run_command_suite(name: str, command: list[str]) -> SuiteResult:
    """Runs one command that passes or fails as a whole (ruff, mypy).

    name: the suite's name. command: the words of the command.
    """
    started = time.monotonic()
    done = subprocess.run(
        command,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=SUITE_TIMEOUT_S,
        cwd=REPO_ROOT,
        check=False,
    )
    seconds = time.monotonic() - started
    ok = done.returncode == 0
    return SuiteResult(name, ok, 1 if ok else 0, 0 if ok else 1, 0, seconds, "" if ok else _last_line(done))


def run_word_count() -> SuiteResult:
    """Counts the prose words of the spec files against the limit."""
    started = time.monotonic()
    files = word_count.find_spec_files(word_count.DEFAULT_DOCS_DIR)
    total = sum(word_count.count_prose_words(path.read_text(encoding="utf-8")) for path in files)
    ok = bool(files) and total <= word_count.WORD_LIMIT
    note = f"{total} of {word_count.WORD_LIMIT} prose words in {len(files)} spec files"
    return SuiteResult(
        "docs: word count", ok, 1 if ok else 0, 0 if ok else 1, 0, time.monotonic() - started, note
    )


def run_rtl_check() -> SuiteResult:
    """Runs the right-to-left check on the Hebrew documents."""
    started = time.monotonic()
    documents = rtl_check.find_documents(REPO_ROOT)
    problems = sum(len(rtl_check.check_text(path.read_text(encoding="utf-8"))) for path in documents)
    note = f"{problems} problems in {len(documents)} documents"
    return SuiteResult(
        "docs: right-to-left", problems == 0, len(documents), problems, 0, time.monotonic() - started, note
    )


def run_line_budget() -> SuiteResult:
    """Counts the code lines of every folder against its budget (decision D34)."""
    started = time.monotonic()
    counts = [(budget, line_budget.count_budget(budget)) for budget in line_budget.BUDGETS]
    over = [budget.label for budget, count in counts if count > budget.limit]
    shown = ", ".join(f"{budget.label} {count}/{budget.limit}" for budget, count in counts if count > 0)
    note = shown + (f"; OVER: {', '.join(over)}" if over else "")
    passed = len(counts) - len(over)
    return SuiteResult("code-line budgets", not over, passed, len(over), 0, time.monotonic() - started, note)


def run_planted_bugs() -> SuiteResult:
    """Plants every known bug and counts how many were caught."""
    started = time.monotonic()
    results = planted_bugs.run_all(REPO_ROOT)
    caught = sum(1 for result in results if result.caught)
    missed = [result.bug_id for result in results if not result.caught]
    note = f"{caught} of {len(results)} planted bugs caught" + (
        f"; missed: {', '.join(missed)}" if missed else ""
    )
    return SuiteResult("planted bugs", not missed, caught, len(missed), 0, time.monotonic() - started, note)


def main(argv: list[str] | None = None) -> int:
    """Runs the suites, prints a table, and saves the report unless told not to.

    argv: command-line words, or None for the real command line.
    Returns 0 when every suite passed, 1 otherwise.
    """
    parser = argparse.ArgumentParser(description="Run every check and write the test report.")
    parser.add_argument("--quick", action="store_true", help="skip the slow tests and the planted bugs")
    parser.add_argument("--no-save", action="store_true", help="print only; do not write the report files")
    args = parser.parse_args(argv)

    suites = [
        run_python_tests(quick=args.quick),
        run_command_suite(
            "lint (ruff)", [sys.executable, "-m", "ruff", "check", "tools", "tests", "sim", "allocator"]
        ),
        run_command_suite("types (mypy)", [sys.executable, "-m", "mypy"]),
        run_word_count(),
        run_rtl_check(),
        run_line_budget(),
    ]
    if not args.quick:
        suites.append(run_planted_bugs())
    when = datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z")
    run = make_run(suites, when=when, commit=_git_commit(), mode="quick" if args.quick else "all")

    for suite in suites:
        result = "pass" if suite.ok else "FAIL"
        print(
            f"  {result:4}  {suite.name:22} {suite.passed:3d} passed {suite.failed:3d} failed"
            f"  {suite.seconds:6.1f} s  {suite.note}"
        )
    print(f"test report: {_verdict(run)}")
    if not args.no_save:
        history = append_run(HISTORY_FILE, run)
        README_FILE.write_text(render_readme(history), encoding="utf-8")
        print(f"saved: {README_FILE.relative_to(REPO_ROOT)} ({len(history)} runs in the history)")
    return 0 if run["ok"] else 1


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def _verdict(run: Run) -> str:
    """Returns "GREEN" or "RED" for a history row."""
    return "GREEN" if run["ok"] else "RED"


def _last_line(done: subprocess.CompletedProcess[str]) -> str:
    """Returns the last non-empty output line of a finished command, for a short note."""
    lines = [line.strip() for line in (done.stdout + "\n" + done.stderr).splitlines() if line.strip()]
    return lines[-1] if lines else f"exit code {done.returncode}"


def _first_failure(pytest_output: str) -> str:
    """Returns the first "FAILED ..." line of pytest's output, which names the failing test."""
    for line in pytest_output.splitlines():
        if line.startswith(("FAILED", "ERROR")):
            return line.split(" - ")[0]
    return "see the pytest output"


def _git_commit() -> str:
    """Returns the short id of the current git commit, or "none" outside a git repo."""
    try:
        done = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            cwd=REPO_ROOT,
            check=False,
        )
    except OSError:
        return "none"
    return done.stdout.strip() if done.returncode == 0 and done.stdout.strip() else "none"


if __name__ == "__main__":
    sys.exit(main())
