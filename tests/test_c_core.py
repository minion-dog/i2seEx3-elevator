"""Builds and runs the C unit tests of the allocator core (allocator/tests/).

Each C test program checks one part of the core: its tests carry the ids TC-ALC-101 and up, and the
hundreds digit says which program holds them. A program prints one line for every failed check and
ends with a non-zero code; the tests here then show everything it printed.
The programs are built with every warning as an error. EX3_SANITIZE=1 adds the sanitizers.

Run: python -m pytest tests/test_c_core.py
     EX3_SANITIZE=1 python -m pytest tests/test_c_core.py
"""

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


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def run_c_test(name: str) -> str:
    """Builds one C test program together with the whole core, runs it and returns what it printed.

    name: the program's name without ".c", for example "test_json_reader".
    Fails the calling test, showing the program's output, when the program reports a failed check.
    """
    sources = [C_TESTS_DIR / f"{name}.c", *sorted(CORE_DIR.glob("*.c"))]
    built = c_build.build(sources, name, include_dirs=[CORE_DIR, C_TESTS_DIR])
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
