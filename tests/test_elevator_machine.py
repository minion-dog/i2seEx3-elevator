"""Tests for sim/elevator_machine.py: the rules of one elevator (BUILD_SPEC section 4, PLAN 6.1 to 6.3).

Every test drives one machine by hand, the way the engine will: the earliest item first, and at the same
instant the elevator's own event before a request (BUILD_SPEC section 5).
The elevator is E1 of contract/example.config.json unless a test says otherwise:
door open 2.0 s, door close 2.5 s, boarding 1.2 s (mean), top speed 0.8, acceleration 0.3.
Each expected time is derived in a comment from these numbers and the travel formula of ride_s().

Run: python -m pytest tests/test_elevator_machine.py
"""

import ast
import dataclasses
import math
import random
from collections.abc import Callable
from pathlib import Path

import pytest

from sim import contract_io
from sim.elevator_machine import (
    BOARDED,
    CLOSING,
    EXITED,
    IDLE,
    MOVE,
    MOVING,
    OPEN,
    OPENING,
    ElevatorMachine,
    MachineError,
    MachineEvent,
    PlayOverrun,
    Segment,
    StopRecord,
    comes_before,
    first_in_order,
    max_play_events,
    planned_stops,
    play_to_end,
)
from sim.model import DROPOFF, PICKUP, ElevatorModel, Trip
from sim.motion import BRAKE_SLACK, EPS

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_PATH = REPO_ROOT / "contract" / "example.config.json"
MACHINE_PATH = REPO_ROOT / "sim" / "elevator_machine.py"
OPEN_S = 2.0  # E1: seconds for the doors to open
CLOSE_S = 2.5  # E1: seconds for the doors to close
BOARD_S = 1.2  # E1: mean seconds for one passenger to get in or out
BOARD_STD_S = 0.3  # E1: spread of that time, seconds per unit of a passenger's draw
BOARD_MIN_S = 0.3  # E1: the shortest boarding time, seconds
V = 0.8  # E1: top speed, floors per second
A = 0.3  # E1: acceleration and braking, floors per second squared
RAMP_S = V / A  # 2.6667 s from rest to top speed, and the same to brake
RAMP_FLOORS = V * V / (2.0 * A)  # 1.0667 floors covered while speeding up, and the same while braking
WEIGHT_KG = 80.0  # one passenger, kilograms
CLOSE = 1e-9  # two times this close, in seconds, are the same result of one derivation
MAX_STEPS = 100000  # the test driver gives up after this many calls instead of hanging
QUEUE_LIMIT = 32  # the most floors in a reported queue (BUILD_SPEC section 6)
RULE_ORDER = (
    "next_dir",
    "boardable",
    "pick_target",
    "decide",
    "assign",
    "on_event",
    "next_action",
)  # the rules of BUILD_SPEC section 4.2, in its order
RANDOM_SEEDS = (1, 2, 3, 4, 5)  # fixed, so the same busy runs happen everywhere
RANDOM_REQUESTS = 40  # requests of one busy run
RANDOM_TOP_FLOOR = 12  # the busy runs use floors 0 to this one

Check = Callable[[ElevatorMachine, float], None]  # looks at the machine after every call of the driver


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class Seen:
    """Everything one machine reported during a drive, in the order it was reported.

    events, stops, segments, released: what the machine put in its four lists.
    departures: the times, in seconds, of the events that set the departed flag.
    calls: how many times on_event was called. retries: how many passengers asked again.
    """

    events: list[MachineEvent] = dataclasses.field(default_factory=list)
    stops: list[StopRecord] = dataclasses.field(default_factory=list)
    segments: list[Segment] = dataclasses.field(default_factory=list)
    released: list[Trip] = dataclasses.field(default_factory=list)
    departures: list[float] = dataclasses.field(default_factory=list)
    calls: int = 0
    retries: int = 0

    def take(self, machine: ElevatorMachine) -> None:
        """Reads and clears the machine's four lists, as its caller must. machine: the machine driven."""
        self.events.extend(machine.events)
        self.stops.extend(machine.finished_stops)
        self.segments.extend(machine.segments)
        self.released.extend(machine.released)
        machine.events.clear()
        machine.finished_stops.clear()
        machine.segments.clear()
        machine.released.clear()

    def of_kind(self, kind: str) -> list[tuple[str, float]]:
        """Returns (first id, time in seconds) of every event of one kind, in order. kind: the event word."""
        return [(event.trip.first_id, event.time_s) for event in self.events if event.kind == kind]

    def kinds(self) -> list[tuple[str, str]]:
        """Returns (kind, first id) of every event, in the order reported."""
        return [(event.kind, event.trip.first_id) for event in self.events]

    def floors(self) -> list[int]:
        """Returns the floor of every finished stop, in order."""
        return [stop.floor for stop in self.stops]


def example_elevator(**changes: object) -> ElevatorModel:
    """Returns E1 of the contract's example, with some fields replaced.

    changes: fields of ElevatorModel to replace, for example max_persons=2.
    """
    model = contract_io.load_config(EXAMPLE_PATH).building.elevators[0]
    return dataclasses.replace(model, **changes)  # type: ignore[arg-type]


def fresh(use_draws: bool = True, weight_kg: float = WEIGHT_KG, **changes: object) -> ElevatorMachine:
    """Returns a new machine for E1, idle at its first floor.

    use_draws: True as in the engine. weight_kg: one passenger, kilograms. changes: see example_elevator.
    """
    return ElevatorMachine(example_elevator(**changes), weight_kg, use_draws)


def ask(number: int, time_s: float, src: int, dst: int, draw: float = 0.0) -> Trip:
    """Returns one passenger named R<number>.

    number: the arrival order. time_s: the request time, seconds. src, dst: floors.
    draw: the passenger's standard-normal draw; 0 gives the mean boarding time.
    """
    return Trip(number, f"R{number}", f"R{number}", time_s, time_s, src, dst, draw=draw)


def ride_s(floors: float) -> float:
    """Returns E1's travel time from rest to rest, by the closed formula, written here on its own.

    floors: the distance, 0 or more.
    Long flight: speed up, cruise, brake = 2 * 2.6667 + (floors - 2 * 1.0667) / 0.8 seconds.
    Short flight (under 2.1333 floors): no cruise = 2 * sqrt(floors / 0.3) seconds.
    """
    if floors >= 2.0 * RAMP_FLOORS:
        return 2.0 * RAMP_S + (floors - 2.0 * RAMP_FLOORS) / V
    return 2.0 * math.sqrt(floors / A)


def drive(
    machine: ElevatorMachine,
    asks: list[Trip],
    seen: Seen | None = None,
    until: float = math.inf,
    retry: bool = False,
    check: Check | None = None,
) -> Seen:
    """Runs one machine the way the engine does and returns what it reported.

    machine: the machine. asks: the requests still to come, in time order; handled ones are removed.
    seen: add to this record instead of a new one. until: handle nothing after this time, seconds.
    retry: True makes a released passenger ask the same machine again at once, as "<first id>~<attempt>".
    check: called after every call with the machine and the time.
    The elevator's own event comes first when it is not later than the request by more than EPS.
    """
    if seen is None:
        seen = Seen()
    while True:
        t_ask = math.inf
        if len(asks) > 0:
            t_ask = asks[0].t_req
        t_own = machine.next_time
        if t_ask == math.inf and t_own == math.inf:
            break
        if min(t_ask, t_own) > until:
            break
        assert seen.calls < MAX_STEPS, "the drive does not end"
        now = t_own
        if t_own <= t_ask + EPS:
            machine.on_event(t_own)
            seen.calls += 1
            if machine.departed:
                seen.departures.append(t_own)
            if retry:
                _ask_again(list(machine.released), asks, seen, t_own)
        else:
            now = t_ask
            machine.assign(asks.pop(0), t_ask)
        seen.take(machine)
        if check is not None:
            check(machine, now)
    return seen


def _ask_again(released: list[Trip], asks: list[Trip], seen: Seen, t: float) -> None:
    """Turns released passengers into new requests at time t, after the requests of that instant.

    released: the passengers the machine released, in order. asks: the requests still to come.
    seen: counts the retries. t: now, seconds.
    """
    place = 0
    while place < len(asks) and asks[place].t_req <= t + EPS:
        place += 1
    for p in released:
        seen.retries += 1
        p.attempt += 1
        p.request_id = f"{p.first_id}~{p.attempt}"
        p.t_req = t
        p.number = 1000 + seen.retries
        asks.insert(place, p)
        place += 1


def assert_stop(
    stop: StopRecord,
    floor: int,
    arrive_s: float,
    doors_open_s: float,
    closing_start_s: float,
    doors_closed_s: float,
    exits: int,
    boardings: int,
    left_behind: int,
) -> None:
    """Checks every field of one stop record. stop: the record; the rest: the expected fields (times in s)."""
    assert stop.floor == floor
    assert stop.arrive_s == pytest.approx(arrive_s, abs=CLOSE)
    assert stop.doors_open_s == pytest.approx(doors_open_s, abs=CLOSE)
    assert stop.closing_start_s == pytest.approx(closing_start_s, abs=CLOSE)
    assert stop.doors_closed_s == pytest.approx(doors_closed_s, abs=CLOSE)
    assert (stop.exits, stop.boardings, stop.left_behind) == (exits, boardings, left_behind)


