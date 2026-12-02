"""Tests for sim/engine.py: the event loop, the state reports, the allocator calls and the retries.

Every run here goes through engine.run() with a scripted allocator of tests/helpers.py, so the test
decides every answer and the engine's own rules are what is measured (BUILD_SPEC sections 5 and 6).
The building is the contract's example with boarding std 0 unless a test says otherwise. E1 there:
door open 2.0 s, door close 2.5 s, boarding 1.2 s, top speed 0.8, acceleration 0.3, 13 persons, 1000 kg.
Each expected time is derived in a comment from these numbers and the travel formula of ride_s().

Run: python -m pytest tests/test_engine.py
"""

import ast
import copy
import json
import math
import random
from pathlib import Path

import helpers
import pytest

from sim import contract_io, engine
from sim.elevator_machine import ElevatorMachine, PlayOverrun
from sim.model import ASSIGN, DROPOFF, PICKUP, Request, SimConfig, StateReport, Trip
from sim.motion import EPS
from sim.recording import PassengerRecord, Recording

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
ANSWERS_PATH = REPO_ROOT / "tests" / "vectors" / "prototype_answers.json"  # the stored answers of check P5
OPEN_S = 2.0  # E1: seconds for the doors to open
CLOSE_S = 2.5  # E1: seconds for the doors to close
BOARD_S = 1.2  # E1: mean seconds for one passenger to get in or out
BOARD_STD_S = 0.3  # E1: the std of that time in the contract's example
BOARD_MIN_S = 0.3  # E1: the shortest boarding time
V = 0.8  # E1: top speed, floors per second
A = 0.3  # E1: acceleration and braking, floors per second squared
RAMP_S = V / A  # 2.6667 s from rest to top speed, and the same to brake
RAMP_FLOORS = V * V / (2.0 * A)  # 1.0667 floors covered while speeding up, and the same while braking
CLOSE = 1e-9  # two times this close, in seconds, are the same result of one derivation
EXAMPLE_SEED = 42  # the seed of the contract's example config
PROPERTY_SEEDS = (11, 12, 13, 14, 15, 16, 17, 18)  # fixed seeds of the random runs of this file

# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def ride_s(floors: float) -> float:
    """Returns E1's travel time from rest to rest, by the closed formula, written here on its own.

    floors: the distance, 0 or more.
    Long flight: speed up, cruise, brake = 2 * 2.6667 + (floors - 2 * 1.0667) / 0.8 seconds.
    Short flight (under 2.1333 floors): no cruise = 2 * sqrt(floors / 0.3) seconds.
    """
    if floors >= 2.0 * RAMP_FLOORS:
        return 2.0 * RAMP_S + (floors - 2.0 * RAMP_FLOORS) / V
    return 2.0 * math.sqrt(floors / A)


def near(seconds: float) -> object:
    """Returns a matcher for a time that equals a derived value. seconds: the derived value."""
    return pytest.approx(seconds, abs=CLOSE)


def play(
    requests: list[Request],
    allocator: helpers.ScriptedAllocator,
    config: SimConfig | None = None,
    settings: engine.RunSettings | None = None,
) -> Recording:
    """Runs the engine once and returns the recording.

    requests: the request list. allocator: who answers. config: the building; None is the contract's
    example with boarding std 0. settings: None is the default settings.
    """
    if config is None:
        config = helpers.example_config()
    if settings is None:
        settings = engine.RunSettings()
    return engine.run(config, requests, settings, allocator)


def trip(recording: Recording, request_id: str) -> PassengerRecord:
    """Returns the passenger record with one request id. recording: the run. request_id: the id."""
    found = [p for p in recording.passengers if p.id == request_id]
    assert len(found) == 1, f"{request_id}: {len(found)} records"
    return found[0]


def same_time(count: int, time_s: float, src: int, dst: int) -> list[Request]:
    """Returns `count` requests R1, R2, ... with the same time and floors. time_s: seconds."""
    return [helpers.ask(f"R{index + 1}", time_s, src, dst) for index in range(count)]


def thirteen() -> list[Request]:
    """Returns the 13 requests of BUILD_SPEC 4.5: R1 at 1.00 to R13 at 1.12, floor 0 to 5."""
    return [helpers.ask(f"R{index + 1}", (100 + index) / 100.0, 0, 5) for index in range(13)]


def split_reports(allocator: helpers.ScriptedAllocator, elevators: int) -> tuple[list[StateReport], int]:
    """Returns the departure reports of a run and the number of requests, read from the allocator's log.

    allocator: the allocator after the run. elevators: how many elevators the building has.
    The reports right before a request are checked here: one per elevator, in config order, all with the
    request's time. Every other report is a departure report.
    """
    assert allocator.config is not None
    ids = [elevator.id for elevator in allocator.config.building.elevators]
    calls = [(kind, what) for kind, what in allocator.calls if kind in ("state", "request")]
    departures: list[StateReport] = []
    requests = 0
    pending: list[StateReport] = []
    for _kind, what in calls:
        if isinstance(what, StateReport):
            pending.append(what)
            continue
        assert isinstance(what, Request)
        requests += 1
        before = pending[len(pending) - elevators :]
        assert [report.elevator_id for report in before] == ids, f"before {what.request_id}"
        assert all(report.time_s == what.time_s for report in before), f"before {what.request_id}"
        departures.extend(pending[: len(pending) - elevators])
        pending = []
    departures.extend(pending)
    return departures, requests


def twin_elevators() -> SimConfig:
    """Returns a building with two elevators that are both E1 of the example (ids E1 and E2), std 0."""
    raw = helpers.example_raw()
    first = raw["building"]["elevators"][0]
    first["boarding_time_s"]["std"] = 0.0
    second = copy.deepcopy(first)
    second["id"] = "E2"
    raw["building"]["elevators"] = [first, second]
    return contract_io.parse_config(raw)


def small_elevator(max_persons: int, boarding_std_s: float = 0.0) -> SimConfig:
    """Returns the example building with only E1, which takes `max_persons` passengers.

    max_persons: E1's limit. boarding_std_s: the std of its boarding time, seconds.
    """
    raw = helpers.example_raw()
    first = raw["building"]["elevators"][0]
    first["max_persons"] = max_persons
    first["boarding_time_s"]["std"] = boarding_std_s
    raw["building"]["elevators"] = [first]
    return contract_io.parse_config(raw)


# ---------------------------------------------------------------------------
# TESTS: the stored answers of BUILD_SPEC 4.5
# ---------------------------------------------------------------------------


def test_tc_eng_1_the_contract_example_comes_out_exactly() -> None:
    """TC-ENG-1: R1 at 3.10 from floor 0 to 7 gives ASSIGN 3.10, PICKUP 5.10, DROPOFF 22.2167 on E1."""
    allocator = helpers.FirstFit()
    recording = play([helpers.ask("R1", 3.10, 0, 7)], allocator)
    # doors open 3.1 + 2.0 = 5.1; R1 is in at 6.3; doors closed 8.8; 7 floors take 11.4167 s: 20.2167;
    # the doors are open at 22.2167, which prints as 22.22
    dropoff = 3.10 + OPEN_S + BOARD_S + CLOSE_S + ride_s(7) + OPEN_S
    rows = recording.output_rows()
    assert [(row.request_id, row.event, row.floor, row.elevator_id) for row in rows] == [
        ("R1", ASSIGN, 0, "E1"),
        ("R1", PICKUP, 0, "E1"),
        ("R1", DROPOFF, 7, "E1"),
    ]
    assert [row.time_s for row in rows] == [3.10, near(5.10), near(dropoff)]
    assert f"{rows[2].time_s:.2f}" == "22.22"
    assert dropoff == pytest.approx(22.2167, abs=0.0001)
    assert all((row.src, row.dst, row.number) == (0, 7, 1) for row in rows)
    assert recording.end_time_s == near(dropoff + BOARD_S + CLOSE_S)  # R1 is out, the doors are closed
    assert recording.retry_rows() == []


