"""Tests of the board's firmware wrapper (allocator/esp32/src/main.cpp), run on this PC against a fake board.

No PlatformIO and no board are needed. The wrapper is built with a C++ compiler (g++, clang++, or Zig's
"python -m ziglang c++") together with the C core (as C99, with the flags of tools/c_build.py) and the
fakes of allocator/tests/esp32_fakes/: Arduino.h, WiFi.h, Preferences.h, esp_log.h, esp_heap_caps.h and
board_driver.cpp, which feeds scripted bytes into the fake serial port, the fake USB port of the chip and
the fake TCP client and records what the wrapper writes. The replies are compared with those of the PC
stand-in (standin --stdio) for the same lines. Most tests use the build of an ESP32-S3 or ESP32-C3, whose
chip has its own USB port (ARDUINO_USB_MODE=1); one builds it as for the classic ESP32, which has none.
What this cannot show: the real Arduino and ESP32 libraries, the chip's timing and memory. The firmware
CI builds the real thing for three chip families; the run on a real board stays OPEN (D35).

Run: python -m pytest tests/test_board_firmware.py
     EX3_SANITIZE=1 python -m pytest tests/test_board_firmware.py   (Linux: also with the sanitizers)
"""

from __future__ import annotations

import configparser
import hashlib
import importlib.util
import json
import os
import re
import shutil
import struct
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from tools import c_build

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
CORE_DIR = REPO_ROOT / "allocator" / "core"
FAKES_DIR = REPO_ROOT / "allocator" / "tests" / "esp32_fakes"
WRAPPER = REPO_ROOT / "allocator" / "esp32" / "src" / "main.cpp"
DRIVER = FAKES_DIR / "board_driver.cpp"
PLATFORMIO_INI = REPO_ROOT / "allocator" / "esp32" / "platformio.ini"
STANDIN_SOURCE = REPO_ROOT / "allocator" / "host" / "standin.c"
EXAMPLE_CONFIG = REPO_ROOT / "contract" / "example.config.json"
STREAMS_DIR = REPO_ROOT / "tests" / "vectors" / "streams"

# arduino-esp32 2.0.x builds sketches as gnu++11, so the wrapper is checked as C++11. On Windows the test
# driver's standard headers come from Microsoft's C++ library, which needs C++14 or newer; there the
# host build uses C++14 (a superset), and the C++11 check is left to the Linux runs.
CXX_STANDARD = "-std=c++14" if c_build.IS_WINDOWS else "-std=c++11"
CXX_FLAGS = [CXX_STANDARD, "-O1"]
CXX_WARNINGS = ["-Wall", "-Wextra", "-Wpedantic", "-Werror", "-Wdouble-promotion", "-Wfloat-conversion"]
# The wrapper's own frame limit, above the core's 512 bytes: the loop task has 8 KB (D18), and on Windows
# the x64 calling convention adds room per call, so clang there measures serve() at 536 bytes.
WRAPPER_FRAME_FLAG = "-Wframe-larger-than=768"
# Microsoft's C++ library refuses a clang older than the one it was made for (error STL1000), and the
# Windows CI images pair a newer library with an older LLVM clang. The library offers this switch for
# exactly that case; the wrapper uses only plain C++11, so nothing it needs is missing.
CXX_WINDOWS_FLAGS = ["-D_ALLOW_COMPILER_AND_STL_VERSION_MISMATCH"] if c_build.IS_WINDOWS else []
USB_PORT_FLAG = "-DARDUINO_USB_MODE=1"  # the ESP32-S3 and ESP32-C3 images: the chip's own USB port is served
MATH_LIBS: tuple[str, ...] = () if c_build.IS_WINDOWS else ("m",)  # machine.c calls sqrt
RUN_TIMEOUT_S = 120.0  # one script runs in well under a second; the sanitizers make it slower
STANDIN_TIMEOUT_S = 60.0  # the stand-in answers a stored session in well under a second

TCP_PORT = 3333  # the board's TCP port (PLAN D9)
BOARD_IP = "192.168.1.50"  # the address the fake network gives the board at its first join (board_driver.cpp)
SECOND_IP = "192.168.1.51"  # and at its second join, to another network
FAKE_CHIP = "ESP32-HOST-FAKE"  # what the fake ESP.getChipModel() says
FAKE_FREE_HEAP = 123456  # what the fake ESP.getFreeHeap() says, bytes
FAKE_FREE_STACK = 5120  # what the fake uxTaskGetStackHighWaterMark() says, bytes
JOIN_MS = 1500  # the fake network lets the board in this long after WiFi.begin(), ms
WIFI_GIVE_UP_MS = 15000  # the wrapper stops waiting for Wi-Fi after this long (task of M4), ms
WIFI_GIVE_UP_SLACK_MS = 1000  # it may check a little later than exactly then, ms
LOG_LEVEL_NONE = "0"  # ESP_LOG_NONE: none of the chip's own log lines reach the serial port
OVERSIZED_BYTES = 20000  # a line well past the limit of 16,384 bytes, its newline included (D18)
LINE_PAUSE_MS = 2000  # a half line whose channel sent nothing for this long is dropped (main.cpp), ms
PAUSE_MARGIN_MS = 500  # a pause this much shorter or longer than LINE_PAUSE_MS, ms
# Made-up Wi-Fi details: no real network's name or password ever appears in a test (D15).
TEST_NETWORK = "ex3-test-network"
TEST_PASSWORD = "made-up-not-a-password"
OTHER_NETWORK = "ex3-other-network"
OTHER_PASSWORD = "another-made-up-one"
NAME_MAX_BYTES = 32  # the longest Wi-Fi name there is
PASSWORD_MAX_BYTES = 64  # the longest Wi-Fi password there is
BOARD_KEYS = {"chip", "free_heap", "min_free_stack", "lines"}
HEAP_WORDS = re.compile(r"\b(malloc|calloc|realloc|free|new|delete|String|std)\b")  # heap use on the board

# ---------------------------------------------------------------------------
# HELPERS: messages
# ---------------------------------------------------------------------------


def message(kind: str, body: object) -> bytes:
    """Returns one message line without its newline.

    kind: the message type. body: the message body.
    """
    return json.dumps({"type": kind, "body": body}, separators=(",", ":")).encode("utf-8")


