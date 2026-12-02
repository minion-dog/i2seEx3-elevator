"""Tests for sim/contract_io.py (the adapter to the class format) and for the records of sim/model.py.

The adapter checks the contract's structure with its own code, so the demo needs no extra package.
TC-CON-9 and TC-CON-23 prove that this check and the class schema agree; they need the jsonschema package.
Run: python -m pytest tests/test_contract_io.py
"""

import copy
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from sim import contract_io
from sim.contract_io import ContractError
from sim.model import ASSIGN, DROPOFF, PICKUP, ElevatorModel, OutputRow, Request, SimConfig, StateReport, Trip

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_PATH = REPO_ROOT / "contract" / "example.config.json"
SCHEMA_PATH = REPO_ROOT / "contract" / "elevator-contract.schema.json"
REQUESTS_HEADER = "request_id,time_s,src,dst"  # contract section 11
OUTPUT_HEADER = "request_id,time_s,src,dst,elevator_id,event,floor"  # contract section 12

Change = Callable[[dict[str, Any]], None]  # edits a copy of the example config in place


def _set(path: tuple[Any, ...], value: Any) -> Change:
    """Returns a change that puts a value at a path of keys and indexes.

    path: the keys and list indexes from the root to the place. value: what to put there.
    """

    def change(root: dict[str, Any]) -> None:
        """Puts the value at the path. root: the config to edit."""
        place: Any = root
        for step in path[:-1]:
            place = place[step]
        place[path[-1]] = value

    return change


def _drop(path: tuple[Any, ...]) -> Change:
    """Returns a change that removes the key at a path. path: keys and indexes from the root."""

    def change(root: dict[str, Any]) -> None:
        """Removes the key. root: the config to edit."""
        place: Any = root
        for step in path[:-1]:
            place = place[step]
        del place[path[-1]]

    return change


E1 = ("building", "elevators", 0)  # path of the example's first elevator
E2 = ("building", "elevators", 1)  # path of the example's second elevator, the one that skips floors

# Broken in a way the class schema can judge: (label, change, words the message must hold).
STRUCTURE_BREAKS: tuple[tuple[str, Change, tuple[str, ...]], ...] = (
    ("extra key at the root", _set(("version",), 2), ("version",)),
    ("extra key in the building", _set(("building", "colour"), "red"), ("building", "colour")),
    ("extra key in the metadata", _set(("building", "metadata", "wings"), 2), ("metadata", "wings")),
    ("extra key on an elevator", _set((*E1, "out_of_service"), True), ("elevators[0]", "out_of_service")),
    ("extra key in the boarding time", _set((*E2, "boarding_time_s", "max"), 9), ("elevators[1]", "max")),
    ("extra key in a floors range", _set(("building", "floors", "step"), 2), ("floors", "step")),
    ("missing seed", _drop(("seed",)), ("seed",)),
    ("missing building name", _drop(("building", "name")), ("building", "name")),
    ("missing max_persons", _drop((*E2, "max_persons")), ("elevators[1]", "max_persons")),
    ("missing boarding std", _drop((*E1, "boarding_time_s", "std")), ("boarding_time_s", "std")),
    ("missing max of a range", _drop(("building", "floors", "max")), ("floors", "max")),
    ("seed as text", _set(("seed",), "42"), ("seed",)),
    ("building name as a number", _set(("building", "name"), 7), ("name",)),
    ("empty building name", _set(("building", "name"), ""), ("name",)),
    ("empty elevator id", _set((*E1, "id"), ""), ("elevators[0]", "id")),
    ("max_persons with a fraction", _set((*E1, "max_persons"), 13.5), ("max_persons",)),
    ("door time as text", _set((*E1, "door_open_s"), "2.0"), ("door_open_s",)),
    ("weight as true", _set((*E1, "max_weight_kg"), True), ("max_weight_kg",)),
    ("initial floor with a fraction", _set((*E1, "initial_floor"), 0.5), ("initial_floor",)),
    ("floors as text", _set((*E1, "floors"), "all"), ("elevators[0]", "floors")),
    ("empty floors array", _set((*E2, "floors"), []), ("elevators[1]", "floors")),
    ("duplicate floors", _set((*E2, "floors"), [0, 10, 11, 10]), ("elevators[1]", "floors")),
    ("a floor as text", _set((*E2, "floors"), [0, "10"]), ("elevators[1]", "floors")),
    ("no elevators", _set(("building", "elevators"), []), ("elevators",)),
    ("elevators as an object", _set(("building", "elevators"), {}), ("elevators",)),
    ("an elevator as a number", _set(E2, 5), ("elevators[1]",)),
    ("building as a list", _set(("building",), []), ("building",)),
    ("zero persons", _set((*E1, "max_persons"), 0), ("max_persons",)),
    ("zero weight", _set((*E1, "max_weight_kg"), 0), ("max_weight_kg",)),
    ("zero top speed", _set((*E1, "max_speed_floors_per_s"), 0), ("max_speed_floors_per_s",)),
    (
        "negative acceleration",
        _set((*E1, "acceleration_floors_per_s2"), -0.3),
        ("acceleration_floors_per_s2",),
    ),
    ("negative door time", _set((*E1, "door_close_s"), -1), ("door_close_s",)),
    ("zero boarding mean", _set((*E1, "boarding_time_s", "mean"), 0), ("boarding_time_s", "mean")),
    ("negative boarding std", _set((*E1, "boarding_time_s", "std"), -0.1), ("boarding_time_s", "std")),
    ("negative occupants", _set(("building", "metadata", "occupants"), -1), ("occupants",)),
    ("unknown building type", _set(("building", "metadata", "building_type"), "school"), ("building_type",)),
    ("lobby floor as text", _set(("building", "metadata", "lobby_floor"), "0"), ("lobby_floor",)),
)

