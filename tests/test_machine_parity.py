"""Compares the elevator machine in C (allocator/core/machine.c) with sim/elevator_machine.py, bit for bit.

Both machines get the same script: one elevator, then passengers assigned at given times, each with its
own boarding time, and "run until" lines. allocator/tests/machine_trace.c prints every report of the C
machine; replay() below prints the same lines from the Python machine. Every line must be equal: the same
kind, passenger and floor, and every time equal bit for bit (BUILD_SPEC section 1 rule 7, check P6).
The scripts: the stored cases of BUILD_SPEC 4.5 and 300 seeded random ones. The C unit tests of the
machine (allocator/tests/test_machine.c, TC-ALC-501 and up) are run here too.

Run: python -m pytest tests/test_machine_parity.py
     EX3_SANITIZE=1 python -m pytest tests/test_machine_parity.py
"""

from __future__ import annotations

import ast
import functools
import math
import random
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

from sim import elevator_machine, motion
from sim.elevator_machine import ElevatorMachine, MachineError, PlayOverrun
from sim.model import ElevatorModel, Trip
from sim.motion import EPS
from tools import c_build

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
CORE_DIR = REPO_ROOT / "allocator" / "core"
C_TESTS_DIR = REPO_ROOT / "allocator" / "tests"
MACHINE_C = CORE_DIR / "machine.c"
MACHINE_H = CORE_DIR / "machine.h"
TRACE_C = C_TESTS_DIR / "machine_trace.c"
RUN_TIMEOUT_S = 300.0  # all scripts in one process; the sanitizers make it a few times slower
MAX_RUN_EVENTS = 100000  # events of one "run until" before it is called endless (as in machine_trace.c)
MAX_NUMBER = 400  # a script stops making retries here, well inside the 512 trips of the trace program
MAX_MAKER_EVENTS = 200000  # the script maker gives up after this many events instead of hanging
RANDOM_SCRIPTS = 300  # seeded random scripts, one elevator each
BOARDING_STDS = (0.0, 0.3, 1.0)  # spread of the boarding time, seconds (the three of check P1)
PERSON_LIMITS = (1, 2, 3, 4, 6, 13)  # small ones leave passengers behind
WEIGHT_LIMITS_KG = (250.0, 450.0, 630.0, 1000.0)  # max_weight_kg of a random elevator
PASSENGER_WEIGHTS_KG = (75.0, 80.0, 120.0)  # the weight of one passenger
LOWEST_FLOORS = (0, 0, -1, -3, 2)  # the bottom floor of a random building
DOOR_OPEN_CHOICES_S = (1.5, 2.0, 2.5)  # seconds
DOOR_CLOSE_CHOICES_S = (2.0, 2.5, 3.0)  # seconds
SPEED_CHOICES = (0.8, 1.0, 1.6, 2.5)  # floors per second
ACCEL_CHOICES = (0.3, 0.5, 0.8)  # floors per second squared
BOARDING_MEAN_CHOICES_S = (1.0, 1.2)  # seconds
BOARDING_MIN_S = 0.3  # the shortest boarding time, seconds
AT_EVENT_SHARE = 0.35  # this share of random requests comes at, or within 1e-9 s of, the next event
NEAR_EVENT_OFFSETS_S = (0.0, 0.0, EPS, -EPS, 0.5 * EPS, -0.5 * EPS)  # where "at the event" lands
LOBBY_SHARE = 0.4  # this share of random requests starts at the lowest floor, so that lines form
PHASE_NAMES = ("idle", "moving", "opening", "open", "closing")  # as machine_trace.c prints them
NOT_PORTED = {
    "reported_floor",
    "copy_for_look_ahead",
    "close_segment",
    "_enter",
    "planned_stops",
    "rest_to_rest_time",
    "park",  # parking (D61): only the simulator parks; the allocator's copies never do
    "end_parking",
    "nearest_brake_floor",
}  # Python functions of the simulator only: the state report, the track pieces, the copy (machine.h)
C_ONLY = {"machine_trip_src", "machine_trip_dst", "machine_trip_want", "say", "append"}  # C storage helpers
C_DEFINITION = re.compile(r"^(?:static\s+)?[A-Za-z_][\w\s\*]*?\b(\w+)\(")  # a function's first line, column 0
C_DEFINE = re.compile(r"^#define (\w+) (\S+)")
MATH_LIBS: tuple[str, ...] = () if c_build.IS_WINDOWS else ("m",)  # sqrt lives in libm with gcc and clang


