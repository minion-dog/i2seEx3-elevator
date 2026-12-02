"""Embeds the fonts and a fresh Hebrew still of the race page into docs/slides/slides.html, then prints the
slides to docs/slides/slides.pdf with headless Chromium (one 16:9 page per slide).

Why: the slides must open offline as one file, in the race page's own fonts, and the still must show the
recorded page as it is now. Every embedded file is marked in the HTML by the word "from" and its source
on the same line ("race-page-he" is the still made here), so the HTML stays the one source to edit.

Needs Node with the playwright package (as the page tests do). The still is made by tests/web/browser.js
from docs/demo/index.html: office_morning at 08:30 with R41's "Why this elevator?" open.

Run: python tools/make_slides.py                 (embed, then print the PDF)
     python tools/make_slides.py --shots DIR     (also one 1920x1080 PNG per slide, to look at)
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import subprocess
import tempfile
from pathlib import Path

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
SLIDES = REPO_ROOT / "docs" / "slides" / "slides.html"
PDF = REPO_ROOT / "docs" / "slides" / "slides.pdf"
RECORDED = REPO_ROOT / "docs" / "demo" / "index.html"
BROWSER_JS = REPO_ROOT / "tests" / "web" / "browser.js"
STILL = "race-page-he"  # the source name that stands for the still made here
STILL_QUERY = "?s=office_morning&r=R41"  # the scenario and the request whose costs are shown
STILL_AT_S = 510  # 08:30 into the run, seconds: the moment of the README's picture
NODE_WAIT_S = 180  # the longest the browser may take for the still or the print, seconds
EMBEDDED = re.compile(r'(data:[\w/+.-]+;base64,)[A-Za-z0-9+/=]*("[^\n]*?\bfrom[ =]"?)([\w./-]+)')
PRINT_JS = """
const { chromium } = require("playwright");
const [html, pdf, shots] = process.argv.slice(1);
(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 1 });
  await page.goto("file://" + html);
  await page.evaluate(() => document.fonts.ready);
  await page.pdf({ path: pdf, preferCSSPageSize: true, printBackground: true });
  const slides = shots ? await page.$$(".slide") : [];
  for (let i = 0; i < slides.length; i++) {
    await slides[i].screenshot({ path: shots + "/slide-" + (i + 1) + ".png" });
  }
  await browser.close();
})();
"""


# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


def make_still(folder: Path) -> bytes:
    """Returns a fresh Hebrew still (JPEG) of the recorded page, made in a folder.

    folder: an empty folder for the browser's files. Raises CalledProcessError when Node fails.
    """
    ask = {"stills": True, "page": str(RECORDED), "query": STILL_QUERY, "at_s": STILL_AT_S}
    ask["shots"] = str(folder)
    (folder / "ask.json").write_text(json.dumps(ask), encoding="utf-8")
    subprocess.run(["node", str(BROWSER_JS), str(folder / "ask.json")], check=True, timeout=NODE_WAIT_S)
    return (folder / "page-he.jpg").read_bytes()


def embed(html: str, still: bytes) -> str:
    """Returns the HTML with every marked data address filled with its source file's bytes.

    html: the slides. still: the bytes that stand for "race-page-he". Raises OSError for a missing source.
    """

    def filled(found: re.Match[str]) -> str:
        source = found.group(3)
        data = still if source == STILL else (REPO_ROOT / source).read_bytes()
        return found.group(1) + base64.b64encode(data).decode("ascii") + found.group(2) + source

    return EMBEDDED.sub(filled, html)


def main(argv: list[str] | None = None) -> int:
    """Embeds, prints the PDF and, when asked, the PNG of each slide. argv: the words after the command.

    Returns 0. Raises CalledProcessError when Node fails.
    """
    parser = argparse.ArgumentParser(description="Embeds and prints the slides.")
    parser.add_argument("--shots", type=Path, help="a folder for one 1920x1080 PNG per slide")
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory() as folder:
        still = make_still(Path(folder))
    SLIDES.write_text(embed(SLIDES.read_text(encoding="utf-8"), still), encoding="utf-8")
    shots = str(args.shots.resolve()) if args.shots else ""
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=True)
    subprocess.run(["node", "-e", PRINT_JS, str(SLIDES), str(PDF), shots], check=True, timeout=NODE_WAIT_S)
    print(f"wrote {SLIDES.relative_to(REPO_ROOT)} and {PDF.relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
