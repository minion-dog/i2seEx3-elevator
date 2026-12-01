"""Checks that this computer has what the project needs, and writes the result to setup-report.txt.

It checks: the Python version, the installed packages, which C compilers exist, and whether the tiny
C echo server (allocator/host/echo_server.c) compiles and answers one line over local TCP.

Run: python tools/tool_check.py        (Setup.bat and setup.sh do this)
Exit code: 0 = everything works; 1 = something failed; 2 = no usable C compiler (none found, or the
ones found could not build the test program): Setup then fetches Zig's C compiler and runs this check again.
"""

from __future__ import annotations

import datetime
import importlib.metadata
import platform
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))  # lets "python tools/tool_check.py" import the other tools

from tools import c_build  # noqa: E402

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPORT_FILE = REPO_ROOT / "setup-report.txt"
ECHO_SOURCE = REPO_ROOT / "allocator" / "host" / "echo_server.c"
MIN_PYTHON = (3, 10)  # the oldest Python the tools are written for
PACKAGES = ("jsonschema", "pytest", "ruff", "mypy")  # what requirements-dev.txt must have installed
WAIT_FOR_ANSWER_S = 5.0  # the echo server must answer within this many seconds (PLAN I1)
TEST_LINE = b'{"type":"ping","body":{}}\n'
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_NO_COMPILER = 2


# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


def check_python() -> tuple[bool, str]:
    """Returns whether this Python is new enough, with one report line."""
    version = sys.version_info
    ok = (version.major, version.minor) >= MIN_PYTHON
    needed = f"{MIN_PYTHON[0]}.{MIN_PYTHON[1]}"
    return (
        ok,
        f"Python {platform.python_version()} ({'OK' if ok else 'TOO OLD, need ' + needed + ' or newer'})",
    )


def check_packages() -> tuple[bool, list[str]]:
    """Returns whether every needed package is installed, with one report line per package."""
    lines: list[str] = []
    all_found = True
    for name in PACKAGES:
        try:
            lines.append(f"  {name} {importlib.metadata.version(name)}")
        except importlib.metadata.PackageNotFoundError:
            lines.append(f"  {name} MISSING")
            all_found = False
    return all_found, lines


def check_echo_over_tcp() -> tuple[bool, str]:
    """Builds the C echo server, starts it on 127.0.0.1 and sends it one line.

    Returns whether the same line came back, with one report line (compiler used and answer time).
    """
    try:
        built = c_build.build(
            [ECHO_SOURCE], "echo_server", libs=c_build.SOCKET_LIBS, strict=False, sanitize=False
        )
    except c_build.BuildError as error:
        return False, f"C echo server: DID NOT COMPILE\n{error}"
    name = built.compiler.name
    try:
        server = subprocess.Popen(
            [str(built.output), "0"], stdout=subprocess.PIPE, encoding="utf-8", errors="replace"
        )
    except OSError as error:
        return False, f"C echo server: compiled with {name}, but this PC did not let it start ({error})"
    try:
        port = read_port(server)
        if port is None:
            return (
                False,
                f"C echo server: compiled with {name}, but it did not start within {WAIT_FOR_ANSWER_S:.0f} s",
            )
        started = time.perf_counter()
        with socket.create_connection(("127.0.0.1", port), timeout=WAIT_FOR_ANSWER_S) as connection:
            connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            connection.sendall(TEST_LINE)
            answer = b""
            while not answer.endswith(b"\n"):
                chunk = connection.recv(4096)
                if chunk == b"":
                    break
                answer += chunk
        milliseconds = (time.perf_counter() - started) * 1000.0
    except OSError as error:
        return False, f"C echo server: compiled with {name}, but local TCP failed: {error}"
    finally:
        if server.poll() is None:
            try:
                server.wait(timeout=WAIT_FOR_ANSWER_S)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
        if server.stdout is not None:
            server.stdout.close()
    if answer != TEST_LINE:
        return False, f"C echo server: compiled with {name}, but the answer was wrong"
    return True, f"C echo server: compiled with {name}, answered over 127.0.0.1 in {milliseconds:.1f} ms"


def read_port(server: subprocess.Popen[str]) -> int | None:
    """Returns the port a just-started server printed as "PORT <number>", or None if it stays silent.

    server: the started process, with its standard output as a pipe.
    The line is read in a helper thread, so a server that prints nothing cannot hang this check.
    """
    lines: list[str] = []

    def read_first_line() -> None:
        assert server.stdout is not None
        lines.append(server.stdout.readline())

    reader = threading.Thread(target=read_first_line, daemon=True)
    reader.start()
    reader.join(WAIT_FOR_ANSWER_S)
    words = lines[0].split() if lines else []
    if len(words) == 2 and words[0] == "PORT" and words[1].isdigit():
        return int(words[1])
    return None


def main() -> int:
    """Runs every check, prints the report and writes it to setup-report.txt.

    Returns EXIT_OK, EXIT_FAILED or EXIT_NO_COMPILER.
    """
    python_ok, python_line = check_python()
    packages_ok, package_lines = check_packages()
    compilers = [compiler.name for compiler in c_build.find_compilers()]
    if compilers:
        echo_ok, echo_line = check_echo_over_tcp()
    else:
        echo_ok, echo_line = False, "C echo server: not tried, no C compiler"
    all_ok = python_ok and packages_ok and echo_ok

    lines = [
        "I2SE Ex3 setup report",
        f"When: {datetime.datetime.now().astimezone().strftime('%Y-%m-%d %H:%M %Z')}",
        f"Computer: {platform.system()} {platform.release()} ({platform.machine()})",
        python_line,
        "Packages:",
        *package_lines,
        "C compilers found: " + (", ".join(compilers) if compilers else "none"),
        echo_line,
        "RESULT: " + ("ALL OK" if all_ok else "SOMETHING IS MISSING"),
    ]
    report = "\n".join(lines) + "\n"
    print(report)
    REPORT_FILE.write_text(report, encoding="utf-8")
    if all_ok:
        return EXIT_OK
    if python_ok and packages_ok and "zig cc" not in compilers:
        return EXIT_NO_COMPILER  # no compiler, or only broken ones: Zig is worth a try
    return EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
