"""Builds the allocator's C core and stand-in for a 32-bit RISC-V CPU with no floating-point unit, runs
it under an emulator, and checks that it gives the PC build's reply to every line of every stored stream.

Stand-out 3 of PLAN section 10, "a chip-like CPU". Every double operation there is done in software (the
soft-float ABI), as on a small chip. The program is built by Zig's C compiler for riscv32 with the
project's own flags, its ELF header must name the soft-float ABI, and it runs under qemu-riscv32 on the
CPU of a SiFive E31 (RV32IMAC: a float instruction there stops the program). The PC stand-in answers the
same lines, and the two lists of replies must be equal byte for byte. Set aside, and printed: the size of
the allocator object in `info`, which is a fact of each CPU (pointers are 4 bytes on RISC-V).

It is a portability check: it shows that the same C code gives the same answers on another CPU with
doubles in software. It does not show that the board works.

Run: python tools/riscv_check.py
Needs: Zig's C compiler (python -m pip install -r requirements-zig.txt), qemu-riscv32 (Ubuntu: sudo apt-get
install -y qemu-user), and a C compiler for the PC build (tools/c_build.py finds one).
Exit code: 0 = every reply equal; 1 = a reply differs, or a program failed; 2 = the build failed or is not
soft-float; 3 = Zig's C compiler is missing; 4 = qemu-riscv32 is missing.
"""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import struct
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))  # lets "python tools/riscv_check.py" import the other tools

from tools import c_build  # noqa: E402

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

CORE_DIR = REPO_ROOT / "allocator" / "core"  # the allocator's portable C code
STANDIN_SOURCE = REPO_ROOT / "allocator" / "host" / "standin.c"  # its wrapper with --stdio
STREAMS_DIR = REPO_ROOT / "tests" / "vectors" / "streams"  # the stored streams
STREAM_PATTERNS = ("*.jsonl", "*.txt")  # wire logs, and number_order.txt (only the lines sent)
PC_LIBS: tuple[str, ...] = (*c_build.SOCKET_LIBS, *(() if c_build.IS_WINDOWS else ("m",)))  # as sim/link.py

ZIG_MODULE = "ziglang"  # the pip package of Zig's C compiler
QEMU = "qemu-riscv32"  # the emulator of one RISC-V program on a PC (Linux user mode)
TARGET_FLAGS = ("-target", "riscv32-linux-musl", "-static")  # 32-bit RISC-V, its own C library, one file
SOFT_FLOAT_CPU = ("-mcpu=generic_rv32+m+a+c",)  # integer multiply, atomics, short instructions; no F, no D
EMULATED_CPU = "sifive-e31"  # a microcontroller core, RV32IMAC: no floating-point unit at all
RUN_TIMEOUT_S = 120.0  # one stream takes well under a second, even emulated

ELF_MAGIC = b"\x7fELF"  # the first four bytes of every ELF program
ELF32_HEADER_BYTES = 52  # the header of a 32-bit ELF file
ELF_CLASS_32 = 1  # e_ident[4]: a 32-bit program
ELF_LITTLE_ENDIAN = 1  # e_ident[5]: RISC-V is little-endian
EM_RISCV = 243  # e_machine of a RISC-V program
MACHINE_AT = 18  # where e_machine is, in bytes
FLAGS_AT = 36  # where e_flags is in a 32-bit header, in bytes
FLOAT_ABI_MASK = 0x6  # the e_flags bits of RISC-V that name how doubles are passed
FLOAT_ABI_SHIFT = 1  # those bits start at bit 1 (bit 0 says "short instructions")
FLOAT_ABI_NAMES = ("soft-float", "single-float", "double-float", "quad-float")  # by the value of those bits

# The size of the allocator object differs between a 64-bit and a 32-bit CPU; it is not an answer.
MACHINE_FIELD = re.compile(rb'"allocator_bytes":([0-9]+)')
SET_ASIDE = rb'"allocator_bytes":"not compared"'  # what that field becomes on both sides before comparing
NO_REPLY = b"(no reply)"  # stands for a reply that one build did not give
SHOWN_BYTES = 70  # how much of a differing line is printed on each side of the first different byte

