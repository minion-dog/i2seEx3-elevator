"""Stress checks of milestone M2b (PLAN section 10, BUILD_SPEC section 11): the allocator under overload.

Every run here goes through the wire to the real allocator as its own process: the C stand-in when this
PC has a C compiler, else the Python twin (helpers.real_allocator). Least added time answers.

- TC-STR-1, nobody lost: 1,000 requests on tower_small_elevators, sized so that at least 20% of the
  passengers meet a full elevator: every passenger has exactly one DROPOFF, at their destination, across
  the chain of ids; after every response the model holds no open trip that the simulator has finished;
  the open trips stay inside the limit of D18; the events per request stay under their budget. The run
  time is printed.
- TC-STR-2, check P8: passengers of 120 kg on tower_overload: nobody lost, and check P1 holds.
- TC-STR-3, check P9: on the stress scenarios of the demo set (tower_overload, tower_outage) the work of
  every request stays under the budget that tests/test_lat.py names, and under the open-trip budget.
- TC-STR-4, check P9 on the run of TC-STR-1: the visits per request stay under the open-trip budget.

"Arrived", for the check "the model never holds more open trips than the simulator has passengers who
have not arrived": a passenger has arrived when the elevator leaves the floor of their drop-off (or of
the stop that left them behind). The allocator's model ends a trip only with that departure report
(BUILD_SPEC 7, D26), so at the DROPOFF itself the model still holds it, by design.

The work budget of check P9 per request. The fixed budget of tests/test_lat.py (WORK_VISITS_BUDGET) was
sized on a 300-request run; the honest work grows with the open trips. Least added time plays each
candidate twice (the copy of each of its trips, twice, and the new passenger once) and the chosen
elevator's plan is built once more when the passenger is assigned (its trips and the new one again), so
one request copies at most 3 x (open trips) + (candidates) + 1 trip records. The open-trip budget is
VISITS_PER_OPEN_TRIP x (open trips when the request came) + VISITS_PER_REQUEST. A look-ahead that copies
every open trip of the building (the planted "scan every trip") copies about 2 x candidates x (open
trips), which passes it as soon as a few trips are open.

Run: python -m pytest tests/test_stress.py -s     (-s shows the run time and the measured numbers)
The run time of the 1,000-request run is also stored in the JUnit XML that tools/test_report.py reads,
as the test-suite property "stress_run_s" (written by TC-STR-1).
"""

import bisect
import functools
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import helpers
import pytest
from test_lat import WORK_EVENTS_BUDGET, WORK_VISITS_BUDGET
from test_parity import truth_differences

from allocator.twin import state
from sim import contract_io, engine, generator, link, scenario
from sim.elevator_machine import ElevatorMachine
from sim.model import Request, SimConfig, Trip
from sim.motion import EPS
from sim.recording import Recording

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

LAT = "least_added_time"  # the method under test
NEAREST = "nearest_elevator"  # the baseline
SMALL_TOWER = scenario.SCENARIOS_DIR / "tower_small_elevators.config.json"  # 4 elevators for 6 persons
STRESS_REQUESTS = 1000  # PLAN M2b: "1,000 requests"
STRESS_PROFILE = generator.MORNING_UP  # a lobby rush: lines form at the lobby, elevators fill there
STRESS_SEED = 1  # the seed of the request list
# The mean gap, in seconds. Measured on 2 Dec 2026 with Least added time (seed 1): at 4.0 s 40.5% of the
# passengers meet a full elevator, at most 87 trips are open and the C stand-in takes 2.9 s (the twin
# 10.5 s); at 4.5 s only 0.1% meet one; at 3.0 s 57%, 313 open trips, but 32 s with C. 4.0 s gives the
# 20% of PLAN M2b with room to spare and stays far inside the 512 open trips of D18.
STRESS_GAP_S = 4.0
FULL_SHARE = 0.20  # PLAN M2b: at least this share of the passengers meets a full elevator
PREDICT_EVERY = 1  # TC-STR-1 compares the model with the simulator after every this-many responses
VISITS_PER_OPEN_TRIP = 3  # check P9: trip copies per open trip (two plays per candidate, one assignment)
VISITS_PER_REQUEST = 2 * state.LIMIT_ELEVATORS  # check P9: the new passenger, once per play, 16 at most
HEAVY_KG = 120.0  # check P8: the weight of every passenger, kilograms
STRESS_SCENARIOS = ("tower_overload", "tower_outage")  # the stress scenarios of the demo set (check P9)
RUN_TIME_PROPERTY = "stress_run_s"  # the JUnit property that carries TC-STR-1's run time

# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


@dataclass
class Watch:
    """What a run through the real allocator noted on the way.

    work: (events, visits) of every request, from `info` right after its response.
    samples: (number of requests so far, the clock in seconds, the trip numbers the model holds), from
    `predict` after every PREDICT_EVERY responses. departures: per elevator id, (time in seconds, floor)
    of every departure, in time order. counters: the allocator's counters at the end.
    """

    work: list[tuple[int, int]] = field(default_factory=list)
    samples: list[tuple[int, float, list[int]]] = field(default_factory=list)
    departures: dict[str, list[tuple[float, int]]] = field(default_factory=dict)
    counters: dict[str, int] = field(default_factory=dict)


def run_real(
    config: SimConfig, requests: list[Request], settings: engine.RunSettings, sample: bool = False
) -> tuple[Recording, Watch]:
    """Runs one scenario through the real allocator (helpers.launch_real_allocator) and returns the
    recording and what was noted on the way.

    config, requests: the scenario. settings: the engine's settings; its on_response and on_departure are
    taken here. sample: True also asks `predict` after every PREDICT_EVERY responses (Watch.samples).
    The allocator must end with exit code 0.
    """
    watch = Watch()

    def after_response(world: engine.World, trip: Trip) -> None:
        """Notes the work of this request, and every PREDICT_EVERY responses the model's open trips."""
        counters = world.allocator.info()["counters"]
        watch.work.append((counters["events"], counters["visits"]))
        if sample and trip.number % PREDICT_EVERY == 0:
            forecast = world.allocator.predict()
            assert isinstance(forecast, dict), forecast
            numbers = [row["number"] for row in forecast["trips"]]
            watch.samples.append((trip.number, world.time_s, numbers))

    def at_departure(world: engine.World, machine: ElevatorMachine) -> None:
        """Notes one departure: when, and from which floor."""
        watch.departures.setdefault(machine.model.id, []).append((world.time_s, machine.floor))

    settings.on_response = after_response
    settings.on_departure = at_departure
    with helpers.launch_real_allocator() as process:
        allocator = link.WireAllocator(process.transport)
        try:
            result = engine.run(config, requests, settings, allocator)
            watch.counters = dict(allocator.info()["counters"])
        finally:
            allocator.close()
    assert process.exit_code == 0, f"the allocator ended with exit code {process.exit_code}"
    return result, watch


def met_full_share(result: Recording, requests: list[Request]) -> float:
    """Returns the share of the passengers who were left behind at least once (met a full elevator).

    result: the run. requests: the request list; each row is one passenger.
    """
    met: list[str] = []
    for p in result.passengers:
        if p.left_s is not None and p.first_id not in met:
            met.append(p.first_id)
    return len(met) / len(requests)


def finished_at(result: Recording, watch: Watch) -> dict[int, float]:
    """Returns, per trip number, the time from which the simulator holds that trip no more, seconds.

    result: the run. watch: its departures. A trip ends when its elevator leaves the floor where it was
    left behind (it then asks again with a new trip), or leaves the floor where it was dropped off. Until
    then the allocator's model keeps it, by design (BUILD_SPEC 7: a stop ends only by its departure
    report). A trip that never ends (none here) gets infinity.
    """
    ends: dict[int, float] = {}
    for p in result.passengers:
        ends[p.number] = float("inf")
        if p.left_s is not None:
            ends[p.number] = p.left_s
            continue
        if p.dropoff_s is None:
            continue
        leaving = watch.departures.get(p.elevator, [])
        times = [when for when, _floor in leaving]
        index = bisect.bisect_left(times, p.dropoff_s)
        while index < len(leaving) and leaving[index][1] != p.dst:
            index += 1
        if index < len(leaving):
            ends[p.number] = leaving[index][0]
    return ends


def model_extras(ends: dict[int, float], watch: Watch) -> list[str]:
    """Returns, in plain words, every trip that the model held in a sample while the simulator no longer
    held it, or before it was sent. ends: finished_at() of the run. watch: its samples."""
    found: list[str] = []
    for sent, now, numbers in watch.samples:
        for number in numbers:
            if number > sent or ends[number] <= now + EPS:
                found.append(f"after request {sent} at {now} s the model holds trip {number}")
    return found


