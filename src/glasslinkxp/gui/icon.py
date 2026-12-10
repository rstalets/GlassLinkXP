"""The app's mark: a rounded square with a "G" on it.

One drawing serves the tray, in the colour of the daemon's state, and the
window, in the app's accent. Drawn at runtime rather than shipped as files:
a handful of colours and sizes of one shape is not worth binary assets in the
repository, and Pillow is already a dependency.

No Tk here. The window turns :func:`png` into ``tk.PhotoImage`` itself, which
reads PNG natively, so the GUI does not need ``PIL.ImageTk``.
"""

from __future__ import annotations

import base64
import io
from typing import Any

#: The sizes handed to the window. Windows picks the nearest for the title bar
#: (16 at 100% scaling), Alt-Tab and the taskbar (32 and 48), and a large one
#: for high scaling; Tk passes all of them on.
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


def png(fill: str, size: int, ink: str = "white") -> str:
    """The mark as base64 PNG, which is what ``tk.PhotoImage(data=...)`` takes."""
    buffer = io.BytesIO()
    draw(fill, size, ink).save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")
