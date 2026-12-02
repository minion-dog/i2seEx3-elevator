"""Builds and runs the C unit tests of the allocator core (allocator/tests/).

Each C test program checks one part of the core: its tests carry the ids TC-ALC-101 and up, and the
hundreds digit says which program holds them. A program prints one line for every failed check and
ends with a non-zero code; the tests here then show everything it printed.
The programs are built with every warning as an error. EX3_SANITIZE=1 adds the sanitizers.

Run: python -m pytest tests/test_c_core.py
     EX3_SANITIZE=1 python -m pytest tests/test_c_core.py
"""

import json
import re
import subprocess
from pathlib import Path

from tools import c_build

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
CORE_DIR = REPO_ROOT / "allocator" / "core"
C_TESTS_DIR = REPO_ROOT / "allocator" / "tests"
RUN_TIMEOUT_S = 120.0  # a C test program runs in well under a second; the sanitizers make it slower
ALLOCATOR_BUDGET_BYTES = 72 * 1024  # the whole Allocator object must fit in 72 KB (PLAN D18)
SIZE_LINE = re.compile(r"sizeof\(Allocator\) = (\d+) bytes")  # printed by test_nearest.c
STANDIN_SOURCE = REPO_ROOT / "allocator" / "host" / "standin.c"
EXAMPLE_CONFIG = REPO_ROOT / "contract" / "example.config.json"
OPEN_TRIPS_LIMIT = 512  # passengers assigned and not arrived yet (BUILD_SPEC 8.4, LIMIT_OPEN_TRIPS)
REQUEST_TIME_S = 4.0  # every request comes at this one moment, so no trip can have ended
C_SOURCES = ("allocator/core/*.c", "allocator/core/*.h", "allocator/host/standin.c")  # checked for style
MATH_LIBS: tuple[str, ...] = (
    () if c_build.IS_WINDOWS else ("m",)
)  # machine.c calls sqrt: libm with gcc and clang
DEFINITION_HEAD = re.compile(r"^[A-Za-z_].*\)$")  # the first line of a function definition, at column 0
BRACE_ON_SAME_LINE = re.compile(r"^\s*(typedef\s+)?(enum|struct)\b[^;]*\{")  # not Allman (CLAUDE.md)


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def run_c_test(name: str) -> str:
    """Builds one C test program together with the whole core, runs it and returns what it printed.

    name: the program's name without ".c", for example "test_json_reader".
    Fails the calling test, showing the program's output, when the program reports a failed check.
    """
    sources = [C_TESTS_DIR / f"{name}.c", *sorted(CORE_DIR.glob("*.c"))]
    built = c_build.build(sources, name, include_dirs=[CORE_DIR, C_TESTS_DIR], libs=MATH_LIBS)
    done = subprocess.run(
        [str(built.output)],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=RUN_TIMEOUT_S,
        check=False,
    )
    output = done.stdout + done.stderr
    assert done.returncode == 0, f"{name} (built with {built.compiler.name}) failed:\n{output}"
    assert " 0 failed" in output, f"{name} did not print its totals:\n{output}"
    return output


# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


def test_tc_alc_1_json_reader_tests_pass() -> None:
    """TC-ALC-1: the strict JSON reader passes its C tests (TC-ALC-101 and up)."""
    run_c_test("test_json_reader")


def test_tc_alc_2_line_reader_tests_pass() -> None:
    """TC-ALC-2: the line reader passes its C tests (TC-ALC-201 and up)."""
    run_c_test("test_line_reader")


def test_tc_alc_3_nearest_elevator_tests_pass() -> None:
    """TC-ALC-3: the Allocator object and Nearest elevator pass their C tests (TC-ALC-301 and up)."""
    run_c_test("test_nearest")


def test_tc_alc_4_protocol_tests_pass() -> None:
    """TC-ALC-4: one line in, one line out: the protocol passes its C tests (TC-ALC-401 and up)."""
    run_c_test("test_protocol")


def test_tc_alc_5_allocator_object_fits_its_memory_budget() -> None:
    """TC-ALC-5: sizeof(Allocator), as the C test prints it, is at most 72 KB (PLAN D18)."""
    output = run_c_test("test_nearest")
    found = SIZE_LINE.search(output)
    assert found is not None, f"test_nearest did not print sizeof(Allocator):\n{output}"
    print(found.group(0))
    assert 0 < int(found.group(1)) <= ALLOCATOR_BUDGET_BYTES


def test_tc_alc_6_one_open_trip_more_than_the_limit_is_an_error() -> None:
    """TC-ALC-6: 512 open trips are answered; the 513th request gets an error and changes nothing (V12)."""
    sources = [STANDIN_SOURCE, *sorted(CORE_DIR.glob("*.c"))]
    built = c_build.build(
        sources, "standin", include_dirs=[CORE_DIR], libs=(*c_build.SOCKET_LIBS, *MATH_LIBS)
    )
    config = json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
    lines = [json.dumps({"type": "config", "body": config})]
    for number in range(OPEN_TRIPS_LIMIT + 2):
        body = {"request_id": f"R{number}", "time_s": REQUEST_TIME_S, "src": 0, "dst": 5}
        lines.append(json.dumps({"type": "request", "body": body}))
    done = subprocess.run(
        [str(built.output), "--stdio"],
        input="\n".join(lines) + "\n",
        capture_output=True,
        encoding="utf-8",
        timeout=RUN_TIMEOUT_S,
        check=False,
    )
    kinds = [json.loads(reply)["type"] for reply in done.stdout.splitlines()]
    assert kinds == ["ack"] + ["response"] * OPEN_TRIPS_LIMIT + ["error", "error"]


def test_tc_alc_8_tracked_model_tests_pass() -> None:
    """TC-ALC-8: allocator/tests/test_model.c (TC-ALC-601 to 628): the tracked model and `predict`."""
    output = run_c_test("test_model")
    assert "sizeof(Allocator) = " in output


def test_tc_alc_9_least_added_time_and_explain_tests_pass() -> None:
    """TC-ALC-9: allocator/tests/test_lat.c (TC-ALC-901 to 912): Least added time, `explain` and the work
    counters; the largest `explain` page fits LIMIT_REPLY_BYTES and sizeof(Allocator) its budget."""
    output = run_c_test("test_lat")
    assert "largest explain page = " in output and "sizeof(Allocator) = " in output
    print(output)


def test_tc_alc_7_every_function_has_a_comment_and_braces_are_allman() -> None:
    """TC-ALC-7: in the core and the stand-in every function definition has a comment right above it,
    and no enum or struct opens its brace on its own first line (CLAUDE.md: C style)."""
    problems: list[str] = []
    for pattern in C_SOURCES:
        for path in sorted(REPO_ROOT.glob(pattern)):
            lines = path.read_text(encoding="utf-8").splitlines()
            for index, line in enumerate(lines):
                where = f"{path.relative_to(REPO_ROOT)}:{index + 1}"
                if BRACE_ON_SAME_LINE.match(line):
                    problems.append(f"{where}: brace on the same line: {line.strip()}")
                is_definition = index + 1 < len(lines) and lines[index + 1] == "{"
                if DEFINITION_HEAD.match(line) and is_definition:
                    above = lines[index - 1].rstrip() if index > 0 else ""
                    if not above.endswith("*/"):
                        problems.append(f"{where}: no comment above {line.strip()}")
    assert problems == [], "\n".join(problems)
