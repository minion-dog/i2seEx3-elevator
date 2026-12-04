"""Tests for the flash tool (tools/flash_board.py) and its double-click starter, without a board.

The port list, the runner of the flashing tool and the serial port are small fake objects handed to the
tool through its World; the images come from a temporary folder through a file:// address, or through a
small web server on 127.0.0.1 that answers 404 for a missing file, as the real site does. The board check
(the stored streams sent to the board, every reply compared with the PC's) runs against a fake board whose
core is the Python twin inside this process, with its floats spelt as the C core spells them; the PC's
own allocator is a second twin. Nothing here needs a board, the internet, a compiler or the flashing tool.
Run: python -m pytest tests/test_flash_board.py
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import http.server
import io
import json
import re
import threading
import time
import types
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from allocator.twin.protocol import TwinAllocator
from sim import link
from tools import c_build, flash_board, setup_env
from tools.flash_board import PortInfo, RunResult, WifiDetails, World

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
PASSWORD = "Sod-Sod_77!xyz"  # a made-up Wi-Fi password; the tests look for it everywhere it must not be
PYTHON = "/fake/python"  # the Python the tool would start the flashing tool with
CP2102 = PortInfo("COM5", 0x10C4, 0xEA60, "Silicon Labs CP210x USB to UART Bridge (COM5)")
CH340 = PortInfo("COM7", 0x1A86, 0x7523, "USB-SERIAL CH340 (COM7)")
BLUETOOTH = PortInfo("COM3", None, None, "Standard Serial over Bluetooth link (COM3)")
IMAGE = bytes(range(256)) * 40  # a made-up firmware image of 10,240 bytes

# What esptool 5.7.0 prints for chip-id, put together from its own format strings (esptool/__init__.py,
# cmds.py, loader.py and targets/*.py of the 5.7.0 source package). Not captured from a real board.
ESP32_TEXT = """esptool v5.7.0
Serial port COM5:
Connecting....
Detecting chip type... ESP32
Connected to ESP32 on COM5:
Chip type:          ESP32-D0WD-V3 (revision v3.1)
Features:           Wi-Fi, BT, Dual Core + LP Core, 240MHz, Vref calibration in eFuse, Coding Scheme None
Crystal frequency:  40MHz
MAC:                24:6f:28:aa:bb:cc

Stub flasher running.

Warning: ESP32 has no chip ID. Reading MAC address instead.
MAC:                24:6f:28:aa:bb:cc

Hard resetting via RTS pin...
"""
ESP32S3_TEXT = """esptool v5.7.0
Serial port COM6:
Connecting...
Detecting chip type... ESP32-S3
Connected to ESP32-S3 on COM6:
Chip type:          ESP32-S3 (QFN56) (revision v0.2)
Features:           Wi-Fi, BT 5 (LE), Dual Core + LP Core, 240MHz, Embedded PSRAM 8MB (AP_3v3)
Crystal frequency:  40MHz
USB mode:           USB-Serial/JTAG
MAC:                f4:12:fa:00:11:22

Stub flasher running.

Warning: ESP32-S3 has no chip ID. Reading MAC address instead.
MAC:                f4:12:fa:00:11:22

Hard resetting with a watchdog...
"""
ESP32C3_TEXT = """esptool v5.7.0
Serial port /dev/ttyACM0:
Connecting...
Detecting chip type... ESP32-C3
Connected to ESP32-C3 on /dev/ttyACM0:
Chip type:          ESP32-C3 (QFN32) (revision v0.4)
Features:           Wi-Fi, BT 5 (LE), Single Core, 160MHz, Embedded Flash 4MB (XMC)
Crystal frequency:  40MHz
USB mode:           USB-Serial/JTAG
MAC:                34:85:18:00:11:22

Stub flasher running.

Chip ID: 0x00000005

Hard resetting with a watchdog...
"""
# esptool 4.x said it in other words; the line the tool reads stayed the same.
ESP32_OLD_TEXT = """esptool.py v4.7.0
Serial port COM5
Connecting....
Detecting chip type... Unsupported detection protocol, switching and trying again...
Connecting....
Detecting chip type... ESP32
Chip is ESP32-D0WD-V3 (revision v3.1)
Hard resetting via RTS pin...
"""
# Real failure texts: the first two were captured on this build machine from esptool 5.7.0 (a missing
# port, and a pseudo terminal that never answers); the others are pyserial's texts on Windows and Linux.
MISSING_TEXT = """Serial port /dev/ttyNOPE:

ERROR: A fatal error occurred: Could not open /dev/ttyNOPE, the port is busy or doesn't exist.
([Errno 2] could not open port /dev/ttyNOPE: [Errno 2] No such file or directory: '/dev/ttyNOPE')

Hint: Check if the port is correct and ESP connected
"""
NO_ANSWER_TEXT = """Serial port /dev/pts/0:
Connecting.......
ERROR: A fatal error occurred: Failed to connect to Espressif device: No serial data received.
For troubleshooting steps visit: https://docs.espressif.com/projects/esptool/en/latest/troubleshooting.html
"""
BUSY_TEXT = """ERROR: A fatal error occurred: Could not open COM5, the port is busy or doesn't exist.
(could not open port 'COM5': PermissionError(13, 'Access is denied.', None, 5))

Hint: Check if the port is not used by another task
"""
PERMISSION_TEXT = """ERROR: A fatal error occurred: Could not open /dev/ttyUSB0, the port is busy or doesn't \
exist.
([Errno 13] could not open port /dev/ttyUSB0: [Errno 13] Permission denied: '/dev/ttyUSB0')

