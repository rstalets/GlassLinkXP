"""Which row of the NAV and COM frequency boxes the tuning box is on.

The G1000's NAV and COM boxes each show two rows -- NAV1/NAV2, COM1/COM2 --
with an active and a standby frequency in each. Pressing the NAV or COM knob
moves the tuning box between the rows, and the row it is on is the one the
knobs tune. X-Plane publishes the frequencies as datarefs but not which row is
selected, so, as with the softkey labels, the only place to read it is the
screen. It is published as ``glasslinkxp/radio/com`` and
``glasslinkxp/radio/nav``: 1 for row 1, 2 for row 2, 0 for "cannot say".

**What is measured.** The selected row's STANDBY frequency is drawn in cyan
and the other row's in white. Active frequencies are green or white and never
cyan. So a rectangle is configured over each box's standby column, covering
both rows (``[radios]``, ``config.RadioRegion``); its top half is row 1 and
its bottom half row 2, and in each half the pixels inside a cyan HSV window
are counted.

**Why the answer is relative.** A row wins only if its cyan fraction is at
least ``color.radio_min_fraction`` of its half *and* at least
``color.radio_ratio`` times the other half's. Anything else is 0. That is
the "mechanism that cannot be wrong" this project prefers to a tuned value:
the selected row has a whole frequency in cyan and the other row has none, so
the comparison has a huge margin wherever the absolute numbers land -- a
dimmed display, a smaller pop-out and a sloppier rectangle all move both
halves together. What moves the answer is something that makes both rows cyan
or neither, and then the answer is 0, never the wrong row: a dimmed display
whose digits fall under ``radio_value_min`` reads as unknown, not as row 2.

**Why only the standby column.** It is the only part of a row whose colour
says which row is selected. A rectangle that takes in the active column as
well still works -- active text is green or white, and green sits at hue ~60
against cyan's ~90 -- but it dilutes the fraction, which is why the minimum is
a small number.

Cheap enough to run on every frame, outside the change gate, like the softkey
background colour: one small crop, one ``cvtColor``, one ``inRange`` per
configured box, and nothing at all for a box nobody configured.

**What the cyan is differs.** The SR22 draws the selected standby digits in
cyan; the built-in C172 draws a cyan frame round white ones. Both are cyan in
one half and not in the other, which is all this asks, but a rectangle for the
second kind has to hold the whole frame.

The colour window and both thresholds were first set from one JPEG screenshot
(docs/images/pfd-mfd.jpg). Live captures of five aircraft have since landed
well inside them: 0.165 to 0.242 cyan on the selected row, 0.000 on the other,
at hue 90. ``dump-radios`` prints the numbers to check them against.

The log lines are the format constants below. They are a contract:
``gui/logparse.parse_radio_line`` reads the first two back, and
``tests/test_gui_logparse.py`` produces its input by running this module.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Iterable, Sequence

import cv2
import numpy as np

from .color import as_bgr
from .config import RADIO_BOXES, ColorConfig, RadioRegion, StripGeometry
from .strip import Rect, strip_rect

LOG = logging.getLogger(__name__)

#: The published value for "cannot say": no rectangle configured for the box,
#: the display it is on not delivering frames, or neither row clearly cyan.
UNKNOWN = 0
ROWS = (1, 2)

#: Where the answers are published. One per box and aircraft-independent on
#: purpose: a Stream Deck button wired to ``glasslinkxp/radio/com`` keeps
#: working whichever aircraft is loaded and whichever display the box is on.
DATAREF_PREFIX = "glasslinkxp/radio"


def dataref_name(box: str) -> str:
    return f"{DATAREF_PREFIX}/{box}"


#: Every radio dataref, in RADIO_BOXES order. Int datarefs: the daemon sends a
#: Python int, and the plugin registers them as Type_Int (see CLAUDE.md,
#: "Publishing dispatches on the Python type of the value").
DATAREF_NAMES = tuple(dataref_name(box) for box in RADIO_BOXES)

# -- the lines this logs ------------------------------------------------------
#
# %-style, because they go straight to the logger. The GUI reads them back
# (gui/logparse.py), so a change here is a change there.

#: INFO, when a box's published answer changes: the box, the row, and the
#: display it was read from.
RADIO_SELECTED = "radio %s: %d (%s)"
#: INFO, when a box's published answer changes to 0.
RADIO_UNKNOWN = "radio %s: unknown"
#: DEBUG (``-v``), when one display's verdict for one box changes: the
#: display, the box, the verdict (0, 1 or 2), each half's cyan fraction, and
#: why.
RADIO_DETAIL = "%s radio %s: %d  cyan %.4f / %.4f  %s"
#: DEBUG, when two displays both show a box and disagree about it.
RADIO_DISAGREE = "radio %s: %s says %d, %s says %d -- using %s"

# What ``dump-radios`` prints for each box: a header naming the display, the
# box and its rectangle, a line per row, and the verdict. ``str.format``
# templates, because they are printed rather than logged. Here rather than in
# main.py so the GUI's parser can import them without importing the CLI.

#: The rectangle as configured, and the crop it makes on this frame.
DUMP_REGION = "[{display}] {box}  x={x:.4f} y={y:.4f} w={w:.4f} h={h:.4f}  crop {cw}x{ch} px"
#: One half: its cyan fraction and count, and the median HSV of its coloured
#: pixels of any hue (``-`` when it has none, which is what white text gives).
DUMP_ROW = "  row {row}  cyan {fraction:.4f}  ({cyan} of {pixels} px)  median HSV {hsv}"
#: What ``run`` would publish for this box from this display, and why.
DUMP_VERDICT = "  verdict {row}  {reason}"


# ---------------------------------------------------------------------------
# geometry
# ---------------------------------------------------------------------------


def region_rect(frame_shape: tuple[int, ...], region: RadioRegion) -> Rect:
    """The region in pixels of a frame of ``frame_shape``.

    Rounded exactly as the softkey strip is, by the same function, so a
    calibration editor that draws one and the pipeline that crops the other
    cannot disagree by a pixel.
    """
    return strip_rect(
        frame_shape, StripGeometry(x=region.x, y=region.y, w=region.w, h=region.h)
    )


def half_rects(frame_shape: tuple[int, ...], region: RadioRegion) -> tuple[Rect, Rect]:
    """Row 1's and row 2's halves of the region, in frame pixels.

    With an odd height the middle pixel row belongs to neither: it is the gap
    between the rows, and giving it to one would make the halves unequal.
    """
    rect = region_rect(frame_shape, region)
    half = rect.h // 2
    top = Rect(rect.x, rect.y, rect.w, half)
    bottom = Rect(rect.x, rect.y + rect.h - half, rect.w, half)
    return top, bottom


# ---------------------------------------------------------------------------
# measuring
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RowMeasure:
    """One half of a region: how many pixels, and how many of them cyan."""

    pixels: int
    cyan: int

    @property
    def fraction(self) -> float:
        return self.cyan / self.pixels if self.pixels else 0.0


@dataclass(frozen=True)
class RadioReading:
    """One box on one display, on one frame."""

    display: str
    box: str
    #: 1, 2, or 0 (:data:`UNKNOWN`).
    row: int
    rows: tuple[RowMeasure, RowMeasure]
    #: Why, in a few words: what the debug line and ``dump-radios`` print.
    reason: str

    @property
    def fractions(self) -> tuple[float, float]:
        return self.rows[0].fraction, self.rows[1].fraction


def hsv_of(image: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(as_bgr(image), cv2.COLOR_BGR2HSV)


def cyan_mask(hsv: np.ndarray, config: ColorConfig) -> np.ndarray:
    """255 where a pixel counts as cyan, 0 elsewhere. ``hsv`` is OpenCV HSV."""
    low = np.array(
        [config.radio_hue_min, config.radio_saturation_min, config.radio_value_min],
        dtype=np.uint8,
    )
    high = np.array([config.radio_hue_max, 255, 255], dtype=np.uint8)
    return cv2.inRange(hsv, low, high)


def bright_saturated_mask(hsv: np.ndarray, config: ColorConfig) -> np.ndarray:
    """Pixels that are coloured text of *any* hue: the cyan window's S and V
    floors without its hue window.

    What ``dump-radios`` takes its median over, so that a hue window set in
    the wrong place shows where the text really is rather than an empty count.
    """
    saturation = hsv[:, :, 1] >= config.radio_saturation_min
    value = hsv[:, :, 2] >= config.radio_value_min
    return saturation & value


def decide(first: float, second: float, config: ColorConfig) -> tuple[int, str]:
    """(row, reason) from the two halves' cyan fractions.

    At most one row can satisfy both conditions while ``radio_ratio`` is above
    1, which ``ColorConfig.validate`` insists on: if each half were at least
    ``ratio`` times the other, each would be larger than itself.
    """
    floor = config.radio_min_fraction
    ratio = config.radio_ratio
    for row, mine, other in ((1, first, second), (2, second, first)):
        if mine >= floor and mine >= ratio * other:
            return row, f"row {row} is cyan and row {3 - row} is not"
    if first < floor and second < floor:
        return UNKNOWN, f"neither row reaches {floor:.3f} cyan"
    return UNKNOWN, f"both rows have cyan, neither by {ratio:g}x"


def measure_rows(
    frame: np.ndarray, region: RadioRegion, config: ColorConfig
) -> tuple[tuple[RowMeasure, RowMeasure], np.ndarray, np.ndarray]:
    """Both halves' counts, plus the crop and its cyan mask for a diagnostic."""
    rect = region_rect(frame.shape, region)
    ys, xs = rect.slice
    crop = frame[ys, xs]
    if crop.size == 0:
        empty = RowMeasure(0, 0)
        return (empty, empty), crop, np.zeros(crop.shape[:2], dtype=np.uint8)
    mask = cyan_mask(hsv_of(crop), config)
    half = rect.h // 2
    rows = (
        RowMeasure(half * rect.w, int(np.count_nonzero(mask[:half]))),
        RowMeasure(half * rect.w, int(np.count_nonzero(mask[rect.h - half:]))),
    )
    return rows, crop, mask


