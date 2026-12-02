"""Keeps the allocator's own picture of every elevator: the tracked model of BUILD_SPEC section 7 (D20, D26).

The model commits only what has no randomness in it: the leg, the arrival and the door-open time, all by
formula. Who got in and how long a stop took are settled by the departure report: a stop ends only there.
It never closes its doors and never boards anyone on its own. To look ahead (predict, and the cost of
Least added time) it builds ONE throwaway copy: the real machine of sim/elevator_machine.py, with mean
boarding times, on a copy of that elevator's own trips in the one scratch area. The work of the copies
(machine events played, trip records copied) goes into the counters `events` and `visits` (check P9).
This is rules code: it keeps to the C-shaped subset of BUILD_SPEC section 1 rule 7, and
allocator/core/model.c holds the same functions, in the same order, under the same names.
The open trips live in ONE list in the Allocator (at most LIMIT_OPEN_TRIPS), each with its elevator and
a riding flag; an elevator's riders are its riding trips in list order (the order they boarded), its
waiting passengers its other trips in list order (the order they were assigned, which is the line order).

Not run on its own. Its tests: python -m pytest tests/test_model.py tests/test_parity.py
"""

import copy
from dataclasses import dataclass, field

from allocator.twin import state
from sim.elevator_machine import CLOSING, MOVING, OPEN, OPENING, ElevatorMachine, MachineError, play_to_end
from sim.model import StateReport, Trip
from sim.motion import EPS, Leg

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

STATUS_IDLE = 0  # standing with closed doors and nothing to do
STATUS_MOVING = 1  # on a leg; it stands at the leg's target only when the leg is over
STATUS_AT_STOP = 2  # at a stop, from the arrival until the departure report
STATUS_NAMES = ("idle", "moving", "at_stop")  # the words of `predict`, by status
ALLOC_ERR_OPEN_TRIPS = -15  # a request beyond LIMIT_OPEN_TRIPS open trips (rule V12); alloc.h needs it too

# ---------------------------------------------------------------------------
# PUBLIC: the records
# ---------------------------------------------------------------------------


@dataclass
class OpenTrip:
    """One open trip: a passenger who was assigned and has not arrived yet (BUILD_SPEC 4.1 and 7).

    trip: the passenger as the machine reads it (number, t_req, src, dst, want, pickup_s, dropoff_s).
    elevator: the index of the assigned elevator. riding: a departure report settled it as inside (D20).
    """

    trip: Trip
    elevator: int
    riding: bool = False


@dataclass
class Tracked:
    """What the model commits about one elevator (BUILD_SPEC 7).

    status: STATUS_IDLE, STATUS_MOVING or STATUS_AT_STOP. floor: where it stands, or the last stop floor
    while moving. dir: the sweep direction, +1, -1 or 0, as the machine's. leg: the flight, only while
    moving. t_doors: T, the time the doors of the running stop are fully open, in seconds.
    from_idle: the running stop was begun by the assignment of its first waiting passenger to an idle
    elevator; the copy replays it from idle, so that this passenger comes before the stop's events.
    """

    status: int = STATUS_IDLE
    floor: int = 0
    dir: int = 0
    leg: Leg | None = None
    t_doors: float = 0.0
    from_idle: bool = False


@dataclass
class Allocator(state.Allocator):
    """The allocator of state.py with the tracked model (in C these fields are in alloc.h's Allocator).

    tracked: one record per elevator, in config order. trips: the open trips, at most LIMIT_OPEN_TRIPS.
    scratch: the ONE scratch area of the look-ahead copy: scratch[i] is the copy of trips[i] when that
    trip is the copied elevator's (other places are not read; here they hold the trip itself); a new
    passenger of look_ahead() comes last. passenger_kg: the weight of one passenger the copies use, in kg:
    PASSENGER_KG until a state report measures it (see on_state). before_s, before_left: per open trip,
    the drop-off (seconds, or None) and whether it was left behind in the plan of one elevator without
    the new passenger (Least added time, BUILD_SPEC 8.2); only the places of that elevator's trips count.
    """

    tracked: list[Tracked] = field(default_factory=list)
    trips: list[OpenTrip] = field(default_factory=list)
    scratch: list[Trip] = field(default_factory=list)
    passenger_kg: float = state.PASSENGER_KG
    before_s: list[float | None] = field(default_factory=list)
    before_left: list[bool] = field(default_factory=list)


# ---------------------------------------------------------------------------
# PUBLIC: the model (BUILD_SPEC 7, in its order)
# ---------------------------------------------------------------------------


def catch_up(a: Allocator, e: int, t: float) -> None:
    """Puts an elevator whose leg is over on its stop; runs on every message before anything else.

    a: the allocator. e: the elevator's index. t: the message's time, in seconds.
    The doors are open door_open_s after the arrival: that is T, the drop-off of every rider for this
    floor. The riders stay in the model until the departure report.
    """
    assert a.config is not None
    tracked = a.tracked[e]
    leg = tracked.leg
    if tracked.status != STATUS_MOVING or leg is None or leg.t_end > t + EPS:
        return
    tracked.floor = leg.target
    tracked.status = STATUS_AT_STOP
    tracked.t_doors = leg.t_end + a.config.building.elevators[e].door_open_s
    tracked.from_idle = False
    tracked.leg = None
    for item in a.trips:
        if item.elevator == e and item.riding and item.trip.dst == tracked.floor:
            item.trip.dropoff_s = tracked.t_doors


def assign(a: Allocator, e: int, p: Trip, t: float) -> None:
    """Takes a passenger the method gave to an elevator, as the machine's assign does (BUILD_SPEC 4.2).

    a: the allocator; it has room for one more open trip. e: the elevator's index. p: the passenger.
    t: the request's time, in seconds.
    Idle: the machine's own decision starts a stop here or a leg. Moving: the leg is re-targeted exactly as
    the machine does. At a stop: the passenger joins its line; the stop is still running.
    """
    assert a.config is not None
    a.trips.append(OpenTrip(p, e))
    tracked = a.tracked[e]
    if tracked.status == STATUS_AT_STOP:
        return
    machine = load_machine(a, e, True)
    if tracked.status == STATUS_IDLE:
        machine.decide(t)
        tracked.dir = machine.dir
        if machine.phase == MOVING:
            tracked.status = STATUS_MOVING
            tracked.leg = machine.leg
        else:  # the passenger waits right here: a stop whose doors are open door_open_s from now
            tracked.status = STATUS_AT_STOP
            tracked.t_doors = machine.next_time
            tracked.from_idle = True
        return
    leg = tracked.leg
    assert leg is not None
    x, v = leg.at(t)
    target = machine.pick_target(x, v, leg.dir, leg.target)
    if target is not None and target != leg.target:
        model = a.config.building.elevators[e]
        tracked.leg = Leg(t, x, v, target, model.v_max, model.accel)


def on_state(a: Allocator, e: int, r: StateReport) -> None:
    """Takes one state report: fine, a departure, or a contradiction (BUILD_SPEC 7).

    a: the allocator. e: the elevator's index. r: the report; its time does not go back (checked before).
    A report with persons above 0 and a load measures the weight of one passenger, lighter or heavier
    than PASSENGER_KG, for every elevator; it is kept until the next measurement or config, so that the
    copies board exactly as the elevators do once one passenger was seen.
    """
    catch_up(a, e, r.time_s)
    a.elevators[e].last = r
    if r.persons is not None and r.load_kg is not None and r.persons > 0:
        a.passenger_kg = r.load_kg / r.persons
    tracked = a.tracked[e]
    seen = situation(r)
    if tracked.status == STATUS_AT_STOP:
        if r.floor != tracked.floor:
            contradiction(a, e, r)
        elif seen != STATUS_AT_STOP:
            departure(a, e, r)
        return
    if tracked.status == STATUS_MOVING:
        leg = tracked.leg
        assert leg is not None
        same_count = r.persons is None or r.persons == count_riders(a, e)
        if seen != STATUS_MOVING or r.queue[0] != leg.target or not same_count:
            contradiction(a, e, r)
        return
    if seen != STATUS_IDLE or r.floor != tracked.floor:
        contradiction(a, e, r)


def departure(a: Allocator, e: int, r: StateReport) -> None:
    """Settles a stop by its departure report: who got off, who boarded, who was left behind (D20).

    a: the allocator. e: the elevator's index, at a stop on its floor. r: the report (moving or idle).
    Boarded are the first n of the line (waiting here for the direction of the next leg, in boarding
    order), with n = r.persons minus the riders who stayed; the rest of the line is removed (they ask
    again with new ids); passengers here who want the other way stay. The next leg starts at r.time_s.
    A report the line cannot explain is a contradiction.
    A boarder's pickup is the one of the replay of this stop (look_ahead at r.time_s), and max(T, t_req)
    only when the replay did not board it here: after the doors closed and opened again, the pickup is
    the doors-open time of the new opening, which T does not know (found by check P2, see the report).
    """
    assert a.config is not None
    model = a.config.building.elevators[e]
    tracked = a.tracked[e]
    td = r.time_s
    f = tracked.floor
    d = 0
    if len(r.queue) > 0:
        d = -1
        if r.queue[0] > f:
            d = 1
    stayed = 0
    line = 0
    for item in a.trips:
        if item.elevator == e and item.riding and item.trip.dst != f:
            stayed += 1
        if in_line(item, e, f, d, td):
            line += 1
    early = a.counters.early_replays
    events = a.counters.events
    visits = a.counters.visits
    look_ahead(a, e, td)  # the replay of this stop; at std 0 it boards exactly who boarded, and when
    a.counters.early_replays = early  # a copy that leaves at the departure itself did not leave early
    a.counters.events = events  # the counters of work belong to the last request
    a.counters.visits = visits
    replayed = 0
    for i in range(len(a.trips)):
        pickup = a.scratch[i].pickup_s
        if in_line(a.trips[i], e, f, d, td) and pickup is not None and pickup <= td + EPS:
            replayed += 1
    n = replayed  # no person count: the model's own guess, the replay of this stop
    if r.persons is not None:
        n = r.persons - stayed
    if n < 0 or n > line:
        contradiction(a, e, r)
        return
    kept: list[OpenTrip] = []
    boarders: list[OpenTrip] = []
    for i in range(len(a.trips)):
        item = a.trips[i]
        pickup = a.scratch[i].pickup_s
        if item.elevator != e or (item.riding and item.trip.dst != f):
            kept.append(item)
        elif in_line(item, e, f, d, td):
            if len(boarders) < n:  # boarded; the others of the line are left behind and removed
                item.riding = True
                if pickup is None or pickup > td + EPS:
                    pickup = max(tracked.t_doors, item.trip.t_req)
                item.trip.pickup_s = pickup
                boarders.append(item)
        elif not item.riding:  # waiting for another floor or the other way
            kept.append(item)
    for item in boarders:  # the boarders ride after those who stayed, in boarding order
        kept.append(item)
    a.trips = kept
    if d == 0:
        if count_trips(a, e) > 0:
            contradiction(a, e, r)
            return
        tracked.status = STATUS_IDLE
        tracked.dir = 0
        return
    target = load_machine(a, e, True).pick_target(float(f), 0.0, d)
    if target != r.queue[0]:  # the model would go elsewhere: the report's stop wins
        a.counters.contradictions += 1
        target = r.queue[0]
    tracked.leg = Leg(td, float(f), 0.0, target, model.v_max, model.accel)
    tracked.status = STATUS_MOVING
    tracked.dir = d


def contradiction(a: Allocator, e: int, r: StateReport) -> None:
    """Counts a report the model cannot explain and re-anchors the elevator on it (BUILD_SPEC 7).

    a: the allocator. e: the elevator's index. r: the report.
    Idle: every trip of the elevator is closed. At a stop: its doors are taken as open at r.time_s.
    Moving: a leg from rest at the reported floor toward the report's first stop. More riders than the
    report counts: the last-boarded are removed.
    """
    assert a.config is not None
    model = a.config.building.elevators[e]
    a.counters.contradictions += 1
    tracked = a.tracked[e]
    tracked.floor = r.floor
    tracked.leg = None
    seen = situation(r)
    if seen == STATUS_IDLE:
        kept: list[OpenTrip] = []
        for item in a.trips:
            if item.elevator != e:
                kept.append(item)
        a.trips = kept
        tracked.status = STATUS_IDLE
        tracked.dir = 0
    elif seen == STATUS_AT_STOP:
        tracked.status = STATUS_AT_STOP
        tracked.t_doors = r.time_s
        tracked.from_idle = False
    else:
        leg = Leg(r.time_s, float(r.floor), 0.0, r.queue[0], model.v_max, model.accel)
        tracked.leg = leg
        tracked.status = STATUS_MOVING
        tracked.dir = leg.dir
    if r.persons is None:
        return
    extra = count_riders(a, e) - r.persons
    i = len(a.trips) - 1
    while extra > 0 and i >= 0:  # from the end of the list: the last-boarded rider first
        if a.trips[i].elevator == e and a.trips[i].riding:
            del a.trips[i]
            extra -= 1
        i -= 1


def look_ahead(a: Allocator, e: int, now: float, extra: Trip | None = None) -> ElevatorMachine:
    """Plays a throwaway copy of one elevator's plan to its end, with mean boarding times (BUILD_SPEC 7).

    a: the allocator. e: the elevator's index. now: the time of the look, in seconds.
    extra: a new passenger to assign to the copy at `now` (Least added time), or None.
    At a stop, the stop is replayed from T: every waiting passenger is assigned to the copy at the time
    of its request, so that the copy decides with what the real elevator knew then (a stop begun from idle
    is replayed from idle: its first passenger's assignment makes the opening, as in the engine, which
    matters when door_open_s is 0 and the opening falls on that same instant); the copy never leaves
    the stop before `now` (its doors are taken as open at `now`, early_replays + 1). Moving: the copy
    continues the leg. Idle: the copy is idle. A copy that does not end within MAX_PLAY_EVENTS, or meets
    a rule it cannot follow, counts in play_overruns. The events of the replay and of a play that ended,
    and the copy of the new passenger, go into the counters events and visits (check P9).
    Returns the copy; the result of each trip is in a.scratch: pickup_s, dropoff_s, left_s (left behind)
    and arrival_s (D19). Nothing of the model changes but the counters and the scratch.
    """
    tracked = a.tracked[e]
    machine = load_machine(a, e, tracked.status != STATUS_AT_STOP)
    if tracked.status == STATUS_AT_STOP:
        for i in range(len(a.trips)):
            if a.trips[i].elevator == e and not a.trips[i].riding:
                p = a.scratch[i]
                replay_until(a, machine, p.t_req)
                machine.assign(p, p.t_req)  # at a stop the machine only adds the passenger to the line
        replay_until(a, machine, now)
    try:
        if extra is not None:
            p = copy.copy(extra)
            a.scratch.append(p)
            a.counters.visits += 1
            machine.assign(p, now)
        a.counters.events += play_to_end(machine)
    except MachineError:
        a.counters.play_overruns += 1
    return machine


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def situation(r: StateReport) -> int:
    """Returns what a report says (BUILD_SPEC 6): STATUS_IDLE (no queue), STATUS_AT_STOP (its floor is the
    queue's head) or STATUS_MOVING. r: the report."""
    if len(r.queue) == 0:
        return STATUS_IDLE
    if r.floor == r.queue[0]:
        return STATUS_AT_STOP
    return STATUS_MOVING


def in_line(item: OpenTrip, e: int, f: int, d: int, td: float) -> bool:
    """Checks whether an open trip stands in the line of a departure (D20).

    item: the trip. e: the elevator's index. f: the stop's floor. d: the direction of the next leg, or 0
    (no line). td: the departure's time, in seconds; a later request was not in the line.
    """
    p = item.trip
    in_stop = item.elevator == e and not item.riding and p.src == f
    return d != 0 and in_stop and p.want == d and p.t_req <= td + EPS


def count_riders(a: Allocator, e: int) -> int:
    """Returns how many riders the model has in one elevator. a: the allocator. e: the elevator's index."""
    riders = 0
    for item in a.trips:
        if item.elevator == e and item.riding:
            riders += 1
    return riders


def count_trips(a: Allocator, e: int) -> int:
    """Returns how many open trips one elevator has, riding or waiting. a: the allocator. e: its index."""
    trips = 0
    for item in a.trips:
        if item.elevator == e:
            trips += 1
    return trips


def load_machine(a: Allocator, e: int, with_waiting: bool) -> ElevatorMachine:
    """Builds the look-ahead machine of one elevator on the scratch area, as the model has it now.

    a: the allocator. e: the elevator's index. with_waiting: False leaves the waiting passengers out
    (look_ahead() replays them one by one). Every open trip of this elevator is copied to a.scratch at
    its own index, and counted in visits; the trips of the other elevators are not copied (check P9).
    The passenger weight is a.passenger_kg, the one measured by the reports (on_state).
    Moving: the machine is on the model's leg. At a stop: its doors open at T, or it is idle when the
    stop was begun from idle (look_ahead() assigns its first passenger, which opens the doors). Idle: idle.
    """
    assert a.config is not None
    model = a.config.building.elevators[e]
    machine = ElevatorMachine(model, a.passenger_kg, False)
    tracked = a.tracked[e]
    machine.floor = tracked.floor
    machine.dir = tracked.dir
    a.scratch = []
    for item in a.trips:
        p = item.trip  # a place that is not read: in C the old record stays there
        if item.elevator == e:
            p = copy.copy(item.trip)
            a.counters.visits += 1
        a.scratch.append(p)
        if item.elevator == e and item.riding:
            machine.riders.append(p)
        elif item.elevator == e and with_waiting:
            machine.waiting.append(p)
    if tracked.status == STATUS_MOVING:
        assert tracked.leg is not None
        machine.phase = MOVING
        machine.leg = tracked.leg
        machine.next_time = tracked.leg.t_end
    elif tracked.status == STATUS_AT_STOP and not tracked.from_idle:
        machine.phase = OPENING
        machine.arrive_s = tracked.t_doors - model.door_open_s
        machine.next_time = tracked.t_doors
    return machine


def replay_until(a: Allocator, machine: ElevatorMachine, t: float) -> None:
    """Replays a copy's events at its stop up to a time; it never leaves the stop before that time.

    a: the allocator (its counters early_replays and events). machine: the copy, at a stop. t: seconds.
    An event of the same instant (within EPS) comes first, as in the engine (PLAN 6.6). When the doors
    would finish closing and the copy would leave (decide() would neither reopen nor stay), the doors
    are taken as open at t instead: the real elevator has not left yet.
    """
    while machine.next_time <= t + EPS:
        if machine.phase == CLOSING:
            d = machine.next_dir(machine.next_time)
            if d == 0 or len(machine.boardable(machine.next_time, d)) == 0:
                machine.phase = OPEN
                machine.next_time = t
                a.counters.early_replays += 1
                return
        machine.on_event(machine.next_time)
        a.counters.events += 1
