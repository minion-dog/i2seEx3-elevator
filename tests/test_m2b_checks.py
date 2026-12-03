"""The safety checks of milestone M2b (PLAN section 10) that no other test file holds.

- TC-CHK-1, check P7: two separate processes, PYTHONHASHSEED 1 and 2, each `python -m sim generate` and
  `python -m sim run` with Least added time (the twin, so both sides are Python): the same bytes.
- TC-CHK-2, out of service: tower_outage with both methods through the real allocator: no ASSIGN row
  (no row at all) names the elevator that is out, and the allocator was told so by `service`.
- TC-CHK-3, limits (D18): one more elevator, floor, open trip or line byte than the limit gets an
  `error` from the allocator, and `python -m sim run` ends with three plain lines; at the limit it runs.
- TC-CHK-4: `python -m sim compare --quick` through the demo ladder writes a well-formed comparison.json.

The real allocator is the C stand-in when this PC has a C compiler, else the Python twin
(helpers.real_allocator). A test never writes into the project's own out/ (EX3_OUT, D48).

Run: python -m pytest tests/test_m2b_checks.py          (./run_tests.sh --quick leaves the slow ones out)
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import helpers
import pytest
from test_e2e import assert_three_plain_lines

from allocator.twin import state
from sim import __main__ as cli
from sim import contract_io, link, metrics, recording, scenario
from sim.model import Request

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
NEAREST = "nearest_elevator"
LAT = "least_added_time"
PARKING = "least_added_time_parking"  # the third method; compare runs all three, the verdict is its (D67)
COMMAND_WAIT_S = 600.0  # the longest one `python -m sim` may take; a first C build can be slow
HASH_SEEDS = ("1", "2")  # check P7: the two values of PYTHONHASHSEED
SAME_BYTES = ("requests.csv", "output.csv", "stops.csv", "retries.csv")  # check P7: these must be equal
P7_CONFIG = scenario.SCENARIOS_DIR / "tower_small_elevators.config.json"  # small elevators: retries too
P7_PROFILE = "morning_up"  # the generated scenario of check P7
P7_REQUESTS = 300  # its requests
P7_SEED = 7  # its seed
P7_GAP_S = "3.0"  # its mean gap, seconds: the elevators fill, passengers are left behind and ask again
OUTAGE = "tower_outage"  # the out-of-service scenario of the demo set (E2 is out)
LIMIT_CASES = ("elevators", "floors", "line_bytes", "open_trips")  # the four limits of D18
LINE_NAME_FILL = "x"  # the building name is made of this to reach an exact line length
FIRST_TIME_S = 1.0  # TC-CHK-3: the first request's time, seconds
TICK_S = 0.01  # TC-CHK-3: the gap between two requests of the open-trips case, seconds
COMPARE_PROFILES = 4  # the comparison set's profiles
COMPARE_BUILDINGS = 2  # and its buildings
ROW_KEYS = [  # the keys of one row of comparison.json, in order (sim/metrics.py COLUMNS)
    "building",
    "profile",
    "seeds",
    "requests",
    "mean_total_s",
    "max_total_s",
    "worst_mean_total_s",
    "p90_total_s",
    "mean_wait_s",
    "left_behind",
    "retries",
    "best_not_worse",
]
COUNTED = ("left_behind", "retries")  # the columns that hold whole numbers

# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def own_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Points EX3_OUT at the test's own folder, so no test writes into the project's out/ (D48)."""
    folder = tmp_path / "default_out"
    monkeypatch.setenv(cli.OUT_SETTING, str(folder))
    return folder


def sim_command(arguments: list[str], extra: dict[str, str]) -> "subprocess.CompletedProcess[str]":
    """Runs `python -m sim` as its own process, as the starters do, and returns what it printed.

    arguments: the words after `python -m sim`. extra: environment settings to add.
    """
    environment = dict(os.environ)
    environment["PYTHONUTF8"] = "1"
    environment.update(extra)
    return subprocess.run(
        [sys.executable, "-m", "sim", *arguments],
        cwd=REPO_ROOT,
        env=environment,
        capture_output=True,
        encoding="utf-8",
        timeout=COMMAND_WAIT_S,
        check=False,
    )


