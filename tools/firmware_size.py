"""Reads the size lines of a firmware build log and checks them against the memory budget.

The firmware is built by GitHub's CI (workflow firmware.yml), never on a PC. PlatformIO ends a build with
two lines, "RAM: ... (used N bytes from M bytes)" and "Flash: ... (used N bytes from M bytes)". This
tool finds them, prints them in plain words, and fails when one is over its budget (decision D18).

Run: python tools/firmware_size.py build.log
Exit code: 0 = inside the budget; 1 = over it, or the log holds no size lines.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

STATIC_RAM_BUDGET_BYTES = 118_000  # a classic ESP32 links at most about 124,580 bytes of static data
FLASH_BUDGET_BYTES = 2_900_000  # the classic ESP32's app partition holds 3,145,728 bytes (huge_app, D77)
SIZE_LINE = re.compile(r"^(RAM|Flash):\s.*\(used (\d+) bytes from (\d+) bytes\)", re.M)


# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Sizes:
    """The two numbers of one firmware build.

    static_ram_bytes: data that exists for the whole run (the allocator object, the line buffers).
    flash_bytes: the size of the program image.
    """

    static_ram_bytes: int
    flash_bytes: int


def read_sizes(log_text: str) -> Sizes | None:
    """Returns the sizes found in a build log, or None when the log has no size lines.

    log_text: everything the build printed. The last RAM line and the last Flash line count.
    """
    found: dict[str, int] = {}
    for match in SIZE_LINE.finditer(log_text):
        found[match.group(1)] = int(match.group(2))
    if "RAM" not in found or "Flash" not in found:
        return None
    return Sizes(static_ram_bytes=found["RAM"], flash_bytes=found["Flash"])


def judge(sizes: Sizes) -> list[str]:
    """Returns one plain line per number that is over its budget; an empty list means the build fits.

    sizes: the numbers of one build, in bytes.
    """
    problems: list[str] = []
    if sizes.static_ram_bytes > STATIC_RAM_BUDGET_BYTES:
        problems.append(
            f"static memory is {sizes.static_ram_bytes} bytes, over the budget of {STATIC_RAM_BUDGET_BYTES}"
        )
    if sizes.flash_bytes > FLASH_BUDGET_BYTES:
        problems.append(f"the program is {sizes.flash_bytes} bytes, over the budget of {FLASH_BUDGET_BYTES}")
    return problems


def main(arguments: list[str]) -> int:
    """Checks one build log and prints the verdict.

    arguments: the command line without the program name: the path of the log.
    Returns 0 when the build is inside the budget, 1 otherwise.
    """
    if len(arguments) != 1:
        print("Run: python tools/firmware_size.py build.log")
        return 1
    sizes = read_sizes(Path(arguments[0]).read_text(encoding="utf-8", errors="replace"))
    if sizes is None:
        print("The build log holds no size lines: the build did not finish.")
        return 1
    print(f"static memory: {sizes.static_ram_bytes} of {STATIC_RAM_BUDGET_BYTES} bytes")
    print(f"program size:  {sizes.flash_bytes} of {FLASH_BUDGET_BYTES} bytes")
    problems = judge(sizes)
    for problem in problems:
        print("OVER BUDGET:", problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
