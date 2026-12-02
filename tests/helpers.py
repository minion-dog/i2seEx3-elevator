"""Shared helpers of the tests: allocators that follow a script, random buildings, the contract's example.

The scripted allocators implement the engine's Allocator protocol inside the test process, with no wire
and no rules of their own, so a test decides every answer. Each one keeps a log of every call it got.
The random maker is seeded: the same seed always gives the same building and the same request list.

Not a test file and not run on its own. Used by tests/test_engine.py, tests/test_recording.py,
tests/test_model.py and tests/test_parity.py.
"""

import csv
import json
import math
import random
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from allocator.twin.protocol import TwinAllocator
from sim import contract_io, engine, link
from sim.elevator_machine import ElevatorMachine
from sim.link import CallableTransport, WireAllocator
from sim.model import ASSIGN, DROPOFF, PICKUP, ElevatorModel, Request, SimConfig, StateReport, Trip
from tools import c_build

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_PATH = REPO_ROOT / "contract" / "example.config.json"
MIN_ELEVATORS = 2  # a random building has at least this many elevators (PLAN M1)
MAX_ELEVATORS = 6  # and at most this many
MIN_FLOORS = 5  # a random building has at least this many floors (PLAN M1)
MAX_FLOORS = 30  # and at most this many
LOWEST_FLOORS = (0, 0, -1, -2)  # the bottom floor of a random building: mostly 0, sometimes parking floors
PERSON_LIMITS = (3, 6, 13)  # max_persons of a random elevator; the small ones leave passengers behind
WEIGHT_LIMITS_KG = (450.0, 630.0, 1000.0)  # max_weight_kg of a random elevator
DOOR_OPEN_CHOICES_S = (1.5, 2.0, 2.5)  # seconds for the doors to open
DOOR_CLOSE_CHOICES_S = (2.0, 2.5, 3.0)  # seconds for the doors to close
SPEED_CHOICES = (0.8, 1.0, 1.6, 2.5)  # top speed, floors per second
ACCEL_CHOICES = (0.3, 0.5, 0.8)  # acceleration, floors per second squared
BOARDING_MEAN_CHOICES_S = (1.0, 1.2)  # mean seconds for one passenger through the door
BOARDING_MIN_S = 0.3  # the shortest time through the door, seconds
SKIP_SHARE = 0.3  # with skip_floors, each elevator after the second also skips floors this often
LOBBY_SHARE = 0.4  # this share of random requests starts at the lowest floor, so that lines form there
TICKS_PER_SECOND = 100  # request times are whole hundredths of a second: 2 decimals, as in requests.csv
REAL_STANDIN = "standin"  # real_allocator(): the C stand-in answers, built on this PC
REAL_TWIN = "twin"  # real_allocator(): the Python twin answers, as its own process (no C compiler here)

# ---------------------------------------------------------------------------
# PUBLIC: scripted allocators
# ---------------------------------------------------------------------------


