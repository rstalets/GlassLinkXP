"""The Setup page's checks: is each part of the chain working, right now?

No Tk in here. The page that draws this is ``tabs.SetupTab``; everything it
decides -- which step is done, which is waiting, which needs the user -- is
decided here, from facts the window already has, and tested without a display
(``tests/test_gui_wizard.py``).

Setup used to be a bar of seven steps the user walked through by pressing
Next, with a check behind some of them asking "does this look finished?" of
the *configuration*. Two things made that the wrong shape once the defaults
were measured (the strip position, the pop-out titles) rather than guessed:

* Nothing needs doing for most people, so a walkthrough is all Next.
* What matters is whether it *works*, and the window can see that: the daemon
  runs whenever the window is open, and says in its log whether X-Plane is
  there, which windows it is capturing and what it read off them.

So each step here is a live reading of the running daemon, and the only step
that asks anything of the user is the last one -- wiring the Stream Deck,
which nothing here can see.

Reading the strip is judged against the label vocabulary, and on purpose not
against a threshold: a strip in the wrong place reads *nothing* (the bezel has
no glyphs) or reads garbage, and both are visible without choosing a number.
A blank cell is a correct reading of a blank softkey, so blanks are neither
good nor bad -- but a frame where every cell of every display is blank is the
signature of a misplaced strip, and that is what the problem state means.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Mapping

from . import logparse

#: Check states.
DONE = "done"
WAITING = "waiting"
PROBLEM = "problem"
#: The daemon is not running, so there is nothing to read.
IDLE = "idle"

#: The steps, in order. Keys are what tests and the page refer to them by.
XPLANE = "xplane"
WINDOWS = "windows"
STRIP = "strip"
STREAM_DECK = "streamdeck"

TITLES = {
    XPLANE: "X-Plane",
    WINDOWS: "Pop-out windows",
    STRIP: "Softkey strip",
    STREAM_DECK: "Stream Deck buttons",
}

#: Which page fixes each step, by tab class name -- resolved through
#: ``tabs.tab_index`` so a renamed tab fails a test, not a user.
FIX_TAB = {
    WINDOWS: "WindowsTab",
    STRIP: "CalibrateTab",
}


@dataclass(frozen=True)
class Check:
    key: str
    state: str
    detail: str

    @property
    def title(self) -> str:
        return TITLES[self.key]


@dataclass(frozen=True)
class Facts:
    """What the window knows, gathered for :func:`checks`.

    Built from ``status.DaemonStatus`` by the page; a plain record here so the
    rules are tested against the cases rather than against a fake daemon.
    """

    running: bool = False
    #: The daemon reads saved PNGs (``--image``), not live windows.
    offline: bool = False
    #: "" / logparse.XPLANE_WAITING / logparse.XPLANE_FOUND
    xplane: str = ""
    #: display key -> logparse capture state
    windows: Mapping[str, str] = field(default_factory=dict)
    #: display key -> the window title configured for it
    titles: Mapping[str, str] = field(default_factory=dict)
    #: display key -> the last row of labels read off it
    rows: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    #: The known labels; empty when labels.txt could not be read.
    vocabulary: frozenset[str] = frozenset()
    aircraft: str = ""


@dataclass(frozen=True)
class Reading:
    """What the last rows say about the strip position."""

    cells: int
    labels: int
    unknown: tuple[str, ...]


def reading(rows: Mapping[str, Iterable[str]], vocabulary: frozenset[str]) -> Reading:
    """Count the labels in ``rows`` and those not in ``vocabulary``.

    With no vocabulary every label counts as known: an unreadable labels.txt
    is reported where it is edited, and must not turn this step red.
    """
    cells = labels = 0
    unknown: list[str] = []
    folded = {label.casefold() for label in vocabulary}
    for row in rows.values():
        for text in row:
            cells += 1
            text = text.strip()
            if not text:
                continue
            labels += 1
            if folded and text.casefold() not in folded:
                unknown.append(text)
    return Reading(cells, labels, tuple(unknown))


def checks(facts: Facts) -> tuple[Check, ...]:
    return (
        _xplane(facts),
        _windows(facts),
        _strip(facts),
        Check(STREAM_DECK, DONE if facts.rows else IDLE, "PilotsDeck addresses"),
    )


def _xplane(facts: Facts) -> Check:
    if not facts.running:
        return Check(XPLANE, IDLE, "Not running")
    if facts.offline:
        return Check(XPLANE, DONE, "Reading saved frames")
    if facts.xplane == logparse.XPLANE_WAITING:
        return Check(XPLANE, WAITING, "Waiting for X-Plane")
    if facts.xplane == logparse.XPLANE_FOUND or facts.windows:
        return Check(XPLANE, DONE, " · ".join(p for p in ("Connected", facts.aircraft) if p))
    return Check(XPLANE, WAITING, "Connecting")


def _windows(facts: Facts) -> Check:
    if not facts.running:
        return Check(WINDOWS, IDLE, "Not running")
    names = " · ".join(facts.titles.get(key) or key for key in facts.titles)
    if facts.offline:
        return Check(WINDOWS, DONE, "Saved frames")
    if facts.xplane == logparse.XPLANE_WAITING:
        return Check(WINDOWS, IDLE, names)
    missing = [key for key in facts.titles if facts.windows.get(key) != logparse.CAPTURING]
    if not missing:
        return Check(WINDOWS, DONE, names)
    lost = [key for key in missing if facts.windows.get(key) in
            (logparse.WINDOW_LOST, logparse.WINDOW_MISSING)]
    if lost:
        return Check(WINDOWS, PROBLEM,
                     "Not found: " + ", ".join(facts.titles.get(k) or k for k in lost))
    return Check(WINDOWS, WAITING, "Opening " + ", ".join(facts.titles.get(k) or k
                                                         for k in missing))


def _strip(facts: Facts) -> Check:
    if not facts.running:
        return Check(STRIP, IDLE, "Not running")
    if not facts.rows:
        return Check(STRIP, WAITING, "Waiting for a frame")
    read = reading(facts.rows, facts.vocabulary)
    if read.labels == 0:
        return Check(STRIP, PROBLEM, f"No labels in {read.cells} cells")
    if read.unknown:
        shown = ", ".join(read.unknown[:3]) + ("…" if len(read.unknown) > 3 else "")
        return Check(STRIP, PROBLEM, f"{len(read.unknown)} of {read.labels} not recognised: "
                                     f"{shown}")
    noun = "label" if read.labels == 1 else "labels"
    return Check(STRIP, DONE, f"{read.labels} {noun} read")
