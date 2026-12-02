"""Tests of the video (PLAN M5): the tour script web/tour.json, the caption file and the stored video that
tools/make_video.py makes from the real race page.

- TC-VID-1: docs/video/captions.he.srt holds the five beats in order (who, what was asked, the approach,
  how to run, the result), each with the Hebrew captions of the tour, and its last time is at most 60 s.
- TC-VID-2: the stored video docs/video/ex3-demo.mp4 is at most 60 s long as ffprobe measures it,
  1920x1080, H.264 in yuv420p, without sound, and at most 8 MB (skipped without ffprobe).
- TC-VID-3: the tour parses; its steps keep their order in time; the five beats come in order, each with
  a Hebrew and an English caption; it ends by 60 s; every scenario, time and request it names exists in
  a fresh run of that scenario.
- TC-VID-4: every number in the result's captions is a number of the comparison in the recorded page
  (docs/demo/index.html): a mean total time, a left-behind total, the scenario count, the verdict.
- TC-VID-5: the page that `python -m sim page` makes holds web/tour.json in its data block under "tour".
- TC-VID-6: the caption file is made from the tour as asked: one cue per beat, from its first step to the
  next beat (the last one to the end step), SRT times; a tour without an end step is refused.

Run: python -m pytest tests/test_video.py
"""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from sim import page
from tools import make_video

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
TOUR = REPO_ROOT / "web" / "tour.json"
VIDEO = REPO_ROOT / "docs" / "video" / "ex3-demo.mp4"
CAPTIONS = REPO_ROOT / "docs" / "video" / "captions.he.srt"
RECORDED_PAGE = REPO_ROOT / "docs" / "demo" / "index.html"
SCENARIOS = REPO_ROOT / "scenarios"
MAX_LENGTH_S = 60.0  # the video is under one minute (PLAN M5)
MAX_BYTES = 8 * 1024 * 1024  # the video stays small enough to hand in and to keep in the repo
BEATS = 5  # who, what was asked, the approach, how to run, the result (PLAN M5)
RESULT_BEAT = 5  # the beat that gives the comparison's numbers
SIZE = (1920, 1080)  # the video's frame, pixels
METHODS = ("nearest_elevator", "least_added_time")
COMMAND_WAIT_S = 120.0  # the longest one command of these tests may take, seconds
SRT_TIME = re.compile(r"^(\d\d):(\d\d):(\d\d),(\d\d\d)$")  # an SRT time, HH:MM:SS,mmm
DECIMAL = re.compile(r"\d+\.\d")  # a mean total time written with one decimal
WHOLE = re.compile(r"(?<![\d.])\d+(?![\d.])")  # a whole number that is not part of a decimal


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def tour_steps() -> list[dict[str, Any]]:
    """Returns the steps of web/tour.json."""
    steps: list[dict[str, Any]] = json.loads(TOUR.read_text(encoding="utf-8"))
    return steps


def captions_of(beat: int) -> list[dict[str, str]]:
    """Returns the captions of one beat of the tour, in order. beat: 1 to 5."""
    return [step["caption"] for step in tour_steps() if step.get("beat") == beat and "caption" in step]


def srt_seconds(text: str) -> float:
    """Returns an SRT time in seconds. text: HH:MM:SS,mmm. Fails the test on another shape."""
    found = SRT_TIME.match(text.strip())
    assert found is not None, f"not an SRT time: {text}"
    hours, minutes, seconds, millis = (int(part) for part in found.groups())
    return hours * 3600.0 + minutes * 60.0 + seconds + millis / 1000.0


def srt_cues(text: str) -> list[tuple[float, float, str]]:
    """Returns the cues of an SRT file: (start s, end s, text). text: the file's content."""
    cues: list[tuple[float, float, str]] = []
    for block in text.strip().split("\n\n"):
        lines = block.strip().splitlines()
        start, end = lines[1].split(" --> ")
        cues.append((srt_seconds(start), srt_seconds(end), "\n".join(lines[2:])))
    return cues