class ScriptedAllocator:
    """An allocator inside the test process. It logs every call; a subclass decides the answers.

    calls: (kind, what) of every call, in order. kind is "config", "method", "service", "state",
    "request", "explain", "predict" or "info"; what is the argument (a tuple for "service", None for the
    last three). config: the last config. out_of_service: ids switched off by set_service.
    closed: True after close(). explains: True makes explain() answer with the number of the last request.
    """

    def __init__(self) -> None:
        """Makes an allocator that has seen nothing yet."""
        self.calls: list[tuple[str, object]] = []
        self.config: SimConfig | None = None
        self.out_of_service: list[str] = []
        self.closed: bool = False
        self.explains: bool = False

    def configure(self, config: SimConfig) -> None:
        """Takes the config message. config: the building."""
        self.calls.append(("config", config))
        self.config = config

    def set_method(self, name: str) -> None:
        """Takes the method message. name: the method's name."""
        self.calls.append(("method", name))

    def set_service(self, elevator_id: str, time_s: float, in_service: bool) -> None:
        """Takes the service message. elevator_id: which. time_s: when, seconds. in_service: on or off."""
        self.calls.append(("service", (elevator_id, time_s, in_service)))
        if not in_service:
            self.out_of_service.append(elevator_id)

    def report_state(self, state: StateReport) -> None:
        """Takes one state report. state: where one elevator is."""
        self.calls.append(("state", state))

    def allocate(self, request: Request) -> str:
        """Answers one request with an elevator id. request: the request, with the time it is handled at."""
        self.calls.append(("request", request))
        return self.choose(request)

    def choose(self, request: Request) -> str:
        """Returns the elevator for a request; every subclass has its own rule. request: the request."""
        raise NotImplementedError

    def explain(self) -> object | None:
        """Returns a small explanation when `explains` is set, else None ("not supported")."""
        self.calls.append(("explain", None))
        if self.explains:
            return {"number": len(self.requests())}
        return None

    def predict(self) -> object | None:
        """Returns None: a scripted allocator has no model to predict with."""
        self.calls.append(("predict", None))
        return None

    def info(self) -> dict[str, Any]:
        """Returns what this allocator says about itself."""
        self.calls.append(("info", None))
        return {"core": 0, "build": "scripted"}

    def close(self) -> None:
        """Marks the allocator as closed."""
        self.closed = True

    def states(self) -> list[StateReport]:
        """Returns every state report received, in order."""
        return [what for kind, what in self.calls if kind == "state" and isinstance(what, StateReport)]

    def requests(self) -> list[Request]:
        """Returns every request received, in order."""
        return [what for kind, what in self.calls if kind == "request" and isinstance(what, Request)]

    def kinds(self) -> list[str]:
        """Returns the kind of every call, in order."""
        return [kind for kind, _ in self.calls]


class Always(ScriptedAllocator):
    """Answers every request with the same elevator, whether that is a good answer or not."""

    def __init__(self, elevator_id: str) -> None:
        """elevator_id: the answer to everything; it may name an elevator that does not exist."""
        super().__init__()
        self.elevator_id: str = elevator_id

    def choose(self, request: Request) -> str:
        """Returns the one elevator. request: not read."""
        return self.elevator_id


class Script(ScriptedAllocator):
    """Answers the n-th request it gets with the n-th id of a fixed list."""

    def __init__(self, answers: list[str]) -> None:
        """answers: the elevator ids, in the order of the requests sent (retries are requests too)."""
        super().__init__()
        self.answers: list[str] = list(answers)

    def choose(self, request: Request) -> str:
        """Returns the next id of the script. Raises RuntimeError when the script has run out."""
        place = len(self.requests()) - 1
        if place >= len(self.answers):
            raise RuntimeError(f'the script has no answer for request "{request.request_id}"')
        return self.answers[place]


class FirstFit(ScriptedAllocator):
    """Answers with the first elevator of the config that stops at both floors and is in service."""

    def choose(self, request: Request) -> str:
        """Returns that elevator's id. Raises RuntimeError when no elevator fits. request: the request."""
        assert self.config is not None, "a request came before the config"
        for elevator in self.config.building.elevators:
            if elevator.id in self.out_of_service:
                continue
            if elevator.serves(request.src) and elevator.serves(request.dst):
                return elevator.id
        raise RuntimeError(f'no elevator fits request "{request.request_id}"')


class Seeded(ScriptedAllocator):
    """Answers with a random elevator among those that stop at both floors and are in service.

    The choice comes from a seeded generator, so the same run always gets the same answers; it spreads
    the passengers over the whole building without any rule of its own.
    """

    def __init__(self, seed: int) -> None:
        """seed: the seed of the choices."""
        super().__init__()
        self.rng: random.Random = random.Random(seed)

    def choose(self, request: Request) -> str:
        """Returns one fitting elevator's id. Raises RuntimeError when none fits. request: the request."""
        assert self.config is not None, "a request came before the config"
        fitting: list[str] = []
        for elevator in self.config.building.elevators:
            if elevator.id not in self.out_of_service and elevator.serves(request.src):
                if elevator.serves(request.dst):
                    fitting.append(elevator.id)
        if len(fitting) == 0:
            raise RuntimeError(f'no elevator fits request "{request.request_id}"')
        return self.rng.choice(fitting)


