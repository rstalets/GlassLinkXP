"""The pages, except the Aircraft one (``aircraftpage.py``), and the menu's order."""

from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, ttk

from .. import capture, ocr
from ..config import StripGeometry
from . import autostart, checks, commands, configio, geometry, schema, status, theme, wizard
from .aircraftpage import AircraftPage
from .logparse import CAPTURING, LabelRow, classify, failure_reason, parse_row
from .page import Page
from .runner import Event, Failed, Finished, Line, Started
from .theme import px
from .widgets import (
    WHOLE,
    Field,
    GeometryCanvas,
    KeyStrip,
    Link,
    LogView,
    ScrollFrame,
    Segmented,
    label,
    panel,
    switch,
)


def listed(words: list[str]) -> str:
    """``PFD``, ``PFD and MFD``."""
    return " and ".join(words) if len(words) < 3 else f"{', '.join(words[:-1])} and {words[-1]}"


# ---------------------------------------------------------------------------
# Monitor
# ---------------------------------------------------------------------------


class MonitorPage(Page):
    """What the daemon is doing and what it is reading, live, and, when
    something is wrong, what and a way to it.

    It owns the daemon's output: every line comes here, whichever page is on
    screen, and goes to the log, the board and ``app.daemon_status``.
    """

    key, title, icon = "monitor", "Monitor", ""

    LEVEL_COLORS = {
        status.STOPPED: theme.MUTED,
        status.WAITING: theme.ACCENT,
        status.WARNING: theme.WARN,
        status.RUNNING: theme.OK,
    }

    def __init__(self, app) -> None:
        super().__init__(app)
        self.boards: dict[str, KeyStrip] = {}
        self._rows: dict[str, LabelRow] = {}
        self._vocabulary: frozenset[str] = frozenset()
        self.status = app.daemon_status
        #: What this page believes the daemon is doing. Kept rather than asking
        #: the process, because output is drained a poll behind it: the last
        #: lines of a daemon that has exited should not bring it back to life.
        self._running = False
        #: The daemon's own lines since it last started, for why it stopped.
        self._said: list[str] = []
        self.stopped_because = ""

        top = tk.Frame(self, background=theme.BG)
        top.pack(fill="x")
        self.state_label = label(top, font=theme.BIG_FONT)
        self.state_label.grid(row=0, column=0, sticky="w")
        self.start_button = ttk.Button(top, text="Start", style="Accent.TButton",
                                       command=self.start)
        line = tk.Frame(top, background=theme.BG)
        line.grid(row=1, column=0, sticky="w", pady=(px(2), 0))
        self.detail_label = label(line, color=theme.MUTED)
        self.detail_label.pack(side="left")
        self.fix_link = Link(line, "", self._fix)
        self._fix_page = ""
        top.columnconfigure(0, weight=1)

        facts = tk.Frame(self, background=theme.BG)
        facts.pack(fill="x", pady=(px(20), px(22)))
        self.aircraft_label, self.radio_label = (
            self._fact(facts, title) for title in ("Aircraft", "Tuning"))

        self.board_frame = tk.Frame(self, background=theme.BG)
        self.board_frame.pack(fill="x")

        self.follow = tk.BooleanVar(value=False)
        bar = tk.Frame(self, background=theme.BG)
        bar.pack(fill="x", pady=(px(10), px(6)))
        self.follow_box = ttk.Checkbutton(bar, text="Follow output", variable=self.follow,
                                          command=self._follow_changed)
        self.follow_box.pack(side="left")
        self.log_view = LogView(self, app.log)
        self.log_links = (Link(bar, "Clear", self.log_view.clear),
                          Link(bar, "Copy", self.log_view.copy))

    @staticmethod
    def _fact(parent: tk.Misc, title: str) -> tk.Label:
        holder = tk.Frame(parent, background=theme.BG)
        holder.pack(side="left", padx=(0, px(48)))
        label(holder, title, font=theme.SMALL_FONT, color=theme.MUTED).pack(anchor="w")
        value = label(holder, "–")
        value.pack(anchor="w", pady=(px(2), 0))
        return value

    def _follow_changed(self) -> None:
        if self.follow.get():
            self.log_view.pack(fill="both", expand=True)
            for link in self.log_links:
                link.pack(side="right", padx=(px(16), 0))
        else:
            for widget in (self.log_view, *self.log_links):
                widget.pack_forget()

    # -- the board -----------------------------------------------------------

    def refresh(self) -> None:
        document = self.app.document
        try:
            self._vocabulary = frozenset(ocr.parse_labels(configio.read_text(
                configio.labels_path(document, self.app.config_path))))
        except configio.ConfigIoError:
            self._vocabulary = frozenset()
        wanted = {display.key: max(1, int(display.geometry.cells))
                  for display in self.app.config.active_displays}
        if {key: board.cells for key, board in self.boards.items()} != wanted:
            for child in self.board_frame.winfo_children():
                child.destroy()
            self.boards = {}
            for key, cells in wanted.items():
                label(self.board_frame, key.upper(), font=theme.SMALL_FONT, color=theme.MUTED).pack(
                    anchor="w", pady=(0, px(4)))
                board = self.boards[key] = KeyStrip(self.board_frame, cells)
                board.pack(fill="x", pady=(0, px(14)))
        self._paint_boards()
        self._show()

    def _paint_boards(self) -> None:
        for key, board in self.boards.items():
            row = self._rows.get(key)
            if row is None:
                board.set_idle()
            else:
                board.show(row.labels, row.backgrounds)

    # -- lifecycle -----------------------------------------------------------

    def start(self) -> None:
        problem = self.app.config_problem()
        if problem:
            # The daemon would refuse it anyway. Started from the tray or at
            # login the window is hidden, and has to come back to say so.
            self.stopped_because = problem
            self.app.show_window()
            self.app.show_page(self.key)
            self._show()
            return
        self.stopped_because = ""
        if self.app.start_daemon({}, self.on_event):
            self._set_running(True)

    def _set_running(self, running: bool) -> None:
        """The daemon started or stopped: everything it said is forgotten.

        Only on a real change, because start() sets this and the Started event
        that follows sets it again, and forgetting twice would throw away what
        was said in between.
        """
        if running != self._running or running != self.status.running:
            self._rows = {}
            self._said = []
            if running:
                self.status.start()
            else:
                self.status.stop()
        self._running = running
        self._changed()

    def on_event(self, event: Event) -> None:
        log = self.app.log
        if isinstance(event, Started):
            log.append(commands.quote_command(event.command), "command")
            self._set_running(True)
        elif isinstance(event, Failed):
            log.append(event.message, "error")
            self._ended(event.message)
        elif isinstance(event, Finished):
            worked = event.returncode in (0, 130)
            log.append(f"-- stopped, exit code {event.returncode} --",
                       "plain" if worked else "error")
            self._ended("" if worked else failure_reason(self._said)
                        or f"it ended with exit code {event.returncode}")
        elif isinstance(event, Line):
            self._line(event.text)

    def _ended(self, reason: str) -> None:
        self.stopped_because = reason
        self._set_running(False)
        self.app.monitoring_ended(reason)
        self.app.daemon_finished()

    def _line(self, text: str) -> None:
        level = classify(text)
        self.app.log.append(text, level)
        if level == "error":
            self._said.append(text)
        if not self._running:
            return
        row = parse_row(text)
        if row is not None:
            self._rows[row.display] = row
            if self.on_screen and row.display in self.boards:
                self.boards[row.display].show(row.labels, row.backgrounds)
            changed = self.status.saw_frames(row.display, tuple(row.labels))
        else:
            changed = self.status.feed(text)
            if changed and self.status.waiting_for_xplane:
                # The sim has gone; its last labels would read as live.
                self._rows = {}
        if changed:
            self._changed()

    # -- what it says --------------------------------------------------------

    def _changed(self) -> None:
        current = self.status
        self.app.monitoring_changed(
            current.running, detail=current.state_line() if current.running else "",
            waiting=current.level == status.WAITING,
            aircraft=current.aircraft_short(), radios=current.radio_short())
        self.app.notify_daemon_status()

    def status_changed(self) -> None:
        self._paint_boards()
        self._show()

    def facts(self) -> wizard.Facts:
        current = self.status
        titles = {display.key: str(display.window_title or display.key.upper())
                  for display in self.app.config.active_displays}
        return wizard.Facts(
            running=current.running, offline=self.app.daemon_offline, xplane=current.xplane,
            windows=dict(current.windows), titles=titles, rows=dict(current.rows),
            vocabulary=self._vocabulary)

    def _show(self) -> None:
        current = self.status
        self.state_label.configure(text=current.state_line(),
                                   foreground=self.LEVEL_COLORS[current.level])
        if current.running:
            self.start_button.grid_remove()
        else:
            self.start_button.grid(row=0, column=1, rowspan=2, sticky="e")
        detail, page, link = self._detail()
        self.detail_label.configure(text=detail, foreground=theme.WARN if link else theme.MUTED)
        self._fix_page = page
        if link:
            self.fix_link.configure(text=link)
            self.fix_link.pack(side="left", padx=(px(12), 0))
        else:
            self.fix_link.pack_forget()
        self.aircraft_label.configure(
            text=current.aircraft_text(self.app.profile_names()) or "–")
        self.radio_label.configure(text=current.radio_text() or "–")

    def _detail(self) -> tuple[str, str, str]:
        """The line under the state, and the page and words of a link that
        puts right what it says."""
        current = self.status
        if not current.running:
            problem = self.app.config_problem()
            if problem:
                return f"The settings file will not load: {problem}", "file", "Open file"
            return self.stopped_because, "", ""
        if self.app.daemon_offline:
            return self.app.image_source.get().strip(), "", ""
        found = wizard.problem(self.facts())
        if found is not None:
            return (found.detail, *wizard.FIX[found.key])
        if current.waiting_for_xplane:
            return "Starts by itself once X-Plane is running", "", ""
        reading = [key.upper() for key in self.app.display_keys()
                   if current.windows.get(key) == CAPTURING]
        if not reading:
            return "", "", ""
        return f"Reading the {listed(reading)}", "", ""

    def _fix(self) -> None:
        if self._fix_page == "file":
            self.app.open_config()
        elif self._fix_page:
            self.app.show_page(self._fix_page)