# Broken only by a rule of contract section 13, which the schema does not check: (label, change, words).
RULE_BREAKS: tuple[tuple[str, Change, tuple[str, ...]], ...] = (
    ("rule 1, an id twice", _set((*E2, "id"), "E1"), ("elevators[1]", "id", "E1", "rule 1")),
    ("rule 2, a floor outside the building", _set((*E2, "floors"), [0, 10, 30]), ("floors", "30", "rule 2")),
    ("rule 3, start on a skipped floor", _set((*E2, "initial_floor"), 5), ("initial_floor", "rule 3")),
    ("rule 4, max below min", _set((*E1, "floors"), {"min": 3, "max": 1}), ("floors", "max", "rule 4")),
    ("rule 5, min above mean", _set((*E1, "boarding_time_s", "min"), 1.3), ("min", "mean", "rule 5")),
    ("rule 7, lobby outside", _set(("building", "metadata", "lobby_floor"), 99), ("lobby_floor", "rule 7")),
)

# Valid files that look unusual: (label, change).
GOOD_CHANGES: tuple[tuple[str, Change], ...] = (
    ("the example itself", lambda root: None),
    ("no address", _drop(("building", "address"))),
    ("no metadata", _drop(("building", "metadata"))),
    ("empty metadata", _set(("building", "metadata"), {})),
    ("notes in the metadata", _set(("building", "metadata", "notes"), "free text")),
    ("building floors as an array", _set(("building", "floors"), list(range(20, -3, -1)))),
    ("whole numbers where a number is asked", _set((*E1, "door_open_s"), 2)),
    ("door time zero", _set((*E1, "door_close_s"), 0)),
    ("boarding std zero", _set((*E1, "boarding_time_s", "std"), 0)),
    ("boarding min equal to mean", _set((*E1, "boarding_time_s", "min"), 1.2)),
    ("a range of one floor", _set((*E1, "floors"), {"min": 0, "max": 0})),
    ("a negative seed", _set(("seed",), -7)),
)

