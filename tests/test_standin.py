"""Tests of the allocator's PC stand-in (allocator/host/standin.c): the C core behind TCP and behind stdio.

The stand-in is built here with every warning as an error (EX3_SANITIZE=1 adds the sanitizers), started
as its own process, and talked to exactly as the simulator will: one line out, one line back.
Least added time is checked here against the simulator and the prototype too (checks P3 and P5, M2b):
the cases of tests/test_lat.py, with the C core choosing and explaining in place of the twin.
The bad lines come from tests/vectors/bad_lines.jsonl (tests/vectors/README.md explains the file).

Run: python -m pytest tests/test_standin.py
     EX3_SANITIZE=1 python -m pytest tests/test_standin.py
"""

from __future__ import annotations

import json
import queue
import socket
import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
import test_lat

from allocator.twin.protocol import TwinAllocator
from sim import contract_io
from sim.model import Request
from tools import c_build

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
CORE_DIR = REPO_ROOT / "allocator" / "core"
STANDIN_SOURCE = REPO_ROOT / "allocator" / "host" / "standin.c"
BAD_LINES_FILE = REPO_ROOT / "tests" / "vectors" / "bad_lines.jsonl"
BAD_UTF8_FILE = REPO_ROOT / "tests" / "vectors" / "bad_utf8.jsonl"  # lines whose bytes are not UTF-8
EXAMPLE_CONFIG = REPO_ROOT / "contract" / "example.config.json"

MODES = ("tcp", "stdio")  # the two ways the stand-in talks
WAIT_FOR_ANSWER_S = 5.0  # the allocator must answer within this many seconds (PLAN I1)
LINE_LIMIT_BYTES = 16384  # longest line, its newline included (PLAN D18)
ALLOCATOR_BUDGET_BYTES = 72 * 1024  # the whole Allocator object (PLAN D18)
ROUND_TRIPS = 200  # request round trips in the speed check (PLAN M1)
WORST_ROUND_TRIP_S = 0.050  # the slowest of them must stay under this (proves TCP_NODELAY)
SPEED_ATTEMPTS = 3  # a busy test machine can stall once; the best of this many runs counts
MIN_BAD_LINES = 40  # the stored bad lines must be at least this many
MIN_ROWS_PER_RULE = 2  # every rule is covered more than once
RULES = ("V1", "V2", "V3", "V4", "V5", "V6", "V7", "V8", "V9", "V10", "V11", "V12")
RULE_MADE_BY_THE_TEST = "V8"  # a line that is too long is built here, not stored
USAGE_EXIT_CODE = 2  # what the stand-in returns for wrong arguments
BROKEN_EXIT_CODE = 1  # what the stand-in returns when the other side hangs up early
HANG_UP_LINES = 3000  # info lines sent before hanging up: far more replies than a socket buffer holds
ACK: dict[str, Any] = {"type": "ack", "body": {}}
BIG_ELEVATORS = 16  # the most elevators a building may have (LIMIT_ELEVATORS)
BIG_ID_BYTES = 31  # the longest id there may be (LIMIT_ID_BYTES)
BIG_TOP_FLOOR = 127  # floors 0 to 127: the widest building there may be (LIMIT_FLOORS)
BIG_REQUESTS = 70  # open trips of the full-page test: more than one page
BIG_GAP_S = 0.001  # the requests of that test come this far apart, so every time has many digits
INEXACT_PERSONS = 9  # a report of 9 persons and 1000 kg: 1000 / 9 is not exact in binary
INEXACT_LOAD_KG = 1000.0
# A weight limit between one passenger of 1000 / 9 kg and one of 1000 * (1 / 9) kg, less EPS: with the
# right division the passenger does not fit, with the reordered one it does.
EDGE_WEIGHT_KG = 111.1111111101111

# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def message(kind: str, body: object) -> bytes:
    """Returns one message line, without its newline.

    kind: the message type. body: the message body.
    """
    return json.dumps({"type": kind, "body": body}, separators=(",", ":")).encode("utf-8")


def request_line(request_id: str, time_s: float, src: int, dst: int) -> bytes:
    """Returns a `request` line.

    request_id: the id. time_s: seconds since the start. src, dst: floors.
    """
    return message("request", {"request_id": request_id, "time_s": time_s, "src": src, "dst": dst})


