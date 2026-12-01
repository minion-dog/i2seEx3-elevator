"""Counts the prose words of the Hebrew spec files (docs/01 to 06) and fails when they grow too long.

Why: Ex2's documents were judged far too long. The spec stays at about 3,000 prose words (PLAN §4).
What counts: words in sentences, headings and list items. An inline code span counts as one word.
What does not count: table rows, fenced code blocks (Mermaid diagrams too), HTML tag lines, link addresses.

Run: python tools/word_count.py            (counts docs/01_*.md to docs/06_*.md)
     python tools/word_count.py --docs some/folder --limit 3300
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

WORD_LIMIT = 3300  # the check fails above this many prose words (PLAN M0)
SPEC_FILE_PATTERN = "0[1-6]_*.md"  # the spec files: 01_SOW ... 05_TESTING, and 06_CONCLUSION
DEFAULT_DOCS_DIR = Path(__file__).resolve().parent.parent / "docs"
FENCE = re.compile(r"^\s*(```|~~~)")  # the line that opens or closes a fenced code block
TAG_LINE = re.compile(r"^\s*</?[a-zA-Z][^>]*>\s*$")  # a line that is only an HTML tag, like <div dir="rtl">
INLINE_CODE = re.compile(r"`[^`]*`")  # one inline code span
LINK_ADDRESS = re.compile(r"\]\([^)]*\)")  # the (address) part of a Markdown link
INLINE_TAG = re.compile(r"<[^>]+>")  # an HTML tag inside a line
HAS_LETTER_OR_DIGIT = re.compile(r"[0-9A-Za-z\u0590-\u05FF]")  # what makes a token a word
CODE_WORD = "CODE"  # an inline code span is counted as this one word


# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


def count_prose_words(text: str) -> int:
    """Returns the number of prose words in one Markdown document.

    text: the document's content.
    """
    total = 0
    in_code_block = False
    for line in text.splitlines():
        if FENCE.match(line):
            in_code_block = not in_code_block
            continue
        if in_code_block:
            continue
        stripped = line.strip()
        if stripped.startswith("|"):
            continue
        if TAG_LINE.match(stripped):
            continue
        total += _count_line(stripped)
    return total


def find_spec_files(docs_dir: Path) -> list[Path]:
    """Returns the spec files of a docs folder, sorted by name.

    docs_dir: the folder that holds 01_*.md to 05_*.md.
    """
    return sorted(docs_dir.glob(SPEC_FILE_PATTERN))


def main(argv: list[str] | None = None) -> int:
    """Prints the word count of every spec file and the total.

    argv: command-line words, or None for the real command line.
    Returns 0 when the total is within the limit, 1 when it is above it or no spec file exists.
    """
    parser = argparse.ArgumentParser(description="Count the prose words of the spec files.")
    parser.add_argument("--docs", type=Path, default=DEFAULT_DOCS_DIR, help="the docs folder")
    parser.add_argument("--limit", type=int, default=WORD_LIMIT, help="fail above this many words")
    args = parser.parse_args(argv)

    files = find_spec_files(args.docs)
    if not files:
        print(f"word count: FAIL, no spec files ({SPEC_FILE_PATTERN}) in {args.docs}")
        return 1
    total = 0
    for path in files:
        words = count_prose_words(path.read_text(encoding="utf-8"))
        total += words
        print(f"  {words:5d}  {path.name}")
    verdict = "PASS" if total <= args.limit else "FAIL"
    print(f"word count: {verdict}, {total} prose words in {len(files)} files (limit {args.limit})")
    return 0 if total <= args.limit else 1


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def _count_line(line: str) -> int:
    """Returns the number of prose words in one line that is not a table row or code.

    line: one line of Markdown, already stripped.
    """
    # A Hebrew prefix glued to code, like ב-`output.csv`, stays one word: the span becomes one token.
    line = INLINE_CODE.sub(CODE_WORD, line)
    line = LINK_ADDRESS.sub("]", line)
    line = INLINE_TAG.sub(" ", line)
    count = 0
    for token in line.split():
        if HAS_LETTER_OR_DIGIT.search(token):
            count += 1
    return count


if __name__ == "__main__":
    sys.exit(main())
