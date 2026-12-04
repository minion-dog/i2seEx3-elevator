"""Tests for sim/scenario.py, scenarios/scenario.schema.json and the scenario files of scenarios/.

Our scenario file (BUILD_SPEC section 9) names a class config, a request list (stored or generated),
the passenger weight and the elevators out of service. Our own code checks it; the JSON Schema says the
same for readers, and a test holds the two together on a list of broken files. The demo set and the
fixed comparison set of PLAN M2b are checked here too: every file loads, the comparison set expands to
40 scenarios whose lists are pinned by one SHA-256, and the demo scenarios do what they are for (the
by-hand times, the overload share). TC-GEN-1 to TC-GEN-13 and TC-GEN-30 to TC-GEN-32 are here; the
generator's own tests are TC-GEN-14 to TC-GEN-29 and TC-GEN-33 to TC-GEN-36 in tests/test_generator.py.

Run: python -m pytest tests/test_scenario.py
"""

import copy
import hashlib
import json
import math
from pathlib import Path
from typing import Any

import helpers
import pytest

from allocator.twin.protocol import TwinAllocator
from sim import contract_io, engine, generator, scenario
from sim.elevator_machine import IDLE
from sim.link import CallableTransport, WireAllocator
from sim.recording import Recording

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
SCENARIOS = REPO_ROOT / "scenarios"
SCHEMA_PATH = SCENARIOS / "scenario.schema.json"
DEMO_SET = (  # the demo set of BUILD_SPEC section 9
    "byhand_4_floors",
    "video_4_floors",
    "check_7_floors",
    "office_morning",
    "office_lunch",
    "office_afternoon",
    "office_mixed",
    "tower_outage",
    "tower_overload",
)
NEAREST = "nearest_elevator"  # the method that exists before Least added time
LEAST = "least_added_time"  # the best method (PLAN M2b)
OVERLOAD_SHARE = 0.20  # tower_overload: at least this share of passengers meets a full elevator (PLAN M2b)
RARELY_FULL_SHARE = 0.05  # office scenarios: at most this share of passengers meets a full elevator
BUSY_SHARE = 0.5  # office scenarios: some elevator is busy (not idle) at least this share of the run
GOOD: dict[str, Any] = {  # a scenario that loads: the by-hand building with its stored list
    "name": "a_test",
    "title": {"he": "בדיקה", "en": "A test"},
    "config": "byhand_4_floors.config.json",
    "requests": "byhand_4_floors.requests.csv",
}
TRAFFIC: dict[str, Any] = {"profile": "mixed", "requests": 20, "mean_gap_s": 5.0, "seed": 3}
SET_SIZE = 40  # the comparison set: 2 buildings x 4 profiles x 5 seeds (PLAN M2b)
SET_REQUESTS = 200  # requests per scenario of the comparison set
SET_SEEDS = (1, 2, 3, 4, 5)  # the seeds of the comparison set
# The SHA-256 of the 40 lists of the comparison set, one line per request in expansion order:
# "name,request_id,time with 2 decimals,src,dst\n". PLAN M2b: the set is committed before Least added time
# exists and is not tuned afterwards, so any change to sim/generator.py or comparison_set.json that moves
# one request must fail here. Change this value only on purpose, with its reason here.
# Changed with D50 amended on 2 Dec 2026 (the lobby is the main entry floor: LOBBY_SHARE of the entry trips
# of morning_up and afternoon_down), before Least added time existed; the lunch and mixed lists did not move.
SET_SHA256 = "bf1112fed6197d6a413d3934adce171696fff05f2f586532af45c5d9df2e2fe2"
WEAK_KG = 50.0  # TC-GEN-31: an elevator that carries less than one passenger of 80 kg
BYHAND_ANSWERS = {  # who takes R1, R2, R3 with each method (scenarios/README.md, docs/07_BY_HAND.md)
    NEAREST: ("E1", "E2", "E2"),
    LEAST: ("E1", "E2", "E1"),
}
BYHAND_TIMES = {  # (id, ASSIGN, PICKUP, DROPOFF) in seconds, as worked out in scenarios/README.md
    NEAREST: (("R1", 1.0, 3.0, 12.0), ("R2", 2.0, 4.0, 13.0), ("R3", 6.5, 21.0, 28.0)),
    LEAST: (("R1", 1.0, 3.0, 18.0), ("R2", 2.0, 4.0, 13.0), ("R3", 6.5, 11.0, 18.0)),
}
BYHAND_STOPS = {  # (elevator, floor, arrive, doors open, closing start, closed, off, on), seconds,
    NEAREST: (  # in the order the doors closed
        ("E1", 0, 1.0, 3.0, 4.0, 6.0, 0, 1),
        ("E2", 3, 2.0, 4.0, 5.0, 7.0, 0, 1),
        ("E1", 3, 10.0, 12.0, 13.0, 15.0, 1, 0),
        ("E2", 0, 11.0, 13.0, 14.0, 16.0, 1, 0),
        ("E2", 2, 19.0, 21.0, 22.0, 24.0, 0, 1),
        ("E2", 3, 26.0, 28.0, 29.0, 31.0, 1, 0),
    ),
    LEAST: (
        ("E1", 0, 1.0, 3.0, 4.0, 6.0, 0, 1),
        ("E2", 3, 2.0, 4.0, 5.0, 7.0, 0, 1),
        ("E1", 2, 9.0, 11.0, 12.0, 14.0, 0, 1),
        ("E2", 0, 11.0, 13.0, 14.0, 16.0, 1, 0),
        ("E1", 3, 16.0, 18.0, 20.0, 22.0, 2, 0),
    ),
}
BYHAND_END_S = {NEAREST: 31.0, LEAST: 22.0}  # the end of each run: the last doors closed, seconds