# ---------------------------------------------------------------------------
# HELPERS: the script
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Elevator:
    """One elevator of a script. Times in seconds, speeds in floors per second, weights in kg.

    lowest: the floor that the C trip records count from (the building's lowest floor).
    floors: the floors it serves, sorted; requests use only these (skipped floors are allowed).
    """

    initial: int
    max_persons: int
    max_weight_kg: float
    door_open_s: float
    door_close_s: float
    v_max: float
    accel: float
    boarding_mean_s: float
    passenger_kg: float
    lowest: int
    floors: tuple[int, ...]

    def line(self) -> str:
        """Returns the script's first line for this elevator, every number written with repr."""
        words = [
            self.initial,
            self.max_persons,
            self.max_weight_kg,
            self.door_open_s,
            self.door_close_s,
            self.v_max,
            self.accel,
            self.boarding_mean_s,
            self.passenger_kg,
            self.lowest,
        ]
        return "elevator " + " ".join(repr(word) for word in words)


def python_machine(words: list[str]) -> ElevatorMachine:
    """Returns the Python machine for an "elevator" line, with each passenger's own boarding time.

    words: the line, split. The draw of a passenger is its boarding time, and the model's boarding time is
    0 + 1 * draw with a floor of 0, which is exactly the draw: the machine then uses the script's times.
    """
    model = ElevatorModel(
        id="E1",
        floors=(),
        initial_floor=int(words[1]),
        max_weight_kg=float(words[3]),
        max_persons=int(words[2]),
        door_open_s=float(words[4]),
        door_close_s=float(words[5]),
        v_max=float(words[6]),
        accel=float(words[7]),
        boarding_mean_s=0.0,
        boarding_std_s=1.0,
        boarding_min_s=0.0,
    )
    return ElevatorMachine(model, float(words[9]), True)


class ScriptMaker:
    """Writes a script while it runs a Python machine on it, so that requests can land on the machine's
    own event times. A passenger left behind asks again, as a new number, at the departure that releases
    them (the engine's retry, BUILD_SPEC section 5).

    lines: the script so far. now: the time of the last item, seconds. number: the last passenger number.
    at_event: how many requests came at exactly an event time; near_event: within 1e-9 s of one, not equal.
    released: how many passengers were released as left behind.
    """

    def __init__(self, elevator: Elevator) -> None:
        """Starts a script for one elevator. elevator: the elevator."""
        self.lines: list[str] = [elevator.line()]
        self.machine = python_machine(self.lines[0].split())
        self.now = 0.0
        self.number = 0
        self.events = 0
        self.at_event = 0
        self.near_event = 0
        self.released = 0
        self.event_times: list[float] = []

    def ask(self, time_s: float, src: int, dst: int, boarding_s: float, cut_s: float) -> None:
        """Runs the machine's events up to cut_s, then assigns one passenger at time_s (or now, if later).

        time_s: the request time, seconds. src, dst: floors. boarding_s: the passenger's own time, seconds.
        cut_s: the machine's events up to this time come first, seconds.
        """
        self.advance(cut_s)
        if time_s < self.now:
            time_s = self.now
        self._count(time_s)
        self._assign(time_s, src, dst, boarding_s)

    def advance(self, cut_s: float) -> None:
        """Runs the machine's events up to a time, one "run until" line per event, with the retries.

        cut_s: seconds; math.inf runs the plan to its end.
        """
        while self.machine.next_time < math.inf and self.machine.next_time <= cut_s:
            assert self.events < MAX_MAKER_EVENTS, "the script maker does not end"
            event_s = self.machine.next_time
            self.lines.append(f"run until {event_s!r}")
            self.machine.on_event(event_s)
            self.events += 1
            self.now = event_s
            self.event_times.append(event_s)
            released = list(self.machine.released)
            _clear(self.machine)
            for p in released:
                self.released += 1
                if self.number < MAX_NUMBER:
                    self._count(event_s)
                    self._assign(event_s, p.src, p.dst, p.draw)

    def finish(self) -> str:
        """Runs the plan to its end and returns the whole script."""
        self.advance(math.inf)
        self.lines.append("run until inf")
        return "\n".join(self.lines) + "\n"

    def _assign(self, time_s: float, src: int, dst: int, boarding_s: float) -> None:
        """Writes one assign line and assigns the passenger. time_s: seconds. src, dst: floors.
        boarding_s: seconds."""
        self.number += 1
        name = f"R{self.number}"
        self.lines.append(f"assign {self.number} {time_s!r} {src} {dst} {boarding_s!r}")
        trip = Trip(self.number, name, name, time_s, time_s, src, dst, draw=boarding_s)
        self.machine.assign(trip, time_s)
        _clear(self.machine)

    def _count(self, time_s: float) -> None:
        """Counts a request that lands on, or within EPS of, an event. time_s: the request, seconds."""
        for event_s in self.event_times[-3:]:
            if time_s == event_s:
                self.at_event += 1
                return
        for event_s in self.event_times[-3:]:
            if abs(time_s - event_s) <= EPS:
                self.near_event += 1
                return


