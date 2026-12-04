"""Tests of the race page (milestone M3): sim/page.py makes one self-contained file from web/ and the runs.

Four kinds of checks:
- Python only: the page is one file that loads nothing from outside, its data block holds exactly the
  recordings it was given (also a title with "</script>" in it), the texts, the lobby by the simulator's
  rule and the race to open on; the comparison's lines are made from the table; the simulator imports
  nothing from web/, and making the page does not change what a run writes; one font family.
- Node (skipped when `node` is not installed): web/app.js loaded without a browser gives the same elevator
  positions as sim/motion.py, the same passenger states and live numbers as a slow Python computation and,
  at the end, as sim/metrics.py; the leader it shows never jumps or names the panel behind; every line of
  "Why this elevator?" adds up.
- A headless browser (skipped when Node cannot load `playwright`; marked slow): the page opens from a file
  with no console error and no request, and its controls work (the space key too); it plays a 20-floor,
  6-elevator race at x10 for 10 seconds, and the mean frame time goes into the test report; the decision
  list shows the elevator of output.csv for every request; the waiting marks and the riders equal
  Recording.snapshot and no group is ever out of sight, at 1280x720, at 1100x700 and on a phone, where
  the panels stand one under the other; a moving elevator shows its direction and its next stop; the
  state words do not flicker; a scrubbed moment shows the same stamps whatever came before; "Why this
  elevator?", the comparison and the tour show what the data says; the tour's caption is a clear bar at
  the bottom (the video); both languages read right; nothing overlaps or is cut. The two stills of
  the screenshots in docs/images/ are made the same way.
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
from decimal import ROUND_HALF_UP, Decimal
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
PAGE_FONT = "IBM Plex Sans Hebrew"  # the page's one font family (TC-WEB-35)
FONT_FILE_START = "ibm-plex-sans-hebrew-"  # the start of every font file's name in web/fonts/
FONT_LICENCE = "OFL-IBM-Plex-Sans-Hebrew.txt"  # the licence of that family, beside its files
FONT_DECLARATION = re.compile(r"\bfont(?:-family)?:([^;}]*)")  # a font or font-family declaration of CSS
TOUR: list[dict[str, Any]] = [  # a three-step tour, played with ?tour=1 (TC-WEB-24); the video has its own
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
BIG = "big_30x6"  # made in the test: 30 floors, 6 elevators (the largest building the page must draw)
QUAD_REQUESTS = 160  # passengers of each panel of the 4-elevator tower: a crowd on every landing
QUAD = "quad_20x4"  # made in the test: 20 floors, 4 elevators (the towers of the demo set have 4)
RESCRUB_MOMENTS = 6  # moments of the re-scrub check (TC-WEB-34)
TEXTS_FILE = REPO_ROOT / "web" / "texts.json"  # the page's texts, {key: [Hebrew, English]}
FRAME_PROPERTY = "page_frame_ms"  # TC-WEB-14 stores the mean frame time under this name for the test report
RECORDED_COPY_REQUIRED = True  # docs/demo/index.html is made (sim page --publish): a missing copy fails
WORD_HOLD_S = 0.5  # a state word stays at least this long on screen (web/app.js WORD_HOLD_MS)
LEAD_SWITCH_S = 1.0  # a new leader is named only when ahead by this much (web/app.js LEAD_SWITCH_S)
LEAD_CALM_S = 5.0  # seconds of the run between the shown leader and a new one on the other panel
LEAD_STEP_S = 0.5  # seconds of the run between two counts of the leader check
DOOR_WORDS = ("opening", "open", "closing")  # merged into one word from x10 on
CAPTION_SIZES = [[1920, 1080], [1280, 720]]  # the windows of the caption check: the video, a small screen
CAPTION_MIN_REM = 1.35  # the tour's caption is about 1.4 rem (web/style.css .tcap)
CAPTION_MIN_PX = 20.0  # and never smaller than this, so it reads in a 720p video
CAPTION_LINES = 2  # the most lines a caption may take
CENTRE_PX = 2.0  # how far the caption's middle may be from the window's middle, pixels
BOTTOM_PX = 24.0  # the most room under the caption bar, pixels
CAPTION_JS = """
const { chromium } = require("playwright");
const ask = JSON.parse(process.argv[1]);
(async () => {
  const browser = await chromium.launch();
  const seen = [];
  for (const [width, height] of ask.sizes) {
    for (const lang of ["he", "en"]) {
      const tab = await browser.newPage({ viewport: { width: width, height: height } });
      await tab.goto(ask.url + "?tour=1&lang=" + lang);
      await tab.waitForSelector("#cap:not([hidden])");
      for (const text of ask.captions[lang]) {
        seen.push(await tab.$eval("#cap", (cap, said) => {
          cap.textContent = said;
          const range = document.createRange();
          range.selectNodeContents(cap);
          const tops = new Set(Array.from(range.getClientRects(), (box) => Math.round(box.top)));
          const box = cap.getBoundingClientRect();
          return {
            width: innerWidth, height: innerHeight, lines: tops.size,
            rem: parseFloat(getComputedStyle(document.documentElement).fontSize),
            font_px: parseFloat(getComputedStyle(cap).fontSize),
            left: box.left, right: box.right, top: box.top, bottom: box.bottom,
            sheet_bottom: document.querySelector(".sheet").getBoundingClientRect().bottom,
            cut: cap.scrollHeight > cap.clientHeight + 1 || cap.scrollWidth > cap.clientWidth + 1,
          };
        }, text));
      }
      await tab.close();
    }
  }
  await browser.close();
  console.log(JSON.stringify(seen));
})();
"""  # opens a page with ?tour=1 at each size and language, and measures the caption bar with each text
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


def tower_building(low: int, high: int, name: str, count: int = 6) -> SimConfig:
    """Returns a building with 6 elevators: E2 small (people are left behind), E5 an express that stops
    only at the lobby and the top half, E6 for the out-of-service list. low, high: its floors. name: its name.
    count: how many of the six it keeps, from E1 on.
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
            "elevators": elevators[:count],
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


def shown_tenths(value: float) -> int:
    """Returns a time as the page shows it, in whole tenths of a second: JavaScript's toFixed(1) rounds the
    exact value of the number, a half up (Python's own format rounds a half to even). value: seconds, >= 0."""
    return int(Decimal(value).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP) * 10)


