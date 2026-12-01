"""Stores the answers of the rules prototype for a fixed list of small scenarios (check P5).

The prototype (reference/rules_prototype.py) is the quick single-file model from the planning chat.
This tool RUNS it, with boarding std 0, and writes every passenger's elevator, pickup and drop-off
time to tests/vectors/prototype_answers.json. A test then runs the same scenarios through the real
simulator and the real allocator and compares. Nothing of the prototype's code is copied.

A scenario is kept only if it stays away from the places where the build spec differs from the
prototype on purpose (plans/BUILD_SPEC.md section 4.4): nobody is left behind, no elevator is full
when a request comes, no request comes at the instant of an elevator event, and (for Least added
time) no two elevators tie.

Run from the project folder:
    python tools/make_prototype_answers.py            (writes the file)
    python tools/make_prototype_answers.py --check    (only says whether the stored file is up to date)
"""

from __future__ import annotations

import importlib.util
import json
import random
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
PROTOTYPE = REPO_ROOT / "reference" / "rules_prototype.py"
BUILDINGS_DIR = REPO_ROOT / "scenarios"
ANSWERS_FILE = REPO_ROOT / "tests" / "vectors" / "prototype_answers.json"
FORMAT = 1  # the version of the stored file's shape
WANTED = 20  # how many scenarios are stored (P5: "about 20")
NEAR_S = 1e-6  # a request this close to an elevator event counts as "the same instant": not stored
TIE_S = 1e-3  # two elevators whose costs are this close count as a tie: not stored
MIN_GAP_S = 0.05  # the smallest time between two requests, in seconds
METHODS = ("nearest_elevator", "least_added_time")
BUILDINGS = ("ariel_tower", "video_4_floors", "check_7_floors", "tower_20_floors", "tower_small_elevators")
REQUEST_COUNTS = (6, 10, 16, 24)  # passengers per scenario: small, so a failure can be followed by hand
MEAN_GAPS_S = (25.0, 14.0, 8.0)  # mean seconds between requests: calm to busy
SEEDS = (1, 2, 3, 4)
WARNING_COUNTS = ("left_behind", "full_seen", "near_ties", "cost_ties")  # each must be 0 to store answers


# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Candidate:
    """One scenario that may be stored.

    building: the name of a file scenarios/<building>.config.json.
    requests: how many passengers. mean_gap_s: mean seconds between two requests. seed: for the request list.
    """

    building: str
    requests: int
    mean_gap_s: float
    seed: int

    def name(self) -> str:
        """Returns a short name that tells the scenario apart, for example "ariel_tower-n10-g14-s2"."""
        return f"{self.building}-n{self.requests}-g{self.mean_gap_s:.0f}-s{self.seed}"


def candidates() -> list[Candidate]:
    """Returns the fixed list of scenarios to try, in the order they are tried.

    The order mixes the buildings, so the first WANTED that pass cover all of them.
    """
    found: list[Candidate] = []
    for seed in SEEDS:
        for index, requests in enumerate(REQUEST_COUNTS):
            for building in BUILDINGS:
                mean_gap_s = MEAN_GAPS_S[(index + seed) % len(MEAN_GAPS_S)]
                found.append(Candidate(building, requests, mean_gap_s, seed))
    return found


def make_requests(config: dict[str, Any], count: int, mean_gap_s: float, seed: int) -> list[list[Any]]:
    """Returns a seeded request list for a building: rows of [id, time_s, src, dst].

    config: a building in the class format. count: how many requests.
    mean_gap_s: mean seconds between two requests. seed: the same seed gives the same list.
    Times have 2 decimals and are strictly rising. Every pair of floors is served by some elevator.
    """
    rng = random.Random(seed)
    served = [_floors_of(elevator) for elevator in config["building"]["elevators"]]
    rows: list[list[Any]] = []
    time_s = 0.0
    while len(rows) < count:
        time_s = round(time_s + max(MIN_GAP_S, rng.expovariate(1.0 / mean_gap_s)), 2)
        floors = served[rng.randrange(len(served))]
        src = floors[rng.randrange(len(floors))]
        dst = floors[rng.randrange(len(floors))]
        if src != dst:
            rows.append([f"R{len(rows) + 1}", time_s, src, dst])
    return rows


def run_prototype(
    prototype: ModuleType, config: dict[str, Any], requests: list[list[Any]], method: str
) -> dict[str, Any]:
    """Runs one scenario in the prototype with boarding std 0 and returns its answers and its warning counts.

    prototype: the loaded prototype module. config: a building in the class format.
    requests: rows of [id, time_s, src, dst]. method: "nearest_elevator" or "least_added_time".
    Returns {"rows": [[id, elevator, pickup_s, dropoff_s], ...], "left_behind": n, "full_seen": n,
    "near_ties": n, "cost_ties": n}; a scenario is stored only when the four counts are 0.
    """
    world = prototype.World(config, [tuple(row) for row in requests], method, std_zero=True)
    event_times: list[float] = []
    counts = {"full_seen": 0, "cost_ties": 0}
    for elevator in world.elevators:
        _record_events(elevator, event_times)
    inner = world.method

    def watched(the_world: Any, passenger: Any, time_s: float) -> Any:
        """Counts a full elevator or a tie between two elevators, then lets the prototype choose."""
        able = prototype.candidates(the_world, passenger)
        if any(not elevator.has_room() for elevator in able):
            counts["full_seen"] += 1
        if method == "least_added_time" and _is_cost_tie(prototype, able, passenger, time_s):
            counts["cost_ties"] += 1
        return inner(the_world, passenger, time_s)

    world.method = watched
    world.run().check()
    near_ties = 0
    for row in requests:
        if any(abs(row[1] - event_time) <= NEAR_S for event_time in event_times):
            near_ties += 1
    rows = [[p.first_id, p.elevator, p.pickup, p.drop] for p in world.people]
    return {
        "rows": rows,
        "left_behind": len(world.retries),
        "full_seen": counts["full_seen"],
        "near_ties": near_ties,
        "cost_ties": counts["cost_ties"],
    }