def config_line_bytes(raw: dict[str, Any]) -> int:
    """Returns how many bytes the `config` line of a building has on the wire, without its newline.

    raw: the config as parsed JSON. The line is taken from a real WireAllocator, so it is exactly the
    line a run sends.
    """
    sent: list[str] = []

    def keep(line: str) -> str:
        """Keeps the line and acks it."""
        sent.append(line)
        return '{"type":"ack","body":{}}'

    link.WireAllocator(link.CallableTransport(keep)).configure(contract_io.parse_config(raw))
    return len(sent[0].encode("utf-8"))


def limit_case(case: str, over: bool) -> tuple[dict[str, Any], list[Request]]:
    """Returns a building and a request list that sit exactly at one limit of D18, or one above it.

    case: one of LIMIT_CASES. over: True goes one above the limit.
    elevators: LIMIT_ELEVATORS copies of the example's E1 (+1). floors: a building that spans
    LIMIT_FLOORS floors (+1). line_bytes: a building whose `config` line, with its newline, has
    LIMIT_LINE_BYTES bytes (+1), by the length of its name. open_trips: E1 alone and LIMIT_OPEN_TRIPS + 1
    requests TICK_S apart, all before the first passenger can arrive; the last one is one too many
    (`over` is not read: the run of the limit itself is the first LIMIT_OPEN_TRIPS requests).
    """
    raw = helpers.example_raw()
    building = raw["building"]
    first = building["elevators"][0]
    extra = 1 if over else 0
    requests = [Request("R1", FIRST_TIME_S, 0, 5)]
    if case == "elevators":
        building["elevators"] = []
        for index in range(state.LIMIT_ELEVATORS + extra):
            building["elevators"].append(dict(first, id=f"E{index + 1}"))
    elif case == "floors":
        top = state.LIMIT_FLOORS - 1 + extra  # floors 0 to top: top + 1 floors
        building["floors"] = {"min": 0, "max": top}
        for elevator in building["elevators"]:
            elevator["floors"] = {"min": 0, "max": top}
    elif case == "line_bytes":
        building["name"] = LINE_NAME_FILL
        short = config_line_bytes(raw)
        wanted = state.LIMIT_LINE_BYTES - 1 + extra  # without the newline
        building["name"] = LINE_NAME_FILL * (wanted - short + len(LINE_NAME_FILL))
        assert config_line_bytes(raw) == wanted
    else:
        building["elevators"] = [first]
        requests = []
        for index in range(state.LIMIT_OPEN_TRIPS + 1):
            requests.append(Request(f"R{index + 1}", round(FIRST_TIME_S + TICK_S * index, 2), 0, 1))
    return raw, requests


def write_case(folder: Path, raw: dict[str, Any], requests: list[Request]) -> list[str]:
    """Writes a building and a request list as files, and returns the arguments of `run` that name them.

    folder: where to write. raw: the config as parsed JSON. requests: the rows of requests.csv.
    """
    folder.mkdir(parents=True, exist_ok=True)
    config_path = folder / "building.config.json"
    config_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    requests_path = folder / "requests.csv"
    contract_io.write_requests(requests_path, requests)
    return ["--config", str(config_path), "--requests", str(requests_path)]


def assignments(folder: Path) -> list[dict[str, str]]:
    """Returns the ASSIGN rows of a run's output.csv. folder: the run's folder."""
    rows = helpers.read_csv(folder / recording.OUTPUT_FILE)
    return [row for row in rows if row["event"] == "ASSIGN"]


# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_tc_chk_1_two_processes_with_other_hash_seeds_write_the_same_bytes(tmp_path: Path) -> None:
    """TC-CHK-1: check P7, same seed, same bytes: with PYTHONHASHSEED 1 and with 2, a separate process
    generates a scenario (`python -m sim generate`, small elevators in a morning rush) and another one runs
    it with Least added time through the twin (`python -m sim run`, the twin as its own process, also under
    that hash seed). requests.csv, output.csv, stops.csv and retries.csv are byte for byte the same, and
    so is recording.json apart from the allocator's own block; the run had retries, so the retry ids and
    the boarding order were exercised too."""
    found: list[dict[str, bytes]] = []
    for hash_seed in HASH_SEEDS:
        folder = tmp_path / f"hash_seed_{hash_seed}"
        extra = {"PYTHONHASHSEED": hash_seed, cli.OUT_SETTING: str(folder / "default_out")}
        made = folder / "requests.csv"
        words = ["generate", "--config", str(P7_CONFIG), "--profile", P7_PROFILE]
        words += ["--requests", str(P7_REQUESTS), "--seed", str(P7_SEED), "--mean-gap-s", P7_GAP_S]
        done = sim_command([*words, "--out", str(made)], extra)
        assert done.returncode == 0, done.stdout + done.stderr
        run = folder / "run"
        words = ["run", "--config", str(P7_CONFIG), "--requests", str(made), "--method", LAT]
        done = sim_command([*words, "--allocator", helpers.REAL_TWIN, "--out", str(run)], extra)
        assert done.returncode == 0, done.stdout + done.stderr
        files: dict[str, bytes] = {"requests.csv": made.read_bytes()}
        for name in SAME_BYTES[1:]:
            files[name] = (run / name).read_bytes()
        saved = json.loads((run / recording.RECORDING_FILE).read_text(encoding="utf-8"))
        saved.pop("allocator")
        files[recording.RECORDING_FILE] = json.dumps(saved).encode("utf-8")
        found.append(files)
    for name in found[0]:
        assert found[0][name] == found[1][name], name
    assert found[0]["requests.csv"].count(b"\n") == P7_REQUESTS + 1
    assert found[0]["retries.csv"].count(b"\n") > 1, "no passenger was left behind: a weaker check"


@pytest.mark.parametrize("method", [NEAREST, LAT])
def test_tc_chk_2_no_assign_row_names_the_elevator_that_is_out(tmp_path: Path, method: str) -> None:
    """TC-CHK-2: PLAN M2b "out of service": tower_outage (E2 out for the whole run) with each method,
    through the real allocator and the command line: no ASSIGN row, and no row at all, of output.csv
    names E2; every other elevator carries passengers; the wire log shows the `service` message for E2
    right after the method; recording.json marks E2 out of service; and nobody is lost
    (helpers.check_run_files)."""
    loaded = scenario.load_scenario(scenario.SCENARIOS_DIR / f"{OUTAGE}.scenario.json")
    assert loaded.out_of_service == ("E2",)
    out = tmp_path / method
    words = ["run", "--scenario", OUTAGE, "--method", method, "--allocator", helpers.real_allocator()]
    assert cli.main([*words, "--wire-log", "--out", str(out)]) == 0
    assigned = assignments(out)
    assert len(assigned) >= len(loaded.requests)
    assert [row for row in assigned if row["elevator_id"] == "E2"] == []
    every_row = helpers.read_csv(out / recording.OUTPUT_FILE)
    assert [row for row in every_row if row["elevator_id"] == "E2"] == []
    used = sorted({row["elevator_id"] for row in assigned})
    assert used == ["E1", "E3", "E4"], used
    sent: list[dict[str, Any]] = []
    for line in (out / link.SESSION_FILE).read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["direction"] == link.SENT:
            sent.append(json.loads(row["text"]))
    assert [message["type"] for message in sent[:3]] == ["config", "method", "service"]
    service = [message["body"] for message in sent if message["type"] == "service"]
    assert service == [{"elevator_id": "E2", "time_s": 0.0, "in_service": False}]
    data = json.loads((out / recording.RECORDING_FILE).read_text(encoding="utf-8"))
    flags = [(item["id"], item["in_service"]) for item in data["elevators"]]
    assert flags == [("E1", True), ("E2", False), ("E3", True), ("E4", True)]
    helpers.check_run_files(out, loaded.config, loaded.requests)


