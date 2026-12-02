"""Runs the rules of one elevator: which stop comes next, who gets in and out, who is left behind.

One ElevatorMachine holds the state of one elevator (decision D7) and moves it from event to event:
a leg ends, the doors are open, one passenger is through the door, the doors are closed.
The engine runs it with every passenger's real boarding time. The allocator runs look-ahead copies of it
with mean boarding times. The rules are BUILD_SPEC section 4 (PLAN 6.1 to 6.3); the seven rule functions
keep the names and the order of section 4.2, and allocator/core/machine.c is this file again, line for line.
This file is rules code: it keeps to the C-shaped subset of BUILD_SPEC section 1 rule 7.

What happened is reported through plain lists (events, finished_stops, segments, released) and the flag
`departed`. The caller reads them after each call and clears the lists.

Not run on its own. Its tests: python -m pytest tests/test_elevator_machine.py
"""

import copy
import math
from dataclasses import dataclass

from sim.model import DROPOFF, PICKUP, ElevatorModel, Trip
from sim.motion import BRAKE_SLACK, EPS, Leg, braking_distance

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

IDLE = "idle"  # phase: standing with closed doors and nothing to do
MOVING = "moving"  # phase: on a leg toward a stop
OPENING = "opening"  # phase: at a stop, the doors are opening
OPEN = "open"  # phase: at a stop, the doors are open and passengers go through one at a time
CLOSING = "closing"  # phase: at a stop, the doors are closing; doors that started closing finish closing
MOVE = "move"  # kind of a track segment while moving; a standing segment has its phase as its kind
BOARDED = "BOARDED"  # event: the passenger has finished getting in
EXITED = "EXITED"  # event: the passenger has finished getting out
PLAY_EVENTS_PER_TRIP = 8  # events one passenger can cause: arrive, open, pass, closed, at two stops
PLAY_EVENTS_BASE = 64  # spare events of a play, so that a short plan never trips the guard (BUILD_SPEC 4.3)

# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


class MachineError(RuntimeError):
    """A machine was asked for something its rules do not allow; the message says which elevator and what."""


class PlayOverrun(MachineError):
    """A machine that was run until nothing is left did not end within its event guard."""


@dataclass
class MachineEvent:
    """One thing that happened to a passenger. kind: PICKUP, DROPOFF, BOARDED or EXITED. trip: the passenger.
    time_s: when it happens, in seconds. This is the event's own time, not the time of the call that reported
    it: a PICKUP can lie before the call, a BOARDED or EXITED lies after it by the passenger's own time."""

    kind: str
    trip: Trip
    time_s: float


@dataclass
class StopRecord:
    """One door opening, as one row of stops.csv. floor: where. arrive_s: when the elevator stood still there
    (for a reopening: when the doors started to open again). doors_open_s: fully open. closing_start_s: the
    doors start to close. doors_closed_s: fully closed. All four in seconds.
    exits, boardings, left_behind: how many passengers got out, got in, and did not fit."""

    floor: int
    arrive_s: float
    doors_open_s: float
    closing_start_s: float
    doors_closed_s: float
    exits: int
    boardings: int
    left_behind: int


@dataclass
class Segment:
    """One piece of an elevator's track for the recording. kind: idle, opening, open or closing (then `floor`
    says where it stands), or move (then x0 in floors, v0 in floors per second and target say which flight:
    BUILD_SPEC section 3 gives the position at any time). t0, t1: start and end of the piece, in seconds."""

    kind: str
    t0: float
    t1: float
    floor: int = 0
    x0: float = 0.0
    v0: float = 0.0
    target: int = 0


