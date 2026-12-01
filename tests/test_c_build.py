"""Tests for tools/c_build.py: the helper that finds a C compiler and builds a small program.

Run: python -m pytest tests/test_c_build.py
"""

import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from tools import c_build

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

CLEAN_PROGRAM = """#include <stdio.h>
int main(void)
{
    printf("ok\\n");
    return 0;
}
"""
# An unused variable: a warning, so an error in a strict build and fine in a plain one.
WARNING_PROGRAM = """int main(void)
{
    int unused_number = 3;
    return 0;
}
"""
# Signed overflow: undefined behaviour that only the sanitizers see.
OVERFLOW_PROGRAM = """#include <limits.h>
#include <stdlib.h>
int main(int argc, char **argv)
{
    int big = INT_MAX - 1 + argc;      /* argc is 2 when one argument is given */
    (void)argv;
    return big + argc > 0 ? 0 : 1;
}
"""


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def write_source(folder: Path, name: str, text: str) -> Path:
    """Returns the path of a new C file with the given text.

    folder: where to write it. name: the file name. text: the C source.
    """
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


def test_tc_tool_7_a_program_is_built_once_and_reused(tmp_path: Path) -> None:
    """TC-TOOL-7: the same sources and flags give the same file; the second call does not compile again."""
    # A fresh marker makes this source new on every test run, so the first build really compiles.
    source = write_source(tmp_path, "clean.c", CLEAN_PROGRAM + f"/* {uuid.uuid4().hex} */\n")
    first = c_build.build([source], "tc_tool_7")
    second = c_build.build([source], "tc_tool_7")
    try:
        assert first.cached is False
        assert second.cached is True
        assert second.output == first.output
        assert c_build.BUILD_DIR in first.output.parents
        done = subprocess.run([str(first.output)], capture_output=True, encoding="utf-8", check=False)
        assert done.stdout.strip() == "ok"
    finally:
        first.output.unlink(missing_ok=True)


def test_tc_tool_8_a_warning_fails_a_strict_build_only(tmp_path: Path) -> None:
    """TC-TOOL-8: tests and CI treat every warning as an error; the demo build on an unknown PC does not."""
    source = write_source(tmp_path, "warning.c", WARNING_PROGRAM + f"/* {tmp_path.name} */\n")
    with pytest.raises(c_build.BuildError):
        c_build.build([source], "tc_tool_8", strict=True)
    assert c_build.build([source], "tc_tool_8", strict=False).output.exists()


def test_tc_tool_9_one_named_compiler_can_be_forced(monkeypatch: pytest.MonkeyPatch) -> None:
    """TC-TOOL-9: EX3_CC keeps only the named compiler, and a compiler that is not installed gives none."""
    monkeypatch.setenv(c_build.COMPILER_ENV, "no-such-compiler")
    assert c_build.find_compilers() == []
    monkeypatch.delenv(c_build.COMPILER_ENV)
    everyone = c_build.find_compilers()
    assert everyone != []
    monkeypatch.setenv(c_build.COMPILER_ENV, everyone[0].name)
    assert [compiler.name for compiler in c_build.find_compilers()] == [everyone[0].name]


@pytest.mark.skipif(c_build.IS_WINDOWS, reason="the sanitizers run on Linux and in CI only")
def test_tc_tool_10_undefined_behaviour_ends_a_sanitized_program_with_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TC-TOOL-10: with the sanitizers on, a signed overflow is not just printed: the program fails."""
    monkeypatch.setenv(c_build.COMPILER_ENV, "gcc")
    if not c_build.find_compilers():
        pytest.skip("gcc is not installed here")
    source = write_source(tmp_path, "overflow.c", OVERFLOW_PROGRAM + f"/* {tmp_path.name} */\n")
    built = c_build.build([source], "tc_tool_10", sanitize=True)
    done = subprocess.run([str(built.output), "x"], capture_output=True, encoding="utf-8", check=False)
    assert done.returncode != 0
    assert "overflow" in done.stderr


def test_tc_tool_17_a_compiler_that_takes_too_long_is_given_up_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TC-TOOL-17: with a short time limit a slow compiler fails in plain words; the demo is not blocked."""
    slow = c_build.Compiler(name="slow", command=(sys.executable, "-c", "import time; time.sleep(30)"))
    monkeypatch.setattr(c_build, "find_compilers", lambda: [slow])
    source = write_source(tmp_path, "clean.c", CLEAN_PROGRAM + f"/* {uuid.uuid4().hex} */\n")
    with pytest.raises(c_build.BuildError, match="gave no result within 0.5 s"):
        c_build.build([source], "tc_tool_17", timeout_s=0.5)