EXIT_EQUAL = 0
EXIT_DIFFERENT = 1  # a reply differs, or a program ended with an error
EXIT_BUILD_FAILED = 2  # a build failed, or the RISC-V program does not use the soft-float ABI
EXIT_NO_ZIG = 3  # Zig's C compiler is not installed
EXIT_NO_QEMU = 4  # qemu-riscv32 is not installed

PORTABILITY_ONLY = "A portability check only: it does not show that the board works."


# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Comparison:
    """The outcome of comparing the replies of the two builds to one stream.

    replies: how many replies were compared (the longer list's length).
    first_difference: the number of the first reply that differs, from 1; None when all are equal.
    pc_line, riscv_line: that reply of each build, or NO_REPLY; empty when all are equal.
    """

    replies: int
    first_difference: int | None
    pc_line: bytes
    riscv_line: bytes


class ProgramError(RuntimeError):
    """Raised when a build does not answer a stream: it ended with an error, or took too long."""


def missing_tool() -> tuple[int, str] | None:
    """Returns the exit code and a plain sentence when Zig or qemu-riscv32 is missing; None when both are."""
    if importlib.util.find_spec(ZIG_MODULE) is None:
        return EXIT_NO_ZIG, (
            "RISC-V check: not run. Zig's C compiler is missing; "
            "install it with: python -m pip install -r requirements-zig.txt"
        )
    if shutil.which(QEMU) is None:
        return EXIT_NO_QEMU, (
            f"RISC-V check: not run. The emulator {QEMU} is missing; "
            "on Ubuntu install it with: sudo apt-get install -y qemu-user"
        )
    return None


def standin_sources() -> list[Path]:
    """Returns the C files of the stand-in: standin.c and every file of the core, as sim/link.py builds it."""
    return [STANDIN_SOURCE, *sorted(CORE_DIR.glob("*.c"))]


def build_riscv(
    sources: Sequence[Path], name: str, cpu_flags: Sequence[str] = SOFT_FLOAT_CPU
) -> c_build.BuildResult:
    """Builds C files into one static 32-bit RISC-V program with Zig and the project's strict flags.

    sources: the .c files. name: the program's base name in build/. cpu_flags: which CPU to build for;
    the default has no floating-point unit, so every double operation is done in software.
    A program built before from the same sources and flags is reused.
    Raises c_build.BuildError with the compiler's message when the build fails.
    """
    # The same three steps as c_build.build(), which always builds for this PC and cannot take a target.
    compiler = c_build.Compiler(name="zig cc riscv32", command=(sys.executable, "-m", ZIG_MODULE, "cc"))
    flags = [*TARGET_FLAGS, *cpu_flags, *c_build._flags(True, False, [CORE_DIR], [])]
    output = c_build._output_path(name, compiler, flags, sources, [CORE_DIR], [])
    if output.exists():
        return c_build.BuildResult(output=output, compiler=compiler, seconds=0.0, cached=True)
    started = time.monotonic()
    problem = c_build._compile(compiler, flags, sources, [], output, c_build.COMPILE_TIMEOUT_S)
    if problem is not None:
        raise c_build.BuildError(f"{compiler.name}: {problem}")
    return c_build.BuildResult(
        output=output, compiler=compiler, seconds=time.monotonic() - started, cached=False
    )


def float_abi_problem(header: bytes) -> str | None:
    """Returns None when the header is a 32-bit RISC-V program with the soft-float ABI, or what is wrong.

    header: the first ELF32_HEADER_BYTES bytes of the file (or more).
    """
    if len(header) < ELF32_HEADER_BYTES or not header.startswith(ELF_MAGIC):
        return "the file is not an ELF program"
    if header[4] != ELF_CLASS_32 or header[5] != ELF_LITTLE_ENDIAN:
        return "the program is not a 32-bit little-endian one"
    machine = struct.unpack_from("<H", header, MACHINE_AT)[0]
    if machine != EM_RISCV:
        return f"the program is not for RISC-V (ELF machine {machine})"
    flags = struct.unpack_from("<I", header, FLAGS_AT)[0]
    abi = FLOAT_ABI_NAMES[(flags & FLOAT_ABI_MASK) >> FLOAT_ABI_SHIFT]
    if abi != FLOAT_ABI_NAMES[0]:
        return f"the program uses the {abi} ABI, not the soft-float ABI"
    return None