class Failing(FirstFit):
    """Works like FirstFit until one chosen call, and raises there, as an allocator in trouble does."""

    def __init__(self, fail_on: str, at: int = 1) -> None:
        """fail_on: the kind of call that fails: "config", "method", "service", "state", "request" or
        "explain". at: which call of that kind fails, counted from 1."""
        super().__init__()
        self.fail_on: str = fail_on
        self.at: int = at

    def _trip(self, kind: str) -> None:
        """Raises RuntimeError when this is the chosen call. kind: the kind of the call just logged."""
        if kind == self.fail_on and self.kinds().count(kind) == self.at:
            raise RuntimeError(f"no answer to {kind} within 5 s")

    def configure(self, config: SimConfig) -> None:
        """Takes the config, or fails. config: the building."""
        super().configure(config)
        self._trip("config")

    def set_method(self, name: str) -> None:
        """Takes the method, or fails. name: the method's name."""
        super().set_method(name)
        self._trip("method")

    def set_service(self, elevator_id: str, time_s: float, in_service: bool) -> None:
        """Takes the service message, or fails. Arguments as in ScriptedAllocator."""
        super().set_service(elevator_id, time_s, in_service)
        self._trip("service")

    def report_state(self, state: StateReport) -> None:
        """Takes one state report, or fails. state: the report."""
        super().report_state(state)
        self._trip("state")

    def allocate(self, request: Request) -> str:
        """Answers one request, or fails. request: the request."""
        answer = super().allocate(request)
        self._trip("request")
        return answer

    def explain(self) -> object | None:
        """Answers explain, or fails."""
        answer = super().explain()
        self._trip("explain")
        return answer


# ---------------------------------------------------------------------------
# PUBLIC: buildings and request lists
# ---------------------------------------------------------------------------


def example_raw() -> dict[str, Any]:
    """Returns the contract's example config as parsed JSON, so that a test can change it first."""
    raw: dict[str, Any] = json.loads(EXAMPLE_PATH.read_text(encoding="utf-8"))
    return raw


def example_config(boarding_std_s: float | None = 0.0, only: tuple[str, ...] | None = None) -> SimConfig:
    """Returns the contract's example building, by default with every boarding std set to 0.

    boarding_std_s: the std of every elevator's boarding time, seconds; None keeps the file's values.
    only: keep just the elevators with these ids; None keeps all.
    """
    raw = example_raw()
    building = raw["building"]
    if only is not None:
        building["elevators"] = [item for item in building["elevators"] if item["id"] in only]
    if boarding_std_s is not None:
        for item in building["elevators"]:
            item["boarding_time_s"]["std"] = boarding_std_s
    return contract_io.parse_config(raw)


def ask(request_id: str, time_s: float, src: int, dst: int) -> Request:
    """Returns one request. request_id: its id. time_s: when, seconds. src, dst: the two floors."""
    return Request(request_id, time_s, src, dst)