# Message bodies that must be refused: (label, reader name, body, word the message must hold).
BAD_BODIES: tuple[tuple[str, str, Any, str], ...] = (
    (
        "state: unknown key",
        "state",
        {"elevator_id": "E1", "time_s": 1, "floor": 0, "queue": [], "dir": 1},
        "dir",
    ),
    ("state: missing queue", "state", {"elevator_id": "E1", "time_s": 1, "floor": 0}, "queue"),
    (
        "state: floor with a fraction",
        "state",
        {"elevator_id": "E1", "time_s": 1, "floor": 3.5, "queue": []},
        "floor",
    ),
    ("state: floor as text", "state", {"elevator_id": "E1", "time_s": 1, "floor": "3", "queue": []}, "floor"),
    ("state: queue as text", "state", {"elevator_id": "E1", "time_s": 1, "floor": 3, "queue": "7"}, "queue"),
    (
        "state: a fraction in queue",
        "state",
        {"elevator_id": "E1", "time_s": 1, "floor": 3, "queue": [7, 2.5]},
        "queue",
    ),
    ("state: negative time", "state", {"elevator_id": "E1", "time_s": -1, "floor": 3, "queue": []}, "time_s"),
    ("state: time as text", "state", {"elevator_id": "E1", "time_s": "1", "floor": 3, "queue": []}, "time_s"),
    (
        "state: id as a number",
        "state",
        {"elevator_id": 1, "time_s": 1, "floor": 3, "queue": []},
        "elevator_id",
    ),
    (
        "state: negative persons",
        "state",
        {"elevator_id": "E1", "time_s": 1, "floor": 3, "queue": [], "persons": -1},
        "persons",
    ),
    (
        "state: negative load",
        "state",
        {"elevator_id": "E1", "time_s": 1, "floor": 3, "queue": [], "load_kg": -5},
        "load_kg",
    ),
    ("state: a list", "state", [], "object"),
    (
        "request: unknown key",
        "request",
        {"request_id": "R1", "time_s": 1, "src": 0, "dst": 7, "kg": 80},
        "kg",
    ),
    ("request: missing dst", "request", {"request_id": "R1", "time_s": 1, "src": 0}, "dst"),
    ("request: src as text", "request", {"request_id": "R1", "time_s": 1, "src": "0", "dst": 7}, "src"),
    ("request: time as true", "request", {"request_id": "R1", "time_s": True, "src": 0, "dst": 7}, "time_s"),
    ("request: empty id", "request", {"request_id": "", "time_s": 1, "src": 0, "dst": 7}, "request_id"),
    ("request: text", "request", "R1", "object"),
    ("response: unknown key", "response", {"request_id": "R1", "elevator_id": "E1", "cost": 3}, "cost"),
    ("response: missing elevator", "response", {"request_id": "R1"}, "elevator_id"),
    ("response: elevator as a number", "response", {"request_id": "R1", "elevator_id": 1}, "elevator_id"),
)

# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def example_object() -> dict[str, Any]:
    """Returns a fresh copy of the contract's example config, as parsed JSON."""
    loaded: dict[str, Any] = json.loads(EXAMPLE_PATH.read_text(encoding="utf-8"))
    return loaded


def changed_example(change: Change) -> dict[str, Any]:
    """Returns the example config after one change. change: the edit to apply to a copy."""
    root = copy.deepcopy(example_object())
    change(root)
    return root


def example_config() -> SimConfig:
    """Returns the example config as our own record."""
    return contract_io.load_config(EXAMPLE_PATH)


def refusal(action: Callable[[], object]) -> str:
    """Returns the message of the ContractError that an action raises. action: what must be refused."""
    with pytest.raises(ContractError) as caught:
        action()
    return str(caught.value)


def config_refusal(obj: object) -> str:
    """Returns the message with which parse_config refuses an object. obj: the parsed JSON of a bad config."""
    return refusal(lambda: contract_io.parse_config(obj))


def read_body(kind: str, body: Any) -> object:
    """Returns what the body reader of a message kind makes of a body.

    kind: "state", "request" or "response". body: the parsed JSON body.
    """
    if kind == "state":
        return contract_io.body_to_state(body)
    if kind == "request":
        return contract_io.body_to_request(body)
    return contract_io.body_to_response(body)


def write_text(path: Path, text: str) -> Path:
    """Returns the path after writing text to it as UTF-8 with the line ends as given.

    path: the file to write. text: its content.
    """
    path.write_bytes(text.encode("utf-8"))
    return path


def skipping_config() -> SimConfig:
    """Returns a config where floors 3 and 7 are both in the building but no elevator serves both."""
    root = example_object()
    root["building"]["elevators"][0]["floors"] = {"min": -2, "max": 5}
    root["building"]["elevators"][1]["floors"] = [0, 6, 7, 8, 9, 10]
    return contract_io.parse_config(root)


