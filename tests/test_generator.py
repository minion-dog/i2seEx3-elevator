"""Tests for sim/generator.py: the traffic profiles that make request lists (PLAN M2b, BUILD_SPEC section 9).

The generator draws from random.Random(seed) only, so the same arguments always give the same list, in
any process. Each test names what it measures; the buildings are the ones of scenarios/. The numbering
goes on from tests/test_scenario.py (TC-GEN-1 to TC-GEN-13 and TC-GEN-30 to TC-GEN-32 are there); this
file has TC-GEN-14 to TC-GEN-29 and TC-GEN-33 to TC-GEN-36.

Run: python -m pytest tests/test_generator.py
"""

import hashlib
import math
import os
import subprocess
import sys
from pathlib import Path

import pytest

from sim import contract_io, generator, scenario
from sim.model import Request, SimConfig

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
SCENARIOS = REPO_ROOT / "scenarios"
SEEDS = (1, 2, 3, 4, 5)  # the five seeds of every property test here
COUNT = 120  # requests per generated list in the property tests
BIG_COUNT = 1000  # requests when a share is measured (PLAN M2b: "1,000 requests")
SHARE_POINTS = 0.05  # a measured share must be within 5 points of entry_share (PLAN M2b)
ENTRY_SHARE = 0.85  # the entry share of the tests, as in the scenario files
LOBBY_SHARE = 0.7  # D50 amended: of the morning and afternoon trips at an entry floor, those at the lobby
BELOW_LOBBY = ("ariel_tower", "tower_20_floors")  # TC-GEN-34, 35: buildings with parking floors -2 and -1
MEAN_GAP_S = 6.0  # the mean gap between two requests in the tests, seconds
TICKS = 100  # request times are whole hundredths of a second
HALF = 0.5  # mixed: a trip goes up as often as down
WAVES = 4  # lunch: down, up, down, up, a quarter of the list each (scenarios/README.md)
MEAN_TOLERANCE = 0.1  # a measured mean gap over 1,000 requests is within 10% of the asked one
SPREAD_SHARE = 0.8  # an exponential gap's spread is its mean (measured 0.96 to 1.05); a uniform one's 0.58
CHILD_COUNT = 300  # TC-GEN-15: requests per generated list in each child process
CHILD_GAP_S = 4.0  # TC-GEN-15: their mean gap, seconds
CHILD_SEED = 7  # TC-GEN-15: their seed
CHILD_ALLOCATOR_SEED = 5  # TC-GEN-15: the seed of the scripted allocator of the run
SAME_BYTES = ("requests.csv", "output.csv", "stops.csv", "retries.csv")  # TC-GEN-15 (P7, and the retries)
BUILDINGS = (  # (config file, elevators out of service): the cases of the rule-6 test
    ("ariel_tower", ()),  # E2 skips floors 1 to 9
    ("ariel_tower", ("E1",)),  # only the elevator that skips floors is left
    ("tower_20_floors", ("E2",)),  # four elevators, one out of service
    ("check_7_floors", ()),
)
# TC-GEN-36: (profile, SHA-256 of the list) for 1,000 requests, mean gap MEAN_GAP_S, ENTRY_SHARE, seed 1,
# the list written one request per line: "id,time with 2 decimals,src,dst\n". Computed on 2 Dec 2026 with
# sim/generator.py as it was before D50 amended: with no trip at a floor below the lobby, the lobby-or-below
# draw is never made, so these lists must not move.
UNCHANGED_CHECK_7 = (  # check_7_floors: no floor below its lobby
    ("morning_up", "c1b9a5f1492bb9dc7391c2028a00da2d5110926a200524ff085a364e42d25cd1"),
    ("lunch", "d4ce0c2e663af75acb67eaf8a944c4926f618e4cfa140f252cd7fb48555a9658"),
    ("afternoon_down", "0d1e5042ed97db76cf852ab7a80d7958bdbee7c05ad2f4ce27975546b4391e4e"),
    ("mixed", "31f93728e99856c524a128437022112a9cb49a3e91d9853366fd8bf339ed1b95"),
)
UNCHANGED_ARIEL_NO_E1 = (  # ariel_tower without E1: E2 stops at no floor below the lobby
    ("morning_up", "d255c2a92f1d397fd1b30df789825d7b87dee46897f1fe4ab344f1b1ef70c7a2"),
    ("lunch", "8480389f9d916754a4c9830e779cea387b6a2fb67bf43f6c1b06c21a3a6d866a"),
    ("afternoon_down", "0b2a4f6e09246477ce863e61e2ed7154e918d76cffe735e0a362af357f664036"),
    ("mixed", "4e82f7687123de8ad937f679a5c6df4725242750bc3d2c27c31b32ad2cddff59"),
)
CHILD_PROGRAM = (  # what each child process writes: a list of each profile, and one run of tower_outage
    "import sys\n"
    "from pathlib import Path\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "import helpers\n"
    "from sim import contract_io, engine, generator, scenario\n"
    "out = Path(sys.argv[2])\n"
    "loaded = scenario.load_scenario(sys.argv[3])\n"
    "for profile in generator.PROFILES:\n"
    f"    made = generator.generate_requests(loaded.config, profile, {CHILD_COUNT}, {CHILD_GAP_S}, "
    f"{ENTRY_SHARE}, {CHILD_SEED}, loaded.out_of_service)\n"
    "    contract_io.write_requests(out / (profile + '.csv'), made)\n"
    "contract_io.write_requests(out / 'requests.csv', loaded.requests)\n"
    f"allocator = helpers.Seeded({CHILD_ALLOCATOR_SEED})\n"
    "engine.run(loaded.config, loaded.requests, scenario.run_settings(loaded), allocator).save(out)\n"
)

# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def building(name: str) -> SimConfig:
    """Returns the config of one building of scenarios/. name: the file name without .config.json."""
    return contract_io.load_config(SCENARIOS / f"{name}.config.json")


def make(
    name: str,
    profile: str,
    seed: int = 1,
    count: int = COUNT,
    entry_share: float = ENTRY_SHARE,
    out_of_service: tuple[str, ...] = (),
) -> list[Request]:
    """Returns a generated list on one building of scenarios/ with the mean gap of these tests.

    name: the building's file name without .config.json. profile, seed, count, entry_share,
    out_of_service: passed on to generate_requests.
    """
    config = building(name)
    return generator.generate_requests(config, profile, count, MEAN_GAP_S, entry_share, seed, out_of_service)


def share(requests: list[Request], floors: tuple[int, ...], end: str) -> float:
    """Returns the share of requests whose src (end "src") or dst (end "dst") is one of some floors."""
    hits = 0
    for request in requests:
        floor = request.src
        if end == "dst":
            floor = request.dst
        if floor in floors:
            hits += 1
    return hits / len(requests)


def lobby_and_below_shares(name: str, profile: str, end: str) -> None:
    """Checks, on 5 seeds of 1,000 requests, that the lobby is the src (end "src") or dst (end "dst") of a
    share LOBBY_SHARE x ENTRY_SHARE of the trips, and each floor below it of an equal part of the rest.

    name: a building of scenarios/ with floors below its lobby. profile: morning_up or afternoon_down.
    end: "src" or "dst". Raises AssertionError when a share is more than 5 points off.
    """
    config = building(name)
    lobby = generator.lobby_of(config.building)
    below = [floor for floor in generator.entry_floors(config.building) if floor != lobby]
    assert len(below) > 0
    each_below = (1.0 - LOBBY_SHARE) * ENTRY_SHARE / len(below)
    for seed in SEEDS:
        requests = make(name, profile, seed=seed, count=BIG_COUNT)
        assert abs(share(requests, (lobby,), end) - LOBBY_SHARE * ENTRY_SHARE) <= SHARE_POINTS, seed
        for floor in below:
            assert abs(share(requests, (floor,), end) - each_below) <= SHARE_POINTS, (seed, floor)


def gap_mean_and_spread(requests: list[Request]) -> tuple[float, float]:
    """Returns the mean and the standard deviation of a list's gaps, in seconds; the first gap is from 0.

    requests: the list, sorted by time.
    """
    gaps: list[float] = []
    last = 0.0
    for request in requests:
        gaps.append(request.time_s - last)
        last = request.time_s
    mean = sum(gaps) / len(gaps)
    spread = math.sqrt(sum((gap - mean) * (gap - mean) for gap in gaps) / len(gaps))
    return mean, spread


# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


