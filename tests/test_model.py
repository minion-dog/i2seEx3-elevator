"""Tests the twin's tracked model by hand: allocator/twin/model.py (BUILD_SPEC section 7, D20, D26).

Each case is small enough to work out on paper. The building is the contract's example with boarding
std 0; most cases keep only E1 (doors open in 2.0 s, close in 2.5 s, 1.2 s per passenger, top speed
0.8 floors per second, 0.3 floors per second squared). A model is driven through the same functions the
protocol calls (alloc_set_config, alloc_on_request, alloc_on_state), and its records are read directly.
The last tests send the stored answers of BUILD_SPEC 4.5 through the engine and read the twin's
`predict` right after each answer.

Run: python -m pytest tests/test_model.py
"""

import json
import math
import re

import helpers
import pytest

from allocator.twin import methods, model, protocol, state
from allocator.twin.protocol import TwinAllocator
from sim import contract_io
from sim.model import Request, SimConfig, StateReport, Trip
from sim.motion import EPS, Leg

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

OPEN_S = 2.0  # E1's doors open in this many seconds
CLOSE_S = 2.5  # and close in this many
BOARD_S = 1.2  # one passenger through E1's door, seconds (std 0)
V_MAX = 0.8  # E1's top speed, floors per second
ACCEL = 0.3  # E1's acceleration, floors per second squared
E1 = 0  # index of E1 in the config
AWAY = 2.0  # seconds well after an event, so that no tie decides a case
PRINTED = 1e-4  # how close a time must be to a value of 4.5 written with 4 decimals, seconds
TWO_DECIMALS = 0.005  # how close a time must be to a value of 4.5 written with 2 decimals, seconds
TRUTH_S = 1e-6  # a forecast time and the simulated time agree within this many seconds (P2)
PAGE = state.LIMIT_PREDICT_PAGE  # trips in one `predict` page
SPACING = 8  # floors between two elevators' first floors in the largest building: 16 * 8 = 128 floors
LONGEST_FLOAT_TEXT = "-2.2250738585072014e-308"  # 24 bytes: the longest repr (and %.17g) of a double
LONGEST_WHOLE_TEXT = "-2147483648"  # 11 bytes: the longest whole number of a 32-bit long (the board's)
TOKEN = re.compile(r'"[^"]*"|-?[0-9][-+.eE0-9]*')  # a string (kept as it is) or a number of a reply


def _e1_only(max_persons: int = 13) -> SimConfig:
    """Returns the example building with E1 alone and std 0. max_persons: E1's limit of persons."""
    raw = helpers.example_raw()
    building = raw["building"]
    building["elevators"] = [building["elevators"][0]]
    building["elevators"][0]["boarding_time_s"]["std"] = 0.0
    building["elevators"][0]["max_persons"] = max_persons
    return contract_io.parse_config(raw)


def _allocator(config: SimConfig) -> model.Allocator:
    """Returns a twin allocator that took a config. config: the building."""
    a = model.Allocator()
    assert protocol.alloc_set_config(a, config) == 0
    return a


def _ask(a: model.Allocator, request_id: str, time_s: float, src: int, dst: int) -> int:
    """Sends one request and returns the chosen elevator's index. The arguments are those of a request."""
    chosen = methods.alloc_on_request(a, Request(request_id, time_s, src, dst))
    assert chosen >= 0, f"request {request_id} was refused with code {chosen}"
    return chosen


def _report(
    a: model.Allocator,
    time_s: float,
    floor: int,
    queue: tuple[int, ...],
    persons: int | None = 0,
    load_kg: float | None = None,
) -> None:
    """Sends a state report of E1. time_s: now. floor, queue, persons, load_kg: the report's fields;
    load_kg None with a person count is persons * 80, as the simulator writes it."""
    if load_kg is None and persons is not None:
        load_kg = persons * 80.0
    assert protocol.alloc_on_state(a, E1, StateReport("E1", time_s, floor, queue, persons, load_kg)) == 0


def _numbers(a: model.Allocator, riding: bool) -> list[int]:
    """Returns the numbers of E1's open trips that ride (riding True) or wait (False), in model order."""
    return [item.trip.number for item in a.trips if item.elevator == E1 and item.riding == riding]


def _trip(a: model.Allocator, number: int) -> Trip:
    """Returns the model's trip with a number. Fails when the model does not hold it."""
    for item in a.trips:
        if item.trip.number == number:
            return item.trip
    raise AssertionError(f"the model holds no trip {number}")


def _ride_s(t0: float, floor: float, target: int) -> float:
    """Returns the arrival of a leg from rest, as the machine computes it. t0: start, s. floor, target."""
    return Leg(t0, floor, 0.0, target, V_MAX, ACCEL).t_end


def _scratch(a: model.Allocator, number: int) -> Trip:
    """Returns the look-ahead copy of a trip after look_ahead(). number: the trip's number."""
    for p in a.scratch:
        if p.number == number:
            return p
    raise AssertionError(f"the scratch holds no trip {number}")


def _forecasts(config: SimConfig, requests: list[Request]) -> list[object]:
    """Runs the engine against the twin, asking `predict` after each answer; returns the forecasts."""
    world, _ = helpers.run_twin(config, requests, ask_predict=True)
    return world.predicts


