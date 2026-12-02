"""Tests for sim/metrics.py: the numbers of one run, the percentile rule, and the comparison table.

The first tests use a tiny recording made by hand, whose numbers are worked out on paper in the
comments. The last test runs the engine with a scripted allocator on a crowded building and computes
every number a second, slow way: from output.csv, retries.csv and stops.csv only, as a person with a
spreadsheet would (times there have 2 decimals, so times agree within 0.01 s).

Run: python -m pytest tests/test_metrics.py
"""

import csv
import json
import math
from pathlib import Path
from typing import Any

import helpers
import pytest

from allocator.twin.protocol import TwinAllocator
from sim import contract_io, engine, generator, link, metrics, scenario
from sim.recording import ElevatorInfo, PassengerRecord, Recording, StopRow

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
SCENARIOS = REPO_ROOT / "scenarios"
PRINTED = 0.0101  # times in the CSV files have 2 decimals: a difference of two of them is off by 0.01 s
NEAREST = "nearest_elevator"
BEST = "least_added_time"
COMPARED_ROW = ("ariel_tower", "afternoon_down")  # TC-MET-12: the comparison-set row it recomputes
COMPARED_SEEDS = 2  # TC-MET-12: the first this-many seeds of that row (a small set)
ONE_PERSON = 1  # the hand-made elevators take one passenger, so a second one in line is left behind
BOARDING_S = 1.0  # the hand-made passengers take 1 s through the door, in and out

# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def elevator(name: str) -> ElevatorInfo:
    """Returns a plain elevator record for a hand-made recording: floors 0 to 3, one passenger at a time,
    1 floor/s and 1 floor/s^2 (3 floors from rest to rest: 4 s), doors 2 s each way. name: its id."""
    return ElevatorInfo(name, (0, 1, 2, 3), 0, ONE_PERSON, 640.0, 1.0, 1.0, 2.0, 2.0, True)


def passenger(
    number: int,
    request_id: str,
    first: tuple[str, float],
    t_req: float,
    route: tuple[str, int, int],
    ride: tuple[float, float, float] | None = None,
    left_s: float | None = None,
) -> PassengerRecord:
    """Returns one passenger record of a hand-made recording.

    number: the order of sending. request_id: the id. first: the first id and its time, seconds.
    t_req: the time of this request, seconds. route: the elevator, src and dst.
    ride: PICKUP, through the door, DROPOFF, seconds; None when the passenger never boarded (leaving
    takes BOARDING_S after DROPOFF). left_s: when the passenger was released as left behind, seconds.
    """
    pickup_s = None
    boarded_s = None
    dropoff_s = None
    exited_s = None
    if ride is not None:
        pickup_s, boarded_s, dropoff_s = ride
        exited_s = dropoff_s + BOARDING_S
    elevator_id, src, dst = route
    return PassengerRecord(
        number,
        request_id,
        first[0],
        first[1],
        t_req,
        src,
        dst,
        elevator_id,
        pickup_s,
        boarded_s,
        dropoff_s,
        exited_s,
        left_s,
    )