def simulator_open(ends: dict[int, float], sent: int, now: float) -> int:
    """Returns how many passengers the simulator holds after `sent` requests at time `now` (seconds):
    sent and not finished. ends: finished_at() of the run."""
    count = 0
    for number in range(1, sent + 1):
        if ends[number] > now + EPS:
            count += 1
    return count


def over_visit_budget(watch: Watch) -> list[str]:
    """Returns, in plain words, every request that copied more trips than the open-trip budget allows:
    VISITS_PER_OPEN_TRIP x (open trips when it came) + VISITS_PER_REQUEST. watch: a run with samples
    after every response; the open trips when a request came are the sample's trips but its own."""
    assert PREDICT_EVERY == 1 and len(watch.samples) == len(watch.work)
    found: list[str] = []
    for (_events, visits), (sent, _now, numbers) in zip(watch.work, watch.samples, strict=True):
        open_trips = len(numbers) - 1
        if visits > VISITS_PER_OPEN_TRIP * open_trips + VISITS_PER_REQUEST:
            found.append(f"request {sent}: {visits} visits with {open_trips} open trips")
    return found


def most_work(watch: Watch) -> tuple[int, int]:
    """Returns the most events and the most visits of one request in a run. watch: its work."""
    events = 0
    visits = 0
    for one_events, one_visits in watch.work:
        events = max(events, one_events)
        visits = max(visits, one_visits)
    return events, visits


@functools.cache
def thousand_run() -> tuple[SimConfig, list[Request], Recording, Watch, float]:
    """Runs the 1,000-request stress run once per test session and returns the building, the request
    list, the recording, what was noted on the way (with samples) and the run time in seconds.
    TC-STR-1 and TC-STR-4 read the same run; neither changes it."""
    config = contract_io.load_config(SMALL_TOWER)
    requests = generator.generate_requests(
        config, STRESS_PROFILE, STRESS_REQUESTS, STRESS_GAP_S, generator.DEFAULT_ENTRY_SHARE, STRESS_SEED
    )
    settings = engine.RunSettings(method=LAT, scenario_name="stress_1000")
    started = time.monotonic()
    result, watch = run_real(config, requests, settings, sample=True)
    return config, requests, result, watch, time.monotonic() - started


# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_tc_str_1_a_thousand_requests_in_overload_and_nobody_is_lost(
    tmp_path: Path, record_testsuite_property: Callable[[str, object], None]
) -> None:
    """TC-STR-1: PLAN M2b "nobody lost": 1,000 morning requests on tower_small_elevators, STRESS_GAP_S
    apart on average, with Least added time through the real allocator. At least 20% of the passengers
    meet a full elevator. Every passenger has exactly one DROPOFF, at their destination, across the chain
    of ids (helpers.check_run_files, which also checks P4). After every response the model holds no trip
    that the simulator has finished, so never more open trips than the simulator has passengers who have
    not arrived (left the floor of their drop-off; this file's header says why). The open trips stay
    inside LIMIT_OPEN_TRIPS (D18); the events per request stay under the budget of check P9 (the
    visits: TC-STR-4); the counters that must be 0 are 0. Prints the run time and stores it as the
    JUnit test-suite property stress_run_s."""
    config, requests, result, watch, seconds = thousand_run()
    result.save(tmp_path)
    facts = helpers.check_run_files(tmp_path, config, requests)
    share = met_full_share(result, requests)
    ends = finished_at(result, watch)
    peak = 0
    tight = 0
    for sent, now, numbers in watch.samples:
        peak = max(peak, len(numbers))
        held = simulator_open(ends, sent, now)
        assert len(numbers) <= held, (sent, len(numbers), held)
        if len(numbers) == held:
            tight += 1
    events, visits = most_work(watch)
    print(
        f"\nTC-STR-1: {STRESS_REQUESTS} requests through {helpers.real_allocator()} in {seconds:.1f} s; "
        f"{len(result.passengers)} requests sent with the retries; {share:.1%} met a full elevator; "
        f"at most {peak} open trips ({tight} of {len(watch.samples)} samples equal to the simulator's); "
        f"most work of one request: {events} events, {visits} visits"
    )
    record_testsuite_property(RUN_TIME_PROPERTY, round(seconds, 1))
    assert facts.dropoffs == STRESS_REQUESTS and facts.left_behind > 0
    assert share >= FULL_SHARE, share
    assert model_extras(ends, watch) == []
    assert len(watch.samples) >= len(result.passengers) // PREDICT_EVERY
    assert 0 < peak <= state.LIMIT_OPEN_TRIPS
    assert 0 < events <= WORK_EVENTS_BUDGET, events
    assert watch.counters["contradictions"] == 0 and watch.counters["play_overruns"] == 0