# ---------------------------------------------------------------------------
# TESTS: assign and catch_up
# ---------------------------------------------------------------------------


def test_tc_twn_18_an_idle_elevator_assigned_at_its_own_floor_opens_there() -> None:
    """TC-TWN-18: E1 idle at 0, R1 at 3.10 from 0 to 7: a stop at 0 whose doors open at 3.10 + 2.0."""
    a = _allocator(_e1_only())
    assert _ask(a, "R1", 3.1, 0, 7) == E1
    tracked = a.tracked[E1]
    assert tracked.status == model.STATUS_AT_STOP and tracked.floor == 0
    assert tracked.t_doors == 3.1 + OPEN_S
    assert _numbers(a, False) == [1] and _numbers(a, True) == []
    assert _trip(a, 1).pickup_s is None  # the model never boards anyone on its own


def test_tc_twn_19_an_idle_elevator_assigned_at_another_floor_starts_a_leg() -> None:
    """TC-TWN-19: E1 idle at 0, R1 at 1.00 from 5 to 0: a leg from 0 to 5 that starts at 1.00."""
    a = _allocator(_e1_only())
    _ask(a, "R1", 1.0, 5, 0)
    tracked = a.tracked[E1]
    leg = tracked.leg
    assert tracked.status == model.STATUS_MOVING and leg is not None and tracked.dir == 1
    assert (leg.t0, leg.x0, leg.v0, leg.target) == (1.0, 0.0, 0.0, 5)
    assert leg.t_end == _ride_s(1.0, 0.0, 5)


@pytest.mark.parametrize(("src", "target"), [(3, 3), (2, 12)])
def test_tc_twn_20_a_moving_elevator_is_retargeted_as_the_machine_does(src: int, target: int) -> None:
    """TC-TWN-20: E1 on its way from 0 to 12 since 8.80; R2 at 11.50 from floor 3 turns the leg to 3,
    from floor 2 (too close to brake for) it does not (BUILD_SPEC 4.5)."""
    a = _allocator(_e1_only())
    _ask(a, "R1", 3.1, 0, 12)
    _report(a, 8.8, 0, (12,), persons=1)  # the departure: R1 boarded
    _ask(a, "R2", 11.5, src, 9)
    leg = a.tracked[E1].leg
    assert leg is not None and leg.target == target
    if target == 12:
        assert leg.t0 == 8.8
    else:
        x, v = Leg(8.8, 0.0, 0.0, 12, V_MAX, ACCEL).at(11.5)
        assert (leg.t0, leg.x0, leg.v0) == (11.5, x, v)


def test_tc_twn_21_catch_up_puts_the_elevator_on_its_stop_at_the_end_of_the_leg() -> None:
    """TC-TWN-21: R1 at 3.10 from 0 to 7, departure at 8.80: at the leg's end E1 stands at 7, its doors
    open 2.0 s later, and R1 gets that time as its drop-off; a moment before, nothing changes."""
    a = _allocator(_e1_only())
    _ask(a, "R1", 3.1, 0, 7)
    _report(a, 8.8, 0, (7,), persons=1)
    end = _ride_s(8.8, 0.0, 7)
    model.catch_up(a, E1, end - 3.0 * EPS)
    assert a.tracked[E1].status == model.STATUS_MOVING
    model.catch_up(a, E1, end)
    tracked = a.tracked[E1]
    assert tracked.status == model.STATUS_AT_STOP and tracked.floor == 7 and tracked.leg is None
    assert tracked.t_doors == end + OPEN_S
    assert _trip(a, 1).dropoff_s == end + OPEN_S
    assert _trip(a, 1).dropoff_s == pytest.approx(22.2167, abs=PRINTED)
    assert _numbers(a, True) == [1]  # R1 stays inside the model until the departure report


# ---------------------------------------------------------------------------
# TESTS: departure (D20)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("boarded", [0, 1, 2])
def test_tc_twn_22_a_departure_boards_the_first_n_of_the_line_and_drops_the_rest(boarded: int) -> None:
    """TC-TWN-22: R1, R2 at 1.00 from 0 to 5 stand in line at E1's stop, R3 waits at 7. The departure
    report says how many are inside: they are the first of the line, with pickup 3.00; the others of
    the line are removed (they ask again); R3 still waits; the leg goes to the report's first stop."""
    a = _allocator(_e1_only())
    _ask(a, "R1", 1.0, 0, 5)
    _ask(a, "R2", 1.0, 0, 5)
    _ask(a, "R3", 1.0, 7, 9)
    head = 5
    if boarded == 0:
        head = 7
    _report(a, 10.0, 0, (head, 7), persons=boarded)
    assert _numbers(a, True) == [1, 2][:boarded]
    assert _numbers(a, False) == [3]
    for number in _numbers(a, True):
        assert _trip(a, number).pickup_s == 3.0
    leg = a.tracked[E1].leg
    assert a.tracked[E1].status == model.STATUS_MOVING and leg is not None
    assert (leg.t0, leg.x0, leg.target) == (10.0, 0.0, head)
    assert a.counters.contradictions == 0