def sample_times(item: dict[str, Any], count: int, seed: int) -> list[float]:
    """Returns sorted seeded times from 0 to just after the end of a run. item: the recording.
    count: how many. seed: the seed."""
    rng = random.Random(seed)
    end = float(item["end_time_s"]) + 1.0
    return sorted(rng.uniform(0.0, end) for _ in range(count))


def generated_race(name: str, low: int, high: int, count: int, elevators: int = 6) -> list[dict[str, Any]]:
    """Returns a scripted race on a tower made in the test (not stored).

    name: the scenario's name. low, high: the floors. count: requests. elevators: how many, up to 6.
    """
    config = tower_building(low, high, f"{high - low + 1} floors", elevators)
    requests = _requests(21, list(range(low, high + 1)), count, 1.5, 0)
    floors = high - low + 1
    title = {
        "he": f"מגדל של {floors} קומות ו-{elevators} מעליות, {count} נוסעים",
        "en": f"{floors} floors, {elevators} elevators, {count} passengers",
    }
    return race(name, title, config, requests, ())


def close_moments(items: list[dict[str, Any]], count: int) -> list[float]:
    """Returns moments of a race, spread over it, at which the leader at the end leads by less than
    LEAD_SWITCH_S as shown (but is not level): there the page would keep naming a leader it named before
    and show "close" when it named none, so a scrub to them depends on what came before unless the page
    forgets the shown leader on every jump. items: the two recordings. count: how many moments at most.
    """
    end = max(float(item["end_time_s"]) for item in items)
    final = [shown_tenths(slow_numbers(item, end)["mean_total"]) for item in items]
    leader = 0 if final[0] < final[1] else 1
    found: list[float] = []
    for step in range(int(end / LEAD_STEP_S)):
        t = step * LEAD_STEP_S
        numbers = [slow_numbers(item, t) for item in items]
        if min(n["arrived"] for n in numbers) < TOO_EARLY:
            continue
        diff = shown_tenths(numbers[0]["mean_total"]) - shown_tenths(numbers[1]["mean_total"])
        if diff != 0 and abs(diff) < LEAD_SWITCH_S * 10 and (0 if diff < 0 else 1) == leader:
            found.append(t)
    spread = max(1, len(found) // count)
    return found[::spread][:count]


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


def test_tc_web_35_one_font_family_also_for_the_hand_notes() -> None:
    """TC-WEB-35: every font the style names is IBM Plex Sans Hebrew, also for the hand notes (the
    leader's stamp, the state words), which use its 600: the hand font drew the Hebrew ayin like a 3, so
    "בעצירה" read "בעצ3רה" on the page and in the video. web/fonts/ holds exactly the font files
    style.css names and the licence of that family."""
    css = (page.WEB_DIR / page.STYLE_FILE).read_text(encoding="utf-8")
    named: list[str] = []
    for declaration in FONT_DECLARATION.findall(css):
        named += re.findall(r'"([^"]+)"', declaration)
    assert len(named) >= 1
    assert set(named) == {PAGE_FONT}, set(named)
    hand = re.search(r"^\.hand \{([^}]*)\}", css, re.MULTILINE)
    assert hand is not None
    assert re.search(rf'font: 600 [^;]*"{PAGE_FONT}"', hand.group(1)), hand.group(1)
    held = sorted(path.name for path in (page.WEB_DIR / page.FONTS_DIR).iterdir())
    assert held == sorted([*page.font_files(), FONT_LICENCE])
    assert all(name.startswith(FONT_FILE_START) for name in page.font_files())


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
    method in the order given, the comparison table, the run info, the texts, and no recorded line."""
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
    texts = json.loads(TEXTS_FILE.read_text(encoding="utf-8"))
    assert {key: data["texts"][key] for key in texts} == texts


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


def test_tc_web_27_the_lobby_and_the_first_race_come_from_the_data(tmp_path: Path) -> None:
    """TC-WEB-27: the page holds no rule of the building: each scenario's lobby is resolved by the
    simulator's own rule (generator.lobby_of: the lobby floor, else the lowest floor at or above 0, else
    the lowest), and the page opens on office_morning (the scenario of look A) when it holds it."""
    data = data_block(made_page(tmp_path, all_stored()))
    assert [item["lobby"] for item in data["scenarios"]] == [0, 0]
    assert data["first"] is None
    assert page.lobby_floor({"name": "b", "floors": [-2, -1, 3, 4], "lobby_floor": None}) == 3
    assert page.lobby_floor({"name": "b", "floors": [-3, -2], "lobby_floor": None}) == -3
    assert page.lobby_floor({"name": "b", "floors": [-1, 0, 1], "lobby_floor": 1}) == 1
    morning = [dict(item) for item in all_stored()[2:]]
    for item in morning:
        item["scenario"] = {"name": page.OPENING_SCENARIO, "title": {"he": "בוקר", "en": "Morning"}}
    assert data_block(made_page(tmp_path, all_stored()[:2] + morning))["first"] == page.OPENING_SCENARIO


def test_tc_web_30_the_comparison_lines_are_made_from_the_table(tmp_path: Path) -> None:
    """TC-WEB-30: the comparison's lines in the page: per building its title from the comparison set (not
    its id; a number in the Hebrew title kept left to right), per kind of traffic each mean to one
    decimal, a check mark beside the lower mean only, the best method's change in percent, and a verdict
    sentence that names the best method; a table without methods, rows or a verdict (it once stopped the
    page) gives no lines and says there is no table."""
    table = stored_comparison()
    html = made_page(tmp_path, all_stored(), comparison=table)
    texts = data_block(html)["texts"]
    lines = re.findall(r"<li data-row>(.*?)</li>", html)
    assert len(lines) == len(table["rows"])
    titles = page.building_titles()
    for building in {row["building"] for row in table["rows"]}:
        hebrew, english = texts["b_" + building]
        assert hebrew.replace("\u2066", "").replace("\u2069", "") == titles[building]["he"] != building
        assert english == titles[building]["en"]
        loose = re.sub("\u2066[^\u2069]*\u2069", "", hebrew)
        assert re.search(r"\d", loose) is None, hebrew  # every number kept left to right
    for line, row in zip(lines, table["rows"], strict=True):
        means = [row["mean_total_s"][method] for method in table["methods"]]
        cells = re.findall(r'<b class="n">(.*?)</b>', line)
        assert all(cell.endswith(f"{mean:.1f}") for cell, mean in zip(cells, means, strict=True))
        assert ["ok" in cell for cell in cells] == [mean == min(means) for mean in means]
        best, other = row["mean_total_s"][table["verdict"]["best"]], row["mean_total_s"][NEAREST]
        change = math.floor((best / other - 1.0) * 100.0 + 0.5)
        assert line.endswith(f'<span class="n gain">{"−" if change < 0 else "+"}{abs(change)}%</span>')
    verdict = texts[page.VERDICT_KEY]
    assert texts["m_" + table["verdict"]["best"]][0] in verdict[0]
    assert numbers_in(verdict[1].replace("\u2066", "").replace("\u2069", "")) == [
        table["verdict"]["best_not_worse_on"],
        table["verdict"]["profiles"],
    ]
    for broken in ({"format": 1, "methods": list(METHODS), "rows": table["rows"]}, {"format": 1}, None):
        html = made_page(tmp_path, all_stored(), comparison=broken)
        assert "<li data-row>" not in html
        assert data_block(html)["texts"][page.VERDICT_KEY] == texts["noCmp"]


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
    the comparison.json it wrote (the whole comparison set: it equals the stored table of a real
    `compare`) and run-info.json, and opens it in the browser as a file:// address; with --no-browser it
    opens nothing. The console table stays."""
    opened: list[str] = []

    def fake_open(url: str) -> bool:
        """Notes the address the demo asks the browser to open, instead of opening it."""
        opened.append(url)
        return True

    monkeypatch.setattr(webbrowser, "open", fake_open)
    monkeypatch.setenv("EX3_CC", "none")
    out = tmp_path / "out"
    assert cli.main(["demo", "--out", str(out)]) == 0
    assert json.loads((out / metrics.COMPARISON_FILE).read_text(encoding="utf-8")) == stored_comparison()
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
    """TC-WEB-19 (PLAN M3): the recorded copy docs/demo/index.html holds what a fresh demo run gives (the
    twin, which answers bit for bit as the C code, check P6): the same numbers, and for every run the same
    passengers (each one's elevator, times and explanation), elevator tracks and stops. Skipped while the
    copy does not exist, until RECORDED_COPY_REQUIRED says M3 is closed; then a missing copy fails."""
    published = REPO_ROOT / "docs" / "demo" / "index.html"
    if not published.is_file():
        assert not RECORDED_COPY_REQUIRED, "docs/demo/index.html is missing: python -m sim page --publish"
        pytest.skip("docs/demo/index.html is not made yet (python -m sim page --publish)")
    monkeypatch.setenv("EX3_CC", "none")
    out = tmp_path / "out"
    assert cli.main(["demo", "--no-browser", "--out", str(out)]) == 0
    assert page.read_numbers(published) == page.read_numbers(out / cli.PAGE_FILE)
    fresh = {item["name"]: item["runs"] for item in page.read_data(out / cli.PAGE_FILE)["scenarios"]}
    for scenario in page.read_data(published)["scenarios"]:
        for method, run in scenario["runs"].items():
            again = fresh[scenario["name"]][method]
            for key in ("passengers", "tracks", "stops", "end_time_s"):
                assert run[key] == again[key], (scenario["name"], method, key)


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
    of the page equal a slow Python computation from the same file; the leader too, from the mean total
    times as shown (one decimal): named from 5 arrived, or at once when the race is over or everyone
    arrived. After the end of each run the live numbers equal the run's own numbers by sim/metrics.py."""
    for name in (TOWER, SMALL, EXPLAIN):
        items = [stored(name, method) for method in METHODS]
        paths = [str(STORED_DIR / name / method / "recording.json") for method in METHODS]
        times = sample_times(items[0], STATE_SAMPLES, 10)
        times.append(max(float(item["end_time_s"]) for item in items) + 1.0)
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
            finished = metrics.run_metrics(Recording.load(STORED_DIR / name / METHODS[run_index]))
            last = mine["numbers"][-1]
            pairs = (("arrived", "arrived"), ("left_behind", "left"), ("passengers", "total"))
            assert [finished[a] for a, _ in pairs] == [last[b] for _, b in pairs], (name, run_index)
            for a, b in (
                ("mean_total_s", "mean_total"),
                ("mean_wait_s", "mean_wait"),
                ("max_wait_s", "max_wait"),
            ):
                assert abs(finished[a] - last[b]) <= NUMBER_TOLERANCE, (name, run_index, a)
        end = max(float(item["end_time_s"]) for item in items)
        for time_index, t in enumerate(times):
            first, second = (slow_numbers(item, t) for item in items)
            lead = got["leaders"][time_index]
            everyone = first["arrived"] == first["total"] and second["arrived"] == second["total"]
            assert lead["final"] == (t >= end or everyone), (name, t)
            early = first["arrived"] < TOO_EARLY or second["arrived"] < TOO_EARLY
            if early and not lead["final"]:
                assert lead["lead"] is None, (name, t)
                continue
            diff = shown_tenths(first["mean_total"]) - shown_tenths(second["mean_total"])
            assert close_enough(lead["by"], abs(diff) / 10), (name, t)
            if diff == 0:
                assert lead["lead"] == -1
            else:
                assert lead["lead"] == (0 if diff < 0 else 1), (name, t)
        assert got["leaders"][-1]["lead"] is not None, name  # at the end a leader or a tie is named
        if name == TOWER:
            assert {"absent", "waiting", "left", "gone", "riding", "arrived"} <= seen, seen


