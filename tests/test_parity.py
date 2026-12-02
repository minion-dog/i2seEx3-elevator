"""Tests that the C core and the twin give the same replies (check P6 of BUILD_SPEC 11), and that the
twin's tracked model tells the truth (checks P1 and P2).

The same lines go to the C stand-in ("standin --stdio", built by tools/c_build.py) and to the twin's
process ("python -m allocator.twin --stdio"); every reply pair is compared by replies_equal(). Streams:
every stored bad line with a valid request before and after it, the lines that are not UTF-8 and the
lines that are too long; and sessions recorded here by running the engine against the twin with a wire
log: boarding std 0, 0.3 and 1.0 on the contract's example, the small-elevator tower under load (some
elevators are reported full), an elevator out of service, and two tie cases of BUILD_SPEC 4.5.
The sessions are recorded inside the test run and never stored.
replies_equal() and reply_difference() are the one comparison that later parity checks reuse.

The full P6 (TC-X-7 to TC-X-9) records its streams with a `predict` after EVERY response (all its pages), an
`explain` after every response (all its pages) and an `info` at the end; the engine sends no `method`, so the
default after a config answers (Least added time), and one stream asks for Nearest elevator: boarding std 0,
0.3 and 1.0 on three buildings, the small-elevator tower in overload, an elevator out of service, every stored
case of BUILD_SPEC 4.5, two identical elevators whose costs tie exactly (std 0 and 0.3; TC-X-47 counts the
ties), a seeded building of mixed elevators with doors that open in no time (also with 60 kg passengers),
a seeded stream of reports that contradict the model, and hand-made lines at the edges (a request within EPS
before a departure, 16 elevators over 128 floors, ids of 31 bytes, reports without persons or load, edge
numbers); then every stored bad line mixed into a valid stream; then a seeded mutation of every stream,
edge numbers among the changes (after a mutated line both sides give the same reply type, every other reply is
equal, and a valid request at the end gets the same answer). With EX3_SANITIZE=1 the stand-in is built with
the sanitizers, and any report of theirs fails the test.

P1 (model truth) and P2 (forecast = simulation) run the engine against the twin in this process. P1 reads the
model after every departure report and compares it with the simulator's truth, taken from what the run
recorded (who boarded when, who was left behind when, the stops). P2 runs a second simulation for every
answer, with only the requests so far and the same answers, and compares the forecast with it. Both also run
with each method (Nearest elevator and Least added time), on mixed elevators with doors that open in no time,
with seeded random answers in place of Nearest elevator (so that passengers are given to elevators in the
middle of a stop), and with passengers of 120 and 60 kg; P2 asserts that the twin's counters stay 0. P1 asks
its forecast at a departure only when no other elevator event follows within EPS, as a run asks after a
response. P2 skips, and counts, the forecasts made before the allocator's first weight measurement when the
passengers do not weigh 80 kg (D47); TC-X-10 runs 30 seeds of 120 kg passengers under that rule. The long
cases carry @pytest.mark.slow.

Run: python -m pytest tests/test_parity.py
"""

from __future__ import annotations

import json
import math
import random
import struct
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import helpers
import pytest

from allocator.twin import methods as twin_methods
from allocator.twin import model as twin_model
from allocator.twin import state as twin_state
from allocator.twin.protocol import TwinAllocator
from sim import contract_io, engine
from sim.elevator_machine import ElevatorMachine
from sim.link import SENT, CallableTransport, WireAllocator
from sim.model import Request, SimConfig
from sim.motion import EPS
from tools import c_build

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
CORE_DIR = REPO_ROOT / "allocator" / "core"
STANDIN_SOURCE = REPO_ROOT / "allocator" / "host" / "standin.c"
BAD_LINES_FILE = REPO_ROOT / "tests" / "vectors" / "bad_lines.jsonl"
BAD_UTF8_FILE = REPO_ROOT / "tests" / "vectors" / "bad_utf8.jsonl"
EXAMPLE_CONFIG = REPO_ROOT / "contract" / "example.config.json"
SMALL_TOWER = REPO_ROOT / "scenarios" / "tower_small_elevators.config.json"
TOWER = REPO_ROOT / "scenarios" / "tower_20_floors.config.json"
TWIN_COMMAND = [sys.executable, "-m", "allocator.twin"]
RUN_TIMEOUT_S = 300.0  # one whole stream through one process, seconds (the sanitizers are slow)
LINE_LIMIT_BYTES = 16384  # longest line, its newline included (D18)
SESSION_REQUESTS = 40  # requests of one recorded session on the example building
LOAD_REQUESTS = 90  # requests of the overload session: enough to fill elevators for 6
SEED = 11  # seed of the recorded request lists
TICKS_PER_SECOND = 100  # request times have 2 decimals, as in requests.csv
LOBBY_SHARE = 0.5  # share of requests that start at floor 0, so that lines form there
ERROR = "error"  # a reply whose words may differ: only its type is compared
INFO = "info"  # a reply whose build, memory and timing may differ
INFO_KEYS = ("method", "limits", "counters")  # the parts of `info` that must be equal
TRUTH_S = 1e-6  # a forecast time and the simulated time agree within this many seconds (P1, P2)
PREDICT_LINE = '{"type":"predict","body":{"from":0}}'  # the first page of the forecast
NEAREST = "nearest_elevator"  # the baseline method's name on the wire
LAT = "least_added_time"  # the smart method's name on the wire; the default after a config (M2b)
TRUTH_REQUESTS = 80  # requests of one P1 run
FORECAST_REQUESTS = (20, 40)  # the fewest and the most requests of one P2 scenario
MATH_LIBS: tuple[str, ...] = (
    () if c_build.IS_WINDOWS else ("m",)
)  # machine.c calls sqrt: libm with gcc and clang
SANITIZER_WORDS = (b"Sanitizer", b"runtime error")  # what a sanitizer report holds on standard error
P6_REQUESTS = 40  # requests of one P6 stream on a building
P6_SEED = 5  # seed of the P6 request lists and of where the bad lines go
MUTATION_ROUNDS = 3  # mutated copies of every P6 stream, each with its own seed
MUTATED_LINES = 12  # lines changed in one mutated copy
MUTATION_BYTES = b'0123456789-+.eE"{}[],: \\tx\x00\xff\r'  # bytes a mutation puts in
PROBE_TIME_S = 1000000.0  # the valid request at the end of a mutated stream comes this late, seconds
MIXED = Path("mixed")  # stands for a seeded random building of mixed elevators (mixed_building())
HEAVY_KG = 120.0  # the passenger weight of check P8, kilograms
HEAVY_SEEDS = range(100, 130)  # the seeds of the heavy P2 sweep (TC-X-10)
HEAVY_REQUESTS = 20  # requests of one run of that sweep
LIGHT_KG = 60.0  # a passenger lighter than the allocator's first guess of 80 kg, kilograms
MIXED_FLOORS = (8, 16)  # the fewest and the most floors of a mixed building
EDGE_NUMBERS = (  # numbers a mutation puts in place of a number: ranges, signs, subnormals, long digits
    b"1e308",
    b"-0.0",
    b"1e-320",
    b"2147483648",
    b"0.30000000000000004",
    b"9007199254740993",
    b"1" * 64,
    b"0." + b"0" * 60 + b"1",
)
SEMANTIC_LINES = 400  # candidate lines of the contradiction stream; the ones the twin refuses are dropped
SEMANTIC_STEPS_S = (0.0, 0.0, 1e-10, 1e-9, 2e-9, 0.01, 0.5, 1.0, 3.3, 10.0, 40.0)  # gaps between lines, s
SEMANTIC_PERSONS = (0, 0, 1, 2, 3, 5, 13, 20)  # person counts of the contradiction stream's reports
SEMANTIC_LOADS_KG = (0.0, 80.0, 81.0, 160.0, 240.0, 1e-300, 333.3, 999.9, 5000.0)  # their loads, kg
LONG_ID = "E" * 31  # an id of the longest length rule V7 allows, 31 bytes
SPAN_FLOORS = 128  # the largest floor span of alloc_limits.h, both ends counted