@pytest.mark.parametrize("case", LIMIT_CASES)
def test_tc_chk_3_one_more_than_a_limit_gets_an_error_and_ends_the_run_plainly(
    tmp_path: Path, case: str
) -> None:
    """TC-CHK-3: PLAN M2b "limits" (D18, BUILD_SPEC 8.4 and rule V12): through the real allocator and
    `python -m sim run`, one more elevator (17), floor (129), line byte (16,385 with the newline) or open
    trip (513) than the limit gets an `error` from the allocator, and the run ends with three plain lines
    that name what was refused; the traceback only in run-log.txt. At the limit itself (16 elevators,
    128 floors, 16,384 bytes) the same run ends with exit code 0; for the open trips the error comes at
    request 513 exactly, so the 512 before it were taken."""
    allocator = helpers.real_allocator()
    if case != "open_trips":
        raw, requests = limit_case(case, over=False)
        at_limit = tmp_path / "at_limit"
        arguments = write_case(at_limit, raw, requests)
        done = sim_command(["run", *arguments, "--allocator", allocator, "--out", str(at_limit)], {})
        assert done.returncode == 0, done.stdout + done.stderr
        assert len(assignments(at_limit)) == len(requests)
    raw, requests = limit_case(case, over=True)
    over = tmp_path / "over"
    arguments = write_case(over, raw, requests)
    done = sim_command(["run", *arguments, "--allocator", allocator, "--out", str(over)], {})
    refused = "the allocator failed on the config: it answered with an error"
    if case == "open_trips":
        last = requests[len(requests) - 1]
        refused = f'the allocator failed on request "{last.request_id}"'
        assert "it answered with an error" in done.stdout
    assert_three_plain_lines(done, over, refused)
    if case == "open_trips":
        assert len(assignments(over)) == state.LIMIT_OPEN_TRIPS  # the files so far are kept


@pytest.mark.slow
def test_tc_chk_4_compare_quick_writes_a_well_formed_comparison_file(tmp_path: Path) -> None:
    """TC-CHK-4: `python -m sim compare --quick`, as its own process through the demo ladder (the C
    stand-in when it proves itself): comparison.json has format 1, the three methods (D67), one row
    per building and profile of the comparison set (seed 1 only), each row with every column of
    sim/metrics.py and a number for each method (whole numbers for the counts); best_not_worse and
    the verdict agree with the numbers; the console shows exactly metrics.comparison_lines of the file."""
    out = tmp_path / "compare"
    done = sim_command(["compare", "--quick", "--out", str(out)], {})
    assert done.returncode == 0, done.stdout + done.stderr
    table = json.loads((out / metrics.COMPARISON_FILE).read_text(encoding="utf-8"))
    assert list(table) == ["format", "methods", "rows", "verdict"]
    assert table["format"] == metrics.FORMAT and table["methods"] == [NEAREST, LAT, PARKING]
    assert len(table["rows"]) == COMPARE_PROFILES * COMPARE_BUILDINGS
    bad: list[str] = []
    for row in table["rows"]:
        assert list(row) == ROW_KEYS, row
        assert row["seeds"] == 1 and row["requests"] > 0, row
        for column in ROW_KEYS[4 : len(ROW_KEYS) - 1]:
            assert list(row[column]) == [NEAREST, LAT, PARKING], (row["profile"], column)
            for value in row[column].values():
                expected = int if column in COUNTED else float
                assert isinstance(value, expected) and value >= 0, (row["profile"], column, value)
        judged = row["mean_total_s"]
        assert row["best_not_worse"] == (judged[PARKING] <= min(judged[NEAREST], judged[LAT])), row
        if not row["best_not_worse"]:
            bad.append(row["profile"])
    profiles = sorted({row["profile"] for row in table["rows"]})
    not_worse_on = len([profile for profile in profiles if profile not in bad])
    verdict = {"best": PARKING, "profiles": COMPARE_PROFILES, "best_not_worse_on": not_worse_on}
    assert table["verdict"] == verdict
    printed = done.stdout.splitlines()
    shown = metrics.comparison_lines(table)
    start = printed.index(shown[0])
    assert printed[start : start + len(shown)] == shown
    assert printed[0].startswith("Allocator: ")
    print("\n".join(printed))
