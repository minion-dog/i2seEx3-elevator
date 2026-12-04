"""Writes the ready firmware to the ESP32 board on the USB cable, then checks the board's answers.

Run by "Flash Board.bat" (Linux twin: ./flash_board.sh). Steps (decisions D15, D17, D28, D35): find the
board's port; read its chip family with the flashing tool (esptool); download the image that CI
published for that family and check its size and SHA-256; write it; then talk to the board over the
cable (its chip, free memory and core version) and, when wifi.local.txt exists, send it the Wi-Fi
name and password. Last, the board check: every line of the stored streams (tests/vectors/streams) goes
to the board over the cable, and over Wi-Fi (TCP port 3333) when it joined; each reply is compared with
the reply of the PC's own allocator (the C stand-in, or the Python twin when no compiler builds it) by
the rule of check P6, and timed on the PC (PLAN M4: each within 1 s). The result goes to
board-report.txt at the repo root, which alone closes sheet item 11 (tools/sheet_check.py). Each step
is a small function that tests/test_flash_board.py drives with fakes (ports, runner, serial port,
board, PC allocator), all reached through one World object.
The flashing tool is never imported here: it runs as "python -m esptool" with this same Python, so
this file starts, and says what is missing, even when the board packages are not installed.
The Wi-Fi password is never printed, logged or written to a file: every text passes redact().

Run: python tools/flash_board.py [--port PORT] [--image FILE] [--dry-run] [--check-only]
    --port PORT    which board, when more than one is plugged in
    --image FILE   write this local image as it is, instead of downloading one
    --dry-run      read the list of published images and say what would be done; touch no port
    --check-only   write nothing: only check the board's answers and write board-report.txt
    EX3_FIRMWARE_URL replaces the address of the published images (the tests use a file:// folder).
CI's publishing step: python tools/flash_board.py --write-manifest FOLDER writes FOLDER/manifest.json
for the merged images ex3-esp32.bin, ex3-esp32s3.bin and ex3-esp32c3.bin, in the shape read here.
Exit codes: 0 written, and every answer equal to the PC's and under 1 s; 1 something unexpected; 2 board
packages missing; 3 no board found; 4 several boards; 5 no image for this chip; 6 download or hash
problem, or nothing published yet; 7 writing failed; 8 written but the board does not answer; 9 the board
could not be read (nothing was written); 10 the board answers, but not as the PC does or not within 1 s.
The details of every run go to out/flash-log.txt.
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import importlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))  # lets "python tools/flash_board.py" import sim/ and the other tools

from sim import link  # noqa: E402
from tools import c_build  # noqa: E402

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

# CI publishes to the branch "firmware"; the repo's name as GitHub itself spells it (checked 2 Dec 2026)
FIRMWARE_URL = "https://raw.githubusercontent.com/minion-dog/i2seEx3-elevator/firmware"
WIFI_FILE = "wifi.local.txt"  # next to the starters, never in the repo: line 1 the name, line 2 the password
ADDRESS_FILE = "board.local.txt"  # the board's Wi-Fi address for later runs, as tcp://HOST:PORT
LOG_FILE = os.path.join("out", "flash-log.txt")  # the details of the last run, in the project folder
REPORT_FILE = "board-report.txt"  # at the repo root; only this file closes sheet item 11 (D35)
STREAMS = tuple(sorted((REPO_ROOT / "tests" / "vectors" / "streams").glob("*.jsonl")))  # the known answers
NOT_WRITTEN = "not written in this run (--check-only)"  # the report's image line when nothing was written
MS_PER_S = 1000.0  # reply times are reported in milliseconds
REPLY_LIMIT_S = 1.0  # PLAN M4: the board's worst answer must come within this many seconds

EXIT_OK = 0  # written (or --check-only), and every answer equal to the PC's and within REPLY_LIMIT_S
EXIT_UNEXPECTED = 1  # an error nobody planned for, or wrong arguments
EXIT_SETUP = 2  # the board packages are missing: Setup has not run, or its last step failed
EXIT_NO_BOARD = 3  # no board on a USB port
EXIT_SEVERAL = 4  # more than one board, and none named with --port
EXIT_NO_IMAGE = 5  # the board's chip has no published image
EXIT_DOWNLOAD = 6  # the image could not be downloaded, or its size or SHA-256 is wrong
EXIT_WRITE = 7  # the board could not be written
EXIT_NO_ANSWER = 8  # written, but the board does not answer over the cable
EXIT_NO_READ = 9  # the board's chip could not be read, so nothing was written
EXIT_DIFFERENT = 10  # the board answers, but not as the PC does, or too slowly (board-report.txt says)

ESPRESSIF_VID = 0x303A  # the chip's own USB port (ESP32-S3, ESP32-C3), any product id
# (vendor id, product id) of the USB chips of common boards: CP210x, CH340, CH9102, FTDI FT232R
KNOWN_USB_CHIPS = ((0x10C4, 0xEA60), (0x1A86, 0x7523), (0x1A86, 0x55D4), (0x0403, 0x6001))
FAMILIES = {"ESP32": "esp32", "ESP32-S3": "esp32s3", "ESP32-C3": "esp32c3"}  # chip name -> image family
CHIP_LINE = re.compile(r"(?:Detecting chip type\.\.\.|Connected to)[ \t]*(ESP[0-9A-Z-]+)")  # the tool's words
# Each try: bits per second, and whether the board is reset into its loader first. The first try finds the
# board still in its loader, where the chip reading left it (D79): many boards cannot be put there by the
# PC (no auto reset), so BOOT then needs to be held only once, while the chip is read. Then a reset, as
# before; then once more slowly for weak cables.
WRITE_TRIES = ((460800, False), (460800, True), (115200, True))
CHIP_TIMEOUT_S = 60.0  # reading the chip takes a few seconds
WRITE_TIMEOUT_S = 300.0  # writing 1 to 2 MB at the slow speed takes about two minutes
DOWNLOAD_TIMEOUT_S = 30.0  # one download may wait this long for the site
MANIFEST_MAX_BYTES = 65536  # a list of three images is far smaller
IMAGE_NAME = re.compile(r"[A-Za-z0-9_.-]+\.bin")  # a plain file name from the list, never a path
HTTP_NOT_FOUND = 404  # the site's answer for a file it does not have: nothing was published yet
IPV4 = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}")  # the board's address as the firmware writes it

BOARD_BAUD = 921600  # bits per second of the firmware's serial port (D77)
OPEN_TRIES = 3  # the port can be gone for a moment while the board restarts after writing
OPEN_PAUSE_S = 1.0  # seconds between two tries to open the port
READ_TIMEOUT_S = 0.5  # one read of the serial port waits at most this long
ASK_TRIES = 3  # a line lost while the board starts is sent again, this many times in all
ASK_READS = 10  # lines read (start-up text, or 5 s of silence) before a line is sent again
WIFI_READS = 40  # 20 s of silence: the firmware gives up joining a network after 15 s
SSID_MAX_BYTES = 32  # the longest Wi-Fi network name
PASSWORD_BYTES = (8, 64)  # a WPA password: 8 to 63 letters, or 64 hex digits; the board takes at most 64
UNSENDABLE = re.compile(r'["\\\x00-\x1f]')  # the board reads both values with no escape (rule V7)
HIDDEN = "*****"  # what the password becomes in any text the tool writes
BOARD_MESSAGE = b'{"type":"board","body":{}}\n'  # answered by the firmware itself: chip, free memory
INFO_MESSAGE = b'{"type":"info","body":{}}\n'  # answered by the core: its version, also before a config

NO_BOARD_ADVICE = [
    "No board was found on the USB ports. Try these, in this order:",
    "  1. A USB cable that carries data: many cables only charge.",
    "  2. Another USB socket on this PC.",
    f"  3. The driver of the board's USB chip: the board's seller names it ({LOG_FILE} names two).",
    "  4. Close any program that may hold the board's port, then try again.",
]
DRIVER_NOTE = "The USB chips of most ESP32 boards: CP210x (Silicon Labs) and CH340 or CH9102 (WCH)."
# (kind of failure, words of the flashing tool or of the serial package), tried in this order: Windows
# says "Access is denied" for a port in use, Linux says "Permission denied" for a missing group.
FAILURE_WORDS = (
    ("busy", ("Access is denied", "Errno 16", "Device or resource busy", "exclusively lock")),
    ("permission", ("Permission denied", "Errno 13")),
    (
        "connect",
        ("Failed to connect", "No serial data", "Wrong boot mode", "Timed out", "stopped responding"),
    ),
)
WRITING = "Writing the program"  # starts the line shown just before writing
READING = "Reading the board's chip type"  # the line while the chip is read; the BOOT advice names it
# BOOT is held only while the chip is read: the board then stays in its loader for the write (D79).
ADVICE = {  # what to do, by kind of failure, one screen line each; "other" also covers a lost port
    "connect": [
        "The board did not answer. Double-click this again and hold the BOOT button",
        f"while the line '{READING} ...' shows. Let go when the chip type appears.",
    ],
    "busy": ["Another program is using the board's port. Close it, then try again."],
    "permission": ["This user may not open the board's port. Unplug the board, plug it in, try again."],
    "other": ["Unplug the board, plug it in again firmly, and try again."],
}
LINUX_GROUP = "On Linux: sudo usermod -a -G dialout $USER, then log out and in again."  # Linux PCs only
NO_ANSWER = [  # after writing: the board may sit in its loader (BOOT held too long, or no auto reset)
    "The board does not answer on the cable. Press its EN (or RST) button, then double-click this again.",
    "If it still does not answer, unplug it, plug it in again, and try again.",
]
NO_NETWORK = ["The ready program could not be downloaded. Is this PC on the internet? Try again then."]
NOT_PUBLISHED = [  # the site answered 404: the build has not published the images (yet)
    "The ready programs for the board are not on the project's page yet, so nothing was written.",
    "They appear there after the project's build on the internet has finished. Try again later.",
]
SITE_PROBLEM = ["The project's page did not hand out the ready program (it may be busy). Try again later."]
DAMAGED = ["The downloaded program is damaged (wrong size or fingerprint). It was not written. Retry."]
BROKEN_LIST = ["The list of ready programs on the internet is damaged. Try again later."]
WIFI_NO_ANSWER = "the board did not answer about the network. Double-click this again to retry."
WIFI_REFUSED = f"the board refused the network name or password of {WIFI_FILE}. Check lines 1 and 2."
WIFI_NOT_JOINED = f"not connected. Check {WIFI_FILE} (spaces count) and that the network is a 2.4 GHz one."
VERDICTS = {
    EXIT_OK: f"DONE: the board answers every stored line as the PC does. Send {REPORT_FILE} back.",
    EXIT_UNEXPECTED: "NOT DONE: something unexpected went wrong.",
    EXIT_SETUP: "NOT DONE: the board packages are missing. Double-click Setup.bat first (needs internet).",
    EXIT_NO_BOARD: "NOT DONE: no board was found.",
    EXIT_SEVERAL: "NOT DONE: more than one board is plugged in.",
    EXIT_NO_IMAGE: "NOT DONE: there is no ready program for this chip.",
    EXIT_DOWNLOAD: "NOT DONE: the ready program could not be downloaded or was damaged.",
    EXIT_WRITE: "NOT DONE: writing to the board failed.",
    EXIT_NO_ANSWER: "NOT DONE: the program was written, but the board does not answer.",
    EXIT_NO_READ: "NOT DONE: the board could not be read, so nothing was written.",
    EXIT_DIFFERENT: f"NOT DONE: the board answers, but not as the PC does, or too slowly. See {REPORT_FILE}.",
}

Pause = Callable[[float], None]  # waits this many seconds
SerialOpener = Callable[[str, int], Any]  # (port, bits per second) -> an open port: write, readline, close
Ask = Callable[[str], str | None]  # sends one line to the board, returns its reply line, or None: no reply
ImageEntry = tuple[str, int, str]  # one image of the published list: file name, size in bytes, SHA-256


@dataclass(frozen=True)
class PortInfo:
    """One serial port of this PC.

    device: its name (COM5, /dev/ttyUSB0). vid, pid: its USB vendor and product ids, or None.
    description: the system's words for it.
    """

    device: str
    vid: int | None
    pid: int | None
    description: str


@dataclass(frozen=True)
class PortChoice:
    """The port to use (None: stop), the exit code when stopping, and the lines to show."""

    port: str | None
    code: int
    lines: list[str]


@dataclass(frozen=True)
class RunResult:
    """How one run of the flashing tool ended: its exit code and its output (stdout and stderr)."""

    code: int
    text: str


@dataclass(frozen=True)
class WifiDetails:
    """The network name and password of wifi.local.txt. The password is never shown."""

    name: str
    password: str


@dataclass(frozen=True)
class BoardRecord:
    """The first answers of the board, as it sent them: chip, free memory (bytes), core version, build."""

    chip: Any
    free_heap: Any
    core: Any
    build: Any


@dataclass
class ChannelReport:
    """What one channel of the board gave on the stored lines.

    name: the channel in plain words. sent: lines sent. total: lines of the stored streams.
    difference: the first difference from the PC's replies, in plain words ("" when there is none).
    times_s: the time from each line sent to its reply read, measured on the PC, in seconds.
    """

    name: str
    sent: int
    total: int
    difference: str
    times_s: list[float]


class FlashError(Exception):
    """A step that stops the run: the exit code, the plain lines to show, the details for the log."""

    def __init__(self, code: int, lines: list[str], detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.lines = lines
        self.detail = detail


@dataclass
class World:
    """Everything the tool touches outside itself, so that a test can replace each part.

    root: the project folder (wifi.local.txt, board.local.txt, board-report.txt, build/, out/).
    python: the Python that runs the flashing tool. env: the environment settings. screen: where the
    user's lines go. list_ports, run, open_serial, has_module, sleep: the ports, the runner of the
    flashing tool (command, timeout in seconds), the serial opener, the package check, and a pause in
    seconds. pc_allocator: starts the PC's own allocator (open_pc_allocator). open_tcp: connects to the
    board's Wi-Fi port (host, port) and returns a transport of sim/link.py.
    platform: the system's name as sys.platform gives it ("win32", "linux"): advice for that system only.
    streams: the stored sessions the board check sends, in this order.
    """

    root: Path
    python: str
    env: dict[str, str]
    screen: TextIO
    list_ports: Callable[[], list[PortInfo]]
    run: Callable[[list[str], float], RunResult]
    open_serial: SerialOpener
    has_module: Callable[[str], bool]
    sleep: Pause
    pc_allocator: Callable[[], tuple[Any, str]]
    open_tcp: Callable[[str, int], Any]
    platform: str = sys.platform
    streams: tuple[Path, ...] = STREAMS


class Screen:
    """What the user reads, and the log of the run. Every text passes redact() before it goes anywhere."""

    def __init__(self, out: TextIO) -> None:
        self.out = out
        self.secrets: list[str] = []
        self.log_lines: list[str] = []

    def say(self, text: str) -> None:
        """Shows a line to the user and keeps it in the log. text: plain words."""
        clean = redact(text, self.secrets)
        print(clean, file=self.out, flush=True)
        self.log_lines.append(clean)

    def note(self, text: str) -> None:
        """Keeps details in the log only. text: any text, the flashing tool's output for example."""
        self.log_lines.append(redact(text, self.secrets))