def assert_track(seen: Seen) -> None:
    """Checks that the track pieces follow each other from time 0: no gap, no overlap, no empty piece.

    seen: what one machine reported.
    """
    previous_end = 0.0
    for segment in seen.segments:
        assert segment.t0 == previous_end and segment.t1 > segment.t0, segment
        previous_end = segment.t1


def near(seconds: float) -> object:
    """Returns a value that equals any time within CLOSE of the given one. seconds: the expected time."""
    return pytest.approx(seconds, abs=CLOSE)


def sweep_asks(mirror: bool = False) -> list[Trip]:
    """Returns six passengers who all ask while the doors first open at the start floor (times 1.0 to 2.4).

    mirror: False: the elevator starts at floor 0 and goes up first. True: every floor f becomes 9 - f,
    so the same story runs from floor 9 downward.
    """
    plan = ((1.0, 0, 6), (2.0, 4, 8), (2.1, 9, 3), (2.2, 7, 2), (2.3, 2, 0), (2.4, 1, 5))
    asks: list[Trip] = []
    for index, (time_s, src, dst) in enumerate(plan):
        if mirror:
            src = 9 - src
            dst = 9 - dst
        asks.append(ask(index + 1, time_s, src, dst))
    return asks


# ---------------------------------------------------------------------------
# TESTS: one passenger, the contract's example
# ---------------------------------------------------------------------------


def test_tc_pol_1_the_contract_example_comes_out_exactly() -> None:
    """TC-POL-1: R1 at 3.10 from floor 0 to 7 on E1: pickup 5.10, drop-off 22.2167, two stops."""
    machine = fresh()
    r1 = ask(1, 3.10, 0, 7)
    seen = drive(machine, [r1])
    pickup = 3.10 + OPEN_S  # the doors are fully open 2.0 s after the request: 5.10
    boarded = pickup + BOARD_S  # 6.30
    left_at = boarded + CLOSE_S  # 8.80
    arrive = left_at + ride_s(7)  # 7 floors: 5.3333 + (7 - 2.1333) / 0.8 = 11.4167 s, so 20.2167
    dropoff = arrive + OPEN_S  # 22.2167, which prints as 22.22
    exited = dropoff + BOARD_S  # 23.4167
    closed = exited + CLOSE_S  # 25.9167
    assert pickup == pytest.approx(5.10, abs=CLOSE)
    assert dropoff == pytest.approx(22.0 + 13.0 / 60.0, abs=CLOSE)
    assert f"{r1.dropoff_s:.2f}" == "22.22"
    assert seen.kinds() == [(PICKUP, "R1"), (BOARDED, "R1"), (DROPOFF, "R1"), (EXITED, "R1")]
    assert [event.time_s for event in seen.events] == [
        near(pickup),
        near(boarded),
        near(dropoff),
        near(exited),
    ]
    assert (r1.pickup_s, r1.boarded_s, r1.dropoff_s, r1.exited_s) == (
        near(pickup),
        near(boarded),
        near(dropoff),
        near(exited),
    )
    assert r1.arrival_s == near(pickup)
    assert r1.left_s is None
    assert len(seen.stops) == 2
    assert_stop(seen.stops[0], 0, 3.10, pickup, boarded, left_at, 0, 1, 0)
    assert_stop(seen.stops[1], 7, arrive, dropoff, exited, closed, 1, 0, 0)
    assert seen.departures == [near(left_at), near(closed)]
    assert seen.released == []
    assert (machine.phase, machine.floor, machine.dir, machine.next_time) == (IDLE, 7, 0, math.inf)
    assert machine.riders == [] and machine.waiting == [] and machine.left == []


def test_tc_pol_2_a_new_machine_is_idle_at_its_first_floor() -> None:
    """TC-POL-2: with nothing assigned the elevator stays where it is, doors closed, with no event."""
    machine = fresh(initial_floor=4)
    assert (machine.phase, machine.floor, machine.dir, machine.next_time) == (IDLE, 4, 0, math.inf)
    assert machine.riders == [] and machine.waiting == [] and machine.left == []
    assert machine.events == [] and machine.finished_stops == [] and machine.segments == []
    assert machine.released == [] and machine.departed is False
    assert machine.leg is None
    assert machine.next_dir(0.0) == 0
    with pytest.raises(MachineError, match="E1"):
        machine.on_event(1.0)


def test_tc_pol_3_a_request_from_another_floor_starts_a_leg_at_once() -> None:
    """TC-POL-3: from idle the elevator starts toward its assignment at the request time; no departure."""
    machine = fresh()
    r1 = ask(1, 2.0, 5, 3)
    machine.assign(r1, 2.0)
    assert machine.phase == MOVING and machine.dir == 1
    assert machine.leg is not None and machine.leg.target == 5 and machine.leg.t0 == 2.0
    assert machine.next_time == near(2.0 + ride_s(5))  # 5 floors: 5.3333 + 2.8667 / 0.8 = 8.9167 s
    assert machine.departed is False
    seen = drive(machine, [])
    arrive = 2.0 + ride_s(5)  # 10.9167
    assert r1.pickup_s == near(arrive + OPEN_S)  # 12.9167: the doors open 2.0 s after the arrival
    leave = arrive + OPEN_S + BOARD_S + CLOSE_S  # 16.6167
    assert r1.dropoff_s == near(leave + ride_s(2) + OPEN_S)  # 2 floors: 2 * sqrt(2 / 0.3) = 5.1640 s
    assert seen.floors() == [5, 3]


# ---------------------------------------------------------------------------
# TESTS: the rules one by one, on a state built by hand
# ---------------------------------------------------------------------------


def test_tc_pol_4_boarding_order_is_request_time_then_number() -> None:
    """TC-POL-4: the line is ordered by the time of the current request, then by the request number."""
    early = ask(7, 1.0, 0, 5)
    late = ask(2, 2.0, 0, 5)
    twin_low = ask(3, 1.0, 0, 5)
    assert comes_before(early, late) and not comes_before(late, early)
    assert comes_before(twin_low, early) and not comes_before(early, twin_low)
    assert not comes_before(early, early)
    assert first_in_order([late, early, twin_low]) is twin_low
    assert first_in_order([late]) is late


def test_tc_pol_5_next_dir_follows_riders_then_the_sweep_then_the_other_side() -> None:
    """TC-POL-5: next_dir: riders decide; else keep the sweep while someone is ahead; else turn; else 0."""
    machine = fresh(initial_floor=5)
    machine.riders = [ask(1, 1.0, 5, 9)]
    machine.waiting = [ask(2, 1.0, 2, 0)]
    assert machine.next_dir(3.0) == 1  # a rider wants a floor above
    machine.riders = [ask(1, 1.0, 5, 1)]
    assert machine.next_dir(3.0) == -1  # a rider wants a floor below
    machine.riders = []
    machine.waiting = [ask(2, 1.0, 2, 0), ask(3, 1.0, 8, 9)]
    machine.dir = 1
    assert machine.next_dir(3.0) == 1  # going up, somebody waits above
    machine.dir = -1
    assert machine.next_dir(3.0) == -1  # going down, somebody waits below
    machine.waiting = [ask(2, 1.0, 2, 4)]
    machine.dir = 1
    assert machine.next_dir(3.0) == -1  # going up, nothing above: turn toward floor 2
    machine.waiting = [ask(2, 1.0, 5, 2)]
    assert machine.next_dir(3.0) == -1  # nothing above, a passenger here wants down
    machine.waiting = [ask(2, 1.0, 5, 8)]
    machine.dir = -1
    assert machine.next_dir(3.0) == 1  # going down, nothing below, a passenger here wants up
    machine.waiting = [ask(2, 3.5, 5, 8)]
    assert machine.next_dir(3.0) == 0  # that passenger has not asked yet, and nobody else is there
    assert machine.next_dir(3.5 - EPS / 2.0) == 1  # within EPS of the request time counts as asked


def test_tc_pol_6_from_rest_next_dir_goes_toward_the_earliest_request() -> None:
    """TC-POL-6: with no sweep direction the first passenger in boarding order decides the direction."""
    machine = fresh(initial_floor=5)
    machine.waiting = [ask(2, 2.0, 3, 0), ask(1, 1.0, 8, 9)]
    assert machine.next_dir(3.0) == 1  # the 1.0 request waits above, though it is second in the list
    machine.waiting = [ask(2, 1.0, 3, 0), ask(1, 2.0, 8, 9)]
    assert machine.next_dir(3.0) == -1
    machine.waiting = [ask(2, 1.0, 8, 9), ask(1, 1.0, 3, 0)]
    assert machine.next_dir(3.0) == -1  # the same time: the lower number is first
    machine.waiting = [ask(1, 1.0, 5, 2), ask(2, 1.5, 8, 9)]
    assert machine.next_dir(3.0) == -1  # the earliest waits right here and wants down