Hint: Try to add user into dialout or uucp group.
"""

BOARD_REPLY = (
    b'{"type":"board","body":{"chip":"ESP32-S3","free_heap":201234,"min_free_stack":5120,'
    b'"last_request_us":null,"worst_request_us":null,"lines":1}}\n'
)
INFO_REPLY = (
    b'{"type":"info","body":{"core":1,"build":"esp32","method":"nearest_elevator","limits":{},'
    b'"counters":{},"memory":{"allocator_bytes":51816,"free_heap":null,"min_free_stack":null},'
    b'"timing":{"last_request_us":null,"worst_request_us":null}}}\n'
)
WIFI_YES = b'{"type":"wifi","body":{"connected":true,"ip":"192.168.1.50","port":3333}}\n'
WIFI_NO = b'{"type":"wifi","body":{"connected":false,"ip":null,"port":3333}}\n'
START_UP_TEXT = (  # what a board prints while it starts: none of it is a reply
    b"ets Jun  8 2016 00:22:57\r\n",
    b"\r\n",
    b"rst:0x1 (POWERON_RESET),boot:0x13 (SPI_FAST_FLASH_BOOT)\r\n",
    b"\xff\xfe\x00 garbage at the wrong speed \x80\r\n",
    b"entry 0x400805e4\r\n",
    b"{half a line",
    b"[1, 2, 3]\n",
    b'{"no_type": 1}\n',
)
WIFI_REFUSED = (  # the firmware's own answer to details it cannot take (allocator/esp32/src/main.cpp)
    b'{"type":"error","body":{"message":"wifi takes a name of 1 to 32 bytes and a password of at most 64; '
    b'board takes {}"}}\n'
)
# Every package the board tools install, esptool's own requirements and theirs: each must be pinned.
BOARD_PACKAGES = (
    "esptool",
    "pyserial",
    "cffi",
    "click",
    "colorama",
    "cryptography",
    "esp-pylib",
    "intelhex",
    "markdown-it-py",
    "mdurl",
    "pycparser",
    "pygments",
    "pyyaml",
    "reedsolo",
    "rich",
    "rich-click",
    "typing-extensions",
    "websockets",
)
PIN = re.compile(r"([A-Za-z0-9._-]+)==([0-9][0-9A-Za-z.]*)")  # one exact version, no range, no marker
STREAMS = REPO_ROOT / "tests" / "vectors" / "streams"  # the stored sessions the board check sends
# a number in a reply line, outside any string: after a colon, comma or bracket, before a comma or bracket
NUMBER = re.compile(r"(?<=[:,\[])-?[0-9]+(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?(?=[,\]}])")
BOARD_ADDRESS = ("192.168.1.50", 3333)  # where the fake board listens once it joined Wi-Fi (WIFI_YES)


# ---------------------------------------------------------------------------
# HELPERS: fake parts of the world
# ---------------------------------------------------------------------------


class FakeBoard:
    """A fake board on a fake serial port: each line written to it gets the replies of its message type.

    replies: message type -> the reply lines the board sends for it.
    noise: lines waiting before any reply (the board's start-up text).
    deaf_writes: how many written lines are lost before the board listens (it is still starting).
    fail_on: a message type whose writing raises an error that holds the password (the worst case).
    core: answers every other line, as the allocator's core on the board does (board_core), or None:
    such lines get no reply. It also answers over Wi-Fi (connect).
    """

    def __init__(
        self,
        replies: dict[str, list[bytes]],
        noise: tuple[bytes, ...] = (),
        deaf_writes: int = 0,
        fail_on: str = "",
        core: Callable[[str], str | None] | None = None,
    ) -> None:
        self.replies = replies
        self.queue: list[bytes] = list(noise)
        self.deaf_writes = deaf_writes
        self.fail_on = fail_on
        self.core = core
        self.written: list[bytes] = []
        self.opened: list[tuple[str, int]] = []
        self.connected: list[tuple[str, int]] = []
        self.closed = 0

    def open(self, port: str, baud: int) -> FakeBoard:
        """Returns this board as an open link, and records the port and speed it was opened with."""
        self.opened.append((port, baud))
        return self

    def write(self, data: bytes) -> int:
        """Takes one line from the PC and queues the board's replies to it."""
        self.written.append(data)
        kind = json.loads(data.decode("utf-8"))["type"]
        if kind == self.fail_on:
            raise RuntimeError(f"the cable broke while sending {data.decode('utf-8')}")
        if self.deaf_writes > 0:
            self.deaf_writes -= 1
            return len(data)
        if kind in self.replies:
            self.queue.extend(self.replies[kind])
            return len(data)
        reply = self.core(data.decode("utf-8").removesuffix("\n")) if self.core is not None else None
        if reply is not None:
            self.queue.append(reply.encode("utf-8") + b"\n")
        return len(data)

    def readline(self) -> bytes:
        """Returns the next waiting line, or nothing (a read that timed out)."""
        if not self.queue:
            return b""
        return self.queue.pop(0)

    def close(self) -> None:
        """Counts the closes."""
        self.closed += 1

    def connect(self, host: str, port: int) -> link.CallableTransport:
        """Returns a link to the board's Wi-Fi server, with the same core, and records the address asked."""
        self.connected.append((host, port))
        if self.core is None:
            return link.CallableTransport(lambda line: None)
        return link.CallableTransport(self.core)


class FakeRunner:
    """A fake runner of the flashing tool: records each command and returns the next stored result."""

    def __init__(self, results: list[RunResult]) -> None:
        self.results = list(results)
        self.commands: list[list[str]] = []

    def __call__(self, command: list[str], timeout_s: float) -> RunResult:
        """Records the command and returns the next stored result."""
        self.commands.append(command)
        return self.results.pop(0)


def respell(found: re.Match[str]) -> str:
    """Returns a number of a reply as protocol.c writes it: a float with %.17g, ".0" added to a whole
    one; a whole number as it is. found: the number in the reply line."""
    text = found.group(0)
    if "." not in text and "e" not in text.lower():
        return text
    spelt = format(float(text), ".17g")
    if "." not in spelt and "e" not in spelt:
        spelt += ".0"
    return spelt


def board_core(changed: str = "", silent_at: str = "") -> Callable[[str], str | None]:
    """Returns the core of a fake board: a twin whose replies spell every float as the C core does and
    whose `info` names the build "esp32", as on the board.

    changed: a line whose reply names another elevator, E9. silent_at: a line that gets no reply.
    """
    twin = TwinAllocator()

    def answer(line: str) -> str | None:
        """Returns the board's reply to one line, or None for no reply. line: without its newline."""
        if line == silent_at:
            return None
        reply = NUMBER.sub(respell, twin.handle_line(line)).replace('"build":"twin"', '"build":"esp32"')
        if line == changed:
            parsed = json.loads(reply)
            parsed["body"]["elevator_id"] = "E9"
            reply = json.dumps(parsed, separators=(",", ":"))
        return reply

    return answer


def answering_board(wifi: bytes = WIFI_YES, core: Callable[[str], str | None] | None = None) -> FakeBoard:
    """Returns a fake board that answers `board`, `wifi` (connected, unless another reply is given) and,
    through its core, every other line. core: the core (board_core() when None)."""
    if core is None:
        core = board_core()
    return FakeBoard({"board": [BOARD_REPLY], "wifi": [wifi]}, START_UP_TEXT, core=core)


def twin_on_the_pc() -> tuple[Any, str]:
    """Returns the fake PC allocator of make_world: a twin inside this process, and its name."""
    transport = link.CallableTransport(TwinAllocator().handle_line)
    process = types.SimpleNamespace(transport=transport, close=lambda: None)
    return process, "the Python twin (test)"


def stored_lines(name: str = "") -> list[str]:
    """Returns the lines the board check sends: every stored stream's sent lines, streams in name order.

    name: only this stream's lines (for example "example.jsonl"); "" for all.
    """
    lines: list[str] = []
    for path in sorted(STREAMS.glob("*.jsonl")):
        if name in ("", path.name):
            for sent, _ in link.read_session(path):
                lines.append(sent)
    return lines


def report_text(tmp_path: Path) -> str:
    """Returns the board report the tool wrote at the root of the world rooted at tmp_path."""
    return (tmp_path / "board-report.txt").read_text(encoding="utf-8")


def make_site(folder: Path, image: bytes = IMAGE, listed: bytes = IMAGE, family: str = "esp32s3") -> str:
    """Writes a fake publishing site (manifest and one image) and returns its file:// address.

    folder: where the site goes. image: the bytes stored as the image file.
    listed: the bytes whose size and SHA-256 the manifest gives. family: the chip family listed.
    """
    folder.mkdir(parents=True, exist_ok=True)
    name = f"ex3-{family}.bin"
    entry = {"file": name, "sha256": hashlib.sha256(listed).hexdigest(), "bytes": len(listed)}
    manifest = {"source_commit": "0" * 40, "built": "2026-12-02", "images": {family: entry}}
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (folder / name).write_bytes(image)
    return folder.as_uri()


def make_world(
    tmp_path: Path,
    ports: list[PortInfo],
    runner: FakeRunner,
    board: FakeBoard,
    modules: tuple[str, ...] = ("serial", "esptool"),
) -> tuple[World, io.StringIO]:
    """Returns a World of fakes rooted in a temporary folder, and the screen it prints to.

    tmp_path: the temporary folder (the project root of this world). ports: the ports the PC lists.
    runner: the fake runner of the flashing tool. board: the fake board (on the cable and over Wi-Fi).
    modules: the packages installed. The PC's own allocator is a twin inside this process.
    """
    screen = io.StringIO()
    site = make_site(tmp_path / "site")
    world = World(
        root=tmp_path,
        python=PYTHON,
        env={"EX3_FIRMWARE_URL": site},
        screen=screen,
        list_ports=lambda: list(ports),
        run=runner,
        open_serial=board.open,
        has_module=lambda name: name in modules,
        sleep=lambda seconds: None,
        pc_allocator=twin_on_the_pc,
        open_tcp=board.connect,
    )
    return world, screen


def log_text(tmp_path: Path) -> str:
    """Returns the log file the tool wrote in the world rooted at tmp_path."""
    return (tmp_path / "out" / "flash-log.txt").read_text(encoding="utf-8")


def write_wifi_file(tmp_path: Path, text: str) -> None:
    """Writes wifi.local.txt next to the starters of the world rooted at tmp_path."""
    (tmp_path / "wifi.local.txt").write_bytes(text.encode("utf-8"))


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    """Serves the files of one folder as the real site does (404 for a missing file), printing nothing."""

    def log_message(self, format: str, *args: Any) -> None:
        """Prints nothing. format, args: the request's log line, dropped."""


@contextlib.contextmanager
def local_site(folder: Path) -> Iterator[str]:
    """Serves a folder over HTTP on 127.0.0.1 while the block runs, and yields its http:// address.

    folder: the folder to serve. The port is a free one the system picks.
    """
    server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), functools.partial(QuietHandler, directory=str(folder))
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# TESTS: which port
# ---------------------------------------------------------------------------


