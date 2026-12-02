"""End-to-end tests of milestone M1: the simulator, the link, and the allocator's real C code together.

The first tests run the engine through sim/link.py against the C stand-in, built here with every warning
as an error (EX3_SANITIZE=1 adds the sanitizers), and read the answers back from the files of the run.
The next ones give the engine an allocator that answers wrongly or not at all. The last ones start
`python -m sim ...` as its own process, exactly as the starter files do.

Run: python -m pytest tests/test_e2e.py            (-s also shows the round-trip times)
     EX3_SANITIZE=1 python -m pytest tests/test_e2e.py
"""

import json
import os
import platform
import random
import re
import shutil
import socket
import statistics
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import helpers
import pytest

from sim import contract_io, engine, link, metrics, page, recording, scenario
from sim.__main__ import DEMO_SET, PAGE_FILE, RUN_INFO_FILE, RUN_LOG_FILE, STREAMS_DIR, main
from sim.model import Request, SimConfig

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
NEAREST = "nearest_elevator"  # the method of M1
LEAST = "least_added_time"  # the best method (M2b)
EXAMPLE_REQUESTS = (  # a small fixed list on the example building; R1 is the contract's own example request
    Request("R1", 3.1, 0, 7),
    Request("R2", 9.85, 0, 12),
    Request("R3", 14.0, 5, -2),
    Request("R4", 20.5, 15, 0),
    Request("R5", 26.0, 0, 18),
    Request("R6", 31.0, -1, 3),
)
RUN_FILES = (recording.OUTPUT_FILE, recording.STOPS_FILE, recording.RETRIES_FILE, recording.RECORDING_FILE)
EXAMPLE_OUTPUT = (  # the contract's own example, CONTRACT.md section 12
    "request_id,time_s,src,dst,elevator_id,event,floor\n"
    "R1,3.10,0,7,E1,ASSIGN,0\n"
    "R1,5.10,0,7,E1,PICKUP,0\n"
    "R1,22.22,0,7,E1,DROPOFF,7\n"
)
EXAMPLE_DROPOFF_S = 22.2167  # the same drop-off before rounding, seconds (BUILD_SPEC 4.5)
R1 = Request("R1", 3.1, 0, 7)  # the contract's example request
R2 = Request("R2", 9.85, 0, 12)  # the second request of the two-request example (PLAN 6.7)
ROUND_TRIPS = 200  # request round trips in the speed check (PLAN M1)
WORST_ROUND_TRIP_S = 0.050  # the slowest of them must stay under this (proves TCP_NODELAY)
SPEED_ATTEMPTS = 3  # a busy test machine can stall once; the best of this many runs counts
SHORT_WAIT_S = 0.3  # the reply timeout in the test with a silent allocator, seconds
COMMAND_WAIT_S = 600.0  # the longest one `python -m sim` may take; a first C build can be slow
BAD_ID = "R\\1"  # a backslash: the allocator refuses this id (BUILD_SPEC 8.3 V7); the engine sends it
STORED_SESSIONS = {  # the stored sessions of the demo's proof, and the building each was recorded on
    "example": REPO_ROOT / "contract" / "example.config.json",
    "small_elevators": REPO_ROOT / "scenarios" / "tower_small_elevators.config.json",
    "ties_e1_alone": STREAMS_DIR / "e1_alone_std0.config.json",
}
MOST_STORED_LINES = 600  # the stored sessions stay small: the demo replays them all before it starts
SAME_RUN_REQUESTS = 30  # requests of the run that goes through the twin and through the stand-in
SAME_RUN_SEED = 5  # its seed
NO_COMPILER = "none"  # EX3_CC set to this: c_build finds no compiler (BUILD_SPEC 13, the demo ladder)
WRONG_REPLY = (
    '"\\",\\"riding\\":false"',
    '"\\",\\"riding\\":true"',
)  # a patch of protocol.c: one wrong value

# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def run_with_standin(
    mode: str,
    config: SimConfig,
    requests: list[Request],
    folder: Path,
    settings: engine.RunSettings | None = None,
) -> recording.Recording:
    """Runs one scenario through the real C stand-in and saves its files.

    mode: "tcp" or "stdio". config, requests: the scenario. folder: where the four files and the wire
    log go. settings: our own settings; None asks for Nearest elevator.
    Returns the recording. The stand-in must have ended by itself with exit code 0.
    """
    if settings is None:
        settings = engine.RunSettings(method=NEAREST)
    with link.launch_standin(mode) as standin:
        allocator = link.WireAllocator(standin.transport, wire_log=folder / link.SESSION_FILE)
        try:
            result = engine.run(config, requests, settings, allocator)
        finally:
            allocator.close()
        assert allocator.refused == []
    assert standin.exit_code == 0, f"the stand-in ended with exit code {standin.exit_code}"
    result.save(folder)
    return result


