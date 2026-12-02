"""Tests of the twin: the allocator written again in Python (allocator/twin/), behind the same lines as C.

The twin is the test oracle for the C core and the fallback when a PC has no C compiler (PLAN D25). These
tests check its protocol (every message the C core answers today, rules V1 to V12), Nearest elevator
(BUILD_SPEC 8.2; Least added time and `explain` are in tests/test_lat.py), its limits against the C header,
the readers it added to sim/contract_io.py, and its process in both modes. The comparison with the C stand-in
itself is in tests/test_parity.py.

Run: python -m pytest tests/test_twin.py
"""

from __future__ import annotations

import ast
import copy
import json
import re
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from allocator.twin import methods, state
from allocator.twin.__main__ import LineReader
from allocator.twin.protocol import TwinAllocator
from sim import contract_io
from sim.model import StateReport

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
LIMITS_HEADER = REPO_ROOT / "allocator" / "core" / "alloc_limits.h"
ALLOC_HEADER = REPO_ROOT / "allocator" / "core" / "alloc.h"
TWIN_DIR = REPO_ROOT / "allocator" / "twin"
BAD_LINES_FILE = REPO_ROOT / "tests" / "vectors" / "bad_lines.jsonl"
BAD_UTF8_FILE = REPO_ROOT / "tests" / "vectors" / "bad_utf8.jsonl"
EXAMPLE_CONFIG = REPO_ROOT / "contract" / "example.config.json"
C_ONLY_LIMITS = ("LIMIT_TRIP_BYTES", "LIMIT_ALLOCATOR_BYTES")  # memory of the C object; the twin has none
ALLOWED_SIM_IMPORTS = ("sim.motion", "sim.elevator_machine", "sim.contract_io", "sim.model")  # BUILD_SPEC 2
WAIT_FOR_ANSWER_S = 5.0  # the allocator must answer within this many seconds (PLAN I1)
LINE_LIMIT_BYTES = 16384  # longest line, its newline included (D18); also read from the header below
USAGE_EXIT_CODE = 2  # what the stand-in and the twin return for wrong arguments
DEFINE = re.compile(r"^#define\s+([A-Z_0-9]+)\s+\(?(-?[0-9][0-9.e+-]*)\)?", re.MULTILINE)
ENUM_VALUE = re.compile(r"^\s+(ALLOC_[A-Z_]+)\s*=\s*(-?[0-9]+)", re.MULTILINE)
ACK: dict[str, Any] = {"type": "ack", "body": {}}

# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def state_view(item: object) -> object:
    """Returns a plain picture of an allocator's state, to compare two of them field by field: records
    (dataclasses, legs) become their fields by name, lists stay lists, numbers and words stay as they are.
    A Leg has no equality of its own, and the rules files keep none (TC-TOOL-21). item: what to picture."""
    if isinstance(item, (list, tuple)):
        return [state_view(inner) for inner in item]
    if hasattr(item, "__dict__"):
        fields = vars(item)
        return (type(item).__name__, {name: state_view(fields[name]) for name in fields})
    return item


def message(kind: str, body: object) -> str:
    """Returns one message line as the simulator writes it, without its newline.

    kind: the message type. body: the message body.
    """
    return json.dumps({"type": kind, "body": body}, ensure_ascii=False, separators=(",", ":"))


def request_line(request_id: str, time_s: float, src: int, dst: int) -> str:
    """Returns a `request` line. request_id: the id. time_s: seconds. src, dst: floors."""
    return message("request", {"request_id": request_id, "time_s": time_s, "src": src, "dst": dst})


def state_line(
    elevator_id: str, time_s: float, floor: int, persons: int | None = 0, load_kg: float | None = 0.0
) -> str:
    """Returns a `state` line of an idle elevator.

    elevator_id: the elevator. time_s: seconds. floor: its floor.
    persons, load_kg: the load it reports; None leaves the key out.
    """
    body: dict[str, Any] = {"elevator_id": elevator_id, "time_s": time_s, "floor": floor, "queue": []}
    if persons is not None:
        body["persons"] = persons
    if load_kg is not None:
        body["load_kg"] = load_kg
    return message("state", body)


def service_line(elevator_id: str, time_s: float, in_service: bool) -> str:
    """Returns a `service` line. elevator_id: which. time_s: seconds. in_service: on or off."""
    return message("service", {"elevator_id": elevator_id, "time_s": time_s, "in_service": in_service})


