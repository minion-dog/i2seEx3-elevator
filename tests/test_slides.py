"""Tests of the 4 slides of the presentation (PLAN M5): docs/slides/slides.html and its PDF.

- TC-DOC-40: the HTML holds at most 4 slides, each a 16:9 sheet, right-to-left and in Hebrew.
- TC-DOC-41: the HTML names no outside address: fonts and the picture are inside the file, so it works
  offline.
- TC-DOC-42: every number in slide 3's result table equals the numbers block of docs/06_CONCLUSION.md,
  row by row, and so does the count of passengers left behind.
- TC-DOC-43: the embedded fonts are the race page's own files of web/fonts/, byte for byte.
- TC-DOC-44: the PDF has one landscape 16:9 page per slide.
- TC-DOC-45: the slides keep the words of the glossary and the owner's taste: no "car", no hype words,
  no emoji, and no claim that anyone approved anything.

Run: python -m pytest tests/test_slides.py
Make the slides again: python tools/make_slides.py (see docs/slides/README.md)
"""

import base64
import re
from pathlib import Path

from tools import make_conclusion

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
SLIDES = REPO_ROOT / "docs" / "slides" / "slides.html"
PDF = REPO_ROOT / "docs" / "slides" / "slides.pdf"
CONCLUSION = REPO_ROOT / "docs" / "06_CONCLUSION.md"
FONTS = REPO_ROOT / "web" / "fonts"
MAX_SLIDES = 4  # PLAN M5: at most 4 slides
RESULT_ROWS = 8  # two buildings, four kinds of traffic
WIDE = 16 / 9  # the shape of a slide and of a PDF page
SHAPE_TOLERANCE = 0.01  # a page's width over height may differ from 16:9 by this much
SLIDE = re.compile(r'<section class="slide\b[^"]*"[^>]*\bid="(s\d)"[^>]*>(.*?)</section>', re.DOTALL)
DATA_URI = re.compile(r"data:[\w/+.-]+;base64,[A-Za-z0-9+/=]*")
OUTSIDE = re.compile(
    r"(?:https?:|ftp:)?//[\w-]+\.[\w.-]+|\b(?:src|href)=\"(?!data:|#)|url\((?!\s*\"?(?:data:|#))"
)
FONT_SOURCE = re.compile(r"data:font/woff2;base64,([A-Za-z0-9+/=]*)\"\)[^\n]*?\bfrom ([\w./-]+)")
ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.DOTALL)
CELL = re.compile(r"<td([^>]*)>(.*?)</td>", re.DOTALL)
TAG = re.compile(r"<[^>]+>")
LEFT_BEHIND = re.compile(r"(\d+) נוסעים בשיטה הפשוטה, (\d+) ו-(\d+) בשתי השיטות שלנו")  # D67: three methods
MEDIA_BOX = re.compile(rb"/MediaBox\s*\[\s*0 0 ([\d.]+) ([\d.]+)\s*\]")
PAGE = re.compile(rb"/Type\s*/Page\b(?!s)")
HEBREW = re.compile(r"[֐-׿]")
# Words the slides must not use: the glossary's "Not" words and hype (the owner's taste, PLAN section 7).
BANNED_WORDS = re.compile(
    r"\b(car|cars|cab|lift|revolutionary|powerful|seamless|approved|signed off)\b", re.IGNORECASE
)
BANNED_HEBREW = ("אישר", "אישרו", "חתם", "מכונית")  # no approval is claimed; "car" in Hebrew
NO_EMOJI = re.compile("[\U0001f000-\U0001faff☀-⛿]")  # pictographs and symbols


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------


def slides() -> dict[str, str]:
    """Returns the HTML of each slide by its id (s1, s2, ...), in the order of the file."""
    found: dict[str, str] = {}
    for match in SLIDE.finditer(SLIDES.read_text(encoding="utf-8")):
        found[match.group(1)] = match.group(2)
    return found


def visible_text(html: str) -> str:
    """Returns the text of some HTML without its tags, styles and embedded files. html: any HTML."""
    text = re.sub(r"<style.*?</style>", " ", html, flags=re.DOTALL)
    text = DATA_URI.sub(" ", text)
    return TAG.sub(" ", text)


def numbers_of(text: str) -> list[float]:
    """Returns every number in a text, in order; a minus sign of any kind counts. text: any text."""
    return [float(found) for found in re.findall(r"-?\d+(?:\.\d+)?", text.replace("−", "-"))]


def conclusion_rows() -> list[tuple[str, list[float]]]:
    """Returns the rows of the conclusion's result table: the kind of traffic and the three numbers
    (Nearest elevator, Least added time, with parking, the share saved)."""
    block = make_conclusion.read_block(CONCLUSION.read_text(encoding="utf-8"))
    rows: list[tuple[str, list[float]]] = []
    for line in block.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if not line.startswith("|") or len(cells) != 6 or not re.search(r"\d", cells[2]):
            continue
        rows.append((cells[1], numbers_of(" ".join(cells[2:]))))
    return rows


