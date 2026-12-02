"""Reads our own scenario file: which building, which requests, and the settings the class config lacks.

A scenario file (*.scenario.json, BUILD_SPEC section 9) names a class config file next to it (read
untouched by sim/contract_io.py), exactly one of a stored request list ("requests") and a traffic block
("traffic", made by sim/generator.py), the weight of one passenger and the elevators that are out of
service for the whole run (decision D12). Our own code checks it, so the demo needs no extra package;
scenarios/scenario.schema.json says the same for readers, and a test holds the two together.
Every refusal is a ScenarioError whose message starts with the file name and names the key.

The fixed comparison set of PLAN M2b (scenarios/comparison_set.json) is a short definition; its
expansion into 40 scenario objects is in this file too, in a stated order: building, profile, seed.

Not run on its own: the command line calls load_scenario(). Its tests: python -m pytest tests/test_scenario.py
"""

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sim import contract_io, engine, generator
from sim.model import Request, SimConfig
from sim.motion import EPS

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
SCENARIOS_DIR = REPO_ROOT / "scenarios"  # the demo set, the buildings and the comparison set
COMPARISON_SET = SCENARIOS_DIR / "comparison_set.json"  # the fixed comparison set of PLAN M2b
SCENARIO_SUFFIX = ".scenario.json"  # every scenario file ends so
CONFIG_SUFFIX = ".config.json"  # every class config file of scenarios/ ends so
KEYS = ("name", "title", "config")  # required keys of a scenario file
OPTIONAL_KEYS = ("requests", "traffic", "passenger_weight_kg", "out_of_service")  # one of the first two
TRAFFIC_KEYS = ("profile", "requests", "mean_gap_s", "seed")  # required keys of a traffic block
LANGUAGES = ("he", "en")  # a title in Hebrew and in English (the page has both)
NAME_PATTERN = re.compile(r"[a-z0-9_]{1,64}")  # a name is also a folder name under out/
SET_KEYS = (  # required keys of the comparison set
    "format",
    "note",
    "requests",
    "entry_share",
    "load_per_elevator_per_5_min",
    "seeds",
    "profiles",
    "buildings",
)
SET_FORMAT = 1  # the only format of comparison_set.json

# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


class ScenarioError(ValueError):
    """A scenario cannot be used. The message starts with the file name and names the key."""


@dataclass(frozen=True)
class Traffic:
    """The traffic block of a scenario: what generate_requests() was asked for.

    profile: one of generator.PROFILES. count: how many requests. mean_gap_s: the mean time between two
    requests, seconds. entry_share: the share of trips that use an entry floor, 0 to 1. seed: the seed.
    """

    profile: str
    count: int
    mean_gap_s: float
    entry_share: float
    seed: int


@dataclass(frozen=True)
class Scenario:
    """A scenario, loaded: everything a run needs (PLAN section 7, "Scenario").

    name: its name, also the folder of its runs. title: its titles, keyed "he" and "en".
    building: the config file's name without .config.json, for example "ariel_tower".
    config: the class config. requests: the request list, sorted by time. traffic: how the list was made,
    or None for a stored list. passenger_weight_kg: the weight of every passenger, kilograms.
    out_of_service: ids of elevators that are out for the whole run (decision D12).
    """

    name: str
    title: dict[str, str]
    building: str
    config: SimConfig
    requests: list[Request]
    traffic: Traffic | None
    passenger_weight_kg: float
    out_of_service: tuple[str, ...]


def load_scenario(path: Path | str) -> Scenario:
    """Reads a scenario file and everything it names.

    path: the *.scenario.json file (UTF-8); the config and the stored list are looked for next to it.
    Raises ScenarioError when the file, its config or its request list cannot be used; the message
    starts with the file name and names the key.
    """
    where = Path(path).name
    try:
        obj = contract_io.loads_strict(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError) as error:
        raise ScenarioError(f"{where}: cannot be read ({error})") from None
    except contract_io.ContractError as error:
        raise ScenarioError(f"{where}: {error}") from None
    return parse_scenario(obj, Path(path).parent, where)


