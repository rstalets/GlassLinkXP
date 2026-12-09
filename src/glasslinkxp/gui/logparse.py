"""Read the daemon's own log lines back into structured labels.

The Monitor tab shows a live board of the twelve softkeys, and the numbers on it
come from parsing the lines ``cmd_run`` already logs. That is a coupling: this
module reads a format that ``main._format_row`` writes, and nothing in the
compiler or the type checker connects the two.

It is deliberate all the same. The alternative -- a second, machine-readable
output mode on ``run`` -- is a second thing to keep correct, and a GUI showing
labels from a path the CLI does not use is a GUI that can agree with itself
while disagreeing with the daemon. What the GUI shows is exactly what the
daemon said.

The coupling is made safe by ``tests/test_gui_logparse.py``, which builds a
``DisplayResult``, formats it with ``main._format_row`` and parses it back
here. Change the format and that test fails, which is the point: the failure
lands on whoever changed it, in the same commit, instead of on a user
wondering why the board went blank.
"""

from __future__ import annotations

import ast
import re
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from .. import aircraft, monitor, radios
from ..color import BACKGROUND_NAMES, BLACK

#: name -> int, the reverse of color.BACKGROUND_NAMES.
BACKGROUND_VALUES = {name: value for value, name in BACKGROUND_NAMES.items()}

#: "[pfd] 1:INSET     | 2:-  ..." possibly behind a logging prefix. Anchored on
#: the bracketed display key followed by "1:", which a timestamp cannot fake.
_ROW = re.compile(r"\[(?P<display>[A-Za-z0-9_.-]+)\]\s+(?P<body>1:.*)$")
_CELL = re.compile(r"^(?P<index>\d+):(?P<text>.*)$")
#: What separates one cell from the next: `_format_row` joins with " | ", and
#: the spaces are the load-bearing part. Splitting on a bare "|" was safe only
#: because DEFAULT_WHITELIST leaves the character out -- but ocr.whitelist is
#: the user's to edit, is offered in the GUI's own settings form, and "|" is
#: Tesseract's commonest confusion for I and 1. One cell reading "|" made this
#: whole function return None, and the board stopped updating without a word.
_SEPARATOR = re.compile(r"\s\|\s")
_BG = re.compile(r"^(?P<index>\d+)=(?P<name>[a-z?]+)$")

#: What `_format_row` prints for a cell with no label. A real label cannot be
#: a bare "-": the OCR whitelist allows the character, but a softkey drawn as
#: nothing but a dash is not a thing the G1000 shows, and treating it as blank
#: is the reading that is right on every frame this project has seen.
BLANK_MARKER = "-"


@dataclass(frozen=True)
class LabelRow:
    """One display's twelve cells, as the daemon last reported them."""

    display: str
    labels: tuple[str, ...]
    backgrounds: tuple[int, ...]

    def cell(self, index: int) -> tuple[str, int]:
        """``index`` is 1-based, as it is on the panel and in the datarefs."""
        position = index - 1
        if not 0 <= position < len(self.labels):
            return "", BLACK
        return self.labels[position], self.backgrounds[position]


def parse_row(line: str) -> LabelRow | None:
    """A label row out of one log line, or None if it is not one."""
    match = _ROW.search(line)
    if match is None:
        return None
    body = match.group("body")

    backgrounds_text = ""
    if "  bg:" in body:
        body, _, backgrounds_text = body.partition("  bg:")

    labels: list[str] = []
    for chunk in _SEPARATOR.split(body):
        cell = _CELL.match(chunk.strip())
        if cell is None:
            # Not "<n>:" at all, so it is not a cell: it is the tail of the
            # previous label, which happened to contain the separator itself.
            # Rejoined rather than refused -- the row is ambiguous at that
            # point and one odd label is worth more than a board that stops.
            if not labels:
                return None
            labels[-1] = f"{labels[-1]} | {chunk.strip()}".strip()
            continue
        # Cells are printed in order and padded to a fixed width; a gap would
        # mean the format changed, and half a row is worse than none.
        if int(cell.group("index")) != len(labels) + 1:
            return None
        text = cell.group("text").strip()
        labels.append("" if text == BLANK_MARKER else text)
    if not labels:
        return None

    backgrounds = [BLACK] * len(labels)
    for chunk in backgrounds_text.split():
        entry = _BG.match(chunk)
        if entry is None:
            continue
        index = int(entry.group("index")) - 1
        if 0 <= index < len(backgrounds):
            backgrounds[index] = BACKGROUND_VALUES.get(entry.group("name"), BLACK)

    return LabelRow(match.group("display"), tuple(labels), tuple(backgrounds))


