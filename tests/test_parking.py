"""Tests of the third method, least_added_time_parking (D61): idle elevators park where calls come from.

The machine's parking leg (sim/elevator_machine.py), the allocator's choice of the floor (the twin; the C
core gives the same answers, TC-PARK-9), the engine that asks only under this method, and the gain.
The elevator is E1 of contract/example.config.json: door open 2.0 s, top speed 0.8, acceleration 0.3.

Run: python -m pytest tests/test_parking.py
"""

import json
import math
import statistics
from pathlib import Path

import helpers
import pytest
from test_elevator_machine import ask, fresh, near, ride_s

from allocator.twin.protocol import TwinAllocator  # a test may hold the twin; the simulator never does
from sim import engine, link
from sim import scenario as scenario_mod
from sim.elevator_machine import IDLE, MOVING, OPENING, MachineError, play_to_end

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = json.loads((REPO_ROOT / "contract" / "example.config.json").read_text(encoding="utf-8"))
PARKING = "least_added_time_parking"
LEAST = "least_added_time"
COMPARISON_STEP = 4  # TC-PARK-8 runs every 4th scenario of the comparison set: 10 of 40


def twin_line(twin: TwinAllocator, kind: str, body: object) -> dict[str, object]:
    """Sends one line to the twin and returns its parsed reply.

    twin: the allocator. kind, body: the message type and its body.
    """
    reply: dict[str, object] = json.loads(twin.handle_line(json.dumps({"type": kind, "body": body})))
    return reply


def started_twin(method: str) -> TwinAllocator:
    """Returns a twin with the contract's example building and a method."""
    twin = TwinAllocator()
    twin_line(twin, "config", EXAMPLE)
    twin_line(twin, "method", {"name": method})
    return twin


# ---------------------------------------------------------------------------
# TESTS: the machine
# ---------------------------------------------------------------------------


def test_tc_park_1_a_parked_elevator_arrives_with_closed_doors() -> None:
    """TC-PARK-1: a parking leg ends idle at its floor, with no stop and no door opening."""
    machine = fresh(initial_floor=6)
    machine.park(0, 1.0)
    assert machine.phase == MOVING and machine.parking is True
    assert machine.next_time == near(1.0 + ride_s(6))
    played = play_to_end(machine)
    assert played == 1
    assert (machine.phase, machine.floor, machine.parking, machine.next_time) == (IDLE, 0, False, math.inf)
    assert machine.finished_stops == []


def test_tc_park_2_park_is_refused_unless_idle_and_elsewhere() -> None:
    """TC-PARK-2: park needs an idle elevator, another floor, and a floor the elevator stops at."""
    machine = fresh(initial_floor=3)
    with pytest.raises(MachineError):
        machine.park(3, 0.0)
    with pytest.raises(MachineError):
        machine.park(999, 0.0)
    machine.assign(ask(1, 0.0, 5, 1), 0.0)
    with pytest.raises(MachineError):
        machine.park(0, 0.5)


def test_tc_park_3_a_passenger_ahead_turns_the_parking_into_service() -> None:
    """TC-PARK-3: going down to park, a call further down on the way becomes the next stop."""
    machine = fresh(initial_floor=8)
    machine.park(0, 0.0)
    p = ask(1, 3.0, 2, 5)
    machine.assign(p, 3.0)
    assert machine.parking is False and machine.leg is not None and machine.leg.target == 2
    play_to_end(machine)
    assert p.pickup_s is not None and p.dropoff_s is not None


def test_tc_park_4_a_passenger_behind_makes_it_stop_at_the_nearest_floor() -> None:
    """TC-PARK-4: a call behind the parking leg stops it at the nearest floor it can brake for, then turns."""
    machine = fresh(initial_floor=0)
    machine.park(9, 0.0)
    p = ask(1, 6.0, 0, 4)  # at 6 s it is near floor 3.2 at top speed: floor 0 lies behind it
    machine.assign(p, 6.0)
    assert machine.parking is True and machine.leg is not None
    stop = machine.leg.target
    assert 4 <= stop < 9
    machine.on_event(machine.next_time)
    assert machine.floor == stop and machine.phase == MOVING and machine.leg is not None
    assert machine.leg.target == 0
    play_to_end(machine)
    assert p.dropoff_s is not None