def test_tc_twn_23_passengers_who_want_the_other_way_stay_in_line() -> None:
    """TC-TWN-23: at E1's stop on 0, R1 wants up and R2 down; the elevator leaves up with one inside:
    R1 rides, R2 still waits for the way down."""
    a = _allocator(_e1_only())
    _ask(a, "R1", 1.0, 0, 5)
    _ask(a, "R2", 1.0, 0, -2)
    _report(a, 6.7, 0, (5, 0), persons=1)
    assert _numbers(a, True) == [1] and _numbers(a, False) == [2]
    assert a.counters.contradictions == 0


def test_tc_twn_24_a_departure_report_without_persons_uses_the_replay_of_the_stop() -> None:
    """TC-TWN-24: R1 and R2 at 1.00 from 0 to 5; the stop opens at 3.00 and both board by 5.40. A
    departure report with no person count: the model's own replay says both are inside."""
    a = _allocator(_e1_only())
    _ask(a, "R1", 1.0, 0, 5)
    _ask(a, "R2", 1.0, 0, 5)
    _report(a, 7.9, 0, (5,), persons=None, load_kg=None)
    assert _numbers(a, True) == [1, 2]
    assert a.counters.contradictions == 0


def test_tc_twn_41_a_passenger_who_boarded_after_a_reopening_keeps_its_own_pickup() -> None:
    """TC-TWN-41: R1 at 3.10 from 0 to 7; R2 at 7.00 from 0 while the doors close (6.30 to 8.80): they
    open again at 10.80 and R2 boards there. At the departure (12.00 + 2.5) the model settles R2's
    pickup at 10.80, the doors-open time of the opening it boarded in, as the simulator does (4.5); the
    rule max(T, t_req) of BUILD_SPEC 7 would say 7.00 (see the report)."""
    a = _allocator(_e1_only())
    _ask(a, "R1", 3.1, 0, 7)
    _ask(a, "R2", 7.0, 0, 7)
    departure_s = 3.1 + OPEN_S + BOARD_S + CLOSE_S + OPEN_S + BOARD_S + CLOSE_S
    _report(a, departure_s, 0, (7,), persons=2)
    assert _numbers(a, True) == [1, 2]
    assert _trip(a, 1).pickup_s == 3.1 + OPEN_S
    assert _trip(a, 2).pickup_s == pytest.approx(10.80, abs=1e-9)
    assert a.counters.early_replays == 0 and a.counters.contradictions == 0


def test_tc_twn_25_an_idle_departure_ends_the_trips_that_got_off() -> None:
    """TC-TWN-25: R1 from 0 to 5 rides to 5; the report after that stop says idle on 5: R1's trip is
    over and E1 is idle there with no open trip."""
    a = _allocator(_e1_only())
    _ask(a, "R1", 1.0, 0, 5)
    _report(a, 6.7, 0, (5,), persons=1)
    end = _ride_s(6.7, 0.0, 5)
    _report(a, end + OPEN_S + BOARD_S + CLOSE_S, 5, (), persons=0)
    assert a.tracked[E1].status == model.STATUS_IDLE and a.tracked[E1].floor == 5
    assert a.trips == [] and a.counters.contradictions == 0


# ---------------------------------------------------------------------------
# TESTS: on_state, every branch, and contradiction
# ---------------------------------------------------------------------------


def test_tc_twn_26_reports_that_agree_with_the_model_change_nothing() -> None:
    """TC-TWN-26: at a stop and a report at that stop; moving and a report of the same leg; idle and a
    report of idle on the same floor: no change and no contradiction."""
    a = _allocator(_e1_only())
    _report(a, 0.5, 0, ())  # idle on 0, as the model
    _ask(a, "R1", 1.0, 0, 5)
    _report(a, 2.0, 0, (0, 5))  # at the stop on 0
    assert a.tracked[E1].status == model.STATUS_AT_STOP and a.tracked[E1].t_doors == 3.0
    _report(a, 6.7, 0, (5,), persons=1)  # departure
    leg = a.tracked[E1].leg
    _report(a, 8.0, 1, (5,), persons=1)  # on the way
    assert a.tracked[E1].leg is leg and a.counters.contradictions == 0


def test_tc_twn_27_a_report_at_another_stop_resets_the_model_on_it() -> None:
    """TC-TWN-27: the model stands at 0, the report says at a stop on 3: one contradiction; the model
    stands at 3 with its doors taken as open at the report's time."""
    a = _allocator(_e1_only())
    _ask(a, "R1", 1.0, 0, 5)
    _report(a, 4.0, 3, (3, 5))
    tracked = a.tracked[E1]
    assert a.counters.contradictions == 1
    assert (tracked.status, tracked.floor, tracked.t_doors) == (model.STATUS_AT_STOP, 3, 4.0)


def test_tc_twn_28_a_moving_model_and_a_report_of_another_leg_reset_the_leg() -> None:
    """TC-TWN-28: moving to 5, the report says moving to 8 from floor 2: one contradiction; the new
    leg starts at rest from the reported floor at the report's time."""
    a = _allocator(_e1_only())
    _ask(a, "R1", 1.0, 0, 5)
    _report(a, 6.7, 0, (5,), persons=1)
    _report(a, 8.0, 2, (8,), persons=1)
    leg = a.tracked[E1].leg
    assert a.counters.contradictions == 1 and leg is not None
    assert (leg.t0, leg.x0, leg.v0, leg.target, a.tracked[E1].floor) == (8.0, 2.0, 0.0, 8, 2)


