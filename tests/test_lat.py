"""Tests Least added time, the message `explain` and the work counters of the twin (BUILD_SPEC 7, 8.2, 8.3).

Least added time (allocator/twin/methods.py) plays every candidate's plan forward twice, without and with
the new passenger, and picks the lowest cost by the tie rules of BUILD_SPEC 8.2. These tests check it
by hand on the stored cases of BUILD_SPEC 4.5, against the simulator itself (check P3: the cost of every
candidate equals a replay of the requests so far with the new one forced onto that candidate), against
the stored answers of the prototype (check P5), and under load (check P9: the work per request stays
under a named budget, and a look-ahead that copies every open trip of the building trips it).
`explain` comes in pages of LIMIT_EXPLAIN_PAGE candidates (D49); the largest page fits LIMIT_REPLY_BYTES.
Most runs go through the engine with the twin behind an in-process line transport (no wire).

Run: python -m pytest tests/test_lat.py
"""

import copy
import dataclasses
import json
import random
from typing import Any

import helpers
import pytest
import test_parity
from test_model import stretched_length

from allocator.twin import methods, model, state
from allocator.twin.protocol import TwinAllocator
from sim import contract_io, elevator_machine, engine
from sim.elevator_machine import PlayOverrun
from sim.link import CallableTransport, WireAllocator
from sim.model import Request, SimConfig, Trip
from sim.motion import TIE_BAND_S

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

LAT = "least_added_time"  # the method's name on the wire
NEAREST = "nearest_elevator"  # the baseline's name on the wire
TWO_DECIMALS = 0.005  # how close a time must be to a value of BUILD_SPEC 4.5 written with 2 decimals, s
REPLAY_S = 1e-6  # explain's numbers and the replay agree within this many seconds (check P3)
PAGE = state.LIMIT_EXPLAIN_PAGE  # candidates in one `explain` page (D49)
SPACING = 8  # floors between two elevators' first floors in the largest building: 16 * 8 = 128 floors
P3_REQUESTS = 22  # requests of one P3 building: 20 or more (the task of M2b)
P3_GAPS_S = (2, 9)  # the fewest and the most whole seconds between two P3 requests
P3_BURST_GAPS_S = (0.0, 0.01, 0.5, 1.5, 4.0)  # gaps of the "bursty" P3 building, s: the same instant,
# a hundredth later, and requests that land during a stop
P3_SEED = 3  # the seed of every P3 request list
P3_SIXTEEN_REQUESTS = 10  # requests of the 16-elevator P3 building: each is replayed on 16 candidates
P3_KINDS = ("example", "zero_doors", "skipping", "bursty", "sixteen")  # the buildings of check P3
P3_EVERY_ELEVATOR = ("example", "zero_doors", "skipping", "bursty")  # each of their elevators wins once
STRESS_REQUESTS = 300  # requests of the stress run of check P9
STRESS_GAP_S = 3.0  # their mean gap, seconds: the small elevators overload, passengers are left behind
STRESS_SEED = 9  # the seed of the stress run
TICKS_PER_SECOND = 100  # request times have 2 decimals, as in requests.csv
LOBBY_SHARE = 0.5  # share of seeded requests from the lobby, so that lines form there
# The work budget of check P9 is one rule for every test: helpers.work_budget (D53). The stress run below
# (4 elevators for 6 persons, 300 requests 1 to 5 s apart, 20 left behind) measured at most 530 events
# and 124 visits for one request, and at most 31 events and 5 visits over the rule's share of its open
# trips; a look-ahead that copies every open trip of the building (the planted PB-21) breaks it.
CANDIDATE_KEYS = [
    "elevator_id",
    "has_room",
    "cost_s",
    "own_s",
    "added_s",
    "pickup_s",
    "arrival_s",
    "new_left",
]
EXPLAIN_KEYS = ["number", "method", "chosen", "candidates", "next"]
RESCUE_SEEDS = (1, 5)  # contradiction streams of TC-LAT-15 that each hold the case (5 is check P6's own)

# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


class ExplainingTwin(TwinAllocator):
    """The twin, asking itself `explain` (every page) and `info` right after every response it gives.

    explains: the candidates of each explanation, joined over its pages, in the order of the requests.
    bodies: the first page of each. work: (events, visits) of each request, from `info`.
    """

    def __init__(self) -> None:
        """Makes a twin with no config and empty notes."""
        super().__init__()
        self.explains: list[list[dict[str, Any]]] = []
        self.bodies: list[dict[str, Any]] = []
        self.work: list[tuple[int, int]] = []

    def handle_line(self, line: str) -> str:
        """Returns the twin's reply to one line; after a response, notes the explanation and the work."""
        reply = super().handle_line(line)
        if json.loads(reply)["type"] == "response":
            first, candidates = explain_all(self)
            self.bodies.append(first)
            self.explains.append(candidates)
            counters = json.loads(super().handle_line('{"type":"info","body":{}}'))["body"]["counters"]
            self.work.append((counters["events"], counters["visits"]))
        return reply


class CountingTwin(ExplainingTwin):
    """The explaining twin that also notes, after every response, how many trips were open when the
    request came (open_trips), read from its own model: the measure of the work budget of check P9."""

    def __init__(self) -> None:
        """Makes an explaining twin with no notes of open trips yet."""
        super().__init__()
        self.open_trips: list[int] = []

    def handle_line(self, line: str) -> str:
        """Returns the twin's reply to one line; after a response, notes the open trips but the new one."""
        reply = super().handle_line(line)
        if json.loads(reply)["type"] == "response":
            self.open_trips.append(len(self.a.trips) - 1)
        return reply


