"""The window: shared state, the child processes, and the frame around the tabs.

Everything that more than one tab needs lives here -- which config file is
open, whether we are reading a live window or a folder of PNGs, and the two
child processes. The tabs themselves are in ``tabs.py``; the menu and the
page they sit in are ``widgets.NavMenu`` and ``widgets.PageBook``.

Two children, never one: the daemon (``run``) is long lived and runs for as
long as the window is open, while every other command is a one-shot that
finishes on its own. Sharing a single slot between them would mean pressing
"Take a picture" silently killed the running daemon.

The daemon is started when the window opens and runs until it quits: there
is no Start button. It waits for X-Plane on its own, attaches as the pop-outs
appear, and publishes whenever it is reading. A change to the configuration
file restarts it, because the daemon reads the file once, when it starts.
"""

from __future__ import annotations

import logging
import queue
import sys
import tkinter as tk
import traceback
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable

from ..config import ConfigError
from . import ICON_ICO, ICON_PNG, autostart, commands, configio, prefs, status, theme, titlebar, tray
from .logparse import classify
from .runner import CommandRunner, Event, Failed, Finished, Line, Started
from .widgets import NavMenu, OutputPane, PageBook, Pill, Section, StatusBar

LOG = logging.getLogger("glasslinkxp.gui")

#: How often the UI drains the child processes' output. 20 Hz: fast enough
#: that the log reads as live next to a 28 Hz daemon, slow enough that the
#: draining itself is not what the main thread spends its time on.
POLL_MS = 50

TITLE = "GlassLinkXP"

#: "Use the real one": a sentinel, because None already means "no registry".
_DEFAULT: Any = object()