def emulator_command() -> list[str]:
    """Returns the words that run one RISC-V program under the emulator, on a CPU without a float unit."""
    return [QEMU, "-cpu", EMULATED_CPU]


def stream_files(folder: Path = STREAMS_DIR) -> list[Path]:
    """Returns the stored streams, sorted by name.

    folder: where they are.
    """
    found: list[Path] = []
    for pattern in STREAM_PATTERNS:
        found += folder.glob(pattern)
    return sorted(found)


def sent_lines(path: Path) -> list[bytes]:
    """Returns the lines the simulator sent in one stored stream, in order, without their newlines.

    path: a wire log (.jsonl: the "sent" entries) or a file of sent lines only (.txt: every line).
    """
    lines: list[bytes] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line:
            continue
        if path.suffix == ".txt":
            lines.append(line.encode("utf-8"))
            continue
        entry = json.loads(line)
        if entry["direction"] == "sent":
            lines.append(entry["text"].encode("utf-8"))
    return lines


def run_program(command: Sequence[str], lines: Sequence[bytes]) -> list[bytes]:
    """Sends lines to a stand-in started with --stdio and returns its reply lines, without their newlines.

    command: the words that start it, --stdio included. lines: the message lines to send.
    Raises ProgramError when it ends with an error or takes longer than RUN_TIMEOUT_S seconds.
    """
    try:
        done = subprocess.run(
            list(command),
            input=b"".join(line + b"\n" for line in lines),
            capture_output=True,
            timeout=RUN_TIMEOUT_S,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise ProgramError(f"{Path(command[0]).name} gave no end within {RUN_TIMEOUT_S:g} s") from error
    except OSError as error:
        raise ProgramError(f"{Path(command[0]).name} could not be started ({error})") from error
    if done.returncode != 0:
        said = done.stderr.decode("utf-8", errors="replace").strip()
        raise ProgramError(f"{Path(command[0]).name} ended with exit code {done.returncode} {said}".strip())
    replies = done.stdout.split(b"\n")
    if replies[-1] == b"":
        replies.pop()  # the newline after the last reply
    return replies


def compare_replies(pc: Sequence[bytes], riscv: Sequence[bytes]) -> Comparison:
    """Returns where two lists of replies first differ, byte for byte.

    pc, riscv: the reply lines of each build, without their newlines. The allocator's size in `info` is
    set aside on both sides; every other byte counts. A reply one build did not give is a difference.
    """
    count = max(len(pc), len(riscv))
    for index in range(count):
        pc_line = pc[index] if index < len(pc) else NO_REPLY
        riscv_line = riscv[index] if index < len(riscv) else NO_REPLY
        if MACHINE_FIELD.sub(SET_ASIDE, pc_line) != MACHINE_FIELD.sub(SET_ASIDE, riscv_line):
            return Comparison(count, index + 1, pc_line, riscv_line)
    return Comparison(count, None, b"", b"")


def describe(name: str, sent: int, comparison: Comparison) -> str:
    """Returns the printed result of one stream: one line when all is equal, three lines otherwise.

    name: the stream's file name. sent: how many lines were sent. comparison: the result.
    """
    head = f"  {name}: {sent} lines sent, {comparison.replies} replies compared"
    if comparison.first_difference is None:
        return head + ", all equal"
    at = 0
    while at < min(len(comparison.pc_line), len(comparison.riscv_line)):
        if comparison.pc_line[at] != comparison.riscv_line[at]:
            break
        at += 1
    return (
        f"{head}, first difference on reply {comparison.first_difference}, near byte {at + 1}:\n"
        f"      PC:     {_around(comparison.pc_line, at)}\n"
        f"      RISC-V: {_around(comparison.riscv_line, at)}"
    )


def allocator_size(replies: Sequence[bytes]) -> str:
    """Returns the allocator's size in bytes from the first `info` reply, or "?" when there is none.

    replies: the reply lines of one build.
    """
    for line in replies:
        found = MACHINE_FIELD.search(line)
        if found is not None:
            return found.group(1).decode("ascii")
    return "?"


def main() -> int:
    """Builds both programs, sends every stored stream to both, prints one line per stream and a verdict.

    Returns one of the EXIT_ codes.
    """
    started = time.monotonic()
    missing = missing_tool()
    if missing is not None:
        print(missing[1])
        return missing[0]
    print("RISC-V check: the C core and the stand-in on a 32-bit RISC-V CPU with doubles in software.")
    try:
        riscv = build_riscv(standin_sources(), "standin-rv32")
        pc = c_build.build(standin_sources(), "standin", include_dirs=[CORE_DIR], libs=PC_LIBS)
    except c_build.BuildError as error:
        print(f"RISC-V check: FAIL, a build did not work.\n{error}")
        return EXIT_BUILD_FAILED
    problem = float_abi_problem(riscv.output.read_bytes()[:ELF32_HEADER_BYTES])
    if problem is not None:
        print(f"RISC-V check: FAIL, {problem}: {riscv.output.name}")
        return EXIT_BUILD_FAILED
    print(f"  built: {riscv.output.name} ({' '.join([*TARGET_FLAGS, *SOFT_FLOAT_CPU])}), {_took(riscv)}")
    print("  its ELF header: a 32-bit RISC-V program with the soft-float ABI")
    print(f"  run on: {' '.join(emulator_command())} (RV32IMAC, no floating-point unit)")
    print(f"  against: {pc.output.name} ({pc.compiler.name} on this PC), {_took(pc)}")
    streams = stream_files()
    total = 0
    sizes = ("?", "?")
    all_equal = True
    for path in streams:
        lines = sent_lines(path)
        try:
            pc_replies = run_program([str(pc.output), "--stdio"], lines)
            riscv_replies = run_program([*emulator_command(), str(riscv.output), "--stdio"], lines)
        except ProgramError as error:
            print(f"  {path.name}: {error}")
            all_equal = False
            continue
        comparison = compare_replies(pc_replies, riscv_replies)
        print(describe(path.name, len(lines), comparison))
        total += comparison.replies
        all_equal = all_equal and comparison.first_difference is None
        if sizes[0] == "?":
            sizes = (allocator_size(pc_replies), allocator_size(riscv_replies))
    print(
        f"  not compared: the allocator's size in `info`: {sizes[0]} bytes on this PC, {sizes[1]} on RISC-V"
    )
    seconds = time.monotonic() - started
    if not all_equal or total == 0:
        print(f"RISC-V check: FAIL, the two builds answer differently ({seconds:.1f} s). {PORTABILITY_ONLY}")
        return EXIT_DIFFERENT
    print(
        f"RISC-V check: PASS, {total} replies in {len(streams)} streams equal byte for byte, all but that "
        f"one size ({seconds:.1f} s)."
    )
    print(PORTABILITY_ONLY)
    return EXIT_EQUAL


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def _around(line: bytes, at: int) -> str:
    """Returns the part of a reply around one byte, as text, with "..." where it was cut.

    line: the reply. at: the index of the first byte that differs.
    """
    start = max(0, at - SHOWN_BYTES)
    end = at + SHOWN_BYTES
    text = line[start:end].decode("utf-8", errors="replace")
    before = "..." if start > 0 else ""
    after = "..." if end < len(line) else ""
    return before + text + after


def _took(build: c_build.BuildResult) -> str:
    """Returns how long a build took, in words.

    build: the result of a build.
    """
    if build.cached:
        return "built before"
    return f"built in {build.seconds:.1f} s"


# ---------------------------------------------------------------------------
# ENTRY
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    sys.exit(main())