def test_tc_pol_7_boardable_is_the_line_of_this_floor_and_direction_in_order() -> None:
    """TC-POL-7: boardable: this floor, this direction, already asked, by request time then number."""
    machine = fresh(initial_floor=4)
    third = ask(9, 2.0, 4, 8)
    first = ask(5, 1.0, 4, 6)
    second = ask(6, 1.0, 4, 7)
    just_asked = ask(10, 3.0 + EPS / 2.0, 4, 9)
    machine.waiting = [
        third,
        ask(1, 1.0, 3, 8),
        second,
        ask(2, 1.0, 4, 0),
        just_asked,
        ask(3, 3.5, 4, 8),
        first,
    ]
    assert machine.boardable(3.0, 1) == [first, second, third, just_asked]
    assert [p.number for p in machine.boardable(3.0, -1)] == [2]
    assert machine.boardable(0.5, 1) == []
    assert len(machine.waiting) == 7  # looking at the line moves nobody


def test_tc_pol_8_pick_target_takes_the_nearest_sweep_stop_then_the_farthest_turn() -> None:
    """TC-POL-8: pick_target: the nearest sweep stop ahead; with none, the farthest other-way caller."""
    machine = fresh(initial_floor=4)
    machine.riders = [ask(1, 1.0, 0, 9)]
    machine.waiting = [ask(2, 1.0, 6, 8), ask(3, 1.0, 5, 0), ask(4, 1.0, 2, 3)]
    assert machine.pick_target(4.0, 0.0, 1) == 6  # 9 and 6 are on the up sweep; 5 wants down; 2 is behind
    machine.riders = [ask(1, 1.0, 0, 9), ask(6, 1.0, 0, 7)]
    machine.waiting = []
    assert machine.pick_target(4.0, 0.0, 1) == 7  # two riders: the nearer destination comes first
    machine.riders = []
    machine.waiting = [ask(3, 1.0, 5, 0), ask(5, 1.0, 8, 1), ask(4, 1.0, 2, 3)]
    assert machine.pick_target(4.0, 0.0, 1) == 8  # nobody on the up sweep: turn at the highest down caller
    assert machine.pick_target(4.0, 0.0, -1) == 2  # going down, the up caller at 2 is the lowest turn floor
    machine.waiting = [ask(4, 1.0, 4, 3)]
    assert machine.pick_target(4.0, 0.0, 1) is None  # the floor it stands on is not ahead
    assert machine.pick_target(4.0, 0.0, -1) is None
    machine.riders = [ask(1, 1.0, 9, 1)]
    machine.waiting = [ask(2, 1.0, 3, 0), ask(3, 1.0, 6, 9)]
    assert machine.pick_target(7.5, 0.0, -1) == 3  # mirror: 1 and 3 on the down sweep, the nearest is 3


def test_tc_pol_9_a_floor_too_close_to_brake_for_is_not_ahead() -> None:
    """TC-POL-9: ahead needs distance >= v * v / (2 * accel) - BRAKE_SLACK; the stop headed for counts."""
    machine = fresh()
    machine.waiting = [ask(1, 1.0, 3, 9), ask(2, 1.0, 12, 0)]
    need = RAMP_FLOORS  # at top speed 0.8 the elevator needs 0.64 / 0.6 = 1.0667 floors to stop
    assert machine.pick_target(3.0 - need - 0.01, V, 1) == 3  # far enough
    assert machine.pick_target(3.0 - need + BRAKE_SLACK / 2.0, V, 1) == 3  # short by less than the slack
    assert machine.pick_target(3.0 - need + 2.0 * BRAKE_SLACK, V, 1) == 12  # too close: on to the turn floor
    assert machine.pick_target(3.0 - need + 2.0 * BRAKE_SLACK, V, 1, current=3) == 3  # already braking for it
    assert machine.pick_target(2.5, 0.0, 1) == 3  # at rest every floor beyond EPS is reachable
    assert machine.pick_target(3.0 - EPS / 2.0, 0.0, 1) == 12  # closer than EPS is "here", not ahead


def test_tc_pol_10_room_is_checked_by_persons_and_by_weight() -> None:
    """TC-POL-10: has_room: fewer than max_persons inside, and one more stays inside max_weight_kg."""
    by_weight = fresh()  # E1: 13 persons, 1000 kg; at 80 kg the weight allows 12 (13 * 80 = 1040 > 1000)
    by_weight.riders = [ask(n, 1.0, 0, 5) for n in range(1, 12)]
    assert by_weight.has_room()  # the 12th: 12 * 80 = 960
    by_weight.riders.append(ask(12, 1.0, 0, 5))
    assert not by_weight.has_room()  # the 13th: 1040 kg
    by_persons = fresh(weight_kg=70.0)  # at 70 kg the weight allows 14, the persons limit 13
    by_persons.riders = [ask(n, 1.0, 0, 5) for n in range(1, 13)]
    assert by_persons.has_room()  # the 13th: 910 kg
    by_persons.riders.append(ask(13, 1.0, 0, 5))
    assert not by_persons.has_room()  # a 14th would be 980 kg, but 13 persons is the limit
    exact = fresh(weight_kg=1000.0 / 12.0)  # 12 passengers weigh 1000 kg up to rounding: EPS lets them in
    exact.riders = [ask(n, 1.0, 0, 5) for n in range(1, 12)]
    assert exact.has_room()


def test_tc_pol_11_boarding_time_uses_the_draw_only_in_the_engine() -> None:
    """TC-POL-11: boarding_time = max(min, mean + std * draw) with draws; the mean for look-ahead copies."""
    engine = fresh(use_draws=True)
    look_ahead = fresh(use_draws=False)
    assert engine.boarding_time(ask(1, 1.0, 0, 5, draw=0.0)) == BOARD_S
    assert engine.boarding_time(ask(1, 1.0, 0, 5, draw=1.0)) == near(BOARD_S + BOARD_STD_S)  # 1.5
    assert engine.boarding_time(ask(1, 1.0, 0, 5, draw=-2.0)) == near(BOARD_S - 2.0 * BOARD_STD_S)  # 0.6
    assert (
        engine.boarding_time(ask(1, 1.0, 0, 5, draw=-10.0)) == BOARD_MIN_S
    )  # 1.2 - 3.0 is below the floor of 0.3
    assert look_ahead.boarding_time(ask(1, 1.0, 0, 5, draw=1.0)) == BOARD_S
    assert look_ahead.boarding_time(ask(1, 1.0, 0, 5, draw=-10.0)) == BOARD_S


# ---------------------------------------------------------------------------
# TESTS: the order of the stops (PLAN 6.1)
# ---------------------------------------------------------------------------


def test_tc_pol_12_a_sweep_serves_its_stops_in_floor_order_and_turns_at_the_far_caller() -> None:
    """TC-POL-12: up sweep 0, 1, 4, 5, 6, 8, turn at 9, down sweep 7, 3, 2, 0; each stop at its exact time."""
    machine = fresh()
    asks = sweep_asks()
    seen = drive(machine, list(asks))
    # R1 0->6, R2 4->8, R3 9->3, R4 7->2, R5 2->0, R6 1->5. Going up from 0: callers who want up at 1 and 4,
    # riders to 5, 6 and 8. Nothing more on the up sweep: on to the highest down caller (9) and turn.
    # Going down: caller at 7, rider to 3, at 2 one leaves and one boards, rider to 0.
    plan = (
        (0, 0, 1),
        (1, 0, 1),
        (4, 0, 1),
        (5, 1, 0),
        (6, 1, 0),
        (8, 1, 0),
        (9, 0, 1),
        (7, 0, 1),
        (3, 1, 0),
        (2, 1, 1),
        (0, 1, 0),
    )  # (floor, exits, boardings) of every stop, in order
    assert seen.floors() == [floor for floor, _, _ in plan]
    arrive = 1.0  # the first stop starts when R1 asks at floor 0
    for index, (floor, exits, boardings) in enumerate(plan):
        doors_open = arrive + OPEN_S
        closing_start = doors_open + (exits + boardings) * BOARD_S  # one at a time, 1.2 s each
        closed = closing_start + CLOSE_S
        assert_stop(seen.stops[index], floor, arrive, doors_open, closing_start, closed, exits, boardings, 0)
        if index + 1 < len(plan):
            arrive = closed + ride_s(
                abs(plan[index + 1][0] - floor)
            )  # the next leg starts as the doors close
    assert [name for name, _ in seen.of_kind(PICKUP)] == ["R1", "R6", "R2", "R3", "R4", "R5"]
    assert [name for name, _ in seen.of_kind(DROPOFF)] == ["R6", "R1", "R2", "R3", "R4", "R5"]
    for p in asks:
        assert p.pickup_s is not None and p.dropoff_s is not None
        assert p.t_req <= p.pickup_s < p.dropoff_s
    assert asks[2].pickup_s == near(seen.stops[6].doors_open_s)  # R3 boards at the turn floor, 9
    assert asks[4].pickup_s == near(seen.stops[9].doors_open_s)  # R5 boards at 2 on the way down
    assert seen.released == []
    assert machine.phase == IDLE and machine.floor == 0 and machine.dir == 0


