"""Tests that the rules keep the same function names, in the same order, and the same constants in C.

PLAN M2a: "the Python and the C machine hold the same function names in the same order and the same
constants". Three pairs are read: sim/motion.py with sim/elevator_machine.py against
allocator/core/machine.c, allocator/twin/model.py against model.c, allocator/twin/methods.py against
methods.c. Python is read with ast, C with a simple pattern for a function definition at column 0.
Then the named constants (EPS, BRAKE_SLACK, TIE_BAND_S, the event guard and its formula, every limit
of alloc_limits.h, MAX_QUEUE_REPORT) are compared. Every check names the file and the name that
drifted; TC-X-45 proves that on patched copies of the files.
M2b adds Least added time and `explain` to the twin first; TC-X-46 holds the C port to their function
names (M2B_NOT_IN_C_YET) and constants (M2B_CONSTANTS). Until the port it is an expected failure, and
strict: the port makes it pass, and then it moves them into METHODS_PAIR and SHARED_CONSTANTS and removes
the mark (see TC-X-46).

Run: python -m pytest tests/test_names.py
"""

import ast
import re
import shutil
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
MOTION_PY = "sim/motion.py"
MACHINE_PY = "sim/elevator_machine.py"
ENGINE_PY = "sim/engine.py"
TWIN_MODEL_PY = "allocator/twin/model.py"
TWIN_METHODS_PY = "allocator/twin/methods.py"
TWIN_STATE_PY = "allocator/twin/state.py"
MACHINE_C = "allocator/core/machine.c"
MACHINE_H = "allocator/core/machine.h"
MODEL_C = "allocator/core/model.c"
METHODS_C = "allocator/core/methods.c"
ALLOC_H = "allocator/core/alloc.h"
MODEL_H = "allocator/core/model.h"
LIMITS_H = "allocator/core/alloc_limits.h"
BUILD_SPEC = "plans/BUILD_SPEC.md"
C_HEADERS_DIR = "allocator/core"  # every header here is searched for a constant that only Python names
GUARD_FUNCTION = "max_play_events"  # the event guard of BUILD_SPEC 4.3: 8 * trips + 64
C_DEFINITION = re.compile(
    r"^(?:static\s+)?[A-Za-z_][\w\s\*]*?\b(\w+)\("
)  # a definition's first line, column 0
C_DEFINE = re.compile(r"^#define\s+(\w+)\s+(\S+)")  # a named constant of a C header
C_ENUM_VALUE = re.compile(r"^\s+(ALLOC_\w+)\s*=\s*(\(?-?[0-9]+\)?),?")  # a numbered enum value of a header
SPEC_QUEUE = re.compile(r"MAX_QUEUE_REPORT = (\d+)")  # where BUILD_SPEC section 6 gives the number
LIMITS_C_ONLY = (  # limits that are about the C object's memory: the twin has no memory budget to keep
    "LIMIT_TRIP_BYTES",
    "LIMIT_ALLOCATOR_BYTES",
)
SHARED_CONSTANTS = (  # (name, the Python file, the C header): each must hold the same number on both sides
    ("EPS", MOTION_PY, MACHINE_H),
    ("BRAKE_SLACK", MOTION_PY, MACHINE_H),
    ("TIE_BAND_S", MOTION_PY, MACHINE_H),
    ("PLAY_EVENTS_PER_TRIP", MACHINE_PY, MACHINE_H),
    ("PLAY_EVENTS_BASE", MACHINE_PY, MACHINE_H),
    ("PASSENGER_KG", TWIN_STATE_PY, ALLOC_H),
    ("ALLOC_CORE_VERSION", TWIN_STATE_PY, ALLOC_H),
    ("STATUS_IDLE", TWIN_MODEL_PY, MODEL_H),
    ("STATUS_MOVING", TWIN_MODEL_PY, MODEL_H),
    ("STATUS_AT_STOP", TWIN_MODEL_PY, MODEL_H),
    ("ALLOC_ERR_OPEN_TRIPS", TWIN_MODEL_PY, MODEL_H),  # model.h keeps it until alloc.h has its slot
    ("LIMIT_ID_BYTES", ENGINE_PY, LIMITS_H),  # the engine refuses a longer retry id before the run (D42)
    ("ALLOC_METHOD_NEAREST_ELEVATOR", TWIN_STATE_PY, ALLOC_H),  # an enum value of alloc.h
    ("ALLOC_METHOD_LEAST_ADDED_TIME", TWIN_STATE_PY, ALLOC_H),
)
M2B_CONSTANTS = (  # the constants of Least added time and `explain` (M2b), compared like SHARED_CONSTANTS
    ("LIMIT_EXPLAIN_PAGE", TWIN_STATE_PY, LIMITS_H),  # candidates in one `explain` reply (D49)
    ("ALLOC_ERR_NO_REQUEST", TWIN_STATE_PY, ALLOC_H),  # `explain` before any request: an enum value
    ("NEW_LEFT_OVERRUN", TWIN_METHODS_PY, ALLOC_H),  # new_left of a copy that hit MAX_PLAY_EVENTS
)
M2B_NOT_IN_C_YET = (  # the functions of methods.py that the C port of M2b adds to methods.c, in this order
    "is_candidate",  # after nearest_elevator
    "explain_nearest",
    "measure",
    "choose_least",
    "when_of",
    "least_added_time",  # then alloc_set_method, alloc_on_request, alloc_explain, as today
)


