"""Races three ways of picking an elevator on fresh random traffic, round after round, until it is closed
(D75, an experiment: nothing in the hand-in depends on it).

The three: least added time without parking, least added time with parking (our method), and a rollout:
before each answer it tries every possible elevator, adds a few imagined future passengers drawn from
the traffic seen so far, lets least added time place them, and keeps the elevator whose total is lowest.
Parking stays on in the rollout. Each round draws new requests (seeds from 1000 up, never the comparison
set's 1 to 5) for both towers and all four traffic profiles, runs the three methods on the same requests
inside this process (the Python twin, no network), and prints the running averages.

Run: python tools/bench_methods.py [--requests N] [--rounds N]   (or double-click "Bench Methods.bat")
Every result row also goes to out/bench/bench.csv, and the latest averages to out/bench/summary.txt.
"""

import argparse
import copy
import csv
import math
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from allocator.twin import methods  # noqa: E402
from allocator.twin.model import Allocator, assign  # noqa: E402
from allocator.twin.protocol import TwinAllocator  # noqa: E402
from sim import contract_io, engine, generator, link, metrics  # noqa: E402
from sim.model import Request, Trip  # noqa: E402

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "out" / "bench"
BUILDINGS = ("ariel_tower", "tower_20_floors")  # the two towers of the comparison set
PROFILES = ("morning_up", "lunch", "afternoon_down", "mixed")
LAT = "least_added_time"
PARKING = "least_added_time_parking"
ROLLOUT = "rollout"  # not a contract method: parking plus the rollout choice, this file only
METHODS = (LAT, PARKING, ROLLOUT)
LABELS = {LAT: "no parking", PARKING: "parking", ROLLOUT: "rollout"}
FIRST_SEED = 1000  # far from the comparison set's seeds 1 to 5, so nothing is tuned on it
LOAD_PER_ELEVATOR = 10.0  # requests per elevator per 5 minutes, the comparison set's load rule
ENTRY_SHARE = 0.85  # the comparison set's entry share
DEFAULT_REQUESTS = 120  # per scenario: enough to fill the towers, short enough for many rounds
SAMPLES = 3  # imagined futures per candidate elevator
FUTURE = 4  # imagined passengers in each future
HISTORY = 40  # the latest requests the futures are drawn from
NO_ROOM_PENALTY_S = 300.0  # the cost of an imagined passenger nobody has room for, seconds

# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


def main(arguments: list[str]) -> int:
    """Runs rounds until Ctrl+C or --rounds, printing the running averages. Returns 0."""
    parser = argparse.ArgumentParser(description="race no parking, parking and rollout")
    parser.add_argument("--requests", type=int, default=DEFAULT_REQUESTS, help="requests per scenario")
    parser.add_argument("--rounds", type=int, default=0, help="stop after this many rounds; 0 never stops")
    options = parser.parse_args(arguments)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    table = OUT_DIR / "bench.csv"
    fresh = not table.exists()
    totals: dict[str, list[float]] = {m: [] for m in METHODS}
    seconds: dict[str, float] = {m: 0.0 for m in METHODS}
    wins = {m: 0 for m in METHODS}
    round_number = 0
    print("Racing: no parking / parking / rollout. Close the window (or Ctrl+C) to stop.\n")
    try:
        while options.rounds == 0 or round_number < options.rounds:
            seed = FIRST_SEED + round_number
            for building in BUILDINGS:
                for profile in PROFILES:
                    row = race_one(building, profile, seed, options.requests, seconds)
                    best = min(METHODS, key=lambda m: row[m])
                    wins[best] += 1
                    for m in METHODS:
                        totals[m].append(row[m])
                    with table.open("a", newline="", encoding="utf-8") as handle:
                        writer = csv.writer(handle)
                        if fresh:
                            writer.writerow(["seed", "building", "profile", *METHODS])
                            fresh = False
                        writer.writerow([seed, building, profile, *(f"{row[m]:.2f}" for m in METHODS)])
                    cells = "  ".join(f"{LABELS[m]} {row[m]:6.1f}" for m in METHODS)
                    print(f"seed {seed} {building:15} {profile:14} {cells}   best: {LABELS[best]}")
            round_number += 1
            report = summary(totals, seconds, wins, round_number)
            (OUT_DIR / "summary.txt").write_text(report, encoding="utf-8")
            print("\n" + report)
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


