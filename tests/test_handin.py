"""Tests of the hand-in (PLAN M5): the README, the conclusion, the by-hand sheet, the sheet coverage and
the design document against the code.

- TC-DOC-20: README.md is short, names the team, shows one real picture, the three CI badges and the 12
  sheet items, with item 11 OPEN.
- TC-DOC-21: the README's result table equals the numbers block of docs/06_CONCLUSION.md.
- TC-DOC-22 (slow): tools/make_conclusion.py, run on a copy of docs/06_CONCLUSION.md after a fresh
  `python -m sim compare`, leaves the copy unchanged: every number in the conclusion equals a fresh run.
- TC-DOC-23: the numbers block is made from a comparison as asked, and only the text between the marks
  is replaced.
- TC-DOC-24 (slow): every number in the tables of docs/07_BY_HAND.md equals a run of byhand_4_floors
  with both methods: the stops, the results, Nearest elevator's distances and Least added time's costs.
- TC-DOC-25: every class and public method that docs/03_DESIGN.md names is found in the code.
- TC-DOC-26: docs/03_DESIGN.md has exactly one class diagram and one sequence diagram as Mermaid blocks.
- TC-DOC-27: tools/sheet_check.py prints the 12 items: 11 covered, item 11 OPEN until board-report.txt
  exists; with a board report given it counts 12.
- TC-DOC-28 (slow): tools/sheet_check.py also runs the named tests, and they pass.
- TC-DOC-29: the hand-in documents keep the words of the glossary and claim no approval.

Run: python -m pytest tests/test_handin.py          (-m "not slow" leaves TC-DOC-22, 24 and 28 out)
"""

import csv
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tools import make_conclusion, sheet_check

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
README = REPO_ROOT / "README.md"
CONCLUSION = REPO_ROOT / "docs" / "06_CONCLUSION.md"
BY_HAND = REPO_ROOT / "docs" / "07_BY_HAND.md"
DESIGN = REPO_ROOT / "docs" / "03_DESIGN.md"
README_MAX_LINES = 120  # the README's own limit (PLAN M5: a short README)
PICTURE_MAX_BYTES = 600_000  # the README's picture stays small enough for a quick page load
TEAM_LINE = "Maor and Noam, Ariel University, Introduction to Software Engineering, Ex3"
WORKFLOWS = ("tests", "windows", "firmware")  # the CI workflows whose badges the README shows
SHEET_ITEMS = 12  # the items of the assignment sheet (PLAN section 12)
BOARD_ITEM = 11  # the ESP32 item: OPEN until a real board ran (D35)
COMMAND_WAIT_S = 600.0  # the longest one command of these tests may take, seconds
NUMBER_TOLERANCE = 0.005  # a number written with 2 decimals equals the run within this
BY_HAND_SCENARIO = "byhand_4_floors"
NEAREST = "nearest_elevator"
LAT = "least_added_time"
MARK = re.compile(r"^<!-- byhand: (\w+) -->$")  # the line before each checked table of the by-hand sheet
BACKTICKED = re.compile(r"`([^`]+)`")
CALL = re.compile(r"^(\w+)\(")  # a method named with its parameters, like `assign(p, t)`
CLASS_NAME = re.compile(r"^[A-Z][A-Za-z0-9]+$")  # a Python class name
DESIGN_SECTIONS = ("המודולים", "תכנון מפורט: צד Python", "תכנון מפורט: צד C")  # the design's tables of names
PY_ROOTS = ("sim", "allocator/twin")  # where the Python classes of the design live
C_ROOTS = ("allocator/core", "allocator/host")  # where the C functions of the design live
# Words the hand-in must not use: the glossary's "Not" words and hype (the owner's taste, PLAN section 7).
BANNED_WORDS = re.compile(
    r"\b(car|cars|cab|lift|revolutionary|powerful|seamless|approved|signed off)\b", re.IGNORECASE
)
BANNED_HEBREW = ("אישר", "אישרו", "חתם")  # "approved", "signed": nobody's approval is claimed
NO_EMOJI = re.compile("[\U0001f000-\U0001faff☀-➿]")  # pictographs and dingbats


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def run_sim(arguments: list[str], out: Path) -> None:
    """Runs `python -m sim` with the given words, its default output in out (D48); fails on an error.

    arguments: the words after `python -m sim`. out: a folder of the test.
    """
    settings = dict(os.environ)
    settings["EX3_OUT"] = str(out)
    done = subprocess.run(
        [sys.executable, "-m", "sim", *arguments],
        cwd=REPO_ROOT,
        env=settings,
        capture_output=True,
        text=True,
        timeout=COMMAND_WAIT_S,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr


def marked_tables(text: str) -> dict[str, list[list[str]]]:
    """Returns the rows of every table that follows a `<!-- byhand: NAME -->` line, by NAME.

    text: a Markdown document. Each row is its cells, stripped, backticks removed; the header and the
    separator row are left out.
    """
    tables: dict[str, list[list[str]]] = {}
    lines = text.splitlines()
    for index, line in enumerate(lines):
        found = MARK.match(line.strip())
        if found is None:
            continue
        rows: list[list[str]] = []
        for row in lines[index + 1 :]:
            stripped = row.strip()
            if stripped == "" and len(rows) == 0:
                continue
            if not stripped.startswith("|"):
                break
            rows.append([cell.strip().replace("`", "") for cell in stripped.strip("|").split("|")])
        tables[found.group(1)] = rows[2:]
    return tables


def numbers_of(text: str) -> list[float]:
    """Returns every number in a text, in order. text: any text."""
    return [float(found) for found in re.findall(r"-?\d+(?:\.\d+)?", text)]


def result_rows(text: str, buildings: list[str]) -> list[tuple[str, list[float]]]:
    """Returns the rows of the result table: the building id and the numbers of each row naming one.

    text: a document. buildings: the building ids of the comparison.
    """
    rows: list[tuple[str, list[float]]] = []
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip().replace("`", "") for cell in line.strip("|").split("|")]
        if len(cells) < 4:
            continue
        named = [building for building in buildings if building in cells[0]]
        if len(named) == 1:
            rows.append((named[0], numbers_of(cells[2]) + numbers_of(cells[3])))
    return rows