def _line(kind: str, body: object) -> bytes:
    """Returns one message line as bytes, without its newline. kind: the type. body: the body."""
    return json.dumps({"type": kind, "body": body}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


CONFIG_LINE = _line("config", json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8")))
R1_LINE = _line("request", {"request_id": "R1", "time_s": 3.1, "src": 0, "dst": 7})
PROBE_LINE = _line("request", {"request_id": "P", "time_s": 3.1, "src": 12, "dst": 0})

# ---------------------------------------------------------------------------
# PUBLIC: the one comparison of two replies
# ---------------------------------------------------------------------------


def reply_difference(a: str, b: str) -> str | None:
    """Returns what differs between two reply lines, in plain words, or None when they count as equal.

    a, b: the reply lines, without their newlines.
    Both must parse as JSON objects with the same "type". For an `error` only the type is compared; for
    an `info` only method, limits and counters. Everything else must be the same keys, equal strings,
    equal whole numbers, and every float equal bit for bit. A whole number written as 5 in one reply
    and as 5.0 in the other is a difference: one parses as a whole number, the other as a float.
    """
    try:
        first = json.loads(a)
        second = json.loads(b)
    except json.JSONDecodeError as error:
        return f"a reply is not JSON ({error.msg})"
    if not isinstance(first, dict) or not isinstance(second, dict):
        return "a reply is not a JSON object"
    if first.get("type") != second.get("type"):
        return f"the types differ: {first.get('type')!r} and {second.get('type')!r}"
    if first.get("type") == ERROR:
        return None
    if first.get("type") == INFO:
        first = {key: first.get("body", {}).get(key) for key in INFO_KEYS}
        second = {key: second.get("body", {}).get(key) for key in INFO_KEYS}
    return _value_difference(first, second, "")


def replies_equal(a: str, b: str) -> bool:
    """Tells whether two reply lines count as equal by the rules of reply_difference. a, b: the lines."""
    return reply_difference(a, b) is None


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def _value_difference(x: Any, y: Any, where: str) -> str | None:
    """Returns what differs between two parsed JSON values, or None. x, y: the values. where: their path."""
    if type(x) is not type(y):
        return f"{where}: {x!r} and {y!r} are of different kinds"
    if isinstance(x, dict):
        if sorted(x) != sorted(y):
            return f"{where}: the keys differ: {sorted(x)} and {sorted(y)}"
        for key in sorted(x):
            found = _value_difference(x[key], y[key], f"{where}.{key}")
            if found is not None:
                return found
        return None
    if isinstance(x, list):
        if len(x) != len(y):
            return f"{where}: {len(x)} and {len(y)} items"
        for index in range(len(x)):
            found = _value_difference(x[index], y[index], f"{where}[{index}]")
            if found is not None:
                return found
        return None
    if isinstance(x, float):
        if struct.pack("<d", x) != struct.pack("<d", y):
            return f"{where}: the floats {x!r} and {y!r} differ in their bits"
        return None
    if x != y:
        return f"{where}: {x!r} and {y!r}"
    return None


def run_stream(command: list[str], lines: list[bytes]) -> list[str]:
    """Sends lines to an allocator's process in --stdio mode and returns its reply lines.

    command: the program and its first arguments. lines: the message lines, without newlines.
    Fails the test unless the process ends with code 0 and gives exactly one reply per line.
    """
    done = subprocess.run(
        [*command, "--stdio"],
        input=b"".join(line + b"\n" for line in lines),
        capture_output=True,
        cwd=REPO_ROOT,
        timeout=RUN_TIMEOUT_S,
        check=False,
    )
    assert done.returncode == 0, f"{command[-1]} ended with code {done.returncode}: {done.stderr!r}"
    for words in SANITIZER_WORDS:
        assert words not in done.stderr, f"{command[-1]} reported: {done.stderr[-2000:]!r}"
    replies = done.stdout.decode("utf-8").split("\n")
    assert replies[-1] == "", "the last reply has no newline"
    assert len(replies) - 1 == len(lines), f"{len(lines)} lines got {len(replies) - 1} replies"
    return replies[:-1]


def stream_differences(lines: list[bytes], c_replies: list[str], twin_replies: list[str]) -> list[str]:
    """Returns one plain line for each reply pair that differs, naming the line that was sent.

    lines: the lines sent. c_replies, twin_replies: the replies of the stand-in and of the twin.
    """
    found: list[str] = []
    for index in range(len(lines)):
        difference = reply_difference(c_replies[index], twin_replies[index])
        if difference is not None:
            sent = lines[index][:120].decode("utf-8", errors="replace")
            found.append(f"line {index + 1} {sent}: {difference}; C {c_replies[index]!r}")
    return found


def example_requests(seed: int, count: int) -> list[Request]:
    """Returns a seeded request list for the example building: half from floor 0, the rest anywhere.

    seed: the seed. count: how many requests. Times have 2 decimals and grow by 1 to 8 s.
    """
    rng = random.Random(seed)
    floors = list(range(-2, 21))
    requests: list[Request] = []
    ticks = 0
    for index in range(count):
        ticks += rng.randint(1 * TICKS_PER_SECOND, 8 * TICKS_PER_SECOND)
        src = 0
        if rng.random() >= LOBBY_SHARE:
            src = rng.choice(floors)
        dst = rng.choice([floor for floor in floors if floor != src])
        requests.append(Request(f"R{index + 1}", ticks / TICKS_PER_SECOND, src, dst))
    return requests


def lobby_rush(seed: int, count: int, highest: int) -> list[Request]:
    """Returns a morning rush: requests from floor 0 every 0.3 to 1.5 s to the floors above it.

    seed: the seed. count: how many. highest: the top floor of the building.
    """
    rng = random.Random(seed)
    requests: list[Request] = []
    ticks = 0
    for index in range(count):
        ticks += rng.randint(30, 150)
        requests.append(Request(f"R{index + 1}", ticks / TICKS_PER_SECOND, 0, rng.randint(1, highest)))
    return requests


def record_session(
    config: SimConfig,
    requests: list[Request],
    log: Path,
    out_of_service: tuple[str, ...] = (),
    ask_predict: bool = False,
    weight_kg: float = engine.DEFAULT_WEIGHT_KG,
    method: str | None = None,
) -> list[tuple[str, str]]:
    """Runs the engine against the twin with a wire log, and returns the log as (line sent, reply) pairs.

    config: the building. requests: the request list. log: where the wire log is written.
    out_of_service: elevators out for the whole run. ask_predict: True asks for the whole forecast (every
    page) right after every response. weight_kg: the passenger weight of the run, kilograms.
    method: the method the engine asks for; None sends no `method` line (the default answers).
    """
    twin = TwinAllocator()
    allocator = WireAllocator(CallableTransport(twin.handle_line), wire_log=log)
    settings = engine.RunSettings(
        passenger_weight_kg=weight_kg, out_of_service=out_of_service, ask_predict=ask_predict, method=method
    )
    try:
        engine.run(config, requests, settings, allocator)
    finally:
        allocator.close()
    rows = [json.loads(row) for row in log.read_text(encoding="utf-8").splitlines()]
    pairs: list[tuple[str, str]] = []
    for index in range(0, len(rows), 2):
        assert rows[index]["direction"] == SENT
        pairs.append((rows[index]["text"], rows[index + 1]["text"]))
    return pairs


# ---------------------------------------------------------------------------
# HELPERS: checks P1 and P2
# ---------------------------------------------------------------------------


def building(path: Path, std: float, seed: int = SEED) -> SimConfig:
    """Returns a stored building with every boarding std set. path: the config file, or MIXED for
    mixed_building(seed). std: seconds. seed: the seed of a mixed building."""
    if path == MIXED:
        return mixed_building(seed, std)
    raw = json.loads(path.read_text(encoding="utf-8"))
    for item in raw["building"]["elevators"]:
        item["boarding_time_s"]["std"] = std
    return contract_io.parse_config(raw)


def mixed_building(seed: int, std: float) -> SimConfig:
    """Returns the building of mixed_raw(seed, std), parsed. seed: the seed. std: the boarding std, s."""
    return contract_io.parse_config(mixed_raw(seed, std))


def mixed_raw(seed: int, std: float) -> dict[str, Any]:
    """Returns a seeded config of three different elevators, two of them with doors that open in no
    time (the schema's minimum): E1 all floors, 13 persons, doors 0 and 0; E2 all floors, 3 persons and
    330 kg, doors 0 and 1.5; E3 every other floor (and the top), 8 persons, doors 2.0 and 2.5. Speeds,
    accelerations and boarding means are seeded. seed: the seed. std: the boarding std, seconds."""
    rng = random.Random(seed)
    top = rng.randint(MIXED_FLOORS[0], MIXED_FLOORS[1]) - 1
    every_other = [floor for floor in range(top + 1) if floor % 2 == 0 or floor == top]
    shapes = [
        ("E1", {"min": 0, "max": top}, 13, 1000.0, 0.0, 0.0),
        ("E2", {"min": 0, "max": top}, 3, 330.0, 0.0, 1.5),
        ("E3", every_other, 8, 1000.0, 2.0, 2.5),
    ]
    elevators: list[dict[str, Any]] = []
    for name, floors, persons, weight_kg, open_s, close_s in shapes:
        elevators.append(
            {
                "id": name,
                "floors": floors,
                "initial_floor": rng.choice(every_other),
                "max_weight_kg": weight_kg,
                "max_persons": persons,
                "door_open_s": open_s,
                "door_close_s": close_s,
                "max_speed_floors_per_s": rng.choice((0.8, 1.6, 2.5)),
                "acceleration_floors_per_s2": rng.choice((0.3, 0.8)),
                "boarding_time_s": {"mean": rng.choice((0.5, 1.2)), "std": std, "min": 0.3},
            }
        )
    raw: dict[str, Any] = {
        "seed": seed,
        "building": {"name": f"Mixed {seed}", "floors": {"min": 0, "max": top}},
    }
    raw["building"]["elevators"] = elevators
    return raw


def seeded_answers(seed: int) -> Callable[[twin_model.Allocator, int, int], int]:
    """Returns a stand-in for the twin's nearest_elevator: a seeded random elevator in service that serves
    both floors. It gives passengers to elevators in the middle of a stop far more often than Nearest
    elevator does, so that the replay of a stop is put to the test. seed: the seed."""
    rng = random.Random(seed)

    def pick(a: twin_model.Allocator, src: int, dst: int) -> int:
        """Returns the index of a random fitting elevator, or -1. a: the allocator. src, dst: floors."""
        assert a.config is not None
        fits = [
            e
            for e, item in enumerate(a.config.building.elevators)
            if a.elevators[e].in_service and item.serves(src) and item.serves(dst)
        ]
        if len(fits) == 0:
            return -1
        return rng.choice(fits)

    return pick


def building_requests(config: SimConfig, seed: int, count: int) -> list[Request]:
    """Returns a seeded request list for any building: half from the lowest served floor of the lobby
    side, the rest anywhere, only pairs some elevator serves. config: the building. seed: the seed.
    count: how many. Times have 2 decimals and grow by 1 to 8 s."""
    rng = random.Random(seed)
    floors = list(config.building.floors)
    lobby = config.building.lobby_floor if config.building.lobby_floor is not None else floors[0]
    requests: list[Request] = []
    ticks = 0
    while len(requests) < count:
        src = lobby
        if rng.random() >= LOBBY_SHARE:
            src = rng.choice(floors)
        dst = rng.choice(floors)
        served = any(item.serves(src) and item.serves(dst) for item in config.building.elevators)
        if dst == src or not served:
            continue
        ticks += rng.randint(1 * TICKS_PER_SECOND, 8 * TICKS_PER_SECOND)
        requests.append(Request(f"R{len(requests) + 1}", ticks / TICKS_PER_SECOND, src, dst))
    return requests


class MethodTwin(TwinAllocator):
    """The twin with a chosen method: right after every config it accepts, it takes the method as if a
    `method` line had come (helpers.run_twin sends none)."""

    def __init__(self, method: str) -> None:
        """Makes a twin with no config. method: the method's name on the wire."""
        super().__init__()
        self.method: str = method

    def handle_line(self, line: str) -> str:
        """Returns the twin's reply to one line; after an accepted config, chooses the method."""
        reply = super().handle_line(line)
        if json.loads(line).get("type") == "config" and json.loads(reply)["type"] == "ack":
            chosen = super().handle_line(_line("method", {"name": self.method}).decode("utf-8"))
            assert json.loads(chosen)["type"] == "ack"
        return reply


def truth_differences(
    config: SimConfig,
    requests: list[Request],
    weight_kg: float = engine.DEFAULT_WEIGHT_KG,
    method: str = NEAREST,
) -> tuple[list[str], dict[str, int]]:
    """Runs check P1 on one run: after every departure report, the model against the simulator's truth.

    config: the building. requests: the request list. weight_kg: the passenger weight of the run, kg.
    method: the twin's method.
    Returns the differences in plain words, and counts: departures, next door-openings compared,
    departures with another elevator's event within EPS after them (same_instant), passengers left behind,
    and the twin's counters at the end.
    The truth comes from the run's records: a passenger rides at a departure when it was picked up by then
    and not dropped off; it waits when its request was handled before, and it was neither picked up nor
    released as left behind by then. The forecast of the elevator's next door-opening (asked at the
    departure) must be the next stop of the run, when no request for that elevator comes before it. It
    is asked only when the departure is the last event of its instant: a run asks after a response, which
    comes after every elevator event within EPS; asked earlier, a stop that ends a hair after now would
    count as an early replay.
    """
    twin = MethodTwin(method)
    seen: list[tuple[int, float, list[int], list[int], dict[str, Any] | None]] = []

    def at_departure(world: engine.World, machine: ElevatorMachine) -> None:
        """Keeps the model's riders, waiting passengers and forecast of one elevator at its departure."""
        e = world.machines.index(machine)
        riders = [item.trip.number for item in twin.a.trips if item.elevator == e and item.riding]
        waiting = [item.trip.number for item in twin.a.trips if item.elevator == e and not item.riding]
        forecast = None
        if min(item.next_time for item in world.machines) > world.time_s + EPS:
            forecast = json.loads(twin.handle_line(PREDICT_LINE))["body"]["elevators"][e]
        seen.append((e, world.time_s, sorted(riders), sorted(waiting), forecast))

    world, _ = helpers.run_twin(
        config, requests, on_departure=at_departure, twin=twin, passenger_weight_kg=weight_kg
    )
    trips = world.trips
    stops = world.recording.stops
    found: list[str] = []
    compared = 0
    same_instant = 0
    for e, td, riders, waiting, forecast in seen:
        name = config.building.elevators[e].id
        mine = [p for p in trips if p.elevator_id == name]
        true_riders = sorted(p.number for p in mine if _done(p.pickup_s, td) and not _done(p.dropoff_s, td))
        true_waiting = sorted(
            p.number for p in mine if p.t_req < td and not _done(p.pickup_s, td) and not _done(p.left_s, td)
        )
        if (riders, waiting) != (true_riders, true_waiting):
            found.append(f"{name} at {td}: model {riders} / {waiting}, truth {true_riders} / {true_waiting}")
        if forecast is None:
            same_instant += 1
            continue
        asked = [p.t_req for p in mine if p.t_req >= td]
        first_ask = min(asked, default=math.inf)
        later = [stop for stop in stops if stop.elevator == name and stop.open_s > td + EPS]
        predicted = forecast["next_open_s"]
        if predicted is None:
            if len(later) > 0 and later[0].open_s < first_ask:
                found.append(f"{name} at {td}: no stop forecast, but it opened at {later[0].open_s}")
            continue
        horizon = predicted if len(later) == 0 else min(predicted, later[0].open_s)
        if first_ask <= horizon + TRUTH_S:
            continue  # a new passenger for this elevator may change its plan
        compared += 1
        if len(later) == 0 or abs(later[0].open_s - predicted) > TRUTH_S:
            found.append(f"{name} at {td}: doors forecast at {predicted}, the run says {later[:1]}")
        elif later[0].floor != forecast["next_open_floor"]:
            found.append(
                f"{name} at {td}: forecast floor {forecast['next_open_floor']}, run {later[0].floor}"
            )
    counts = {
        "departures": len(seen),
        "compared": compared,
        "same_instant": same_instant,
        "left_behind": sum(stop.left for stop in stops),
        "contradictions": twin.a.counters.contradictions,
        "early_replays": twin.a.counters.early_replays,
        "play_overruns": twin.a.counters.play_overruns,
    }
    return found, counts


class WeighingTwin(MethodTwin):
    """The twin, noting at every forecast (the first `predict` page) the passenger weight its copies use."""

    def __init__(self, method: str) -> None:
        """Makes a twin with no config; weights_kg: one weight per forecast so far, in kilograms.
        method: the method's name on the wire."""
        super().__init__(method)
        self.weights_kg: list[float] = []

    def handle_line(self, line: str) -> str:
        """Returns the twin's reply to one line; at a forecast, notes the weight. line: the message line."""
        reply = super().handle_line(line)
        if line == PREDICT_LINE:
            self.weights_kg.append(self.a.passenger_kg)
        return reply


class SameAnswers(helpers.FirstFit):
    """Answers each request by a stored id -> elevator table, and every other request as FirstFit does."""

    def __init__(self, answers: dict[str, str]) -> None:
        """answers: the elevator id of each request id of the first simulation."""
        super().__init__()
        self.answers: dict[str, str] = answers

    def choose(self, request: Request) -> str:
        """Returns the stored answer, or the first fitting elevator. request: the request."""
        if request.request_id in self.answers:
            return self.answers[request.request_id]
        return super().choose(request)


def forecast_differences(
    config: SimConfig,
    requests: list[Request],
    weight_kg: float = engine.DEFAULT_WEIGHT_KG,
    method: str = NEAREST,
) -> tuple[list[str], int, int, dict[str, int]]:
    """Runs check P2 on one scenario at boarding std 0: every forecast against a second simulation.

    config: the building (std 0). requests: the request list. weight_kg: the passenger weight, kg.
    method: the twin's method.
    For every request i, a second simulation gets only the file's requests numbered 1 to i and the same
    answers. Every time the forecast states must be that simulation's. A passenger left behind in the
    second simulation asks again there; such a request (numbered above i) may change its elevator's plan,
    so on that elevator only what was settled before it is compared.
    P2 holds for 80 kg passengers, and for any weight from the allocator's first weight measurement on
    (D47): a forecast made while the allocator still assumes PASSENGER_KG for passengers of another
    weight is not compared (only its list of open trips is), and is counted as unweighed.
    Returns the differences in plain words, how many times were compared, how many forecasts were
    unweighed, and the twin's counters at the end (contradictions, early_replays, play_overruns).
    """
    twin = WeighingTwin(method)
    world, _ = helpers.run_twin(config, requests, ask_predict=True, twin=twin, passenger_weight_kg=weight_kg)
    answers = {p.request_id: p.elevator_id or "" for p in world.trips}
    numbers = {p.request_id: p.number for p in world.trips}
    found: list[str] = []
    compared = 0
    unweighed = 0
    for i in range(1, len(world.trips) + 1):
        prediction = world.predicts[i - 1]
        assert isinstance(prediction, dict), f"no forecast after request {i}"
        t_i = world.trips[i - 1].t_req
        listed = [row["number"] for row in prediction["trips"]]
        for p in world.trips[:i]:
            if not _done(p.dropoff_s, t_i) and not _done(p.left_s, t_i) and p.number not in listed:
                found.append(f"after {i}: open trip {p.number} is not in the forecast")
        if weight_kg != twin_state.PASSENGER_KG and twin.weights_kg[i - 1] == twin_state.PASSENGER_KG:
            unweighed += 1
            continue
        prefix = [rq for rq in requests if numbers[rq.request_id] <= i]
        settings = engine.RunSettings(passenger_weight_kg=weight_kg)
        second = engine.run(config, prefix, settings, SameAnswers(answers))
        by_number = {record.number: record for record in second.passengers}
        cutoff: dict[str, float] = {}
        for record in second.passengers:
            if record.number > i:
                cutoff[record.elevator] = min(cutoff.get(record.elevator, math.inf), record.t_req)
        for row in prediction["trips"]:
            truth = by_number[row["number"]]
            limit = cutoff.get(truth.elevator, math.inf)
            where = f"after {i}: trip {row['number']} on {truth.elevator}"
            if row["elevator_id"] != truth.elevator:
                found.append(f"{where}: forecast on {row['elevator_id']}")
            settled = truth.boarded_s if truth.boarded_s is not None else truth.left_s
            if settled is not None and settled <= limit + EPS:
                compared += 1
                if not _same_time(row["pickup_s"], truth.pickup_s):
                    found.append(f"{where}: pickup forecast {row['pickup_s']}, simulated {truth.pickup_s}")
            first = min(_or_never(row["dropoff_s"]), _or_never(truth.dropoff_s))
            if first < limit:
                compared += 1
                if not _same_time(row["dropoff_s"], truth.dropoff_s):
                    found.append(
                        f"{where}: drop-off forecast {row['dropoff_s']}, simulated {truth.dropoff_s}"
                    )
    counters = {
        "contradictions": twin.a.counters.contradictions,
        "early_replays": twin.a.counters.early_replays,
        "play_overruns": twin.a.counters.play_overruns,
    }
    return found, compared, unweighed, counters


def _done(time_s: float | None, now: float) -> bool:
    """Checks whether an event of a run happened by a time. time_s: the event, or None. now: seconds."""
    return time_s is not None and time_s <= now


def _or_never(time_s: float | None) -> float:
    """Returns a time, or infinity for one that does not happen. time_s: seconds, or None."""
    if time_s is None:
        return math.inf
    return time_s


def _same_time(forecast: float | None, simulated: float | None) -> bool:
    """Checks a forecast time against the simulated one: both absent, or within TRUTH_S seconds."""
    if forecast is None or simulated is None:
        return forecast is None and simulated is None
    return abs(forecast - simulated) <= TRUTH_S


# ---------------------------------------------------------------------------
# FIXTURES
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def standin_command() -> list[str]:
    """Returns the command of the C stand-in, built once for this file from standin.c and the whole core."""
    sources = [STANDIN_SOURCE, *sorted(CORE_DIR.glob("*.c"))]
    built = c_build.build(
        sources, "standin", include_dirs=[CORE_DIR], libs=(*c_build.SOCKET_LIBS, *MATH_LIBS)
    )
    return [str(built.output)]


@pytest.fixture(scope="module")
def sessions(tmp_path_factory: pytest.TempPathFactory) -> dict[str, list[tuple[str, str]]]:
    """Returns the recorded sessions, by name: each a list of (line sent, the twin's reply)."""
    folder = tmp_path_factory.mktemp("sessions")
    small = contract_io.load_config(SMALL_TOWER)
    found: dict[str, list[tuple[str, str]]] = {}
    for name, std in (("std_0", 0.0), ("std_0.3", 0.3), ("std_1.0", 1.0)):
        requests = example_requests(SEED, SESSION_REQUESTS)
        found[name] = record_session(helpers.example_config(std), requests, folder / f"{name}.jsonl")
    rush = lobby_rush(SEED, LOAD_REQUESTS, small.building.floors[-1])
    found["small_elevators_full"] = record_session(small, rush, folder / "small.jsonl")
    found["out_of_service"] = record_session(
        helpers.example_config(0.3),
        example_requests(SEED + 1, SESSION_REQUESTS),
        folder / "out.jsonl",
        ("E2",),
    )
    four = [Request("R1", 1.0, 0, 5), Request("R2", 1.0, 0, 5), Request("R3", 1.0, 0, 5)]
    four.append(Request("R4", 6.6, 0, 5))  # the third boarding ends at 6.6000000000000005 (BUILD_SPEC 4.5)
    found["tie_doors_closing"] = record_session(
        helpers.example_config(0.0, ("E1",)), four, folder / "tie1.jsonl"
    )
    braking = [Request("R1", 3.1, 0, 12), Request("R2", 12.55, 3, 9), Request("R3", 12.56, 3, 9)]
    found["tie_braking"] = record_session(
        helpers.example_config(0.0, ("E1",)), braking, folder / "tie2.jsonl"
    )
    return found


# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


def test_tc_x_1_replies_equal_compares_by_the_rules() -> None:
    """TC-X-1: replies_equal: errors by type only; info by method, limits and counters; floats by bits;
    5 and 5.0 differ; keys, strings and whole numbers exactly."""
    ack = '{"type":"ack","body":{}}'
    assert replies_equal(ack, '{"body":{},"type":"ack"}')
    assert replies_equal('{"type":"error","body":{"message":"a"}}', '{"type":"error","body":{"message":"b"}}')
    assert not replies_equal(ack, '{"type":"error","body":{"message":"a"}}')
    info = {"core": 1, "build": "pc", "method": "nearest_elevator", "limits": {"elevators": 16}}
    info["counters"] = {"events": 0}
    info["memory"] = {"allocator_bytes": 70000}
    other = dict(info, build="twin", memory={"allocator_bytes": None})
    assert replies_equal(
        json.dumps({"type": "info", "body": info}), json.dumps({"type": "info", "body": other})
    )
    changed = dict(info, counters={"events": 1})
    assert not replies_equal(
        json.dumps({"type": "info", "body": info}), json.dumps({"type": "info", "body": changed})
    )
    response = '{"type":"response","body":{"request_id":"R1","elevator_id":"E1"}}'
    assert replies_equal(response, response)
    assert not replies_equal(response, response.replace("E1", "E2"))
    assert not replies_equal(response, response.replace('"}}', '","x":1}}'))
    assert not replies_equal('{"type":"p","body":{"t":0.30000000000000004}}', '{"type":"p","body":{"t":0.3}}')
    assert replies_equal(
        '{"type":"p","body":{"t":0.30000000000000004}}', '{"type":"p","body":{"t":3.0000000000000004e-1}}'
    )
    assert not replies_equal('{"type":"p","body":{"t":5}}', '{"type":"p","body":{"t":5.0}}')
    assert not replies_equal('{"type":"p","body":{"t":0.0}}', '{"type":"p","body":{"t":-0.0}}')
    assert not replies_equal('{"type":"p","body":{"t":[1,2]}}', '{"type":"p","body":{"t":[1]}}')
    assert not replies_equal('{"type":"p","body":{"t":true}}', '{"type":"p","body":{"t":1}}')
    assert not replies_equal(ack, "not json")
    assert reply_difference(response, response.replace("E1", "E2")) == ".body.elevator_id: 'E1' and 'E2'"


def test_tc_x_2_bad_lines_get_the_same_replies_from_c_and_twin(standin_command: list[str]) -> None:
    """TC-X-2: every stored bad line, every line that is not UTF-8 and lines that are too long, each with a
    valid request before and after it, get equal replies from the C stand-in and from the twin."""
    rows = [json.loads(row) for row in BAD_LINES_FILE.read_text(encoding="utf-8").splitlines()]
    lines: list[bytes] = []
    for row in rows:
        if not row["needs_config"]:
            lines.extend([PROBE_LINE, row["line"].encode("utf-8"), PROBE_LINE])
    lines.extend([CONFIG_LINE, R1_LINE])
    for row in rows:
        if row["needs_config"]:
            lines.extend([PROBE_LINE, row["line"].encode("utf-8"), PROBE_LINE])
    for utf8_row in BAD_UTF8_FILE.read_text(encoding="utf-8").splitlines():
        lines.extend([PROBE_LINE, bytes.fromhex(json.loads(utf8_row)["hex"]), PROBE_LINE])
    for length in (LINE_LIMIT_BYTES - 1, LINE_LIMIT_BYTES, LINE_LIMIT_BYTES + 1, 2 * LINE_LIMIT_BYTES):
        lines.extend([PROBE_LINE, CONFIG_LINE + b" " * (length - len(CONFIG_LINE)), PROBE_LINE])
    c_replies = run_stream(standin_command, lines)
    twin_replies = run_stream(TWIN_COMMAND, lines)
    assert stream_differences(lines, c_replies, twin_replies) == []
    kinds = [json.loads(reply)["type"] for reply in c_replies]
    assert kinds.count("response") >= 2 * len(rows)  # the probes after the config were answered


@pytest.mark.parametrize(
    "name",
    [
        "std_0",
        "std_0.3",
        "std_1.0",
        "small_elevators_full",
        "out_of_service",
        "tie_doors_closing",
        "tie_braking",
    ],
)
def test_tc_x_3_recorded_sessions_get_the_same_replies_from_c_and_twin(
    standin_command: list[str], sessions: dict[str, list[tuple[str, str]]], name: str
) -> None:
    """TC-X-3: a session recorded with the engine and the twin, sent again to the C stand-in and to the
    twin's process: every reply equal, and the twin's process repeats its recorded replies exactly."""
    pairs = sessions[name]
    lines = [sent.encode("utf-8") for sent, _ in pairs]
    c_replies = run_stream(standin_command, lines)
    twin_replies = run_stream(TWIN_COMMAND, lines)
    assert twin_replies == [reply for _, reply in pairs]
    assert stream_differences(lines, c_replies, twin_replies) == []
    kinds = [json.loads(reply)["type"] for reply in c_replies]
    assert "error" not in kinds
    assert kinds.count("response") >= 3


def test_tc_x_4_the_sessions_meet_the_cases_they_are_named_for(
    sessions: dict[str, list[tuple[str, str]]],
) -> None:
    """TC-X-4: the overload session reports a full elevator before a request; the outage session switches
    E2 off and never gets E2 as an answer; each session ends with info."""
    small = contract_io.load_config(SMALL_TOWER)
    max_persons = {model.id: model.max_persons for model in small.building.elevators}
    full_reports = 0
    for sent, _ in sessions["small_elevators_full"]:
        message = json.loads(sent)
        if (
            message["type"] == "state"
            and message["body"].get("persons", 0) >= max_persons[message["body"]["elevator_id"]]
        ):
            full_reports += 1
    assert full_reports >= 1
    outage = sessions["out_of_service"]
    assert json.loads(outage[1][0]) == {
        "type": "service",
        "body": {"elevator_id": "E2", "time_s": 0.0, "in_service": False},
    }
    answers = [json.loads(reply)["body"] for _, reply in outage if json.loads(reply)["type"] == "response"]
    assert len(answers) >= SESSION_REQUESTS and all(body["elevator_id"] == "E1" for body in answers)
    for pairs in sessions.values():
        assert json.loads(pairs[-1][0])["type"] == "info"


TRUTH_RUNS = [
    # (name, building file or MIXED, boarding std, the request list: "example", "tower" or "rush",
    #  who answers: "nearest" (the twin's Nearest elevator), "lat" (its Least added time) or "random"
    #  (seeded_answers in place of Nearest elevator), passenger weight kg)
    ("example_std_0", EXAMPLE_CONFIG, 0.0, "example", "nearest", 80.0),
    ("example_std_0.3", EXAMPLE_CONFIG, 0.3, "example", "nearest", 80.0),
    ("example_std_1.0", EXAMPLE_CONFIG, 1.0, "example", "nearest", 80.0),
    ("tower_std_0", TOWER, 0.0, "tower", "nearest", 80.0),
    ("tower_std_0.3", TOWER, 0.3, "tower", "nearest", 80.0),
    ("tower_std_1.0", TOWER, 1.0, "tower", "nearest", 80.0),
    ("small_full_std_0", SMALL_TOWER, 0.0, "rush", "nearest", 80.0),
    ("small_full_std_0.3", SMALL_TOWER, 0.3, "rush", "nearest", 80.0),
    ("small_full_std_1.0", SMALL_TOWER, 1.0, "rush", "nearest", 80.0),
    ("mixed_random_std_0", MIXED, 0.0, "tower", "random", 80.0),
    ("mixed_random_std_0.3", MIXED, 0.3, "tower", "random", 80.0),
    ("mixed_random_std_1.0", MIXED, 1.0, "tower", "random", 80.0),
    ("small_full_heavy_std_0", SMALL_TOWER, 0.0, "rush", "nearest", HEAVY_KG),
    ("small_full_heavy_std_0.3", SMALL_TOWER, 0.3, "rush", "nearest", HEAVY_KG),
    ("mixed_light_random_std_0", MIXED, 0.0, "rush", "random", LIGHT_KG),
    ("mixed_light_same_instant_std_0", MIXED, 0.0, "rush", "nearest", LIGHT_KG),
    ("lat_example_std_0", EXAMPLE_CONFIG, 0.0, "example", "lat", 80.0),
    ("lat_example_std_0.3", EXAMPLE_CONFIG, 0.3, "example", "lat", 80.0),
    ("lat_example_std_1.0", EXAMPLE_CONFIG, 1.0, "example", "lat", 80.0),
    ("lat_tower_std_0", TOWER, 0.0, "tower", "lat", 80.0),
    ("lat_tower_std_1.0", TOWER, 1.0, "tower", "lat", 80.0),
    ("lat_small_full_std_0", SMALL_TOWER, 0.0, "rush", "lat", 80.0),
    ("lat_small_full_std_0.3", SMALL_TOWER, 0.3, "rush", "lat", 80.0),
    ("lat_small_full_std_1.0", SMALL_TOWER, 1.0, "rush", "lat", 80.0),
    ("lat_mixed_std_0", MIXED, 0.0, "tower", "lat", 80.0),
    ("lat_mixed_std_0.3", MIXED, 0.3, "rush", "lat", 80.0),
    ("lat_small_full_heavy_std_0", SMALL_TOWER, 0.0, "rush", "lat", HEAVY_KG),
    ("lat_mixed_light_std_0", MIXED, 0.0, "rush", "lat", LIGHT_KG),
]
SAME_INSTANT_RUN = "mixed_light_same_instant_std_0"  # E2 leaves 1.4e-14 s before E1 (doors of no time)
TRUTH_SEEDS = {SAME_INSTANT_RUN: (123, 60)}  # (seed, requests) of a run; the others: SEED, TRUTH_REQUESTS


def _truth_requests(config: SimConfig, kind: str, seed: int) -> list[Request]:
    """Returns the request list of a P1 run. config: the building. kind: as in TRUTH_RUNS. seed: the seed."""
    if kind == "rush":
        return lobby_rush(seed, TRUTH_REQUESTS, config.building.floors[-1])
    return building_requests(config, seed, TRUTH_REQUESTS)


# The P1 and P2 runs of the quick test run; the others are slow.
QUICK_RUNS = (
    "example_std_0",
    "mixed_random_std_0",
    SAME_INSTANT_RUN,
    "example_1",
    "mixed_random_2",
    "lat_small_full_std_0",
    "lat_mixed_2",
)


def _answer_with(monkeypatch: pytest.MonkeyPatch, answers: str, seed: int) -> str:
    """Returns the twin's method for a run, and makes Nearest elevator answer with seeded_answers(seed)
    when answers is "random". monkeypatch: pytest's. answers: "nearest", "lat" or "random". seed: the seed.
    """
    if answers == "lat":
        return LAT
    if answers == "random":
        monkeypatch.setattr(twin_methods, "nearest_elevator", seeded_answers(seed))
    return NEAREST


@pytest.mark.parametrize(
    ("name", "path", "std", "kind", "answers", "weight_kg"),
    [
        pytest.param(*run, marks=[] if run[0] in QUICK_RUNS else [pytest.mark.slow], id=run[0])
        for run in TRUTH_RUNS
    ],
)
def test_tc_x_5_the_model_equals_the_simulator_after_every_departure(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    path: Path,
    std: float,
    kind: str,
    answers: str,
    weight_kg: float,
) -> None:
    """TC-X-5: check P1, model truth: after every departure report the model's riders and waiting
    passengers equal the simulator's, the next door-opening is forecast within 1e-6 s when no request for
    that elevator comes first, no contradiction, no play overrun, and no early replay at std 0. Also on
    mixed elevators with doors that open in no time, with seeded random answers (passengers given to
    elevators in the middle of a stop), and with passengers of 120 and 60 kg; each with Nearest
    elevator and with Least added time (the lat_ runs, M2b). The stored case of seed 123
    has a departure a hair (1.4e-14 s) before another elevator's: its forecast is not asked there (the
    harness asks only after the last event of an instant, as a run does after a response)."""
    seed, count = TRUTH_SEEDS.get(name, (SEED, TRUTH_REQUESTS))
    method = _answer_with(monkeypatch, answers, seed)
    config = building(path, std, seed)
    requests = _truth_requests(config, kind, seed)[:count]
    found, counts = truth_differences(config, requests, weight_kg, method)
    print(name, counts)
    assert found == [], "\n".join(found[:20])
    assert counts["contradictions"] == 0 and counts["play_overruns"] == 0
    if std == 0.0:
        assert counts["early_replays"] == 0
    assert counts["departures"] >= count / 2 and counts["compared"] >= count / 4
    if name == SAME_INSTANT_RUN:
        assert counts["same_instant"] >= 1
    if kind == "rush":
        assert counts["left_behind"] >= 1  # the load really filled elevators


FORECAST_RUNS = [
    # (name, building file or MIXED, the request list: "example", "tower" or "rush", seed,
    #  who answers: "nearest", "lat" or "random", passenger weight kg)
    ("example_1", EXAMPLE_CONFIG, "example", 1, "nearest", 80.0),
    ("example_2", EXAMPLE_CONFIG, "example", 2, "nearest", 80.0),
    ("example_3", EXAMPLE_CONFIG, "example", 3, "nearest", 80.0),
    ("example_4", EXAMPLE_CONFIG, "example", 4, "nearest", 80.0),
    ("tower_1", TOWER, "tower", 1, "nearest", 80.0),
    ("tower_2", TOWER, "tower", 2, "nearest", 80.0),
    ("tower_3", TOWER, "tower", 3, "nearest", 80.0),
    ("small_full_1", SMALL_TOWER, "rush", 1, "nearest", 80.0),
    ("small_full_2", SMALL_TOWER, "rush", 2, "nearest", 80.0),
    ("small_full_3", SMALL_TOWER, "rush", 3, "nearest", 80.0),
    ("small_full_4", SMALL_TOWER, "rush", 4, "nearest", 80.0),
    ("mixed_random_1", MIXED, "tower", 1, "random", 80.0),
    ("mixed_random_2", MIXED, "rush", 2, "random", 80.0),
    ("mixed_random_3", MIXED, "tower", 3, "random", 80.0),
    ("mixed_random_4", MIXED, "rush", 4, "random", 80.0),
    ("example_heavy_1", EXAMPLE_CONFIG, "example", 1, "nearest", HEAVY_KG),
    ("mixed_heavy_random_2", MIXED, "tower", 2, "random", HEAVY_KG),
    ("mixed_light_random_3", MIXED, "rush", 3, "random", LIGHT_KG),
    ("lat_example_1", EXAMPLE_CONFIG, "example", 1, "lat", 80.0),
    ("lat_example_2", EXAMPLE_CONFIG, "example", 2, "lat", 80.0),
    ("lat_tower_1", TOWER, "tower", 1, "lat", 80.0),
    ("lat_tower_3", TOWER, "tower", 3, "lat", 80.0),
    ("lat_small_full_1", SMALL_TOWER, "rush", 1, "lat", 80.0),
    ("lat_small_full_4", SMALL_TOWER, "rush", 4, "lat", 80.0),
    ("lat_mixed_2", MIXED, "rush", 2, "lat", 80.0),
    ("lat_mixed_3", MIXED, "tower", 3, "lat", 80.0),
    ("lat_example_heavy_1", EXAMPLE_CONFIG, "example", 1, "lat", HEAVY_KG),
    ("lat_mixed_light_3", MIXED, "rush", 3, "lat", LIGHT_KG),
]


@pytest.mark.parametrize(
    ("name", "path", "kind", "seed", "answers", "weight_kg"),
    [
        pytest.param(*run, marks=[] if run[0] in QUICK_RUNS else [pytest.mark.slow], id=run[0])
        for run in FORECAST_RUNS
    ],
)
def test_tc_x_6_every_forecast_equals_a_simulation_of_the_requests_so_far(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    path: Path,
    kind: str,
    seed: int,
    answers: str,
    weight_kg: float,
) -> None:
    """TC-X-6: check P2, forecast = simulation, std 0: `predict` right after every answer gives the PICKUP
    and DROPOFF of every open trip that a second simulation of the requests so far gives, within 1e-6 s;
    a passenger the forecast leaves behind has null times, and is left behind there too. The twin's
    counters stay 0: no contradiction, no early replay, no play overrun. Also on mixed elevators with
    doors that open in no time and with seeded random answers; each with Nearest elevator and with Least
    added time (the lat_ runs, M2b). P2 holds for 80 kg passengers, and for
    any weight from the allocator's first weight measurement on (D47): with passengers of 120 or 60 kg
    the forecasts made before it are only counted (unweighed, printed), never 0 of them and never all."""
    method = _answer_with(monkeypatch, answers, seed)
    config = building(path, 0.0, seed)
    count = FORECAST_REQUESTS[0] + seed * (FORECAST_REQUESTS[1] - FORECAST_REQUESTS[0]) // 4
    requests = _truth_requests(config, kind, seed)[:count]
    found, compared, unweighed, counters = forecast_differences(config, requests, weight_kg, method)
    print(name, len(requests), "requests,", compared, "times compared,", unweighed, "unweighed,", counters)
    assert found == [], "\n".join(found[:20])
    assert compared >= len(requests)
    assert (unweighed > 0) == (weight_kg != twin_state.PASSENGER_KG) and unweighed < len(requests)
    assert counters == {"contradictions": 0, "early_replays": 0, "play_overruns": 0}


@pytest.mark.slow
def test_tc_x_10_heavy_passengers_are_forecast_right_from_the_first_measurement() -> None:
    """TC-X-10: check P2 as D47 words it, on HEAVY_SEEDS (100 to 129): 120 kg passengers in a lobby rush
    of HEAVY_REQUESTS on seeded mixed buildings, answered by the twin's own Nearest elevator, std 0. Every
    forecast from the allocator's first weight measurement on equals the second simulation (seed 113 once
    failed before it: "after 3: trip 3 on E2: pickup forecast 5.49, simulated None"); each run has
    unweighed forecasts, but not only those, and the counters stay 0."""
    unweighed_runs: list[int] = []
    for seed in HEAVY_SEEDS:
        config = mixed_building(seed, 0.0)
        requests = lobby_rush(seed, HEAVY_REQUESTS, config.building.floors[-1])
        found, compared, unweighed, counters = forecast_differences(config, requests, HEAVY_KG)
        assert found == [], f"seed {seed}: " + "\n".join(found[:20])
        assert 0 < unweighed < len(requests) and compared >= len(requests), seed
        assert counters == {"contradictions": 0, "early_replays": 0, "play_overruns": 0}, seed
        unweighed_runs.append(unweighed)
    print("unweighed forecasts per seed:", unweighed_runs)


# ---------------------------------------------------------------------------
# HELPERS: the full P6
# ---------------------------------------------------------------------------

P6_BUILDINGS = (("example", EXAMPLE_CONFIG), ("tower", TOWER), ("small", SMALL_TOWER))
P6_STDS = ((0.0, "0"), (0.3, "0.3"), (1.0, "1.0"))  # boarding std, and how the stream's name writes it
STORED_CASES = [
    # (elevators kept, requests): the stored answers and the tie cases of BUILD_SPEC 4.5, std 0
    (None, [("R1", 3.1, 0, 7), ("R2", 9.85, 0, 12)]),
    (("E1",), [("R1", 3.1, 0, 12), ("R2", 11.5, 2, 9)]),
    (("E1",), [("R1", 3.1, 0, 12), ("R2", 11.5, 3, 9)]),
    (("E1",), [("R1", 3.1, 0, 7), ("R2", 5.5, 0, 9)]),
    (("E1",), [("R1", 3.1, 0, 7), ("R2", 7.0, 0, 9)]),
    (("E1",), [(f"R{index}", 1.0 + (index - 1) / 100.0, 0, 5) for index in range(1, 14)]),
    (("E1",), [("R1", 1.0, 0, 5), ("R2", 1.0, 0, 5), ("R3", 1.0, 0, 5), ("R4", 6.6, 0, 5)]),
    (
        ("E1",),
        [("R1", 3.1, 0, 5), ("R2", 3.1, 0, 5), ("R3", 3.1, 0, 5), ("R4", 3.1, 0, 5), ("R5", 9.9, 0, 5)],
    ),
    (("E1",), [("R1", 1.0, 0, 5), ("R2", 1.0, 0, 5), ("R3", 1.0, 0, 5), ("R4", 9.1, 0, 5)]),
    (("E1",), [("R1", 3.1, 0, 12), ("R2", 12.55, 3, 9)]),
    (("E1",), [("R1", 3.1, 0, 12), ("R2", 12.56, 3, 9)]),
    (("E1",), [("R1", 1.0, 5, 0), ("R2", 12.5, 9, 0)]),
]
P6_STREAMS = [
    *[f"{name}_std_{written}" for name, _ in P6_BUILDINGS for _, written in P6_STDS],
    "small_overload",
    "out_of_service",
    "stored_cases",
    "mixed_std_0",
    "mixed_light_std_0.3",
    "contradictions",
    "edge_cases",
    "example_nearest_std_0",
    "cost_ties_std_0",
    "cost_ties_std_0.3",
]
P6_QUICK = (  # quick; the others are slow
    "example_std_0",
    "stored_cases",
    "example_nearest_std_0",
    "cost_ties_std_0",
)
TIE_ROUNDS = 20  # round trips of the cost-tie stream: from the lobby up, then back down
TIE_GAP_S = 60.0  # seconds between two of its requests: long enough for both elevators to come to rest
TIE_SEED = 17  # the seed of the floors of the cost-tie stream


def p6_record(name: str, folder: Path) -> list[tuple[str, str]]:
    """Records one P6 stream: the engine against the twin, `predict` after every response, `info` last.

    name: one of P6_STREAMS. folder: where the wire logs go.
    Returns the (line sent, the twin's reply) pairs, with every page of `explain` after every response
    (with_explains). "stored_cases" is every case of STORED_CASES one after the other; each starts with
    its own config, which resets both allocators.
    """
    return with_explains(p6_lines(name, folder))


def p6_lines(name: str, folder: Path) -> list[tuple[str, str]]:
    """Records one P6 stream as p6_record() says, without the `explain` lines. name, folder: as there."""
    log = folder / f"{name}.jsonl"
    if name == "stored_cases":
        pairs: list[tuple[str, str]] = []
        for index, (only, asks) in enumerate(STORED_CASES):
            requests = [Request(*ask) for ask in asks]
            config = helpers.example_config(0.0, only)
            pairs.extend(record_session(config, requests, folder / f"case_{index}.jsonl", ask_predict=True))
        return pairs
    if name == "small_overload":
        config = building(SMALL_TOWER, 0.3)
        rush = lobby_rush(P6_SEED, LOAD_REQUESTS, config.building.floors[-1])
        return record_session(config, rush, log, ask_predict=True)
    if name == "out_of_service":
        config = building(EXAMPLE_CONFIG, 0.3)
        requests = building_requests(config, P6_SEED + 1, P6_REQUESTS)
        return record_session(config, requests, log, ("E2",), ask_predict=True)
    if name in ("mixed_std_0", "mixed_light_std_0.3"):
        light = name == "mixed_light_std_0.3"
        config = mixed_building(P6_SEED, 0.3 if light else 0.0)
        rush = lobby_rush(P6_SEED, LOAD_REQUESTS, config.building.floors[-1])
        return record_session(config, rush, log, ask_predict=True, weight_kg=LIGHT_KG if light else 80.0)
    if name == "contradictions":
        return twin_pairs(contradiction_stream(P6_SEED))
    if name == "edge_cases":
        return twin_pairs(edge_stream())
    if name.startswith("cost_ties_std_"):
        std = float(name[len("cost_ties_std_") :])
        config = tie_building(std)
        return record_session(config, tie_requests(config), log, ask_predict=True)
    if name == "example_nearest_std_0":
        config = building(EXAMPLE_CONFIG, 0.0)
        requests = building_requests(config, P6_SEED, P6_REQUESTS)
        return record_session(config, requests, log, ask_predict=True, method=NEAREST)
    for short, path in P6_BUILDINGS:
        for std, written in P6_STDS:
            if name == f"{short}_std_{written}":
                config = building(path, std)
                requests = building_requests(config, P6_SEED, P6_REQUESTS)
                return record_session(config, requests, log, ask_predict=True)
    raise AssertionError(f"no P6 stream is called {name}")


def tie_building(std: float) -> SimConfig:
    """Returns the building of the cost-tie stream: two copies of the example's E1, A and B, that differ only
    in their ids and both start at floor 0, so that their costs and pickups tie exactly whenever both stand
    at the same floor. std: the boarding std, seconds."""
    raw = helpers.example_raw()
    shape = raw["building"]["elevators"][0]
    shape["boarding_time_s"]["std"] = std
    raw["building"]["elevators"] = [dict(shape, id="A"), dict(shape, id="B")]
    return contract_io.parse_config(raw)


def tie_requests(config: SimConfig) -> list[Request]:
    """Returns the requests of the cost-tie stream: TIE_ROUNDS rounds of one or two trips from the lobby up
    to seeded floors at one instant and, TIE_GAP_S later, a trip back down from each of those floors.
    A round starts with both elevators at rest in the lobby: its first trip up is a tie.
    config: the building."""
    rng = random.Random(TIE_SEED)
    lobby = config.building.lobby_floor if config.building.lobby_floor is not None else 0
    top = config.building.floors[-1]
    requests: list[Request] = []
    time_s = 1.0
    for _ in range(TIE_ROUNDS):
        floors = [rng.randint(lobby + 1, top)]
        if rng.random() < LOBBY_SHARE:  # a second passenger at the same instant: the tie of the first decides
            floors.append(rng.randint(lobby + 1, top))
        for floor in floors:
            requests.append(Request(f"R{len(requests) + 1}", time_s, lobby, floor))
        for floor in floors:
            requests.append(Request(f"R{len(requests) + 1}", time_s + TIE_GAP_S, floor, lobby))
        time_s += 2.0 * TIE_GAP_S
    return requests


def with_explains(pairs: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Returns a stream with every page of `explain` after every response, and the twin's replies.

    pairs: (line sent, reply) of a stream. `explain` changes nothing (BUILD_SPEC 8.3), so the other
    replies stay as they were; a fresh twin in this process gives the replies of the new lines.
    """
    twin = TwinAllocator()
    found: list[tuple[str, str]] = []
    for sent, _ in pairs:
        reply = twin.handle_line(sent)
        found.append((sent, reply))
        start = 0
        while json.loads(reply)["type"] in ("response", "explanation") and start is not None:
            ask = _line("explain", {"from": start}).decode("utf-8")
            reply = twin.handle_line(ask)
            found.append((ask, reply))
            assert json.loads(reply)["type"] == "explanation", reply
            start = json.loads(reply)["body"]["next"]
    return found


def twin_pairs(lines: list[bytes]) -> list[tuple[str, str]]:
    """Sends lines to a twin in this process and keeps the ones it accepts, with their replies.

    lines: the candidate lines. A refused line changes nothing (BUILD_SPEC 8.3), so dropping it leaves
    the other replies as they were. Returns the (line sent, the twin's reply) pairs.
    """
    twin = TwinAllocator()
    pairs: list[tuple[str, str]] = []
    for line in lines:
        text = line.decode("utf-8")
        reply = twin.handle_line(text)
        if json.loads(reply)["type"] != ERROR:
            pairs.append((text, reply))
    return pairs


def contradiction_stream(seed: int) -> list[bytes]:
    """Returns a seeded stream of valid messages that the engine never sends: state reports of every kind
    (a stop, a leg or idle anywhere, any person count and load, also none), switches of service, requests
    and forecasts (one after every request too), on a mixed building, so that every contradiction path
    of the model is taken.
    seed: the seed. Some lines may be refused (a request with no candidate); twin_pairs() drops those.
    """
    rng = random.Random(seed)
    raw = mixed_raw(seed, 0.0)
    elevators = raw["building"]["elevators"]
    top = raw["building"]["floors"]["max"]
    lines = [_line("config", raw)]
    time_s = 0.0
    number = 0
    for _ in range(SEMANTIC_LINES):
        time_s += rng.choice(SEMANTIC_STEPS_S)
        item = rng.choice(elevators)
        roll = rng.random()
        if roll < 0.35:
            number += 1
            src = rng.randint(0, top)
            dst = rng.choice([floor for floor in range(top + 1) if floor != src])
            body: dict[str, Any] = {"request_id": f"R{number}", "time_s": time_s, "src": src, "dst": dst}
            lines.append(_line("request", body))
            lines.append(PREDICT_LINE.encode("utf-8"))
        elif roll < 0.75:
            queue = [rng.randint(0, top) for _ in range(rng.choice((0, 0, 1, 1, 2, 3)))]
            body = {"elevator_id": item["id"], "time_s": time_s, "floor": rng.randint(0, top), "queue": queue}
            if len(queue) > 0 and rng.random() < 0.4:
                body["floor"] = queue[0]
            if rng.random() < 0.85:
                body["persons"] = rng.choice(SEMANTIC_PERSONS)
            if rng.random() < 0.85:
                body["load_kg"] = rng.choice(SEMANTIC_LOADS_KG)
            lines.append(_line("state", body))
        elif roll < 0.82:
            body = {"elevator_id": item["id"], "time_s": time_s, "in_service": rng.random() < 0.6}
            lines.append(_line("service", body))
        else:
            lines.append(_line("predict", {"from": rng.choice((0, 0, 0, 1, 64))}))
    lines.append(PREDICT_LINE.encode("utf-8"))
    lines.append(_line("info", {}))
    return lines


def edge_stream() -> list[bytes]:
    """Returns hand-made valid lines at the edges: a request 0.5e-9 s before a departure report that
    counts it in (the EPS of in_line, D20); a building of 16 elevators over 128 floors with an id of 31
    bytes; reports without persons or load; numbers at the edge of what is accepted (a subnormal load,
    -0.0 and 17-digit times)."""
    example = json.loads(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
    for item in example["building"]["elevators"]:
        item["boarding_time_s"]["std"] = 0.0
    td = 7.0
    lines = [
        _line("config", example),
        _line("request", {"request_id": "R1", "time_s": 1.0, "src": 0, "dst": 5}),
        _line(
            "state", {"elevator_id": "E1", "time_s": td - 0.5 * EPS, "floor": 0, "queue": [0], "persons": 1}
        ),
        _line("request", {"request_id": "R2", "time_s": td - 0.5 * EPS, "src": 0, "dst": 9}),
        PREDICT_LINE.encode("utf-8"),
        _line(
            "state",
            {"elevator_id": "E1", "time_s": td, "floor": 0, "queue": [5], "persons": 2, "load_kg": 160},
        ),
        PREDICT_LINE.encode("utf-8"),
    ]
    big = mixed_raw(P6_SEED, 0.0)
    first = big["building"]["elevators"][0]
    lowest = -10
    highest = lowest + SPAN_FLOORS - 1
    big["building"]["floors"] = {"min": lowest, "max": highest}
    elevators = []
    for index in range(twin_state.LIMIT_ELEVATORS):
        item = json.loads(json.dumps(first))
        item["id"] = f"E{index + 1}"
        item["floors"] = {"min": lowest, "max": highest}
        item["initial_floor"] = lowest + index * 8
        elevators.append(item)
    elevators[0]["id"] = LONG_ID
    big["building"]["elevators"] = elevators
    lines.append(_line("config", big))
    asks = [(LONG_ID[:30] + "1", -0.0, lowest, highest), ("R2", 0.30000000000000004, highest, lowest)]
    asks.append(("R3", 1.0000000000000002, 50, 0))
    for request_id, time_s, src, dst in asks:
        lines.append(_line("request", {"request_id": request_id, "time_s": time_s, "src": src, "dst": dst}))
        lines.append(PREDICT_LINE.encode("utf-8"))
    lines.append(_line("state", {"elevator_id": LONG_ID, "time_s": 2.0, "floor": lowest, "queue": [lowest]}))
    lines.append(
        _line("state", {"elevator_id": "E2", "time_s": 2.5, "floor": -2, "queue": [], "load_kg": 1e-320})
    )
    lines.append(PREDICT_LINE.encode("utf-8"))
    lines.append(_line("info", {}))
    return lines


def bad_line_stream(lines: list[bytes], seed: int) -> tuple[list[bytes], set[int]]:
    """Mixes every stored bad line into a valid stream at seeded places.

    lines: the valid stream; its first line is the config. seed: where the bad lines go.
    Lines that are bad before a config come before it; the others, and the lines that are not UTF-8,
    after it. Returns the mixed stream and the places of the bad lines in it.
    """
    rows = [json.loads(row) for row in BAD_LINES_FILE.read_text(encoding="utf-8").splitlines()]
    utf8 = [
        bytes.fromhex(json.loads(row)["hex"])
        for row in BAD_UTF8_FILE.read_text(encoding="utf-8").splitlines()
    ]
    first = [row["line"].encode("utf-8") for row in rows if not row["needs_config"]]
    later = [row["line"].encode("utf-8") for row in rows if row["needs_config"]] + utf8
    rng = random.Random(seed)
    rest: list[bytes | None] = list(lines[1:])
    marked: list[bytes | None] = []
    for bad in later:  # None marks a bad line's place; the line itself is put in below, in order
        rest.insert(rng.randint(0, len(rest)), None)
        marked.append(bad)
    stream = [*first, lines[0]]
    places = set(range(len(first)))
    for item in rest:
        if item is None:
            places.add(len(stream))
            stream.append(marked.pop(0) or b"")
        else:
            stream.append(item)
    return stream, places


def mutate(line: bytes, rng: random.Random) -> bytes:
    """Returns a line with one seeded change: a digit changed (5 times in 12), a whole number replaced by
    one of EDGE_NUMBERS (2 in 12), or one byte deleted, doubled, put in, replaced, or swapped with the
    next. line: the line. rng: the seeded random source."""
    digits = [index for index in range(len(line)) if 0x30 <= line[index] <= 0x39]
    kind = rng.randrange(12)
    if len(line) == 0:
        return bytes([rng.choice(MUTATION_BYTES)])
    at = rng.randrange(len(line))
    if kind < 5 and len(digits) > 0:
        at = rng.choice(digits)
        return line[:at] + bytes([rng.choice(b"0123456789")]) + line[at + 1 :]
    if kind >= 10 and len(digits) > 0:
        start = rng.choice(digits)
        end = start
        while start > 0 and line[start - 1] in b"0123456789.eE+-":
            start -= 1
        while end < len(line) and line[end] in b"0123456789.eE+-":
            end += 1
        return line[:start] + rng.choice(EDGE_NUMBERS) + line[end:]
    if kind == 5:
        return line[:at] + line[at + 1 :]
    if kind == 6:
        return line[: at + 1] + line[at:]
    if kind == 7:
        return line[:at] + bytes([rng.choice(MUTATION_BYTES)]) + line[at:]
    if kind == 8:
        return line[:at] + bytes([rng.choice(MUTATION_BYTES)]) + line[at + 1 :]
    return line[:at] + line[at + 1 : at + 2] + line[at : at + 1] + line[at + 2 :]


def probe_line(config_line: bytes) -> bytes:
    """Returns a valid request for the end of a stream: very late, from the lowest to the highest floor
    of the config's first elevator. config_line: the stream's config message."""
    config = contract_io.parse_config(json.loads(config_line)["body"])
    floors = config.building.elevators[0].floors
    body = {"request_id": "PROBE", "time_s": PROBE_TIME_S, "src": floors[0], "dst": floors[-1]}
    return _line("request", body)


def mutation_differences(command: list[str], lines: list[bytes], seed: int) -> tuple[list[str], int]:
    """Sends a seeded mutated copy of a stream, with a valid request at the end, to C and to the twin.

    command: the stand-in. lines: the stream; its first line is the config and stays. seed: the seed.
    Returns the differences (a mutated line: its reply type; every other line: the whole reply) and how
    many mutated lines were accepted by both sides (not `error`).
    """
    rng = random.Random(seed)
    stream = list(lines)
    changed: set[int] = set()
    for _ in range(MUTATED_LINES):
        index = rng.randrange(1, len(stream))
        stream[index] = mutate(stream[index], rng)
        changed.add(index)
    stream.append(probe_line(lines[0]))
    c_replies = run_stream(command, stream)
    twin_replies = run_stream(TWIN_COMMAND, stream)
    found: list[str] = []
    accepted = 0
    for index in range(len(stream)):
        c_type = json.loads(c_replies[index])["type"]
        if index in changed:
            if c_type != json.loads(twin_replies[index])["type"]:
                found.append(
                    f"mutated line {index + 1} {stream[index][:160]!r}: C {c_replies[index]!r}, "
                    f"twin {twin_replies[index]!r}"
                )
            elif c_type != ERROR:
                accepted += 1
            continue
        difference = reply_difference(c_replies[index], twin_replies[index])
        if difference is not None:
            found.append(f"line {index + 1} {stream[index][:160]!r}: {difference}")
    return found, accepted


# ---------------------------------------------------------------------------
# FIXTURES AND TESTS: the full P6
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def p6_sessions(tmp_path_factory: pytest.TempPathFactory) -> Callable[[str], list[tuple[str, str]]]:
    """Returns a function that records a P6 stream by its name, once per test run."""
    folder = tmp_path_factory.mktemp("p6")
    recorded: dict[str, list[tuple[str, str]]] = {}

    def get(name: str) -> list[tuple[str, str]]:
        """Returns the (line sent, the twin's reply) pairs of one stream. name: one of P6_STREAMS."""
        if name not in recorded:
            recorded[name] = p6_record(name, folder)
        return recorded[name]

    return get


def _p6_params() -> list[Any]:
    """Returns the P6 stream names as test parameters, the long ones marked slow."""
    return [
        pytest.param(name, marks=[] if name in P6_QUICK else [pytest.mark.slow], id=name)
        for name in P6_STREAMS
    ]


@pytest.mark.parametrize("name", _p6_params())
def test_tc_x_7_c_equals_the_twin_with_a_forecast_after_every_response(
    standin_command: list[str], p6_sessions: Callable[[str], list[tuple[str, str]]], name: str
) -> None:
    """TC-X-7: check P6: a stream recorded with a `predict` after every response (every page) and an
    `info` at the end gets equal replies from the C stand-in and from the twin, every float bit for bit;
    the twin's process repeats the recorded replies; no error, and every response has its forecast."""
    pairs = p6_sessions(name)
    lines = [sent.encode("utf-8") for sent, _ in pairs]
    c_replies = run_stream(standin_command, lines)
    twin_replies = run_stream(TWIN_COMMAND, lines)
    assert twin_replies == [reply for _, reply in pairs]
    found = stream_differences(lines, c_replies, twin_replies)
    assert found == [], "\n".join(found[:5])
    kinds = [json.loads(reply)["type"] for reply in c_replies]
    assert "error" not in kinds and kinds[-1] == "info"
    assert kinds.count("prediction") >= kinds.count("response") >= 2
    print(name, len(lines), "lines,", kinds.count("prediction"), "forecasts")


def test_tc_x_8_every_bad_line_mixed_into_a_forecast_stream_gets_the_same_reply(
    standin_command: list[str], p6_sessions: Callable[[str], list[tuple[str, str]]]
) -> None:
    """TC-X-8: check P6: every stored bad line and every line that is not UTF-8, mixed at seeded places
    into a stream with forecasts: both sides refuse each of them, and every reply is equal."""
    lines = [sent.encode("utf-8") for sent, _ in p6_sessions("example_std_0")]
    stream, places = bad_line_stream(lines, P6_SEED)
    c_replies = run_stream(standin_command, stream)
    twin_replies = run_stream(TWIN_COMMAND, stream)
    found = stream_differences(stream, c_replies, twin_replies)
    assert found == [], "\n".join(found[:5])
    refused = [index for index in places if json.loads(c_replies[index])["type"] == ERROR]
    assert sorted(refused) == sorted(places)
    assert [json.loads(reply)["type"] for reply in c_replies].count("prediction") >= P6_REQUESTS


@pytest.mark.parametrize("name", _p6_params())
def test_tc_x_9_a_seeded_mutation_of_every_stream_gets_the_same_replies(
    standin_command: list[str], p6_sessions: Callable[[str], list[tuple[str, str]]], name: str
) -> None:
    """TC-X-9: check P6: MUTATION_ROUNDS seeded copies of the stream, each with MUTATED_LINES lines
    changed: after a mutated line both sides give the same reply type, every other reply is equal, and
    a valid request at the end gets the same answer from both."""
    lines = [sent.encode("utf-8") for sent, _ in p6_sessions(name)]
    accepted = 0
    for round_number in range(MUTATION_ROUNDS):
        found, taken = mutation_differences(standin_command, lines, P6_SEED * 1000 + round_number)
        assert found == [], f"round {round_number}:\n" + "\n".join(found[:5])
        accepted += taken
    print(name, accepted, "mutated lines were accepted by both sides")


def test_tc_x_47_the_cost_tie_stream_holds_exact_ties_won_by_the_first_elevator(
    p6_sessions: Callable[[str], list[tuple[str, str]]],
) -> None:
    """TC-X-47: the cost-tie stream of P6 is what it is named for: at least TIE_ROUNDS / 2 explanations
    where both elevators have room and exactly the same cost and pickup, and each of them chose A, the
    first in the config (BUILD_SPEC 8.2)."""
    ties = 0
    for _, reply in p6_sessions("cost_ties_std_0"):
        parsed = json.loads(reply)
        if parsed["type"] != "explanation":
            continue
        rows = parsed["body"]["candidates"]
        if len(rows) == 2 and rows[0]["has_room"] and rows[1]["has_room"]:
            same_cost = rows[0]["cost_s"] == rows[1]["cost_s"]
            if same_cost and rows[0]["pickup_s"] == rows[1]["pickup_s"]:
                ties += 1
                assert parsed["body"]["chosen"] == "A", parsed
    print("cost ties:", ties)
    assert ties >= TIE_ROUNDS // 2
