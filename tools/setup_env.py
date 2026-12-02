"""Prepares this folder for the tests and for the C allocator. Run by Setup.bat and setup.sh.

Steps: make a private Python environment in the folder .venv (or use the private Python in .python),
install the test packages with their exact versions, check the tools, fetch Zig's C compiler when this
PC has no usable C compiler, install the board packages (only "Flash Board.bat" needs them), and leave
a small stamp file that says the setup is complete.
Everything goes into the project folder. The demo does not need any of it.

Run: python tools/setup_env.py
Exit code: 0 = ready, also when only the board packages failed (it says so: Setup can run again);
1 = something failed (the lines printed say what, and what to do).
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import venv
from pathlib import Path

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
VENV_DIR = REPO_ROOT / ".venv"
PRIVATE_PYTHON_DIR = REPO_ROOT / ".python"  # the private Python that Setup.bat fetches when the PC has none
STAMP_NAME = "ex3-setup-ok.txt"  # written last; Run Tests looks for it
REQUIREMENTS = REPO_ROOT / "requirements-dev.txt"
ZIG_REQUIREMENTS = REPO_ROOT / "requirements-zig.txt"
BOARD_REQUIREMENTS = REPO_ROOT / "requirements-board.txt"  # the flashing tool and the serial port
SOURCE_ONLY = [
    "--no-binary",
    "esptool",
]  # esptool is published only as a source package; nothing else is built
PIP_OPTIONS = [
    "--disable-pip-version-check",
    "--retries",
    "2",  # give up quickly when there is no network, instead of waiting for minutes
    "--timeout",
    "15",
    "--only-binary",
    ":all:",  # never try to compile a package on this PC
]
NEEDS_COMPILER = 2  # tools/tool_check.py's exit code for "no usable C compiler"
LONG_PATH_CHARS = 120  # above this, Windows without long-path support can fail on deep package files
INSTALL_TIMEOUT_S = 1800.0  # a slow line may need a while for 100 MB


# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


def is_private_python(executable: Path) -> bool:
    """Returns whether the running Python is the private copy inside the project folder.

    executable: the path of the running Python.
    """
    return PRIVATE_PYTHON_DIR in executable.resolve().parents


def environment_python(executable: Path) -> Path:
    """Returns the Python that gets the packages: the private copy itself, or the one inside .venv.

    executable: the path of the running Python.
    A venv made from the private copy would break when the folder is moved,
    so the private copy is used as it is.
    """
    if is_private_python(executable):
        return executable
    if os.name == "nt":
        return VENV_DIR / "Scripts" / "python.exe"
    return VENV_DIR / "bin" / "python"


def stamp_path(executable: Path) -> Path:
    """Returns where the "setup is complete" stamp of this environment lives.

    executable: the path of the running Python.
    """
    folder = PRIVATE_PYTHON_DIR if is_private_python(executable) else VENV_DIR
    return folder / STAMP_NAME


def requirements_fingerprint() -> str:
    """Returns a short hash of the requirement files, so a changed list makes an old stamp stale."""
    digest = hashlib.sha256()
    for path in (REQUIREMENTS, ZIG_REQUIREMENTS, BOARD_REQUIREMENTS):
        digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


def folder_warnings(folder: Path, one_drive: str | None) -> list[str]:
    """Returns plain warnings about a project folder that is likely to cause trouble on Windows.

    folder: the project folder. one_drive: the OneDrive folder of this user, or None.
    """
    warnings: list[str] = []
    if len(str(folder)) > LONG_PATH_CHARS:
        warnings.append(
            f"This folder's path is long ({len(str(folder))} characters). If a step fails, use C:\\ex3."
        )
    if one_drive and Path(one_drive) in folder.parents:
        warnings.append(
            "This folder is inside OneDrive, which is slow with many small files. Better: C:\\ex3."
        )
    return warnings


def pip_command(python: Path, requirements: Path) -> list[str]:
    """Returns the pip command that installs one requirements file, with every option of this setup.

    python: the Python that gets the packages. requirements: the file with exact versions.
    Only the board's file may build one package from source (SOURCE_ONLY), after the binary-only rule.
    """
    extra = SOURCE_ONLY if requirements == BOARD_REQUIREMENTS else []
    return [str(python), "-m", "pip", "install", *PIP_OPTIONS, *extra, "-r", str(requirements)]


def main() -> int:
    """Runs the setup steps and prints what happens in plain words.

    Returns 0 when everything is ready, also when only the board packages failed; 1 otherwise.
    """
    executable = Path(sys.executable)
    python = environment_python(executable)
    stamp = stamp_path(executable)
    stamp.unlink(missing_ok=True)
    print("=== I2SE Ex3: setup ===")
    for warning in folder_warnings(REPO_ROOT, os.environ.get("OneDrive")):
        print("Note:", warning)

    print("Step 1 of 4: a private Python environment inside this folder ...")
    if python != executable and not _runs(python):
        venv.EnvBuilder(with_pip=True, clear=True).create(VENV_DIR)
    if not _runs(python):
        print("The environment could not be made. Delete the folder .venv and run the setup again.")
        return 1

    print("Step 2 of 4: the test packages (a few minutes on a slow line) ...")
    if not _pip_install(python, REQUIREMENTS):
        print("The packages could not be installed. Check the internet connection and run the setup again.")
        return 1

    print("Step 3 of 4: checking the tools ...")
    result = _tool_check(python)
    if result == NEEDS_COMPILER:
        print("This PC has no usable C compiler. Downloading Zig's C compiler, about 100 MB ...")
        if not _pip_install(python, ZIG_REQUIREMENTS):
            print("Zig could not be downloaded. The demo still runs, with the allocator's Python twin.")
            return 1
        result = _tool_check(python)
    if result != 0:
        print("Setup finished, but the tool check found a problem. What it found is in setup-report.txt")
        return 1
    print("Step 4 of 4: the packages for writing to the board (only Flash Board.bat needs them) ...")
    board_ready = _pip_install(python, BOARD_REQUIREMENTS)
    stamp.write_text(requirements_fingerprint() + "\n", encoding="utf-8")
    if not board_ready:
        print("Setup finished: the tests and the demo are ready. The packages for the board could not be")
        print("installed, so Flash Board.bat cannot write to a board yet. Run the setup again to retry them.")
        return 0
    print("Setup finished: everything works. The details are in setup-report.txt")
    return 0


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def _runs(python: Path) -> bool:
    """Returns whether a Python at this path exists and really starts.

    python: the path to try. A .venv whose folder was moved exists but does not start.
    """
    if not python.exists():
        return False
    try:
        done = subprocess.run([str(python), "-c", "print(1)"], capture_output=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


def _pip_install(python: Path, requirements: Path) -> bool:
    """Installs the packages of one requirements file. Returns whether it worked.

    python: the Python that gets the packages. requirements: the file with exact versions.
    pip's own progress is shown, so a long download is not a silent window.
    """
    command = pip_command(python, requirements)
    try:
        done = subprocess.run(command, cwd=REPO_ROOT, timeout=INSTALL_TIMEOUT_S, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


def _tool_check(python: Path) -> int:
    """Runs tools/tool_check.py with the environment's Python and returns its exit code."""
    done = subprocess.run(
        [str(python), str(REPO_ROOT / "tools" / "tool_check.py")], cwd=REPO_ROOT, check=False
    )
    return done.returncode


if __name__ == "__main__":
    sys.exit(main())
