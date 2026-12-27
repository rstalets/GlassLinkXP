"""Is each part of the chain working, right now? What the Monitor page says is
wrong, and which page puts it right.

No Tk in here: the rules are tested against plain facts
(``tests/test_gui_wizard.py``), gathered by ``tabs.MonitorPage`` from what the
running daemon has logged.

Reading the strip is judged against the label vocabulary, and on purpose not
against a threshold: a strip in the wrong place reads *nothing* (the bezel has
no glyphs) or reads garbage, and both are visible without choosing a number. A
blank cell is a correct reading of a blank softkey, so the problem is every
cell blank, or most labels not being labels. One or two unknown labels are
not: an aircraft with a key the vocabulary lacks is read correctly.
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

#: The links in the chain, in order.
XPLANE = "xplane"
WINDOWS = "windows"
STRIP = "strip"

#: What puts each one right: the key of a page (``tabs.PAGES``), and the words
#: of the link to it.
FIX = {
    WINDOWS: ("aircraft", "Choose its window"),
    STRIP: ("strip", "Move the strip"),
}


@dataclass(frozen=True)
class Check:
    key: str
    state: str
    detail: str


@dataclass(frozen=True)
class Facts:
    """What the window knows, gathered for :func:`checks`.

    Built from ``status.DaemonStatus`` by the page.
    """

    running: bool = False
    #: The daemon reads saved PNGs (``--image``), not live windows.
    offline: bool = False
    #: "" / logparse.XPLANE_WAITING / logparse.XPLANE_FOUND
    xplane: str = ""
    #: display key -> logparse capture state
    windows: Mapping[str, str] = field(default_factory=dict)
    #: display key -> the window title it is looked for by, for this aircraft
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
    says nothing about where the strip is.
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
    )


def problem(facts: Facts) -> Check | None:
    """The first thing wrong, or None. First, because a window that is not
    there also explains a strip that reads nothing."""
    return next((check for check in checks(facts) if check.state == PROBLEM), None)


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
        return Check(WINDOWS, PROBLEM, "Looking for a window called "
                     + " and ".join(facts.titles.get(k) or k for k in lost))
    return Check(WINDOWS, WAITING, "Opening " + ", ".join(facts.titles.get(k) or k
                                                         for k in missing))


def _strip(facts: Facts) -> Check:
    if not facts.running:
        return Check(STRIP, IDLE, "Not running")
    if not facts.rows:
        return Check(STRIP, WAITING, "Waiting for a frame")
    read = reading(facts.rows, facts.vocabulary)
    if read.labels == 0:
        return Check(STRIP, PROBLEM, "No softkey labels can be read")
    if 2 * len(read.unknown) > read.labels:
        shown = ", ".join(read.unknown[:3]) + ("…" if len(read.unknown) > 3 else "")
        return Check(STRIP, PROBLEM, f"Most labels are not recognised: {shown}")
    noun = "label" if read.labels == 1 else "labels"
    return Check(STRIP, DONE, f"{read.labels} {noun} read")
