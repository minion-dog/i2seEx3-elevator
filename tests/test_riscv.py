"""Tests for tools/riscv_check.py: the C core and the stand-in on a 32-bit RISC-V CPU with no floating-point
unit, run under an emulator on the stored streams (PLAN section 10, stand-out 3).

A portability check: equal replies there do not show that the board works.
The tests that build and run need Zig's C compiler (pip package ziglang) and qemu-riscv32; without them
they are skipped with the reason.

Run: python -m pytest tests/test_riscv.py
"""

import re
import struct
import subprocess
from pathlib import Path

import pytest

from tools import riscv_check

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

MISSING = riscv_check.missing_tool()  # None when Zig and the emulator are both here
needs_tools = pytest.mark.skipif(MISSING is not None, reason=MISSING[1] if MISSING else "")

ELF_HEADER = "<4sBBBB8xHHIIIIIHHHHHH"  # the 52 bytes of a 32-bit ELF header, little-endian
EM_X86_64 = 62  # the machine number of a 64-bit PC
FLAGS_SOFT_RVC = 0x1  # compressed instructions, soft-float ABI: what the check wants
FLAGS_DOUBLE_RVC = 0x5  # compressed instructions, double-float ABI: doubles in a floating-point unit
STREAM_LINE = re.compile(r"^  (\S+): (\d+) lines sent, (\d+) replies compared, all equal$", re.M)
HARD_FLOAT_CPU = ("-mcpu=generic_rv32+m+a+c+f+d", "-mabi=ilp32d")  # a CPU with a floating-point unit
# Divides a number that the compiler cannot know, so the division happens at run time.
DIVIDE_PROGRAM = """#include <stdio.h>
#include <stdlib.h>
int main(int argc, char **argv)
{
    double value = atof(argv[argc - 1]);
    printf("%.17g\\n", value / 3.0);
    return 0;
}
"""
INFO_PC = (  # an `info` reply of the PC build, shortened
    b'{"type":"info","body":{"core":1,"counters":{"visits":52},'
    b'"memory":{"allocator_bytes":51816,"free_heap":null}}}'
)


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def elf_header(elf_class: int = 1, machine: int = riscv_check.EM_RISCV, flags: int = FLAGS_SOFT_RVC) -> bytes:
    """Returns a hand-made 52-byte ELF header of a little-endian program.

    elf_class: 1 for 32-bit, 2 for 64-bit. machine: the CPU's machine number.
    flags: the e_flags word; for RISC-V its bits 1 and 2 name the float ABI.
    """
    return struct.pack(
        ELF_HEADER, b"\x7fELF", elf_class, 1, 1, 0, 2, machine, 1, 0x10000, 52, 0, flags, 52, 32, 1, 40, 0, 0
    )


# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


