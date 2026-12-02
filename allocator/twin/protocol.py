"""One message line in, exactly one reply line out: the twin of allocator/core/protocol.c (BUILD_SPEC 8.3).

TwinAllocator.handle_line(line) answers every line with one reply line of the same type as the C core: `ack`,
`response`, `prediction`, `explanation`, `info` or `error`, with the same ids. Every reading of a contract
body goes through sim/contract_io.py (decision D4); this file adds what the C reader checks on top of the
contract: the ranges and limits of alloc_limits.h (rules V4, V5, V7, V12), the length of a number's text, and
that the strings whose text is kept (keys, the type, ids, a method name, a building type) hold no escape. A
bad line changes nothing: the allocator's record is only touched by an alloc_ function after every check
passed. Replies are written with json.dumps, so floats are written with repr.

The part of model.c that takes the config and the messages about one elevator lives here too:
alloc_set_config, alloc_on_state, alloc_on_service, alloc_predict; they hand every report to the tracked
model of allocator/twin/model.py (BUILD_SPEC 7). `predict` and `explain` answer in pages (BUILD_SPEC
8.3, D45, D49).

Not run on its own: python -m allocator.twin runs it. Its tests: python -m pytest tests/test_twin.py
"""

import json
import re
from collections.abc import Callable
from typing import Any

from allocator.twin import methods, model, state
from sim import contract_io
from sim.contract_io import ContractError
from sim.model import SimConfig, StateReport
from sim.motion import EPS

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

BUILD_NAME = "twin"  # which build answers; `info` reports it ("pc" for the C stand-in)
NO_FIELD = -1  # a word that is not in a list, as in protocol.c
ESCAPED_TEXT = "\x01"  # what a string with an escape reads as: no string without one can hold this byte
ESCAPED_TOKEN = '"\\u0001"'  # the JSON string put in its place before the line is decoded
STRING_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"', re.DOTALL)  # one JSON string, quotes included
GOOD_ESCAPE = re.compile(r'\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4})')  # the escapes JSON knows (RFC 8259, 7)
CONTROL_BYTE = re.compile(r"[\x00-\x1f]")  # never raw inside a string (rule V7)
WORDS_LINE_TOO_LONG = "line too long"  # rule V8, the same words as protocol.c
WORDS_NOT_UTF8 = "the line is not UTF-8"  # rule V1
# What each ALLOC_ERR_ code means, in plain words; the place in the list is the code without its sign.
ERROR_WORDS = (
    "no error",
    "config must come first",
    "not supported yet",
    "too few or too many elevators in the building",
    "the building spans too many floors",
    "two elevators have the same id (contract rule 1)",
    "an elevator stops at a floor the building does not have (contract rule 2)",
    "an elevator starts at a floor it does not stop at (contract rule 3)",
    "the smallest boarding time is above the mean (contract rule 5)",
    "the lobby is not a floor of the building (contract rule 7)",
    "unknown elevator",
    "time_s goes back",
    "src and dst are the same floor (contract rule 6)",
    "no elevator in service stops at both floors (contract rule 6)",
    "unknown method",
    "too many open trips",
    "no request was answered since the config",
)
ACK = '{"type":"ack","body":{}}'

# ---------------------------------------------------------------------------
# PUBLIC: the allocator behind the lines
# ---------------------------------------------------------------------------