def test_tc_eng_2_the_allocator_hears_config_then_reports_then_the_request() -> None:
    """TC-ENG-2: the calls of the smallest run, in order; nothing else is sent."""
    allocator = helpers.FirstFit()
    play([helpers.ask("R1", 3.10, 0, 7)], allocator)
    # config; before R1 one report per elevator; R1; E1 leaves floor 0 at 8.8; E1 goes idle at floor 7; info
    assert allocator.kinds() == ["config", "state", "state", "request", "state", "state", "info"]
    assert allocator.requests() == [helpers.ask("R1", 3.10, 0, 7)]
    assert not allocator.closed  # whoever opened the allocator closes it; one board can serve two runs


def test_tc_eng_3_two_requests_with_the_second_forced_onto_e1() -> None:
    """TC-ENG-3: R1 at 3.10 (0 to 7) and R2 at 9.85 (0 to 12), both on E1: R2 pickup 39.33, drop-off 62.70."""
    requests = [helpers.ask("R1", 3.10, 0, 7), helpers.ask("R2", 9.85, 0, 12)]
    recording = play(requests, helpers.Always("E1"))
    # E1 left floor 0 at 8.8, so R2 waits for the way back. R1 is dropped at 22.2167 and is out at 23.4167;
    # doors closed 25.9167; 7 floors down: 37.3333; doors open 39.3333 = R2's PICKUP
    arrive_7 = 3.10 + OPEN_S + BOARD_S + CLOSE_S + ride_s(7)
    pickup = arrive_7 + OPEN_S + BOARD_S + CLOSE_S + ride_s(7) + OPEN_S
    # R2 is in at 40.5333; doors closed 43.0333; 12 floors take 17.6667 s: 60.7; doors open 62.7
    dropoff = pickup + BOARD_S + CLOSE_S + ride_s(12) + OPEN_S
    assert trip(recording, "R2").pickup_s == near(pickup)
    assert trip(recording, "R2").dropoff_s == near(dropoff)
    assert f"{pickup:.2f}" == "39.33"
    assert f"{dropoff:.2f}" == "62.70"
    assert trip(recording, "R1").dropoff_s == near(arrive_7 + OPEN_S)


def test_tc_eng_4_twelve_board_and_the_thirteenth_asks_again() -> None:
    """TC-ENG-4: 13 requests for E1: the stop opens at 3.00, 12 board, R13 asks again as R13~2 at 19.90."""
    recording = play(thirteen(), helpers.Always("E1"))
    # doors open 1.00 + 2.0 = 3.0; 12 passengers x 80 kg = 960 kg fit, the 13th would make 1040 kg > 1000
    # 12 x 1.2 s = 14.4 s: closing starts 17.4; closed 19.9: E1 leaves, and R13 asks again at that moment
    leave = 1.00 + OPEN_S + 12 * BOARD_S + CLOSE_S
    for index in range(12):
        assert trip(recording, f"R{index + 1}").pickup_s == near(3.0)
    first = recording.stops[0]
    assert (first.floor, first.off, first.on, first.left) == (0, 0, 12, 1)
    assert first.open_s == near(3.0)
    assert first.closed_s == near(leave)
    old = trip(recording, "R13")
    assert (old.elevator, old.pickup_s, old.dropoff_s) == ("E1", None, None)
    assert old.left_s == near(leave)
    new = trip(recording, "R13~2")
    assert (new.number, new.first_id, new.t_first, new.src, new.dst) == (14, "R13", 1.12, 0, 5)
    assert new.t_req == near(leave)
    assert f"{new.t_req:.2f}" == "19.90"
    # the old id keeps only its ASSIGN row; the new id gets all three
    events = [(row.request_id, row.event) for row in recording.output_rows()]
    assert [event for request_id, event in events if request_id == "R13"] == [ASSIGN]
    assert sorted(event for request_id, event in events if request_id == "R13~2") == [ASSIGN, DROPOFF, PICKUP]
    retries = recording.retry_rows()
    assert [(row.first_id, row.old_id, row.new_id) for row in retries] == [("R13", "R13", "R13~2")]
    assert retries[0].time_s == near(leave)
    # E1 was on its way when R13~2 came: it is picked up on the way back
    # 5 floors take 8.9167 s: 28.8167; open 30.8167; 12 leave: 45.2167; closed 47.7167;
    # down again: 56.6333; open 58.6333
    back = leave + ride_s(5) + OPEN_S + 12 * BOARD_S + CLOSE_S + ride_s(5) + OPEN_S
    assert new.pickup_s == near(back)
    assert new.dropoff_s == near(back + BOARD_S + CLOSE_S + ride_s(5) + OPEN_S)


def test_tc_eng_5_a_request_while_the_doors_are_open_is_picked_up_at_its_own_time() -> None:
    """TC-ENG-5: R1 at 3.10, R2 at 5.50 from the same floor while the doors are open: R2 pickup 5.50."""
    requests = [helpers.ask("R1", 3.10, 0, 7), helpers.ask("R2", 5.50, 0, 12)]
    recording = play(requests, helpers.Always("E1"))
    # the doors are open from 5.1; R1 is in the door until 6.3, then R2 until 7.5; PICKUP = max(5.1, 5.5)
    assert trip(recording, "R2").pickup_s == 5.50
    assert trip(recording, "R2").boarded_s == near(5.10 + 2 * BOARD_S)
    assert len([stop for stop in recording.stops if stop.floor == 0]) == 1


def test_tc_eng_6_a_request_while_the_doors_close_gets_a_new_opening() -> None:
    """TC-ENG-6: R1 at 3.10, R2 at 7.00 from the same floor while the doors close: R2 pickup 10.80."""
    requests = [helpers.ask("R1", 3.10, 0, 7), helpers.ask("R2", 7.00, 0, 12)]
    recording = play(requests, helpers.Always("E1"))
    # the doors close from 6.3 to 8.8 and finish closing; then they open again: 8.8 + 2.0 = 10.8
    assert trip(recording, "R2").pickup_s == near(3.10 + OPEN_S + BOARD_S + CLOSE_S + OPEN_S)
    assert f"{trip(recording, 'R2').pickup_s:.2f}" == "10.80"
    assert [stop.floor for stop in recording.stops[:2]] == [0, 0]  # a reopening is a stop of its own
    assert recording.stops[1].arrive_s == recording.stops[0].closed_s


@pytest.mark.parametrize(("src", "printed"), [(2, "49.33"), (3, "17.22")])
def test_tc_eng_7_a_floor_too_close_to_brake_for_waits_for_the_way_back(src: int, printed: str) -> None:
    """TC-ENG-7: E1 on its way from 0 to 12; at 11.50 floor 2 is too close to brake for, floor 3 is not."""
    requests = [helpers.ask("R1", 3.10, 0, 12), helpers.ask("R2", 11.50, src, 9)]
    recording = play(requests, helpers.Always("E1"))
    # E1 leaves at 8.8. At 11.5 it has moved 2.7 s: top speed since 2.6667 s, position 1.0667 + 0.8 * 0.0333
    # = 1.0933. It needs 1.0667 floors to stop: floor 2 is 0.9067 away (too close), floor 3 is 1.9067 away.
    position = RAMP_FLOORS + V * (11.50 - 8.80 - RAMP_S)
    if src == 3:
        # it cruises 1.9067 - 1.0667 floors at 0.8, then brakes for 2.6667 s: 15.2167; open 17.2167
        pickup = 11.50 + (3 - position - RAMP_FLOORS) / V + RAMP_S + OPEN_S
    else:
        # on to floor 12: 8.8 + 17.6667 = 26.4667; open 28.4667; R1 out 29.6667; closed 32.1667;
        # 10 floors down take 15.1667 s: 47.3333; open 49.3333
        pickup = 8.80 + ride_s(12) + OPEN_S + BOARD_S + CLOSE_S + ride_s(10) + OPEN_S
    assert trip(recording, "R2").pickup_s == near(pickup)
    assert f"{pickup:.2f}" == printed