def close(written: str, value: float) -> bool:
    """Checks that a number written in a document equals a value of the run.

    written: the cell's text; its last number counts, so a cell may show its sum, like `18 - 1 = 17`.
    value: the run's number. Returns True when they agree to 2 decimals.
    """
    return abs(numbers_of(written)[-1] - value) <= NUMBER_TOLERANCE


def mermaid_blocks(text: str) -> list[str]:
    """Returns the first line of every Mermaid block of a document. text: the document."""
    kinds: list[str] = []
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if line.strip() == "```mermaid" and index + 1 < len(lines):
            kinds.append(lines[index + 1].strip())
    return kinds


def python_files(where: str) -> list[Path]:
    """Returns the Python files a design row points at: the file, or every file of the folder.

    where: a path relative to the repo, a file or a folder.
    """
    path = REPO_ROOT / where
    if path.is_dir():
        return sorted(path.glob("*.py"))
    return [path]


def defines_class(files: list[Path], name: str) -> bool:
    """Checks that one of the files defines a class of that name. files: Python files. name: the class."""
    pattern = re.compile(rf"^class {name}\b", re.M)
    return any(pattern.search(path.read_text(encoding="utf-8")) for path in files)


def defines_function(files: list[Path], name: str) -> bool:
    """Checks that one of the files defines a function or method of that name (at any indent).

    files: Python files. name: the function.
    """
    pattern = re.compile(rf"^\s*def {name}\(", re.M)
    return any(pattern.search(path.read_text(encoding="utf-8")) for path in files)


def file_of_class(name: str) -> list[Path]:
    """Returns the Python files under PY_ROOTS that define the class, or the module of that name.

    name: a class name, or a module name such as `engine` (a <<module>> of the class diagram).
    """
    found: list[Path] = []
    for root in PY_ROOTS:
        for path in sorted((REPO_ROOT / root).glob("*.py")):
            if path.stem == name or defines_class([path], name):
                found.append(path)
    return found


def design_rows(text: str, heading: str) -> list[list[str]]:
    """Returns the table rows (cells) of the section under a heading, header and separator left out.

    text: the design document. heading: the exact heading line, without its hashes.
    """
    rows: list[list[str]] = []
    inside = False
    for line in text.splitlines():
        if line.startswith("## "):
            inside = line[3:].strip() == heading
            continue
        if inside and line.startswith("|"):
            rows.append([cell.strip() for cell in line.strip("|").split("|")])
    return rows[2:]


# ---------------------------------------------------------------------------
# TESTS: README
# ---------------------------------------------------------------------------


