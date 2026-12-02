"""Chooses the elevator for a request (BUILD_SPEC 8.2): the same functions, in the same order, as methods.c.

Today there is one method, Nearest elevator: it reads only the latest report of every elevator.
Least added time comes in M2b, here and in C. After every answer the tracked model of model.py takes
the passenger (BUILD_SPEC 7), whichever method chose the elevator.
This is rules code: it keeps to the C-shaped subset of BUILD_SPEC section 1 rule 7 (plain records,
explicit loops, no dict, no set, no sorting), so that a test can hold it line by line against
allocator/core/methods.c. Every function that can fail returns 0 or more on success and a negative
ALLOC_ERR_ code otherwise, and changes nothing when it fails.

Not run on its own. Its tests: python -m pytest tests/test_twin.py tests/test_model.py tests/test_parity.py
"""

from allocator.twin.model import ALLOC_ERR_OPEN_TRIPS, Allocator, assign, catch_up
from allocator.twin.state import (
    ALLOC_ERR_NO_CANDIDATE,
    ALLOC_ERR_NO_CONFIG,
    ALLOC_ERR_NOT_SUPPORTED,
    ALLOC_ERR_SAME_FLOOR,
    ALLOC_ERR_TIME_BACK,
    ALLOC_ERR_UNKNOWN_METHOD,
    ALLOC_METHOD_LEAST_ADDED_TIME,
    ALLOC_METHOD_NEAREST_ELEVATOR,
    ALLOC_OK,
    LIMIT_OPEN_TRIPS,
    PASSENGER_KG,
)
from sim.model import ElevatorModel, Request, StateReport, Trip

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

NO_ELEVATOR = -1  # no candidate was found yet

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


# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


def alloc_set_method(a: Allocator, method: int) -> int:
    """Chooses the method that picks the elevator.

    a: the allocator. method: ALLOC_METHOD_..., or any other number for a name that is no method.
    Returns ALLOC_OK, ALLOC_ERR_NO_CONFIG, ALLOC_ERR_NOT_SUPPORTED (Least added time, until M2b)
    or ALLOC_ERR_UNKNOWN_METHOD.
    """
    if not a.configured:
        return ALLOC_ERR_NO_CONFIG
    if method == ALLOC_METHOD_LEAST_ADDED_TIME:
        return ALLOC_ERR_NOT_SUPPORTED
    if method != ALLOC_METHOD_NEAREST_ELEVATOR:
        return ALLOC_ERR_UNKNOWN_METHOD
    a.method = method
    return ALLOC_OK


def alloc_on_request(a: Allocator, rq: Request) -> int:
    """Answers one request: picks the elevator by the method in use (BUILD_SPEC 8.2), then the tracked
    model takes the passenger (BUILD_SPEC 7).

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
    chosen = nearest_elevator(a, rq.src, rq.dst)
    if chosen == NO_ELEVATOR:
        return ALLOC_ERR_NO_CANDIDATE
    a.time_s = rq.time_s
    a.requests += 1
    e = 0
    while e < len(a.elevators):  # catch_up runs on every message, before anything else
        catch_up(a, e, rq.time_s)
        e += 1
    p = Trip(a.requests, rq.request_id, rq.request_id, rq.time_s, rq.time_s, rq.src, rq.dst)
    assign(a, chosen, p, rq.time_s)
    return chosen
