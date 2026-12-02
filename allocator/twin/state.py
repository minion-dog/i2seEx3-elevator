"""Holds the twin's plain records and the numbers of the C headers, under the same names as in C.

alloc_limits.h gives the limits and the range of every number that is read; alloc.h gives the error
codes, the methods, the core version and the passenger weight. tests/test_twin.py (TC-TWN-1, TC-TWN-2)
reads both headers and proves that every number here equals its C twin.
The records mirror alloc.h: Allocator, ElevatorState (an elevator's latest report and its service
flag), Counters, and Candidate and Explanation (the numbers `explain` tells). The tracked model of
BUILD_SPEC section 7 adds its fields to ElevatorState.

Not run on its own. Its tests: python -m pytest tests/test_twin.py
"""

from dataclasses import dataclass, field

from sim.model import SimConfig, StateReport

# ---------------------------------------------------------------------------
# CONSTANTS: alloc_limits.h (BUILD_SPEC 8.4, decision D18)
# ---------------------------------------------------------------------------

LIMIT_ELEVATORS = 16  # elevators in one building
LIMIT_FLOORS = 128  # floors from the lowest to the highest of a building, both counted
LIMIT_OPEN_TRIPS = 512  # passengers who were assigned and have not arrived yet
LIMIT_LINE_BYTES = 16384  # bytes in one message line, its newline included
LIMIT_REPLY_BYTES = 4096  # bytes in one reply line, its newline included
LIMIT_ID_BYTES = 31  # bytes in an elevator id, a request id or a name of ours
LIMIT_PREDICT_PAGE = 8  # trips in one `predict` reply: the first page fits LIMIT_REPLY_BYTES
LIMIT_EXPLAIN_PAGE = 8  # candidates in one `explain` reply: 16 do not fit LIMIT_REPLY_BYTES (D49)
LIMIT_NUMBER_BYTES = 63  # bytes in the text of one number

TIME_MIN_S = 0.0  # a moment of the run, in seconds since its start
TIME_MAX_S = 1e9  # about 31 years: far beyond any run
FLOOR_MIN = -256  # a floor number; negative floors are basements
FLOOR_MAX = 255  # 512 floor numbers in all
SEED_MIN = -9007199254740991.0  # the seed: any whole number that a double holds exactly
SEED_MAX = 9007199254740991.0  # 2 to the power 53, minus 1
PERSONS_MIN = 0  # people counted in an elevator or in a building
PERSONS_MAX = 1000000000  # a count this large still fits a C int
CAPACITY_MIN = 1  # the most persons an elevator takes: at least one
CAPACITY_MAX = 1000000000  # large on purpose: some configs use a huge number for "no limit"
WEIGHT_MIN_KG = 1e-6  # the most weight an elevator takes; the contract wants more than 0
WEIGHT_MAX_KG = 1e9  # kilograms
LOAD_MIN_KG = 0.0  # a reported load, in kilograms
LOAD_MAX_KG = 1e9  # kilograms
SPEED_MIN = 1e-6  # top speed in floors per second; the contract wants more than 0
SPEED_MAX = 1e6  # floors per second
ACCEL_MIN = 1e-6  # acceleration in floors per second squared; more than 0
ACCEL_MAX = 1e6  # floors per second squared
DOOR_MIN_S = 0.0  # the time the doors take to open or to close, in seconds
DOOR_MAX_S = 1e6  # seconds
BOARDING_MEAN_MIN_S = 1e-6  # mean boarding time of one passenger; the contract wants more than 0
BOARDING_MIN_S = 0.0  # its standard deviation and its smallest value, in seconds
BOARDING_MAX_S = 1e6  # seconds, for all three boarding numbers

# ---------------------------------------------------------------------------
# CONSTANTS: alloc.h
# ---------------------------------------------------------------------------

ALLOC_CORE_VERSION = 1  # goes up when the rules of the core change; `info` reports it
PASSENGER_KG = 80.0  # the weight the allocator assumes for one passenger, in kg (D11)

# Why a function refused: the AllocError values of alloc.h. 0 or more always means success.
ALLOC_OK = 0
ALLOC_ERR_NO_CONFIG = -1  # a message came before the first accepted config (rule V9)
ALLOC_ERR_NOT_SUPPORTED = -2  # this part is not built yet
ALLOC_ERR_ELEVATOR_COUNT = -3  # fewer than 1 or more than LIMIT_ELEVATORS elevators (rule V12)
ALLOC_ERR_FLOOR_SPAN = -4  # the building spans more than LIMIT_FLOORS floors (rule V12)
ALLOC_ERR_DUPLICATE_ID = -5  # two elevators have the same id (contract rule 1)
ALLOC_ERR_FLOOR_OUTSIDE = -6  # an elevator stops at a floor the building does not have (rule 2)
ALLOC_ERR_INITIAL_FLOOR = -7  # an elevator starts at a floor it does not stop at (rule 3)
ALLOC_ERR_BOARDING_MIN = -8  # the smallest boarding time is above the mean (rule 5)
ALLOC_ERR_LOBBY = -9  # the lobby is not a floor of the building (rule 7)
ALLOC_ERR_UNKNOWN_ELEVATOR = -10  # no elevator has this id or this index (rule V9)
ALLOC_ERR_TIME_BACK = -11  # the time lies before the last accepted message (rule V10)
ALLOC_ERR_SAME_FLOOR = -12  # a request from a floor to that same floor (contract rule 6)
ALLOC_ERR_NO_CANDIDATE = -13  # no elevator in service stops at both floors (rule 6, BUILD_SPEC 8.2)
ALLOC_ERR_UNKNOWN_METHOD = -14  # a method that does not exist
ALLOC_ERR_NO_REQUEST = -16  # `explain` before any request was answered since the config

