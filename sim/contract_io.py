"""Reads and writes the class format: the config file, requests.csv, output.csv and the message bodies.

This is the ONLY Python file that knows the names of the class contract (decision D4, PLAN I4).
When the class changes its format, this file changes, and allocator/core/protocol.c on the C side.
It checks the structure with its own code (required keys, types, no extra keys, number ranges) and the
contract's rules 1 to 7 (contract section 13), so the demo needs no extra package.
Every refusal is a ContractError whose message names the key in plain words.

Not run on its own. Its tests: python -m pytest tests/test_contract_io.py
"""

import copy
import csv
import json
import math
import re
from pathlib import Path
from typing import Any

from sim.model import (
    ASSIGN,
    DROPOFF,
    PICKUP,
    Building,
    ElevatorModel,
    OutputRow,
    Request,
    SimConfig,
    StateReport,
)

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REQUESTS_HEADER = "request_id,time_s,src,dst"  # first line of requests.csv (contract section 11)
OUTPUT_HEADER = "request_id,time_s,src,dst,elevator_id,event,floor"  # first line of output.csv (section 12)
REQUEST_COLUMNS = REQUESTS_HEADER.split(",")  # the cells of one row of requests.csv
OUTPUT_COLUMNS = OUTPUT_HEADER.split(",")  # the cells of one row of output.csv
OUTPUT_TIME_FORMAT = "{:.2f}"  # times in output.csv are printed with 2 decimals (decision D13)
EVENT_ORDER = (ASSIGN, PICKUP, DROPOFF)  # rows of one request at one printed time go in this order (D13)
BUILDING_TYPES = ("office", "residential", "hotel", "hospital", "mixed")  # contract section 6
MAX_RANGE_FLOORS = 10000  # a floors range wider than this is a typing mistake, not a building
CSV_TIME = re.compile(r"[0-9]+(\.[0-9]+)?([eE][-+]?[0-9]+)?")  # a time cell: digits, "." as decimal point
CSV_FLOOR = re.compile(r"-?[0-9]+")  # a floor cell: a whole number


class ContractError(ValueError):
    """A file or a message does not follow the class contract. The message names the key."""


# ---------------------------------------------------------------------------
# PUBLIC: the config
# ---------------------------------------------------------------------------


def load_config(path: Path | str) -> SimConfig:
    """Reads a contract config file and checks it.

    path: the JSON file (UTF-8).
    Returns the config as our own record.
    Raises ContractError when the file is not UTF-8, not JSON, or breaks the contract;
    OSError when it cannot be read.
    """
    name = Path(path).name
    try:
        text = Path(path).read_text(
            encoding="utf-8-sig"
        )  # a file saved by a Windows editor may start with a mark
        return parse_config(loads_strict(text))
    except UnicodeDecodeError:
        raise ContractError(f"{name} is not a UTF-8 text file") from None
    except ContractError as error:
        raise ContractError(f"{name}: {error}") from None


def loads_strict(text: str) -> Any:
    """Returns the parsed JSON of a text, refusing what plain json.loads lets through.

    text: one JSON value.
    Raises ContractError for text that is not JSON, a key written twice in one object, and NaN or Infinity.
    """
    try:
        return json.loads(text, object_pairs_hook=_object_without_repeats, parse_constant=_refuse_constant)
    except json.JSONDecodeError as error:
        raise ContractError(
            f"not valid JSON (line {error.lineno}, column {error.colno}: {error.msg})"
        ) from None


def parse_config(obj: object) -> SimConfig:
    """Checks a parsed contract config (SimulationConfig) and turns it into our own record.

    obj: the parsed JSON, from a file or from the body of a config message.
    Returns the config; its raw field is a copy of obj.
    Raises ContractError for a wrong structure and for contract rules 1 to 5 and 7.
    """
    root = _object(obj, "the config", ("seed", "building"))
    seed = _whole(root["seed"], "seed")
    building = _parse_building(root["building"], "building")
    return SimConfig(seed, building, copy.deepcopy(root))


def config_to_body(config: SimConfig) -> dict[str, Any]:
    """Returns the body of the config message: the contract object exactly as it was read.

    config: a config made by parse_config or load_config.
    """
    return copy.deepcopy(config.raw)


# ---------------------------------------------------------------------------
# PUBLIC: requests.csv and output.csv
# ---------------------------------------------------------------------------


