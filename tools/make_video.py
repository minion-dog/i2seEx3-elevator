"""Makes the video of the hand-in (PLAN M5): under one minute, recorded from the real race page, so it can
be made again after any change.

What it does:
1. Runs `python -m sim compare` and `python -m sim demo` into a temporary folder, so the page holds every
   race and the comparison; or takes a page given with --page, which must hold web/tour.json as its
   tour (python -m sim page puts it in).
2. Opens the page with ?tour=1 in headless Chromium through Playwright for Node, and records it at
   1920x1080 (Playwright's recordVideo) while the page plays the tour (web/tour.json, see sim/page.py).
3. Cuts the recording from the tour's first caption to its end step and writes docs/video/ex3-demo.mp4
   with ffmpeg (H.264, yuv420p, no sound). While no clip of the real board is in the video, the last beat
   carries a quiet line "real-board run pending" (PLAN M5), drawn by ffmpeg, not by the page.
4. Writes docs/video/captions.he.srt: one cue per beat (who, what was asked, the approach, how to run,
   the result) with the tour's Hebrew captions and times.
5. Prints the measured length (ffprobe) and the size.

A step of web/tour.json may also say "beat" (1 to 5, for the caption file) and "end": true (the last step:
the video's length); the page does nothing with either.
Needs: Node with the playwright package and its Chromium, ffmpeg and ffprobe (the build machine has them;
Playwright for Python is not a dependency of this project, BUILD_SPEC section 1 rule 11).

Run: python tools/make_video.py [--page PAGE.html]
Its tests: python -m pytest tests/test_video.py
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
TOUR_FILE = REPO_ROOT / "web" / "tour.json"  # the script of the video, played by the page with ?tour=1
VIDEO_DIR = REPO_ROOT / "docs" / "video"
VIDEO_FILE = VIDEO_DIR / "ex3-demo.mp4"
CAPTIONS_FILE = VIDEO_DIR / "captions.he.srt"
WIDTH = 1920  # the page's window and the video's frame, pixels
HEIGHT = 1080
FPS = 30  # frames per second of the video
ENCODING = "-an -c:v libx264 -preset slow -crf 24 -pix_fmt yuv420p -movflags +faststart"  # H.264, no sound;
# crf 24 keeps the text sharp and a minute of this page well under 8 MB; yuv420p plays everywhere
BOARD_CLIP_DONE = False  # set True once a clip of the real board is in the video: the note then goes
NOTE = "הרצה על לוח אמיתי: ממתינה"  # "real-board run pending", shown quietly in the last beat (PLAN M5)
# The note's look: small and muted, in the empty middle of the top bar (clear of every building, as the
# last beat shows a 20-floor race); Hebrew shaped right to left
NOTE_LOOK = "text_shaping=1:font='DejaVu Sans':fontsize=24:fontcolor=0x9fb3cc:x=730-text_w:y=28"
LAST_BEAT = 5  # the result: the beat that carries the note
WAIT_S = 900.0  # the longest one step (the comparison, the recording, ffmpeg) may take, seconds
# The recorder, run by Node: opens the page, waits for the tour's first caption, records to its end.
RECORDER = """
const { chromium } = require("playwright");
const ask = JSON.parse(process.argv[1]);
(async () => {
  const browser = await chromium.launch();
  const size = { width: ask.width, height: ask.height };
  const context = await browser.newContext({ viewport: size, recordVideo: { dir: ask.dir, size: size } });
  const page = await context.newPage();
  const errors = [];
  page.on("console", (line) => { if (line.type() === "error") { errors.push(line.text()); } });
  page.on("pageerror", (error) => errors.push(String(error)));
  const opened = Date.now();
  await page.goto(ask.url);
  await page.waitForSelector("#cap:not([hidden])");
  const lead = (Date.now() - opened) / 1000;
  await page.waitForTimeout(ask.length_s * 1000 + 1000);
  const video = page.video();
  await context.close();
  await browser.close();
  console.log(JSON.stringify({ lead_s: lead, video: await video.path(), errors: errors }));
})();
"""

# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


def video_length(steps: list[dict[str, Any]]) -> float:
    """Returns the video's length: the time of the tour's end step, seconds.

    steps: the tour. Raises ValueError when no step says "end": true.
    """
    for step in steps:
        if step.get("end") is True:
            return float(step["at_s"])
    raise ValueError('the tour needs a last step with "end": true, the length of the video')


def captions_srt(steps: list[dict[str, Any]]) -> str:
    """Returns the caption file: one cue per beat, from its first step to the next beat's first step (the
    last beat to the end step), holding the beat's Hebrew captions, one per line.

    steps: the tour, in order of time. Raises ValueError as video_length does.
    """
    starts: dict[int, float] = {}
    lines: dict[int, list[str]] = {}
    for step in steps:
        if "beat" in step:
            starts.setdefault(int(step["beat"]), float(step["at_s"]))
            lines.setdefault(int(step["beat"]), []).append(step["caption"]["he"])
    beats = list(starts)
    ends = [starts[beat] for beat in beats[1:]] + [video_length(steps)]
    cues = []
    for number, beat in enumerate(beats, start=1):
        cues.append(f"{number}\n{_srt_time(starts[beat])} --> {_srt_time(ends[number - 1])}\n")
        cues[-1] += "\n".join(lines[beat]) + "\n"
    return "\n".join(cues)


def measured_length(video: Path) -> float:
    """Returns a video's length in seconds as ffprobe measures it. video: the file."""
    words = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)]
    return float(subprocess.run(words, capture_output=True, text=True, check=True).stdout)


