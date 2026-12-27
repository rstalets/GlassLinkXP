"""Which displays are being captured, and bringing up the rest when they can be.

``run`` used to need X-Plane and both pop-outs on screen before it would
start: a capture finds its window when it is built and fails if there is none,
so the daemon died at the first missing window. A daemon that is started once
-- at login, from the tray -- and left running cannot work like that. X-Plane
is started and quit around it, aircraft are changed, pop-outs are closed, and
each of those is a reason to wait, not to exit.

So each display is in one of two states, and this class moves it between
them:

``waiting``
    No source. Every :data:`PROBE_INTERVAL` the desktop is asked whether
    X-Plane is up at all; when it is, window management runs (if it is on)
    and a source is built for each waiting display whose window is there.
    A display that cannot be captured yet stays waiting; the others do not
    wait for it. A window that turns up between management passes -- popped
    out by hand, or by a pass that did not wait for it -- gets a pass of its
    own as it is attached, so it is sized and placed like any other.

``capturing``
    A live source. The capture backend reports its window closing (WGC's
    ``on_closed``) and that sends the display straight back to waiting, with
    the next look due immediately rather than at the next probe -- a pop-out
    closed mid-flight is back within a cycle, as it always was.

"Never opened yet" and "closed" are the same state on purpose. They used to be
two mechanisms -- the constructor that had to succeed at startup, and a
reopen path for a window that closed later -- and the first had no way to
wait at all. With one state there is one way back to capturing, and it is the
same whether the window is late or gone.

Which window a display is found by can change under it: an aircraft profile may
name its own (``[windows]``, see ``profiles.py``). :meth:`CaptureMonitor.use_displays`
takes the new titles and sends a display whose title changed back to waiting,
exactly as if its window had closed; the others are not disturbed. And because
the titles are the loaded aircraft's, ``before_windows`` is called ahead of any
look that could act on them -- one that fires pop-out commands, or the first
after X-Plane appears. A pass made on the wrong title would see a pop-out that
is already open as missing and fire the command for it, which closes it.

Everything this needs from Windows -- is X-Plane up, build a source for a
display, run window management -- is handed in, so the whole state machine is
tested on Linux with fakes (``tests/test_monitor.py``). The real ones are wired
in ``main.cmd_run``.

The lines logged on each transition are the module-level format constants
below. They are a contract: ``gui/logparse.parse_capture_state`` reads them,
and its test produces its input by running this class, not by pasting a line.
"""

from __future__ import annotations

import logging
import time
from typing import Callable, Iterable

from .capture import CaptureError, FrameSource, WindowNotFound, window_lost
from .windowmgr import OPEN_POLL, OPEN_TIMEOUT

LOG = logging.getLogger(__name__)

#: How often a waiting display looks for X-Plane and for its window. One
#: EnumWindows per look, which costs about nothing; the interval is there so a
#: daemon left running all day with no sim does not enumerate the desktop at
#: the loop rate. A few seconds is far shorter than X-Plane takes to start, so
#: nothing is noticeably late.
PROBE_INTERVAL = 2.0

#: How long after a management pass that left a display without a window to
#: run another, doubling each time up to :data:`MANAGE_RETRY_MAX`. A pass fires
#: pop-out commands and, while nothing is captured, then waits up to
#: ``windowmgr.OPEN_TIMEOUT`` per missing display, so it is not free -- and
#: "X-Plane is up but there is no pop-out" is
#: the normal state of a sim sitting in its main menu, or flying an aircraft
#: that has no G1000. Backing off keeps that from costing a command and a
#: stalled loop every few seconds for the whole session; the cap keeps a G1000
#: aircraft loaded half an hour in from waiting more than half a minute for its
#: pop-outs. Both numbers are judgement, not measurement. A new reason to look
#: -- X-Plane appearing, a window closing -- starts again from the bottom.
MANAGE_RETRY_INTERVAL = 5.0
MANAGE_RETRY_MAX = 30.0

# While a display is being captured, a management pass fires pop-out commands
# without waiting for the windows (``windowmgr.manage_windows(...,
# wait_for_open=False)``): the wait runs on the capture loop, and it would
# freeze the live display for up to ``OPEN_TIMEOUT`` per missing window, every
# retry, for as long as that window never matches. Instead the looking speeds
# up to ``OPEN_POLL`` for ``OPEN_TIMEOUT`` after such a pass -- the same poll
# and the same bound as the wait it replaces, without blocking -- and the
# window is attached, and then sized by a pass of its own, when it appears.

# -- the lines a transition logs ---------------------------------------------
#
# %-style, because they go straight to the logger. Short and stable: the GUI
# reads them back (gui/logparse.py), so a change here is a change there, and
# tests/test_gui_logparse.py is what says so.