class TwinAllocator:
    """The twin allocator. a: everything it knows (allocator/twin/state.py)."""

    def __init__(self) -> None:
        """Makes an allocator that has no config yet."""
        self.a: model.Allocator = model.Allocator()

    def handle_line(self, line: str) -> str:
        """Returns the one reply line to one message line, both without their newline (PLAN I2).

        line: the message; one trailing carriage return is white space, as in JSON.
        A line that is not UTF-8 (a lone surrogate), is 16,384 bytes or longer, or breaks any rule of
        BUILD_SPEC 8.3 gets an `error` reply and changes nothing.
        """
        try:
            size = len(line.encode("utf-8"))
        except UnicodeEncodeError:
            return _reply("error", {"message": WORDS_NOT_UTF8})
        if size >= state.LIMIT_LINE_BYTES:  # the limit counts the newline too (rule V8)
            return _reply("error", {"message": WORDS_LINE_TOO_LONG})
        try:
            return _handle(self.a, line)
        except (ValueError, RecursionError) as problem:  # ContractError and JSONDecodeError are ValueErrors
            return _reply("error", {"message": str(problem)})

    def handle_bytes(self, line: bytes) -> bytes:
        """Returns the reply line, with its newline, to one message line given as bytes (rule V1).

        line: the bytes of the line, without its newline. Bytes that are not UTF-8 get an `error`.
        """
        reply = _reply("error", {"message": WORDS_LINE_TOO_LONG})
        if len(line) < state.LIMIT_LINE_BYTES:
            try:
                reply = self.handle_line(line.decode("utf-8"))
            except UnicodeDecodeError:
                reply = _reply("error", {"message": WORDS_NOT_UTF8})
        return (reply + "\n").encode("utf-8")


# ---------------------------------------------------------------------------
# PUBLIC: what the allocator knows (model.c's part that is not the rules of BUILD_SPEC 7)
# ---------------------------------------------------------------------------


def alloc_set_config(a: model.Allocator, cfg: SimConfig) -> int:
    """Takes a new building and resets everything else, the method included.

    a: the allocator. cfg: the building; contract_io checked the contract's rules 1 to 5 and 7.
    Returns ALLOC_OK, or with nothing changed ALLOC_ERR_ELEVATOR_COUNT or ALLOC_ERR_FLOOR_SPAN.
    """
    building = cfg.building
    if len(building.elevators) < 1 or len(building.elevators) > state.LIMIT_ELEVATORS:
        return state.ALLOC_ERR_ELEVATOR_COUNT
    if building.floors[len(building.floors) - 1] - building.floors[0] + 1 > state.LIMIT_FLOORS:
        return state.ALLOC_ERR_FLOOR_SPAN
    a.configured = True
    a.method = state.ALLOC_METHOD_LEAST_ADDED_TIME  # the default after a config from M2b on (PLAN I1)
    a.time_s = 0.0
    a.requests = 0
    a.counters = state.Counters()
    a.config = cfg
    a.elevators = []
    a.tracked = []
    a.trips = []
    a.scratch = []
    a.passenger_kg = state.PASSENGER_KG
    a.before_s = []
    a.before_left = []
    a.explanation = state.Explanation()
    a.recent = [0] * state.PARK_WINDOW
    a.recent_count = 0
    a.recent_next = 0
    for elevator in building.elevators:  # at time 0 each stands empty at its initial floor (the contract)
        first = StateReport(elevator.id, 0.0, elevator.initial_floor, (), 0, 0.0)
        a.elevators.append(state.ElevatorState(first))
        a.tracked.append(model.Tracked(floor=elevator.initial_floor))
    return state.ALLOC_OK


def alloc_on_state(a: model.Allocator, elevator: int, report: StateReport) -> int:
    """Takes one state report: the tracked model reads it and keeps it as that elevator's latest.

    a: the allocator. elevator: its index, or a negative code from alloc_find_elevator. report: the report.
    Returns ALLOC_OK, ALLOC_ERR_NO_CONFIG, ALLOC_ERR_UNKNOWN_ELEVATOR or ALLOC_ERR_TIME_BACK.
    """
    code = check_message(a, elevator, report.time_s)
    if code != state.ALLOC_OK:
        return code
    model.on_state(a, elevator, report)
    a.time_s = report.time_s
    return state.ALLOC_OK