def parse_scenario(obj: object, folder: Path, where: str) -> Scenario:
    """Checks a parsed scenario object and loads what it names.

    obj: the parsed JSON. folder: where its config and its stored list are. where: its file name, for
    the messages. Raises ScenarioError for an unknown or missing key, both or neither of "requests"
    and "traffic", a bad value, an unknown elevator in out_of_service, an elevator that cannot carry one
    passenger, and a request that no elevator in service serves.
    """
    try:
        return _parse(obj, folder)
    except (ScenarioError, contract_io.ContractError, generator.GeneratorError) as error:
        raise ScenarioError(f"{where}: {error}") from None


def run_settings(loaded: Scenario, method: str | None = None) -> engine.RunSettings:
    """Returns the engine's settings for a scenario. loaded: the scenario. method: the method, or None."""
    return engine.RunSettings(
        passenger_weight_kg=loaded.passenger_weight_kg,
        out_of_service=loaded.out_of_service,
        method=method,
        scenario_name=loaded.name,
        scenario_title=dict(loaded.title),
    )


def scenario_files(folder: Path = SCENARIOS_DIR) -> list[Path]:
    """Returns every scenario file of a folder, sorted by name. folder: the folder to look in."""
    return sorted(folder.glob("*" + SCENARIO_SUFFIX))


def expand_comparison_set(path: Path = COMPARISON_SET) -> list[dict[str, Any]]:
    """Returns the scenario objects of the comparison set: for each building, each profile, each seed,
    in the order of the file. Each object has the shape of a scenario file and names its config.

    path: comparison_set.json. The mean gap of each comes from the file's one load rule:
    generator.mean_gap_for_load(load, elevators of that building).
    Raises ScenarioError when the file is not a comparison set of format 1.
    """
    where = path.name
    try:
        definition = _object(contract_io.loads_strict(path.read_text(encoding="utf-8")), "", SET_KEYS)
        if definition["format"] != SET_FORMAT:
            raise ScenarioError(f"format must be {SET_FORMAT}")
        load_key = "load_per_elevator_per_5_min"
        load = _number(definition[load_key], load_key, above_zero=True)
        expanded: list[dict[str, Any]] = []
        for item in _list(definition["buildings"], "buildings"):
            place = _object(item, "buildings[]", ("building", "title"))
            config_name = _text(place["building"], "buildings[].building") + CONFIG_SUFFIX
            elevators = len(contract_io.load_config(path.parent / config_name).building.elevators)
            for entry in _list(definition["profiles"], "profiles"):
                kind = _object(entry, "profiles[]", ("profile", "title"))
                for seed in _list(definition["seeds"], "seeds"):
                    expanded.append(
                        {
                            "name": f"{place['building']}_{kind['profile']}_{seed}",
                            "title": _set_title(place["title"], kind["title"], seed),
                            "config": config_name,
                            "traffic": {
                                "profile": kind["profile"],
                                "requests": definition["requests"],
                                "mean_gap_s": generator.mean_gap_for_load(load, elevators),
                                "entry_share": definition["entry_share"],
                                "seed": seed,
                            },
                        }
                    )
        return expanded
    except (OSError, ScenarioError, contract_io.ContractError) as error:
        raise ScenarioError(f"{where}: {error}") from None


def load_comparison_set(path: Path = COMPARISON_SET) -> list[Scenario]:
    """Returns the 40 scenarios of the comparison set, loaded, in the order of expand_comparison_set().

    path: comparison_set.json; the configs are next to it. Raises ScenarioError as parse_scenario does.
    """
    loaded: list[Scenario] = []
    for obj in expand_comparison_set(path):
        loaded.append(parse_scenario(obj, path.parent, f"{path.name}, {obj['name']}"))
    return loaded


# ---------------------------------------------------------------------------
# HELPERS: the scenario
# ---------------------------------------------------------------------------