def random_scenario(
    seed: int,
    skip_floors: bool = False,
    n_requests: int = 30,
    mean_gap_s: float = 5.0,
    boarding_std_s: float = 0.0,
) -> tuple[SimConfig, list[Request]]:
    """Returns a random building and a random request list; the same arguments always give the same pair.

    seed: the seed of every choice, and the config's seed. skip_floors: True gives at least one elevator
    that stops only at some floors; False gives none. n_requests: how many requests.
    mean_gap_s: the mean time between two requests, seconds. boarding_std_s: the std of every boarding
    time, seconds.
    The building has 2 to 6 elevators and 5 to 30 floors. The first elevator stops at every floor, so
    every request can be served. Request times have 2 decimals and no two are the same.
    """
    rng = random.Random(seed)
    lowest = rng.choice(LOWEST_FLOORS)
    highest = lowest + rng.randint(MIN_FLOORS, MAX_FLOORS) - 1
    floors = list(range(lowest, highest + 1))
    elevators: list[dict[str, Any]] = []
    for index in range(rng.randint(MIN_ELEVATORS, MAX_ELEVATORS)):
        served: object = {"min": lowest, "max": highest}
        start = rng.choice(floors)
        if skip_floors and index > 0 and (index == 1 or rng.random() < SKIP_SHARE):
            some = sorted(rng.sample(floors, rng.randint(2, len(floors) - 1)))
            served = some
            start = rng.choice(some)
        elevators.append(
            {
                "id": f"E{index + 1}",
                "floors": served,
                "initial_floor": start,
                "max_weight_kg": rng.choice(WEIGHT_LIMITS_KG),
                "max_persons": rng.choice(PERSON_LIMITS),
                "door_open_s": rng.choice(DOOR_OPEN_CHOICES_S),
                "door_close_s": rng.choice(DOOR_CLOSE_CHOICES_S),
                "max_speed_floors_per_s": rng.choice(SPEED_CHOICES),
                "acceleration_floors_per_s2": rng.choice(ACCEL_CHOICES),
                "boarding_time_s": {
                    "mean": rng.choice(BOARDING_MEAN_CHOICES_S),
                    "std": boarding_std_s,
                    "min": BOARDING_MIN_S,
                },
            }
        )
    raw = {
        "seed": seed,
        "building": {
            "name": f"Random building {seed}",
            "floors": {"min": lowest, "max": highest},
            "elevators": elevators,
        },
    }
    requests: list[Request] = []
    ticks = 0
    for index in range(n_requests):
        ticks += max(1, int(rng.expovariate(1.0 / mean_gap_s) * TICKS_PER_SECOND))
        src = lowest
        if rng.random() >= LOBBY_SHARE:
            src = rng.choice(floors)
        dst = rng.choice([floor for floor in floors if floor != src])
        requests.append(Request(f"R{index + 1}", ticks / TICKS_PER_SECOND, src, dst))
    return contract_io.parse_config(raw), requests


def has_skipping_elevator(config: SimConfig) -> bool:
    """Checks whether some elevator of a building does not stop at every floor. config: the building."""
    return any(len(elevator.floors) < len(config.building.floors) for elevator in config.building.elevators)


# ---------------------------------------------------------------------------
# PUBLIC: the rules, read back from the files of a run (PLAN M1, BUILD_SPEC section 11, check P4)
# ---------------------------------------------------------------------------


@dataclass
class RunFacts:
    """What check_run_files() counted, so that a test can show its checks met real cases.

    requests: ids in output.csv. dropoffs: DROPOFF rows. stops: rows of stops.csv. reopenings: stops that
    began the moment the stop before closed. left_behind: passengers who did not fit. retries: rows of
    retries.csv. empty_stops: stops with nobody in, out or left. retargets: flights whose stop changed
    on the way.
    """

    requests: int = 0
    dropoffs: int = 0
    stops: int = 0
    reopenings: int = 0
    left_behind: int = 0
    retries: int = 0
    empty_stops: int = 0
    retargets: int = 0


