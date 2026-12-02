"""Finds a C compiler on this computer and builds a small C program with the project's flags.

Used by the tests, by tools/tool_check.py and by the demo. It is not a build system: it compiles a few
files into one program inside the project's own `build` folder, and reuses a program it built before.

Run it by hand to see which compilers were found:
    python tools/c_build.py
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = REPO_ROOT / "build"  # every built program, temp file and compiler cache stays inside the project
IS_WINDOWS = os.name == "nt"
SOCKET_LIBS: tuple[str, ...] = (
    ("ws2_32",) if IS_WINDOWS else ()
)  # what a program with sockets links on Windows

BASE_FLAGS = ["-std=c99", "-O1"]  # one language level and one optimisation level for every compiler
NUMBER_FLAGS = ["-ffp-contract=off"]  # same floating-point results on the PC and on the chip (PLAN section 3)
# Microsoft's C headers call strcpy, sprintf and the like "unsafe"; under -Werror that note would stop a
# build that is plain C99. Only clang with those headers is affected (zig and MinGW gcc bring their own).
WINDOWS_FLAGS = ["-D_CRT_SECURE_NO_WARNINGS"] if IS_WINDOWS else []
STRICT_FLAGS = ["-Wall", "-Wextra", "-Wpedantic", "-Werror", "-Wdouble-promotion", "-Wfloat-conversion"]
FRAME_FLAG = "-Wframe-larger-than=512"  # no big arrays on the stack: the chip's stack is 8 KB (D18)
SANITIZER_FLAGS = [
    "-fsanitize=address,undefined,float-divide-by-zero,float-cast-overflow",
    "-fno-sanitize-recover=all",  # any sanitizer report ends the program with an error, so a test sees it
    "-fno-omit-frame-pointer",
    "-g",
]
SANITIZE_ENV = "EX3_SANITIZE"  # set to 1 to build with the sanitizers (Linux and CI)
COMPILER_ENV = "EX3_CC"  # set to gcc, clang or zig to use only that compiler (used by the CI checks)
COMPILE_TIMEOUT_S = 600.0  # the very first Zig build fills a cache and can take over a minute
PROBE_TIMEOUT_S = 20.0  # asking a compiler what machine it builds for
SIXTY_FOUR_BIT = ("x86_64", "aarch64", "arm64")  # an old 32-bit gcc computes doubles differently: not used
FINGERPRINT_CHARS = 12  # how much of the hash goes into a built program's name


# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Compiler:
    """One C compiler found on this computer.

    name: a short name for reports, for example "gcc" or "zig cc".
    command: the words that start it, for example ("gcc",) or (python, "-m", "ziglang", "cc").
    """

    name: str
    command: tuple[str, ...]


@dataclass(frozen=True)
class BuildResult:
    """The outcome of one successful build.

    output: the program. compiler: the compiler that built it.
    seconds: how long the compile took (0.0 when the program was already there).
    cached: True when a program built earlier was reused.
    """

    output: Path
    compiler: Compiler
    seconds: float
    cached: bool


class BuildError(RuntimeError):
    """Raised when no compiler on this computer could build the program."""


def find_compilers() -> list[Compiler]:
    """Returns the usable C compilers of this computer, in the order they are tried.

    Windows: Zig first when it is installed, then a 64-bit gcc or clang. Elsewhere: gcc, clang, then Zig.
    When EX3_CC names one compiler, only that one is returned (or nothing, if it is not installed).
    """
    native: list[Compiler] = []
    for name in ("gcc", "clang"):
        if shutil.which(name) and _builds_for_64_bit(name):
            native.append(Compiler(name=name, command=(name,)))
    zig: list[Compiler] = []
    if importlib.util.find_spec("ziglang") is not None:
        zig.append(Compiler(name="zig cc", command=(sys.executable, "-m", "ziglang", "cc")))
    found = zig + native if IS_WINDOWS else native + zig
    wanted = os.environ.get(COMPILER_ENV, "")
    if wanted:
        found = [compiler for compiler in found if compiler.name.startswith(wanted)]
    return found


def build(
    sources: Sequence[Path],
    name: str,
    *,
    include_dirs: Sequence[Path] = (),
    defines: Sequence[str] = (),
    libs: Sequence[str] = (),
    strict: bool = True,
    sanitize: bool | None = None,
    timeout_s: float = COMPILE_TIMEOUT_S,
) -> BuildResult:
    """Builds the sources into one program with the first compiler that manages it.

    sources: the .c files. name: the program's base name; the file is build/<name>-<hash>, so a second
    call with the same sources, flags and compiler returns the program that is already there.
    include_dirs: folders for #include. defines: names for -D, like "EX3_TEST" or "LIMIT=8".
    libs: libraries to link, like SOCKET_LIBS.
    strict: True in tests and CI (every warning is an error); False for the demo on an unknown PC.
    sanitize: True or False, or None to follow the EX3_SANITIZE setting. Never on Windows.
    timeout_s: how long one compiler may take, in seconds. The demo passes a short time, so that a
    slow first build never keeps the user waiting; the tests keep the long default.
    Raises BuildError with every compiler's message if none succeeded.
    """
    if sanitize is None:
        sanitize = os.environ.get(SANITIZE_ENV) == "1"
    sanitize = sanitize and not IS_WINDOWS
    compilers = find_compilers()
    if not compilers:
        raise BuildError("no C compiler found (looked for gcc, clang and the pip package ziglang)")
    failures: list[str] = []
    for compiler in compilers:
        flags = _flags(strict, sanitize, include_dirs, defines)
        output = _output_path(name, compiler, flags, sources, include_dirs, libs)
        if output.exists():
            return BuildResult(output=output, compiler=compiler, seconds=0.0, cached=True)
        started = time.monotonic()
        problem = _compile(compiler, flags, sources, libs, output, timeout_s)
        if problem is None:
            return BuildResult(
                output=output, compiler=compiler, seconds=time.monotonic() - started, cached=False
            )
        failures.append(f"{compiler.name}: {problem}")
    raise BuildError("every compiler failed:\n" + "\n".join(failures))


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def _builds_for_64_bit(name: str) -> bool:
    """Returns whether a gcc or clang on the PATH builds 64-bit programs.

    name: "gcc" or "clang". Only checked on Windows, where an old 32-bit MinGW may still be installed.
    """
    if not IS_WINDOWS:
        return True
    try:
        done = subprocess.run(
            [name, "-dumpmachine"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=PROBE_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0 and done.stdout.strip().startswith(SIXTY_FOUR_BIT)


def _flags(strict: bool, sanitize: bool, include_dirs: Sequence[Path], defines: Sequence[str]) -> list[str]:
    """Returns the compiler options for one build, without sources, libraries and output.

    strict: add the warnings and make them errors. sanitize: add the sanitizers.
    include_dirs: folders for #include. defines: names for -D.
    """
    flags = [*BASE_FLAGS, *NUMBER_FLAGS, *WINDOWS_FLAGS]
    if strict:
        flags += STRICT_FLAGS
        if not sanitize:
            flags.append(
                FRAME_FLAG
            )  # the sanitizers enlarge every stack frame, so this check runs without them
    if sanitize:
        flags += SANITIZER_FLAGS
    for folder in include_dirs:
        flags.append("-I" + _relative(folder))
    for define in defines:
        flags.append("-D" + define)
    return flags


def _output_path(
    name: str,
    compiler: Compiler,
    flags: Sequence[str],
    sources: Sequence[Path],
    include_dirs: Sequence[Path],
    libs: Sequence[str],
) -> Path:
    """Returns where the program of this exact build lives: build/<name>-<hash of everything that shapes it>.

    Naming by hash means a rebuilt program never overwrites one that is still running, and an unchanged
    program is not built twice.
    """
    digest = hashlib.sha256()
    digest.update(compiler.name.encode())
    digest.update(" ".join([*flags, *libs]).encode())
    files = list(sources)
    for folder in include_dirs:
        files += sorted(folder.glob("*.h"))
    for path in files:
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    suffix = ".exe" if IS_WINDOWS else ""
    return BUILD_DIR / f"{name}-{digest.hexdigest()[:FINGERPRINT_CHARS]}{suffix}"


def _compile(
    compiler: Compiler,
    flags: Sequence[str],
    sources: Sequence[Path],
    libs: Sequence[str],
    output: Path,
    timeout_s: float,
) -> str | None:
    """Runs one compiler. Returns None on success, or the reason it failed.

    timeout_s: how long the compiler may take, in seconds.

    The compiler runs in the project folder with relative paths, and keeps its temp files and cache
    inside build/, so a user or folder name with unusual letters never reaches it.
    """
    temp_dir = BUILD_DIR / "tmp"
    cache_dir = BUILD_DIR / "zig-cache"
    temp_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)
    environment = dict(os.environ)
    environment.update(
        TMP=str(temp_dir),
        TEMP=str(temp_dir),
        TMPDIR=str(temp_dir),
        ZIG_GLOBAL_CACHE_DIR=str(cache_dir),
        ZIG_LOCAL_CACHE_DIR=str(cache_dir),
    )
    # The compiler writes a private file first, which is then renamed: two test runs that build the same
    # program at the same moment never run a half-written file.
    partial = output.with_name(f"{output.stem}.part{os.getpid()}{output.suffix}")
    command = [
        *compiler.command,
        *flags,
        *[_relative(source) for source in sources],
        "-o",
        _relative(partial),
    ]
    command += ["-l" + lib for lib in libs]
    try:
        done = subprocess.run(
            command,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            cwd=REPO_ROOT,
            env=environment,
            check=False,
        )
    except subprocess.TimeoutExpired:
        partial.unlink(missing_ok=True)
        return f"gave no result within {timeout_s:g} s"
    except OSError as error:
        return f"could not be started ({error})"
    if done.returncode != 0 or not partial.exists():
        partial.unlink(missing_ok=True)
        return (done.stderr or done.stdout).strip() or f"exit code {done.returncode}"
    try:
        os.replace(partial, output)
    except OSError:
        # Windows will not replace a program that is running; then another run already built it.
        partial.unlink(missing_ok=True)
        if not output.exists():
            return "the built program could not be put in place"
    return None


def _relative(path: Path) -> str:
    """Returns a path as the compiler should see it: relative to the project folder, with forward slashes."""
    return os.path.relpath(path, REPO_ROOT).replace(os.sep, "/")


# ---------------------------------------------------------------------------
# ENTRY
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    names = [compiler.name for compiler in find_compilers()]
    print("C compilers found:", ", ".join(names) if names else "none")