def test_tc_eng_45_the_stored_prototype_answers_come_out_when_the_elevators_are_given() -> None:
    """TC-ENG-45: every stored scenario of check P5, with the stored elevator of each request as the script:
    the engine gives the stored PICKUP and DROPOFF of every passenger, to the last digit."""
    stored = json.loads(ANSWERS_PATH.read_text(encoding="utf-8"))
    trips = 0
    for scenario in stored["scenarios"]:
        raw = json.loads((REPO_ROOT / "scenarios" / scenario["config"]).read_text(encoding="utf-8"))
        for item in raw["building"]["elevators"]:
            item["boarding_time_s"]["std"] = scenario["boarding_std"]
        config = contract_io.parse_config(raw)
        requests = [helpers.ask(row[0], row[1], row[2], row[3]) for row in scenario["requests"]]
        for method, rows in scenario["answers"].items():
            recording = play(requests, helpers.Script([row[1] for row in rows]), config)
            got = [[p.id, p.elevator, p.pickup_s, p.dropoff_s] for p in recording.passengers]
            assert got == rows, f"{scenario['name']}, {method}"
            assert recording.near_ties == 0, scenario["name"]  # the stored scenarios stay away from ties
            trips += len(rows)
    assert trips > 400


# ---------------------------------------------------------------------------
# TESTS: the same instant (BUILD_SPEC section 5 and the tie cases of 4.5)
# ---------------------------------------------------------------------------


def test_tc_eng_8_a_request_at_the_instant_the_last_boarding_ends_meets_closing_doors() -> None:
    """TC-ENG-8: R1 to R3 at 1.00, R4 at 6.60: the doors start to close first; R4 pickup 11.10."""
    requests = same_time(3, 1.00, 0, 5) + [helpers.ask("R4", 6.60, 0, 5)]
    allocator = helpers.Always("E1")
    recording = play(requests, allocator)
    # doors open 3.0; three boardings end at 3.0 + 1.2 + 1.2 + 1.2 = 6.6000000000000005, a hair after 6.60.
    # The two are the same instant, so the elevator's event comes first: the doors start to close.
    # They finish at 9.1 and open again for R4: 9.1 + 2.0 = 11.1
    last_boarding = 3.0 + BOARD_S + BOARD_S + BOARD_S
    assert last_boarding > 6.60
    assert trip(recording, "R4").pickup_s == near(11.10)
    assert recording.stops[0].closing_s == last_boarding
    assert (recording.stops[0].on, recording.stops[1].on) == (3, 1)
    # the clock never goes back: R4 is handled at the event's time, and the allocator is told that time
    assert allocator.requests()[3].time_s == last_boarding
    assert trip(recording, "R4").t_req == last_boarding
    assert trip(recording, "R4").t_first == 6.60


def test_tc_eng_9_a_request_just_after_the_last_boarding_ends_meets_closing_doors() -> None:
    """TC-ENG-9: four boarders from 3.10 (the last ends at 9.899999999999999), R5 at 9.90: pickup 14.40."""
    requests = same_time(4, 3.10, 0, 5) + [helpers.ask("R5", 9.90, 0, 5)]
    recording = play(requests, helpers.Always("E1"))
    # doors open 5.1; four boardings end at 9.899999999999999, so the doors already close when R5 comes.
    # closed 12.4; open again 14.4
    assert recording.stops[0].closing_s < 9.90
    assert trip(recording, "R5").pickup_s == near(14.40)
    assert trip(recording, "R5").t_req == 9.90  # nothing held the clock: R5 is handled at its own time


def test_tc_eng_10_a_request_at_the_instant_the_doors_finish_closing_is_too_late() -> None:
    """TC-ENG-10: R1 to R3 at 1.00, R4 at 9.10 when the doors finish closing: E1 has left; next pass."""
    requests = same_time(3, 1.00, 0, 5) + [helpers.ask("R4", 9.10, 0, 5)]
    allocator = helpers.Always("E1")
    recording = play(requests, allocator)
    # the doors are closed at 6.6000000000000005 + 2.5 = 9.1 (a hair off), the same instant as R4.
    # The elevator's event comes first: it leaves. Its departure report is sent before R4's reports.
    leave = recording.stops[0].closed_s
    assert abs(leave - 9.10) <= EPS
    kinds_and_times = [
        (kind, what.time_s)
        for kind, what in allocator.calls
        if isinstance(what, (StateReport, Request)) and abs(what.time_s - 9.10) <= EPS
    ]
    assert [kind for kind, _ in kinds_and_times] == ["state", "state", "state", "request"]
    # 5 floors take 8.9167 s: 18.0167; open 20.0167; three leave: 23.6167; closed 26.1167;
    # down again: 35.0333; open 37.0333
    pickup = leave + ride_s(5) + OPEN_S + 3 * BOARD_S + CLOSE_S + ride_s(5) + OPEN_S
    assert trip(recording, "R4").pickup_s == near(pickup)
    assert f"{pickup:.2f}" == "37.03"
    assert len(recording.stops) == 4  # floor 0, floor 5, floor 0 for R4, floor 5: no reopening


@pytest.mark.parametrize(("time_s", "printed"), [(12.55, "17.22"), (12.56, "48.08")])
def test_tc_eng_11_the_last_moment_to_ask_for_a_stop_on_the_way(time_s: float, printed: str) -> None:
    """TC-ENG-11: E1 on its way from 0 to 12 since 8.80: floor 3 gets its stop at 12.55, not at 12.56."""
    requests = [helpers.ask("R1", 3.10, 0, 12), helpers.ask("R2", time_s, 3, 9)]
    recording = play(requests, helpers.Always("E1"))
    # at 12.55 E1 has moved 3.75 s: position 1.0667 + 0.8 * 1.0833 = 1.9333, exactly its braking distance
    # (1.0667) before floor 3: it brakes at once, 2.6667 s: 15.2167; doors open 17.2167.
    # at 12.56 it is 0.008 floors too far: on to floor 12 (26.4667); open 28.4667; R1 out 29.6667;
    # closed 32.1667; 9 floors down take 13.9167 s: 46.0833; doors open 48.0833
    if time_s == 12.55:
        pickup = 12.55 + RAMP_S + OPEN_S
    else:
        pickup = 8.80 + ride_s(12) + OPEN_S + BOARD_S + CLOSE_S + ride_s(9) + OPEN_S
    assert trip(recording, "R2").pickup_s == pytest.approx(pickup, abs=1e-6)
    assert f"{trip(recording, 'R2').pickup_s:.2f}" == printed


def test_tc_eng_12_elevator_events_of_one_instant_go_in_config_order() -> None:
    """TC-ENG-12: two equal elevators leave at the same instant: E1 reports first, whoever was asked first."""
    allocator = helpers.Script(["E2", "E1"])
    requests = [helpers.ask("R1", 1.00, 0, 5), helpers.ask("R2", 1.00, 0, 5)]
    recording = play(requests, allocator, twin_elevators())
    # both: doors open 3.0, in at 4.2, closed 6.7: two departures at exactly the same time
    departures, _ = split_reports(allocator, 2)
    assert [(report.elevator_id, report.time_s) for report in departures[:2]] == [
        ("E1", near(6.7)),
        ("E2", near(6.7)),
    ]
    assert departures[0].time_s == departures[1].time_s
    assert (trip(recording, "R1").elevator, trip(recording, "R2").elevator) == ("E2", "E1")


def test_tc_eng_46_elevator_events_a_hair_apart_go_by_time_each_at_its_own_time() -> None:
    """TC-ENG-46: E2's doors are open 0.0000000004 s before E1's: the earlier event goes first, though E1
    comes first in the config, and each elevator is handled at its own time, so no elevator's clock is
    shifted by another's (decided during the build; config order only for exactly equal times)."""
    allocator = helpers.Script(["E2", "E1"])
    hair = 1.0000000004
    requests = [helpers.ask("R1", 1.00, 0, 5), helpers.ask("R2", hair, 0, 5)]
    recording = play(requests, allocator, twin_elevators())
    # E2 (asked at 1.0) has its doors open at 3.0; E1 (asked a hair later) at 3.0000000004.
    assert trip(recording, "R1").pickup_s == 1.0 + OPEN_S
    assert trip(recording, "R2").pickup_s == hair + OPEN_S
    departures, _ = split_reports(allocator, 2)
    assert [report.elevator_id for report in departures[:2]] == ["E2", "E1"]
    assert departures[1].time_s - departures[0].time_s == pytest.approx(hair - 1.0, abs=1e-12)
    times = [what.time_s for _, what in allocator.calls if isinstance(what, (StateReport, Request))]
    assert all(later >= earlier for earlier, later in zip(times, times[1:], strict=False))