def test_tc_gen_14_the_same_seed_gives_the_same_list_and_another_seed_another() -> None:
    """TC-GEN-14: two calls with the same arguments give equal lists; seed 2 gives a different list."""
    for profile in generator.PROFILES:
        first = make("ariel_tower", profile, seed=1)
        again = make("ariel_tower", profile, seed=1)
        other = make("ariel_tower", profile, seed=2)
        assert first == again, profile
        assert first != other, profile
        assert len(first) == COUNT
        assert [request.request_id for request in first] == [f"R{index + 1}" for index in range(COUNT)]


def test_tc_gen_15_two_processes_with_other_hash_seeds_write_the_same_bytes(tmp_path: Path) -> None:
    """TC-GEN-15: PYTHONHASHSEED 1 and 2 in two separate processes write byte-identical files (P7): a
    generated list of each profile on tower_20_floors with E2 out of service, and tower_outage's
    requests.csv, output.csv, stops.csv and retries.csv after a run with a scripted allocator."""
    outputs: list[dict[str, bytes]] = []
    outage = SCENARIOS / "tower_outage.scenario.json"
    names = SAME_BYTES + tuple(profile + ".csv" for profile in generator.PROFILES)
    for hash_seed in ("1", "2"):
        target = tmp_path / f"hash_seed_{hash_seed}"
        target.mkdir()
        env = dict(os.environ)
        env["PYTHONHASHSEED"] = hash_seed
        command = [sys.executable, "-c", CHILD_PROGRAM, str(REPO_ROOT / "tests"), str(target), str(outage)]
        done = subprocess.run(command, cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=120)
        assert done.returncode == 0, done.stderr
        found: dict[str, bytes] = {}
        for name in names:
            found[name] = (target / name).read_bytes()
        outputs.append(found)
    for name in names:
        assert outputs[0][name] == outputs[1][name], name
    rows = len(scenario.load_scenario(outage).requests)
    assert outputs[0]["requests.csv"].count(b"\n") == rows + 1  # the header and the rows
    assert outputs[0]["output.csv"].count(b"\n") >= 3 * rows + 1  # ASSIGN, PICKUP and DROPOFF of each
    for profile in generator.PROFILES:
        assert outputs[0][profile + ".csv"].count(b"\n") == CHILD_COUNT + 1, profile


@pytest.mark.parametrize("profile", generator.PROFILES)
def test_tc_gen_16_times_rise_strictly_and_have_two_decimals(profile: str) -> None:
    """TC-GEN-16: no two requests share a time, every time is whole hundredths, the first is after 0."""
    for seed in SEEDS:
        requests = make("tower_20_floors", profile, seed=seed)
        assert requests[0].time_s > 0.0
        for index, request in enumerate(requests):
            ticks = round(request.time_s * TICKS)
            assert request.time_s == ticks / TICKS, request
            if index > 0:
                assert request.time_s > requests[index - 1].time_s, request


@pytest.mark.parametrize(("name", "out_of_service"), BUILDINGS)
def test_tc_gen_17_every_trip_is_served_by_an_elevator_in_service(
    name: str, out_of_service: tuple[str, ...], tmp_path: Path
) -> None:
    """TC-GEN-17: contract rule 6 and D12 on 4 profiles x 5 seeds: src != dst and an elevator in service
    stops at both; the list survives write_requests and read_requests unchanged."""
    config = building(name)
    working = [elevator for elevator in config.building.elevators if elevator.id not in out_of_service]
    for profile in generator.PROFILES:
        for seed in SEEDS:
            requests = make(name, profile, seed=seed, out_of_service=out_of_service)
            for request in requests:
                assert request.src != request.dst, request
                served = [e for e in working if e.serves(request.src) and e.serves(request.dst)]
                assert len(served) > 0, (profile, seed, request)
            path = tmp_path / f"{name}_{profile}_{seed}.csv"
            contract_io.write_requests(path, requests)
            assert contract_io.read_requests(path, config) == requests


def test_tc_gen_18_without_the_full_elevator_only_its_floors_are_used() -> None:
    """TC-GEN-18: ariel_tower with E1 out of service: every trip is between floors that E2 serves."""
    config = building("ariel_tower")
    e2 = config.building.elevators[1]
    for profile in generator.PROFILES:
        for request in make("ariel_tower", profile, out_of_service=("E1",)):
            assert e2.serves(request.src) and e2.serves(request.dst), (profile, request)


