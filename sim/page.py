"""Makes the race page: ONE self-contained HTML file from web/ and the recordings of finished runs (PLAN D14).

make_page() reads web/template.html, web/style.css, web/app.js and the fonts of web/fonts/, and writes one
file that loads nothing from anywhere: the style, the script and the fonts are inside it (the fonts as
data: addresses, decision D29), and so are the runs, as one JSON block that the script reads. The page
only draws what the recordings say (PLAN M3). Standard library only. The engine never imports this file,
and nothing in sim/ imports anything from web/: web/ is read here as plain files.

The data block (format 1):
    {"format": 1, "recorded": null or {"date": "YYYY-MM-DD"}, "run_info": run-info.json or null,
     "comparison": comparison.json or null, "tour": a list of steps or null,
     "texts": web/texts.json and the comparison's texts, "first": the scenario the page opens on, or null
     for the first one,
     "scenarios": [{"name": ..., "title": {"he": ..., "en": ...}, "lobby": the lobby floor,
                    "runs": {"nearest_elevator": recording.json, "least_added_time": recording.json}}]}
Scenarios keep the order in which their first recording was given; inside a scenario the runs keep theirs.
The lobby is resolved here by the simulator's own rule (generator.lobby_of), so the page holds no rule of
the building. The comparison's lines are written here into the markup; their texts go into "texts": "b_" +
building (its title from the comparison set, scenarios/comparison_set.json) and the verdict sentence.
A step of the tour, for the video: {"at_s": real seconds from the start, and any of "scenario", "speed",
"time_s", "play", "select" (a request id), "caption": {"he": ..., "en": ...}}. The page plays it with
?tour=1 in its address (web/app.js); the video records that.

publish() turns a finished page into the recorded copy (docs/demo/index.html, PLAN D29); read_data() and
read_numbers() read a page file back, for the test that compares the recorded copy with a fresh run.

Not run on its own: the command line calls it. Its tests: python -m pytest tests/test_page.py
"""

import base64
import datetime
import json
import math
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from sim import generator, recording
from sim.model import Building
from sim.scenario import COMPARISON_SET

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

FORMAT = 1  # the format number of the data block; the page refuses any other
RECORDING_FORMAT = 1  # the only format of recording.json the page can draw (BUILD_SPEC section 10)
WEB_DIR = Path(__file__).resolve().parent.parent / "web"  # the page's sources
TEMPLATE_FILE = "template.html"  # the page's markup, with the three marks below
STYLE_FILE = "style.css"  # the page's look; its fonts are named as url("fonts/NAME.woff2")
SCRIPT_FILE = "app.js"  # the page's script
TEXTS_FILE = "texts.json"  # every text of the page, {key: [Hebrew, English]}, put into the data block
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
OPENING_SCENARIO = "office_morning"  # the race the page opens on when it holds it: the scenario of look A
CMP_MARK = "<!--@CMP-->"  # where the comparison's lines go, inside <ul id="cmp">
OURS = "least_added_time"  # the pair's own method: drawn solid ("m1"); any other method outlined ("m0")
OURS_PARKING = "least_added_time_parking"  # the pair's third method (D61), drawn solid too
VERDICT_KEY = "verdict_now"  # the text key of this page's verdict sentence, made here in both languages
LANGUAGES = ("he", "en")  # the page's languages, in the order of its texts
LRI = "\u2066"  # starts a left-to-right island inside Hebrew text (a number, a percent)
PDI = "\u2069"  # ends it
MINUS = "\u2212"  # the minus sign of a change
PERCENT = 100.0  # a share written in percent
CHECK = '<svg class="i ok" aria-hidden="true"><use href="#ok"/></svg>'  # beside the lower mean of a line
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")  # a number inside a Hebrew title, kept left to right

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
        "texts": json.loads(_read(TEXTS_FILE)),
        "first": None,
        "scenarios": group_runs(recordings),
    }
    if any(item["name"] == OPENING_SCENARIO for item in data["scenarios"]):
        data["first"] = OPENING_SCENARIO
    if recorded:
        data["recorded"] = {"date": _today()}
    table = comparison_html(data["comparison"], data["texts"])
    template = _read(TEMPLATE_FILE)
    if template.count(CMP_MARK) != 1:
        raise PageError(f"web/{TEMPLATE_FILE} must hold {CMP_MARK} exactly once")
    html = _filled(template.replace(CMP_MARK, table), _style(), _read(SCRIPT_FILE), json_for_html(data))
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
            title = dict(item["scenario"]["title"])
            found = {"name": name, "title": title, "lobby": lobby_floor(item["building"]), "runs": {}}
            scenarios.append(found)
        if method in found["runs"]:
            raise PageError(f'the scenario "{name}" with the method "{method}" was given twice')
        found["runs"][method] = item
    return scenarios


def lobby_floor(building: Mapping[str, Any]) -> int:
    """Returns the lobby floor of a recording's building by the simulator's own rule (generator.lobby_of):
    its lobby_floor, else the lowest floor at or above 0, else the lowest floor.

    building: the "building" block of a recording.json ({"name", "floors", "lobby_floor"}).
    """
    place = Building(
        str(building["name"]), tuple(building["floors"]), recording.building_lobby(dict(building)), ()
    )
    return generator.lobby_of(place)