@dataclass(frozen=True)
class NamePair:
    """The rules functions of one Python side and of the C file that ports it.

    python: the Python files, in the order their functions come in C. c: the C file.
    prefixes: the C prefix of the methods of each class that is ported (a class not named is not read).
    python_only: Python functions that are not ported (the simulator's own parts).
    c_only: C functions that Python does not need (storage helpers, and the alloc_ part of protocol.py).
    """

    python: tuple[str, ...]
    c: str
    prefixes: tuple[tuple[str, str], ...]
    python_only: tuple[str, ...]
    c_only: tuple[str, ...]


MACHINE_PAIR = NamePair(
    python=(MOTION_PY, MACHINE_PY),
    c=MACHINE_C,
    prefixes=(("Leg", "leg_"), ("ElevatorMachine", "machine_")),
    python_only=(  # the state report, the track pieces and the copy of the simulator (machine.h says so)
        "reported_floor",
        "copy_for_look_ahead",
        "close_segment",
        "_enter",
        "planned_stops",
        "rest_to_rest_time",
    ),
    c_only=("machine_trip_src", "machine_trip_dst", "machine_trip_want", "say", "append"),
)
MODEL_PAIR = NamePair(
    python=(TWIN_MODEL_PY,),
    c=MODEL_C,
    prefixes=(),  # OpenTrip, Tracked and Allocator are records; Tracked.__eq__ is Python only
    python_only=(),
    c_only=(  # floor offsets, finished stops, removing a trip, and what allocator/twin/protocol.py holds
        "trip_floor",
        "trip_want",
        "note_stop",
        "remove_trip",
        "check_elevator",
        "check_config",
        "check_message",
        "alloc_init",
        "alloc_set_config",
        "alloc_on_state",
        "alloc_on_service",
        "alloc_predict",
        "alloc_info",
        "alloc_find_elevator",
        "floor_set_add",
        "floor_set_has",
    ),
)
METHODS_PAIR = NamePair(
    python=(TWIN_METHODS_PY,),
    c=METHODS_C,
    prefixes=(),
    python_only=M2B_NOT_IN_C_YET,  # until the C port of M2b; then ()
    c_only=(),
)

# ---------------------------------------------------------------------------
# HELPERS: reading the files
# ---------------------------------------------------------------------------


def repo_files() -> dict[str, Path]:
    """Returns every file these checks read: its repo-relative name -> its path in this repo."""
    names = [MOTION_PY, MACHINE_PY, ENGINE_PY, TWIN_MODEL_PY, TWIN_METHODS_PY, TWIN_STATE_PY, MACHINE_C]
    names += [MACHINE_H, MODEL_C, METHODS_C, ALLOC_H, MODEL_H, LIMITS_H, BUILD_SPEC]
    found = {name: REPO_ROOT / name for name in names}
    for header in sorted((REPO_ROOT / C_HEADERS_DIR).glob("*.h")):
        found[header.relative_to(REPO_ROOT).as_posix()] = header
    return found