def test_tc_pol_13_going_down_is_the_mirror_image() -> None:
    """TC-POL-13: the same story with every floor f turned into 9 - f: the same times, mirrored floors."""
    up = drive(fresh(), sweep_asks())
    down = drive(fresh(initial_floor=9), sweep_asks(mirror=True))
    assert down.floors() == [9 - floor for floor in up.floors()]
    assert down.floors() == [9, 8, 5, 4, 3, 1, 0, 2, 6, 7, 9]
    assert [(e.kind, e.trip.first_id, e.time_s) for e in down.events] == [
        (e.kind, e.trip.first_id, e.time_s) for e in up.events
    ]
    assert [dataclasses.replace(stop, floor=9 - stop.floor) for stop in down.stops] == up.stops


def test_tc_pol_14_a_farther_turn_floor_asked_on_the_way_moves_the_turn() -> None:
    """TC-POL-14: heading for a down caller at 6, a down caller at 9 asks: it turns at 9, then 6, 2, 1."""
    machine = fresh()
    a = ask(1, 1.0, 6, 2)
    b = ask(2, 1.5, 9, 1)
    todo = [a, b]
    seen = drive(machine, todo, until=16.0)
    assert (machine.phase, machine.floor, machine.dir) == (OPENING, 9, 1)  # it came up to the turn floor
    drive(machine, todo, seen, until=17.0)
    assert (machine.phase, machine.riders, machine.dir) == (OPEN, [b], -1)  # boarding turns the sweep
    drive(machine, todo, seen)
    assert seen.floors() == [9, 6, 2, 1]
    assert [name for name, _ in seen.of_kind(PICKUP)] == ["R2", "R1"]
    # At 1.5 the elevator has sped up for 0.5 s: it is at 0.5 * 0.3 * 0.25 = 0.0375 floors with speed 0.15.
    # It keeps speeding up to 0.8 (2.1667 s more, 1.0292 floors), cruises 9 - 0.0375 - 1.0292 - 1.0667
    # = 6.8667 floors (8.5833 s) and brakes 2.6667 s: it arrives at 1.5 + 13.4167 = 14.9167,
    # as if it had aimed at 9 from the start.
    assert seen.stops[0].arrive_s == near(1.0 + ride_s(9))
    assert b.pickup_s == near(1.0 + ride_s(9) + OPEN_S)


def test_tc_pol_15_a_caller_for_the_other_direction_waits_for_the_pass_that_goes_their_way() -> None:
    """TC-POL-15: at floor 5 on the way up only the up caller boards; the down caller on the way back."""
    machine = fresh()
    x = ask(1, 1.0, 0, 10)
    y = ask(2, 1.5, 5, 2)
    z = ask(3, 1.6, 5, 8)
    seen = drive(machine, [x, y, z])
    assert seen.floors() == [0, 5, 8, 10, 5, 2]
    first_at_5 = seen.stops[1]
    second_at_5 = seen.stops[4]
    assert (first_at_5.exits, first_at_5.boardings, first_at_5.left_behind) == (0, 1, 0)
    assert (second_at_5.exits, second_at_5.boardings, second_at_5.left_behind) == (0, 1, 0)
    assert z.pickup_s == near(first_at_5.doors_open_s)
    assert y.pickup_s == near(second_at_5.doors_open_s)
    assert y.arrival_s == near(second_at_5.doors_open_s)  # Y never stood in the line of the first stop
    assert seen.released == []  # waiting for the other direction is not being left behind
    # The first stop at 5: leave 0 at 1.0 + 2.0 + 1.2 + 2.5 = 6.7; 5 floors take 8.9167 s; open 2.0 s later.
    assert first_at_5.doors_open_s == near(6.7 + ride_s(5) + OPEN_S)  # 17.6167


# ---------------------------------------------------------------------------
# TESTS: a request while the elevator is on its way (BUILD_SPEC 4.5)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("time_s", "src", "stops", "pickup_s"),
    [
        # E1 leaves floor 0 at 3.10 + 2.0 + 1.2 + 2.5 = 8.80 for floor 12.
        # It cruises from 8.80 + 2.6667 = 11.4667 on.
        # At 12.55 it is at 1.0667 + 0.8 * 1.0833 = 1.9333: floor 3 is 1.0667 floors away, just what it needs.
        # It brakes at once: arrives 12.55 + 2.6667 = 15.2167, doors open at 17.2167.
        (12.55, 3, [0, 3, 9, 12], 12.55 + RAMP_S + OPEN_S),
        # At 12.56 it is 0.008 floors further: too close. It goes on to 12 (arrives 8.80 + 17.6667 = 26.4667,
        # open 28.4667, R1 out 29.6667, closed 32.1667), then 9 floors down (13.9167 s): 46.0833, open 48.0833
        (12.56, 3, [0, 12, 3, 9], 8.80 + ride_s(12) + OPEN_S + BOARD_S + CLOSE_S + ride_s(9) + OPEN_S),
        # At 11.50 it is at 1.0667 + 0.8 * 0.0333 = 1.0933: floor 3 is 1.9067 away: cruise 0.84 floors,
        # 1.05 s; brake 2.6667 s: arrives 15.2167, doors open at 17.2167.
        (11.50, 3, [0, 3, 9, 12], 11.50 + 1.05 + RAMP_S + OPEN_S),
        # At 11.50 floor 2 is 0.9067 away, less than 1.0667: too close. After floor 12 (closed 32.1667) the
        # elevator comes 10 floors down (15.1667 s): 47.3333, open 49.3333.
        (11.50, 2, [0, 12, 2, 9], 8.80 + ride_s(12) + OPEN_S + BOARD_S + CLOSE_S + ride_s(10) + OPEN_S),
    ],
)
def test_tc_pol_16_a_stop_too_close_to_brake_for_is_served_on_a_later_sweep(
    time_s: float, src: int, stops: list[int], pickup_s: float
) -> None:
    """TC-POL-16: E1 on its way from 0 to 12 since 8.80: 12.55 from floor 3 gets its stop, 12.56 does not."""
    machine = fresh()
    r1 = ask(1, 3.10, 0, 12)
    r2 = ask(2, time_s, src, 9)
    todo = [r1, r2]
    seen = drive(machine, todo, until=time_s - 0.001)
    assert seen.departures == [near(8.80)]
    assert machine.leg is not None and machine.leg.target == 12
    drive(machine, todo, seen, until=time_s)
    assert machine.leg is not None
    if stops[1] == 12:
        assert machine.leg.target == 12 and machine.leg.t0 == near(
            8.80
        )  # the stop headed for stays, untouched
    else:
        assert machine.leg.target == src and machine.leg.t0 == time_s and machine.leg.v0 == near(V)
    drive(machine, todo, seen)
    assert seen.floors() == stops
    assert r2.pickup_s == near(pickup_s)
    assert f"{r2.pickup_s:.2f}" == {17.2: "17.22", 48.1: "48.08", 49.3: "49.33"}[round(pickup_s, 1)]


def test_tc_pol_17_a_request_in_the_last_instant_before_arrival_keeps_the_stop() -> None:
    """TC-POL-17: closer than EPS floors to its target the elevator still stops there (4.3 rule 4)."""
    for src, dst, floors in ((9, 12, [0, 7, 9, 12]), (3, 1, [0, 7, 3, 1])):
        machine = fresh()
        todo = [ask(1, 3.10, 0, 7)]
        seen = drive(machine, todo, until=20.0)
        assert machine.leg is not None
        arrival = machine.next_time
        t = arrival - 5e-5  # 0.5 * 0.3 * (5e-5)^2 = 3.75e-10 floors before floor 7
        x, _ = machine.leg.at(t)
        assert 0.0 < 7.0 - x < EPS
        machine.assign(ask(2, t, src, dst), t)
        assert machine.leg.target == 7 and machine.next_time == arrival
        drive(machine, todo, seen)
        assert seen.floors() == floors
        assert seen.of_kind(DROPOFF)[0] == ("R1", near(arrival + OPEN_S))


def test_tc_pol_18_a_moving_elevator_never_goes_back_to_the_floor_it_just_left() -> None:
    """TC-POL-18: a request at the instant the doors finish closing: the elevator has left (4.5)."""
    machine = fresh()
    todo = [ask(1, 1.00, 0, 5), ask(2, 1.00, 0, 5), ask(3, 1.00, 0, 5), ask(4, 9.10, 0, 5)]
    seen = drive(machine, todo)
    # Doors open at 3.00, three boardings end at 6.60, doors closed at 9.10 (in floats 9.100000000000001):
    # the same instant as R4's request, and the elevator's event comes first, so it is already moving.
    assert seen.departures[0] == near(9.10)
    assert seen.floors() == [0, 5, 0, 5]
    # 5 floors take 8.9167 s: arrive 18.0167, open 20.0167, three leave by 23.6167, closed 26.1167,
    # back down 8.9167 s: 35.0333, doors open at 37.0333.
    assert todo == [] and seen.of_kind(PICKUP)[3] == (
        "R4",
        near(9.10 + 2.0 * ride_s(5) + 2.0 * OPEN_S + 3.6 + CLOSE_S),
    )
    assert f"{seen.of_kind(PICKUP)[3][1]:.2f}" == "37.03"