# ---------------------------------------------------------------------------
# Strip position
# ---------------------------------------------------------------------------


def same_strip(one: StripGeometry, other: StripGeometry) -> bool:
    """Whether two geometries put the strip in the same place.

    Not ``==``: the editor's numbers go through ``geometry.clamp``, so a
    position read back from the file can differ in the last decimal places.
    """
    return all(abs(float(getattr(one, key)) - float(getattr(other, key))) < 1e-5
               for key in configio.GEOMETRY_FIELDS)


class StripPage(Page):
    """Show the reader where the softkeys are, by drawing a box on a picture.

    The close-ups are the two ends of the strip, magnified, which between them
    show all four of its edges at a size where one pixel can be judged.
    """

    key, title, icon = "strip", "Strip position", ""

    def __init__(self, app) -> None:
        super().__init__(app)
        self._geometry = self._saved = StripGeometry()
        #: The display being edited, and the unsaved positions of the others.
        self._editing = ""
        self._drafts: dict[str, StripGeometry] = {}
        self._frame = None
        self._ocr = None
        self._clip_timer: str | None = None
        #: Whether a picture has been asked for since the page was opened.
        self._asked = False
        #: The followers' own positions, for switching "same position" back off.
        self._own: dict[str, StripGeometry] = {}
        #: The second display has the first one's position. Remembered in the
        #: window's preferences: the file holds explicit numbers for each.
        self.follow = tk.BooleanVar(value=True)

        bar = tk.Frame(self, background=theme.BG)
        bar.pack(fill="x", pady=(0, px(10)))
        self.display = Segmented(bar, [("pfd", "PFD"), ("mfd", "MFD")], self._display_chosen)
        self.display.pack(side="left")
        self.follow_box = switch(bar, "", self.follow, self._follow_changed)
        Link(bar, "New picture", self.take_picture).pack(side="right")
        self.reset_link = Link(bar, "Reset", self.reset)

        # Along the bottom first, so that a short window takes its height from
        # the picture.
        self.bottom = tk.Frame(self, background=theme.BG, height=px(38))
        self.bottom.pack(side="bottom", fill="x", pady=(px(8), 0))
        self.bottom.pack_propagate(False)
        self.save_button = ttk.Button(self.bottom, text="Save", style="Accent.TButton",
                                      command=self.save)
        self.undo_button = ttk.Button(self.bottom, text="Undo", command=self.undo)
        self.note = label(self.bottom, color=theme.MUTED)
        self.note.pack(side="left")

        ends = tk.Frame(self, background=theme.BG)
        ends.pack(side="bottom", fill="x", pady=(px(8), 0))
        options = {"on_change": self.set_geometry, "on_grab": self._grabbed}
        self.picture = GeometryCanvas(self, height=120, **options)
        self.left_end = GeometryCanvas(ends, view="left", height=124, **options)
        self.right_end = GeometryCanvas(ends, view="right", height=124, **options)
        self.left_end.pack(side="left", fill="both", expand=True, padx=(0, px(4)))
        self.right_end.pack(side="left", fill="both", expand=True, padx=(px(4), 0))
        self.picture.pack(fill="both", expand=True)
        self.canvases = (self.picture, self.left_end, self.right_end)
        for view in self.canvases:
            for key, x, y in (("Left", -1, 0), ("Right", 1, 0), ("Up", 0, -1), ("Down", 0, 1)):
                view.canvas.bind(f"<{key}>", lambda _e, x=x, y=y: self.nudge(x, y))
                view.canvas.bind(f"<Shift-{key}>", lambda _e, x=x, y=y: self.nudge(5 * x, 5 * y))

    # -- which display -------------------------------------------------------

    def source(self) -> str:
        """The display the others take their position from: the first one."""
        return self.keys()[0]

    def keys(self) -> list[str]:
        """The displays in use; with none in use, all there are."""
        return self.app.display_keys() or self.app.all_display_keys()

    def followers(self) -> list[str]:
        return self.keys()[1:]

    def targets(self) -> list[str]:
        """The displays a save writes to."""
        if self.follow.get():
            return [self.source(), *self.followers()]
        return [self.display.value]

    def _display_chosen(self, _key: str) -> None:
        if self._subject() != self._editing:
            self._load()
        self._show_picture()

    def _follow_changed(self) -> None:
        following = bool(self.follow.get())
        self.app.prefs["follow_first_display"] = following
        self.app.save_prefs()
        document = self.app.document
        if following:
            self._own = {key: configio.geometry_of(document, key) for key in self.followers()}
            wanted = dict.fromkeys(self.followers(), configio.geometry_of(document, self.source()))
        else:
            wanted = {key: own for key, own in self._own.items() if key in self.followers()}
        changes = {}
        for key, where in wanted.items():
            if not same_strip(where, configio.geometry_of(document, key)):
                changes.update(configio.geometry_changes(key, where))
        if following:
            # One position from here on: a draft on screen becomes a draft of it,
            # and one for a follower is what the switch replaces.
            self._drafts = {key: draft for key, draft in self._drafts.items()
                            if key == self.source()}
            if self.unsaved():
                self._editing = self.source()
        if changes:
            self.app.save_settings(changes)
        if self.unsaved() and self._editing == self._subject():
            self._saved = self._position_in_file()
        else:
            self._load()
        self._show_state()

    # -- the position --------------------------------------------------------

    def refresh(self) -> None:
        keys = self.keys()
        self.display.set_choices([(key, key.upper()) for key in keys])
        self._drafts = {key: draft for key, draft in self._drafts.items() if key in keys}
        followers = self.followers()
        if followers:
            self.follow_box.configure(
                text=f"Same position on {listed([key.upper() for key in followers])}")
            self.follow_box.pack(side="left", padx=(px(16), 0))
        else:
            self.follow_box.pack_forget()
        stored = self.app.prefs.get("follow_first_display")
        # Nobody has said: they follow only if they already match, so a second
        # display placed on its own is not overwritten.
        self.follow.set(stored if isinstance(stored, bool) else all(
            configio.same_geometry(self.app.document, self.source(), key) for key in followers))
        # The user's own blank thresholds decide which keys count as empty.
        self._ocr = self.app.config.ocr
        if self.unsaved() and self._editing == self._subject():
            self._saved = self._position_in_file()
        else:
            self._load()
        self._show_picture()

    def _subject(self) -> str:
        """The display whose position is on screen."""
        return self.source() if self.follow.get() else self.display.value

    def _position_in_file(self) -> StripGeometry:
        return geometry.clamp(configio.geometry_of(self.app.document, self._subject()))

    def _load(self) -> None:
        """Show the chosen display's position: as drawn, if it has a draft, and
        keep the one drawn for the display this was showing."""
        if self.unsaved() and self._editing in self.keys():
            self._drafts[self._editing] = self._geometry
        self._editing = self._subject()
        self._saved = self._position_in_file()
        self.set_geometry(self._drafts.pop(self._editing, self._saved))

    def unsaved_work(self) -> str:
        return "the strip position" if self.unsaved() or self._drafts else ""

    def unsaved(self) -> bool:
        return not same_strip(self._geometry, self._saved)

    @property
    def position(self) -> StripGeometry:
        return self._geometry

    def set_geometry(self, value: StripGeometry) -> None:
        """The one place the position being edited changes, whatever moved it."""
        self._geometry = geometry.clamp(value)
        for view in self.canvases:
            view.set_geometry(self._geometry)
        self._show_state()
        # Looking at twelve crops costs about five milliseconds, more than a
        # drag can spare: wait for the hand to stop.
        if self._clip_timer is not None:
            self.after_cancel(self._clip_timer)
        self._clip_timer = self.after(250, self.check_clipping)

    def check_clipping(self) -> list[checks.CellClip]:
        self._clip_timer = None
        clips = checks.check_cells(self._frame, self._geometry, self._ocr)
        for view in self.canvases:
            view.set_warnings(clip.cell for clip in clips)
        if clips:
            self.note.configure(text=checks.describe(clips), foreground=theme.WARN)
        else:
            self.note.configure(
                text="Drag the box or its edges; arrow keys move what you last took hold of."
                if self._frame is not None else "", foreground=theme.MUTED)
        return clips

    def _show_state(self) -> None:
        if self.unsaved():
            self.save_button.pack(side="right")
            self.undo_button.pack(side="right", padx=(0, px(8)))
        else:
            self.save_button.pack_forget()
            self.undo_button.pack_forget()
        if same_strip(self._geometry, StripGeometry()):
            self.reset_link.pack_forget()
        else:
            self.reset_link.pack(side="right", padx=(0, px(20)))

    def _grabbed(self, handle: str) -> None:
        for view in self.canvases:
            view.set_grabbed(handle)

    def nudge(self, x: int, y: int) -> None:
        """An arrow key: move the box, or the edge last taken hold of."""
        size = self.picture.frame_size
        if not size[0]:
            return
        handle, moved = self.picture.grabbed, self._geometry
        if handle == WHOLE:
            moved = geometry.move(moved, x, y, *size)
        else:
            for edge, pixels in zip(geometry.HANDLES[handle], (x, y)):
                if edge and pixels:
                    moved = geometry.nudge_edge(moved, edge, pixels, *size)
        self.set_geometry(moved)

    def reset(self) -> None:
        """The built-in position, in the editor; Save uses it."""
        self.set_geometry(StripGeometry())

    def undo(self) -> None:
        self.set_geometry(self._saved)

    def save(self) -> None:
        changes = {}
        for target in self.targets():
            changes.update(configio.geometry_changes(target, self._geometry))
        before, self._saved = self._saved, self._geometry
        if not self.app.save_settings(changes, "Strip position saved."):
            self._saved = before
        self._show_state()

    # -- the picture ---------------------------------------------------------

    def entered(self) -> None:
        self._asked = False
        super().entered()
        self.picture.canvas.focus_set()

    def status_changed(self) -> None:
        live = self.app.displays_live()
        self.picture.set_placeholder(
            "Taking a picture…" if live else "The displays appear here once they are "
            "popped out in X-Plane.")
        if live and not self._asked:
            self.take_picture()

    def take_picture(self) -> None:
        self._asked = True
        self.app.pictures.take(lambda worked: worked and self._show_picture())

    def _show_picture(self) -> None:
        display = self.display.value
        image = self.app.pictures.image(display)
        for view in self.canvases:
            view.set_image(image)
        self._frame = self.app.pictures.frame(display) if image is not None else None
        self.check_clipping()