def building_titles(path: Path = COMPARISON_SET) -> dict[str, dict[str, str]]:
    """Returns the titles of the comparison set's buildings, {building: {"he": ..., "en": ...}}, so that the
    page names "Office tower" where comparison.json says "ariel_tower".

    path: the comparison set. A file that is missing or not of that shape gives {} (the page then shows
    the building's own name from the table).
    """
    try:
        definition = json.loads(Path(path).read_text(encoding="utf-8"))
        return {str(item["building"]): dict(item["title"]) for item in definition["buildings"]}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def comparison_html(table: Mapping[str, Any] | None, texts: dict[str, list[str]]) -> str:
    """Returns the comparison's lines for <ul id="cmp">, made once here because the table does not change
    while the page plays: per building (by its title) a head line with each method's bubble, then per
    kind of traffic each method's mean total time over a bar, a check mark beside the lower mean, and the
    best method's change against the other in percent. A missing mean is a dash.

    table: the content of comparison.json, or None. texts: the page's texts, {key: [Hebrew, English]};
    the keys this table needs are added to it: "b_" + building (its title from the comparison set, else
    its name; the numbers of the Hebrew title kept left to right), "p_" + profile when the page has no
    name for it, and VERDICT_KEY (the verdict sentence, naming the best method; "no comparison table"
    when the table has no methods, rows or verdict).
    Returns "" for no usable table.
    """
    if table is None or not table.get("methods") or not table.get("rows") or not table.get("verdict"):
        texts[VERDICT_KEY] = texts["noCmp"]
        return ""
    methods = list(table["methods"])
    verdict = table["verdict"]
    best = verdict.get("best") if verdict.get("best") in methods else methods[-1]
    numbers = (verdict.get("best_not_worse_on"), verdict.get("profiles"))
    texts[VERDICT_KEY] = [
        _filled_text(texts["verdict"][k], [texts.get("m_" + best, [best, best])[k], *numbers])
        for k in range(2)
    ]
    titles = building_titles()
    heads = "".join(f'<span><b class="bub mk n {_mark(m)}">{k + 1}</b></span>' for k, m in enumerate(methods))
    lines: list[str] = []
    for index, row in enumerate(table["rows"]):
        building = str(row["building"])
        if index == 0 or building != table["rows"][index - 1]["building"]:
            names = [titles.get(building, {}).get(lang, building) for lang in LANGUAGES]
            hebrew = NUMBER.sub(lambda found: LRI + found.group(0) + PDI, names[0])
            texts["b_" + building] = [hebrew, names[1]]
            lines.append(f'<li class="q"><span data-t="b_{_esc(building)}"></span>{heads}<span></span></li>')
        texts.setdefault("p_" + str(row["profile"]), [str(row["profile"])] * 2)
        lines.append(_comparison_line(row, methods, best))
    return "".join(lines)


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


def _comparison_line(row: Mapping[str, Any], methods: list[str], best: str) -> str:
    """Returns one line of the comparison: the kind of traffic, each method's mean total time (one
    decimal, a dash when missing) with a check mark on the lower mean and a bar (the longer mean of the
    line fills it), then the best method's change against the other ("−37%"; "" without two means).
    row: a row of comparison.json. methods: the table's methods. best: the best method.
    """
    means = [row["mean_total_s"].get(method) for method in methods]
    known = [mean for mean in means if mean is not None]
    top = max(known, default=0.0)
    line = f'<li data-row><span data-t="p_{_esc(str(row["profile"]))}"></span>'
    for method, mean in zip(methods, means, strict=True):
        check = CHECK + " " if len(known) == len(methods) and mean == min(known) else ""
        width = 0.0 if mean is None or top <= 0 else mean * PERCENT / top
        shown = "\u2013" if mean is None else f"{mean:.1f}"
        bar = f'<i class="bar {_mark(method)}" style="--w:{width:.1f}%"></i>'
        line += f'<span><b class="n">{check}{shown}</b>{bar}</span>'
    gain = ""
    baseline = methods[0]  # comparison.json lists the simple method first (BUILD_SPEC 10)
    if best != baseline and row["mean_total_s"].get(best) is not None and row["mean_total_s"].get(baseline):
        change = math.floor((row["mean_total_s"][best] / row["mean_total_s"][baseline] - 1.0) * PERCENT + 0.5)
        gain = (MINUS if change < 0 else "+") + f"{abs(change)}%"
    return line + f'<span class="n gain">{gain}</span></li>'


def _mark(method: str) -> str:
    """Returns the class of a method's code: "m1" (solid) for the pair's own method, else "m0" (outlined)."""
    return "m1" if method in (OURS, OURS_PARKING) else "m0"


def _esc(text: str) -> str:
    """Returns text safe inside HTML, also inside a quoted attribute. text: a name from the data."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _filled_text(text: str, values: list[Any]) -> str:
    """Returns a text of the page with each {} replaced by the next value as a left-to-right island, as the
    page's script does. text: one language's text. values: what goes into the {} marks, in order."""
    for value in values:
        text = text.replace("{}", LRI + str(value) + PDI, 1)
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