ALLOC_METHOD_NEAREST_ELEVATOR = 0  # the methods, as numbered in alloc.h
ALLOC_METHOD_LEAST_ADDED_TIME = 1  # the default after a config, from M2b on (PLAN I1)
ALLOC_METHOD_LAT_PARKING = 2  # least added time, and idle elevators park where calls come from (D61)
METHOD_NAMES = ("nearest_elevator", "least_added_time", "least_added_time_parking")  # on the wire, in order
PARK_WINDOW = 20  # the latest requests whose source floors choose where an idle elevator parks (D61)
NO_PARK = -1000000  # an elevator that was not sent to park; no floor is this low (LIMIT_FLOORS)

# ---------------------------------------------------------------------------
# PUBLIC: the records
# ---------------------------------------------------------------------------


@dataclass
class ElevatorState:
    """One elevator as it is now (decision D7).

    last: its latest report; before the first one it stands empty at its initial floor (the contract).
    A report without persons or load_kg keeps None there. in_service: False while `service` took it out.
    park_to: the floor `park` sent it to, or NO_PARK (D61).
    """

    last: StateReport
    in_service: bool = True
    park_to: int = NO_PARK  # the floor it was sent to park at, until it gets a passenger (D61)


@dataclass
class Counters:
    """The counters that `info` and `predict` return (BUILD_SPEC 7).

    contradictions: reports the model could not explain. early_replays: look-ahead copies that would
    have left a stop too early. play_overruns: copies that hit the event limit. events, visits: the
    work done for the last request (check P9): the machine events its look-ahead copies played, and the
    trip records copied into the scratch area.
    """

    contradictions: int = 0
    early_replays: int = 0
    play_overruns: int = 0
    events: int = 0
    visits: int = 0


@dataclass
class Candidate:
    """The numbers of one elevator for the last request, kept for `explain` (BUILD_SPEC 8.2 and 8.3).

    candidate: it was in service and stops at both floors; only candidates are explained.
    has_room: nobody is newly left behind (Least added time); not reported full (Nearest elevator).
    new_left: passengers newly left behind, the new one included (NEW_LEFT_OVERRUN after a play overrun).
    cost_s, own_s, added_s: the cost and its two parts, in seconds; only with room.
    pickup_s, arrival_s: the new passenger's in the plan with it, in seconds, when they happen.
    Under Nearest elevator every number is None: that method reads only the reports.
    """

    candidate: bool = False
    has_room: bool = False
    new_left: int | None = None
    cost_s: float | None = None
    own_s: float | None = None
    added_s: float | None = None
    pickup_s: float | None = None
    arrival_s: float | None = None


@dataclass
class Explanation:
    """What `explain` tells about the last request (alloc.h's struct Explanation).

    number: the request's `number`; 0 before the first request after a config. method: ALLOC_METHOD_...
    that answered it. chosen: the index of its elevator. candidates: one per elevator, in config order.
    """

    number: int = 0
    method: int = ALLOC_METHOD_NEAREST_ELEVATOR
    chosen: int = 0
    candidates: list[Candidate] = field(default_factory=list)


@dataclass
class Allocator:
    """Everything the allocator knows (alloc.h).

    configured: False until the first config was accepted (rule V9). method: ALLOC_METHOD_...
    time_s: the time of the last accepted message, seconds (rule V10). requests: requests answered
    since the config, the last `number`. counters: see Counters. config: the building in use, None before.
    elevators: the state of each elevator, in config order. explanation: the last request's numbers.
    recent, recent_count, recent_next: a ring of the source floors of the latest PARK_WINDOW requests (D61).
    """

    configured: bool = False
    method: int = ALLOC_METHOD_NEAREST_ELEVATOR
    time_s: float = 0.0
    requests: int = 0
    counters: Counters = field(default_factory=Counters)
    config: SimConfig | None = None
    elevators: list[ElevatorState] = field(default_factory=list)
    explanation: Explanation = field(default_factory=Explanation)
    recent: list[int] = field(default_factory=lambda: [0] * PARK_WINDOW)  # the latest source floors (D61)
    recent_count: int = 0  # how many places of `recent` hold a floor, at most PARK_WINDOW
    recent_next: int = 0  # the place of `recent` the next source floor goes to