# ---------------------------------------------------------------------------
# TESTS: the config
# ---------------------------------------------------------------------------


def test_tc_con_4_the_example_config_loads_into_our_records() -> None:
    """TC-CON-4: contract/example.config.json loads; every value lands in the record under our own name."""
    config = example_config()
    building = config.building
    assert config.seed == 42
    assert building.name == "Ariel Tower"
    assert building.floors == tuple(range(-2, 21))
    assert building.lobby_floor == 0
    assert [elevator.id for elevator in building.elevators] == ["E1", "E2"]
    first = building.elevators[0]
    assert first == ElevatorModel(
        id="E1",
        floors=tuple(range(-2, 21)),
        initial_floor=0,
        max_weight_kg=1000.0,
        max_persons=13,
        door_open_s=2.0,
        door_close_s=2.5,
        v_max=0.8,
        accel=0.3,
        boarding_mean_s=1.2,
        boarding_std_s=0.3,
        boarding_min_s=0.3,
    )
    second = building.elevators[1]
    assert second.floors == (0, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20)
    assert second.initial_floor == 10
    assert (second.v_max, second.accel) == (1.2, 0.4)
    assert second.serves(0) and second.serves(20)
    assert not second.serves(5)
    assert isinstance(first.max_weight_kg, float)


def test_tc_con_5_the_raw_object_is_kept_and_sent_on_unchanged() -> None:
    """TC-CON-5: the config message carries the contract object exactly as it was read."""
    source = example_object()
    config = contract_io.parse_config(source)
    assert config.raw == example_object()
    assert contract_io.config_to_body(config) == example_object()
    source["seed"] = 7  # a later edit of the caller's object must not reach the stored one
    assert contract_io.config_to_body(config)["seed"] == 42
    assert contract_io.parse_config(contract_io.config_to_body(config)) == config


@pytest.mark.parametrize(("label", "change"), GOOD_CHANGES, ids=[row[0] for row in GOOD_CHANGES])
def test_tc_con_6_unusual_but_valid_configs_are_accepted(label: str, change: Change) -> None:
    """TC-CON-6: optional keys left out, both forms of Floors and border values are all accepted."""
    config = contract_io.parse_config(changed_example(change))
    assert len(config.building.elevators) == 2, label
    assert config.building.floors == tuple(range(-2, 21)), label


def test_tc_con_7_optional_parts_and_array_floors_reach_the_record() -> None:
    """TC-CON-7: with no metadata there is no lobby floor; an array of floors comes out sorted."""
    bare = contract_io.parse_config(changed_example(_drop(("building", "metadata"))))
    assert bare.building.lobby_floor is None
    shuffled = contract_io.parse_config(changed_example(_set((*E2, "floors"), [20, 0, 10])))
    assert shuffled.building.elevators[1].floors == (0, 10, 20)


@pytest.mark.parametrize(
    ("label", "change", "words"),
    STRUCTURE_BREAKS + RULE_BREAKS,
    ids=[row[0] for row in STRUCTURE_BREAKS + RULE_BREAKS],
)
def test_tc_con_8_a_broken_config_is_refused_and_the_message_names_the_key(
    label: str, change: Change, words: tuple[str, ...]
) -> None:
    """TC-CON-8: every broken variant raises ContractError, and its message names the key at fault."""
    message = config_refusal(changed_example(change))
    for word in words:
        assert word in message, f"{label}: the message does not name {word!r}: {message}"


def test_tc_con_9_our_check_and_the_class_schema_agree() -> None:
    """TC-CON-9: on every variant the schema can judge, the class schema and our own check say the same."""
    jsonschema = pytest.importorskip("jsonschema")
    validator = jsonschema.Draft202012Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))
    for label, good_change in GOOD_CHANGES:
        good = changed_example(good_change)
        assert validator.is_valid(good), f"{label}: the schema refuses a file we call valid"
        contract_io.parse_config(good)
    for label, change, _words in STRUCTURE_BREAKS:
        broken = changed_example(change)
        assert not validator.is_valid(broken), f"{label}: the schema accepts it, so it cannot be compared"
        config_refusal(broken)
    # The rules of contract section 13 are the reason for our own code: the schema cannot see them.
    for label, change, _words in RULE_BREAKS:
        broken = changed_example(change)
        assert validator.is_valid(broken), f"{label}: the schema already refuses it"
        config_refusal(broken)