def test_tc_eng_13_a_request_of_the_file_comes_before_a_retry_of_the_same_instant() -> None:
    """TC-ENG-13: R14 of the file at 19.90, the instant R13 asks again: R14 is sent first."""
    requests = thirteen() + [helpers.ask("R14", 19.90, 0, 5)]
    allocator = helpers.Always("E1")
    recording = play(requests, allocator)
    # E1 leaves at 19.9 (TC-ENG-4): its event, its departure report, then R14 of the file, then the retry
    sent = [request.request_id for request in allocator.requests()]
    assert sent[13:] == ["R14", "R13~2"]
    assert (trip(recording, "R14").number, trip(recording, "R13~2").number) == (14, 15)
    # both asked at the same instant, so on the way back the order of sending decides who boards first
    assert trip(recording, "R14").t_req == trip(recording, "R13~2").t_req
    first_in = trip(recording, "R14").boarded_s
    second_in = trip(recording, "R13~2").boarded_s
    assert first_in is not None and second_in is not None and first_in < second_in


def test_tc_eng_14_the_times_told_to_the_allocator_never_go_back() -> None:
    """TC-ENG-14: over a busy random run every message carries a time not before the one before it."""
    for seed in PROPERTY_SEEDS:
        config, requests = helpers.random_scenario(seed, n_requests=40, boarding_std_s=0.3)
        allocator = helpers.FirstFit()
        play(requests, allocator, config)
        times = [what.time_s for _, what in allocator.calls if isinstance(what, (StateReport, Request))]
        assert len(times) > 3 * len(requests)
        assert all(later >= earlier for earlier, later in zip(times, times[1:], strict=False)), seed


# ---------------------------------------------------------------------------
# TESTS: state reports (BUILD_SPEC section 6)
# ---------------------------------------------------------------------------


def reports_story() -> tuple[helpers.Script, Recording]:
    """Runs the story of the report tests and returns the allocator and the recording.

    E1 serves R1 (3.10, 0 to 7) and R2 (7.00, 0 to 12; the doors reopen for it). Six more requests go to
    E2 at chosen moments; they only make the engine report E1's state at those moments.
    E1: doors open 5.1; R1 in 6.3; closed 8.8; open again 10.8; R2 in 12.0; closed 14.5 (departure);
    floor 7 at 14.5 + 11.4167 = 25.9167; open 27.9167; R1 out 29.1167; closed 31.6167 (departure);
    floor 12 at 31.6167 + 8.9167 = 40.5333; open 42.5333; R2 out 43.7333; closed 46.2333 (idle).
    """
    requests = [
        helpers.ask("R1", 3.10, 0, 7),
        helpers.ask("P1", 5.50, 10, 11),
        helpers.ask("R2", 7.00, 0, 12),
        helpers.ask("P2", 7.50, 10, 11),
        helpers.ask("P3", 9.00, 10, 11),
        helpers.ask("P4", 20.00, 10, 11),
        helpers.ask("P5", 28.50, 10, 11),
        helpers.ask("P6", 60.00, 10, 11),
    ]
    allocator = helpers.Script(["E1", "E2", "E1", "E2", "E2", "E2", "E2", "E2"])
    return allocator, play(requests, allocator)


def e1_before(allocator: helpers.ScriptedAllocator, request_id: str) -> StateReport:
    """Returns E1's report sent right before one request. allocator: after the run. request_id: which."""
    for index, (_kind, what) in enumerate(allocator.calls):
        if isinstance(what, Request) and what.request_id == request_id:
            report = allocator.calls[index - 2][1]
            assert isinstance(report, StateReport) and report.elevator_id == "E1"
            return report
    raise AssertionError(f"{request_id} was never sent")


def test_tc_eng_15_an_idle_elevator_reports_an_empty_queue() -> None:
    """TC-ENG-15: before the first request and after the last drop-off E1 is idle: queue [], nobody inside."""
    allocator, _ = reports_story()
    assert e1_before(allocator, "R1") == StateReport("E1", 3.10, 0, (), 0, 0.0)
    assert e1_before(allocator, "P6") == StateReport("E1", 60.00, 12, (), 0, 0.0)
    assert allocator.calls[2][1] == StateReport("E2", 3.10, 10, (), 0, 0.0)  # every elevator, in config order


def test_tc_eng_16_at_a_stop_the_stops_floor_heads_the_queue_also_across_a_reopening() -> None:
    """TC-ENG-16: doors open, closing with a late passenger, opening again: the head is always floor 0."""
    allocator, _ = reports_story()
    assert e1_before(allocator, "P1") == StateReport("E1", 5.50, 0, (0, 7), 1, 80.0)  # doors open, R1 boards
    assert e1_before(allocator, "R2") == StateReport("E1", 7.00, 0, (0, 7), 1, 80.0)  # doors closing
    assert e1_before(allocator, "P2") == StateReport("E1", 7.50, 0, (0, 7, 12), 1, 80.0)  # closing, R2 waits
    assert e1_before(allocator, "P3") == StateReport("E1", 9.00, 0, (0, 7, 12), 1, 80.0)  # opening again


def test_tc_eng_17_a_moving_elevator_reports_the_last_floor_passed_and_its_target_first() -> None:
    """TC-ENG-17: at 20.0 E1 is 5.5 s into its leg to floor 7: position 3.3333, so floor 3, queue 7, 12."""
    allocator, _ = reports_story()
    # 1.0667 floors while speeding up, then 0.8 * (5.5 - 2.6667) = 2.2667 floors: 3.3333
    assert e1_before(allocator, "P4") == StateReport("E1", 20.00, 3, (7, 12), 2, 160.0)


def test_tc_eng_18_persons_counts_from_the_start_of_boarding_to_the_start_of_leaving() -> None:
    """TC-ENG-18: R1 counts while it is still in the door getting in, and no more once it starts to leave."""
    allocator, _ = reports_story()
    assert e1_before(allocator, "P1").persons == 1  # 5.50: R1 started through the door at 5.1, is in at 6.3
    late = e1_before(allocator, "P5")  # 28.50: at floor 7, R1 started to leave at 27.9167, is out at 29.1167
    assert late == StateReport("E1", 28.50, 7, (7, 12), 1, 80.0)


def test_tc_eng_19_a_departure_report_is_sent_at_each_leg_from_a_stop_and_when_going_idle() -> None:
    """TC-ENG-19: E1 sends exactly three: leaving floor 0 (after the reopening), leaving 7, idle at 12."""
    allocator, recording = reports_story()
    departures, sent = split_reports(allocator, 2)
    assert sent == 8
    of_e1 = [report for report in departures if report.elevator_id == "E1"]
    leave_0 = 3.10 + OPEN_S + BOARD_S + CLOSE_S + OPEN_S + BOARD_S + CLOSE_S  # 14.5
    leave_7 = leave_0 + ride_s(7) + OPEN_S + BOARD_S + CLOSE_S  # 31.6167
    idle_12 = leave_7 + ride_s(5) + OPEN_S + BOARD_S + CLOSE_S  # 46.2333
    assert of_e1 == [
        StateReport("E1", near(leave_0), 0, (7, 12), 2, 160.0),  # type: ignore[arg-type]
        StateReport("E1", near(leave_7), 7, (12,), 1, 80.0),  # type: ignore[arg-type]
        StateReport("E1", near(idle_12), 12, (), 0, 0.0),  # type: ignore[arg-type]
    ]
    # nothing at 8.8, when the doors closed and opened again; nothing at an arrival
    stops_of_e1 = [stop for stop in recording.stops if stop.elevator == "E1"]
    assert [stop.floor for stop in stops_of_e1] == [0, 0, 7, 12]