def test_tc_doc_20_the_readme_is_short_and_has_what_the_hand_in_needs() -> None:
    """TC-DOC-20: README.md has at most README_MAX_LINES lines, the team line, one picture that exists
    and is small, the badges of the three CI workflows, the 12 sheet items with item 11 OPEN, and the
    recorded page."""
    text = README.read_text(encoding="utf-8")
    assert len(text.splitlines()) <= README_MAX_LINES
    assert TEAM_LINE in text
    pictures = re.findall(r"!\[[^\]]*\]\((docs/images/[^)]+)\)", text)
    assert len(pictures) == 1, pictures
    picture = REPO_ROOT / pictures[0]
    assert picture.is_file()
    assert picture.stat().st_size <= PICTURE_MAX_BYTES
    for workflow in WORKFLOWS:
        assert f"actions/workflows/{workflow}.yml/badge.svg" in text, workflow
    items = [int(found) for found in re.findall(r"^\| (\d+) \|", text, re.M)]
    assert items == list(range(1, SHEET_ITEMS + 1))
    board_row = re.search(rf"^\| {BOARD_ITEM} \|.*$", text, re.M)
    assert board_row is not None and "OPEN" in board_row.group(0)
    assert "docs/demo/index.html" in text
    for starter in ("Run Demo.bat", "Setup.bat", "Run Tests.bat", "Flash Board.bat"):
        assert starter in text, starter


def test_tc_doc_21_the_readme_result_table_equals_the_conclusion() -> None:
    """TC-DOC-21: the 8 rows of the README's result table carry the numbers of the conclusion's block
    (whose numbers TC-DOC-22 ties to a fresh run)."""
    buildings = ["ariel_tower", "tower_20_floors"]
    block = make_conclusion.read_block(CONCLUSION.read_text(encoding="utf-8"))
    expected = result_rows(block, buildings)
    got = result_rows(README.read_text(encoding="utf-8"), buildings)
    assert len(expected) == 8
    assert got == expected


# ---------------------------------------------------------------------------
# TESTS: the conclusion
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_tc_doc_22_the_conclusions_numbers_equal_a_fresh_comparison(tmp_path: Path) -> None:
    """TC-DOC-22: make_conclusion on a copy of docs/06_CONCLUSION.md after a fresh `python -m sim
    compare` (into a folder of the test) leaves the copy exactly as it is."""
    copy = tmp_path / CONCLUSION.name
    shutil.copyfile(CONCLUSION, copy)
    assert make_conclusion.main(["--doc", str(copy), "--out", str(tmp_path / "out")]) == 0
    assert copy.read_text(encoding="utf-8") == CONCLUSION.read_text(encoding="utf-8")


def test_tc_doc_23_the_numbers_block_is_made_and_replaced_between_its_marks() -> None:
    """TC-DOC-23: a hand-made comparison gives its numbers, rounded to one decimal, with the share saved;
    only the text between the marks changes; a document without the marks is refused."""
    comparison: dict[str, Any] = {
        "methods": [NEAREST, LAT],
        "rows": [
            {
                "building": "ariel_tower",
                "profile": "lunch",
                "seeds": 5,
                "requests": 200,
                "mean_total_s": {NEAREST: 100.04, LAT: 49.96},
                "left_behind": {NEAREST: 3, LAT: 0},
            }
        ],
        "verdict": {"best": LAT, "profiles": 1, "best_not_worse_on": 1},
    }
    block = make_conclusion.numbers_block(comparison)
    rows = result_rows(block, ["ariel_tower"])
    assert rows == [("ariel_tower", [100.0, 50.0])]
    assert "50%" in block
    assert "1 מתוך 1" in block
    document = "before\n" + make_conclusion.START + "\nold\n" + make_conclusion.END + "\nafter\n"
    replaced = make_conclusion.replace_block(document, block)
    assert replaced.startswith("before\n" + make_conclusion.START + "\n")
    assert replaced.endswith(make_conclusion.END + "\nafter\n")
    assert "old" not in replaced
    assert make_conclusion.read_block(replaced).strip() == block.strip()
    with pytest.raises(ValueError):
        make_conclusion.replace_block("no marks here\n", block)
    text = CONCLUSION.read_text(encoding="utf-8")
    assert text.count(make_conclusion.START) == 1
    assert text.count(make_conclusion.END) == 1