def test_tc_con_10_numbers_are_read_strictly() -> None:
    """TC-CON-10: a whole number written 42.0 and a number that is not finite are refused (spec V4, V5)."""
    assert "seed" in config_refusal(changed_example(_set(("seed",), 42.0)))
    for bad in (float("nan"), float("inf")):
        assert "door_open_s" in config_refusal(changed_example(_set((*E1, "door_open_s"), bad)))
    assert "max_weight_kg" in config_refusal(changed_example(_set((*E1, "max_weight_kg"), 10**400)))
    wide_range = {"min": 0, "max": 10**9}  # would need a billion floors in memory
    assert "floors" in config_refusal(changed_example(_set(("building", "floors"), wide_range)))


def test_tc_con_11_a_bad_config_file_is_refused_in_plain_words(tmp_path: Path) -> None:
    """TC-CON-11: text that is not JSON, a key written twice, and bytes that are not UTF-8 are all refused."""
    not_json = write_text(tmp_path / "broken.config.json", '{"seed": 42,')
    assert "broken.config.json" in refusal(lambda: contract_io.load_config(not_json))
    twice = write_text(tmp_path / "twice.config.json", '{"seed": 1, "seed": 2, "building": {}}')
    message = refusal(lambda: contract_io.load_config(twice))
    assert "seed" in message and "twice" in message
    latin = tmp_path / "latin.config.json"
    latin.write_bytes(EXAMPLE_PATH.read_bytes().replace(b"Ariel Tower", b"Ari\xebl Tower"))
    assert "UTF-8" in refusal(lambda: contract_io.load_config(latin))
    not_finite = write_text(tmp_path / "nan.config.json", '{"seed": NaN, "building": {}}')
    assert "nan.config.json" in refusal(lambda: contract_io.load_config(not_finite))
    with_mark = tmp_path / "mark.config.json"
    with_mark.write_bytes(b"\xef\xbb\xbf" + EXAMPLE_PATH.read_bytes())  # Windows editors add this mark
    assert contract_io.load_config(with_mark) == example_config()


# ---------------------------------------------------------------------------
# TESTS: requests.csv
# ---------------------------------------------------------------------------


def test_tc_con_12_the_contracts_request_file_is_read(tmp_path: Path) -> None:
    """TC-CON-12: the example of contract section 11 gives two requests; Windows line ends are fine too."""
    text = f"{REQUESTS_HEADER}\nR1,3.10,0,7\nR2,9.85,0,12\n"
    expected = [Request("R1", 3.1, 0, 7), Request("R2", 9.85, 0, 12)]
    config = example_config()
    assert contract_io.read_requests(write_text(tmp_path / "a.csv", text), config) == expected
    windows = write_text(tmp_path / "b.csv", "﻿" + text.replace("\n", "\r\n"))
    assert contract_io.read_requests(windows, config) == expected
    only_header = write_text(tmp_path / "c.csv", REQUESTS_HEADER + "\n")
    assert contract_io.read_requests(only_header, config) == []


def test_tc_con_13_requests_survive_a_round_trip(tmp_path: Path) -> None:
    """TC-CON-13: write_requests then read_requests gives back the same requests, to the last bit of a time.

    An id with a comma is quoted by the writer and read back whole.
    """
    requests = [
        Request("R1", 0.0, 0, 7),
        Request("R2", 0.1 + 0.2, 12, 0),
        Request("R10", 9.85, -2, 20),
        Request("R3", 9.85, 20, -2),
        Request("R13~2", 19.9, 0, 5),
        Request("late, with a comma", 123456.789012, 10, 0),
    ]
    path = tmp_path / "requests.csv"
    contract_io.write_requests(path, requests)
    raw = path.read_bytes()
    assert raw.startswith(REQUESTS_HEADER.encode() + b"\n")
    assert b"\r" not in raw
    assert contract_io.read_requests(path, example_config()) == requests