def hand_made() -> Recording:
    """Returns the recording worked out on paper in test_tc_met_1, played by the rules (BUILD_SPEC 4).

    Elevators of one person (elevator()); boarding 1 s. Both stand at floor 0 at the start.
    E1: A asks at 10 (doors open 10 -> 12), boards 12 -> 13. C asks at 12 and joins the line: no room, left
    behind at 13. D asks at 13 from floor 3. Doors close 13 -> 15; E1 leaves for floor 3 and C is released
    at 15 and asks again as C~2. Floor 3 at 19, doors open at 21: A's DROPOFF, A out 21 -> 22, D in 22 -> 23
    (PICKUP 21), doors closed at 25. Floor 0 at 29, open at 31: D's DROPOFF, D out 31 -> 32, C~3 in 32 -> 33
    (PICKUP 31), closed at 35. Floor 3 at 39, open at 41: C~3's DROPOFF; out 41 -> 42, closed at 44.
    E2: B asks at 11 (open 11 -> 13), boards 13 -> 14 (PICKUP 13), doors close 14 -> 16. C~2 asks at 15 and
    is assigned E2 while its doors close: they open again 16 -> 18; no room, left behind; closed at 20;
    E2 leaves and C~2 is released at 20 and asks again as C~3, assigned E1. Floor 3 at 24, open at 26:
    B's DROPOFF, out 26 -> 27, closed at 29. E asks at 50 and is given E2; the run stops at 53, while E2
    is still on its way to floor 0.
    """
    recording = Recording(scenario_name="hand", method=NEAREST, end_time_s=53.0)
    recording.elevators = [elevator("E1"), elevator("E2")]
    recording.passengers = [
        passenger(1, "A", ("A", 10.0), 10.0, ("E1", 0, 3), (12.0, 13.0, 21.0)),
        passenger(2, "B", ("B", 11.0), 11.0, ("E2", 0, 3), (13.0, 14.0, 26.0)),
        passenger(3, "C", ("C", 12.0), 12.0, ("E1", 0, 3), left_s=15.0),
        passenger(4, "D", ("D", 13.0), 13.0, ("E1", 3, 0), (21.0, 23.0, 31.0)),
        passenger(5, "C~2", ("C", 12.0), 15.0, ("E2", 0, 3), left_s=20.0),
        passenger(6, "C~3", ("C", 12.0), 20.0, ("E1", 0, 3), (31.0, 33.0, 41.0)),
        passenger(7, "E", ("E", 50.0), 50.0, ("E2", 0, 3)),
    ]
    recording.stops = [  # in the order the doors closed; off + on: 1+1+0+2+1+2+1 = 8 through the doors
        StopRow("E1", 0, 10.0, 12.0, 13.0, 15.0, 0, 1, 1),
        StopRow("E2", 0, 11.0, 13.0, 14.0, 16.0, 0, 1, 0),
        StopRow("E2", 0, 16.0, 18.0, 18.0, 20.0, 0, 0, 1),
        StopRow("E1", 3, 19.0, 21.0, 23.0, 25.0, 1, 1, 0),
        StopRow("E2", 3, 24.0, 26.0, 27.0, 29.0, 1, 0, 0),
        StopRow("E1", 0, 29.0, 31.0, 33.0, 35.0, 1, 1, 0),
        StopRow("E1", 3, 39.0, 41.0, 42.0, 44.0, 1, 0, 0),
    ]
    return recording


def numbers(mean_total_s: float, max_total_s: float, mean_wait_s: float, left_behind: int) -> dict[str, Any]:
    """Returns the metrics of one hand-made run: only the numbers compare() reads, the rest None or 0."""
    found: dict[str, Any] = {key: None for key in metrics.METRIC_KEYS}
    found.update(
        {
            "mean_total_s": mean_total_s,
            "max_total_s": max_total_s,
            "mean_wait_s": mean_wait_s,
            "left_behind": left_behind,
            "retries": left_behind,
        }
    )
    return found


def hand_made_runs() -> list[metrics.RunResult]:
    """Returns two methods on two profiles of one building, two seeds each.

    morning_up: nearest 40 and 50 (mean 45), best 30 and 60 (mean 45: at or below). mixed: nearest 20 and
    20, best 25 and 25 (worse).
    """
    runs: list[metrics.RunResult] = []
    for seed, near, best in ((1, 40.0, 30.0), (2, 50.0, 60.0)):
        runs.append(
            metrics.RunResult(
                "b", "morning_up", seed, 10, NEAREST, numbers(near, 2 * near, 10.0 * seed, seed)
            )
        )
        runs.append(
            metrics.RunResult("b", "morning_up", seed, 10, BEST, numbers(best, 2 * best, 5.0 * seed, 0))
        )
    for seed in (1, 2):
        runs.append(metrics.RunResult("b", "mixed", seed, 10, NEAREST, numbers(20.0, 30.0, 8.0, 0)))
        runs.append(metrics.RunResult("b", "mixed", seed, 10, BEST, numbers(25.0, 35.0, 9.0, 0)))
    return runs