def _clear(machine: ElevatorMachine) -> None:
    """Empties the report lists of a machine. machine: the machine."""
    machine.events.clear()
    machine.finished_stops.clear()
    machine.segments.clear()
    machine.released.clear()


def example_elevator(max_persons: int = 13) -> Elevator:
    """Returns E1 of contract/example.config.json. max_persons: its person limit."""
    return Elevator(0, max_persons, 1000.0, 2.0, 2.5, 0.8, 0.3, 1.2, 80.0, -2, tuple(range(-2, 21)))


def story(asks: list[tuple[float, int, int]], max_persons: int = 13) -> str:
    """Returns the script of a stored case on E1 alone, boarding std 0, driven as the engine drives it.

    asks: (time in seconds, src, dst) of each request, in time order. max_persons: E1's person limit.
    The elevator's events up to EPS after a request come first (BUILD_SPEC section 5).
    """
    maker = ScriptMaker(example_elevator(max_persons))
    for time_s, src, dst in asks:
        maker.ask(time_s, src, dst, 1.2, time_s + EPS)
    return maker.finish()


def stored_cases() -> dict[str, str]:
    """Returns the scripts of the stored cases of BUILD_SPEC 4.5, by name."""
    r1 = (3.10, 0, 7)
    three = [(1.00, 0, 5), (1.00, 0, 5), (1.00, 0, 5)]
    return {
        "contract_example": story([r1]),
        "doors_open": story([r1, (5.50, 0, 5)]),
        "doors_closing": story([r1, (7.00, 0, 5)]),
        "brake_12_55_from_3": story([(3.10, 0, 12), (12.55, 3, 9)]),
        "brake_12_56_from_3": story([(3.10, 0, 12), (12.56, 3, 9)]),
        "brake_11_50_from_3": story([(3.10, 0, 12), (11.50, 3, 9)]),
        "brake_11_50_from_2": story([(3.10, 0, 12), (11.50, 2, 9)]),
        "tie_boarding_ends": story([*three, (6.60, 0, 5)]),
        "tie_four_boarders": story([(3.10, 0, 5)] * 4 + [(9.90, 0, 5)]),
        "tie_doors_closed": story([*three, (9.10, 0, 5)]),
        "thirteen": story([(1.0 + 0.01 * (n - 1), 0, 5) for n in range(1, 14)]),
        "reopen_left_behind": story([(1.00, 0, 5), (1.01, 0, 5), (1.02, 0, 5), (6.00, 0, 5)], 2),
        "going_down": story([(3.10, 0, -2), (4.0, 12, 1), (5.0, 7, 3)]),
    }


