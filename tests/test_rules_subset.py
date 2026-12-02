"""Checks that the rules files keep to the C-shaped subset of Python (BUILD_SPEC section 1 rule 7, D24).

Why: the same rules exist in C, ported line for line. A construct that C does not have (a sort, a dict,
a sum with its own rounding) would make the two sides drift apart without anybody seeing it.
The checker reads the syntax tree of each file in RULES_FILES; a builder who adds a rules file adds it there.
It cannot see types, so it bans `%` everywhere (floors are whole numbers; no rule needs it) and allows
only math.sqrt, math.floor, math.ceil and math.inf from math. A comprehension that adds floats is left to
review.

Run: python -m pytest tests/test_rules_subset.py
"""

import ast
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
RULES_FILES = (
    "sim/motion.py",
    "sim/elevator_machine.py",
)  # every Python rules file, by its path under the repo root
BANNED_CALLS = (
    "sum",
    "round",
    "sorted",
    "dict",
    "set",
)  # C has no such thing with the same rounding or order
KEYED_CALLS = ("min", "max")  # fine on plain numbers, banned with a key= argument
MATH_ALLOWED = ("sqrt", "floor", "ceil", "inf")  # the only names of math that C has with the same result

GOOD_SNIPPETS = (
    "total = 0.0\nfor value in values:\n    total = total + value\n",
    "peak = min(v_max, math.sqrt(accel * dist + v0 * v0 / 2.0))\npeak = max(peak, v0)\n",
    "need = v * v / (2.0 * accel)\nfloor = math.floor(x + EPS)\n",
    "sweep = [p.dst for p in riders if p.dst > floor]\nriders.append(p)\n",
    "def run(**options: int) -> None:\n    go(**options)\n",
    "class Leg:\n    def __init__(self, t0: float) -> None:\n        self.t0: float = t0\n",
    "summary = 1\nrounded = 2\nsettings = [summary, rounded]\n",
    "import math\n\nx = math.sqrt(d) + math.floor(y) + math.ceil(z)\nnext_time = math.inf\n",
    "from math import ceil, floor, inf, sqrt\n",
)

# (the snippet, the line the finding must name, a word of the construct the finding must name)
BAD_SNIPPETS = (
    ("total = sum(values)\n", 1, "sum"),
    ("import math\n\ntotal = math.fsum(values)\n", 3, "fsum"),
    ("from math import fsum\n\n\ntotal = fsum(values)\n", 1, "fsum"),
    ("from math import fsum as add\n\ntotal = add(values)\n", 1, "fsum"),
    ("import math\n\nx = math.fmod(t, 2.0)\n", 3, "fmod"),
    ("import math\n\nx = math.pow(v, 2)\n", 3, "pow"),
    ("import math as m\n", 1, "math"),
    ("x = builtins.sum(values)\n", 1, "sum"),
    ("from builtins import sum as add\n\nx = add(values)\n", 1, "sum"),
    ("x = t % 2.0\n", 1, "%"),
    ("x = 7\nx %= 2\n", 2, "%"),
    ("x = 1\ny = round(x, 2)\n", 2, "round"),
    ("order = sorted(waiting)\n", 1, "sorted"),
    ("waiting.sort()\n", 1, ".sort"),
    ("self.waiting.sort(key=first)\n", 1, ".sort"),
    ("p = min(waiting, key=by_time)\n", 1, "min"),
    ("a = 1\nb = 2\np = max(a, b, key=abs)\n", 3, "max"),
    ("need = v**2 / (2.0 * accel)\n", 1, "**"),
    ("x = 2.0\nx **= 2\n", 2, "**"),
    ("seen = {}\n", 1, "dict"),
    ("by_id = {'E1': 1}\n", 1, "dict"),
    ("seen = {1, 2}\n", 1, "set"),
    ("by_id = {p.number: p for p in riders}\n", 1, "dict"),
    ("floors = {p.dst for p in riders}\n", 1, "set"),
    ("seen = dict()\n", 1, "dict"),
    ("x = 0\n\n\nseen = set(floors)\n", 4, "set"),
)

# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