@pytest.mark.skipif(not node_ready(), reason="node is not installed here; the page's texts are not checked")
def test_tc_web_20_every_text_has_both_languages(tmp_path: Path) -> None:
    """TC-WEB-20: every key of the page's dictionary (web/texts.json) is given once and has a Hebrew text
    (with Hebrew letters) and an English one (with none); every key the markup and the script ask for is
    in the dictionary, also each allocator kind of the command line (serial for the board) and the
    fallback for any other."""
    pairs = json.loads(TEXTS_FILE.read_text(encoding="utf-8"), object_pairs_hook=lambda found: found)
    keys = [key for key, _value in pairs]
    assert len(keys) == len(set(keys)), [key for key in keys if keys.count(key) > 1]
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
    asked |= {f"st_{state}" for state in ("up", "down", "opening", "open", "closing", "stop", "idle", "out")}
    asked |= {f"k_{kind}" for kind in (cli.KIND_C, cli.KIND_TWIN, cli.KIND_TCP, cli.KIND_SERIAL, "other")}
    asked.discard(page.VERDICT_KEY)  # made by sim/page.py for each page, in both languages (TC-WEB-30)
    asked |= {f"{part}_{method}" for part in ("m", "s") for method in METHODS}
    assert {key for key in found if key.endswith("_")} == {"p_", "st_", "k_"}
    assert asked - set(texts) == set()