def read_requests(path: Path | str, config: SimConfig) -> list[Request]:
    """Reads a requests.csv file. Rows with the same time keep their file order (PLAN I4).

    path: the CSV file (UTF-8). config: the building the requests are for.
    Returns the requests in file order.
    Raises ContractError for a wrong header, a bad cell, an id used twice, times that go back,
    and contract rule 6; the message names the file and the line.
    """
    name = Path(path).name
    requests: list[Request] = []
    seen_ids: set[str] = set()
    try:
        with open(path, encoding="utf-8-sig", newline="") as file:
            if file.readline().rstrip("\r\n") != REQUESTS_HEADER:
                raise ContractError(f"{name}: the first line must be exactly {REQUESTS_HEADER}")
            reader = csv.reader(file)
            for cells in reader:
                if not cells:
                    continue  # an empty line, usually the last one
                where = f"{name} line {reader.line_num + 1}"
                request = _row_to_request(cells, where)
                if request.request_id in seen_ids:
                    raise ContractError(f'{where}: request_id "{request.request_id}" is used twice')
                if requests and request.time_s < requests[-1].time_s:
                    raise ContractError(f"{where}: time_s goes back; the rows must be sorted by time_s")
                _check_rule_6(request, config.building, where)
                seen_ids.add(request.request_id)
                requests.append(request)
    except UnicodeDecodeError:
        raise ContractError(f"{name} is not a UTF-8 text file") from None
    return requests