class ElevatorMachine:
    """The state of one elevator and the rules that move it (BUILD_SPEC sections 4.1 and 4.2).

    floor: where it stands, or the last stop floor while moving.
    phase: IDLE, MOVING, OPENING, OPEN or CLOSING.
    dir: the sweep direction, +1 up, -1 down, 0 none. leg: the flight, only while MOVING.
    next_time: its next own event, in seconds; infinity when it has none.
    riders: the passengers inside, in the order they got in. waiting: assigned, not inside.
    left: left behind at this floor, not yet released. t_doors: when the doors became fully open in this stop.
    arrive_s: when this stop started. stop: the record of this stop, valid from doors open to doors closed.
    events, finished_stops, segments, released: what happened; the caller reads and clears them.
    departed: True when the last on_event was a departure: the doors closed and it left or went idle.
    parking: True while it moves with closed doors to a floor where nobody waits for it (decision D61);
    it stands there idle, without opening.
    """

    def __init__(self, model: ElevatorModel, passenger_weight_kg: float, use_draws: bool) -> None:
        """Makes an idle elevator at its first floor, at time 0.

        model: the elevator as built. passenger_weight_kg: the weight of one passenger, in kilograms.
        use_draws: True in the engine (every passenger's own boarding time);
        False in a look-ahead copy (the mean boarding time).
        """
        self.model: ElevatorModel = model
        self.passenger_weight_kg: float = passenger_weight_kg
        self.use_draws: bool = use_draws
        self.floor: int = model.initial_floor
        self.phase: str = IDLE
        self.dir: int = 0
        self.leg: Leg | None = None
        self.next_time: float = math.inf
        self.riders: list[Trip] = []
        self.waiting: list[Trip] = []
        self.left: list[Trip] = []
        self.t_doors: float = 0.0
        self.arrive_s: float = 0.0
        self.stop: StopRecord = StopRecord(model.initial_floor, 0.0, 0.0, 0.0, 0.0, 0, 0, 0)
        self.segment_t0: float = 0.0  # when the running piece of the track started, in seconds
        self.events: list[MachineEvent] = []
        self.finished_stops: list[StopRecord] = []
        self.segments: list[Segment] = []
        self.released: list[Trip] = []
        self.departed: bool = False
        self.parking: bool = False  # True while on a leg with nobody to serve at its end (decision D61)

    def boarding_time(self, p: Trip) -> float:
        """Returns the seconds one passenger takes to get in; the same value is used for getting out.

        p: the passenger; only its draw is read.
        """
        if not self.use_draws:
            return self.model.boarding_mean_s
        own = self.model.boarding_mean_s + self.model.boarding_std_s * p.draw
        if own < self.model.boarding_min_s:
            own = self.model.boarding_min_s
        return own

    def has_room(self) -> bool:
        """Checks whether one more passenger fits: both limits, persons and weight (PLAN 6.3)."""
        n = len(self.riders)
        if n >= self.model.max_persons:
            return False
        return (n + 1) * self.passenger_weight_kg <= self.model.max_weight_kg + EPS

    def next_dir(self, t: float) -> int:
        """Returns the direction of the next leg, decided while standing at `floor`: +1, -1, or 0 for none.

        t: now, in seconds.
        """
        if len(self.riders) > 0:
            if self.riders[0].dst > self.floor:
                return 1
            return -1
        if len(self.waiting) == 0:
            return 0
        first = self.dir
        if first == 0:
            p = first_in_order(self.waiting)  # from rest: toward the earliest request (PLAN 6.1)
            first = p.want
            if p.src > self.floor:
                first = 1
            if p.src < self.floor:
                first = -1
        d = first
        for _ in range(2):  # the sweep direction first, then the other one
            here = False
            beyond = False
            for p in self.waiting:
                if p.src == self.floor and p.want == d and p.t_req <= t + EPS:
                    here = True
                if (p.src - self.floor) * d > 0:
                    beyond = True
            if here or beyond:
                return d
            d = -d
        return 0

    def boardable(self, t: float, d: int) -> list[Trip]:
        """Returns the line at this floor for one direction, in boarding order.

        t: now, in seconds; a passenger whose request is later than t is not here yet. d: +1 up or -1 down.
        """
        line: list[Trip] = []
        for p in self.waiting:
            if p.src == self.floor and p.want == d and p.t_req <= t + EPS:
                place = len(line)
                while place > 0 and comes_before(p, line[place - 1]):
                    place = place - 1
                line.insert(place, p)
        return line

    def pick_target(self, x: float, v: float, d: int, current: int | None = None) -> int | None:
        """Returns the next stop of a sweep, or None when no stop lies ahead.

        x: the position, in floors. v: the speed, in floors per second. d: the sweep direction, +1 or -1.
        current: the stop the elevator is already heading for, if any; it always counts as ahead (4.3 rule 4).
        The nearest stop of the sweep wins: a rider's destination, or a caller who wants direction d.
        With none of those, the farthest caller who wants the other direction: the turn floor (PLAN 6.1).
        """
        need = braking_distance(v, self.model.accel)
        best: int | None = None
        for p in self.riders:
            if _ahead(p.dst, x, d, need, current):
                if best is None or (p.dst - best) * d < 0:
                    best = p.dst
        for p in self.waiting:
            if p.want == d and _ahead(p.src, x, d, need, current):
                if best is None or (p.src - best) * d < 0:
                    best = p.src
        if best is not None:
            return best
        for p in self.waiting:
            if p.want == -d and _ahead(p.src, x, d, need, current):
                if best is None or (p.src - best) * d > 0:
                    best = p.src
        return best

    def decide(self, t: float) -> None:
        """Decides what a standing elevator with closed doors does: stay, open here, or start a leg.

        t: now, in seconds. Raises MachineError when a direction was chosen and no stop lies that way.
        """
        d = self.next_dir(t)
        self.dir = d
        if d == 0:
            self._enter(IDLE, t)
            self.next_time = math.inf
            return
        if len(self.boardable(t, d)) > 0:  # a new stop at the same floor; room is never checked first
            self._enter(OPENING, t)
            self.arrive_s = t
            self.next_time = t + self.model.door_open_s
            return
        target = self.pick_target(float(self.floor), 0.0, d)
        if target is None:
            raise MachineError(
                f"elevator {self.model.id}: direction {d} chosen at floor {self.floor}, no stop ahead"
            )
        self._enter(MOVING, t)
        self.leg = Leg(t, float(self.floor), 0.0, target, self.model.v_max, self.model.accel)
        self.next_time = self.leg.t_end

    def park(self, floor: int, t: float) -> None:
        """Sends an idle elevator to a floor to wait there with closed doors (decision D61).

        floor: where to wait; a floor this elevator stops at, not the one it stands at. t: now, in seconds.
        Raises MachineError when the elevator is not idle or the floor is not one of its own.
        """
        if self.phase != IDLE or floor == self.floor or not self.model.serves(floor):
            raise MachineError(f"elevator {self.model.id}: cannot park at floor {floor} now")
        self._enter(MOVING, t)
        self.parking = True
        self.leg = Leg(t, float(self.floor), 0.0, floor, self.model.v_max, self.model.accel)
        self.next_time = self.leg.t_end

    def assign(self, p: Trip, t: float) -> None:
        """Takes a passenger the allocator gave to this elevator.

        p: the passenger. t: now, in seconds (the request time).
        While the doors are opening or open the passenger joins this stop's line and is seen at the next
        boarding decision. While they close, they finish closing; decide() then reopens if the passenger
        can board here.
        """
        self.waiting.append(p)
        if self.parking:
            self.end_parking(t)
        elif self.phase == IDLE:
            self.decide(t)
        elif self.phase == MOVING:
            leg = self.leg
            assert leg is not None
            x, v = leg.at(t)
            target = self.pick_target(x, v, leg.dir, leg.target)
            if target is None:
                raise MachineError(
                    f"elevator {self.model.id}: on its way to floor {leg.target}, no stop ahead"
                )
            if target != leg.target:
                self.close_segment(t)
                self.leg = Leg(t, x, v, target, self.model.v_max, self.model.accel)
                self.next_time = self.leg.t_end

    def end_parking(self, t: float) -> None:
        """Turns a parking leg into service the moment a passenger is assigned (decision D61).

        t: now, in seconds. Standing still (the leg starts now): it stands at its floor and decides.
        Moving: the next stop of the sweep ahead, if there is one; else the nearest floor it can still
        brake for, where it stands with closed doors and decides again.
        """
        leg = self.leg
        assert leg is not None
        self.parking = False
        x, v = leg.at(t)
        if v <= 0.0:
            self.close_segment(t)
            self.leg = None
            self.phase = IDLE
            self.decide(t)
            return
        target = self.pick_target(x, v, leg.dir)
        if target is None:
            target = self.nearest_brake_floor(x, v, leg.dir)
            self.parking = True  # it will stand there with closed doors and decide (on_event)
        self.dir = leg.dir
        self.close_segment(t)
        self.leg = Leg(t, x, v, target, self.model.v_max, self.model.accel)
        self.next_time = self.leg.t_end

    def nearest_brake_floor(self, x: float, v: float, d: int) -> int:
        """Returns the nearest floor of this elevator that it can still stop at, going on in direction d.

        x: the position, in floors. v: the speed, in floors per second. d: +1 or -1.
        The leg's own target always qualifies, so a floor is always found.
        """
        need = braking_distance(v, self.model.accel)
        leg = self.leg
        assert leg is not None
        best = leg.target
        for floor in self.model.floors:
            if _ahead(floor, x, d, need, None) and (floor - best) * d < 0:
                best = floor
        return best

    def on_event(self, t: float) -> None:
        """Handles the machine's own next event.

        t: now, in seconds; the caller passes next_time. Raises MachineError when no event is pending.
        """
        self.departed = False
        if self.parking:  # the parking leg ended: it stands with closed doors (decision D61)
            leg = self.leg
            assert leg is not None
            self.close_segment(t)
            self.floor = leg.target
            self.leg = None
            self.parking = False
            self.phase = IDLE
            self.next_time = math.inf
            if len(self.waiting) > 0:
                self.decide(t)
            return
        if self.phase == MOVING:  # the leg ended: the elevator stands, the doors start to open
            leg = self.leg
            assert leg is not None
            self._enter(OPENING, t)
            self.floor = leg.target
            self.leg = None
            self.arrive_s = t
            self.next_time = t + self.model.door_open_s
        elif self.phase == OPENING:  # the doors are fully open: the DROPOFF instant of everyone leaving here
            self._enter(OPEN, t)
            self.t_doors = t
            self.stop = StopRecord(self.floor, self.arrive_s, t, t, t, 0, 0, 0)
            for p in self.riders:
                if p.dst == self.floor:
                    p.dropoff_s = t
                    self.events.append(MachineEvent(DROPOFF, p, t))
            self.next_action(t)
        elif self.phase == OPEN:  # one passenger is through the door
            self.next_action(t)
        elif self.phase == CLOSING:  # the doors are closed
            self.stop.doors_closed_s = t
            self.finished_stops.append(self.stop)
            self.decide(t)
            if self.phase != OPENING:  # a departure: it started a leg or went idle (4.3 rule 3)
                self.departed = True
                while len(self.left) > 0:
                    p = first_in_order(self.left)
                    _take(self.left, p)
                    p.left_s = t
                    self.released.append(p)
        else:
            raise MachineError(
                f"elevator {self.model.id}: an event at {t} s, but it is idle and expects none"
            )

    def next_action(self, t: float) -> None:
        """Lets the next passenger through the open doors, or starts to close them.

        t: now, in seconds. Riders for this floor leave first, then the line boards, one at a time (PLAN 6.2).
        """
        out = [p for p in self.riders if p.dst == self.floor]
        if len(out) > 0:
            p = first_in_order(out)
            _take(self.riders, p)
            self.stop.exits += 1
            p.exited_s = t + self.boarding_time(p)
            self.events.append(MachineEvent(EXITED, p, p.exited_s))
            self.next_time = p.exited_s
            return
        d = self.next_dir(t)
        queue: list[Trip] = []
        if d != 0:
            queue = self.boardable(t, d)
        if len(queue) > 0:
            p = queue[0]
            if self.has_room():
                _take(self.waiting, p)
                self.riders.append(p)
                self.dir = d
                p.pickup_s = _later(self.t_doors, p.t_req)
                p.arrival_s = p.pickup_s
                self.events.append(MachineEvent(PICKUP, p, p.pickup_s))
                self.stop.boardings += 1
                p.boarded_s = t + self.boarding_time(p)
                self.events.append(MachineEvent(BOARDED, p, p.boarded_s))
                self.next_time = p.boarded_s
                return
            for q in queue:  # the next in line does not fit: everyone still in the line is left behind
                _take(self.waiting, q)
                self.left.append(q)
                q.arrival_s = _later(self.t_doors, q.t_req)  # where they stood in line (decision D19)
                self.stop.left_behind += 1
        self._enter(CLOSING, t)
        self.stop.closing_start_s = t
        self.next_time = t + self.model.door_close_s

    def reported_floor(self, t: float) -> int:
        """Returns the `floor` of a state report (BUILD_SPEC section 6).

        t: now, in seconds. Standing: its floor. Moving: the last floor passed, and never the leg's target,
        not even in the last instant before the arrival, so "floor == queue[0]" always means "at a stop".
        """
        if self.phase != MOVING:
            return self.floor
        leg = self.leg
        assert leg is not None
        x, _ = leg.at(t)
        if leg.dir > 0:
            passed = math.floor(x + EPS)
            if passed > leg.target - 1:
                passed = leg.target - 1
            return passed
        passed = math.ceil(x - EPS)
        if passed < leg.target + 1:
            passed = leg.target + 1
        return passed

    def copy_for_look_ahead(self) -> "ElevatorMachine":
        """Returns a copy to run forward: the same state, its own copies of the trips, mean boarding times.

        Nothing the copy does changes this machine or its passengers. The copy's report lists start empty.
        """
        twin = ElevatorMachine(self.model, self.passenger_weight_kg, False)
        twin.floor = self.floor
        twin.phase = self.phase
        twin.dir = self.dir
        twin.leg = self.leg  # a leg never changes after it is made, so it can be shared
        twin.next_time = self.next_time
        twin.riders = [copy.copy(p) for p in self.riders]
        twin.waiting = [copy.copy(p) for p in self.waiting]
        twin.left = [copy.copy(p) for p in self.left]
        twin.t_doors = self.t_doors
        twin.arrive_s = self.arrive_s
        twin.stop = copy.copy(self.stop)
        twin.segment_t0 = self.segment_t0
        twin.parking = self.parking
        return twin

    def close_segment(self, t: float) -> None:
        """Ends the running piece of the track at a time and starts the next one there.

        t: now, in seconds. The machine calls it at every change; the caller calls it once at the end of
        a run, to get the last piece. A piece of no length is not written.
        """
        if t > self.segment_t0:
            piece = Segment(self.phase, self.segment_t0, t, floor=self.floor)
            if self.phase == MOVING:
                leg = self.leg
                assert leg is not None
                piece = Segment(MOVE, self.segment_t0, t, x0=leg.x0, v0=leg.v0, target=leg.target)
            self.segments.append(piece)
            self.segment_t0 = t

    def _enter(self, phase: str, t: float) -> None:
        """Changes the phase and ends the track piece of the old one. phase: the new one. t: now, seconds."""
        self.close_segment(t)
        self.phase = phase