@pytest.mark.slow
@needs_tools
def test_tc_brd_80_every_stored_stream_gets_the_pc_replies_on_risc_v(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """TC-BRD-80: the stand-in built for a 32-bit RISC-V CPU without a floating-point unit gives, under the
    emulator, the PC build's reply to every line of every stored stream; the verdict says it is a
    portability check only."""
    code = riscv_check.main()
    printed = capsys.readouterr().out
    assert code == riscv_check.EXIT_EQUAL, printed
    found = STREAM_LINE.findall(printed)
    names = [name for name, _, _ in found]
    assert names == [path.name for path in riscv_check.stream_files()], printed
    for name, sent, replies in found:
        assert int(sent) == int(replies) > 0, name
    assert "soft-float" in printed
    assert "does not show that the board works" in printed


def test_tc_brd_81_a_one_byte_difference_is_reported_on_its_line() -> None:
    """TC-BRD-81: two reply lists that differ in one byte of the third line: the comparison names reply 3
    and keeps both lines; equal lists have no difference."""
    pc = [
        b'{"type":"ack","body":{}}',
        b'{"type":"ack","body":{}}',
        b'{"type":"prediction","body":{"t":20.25}}',
    ]
    riscv = [*pc[:2], b'{"type":"prediction","body":{"t":20.26}}']
    comparison = riscv_check.compare_replies(pc, riscv)
    assert comparison.replies == 3
    assert comparison.first_difference == 3
    assert (comparison.pc_line, comparison.riscv_line) == (pc[2], riscv[2])
    assert "first difference on reply 3" in riscv_check.describe("x.jsonl", 3, comparison)
    same = riscv_check.compare_replies(pc, list(pc))
    assert same.first_difference is None
    assert (
        riscv_check.describe("x.jsonl", 3, same) == "  x.jsonl: 3 lines sent, 3 replies compared, all equal"
    )


def test_tc_brd_82_a_missing_reply_is_a_difference() -> None:
    """TC-BRD-82: a build that stops answering early differs at the first reply it did not give."""
    pc = [b"a", b"b", b"c"]
    comparison = riscv_check.compare_replies(pc, pc[:1])
    assert comparison.replies == 3
    assert comparison.first_difference == 2
    assert comparison.riscv_line == riscv_check.NO_REPLY


def test_tc_brd_83_only_the_allocator_size_in_info_is_set_aside() -> None:
    """TC-BRD-83: the size of the allocator object in `info` differs between a 64-bit and a 32-bit CPU and is
    not compared; any other byte of the same reply still counts."""
    other_size = INFO_PC.replace(b"51816", b"51776")
    assert riscv_check.compare_replies([INFO_PC], [other_size]).first_difference is None
    other_counter = other_size.replace(b'"visits":52', b'"visits":53')
    assert riscv_check.compare_replies([INFO_PC], [other_counter]).first_difference == 1
    assert riscv_check.allocator_size([b"x", INFO_PC]) == "51816"


def test_tc_brd_84_the_soft_float_check_reads_the_elf_header() -> None:
    """TC-BRD-84: a hand-made header of a 32-bit RISC-V program with the soft-float ABI passes; the
    double-float ABI, a 64-bit program, another CPU and a file that is not a program are refused."""
    assert riscv_check.float_abi_problem(elf_header()) is None
    double = riscv_check.float_abi_problem(elf_header(flags=FLAGS_DOUBLE_RVC))
    assert double is not None and "double-float" in double
    wide = riscv_check.float_abi_problem(elf_header(elf_class=2))
    assert wide is not None and "32-bit" in wide
    other = riscv_check.float_abi_problem(elf_header(machine=EM_X86_64))
    assert other is not None and "RISC-V" in other
    for junk in (b"", b"#!/bin/sh\n", elf_header()[:20]):
        problem = riscv_check.float_abi_problem(junk)
        assert problem is not None and "ELF" in problem


def test_tc_brd_85_a_missing_compiler_or_emulator_has_its_own_exit_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """TC-BRD-85: without Zig, or without qemu-riscv32, the tool builds nothing, says so in a plain sentence
    and ends with its own exit code, different from "equal", "different" and "build failed"."""
    common = {riscv_check.EXIT_EQUAL, riscv_check.EXIT_DIFFERENT, riscv_check.EXIT_BUILD_FAILED}
    assert riscv_check.EXIT_NO_ZIG != riscv_check.EXIT_NO_QEMU
    assert {riscv_check.EXIT_NO_ZIG, riscv_check.EXIT_NO_QEMU}.isdisjoint(common)
    monkeypatch.setattr(riscv_check, "ZIG_MODULE", "json")  # a module every Python has: Zig counts as found
    monkeypatch.setattr(riscv_check, "QEMU", "no-such-emulator-ex3")
    assert riscv_check.main() == riscv_check.EXIT_NO_QEMU
    assert "emulator" in capsys.readouterr().out
    monkeypatch.setattr(riscv_check, "ZIG_MODULE", "no_such_module_ex3")
    assert riscv_check.main() == riscv_check.EXIT_NO_ZIG
    assert "Zig" in capsys.readouterr().out


@pytest.mark.slow
@needs_tools
def test_tc_brd_86_a_hard_float_program_is_refused_and_stops_on_the_emulated_cpu(tmp_path: Path) -> None:
    """TC-BRD-86: the control that the check can fail: a small program built for a CPU with a floating-point
    unit is refused by the soft-float check, and it stops on the emulated CPU at its first float
    instruction, while the same program built with doubles in software runs and divides right."""
    source = tmp_path / "divide.c"
    source.write_text(DIVIDE_PROGRAM, encoding="utf-8")
    hard = riscv_check.build_riscv([source], "divide-rv32-hard", HARD_FLOAT_CPU).output
    problem = riscv_check.float_abi_problem(hard.read_bytes()[: riscv_check.ELF32_HEADER_BYTES])
    assert problem is not None and "double-float" in problem
    stopped = subprocess.run(
        [*riscv_check.emulator_command(), str(hard), "1"], capture_output=True, timeout=60
    )
    assert stopped.returncode != 0
    soft = riscv_check.build_riscv([source], "divide-rv32-soft").output
    assert riscv_check.float_abi_problem(soft.read_bytes()[: riscv_check.ELF32_HEADER_BYTES]) is None
    ran = subprocess.run([*riscv_check.emulator_command(), str(soft), "1"], capture_output=True, timeout=60)
    assert (ran.returncode, ran.stdout) == (0, b"0.33333333333333331\n")
