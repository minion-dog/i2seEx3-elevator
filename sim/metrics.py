"""Computes the numbers of finished runs and the table that compares methods (PLAN D3, BUILD_SPEC 10).

run_metrics() reads one Recording. The total time of a passenger is the door-open time at the
destination (DROPOFF) minus the time of that passenger's FIRST request, across a chain of retries; the
waiting time is PICKUP minus the same first request time (PLAN section 7). The class's own total
(DROPOFF minus ASSIGN of the same request id, contract section 12) is reported next to it.
Rules stated once: a percentile is by nearest rank (the value at rank ceil(p / 100 * n) of the sorted
list, counted from 1), so it is always one real passenger's time; the median is the 50th percentile by
the same rule. Every float sum is a plain loop in a stated order: passengers in the order they were sent
to the allocator, runs in the order they are given. Nothing is rounded here; whoever prints rounds.

compare() turns many runs into the table of out/comparison.json: one row per building and profile,
each number the mean over the seeds, except the worst passenger and the worst seed (kept visible) and
the passengers left behind (summed). A cell has a number only when every seed of its row gave one: a
seed with nobody arrived, or with no run, leaves the cell None instead of a mean over fewer seeds. The
verdict says on how many profiles the best method is at or below every other one by the mean total time.

Not run on its own: the command line calls it. Its tests: python -m pytest tests/test_metrics.py
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sim.recording import Recording
from sim.scenario import Scenario

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

FORMAT = 1  # the format number of comparison.json; the page refuses any other
COMPARISON_FILE = "comparison.json"  # the name of the table in out/ (BUILD_SPEC section 10)
WHOLE = 100  # percent: a percentile's rank is ceil(percent / WHOLE * n)
MEDIAN = 50  # percent
P90 = 90  # percent (BUILD_SPEC section 10)
P95 = 95  # percent (PLAN D3)
METRIC_KEYS = (  # the numbers of one run, in this order
    "passengers",
    "arrived",
    "mean_total_s",
    "median_total_s",
    "p90_total_s",
    "p95_total_s",
    "max_total_s",
    "mean_wait_s",
    "max_wait_s",
    "mean_request_total_s",
    "left_behind",
    "retries",
    "stops",
    "stops_per_elevator",
    "passengers_per_stop",
    "end_time_s",
)
MEAN = "mean"  # compare: the mean over the seeds
WORST = "worst"  # compare: the largest over the seeds
SUM = "sum"  # compare: the sum over the seeds
COLUMNS = (  # compare: (column of a row, number of a run, how the seeds are combined)
    ("mean_total_s", "mean_total_s", MEAN),
    ("max_total_s", "max_total_s", WORST),  # the worst single passenger of all seeds
    ("worst_mean_total_s", "mean_total_s", WORST),  # the worst seed, so a bad cell is not averaged away
    ("p90_total_s", "p90_total_s", MEAN),
    ("mean_wait_s", "mean_wait_s", MEAN),
    ("left_behind", "left_behind", SUM),
    ("retries", "retries", SUM),
)
JUDGED = "mean_total_s"  # the number the verdict compares: what the method minimises (PLAN D3)
NO_NUMBER = "-"  # a printed cell with no number
CELL = 12  # characters per printed column

# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RunResult:
    """One finished run, as compare() needs it.

    building: the config's name, for example "ariel_tower". profile: the traffic profile, or the scenario's
    name for a stored list. seed: the traffic seed, 0 for a stored list. requests: rows of the request list.
    method: the method that answered. metrics: what run_metrics() gave for the run.
    """

    building: str
    profile: str
    seed: int
    requests: int
    method: str
    metrics: dict[str, Any]


def run_metrics(recording: Recording) -> dict[str, Any]:
    """Returns the numbers of one run, keyed as METRIC_KEYS, as plain data that goes to JSON unchanged.

    recording: a finished (or stopped) run. Times are in seconds; a time is None when no passenger had it.
    passengers: distinct passengers (first ids). arrived: passengers with their DROPOFF. left_behind:
    passengers left behind at least once. retries: new requests of passengers left behind.
    passengers_per_stop: exits and boardings per door opening.
    """
    firsts: set[str] = set()
    left: set[str] = set()
    retries = 0
    totals: list[float] = []
    waits: list[float] = []
    own: list[float] = []
    for p in recording.passengers:  # in the order they were sent to the allocator
        firsts.add(p.first_id)
        if p.id != p.first_id:
            retries += 1
        if p.left_s is not None:
            left.add(p.first_id)
        if p.pickup_s is not None:
            waits.append(p.pickup_s - p.t_first)
        if p.dropoff_s is not None:
            totals.append(p.dropoff_s - p.t_first)
            own.append(p.dropoff_s - p.t_req)
    per_elevator: dict[str, int] = {}
    for elevator in recording.elevators:  # in config order
        per_elevator[elevator.id] = 0
    through = 0
    for stop in recording.stops:
        per_elevator[stop.elevator] = per_elevator.get(stop.elevator, 0) + 1
        through += stop.off + stop.on
    per_stop = None
    if len(recording.stops) > 0:
        per_stop = through / len(recording.stops)
    return {
        "passengers": len(firsts),
        "arrived": len(totals),
        "mean_total_s": _mean(totals),
        "median_total_s": percentile(totals, MEDIAN),
        "p90_total_s": percentile(totals, P90),
        "p95_total_s": percentile(totals, P95),
        "max_total_s": _worst(totals),
        "mean_wait_s": _mean(waits),
        "max_wait_s": _worst(waits),
        "mean_request_total_s": _mean(own),
        "left_behind": len(left),
        "retries": retries,
        "stops": len(recording.stops),
        "stops_per_elevator": per_elevator,
        "passengers_per_stop": per_stop,
        "end_time_s": recording.end_time_s,
    }


def percentile(values: list[float], percent: int) -> float | None:
    """Returns a percentile by nearest rank: the value at rank ceil(percent / 100 * n) of the sorted values.

    values: the numbers, in any order; the list is not changed. percent: 1 to 100.
    Returns None for no values.
    """
    if len(values) == 0:
        return None
    ordered = sorted(values)
    rank = (percent * len(ordered) + WHOLE - 1) // WHOLE  # ceil in whole numbers: no float rounding moves it
    if rank < 1:
        rank = 1
    return ordered[rank - 1]


def result_of(scenario: Scenario, recording: Recording) -> RunResult:
    """Returns one run as compare() needs it. scenario: what was run. recording: the finished run."""
    profile = scenario.name
    seed = 0
    if scenario.traffic is not None:
        profile = scenario.traffic.profile
        seed = scenario.traffic.seed
    found = run_metrics(recording)
    return RunResult(scenario.building, profile, seed, len(scenario.requests), recording.method, found)


def compare(runs: list[RunResult], best: str | None = None) -> dict[str, Any]:
    """Returns the comparison table (format 1 of out/comparison.json) for runs of several methods.

    runs: the runs, in any number of buildings, profiles, seeds and methods. Rows, methods and seeds keep
    the order of their first appearance in this list, and every mean adds in this list's order.
    best: the method under test; None takes the last method named.
    A row's best_not_worse is True when the best method's mean total time is at or below every other
    method's (an exact comparison); a row with a cell None is not known, so it is False.
    A profile counts for the verdict when this holds in all its rows.
    """
    methods: list[str] = []
    groups: list[tuple[str, str]] = []
    for run in runs:
        if run.method not in methods:
            methods.append(run.method)
        if (run.building, run.profile) not in groups:
            groups.append((run.building, run.profile))
    if best is None and len(methods) > 0:
        best = methods[len(methods) - 1]
    rows: list[dict[str, Any]] = []
    for building, profile in groups:
        mine = [run for run in runs if run.building == building and run.profile == profile]
        seeds: list[int] = []
        for run in mine:
            if run.seed not in seeds:
                seeds.append(run.seed)
        row: dict[str, Any] = {"building": building, "profile": profile, "seeds": len(seeds)}
        row["requests"] = mine[0].requests
        for column, source, rule in COLUMNS:
            cells: dict[str, Any] = {}
            for method in methods:
                values = [run.metrics[source] for run in mine if run.method == method]
                cells[method] = None
                if len(values) == len(seeds):  # a mean over fewer seeds would look better than it is
                    cells[method] = _combine(values, rule)
            row[column] = cells
        row["best_not_worse"] = _not_worse(row[JUDGED], best)
        rows.append(row)
    profiles: list[str] = []
    for _building, profile in groups:
        if profile not in profiles:
            profiles.append(profile)
    good = 0
    for profile in profiles:
        if all(row["best_not_worse"] for row in rows if row["profile"] == profile):
            good += 1
    verdict = {"best": best, "profiles": len(profiles), "best_not_worse_on": good}
    return {"format": FORMAT, "methods": methods, "rows": rows, "verdict": verdict}


def write_comparison(path: Path | str, table: dict[str, Any]) -> None:
    """Writes the comparison table as JSON (UTF-8, Unix line ends, a final newline).

    path: the file, usually out/comparison.json; its folder is made when it does not exist.
    table: what compare() returned.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(table, ensure_ascii=False, indent=1)
    with open(target, "w", encoding="utf-8", newline="\n") as file:
        file.write(text + "\n")