def test_tc_twn_29_more_riders_than_reported_drops_the_last_boarded() -> None:
    """TC-TWN-29: R1 and R2 boarded; a report on the way counts one person: one contradiction, and the
    last-boarded rider (R2) is removed."""
    a = _allocator(_e1_only())
    _ask(a, "R1", 1.0, 0, 5)
    _ask(a, "R2", 1.0, 0, 5)
    _report(a, 7.9, 0, (5,), persons=2)
    _report(a, 9.0, 0, (5,), persons=1)
    assert a.counters.contradictions == 1
    assert _numbers(a, True) == [1]


def test_tc_twn_30_an_idle_model_and_another_report_are_a_contradiction() -> None:
    """TC-TWN-30: idle on 0 and a report of idle on 4: one contradiction, the model is idle on 4; then a
    report of a leg: a second one, and the model moves on that leg."""
    a = _allocator(_e1_only())
    _report(a, 1.0, 4, ())
    assert a.counters.contradictions == 1
    assert (a.tracked[E1].status, a.tracked[E1].floor) == (model.STATUS_IDLE, 4)
    _report(a, 2.0, 4, (6,))
    leg = a.tracked[E1].leg
    assert a.counters.contradictions == 2 and leg is not None
    assert a.tracked[E1].status == model.STATUS_MOVING and (leg.x0, leg.target) == (4.0, 6)


def test_tc_twn_31_a_report_of_idle_somewhere_else_closes_every_trip() -> None:
    """TC-TWN-31: at the stop on 0 with R1 in line, the report says idle on 2: one contradiction and
    every trip of E1 is closed."""
    a = _allocator(_e1_only())
    _ask(a, "R1", 1.0, 0, 5)
    _report(a, 4.0, 2, ())
    assert a.counters.contradictions == 1 and a.trips == []
    assert a.tracked[E1].status == model.STATUS_IDLE


def test_tc_twn_32_a_departure_the_line_cannot_explain_is_a_contradiction() -> None:
    """TC-TWN-32: two in line, a departure with three inside: one contradiction (more than the line);
    then a departure toward a floor the model would not go to: counted, and the report's stop wins;
    an idle departure while a passenger still waits: counted too."""
    a = _allocator(_e1_only())
    _ask(a, "R1", 1.0, 0, 5)
    _ask(a, "R2", 1.0, 0, 5)
    _report(a, 7.9, 0, (5,), persons=3)
    assert a.counters.contradictions == 1
    b = _allocator(_e1_only())
    _ask(b, "R1", 1.0, 0, 5)
    _report(b, 6.7, 0, (4,), persons=1)
    leg = b.tracked[E1].leg
    assert b.counters.contradictions == 1 and leg is not None and leg.target == 4
    c = _allocator(_e1_only())
    _ask(c, "R1", 1.0, 0, 5)
    _ask(c, "R2", 1.0, 0, -2)
    _report(c, 6.7, 0, (), persons=0)
    assert c.counters.contradictions == 1 and c.trips == []


# ---------------------------------------------------------------------------
# TESTS: look_ahead
# ---------------------------------------------------------------------------


def test_tc_twn_33_a_stop_that_should_have_ended_keeps_its_doors_open_until_now() -> None:
    """TC-TWN-33: R1 at 1.00 from 0 to 5; by mean times the doors close at 6.70. A look at 5.00 sees
    that departure; a look at 10.00 with no departure report: the copy's doors are open at 10.00
    (one early replay), it leaves at 12.50 and R1's drop-off follows from there."""
    a = _allocator(_e1_only())
    _ask(a, "R1", 1.0, 0, 5)
    model.look_ahead(a, E1, 5.0)
    assert a.counters.early_replays == 0
    assert _scratch(a, 1).pickup_s == 3.0
    assert _scratch(a, 1).dropoff_s == _ride_s(3.0 + BOARD_S + CLOSE_S, 0.0, 5) + OPEN_S
    model.look_ahead(a, E1, 10.0)
    assert a.counters.early_replays == 1
    assert _scratch(a, 1).pickup_s == 3.0
    assert _scratch(a, 1).dropoff_s == _ride_s(10.0 + CLOSE_S, 0.0, 5) + OPEN_S
    assert a.tracked[E1].status == model.STATUS_AT_STOP  # the copy changed nothing in the model
    assert _trip(a, 1).dropoff_s is None