def test_tc_park_5_a_call_at_the_first_instant_is_served_from_where_it_stands() -> None:
    """TC-PARK-5: assigned at the very start of the parking leg, it stands and decides as from idle."""
    machine = fresh(initial_floor=2)
    machine.park(7, 1.0)
    machine.assign(ask(1, 1.0, 2, 6), 1.0)
    assert machine.parking is False and machine.phase == OPENING and machine.floor == 2


# ---------------------------------------------------------------------------
# TESTS: the allocator
# ---------------------------------------------------------------------------


def test_tc_park_6_the_floor_is_the_commonest_source_not_held_by_another() -> None:
    """TC-PARK-6: the twin parks at the most common source floor; a held floor goes to the next one.

    E2 of the example stops at 0 and 10 to 20 only, and stands at 10.
    """
    twin = started_twin(PARKING)
    for k, src in enumerate([15, 15, 15, 12, 12]):
        twin_line(twin, "request", {"request_id": f"R{k}", "time_s": float(k), "src": src, "dst": 0})
    first = twin_line(twin, "park", {"elevator_id": "E1", "time_s": 10.0})
    assert first == {"type": "park", "body": {"elevator_id": "E1", "floor": 15}}
    second = twin_line(twin, "park", {"elevator_id": "E2", "time_s": 10.0})
    assert second["body"] == {"elevator_id": "E2", "floor": 12}


def test_tc_park_7_other_methods_never_park_and_bad_bodies_are_refused() -> None:
    """TC-PARK-7: under least_added_time the answer is null; a wrong body is an error that changes nothing."""
    twin = started_twin(LEAST)
    twin_line(twin, "request", {"request_id": "R1", "time_s": 1.0, "src": 5, "dst": 0})
    stays = twin_line(twin, "park", {"elevator_id": "E2", "time_s": 2.0})
    assert stays["body"] == {"elevator_id": "E2", "floor": None}
    assert twin_line(twin, "park", {"elevator_id": "E2"})["type"] == "error"
    assert twin_line(twin, "park", {"elevator_id": "E9", "time_s": 3.0})["type"] == "error"
    assert twin_line(twin, "park", {"elevator_id": "E2", "time_s": 1.5})["type"] == "error"


# ---------------------------------------------------------------------------
# TESTS: the engine and the gain
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_tc_park_8_parking_is_faster_on_the_comparison_set() -> None:
    """TC-PARK-8: every passenger arrives, parking lowers the mean total time, other methods never park."""
    picked = scenario_mod.load_comparison_set()[::COMPARISON_STEP]
    means: dict[str, list[float]] = {LEAST: [], PARKING: []}
    for loaded in picked:
        for method in (LEAST, PARKING):
            allocator = link.WireAllocator(link.CallableTransport(TwinAllocator().handle_line))
            settings = scenario_mod.run_settings(loaded, method)
            run = engine.run(loaded.config, loaded.requests, settings, allocator)
            totals = [p.dropoff_s - p.t_first for p in run.passengers if p.dropoff_s is not None]
            assert len(totals) == len(loaded.requests)
            assert (run.parkings > 0) == (method == PARKING)
            means[method].append(statistics.mean(totals))
    assert statistics.mean(means[PARKING]) < statistics.mean(means[LEAST])


def test_tc_park_9_the_c_core_parks_like_the_twin() -> None:
    """TC-PARK-9: the C stand-in and the twin give the same output with parking, on two scenarios."""
    items = [scenario_mod.load_scenario(scenario_mod.SCENARIOS_DIR / "office_morning.scenario.json")]
    items.append(scenario_mod.load_scenario(scenario_mod.SCENARIOS_DIR / "check_7_floors.scenario.json"))
    if helpers.real_allocator() != helpers.REAL_STANDIN:
        pytest.skip("no C compiler on this PC")
    with link.launch_standin(link.STDIO) as process:
        c_allocator = link.WireAllocator(process.transport)
        for loaded in items:
            settings = scenario_mod.run_settings(loaded, PARKING)
            from_c = engine.run(loaded.config, loaded.requests, settings, c_allocator)
            twin = link.WireAllocator(link.CallableTransport(TwinAllocator().handle_line))
            from_twin = engine.run(loaded.config, loaded.requests, settings, twin)
            assert from_c.output_rows() == from_twin.output_rows()
            assert from_c.parkings == from_twin.parkings > 0
