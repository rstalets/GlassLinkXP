"""The app's mark: a rounded square with a "G" on it.

One drawing serves the tray, in the colour of the daemon's state, and the
window and its desktop shortcut, in the app's accent. Drawn at runtime rather
than shipped as files: a handful of colours and sizes of one shape is not
worth binary assets in the repository, and Pillow is already a dependency.

No Tk here. The window turns :func:`window_png` into ``tk.PhotoImage``
itself, which reads PNG natively, so the GUI does not need ``PIL.ImageTk``.
The installer, which has no window, writes the shortcut's icon with::

    python -m glasslinkxp.gui.icon <file.ico>
"""

from __future__ import annotations

import argparse
import base64
import io
import sys
from pathlib import Path
from typing import Any

#: The window's mark: the theme's accent behind a "G" in the header's colour.
#: Spelled out rather than read from ``theme``, which imports Tk -- the
#: installer writes the shortcut icon with no window -- and held equal to
#: ``theme.ACCENT`` and ``theme.CHROME`` by a test.
WINDOW_FILL = "#57c8ff"
WINDOW_INK = "#202020"

#: The sizes handed to the window, and written into the shortcut's ``.ico``.
#: Windows picks the nearest for the title bar (16 at 100% scaling), Alt-Tab
#: and the taskbar (32 and 48), and a large one for high scaling and large
#: desktop icons; 256 is the largest an ``.ico`` holds.
WINDOW_SIZES = (16, 24, 32, 48, 64, 128, 256)


def draw(fill: str, size: int = 64, ink: str = "white") -> Any:
    """The mark at ``size`` pixels, square: ``fill`` behind an ``ink`` "G".

    Returns a ``PIL.Image.Image`` in RGBA, transparent outside the rounding.
    """
    from PIL import Image, ImageDraw, ImageFont  # noqa: PLC0415 - only when drawing

    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw_ = ImageDraw.Draw(image)
    radius = max(2, size // 6)
    draw_.rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=fill)
    try:
        font = ImageFont.load_default(size=int(size * 0.72))
    except TypeError:  # Pillow < 10.1 has no size; the bitmap font is small but legible
        font = ImageFont.load_default()
    try:
        # Stroked: the icon is shown at 16 px, where the default font's
        # one-pixel strokes all but vanish (checked by eye on a 16 px render).
        draw_.text((size / 2, size / 2), "G", fill=ink, font=font, anchor="mm",
                   stroke_width=max(1, size // 24), stroke_fill=ink)
    except ValueError:  # a bitmap font cannot anchor; centre it by measurement
        left, top, right, bottom = draw_.textbbox((0, 0), "G", font=font)
        draw_.text(((size - (right - left)) / 2 - left, (size - (bottom - top)) / 2 - top),
                   "G", fill=ink, font=font)
    return image


def window_png(size: int) -> str:
    """The window's mark as base64 PNG, which is what ``tk.PhotoImage(data=...)`` takes."""
    buffer = io.BytesIO()
    draw(WINDOW_FILL, size, WINDOW_INK).save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def write_ico(path: str | Path) -> Path:
    """The window's mark as a Windows ``.ico`` at every size in :data:`WINDOW_SIZES`.

    Each size is its own drawing, not the largest scaled down, so the 16 px
    one keeps the stroke that makes the letter legible there.
    """
    path = Path(path)
    images = [draw(WINDOW_FILL, size, WINDOW_INK) for size in WINDOW_SIZES]
    largest = images[-1]
    largest.save(path, format="ICO", sizes=[(size, size) for size in WINDOW_SIZES],
                 append_images=images[:-1])
    return path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m glasslinkxp.gui.icon",
        description="Write the app's icon as a .ico file (the installer's desktop shortcut uses it).")
    parser.add_argument("ico", type=Path, help="the .ico file to write")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    print(f"wrote {write_ico(args.ico)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