# ---------------------------------------------------------------------------
# TESTS: the by-hand sheet
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_tc_doc_24_every_number_of_the_by_hand_sheet_equals_a_run(tmp_path: Path) -> None:
    """TC-DOC-24: byhand_4_floors is run with both methods (the twin, with explain and the wire log);
    every row of the sheet's checked tables equals the run, and every table has as many rows as the run."""
    runs: dict[str, Path] = {}
    for method in (NEAREST, LAT):
        runs[method] = tmp_path / method
        run_sim(
            [
                "run",
                "--scenario",
                BY_HAND_SCENARIO,
                "--method",
                method,
                "--allocator",
                "twin",
                "--explain",
                "--wire-log",
                "--out",
                str(runs[method]),
            ],
            tmp_path,
        )
    tables = marked_tables(BY_HAND.read_text(encoding="utf-8"))
    assert set(tables) == {"stops", "results", "nearest", "costs"}

    for method in (NEAREST, LAT):  # both methods give the same plan here; the sheet says so
        with open(runs[method] / "stops.csv", encoding="utf-8", newline="") as handle:
            stops = list(csv.DictReader(handle))
        assert len(tables["stops"]) == len(stops)
        for row, stop in zip(tables["stops"], stops, strict=True):
            assert row[0] == stop["elevator_id"] and int(row[1]) == int(stop["floor"])
            keys = ("arrive_s", "doors_open_s", "closing_start_s", "doors_closed_s", "exits", "boardings")
            for cell, key in zip(row[2:8], keys, strict=True):
                assert close(cell, float(stop[key])), (row, key)

    results = 0
    for method in (NEAREST, LAT):
        passengers = json.loads((runs[method] / "recording.json").read_text(encoding="utf-8"))["passengers"]
        by_id = {passenger["id"]: passenger for passenger in passengers}
        for row in tables["results"]:
            if row[0] != method:
                continue
            passenger = by_id[row[1]]
            assert row[2] == passenger["elevator"], row
            assert close(row[3], passenger["pickup_s"]), row
            assert close(row[4], passenger["dropoff_s"]), row
            assert close(row[5], passenger["dropoff_s"] - passenger["t_first"]), row
            results += 1
    assert results == 2 * len(passengers)

    reported = reported_floors(runs[NEAREST] / "session.jsonl")
    assert len(tables["nearest"]) == sum(len(floors) for floors in reported.values())
    for row in tables["nearest"]:
        floor = reported[row[0]][row[1]]
        assert int(row[2]) == floor, row
        source = by_id[row[0]]["src"]
        assert int(row[3]) == abs(floor - source), row

    explained = {p["id"]: p["explain"] for p in passengers}  # the last run's passengers: Least added time
    count = 0
    for row in tables["costs"]:
        candidate = [c for c in explained[row[0]]["candidates"] if c["elevator_id"] == row[1]][0]
        for cell, key in zip(row[2:6], ("own_s", "added_s", "cost_s", "pickup_s"), strict=True):
            assert close(cell, candidate[key]), (row, key)
        assert (row[6] != "") == (explained[row[0]]["chosen"] == row[1]), row
        count += 1
    assert count == sum(len(explain["candidates"]) for explain in explained.values())


def reported_floors(session: Path) -> dict[str, dict[str, int]]:
    """Returns, for each request, the floor each elevator last reported before it (Nearest elevator's
    input, PLAN 6.4). session: a wire log (session.jsonl)."""
    last: dict[str, int] = {}
    found: dict[str, dict[str, int]] = {}
    for line in session.read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        if entry["direction"] != "sent":
            continue
        message = json.loads(entry["text"])
        if message["type"] == "state":
            last[message["body"]["elevator_id"]] = message["body"]["floor"]
        if message["type"] == "request":
            found[message["body"]["request_id"]] = dict(last)
    return found


# ---------------------------------------------------------------------------
# TESTS: the design against the code
# ---------------------------------------------------------------------------


def test_tc_doc_25_every_class_and_method_of_the_design_is_in_the_code() -> None:
    """TC-DOC-25: in docs/03_DESIGN.md, every backticked class name of the module table, every class and
    method of the Python table, every C function of the C table, and every class and method of the class
    diagram is defined in the code."""
    text = DESIGN.read_text(encoding="utf-8")
    for heading in DESIGN_SECTIONS:  # a renamed heading must not make this test pass on nothing
        assert len(design_rows(text, heading)) > 0, heading
    missing: list[str] = []
    for row in design_rows(text, "המודולים"):
        files = [path for path in BACKTICKED.findall(row[0]) if path.endswith(".py") or path.endswith("/")]
        targets = [p for f in files for p in python_files(f.rstrip("/"))]
        for name in BACKTICKED.findall(row[2]):
            if CLASS_NAME.match(name) and len(targets) > 0 and not defines_class(targets, name):
                missing.append(f"class {name} in {files}")
    for row in design_rows(text, "תכנון מפורט: צד Python"):
        files = [path for path in BACKTICKED.findall(row[1])]
        targets = [p for f in files for p in python_files(f.rstrip("/"))]
        for name in BACKTICKED.findall(row[0]):
            if CLASS_NAME.match(name) and not defines_class(targets, name):
                missing.append(f"class {name} in {files}")
        for member in BACKTICKED.findall(row[3]):
            call = CALL.match(member)
            if call is not None and not defines_function(targets, call.group(1)):
                missing.append(f"{call.group(1)}() in {files}")
    c_files = [path for root in C_ROOTS for path in sorted((REPO_ROOT / root).glob("*.c"))]
    c_text = "\n".join(path.read_text(encoding="utf-8") for path in c_files)
    for row in design_rows(text, "תכנון מפורט: צד C"):
        for member in BACKTICKED.findall(row[0]):
            call = CALL.match(member)
            if call is not None and re.search(rf"^\w[\w \*]*\b{call.group(1)}\(", c_text, re.M) is None:
                missing.append(f"C function {call.group(1)}")
    missing.extend(diagram_misses(text))
    assert missing == []


