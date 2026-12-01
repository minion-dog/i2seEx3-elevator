"""Checks that the Hebrew documents will render right-to-left correctly on GitHub.

Why: Hebrew mixed with English, code and numbers breaks easily (reversed file names, text aligned to
the wrong side). These rules are simple enough to check by machine, so a broken line is found and
located before anyone reads the page.

The rules:
  outside-div             every Hebrew line sits inside a block opened by <div dir="rtl">
  div-spacing             the <div dir="rtl"> and </div> lines have blank lines around them
  code-in-div             fenced code blocks (and Mermaid) stay outside the right-to-left blocks
  hebrew-in-code          a fenced code block holds no Hebrew
  long-dash               no em dash or en dash in a Hebrew line
  english-phrase          two or more English words in a row inside a Hebrew line are in backticks
  code-outside-backticks  file names, paths, identifiers and formulas in a Hebrew line are in backticks
  blank-line              a table and a list each start after a blank line

Run: python tools/rtl_check.py                 (checks README.md and docs/*.md)
     python tools/rtl_check.py file1.md file2.md
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
DIV_OPEN = '<div dir="rtl">'  # the only accepted opening line of a right-to-left block
DIV_CLOSE = "</div>"
HEBREW = re.compile(r"[\u0590-\u05FF]")
FENCE = re.compile(r"^\s*(```|~~~)")
LONG_DASH = re.compile(r"[\u2013\u2014]")  # en dash, em dash
INLINE_CODE = re.compile(r"`[^`]*`")
LINK_ADDRESS = re.compile(r"\]\([^)]*\)")
INLINE_TAG = re.compile(r"<[^>]+>")
LATIN_WORD = r"[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*"  # one plain English word, like ESP32 or Wi-Fi
ENGLISH_PHRASE = re.compile(rf"{LATIN_WORD}(?:\s+{LATIN_WORD})+")
CODE_LIKE = re.compile(
    r"[A-Za-z0-9][_./\\=<>+*~^@][A-Za-z0-9]"
)  # a.b, a_b, a/b, a=b ... between letters or digits
DECIMAL = re.compile(r"\d[.]\d")  # 3.10 is a number, not code
LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
CODE_PLACEHOLDER = "\u00a7"  # stands in for a removed inline code span


# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Problem:
    """One broken rule in a document.

    line: the line number, starting at 1. rule: the rule's short name. message: what to fix.
    """

    line: int
    rule: str
    message: str


def check_text(text: str) -> list[Problem]:
    """Returns every problem found in one Markdown document, in line order.

    text: the document's content.
    """
    lines = text.splitlines()
    problems: list[Problem] = []
    in_div = False
    in_code_block = False
    for index, line in enumerate(lines):
        number = index + 1
        stripped = line.strip()
        previous = lines[index - 1].strip() if index > 0 else ""
        following = lines[index + 1].strip() if index + 1 < len(lines) else ""

        if FENCE.match(line):
            if not in_code_block and in_div:
                problems.append(
                    Problem(number, "code-in-div", "close the right-to-left block before a code block")
                )
            in_code_block = not in_code_block
            continue
        if in_code_block:
            if HEBREW.search(line):
                problems.append(Problem(number, "hebrew-in-code", "no Hebrew inside a code block"))
            continue
        if stripped == DIV_OPEN:
            in_div = True
            if previous != "" or following != "":
                problems.append(
                    Problem(number, "div-spacing", f"a blank line is needed before and after {DIV_OPEN}")
                )
            continue
        if stripped == DIV_CLOSE:
            in_div = False
            if previous != "" or following != "":
                problems.append(
                    Problem(number, "div-spacing", f"a blank line is needed before and after {DIV_CLOSE}")
                )
            continue

        problems.extend(
            _check_block_start(number, stripped, line, previous, lines[index - 1] if index > 0 else "")
        )
        if not HEBREW.search(line):
            continue
        if not in_div:
            problems.append(Problem(number, "outside-div", f"a Hebrew line must be inside {DIV_OPEN}"))
        problems.extend(_check_hebrew_line(number, line))
    return problems


def find_documents(repo_root: Path) -> list[Path]:
    """Returns the documents that are checked by default: README.md and every docs/*.md.

    repo_root: the top folder of the repo. The class contract and the test reports are not ours to check.
    """
    documents = [repo_root / "README.md"] if (repo_root / "README.md").exists() else []
    documents += sorted((repo_root / "docs").glob("*.md"))
    return documents


def main(argv: list[str] | None = None) -> int:
    """Prints every problem as "file:line: [rule] message".

    argv: file names to check, or None / empty for the default documents.
    Returns 0 when there are no problems, 1 otherwise.
    """
    names = sys.argv[1:] if argv is None else argv
    documents = [Path(name) for name in names] if names else find_documents(REPO_ROOT)
    total = 0
    for path in documents:
        for problem in check_text(path.read_text(encoding="utf-8")):
            total += 1
            print(f"{path}:{problem.line}: [{problem.rule}] {problem.message}")
    verdict = "PASS" if total == 0 else "FAIL"
    print(f"right-to-left check: {verdict}, {total} problems in {len(documents)} documents")
    return 0 if total == 0 else 1


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def _check_block_start(
    number: int, stripped: str, line: str, previous: str, previous_raw: str
) -> list[Problem]:
    """Returns a problem when a table or a list starts with no blank line before it.

    number: the line number. stripped, line: the line without and with its indent.
    previous, previous_raw: the line before, without and with its indent.
    """
    if previous == "":
        return []
    if stripped.startswith("|"):
        if not previous.startswith("|"):
            return [Problem(number, "blank-line", "a table starts after a blank line")]
        return []
    if LIST_ITEM.match(line):
        continues_a_list = LIST_ITEM.match(previous_raw) is not None or previous_raw[:1] in (" ", "\t")
        if not continues_a_list:
            return [Problem(number, "blank-line", "a list starts after a blank line")]
    return []


def _check_hebrew_line(number: int, line: str) -> list[Problem]:
    """Returns the problems inside one line that contains Hebrew.

    number: the line number. line: the line's text.
    """
    problems: list[Problem] = []
    if LONG_DASH.search(line):
        problems.append(Problem(number, "long-dash", "use a comma or a colon, not a long dash"))
    # What is inside backticks, tags and link addresses is already safe: look only at the rest.
    rest = INLINE_CODE.sub(CODE_PLACEHOLDER, line)
    rest = LINK_ADDRESS.sub("]", rest)
    rest = INLINE_TAG.sub(" ", rest)
    phrase = ENGLISH_PHRASE.search(rest)
    if phrase:
        problems.append(
            Problem(number, "english-phrase", f"put the English words in backticks: {phrase.group(0)}")
        )
    for match in CODE_LIKE.finditer(rest):
        if DECIMAL.fullmatch(match.group(0)):
            continue
        start = max(0, match.start() - 10)
        problems.append(
            Problem(
                number,
                "code-outside-backticks",
                f"put this in backticks: {rest[start : match.end() + 10].strip()}",
            )
        )
        break
    return problems


if __name__ == "__main__":
    sys.exit(main())