def run_sim(arguments: list[str], out: Path) -> None:
    """Runs `python -m sim` with the given words, its default output in out; fails on an error.

    arguments: the words after `python -m sim`. out: a folder of the test.
    """
    settings = dict(os.environ)
    settings["EX3_OUT"] = str(out)
    done = subprocess.run(
        [sys.executable, "-m", "sim", *arguments],
        cwd=REPO_ROOT,
        env=settings,
        capture_output=True,
        text=True,
        timeout=COMMAND_WAIT_S,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr


def ffprobe(path: Path) -> dict[str, Any]:
    """Returns what ffprobe reads from a video file: its format and streams. path: the file."""
    done = subprocess.run(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        timeout=COMMAND_WAIT_S,
        check=True,
    )
    found: dict[str, Any] = json.loads(done.stdout)
    return found


@pytest.fixture(scope="module")
def tour_page(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Returns an output folder with fresh runs of every scenario the tour names (both methods, with
    their explanations) and the race page made from them by `python -m sim page`."""
    out = tmp_path_factory.mktemp("tour")
    for name in sorted({str(step["scenario"]) for step in tour_steps() if "scenario" in step}):
        for method in METHODS:
            folder = out / name / method
            run_sim(
                [
                    "run",
                    "--scenario",
                    name,
                    "--method",
                    method,
                    "--allocator",
                    "twin",
                    "--explain",
                    "--out",
                    str(folder),
                ],
                out,
            )
    run_sim(["page", "--out", str(out)], out)
    return out


# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


def test_tc_vid_1_the_captions_hold_the_five_beats() -> None:
    """TC-VID-1: the caption file holds the five beats in order, each with the Hebrew captions of the
    tour, and its last time is at most 60 s."""
    cues = srt_cues(CAPTIONS.read_text(encoding="utf-8"))
    assert len(cues) == BEATS
    for beat, (start, end, text) in enumerate(cues, start=1):
        assert text == "\n".join(caption["he"] for caption in captions_of(beat))
        assert start < end
    assert cues[-1][1] <= MAX_LENGTH_S
    starts = [cue[0] for cue in cues]
    assert starts == sorted(starts)


@pytest.mark.skipif(shutil.which("ffprobe") is None, reason="ffprobe is not installed here")
def test_tc_vid_2_the_stored_video_is_under_a_minute() -> None:
    """TC-VID-2: the stored video is at most 60 s long as ffprobe measures it, 1920x1080, H.264 in
    yuv420p, without sound, and at most 8 MB."""
    found = ffprobe(VIDEO)
    assert float(found["format"]["duration"]) <= MAX_LENGTH_S
    assert make_video.measured_length(VIDEO) <= MAX_LENGTH_S
    kinds = [stream["codec_type"] for stream in found["streams"]]
    assert kinds == ["video"]
    stream = found["streams"][0]
    assert (stream["width"], stream["height"]) == SIZE
    assert stream["codec_name"] == "h264"
    assert stream["pix_fmt"] == "yuv420p"
    assert VIDEO.stat().st_size <= MAX_BYTES


def test_tc_vid_3_the_tour_names_what_exists(tour_page: Path) -> None:
    """TC-VID-3: the tour parses; its steps keep their order in time; the five beats come in order, each
    with a Hebrew and an English caption; it ends by 60 s; every scenario, time and request it names
    exists in a fresh run of that scenario."""
    steps = tour_steps()
    times = [float(step["at_s"]) for step in steps]
    assert times == sorted(times)
    assert times[0] == 0.0
    beats = [int(step["beat"]) for step in steps if "beat" in step]
    assert beats == sorted(beats)
    assert sorted(set(beats)) == list(range(1, BEATS + 1))
    for beat in range(1, BEATS + 1):
        captions = captions_of(beat)
        assert len(captions) >= 1
        assert all(caption["he"].strip() and caption["en"].strip() for caption in captions)
    assert make_video.video_length(steps) <= MAX_LENGTH_S
    assert "scenario" in steps[0]
    current: dict[str, Any] = {}
    for step in steps:
        if "scenario" in step:
            assert (SCENARIOS / f"{step['scenario']}.scenario.json").is_file()
            run = json.loads(
                (tour_page / step["scenario"] / METHODS[1] / "recording.json").read_text("utf-8")
            )
            current = run
        if "time_s" in step:
            assert 0.0 <= float(step["time_s"]) <= float(current["end_time_s"])
        if step.get("select") is not None:
            ids = {str(rider["id"]) for rider in current["passengers"]}
            assert step["select"] in ids


def test_tc_vid_4_the_result_numbers_are_the_comparison() -> None:
    """TC-VID-4: every number in the result's captions is a number of the comparison in the recorded
    page: a mean total time, a left-behind total, the scenario count or the verdict's counts."""
    comparison = page.read_data(RECORDED_PAGE)["comparison"]
    means = set()
    wholes = {int(comparison["verdict"]["profiles"]), int(comparison["verdict"]["best_not_worse_on"])}
    scenarios = 0
    for row in comparison["rows"]:
        scenarios += int(row["seeds"])
        for method in comparison["methods"]:
            means.add(f"{row['mean_total_s'][method]:.1f}")
    wholes.add(scenarios)
    for method in comparison["methods"]:
        wholes.add(sum(int(row["left_behind"][method]) for row in comparison["rows"]))
    for caption in captions_of(RESULT_BEAT):
        for language in ("he", "en"):
            for number in DECIMAL.findall(caption[language]):
                assert number in means, f"{number} is not a mean total time of the comparison"
            for number in WHOLE.findall(caption[language]):
                assert int(number) in wholes, f"{number} is not a count of the comparison"


def test_tc_vid_5_the_page_holds_the_tour(tour_page: Path) -> None:
    """TC-VID-5: the page that `python -m sim page` makes holds web/tour.json under "tour"."""
    assert page.read_tour() == tour_steps()
    assert page.read_data(tour_page / "demo.html")["tour"] == tour_steps()


def test_tc_vid_6_the_captions_are_made_from_the_tour() -> None:
    """TC-VID-6: one cue per beat, from its first step to the next beat (the last one to the end step),
    in SRT times; a tour without an end step is refused."""
    steps: list[dict[str, Any]] = [
        {"at_s": 0.0, "beat": 1, "caption": {"he": "a", "en": "A"}},
        {"at_s": 7.5, "beat": 2, "caption": {"he": "b", "en": "B"}},
        {"at_s": 9.0, "beat": 2, "caption": {"he": "c", "en": "C"}},
        {"at_s": 61.25, "end": True},
    ]
    text = make_video.captions_srt(steps)
    assert text == ("1\n00:00:00,000 --> 00:00:07,500\na\n\n2\n00:00:07,500 --> 00:01:01,250\nb\nc\n")
    assert make_video.video_length(steps) == 61.25
    with pytest.raises(ValueError, match="end"):
        make_video.video_length(steps[:-1])
