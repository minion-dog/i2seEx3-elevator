"""Runs the simulated world: the clock, every elevator, the requests, and the talk with the allocator.

run() always handles the earliest pending item: an elevator's own event or a request (BUILD_SPEC
section 5, PLAN 6.6). It reports each elevator's state to the allocator (section 6), asks it which
elevator takes each request, checks the answer, and lets a passenger who was left behind ask again.
The engine talks to an allocator only through the Allocator protocol below: the C stand-in, the twin,
the board and the scripted allocators of the tests all look the same from here. It imports nothing from
web/ and nothing from allocator/. What happened goes into a Recording (sim/recording.py).

Not run on its own: sim/__main__.py calls run(). Its tests: python -m pytest tests/test_engine.py
"""

import math
import random
from collections.abc import Callable
from dataclasses import astuple, dataclass, field
from typing import Any, Protocol, TypeVar

from sim.elevator_machine import IDLE, ElevatorMachine, MachineError, max_play_events, planned_stops
from sim.model import Request, SimConfig, StateReport, Trip
from sim.motion import EPS
from sim.recording import ElevatorInfo, PassengerRecord, Recording, StopRow

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

MAX_QUEUE_REPORT = 32  # the most floors in the queue of a state report (BUILD_SPEC section 6)
NEAR_TIE_S = 1e-6  # a request this close, in seconds, to an elevator event counts as a near tie
DEFAULT_WEIGHT_KG = 80.0  # the weight of one passenger when the scenario names none, in kilograms
LIMIT_ID_BYTES = 31  # the longest id the allocator takes, in UTF-8 bytes (BUILD_SPEC 8.3 V7)
PARKING_METHOD = "least_added_time_parking"  # the one method whose idle elevators park (decision D61)

Answer = TypeVar("Answer")  # what one call to the allocator returns

# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


class RunError(RuntimeError):
    """A run was refused or had to stop. The message says in plain words what happened.

    recording: what had happened until the run stopped, so the files can still be written;
    None when the scenario was refused before the run began.
    """

    def __init__(self, message: str, recording: Recording | None = None) -> None:
        """message: what happened. recording: the run so far, if it began."""
        super().__init__(message)
        self.recording: Recording | None = recording


class Allocator(Protocol):
    """Whoever answers "which elevator?". Every call that fails raises; the engine then stops the run."""

    def configure(self, config: SimConfig) -> None:
        """Takes the building; everything the allocator knew is reset. config: the building."""

    def set_method(self, name: str) -> None:
        """Chooses the method. name: its name, for example "nearest_elevator"."""

    def set_service(self, elevator_id: str, time_s: float, in_service: bool) -> None:
        """Switches one elevator off or on. elevator_id: which. time_s: when, seconds. in_service: on?"""

    def report_state(self, state: StateReport) -> None:
        """Takes the state of one elevator. state: where it is right now."""

    def allocate(self, request: Request) -> str:
        """Returns the id of the elevator that takes a request. request: the request."""

    def explain(self) -> object | None:
        """Returns the numbers behind the last answer, or None when the allocator cannot explain."""

    def park(self, elevator_id: str, time_s: float) -> int | None:
        """Returns where an elevator that just went idle should wait, or None to stay (decision D61).
        elevator_id: which. time_s: now, seconds."""

    def predict(self) -> object | None:
        """Returns the allocator's forecast of every open trip, or None when it has none."""

    def info(self) -> dict[str, Any]:
        """Returns what the allocator says about itself: version, limits, counters."""

    def close(self) -> None:
        """Ends the talk. The engine never calls it: whoever opened the allocator closes it."""