def _parse(obj: object, folder: Path) -> Scenario:
    """Returns the scenario held in a parsed object. obj, folder: as in parse_scenario."""
    root = _object(obj, "", KEYS, OPTIONAL_KEYS)
    name = _text(root["name"], "name")
    if NAME_PATTERN.fullmatch(name) is None:
        raise ScenarioError("name must be 1 to 64 small letters, digits or _ (it is also a folder name)")
    title_obj = _object(root["title"], "title", LANGUAGES)
    title: dict[str, str] = {}
    for language in LANGUAGES:
        title[language] = _text(title_obj[language], f"title.{language}", non_empty=True)
    if ("requests" in root) == ("traffic" in root):
        raise ScenarioError('give exactly one of "requests" and "traffic": a stored list or a generated one')
    traffic = None
    if "traffic" in root:
        traffic = _parse_traffic(root["traffic"])
    weight_kg = engine.DEFAULT_WEIGHT_KG
    if "passenger_weight_kg" in root:
        weight_kg = _number(root["passenger_weight_kg"], "passenger_weight_kg", above_zero=True)
    out_of_service = _parse_out_of_service(root.get("out_of_service", []))
    config_name = _text(root["config"], "config", non_empty=True)
    if not (folder / config_name).is_file():
        raise ScenarioError(f'config: the file "{config_name}" is not next to the scenario')
    try:
        config = contract_io.load_config(folder / config_name)
    except contract_io.ContractError as error:
        raise ScenarioError(f"config: {error}") from None
    _check_elevators(config, out_of_service, weight_kg)
    if traffic is None:
        requests = _read_list(folder, _text(root["requests"], "requests", non_empty=True), config)
    else:
        requests = _generate(config, traffic, out_of_service)
    _check_served(config, requests, out_of_service)
    building = config_name.removesuffix(CONFIG_SUFFIX)
    return Scenario(name, title, building, config, requests, traffic, weight_kg, out_of_service)


def _parse_traffic(value: object) -> Traffic:
    """Returns the traffic block of a scenario. value: the parsed JSON. Raises ScenarioError."""
    block = _object(value, "traffic", TRAFFIC_KEYS, ("entry_share",))
    profile = _text(block["profile"], "traffic.profile")
    if profile not in generator.PROFILES:
        known = ", ".join(generator.PROFILES)
        raise ScenarioError(f'traffic.profile: unknown profile "{profile}"; the profiles are: {known}')
    count = _whole(block["requests"], "traffic.requests")
    if not 1 <= count <= generator.MAX_REQUESTS:
        raise ScenarioError(f"traffic.requests must be 1 to {generator.MAX_REQUESTS}")
    mean_gap_s = _number(block["mean_gap_s"], "traffic.mean_gap_s", above_zero=True)
    entry_share = generator.DEFAULT_ENTRY_SHARE
    if "entry_share" in block:
        entry_share = _number(block["entry_share"], "traffic.entry_share")
        if entry_share > 1.0:
            raise ScenarioError("traffic.entry_share must be between 0 and 1")
    return Traffic(profile, count, mean_gap_s, entry_share, _whole(block["seed"], "traffic.seed"))


def _parse_out_of_service(value: object) -> tuple[str, ...]:
    """Returns the ids of the elevators out of service. value: the parsed JSON. Raises ScenarioError."""
    names: list[str] = []
    for item in _list(value, "out_of_service"):
        name = _text(item, "out_of_service[]", non_empty=True)
        if name in names:
            raise ScenarioError(f'out_of_service names "{name}" twice')
        names.append(name)
    return tuple(names)


def _check_elevators(config: SimConfig, out_of_service: tuple[str, ...], weight_kg: float) -> None:
    """Refuses an unknown elevator in out_of_service and an elevator too weak for one passenger.

    config: the building. out_of_service: the ids switched off. weight_kg: one passenger, kilograms.
    Every elevator is checked for the weight, also one out of service, as the engine does (section 5).
    """
    ids = [elevator.id for elevator in config.building.elevators]
    for name in out_of_service:
        if name not in ids:
            raise ScenarioError(f'out_of_service: the building has no elevator "{name}"')
    for elevator in config.building.elevators:
        if elevator.max_weight_kg + EPS < weight_kg:
            raise ScenarioError(
                f'passenger_weight_kg: elevator "{elevator.id}" carries at most {elevator.max_weight_kg:g} '
                f"kg, less than one passenger of {weight_kg:g} kg, so nobody could ever board"
            )