def python_functions(path: Path, pair: NamePair) -> list[str]:
    """Returns the C names of the ported functions of one Python file, in file order.

    path: the file. pair: says which classes are read and which functions are Python only.
    A method gets its class's prefix ("__init__" becomes "init"); a leading "_" is dropped.
    """
    prefixes = dict(pair.prefixes)
    names: list[str] = []
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.ClassDef) and node.name in prefixes:
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name not in pair.python_only:
                    names.append(prefixes[node.name] + item.name.strip("_"))
        if isinstance(node, ast.FunctionDef) and node.name not in pair.python_only:
            names.append(node.name.lstrip("_"))
    return names


def c_functions(path: Path) -> list[str]:
    """Returns the names of the functions defined in a C file, in file order.

    path: the file. A definition starts at column 0; its head may go on over more lines; the next line
    after the head is "{" (Allman braces). A declaration ends with ";" and is not counted.
    """
    names: list[str] = []
    lines = path.read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        found = C_DEFINITION.match(line)
        if found is None:
            continue
        after = index
        while after + 1 < len(lines) and not lines[after].rstrip().endswith((")", ";")):
            after += 1
        if lines[after].rstrip().endswith(")") and after + 1 < len(lines) and lines[after + 1] == "{":
            names.append(found.group(1))
    return names


def python_constants(path: Path) -> dict[str, object]:
    """Returns the module-level constants of a Python file whose value is a literal, by name.

    path: the file. Read with ast, so that a patched copy can be read without importing it.
    """
    found: dict[str, object] = {}
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        target: ast.expr | None = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
        if isinstance(node, ast.AnnAssign):
            target = node.target
        value = node.value if isinstance(node, (ast.Assign, ast.AnnAssign)) else None
        if not isinstance(target, ast.Name) or value is None:
            continue
        try:
            found[target.id] = ast.literal_eval(value)
        except ValueError:
            continue  # an expression, not a plain number or text
    return found


def c_numbers(path: Path) -> dict[str, float]:
    """Returns the #define constants of a C header whose value is one number, by name.

    path: the header. "(-256)" counts as -256; a value that names other constants is not read.
    A numbered value of an enum ("    ALLOC_ERR_NO_CONFIG = -1,") counts as a constant too.
    """
    found: dict[str, float] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = C_DEFINE.match(line) or C_ENUM_VALUE.match(line)
        if match is None:
            continue
        text = match.group(2)
        if text.startswith("(") and text.endswith(")"):
            text = text[1:-1]
        try:
            found[match.group(1)] = float(text)
        except ValueError:
            continue  # HUGE_VAL, a hex flag with a suffix, or a formula of other names
    return found


def c_function_body(path: Path, name: str) -> str:
    """Returns the text between the braces of one C function, or "" when the file does not define it.

    path: the C file. name: the function. Its closing brace is the first "}" at column 0 after the head.
    """
    lines = path.read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        found = C_DEFINITION.match(line)
        if found is None or found.group(1) != name or line.rstrip().endswith(";"):
            continue
        start = index
        while lines[start] != "{":
            start += 1
        end = start
        while lines[end] != "}":
            end += 1
        return "\n".join(lines[start + 1 : end])
    return ""


def python_return(path: Path, name: str) -> str:
    """Returns the expression that one Python function returns, as text, or "" when there is none.

    path: the file. name: a module-level function whose last statement is its only return.
    """
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            last = node.body[len(node.body) - 1]
            if isinstance(last, ast.Return) and last.value is not None:
                return ast.unparse(last.value)
    return ""


def no_space(text: str) -> str:
    """Returns text without any white space. text: a formula."""
    return "".join(text.split())


# ---------------------------------------------------------------------------
# HELPERS: the checks (each returns plain lines that name the file and the name; [] when all is equal)
# ---------------------------------------------------------------------------