def write_requests(path: Path | str, requests: list[Request]) -> None:
    """Writes a requests.csv file. Times are written in full, so reading the file gives the same numbers.

    path: the file to write (UTF-8, Unix line ends). requests: the rows, already sorted by time.
    """
    with open(path, "w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(REQUEST_COLUMNS)
        for request in requests:
            writer.writerow([request.request_id, repr(float(request.time_s)), request.src, request.dst])


def check_request(request: Request, building: Building) -> None:
    """Checks contract rule 6: src and dst differ, and at least one elevator stops at both.

    request: the request to check. building: the building it is for.
    Raises ContractError when the rule is broken.
    """
    _check_rule_6(request, building, f'request "{request.request_id}"')


def write_output(path: Path | str, rows: list[OutputRow]) -> None:
    """Writes output.csv: times with 2 decimals; rows sorted by the time as printed, then by number,
    then ASSIGN, PICKUP, DROPOFF (decision D13).

    path: the file to write (UTF-8, Unix line ends). rows: the events, in any order; the list is not changed.
    Raises ContractError for a row whose event is not one of the three.
    """
    keyed: list[tuple[float, int, int, str, OutputRow]] = []
    for row in rows:
        if row.event not in EVENT_ORDER:
            raise ContractError(f'output row of "{row.request_id}": unknown event "{row.event}"')
        printed = OUTPUT_TIME_FORMAT.format(row.time_s)
        keyed.append((float(printed), row.number, EVENT_ORDER.index(row.event), printed, row))
    keyed.sort(key=lambda item: item[:3])
    with open(path, "w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(OUTPUT_COLUMNS)
        for _time, _number, _rank, printed, row in keyed:
            writer.writerow(
                [row.request_id, printed, row.src, row.dst, row.elevator_id, row.event, row.floor]
            )


# ---------------------------------------------------------------------------
# PUBLIC: message bodies
# ---------------------------------------------------------------------------


def state_to_body(state: StateReport) -> dict[str, Any]:
    """Returns the contract body (ElevatorState) of a state report.

    state: the report; persons and load_kg are left out when they are None.
    """
    body: dict[str, Any] = {
        "elevator_id": state.elevator_id,
        "time_s": state.time_s,
        "floor": state.floor,
        "queue": list(state.queue),
    }
    if state.persons is not None:
        body["persons"] = state.persons
    if state.load_kg is not None:
        body["load_kg"] = state.load_kg
    return body


def body_to_state(body: object) -> StateReport:
    """Returns the state report held in a contract body (ElevatorState).

    body: the parsed JSON body of a state message.
    Raises ContractError for an unknown, missing or wrong-typed key.
    """
    obj = _object(body, "state", ("elevator_id", "time_s", "floor", "queue"), ("persons", "load_kg"))
    queue = _list(obj["queue"], "state.queue")
    persons = None
    if "persons" in obj:
        persons = _whole(obj["persons"], "state.persons", 0)
    load_kg = None
    if "load_kg" in obj:
        load_kg = _number(obj["load_kg"], "state.load_kg")
    return StateReport(
        elevator_id=_text(obj["elevator_id"], "state.elevator_id"),
        time_s=_number(obj["time_s"], "state.time_s"),
        floor=_whole(obj["floor"], "state.floor"),
        queue=tuple(_whole(stop, f"state.queue[{index}]") for index, stop in enumerate(queue)),
        persons=persons,
        load_kg=load_kg,
    )


def request_to_body(request: Request) -> dict[str, Any]:
    """Returns the contract body (Request) of a request. request: the request to send."""
    return {
        "request_id": request.request_id,
        "time_s": request.time_s,
        "src": request.src,
        "dst": request.dst,
    }


def body_to_request(body: object) -> Request:
    """Returns the request held in a contract body (Request). Rule 6 is not checked here: see check_request.

    body: the parsed JSON body of a request message.
    Raises ContractError for an unknown, missing or wrong-typed key.
    """
    obj = _object(body, "request", ("request_id", "time_s", "src", "dst"))
    return Request(
        request_id=_text(obj["request_id"], "request.request_id", non_empty=True),
        time_s=_number(obj["time_s"], "request.time_s"),
        src=_whole(obj["src"], "request.src"),
        dst=_whole(obj["dst"], "request.dst"),
    )


def response_to_body(request_id: str, elevator_id: str) -> dict[str, Any]:
    """Returns the contract body (Response) of an answer.

    request_id: the request that is answered. elevator_id: the elevator that was chosen.
    """
    return {"request_id": request_id, "elevator_id": elevator_id}


def body_to_response(body: object) -> tuple[str, str]:
    """Returns (request_id, elevator_id) from a contract body (Response).

    body: the parsed JSON body of a response message.
    Raises ContractError for an unknown, missing or wrong-typed key.
    """
    obj = _object(body, "response", ("request_id", "elevator_id"))
    return _text(obj["request_id"], "response.request_id"), _text(obj["elevator_id"], "response.elevator_id")


def body_to_service(body: object) -> tuple[str, float, bool]:
    """Returns (elevator_id, time_s, in_service) from the body of our own service message (BUILD_SPEC 8.3).

    body: the parsed JSON body.
    Raises ContractError for an unknown, missing or wrong-typed key; 1 is not true here (rule V6).
    """
    obj = _object(body, "service", ("elevator_id", "time_s", "in_service"))
    if not isinstance(obj["in_service"], bool):
        raise ContractError("service.in_service must be true or false")
    elevator_id = _text(obj["elevator_id"], "service.elevator_id", non_empty=True)
    return elevator_id, _number(obj["time_s"], "service.time_s"), obj["in_service"]


def body_to_method(body: object) -> str:
    """Returns the method's name from the body of our own method message (BUILD_SPEC 8.3).

    body: the parsed JSON body. Raises ContractError for an unknown, missing or wrong-typed key.
    """
    obj = _object(body, "method", ("name",))
    return _text(obj["name"], "method.name")


def config_occupants(config: SimConfig) -> int | None:
    """Returns how many people the config's metadata says the building holds, or None when it says nothing.

    config: a config made by parse_config, so the value was already checked to be a whole number.
    The allocator checks its range (rule V5) although it keeps nothing of it.
    """
    metadata = config.raw["building"].get("metadata", {})
    occupants: int | None = metadata.get("occupants")
    return occupants


# ---------------------------------------------------------------------------
# HELPERS: one value
# ---------------------------------------------------------------------------


def _object(
    value: object, where: str, required: tuple[str, ...], optional: tuple[str, ...] = ()
) -> dict[str, Any]:
    """Returns a value when it is a JSON object with every required key and no key outside the two lists.

    value: the parsed JSON. where: its place, for the message. required, optional: the allowed keys.
    """
    if not isinstance(value, dict):
        raise ContractError(f"{where} must be an object")
    for key in value:
        if key not in required and key not in optional:
            raise ContractError(f'{where}: unknown key "{key}" (the contract allows no extra keys)')
    for key in required:
        if key not in value:
            raise ContractError(f'{where}: the key "{key}" is missing')
    return value


def _list(value: object, where: str) -> list[Any]:
    """Returns a value when it is a JSON array. value: the parsed JSON. where: its place, for the message."""
    if not isinstance(value, list):
        raise ContractError(f"{where} must be an array")
    return value


def _whole(value: object, where: str, low: int | None = None) -> int:
    """Returns a value when it is a whole number. 42.0 and true are not whole numbers here (BUILD_SPEC V4).

    value: the parsed JSON. where: its place, for the message. low: the smallest allowed value, if any.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise ContractError(f"{where} must be a whole number")
    if low is not None and value < low:
        raise ContractError(f"{where} must be {low} or more")
    return value


def _number(value: object, where: str, above_zero: bool = False) -> float:
    """Returns a value as a float when it is a finite number, 0 or more.

    value: the parsed JSON. where: its place, for the message. above_zero: True when 0 itself is not allowed.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ContractError(f"{where} must be a number")
    try:
        number = float(value)
    except OverflowError:
        number = math.inf
    if not math.isfinite(number):
        raise ContractError(f"{where} must be a finite number")
    if above_zero and number <= 0.0:
        raise ContractError(f"{where} must be above 0")
    if number < 0.0:
        raise ContractError(f"{where} must be 0 or more")
    return number


def _text(value: object, where: str, non_empty: bool = False) -> str:
    """Returns a value when it is text.

    value: the parsed JSON. where: its place, for the message. non_empty: True when "" is not allowed.
    """
    if not isinstance(value, str):
        raise ContractError(f"{where} must be text")
    if non_empty and value == "":
        raise ContractError(f"{where} must not be empty")
    return value


def _object_without_repeats(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Returns one JSON object as a dict, refusing a key that is written twice. pairs: its keys and values."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ContractError(f'the key "{key}" is written twice in one object')
        result[key] = value
    return result


def _refuse_constant(word: str) -> Any:
    """Refuses NaN, Infinity and -Infinity, which are not JSON. word: the word that was found."""
    raise ContractError(f"{word} is not a JSON number")


# ---------------------------------------------------------------------------
# HELPERS: the parts of a config
# ---------------------------------------------------------------------------


def _parse_floors(value: object, where: str) -> tuple[int, ...]:
    """Returns the floors of a contract Floors value, sorted (contract section 3): a range or an array.

    value: the parsed JSON. where: its place, for the message.
    """
    if isinstance(value, list):
        floors = [_whole(floor, f"{where}[{index}]") for index, floor in enumerate(value)]
        if len(floors) == 0:
            raise ContractError(f"{where} must hold at least one floor")
        if len(set(floors)) != len(floors):
            raise ContractError(f"{where} holds the same floor twice")
        return tuple(sorted(floors))
    if not isinstance(value, dict):
        raise ContractError(f"{where} must be a range with min and max, or an array of floors")
    span = _object(value, where, ("min", "max"))
    low = _whole(span["min"], f"{where}.min")
    high = _whole(span["max"], f"{where}.max")
    if high < low:
        raise ContractError(f"{where}: max must not be below min (contract rule 4)")
    if high - low >= MAX_RANGE_FLOORS:
        raise ContractError(f"{where}: a range of more than {MAX_RANGE_FLOORS} floors is not supported")
    return tuple(range(low, high + 1))


def _parse_building(value: object, where: str) -> Building:
    """Returns the building of a contract Building value, with rules 1, 2, 3 and 7 checked.

    value: the parsed JSON. where: its place, for the message.
    """
    obj = _object(value, where, ("name", "floors", "elevators"), ("address", "metadata"))
    name = _text(obj["name"], f"{where}.name", non_empty=True)
    if "address" in obj:
        _text(obj["address"], f"{where}.address")
    floors = _parse_floors(obj["floors"], f"{where}.floors")
    lobby_floor = None
    if "metadata" in obj:
        lobby_floor = _parse_metadata(obj["metadata"], f"{where}.metadata", floors)
    items = _list(obj["elevators"], f"{where}.elevators")
    if len(items) == 0:
        raise ContractError(f"{where}.elevators must hold at least one elevator")
    elevators: list[ElevatorModel] = []
    for index, item in enumerate(items):
        place = f"{where}.elevators[{index}]"
        elevator = _parse_elevator(item, place, floors)
        for earlier in elevators:
            if earlier.id == elevator.id:
                raise ContractError(f'{place}.id: the id "{elevator.id}" is used twice (contract rule 1)')
        elevators.append(elevator)
    return Building(name, floors, lobby_floor, tuple(elevators))


def _parse_metadata(value: object, where: str, building_floors: tuple[int, ...]) -> int | None:
    """Returns the lobby floor of a contract BuildingMetadata value, or None; checks the other keys too.

    value: the parsed JSON. where: its place, for the message. building_floors: the floors of the building.
    """
    obj = _object(value, where, (), ("building_type", "lobby_floor", "occupants", "timezone", "notes"))
    if "building_type" in obj and obj["building_type"] not in BUILDING_TYPES:
        raise ContractError(f"{where}.building_type must be one of: {', '.join(BUILDING_TYPES)}")
    if "occupants" in obj:
        _whole(obj["occupants"], f"{where}.occupants", 0)
    for key in ("timezone", "notes"):
        if key in obj:
            _text(obj[key], f"{where}.{key}")
    if "lobby_floor" not in obj:
        return None
    lobby_floor = _whole(obj["lobby_floor"], f"{where}.lobby_floor")
    if lobby_floor not in building_floors:
        raise ContractError(
            f"{where}.lobby_floor {lobby_floor} is not a floor of the building (contract rule 7)"
        )
    return lobby_floor


def _parse_elevator(value: object, where: str, building_floors: tuple[int, ...]) -> ElevatorModel:
    """Returns one elevator of a contract Elevator value, with rules 2, 3 and 5 checked.

    value: the parsed JSON. where: its place, for the message. building_floors: the floors of the building.
    """
    required = (
        "id",
        "floors",
        "initial_floor",
        "max_weight_kg",
        "max_persons",
        "door_open_s",
        "door_close_s",
        "max_speed_floors_per_s",
        "acceleration_floors_per_s2",
        "boarding_time_s",
    )
    obj = _object(value, where, required)
    floors = _parse_floors(obj["floors"], f"{where}.floors")
    for floor in floors:
        if floor not in building_floors:
            raise ContractError(
                f"{where}.floors: floor {floor} is not a floor of the building (contract rule 2)"
            )
    initial_floor = _whole(obj["initial_floor"], f"{where}.initial_floor")
    if initial_floor not in floors:
        raise ContractError(
            f"{where}.initial_floor {initial_floor} is not one of this elevator's floors (contract rule 3)"
        )
    boarding = _object(obj["boarding_time_s"], f"{where}.boarding_time_s", ("mean", "std", "min"))
    mean = _number(boarding["mean"], f"{where}.boarding_time_s.mean", above_zero=True)
    least = _number(boarding["min"], f"{where}.boarding_time_s.min")
    if least > mean:
        raise ContractError(f"{where}.boarding_time_s: min must not be above mean (contract rule 5)")
    return ElevatorModel(
        id=_text(obj["id"], f"{where}.id", non_empty=True),
        floors=floors,
        initial_floor=initial_floor,
        max_weight_kg=_number(obj["max_weight_kg"], f"{where}.max_weight_kg", above_zero=True),
        max_persons=_whole(obj["max_persons"], f"{where}.max_persons", 1),
        door_open_s=_number(obj["door_open_s"], f"{where}.door_open_s"),
        door_close_s=_number(obj["door_close_s"], f"{where}.door_close_s"),
        v_max=_number(obj["max_speed_floors_per_s"], f"{where}.max_speed_floors_per_s", above_zero=True),
        accel=_number(
            obj["acceleration_floors_per_s2"], f"{where}.acceleration_floors_per_s2", above_zero=True
        ),
        boarding_mean_s=mean,
        boarding_std_s=_number(boarding["std"], f"{where}.boarding_time_s.std"),
        boarding_min_s=least,
    )


# ---------------------------------------------------------------------------
# HELPERS: requests
# ---------------------------------------------------------------------------


def _row_to_request(cells: list[str], where: str) -> Request:
    """Returns the request of one row of requests.csv.

    cells: the cells of the row. where: the file and line, for the message.
    """
    if len(cells) != len(REQUEST_COLUMNS):
        raise ContractError(
            f"{where}: a row must have exactly {len(REQUEST_COLUMNS)} cells: {REQUESTS_HEADER}"
        )
    if cells[0] == "":
        raise ContractError(f"{where}: request_id must not be empty")
    if CSV_TIME.fullmatch(cells[1]) is None or not math.isfinite(float(cells[1])):
        raise ContractError(
            f'{where}: time_s must be a number of seconds, 0 or more, like 3.10; found "{cells[1]}"'
        )
    for key, cell in (("src", cells[2]), ("dst", cells[3])):
        if CSV_FLOOR.fullmatch(cell) is None:
            raise ContractError(f'{where}: {key} must be a whole floor number; found "{cell}"')
    return Request(cells[0], float(cells[1]), int(cells[2]), int(cells[3]))


def _check_rule_6(request: Request, building: Building, where: str) -> None:
    """Checks contract rule 6 for one request.

    request: the request. building: the building. where: what the message names first.
    """
    if request.src == request.dst:
        raise ContractError(f"{where}: src and dst are the same floor, {request.src} (contract rule 6)")
    for elevator in building.elevators:
        if elevator.serves(request.src) and elevator.serves(request.dst):
            return
    raise ContractError(
        f"{where}: no elevator stops at both src {request.src} and dst {request.dst} (contract rule 6)"
    )