# ---------------------------------------------------------------------------
# `list-windows`
# ---------------------------------------------------------------------------

#: A quoted string as ``repr`` writes one -- either quote character, with its
#: own escapes inside. Which one repr picks depends on the *contents*: it
#: prefers single quotes and switches to double as soon as the string holds a
#: single quote of its own. That is the whole reason this parser is here.
_QUOTED = r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\""

#: One line of ``list-windows`` output, as ``capture.WindowInfo.__str__``
#: writes it:
#:
#:     hwnd=0x00010F42 pid=1234   1288x832 at 0,0 class='X-System' title='G1000 PFD'
#:
#: The class and title come from ``repr()``, so a window called
#: ``Cirrus SR22's PFD`` is printed in double quotes instead. A pattern with a
#: single quote typed into it therefore skipped exactly those windows, and the
#: Find windows tab told the user "No windows matched" with the line they were
#: looking for visible in the pane above it.
#:
#: The position is signed. A monitor placed left of or above the primary one
#: starts at a negative coordinate, so a pattern that only accepted digits
#: would drop every window on it -- which is the half of a two-monitor setup
#: somebody is most likely to be flying the G1000 on.
_WINDOW = re.compile(
    rf"hwnd=(?P<hwnd>\S+)\s+pid=(?P<pid>\d+)\s+(?P<width>\d+)x(?P<height>\d+)\s+"
    rf"at\s+(?P<x>-?\d+),(?P<y>-?\d+)\s+"
    rf"class=(?P<cls>{_QUOTED})\s+title=(?P<title>{_QUOTED})\s*$"
)


@dataclass(frozen=True)
class WindowLine:
    """One window the daemon listed."""

    hwnd: str
    pid: int
    width: int
    height: int
    class_name: str
    title: str
    x: int = 0
    y: int = 0

    @property
    def size(self) -> str:
        return f"{self.width}x{self.height}"

    @property
    def position(self) -> str:
        return f"{self.x},{self.y}"


def parse_window(line: str) -> WindowLine | None:
    """One listed window out of a log line, or None if it is not one.

    The quoted halves are turned back into strings by ``ast.literal_eval``,
    which is the exact inverse of the ``repr`` that wrote them -- so a title
    containing a quote, a backslash or a tab arrives as the title, rather than
    as the source text that spells it.
    """
    match = _WINDOW.search(line)
    if match is None:
        return None
    try:
        class_name = ast.literal_eval(match.group("cls"))
        title = ast.literal_eval(match.group("title"))
    except (SyntaxError, ValueError):  # not a repr after all
        return None
    if not isinstance(class_name, str) or not isinstance(title, str):
        return None
    return WindowLine(
        hwnd=match.group("hwnd"),
        pid=int(match.group("pid")),
        width=int(match.group("width")),
        height=int(match.group("height")),
        class_name=class_name,
        title=title,
        x=int(match.group("x")),
        y=int(match.group("y")),
    )


# ---------------------------------------------------------------------------
# `calibrate`
# ---------------------------------------------------------------------------

#: "[pfd] frame 1288x832 source=image:..." and the auto-detected geometry
#: printed under it, both from ``cmd_calibrate``. The header is what says
#: which display the numbers below belong to.
_FRAME_HEADER = re.compile(
    r"\[(?P<display>[A-Za-z0-9_.-]+)\]\s+frame\s+(?P<width>\d+)x(?P<height>\d+)"
)
_AUTO_DETECT = re.compile(
    r"auto-detect:\s*x=(?P<x>[\d.]+)\s+y=(?P<y>[\d.]+)\s+w=(?P<w>[\d.]+)\s+h=(?P<h>[\d.]+)"
)

#: The geometry keys ``calibrate`` suggests. Not the whole of StripGeometry:
#: auto-detect finds the band, not the trim inside each cell.
DETECTED_KEYS = ("x", "y", "w", "h")