def alloc_on_service(a: model.Allocator, elevator: int, time_s: float, in_service: bool) -> int:
    """Takes an elevator out of service or puts it back.

    a: the allocator. elevator: its index or a negative code. time_s: the moment, seconds. in_service: on?
    Returns ALLOC_OK, ALLOC_ERR_NO_CONFIG, ALLOC_ERR_UNKNOWN_ELEVATOR or ALLOC_ERR_TIME_BACK.
    """
    code = check_message(a, elevator, time_s)
    if code != state.ALLOC_OK:
        return code
    model.catch_up(a, elevator, time_s)
    a.elevators[elevator].in_service = in_service
    a.time_s = time_s
    return state.ALLOC_OK


def alloc_predict(
    a: model.Allocator,
    pickups: list[float | None],
    dropoffs: list[float | None],
    opens: list[tuple[float, int] | None],
) -> int:
    """Forecasts every open trip and every elevator's next door opening with the look-ahead copies.

    a: the allocator. pickups, dropoffs: empty lists that get the forecast of each open trip, by its index
    in a.trips, in seconds (None: it will not happen, the passenger is left behind). opens: an empty list
    that gets, per elevator, the time (seconds) and floor of its next doors-open after now, or None.
    "Now" is the time of the last accepted message. Every elevator is caught up first (BUILD_SPEC 7).
    The counters events and visits keep the work of the last request.
    Returns the number of open trips, or ALLOC_ERR_NO_CONFIG.
    """
    if not a.configured:
        return state.ALLOC_ERR_NO_CONFIG
    events = a.counters.events
    visits = a.counters.visits
    for e in range(len(a.tracked)):
        model.catch_up(a, e, a.time_s)
    for _ in range(len(a.trips)):
        pickups.append(None)
        dropoffs.append(None)
    for e in range(len(a.tracked)):
        machine = model.look_ahead(a, e, a.time_s)
        next_open: tuple[float, int] | None = None
        for stop in machine.finished_stops:
            if next_open is None and stop.doors_open_s > a.time_s + EPS:
                next_open = (stop.doors_open_s, stop.floor)
        opens.append(next_open)
        for i in range(len(a.trips)):
            if a.trips[i].elevator == e:
                pickups[i] = a.scratch[i].pickup_s
                dropoffs[i] = a.scratch[i].dropoff_s
    a.counters.events = events
    a.counters.visits = visits
    return len(a.trips)


def alloc_find_elevator(a: model.Allocator, elevator_id: str) -> int:
    """Returns the index of the elevator with an id, ALLOC_ERR_NO_CONFIG or ALLOC_ERR_UNKNOWN_ELEVATOR.

    a: the allocator. elevator_id: the id, compared exactly.
    """
    if not a.configured or a.config is None:
        return state.ALLOC_ERR_NO_CONFIG
    for index, elevator in enumerate(a.config.building.elevators):
        if elevator.id == elevator_id:
            return index
    return state.ALLOC_ERR_UNKNOWN_ELEVATOR


def check_message(a: model.Allocator, elevator: int, time_s: float) -> int:
    """Checks what every message about one elevator needs: a config, a real elevator, a time not going back.

    a: the allocator. elevator: an index or a negative code. time_s: the message's time, seconds.
    Returns ALLOC_OK, ALLOC_ERR_NO_CONFIG, ALLOC_ERR_UNKNOWN_ELEVATOR or ALLOC_ERR_TIME_BACK.
    """
    if not a.configured:
        return state.ALLOC_ERR_NO_CONFIG
    if elevator < 0 or elevator >= len(a.elevators):
        return state.ALLOC_ERR_UNKNOWN_ELEVATOR
    if not (time_s >= a.time_s):
        return state.ALLOC_ERR_TIME_BACK
    return state.ALLOC_OK


# ---------------------------------------------------------------------------
# HELPERS: one handler for each message type
# ---------------------------------------------------------------------------
# Every handler gets the allocator and the parsed body, and returns the reply line. A problem raises
# ContractError with plain words; then nothing has changed.


