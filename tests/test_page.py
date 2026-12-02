"""Tests of the race page (milestone M3): sim/page.py makes one self-contained file from web/ and the runs.

Three kinds of checks:
- Python only: the page is one file that loads nothing from outside, its data block holds exactly the
  recordings it was given (also a title with "</script>" in it), the simulator imports nothing from web/,
  and making the page does not change what a run writes.
- Node (skipped when `node` is not installed): web/app.js loaded without a browser gives the same elevator
  positions as sim/motion.py, and the same passenger states and live numbers as a slow Python computation.
- A headless browser (skipped when Node cannot load `playwright`; marked slow): the page opens from a file
  with no console error and no request, and its controls work; it plays a 20-floor, 6-elevator race at x10
  for 10 seconds, and the frame times are printed; the decision list shows the elevator of output.csv for
  every request; "Why this elevator?", the comparison and the tour show what the data says; both languages
  read right; nothing overlaps at 1280x720 and 390x844. The two stills of docs/looks/ are made the same way.
- The command line: `page [--publish]` and the page at the end of `demo`, with EX3_OUT in a test folder.

The stored recordings in tests/vectors/recordings/: web_tower6 and web_small4 come from the engine with the
scripted allocators of tests/helpers.py, under the names of the two methods (FirstFit stands in for Nearest
elevator, Seeded for Least added time); check_7_floors is a real race of the demo set (both methods through
the Python twin, with `explain`) and comparison.json a real comparison table (python -m sim compare).
Make them again: python tests/test_page.py --remake

Run: python -m pytest tests/test_page.py          (./run_tests.sh --quick leaves the browser tests out)
"""

import ast
import json
import math
import random
import re
import shutil
import subprocess
import sys
import tempfile
import webbrowser
from pathlib import Path
from typing import Any

import pytest

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))  # lets "python tests/test_page.py --remake" import helpers
if str(TESTS_DIR.parent) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR.parent))

import helpers  # noqa: E402

