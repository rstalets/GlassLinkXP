"""Read the daemon's own log lines back into structured labels.

The Monitor page shows a live board of the twelve softkeys, and the numbers on it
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

import re
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass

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
#: the user's to edit, and "|" is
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
# `screen-template`
# ---------------------------------------------------------------------------

#: The lines of the ``[[screen]]`` block ``cmd_screen_template`` prints that
#: carry something, and its note of each key it read too unsurely to trust:
#:
#:     #   cell 5: 'S' at 15%
_BLOCK_LINE = re.compile(r"^(?:match|labels) = \{")
_SHAKY = re.compile(r"^#\s+cell (?P<cell>\d+): .* at (?P<confidence>\d+)%\s*$")


@dataclass(frozen=True)
class PageReading:
    """A softkey page as ``screen-template`` read it off a display."""

    labels: dict[int, str]
    #: The keys it proposes to identify the page by.
    match: frozenset[int]
    #: Cells read below the floor, and how confidently.
    shaky: dict[int, int]


def parse_page(lines: Iterable[str]) -> PageReading | None:
    """What ``screen-template`` read, or None if it printed no page.

    Only the block's own lines are taken, so a log line among them does no
    harm.
    """
    kept: list[str] = []
    shaky: dict[int, int] = {}
    for line in lines:
        line = line.rstrip()
        if _BLOCK_LINE.match(line):
            kept.append(line)
        note = _SHAKY.match(line)
        if note:
            shaky[int(note.group("cell"))] = int(note.group("confidence"))
    try:
        data = tomllib.loads("\n".join(kept))
    except tomllib.TOMLDecodeError:
        return None
    if "labels" not in data:
        return None
    return PageReading({int(k): v for k, v in data["labels"].items()},
                       frozenset(int(k) for k in data.get("match", {})), shaky)


# ---------------------------------------------------------------------------
# any command's output
# ---------------------------------------------------------------------------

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


#: What ``main.LOG_FORMAT`` puts before a message.
_PREFIX = re.compile(rf"^\S+ (?:{'|'.join(_LEVELS)})\s+[\w.]+: ")


def failure_reason(lines: Iterable[str]) -> str:
    """Why a command that failed did: the last error it logged, else the last
    thing it said (a traceback ends with its exception)."""
    last = error = ""
    for line in lines:
        if line.strip():
            last = line.strip()
            if classify(line) == "error":
                error = last
    return _PREFIX.sub("", error or last)


#: Lines the daemon logs when a display is not delivering frames. The Monitor page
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
    #: The profiles that match equally well, as the daemon listed them.
    tied: str = ""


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
            tied=found.get("tied") or "",
        )
    return None


# -- the NAV/COM tuning box ----------------------------------------------------
#
# Two things, both produced by radios.py's own format constants:
#
# * `run` logs one INFO line when a box's published answer changes
#   (RADIO_SELECTED / RADIO_UNKNOWN), which the Monitor page shows;
# * `dump-radios` prints a block per box (DUMP_REGION / DUMP_ROW /
#   DUMP_VERDICT), which the NAV/COM editor shows.
#
# tests/test_gui_logparse.py feeds each of these the real producer's output.

#: The box names, as radios.py publishes them.
_RADIO_BOX = r"(?P<box>" + "|".join(re.escape(box) for box in radios.RADIO_BOXES) + r")"
_RADIO_SELECTED = re.compile(
    rf"(?:^|:\s)radio {_RADIO_BOX}: (?P<row>\d+) \({_DISPLAY_KEY}\)$"
)
_RADIO_UNKNOWN = re.compile(rf"(?:^|:\s)radio {_RADIO_BOX}: unknown$")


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