def measure(frame: np.ndarray, region: RadioRegion, config: ColorConfig) -> RadioReading:
    """Which row ``region`` on ``frame`` shows as selected."""
    rows, _crop, _mask = measure_rows(frame, region, config)
    if rows[0].pixels == 0:
        # A rectangle less than two pixels tall at this frame size has no
        # halves to compare. Unknown rather than an exception: the frame is
        # the window's size, which can change under a running daemon.
        return RadioReading(region.display, region.box, UNKNOWN, rows,
                            "the rectangle is too small to split at this frame size")
    row, reason = decide(rows[0].fraction, rows[1].fraction, config)
    return RadioReading(region.display, region.box, row, rows, reason)


def median_hsv(crop: np.ndarray, config: ColorConfig) -> tuple[int, int, int] | None:
    """Median HSV of a crop's coloured pixels, or None when it has none.

    "Coloured" is :func:`bright_saturated_mask`: the cyan window's saturation
    and brightness floors, any hue. So for the selected half this is the cyan
    the hue window should be centred on, and for a half drawn in white it is
    None -- white is not saturated.
    """
    if crop.size == 0:
        return None
    hsv = hsv_of(crop)
    picked = hsv[bright_saturated_mask(hsv, config)]
    if not len(picked):
        return None
    return tuple(int(round(v)) for v in np.median(picked, axis=0))  # type: ignore[return-value]