def _on_config(a: model.Allocator, body: object) -> str:
    """Handles `config`: reads and checks the building; the allocator takes it only when all of it is good."""
    cfg = contract_io.parse_config(body)
    _check_range(cfg.seed, state.SEED_MIN, state.SEED_MAX, "seed")
    occupants = contract_io.config_occupants(cfg)
    if occupants is not None:
        _check_range(occupants, state.PERSONS_MIN, state.PERSONS_MAX, "the occupants")
    _check_floors(cfg.building.floors)
    for elevator in cfg.building.elevators:
        _check_id(elevator.id)
        _check_floors(elevator.floors)
        _check_range(elevator.initial_floor, state.FLOOR_MIN, state.FLOOR_MAX, "a floor")
        _check_range(elevator.max_weight_kg, state.WEIGHT_MIN_KG, state.WEIGHT_MAX_KG, "a weight")
        _check_range(elevator.max_persons, state.CAPACITY_MIN, state.CAPACITY_MAX, "a capacity")
        _check_range(elevator.door_open_s, state.DOOR_MIN_S, state.DOOR_MAX_S, "a door time")
        _check_range(elevator.door_close_s, state.DOOR_MIN_S, state.DOOR_MAX_S, "a door time")
        _check_range(elevator.v_max, state.SPEED_MIN, state.SPEED_MAX, "a speed")
        _check_range(elevator.accel, state.ACCEL_MIN, state.ACCEL_MAX, "an acceleration")
        _check_range(
            elevator.boarding_mean_s, state.BOARDING_MEAN_MIN_S, state.BOARDING_MAX_S, "a boarding time"
        )
        _check_range(elevator.boarding_std_s, state.BOARDING_MIN_S, state.BOARDING_MAX_S, "a boarding time")
        _check_range(elevator.boarding_min_s, state.BOARDING_MIN_S, state.BOARDING_MAX_S, "a boarding time")
    _check_code(alloc_set_config(a, cfg))
    return ACK


def _on_method(a: model.Allocator, body: object) -> str:
    """Handles `method`: chooses the method by its name."""
    name = contract_io.body_to_method(body)
    method = NO_FIELD
    if name in state.METHOD_NAMES:
        method = state.METHOD_NAMES.index(name)
    _check_code(methods.alloc_set_method(a, method))
    return ACK


def _on_service(a: model.Allocator, body: object) -> str:
    """Handles `service`: takes an elevator out of service or puts it back."""
    elevator_id, time_s, in_service = contract_io.body_to_service(body)
    _check_id(elevator_id)
    _check_range(time_s, state.TIME_MIN_S, state.TIME_MAX_S, "time_s")
    _check_code(alloc_on_service(a, alloc_find_elevator(a, elevator_id), time_s, in_service))
    return ACK


def _on_state(a: model.Allocator, body: object) -> str:
    """Handles `state`: one state report of one elevator."""
    report = contract_io.body_to_state(body)
    _check_id(report.elevator_id)
    _check_range(report.time_s, state.TIME_MIN_S, state.TIME_MAX_S, "time_s")
    _check_range(report.floor, state.FLOOR_MIN, state.FLOOR_MAX, "a floor")
    for stop in report.queue:
        _check_range(stop, state.FLOOR_MIN, state.FLOOR_MAX, "a floor")
    if report.persons is not None:
        _check_range(report.persons, state.PERSONS_MIN, state.PERSONS_MAX, "persons")
    if report.load_kg is not None:
        _check_range(report.load_kg, state.LOAD_MIN_KG, state.LOAD_MAX_KG, "the load")
    _check_code(alloc_on_state(a, alloc_find_elevator(a, report.elevator_id), report))
    return ACK


def _on_request(a: model.Allocator, body: object) -> str:
    """Handles `request`: asks for an elevator and names it in a `response`."""
    rq = contract_io.body_to_request(body)
    _check_id(rq.request_id)
    _check_range(rq.time_s, state.TIME_MIN_S, state.TIME_MAX_S, "time_s")
    _check_range(rq.src, state.FLOOR_MIN, state.FLOOR_MAX, "a floor")
    _check_range(rq.dst, state.FLOOR_MIN, state.FLOOR_MAX, "a floor")
    chosen = methods.alloc_on_request(a, rq)
    _check_code(chosen)
    assert a.config is not None  # a request was answered, so a config was taken
    return _reply(
        "response", contract_io.response_to_body(rq.request_id, a.config.building.elevators[chosen].id)
    )