CONFIG_LINE = message("config", json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8")))
R1_LINE = request_line("R1", 3.1, 0, 7)  # the contract's example request
PROBE_LINE = request_line("P", 3.1, 12, 0)  # a valid request after a bad line: E2 is the nearest
INFO_LINE = message("info", {})


def ask(twin: TwinAllocator, line: str) -> dict[str, Any]:
    """Returns the parsed reply of the twin to one line. twin: the allocator. line: the message line."""
    reply = twin.handle_line(line)
    assert "\n" not in reply, f"one reply line, without its newline: {reply!r}"
    parsed: dict[str, Any] = json.loads(reply)
    return parsed


def kind_of(twin: TwinAllocator, line: str) -> str:
    """Returns the type of the twin's reply to one line. twin: the allocator. line: the message line."""
    kind: str = ask(twin, line)["type"]
    return kind


def chosen(twin: TwinAllocator, line: str) -> str:
    """Returns the elevator the twin names for a request line. twin: the allocator. line: the request."""
    reply = ask(twin, line)
    assert reply["type"] == "response", reply
    elevator_id: str = reply["body"]["elevator_id"]
    return elevator_id


def configured(method: str | None = None) -> TwinAllocator:
    """Returns a twin that took the contract's example building.

    method: the method to choose after the config; None keeps the default (least_added_time).
    """
    twin = TwinAllocator()
    assert ask(twin, CONFIG_LINE) == ACK
    if method is not None:
        assert ask(twin, message("method", {"name": method})) == ACK
    return twin


def is_error(reply: str) -> bool:
    """Tells whether a reply line is an `error` with plain words in it. reply: the reply line."""
    parsed = json.loads(reply)
    words = parsed.get("body", {}).get("message")
    return parsed.get("type") == "error" and isinstance(words, str) and words != ""


def load_rows(path: Path) -> list[dict[str, Any]]:
    """Returns the rows of a stored-lines file, in file order. path: the .jsonl file."""
    return [json.loads(row) for row in path.read_text(encoding="utf-8").splitlines()]


def header_numbers(path: Path, pattern: re.Pattern[str]) -> dict[str, float]:
    """Returns every number a C header defines, by name. path: the header. pattern: DEFINE or ENUM_VALUE."""
    return {name: float(value) for name, value in pattern.findall(path.read_text(encoding="utf-8"))}


def run_twin(arguments: list[str], given: bytes = b"") -> subprocess.CompletedProcess[bytes]:
    """Runs the twin's process to its end. arguments: after "-m allocator.twin". given: its input."""
    return subprocess.run(
        [sys.executable, "-m", "allocator.twin", *arguments],
        input=given,
        capture_output=True,
        cwd=REPO_ROOT,
        timeout=4 * WAIT_FOR_ANSWER_S,
        check=False,
    )


# ---------------------------------------------------------------------------
# TESTS: limits and shape
# ---------------------------------------------------------------------------


def test_tc_twn_1_limits_and_ranges_equal_the_c_header() -> None:
    """TC-TWN-1: every limit and range of alloc_limits.h has the same name and value in the twin."""
    numbers = header_numbers(LIMITS_HEADER, DEFINE)
    assert len(numbers) >= 30, numbers  # the scan found the header's numbers
    assert numbers["LIMIT_LINE_BYTES"] == LINE_LIMIT_BYTES
    for name, value in numbers.items():
        if name in C_ONLY_LIMITS:
            continue
        assert hasattr(state, name), f"the twin has no {name}"
        assert float(getattr(state, name)) == value, name


def test_tc_twn_2_error_codes_methods_and_weight_equal_alloc_h() -> None:
    """TC-TWN-2: error codes, method numbers, core version and passenger weight are those of alloc.h."""
    codes = header_numbers(ALLOC_HEADER, ENUM_VALUE)
    assert len(codes) >= 17, codes
    for name, value in codes.items():
        assert float(getattr(state, name)) == value, name
    defines = header_numbers(ALLOC_HEADER, DEFINE)
    assert state.ALLOC_CORE_VERSION == defines["ALLOC_CORE_VERSION"]
    assert state.PASSENGER_KG == defines["PASSENGER_KG"]
    assert state.METHOD_NAMES[state.ALLOC_METHOD_NEAREST_ELEVATOR] == "nearest_elevator"
    assert state.METHOD_NAMES[state.ALLOC_METHOD_LEAST_ADDED_TIME] == "least_added_time"


def test_tc_twn_3_the_twin_imports_only_the_allowed_parts_of_the_simulator() -> None:
    """TC-TWN-3: allocator/twin/ imports sim.motion, sim.elevator_machine, sim.contract_io, sim.model only."""
    found: list[str] = []
    for path in sorted(TWIN_DIR.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module == "sim":  # from sim import contract_io
                names = ["sim." + alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module is not None:  # from sim.model import ...
                names = [node.module]
            for name in names:
                if name == "sim" or name.startswith("sim."):
                    found.append(name)
                    assert name in ALLOWED_SIM_IMPORTS, f"{path.name} imports {name}"
                assert not name.startswith("tools"), f"{path.name} imports {name}"
    assert "sim.contract_io" in found  # the scan sees the imports that are there


# ---------------------------------------------------------------------------
# TESTS: the messages
# ---------------------------------------------------------------------------


def test_tc_twn_4_config_request_info_on_the_contract_example() -> None:
    """TC-TWN-4: info works before a config; config acks; R1 goes to E1; info names the method, the
    limits and the counters."""
    twin = TwinAllocator()
    before = ask(twin, INFO_LINE)
    assert before["type"] == "info"
    assert before["body"]["method"] == "nearest_elevator"
    assert ask(twin, CONFIG_LINE) == ACK
    assert ask(twin, R1_LINE) == {"type": "response", "body": {"request_id": "R1", "elevator_id": "E1"}}
    info = ask(twin, INFO_LINE)["body"]
    assert list(info) == ["core", "build", "method", "limits", "counters", "memory", "timing"]
    assert info["core"] == 1
    assert info["build"] == "twin"
    assert info["limits"] == {
        "elevators": 16,
        "floors": 128,
        "open_trips": 512,
        "line_bytes": 16384,
        "reply_bytes": 4096,
        "id_bytes": 31,
        "predict_page": 8,
        "explain_page": 8,
    }
    assert info["counters"] == {  # the work of R1: one play of E1, its only candidate (TC-LAT-11)
        "contradictions": 0,
        "early_replays": 0,
        "play_overruns": 0,
        "events": 7,
        "visits": 2,
    }
    assert info["memory"] == {"allocator_bytes": None, "free_heap": None, "min_free_stack": None}


def test_tc_twn_5_method_service_predict_and_explain_before_a_request() -> None:
    """TC-TWN-5: both method names ack, unknown names are refused; predict answers with a prediction;
    explain before a request is an error in plain words; service takes an elevator out and puts it back
    (here under Nearest elevator, whose answers read only the reports)."""
    twin = TwinAllocator()
    assert kind_of(twin, message("method", {"name": "nearest_elevator"})) == "error"  # before a config
    twin = configured()
    assert ask(twin, message("method", {"name": "least_added_time"})) == ACK
    assert ask(twin, message("method", {"name": "nearest_elevator"})) == ACK
    assert kind_of(twin, message("method", {"name": "fastest"})) == "error"
    assert kind_of(twin, message("predict", {"from": 0})) == "prediction"
    reply = ask(twin, message("explain", {"from": 0}))
    assert reply == {"type": "error", "body": {"message": "no request was answered since the config"}}
    assert chosen(twin, request_line("A", 1.0, 12, 0)) == "E2"
    assert ask(twin, service_line("E2", 1.5, False)) == ACK
    assert chosen(twin, request_line("B", 2.0, 12, 0)) == "E1"
    assert ask(twin, service_line("E2", 2.5, True)) == ACK
    assert chosen(twin, request_line("C", 3.0, 12, 0)) == "E2"
    assert ask(twin, service_line("E1", 3.0, False)) == ACK
    assert kind_of(twin, request_line("D", 3.0, -2, 0)) == "error"  # no candidate in service: E2 skips -2


def test_tc_twn_6_nearest_elevator_by_the_latest_reports() -> None:
    """TC-TWN-6: Nearest elevator: the smallest distance from the reported floor; ties to the first in
    the config; only elevators that stop at both floors count (BUILD_SPEC 8.2)."""
    twin = configured("nearest_elevator")
    assert chosen(twin, request_line("A", 1.0, 0, 12)) == "E1"  # E1 stands at 0, E2 at 10
    assert ask(twin, state_line("E1", 2.0, 5)) == ACK
    assert chosen(twin, request_line("B", 2.0, 12, 0)) == "E2"  # 7 floors against 2
    assert ask(twin, state_line("E1", 3.0, 11)) == ACK
    assert ask(twin, state_line("E2", 3.0, 13)) == ACK
    assert chosen(twin, request_line("C", 3.0, 12, 0)) == "E1"  # 1 floor each: the first in the config
    assert chosen(twin, request_line("D", 3.0, 14, 12)) == "E2"
    assert chosen(twin, request_line("E", 3.0, 13, -2)) == "E1"  # E2 does not stop at -2
    assert chosen(twin, request_line("F", 3.0, 13, 5)) == "E1"  # nor at 5


def test_tc_twn_7_reported_full_elevators_lose_to_any_that_is_not_full() -> None:
    """TC-TWN-7: full by persons or by load_kg + 80 > max_weight_kg; skipped while another is not full;
    when all are full the nearest of them; a report without the numbers is never full."""
    twin = configured("nearest_elevator")
    assert ask(twin, state_line("E2", 1.0, 12, 0, 0.0)) == ACK
    assert ask(twin, state_line("E1", 1.0, 12, 13, 0.0)) == ACK  # 13 persons: full
    assert chosen(twin, request_line("A", 1.0, 12, 0)) == "E2"
    assert ask(twin, state_line("E2", 2.0, 20, 0, 1520.5)) == ACK  # 1520.5 + 80 > 1600: full too
    assert chosen(twin, request_line("B", 2.0, 12, 0)) == "E1"  # both full: the nearest
    assert ask(twin, state_line("E2", 3.0, 20, 0, 1520.0)) == ACK  # 1520 + 80 = 1600: not full
    assert chosen(twin, request_line("C", 3.0, 12, 0)) == "E2"
    assert ask(twin, state_line("E1", 4.0, 12, None, None)) == ACK  # nothing reported: not full
    assert chosen(twin, request_line("D", 4.0, 12, 0)) == "E1"
    model = contract_io.parse_config(json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8")))
    e1 = model.building.elevators[0]
    assert methods.reported_full(e1, StateReport("E1", 0.0, 0, (), None, 921.0))
    assert not methods.reported_full(e1, StateReport("E1", 0.0, 0, (), 12, 920.0))


def test_tc_twn_8_time_and_unknown_elevators_are_checked() -> None:
    """TC-TWN-8: V9 and V10: unknown elevators and times that go back are errors; equal times are fine."""
    twin = configured()
    assert chosen(twin, R1_LINE) == "E1"
    assert kind_of(twin, state_line("E1", 3.0, 0)) == "error"
    assert kind_of(twin, request_line("R2", 3.0999999, 0, 5)) == "error"
    assert ask(twin, state_line("E1", 3.1, 0)) == ACK
    assert kind_of(twin, state_line("E3", 3.1, 0)) == "error"
    assert kind_of(twin, service_line("E3", 3.1, False)) == "error"
    assert ask(twin, CONFIG_LINE) == ACK  # a new config starts the clock again
    assert chosen(twin, request_line("R2", 0.0, 0, 5)) == "E1"


def test_tc_twn_9_every_bad_line_gets_one_error_and_changes_nothing() -> None:
    """TC-TWN-9: each stored bad line gets one error, and the state is the same after it (as TC-NET-7):
    a probe request sent to a copy of the twin after each bad line gets the same answer as on a clean twin."""
    clean = configured()
    expected_r1 = clean.handle_line(R1_LINE)
    expected_probe = clean.handle_line(PROBE_LINE)
    twin = TwinAllocator()
    rows = load_rows(BAD_LINES_FILE)
    for row in rows:
        if not row["needs_config"]:
            reply = twin.handle_line(row["line"])
            assert is_error(reply), f"{row['rule']} {row['why']}: {reply!r}"
    assert ask(twin, CONFIG_LINE) == ACK
    assert twin.handle_line(R1_LINE) == expected_r1
    for row in rows:
        if row["needs_config"]:
            before = copy.deepcopy(twin.a)
            reply = twin.handle_line(row["line"])
            assert is_error(reply), f"{row['rule']} {row['why']}: {reply!r}"
            assert state_view(twin.a) == state_view(before), f"{row['rule']} {row['why']} changed the state"
            probe = copy.deepcopy(twin)  # the probe is a new request: it must not pile up in the twin
            assert probe.handle_line(PROBE_LINE) == expected_probe, f"after {row['rule']} {row['why']}"


def test_tc_twn_10_bytes_that_are_not_utf8_and_lines_that_are_too_long() -> None:
    """TC-TWN-10: V1 and V8 on bytes: not UTF-8 is an error; 16,383 bytes are read, 16,384 are too long."""
    twin = configured()
    assert twin.handle_bytes(R1_LINE.encode("utf-8")).endswith(b"\n")
    expected_probe = twin.handle_bytes(PROBE_LINE.encode("utf-8"))
    for row in load_rows(BAD_UTF8_FILE):
        reply = twin.handle_bytes(bytes.fromhex(row["hex"]))
        assert reply.endswith(b"\n") and reply.count(b"\n") == 1
        assert is_error(reply.decode("utf-8")), row["why"]
        assert twin.handle_bytes(PROBE_LINE.encode("utf-8")) == expected_probe, row["why"]
    assert is_error(twin.handle_line("\udcff"))  # a lone surrogate in a str is not UTF-8 either
    padded = CONFIG_LINE + " " * (LINE_LIMIT_BYTES - 1 - len(CONFIG_LINE.encode("utf-8")))
    assert ask(twin, padded) == ACK
    for extra in (0, 1, 5000):
        too_long = ask(twin, padded + " " * (1 + extra))
        assert too_long == {"type": "error", "body": {"message": "line too long"}}


def test_tc_twn_11_escapes_only_in_the_texts_that_are_dropped() -> None:
    """TC-TWN-11: V7: name, address, timezone and notes may hold any JSON escape; an id, a key, the type,
    a method name and a building type with an escape are refused, as the C reader does."""
    texts = [
        'Migdal "Ariel"',
        "line1\nline2",
        "C:\\x",
        "Asia/Jerusalem\t",
        "\u05de\u05d2\u05d3\u05dc",
        "a/b\x00",
    ]
    config = json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
    twin = TwinAllocator()
    for text in texts:
        building = config["building"]
        building["name"] = text
        building["address"] = text
        building["metadata"]["timezone"] = text
        building["metadata"]["notes"] = text
        for ensure_ascii in (True, False):
            line = json.dumps({"type": "config", "body": config}, ensure_ascii=ensure_ascii)
            assert ask(twin, line) == ACK, line[:120]
    twin = configured()
    for line in (
        '{"type":"in\\u0066o","body":{}}',
        '{"t\\u0079pe":"info","body":{}}',
        '{"type":"method","body":{"name":"nearest\\u005felevator"}}',
        '{"type":"request","body":{"request_id":"R\\u00e9","time_s":4.0,"src":0,"dst":5}}',
        '{"type":"request","body":{"request\\u005fid":"R2","time_s":4.0,"src":0,"dst":5}}',
        CONFIG_LINE.replace('"office"', '"offic\\u0065"'),
        CONFIG_LINE.replace('"E2"', '"E\\u0032"'),
        CONFIG_LINE.replace('"Ariel Tower"', '"Ariel\\qTower"'),
    ):
        assert kind_of(twin, line) == "error", line[:120]
    assert chosen(twin, request_line("R\u00e9", 4.0, 0, 5)) == "E1"  # the same id, not escaped
    assert chosen(twin, request_line("\u05d0" * 15, 4.0, 0, 5)) == "E1"  # 30 bytes
    assert kind_of(twin, request_line("\u05d0" * 16, 4.0, 0, 5)) == "error"  # 32 bytes


def test_tc_twn_12_numbers_ranges_and_limits() -> None:
    """TC-TWN-12: V4, V5 and V12 at their edges: whole numbers, number text length, ranges, counts."""
    twin = configured()
    assert chosen(twin, request_line("A", 1e9, 0, 5)) == "E1"
    twin = configured()
    for text in ("1000000000.0000001", "1e10", "-0.5", "1E400", '"1"', "true"):
        assert kind_of(twin, R1_LINE.replace("3.1", text)) == "error", text
    assert kind_of(twin, R1_LINE.replace("3.1", "3." + "1" * 62)) == "error"  # a number of 64 bytes
    assert chosen(twin, R1_LINE.replace("3.1", "3." + "1" * 61)) == "E1"  # 63 bytes are read
    for persons, expected_kind in (("1000000000", "ack"), ("1000000001", "error")):
        line = state_line("E1", 4.0, 0).replace('"persons":0', '"persons":' + persons)
        assert kind_of(twin, line) == expected_kind, persons
    config = json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
    for path, value, expected in (
        (("seed",), 9007199254740991, "ack"),
        (("seed",), 9007199254740992, "error"),
        (("seed",), 10**400, "error"),
        (("building", "metadata", "occupants"), 1000000000, "ack"),
        (("building", "metadata", "occupants"), 1000000001, "error"),
        (("building", "floors"), {"min": -256, "max": -129}, "error"),  # rule 2 breaks first: still an error
        (("building", "floors"), {"min": -2, "max": 125}, "ack"),
        (("building", "floors"), {"min": -2, "max": 126}, "error"),  # 129 floors
        (("building", "floors"), {"min": -2, "max": 256}, "error"),
    ):
        changed = copy.deepcopy(config)
        place = changed
        for key in path[:-1]:
            place = place[key]
        place[path[-1]] = value
        assert kind_of(TwinAllocator(), message("config", changed)) == expected, (path, value)
    for key, low, high in (
        ("max_speed_floors_per_s", 1e-6, 1e6),
        ("acceleration_floors_per_s2", 1e-6, 1e6),
        ("door_open_s", 0.0, 1e6),
        ("max_weight_kg", 1e-6, 1e9),
        ("max_persons", 1, 1000000000),
    ):
        for number, expected_kind in ((low, "ack"), (high, "ack"), (high * 2, "error")):
            changed = copy.deepcopy(config)
            changed["building"]["elevators"][1][key] = number
            assert kind_of(TwinAllocator(), message("config", changed)) == expected_kind, (key, number)
    changed = copy.deepcopy(config)
    changed["building"]["elevators"][1]["boarding_time_s"] = {"mean": 1e6, "std": 1e6, "min": 1e6}
    assert kind_of(TwinAllocator(), message("config", changed)) == "ack"
    changed["building"]["elevators"][1]["boarding_time_s"]["std"] = 1.5e6
    assert kind_of(TwinAllocator(), message("config", changed)) == "error"
    for count, expected in ((16, "ack"), (17, "error")):
        changed = copy.deepcopy(config)
        elevators = changed["building"]["elevators"]
        changed["building"]["elevators"] = [dict(elevators[0], id=f"E{n}") for n in range(count)]
        assert kind_of(TwinAllocator(), message("config", changed)) == expected, count


def test_tc_twn_13_contract_io_reads_the_bodies_of_our_own_messages() -> None:
    """TC-TWN-13: body_to_service, body_to_method and config_occupants, the readers the twin added."""
    assert contract_io.body_to_service({"elevator_id": "E2", "time_s": 1, "in_service": False}) == (
        "E2",
        1.0,
        False,
    )
    bad_bodies: list[object] = [
        {"elevator_id": "E2", "time_s": 1.0},
        {"elevator_id": "E2", "time_s": 1.0, "in_service": 1},
        {"elevator_id": "", "time_s": 1.0, "in_service": True},
        {"elevator_id": "E2", "time_s": -1.0, "in_service": True},
        {"elevator_id": "E2", "time_s": 1.0, "in_service": True, "why": "fire"},
        [],
    ]
    for bad in bad_bodies:
        with pytest.raises(contract_io.ContractError):
            contract_io.body_to_service(bad)
    assert contract_io.body_to_method({"name": "nearest_elevator"}) == "nearest_elevator"
    for bad_method in ({}, {"name": 1}, {"name": "x", "seed": 1}):
        with pytest.raises(contract_io.ContractError):
            contract_io.body_to_method(bad_method)
    config = contract_io.parse_config(json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8")))
    assert contract_io.config_occupants(config) == 900
    raw = json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
    del raw["building"]["metadata"]
    assert contract_io.config_occupants(contract_io.parse_config(raw)) is None


# ---------------------------------------------------------------------------
# TESTS: the process
# ---------------------------------------------------------------------------


def test_tc_twn_14_the_line_reader_splits_glues_and_skips_long_lines() -> None:
    """TC-TWN-14: lines split across reads come out whole; a line of 16,384 bytes or more is reported
    once (as None) and skipped up to its newline (V8); the next line is read again."""
    reader = LineReader()
    assert reader.push(b'{"a"') == []
    assert reader.push(b":1}\n\nxy") == [b'{"a":1}', b""]
    assert reader.push(b"z\n") == [b"xyz"]
    long_line = b"x" * (LINE_LIMIT_BYTES - 1)
    assert reader.push(long_line + b"\n") == [long_line]
    assert reader.push(b"y" * LINE_LIMIT_BYTES) == [None]
    assert reader.push(b"y" * 100) == []
    assert reader.push(b"yy\nok\n") == [b"ok"]
    assert reader.push(b"z" * (3 * LINE_LIMIT_BYTES) + b"\nnext\n") == [None, b"next"]
    assert reader.push(b"w" * (LINE_LIMIT_BYTES - 10)) == []
    assert reader.push(b"w" * 10) == [None]
    assert reader.push(b"\n") == []


def test_tc_twn_15_stdio_mode_answers_every_line_and_ends_with_code_0() -> None:
    """TC-TWN-15: --stdio: one reply per line, in order; a last line without a newline is dropped; code 0."""
    lines = [
        INFO_LINE,
        R1_LINE,
        CONFIG_LINE,
        service_line("E2", 0.0, False),
        state_line("E1", 1.5, 4),
        request_line("A", 2.0, 12, 0),
        "not json at all",
        message("predict", {"from": 0}),
        INFO_LINE + "\r",
    ]
    given = ("\n".join(lines) + "\n" + INFO_LINE).encode("utf-8")
    done = run_twin(["--stdio"], given)
    assert done.returncode == 0, done.stderr
    replies = done.stdout.decode("utf-8").split("\n")
    assert replies[-1] == ""
    kinds = [json.loads(reply)["type"] for reply in replies[:-1]]
    assert kinds == ["info", "error", "ack", "ack", "ack", "response", "error", "prediction", "info"]
    assert json.loads(replies[5])["body"] == {"request_id": "A", "elevator_id": "E1"}
    empty = run_twin(["--stdio"], b"")
    assert empty.returncode == 0 and empty.stdout == b""


def test_tc_twn_16_tcp_mode_prints_its_port_and_serves_one_client() -> None:
    """TC-TWN-16: --port 0: "PORT n" first; TCP_NODELAY; glued and split lines; code 0 when the client
    closes."""
    process = subprocess.Popen(
        [sys.executable, "-m", "allocator.twin", "--port", "0"], stdout=subprocess.PIPE, cwd=REPO_ROOT
    )
    try:
        assert process.stdout is not None
        words = process.stdout.readline().split()
        assert len(words) == 2 and words[0] == b"PORT" and words[1].isdigit(), words
        with socket.create_connection(("127.0.0.1", int(words[1])), timeout=WAIT_FOR_ANSWER_S) as client:
            received = b""
            client.sendall((CONFIG_LINE + "\n" + R1_LINE + "\n").encode("utf-8"))
            probe = (PROBE_LINE + "\n").encode("utf-8")
            for piece in (probe[:1], probe[1:40], probe[40:]):
                client.sendall(piece)
                time.sleep(0.05)  # lets the piece travel alone
            client.sendall(b"x" * (LINE_LIMIT_BYTES + 3) + b"\n" + (INFO_LINE + "\n").encode("utf-8"))
            while received.count(b"\n") < 5:
                chunk = client.recv(4096)
                assert chunk != b"", "the twin closed the connection instead of answering"
                received += chunk
            client.shutdown(socket.SHUT_WR)
            rest = client.recv(4096)
        replies = [json.loads(line) for line in received.decode("utf-8").splitlines()]
        assert [reply["type"] for reply in replies] == ["ack", "response", "response", "error", "info"]
        assert replies[2]["body"] == {"request_id": "P", "elevator_id": "E2"}
        assert replies[3]["body"]["message"] == "line too long"
        assert rest == b""
        assert process.wait(timeout=WAIT_FOR_ANSWER_S) == 0
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        if process.stdout is not None:
            process.stdout.close()


def test_tc_twn_17_wrong_arguments_give_a_usage_line_and_code_2() -> None:
    """TC-TWN-17: wrong arguments: nothing on stdout, a usage line on stderr, code 2 (as the stand-in)."""
    for arguments in (
        [],
        ["--port"],
        ["--port", "abc"],
        ["--port", "70000"],
        ["--port", "-1"],
        ["--stdio", "x"],
    ):
        done = run_twin(arguments)
        assert done.returncode == USAGE_EXIT_CODE, arguments
        assert done.stdout == b"", arguments
        assert b"--port" in done.stderr and b"--stdio" in done.stderr, arguments