@dataclass
class RunSettings:
    """Our own settings of one run: what the class config does not hold.

    passenger_weight_kg: the weight of every passenger, in kilograms.
    out_of_service: ids of elevators that are out for the whole run (decision D12).
    method: the method to ask the allocator for; None leaves the allocator's own choice.
    scenario_name, scenario_title: copied into the recording; the titles are keyed "he" and "en".
    ask_explain: True asks the allocator to explain each answer and keeps it with the passenger.
    ask_predict: True asks for the allocator's forecast right after each answer (and its explanation)
    and keeps it in World.predicts, for the forecast checks (BUILD_SPEC 5, check P2).
    on_departure: called after each departure report, with the world and the elevator that left.
    on_response: called after each answer was checked and the passenger assigned. Both are for tests.
    """

    passenger_weight_kg: float = DEFAULT_WEIGHT_KG
    out_of_service: tuple[str, ...] = ()
    method: str | None = None
    scenario_name: str = ""
    scenario_title: dict[str, str] = field(default_factory=dict)
    ask_explain: bool = False
    ask_predict: bool = False
    on_departure: Callable[["World", ElevatorMachine], None] | None = None
    on_response: Callable[["World", Trip], None] | None = None


class World:
    """Everything that changes during one run.

    config, settings, allocator: what run() was given. machines: one per elevator, in config order.
    time_s: the clock, in seconds; it never goes back. trips: every request sent so far, by number.
    explains, predicts: the allocator's explanation and forecast after each of them, or None.
    retries: new requests of passengers who were left behind, not sent yet, in the order they were made.
    taken_ids: every request id in use. rows: how many requests the file has; nobody can be left behind
    more often than that. events: elevator events handled so far. last_event_s: the time of the latest
    one, seconds. play_events, play_limits: per elevator, in config order, its events since its last new
    passenger and the most it may have (the look-ahead guard, BUILD_SPEC 4.3).
    recording: what the run leaves.
    """

    def __init__(self, config: SimConfig, settings: RunSettings, allocator: Allocator) -> None:
        """Makes the world at time 0: every elevator idle at its first floor."""
        building = config.building
        self.config: SimConfig = config
        self.settings: RunSettings = settings
        self.allocator: Allocator = allocator
        self.machines: list[ElevatorMachine] = []
        self.time_s: float = 0.0
        self.trips: list[Trip] = []
        self.explains: list[object | None] = []
        self.predicts: list[object | None] = []
        self.retries: list[Trip] = []
        self.taken_ids: set[str] = set()
        self.rows: int = 0
        self.events: int = 0
        self.last_event_s: float = -math.inf
        self.play_events: list[int] = []
        self.play_limits: list[int] = []
        self.recording: Recording = Recording(
            scenario_name=settings.scenario_name,
            scenario_title=dict(settings.scenario_title),
            method=settings.method or "",
            building_name=building.name,
            floors=building.floors,
            lobby_floor=building.lobby_floor,
        )
        for model in building.elevators:
            self.machines.append(ElevatorMachine(model, settings.passenger_weight_kg, True))
            self.play_events.append(0)
            self.play_limits.append(max_play_events(0))
            in_service = model.id not in settings.out_of_service
            self.recording.tracks.append([])
            limits = (model.max_persons, model.max_weight_kg, model.v_max, model.accel)
            doors = (model.door_open_s, model.door_close_s)
            item = ElevatorInfo(model.id, model.floors, model.initial_floor, *limits, *doors, in_service)
            self.recording.elevators.append(item)


def run(config: SimConfig, requests: list[Request], settings: RunSettings, allocator: Allocator) -> Recording:
    """Runs one scenario from time 0 until nothing is left to do, and returns what happened.

    config: the building (the class config). requests: the request list, in file order, times not
    decreasing. settings: our own settings. allocator: who answers; it is not closed here.
    Raises RunError when the scenario is refused (a request that no elevator in service can serve, an
    elevator too weak for one passenger), when the allocator fails or gives a wrong answer, and when the
    run does not end. A run that had begun leaves its recording so far in the error.
    """
    _check_scenario(config, requests, settings)
    world = World(config, settings, allocator)
    world.rows = len(requests)
    for request in requests:
        world.taken_ids.add(request.request_id)
    rng = random.Random(config.seed)
    draws = [rng.gauss(0.0, 1.0) for _ in requests]  # one draw per row, all before the run (PLAN 6.8 item 6)
    try:
        _tell("the config", allocator.configure, config)
        if settings.method is not None:
            _tell(f'the method "{settings.method}"', allocator.set_method, settings.method)
        for item in world.recording.elevators:
            if not item.in_service:
                _tell(f'"{item.id}" is out of service', allocator.set_service, item.id, 0.0, False)
        _play(world, requests, draws)
        world.recording.allocator_info = _tell("info", allocator.info)
    except MachineError as error:
        raise RunError(f"the run was stopped at {world.time_s:.2f} s: {error}", _finish(world)) from error
    except RunError as error:
        error.recording = _finish(world)
        raise
    return _finish(world)