def changed(base: dict[str, Any], **change: Any) -> dict[str, Any]:
    """Returns a deep copy of a scenario object with some keys set; a value None removes the key.

    base: the object. change: key -> new value.
    """
    obj = copy.deepcopy(base)
    for key, value in change.items():
        if value is None:
            del obj[key]
        else:
            obj[key] = value
    return obj


# Broken scenario objects that the schema can see too: (label, object, a word the message must hold).
SHAPE_BROKEN: list[tuple[str, dict[str, Any], str]] = [
    ("unknown key", changed(GOOD, colour="red"), 'unknown key "colour"'),
    ("no config", changed(GOOD, config=None), '"config" is missing'),
    ("no title", changed(GOOD, title=None), '"title" is missing'),
    ("no name", changed(GOOD, name=None), '"name" is missing'),
    ("title without he", changed(GOOD, title={"en": "A test"}), '"he" is missing'),
    ("name with a space", changed(GOOD, name="a test"), "name"),
    ("name ends with a newline", changed(GOOD, name="a_test\n"), "name"),
    ("both lists", changed(GOOD, traffic=TRAFFIC), 'exactly one of "requests" and "traffic"'),
    ("neither list", changed(GOOD, requests=None), 'exactly one of "requests" and "traffic"'),
    ("unknown profile", changed(GOOD, requests=None, traffic={**TRAFFIC, "profile": "evening"}), "profile"),
    ("traffic without seed", changed(GOOD, requests=None, traffic=changed(TRAFFIC, seed=None)), '"seed"'),
    ("traffic gap 0", changed(GOOD, requests=None, traffic={**TRAFFIC, "mean_gap_s": 0}), "mean_gap_s"),
    (
        "gap not finite",
        changed(GOOD, requests=None, traffic={**TRAFFIC, "mean_gap_s": math.inf}),
        "mean_gap_s",
    ),
    ("gap below 0.1 s", changed(GOOD, requests=None, traffic={**TRAFFIC, "mean_gap_s": 0.001}), "mean_gap_s"),
    (
        "gap above an hour",
        changed(GOOD, requests=None, traffic={**TRAFFIC, "mean_gap_s": 1e300}),
        "mean_gap_s",
    ),
    ("negative seed", changed(GOOD, requests=None, traffic={**TRAFFIC, "seed": -3}), "seed"),
    ("share above 1", changed(GOOD, requests=None, traffic={**TRAFFIC, "entry_share": 2}), "entry_share"),
    ("count 0", changed(GOOD, requests=None, traffic={**TRAFFIC, "requests": 0}), "traffic.requests"),
    ("weight as text", changed(GOOD, passenger_weight_kg="80"), "passenger_weight_kg"),
    ("weight 0", changed(GOOD, passenger_weight_kg=0), "passenger_weight_kg"),
    ("out of service not a list", changed(GOOD, out_of_service="E1"), "out_of_service"),
    ("out of service twice", changed(GOOD, out_of_service=["E1", "E1"]), "twice"),
]
# Broken scenario objects that only our code can see: they need the config or the request list.
CONTENT_BROKEN: list[tuple[str, dict[str, Any], str]] = [
    (
        "unknown elevator",
        changed(GOOD, out_of_service=["E9"]),
        'out_of_service: the building has no elevator "E9"',
    ),
    ("nobody serves a request", changed(GOOD, out_of_service=["E1", "E2"]), "no elevator in service"),
    (  # ariel_tower without E1: E2 skips floors 1 to 9, and R1 of this list goes from 1 to 4
        "only the elevator out of service serves a request",
        changed(
            GOOD,
            config="ariel_tower.config.json",
            requests="check_7_floors.requests.csv",
            out_of_service=["E1"],
        ),
        'request "R1" (floor 1 to 4): no elevator in service',
    ),
    (  # ariel_tower without E1: E2 stops at floor 0 but not at 3, and R1 of this list goes from 0 to 3
        "only the elevator out of service serves a destination",
        changed(
            GOOD,
            config="ariel_tower.config.json",
            requests="byhand_4_floors.requests.csv",
            out_of_service=["E1"],
        ),
        'request "R1" (floor 0 to 3): no elevator in service',
    ),
    ("elevator too weak", changed(GOOD, passenger_weight_kg=700), "passenger_weight_kg"),
    ("no such config", changed(GOOD, config="nowhere.config.json"), "config"),
    ("no such list", changed(GOOD, requests="nowhere.requests.csv"), "requests"),
]
# Objects the schema accepts and our code refuses: JSON Schema 2020-12 counts 20.0 as an integer, and
# Python's JSON reader turns 1e999 into infinity, which "exclusiveMinimum" lets through (decision D42).
STRICTER: list[tuple[str, dict[str, Any], str]] = [
    (
        "count written 20.0",
        changed(GOOD, requests=None, traffic={**TRAFFIC, "requests": 20.0}),
        "traffic.requests",
    ),
    ("seed written 3.0", changed(GOOD, requests=None, traffic={**TRAFFIC, "seed": 3.0}), "traffic.seed"),
    ("weight not finite", changed(GOOD, passenger_weight_kg=math.inf), "passenger_weight_kg"),
]

# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def schema_validator() -> Any:
    """Returns a draft 2020-12 validator of our scenario schema; skips the test without jsonschema."""
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    return jsonschema.Draft202012Validator(schema)


def run_nearest(loaded: scenario.Scenario) -> Recording:
    """Runs a scenario through the engine with the twin's Nearest elevator; returns the recording."""
    return run_method(loaded, NEAREST)


def run_method(loaded: scenario.Scenario, method: str) -> Recording:
    """Runs a scenario through the engine with the twin and one method; returns the recording.

    loaded: the scenario. method: nearest_elevator or least_added_time.
    """
    allocator = WireAllocator(CallableTransport(TwinAllocator().handle_line))
    settings = scenario.run_settings(loaded, method)
    recording = engine.run(loaded.config, loaded.requests, settings, allocator)
    allocator.close()
    return recording


def run_seeded(loaded: scenario.Scenario, seed: int) -> Recording:
    """Runs a scenario with a scripted allocator that picks a fitting elevator at random (tests/helpers)."""
    return engine.run(loaded.config, loaded.requests, scenario.run_settings(loaded), helpers.Seeded(seed))


def met_a_full_elevator(recording: Recording) -> float:
    """Returns the share of passengers who were left behind at least once. recording: a finished run."""
    passengers: set[str] = set()
    left: set[str] = set()
    for p in recording.passengers:
        passengers.add(p.first_id)
        if p.left_s is not None:
            left.add(p.first_id)
    return len(left) / len(passengers)


# ---------------------------------------------------------------------------
# TESTS: the files of scenarios/
# ---------------------------------------------------------------------------