def explain_all(twin: TwinAllocator) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Returns the first `explain` page of a twin and the candidates of all its pages, in order.

    twin: the allocator, after a response. Fails the test on an error or a page that does not join up.
    """
    start: int | None = 0
    first: dict[str, Any] = {}
    candidates: list[dict[str, Any]] = []
    while start is not None:
        reply = json.loads(twin.handle_line(json.dumps({"type": "explain", "body": {"from": start}})))
        assert reply["type"] == "explanation", reply
        body = reply["body"]
        if start == 0:
            first = body
        assert list(body) == EXPLAIN_KEYS
        candidates.extend(body["candidates"])
        start = body["next"]
        assert start is None or start == len(candidates)
    return first, candidates


def run(
    config: SimConfig,
    requests: list[Request],
    method: str | None = None,
    twin: ExplainingTwin | None = None,
) -> tuple[Any, ExplainingTwin]:
    """Runs the engine against an explaining twin and returns the recording and the twin.

    config: the building. requests: the request list. method: the method the engine asks for; None sends
    no `method`, so the twin's default after a config answers. twin: the twin to use; None makes one.
    """
    if twin is None:
        twin = ExplainingTwin()
    allocator = WireAllocator(CallableTransport(twin.handle_line))
    try:
        recording = engine.run(config, requests, engine.RunSettings(method=method), allocator)
    finally:
        allocator.close()
    return recording, twin


def passenger(recording: Any, request_id: str) -> Any:
    """Returns the passenger record of one request id. Fails the test when the run has none."""
    for p in recording.passengers:
        if p.id == request_id:
            return p
    raise AssertionError(f"the run has no passenger {request_id}")


def seeded_requests(config: SimConfig, seed: int, count: int, gap_s: tuple[float, float]) -> list[Request]:
    """Returns a seeded request list: half from the lobby, the rest anywhere, only pairs some elevator serves.

    config: the building. seed: the seed. count: how many. gap_s: the fewest and the most seconds between
    two requests (uniform); times have 2 decimals and never repeat.
    """
    rng = random.Random(seed)
    floors = list(config.building.floors)
    lobby = config.building.lobby_floor if config.building.lobby_floor is not None else floors[0]
    requests: list[Request] = []
    ticks = 0
    while len(requests) < count:
        src = lobby if rng.random() < LOBBY_SHARE else rng.choice(floors)
        dst = rng.choice(floors)
        if dst == src or not any(e.serves(src) and e.serves(dst) for e in config.building.elevators):
            continue
        low = int(gap_s[0] * TICKS_PER_SECOND)
        ticks += max(1, rng.randint(low, int(gap_s[1] * TICKS_PER_SECOND)))
        requests.append(Request(f"R{len(requests) + 1}", ticks / TICKS_PER_SECOND, src, dst))
    return requests


def p3_building(kind: str) -> SimConfig:
    """Returns one building of check P3, boarding std 0, where nobody fills an elevator.

    kind: "example" (the contract's example), "zero_doors" (three elevators, one with doors that open and
    close in no time), "skipping" (three elevators, one stopping only at every third floor), "bursty"
    (the zero_doors building; its requests come in bursts, see p3_requests) or "sixteen" (16 elevators,
    the most a config may hold, with different speeds, doors and first floors).
    """
    if kind == "example":
        return helpers.example_config(0.0)
    shape = helpers.example_raw()["building"]["elevators"][0]
    shape["boarding_time_s"]["std"] = 0.0
    shape["max_persons"] = 20
    shape["max_weight_kg"] = 2000
    floors = {"min": 0, "max": 15}
    if kind == "sixteen":
        many = []
        for k in range(state.LIMIT_ELEVATORS):
            item = dict(shape, id=f"E{k + 1}", floors=floors, initial_floor=k)
            item["max_speed_floors_per_s"] = 1.0 + 0.1 * (k % 4)
            item["door_open_s"] = 0.5 * (k % 3)
            many.append(item)
        raw = {"seed": 7, "building": {"name": kind, "floors": floors, "elevators": many}}
        return contract_io.parse_config(raw)
    first = dict(shape, id="E1", floors=floors, initial_floor=0)
    second = dict(shape, id="E2", floors=floors, initial_floor=9, max_speed_floors_per_s=1.6)
    third = dict(shape, id="E3", floors=floors, initial_floor=15, acceleration_floors_per_s2=0.8)
    if kind in ("zero_doors", "bursty"):
        second = dict(second, door_open_s=0.0, door_close_s=0.0)
    else:
        third = dict(third, floors=[0, 3, 6, 9, 12, 15])
    raw = {"seed": 7, "building": {"name": kind, "floors": floors, "elevators": [first, second, third]}}
    return contract_io.parse_config(raw)


def p3_requests(config: SimConfig, kind: str) -> list[Request]:
    """Returns the seeded request list of one P3 building. config, kind: as p3_building() gives them.

    "bursty": gaps drawn from P3_BURST_GAPS_S, so requests share an instant, come a hundredth apart or
    land during a stop. "sixteen": P3_SIXTEEN_REQUESTS requests. The others: P3_REQUESTS, P3_GAPS_S apart.
    """
    if kind == "sixteen":
        return seeded_requests(config, P3_SEED, P3_SIXTEEN_REQUESTS, P3_GAPS_S)
    requests = seeded_requests(config, P3_SEED, P3_REQUESTS, P3_GAPS_S)
    if kind != "bursty":
        return requests
    rng = random.Random(P3_SEED)
    ticks = TICKS_PER_SECOND  # the first request at 1.00 s
    bursty: list[Request] = []
    for rq in requests:
        bursty.append(Request(rq.request_id, ticks / TICKS_PER_SECOND, rq.src, rq.dst))
        ticks += int(rng.choice(P3_BURST_GAPS_S) * TICKS_PER_SECOND)
    return bursty


def winner(costs: list[float], pickups: list[float]) -> int:
    """Returns the place of the winner by the tie rules of BUILD_SPEC 8.2 when every candidate has room:
    the lowest cost within TIE_BAND_S, then the earliest pickup within TIE_BAND_S, then the first.

    costs, pickups: per candidate, in config order, seconds. Written here on its own, from the spec.
    """
    lowest = min(costs)
    near = [k for k in range(len(costs)) if costs[k] <= lowest + TIE_BAND_S]
    earliest = min(pickups[k] for k in near)
    return [k for k in near if pickups[k] <= earliest + TIE_BAND_S][0]


def dropoffs(config: SimConfig, requests: list[Request], answers: list[str]) -> dict[int, Any]:
    """Runs the simulator with fixed answers and returns its passengers by number.

    config: the building. requests: the requests. answers: the elevator of each, in order.
    """
    recording = engine.run(config, requests, engine.RunSettings(), helpers.Script(answers))
    return {p.number: p for p in recording.passengers}


def configured_twin(raw: dict[str, Any]) -> TwinAllocator:
    """Returns a twin that took a config. raw: the config as parsed JSON."""
    twin = TwinAllocator()
    assert json.loads(twin.handle_line(json.dumps({"type": "config", "body": raw}))) == {
        "type": "ack",
        "body": {},
    }
    return twin


def reply_of(twin: TwinAllocator, kind: str, body: object) -> dict[str, Any]:
    """Returns the parsed reply of a twin to one message. twin: the allocator. kind, body: the message."""
    parsed: dict[str, Any] = json.loads(twin.handle_line(json.dumps({"type": kind, "body": body})))
    return parsed


# ---------------------------------------------------------------------------
# TESTS: the method, by hand
# ---------------------------------------------------------------------------


def test_tc_lat_1_least_added_time_is_the_default_and_both_methods_can_be_chosen() -> None:
    """TC-LAT-1: after a config the method is least_added_time (PLAN I1, from M2b on); `method` takes
    both names and refuses others; a new config resets it to least_added_time."""
    twin = configured_twin(helpers.example_raw())
    assert reply_of(twin, "info", {})["body"]["method"] == LAT
    assert reply_of(twin, "method", {"name": NEAREST})["type"] == "ack"
    assert reply_of(twin, "info", {})["body"]["method"] == NEAREST
    assert reply_of(twin, "method", {"name": LAT})["type"] == "ack"
    assert reply_of(twin, "method", {"name": "fastest"})["type"] == "error"
    assert reply_of(twin, "method", {"name": NEAREST})["type"] == "ack"
    assert reply_of(twin, "config", helpers.example_raw())["type"] == "ack"
    assert reply_of(twin, "info", {})["body"]["method"] == LAT


def test_tc_lat_2_the_two_request_example_of_plan_m2b() -> None:
    """TC-LAT-2: R1 at 3.10 from 0 to 7, R2 at 9.85 from 0 to 12 on the contract's example, std 0: with
    Least added time R2 rides E2, pickup 22.98, drop-off 40.98; Nearest elevator gives it to E1 (pickup
    39.33, drop-off 62.70). The explanation of R2 names both candidates, E2 the cheaper."""
    requests = [Request("R1", 3.1, 0, 7), Request("R2", 9.85, 0, 12)]
    recording, twin = run(helpers.example_config(0.0), requests)
    second = passenger(recording, "R2")
    assert second.elevator == "E2"
    assert second.pickup_s == pytest.approx(22.98, abs=TWO_DECIMALS)
    assert second.dropoff_s == pytest.approx(40.98, abs=TWO_DECIMALS)
    body = twin.bodies[1]
    assert (body["number"], body["method"], body["chosen"], body["next"]) == (2, LAT, "E2", None)
    e1, e2 = twin.explains[1]
    assert [e1["elevator_id"], e2["elevator_id"]] == ["E1", "E2"]
    assert e2["cost_s"] < e1["cost_s"] and e1["has_room"] and e2["has_room"]
    assert e2["pickup_s"] == second.pickup_s and e2["added_s"] == 0.0 and e2["new_left"] == 0
    assert e2["cost_s"] == e2["own_s"] + e2["added_s"]
    assert e2["own_s"] == second.dropoff_s - 9.85
    assert [row["elevator_id"] for row in twin.explains[0]] == ["E1"]  # R1 to 7: E2 does not stop there
    nearest, _ = run(helpers.example_config(0.0), requests, NEAREST)
    assert passenger(nearest, "R2").elevator == "E1"
    assert passenger(nearest, "R2").pickup_s == pytest.approx(39.33, abs=TWO_DECIMALS)
    assert passenger(nearest, "R2").dropoff_s == pytest.approx(62.70, abs=TWO_DECIMALS)


def test_tc_lat_3_a_full_elevator_takes_its_twelfth_and_leaves_the_thirteenth_behind() -> None:
    """TC-LAT-3: a stored list: 13 requests from floor 0 at 1.00 to 1.12, to floors 1 to 9, 1 to 4 again
    (E2 stops at none of them, so E1 is the only candidate). E1 takes 12 (960 kg of 1000) and leaves R13
    behind; the allocator predicted both: R12's explanation has room and its pickup is the run's, R13's
    has none (one newly left behind, no pickup, arrival 3.00 when the doors opened, D19), and the forecast
    after R13 gives it no times. The same 13 with R13 going to floor 12: E2 has room and gets it."""
    floors = [1, 2, 3, 4, 5, 6, 7, 8, 9, 1, 2, 3, 4]
    requests = [Request(f"R{k + 1}", 1.0 + k / 100.0, 0, floors[k]) for k in range(13)]
    recording, twin = run(helpers.example_config(0.0), requests)
    for k in range(12):
        assert passenger(recording, f"R{k + 1}").pickup_s == pytest.approx(3.0, abs=TWO_DECIMALS)
    assert passenger(recording, "R13").left_s is not None
    twelfth = twin.explains[11]
    assert [row["elevator_id"] for row in twelfth] == ["E1"]
    assert twelfth[0]["has_room"] and twelfth[0]["new_left"] == 0
    assert twelfth[0]["pickup_s"] == passenger(recording, "R12").pickup_s
    thirteenth = twin.explains[12][0]
    assert thirteenth["has_room"] is False and thirteenth["new_left"] == 1
    assert thirteenth["pickup_s"] is None and thirteenth["arrival_s"] == 3.0
    assert thirteenth["cost_s"] is None and thirteenth["own_s"] is None and thirteenth["added_s"] is None
    other = requests[:12] + [Request("R13", 1.12, 0, 12)]
    moved, twin = run(helpers.example_config(0.0), other)
    assert passenger(moved, "R13").elevator == "E2" and passenger(moved, "R13").left_s is None
    e1, e2 = twin.explains[12]
    assert (e1["has_room"], e1["new_left"], e2["has_room"], e2["new_left"]) == (False, 1, True, 0)


def test_tc_lat_3b_the_forecast_after_the_thirteenth_gives_it_no_times() -> None:
    """TC-LAT-3b: the stored list of TC-LAT-3: `predict` right after R13 gives R1 to R12 their pickup at
    3.00 and R13 none (null: it will ask again), as the run does."""
    floors = [1, 2, 3, 4, 5, 6, 7, 8, 9, 1, 2, 3, 4]
    requests = [Request(f"R{k + 1}", 1.0 + k / 100.0, 0, floors[k]) for k in range(13)]
    world, _ = helpers.run_twin(helpers.example_config(0.0), requests, ask_predict=True)
    last = world.predicts[12]
    for number in range(1, 13):
        assert helpers.forecast_of(last, number)["pickup_s"] == world.trips[number - 1].pickup_s
    row = helpers.forecast_of(last, 13)
    assert row["pickup_s"] is None and row["dropoff_s"] is None


def test_tc_lat_4_ties_go_by_cost_then_pickup_then_config_order() -> None:
    """TC-LAT-4: the choice of BUILD_SPEC 8.2 on hand-made candidate numbers: costs within TIE_BAND_S
    are equal and the earlier pickup wins; a pickup later than the earliest by less than the band counts
    as equal, so the first in the config wins even when the second has the earliest pickup; later by more
    than the band, it loses; a cost lower by more than the band wins outright; any elevator with room
    beats every one without; without room: the fewest newly left behind, then the earliest arrival
    (within the band), then the first."""
    a = model.Allocator()
    a.explanation.candidates = [state.Candidate(), state.Candidate(), state.Candidate()]

    def room(e: int, cost: float, pickup: float) -> None:
        """Gives elevator e room, a cost and a pickup, in seconds."""
        a.explanation.candidates[e] = state.Candidate(True, True, 0, cost, cost, 0.0, pickup, pickup)

    def no_room(e: int, new_left: int, arrival: float | None) -> None:
        """Gives elevator e no room: new_left newly left behind and an arrival, in seconds or None."""
        a.explanation.candidates[e] = state.Candidate(True, False, new_left, None, None, None, None, arrival)

    room(0, 10.0 + 0.5 * TIE_BAND_S, 5.0)
    room(1, 10.0, 4.0)
    room(2, 10.0 + 2.0 * TIE_BAND_S, 1.0)
    assert methods.choose_least(a) == 1  # E3's cost is out of the band; E1 and E2 tie, E2 is earlier
    room(1, 10.0, 5.0 + 0.5 * TIE_BAND_S)
    assert methods.choose_least(a) == 0  # costs and pickups both tie: the first in the config
    room(0, 10.0, 5.0 + 0.5 * TIE_BAND_S)
    room(1, 10.0, 5.0)
    assert methods.choose_least(a) == 0  # E2's pickup is the earliest, but E1's is within the band
    room(0, 10.0, 5.0 + 2.0 * TIE_BAND_S)
    assert methods.choose_least(a) == 1  # E1's pickup is later by more than the band: E2 wins
    room(0, 10.0 + 2.0 * TIE_BAND_S, 0.0)
    assert methods.choose_least(a) == 1  # lower by more than the band
    no_room(1, 1, 0.0)
    no_room(2, 0, 0.0)  # never happens with room, but shows that room is asked first
    assert methods.choose_least(a) == 0
    no_room(0, 2, 0.0)
    no_room(2, 1, 3.0)
    assert methods.choose_least(a) == 1  # one newly left each: the earlier arrival
    no_room(1, 1, 3.0 + 0.5 * TIE_BAND_S)
    assert methods.choose_least(a) == 1  # arrivals tie: the first of the two
    no_room(1, 1, None)
    assert methods.choose_least(a) == 2  # no arrival at all counts as never
    a.explanation.candidates[2] = state.Candidate()  # not a candidate: never chosen
    assert methods.choose_least(a) == 1


def test_tc_lat_5_two_equal_elevators_go_to_the_first_in_the_config() -> None:
    """TC-LAT-5: two elevators that differ only in their ids, idle at the same floor: the costs and
    pickups are exactly equal, so the first in the config wins, whichever id it has."""
    raw = helpers.example_raw()
    first = raw["building"]["elevators"][0]
    first["boarding_time_s"]["std"] = 0.0
    for ids in (("A", "B"), ("B", "A")):
        raw["building"]["elevators"] = [dict(first, id=ids[0]), dict(first, id=ids[1])]
        twin = configured_twin(raw)
        body = {"request_id": "R1", "time_s": 1.0, "src": 3, "dst": 9}
        assert reply_of(twin, "request", body)["body"]["elevator_id"] == ids[0]
        _, candidates = explain_all(twin)
        assert candidates[0]["cost_s"] == candidates[1]["cost_s"]


def test_tc_lat_6_a_copy_that_overruns_counts_as_no_room(monkeypatch: pytest.MonkeyPatch) -> None:
    """TC-LAT-6: a look-ahead copy of E2 that hits MAX_PLAY_EVENTS makes E2 an elevator with no room and
    a very large new_left (NEW_LEFT_OVERRUN), so E1 gets R2 although E2 is the cheaper one (TC-LAT-2);
    play_overruns counts the copies."""
    real = elevator_machine.play_to_end

    def overrun_e2(machine: Any) -> int:
        """Runs a copy as play_to_end does, but a copy of E2 overruns. machine: the copy."""
        if machine.model.id == "E2":
            raise PlayOverrun("a planted overrun")
        events: int = real(machine)
        return events

    monkeypatch.setattr(model, "play_to_end", overrun_e2)
    twin = configured_twin(helpers.example_raw())
    reply_of(twin, "request", {"request_id": "R1", "time_s": 3.1, "src": 0, "dst": 7})
    body = {"request_id": "R2", "time_s": 9.85, "src": 0, "dst": 12}
    assert reply_of(twin, "request", body)["body"]["elevator_id"] == "E1"
    _, candidates = explain_all(twin)
    assert candidates[1]["has_room"] is False and candidates[1]["new_left"] == methods.NEW_LEFT_OVERRUN
    assert candidates[1]["cost_s"] is None
    assert reply_of(twin, "info", {})["body"]["counters"]["play_overruns"] >= 1


# ---------------------------------------------------------------------------
# TESTS: explain
# ---------------------------------------------------------------------------


def test_tc_lat_7_explain_before_a_request_paging_and_bad_bodies() -> None:
    """TC-LAT-7: explain before a config and before the first request is an error in plain words; a new
    config forgets the last explanation; pages hold PAGE candidates in config order, `next` is null on
    the last; `from` at or beyond the end, negative, not whole, missing or with another key is an error;
    an error changes nothing."""
    assert reply_of(TwinAllocator(), "explain", {"from": 0})["type"] == "error"
    raw = helpers.example_raw()
    shape = raw["building"]["elevators"][0]
    shape["boarding_time_s"]["std"] = 0.0
    count = PAGE + 3
    raw["building"]["elevators"] = [dict(shape, id=f"E{k + 1}", initial_floor=k) for k in range(count)]
    twin = configured_twin(raw)
    refused = reply_of(twin, "explain", {"from": 0})
    assert refused["type"] == "error" and "request" in refused["body"]["message"]
    reply_of(twin, "request", {"request_id": "R1", "time_s": 1.0, "src": 0, "dst": 5})
    first = reply_of(twin, "explain", {"from": 0})["body"]
    assert len(first["candidates"]) == PAGE and first["next"] == PAGE
    assert [row["elevator_id"] for row in first["candidates"]] == [f"E{k + 1}" for k in range(PAGE)]
    assert list(first["candidates"][0]) == CANDIDATE_KEYS
    second = reply_of(twin, "explain", {"from": PAGE})["body"]
    assert len(second["candidates"]) == 3 and second["next"] is None
    assert reply_of(twin, "explain", {"from": 2})["body"]["next"] == 2 + PAGE
    before = json.dumps(reply_of(twin, "explain", {"from": 0}))
    for bad in ({"from": count}, {"from": -1}, {"from": 0.5}, {"from": True}, {}, {"from": 0, "x": 1}):
        assert reply_of(twin, "explain", bad)["type"] == "error", bad
    assert json.dumps(reply_of(twin, "explain", {"from": 0})) == before
    assert reply_of(twin, "config", raw)["type"] == "ack"
    assert reply_of(twin, "explain", {"from": 0})["type"] == "error"


def test_tc_lat_8_explain_under_nearest_elevator() -> None:
    """TC-LAT-8: under Nearest elevator `explain` lists the candidates in config order with has_room =
    "not reported full" and null for every time and for new_left: the method reads only the reports.
    An elevator out of service is not a candidate."""
    twin = configured_twin(helpers.example_raw())
    reply_of(twin, "method", {"name": NEAREST})
    body = {"elevator_id": "E1", "time_s": 0.5, "floor": 0, "queue": [], "persons": 13, "load_kg": 1040}
    reply_of(twin, "state", body)
    reply_of(twin, "request", {"request_id": "R1", "time_s": 1.0, "src": 0, "dst": 12})
    first, candidates = explain_all(twin)
    assert (first["number"], first["method"], first["chosen"]) == (1, NEAREST, "E2")
    assert candidates[0] == dict.fromkeys(CANDIDATE_KEYS, None) | {"elevator_id": "E1", "has_room": False}
    assert candidates[1] == dict.fromkeys(CANDIDATE_KEYS, None) | {"elevator_id": "E2", "has_room": True}
    reply_of(twin, "service", {"elevator_id": "E2", "time_s": 1.5, "in_service": False})
    reply_of(twin, "request", {"request_id": "R2", "time_s": 2.0, "src": 0, "dst": 12})
    _, candidates = explain_all(twin)
    assert [row["elevator_id"] for row in candidates] == ["E1"]


def test_tc_lat_9_the_largest_explain_page_fits_the_reply_limit() -> None:
    """TC-LAT-9 (D49): the largest `explain` page fits LIMIT_REPLY_BYTES: 16 elevators with 31-byte ids
    over 128 floors, every one a candidate with room (every number present), a full page of PAGE with
    more behind it, every number counted at its longest text. The page from PAGE on is as long."""
    raw = helpers.example_raw()
    shape = raw["building"]["elevators"][0]
    shape["boarding_time_s"]["std"] = 0.0
    shape["floors"] = {"min": 0, "max": state.LIMIT_FLOORS - 1}
    raw["building"]["floors"] = shape["floors"]
    ids = [f"E{k:02d}".ljust(state.LIMIT_ID_BYTES, "x") for k in range(state.LIMIT_ELEVATORS)]
    raw["building"]["elevators"] = [
        dict(shape, id=ids[k], initial_floor=k * SPACING) for k in range(state.LIMIT_ELEVATORS)
    ]
    twin = configured_twin(raw)
    long_id = "R".ljust(state.LIMIT_ID_BYTES, "x")
    reply_of(twin, "request", {"request_id": long_id, "time_s": 1.0, "src": 64, "dst": 0})
    longest = 0
    for start in (0, PAGE):
        line = twin.handle_line(json.dumps({"type": "explain", "body": {"from": start}}))
        page = json.loads(line)["body"]
        assert len(page["candidates"]) == PAGE
        assert all(row["has_room"] and row["cost_s"] is not None for row in page["candidates"])
        longest = max(longest, stretched_length(line) + 1)  # the newline counts too
    print(f"largest explain page: {longest} bytes; limit {state.LIMIT_REPLY_BYTES}")
    assert longest <= state.LIMIT_REPLY_BYTES


def test_tc_lat_10_a_bad_line_after_a_request_keeps_the_explanation() -> None:
    """TC-LAT-10: after R2 of the example, bad lines (a request back in time, one with no candidate, a
    broken line) change nothing: the explanation and the next answer stay as they were."""
    twin = configured_twin(helpers.example_raw())
    for body in (
        {"request_id": "R1", "time_s": 3.1, "src": 0, "dst": 7},
        {"request_id": "R2", "time_s": 9.85, "src": 0, "dst": 12},
    ):
        reply_of(twin, "request", body)
    before = explain_all(twin)
    reply_of(twin, "service", {"elevator_id": "E1", "time_s": 10.0, "in_service": False})
    assert reply_of(twin, "request", {"request_id": "X", "time_s": 10.0, "src": -2, "dst": 5})["type"] == (
        "error"
    )
    assert reply_of(twin, "request", {"request_id": "Y", "time_s": 1.0, "src": 0, "dst": 12})["type"] == (
        "error"
    )
    assert twin.handle_line('{"type":"request","body":{').startswith('{"type":"error"')
    assert explain_all(twin) == before


# ---------------------------------------------------------------------------
# TESTS: the work counters (BUILD_SPEC 7, check P9)
# ---------------------------------------------------------------------------


def test_tc_lat_11_the_work_of_one_request_by_hand() -> None:
    """TC-LAT-11: R1 at 1.00 from 0 to 12 on the example, both elevators idle: Least added time plays E1
    (7 events: open, board, close, leave, open at 12, exit, close) and E2 (8: it fetches the passenger
    from 10 first) once each with the passenger; the plans without it are empty. Copies: the new
    passenger into each copy, then the one trip of the chosen E1 when the model assigns it: 3. `predict`
    and a state report after the request change neither number; under Nearest elevator there is no
    look-ahead (0 events) and the assignment copies one trip."""
    twin = configured_twin(helpers.example_raw())
    assert reply_of(twin, "request", {"request_id": "R1", "time_s": 1.0, "src": 0, "dst": 12})["body"] == {
        "request_id": "R1",
        "elevator_id": "E1",
    }
    counters = reply_of(twin, "info", {})["body"]["counters"]
    assert (counters["events"], counters["visits"]) == (15, 3)
    assert reply_of(twin, "predict", {"from": 0})["body"]["counters"] == counters
    body = {"elevator_id": "E1", "time_s": 1.0, "floor": 0, "queue": [0], "persons": 0, "load_kg": 0.0}
    reply_of(twin, "state", body)
    assert reply_of(twin, "info", {})["body"]["counters"] == counters
    reply_of(twin, "method", {"name": NEAREST})
    reply_of(twin, "request", {"request_id": "R2", "time_s": 2.0, "src": 12, "dst": 0})  # to idle E2
    counters = reply_of(twin, "info", {})["body"]["counters"]
    assert (counters["events"], counters["visits"]) == (0, 1)


def stress_work() -> tuple[CountingTwin, int]:
    """Runs the stress run of check P9 and returns the twin, with its notes (the work, the open trips
    and the candidates of every request, its last counters in twin.a.counters), and the passengers left
    behind. The building is tower_small_elevators (4 elevators for 6 persons); STRESS_REQUESTS seeded
    requests (seeded_requests, seed STRESS_SEED) come 1 to 5 s apart."""
    config = contract_io.load_config(helpers.REPO_ROOT / "scenarios" / "tower_small_elevators.config.json")
    gap = (STRESS_GAP_S - 2.0, STRESS_GAP_S + 2.0)
    requests = seeded_requests(config, STRESS_SEED, STRESS_REQUESTS, gap)
    twin = CountingTwin()
    recording, _ = run(config, requests, twin=twin)
    left = 0
    for p in recording.passengers:
        if p.left_s is not None:
            left += 1
    return twin, left


def test_tc_lat_12_the_work_per_request_stays_under_its_budget() -> None:
    """TC-LAT-12: check P9: on the stress run (300 requests 1 to 5 s apart on the small elevators, which
    leave passengers behind) every request plays at most the machine events and copies at most the trips
    that helpers.work_budget allows for the trips open when it came (the one rule of check P9, D53); the
    counters that must stay 0 do. A look-ahead that copies every open trip of the building, not only the
    elevator's own (the planted "scan every trip", PB-21), fails this test. Not slow (under a second), so
    --quick keeps it. Also BUILD_SPEC 8.2: an elevator has room exactly when nobody is newly left behind,
    for every candidate of every request, some without room."""
    twin, left = stress_work()
    counters = dataclasses.asdict(twin.a.counters)
    most_events = max(events for events, _ in twin.work)
    most_visits = max(visits for _, visits in twin.work)
    print(
        f"stress: {len(twin.work)} requests, {left} left behind, most events {most_events}, "
        f"visits {most_visits}, most open trips {max(twin.open_trips)}"
    )
    assert len(twin.work) >= STRESS_REQUESTS and left >= 1
    assert len(twin.open_trips) == len(twin.work) and most_events > 0 and most_visits > 0
    found = helpers.over_work_budget(twin.work, twin.open_trips)
    assert found == [], "\n".join(found[:20])
    assert (counters["contradictions"], counters["play_overruns"]) == (0, 0)
    explains = twin.explains
    without_room = 0
    for rows in explains:
        for row in rows:
            assert row["has_room"] == (row["new_left"] == 0), row
            without_room += not row["has_room"]
    assert without_room >= 1


# ---------------------------------------------------------------------------
# TESTS: against the simulator and the prototype (checks P3 and P5)
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class ReplayFacts:
    """What check_p3() compared. compared: candidate costs. several: requests with more than one
    candidate. chosen: the ids of the elevators that won, in order of the requests."""

    compared: int
    several: int
    chosen: list[str]


def check_p3(config: SimConfig, requests: list[Request], recording: Any, explains: list[Any]) -> ReplayFacts:
    """Checks P3 (BUILD_SPEC 11) on one run and returns what it compared; fails the test on a difference.

    config, requests: the run's building and requests (std 0, nobody left behind). recording: the run.
    explains: the candidates of every request's explanation, in order (ExplainingTwin.explains).
    For request i: the candidates explain lists are exactly the elevators that stop at both floors, in
    config order (all are in service); for each, the simulation of requests 1 to i-1 (D0) and the same
    with request i forced onto it (D1) give own = D1[i] - t_i and added = the sum over earlier passengers
    of D1[k] - D0[k], in order of number; explain's own_s, added_s and pickup_s equal them within REPLAY_S,
    its cost_s is own_s + added_s exactly, and the answer is the winner by the tie rules on these numbers.
    """
    assert all(p.left_s is None for p in recording.passengers)
    answers = [p.elevator for p in recording.passengers]
    facts = ReplayFacts(0, 0, answers)
    for i in range(1, len(requests) + 1):
        rq = requests[i - 1]
        rows = explains[i - 1]
        expected = []
        for elevator in config.building.elevators:
            if elevator.serves(rq.src) and elevator.serves(rq.dst):
                expected.append(elevator.id)
        assert [row["elevator_id"] for row in rows] == expected, i
        before = dropoffs(config, requests[: i - 1], answers[: i - 1]) if i > 1 else {}
        costs: list[float] = []
        pickups: list[float] = []
        for row in rows:
            after = dropoffs(config, requests[:i], [*answers[: i - 1], row["elevator_id"]])
            own = after[i].dropoff_s - rq.time_s
            added = 0.0
            for k in range(1, i):
                added += after[k].dropoff_s - before[k].dropoff_s
            where = f"request {i} on {row['elevator_id']}"
            assert row["has_room"] and row["new_left"] == 0, where
            assert row["own_s"] == pytest.approx(own, abs=REPLAY_S), where
            assert row["added_s"] == pytest.approx(added, abs=REPLAY_S), where
            assert row["cost_s"] == row["own_s"] + row["added_s"], where
            assert row["cost_s"] == pytest.approx(own + added, abs=REPLAY_S), where
            assert row["pickup_s"] == pytest.approx(after[i].pickup_s, abs=REPLAY_S), where
            costs.append(own + added)
            pickups.append(after[i].pickup_s)
            facts.compared += 1
        facts.several += len(costs) > 1
        assert rows[winner(costs, pickups)]["elevator_id"] == answers[i - 1], i
    return facts


@pytest.mark.parametrize("kind", P3_KINDS)
def test_tc_lat_13_every_cost_equals_a_replay_of_the_requests_so_far(kind: str) -> None:
    """TC-LAT-13: check P3, std 0, nobody left behind, by check_p3(): for every request i, explain lists
    exactly the elevators that stop at both floors; for each of them its own_s, added_s and pickup_s
    equal a replay of the simulator (requests 1 to i-1, then the same with request i forced onto it),
    its cost_s is own_s + added_s, and the answer is the winner by the tie rules on the replayed numbers.
    On the contract's example, a building with doors of no time, one with an elevator that skips floors,
    the doors-of-no-time building with requests at the same instant, a hundredth apart and during stops,
    and 16 elevators. In the first four every elevator wins at least once."""
    config = p3_building(kind)
    if kind == "skipping":
        assert helpers.has_skipping_elevator(config)
    requests = p3_requests(config, kind)
    recording, twin = run(config, requests)
    facts = check_p3(config, requests, recording, twin.explains)
    print(kind, facts.compared, "costs compared,", facts.several, "requests with more than one candidate")
    assert facts.several >= 5 and len(set(facts.chosen)) >= 2
    if kind in P3_EVERY_ELEVATOR:
        assert {elevator.id for elevator in config.building.elevators} == set(facts.chosen)
    if kind == "bursty":
        times = [rq.time_s for rq in requests]
        assert len(set(times)) < len(times)  # some requests share an instant
        assert any(round(b - a, 2) == 0.01 for a, b in zip(times, times[1:], strict=False))


def test_tc_lat_14_the_stored_prototype_answers_come_out_of_least_added_time() -> None:
    """TC-LAT-14: check P5 for Least added time, the twin choosing: every stored scenario of
    tests/vectors/prototype_answers.json gives the stored elevator, PICKUP and DROPOFF of every request
    under least_added_time, to the last digit (TC-ENG-45 gives the engine the stored elevators; here the
    twin must find them)."""
    stored = json.loads((helpers.REPO_ROOT / "tests" / "vectors" / "prototype_answers.json").read_text())
    trips = 0
    for scenario in stored["scenarios"]:
        raw = json.loads((helpers.REPO_ROOT / "scenarios" / scenario["config"]).read_text(encoding="utf-8"))
        for item in raw["building"]["elevators"]:
            item["boarding_time_s"]["std"] = scenario["boarding_std"]
        config = contract_io.parse_config(raw)
        requests = [Request(row[0], row[1], row[2], row[3]) for row in scenario["requests"]]
        if LAT not in scenario["answers"]:
            continue  # stored for Nearest elevator only: the prototype's Least added time met a tie there
        rows = scenario["answers"][LAT]
        recording, _ = run(config, requests, LAT)
        got = [[p.id, p.elevator, p.pickup_s, p.dropoff_s] for p in recording.passengers]
        assert got == rows, scenario["name"]
        trips += len(rows)
    assert trips > 200


# ---------------------------------------------------------------------------
# TESTS: the sum of added times, on a stream the engine never sends
# ---------------------------------------------------------------------------


def plans_of(a: model.Allocator, e: int, p: Trip) -> tuple[list[Any], list[Any]]:
    """Returns the plan of one elevator without and with a new passenger, as two lists of trip copies.

    a: a copy of the allocator, caught up to the request's time; it is used up. e: the elevator's index.
    p: the new passenger. Each list holds, per open trip of a.trips, the copy's result for that trip.
    """
    model.look_ahead(a, e, p.t_req)
    before = [copy.copy(trip) for trip in a.scratch[: len(a.trips)]]
    model.look_ahead(a, e, p.t_req, p)
    after = [copy.copy(trip) for trip in a.scratch[: len(a.trips)]]
    return before, after


def test_tc_lat_15_added_counts_only_the_passengers_who_arrive_in_both_plans() -> None:
    """TC-LAT-15: BUILD_SPEC 8.2: `added` sums after.dropoff - before.dropoff only over the passengers of
    the candidate who arrive in both plans. The engine never makes a passenger who is left behind without
    the new passenger arrive with it while nobody is newly left behind (2,000 seeded runs searched), but
    the contradiction stream of check P6 does. For every candidate with room, explain's added_s equals
    the sum over a separate before and after look-ahead of a copy of the allocator taken just before the
    request; on each stream of RESCUE_SEEDS at least one candidate has a passenger left behind in before
    who arrives in after, and there counting that passenger would give another sum."""
    checked = 0
    rescued = 0
    for seed in RESCUE_SEEDS:
        found = added_checks(seed)
        assert found[1] >= 1, seed
        checked += found[0]
        rescued += found[1]
    print(
        f"{checked} candidates with room checked, {rescued} passengers left behind only without the new one"
    )
    assert checked >= 50 and rescued >= len(RESCUE_SEEDS)


def added_checks(seed: int) -> tuple[int, int]:
    """Checks explain's added_s on one contradiction stream (TC-LAT-15) and returns how many candidates
    with room it checked and how many passengers were left behind only in the plan without the new one.

    seed: the seed of test_parity.contradiction_stream.
    """
    twin = TwinAllocator()
    checked = 0
    rescued = 0
    for line in test_parity.contradiction_stream(seed):
        text = line.decode("utf-8")
        message = json.loads(text)
        saved = copy.deepcopy(twin.a)
        reply = json.loads(twin.handle_line(text))
        if reply["type"] != "response":
            continue
        body = message["body"]
        _, rows = explain_all(twin)
        by_id = {row["elevator_id"]: row for row in rows}
        assert saved.config is not None
        for e, elevator in enumerate(saved.config.building.elevators):
            row = by_id.get(elevator.id)
            if row is not None:
                assert row["has_room"] == (row["new_left"] == 0), row  # also after an overrun
            if row is None or not row["has_room"]:
                continue
            a = copy.deepcopy(saved)
            for k in range(len(a.elevators)):
                model.catch_up(a, k, body["time_s"])
            number = a.requests + 1
            rid = body["request_id"]
            p = Trip(number, rid, rid, body["time_s"], body["time_s"], body["src"], body["dst"])
            before, after = plans_of(a, e, p)
            mine = [k for k in range(len(a.trips)) if a.trips[k].elevator == e]
            mine.sort(key=lambda k: a.trips[k].trip.number)
            added = 0.0
            for k in mine:
                if after[k].dropoff_s is not None and before[k].dropoff_s is not None:
                    added = added + (after[k].dropoff_s - before[k].dropoff_s)
                if before[k].left_s is not None and after[k].dropoff_s is not None:
                    rescued += 1  # a sum over every passenger would count a drop-off that before lacks
            assert row["added_s"] == added, (body["request_id"], elevator.id)
            assert row["cost_s"] == row["own_s"] + row["added_s"]
            checked += 1
    return checked, rescued


# ---------------------------------------------------------------------------
# TESTS: the order of the sum of added times (BUILD_SPEC 8.2 and section 1 rule 7)
# ---------------------------------------------------------------------------


def test_tc_lat_16_added_times_are_summed_in_order_of_number() -> None:
    """TC-LAT-16: BUILD_SPEC 8.2 and section 1 rule 7, the twin's half of TC-ALC-10: `added` is a plain
    loop in order of `number`. On the stored stream number_order.txt (one elevator, passengers of 120 kg,
    boarders moved to the end of the list by departures) the twin's added_s equals, bit for bit, the sum
    in order of number over its own look-ahead of a copy taken just before the request, for every
    candidate with room (helpers.added_sums); the sum in list order differs from it in the last bit at
    helpers.NUMBER_ORDER_CASE and nowhere else: a twin-only slip to list order fails here."""
    lines = helpers.NUMBER_ORDER_STREAM.read_text(encoding="utf-8").splitlines()
    rows = helpers.added_sums(lines)
    differ: list[tuple[int, int]] = []
    for number, e, added, in_number_order, in_list_order in rows:
        assert helpers.float_bits(added) == helpers.float_bits(in_number_order), (number, e, added)
        if helpers.float_bits(in_list_order) != helpers.float_bits(in_number_order):
            differ.append((number, e))
    print(len(rows), "candidates with room of number_order.txt summed by the twin")
    assert len(rows) >= len(lines) // 3
    assert differ == [helpers.NUMBER_ORDER_CASE], differ


def test_tc_lat_17_the_stored_order_stream_is_rebuilt_from_its_seed() -> None:
    """TC-LAT-17: tests/vectors/streams/number_order.txt comes out of tracked code, byte for byte: the
    search scenario of seed NUMBER_ORDER_SEED (helpers.search_scenario), run through the engine and the
    twin, gives message lines whose first sum that depends on its order is at NUMBER_ORDER_CASE, and the
    lines up to that request are the stored file (helpers.order_stream_text, which the search of
    helpers.search_order_cases and the rebuild of helpers.save_order_stream use)."""
    lines = helpers.search_run(helpers.NUMBER_ORDER_SEED)
    assert helpers.order_case(lines) == helpers.NUMBER_ORDER_CASE
    text = helpers.order_stream_text(helpers.NUMBER_ORDER_SEED)
    assert text == helpers.NUMBER_ORDER_STREAM.read_text(encoding="utf-8")
