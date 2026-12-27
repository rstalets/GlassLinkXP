"""What the running daemon has said about itself, gathered in one place.

The daemon reports its state in log lines -- waiting for X-Plane, a window
captured or lost, a display starved of frames, which aircraft profile is in
use, which NAV/COM row is selected -- and ``logparse`` reads each of them
back. This is where those readings are *kept*: one object, fed every line
the daemon writes, that the pages, the header and the tray icon all describe
the daemon from. So they cannot disagree, and none of them parses anything
itself.

No Tk in here: every rule about what to show is tested without a display
(``tests/test_gui_status.py``), fed the lines the real producers log.

Two rules worth knowing:

* **Nothing outlives the run that said it.** :meth:`DaemonStatus.start` and
  :meth:`stop` forget everything. A stopped daemon has not "selected profile
  sr22"; it has stopped, and a label still saying so would be describing a
  process that no longer exists.
* **Waiting for X-Plane hides the rest.** While the sim is not there the last
  aircraft and radio rows are history, not state, so the short summaries the
  tray uses leave them out rather than show them as if current, the radio
  rows and the last labels are forgotten, and the Monitor page's NAV/COM
  text and label board go blank (:attr:`DaemonStatus.waiting_for_xplane`).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from ..config import RADIO_BOXES
from . import logparse
from .logparse import CaptureState, ProfileLine, RadioLine

#: ``DaemonStatus.level`` values: the Monitor page colours its state line by
#: them, and the header pill and the tray tooltip read them.
STOPPED = "stopped"
WAITING = "waiting"
WARNING = "warning"
RUNNING = "running"

@dataclass
class DaemonStatus:
    """The daemon's state, as its own log lines have described it so far."""

    running: bool = False
    #: "" (nothing said -- a run from saved frames never says), or
    #: logparse.XPLANE_WAITING / XPLANE_FOUND.
    xplane: str = ""
    #: display -> logparse.CAPTURING / WINDOW_LOST / WINDOW_MISSING
    windows: dict[str, str] = field(default_factory=dict)
    #: Displays the daemon has reported as delivering no frames.
    starved: set[str] = field(default_factory=set)
    #: The last aircraft-profile line, or None before the first.
    profile: ProfileLine | None = None
    #: box -> the last answer logged for it. A box with no entry has never
    #: had an answer: not configured, or not read yet.
    radios: dict[str, RadioLine] = field(default_factory=dict)
    #: display -> the labels last read off it. What the strip position is
    #: judged by.
    rows: dict[str, tuple[str, ...]] = field(default_factory=dict)

    # -- lifecycle -------------------------------------------------------------

    def start(self) -> None:
        self._forget()
        self.running = True

    def stop(self) -> None:
        self._forget()
        self.running = False

    def _forget(self) -> None:
        self.xplane = ""
        self.windows = {}
        self.starved = set()
        self.profile = None
        self.radios = {}
        self.rows = {}

    # -- feeding -----------------------------------------------------------------

    def saw_frames(self, display: str, labels: tuple[str, ...] = ()) -> bool:
        """A label row arrived for ``display``: it is delivering frames, and
        these are its labels. True if anything shown changed."""
        changed = self.rows.get(display) != labels
        self.rows[display] = labels
        if display in self.starved:
            self.starved.discard(display)
            return True
        return changed

    def feed(self, line: str) -> bool:
        """Take one line of the daemon's output. True if anything shown changed.

        A label row is not handled here -- the Monitor page parses those for its
        board and tells this about them through :meth:`saw_frames`, so a row
        is not parsed twice on every frame.
        """
        health = logparse.parse_health(line)
        if health is not None:
            display, healthy = health
            before = set(self.starved)
            if healthy:
                self.starved.discard(display)
            else:
                self.starved.add(display)
            return self.starved != before
        state = logparse.parse_capture_state(line)
        if state is not None:
            return self._capture(state)
        profile = logparse.parse_profile_line(line)
        if profile is not None:
            changed = profile != self.profile
            self.profile = profile
            return changed
        radio = logparse.parse_radio_line(line)
        if radio is not None:
            changed = self.radios.get(radio.box) != radio
            self.radios[radio.box] = radio
            return changed
        return False

    def _capture(self, state: CaptureState) -> bool:
        before = (self.xplane, dict(self.windows), set(self.starved))
        radios_before = (
            dict(self.radios)
            if state.display is None and state.state == logparse.XPLANE_WAITING
            else {}
        )
        if state.display is None:
            self.xplane = state.state
            if state.state == logparse.XPLANE_WAITING:
                # Every window went with the sim; what the displays were doing
                # before is not what they are doing now -- nor which row the
                # radios were on, which was read off those windows. Seen live:
                # the Monitor page still said "COM 1 (pfd), NAV 1 (mfd)" with
                # X-Plane quit. The daemon logs each box afresh on re-attach.
                self.windows = {}
                self.starved = set()
                self.radios = {}
                self.rows = {}
        else:
            self.windows[state.display] = state.state
            if state.state == logparse.CAPTURING:
                self.starved.discard(state.display)
        return (self.xplane, self.windows, self.starved) != before or bool(radios_before)

    # -- what to show ------------------------------------------------------------

    @property
    def waiting_for_xplane(self) -> bool:
        return self.running and self.xplane == logparse.XPLANE_WAITING

    def _waiting_windows(self) -> list[str]:
        return sorted(key for key, state in self.windows.items()
                      if state != logparse.CAPTURING)

    @property
    def level(self) -> str:
        """STOPPED, WAITING (for X-Plane), WARNING (a display not being read)
        or RUNNING."""
        if not self.running:
            return STOPPED
        if self.waiting_for_xplane:
            return WAITING
        if self.starved or self._waiting_windows():
            return WARNING
        return RUNNING

    def state_line(self) -> str:
        """The Monitor page's one-line state, which is also the tray's first word."""
        if not self.running:
            return "Stopped"
        if self.waiting_for_xplane:
            return "Waiting for X-Plane"
        if self.starved:
            return f"No frames from {' or '.join(k.upper() for k in sorted(self.starved))}"
        waiting = self._waiting_windows()
        if waiting:
            noun = "window" if len(waiting) == 1 else "windows"
            return f"Waiting for the {' and '.join(k.upper() for k in waiting)} {noun}"
        if self.xplane == logparse.XPLANE_FOUND and not self.windows:
            return "X-Plane found"
        return "Running"

    def aircraft_text(self, names: Mapping[str, str] = {}) -> str:  # noqa: B006 - read only
        """The aircraft as its profile names it, else as X-Plane does. ``names``
        is profile key -> name."""
        line = self.profile
        if (not self.running or line is None or self.waiting_for_xplane
                or line.outcome == logparse.PROFILE_UNKNOWN):
            return ""
        if line.outcome == logparse.PROFILE_SELECTED:
            return names.get(line.profile or "", line.profile or "")
        return " · ".join(part for part in (line.icao, line.acf) if part)

    @property
    def loaded_profile(self) -> str:
        """The key of the profile the daemon is using; "" when it is using none."""
        line = self.profile
        if not self.running or line is None or self.waiting_for_xplane:
            return ""
        return line.profile or ""

    def unprofiled(self) -> ProfileLine | None:
        """The loaded aircraft, when it has no profile of its own."""
        line = self.profile
        if (self.running and line is not None and not self.waiting_for_xplane
                and line.outcome == logparse.PROFILE_DEFAULT and (line.icao or line.acf)):
            return line
        return None

    def aircraft_short(self) -> str:
        """The aircraft in a word or two, for the tray; "" when not worth saying."""
        line = self.profile
        if not self.running or line is None or self.waiting_for_xplane:
            return ""
        if line.outcome == logparse.PROFILE_UNKNOWN:
            return ""
        who = line.icao or line.acf
        if line.outcome == logparse.PROFILE_SELECTED and line.profile:
            if not who or who.casefold() == line.profile.casefold():
                return line.profile
            return f"{who} ({line.profile})"
        return who

    def radio_short(self) -> str:
        """``COM1 NAV2``: each box with an answer, ``?`` for unknown."""
        if not self.running or self.waiting_for_xplane:
            return ""
        parts = []
        for box in RADIO_BOXES:
            line = self.radios.get(box)
            if line is None:
                continue
            parts.append(f"{box.upper()}{line.row if line.row else '?'}")
        return " ".join(parts)

    def radio_text(self) -> str:
        """Which row each box is on, for the Monitor page; "" before any answer."""
        if not self.running or self.waiting_for_xplane:
            return ""
        return " · ".join(
            f"{box.upper()} {self.radios[box].row or 'not clear'}"
            for box in RADIO_BOXES if box in self.radios)