def find_forbidden(source: str, name: str) -> list[str]:
    """Returns every construct in a Python source that the C-shaped subset does not allow.

    source: the text of the file. name: the file's name, for the findings.
    Returns one line per finding, "name:line: the construct", in the order of the lines.
    """
    found: list[tuple[int, str]] = []
    for node in ast.walk(ast.parse(source)):
        construct = _forbidden_construct(node)
        if construct != "":
            found.append((getattr(node, "lineno", 0), construct))
    return [f"{name}:{line}: {construct}" for line, construct in sorted(found)]


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def _forbidden_construct(node: ast.AST) -> str:
    """Returns the plain name of the forbidden construct a syntax node is, or "" when it is allowed.

    node: one node of the syntax tree.
    """
    if isinstance(node, (ast.BinOp, ast.AugAssign)) and isinstance(node.op, ast.Pow):
        return "the ** operator (write x * x)"
    if isinstance(node, (ast.BinOp, ast.AugAssign)) and isinstance(node.op, ast.Mod):
        return "the % operator (C's fmod rounds differently; floors need no %)"
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "math":
        if node.attr not in MATH_ALLOWED:
            return f"math.{node.attr} (only {', '.join(MATH_ALLOWED)} of math)"
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return _forbidden_import(node)
    if isinstance(node, ast.Dict):
        return "a dict display {...}"
    if isinstance(node, ast.Set):
        return "a set display {...}"
    if isinstance(node, ast.DictComp):
        return "a dict comprehension"
    if isinstance(node, ast.SetComp):
        return "a set comprehension"
    if isinstance(node, ast.Call):
        return _forbidden_call(node)
    return ""


def _forbidden_call(node: ast.Call) -> str:
    """Returns the plain name of a forbidden call, or "" when the call is allowed.

    node: one call in the syntax tree.
    """
    function = node.func
    if isinstance(function, ast.Attribute):
        if function.attr == "sort":
            return "a .sort() call (write the loop)"
        named = isinstance(function.value, ast.Name) and function.value.id == "builtins"
        if named and function.attr in BANNED_CALLS:
            return f"builtins.{function.attr}() (not in the C-shaped subset)"
        return ""
    if not isinstance(function, ast.Name):
        return ""
    if function.id in BANNED_CALLS:
        return f"{function.id}() (not in the C-shaped subset)"
    if function.id in KEYED_CALLS:
        for keyword in node.keywords:
            if keyword.arg == "key":
                return f"{function.id}() with a key (write the loop)"
    return ""


def _forbidden_import(node: ast.Import | ast.ImportFrom) -> str:
    """Returns the plain name of a forbidden import, or "" when it is allowed.

    node: one import in the syntax tree. Banned: a name of math outside MATH_ALLOWED, also under another
    name, a banned builtin imported by name, and math itself under another name (the other checks could
    not see through the new name).
    """
    if isinstance(node, ast.Import):
        for alias in node.names:
            if alias.name == "math" and alias.asname is not None:
                return f"import math as {alias.asname} (write math.)"
        return ""
    if node.module == "builtins":
        for alias in node.names:
            if alias.name in BANNED_CALLS:
                return f"from builtins import {alias.name} (not in the C-shaped subset)"
        return ""
    if node.module != "math":
        return ""
    for alias in node.names:
        if alias.name not in MATH_ALLOWED:
            return f"from math import {alias.name} (only {', '.join(MATH_ALLOWED)} of math)"
    return ""


# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("snippet", GOOD_SNIPPETS)
def test_tc_tool_14_the_checker_accepts_code_inside_the_subset(snippet: str) -> None:
    """TC-TOOL-14: plain loops, plain min and max, math.sqrt, list building and ** in arguments are fine."""
    assert find_forbidden(snippet, "good.py") == []


@pytest.mark.parametrize(("snippet", "line", "word"), BAD_SNIPPETS)
def test_tc_tool_15_the_checker_names_file_line_and_construct(snippet: str, line: int, word: str) -> None:
    """TC-TOOL-15: every banned construct is found once, with the file, the line and the construct."""
    findings = find_forbidden(snippet, "bad.py")
    assert len(findings) == 1, findings
    assert findings[0].startswith(f"bad.py:{line}: "), findings
    assert word in findings[0], findings


def test_tc_tool_16_the_checker_reports_every_finding_in_line_order() -> None:
    """TC-TOOL-16: a file with several banned constructs gets one finding for each, sorted by line."""
    source = "a = sorted(x)\nb = y**2\nc = {}\nd = sum(z)\n"
    findings = find_forbidden(source, "many.py")
    assert [finding.split(":")[1] for finding in findings] == ["1", "2", "3", "4"]


@pytest.mark.parametrize("path", RULES_FILES)
def test_tc_tool_17_every_rules_file_keeps_to_the_c_shaped_subset(path: str) -> None:
    """TC-TOOL-17: no rules file holds a construct that its C port could not copy line for line."""
    file = REPO_ROOT / path
    assert file.is_file(), f"{path} is listed in RULES_FILES but does not exist"
    findings = find_forbidden(file.read_text(encoding="utf-8"), path)
    assert findings == [], "\n".join(findings)