@pytest.mark.skipif(not node_ready(), reason="node is not installed here; the page's leader is not checked")
def test_tc_web_28_the_shown_leader_does_not_jump(tmp_path: Path) -> None:
    """TC-WEB-28: played through in steps of 0.5 s, the leader the page shows never names the panel that is
    behind (it may show "close" instead), and once a panel was named, the other panel is named only after
    LEAD_CALM_S seconds of the run (on check_7_floors the raw leader changes panels 1 s apart, at 101 s),
    but for the final result. The stamps' "ahead by" and "behind by" are the difference of the two mean
    total times shown beside them; "tied" stands only for two equal numbers and then neither gets the
    check mark; at the end a leader or the tie is named, never "too early". With fewer than 5
    passengers the leader is named once everyone arrived, or at the end."""
    texts = json.loads(TEXTS_FILE.read_text(encoding="utf-8"))
    for name in (EXPLAIN, TOWER, SMALL):
        items = [stored(name, method) for method in METHODS]
        paths = [str(STORED_DIR / name / method / "recording.json") for method in METHODS]
        end = max(float(item["end_time_s"]) for item in items)
        times = [step * LEAD_STEP_S for step in range(int(end / LEAD_STEP_S) + 2)]
        got = run_node("pure.js", {"do": "leads", "recordings": paths, "times": times}, tmp_path, NODE_WAIT_S)
        named: tuple[int, float] | None = None  # the panel named last, and the last time it was named
        for t, step in zip(times, got, strict=True):
            shown, now = step["shown"], step["now"]
            assert shown["lead"] in (None, -1, now["lead"]), (name, t, step)
            _check_stamps(texts, step, (name, t))
            if shown["lead"] is None or shown["lead"] < 0:
                continue
            if named is not None and named[0] != shown["lead"] and not now["final"]:
                assert t - named[1] >= LEAD_CALM_S, (name, t, named)
            named = (shown["lead"], t)
        assert named is not None, name
        assert got[-1]["now"]["final"] and got[-1]["shown"] == got[-1]["now"], name
        assert got[-1]["stamps"][0] != texts["early"][0], name
    few = {"total": 3, "arrived": 3, "mean_total": 20.04, "mean_wait": 5.0, "max_wait": 9.0, "left": 0}
    more = dict(few, mean_total=21.06)
    waiting = dict(more, arrived=2)
    asks = [[few, more, False], [few, waiting, False], [few, waiting, True]]
    leads = []
    for args in asks:
        leads.append(
            run_node("pure.js", {"do": "call", "fn": "leaderOf", "args": args}, tmp_path, NODE_WAIT_S)
        )
    assert [lead["lead"] for lead in leads] == [0, None, 0]
    assert close_enough(leads[0]["by"], 1.1)  # 21.1 - 20.0 as shown, not 21.06 - 20.04


def _check_stamps(texts: dict[str, list[str]], step: dict[str, Any], where: tuple[str, float]) -> None:
    """Checks what one moment of the race shows in the two panels' headers (TC-WEB-28).

    texts: the page's texts. step: what pure.js "leads" gives for the moment. where: for the messages.
    """
    shown = step["shown"]
    stamps = step["stamps"]
    if shown["lead"] is None:
        assert stamps == [texts["early"][0]] * 2 and step["check"] is None, (where, step)
        return
    means = [round(float(value) * 10) for value in step["means"]]
    gap = abs(means[0] - means[1])
    if shown["lead"] == -1 and gap == 0:
        assert stamps == [texts["even"][0]] * 2 and step["check"] is None, (where, step)
        return
    lower = 0 if means[0] < means[1] else 1
    assert step["check"] == lower, (where, step)
    if shown["lead"] == -1:
        assert stamps == [texts["tight"][0]] * 2, (where, step)
        return
    assert shown["lead"] == lower, (where, step)
    assert stamps[lower].startswith(texts["ahead"][0].split("{}")[0]), (where, step)
    assert stamps[1 - lower].startswith(texts["behind"][0].split("{}")[0]), (where, step)
    assert numbers_in(stamps[0]) == numbers_in(stamps[1]) == [gap / 10], (where, step)


@pytest.mark.skipif(not node_ready(), reason="node is not installed here; the page's sums are not checked")
def test_tc_web_29_every_why_line_adds_up(tmp_path: Path) -> None:
    """TC-WEB-29: for every candidate of every explanation of the stored real race, the line of "Why this
    elevator?" reads own + added = cost with the three numbers as shown adding up exactly; each shown term
    is the recorded one to 0.05 s and the shown cost the recorded cost to 0.1 s."""
    path = STORED_DIR / EXPLAIN / LEAST / "recording.json"
    got = run_node("pure.js", {"do": "why", "recording": str(path)}, tmp_path, NODE_WAIT_S)
    explained = {p["id"]: p["explain"] for p in stored(EXPLAIN, LEAST)["passengers"] if p["explain"]}
    formula = re.compile(r'<span class="n f">([\d.]+) ([+−]) ([\d.]+) = ([\d.]+)</span>')
    checked = 0
    for line in got:
        found = formula.findall(line["html"])
        candidates = [c for c in explained[line["id"]]["candidates"] if c["has_room"]]
        assert len(found) == len(candidates), line["id"]
        for (own, sign, added, cost), c in zip(found, candidates, strict=True):
            tenths = [round(float(value) * 10) for value in (own, added, cost)]
            signed = tenths[1] if sign == "+" else -tenths[1]
            assert tenths[0] + signed == tenths[2], (line["id"], own, sign, added, cost)
            assert abs(float(own) - c["own_s"]) <= 0.05 + 1e-9
            assert abs(signed / 10 - c["added_s"]) <= 0.05 + 1e-9
            assert abs(float(cost) - c["cost_s"]) <= 0.1 + 1e-9
            checked += 1
    assert checked >= 40, checked