def test_tc_gen_1_every_scenario_file_loads_and_the_demo_set_is_complete() -> None:
    """TC-GEN-1: every *.scenario.json loads; its name is its file name; it has a Hebrew and an English
    title; the nine scenarios of the demo set (BUILD_SPEC 9) are all there."""
    names: list[str] = []
    for path in scenario.scenario_files(SCENARIOS):
        loaded = scenario.load_scenario(path)
        assert path.name == loaded.name + scenario.SCENARIO_SUFFIX
        assert any("֐" <= letter <= "׿" for letter in loaded.title["he"]), loaded.title
        assert loaded.title["en"] != ""
        assert len(loaded.requests) > 0
        names.append(loaded.name)
    for name in DEMO_SET:
        assert name in names, name


def test_tc_gen_2_every_scenario_file_passes_the_schema() -> None:
    """TC-GEN-2: the schema is a valid draft 2020-12 schema, and every scenario file passes it."""
    validator = schema_validator()
    paths = scenario.scenario_files(SCENARIOS)
    assert len(paths) >= len(DEMO_SET)
    for path in paths:
        errors = list(validator.iter_errors(json.loads(path.read_text(encoding="utf-8"))))
        assert errors == [], (path.name, [error.message for error in errors])


@pytest.mark.parametrize(("label", "obj", "word"), SHAPE_BROKEN + CONTENT_BROKEN + STRICTER)
def test_tc_gen_3_a_broken_scenario_is_refused_and_the_message_names_the_key(
    label: str, obj: dict[str, Any], word: str
) -> None:
    """TC-GEN-3: each broken scenario (unknown key, missing key, both or neither list, unknown profile,
    a traffic value out of its range, unknown elevator, a request nobody in service serves at its source
    or at its destination, an elevator too weak) is refused with a ScenarioError, never a traceback."""
    with pytest.raises(scenario.ScenarioError) as caught:
        scenario.parse_scenario(obj, SCENARIOS, "test.scenario.json")
    assert word in str(caught.value), (label, str(caught.value))
    assert str(caught.value).startswith("test.scenario.json"), label


def test_tc_gen_4_a_file_that_is_not_json_is_refused_with_its_name(tmp_path: Path) -> None:
    """TC-GEN-4: a file that is not JSON, or writes a key twice, is refused; the message names the file."""
    broken = tmp_path / "broken.scenario.json"
    broken.write_text('{"name": "broken",', encoding="utf-8")
    with pytest.raises(scenario.ScenarioError, match="broken.scenario.json"):
        scenario.load_scenario(broken)
    twice = tmp_path / "twice.scenario.json"
    twice.write_text('{"name": "a", "name": "b"}', encoding="utf-8")
    with pytest.raises(scenario.ScenarioError, match="twice"):
        scenario.load_scenario(twice)


def test_tc_gen_5_our_code_and_the_schema_agree_on_broken_files() -> None:
    """TC-GEN-5: the schema refuses every shape-broken object our code refuses, and accepts the good one;
    the content-broken ones need the config or the list, so only our code can refuse them; the stricter
    ones are what a JSON Schema cannot tell apart (20.0 from 20, infinity from a number)."""
    validator = schema_validator()
    assert list(validator.iter_errors(GOOD)) == []
    scenario.parse_scenario(GOOD, SCENARIOS, "good.scenario.json")
    for label, obj, _word in SHAPE_BROKEN:
        assert list(validator.iter_errors(obj)) != [], label
    for label, obj, _word in CONTENT_BROKEN + STRICTER:
        assert list(validator.iter_errors(obj)) == [], label


# ---------------------------------------------------------------------------
# TESTS: the comparison set (PLAN M2b, "First")
# ---------------------------------------------------------------------------


