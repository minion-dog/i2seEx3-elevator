"""Tests of the command line of milestone M2b (BUILD_SPEC section 13): run with a scenario, demo with both
methods, compare, generate, the serial address, and `explain` read page by page over the wire (D49).

Most tests call sim.__main__.main() in this process; the allocator still runs as its own process (the
Python twin), exactly as for Maor. EX3_CC=none hides every C compiler, so the demo ladder picks the twin.
A test never writes into the project's own out/ folder: EX3_OUT points into the test's own folder (D48).

Run: python -m pytest tests/test_cli.py          (./run_tests.sh --quick leaves the slow ones out)
"""

import json
import os
import subprocess
import sys
import types
from pathlib import Path
from typing import Any

import helpers
import pytest

from allocator.twin.protocol import TwinAllocator  # a test may hold the twin; the simulator never does
from sim import __main__ as cli
from sim import contract_io, engine, generator, link, metrics, page, recording, scenario
from sim.model import Request, SimConfig

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
NEAREST = "nearest_elevator"
LEAST = "least_added_time"
PARKING = "least_added_time_parking"  # the third method; `compare` runs all three (D67)
TINY = "byhand_4_floors"  # the scenario of the by-hand sheet: 3 requests, every time a round number
NO_COMPILER = "none"  # EX3_CC set to this: no C compiler is found, so the demo ladder takes the twin
COMMAND_WAIT_S = 600.0  # the longest one `python -m sim` may take
BIG_ELEVATORS = 16  # the most elevators the allocator takes (BUILD_SPEC 8.4)
LONG_ID_BYTES = 31  # the longest id (BUILD_SPEC 8.3 V7)
EXPLAIN_PAGE = 8  # candidates in one `explain` reply (D49)
BIG_REQUESTS = 6  # requests of the 16-elevator run
GENERATED = 40  # requests of the generate test
RUN_FILES = (recording.OUTPUT_FILE, recording.STOPS_FILE, recording.RETRIES_FILE, recording.RECORDING_FILE)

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


def saved(folder: Path) -> dict[str, Any]:
    """Returns the parsed recording.json of a run's folder. folder: the folder."""
    data: dict[str, Any] = json.loads((folder / recording.RECORDING_FILE).read_text(encoding="utf-8"))
    return data


def big_building() -> SimConfig:
    """Returns a building of 16 elevators with 31-byte ids, all serving floors 0 to 9: an `explain` of it
    needs two pages (D49)."""
    raw = helpers.example_raw()
    model = raw["building"]["elevators"][0]
    raw["building"]["floors"] = {"min": 0, "max": 9}
    elevators: list[dict[str, Any]] = []
    for index in range(BIG_ELEVATORS):
        item = json.loads(json.dumps(model))
        item["id"] = f"E{index + 1:02d}".ljust(LONG_ID_BYTES, "x")
        item["floors"] = {"min": 0, "max": 9}
        item["initial_floor"] = index % 10
        elevators.append(item)
    raw["building"]["elevators"] = elevators
    return contract_io.parse_config(raw)


# ---------------------------------------------------------------------------
# TESTS: run
# ---------------------------------------------------------------------------