def test_tc_con_14_rows_with_the_same_time_keep_their_file_order(tmp_path: Path) -> None:
    """TC-CON-14: at equal times the file order is kept; ids are not sorted (R10 stays before R2)."""
    text = f"{REQUESTS_HEADER}\nR10,5.00,0,7\nR2,5.00,0,3\nR1,5.00,0,9\n"
    requests = contract_io.read_requests(write_text(tmp_path / "same.csv", text), example_config())
    assert [request.request_id for request in requests] == ["R10", "R2", "R1"]


@pytest.mark.parametrize(
    ("label", "text", "words"),
    [
        ("no header", "R1,3.10,0,7\n", ("first line", REQUESTS_HEADER)),
        ("header with spaces", "request_id, time_s, src, dst\nR1,3.10,0,7\n", ("first line",)),
        ("header with another column", REQUESTS_HEADER + ",kg\nR1,3.10,0,7,80\n", ("first line",)),
        ("empty file", "", ("first line",)),
        ("times going back", REQUESTS_HEADER + "\nR1,9.85,0,7\nR2,3.10,0,12\n", ("line 3", "time_s")),
        ("too few cells", REQUESTS_HEADER + "\nR1,3.10,0\n", ("line 2", "4")),
        ("too many cells", REQUESTS_HEADER + "\nR1,3.10,0,7,E1\n", ("line 2", "4")),
        ("time is not a number", REQUESTS_HEADER + "\nR1,soon,0,7\n", ("line 2", "time_s")),
        ("time is not finite", REQUESTS_HEADER + "\nR1,inf,0,7\n", ("line 2", "time_s")),
        ("negative time", REQUESTS_HEADER + "\nR1,-1.0,0,7\n", ("line 2", "time_s")),
        ("decimal comma", REQUESTS_HEADER + '\nR1,"3,10",0,7\n', ("line 2", "time_s")),
        ("floor with a fraction", REQUESTS_HEADER + "\nR1,3.10,0.5,7\n", ("line 2", "src")),
        ("floor is text", REQUESTS_HEADER + "\nR1,3.10,0,top\n", ("line 2", "dst")),
        ("empty id", REQUESTS_HEADER + "\n,3.10,0,7\n", ("line 2", "request_id")),
        ("an id twice", REQUESTS_HEADER + "\nR1,3.10,0,7\nR1,4.00,0,9\n", ("line 3", "request_id", "R1")),
        ("rule 6, same floor", REQUESTS_HEADER + "\nR1,3.10,4,4\n", ("line 2", "src", "dst", "rule 6")),
        ("rule 6, nobody serves both", REQUESTS_HEADER + "\nR1,3.10,5,30\n", ("line 2", "rule 6")),
    ],
)
def test_tc_con_15_a_broken_request_file_is_refused(
    tmp_path: Path, label: str, text: str, words: tuple[str, ...]
) -> None:
    """TC-CON-15: a wrong header, times that go back, bad cells and contract rule 6 are each refused."""
    path = write_text(tmp_path / "requests.csv", text)
    message = refusal(lambda: contract_io.read_requests(path, example_config()))
    assert "requests.csv" in message, label
    for word in words:
        assert word in message, f"{label}: the message does not say {word!r}: {message}"


def test_tc_con_16_rule_6_needs_one_elevator_that_serves_both_floors() -> None:
    """TC-CON-16: src and dst must differ, and one elevator must stop at both (contract rule 6)."""
    building = skipping_config().building
    contract_io.check_request(Request("R1", 1.0, 3, 0), building)
    contract_io.check_request(Request("R2", 1.0, 0, 7), building)
    split = refusal(lambda: contract_io.check_request(Request("R3", 1.0, 3, 7), building))
    assert "R3" in split and "rule 6" in split
    same = refusal(lambda: contract_io.check_request(Request("R4", 1.0, 3, 3), building))
    assert "R4" in same and "rule 6" in same
    outside = refusal(lambda: contract_io.check_request(Request("R5", 1.0, 0, 21), building))
    assert "R5" in outside