def max_play_events(trips: int) -> int:
    """Returns the most events a machine may need until nothing is left (BUILD_SPEC 4.3: 8 * trips + 64).

    trips: how many passengers the machine holds.
    """
    return PLAY_EVENTS_PER_TRIP * trips + PLAY_EVENTS_BASE


def play_to_end(machine: ElevatorMachine) -> int:
    """Runs a machine's own events until it has none left, with nobody new assigned.

    machine: the machine to run; it is changed. Meant for look-ahead copies.
    Returns the number of events it ran. Raises PlayOverrun when the plan does not end within the guard.
    """
    limit = max_play_events(len(machine.riders) + len(machine.waiting) + len(machine.left))
    events = 0
    while machine.next_time < math.inf:
        if events >= limit:
            raise PlayOverrun(f"elevator {machine.model.id}: its plan did not end after {limit} events")
        machine.on_event(machine.next_time)
        events = events + 1
    return events


def planned_stops(machine: ElevatorMachine, limit: int) -> list[int]:
    """Returns the `queue` of a state report: the stop the elevator is at or heads for, then the later ones.

    machine: the elevator; it is not changed, a mean-time copy is played to its end. limit: the most floors.
    The floors are those where the copy has its doors open, in order, repeats in a row merged
    (BUILD_SPEC section 6): at a stop its floor comes first, also across a reopening; while moving the
    leg's target comes first; idle gives an empty list. Raises PlayOverrun as play_to_end does.
    """
    twin = machine.copy_for_look_ahead()
    play_to_end(twin)
    floors: list[int] = []
    for stop in twin.finished_stops:
        if len(floors) < limit and (len(floors) == 0 or floors[len(floors) - 1] != stop.floor):
            floors.append(stop.floor)
    return floors