def read_csv(path: Path) -> list[dict[str, str]]:
    """Returns the rows of a CSV file, each as {column: cell}. path: the file."""
    with open(path, encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def travel_time_s(floors: float, v_max: float, accel: float) -> float:
    """Returns the time from rest to rest over a distance, by the closed formula, written here on its own.

    floors: the distance. v_max: top speed, floors per second. accel: floors per second squared.
    Long flight: speed up, cruise, brake. Short flight: speed up, brake. Returns seconds.
    """
    ramp = v_max * v_max / (2.0 * accel)
    if floors >= 2.0 * ramp:
        return 2.0 * v_max / accel + (floors - 2.0 * ramp) / v_max
    return 2.0 * math.sqrt(floors / accel)


def check_run_files(
    folder: Path, config: SimConfig, requests: list[Request], weight_kg: float = 80.0
) -> RunFacts:
    """Checks the files of one finished run against the rules, with no simulator code, and returns counts.

    folder: where the run was saved. config: the building of the run. requests: its request list.
    weight_kg: the weight of one passenger in the run.
    The three parts: every request's rows in output.csv (PLAN M1); stops.csv against output.csv
    (PLAN M1); the rules of check P4, from recording.json with full precision.
    """
    facts = RunFacts()
    output = read_csv(folder / "output.csv")
    stops = read_csv(folder / "stops.csv")
    retries = read_csv(folder / "retries.csv")
    _check_output_rows(output, retries, config, requests, facts)
    _check_stops_against_output(output, stops, facts)
    with open(folder / "recording.json", encoding="utf-8") as file:
        recording = json.load(file)
    _check_p4(recording, stops, config, requests, weight_kg, facts)
    return facts


# ---------------------------------------------------------------------------
# PUBLIC: the engine against the twin in this process (checks P1 and P2, BUILD_SPEC section 11)
# ---------------------------------------------------------------------------


def run_twin(
    config: SimConfig,
    requests: list[Request],
    ask_predict: bool = False,
    on_departure: Callable[[engine.World, ElevatorMachine], None] | None = None,
    twin: TwinAllocator | None = None,
    passenger_weight_kg: float = engine.DEFAULT_WEIGHT_KG,
) -> tuple[engine.World, TwinAllocator]:
    """Runs the engine with the twin behind an in-process line transport, and returns the world and the twin.

    config: the building. requests: the request list (at least one). ask_predict: True asks for the twin's
    forecast right after every answer (world.predicts). on_departure: called after each departure report.
    twin: the twin to use, so that on_departure can read it during the run; None makes a new one.
    passenger_weight_kg: the weight of every passenger in the run, in kilograms.
    The twin's model can be read afterwards through twin.a.
    """
    if twin is None:
        twin = TwinAllocator()
    allocator = WireAllocator(CallableTransport(twin.handle_line))
    worlds: list[engine.World] = []

    def keep_world(world: engine.World, trip: Trip) -> None:
        """Keeps the world of the run at the first answer. world: the run. trip: not read."""
        if len(worlds) == 0:
            worlds.append(world)

    settings = engine.RunSettings(
        passenger_weight_kg=passenger_weight_kg,
        ask_predict=ask_predict,
        on_departure=on_departure,
        on_response=keep_world,
    )
    engine.run(config, requests, settings, allocator)
    allocator.close()
    return worlds[0], twin


def real_allocator() -> str:
    """Returns which allocator a test runs through the wire: REAL_STANDIN when this PC has a C compiler
    (the C stand-in, as on Maor's PC), else REAL_TWIN (the Python twin, as the demo ladder does).
    Also the word that `python -m sim run --allocator` takes for it."""
    if len(c_build.find_compilers()) > 0:
        return REAL_STANDIN
    return REAL_TWIN


def launch_real_allocator(mode: str = link.TCP) -> link.AllocatorProcess:
    """Starts the allocator that real_allocator() names, as its own process, and returns it.

    mode: link.TCP or link.STDIO. Use it in a `with` block; it must end with exit code 0.
    Raises c_build.BuildError when the C code does not build, link.LinkError when it does not start.
    """
    if real_allocator() == REAL_STANDIN:
        return link.launch_standin(mode)
    return link.launch_twin(mode)


def forecast_of(prediction: object, number: int) -> dict[str, Any]:
    """Returns the row of one trip in a `prediction` body. prediction: the body. number: the trip's number.

    Fails the test when the forecast does not list that trip.
    """
    assert isinstance(prediction, dict), f"no forecast: {prediction!r}"
    for row in prediction["trips"]:
        if row["number"] == number:
            return dict(row)
    raise AssertionError(f"the forecast does not list trip {number}: {prediction}")


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def _check_output_rows(
    output: list[dict[str, str]],
    retries: list[dict[str, str]],
    config: SimConfig,
    requests: list[Request],
    facts: RunFacts,
) -> None:
    """Checks each request's rows: ASSIGN at the request time, then PICKUP, then DROPOFF, one elevator.

    output, retries: the rows of the two files. config, requests: the run's input. facts: gets the counts.
    A request that was left behind has only its ASSIGN row, and retries.csv names the request after it.
    Every passenger has exactly one DROPOFF over the whole chain of ids.
    """
    elevators = {elevator.id: elevator for elevator in config.building.elevators}
    asked = {request.request_id: request for request in requests}
    asked_at = {request.request_id: f"{request.time_s:.2f}" for request in requests}
    first_of = {request.request_id: request.request_id for request in requests}
    next_id: dict[str, str] = {}
    for row in retries:
        assert row["old_id"] in first_of and row["new_id"] not in first_of, row
        assert first_of[row["old_id"]] == row["first_id"], row
        first_of[row["new_id"]] = row["first_id"]
        asked_at[row["new_id"]] = row["time_s"]
        next_id[row["old_id"]] = row["new_id"]
    rows_of: dict[str, list[dict[str, str]]] = {request_id: [] for request_id in first_of}
    for row in output:
        assert row["request_id"] in rows_of, f"output.csv has an unknown request id: {row}"
        rows_of[row["request_id"]].append(row)
    dropoffs_of: dict[str, int] = {request.request_id: 0 for request in requests}
    for request_id, rows in rows_of.items():
        first = asked[first_of[request_id]]
        events = [row["event"] for row in rows]
        assert events in ([ASSIGN], [ASSIGN, PICKUP, DROPOFF]), f"{request_id}: {events}"
        assert (events == [ASSIGN]) == (request_id in next_id), f"{request_id}: left behind or not?"
        assert rows[0]["time_s"] == asked_at[request_id], f"{request_id}: ASSIGN is not at the request time"
        elevator = elevators[rows[0]["elevator_id"]]
        assert elevator.serves(first.src) and elevator.serves(first.dst), f"{request_id}: {elevator.id}"
        for row in rows:
            assert (row["src"], row["dst"]) == (str(first.src), str(first.dst)), row
            assert row["elevator_id"] == elevator.id, f"{request_id}: two elevators"
        assert rows[0]["floor"] == str(first.src), rows[0]
        if len(rows) == 3:
            assert (rows[1]["floor"], rows[2]["floor"]) == (str(first.src), str(first.dst)), request_id
            assert float(rows[0]["time_s"]) <= float(rows[1]["time_s"]) < float(rows[2]["time_s"]), request_id
            dropoffs_of[first_of[request_id]] += 1
    assert all(count == 1 for count in dropoffs_of.values()), "a passenger without exactly one DROPOFF"
    facts.requests = len(rows_of)
    facts.dropoffs = len([row for row in output if row["event"] == DROPOFF])  # the rows, not the requests
    facts.retries = len(retries)


def _check_stops_against_output(
    output: list[dict[str, str]], stops: list[dict[str, str]], facts: RunFacts
) -> None:
    """Checks that stops.csv and output.csv tell the same story (PLAN M1). facts: gets the counts.

    output, stops: the rows of the two files, times as printed. Every DROPOFF has the door-open time of
    one stop of that elevator at that floor. Every PICKUP has the later of that stop's door-open time and
    its own ASSIGN time, and is not after the stop's closing start. The counts of each stop match.
    """
    assigned_at = {row["request_id"]: float(row["time_s"]) for row in output if row["event"] == ASSIGN}
    exits = [0] * len(stops)
    boardings = [0] * len(stops)
    for row in output:
        if row["event"] == ASSIGN:
            continue
        time_s = float(row["time_s"])
        found: list[int] = []
        for index, stop in enumerate(stops):
            if (stop["elevator_id"], stop["floor"]) != (row["elevator_id"], row["floor"]):
                continue
            opened = float(stop["doors_open_s"])
            if row["event"] == DROPOFF and time_s == opened:
                found.append(index)
            if row["event"] == PICKUP and opened <= time_s <= float(stop["closing_start_s"]):
                assert time_s == max(opened, assigned_at[row["request_id"]]), row
                found.append(index)
        assert len(found) == 1, f"{row}: {len(found)} stops fit"
        if row["event"] == DROPOFF:
            exits[found[0]] += 1
        else:
            boardings[found[0]] += 1
    for index, stop in enumerate(stops):
        assert (int(stop["exits"]), int(stop["boardings"])) == (exits[index], boardings[index]), stop
        times = [
            float(stop[key]) for key in ("arrive_s", "doors_open_s", "closing_start_s", "doors_closed_s")
        ]
        assert times == sorted(times), stop
    facts.stops = len(stops)


def _check_p4(
    recording: dict[str, Any],
    stop_rows: list[dict[str, str]],
    config: SimConfig,
    requests: list[Request],
    weight_kg: float,
    facts: RunFacts,
) -> None:
    """Checks the rules of P4 on recording.json (BUILD_SPEC section 11). facts: gets the counts.

    recording: the parsed file. stop_rows: the rows of stops.csv, in the same order as its stops.
    config, requests, weight_kg: the run's input; the boarding draws are made again here from the seed.
    """
    rng = random.Random(config.seed)
    draw_of = {request.request_id: rng.gauss(0.0, 1.0) for request in requests}
    models = {elevator.id: elevator for elevator in config.building.elevators}
    passengers: list[dict[str, Any]] = recording["passengers"]
    stops: list[dict[str, Any]] = recording["stops"]
    assert len(stops) == len(stop_rows)
    left_total = 0
    for index, stop in enumerate(stops):
        model = models[stop["elevator"]]
        mine = [p for p in passengers if p["elevator"] == model.id]
        through = [p for p in mine if p["dst"] == stop["floor"] and p["dropoff_s"] == stop["open_s"]]
        got_in = [
            p
            for p in mine
            if p["src"] == stop["floor"] and _between(stop["open_s"], p["pickup_s"], stop["closing_s"])
        ]
        assert (stop["off"], stop["on"]) == (len(through), len(got_in)), stop
        # the stop's length: door open + each passenger's own time + door close
        own_s = 0.0
        for p in through + got_in:
            own_s += max(
                model.boarding_min_s, model.boarding_mean_s + model.boarding_std_s * draw_of[p["first_id"]]
            )
        assert stop["closing_s"] == _about(stop["open_s"] + own_s), stop
        assert stop["closed_s"] == _about(stop["closing_s"] + model.door_close_s), stop
        arrive_s = float(stop_rows[index]["arrive_s"])  # printed with 2 decimals, so within 0.01 s
        assert abs(stop["open_s"] - model.door_open_s - arrive_s) <= 0.0101, stop
        # persons and load inside the limits at the departure
        riders = [p for p in mine if _inside_at(p, stop["closed_s"])]
        assert len(riders) <= model.max_persons, stop
        assert len(riders) * weight_kg <= model.max_weight_kg + 1e-9, stop
        # nobody is left behind unless the next in line did not fit
        if stop["left"] > 0:
            room = min(model.max_persons, int((model.max_weight_kg + 1e-9) // weight_kg))
            assert len([p for p in mine if _inside_at(p, stop["closing_s"])]) == room, stop
        left_total += stop["left"]
        # a stop serves somebody; the one exception is a request that came while its doors were opening
        if stop["off"] + stop["on"] + stop["left"] == 0:
            facts.empty_stops += 1
            late = [p for p in mine if arrive_s - 0.0101 <= p["t_req"] <= stop["open_s"]]
            assert len(late) > 0, f"a stop for nobody: {stop}"
    left = [p for p in passengers if p["left_s"] is not None]
    assert left_total == len(left)
    facts.left_behind = len(left)
    for p in left:  # released when that elevator really left the floor
        assert any(
            stop["elevator"] == p["elevator"]
            and stop["floor"] == p["src"]
            and stop["closed_s"] == p["left_s"]
            for stop in stops
        ), p
        assert (p["pickup_s"], p["dropoff_s"]) == (None, None), p
    for model in config.building.elevators:
        own_stops = [stop for stop in stops if stop["elevator"] == model.id]
        for index in range(1, len(own_stops)):
            if own_stops[index]["open_s"] == _about(own_stops[index - 1]["closed_s"] + model.door_open_s):
                facts.reopenings += 1
        _check_sides(model, own_stops, [p for p in passengers if p["elevator"] == model.id])
        _check_flights(model, recording["tracks"][model.id], passengers, recording["end_time_s"], facts)


def _check_sides(model: ElevatorModel, stops: list[dict[str, Any]], mine: list[dict[str, Any]]) -> None:
    """Checks that after each PICKUP the elevator's next stop at another floor is on the passenger's side.

    model: the elevator. stops: its stops, in time order. mine: the passengers assigned to it.
    """
    for p in mine:
        if p["pickup_s"] is None:
            continue
        later = [stop for stop in stops if stop["open_s"] > p["pickup_s"] and stop["floor"] != p["src"]]
        assert len(later) > 0, f"{model.id}: no stop after the PICKUP of {p['id']}"
        up = p["dst"] > p["src"]
        assert (later[0]["floor"] > p["src"]) == up, f"{model.id} went the wrong way with {p['id']}"


def _check_flights(
    model: ElevatorModel,
    track: list[dict[str, Any]],
    passengers: list[dict[str, Any]],
    end_time_s: float,
    facts: RunFacts,
) -> None:
    """Checks one elevator's track: no gap from 0 to the end, and every flight takes its travel time.

    model: the elevator. track: its pieces in recording.json. passengers: all of them. end_time_s: the
    end of the run. facts: gets the count of flights that changed their stop on the way.
    A flight from rest to rest takes at least the formula's time for its distance, and exactly that
    time when nothing was assigned to this elevator on the way.
    """
    clock = 0.0
    for piece in track:
        assert piece["t0"] == clock and piece["t1"] > piece["t0"], (
            f"{model.id}: gap or empty piece at {piece}"
        )
        clock = piece["t1"]
    assert clock == end_time_s or (len(track) == 0 and end_time_s == 0.0), model.id
    index = 0
    while index < len(track):
        if track[index]["kind"] != "move":
            index += 1
            continue
        first = track[index]
        while index + 1 < len(track) and track[index + 1]["kind"] == "move":
            index += 1
            facts.retargets += 1
        last = track[index]
        index += 1
        assert first["v0"] == 0.0 and first["x0"] == int(first["x0"]), f"{model.id}: a flight not from rest"
        needed = travel_time_s(abs(last["target"] - first["x0"]), model.v_max, model.accel)
        took = last["t1"] - first["t0"]
        assert took >= needed - 1e-9, f"{model.id}: a flight faster than the formula: {first}"
        assigned_on_the_way = [
            p for p in passengers if p["elevator"] == model.id and first["t0"] < p["t_req"] < last["t1"]
        ]
        if len(assigned_on_the_way) == 0:
            assert first is last and took == _about(needed), f"{model.id}: {first}"
        assert index < len(track) and track[index]["floor"] == last["target"], (
            f"{model.id}: no stop after {last}"
        )


def _between(low: float, value: float | None, high: float) -> bool:
    """Checks low <= value <= high; a missing value is never between. All three in seconds."""
    return value is not None and low <= value <= high


def _inside_at(p: dict[str, Any], time_s: float) -> bool:
    """Checks whether a passenger of recording.json rides at a time: picked up by then, not dropped yet."""
    if p["pickup_s"] is None or p["pickup_s"] > time_s:
        return False
    return p["dropoff_s"] is None or p["dropoff_s"] > time_s


def _about(seconds: float) -> object:
    """Returns a matcher for a time that was added up in another order. seconds: the expected time."""
    return pytest.approx(seconds, abs=1e-6)