def random_script(seed: int) -> tuple[str, ScriptMaker, Elevator, float]:
    """Returns one seeded random script, the maker that wrote it, its elevator and its boarding std.

    seed: the seed. 4 to 25 floors, sometimes below 0, sometimes with skipped floors; 3 to 40 passengers;
    small capacities; requests at, and within 1e-9 s of, the machine's own events.
    """
    rng = random.Random(seed)
    lowest = rng.choice(LOWEST_FLOORS)
    all_floors = list(range(lowest, lowest + rng.randint(4, 25)))
    floors = all_floors
    if rng.random() < 0.4:
        floors = sorted(rng.sample(all_floors, rng.randint(2, len(all_floors))))
    max_weight_kg = rng.choice(WEIGHT_LIMITS_KG)
    passenger_kg = rng.choice(PASSENGER_WEIGHTS_KG)
    if passenger_kg > max_weight_kg:
        passenger_kg = max_weight_kg  # somebody must always fit, or the retries never end
    mean_s = rng.choice(BOARDING_MEAN_CHOICES_S)
    std_s = BOARDING_STDS[seed % len(BOARDING_STDS)]
    elevator = Elevator(
        rng.choice(floors),
        rng.choice(PERSON_LIMITS),
        max_weight_kg,
        rng.choice(DOOR_OPEN_CHOICES_S),
        rng.choice(DOOR_CLOSE_CHOICES_S),
        rng.choice(SPEED_CHOICES),
        rng.choice(ACCEL_CHOICES),
        mean_s,
        passenger_kg,
        lowest,
        tuple(floors),
    )
    maker = ScriptMaker(elevator)
    clock = 0.0
    for _ in range(rng.randint(3, 40)):
        src = floors[0]
        if rng.random() >= LOBBY_SHARE:
            src = rng.choice(floors)
        dst = rng.choice([floor for floor in floors if floor != src])
        boarding_s = max(BOARDING_MIN_S, mean_s + std_s * rng.gauss(0.0, 1.0))
        if rng.random() < AT_EVENT_SHARE and maker.machine.next_time < math.inf:
            time_s = maker.machine.next_time + rng.choice(NEAR_EVENT_OFFSETS_S)
        else:
            time_s = clock + rng.choice((0.0, rng.uniform(0.0, 3.0), rng.uniform(0.0, 20.0)))
        if time_s < clock:
            time_s = clock
        clock = time_s
        maker.ask(time_s, src, dst, boarding_s, time_s + rng.choice((0.0, EPS)))
    return maker.finish(), maker, elevator, std_s


# ---------------------------------------------------------------------------
# HELPERS: the two machines
# ---------------------------------------------------------------------------


def replay(script: str) -> list[str]:
    """Runs a script on the Python machine and returns the lines machine_trace.c prints for it.

    script: one or more runs, as machine_trace.c reads them. Times are written with %.17g, as C does.
    """
    out: list[str] = []
    machine: ElevatorMachine | None = None
    trips: list[Trip] = []
    failed = False
    for raw in script.splitlines():
        words = raw.split()
        if words[0] == "elevator":
            if machine is not None:
                out.extend(_trip_lines(trips))
            machine = python_machine(words)
            trips = []
            failed = False
            out.append("BEGIN")
            continue
        if failed or machine is None:
            continue
        if words[0] == "assign":
            name = f"R{words[1]}"
            t_req = float(words[2])
            trip = Trip(
                int(words[1]), name, name, t_req, t_req, int(words[3]), int(words[4]), draw=float(words[5])
            )
            trips.append(trip)
            failed = _call(machine, out, functools.partial(machine.assign, trip, t_req))
        else:
            until = float(words[2])
            events = 0
            while not failed and machine.next_time < math.inf and machine.next_time <= until:
                if events >= MAX_RUN_EVENTS:
                    out.append("ERROR -3")
                    failed = True
                    break
                failed = _call(machine, out, functools.partial(machine.on_event, machine.next_time))
                events += 1
    if machine is not None:
        out.extend(_trip_lines(trips))
    return out


def _call(machine: ElevatorMachine, out: list[str], call: Callable[[], None]) -> bool:
    """Makes one machine call and adds its reports and the state after it to the output.

    machine: the machine. out: the lines so far. call: the call.
    Returns True when the machine refused (an ERROR line was added).
    """
    error = ""
    try:
        call()
    except PlayOverrun:
        error = "ERROR -3"
    except MachineError as refused:
        error = "ERROR -2" if "expects none" in str(refused) else "ERROR -1"
    for event in machine.events:
        out.append(f"{event.kind} {event.trip.number} {machine.floor} {event.time_s:.17g}")
    for stop in machine.finished_stops:
        times = (stop.arrive_s, stop.doors_open_s, stop.closing_start_s, stop.doors_closed_s)
        text = " ".join(f"{time_s:.17g}" for time_s in times)
        out.append(f"STOP {stop.floor} {text} {stop.exits} {stop.boardings} {stop.left_behind}")
    for p in machine.released:
        out.append(f"RELEASED {p.number} {machine.floor} {p.left_s:.17g}")
    _clear(machine)
    out.append(
        f"STATE {machine.phase} {machine.floor} {machine.dir} {machine.next_time:.17g} {len(machine.riders)} "
        f"{len(machine.waiting)} {len(machine.left)} {int(machine.departed)}"
    )
    if error:
        out.append(error)
        return True
    return False