def test_tc_con_17_a_request_file_is_not_utf_8(tmp_path: Path) -> None:
    """TC-CON-17: a request file in another encoding is refused in plain words."""
    path = tmp_path / "requests.csv"
    path.write_bytes(REQUESTS_HEADER.encode() + b"\nR\xe9,3.10,0,7\n")
    assert "UTF-8" in refusal(lambda: contract_io.read_requests(path, example_config()))


# ---------------------------------------------------------------------------
# TESTS: output.csv
# ---------------------------------------------------------------------------


def test_tc_con_18_the_contracts_output_example_comes_out_to_the_letter(tmp_path: Path) -> None:
    """TC-CON-18: the three rows of contract section 12, given backwards, come out as printed there."""
    rows = [
        OutputRow("R1", 22.216666666666665, 0, 7, "E1", DROPOFF, 7, 1),
        OutputRow("R1", 5.1, 0, 7, "E1", PICKUP, 0, 1),
        OutputRow("R1", 3.1, 0, 7, "E1", ASSIGN, 0, 1),
    ]
    path = tmp_path / "output.csv"
    contract_io.write_output(path, rows)
    expected = (
        f"{OUTPUT_HEADER}\nR1,3.10,0,7,E1,ASSIGN,0\nR1,5.10,0,7,E1,PICKUP,0\nR1,22.22,0,7,E1,DROPOFF,7\n"
    )
    assert path.read_bytes() == expected.encode()
    assert rows[0].event == DROPOFF  # the caller's list is left as it was


def test_tc_con_19_output_rows_are_sorted_by_printed_time_then_number_then_event(tmp_path: Path) -> None:
    """TC-CON-19: rows are ordered by the time as printed, then by number, then ASSIGN, PICKUP, DROPOFF."""
    rows = [
        OutputRow("R3", 100.0, 5, 0, "E2", DROPOFF, 0, 3),
        OutputRow("R3", 30.0, 5, 0, "E2", PICKUP, 5, 3),  # the doors were open: PICKUP at the ASSIGN time
        OutputRow("R3", 30.0, 5, 0, "E2", ASSIGN, 5, 3),
        OutputRow("R2", 22.2151, 7, 9, "E1", PICKUP, 7, 2),  # earlier than R1's drop-off, printed the same
        OutputRow("R1", 22.2167, 0, 7, "E1", DROPOFF, 7, 1),
        OutputRow("R2", 9.85, 7, 9, "E1", ASSIGN, 7, 2),
        OutputRow("R2", 29.996, 7, 9, "E1", DROPOFF, 9, 2),  # prints 30.00, the same as R3's rows
        OutputRow("R1", 5.1, 0, 7, "E1", PICKUP, 0, 1),
        OutputRow("R1", 3.1, 0, 7, "E1", ASSIGN, 0, 1),
    ]
    path = tmp_path / "output.csv"
    contract_io.write_output(path, rows)
    assert path.read_text(encoding="utf-8").splitlines() == [
        OUTPUT_HEADER,
        "R1,3.10,0,7,E1,ASSIGN,0",
        "R1,5.10,0,7,E1,PICKUP,0",
        "R2,9.85,7,9,E1,ASSIGN,7",  # 9.85 before 22.22: by value, not as text
        "R1,22.22,0,7,E1,DROPOFF,7",
        "R2,22.22,7,9,E1,PICKUP,7",
        "R2,30.00,7,9,E1,DROPOFF,9",
        "R3,30.00,5,0,E2,ASSIGN,5",
        "R3,30.00,5,0,E2,PICKUP,5",
        "R3,100.00,5,0,E2,DROPOFF,0",
    ]


def test_tc_con_20_an_output_row_with_an_unknown_event_is_refused(tmp_path: Path) -> None:
    """TC-CON-20: only ASSIGN, PICKUP and DROPOFF may be written; anything else is a bug of the caller."""
    rows = [OutputRow("R1", 3.1, 0, 7, "E1", "BOARD", 0, 1)]
    assert "BOARD" in refusal(lambda: contract_io.write_output(tmp_path / "output.csv", rows))


# ---------------------------------------------------------------------------
# TESTS: message bodies
# ---------------------------------------------------------------------------