#: X-Plane is not on this desktop. Logged once each time that becomes true.
WAITING_FOR_XPLANE = "waiting for X-Plane"
#: X-Plane has appeared. Logged once each time that becomes true.
XPLANE_FOUND = "X-Plane found"
#: A display has a live source. ``%s`` is the display key.
CAPTURING = "%s capturing"
#: A display's window closed under its capture. ``%s`` is the display key.
WINDOW_LOST = "%s window lost, waiting"
#: X-Plane is up but no window matches a display's ``window_title``. Logged
#: once per wait, not once per look. ``%s`` is the display key.
WINDOW_MISSING = "%s window not found, waiting"
#: X-Plane is up and building a capture failed for some other reason than the
#: window being absent -- the capture library refusing a window that is there,
#: say. A WARNING, once per wait. The first ``%s`` is the display key, the
#: second the reason.
WINDOW_UNCAPTURABLE = "%s window cannot be captured, waiting: %s"


class CaptureMonitor:
    """One small state machine per display: waiting, or capturing.

    ``open_source(display)`` builds a source, or raises
    :class:`~glasslinkxp.capture.WindowNotFound` when the window is not there
    and any other :class:`CaptureError` when it could not be captured for
    another reason; None means sources are never (re)built, which is what an
    ``--image`` run wants. ``xplane_running()`` answers whether there is a sim
    to wait for at all. ``manage(routine, wait)`` runs one window-management
    pass -- ``routine`` is False only for the pass made because X-Plane has
    just appeared, which is the one worth reporting in full, and ``wait`` is
    False while some display is being captured, so the pass does not hold the
    loop waiting for a pop-out to appear. ``on_xplane_lost()`` is told when a
    sim that was there has gone, so whatever it learned about that session
    (dataref ids) can be forgotten. ``on_attached()`` is told when X-Plane
    appears and when a display moves to capturing, so whatever paces its own
    reads of the sim -- the aircraft identity -- can stop backing off and look
    now, while it matters most.

    ``before_windows()`` is called just before windows are looked for by a
    management pass, or for the first time in an X-Plane session. It may call
    :meth:`use_displays`, and is there so that it can: the aircraft is read
    then, so the titles looked for are its own.

    ``sources`` are displays already being captured, for a run that opened
    them itself before starting -- ``--image`` and ``--once`` do.
    """

    def __init__(
        self,
        displays: Iterable,
        open_source: Callable[[object], FrameSource] | None,
        xplane_running: Callable[[], bool] | None = None,
        manage: Callable[[bool, bool], None] | None = None,
        on_xplane_lost: Callable[[], None] | None = None,
        on_attached: Callable[[], None] | None = None,
        sources: dict[str, FrameSource] | None = None,
        clock: Callable[[], float] = time.monotonic,
        probe_interval: float | None = None,
        before_windows: Callable[[], None] | None = None,
    ) -> None:
        self._displays = list(displays)
        self._open_source = open_source
        self._xplane_running = xplane_running
        self._manage = manage
        self._on_xplane_lost = on_xplane_lost
        self._on_attached = on_attached
        self._before_windows = before_windows
        self._clock = clock
        self._probe_interval = PROBE_INTERVAL if probe_interval is None else probe_interval
        self._sources: dict[str, FrameSource] = dict(sources or {})
        #: Per display, which kinds of wait ("missing", "error") its current
        #: wait has already announced, so a display that stays missing says so
        #: once rather than every probe.
        self._announced: dict[str, set[str]] = {}
        #: None until the first look; then whether X-Plane was there.
        self._xplane: bool | None = True if self._sources else None
        self._next_probe = 0.0
        self._next_manage = 0.0
        self._manage_wait = MANAGE_RETRY_INTERVAL
        #: Until when looks come every OPEN_POLL rather than every probe
        #: interval: after a pass that fired a command and did not wait.
        self._quick_until = 0.0

    # -- reading ------------------------------------------------------------

    @property
    def sources(self) -> dict[str, FrameSource]:
        """The displays being captured right now, by key."""
        return dict(self._sources)

    def capturing(self, key: str) -> bool:
        return key in self._sources

    @property
    def xplane_up(self) -> bool:
        """Whether the last look found X-Plane on the desktop.

        True from the start for a run handed its sources up front, and stays
        True while every display is capturing (no look is made then -- a live
        capture is evidence enough). What else runs against the sim, reading
        the aircraft identity for one, asks this rather than looking itself.
        """
        return self._xplane is True

    # -- a change of aircraft -----------------------------------------------

    def use_displays(self, displays: Iterable) -> None:
        """Take the same displays, possibly under other window titles.

        A display whose title is the one it has keeps its capture. One whose
        title changed is captured from the wrong window, or was waiting for
        it: it starts waiting for the new one, looked for at the next poll.
        """
        before = {display.key: display.window_title for display in self._displays}
        self._displays = list(displays)
        changed = [d.key for d in self._displays if before.get(d.key) != d.window_title]
        if not changed:
            return
        for key in changed:
            self._announced.pop(key, None)
            if key in self._sources:
                self._drop(key)
                self._announced[key] = {"missing"}
                LOG.info(WINDOW_LOST, key)
        now = self._clock()
        self._next_probe = now
        self._next_manage = now
        self._manage_wait = MANAGE_RETRY_INTERVAL

    # -- the step the run loop takes every cycle ----------------------------

    def poll(self) -> dict[str, FrameSource]:
        """Bring every display's state up to date; return the live sources.

        Cheap when there is nothing to do, which is almost every call: a
        ``window_lost`` read per live source and one clock comparison. Only a
        due probe touches the desktop.
        """
        now = self._clock()
        for display in self._displays:
            source = self._sources.get(display.key)
            if source is None or not window_lost(source):
                continue
            self._drop(display.key)
            # Lost says it; "not found" on the next look would repeat it.
            self._announced[display.key] = {"missing"}
            LOG.info(WINDOW_LOST, display.key)
            # A signal, not a guess: act on it now rather than at the next
            # probe, and give management a fresh start at it.
            self._next_probe = now
            self._next_manage = now
            self._manage_wait = MANAGE_RETRY_INTERVAL

        if (self._open_source is not None
                and len(self._sources) < len(self._displays)
                and now >= self._next_probe):
            self._attach(now)
            after = self._clock()
            interval = self._probe_interval
            if after < self._quick_until:
                interval = min(interval, OPEN_POLL)
            self._next_probe = after + interval
        return dict(self._sources)

    def close(self) -> None:
        """Release every live source. The monitor is finished after this."""
        for key in list(self._sources):
            self._drop(key)

    # -- internals ----------------------------------------------------------

    def _drop(self, key: str) -> None:
        source = self._sources.pop(key, None)
        if source is None:
            return
        try:
            source.close()
        except Exception as exc:  # noqa: BLE001 - it is being discarded anyway
            LOG.debug("ignoring error closing the %s capture: %s", key, exc)

    def _sim_is_up(self) -> bool:
        if self._xplane_running is None:
            return True
        try:
            return bool(self._xplane_running())
        except CaptureError as exc:
            LOG.debug("could not look for X-Plane: %s", exc)
            return False

    def _attach(self, now: float) -> None:
        """One look: is X-Plane there, and can the waiting displays be captured."""
        if not self._sim_is_up():
            if self._xplane is not False:
                LOG.info(WAITING_FOR_XPLANE)
                if self._xplane and self._on_xplane_lost is not None:
                    self._on_xplane_lost()
                self._xplane = False
                # A sim that comes back is a new session: each display's wait
                # in it is worth announcing again.
                self._announced.clear()
                self._quick_until = 0.0
            return

        arrived = self._xplane is not True
        if arrived:
            LOG.info(XPLANE_FOUND)
            self._xplane = True
            self._next_manage = now
            self._manage_wait = MANAGE_RETRY_INTERVAL

        due = self._manage is not None and now >= self._next_manage
        if (arrived or due) and self._before_windows is not None:
            self._before_windows()

        managed = False
        if due:
            # Before the sources: a pop-out that has to be opened has to be
            # opened before anything can be built on it.
            self._run_pass(routine=not arrived)
            managed = True

        attached = False
        for display in self._displays:
            if display.key in self._sources:
                continue
            try:
                source = self._open_source(display)  # type: ignore[misc]
            except WindowNotFound as exc:
                LOG.debug("%s cannot be captured yet: %s", display.key, exc)
                if self._announce(display.key, "missing"):
                    LOG.info(WINDOW_MISSING, display.key)
                continue
            except CaptureError as exc:
                if self._announce(display.key, "error"):
                    LOG.warning(WINDOW_UNCAPTURABLE, display.key, exc)
                else:
                    LOG.debug("%s cannot be captured yet: %s", display.key, exc)
                continue
            self._sources[display.key] = source
            self._announced.pop(display.key, None)
            LOG.info(CAPTURING, display.key)
            attached = True

        if managed:
            if len(self._sources) < len(self._displays):
                # From when the pass *finished*: it can take seconds.
                self._next_manage = self._clock() + self._manage_wait
                self._manage_wait = min(self._manage_wait * 2, MANAGE_RETRY_MAX)
            else:
                self._manage_wait = MANAGE_RETRY_INTERVAL
        elif attached and self._manage is not None:
            # A window that appeared between passes -- popped out by hand, or
            # requested by a pass that did not wait for it -- would otherwise
            # be captured as it lies and never sized or placed: passes run on
            # their own schedule, and once every display is capturing nothing
            # comes back here to run one. A pass is idempotent, and its
            # "already" outcomes go to DEBUG as routine, so one now costs a
            # desktop enumeration over windows that are already right. It
            # leaves the retry schedule alone: it was not a retry.
            self._run_pass(routine=True)

        if (arrived or attached) and self._on_attached is not None:
            self._on_attached()

    def _run_pass(self, routine: bool) -> None:
        """One management pass; it waits for windows only if nothing is live."""
        wait = not self._sources
        self._manage(routine, wait)  # type: ignore[misc]
        if not wait:
            self._quick_until = self._clock() + OPEN_TIMEOUT

    def _announce(self, key: str, kind: str) -> bool:
        """Whether this kind of wait is news for ``key`` -- and note that it was."""
        seen = self._announced.setdefault(key, set())
        if kind in seen:
            return False
        seen.add(kind)
        return True