def diagram_misses(text: str) -> list[str]:
    """Returns the classes and methods of the Mermaid class diagram that the code does not define.

    text: the design document.
    """
    misses: list[str] = []
    block = text.split("```mermaid\nclassDiagram", 1)[1].split("```", 1)[0]
    current: list[Path] = []
    for line in block.splitlines():
        stripped = line.strip()
        declared = re.match(r"^class (\w+)", stripped)
        if declared is not None:
            current = file_of_class(declared.group(1))
            if len(current) == 0:
                misses.append(f"class {declared.group(1)} (class diagram)")
            continue
        method = re.match(r"^\+(\w+)\(", stripped)
        if method is not None and not defines_function(current, method.group(1)):
            misses.append(f"{method.group(1)}() (class diagram)")
    return misses


def test_tc_doc_26_the_design_has_one_class_and_one_sequence_diagram() -> None:
    """TC-DOC-26: docs/03_DESIGN.md holds exactly one classDiagram and one sequenceDiagram Mermaid block."""
    kinds = mermaid_blocks(DESIGN.read_text(encoding="utf-8"))
    assert kinds.count("classDiagram") == 1
    assert kinds.count("sequenceDiagram") == 1


# ---------------------------------------------------------------------------
# TESTS: the sheet coverage
# ---------------------------------------------------------------------------


def test_tc_doc_27_the_sheet_check_gives_11_of_12_with_item_11_open(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """TC-DOC-27: without board-report.txt the sheet check prints 12 items, every one but 11 covered by
    files and tests that exist, and 11 OPEN; it exits 0. With a board report it counts 12 of 12."""
    assert not (REPO_ROOT / sheet_check.BOARD_REPORT).exists()
    assert sheet_check.main(["--no-run"]) == 0
    printed = capsys.readouterr().out
    lines = [line for line in printed.splitlines() if re.match(r"^\s*\d+\s", line)]
    assert len(lines) == SHEET_ITEMS
    for line in lines:
        number = int(line.split()[0])
        assert ("OPEN" in line) == (number == BOARD_ITEM), line
    assert "11 of 12" in printed
    report = tmp_path / sheet_check.BOARD_REPORT
    report.write_text("a board report\n", encoding="utf-8")
    assert sheet_check.main(["--no-run", "--board-report", str(report)]) == 0
    assert "12 of 12" in capsys.readouterr().out


@pytest.mark.slow
def test_tc_doc_28_the_tests_the_sheet_names_pass(capsys: pytest.CaptureFixture[str]) -> None:
    """TC-DOC-28: run with its tests, the sheet check marks 11 items pass and item 11 OPEN."""
    assert sheet_check.main([]) == 0
    printed = capsys.readouterr().out
    assert printed.count(" pass ") == SHEET_ITEMS - 1
    assert "11 of 12" in printed


# ---------------------------------------------------------------------------
# TESTS: words
# ---------------------------------------------------------------------------


def test_tc_doc_29_the_hand_in_documents_keep_the_glossary_and_claim_no_approval() -> None:
    """TC-DOC-29: README.md, 06_CONCLUSION.md and 07_BY_HAND.md never say car, cab or lift, use no hype
    word and no emoji, and say nowhere that someone approved or signed something."""
    for path in (README, CONCLUSION, BY_HAND):
        text = path.read_text(encoding="utf-8")
        assert BANNED_WORDS.search(text) is None, (path.name, BANNED_WORDS.search(text))
        assert NO_EMOJI.search(text) is None, path.name
        for word in BANNED_HEBREW:
            assert word not in text, (path.name, word)