@pytest.mark.parametrize("seed", PROPERTY_SEEDS)
def test_tc_eng_20_departure_reports_match_the_stops_of_a_busy_run(seed: int) -> None:
    """TC-ENG-20: per elevator, the departure reports are the door closings not followed by a reopening."""
    config, requests = helpers.random_scenario(
        seed, skip_floors=seed % 2 == 0, n_requests=40, boarding_std_s=0.3
    )
    allocator = helpers.FirstFit()
    recording = play(requests, allocator, config)
    departures, sent = split_reports(allocator, len(config.building.elevators))
    assert sent == len(recording.passengers)
    for elevator in config.building.elevators:
        stops = [stop for stop in recording.stops if stop.elevator == elevator.id]
        expected: list[tuple[float, int]] = []
        for index, stop in enumerate(stops):
            reopens = index + 1 < len(stops) and stops[index + 1].arrive_s == stop.closed_s
            if not reopens:
                expected.append((stop.closed_s, stop.floor))
        got = [(report.time_s, report.floor) for report in departures if report.elevator_id == elevator.id]
        assert got == expected, f"seed {seed}, {elevator.id}"
        for report in departures:
            if report.elevator_id == elevator.id:
                assert (
                    len(report.queue) == 0 or report.queue[0] != report.floor
                )  # moving or idle, never "at a stop"
                assert report.persons is not None and report.persons <= elevator.max_persons
                assert report.load_kg == report.persons * 80.0
                assert len(report.queue) <= engine.MAX_QUEUE_REPORT


def test_tc_eng_21_the_departure_report_comes_before_the_retries_of_that_instant() -> None:
    """TC-ENG-21: at 19.90 E1's departure report (12 inside, queue 5) is sent, then the reports for R13~2."""
    allocator = helpers.Always("E1")
    play(thirteen(), allocator)
    place = [
        index for index, (_kind, what) in enumerate(allocator.calls) if what == allocator.requests()[13]
    ][0]
    before = [what for _kind, what in allocator.calls[place - 3 : place]]
    leave = 1.00 + OPEN_S + 12 * BOARD_S + CLOSE_S
    assert before[0] == StateReport("E1", near(leave), 0, (5,), 12, 960.0)  # type: ignore[arg-type]
    assert isinstance(before[1], StateReport) and isinstance(before[2], StateReport)
    assert [before[1].elevator_id, before[2].elevator_id] == ["E1", "E2"]
    assert before[1].time_s == before[0].time_s
    assert allocator.requests()[13] == Request("R13~2", before[0].time_s, 0, 5)


def test_tc_eng_48_a_passenger_who_was_left_behind_is_not_counted_inside() -> None:
    """TC-ENG-48: while the full elevator closes its doors, R13 stands outside: persons is 12, load 960 kg."""
    requests = thirteen() + [helpers.ask("P1", 18.00, 10, 11)]
    allocator = helpers.Script(["E1"] * 13 + ["E2", "E1"])
    play(requests, allocator)
    # the doors close from 17.4 to 19.9; R13 asks again only at 19.9, so the plan from here is floor 0, then 5
    assert e1_before(allocator, "P1") == StateReport("E1", 18.00, 0, (0, 5), 12, 960.0)


def test_tc_eng_22_the_reported_queue_holds_at_most_32_floors() -> None:
    """TC-ENG-22: MAX_QUEUE_REPORT is 32, and a plan with more stops than that is cut to it."""
    assert engine.MAX_QUEUE_REPORT == 32
    raw = helpers.example_raw()
    raw["building"]["floors"] = {"min": 0, "max": 40}
    first = raw["building"]["elevators"][0]
    first["floors"] = {"min": 0, "max": 40}
    first["max_persons"] = 60
    first["max_weight_kg"] = 6000
    raw["building"]["elevators"] = [first]
    config = contract_io.parse_config(raw)
    requests = [helpers.ask(f"R{floor}", 1.00 + floor / 100.0, 0, floor) for floor in range(1, 41)]
    allocator = helpers.Always("E1")
    play(requests, allocator, config)
    # all 40 are inside only when the last one has started to board; the next report is the departure
    departure = [report for report in allocator.states() if report.persons == 40][0]
    assert (departure.floor, departure.queue) == (0, tuple(range(1, 33)))
    assert max(len(report.queue) for report in allocator.states()) == 32


# ---------------------------------------------------------------------------
# TESTS: retries and boarding draws
# ---------------------------------------------------------------------------


def test_tc_eng_23_a_passenger_left_behind_twice_gets_attempt_3_and_keeps_its_place_in_the_files() -> None:
    """TC-ENG-23: an elevator for one person and three passengers: R2~2, R3~2, then R3~3."""
    recording = play(same_time(3, 1.00, 0, 5), helpers.Always("E1"), small_elevator(1))
    # doors open 3.0; R1 in 4.2; R2 and R3 do not fit; closed 6.7: both ask again, in boarding order
    # floor 5 at 15.6167; open 17.6167; R1 out 18.8167; closed 21.3167; floor 0 at 30.2333; open 32.2333;
    # R2~2 in 33.4333; R3~2 does not fit; closed 35.9333: R3~3
    first_leave = 1.00 + OPEN_S + BOARD_S + CLOSE_S
    second_leave = first_leave + 2 * (ride_s(5) + OPEN_S + BOARD_S + CLOSE_S)
    assert [(p.number, p.id) for p in recording.passengers] == [
        (1, "R1"),
        (2, "R2"),
        (3, "R3"),
        (4, "R2~2"),
        (5, "R3~2"),
        (6, "R3~3"),
    ]
    rows = [(row.first_id, row.old_id, row.new_id) for row in recording.retry_rows()]
    assert rows == [("R2", "R2", "R2~2"), ("R3", "R3", "R3~2"), ("R3", "R3~2", "R3~3")]
    assert [row.time_s for row in recording.retry_rows()] == [
        near(first_leave),
        near(first_leave),
        near(second_leave),
    ]
    last = trip(recording, "R3~3")
    assert (last.first_id, last.t_first) == ("R3", 1.00)
    assert last.dropoff_s is not None
    assert [p.id for p in recording.passengers if p.dropoff_s is not None] == ["R1", "R2~2", "R3~3"]


def test_tc_eng_24_a_retry_id_that_is_taken_gets_one_more_tilde() -> None:
    """TC-ENG-24: the file already has a request named R13~2, so the retry of R13 is called R13~2~."""
    requests = thirteen()
    requests[0] = helpers.ask("R13~2", 1.00, 0, 5)
    recording = play(requests, helpers.Always("E1"))
    assert [(row.old_id, row.new_id) for row in recording.retry_rows()] == [("R13", "R13~2~")]
    assert trip(recording, "R13~2~").dropoff_s is not None
    assert trip(recording, "R13~2").number == 1


def test_tc_eng_25_each_row_of_the_file_gets_one_draw_in_file_order_and_a_retry_keeps_it() -> None:
    """TC-ENG-25: draws come from random.Random(seed).gauss(0, 1), one per file row, before the run."""
    rng = random.Random(EXAMPLE_SEED)
    draws = [rng.gauss(0.0, 1.0) for _ in range(3)]
    own = [max(BOARD_MIN_S, BOARD_S + BOARD_STD_S * draw) for draw in draws]
    assert len({round(seconds, 6) for seconds in own}) == 3  # three different times, so a mix-up shows
    recording = play(same_time(3, 1.00, 0, 5), helpers.Always("E1"), small_elevator(1, BOARD_STD_S))
    first = trip(recording, "R1")
    assert first.boarded_s == near(3.0 + own[0])  # alone at the open door from 3.0
    assert first.dropoff_s is not None and first.exited_s == near(
        first.dropoff_s + own[0]
    )  # the same time to leave
    second = trip(recording, "R2~2")
    third = trip(recording, "R3~3")
    assert second.pickup_s is not None and second.boarded_s == near(second.pickup_s + own[1])
    assert third.pickup_s is not None and third.boarded_s == near(third.pickup_s + own[2])