def parse_calibration(lines: Iterable[str]) -> dict[str, dict[str, float]]:
    """The geometry ``calibrate`` suggested, per display.

    A display only appears if its auto-detect succeeded -- the command prints
    a sentence instead of numbers when it finds no dark softkey band, and a
    button offering to apply nothing is worse than a button that stays off.
    """
    found: dict[str, dict[str, float]] = {}
    current = ""
    for line in lines:
        header = _FRAME_HEADER.search(line)
        if header:
            current = header.group("display")
            continue
        detected = _AUTO_DETECT.search(line)
        if detected and current:
            found[current] = {key: float(detected.group(key)) for key in DETECTED_KEYS}
    return found


# ---------------------------------------------------------------------------
# `dump-colors`
# ---------------------------------------------------------------------------

#: A row of the table ``cmd_dump_colors`` prints, under a "[pfd]  ring = ..."
#: header that says which display it belongs to:
#:
#:      4   250 250 250      0   0 250   white     1
_COLOR_HEADER = re.compile(r"^\[(?P<display>[A-Za-z0-9_.-]+)\]\s+ring")
_COLOR_ROW = re.compile(
    r"^\s*(?P<cell>\d+)\s+(?P<b>\d+)\s+(?P<g>\d+)\s+(?P<r>\d+)\s+"
    r"(?P<h>\d+)\s+(?P<s>\d+)\s+(?P<v>\d+)\s+(?P<name>\S+)\s+(?P<bg>\d+)\s*$"
)


@dataclass(frozen=True)
class ColorRow:
    """One cell's measured background, as ``dump-colors`` printed it."""

    display: str
    cell: int
    bgr: tuple[int, int, int]
    hsv: tuple[int, int, int]
    name: str
    background: int


def parse_colors(lines: Iterable[str]) -> list[ColorRow]:
    """Every measured cell in ``dump-colors`` output, in the order printed."""
    rows: list[ColorRow] = []
    display = ""
    for line in lines:
        header = _COLOR_HEADER.search(line)
        if header:
            display = header.group("display")
            continue
        match = _COLOR_ROW.match(line)
        if match is None:
            continue
        rows.append(ColorRow(
            display=display,
            cell=int(match.group("cell")),
            bgr=tuple(int(match.group(k)) for k in ("b", "g", "r")),  # type: ignore[arg-type]
            hsv=tuple(int(match.group(k)) for k in ("h", "s", "v")),  # type: ignore[arg-type]
            name=match.group("name"),
            background=int(match.group("bg")),
        ))
    return rows


# ---------------------------------------------------------------------------
# `screen-template`
# ---------------------------------------------------------------------------

#: What ``cmd_screen_template`` prints the block with. Everything from here to
#: the end is meant to be appended to screens.toml -- including the commented
#: "CHECK THESE" notes after it, which are worth keeping in the file.
SCREEN_MARKER = "[[screen]]"


def parse_screen_block(lines: Iterable[str]) -> list[str]:
    """The ``[[screen]]`` block out of ``screen-template`` output.

    Empty when there is none. Trailing blank lines are dropped; nothing else
    is, because the command's own comments about cells it read unconfidently
    belong in the file beside the block they are about.
    """
    block: list[str] = []
    for line in lines:
        if line.strip().startswith(SCREEN_MARKER):
            block = [line.rstrip()]
        elif block:
            block.append(line.rstrip())
    while block and not block[-1].strip():
        block.pop()
    return block


# ---------------------------------------------------------------------------
# `tune`
# ---------------------------------------------------------------------------

#: The block ``tuning.result_block`` prints -- valid TOML on its own, so it is
#: parsed with the real parser rather than a pattern invented here. These are
#: exactly the values the Settings form already edits (psm, threshold,
#: upscale, sharpen_ladder), and a second notation for them would be one more
#: way to disagree with the file they end up in.
TUNING_MARKER = "[tuning_result]"


def parse_tuning_result(lines: Iterable[str]) -> dict[str, Any] | None:
    """The settings ``tune`` suggested, or None if it found nothing to suggest.

    The block runs from the marker to the next blank line -- ``tune`` always
    prints it last when it runs at all, but a bad truth file makes it exit
    before printing anything, and there is nothing to parse then.
    """
    block: list[str] = []
    for line in lines:
        if line.strip() == TUNING_MARKER:
            block = [line.rstrip()]
        elif block:
            if not line.strip():
                break
            block.append(line.rstrip())
    if not block:
        return None
    try:
        data = tomllib.loads("\n".join(block))
    except tomllib.TOMLDecodeError:
        return None
    result = data.get("tuning_result")
    return result if isinstance(result, dict) else None