def test_tc_gen_19_morning_trips_start_at_an_entry_floor_as_often_as_asked() -> None:
    """TC-GEN-19: morning_up, 1,000 requests: the share that starts at an entry floor is within 5 points of
    entry_share, and every other trip goes between floors above the lobby."""
    config = building("tower_20_floors")
    entries = generator.entry_floors(config.building)
    for seed in SEEDS:
        requests = make("tower_20_floors", "morning_up", seed=seed, count=BIG_COUNT)
        assert abs(share(requests, entries, "src") - ENTRY_SHARE) <= SHARE_POINTS, seed
        for request in requests:
            assert request.dst not in entries, request  # up from an entry floor, or between other floors


def test_tc_gen_20_afternoon_trips_end_at_an_entry_floor_as_often_as_asked() -> None:
    """TC-GEN-20: afternoon_down, 1,000 requests: the share that ends at an entry floor is within 5 points."""
    config = building("tower_20_floors")
    entries = generator.entry_floors(config.building)
    for seed in SEEDS:
        requests = make("tower_20_floors", "afternoon_down", seed=seed, count=BIG_COUNT)
        assert abs(share(requests, entries, "dst") - ENTRY_SHARE) <= SHARE_POINTS, seed
        for request in requests:
            assert request.src not in entries, request


def test_tc_gen_21_the_floors_below_the_lobby_are_entry_floors_too() -> None:
    """TC-GEN-21: tower_20_floors has parking floors -2 and -1 below its lobby 0: all three are entry
    floors, and morning trips start at each of them, afternoon trips end at each of them."""
    config = building("tower_20_floors")
    assert generator.lobby_of(config.building) == 0
    assert generator.entry_floors(config.building) == (-2, -1, 0)
    morning = make("tower_20_floors", "morning_up", count=BIG_COUNT)
    afternoon = make("tower_20_floors", "afternoon_down", count=BIG_COUNT)
    for floor in (-2, -1, 0):
        assert any(request.src == floor for request in morning), floor
        assert any(request.dst == floor for request in afternoon), floor


def test_tc_gen_22_with_no_lobby_in_the_config_the_lowest_floor_at_or_above_0_is_the_lobby() -> None:
    """TC-GEN-22: a building without a lobby: the lowest floor at or above 0; with only floors below 0,
    the lowest floor of the building."""
    raw = contract_io.loads_strict((SCENARIOS / "tower_20_floors.config.json").read_text(encoding="utf-8"))
    del raw["building"]["metadata"]
    config = contract_io.parse_config(raw)
    assert config.building.lobby_floor is None
    assert generator.lobby_of(config.building) == 0
    assert generator.entry_floors(config.building) == (-2, -1, 0)
    raw["building"]["floors"] = {"min": -5, "max": -1}
    for elevator in raw["building"]["elevators"]:
        elevator["floors"] = {"min": -5, "max": -1}
        elevator["initial_floor"] = -5
    assert generator.lobby_of(contract_io.parse_config(raw).building) == -5


