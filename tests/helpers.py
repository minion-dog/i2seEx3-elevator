"""Shared helpers of the tests: allocators that follow a script, random buildings, the contract's example.

The scripted allocators implement the engine's Allocator protocol inside the test process, with no wire
and no rules of their own, so a test decides every answer. Each one keeps a log of every call it got.
The random maker is seeded: the same seed always gives the same building and the same request list.

Not a test file and not run on its own. Used by tests/test_engine.py and tests/test_recording.py.
"""

import csv
import json
import math
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sim import contract_io
from sim.model import ASSIGN, DROPOFF, PICKUP, ElevatorModel, Request, SimConfig, StateReport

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
        """Takes the service message. elevator_id: which elevator. time_s: when, seconds. in_service: on or off."""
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
        """Returns one fitting elevator's id. Raises RuntimeError when no elevator fits. request: the request."""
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
    that stops only at some floors; False gives none. n_requests: how many requests. mean_gap_s: the mean time between two
    requests, seconds. boarding_std_s: the std of every boarding time, seconds.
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