def main(argv: list[str] | None = None) -> int:
    """Makes the video and the caption file; returns 0, or 1 when the page showed an error."""
    parser = argparse.ArgumentParser(description="Makes docs/video/ex3-demo.mp4 from the race page.")
    parser.add_argument("--page", type=Path, default=None, help="a race page that holds web/tour.json")
    arguments = parser.parse_args(argv)
    steps = json.loads(TOUR_FILE.read_text(encoding="utf-8"))
    length = video_length(steps)
    with tempfile.TemporaryDirectory() as folder:
        made = arguments.page or _demo_page(Path(folder))
        url = made.resolve().as_uri() + "?tour=1"
        ask = {"url": url, "dir": folder, "width": WIDTH, "height": HEIGHT, "length_s": length}
        done = _run(["node", "-e", RECORDER, json.dumps(ask)])
        report = json.loads(done.strip().splitlines()[-1])
        if report["errors"]:
            print("The page showed errors:", *report["errors"], sep="\n  ")
            return 1
        last = [float(step["at_s"]) for step in steps if step.get("beat") == LAST_BEAT]
        note_s = None if BOARD_CLIP_DONE else last[0]
        _encode(Path(report["video"]), float(report["lead_s"]), length, note_s, Path(folder))
    CAPTIONS_FILE.write_text(captions_srt(steps), encoding="utf-8", newline="\n")
    print(f"Video: {VIDEO_FILE} ({measured_length(VIDEO_FILE):.2f} s, {VIDEO_FILE.stat().st_size:,} bytes)")
    print(f"Captions: {CAPTIONS_FILE}")
    return 0


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def _srt_time(seconds: float) -> str:
    """Returns a time as SRT writes it, HH:MM:SS,mmm. seconds: 0 or more."""
    millis = int(seconds * 1000.0 + 0.5)
    return f"{millis // 3600000:02d}:{millis // 60000 % 60:02d}:{millis // 1000 % 60:02d},{millis % 1000:03d}"


def _run(words: list[str]) -> str:
    """Runs a command from the repo root and returns what it printed; stops the tool when it fails."""
    done = subprocess.run(words, cwd=REPO_ROOT, capture_output=True, text=True, timeout=WAIT_S, check=False)
    if done.returncode != 0:
        raise SystemExit(f"{' '.join(words[:3])} failed:\n{done.stdout}{done.stderr}")
    return done.stdout


def _demo_page(out: Path) -> Path:
    """Runs the comparison and the demo into a folder and returns the race page they made there."""
    _run([sys.executable, "-m", "sim", "compare", "--out", str(out)])
    _run([sys.executable, "-m", "sim", "demo", "--no-browser", "--out", str(out)])
    return out / "demo.html"


def _encode(recording: Path, lead_s: float, length_s: float, note_s: float | None, folder: Path) -> None:
    """Writes VIDEO_FILE: the recording from lead_s on, length_s long, H.264 yuv420p, no sound, with the
    board note from note_s on (None: no note). folder: where the note's text file is written."""
    look = f"fps={FPS}"
    if note_s is not None:
        (folder / "note.txt").write_text(NOTE, encoding="utf-8")
        look += f",drawtext=textfile={folder / 'note.txt'}:{NOTE_LOOK}:enable='gte(t,{note_s})'"
    VIDEO_DIR.mkdir(parents=True, exist_ok=True)
    cut = f"ffmpeg -v error -y -ss {lead_s:.3f} -t {length_s:.3f}".split()  # -ss and -t cut the input
    _run([*cut, "-i", str(recording), "-vf", look, *ENCODING.split(), str(VIDEO_FILE)])


if __name__ == "__main__":
    sys.exit(main())