from sim import __main__ as cli  # noqa: E402
from sim import contract_io, engine, metrics, page  # noqa: E402
from sim.model import Request, SimConfig  # noqa: E402
from sim.recording import Recording  # noqa: E402

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = TESTS_DIR.parent
STORED_DIR = TESTS_DIR / "vectors" / "recordings"  # the stored recordings of these tests
NODE_DIR = TESTS_DIR / "web"  # the Node scripts that load web/app.js
NEAREST = "nearest_elevator"
LEAST = "least_added_time"
METHODS = (NEAREST, LEAST)  # the two panels of the race, in their order
TOWER = "web_tower6"  # stored: 20 floors (two below the lobby), 6 elevators, one skips floors, one out
SMALL = "web_small4"  # stored: 4 floors, 2 elevators (the smallest building the page must draw)
EXPLAIN = "check_7_floors"  # stored: a real race of the demo set, both methods through the twin, with explain
COMPARISON = STORED_DIR / "comparison.json"  # stored: a real comparison table (python -m sim compare)
HEBREW = re.compile(r"[\u0590-\u05FF]")  # a Hebrew letter or mark
JPEG_SIZE = (2880, 1800)  # pixels of a still: 1440x900 at device scale factor 2
TOUR: list[dict[str, Any]] = [  # a three-step tour for the tests; the real one is written for the video
    {"at_s": 0.0, "scenario": EXPLAIN, "speed": 100, "caption": {"he": "צעד ראשון", "en": "Step one"}},
    {"at_s": 0.6, "time_s": 40.0, "select": "R3", "caption": {"he": "צעד שני", "en": "Step two"}},
    {"at_s": 1.2, "play": False, "caption": {"he": "צעד שלישי", "en": "Step three"}},
]
NODE_WAIT_S = 120.0  # the longest one Node script may take, in seconds
BROWSER_WAIT_S = 300.0  # the longest the browser checks may take, in seconds
POSITION_TOLERANCE = 0.001  # floors: the page's position against sim/motion.py (PLAN M3)
NUMBER_TOLERANCE = 1e-9  # seconds: the page's live numbers against the slow computation
EVEN_SAMPLES = 50  # sample times spread evenly over a run, per elevator
MOVE_SAMPLES = 50  # sample times inside the elevator's flights, per elevator
STATE_SAMPLES = 20  # sample times of the passenger states and the live numbers
TOO_EARLY = 5  # the leader is named only when both runs have this many passengers arrived
PERF_REQUESTS = 300  # passengers of each panel in the frame-time check
BIG_REQUESTS = 120  # passengers of each panel of the 30-floor building
OUTSIDE = re.compile(  # a reference to anything that is not inside the page itself
    r"""(?<![\w.-])(?:src|href|action|poster|data)\s*=\s*["']?(?!data:|#|["'])"""  # an HTML attribute
    r"""|url\(\s*["']?(?!data:|#|["'])|\.src\s*=|https?:|\bfetch\s*\(|XMLHttpRequest|@import"""
    r"""|\bimport\s*\(|new\s+Worker|<(?:link|iframe|img|object|embed)\b""",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# HELPERS: the stored recordings
# ---------------------------------------------------------------------------


def _elevator(eid: str, floors: object, start: int, persons: int, weight: float) -> dict[str, Any]:
    """Returns one elevator of a class config. eid: its id. floors: a range object or a list.
    start: its first floor. persons, weight: its limits (kilograms)."""
    return {
        "id": eid,
        "floors": floors,
        "initial_floor": start,
        "max_weight_kg": weight,
        "max_persons": persons,
        "door_open_s": 2.0,
        "door_close_s": 2.5,
        "max_speed_floors_per_s": 1.0,
        "acceleration_floors_per_s2": 0.5,
        "boarding_time_s": {"mean": 1.2, "std": 0.3, "min": 0.3},
    }


def _requests(seed: int, floors: list[int], count: int, gap_s: float, lobby: int) -> list[Request]:
    """Returns a seeded request list: about half from the lobby, times in whole hundredths, none equal.

    seed: the seed. floors: every floor of the building. count: how many. gap_s: mean gap, seconds.
    lobby: the lobby floor.
    """
    rng = random.Random(seed)
    made: list[Request] = []
    ticks = 0
    for index in range(count):
        ticks += max(1, int(rng.expovariate(1.0 / gap_s) * 100))
        src = lobby
        if rng.random() >= 0.5:
            src = rng.choice(floors)
        dst = rng.choice([floor for floor in floors if floor != src])
        made.append(Request(f"R{index + 1}", ticks / 100.0, src, dst))
    return made


def tower_building(low: int, high: int, name: str) -> SimConfig:
    """Returns a building with 6 elevators: E2 small (people are left behind), E5 an express that stops
    only at the lobby and the top half, E6 for the out-of-service list. low, high: its floors. name: its name.
    """
    every = {"min": low, "max": high}
    express = [0] + list(range((high + 1) // 2, high + 1))
    elevators = [
        _elevator("E1", every, 0, 13, 1000.0),
        _elevator("E2", every, 5, 4, 320.0),
        _elevator("E3", every, high // 2, 8, 630.0),
        _elevator("E4", every, high, 13, 1000.0),
        _elevator("E5", express, express[1], 13, 1000.0),
        _elevator("E6", every, 0, 13, 1000.0),
    ]
    raw = {
        "seed": 7,
        "building": {
            "name": name,
            "floors": every,
            "metadata": {"building_type": "office", "lobby_floor": 0},
            "elevators": elevators,
        },
    }
    return contract_io.parse_config(raw)


def small_building() -> SimConfig:
    """Returns the smallest building the page draws: 4 floors, 2 elevators for 6 persons."""
    every = {"min": 0, "max": 3}
    raw = {
        "seed": 3,
        "building": {
            "name": "Four floors",
            "floors": every,
            "elevators": [_elevator("E1", every, 0, 6, 480.0), _elevator("E2", every, 3, 6, 480.0)],
        },
    }
    return contract_io.parse_config(raw)


def race(
    name: str, title: dict[str, str], config: SimConfig, requests: list[Request], out: tuple[str, ...]
) -> list[dict[str, Any]]:
    """Returns the two recordings (recording.json content) of one scripted race.

    name, title: the scenario's name and titles. config, requests: the scenario. out: out of service.
    FirstFit answers as "nearest_elevator", Seeded as "least_added_time": stand-ins with no rule of the
    world, so that the page has two different runs of the same requests.
    """
    made: list[dict[str, Any]] = []
    for method in METHODS:
        allocator: helpers.ScriptedAllocator = helpers.FirstFit()
        if method == LEAST:
            allocator = helpers.Seeded(5)
        settings = engine.RunSettings(
            method=method, scenario_name=name, scenario_title=dict(title), out_of_service=out
        )
        run = engine.run(config, requests, settings, allocator)
        run.allocator_kind = "scripted"
        run.allocator_why = "a scripted allocator of the tests"
        made.append(run.to_json())
    return made


def stored_races() -> list[dict[str, Any]]:
    """Returns the recordings of the two stored races, made afresh with the engine."""
    tower = tower_building(-2, 17, "Twenty floors, six elevators")
    tower_requests = _requests(11, list(range(-2, 18)), 48, 3.0, 0)
    small_requests = _requests(12, [0, 1, 2, 3], 10, 4.0, 0)
    tower_title = {"he": "מגדל של 20 קומות ושש מעליות", "en": "A 20-floor tower with six elevators"}
    small_title = {"he": "ארבע קומות ושתי מעליות", "en": "Four floors, two elevators"}
    made = race(TOWER, tower_title, tower, tower_requests, ("E6",))
    made += race(SMALL, small_title, small_building(), small_requests, ())
    return made


def remake_stored() -> None:
    """Writes the stored recordings and the comparison table again (python tests/test_page.py --remake).

    The scripted races come from the engine; the real race and the table from the command line, with the
    Python twin answering, into a temporary folder.
    """
    made = stored_races()
    with tempfile.TemporaryDirectory() as scratch:
        for method in METHODS:
            out = Path(scratch) / method
            words = ["run", "--scenario", EXPLAIN, "--method", method, "--allocator", "twin", "--explain"]
            assert cli.main(words + ["--out", str(out)]) == 0
            made.append(json.loads((out / "recording.json").read_text(encoding="utf-8")))
        assert cli.main(["compare", "--out", scratch]) == 0
        shutil.copyfile(Path(scratch) / metrics.COMPARISON_FILE, COMPARISON)
    for item in made:
        folder = STORED_DIR / item["scenario"]["name"] / item["method"]
        folder.mkdir(parents=True, exist_ok=True)
        text = json.dumps(item, ensure_ascii=False, separators=(",", ":"))  # compact: kept small
        (folder / "recording.json").write_text(text + "\n", encoding="utf-8", newline="\n")


def stored(name: str, method: str) -> dict[str, Any]:
    """Returns one stored recording as parsed JSON. name: the scenario. method: the method."""
    data: dict[str, Any] = json.loads((STORED_DIR / name / method / "recording.json").read_text("utf-8"))
    return data


def all_stored() -> list[dict[str, Any]]:
    """Returns the four stored scripted recordings, tower first, in the order of the methods."""
    return [stored(name, method) for name in (TOWER, SMALL) for method in METHODS]


def stored_comparison() -> dict[str, Any]:
    """Returns the stored comparison table (out/comparison.json of a real `compare`)."""
    table: dict[str, Any] = json.loads(COMPARISON.read_text(encoding="utf-8"))
    return table


def explain_race() -> tuple[list[dict[str, Any]], str]:
    """Returns the stored real race with `explain` and the id of the request whose explanation was edited
    by hand to hold an elevator with no room (the stored run has none): the first request of our method
    with two candidates gets its candidate that was not chosen marked "no room", with its times null."""
    items = [stored(EXPLAIN, method) for method in METHODS]
    for p in items[1]["passengers"]:
        explain = p["explain"]
        if explain is not None and len(explain["candidates"]) >= 2:
            for candidate in explain["candidates"]:
                if candidate["elevator_id"] != explain["chosen"]:
                    candidate.update({"has_room": False, "new_left": 1})
                    candidate.update({key: None for key in ("cost_s", "own_s", "added_s")})
            return items, str(p["id"])
    raise AssertionError("the stored race has no request with two candidates")


def assigned(item: dict[str, Any], folder: Path) -> dict[str, str]:
    """Returns {request id: elevator} from the output.csv that a recording writes (its ASSIGN rows).

    item: the recording.json content. folder: where its files are written for the test.
    """
    path = folder / "recording.json"
    folder.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(item), encoding="utf-8")
    Recording.load(folder).save(folder)
    rows = helpers.read_csv(folder / "output.csv")
    return {row["request_id"]: row["elevator_id"] for row in rows if row["event"] == "ASSIGN"}


def numbers_in(text: str) -> list[float]:
    """Returns the numbers written in a text (a minus sign or U+2212 counts), in their order."""
    return [float(found.replace("−", "-")) for found in re.findall(r"[−-]?\d+(?:\.\d+)?", text)]


def jpeg_size(path: Path) -> tuple[int, int]:
    """Returns (width, height) in pixels of a JPEG file, read from its frame header. path: the file."""
    data = path.read_bytes()
    assert data[:2] == b"\xff\xd8", f"{path.name} is not a JPEG file"
    at = 2
    while at < len(data):
        marker = data[at + 1]
        length = int.from_bytes(data[at + 2 : at + 4], "big")
        if marker in (0xC0, 0xC1, 0xC2):
            height = int.from_bytes(data[at + 5 : at + 7], "big")
            width = int.from_bytes(data[at + 7 : at + 9], "big")
            return (width, height)
        at += 2 + length
    raise AssertionError(f"{path.name} has no frame header")


def data_block(html: str) -> dict[str, Any]:
    """Returns the page's data block, parsed back from the finished page. html: the page's text."""
    found = re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.DOTALL)
    assert found is not None, "the page has no data block"
    data: dict[str, Any] = json.loads(found.group(1))
    return data


def made_page(tmp_path: Path, recordings: list[Any], **options: Any) -> str:
    """Makes a page into a test folder and returns its text. recordings: recording.json contents.
    options: comparison, run_info, recorded and tour for make_page (None and False when not given)."""
    out = tmp_path / "page.html"
    page.make_page(
        recordings,
        options.get("comparison"),
        options.get("run_info"),
        out,
        recorded=options.get("recorded", False),
        tour=options.get("tour"),
    )
    return out.read_text(encoding="utf-8")


def node_ready() -> bool:
    """Checks whether Node is installed here."""
    return shutil.which("node") is not None


def browser_ready() -> bool:
    """Checks whether Node can load Playwright and start its Chromium."""
    if not node_ready():
        return False
    probe = "require('playwright').chromium.launch().then(b => b.close()).then(() => console.log('ok'))"
    try:
        done = subprocess.run(
            ["node", "-e", probe], capture_output=True, text=True, timeout=NODE_WAIT_S, check=False
        )
    except subprocess.TimeoutExpired:
        return False
    return done.stdout.strip() == "ok"


def run_node(script: str, request: dict[str, Any], tmp_path: Path, wait_s: float) -> Any:
    """Runs one Node script of tests/web/ on a request file and returns the JSON it prints.

    script: the file name. request: what the script is asked (written to a file). tmp_path: a folder.
    wait_s: the longest it may take, seconds. Fails the test with Node's own words when it fails.
    """
    asked = tmp_path / "ask.json"
    asked.write_text(json.dumps(request), encoding="utf-8")
    done = subprocess.run(
        ["node", str(NODE_DIR / script), str(asked)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=wait_s,
        check=False,
    )
    assert done.returncode == 0, f"node {script} failed:\n{done.stdout}\n{done.stderr}"
    return json.loads(done.stdout)


def left_from(item: dict[str, Any], p: dict[str, Any]) -> float | None:
    """Returns when a passenger stood left behind, by reading the stops: the closing start of the stop
    that released them (its doors closed at left_s). item: the recording. p: the passenger record."""
    if p["left_s"] is None:
        return None
    for stop in item["stops"]:
        same = stop["elevator"] == p["elevator"] and stop["floor"] == p["src"]
        if same and stop["closed_s"] == p["left_s"]:
            return float(stop["closing_s"])
    return float(p["left_s"])


def slow_state(item: dict[str, Any], p: dict[str, Any], t: float) -> str:
    """Returns a passenger's state at a time, the slow way. item: the recording. p: the record. t: seconds.

    absent: not asked yet. waiting: asked, not through the door. left: left behind by a full elevator,
    until the new request. gone: this request ended in a new one. riding: through the door, not out
    again. arrived: out of the elevator at the destination.
    """
    if t < p["t_req"]:
        return "absent"
    if p["left_s"] is not None:
        if t >= p["left_s"]:
            return "gone"
        start = left_from(item, p)
        assert start is not None
        if t >= start:
            return "left"
        return "waiting"
    if p["boarded_s"] is None or t < p["boarded_s"]:
        return "waiting"
    if p["exited_s"] is None or t < p["exited_s"]:
        return "riding"
    return "arrived"


def slow_numbers(item: dict[str, Any], t: float) -> dict[str, Any]:
    """Returns the live numbers of one run at a time, the slow way. item: the recording. t: seconds.

    total: passengers (first ids). arrived: DROPOFF by t. mean_total: mean of DROPOFF - first request time
    over them. mean_wait, max_wait: PICKUP - first request time over the passengers picked up by t.
    left: passengers who stood left behind by t. A time with nobody counted is None.
    """
    firsts: list[str] = []
    totals: list[float] = []
    waits: list[float] = []
    left: list[str] = []
    for p in item["passengers"]:
        if p["first_id"] not in firsts:
            firsts.append(p["first_id"])
        if p["dropoff_s"] is not None and p["dropoff_s"] <= t:
            totals.append(p["dropoff_s"] - p["t_first"])
        if p["pickup_s"] is not None and p["pickup_s"] <= t:
            waits.append(p["pickup_s"] - p["t_first"])
        start = left_from(item, p)
        if start is not None and start <= t and p["first_id"] not in left:
            left.append(p["first_id"])
    mean_total = None
    if totals:
        mean_total = math.fsum(totals) / len(totals)
    mean_wait = None
    max_wait = None
    if waits:
        mean_wait = math.fsum(waits) / len(waits)
        max_wait = max(waits)
    return {
        "total": len(firsts),
        "arrived": len(totals),
        "mean_total": mean_total,
        "mean_wait": mean_wait,
        "max_wait": max_wait,
        "left": len(left),
    }


def close_enough(got: Any, want: Any) -> bool:
    """Checks two numbers (or two Nones) within NUMBER_TOLERANCE."""
    if got is None or want is None:
        return got is want
    return abs(float(got) - float(want)) <= NUMBER_TOLERANCE


def sample_times(item: dict[str, Any], count: int, seed: int) -> list[float]:
    """Returns sorted seeded times from 0 to just after the end of a run. item: the recording.
    count: how many. seed: the seed."""
    rng = random.Random(seed)
    end = float(item["end_time_s"]) + 1.0
    return sorted(rng.uniform(0.0, end) for _ in range(count))


def generated_race(name: str, low: int, high: int, count: int) -> list[dict[str, Any]]:
    """Returns a scripted race on a 6-elevator tower made in the test (not stored).

    name: the scenario's name. low, high: the floors. count: requests.
    """
    config = tower_building(low, high, f"{high - low + 1} floors")
    requests = _requests(21, list(range(low, high + 1)), count, 1.5, 0)
    floors = high - low + 1
    title = {"he": f"מגדל של {floors} קומות, {count} נוסעים", "en": f"{floors} floors, {count} passengers"}
    return race(name, title, config, requests, ())


# ---------------------------------------------------------------------------
# PUBLIC: the page file
# ---------------------------------------------------------------------------


def test_tc_web_1_the_page_is_one_file_with_its_charset_first(tmp_path: Path) -> None:
    """TC-WEB-1: make_page writes exactly one file; its charset line is within the first 1,024 bytes."""
    made_page(tmp_path, all_stored())
    assert [path.name for path in tmp_path.iterdir()] == ["page.html"]
    head = (tmp_path / "page.html").read_bytes()[:1024]
    assert b'<meta charset="utf-8">' in head
    assert head.startswith(b"<!doctype html>")


def test_tc_web_2_the_page_names_no_outside_address(tmp_path: Path) -> None:
    """TC-WEB-2: no src, href, url(), fetch or import points outside the page: only data: and #names.

    The fonts are inside the page as data: addresses; web/ holds no other file that the page needs.
    """
    html = made_page(tmp_path, all_stored())
    outside = [match.group(0) for match in OUTSIDE.finditer(html)]
    assert outside == [], f"the page points outside itself: {outside[:5]}"
    assert html.count("url(data:font/woff2;base64,") == len(page.font_files())
    assert 'url("fonts/' not in html


def test_tc_web_3_a_script_end_in_a_title_does_not_break_the_page(tmp_path: Path) -> None:
    """TC-WEB-3: a title with "</script>", "<!--" and a line separator survives in the data block."""
    tricky = all_stored()
    title = {"he": "כותרת </script><!--   & <b>", "en": "Title </SCRIPT> <!-- -->"}
    for item in tricky[:2]:
        item["scenario"]["title"] = dict(title)
    html = made_page(tmp_path, tricky)
    found = re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.DOTALL)
    assert found is not None
    raw = found.group(1)
    assert "<" not in raw and ">" not in raw and " " not in raw
    assert data_block(html)["scenarios"][0]["title"] == title
    assert html.lower().count("</script>") == html.lower().count("<script")


def test_tc_web_4_the_data_in_the_page_equals_the_recordings(tmp_path: Path) -> None:
    """TC-WEB-4: parsed back, the data block holds every recording unchanged, grouped by scenario and
    method in the order given, the comparison table, the run info, and no recorded line."""
    given = all_stored()
    comparison = {"format": 1, "methods": list(METHODS), "rows": [], "verdict": {"profiles": 0}}
    run_info = {"allocator": {"kind": "twin", "why": "the Python twin, as asked"}}
    data = data_block(made_page(tmp_path, given, comparison=comparison, run_info=run_info))
    assert data["format"] == page.FORMAT
    assert [item["name"] for item in data["scenarios"]] == [TOWER, SMALL]
    for scenario in data["scenarios"]:
        assert list(scenario["runs"]) == list(METHODS)
        for method in METHODS:
            assert scenario["runs"][method] == stored(scenario["name"], method)
    assert data["scenarios"][0]["title"] == stored(TOWER, NEAREST)["scenario"]["title"]
    assert data["comparison"] == comparison
    assert data["run_info"] == run_info
    assert data["recorded"] is None


def test_tc_web_5_recordings_and_recording_objects_give_the_same_page(tmp_path: Path) -> None:
    """TC-WEB-5: a Recording object is taken as its recording.json; a run given twice is refused."""
    loaded = [Recording.load(STORED_DIR / SMALL / method) for method in METHODS]
    data = data_block(made_page(tmp_path, list(loaded)))
    assert data["scenarios"][0]["runs"][NEAREST] == stored(SMALL, NEAREST)
    with pytest.raises(page.PageError, match="twice"):
        made_page(tmp_path, [stored(SMALL, NEAREST), stored(SMALL, NEAREST)])
    with pytest.raises(page.PageError, match="format"):
        made_page(tmp_path, [{"format": 2}])


def test_tc_web_6_a_recorded_page_says_so_on_top(tmp_path: Path) -> None:
    """TC-WEB-6: with recorded=True the data says so with the date, and the page has the line for it."""
    data = data_block(made_page(tmp_path, all_stored(), recorded=True))
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", data["recorded"]["date"])
    assert 'id="rec"' in (tmp_path / "page.html").read_text(encoding="utf-8")


def test_tc_web_7_the_simulator_imports_nothing_from_web() -> None:
    """TC-WEB-7: no file of sim/ imports web/ (web/ holds no Python), and the engine does not import the
    page maker, so a run never depends on the page."""
    assert list((REPO_ROOT / "web").rglob("*.py")) == []
    for path in sorted((REPO_ROOT / "sim").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            if isinstance(node, ast.ImportFrom):
                names = [node.module or ""] + [f"{node.module}.{alias.name}" for alias in node.names]
            for name in names:
                assert name != "web" and not name.startswith("web."), f"{path.name} imports {name}"
                if path.name == "engine.py":
                    assert name not in ("sim.page", "page"), "the engine imports the page maker"


def test_tc_web_8_making_the_page_does_not_change_the_run(tmp_path: Path) -> None:
    """TC-WEB-8: a run that also writes the page and the same run without it write the same output.csv
    (and the same recording.json); make_page does not change the recordings it is given."""
    config = tower_building(-2, 17, "Twenty floors, six elevators")
    requests = _requests(11, list(range(-2, 18)), 48, 3.0, 0)
    settings = engine.RunSettings(method=NEAREST, scenario_name=TOWER, out_of_service=("E6",))
    with_page = engine.run(config, requests, settings, helpers.FirstFit())
    with_page.save(tmp_path / "with")
    before = json.dumps(with_page.to_json())
    page.make_page([with_page], None, None, tmp_path / "with" / "page.html")
    assert json.dumps(with_page.to_json()) == before
    without = engine.run(config, requests, settings, helpers.FirstFit())
    without.save(tmp_path / "without")
    for name in ("output.csv", "recording.json"):
        assert (tmp_path / "with" / name).read_bytes() == (tmp_path / "without" / name).read_bytes()
    assert (tmp_path / "with" / "page.html").is_file()


def test_tc_web_15_the_recorded_copy_holds_the_numbers_of_its_page(tmp_path: Path) -> None:
    """TC-WEB-15: publish() turns a finished page into the recorded copy: the same data, now saying it is
    a recorded run with today's date; the numbers read back from the copy equal those of the page it was
    made from, and those of the runs themselves."""
    config = tower_building(-2, 17, "Twenty floors, six elevators")
    requests = _requests(11, list(range(-2, 18)), 48, 3.0, 0)
    runs = []
    for method in METHODS:
        settings = engine.RunSettings(method=method, scenario_name=TOWER, out_of_service=("E6",))
        run = engine.run(config, requests, settings, helpers.FirstFit())
        run.metrics = metrics.run_metrics(run)
        runs.append(run)
    made = tmp_path / "demo.html"
    page.make_page(runs, stored_comparison(), None, made)
    copy_path = tmp_path / "docs" / "demo" / "index.html"
    page.publish(made, copy_path)
    fresh = page.read_data(made)
    recorded = page.read_data(copy_path)
    assert fresh["recorded"] is None
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", recorded["recorded"]["date"])
    recorded["recorded"] = None
    assert recorded == fresh
    numbers = page.read_numbers(copy_path)
    assert numbers == page.read_numbers(made)
    assert numbers == {TOWER: {run.method: json.loads(json.dumps(run.metrics)) for run in runs}}
    assert copy_path.read_text(encoding="utf-8").startswith("<!doctype html>")


def test_tc_web_16_the_tour_goes_into_the_data_block(tmp_path: Path) -> None:
    """TC-WEB-16: a tour given to make_page is in the data block unchanged; without one it is null; a tour
    that is not a list of steps with a time each is refused."""
    assert data_block(made_page(tmp_path, all_stored(), tour=TOUR))["tour"] == TOUR
    assert data_block(made_page(tmp_path, all_stored()))["tour"] is None
    with pytest.raises(page.PageError, match="tour"):
        made_page(tmp_path, all_stored(), tour=[{"caption": {"he": "x", "en": "x"}}])


def _fill_out(folder: Path) -> None:
    """Writes into an output folder what a demo leaves: two races, run-info.json and comparison.json.

    folder: the output folder of the test.
    """
    for item in all_stored():
        target = folder / item["scenario"]["name"] / item["method"]
        target.mkdir(parents=True, exist_ok=True)
        (target / "recording.json").write_text(json.dumps(item), encoding="utf-8")
    runs = [{"scenario": n, "method": m, "folder": f"{n}/{m}"} for n in (SMALL, TOWER) for m in METHODS]
    info = {"command": "demo", "allocator": {"kind": "twin", "why": "the Python twin"}, "runs": runs}
    (folder / "run-info.json").write_text(json.dumps(info), encoding="utf-8")
    shutil.copyfile(COMPARISON, folder / metrics.COMPARISON_FILE)


def test_tc_web_17_the_page_command_rebuilds_the_page_from_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """TC-WEB-17: `page` rebuilds demo.html from the output folder (EX3_OUT, D48): every recording in the
    order of run-info.json, the comparison table and the run info; `page --publish` also writes the
    recorded copy; an output folder with no recording gives the three plain lines and exit code 1."""
    out = tmp_path / "out"
    monkeypatch.setenv(cli.OUT_SETTING, str(out))
    monkeypatch.setattr(cli, "PUBLISHED_PAGE", tmp_path / "docs" / "demo" / "index.html")
    assert cli.main(["page"]) == 1
    assert "What failed:" in capsys.readouterr().out
    _fill_out(out)
    assert cli.main(["page"]) == 0
    assert str(out / cli.PAGE_FILE) in capsys.readouterr().out
    data = page.read_data(out / cli.PAGE_FILE)
    assert [item["name"] for item in data["scenarios"]] == [SMALL, TOWER]
    assert data["scenarios"][1]["runs"][LEAST] == stored(TOWER, LEAST)
    assert data["comparison"] == stored_comparison()
    assert data["run_info"]["allocator"]["kind"] == "twin"
    assert data["recorded"] is None
    assert not cli.PUBLISHED_PAGE.exists()
    assert cli.main(["page", "--publish"]) == 0
    assert page.read_data(cli.PUBLISHED_PAGE)["recorded"] is not None
    assert page.read_numbers(cli.PUBLISHED_PAGE) == page.read_numbers(out / cli.PAGE_FILE)


@pytest.mark.slow
def test_tc_web_18_the_demo_ends_with_the_page_open(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """TC-WEB-18: `demo` (the twin: EX3_CC hides every compiler) builds demo.html from the runs it wrote,
    comparison.json when it is there and run-info.json, and opens it in the browser as a file:// address;
    with --no-browser it opens nothing. The console table stays."""
    opened: list[str] = []

    def fake_open(url: str) -> bool:
        """Notes the address the demo asks the browser to open, instead of opening it."""
        opened.append(url)
        return True

    monkeypatch.setattr(webbrowser, "open", fake_open)
    monkeypatch.setenv("EX3_CC", "none")
    out = tmp_path / "out"
    out.mkdir()
    shutil.copyfile(COMPARISON, out / metrics.COMPARISON_FILE)
    assert cli.main(["demo", "--out", str(out)]) == 0
    made = out / cli.PAGE_FILE
    assert opened == [made.resolve().as_uri()]
    data = page.read_data(made)
    assert [item["name"] for item in data["scenarios"]] == list(cli.DEMO_SET)
    assert data["comparison"] == stored_comparison()
    assert data["run_info"] == json.loads((out / "run-info.json").read_text(encoding="utf-8"))
    for scenario in data["scenarios"]:
        for method in METHODS:
            on_disk = json.loads((out / scenario["name"] / method / "recording.json").read_text("utf-8"))
            assert scenario["runs"][method] == on_disk
    assert cli.main(["demo", "--no-browser", "--out", str(tmp_path / "again")]) == 0
    assert len(opened) == 1
    assert (tmp_path / "again" / cli.PAGE_FILE).is_file()


@pytest.mark.slow
def test_tc_web_19_the_recorded_copy_equals_a_fresh_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TC-WEB-19 (PLAN M3): the numbers inside the recorded copy docs/demo/index.html equal those of a fresh
    demo run (the twin, which answers bit for bit as the C code, check P6). Skipped until the copy exists."""
    published = REPO_ROOT / "docs" / "demo" / "index.html"
    if not published.is_file():
        pytest.skip("docs/demo/index.html is not made yet (python -m sim page --publish)")
    monkeypatch.setenv("EX3_CC", "none")
    out = tmp_path / "out"
    assert cli.main(["demo", "--no-browser", "--out", str(out)]) == 0
    assert page.read_numbers(published) == page.read_numbers(out / cli.PAGE_FILE)


# ---------------------------------------------------------------------------
# PUBLIC: web/app.js in Node, against Python
# ---------------------------------------------------------------------------


@pytest.mark.skipif(
    not node_ready(), reason="node is not installed here; the page's formulas are not checked"
)
def test_tc_web_9_positions_equal_motion_py(tmp_path: Path) -> None:
    """TC-WEB-9: on the stored 20-floor recording, the page's elevator positions equal sim/motion.py's
    (through Recording.snapshot) at 100 sample times per elevator, within 0.001 floors, phases equal."""
    for method in METHODS:
        _check_positions(method, tmp_path)


def _check_positions(method: str, tmp_path: Path) -> None:
    """Checks the page's positions of one stored tower recording against Recording.snapshot (TC-WEB-9).

    method: which of the two recordings. tmp_path: a folder for the request file.
    """
    item = stored(TOWER, method)
    assert len(item["building"]["floors"]) == 20 and len(item["elevators"]) == 6
    rng = random.Random(9)
    times: dict[str, list[float]] = {}
    for elevator in item["elevators"]:
        track = item["tracks"][elevator["id"]]
        moves = [piece for piece in track if piece["kind"] == "move"]
        chosen = [index * item["end_time_s"] / (EVEN_SAMPLES - 1) for index in range(EVEN_SAMPLES)]
        for index in range(MOVE_SAMPLES):
            if moves:
                piece = moves[index % len(moves)]
                chosen.append(rng.uniform(piece["t0"], piece["t1"]))
            else:
                chosen.append(rng.uniform(0.0, item["end_time_s"]))
        times[elevator["id"]] = chosen
    path = STORED_DIR / TOWER / method / "recording.json"
    got = run_node(
        "pure.js", {"do": "positions", "recording": str(path), "times": times}, tmp_path, NODE_WAIT_S
    )
    loaded = Recording.load(STORED_DIR / TOWER / method)
    moving = 0
    flying = 0
    for index, elevator in enumerate(item["elevators"]):
        mine = got[elevator["id"]]
        assert len(mine) == EVEN_SAMPLES + MOVE_SAMPLES
        flying += any(piece["kind"] == "move" for piece in item["tracks"][elevator["id"]])
        for t, (position, kind) in zip(times[elevator["id"]], mine, strict=True):
            view = loaded.snapshot(t).elevators[index]
            assert abs(position - view.position) <= POSITION_TOLERANCE, (elevator["id"], t, position)
            assert kind == view.phase, (elevator["id"], t)
            moving += kind == "move"
    assert flying >= 1 and moving >= flying * MOVE_SAMPLES, f"{method}: too few samples inside flights"


@pytest.mark.skipif(not node_ready(), reason="node is not installed here; the page's numbers are not checked")
def test_tc_web_10_states_and_live_numbers_equal_a_slow_python_count(tmp_path: Path) -> None:
    """TC-WEB-10: at 20 sample times of each stored recording, every passenger's state and the live numbers
    of the page equal a slow Python computation from the same file; the leader too (from 5 arrived)."""
    for name in (TOWER, SMALL):
        items = [stored(name, method) for method in METHODS]
        paths = [str(STORED_DIR / name / method / "recording.json") for method in METHODS]
        times = sample_times(items[0], STATE_SAMPLES, 10)
        got = run_node(
            "pure.js", {"do": "replay", "recordings": paths, "times": times}, tmp_path, NODE_WAIT_S
        )
        seen: set[str] = set()
        for run_index, item in enumerate(items):
            mine = got["runs"][run_index]
            for time_index, t in enumerate(times):
                states = [slow_state(item, p, t) for p in item["passengers"]]
                assert mine["states"][time_index] == states, (name, run_index, t)
                seen.update(states)
                want = slow_numbers(item, t)
                numbers = mine["numbers"][time_index]
                for key, value in want.items():
                    assert close_enough(numbers[key], value), (name, run_index, t, key, numbers[key], value)
        for time_index, t in enumerate(times):
            first, second = (slow_numbers(item, t) for item in items)
            lead = got["leaders"][time_index]
            if first["arrived"] < TOO_EARLY or second["arrived"] < TOO_EARLY:
                assert lead["lead"] is None, (name, t)
                continue
            diff = first["mean_total"] - second["mean_total"]
            assert close_enough(lead["by"], abs(diff)), (name, t)
            if f"{abs(diff):.1f}" == "0.0":
                assert lead["lead"] == -1
            else:
                assert lead["lead"] == (0 if diff < 0 else 1), (name, t)
        if name == TOWER:
            assert {"absent", "waiting", "left", "gone", "riding", "arrived"} <= seen, seen


@pytest.mark.skipif(not node_ready(), reason="node is not installed here; the page's texts are not checked")
def test_tc_web_20_every_text_has_both_languages(tmp_path: Path) -> None:
    """TC-WEB-20: every key of the page's dictionary has a Hebrew text (with Hebrew letters) and an English
    one (with none); every key the markup and the script ask for is in the dictionary."""
    texts = run_node("pure.js", {"do": "texts"}, tmp_path, NODE_WAIT_S)
    for key, pair in texts.items():
        assert isinstance(pair, list) and len(pair) == 2, key
        hebrew, english = pair
        assert isinstance(hebrew, str) and HEBREW.search(hebrew), (key, hebrew)
        assert isinstance(english, str) and english.strip() and not HEBREW.search(english), (key, english)
    markup = (REPO_ROOT / "web" / "template.html").read_text(encoding="utf-8")
    script = (REPO_ROOT / "web" / "app.js").read_text(encoding="utf-8")
    markup = markup.split("-->", 1)[1]  # the header comment names the attribute, not a key
    found = set(re.findall(r'data-t="(\w+)"', markup)) | set(re.findall(r'\btr\("(\w+)"', script))
    asked = {key for key in found if not key.endswith("_")}  # a prefix such as "st_" is filled in below
    asked |= {f"p_{state}" for state in ("waiting", "left", "gone", "riding", "arrived")}
    asked |= {f"p_{profile}" for profile in ("morning_up", "lunch", "afternoon_down", "mixed")}
    asked |= {f"st_{state}" for state in ("up", "down", "opening", "open", "closing", "idle", "out")}
    asked |= {f"k_{kind}" for kind in ("c_standin", "twin", "tcp")}
    asked |= {f"{part}_{method}" for part in ("m", "s") for method in METHODS}
    assert {key for key in found if key.endswith("_")} == {"k_", "p_", "st_"}
    assert asked - set(texts) == set()


# ---------------------------------------------------------------------------
# PUBLIC: the page in a headless browser
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def browser_report(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """Runs tests/web/browser.js once on two pages and returns what it saw, with the test's own data.

    The full page: the two stored scripted races, a 20-floor 6-elevator race with 300 passengers in each
    panel (the frame-time check), a 30-floor 6-elevator race (the largest building the page must draw) and
    the stored real race with `explain`; the stored comparison table and the three-step tour TOUR.
    The bare page: the two stored scripted races only, with no comparison table and no tour.
    """
    folder = tmp_path_factory.mktemp("browser")
    recordings = all_stored()
    recordings += generated_race("perf_20x6", -2, 17, PERF_REQUESTS)
    recordings += generated_race("big_30x6", -2, 27, BIG_REQUESTS)
    real, no_room = explain_race()
    recordings += real
    run_info = {"allocator": {"kind": "twin", "why": "the Python twin, as asked on the command line"}}
    out = folder / "race page.html"
    page.make_page(recordings, stored_comparison(), run_info, out, recorded=True, tour=TOUR)
    bare = folder / "bare page.html"
    page.make_page(all_stored(), None, run_info, bare)
    whys = [no_room, "R1", "R2", "R5"]
    request = {
        "page": str(out),
        "bare": str(bare),
        "decisions": [TOWER, SMALL, EXPLAIN],
        "why": {"scenario": EXPLAIN, "ids": whys, "none": TOWER},
        "tour": [step["caption"]["he"] for step in TOUR],
        "shots": str(folder / "stills"),
    }
    report: dict[str, Any] = run_node("browser.js", request, folder, BROWSER_WAIT_S)
    facts: dict[str, Any] = {"recordings": recordings, "no_room": no_room, "whys": whys, "folder": folder}
    report["test"] = facts
    return report


slow_browser = pytest.mark.skipif(
    not browser_ready(), reason="Node cannot load playwright here; the page was not opened in a browser"
)


@pytest.mark.slow
@slow_browser
def test_tc_web_11_the_page_opens_with_no_error_and_no_request(browser_report: dict[str, Any]) -> None:
    """TC-WEB-11: opened from a file, the page shows no console error, makes no request, and starts in
    Hebrew, right to left, with the first scenario and its two panels, the allocator line and the
    recorded-run line; no text is under 12 px at 1280x720; at phone width the panels stack."""
    assert browser_report["errors"] == []
    assert browser_report["requests"] == []
    first = browser_report["first"]
    assert (first["lang"], first["dir"]) == ("he", "rtl")
    assert first["h1"] == "מעלית חכמה"
    assert first["panels"] == 2 and first["shafts"] == 12 and first["levels"] == 40
    assert first["floors_label"] == "20 קומות"
    assert "התאום בפייתון" in first["allocator"]
    assert first["rec"].startswith("הרצה מוקלטת")
    assert first["min_font_px"] >= 12.0, first["min_font_px"]
    assert browser_report["english"]["min_font_px"] >= 12.0
    assert browser_report["phone"] == {"scroll_width": 390, "stacked": True}


@pytest.mark.slow
@slow_browser
def test_tc_web_12_the_picker_and_the_language_switch_work(browser_report: dict[str, Any]) -> None:
    """TC-WEB-12: the picker lists every scenario by its title and redraws the race; the switch turns
    the page to English, left to right, and back; ?lang=en opens it in English; ?r=R1 highlights that
    request's mark and the elevator it was given, in both panels."""
    picker = browser_report["picker"]
    assert picker["options"] == [
        "מגדל של 20 קומות ושש מעליות",
        "ארבע קומות ושתי מעליות",
        f"מגדל של 20 קומות, {PERF_REQUESTS} נוסעים",
        f"מגדל של 30 קומות, {BIG_REQUESTS} נוסעים",
        stored(EXPLAIN, LEAST)["scenario"]["title"]["he"],
    ]
    assert picker["small"] == {"floors_label": "4 קומות", "shafts": 4, "levels": 8}
    assert picker["big"] == {"floors_label": "30 קומות", "shafts": 12, "levels": 60}
    english = browser_report["english"]
    assert (english["lang"], english["dir"], english["h1"]) == ("en", "ltr", "Smart elevator")
    assert english["floors_label"] == "20 floors"
    assert english["methods"] == ["Nearest elevator", "Least added time"]
    assert english["allocator"] == "Allocator: the Python twin, as asked on the command line"
    assert browser_report["back"]["dir"] == "rtl"
    assert browser_report["query_en"]["h1"] == "Smart elevator"
    assert browser_report["selected"] == {"marks": [1, 1], "shafts": [1, 1]}


@pytest.mark.slow
@slow_browser
def test_tc_web_13_play_pause_the_speeds_and_the_scrubber_work(browser_report: dict[str, Any]) -> None:
    """TC-WEB-13: x1 moves the clock about 1 s per second and x100 about 100 s; pause holds it; space
    toggles play; the scrubber jumps the clock and both panels' numbers; each control shows its state."""
    controls = browser_report["controls"]
    assert 0.5 <= controls["x1_per_s"] <= 1.6, controls
    assert 60.0 <= controls["x100_per_s"] <= 130.0, controls
    assert controls["paused_moved"] == 0.0
    assert controls["pressed"] == {"x1": "false", "x10": "false", "x100": "true"}
    assert controls["space"] == ["playing", "paused"]
    assert controls["scrub_clock"] == controls["scrub_want"]
    assert controls["scrub_arrived"][0] != "0" or controls["scrub_arrived"][1] != "0"
    assert controls["end_arrived"] == controls["end_want"]


@pytest.mark.slow
@slow_browser
def test_tc_web_14_a_6_elevator_race_plays_smoothly_at_x10(browser_report: dict[str, Any]) -> None:
    """TC-WEB-14: the 20-floor, 6-elevator race with 300 passengers per panel plays at x10 for 10 s with
    no console error; the frame times are printed; the page's own work per frame stays small."""
    perf = browser_report["perf"]
    print(
        f"race page, 20 floors, 6 elevators, {PERF_REQUESTS} passengers per panel, x10 for 10 s: "
        f"{perf['frames']} frames, mean frame time {perf['mean_frame_ms']:.2f} ms, "
        f"worst {perf['worst_frame_ms']:.2f} ms, page work per frame {perf['mean_work_ms']:.3f} ms, "
        f"layouts per frame {perf['layouts_per_frame']:.2f}"
    )
    assert browser_report["errors"] == []
    assert perf["frames"] >= 100
    assert perf["mean_work_ms"] < 8.0
    assert perf["clock_moved_s"] >= 50.0


def _shown(value: str) -> float | None:
    """Returns the number a page cell shows, or None for the dash of a missing number. value: the text."""
    if value == "–":
        return None
    return float(value)


def _same_shown(value: str, want: float | None) -> bool:
    """Checks a number shown with one decimal against the data: within half a tenth, or both missing."""
    got = _shown(value)
    if got is None or want is None:
        return got is want
    return abs(got - want) <= 0.05 + 1e-9


@pytest.mark.slow
@slow_browser
def test_tc_web_21_every_request_row_shows_the_elevator_of_output_csv(browser_report: dict[str, Any]) -> None:
    """TC-WEB-21 (PLAN M3, sheet item 8): played through, the decision list shows for every request of a
    stored recording the elevator that output.csv gives it (its ASSIGN row), in the column of each method,
    and no elevator for a request that method never got. The list keeps at most 30 rows and says how many
    earlier requests it leaves out."""
    recordings = browser_report["test"]["recordings"]
    folder = browser_report["test"]["folder"]
    for name in (TOWER, SMALL, EXPLAIN):
        seen = browser_report["decisions"][name]
        assert seen, name
        for k, method in enumerate(METHODS):
            item = next(r for r in recordings if r["scenario"]["name"] == name and r["method"] == method)
            want = assigned(item, folder / "csv" / name / method)
            got: dict[str, set[str]] = {}
            for row_id, elevators in seen:
                if elevators[k] is not None:
                    got.setdefault(row_id, set()).add(elevators[k])
            assert got == {key: {value} for key, value in want.items()}, (name, method)
    perf = [r for r in recordings if r["scenario"]["name"] == "perf_20x6"]
    rows = {(p["id"], p["t_req"]) for item in perf for p in item["passengers"]}
    cap = browser_report["list_cap"]
    assert cap["rows"] == 30
    assert numbers_in(cap["more"]) == [len(rows) - 30]


@pytest.mark.slow
@slow_browser
def test_tc_web_22_why_this_elevator_shows_the_recorded_explanation(browser_report: dict[str, Any]) -> None:
    """TC-WEB-22: a clicked row opens "Why this elevator?" with one line per candidate of our method's
    recorded explanation, in its order: own time + time added = cost to one decimal, the chosen one marked,
    "no room" where the recording says so; a run with no explanation says so in one plain line."""
    texts = browser_report["texts"]
    recordings = browser_report["test"]["recordings"]
    ours = next(r for r in recordings if r["scenario"]["name"] == EXPLAIN and r["method"] == LEAST)
    formula = re.compile(r"^([\d.]+) ([+−]) ([\d.]+) = ([\d.]+)$")
    rooms = []
    for request_id in browser_report["test"]["whys"]:
        shown = browser_report["why"]["rows"][request_id]
        explain = next(p for p in ours["passengers"] if p["id"] == request_id)["explain"]
        assert texts["why"][0] in shown["title"] and request_id in shown["title"]
        assert [line["id"] for line in shown["lines"]] == [c["elevator_id"] for c in explain["candidates"]]
        for line, c in zip(shown["lines"], explain["candidates"], strict=True):
            assert line["chosen"] == (c["elevator_id"] == explain["chosen"]), (request_id, line)
            rooms.append(c["has_room"])
            if not c["has_room"]:
                assert texts["noRoom"][0] in line["text"], (request_id, line)
                continue
            found = formula.match(line["formula"].replace("\u2066", "").replace("\u2069", ""))
            assert found is not None, (request_id, line)
            sign = 1.0 if found.group(2) == "+" else -1.0
            assert _same_shown(found.group(1), c["own_s"]), (request_id, line)
            assert abs(sign * float(found.group(3)) - c["added_s"]) <= 0.05 + 1e-9, (request_id, line)
            assert _same_shown(found.group(4), c["cost_s"]), (request_id, line)
    assert True in rooms and False in rooms
    assert browser_report["why"]["none"] == texts["noWhy"][0]


@pytest.mark.slow
@slow_browser
def test_tc_web_23_the_comparison_shows_the_table_it_was_given(browser_report: dict[str, Any]) -> None:
    """TC-WEB-23: the comparison shows, per building and kind of traffic, the mean total time of each
    method and its worst seed (one decimal), and a verdict sentence with the numbers of the verdict block;
    a page with no table says so in one line."""
    texts = browser_report["texts"]
    table = stored_comparison()
    shown = browser_report["cmp"]
    assert len(shown["rows"]) == len(table["rows"])
    for line, row in zip(shown["rows"], table["rows"], strict=True):
        assert line["label"] == texts["p_" + row["profile"]][0]
        for k, method in enumerate(table["methods"]):
            assert _same_shown(line["cells"][k][0], row["mean_total_s"][method]), (row, line)
            assert _same_shown(line["cells"][k][1], row["worst_mean_total_s"][method]), (row, line)
    assert shown["buildings"] == list(dict.fromkeys(row["building"] for row in table["rows"]))
    verdict = table["verdict"]
    want = [str(verdict["best_not_worse_on"]), str(verdict["profiles"])]
    assert re.findall(r"\d+", shown["verdict"]) == want
    assert browser_report["cmp_bare"] == texts["noCmp"][0]


@pytest.mark.slow
@slow_browser
def test_tc_web_24_the_tour_plays_its_steps(browser_report: dict[str, Any]) -> None:
    """TC-WEB-24: with ?tour=1 the page plays the tour of its data (three steps, sped up): each caption
    shows in turn; the scenario, the speed, the time, the selected request and the pause of the steps
    happen. Without ?tour=1, or with no tour in the data, there is no caption line."""
    tour = browser_report["tour"]
    assert tour["captions"] == [step["caption"]["he"] for step in TOUR]
    assert tour["pick"] == EXPLAIN
    assert tour["pressed"] == "100"
    assert tour["row"] == "R3" and tour["why_open"] is True
    assert tour["play"] == "paused"
    assert tour["time_s"] >= 40.0
    assert browser_report["first"]["cap_hidden"] is True
    assert browser_report["tour_bare"]["cap_hidden"] is True


@pytest.mark.slow
@slow_browser
def test_tc_web_25_both_languages_read_right(browser_report: dict[str, Any]) -> None:
    """TC-WEB-25: in English no visible text has a Hebrew letter (but the switch's own "עברית"); in Hebrew
    every run of digits or Latin letters inside a Hebrew text is isolated left to right; ids such as
    R26~2 sit in a left-to-right isolated box. The two stills (1440x900 at scale 2) are made."""
    bidi = browser_report["bidi"]
    assert bidi["en"] == [], bidi["en"][:5]
    assert bidi["he"] == [], bidi["he"][:5]
    assert re.fullmatch(r"R\d+~\d+", bidi["retry_id"])
    assert bidi["id_style"] == ["ltr", "isolate"]
    assert bidi["checked"] >= 100
    stills = Path(browser_report["test"]["folder"]) / "stills"
    for name in ("page-he.jpg", "page-en.jpg"):
        assert jpeg_size(stills / name) == JPEG_SIZE


@pytest.mark.slow
@slow_browser
def test_tc_web_26_nothing_overlaps_or_is_cut_off(browser_report: dict[str, Any]) -> None:
    """TC-WEB-26: at 1280x720 (Hebrew and English) and at 390x844 (a phone), with a request selected: no
    two texts or controls overlap, none leaves the screen, no state word is wider than its shaft, and the
    page does not scroll sideways; at 1280x720 it does not scroll at all (the fixed shell)."""
    sizes = {"desk_he": (1280, 720), "desk_en": (1280, 720), "phone_he": (390, 844)}
    for key, (width, height) in sizes.items():
        seen = browser_report["layout"][key]
        assert seen["checked"] >= 60, (key, seen["checked"])
        assert seen["overlaps"] == [], (key, seen["overlaps"][:5])
        assert seen["outside"] == [], (key, seen["outside"][:5])
        assert seen["cut"] == [], (key, seen["cut"][:5])
        assert seen["scroll_w"] <= width, key
        if key.startswith("desk"):
            assert seen["scroll_h"] <= height, key


if __name__ == "__main__":
    if sys.argv[1:] == ["--remake"]:
        remake_stored()
        print(f"written: {STORED_DIR}")
    else:
        print("write it as: python tests/test_page.py --remake")
