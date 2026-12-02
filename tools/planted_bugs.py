"""Plants known bugs, one at a time, in a copy of the project and checks that a test catches each one.

Why: the teacher's rule is that tests must find and locate a planted bug. A test suite that stays
green with a bug inside is not protecting anything.

How: for every bug in BUGS the whole project is copied to a temporary folder, one line is changed
there, and the test listed for that bug is run in the copy. The real files are never changed.
Every milestone adds its own bugs to BUGS (PLAN M2b asks for at least 10).

Run: python tools/planted_bugs.py
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
TEST_TIMEOUT_S = 120.0  # one planted-bug test run never needs longer than this
PYTEST_FAILED = 1  # pytest's exit code for "tests ran and some failed"
NOT_COPIED = (
    ".git",
    ".venv",
    ".python",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "build",
    "out",
    ".pio",
)


@dataclass(frozen=True)
class PlantedBug:
    """One known bug and the test that must catch it.

    bug_id: a short id, like "PB-1". what: what the bug breaks, in plain words.
    file: the file to change, relative to the repo root. original: text that is in the file exactly once.
    planted: the text that replaces it. test_file, test_name: the test that must fail.
    """

    bug_id: str
    what: str
    file: str
    original: str
    planted: str
    test_file: str
    test_name: str


BUGS: tuple[PlantedBug, ...] = (
    PlantedBug(
        bug_id="PB-1",
        what="someone edits a class contract file (the seed of the example)",
        file="contract/example.config.json",
        original='"seed": 42,',
        planted='"seed": 43,',
        test_file="tests/test_contract_files.py",
        test_name="test_tc_con_1_contract_file_matches_its_pinned_hash",
    ),
    PlantedBug(
        bug_id="PB-2",
        what="the word count starts counting table rows as prose",
        file="tools/word_count.py",
        original='if stripped.startswith("|"):',
        planted='if stripped.startswith("||"):',
        test_file="tests/test_word_count.py",
        test_name="test_tc_doc_2_tables_code_blocks_and_tags_are_not_counted",
    ),
    # M2b: at least 2 in each of motion, engine, elevator rules, contract adapter, C cost code (PLAN M2b).
    PlantedBug(
        bug_id="PB-3",
        what="motion: the peak speed of a leg drops the /2 of the start speed's term",
        file="sim/motion.py",
        original="peak = math.sqrt(accel * dist + v0 * v0 / 2.0)",
        planted="peak = math.sqrt(accel * dist + v0 * v0)",
        test_file="tests/test_motion.py",
        test_name="test_tc_mot_4_a_leg_as_long_as_the_braking_distance_only_brakes",
    ),
    PlantedBug(
        bug_id="PB-4",
        what="motion: the rest-to-rest time takes off only one ramp, not two",
        file="sim/motion.py",
        original="cruise = d - ramp - ramp",
        planted="cruise = d - ramp",
        test_file="tests/test_motion.py",
        test_name="test_tc_mot_8_rest_to_rest_time_is_the_leg_from_rest",
    ),
    PlantedBug(
        bug_id="PB-5",
        what="motion: while braking the position forgets the cruise distance",
        file="sim/motion.py",
        original="gone = self.d_acc + self.cruise + self.peak * s - 0.5 * self.accel * s * s",
        planted="gone = self.d_acc + self.peak * s - 0.5 * self.accel * s * s",
        test_file="tests/test_motion.py",
        test_name="test_tc_mot_5_position_and_speed_are_continuous_at_the_phase_borders",
    ),
    PlantedBug(
        bug_id="PB-6",
        what="engine: a retry goes before a request of the file at the same instant",
        file="sim/engine.py",
        original="from_file = t_file <= t_retry + EPS",
        planted="from_file = t_file < t_retry - EPS",
        test_file="tests/test_engine.py",
        test_name="test_tc_eng_13_a_request_of_the_file_comes_before_a_retry_of_the_same_instant",
    ),
    PlantedBug(
        bug_id="PB-7",
        what="engine: the reported load uses 80 kg, not the scenario's passenger weight",
        file="sim/engine.py",
        original="load_kg = persons * world.settings.passenger_weight_kg",
        planted="load_kg = persons * DEFAULT_WEIGHT_KG",
        test_file="tests/test_engine.py",
        test_name="test_tc_eng_37_passenger_weight_decides_who_fits_and_the_reported_load",
    ),
    PlantedBug(
        bug_id="PB-8",
        what="engine: a retry id carries the old attempt number (off by one)",
        file="sim/engine.py",
        original='new_id = f"{old.first_id}~{attempt}"',
        planted='new_id = f"{old.first_id}~{old.attempt}"',
        test_file="tests/test_engine.py",
        test_name="test_tc_eng_23_a_passenger_left_behind_twice_gets_attempt_3_and_keeps_its_place_in_the_files",
    ),
    PlantedBug(
        bug_id="PB-9",
        what="engine: a request goes before an elevator event of the same instant",
        file="sim/engine.py",
        original="if t_event <= max(world.time_s, t_ask) + EPS:",
        planted="if t_event < max(world.time_s, t_ask) - EPS:",
        test_file="tests/test_engine.py",
        test_name="test_tc_eng_8_a_request_at_the_instant_the_last_boarding_ends_meets_closing_doors",
    ),
    PlantedBug(
        bug_id="PB-10",
        what="elevator rules: one passenger more than max_persons fits (off by one)",
        file="sim/elevator_machine.py",
        original="if n >= self.model.max_persons:",
        planted="if n > self.model.max_persons:",
        test_file="tests/test_elevator_machine.py",
        test_name="test_tc_pol_10_room_is_checked_by_persons_and_by_weight",
    ),
    PlantedBug(
        bug_id="PB-11",
        what="elevator rules: two requests of the same time board by the higher number first",
        file="sim/elevator_machine.py",
        original="return a.t_req == b.t_req and a.number < b.number",
        planted="return a.t_req == b.t_req and a.number > b.number",
        test_file="tests/test_elevator_machine.py",
        test_name="test_tc_pol_4_boarding_order_is_request_time_then_number",
    ),
    PlantedBug(
        bug_id="PB-12",
        what="elevator rules: the sweep heads for the farthest rider's floor, not the nearest",
        file="sim/elevator_machine.py",
        original="if best is None or (p.dst - best) * d < 0:",
        planted="if best is None or (p.dst - best) * d > 0:",
        test_file="tests/test_elevator_machine.py",
        test_name="test_tc_pol_8_pick_target_takes_the_nearest_sweep_stop_then_the_farthest_turn",
    ),
    PlantedBug(
        bug_id="PB-13",
        what="elevator rules: a late passenger's pickup is the doors-open time, before the request",
        file="sim/elevator_machine.py",
        original="p.pickup_s = _later(self.t_doors, p.t_req)",
        planted="p.pickup_s = self.t_doors",
        test_file="tests/test_elevator_machine.py",
        test_name="test_tc_pol_19_a_request_while_the_doors_are_open_boards_in_the_same_stop",
    ),
    PlantedBug(
        bug_id="PB-14",
        what="contract adapter: a floor range loses its top floor (off by one)",
        file="sim/contract_io.py",
        original="return tuple(range(low, high + 1))",
        planted="return tuple(range(low, high))",
        test_file="tests/test_contract_io.py",
        test_name="test_tc_con_4_the_example_config_loads_into_our_records",
    ),
    PlantedBug(
        bug_id="PB-15",
        what="contract adapter: output.csv swaps the src and dst columns",
        file="sim/contract_io.py",
        original="[row.request_id, printed, row.src, row.dst, row.elevator_id, row.event, row.floor]",
        planted="[row.request_id, printed, row.dst, row.src, row.elevator_id, row.event, row.floor]",
        test_file="tests/test_contract_io.py",
        test_name="test_tc_con_18_the_contracts_output_example_comes_out_to_the_letter",
    ),
    PlantedBug(
        bug_id="PB-16",
        what="contract adapter: two rows of requests.csv with the same time are refused",
        file="sim/contract_io.py",
        original="if requests and request.time_s < requests[-1].time_s:",
        planted="if requests and request.time_s <= requests[-1].time_s:",
        test_file="tests/test_contract_io.py",
        test_name="test_tc_con_14_rows_with_the_same_time_keep_their_file_order",
    ),
    PlantedBug(
        bug_id="PB-17",
        what="C cost code: the new passenger's own time ends at the pickup, not the drop-off",
        file="allocator/core/methods.c",
        original="c->own_s = added_trip->dropoff_s - p->t_req;",
        planted="c->own_s = added_trip->pickup_s - p->t_req;",
        test_file="tests/test_c_core.py",
        test_name="test_tc_alc_9_least_added_time_and_explain_tests_pass",
    ),
    PlantedBug(
        bug_id="PB-18",
        what="C cost code: the cost drops the time added to the passengers already inside",
        file="allocator/core/methods.c",
        original="c->cost_s = c->own_s + added;",
        planted="c->cost_s = c->own_s;",
        test_file="tests/test_c_core.py",
        test_name="test_tc_alc_9_least_added_time_and_explain_tests_pass",
    ),
    PlantedBug(
        bug_id="PB-19",
        what="C cost code: costs within TIE_BAND_S no longer count as a tie",
        file="allocator/core/methods.c",
        original="c->cost_s <= lowest + TIE_BAND_S)",
        planted="c->cost_s <= lowest)",
        test_file="tests/test_c_core.py",
        test_name="test_tc_alc_9_least_added_time_and_explain_tests_pass",
    ),
    PlantedBug(
        bug_id="PB-20",
        what="C cost code: the added time of the earlier passengers is summed with the wrong sign",
        file="allocator/core/methods.c",
        original="added = added + (a->scratch[k].dropoff_s - a->before_s[k]);",
        planted="added = added + (a->before_s[k] - a->scratch[k].dropoff_s);",
        test_file="tests/test_parity.py",
        test_name="test_tc_x_7_c_equals_the_twin_with_a_forecast_after_every_response",
    ),
    # Check P9 (BUILD_SPEC 11): the planted "scan every trip". The answers stay the same; only the work grows.
    PlantedBug(
        bug_id="PB-21",
        what="twin model: the look-ahead copies every open trip of the building, not only its elevator's",
        file="allocator/twin/model.py",
        original="        if item.elevator == e:\n            p = copy.copy(item.trip)",
        planted="        if True:\n            p = copy.copy(item.trip)",
        test_file="tests/test_lat.py",
        test_name="test_tc_lat_12_the_work_per_request_stays_under_its_budget",
    ),
    # The survivors of the blind round of M2b, each named against the unit test of its own file.
    PlantedBug(
        bug_id="PB-22",
        what="motion: a leg that starts while moving brakes for (peak - v0) / accel, like its speed-up",
        file="sim/motion.py",
        original="self.t_dec: float = peak / accel",
        planted="self.t_dec: float = (peak - v0) / accel",
        test_file="tests/test_motion.py",
        test_name="test_tc_mot_3_a_leg_that_starts_while_moving",
    ),
    PlantedBug(
        bug_id="PB-23",
        what="engine: a request goes before an elevator event within EPS of it (or at the same time)",
        file="sim/engine.py",
        original="if t_event <= max(world.time_s, t_ask) + EPS:",
        planted="if t_event < max(world.time_s, t_ask):",
        test_file="tests/test_engine.py",
        test_name="test_tc_eng_10_a_request_at_the_instant_the_doors_finish_closing_is_too_late",
    ),
    PlantedBug(
        bug_id="PB-24",
        what="twin: Nearest elevator gives a tie in distance to the last elevator, not the first",
        file="allocator/twin/methods.py",
        original="or (best_full == full and distance < best_distance)",
        planted="or (best_full == full and distance <= best_distance)",
        test_file="tests/test_twin.py",
        test_name="test_tc_twn_6_nearest_elevator_by_the_latest_reports",
    ),
    # The order of the sum of added times, and the tie band of the pickups (closing points of M2b).
    PlantedBug(
        bug_id="PB-25",
        what="C cost code: the added time is summed in the order of the trip list, not in order of number",
        file="allocator/core/methods.c",
        original="        last = a->trips[k].number;",
        planted=(
            "        for (k = 0; k < n; k++) { if (a->trips[k].elevator == e && (a->scratch[k].flags & "
            "TRIP_DROPPED) != 0 && (a->before_flags[k] & TRIP_DROPPED) != 0) { added = added + "
            "(a->scratch[k].dropoff_s - a->before_s[k]); } } break;"
        ),
        test_file="tests/test_c_core.py",
        test_name="test_tc_alc_10_added_times_are_summed_in_order_of_number",
    ),
    PlantedBug(
        bug_id="PB-26",
        what="twin: a pickup within TIE_BAND_S of the earliest no longer counts as a tie",
        file="allocator/twin/methods.py",
        original="        if when < math.inf and when <= earliest + TIE_BAND_S:",
        planted="        if when < math.inf and when <= earliest:",
        test_file="tests/test_lat.py",
        test_name="test_tc_lat_4_ties_go_by_cost_then_pickup_then_config_order",
    ),
    PlantedBug(
        bug_id="PB-27",
        what="C cost code: a pickup within TIE_BAND_S of the earliest no longer counts as a tie",
        file="allocator/core/methods.c",
        original="if (when < MACHINE_INFINITY && when <= earliest + TIE_BAND_S)",
        planted="if (when < MACHINE_INFINITY && when <= earliest)",
        test_file="tests/test_c_core.py",
        test_name="test_tc_alc_9_least_added_time_and_explain_tests_pass",
    ),
)


# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BugResult:
    """What happened when one bug was planted.

    bug_id: the bug's id. caught: True if its test failed. detail: one line that names the failing test.
    """

    bug_id: str
    caught: bool
    detail: str


def run_bug(bug: PlantedBug, repo_root: Path = REPO_ROOT) -> BugResult:
    """Plants one bug in a temporary copy of the project and runs the test listed for it.

    bug: the bug to plant. repo_root: the project to copy; it is only read.
    Returns whether the test caught the bug, with the line that names the failing test.
    """
    with tempfile.TemporaryDirectory(prefix="planted_bug_", ignore_cleanup_errors=True) as temp_dir:
        copy_root = Path(temp_dir) / "project"
        shutil.copytree(repo_root, copy_root, ignore=shutil.ignore_patterns(*NOT_COPIED))
        target = copy_root / bug.file
        # newline="" keeps every line end as it is, so only the planted text differs.
        with target.open(encoding="utf-8", newline="") as handle:
            content = handle.read()
        if content.count(bug.original) != 1:
            return BugResult(
                bug.bug_id, False, f"cannot plant: the original text is not in {bug.file} exactly once"
            )
        with target.open("w", encoding="utf-8", newline="") as handle:
            handle.write(content.replace(bug.original, bug.planted))
        done = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                bug.test_file,
                "-k",
                bug.test_name,
            ],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=TEST_TIMEOUT_S,
            cwd=copy_root,
            check=False,
        )
    failed_lines = [
        line for line in done.stdout.splitlines() if line.startswith("FAILED") and bug.test_name in line
    ]
    if done.returncode == PYTEST_FAILED and failed_lines:
        return BugResult(
            bug.bug_id, True, "caught by " + failed_lines[0].removeprefix("FAILED ").split(" - ")[0]
        )
    return BugResult(
        bug.bug_id, False, f"NOT caught: {bug.test_name} did not fail (pytest exit code {done.returncode})"
    )


def run_all(repo_root: Path = REPO_ROOT) -> list[BugResult]:
    """Plants every bug of BUGS, one after another.

    repo_root: the project to copy.
    Returns one result per bug, in the order of BUGS.
    """
    return [run_bug(bug, repo_root) for bug in BUGS]


def main() -> int:
    """Prints one line per planted bug.

    Returns 0 when every bug was caught, 1 otherwise.
    """
    results = run_all()
    for bug, result in zip(BUGS, results, strict=True):
        print(f"  {bug.bug_id}: {bug.what}")
        print(f"        {result.detail}")
    caught = sum(1 for result in results if result.caught)
    verdict = "PASS" if caught == len(results) else "FAIL"
    print(f"planted bugs: {verdict}, {caught} of {len(results)} caught")
    return 0 if caught == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