def test_tc_eng_26_boarding_std_0_makes_every_boarding_take_the_mean() -> None:
    """TC-ENG-26: with std 0 the draws change nothing: 1.2 s for everybody."""
    recording = play(same_time(2, 1.00, 0, 5), helpers.Always("E1"))
    assert trip(recording, "R1").boarded_s == near(3.0 + BOARD_S)
    assert trip(recording, "R2").boarded_s == near(3.0 + 2 * BOARD_S)


# ---------------------------------------------------------------------------
# TESTS: trouble (BUILD_SPEC section 5, PLAN I1)
# ---------------------------------------------------------------------------


def test_tc_eng_27_an_answer_that_names_an_unknown_elevator_stops_the_run() -> None:
    """TC-ENG-27: the allocator says E9; the run stops and says which request and which answer."""
    with pytest.raises(engine.RunError) as caught:
        play([helpers.ask("R1", 3.10, 0, 7)], helpers.Always("E9"))
    message = str(caught.value)
    assert '"R1"' in message and '"E9"' in message and "no such elevator" in message


@pytest.mark.parametrize(("src", "dst"), [(0, 7), (7, 0)])
def test_tc_eng_28_an_answer_that_names_an_elevator_which_skips_a_floor_stops_the_run(
    src: int, dst: int
) -> None:
    """TC-ENG-28: E2 does not stop at floor 7; answering E2 for a trip from or to floor 7 breaks rule 8."""
    with pytest.raises(engine.RunError) as caught:
        play([helpers.ask("R1", 3.10, src, dst)], helpers.Always("E2"))
    message = str(caught.value)
    assert '"R1"' in message and '"E2"' in message and "does not stop at floor 7" in message


def test_tc_eng_29_an_answer_that_names_an_elevator_out_of_service_stops_the_run() -> None:
    """TC-ENG-29: E1 is out for the whole run; answering E1 stops the run, though E2 could have served."""
    settings = engine.RunSettings(out_of_service=("E1",))
    with pytest.raises(engine.RunError) as caught:
        play([helpers.ask("R1", 3.10, 0, 12)], helpers.Always("E1"), settings=settings)
    message = str(caught.value)
    assert '"R1"' in message and '"E1"' in message and "out of service" in message


@pytest.mark.parametrize("fail_on", ["config", "method", "service", "state", "request", "explain"])
def test_tc_eng_30_an_allocator_that_fails_stops_the_run_with_its_own_words(fail_on: str) -> None:
    """TC-ENG-30: whatever call fails, the run ends with a RunError that says what was asked and what came."""
    settings = engine.RunSettings(out_of_service=("E2",), method="nearest_elevator", ask_explain=True)
    with pytest.raises(engine.RunError) as caught:
        play([helpers.ask("R1", 3.10, 0, 7)], helpers.Failing(fail_on), settings=settings)
    message = str(caught.value)
    assert f"no answer to {fail_on} within 5 s" in message
    assert "allocator" in message


def test_tc_eng_31_a_run_that_stops_keeps_what_happened_until_then() -> None:
    """TC-ENG-31: the allocator fails on the third request; the error carries the run of the first two."""
    requests = [helpers.ask("R1", 3.10, 0, 7), helpers.ask("R2", 5.50, 0, 12), helpers.ask("R3", 30.00, 0, 3)]
    with pytest.raises(engine.RunError) as caught:
        play(requests, helpers.Failing("request", at=3))
    partial = caught.value.recording
    assert partial is not None
    assert [p.id for p in partial.passengers] == ["R1", "R2"]
    assert partial.end_time_s == 30.00
    assert trip(partial, "R1").dropoff_s == near(3.10 + OPEN_S + 2 * BOARD_S + CLOSE_S + ride_s(7) + OPEN_S)
    assert '"R3"' in str(caught.value)


def test_tc_eng_32_a_scenario_whose_request_no_working_elevator_can_serve_is_refused_before_the_run() -> None:
    """TC-ENG-32: E1 is out of service and only E1 stops at floor 7: refused, and nothing is sent."""
    allocator = helpers.FirstFit()
    settings = engine.RunSettings(out_of_service=("E1",))
    requests = [helpers.ask("R1", 3.10, 0, 12), helpers.ask("R2", 4.00, 0, 7)]
    with pytest.raises(engine.RunError) as caught:
        play(requests, allocator, settings=settings)
    assert '"R2"' in str(caught.value) and "in service" in str(caught.value)
    assert allocator.calls == []
    assert caught.value.recording is None


def test_tc_eng_33_an_unknown_elevator_in_the_out_of_service_list_is_refused() -> None:
    """TC-ENG-33: the scenario switches off E7, which the building does not have."""
    allocator = helpers.FirstFit()
    with pytest.raises(engine.RunError, match='"E7"'):
        play([helpers.ask("R1", 3.10, 0, 12)], allocator, settings=engine.RunSettings(out_of_service=("E7",)))
    assert allocator.calls == []


def test_tc_eng_34_an_elevator_too_weak_for_one_passenger_is_refused() -> None:
    """TC-ENG-34: passengers of 1001 kg and E1 carries 1000 kg: nobody could ever board; refused at once."""
    allocator = helpers.FirstFit()
    settings = engine.RunSettings(passenger_weight_kg=1001.0)
    with pytest.raises(engine.RunError) as caught:
        play([helpers.ask("R1", 3.10, 0, 12)], allocator, settings=settings)
    assert '"E1"' in str(caught.value) and "1001" in str(caught.value)
    assert allocator.calls == []
    # exactly 1000 kg still fits: one passenger at a time
    exact = play([helpers.ask("R1", 3.10, 0, 7)], helpers.FirstFit(), settings=engine.RunSettings(1000.0))
    assert trip(exact, "R1").dropoff_s is not None


def test_tc_eng_35_the_same_request_id_twice_is_refused() -> None:
    """TC-ENG-35: two requests named R1: refused before the run, because ids link the output rows."""
    with pytest.raises(engine.RunError, match='"R1"'):
        play([helpers.ask("R1", 3.10, 0, 7), helpers.ask("R1", 4.00, 0, 7)], helpers.FirstFit())


# ---------------------------------------------------------------------------
# TESTS: settings and hooks
# ---------------------------------------------------------------------------


def test_tc_eng_36_service_is_sent_right_after_config_and_the_method_between_them() -> None:
    """TC-ENG-36: config, method, one service message per elevator that is out, then the run."""
    allocator = helpers.FirstFit()
    settings = engine.RunSettings(out_of_service=("E2",), method="nearest_elevator")
    recording = play([helpers.ask("R1", 3.10, 0, 7)], allocator, settings=settings)
    assert allocator.calls[1:3] == [("method", "nearest_elevator"), ("service", ("E2", 0.0, False))]
    assert allocator.kinds()[:4] == ["config", "method", "service", "state"]
    assert recording.method == "nearest_elevator"
    assert [(item.id, item.in_service) for item in recording.elevators] == [("E1", True), ("E2", False)]


def test_tc_eng_37_passenger_weight_decides_who_fits_and_the_reported_load() -> None:
    """TC-ENG-37: at 120 kg only 8 passengers fit in E1 (8 x 120 = 960 kg), and the report says 960 kg."""
    allocator = helpers.Always("E1")
    recording = play(thirteen(), allocator, settings=engine.RunSettings(passenger_weight_kg=120.0))
    first = recording.stops[0]
    assert (first.on, first.left) == (8, 5)
    departures, _ = split_reports(allocator, 2)
    assert (departures[0].persons, departures[0].load_kg) == (8, 960.0)


