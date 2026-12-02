"""Makes the race page: ONE self-contained HTML file from web/ and the recordings of finished runs (PLAN D14).

make_page() reads web/template.html, web/style.css, web/app.js and the fonts of web/fonts/, and writes one
file that loads nothing from anywhere: the style, the script and the fonts are inside it (the fonts as
data: addresses, decision D29), and so are the runs, as one JSON block that the script reads. The page
only draws what the recordings say (PLAN M3). Standard library only. The engine never imports this file,
and nothing in sim/ imports anything from web/: web/ is read here as plain files.

The data block (format 1):
    {"format": 1, "recorded": null or {"date": "YYYY-MM-DD"}, "run_info": run-info.json or null,
     "comparison": comparison.json or null, "tour": a list of steps or null,
     "scenarios": [{"name": ..., "title": {"he": ..., "en": ...},
                    "runs": {"nearest_elevator": recording.json, "least_added_time": recording.json}}]}
Scenarios keep the order in which their first recording was given; inside a scenario the runs keep theirs.
A step of the tour (played with ?tour=1, for the video): {"at_s": real seconds from the start, and any of
"scenario", "speed", "time_s", "play", "select" (a request id), "caption": {"he": ..., "en": ...}}.

publish() turns a finished page into the recorded copy (docs/demo/index.html, PLAN D29); read_data() and
read_numbers() read a page file back, for the test that compares the recorded copy with a fresh run.

Not run on its own: the command line calls it. Its tests: python -m pytest tests/test_page.py
"""

import base64
import datetime
import json
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

FORMAT = 1  # the format number of the data block; the page refuses any other
RECORDING_FORMAT = 1  # the only format of recording.json the page can draw (BUILD_SPEC section 10)
WEB_DIR = Path(__file__).resolve().parent.parent / "web"  # the page's sources
TEMPLATE_FILE = "template.html"  # the page's markup, with the three marks below
STYLE_FILE = "style.css"  # the page's look; its fonts are named as url("fonts/NAME.woff2")
SCRIPT_FILE = "app.js"  # the page's script
FONTS_DIR = "fonts"  # the font files, with their licence texts
STYLE_MARK = "<!--@STYLE-->"  # where the style goes, in the head
DATA_MARK = "<!--@DATA-->"  # where the data goes, inside <script type="application/json" id="data">
SCRIPT_MARK = "<!--@SCRIPT-->"  # where the script goes, at the end of the body
FONT_URL = re.compile(r'url\("fonts/([A-Za-z0-9_.-]+\.woff2)"\)')  # a font named by style.css
CHARSET_LINE = '<meta charset="utf-8">'  # must be within the first CHARSET_BYTES bytes of the page
CHARSET_BYTES = 1024  # the HTML standard's limit for the charset declaration
JSON_ESCAPES = (  # characters that could end the data block early, written as JSON escapes instead
    ("<", "\\u003c"),
    (">", "\\u003e"),
    ("&", "\\u0026"),
    (" ", "\\u2028"),
    (" ", "\\u2029"),
)
RAW_TEXT_ENDS = ("</script", "</style", "<!--")  # none of these may stand inside the inlined style or script
DATA_BLOCK = re.compile(r'(<script type="application/json" id="data">)(.*?)(</script>)', re.DOTALL)  # data
RECORDING_FILE = "recording.json"  # one run, in out/<scenario>/<method>/ (BUILD_SPEC section 10)
RUN_INFO_FILE = "run-info.json"  # names the runs of a demo, in their order
TOUR_FILE = WEB_DIR / "tour.json"  # the tour of the video, when it is written

# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


class PageError(ValueError):
    """The page cannot be made: a recording of another format, one run given twice, a broken web/ file."""