class GuiApp:
    """The application. Owns the root window; tabs are given a reference to it."""

    def __init__(self, root: tk.Tk, config_path: str | Path | None = None, *,
                 tray_backend: tray.BackendFactory | None = None,
                 background: bool = False,
                 registry: autostart.Registry | None = _DEFAULT,
                 sections: tuple[Section, ...] = ()) -> None:
        self.root = root
        self.prefs = prefs.load()
        self.project_root = prefs.project_root()

        self.config_path: Path | None = prefs.resolve_config_path(
            config_path, self.prefs.get("config_path"), self.project_root
        )
        #: No config file found on launch: this is a first run, and the window
        #: opens on Setup. Read once at startup -- it describes how this
        #: session started, and the file made for it below does not undo that.
        self.first_run = self.config_path is None
        self.document: dict[str, Any] = {}
        self._config_listeners: list[Callable[[], None]] = []

        # The daemon is started with `run --stop-on-eof` (commands.RUN), so its
        # stdin is a pipe this process holds: closing it is Stop, and if this
        # process dies the OS closes it and the daemon stops too.
        self.daemon = CommandRunner("daemon", stop_by_closing_stdin=True)
        self.task = CommandRunner("command")
        self._task_pane: OutputPane | None = None
        self._task_lines: list[str] = []
        self._task_done: Callable[[int, list[str]], None] | None = None
        self._daemon_sink: Callable[[Event], None] | None = None
        #: What the running daemon has said about itself -- X-Plane and the
        #: windows, the aircraft profile, the NAV/COM rows. Fed by the Monitor tab,
        #: which owns the daemon's output; read by every tab that shows any of
        #: it and by the tray, so none of them parses the log a second time.
        self.daemon_status = status.DaemonStatus()
        self._status_listeners: list[Callable[[], None]] = []
        #: Told when a profile file is created or saved, so every tab listing
        #: profiles re-reads the folder -- without the whole-window refresh a
        #: config change sets off, which would discard other tabs' unsaved work.
        self._profile_listeners: list[Callable[[], None]] = []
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

        #: Requests from other threads -- the tray icon's menu, and a second
        #: launch asking this window to come forward -- as action names.
        #: Drained on the Tk thread by the same poll that drains the children,
        #: because nothing on another thread may touch Tk, ``root.after``
        #: included. See ``tray.py``.
        self.actions: queue.Queue[str] = queue.Queue()
        #: ``gui --tray``: opened hidden, monitoring. Describes how this
        #: session started, like ``first_run``; ``build`` acts on it.
        self.background = background
        #: The window is withdrawn into the tray (or waiting for it to appear).
        self.window_hidden = False
        #: Why the config file could not be read on the last load, or "".
        #: A background launch will not start the daemon over one, because the
        #: Monitor tab would validate the built-in defaults standing in for it.
        self.config_error = ""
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
        self.config_display = tk.StringVar(value="")

        self._build(sections)
        if self.first_run:
            # The built-in defaults are a working calibration for the default
            # pop-out size, so a first run needs a file to save into, not a
            # walkthrough to make one: write it quietly, from the example.
            self.create_config(self.project_root / "config.toml")
        self.load_config(quiet=True)
        self.root.after(POLL_MS, self._poll)

    # -- layout --------------------------------------------------------------

    def _build(self, sections: tuple[Section, ...]) -> None:
        self.root.title(TITLE)
        # Held on self: Tk drops an image Python no longer references, and
        # the icon would go blank.
        self.icon_image = set_window_icon(self.root)
        self.root.minsize(980, 660)
        geometry = str(self.prefs.get("window") or "")
        if geometry:
            try:
                self.root.geometry(geometry)
            except tk.TclError:
                pass
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.bind("<Map>", self._on_map, add="+")

        # The window's own title bar carries the name (and, on Windows, is
        # drawn in this same colour -- see titlebar.py), so the header below
        # it holds only the menu button and the two pills.
        header = tk.Frame(self.root, background=theme.CHROME, height=48)
        header.pack(fill="x", side="top")
        self.menu_button = tk.Label(header, text="\u2630", font=theme.ICON_FONT,
                                    background=theme.CHROME, foreground=theme.TEXT,
                                    padx=14, pady=8, cursor="hand2")
        self.menu_button.pack(side="left")
        self.menu_button.bind("<Button-1>", lambda _e: self.toggle_menu())
        self.state_pill = Pill(header)
        self.state_pill.pack(side="right", padx=(6, 14), pady=8)
        self.aircraft_pill = Pill(header)
        self.aircraft_pill.pack(side="right", pady=8)

        # Packed before the body, and that order is load-bearing: pack gives
        # space in packing order, so the status bar must claim its strip along
        # the bottom before a page that wants more height than the window has.
        self.status = StatusBar(self.root)
        self.status.pack(fill="x", side="bottom")

        body = ttk.Frame(self.root)
        body.pack(fill="both", expand=True)
        self.menu = NavMenu(body, sections, on_select=self.show_section)
        self.menu.pack(side="left", fill="y")
        self.pages = PageBook(body, sections, on_change=self._page_changed)
        self.pages.pack(side="left", fill="both", expand=True)
        self.menu.set_collapsed(bool(self.prefs.get("menu_collapsed")))
        self._show_header()

    def _on_map(self, event: tk.Event) -> None:
        """The window came on screen: have Windows draw its title bar dark."""
        # A binding on the root is also run for every child's Map.
        if event.widget is not self.root:
            return
        try:
            titlebar.apply(self.root, theme.CHROME, theme.TEXT)
        except Exception:  # noqa: BLE001 - a white title bar is no reason to fail
            LOG.exception("could not set the title bar colour")

    def toggle_menu(self) -> None:
        """The hamburger: fold the menu to its icons, or open it out again."""
        self.menu.set_collapsed(not self.menu.collapsed)
        self.prefs["menu_collapsed"] = self.menu.collapsed

    def show_section(self, key: str) -> None:
        self.pages.select(self.pages.first_of(key))

    def select_tab(self, index: int) -> None:
        self.pages.select(index)

    def _page_changed(self) -> None:
        self.menu.set_active(self.pages.section_of(self.pages.current_index()))

    def _show_header(self) -> None:
        """The pills: which aircraft, and whether the labels are going out."""
        current = self.daemon_status
        self.state_pill.show(*self._state_words(current))
        aircraft = current.aircraft_short()
        self.aircraft_pill.show(f"\u2708  {aircraft}" if aircraft else "No aircraft")

    def _state_words(self, current: status.DaemonStatus) -> tuple[str, str]:
        if not current.running:
            return "Stopped", theme.MUTED
        if current.level == status.WAITING:
            return "Waiting for X-Plane", theme.ACCENT
        if current.level == status.WARNING:
            return current.state_line(), theme.WARN
        if self.daemon_offline:
            return "Reading saved frames", theme.ACCENT
        return ("Publishing" if self.publish.get() else "Watching"), theme.OK

    # -- configuration -------------------------------------------------------

    def on_config_changed(self, callback: Callable[[], None]) -> None:
        self._config_listeners.append(callback)

    def notify_config_changed(self) -> None:
        for callback in list(self._config_listeners):
            callback()
        # The daemon reads the file once, when it starts; a running one would
        # otherwise carry on with what the file said before.
        if self.daemon.is_running:
            self.restart_daemon()

    def load_config(self, quiet: bool = False) -> None:
        """Re-read the config file into the editable document."""
        if self.config_path is None:
            self.document = configio.default_document()
            self.config_error = ""
            self.config_display.set("(no file -- built-in defaults)")
            if not quiet:
                self.set_status("No configuration file open. Using the built-in defaults.",
                                "warning")
            self.notify_config_changed()
            return
        try:
            self.document = configio.read_document(self.config_path)
        except configio.ConfigIoError as exc:
            self.document = configio.default_document()
            self.config_error = str(exc)
            self.config_display.set(f"{self.config_path}  (could not be read)")
            self.set_status(str(exc), "error")
            self.notify_config_changed()
            return
        self.config_error = ""
        self.config_display.set(str(self.config_path))
        if not quiet:
            self.set_status(f"Loaded {self.config_path}")
        self.notify_config_changed()

    def choose_config(self) -> None:
        path = filedialog.askopenfilename(
            parent=self.root, title="Open a configuration file",
            initialdir=str(self.project_root),
            filetypes=[("Configuration files", "*.toml"), ("All files", "*.*")],
        )
        if not path:
            return
        self.config_path = Path(path)
        self.load_config()

    def new_config(self) -> None:
        """Create a config file, seeded from the documented example."""
        path = filedialog.asksaveasfilename(
            parent=self.root, title="Create a configuration file",
            initialdir=str(self.project_root), initialfile="config.toml",
            defaultextension=".toml",
            filetypes=[("Configuration files", "*.toml"), ("All files", "*.*")],
        )
        if not path:
            return
        if self.create_config(Path(path)):
            self.set_status(f"Created {self.config_path}.")

    def create_config(self, target: Path) -> bool:
        """Write a new config file at ``target`` and open it. False on failure.

        A first run makes one without asking where: every tab that writes a
        setting degrades to "this is only set for now" with no file open, so
        a window that did not make one would quietly discard the user's work.
        """
        example = prefs.example_config()
        try:
            if example is not None:
                target.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
            else:
                configio.save(target, configio.default_document(), backup=False)
        except OSError as exc:
            messagebox.showerror(TITLE, f"Could not create {target}:\n{exc}", parent=self.root)
            return False
        self.config_path = target
        self.load_config(quiet=True)
        return True

    def config_argument(self) -> str | None:
        """The ``-c`` value for a child, or None when no file is open."""
        return str(self.config_path.resolve()) if self.config_path else None

    def validate_document(self) -> str:
        """An empty string if the current document is usable, else why not.

        Every failure is a message to show, which is what the Settings tab's
        three call sites of ``configio.validate`` already say for themselves.
        This one used to catch ``ConfigError`` and ``ValueError`` only, and a
        document can raise neither: a config file holding ``loop_hz = "12"``
        -- a string where a number belongs, which the Raw file tab writes
        through untouched -- reaches a comparison inside the daemon's own
        validation and comes back out as a ``TypeError``. That escaped, Tk
        caught it, and Start did nothing at all with no dialog to say why.

        A ``ConfigError`` is a sentence written for the user, so it is shown
        as it is. Anything else is a bug or a mistyped value, and its class is
        worth having in front of whoever is reading the message.
        """
        try:
            base = self.config_path.parent if self.config_path else None
            configio.validate(self.document, base_dir=base)
        except ConfigError as exc:
            return str(exc)
        except Exception as exc:  # noqa: BLE001 - every failure is a message to show
            return f"{type(exc).__name__}: {exc}"
        return ""

    def display_keys(self) -> list[str]:
        displays = self.document.get("display")
        if isinstance(displays, dict) and displays:
            return [key for key in displays]
        return ["pfd", "mfd"]

    # -- file pickers --------------------------------------------------------

    def choose_image_file(self) -> None:
        path = filedialog.askopenfilename(
            parent=self.root, title="Choose a PNG to read frames from",
            initialdir=str(self.project_root),
            filetypes=[("PNG images", "*.png"), ("All files", "*.*")],
        )
        if path:
            self.image_source.set(path)

    def choose_image_dir(self) -> None:
        path = filedialog.askdirectory(
            parent=self.root, title="Choose a folder of PNG frames",
            initialdir=str(self.project_root),
        )
        if path:
            self.image_source.set(path)

    # -- running commands ----------------------------------------------------

    def set_status(self, message: str, level: str = "info") -> None:
        self.status.set(message, level)

    def run_task(
        self,
        spec: commands.CommandSpec,
        values: dict[str, Any] | None = None,
        pane: OutputPane | None = None,
        on_finish: Callable[[int, list[str]], None] | None = None,
        include_image: bool = True,
    ) -> bool:
        """Start a one-shot subcommand. False if it could not be started."""
        if self.task.is_running:
            self.set_status("Another command is still running -- wait for it to finish.",
                            "warning")
            return False
        values = dict(values or {})
        if include_image and any(option.key == "image" for option in spec.options):
            values.setdefault("image", self.image_source.get().strip())
        try:
            argv = commands.build_argv(
                spec, values, config=self.config_argument(), verbose=self.verbose.get()
            )
        except (commands.MissingOption, ValueError) as exc:
            self.set_status(str(exc), "error")
            messagebox.showwarning(TITLE, str(exc), parent=self.root)
            return False
        command = commands.full_command(argv)
        self._task_pane = pane
        self._task_lines = []
        self._task_done = on_finish
        if pane is not None:
            pane.append(commands.quote_command(command), "command")
        self.task.start(command, cwd=self.project_root)
        self.set_status(f"Running {spec.name}...")
        return True

    def start_daemon(self, values: dict[str, Any], sink: Callable[[Event], None]) -> bool:
        """Start ``run`` with ``values``, its output going to ``sink``."""
        if self.daemon.is_running:
            self.set_status("The daemon is already running.", "warning")
            return False
        values = dict(values)
        values.setdefault("image", self.image_source.get().strip())
        values.setdefault("publisher", "" if self.publish.get() else "console")
        try:
            argv = commands.build_argv(
                commands.RUN, values, config=self.config_argument(), verbose=self.verbose.get()
            )
        except (commands.MissingOption, ValueError) as exc:
            self.set_status(str(exc), "error")
            return False
        self._daemon_sink = sink
        self.daemon_offline = bool(str(values.get("image") or "").strip())
        self.daemon.start(commands.full_command(argv), cwd=self.project_root)
        return True

    def stop_daemon(self) -> None:
        if not self.daemon.is_running:
            return
        self.set_status("Stopping...")
        self.root.update_idletasks()
        self.daemon.stop()

    def restart_daemon(self) -> None:
        """Stop the daemon and start it again once it has gone.

        Again, not at once: the old one holds the pop-outs' capture sessions
        and the X-Plane connection until its ``finally`` has run, and the new
        one would race it for both. :meth:`daemon_finished` does the start.
        """
        if not self.daemon.is_running:
            self.request_start()
            return
        self._restart_pending = True
        self.stop_daemon()

    def daemon_finished(self) -> None:
        """The daemon's Finished or Failed event has been handled."""
        if self._restart_pending and not self.quitting:
            self._restart_pending = False
            self.root.after_idle(self.request_start)

    def _poll(self) -> None:
        """Drain both children, then ask to be called again -- whatever happened.

        The reschedule is in a ``finally`` rather than on the last line, and
        that is the whole point of this method. Tkinter *catches* an exception
        raised inside an ``after`` callback: it reports it and returns, so the
        callback simply does not finish. A reschedule written at the bottom is
        therefore skipped by any failure above it, and the polling stops for
        good -- while the window carries on looking perfectly healthy. No more
        log lines, no more board, no Finished event to put the buttons back,
        and Stop never learns the daemon has gone. Under ``pythonw.exe``,
        which is how this is started on Windows, the traceback goes to a
        stderr nobody can see, so there is not even a clue.

        One bad line of output reaching one tab's handler is enough to trigger
        it, which makes the failure both easy to hit and impossible to
        diagnose. The loop is kept alive here instead, and the failure is
        said out loud in :meth:`_poll_failed`.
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

        Split out from :meth:`_poll` so the polling above contains nothing but
        the keeping-alive, and so a test can drive a drain without waiting on
        the event loop.

        Each event, and each of the three stages, fails on its own. One
        raising handler used to lose the rest of its batch -- the Finished
        that puts the buttons back among them -- and a handler that raised on
        every poll meant the actions after it were never drained at all, so
        the tray's Open, Start and Quit silently stopped working.
        """
        for stage in (self._drain_daemon, self._drain_task, self.drain_actions):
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
        """Report a handler that raised, rather than swallowing it.

        Kept alive is not the same as kept quiet: a tab that raises on every
        line would otherwise drop output silently, which is the bug this is
        here to prevent, one layer down. The traceback goes to stderr for
        anyone running from a console, and the status bar says so for
        everybody else -- which is the only surface there is under
        ``pythonw.exe``.

        Defensive to the last: this runs from an exception handler, and
        anything it raised itself would land back in Tk's reporter. The
        reschedule would still happen -- it is in the ``finally`` -- but the
        message would be lost as well as the failure.
        """
        self.poll_failures += 1
        self.last_poll_error = traceback.format_exc()
        try:
            sys.stderr.write(self.last_poll_error)
        except Exception:  # noqa: BLE001 - pythonw.exe has no stderr to write to
            pass
        try:
            self.set_status(
                f"Something in the window failed while reading the output: {exc!r}. "
                "Some of it may be missing; the window is still running.",
                "error",
            )
        except Exception:  # noqa: BLE001 - the status bar is not worth a second failure
            pass

    def _task_event(self, event: Event) -> None:
        if isinstance(event, Line):
            self._task_lines.append(event.text)
            if self._task_pane is not None:
                self._task_pane.append(event.text, classify(event.text))
        elif isinstance(event, Failed):
            if self._task_pane is not None:
                self._task_pane.append(event.message, "error")
            self.set_status(event.message, "error")
        elif isinstance(event, Finished):
            if self._task_pane is not None:
                self._task_pane.append(
                    f"-- finished, exit code {event.returncode} --",
                    "plain" if event.returncode == 0 else "error",
                )
            self.set_status(
                "Done." if event.returncode == 0
                else f"That command failed (exit code {event.returncode}). "
                     "The output above says why.",
                "info" if event.returncode == 0 else "error",
            )
            done, self._task_done = self._task_done, None
            if done is not None:
                done(event.returncode, list(self._task_lines))
        elif isinstance(event, Started):
            pass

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
        elif action == tray.STOP:
            self.stop_daemon()
        elif action == tray.QUIT:
            self.quit_app(confirm=False)

    def request_start(self) -> None:
        """Start monitoring through the Monitor tab's own start(), so opening
        the window, the tray and a restart cannot start the daemon three
        different ways."""
        from . import tabs  # noqa: PLC0415 - avoids a cycle; tabs imports this module

        tabs.tab_widget(self, "RunTab").start()

    def on_profiles_changed(self, callback: Callable[[], None]) -> None:
        self._profile_listeners.append(callback)

    def notify_profiles_changed(self) -> None:
        for callback in list(self._profile_listeners):
            callback()

    def on_daemon_status(self, callback: Callable[[], None]) -> None:
        """Call ``callback`` whenever :attr:`daemon_status` changes."""
        self._status_listeners.append(callback)

    def notify_daemon_status(self) -> None:
        self._show_header()
        for callback in list(self._status_listeners):
            callback()

    def monitoring_changed(self, running: bool, detail: str = "",
                           *, waiting: bool = False, aircraft: str = "",
                           radios: str = "") -> None:
        """The Monitor tab's view of the daemon changed; show it on the icon."""
        if self.tray is None:
            return
        self.tray.update(tray.TrayState(
            running=running, detail=detail,
            offline=running and self.daemon_offline,
            waiting=waiting, aircraft=aircraft, radios=radios,
        ))

    def monitoring_ended(self, returncode: int | None, message: str = "") -> None:
        """The daemon stopped. If nobody can see the window, say so on the icon."""
        if self.tray is None or not self.window_hidden:
            return
        if returncode in (0, 130):
            return
        why = message or f"it exited with code {returncode}"
        self.tray.notify(f"Monitoring stopped: {why}. Open GlassLinkXP to see why.")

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
        self.quit_app()

    def quit_app(self, confirm: bool = True) -> None:
        """Stop everything and close. ``confirm`` asks first if the daemon runs.

        The tray's Quit passes False: it is a menu entry that says what it
        does, chosen deliberately, often with no window on screen to parent a
        question to.
        """
        if self.daemon.is_running:
            if confirm and not messagebox.askokcancel(
                TITLE, "Closing stops sending labels to X-Plane. Close anyway?",
                parent=self.root
            ):
                return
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
            "tab": max(0, self.pages.current_index()),
            "menu_collapsed": bool(self.menu.collapsed),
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
    """Create the application and every tab. Kept apart from ``launch`` so a
    test can build the whole window without entering the event loop.

    ``tray_backend`` is the notification-area icon's factory, or None for no
    icon -- which is what every test gets unless it passes a fake, and what
    any platform but Windows gets from ``launch``. ``background`` is
    ``gui --tray``. ``registry`` replaces the Windows Run key, for tests.
    ``monitor`` False opens the window without starting the daemon: tests
    pass it, because a window that has been built and is then pumped with
    ``update()`` would otherwise start a real one.
    """
    from . import tabs  # noqa: PLC0415 - avoids a cycle; tabs import this module's types

    theme.apply(root)
    app = GuiApp(root, config_path, tray_backend=tray_backend, background=background,
                 registry=registry, sections=tabs.SECTIONS)
    for tab in tabs.build_tabs(app):
        app.pages.add(tab, tab.section, tab.tab_title)
    if app.first_run:
        app.select_tab(tabs.tab_index("SetupTab"))
    else:
        stored = app.prefs.get("tab")
        app.select_tab(stored if isinstance(stored, int) and
                       0 <= stored < len(tabs.TAB_CLASSES) else 0)
    app.notify_config_changed()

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