def _on_park(a: model.Allocator, body: object) -> str:
    """Handles `park` (ours, D61): where an elevator that just went idle should wait, or null to stay."""
    if not isinstance(body, dict) or sorted(body) != ["elevator_id", "time_s"]:
        raise ContractError('park needs exactly "elevator_id" and "time_s"')
    elevator_id = body["elevator_id"]
    if not isinstance(elevator_id, str):
        raise ContractError("park.elevator_id must be text")
    _check_id(elevator_id)
    time_s = body["time_s"]
    if isinstance(time_s, bool) or not isinstance(time_s, int | float):
        raise ContractError("park.time_s must be a number")
    _check_range(time_s, state.TIME_MIN_S, state.TIME_MAX_S, "time_s")
    e = alloc_find_elevator(a, elevator_id)
    _check_code(check_message(a, e, time_s))
    model.catch_up(a, e, time_s)
    a.time_s = time_s
    floor = methods.alloc_park(a, e, time_s)
    return _reply("park", {"elevator_id": elevator_id, "floor": None if floor == state.NO_PARK else floor})


def _on_info(a: model.Allocator, body: object) -> str:
    """Handles `info`: the core's version, limits and counters, in the order protocol.c writes them."""
    if body != {}:
        raise ContractError("an object holds a key that is not allowed there")
    limits = {
        "elevators": state.LIMIT_ELEVATORS,
        "floors": state.LIMIT_FLOORS,
        "open_trips": state.LIMIT_OPEN_TRIPS,
        "line_bytes": state.LIMIT_LINE_BYTES,
        "reply_bytes": state.LIMIT_REPLY_BYTES,
        "id_bytes": state.LIMIT_ID_BYTES,
        "predict_page": state.LIMIT_PREDICT_PAGE,
        "explain_page": state.LIMIT_EXPLAIN_PAGE,
    }
    info: dict[str, Any] = {
        "core": state.ALLOC_CORE_VERSION,
        "build": BUILD_NAME,
        "method": state.METHOD_NAMES[a.method],
        "limits": limits,
        "counters": _counters(a),
        "memory": {"allocator_bytes": None, "free_heap": None, "min_free_stack": None},  # no C object here
        "timing": {"last_request_us": None, "worst_request_us": None},
    }
    return _reply("info", info)


def _on_predict(a: model.Allocator, body: object) -> str:
    """Handles `predict`: one page of the forecast, from the open trip `from` (BUILD_SPEC 8.3).

    A page holds at most LIMIT_PREDICT_PAGE trips, in the model's order; `next` is where the next page
    starts, null on the last; `elevators` comes only on the first page; a time that will not happen is null.
    """
    start = _read_from(body, state.LIMIT_OPEN_TRIPS)
    pickups: list[float | None] = []
    dropoffs: list[float | None] = []
    opens: list[tuple[float, int] | None] = []
    count = alloc_predict(a, pickups, dropoffs, opens)
    _check_code(count)
    assert a.config is not None  # alloc_predict found a config
    elevators = a.config.building.elevators
    end = min(start + state.LIMIT_PREDICT_PAGE, count)
    trips: list[dict[str, Any]] = []
    for i in range(start, end):
        item = a.trips[i]
        row: dict[str, Any] = {
            "number": item.trip.number,
            "elevator_id": elevators[item.elevator].id,
            "riding": item.riding,
        }
        row["pickup_s"] = pickups[i]
        row["dropoff_s"] = dropoffs[i]
        trips.append(row)
    body_out: dict[str, Any] = {"time_s": float(a.time_s), "trips": trips, "next": None}
    if end < count:
        body_out["next"] = end
    if start == 0:
        body_out["elevators"] = []
        for e in range(len(elevators)):
            seen: dict[str, Any] = {
                "elevator_id": elevators[e].id,
                "status": model.STATUS_NAMES[a.tracked[e].status],
            }
            seen["next_open_s"] = None
            seen["next_open_floor"] = None
            next_open = opens[e]
            if next_open is not None:
                seen["next_open_s"] = next_open[0]
                seen["next_open_floor"] = next_open[1]
            body_out["elevators"].append(seen)
    body_out["counters"] = _counters(a)
    return _reply("prediction", body_out)


