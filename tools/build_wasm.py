"""Builds the allocator's C core for the browser: web/live/allocator.wasm (decision D59).

The same files of allocator/core that the board and the PC stand-in run, compiled by clang for wasm32
with the project's flags, plus allocator/wasm (a tiny C library and the entry the page calls).
Run: python tools/build_wasm.py
Needs: clang with the wasm32 target and wasm-ld (LLVM 15 or newer). Ubuntu: sudo apt-get install -y clang lld
Exit code: 0 = built; 1 = the build failed; 3 = clang or wasm-ld is missing.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
CORE = REPO_ROOT / "allocator" / "core"  # the portable C allocator
WASM_DIR = REPO_ROOT / "allocator" / "wasm"  # the shim and the entry for the browser
OUT = REPO_ROOT / "web" / "live" / "allocator.wasm"  # what the live page loads
CORE_FILES = ("json_reader.c", "line_reader.c", "machine.c", "methods.c", "model.c", "protocol.c")
FLAGS = (  # CLAUDE.md's C flags, for a freestanding wasm32 build
    "--target=wasm32", "-std=c99", "-O2", "-nostdlib", "-ffreestanding", "-fno-builtin",
    "-ffp-contract=off", "-Wall", "-Wextra", "-Wpedantic", "-Werror", '-DALLOC_BUILD_NAME="browser"',
)
LINK_FLAGS = ("-Wl,--no-entry", "-Wl,-z,stack-size=262144")  # the page calls exports; 256 KB of stack

# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


def main() -> int:
    """Builds the file. Returns the exit code."""
    clang = shutil.which("clang")
    if clang is None or shutil.which("wasm-ld") is None and shutil.which("wasm-ld-18") is None:
        print("clang and wasm-ld are needed (Ubuntu: sudo apt-get install -y clang lld)", file=sys.stderr)
        return 3
    sources = [str(WASM_DIR / "libc_shim.c"), str(WASM_DIR / "wasm_entry.c")]
    sources += [str(CORE / name) for name in CORE_FILES]
    command = [clang, *FLAGS, f"-I{WASM_DIR / 'include'}", *LINK_FLAGS, "-o", str(OUT), *sources]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        print(result.stderr, file=sys.stderr)
        return 1
    print(f"built {OUT.relative_to(REPO_ROOT)} ({OUT.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
