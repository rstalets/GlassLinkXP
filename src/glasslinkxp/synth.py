"""Synthetic G1000 softkey frames.

There is no X-Plane (and no Windows) in CI or on a dev laptop, so the tests,
the benchmark and the calibration walkthrough all run against generated
frames: a dark PFD-ish background with a softkey strip along the bottom,
uppercase labels, empty cells, cells drawn in the highlighted "selected"
state, and -- for the colour classifier -- cells on yellow and red
backgrounds, optionally dimmed. Some frames also carry NAV and COM frequency
boxes along the top, with one row's standby frequency in cyan, for the radio
box detector (``radios.py``).

These are for REGRESSION, never for calibration. Nothing here uses X-Plane's
font or X-Plane's colours as measured from a capture -- the cyan, green and
white below are plausible values, and the box layout is an approximation of
a photo. A threshold that works on these frames has only been shown to work
on these frames. CLAUDE.md, "Synthetic frames are for regression".
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .config import DEFAULT_WINDOW_SIZE, StripGeometry

LOG = logging.getLogger(__name__)

FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
)

BAND_COLOR = (10, 10, 10)
BEZEL_COLOR = (4, 4, 6)
LABEL_COLOR = (240, 240, 240)
CYAN_COLOR = (0, 230, 230)
SELECTED_FG = (10, 10, 10)

#: Cell background fills, RGB (the frame is converted to BGR on the way out).
#:
#: The G1000 says things with the background of a softkey that it never says
#: with the glyphs -- selected is inverted, a caution is yellow, a warning is
#: red -- and the colour classifier needs frames that do that. These are the
#: same plausible swatches the [color] defaults were set from, and they are
#: still plausible rather than observed: nothing here has seen X-Plane. What
#: they are good for is proving the classifier separates four backgrounds and
#: survives dimming; they cannot tell you the real thresholds.
CELL_BACKGROUNDS = {
    "black": BAND_COLOR,
    # Was SELECTED_BG = (200, 200, 200) before the colour work. Both classify
    # as white (S is 0 either way); 235 is used now so the four swatches here
    # and the four in the [color] docs are the same four numbers.
    "white": (235, 235, 235),
    "yellow": (240, 230, 40),
    "red": (225, 40, 40),
}

#: Anything but black gets dark glyphs, as the sim draws an inverted key.
DARK_TEXT_BACKGROUNDS = ("white", "yellow", "red")

#: A few real softkey menu levels, blanks included.
MENUS: dict[str, list[str]] = {
    "pfd_top": ["INSET", "", "PFD", "OBS", "CDI", "DME",
                "XPDR", "IDENT", "TMR/REF", "NRST", "", "ALERTS"],
    "pfd_menu": ["SYN VIS", "DFLTS", "WIND", "DME", "BRG1", "",
                 "HSI FMT", "BRG2", "", "ALT UNIT", "STD BARO", "BACK"],
    "inset": ["OFF", "DCLTR", "TRAFFIC", "TOPO", "TERRAIN", "STRMSCP",
              "NEXRAD", "XM LTNG", "METAR", "", "WX LGND", "BACK"],
    "xpdr": ["STBY", "ON", "ALT", "GROUND", "VFR", "CODE",
             "IDENT", "", "", "", "", "BACK"],
    "mfd_top": ["ENGINE", "MAP", "DCLTR", "", "TRAFFIC", "TOPO",
                "TERRAIN", "NEXRAD", "METAR", "", "CHKLIST", "SHW CHRT"],
    # Not a real page layout -- a fixture that puts all four backgrounds on
    # one strip so the colour classifier can be exercised end to end.
    "alerts": ["ENGINE", "MAP", "DCLTR", "", "CAUTION", "WARNING",
               "TERRAIN", "", "TRAFFIC", "", "CHKLIST", "ALERTS"],
}

#: index of the highlighted (selected) softkey per menu
SELECTED: dict[str, int] = {
    "pfd_top": 3, "pfd_menu": 0, "inset": 2, "xpdr": 2, "mfd_top": 5,
}

#: cells drawn in cyan rather than white
CYAN: dict[str, tuple[int, ...]] = {"pfd_menu": (10,), "inset": (7,)}

#: The radio box frame. Its strip is pfd_top's, so the OCR corpus tests can
#: read it like any other menu; what it adds is the frequency boxes.
MENUS["radios"] = list(MENUS["pfd_top"])

#: Per-menu cell background overrides, ``{cell index: colour name}``. Only
#: "alerts" carries any: the other menus are the OCR corpus, and repainting
#: their cells would change what those tests measure.
BACKGROUNDS: dict[str, dict[int, str]] = {
    "alerts": {4: "yellow", 5: "red", 8: "white"},
}


# -- NAV / COM frequency boxes -------------------------------------------------
#
# Laid out like the photo in docs/images/pfd-mfd.jpg, both boxes on one frame
# the way a C172's PFD carries them: NAV top left with its standby column on
# the LEFT (nearer the label), COM top right with its standby column on the
# RIGHT. The selected row's standby is drawn in cyan; the COM1 active is green
# (the radio selected for transmit); everything else white.

#: The standby column of each box, as fractions of the frame: the rectangle a
#: user would configure under [radios]. Covers both rows; top half row 1.
RADIO_REGIONS: dict[str, tuple[float, float, float, float]] = {
    "nav": (0.060, 0.012, 0.110, 0.088),
    "com": (0.770, 0.012, 0.110, 0.088),
}
#: Where each box's active column starts, as a fraction of the frame width.
RADIO_ACTIVE_X = {"nav": 0.200, "com": 0.630}
#: Where each box's row label (NAV1 / COM1) starts.
RADIO_LABEL_X = {"nav": 0.015, "com": 0.890}
RADIO_FREQUENCIES = {
    # (row 1 active, row 1 standby), (row 2 active, row 2 standby)
    "nav": (("113.10", "112.10"), ("115.50", "112.70")),
    "com": (("119.600", "118.700"), ("127.900", "126.000")),
}
#: The dark bar the boxes sit on, as a fraction of the frame height.
RADIO_BAR_HEIGHT = 0.11
RADIO_BAR_COLOR = (22, 22, 22)
GREEN_COLOR = (40, 230, 40)

#: Which rows each menu draws in cyan, per box. Only the "radios" frame has
#: boxes at all: drawing them on the others would change what the strip and
#: auto-detect tests measure.
RADIOS: dict[str, dict[str, int]] = {"radios": {"com": 1, "nav": 2}}


def radio_region_tables(display: str = "pfd") -> dict[str, dict[str, dict[str, float]]]:
    """:data:`RADIO_REGIONS` as a ``[radios]`` table, for a test's config."""
    return {display: {
        box: dict(zip(("x", "y", "w", "h"), rect)) for box, rect in RADIO_REGIONS.items()
    }}


