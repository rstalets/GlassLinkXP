"""The window: shared state, the child processes, and the frame around the pages.

Everything that more than one page needs lives here -- the configuration and
how it is saved, the profiles, the log, what the daemon has said -- and the two
child processes. The pages themselves are in ``tabs.py`` and
``aircraftpage.py``.

Two children, never one: the daemon (``run``) runs for as long as the window is
open, while every other command is a one-shot that finishes on its own. Sharing
a slot would mean taking a picture stopped the daemon.

The daemon is started when the window opens and runs until it quits: there is
no Start button. It waits for X-Plane on its own and attaches as the pop-outs
appear. A change to the configuration restarts it, because it reads the file
once, when it starts -- and that goes for a change made in an editor too, which
is why the files are watched rather than offered a Reload button.
"""

from __future__ import annotations

import logging
import queue
import sys
import threading
import time
import tkinter as tk
import traceback
from collections import deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any

from ..config import AppConfig, ConfigError, default_config, window_titles
from ..profiles import ProfileSet, Selection, windows_for
from . import ICON_ICO, ICON_PNG, autostart, commands, configio, painting, prefs, profileio
from . import status, theme, titlebar, tray
from .pictures import Pictures
from .logparse import CAPTURING, classify, failure_reason
from .page import open_file
from .runner import CommandRunner, Event, Failed, Finished, Line
from .theme import px
from .widgets import Field, Log, NavMenu, PageBook, Pill, StatusBar

LOG = logging.getLogger("glasslinkxp.gui")

#: How often the UI drains the child processes' output. 20 Hz: fast enough
#: that the log reads as live next to a 28 Hz daemon, slow enough that the
#: draining itself is not what the main thread spends its time on.
POLL_MS = 50

#: How often the files somebody may be editing are looked at.
WATCH_SECONDS = 2.0

TITLE = "GlassLinkXP"

#: "Use the real one": a sentinel, because None already means "no registry".
_DEFAULT: Any = object()

#: The window as designed, at 100% scaling. The smallest still fits a
#: 1920x1080 screen at 175%, which has 1097x617 of these pixels.
SIZE = (1160, 760)
SMALLEST = (880, 540)
#: Below this width the menu folds to its icons by itself.
NARROW = 1000


def why_not(exc: Exception) -> str:
    """An exception as something to show. A ``ConfigError`` is a sentence written
    for the user; a string where a number belongs comes back as a ``TypeError``,
    which needs its class to make any sense."""
    if isinstance(exc, (ConfigError, configio.ConfigIoError)):
        return str(exc)
    return f"{type(exc).__name__}: {exc}"


@dataclass
class Task:
    """A one-shot command, waiting its turn or running."""

    spec: commands.CommandSpec
    values: dict[str, Any]
    #: Told whether it worked, and every line it printed.
    done: Callable[[bool, list[str]], None] | None = None
    lines: list[str] = field(default_factory=list)


