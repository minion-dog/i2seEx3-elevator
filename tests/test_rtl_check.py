"""Tests for tools/rtl_check.py: the right-to-left check of the Hebrew documents.

Run: python -m pytest tests/test_rtl_check.py
"""

from tools import rtl_check

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

CLEAN = """<div dir="rtl">

# מפרט קצר

המעלית כותבת את הקובץ `output.csv` ב-Python, ועונה ל-ESP32 תוך שנייה אחת (לפי D9).

- שורה ראשונה
- שורה שנייה, עם המספר 3.10

| עמודה | ערך |
|---|---|
| `max_persons` | 13 |

</div>

```mermaid
flowchart LR
  A[Simulator] --> B[Allocator]
```

<div dir="rtl">

עוד שורה אחת.

</div>
"""


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def rules_found(text: str) -> set[str]:
    """Returns the names of the rules that a text breaks.

    text: the content of one Markdown document.
    """
    return {problem.rule for problem in rtl_check.check_text(text)}


def in_div(body: str) -> str:
    """Returns a document made of one right-to-left block around the given lines.

    body: Markdown lines to put inside the block.
    """
    return f'<div dir="rtl">\n\n{body}\n\n</div>\n'


# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


def test_tc_doc_5_a_clean_document_has_no_problems() -> None:
    """TC-DOC-5: a document that follows every rule reports 0 problems."""
    assert rtl_check.check_text(CLEAN) == []


def test_tc_doc_6_hebrew_outside_a_div_is_reported_with_its_line() -> None:
    """TC-DOC-6: a Hebrew line outside a right-to-left block is a problem, located by line number."""
    problems = rtl_check.check_text("# Title\n\nשורה בעברית\n")
    assert [(problem.line, problem.rule) for problem in problems] == [(3, "outside-div")]


def test_tc_doc_7_div_lines_need_blank_lines_around_them() -> None:
    """TC-DOC-7: without a blank line after the opening line, GitHub does not render the Markdown inside."""
    assert "div-spacing" in rules_found('<div dir="rtl">\nשלום\n\n</div>\n')
    assert "div-spacing" in rules_found('<div dir="rtl">\n\nשלום\n</div>\n')


def test_tc_doc_8_code_blocks_stay_outside_divs_and_hold_no_hebrew() -> None:
    """TC-DOC-8: a code block inside a right-to-left block, or Hebrew inside a code block, is a problem."""
    assert "code-in-div" in rules_found(in_div("```\nx = 1\n```"))
    assert "hebrew-in-code" in rules_found("```\nשלום\n```\n")


def test_tc_doc_9_long_dashes_are_reported() -> None:
    """TC-DOC-9: an em dash or an en dash in a Hebrew line is a problem."""
    assert "long-dash" in rules_found(in_div("המעלית — עוצרת"))
    assert "long-dash" in rules_found(in_div("המעלית – עוצרת"))


def test_tc_doc_10_english_outside_backticks_must_be_one_plain_word() -> None:
    """TC-DOC-10: file names, identifiers and English phrases inside Hebrew lines need backticks."""
    assert "code-outside-backticks" in rules_found(in_div("הקובץ output.csv נכתב"))
    assert "code-outside-backticks" in rules_found(in_div("המפתח max_persons קובע"))
    assert "english-phrase" in rules_found(in_div("השיטה Least added time נבחרת"))
    assert rules_found(in_div("הלוח ESP32 מתחבר ב-Wi-Fi, ראו TC-CON-1 וסעיף 6.4")) == set()


def test_tc_doc_11_tables_and_lists_start_after_a_blank_line() -> None:
    """TC-DOC-11: a table or a list that follows text with no blank line is a problem."""
    assert "blank-line" in rules_found(in_div("טקסט\n| א | ב |\n|---|---|\n| 1 | 2 |"))
    assert "blank-line" in rules_found(in_div("טקסט\n- פריט"))
