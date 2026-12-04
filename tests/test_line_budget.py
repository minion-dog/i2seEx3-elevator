"""Tests for tools/line_budget.py: what counts as a code line.

Run: python -m pytest tests/test_line_budget.py
"""

from tools import line_budget

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

PYTHON_SAMPLE = '''"""A file header.

Two lines of it.
"""

LIMIT = 3  # a constant: code


def double(number: int) -> int:
    """Returns twice the number."""
    # a comment line
    return number * 2
'''
PYTHON_CODE_LINES = 3  # LIMIT, def, return

C_SAMPLE = """/*
 * A file header.
 */
#include <stdio.h>

/* one-line comment */
int main(void)
{
    // another comment
    return 0;   /* trailing comment: still code */
}
"""
C_CODE_LINES = 5  # include, int main, {, return, }


# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


def test_tc_tool_11_python_doc_comments_and_comment_lines_are_not_code() -> None:
    """TC-TOOL-11: in Python only real statements count, so good documentation costs no budget."""
    assert line_budget.count_code_lines(PYTHON_SAMPLE, ".py") == PYTHON_CODE_LINES


def test_tc_tool_12_c_comment_blocks_and_comment_lines_are_not_code() -> None:
    """TC-TOOL-12: in C a line counts unless it is blank or only a comment."""
    assert line_budget.count_code_lines(C_SAMPLE, ".c") == C_CODE_LINES


def test_tc_tool_13_every_folder_is_within_its_budget() -> None:
    """TC-TOOL-13: no folder holds more code lines than its budget in tools/line_budget.py allows.

    Every folder is counted before the one assert, so that the message names all the folders over budget.
    """
    over = []
    for budget in line_budget.BUDGETS:
        count = line_budget.count_budget(budget)
        if count > budget.limit:
            over.append(f"{budget.label}: {count} of {budget.limit}")
    assert over == [], "over the code-line budget: " + "; ".join(over)