def build_answers() -> tuple[dict[str, Any], list[str]]:
    """Returns the content of the stored file, and one line per answer that was tried and not kept.

    Each method is judged on its own: a scenario may hold answers for one method only.
    Scenarios are tried in the fixed order until both methods have WANTED scenarios with answers.
    """
    prototype = _load_prototype()
    scenarios: list[dict[str, Any]] = []
    dropped: list[str] = []
    kept = dict.fromkeys(METHODS, 0)
    for candidate in candidates():
        if all(kept[method] >= WANTED for method in METHODS):
            break
        config = json.loads((BUILDINGS_DIR / f"{candidate.building}.config.json").read_text(encoding="utf-8"))
        requests = make_requests(config, candidate.requests, candidate.mean_gap_s, candidate.seed)
        answers: dict[str, Any] = {}
        for method in METHODS:
            result = run_prototype(prototype, config, requests, method)
            reasons = [f"{key} = {result[key]}" for key in WARNING_COUNTS if result[key]]
            if reasons:
                dropped.append(f"{candidate.name()}, {method}: " + "; ".join(reasons))
            elif kept[method] < WANTED:
                answers[method] = result["rows"]
                kept[method] += 1
        if answers:
            scenarios.append(
                {
                    "name": candidate.name(),
                    "config": f"{candidate.building}.config.json",
                    "boarding_std": 0.0,
                    "requests": requests,
                    "answers": answers,
                }
            )
    content = {
        "format": FORMAT,
        "what": "Answers of reference/rules_prototype.py with boarding std 0.",
        "made_by": "tools/make_prototype_answers.py",
        "rows": "answers[method] holds one row per request: [id, elevator, pickup_s, dropoff_s]",
        "scenarios": scenarios,
    }
    return content, dropped


def count_answers(content: dict[str, Any], method: str) -> int:
    """Returns how many stored scenarios hold answers for one method.

    content: the stored file's content. method: "nearest_elevator" or "least_added_time".
    """
    return len([scenario for scenario in content["scenarios"] if method in scenario["answers"]])


def main(arguments: list[str]) -> int:
    """Writes the stored file, or with --check only compares it with a fresh run.

    arguments: the command line without the program name.
    Returns 0 when the file was written or is up to date, 1 otherwise.
    """
    content, dropped = build_answers()
    text = json.dumps(content, indent=1) + "\n"
    print(f"{len(content['scenarios'])} scenarios stored, {len(dropped)} answers tried and not kept:")
    for line in dropped:
        print("  not kept:", line)
    for method in METHODS:
        kept = count_answers(content, method)
        print(f"  {method}: {kept} scenarios with answers")
        if kept < WANTED:
            print(f"Only {kept} of {WANTED} passed the rules for {method}. Add seeds or calmer loads.")
            return 1
    if "--check" in arguments:
        same = ANSWERS_FILE.exists() and ANSWERS_FILE.read_text(encoding="utf-8") == text
        print("The stored file is up to date." if same else "The stored file differs from a fresh run.")
        return 0 if same else 1
    ANSWERS_FILE.parent.mkdir(parents=True, exist_ok=True)
    ANSWERS_FILE.write_text(text, encoding="utf-8")
    print("Written:", ANSWERS_FILE.relative_to(REPO_ROOT).as_posix())
    return 0


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def _load_prototype() -> ModuleType:
    """Returns the prototype as a module, loaded from its file (it is not a package and is never imported)."""
    spec = importlib.util.spec_from_file_location("rules_prototype", PROTOTYPE)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {PROTOTYPE}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _floors_of(elevator: dict[str, Any]) -> list[int]:
    """Returns the floors one elevator of a class-format config serves, lowest first.

    elevator: one entry of building.elevators; its floors are a range or a list.
    """
    floors = elevator["floors"]
    if isinstance(floors, dict):
        return list(range(floors["min"], floors["max"] + 1))
    return sorted(floors)


def _record_events(elevator: Any, event_times: list[float]) -> None:
    """Makes one prototype elevator note the time of every event it handles.

    elevator: a prototype Elevator. event_times: the list that collects the times, in seconds.
    """
    inner = elevator.on_event

    def noted(time_s: float, world: Any) -> Any:
        """Notes the time, then lets the prototype handle the event."""
        event_times.append(time_s)
        return inner(time_s, world)

    elevator.on_event = noted


def _is_cost_tie(prototype: ModuleType, able: list[Any], passenger: Any, time_s: float) -> bool:
    """Returns whether the two cheapest elevators for a request are closer than TIE_S, by the prototype.

    prototype: the loaded prototype. able: the elevators that serve the request.
    passenger: the prototype's passenger. time_s: the time of the request.
    The spec and the prototype break such ties differently (BUILD_SPEC 4.4), so the scenario is not stored.
    """
    costs: list[float] = []
    for elevator in able:
        before = prototype.predict(elevator, time_s)
        after = prototype.predict(elevator, time_s, extra=passenger)
        if passenger.request_id not in after.drops:
            continue
        own = after.drops[passenger.request_id] - passenger.t_req
        added = 0.0
        for key in before.drops:
            if key in after.drops:
                added += after.drops[key] - before.drops[key]
        costs.append(own + added)
    costs.sort()
    return len(costs) >= 2 and costs[1] - costs[0] <= TIE_S


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