def name_differences(pair: NamePair, files: dict[str, Path]) -> list[str]:
    """Returns where a C file and its Python side differ in function names or order.

    pair: the two sides. files: repo-relative name -> the file to read (a test may give a patched copy).
    Only the first difference is told: after it every later place differs too.
    """
    python_names: list[tuple[str, str]] = []  # (C name, the Python file it comes from)
    for name in pair.python:
        for function in python_functions(files[name], pair):
            python_names.append((function, name))
    c_names = [name for name in c_functions(files[pair.c]) if name not in pair.c_only]
    only_names = [name for name, _ in python_names]
    for index in range(max(len(python_names), len(c_names))):
        if index >= len(c_names):
            function, source = python_names[index]
            return [f"{pair.c} has no function {function}, which {source} defines"]
        if index >= len(python_names):
            return [f"{pair.c} defines {c_names[index]}, which {' and '.join(pair.python)} do not"]
        function, source = python_names[index]
        if c_names[index] == function:
            continue
        if function not in c_names:
            return [f"{pair.c} has no function {function}, which {source} defines"]
        if c_names[index] not in only_names:
            return [f"{pair.c} defines {c_names[index]}, which {' and '.join(pair.python)} do not"]
        return [f"{pair.c} defines {c_names[index]} where {source} has {function}: the order differs"]
    return []


def constant_differences(
    files: dict[str, Path], shared: tuple[tuple[str, str, str], ...] = SHARED_CONSTANTS
) -> list[str]:
    """Returns every shared constant whose number differs, or that one side lacks, and a guard formula
    that differs. files: repo-relative name -> the file to read. shared: the constants to compare."""
    found: list[str] = []
    for name, python_file, header in shared:
        found += _one_constant(name, python_file, header, files)
    python_formula = no_space(python_return(files[MACHINE_PY], GUARD_FUNCTION))
    c_formula = no_space(c_function_body(files[MACHINE_C], GUARD_FUNCTION))
    if python_formula == "" or c_formula != f"return{python_formula};":
        found.append(
            f"{MACHINE_C}: {GUARD_FUNCTION} computes {c_formula!r}; {MACHINE_PY} returns {python_formula!r}"
        )
    return found


def limit_differences(files: dict[str, Path]) -> list[str]:
    """Returns every limit of alloc_limits.h that the twin's state.py lacks or holds with another number.

    files: repo-relative name -> the file to read. LIMITS_C_ONLY are about the C memory and are skipped.
    """
    found: list[str] = []
    limits = c_numbers(files[LIMITS_H])
    for name in limits:
        if name not in LIMITS_C_ONLY:
            found += _one_constant(name, TWIN_STATE_PY, LIMITS_H, files)
    if len(limits) < 20:
        found.append(f"{LIMITS_H}: only {len(limits)} limits were read; the pattern no longer fits the file")
    return found


def queue_differences(files: dict[str, Path]) -> list[str]:
    """Returns a difference of MAX_QUEUE_REPORT: the engine against BUILD_SPEC section 6, and against
    any C header that names it. files: repo-relative name -> the file to read.

    The C side reads only the head of a report's queue and whether it is empty (BUILD_SPEC 6), so no C
    file needs this number today; a header that adds it must agree.
    """
    found: list[str] = []
    engine = python_constants(files[ENGINE_PY]).get("MAX_QUEUE_REPORT")
    written = SPEC_QUEUE.search(files[BUILD_SPEC].read_text(encoding="utf-8"))
    if written is None or engine != int(written.group(1)):
        found.append(f"{ENGINE_PY}: MAX_QUEUE_REPORT is {engine!r}; {BUILD_SPEC} section 6 says otherwise")
    for name in sorted(files):
        if name.startswith(C_HEADERS_DIR + "/") and name.endswith(".h"):
            number = c_numbers(files[name]).get("MAX_QUEUE_REPORT")
            if number is not None and number != engine:
                found.append(f"{name}: MAX_QUEUE_REPORT is {number:g}; {ENGINE_PY} has {engine!r}")
    return found