def test_tc_eng_38_explain_is_asked_after_each_response_only_when_switched_on() -> None:
    """TC-ENG-38: off by default; switched on, each passenger's record holds the allocator's explanation."""
    requests = [helpers.ask("R1", 3.10, 0, 7), helpers.ask("R2", 5.50, 0, 12)]
    quiet = helpers.FirstFit()
    silent = play(requests, quiet)
    assert "explain" not in quiet.kinds() and "predict" not in quiet.kinds()
    assert [p.explain for p in silent.passengers] == [None, None]
    talking = helpers.FirstFit()
    talking.explains = True
    recording = play(requests, talking, settings=engine.RunSettings(ask_explain=True))
    assert [p.explain for p in recording.passengers] == [{"number": 1}, {"number": 2}]
    kinds = talking.kinds()
    assert [kinds[index + 1] for index, kind in enumerate(kinds) if kind == "request"] == [
        "explain",
        "explain",
    ]


def test_tc_eng_39_the_hooks_see_the_world_after_each_response_and_each_departure() -> None:
    """TC-ENG-39: on_response gets the passenger just assigned; on_departure the elevator that just left."""
    responses: list[tuple[float, str, int]] = []
    departures: list[tuple[float, str, int, int]] = []

    def on_response(world: engine.World, passenger: Trip) -> None:
        """Notes the time, the id, and how many passengers wait for the assigned elevator."""
        machine = world.machines[0]
        responses.append((world.time_s, passenger.request_id, len(machine.waiting)))

    def on_departure(world: engine.World, machine: ElevatorMachine) -> None:
        """Notes the time, the elevator, how many ride, and how many were just released."""
        departures.append((world.time_s, machine.model.id, len(machine.riders), len(machine.released)))
        report = allocator.calls[-1][1]  # the departure report was sent just before this call
        assert isinstance(report, StateReport)
        assert (report.elevator_id, report.time_s) == (machine.model.id, world.time_s)

    allocator = helpers.Always("E1")
    settings = engine.RunSettings(on_response=on_response, on_departure=on_departure)
    play(thirteen(), allocator, settings=settings)
    assert responses[0] == (1.00, "R1", 1)
    assert responses[12] == (1.12, "R13", 13)
    assert responses[13][1:] == ("R13~2", 1)
    leave = 1.00 + OPEN_S + 12 * BOARD_S + CLOSE_S
    assert departures[0] == (near(leave), "E1", 12, 1)  # R13 is released, not yet sent again
    assert [name for _, name, _, _ in departures] == ["E1", "E1", "E1", "E1"]
    assert departures[3][2:] == (0, 0)  # idle at the end


def test_tc_eng_40_near_ties_counts_file_requests_at_the_instant_of_an_elevator_event() -> None:
    """TC-ENG-40: a request within 0.000001 s of an elevator event is counted; others and retries are not."""
    assert engine.NEAR_TIE_S == 1e-6
    calm = play([helpers.ask("R1", 3.10, 0, 7), helpers.ask("R2", 5.50, 0, 12)], helpers.Always("E1"))
    assert calm.near_ties == 0
    at_event = play(same_time(3, 1.00, 0, 5) + [helpers.ask("R4", 6.60, 0, 5)], helpers.Always("E1"))
    assert at_event.near_ties == 1  # R4 at the instant the last boarding ends (TC-ENG-8)
    before_event = play(
        [helpers.ask("R1", 3.10, 0, 7), helpers.ask("R2", 5.0999995, 0, 12)], helpers.Always("E1")
    )
    assert before_event.near_ties == 1  # 0.0000005 s before the doors are open at 5.1
    assert play(thirteen(), helpers.Always("E1")).near_ties == 0  # the retry at 19.90 is not a file request


def test_tc_eng_41_a_run_with_no_requests_ends_at_time_0_with_everybody_idle() -> None:
    """TC-ENG-41: nothing to do: config and info are sent, the recording is empty."""
    allocator = helpers.FirstFit()
    recording = play([], allocator)
    assert allocator.kinds() == ["config", "info"]
    assert (recording.end_time_s, recording.passengers, recording.stops) == (0.0, [], [])


def test_tc_eng_42_the_recording_says_what_the_allocator_says_about_itself() -> None:
    """TC-ENG-42: the engine asks info once, at the end, and keeps the answer; names come from settings."""
    title = {"he": "\u05d9\u05d3\u05e0\u05d9", "en": "By hand"}  # a Hebrew word, written as escapes
    settings = engine.RunSettings(scenario_name="byhand", scenario_title=title)
    recording = play([helpers.ask("R1", 3.10, 0, 7)], helpers.FirstFit(), settings=settings)
    assert recording.allocator_info == {"core": 0, "build": "scripted"}
    assert (recording.scenario_name, recording.scenario_title) == ("byhand", title)
    assert (recording.building_name, recording.lobby_floor) == ("Ariel Tower", 0)
    assert recording.floors == tuple(range(-2, 21))


