"""Holds the plain records of the simulator: the building as built, a request, a passenger's trip.

The field names are ours. The names of the class format live only in sim/contract_io.py (decision D4).
An elevator as built (ElevatorModel) is kept apart from an elevator's state right now (decision D7):
the state lives in sim/elevator_machine.py.

Not run on its own. Its tests: python -m pytest tests/test_contract_io.py
"""

from dataclasses import dataclass, field
from typing import Any

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

ASSIGN = "ASSIGN"  # event of an output row: the allocator chose an elevator
PICKUP = "PICKUP"  # event of an output row: the passenger got in
DROPOFF = "DROPOFF"  # event of an output row: the doors opened at the passenger's destination

# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ElevatorModel:
    """One elevator as built. It never changes during a run.

    id: its name, like "E1". floors: the floors it stops at, sorted. initial_floor: where it stands at time 0.
    max_weight_kg, max_persons: the two limits of its load. door_open_s, door_close_s: seconds per door move.
    v_max: top speed in floors per second. accel: acceleration and braking in floors per second squared.
    boarding_mean_s, boarding_std_s, boarding_min_s: one passenger's time to get in or out, in seconds.
    """

    id: str
    floors: tuple[int, ...]
    initial_floor: int
    max_weight_kg: float
    max_persons: int
    door_open_s: float
    door_close_s: float
    v_max: float
    accel: float
    boarding_mean_s: float
    boarding_std_s: float
    boarding_min_s: float

    def serves(self, floor: int) -> bool:
        """Checks whether this elevator stops at a floor. floor: the floor number."""
        return floor in self.floors


@dataclass(frozen=True)
class Building:
    """One building. name: its name. floors: every floor, sorted. lobby_floor: the main entry floor,
    or None when the config names none. elevators: its elevators, in the order of the config."""

    name: str
    floors: tuple[int, ...]
    lobby_floor: int | None
    elevators: tuple[ElevatorModel, ...]


@dataclass(frozen=True)
class SimConfig:
    """One simulation config. seed: the seed of every random draw (decision D10). building: the building.
    raw: the contract object exactly as it was read, so it can be sent to the allocator unchanged."""

    seed: int
    building: Building
    raw: dict[str, Any]


@dataclass(frozen=True)
class Request:
    """One passenger's call. request_id: unique in a run. time_s: when, in seconds.
    src: the floor the passenger waits at. dst: the floor the passenger wants."""

    request_id: str
    time_s: float
    src: int
    dst: int


@dataclass(frozen=True)
class StateReport:
    """Where one elevator is right now, as told to the allocator (BUILD_SPEC section 6).

    elevator_id: which elevator. time_s: now, in seconds. floor: its floor, or the last floor it passed.
    queue: its coming stops, the next one first; empty means idle.
    persons: passengers inside; load_kg: their weight. Both are None when a report came without them.
    """

    elevator_id: str
    time_s: float
    floor: int
    queue: tuple[int, ...]
    persons: int | None = None
    load_kg: float | None = None


@dataclass(frozen=True)
class OutputRow:
    """One row of output.csv. request_id, src, dst: the request. time_s: when the event happened, in
    seconds, not rounded. elevator_id: the elevator that serves it. event: ASSIGN, PICKUP or DROPOFF.
    floor: where it happened. number: the request's number, used only to order the rows (decision D13)."""

    request_id: str
    time_s: float
    src: int
    dst: int
    elevator_id: str
    event: str
    floor: int
    number: int


@dataclass
class Trip:
    """One passenger, from the request to the destination (BUILD_SPEC section 4.1). A mutable record.

    number: the count of requests sent to the allocator so far, from 1; it is the arrival order.
    request_id: the current id. first_id, t_first: the id and time (seconds) of the passenger's first request.
    t_req: the time of the current request, in seconds. src, dst: the floors. want: +1 up, -1 down.
    attempt: 1, or more after being left behind. draw: the passenger's standard-normal draw (decision D10).
    pickup_s, dropoff_s: the doors-open times the output rows carry. arrival_s: the doors-open moment of
    the first stop where the passenger stood in line (decision D19).
    boarded_s, exited_s: when the passenger finished getting in and getting out. left_s: when the passenger
    was released as left behind. elevator_id: the elevator assigned. None means "has not happened".
    """

    number: int
    request_id: str
    first_id: str
    t_first: float
    t_req: float
    src: int
    dst: int
    want: int = field(init=False)
    attempt: int = 1
    draw: float = 0.0
    pickup_s: float | None = None
    dropoff_s: float | None = None
    arrival_s: float | None = None
    boarded_s: float | None = None
    exited_s: float | None = None
    left_s: float | None = None
    elevator_id: str | None = None

    def __post_init__(self) -> None:
        """Sets want from the two floors, so it can never disagree with them."""
        self.want = -1
        if self.dst > self.src:
            self.want = 1