def test_tc_gen_23_lunch_goes_down_to_the_lobby_and_up_from_it_in_waves() -> None:
    """TC-GEN-23: lunch: in waves of a quarter of the list each, down to the lobby, up, down, up; half the
    lobby trips go down and half go up; the share of lobby trips is entry_share."""
    config = building("ariel_tower")
    lobby = generator.lobby_of(config.building)
    only = make("ariel_tower", "lunch", count=BIG_COUNT, entry_share=1.0)
    quarter = BIG_COUNT // WAVES
    for index, request in enumerate(only):
        if (index // quarter) % 2 == 0:
            assert request.dst == lobby and request.src > lobby, request
        else:
            assert request.src == lobby and request.dst > lobby, request
    mixed = make("ariel_tower", "lunch", count=BIG_COUNT)
    down = share(mixed, (lobby,), "dst")
    up = share(mixed, (lobby,), "src")
    assert abs(down + up - ENTRY_SHARE) <= SHARE_POINTS
    assert abs(down - up) <= SHARE_POINTS


def test_tc_gen_24_mixed_uses_every_floor_in_both_directions() -> None:
    """TC-GEN-24: mixed: trips start and end on every floor of check_7_floors, up and down alike."""
    requests = make("check_7_floors", "mixed", count=BIG_COUNT)
    floors = building("check_7_floors").building.floors
    for floor in floors:
        assert any(request.src == floor for request in requests), floor
        assert any(request.dst == floor for request in requests), floor
    ups = sum(1 for request in requests if request.dst > request.src)
    assert abs(ups / BIG_COUNT - HALF) <= SHARE_POINTS


@pytest.mark.parametrize("profile", generator.PROFILES)
def test_tc_gen_25_the_gaps_are_exponential_with_the_asked_mean(profile: str) -> None:
    """TC-GEN-25: in every profile and for each of 5 seeds, over 1,000 requests the mean gap is within 10%
    of mean_gap_s, and the gaps spread as an exponential's do: the standard deviation of an exponential
    gap equals its mean; here it is at least 0.8 of it (a uniform gap's would be 0.58)."""
    for seed in SEEDS:
        mean, spread = gap_mean_and_spread(make("tower_20_floors", profile, seed=seed, count=BIG_COUNT))
        assert abs(mean - MEAN_GAP_S) <= MEAN_TOLERANCE * MEAN_GAP_S, seed
        assert spread >= SPREAD_SHARE * MEAN_GAP_S, seed


def test_tc_gen_26_the_mean_gap_for_a_load_per_elevator_per_5_minutes() -> None:
    """TC-GEN-26: 10 requests per elevator per 5 minutes with 2 elevators: one every 15 s; with 4: 7.5 s."""
    assert generator.mean_gap_for_load(10.0, 2) == 15.0
    assert generator.mean_gap_for_load(10.0, 4) == 7.5
    assert generator.mean_gap_for_load(30.0, 4) == 2.5


@pytest.mark.parametrize(
    ("profile", "count", "mean_gap_s", "entry_share", "seed", "out_of_service", "word"),
    [
        ("evening", 10, MEAN_GAP_S, ENTRY_SHARE, 1, (), "profile"),
        ("mixed", 0, MEAN_GAP_S, ENTRY_SHARE, 1, (), "requests"),
        ("mixed", generator.MAX_REQUESTS + 1, MEAN_GAP_S, ENTRY_SHARE, 1, (), "requests"),
        ("mixed", 10, 0.0, ENTRY_SHARE, 1, (), "mean_gap_s"),
        ("mixed", 10, 0.001, ENTRY_SHARE, 1, (), "mean_gap_s"),
        ("mixed", 10, 1e300, ENTRY_SHARE, 1, (), "mean_gap_s"),
        ("mixed", 10, math.inf, ENTRY_SHARE, 1, (), "mean_gap_s"),
        ("mixed", 10, math.nan, ENTRY_SHARE, 1, (), "mean_gap_s"),
        ("mixed", 10, MEAN_GAP_S, 1.5, 1, (), "entry_share"),
        ("mixed", 10, MEAN_GAP_S, -0.1, 1, (), "entry_share"),
        ("mixed", 10, MEAN_GAP_S, ENTRY_SHARE, -3, (), "seed"),
        ("mixed", 10, MEAN_GAP_S, ENTRY_SHARE, 1, ("E1", "E2"), "no elevator"),
        ("mixed", 10, MEAN_GAP_S, ENTRY_SHARE, 1, ("E9",), "E9"),
    ],
)
def test_tc_gen_27_bad_settings_are_refused_in_plain_words(
    profile: str,
    count: int,
    mean_gap_s: float,
    entry_share: float,
    seed: int,
    out_of_service: tuple[str, ...],
    word: str,
) -> None:
    """TC-GEN-27: an unknown profile, no requests or more than 10,000, a mean gap that is not a number from
    0.1 s to one hour, a share outside 0 to 1, a seed below 0 (random.Random would take -3 as 3), no
    elevator left and an unknown elevator are each refused with a message that names the setting."""
    config = building("ariel_tower")
    with pytest.raises(generator.GeneratorError, match=word):
        generator.generate_requests(config, profile, count, mean_gap_s, entry_share, seed, out_of_service)


def test_tc_gen_28_a_building_with_no_trip_of_the_asked_kind_is_refused() -> None:
    """TC-GEN-28: on a building whose only floor above the lobby is 1, morning trips between other floors
    cannot exist: entry_share below 1 is refused; entry_share 1 works."""
    raw = contract_io.loads_strict((SCENARIOS / "byhand_4_floors.config.json").read_text(encoding="utf-8"))
    raw["building"]["floors"] = {"min": 0, "max": 1}
    for elevator in raw["building"]["elevators"]:
        elevator["floors"] = {"min": 0, "max": 1}
        elevator["initial_floor"] = 0
    config = contract_io.parse_config(raw)
    with pytest.raises(generator.GeneratorError, match="between other floors"):
        generator.generate_requests(config, "morning_up", 10, MEAN_GAP_S, 0.5, 1)
    requests = generator.generate_requests(config, "morning_up", 10, MEAN_GAP_S, 1.0, 1)
    assert all((request.src, request.dst) == (0, 1) for request in requests)


def test_tc_gen_29_the_stored_list_of_check_7_floors_is_the_generators_output() -> None:
    """TC-GEN-29: scenarios/check_7_floors.requests.csv is what the generator gives for the settings that
    scenarios/README.md names: mixed, 25 requests, mean gap 8 s, seed 7."""
    config = building("check_7_floors")
    stored = contract_io.read_requests(SCENARIOS / "check_7_floors.requests.csv", config)
    assert stored == generator.generate_requests(config, "mixed", 25, 8.0, ENTRY_SHARE, 7)


def test_tc_gen_33_the_shortest_mean_gap_allowed_is_still_the_mean_that_comes_out() -> None:
    """TC-GEN-33: at the shortest mean gap the generator takes (0.1 s), over 1,000 requests the measured
    mean gap is within 10% of it on 5 seeds: no gap is lifted to one tick so often that the asked mean is
    lost (at 0.01 s it would come out about 34% longer)."""
    config = building("tower_20_floors")
    for seed in SEEDS:
        requests = generator.generate_requests(
            config, "mixed", BIG_COUNT, generator.MIN_MEAN_GAP_S, ENTRY_SHARE, seed
        )
        mean, _spread = gap_mean_and_spread(requests)
        assert abs(mean - generator.MIN_MEAN_GAP_S) <= MEAN_TOLERANCE * generator.MIN_MEAN_GAP_S, seed


@pytest.mark.parametrize("name", BELOW_LOBBY)
def test_tc_gen_34_most_morning_trips_start_at_the_lobby(name: str) -> None:
    """TC-GEN-34: morning_up, 1,000 requests, 5 seeds, on both buildings with parking floors: the lobby is
    the src of LOBBY_SHARE x entry_share of the trips (about 60%) within 5 points, so most trips start
    there as the class contract says; each parking floor starts an equal part of the rest."""
    lobby_and_below_shares(name, "morning_up", "src")


@pytest.mark.parametrize("name", BELOW_LOBBY)
def test_tc_gen_35_most_afternoon_trips_end_at_the_lobby(name: str) -> None:
    """TC-GEN-35: afternoon_down, the mirror image of TC-GEN-34: the lobby is the dst of LOBBY_SHARE x
    entry_share of the trips within 5 points, each parking floor of an equal part of the rest."""
    lobby_and_below_shares(name, "afternoon_down", "dst")


@pytest.mark.parametrize(
    ("name", "out_of_service", "digests"),
    [("check_7_floors", (), UNCHANGED_CHECK_7), ("ariel_tower", ("E1",), UNCHANGED_ARIEL_NO_E1)],
)
def test_tc_gen_36_with_no_trip_below_the_lobby_every_list_is_as_before(
    name: str, out_of_service: tuple[str, ...], digests: tuple[tuple[str, str], ...]
) -> None:
    """TC-GEN-36: check_7_floors has no floor below its lobby, and ariel_tower without E1 has two that no
    elevator in service reaches: in every profile the list is the one the generator gave before D50
    amended (its SHA-256 is stored in UNCHANGED_CHECK_7 and UNCHANGED_ARIEL_NO_E1), on the same seed."""
    assert [profile for profile, _digest in digests] == list(generator.PROFILES)
    for profile, digest in digests:
        requests = make(name, profile, seed=1, count=BIG_COUNT, out_of_service=out_of_service)
        lines: list[str] = []
        for request in requests:
            lines.append(f"{request.request_id},{request.time_s:.2f},{request.src},{request.dst}\n")
        assert hashlib.sha256("".join(lines).encode("utf-8")).hexdigest() == digest, profile