def _read_list(folder: Path, file_name: str, config: SimConfig) -> list[Request]:
    """Returns a stored request list. folder: where it is. file_name: its name. config: the building."""
    if not (folder / file_name).is_file():
        raise ScenarioError(f'requests: the file "{file_name}" is not next to the scenario')
    try:
        return contract_io.read_requests(folder / file_name, config)
    except contract_io.ContractError as error:
        raise ScenarioError(f"requests: {error}") from None


def _generate(config: SimConfig, traffic: Traffic, out_of_service: tuple[str, ...]) -> list[Request]:
    """Returns the list a traffic block makes.

    config: the building. traffic: the block. out_of_service: elevators that carry nobody.
    """
    try:
        return generator.generate_requests(
            config,
            traffic.profile,
            traffic.count,
            traffic.mean_gap_s,
            traffic.entry_share,
            traffic.seed,
            out_of_service,
        )
    except generator.GeneratorError as error:
        raise ScenarioError(f"traffic: {error}") from None


def _check_served(config: SimConfig, requests: list[Request], out_of_service: tuple[str, ...]) -> None:
    """Refuses a request that no elevator in service stops at both floors of (decision D12).

    config: the building. requests: the list. out_of_service: the ids switched off.
    """
    for request in requests:
        served = False
        for elevator in config.building.elevators:
            if elevator.id not in out_of_service and elevator.serves(request.src):
                served = served or elevator.serves(request.dst)
        if not served:
            raise ScenarioError(
                f'requests: request "{request.request_id}" (floor {request.src} to {request.dst}): '
                "no elevator in service stops at both floors"
            )


def _set_title(building: object, profile: object, seed: object) -> dict[str, str]:
    """Returns the title of one scenario of the comparison set: building, profile, and the seed as #n.

    building, profile: the titles of the comparison set, keyed "he" and "en". seed: the seed.
    """
    place = _object(building, "buildings[].title", LANGUAGES)
    kind = _object(profile, "profiles[].title", LANGUAGES)
    title: dict[str, str] = {}
    for language in LANGUAGES:
        title[language] = f"{place[language]}, {kind[language]} #{seed}"
    return title


# ---------------------------------------------------------------------------
# HELPERS: one value
# ---------------------------------------------------------------------------


def _object(
    value: object, where: str, required: tuple[str, ...], optional: tuple[str, ...] = ()
) -> dict[str, Any]:
    """Returns a value when it is a JSON object with every required key and no other key but the optional.

    value: the parsed JSON. where: its place, for the message ("" for the whole file).
    """
    place = ""
    if where != "":
        place = where + ": "
    if not isinstance(value, dict):
        raise ScenarioError(f"{place}must be one JSON object")
    for key in value:
        if key not in required and key not in optional:
            raise ScenarioError(f'{place}unknown key "{key}"')
    for key in required:
        if key not in value:
            raise ScenarioError(f'{place}the key "{key}" is missing')
    return value


def _list(value: object, where: str) -> list[Any]:
    """Returns a value when it is a JSON array. value: the parsed JSON. where: its place, for the message."""
    if not isinstance(value, list):
        raise ScenarioError(f"{where} must be a list")
    return value


def _text(value: object, where: str, non_empty: bool = False) -> str:
    """Returns a value when it is text.

    value: the parsed JSON. where: its place, for the message. non_empty: True refuses "".
    """
    if not isinstance(value, str):
        raise ScenarioError(f"{where} must be a text")
    if non_empty and value == "":
        raise ScenarioError(f"{where} must not be empty")
    return value


def _whole(value: object, where: str) -> int:
    """Returns a value when it is a whole number; 42.0 and true are not (decision D42).

    value: the parsed JSON. where: its place, for the message.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise ScenarioError(f"{where} must be a whole number")
    return value


def _number(value: object, where: str, above_zero: bool = False) -> float:
    """Returns a value as a float when it is a finite number, 0 or more.

    value: the parsed JSON; 1e999 in a file arrives here as infinity and is refused.
    where: its place, for the message. above_zero: True refuses 0 too.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ScenarioError(f"{where} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise ScenarioError(f"{where} must be a finite number")
    if above_zero and number <= 0.0:
        raise ScenarioError(f"{where} must be above 0")
    if number < 0.0:
        raise ScenarioError(f"{where} must be 0 or more")
    return number