# ---------------------------------------------------------------------------
# PUBLIC: the steps, each testable without a board
# ---------------------------------------------------------------------------


def redact(text: str, secrets: list[str]) -> str:
    """Returns the text with every secret replaced by HIDDEN.

    text: any text. secrets: the strings to hide; empty ones are skipped.
    """
    for secret in secrets:
        if secret:
            text = text.replace(secret, HIDDEN)
    return text


def choose_port(ports: list[PortInfo], wanted: str | None) -> PortChoice:
    """Returns the port of the one board, or why there is none.

    ports: the serial ports of this PC. wanted: the port named with --port, or None: used as it is.
    Ports of known USB chips are preferred; without any, a lone other USB port is tried. Ports with
    no USB ids (Bluetooth, built-in) are never chosen unless named.
    """
    if wanted:
        return PortChoice(wanted, EXIT_OK, [])
    usb = [port for port in ports if port.vid is not None]
    known = [port for port in usb if port.vid == ESPRESSIF_VID or (port.vid, port.pid) in KNOWN_USB_CHIPS]
    candidates = known if known else usb
    if len(candidates) == 1:
        return PortChoice(candidates[0].device, EXIT_OK, [])
    if not candidates:
        return PortChoice(None, EXIT_NO_BOARD, NO_BOARD_ADVICE)
    lines = ["More than one board is plugged in:"]
    for port in candidates:
        lines.append(f"  {port.device}  {port.description}")
    lines.append("Unplug all of them but one, then try again (or name one with --port).")
    return PortChoice(None, EXIT_SEVERAL, lines)