class GuiApp:
    """The application. Owns the root window; pages are given a reference to it."""

    def __init__(self, root: tk.Tk, config_path: str | Path | None = None, *,
                 tray_backend: tray.BackendFactory | None = None,
                 background: bool = False,
                 registry: autostart.Registry | None = _DEFAULT) -> None:
        self.root = root
        self.prefs = prefs.load()
        self.project_root = prefs.project_root()

        self.config_path: Path | None = prefs.resolve_config_path(
            config_path, self.prefs.get("config_path"), self.project_root
        )
        self.document: dict[str, Any] = {}
        #: The document as the daemon reads it, or the defaults while the file
        #: is one the daemon would refuse.
        self.config: AppConfig = default_config()
        #: Every profile file as the daemon would read it.
        self.profiles = ProfileSet(self.project_root / "profiles")

        # The daemon is started with `run --stop-on-eof` (commands.RUN), so its
        # stdin is a pipe this process holds: closing it is Stop, and if this
        # process dies the OS closes it and the daemon stops too.
        self.daemon = CommandRunner("daemon", stop_by_closing_stdin=True)
        self.task = CommandRunner("command")
        self._task: Task | None = None
        self._waiting: deque[Task] = deque()
        #: Everything the daemon and the one-shots print; the Monitor page shows it.
        self.log = Log()
        self.pictures = Pictures(self)
        self._daemon_sink: Callable[[Event], None] | None = None
        #: What the running daemon has said about itself. Fed by the Monitor
        #: page, which owns the daemon's output; read by every page that shows
        #: any of it and by the tray, so none of them parses the log again.
        self.daemon_status = status.DaemonStatus()
        #: How many times an event handler has raised inside the poll loop,
        #: and the last traceback. Kept because the loop deliberately carries
        #: on afterwards: without a count, "the log went strange for a moment"
        #: leaves nothing behind to ask about.
        self.poll_failures = 0
        self.last_poll_error = ""
        #: Set by :meth:`quit_app` just before the root is destroyed. Quit can
        #: arrive in the middle of a drain (the tray's menu), and everything
        #: after it in that drain -- more actions, the overdue check, the
        #: reschedule -- would be a Tk call on a window that no longer exists.
        self.quitting = False
        #: Whether the running daemon was started on saved frames (``--image``)
        #: rather than live capture, recorded when it starts. The frame source
        #: can be edited while it runs, and the icon must describe the daemon
        #: that is running, not the one the next start would make.
        self.daemon_offline = False
        #: Set by :meth:`restart_daemon`: start again once the stop finishes.
        self._restart_pending = False
        self._stopping = False

        #: Requests from other threads -- the tray icon's menu, and a second
        #: launch asking this window to come forward -- as action names.
        #: Drained on the Tk thread by the same poll that drains the children,
        #: because nothing on another thread may touch Tk, ``root.after``
        #: included. See ``tray.py``.
        self.actions: queue.Queue[str] = queue.Queue()
        #: ``gui --tray``: opened hidden, monitoring; ``build`` acts on it.
        self.background = background
        #: The window is withdrawn into the tray (or waiting for it to appear).
        self.window_hidden = False
        #: Why the config file could not be read on the last load, or "". The
        #: daemon is not started over one: the defaults stand in for it here,
        #: but the daemon would read the file.
        self.config_error = ""
        self._watched: dict[str, Any] = {}
        self._watch_due = 0.0
        self.tray: tray.TrayController | None = (
            tray.TrayController(tray_backend, self.post_action) if tray_backend else None
        )
        #: The per-user Run key the login checkbox reads and writes; None off
        #: Windows, which disables the checkbox. Injected by the tests.
        self.registry: autostart.Registry | None = (
            autostart.default_registry() if registry is _DEFAULT else registry
        )

        self.image_source = tk.StringVar(value=str(self.prefs.get("image_source") or ""))
        self.verbose = tk.BooleanVar(value=bool(self.prefs.get("verbose")))
        #: Off: the daemon only logs what it reads (``--publisher console``)
        #: and X-Plane is left alone. On, which is the normal case, it
        #: publishes with whatever the configuration says.
        self.publish = tk.BooleanVar(value=bool(self.prefs.get("publish", True)))
        #: Written to the preferences the moment it changes, and on hiding to
        #: the tray -- Windows ends a hidden process at logoff without asking
        #: it first, so on_close is not a place to rely on.
        self.close_to_tray = tk.BooleanVar(value=bool(self.prefs.get("close_to_tray")))

        self._build()
        if self.config_path is None:
            # The built-in defaults are a working calibration for the default
            # pop-out size, so a first run needs a file to save into, and
            # nothing asked: write it from the example.
            self.create_config(self.project_root / "config.toml")
        self.load_config()
        self.root.after(POLL_MS, self._poll)

    # -- layout --------------------------------------------------------------

    def _build(self) -> None:
        self.root.title(TITLE)
        # Held on self: Tk drops an image Python no longer references, and
        # the icon would go blank.
        self.icon_image = set_window_icon(self.root)
        screen = (self.root.winfo_screenwidth() - px(40), self.root.winfo_screenheight() - px(80))
        self.root.minsize(*(min(px(size), room) for size, room in zip(SMALLEST, screen)))
        try:
            self.root.geometry(str(self.prefs.get("window") or "x".join(
                str(min(px(size), room)) for size, room in zip(SIZE, screen))))
        except tk.TclError:
            pass
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.bind("<Map>", self._on_map, add="+")

        header = tk.Frame(self.root, background=theme.CHROME)
        header.pack(fill="x", side="top")
        self.menu_button = tk.Label(header, text="\u2630", font=theme.ICON_FONT,
                                    background=theme.CHROME, foreground=theme.TEXT,
                                    padx=px(16), pady=px(9), cursor="hand2")
        self.menu_button.pack(side="left")
        self.menu_button.bind("<Button-1>", lambda _e: self.toggle_menu())
        self.state_pill = Pill(header)
        self.state_pill.pack(side="right", padx=(px(6), px(14)))
        self.aircraft_pill = Pill(header)

        # Packed before the body, and that order is load-bearing: pack gives
        # space in packing order, so the status bar must claim its strip along
        # the bottom before a page that wants more height than the window has.
        self.status = StatusBar(self.root)
        self.status.pack(fill="x", side="bottom")

        self._body = tk.Frame(self.root, background=theme.BG)
        self._body.pack(fill="both", expand=True)
        self.pages = PageBook(self._body, on_change=lambda: self.menu.set_active(
            self.pages.current))
        self.pages.pack(side="right", fill="both", expand=True)

    def add_pages(self, pages: list) -> None:
        self.menu = NavMenu(self._body, [(p.key, p.title, p.icon) for p in pages],
                            on_select=self.show_page)
        self.menu.pack(side="left", fill="y", before=self.pages)
        for page in pages:
            self.pages.add(page.key, page)
        #: Whether the user folded the menu, as against the window being narrow.
        self._folded = bool(self.prefs.get("menu_collapsed"))
        self.menu.set_collapsed(self._folded)
        self._body.bind("<Configure>", self._fold_if_narrow)
        self._show_header()

    def _fold_if_narrow(self, event: tk.Event) -> None:
        wanted = self._folded or event.width < px(NARROW)
        if wanted != self.menu.collapsed:
            self.menu.set_collapsed(wanted)

    def _on_map(self, event: tk.Event) -> None:
        """The window came on screen: set how Windows is to draw it."""
        # A binding on the root is also run for every child's Map.
        if event.widget is not self.root:
            return
        try:
            titlebar.apply(self.root, theme.CHROME, theme.TEXT)
            painting.repaint_only_what_changed(self.root)
        except Exception:  # noqa: BLE001 - a white title bar is no reason to fail
            LOG.exception("could not set how the window is drawn")

    def toggle_menu(self) -> None:
        """The hamburger: fold the menu to its icons, or open it out again."""
        self.menu.set_collapsed(not self.menu.collapsed)
        self._folded = self.prefs["menu_collapsed"] = self.menu.collapsed

    def show_page(self, key: str) -> None:
        self.commit_typing()
        self._safely(lambda: self.pages.show(key))

    def commit_typing(self) -> None:
        """Take what is typed in the box with the focus as finished: the window
        is about to show something else, and leaving a box is how it applies."""
        try:
            box = self.root.focus_get()
        except KeyError:  # a drop-down's own list, which tkinter does not know
            return
        if isinstance(box, Field):
            box.commit()
        elif isinstance(box, ttk.Combobox):
            box.event_generate("<FocusOut>")

    def _safely(self, action: Callable[[], None]) -> None:
        """Run something of a page's. A page that fails must not take the window
        with it: it would fail again, unseen, every time it was opened."""
        try:
            action()
        except Exception as exc:  # noqa: BLE001 - see above
            self._poll_failed(exc)

    def page(self, key: str):
        return self.pages.pages[key]

    def _show_header(self) -> None:
        """The pills: which aircraft, and whether the labels are going out."""
        current = self.daemon_status
        self.state_pill.show(*self._state_words(current))
        aircraft = current.aircraft_text(self.profile_names())
        if aircraft:
            self.aircraft_pill.show(aircraft if len(aircraft) <= 40 else aircraft[:39] + "…")
            if not self.aircraft_pill.winfo_manager():
                self.aircraft_pill.pack(side="right")
        else:
            self.aircraft_pill.pack_forget()

    def _state_words(self, current: status.DaemonStatus) -> tuple[str, str]:
        if not current.running:
            return "Stopped", theme.MUTED
        if current.level == status.WAITING:
            return "Waiting for X-Plane", theme.ACCENT
        if current.level == status.WARNING:
            return current.state_line(), theme.WARN
        if self.daemon_offline:
            return "Reading saved frames", theme.ACCENT
        return ("Sending labels", theme.OK) if self.publish.get() else (
            "Not sending", theme.MUTED)

    # -- configuration -------------------------------------------------------

    def notify_config_changed(self) -> None:
        self.refresh_profiles()
        for page in self.pages.pages.values():
            self._safely(page.changed)
        # The daemon reads the file once, when it starts; a running one would
        # otherwise carry on with what the file said before. One that failed, or
        # was not started over a broken file, may well work now.
        if self.daemon.is_running:
            self.restart_daemon()
        elif self.pages.pages and not self.config_error and self.page("monitor").stopped_because:
            self.request_start()

    def load_config(self) -> None:
        """Read the config file, and hand it to every page. The defaults stand in
        for one the daemon would refuse."""
        self._watched["config"] = self._signature(self.config_path)
        self.config_error = ""
        try:
            document = (configio.read_document(self.config_path) if self.config_path
                        else configio.default_document())
            config = self._checked(document)
        except Exception as exc:  # noqa: BLE001 - every failure is a message to show
            document = configio.default_document()
            config = self._checked(document)
            self.config_error = why_not(exc)
            self.set_status(self.config_error, "error")
        self.document, self.config = document, config
        self._remember_files("labels", "profiles")
        self.notify_config_changed()

    def _checked(self, document: Mapping[str, Any]) -> AppConfig:
        """The document as the daemon would read it. Raises if it would not."""
        return configio.validate(
            document, base_dir=self.config_path.parent if self.config_path else None)

    def create_config(self, target: Path) -> bool:
        """Write a new config file at ``target`` and use it. False on failure."""
        example = prefs.example_config()
        try:
            configio.write_text(target, configio.read_text(example) if example is not None
                                else configio.dumps(configio.default_document()), backup=False)
        except configio.ConfigIoError as exc:
            self.set_status(str(exc), "error")
            return False
        self.config_path = target
        return True

    def save_settings(self, changes: Mapping[configio.Key, Any], said: str = "Saved.") -> bool:
        """Change settings in config.toml, and nothing else in it.

        The file is read again first, so what somebody has just saved from an
        editor is built on rather than overwritten. What the daemon would
        refuse is not written, and the status bar says why.
        """
        if self.config_path is None and not self.create_config(self.project_root / "config.toml"):
            return False
        try:
            text = configio.read_text(self.config_path)
            text = configio.change(text, configio.with_every_display(configio.loads(text),
                                                                     changes))
            document = configio.loads(text)
            config = self._checked(document)
            configio.write_text(self.config_path, text)
        except Exception as exc:  # noqa: BLE001 - every failure is a message to show
            self.set_status(f"Not saved: {why_not(exc)}", "error")
            return False
        self.document, self.config = document, config
        self.config_error = ""
        # All of it: what follows reads the other files again too.
        self._remember_files()
        self.set_status(said)
        self.notify_config_changed()
        return True

    def open_config(self) -> None:
        """The settings file, in the user's editor. A save there is noticed."""
        if self.config_path is not None:
            self.set_status(open_file(self.config_path), "error")

    def learn_labels(self, labels: Iterable[str]) -> None:
        """Make sure the vocabulary has ``labels``.

        One it lacks still reads, but never as an exact match, so every attempt
        there is gets made at it each time it changes.
        """
        path = configio.labels_path(self.document, self.config_path)
        try:
            if not configio.missing_labels(path, labels):
                return
            changes: dict[configio.Key, Any] = {}
            if self.config_path is not None and not configio.get_in(
                    self.document, ("ocr", "labels_file")):
                path, changes = configio.own_labels_file(self.config_path)
            configio.add_labels(path, labels)
        except configio.ConfigIoError as exc:
            self.set_status(str(exc), "error")
            return
        if changes:
            self.save_settings(changes)
        else:
            self._remember_files("labels")
            self.notify_config_changed()

    def config_argument(self) -> str | None:
        """The ``-c`` value for a child, or None when there is no file."""
        return str(self.config_path.resolve()) if self.config_path else None

    def config_problem(self) -> str:
        """Why the daemon would refuse the configuration, or ""."""
        return self.config_error

    def all_display_keys(self) -> list[str]:
        """Every display there is, in the file's order. What the daemon checks a
        profile against: one that is not used is still a display."""
        return [display.key for display in self.config.displays]

    def display_keys(self) -> list[str]:
        """The displays in use, in the file's order."""
        return [display.key for display in self.config.active_displays]

    # -- profiles ------------------------------------------------------------

    def refresh_profiles(self) -> None:
        self.profiles = profileio.list_profiles(
            profileio.folder(self.document, self.config_path), self.all_display_keys())

    def profile_names(self) -> dict[str, str]:
        return {profile.key: profile.name for profile in self.profiles.profiles}

    def window_titles(self) -> dict[str, str]:
        """What the daemon finds each display's window by: the loaded aircraft's
        names where its profile has any, else Default's."""
        loaded = self.daemon_status.loaded_profile
        profile = next((p for p in self.profiles.profiles if p.key == loaded), None)
        return windows_for(Selection(None, profile), window_titles(self.config))

    def notify_profiles_changed(self) -> None:
        """A profile file changed. The daemon notices by itself."""
        self.refresh_profiles()
        self._remember_files("profiles")
        for page in self.pages.pages.values():
            self._safely(page.changed)
        self._show_header()

    # -- files somebody may be editing ---------------------------------------

    @staticmethod
    def _signature(path: Path | None) -> Any:
        try:
            stat = path.stat() if path is not None else None
        except OSError:
            return None
        return stat and (stat.st_mtime_ns, stat.st_size)

    def _signatures(self) -> dict[str, Any]:
        folder = profileio.folder(self.document, self.config_path)
        return {
            "config": self._signature(self.config_path),
            "labels": self._signature(configio.labels_path(self.document, self.config_path)),
            "profiles": [(p.name, self._signature(p)) for p in sorted(folder.glob("*.toml"))],
        }

    def _remember_files(self, *which: str) -> None:
        """Take the files as they are now for seen; only ``which``, if given.
        Only what has just been read: anything else would go unnoticed."""
        now = self._signatures()
        self._watched.update({name: now[name] for name in which or now})

    def watch_files(self) -> None:
        """Take up what was saved outside the window since the last look."""
        before, now = dict(self._watched), self._signatures()
        changed = {name for name in now if now[name] != before.get(name)}
        self._watched = now
        if "config" in changed:
            try:
                self._checked(configio.read_document(self.config_path))
            except Exception as exc:  # noqa: BLE001 - every failure is a message to show
                # Half-edited: what is running goes on as it was, and is not
                # started again until the file is whole.
                self.config_error = why_not(exc)
                self.set_status(self.config_error, "error")
                self.notify_daemon_status()
                changed -= {"config", "labels"}
            else:
                self.load_config()
                self.set_status("Took up the change to the settings file.")
                return
        if "labels" in changed:
            self.notify_config_changed()
        elif "profiles" in changed:
            self.notify_profiles_changed()

    # -- running commands ----------------------------------------------------

    def set_status(self, message: str, level: str = "info") -> None:
        self.status.set(message, level)

    @property
    def busy(self) -> bool:
        return self._task is not None

    def run_task(self, spec: commands.CommandSpec, values: dict[str, Any] | None = None,
                 done: Callable[[bool, list[str]], None] | None = None) -> None:
        """Run a one-shot command, after any that is running. A second request
        for the same command takes the place of one still waiting."""
        self._waiting = deque(task for task in self._waiting if task.spec is not spec)
        self._waiting.append(Task(spec, dict(values or {}), done))
        self._next_task()

    def _next_task(self) -> None:
        if self._task is not None or not self._waiting:
            return
        task = self._task = self._waiting.popleft()
        if task.spec.takes_image:
            task.values.setdefault("image", self.image_source.get().strip())
        command = commands.full_command(commands.build_argv(
            task.spec, task.values, config=self.config_argument(), verbose=self.verbose.get()))
        self.log.append(commands.quote_command(command), "command")
        self.set_status(task.spec.busy)
        self.task.start(command, cwd=self.project_root)

    def start_daemon(self, values: dict[str, Any], sink: Callable[[Event], None]) -> bool:
        """Start ``run`` with ``values``, its output going to ``sink``."""
        if self.daemon.is_running:
            return False
        values = dict(values)
        values.setdefault("image", self.image_source.get().strip())
        values.setdefault("publisher", "" if self.publish.get() else "console")
        argv = commands.build_argv(commands.RUN, values, config=self.config_argument(),
                                   verbose=self.verbose.get())
        self._daemon_sink = sink
        self.daemon_offline = bool(str(values.get("image") or "").strip())
        self.daemon.start(commands.full_command(argv), cwd=self.project_root)
        return True

    def stop_daemon(self) -> None:
        """Ask the daemon to stop. Not waited for: its Finished event says
        when it has, and until then the window stays usable."""
        if self.daemon.is_running and not self._stopping:
            self._stopping = True
            threading.Thread(target=self.daemon.stop, name="stop-daemon", daemon=True).start()

    def restart_daemon(self) -> None:
        """Stop the daemon and start it again once it has gone.

        Again, not at once: the old one holds the pop-outs' capture sessions
        and the X-Plane connection until its ``finally`` has run, and the new
        one would race it for both. :meth:`daemon_finished` does the start.
        """
        if not self.daemon.is_running:
            self.request_start()
            return
        if self._stopping and not self._restart_pending:
            return  # stopped from the tray, and to stay that way
        self._restart_pending = True
        self.stop_daemon()

    def daemon_finished(self) -> None:
        """The daemon's Finished or Failed event has been handled."""
        self._stopping = False
        if self._restart_pending and not self.quitting:
            self._restart_pending = False
            self.root.after_idle(self.request_start)

    def _poll(self) -> None:
        """Drain both children, then ask to be called again -- whatever happened.

        The reschedule is in a ``finally`` rather than on the last line, and
        that is the whole point of this method. Tkinter *catches* an exception
        raised inside an ``after`` callback, so a reschedule at the bottom is
        skipped by any failure above it and the polling stops for good, while
        the window carries on looking healthy and, under ``pythonw.exe``, the
        traceback goes to a stderr nobody can see. The failure is said out loud
        in :meth:`_poll_failed` instead.
        """
        try:
            self.drain_children()
        except Exception as exc:  # noqa: BLE001 - a handler must not kill the loop
            self._poll_failed(exc)
        finally:
            if not self.quitting:
                self.root.after(POLL_MS, self._poll)

    def drain_children(self) -> None:
        """One pass over both children's queues and the action queue.

        Each event, and each of the three stages, fails on its own. One
        raising handler used to lose the rest of its batch -- the Finished
        that puts the buttons back among them -- and a handler that raised on
        every poll meant the actions after it were never drained at all, so
        the tray's Open, Start and Quit silently stopped working.
        """
        for stage in (self._drain_daemon, self._drain_task, self.drain_actions, self._watch):
            if self.quitting:
                return
            try:
                stage()
            except Exception as exc:  # noqa: BLE001 - one stage must not starve the next
                self._poll_failed(exc)

    def _drain_daemon(self) -> None:
        for event in self.daemon.drain():
            if self._daemon_sink is not None:
                self._dispatch(self._daemon_sink, event)

    def _watch(self) -> None:
        if time.monotonic() >= self._watch_due:
            self._watch_due = time.monotonic() + WATCH_SECONDS
            self.watch_files()

    def _drain_task(self) -> None:
        for event in self.task.drain():
            self._dispatch(self._task_event, event)

    def _dispatch(self, handler: Callable[[Any], None], item: Any) -> None:
        """``handler(item)``, with a failure counted and reported, not raised."""
        try:
            handler(item)
        except Exception as exc:  # noqa: BLE001 - see drain_children
            self._poll_failed(exc)

    def _poll_failed(self, exc: BaseException) -> None:
        """Report a handler that raised, rather than swallowing it: to stderr
        for anyone running from a console, and in the status bar for everybody
        else. Defensive to the last, since it runs from an exception handler.
        """
        self.poll_failures += 1
        self.last_poll_error = traceback.format_exc()
        try:
            sys.stderr.write(self.last_poll_error)
        except Exception:  # noqa: BLE001 - pythonw.exe has no stderr to write to
            pass
        try:
            self.set_status(
                f"Something in the window failed: {exc!r}. Some of it may be missing; the "
                "window is still running.",
                "error",
            )
        except Exception:  # noqa: BLE001 - the status bar is not worth a second failure
            pass

    def _task_event(self, event: Event) -> None:
        task = self._task
        if task is None:
            return
        if isinstance(event, Line):
            task.lines.append(event.text)
            self.log.append(event.text, classify(event.text))
            return
        if isinstance(event, Failed):
            self.log.append(event.message, "error")
            worked, reason = False, event.message
        elif isinstance(event, Finished):
            worked = event.returncode == 0
            reason = "" if worked else (failure_reason(task.lines)
                                        or f"exit code {event.returncode}")
        else:
            return
        self._task = None
        self.set_status(reason, "info" if worked else "error")
        try:
            if task.done is not None:
                task.done(worked, task.lines)
        finally:
            self._next_task()

    # -- the tray, and requests from other threads ----------------------------

    def post_action(self, action: str) -> None:
        """Ask for ``action`` on the Tk thread. Safe to call from any thread."""
        self.actions.put(action)

    def drain_actions(self) -> None:
        """Carry out what the tray and the single-instance guard asked for."""
        for _ in range(50):
            try:
                action = self.actions.get_nowait()
            except queue.Empty:
                break
            self._dispatch(self.handle_action, action)
            if self.quitting:
                # The root is gone: nothing after Quit may touch Tk.
                return
        icon = self.tray
        if icon is None or not self.window_hidden:
            return
        if icon.failed:
            # Whichever way the failure arrived -- a FAILED on the queue, or
            # set directly by a start() that raised -- a hidden window with no
            # icon to bring it back from is a process nobody can see.
            self.show_window()
            self.set_status(
                f"The notification-area icon could not be shown ({icon.failed}), so "
                "the window was opened instead.", "warning")
        elif icon.overdue():
            self.show_window()
            self.set_status(
                "The notification-area icon did not appear, so the window was opened "
                "instead. Monitoring is unaffected.", "warning")

    def handle_action(self, action: str) -> None:
        icon = self.tray
        if icon is not None and icon.handle(action):
            if icon.failed and self.window_hidden:
                self.show_window()
                self.set_status(
                    f"The notification-area icon could not be shown ({icon.failed}), so "
                    "the window was opened instead.", "warning")
            return
        if action == tray.SHOW:
            self.show_window()
        elif action == tray.START:
            if not self.daemon.is_running:
                self.request_start()
            elif self._stopping:
                self._restart_pending = True
        elif action == tray.STOP:
            self._restart_pending = False
            self.stop_daemon()
        elif action == tray.QUIT:
            self.close()

    def request_start(self) -> None:
        """Start monitoring through the Monitor page's own start(), so opening
        the window, the tray and a restart cannot start the daemon three
        different ways."""
        self.page("monitor").start()

    def displays_live(self) -> bool:
        """Whether a picture of every display could be taken right now."""
        if self.image_source.get().strip():
            return True
        windows = self.daemon_status.windows
        keys = self.display_keys()
        return bool(keys) and all(windows.get(key) == CAPTURING for key in keys)

    def notify_daemon_status(self) -> None:
        self._show_header()
        page = self.pages.pages.get(self.pages.current)
        if page is not None:
            self._safely(page.status_changed)

    def monitoring_changed(self, running: bool, detail: str = "",
                           *, waiting: bool = False, aircraft: str = "",
                           radios: str = "") -> None:
        """The Monitor page's view of the daemon changed; show it on the icon."""
        if self.tray is None:
            return
        self.tray.update(tray.TrayState(
            running=running, detail=detail,
            offline=running and self.daemon_offline,
            waiting=waiting, aircraft=aircraft, radios=radios,
        ))

    def monitoring_ended(self, reason: str) -> None:
        """The daemon stopped, for ``reason`` if it was not asked to. With the
        window hidden the icon is the only place left to say so."""
        if self.tray is not None and self.window_hidden and reason:
            self.tray.notify(f"GlassLinkXP stopped: {reason}. Open it to see more.")

    def show_window(self) -> None:
        self.window_hidden = False
        self.root.deiconify()
        self.root.lift()
        try:
            self.root.focus_force()
        except tk.TclError:
            pass

    def hide_window(self) -> None:
        """Withdraw into the tray. The window keeps running; only the frame goes."""
        if self.root.winfo_ismapped():
            # Before withdrawing: once it is gone, winfo_geometry is no longer
            # the size the user left it at.
            self.prefs["window"] = self.root.winfo_geometry()
        self.window_hidden = True
        self.root.withdraw()

    def hide_to_tray(self) -> None:
        self.commit_typing()
        self.hide_window()
        self.save_prefs()
        if self.tray is not None:
            self.tray.notify_hidden_once()

    # -- shutdown ------------------------------------------------------------

    def on_close(self) -> None:
        """The window's close button: hide into the tray, or quit, by preference."""
        usable = self.tray is not None and self.tray.usable
        if tray.close_action(bool(self.close_to_tray.get()), usable) == "hide":
            self.hide_to_tray()
            return
        self.close()

    def close(self) -> None:
        """Quit, unless that would lose something the user wants to keep."""
        self.commit_typing()
        unsaved = [(page, what) for page in self.pages.pages.values()
                   if (what := page.unsaved_work())]
        if unsaved:
            # From the tray's menu there may be no window to ask in.
            self.show_window()
            if not messagebox.askokcancel(
                    TITLE, f"Close without saving {' and '.join(what for _p, what in unsaved)}?",
                    parent=self.root, icon="warning"):
                self.show_page(unsaved[0][0].key)
                return
        self.quit_app()

    def quit_app(self) -> None:
        """Stop everything and close."""
        self._restart_pending = False
        if self.daemon.is_running:
            self.daemon.stop()
        if self.task.is_running:
            self.task.stop(grace=1.0)
        self.save_prefs()
        if self.tray is not None:
            self.tray.stop()
        self.quitting = True
        self.root.destroy()

    def save_prefs(self) -> None:
        """Write everything the window remembers. Safe to call at any time."""
        if self.root.winfo_ismapped():
            # A window that was never shown -- a background launch -- reports
            # 1x1, and storing that would open the next one as a speck.
            self.prefs["window"] = self.root.winfo_geometry()
        self.prefs.update({
            "config_path": str(self.config_path) if self.config_path else "",
            "image_source": self.image_source.get(),
            "verbose": bool(self.verbose.get()),
            "publish": bool(self.publish.get()),
            "close_to_tray": bool(self.close_to_tray.get()),
            "page": self.pages.current,
        })
        prefs.save(self.prefs)