def test_tc_gen_6_the_comparison_set_expands_to_40_scenarios_that_all_load() -> None:
    """TC-GEN-6: 2 buildings x 4 profiles x 5 seeds, in that order; names unique; every one passes the
    schema and loads with 200 generated requests; the 5 seeds of a building and profile give 5 lists
    that differ pairwise, so a mean over the seeds is a mean over 5 different days."""
    expanded = scenario.expand_comparison_set(scenario.COMPARISON_SET)
    assert len(expanded) == SET_SIZE
    order = [(obj["config"], obj["traffic"]["profile"], obj["traffic"]["seed"]) for obj in expanded]
    expected = []
    for config in ("ariel_tower.config.json", "tower_20_floors.config.json"):
        for profile in generator.PROFILES:
            for seed in SET_SEEDS:
                expected.append((config, profile, seed))
    assert order == expected
    assert len({obj["name"] for obj in expanded}) == SET_SIZE
    loaded = scenario.load_comparison_set(scenario.COMPARISON_SET)
    assert [item.name for item in loaded] == [obj["name"] for obj in expanded]
    for item in loaded:
        assert len(item.requests) == SET_REQUESTS
        assert item.traffic is not None
    for first in range(0, SET_SIZE, len(SET_SEEDS)):  # one building and profile: 5 neighbours
        lists = [item.requests for item in loaded[first : first + len(SET_SEEDS)]]
        for index, one in enumerate(lists):
            for other in lists[index + 1 :]:
                assert one != other, loaded[first].name
    validator = schema_validator()
    for obj in expanded:
        assert list(validator.iter_errors(obj)) == [], obj["name"]


def test_tc_gen_7_the_loads_follow_the_one_written_rule() -> None:
    """TC-GEN-7: every expanded scenario's mean gap is the rule's: 300 s / (load x elevators in service);
    the rule is written in the file's note and in scenarios/README.md."""
    definition = json.loads(scenario.COMPARISON_SET.read_text(encoding="utf-8"))
    load = definition["load_per_elevator_per_5_min"]
    assert f"{load} requests per elevator in service per 5 minutes" in definition["note"]
    readme = (SCENARIOS / "README.md").read_text(encoding="utf-8")
    assert f"{load} requests per elevator in service per 5 minutes" in readme
    for item in scenario.load_comparison_set(scenario.COMPARISON_SET):
        assert item.traffic is not None
        working = len(item.config.building.elevators) - len(item.out_of_service)
        assert item.traffic.mean_gap_s == generator.mean_gap_for_load(load, working), item.name


def test_tc_gen_30_the_40_lists_of_the_comparison_set_are_pinned_by_one_sha256() -> None:
    """TC-GEN-30: the 40 lists, written one request per line (scenario name, id, time with 2 decimals, src,
    dst) in expansion order, have the SHA-256 stored in SET_SHA256: a change to the generator or to
    comparison_set.json that moves one request cannot pass unnoticed (PLAN M2b, "First")."""
    lines: list[str] = []
    for item in scenario.load_comparison_set(scenario.COMPARISON_SET):
        for request in item.requests:
            lines.append(
                f"{item.name},{request.request_id},{request.time_s:.2f},{request.src},{request.dst}\n"
            )
    assert len(lines) == SET_SIZE * SET_REQUESTS
    assert hashlib.sha256("".join(lines).encode("utf-8")).hexdigest() == SET_SHA256


@pytest.mark.parametrize("load", ["0", "-1", "1e999"])
def test_tc_gen_32_a_load_that_is_not_a_finite_number_above_0_is_refused(load: str, tmp_path: Path) -> None:
    """TC-GEN-32: a comparison set whose load is 0, below 0 or infinite (1e999 in the file) is refused with
    a ScenarioError that names the key, never a division by zero."""
    text = scenario.COMPARISON_SET.read_text(encoding="utf-8")
    definition = json.loads(text)
    old = f'"load_per_elevator_per_5_min": {definition["load_per_elevator_per_5_min"]}'
    assert old in text
    broken = tmp_path / scenario.COMPARISON_SET.name
    broken.write_text(text.replace(old, f'"load_per_elevator_per_5_min": {load}'), encoding="utf-8")
    for item in definition["buildings"]:
        config_name = item["building"] + scenario.CONFIG_SUFFIX
        (tmp_path / config_name).write_bytes((SCENARIOS / config_name).read_bytes())
    with pytest.raises(scenario.ScenarioError, match="load_per_elevator_per_5_min"):
        scenario.expand_comparison_set(broken)


# ---------------------------------------------------------------------------
# TESTS: what the loader gives the engine
# ---------------------------------------------------------------------------