def test_tc_pol_48_a_request_from_the_floor_just_left_waits_for_the_way_back() -> None:
    """TC-POL-48: R1 at 3.10 from 0 to 7, R2 at 9.85 from 0 to 12 on E1: pickup 39.33, drop-off 62.70."""
    machine = fresh()
    r1 = ask(1, 3.10, 0, 7)
    r2 = ask(2, 9.85, 0, 12)
    seen = drive(machine, [r1, r2])
    assert seen.floors() == [0, 7, 0, 12]
    # E1 left floor 0 at 8.80. It reaches 7 at 20.2167, opens 22.2167, R1 is out at 23.4167, closed 25.9167,
    # 7 floors down (11.4167 s): 37.3333, doors open at 39.3333.
    pickup = 8.80 + 2.0 * ride_s(7) + 2.0 * OPEN_S + BOARD_S + CLOSE_S
    # R2 is in at 40.5333, closed 43.0333, 12 floors up (5.3333 + 9.8667 / 0.8 = 17.6667 s): 60.70,
    # doors open at 62.70. These are the numbers of BUILD_SPEC 4.5.
    dropoff = pickup + BOARD_S + CLOSE_S + ride_s(12) + OPEN_S
    assert r2.pickup_s == near(pickup) and f"{r2.pickup_s:.2f}" == "39.33"
    assert r2.dropoff_s == near(dropoff) and f"{r2.dropoff_s:.2f}" == "62.70"


# ---------------------------------------------------------------------------
# TESTS: one stop, in order (PLAN 6.2)
# ---------------------------------------------------------------------------


def test_tc_pol_19_a_request_while_the_doors_are_open_boards_in_the_same_stop() -> None:
    """TC-POL-19: R1 at 3.10, R2 at 5.50 from the same floor: R2's PICKUP is its request time, 5.50 (4.5)."""
    machine = fresh()
    r1 = ask(1, 3.10, 0, 7)
    r2 = ask(2, 5.50, 0, 5)
    seen = drive(machine, [r1, r2], until=9.0)
    assert r2.pickup_s == 5.50  # the later of the door-open time 5.10 and the request time 5.50
    assert r2.boarded_s == near(7.50)  # R2 walks in after R1 is in at 6.30: 6.30 + 1.2
    assert seen.stops == []  # still one stop, and it is not over
    drive(machine, [], seen)
    assert_stop(seen.stops[0], 0, 3.10, 5.10, 7.50, 10.0, 0, 2, 0)
    assert seen.floors() == [0, 5, 7]


def test_tc_pol_20_a_request_while_the_doors_open_is_picked_up_when_they_are_open() -> None:
    """TC-POL-20: a request during the opening joins the line; its PICKUP is the door-open time."""
    machine = fresh()
    r1 = ask(1, 3.10, 0, 7)
    r2 = ask(2, 4.00, 0, 5)
    seen = drive(machine, [r1, r2])
    assert r1.pickup_s == near(5.10) and r2.pickup_s == near(5.10)
    assert (r1.boarded_s, r2.boarded_s) == (near(6.30), near(7.50))  # one at a time, earliest request first
    assert seen.stops[0].boardings == 2


def test_tc_pol_21_a_request_while_the_doors_close_gets_a_new_stop_at_the_same_floor() -> None:
    """TC-POL-21: R2 at 7.00 while the doors close: they finish closing, open again: PICKUP 10.80 (4.5)."""
    machine = fresh()
    r1 = ask(1, 3.10, 0, 7)
    r2 = ask(2, 7.00, 0, 5)
    todo = [r1, r2]
    seen = drive(machine, todo, until=8.5)
    assert machine.phase == CLOSING and machine.next_time == near(
        8.80
    )  # doors that started closing finish closing
    drive(machine, todo, seen, until=8.80 + CLOSE)
    assert machine.phase == OPENING and machine.departed is False  # a reopening is not a departure
    assert seen.departures == []
    drive(machine, todo, seen)
    assert r2.pickup_s == near(8.80 + OPEN_S)  # 10.80
    assert seen.floors() == [0, 0, 5, 7]
    assert_stop(seen.stops[0], 0, 3.10, 5.10, 6.30, 8.80, 0, 1, 0)
    assert_stop(seen.stops[1], 0, 8.80, 10.80, 12.0, 14.5, 0, 1, 0)  # its own record: 2.0 + 1.2 + 2.5 s
    assert seen.departures[0] == near(14.5)


def test_tc_pol_22_a_late_passenger_for_the_other_direction_does_not_board() -> None:
    """TC-POL-22: joining the line is not enough: the elevator's next leg must go the passenger's way."""
    machine = fresh(initial_floor=3)
    r1 = ask(1, 3.10, 3, 7)
    r2 = ask(2, 5.50, 3, 1)
    seen = drive(machine, [r1, r2])
    assert seen.floors() == [3, 7, 3, 1]
    assert seen.stops[0].boardings == 1 and seen.stops[0].left_behind == 0
    # Leave 3 at 8.80, 4 floors up (5.3333 + 1.8667 / 0.8 = 7.6667 s), open 2.0, R1 out 1.2, close 2.5,
    # 4 floors down, open 2.0: 8.80 + 7.6667 + 5.7 + 7.6667 + 2.0 = 31.8333.
    assert r2.pickup_s == near(8.80 + 2.0 * ride_s(4) + OPEN_S + BOARD_S + CLOSE_S + OPEN_S)


def test_tc_pol_23_riders_leave_before_anyone_boards_one_at_a_time_each_with_their_own_time() -> None:
    """TC-POL-23: at one stop: exits first in boarding order, then the line; each takes their own time."""
    machine = fresh()
    y = ask(1, 1.0, 4, 8, draw=-1.0)  # asked first, boards second: 1.2 - 0.3 = 0.9 s
    x = ask(2, 2.0, 2, 8, draw=1.0)  # asked on the way, boards first: 1.2 + 0.3 = 1.5 s
    c = ask(3, 3.0, 8, 9, draw=2.0)  # waits at 8: 1.2 + 0.6 = 1.8 s
    d = ask(4, 3.5, 8, 9, draw=0.0)  # waits at 8: 1.2 s
    seen = drive(machine, [y, x, c, d])
    assert seen.floors() == [2, 4, 8, 9]
    assert [p.first_id for p in (x, y)] == ["R2", "R1"]
    at_8 = seen.stops[2]
    t_open = at_8.doors_open_s
    assert (at_8.exits, at_8.boardings) == (2, 2)
    kinds_at_8 = [(e.kind, e.trip.first_id, e.time_s) for e in seen.events if e.time_s >= t_open - CLOSE][:8]
    assert kinds_at_8 == [
        (DROPOFF, "R2", near(t_open)),  # both drop-offs are the door-open instant, in the order they got in
        (DROPOFF, "R1", near(t_open)),
        (EXITED, "R1", near(t_open + 0.9)),  # R1 asked first, so R1 walks out first
        (EXITED, "R2", near(t_open + 0.9 + 1.5)),
        (PICKUP, "R3", near(t_open)),  # the PICKUP time is the door-open time, not the moment of walking in
        (BOARDED, "R3", near(t_open + 2.4 + 1.8)),
        (PICKUP, "R4", near(t_open)),
        (BOARDED, "R4", near(t_open + 4.2 + 1.2)),
    ]
    assert at_8.closing_start_s == near(t_open + 0.9 + 1.5 + 1.8 + 1.2)
    assert seen.stops[0].closing_start_s == near(seen.stops[0].doors_open_s + 1.5)  # X alone boards at 2
    assert seen.stops[1].closing_start_s == near(seen.stops[1].doors_open_s + 0.9)  # Y alone boards at 4


def test_tc_pol_24_a_stop_with_nobody_boarding_still_costs_the_door_times() -> None:
    """TC-POL-24: the caller at the turn floor stays out when the elevator must first go on: 4.5 s, nobody."""
    machine = fresh()
    p = ask(1, 1.0, 9, 3)
    q = ask(2, 15.5, 12, 1)  # asks while the doors open at 9 (14.9167 to 16.9167): the next leg now goes up
    seen = drive(machine, [p, q])
    assert seen.floors() == [9, 12, 9, 3, 1]
    arrive = 1.0 + ride_s(9)  # 9 floors: 5.3333 + 6.8667 / 0.8 = 13.9167 s, so 14.9167
    assert_stop(
        seen.stops[0], 9, arrive, arrive + OPEN_S, arrive + OPEN_S, arrive + OPEN_S + CLOSE_S, 0, 0, 0
    )
    assert seen.departures[0] == near(arrive + OPEN_S + CLOSE_S)  # 19.4167
    assert p.pickup_s == near(seen.stops[2].doors_open_s)  # P boards on the way down
    assert seen.released == []
    assert_track(seen)  # the doors were open for no time at all: no "open" piece of no length
    assert [segment.kind for segment in seen.segments[:4]] == [IDLE, MOVE, OPENING, CLOSING]