#: Log levels as the daemon's format string writes them, longest first so
#: "WARNING" is not shadowed by a prefix match on a shorter level.
_LEVELS = ("CRITICAL", "WARNING", "ERROR", "DEBUG", "INFO")


def classify(line: str) -> str:
    """Severity of a log line, for colouring the output pane.

    Returns one of error / warning / debug / info / plain. "plain" is a line
    with no level in it at all, which is most command output: the subcommands
    print their results rather than logging them.
    """
    for level in _LEVELS:
        if re.search(rf"\b{level}\b", line):
            return {
                "CRITICAL": "error", "ERROR": "error", "WARNING": "warning",
                "DEBUG": "debug", "INFO": "info",
            }[level]
    return "plain"


#: Lines the daemon logs when a display is not delivering frames. The Monitor tab
#: turns these into a visible state rather than a line that scrolls away,
#: because "nothing is happening" is the failure a new user hits first.
_STARVED = re.compile(r"no frames from (?P<display>\S+) after")
_RECOVERED = re.compile(r"(?P<display>\S+) is delivering frames again")


def parse_health(line: str) -> tuple[str, bool] | None:
    """(display, healthy) when a line reports a display starting or stopping.

    None when the line says nothing about it.
    """
    starved = _STARVED.search(line)
    if starved:
        return starved.group("display"), False
    recovered = _RECOVERED.search(line)
    if recovered:
        return recovered.group("display"), True
    return None


# -- the waiting daemon's state lines ----------------------------------------
#
# `run` waits for X-Plane and for each display's window, and logs a short line
# on every transition (monitor.py). These are built from monitor's own format
# constants rather than retyped, and tests/test_gui_logparse.py feeds them the
# lines a real CaptureMonitor logs, laid out with main's real log format.

#: What a state line says, as ``CaptureState.state``.
XPLANE_WAITING = "xplane-waiting"
XPLANE_FOUND = "xplane-found"
CAPTURING = "capturing"
WINDOW_LOST = "window-lost"
WINDOW_MISSING = "window-missing"

#: The same character set a display key is read with in a label row.
_DISPLAY_KEY = r"(?P<display>[A-Za-z0-9_.-]+)"


def _state_pattern(message: str) -> re.Pattern[str]:
    """A message format from monitor.py, as a regex anchored to a whole message.

    Anchored after the logger's ``": "`` (or at the start, for a bare message)
    and at the end of the line, so a window title that happens to contain the
    words -- WgcCapture logs one as ``capturing hwnd=... title='...'`` -- does
    not read as a state change.
    """
    body = re.escape(message).replace(re.escape("%s"), _DISPLAY_KEY)
    return re.compile(rf"(?:^|:\s){body}$")


_STATE_LINES = (
    (_state_pattern(monitor.WAITING_FOR_XPLANE), XPLANE_WAITING),
    (_state_pattern(monitor.XPLANE_FOUND), XPLANE_FOUND),
    (_state_pattern(monitor.CAPTURING), CAPTURING),
    (_state_pattern(monitor.WINDOW_LOST), WINDOW_LOST),
    (_state_pattern(monitor.WINDOW_MISSING), WINDOW_MISSING),
)


@dataclass(frozen=True)
class CaptureState:
    """One transition the waiting daemon reported.

    ``display`` is None for the two lines about X-Plane itself.
    """

    state: str
    display: str | None = None


def parse_capture_state(line: str) -> CaptureState | None:
    """The transition one log line reports, or None if it reports none."""
    text = line.rstrip()
    for pattern, state in _STATE_LINES:
        match = pattern.search(text)
        if match:
            return CaptureState(state, match.groupdict().get("display"))
    return None


# -- which aircraft profile is in use ----------------------------------------
#
# `run` logs one line each time the loaded aircraft changes, saying which
# profile's pages now apply (aircraft.py); `profiles --icao/--acf/--live`
# prints the same line. Built from aircraft.py's own format constants, and
# tests/test_gui_logparse.py feeds this the lines a real ProfileTracker logs.