def test_tc_brd_30_one_board_among_other_ports_is_chosen() -> None:
    """TC-BRD-30: a known USB chip is chosen, a Bluetooth port ignored, a lone unknown USB chip tried."""
    choice = flash_board.choose_port([BLUETOOTH, CP2102], None)
    assert choice.port == "COM5"
    assert choice.code == flash_board.EXIT_OK
    unknown = PortInfo("/dev/ttyACM3", 0x2341, 0x0043, "USB serial")
    builtin = PortInfo("/dev/ttyS0", None, None, "ttyS0")
    assert flash_board.choose_port([builtin, unknown], None).port == "/dev/ttyACM3"


@pytest.mark.parametrize(
    ("vid", "pid"),
    [(0x303A, 0x1001), (0x10C4, 0xEA60), (0x1A86, 0x7523), (0x1A86, 0x55D4), (0x0403, 0x6001)],
    ids=["espressif", "cp210x", "ch340", "ch9102", "ftdi"],
)
def test_tc_brd_31_every_known_usb_chip_is_preferred(vid: int, pid: int) -> None:
    """TC-BRD-31: each known USB chip of ESP32 boards wins over an unknown USB serial device."""
    unknown = PortInfo("COM9", 0x2341, 0x0043, "Some other USB serial device")
    board = PortInfo("COM4", vid, pid, "board")
    assert flash_board.choose_port([unknown, board], None).port == "COM4"


def test_tc_brd_32_no_board_gives_the_advice_in_order(tmp_path: Path) -> None:
    """TC-BRD-32: no USB port: exit code 3, the four things to try in order; driver names only in the log."""
    choice = flash_board.choose_port([BLUETOOTH], None)
    assert choice.port is None
    assert choice.code == flash_board.EXIT_NO_BOARD == 3
    text = "\n".join(choice.lines)
    order = [text.index("data"), text.index("socket"), text.index("driver"), text.index("Close")]
    assert order == sorted(order)
    world, screen = make_world(tmp_path, [BLUETOOTH], FakeRunner([]), answering_board())
    assert flash_board.main([], world) == flash_board.EXIT_NO_BOARD
    assert screen.getvalue().startswith("No board was found")
    assert "CP210x" not in screen.getvalue() and "CH340" not in screen.getvalue()
    assert "CP210x" in log_text(tmp_path) and "CH340" in log_text(tmp_path)


def test_tc_brd_33_several_boards_are_listed_unless_one_is_named() -> None:
    """TC-BRD-33: two boards: exit code 4 and both listed; with --port the named one is used."""
    choice = flash_board.choose_port([CP2102, CH340], None)
    assert choice.code == flash_board.EXIT_SEVERAL == 4
    text = "\n".join(choice.lines)
    assert "COM5" in text and "COM7" in text and "Unplug" in text
    assert flash_board.choose_port([CP2102, CH340], "COM7").port == "COM7"


# ---------------------------------------------------------------------------
# TESTS: which chip
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "family", "name"),
    [
        (ESP32_TEXT, "esp32", "ESP32"),
        (ESP32S3_TEXT, "esp32s3", "ESP32-S3"),
        (ESP32C3_TEXT, "esp32c3", "ESP32-C3"),
        (ESP32_OLD_TEXT, "esp32", "ESP32"),
    ],
    ids=["esp32", "esp32s3", "esp32c3", "esp32-old-tool"],
)
def test_tc_brd_34_the_three_families_are_read_from_the_tool_text(text: str, family: str, name: str) -> None:
    """TC-BRD-34: the chip family is read from the flashing tool's own words for each family."""
    assert flash_board.chip_family(text) == (family, name)


@pytest.mark.parametrize("name", ["ESP32-S2", "ESP32-C6", "ESP8266", "ESP32-S31", "ESP32-C61", "ESP32-H2"])
def test_tc_brd_35_other_chips_are_named_and_have_no_image(name: str) -> None:
    """TC-BRD-35: any other chip is reported by its name; ESP32-S31 is not mistaken for ESP32-S3."""
    text = f"Detecting chip type... {name}\nConnected to {name} on COM5:\nChip type:          {name}\n"
    assert flash_board.chip_family(text) == (None, name)
    assert flash_board.chip_family("no chip named here\n") == (None, "")


def test_tc_brd_36_an_unsupported_chip_ends_with_exit_code_5(tmp_path: Path) -> None:
    """TC-BRD-36: a board with an ESP32-C6: its name, "there is no image for this chip yet", code 5."""
    text = "Detecting chip type... ESP32-C6\nConnected to ESP32-C6 on COM5:\n"
    runner = FakeRunner([RunResult(0, text)])
    world, screen = make_world(tmp_path, [CP2102], runner, answering_board())
    assert flash_board.main([], world) == flash_board.EXIT_NO_IMAGE == 5
    assert "ESP32-C6" in screen.getvalue()
    assert "there is no image for this chip yet" in screen.getvalue()
    assert len(runner.commands) == 1


# ---------------------------------------------------------------------------
# TESTS: the image
# ---------------------------------------------------------------------------


def test_tc_brd_37_the_image_is_downloaded_and_checked(tmp_path: Path) -> None:
    """TC-BRD-37: manifest and image through a file:// address: the image is stored in the image folder."""
    site = make_site(tmp_path / "site")
    path = flash_board.fetch_image("esp32s3", site, tmp_path / "firmware")
    assert path == tmp_path / "firmware" / "ex3-esp32s3.bin"
    assert path.read_bytes() == IMAGE


def test_tc_brd_38_a_tampered_image_is_refused(tmp_path: Path) -> None:
    """TC-BRD-38: an image of the right size but other bytes: exit code 6, and nothing is stored."""
    tampered = bytearray(IMAGE)
    tampered[100] ^= 0xFF
    site = make_site(tmp_path / "site", image=bytes(tampered))
    with pytest.raises(flash_board.FlashError) as caught:
        flash_board.fetch_image("esp32s3", site, tmp_path / "firmware")
    assert caught.value.code == flash_board.EXIT_DOWNLOAD == 6
    assert not (tmp_path / "firmware" / "ex3-esp32s3.bin").exists()