def _draw_radios(
    draw: ImageDraw.ImageDraw, size: tuple[int, int], radios: dict[str, object], dim: float
) -> None:
    """Draw the frequency boxes. ``radios`` maps a box to the row drawn cyan --
    1 or 2, 0 for neither, or a tuple of rows for the ambiguous case."""
    width, height = size
    draw.rectangle([0, 0, width, int(height * RADIO_BAR_HEIGHT)],
                   fill=_scale(RADIO_BAR_COLOR, dim))
    font = _load_font(max(10, int(height * 0.028)))
    for box, cyan_rows in radios.items():
        rows = cyan_rows if isinstance(cyan_rows, tuple) else (cyan_rows,)
        x, y, w, h = RADIO_REGIONS[box]
        for index, (active, standby) in enumerate(RADIO_FREQUENCIES[box]):
            row = index + 1
            # Each row's text centred in its half of the standby rectangle.
            top = (y + h * index / 2) * height
            bbox = font.getbbox(standby)
            ty = top + (h * height / 2 - (bbox[3] - bbox[1])) / 2 - bbox[1]
            selected = row in rows
            draw.text((RADIO_LABEL_X[box] * width, ty), f"{box.upper()}{row}", font=font,
                      fill=_scale(LABEL_COLOR, dim))
            standby_w = draw.textlength(standby, font=font)
            sx = (x + w / 2) * width - standby_w / 2
            draw.text((sx, ty), standby, font=font,
                      fill=_scale(CYAN_COLOR if selected else LABEL_COLOR, dim))
            active_fill = GREEN_COLOR if (box == "com" and row == 1) else LABEL_COLOR
            draw.text((RADIO_ACTIVE_X[box] * width, ty), active, font=font,
                      fill=_scale(active_fill, dim))
            if selected:
                # The transfer arrow, which the sim draws in cyan on the
                # selected row, between the two columns -- outside a tight
                # standby rectangle, inside a sloppy one.
                ay = int(ty + (bbox[1] + bbox[3]) / 2)
                if box == "com":
                    ax0, ax1 = (RADIO_ACTIVE_X[box] + 0.095) * width, x * width - 4
                else:
                    ax0, ax1 = (x + w) * width + 4, RADIO_ACTIVE_X[box] * width - 6
                draw.line([ax0, ay, ax1, ay], fill=_scale(CYAN_COLOR, dim), width=2)