#: What a profile line says, as ``ProfileLine.outcome`` -- the same words as
#: ``profiles.Selection.outcome``.
PROFILE_SELECTED = "profile"
PROFILE_DEFAULT = "default"
PROFILE_AMBIGUOUS = "ambiguous"
PROFILE_UNKNOWN = "unknown"


def _profile_pattern(message: str, *groups: str) -> re.Pattern[str]:
    """One of aircraft.py's formats as a regex over a whole message.

    The ICAO code is read up to the first `` (``; the .acf name greedily up to
    the last ``): ``, because a file name can hold spaces and parentheses of
    its own ("Cessna 172 (G1000).acf") and an ICAO code does not. The profile
    key is everything between the final pair of quotes, apostrophes included.
    """
    body = re.escape(message)
    for group in groups:
        pattern = {
            "icao": r"(?P<icao>.*?)",
            "acf": r"(?P<acf>.*)",
            "profile": r"(?P<profile>.*)",
            "tied": r"(?P<tied>.*)",
        }[group]
        body = body.replace(re.escape("%s"), pattern, 1)
    return re.compile(rf"(?:^|:\s){body}$")


_PROFILE_LINES = (
    (_profile_pattern(aircraft.AIRCRAFT_PROFILE, "icao", "acf", "profile"), PROFILE_SELECTED),
    (_profile_pattern(aircraft.AIRCRAFT_AMBIGUOUS, "icao", "acf", "tied"), PROFILE_AMBIGUOUS),
    (_profile_pattern(aircraft.AIRCRAFT_DEFAULT, "icao", "acf"), PROFILE_DEFAULT),
    (_profile_pattern(aircraft.AIRCRAFT_UNKNOWN), PROFILE_UNKNOWN),
)


@dataclass(frozen=True)
class ProfileLine:
    """Which pages apply now, and for which aircraft.

    ``icao`` and ``acf`` are "" where the daemon could not read them;
    ``profile`` is the selected profile's key, or None when the default pages
    apply.
    """

    outcome: str
    icao: str = ""
    acf: str = ""
    profile: str | None = None


def parse_profile_line(line: str) -> ProfileLine | None:
    """The profile change one log line reports, or None if it reports none."""
    text = line.rstrip()
    for pattern, outcome in _PROFILE_LINES:
        match = pattern.search(text)
        if not match:
            continue
        found = match.groupdict()

        def field(name: str) -> str:
            value = found.get(name) or ""
            return "" if value == aircraft.UNREAD else value

        return ProfileLine(
            outcome=outcome,
            icao=field("icao"),
            acf=field("acf"),
            profile=found.get("profile"),
        )
    return None


# -- the NAV/COM tuning box ----------------------------------------------------
#
# Three things, all produced by radios.py's own format constants:
#
# * `run` logs one INFO line when a box's published answer changes
#   (RADIO_SELECTED / RADIO_UNKNOWN) -- what the Monitor tab should show;
# * `run -v` logs one DEBUG line when one display's verdict changes, with each
#   row's cyan fraction (RADIO_DETAIL);
# * `dump-radios` prints a block per box (DUMP_REGION / DUMP_ROW /
#   DUMP_VERDICT) -- what a calibration editor should show.
#
# tests/test_gui_logparse.py feeds each of these the real producer's output.

#: The box names, as radios.py publishes them.
_RADIO_BOX = r"(?P<box>" + "|".join(re.escape(box) for box in radios.RADIO_BOXES) + r")"
_RADIO_SELECTED = re.compile(
    rf"(?:^|:\s)radio {_RADIO_BOX}: (?P<row>\d+) \({_DISPLAY_KEY}\)$"
)
_RADIO_UNKNOWN = re.compile(rf"(?:^|:\s)radio {_RADIO_BOX}: unknown$")
_RADIO_DETAIL = re.compile(
    rf"(?:^|:\s){_DISPLAY_KEY} radio {_RADIO_BOX}: (?P<row>\d+)  "
    r"cyan (?P<first>[\d.]+) / (?P<second>[\d.]+)  (?P<reason>.*)$"
)


@dataclass(frozen=True)
class RadioLine:
    """A box's published answer changed: ``row`` 1 or 2 and the display it
    was read from, or 0 (unknown) and None."""

    box: str
    row: int = radios.UNKNOWN
    display: str | None = None