def comparison_lines(table: dict[str, Any]) -> list[str]:
    """Returns the comparison table as plain lines for the console: a header, one line per row, the verdict.

    table: what compare() returned. Each row shows every method's mean total time, then every method's
    worst passenger, in seconds with one decimal, then whether the best method is at or below the others.
    """
    methods: list[str] = table["methods"]
    header = f"{'building':<18}{'profile':<18}"
    for title in ("mean total", "worst"):
        for method in methods:
            header += f"{title + ' ' + method[:CELL]:>{2 * CELL}}"
    lines = [header + "  at or below"]
    for row in table["rows"]:
        line = f"{row['building']:<18}{row['profile']:<18}"
        for column in ("mean_total_s", "max_total_s"):
            for method in methods:
                line += f"{_printed(row[column][method]):>{2 * CELL}}"
        answer = "  no"
        if row["best_not_worse"]:
            answer = "  yes"
        lines.append(line + answer)
    verdict = table["verdict"]
    lines.append(
        f"{verdict['best']} is at or below the other methods on {verdict['best_not_worse_on']} of "
        f"{verdict['profiles']} profiles (mean total time)"
    )
    return lines


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def _mean(values: list[float]) -> float | None:
    """Returns the mean of some numbers, added in list order; None for no numbers. values: the numbers."""
    if len(values) == 0:
        return None
    total = 0.0
    for value in values:
        total += value
    return total / len(values)