def chip_family(text: str) -> tuple[str | None, str]:
    """Returns the image family and the chip's name, read from the flashing tool's chip-id output.

    text: the tool's output. Returns ("esp32s3", "ESP32-S3"); (None, name) for a chip without an
    image; (None, "") when no chip is named. The last named chip counts (older tools retried).
    """
    names = CHIP_LINE.findall(text)
    if not names:
        return None, ""
    name: str = names[-1]
    return FAMILIES.get(name), name


def chip_id_command(python: str, port: str) -> list[str]:
    """Returns the command that reads the chip on a port and leaves the board in its loader for the write
    (D79): the chip's own loader, not the faster helper program, answers a second connection.
    python: this Python. port: the board's port."""
    return [python, "-m", "esptool", "--port", port, "--no-stub", "--after", "no-reset", "chip-id"]


def write_command(
    python: str, family: str, port: str, baud: int, image: str, reset: bool = True
) -> list[str]:
    """Returns the command that writes a merged image at offset 0.

    python: this Python. family: esp32, esp32s3 or esp32c3. port: the board's port.
    baud: bits per second. image: the image file's path. reset: put the board into its loader first;
    False when the chip reading left it there (D79).
    """
    options = ["--chip", family, "--port", port, "--baud", str(baud)]
    if not reset:
        options += ["--before", "no-reset"]
    return [python, "-m", "esptool", *options, "write-flash", "0x0", image]