def test_tc_gen_8_the_defaults_and_the_settings_the_engine_gets() -> None:
    """TC-GEN-8: no weight means 80 kg, no out_of_service means none; run_settings carries the name, the
    titles, the weight, the outages and the method."""
    loaded = scenario.parse_scenario(GOOD, SCENARIOS, "good.scenario.json")
    assert loaded.passenger_weight_kg == 80.0
    assert loaded.out_of_service == ()
    assert loaded.building == "byhand_4_floors"
    outage = scenario.load_scenario(SCENARIOS / "tower_outage.scenario.json")
    settings = scenario.run_settings(outage, NEAREST)
    assert settings.out_of_service == ("E2",)
    assert settings.method == NEAREST
    assert settings.scenario_name == "tower_outage"
    assert settings.scenario_title == outage.title
    assert settings.passenger_weight_kg == outage.passenger_weight_kg


def test_tc_gen_9_a_stored_list_is_read_and_a_traffic_block_is_generated() -> None:
    """TC-GEN-9: a stored list is the file read by the class reader; a traffic block is the generator's
    list for exactly its settings, elevators out of service included; so is each of the 40 scenarios
    of the comparison set, with the seed its expansion names (1 to 5)."""
    byhand = scenario.load_scenario(SCENARIOS / "byhand_4_floors.scenario.json")
    stored = contract_io.read_requests(SCENARIOS / "byhand_4_floors.requests.csv", byhand.config)
    assert byhand.requests == stored
    assert byhand.traffic is None
    for name in ("office_morning", "tower_outage"):
        loaded = scenario.load_scenario(SCENARIOS / f"{name}.scenario.json")
        traffic = loaded.traffic
        assert traffic is not None
        made = generator.generate_requests(
            loaded.config,
            traffic.profile,
            traffic.count,
            traffic.mean_gap_s,
            traffic.entry_share,
            traffic.seed,
            loaded.out_of_service,
        )
        assert loaded.requests == made, name
    loaded_set = scenario.load_comparison_set(scenario.COMPARISON_SET)
    for obj, item in zip(scenario.expand_comparison_set(scenario.COMPARISON_SET), loaded_set, strict=True):
        asked = obj["traffic"]
        made = generator.generate_requests(
            item.config,
            asked["profile"],
            asked["requests"],
            asked["mean_gap_s"],
            asked["entry_share"],
            asked["seed"],
        )
        assert item.requests == made, item.name


def test_tc_gen_31_an_elevator_out_of_service_that_is_too_weak_is_refused_too(tmp_path: Path) -> None:
    """TC-GEN-31: the by-hand building with E2 able to carry only 50 kg and out of service: the loader
    refuses it (BUILD_SPEC section 5 refuses such an elevator at load and makes no exception for one out
    of service; the engine checks every elevator too). The same scenario with the real E2 loads."""
    raw = json.loads((SCENARIOS / "byhand_4_floors.config.json").read_text(encoding="utf-8"))
    raw["building"]["elevators"][1]["max_weight_kg"] = WEAK_KG
    (tmp_path / "weak.config.json").write_text(json.dumps(raw), encoding="utf-8")
    stored = SCENARIOS / "byhand_4_floors.requests.csv"
    (tmp_path / stored.name).write_bytes(stored.read_bytes())
    weak = changed(GOOD, config="weak.config.json", out_of_service=["E2"])
    with pytest.raises(scenario.ScenarioError, match='passenger_weight_kg: elevator "E2"'):
        scenario.parse_scenario(weak, tmp_path, "weak.scenario.json")
    scenario.parse_scenario(changed(weak, config=GOOD["config"]), SCENARIOS, "good.scenario.json")


# ---------------------------------------------------------------------------
# TESTS: the demo scenarios do what they are for
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("method", [NEAREST, LEAST])
def test_tc_gen_10_the_by_hand_scenario_gives_the_round_times_of_the_readme(method: str) -> None:
    """TC-GEN-10: byhand_4_floors with each method: every time is the round number worked out by hand in
    scenarios/README.md and docs/07_BY_HAND.md, and so is every stop. The methods differ at R3 (from
    floor 2 up): Nearest elevator gives it E2, which stands 1 floor away but first takes R2 down; Least
    added time gives it E1, which passes floor 2 on its way up."""
    loaded = scenario.load_scenario(SCENARIOS / "byhand_4_floors.scenario.json")
    recording = run_method(loaded, method)
    found = [(p.id, p.t_req, p.pickup_s, p.dropoff_s) for p in recording.passengers]
    assert found == list(BYHAND_TIMES[method])
    assert tuple(p.elevator for p in recording.passengers) == BYHAND_ANSWERS[method]
    stops = [
        (s.elevator, s.floor, s.arrive_s, s.open_s, s.closing_s, s.closed_s, s.off, s.on)
        for s in recording.stops
    ]
    assert stops == list(BYHAND_STOPS[method])
    assert recording.end_time_s == BYHAND_END_S[method]