def race_one(
    building: str, profile: str, seed: int, count: int, seconds: dict[str, float]
) -> dict[str, float]:
    """Returns the mean total time per passenger of each method on one fresh request list, in seconds.

    building, profile: which tower and traffic. seed: the draw. count: requests.
    seconds: wall time per method, added to.
    """
    config = contract_io.load_config(ROOT / "scenarios" / f"{building}.config.json")
    elevators = len(config.building.elevators)
    gap_s = generator.mean_gap_for_load(LOAD_PER_ELEVATOR, elevators)
    requests = generator.generate_requests(config, profile, count, gap_s, ENTRY_SHARE, seed)
    row: dict[str, float] = {}
    for method in METHODS:
        started = time.monotonic()
        twin = TwinAllocator()
        allocator = link.WireAllocator(link.CallableTransport(twin.handle_line))
        asked = PARKING if method == ROLLOUT else method
        settings = engine.RunSettings(method=asked, scenario_name=f"bench_{building}_{profile}_{seed}")
        if method == ROLLOUT:
            setattr(twin.a, "rollout", True)  # noqa: B010 (a field the twin does not declare)
        recording = engine.run(config, requests, settings, allocator)
        mean = metrics.run_metrics(recording)["mean_total_s"]
        row[method] = math.inf if mean is None else float(mean)
        seconds[method] += time.monotonic() - started
    return row


def summary(
    totals: dict[str, list[float]], seconds: dict[str, float], wins: dict[str, int], rounds: int
) -> str:
    """Returns the text to paste back: averages, wins and time per method after some rounds."""
    runs = len(totals[LAT])
    lines = [f"After {rounds} rounds ({runs} scenarios each):"]
    base = sum(totals[LAT]) / runs
    for m in METHODS:
        mean = sum(totals[m]) / runs
        gain = 100.0 * (base - mean) / base
        lines.append(
            f"  {LABELS[m]:10} mean total {mean:6.2f} s  ({gain:+5.1f}% vs no parking)"
            f"  best in {wins[m]:3} of {runs}  time {seconds[m]:7.1f} s"
        )
    lines.append("Paste these lines to Claude.")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# HELPERS: the rollout, hooked into the twin's choice
# ---------------------------------------------------------------------------

_least_added_time = methods.least_added_time  # the twin's own choice, kept for the base policy


def _choice(a: Allocator, p: Trip) -> int:
    """Picks the elevator: the twin's least added time, or the rollout when the allocator asks for it.

    a: the twin's state. p: the new passenger. Returns the index of the elevator.
    """
    base = _least_added_time(a, p)
    if not getattr(a, "rollout", False) or getattr(a, "imagined", False):
        return base
    history: list[tuple[float, int, int]] = getattr(a, "history", [])
    history.append((p.t_req, p.src, p.dst))
    setattr(a, "history", history[-HISTORY:])  # noqa: B010
    if len(history) < 2:
        return base
    own: list[float | None] = []
    for c in a.explanation.candidates:
        usable = c.candidate and c.has_room and c.cost_s is not None
        own.append(c.cost_s if usable else None)
    best = base
    best_cost = math.inf
    for e, cost in enumerate(own):
        if cost is None:
            continue
        total = cost + _future_cost(a, e, p)
        if total < best_cost - 1e-9:
            best_cost = total
            best = e
    return best


def _future_cost(a: Allocator, e: int, p: Trip) -> float:
    """Returns the mean cost of the imagined futures after the new passenger goes to elevator e, seconds."""
    seen: list[tuple[float, int, int]] = getattr(a, "history")  # noqa: B009
    gap_s = max((seen[-1][0] - seen[0][0]) / (len(seen) - 1), 0.5)
    draw = random.Random(p.number * 7919 + e)
    total = 0.0
    for _ in range(SAMPLES):
        world = copy.deepcopy(a)
        setattr(world, "imagined", True)  # noqa: B010
        assign(world, e, p, p.t_req)
        t = p.t_req
        for k in range(FUTURE):
            t += draw.expovariate(1.0 / gap_s)
            _, src, dst = seen[draw.randrange(len(seen))]
            chosen = methods.alloc_on_request(world, Request(f"I{p.number}_{k}", t, src, dst))
            if chosen < 0:
                total += NO_ROOM_PENALTY_S
                continue
            c = world.explanation.candidates[chosen]
            total += c.cost_s if c.cost_s is not None else NO_ROOM_PENALTY_S
    return total / SAMPLES


methods.least_added_time = _choice


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
