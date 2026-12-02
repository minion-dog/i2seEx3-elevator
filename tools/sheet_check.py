"""Prints the 12 items of the assignment sheet, each with the files and tests that cover it (PLAN section 12).

Why: the hand-in must show where each item of the sheet is met, and a claim must rest on a check that
passes (PLAN M5). Item 11, the ESP32, is OPEN until the real board ran: only the file board-report.txt
at the repo root, written by the board check on a real board, closes it (D35). This tool never claims it.

For each item: every named file must exist and every named test (FILE::TEST-ID) must be defined. By
default the named tests are then run (one pytest per item) and the item is "pass" only when they pass
and none was skipped. With --no-run the tool only checks that the evidence exists ("found").
Item 9, the testing, also needs the saved test report (docs/test-reports/history.json, written by
tools/test_report.py): its last run must be green, of every suite (not --quick), and must have run at
least as many python tests as tests/ defines now. So a red suite or a report older than the tests
cannot hide behind "0 failing".

Run: python tools/sheet_check.py                 (runs the named tests; a few seconds)
     python tools/sheet_check.py --no-run        (checks only that the files and tests exist)
     python tools/sheet_check.py --board-report FILE   (another place for the board report, for tests)
     python tools/sheet_check.py --test-report FILE    (another saved test report, for tests)
Exit code 0 when every item but 11 is covered (and 11 too once the board report exists), 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
BOARD_REPORT = "board-report.txt"  # written by the board check on a real board; closes item 11 (D35)
ANSWERS_EQUAL = "answers equal: yes"  # the board report's words for a channel whose replies equal the PC's
ANSWERS_DIFFER = "answers equal: no"  # ... and for one that differs or stayed silent
BOARD_ITEM = 11  # the item that waits for the real board
TEST_REPORT = REPO_ROOT / "docs" / "test-reports" / "history.json"  # written by tools/test_report.py
REPORT_ITEM = 9  # the testing item, which also needs that report
TEST_DEFINITION = re.compile(r"^def test_", re.M)  # one test function of tests/
TEST_WAIT_S = 900.0  # the longest the tests of one item may take, seconds
TITLE_WIDTH = 28  # characters of the item's title column
SEPARATOR = ", "  # between the entries of an item (no file name holds a comma)
ITEMS = (  # (item, title, its files and FILE::TEST-ID entries, separated by SEPARATOR)
    (1, "Repo", "README.md, Run Demo.bat, Setup.bat, Run Tests.bat, tests/test_starters.py::TC-BAT-4"),
    (2, "Optimization problem", "docs/02_PROBLEM.md, tests/test_metrics.py::TC-MET-1"),
    (
        3,
        "High-level design",
        "docs/03_DESIGN.md, tests/test_handin.py::TC-DOC-26, tests/test_adapter_only.py::TC-CON-27",
    ),
    (
        4,
        "Low-level design",
        "docs/03_DESIGN.md, tests/test_handin.py::TC-DOC-25, tests/test_names.py::TC-X-40",
    ),
    (
        5,
        "Allocation method",
        "allocator/core/methods.c, tests/test_lat.py::TC-LAT-2, tests/test_lat.py::TC-LAT-13",
    ),
    (
        6,
        "Simulation parameters, JSON",
        "sim/contract_io.py, tests/test_contract_files.py::TC-CON-3b, tests/test_scenario.py::TC-GEN-2",
    ),
    (
        7,
        "Request list and generator",
        "sim/generator.py, tests/test_contract_io.py::TC-CON-12, tests/test_generator.py::TC-GEN-14",
    ),
    (
        8,
        "Simulation and GUI",
        "web/app.js, docs/demo/index.html, tests/test_engine.py::TC-ENG-1, tests/test_page.py::TC-WEB-4",
    ),
    (
        9,
        "Testing strategy",
        "docs/05_TESTING.md, tests/test_planted_bugs.py::TC-TOOL-31, tests/test_line_budget.py::TC-TOOL-13",
    ),
    (
        10,
        "Output format",
        "sim/recording.py, tests/test_recording.py::TC-REC-1, tests/test_recording.py::TC-REC-2",
    ),
    (
        11,
        "ESP over BLE or Wi-Fi",
        "allocator/esp32/src/main.cpp, tools/flash_board.py, tests/test_board_firmware.py::TC-BRD-11",
    ),
    (12, "Conclusion", "docs/06_CONCLUSION.md, tools/make_conclusion.py, tests/test_handin.py::TC-DOC-23"),
)


# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


def test_node(entry: str) -> str | None:
    """Returns the pytest node id of a FILE::TEST-ID entry, or None when the file defines no such test.

    entry: for example tests/test_lat.py::TC-LAT-2, whose test function starts test_tc_lat_2_.
    """
    path, _, test_id = entry.partition("::")
    prefix = "test_" + test_id.lower().replace("-", "_") + "_"
    found = re.search(rf"^def ({prefix}\w*)\(", (REPO_ROOT / path).read_text(encoding="utf-8"), re.M)
    if found is None:
        return None
    return path + "::" + found.group(1)


def missing_evidence(evidence: tuple[str, ...]) -> list[str]:
    """Returns the files that do not exist and the tests that are not defined, of one item.

    evidence: repo-relative paths, and tests written as FILE::TEST-ID.
    """
    missing: list[str] = []
    for entry in evidence:
        path = entry.partition("::")[0]
        if not (REPO_ROOT / path).is_file():
            missing.append(path)
        elif "::" in entry and test_node(entry) is None:
            missing.append(entry)
    return missing


def defined_tests() -> int:
    """Returns how many test functions the files tests/test_*.py define (a parametrized one counts once)."""
    count = 0
    for path in sorted((REPO_ROOT / "tests").glob("test_*.py")):
        count += len(TEST_DEFINITION.findall(path.read_text(encoding="utf-8")))
    return count


def report_problem(history: Path) -> str | None:
    """Returns why the saved test report does not cover today's tests, or None when it does.

    history: history.json of tools/test_report.py; its last row is the last saved run.
    """
    if not history.is_file():
        return "no saved test report"
    last = json.loads(history.read_text(encoding="utf-8"))[-1]
    if not last["ok"] or last["mode"] != "all":
        return f"the saved test report of {last['when']} is not a green run of every suite"
    python = [suite for suite in last["suites"] if suite["name"] == "python tests"][0]
    ran = python["passed"] + python["failed"] + python["skipped"]
    if ran < defined_tests():
        return f"the saved test report of {last['when']} ran {ran} tests, fewer than defined now"
    return None


def board_answers_equal(path: Path) -> bool:
    """Returns True when a board report says the answers are equal on every channel it tried.

    path: board-report.txt, as tools/flash_board.py writes it: one line per channel with "answers equal:".
    A report with no such line, or with one "answers equal: no", does not close item 11.
    """
    text = path.read_text(encoding="utf-8", errors="replace")
    return ANSWERS_EQUAL in text and ANSWERS_DIFFER not in text


def main(argv: list[str] | None = None) -> int:
    """Prints one line per sheet item and a summary line.

    argv: command-line words, or None for the real command line.
    Returns 0 when every item but the board's is covered (the board's too once its report exists), else 1.
    """
    parser = argparse.ArgumentParser(description="Print the sheet coverage of PLAN section 12.")
    parser.add_argument("--no-run", action="store_true", help="only check that the evidence exists")
    parser.add_argument(
        "--board-report", type=Path, default=REPO_ROOT / BOARD_REPORT, help="the board report"
    )
    parser.add_argument("--test-report", type=Path, default=TEST_REPORT, help="the saved test report")
    args = parser.parse_args(argv)
    report = report_problem(args.test_report)
    covered = 0
    bad = 0
    for number, title, listed in ITEMS:
        evidence = tuple(listed.split(SEPARATOR))
        missing = missing_evidence(evidence)
        tests = [entry for entry in evidence if "::" in entry]
        if len(missing) > 0:
            status = "MISSING " + ", ".join(missing)
        elif number == REPORT_ITEM and report is not None:
            status = "FAIL    " + report
        elif number == BOARD_ITEM and not args.board_report.is_file():
            status = "OPEN    until a real board ran and wrote " + BOARD_REPORT
        elif number == BOARD_ITEM and not board_answers_equal(args.board_report):
            status = "FAIL    the board report does not say that the board's answers equal the PC's"
        elif args.no_run:
            status = "found  "
        elif _passes([str(test_node(entry)) for entry in tests]):
            status = "pass   "
        else:
            status = "FAIL    one of: " + ", ".join(tests)
        if status.startswith(("pass", "found")):
            covered += 1
        elif not status.startswith("OPEN"):
            bad += 1
        print(f"{number:>3}  {title:<{TITLE_WIDTH}} {status}  {listed}")
    still_open = len(ITEMS) - covered - bad
    print(f"sheet coverage: {covered} of {len(ITEMS)} items covered, {still_open} OPEN, {bad} failing")
    if bad > 0:
        return 1
    return 0


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def _passes(tests: list[str]) -> bool:
    """Runs the named tests in one pytest and returns True when they all pass and none was skipped
    (a skipped test proves nothing). tests: pytest node ids, relative to the repo.
    """
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *tests],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=TEST_WAIT_S,
        check=False,
    )
    return done.returncode == 0 and "skipped" not in done.stdout


if __name__ == "__main__":
    sys.exit(main())