def _on_explain(a: model.Allocator, body: object) -> str:
    """Handles `explain`: one page of the numbers kept when the last request was answered, from the
    candidate `from` (BUILD_SPEC 8.3, D49).

    A page holds at most LIMIT_EXPLAIN_PAGE candidates, in config order; `next` is where the next page
    starts, null on the last. A number that the method did not measure, or a time that will not happen,
    is null. `from` at or beyond the last candidate is an error.
    """
    start = _read_from(body, state.LIMIT_ELEVATORS)
    page: list[int] = []
    count = methods.alloc_explain(a, page, start, state.LIMIT_EXPLAIN_PAGE)
    _check_code(count)
    if start >= count:
        raise ContractError('"from" lies beyond the last candidate')
    assert a.config is not None  # alloc_explain found a config
    elevators = a.config.building.elevators
    explanation = a.explanation
    rows: list[dict[str, Any]] = []
    for e in page:
        c = explanation.candidates[e]
        row: dict[str, Any] = {"elevator_id": elevators[e].id, "has_room": c.has_room}
        row["cost_s"] = c.cost_s
        row["own_s"] = c.own_s
        row["added_s"] = c.added_s
        row["pickup_s"] = c.pickup_s
        row["arrival_s"] = c.arrival_s
        row["new_left"] = c.new_left
        rows.append(row)
    body_out: dict[str, Any] = {
        "number": explanation.number,
        "method": state.METHOD_NAMES[explanation.method],
        "chosen": elevators[explanation.chosen].id,
        "candidates": rows,
        "next": None,
    }
    if start + len(page) < count:
        body_out["next"] = start + len(page)
    return _reply("explanation", body_out)


HANDLERS: dict[str, Callable[[model.Allocator, object], str]] = {
    "config": _on_config,
    "method": _on_method,
    "service": _on_service,
    "state": _on_state,
    "request": _on_request,
    "info": _on_info,
    "predict": _on_predict,
    "explain": _on_explain,
    "park": _on_park,
}

# ---------------------------------------------------------------------------
# HELPERS: reading a line
# ---------------------------------------------------------------------------


def _handle(a: model.Allocator, line: str) -> str:
    """Returns the reply to one line of the right size. a: the allocator. line: the message line.

    Raises ValueError (ContractError, JSONDecodeError) or RecursionError for a bad line.
    """
    message = _decode(line)
    if not isinstance(message, dict) or sorted(message) != ["body", "type"]:
        raise ContractError('a message is an object with exactly the keys "type" and "body"')
    kind = message["type"]
    if not isinstance(kind, str) or not isinstance(message["body"], dict):
        raise ContractError('"type" must be text and "body" an object')
    handler = HANDLERS.get(kind)
    if handler is None:
        raise ContractError("unknown message type")
    return handler(a, message["body"])


def _decode(line: str) -> object:
    """Returns the parsed JSON of a line, read as strictly as the C reader does.

    line: the message line. Every string with an escape reads as ESCAPED_TEXT, so that a kept string
    (a key, the type, an id, a method name, a building type) with an escape is refused later.
    Raises ContractError for a bad escape, a raw control byte, a key twice, NaN or Infinity, a number of
    more than LIMIT_NUMBER_BYTES bytes, and for anything that is not JSON.
    """
    marked = STRING_TOKEN.sub(_mark_string, line)
    try:
        return json.loads(
            marked,
            object_pairs_hook=_without_repeats,
            parse_constant=_refuse_constant,
            parse_int=_read_whole,
            parse_float=_read_float,
        )
    except json.JSONDecodeError as error:
        raise ContractError(f"the line is not JSON ({error.msg}, at byte {error.pos})") from None