# ---------------------------------------------------------------------------
# Stream Deck
# ---------------------------------------------------------------------------

#: The X-Plane command each display's softkey N answers to.
SOFTKEY_COMMANDS = {"pfd": "sim/GPS/g1000n1_softkey{}", "mfd": "sim/GPS/g1000n3_softkey{}"}


class StreamDeckPage(Page):
    """The addresses to paste into a PilotsDeck button; a click copies one."""

    key, title, icon = "streamdeck", "Stream Deck", ""

    def __init__(self, app) -> None:
        super().__init__(app)
        top = tk.Frame(self, background=theme.BG)
        top.pack(fill="x", pady=(0, px(16)))
        label(top, "Softkey").pack(side="left", padx=(0, px(12)))
        self.number = Segmented(top, [(str(n), str(n)) for n in range(1, 13)],
                                lambda _n: self.refresh())
        self.number.pack(side="left")
        label(top, "Click an address to copy it", color=theme.MUTED).pack(
            side="left", padx=(px(20), 0))
        self.table = ScrollFrame(self)
        self.table.pack(fill="both", expand=True)
        #: what -> (address label, hint label)
        self._rows: dict[str, tuple[tk.Label, tk.Label]] = {}
        self._hints: dict[str, str] = {}
        self._shape: list[tuple[str, list[str]]] = []
        self._copied: str | None = None

    def addresses(self) -> list[tuple[str, list[tuple[str, str, str]]]]:
        """(group, [(what, address, what it holds)]), for the chosen softkey."""
        config = self.app.config
        number = int(self.number.value)
        groups = []
        for display in config.active_displays:
            names, colours = display.dataref_names(), display.background_dataref_names()
            if number > len(names):
                continue
            rows = [
                # :sN is how PilotsDeck reads text, N bytes of it.
                ("Label", f"{names[number - 1]}:s{config.publish.field_width}", "text to show"),
                ("Colour", colours[number - 1], "0 black, 1 white, 2 yellow, 3 red"),
            ]
            command = SOFTKEY_COMMANDS.get(display.key)
            if command:
                rows.append(("Press", command.format(number), "command to send"))
            groups.append((display.key.upper(), rows))
        groups.append(("Tuning", [
            ("COM row", "glasslinkxp/radio/com", "1 or 2; 0 if not clear"),
            ("NAV row", "glasslinkxp/radio/nav", "1 or 2; 0 if not clear"),
        ]))
        return groups

    def refresh(self) -> None:
        groups = self.addresses()
        shape = [(title, [what for what, _a, _h in rows]) for title, rows in groups]
        if shape != self._shape:
            self._build(groups)
            self._shape = shape
        for title, rows in groups:
            for what, address, hint in rows:
                key = f"{title} {what}"
                self._rows[key][0].configure(text=address)
                self._rows[key][1].configure(text=hint, foreground=theme.MUTED)
                self._hints[key] = hint

    def _build(self, groups) -> None:
        for child in self.table.body.winfo_children():
            child.destroy()
        self._rows = {}
        for title, rows in groups:
            frame = panel(self.table.body, title)
            frame.configure(padx=px(6), pady=px(6))
            for what, _address, _hint in rows:
                row = tk.Frame(frame, background=theme.PANEL, cursor="hand2")
                row.pack(fill="x")
                name = tk.Label(row, text=what, width=10, anchor="w")
                address = tk.Label(row, text="", font=theme.LOG_FONT, width=36, anchor="w")
                hint = tk.Label(row, text="")
                parts = (row, name, address, hint)
                for label in parts[1:]:
                    label.configure(background=theme.PANEL, pady=px(5))
                    label.pack(side="left", padx=(px(12), 0))
                key = f"{title} {what}"
                self._rows[key] = (address, hint)
                for part in parts:
                    part.bind("<Button-1>", lambda _e, k=key: self.copy(k))
                    part.bind("<Enter>", lambda _e, p=parts: self._paint(p, theme.SELECTED))
                    part.bind("<Leave>", lambda _e, p=parts: self._paint(p, theme.PANEL))

    @staticmethod
    def _paint(parts, background: str) -> None:
        for part in parts:
            part.configure(background=background)

    def copy(self, key: str) -> None:
        address, hint = self._rows[key]
        self.clipboard_clear()
        self.clipboard_append(address.cget("text"))
        hint.configure(text="Copied", foreground=theme.OK)
        self.after(1500, lambda: hint.winfo_exists() and hint.configure(
            text=self._hints[key], foreground=theme.MUTED))


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