def state_line(elevator_id: str, time_s: float, floor: int, queue_floors: list[int]) -> bytes:
    """Returns a `state` line for an empty elevator.

    elevator_id: the elevator. time_s: seconds. floor: its reported floor. queue_floors: its planned stops.
    """
    body = {
        "elevator_id": elevator_id,
        "time_s": time_s,
        "floor": floor,
        "queue": queue_floors,
        "persons": 0,
        "load_kg": 0.0,
    }
    return message("state", body)


CONFIG_LINE = message("config", json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8")))
R1_LINE = request_line("R1", 3.1, 0, 7)  # the contract's example request; the bad lines come after it
PROBE_LINE = request_line("P", 3.1, 12, 0)  # a valid request for after a bad line: E2 is the nearest
INFO_LINE = message("info", {})


class Standin:
    """One running stand-in and the way to talk to it, a line at a time."""

    def __init__(self, binary: Path, mode: str) -> None:
        """Starts the stand-in.

        binary: the built program. mode: "tcp" or "stdio".
        """
        self.mode = mode
        self.connection: socket.socket | None = None
        self.received = b""  # TCP bytes that arrived and were not handed out yet
        self.lines: queue.Queue[bytes] = (
            queue.Queue()
        )  # stdio: the lines the program printed; b"" marks the end
        if mode == "tcp":
            self.process = subprocess.Popen([str(binary), "--port", "0"], stdout=subprocess.PIPE)
            assert self.process.stdout is not None
            first_line = self.process.stdout.readline().split()
            assert first_line[:1] == [b"PORT"], f"the stand-in did not print its port: {first_line!r}"
            address = ("127.0.0.1", int(first_line[1]))
            self.connection = socket.create_connection(address, timeout=WAIT_FOR_ANSWER_S)
            self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        else:
            self.process = subprocess.Popen(
                [str(binary), "--stdio"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
            )
            threading.Thread(target=self._collect_lines, daemon=True).start()

    def _collect_lines(self) -> None:
        """Moves every line the program prints into the queue, so that reading can have a time limit."""
        assert self.process.stdout is not None
        for line in self.process.stdout:
            self.lines.put(line)
        self.lines.put(b"")

    def send(self, data: bytes) -> None:
        """Sends raw bytes, exactly as given.

        data: the bytes; a line needs its newline.
        """
        if self.connection is not None:
            self.connection.sendall(data)
        else:
            assert self.process.stdin is not None
            self.process.stdin.write(data)
            self.process.stdin.flush()

    def read_reply(self) -> bytes:
        """Returns the next reply line without its newline; fails after WAIT_FOR_ANSWER_S s of silence."""
        if self.connection is None:
            line = self.lines.get(timeout=WAIT_FOR_ANSWER_S)
            assert line.endswith(b"\n"), f"the stand-in ended instead of answering: {line!r}"
            return line[:-1]
        while b"\n" not in self.received:
            chunk = self.connection.recv(4096)
            assert chunk != b"", "the stand-in closed the connection instead of answering"
            self.received += chunk
        line, _, self.received = self.received.partition(b"\n")
        return line

    def ask(self, line: bytes) -> bytes:
        """Sends one line and returns its reply, both without the newline.

        line: the message line.
        """
        self.send(line + b"\n")
        return self.read_reply()

    def ask_json(self, line: bytes) -> dict[str, Any]:
        """Sends one line and returns its reply as parsed JSON.

        line: the message line.
        """
        reply: dict[str, Any] = json.loads(self.ask(line))
        return reply

    def finish(self) -> tuple[bytes, int]:
        """Closes our side and waits for the program to end.

        Returns the bytes the program still sent (none are expected) and its exit code.
        """
        left = self.received
        if self.connection is not None:
            self.connection.shutdown(socket.SHUT_WR)
            chunk = self.connection.recv(4096)
            while chunk != b"":
                left += chunk
                chunk = self.connection.recv(4096)
            self.connection.close()
        else:
            assert self.process.stdin is not None
            self.process.stdin.close()
            line = self.lines.get(timeout=WAIT_FOR_ANSWER_S)
            while line != b"":
                left += line
                line = self.lines.get(timeout=WAIT_FOR_ANSWER_S)
        return left, self.process.wait(timeout=WAIT_FOR_ANSWER_S)

    def stop(self) -> None:
        """Ends the program for sure and frees its pipes; safe to call twice."""
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait()
        for pipe in (self.process.stdin, self.process.stdout):
            if pipe is not None:
                pipe.close()


@pytest.fixture(scope="module")
def standin_binary() -> Path:
    """Returns the path of the stand-in, built once for this file from standin.c and the whole core."""
    sources = [STANDIN_SOURCE, *sorted(CORE_DIR.glob("*.c"))]
    return c_build.build(sources, "standin", include_dirs=[CORE_DIR], libs=c_build.SOCKET_LIBS).output


@contextmanager
def running(binary: Path, mode: str) -> Iterator[Standin]:
    """Runs a stand-in for one block of a test.

    binary: the built program. mode: "tcp" or "stdio".
    At the end the stand-in must have sent nothing more and must exit with code 0.
    """
    standin = Standin(binary, mode)
    try:
        yield standin
        left, exit_code = standin.finish()
        assert left == b"", f"the stand-in sent more than one reply per line: {left!r}"
        assert exit_code == 0, f"the stand-in ended with exit code {exit_code}"
    finally:
        standin.stop()


def load_bad_lines() -> list[dict[str, Any]]:
    """Returns the rows of tests/vectors/bad_lines.jsonl, in file order."""
    text = BAD_LINES_FILE.read_text(encoding="utf-8")
    return [json.loads(row) for row in text.splitlines()]


def is_error(reply: bytes) -> bool:
    """Tells whether a reply line is an `error` with plain words in it.

    reply: the reply line.
    """
    parsed = json.loads(reply)
    words = parsed.get("body", {}).get("message")
    return parsed.get("type") == "error" and isinstance(words, str) and words != ""


def padded(line: bytes, length: int) -> bytes:
    """Returns a line made longer with spaces at its end.

    line: the message line. length: the wanted length in bytes, without the newline.
    """
    return line + b" " * (length - len(line))


# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


def test_tc_net_4_standin_answers_config_state_request_over_tcp(standin_binary: Path) -> None:
    """TC-NET-4: over local TCP the stand-in acks config and state and gives the example request to E1."""
    with running(standin_binary, "tcp") as standin:
        assert standin.ask_json(CONFIG_LINE) == ACK
        assert standin.ask_json(state_line("E1", 3.1, 0, [])) == ACK
        assert standin.ask_json(state_line("E2", 3.1, 10, [])) == ACK
        expected = {"type": "response", "body": {"request_id": "R1", "elevator_id": "E1"}}
        assert standin.ask_json(R1_LINE) == expected
        info = standin.ask_json(INFO_LINE)
        assert info["type"] == "info"
        assert info["body"]["core"] == 1
        assert info["body"]["build"] == "pc"
        assert info["body"]["method"] == "least_added_time"  # the default after a config (M2b)
        assert 0 < info["body"]["memory"]["allocator_bytes"] <= ALLOCATOR_BUDGET_BYTES
        assert info["body"]["limits"]["line_bytes"] == LINE_LIMIT_BYTES


def test_tc_net_5_stdio_mode_gives_the_same_replies_as_tcp(standin_binary: Path) -> None:
    """TC-NET-5: the same lines get the same reply bytes over stdio and over TCP; `predict` answers (M2a),
    `explain` answers with its first page, and an `explain` without "from" is an error (M2b)."""
    lines = [
        INFO_LINE,
        R1_LINE,  # before the config: an error
        CONFIG_LINE,
        message("method", {"name": "nearest_elevator"}),
        message("service", {"elevator_id": "E2", "time_s": 0.0, "in_service": False}),
        state_line("E1", 1.5, 4, [9]),
        request_line("A", 2.0, 12, 0),
        message("service", {"elevator_id": "E2", "time_s": 2.5, "in_service": True}),
        request_line("B", 3.0, 12, 0),
        b"not json at all",
        request_line("C", 3.0, 7, 7),
        message("predict", {"from": 0}),
        message("explain", {"from": 0}),
        message("explain", {}),
        INFO_LINE + b"\r",
    ]
    replies: dict[str, list[bytes]] = {}
    for mode in MODES:
        with running(standin_binary, mode) as standin:
            replies[mode] = [standin.ask(line) for line in lines]
    assert replies["stdio"] == replies["tcp"]
    kinds = [json.loads(reply)["type"] for reply in replies["tcp"]]
    assert kinds == [
        "info",
        "error",
        "ack",
        "ack",
        "ack",
        "ack",
        "response",
        "ack",
        "response",
        "error",
        "error",
        "prediction",
        "explanation",
        "error",
        "info",
    ]
    assert json.loads(replies["tcp"][6])["body"] == {"request_id": "A", "elevator_id": "E1"}
    assert json.loads(replies["tcp"][8])["body"] == {"request_id": "B", "elevator_id": "E2"}
    assert json.loads(replies["tcp"][12])["body"]["chosen"] == "E2"  # B, under Nearest elevator
    assert "lacks a key" in json.loads(replies["tcp"][13])["body"]["message"]


def test_tc_net_6_bad_lines_file_is_well_formed() -> None:
    """TC-NET-6: the stored bad lines: at least 40, the four keys, every rule but V8 more than once."""
    rows = load_bad_lines()
    assert len(rows) >= MIN_BAD_LINES
    for number, row in enumerate(rows, start=1):
        assert list(row) == ["rule", "why", "line", "needs_config"], f"row {number}: {list(row)}"
        assert row["rule"] in RULES, f"row {number}"
        assert isinstance(row["why"], str) and row["why"] != "", f"row {number}"
        assert isinstance(row["line"], str) and "\n" not in row["line"], f"row {number}"
        assert isinstance(row["needs_config"], bool), f"row {number}"
        assert len(row["line"].encode("utf-8")) < LINE_LIMIT_BYTES, f"row {number}"
    for rule in RULES:
        count = len([row for row in rows if row["rule"] == rule])
        if rule == RULE_MADE_BY_THE_TEST:
            assert count == 0
        else:
            assert count >= MIN_ROWS_PER_RULE, f"rule {rule} has {count} rows"
    assert len({row["line"] for row in rows}) == len(rows), "a bad line is stored twice"
    assert any(not row["needs_config"] for row in rows)


@pytest.mark.parametrize("mode", MODES)
def test_tc_net_7_every_bad_line_gets_one_error_and_changes_nothing(standin_binary: Path, mode: str) -> None:
    """TC-NET-7: each stored bad line gets one error; a valid request after it is answered as by a stand-in
    that got the same valid lines and no bad line. Under Least added time each probe is a real new request
    that changes the plan, so the clean stand-in gets a probe for every probe of the other."""
    rows = load_bad_lines()
    with_config = [row for row in rows if row["needs_config"]]
    with running(standin_binary, mode) as clean:  # a stand-in that never sees a bad line
        assert clean.ask_json(CONFIG_LINE) == ACK
        expected_r1 = clean.ask(R1_LINE)
        expected_probes = [clean.ask(PROBE_LINE) for _ in with_config]
        expected_info = clean.ask(INFO_LINE)
    assert json.loads(expected_probes[0])["body"] == {"request_id": "P", "elevator_id": "E2"}
    with running(standin_binary, mode) as standin:
        for row in rows:
            if not row["needs_config"]:
                reply = standin.ask(row["line"].encode("utf-8"))
                assert is_error(reply), f"{row['rule']} {row['why']}: {reply!r}"
        assert standin.ask_json(CONFIG_LINE) == ACK
        assert standin.ask(R1_LINE) == expected_r1
        for row, expected_probe in zip(with_config, expected_probes, strict=True):
            reply = standin.ask(row["line"].encode("utf-8"))
            assert is_error(reply), f"{row['rule']} {row['why']}: {reply!r}"
            assert standin.ask(PROBE_LINE) == expected_probe, f"after {row['rule']} {row['why']}"
        assert standin.ask(INFO_LINE) == expected_info


@pytest.mark.parametrize("mode", MODES)
def test_tc_net_8_a_line_that_is_too_long_gets_one_error(standin_binary: Path, mode: str) -> None:
    """TC-NET-8: 16,383 bytes and a newline are read; a longer line gets one error, the next an answer."""
    with running(standin_binary, mode) as standin:
        assert standin.ask_json(padded(CONFIG_LINE, LINE_LIMIT_BYTES - 1)) == ACK
        expected_probe = standin.ask(PROBE_LINE)
        for length in (LINE_LIMIT_BYTES, LINE_LIMIT_BYTES + 1, 3 * LINE_LIMIT_BYTES + 7):
            reply = standin.ask_json(padded(CONFIG_LINE, length))
            assert reply == {"type": "error", "body": {"message": "line too long"}}, f"{length} bytes"
            assert standin.ask(PROBE_LINE) == expected_probe, f"after {length} bytes"
        assert is_error(standin.ask(b"x" * (LINE_LIMIT_BYTES - 1)))  # long enough to read, and not JSON
        assert standin.ask(PROBE_LINE) == expected_probe


def test_tc_net_9_split_and_glued_lines_over_tcp(standin_binary: Path) -> None:
    """TC-NET-9: three lines in one packet get three replies in order; one line in three packets gets one."""
    with running(standin_binary, "tcp") as standin:
        standin.send(CONFIG_LINE + b"\n" + R1_LINE + b"\n" + INFO_LINE + b"\n")
        kinds = [json.loads(standin.read_reply())["type"] for _ in range(3)]
        assert kinds == ["ack", "response", "info"]
        probe = PROBE_LINE + b"\n"
        for piece in (probe[:1], probe[1:40], probe[40:]):
            standin.send(piece)
            time.sleep(0.05)  # lets the piece travel alone
        assert json.loads(standin.read_reply())["body"] == {"request_id": "P", "elevator_id": "E2"}
        standin.send(b"\n\n")  # two empty lines are two bad lines
        assert is_error(standin.read_reply())
        assert is_error(standin.read_reply())


def test_tc_net_10_request_round_trips_are_fast(standin_binary: Path) -> None:
    """TC-NET-10: 200 request round trips over local TCP: the slowest is under 50 ms (TCP_NODELAY)."""
    worst_of_each_attempt: list[float] = []
    for _ in range(SPEED_ATTEMPTS):
        with running(standin_binary, "tcp") as standin:
            assert standin.ask_json(CONFIG_LINE) == ACK
            worst = 0.0
            for number in range(ROUND_TRIPS):
                line = request_line(f"R{number}", float(number), 0, 7)
                started = time.perf_counter()
                reply = standin.ask(line)
                worst = max(worst, time.perf_counter() - started)
                assert json.loads(reply)["body"]["elevator_id"] == "E1"
            worst_of_each_attempt.append(worst)
        if worst < WORST_ROUND_TRIP_S:
            break
    print(f"worst round trip: {min(worst_of_each_attempt) * 1000:.2f} ms")
    assert min(worst_of_each_attempt) < WORST_ROUND_TRIP_S, worst_of_each_attempt


def test_tc_net_11_wrong_arguments_and_end_of_input(standin_binary: Path) -> None:
    """TC-NET-11: wrong arguments give a usage line and code 2; stdio ends with code 0 at end of input."""
    for arguments in (
        [],
        ["--port"],
        ["--port", "abc"],
        ["--port", "70000"],
        ["--port", "-1"],
        ["--stdio", "x"],
        ["0"],
    ):
        done = subprocess.run(
            [str(standin_binary), *arguments],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=WAIT_FOR_ANSWER_S,
            check=False,
        )
        assert done.returncode == USAGE_EXIT_CODE, arguments
        assert done.stdout == b"", arguments
        assert b"standin --port" in done.stderr and b"--stdio" in done.stderr, arguments
    for given, expected_replies in ((b"", 0), (INFO_LINE + b"\n", 1), (INFO_LINE + b"\n" + INFO_LINE, 1)):
        done = subprocess.run(
            [str(standin_binary), "--stdio"],
            input=given,
            capture_output=True,
            timeout=WAIT_FOR_ANSWER_S,
            check=False,
        )
        assert done.returncode == 0, given
        assert done.stdout.count(b"\n") == expected_replies, (
            given
        )  # a last line without a newline is not a line


def test_tc_net_40_config_with_escapes_in_the_texts_that_are_dropped(standin_binary: Path) -> None:
    """TC-NET-40: name, address, timezone and notes may hold any JSON escape, as json.dumps writes them."""
    texts = [
        'Migdal "Ariel"',
        "line1\nline2",
        "C:\\x",
        "Asia/Jerusalem\t",
        "\u05de\u05d2\u05d3\u05dc",
        "a/b\x00",
    ]
    config = json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
    for mode in MODES:
        with running(standin_binary, mode) as standin:
            for text in texts:
                building = config["building"]
                building["name"] = text
                building["address"] = text
                building["metadata"]["timezone"] = text
                building["metadata"]["notes"] = text
                for ensure_ascii in (True, False):
                    line = json.dumps({"type": "config", "body": config}, ensure_ascii=ensure_ascii)
                    assert standin.ask_json(line.encode("utf-8")) == ACK, f"{mode}: {line[:120]}"
            expected = {"type": "response", "body": {"request_id": "R1", "elevator_id": "E1"}}
            assert standin.ask_json(R1_LINE) == expected


@pytest.mark.parametrize("mode", MODES)
def test_tc_net_41_a_client_that_hangs_up_early_gives_exit_code_1(standin_binary: Path, mode: str) -> None:
    """TC-NET-41: the other side hangs up while replies are still due: exit code 1, not a signal."""
    lines = CONFIG_LINE + b"\n" + (INFO_LINE + b"\n") * HANG_UP_LINES
    if mode == "tcp":
        process = subprocess.Popen([str(standin_binary), "--port", "0"], stdout=subprocess.PIPE)
        assert process.stdout is not None
        port = int(process.stdout.readline().split()[1])
        with socket.create_connection(("127.0.0.1", port), timeout=WAIT_FOR_ANSWER_S) as connection:
            connection.sendall(lines)  # closed without reading a single reply
    else:
        process = subprocess.Popen(
            [str(standin_binary), "--stdio"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
        )
        assert process.stdin is not None and process.stdout is not None
        process.stdout.close()  # nobody will ever read a reply
        try:
            process.stdin.write(lines)
            process.stdin.close()
        except BrokenPipeError:
            pass  # the stand-in already ended, as it should
    try:
        exit_code = process.wait(timeout=WAIT_FOR_ANSWER_S)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    assert exit_code == BROKEN_EXIT_CODE, f"{mode}: exit code {exit_code}"


@pytest.mark.parametrize("mode", MODES)
def test_tc_net_42_lines_that_are_not_utf8_are_refused(standin_binary: Path, mode: str) -> None:
    """TC-NET-42: every line of tests/vectors/bad_utf8.jsonl gets one error and changes nothing."""
    rows = [json.loads(row) for row in BAD_UTF8_FILE.read_text(encoding="utf-8").splitlines()]
    assert len(rows) >= MIN_ROWS_PER_RULE
    with running(standin_binary, mode) as standin:
        assert standin.ask_json(CONFIG_LINE) == ACK
        assert json.loads(standin.ask(R1_LINE))["type"] == "response"
        expected_probe = standin.ask(PROBE_LINE)
        for row in rows:
            assert list(row) == ["rule", "why", "hex", "needs_config"], row
            line = bytes.fromhex(row["hex"])
            with pytest.raises(UnicodeDecodeError):
                line.decode("utf-8")
            reply = standin.ask(line)
            assert reply.decode("utf-8") != "", row["why"]  # the reply itself is always UTF-8
            assert is_error(reply), f"{row['why']}: {reply!r}"
            assert standin.ask(PROBE_LINE) == expected_probe, f"after {row['why']}"


def _standin_equals_twin(binary: Path, lines: list[bytes]) -> list[dict[str, Any]]:
    """Sends the same lines to the stand-in and to a twin in this process; their replies must be equal
    after parsing: types, texts, whole numbers and every float to the bit (check P6).

    binary: the built stand-in. lines: the message lines. Returns the stand-in's replies, parsed.
    """
    twin = TwinAllocator()
    expected = [json.loads(twin.handle_line(line.decode("utf-8"))) for line in lines]
    with running(binary, "stdio") as standin:
        got = [standin.ask_json(line) for line in lines]
    assert got == expected
    return got


def _big_config_line() -> bytes:
    """Returns a `config` line of the largest building the limits allow: 16 elevators with 31-byte ids,
    floors 0 to 127, boarding std 0."""
    elevators = []
    for index in range(BIG_ELEVATORS):
        elevator_id = f"E{index:02d}".ljust(BIG_ID_BYTES, "x")
        elevators.append(
            {
                "id": elevator_id,
                "floors": {"min": 0, "max": BIG_TOP_FLOOR},
                "initial_floor": 0,
                "max_weight_kg": 1000,
                "max_persons": 13,
                "door_open_s": 2.0,
                "door_close_s": 2.5,
                "max_speed_floors_per_s": 0.8,
                "acceleration_floors_per_s2": 0.3,
                "boarding_time_s": {"mean": 1.2, "std": 0.0, "min": 0.3},
            }
        )
    building = {"name": "Big", "floors": {"min": 0, "max": BIG_TOP_FLOOR}, "elevators": elevators}
    return message("config", {"seed": 1, "building": building})


def test_tc_net_43_a_full_predict_page_fits_the_reply_limit(standin_binary: Path) -> None:
    """TC-NET-43: on the largest building (16 elevators, 31-byte ids) with 70 open trips, the first
    `predict` page is a `prediction` that fits LIMIT_REPLY_BYTES, the reply buffer of the board, so that
    the board answers every line the PC stand-in answers (check P6, and M4's board-check)."""
    with running(standin_binary, "stdio") as standin:
        limits = standin.ask_json(INFO_LINE)["body"]["limits"]
        assert standin.ask_json(_big_config_line()) == ACK
        for index in range(BIG_REQUESTS):
            line = request_line(f"R{index}", 1.0 + index * BIG_GAP_S, 0, index % BIG_TOP_FLOOR + 1)
            assert standin.ask_json(line)["type"] == "response"
        reply = standin.ask(message("predict", {"from": 0}))
    body = json.loads(reply)["body"]
    print(f"first predict page: {len(reply) + 1} bytes; limit {limits['reply_bytes']}")
    assert len(body["trips"]) == limits["predict_page"]
    assert body["next"] == limits["predict_page"]
    assert len(reply) + 1 <= limits["reply_bytes"]  # the newline counts too


def test_tc_net_44_an_inexact_passenger_weight_is_the_twins_to_the_bit(standin_binary: Path) -> None:
    """TC-NET-44: a report of 9 persons and 1000 kg measures 1000 / 9 kg a passenger, a division that is
    not exact. E1's weight limit lies between that weight and the one a reordered division (1000 * (1/9))
    gives, so the last bit decides whether R1 fits: it does not, and the stand-in's forecast equals the
    twin's (P6). A C-only reorder of the division (found by the M2a review) fails here."""
    raw = json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
    e1 = raw["building"]["elevators"][0]
    e1["max_weight_kg"] = EDGE_WEIGHT_KG
    e1["boarding_time_s"]["std"] = 0.0
    raw["building"]["elevators"] = [e1]
    state = json.loads(state_line("E1", 0.5, 0, []))["body"]
    state["persons"] = INEXACT_PERSONS
    state["load_kg"] = INEXACT_LOAD_KG
    lines = [message("config", raw), message("state", state), R1_LINE, message("predict", {"from": 0})]
    got = _standin_equals_twin(standin_binary, lines)
    row = got[3]["body"]["trips"][0]
    assert row["number"] == 1 and row["pickup_s"] is None and row["dropoff_s"] is None


@pytest.mark.parametrize("close_s", [2.5, 0.0])
def test_tc_net_45_doors_that_open_in_no_time_give_no_early_replay(
    standin_binary: Path, close_s: float
) -> None:
    """TC-NET-45: E1 alone with door_open_s 0 and door_close_s 2.5 or 0 (the schema allows 0), std 0:
    R1 at 3.10 from 0 to 7 starts a stop at E1's own floor, R2 at 3.50 from 4 to 9 follows. The stop
    was begun by R1's assignment, so its replay runs the doors-open event after R1 joined the line:
    pickup 3.10, early_replays 0 at std 0 (BUILD_SPEC 7, found by the M2a review), and the stand-in's
    forecasts equal the twin's."""
    raw = json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
    e1 = raw["building"]["elevators"][0]
    e1["door_open_s"] = 0.0
    e1["door_close_s"] = close_s
    e1["boarding_time_s"]["std"] = 0.0
    raw["building"]["elevators"] = [e1]
    predict = message("predict", {"from": 0})
    lines = [message("config", raw), R1_LINE, predict, request_line("R2", 3.5, 4, 9), predict]
    got = _standin_equals_twin(standin_binary, lines)
    for index in (2, 4):
        assert got[index]["body"]["trips"][0]["pickup_s"] == 3.1
        assert got[index]["body"]["counters"]["early_replays"] == 0


# ---------------------------------------------------------------------------
# TESTS: Least added time in the C core, against the simulator and the prototype (P3, P5)
# ---------------------------------------------------------------------------


class StandinLines(TwinAllocator):
    """Answers every line by a running stand-in instead of the twin: the twin's shell, the C core's replies.

    standin: the running stand-in; set before the first line.
    """

    def __init__(self) -> None:
        """Makes the shell; its stand-in is set by the class that uses it."""
        super().__init__()
        self.standin: Standin | None = None

    def handle_line(self, line: str) -> str:
        """Returns the stand-in's reply to one line, without its newline. line: the message line."""
        assert self.standin is not None
        return self.standin.ask(line.encode("utf-8")).decode("utf-8")


class ExplainingStandin(test_lat.ExplainingTwin, StandinLines):
    """test_lat.ExplainingTwin with the stand-in behind it: the class order puts StandinLines right under
    ExplainingTwin, so its notes (every `explain` page and `info` after every response) come from C."""

    def __init__(self, standin: Standin) -> None:
        """Makes the explaining shell around a running stand-in. standin: the stand-in."""
        super().__init__()
        self.standin = standin


@pytest.mark.parametrize("kind", ["example", "zero_doors", "skipping"])
def test_tc_net_46_every_cost_of_the_c_core_equals_a_replay(standin_binary: Path, kind: str) -> None:
    """TC-NET-46: check P3 with the C core choosing (TC-LAT-13 on the stand-in): std 0, nobody left behind;
    for every request i and candidate e, explain's cost equals (D1[i] - t_i) plus the sum over earlier
    passengers of (D1[k] - D0[k]), the simulation of requests 1 to i-1 (D0) and the same with request i
    forced onto e (D1); explain's pickup is D1's; the answer is the winner by the tie rules on these
    numbers. The same three buildings and seeded requests as TC-LAT-13."""
    config = test_lat.p3_building(kind)
    requests = test_lat.seeded_requests(config, 3, test_lat.P3_REQUESTS, test_lat.P3_GAPS_S)
    with running(standin_binary, "stdio") as standin:
        recording, explaining = test_lat.run(config, requests, twin=ExplainingStandin(standin))
        assert standin.ask_json(INFO_LINE)["body"]["build"] == "pc"  # the C core answered, not the twin
    assert all(p.left_s is None for p in recording.passengers)
    answers = [p.elevator for p in recording.passengers]
    several = 0
    for i in range(1, len(requests) + 1):
        t_i = requests[i - 1].time_s
        before = test_lat.dropoffs(config, requests[: i - 1], answers[: i - 1]) if i > 1 else {}
        costs: list[float] = []
        pickups: list[float] = []
        for row in explaining.explains[i - 1]:
            after = test_lat.dropoffs(config, requests[:i], [*answers[: i - 1], row["elevator_id"]])
            cost = after[i].dropoff_s - t_i
            for k in range(1, i):
                cost += after[k].dropoff_s - before[k].dropoff_s
            where = f"request {i} on {row['elevator_id']}"
            assert row["has_room"] and row["new_left"] == 0, where
            assert row["cost_s"] == pytest.approx(cost, abs=test_lat.REPLAY_S), where
            assert row["pickup_s"] == pytest.approx(after[i].pickup_s, abs=test_lat.REPLAY_S), where
            costs.append(cost)
            pickups.append(after[i].pickup_s)
        several += len(costs) > 1
        assert explaining.explains[i - 1][test_lat.winner(costs, pickups)]["elevator_id"] == answers[i - 1], i
    assert several >= 5 and len(set(answers)) >= 2
    assert explaining.bodies[0]["method"] == test_lat.LAT


def test_tc_net_47_the_c_core_finds_the_stored_prototype_answers(standin_binary: Path) -> None:
    """TC-NET-47: check P5 for Least added time with the C core choosing (TC-LAT-14 on the stand-in): every
    stored scenario of tests/vectors/prototype_answers.json that has least_added_time answers gives the
    stored elevator, PICKUP and DROPOFF of every request, to the last digit."""
    stored = json.loads((REPO_ROOT / "tests" / "vectors" / "prototype_answers.json").read_text())
    trips = 0
    with running(standin_binary, "stdio") as standin:
        for scenario in stored["scenarios"]:
            if test_lat.LAT not in scenario["answers"]:
                continue  # stored for Nearest elevator only
            raw = json.loads((REPO_ROOT / "scenarios" / scenario["config"]).read_text(encoding="utf-8"))
            for item in raw["building"]["elevators"]:
                item["boarding_time_s"]["std"] = scenario["boarding_std"]
            config = contract_io.parse_config(raw)
            requests = [Request(row[0], row[1], row[2], row[3]) for row in scenario["requests"]]
            recording, _ = test_lat.run(config, requests, test_lat.LAT, ExplainingStandin(standin))
            got = [[p.id, p.elevator, p.pickup_s, p.dropoff_s] for p in recording.passengers]
            assert got == scenario["answers"][test_lat.LAT], scenario["name"]
            trips += len(got)
        assert standin.ask_json(INFO_LINE)["body"]["build"] == "pc"
    assert trips > 200
