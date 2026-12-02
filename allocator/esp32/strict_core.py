"""strict_core.py: builds the allocator's C core on the chip with the same strict warnings as on the PC.

PlatformIO runs this file before each firmware build (extra_scripts in platformio.ini). It adds the
flags of tools/c_build.py (STRICT_FLAGS and FRAME_FLAG) to the core's .c files only: the Arduino
framework's own headers are not ours to fix, so main.cpp keeps the milder flags (BUILD_SPEC 8.4).
Run: not by hand; `pio run -d allocator/esp32 -e esp32` uses it, and so does the "firmware" workflow.
"""

import os
from typing import Any

Import("env")  # type: ignore[name-defined]  # noqa: F821  (PlatformIO gives every extra script this function)

# The same list as STRICT_FLAGS + FRAME_FLAG in tools/c_build.py: one rule set on the PC and the chip.
STRICT_FLAGS = [
    "-Wall",
    "-Wextra",
    "-Wpedantic",
    "-Werror",
    "-Wdouble-promotion",
    "-Wfloat-conversion",
    "-Wframe-larger-than=512",  # no big arrays on the stack: the loop task's stack is 8 KB (D18)
]
CORE_DIR = os.path.normpath(os.path.join(env.subst("$PROJECT_DIR"), "..", "core"))  # type: ignore[name-defined]  # noqa: F821


def strict_core(build_env: Any, node: Any) -> Any:
    """Returns the object to build for one source file, with the strict flags when it is a core .c file.

    build_env: PlatformIO's build environment. node: the source file, as SCons sees it.
    Returns the node unchanged for every file outside allocator/core.
    """
    source = os.path.normpath(node.srcnode().get_abspath())
    if not source.startswith(CORE_DIR + os.sep) or not source.endswith(".c"):
        return node
    print("strict flags:", os.path.basename(source))
    return build_env.Object(node, CCFLAGS=build_env["CCFLAGS"] + STRICT_FLAGS)


env.AddBuildMiddleware(strict_core)  # type: ignore[name-defined]  # noqa: F821