def detail_message(reading: RadioReading) -> str:
    """The ``-v`` line for one reading, from :data:`RADIO_DETAIL`."""
    first, second = reading.fractions
    return RADIO_DETAIL % (reading.display, reading.box, reading.row, first, second,
                           reading.reason)


# ---------------------------------------------------------------------------
# combining displays, and what gets published
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RadioState:
    """One box's published answer, and which display gave it."""

    box: str
    row: int = UNKNOWN
    display: str | None = None


def state_message(state: RadioState) -> str:
    """The INFO line for a box whose answer changed."""
    if state.row == UNKNOWN or state.display is None:
        return RADIO_UNKNOWN % state.box
    return RADIO_SELECTED % (state.box, state.row, state.display)


def combine(readings: Iterable[RadioReading]) -> dict[str, RadioState]:
    """One answer per box, from readings given in configured display order.

    The same box can be on two displays -- a C172's COM box is on both the
    PFD and the MFD -- and then the first display with an answer gives it, so
    a box hidden on one display (a reversionary page, an inset over it) is
    still read from the other. Two displays that both answer and disagree are
    logged at DEBUG: each display has a tuning box of its own, moved by its own
    knobs (measured on the built-in C172), so that is either the pilot using
    both sets of knobs or a rectangle on the wrong pixels.
    """
    found: dict[str, RadioReading] = {}
    for reading in readings:
        if reading.row == UNKNOWN:
            continue
        first = found.get(reading.box)
        if first is None:
            found[reading.box] = reading
        elif first.row != reading.row:
            LOG.debug(RADIO_DISAGREE, reading.box, first.display, first.row,
                      reading.display, reading.row, first.display)
    return {
        box: RadioState(box, found[box].row, found[box].display) if box in found
        else RadioState(box)
        for box in RADIO_BOXES
    }


class RadioBoard:
    """What ``run`` publishes for the radios, and the INFO line on a change.

    :meth:`update` returns a value for *every* radio dataref on every call --
    0 for a box nobody configured -- and the run loop adds them to the values
    it hands the publisher each cycle. That is what makes them reach a fresh
    X-Plane session: the publisher only skips a value equal to the one it last
    wrote, and forgets everything it wrote when it re-resolves ids or is
    ``reset()`` -- so a value handed over every cycle is written again then,
    exactly as the labels are, and never needs a "send once" path of its own.
    """

    def __init__(self) -> None:
        #: Starts at unknown, so a box that is never configured, or that reads
        #: as unknown from the start, never logs at all.
        self._states: dict[str, RadioState] = {box: RadioState(box) for box in RADIO_BOXES}

    @property
    def states(self) -> dict[str, RadioState]:
        return dict(self._states)

    def update(self, readings: Iterable[RadioReading]) -> dict[str, int]:
        """The dataref values for this frame's readings, logging what changed."""
        states = combine(readings)
        for box in RADIO_BOXES:
            new = states[box]
            old = self._states[box]
            # Logged on the published value, not on which display gave it: a
            # box read from the MFD instead of the PFD from one frame to the
            # next is not something the Stream Deck sees.
            if new.row != old.row:
                LOG.info("%s", state_message(new))
            self._states[box] = new
        return {dataref_name(box): int(states[box].row) for box in RADIO_BOXES}


def describe_regions(regions: Sequence[RadioRegion]) -> str:
    """``com on pfd, nav on mfd`` -- for the line saying which boxes are watched."""
    if not regions:
        return "none configured"
    return ", ".join(f"{region.box} on {region.display}" for region in regions)