# ---------------------------------------------------------------------------
# TESTS: a full elevator (PLAN 6.3)
# ---------------------------------------------------------------------------


def test_tc_pol_25_twelve_fit_and_the_thirteenth_is_left_behind_by_weight() -> None:
    """TC-POL-25: 13 requests for E1, 0 to 5, at 1.00 to 1.12: opens 3.00, 12 board, R13 released at 19.90."""
    machine = fresh()
    asks = [ask(n, 1.0 + 0.01 * (n - 1), 0, 5) for n in range(1, 14)]
    seen = drive(machine, list(asks), until=25.0)
    first = seen.stops[0]
    # Doors open at 1.00 + 2.0 = 3.00. Twelve boardings of 1.2 s end at 17.40 (13 * 80 kg = 1040 > 1000).
    # The doors close by 19.90, the elevator leaves, and only then R13 is released.
    assert_stop(first, 0, 1.00, 3.00, 3.00 + 12 * BOARD_S, 3.00 + 12 * BOARD_S + CLOSE_S, 0, 12, 1)
    assert [p.first_id for p in seen.released] == ["R13"]
    assert asks[12].left_s == near(19.90) and asks[12].pickup_s is None
    assert asks[12].arrival_s == near(3.00)  # the door-open moment of the stop where R13 stood in line (D19)
    assert seen.departures == [near(19.90)]
    assert len(machine.riders) == 12 and machine.waiting == [] and machine.left == []
    assert [name for name, _ in seen.of_kind(PICKUP)] == [f"R{n}" for n in range(1, 13)]
    assert all(time_s == near(3.00) for _, time_s in seen.of_kind(PICKUP))


def test_tc_pol_26_everyone_still_in_the_line_is_left_behind_together() -> None:
    """TC-POL-26: when the next in line does not fit, the whole line of that direction is left behind."""
    machine = fresh(max_persons=2)
    asks = [ask(n, 1.0 + 0.01 * (n - 1), 0, 5) for n in range(1, 6)]
    down = ask(6, 1.05, 0, -1)
    todo = [*asks, down]
    seen = drive(machine, todo, until=8.0)
    assert_stop(seen.stops[0], 0, 1.00, 3.00, 5.40, 7.90, 0, 2, 3)
    assert [p.first_id for p in seen.released] == ["R3", "R4", "R5"]  # released in boarding order
    assert [p.left_s for p in seen.released] == [near(7.90)] * 3
    assert machine.waiting == [down]  # wants the other direction: still this elevator's passenger
    drive(machine, todo, seen)
    assert seen.floors() == [0, 5, 0, -1]
    assert down.pickup_s == near(seen.stops[2].doors_open_s)


def test_tc_pol_27_left_behind_passengers_are_released_only_at_the_real_departure() -> None:
    """TC-POL-27: the doors reopen for a late passenger: the left-behind wait for the real departure (4.3)."""
    machine = fresh(max_persons=2)
    a = ask(1, 1.00, 0, 5)
    b = ask(2, 1.01, 0, 5)
    c = ask(3, 1.02, 0, 5)
    d = ask(4, 6.00, 0, 5)  # asks while the doors close (5.40 to 7.90)
    todo = [a, b, c, d]
    seen = drive(machine, todo, until=7.90 + CLOSE)
    # Open 3.00, A in by 4.20, B in by 5.40, C does not fit, closed at 7.90. D can board here by direction,
    # so the doors open again (the elevator never checks room before it opens). Nobody is released yet.
    assert machine.phase == OPENING and machine.departed is False
    assert seen.released == [] and seen.departures == []
    assert machine.left == [c] and c.left_s is None
    assert_stop(seen.stops[0], 0, 1.00, 3.00, 5.40, 7.90, 0, 2, 1)
    drive(machine, todo, seen, until=12.40 + CLOSE)
    # Open again at 9.90: D does not fit either. Closed at 12.40: now the elevator really leaves.
    assert_stop(seen.stops[1], 0, 7.90, 9.90, 9.90, 12.40, 0, 0, 1)
    assert seen.departures == [near(12.40)]
    assert seen.released == [c, d]
    assert (c.left_s, d.left_s) == (near(12.40), near(12.40))
    assert (c.arrival_s, d.arrival_s) == (near(3.00), near(9.90))
    assert machine.left == [] and machine.phase == MOVING


def test_tc_pol_28_a_late_passenger_who_does_not_fit_is_left_behind_in_this_stop() -> None:
    """TC-POL-28: a request while the doors are open boards only if it fits (4.3 rule 1)."""
    machine = fresh(max_persons=1)
    a = ask(1, 1.00, 0, 5)
    b = ask(2, 3.50, 0, 5)
    seen = drive(machine, [a, b], until=7.0)
    assert_stop(seen.stops[0], 0, 1.00, 3.00, 4.20, 6.70, 0, 1, 1)
    assert seen.released == [b] and b.left_s == near(6.70)
    assert b.arrival_s == 3.50  # the later of the door-open time and the request time
    assert b.pickup_s is None


# ---------------------------------------------------------------------------
# TESTS: the same instant (BUILD_SPEC 4.5, tie cases)
# ---------------------------------------------------------------------------


def test_tc_pol_29_a_request_at_the_instant_the_last_boarding_ends_gets_a_new_opening() -> None:
    """TC-POL-29: the third boarding ends at 6.6000000000000005, R4 asks at 6.60: the doors close first."""
    machine = fresh()
    todo = [ask(1, 1.00, 0, 5), ask(2, 1.00, 0, 5), ask(3, 1.00, 0, 5), ask(4, 6.60, 0, 5)]
    seen = drive(machine, todo)
    # Closing 6.60 to 9.10, reopening 9.10 to 11.10.
    assert seen.of_kind(PICKUP)[3] == ("R4", near(11.10))
    assert seen.floors() == [0, 0, 5]
    assert seen.stops[0].boardings == 3 and seen.stops[1].boardings == 1


def test_tc_pol_30_a_request_just_after_the_last_boarding_ends_gets_a_new_opening() -> None:
    """TC-POL-30: four boarders from 3.10 end at 9.899999999999999, R5 asks at 9.90: pickup 14.40."""
    machine = fresh()
    todo = [ask(n, 3.10, 0, 5) for n in range(1, 5)]
    todo.append(ask(5, 9.90, 0, 5))
    seen = drive(machine, todo)
    # Open 5.10, four boardings end at 9.90, closing to 12.40, reopening to 14.40.
    assert seen.of_kind(PICKUP)[4] == ("R5", near(14.40))
    assert seen.stops[0].boardings == 4 and seen.stops[1].boardings == 1


# ---------------------------------------------------------------------------
# TESTS: the state report (BUILD_SPEC section 6)
# ---------------------------------------------------------------------------


def test_tc_pol_31_a_standing_elevator_reports_its_floor() -> None:
    """TC-POL-31: reported_floor while idle, opening, open and closing is the floor it stands at."""
    machine = fresh()
    assert machine.reported_floor(0.0) == 0
    todo = [ask(1, 3.10, 0, 7)]
    for until, phase in ((4.0, OPENING), (5.5, OPEN), (7.0, CLOSING)):
        drive(machine, todo, until=until)
        assert machine.phase == phase and machine.reported_floor(until) == 0
    drive(machine, todo)
    assert machine.reported_floor(100.0) == 7


def test_tc_pol_32_a_moving_elevator_reports_the_last_floor_passed_and_never_its_target() -> None:
    """TC-POL-32: moving up: min(floor(x + EPS), target - 1); floor == queue[0] always means "at a stop"."""
    machine = fresh()
    todo = [ask(1, 3.10, 0, 7)]
    drive(machine, todo, until=9.0)
    assert machine.phase == MOVING and machine.leg is not None
    arrival = machine.next_time  # 20.2167
    assert machine.reported_floor(8.80) == 0
    assert machine.reported_floor(9.80) == 0  # 1 s of speeding up: 0.15 floors
    assert machine.reported_floor(13.0) == 2  # cruising: 1.0667 + 0.8 * (13.0 - 11.4667) = 2.2933
    cross_3 = 8.80 + RAMP_S + (3.0 - RAMP_FLOORS) / V  # the instant it passes floor 3 at full speed: 13.8833
    assert machine.reported_floor(cross_3 - 0.001) == 2
    assert machine.reported_floor(cross_3 + 0.001) == 3
    assert machine.reported_floor(arrival - 0.5) == 6  # braking, 0.0375 floors before 7
    x, _ = machine.leg.at(arrival - 5e-5)
    assert math.floor(x + EPS) == 7  # the plain formula would already say 7 here
    assert machine.reported_floor(arrival - 5e-5) == 6
    assert machine.reported_floor(arrival - 1e-12) == 6
    drive(machine, todo, until=arrival)
    assert machine.phase == OPENING and machine.reported_floor(arrival) == 7


