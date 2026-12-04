"""Counts the code lines of each folder and fails when a folder is above its budget.

Why: "simple enough" is graded, and the pair must be able to explain every line (decision D34).
A code line is a line that is not blank, not only a comment, and not part of a doc comment.
The budgets are in plans/BUILD_SPEC.md section 15; raising one needs a row in the decision log.

Run: python tools/line_budget.py
"""

from __future__ import annotations

import ast
import sys
from dataclasses import dataclass
from pathlib import Path

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
C_LIKE = (".c", ".h", ".cpp", ".ino", ".js", ".css")  # languages with // and /* */ comments


@dataclass(frozen=True)
class Budget:
    """The most code lines a group of folders may hold.

    label: the name shown in the report. folders: paths under the repo root.
    suffixes: which files count. limit: the budget, in code lines.
    skip: folders under those paths that have a budget of their own.
    """

    label: str
    folders: tuple[str, ...]
    suffixes: tuple[str, ...]
    limit: int
    skip: tuple[str, ...] = ()


BUDGETS: tuple[Budget, ...] = (
    Budget("sim/", ("sim",), (".py",), 3500),
    Budget("allocator/core + host", ("allocator/core", "allocator/host"), (".c", ".h"), 4200),
    Budget("allocator/twin/", ("allocator/twin",), (".py",), 1200),
    Budget("web/ (the race page)", ("web",), (".js", ".css"), 1700, ("web/live",)),
    Budget("web/live/ (the live page, D60, D63, D64, D73, D76, D80, D83)", ("web/live",), (".js", ".css"), 5700),
    Budget("allocator/wasm/ (D60)", ("allocator/wasm",), (".c", ".h"), 300),
    Budget("allocator/esp32/ (D77)", ("allocator/esp32",), (".c", ".h", ".cpp", ".ino"), 240),
    Budget("tools/", ("tools",), (".py", ".mjs"), 3400),
)


# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


def count_code_lines(text: str, suffix: str) -> int:
    """Returns the number of code lines in one source file.

    text: the file's content. suffix: its extension, like ".py" or ".c".
    """
    if suffix == ".py":
        return _count_python(text)
    return _count_c_like(text)


def count_budget(budget: Budget, repo_root: Path = REPO_ROOT) -> int:
    """Returns the code lines of every counted file under a budget's folders.

    budget: which folders and file types. repo_root: the top folder of the repo.
    """
    total = 0
    for folder in budget.folders:
        for path in sorted((repo_root / folder).rglob("*")):
            skipped = any(path.is_relative_to(repo_root / other) for other in budget.skip)
            if path.is_file() and path.suffix in budget.suffixes and not skipped:
                total += count_code_lines(path.read_text(encoding="utf-8"), path.suffix)
    return total


def main() -> int:
    """Prints every folder's count next to its budget.

    Returns 0 when every folder is within its budget, 1 otherwise.
    """
    over = 0
    for budget in BUDGETS:
        count = count_budget(budget)
        mark = "ok  " if count <= budget.limit else "OVER"
        over += count > budget.limit
        print(f"  {mark} {count:5d} of {budget.limit:5d}  {budget.label}")
    verdict = "PASS" if over == 0 else "FAIL"
    print(f"code-line budgets: {verdict}, {over} folders over budget")
    return 0 if over == 0 else 1


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def _count_python(text: str) -> int:
    """Returns the code lines of a Python file: no blank lines, no # lines, no doc comments."""
    doc_lines: set[int] = set()
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) and node.body:
            first = node.body[0]
            is_doc = isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
            if is_doc and isinstance(first.value.value, str):  # type: ignore[attr-defined]
                doc_lines.update(range(first.lineno, (first.end_lineno or first.lineno) + 1))
    count = 0
    for number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and number not in doc_lines:
            count += 1
    return count


def _count_c_like(text: str) -> int:
    """Returns the code lines of a C, JavaScript or CSS file: no blank lines and no comment-only lines."""
    count = 0
    in_block = False
    for line in text.splitlines():
        stripped = line.strip()
        if in_block:
            if "*/" in stripped:
                in_block = False
                stripped = stripped.split("*/", 1)[1].strip()
            else:
                continue
        if stripped.startswith("/*"):
            if "*/" not in stripped:
                in_block = True
                continue
            stripped = stripped.split("*/", 1)[1].strip()
        if stripped and not stripped.startswith("//"):
            count += 1
    return count


if __name__ == "__main__":
    sys.exit(main())