def _mark_string(found: re.Match[str]) -> str:
    """Returns one string of a line as it is, or ESCAPED_TOKEN when it holds escapes that are all good.

    found: the string, quotes included. Raises ContractError for a bad escape or a raw control byte.
    """
    token = found.group(0)
    if CONTROL_BYTE.search(token) is not None:
        raise ContractError("a string holds a control byte")
    if "\\" not in token:
        return token
    if "\\" in GOOD_ESCAPE.sub("", token):
        raise ContractError("a string holds an escape that JSON does not know")
    return ESCAPED_TOKEN


def _read_whole(text: str) -> int:
    """Returns a whole number of a line. text: its digits. Raises ContractError when it is too long."""
    if len(text) > state.LIMIT_NUMBER_BYTES:
        raise ContractError("a number is too long")
    return int(text)


def _read_float(text: str) -> float:
    """Returns a number with a fraction or an exponent. text: as written. Raises ContractError if too long."""
    if len(text) > state.LIMIT_NUMBER_BYTES:
        raise ContractError("a number is too long")
    return float(text)


def _refuse_constant(word: str) -> object:
    """Refuses NaN, Infinity and -Infinity, which are not JSON (rule V5). word: the word that was found."""
    raise ContractError(f"{word} is not a JSON number")


def _without_repeats(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Returns one object as a dict, refusing a key written twice (rule V3). pairs: its keys and values."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ContractError("an object holds the same key twice")
        result[key] = value
    return result


def _read_from(body: object, most: int) -> int:
    """Returns the "from" of a `predict` or `explain` body: its only key, a whole number from 0 to most.

    body: the parsed body. most: the largest allowed. Raises ContractError otherwise.
    """
    if not isinstance(body, dict) or list(body) != ["from"]:
        raise ContractError('this message takes exactly the key "from"')
    start = body["from"]
    if isinstance(start, bool) or not isinstance(start, int):
        raise ContractError('"from" must be a whole number')
    _check_range(start, 0, most, '"from"')
    return start


def _check_id(text: str) -> None:
    """Checks an id: 1 to LIMIT_ID_BYTES bytes, without an escape (rule V7). Raises ContractError."""
    if ESCAPED_TEXT in text or not 1 <= len(text.encode("utf-8")) <= state.LIMIT_ID_BYTES:
        raise ContractError("an id is empty or too long, or holds an escape")


def _check_floors(floors: tuple[int, ...]) -> None:
    """Checks that every floor of a set is a floor number the allocator takes. Raises ContractError."""
    for floor in floors:
        _check_range(floor, state.FLOOR_MIN, state.FLOOR_MAX, "a floor")


def _check_range(value: float, low: float, high: float, what: str) -> None:
    """Checks that a number lies in its range, both ends included (rules V4, V5). Raises ContractError.

    value: the number (an int is compared exactly). low, high: the range. what: its name in the message.
    """
    if not low <= value <= high:
        raise ContractError(f"{what} is outside its range")


def _check_code(code: int) -> None:
    """Raises ContractError with the plain words of a negative ALLOC_ERR_ code. code: what alloc_ returned."""
    if code < 0:
        raise ContractError(ERROR_WORDS[-code])


def _counters(a: model.Allocator) -> dict[str, int]:
    """Returns the counters of the model, in the order `info` and `predict` write them. a: the allocator."""
    counters = a.counters
    return {
        "contradictions": counters.contradictions,
        "early_replays": counters.early_replays,
        "play_overruns": counters.play_overruns,
        "events": counters.events,
        "visits": counters.visits,
    }


def _reply(kind: str, body: dict[str, Any]) -> str:
    """Returns one reply line without its newline: no spaces, floats with repr, text as UTF-8.

    kind: the reply type. body: its body.
    """
    return json.dumps(
        {"type": kind, "body": body}, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )
