"""Chooses the elevator for a request (BUILD_SPEC 8.2): the same functions, in the same order, as methods.c.

Two methods. Nearest elevator reads only the latest report of every elevator. Least added time, the
default after a config, plays every candidate's plan forward twice with the look-ahead copy of model.py,
without and with the new passenger, and takes the lowest cost by the tie rules of BUILD_SPEC 8.2. After
every answer the tracked model takes the passenger (BUILD_SPEC 7), whichever method chose the elevator,
and the numbers of every candidate stay in a.explanation for `explain` (BUILD_SPEC 8.3).
This is rules code: it keeps to the C-shaped subset of BUILD_SPEC section 1 rule 7 (plain records,
explicit loops, no dict, no set, no sorting), so that a test can hold it line by line against
allocator/core/methods.c. Every function that can fail returns 0 or more on success and a negative
ALLOC_ERR_ code otherwise, and changes nothing when it fails.

Not run on its own. Its tests: python -m pytest tests/test_lat.py tests/test_twin.py tests/test_model.py
"""

import math

from allocator.twin.model import ALLOC_ERR_OPEN_TRIPS, Allocator, assign, catch_up, look_ahead
from allocator.twin.state import (
    ALLOC_ERR_NO_CANDIDATE,
    ALLOC_ERR_NO_CONFIG,
    ALLOC_ERR_NO_REQUEST,
    ALLOC_ERR_SAME_FLOOR,
    ALLOC_ERR_TIME_BACK,
    ALLOC_ERR_UNKNOWN_METHOD,
    ALLOC_METHOD_LAT_PARKING,
    ALLOC_METHOD_LEAST_ADDED_TIME,
    ALLOC_METHOD_NEAREST_ELEVATOR,
    ALLOC_OK,
    NO_PARK,
    PARK_WINDOW,
    LIMIT_OPEN_TRIPS,
    PASSENGER_KG,
    Candidate,
    Explanation,
)
from sim.model import ElevatorModel, Request, StateReport, Trip
from sim.motion import TIE_BAND_S

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

NO_ELEVATOR = -1  # no candidate was found yet
NO_TRIP = -1  # no open trip was found yet
NEW_LEFT_OVERRUN = 1000000000  # new_left of a copy that hit MAX_PLAY_EVENTS: more than any real count
# (at most LIMIT_OPEN_TRIPS + 1), and it still fits a 32-bit int (BUILD_SPEC 8.2)

# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def reported_full(model: ElevatorModel, last: StateReport) -> bool:
    """Tells whether an elevator's latest report says it is full (PLAN 6.4).

    model: the elevator as built. last: its latest report.
    Returns True when the report counts max_persons or more, or when one more passenger of PASSENGER_KG
    would pass max_weight_kg. A number the report did not carry (None) never makes it full.
    """
    if last.persons is not None and last.persons >= model.max_persons:
        return True
    return last.load_kg is not None and last.load_kg + PASSENGER_KG > model.max_weight_kg


def nearest_elevator(a: Allocator, src: int, dst: int) -> int:
    """Picks by Nearest elevator: the candidate whose reported floor is the fewest floors from the source.

    Candidates are in service and stop at both floors. Full ones lose to any that is not full.
    Ties go to the first in the config, because a later elevator must be strictly better to win.
    a: the allocator, with a config. src, dst: the request's floors.
    Returns the index of the elevator, or NO_ELEVATOR when there is no candidate.
    """
    assert a.config is not None  # the caller checked `configured`
    best = NO_ELEVATOR
    best_distance = 0  # floors between the best one's reported floor and the source
    best_full = False
    i = 0
    while i < len(a.elevators):
        model = a.config.building.elevators[i]
        state = a.elevators[i]
        distance = state.last.floor - src
        full = reported_full(model, state.last)
        if state.in_service and model.serves(src) and model.serves(dst):
            if distance < 0:
                distance = -distance
            if (
                best == NO_ELEVATOR
                or (best_full and not full)
                or (best_full == full and distance < best_distance)
            ):
                best = i
                best_distance = distance
                best_full = full
        i += 1
    return best


def is_candidate(a: Allocator, e: int, src: int, dst: int) -> bool:
    """Tells whether an elevator is a candidate of a request: in service and stopping at both floors.

    a: the allocator, with a config. e: the elevator's index. src, dst: the request's floors.
    """
    assert a.config is not None
    model = a.config.building.elevators[e]
    return a.elevators[e].in_service and model.serves(src) and model.serves(dst)


def explain_nearest(a: Allocator, src: int, dst: int) -> None:
    """Keeps what Nearest elevator knows of each candidate for `explain`: whether it is reported full.

    a: the allocator; a.explanation was started for this request. src, dst: the request's floors.
    Nearest elevator plays no plan, so every time and new_left stay None.
    """
    assert a.config is not None
    for e in range(len(a.elevators)):
        if is_candidate(a, e, src, dst):
            c = a.explanation.candidates[e]
            c.candidate = True
            c.has_room = not reported_full(a.config.building.elevators[e], a.elevators[e].last)


def measure(a: Allocator, e: int, p: Trip) -> None:
    """Measures one candidate of Least added time (BUILD_SPEC 8.2) into a.explanation.candidates[e].

    a: the allocator, caught up to the request's time. e: the candidate's index. p: the new passenger,
    not assigned yet; its t_req is now, in seconds.
    The plan without the passenger (before) and with it (after) are played by look_ahead(). Newly left
    behind: left behind in after and not in before, the new passenger included. With room (nobody newly
    left behind): own = the new passenger's drop-off - t_req; added = the sum, with its sign, of the
    change of drop-off of every passenger who arrives in both plans, added in order of `number`;
    cost = own + added. A copy that overran has no room and new_left NEW_LEFT_OVERRUN.
    """
    c = a.explanation.candidates[e]
    c.candidate = True
    n = len(a.trips)
    overruns = a.counters.play_overruns
    look_ahead(a, e, p.t_req)
    a.before_s = []
    a.before_left = []
    for i in range(n):  # the plan without the new passenger; only this elevator's places are read
        a.before_s.append(a.scratch[i].dropoff_s)
        a.before_left.append(a.scratch[i].left_s is not None)
    look_ahead(a, e, p.t_req, p)
    new = a.scratch[n]
    c.pickup_s = new.pickup_s
    c.arrival_s = new.arrival_s
    if a.counters.play_overruns != overruns:
        c.new_left = NEW_LEFT_OVERRUN
        return
    new_left = 0
    if new.left_s is not None:
        new_left += 1
    for i in range(n):
        if a.trips[i].elevator == e and a.scratch[i].left_s is not None and not a.before_left[i]:
            new_left += 1
    c.new_left = new_left
    if new_left > 0 or new.dropoff_s is None:
        return
    added = 0.0
    last = 0  # the number of the passenger added last
    while True:  # the passengers of this elevator in order of number: a sum in a stated order
        k = NO_TRIP  # the index of the next one in a.trips
        for i in range(n):
            number = a.trips[i].trip.number
            if (
                a.trips[i].elevator == e
                and number > last
                and (k == NO_TRIP or number < a.trips[k].trip.number)
            ):
                k = i
        if k == NO_TRIP:
            break
        last = a.trips[k].trip.number
        after_s = a.scratch[k].dropoff_s
        before_s = a.before_s[k]
        if after_s is not None and before_s is not None:
            added = added + (after_s - before_s)
    c.has_room = True
    c.own_s = new.dropoff_s - p.t_req
    c.added_s = added
    c.cost_s = c.own_s + added


def choose_least(a: Allocator) -> int:
    """Picks by the rules of Least added time from the numbers in a.explanation (BUILD_SPEC 8.2).

    a: the allocator; every candidate is measured.
    Among the elevators with room: the lowest cost, costs within TIE_BAND_S of it counting as equal; then
    the earliest pickup, within TIE_BAND_S; then the first in the config. With no room anywhere: the
    fewest newly left behind; then the earliest arrival (D19; None counts as never), within TIE_BAND_S;
    then the first in the config.
    Returns the index of the elevator, or NO_ELEVATOR when there is no candidate.
    """
    candidates = a.explanation.candidates
    lowest = math.inf  # the lowest cost of an elevator with room, seconds
    fewest = NEW_LEFT_OVERRUN + 1  # the fewest newly left behind of any candidate
    for c in candidates:
        if c.candidate and c.has_room and c.cost_s is not None and c.cost_s < lowest:
            lowest = c.cost_s
        if c.candidate and c.new_left is not None and c.new_left < fewest:
            fewest = c.new_left
    earliest = math.inf  # the earliest pickup among the cheapest, or arrival among the fewest left, s
    for c in candidates:
        when = when_of(c, lowest, fewest)
        if when < earliest:
            earliest = when
    for e in range(len(candidates)):
        when = when_of(candidates[e], lowest, fewest)
        if when < math.inf and when <= earliest + TIE_BAND_S:
            return e
    for e in range(len(candidates)):  # every time is never: the first of the fewest left behind
        if candidates[e].candidate and candidates[e].new_left == fewest:
            return e
    return NO_ELEVATOR


def when_of(c: Candidate, lowest: float, fewest: int) -> float:
    """Returns the time that breaks a tie for one candidate, or infinity when it is out of the running.

    c: the candidate. lowest: the lowest cost with room, seconds (infinity when no elevator has room).
    fewest: the fewest newly left behind. With room anywhere: the pickup of a candidate with room whose
    cost is within TIE_BAND_S of the lowest. Else: the arrival of a candidate with the fewest newly left.
    """
    if not c.candidate:
        return math.inf
    if lowest < math.inf:
        if c.has_room and c.cost_s is not None and c.pickup_s is not None and c.cost_s <= lowest + TIE_BAND_S:
            return c.pickup_s
        return math.inf
    if c.new_left == fewest and c.arrival_s is not None:
        return c.arrival_s
    return math.inf


def least_added_time(a: Allocator, p: Trip) -> int:
    """Picks by Least added time: measures every candidate, then chooses (BUILD_SPEC 8.2).

    a: the allocator, caught up to the request's time; a.explanation was started for this request.
    p: the new passenger, not assigned yet. Returns the index of the elevator, or NO_ELEVATOR.
    """
    for e in range(len(a.elevators)):
        if is_candidate(a, e, p.src, p.dst):
            measure(a, e, p)
    return choose_least(a)


# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


def alloc_set_method(a: Allocator, method: int) -> int:
    """Chooses the method that picks the elevator.

    a: the allocator. method: ALLOC_METHOD_..., or any other number for a name that is no method.
    Returns ALLOC_OK, ALLOC_ERR_NO_CONFIG or ALLOC_ERR_UNKNOWN_METHOD.
    """
    if not a.configured:
        return ALLOC_ERR_NO_CONFIG
    known = method == ALLOC_METHOD_NEAREST_ELEVATOR or method == ALLOC_METHOD_LEAST_ADDED_TIME
    if not known and method != ALLOC_METHOD_LAT_PARKING:
        return ALLOC_ERR_UNKNOWN_METHOD
    a.method = method
    return ALLOC_OK


def alloc_on_request(a: Allocator, rq: Request) -> int:
    """Answers one request: picks the elevator by the method in use (BUILD_SPEC 8.2), then the tracked
    model takes the passenger (BUILD_SPEC 7). The numbers of every candidate are kept for `explain`; the
    counters events and visits start again from 0 for this request.

    a: the allocator. rq: the request; its time in seconds. Its passenger gets the next `number`.
    Returns the index of the chosen elevator (0 or more), or, with nothing changed, ALLOC_ERR_NO_CONFIG,
    ALLOC_ERR_TIME_BACK, ALLOC_ERR_SAME_FLOOR, ALLOC_ERR_OPEN_TRIPS or ALLOC_ERR_NO_CANDIDATE.
    """
    if not a.configured:
        return ALLOC_ERR_NO_CONFIG
    if not (rq.time_s >= a.time_s):  # written this way round, as in C, so that "not a number" is refused
        return ALLOC_ERR_TIME_BACK
    if rq.src == rq.dst:
        return ALLOC_ERR_SAME_FLOOR
    if len(a.trips) >= LIMIT_OPEN_TRIPS:  # rule V12: one open trip more than the limit
        return ALLOC_ERR_OPEN_TRIPS
    chosen = nearest_elevator(a, rq.src, rq.dst)  # also the check that some candidate exists
    if chosen == NO_ELEVATOR:
        return ALLOC_ERR_NO_CANDIDATE
    a.time_s = rq.time_s
    a.requests += 1
    e = 0
    while e < len(a.elevators):  # catch_up runs on every message, before anything else
        catch_up(a, e, rq.time_s)
        e += 1
    a.counters.events = 0
    a.counters.visits = 0
    a.explanation = Explanation(a.requests, a.method)
    for _ in range(len(a.elevators)):
        a.explanation.candidates.append(Candidate())
    p = Trip(a.requests, rq.request_id, rq.request_id, rq.time_s, rq.time_s, rq.src, rq.dst)
    if a.method == ALLOC_METHOD_LEAST_ADDED_TIME or a.method == ALLOC_METHOD_LAT_PARKING:
        chosen = least_added_time(a, p)
    else:
        explain_nearest(a, rq.src, rq.dst)
    a.explanation.chosen = chosen
    assign(a, chosen, p, rq.time_s)
    a.elevators[chosen].park_to = NO_PARK
    a.recent[a.recent_next] = rq.src
    a.recent_next += 1
    if a.recent_next == PARK_WINDOW:
        a.recent_next = 0
    if a.recent_count < PARK_WINDOW:
        a.recent_count += 1
    return chosen


def is_free_to_park(a: Allocator, e: int, floor: int) -> bool:
    """Checks whether elevator e may park at a floor: it stops there, and no other elevator holds it (D61).

    a: the allocator. e: the elevator's index. floor: the floor asked about.
    """
    assert a.config is not None
    if floor not in a.config.building.elevators[e].floors:
        return False
    for o in range(len(a.elevators)):
        other = a.elevators[o]
        if o != e and other.in_service:
            if other.park_to == floor:
                return False
            if other.park_to == NO_PARK and len(other.last.queue) == 0 and other.last.floor == floor:
                return False
    return True


def alloc_park(a: Allocator, e: int, time_s: float) -> int:
    """Says where an elevator that just went idle should wait (decision D61).

    a: the allocator. e: the elevator's index. time_s: now, seconds.
    Under least_added_time_parking: the source floor met most often among the latest PARK_WINDOW requests
    (a tie goes to the one met last) that this elevator stops at and that no other elevator in service
    already holds: one idle there by its latest report, or one sent to park there. Under the other methods,
    and when that floor is where the elevator stands, it stays: the answer is NO_PARK.
    Returns the floor or NO_PARK.
    """
    a.elevators[e].park_to = NO_PARK
    if a.method != ALLOC_METHOD_LAT_PARKING:
        return NO_PARK
    best = NO_PARK
    best_count = 0
    best_seen = -1  # how recently the best floor was met: a larger number is more recent
    for k in range(a.recent_count):
        place = a.recent_next - 1 - k
        if place < 0:
            place += PARK_WINDOW
        floor = a.recent[place]
        count = 0
        for j in range(a.recent_count):
            if a.recent[j] == floor:
                count += 1
        seen = a.recent_count - k
        if count > best_count or (count == best_count and seen > best_seen):
            if is_free_to_park(a, e, floor):
                best = floor
                best_count = count
                best_seen = seen
    if best == NO_PARK or best == a.elevators[e].last.floor:
        return NO_PARK
    a.elevators[e].park_to = best
    return best


def alloc_explain(a: Allocator, page: list[int], start: int, cap: int) -> int:
    """Lists one page of the candidates of the last request, for `explain` (BUILD_SPEC 8.3, D49).

    a: the allocator. page: an empty list that gets the index of each elevator of the page, in config
    order. start: the place of the page's first candidate among all candidates, 0 or more. cap: the most
    candidates on the page, at most LIMIT_EXPLAIN_PAGE. Their numbers are in a.explanation.
    Returns the number of candidates, or ALLOC_ERR_NO_CONFIG or ALLOC_ERR_NO_REQUEST.
    """
    if not a.configured:
        return ALLOC_ERR_NO_CONFIG
    if a.explanation.number == 0:
        return ALLOC_ERR_NO_REQUEST
    count = 0
    for e in range(len(a.explanation.candidates)):
        if a.explanation.candidates[e].candidate:
            if count >= start and len(page) < cap:
                page.append(e)
            count += 1
    return count