def test_tc_gen_11_in_tower_overload_at_least_20_percent_meet_a_full_elevator() -> None:
    """TC-GEN-11: tower_overload with a scripted allocator that spreads the passengers at random: at least
    20% of the passengers are left behind at least once (PLAN M2b), on three seeds of the allocator."""
    loaded = scenario.load_scenario(SCENARIOS / "tower_overload.scenario.json")
    for seed in (1, 2, 3):
        assert met_a_full_elevator(run_seeded(loaded, seed)) >= OVERLOAD_SHARE, seed


@pytest.mark.parametrize("name", ["office_morning", "office_lunch", "office_afternoon", "office_mixed"])
def test_tc_gen_12_the_office_scenarios_are_busy_but_rarely_full(name: str) -> None:
    """TC-GEN-12: each office scenario with Nearest elevator: at most 5% of the passengers meet a full
    elevator, and an elevator is busy (not idle) for at least half of the run. In ariel_tower only E1
    reaches floors 1 to 9 and the parking floors, so E1 is the busy one."""
    loaded = scenario.load_scenario(SCENARIOS / f"{name}.scenario.json")
    assert len(loaded.requests) == 200
    recording = run_nearest(loaded)
    assert met_a_full_elevator(recording) <= RARELY_FULL_SHARE
    busiest = 0.0
    for track in recording.tracks:
        busy_s = 0.0
        for piece in track:
            if piece.kind != IDLE:
                busy_s += piece.t1 - piece.t0
        busiest = max(busiest, busy_s / recording.end_time_s)
    assert busiest >= BUSY_SHARE


def test_tc_gen_13_the_small_scenarios_have_their_size_and_move_both_elevators() -> None:
    """TC-GEN-13: video_4_floors has about 12 requests over about 90 s, check_7_floors about 25; in a run
    with Nearest elevator both elevators carry passengers in each."""
    video = scenario.load_scenario(SCENARIOS / "video_4_floors.scenario.json")
    assert 10 <= len(video.requests) <= 14
    assert 75.0 <= video.requests[-1].time_s - video.requests[0].time_s <= 100.0
    check = scenario.load_scenario(SCENARIOS / "check_7_floors.scenario.json")
    assert 22 <= len(check.requests) <= 28
    for loaded in (video, check):
        recording = run_nearest(loaded)
        for elevator in recording.elevators:
            carried = [stop for stop in recording.stops if stop.elevator == elevator.id and stop.on > 0]
            assert len(carried) > 0, (loaded.name, elevator.id)


def test_tc_gen_37_the_video_scenario_leaves_one_behind_with_nearest_and_none_with_least_added_time() -> None:
    """TC-GEN-37: video_4_floors does what scenarios/README.md and its title say, with both methods of
    the demo: Nearest elevator sends the 7 lobby passengers (R5 to R11) to one elevator of 6, so exactly
    one is left behind, asks again and still arrives; Least added time spreads the same 7 over both
    elevators, so nobody is left behind. Every passenger arrives with both methods."""
    loaded = scenario.load_scenario(SCENARIOS / "video_4_floors.scenario.json")
    assert "Nearest" in loaded.title["en"]
    lobby = [f"R{number}" for number in range(5, 12)]
    nearest = run_nearest(loaded)
    left = [p.first_id for p in nearest.passengers if p.left_s is not None]
    assert len(left) == 1 and left[0] in lobby, left
    assert len([p for p in nearest.passengers if p.id != p.first_id]) == 1
    allocator = WireAllocator(CallableTransport(TwinAllocator().handle_line))
    best = engine.run(loaded.config, loaded.requests, scenario.run_settings(loaded, LEAST), allocator)
    allocator.close()
    assert [p.id for p in best.passengers if p.left_s is not None] == []
    assert len({p.elevator for p in best.passengers if p.id in lobby}) == 2
    for recording in (nearest, best):
        assert len([p for p in recording.passengers if p.dropoff_s is not None]) == len(loaded.requests)