def request_line(request_id: str, time_s: float, src: int, dst: int) -> bytes:
    """Returns a `request` line. request_id: the id. time_s: seconds. src, dst: floors."""
    return message("request", {"request_id": request_id, "time_s": time_s, "src": src, "dst": dst})


CONFIG_LINE = message("config", json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8")))
STATE_LINE = message(
    "state",
    {"elevator_id": "E1", "time_s": 1.0, "floor": 0, "queue": [], "persons": 0, "load_kg": 0.0},
)
R1_LINE = request_line("R1", 3.1, 0, 7)  # the contract's example request
R2_LINE = request_line("R2", 4.0, 12, 0)
INFO_LINE = message("info", {})
BOARD_LINE = message("board", {})
EMPTY_WIFI_LINE = message("wifi", {})
CORE_LINES = [CONFIG_LINE, STATE_LINE, R1_LINE]  # a config, a state and a request (task of M4)


def wifi_line(name: str, password: str) -> bytes:
    """Returns a `wifi` line with Wi-Fi details. name, password: the made-up details."""
    return message("wifi", {"name": name, "password": password})


def joined(lines: list[bytes]) -> bytes:
    """Returns lines as the bytes of one stream, each with its newline. lines: without newlines."""
    return b"".join(line + b"\n" for line in lines)


def sent_lines(stream: Path) -> list[bytes]:
    """Returns the lines a stored session sent, in order.

    stream: a .jsonl wire log of tests/vectors/streams.
    """
    lines: list[bytes] = []
    for row in stream.read_text(encoding="utf-8").splitlines():
        entry = json.loads(row)
        if entry["direction"] == "sent":
            lines.append(entry["text"].encode("utf-8"))
    return lines


# ---------------------------------------------------------------------------
# HELPERS: the script of the fake board (board_driver.cpp lists the records)
# ---------------------------------------------------------------------------


def step(kind: bytes, payload: bytes = b"") -> bytes:
    """Returns one record of a script. kind: one byte. payload: its bytes."""
    return kind + struct.pack("<I", len(payload)) + payload


def boot() -> bytes:
    """Returns the record for power-up: setup() runs."""
    return step(b"B")


def serial(data: bytes) -> bytes:
    """Returns the record for bytes that arrive on the serial port. data: the bytes."""
    return step(b"S", data)


def tcp(data: bytes) -> bytes:
    """Returns the record for bytes that arrive from the TCP client. data: the bytes."""
    return step(b"T", data)


def usb(data: bytes) -> bytes:
    """Returns the record for bytes that arrive on the chip's own USB port (ESP32-S3, ESP32-C3).

    data: the bytes.
    """
    return step(b"U", data)


SENDERS: dict[str, Callable[[bytes], bytes]] = {"S": serial, "U": usb, "T": tcp}  # channel -> its record


def knock() -> bytes:
    """Returns the record for a TCP client that knocks on the server."""
    return step(b"C")


def hang_up() -> bytes:
    """Returns the record for a TCP client that hangs up."""
    return step(b"D")


def let_pass(ms: int) -> bytes:
    """Returns the record for time that passes on the board's clock. ms: milliseconds."""
    return step(b"Z", str(ms).encode())


def network(answers: bool) -> bytes:
    """Returns the record that says whether a Wi-Fi network answers WiFi.begin(). answers: True = it does."""
    return step(b"W", b"1" if answers else b"0")


def stored(name: str, password: str) -> bytes:
    """Returns the record for Wi-Fi details already in the board's storage. name, password: made up."""
    return step(b"P", f"{name}\n{password}".encode())


ONLINE = [  # the board starts with stored details, joins the network, and a TCP client connects
    network(True),
    stored(TEST_NETWORK, TEST_PASSWORD),
    boot(),
    let_pass(JOIN_MS + 500),
    knock(),
]


@dataclass(frozen=True)
class Board:
    """What one run of the fake board recorded, in order: a list of (kind, bytes)."""

    records: list[tuple[str, bytes]]

    def texts(self, kind: str) -> list[str]:
        """Returns the content of every record of one kind, as text. kind: 'E', 'J', 'N', ..."""
        return [data.decode("utf-8") for found, data in self.records if found == kind]

    def written(self, channel: str) -> bytes:
        """Returns every byte the wrapper wrote on a channel. channel: 'S' serial, 'U' USB port, 'T' TCP."""
        return b"".join(data for found, data in self.records if found == channel)

    def lines(self) -> list[tuple[str, bytes]]:
        """Returns every whole line the wrapper wrote, as (channel, line without newline), in order."""
        pending = {channel: b"" for channel in SENDERS}
        result: list[tuple[str, bytes]] = []
        for found, data in self.records:
            if found not in pending:
                continue
            pending[found] += data
            while b"\n" in pending[found]:
                line, _, pending[found] = pending[found].partition(b"\n")
                result.append((found, line))
        return result

    def replies(self, channel: str) -> list[dict[str, Any]]:
        """Returns the reply lines of one channel, parsed. channel: 'S', 'U' or 'T'."""
        return [json.loads(line) for found, line in self.lines() if found == channel]

    def storage(self) -> dict[str, str]:
        """Returns the board's storage at the end: "namespace/key" -> text."""
        entries: dict[str, str] = {}
        for text in self.texts("N"):
            key, _, value = text.partition("=")
            entries[key] = value
        return entries

    def joins(self) -> list[tuple[str, str]]:
        """Returns the (name, password) of every WiFi.begin() call."""
        result: list[tuple[str, str]] = []
        for text in self.texts("J"):
            name, _, password = text.partition("\n")
            result.append((name, password))
        return result

    def let_pass_ms(self) -> int:
        """Returns the milliseconds that delay() and the script let pass on the board's clock."""
        return int(self.texts("K")[-1])


# ---------------------------------------------------------------------------
# HELPERS: the build
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HostBuild:
    """The wrapper built for this PC.

    program: the driver with the wrapper and the core. compiler: its name. flags: main.cpp's flags.
    """

    program: Path
    compiler: str
    flags: list[str]


def find_cxx() -> list[tuple[str, tuple[str, ...]]]:
    """Returns this PC's C++ compilers as (name, command), in the order tools/c_build.py tries C compilers.

    EX3_CC (gcc, clang or zig) keeps only the matching one, as it does for tools/c_build.py.
    """
    native: list[tuple[str, tuple[str, ...]]] = []
    for name in ("g++", "clang++"):
        if shutil.which(name):
            native.append((name, (name,)))
    zig: list[tuple[str, tuple[str, ...]]] = []
    if importlib.util.find_spec("ziglang") is not None:
        zig.append(("zig c++", (sys.executable, "-m", "ziglang", "c++")))
    found = zig + native if c_build.IS_WINDOWS else native + zig
    wanted = {"gcc": "g++", "clang": "clang++", "zig": "zig"}.get(
        os.environ.get(c_build.COMPILER_ENV, ""), ""
    )
    return [entry for entry in found if entry[0].startswith(wanted)]


def relative(path: Path) -> str:
    """Returns a path relative to the project folder with forward slashes, as tools/c_build.py hands it on."""
    return os.path.relpath(path, REPO_ROOT).replace(os.sep, "/")


def compile_flags(sanitize: bool, usb_port: bool) -> tuple[list[str], list[str], list[str]]:
    """Returns the flags for the core's C files, for the driver and for the wrapper (main.cpp).

    sanitize: add the sanitizers, and drop the stack-frame limit, which they break (as tools/c_build.py
    does). Without them the core keeps its frames under 512 bytes and the wrapper under 768: the loop task
    has 8 KB.
    usb_port: build as for an ESP32-S3 or ESP32-C3, whose chip has its own USB port (USB_PORT_FLAG).
    """
    common = [*c_build.NUMBER_FLAGS, *c_build.WINDOWS_FLAGS]
    c_flags = ["-x", "c", *c_build.BASE_FLAGS, *common, *c_build.STRICT_FLAGS]
    cxx_flags = ["-x", "c++", *CXX_FLAGS, *common, *CXX_WINDOWS_FLAGS, *CXX_WARNINGS]
    if usb_port:
        cxx_flags.append(USB_PORT_FLAG)
    if sanitize:
        c_flags += c_build.SANITIZER_FLAGS
        cxx_flags += c_build.SANITIZER_FLAGS
        return c_flags, cxx_flags, cxx_flags
    return [*c_flags, c_build.FRAME_FLAG], cxx_flags, [*cxx_flags, WRAPPER_FRAME_FLAG]


def try_build(command: tuple[str, ...], sanitize: bool, usb_port: bool, output: Path) -> str | None:
    """Builds the driver, the wrapper and the core with one compiler. Returns None, or why it failed.

    command: the compiler. sanitize: with the sanitizers. usb_port: with the chip's own USB port.
    output: where the program goes.
    Each file is compiled on its own, inside build/, with paths relative to the project folder, so that
    a folder name with unusual letters never reaches the compiler (as in tools/c_build.py).
    """
    c_flags, cxx_flags, wrapper_flags = compile_flags(sanitize, usb_port)
    includes = ["-I" + relative(CORE_DIR), "-I" + relative(FAKES_DIR)]
    work = c_build.BUILD_DIR / "tmp" / f"board_host-{os.getpid()}-{int(usb_port)}"
    work.mkdir(parents=True, exist_ok=True)
    environment = dict(os.environ, TMP=str(work), TEMP=str(work), TMPDIR=str(work))
    environment.update(ZIG_GLOBAL_CACHE_DIR=str(c_build.BUILD_DIR / "zig-cache"))
    environment.update(ZIG_LOCAL_CACHE_DIR=str(c_build.BUILD_DIR / "zig-cache"))
    jobs: list[list[str]] = []
    for source in sorted(CORE_DIR.glob("*.c")):
        jobs.append([*c_flags, *includes, "-c", relative(source)])
    jobs.append([*wrapper_flags, *includes, "-c", relative(WRAPPER)])
    jobs.append([*cxx_flags, *includes, "-c", relative(DRIVER)])
    objects: list[str] = []
    try:
        for number, job in enumerate(jobs):
            objects.append(relative(work / f"part{number}.o"))
            problem = run_compiler([*command, *job, "-o", objects[-1]], environment)
            if problem is not None:
                return problem
        sanitizers = c_build.SANITIZER_FLAGS if sanitize else []
        partial = output.with_name(f"{output.stem}.part{os.getpid()}{output.suffix}")
        libs = ["-l" + lib for lib in MATH_LIBS]
        problem = run_compiler([*command, *sanitizers, *objects, "-o", relative(partial), *libs], environment)
        if problem is not None:
            return problem
        os.replace(partial, output)
        return None
    finally:
        shutil.rmtree(work, ignore_errors=True)


def run_compiler(command: list[str], environment: dict[str, str]) -> str | None:
    """Runs one compiler command in the project folder. Returns None, or its messages when it failed.

    command: the whole command. environment: the settings it runs with.
    """
    try:
        done = subprocess.run(
            command,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=c_build.COMPILE_TIMEOUT_S,
            cwd=REPO_ROOT,
            env=environment,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"could not run: {error}"
    if done.returncode != 0:
        return (done.stderr or done.stdout).strip() or f"exit code {done.returncode}"
    return None


def build_host(usb_port: bool) -> HostBuild:
    """Builds the wrapper on the fake board with the first C++ compiler that manages it, or reuses that build.

    usb_port: True as for an ESP32-S3 or ESP32-C3 (the chip's own USB port is served), False as for the
    classic ESP32. Skips the calling test when this PC has no C++ compiler; fails it when every compiler
    failed.
    """
    sanitize = os.environ.get(c_build.SANITIZE_ENV) == "1" and not c_build.IS_WINDOWS
    compilers = find_cxx()
    if not compilers:
        pytest.skip("no C++ compiler on this PC (looked for g++, clang++ and the pip package ziglang)")
    sources = [
        path
        for path in [*sorted(CORE_DIR.glob("*")), WRAPPER, *sorted(FAKES_DIR.glob("*"))]
        if path.is_file()
    ]
    failures: list[str] = []
    for name, command in compilers:
        digest = hashlib.sha256(name.encode() + repr(compile_flags(sanitize, usb_port)).encode())
        for source in sources:
            digest.update(source.name.encode() + source.read_bytes())
        suffix = ".exe" if c_build.IS_WINDOWS else ""
        output = c_build.BUILD_DIR / f"board_host-{digest.hexdigest()[:12]}{suffix}"
        if not output.exists():
            problem = try_build(command, sanitize, usb_port, output)
            if problem is not None:
                failures.append(f"{name}: {problem}")
                continue
        return HostBuild(program=output, compiler=name, flags=compile_flags(sanitize, usb_port)[2])
    pytest.fail("the wrapper did not build on the fake board:\n" + "\n".join(failures))


def run_board(host: HostBuild, steps: list[bytes], folder: Path) -> Board:
    """Runs one script on the fake board and returns what it recorded.

    host: the built program. steps: the records of the script. folder: a private folder for the two files.
    Fails the calling test when the program does not end cleanly.
    """
    script = folder / "script.bin"
    output = folder / "output.bin"
    script.write_bytes(b"".join(steps))
    done = subprocess.run(
        [str(host.program), str(script), str(output)],
        capture_output=True,
        timeout=RUN_TIMEOUT_S,
        check=False,
    )
    assert done.returncode == 0, f"the fake board ended with code {done.returncode}: {done.stderr!r}"
    data = output.read_bytes()
    records: list[tuple[str, bytes]] = []
    at = 0
    while at < len(data):
        kind = data[at : at + 1].decode("ascii")
        (count,) = struct.unpack("<I", data[at + 1 : at + 5])
        records.append((kind, data[at + 5 : at + 5 + count]))
        at += 5 + count
    board = Board(records=records)
    assert board.texts("E") == [], "the wrapper used the board in a way the real board does not allow"
    return board


def standin_replies(program: Path, stream: bytes) -> list[bytes]:
    """Returns the reply lines of `standin --stdio` for a byte stream, without newlines.

    program: the built stand-in. stream: the bytes it reads.
    """
    done = subprocess.run(
        [str(program), "--stdio"], input=stream, capture_output=True, timeout=STANDIN_TIMEOUT_S, check=True
    )
    return done.stdout.split(b"\n")[:-1]


def parsed(lines: list[bytes]) -> list[dict[str, Any]]:
    """Returns reply lines parsed, so that numbers compare as numbers (BUILD_SPEC 8.3). lines: the replies."""
    return [json.loads(line) for line in lines]


def platformio_ini() -> configparser.ConfigParser:
    """Returns platformio.ini read as sections and options, with ${...} left as written."""
    parser = configparser.ConfigParser(interpolation=None)
    parser.read_string(PLATFORMIO_INI.read_text(encoding="utf-8"))
    return parser


# ---------------------------------------------------------------------------
# FIXTURES
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def host() -> HostBuild:
    """The wrapper, the core and the fake board, built once for this file as for an ESP32-S3 or ESP32-C3."""
    return build_host(usb_port=True)


@pytest.fixture(scope="module")
def classic_host() -> HostBuild:
    """The same, built as for the classic ESP32, whose chip has no USB port of its own."""
    return build_host(usb_port=False)


@pytest.fixture(scope="module")
def standin() -> Path:
    """The PC stand-in, built as tests/test_standin.py builds it, plus the math library that clang needs."""
    sources = [STANDIN_SOURCE, *sorted(CORE_DIR.glob("*.c"))]
    libs = (*c_build.SOCKET_LIBS, *MATH_LIBS)
    return c_build.build(sources, "standin", include_dirs=[CORE_DIR], libs=libs).output


# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


def test_tc_brd_10_the_wrapper_builds_on_the_fake_board_with_every_warning_an_error(host: HostBuild) -> None:
    """TC-BRD-10: main.cpp (C++11), the core (C99) and the fakes build with -Wall -Wextra -Werror."""
    assert host.program.exists()
    assert {CXX_STANDARD, "-Wall", "-Wextra", "-Werror"} <= set(host.flags)


def test_tc_brd_11_the_serial_port_gives_the_stand_ins_replies(
    host: HostBuild, standin: Path, tmp_path: Path
) -> None:
    """TC-BRD-11: a config, a state and a request over the fake serial port get exactly the replies that
    `standin --stdio` gives for the same lines, and nothing goes to TCP."""
    board = run_board(host, [boot(), serial(joined(CORE_LINES))], tmp_path)
    expected = parsed(standin_replies(standin, joined(CORE_LINES)))
    assert board.replies("S") == expected
    assert [reply["type"] for reply in expected] == ["ack", "ack", "response"]
    assert board.written("T") == b""


def test_tc_brd_12_the_tcp_client_gives_the_stand_ins_replies(
    host: HostBuild, standin: Path, tmp_path: Path
) -> None:
    """TC-BRD-12: once Wi-Fi is joined, the server listens on port 3333; the same lines from the TCP client
    get the stand-in's replies on TCP, Nagle's rule is off before the first reply (D9), serial stays quiet."""
    board = run_board(host, [*ONLINE, tcp(joined(CORE_LINES))], tmp_path)
    assert board.texts("L") == [str(TCP_PORT)]
    assert board.replies("T") == parsed(standin_replies(standin, joined(CORE_LINES)))
    assert board.written("S") == b""


@pytest.mark.parametrize("stream", sorted(STREAMS_DIR.glob("*.jsonl")), ids=lambda path: path.stem)
def test_tc_brd_13_stored_sessions_on_every_channel_give_the_stand_ins_replies(
    host: HostBuild, standin: Path, tmp_path: Path, stream: Path
) -> None:
    """TC-BRD-13: every line of a stored session, sent in turn over serial, the chip's USB port and TCP, gets
    the stand-in's reply, on the channel the line came from: one allocator serves all three channels."""
    lines = sent_lines(stream)
    steps = list(ONLINE)
    channels: list[str] = []
    order = list(SENDERS)
    for number, line in enumerate(lines):
        channel = order[number % len(order)]
        steps.append(SENDERS[channel](line + b"\n"))
        channels.append(channel)
    board = run_board(host, steps, tmp_path)
    got = board.lines()
    expected = standin_replies(standin, joined(lines))
    assert [channel for channel, _ in got] == channels
    assert parsed([line for _, line in got]) == parsed(expected)


def test_tc_brd_14_a_line_split_over_many_reads_gets_one_reply(
    host: HostBuild, standin: Path, tmp_path: Path
) -> None:
    """TC-BRD-14: a config that arrives one byte at a time, each byte in its own read, gets one `ack`; the
    request after it gets the stand-in's answer."""
    stream = joined([CONFIG_LINE, R1_LINE])
    steps = [boot(), *[serial(stream[at : at + 1]) for at in range(len(stream))]]
    board = run_board(host, steps, tmp_path)
    assert board.replies("S") == parsed(standin_replies(standin, stream))


def test_tc_brd_15_two_lines_in_one_read_get_two_replies_in_order(
    host: HostBuild, standin: Path, tmp_path: Path
) -> None:
    """TC-BRD-15: two whole lines in one read, and the rest in the next, get their replies in order."""
    stream = joined([CONFIG_LINE, R1_LINE, R2_LINE])
    cut = len(joined([CONFIG_LINE, R1_LINE])) + 10
    board = run_board(host, [boot(), serial(stream[:cut]), serial(stream[cut:])], tmp_path)
    assert board.replies("S") == parsed(standin_replies(standin, stream))
    assert len(board.replies("S")) == 3


@pytest.mark.parametrize("channel", ["S", "T"])
def test_tc_brd_16_an_oversized_line_gets_one_error_and_the_next_line_works(
    host: HostBuild, standin: Path, tmp_path: Path, channel: str
) -> None:
    """TC-BRD-16: a line of 20,000 bytes gets exactly one `error` (rule V8) and the line after it the
    stand-in's answer, on serial and on TCP."""
    stream = joined([CONFIG_LINE, b"x" * OVERSIZED_BYTES, R1_LINE])
    send = serial if channel == "S" else tcp
    board = run_board(host, [*ONLINE, send(stream)], tmp_path)
    replies = board.replies(channel)
    assert replies == parsed(standin_replies(standin, stream))
    assert [reply["type"] for reply in replies] == ["ack", "error", "response"]
    assert replies[1]["body"]["message"] == "line too long"


def test_tc_brd_17_the_board_message_gives_its_numbers(host: HostBuild, tmp_path: Path) -> None:
    """TC-BRD-17: `board` gives the chip, the free heap, the least free stack and the lines handled, this one
    too. The time per answer is measured on the PC, which sees what the simulator sees."""
    steps = [
        boot(),
        serial(BOARD_LINE + b"\n"),
        serial(joined([CONFIG_LINE, STATE_LINE, INFO_LINE, BOARD_LINE])),
        serial(joined([R1_LINE, R2_LINE, INFO_LINE, BOARD_LINE])),
    ]
    board = run_board(host, steps, tmp_path)
    boards = [reply["body"] for reply in board.replies("S") if reply["type"] == "board"]
    assert len(boards) == 3
    assert all(set(body) == BOARD_KEYS for body in boards)
    assert boards[0]["chip"] == FAKE_CHIP
    assert boards[0]["free_heap"] == FAKE_FREE_HEAP
    assert boards[0]["min_free_stack"] == FAKE_FREE_STACK
    assert [body["lines"] for body in boards] == [1, 5, 9]


def test_tc_brd_18_the_board_message_is_read_strictly_on_both_channels(
    host: HostBuild, tmp_path: Path
) -> None:
    """TC-BRD-18: `board` works over TCP and with its keys in any order; a body with any key, a body that is
    not JSON and words after the object are errors; a request whose id is "board" is still a request: the
    JSON is read, never searched."""
    board_id_request = request_line("board", 3.1, 0, 7)
    steps = [
        *ONLINE,
        tcp(BOARD_LINE + b"\n"),
        serial(b'{"body":{},"type":"board"}\n'),
        serial(message("board", {"x": 1}) + b"\n"),
        serial(message("board", {"name": TEST_NETWORK}) + b"\n"),
        serial(b'{"type":"board","body":{"x":}}\n'),
        serial(BOARD_LINE + b" trailing words\n"),
        serial(joined([CONFIG_LINE, board_id_request])),
    ]
    board = run_board(host, steps, tmp_path)
    assert [reply["type"] for reply in board.replies("T")] == ["board"]
    serial_replies = board.replies("S")
    assert [reply["type"] for reply in serial_replies] == [
        "board",
        "error",
        "error",
        "error",
        "error",
        "ack",
        "response",
    ]
    assert serial_replies[-1]["body"]["request_id"] == "board"


@pytest.mark.parametrize("password", [TEST_PASSWORD, ""], ids=["password", "open-network"])
def test_tc_brd_19_the_wifi_message_stores_the_details_and_answers_without_the_password(
    host: HostBuild, tmp_path: Path, password: str
) -> None:
    """TC-BRD-19: `wifi` with a name and a password (empty for an open network) over the cable stores both in
    namespace "ex3", joins with them, and answers connected, the board's address and port 3333; the password
    is in no byte written."""
    board = run_board(
        host, [network(True), boot(), serial(wifi_line(TEST_NETWORK, password) + b"\n")], tmp_path
    )
    assert board.storage() == {"ex3/name": TEST_NETWORK, "ex3/password": password}
    assert board.joins() == [(TEST_NETWORK, password)]
    assert board.replies("S") == [
        {"type": "wifi", "body": {"connected": True, "ip": BOARD_IP, "port": TCP_PORT}}
    ]
    assert board.let_pass_ms() < WIFI_GIVE_UP_MS
    if password:
        assert password.encode() not in board.written("S") + board.written("T")


def test_tc_brd_20_a_network_that_never_answers_gets_connected_false_after_15_s(
    host: HostBuild, tmp_path: Path
) -> None:
    """TC-BRD-20: when no network answers, the reply comes after 15 s of board time, not much later: connected
    false, ip null, port 3333; the details stay stored for the next power-up."""
    board = run_board(
        host, [network(False), boot(), serial(wifi_line(TEST_NETWORK, TEST_PASSWORD) + b"\n")], tmp_path
    )
    assert board.replies("S") == [
        {"type": "wifi", "body": {"connected": False, "ip": None, "port": TCP_PORT}}
    ]
    assert WIFI_GIVE_UP_MS <= board.let_pass_ms() <= WIFI_GIVE_UP_MS + WIFI_GIVE_UP_SLACK_MS
    assert board.storage() == {"ex3/name": TEST_NETWORK, "ex3/password": TEST_PASSWORD}


def test_tc_brd_21_an_empty_wifi_message_only_reports(host: HostBuild, tmp_path: Path) -> None:
    """TC-BRD-21: `wifi` with an empty body stores nothing and joins nothing: not joined it says so; joined it
    gives the address."""
    alone = run_board(host, [boot(), serial(EMPTY_WIFI_LINE + b"\n")], tmp_path)
    assert alone.replies("S") == [
        {"type": "wifi", "body": {"connected": False, "ip": None, "port": TCP_PORT}}
    ]
    assert alone.storage() == {}
    assert alone.joins() == []
    online = run_board(host, [*ONLINE, serial(EMPTY_WIFI_LINE + b"\n")], tmp_path)
    assert online.replies("S") == [
        {"type": "wifi", "body": {"connected": True, "ip": BOARD_IP, "port": TCP_PORT}}
    ]
    assert online.joins() == [(TEST_NETWORK, TEST_PASSWORD)]


def test_tc_brd_22_the_wifi_message_is_refused_over_tcp(host: HostBuild, tmp_path: Path) -> None:
    """TC-BRD-22: `wifi` over TCP gets one `error`, and neither the storage nor the network changes (D15: the
    details travel over the cable only)."""
    board = run_board(host, [*ONLINE, tcp(wifi_line(OTHER_NETWORK, OTHER_PASSWORD) + b"\n")], tmp_path)
    assert [reply["type"] for reply in board.replies("T")] == ["error"]
    assert board.storage() == {"ex3/name": TEST_NETWORK, "ex3/password": TEST_PASSWORD}
    assert board.joins() == [(TEST_NETWORK, TEST_PASSWORD)]
    assert OTHER_PASSWORD.encode() not in board.written("S") + board.written("T")


@pytest.mark.parametrize(
    "line",
    [
        message("wifi", {"name": TEST_NETWORK}),
        message("wifi", {"password": TEST_PASSWORD}),
        message("wifi", {"name": TEST_NETWORK, "password": TEST_PASSWORD, "port": 1}),
        b'{"type":"wifi","body":{"name":"a","name":"b","password":"' + TEST_PASSWORD.encode() + b'"}}',
        wifi_line("", TEST_PASSWORD),
        wifi_line("n" * (NAME_MAX_BYTES + 1), TEST_PASSWORD),
        wifi_line(TEST_NETWORK, "p" * (PASSWORD_MAX_BYTES + 1)),
        wifi_line(TEST_NETWORK, TEST_PASSWORD + "\\"),
        message("wifi", {"name": 5, "password": TEST_PASSWORD}),
        message("wifi", {"name": TEST_NETWORK, "password": {}}),
        message("wifi", {"name": {}, "password": TEST_PASSWORD}),
        message("wifi", {"name": TEST_NETWORK, "password": []}),
        message("wifi", {"name": TEST_NETWORK, "password": {"x": TEST_PASSWORD}}),
    ],
    ids=[
        "name-only",
        "password-only",
        "unknown-key",
        "key-twice",
        "empty-name",
        "name-too-long",
        "password-too-long",
        "escape",
        "number",
        "password-object",
        "name-object",
        "password-array",
        "password-object-with-key",
    ],
)
def test_tc_brd_23_a_wifi_body_that_breaks_a_rule_gets_one_error(
    host: HostBuild, tmp_path: Path, line: bytes
) -> None:
    """TC-BRD-23: a `wifi` body with one key, an unknown key, a key twice, an empty or too long name, a too
    long password, an escape, a number, or an object or an array where a string belongs gets one `error`;
    nothing is stored or joined, nothing echoed, and the board does not crash."""
    board = run_board(host, [network(True), boot(), serial(line + b"\n")], tmp_path)
    assert [reply["type"] for reply in board.replies("S")] == ["error"]
    assert board.storage() == {}
    assert board.joins() == []
    assert TEST_PASSWORD.encode() not in board.written("S")


def test_tc_brd_24_stored_details_join_in_the_background_at_power_up(
    host: HostBuild, standin: Path, tmp_path: Path
) -> None:
    """TC-BRD-24: with details in its storage the board starts joining at power-up without waiting: the serial
    port answers before the network let it in; once it did, the TCP server answers."""
    steps = [
        network(True),
        stored(TEST_NETWORK, TEST_PASSWORD),
        boot(),
        serial(joined([INFO_LINE, EMPTY_WIFI_LINE])),
        let_pass(JOIN_MS + 500),
        knock(),
        tcp(INFO_LINE + b"\n"),
    ]
    board = run_board(host, steps, tmp_path)
    expected_info = parsed(standin_replies(standin, INFO_LINE + b"\n"))
    assert board.replies("S") == [
        *expected_info,
        {"type": "wifi", "body": {"connected": False, "ip": None, "port": TCP_PORT}},
    ]
    assert board.replies("T") == expected_info
    assert board.joins() == [(TEST_NETWORK, TEST_PASSWORD)]
    assert board.let_pass_ms() == JOIN_MS + 500


def test_tc_brd_25_the_other_channels_bytes_in_the_middle_of_a_line_do_not_corrupt_it(
    host: HostBuild, standin: Path, tmp_path: Path
) -> None:
    """TC-BRD-25: the channel that began a line owns the one line buffer until its newline; a whole line from
    the other channel waits and is answered right after, both ways round."""
    expected = parsed(standin_replies(standin, joined([CONFIG_LINE, INFO_LINE])))
    half = len(CONFIG_LINE) // 2
    serial_first = [
        *ONLINE,
        serial(CONFIG_LINE[:half]),
        tcp(INFO_LINE + b"\n"),
        serial(CONFIG_LINE[half:] + b"\n"),
    ]
    board = run_board(host, serial_first, tmp_path)
    assert [channel for channel, _ in board.lines()] == ["S", "T"]
    assert parsed([line for _, line in board.lines()]) == expected
    tcp_first = [*ONLINE, tcp(CONFIG_LINE[:half]), serial(INFO_LINE + b"\n"), tcp(CONFIG_LINE[half:] + b"\n")]
    board = run_board(host, tcp_first, tmp_path)
    assert [channel for channel, _ in board.lines()] == ["T", "S"]
    assert parsed([line for _, line in board.lines()]) == expected


def test_tc_brd_26_a_client_that_leaves_in_a_line_frees_the_line_buffer(
    host: HostBuild, standin: Path, tmp_path: Path
) -> None:
    """TC-BRD-26: a TCP client that hangs up in the middle of a line does not block the serial port; a new
    client replaces the old one, whose half line is dropped and never glued to the new client's line."""
    expected_info = parsed(standin_replies(standin, INFO_LINE + b"\n"))
    gone = run_board(host, [*ONLINE, tcp(INFO_LINE[:10]), hang_up(), serial(INFO_LINE + b"\n")], tmp_path)
    assert gone.replies("S") == expected_info
    assert gone.written("T") == b""
    replaced = run_board(host, [*ONLINE, tcp(INFO_LINE[:10]), knock(), tcp(INFO_LINE + b"\n")], tmp_path)
    assert replaced.replies("T") == expected_info


def test_tc_brd_27_nothing_but_reply_lines_reaches_the_serial_port(host: HostBuild, tmp_path: Path) -> None:
    """TC-BRD-27: power-up and idle time write nothing; the chip's own log lines are switched off; over a
    session every byte on the serial port belongs to one reply line, one per line sent, each a JSON object."""
    quiet = run_board(host, [boot(), let_pass(5000)], tmp_path)
    assert quiet.written("S") == b""
    assert quiet.texts("G") == [LOG_LEVEL_NONE]
    lines = [INFO_LINE, b"not json", CONFIG_LINE, R1_LINE, BOARD_LINE, EMPTY_WIFI_LINE, b"", R2_LINE]
    board = run_board(host, [boot(), serial(joined(lines))], tmp_path)
    written = board.written("S")
    assert written.endswith(b"\n")
    replies = [json.loads(line) for line in written.split(b"\n")[:-1]]
    assert len(replies) == len(lines)
    assert all(set(reply) == {"type", "body"} for reply in replies)


def test_tc_brd_28_the_wrapper_keeps_its_memory_static_and_shared(host: HostBuild) -> None:
    """TC-BRD-28: decisions D18 and D78 in the source: one line reader and one reply buffer of
    LIMIT_REPLY_BYTES are static, the Allocator is the one block taken from the heap, once, in setup(), and
    nothing else comes from the heap; the host build checks the stack frames."""
    source = WRAPPER.read_text(encoding="utf-8")
    code = re.sub(r"//[^\n]*", " ", re.sub(r"/\*.*?\*/", " ", source, flags=re.DOTALL))
    code = re.sub(r'"(?:[^"\\\n]|\\.)*"', '""', code)
    assert HEAP_WORDS.findall(code) == []
    assert len(re.findall(r"^static Allocator \*\w+ = NULL;", code, flags=re.M)) == 1
    takes = re.findall(r"\bheap_caps_malloc\(sizeof\(Allocator\), MALLOC_CAP_8BIT\)", code)
    assert len(takes) == 1 and len(re.findall(r"\bheap_caps_\w+", code)) == 1
    setup = code[code.index("void setup()") : code.index("void loop()")]
    assert takes[0] in setup
    assert len(re.findall(r"^static LineReader \w+;", code, flags=re.M)) == 1
    assert len(re.findall(r"\bLineReader\b", code)) == 1
    assert len(re.findall(r"^static char \w+\[LIMIT_REPLY_BYTES\];", code, flags=re.M)) == 1
    assert "LIMIT_LINE_BYTES" not in code  # the line buffer is the core's own, not a second one
    if os.environ.get(c_build.SANITIZE_ENV) != "1":
        assert WRAPPER_FRAME_FLAG in host.flags


def test_tc_brd_29_platformio_builds_the_core_for_three_chip_families() -> None:
    """TC-BRD-29: platformio.ini has one environment per chip family (ESP32, ESP32-S3, ESP32-C3), builds the
    core's C files next to the wrapper with the core's headers, and keeps the PC's number flag (D17)."""
    text = PLATFORMIO_INI.read_text(encoding="utf-8")
    environments = re.findall(r"^\[env:(\w+)\]", text, flags=re.M)
    assert environments == ["esp32", "esp32s3", "esp32c3"]
    assert "+<../../core/*.c>" in text
    assert "-I../core" in text
    assert "-ffp-contract=off" in text
    assert re.search(r"^framework = arduino$", text, flags=re.M)


def test_tc_brd_90_the_chips_own_usb_port_is_a_second_cable(
    host: HostBuild, standin: Path, tmp_path: Path
) -> None:
    """TC-BRD-90: on an ESP32-S3 or ESP32-C3 the chip's own USB port (the only port of many small boards)
    answers like the serial port: the stand-in's replies, `wifi` accepted because it is a cable (D15), nothing
    written at power-up, and the serial port and TCP stay quiet."""
    quiet = run_board(host, [boot(), let_pass(5000)], tmp_path)
    assert quiet.written("U") == b""
    lines = [*CORE_LINES, EMPTY_WIFI_LINE]
    board = run_board(host, [boot(), usb(joined(lines))], tmp_path)
    expected = parsed(standin_replies(standin, joined(CORE_LINES)))
    not_joined = {"type": "wifi", "body": {"connected": False, "ip": None, "port": TCP_PORT}}
    assert board.replies("U") == [*expected, not_joined]
    assert board.written("S") + board.written("T") == b""
    details = run_board(
        host, [network(True), boot(), usb(wifi_line(TEST_NETWORK, TEST_PASSWORD) + b"\n")], tmp_path
    )
    assert details.storage() == {"ex3/name": TEST_NETWORK, "ex3/password": TEST_PASSWORD}
    assert details.replies("U") == [
        {"type": "wifi", "body": {"connected": True, "ip": BOARD_IP, "port": TCP_PORT}}
    ]
    assert TEST_PASSWORD.encode() not in details.written("U")


def test_tc_brd_91_the_s3_and_c3_images_serve_the_chips_own_usb_port() -> None:
    """TC-BRD-91: the ESP32-S3 and ESP32-C3 images build the driver of the chip's own USB port
    (ARDUINO_USB_MODE=1, which PlatformIO's C3 board leaves out) and keep Serial on the UART port
    (ARDUINO_USB_CDC_ON_BOOT stays off), so one image per family answers on either port (D17); each keeps
    the common flags. The classic ESP32 has no such port."""
    ini = platformio_ini()
    for environment in ("env:esp32s3", "env:esp32c3"):
        flags = ini[environment].get("build_flags", "").split()
        assert flags[0] == "${env.build_flags}"
        assert USB_PORT_FLAG in flags
        assert not any("ARDUINO_USB_CDC_ON_BOOT" in flag for flag in flags)
    assert "build_flags" not in ini["env:esp32"]


def test_tc_brd_92_the_s3_image_starts_on_a_4_mb_flash_chip() -> None:
    """TC-BRD-92: PlatformIO's ESP32-S3 board is the 8 MB DevKitC-1-N8; an image whose header says 8 MB does
    not start on the many 4 MB S3 boards. The S3 image is built for 4 MB with the default partition table,
    which starts on 4, 8 and 16 MB chips, as the ESP32 and ESP32-C3 images already are."""
    ini = platformio_ini()
    assert ini["env:esp32s3"]["board_upload.flash_size"] == "4MB"
    assert ini["env:esp32s3"]["board_build.partitions"] == "default.csv"


@pytest.mark.parametrize("first", list(SENDERS))
def test_tc_brd_93_a_half_line_that_goes_quiet_frees_the_line_buffer(
    host: HostBuild, standin: Path, tmp_path: Path, first: str
) -> None:
    """TC-BRD-93: a half line whose channel then sends nothing for 2 s (a PC that died in a line, noise at
    plug-in, a TCP client whose network dropped and whose socket stays half open) is dropped without a reply:
    the other channels are answered again, and the next line of the same channel is not glued to the half
    line. A pause shorter than 2 s keeps the line whole."""
    expected_info = parsed(standin_replies(standin, INFO_LINE + b"\n"))
    send = SENDERS[first]
    others = [channel for channel in SENDERS if channel != first]
    steps = [*ONLINE, send(INFO_LINE[:10]), let_pass(LINE_PAUSE_MS + PAUSE_MARGIN_MS)]
    steps += [SENDERS[channel](INFO_LINE + b"\n") for channel in others]
    steps.append(send(INFO_LINE + b"\n"))
    board = run_board(host, steps, tmp_path)
    for channel in SENDERS:
        assert board.replies(channel) == expected_info
    half = len(CONFIG_LINE) // 2
    slow = [
        *ONLINE,
        send(CONFIG_LINE[:half]),
        let_pass(LINE_PAUSE_MS - PAUSE_MARGIN_MS),
        send(CONFIG_LINE[half:] + b"\n"),
    ]
    kept = run_board(host, slow, tmp_path)
    assert [reply["type"] for reply in kept.replies(first)] == ["ack"]


def test_tc_brd_94_wifi_modem_sleep_is_off_before_any_tcp_reply(host: HostBuild, tmp_path: Path) -> None:
    """TC-BRD-94: the station's modem sleep, on by default in arduino-esp32 2.0.x, is off before any TCP
    reply, so a lock-step line never waits for the next beacon (up to about 100 ms each, the same kind of
    delay as Nagle's rule, D9): after a join at power-up and after a join by a `wifi` message. The fake board
    flags a TCP reply sent with modem sleep on."""
    at_power_up = run_board(host, [*ONLINE, tcp(INFO_LINE + b"\n")], tmp_path)
    assert [reply["type"] for reply in at_power_up.replies("T")] == ["info"]
    steps = [network(True), boot(), serial(wifi_line(TEST_NETWORK, TEST_PASSWORD) + b"\n"), knock()]
    by_message = run_board(host, [*steps, tcp(INFO_LINE + b"\n")], tmp_path)
    assert [reply["type"] for reply in by_message.replies("T")] == ["info"]


def test_tc_brd_95_new_wifi_details_while_joined_answer_for_the_new_network(
    host: HostBuild, tmp_path: Path
) -> None:
    """TC-BRD-95: new details while the board is joined to another network: the board leaves the old network
    and waits until the library has heard of it (which it hears a little later), so the reply is about the
    new network: its address when it lets the board in, connected false after 15 s when it does not; never
    the old network's address. The fake network gives each join the next address."""
    other = wifi_line(OTHER_NETWORK, OTHER_PASSWORD) + b"\n"
    moved = run_board(host, [*ONLINE, serial(other)], tmp_path)
    assert moved.replies("S") == [
        {"type": "wifi", "body": {"connected": True, "ip": SECOND_IP, "port": TCP_PORT}}
    ]
    assert moved.joins() == [(TEST_NETWORK, TEST_PASSWORD), (OTHER_NETWORK, OTHER_PASSWORD)]
    refused = run_board(host, [*ONLINE, network(False), serial(other)], tmp_path)
    assert refused.replies("S") == [
        {"type": "wifi", "body": {"connected": False, "ip": None, "port": TCP_PORT}}
    ]
    assert refused.let_pass_ms() >= JOIN_MS + WIFI_GIVE_UP_MS


def test_tc_brd_96_the_classic_esp32_build_has_no_usb_port_and_answers(
    host: HostBuild, classic_host: HostBuild, standin: Path, tmp_path: Path
) -> None:
    """TC-BRD-96: built as for the classic ESP32 (no ARDUINO_USB_MODE: the chip has no USB port of its own),
    the wrapper builds with every warning an error and answers on the serial port and over TCP, and only the
    S3 and C3 build was given the flag."""
    assert USB_PORT_FLAG in host.flags
    assert USB_PORT_FLAG not in classic_host.flags
    board = run_board(classic_host, [*ONLINE, serial(joined(CORE_LINES)), tcp(INFO_LINE + b"\n")], tmp_path)
    assert board.replies("S") == parsed(standin_replies(standin, joined(CORE_LINES)))
    assert [reply["type"] for reply in board.replies("T")] == ["info"]
