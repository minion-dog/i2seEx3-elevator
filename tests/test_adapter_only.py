"""Tests of decision D4: only the adapter files know the class contract's key names.

The key names are read from the class schema (contract/elevator-contract.schema.json). A name that
appears inside a string in a Python file under sim/ may appear only in sim/contract_io.py; inside a
string in a C file under allocator/ (not its tests, which are test data) only in allocator/core/protocol.c;
inside a string in a Python file under allocator/ (the twin) only in allocator/twin/protocol.py.
Docstrings and comments are prose, not code, and are not read. The scanners are tried on planted text
first, so that a scan that finds nothing is known to be able to find something.

Run: python -m pytest tests/test_adapter_only.py
"""

import ast
import json
import re
from collections.abc import Callable
from pathlib import Path

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = REPO_ROOT / "contract" / "elevator-contract.schema.json"
SIM_DIR = REPO_ROOT / "sim"
ALLOCATOR_DIR = REPO_ROOT / "allocator"
PYTHON_ADAPTER = "sim/contract_io.py"  # the only Python file that knows the class format (BUILD_SPEC 2)
C_ADAPTER = "allocator/core/protocol.c"  # the only C file that knows the class format (BUILD_SPEC 2)
TWIN_ADAPTER = (
    "allocator/twin/protocol.py"  # the twin's one file that names keys, through contract_io (BUILD_SPEC 2)
)
C_TEST_DIR = "allocator/tests"  # C tests: their strings are test data, which may name the keys
C_SUFFIXES = (".c", ".h")
# Contract key names that are also plain English words or names of our own formats, so they appear in
# our own messages and texts for their own reasons. Without this list every error message that says
# "floor" would fail the test. The names that stay are the long ones only the contract uses.
GENERIC_KEYS = frozenset(
    {
        "address",  # "an allocator's address"
        "building",  # prose, and the "building" key of recording.json (BUILD_SPEC 10)
        "dst",  # our own records use src and dst for the floors of a trip
        "elevator_id",  # also a key of our own messages (service, explain, predict) and of stops.csv
        "elevators",  # prose, and a key of recording.json
        "event",  # prose: "an elevator event"
        "floor",  # prose
        "floors",  # prose, and a key of recording.json
        "id",  # a key of recording.json
        "max",  # prose
        "mean",  # prose
        "metadata",  # prose
        "min",  # prose
        "name",  # prose, and keys of our scenario file and recording.json
        "notes",  # prose
        "persons",  # prose
        "queue",  # Python's queue module, used by the link
        "request_id",  # prose in error messages that quote an id
        "seed",  # prose, and our scenario file's traffic seed (BUILD_SPEC 9)
        "src",  # see dst
        "std",  # prose
        "time_s",  # also a key of our own messages (service, predict) and a column of retries.csv
    }
)
# Single places outside the adapters where our own file format (BUILD_SPEC 10) asks for the same word as
# the contract. Each is a (file, key) pair, so a new use anywhere else still fails.
ALLOWED_ELSEWHERE = frozenset(
    {
        ("sim/recording.py", "lobby_floor"),  # recording.json: "building": {"name", "floors", "lobby_floor"}
    }
)
PLANTED_PYTHON = (  # a key in a docstring (prose, allowed) and in a string of code (not allowed)
    '"""Reads max_persons from somewhere."""\n'
    "\n"
    "def limit(body: dict) -> int:\n"
    '    """Returns the limit; max_persons is the key."""\n'
    '    return body["max_persons"]\n'
)
PLANTED_C = (  # a key in comments (allowed) and in a string (not allowed), next to an escaped quote
    '/* the key max_persons */\n// door_open_s too\nstatic const char *k = "say \\"hi\\" max_persons";\n'
)

# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def contract_keys() -> set[str]:
    """Returns every key name the class schema defines: the names under each "properties"."""
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    keys: set[str] = set()
    pending: list[object] = [schema]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            properties = item.get("properties")
            if isinstance(properties, dict):
                keys.update(properties)
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return keys


def keys_in(text: str, keys: set[str]) -> set[str]:
    """Returns the keys that appear in a text as whole words. text: a string's value. keys: the names."""
    found: set[str] = set()
    for key in keys:
        if re.search(r"(?<![A-Za-z0-9_])" + re.escape(key) + r"(?![A-Za-z0-9_])", text):
            found.add(key)
    return found


def python_strings(source: str) -> list[str]:
    """Returns the values of the string literals of a Python source, docstrings left out.

    source: the file's text. The parts of an f-string count as strings too.
    """
    tree = ast.parse(source)
    docstrings: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                docstrings.add(id(first.value))
    values: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
            values.append(node.value)
    return values