def test_tc_pol_33_a_moving_elevator_going_down_reports_the_mirror() -> None:
    """TC-POL-33: moving down: max(ceil(x - EPS), target + 1)."""
    machine = fresh(initial_floor=7)
    todo = [ask(1, 3.10, 7, 0)]
    drive(machine, todo, until=9.0)
    assert machine.leg is not None and machine.leg.dir == -1
    arrival = machine.next_time
    assert machine.reported_floor(9.80) == 7
    assert machine.reported_floor(13.0) == 5  # 7 - 2.2933 = 4.7067: the last floor passed is 5
    assert machine.reported_floor(arrival - 5e-5) == 1
    one_floor = fresh(initial_floor=3)
    one_floor.assign(ask(1, 1.0, 2, 9), 1.0)
    assert one_floor.reported_floor(1.0) == 3 and one_floor.reported_floor(one_floor.next_time - 1e-6) == 3


def test_tc_pol_34_planned_stops_is_the_queue_of_a_state_report() -> None:
    """TC-POL-34: idle: empty. At a stop: its floor first, until the next leg starts. Moving: the target."""
    machine = fresh()
    assert planned_stops(machine, QUEUE_LIMIT) == []
    todo = [ask(1, 3.10, 0, 7), ask(2, 7.00, 0, 5)]
    seen = Seen()
    expected: tuple[tuple[float, str, list[int]], ...] = (
        (3.0, IDLE, []),
        (4.0, OPENING, [0, 7]),
        (5.5, OPEN, [0, 7]),
        (6.9, CLOSING, [0, 7]),
        (7.0, CLOSING, [0, 5, 7]),  # R2 asked: the doors will reopen at 0; the repeat is merged with the head
        (9.0, OPENING, [0, 5, 7]),  # the second stop at floor 0
        (11.0, OPEN, [0, 5, 7]),
        (14.0, CLOSING, [0, 5, 7]),
        (15.0, MOVING, [5, 7]),
    )
    for until, phase, queue in expected:
        drive(machine, todo, seen, until=until)
        assert machine.phase == phase, until
        assert planned_stops(machine, QUEUE_LIMIT) == queue, until
    drive(machine, todo, seen)
    assert planned_stops(machine, QUEUE_LIMIT) == []


def test_tc_pol_35_planned_stops_merges_only_repeats_in_a_row_and_keeps_to_the_limit() -> None:
    """TC-POL-35: the planned stops of the sweep story, cut at the limit; a floor may come back later."""
    machine = fresh()
    todo = sweep_asks()
    drive(machine, todo, until=2.5)
    assert planned_stops(machine, QUEUE_LIMIT) == [0, 1, 4, 5, 6, 8, 9, 7, 3, 2, 0]
    assert planned_stops(machine, 3) == [0, 1, 4]
    assert planned_stops(machine, 1) == [0]


def test_tc_pol_36_planned_stops_does_not_touch_the_machine_or_its_passengers() -> None:
    """TC-POL-36: looking ahead runs a copy: the machine, its lists and its trips stay as they were."""
    machine = fresh()
    asks = sweep_asks()
    todo = list(asks)
    seen = drive(machine, todo, until=3.5)
    assert machine.phase == OPEN  # R1 is walking in: the stop record is being written
    stop_now = dataclasses.replace(machine.stop)
    trips_now = [dataclasses.replace(p) for p in asks]
    assert planned_stops(machine, QUEUE_LIMIT)[0] == 0
    assert machine.stop == stop_now and machine.finished_stops == []
    assert asks == trips_now  # R1 is a rider already: the copy must not write its drop-off into the real trip
    drive(machine, todo, seen, until=12.0)
    before = (machine.phase, machine.floor, machine.dir, machine.next_time, machine.leg, machine.t_doors)
    riders = list(machine.riders)
    waiting = list(machine.waiting)
    trips = [dataclasses.replace(p) for p in asks]
    planned_stops(machine, QUEUE_LIMIT)
    planned_stops(machine, QUEUE_LIMIT)
    assert (
        machine.phase,
        machine.floor,
        machine.dir,
        machine.next_time,
        machine.leg,
        machine.t_doors,
    ) == before
    assert all(now is then for now, then in zip(machine.riders, riders, strict=True))
    assert all(now is then for now, then in zip(machine.waiting, waiting, strict=True))
    assert asks == trips
    assert machine.events == [] and machine.finished_stops == [] and machine.segments == []
    drive(machine, todo, seen)
    assert seen.floors() == [0, 1, 4, 5, 6, 8, 9, 7, 3, 2, 0]


# ---------------------------------------------------------------------------
# TESTS: look-ahead copies and the event guard (BUILD_SPEC 4.3)
# ---------------------------------------------------------------------------


def test_tc_pol_37_a_look_ahead_copy_has_its_own_trips_and_mean_boarding_times() -> None:
    """TC-POL-37: copy_for_look_ahead: fresh trips, use_draws off; playing it leaves the machine alone."""
    machine = fresh()
    r1 = ask(1, 3.10, 0, 7, draw=2.0)  # really boards in 1.2 + 0.6 = 1.8 s
    drive(machine, [r1], until=4.0)
    copy = machine.copy_for_look_ahead()
    assert copy.use_draws is False and machine.use_draws is True
    assert (copy.phase, copy.floor, copy.dir, copy.next_time) == (OPENING, 0, 1, near(5.10))
    assert copy.waiting == [r1] and copy.waiting[0] is not r1
    events = play_to_end(copy)
    assert (
        events == 7
    )  # two stops, each: doors open, one passenger through, doors closed; and one arrival between
    twin_r1 = copy.events[0].trip
    assert twin_r1.pickup_s == near(5.10)
    assert twin_r1.dropoff_s == near(5.10 + BOARD_S + CLOSE_S + ride_s(7) + OPEN_S)  # the mean: 22.2167
    assert [stop.floor for stop in copy.finished_stops] == [0, 7]
    assert (machine.phase, machine.next_time) == (OPENING, near(5.10))
    assert r1.pickup_s is None and r1.dropoff_s is None
    drive(machine, [])
    assert r1.dropoff_s == near(5.10 + 1.8 + CLOSE_S + ride_s(7) + OPEN_S)  # the real run: 0.6 s later


def test_tc_pol_38_at_mean_times_a_copy_made_at_any_moment_plays_the_real_future() -> None:
    """TC-POL-38: with every draw 0, a look-ahead copy gives every open trip its real pickup and drop-off."""
    final = sweep_asks()
    drive(fresh(), list(final))
    for until in (2.5, 3.0, 5.0, 12.0, 20.0, 33.3, 47.0, 60.0, 75.0, 90.0):
        machine = fresh()
        todo = sweep_asks()
        drive(machine, todo, until=until)
        copy = machine.copy_for_look_ahead()
        play_to_end(copy)
        assert copy.phase == IDLE
        seen_ids: list[str] = []
        for event in copy.events:
            real = final[event.trip.number - 1]
            if event.kind == PICKUP:
                assert event.time_s == real.pickup_s, (until, event.trip.first_id)
            if event.kind == DROPOFF:
                assert event.time_s == real.dropoff_s, (until, event.trip.first_id)
                seen_ids.append(event.trip.first_id)
        still_open = [p.first_id for p in final if p.dropoff_s is not None and p.dropoff_s > until]
        assert sorted(seen_ids) == sorted(still_open), until


def test_tc_pol_39_the_event_guard_raises_a_clear_error_instead_of_hanging() -> None:
    """TC-POL-39: a machine that never runs out of events is stopped after 8 * trips + 64 events."""

    class Restless(ElevatorMachine):
        """A broken machine: every event plans another one."""

        def on_event(self, t: float) -> None:
            """Plans one more event instead of doing anything. t: now, seconds."""
            self.next_time = t + 1.0

    assert max_play_events(0) == 64
    assert max_play_events(5) == 104
    broken = Restless(example_elevator(), WEIGHT_KG, False)
    broken.waiting = [ask(1, 0.0, 0, 5), ask(2, 0.0, 0, 5)]
    broken.next_time = 0.0
    with pytest.raises(PlayOverrun, match=r"E1.*80 events"):
        play_to_end(broken)
    assert broken.next_time == 80.0  # it stopped after exactly 8 * 2 + 64 events
    assert issubclass(PlayOverrun, MachineError)


def test_tc_pol_40_a_real_plan_stays_far_inside_the_event_guard() -> None:
    """TC-POL-40: play_to_end returns the number of events; the sweep story needs 44 of its 112."""
    machine = fresh()
    todo = sweep_asks()
    drive(machine, todo, until=2.5)
    copy = machine.copy_for_look_ahead()
    # 11 stops: 10 arrivals (the first stop is already opening), 11 times doors open, 12 passengers through
    # the door (6 in, 6 out), 11 times doors closed: 44 events.
    assert play_to_end(copy) == 10 + 11 + 12 + 11
    assert max_play_events(6) == 112
    assert play_to_end(copy) == 0  # nothing left to play


