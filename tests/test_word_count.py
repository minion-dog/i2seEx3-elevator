"""Tests for tools/word_count.py: the prose word count that keeps the Hebrew spec short.

Run: python -m pytest tests/test_word_count.py
"""

from pathlib import Path

import pytest

from tools import word_count

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

SAMPLE = """<div dir="rtl">

# כותרת קצרה

- המעלית עוצרת ב-`output.csv` פעם אחת.

| עמודה | ערך |
|---|---|
| מהירות | 0.8 |

</div>

```python
x = 1  # not prose
```
"""
# Prose words in SAMPLE: "כותרת" "קצרה" "המעלית" "עוצרת" "ב-`output.csv`" "פעם" "אחת" = 7.
SAMPLE_PROSE_WORDS = 7


# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


def test_tc_doc_1_counts_hebrew_and_english_prose_words() -> None:
    """TC-DOC-1: plain words are counted, in Hebrew and in English; punctuation alone is not a word."""
    assert word_count.count_prose_words("שלום עולם , hello world 42 - !") == 5


def test_tc_doc_2_tables_code_blocks_and_tags_are_not_counted() -> None:
    """TC-DOC-2: table rows, fenced code and HTML tag lines are skipped; inline code is one word."""
    assert word_count.count_prose_words(SAMPLE) == SAMPLE_PROSE_WORDS


def test_tc_doc_3_fails_above_the_limit_and_lists_the_files(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """TC-DOC-3: the tool lists each spec file it counted, passes at the limit and fails one word above."""
    (tmp_path / "01_SOW.md").write_text("אחת שתיים שלוש\n", encoding="utf-8")
    (tmp_path / "02_PROBLEM.md").write_text("ארבע חמש\n", encoding="utf-8")
    (tmp_path / "DECISIONS.md").write_text("לא נספר " * 50, encoding="utf-8")

    assert word_count.main(["--docs", str(tmp_path), "--limit", "5"]) == 0
    output = capsys.readouterr().out
    assert "01_SOW.md" in output
    assert "02_PROBLEM.md" in output
    assert "DECISIONS.md" not in output

    assert word_count.main(["--docs", str(tmp_path), "--limit", "4"]) == 1


def test_tc_doc_4_fails_when_no_spec_file_exists(tmp_path: Path) -> None:
    """TC-DOC-4: an empty docs folder is a failure, not a pass with zero words."""
    assert word_count.main(["--docs", str(tmp_path)]) == 1
