"""Tests for tools/firmware_size.py: the check of the firmware's memory budget (decision D18).

Run: python -m pytest tests/test_firmware_size.py
"""

from pathlib import Path

from tools import firmware_size

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

# The last lines of a real PlatformIO build, shortened.
BUILD_LOG = """Linking .pio/build/esp32/firmware.elf
Checking size .pio/build/esp32/firmware.elf
Advanced Memory Usage is available via "PlatformIO Home > Project Inspect"
RAM:   [===       ]  33.5% (used 109840 bytes from 327680 bytes)
Flash: [======    ]  57.9% (used 758573 bytes from 1310720 bytes)
Building .pio/build/esp32/firmware.bin
========================= [SUCCESS] Took 41.02 seconds =========================
"""


# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


def test_tc_brd_1_the_size_lines_of_a_build_log_are_read() -> None:
    """TC-BRD-1: the static memory and the program size come out of a real build log."""
    sizes = firmware_size.read_sizes(BUILD_LOG)
    assert sizes == firmware_size.Sizes(static_ram_bytes=109840, flash_bytes=758573)
    assert firmware_size.judge(sizes) == []


def test_tc_brd_2_a_build_over_the_budget_fails_and_says_which_number(tmp_path: Path) -> None:
    """TC-BRD-2: one byte over the static-memory budget fails the check, and the line names the number."""
    over = firmware_size.STATIC_RAM_BUDGET_BYTES + 1
    log = tmp_path / "build.log"
    log.write_text(BUILD_LOG.replace("109840", str(over)), encoding="utf-8")
    assert firmware_size.main([str(log)]) == 1
    problems = firmware_size.judge(firmware_size.Sizes(static_ram_bytes=over, flash_bytes=1))
    assert len(problems) == 1
    assert "static memory" in problems[0]


def test_tc_brd_3_a_log_without_size_lines_is_a_failed_build(tmp_path: Path) -> None:
    """TC-BRD-3: a build that stopped before linking has no size lines, and that is a failure."""
    log = tmp_path / "build.log"
    log.write_text("Compiling .pio/build/esp32/src/main.cpp.o\nError 1\n", encoding="utf-8")
    assert firmware_size.read_sizes(log.read_text(encoding="utf-8")) is None
    assert firmware_size.main([str(log)]) == 1