def test_tc_twn_34_a_passenger_left_behind_arrives_when_the_doors_opened_d19() -> None:
    """TC-TWN-34: E1 takes one person; R1 and R2 at 1.00 from 0 to 5: the copy boards R1 and leaves R2
    behind, with no pickup and arrival_s 3.00 (D19); a new passenger is left behind the same way."""
    a = _allocator(_e1_only(max_persons=1))
    _ask(a, "R1", 1.0, 0, 5)
    _ask(a, "R2", 1.0, 0, 5)
    extra = Trip(3, "R3", "R3", 2.0, 2.0, 0, 5)
    machine = model.look_ahead(a, E1, 2.0, extra)
    assert machine.next_time == math.inf
    assert _scratch(a, 1).pickup_s == 3.0 and _scratch(a, 1).arrival_s == 3.0
    for number in (2, 3):
        left = _scratch(a, number)
        assert left.pickup_s is None and left.dropoff_s is None
        assert left.left_s is not None and left.arrival_s == 3.0
    assert extra.left_s is None  # the copy works on its own copy of the new passenger


@pytest.mark.parametrize(
    ("persons", "load_kg", "weight_kg"),
    [(2, 300.0, 150.0), (2, 100.0, 50.0), (0, 0.0, 80.0), (None, None, 80.0)],
)
def test_tc_twn_35_the_passenger_weight_is_80_until_a_report_measures_it(
    persons: int | None, load_kg: float | None, weight_kg: float
) -> None:
    """TC-TWN-35: the copy's passenger weight is 80 kg until a report with persons above 0 and a load
    measures it, then that load per person, heavier or lighter: 300 kg for 2 gives 150 kg, and then only
    6 of 7 in line fit E1's 1000 kg; 100 kg for 2 gives 50 kg."""
    a = _allocator(_e1_only())
    for index in range(7):
        _ask(a, f"R{index + 1}", 1.0, 0, 5)
    _report(a, 2.0, 0, (0, 5), persons=persons, load_kg=load_kg)
    machine = model.look_ahead(a, E1, 2.0)
    assert machine.passenger_weight_kg == weight_kg
    left = [p.number for p in a.scratch if p.left_s is not None]
    if weight_kg == 150.0:
        assert left == [7]
    else:
        assert left == []


# ---------------------------------------------------------------------------
# TESTS: the stored answers of BUILD_SPEC 4.5, as forecasts
# ---------------------------------------------------------------------------


def test_tc_twn_36_the_example_answer_is_forecast_right_after_the_response() -> None:
    """TC-TWN-36: R1 at 3.10 from 0 to 7: `predict` right after the answer says pickup 5.10 and drop-off
    22.2167 on E1; E1 stands at its stop with the doors open at 5.10."""
    forecasts = _forecasts(helpers.example_config(0.0), [Request("R1", 3.1, 0, 7)])
    row = helpers.forecast_of(forecasts[0], 1)
    assert row["elevator_id"] == "E1" and row["riding"] is False
    assert row["pickup_s"] == 3.1 + OPEN_S
    assert row["dropoff_s"] == pytest.approx(22.2167, abs=PRINTED)
    prediction = forecasts[0]
    assert isinstance(prediction, dict)
    elevators = prediction["elevators"]
    assert elevators[0] == {
        "elevator_id": "E1",
        "status": "at_stop",
        "next_open_s": 3.1 + OPEN_S,
        "next_open_floor": 0,
    }
    assert elevators[1]["status"] == "idle" and elevators[1]["next_open_s"] is None
    assert prediction["counters"]["contradictions"] == 0 and prediction["next"] is None


STORED_FORECASTS = [
    # (case, elevators kept, requests, the request whose forecast is read, pickup, drop-off or None)
    ("R2 on E2 (Least added time)", None, [("R1", 3.1, 0, 7), ("R2", 9.85, 0, 12)], 2, 22.98, 40.98),
    ("R2 from 2", ("E1",), [("R1", 3.1, 0, 12), ("R2", 11.5, 2, 9)], 2, 49.33, None),
    ("R2 from 3", ("E1",), [("R1", 3.1, 0, 12), ("R2", 11.5, 3, 9)], 2, 17.22, None),
    ("doors open", ("E1",), [("R1", 3.1, 0, 7), ("R2", 5.5, 0, 9)], 2, 5.50, None),
    ("doors closing", ("E1",), [("R1", 3.1, 0, 7), ("R2", 7.0, 0, 9)], 2, 10.80, None),
    ("tie: closing first", ("E1",),
     [("R1", 1.0, 0, 5), ("R2", 1.0, 0, 5), ("R3", 1.0, 0, 5), ("R4", 6.6, 0, 5)], 4, 11.10, None),
    ("tie: 12.55", ("E1",), [("R1", 3.1, 0, 12), ("R2", 12.55, 3, 9)], 2, 17.22, None),
    ("tie: 12.56", ("E1",), [("R1", 3.1, 0, 12), ("R2", 12.56, 3, 9)], 2, 48.08, None),
]  # fmt: skip


@pytest.mark.parametrize(
    ("case", "only", "asks", "number", "pickup_s", "dropoff_s"),
    STORED_FORECASTS,
    ids=[row[0] for row in STORED_FORECASTS],
)
def test_tc_twn_37_the_stored_answers_are_forecast_right_after_the_response(
    case: str,
    only: tuple[str, ...] | None,
    asks: list[tuple[str, float, int, int]],
    number: int,
    pickup_s: float,
    dropoff_s: float | None,
) -> None:
    """TC-TWN-37: the stored answers of BUILD_SPEC 4.5, read from `predict` right after the last answer."""
    requests = [Request(*ask) for ask in asks]
    forecasts = _forecasts(helpers.example_config(0.0, only), requests)
    row = helpers.forecast_of(forecasts[number - 1], number)
    assert row["pickup_s"] == pytest.approx(pickup_s, abs=TWO_DECIMALS), case
    if dropoff_s is not None:
        assert row["dropoff_s"] == pytest.approx(dropoff_s, abs=TWO_DECIMALS), case


