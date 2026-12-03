"""Writes web/live/qr.svg: the QR code of the live page's public address (D66).

Run from the repo root: python tools/make_qr.py [URL]
Needs the qrcode package (requirements-dev.txt). Run it again only when the address changes.
"""

import sys
from pathlib import Path

import qrcode  # type: ignore[import-untyped]
import qrcode.image.svg  # type: ignore[import-untyped]

# ---------------------------------------------------------------------------
# CONSTANTS
# ---------------------------------------------------------------------------

PAGE_URL = "https://minion-dog.github.io/i2seEx3-elevator/"  # GitHub Pages, built from web/live (D66)
OUT_FILE = Path(__file__).resolve().parent.parent / "web" / "live" / "qr.svg"
QR_BORDER = 2  # quiet zone in modules; the share dialog adds its own white frame


# ---------------------------------------------------------------------------
# PUBLIC
# ---------------------------------------------------------------------------


def main(argv: list[str]) -> int:
    """Writes the QR code file and prints where it went.

    argv: the command-line words after the script name; an optional URL replaces PAGE_URL.
    Returns the exit code, 0.
    """
    url = PAGE_URL
    if len(argv) > 0:
        url = argv[0]
    code = qrcode.QRCode(border=QR_BORDER)
    code.add_data(url)
    image = code.make_image(image_factory=qrcode.image.svg.SvgPathImage)
    image.save(str(OUT_FILE))
    print(f"wrote {OUT_FILE} for {url}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