#: The pop-out sizes offered, by width. The panel is 4:3 and so is each.
POPOUT_WIDTHS = (800, 1024, 1280, 1440, 1600, 1920)
NOT_USED = "Not used"


def size_text(size) -> str:
    return f"{size[0]} × {size[1]}"


class SettingsPage(Page):
    """The settings a pilot has a reason to change. Each applies when it is
    changed; the rest are in config.toml, under Advanced."""

    key, title, icon = "settings", "Settings", ""

    def __init__(self, app) -> None:
        super().__init__(app)
        scroll = ScrollFrame(self)
        scroll.pack(fill="both", expand=True)
        body = scroll.body
        #: Where a setting is in the file -> the control that changes it.
        self.controls: dict[configio.Key, tk.Widget] = {}

        running = panel(body, "Running")
        self.publish_box = switch(running, "Send labels to X-Plane", app.publish,
                                  self.flag_changed, on_panel=True)
        self.publish_box.pack(anchor="w", pady=px(3))
        #: Not a preference: read back from the registry every time
        #: (``autostart.py``), which this only mirrors.
        self.autostart = tk.BooleanVar(value=False)
        row = tk.Frame(running, background=theme.PANEL)
        row.pack(anchor="w", pady=px(3))
        self.autostart_box = switch(row, "Start with Windows", self.autostart,
                                    self._autostart_toggled, on_panel=True)
        self.autostart_box.pack(side="left")
        self.autostart_note = label(row, "Set up for another copy of GlassLinkXP",
                                        color=theme.MUTED)
        self.autostart_fix = Link(row, "Use this one", self._autostart_fix,
                                  background=theme.PANEL)
        self.close_to_tray_box = switch(running, "Keep running in the tray when closed",
                                        app.close_to_tray, app.save_prefs, on_panel=True)
        self.close_to_tray_box.pack(anchor="w", pady=px(3))
        if app.tray is None:
            self.close_to_tray_box.state(["disabled"])

        self.windows = panel(body, "Pop-out windows")
        self.manage = tk.BooleanVar(value=True)
        manage = switch(self.windows, "Open and size them automatically", self.manage,
                        self._manage_changed, on_panel=True)
        manage.grid(row=0, column=0, columnspan=2, sticky="w", pady=px(3))
        self.controls[("window_management", "enabled")] = manage
        self.size_box = ttk.Combobox(self.windows, state="readonly", width=24, font=theme.BODY_FONT)
        self.size_box.bind("<<ComboboxSelected>>", lambda _e: self._size_changed())
        self._place(self.windows, 1, "Size", self.size_box)
        self.controls[("window_management", "size")] = self.size_box
        #: display -> the box naming its window.
        self.window_boxes: dict[str, ttk.Combobox] = {}

        address = panel(body, "X-Plane connection")
        self.address = Field(address, 34, lambda text: self._save(
            ("publish", "base_url"), text or schema_default("publish", "base_url")))
        self._place(address, 0, "Address", self.address)
        self.controls[("publish", "base_url")] = self.address

        self.advanced_link = Link(body, "", self.toggle_advanced, color=theme.MUTED)
        self.advanced_link.pack(anchor="w", pady=(0, px(10)))
        self.advanced = tk.Frame(body, background=theme.BG)
        self._advanced_open = True
        box = panel(self.advanced)
        self.rate = Field(box, 8, self._rate_changed)
        self._place(box, 0, "Readings a second", self.rate)
        self.controls[("app", "loop_hz")] = self.rate
        frames, file = (tk.Frame(box, background=theme.PANEL) for _ in range(2))
        self.image = Field(frames, 34, self._image_changed)
        self.file_label = label(file, color=theme.MUTED)
        for held, words, command in ((self.image, "Choose folder", self._choose_frames),
                                     (self.file_label, "Open file", app.open_config)):
            held.pack(side="left")
            Link(held.master, words, command, background=theme.PANEL).pack(
                side="left", padx=(px(16), 0))
        self._place(box, 1, "Read saved frames", frames)
        self._place(box, 2, "Settings file", file)
        switch(box, "Detailed output", app.verbose, self.flag_changed, on_panel=True).grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(px(8), px(3)))
        self.toggle_advanced()

    @staticmethod
    def _place(parent: tk.Misc, row: int, text: str, control: tk.Widget) -> None:
        label(parent, text).grid(row=row, column=0, sticky="w", padx=(0, px(24)))
        control.grid(row=row, column=1, sticky="w", pady=px(5))
        parent.columnconfigure(0, minsize=px(150))

    def toggle_advanced(self) -> None:
        self._advanced_open = not self._advanced_open
        self.advanced_link.configure(text=f"{'▾' if self._advanced_open else '▸'}  Advanced")
        if self._advanced_open:
            self.advanced.pack(fill="x")
        else:
            self.advanced.pack_forget()

    def _save(self, path: configio.Key, value) -> bool:
        saved = self.app.save_settings({path: value})
        if not saved:
            self.refresh()
        return saved

    # -- showing -------------------------------------------------------------

    def refresh(self) -> None:
        config = self.app.config
        self.manage.set(bool(config.window_management.enabled))
        sizes = [(width, width * 3 // 4) for width in POPOUT_WIDTHS]
        current = config.window_management.size
        if current not in sizes:
            sizes = sorted([*sizes, current])
        usual = schema_default("window_management", "size")
        self._sizes = {size_text(size) + (" (recommended)" if size == usual else ""): size
                       for size in sizes}
        self.size_box.configure(values=list(self._sizes),
                                state="readonly" if self.manage.get() else "disabled")
        self.size_box.set(next(text for text, size in self._sizes.items() if size == current))
        self._show_windows()
        self.address.show(str(config.publish.base_url))
        self.rate.show(f"{float(config.loop_hz):g}")
        self.image.show(self.app.image_source.get())
        self.file_label.configure(text=str(self.app.config_path or ""))
        self._show_autostart()

    def _show_windows(self) -> None:
        keys = self.app.all_display_keys()
        for key in [key for key in self.window_boxes if key not in keys]:
            for widget in self.windows.grid_slaves(
                    row=self.window_boxes.pop(key).grid_info()["row"]):
                widget.destroy()
            del self.controls[("display", key, "window_title")]
        for row, key in enumerate(keys, start=2):
            if key not in self.window_boxes:
                box = ttk.Combobox(self.windows, width=24, font=theme.BODY_FONT)
                box.configure(postcommand=lambda b=box: b.configure(values=self.open_windows()))
                for event in ("<<ComboboxSelected>>", "<Return>", "<FocusOut>"):
                    box.bind(event, lambda _e, k=key: self._window_changed(k))
                self._place(self.windows, row, f"{key.upper()} window", box)
                self.window_boxes[key] = box
                self.controls[("display", key, "window_title")] = box
            self.window_boxes[key].set(self._window_shown(key))

    def _window_shown(self, key: str) -> str:
        display = self.app.config.display(key)
        return str(display.window_title or "") if display.enabled else NOT_USED

    @staticmethod
    def open_windows() -> list[str]:
        """The titles of X-Plane's open windows, and the way to have none.

        Read in this process, not by a child: asking Windows for its list
        touches no pixels, and ``list-windows`` would arrange the pop-outs.
        """
        try:
            titles = sorted({window.title for window in capture.list_windows()
                             if window.class_name == capture.XPLANE_WINDOW_CLASS})
        except (capture.CaptureError, OSError):
            titles = []
        return [*titles, NOT_USED]

    # -- changing ------------------------------------------------------------

    def _manage_changed(self) -> None:
        self._save(("window_management", "enabled"), bool(self.manage.get()))

    def _size_changed(self) -> None:
        self._save(("window_management", "size"), list(self._sizes[self.size_box.get()]))
        self.size_box.selection_clear()

    def _window_changed(self, key: str) -> None:
        box = self.window_boxes[key]
        text = box.get().strip()
        if not text:
            box.set(self._window_shown(key))
        elif text != self._window_shown(key):
            changes = {("display", key, "enabled"): text != NOT_USED}
            if text != NOT_USED:
                changes[("display", key, "window_title")] = text
            if not self.app.save_settings(changes):
                self.refresh()
        box.selection_clear()

    def _rate_changed(self, text: str) -> None:
        try:
            rate = float(text)
        except ValueError:
            self.app.set_status("Readings a second is a number, such as 28.", "error")
            self.refresh()
            return
        self._save(("app", "loop_hz"), rate)

    def _image_changed(self, text: str) -> None:
        self.app.image_source.set(text)
        self.flag_changed()

    def _choose_frames(self) -> None:
        path = filedialog.askdirectory(parent=self.app.root, title="Pictures to read instead",
                                       initialdir=str(self.app.project_root))
        if path:
            self.image.put(path)
            self._image_changed(path)

    def flag_changed(self) -> None:
        """Something on the daemon's command line changed: start it again."""
        self.app.save_prefs()
        if self.app.daemon.is_running:
            self.app.restart_daemon()

    # -- start with Windows --------------------------------------------------

    def autostart_command(self) -> str:
        """What would be registered for this install and this config file."""
        return autostart.build_command(autostart.windowless_interpreter(),
                                       self.app.config_argument())

    def _show_autostart(self) -> None:
        current = autostart.status(self.app.registry, self.autostart_command())
        self.autostart.set(current.enabled)
        self.autostart_box.state(
            ["disabled" if current.state == autostart.UNAVAILABLE else "!disabled"])
        for widget, gap in ((self.autostart_note, 20), (self.autostart_fix, 12)):
            if current.state == autostart.STALE:
                widget.pack(side="left", padx=(px(gap), 0))
            else:
                widget.pack_forget()

    def _autostart_toggled(self) -> None:
        registry = self.app.registry
        try:
            if registry is not None and self.autostart.get():
                autostart.enable(registry, self.autostart_command())
            elif registry is not None:
                autostart.disable(registry)
        except OSError as exc:
            self.app.set_status(f"Could not change what starts with Windows: {exc}", "error")
        self._show_autostart()

    def _autostart_fix(self) -> None:
        self.autostart.set(True)
        self._autostart_toggled()


def schema_default(section: str, key: str):
    return schema.default_value(section, schema.setting(section, key))


#: The menu, in order.
PAGES: tuple[type[Page], ...] = (
    MonitorPage, AircraftPage, StripPage, StreamDeckPage, SettingsPage)
