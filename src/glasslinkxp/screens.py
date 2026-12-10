"""Identify which softkey page is showing, and fill in what OCR could not read.

The high-confidence labels on a strip are enough to say *which page* you are
looking at: IDENT, BKSP and BACK in cells 9-11 means the transponder keypad,
and nothing else. The keypad's layout is fixed and known, so once the page is
identified the low-confidence cells do not need to be recognised at all --
they can be looked up.

This is the opposite way round from OCR. Instead of asking "what does this
glyph say?" of a 10-pixel digit, it asks "which page is this?" of the labels
that read cleanly, and takes the rest from the page definition. The hard cells
are exactly the ones a page lookup answers for free.

Rules live in a TOML file so the library grows without touching the code:

    [[screen]]
    name = "xpdr-code"
    display = "pfd"
    match  = { 9 = "IDENT", 10 = "BKSP", 11 = "BACK" }
    labels = { 1 = "0", 2 = "1", 3 = "2" }

That file is the *default* set of pages. Most pages are only right for one
aircraft, and an aircraft profile (``profiles.py``) carries its own
``[[screen]]`` blocks, read by :func:`parse_screens` like these, which replace
the default ones while that aircraft is loaded.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

LOG = logging.getLogger(__name__)


class ScreenError(Exception):
    """A malformed screen definition."""


@dataclass(frozen=True)
class Screen:
    """One softkey page: how to recognise it, and what it should read."""

    name: str
    display: str
    match: dict[int, str] = field(default_factory=dict)
    labels: dict[int, str] = field(default_factory=dict)

    @property
    def specificity(self) -> int:
        """How many cells must agree. More specific pages win a tie."""
        return len(self.match)


def _cells(raw, where: str) -> dict[int, str]:
    out: dict[int, str] = {}
    if not isinstance(raw, dict):
        raise ScreenError(f"{where} must be a table of cell = \"LABEL\", got {raw!r}")
    for key, value in raw.items():
        try:
            index = int(key)
        except (TypeError, ValueError) as exc:
            raise ScreenError(f"{where}: {key!r} is not a cell number") from exc
        if index < 1:
            raise ScreenError(f"{where}: cells are numbered from 1, got {index}")
        out[index] = str(value).strip().upper()
    return out


def parse_screens(raw: Mapping[str, Any], where: str) -> list[Screen]:
    """The ``[[screen]]`` blocks of an already-parsed TOML document.

    The one reader of the page format. ``screens.toml`` is read through it,
    and so is every aircraft profile (``profiles.py``), so a page written for
    one is a page written for the other -- copying a block between them is
    the whole of moving a page into a profile.
    """
    entries = raw.get("screen", [])
    if not isinstance(entries, list):
        raise ScreenError(f"{where}: [[screen]] must be an array of tables")
    screens = []
    for entry in entries:
        if not isinstance(entry, Mapping):
            raise ScreenError(f"{where}: every [[screen]] must be a table")
        name = str(entry.get("name", "")).strip()
        if not name:
            raise ScreenError(f"{where}: every [[screen]] needs a name")
        display = str(entry.get("display", "")).strip()
        if not display:
            raise ScreenError(f"{where}: screen {name!r} needs a display")
        screen = Screen(
            name=name,
            display=display,
            match=_cells(entry.get("match", {}), f"screen {name!r} match"),
            labels=_cells(entry.get("labels", {}), f"screen {name!r} labels"),
        )
        if not screen.match:
            raise ScreenError(f"screen {name!r} has no match cells, so it would match anything")
        screens.append(screen)
    return screens


#: How many cells a recorded page is identified by. Two or three, never the
#: whole page: *every* match cell has to read above ``screen_match_confidence``
#: on the same frame, and lookup only runs on frames where some cell read
#: badly -- so each cell added to ``match`` is one more way for the page to go
#: unrecognised on exactly the frame it was written to help. A page recorded
#: with all eight of its confident cells as ``match`` (the SR22 profile once
#: shipped that way) stopped matching whenever its weakest -- XPDR, live at 86
#: against a floor of 85 -- dipped once.
MATCH_CELLS = 3

#: Background classes (``color.py``) a softkey is drawn on only while it is in
#: some state -- selected (white), or an annunciation (yellow, red). Its label
#: may be the page's, but whether it is drawn that way is not, so it never
#: identifies the page.
_STATEFUL_BACKGROUNDS = frozenset({1, 2, 3})
#: Of those, the ones that are not part of the page at all: cell 12 reads
#: CAUTION or WARNING only while one is active.
_ANNUNCIATION_BACKGROUNDS = frozenset({2, 3})


def choose_match_cells(cells, floor: float, count: int = MATCH_CELLS) -> dict[int, str]:
    """The few cells of one reading best fit to identify its page.

    ``cells`` are a display's ``CellResult`` s. Only cells read at or above
    ``floor`` on a black background are candidates; of those, a label the
    vocabulary knows exactly ranks first (a near-miss reading of it still
    snaps to it), then the higher confidence, then the lower cell number.
    Returns ``{cell: label}`` with at most ``count`` entries.
    """
    candidates = [
        c for c in cells
        if c.text and not c.blank and c.confidence >= floor
        and c.background not in _STATEFUL_BACKGROUNDS
    ]
    candidates.sort(key=lambda c: (-(c.match_score >= 1.0), -c.confidence, c.index))
    return {c.index + 1: c.text for c in sorted(candidates[:count], key=lambda c: c.index)}


def page_labels(cells) -> dict[int, str]:
    """``{cell: label}`` for everything on a page that belongs to it.

    Every cell that read as something, except an annunciation: CAUTION or
    WARNING in cell 12 is there only while one is active, and as a page label
    it would turn a shaky reading of the other into it.
    """
    return {
        c.index + 1: c.text for c in cells
        if c.text and not c.blank and c.background not in _ANNUNCIATION_BACKGROUNDS
    }


def load_screens(path: str | Path | None) -> list[Screen]:
    if not path:
        return []
    file = Path(path)
    if not file.is_file():
        LOG.debug("no screen definitions at %s", file)
        return []
    import tomllib

    try:
        raw = tomllib.loads(file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ScreenError(f"could not read {file}: {exc}") from exc

    screens = parse_screens(raw, str(file))
    LOG.info("loaded %d screen definition(s) from %s", len(screens), file)
    return screens


class ScreenLibrary:
    """The known pages, and the lookup that applies them to a strip."""

    def __init__(self, screens: list[Screen] | None = None, source: str = "") -> None:
        self.screens = screens or []
        #: Where these pages came from, for the debug line that reports none
        #: matched: the default file, or an aircraft profile. Empty when the
        #: caller did not say.
        self.source = source

    @classmethod
    def load(cls, path: str | Path | None) -> "ScreenLibrary":
        return cls(load_screens(path), source=str(path or ""))

    def identify(
        self, display: str, labels: dict[int, str], confidences: dict[int, float], floor: float
    ) -> Screen | None:
        """The page whose match cells all agree, read confidently.

        Every match cell must be present, equal, and above ``floor``: an
        identification built on a guess would propagate that guess into every
        cell it fills. Ties go to the more specific page; genuine ambiguity
        returns nothing rather than picking one.
        """
        candidates = []
        for screen in self.screens:
            if screen.display != display:
                continue
            if all(
                labels.get(cell) == expected and confidences.get(cell, 0.0) >= floor
                for cell, expected in screen.match.items()
            ):
                candidates.append(screen)
        if not candidates:
            return None
        candidates.sort(key=lambda s: s.specificity, reverse=True)
        if len(candidates) > 1 and candidates[0].specificity == candidates[1].specificity:
            LOG.warning(
                "screens %s and %s both match equally well; not applying either",
                candidates[0].name, candidates[1].name,
            )
            return None
        return candidates[0]

    def __len__(self) -> int:
        return len(self.screens)