def parse_radio_line(line: str) -> RadioLine | None:
    """The radio answer one log line reports, or None if it reports none."""
    text = line.rstrip()
    match = _RADIO_SELECTED.search(text)
    if match:
        return RadioLine(match.group("box"), int(match.group("row")), match.group("display"))
    match = _RADIO_UNKNOWN.search(text)
    if match:
        return RadioLine(match.group("box"))
    return None


@dataclass(frozen=True)
class RadioDetail:
    """One display's verdict for one box, as ``run -v`` logged it."""

    display: str
    box: str
    row: int
    fractions: tuple[float, float]
    reason: str


def parse_radio_detail(line: str) -> RadioDetail | None:
    """The per-display radio verdict on one ``-v`` line, or None."""
    match = _RADIO_DETAIL.search(line.rstrip())
    if match is None:
        return None
    return RadioDetail(
        display=match.group("display"),
        box=match.group("box"),
        row=int(match.group("row")),
        fractions=(float(match.group("first")), float(match.group("second"))),
        reason=match.group("reason"),
    )


_DUMP_REGION = re.compile(
    rf"^\[{_DISPLAY_KEY}\] {_RADIO_BOX}  x=(?P<x>[\d.]+) y=(?P<y>[\d.]+) "
    r"w=(?P<w>[\d.]+) h=(?P<h>[\d.]+)  crop (?P<cw>\d+)x(?P<ch>\d+) px\s*$"
)
_DUMP_ROW = re.compile(
    r"^\s+row (?P<row>\d+)  cyan (?P<fraction>[\d.]+)  \((?P<cyan>\d+) of "
    r"(?P<pixels>\d+) px\)  median HSV (?P<hsv>-|\d+ \d+ \d+)\s*$"
)
_DUMP_VERDICT = re.compile(r"^\s+verdict (?P<row>\d+)  (?P<reason>.*?)\s*$")


@dataclass(frozen=True)
class RadioDumpRow:
    """One half of a box, as ``dump-radios`` measured it."""

    row: int
    fraction: float
    cyan: int
    pixels: int
    #: Median HSV of the half's coloured pixels; None when it has none.
    hsv: tuple[int, int, int] | None


@dataclass(frozen=True)
class RadioDump:
    """One box on one display, as ``dump-radios`` printed it."""

    display: str
    box: str
    #: The configured rectangle, fractions of the frame: x, y, w, h.
    rect: tuple[float, float, float, float]
    #: What that made on this frame, in pixels: width, height.
    crop: tuple[int, int]
    rows: tuple[RadioDumpRow, ...] = ()
    #: None until the block's verdict line has been read.
    verdict: int | None = None
    reason: str = ""


def parse_radio_dump(lines: Iterable[str]) -> list[RadioDump]:
    """Every box in ``dump-radios`` output, in the order printed.

    A block whose verdict line never arrived -- a command that died part way
    through -- is still returned, with ``verdict`` None, so the rows it did
    measure are not lost.
    """
    found: list[RadioDump] = []
    current: RadioDump | None = None
    rows: list[RadioDumpRow] = []

    def close() -> None:
        if current is not None:
            found.append(RadioDump(
                current.display, current.box, current.rect, current.crop,
                tuple(rows), current.verdict, current.reason,
            ))

    for line in lines:
        region = _DUMP_REGION.match(line)
        if region:
            close()
            current = RadioDump(
                display=region.group("display"),
                box=region.group("box"),
                rect=tuple(float(region.group(k)) for k in ("x", "y", "w", "h")),  # type: ignore[arg-type]
                crop=(int(region.group("cw")), int(region.group("ch"))),
            )
            rows = []
            continue
        if current is None:
            continue
        row = _DUMP_ROW.match(line)
        if row:
            hsv_text = row.group("hsv")
            rows.append(RadioDumpRow(
                row=int(row.group("row")),
                fraction=float(row.group("fraction")),
                cyan=int(row.group("cyan")),
                pixels=int(row.group("pixels")),
                hsv=None if hsv_text == "-" else tuple(int(v) for v in hsv_text.split()),  # type: ignore[arg-type]
            ))
            continue
        verdict = _DUMP_VERDICT.match(line)
        if verdict:
            current = RadioDump(
                current.display, current.box, current.rect, current.crop, (),
                int(verdict.group("row")), verdict.group("reason"),
            )
    close()
    return found
