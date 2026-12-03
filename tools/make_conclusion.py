"""Writes the numbers of the conclusion (docs/06_CONCLUSION.md) from a fresh comparison run.

Why: every number in the conclusion must come from a run, never from a hand (PLAN M5, sheet item 12).
The prose of the conclusion is written by people; only the block between the marks START and END
belongs to this tool. It runs `python -m sim compare` (both methods on the fixed comparison set, through
the allocator of the demo ladder), reads comparison.json, and replaces the block: the table of mean total
times, the verdict, and how many passengers were left behind.

Run: python tools/make_conclusion.py                      (runs compare into a temporary folder)
     python tools/make_conclusion.py --out DIR            (keeps the run in DIR)
     python tools/make_conclusion.py --comparison FILE    (uses a comparison.json already made)
     python tools/make_conclusion.py --doc FILE           (writes another copy of the document)
Exit code 0 when the document was written, 1 when the run failed or the document has no marks.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DOC = REPO_ROOT / "docs" / "06_CONCLUSION.md"
COMPARISON_FILE = "comparison.json"  # what `python -m sim compare` writes (BUILD_SPEC section 10)
START = "<!-- numbers: written by tools/make_conclusion.py from a fresh run; do not edit by hand -->"
END = "<!-- /numbers -->"
NEAREST = "nearest_elevator"  # the simple method
LAT = "least_added_time"  # our first method
PARKING = "least_added_time_parking"  # our best method: LAT, and idle elevators park (D61, D67)
METHODS = (NEAREST, LAT, PARKING)  # the columns of the first table, the baseline first
COMPARE_WAIT_S = 900.0  # the longest the comparison run may take, seconds (a first C build included)
BUILDINGS = {  # the building ids of the comparison set, as the Hebrew table names them
    "ariel_tower": "מגדל משרדים",
    "tower_20_floors": "מגדל של 20 קומות",
}
PROFILES = {  # the traffic profiles, in plain Hebrew (PLAN glossary: requests, not "calls")
    "morning_up": "בוקר, כולם עולים",
    "lunch": "צהריים",
    "afternoon_down": "סוף היום, כולם יורדים",
    "mixed": "מעורב",
}
PERCENT = 100.0  # a share as a percentage
SPREAD = ("p90_total_s", "mean_wait_s", "worst_mean_total_s")  # the second table's numbers, by column pair
SPREAD_HEAD = (  # the second table: each number for the simple method, then for the best one
    "| שורה | אחוזון 90, הקרובה | אחוזון 90, עם חניה | המתנה, הקרובה | המתנה, עם חניה"
    " | התרחיש הגרוע, הקרובה | התרחיש הגרוע, עם חניה |\n|---|---|---|---|---|---|---|"
)


# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


def numbers_block(comparison: dict[str, Any]) -> str:
    """Returns the Markdown of the numbers block (without the marks) for one comparison.

    comparison: the content of comparison.json (format 1): rows with mean_total_s, the SPREAD numbers,
    left_behind, seeds, requests per method, and the verdict.
    Returns lines of Hebrew prose and two tables, right-to-left safe (tools/rtl_check.py). The second
    table names each row in Hebrew only, so that only the first one carries a building id (TC-DOC-21).
    """
    rows = comparison["rows"]
    lines = [
        "| בניין | סוג התנועה | המעלית הקרובה | הכי פחות זמן נוסף | עם חניה | חיסכון |",
        "|---|---|---|---|---|---|",
    ]
    spread = [SPREAD_HEAD]
    scenarios = 0
    left = {method: 0 for method in METHODS}
    for row in rows:
        nearest = row["mean_total_s"][NEAREST]
        first = row["mean_total_s"][LAT]
        ours = row["mean_total_s"][PARKING]
        saved = round((nearest - ours) / nearest * PERCENT)
        building = BUILDINGS.get(row["building"], "")
        profile = PROFILES.get(row["profile"], row["profile"])
        name = f"{building} `{row['building']}`"
        lines.append(f"| {name} | {profile} | {nearest:.1f} | {first:.1f} | {ours:.1f} | {saved}% |")
        cells = [f"{row[key][method]:.1f}" for key in SPREAD for method in (NEAREST, PARKING)]
        spread.append(f"| {building}, {profile} | " + " | ".join(cells) + " |")
        scenarios += row["seeds"]
        for method in METHODS:
            left[method] += row["left_behind"][method]
    verdict = comparison["verdict"]
    requests = rows[0]["requests"]
    lines.extend(
        [
            "",
            f"- סט ההשוואה: {scenarios} תרחישים של {requests} בקשות. כל שורה בטבלה היא {rows[0]['seeds']}"
            " תרחישים, וכל מספר הוא הזמן הכולל הממוצע של נוסע, בשניות.",
            f"- השיטה עם החניה טובה משתי האחרות או שווה להן ב-{verdict['best_not_worse_on']} מתוך"
            f" {verdict['profiles']} סוגי התנועה. החיסכון בטבלה הוא שלה מול המעלית הקרובה.",
            f"- נשארו בחוץ כי המעלית הייתה מלאה: {left[NEAREST]} נוסעים בשיטה הפשוטה, {left[LAT]}"
            f" ו-{left[PARKING]} בשתי השיטות שלנו.",
            "",
            "הפיזור, בשניות. אחוזון 90: הזמן הכולל ש-90% מהנוסעים לא עברו. המתנה: מהבקשה עד שהדלתות"
            " נפתחות לנוסע. שתי אלה ממוצע של התרחישים בשורה. התרחיש הגרוע: הזמן הכולל הממוצע בתרחיש"
            " הגרוע מבין התרחישים בשורה.",
            "",
            *spread,
        ]
    )
    return "\n".join(lines) + "\n"


def read_block(text: str) -> str:
    """Returns the text between the marks of a document. text: the document. Raises ValueError without
    exactly one pair of marks."""
    _check_marks(text)
    return text.split(START, 1)[1].split(END, 1)[0]


def replace_block(text: str, block: str) -> str:
    """Returns the document with the text between its marks replaced by the block.

    text: the document. block: the new numbers block. Raises ValueError without exactly one pair of marks.
    """
    _check_marks(text)
    before = text.split(START, 1)[0]
    after = text.split(END, 1)[1]
    return before + START + "\n\n" + block.strip() + "\n\n" + END + after


def main(argv: list[str] | None = None) -> int:
    """Runs the comparison (unless one is given) and writes the numbers block into the document.

    argv: command-line words, or None for the real command line. Returns 0 on success, 1 on a failure.
    """
    parser = argparse.ArgumentParser(description="Write the conclusion's numbers from a fresh run.")
    parser.add_argument("--doc", type=Path, default=DEFAULT_DOC, help="the conclusion to write")
    parser.add_argument("--out", type=Path, default=None, help="where the comparison run writes")
    parser.add_argument("--comparison", type=Path, default=None, help="an existing comparison.json")
    args = parser.parse_args(argv)
    try:
        if args.comparison is not None:
            comparison = json.loads(args.comparison.read_text(encoding="utf-8"))
        elif args.out is not None:
            comparison = _compare(args.out)
        else:
            with tempfile.TemporaryDirectory() as folder:
                comparison = _compare(Path(folder))
        text = args.doc.read_text(encoding="utf-8")
        written = replace_block(text, numbers_block(comparison))
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        print(f"make_conclusion: FAILED, {error}")
        return 1
    with open(args.doc, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(written)
    print(f"make_conclusion: wrote the numbers of {args.doc}")
    return 0


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def _compare(out: Path) -> dict[str, Any]:
    """Runs `python -m sim compare --out OUT` and returns the comparison it wrote.

    out: the output folder. Raises RuntimeError when the run fails.
    """
    settings = dict(os.environ)
    settings["EX3_OUT"] = str(out)  # a failure's run-log.txt goes there too, never into the project's out/
    done = subprocess.run(
        [sys.executable, "-m", "sim", "compare", "--out", str(out)],
        cwd=REPO_ROOT,
        env=settings,
        capture_output=True,
        text=True,
        timeout=COMPARE_WAIT_S,
        check=False,
    )
    if done.returncode != 0:
        raise RuntimeError("python -m sim compare failed:\n" + done.stdout + done.stderr)
    loaded: dict[str, Any] = json.loads((out / COMPARISON_FILE).read_text(encoding="utf-8"))
    return loaded


def _check_marks(text: str) -> None:
    """Checks that a document holds exactly one START mark and one END mark after it.

    text: the document. Raises ValueError otherwise.
    """
    if text.count(START) != 1 or text.count(END) != 1 or text.index(START) > text.index(END):
        raise ValueError("the document needs exactly one pair of numbers marks")


if __name__ == "__main__":
    sys.exit(main())