def failure_kind(text: str) -> str:
    """Returns the kind of a failure: busy, permission, connect or other.

    text: the output of the flashing tool. The kinds are tried in the order of FAILURE_WORDS.
    """
    for kind, words in FAILURE_WORDS:
        for word in words:
            if word in text:
                return kind
    return "other"


def advice(kind: str, platform: str) -> list[str]:
    """Returns the lines that say what to do after a failure of this kind, for this PC's system.

    kind: busy, permission, connect or other (failure_kind). platform: sys.platform, like "win32".
    """
    lines = list(ADVICE[kind])
    if kind == "permission" and platform.startswith("linux"):
        lines.append(LINUX_GROUP)
    return lines


def read_manifest(base_url: str) -> dict[str, ImageEntry]:
    """Downloads the list of published images (manifest.json), checks it, and returns it by chip family.

    base_url: the folder of manifest.json (https:// or file://).
    Raises FlashError(EXIT_DOWNLOAD): nothing published yet, no network, or a broken list.
    """
    raw = _download(base_url.rstrip("/") + "/manifest.json", MANIFEST_MAX_BYTES)
    images: dict[str, ImageEntry] = {}
    try:
        for family, entry in json.loads(raw)["images"].items():
            images[family] = (str(entry["file"]), int(entry["bytes"]), str(entry["sha256"]))
            if not IMAGE_NAME.fullmatch(images[family][0]):
                raise ValueError(f"not a plain file name: {images[family][0]!r}")
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise FlashError(EXIT_DOWNLOAD, BROKEN_LIST, f"manifest.json: {error!r}") from None
    return images


def fetch_image(family: str, base_url: str, folder: Path) -> Path:
    """Downloads the published image of a chip family, checks it, and returns where it was stored.

    family: esp32, esp32s3 or esp32c3. base_url: the folder of manifest.json (https:// or file://).
    folder: where the image is stored, only after its size and SHA-256 matched the manifest.
    Raises FlashError: EXIT_NO_IMAGE when the manifest lists no image for the family; EXIT_DOWNLOAD
    for nothing published, no network, a broken manifest, or an image of the wrong size or SHA-256.
    """
    images = read_manifest(base_url)
    if family not in images:
        raise FlashError(EXIT_NO_IMAGE, [f"The list of ready programs has none for {family}."])
    name, size, sha256 = images[family]
    data = _download(f"{base_url.rstrip('/')}/{name}", size + 1)
    if len(data) != size or hashlib.sha256(data).hexdigest() != sha256:
        raise FlashError(
            EXIT_DOWNLOAD, DAMAGED, f"{name}: {len(data)} bytes (list: {size}), or other SHA-256"
        )
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(data)
    return folder / name