def set_window_icon(root: tk.Tk, *, platform: str = sys.platform) -> tk.PhotoImage | None:
    """Put the app's icon on every window, in place of Tk's feather.

    On Windows the .ico, which carries a drawing for each size the title bar,
    the taskbar and Alt-Tab ask for; elsewhere the PNG, as Tk reads no .ico
    there. Returns the PNG's image, which the caller must keep a reference to.
    A missing or unreadable file costs the icon, not the window.
    """
    try:
        if platform == "win32":
            root.iconbitmap(default=str(ICON_ICO))
            return None
        image = tk.PhotoImage(master=root, file=str(ICON_PNG))
        root.iconphoto(True, image)
        return image
    except tk.TclError:
        LOG.exception("could not set the window icon")
        return None


def build(root: tk.Tk, config_path: str | Path | None = None, *,
          tray_backend: tray.BackendFactory | None = None,
          background: bool = False,
          registry: autostart.Registry | None = _DEFAULT,
          monitor: bool = True) -> GuiApp:
    """Create the application and every page. Kept apart from ``launch`` so a
    test can build the whole window without entering the event loop.

    ``tray_backend`` is the notification-area icon's factory, or None for no
    icon -- which is what every test gets unless it passes a fake, and what
    any platform but Windows gets from ``launch``. ``background`` is
    ``gui --tray``. ``registry`` replaces the Windows Run key, for tests.
    ``monitor`` False opens the window without starting the daemon: tests
    pass it, because a window that has been built and is then pumped with
    ``update()`` would otherwise start a real one.
    """
    from . import tabs  # noqa: PLC0415 - cv2 and the rest of the pages, after Tk is up

    theme.apply(root)
    app = GuiApp(root, config_path, tray_backend=tray_backend, background=background,
                 registry=registry)
    app.add_pages([page(app) for page in tabs.PAGES])
    app.notify_config_changed()
    app.show_page("monitor")
    app.show_page(str(app.prefs.get("page") or ""))

    plan = tray.launch_plan(
        background=background,
        monitor=monitor,
        tray_available=app.tray is not None,
        config_problem=app.config_error,
    )
    if app.tray is not None:
        app.tray.start()
    if background:
        # launch() withdrew the root before building, so the window never
        # flashes up on the way to the tray; this settles where it ends up.
        if plan.show_window:
            app.show_window()
        else:
            app.hide_window()
    if plan.start_monitoring:
        # After idle rather than now: starting wants the window fully built
        # behind it, in case it has to show a dialog saying why it cannot.
        app.root.after_idle(app.request_start)
    if plan.reason:
        app.set_status(plan.reason, "warning")
    return app