def test_tc_eng_43_the_engine_knows_nothing_of_the_page_or_of_any_allocator_code() -> None:
    """TC-ENG-43: sim/engine.py and sim/recording.py import only the standard library and sim modules."""
    allowed = {"sim", "dataclasses", "math", "random", "typing", "collections", "json", "csv", "pathlib"}
    for name in ("engine.py", "recording.py"):
        tree = ast.parse((REPO_ROOT / "sim" / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            modules: list[str] = []
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            if isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            for module in modules:
                assert module.split(".")[0] in allowed, f"sim/{name} imports {module}"
                assert not module.startswith(("web", "allocator", "sim.link", "sim.page")), (
                    f"sim/{name}: {module}"
                )


def test_tc_eng_44_a_run_that_never_ends_is_stopped_by_the_event_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TC-ENG-44: with the guard set to almost nothing, a normal run trips it and says so in plain words."""
    monkeypatch.setattr(engine, "max_play_events", lambda trips: 3)
    with pytest.raises(engine.RunError, match="did not end"):
        play([helpers.ask("R1", 3.10, 0, 7)], helpers.FirstFit())


def test_tc_eng_47_a_broken_rule_inside_an_elevator_stops_the_run_in_plain_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TC-ENG-47: an elevator's plan that does not end (PlayOverrun) becomes a RunError with the recording."""
    calls: list[int] = []

    def overrun(machine: ElevatorMachine, limit: int) -> list[int]:
        """Works three times like a quiet elevator, then fails as a plan that never ends would."""
        calls.append(limit)
        if len(calls) > 3:
            raise PlayOverrun(f"elevator {machine.model.id}: its plan did not end after 72 events")
        return []

    monkeypatch.setattr(engine, "planned_stops", overrun)
    with pytest.raises(engine.RunError) as caught:
        play([helpers.ask("R1", 3.10, 0, 7), helpers.ask("R2", 4.00, 0, 12)], helpers.FirstFit())
    message = str(caught.value)
    assert "the run was stopped at 4.00 s" in message and "its plan did not end after 72 events" in message
    assert caught.value.recording is not None
    assert [p.id for p in caught.value.recording.passengers] == ["R1"]


def test_tc_eng_49_a_passenger_who_is_left_behind_again_and_again_stops_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TC-ENG-49: an elevator that never has room would make R1 ask forever; the run stops and says so."""
    asked: list[int] = []

    def never(machine: ElevatorMachine) -> bool:
        """Says "no room" every time; fails the test instead of running forever if the engine goes on."""
        asked.append(1)
        assert len(asked) < 50, f"elevator {machine.model.id} was asked for room 50 times: the run goes on"
        return False

    monkeypatch.setattr(ElevatorMachine, "has_room", never)
    with pytest.raises(engine.RunError) as caught:
        play([helpers.ask("R1", 3.10, 0, 7)], helpers.FirstFit())
    message = str(caught.value)
    assert "did not end" in message and '"R1"' in message and "left behind 2 times" in message
    assert caught.value.recording is not None
    assert [p.id for p in caught.value.recording.passengers] == ["R1", "R1~2"]


def test_tc_eng_50_many_empty_stops_do_not_trip_the_event_guard() -> None:
    """TC-ENG-50: 40 cycles, each with an empty stop (P4 allows it), end normally: the guard does not fire.

    Each cycle k: D_k at 300 (k + 1) s from floor 10 to 0, and U_k from floor 11 to 12 one second after
    E1 reaches floor 10. U_k arrives while the doors open, so the next leg turns up and nobody boards at
    that stop. That is 19 events for 2 trips; a guard of 8 per trip over the whole run stopped it.
    """
    cycles = 40  # enough empty stops to use up the 64 spare events of a guard that never resets
    requests: list[Request] = []
    for k in range(cycles):
        start = 300.0 * (k + 1)
        requests.append(helpers.ask(f"D{k}", start, 10, 0))
        requests.append(helpers.ask(f"U{k}", start + ride_s(10.0) + 1.0, 11, 12))
    recording = play(requests, helpers.Always("E1"), config=helpers.example_config(only=("E1",)))
    empty = [stop for stop in recording.stops if stop.off + stop.on + stop.left == 0]
    assert len(empty) == cycles
    assert all(stop.floor == 10 for stop in empty)
    assert len(recording.passengers) == 2 * cycles
    assert all(p.dropoff_s is not None for p in recording.passengers)


def test_tc_eng_51_the_event_guard_counts_each_elevator_from_its_last_new_passenger(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TC-ENG-51: the guard is the look-ahead guard (BUILD_SPEC 4.3), counted per elevator from its last
    new passenger, with that elevator's open trips. Each trip here takes 7 events (open, board, close,
    arrive, open, leave, close). A guard of trips + 6 lets each pass; over the whole run (14 events for
    2 trips, limit 8) it would not. A guard of trips + 5 stops the first trip at its 7th event."""
    requests = [helpers.ask("R1", 3.10, 0, 7), helpers.ask("R2", 100.0, 7, 0)]
    config = helpers.example_config(only=("E1",))
    seen: list[int] = []

    def tight(trips: int) -> int:
        """Allows 6 events plus one per open trip, and notes each limit asked for."""
        seen.append(trips)
        return trips + 6

    monkeypatch.setattr(engine, "max_play_events", tight)
    play(requests, helpers.Always("E1"), config=config)
    assert seen == [0, 1, 1]  # at the start, then once per new passenger with its elevator's open trips
    monkeypatch.setattr(engine, "max_play_events", lambda trips: trips + 5)
    with pytest.raises(engine.RunError, match='elevator "E1" had more than 6 events'):
        play(requests, helpers.Always("E1"), config=config)


def test_tc_eng_52_a_request_id_with_no_room_for_a_retry_number_is_refused_before_the_run() -> None:
    """TC-ENG-52: a retry id is the first id, "~" and the attempt (V7: at most 31 bytes). With 2 rows the
    attempt is at most 3, so a first id may have 29 bytes; 30 bytes are refused up front, in plain words."""
    config = small_elevator(1)
    longest = "P" * 29
    recording = play(
        [helpers.ask("R1", 1.0, 0, 5), helpers.ask(longest, 1.0, 0, 5)], helpers.Always("E1"), config
    )
    retry = trip(recording, longest + "~2")
    assert len(retry.id.encode("utf-8")) == 31 and retry.dropoff_s is not None
    too_long = "P" * 30
    with pytest.raises(engine.RunError) as caught:
        play([helpers.ask("R1", 1.0, 0, 5), helpers.ask(too_long, 1.0, 0, 5)], helpers.Always("E1"), config)
    assert caught.value.recording is None
    assert f'"{too_long}" has 30 bytes' in str(caught.value) and "at most 29 bytes" in str(caught.value)
    wide = "א" * 15  # 15 Hebrew letters: 15 characters, but 30 bytes in UTF-8
    with pytest.raises(engine.RunError, match="has 30 bytes"):
        play([helpers.ask(wide, 1.0, 0, 5)], helpers.Always("E1"), config)


def test_tc_eng_53_left_behind_counts_per_passenger_so_a_small_crowd_ends_normally() -> None:
    """TC-ENG-53: E1 for 1 person, R1 to R4 at 1.00 from floor 0: 6 retries for 4 rows, a finite run.

    The guard of TC-ENG-49 stops a passenger left behind more often than the file has rows; it does not
    count all passengers together (that would stop this run). BUILD_SPEC 4.3 says "in all": reported.
    """
    recording = play(same_time(4, 1.0, 0, 5), helpers.Always("E1"), small_elevator(1))
    ids = [p.id for p in recording.passengers]
    assert ids == ["R1", "R2", "R3", "R4", "R2~2", "R3~2", "R4~2", "R3~3", "R4~3", "R4~4"]
    arrived = [p.id for p in recording.passengers if p.dropoff_s is not None]
    assert arrived == ["R1", "R2~2", "R3~3", "R4~4"]


class Forecaster(helpers.FirstFit):
    """FirstFit that also answers `predict` with the number of the last request, as a forecast stand-in."""

    def predict(self) -> object | None:
        """Returns {"number": n}, n the count of requests so far."""
        self.calls.append(("predict", None))
        return {"number": len(self.requests())}


def test_tc_eng_54_predict_is_asked_right_after_explain_only_when_switched_on() -> None:
    """TC-ENG-54: BUILD_SPEC 5: when switched on, `explain` and `predict` come right after the response;
    the engine keeps each forecast next to the explanations, where on_response can read it."""
    requests = [helpers.ask("R1", 3.10, 0, 7), helpers.ask("R2", 5.50, 0, 12)]
    quiet = Forecaster()
    play(requests, quiet)
    assert "predict" not in quiet.kinds()
    seen: list[object | None] = []

    def on_response(world: engine.World, passenger: Trip) -> None:
        """Notes the forecast kept for the passenger just assigned."""
        seen.append(world.predicts[passenger.number - 1])

    talking = Forecaster()
    settings = engine.RunSettings(ask_explain=True, ask_predict=True, on_response=on_response)
    play(requests, talking, settings=settings)
    assert seen == [{"number": 1}, {"number": 2}]
    kinds = talking.kinds()
    after = [kinds[index + 1 : index + 3] for index, kind in enumerate(kinds) if kind == "request"]
    assert after == [["explain", "predict"], ["explain", "predict"]]


def test_tc_eng_55_an_elevator_event_is_never_shifted_by_another_elevator_s_event() -> None:
    """TC-ENG-55: two equal elevators, E1 for floors 0 and 5, E2 for 0 and 6, std 0, with the twin.
    RA at 1.00 (0 to 6) goes to E2, RB 0.5e-9 s later (0 to 5) to E1, RC at 6.6999999992 (0 to 6) to E2.
    E2's doors open at its own 3.00 and finish closing at its own 6.70, though E1's events of a hair later
    are in the same instant and E1 comes first in the config. So RC (within EPS of 6.70) meets an E2 that
    has left, as the twin's model expects: every forecast equals the run, and no copy leaves early."""
    raw = helpers.example_raw()
    first = raw["building"]["elevators"][0]
    first["boarding_time_s"]["std"] = 0.0
    second = copy.deepcopy(first)
    second["id"] = "E2"
    first["floors"] = [0, 5]
    second["floors"] = [0, 6]
    raw["building"]["floors"] = {"min": 0, "max": 6}
    raw["building"]["elevators"] = [first, second]
    config = contract_io.parse_config(raw)
    requests = [helpers.ask("RA", 1.0, 0, 6), helpers.ask("RB", 1.0000000005, 0, 5)]
    requests.append(helpers.ask("RC", 6.6999999992, 0, 6))
    world, twin = helpers.run_twin(config, requests, ask_predict=True)
    assert [p.elevator_id for p in world.trips[:3]] == ["E2", "E1", "E2"]
    e2_stops = [stop for stop in world.recording.stops if stop.elevator == "E2"]
    assert (e2_stops[0].open_s, e2_stops[0].closed_s) == (3.0, 3.0 + BOARD_S + CLOSE_S)
    assert e2_stops[1].floor == 6  # E2 had left floor 0 when RC came: RC waits for the next pass
    for p in world.trips[:3]:
        row = helpers.forecast_of(world.predicts[2], p.number)
        assert row["pickup_s"] == pytest.approx(p.pickup_s, abs=1e-6), p.request_id
        assert row["dropoff_s"] == pytest.approx(p.dropoff_s, abs=1e-6), p.request_id
    assert twin.a.counters.early_replays == 0 and twin.a.counters.contradictions == 0