def _one_constant(name: str, python_file: str, header: str, files: dict[str, Path]) -> list[str]:
    """Returns the difference of one constant, or []. name: its name on both sides.
    python_file, header: where it is defined. files: repo-relative name -> the file to read."""
    python_value = python_constants(files[python_file]).get(name)
    c_value = c_numbers(files[header]).get(name)
    if python_value is None:
        return [f"{python_file} has no constant {name}, which {header} defines"]
    if c_value is None:
        return [f"{header} has no constant {name}, which {python_file} defines"]
    if not isinstance(python_value, (int, float)) or isinstance(python_value, bool):
        return [f"{python_file}: {name} is not a number: {python_value!r}"]
    if float(python_value) != c_value:
        return [f"{header}: {name} is {c_value!r}; {python_file} has {python_value!r}"]
    return []


def patched(folder: Path, name: str, old: str, new: str) -> dict[str, Path]:
    """Returns the repo's files with one of them replaced by a patched copy.

    folder: where the copy goes. name: the repo-relative file. old, new: the text to change; old must be
    in the file exactly once, so that the patch really lands.
    """
    files = repo_files()
    text = files[name].read_text(encoding="utf-8")
    assert text.count(old) == 1, f"{name}: the patch text is there {text.count(old)} times"
    copy = folder / name
    copy.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(files[name], copy)
    copy.write_text(text.replace(old, new), encoding="utf-8")
    files[name] = copy
    return files


# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


def test_tc_x_40_machine_c_has_the_functions_of_the_python_machine_in_order() -> None:
    """TC-X-40: machine.c defines the functions of motion.py and elevator_machine.py under the same names
    (with the prefix of machine.h) and in the same order, besides the simulator-only and C-only ones."""
    files = repo_files()
    assert len(python_functions(files[MACHINE_PY], MACHINE_PAIR)) >= 15  # the read really finds them
    assert name_differences(MACHINE_PAIR, files) == []


def test_tc_x_41_model_c_has_the_functions_of_model_py_in_order() -> None:
    """TC-X-41: model.c defines the functions of allocator/twin/model.py, same names, same order."""
    files = repo_files()
    assert len(python_functions(files[TWIN_MODEL_PY], MODEL_PAIR)) >= 12
    assert name_differences(MODEL_PAIR, files) == []


def test_tc_x_42_methods_c_has_the_functions_of_methods_py_in_order() -> None:
    """TC-X-42: methods.c defines the functions of allocator/twin/methods.py, same names, same order."""
    files = repo_files()
    assert python_functions(files[TWIN_METHODS_PY], METHODS_PAIR)[:2] == ["reported_full", "nearest_elevator"]
    assert name_differences(METHODS_PAIR, files) == []


def test_tc_x_43_the_rule_constants_and_the_event_guard_are_equal() -> None:
    """TC-X-43: EPS, BRAKE_SLACK, TIE_BAND_S, the event guard (8 * trips + 64, as a formula too), the
    passenger weight, the core version, the status numbers, the open-trips error code and the id length
    are equal on both sides;
    MAX_QUEUE_REPORT is the number of BUILD_SPEC section 6."""
    files = repo_files()
    assert constant_differences(files) == []
    assert queue_differences(files) == []
    assert (
        no_space(python_return(files[MACHINE_PY], GUARD_FUNCTION))
        == "PLAY_EVENTS_PER_TRIP*trips+PLAY_EVENTS_BASE"
    )


def test_tc_x_44_every_limit_of_the_limits_header_is_in_the_twin() -> None:
    """TC-X-44: every limit and range of alloc_limits.h is in allocator/twin/state.py with the same
    number (besides the two that are about the C object's memory)."""
    files = repo_files()
    assert "LIMIT_OPEN_TRIPS" in c_numbers(files[LIMITS_H]) and "FLOOR_MIN" in c_numbers(files[LIMITS_H])
    assert limit_differences(files) == []