@pytest.mark.slow
def test_tc_str_4_the_visits_per_request_of_the_thousand_requests_stay_under_the_budget() -> None:
    """TC-STR-4: check P9 on the 1,000-request run of TC-STR-1: every request copies at most
    VISITS_PER_OPEN_TRIP x (its open trips) + VISITS_PER_REQUEST trips into the scratch (the open-trip
    budget of this file's header; the fixed WORK_VISITS_BUDGET was sized on a lighter run and does not
    hold here: at most 228 visits at 82 open trips)."""
    _config, _requests, _result, watch, _seconds = thousand_run()
    _events, visits = most_work(watch)
    print(f"\nTC-STR-4: most visits of one request {visits}")
    assert visits > 0
    found = over_visit_budget(watch)
    assert found == [], "\n".join(found[:20])


@pytest.mark.slow
@pytest.mark.parametrize("method", [NEAREST, LAT])
def test_tc_str_2_passengers_of_120_kg_on_tower_overload(tmp_path: Path, method: str) -> None:
    """TC-STR-2: check P8: tower_overload with passengers of 120 kg (4 fit an elevator of 480 kg, not 6),
    through the real allocator: nobody is lost (helpers.check_run_files with 120 kg: one DROPOFF per
    passenger at their destination, and P4: never more than 4 inside), and passengers really were left
    behind. Check P1 on the same scenario (tests/test_parity.py truth_differences, the twin in this
    process): after every departure the model's riders and waiting passengers equal the simulator's,
    with no contradiction and no play overrun."""
    loaded = scenario.load_scenario(scenario.SCENARIOS_DIR / "tower_overload.scenario.json")
    settings = scenario.run_settings(loaded, method)
    settings.passenger_weight_kg = HEAVY_KG
    result, watch = run_real(loaded.config, loaded.requests, settings)
    result.save(tmp_path)
    facts = helpers.check_run_files(tmp_path, loaded.config, loaded.requests, HEAVY_KG)
    assert facts.dropoffs == len(loaded.requests) and facts.left_behind > 0
    assert watch.counters["contradictions"] == 0 and watch.counters["play_overruns"] == 0
    found, counts = truth_differences(loaded.config, loaded.requests, HEAVY_KG, method)
    print(f"\nTC-STR-2 {method}: {facts.left_behind} left behind; P1 counts {counts}")
    assert found == [], "\n".join(found[:20])
    assert counts["contradictions"] == 0 and counts["play_overruns"] == 0
    assert counts["departures"] >= len(loaded.requests) // 2 and counts["left_behind"] > 0


@pytest.mark.parametrize("name", STRESS_SCENARIOS)  # about 1 s with C or the twin: in --quick
def test_tc_str_3_the_work_per_request_stays_under_its_budget_on_the_stress_scenarios(name: str) -> None:
    """TC-STR-3: check P9 on the stress scenarios of the demo set, with Least added time through the real
    allocator: every request plays at most WORK_EVENTS_BUDGET machine events and copies at most
    WORK_VISITS_BUDGET trips (the budget tests/test_lat.py names and its planted "scan every trip" bug
    trips), and at most the open-trip budget of this file's header; the counters show real work, and the
    ones that must be 0 are 0."""
    loaded = scenario.load_scenario(scenario.SCENARIOS_DIR / f"{name}.scenario.json")
    settings = scenario.run_settings(loaded, LAT)
    result, watch = run_real(loaded.config, loaded.requests, settings, sample=True)
    events, visits = most_work(watch)
    print(f"\nTC-STR-3 {name}: {len(watch.work)} requests, most events {events}, most visits {visits}")
    assert len(watch.work) == len(result.passengers) >= len(loaded.requests)
    assert 0 < events <= WORK_EVENTS_BUDGET, events
    assert 0 < visits <= WORK_VISITS_BUDGET, visits
    found = over_visit_budget(watch)
    assert found == [], "\n".join(found[:20])
    assert watch.counters["contradictions"] == 0 and watch.counters["play_overruns"] == 0