def slide_rows(html: str) -> list[tuple[str, list[float]]]:
    """Returns the rows of a slide's result table: the kind of traffic and the numbers of its number
    cells (class "n"). html: the slide. Rows without number cells (a building's heading) are left out."""
    rows: list[tuple[str, list[float]]] = []
    for row in ROW.findall(html):
        kind = ""
        numbers: list[float] = []
        for attributes, content in CELL.findall(row):
            text = TAG.sub("", content).strip()
            if 'class="n' in attributes:
                numbers += numbers_of(text)
            elif kind == "":
                kind = text
        if len(numbers) > 0:
            rows.append((kind, numbers))
    return rows


# ---------------------------------------------------------------------------
# TESTS
# ---------------------------------------------------------------------------


def test_tc_doc_40_at_most_four_slides_right_to_left() -> None:
    """TC-DOC-40: 1 to 4 slides; the page is Hebrew, right-to-left, and each slide is a 16:9 sheet."""
    html = SLIDES.read_text(encoding="utf-8")
    found = slides()
    assert 1 <= len(found) <= MAX_SLIDES
    assert len(found) == len(re.findall(r'<section class="slide\b', html))
    assert re.search(r'<html lang="he" dir="rtl">', html)
    assert "aspect-ratio: 16 / 9" in html
    for slide_id, body in found.items():
        assert HEBREW.search(visible_text(body)), slide_id


def test_tc_doc_41_no_outside_address() -> None:
    """TC-DOC-41: outside the embedded data, the file names no web address, no outside file and no
    url() that is not embedded: it opens offline."""
    html = DATA_URI.sub("data:", SLIDES.read_text(encoding="utf-8"))  # base64 may hold "//"
    assert OUTSIDE.findall(html) == []
    assert "<script" not in html


def test_tc_doc_42_slide_three_numbers_equal_the_conclusion() -> None:
    """TC-DOC-42: slide 3's table has the 8 rows of the conclusion's block in its order, each kind of
    traffic named as there, each number equal; the left-behind counts are the conclusion's too."""
    expected = conclusion_rows()
    got = slide_rows(slides()["s3"])
    assert len(expected) == RESULT_ROWS
    assert [numbers for _, numbers in got] == [numbers for _, numbers in expected]
    for (kind, _), (full_kind, _) in zip(got, expected, strict=True):
        assert kind != "" and full_kind.startswith(kind), (kind, full_kind)
    said = LEFT_BEHIND.search(visible_text(slides()["s3"]))
    measured = LEFT_BEHIND.search(CONCLUSION.read_text(encoding="utf-8"))
    assert said is not None and measured is not None
    assert said.groups() == measured.groups()


def test_tc_doc_43_the_fonts_are_the_race_pages_own() -> None:
    """TC-DOC-43: every embedded font names its source file of web/fonts/ and equals it byte for byte;
    both weights of IBM Plex Sans Hebrew are there, for Hebrew and for Latin letters, and no other
    family (the page dropped its hand font: it drew the Hebrew ayin like a 3)."""
    sources: list[str] = []
    for data, source in FONT_SOURCE.findall(SLIDES.read_text(encoding="utf-8")):
        assert source.startswith("web/fonts/ibm-plex-sans-hebrew-"), source
        assert base64.b64decode(data) == (REPO_ROOT / source).read_bytes(), source
        sources.append(source)
    for name in sorted(FONTS.glob("ibm-plex-sans-hebrew-*.woff2")):
        assert "web/fonts/" + name.name in sources


def test_tc_doc_44_the_pdf_has_one_landscape_page_per_slide() -> None:
    """TC-DOC-44: the PDF has as many pages as the HTML has slides, each 16:9 and wider than high."""
    data = PDF.read_bytes()
    assert data.startswith(b"%PDF-")
    assert len(PAGE.findall(data)) == len(slides())
    boxes = MEDIA_BOX.findall(data)
    assert len(boxes) >= 1
    for width, height in boxes:
        assert abs(float(width) / float(height) - WIDE) < SHAPE_TOLERANCE


def test_tc_doc_45_glossary_words_and_no_hype() -> None:
    """TC-DOC-45: the slides' text has none of the glossary's "Not" words, no hype word, no emoji and no
    word that claims an approval."""
    text = visible_text(SLIDES.read_text(encoding="utf-8"))
    assert BANNED_WORDS.findall(text) == []
    assert NO_EMOJI.findall(text) == []
    for word in BANNED_HEBREW:
        assert word not in text, word