def test_tc_brd_39_a_truncated_image_is_refused(tmp_path: Path) -> None:
    """TC-BRD-39: an image shorter than the manifest says: exit code 6."""
    site = make_site(tmp_path / "site", image=IMAGE[:-1])
    with pytest.raises(flash_board.FlashError) as caught:
        flash_board.fetch_image("esp32s3", site, tmp_path / "firmware")
    assert caught.value.code == flash_board.EXIT_DOWNLOAD


def test_tc_brd_40_a_bad_manifest_is_refused(tmp_path: Path) -> None:
    """TC-BRD-40: no entry for the chip: code 5; broken JSON or a file name with a path: code 6."""
    site = make_site(tmp_path / "site", family="esp32c3")
    with pytest.raises(flash_board.FlashError) as caught:
        flash_board.fetch_image("esp32s3", site, tmp_path / "firmware")
    assert caught.value.code == flash_board.EXIT_NO_IMAGE
    (tmp_path / "site" / "manifest.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(flash_board.FlashError) as caught:
        flash_board.fetch_image("esp32c3", site, tmp_path / "firmware")
    assert caught.value.code == flash_board.EXIT_DOWNLOAD
    entry = {"file": "../evil.bin", "sha256": "0" * 64, "bytes": 1}
    manifest = {"images": {"esp32c3": entry}}
    (tmp_path / "site" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(flash_board.FlashError) as caught:
        flash_board.fetch_image("esp32c3", site, tmp_path / "firmware")
    assert caught.value.code == flash_board.EXIT_DOWNLOAD
    assert not (tmp_path / "evil.bin").exists()


def test_tc_brd_41_no_network_is_said_in_plain_words(tmp_path: Path) -> None:
    """TC-BRD-41: a site that cannot be reached: exit code 6 and a plain line about the internet."""
    for base in ((tmp_path / "nowhere").as_uri(), "http://127.0.0.1:9"):
        with pytest.raises(flash_board.FlashError) as caught:
            flash_board.fetch_image("esp32", base, tmp_path / "firmware")
        assert caught.value.code == flash_board.EXIT_DOWNLOAD
        assert "internet" in "\n".join(caught.value.lines)


def test_tc_brd_60_images_not_published_yet_are_not_called_no_internet(tmp_path: Path) -> None:
    """TC-BRD-60: the site answers 404 (nothing published yet): code 6, "not ... yet", no "internet?"."""
    (tmp_path / "empty").mkdir()
    with local_site(tmp_path / "empty") as site:
        with pytest.raises(flash_board.FlashError) as caught:
            flash_board.fetch_image("esp32", site, tmp_path / "firmware")
    assert caught.value.code == flash_board.EXIT_DOWNLOAD
    text = "\n".join(caught.value.lines)
    assert "not on the project's page yet" in text
    assert "internet?" not in text
    make_site(tmp_path / "site")
    with local_site(tmp_path / "site") as site:  # a published site over HTTP: the image comes through
        path = flash_board.fetch_image("esp32s3", site, tmp_path / "firmware")
    assert path.read_bytes() == IMAGE


def test_tc_brd_61_a_dry_run_reads_the_list_of_ready_programs(tmp_path: Path) -> None:
    """TC-BRD-61: --dry-run reads manifest.json: not published: code 6; published: its chips, no address."""
    (tmp_path / "empty").mkdir()
    runner = FakeRunner([])
    board = answering_board()
    world, screen = make_world(tmp_path, [CP2102], runner, board)
    with local_site(tmp_path / "empty") as site:
        world.env = {"EX3_FIRMWARE_URL": site}
        assert flash_board.main(["--dry-run", "--port", "COM99"], world) == flash_board.EXIT_DOWNLOAD
    assert "not on the project's page yet" in screen.getvalue()
    world, screen = make_world(tmp_path, [CP2102], runner, board)
    assert flash_board.main(["--dry-run", "--port", "COM99"], world) == flash_board.EXIT_OK
    assert "ESP32-S3" in screen.getvalue()
    assert "project's page" in screen.getvalue()
    assert "://" not in screen.getvalue() and "github" not in screen.getvalue().lower()
    assert runner.commands == [] and board.opened == []


def test_tc_brd_62_the_list_ci_writes_is_the_list_the_tool_reads(tmp_path: Path) -> None:
    """TC-BRD-62: --write-manifest (CI's publishing step) lists the three images; each is then fetched."""
    site = tmp_path / "site"
    site.mkdir()
    families = ("esp32", "esp32s3", "esp32c3")
    for number, family in enumerate(families):
        (site / f"ex3-{family}.bin").write_bytes(IMAGE + bytes([number]))
    assert flash_board.main(["--write-manifest", str(site)]) == flash_board.EXIT_OK
    for number, family in enumerate(families):
        path = flash_board.fetch_image(family, site.as_uri(), tmp_path / "got")
        assert path.read_bytes() == IMAGE + bytes([number])
    (tmp_path / "half").mkdir()
    (tmp_path / "half" / "ex3-esp32.bin").write_bytes(IMAGE)
    with pytest.raises(OSError):  # CI fails loudly rather than publish a list without a family
        flash_board.write_manifest(tmp_path / "half")


# ---------------------------------------------------------------------------
# TESTS: writing
# ---------------------------------------------------------------------------


def test_tc_brd_42_the_exact_command_lines(tmp_path: Path) -> None:
    """TC-BRD-42: the chip is read and the image written with these exact command lines."""
    runner = FakeRunner([RunResult(0, ESP32S3_TEXT), RunResult(0, "Hash of data verified.\n")])
    world, _ = make_world(tmp_path, [CP2102], runner, answering_board())
    assert flash_board.main([], world) == flash_board.EXIT_OK
    image = str(tmp_path / "build" / "firmware" / "ex3-esp32s3.bin")
    assert runner.commands == [
        [PYTHON, "-m", "esptool", "--port", "COM5", "--no-stub", "--after", "no-reset", "chip-id"],
        [PYTHON, "-m", "esptool", "--chip", "esp32s3", "--port", "COM5", "--baud", "460800"]
        + ["--before", "no-reset", "write-flash", "0x0", image],
    ]


def test_tc_brd_43_a_failed_write_is_tried_once_more_slower(tmp_path: Path) -> None:
    """TC-BRD-43: the write without a reset fails, and so does the one after a reset; the slow one at 115200
    works: exit code 0. Only the first write leaves out the reset: the chip reading left the board in its
    loader (D79)."""
    tries = [RunResult(2, NO_ANSWER_TEXT), RunResult(2, NO_ANSWER_TEXT), RunResult(0, "ok\n")]
    runner = FakeRunner([RunResult(0, ESP32_TEXT), *tries])
    world, _ = make_world(tmp_path, [CP2102], runner, answering_board())
    world.env = {"EX3_FIRMWARE_URL": make_site(tmp_path / "site32", family="esp32")}
    assert flash_board.main([], world) == flash_board.EXIT_OK
    speeds = [command[command.index("--baud") + 1] for command in runner.commands[1:]]
    assert speeds == ["460800", "460800", "115200"]
    assert ["no-reset" in command for command in runner.commands[1:]] == [True, False, False]


@pytest.mark.parametrize(
    ("text", "kind", "words"),
    [
        (NO_ANSWER_TEXT, "connect", "BOOT"),
        (BUSY_TEXT, "busy", "Close"),
        (PERMISSION_TEXT, "permission", "may not open"),
        (MISSING_TEXT, "other", "plug it in again"),
        ("Timed out: the flashing tool did not finish in time", "connect", "BOOT"),
        ("something nobody expected", "other", "Unplug"),
    ],
    ids=["no-answer", "busy", "permission", "missing", "timeout", "other"],
)
def test_tc_brd_44_each_kind_of_failure_gets_its_advice(text: str, kind: str, words: str) -> None:
    """TC-BRD-44: the failure is sorted by the flashing tool's text, and each kind has its advice."""
    assert flash_board.failure_kind(text) == kind
    assert words in " ".join(flash_board.advice(kind, "win32"))


def test_tc_brd_63_the_advice_fits_the_pc_and_says_when_to_let_go(tmp_path: Path) -> None:
    """TC-BRD-63: Linux advice only on Linux; BOOT is held only while the chip is read, and let go when
    the chip type appears (the board then stays in its loader for the write, D79); the line it names is
    shown; exit 8 says press EN."""
    assert "dialout" in " ".join(flash_board.advice("permission", "linux"))
    for kind in ("connect", "busy", "permission", "other"):
        words = " ".join(flash_board.advice(kind, "win32"))
        assert "dialout" not in words and "sudo" not in words and "Linux" not in words
    connect = " ".join(flash_board.advice("connect", "win32"))
    assert "BOOT" in connect and "let go" in connect.lower()
    assert "'Reading the board's chip type ...'" in connect
    runner = FakeRunner([RunResult(0, ESP32S3_TEXT), RunResult(0, "ok\n")])
    world, screen = make_world(tmp_path, [CP2102], runner, FakeBoard({}, START_UP_TEXT))
    assert flash_board.main([], world) == flash_board.EXIT_NO_ANSWER
    text = screen.getvalue()
    assert any(line.startswith("Reading the board's chip type ...") for line in text.splitlines())
    assert -1 < text.index("EN (or RST)") < text.index("unplug")
    runner = FakeRunner([RunResult(2, PERMISSION_TEXT)])
    world, screen = make_world(tmp_path, [CP2102], runner, answering_board())
    world.platform = "win32"
    assert flash_board.main([], world) == flash_board.EXIT_NO_READ
    assert "dialout" not in screen.getvalue()


def test_tc_brd_45_writing_that_fails_twice_ends_with_exit_code_7(tmp_path: Path) -> None:
    """TC-BRD-45: every write fails: exit code 7, the advice on screen, the tool's own words in the log."""
    busy = [RunResult(2, BUSY_TEXT)] * len(flash_board.WRITE_TRIES)
    runner = FakeRunner([RunResult(0, ESP32S3_TEXT), *busy])
    board = answering_board()
    world, screen = make_world(tmp_path, [CP2102], runner, board)
    assert flash_board.main([], world) == flash_board.EXIT_WRITE == 7
    assert "Close" in screen.getvalue()
    assert "esptool" not in screen.getvalue()
    assert "Access is denied" in log_text(tmp_path)
    assert "flash-log.txt" in screen.getvalue().splitlines()[-1]
    assert board.opened == []


def test_tc_brd_46_a_board_that_cannot_be_read_ends_with_exit_code_9(tmp_path: Path) -> None:
    """TC-BRD-46: the chip cannot be read (no answer): exit code 9, the BOOT advice, "nothing was written"."""
    runner = FakeRunner([RunResult(2, NO_ANSWER_TEXT)])
    world, screen = make_world(tmp_path, [CP2102], runner, answering_board())
    assert flash_board.main([], world) == flash_board.EXIT_NO_READ == 9
    assert "BOOT" in screen.getvalue()
    assert "Traceback" not in screen.getvalue()
    verdict = screen.getvalue().splitlines()[-1]
    assert "nothing was written" in verdict
    assert "writing to the board failed" not in verdict


# ---------------------------------------------------------------------------
# TESTS: the board answers
# ---------------------------------------------------------------------------


def test_tc_brd_47_the_start_up_text_is_skipped() -> None:
    """TC-BRD-47: start-up text, bytes at the wrong speed and lines that are not replies are skipped."""
    board = answering_board()
    record = flash_board.check_board("COM5", board.open, lambda seconds: None)
    assert record == flash_board.BoardRecord(chip="ESP32-S3", free_heap=201234, core=1, build="esp32")
    assert board.opened == [("COM5", flash_board.BOARD_BAUD)]
    assert [json.loads(line)["type"] for line in board.written] == ["board", "info"]
    assert all(line.endswith(b"\n") for line in board.written)
    assert board.closed == 1
    assert flash_board.check_board.__defaults__ == (flash_board.open_serial, time.sleep)  # check_board(port)


def test_tc_brd_48_a_board_still_starting_is_asked_again() -> None:
    """TC-BRD-48: a line lost while the board starts, or a stale error reply, makes the tool ask again."""
    board = FakeBoard({"board": [BOARD_REPLY], "info": [INFO_REPLY]}, deaf_writes=1)
    record = flash_board.check_board("COM5", board.open, lambda seconds: None)
    assert record is not None
    assert record.core == 1
    assert [json.loads(line)["type"] for line in board.written] == ["board", "board", "info"]
    stale = b'{"type":"error","body":{"message":"the line is not JSON"}}\n'
    board = FakeBoard({"board": [BOARD_REPLY], "info": [INFO_REPLY]}, START_UP_TEXT + (stale,))
    record = flash_board.check_board("COM5", board.open, lambda seconds: None)
    assert record is not None
    assert record.chip == "ESP32-S3"
    old_firmware = FakeBoard({"board": [stale], "info": [INFO_REPLY]})
    record = flash_board.check_board("COM5", old_firmware.open, lambda seconds: None)
    assert record == flash_board.BoardRecord(chip=None, free_heap=None, core=1, build="esp32")


def test_tc_brd_49_a_silent_board_gives_no_record_and_exit_code_8(tmp_path: Path) -> None:
    """TC-BRD-49: written, but the board never answers: no record, and the run ends with exit code 8."""
    silent = FakeBoard({}, START_UP_TEXT)
    assert flash_board.check_board("COM5", silent.open, lambda seconds: None) is None
    runner = FakeRunner([RunResult(0, ESP32S3_TEXT), RunResult(0, "ok\n")])
    world, screen = make_world(tmp_path, [CP2102], runner, FakeBoard({}, START_UP_TEXT))
    assert flash_board.main([], world) == flash_board.EXIT_NO_ANSWER == 8
    assert "Traceback" not in screen.getvalue()


def test_tc_brd_50_the_whole_run_shows_the_board_and_ends_with_exit_code_0(tmp_path: Path) -> None:
    """TC-BRD-50: everything works: chip, free memory and core version on one line each, then the verdict."""
    runner = FakeRunner([RunResult(0, ESP32S3_TEXT), RunResult(0, "ok\n")])
    world, screen = make_world(tmp_path, [BLUETOOTH, CP2102], runner, answering_board())
    assert flash_board.main([], world) == flash_board.EXIT_OK == 0
    lines = screen.getvalue().splitlines()
    assert any("ESP32-S3" in line and line.startswith("Chip") for line in lines)
    assert any("201234" in line for line in lines)
    assert any(line.startswith("Core version") and "1" in line for line in lines)
    assert lines[-1].startswith("DONE")
    assert (tmp_path / "out" / "flash-log.txt").exists()


def test_tc_brd_51_missing_packages_end_with_exit_code_2(tmp_path: Path) -> None:
    """TC-BRD-51: without the flashing tool (it brings the serial package): a line about Setup, code 2."""
    runner = FakeRunner([])
    world, screen = make_world(tmp_path, [CP2102], runner, answering_board(), modules=("serial",))
    assert flash_board.main([], world) == flash_board.EXIT_SETUP == 2
    assert "Setup.bat" in screen.getvalue()
    assert "esptool" not in screen.getvalue()
    assert runner.commands == []


# ---------------------------------------------------------------------------
# TESTS: Wi-Fi and the password
# ---------------------------------------------------------------------------


def test_tc_brd_52_the_wifi_file_is_read_carefully(tmp_path: Path) -> None:
    """TC-BRD-52: missing, one line, a byte-order mark, a non-ASCII name; spaces are part of the values."""
    path = tmp_path / "wifi.local.txt"
    details, problem = flash_board.read_wifi_file(path)
    assert details is None and "wifi.local.txt" in problem
    path.write_text("HomeNet\n", encoding="utf-8")
    details, problem = flash_board.read_wifi_file(path)
    assert details is None and "line 2" in problem
    path.write_bytes(f"﻿HomeNet\r\n{PASSWORD}\r\n\r\n".encode())
    assert flash_board.read_wifi_file(path) == (WifiDetails("HomeNet", PASSWORD), "")
    path.write_bytes(f" Home Net \n  {PASSWORD} \n".encode())  # a WPA password may hold spaces anywhere
    assert flash_board.read_wifi_file(path) == (WifiDetails(" Home Net ", f"  {PASSWORD} "), "")
    path.write_text(f"הרשת של נועם\n{PASSWORD}\n", encoding="utf-8")
    assert flash_board.read_wifi_file(path) == (WifiDetails("הרשת של נועם", PASSWORD), "")
    for good in ("x" * 8, "x" * 64, "סיסמה-טובה"):  # 8 and 64 bytes are the edges; Hebrew letters count 2
        path.write_text(f"HomeNet\n{good}\n", encoding="utf-8")
        assert flash_board.read_wifi_file(path) == (WifiDetails("HomeNet", good), "")


@pytest.mark.parametrize(
    ("name", "password", "rule"),
    [
        ("HomeNet", 'Sod"Sod_77', 'a "'),
        ("HomeNet", "Sod\\Sod_77", "a \\"),
        ("HomeNet", "Sod\tSod_77", "a tab"),
        ("HomeNet", "x" * 65, "8 to 64 bytes"),
        ("HomeNet", "Sod_77!", "8 to 64 bytes"),
        ('Home"Net', PASSWORD, "network name"),
    ],
    ids=["quote", "backslash", "tab", "65-bytes", "7-bytes", "quote-in-name"],
)
def test_tc_brd_64_details_the_board_would_refuse_are_never_sent(
    tmp_path: Path, name: str, password: str, rule: str
) -> None:
    """TC-BRD-64: what the board refuses (rule V7, WPA lengths): one plain line naming the rule, never the
    password, and nothing is sent; the run still ends with exit code 0."""
    write_wifi_file(tmp_path, f"{name}\n{password}\n")
    details, problem = flash_board.read_wifi_file(tmp_path / "wifi.local.txt")
    assert details is None
    assert rule in problem
    assert password not in problem
    runner = FakeRunner([RunResult(0, ESP32S3_TEXT), RunResult(0, "ok\n")])
    board = answering_board()
    world, screen = make_world(tmp_path, [CP2102], runner, board)
    assert flash_board.main([], world) == flash_board.EXIT_OK
    assert "wifi" not in [json.loads(line)["type"] for line in board.written]
    assert rule in screen.getvalue()
    assert password not in screen.getvalue() + log_text(tmp_path)


def test_tc_brd_65_details_the_board_refuses_are_called_refused(tmp_path: Path) -> None:
    """TC-BRD-65: the board answers `error` to the Wi-Fi details: it "refused" them; no word on 2.4 GHz."""
    write_wifi_file(tmp_path, f"HomeNet\n{PASSWORD}\n")
    runner = FakeRunner([RunResult(0, ESP32S3_TEXT), RunResult(0, "ok\n")])
    board = answering_board(WIFI_REFUSED)
    world, screen = make_world(tmp_path, [CP2102], runner, board)
    assert flash_board.main([], world) == flash_board.EXIT_OK
    assert "refused" in screen.getvalue()
    assert "2.4 GHz" not in screen.getvalue()
    assert not (tmp_path / "board.local.txt").exists()
    assert PASSWORD not in screen.getvalue() + log_text(tmp_path)


def test_tc_brd_53_a_broken_wifi_file_never_shows_the_password(tmp_path: Path) -> None:
    """TC-BRD-53: a file that is not UTF-8, or a name that is too long: a problem line without the secret."""
    path = tmp_path / "wifi.local.txt"
    path.write_bytes(b"HomeNet\n" + PASSWORD.encode("ascii") + b"\xff\xfe\n")
    details, problem = flash_board.read_wifi_file(path)
    assert details is None and problem and PASSWORD not in problem
    path.write_text("N" * 33 + f"\n{PASSWORD}\n", encoding="utf-8")
    details, problem = flash_board.read_wifi_file(path)
    assert details is None and problem and PASSWORD not in problem


def test_tc_brd_54_wifi_connects_and_the_address_is_kept(tmp_path: Path) -> None:
    """TC-BRD-54: the board connects: the address is shown and kept; the password is nowhere."""
    write_wifi_file(tmp_path, f"הרשת של נועם\n{PASSWORD}\n")
    runner = FakeRunner([RunResult(0, ESP32S3_TEXT), RunResult(0, "ok\n")])
    board = answering_board()
    world, screen = make_world(tmp_path, [CP2102], runner, board)
    assert flash_board.main([], world) == flash_board.EXIT_OK
    assert "connected, address 192.168.1.50 port 3333" in screen.getvalue()
    assert (tmp_path / "board.local.txt").read_text(encoding="utf-8") == "tcp://192.168.1.50:3333\n"
    sent = [json.loads(line) for line in board.written if json.loads(line)["type"] == "wifi"]
    assert sent == [{"type": "wifi", "body": {"name": "הרשת של נועם", "password": PASSWORD}}]
    assert PASSWORD not in screen.getvalue()
    assert PASSWORD not in log_text(tmp_path)
    assert PASSWORD not in (tmp_path / "board.local.txt").read_text(encoding="utf-8")


def test_tc_brd_55_wifi_that_does_not_connect_says_so(tmp_path: Path) -> None:
    """TC-BRD-55: the board cannot join the network: "not connected", no address file, still exit code 0."""
    write_wifi_file(tmp_path, f"HomeNet\n{PASSWORD}\n")
    runner = FakeRunner([RunResult(0, ESP32S3_TEXT), RunResult(0, "ok\n")])
    board = answering_board(WIFI_NO)
    world, screen = make_world(tmp_path, [CP2102], runner, board)
    assert flash_board.main([], world) == flash_board.EXIT_OK
    assert "not connected" in screen.getvalue()
    assert not (tmp_path / "board.local.txt").exists()
    assert PASSWORD not in screen.getvalue() + log_text(tmp_path)


def test_tc_brd_56_an_error_that_holds_the_password_is_filtered(tmp_path: Path) -> None:
    """TC-BRD-56: an unexpected error whose text holds the password: no traceback, the secret is filtered."""
    write_wifi_file(tmp_path, f"HomeNet\n{PASSWORD}\n")
    runner = FakeRunner([RunResult(0, ESP32S3_TEXT), RunResult(0, "ok\n")])
    board = FakeBoard({"board": [BOARD_REPLY], "info": [INFO_REPLY]}, fail_on="wifi")
    world, screen = make_world(tmp_path, [CP2102], runner, board)
    assert flash_board.main([], world) == flash_board.EXIT_UNEXPECTED
    assert "Traceback" not in screen.getvalue()
    assert PASSWORD not in screen.getvalue()
    log = log_text(tmp_path)
    assert "the cable broke" in log
    assert PASSWORD not in log
    assert flash_board.redact(f"a {PASSWORD} b", [PASSWORD, ""]) == "a ***** b"


# ---------------------------------------------------------------------------
# TESTS: the board check and board-report.txt (sheet item 11, D35)
# ---------------------------------------------------------------------------


def test_tc_brd_67_a_board_that_answers_as_the_pc_gets_a_report_that_says_yes(tmp_path: Path) -> None:
    """TC-BRD-67: after writing, every stored line goes to the board over the cable and each reply is
    compared with the PC's own allocator (floats spelt as the C core spells them count as equal): exit
    code 0, and board-report.txt at the root names the date, the chip, the image's SHA-256, the core
    version, the lines sent, "answers equal: yes", the worst and the mean reply time, and no Wi-Fi."""
    runner = FakeRunner([RunResult(0, ESP32S3_TEXT), RunResult(0, "ok\n")])
    board = answering_board()
    world, screen = make_world(tmp_path, [CP2102], runner, board)
    assert flash_board.main([], world) == flash_board.EXIT_OK
    lines = stored_lines()
    report = report_text(tmp_path)
    assert re.search(r"^Date: \d{4}-\d\d-\d\d \d\d:\d\d$", report, re.M)
    assert "Chip: ESP32-S3 (free memory 201234 bytes)" in report
    assert "Core version: 1 (build esp32)" in report
    assert f"Firmware image SHA-256: {hashlib.sha256(IMAGE).hexdigest()}" in report
    channel = rf"^USB cable: lines sent {len(lines)} of {len(lines)}; answers equal: yes; "
    assert re.search(channel + r"worst reply \d+\.\d ms \(limit 1000 ms\), mean \d+\.\d ms$", report, re.M)
    assert "Wi-Fi joined: no" in report and "TCP" not in report
    written = [line.decode("utf-8").removesuffix("\n") for line in board.written]
    assert written[-len(lines) :] == lines
    verdict = screen.getvalue().splitlines()[-1]
    assert verdict.startswith("DONE") and "board-report.txt" in verdict
    twin = TwinAllocator()
    core = board_core()
    respelt = [line for line in lines if twin.handle_line(line) != core(line) and '"info"' not in line]
    assert len(respelt) > 0  # the fake board's floats really are spelt otherwise, and still count as equal


def test_tc_brd_68_a_board_that_answers_one_line_otherwise_gets_no(tmp_path: Path) -> None:
    """TC-BRD-68: one reply names another elevator: exit code 10, "answers equal: no" with that line and
    the difference, and the verdict says NOT DONE; a board that stops answering: "no answer" to the line."""
    example = stored_lines("example.jsonl")
    index = [json.loads(line)["type"] for line in example].index("request")
    runner = FakeRunner([RunResult(0, ESP32S3_TEXT), RunResult(0, "ok\n")])
    world, screen = make_world(tmp_path, [CP2102], runner, answering_board(core=board_core(example[index])))
    assert flash_board.main([], world) == flash_board.EXIT_DIFFERENT == 10
    report = report_text(tmp_path)
    total = len(stored_lines())
    assert f"lines sent {total} of {total}; answers equal: no (first difference at line {index + 1}" in report
    assert f"line {index + 1} of example.jsonl: .body.elevator_id:" in report and "'E9'" in report
    verdict = screen.getvalue().splitlines()[-1]
    assert verdict.startswith("NOT DONE") and "board-report.txt" in verdict
    runner = FakeRunner([RunResult(0, ESP32S3_TEXT), RunResult(0, "ok\n")])
    board = answering_board(core=board_core(silent_at=example[index]))
    world, screen = make_world(tmp_path, [CP2102], runner, board)
    assert flash_board.main([], world) == flash_board.EXIT_DIFFERENT
    silent = f"no answer to line {index + 1} of example.jsonl"
    assert f"lines sent {index + 1} of {total}; answers equal: no ({silent})" in report_text(tmp_path)


def test_tc_brd_73_a_reply_of_a_second_or_more_fails_the_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TC-BRD-73: PLAN M4 asks every answer within 1 second: a board whose worst reply reaches the limit
    (here the limit is set to 0 s) gets exit code 10 and NOT DONE, although every answer is equal."""
    monkeypatch.setattr(flash_board, "REPLY_LIMIT_S", 0.0)
    runner = FakeRunner([RunResult(0, ESP32S3_TEXT), RunResult(0, "ok\n")])
    world, screen = make_world(tmp_path, [CP2102], runner, answering_board())
    assert flash_board.main([], world) == flash_board.EXIT_DIFFERENT
    report = report_text(tmp_path)
    assert "answers equal: yes" in report and "(limit 0 ms)" in report
    assert screen.getvalue().splitlines()[-1].startswith("NOT DONE")


def test_tc_brd_69_no_board_or_a_silent_board_writes_no_report(tmp_path: Path) -> None:
    """TC-BRD-69: no board (also with --check-only), or a board that never answers after writing: no
    board-report.txt is written, so sheet item 11 stays OPEN."""
    world, _ = make_world(tmp_path, [BLUETOOTH], FakeRunner([]), answering_board())
    assert flash_board.main([], world) == flash_board.EXIT_NO_BOARD
    assert flash_board.main(["--check-only"], world) == flash_board.EXIT_NO_BOARD
    runner = FakeRunner([RunResult(0, ESP32S3_TEXT), RunResult(0, "ok\n")])
    world, _ = make_world(tmp_path, [CP2102], runner, FakeBoard({}, START_UP_TEXT))
    assert flash_board.main([], world) == flash_board.EXIT_NO_ANSWER
    assert not (tmp_path / "board-report.txt").exists()


def test_tc_brd_70_over_wifi_the_streams_go_again_and_the_password_is_nowhere(tmp_path: Path) -> None:
    """TC-BRD-70: Wi-Fi joined: the stored lines go to the board's TCP port 3333 too, and the report says
    "Wi-Fi joined: yes" with the address; the password is in no file and no output. A TCP port that does
    not answer: that channel says "no", and the run ends with exit code 10."""
    write_wifi_file(tmp_path, f"HomeNet\n{PASSWORD}\n")
    runner = FakeRunner([RunResult(0, ESP32S3_TEXT), RunResult(0, "ok\n")])
    board = answering_board()
    world, screen = make_world(tmp_path, [CP2102], runner, board)
    assert flash_board.main([], world) == flash_board.EXIT_OK
    assert board.connected == [BOARD_ADDRESS]
    total = len(stored_lines())
    report = report_text(tmp_path)
    assert "Wi-Fi joined: yes, address 192.168.1.50 port 3333" in report
    assert f"Wi-Fi TCP port 3333: lines sent {total} of {total}; answers equal: yes" in report
    assert PASSWORD not in screen.getvalue()
    for path in tmp_path.rglob("*"):
        if path.is_file() and path.name != "wifi.local.txt":
            assert PASSWORD.encode("utf-8") not in path.read_bytes(), path

    def refuse(host: str, port: int) -> link.CallableTransport:
        """Raises what a TCP port that nobody answers raises. host, port: the board's address."""
        raise link.LinkError(f"no allocator answers at {host}:{port}")

    runner = FakeRunner([RunResult(0, ESP32S3_TEXT), RunResult(0, "ok\n")])
    world, screen = make_world(tmp_path, [CP2102], runner, answering_board())
    world.open_tcp = refuse
    assert flash_board.main([], world) == flash_board.EXIT_DIFFERENT
    assert f"Wi-Fi TCP port 3333: lines sent 0 of {total}; answers equal: no (" in report_text(tmp_path)
    assert f"USB cable: lines sent {total} of {total}; answers equal: yes" in report_text(tmp_path)
    assert PASSWORD not in screen.getvalue() + report_text(tmp_path) + log_text(tmp_path)


def test_tc_brd_71_check_only_writes_nothing_to_the_board_and_still_reports(tmp_path: Path) -> None:
    """TC-BRD-71: --check-only skips reading the chip, the download and the writing (no internet needed),
    checks the board's answers the same way, and the report says no image was written in this run."""
    runner = FakeRunner([])
    board = answering_board()
    world, screen = make_world(tmp_path, [CP2102], runner, board)
    world.env = {"EX3_FIRMWARE_URL": "http://127.0.0.1:9"}
    assert flash_board.main(["--check-only"], world) == flash_board.EXIT_OK
    assert runner.commands == []
    assert not (tmp_path / "build").exists()
    report = report_text(tmp_path)
    assert "Firmware image SHA-256: not written in this run (--check-only)" in report
    assert "answers equal: yes" in report
    assert screen.getvalue().splitlines()[-1].startswith("DONE")


def test_tc_brd_72_the_pc_answers_with_the_stand_in_or_else_the_twin(monkeypatch: pytest.MonkeyPatch) -> None:
    """TC-BRD-72: the PC's own answers come from the C stand-in built on this PC, through its standard
    input and output; when no compiler builds it, from the Python twin, and the report says which."""
    started: list[tuple[str, str]] = []

    def standin(mode: str, strict: bool) -> str:
        """Records a start of the stand-in. mode: tcp or stdio. strict: warnings as errors."""
        started.append(("standin", mode))
        return "the stand-in"

    def twin(mode: str) -> str:
        """Records a start of the twin. mode: tcp or stdio."""
        started.append(("twin", mode))
        return "the twin"

    monkeypatch.setattr(link, "launch_standin", standin)
    monkeypatch.setattr(link, "launch_twin", twin)
    process, words = flash_board.open_pc_allocator()
    assert process == "the stand-in" and "C stand-in" in words
    assert started == [("standin", link.STDIO)]

    def no_compiler(mode: str, strict: bool) -> str:
        """Fails as the stand-in does on a PC with no compiler. mode, strict: as launch_standin."""
        raise c_build.BuildError("no C compiler was found")

    monkeypatch.setattr(link, "launch_standin", no_compiler)
    process, words = flash_board.open_pc_allocator()
    assert process == "the twin" and "twin" in words and "compiler" in words
    assert started[-1] == ("twin", link.STDIO)


# ---------------------------------------------------------------------------
# TESTS: dry run, local image, starters
# ---------------------------------------------------------------------------


def test_tc_brd_57_a_dry_run_touches_nothing(tmp_path: Path) -> None:
    """TC-BRD-57: --dry-run with no ports: code 3 and the advice; with a board: code 0, nothing touched."""
    runner = FakeRunner([])
    board = answering_board()
    world, screen = make_world(tmp_path, [BLUETOOTH], runner, board)
    assert flash_board.main(["--dry-run"], world) == flash_board.EXIT_NO_BOARD
    assert "cable that carries data" in screen.getvalue()
    world, screen = make_world(tmp_path, [CP2102], runner, board)
    write_wifi_file(tmp_path, f"HomeNet\n{PASSWORD}\n")
    assert flash_board.main(["--dry-run"], world) == flash_board.EXIT_OK
    assert "write-flash 0x0" in log_text(tmp_path)
    assert "esptool" not in screen.getvalue()
    assert runner.commands == [] and board.opened == []
    assert not (tmp_path / "build").exists()
    assert PASSWORD not in screen.getvalue()


def test_tc_brd_58_a_local_image_skips_the_download(tmp_path: Path) -> None:
    """TC-BRD-58: --image FILE is written as it is (no download); a missing file ends with code 6."""
    image = tmp_path / "mine.bin"
    image.write_bytes(IMAGE)
    runner = FakeRunner([RunResult(0, ESP32_TEXT), RunResult(0, "ok\n")])
    world, _ = make_world(tmp_path, [CP2102], runner, answering_board())
    world.env = {"EX3_FIRMWARE_URL": "http://127.0.0.1:9"}
    assert flash_board.main(["--image", str(image)], world) == flash_board.EXIT_OK
    assert runner.commands[1][-1] == str(image)
    runner = FakeRunner([RunResult(0, ESP32_TEXT)])
    world, _ = make_world(tmp_path, [CP2102], runner, answering_board())
    assert flash_board.main(["--image", str(tmp_path / "none.bin")], world) == flash_board.EXIT_DOWNLOAD


def test_tc_brd_59_the_starter_and_setup_follow_the_house_rules() -> None:
    """TC-BRD-59: Flash Board.bat uses Setup's environment; Setup builds only esptool from source."""
    text = (REPO_ROOT / "Flash Board.bat").read_text(encoding="ascii")
    assert 'if exist ".venv\\ex3-setup-ok.txt"' in text
    assert 'if exist ".python\\ex3-setup-ok.txt"' in text
    assert "Double-click Setup.bat first" in text
    assert "tools\\flash_board.py %*" in text
    twin = (REPO_ROOT / "flash_board.sh").read_text(encoding="utf-8")
    assert "tools/flash_board.py" in twin and ".venv/ex3-setup-ok.txt" in twin
    board = setup_env.pip_command(Path("python"), setup_env.BOARD_REQUIREMENTS)
    plain = setup_env.pip_command(Path("python"), setup_env.REQUIREMENTS)
    assert board[board.index("--only-binary") :][:4] == ["--only-binary", ":all:", "--no-binary", "esptool"]
    assert "--no-binary" not in plain
    requirements = setup_env.BOARD_REQUIREMENTS.read_text(encoding="utf-8")
    assert "esptool==5.7.0" in requirements and "pyserial==3.5" in requirements


def test_tc_brd_66_every_board_package_is_pinned_and_counts_for_the_stamp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TC-BRD-66: requirements-board.txt pins esptool and everything it pulls in, each to one exact
    version; a change of that file makes an old setup stamp stale, as the other two lists do."""
    pinned: list[str] = []
    for line in setup_env.BOARD_REQUIREMENTS.read_text(encoding="utf-8").splitlines():
        code = line.split("#")[0].strip()
        if code:
            match = PIN.fullmatch(code)
            assert match is not None, f"not one exact version: {code}"
            pinned.append(match.group(1).lower().replace("_", "-"))
    assert sorted(pinned) == sorted(BOARD_PACKAGES)
    board = tmp_path / "requirements-board.txt"
    monkeypatch.setattr(setup_env, "BOARD_REQUIREMENTS", board)
    board.write_text("esptool==5.7.0\n", encoding="utf-8")
    before = setup_env.requirements_fingerprint()
    board.write_text("esptool==5.7.1\n", encoding="utf-8")
    assert setup_env.requirements_fingerprint() != before