def test_tc_twn_38_four_boarders_and_a_fifth_at_the_last_boarding_s_end() -> None:
    """TC-TWN-38: four boarders from 3.10 end at 9.899999999999999; R5 at 9.90: the doors start to close
    first, R5 gets a new opening at 14.40; and a request at the instant the doors finish closing (9.10)
    waits for the next pass (pickup 37.03)."""
    asks = [Request(f"R{index}", 3.1, 0, 5) for index in range(1, 5)]
    forecasts = _forecasts(helpers.example_config(0.0, ("E1",)), [*asks, Request("R5", 9.9, 0, 5)])
    assert helpers.forecast_of(forecasts[4], 5)["pickup_s"] == pytest.approx(14.40, abs=TWO_DECIMALS)
    three = [Request(f"R{index}", 1.0, 0, 5) for index in range(1, 4)]
    forecasts = _forecasts(helpers.example_config(0.0, ("E1",)), [*three, Request("R4", 9.1, 0, 5)])
    assert helpers.forecast_of(forecasts[3], 4)["pickup_s"] == pytest.approx(37.03, abs=TWO_DECIMALS)


def test_tc_twn_42_a_passenger_assigned_during_a_stop_is_replayed_from_its_own_time() -> None:
    """TC-TWN-42: E1 goes up to 5 for R1 (5 to 0, down) and opens at 11.92; R1 boards, so E1 will go
    down. R2 (9 to 0) is assigned at 12.50, during that boarding. The forecast right after R2 equals the
    run: the replay adds R2 at 12.50, after R1 boarded; a copy that knew R2 from the doors' opening on
    would have gone up to 9 first (R2 above, the sweep up) and left R1 waiting."""
    requests = [Request("R1", 1.0, 5, 0), Request("R2", 12.5, 9, 0)]
    world, _ = helpers.run_twin(helpers.example_config(0.0, ("E1",)), requests, ask_predict=True)
    for p in world.trips:
        row = helpers.forecast_of(world.predicts[1], p.number)
        assert (row["pickup_s"], row["dropoff_s"]) == (p.pickup_s, p.dropoff_s)
    assert world.trips[0].pickup_s == _ride_s(1.0, 0.0, 5) + OPEN_S


def test_tc_twn_39_thirteen_for_twelve_places_the_thirteenth_has_no_forecast() -> None:
    """TC-TWN-39: 13 requests for E1 from 0 to 5 at 1.00 to 1.12: the stop opens at 3.00, 12 board, and
    the forecast gives R13 no pickup and no drop-off (null: it will ask again)."""
    asks = [Request(f"R{index}", 1.0 + (index - 1) / 100.0, 0, 5) for index in range(1, 14)]
    forecasts = _forecasts(helpers.example_config(0.0, ("E1",)), asks)
    last = forecasts[12]
    for number in range(1, 13):
        assert helpers.forecast_of(last, number)["pickup_s"] == pytest.approx(3.0, abs=0.13)
    row = helpers.forecast_of(last, 13)
    assert row["pickup_s"] is None and row["dropoff_s"] is None


def test_tc_twn_40_predict_comes_in_pages_with_the_elevators_on_the_first() -> None:
    """TC-TWN-40: PAGE + 6 open trips: the first page holds PAGE (LIMIT_PREDICT_PAGE) and `next` points
    behind them, the second holds the other 6 with `next` null and no `elevators`; before a config
    `predict` is an error; a bad body is an error too."""
    twin = TwinAllocator()
    assert json.loads(twin.handle_line('{"type":"predict","body":{"from":0}}'))["type"] == "error"
    config = json.loads(helpers.EXAMPLE_PATH.read_text(encoding="utf-8"))
    assert json.loads(twin.handle_line(json.dumps({"type": "config", "body": config})))["type"] == "ack"
    for index in range(PAGE + 6):
        body = {"request_id": f"R{index}", "time_s": 1.0, "src": 0, "dst": 5}
        assert (
            json.loads(twin.handle_line(json.dumps({"type": "request", "body": body})))["type"] == "response"
        )
    first = json.loads(twin.handle_line('{"type":"predict","body":{"from":0}}'))
    assert first["type"] == "prediction"
    assert len(first["body"]["trips"]) == PAGE and first["body"]["next"] == PAGE
    assert [row["number"] for row in first["body"]["trips"]] == list(range(1, PAGE + 1))
    assert len(first["body"]["elevators"]) == 2 and first["body"]["time_s"] == 1.0
    second = json.loads(twin.handle_line(json.dumps({"type": "predict", "body": {"from": PAGE}})))
    assert len(second["body"]["trips"]) == 6 and second["body"]["next"] is None
    assert "elevators" not in second["body"]
    for bad in ('{"from":-1}', '{"from":0.5}', '{"from":true}', "{}", '{"from":0,"x":1}'):
        reply = json.loads(twin.handle_line('{"type":"predict","body":' + bad + "}"))
        assert reply["type"] == "error", bad
    counters = json.loads(twin.handle_line('{"type":"info","body":{}}'))["body"]["counters"]
    assert set(counters) == {"contradictions", "early_replays", "play_overruns", "events", "visits"}