# ---------------------------------------------------------------------------
# HELPERS: the loop
# ---------------------------------------------------------------------------


def _play(world: World, requests: list[Request], draws: list[float]) -> None:
    """Handles the earliest pending item again and again until nothing is left (BUILD_SPEC section 5).

    world: the run. requests: the file's requests. draws: each one's boarding draw, in the same order.
    Two times within EPS are the same instant; there an elevator event comes before a request, and a
    request of the file before a retry. An item is handled at the later of its own time and the clock.
    Elevator events go by their own times, so an elevator event is never handled after its own time and
    the allocator's formulas stay exact (see _first_machine).
    """
    next_row = 0
    while True:
        t_event = min(machine.next_time for machine in world.machines)
        t_file = math.inf
        if next_row < len(requests):
            t_file = requests[next_row].time_s
        t_retry = math.inf
        if len(world.retries) > 0:
            t_retry = world.retries[0].t_req
        from_file = t_file <= t_retry + EPS
        t_ask = t_retry
        if from_file:
            t_ask = t_file
        if t_event == math.inf and t_ask == math.inf:
            return
        # A request is handled at the later of its own time and the clock, and an elevator event of that
        # instant comes first: so "the same instant" is measured from the time the request is handled.
        if t_event <= max(world.time_s, t_ask) + EPS:
            machine = _first_machine(world, t_event)
            world.time_s = max(world.time_s, machine.next_time)
            _elevator_event(world, machine)
            continue
        world.time_s = max(world.time_s, t_ask)
        if from_file:
            asked = requests[next_row]
            before = abs(asked.time_s - world.last_event_s)
            if before <= NEAR_TIE_S or abs(t_event - asked.time_s) <= NEAR_TIE_S:
                world.recording.near_ties += 1
            trip = Trip(0, asked.request_id, asked.request_id, asked.time_s, 0.0, asked.src, asked.dst)
            trip.draw = draws[next_row]
            next_row += 1
        else:
            trip = world.retries.pop(0)
        _request(world, trip)


def _first_machine(world: World, t_event: float) -> ElevatorMachine:
    """Returns the elevator whose own event is handled next.

    world: the run. t_event: the earliest event time of all elevators, in seconds.
    The earliest event goes first; exactly equal times go in config order. Events a hair apart (within
    EPS) do not go in config order: the later elevator would then be handled at the clock's time, after
    its own, and the allocator, whose model reckons with each elevator's own times, would be off by
    whole seconds at boarding std 0 (decided during the build, for Maor to confirm).
    """
    for machine in world.machines:
        if machine.next_time == t_event:
            return machine
    raise RunError(f"no elevator has an event at {t_event} s")


def _elevator_event(world: World, machine: ElevatorMachine) -> None:
    """Handles one elevator's own event at the clock's time; at a departure reports it and makes the retries.

    world: the run. machine: the elevator. Raises RunError when the elevator has more events since its last
    new passenger than a look-ahead copy may have, and when one passenger is left behind more often than
    there are requests in the file.
    """
    world.events += 1
    index = world.machines.index(machine)
    world.play_events[index] += 1
    if world.play_events[index] > world.play_limits[index]:  # its plan with no new passenger never ends
        raise RunError(
            f'the run did not end: elevator "{machine.model.id}" had more than {world.play_limits[index]} '
            f"events since its last new passenger; stopped at {world.time_s:.2f} s"
        )
    machine.on_event(world.time_s)
    world.last_event_s = world.time_s
    _collect(world, machine)
    if machine.departed:
        _report(world, machine)
        if world.settings.on_departure is not None:
            world.settings.on_departure(world, machine)
        for old in machine.released:  # in boarding order; each asks again now, with a new id (PLAN 6.3)
            attempt = old.attempt + 1
            if old.attempt > world.rows:  # each time, a full elevator took other passengers away instead
                raise RunError(
                    f'the run did not end: passenger "{old.first_id}" was left behind {old.attempt} times, '
                    f"more often than there are other passengers; stopped at {world.time_s:.2f} s"
                )
            new_id = f"{old.first_id}~{attempt}"
            while new_id in world.taken_ids:
                new_id = new_id + "~"
            world.taken_ids.add(new_id)
            again = Trip(
                0, new_id, old.first_id, old.t_first, world.time_s, old.src, old.dst, attempt, old.draw
            )
            world.retries.append(again)
        machine.released.clear()
        if world.settings.method == PARKING_METHOD and machine.phase == IDLE:
            _park(world, machine)