def _worst(values: list[float]) -> float | None:
    """Returns the largest of some numbers; None for no numbers. values: the numbers."""
    if len(values) == 0:
        return None
    largest = values[0]
    for value in values:
        if value > largest:
            largest = value
    return largest


def _combine(values: list[Any], rule: str) -> Any:
    """Returns the numbers of the seeds combined by a rule; None when one of them is None (nobody arrived).

    values: one number per seed, in run order, at least one. rule: MEAN, WORST or SUM.
    """
    if None in values:
        return None
    if rule == MEAN:
        return _mean(values)
    if rule == WORST:
        return _worst(values)
    total = values[0]
    for value in values[1:]:
        total += value
    return total


def _not_worse(cells: dict[str, Any], best: str | None) -> bool:
    """Checks whether the best method's number is at or below every other method's number in one row.

    cells: method -> number (None when it has none). best: the method under test. When any method has
    no number the answer is not known, and a row that is not known never counts as "not worse".
    """
    if best is None or best not in cells:
        return False
    for value in cells.values():
        if value is None or cells[best] > value:
            return False
    return True


def _printed(value: float | None) -> str:
    """Returns a number of seconds as printed in the console table: one decimal, or NO_NUMBER."""
    if value is None:
        return NO_NUMBER
    return f"{value:.1f}"