def test_tc_twn_43_one_open_trip_more_than_the_limit_is_refused() -> None:
    """TC-TWN-43: 512 open trips are taken; the 513th request is refused (rule V12, as TC-ALC-6 asks of
    the C core) and changes nothing."""
    a = _allocator(_e1_only())
    for index in range(512):
        _ask(a, f"R{index}", 1.0, 0, 5)
    before = (len(a.trips), a.requests, a.time_s)
    assert methods.alloc_on_request(a, Request("X", 2.0, 0, 5)) == model.ALLOC_ERR_OPEN_TRIPS
    assert (len(a.trips), a.requests, a.time_s) == before
    twin = TwinAllocator()
    twin.a = a
    reply = json.loads(
        twin.handle_line('{"type":"request","body":{"request_id":"X","time_s":2.0,"src":0,"dst":5}}')
    )
    assert reply == {"type": "error", "body": {"message": "too many open trips"}}


# ---------------------------------------------------------------------------
# TESTS: cases the review of M2a found
# ---------------------------------------------------------------------------


def _doors(open_s: float, close_s: float) -> SimConfig:
    """Returns the example building with E1 alone, std 0, and its own door times. open_s, close_s: s."""
    raw = helpers.example_raw()
    building = raw["building"]
    building["elevators"] = [building["elevators"][0]]
    building["elevators"][0]["boarding_time_s"]["std"] = 0.0
    building["elevators"][0]["door_open_s"] = open_s
    building["elevators"][0]["door_close_s"] = close_s
    return contract_io.parse_config(raw)


@pytest.mark.parametrize("close_s", [CLOSE_S, 0.0])
def test_tc_twn_44_doors_that_open_in_no_time_are_replayed_after_the_passenger(close_s: float) -> None:
    """TC-TWN-44: door_open_s 0 (the schema's minimum): E1 idle at 0, R1 at 3.10 from 0 to 7, R2 at 3.50
    from 4 to 9. The doors-open event of the stop was made by R1's own assignment, so the replay must not
    run it before R1 joins the line: the forecast right after each answer equals the run (pickup 3.10,
    not 3.10 + door_close_s), and no copy leaves early (early_replays 0 at std 0)."""
    requests = [Request("R1", 3.1, 0, 7), Request("R2", 3.5, 4, 9)]
    for count in range(1, len(requests) + 1):  # the forecast after the last answer of each prefix
        world, twin = helpers.run_twin(_doors(0.0, close_s), requests[:count], ask_predict=True)
        assert world.trips[0].pickup_s == 3.1
        for p in world.trips:
            row = helpers.forecast_of(world.predicts[count - 1], p.number)
            assert row["pickup_s"] == pytest.approx(p.pickup_s, abs=TRUTH_S), (count, p.number)
            assert row["dropoff_s"] == pytest.approx(p.dropoff_s, abs=TRUTH_S), (count, p.number)
        assert twin.a.counters.early_replays == 0 and twin.a.counters.play_overruns == 0


def test_tc_twn_45_a_request_within_eps_before_the_departure_stood_in_its_line() -> None:
    """TC-TWN-45: R1 at 1.00 from 0 to 5 (E1's doors open at 3.00); R2 from 0 to 9 comes 0.5e-9 s before
    the departure report at 7.00 that counts 2 inside. R2's request is the same instant as the departure,
    so it stood in the line (t_req <= td + EPS, D20): both ride, R2 picked up at its own time. This pins
    the EPS of in_line(), which the engine's same-instant rule never puts to the test."""
    td = 7.0
    a = _allocator(_e1_only())
    _ask(a, "R1", 1.0, 0, 5)
    _report(a, td - 0.5 * EPS, 0, (0, 5), persons=1)
    _ask(a, "R2", td - 0.5 * EPS, 0, 9)
    _report(a, td, 0, (5, 9), persons=2)
    assert _numbers(a, True) == [1, 2] and _numbers(a, False) == []
    assert _trip(a, 2).pickup_s == td - 0.5 * EPS and _trip(a, 1).pickup_s == 3.0
    assert a.counters.contradictions == 0
    leg = a.tracked[E1].leg
    assert a.tracked[E1].status == model.STATUS_MOVING and leg is not None and leg.target == 5


def _light(max_weight_kg: float) -> SimConfig:
    """Returns the example building with E1 alone, std 0 and its own weight limit. max_weight_kg: kg."""
    raw = helpers.example_raw()
    building = raw["building"]
    building["elevators"] = [building["elevators"][0]]
    building["elevators"][0]["boarding_time_s"]["std"] = 0.0
    building["elevators"][0]["max_weight_kg"] = max_weight_kg
    return contract_io.parse_config(raw)