def _request(world: World, trip: Trip) -> None:
    """Sends one request at the clock's time: the reports, the question, the check, the assignment.

    world: the run. trip: the passenger who asks; it gets its number and its request time here.
    Raises RunError when the allocator fails or its answer breaks a rule.
    """
    now = world.time_s
    for machine in world.machines:
        _report(world, machine)
    trip.number = len(world.trips) + 1
    trip.t_req = now
    request = Request(trip.request_id, now, trip.src, trip.dst)
    answer = _tell(f'request "{trip.request_id}" at {now:.2f} s', world.allocator.allocate, request)
    chosen = _check_answer(world, request, answer)
    trip.elevator_id = chosen.model.id
    world.trips.append(trip)
    world.explains.append(None)
    world.predicts.append(None)
    chosen.assign(trip, now)
    _collect(world, chosen)
    # From here on the elevator plays like a look-ahead copy until its next new passenger, so it gets
    # the copy's guard (BUILD_SPEC 4.3); a guard over the whole run would stop a long, finite run.
    index = world.machines.index(chosen)
    world.play_events[index] = 0
    world.play_limits[index] = max_play_events(len(chosen.riders) + len(chosen.waiting) + len(chosen.left))
    if world.settings.ask_explain:
        world.explains[len(world.explains) - 1] = _tell("explain", world.allocator.explain)
    if world.settings.ask_predict:
        world.predicts[len(world.predicts) - 1] = _tell("predict", world.allocator.predict)
    if world.settings.on_response is not None:
        world.settings.on_response(world, trip)


def _park(world: World, machine: ElevatorMachine) -> None:
    """Asks the allocator where an elevator that just went idle should wait, and sends it there (D61).

    world: the run. machine: the idle elevator. An answer of None, or of the floor it stands at, keeps it
    where it is. Raises RunError for a floor this elevator does not stop at.
    """
    now = world.time_s
    floor = _tell(f'park "{machine.model.id}" at {now:.2f} s', world.allocator.park, machine.model.id, now)
    if floor is None or floor == machine.floor:
        return
    if not machine.model.serves(floor):
        raise RunError(f'the allocator parked "{machine.model.id}" at floor {floor}, where it does not stop')
    machine.park(floor, now)
    _collect(world, machine)
    world.recording.parkings += 1


def _report(world: World, machine: ElevatorMachine) -> None:
    """Sends the state of one elevator at the clock's time (BUILD_SPEC section 6).

    world: the run. machine: the elevator. The queue is the stop it is at or heads for, then its planned
    stops; persons counts a passenger from the start of boarding to the start of leaving.
    """
    now = world.time_s
    persons = len(machine.riders)
    queue = tuple(planned_stops(machine, MAX_QUEUE_REPORT))
    load_kg = persons * world.settings.passenger_weight_kg
    state = StateReport(machine.model.id, now, machine.reported_floor(now), queue, persons, load_kg)
    _tell(f'the state of "{machine.model.id}" at {now:.2f} s', world.allocator.report_state, state)


# ---------------------------------------------------------------------------
# HELPERS: checks and records
# ---------------------------------------------------------------------------


def _tell(what: str, call: Callable[..., Answer], *arguments: object) -> Answer:
    """Calls the allocator once and returns its answer; any failure becomes a RunError in plain words.

    what: what was sent, for the message. call: the allocator's method. arguments: what to pass to it.
    """
    try:
        return call(*arguments)
    except Exception as error:
        raise RunError(f"the allocator failed on {what}: {error}") from error


