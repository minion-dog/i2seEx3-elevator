"""Tests for the double-click starters (.bat files) and for a file tree that survives a ZIP on Windows.

The rules are in plans/BUILD_SPEC.md section 14. The .bat files cannot run on Linux, so these tests
read them; GitHub's Windows CI runs them for real.
Run: python -m pytest tests/test_starters.py
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tools import setup_env

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
STARTERS = {  # each .bat and its Linux twin
    "Setup.bat": "setup.sh",
    "Run Tests.bat": "run_tests.sh",
    "Run Demo.bat": "run_demo.sh",
    "Flash Board.bat": "flash_board.sh",
}
MAX_COMMAND_LINES = 30  # a starter stays short: the logic lives in Python
MAX_PATH_CHARS = 100  # longer paths break on Windows PCs without long-path support
RESERVED_NAMES = {"con", "prn", "aux", "nul", "com1", "com2", "com3", "lpt1", "lpt2", "lpt3"}
NOT_OUR_FILES = (
    ".git",
    ".venv",
    ".python",
    "build",
    "out",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
)
LIVE_RUN_FAILED = (  # what Run Demo says when the live run fails, before it opens the recorded page
    "The live run did not work (exit {}). Opening a recorded run made on the build machine instead."
    " Details: out{}run-log.txt"
)
FAILING_EXIT = 3  # the exit code of the fake live run of TC-BAT-11
FORBIDDEN = (
    (re.compile(r"enabledelayedexpansion", re.I), "delayed expansion"),
    (re.compile(r"^\s*timeout\b", re.I | re.M), "the timeout command"),
    (re.compile(r"^\s*choice\b", re.I | re.M), "the choice command"),
    (re.compile(r"set\s+/p\b", re.I), "set /p"),
    (re.compile(r"\(\s*$", re.M), "a parenthesised block"),
    (re.compile(r"^\s*\)", re.M), "a parenthesised block"),
    (re.compile(r"claude", re.I), "the name of a tool in what the user reads"),
)


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def bat_files() -> list[Path]:
    """Returns every .bat file of the project: the starters in the root and their helpers in tools/."""
    return sorted(REPO_ROOT.glob("*.bat")) + sorted((REPO_ROOT / "tools").glob("*.bat"))


def project_files() -> list[Path]:
    """Returns every file of the project, without build output and private environments."""
    files: list[Path] = []
    for path in REPO_ROOT.rglob("*"):
        if path.is_file() and not any(part in NOT_OUR_FILES for part in path.relative_to(REPO_ROOT).parts):
            files.append(path)
    return files


# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", bat_files(), ids=lambda path: path.name)
def test_tc_bat_1_bat_file_is_ascii_with_windows_line_ends(path: Path) -> None:
    """TC-BAT-1: a .bat file is plain ASCII with CRLF line ends, or cmd.exe may misread it."""
    data = path.read_bytes()
    assert all(byte < 128 for byte in data), f"{path.name} holds a non-ASCII byte"
    assert b"\n" in data
    assert data.count(b"\n") == data.count(b"\r\n"), f"{path.name} has a line that does not end with CRLF"


@pytest.mark.parametrize("path", bat_files(), ids=lambda path: path.name)
def test_tc_bat_2_bat_file_avoids_the_constructs_that_break_on_odd_folder_names(path: Path) -> None:
    """TC-BAT-2: no blocks in parentheses, no delayed expansion, no prompts, no tool names on screen."""
    text = path.read_text(encoding="ascii")
    for pattern, what in FORBIDDEN:
        assert not pattern.search(text), f"{path.name} uses {what}"


@pytest.mark.parametrize("name", sorted(STARTERS))
def test_tc_bat_3_starter_follows_the_house_shape(name: str) -> None:
    """TC-BAT-3: a starter enters its own folder, sets UTF-8, pauses on every way out, and stays short."""
    text = (REPO_ROOT / name).read_text(encoding="ascii")
    commands = [line for line in text.splitlines() if line.strip() and not line.lower().startswith("rem ")]
    assert 'pushd "%~dp0"' in text
    assert 'set "PYTHONUTF8=1"' in text
    assert "if not exist" in text and "Extract the ZIP first" in text
    assert "if not defined EX3_NO_PAUSE pause" in text
    assert not re.search(r"^\s*pause\s*$", text, re.M), "a pause that cannot be switched off"
    assert len(commands) <= MAX_COMMAND_LINES


@pytest.mark.parametrize("name", sorted(STARTERS))
def test_tc_bat_4_every_starter_has_a_linux_twin(name: str) -> None:
    """TC-BAT-4: every .bat in the root has a .sh twin that can be run."""
    twin = REPO_ROOT / STARTERS[name]
    assert twin.exists()
    assert twin.read_text(encoding="utf-8").startswith("#!/usr/bin/env bash")
    assert set(path.name for path in REPO_ROOT.glob("*.bat")) == set(STARTERS), (
        "a starter without a listed twin"
    )


def test_tc_bat_5_the_file_tree_survives_a_zip_on_windows() -> None:
    """TC-BAT-5: ASCII names, no reserved names, no case-only twins, no long paths, no links."""
    seen: dict[str, str] = {}
    for path in project_files():
        relative = path.relative_to(REPO_ROOT).as_posix()
        assert relative.isascii(), f"non-ASCII file name: {relative}"
        assert len(relative) <= MAX_PATH_CHARS, f"path too long: {relative}"
        assert not path.is_symlink(), f"a symbolic link: {relative}"
        for part in path.relative_to(REPO_ROOT).parts:
            assert part.split(".")[0].lower() not in RESERVED_NAMES, f"a name Windows reserves: {relative}"
        lowered = relative.lower()
        assert seen.setdefault(lowered, relative) == relative, f"two names differ only by case: {relative}"


def test_tc_bat_6_the_private_python_is_pinned_by_hash() -> None:
    """TC-BAT-6: the Python that Setup may download is one exact version, checked against a SHA-256."""
    text = (REPO_ROOT / "tools" / "get_python.bat").read_text(encoding="ascii")
    assert re.search(r"api\.nuget\.org/v3-flatcontainer/python/(\d+\.\d+\.\d+)/python\.\1\.nupkg", text)
    assert re.search(r'set "EX3_SHA=[0-9a-f]{64}"', text)
    assert "certutil -hashfile" in text and "findstr" in text


def test_tc_bat_7_setup_knows_which_python_gets_the_packages(tmp_path: Path) -> None:
    """TC-BAT-7: a system Python gets a .venv; the private Python is used as it is, with its own stamp."""
    private = setup_env.PRIVATE_PYTHON_DIR / "tools" / "python.exe"
    assert setup_env.is_private_python(private)
    assert setup_env.environment_python(private) == private
    assert setup_env.stamp_path(private).parent == setup_env.PRIVATE_PYTHON_DIR
    system = tmp_path / "python"
    assert not setup_env.is_private_python(system)
    assert setup_env.VENV_DIR in setup_env.environment_python(system).parents
    assert setup_env.stamp_path(system).parent == setup_env.VENV_DIR


def test_tc_bat_8_setup_warns_about_folders_that_cause_trouble() -> None:
    """TC-BAT-8: a very long path and a folder inside OneDrive each get one plain warning."""
    long_folder = Path("C:/" + "a" * 130)
    assert len(setup_env.folder_warnings(long_folder, None)) == 1
    synced = Path("C:/Users/someone/OneDrive/Desktop/project")
    assert len(setup_env.folder_warnings(synced, "C:/Users/someone/OneDrive")) == 1
    assert setup_env.folder_warnings(Path("C:/ex3"), "C:/Users/someone/OneDrive") == []


@pytest.mark.skipif(os.name == "nt", reason="setup.sh is the Linux twin; Windows has Setup.bat")
def test_tc_bat_9_the_linux_setup_twin_refuses_an_old_python() -> None:
    """TC-BAT-9: setup.sh says plainly when the Python it is given is too old or missing."""
    done = subprocess.run(
        ["bash", str(REPO_ROOT / "setup.sh")],
        capture_output=True,
        encoding="utf-8",
        env={"PYTHON": "no-such-python", "PATH": "/usr/bin:/bin"},
        check=False,
    )
    assert done.returncode == 1
    assert "Python 3.10 or newer was not found" in done.stdout


def test_tc_bat_10_run_demo_says_plainly_why_it_opens_the_recorded_page() -> None:
    """TC-BAT-10: when the live run fails, Run Demo.bat says so in one plain line, with the run's exit code
    and where the details are, before it opens the recorded page (BUILD_SPEC 14: what failed, what
    happens now, where the details are)."""
    lines = (REPO_ROOT / "Run Demo.bat").read_text(encoding="ascii").splitlines()
    said = "echo " + LIVE_RUN_FAILED.format("%EX3_RESULT%", "\\")
    assert said in lines
    assert lines[lines.index(said) - 1] == 'if "%EX3_RESULT%"=="0" goto done'


@pytest.mark.skipif(os.name == "nt", reason="run_demo.sh is the Linux twin; Windows has Run Demo.bat")
def test_tc_bat_11_the_linux_demo_twin_says_why_it_shows_the_recorded_page(tmp_path: Path) -> None:
    """TC-BAT-11: run_demo.sh, whose live run ends with exit code 3, first prints the plain line with that
    code and the details file, then the recorded page's path, and ends with exit code 0."""
    shutil.copyfile(REPO_ROOT / "run_demo.sh", tmp_path / "run_demo.sh")
    (tmp_path / "sim").mkdir()
    (tmp_path / "sim" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "sim" / "__main__.py").write_text(f"import sys\nsys.exit({FAILING_EXIT})\n", encoding="utf-8")
    (tmp_path / "docs" / "demo").mkdir(parents=True)
    (tmp_path / "docs" / "demo" / "index.html").write_text("<!doctype html>\n", encoding="utf-8")
    done = subprocess.run(
        ["bash", str(tmp_path / "run_demo.sh")],
        capture_output=True,
        encoding="utf-8",
        env={"PYTHON": sys.executable, "PATH": os.environ.get("PATH", ""), "EX3_NO_BROWSER": "1"},
        check=False,
    )
    lines = done.stdout.splitlines()
    assert lines[0] == LIVE_RUN_FAILED.format(FAILING_EXIT, "/"), done.stdout + done.stderr
    assert lines[-1].endswith("docs/demo/index.html"), done.stdout
    assert done.returncode == 0