def test_tc_twn_46_a_measured_passenger_weight_is_kept_after_the_elevator_empties() -> None:
    """TC-TWN-46: a report of 3 persons and 180 kg measures 60 kg a passenger; a later report with nobody
    inside keeps it (it measures nothing), so 3 of 3 in line fit a 180 kg elevator, not 2 of 3 at 80 kg.
    A new config forgets the measurement."""
    a = _allocator(_light(180.0))
    _report(a, 0.5, 0, (), persons=3, load_kg=180.0)  # a contradiction: only the weight is read here
    _report(a, 0.6, 0, (), persons=0, load_kg=0.0)
    for index in range(3):
        _ask(a, f"R{index + 1}", 1.0, 0, 5)
    machine = model.look_ahead(a, E1, 1.0)
    assert machine.passenger_weight_kg == 60.0
    assert [p.number for p in a.scratch if p.left_s is not None] == []
    assert protocol.alloc_set_config(a, _light(180.0)) == 0
    assert model.look_ahead(a, E1, 0.0).passenger_weight_kg == 80.0


def test_tc_twn_47_lighter_passengers_are_forecast_by_their_measured_weight() -> None:
    """TC-TWN-47: 60 kg passengers, E1 for 180 kg, std 0: R1 to R3 at 1.00 from 0 board together (three
    fit by weight). The report before R4 (at 8.50, from 3, during the doors' closing) counts 3 persons and
    180 kg, so the copy boards 3 too, and R4 does not fit on the way up: the forecast after R4 equals the
    run (R4 left behind, no times), and no copy leaves early."""
    requests = [Request("R1", 1.0, 0, 5), Request("R2", 1.0, 0, 6), Request("R3", 1.0, 0, 7)]
    requests.append(Request("R4", 8.5, 3, 9))
    world, twin = helpers.run_twin(_light(180.0), requests, ask_predict=True, passenger_weight_kg=60.0)
    assert [p.left_s is None for p in world.trips[:4]] == [True, True, True, False]
    for p in world.trips[:4]:
        row = helpers.forecast_of(world.predicts[3], p.number)
        assert row["pickup_s"] == pytest.approx(p.pickup_s, abs=TRUTH_S), p.number
        assert row["dropoff_s"] == pytest.approx(p.dropoff_s, abs=TRUTH_S), p.number
    assert twin.a.counters.early_replays == 0 and twin.a.counters.play_overruns == 0


def stretched_length(reply: str) -> int:
    """Returns the length a reply line would have if every number in it took its longest text: a float
    LONGEST_FLOAT_TEXT, a whole number LONGEST_WHOLE_TEXT. reply: the line; its strings hold no quote of
    their own (ids cannot, rule V7)."""
    length = len(reply)
    for found in TOKEN.finditer(reply):
        token = found.group(0)
        if token.startswith('"'):
            continue
        longest = LONGEST_WHOLE_TEXT
        if any(sign in token for sign in ".eE"):
            longest = LONGEST_FLOAT_TEXT
        length += len(longest) - len(token)
    return length


def test_tc_twn_48_the_largest_predict_page_fits_the_reply_limit() -> None:
    """TC-TWN-48 (TC-ALC-628): the largest first `predict` page fits LIMIT_REPLY_BYTES, the one reply
    buffer of the stand-in and of the board: 16 elevators with 31-byte ids over 128 floors, each at a stop
    for the passengers waiting at its own floor (status at_stop, every time known), a full page with more
    behind it, and every number counted at its longest text."""
    raw = helpers.example_raw()
    shape = raw["building"]["elevators"][0]
    shape["boarding_time_s"]["std"] = 0.0
    shape["floors"] = {"min": 0, "max": state.LIMIT_FLOORS - 1}
    raw["building"]["floors"] = shape["floors"]
    ids = [f"E{k:02d}".ljust(state.LIMIT_ID_BYTES, "x") for k in range(state.LIMIT_ELEVATORS)]
    raw["building"]["elevators"] = [
        dict(shape, id=ids[k], initial_floor=k * SPACING) for k in range(state.LIMIT_ELEVATORS)
    ]
    twin = TwinAllocator()
    assert json.loads(twin.handle_line(json.dumps({"type": "config", "body": raw})))["type"] == "ack"
    for index in range(state.LIMIT_ELEVATORS + PAGE):
        k = index % state.LIMIT_ELEVATORS
        body = {"request_id": f"R{index}", "time_s": 1.0, "src": k * SPACING, "dst": k * SPACING + 1}
        assert json.loads(twin.handle_line(json.dumps({"type": "request", "body": body})))["body"] == {
            "request_id": f"R{index}",
            "elevator_id": ids[k],
        }
    line = twin.handle_line('{"type":"predict","body":{"from":0}}')
    page = json.loads(line)["body"]
    assert "null" not in line and len(page["trips"]) == PAGE
    assert [row["riding"] for row in page["trips"]] == [False] * PAGE
    assert [item["status"] for item in page["elevators"]] == ["at_stop"] * state.LIMIT_ELEVATORS
    longest = stretched_length(line) + 1  # the newline counts too
    print(f"largest predict page: {longest} bytes; limit {state.LIMIT_REPLY_BYTES}")
    assert longest <= state.LIMIT_REPLY_BYTES