def _check_answer(world: World, request: Request, answer: object) -> ElevatorMachine:
    """Returns the elevator an answer names, after checking it (PLAN I1).

    world: the run. request: what was asked. answer: the id the allocator gave.
    Raises RunError for an unknown elevator, one that is out of service, and one that does not stop at
    both floors (contract rule 8).
    """
    start = f'the allocator answered request "{request.request_id}" with "{answer}"'
    for machine in world.machines:
        if machine.model.id != answer:
            continue
        if machine.model.id in world.settings.out_of_service:
            raise RunError(f"{start}, but that elevator is out of service")
        for floor in (request.src, request.dst):
            if not machine.model.serves(floor):
                raise RunError(f"{start}, but that elevator does not stop at floor {floor}")
        return machine
    raise RunError(f"{start}, but there is no such elevator in this building")


def _check_scenario(config: SimConfig, requests: list[Request], settings: RunSettings) -> None:
    """Refuses a scenario that cannot run, before anything is sent (BUILD_SPEC section 5).

    config: the building. requests: the request list. settings: our own settings.
    Raises RunError for an unknown elevator in out_of_service, an elevator that cannot carry one
    passenger, a request id used twice or with no room for a retry number, and a request that no
    elevator in service can serve.
    """
    # A retry id is the first id, "~" and the attempt, at most rows + 1 (_elevator_event stops the run
    # beyond it). It gets one more "~" only when a file id took the name, and that file id fits here
    # too, so every id ever sent stays within V7.
    longest = LIMIT_ID_BYTES - 1 - len(str(len(requests) + 1))
    elevators = config.building.elevators
    for name in settings.out_of_service:
        if all(elevator.id != name for elevator in elevators):
            raise RunError(
                f'the scenario takes "{name}" out of service, but the building has no such elevator'
            )
    for elevator in elevators:
        if elevator.max_weight_kg + EPS < settings.passenger_weight_kg:
            raise RunError(
                f'elevator "{elevator.id}" carries at most {elevator.max_weight_kg:g} kg, less than one '
                f"passenger of {settings.passenger_weight_kg:g} kg: nobody could ever board"
            )
    seen: set[str] = set()
    for request in requests:
        if request.request_id in seen:
            raise RunError(f'the request id "{request.request_id}" is used twice')
        size = len(request.request_id.encode("utf-8"))
        if size > longest:
            raise RunError(
                f'the request id "{request.request_id}" has {size} bytes; an id may have at most {longest} '
                f'bytes here, so that "~" and a retry number still fit in the allocator\'s {LIMIT_ID_BYTES}'
            )
        seen.add(request.request_id)
        served = False
        for elevator in elevators:
            if elevator.id not in settings.out_of_service:
                served = served or (elevator.serves(request.src) and elevator.serves(request.dst))
        if not served:
            raise RunError(
                f'request "{request.request_id}" (floor {request.src} to {request.dst}): '
                "no elevator that is in service stops at both floors"
            )


def _collect(world: World, machine: ElevatorMachine) -> None:
    """Moves what one elevator just reported into the recording: finished stops and track pieces.

    world: the run. machine: the elevator. Its passenger events are dropped: the times are on the trips.
    """
    for stop in machine.finished_stops:  # a StopRow is the machine's record with the elevator's id in front
        world.recording.stops.append(StopRow(machine.model.id, *astuple(stop)))
    world.recording.tracks[world.machines.index(machine)].extend(machine.segments)
    machine.finished_stops.clear()
    machine.segments.clear()
    machine.events.clear()


def _finish(world: World) -> Recording:
    """Closes the recording at the clock's time and returns it. world: the run, ended or stopped."""
    recording = world.recording
    recording.end_time_s = world.time_s
    for machine in world.machines:
        machine.close_segment(world.time_s)
        _collect(world, machine)
    for index, p in enumerate(world.trips):
        asked = (p.number, p.request_id, p.first_id, p.t_first, p.t_req, p.src, p.dst, p.elevator_id or "")
        times = (p.pickup_s, p.boarded_s, p.dropoff_s, p.exited_s, p.left_s)
        recording.passengers.append(PassengerRecord(*asked, *times, world.explains[index]))
    return recording