def make_page(
    recordings: Iterable[Any],
    comparison: Mapping[str, Any] | None,
    run_info: Mapping[str, Any] | None,
    out_path: Path | str,
    recorded: bool = False,
    tour: Iterable[Mapping[str, Any]] | None = None,
) -> None:
    """Writes the race page: one self-contained HTML file (UTF-8, Unix line ends).

    recordings: finished runs, each the content of a recording.json (a dict) or a sim.recording.Recording.
    comparison: the content of out/comparison.json, or None. run_info: the content of out/run-info.json,
    or None. out_path: the file to write; its folder is made when it does not exist.
    recorded: True for the recorded page of the repo: the page then says on top that it is a recorded run
    made on the build machine, and when (today's date, UTC).
    tour: the steps of the tour (see the file header), or None for no tour.
    Raises PageError for a recording that is not of format 1, a scenario and method given twice, a tour
    step with no time, and a web/ file that cannot be inlined; OSError when a file cannot be read or written.
    The recordings given are not changed.
    """
    steps = None if tour is None else [dict(step) for step in tour]
    for step in steps or []:
        if not isinstance(step.get("at_s"), (int, float)):
            raise PageError('every step of the tour needs "at_s", the second at which it plays')
    data: dict[str, Any] = {
        "format": FORMAT,
        "recorded": None,
        "run_info": None if run_info is None else dict(run_info),
        "comparison": None if comparison is None else dict(comparison),
        "tour": steps,
        "scenarios": group_runs(recordings),
    }
    if recorded:
        data["recorded"] = {"date": _today()}
    html = _filled(_read(TEMPLATE_FILE), _style(), _read(SCRIPT_FILE), json_for_html(data))
    if CHARSET_LINE not in html.encode("utf-8")[:CHARSET_BYTES].decode("utf-8", "ignore"):
        raise PageError(
            f"web/{TEMPLATE_FILE}: the charset line is not within the first {CHARSET_BYTES} bytes"
        )
    _write(Path(out_path), html)


def publish(page_path: Path | str, target: Path | str) -> None:
    """Writes the recorded copy of a finished page (docs/demo/index.html): the same page, whose data now
    says that it is a recorded run made on the build machine today (UTC), so the page says so on top.

    page_path: a page that make_page wrote. target: the copy to write; its folder is made when needed.
    Raises PageError when the file has no data block; OSError when a file cannot be read or written.
    """
    html = Path(page_path).read_text(encoding="utf-8")
    data = read_data(page_path)
    data["recorded"] = {"date": _today()}
    block = json_for_html(data)
    _write(Path(target), DATA_BLOCK.sub(lambda found: found.group(1) + block + found.group(3), html, count=1))


def read_data(page_path: Path | str) -> dict[str, Any]:
    """Returns the data block of a page file, parsed. page_path: the page.
    Raises PageError when the file has no data block of this format."""
    found = DATA_BLOCK.search(Path(page_path).read_text(encoding="utf-8"))
    if found is None:
        raise PageError(f"{page_path} is not a race page: it has no data block")
    data: dict[str, Any] = json.loads(found.group(2))
    if data.get("format") != FORMAT:
        raise PageError(f"{page_path} holds data of another format")
    return data


def read_numbers(page_path: Path | str) -> dict[str, dict[str, Any]]:
    """Returns the numbers of every run inside a page file: {scenario: {method: its metrics block}}.
    page_path: the page. Raises PageError as read_data does."""
    numbers: dict[str, dict[str, Any]] = {}
    for scenario in read_data(page_path)["scenarios"]:
        numbers[scenario["name"]] = {method: run["metrics"] for method, run in scenario["runs"].items()}
    return numbers


def recordings_in(folder: Path | str) -> list[dict[str, Any]]:
    """Returns the recordings of an output folder (<scenario>/<method>/recording.json): first those that
    its run-info.json names, in that order (the demo's), then any other in the order of their paths.
    folder: the output folder, usually out/. Raises OSError or ValueError for a file that cannot be read.
    """
    root = Path(folder)
    found = sorted(root.glob("*/*/" + RECORDING_FILE))
    named: list[Path] = []
    if (root / RUN_INFO_FILE).is_file():
        for run in json.loads((root / RUN_INFO_FILE).read_text(encoding="utf-8")).get("runs", []):
            named.append(root / run["folder"] / RECORDING_FILE)
    ordered = [path for path in named if path in found] + [path for path in found if path not in named]
    return [json.loads(path.read_text(encoding="utf-8")) for path in ordered]


def read_tour() -> list[dict[str, Any]] | None:
    """Returns the tour of the video (web/tour.json), or None while it is not written."""
    if not TOUR_FILE.is_file():
        return None
    steps: list[dict[str, Any]] = json.loads(TOUR_FILE.read_text(encoding="utf-8"))
    return steps