# ---------------------------------------------------------------------------
# TESTS: the track for the recording (BUILD_SPEC section 10)
# ---------------------------------------------------------------------------


def test_tc_pol_41_the_segments_cover_the_whole_run_without_a_gap() -> None:
    """TC-POL-41: idle, opening, open, closing with the floor; move with x0, v0, target; all with t0, t1."""
    machine = fresh()
    seen = drive(machine, [ask(1, 3.10, 0, 7)])
    machine.close_segment(30.0)
    seen.take(machine)
    arrive = 8.80 + ride_s(7)  # 20.2167
    expected = (
        (IDLE, 0.0, 3.10, 0),
        (OPENING, 3.10, 5.10, 0),
        (OPEN, 5.10, 6.30, 0),
        (CLOSING, 6.30, 8.80, 0),
        (MOVE, 8.80, arrive, 7),
        (OPENING, arrive, arrive + 2.0, 7),
        (OPEN, arrive + 2.0, arrive + 3.2, 7),
        (CLOSING, arrive + 3.2, arrive + 5.7, 7),
        (IDLE, arrive + 5.7, 30.0, 7),
    )  # (kind, t0, t1, the floor or the target)
    assert len(seen.segments) == len(expected)
    for segment, (kind, t0, t1, floor) in zip(seen.segments, expected, strict=True):
        assert segment.kind == kind
        assert (segment.t0, segment.t1) == (near(t0), near(t1))
        if kind == MOVE:
            assert (segment.x0, segment.v0, segment.target) == (0.0, 0.0, floor)
        else:
            assert segment.floor == floor
    assert MOVE == "move" and (IDLE, OPENING, OPEN, CLOSING) == ("idle", "opening", "open", "closing")


def test_tc_pol_42_a_new_target_on_the_way_splits_the_move_segment() -> None:
    """TC-POL-42: a re-target ends one move piece and starts the next from the position and speed then."""
    machine = fresh()
    seen = drive(machine, [ask(1, 3.10, 0, 12), ask(2, 11.50, 3, 9)])
    moves = [segment for segment in seen.segments if segment.kind == MOVE]
    first = moves[0]
    second = moves[1]
    assert (first.t0, first.t1, first.x0, first.v0, first.target) == (near(8.80), 11.50, 0.0, 0.0, 12)
    # At 11.50 the elevator cruises: 1.0667 + 0.8 * (11.50 - 11.4667) = 1.0933 floors, 0.8 floors per second.
    assert (second.t0, second.t1, second.target) == (11.50, near(15.0 + 13.0 / 60.0), 3)
    assert second.x0 == near(RAMP_FLOORS + V * (11.50 - 8.80 - RAMP_S))
    assert second.v0 == near(V)
    assert_track(seen)


# ---------------------------------------------------------------------------
# TESTS: whole runs
# ---------------------------------------------------------------------------


def random_asks(seed: int) -> list[Trip]:
    """Returns the requests of one busy run: 40 passengers on floors 0 to 12, one every 4 s on average.

    seed: the seed of the run.
    """
    rng = random.Random(seed)
    asks: list[Trip] = []
    time_s = 0.0
    for number in range(1, RANDOM_REQUESTS + 1):
        time_s = round(time_s + 0.01 + rng.expovariate(0.25), 2)
        src = rng.randint(0, RANDOM_TOP_FLOOR)
        dst = rng.randint(0, RANDOM_TOP_FLOOR - 1)
        if dst >= src:
            dst += 1
        asks.append(ask(number, time_s, src, dst, draw=rng.gauss(0.0, 1.0)))
    return asks


@pytest.mark.parametrize("seed", RANDOM_SEEDS)
def test_tc_pol_43_busy_runs_with_a_small_elevator_lose_nobody_and_keep_every_rule(seed: int) -> None:
    """TC-POL-43: 40 random passengers, room for 3: all arrive; load, stops and queue keep the rules."""
    machine = fresh(max_persons=3)
    asks = random_asks(seed)

    def check(m: ElevatorMachine, t: float) -> None:
        """Checks the load and the report rule after every call. m: the machine. t: now, seconds."""
        assert len(m.riders) <= 3
        queue = planned_stops(m, QUEUE_LIMIT)
        if m.phase == IDLE:
            assert queue == []
        elif m.phase == MOVING:
            assert m.leg is not None and queue[0] == m.leg.target
            assert m.reported_floor(t) != queue[0]
            assert m.reported_floor(m.next_time - 1e-7) != queue[0]
        else:
            assert queue[0] == m.floor == m.reported_floor(t)

    seen = drive(machine, list(asks), retry=True, check=check)
    for p in asks:
        assert p.pickup_s is not None and p.dropoff_s is not None, p.first_id
        assert p.t_req <= p.pickup_s + EPS and p.pickup_s < p.dropoff_s, p.first_id
    assert sorted(name for name, _ in seen.of_kind(DROPOFF)) == sorted(p.first_id for p in asks)
    assert len(seen.of_kind(PICKUP)) == RANDOM_REQUESTS
    assert seen.calls <= max_play_events(RANDOM_REQUESTS + seen.retries)
    assert len(seen.released) == seen.retries
    assert_track(seen)
    exits = 0
    boardings = 0
    left_behind = 0
    for stop in seen.stops:
        exits += stop.exits
        boardings += stop.boardings
        left_behind += stop.left_behind
    assert (exits, boardings, left_behind) == (RANDOM_REQUESTS, RANDOM_REQUESTS, seen.retries)
    for stop in seen.stops:
        assert stop.doors_open_s == pytest.approx(stop.arrive_s + OPEN_S, abs=1e-6)
        assert stop.doors_closed_s == pytest.approx(stop.closing_start_s + CLOSE_S, abs=1e-6)
    own_time = 0.0
    for event in seen.events:
        if event.kind in (BOARDED, EXITED):
            own_time += max(BOARD_MIN_S, BOARD_S + BOARD_STD_S * event.trip.draw)
    door_time = 0.0
    for stop in seen.stops:
        door_time += stop.closing_start_s - stop.doors_open_s
    assert door_time == pytest.approx(
        own_time, abs=1e-6
    )  # the doors stay open exactly for the passengers' own times
    assert machine.phase == IDLE and machine.riders == [] and machine.waiting == [] and machine.left == []


def test_tc_pol_44_the_busy_runs_do_meet_a_full_elevator() -> None:
    """TC-POL-44: the busy runs of TC-POL-43 do use the full-elevator rule: passengers are left behind."""
    total = 0
    for seed in RANDOM_SEEDS:
        seen = drive(fresh(max_persons=3), random_asks(seed), retry=True)
        total += seen.retries
        for stop in seen.stops:
            assert stop.left_behind == 0 or stop.boardings <= 3
    assert total >= 5


def test_tc_pol_45_the_same_calls_twice_give_the_same_events() -> None:
    """TC-POL-45: determinism: two runs of the same requests report the same events, stops and track."""
    runs: list[Seen] = []
    for _ in range(2):
        runs.append(drive(fresh(max_persons=3), random_asks(3), retry=True))
    one = runs[0]
    two = runs[1]
    assert [(e.kind, e.trip.request_id, e.trip.number, e.time_s) for e in one.events] == [
        (e.kind, e.trip.request_id, e.trip.number, e.time_s) for e in two.events
    ]
    assert one.stops == two.stops
    assert one.segments == two.segments
    assert one.departures == two.departures
    assert [(p.request_id, p.left_s) for p in one.released] == [
        (p.request_id, p.left_s) for p in two.released
    ]
    assert len(one.events) == 4 * RANDOM_REQUESTS


# ---------------------------------------------------------------------------
# TESTS: the shape of the file
# ---------------------------------------------------------------------------


def test_tc_pol_46_the_rules_stand_in_the_order_of_the_spec() -> None:
    """TC-POL-46: next_dir, boardable, pick_target, decide, assign, on_event, next_action, in this order."""
    tree = ast.parse(MACHINE_PATH.read_text(encoding="utf-8"))
    names: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "ElevatorMachine":
            names = [item.name for item in node.body if isinstance(item, ast.FunctionDef)]
    assert tuple(name for name in names if name in RULE_ORDER) == RULE_ORDER


def test_tc_pol_47_the_machine_knows_nothing_of_the_engine_the_wire_or_the_class_format() -> None:
    """TC-POL-47: the rules file imports only math, copy, dataclasses, sim.model and sim.motion."""
    tree = ast.parse(MACHINE_PATH.read_text(encoding="utf-8"))
    modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
        if isinstance(node, ast.ImportFrom):
            modules.append(node.module or "")
    assert sorted(set(modules)) == ["copy", "dataclasses", "math", "sim.model", "sim.motion"]