def _trip_lines(trips: list[Trip]) -> list[str]:
    """Returns the TRIP lines of one run, in the order of the assigns. trips: its passengers."""
    lines: list[str] = []
    for p in trips:
        picked = p.pickup_s is not None
        dropped = p.dropoff_s is not None
        left = p.arrival_s is not None and p.pickup_s is None
        if picked:
            assert p.arrival_s == p.pickup_s, "the C record keeps one time for both"
        arrival = "-" if p.arrival_s is None else f"{p.arrival_s:.17g}"
        dropoff = "-" if p.dropoff_s is None else f"{p.dropoff_s:.17g}"
        lines.append(f"TRIP {p.number} {int(picked)} {int(dropped)} {int(left)} {arrival} {dropoff}")
    return lines


def trace_program() -> Path:
    """Builds machine_trace.c with machine.c (strict; the sanitizers when EX3_SANITIZE=1); returns it."""
    built = c_build.build([TRACE_C, MACHINE_C], "machine_trace", include_dirs=[CORE_DIR], libs=MATH_LIBS)
    return built.output


def run_c(script: str) -> list[str]:
    """Runs a script on the C machine and returns what machine_trace printed. script: the input."""
    done = subprocess.run(
        [str(trace_program())],
        input=script,
        capture_output=True,
        encoding="utf-8",
        timeout=RUN_TIMEOUT_S,
        check=False,
    )
    assert done.returncode == 0, f"machine_trace failed ({done.returncode}):\n{done.stderr}"
    return done.stdout.splitlines()


def same_line(c_line: str, py_line: str) -> bool:
    """Checks two printed lines: the same words, and every number the same double bit for bit.

    c_line: from C. py_line: from Python.
    """
    c_words = c_line.split()
    py_words = py_line.split()
    if len(c_words) != len(py_words):
        return False
    for c_word, py_word in zip(c_words, py_words, strict=True):
        if c_word == py_word:
            continue
        try:
            if float(c_word).hex() != float(py_word).hex():
                return False
        except ValueError:
            return False
    return True


def compare(names: list[str], scripts: list[str]) -> int:
    """Runs scripts on both machines in one go each and fails at the first line that differs.

    names: a name for each script, for the message. scripts: the scripts.
    Returns how many lines were compared.
    """
    c_lines = run_c("".join(scripts))
    py_lines = replay("".join(scripts))
    run = -1
    for index in range(max(len(c_lines), len(py_lines))):
        c_line = c_lines[index] if index < len(c_lines) else "(nothing)"
        py_line = py_lines[index] if index < len(py_lines) else "(nothing)"
        if py_line == "BEGIN":
            run += 1
        assert not c_line.startswith("ERROR") and not py_line.startswith("ERROR"), (
            f"{names[run]}: a machine refused: C {c_line!r}, Python {py_line!r}"
        )
        assert same_line(c_line, py_line), (
            f"{names[run]}, output line {index + 1}:\n  C:      {c_line}\n  Python: {py_line}\n"
            + "\n".join(py_lines[max(0, index - 6) : index])
        )
    return len(py_lines)


def c_functions() -> list[str]:
    """Returns the names of the functions defined in machine.c, in file order."""
    names: list[str] = []
    lines = MACHINE_C.read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        found = C_DEFINITION.match(line)
        if found is None:
            continue
        after = index
        while not lines[after].rstrip().endswith((")", ";")):
            after += 1  # a head that goes on over more lines
        if lines[after].rstrip().endswith(")") and lines[after + 1] == "{":
            names.append(found.group(1))
    return names


