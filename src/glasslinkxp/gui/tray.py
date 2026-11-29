"""The notification-area icon: what it shows, what its menu does, and the
thread boundary it sits behind.

No Tk in here, and no pystray at import time. The icon is a *view* of two
things the window already knows -- whether the daemon is running, and what
the Run tab last made of its output -- and a *remote control* for three
things the window already does: show itself, Start/Stop, and quit. So the
decisions (which menu, which tooltip, which colour, whether closing hides or
quits, what a background launch does first) are plain functions here and are
tested without a display or a tray, in the style of ``wizard.py``. The one
class that touches pystray, :class:`PystrayBackend`, is a thin adapter and is
swapped for a fake in the tests.

**Every menu action crosses a thread.** pystray runs its own message loop on
its own thread and calls the menu's callbacks there. Tk is not thread-safe --
and that includes ``root.after``, which is a Tcl call like any other -- so a
callback here does nothing but put the action's name on a ``queue.Queue``.
The window's existing poll loop (``app._poll``, twenty times a second) drains
that queue on the Tk thread, exactly as it drains the children's output. The
same queue carries the single-instance guard's "show yourself" from a second
launch, which arrives on yet another thread.

**Start and Stop are the Run tab's own.** The tray does not build an argv; it
asks the app to press the Run tab's Start, which is the same method the
button calls, so the tray cannot drift into starting the daemon differently
from the button the documentation describes.
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Protocol

LOG = logging.getLogger(__name__)

APP_NAME = "GlassLinkXP"

# -- actions -----------------------------------------------------------------
#
# Names, not callables, because they cross a thread on a queue: a callable
# from the tray thread is exactly the thing that must not run there.

SHOW = "show"
START = "start"
STOP = "stop"
QUIT = "quit"
#: Posted by the backend itself, not by a menu: the icon is up, or it could
#: not be put up. The window waits for one of these before it trusts the tray
#: enough to hide into it.
READY = "tray-ready"
FAILED = "tray-failed"

ACTIONS = (SHOW, START, STOP, QUIT, READY, FAILED)

#: How long a background launch waits for the icon before giving up on it and
#: showing the window instead. A process with no window and no icon is a
#: process the user cannot see, stop or even tell is there.
READY_TIMEOUT_S = 10.0

#: ``NOTIFYICONDATAW.szTip`` is ``WCHAR[128]``, and pystray hands the title
#: straight to ctypes, which raises ``ValueError`` for a string that does not
#: fit -- inside pystray's thread, where nobody sees it. 127 leaves room for
#: the terminator. Read from pystray 0.19.5's ``_util/win32.py``.
TOOLTIP_MAX = 127


# -- state -------------------------------------------------------------------


@dataclass(frozen=True)
class TrayState:
    """Everything the icon shows, as one immutable snapshot."""

    #: The daemon is running (as the Run tab believes it: see RunTab._running).
    running: bool = False
    #: False when the Run tab has reported a display starved of frames.
    healthy: bool = True
    #: The Run tab's own state line, e.g. "No frames from mfd". Optional: an
    #: empty string just means "nothing more to say than running/stopped".
    detail: str = ""
    #: The frame source is a PNG or a folder, not the live pop-outs. Worth
    #: saying on the icon, because somebody who once tried the test frames and
    #: then set GlassLinkXP to start at login would otherwise be "monitoring"
    #: a folder of pictures every day and not know why nothing updates.
    offline: bool = False
    #: Monitoring, and waiting for X-Plane to start: nothing is wrong, and
    #: nothing is being read either.
    waiting: bool = False
    #: The aircraft in a word or two ("E55P (phenom300)"), and the selected
    #: NAV/COM rows ("COM1 NAV2") -- ``status.DaemonStatus``'s short forms,
    #: "" when there is nothing current to say.
    aircraft: str = ""
    radios: str = ""

    @property
    def level(self) -> str:
        """``stopped``, ``waiting``, ``running`` or ``warning`` -- picks the
        icon colour."""
        if not self.running:
            return "stopped"
        if not self.healthy or self.offline:
            return "warning"
        if self.waiting:
            return "waiting"
        return "running"


#: Icon colour per level. Grey for stopped so that it reads as "off" rather
#: than as a fault; amber, not red, for a starved display, because the daemon
#: is still running and will pick the window back up.
ICON_COLORS = {
    "stopped": "#6b6b6b",
    "waiting": "#2f6db3",
    "running": "#1f8a3a",
    "warning": "#c27c00",
}


#: Between the parts of the tooltip. One character either side of a dot, so
#: "monitoring · SR22 · COM1 NAV2" reads as three things at a glance.
TOOLTIP_SEPARATOR = " \u00b7 "


def tooltip(state: TrayState) -> str:
    """The hover text: the app's name and a short status, always under 128.

    ``GlassLinkXP: monitoring · E55P (phenom300) · COM1 NAV2`` -- the state
    first, because it is the one thing always worth saying, then the aircraft
    and the radio rows when there is something current to say about them.
    Waiting for X-Plane says only that. Too long for the buffer, the radios
    go first, then the aircraft, and only then is the text itself cut.
    """
    if not state.running:
        return f"{APP_NAME}: stopped"
    detail = state.detail.strip()
    if not detail or detail.lower() == "running":
        detail = "monitoring"
    suffix = " (saved frames, not X-Plane)" if state.offline else ""
    extras = [] if state.waiting else [p.strip() for p in (state.aircraft, state.radios)
                                        if p.strip()]
    while True:
        text = f"{APP_NAME}: " + TOOLTIP_SEPARATOR.join([detail, *extras]) + suffix
        if len(text) <= TOOLTIP_MAX or not extras:
            break
        extras.pop()
    if len(text) > TOOLTIP_MAX:
        text = text[: TOOLTIP_MAX - 3] + "..."
    return text


@dataclass(frozen=True)
class MenuEntry:
    """One line of the tray menu. ``action`` None is a separator."""

    label: str = ""
    action: str | None = None
    #: The action a click on the icon itself performs (pystray's "default").
    default: bool = False


SEPARATOR = MenuEntry()


def menu(state: TrayState) -> tuple[MenuEntry, ...]:
    """The menu for this state. Start and Stop are one entry that flips, so the
    menu never offers the thing that is already happening."""
    toggle = (
        MenuEntry("Stop monitoring", STOP) if state.running
        else MenuEntry("Start monitoring", START)
    )
    return (
        MenuEntry(f"Open {APP_NAME}", SHOW, default=True),
        toggle,
        SEPARATOR,
        MenuEntry(f"Quit {APP_NAME}", QUIT),
    )


# -- decisions -----------------------------------------------------------------


def close_action(close_to_tray: bool, tray_ready: bool) -> str:
    """What the window's close button does: ``"hide"`` or ``"quit"``.

    Hiding needs both the preference *and* a tray that is actually up. Hiding
    a window with no icon to bring it back from would leave a running process
    nobody can see -- and, with the daemon in it, nobody can stop short of the
    Task Manager. So without the tray, closing is exactly what it always was.
    """
    return "hide" if (close_to_tray and tray_ready) else "quit"


@dataclass(frozen=True)
class LaunchPlan:
    """What the window does in the first moments after it opens."""

    show_window: bool
    start_monitoring: bool
    #: For the status bar: why the plan is what it is. "" for an ordinary launch.
    reason: str = ""


def launch_plan(
    *,
    background: bool,
    start_on_open: bool,
    first_run: bool,
    tray_available: bool,
    config_problem: str = "",
) -> LaunchPlan:
    """Decide whether to show the window and whether to start the daemon.

    ``background`` is ``gui --tray``: hidden, and monitoring. Every reason not
    to do that ends in the window being shown, because each one is something
    the user has to see to fix -- and a background launch that silently did
    nothing would look, from the outside, exactly like one that worked.
    """
    if first_run:
        # Nothing set up yet: there is nothing to monitor *with*, and the
        # wizard is what the window has to say.
        return LaunchPlan(True, False, "Nothing is set up yet, so monitoring was not started."
                          if (background or start_on_open) else "")
    if config_problem:
        return LaunchPlan(True, False, "Monitoring was not started: the configuration could "
                          f"not be read. {config_problem}"
                          if (background or start_on_open) else "")
    if background and not tray_available:
        return LaunchPlan(True, True, "The notification-area icon is not available here, so "
                          "the window stays open while monitoring.")
    if background:
        return LaunchPlan(False, True, "")
    return LaunchPlan(True, start_on_open, "")


# -- the icon picture --------------------------------------------------------


def draw_icon(level: str, size: int = 64) -> Any:
    """A rounded square with a "G" on it, in the level's colour.

    Drawn at runtime rather than shipped as a file: three colours of one
    shape is not worth three binary assets in the repository, and Pillow is
    already a dependency. Returns a ``PIL.Image.Image``.
    """
    from PIL import Image, ImageDraw, ImageFont  # noqa: PLC0415 - only when drawing

    colour = ICON_COLORS.get(level, ICON_COLORS["stopped"])
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    radius = max(2, size // 6)
    draw.rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=colour)
    try:
        font = ImageFont.load_default(size=int(size * 0.72))
    except TypeError:  # Pillow < 10.1 has no size; the bitmap font is small but legible
        font = ImageFont.load_default()
    try:
        # Stroked: a tray icon is shown at 16 px, where the default font's
        # one-pixel strokes all but vanish (checked by eye on a 16 px render).
        draw.text((size / 2, size / 2), "G", fill="white", font=font, anchor="mm",
                  stroke_width=max(1, size // 24), stroke_fill="white")
    except ValueError:  # a bitmap font cannot anchor; centre it by measurement
        left, top, right, bottom = draw.textbbox((0, 0), "G", font=font)
        draw.text(((size - (right - left)) / 2 - left, (size - (bottom - top)) / 2 - top),
                  "G", fill="white", font=font)
    return image


# -- the backend -------------------------------------------------------------


class Backend(Protocol):
    """What :class:`TrayController` needs from an icon implementation.

    ``start`` runs the icon on a thread of the backend's own and returns at
    once. Every callback it is given may be called from that thread, and must
    do nothing but post to a queue.
    """

    def start(self, *, title: str, image: Any, entries: tuple[MenuEntry, ...],
              on_action: Callable[[str], None], on_ready: Callable[[], None],
              on_failed: Callable[[str], None]) -> None: ...

    def update(self, *, title: str, image: Any, entries: tuple[MenuEntry, ...]) -> None: ...

    def notify(self, message: str) -> None: ...

    def stop(self) -> None: ...


BackendFactory = Callable[[], Backend]


def _callback(on_action: Callable[[str], None], action: str) -> Callable[[Any, Any], None]:
    """A menu callback that posts ``action``.

    A factory rather than a lambda in the loop, so each entry is bound to its
    own action and not to the loop variable's last value. Exactly two
    positional parameters, because pystray counts them (``co_argcount``) and
    refuses a callable that wants more than ``(icon, item)`` -- so the obvious
    trick of binding ``action`` as a defaulted third parameter raises
    ``ValueError`` when the menu is built.
    """
    def fire(_icon: Any, _item: Any) -> None:
        on_action(action)
    return fire


class PystrayBackend:
    """The real icon. Windows only in practice -- see :func:`load_backend`."""

    def __init__(self, pystray_module: Any) -> None:
        self._pystray = pystray_module
        self._icon: Any = None
        self._thread: threading.Thread | None = None
        #: The entries the icon's menu was last built from: a rebuild is only
        #: sent when they change (see :meth:`update`).
        self._entries: tuple[MenuEntry, ...] | None = None
        #: Set by :meth:`stop` before it stops the icon, so the loop returning
        #: afterwards is told apart from the loop ending on its own.
        self._stopping = threading.Event()

    def _menu(self, entries: tuple[MenuEntry, ...], on_action: Callable[[str], None]) -> Any:
        pystray = self._pystray
        items = []
        for entry in entries:
            if entry.action is None:
                items.append(pystray.Menu.SEPARATOR)
                continue
            items.append(pystray.MenuItem(entry.label, _callback(on_action, entry.action),
                                          default=entry.default))
        return pystray.Menu(*items)

    def start(self, *, title, image, entries, on_action, on_ready, on_failed) -> None:
        self._on_action = on_action
        self._entries = tuple(entries)
        icon = self._icon = self._pystray.Icon(APP_NAME, image, title,
                                               menu=self._menu(entries, on_action))
        reported = threading.Event()

        def failed(why: str) -> None:
            reported.set()
            on_failed(why)

        def setup(icon: Any) -> None:
            try:
                icon.visible = True
            except Exception as exc:  # noqa: BLE001 - reported, not raised, across a thread
                failed(f"{type(exc).__name__}: {exc}")
                return
            on_ready()

        def loop() -> None:
            # Our own daemon thread running Icon.run, rather than
            # run_detached: on win32 that starts a *non*-daemon thread, which
            # would keep a crashed window's process alive with an icon whose
            # menu posts to a queue nobody drains. pystray documents run() off
            # the main thread as safe on Windows.
            try:
                icon.run(setup)
            except Exception as exc:  # noqa: BLE001
                failed(f"{type(exc).__name__}: {exc}")
                return
            # run() returning is only expected after stop(). pystray 0.19.5's
            # win32 _mainloop catches whatever its message loop raises, logs
            # it, and returns normally (read from its source, not run): the
            # icon is gone and nothing else would say so, while the window
            # believes it can hide into it.
            if not self._stopping.is_set() and not reported.is_set():
                failed("the icon's message loop ended")

        self._thread = threading.Thread(target=loop, name="tray", daemon=True)
        self._thread.start()

    def update(self, *, title, image, entries) -> None:
        icon = self._icon
        if icon is None:
            return
        icon.icon = image
        icon.title = title
        entries = tuple(entries)
        if entries == self._entries:
            # Not rebuilt for a tooltip or colour change: the menu is set
            # from this (Tk) thread, and pystray's own thread updates it after
            # a click too -- a rebuild nobody needed is one more chance for
            # the two to cross.
            return
        self._entries = entries
        # Rebuilt rather than made dynamic: the win32 backend builds its
        # HMENU when the menu is set, not when it is shown.
        icon.menu = self._menu(entries, self._on_action)

    def notify(self, message: str) -> None:
        icon = self._icon
        if icon is not None and getattr(icon, "HAS_NOTIFICATION", False):
            icon.notify(message, APP_NAME)

    def stop(self) -> None:
        self._stopping.set()
        icon, self._icon = self._icon, None
        if icon is not None:
            icon.stop()


def load_backend(platform: str | None = None,
                 importer: Callable[[], Any] | None = None) -> tuple[BackendFactory | None, str]:
    """The real backend's factory, or ``(None, why not)``.

    Windows only, deliberately. Elsewhere pystray's X11 backend reports the
    icon visible whether or not there is a notification area to dock it in --
    measured under Xvfb, where it logs "Failed to dock icon" and then calls
    the setup callback with ``visible`` set anyway. A window that trusted that
    would close itself into an icon nobody can see. GlassLinkXP only targets
    Windows, so the cost of not offering the tray elsewhere is nil.

    The import is also guarded more widely than ``ImportError``: on Linux,
    ``import pystray`` with no ``DISPLAY`` raises ``Xlib.error.DisplayNameError``
    at import time (measured), and a tray that cannot load must never stop
    the window opening.
    """
    platform = platform or sys.platform
    if platform != "win32":
        return None, "the notification-area icon is only used on Windows"
    try:
        module = importer() if importer is not None else _import_pystray()
    except Exception as exc:  # noqa: BLE001 - any failure means "no tray", never "no window"
        return None, f"pystray could not be loaded ({type(exc).__name__}: {exc})"
    return (lambda: PystrayBackend(module)), ""


def _import_pystray() -> Any:
    import pystray  # noqa: PLC0415 - optional, and costly on some platforms

    return pystray


# -- the controller ------------------------------------------------------------


class TrayController:
    """Owns one backend and the state it shows; the Tk side's only handle.

    Every method is called on the Tk thread. The backend's callbacks only ever
    reach :attr:`post`, which the app supplies and which must be thread-safe
    (``queue.Queue.put``).
    """

    def __init__(self, factory: BackendFactory, post: Callable[[str], None],
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._factory = factory
        self._post = post
        self._clock = clock
        self._backend: Backend | None = None
        self.state = TrayState()
        #: Set from READY / FAILED once the app drains them -- on the Tk
        #: thread, so no lock is needed.
        self.ready = False
        self.failed = ""
        self._deadline = 0.0
        self._notified_hidden = False

    def start(self) -> None:
        self._deadline = self._clock() + READY_TIMEOUT_S
        try:
            self._backend = self._factory()
            self._backend.start(
                title=tooltip(self.state),
                image=draw_icon(self.state.level),
                entries=menu(self.state),
                on_action=self._post,
                on_ready=lambda: self._post(READY),
                on_failed=lambda why: self._post(f"{FAILED}:{why}"),
            )
        except Exception as exc:  # noqa: BLE001 - the window must survive its icon
            self._backend = None
            self.failed = f"{type(exc).__name__}: {exc}"
            # Said on the queue as well as set here, so the failure reaches
            # the app the way an asynchronous one does: a background launch
            # hides its window *after* this returns, and only a FAILED drained
            # later brings it back -- without one, overdue() is False (failed
            # is set) and the window stayed hidden for good.
            self._post(f"{FAILED}:{self.failed}")

    def handle(self, action: str) -> bool:
        """Absorb the backend's own READY / FAILED. True if it was one."""
        if action == READY:
            self.ready = True
            return True
        if action.startswith(FAILED):
            self.ready = False
            self.failed = action.partition(":")[2] or "the icon could not be shown"
            return True
        return False

    @property
    def usable(self) -> bool:
        """Up, and trustworthy enough to hide the window into."""
        return self.ready and not self.failed

    def overdue(self) -> bool:
        """Started, still not up, and past the time a working one takes."""
        return (not self.ready and not self.failed and self._deadline > 0
                and self._clock() > self._deadline)

    def update(self, state: TrayState) -> None:
        if state == self.state:
            return
        self.state = state
        backend = self._backend
        if backend is None:
            return
        try:
            backend.update(title=tooltip(state), image=draw_icon(state.level),
                           entries=menu(state))
        except Exception:  # noqa: BLE001 - a stale tooltip is not worth a failure
            LOG.debug("tray update failed", exc_info=True)

    def notify(self, message: str) -> None:
        if self._backend is None:
            return
        try:
            self._backend.notify(message)
        except Exception:  # noqa: BLE001
            LOG.debug("tray notification failed", exc_info=True)

    def notify_hidden_once(self) -> None:
        """The first close-to-tray of a session says where the window went."""
        if self._notified_hidden:
            return
        self._notified_hidden = True
        self.notify(f"{APP_NAME} is still running here. Right-click the icon to quit.")

    def stop(self) -> None:
        backend, self._backend = self._backend, None
        self.ready = False
        # Not started any more, so never late: without this, overdue() turns
        # True ten seconds after start once ready is cleared here.
        self._deadline = 0.0
        if backend is None:
            return
        try:
            backend.stop()
        except Exception:  # noqa: BLE001 - quitting must not be stopped by its icon
            LOG.debug("tray stop failed", exc_info=True)