def comes_before(a: Trip, b: Trip) -> bool:
    """Checks whether passenger a stands before passenger b in boarding order.

    The order is by the time of the current request, then by the request number (4.3 rule 5).
    """
    if a.t_req < b.t_req:
        return True
    return a.t_req == b.t_req and a.number < b.number


def first_in_order(trips: list[Trip]) -> Trip:
    """Returns the first passenger of a list in boarding order. trips: one passenger or more, in any order."""
    first = trips[0]
    for p in trips:
        if comes_before(p, first):
            first = p
    return first


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def _ahead(floor: int, x: float, d: int, need: float, current: int | None) -> bool:
    """Checks whether a floor is ahead of a moving or standing elevator (4.3 rule 4).

    floor: the floor asked about. x: the position, in floors. d: the travel direction, +1 or -1.
    need: the braking distance at the present speed, in floors. current: the stop already headed for, if any.
    """
    if current is not None and floor == current:
        return True  # the elevator is already braking for it, however close it is
    dist = (floor - x) * d
    return dist > EPS and dist >= need - BRAKE_SLACK


def _take(trips: list[Trip], p: Trip) -> None:
    """Removes one passenger from a list; the others keep their order. trips: the list. p: who to remove."""
    for index in range(len(trips)):
        if trips[index] is p:
            del trips[index]
            return


def _later(a: float, b: float) -> float:
    """Returns the later of two times. a, b: seconds."""
    if a > b:
        return a
    return b