def write_manifest(folder: Path) -> Path:
    """Writes manifest.json for the merged images of every family in a folder, and returns its path.

    folder: where CI put ex3-esp32.bin, ex3-esp32s3.bin and ex3-esp32c3.bin. Run by CI's publishing
    step, so that the list is written by the same file that reads it. Raises OSError when an image is
    missing: CI then fails instead of publishing a list without that family.
    """
    images: dict[str, dict[str, Any]] = {}
    for family in FAMILIES.values():
        data = (folder / f"ex3-{family}.bin").read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        images[family] = {"file": f"ex3-{family}.bin", "bytes": len(data), "sha256": digest}
    path = folder / "manifest.json"
    path.write_text(json.dumps({"images": images}, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return path


def read_wifi_file(path: Path) -> tuple[WifiDetails | None, str]:
    """Returns the Wi-Fi details of the file, or None and one plain line that never holds the password.

    path: wifi.local.txt. Only the line ends and a byte-order mark are dropped: a space is part of the
    value, as in a real WPA password. Details the board would refuse are refused here, so they are
    never sent: a " or a \\ or a control byte (rule V7), a name of 0 or over 32 bytes, a password of
    under 8 or over 64 bytes. Open networks (no password) are not supported.
    """
    if not path.is_file():
        return (
            None,
            f"not set up. To use it, make {WIFI_FILE} here: line 1 the network name, line 2 the password.",
        )
    try:
        lines = [line.removesuffix("\r") for line in path.read_bytes().decode("utf-8-sig").split("\n")]
    except (OSError, UnicodeDecodeError):
        return None, f"{WIFI_FILE} could not be read. Save it again as UTF-8 text."
    if len(lines) < 2 or not lines[1]:
        return None, f"{WIFI_FILE} needs line 1 the network name and line 2 the password (line 2 is missing)."
    name = lines[0]
    password = lines[1]
    if not name or len(name.encode("utf-8")) > SSID_MAX_BYTES:
        return None, f"the network name in {WIFI_FILE} must be 1 to {SSID_MAX_BYTES} bytes long."
    if not PASSWORD_BYTES[0] <= len(password.encode("utf-8")) <= PASSWORD_BYTES[1]:
        return None, f"the password in {WIFI_FILE} must be 8 to 64 bytes long; the board refuses others."
    for label, value in (("network name", name), ("password", password)):
        if UNSENDABLE.search(value):
            return None, f'the {label} in {WIFI_FILE} holds a " or a \\ or a tab, which the board refuses.'
    return WifiDetails(name, password), ""


def parse_reply(raw: bytes) -> dict[str, Any] | None:
    """Returns one reply line of the board as a dict, or None when the line is not a reply.

    raw: the bytes of one line. Start-up text, bytes at the wrong speed and half lines are not replies.
    """
    try:
        reply = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError:
        return None
    if isinstance(reply, dict) and isinstance(reply.get("type"), str) and isinstance(reply.get("body"), dict):
        return reply
    return None


def exchange(link: Any, message: bytes, wanted: str, tries: int, reads: int) -> dict[str, Any] | None:
    """Sends a line and returns the first reply of the wanted type; else the last error reply, or None.

    link: the open port. message: one line with its newline. wanted: the reply type.
    tries: how many times the line is sent in all. reads: lines read (each waits READ_TIMEOUT_S at
    most) before it is sent again; the board's start-up text is read and skipped. An error reply also
    sends the line again: it may answer a line cut off while the board restarted, not this one.
    """
    error = None
    for _ in range(tries):
        link.write(message)
        for _ in range(reads):
            reply = parse_reply(link.readline())
            if reply is not None and reply["type"] == wanted:
                return reply
            if reply is not None and reply["type"] == "error":
                error = reply
                break
    return error


def open_serial(port: str, baud: int) -> Any:
    """Opens a serial port with pyserial (imported only here) and returns it.

    port: the port's name. baud: bits per second. Both control lines are released before opening,
    as the flashing tool does on Windows, so opening does not hold the chip in reset.
    Raises OSError (pyserial's SerialException) when the port cannot be opened.
    """
    link = importlib.import_module("serial").Serial(None, baud, timeout=READ_TIMEOUT_S)
    link.dtr = False
    link.rts = False
    link.port = port
    link.open()
    return link


def check_board(
    port: str, opener: SerialOpener = open_serial, sleep: Pause = time.sleep
) -> BoardRecord | None:
    """Asks the board for `board` and `info` over the cable, and returns what it said.

    port: the board's port. opener: opens a port (open_serial, or a fake). sleep: pauses, in seconds.
    Returns None when the core never answered `info`. The answers to the stored lines are checked
    afterwards (replay).
    """
    link = _open(port, opener, sleep)
    if link is None:
        return None
    try:
        board = exchange(link, BOARD_MESSAGE, "board", ASK_TRIES, ASK_READS)
        info = exchange(link, INFO_MESSAGE, "info", ASK_TRIES, ASK_READS)
    except OSError:
        return None
    finally:
        link.close()
    if info is None or info["type"] != "info":
        return None
    details = board["body"] if board is not None and board["type"] == "board" else {}
    body = info["body"]
    return BoardRecord(details.get("chip"), details.get("free_heap"), body.get("core"), body.get("build"))


def send_wifi(
    port: str, details: WifiDetails, opener: SerialOpener, sleep: Pause
) -> tuple[tuple[str, int] | None, str]:
    """Sends the Wi-Fi details over the cable; returns the board's (address, TCP port) and "", or None
    and one plain line: no answer, details refused (an `error` reply), or the network not joined.

    port: the board's port. details: the network name and password. opener, sleep: as check_board.
    The board stores them and answers within 15 s; the password goes only into the line it is sent in.
    """
    body = {"name": details.name, "password": details.password}
    message = json.dumps({"type": "wifi", "body": body}, ensure_ascii=False, separators=(",", ":"))
    link = _open(port, opener, sleep)
    if link is None:
        return None, WIFI_NO_ANSWER
    try:
        exchange(link, INFO_MESSAGE, "info", ASK_TRIES, ASK_READS)  # the board listens again after a reopen
        reply = exchange(link, (message + "\n").encode("utf-8"), "wifi", 1, WIFI_READS)
    except OSError:
        return None, WIFI_NO_ANSWER
    finally:
        link.close()
    if reply is None:
        return None, WIFI_NO_ANSWER
    if reply["type"] == "error":
        return None, WIFI_REFUSED
    host = str(reply["body"].get("ip"))
    tcp_port = reply["body"].get("port")
    joined = reply["body"].get("connected") is True and IPV4.fullmatch(host) is not None
    if not joined or not isinstance(tcp_port, int):
        return None, WIFI_NOT_JOINED
    return (host, tcp_port), ""


def open_pc_allocator() -> tuple[Any, str]:
    """Starts the PC's own allocator, the one the board must equal, and returns it with its name.

    The C stand-in built on this PC, through its standard input and output; the Python twin when no
    compiler here builds it, or it does not start. Returns (link.AllocatorProcess, plain words).
    Raises link.LinkError when the twin does not start either.
    """
    try:
        return link.launch_standin(link.STDIO, strict=False), "the C stand-in built on this PC"
    except (c_build.BuildError, link.LinkError):
        return link.launch_twin(link.STDIO), "the Python twin (no C compiler builds the stand-in here)"


def stream_lines(streams: tuple[Path, ...]) -> list[tuple[str, str]]:
    """Returns every line the board check sends, as (where in plain words, the line), in order.

    streams: stored sessions (session.jsonl files). Raises link.SessionError for a broken file.
    """
    lines: list[tuple[str, str]] = []
    for path in streams:
        pairs = link.read_session(path)
        for index in range(len(pairs)):
            lines.append((f"line {index + 1} of {path.name}", pairs[index][0]))
    return lines


def replay(name: str, ask: Ask, lines: list[tuple[str, str]], expected: list[str]) -> ChannelReport:
    """Sends the stored lines over one channel and compares each reply with the PC's, and times it.

    name: the channel. ask: sends a line, returns the reply or None. lines: from stream_lines.
    expected: the PC's reply to each line. Replies are compared by the rule of check P6
    (link.reply_difference): types, ids and whole numbers equal, floats equal once parsed. A missing
    reply ends the replay. Returns what the channel gave; never raises for a wrong reply.
    """
    report = ChannelReport(name, 0, len(lines), "", [])
    if len(lines) == 0:
        report.difference = "the stored streams are missing"
    for index in range(len(lines)):
        where, line = lines[index]
        start = time.perf_counter()
        got = ask(line)
        report.sent += 1
        if got is None:
            report.difference = report.difference or f"no answer to {where}"
            return report
        report.times_s.append(time.perf_counter() - start)
        found = link.reply_difference(expected[index], got)
        if found is not None and report.difference == "":
            report.difference = f"first difference at {where}: {found}"
    return report


def channel_line(report: ChannelReport) -> str:
    """Returns the report's line for one channel: lines sent, equal or not (with the first difference),
    and the worst (with its limit) and the mean reply time in milliseconds. report: what the channel gave."""
    equal = "yes" if report.difference == "" else f"no ({report.difference})"
    text = f"{report.name}: lines sent {report.sent} of {report.total}; answers equal: {equal}"
    if len(report.times_s) == 0:
        return text
    worst_ms = max(report.times_s) * MS_PER_S
    limit_ms = REPLY_LIMIT_S * MS_PER_S
    mean_ms = sum(report.times_s) / len(report.times_s) * MS_PER_S
    return f"{text}; worst reply {worst_ms:.1f} ms (limit {limit_ms:.0f} ms), mean {mean_ms:.1f} ms"


def main(argv: list[str] | None = None, world: World | None = None) -> int:
    """Runs every step, ends with one verdict line, writes the log, and returns the exit code.

    argv: the arguments (None: the command line). world: the outside world (None: the real one).
    Never shows a traceback: an unexpected error is one plain line, with the details in the log.
    """
    if world is None:
        parts = (list_ports, run_command, open_serial, has_module, time.sleep)
        talk = (open_pc_allocator, link.TcpTransport)  # the PC's own allocator, and the board's Wi-Fi port
        world = World(REPO_ROOT, sys.executable, dict(os.environ), sys.stdout, *parts, *talk)
    try:
        args = _parse_arguments(argv)
    except SystemExit as stop:  # argparse's own exit code 2 would read as "setup missing"
        return EXIT_OK if stop.code == 0 else EXIT_UNEXPECTED
    if args.write_manifest:  # CI only: a missing image is a traceback there, and the step fails
        print(write_manifest(Path(args.write_manifest)), file=world.screen)
        return EXIT_OK
    screen = Screen(world.screen)
    try:
        code = _steps(args, world, screen)
    except FlashError as error:
        for line in error.lines:
            screen.say(line)
        screen.note(error.detail)
        code = error.code
    except (Exception, KeyboardInterrupt):  # never a traceback on screen: the log has it, filtered
        screen.note(traceback.format_exc())
        code = EXIT_UNEXPECTED
    verdict = VERDICTS[code]
    if args.dry_run and code == EXIT_OK:
        verdict = "DRY RUN DONE: every step is ready; nothing was written."
    if code != EXIT_OK:
        verdict += f" Details: {LOG_FILE}"
    screen.say(verdict)
    _save_log(world.root / LOG_FILE, screen)
    return code


def list_ports() -> list[PortInfo]:
    """Returns the serial ports of this PC, through pyserial (imported only here)."""
    tools = importlib.import_module("serial.tools.list_ports")
    return [PortInfo(item.device, item.vid, item.pid, item.description or "") for item in tools.comports()]


def run_command(command: list[str], timeout_s: float) -> RunResult:
    """Runs the flashing tool and returns its exit code and output. Never raises.

    command: the command line. timeout_s: seconds before it is stopped (then its text says "Timed out").
    Its output is read as UTF-8 on every PC (PYTHONUTF8).
    """
    try:
        done = subprocess.run(
            command, capture_output=True, timeout=timeout_s, env=dict(os.environ, PYTHONUTF8="1")
        )
    except subprocess.TimeoutExpired:
        return RunResult(EXIT_UNEXPECTED, "Timed out: the flashing tool did not finish in time")
    except OSError as error:
        return RunResult(EXIT_UNEXPECTED, f"the flashing tool did not start: {error}")
    return RunResult(done.returncode, (done.stdout + done.stderr).decode("utf-8", errors="replace"))


def has_module(name: str) -> bool:
    """Returns whether a Python package is installed, without importing it. name: the package."""
    return importlib.util.find_spec(name) is not None


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def _steps(args: argparse.Namespace, world: World, screen: Screen) -> int:
    """Runs the steps in order and returns the exit code; a step that stops raises FlashError."""
    if not world.has_module("esptool"):  # pyserial is one of its own requirements, so it comes with it
        return EXIT_SETUP
    choice = choose_port(world.list_ports(), args.port)
    for line in choice.lines:
        screen.say(line)
    if choice.code == EXIT_NO_BOARD:
        screen.note(DRIVER_NOTE)
    if choice.port is None:
        return choice.code
    screen.say(f"Board found on {choice.port}.")
    if args.dry_run:
        return _dry_run(args, world, screen, choice.port)
    image_sha256 = NOT_WRITTEN
    if not args.check_only:
        family = _read_family(world, screen, choice.port)
        image = _get_image(args, world, screen, family)
        _write(world, screen, family, choice.port, image)
        image_sha256 = hashlib.sha256(image.read_bytes()).hexdigest()
    record = check_board(choice.port, world.open_serial, world.sleep)
    if record is None:
        raise FlashError(EXIT_NO_ANSWER, NO_ANSWER)
    screen.say(f"Chip: {record.chip}")
    screen.say(f"Free memory: {record.free_heap} bytes")
    screen.say(f"Core version: {record.core} (build {record.build})")
    address = _wifi(world, screen, choice.port)
    facts = [f"Chip: {record.chip} (free memory {record.free_heap} bytes)"]
    facts.append(f"Core version: {record.core} (build {record.build})")
    facts.append(f"Firmware image SHA-256: {image_sha256}")
    return _board_check(world, screen, choice.port, address, facts)


def _board_check(
    world: World, screen: Screen, port: str, address: tuple[str, int] | None, facts: list[str]
) -> int:
    """Sends the stored lines to the PC's allocator, then to the board over the cable and over Wi-Fi
    when it joined; writes board-report.txt; shows one line per channel. Returns EXIT_OK when every
    answer was equal and within REPLY_LIMIT_S, else EXIT_DIFFERENT. facts: the report's lines about the
    board and its image."""
    screen.say("Checking the board's answers against the PC's, line by line (a minute or two) ...")
    lines = stream_lines(world.streams)
    process, source = world.pc_allocator()
    expected: list[str] = []
    try:
        for _, line in lines:
            process.transport.send_line(line)
            expected.append(process.transport.read_line(link.WAIT_FOR_ANSWER_S))
    finally:
        process.close()
    channels = [_cable_channel(world, port, lines, expected)]
    joined = "no"
    if address is not None:
        channels.append(_tcp_channel(world, address, lines, expected))
        joined = f"yes, address {address[0]} port {address[1]}"
    report = [f"Board report: the allocator on the ESP32 (sheet item 11, D35), by {Path(__file__).name}"]
    report += [f"Date: {time.strftime('%Y-%m-%d %H:%M')}", *facts, f"The PC's answers: {source}"]
    report.append("Stored streams: " + ", ".join(path.name for path in world.streams))
    report.append(channel_line(channels[0]))
    report.append(f"Wi-Fi joined: {joined}")
    for channel in channels[1:]:
        report.append(channel_line(channel))
    text = redact("\n".join(report) + "\n", screen.secrets)
    (world.root / REPORT_FILE).write_text(text, encoding="utf-8")
    for channel in channels:
        screen.say(channel_line(channel))
    for channel in channels:  # a channel with no difference answered every line, so it has times
        if channel.difference != "" or max(channel.times_s) >= REPLY_LIMIT_S:
            return EXIT_DIFFERENT
    return EXIT_OK


def _cable_channel(
    world: World, port: str, lines: list[tuple[str, str]], expected: list[str]
) -> ChannelReport:
    """Replays the stored lines over the USB cable and returns what the channel gave."""
    cable = _open(port, world.open_serial, world.sleep)
    if cable is None:
        return ChannelReport("USB cable", 0, len(lines), "the port could not be opened again", [])
    try:
        exchange(cable, INFO_MESSAGE, "info", ASK_TRIES, ASK_READS)  # the board listens again after a reopen
        return replay("USB cable", functools.partial(_cable_line, cable), lines, expected)
    finally:
        cable.close()


def _cable_line(cable: Any, line: str) -> str | None:
    """Sends one line over the open cable and returns the board's reply line, or None when no reply
    came in ASK_READS reads or the port broke. A reply may come in pieces; other text is skipped."""
    got = b""
    try:
        cable.write(line.encode("utf-8") + b"\n")
        for _ in range(ASK_READS):
            piece: bytes = cable.readline()
            got += piece
            if got.endswith(b"\n") and parse_reply(got) is not None:
                return got.decode("utf-8", errors="replace").rstrip("\r\n")
            if got.endswith(b"\n"):
                got = b""
    except OSError:
        return None
    return None


def _tcp_channel(
    world: World, address: tuple[str, int], lines: list[tuple[str, str]], expected: list[str]
) -> ChannelReport:
    """Replays the stored lines over the board's Wi-Fi TCP port and returns what the channel gave."""
    name = f"Wi-Fi TCP port {address[1]}"
    try:
        transport = world.open_tcp(address[0], address[1])
    except link.LinkError as error:
        return ChannelReport(name, 0, len(lines), f"no connection: {error}", [])
    try:
        return replay(name, functools.partial(_transport_line, transport), lines, expected)
    finally:
        transport.close()


def _transport_line(transport: Any, line: str) -> str | None:
    """Sends one line over a transport of sim/link.py and returns the reply, or None when none came."""
    try:
        transport.send_line(line)
        return str(transport.read_line(link.WAIT_FOR_ANSWER_S))
    except link.LinkError:
        return None


def _dry_run(args: argparse.Namespace, world: World, screen: Screen, port: str) -> int:
    """Reads the list of published images (or checks the --image file) and says what a real run would
    do on this port, touching no port. Returns EXIT_OK; raises FlashError as a real run would."""
    if args.image:
        if not Path(args.image).is_file():
            raise FlashError(EXIT_DOWNLOAD, [f"The file {args.image} was not found."])
        source = f"the file {args.image}"
    else:
        screen.note("the list of ready programs: " + _firmware_url(world))
        images = read_manifest(_firmware_url(world))
        chips = sorted(name for name, family in FAMILIES.items() if family in images)
        screen.say("The project's page has ready programs for: " + (", ".join(chips) or "no chip") + ".")
        source = "the project's page on the internet"
    screen.say(f"Dry run: would read the chip, get its program from {source},")
    screen.say("write it, send the Wi-Fi details if they are set up, and check its answers against the PC's.")
    screen.note("would run: " + " ".join(chip_id_command(world.python, port)))
    image = args.image or "<image>"
    baud, reset = WRITE_TRIES[0]
    screen.note("would run: " + " ".join(write_command(world.python, "<chip>", port, baud, image, reset)))
    details, problem = read_wifi_file(world.root / WIFI_FILE)
    screen.say(f"Wi-Fi: {problem}" if details is None else f"Wi-Fi: set up for the network {details.name}.")
    return EXIT_OK


def _read_family(world: World, screen: Screen, port: str) -> str:
    """Reads the board's chip with the flashing tool and returns its image family; raises FlashError."""
    screen.say(f"{READING} ...")
    result = _run(world, screen, chip_id_command(world.python, port), CHIP_TIMEOUT_S)
    if result.code != 0:
        first = "The board's chip type could not be read, so nothing was written."
        raise FlashError(EXIT_NO_READ, [first, *advice(failure_kind(result.text), world.platform)])
    family, name = chip_family(result.text)
    if family is None:
        words = f"The board has {name or 'an unknown chip'}: there is no image for this chip yet (only ESP32,"
        raise FlashError(EXIT_NO_IMAGE, [words + " ESP32-S3 and ESP32-C3)."])
    screen.say(f"The board has an {name} chip.")
    return family


def _get_image(args: argparse.Namespace, world: World, screen: Screen, family: str) -> Path:
    """Returns the image to write: the --image file, or the downloaded and checked one."""
    if args.image:
        if not Path(args.image).is_file():
            raise FlashError(EXIT_DOWNLOAD, [f"The file {args.image} was not found."])
        return Path(args.image)
    screen.say("Downloading the ready program for this chip ...")
    return fetch_image(family, _firmware_url(world), world.root / "build" / "firmware")


def _write(world: World, screen: Screen, family: str, port: str, image: Path) -> None:
    """Writes the image, once more at the slower speed after a failure; raises FlashError when both fail."""
    text = ""
    for number, (baud, reset) in enumerate(WRITE_TRIES):
        if number == 0:
            screen.say(f"{WRITING} to the board (up to two minutes) ...")
        else:
            screen.say(f"Trying again at {baud} bits per second ...")
        command = write_command(world.python, family, port, baud, str(image), reset)
        result = _run(world, screen, command, WRITE_TIMEOUT_S)
        if result.code == 0:
            return
        text = result.text
    first = "Writing the program to the board failed."
    raise FlashError(EXIT_WRITE, [first, *advice(failure_kind(text), world.platform)])


def _wifi(world: World, screen: Screen, port: str) -> tuple[str, int] | None:
    """Sends the Wi-Fi details when wifi.local.txt exists, says the result, keeps the address, and
    returns it as (host, TCP port); None when the board did not join a network."""
    details, problem = read_wifi_file(world.root / WIFI_FILE)
    if details is None:
        screen.say(f"Wi-Fi: {problem}")
        return None
    screen.secrets.extend([details.password, json.dumps(details.password)[1:-1]])  # also its JSON spelling
    screen.say(f"Wi-Fi: sending the details of the network {details.name} (up to 20 seconds) ...")
    address, problem = send_wifi(port, details, world.open_serial, world.sleep)
    if address is None:
        screen.say(f"Wi-Fi: {problem}")
        return None
    screen.say(f"Wi-Fi: connected, address {address[0]} port {address[1]}")
    (world.root / ADDRESS_FILE).write_text(f"tcp://{address[0]}:{address[1]}\n", encoding="utf-8")
    return address


def _run(world: World, screen: Screen, command: list[str], timeout_s: float) -> RunResult:
    """Runs the flashing tool through the World, and keeps its command and output in the log."""
    screen.note("the flashing tool: " + " ".join(command))
    result = world.run(command, timeout_s)
    screen.note(f"exit code {result.code}:\n{result.text}")
    return result


def _download(url: str, limit: int) -> bytes:
    """Returns at most `limit` bytes from an address; raises FlashError(EXIT_DOWNLOAD) in plain words."""
    try:
        with urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT_S) as answer:
            data: bytes = answer.read(limit)
    except urllib.error.HTTPError as error:  # the site answered: no such file (404), or busy
        lines = NOT_PUBLISHED if error.code == HTTP_NOT_FOUND else SITE_PROBLEM
        raise FlashError(EXIT_DOWNLOAD, lines, f"{url}: {error}") from None
    except (OSError, ValueError) as error:  # no answer (URLError is an OSError); a bad address a ValueError
        raise FlashError(EXIT_DOWNLOAD, NO_NETWORK, f"{url}: {error}") from None
    return data


def _open(port: str, opener: SerialOpener, sleep: Pause) -> Any:
    """Opens the port, trying OPEN_TRIES times while the board restarts. Returns None if it never opens."""
    for _ in range(OPEN_TRIES):
        try:
            return opener(port, BOARD_BAUD)
        except OSError:
            sleep(OPEN_PAUSE_S)
    return None


def _firmware_url(world: World) -> str:
    """Returns the address of the published images: EX3_FIRMWARE_URL, or the repo's firmware branch."""
    return world.env.get("EX3_FIRMWARE_URL") or FIRMWARE_URL


def _save_log(path: Path, screen: Screen) -> None:
    """Writes the log of the run, filtered once more; a folder that cannot be written is skipped."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(redact("\n".join(screen.log_lines) + "\n", screen.secrets), encoding="utf-8")
    except OSError:
        return


def _parse_arguments(argv: list[str] | None) -> argparse.Namespace:
    """Returns the command-line options. argv: the arguments, or None for the real command line."""
    parser = argparse.ArgumentParser(description="Writes the firmware to the board and checks it.")
    parser.add_argument("--port", help="which board, when more than one is plugged in")
    parser.add_argument("--image", help="write this local image as it is, instead of downloading one")
    parser.add_argument("--dry-run", action="store_true", help="say what would be done; touch no port")
    parser.add_argument("--check-only", action="store_true", help="write nothing; only check the answers")
    parser.add_argument("--write-manifest", metavar="FOLDER", help="CI: list the merged images of FOLDER")
    return parser.parse_args(argv)


if __name__ == "__main__":
    sys.exit(main())