def group_runs(recordings: Iterable[Any]) -> list[dict[str, Any]]:
    """Returns the scenarios of the data block: the runs grouped by scenario name, then by method.

    recordings: recording.json contents or Recording objects, in any order.
    Raises PageError for a recording that is not of format 1 and for a scenario and method given twice.
    """
    scenarios: list[dict[str, Any]] = []
    for given in recordings:
        item = given.to_json() if hasattr(given, "to_json") else given
        if not isinstance(item, Mapping) or item.get("format") != RECORDING_FORMAT:
            raise PageError(f"a recording that is not of format {RECORDING_FORMAT} cannot be drawn")
        name = item["scenario"]["name"]
        method = item["method"]
        found = None
        for scenario in scenarios:
            if scenario["name"] == name:
                found = scenario
        if found is None:
            found = {"name": name, "title": dict(item["scenario"]["title"]), "runs": {}}
            scenarios.append(found)
        if method in found["runs"]:
            raise PageError(f'the scenario "{name}" with the method "{method}" was given twice')
        found["runs"][method] = item
    return scenarios


def json_for_html(data: Any) -> str:
    """Returns data as JSON that is safe inside a <script> element of an HTML page.

    data: plain JSON data. A "</script>" or "<!--" inside a string cannot end the element: every <, >
    and & is written as a JSON escape, and so are the two line separators that old JavaScript refuses.
    Raises ValueError for a number that JSON cannot hold (NaN, infinity).
    """
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    for plain, escaped in JSON_ESCAPES:
        text = text.replace(plain, escaped)
    return text


def font_files() -> list[str]:
    """Returns the font files that style.css names, in the order it names them (each once)."""
    names: list[str] = []
    for found in FONT_URL.finditer(_read(STYLE_FILE)):
        if found.group(1) not in names:
            names.append(found.group(1))
    return names


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def _today() -> str:
    """Returns today's date in UTC as YYYY-MM-DD: the date of a recorded copy."""
    return datetime.datetime.now(datetime.timezone.utc).date().isoformat()


def _write(target: Path, html: str) -> None:
    """Writes a page as UTF-8 with Unix line ends, making its folder. target: the file. html: the page."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "w", encoding="utf-8", newline="\n") as file:
        file.write(html)


def _read(name: str) -> str:
    """Returns the text of one file of web/. name: its name. Raises OSError when it cannot be read."""
    return (WEB_DIR / name).read_text(encoding="utf-8")


def _style() -> str:
    """Returns style.css with every font file put inside it as a data: address (D29).

    Raises PageError for a font that web/fonts/ does not hold.
    """
    text = _read(STYLE_FILE)
    for name in font_files():
        path = WEB_DIR / FONTS_DIR / name
        if not path.is_file():
            raise PageError(f"web/{STYLE_FILE} names the font {name}, which web/{FONTS_DIR}/ does not hold")
        encoded = base64.b64encode(path.read_bytes()).decode("ascii")
        text = text.replace(f'url("fonts/{name}")', f"url(data:font/woff2;base64,{encoded})")
    return text


def _filled(template: str, style: str, script: str, data: str) -> str:
    """Returns the template with the style, the script and the data in their places.

    template: web/template.html. style, script: the inlined CSS and JavaScript. data: the JSON block.
    The data goes in last, so nothing inside it is ever read as a mark.
    Raises PageError when a mark is not there exactly once, or when the style or the script holds text
    that would end its element early.
    """
    for mark in (STYLE_MARK, SCRIPT_MARK, DATA_MARK):
        if template.count(mark) != 1:
            raise PageError(f"web/{TEMPLATE_FILE} must hold {mark} exactly once")
    for name, text in ((STYLE_FILE, style), (SCRIPT_FILE, script)):
        for end in RAW_TEXT_ENDS:
            if end in text.lower():
                raise PageError(f'web/{name} holds "{end}", which would end its element in the page')
    page = template.replace(STYLE_MARK, "<style>\n" + style + "</style>")
    page = page.replace(SCRIPT_MARK, "<script>\n" + script + "</script>")
    return page.replace(DATA_MARK, data)