def _scale(rgb: tuple[int, int, int], factor: float) -> tuple[int, int, int]:
    """Scale a colour towards black, as a dimmed display does."""
    if factor >= 1.0:
        return rgb
    return tuple(max(0, min(255, int(round(channel * factor)))) for channel in rgb)


def _load_font(size: int) -> ImageFont.FreeTypeFont:
    for candidate in FONT_CANDIDATES:
        if Path(candidate).is_file():
            return ImageFont.truetype(candidate, size)
    LOG.warning("no TrueType font found, falling back to the PIL bitmap font")
    return ImageFont.load_default()


def _fit_font(draw: ImageDraw.ImageDraw, text: str, max_w: int, start: int) -> ImageFont.FreeTypeFont:
    """Shrink the font until the label fits the cell (real G1000 uses a
    condensed face; we approximate by scaling down)."""
    size = start
    while size > 8:
        font = _load_font(size)
        if draw.textlength(text, font=font) <= max_w:
            return font
        size -= 1
    return _load_font(8)


def render_frame(
    labels: list[str],
    geom: StripGeometry | None = None,
    size: tuple[int, int] = DEFAULT_WINDOW_SIZE,
    selected: int | None = None,
    cyan_indices: tuple[int, ...] = (),
    noise: float = 2.5,
    seed: int = 0,
    font_size: int = 16,
    backgrounds: dict[int, str] | None = None,
    dim: float = 1.0,
    radios: dict[str, object] | None = None,
) -> np.ndarray:
    """Render one frame. Returns a BGR uint8 array (OpenCV convention).

    ``backgrounds`` maps a cell index to a key of :data:`CELL_BACKGROUNDS`;
    ``selected`` is the same thing spelled the old way and means "white".
    ``dim`` scales the strip's colours the way turning the display brightness
    down does -- the point of the classifier's HSV ordering is that dimming
    moves V and leaves the colour name alone, and a test can only show that
    if it can render the dim case. It dims the radio boxes too.

    ``radios`` draws the NAV/COM frequency boxes along the top, mapping
    ``"com"`` / ``"nav"`` to the row whose standby is cyan (1 or 2; 0 for
    neither; a tuple such as ``(1, 2)`` for both). The rectangles a config
    would use for them are :data:`RADIO_REGIONS`.
    """
    geom = geom or StripGeometry()
    width, height = size
    image = Image.new("RGB", size, BEZEL_COLOR)
    draw = ImageDraw.Draw(image)

    # --- fake PFD content above the strip ---------------------------------
    horizon = int(height * 0.40)
    display_bottom = int(geom.y * height)
    draw.rectangle([0, 0, width, horizon], fill=(52, 92, 150))          # sky
    draw.rectangle([0, horizon, width, display_bottom], fill=(112, 82, 58))  # ground
    draw.line([0, horizon, width, horizon], fill=(235, 235, 235), width=2)
    tape_font = _load_font(18)
    draw.rectangle([40, horizon - 120, 150, horizon + 120], fill=(24, 24, 24))
    draw.rectangle([width - 160, horizon - 120, width - 40, horizon + 120], fill=(24, 24, 24))
    draw.text((60, horizon - 10), "120", font=tape_font, fill=(255, 255, 255))
    draw.text((width - 145, horizon - 10), "5500", font=tape_font, fill=(255, 255, 255))
    if radios:
        _draw_radios(draw, size, radios, dim)

    # --- softkey strip ----------------------------------------------------
    sx = int(round(geom.x * width))
    sy = int(round(geom.y * height))
    sw = int(round(geom.w * width))
    sh = int(round(geom.h * height))
    draw.rectangle([sx, sy, sx + sw, sy + sh], fill=_scale(BAND_COLOR, dim))

    fills = dict(backgrounds or {})
    if selected is not None:
        fills.setdefault(selected, "white")

    cell_w = sw / geom.cells
    for index, label in enumerate(labels[: geom.cells]):
        x0 = sx + int(round(index * cell_w))
        x1 = sx + int(round((index + 1) * cell_w))
        fill_name = fills.get(index, "black")
        if fill_name != "black":
            # The full height of the strip and nearly its width, as the G1000
            # draws a highlighted key: inside the measured cell trims (5% of a
            # ~77 px cell, 4% of a 23 px strip), so the crop never sees the
            # highlight's edge. An inset of a few pixels each way left a dark
            # border inside the crop, read as ink on all four edges.
            draw.rectangle(
                [x0 + 2, sy, x1 - 2, sy + sh],
                fill=_scale(CELL_BACKGROUNDS[fill_name], dim),
            )
        if not label:
            continue
        font = _fit_font(draw, label, int(cell_w * 0.78), font_size)
        text_w = draw.textlength(label, font=font)
        bbox = font.getbbox(label)
        text_h = bbox[3] - bbox[1]
        tx = x0 + (x1 - x0 - text_w) / 2
        ty = sy + (sh - text_h) / 2 - bbox[1]
        if fill_name in DARK_TEXT_BACKGROUNDS:
            color = SELECTED_FG
        elif index in cyan_indices:
            color = CYAN_COLOR
        else:
            color = LABEL_COLOR
        draw.text((tx, ty), label, font=font, fill=_scale(color, dim))

    frame = np.asarray(image, dtype=np.uint8)
    if noise > 0:
        rng = np.random.default_rng(seed)
        frame = np.clip(frame.astype(np.float32) + rng.normal(0, noise, frame.shape), 0, 255)
        frame = frame.astype(np.uint8)
    return frame[:, :, ::-1].copy()  # RGB -> BGR


def render_menu(name: str, **kwargs) -> np.ndarray:
    """Render one of the named menus in :data:`MENUS`."""
    if name not in MENUS:
        raise KeyError(f"unknown menu {name!r}; known: {', '.join(sorted(MENUS))}")
    kwargs.setdefault("selected", SELECTED.get(name))
    kwargs.setdefault("cyan_indices", CYAN.get(name, ()))
    kwargs.setdefault("backgrounds", BACKGROUNDS.get(name))
    kwargs.setdefault("radios", RADIOS.get(name))
    return render_frame(MENUS[name], **kwargs)


def write_menus(out_dir: str | Path, **kwargs) -> list[Path]:
    """Write every menu as ``<out_dir>/<menu>.png``. Returns the paths."""
    import cv2

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for name in MENUS:
        path = out / f"{name}.png"
        cv2.imwrite(str(path), render_menu(name, **kwargs))
        paths.append(path)
    return paths