def scripted(answer: Callable[[dict[str, Any]], str | None]) -> link.WireAllocator:
    """Returns a real WireAllocator whose other end is a fake inside this process.

    answer: gets the body of each request and returns the elevator id, or None to stay silent.
    info, explain and predict get an error ("not supported"); every other message is acked.
    """

    def handle(line: str) -> str | None:
        """Returns the fake's reply to one line."""
        message = json.loads(line)
        if message["type"] in ("info", "explain", "predict"):
            return '{"type":"error","body":{"message":"not supported"}}'
        if message["type"] != "request":
            return '{"type":"ack","body":{}}'
        chosen = answer(message["body"])
        if chosen is None:
            return None
        body = contract_io.response_to_body(message["body"]["request_id"], chosen)
        return json.dumps({"type": "response", "body": body})

    return link.WireAllocator(link.CallableTransport(handle))


@pytest.fixture(autouse=True)
def own_out(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """Points EX3_OUT at a folder of this test, so that no command of these tests (in this process or
    started by sim_command) writes into the project's out/ when --out names no folder (D48)."""
    monkeypatch.setenv("EX3_OUT", str(tmp_path_factory.mktemp("ex3_out")))


def sim_command(arguments: list[str]) -> "subprocess.CompletedProcess[str]":
    """Runs `python -m sim` with arguments, from the project folder, and returns what it printed.
    EX3_OUT comes from the fixture own_out.

    arguments: the words after `python -m sim`.
    """
    environment = dict(os.environ)
    environment["PYTHONUTF8"] = "1"  # the starter files set it too
    return subprocess.run(
        [sys.executable, "-m", "sim", *arguments],
        cwd=REPO_ROOT,
        env=environment,
        capture_output=True,
        encoding="utf-8",
        timeout=COMMAND_WAIT_S,
        check=False,
    )


def write_scenario(folder: Path, requests: list[Request], boarding_std_s: float | None = 0.0) -> list[str]:
    """Writes the example building and a request list as files, and returns the arguments that name them.

    folder: where to write. requests: the rows of requests.csv. boarding_std_s: the std of every
    boarding time, seconds; None keeps the example's own values.
    """
    raw = helpers.example_raw()
    if boarding_std_s is not None:
        for item in raw["building"]["elevators"]:
            item["boarding_time_s"]["std"] = boarding_std_s
    config_path = folder / "building.config.json"
    config_path.write_text(json.dumps(raw), encoding="utf-8")
    requests_path = folder / "requests.csv"
    contract_io.write_requests(requests_path, requests)
    return ["--config", str(config_path), "--requests", str(requests_path)]


def assert_three_plain_lines(done: "subprocess.CompletedProcess[str]", folder: Path, words: str) -> None:
    """Checks the look of a failed command: exit code 1, three plain lines, the traceback only in the log.

    done: the finished command. folder: where its run-log.txt must be. words: what the first line names.
    """
    assert done.returncode == 1, done.stdout + done.stderr
    assert "Traceback" not in done.stdout + done.stderr
    lines = done.stdout.splitlines()
    assert len(lines) == 3 and done.stderr == "", done.stdout + done.stderr
    assert lines[0].startswith("What failed: ") and words in lines[0], lines[0]
    assert lines[1].startswith("What to do: ") and len(lines[1]) > len("What to do: "), lines[1]
    assert lines[2] == f"Details: {folder / RUN_LOG_FILE}", lines[2]
    log = (folder / RUN_LOG_FILE).read_text(encoding="utf-8")
    assert "Traceback (most recent call last)" in log and words in log


def table_row(printed: str, request_id: str) -> list[str]:
    """Returns the cells of one request's row in the printed result table.

    printed: everything the command printed. request_id: the request to find.
    """
    rows = [line.split() for line in printed.splitlines() if line.split()[:1] == [request_id]]
    assert len(rows) == 1, printed
    return rows[0]


# ---------------------------------------------------------------------------
# TESTS: through the real C stand-in
# ---------------------------------------------------------------------------


def test_tc_e2e_1_the_contract_example_comes_out_exactly(tmp_path: Path) -> None:
    """TC-E2E-1: R1 at 3.10 from floor 0 to 7: assign 3.10, pickup 5.10, drop-off 22.22 (exact 22.2167)."""
    result = run_with_standin("tcp", helpers.example_config(), [R1], tmp_path)
    assert (tmp_path / recording.OUTPUT_FILE).read_text(encoding="utf-8") == EXAMPLE_OUTPUT
    passenger = result.passengers[0]
    assert (passenger.t_req, passenger.pickup_s) == (3.1, 5.1)
    assert passenger.dropoff_s == pytest.approx(EXAMPLE_DROPOFF_S, abs=5e-5)
    assert result.allocator_info["build"] == "pc"  # the C code answered, not a fake
    assert result.allocator_info["method"] == NEAREST
    assert result.allocator_info["counters"]["contradictions"] == 0
    sent = [
        json.loads(row) for row in (tmp_path / link.SESSION_FILE).read_text(encoding="utf-8").splitlines()
    ]
    kinds = [json.loads(row["text"])["type"] for row in sent if row["direction"] == "sent"]
    assert kinds == ["config", "method", "state", "state", "request", "state", "state", "info"]


def test_tc_e2e_2_two_requests_with_nearest_elevator(tmp_path: Path) -> None:
    """TC-E2E-2: with Nearest elevator R2 (9.85, floor 0 to 12) rides E1: pickup 39.33, drop-off 62.70."""
    run_with_standin("tcp", helpers.example_config(), [R1, R2], tmp_path)
    rows = helpers.read_csv(tmp_path / recording.OUTPUT_FILE)
    of_r2 = [(row["elevator_id"], row["event"], row["time_s"]) for row in rows if row["request_id"] == "R2"]
    assert of_r2 == [("E1", "ASSIGN", "9.85"), ("E1", "PICKUP", "39.33"), ("E1", "DROPOFF", "62.70")]
    of_r1 = [(row["elevator_id"], row["event"], row["time_s"]) for row in rows if row["request_id"] == "R1"]
    assert of_r1 == [("E1", "ASSIGN", "3.10"), ("E1", "PICKUP", "5.10"), ("E1", "DROPOFF", "22.22")]


def test_tc_e2e_3_round_trips_over_local_tcp_are_fast() -> None:
    """TC-E2E-3: 200 request round trips through the link over local TCP: the worst is under 50 ms."""
    best: list[float] = []
    for _ in range(SPEED_ATTEMPTS):
        took: list[float] = []
        with link.launch_standin("tcp") as standin:
            allocator = link.WireAllocator(standin.transport)
            allocator.configure(helpers.example_config())
            for number in range(ROUND_TRIPS):
                request = Request(f"R{number}", float(number), 0, 7)
                started = time.perf_counter()
                answer = allocator.allocate(request)
                took.append(time.perf_counter() - started)
                assert answer == "E1"
        if len(best) == 0 or max(took) < max(best):
            best = took
        if max(best) < WORST_ROUND_TRIP_S:
            break
    worst_ms = max(best) * 1000.0
    median_ms = statistics.median(best) * 1000.0
    print(f"{ROUND_TRIPS} round trips over local TCP: worst {worst_ms:.3f} ms, median {median_ms:.3f} ms")
    assert len(best) == ROUND_TRIPS
    assert max(best) < WORST_ROUND_TRIP_S


@pytest.mark.parametrize("which", ["example", "random", "skipping"])
def test_tc_e2e_4_stdio_and_tcp_write_the_same_bytes(tmp_path: Path, which: str) -> None:
    """TC-E2E-4: the same run over --stdio and over TCP gives byte-identical files; the rules hold in them."""
    if which == "example":
        config = helpers.example_config(boarding_std_s=None)  # the example's own boarding std, 0.3 and 0.2
        requests = list(EXAMPLE_REQUESTS)
    else:
        config, requests = helpers.random_scenario(
            7 if which == "random" else 101,
            skip_floors=which == "skipping",
            n_requests=40,
            boarding_std_s=0.3,
        )
        assert helpers.has_skipping_elevator(config) == (which == "skipping")
    for mode in link.MODES:
        run_with_standin(mode, config, requests, tmp_path / mode)
    for name in (*RUN_FILES, link.SESSION_FILE):
        over_tcp = (tmp_path / "tcp" / name).read_bytes()
        assert over_tcp == (tmp_path / "stdio" / name).read_bytes(), name
        assert len(over_tcp) > 0
    facts = helpers.check_run_files(tmp_path / "tcp", config, requests)  # PLAN M1 rows and check P4
    assert facts.dropoffs == len(requests) and facts.stops >= len(requests)


def test_tc_e2e_5_the_real_allocator_keeps_off_an_elevator_out_of_service(tmp_path: Path) -> None:
    """TC-E2E-5: with E2 out of service the stand-in gives a request near E2 to E1 (the `service` message)."""
    near_e2 = Request("R1", 3.1, 12, 0)  # E2 stands at floor 10, E1 at floor 0
    result = run_with_standin("tcp", helpers.example_config(), [near_e2], tmp_path / "all")
    assert result.passengers[0].elevator == "E2"
    settings = engine.RunSettings(method=NEAREST, out_of_service=("E2",))
    result = run_with_standin("tcp", helpers.example_config(), [near_e2], tmp_path / "out", settings)
    assert result.passengers[0].elevator == "E1"
    rows = helpers.read_csv(tmp_path / "out" / recording.OUTPUT_FILE)
    assert len(rows) == 3 and all(row["elevator_id"] == "E1" for row in rows)


# ---------------------------------------------------------------------------
# TESTS: an allocator that answers wrongly, or not at all
# ---------------------------------------------------------------------------


def test_tc_e2e_6_a_wrong_elevator_is_caught() -> None:
    """TC-E2E-6: an answer that names no elevator, or one that does not stop at the floor, ends the run."""
    config = helpers.example_config()
    with pytest.raises(engine.RunError, match='request "R1" with "E9", but there is no such elevator'):
        engine.run(config, [R1], engine.RunSettings(), scripted(lambda body: "E9"))
    from_floor_3 = Request("R1", 3.1, 3, 0)  # E2 does not stop at floor 3
    with pytest.raises(engine.RunError, match='"E2", but that elevator does not stop at floor 3'):
        engine.run(config, [from_floor_3], engine.RunSettings(), scripted(lambda body: "E2"))
    result = engine.run(
        config, [R1], engine.RunSettings(), scripted(lambda body: "E1")
    )  # the fake can be right
    assert result.passengers[0].elevator == "E1"


def test_tc_e2e_7_an_elevator_out_of_service_is_caught() -> None:
    """TC-E2E-7: an answer that names an elevator the scenario took out of service ends the run."""
    settings = engine.RunSettings(out_of_service=("E2",))
    request = Request("R1", 3.1, 12, 0)
    with pytest.raises(engine.RunError, match='"E2", but that elevator is out of service'):
        engine.run(helpers.example_config(), [request], settings, scripted(lambda body: "E2"))


def test_tc_e2e_8_an_allocator_that_never_answers_ends_the_run(tmp_path: Path) -> None:
    """TC-E2E-8: silence ends the run with a clear message, in time, and the files so far are kept."""
    deaf_to_r2 = scripted(lambda body: None if body["request_id"] == "R2" else "E1")
    with pytest.raises(engine.RunError, match='request "R2" at 9.85 s: no answer within 5 s') as caught:
        engine.run(helpers.example_config(), [R1, R2], engine.RunSettings(), deaf_to_r2)
    assert caught.value.recording is not None
    caught.value.recording.save(tmp_path)
    rows = helpers.read_csv(tmp_path / recording.OUTPUT_FILE)
    assert [(row["request_id"], row["event"]) for row in rows] == [("R1", "ASSIGN"), ("R1", "PICKUP")]

    listener = socket.socket(
        socket.AF_INET, socket.SOCK_STREAM
    )  # a real peer that takes the line and says nothing
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    release = threading.Event()

    def hold() -> None:
        """Takes the one client and keeps the connection open, silent, until the test is over."""
        client, _ = listener.accept()
        release.wait(30.0)
        client.close()

    thread = threading.Thread(target=hold, daemon=True)
    thread.start()
    transport = link.TcpTransport("127.0.0.1", listener.getsockname()[1])
    silent = link.WireAllocator(transport, timeout_s=SHORT_WAIT_S)
    started = time.monotonic()
    try:
        with pytest.raises(engine.RunError, match="failed on the config: no answer within 0.3 s"):
            engine.run(helpers.example_config(), [R1], engine.RunSettings(), silent)
        assert SHORT_WAIT_S - 0.05 <= time.monotonic() - started < link.WAIT_FOR_ANSWER_S
    finally:
        silent.close()
        release.set()
        thread.join(timeout=10.0)
        listener.close()


# ---------------------------------------------------------------------------
# TESTS: the command line, as its own process
# ---------------------------------------------------------------------------


def demo_scenario(name: str) -> scenario.Scenario:
    """Returns one scenario of the demo set, loaded from scenarios/. name: its name."""
    return scenario.load_scenario(REPO_ROOT / "scenarios" / f"{name}{scenario.SCENARIO_SUFFIX}")


def test_tc_e2e_9_demo_command_runs_and_names_its_allocator(tmp_path: Path) -> None:
    """TC-E2E-9: `python -m sim demo --no-browser` with the C stand-in: exit code 0; for every scenario of
    the demo set and both methods the four files, which pass the rules of the output files (PLAN M1, P4);
    run-info.json names the allocator, why, and all the runs; one table per scenario on the console; the
    comparison of the whole comparison set, through the same stand-in, in comparison.json and the page."""
    done = sim_command(["demo", "--no-browser", "--out", str(tmp_path)])
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Traceback" not in done.stdout + done.stderr
    info = json.loads((tmp_path / RUN_INFO_FILE).read_text(encoding="utf-8"))
    runs: list[dict[str, str]] = []
    for name in DEMO_SET:
        loaded = demo_scenario(name)
        assert sum(line.startswith(f"{name}: ") for line in done.stdout.splitlines()) == 1, done.stdout
        for method in (NEAREST, LEAST):
            folder = tmp_path / name / method
            runs.append({"scenario": name, "method": method, "folder": f"{name}/{method}"})
            facts = helpers.check_run_files(
                folder, loaded.config, loaded.requests, loaded.passenger_weight_kg
            )
            assert facts.requests >= len(loaded.requests)
            saved = json.loads((folder / recording.RECORDING_FILE).read_text(encoding="utf-8"))
            assert saved["allocator"]["kind"] == "c_standin"
            assert saved["allocator"]["why"] == info["allocator"]["why"]
            assert saved["scenario"]["name"] == name and saved["method"] == method
            assert saved["metrics"]["passengers"] == len(loaded.requests)
            assert all(p["explain"]["chosen"] == p["elevator"] for p in saved["passengers"])
    assert info["runs"] == runs
    assert info["command"] == "demo"
    assert info["python"]["version"] == platform.python_version()
    assert info["allocator"]["kind"] == "c_standin"
    assert info["allocator"]["info"]["build"] == "pc"
    assert info["compiler"] in info["allocator"]["why"] and info["compiler"] != ""
    assert (
        info["allocator"]["why"].startswith("the C code, built ")
        and "stored answers equal" in info["allocator"]["why"]
    )
    assert info["allocator"]["why"] in done.stdout  # the console says it too
    assert info["build_s"] >= 0.0 and info["seconds"] > 0.0
    assert not (tmp_path / RUN_LOG_FILE).exists()
    table = json.loads((tmp_path / metrics.COMPARISON_FILE).read_text(encoding="utf-8"))
    assert sum(row["seeds"] for row in table["rows"]) == len(scenario.load_comparison_set())
    assert page.read_data(tmp_path / PAGE_FILE)["comparison"] == table


def test_tc_e2e_10_run_command_gives_the_contract_example(tmp_path: Path) -> None:
    """TC-E2E-10: `python -m sim run` with files and the stand-in: exit code 0, the example's output.csv."""
    out = tmp_path / "out"
    scenario = write_scenario(tmp_path, [R1])
    done = sim_command(["run", *scenario, "--method", NEAREST, "--allocator", "standin", "--out", str(out)])
    assert done.returncode == 0, done.stdout + done.stderr
    assert (out / recording.OUTPUT_FILE).read_text(encoding="utf-8") == EXAMPLE_OUTPUT
    assert table_row(done.stdout, "R1") == ["R1", "E1", "5.10", "22.22", "19.12"]
    for name in RUN_FILES:
        assert (out / name).exists(), name
    assert not (out / link.SESSION_FILE).exists()  # the wire log is written only when asked for
    info = json.loads((out / RUN_INFO_FILE).read_text(encoding="utf-8"))
    assert (info["command"], info["allocator"]["kind"]) == ("run", "c_standin")
    assert info["allocator"]["info"]["method"] == NEAREST

    logged = tmp_path / "logged"
    done = sim_command(["run", *scenario, "--allocator", "standin", "--out", str(logged), "--wire-log"])
    assert done.returncode == 0, done.stdout + done.stderr  # --method may be left out: Nearest elevator
    rows = [json.loads(row) for row in (logged / link.SESSION_FILE).read_text(encoding="utf-8").splitlines()]
    assert rows[0]["direction"] == "sent" and json.loads(rows[0]["text"])["type"] == "config"
    assert rows[1] == {"direction": "received", "text": '{"type":"ack","body":{}}'}
    assert (logged / recording.OUTPUT_FILE).read_bytes() == (out / recording.OUTPUT_FILE).read_bytes()


def test_tc_e2e_11_run_command_talks_to_an_allocator_at_a_tcp_address(tmp_path: Path) -> None:
    """TC-E2E-11: `--allocator tcp://HOST:PORT` reaches a stand-in that somebody else started."""
    binary = link.build_standin().output
    server = subprocess.Popen([str(binary), "--port", "0"], stdout=subprocess.PIPE)
    try:
        assert server.stdout is not None
        first_line = server.stdout.readline().split()
        assert first_line[:1] == [b"PORT"], first_line
        address = f"tcp://127.0.0.1:{int(first_line[1])}"
        out = tmp_path / "out"
        done = sim_command(
            ["run", *write_scenario(tmp_path, [R1, R2]), "--allocator", address, "--out", str(out)]
        )
        assert done.returncode == 0, done.stdout + done.stderr
        assert table_row(done.stdout, "R2") == ["R2", "E1", "39.33", "62.70", "52.85"]
        info = json.loads((out / RUN_INFO_FILE).read_text(encoding="utf-8"))
        assert info["allocator"]["kind"] == "tcp" and "127.0.0.1" in info["allocator"]["why"]
        assert info["compiler"] is None and info["build_s"] is None
        assert server.wait(timeout=link.WAIT_FOR_ANSWER_S) == 0  # the command closed its connection
    finally:
        if server.poll() is None:
            server.kill()
            server.wait()
        if server.stdout is not None:
            server.stdout.close()


def test_tc_e2e_12_a_failed_command_prints_three_plain_lines(tmp_path: Path) -> None:
    """TC-E2E-12: any failure: exit code 1, three plain lines, and the traceback only in run-log.txt."""
    scenario = write_scenario(tmp_path, [R1])
    unused = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    unused.bind(("127.0.0.1", 0))
    nobody = f"tcp://127.0.0.1:{unused.getsockname()[1]}"
    unused.close()  # nobody listens there now
    broken_rows = tmp_path / "broken.csv"
    broken_rows.write_text("request_id,time_s,src,dst\nR1,soon,0,7\n", encoding="utf-8")
    missing = ["--config", str(tmp_path / "no_such.config.json"), "--requests", scenario[3]]
    cases: list[tuple[str, list[str], str]] = [
        ("missing", ["run", *missing, "--allocator", "standin"], "no_such.config.json"),
        ("rows", ["run", *scenario[:2], "--requests", str(broken_rows), "--allocator", "standin"], "line 2"),
        ("method", ["run", *scenario, "--allocator", "standin", "--method", "fastest_guess"], "method"),
        ("nobody", ["run", *scenario, "--allocator", nobody], "no allocator answers at 127.0.0.1"),
        ("pigeon", ["run", *scenario, "--allocator", "pigeon"], '"pigeon"'),
    ]
    for name, arguments, words in cases:
        out = tmp_path / name
        done = sim_command([*arguments, "--out", str(out)])
        assert_three_plain_lines(done, out, words)
        assert not (out / RUN_INFO_FILE).exists(), name


def test_tc_e2e_13_wrong_words_on_the_command_line_fail_plainly(tmp_path: Path) -> None:
    """TC-E2E-13: a missing argument or an unknown command: three plain lines too, never a traceback.
    With EX3_OUT set, the details go to that folder: a test run never overwrites out/run-log.txt, the
    file the starters tell Maor to send after a real failure."""
    real_log = REPO_ROOT / "out" / "run-log.txt"
    before = real_log.read_bytes() if real_log.exists() else None
    for arguments, words in ((["run", "--allocator", "standin"], "--config"), (["fly"], "fly"), ([], "demo")):
        folder = tmp_path / f"case_{len(arguments)}"
        arguments = [*arguments, "--out", str(folder)] if arguments[:1] == ["run"] else arguments
        done = sim_command_with(arguments, {"EX3_OUT": str(folder)})
        assert done.returncode == 1, done.stdout + done.stderr
        assert "Traceback" not in done.stdout + done.stderr
        lines = done.stdout.splitlines()
        assert len(lines) == 3 and words in lines[0], done.stdout
        assert lines[1].startswith("What to do: ") and lines[2].startswith("Details: ")
        assert lines[2] == f"Details: {folder / 'run-log.txt'}"
        assert (folder / "run-log.txt").is_file()
    after = real_log.read_bytes() if real_log.exists() else None
    assert after == before


def test_tc_e2e_14_a_run_that_stops_keeps_its_files(tmp_path: Path) -> None:
    """TC-E2E-14: the allocator refuses the second request (a backslash in its id): the files so far stay."""
    out = tmp_path / "out"
    scenario = write_scenario(tmp_path, [R1, Request(BAD_ID, 9.85, 0, 12)])
    done = sim_command(["run", *scenario, "--allocator", "standin", "--out", str(out), "--wire-log"])
    assert_three_plain_lines(done, out, f'request "{BAD_ID}" at 9.85 s')
    rows = helpers.read_csv(out / recording.OUTPUT_FILE)
    assert [(row["request_id"], row["event"]) for row in rows] == [("R1", "ASSIGN"), ("R1", "PICKUP")]
    for name in (*RUN_FILES, link.SESSION_FILE):
        assert (out / name).exists(), name
    last = (out / link.SESSION_FILE).read_text(encoding="utf-8").splitlines()[-1]
    assert json.loads(json.loads(last)["text"])["type"] == "error"
    assert re.search(r"stopped|refused|error", done.stdout.splitlines()[0])


# ---------------------------------------------------------------------------
# HELPERS: milestone M2a, the twin and the demo ladder
# ---------------------------------------------------------------------------


def sim_command_with(arguments: list[str], extra: dict[str, str]) -> "subprocess.CompletedProcess[str]":
    """Runs `python -m sim` like sim_command, with some environment settings added.

    arguments: the words after `python -m sim`. extra: the settings, for example {"EX3_CC": "none"}.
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


def stored_session_files() -> list[Path]:
    """Returns the stored sessions of the demo's proof, sorted by name."""
    return sorted(STREAMS_DIR.glob("*.jsonl"))


def record_with_twin(name: str, log: Path) -> None:
    """Records one stored session again: its building and requests through the twin, with a forecast after
    every answer, exactly as the README of tests/vectors/streams says (there with `python -m sim run`).

    name: the session's name. log: the wire log to write.
    """
    from allocator.twin.protocol import TwinAllocator  # a test fixture may hold the twin; the simulator never

    config = contract_io.load_config(STORED_SESSIONS[name])
    requests = contract_io.read_requests(STREAMS_DIR / f"{name}.requests.csv", config)
    twin = TwinAllocator()
    allocator = link.WireAllocator(link.CallableTransport(twin.handle_line), wire_log=log)
    try:
        engine.run(config, requests, engine.RunSettings(method=NEAREST, ask_predict=True), allocator)
    finally:
        allocator.close()


def seeded_requests(seed: int, count: int) -> list[Request]:
    """Returns a seeded request list for the example building: half from floor 0, times 0.5 to 6 s apart.

    seed: the seed. count: how many requests.
    """
    rng = random.Random(seed)
    requests: list[Request] = []
    ticks = 0
    for index in range(count):
        ticks += rng.randint(50, 600)
        src = 0 if rng.random() < 0.5 else rng.randint(-2, 20)
        dst = rng.choice([floor for floor in range(-2, 21) if floor != src])
        requests.append(Request(f"R{index + 1}", ticks / 100, src, dst))
    return requests


# ---------------------------------------------------------------------------
# TESTS: milestone M2a, the twin and the demo ladder
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_tc_e2e_15_demo_without_a_compiler_is_answered_by_the_twin(tmp_path: Path) -> None:
    """TC-E2E-15: with no C compiler (EX3_CC=none) `python -m sim demo --no-browser` still exits 0; the twin
    answered as its own process, and run-info.json and the console say so in one plain sentence."""
    done = sim_command_with(["demo", "--no-browser", "--out", str(tmp_path)], {"EX3_CC": NO_COMPILER})
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Traceback" not in done.stdout + done.stderr
    info = json.loads((tmp_path / RUN_INFO_FILE).read_text(encoding="utf-8"))
    assert info["allocator"]["kind"] == "twin"
    assert info["allocator"]["why"] == "the Python twin, because this PC has no C compiler"
    assert info["allocator"]["info"]["build"] == "twin"
    assert info["compiler"] is None and info["build_s"] is None
    assert info["allocator"]["why"] in done.stdout
    loaded = demo_scenario(DEMO_SET[0])
    for method in (NEAREST, LEAST):
        folder = tmp_path / DEMO_SET[0] / method
        facts = helpers.check_run_files(folder, loaded.config, loaded.requests)
        assert facts.dropoffs == len(loaded.requests)
        saved = json.loads((folder / recording.RECORDING_FILE).read_text(encoding="utf-8"))
        assert saved["allocator"]["kind"] == "twin" and saved["allocator"]["why"] == info["allocator"]["why"]


def test_tc_e2e_16_a_stand_in_with_one_wrong_reply_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """TC-E2E-16: a stand-in built here from a patched copy of the core (every trip of `predict` says
    "riding": true) builds and starts, but fails the proof on the stored sessions: the twin answers,
    and run-info.json names the session and the line."""
    core = tmp_path / "core"
    shutil.copytree(link.CORE_DIR, core)
    text = (core / "protocol.c").read_text(encoding="utf-8")
    assert text.count(WRONG_REPLY[0]) == 1
    (core / "protocol.c").write_text(text.replace(WRONG_REPLY[0], WRONG_REPLY[1]), encoding="utf-8")
    monkeypatch.setattr(link, "CORE_DIR", core)
    out = tmp_path / "out"
    assert main(["demo", "--no-browser", "--out", str(out)]) == 0
    printed = capsys.readouterr().out
    info = json.loads((out / RUN_INFO_FILE).read_text(encoding="utf-8"))
    why = info["allocator"]["why"]
    assert info["allocator"]["kind"] == "twin", why
    assert why.startswith("the Python twin, because the C code built on this PC gave a different answer"), why
    assert re.search(r"on line \d+ of the stored session \w+", why), why
    assert why in printed
    assert info["compiler"] is not None  # it was built; it just did not prove itself
    detail = info["ladder"]
    assert "riding" in detail and detail.startswith("the C code: line "), detail


def test_tc_e2e_17_the_twin_and_the_stand_in_write_the_same_files(tmp_path: Path) -> None:
    """TC-E2E-17: one scenario (boarding std as in the example, 30 seeded requests) through `run
    --allocator twin` and `run --allocator standin`: output.csv, stops.csv and retries.csv are byte
    for byte the same, and recording.json differs only in which allocator answered."""
    scenario = write_scenario(
        tmp_path, seeded_requests(SAME_RUN_SEED, SAME_RUN_REQUESTS), boarding_std_s=None
    )
    folders: dict[str, Path] = {}
    for which in ("twin", "standin"):
        folders[which] = tmp_path / which
        done = sim_command(["run", *scenario, "--allocator", which, "--out", str(folders[which])])
        assert done.returncode == 0, done.stdout + done.stderr
    info = json.loads((folders["twin"] / RUN_INFO_FILE).read_text(encoding="utf-8"))
    assert info["allocator"]["kind"] == "twin" and info["allocator"]["info"]["build"] == "twin"
    assert info["allocator"]["why"] == "the Python twin, as asked on the command line"
    for name in (recording.OUTPUT_FILE, recording.STOPS_FILE, recording.RETRIES_FILE):
        assert (folders["twin"] / name).read_bytes() == (folders["standin"] / name).read_bytes(), name
    saved = [
        json.loads((folders[which] / recording.RECORDING_FILE).read_text(encoding="utf-8"))
        for which in folders
    ]
    assert saved[0]["allocator"]["kind"] == "twin" and saved[1]["allocator"]["kind"] == "c_standin"
    for item in saved:
        del item["allocator"]
    assert saved[0] == saved[1]
    rows = helpers.read_csv(folders["twin"] / recording.OUTPUT_FILE)
    assert (
        len({row["elevator_id"] for row in rows}) == 2
    )  # both elevators worked: the answers were not trivial


@pytest.mark.parametrize("which", ["twin", "standin"])
def test_tc_e2e_18_replay_passes_on_the_stored_sessions(which: str) -> None:
    """TC-E2E-18: `python -m sim replay --session FILE --allocator twin|standin` gives every stored reply
    of every stored session: exit code 0 and one verdict line."""
    for path in stored_session_files():
        done = sim_command(["replay", "--session", str(path), "--allocator", which])
        assert done.returncode == 0, done.stdout + done.stderr
        lines = done.stdout.splitlines()
        assert len(lines) == 1 and done.stderr == "", done.stdout + done.stderr
        pairs = link.read_session(path)
        assert lines[0].startswith(f"Replay of {path.name}: all {len(pairs)} replies equal"), lines[0]


def test_tc_e2e_19_replay_fails_on_one_changed_number(tmp_path: Path) -> None:
    """TC-E2E-19: a stored session with one number changed in one reply: exit code 1, a verdict line that
    names the line, and the first difference; also through a twin that somebody else started (tcp://)."""
    source = STREAMS_DIR / "example.jsonl"
    rows = source.read_text(encoding="utf-8").splitlines()
    target = next(index for index, row in enumerate(rows) if '\\"pickup_s\\":' in row and index % 2 == 1)
    found = re.search(r'\\"pickup_s\\":([0-9.]+)', rows[target])
    assert found is not None
    rows[target] = rows[target].replace(found.group(0), found.group(0) + "1", 1)
    changed = tmp_path / "changed.jsonl"
    changed.write_text("\n".join(rows) + "\n", encoding="utf-8")
    line = target // 2 + 1
    server = subprocess.Popen([*link.TWIN_COMMAND, "--port", "0"], cwd=REPO_ROOT, stdout=subprocess.PIPE)
    try:
        assert server.stdout is not None
        first_line = server.stdout.readline().split()
        assert first_line[:1] == [b"PORT"], first_line
        address = f"tcp://127.0.0.1:{int(first_line[1])}"
        for allocator in ("twin", address):
            done = sim_command(["replay", "--session", str(changed), "--allocator", allocator])
            assert done.returncode == 1, done.stdout + done.stderr
            assert "Traceback" not in done.stdout + done.stderr
            lines = done.stdout.splitlines()
            assert len(lines) == 2, done.stdout
            assert lines[0] == f"Replay of changed.jsonl: line {line} of {len(rows) // 2} differs", lines[0]
            assert lines[1].startswith("First difference: ") and "pickup_s" in lines[1], lines[1]
            assert "bits" in lines[1], lines[1]
        assert server.wait(timeout=link.WAIT_FOR_ANSWER_S) == 0  # the command closed its connection
    finally:
        if server.poll() is None:
            server.kill()
            server.wait()
        if server.stdout is not None:
            server.stdout.close()


def test_tc_e2e_20_the_stored_sessions_are_what_the_twin_records_and_c_answers(tmp_path: Path) -> None:
    """TC-E2E-20: each stored session of tests/vectors/streams is byte for byte what the twin records today
    from its inputs (README there), holds `predict` lines, and the C stand-in gives every stored reply."""
    files = stored_session_files()
    assert [path.stem for path in files] == sorted(STORED_SESSIONS)
    total = 0
    for path in files:
        log = tmp_path / path.name
        record_with_twin(path.stem, log)
        assert log.read_bytes() == path.read_bytes(), f"{path.name} is not what the twin records today"
        pairs = link.read_session(path)
        total += len(pairs)
        kinds = [json.loads(sent)["type"] for sent, _ in pairs]
        assert kinds.count("predict") >= kinds.count("request") > 0, path.name
        with link.launch_standin(link.STDIO) as standin:
            result = link.replay_session(standin.transport, pairs)
        assert result.line is None, f"{path.name} line {result.line}: {result.difference}; C {result.got!r}"
    assert total <= MOST_STORED_LINES
    small = [json.loads(sent) for sent, _ in link.read_session(STREAMS_DIR / "small_elevators.jsonl")]
    assert any("~" in item["body"].get("request_id", "") for item in small)  # somebody was left behind


def test_tc_e2e_21_a_failing_command_of_these_tests_never_writes_into_the_projects_out() -> None:
    """TC-E2E-21: every `python -m sim` these tests start (sim_command) has EX3_OUT pointed outside the
    project's out/ (D48), so a command that fails writes its run-log.txt there, never over the
    out/run-log.txt that the starters tell Maor to send."""
    done = sim_command(["fly"])
    assert done.returncode == 1, done.stdout + done.stderr
    details = done.stdout.splitlines()[-1]
    assert details.startswith("Details: "), done.stdout
    written = Path(details.removeprefix("Details: ")).resolve()
    assert written.is_file(), written
    assert (REPO_ROOT / "out").resolve() not in written.parents, written