def python_functions() -> list[str]:
    """Returns the C names of the functions of motion.py and elevator_machine.py, in file order.

    A method of Leg gets "leg_", a method of ElevatorMachine "machine_", a leading "_" goes (machine.h).
    """
    names: list[str] = []
    for module, prefix in ((motion, "leg_"), (elevator_machine, "machine_")):
        tree = ast.parse(Path(str(module.__file__)).read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and node.name in ("Leg", "ElevatorMachine"):
                for item in node.body:
                    if isinstance(item, ast.FunctionDef) and item.name not in NOT_PORTED:
                        names.append(prefix + item.name.strip("_"))
            if isinstance(node, ast.FunctionDef) and node.name not in NOT_PORTED:
                names.append(node.name.lstrip("_"))
    return names


# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


def test_tc_x_20_the_c_machine_passes_its_unit_tests() -> None:
    """TC-X-20: allocator/tests/test_machine.c (TC-ALC-501 to 512) passes, built with the whole core."""
    sources = [C_TESTS_DIR / "test_machine.c", *sorted(CORE_DIR.glob("*.c"))]
    built = c_build.build(sources, "test_machine", include_dirs=[CORE_DIR, C_TESTS_DIR], libs=MATH_LIBS)
    done = subprocess.run(
        [str(built.output)], capture_output=True, encoding="utf-8", timeout=RUN_TIMEOUT_S, check=False
    )
    output = done.stdout + done.stderr
    print(output)
    assert done.returncode == 0, f"test_machine (built with {built.compiler.name}) failed:\n{output}"
    assert " 0 failed" in output


@pytest.mark.parametrize("name", sorted(stored_cases()))
def test_tc_x_21_the_stored_cases_are_equal_bit_for_bit(name: str) -> None:
    """TC-X-21: each stored case of BUILD_SPEC 4.5 gives the same events in C and in Python, bit for bit."""
    script = stored_cases()[name]
    assert compare([name], [script]) > 0


def test_tc_x_22_three_hundred_random_scripts_are_equal_bit_for_bit() -> None:
    """TC-X-22: 300 seeded random scripts give the same events in C and in Python, bit for bit."""
    names = [f"seed {seed}" for seed in range(RANDOM_SCRIPTS)]
    scripts = [random_script(seed)[0] for seed in range(RANDOM_SCRIPTS)]
    lines = compare(names, scripts)
    print(f"{RANDOM_SCRIPTS} scripts, {lines} lines equal")


def test_tc_x_23_the_random_scripts_reach_the_hard_cases() -> None:
    """TC-X-23: the random scripts do meet what they are for: left-behind passengers, requests at and
    within 1e-9 s of an event, negative and skipped floors, every boarding std, small capacities."""
    released = 0
    at_event = 0
    near_event = 0
    negative = 0
    skipped = 0
    stds: list[float] = []
    for seed in range(RANDOM_SCRIPTS):
        _, maker, elevator, std_s = random_script(seed)
        released += maker.released
        at_event += maker.at_event
        near_event += maker.near_event
        negative += int(elevator.floors[0] < 0)
        skipped += int(len(elevator.floors) < elevator.floors[-1] - elevator.floors[0] + 1)
        if std_s not in stds:
            stds.append(std_s)
    print(f"released {released}, at event {at_event}, near event {near_event}")
    print(f"negative floors {negative}, skipped floors {skipped}")
    assert released >= 50 and at_event >= 50 and near_event >= 50
    assert negative >= 20 and skipped >= 20
    assert stds == list(BOARDING_STDS)


def test_tc_x_24_machine_c_has_the_python_functions_in_the_same_order() -> None:
    """TC-X-24: machine.c defines the functions of motion.py and elevator_machine.py in their order,
    named as machine.h says, besides the simulator-only ones (NOT_PORTED) and its storage helpers (C_ONLY)."""
    c_names = [name for name in c_functions() if name not in C_ONLY]
    assert c_names == python_functions()


def test_tc_x_25_the_constants_are_the_same_in_both_languages() -> None:
    """TC-X-25: EPS, BRAKE_SLACK, TIE_BAND_S and the event guard are the same numbers in machine.h."""
    defines: dict[str, str] = {}
    for line in MACHINE_H.read_text(encoding="utf-8").splitlines():
        found = C_DEFINE.match(line)
        if found:
            defines[found.group(1)] = found.group(2)
    assert float(defines["EPS"]) == motion.EPS
    assert float(defines["BRAKE_SLACK"]) == motion.BRAKE_SLACK
    assert float(defines["TIE_BAND_S"]) == motion.TIE_BAND_S
    assert int(defines["PLAY_EVENTS_PER_TRIP"]) == elevator_machine.PLAY_EVENTS_PER_TRIP
    assert int(defines["PLAY_EVENTS_BASE"]) == elevator_machine.PLAY_EVENTS_BASE
    assert PHASE_NAMES == (
        elevator_machine.IDLE,
        elevator_machine.MOVING,
        elevator_machine.OPENING,
        elevator_machine.OPEN,
        elevator_machine.CLOSING,
    )