def c_strings(source: str) -> list[str]:
    """Returns the string literals of a C source, comments left out. source: the file's text."""
    without_blocks = re.sub(r"/\*.*?\*/", " ", source, flags=re.DOTALL)
    without_comments = re.sub(r"//[^\n]*", " ", without_blocks)
    return re.findall(r'"((?:[^"\\\n]|\\.)*)"', without_comments)


def scan(files: list[Path], read_strings: Callable[[str], list[str]], keys: set[str]) -> dict[str, set[str]]:
    """Returns, for each file with a hit, the keys found in its strings.

    files: the files to read. read_strings: python_strings or c_strings. keys: the names to look for.
    """
    hits: dict[str, set[str]] = {}
    for path in files:
        found: set[str] = set()
        for value in read_strings(path.read_text(encoding="utf-8", errors="replace")):
            found |= keys_in(value, keys)
        if found:
            hits[path.relative_to(REPO_ROOT).as_posix()] = found
    return hits


def outside_adapter(hits: dict[str, set[str]], adapter: str) -> list[tuple[str, str]]:
    """Returns the (file, key) pairs found outside the adapter and not allowed elsewhere.

    hits: the result of scan(). adapter: the one file that may name every key.
    """
    wrong: list[tuple[str, str]] = []
    for name in sorted(hits):
        for key in sorted(hits[name]):
            if name != adapter and (name, key) not in ALLOWED_ELSEWHERE:
                wrong.append((name, key))
    return wrong


def python_files() -> list[Path]:
    """Returns every Python file under sim/, sorted."""
    return sorted(SIM_DIR.rglob("*.py"))


def c_files() -> list[Path]:
    """Returns every C file under allocator/ that is not a C test, sorted."""
    found: list[Path] = []
    for path in sorted(ALLOCATOR_DIR.rglob("*")):
        relative = path.relative_to(REPO_ROOT).as_posix()
        if path.suffix in C_SUFFIXES and not relative.startswith(C_TEST_DIR + "/"):
            found.append(path)
    return found


# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


def test_tc_con_25_the_key_list_comes_from_the_schema() -> None:
    """TC-CON-25: the key names are read from the class schema; the generic list holds only real keys."""
    keys = contract_keys()
    for key in ("max_speed_floors_per_s", "acceleration_floors_per_s2", "boarding_time_s", "load_kg"):
        assert key in keys
    assert GENERIC_KEYS <= keys, sorted(GENERIC_KEYS - keys)  # a word that is no key here is a typing mistake
    assert len(keys - GENERIC_KEYS) >= 10  # enough long names stay to make the check worth something


def test_tc_con_26_the_scanners_find_a_planted_key(tmp_path: Path) -> None:
    """TC-CON-26: a key inside a string is found, in Python and in C; in a docstring or comment it is not."""
    keys = contract_keys()
    assert keys_in(" ".join(python_strings(PLANTED_PYTHON)), keys) == {"max_persons"}
    assert keys_in(" ".join(c_strings(PLANTED_C)), keys) == {"max_persons"}
    assert keys_in("my_max_persons_x and max_personsx", keys) == set()  # only whole words count
    planted = tmp_path / "planted.py"
    planted.write_text('KEY = f"{1} door_open_s"\n', encoding="utf-8")
    assert python_strings(planted.read_text(encoding="utf-8")) == [" door_open_s"]


def test_tc_con_27_only_contract_io_names_contract_keys_in_python() -> None:
    """TC-CON-27: D4: under sim/, a contract key name is in a string only in sim/contract_io.py."""
    keys = contract_keys() - GENERIC_KEYS
    hits = scan(python_files(), python_strings, keys)
    assert outside_adapter(hits, PYTHON_ADAPTER) == []
    assert "max_speed_floors_per_s" in hits[PYTHON_ADAPTER]  # the scan sees the adapter's own keys


def test_tc_con_28_only_protocol_c_names_contract_keys_in_c() -> None:
    """TC-CON-28: D4: under allocator/ (not its C tests) a contract key is in a string only in protocol.c."""
    keys = contract_keys() - GENERIC_KEYS
    files = c_files()
    assert REPO_ROOT / C_ADAPTER in files
    hits = scan(files, c_strings, keys)
    assert outside_adapter(hits, C_ADAPTER) == []
    assert "max_speed_floors_per_s" in hits[C_ADAPTER]  # the scan sees the adapter's own keys


def test_tc_con_29_only_the_twin_protocol_names_contract_keys_in_the_twin() -> None:
    """TC-CON-29: D4 for the twin (BUILD_SPEC 2): under allocator/, a contract key is in a string of a Python
    file only in allocator/twin/protocol.py, which reads every body through sim/contract_io.py."""
    keys = contract_keys() - GENERIC_KEYS
    files = sorted(ALLOCATOR_DIR.rglob("*.py"))
    assert REPO_ROOT / TWIN_ADAPTER in files and len(files) >= 5
    hits = scan(files, python_strings, keys)
    assert outside_adapter(hits, TWIN_ADAPTER) == []
