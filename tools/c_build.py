"""Finds a C compiler on this computer and builds a small C program with the project's flags.

Used by the tests and by tools/tool_check.py. It is not a build system: it compiles a few files into
one program. Run it by hand to see which compilers were found:
    python tools/c_build.py
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

STRICT_FLAGS = ["-std=c99", "-Wall", "-Wextra", "-Wpedantic", "-Werror"]  # every warning is an error
NUMBER_FLAGS = ["-ffp-contract=off"]  # same floating-point results on the PC and on the chip (PLAN §3)
SANITIZER_FLAGS = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer", "-g"]  # Linux and CI only
WINDOWS_SOCKET_LIB = "ws2_32"  # the Windows sockets library
SANITIZE_ENV = "EX3_SANITIZE"  # set to 1 to build with the sanitizers
COMPILER_ENV = "EX3_CC"  # set to gcc, clang, msvc or zig to use only that compiler (used by the CI checks)
COMPILE_TIMEOUT_S = 120.0  # one compile never needs longer than this
IS_WINDOWS = os.name == "nt"


# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Compiler:
    """One C compiler found on this computer.

    name: a short name for reports, for example "gcc" or "zig cc".
    command: the words that start it, for example ["gcc"] or [python, "-m", "ziglang", "cc"].
    msvc: True for Microsoft's cl, which takes different options.
    """

    name: str
    command: tuple[str, ...]
    msvc: bool = False


@dataclass(frozen=True)
class BuildResult:
    """The outcome of one successful build.

    output: the program that was built. compiler: the compiler that built it.
    """

    output: Path
    compiler: Compiler


class BuildError(RuntimeError):
    """Raised when no compiler on this computer could build the program."""


def find_compilers() -> list[Compiler]:
    """Returns the C compilers found on this computer, in the order they are tried.

    Order: gcc, clang, Microsoft cl, then Zig's C compiler from the pip package "ziglang".
    When EX3_CC names one compiler, only that one is returned (or nothing, if it is not installed).
    """
    found: list[Compiler] = []
    for name in ("gcc", "clang"):
        if shutil.which(name):
            found.append(Compiler(name=name, command=(name,)))
    if IS_WINDOWS and shutil.which("cl"):
        found.append(Compiler(name="msvc", command=("cl",), msvc=True))
    if importlib.util.find_spec("ziglang") is not None:
        found.append(Compiler(name="zig cc", command=(sys.executable, "-m", "ziglang", "cc")))
    wanted = os.environ.get(COMPILER_ENV, "")
    if wanted:
        found = [compiler for compiler in found if compiler.name.startswith(wanted)]
    return found


def compile_command(compiler: Compiler, sources: list[Path], output: Path, sanitize: bool) -> list[str]:
    """Returns the full command line that builds the sources into one program.

    compiler: which compiler to use. sources: the .c files. output: the program to write.
    sanitize: add the address and undefined-behaviour sanitizers (not on Windows, not with cl).
    """
    source_args = [str(source) for source in sources]
    if compiler.msvc:
        return [
            *compiler.command,
            "/nologo",
            "/W4",
            "/WX",
            *source_args,
            f"/Fe:{output}",
            f"{WINDOWS_SOCKET_LIB}.lib",
        ]
    command = [*compiler.command, *STRICT_FLAGS, *NUMBER_FLAGS]
    if sanitize and not IS_WINDOWS:
        command += SANITIZER_FLAGS
    command += [*source_args, "-o", str(output)]
    if IS_WINDOWS:
        command.append(f"-l{WINDOWS_SOCKET_LIB}")
    return command


def build(sources: list[Path], output: Path, sanitize: bool | None = None) -> BuildResult:
    """Builds the sources into one program with the first compiler that manages it.

    sources: the .c files. output: the program to write, without ".exe" (added on Windows).
    sanitize: True or False, or None to follow the EX3_SANITIZE setting.
    Returns the program's path and the compiler used.
    Raises BuildError with every compiler's message if none succeeded.
    """
    if sanitize is None:
        sanitize = os.environ.get(SANITIZE_ENV) == "1"
    if IS_WINDOWS and output.suffix != ".exe":
        output = output.with_suffix(".exe")
    compilers = find_compilers()
    if not compilers:
        raise BuildError("no C compiler found (looked for gcc, clang, cl and the pip package ziglang)")
    failures: list[str] = []
    for compiler in compilers:
        command = compile_command(compiler, sources, output, sanitize)
        done = subprocess.run(
            command, capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S, cwd=output.parent, check=False
        )
        if done.returncode == 0 and output.exists():
            return BuildResult(output=output, compiler=compiler)
        failures.append(f"{compiler.name}: {(done.stderr or done.stdout).strip()}")
    raise BuildError("every compiler failed:\n" + "\n".join(failures))


# ---------------------------------------------------------------------------
# ENTRY
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    names = [compiler.name for compiler in find_compilers()]
    print("C compilers found:", ", ".join(names) if names else "none")