def test_tc_con_21_message_bodies_go_both_ways() -> None:
    """TC-CON-21: state, request and response turn into contract bodies and back without loss."""
    state = StateReport("E1", 12.55, 3, (7, 12), 2, 160.0)
    body = contract_io.state_to_body(state)
    assert body == {
        "elevator_id": "E1",
        "time_s": 12.55,
        "floor": 3,
        "queue": [7, 12],
        "persons": 2,
        "load_kg": 160.0,
    }
    assert contract_io.body_to_state(json.loads(json.dumps(body))) == state
    bare = StateReport("E2", 0.0, 10, ())
    assert contract_io.state_to_body(bare) == {"elevator_id": "E2", "time_s": 0.0, "floor": 10, "queue": []}
    assert contract_io.body_to_state(contract_io.state_to_body(bare)) == bare
    assert bare.persons is None and bare.load_kg is None
    request = Request("R13~2", 19.900000000000002, 0, 5)
    request_body = contract_io.request_to_body(request)
    assert request_body == {"request_id": "R13~2", "time_s": 19.900000000000002, "src": 0, "dst": 5}
    assert contract_io.body_to_request(json.loads(json.dumps(request_body))) == request
    response_body = contract_io.response_to_body("R1", "E2")
    assert response_body == {"request_id": "R1", "elevator_id": "E2"}
    assert contract_io.body_to_response(response_body) == ("R1", "E2")
    whole = contract_io.body_to_request({"request_id": "R1", "time_s": 3, "src": 0, "dst": 7})
    assert whole == Request("R1", 3.0, 0, 7) and isinstance(whole.time_s, float)


@pytest.mark.parametrize(("label", "kind", "body", "word"), BAD_BODIES, ids=[row[0] for row in BAD_BODIES])
def test_tc_con_22_a_body_with_an_unknown_missing_or_wrong_typed_key_is_refused(
    label: str, kind: str, body: Any, word: str
) -> None:
    """TC-CON-22: the body readers refuse unknown keys, missing keys and wrong types, and name the key."""
    message = refusal(lambda: read_body(kind, body))
    assert word in message, f"{label}: {message}"


def test_tc_con_23_our_bodies_and_the_class_schema_agree() -> None:
    """TC-CON-23: the bodies we write pass the class schema, and the schema refuses every body we refuse."""
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    names = {"state": "ElevatorState", "request": "Request", "response": "Response"}
    validators = {
        kind: jsonschema.Draft202012Validator({"$ref": f"#/$defs/{name}", "$defs": schema["$defs"]})
        for kind, name in names.items()
    }
    assert validators["state"].is_valid(
        contract_io.state_to_body(StateReport("E1", 12.55, 3, (7, 12), 2, 160.0))
    )
    assert validators["state"].is_valid(contract_io.state_to_body(StateReport("E2", 0.0, 10, ())))
    assert validators["request"].is_valid(contract_io.request_to_body(Request("R1", 3.1, 0, 7)))
    assert validators["response"].is_valid(contract_io.response_to_body("R1", "E1"))
    for label, kind, body, _word in BAD_BODIES:
        assert not validators[kind].is_valid(body), f"{label}: the schema accepts it"


# ---------------------------------------------------------------------------
# TESTS: the records
# ---------------------------------------------------------------------------


def test_tc_con_24_a_trip_knows_its_direction_and_starts_with_nothing_recorded() -> None:
    """TC-CON-24: Trip.want is +1 up and -1 down; every time and the elevator are empty until they happen."""
    up = Trip(number=1, request_id="R1", first_id="R1", t_first=3.1, t_req=3.1, src=0, dst=7)
    down = Trip(
        number=2,
        request_id="R2~2",
        first_id="R2",
        t_first=4.0,
        t_req=19.9,
        src=12,
        dst=0,
        attempt=2,
        draw=-0.4,
    )
    assert (up.want, down.want) == (1, -1)
    assert (up.attempt, up.draw) == (1, 0.0)
    for trip in (up, down):
        times = (trip.pickup_s, trip.dropoff_s, trip.arrival_s, trip.boarded_s, trip.exited_s, trip.left_s)
        assert times == (None, None, None, None, None, None)
        assert trip.elevator_id is None
    up.pickup_s = 5.1  # a trip is a mutable record: the machine fills it in as things happen
    assert up.pickup_s == 5.1