def read_rows(path: Path) -> list[dict[str, str]]:
    """Returns the rows of a CSV file, each as {column: cell}. path: the file."""
    with open(path, encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


# ---------------------------------------------------------------------------
# TESTS: one run
# ---------------------------------------------------------------------------


def test_tc_met_1_the_numbers_of_a_hand_made_run_as_worked_out_on_paper() -> None:
    """TC-MET-1: totals A 21 - 10 = 11, B 26 - 11 = 15, D 31 - 13 = 18, C 41 - 12 = 29 (from C's FIRST
    request, across two retries); waits 2, 2, 8, 31 - 12 = 19; the class's own total of C~3 is
    41 - 20 = 21."""
    found = metrics.run_metrics(hand_made())
    assert list(found) == list(metrics.METRIC_KEYS)
    assert found["passengers"] == 5  # A, B, C, D, E
    assert found["arrived"] == 4  # E never arrived
    assert found["mean_total_s"] == 18.25  # (11 + 15 + 18 + 29) / 4
    assert found["median_total_s"] == 15.0  # sorted 11, 15, 18, 29: rank ceil(0.5 * 4) = 2
    assert found["p90_total_s"] == 29.0  # rank ceil(0.9 * 4) = 4
    assert found["p95_total_s"] == 29.0  # rank ceil(0.95 * 4) = 4
    assert found["max_total_s"] == 29.0
    assert found["mean_wait_s"] == 7.75  # (2 + 2 + 8 + 19) / 4
    assert found["max_wait_s"] == 19.0
    assert found["mean_request_total_s"] == 16.25  # (11 + 15 + 18 + 21) / 4
    assert found["left_behind"] == 1  # C, once counted although left behind twice
    assert found["retries"] == 2  # C~2 and C~3
    assert found["stops"] == 7
    assert found["stops_per_elevator"] == {"E1": 4, "E2": 3}
    assert found["passengers_per_stop"] == 8 / 7  # 8 through the doors / 7 stops
    assert found["end_time_s"] == 53.0


def test_tc_met_2_the_numbers_go_to_json_unchanged() -> None:
    """TC-MET-2: the result is plain data: written to JSON and read back it is equal."""
    found = metrics.run_metrics(hand_made())
    assert json.loads(json.dumps(found)) == found


def test_tc_met_3_a_run_with_nobody_arrived_has_no_times() -> None:
    """TC-MET-3: a recording with no passenger: counts 0 and every time None, never a division by 0."""
    found = metrics.run_metrics(Recording(elevators=[elevator("E1")]))
    assert found["arrived"] == 0 and found["passengers"] == 0 and found["stops"] == 0
    for key in ("mean_total_s", "median_total_s", "p90_total_s", "max_total_s", "mean_wait_s"):
        assert found[key] is None, key
    assert found["passengers_per_stop"] is None
    assert found["stops_per_elevator"] == {"E1": 0}


def test_tc_met_4_percentiles_by_nearest_rank() -> None:
    """TC-MET-4: the p-th percentile is the value at rank ceil(p / 100 * n) of the sorted list (from 1)."""
    values = [7.0, 1.0, 10.0, 3.0, 2.0, 9.0, 4.0, 6.0, 5.0, 8.0]  # 1 to 10, not sorted
    assert metrics.percentile(values, 90) == 9.0
    assert metrics.percentile(values, 50) == 5.0
    assert metrics.percentile(values, 95) == 10.0  # ceil(9.5) = 10
    assert metrics.percentile(values, 100) == 10.0
    assert metrics.percentile(values, 1) == 1.0  # ceil(0.1) = 1
    assert metrics.percentile([4.5], 90) == 4.5
    assert metrics.percentile([], 90) is None
    assert values[0] == 7.0  # the list is not changed


# ---------------------------------------------------------------------------
# TESTS: comparing runs
# ---------------------------------------------------------------------------


def test_tc_met_5_compare_takes_the_mean_over_seeds_and_keeps_the_worst_cell() -> None:
    """TC-MET-5: per building and profile: the mean over seeds, the worst passenger and the worst seed kept,
    left behind summed; the best method is at or below on morning_up (45 = 45) and worse on mixed."""
    table = metrics.compare(hand_made_runs(), BEST)
    assert table["format"] == 1
    assert table["methods"] == [NEAREST, BEST]
    assert [(row["building"], row["profile"]) for row in table["rows"]] == [
        ("b", "morning_up"),
        ("b", "mixed"),
    ]
    morning = table["rows"][0]
    assert (morning["seeds"], morning["requests"]) == (2, 10)
    assert morning["mean_total_s"] == {NEAREST: 45.0, BEST: 45.0}
    assert morning["max_total_s"] == {NEAREST: 100.0, BEST: 120.0}  # the worst passenger of all seeds
    assert morning["worst_mean_total_s"] == {NEAREST: 50.0, BEST: 60.0}  # the worst seed
    assert morning["mean_wait_s"] == {NEAREST: 15.0, BEST: 7.5}
    assert morning["left_behind"] == {NEAREST: 3, BEST: 0}  # summed over the seeds
    assert morning["best_not_worse"] is True
    assert table["rows"][1]["best_not_worse"] is False
    assert table["verdict"] == {"best": BEST, "profiles": 2, "best_not_worse_on": 1}
    assert json.loads(json.dumps(table)) == table


def test_tc_met_6_compare_one_scenario_with_two_methods_is_a_one_row_table() -> None:
    """TC-MET-6: several runs of the same requests with different methods: one row, one seed; the best
    method defaults to the last method named."""
    runs = [run for run in hand_made_runs() if run.profile == "mixed" and run.seed == 1]
    table = metrics.compare(runs)
    assert len(table["rows"]) == 1
    assert table["rows"][0]["seeds"] == 1
    assert table["rows"][0]["mean_total_s"] == {NEAREST: 20.0, BEST: 25.0}
    assert table["verdict"]["best"] == BEST


def test_tc_met_7_the_comparison_is_written_and_printed(tmp_path: Path) -> None:
    """TC-MET-7: write_comparison writes the table as JSON (UTF-8, a final newline) that reads back equal;
    comparison_lines prints one line per row with each method's mean total time."""
    table = metrics.compare(hand_made_runs(), BEST)
    target = tmp_path / "deeper" / "comparison.json"
    metrics.write_comparison(target, table)
    text = target.read_text(encoding="utf-8")
    assert text.endswith("\n")
    assert json.loads(text) == table
    lines = metrics.comparison_lines(table)
    assert len(lines) == 1 + len(table["rows"]) + 1  # header, rows, verdict
    assert "morning_up" in lines[1] and "45.0" in lines[1]
    assert "1 of 2" in lines[-1]


def test_tc_met_8_a_run_result_names_its_building_profile_and_seed() -> None:
    """TC-MET-8: result_of takes the building from the config's file name and the profile and seed from the
    traffic block; a stored list counts as its own profile with seed 0."""
    office = scenario.load_scenario(SCENARIOS / "office_lunch.scenario.json")
    recording = Recording(method=NEAREST)
    found = metrics.result_of(office, recording)
    assert (found.building, found.profile, found.seed, found.requests) == ("ariel_tower", "lunch", 1, 200)
    assert found.method == NEAREST
    byhand = scenario.load_scenario(SCENARIOS / "byhand_4_floors.scenario.json")
    found = metrics.result_of(byhand, recording)
    assert (found.building, found.profile, found.seed, found.requests) == (
        "byhand_4_floors",
        "byhand_4_floors",
        0,
        3,
    )


def test_tc_met_10_a_profile_counts_only_when_the_best_method_holds_on_every_building() -> None:
    """TC-MET-10: morning_up on two buildings, the best method at or below on b1 (40 < 50) and worse on b2
    (60 > 50); mixed on b1 at or below. Row flags True, False, True; the verdict counts only mixed, so a
    profile lost on one building is not counted as won (PLAN M2b: "at least 3 of 4 profiles")."""
    runs: list[metrics.RunResult] = []
    for place, profile, near, best in (("b1", "morning_up", 50.0, 40.0), ("b2", "morning_up", 50.0, 60.0)):
        runs.append(metrics.RunResult(place, profile, 1, 10, NEAREST, numbers(near, near, near, 0)))
        runs.append(metrics.RunResult(place, profile, 1, 10, BEST, numbers(best, best, best, 0)))
    runs.append(metrics.RunResult("b1", "mixed", 1, 10, NEAREST, numbers(30.0, 30.0, 30.0, 0)))
    runs.append(metrics.RunResult("b1", "mixed", 1, 10, BEST, numbers(30.0, 30.0, 30.0, 0)))
    table = metrics.compare(runs, BEST)
    flags = [(row["building"], row["profile"], row["best_not_worse"]) for row in table["rows"]]
    assert flags == [("b1", "morning_up", True), ("b2", "morning_up", False), ("b1", "mixed", True)]
    assert table["verdict"] == {"best": BEST, "profiles": 2, "best_not_worse_on": 1}


def test_tc_met_11_a_seed_without_a_number_leaves_the_cell_without_a_number() -> None:
    """TC-MET-11: each number of a row is over ALL its seeds (BUILD_SPEC 10). Nearest elevator has nobody
    arrived on seed 2 (mean total None): its mean total and its worst passenger are None, not seed 1's
    numbers alone; its left behind, known on both seeds, is summed. A method with no run for seed 2 has no
    number at all. A row with a cell missing is never counted as "at or below": it is not known."""
    runs = [
        metrics.RunResult("b", "lunch", 1, 10, NEAREST, numbers(40.0, 80.0, 10.0, 1)),
        metrics.RunResult("b", "lunch", 1, 10, BEST, numbers(30.0, 60.0, 5.0, 0)),
        metrics.RunResult("b", "lunch", 2, 10, NEAREST, numbers(40.0, 80.0, 10.0, 2)),
        metrics.RunResult("b", "lunch", 2, 10, BEST, numbers(30.0, 60.0, 5.0, 0)),
        metrics.RunResult("b", "lunch", 1, 10, "other", numbers(20.0, 20.0, 2.0, 0)),
    ]
    runs[2].metrics["mean_total_s"] = None  # nobody arrived: run_metrics gives None for every time
    runs[2].metrics["max_total_s"] = None
    table = metrics.compare(runs, BEST)
    row = table["rows"][0]
    assert row["seeds"] == 2
    assert row["mean_total_s"] == {NEAREST: None, BEST: 30.0, "other": None}
    assert row["max_total_s"] == {NEAREST: None, BEST: 60.0, "other": None}
    assert row["worst_mean_total_s"] == {NEAREST: None, BEST: 30.0, "other": None}
    assert row["mean_wait_s"] == {NEAREST: 10.0, BEST: 5.0, "other": None}
    assert row["left_behind"] == {NEAREST: 3, BEST: 0, "other": None}
    assert row["best_not_worse"] is False
    assert table["verdict"]["best_not_worse_on"] == 0
    assert metrics.compare(runs[:2], BEST)["rows"][0]["best_not_worse"] is True  # seed 1 alone: complete


# ---------------------------------------------------------------------------
# TESTS: a real run, and a second way of computing its numbers
# ---------------------------------------------------------------------------


def test_tc_met_9_a_real_run_gives_the_numbers_of_its_output_files(tmp_path: Path) -> None:
    """TC-MET-9: a crowded run (small elevators, a scripted allocator, passengers left behind): every number
    equals the one computed again from output.csv, retries.csv and stops.csv alone."""
    config = contract_io.load_config(SCENARIOS / "tower_small_elevators.config.json")
    requests = generator.generate_requests(config, "morning_up", 80, 2.0, 0.85, 4)
    recording = engine.run(config, requests, engine.RunSettings(), helpers.Seeded(4))
    recording.save(tmp_path)
    found = metrics.run_metrics(recording)
    assert found["left_behind"] > 0  # the case the chain of retries is about did happen
    output = read_rows(tmp_path / "output.csv")
    retries = read_rows(tmp_path / "retries.csv")
    stops = read_rows(tmp_path / "stops.csv")
    first_of = {row["new_id"]: row["first_id"] for row in retries}
    asked: dict[str, float] = {}
    picked: dict[str, float] = {}
    dropped: dict[str, float] = {}
    for row in output:
        if row["event"] == "ASSIGN":
            asked[row["request_id"]] = float(row["time_s"])
        elif row["event"] == "PICKUP":
            picked[row["request_id"]] = float(row["time_s"])
        else:
            dropped[row["request_id"]] = float(row["time_s"])
    totals: list[float] = []
    waits: list[float] = []
    own: list[float] = []
    for request_id in dropped:
        first = first_of.get(request_id, request_id)
        totals.append(dropped[request_id] - asked[first])
        waits.append(picked[request_id] - asked[first])
        own.append(dropped[request_id] - asked[request_id])
    totals.sort()
    assert found["passengers"] == len(requests)
    assert found["arrived"] == len(dropped) == len(requests)
    assert found["mean_total_s"] == pytest.approx(sum(totals) / len(totals), abs=PRINTED)
    assert found["median_total_s"] == pytest.approx(totals[math.ceil(0.5 * len(totals)) - 1], abs=PRINTED)
    assert found["p90_total_s"] == pytest.approx(totals[math.ceil(0.9 * len(totals)) - 1], abs=PRINTED)
    assert found["p95_total_s"] == pytest.approx(totals[math.ceil(0.95 * len(totals)) - 1], abs=PRINTED)
    assert found["max_total_s"] == pytest.approx(totals[-1], abs=PRINTED)
    assert found["mean_wait_s"] == pytest.approx(sum(waits) / len(waits), abs=PRINTED)
    assert found["max_wait_s"] == pytest.approx(max(waits), abs=PRINTED)
    assert found["mean_request_total_s"] == pytest.approx(sum(own) / len(own), abs=PRINTED)
    assert found["left_behind"] == len({row["first_id"] for row in retries})
    assert found["retries"] == len(retries)
    assert found["stops"] == len(stops)
    for name in ("E1", "E2", "E3", "E4"):
        assert found["stops_per_elevator"][name] == sum(1 for row in stops if row["elevator_id"] == name)
    through = sum(int(row["exits"]) + int(row["boardings"]) for row in stops)
    assert found["passengers_per_stop"] == pytest.approx(through / len(stops))
    assert found["end_time_s"] == pytest.approx(
        max(float(row["doors_closed_s"]) for row in stops), abs=PRINTED
    )


def file_numbers(folder: Path) -> dict[str, float]:
    """Returns the numbers of one saved run that compare() combines, computed from output.csv and
    retries.csv alone (as TC-MET-9 does): mean, worst and 90th-percentile total time, mean waiting time,
    seconds; left_behind (passengers) and retries (new requests). folder: where the run was saved."""
    output = read_rows(folder / "output.csv")
    retries = read_rows(folder / "retries.csv")
    first_of = {row["new_id"]: row["first_id"] for row in retries}
    asked: dict[str, float] = {}
    picked: dict[str, float] = {}
    dropped: dict[str, float] = {}
    for row in output:
        if row["event"] == "ASSIGN":
            asked[row["request_id"]] = float(row["time_s"])
        elif row["event"] == "PICKUP":
            picked[row["request_id"]] = float(row["time_s"])
        else:
            dropped[row["request_id"]] = float(row["time_s"])
    totals = sorted(dropped[key] - asked[first_of.get(key, key)] for key in dropped)
    waits = [picked[key] - asked[first_of.get(key, key)] for key in picked]
    return {
        "mean_total_s": sum(totals) / len(totals),
        "max_total_s": totals[-1],
        "p90_total_s": totals[math.ceil(0.9 * len(totals)) - 1],
        "mean_wait_s": sum(waits) / len(waits),
        "left_behind": len({row["first_id"] for row in retries}),
        "retries": len(retries),
    }


def test_tc_met_12_a_row_of_the_comparison_table_equals_the_one_recomputed_from_the_run_files(
    tmp_path: Path,
) -> None:
    """TC-MET-12: a second way for compare(): the first COMPARED_SEEDS seeds of one row of the comparison
    set, both methods, through the twin; the row of compare() equals the row recomputed from each run's
    output.csv and retries.csv alone: the mean over the seeds of the mean total, mean waiting and 90th
    percentile times, the worst passenger and the worst seed's mean, the sums of left_behind and
    retries (times within the 2 decimals of the files), and best_not_worse from the recomputed means."""
    chosen = []
    for loaded in scenario.load_comparison_set():
        assert loaded.traffic is not None
        if (
            loaded.building,
            loaded.traffic.profile,
        ) == COMPARED_ROW and loaded.traffic.seed <= COMPARED_SEEDS:
            chosen.append(loaded)
    assert len(chosen) == COMPARED_SEEDS
    runs: list[metrics.RunResult] = []
    again: dict[str, list[dict[str, float]]] = {NEAREST: [], BEST: []}
    for loaded in chosen:
        for method in (NEAREST, BEST):
            allocator = link.WireAllocator(link.CallableTransport(TwinAllocator().handle_line))
            recording = engine.run(
                loaded.config, loaded.requests, scenario.run_settings(loaded, method), allocator
            )
            allocator.close()
            folder = tmp_path / loaded.name / method
            recording.save(folder)
            runs.append(metrics.result_of(loaded, recording))
            again[method].append(file_numbers(folder))
    table = metrics.compare(runs, BEST)
    assert len(table["rows"]) == 1
    row = table["rows"][0]
    assert (row["building"], row["profile"], row["seeds"]) == (*COMPARED_ROW, COMPARED_SEEDS)
    for method in (NEAREST, BEST):
        seeds = again[method]
        means = [one["mean_total_s"] for one in seeds]
        assert row["mean_total_s"][method] == pytest.approx(sum(means) / len(means), abs=PRINTED)
        assert row["worst_mean_total_s"][method] == pytest.approx(max(means), abs=PRINTED)
        worst = max(one["max_total_s"] for one in seeds)
        assert row["max_total_s"][method] == pytest.approx(worst, abs=PRINTED)
        p90 = sum(one["p90_total_s"] for one in seeds) / len(seeds)
        assert row["p90_total_s"][method] == pytest.approx(p90, abs=PRINTED)
        wait = sum(one["mean_wait_s"] for one in seeds) / len(seeds)
        assert row["mean_wait_s"][method] == pytest.approx(wait, abs=PRINTED)
        assert row["left_behind"][method] == sum(int(one["left_behind"]) for one in seeds)
        assert row["retries"][method] == sum(int(one["retries"]) for one in seeds)
    lat = sum(one["mean_total_s"] for one in again[BEST])
    nearest = sum(one["mean_total_s"] for one in again[NEAREST])
    assert abs(lat - nearest) > COMPARED_SEEDS * PRINTED  # the verdict below is not decided by rounding
    assert row["best_not_worse"] == (lat < nearest)