def test_tc_cli_1_run_a_scenario_by_name_with_the_twin(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """TC-CLI-1: `run --scenario byhand_4_floors --method least_added_time --allocator twin --wire-log
    --explain`: the by-hand times, the four files and session.jsonl, the metrics block, every passenger's
    explanation with both candidates, and run-info.json naming the twin."""
    out = tmp_path / "run"
    arguments = ["run", "--scenario", TINY, "--method", LEAST, "--allocator", "twin"]
    assert cli.main([*arguments, "--out", str(out), "--wire-log", "--explain"]) == 0
    printed = capsys.readouterr().out
    assert "R3        E1        11.00     18.00     11.50" in printed
    for name in (*RUN_FILES, link.SESSION_FILE):
        assert (out / name).stat().st_size > 0, name
    loaded = scenario.load_scenario(REPO_ROOT / "scenarios" / f"{TINY}.scenario.json")
    helpers.check_run_files(out, loaded.config, loaded.requests)
    data = saved(out)
    assert data["method"] == LEAST and data["scenario"]["name"] == TINY
    assert data["scenario"]["title"] == loaded.title
    assert data["metrics"] == metrics.run_metrics(recording.Recording.load(out))
    assert data["metrics"]["arrived"] == 3
    for passenger in data["passengers"]:
        explained = passenger["explain"]
        assert explained["number"] == passenger["number"] and explained["method"] == LEAST
        assert explained["chosen"] == passenger["elevator"] and explained["next"] is None
        assert [row["elevator_id"] for row in explained["candidates"]] == ["E1", "E2"]
    info = json.loads((out / cli.RUN_INFO_FILE).read_text(encoding="utf-8"))
    assert info["allocator"]["kind"] == "twin" and info["runs"][0]["scenario"] == TINY


def test_tc_cli_2_run_a_scenario_file_and_the_default_folder(
    tmp_path: Path, own_out: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """TC-CLI-2: `run --scenario FILE` reads a scenario file anywhere (its config next to it); without
    --out the files go to EX3_OUT/<scenario>/<method>/; without --explain no passenger has one."""
    for name in (f"{TINY}.config.json", f"{TINY}.requests.csv"):
        (tmp_path / name).write_bytes((REPO_ROOT / "scenarios" / name).read_bytes())
    text = (REPO_ROOT / "scenarios" / f"{TINY}.scenario.json").read_text(encoding="utf-8")
    path = tmp_path / "mine.scenario.json"
    path.write_text(text.replace(f'"name": "{TINY}"', '"name": "mine"'), encoding="utf-8")
    assert cli.main(["run", "--scenario", str(path), "--method", NEAREST, "--allocator", "twin"]) == 0
    folder = own_out / "mine" / NEAREST
    data = saved(folder)
    assert data["scenario"]["name"] == "mine" and data["method"] == NEAREST
    assert [p["explain"] for p in data["passengers"]] == [None, None, None]
    assert str(folder) in capsys.readouterr().out


def test_tc_cli_3_a_bad_scenario_name_gives_three_plain_lines(tmp_path: Path) -> None:
    """TC-CLI-3: an unknown scenario name: exit code 1, three plain lines that name it and the known
    scenarios, the traceback only in run-log.txt; also for --scenario together with --config."""
    out = tmp_path / "bad"
    done = sim_command(["run", "--scenario", "no_such_place", "--allocator", "twin", "--out", str(out)], {})
    assert done.returncode == 1, done.stdout + done.stderr
    assert done.stderr == "" and "Traceback" not in done.stdout
    lines = done.stdout.splitlines()
    assert len(lines) == 3, done.stdout
    assert lines[0].startswith("What failed: ") and '"no_such_place"' in lines[0] and TINY in lines[0]
    assert lines[1].startswith("What to do: ") and "scenario" in lines[1]
    assert lines[2] == f"Details: {out / cli.RUN_LOG_FILE}"
    assert "Traceback (most recent call last)" in (out / cli.RUN_LOG_FILE).read_text(encoding="utf-8")
    both = ["run", "--scenario", TINY, "--config", "x.json", "--requests", "y.csv", "--out", str(out)]
    done = sim_command(both, {})
    assert done.returncode == 1 and len(done.stdout.splitlines()) == 3, done.stdout
    assert "--scenario" in done.stdout.splitlines()[0]


def test_tc_cli_4_an_unknown_method_or_allocator_fails_plainly(capsys: pytest.CaptureFixture[str]) -> None:
    """TC-CLI-4: --method names one of the two methods; a serial address with nothing behind it fails in
    plain words, not with a traceback."""
    assert cli.main(["run", "--scenario", TINY, "--method", "fastest_guess", "--allocator", "twin"]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 3 and "fastest_guess" in lines[0] and "--method" in lines[0]
    assert cli.main(["run", "--scenario", TINY, "--allocator", "serial:"]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 3 and "serial" in lines[0], lines


def three_lines(printed: str) -> list[str]:
    """Returns the three plain lines of a failed command, checking their look. printed: its console text."""
    lines = printed.splitlines()
    assert len(lines) == 3, printed
    assert lines[0].startswith("What failed: ") and lines[1].startswith("What to do: "), printed
    assert lines[2].startswith("Details: "), printed
    return lines


def test_tc_cli_10_an_out_that_cannot_be_used_gets_its_own_advice(
    tmp_path: Path, own_out: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """TC-CLI-10: `run --out` naming a file that exists, and `generate --out` naming a folder: three plain
    lines whose advice is about the path (choose another --out), not about a file's format; nothing
    was run; the details file named in the third line was really written (the default output folder
    when --out cannot hold it)."""
    taken = tmp_path / "taken.txt"
    taken.write_text("not a folder\n", encoding="utf-8")
    cases = (
        ["run", "--scenario", TINY, "--allocator", "twin", "--out", str(taken)],
        [
            "generate",
            "--config",
            str(scenario.SCENARIOS_DIR / "byhand_4_floors.config.json"),
            "--profile",
            "mixed",
            "--requests",
            "5",
            "--seed",
            "1",
            "--out",
            str(tmp_path),
        ],
    )
    for arguments in cases:
        assert cli.main(arguments) == 1
        lines = three_lines(capsys.readouterr().out)
        assert "--out" in lines[1] and "format" not in lines[1], lines
        assert Path(lines[2].removeprefix("Details: ")).is_file(), lines[2]
    assert taken.read_text(encoding="utf-8") == "not a folder\n"


def test_tc_cli_11_compare_and_demo_check_their_out_before_any_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """TC-CLI-11: `compare` and `demo` with an --out inside a file (a folder that cannot be made) fail
    at once, before the allocator starts or any scenario runs, with the advice to choose another --out,
    and a details file that was really written."""
    monkeypatch.setenv("EX3_CC", NO_COMPILER)
    taken = tmp_path / "taken.txt"
    taken.write_text("", encoding="utf-8")
    for command in (["compare", "--quick"], ["demo", "--no-browser"]):
        assert cli.main([*command, "--out", str(taken / "inside")]) == 1
        lines = three_lines(capsys.readouterr().out)
        assert "--out" in lines[1], lines
        assert Path(lines[2].removeprefix("Details: ")).is_file(), lines[2]


def test_tc_cli_12_check_says_valid_or_names_the_broken_rule(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """TC-CLI-12: `check` reads a building file (and a requests.csv) the way every run reads it (D73):
    the contract's example is VALID with its building, floors and elevators named; a config with a
    key the contract does not know, and a request no elevator can serve, are NOT VALID with the
    reason (the line and the contract rule), and the exit code is 1."""
    example = REPO_ROOT / "contract" / "example.config.json"
    assert cli.main(["check", str(example)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("VALID:"), out
    broken = tmp_path / "broken.json"
    text = example.read_text(encoding="utf-8").replace('"seed"', '"seeed"', 1)
    broken.write_text(text, encoding="utf-8")
    assert cli.main(["check", str(broken)]) == 1
    out = capsys.readouterr().out
    assert out.startswith("NOT VALID:") and "seeed" in out, out
    requests = tmp_path / "requests.csv"
    requests.write_text("request_id,time_s,src,dst\nR1,0.0,0,9999\n", encoding="utf-8")
    assert cli.main(["check", str(example), "--requests", str(requests)]) == 1
    out = capsys.readouterr().out
    assert "NOT VALID:" in out and "line 2" in out and "rule 6" in out, out


# ---------------------------------------------------------------------------
# TESTS: the serial transport and explain over the wire
# ---------------------------------------------------------------------------


def test_tc_cli_5_serial_needs_pyserial_and_moves_whole_lines(monkeypatch: pytest.MonkeyPatch) -> None:
    """TC-CLI-5: `serial:PORT` opens the port with pyserial and moves whole lines both ways; without
    pyserial it is a LinkError that says what to install."""
    monkeypatch.setitem(sys.modules, "serial", None)  # import serial now fails
    with pytest.raises(link.LinkError, match="pyserial"):
        link.SerialTransport("/dev/ttyUSB0")

    class FakePort:
        """A serial port that answers each line with a fixed reply, in pieces of three bytes."""

        def __init__(self, port: str, baudrate: int, timeout: float) -> None:
            """port, baudrate, timeout: as pyserial takes them."""
            self.opened = (port, baudrate)
            self.written = b""
            self.waiting = b""
            self.closed = False

        def write(self, data: bytes) -> int:
            """Keeps what was written and makes the reply."""
            self.written += data
            self.waiting += b'{"type":"ack","body":{}}\r\n'
            return len(data)

        def flush(self) -> None:
            """Nothing to flush in a fake."""

        def read(self, size: int) -> bytes:
            """Returns at most three bytes of the reply."""
            piece = self.waiting[:3]
            self.waiting = self.waiting[3:]
            return piece

        def close(self) -> None:
            """Marks the port closed."""
            self.closed = True

    fake = types.ModuleType("serial")
    fake.Serial = FakePort  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "serial", fake)
    transport = link.SerialTransport(link.parse_serial_address("serial:COM3"))
    port = transport.port
    assert port.opened == ("COM3", link.SERIAL_BAUD)
    transport.send_line('{"type":"info","body":{}}')
    assert port.written == b'{"type":"info","body":{}}\n'
    assert transport.read_line(1.0) == '{"type":"ack","body":{}}'
    with pytest.raises(link.LinkTimeout):
        transport.read_line(0.05)
    transport.close()
    assert port.closed
    with pytest.raises(link.LinkError, match="serial:PORT"):
        link.parse_serial_address("serial:")


@pytest.mark.parametrize("which", ["twin", "standin"])
def test_tc_cli_6_explain_reads_every_page_of_a_16_elevator_building(tmp_path: Path, which: str) -> None:
    """TC-CLI-6: on a building of 16 elevators with 31-byte ids every explanation comes in two pages
    (from 0, then from 8, D49), from the twin and from the C stand-in; the engine keeps one body with all
    16 candidates, in config order, with the passenger, and the chosen elevator took the request."""
    config = big_building()
    requests = [Request(f"R{n}", 2.0 * n, n % 10, (n + 5) % 10) for n in range(1, BIG_REQUESTS + 1)]
    log = tmp_path / link.SESSION_FILE
    settings = engine.RunSettings(method=LEAST, ask_explain=True)
    if which == "twin":
        twin = TwinAllocator()
        allocator = link.WireAllocator(link.CallableTransport(twin.handle_line), wire_log=log)
        try:
            result = engine.run(config, requests, settings, allocator)
        finally:
            allocator.close()
    else:
        with link.launch_standin(link.STDIO) as standin:
            allocator = link.WireAllocator(standin.transport, wire_log=log)
            try:
                result = engine.run(config, requests, settings, allocator)
            finally:
                allocator.close()
    ids = [elevator.id for elevator in config.building.elevators]
    assert len(result.passengers) == BIG_REQUESTS
    for passenger in result.passengers:
        explained = passenger.explain
        assert isinstance(explained, dict)
        assert explained["number"] == passenger.number and explained["chosen"] == passenger.elevator
        assert [row["elevator_id"] for row in explained["candidates"]] == ids
        assert explained["next"] is None
    sent = [json.loads(json.loads(row)["text"]) for row in log.read_text(encoding="utf-8").splitlines()[::2]]
    pages = [message["body"] for message in sent if message["type"] == "explain"]
    assert pages == [{"from": 0}, {"from": EXPLAIN_PAGE}] * BIG_REQUESTS


# ---------------------------------------------------------------------------
# TESTS: generate, compare, demo
# ---------------------------------------------------------------------------


def test_tc_cli_7_generate_writes_the_generators_list(tmp_path: Path, own_out: Path) -> None:
    """TC-CLI-7: `generate` writes the generator's list as a requests.csv that read_requests takes; the
    mean gap is the comparison set's load rule unless --mean-gap-s names one; a bad profile fails plainly
    and its details go to the default output folder, not next to the --out file."""
    config_path = REPO_ROOT / "scenarios" / "tower_20_floors.config.json"
    config = contract_io.load_config(config_path)
    out = tmp_path / "made.requests.csv"
    words = ["generate", "--config", str(config_path), "--profile", "lunch", "--requests", str(GENERATED)]
    assert cli.main([*words, "--seed", "3", "--out", str(out)]) == 0
    gap_s = generator.mean_gap_for_load(cli.GENERATE_LOAD, len(config.building.elevators))
    expected = generator.generate_requests(
        config, "lunch", GENERATED, gap_s, generator.DEFAULT_ENTRY_SHARE, 3
    )
    assert contract_io.read_requests(out, config) == expected
    assert cli.main([*words, "--seed", "3", "--mean-gap-s", "4.5", "--out", str(out)]) == 0
    assert contract_io.read_requests(out, config) == generator.generate_requests(
        config, "lunch", GENERATED, 4.5, generator.DEFAULT_ENTRY_SHARE, 3
    )
    bad = [*words[:4], "--profile", "rush_hour", "--requests", "5", "--seed", "1", "--out", str(out)]
    assert cli.main(bad) == 1
    assert (own_out / cli.RUN_LOG_FILE).is_file()


@pytest.mark.slow
def test_tc_cli_8_compare_quick_writes_the_rows_in_the_sets_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """TC-CLI-8: `compare --quick` runs both methods on seed 1 of every row of the comparison set through
    the wire (the ladder's twin here), prints metrics.comparison_lines of its table, and writes
    comparison.json whose rows follow the comparison set's order: building, then profile."""
    monkeypatch.setenv("EX3_CC", NO_COMPILER)
    out = tmp_path / "compare"
    assert cli.main(["compare", "--quick", "--out", str(out)]) == 0
    printed = capsys.readouterr().out
    table = json.loads((out / metrics.COMPARISON_FILE).read_text(encoding="utf-8"))
    assert table["format"] == metrics.FORMAT and table["methods"] == [NEAREST, LEAST, PARKING]
    expected: list[tuple[str, str]] = []
    for item in scenario.load_comparison_set():
        assert item.traffic is not None
        if (item.building, item.traffic.profile) not in expected:
            expected.append((item.building, item.traffic.profile))
    assert [(row["building"], row["profile"]) for row in table["rows"]] == expected
    assert all(row["seeds"] == 1 for row in table["rows"])
    for line in metrics.comparison_lines(table):
        assert line in printed
    assert "the Python twin, because this PC has no C compiler" in printed


@pytest.mark.slow
def test_tc_cli_9_demo_writes_both_methods_for_every_scenario(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """TC-CLI-9: `demo --no-browser` (the ladder's twin): for every scenario of the demo set and both
    methods, the four files with explanations and the metrics block; run-info.json names the allocator,
    why, and every run; the console has one short table per scenario with both methods side by side.
    Then, after the tables and before the page, it says in one line that it compares both methods on the
    comparison set, runs the whole set (every seed) through the same allocator, prints the verdict and
    writes comparison.json, which the page's data block holds: Run Demo never shows an empty comparison."""
    monkeypatch.setenv("EX3_CC", NO_COMPILER)
    out = tmp_path / "demo"
    assert cli.main(["demo", "--no-browser", "--out", str(out)]) == 0
    printed = capsys.readouterr().out
    lines = printed.splitlines()
    chosen = scenario.load_comparison_set()
    said = f"Comparing the three methods on the {len(chosen)} scenarios of the comparison set, about "
    comparing = [index for index, line in enumerate(lines) if line.startswith(said)]
    assert len(comparing) == 1, printed
    last_table = max(index for index, line in enumerate(lines) if line.startswith("  left behind"))
    page_line = [index for index, line in enumerate(lines) if line.startswith("Page: ")]
    assert last_table < comparing[0] < page_line[0]
    table = json.loads((out / metrics.COMPARISON_FILE).read_text(encoding="utf-8"))
    assert table["methods"] == [NEAREST, LEAST, PARKING]
    assert sum(row["seeds"] for row in table["rows"]) == len(chosen)
    assert metrics.comparison_lines(table)[-1] in lines[comparing[0] + 1 :]
    assert page.read_data(out / cli.PAGE_FILE)["comparison"] == table
    info = json.loads((out / cli.RUN_INFO_FILE).read_text(encoding="utf-8"))
    assert info["command"] == "demo" and info["allocator"]["kind"] == "twin"
    assert info["allocator"]["why"] == "the Python twin, because this PC has no C compiler"
    assert info["allocator"]["why"] in printed
    runs: list[dict[str, str]] = []
    for name in cli.DEMO_SET:
        assert (REPO_ROOT / "scenarios" / f"{name}.scenario.json").is_file(), name
        found = [line for line in printed.splitlines() if line.startswith(f"{name}: ")]
        assert len(found) == 1, printed
        means: list[str] = []
        for method in (NEAREST, LEAST):
            folder = out / name / method
            runs.append({"scenario": name, "method": method, "folder": f"{name}/{method}"})
            data = saved(folder)
            assert data["method"] == method and data["allocator"]["kind"] == "twin"
            assert data["metrics"] == metrics.run_metrics(recording.Recording.load(folder))
            assert all(p["explain"] is not None for p in data["passengers"])
            means.append(f"{data['metrics']['mean_total_s']:.2f}")
        rows = [line.split() for line in printed.splitlines() if line.startswith("  mean total")]
        assert means in [row[-2:] for row in rows], (name, means)
    assert info["runs"] == runs
    assert not (out / cli.RUN_LOG_FILE).exists()