def test_tc_x_45_a_side_that_drifts_is_named_with_its_file_and_name(tmp_path: Path) -> None:
    """TC-X-45: each check fails on a patched copy and names the file and the name that drifted: a
    renamed C function, two Python functions in swapped order, a constant, a limit, a limit the twin
    lacks, the guard's formula, and MAX_QUEUE_REPORT in a C header."""
    renamed = patched(
        tmp_path / "a",
        MODEL_C,
        "static int count_trips(const Allocator *a, int e)\n{",
        "static int count_trip(const Allocator *a, int e)\n{",
    )
    assert name_differences(MODEL_PAIR, renamed) == [
        f"{MODEL_C} has no function count_trips, which {TWIN_MODEL_PY} defines"
    ]
    swapped = patched(tmp_path / "b", TWIN_METHODS_PY, "def reported_full(", "def reported_fuII(")
    text = swapped[TWIN_METHODS_PY].read_text(encoding="utf-8")
    text = text.replace("def nearest_elevator(", "def reported_full(").replace(
        "def reported_fuII(", "def nearest_elevator("
    )
    swapped[TWIN_METHODS_PY].write_text(text, encoding="utf-8")
    assert name_differences(METHODS_PAIR, swapped) == [
        f"{METHODS_C} defines reported_full where {TWIN_METHODS_PY} has nearest_elevator: the order differs"
    ]
    extra = patched(
        tmp_path / "c", MACHINE_C, "int max_play_events(int trips)", "int max_play_event(int trips)"
    )
    assert name_differences(MACHINE_PAIR, extra)[0].startswith(f"{MACHINE_C} has no function max_play_events")
    eps = patched(tmp_path / "d", MACHINE_H, "#define EPS 1e-9", "#define EPS 2e-9")
    assert constant_differences(eps) == [f"{MACHINE_H}: EPS is 2e-09; {MOTION_PY} has 1e-09"]
    limit = patched(tmp_path / "e", LIMITS_H, "#define LIMIT_ELEVATORS 16 ", "#define LIMIT_ELEVATORS 17 ")
    assert limit_differences(limit) == [f"{LIMITS_H}: LIMIT_ELEVATORS is 17.0; {TWIN_STATE_PY} has 16"]
    lacking = patched(tmp_path / "f", TWIN_STATE_PY, "LIMIT_PREDICT_PAGE = 8", "PREDICT_PAGE = 8")
    assert limit_differences(lacking) == [
        f"{TWIN_STATE_PY} has no constant LIMIT_PREDICT_PAGE, which {LIMITS_H} defines"
    ]
    formula = patched(
        tmp_path / "g",
        MACHINE_C,
        "return PLAY_EVENTS_PER_TRIP * trips + PLAY_EVENTS_BASE;",
        "return PLAY_EVENTS_PER_TRIP * trips + PLAY_EVENTS_BASE + 1;",
    )
    differences = constant_differences(formula)
    assert len(differences) == 1 and differences[0].startswith(f"{MACHINE_C}: {GUARD_FUNCTION} computes")
    queue = patched(
        tmp_path / "h", MODEL_H, "#define STATUS_IDLE 0", "#define MAX_QUEUE_REPORT 31\n#define STATUS_IDLE 0"
    )
    assert queue_differences(queue) == [f"{MODEL_H}: MAX_QUEUE_REPORT is 31; {ENGINE_PY} has 32"]


@pytest.mark.xfail(
    strict=True,
    reason="M2b: the twin has Least added time and explain; the C port adds them next. Then: move "
    "M2B_CONSTANTS into SHARED_CONSTANTS, set METHODS_PAIR.python_only to (), remove this mark.",
)
def test_tc_x_46_methods_c_has_least_added_time_and_explain_as_the_twin_does() -> None:
    """TC-X-46: methods.c defines every function of methods.py, the M2b ones of M2B_NOT_IN_C_YET
    included, under the same names and in the same order; LIMIT_EXPLAIN_PAGE, ALLOC_ERR_NO_REQUEST and
    NEW_LEFT_OVERRUN hold the same numbers in the C headers as in the twin."""
    files = repo_files()
    full = replace(METHODS_PAIR, python_only=())
    assert python_functions(files[TWIN_METHODS_PY], full)[2:4] == ["is_candidate", "explain_nearest"]
    assert name_differences(full, files) + constant_differences(files, M2B_CONSTANTS) == []