# ---------------------------------------------------------------------------
# PUBLIC: the page in a headless browser
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def browser_report(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """Runs tests/web/browser.js once on two pages and returns what it saw, with the test's own data.

    The full page: the two stored scripted races, a 20-floor 6-elevator race with 300 passengers in each
    panel (the frame-time check), a 20-floor 4-elevator race, a 30-floor 6-elevator race (the largest
    building the page must draw) and the stored real race with `explain`; the stored comparison table,
    the run info and the tour TOUR.
    The bare page: the two stored scripted races only, with no comparison table, no run info, no tour.
    """
    folder = tmp_path_factory.mktemp("browser")
    recordings = all_stored()
    recordings += generated_race("perf_20x6", -2, 17, PERF_REQUESTS)
    recordings += generated_race(QUAD, -2, 17, QUAD_REQUESTS, 4)
    recordings += generated_race(BIG, -2, 27, BIG_REQUESTS)
    real, no_room = explain_race()
    recordings += real
    run_info = {"allocator": {"kind": "twin", "why": "the Python twin, as asked on the command line"}}
    out = folder / "race page.html"
    page.make_page(recordings, stored_comparison(), run_info, out, recorded=True, tour=TOUR)
    bare = folder / "bare page.html"
    page.make_page(all_stored(), None, None, bare)
    whys = [no_room] + [request_id for request_id in ("R1", "R2", "R5") if request_id != no_room]
    moments = close_moments(real, RESCRUB_MOMENTS)
    request = {
        "page": str(out),
        "bare": str(bare),
        "decisions": [TOWER, SMALL, EXPLAIN],
        "why": {"scenario": EXPLAIN, "ids": whys, "none": TOWER},
        "landing": [TOWER, QUAD, BIG],
        "tour": [step["caption"]["he"] for step in TOUR],
        "rescrub": {"scenario": EXPLAIN, "times": moments},
        "shots": str(folder / "stills"),
    }
    report: dict[str, Any] = run_node("browser.js", request, folder, BROWSER_WAIT_S)
    facts: dict[str, Any] = {"recordings": recordings, "no_room": no_room, "whys": whys, "folder": folder}
    facts["rescrub"] = moments
    report["test"] = facts
    return report


slow_browser = pytest.mark.skipif(
    not browser_ready(), reason="Node cannot load playwright here; the page was not opened in a browser"
)


@pytest.mark.slow
@slow_browser
def test_tc_web_11_the_page_opens_with_no_error_and_no_request(browser_report: dict[str, Any]) -> None:
    """TC-WEB-11: opened from a file, the page shows no console error, makes no request, and starts in
    Hebrew, right to left, with the first scenario (the page holds no office_morning) and its two panels,
    the allocator line, the recorded-run line, the legend's sample elevator (the race's E1, 70% full)
    and no tour caption; no text is under 12 px at 1280x720; on a phone the panels stand one under the
    other at the phone's own width, with nothing to scroll sideways."""
    assert browser_report["errors"] == []
    assert browser_report["requests"] == []
    first = browser_report["first"]
    assert (first["lang"], first["dir"]) == ("he", "rtl")
    assert first["h1"] == "מעלית חכמה"
    assert first["panels"] == 2 and first["shafts"] == 12 and first["levels"] == 40
    assert first["floors_label"] == "20 קומות"
    assert "התאום בפייתון" in first["allocator"]
    assert first["rec"].startswith("הרצה מוקלטת")
    assert first["key"] == "E1" + "9/13"
    assert first["cap_hidden"] is True
    assert first["min_font_px"] >= 12.0, first["min_font_px"]
    assert browser_report["english"]["min_font_px"] >= 12.0
    assert browser_report["phone"] == {"layout_width": 390, "scroll_width": 390, "stacked": True}


@pytest.mark.slow
@slow_browser
def test_tc_web_12_the_picker_and_the_language_switch_work(browser_report: dict[str, Any]) -> None:
    """TC-WEB-12: the picker lists every scenario by its title and redraws the race (a race shorter than
    120 s opens at x1, a longer one at x10) with its own legend sample; the switch turns the page to English,
    left to right, and
    back; ?lang=en opens it in English; ?r=R1 highlights that request's mark and the elevator it was
    given, in both panels; a page with no run info names each race's own allocator, in Hebrew."""
    picker = browser_report["picker"]
    assert picker["options"] == [
        "מגדל של 20 קומות ושש מעליות",
        "ארבע קומות ושתי מעליות",
        f"מגדל של 20 קומות ו-6 מעליות, {PERF_REQUESTS} נוסעים",
        f"מגדל של 20 קומות ו-4 מעליות, {QUAD_REQUESTS} נוסעים",
        f"מגדל של 30 קומות ו-6 מעליות, {BIG_REQUESTS} נוסעים",
        stored(EXPLAIN, LEAST)["scenario"]["title"]["he"],
    ]
    assert picker["small"] == {
        "floors_label": "4 קומות",
        "shafts": 4,
        "levels": 8,
        "speed": "1",
        "key": "E14/6",
    }
    assert picker["big"] == {
        "floors_label": "30 קומות",
        "shafts": 12,
        "levels": 60,
        "speed": "10",
        "key": "E19/13",
    }
    english = browser_report["english"]
    assert (english["lang"], english["dir"], english["h1"]) == ("en", "ltr", "Smart elevator")
    assert english["floors_label"] == "20 floors"
    assert english["methods"] == ["Nearest elevator", "Least added time"]
    assert english["allocator"] == "Allocator: the Python twin, as asked on the command line"
    assert browser_report["back"]["dir"] == "rtl"
    assert browser_report["query_en"]["h1"] == "Smart elevator"
    assert browser_report["selected"] == {"marks": [1, 1], "shafts": [1, 1]}
    texts = browser_report["texts"]
    assert browser_report["bare_allocator"] == texts["allocator"][0] + texts["k_other"][0]


@pytest.mark.slow
@slow_browser
def test_tc_web_13_play_pause_the_speeds_and_the_scrubber_work(browser_report: dict[str, Any]) -> None:
    """TC-WEB-13: x1 moves the clock about 1 s per second and x100 about 100 s; pause holds it; the space
    key plays and pauses; the scrubber jumps the clock and both panels' numbers, and its end is the run's
    true end (every elevator idle there, and the stamps name the leader or the tie, never "too early");
    each control shows its state."""
    controls = browser_report["controls"]
    assert 0.5 <= controls["x1_per_s"] <= 1.6, controls
    assert 60.0 <= controls["x100_per_s"] <= 130.0, controls
    assert controls["paused_moved"] == 0.0
    assert controls["space"] == ["playing", "paused"]
    assert controls["pressed"] == {"x1": "false", "x10": "false", "x100": "true"}
    assert controls["scrub_clock"] == controls["scrub_want"]
    assert controls["scrub_arrived"][0] != "0" or controls["scrub_arrived"][1] != "0"
    assert controls["end_arrived"] == controls["end_want"]
    assert abs(controls["end_clock"] - controls["end_max"]) < 1e-6  # the input keeps 12 digits
    texts = browser_report["texts"]
    assert set(controls["end_words"]) <= {texts["st_idle"][0], texts["st_out"][0]}, controls["end_words"]
    assert texts["early"][0] not in controls["end_stamps"], controls["end_stamps"]


@pytest.mark.slow
@slow_browser
def test_tc_web_14_a_6_elevator_race_plays_smoothly_at_x10(
    browser_report: dict[str, Any], record_testsuite_property: Any
) -> None:
    """TC-WEB-14: the 20-floor, 6-elevator race with 300 passengers per panel plays at x10 for 10 s with
    no console error; the mean frame time goes into the test report (the test suite's property
    FRAME_PROPERTY, as TC-STR-1 stores its run time; PLAN M3) and is printed; the page's own work per
    frame stays small."""
    perf = browser_report["perf"]
    record_testsuite_property(FRAME_PROPERTY, round(perf["mean_frame_ms"], 1))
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
    """TC-WEB-22: a clicked row opens "Why this elevator?" right under it, in view, with one line per
    candidate of our method's recorded explanation, in its order: own time + time added = cost to one
    decimal, adding up as shown, the chosen one marked, "no room" where the recording says so; a run with
    no explanation says so in one plain line; with ?r= it stays hidden until its request is made."""
    texts = browser_report["texts"]
    recordings = browser_report["test"]["recordings"]
    ours = next(r for r in recordings if r["scenario"]["name"] == EXPLAIN and r["method"] == LEAST)
    formula = re.compile(r"^([\d.]+) ([+−]) ([\d.]+) = ([\d.]+)$")
    rooms = []
    for request_id in browser_report["test"]["whys"]:
        shown = browser_report["why"]["rows"][request_id]
        explain = next(p for p in ours["passengers"] if p["id"] == request_id)["explain"]
        assert texts["why"][0] in shown["title"] and request_id in shown["title"]
        assert (shown["under"], shown["in_view"]) == (request_id, True)
        assert [line["id"] for line in shown["lines"]] == [c["elevator_id"] for c in explain["candidates"]]
        for line, c in zip(shown["lines"], explain["candidates"], strict=True):
            assert line["chosen"] == (c["elevator_id"] == explain["chosen"]), (request_id, line)
            rooms.append(c["has_room"])
            if not c["has_room"]:
                assert texts["noRoom"][0] in line["text"], (request_id, line)
                continue
            found = formula.match(line["formula"])
            assert found is not None, (request_id, line)
            sign = 1 if found.group(2) == "+" else -1
            tenths = [round(float(found.group(k)) * 10) for k in (1, 3, 4)]
            assert tenths[0] + sign * tenths[1] == tenths[2], (request_id, line)
            assert _same_shown(found.group(1), c["own_s"]), (request_id, line)
            assert abs(sign * float(found.group(3)) - c["added_s"]) <= 0.05 + 1e-9, (request_id, line)
            assert abs(float(found.group(4)) - c["cost_s"]) <= 0.1 + 1e-9, (request_id, line)
    assert True in rooms and False in rooms
    assert browser_report["why"]["none"] == texts["noWhy"][0]
    assert browser_report["why"]["closed"] is True
    assert browser_report["why"]["early_hidden"] is True
    late = browser_report["why"]["late"]
    assert (late["under"], late["in_view"]) == ("R10", True)


@pytest.mark.slow
@slow_browser
def test_tc_web_23_the_comparison_shows_the_table_it_was_given(browser_report: dict[str, Any]) -> None:
    """TC-WEB-23: the comparison shows, per building by its Hebrew title and per kind of traffic, the mean
    total time of each method (one decimal) with a check mark beside the lower one, the best method's
    change in percent, and a verdict sentence that names the best method in quotes, with the numbers of
    the verdict block; a page with no table shows no lines and says so in one line."""
    texts = browser_report["texts"]
    table = stored_comparison()
    shown = browser_report["cmp"]
    assert len(shown["rows"]) == len(table["rows"])
    for line, row in zip(shown["rows"], table["rows"], strict=True):
        assert line["label"] == texts["p_" + row["profile"]][0]
        means = [row["mean_total_s"][method] for method in table["methods"]]
        for k, mean in enumerate(means):
            assert _same_shown(line["cells"][k], mean), (row, line)
        assert line["checks"] == [mean == min(means) for mean in means]
        assert re.fullmatch(r"[−+]\d+%", line["gain"]), line
    titles = page.building_titles()
    buildings = list(dict.fromkeys(row["building"] for row in table["rows"]))
    assert shown["buildings"] == [titles[building]["he"] for building in buildings]
    verdict = table["verdict"]
    want = [str(verdict["best_not_worse_on"]), str(verdict["profiles"])]
    assert re.findall(r"\d+", shown["verdict"]) == want
    assert shown["verdict"].startswith("השיטה „" + texts["m_" + verdict["best"]][0] + "“ ")
    assert browser_report["cmp_bare"] == {"verdict": texts["noCmp"][0], "lines": 0}


@pytest.mark.slow
@slow_browser
def test_tc_web_25_both_languages_read_right(browser_report: dict[str, Any]) -> None:
    """TC-WEB-25: in English no visible text has a Hebrew letter (but the switch's own "עברית"); in Hebrew
    every run of digits or Latin letters inside a Hebrew text is isolated left to right, and no visible
    text holds a Latin word but an id (E1, R26~2) and the switch's own "English"; ids such as R26~2 sit in
    a left-to-right isolated box; no tooltip of the Hebrew page holds an English word; the legend's sample
    elevator mirrors with the page as the real boxes do (the id where the reading starts). Checked with a
    passenger left behind and at the end. The two stills (1440x900 at scale 2) are made."""
    bidi = browser_report["bidi"]
    assert bidi["en"] == [], bidi["en"][:5]
    assert bidi["he"] == [], bidi["he"][:5]
    assert re.fullmatch(r"R\d+~\d+", bidi["retry_id"])
    assert bidi["id_style"] == ["ltr", "isolate"]
    assert bidi["checked"] >= 200
    assert bidi["titles"] == [], bidi["titles"]
    assert browser_report["mirror"] == {"he": [True, True], "en": [True, True]}
    stills = Path(browser_report["test"]["folder"]) / "stills"
    for name in ("page-he.jpg", "page-en.jpg"):
        assert jpeg_size(stills / name) == JPEG_SIZE


@pytest.mark.slow
@slow_browser
def test_tc_web_26_nothing_overlaps_or_is_cut_off(browser_report: dict[str, Any]) -> None:
    """TC-WEB-26: at 1280x720 and 1100x700 (Hebrew and English) and on a phone, on the 6-elevator tower
    with passengers left behind, the 7-floor race, the 30-floor tower and the 4-elevator tower, with a
    request selected: no two
    texts, controls or waiting groups overlap, none leaves the screen (on the phone: sideways), no text is
    cut sideways or up and down (state words, elevator boxes, tags, the state words of the decision list),
    and the page does not scroll (the phone's stacked page scrolls down only)."""
    texts = browser_report["texts"]
    for key in ("desk_he", "desk_en", "narrow_he", "narrow_en", "phone_he"):
        seen = browser_report["layout"][key]
        assert seen["checked"] >= 150, (key, seen["checked"])
        assert seen["overlaps"] == [], (key, seen["overlaps"][:5])
        assert seen["outside"] == [], (key, seen["outside"][:5])
        assert seen["cut"] == [], (key, seen["cut"][:5])
        assert seen["scroll_w"] <= 0 and seen["scroll_h"] <= 0, key
    assert browser_report["layout"]["desk_he"]["left_rows"] >= 1, texts["p_left"]


def _landing_truth(item: dict[str, Any], loaded: Recording, t: float) -> dict[str, Any]:
    """Returns what a landing must show at a time, from the recording: per floor the waiting passengers
    of each elevator and the passengers left behind, and each elevator's riders (Recording.snapshot).

    item: the recording.json content. loaded: the same run as a Recording. t: seconds.
    """
    view = loaded.snapshot(t)
    floors: dict[int, dict[str, Any]] = {}
    for p in item["passengers"]:
        state = slow_state(item, p, t)
        floor = floors.setdefault(p["src"], {"groups": {}, "left": 0, "outside": 0})
        if state == "waiting":
            floor["groups"][p["elevator"]] = floor["groups"].get(p["elevator"], 0) + 1
        if state == "left":
            floor["left"] += 1
    for src, _request in view.waiting:
        floors[src]["outside"] += 1  # the snapshot counts everyone not inside: waiting and left behind
    return {"floors": floors, "riders": [elevator.persons for elevator in view.elevators]}


@pytest.mark.slow
@slow_browser
def test_tc_web_31_the_landings_show_who_waits_for_which_elevator(browser_report: dict[str, Any]) -> None:
    """TC-WEB-31: at 20 times of the 6-elevator tower, the 4-elevator tower and the 30-floor tower, at
    1280x720, at 1100x700 (the narrowest side-by-side window) and on a phone, each floor of each panel
    shows exactly the passengers who wait there: a group per elevator (its tag and as many passengers as
    wait for it, in the order of the shafts), a "+n" chip that counts the passengers of the groups that
    did not fit, and the passengers left behind; a floor where one elevator's passengers wait, and nobody
    was left behind, always shows that elevator's tag; each elevator's rider count equals
    Recording.snapshot. No group ever lies outside its floor's row (out of sight), there or at 1440x900."""
    for size, races in browser_report["landing"].items():
        _check_landings(browser_report, size, races)
    for size, races in browser_report["hidden"].items():
        for name, samples in races.items():
            assert [pan["hidden"] for sample in samples for pan in sample["panels"]] == [0] * (
                2 * len(samples)
            ), (size, name)


def _check_landings(browser_report: dict[str, Any], size: str, races: dict[str, Any]) -> None:
    """Checks the landings of one window size against the recordings (TC-WEB-31).

    browser_report: what browser.js saw. size: the name of the size. races: its samples per race.
    """
    recordings = browser_report["test"]["recordings"]
    folder = Path(browser_report["test"]["folder"]) / "landing" / size
    compared = 0
    single = 0
    for name, samples in races.items():
        for k, method in enumerate(METHODS):
            item = next(r for r in recordings if r["scenario"]["name"] == name and r["method"] == method)
            (folder / name / method).mkdir(parents=True, exist_ok=True)
            (folder / name / method / "recording.json").write_text(json.dumps(item), encoding="utf-8")
            loaded = Recording.load(folder / name / method)
            order = [elevator["id"] for elevator in item["elevators"]]
            for sample in samples:
                t = sample["t"]
                shown = sample["panels"][k]
                truth = _landing_truth(item, loaded, t)
                assert shown["hidden"] == 0, (size, name, method, t)
                assert shown["riders"] == truth["riders"], (name, method, t)
                for floor, want in truth["floors"].items():
                    seen = shown["floors"][str(floor)]
                    where = (size, name, method, t, floor, seen, want)
                    assert sum(want["groups"].values()) + want["left"] == want["outside"], where
                    tags = [tag for tag, _count in seen["groups"]]
                    assert tags == sorted(tags, key=order.index), where
                    for tag, count in seen["groups"]:
                        assert want["groups"].get(tag) == count, where
                    rest = sum(n for tag, n in want["groups"].items() if tag not in tags)
                    assert (seen["rest"], seen["left"]) == (rest, want["left"]), where
                    if len(want["groups"]) == 1 and want["left"] == 0:
                        assert tags == list(want["groups"]), where
                        single += 1
                    compared += 1
    assert compared >= 300 and single >= 20, (size, compared, single)


@pytest.mark.slow
@slow_browser
def test_tc_web_32_the_state_words_do_not_flicker(browser_report: dict[str, Any]) -> None:
    """TC-WEB-32: played for 3 s of real time at x10 and at x100 on the 6-elevator tower, no state word
    under a shaft changes more often than once per WORD_HOLD_S, and the door phases show as one word,
    "stop" (never opens, doors open or closes)."""
    texts = browser_report["texts"]
    doors = {texts["st_" + word][0] for word in DOOR_WORDS}
    for speed, seen in browser_report["churn"].items():
        assert seen["most"] <= 3.0 / WORD_HOLD_S + 1, (speed, seen)
        assert doors.isdisjoint(seen["words"]), (speed, seen["words"])
        assert texts["st_stop"][0] in seen["words"], (speed, seen["words"])


@pytest.mark.slow
@slow_browser
def test_tc_web_24_the_tour_plays_its_steps(browser_report: dict[str, Any]) -> None:
    """TC-WEB-24: with ?tour=1 the page plays the tour of its data (the three steps of TOUR, at their
    seconds of real time): each caption shows in turn, in the page's language, and the steps did what
    they say: the race picked, x100 pressed, the clock moved to 40 s and on, R3 selected with "Why this
    elevator?" open, paused. Without ?tour=1, or with no tour in the data, there is no caption line."""
    tour = browser_report["tour"]
    assert tour["captions"] == [step["caption"]["he"] for step in TOUR]
    assert tour["pick"] == EXPLAIN
    assert tour["pressed"] == "100"
    assert tour["row"] == "R3" and tour["why_open"] is True
    assert tour["play"] == "paused"
    assert tour["time_s"] >= 40.0
    assert browser_report["first"]["cap_hidden"] is True
    assert browser_report["tour_bare"]["cap_hidden"] is True


def _piece_at(track: list[dict[str, Any]], t: float) -> dict[str, Any] | None:
    """Returns the piece of an elevator's track that has started last by a time, as the page reads it
    (web/app.js positionAt), or None before the first. track: the pieces. t: seconds."""
    found = None
    for piece in track:
        if piece["t0"] <= t:
            found = piece
    return found


@pytest.mark.slow
@slow_browser
def test_tc_web_33_a_moving_elevator_shows_its_direction_and_next_stop(
    browser_report: dict[str, Any],
) -> None:
    """TC-WEB-33: at the 20 times of each tower of TC-WEB-31 (1280x720), every elevator box in a flight
    carries the arrow of its direction (up or down, as the recording's flight goes) and its rope shows
    the next-stop mark in the row of the floor where that flight ends; a standing elevator shows neither."""
    recordings = browser_report["test"]["recordings"]
    moving = 0
    for name, samples in browser_report["landing"]["desk"].items():
        for k, method in enumerate(METHODS):
            item = next(r for r in recordings if r["scenario"]["name"] == name and r["method"] == method)
            for sample in samples:
                shafts = sample["panels"][k]["shafts"]
                for elevator, shaft in zip(item["elevators"], shafts, strict=True):
                    piece = _piece_at(item["tracks"][elevator["id"]], sample["t"])
                    classes = shaft["look"].split()
                    where = (name, method, sample["t"], elevator["id"], shaft)
                    if piece is None or piece["kind"] != "move":
                        assert (shaft["way"], shaft["next"]) == (None, None) and "go" not in classes, where
                        continue
                    way = "up" if piece["target"] > piece["x0"] else "down"
                    assert "go" in classes and shaft["way"] == way, where
                    assert shaft["next"] == piece["target"], where
                    moving += 1
    assert moving >= 50, moving


@pytest.mark.slow
@slow_browser
def test_tc_web_34_a_scrubbed_moment_shows_the_same_stamps(browser_report: dict[str, Any]) -> None:
    """TC-WEB-34: scrubbed to a moment of the real race, from its start and from its end, both panels'
    stamps read the same: the page forgets the leader it showed before on every jump. The moments are
    those where the final leader leads by under LEAD_SWITCH_S (as shown), where history would show."""
    moments = browser_report["test"]["rescrub"]
    assert len(moments) == RESCRUB_MOMENTS
    for t, (from_start, from_end) in zip(moments, browser_report["rescrub"], strict=True):
        assert from_start == from_end, (t, from_start, from_end)


@pytest.mark.slow
@slow_browser
def test_tc_web_36_the_tour_caption_is_a_clear_bar_at_the_bottom(tmp_path: Path) -> None:
    """TC-WEB-36: with ?tour=1 (the video), every caption of web/tour.json, in Hebrew and in English, at
    1920x1080 and at 1280x720, stands in a bar at the bottom centre of the window: its type is about
    1.4 rem (never under 20 px), it holds at most two lines and nothing of it is cut, and it is below the
    sheet, so it hides no part of the race. Without ?tour=1 there is no caption (TC-WEB-24)."""
    tour = page.read_tour()
    assert tour is not None
    captions = {lang: [step["caption"][lang] for step in tour if "caption" in step] for lang in ("he", "en")}
    made = tmp_path / "tour page.html"
    page.make_page(all_stored(), stored_comparison(), None, made, tour=[tour[0]])
    ask = {"url": made.resolve().as_uri(), "sizes": CAPTION_SIZES, "captions": captions}
    done = subprocess.run(
        ["node", "-e", CAPTION_JS, json.dumps(ask)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=BROWSER_WAIT_S,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    seen: list[dict[str, Any]] = json.loads(done.stdout)
    assert len(seen) == len(CAPTION_SIZES) * (len(captions["he"]) + len(captions["en"]))
    for bar in seen:
        assert bar["font_px"] >= CAPTION_MIN_REM * bar["rem"] and bar["font_px"] >= CAPTION_MIN_PX, bar
        assert bar["lines"] <= CAPTION_LINES and not bar["cut"], bar
        assert abs((bar["left"] + bar["right"]) / 2.0 - bar["width"] / 2.0) <= CENTRE_PX, bar
        assert bar["left"] >= 0.0 and bar["right"] <= bar["width"], bar
        assert bar["bottom"] <= bar["height"] and bar["height"] - bar["bottom"] <= BOTTOM_PX, bar
        assert bar["top"] >= bar["sheet_bottom"], bar


if __name__ == "__main__":
    if sys.argv[1:] == ["--remake"]:
        remake_stored()
        print(f"written: {STORED_DIR}")
    else:
        print("write it as: python tests/test_page.py --remake")
