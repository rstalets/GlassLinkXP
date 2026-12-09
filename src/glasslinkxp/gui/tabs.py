"""The tabs.

Each tab is a thin wrapper over one CLI subcommand: it collects the arguments,
asks the app to run it, and makes something of the output. Tabs are grouped
into the menu's sections (``SECTIONS``); each names its own, and
``TAB_CLASSES`` is the order they are added in -- which is also how they are
addressed, through :func:`tab_index`.
"""

from __future__ import annotations

import copy
import os
import shutil
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import font as tkfont
from tkinter import messagebox, ttk
from typing import Any

from dataclasses import replace

from ..color import BACKGROUND_NAMES, BLACK
from ..config import RadioRegion, StripGeometry, region_argument
from ..profiles import ProfileError
from .. import ocr
from . import (autostart, checks, commands, configio, geometry, profileio, schema, status,
               theme, wizard)
from .logparse import (
    CAPTURING,
    classify,
    parse_calibration,
    parse_colors,
    parse_profile_line,
    parse_radio_dump,
    parse_row,
    parse_screen_block,
    parse_tuning_result,
    parse_window,
)
from .runner import Event, Failed, Finished, Line, Started
from .widgets import (
    CELL_COLORS,
    HELP_COLOR,
    RADIO_COLORS,
    WARN_COLOR,
    GeometryCanvas,
    HintEntry,
    ImageView,
    LabelBoard,
    OutputPane,
    RegionCanvas,
    ScrollableFrame,
    Section,
    help_label,
    section_heading,
)

PAD = 8


def open_folder(path: Path) -> str:
    """Show a folder in the platform's file manager. Returns "" or an error."""
    try:
        if sys.platform == "win32":
            os.startfile(str(path))  # type: ignore[attr-defined]  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])  # noqa: S603,S607
        else:
            subprocess.Popen(["xdg-open", str(path)])  # noqa: S603,S607
    except OSError as exc:
        return str(exc)
    return ""


#: The menu, in order. Each tab names its section; a section with more than
#: one tab shows a switcher under its title.
SECTIONS = (
    Section("monitor", "Monitor", "⌂"),
    Section("aircraft", "Aircraft", "✈"),
    Section("setup", "Setup", "✓"),
    Section("strip", "Strip position", "▤"),
    Section("diagnostics", "Diagnostics", "∿"),
    Section("settings", "Settings", "⚙"),
)


class Tab(ttk.Frame):
    """Base class: holds the app reference, the menu section and a title."""

    tab_title = "?"
    #: The key of the ``SECTIONS`` entry this tab sits under.
    section = ""

    def __init__(self, app) -> None:
        super().__init__(app.pages)
        self.app = app

    def refresh(self) -> None:
        """Called when the configuration document changes."""

    def show_output_folder(self, spec: commands.CommandSpec, values: dict[str, Any],
                           nothing_yet: str) -> None:
        """Open the folder ``spec`` writes into, in the file manager.

        Which folder that is comes from ``spec.output_option`` rather than
        from each tab knowing which of its own boxes holds it -- the tabs had
        a copy of this each, and the declared option was read nowhere.
        """
        where = commands.output_folder(spec, values)
        folder = Path(where) if where else None
        if folder is None or not folder.is_dir():
            self.app.set_status(nothing_yet, "warning")
            return
        error = open_folder(folder)
        if error:
            self.app.set_status(error, "error")


def card(parent: tk.Misc, **pack) -> ttk.Frame:
    """A raised panel, packed. The pages are built out of these."""
    frame = ttk.Frame(parent, style="Card.TFrame", padding=(16, 12))
    frame.pack(**({"fill": "x", "pady": (0, 10)} | pack))
    return frame


#: The colour each check state is drawn in, and the mark beside it.
CHECK_LOOK = {
    wizard.DONE: (theme.OK, "✔"),
    wizard.WAITING: (theme.ACCENT, "○"),
    wizard.PROBLEM: (theme.WARN, "⚠"),
    wizard.IDLE: (theme.MUTED, "–"),
}

#: The Stream Deck addresses, as (what it is, the address, what it holds).
#: Softkeys are Data datarefs read as strings, hence ``:s16`` -- the field
#: width, see ``publish.field_width``; the radios are Int datarefs, so no
#: suffix.
STREAM_DECK_ADDRESSES = (
    ("PFD softkey 1–12", "glasslinkxp/softkey/pfd/1:s16", "label"),
    ("MFD softkey 1–12", "glasslinkxp/softkey/mfd/1:s16", "label"),
    ("Softkey colour", "glasslinkxp/softkey/pfd/1/bg", "0 black, 1 white, 2 yellow, 3 red"),
    ("COM being tuned", "glasslinkxp/radio/com", "1, 2 or 0"),
    ("NAV being tuned", "glasslinkxp/radio/nav", "1, 2 or 0"),
)


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------


class SetupTab(Tab):
    """Is each link in the chain working? Read live off the running daemon.

    The decisions are in ``wizard.py``; this only draws them. Two checks have
    a page that fixes them (``wizard.FIX_TAB``) and get a button to it; the
    Stream Deck one cannot be seen from here, so it lists the addresses to
    paste instead.
    """

    tab_title = "Checks"
    section = "setup"

    def __init__(self, app) -> None:
        super().__init__(app)
        self._vocabulary: frozenset[str] = frozenset()
        self._rows: dict[str, tuple[ttk.Label, ttk.Label, ttk.Label]] = {}

        checks_card = card(self)
        for row, key in enumerate((wizard.XPLANE, wizard.WINDOWS, wizard.STRIP)):
            mark = ttk.Label(checks_card, text="", width=2, font=theme.HEADING_FONT)
            mark.grid(row=row, column=0, sticky="w", pady=6)
            ttk.Label(checks_card, text=wizard.TITLES[key], width=18,
                      style="Heading.TLabel").grid(row=row, column=1, sticky="w")
            detail = ttk.Label(checks_card, text="", style="Muted.TLabel")
            detail.grid(row=row, column=2, sticky="w", padx=(8, 0))
            fix = wizard.FIX_TAB.get(key)
            if fix:
                ttk.Button(checks_card, text="Change" if key == wizard.WINDOWS else "Adjust",
                           command=lambda name=fix: self.app.select_tab(tab_index(name)),
                           ).grid(row=row, column=3, sticky="e", padx=(8, 0))
            self._rows[key] = (mark, detail, detail)
        checks_card.columnconfigure(2, weight=1)

        deck = card(self)
        heading = ttk.Frame(deck)
        heading.pack(fill="x")
        self.deck_mark = ttk.Label(heading, text="", width=2, font=theme.HEADING_FONT)
        self.deck_mark.pack(side="left")
        ttk.Label(heading, text=wizard.TITLES[wizard.STREAM_DECK],
                  style="Heading.TLabel").pack(side="left")
        ttk.Label(deck, text="PilotsDeck: Dataref (String / Integer) · one address per "
                             "button, numbered 1–12 left to right",
                  style="Muted.TLabel").pack(anchor="w", pady=(4, 8))
        table = ttk.Frame(deck)
        table.pack(fill="x")
        for row, (what, address, holds) in enumerate(STREAM_DECK_ADDRESSES):
            ttk.Label(table, text=what, width=18).grid(row=row, column=0, sticky="w", pady=3)
            ttk.Label(table, text=address, font=theme.KEY_FONT).grid(
                row=row, column=1, sticky="w", padx=(8, 0))
            ttk.Label(table, text=holds, style="Muted.TLabel").grid(
                row=row, column=2, sticky="w", padx=(16, 0))
            ttk.Button(table, text="Copy", command=lambda a=address: self.copy(a)).grid(
                row=row, column=3, sticky="e", padx=(8, 0))
        table.columnconfigure(2, weight=1)

        app.on_daemon_status(self.show)
        app.on_config_changed(self.refresh)

    def refresh(self) -> None:
        path = config_path_setting(self.app, "labels_file")
        try:
            labels = ocr.parse_labels(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            labels = []
        self._vocabulary = frozenset(labels)
        self.show()

    def facts(self) -> wizard.Facts:
        current = self.app.daemon_status
        titles = {}
        for key in self.app.display_keys():
            title = configio.get_in(self.app.document, ("display", key, "window_title"), "")
            titles[key] = str(title or key.upper())
        return wizard.Facts(
            running=current.running, offline=self.app.daemon_offline,
            xplane=current.xplane, windows=dict(current.windows), titles=titles,
            rows=dict(current.rows), vocabulary=self._vocabulary,
            aircraft=current.aircraft_short(),
        )

    def show(self) -> None:
        for check in wizard.checks(self.facts()):
            colour, symbol = CHECK_LOOK[check.state]
            if check.key == wizard.STREAM_DECK:
                self.deck_mark.configure(text=symbol, foreground=colour)
                continue
            mark, detail, _ = self._rows[check.key]
            mark.configure(text=symbol, foreground=colour)
            detail.configure(text=check.detail,
                             foreground=theme.WARN if check.state == wizard.PROBLEM
                             else theme.MUTED)

    def copy(self, address: str) -> None:
        self.clipboard_clear()
        self.clipboard_append(address)
        self.app.set_status(f"Copied {address}")


# ---------------------------------------------------------------------------
# Monitor
# ---------------------------------------------------------------------------


class RunTab(Tab):
    """What the daemon is doing and what it is reading, live.

    There is no Start or Stop: the window starts the daemon when it opens
    and restarts it when the configuration changes (``app.py``). The one
    button here appears only when it is not running -- after it failed, or
    was stopped from the tray -- because that is the only time there is
    anything to press.
    """

    tab_title = "Monitor"
    section = "monitor"

    def __init__(self, app) -> None:
        super().__init__(app)
        self._boards: dict[str, LabelBoard] = {}
        #: The app's, not this tab's: Setup, the Aircraft and NAV/COM pages,
        #: the header and the tray describe the daemon from it too. This tab
        #: feeds it, because this tab owns the daemon's output.
        self.status = app.daemon_status
        self.state_text = tk.StringVar(value="Stopped")
        self.detail_text = tk.StringVar(value="")
        self.aircraft_text = tk.StringVar(value="-")
        self.radio_text = tk.StringVar(value="-")
        #: What this tab believes the daemon is doing. Kept rather than asking
        #: the process, because output is drained a poll behind the process
        #: itself: between the child exiting and Finished arriving, the last
        #: few lines are still being read, and they should not repaint a board
        #: the tab is about to clear.
        self._running = False

        state = card(self)
        self.state_label = ttk.Label(state, textvariable=self.state_text, style="Big.TLabel")
        self.state_label.grid(row=0, column=0, sticky="w")
        ttk.Label(state, textvariable=self.detail_text, style="Muted.TLabel").grid(
            row=1, column=0, sticky="w", pady=(2, 0))
        self.start_button = ttk.Button(state, text="Start", style="Accent.TButton",
                                       command=self.start)
        state.columnconfigure(0, weight=1)

        facts = card(self)
        for column, (title, variable) in enumerate((
                ("Aircraft", self.aircraft_text), ("Radios being tuned", self.radio_text))):
            ttk.Label(facts, text=title, style="Small.TLabel").grid(
                row=0, column=column, sticky="w", padx=(0, 32))
            ttk.Label(facts, textvariable=variable).grid(
                row=1, column=column, sticky="w", padx=(0, 32), pady=(2, 0))

        self.boards = ttk.Frame(self)
        self.boards.pack(fill="x")

        ttk.Label(self, text="Activity", style="Small.TLabel").pack(anchor="w", pady=(6, 4))
        self.output = OutputPane(self, height=6)
        self.output.pack(fill="both", expand=True)

        app.on_config_changed(self.refresh)
        self._show_status()

    # -- boards --------------------------------------------------------------

    def refresh(self) -> None:
        def cell_count(key: str) -> int:
            cells = configio.get_in(self.app.document, ("display", key, "geometry", "cells"), 12)
            return cells if isinstance(cells, int) and cells > 0 else 12

        # Rebuilt on the cell count as well as the names: a strip configured
        # for a different number of keys needs a different number of boxes,
        # and comparing only the names would leave the old ones on screen.
        wanted = [(key, cell_count(key)) for key in self.app.display_keys()]
        if [(k, b.cells) for k, b in self._boards.items()] == wanted:
            return
        for board in self._boards.values():
            board.destroy()
        self._boards = {}
        for key, cells in wanted:
            board = LabelBoard(self.boards, key, cells)
            board.pack(fill="x", pady=(0, 10))
            board.set_idle("--")
            self._boards[key] = board

    # -- lifecycle -----------------------------------------------------------

    def start(self) -> None:
        problem = self.app.validate_document()
        if problem:
            # The daemon would refuse this config on startup anyway; saying so
            # here means the reason is on screen next to the settings that
            # caused it, rather than in a log the user has to go and find.
            # Started from the tray or at login, that screen is hidden: bring
            # it back first, or the dialog has nothing to sit on.
            self.app.show_window()
            messagebox.showerror(
                "GlassLinkXP",
                f"The configuration will not load:\n\n{problem}\n\n"
                "Fix it under Settings › All settings.",
                parent=self.app.root,
            )
            return
        for board in self._boards.values():
            board.set_idle("...")
        if self.app.start_daemon({}, self.on_event):
            self._set_running(True)

    def _set_running(self, running: bool) -> None:
        """The daemon started or stopped: everything it said is forgotten.

        Only on a real change, because start() sets this and the Started
        event that follows sets it again -- and forgetting on the second
        would throw away whatever the daemon logged in between.
        """
        changed = running != self._running or running != self.status.running
        self._running = running
        if running:
            self.start_button.grid_remove()
        else:
            self.start_button.grid(row=0, column=1, rowspan=2, sticky="e")
        if changed:
            if running:
                self.status.start()
            else:
                self.status.stop()
        self._show_status()

    def on_event(self, event: Event) -> None:
        if isinstance(event, Started):
            self.output.append(commands.quote_command(event.command), "command")
            self._set_running(True)
            return
        if isinstance(event, Failed):
            self.output.append(event.message, "error")
            self.app.set_status(event.message, "error")
            self._set_running(False)
            self.app.monitoring_ended(None, event.message)
            self.app.daemon_finished()
            return
        if isinstance(event, Finished):
            ok = event.returncode in (0, 130)
            self.output.append(f"-- stopped, exit code {event.returncode} --",
                               "plain" if ok else "error")
            self._set_running(False)
            for board in self._boards.values():
                board.set_idle("--")
            if not ok:
                self.app.set_status(
                    f"Monitoring stopped with exit code {event.returncode}. "
                    "The activity log says why.", "error")
            self.app.monitoring_ended(event.returncode)
            self.app.daemon_finished()
            return
        if not isinstance(event, Line):
            return

        self.output.append(event.text, classify(event.text))
        row = parse_row(event.text)
        if row is not None:
            board = self._boards.get(row.display)
            if board is not None:
                board.update_cells(row.labels, row.backgrounds)
            if self._running and self.status.saw_frames(row.display, tuple(row.labels)):
                self._show_status()
            return
        # Not while stopped: output is drained a poll behind the process, and
        # the last lines of a daemon already seen to stop must not describe it
        # as running again.
        if self._running and self.status.feed(event.text):
            self._show_status()

    #: The state line's colour for each ``status`` level.
    LEVEL_COLORS = {
        status.STOPPED: theme.MUTED,
        status.WAITING: theme.ACCENT,
        status.WARNING: theme.WARN,
        status.RUNNING: theme.OK,
    }

    def _detail(self) -> str:
        current = self.status
        if not current.running:
            return "Not reading the displays"
        if self.app.daemon_offline:
            return f"Saved frames: {self.app.image_source.get().strip()}"
        if current.waiting_for_xplane:
            return "Starts reading as soon as X-Plane and its pop-outs are open"
        windows = ", ".join(f"{key.upper()} {'✔' if state == CAPTURING else '…'}"
                            for key, state in sorted(current.windows.items()))
        where = "Publishing to X-Plane" if self.app.publish.get() else "Not publishing"
        return " · ".join(p for p in (where, windows) if p)

    def _show_status(self) -> None:
        """Show what :attr:`status` says -- here, on the icon, and to every
        page listening -- from the one object, so none can disagree."""
        current = self.status
        self.state_text.set(current.state_line())
        self.detail_text.set(self._detail())
        self.state_label.configure(foreground=self.LEVEL_COLORS.get(current.level, theme.MUTED))
        self.aircraft_text.set(current.aircraft_text())
        self.radio_text.set(current.radio_text())
        # Back to waiting for X-Plane: the boards held the last frame of a sim
        # that has gone, which read as labels still being live. Blanked once,
        # on the change; the next label row refills them.
        waiting = current.waiting_for_xplane
        if waiting and not getattr(self, "_boards_waiting", False):
            for board in self._boards.values():
                board.set_idle("...")
        self._boards_waiting = waiting
        self.app.monitoring_changed(
            current.running, healthy=current.level != status.WARNING,
            detail=current.state_line() if current.running else "",
            waiting=current.level == status.WAITING,
            aircraft=current.aircraft_short(), radios=current.radio_short(),
        )
        self.app.notify_daemon_status()


# ---------------------------------------------------------------------------
# Find windows
# ---------------------------------------------------------------------------


class WindowsTab(Tab):
    """List the open windows and put one into the config as a display."""

    tab_title = "Windows"
    section = "setup"

    def __init__(self, app) -> None:
        super().__init__(app)
        self.filter = tk.StringVar(value="")
        self.target = tk.StringVar(value="")
        self.show_all = tk.BooleanVar(value=False)

        controls = ttk.Frame(self)
        controls.pack(fill="x")
        ttk.Button(controls, text="List windows", width=13, command=self.list_windows).pack(side="left")
        ttk.Button(controls, text="Set up pop-outs", width=16,
                   command=self.manage_windows).pack(side="left", padx=(6, 0))
        ttk.Label(controls, text="Title contains").pack(side="left", padx=(16, 4))
        entry = ttk.Entry(controls, textvariable=self.filter, width=24)
        entry.pack(side="left")
        entry.bind("<Return>", lambda _e: self.list_windows())
        ttk.Checkbutton(
            controls, text="Show every window", variable=self.show_all,
            command=self.list_windows,
        ).pack(side="left", padx=(12, 0))

        help_label(
            self,
            "Listing the windows pops the PFD and MFD out first, unless you turned that off "
            "in Settings. Only X-Plane's own windows are shown unless you tick "
            "'Show every window'. Windows only.",
            width=900,
        ).pack(anchor="w", pady=(6, 8))

        columns = ("title", "size", "at", "cls", "pid")
        self.tree = ttk.Treeview(self, columns=columns, show="headings", height=9)
        for name, heading, width in (
            ("title", "Window title", 360), ("size", "Size", 100),
            ("at", "Position", 90), ("cls", "Class", 150), ("pid", "Process", 80),
        ):
            self.tree.heading(name, text=heading)
            self.tree.column(name, width=width, anchor="w")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<Double-1>", lambda _e: self.apply())

        apply_row = ttk.Frame(self)
        apply_row.pack(fill="x", pady=(8, 0))
        ttk.Label(apply_row, text="Use the selected window as").pack(side="left")
        self.display_box = ttk.Combobox(apply_row, textvariable=self.target, state="readonly", width=10)
        self.display_box.pack(side="left", padx=6)
        ttk.Button(apply_row, text="Apply", width=9, command=self.apply).pack(side="left")

        self.output = OutputPane(self, height=7)
        self.output.pack(fill="both", expand=True, pady=(10, 0))
        app.on_config_changed(self.refresh)

    def refresh(self) -> None:
        keys = self.app.display_keys()
        self.display_box.configure(values=keys)
        if self.target.get() not in keys:
            self.target.set(keys[0] if keys else "")

    def list_windows(self) -> None:
        self.tree.delete(*self.tree.get_children())
        self.app.run_task(
            commands.LIST_WINDOWS,
            {"filter": self.filter.get().strip(), "all": self.show_all.get()},
            self.output, on_finish=self._parse,
        )

    def manage_windows(self) -> None:
        """Open, size and place the pop-outs, then show what that left open.

        Listing afterwards rather than leaving the pane's text as the answer:
        what the user is here to do is pick a window, and the windows worth
        picking are the ones that now exist.
        """
        self.tree.delete(*self.tree.get_children())
        self.app.run_task(
            commands.MANAGE_WINDOWS, {}, self.output,
            on_finish=lambda _code, _lines: self.list_windows(),
        )

    def _parse(self, code: int, lines: list[str]) -> None:
        if code != 0:
            return
        found = 0
        for line in lines:
            window = parse_window(line)
            if window is None:
                continue
            found += 1
            self.tree.insert("", "end", values=(
                window.title, window.size, window.position, window.class_name, window.pid,
            ))
        if found:
            message, level = (
                f"{found} window(s) listed. Select one and apply it to a display.", "info",
            )
        elif not self.show_all.get():
            message, level = (
                "No X-Plane windows matched. Is X-Plane running, and are the displays "
                "popped out? Tick 'Show every window' to see what else is open.", "warning",
            )
        else:
            message, level = ("No windows matched.", "warning")
        self.app.set_status(message, level)

    def apply(self) -> None:
        selection = self.tree.selection()
        if not selection:
            self.app.set_status("Select a window in the list first.", "warning")
            return
        key = self.target.get()
        if not key:
            self.app.set_status("There is no display to apply it to.", "warning")
            return
        title = self.tree.item(selection[0], "values")[0]
        configio.set_in(self.app.document, ("display", key, "window_title"), title)
        self.app.notify_config_changed()
        saved = self._save()
        self.app.set_status(
            f"{key.upper()} will capture the window whose title contains {title!r}. {saved}"
        )

    def _save(self) -> str:
        if self.app.config_path is None:
            return "There is no configuration file open yet, so this is only set for now -- "\
                   "make one under Settings › General."
        try:
            backup = configio.save(self.app.config_path, self.app.document)
        except configio.ConfigIoError as exc:
            return f"It could not be saved: {exc}"
        return (f"Saved to {self.app.config_path.name}"
                + (f" (previous version kept as {backup.name})" if backup else "") + ".")


# ---------------------------------------------------------------------------
# Strip position
# ---------------------------------------------------------------------------


def same_strip(one: StripGeometry, other: StripGeometry) -> bool:
    """Whether two geometries put the strip in the same place.

    Not ``==``: the editor's numbers go through ``geometry.clamp`` and the
    entry boxes' rounding, so a position read back from the file can differ
    from the one written in the last few decimal places.
    """
    return all(abs(float(getattr(one, key)) - float(getattr(other, key))) < 1e-4
               for key in configio.GEOMETRY_FIELDS)


GEOMETRY_KEYS = ("x", "y", "w", "h", "cell_pad_x", "cell_pad_y")

#: The calibration, as three things to get right in order. Each step names the
#: geometry fields it is about and the edges its buttons and the arrow keys
#: move, so the panel, the buttons and the key bindings are all generated from
#: one description instead of three that can disagree.
#:
#: The order is not arbitrary. The top-left corner is placed first because
#: every other number is measured from it: set the width before the left edge
#: and you have to set it again afterwards. Padding is last because it is a
#: fraction *of a cell*, so it only means anything once the strip is right.
CALIBRATION_STEPS: tuple[dict, ...] = (
    {
        "title": "Place the top-left corner",
        "text": "Press \"Draw a new box\" and drag one roughly around the softkey strip, from "
                "any corner to the opposite one. Then nudge the top and left edges "
                "until they sit just INSIDE the strip: inside the dark band, with none of the "
                "bezel caught in the red box. Watch the close-up, not the small picture -- a "
                "pixel is a pixel there.",
        "controls": (
            ("Left edge", "left", "←", "→"),
            ("Top edge", "top", "↑", "↓"),
        ),
        "fields": ("x", "y"),
        "focus": "topleft",
        "zoom": "4x",
        "closeup": "The top-left corner, magnified. The red edges belong just inside the dark band.",
    },
    {
        "title": "Bring in the other two edges",
        "text": "Now set the width and height so the bottom and right edges also sit just "
                "inside the strip. When this step is right all four edges are inside the dark "
                "band: none of the bezel, none of the moving map, and no part of a softkey "
                "label outside the box.",
        "controls": (
            ("Right edge", "right", "←", "→"),
            ("Bottom edge", "bottom", "↑", "↓"),
        ),
        "fields": ("w", "h"),
        "focus": "bottomright",
        "zoom": "4x",
        "closeup": "The bottom-right corner, magnified. Same again: just inside, on both edges.",
    },
    {
        "title": "Trim the cells",
        "text": "The green boxes are what actually gets read -- one per softkey. Trim them "
                "until each box holds its whole label with nothing clipped on any side, and "
                "none of the vertical bars between the cells falls inside a box. A bar caught "
                "in a box reads as a stray character; a clipped glyph reads as nothing at all.",
        "controls": (
            ("Side trim", "pad_x", "−", "+"),
            ("Top/bottom trim", "pad_y", "−", "+"),
        ),
        "fields": ("cell_pad_x", "cell_pad_y"),
        "focus": "strip",
        "zoom": "Fit",
        "closeup": "The whole strip. Every green box should hold one label, whole, and no separator bar.",
    },
)


class CalibrateTab(Tab):
    """Show the reader where the softkey strip is, by drawing it on the picture.

    This used to be a picture and six numbers. The numbers are still here --
    they are what gets saved, and sometimes typing one is the fastest way --
    but nobody can look at ``x = 0.0273`` and say whether it is right. So the
    box is drawn with the mouse and judged in a magnified close-up, and the
    numbers follow along.

    The auto-detect is kept as a seed and nothing more. It finds the dark band
    reliably and the left and right edges only roughly, which is precisely the
    part a person can do in two seconds and an edge detector cannot.
    """

    tab_title = "Strip position"
    section = "strip"

    def __init__(self, app) -> None:
        super().__init__(app)
        self.display = tk.StringVar(value="")
        self.out = tk.StringVar(value=str(app.project_root / "calibration"))
        self.step = tk.IntVar(value=0)
        self._suggested: dict[str, dict[str, float]] = {}
        self._fields: dict[str, tk.StringVar] = {}
        self._geometry = StripGeometry()
        #: The captured frame as an array, so the clipping check reads the
        #: same pixels the daemon would. Loaded once per picture, not per check.
        self._frame = None
        self._ocr = None
        self._clips: list[checks.CellClip] = []
        self._clip_check: str | None = None
        #: Whether the displays after the first take their strip position from
        #: it. Kept in the GUI's own preferences rather than in config.toml:
        #: the daemon needs explicit numbers for every display and gains
        #: nothing from knowing where they came from, and a config file that
        #: says what it means is worth more than one that has to be resolved.
        self.follow = tk.BooleanVar(value=True)
        #: Which of the tab's two views is packed. None until the first
        #: refresh, so the mode is set once rather than re-packed on every
        #: configuration change -- re-packing with `before=` reorders the tab.
        self._showing_follow: bool | None = None
        #: Guards the two-way binding between the boxes and the entry boxes.
        #: Without it, updating a field from a drag would fire the field's own
        #: handler, which would re-set the geometry, which would redraw...
        self._syncing = False

        controls = ttk.Frame(self)
        controls.pack(fill="x")
        ttk.Button(controls, text="Take a picture", width=15,
                   command=self.calibrate).pack(side="left")
        ttk.Label(controls, text="Display").pack(side="left", padx=(16, 4))
        self.display_box = ttk.Combobox(controls, textvariable=self.display,
                                        state="readonly", width=8)
        self.display_box.pack(side="left")
        self.display_box.bind("<<ComboboxSelected>>", lambda _e: self.refresh())
        self.draw_button = ttk.Button(controls, text="Draw a new box", width=15,
                                      command=self._arm_draw)
        self.draw_button.pack(side="left", padx=(16, 0))
        self.auto_button = ttk.Button(controls, text="Use auto-detect", state="disabled",
                                      command=self._apply_suggestion)
        self.auto_button.pack(side="left", padx=(6, 0))
        ttk.Button(controls, text="Open folder", width=12,
                   command=self._open_folder).pack(side="right")
        saved = ttk.Frame(self)
        saved.pack(fill="x", pady=(8, 0))
        #: Whether what is on screen is saved, and whether it is the built-in
        #: position or the user's own -- in words that stay true after the
        #: first save, which is why it is worked out rather than written.
        self.saved_label = ttk.Label(saved, text="", style="Muted.TLabel")
        self.saved_label.pack(side="left")
        self.reset_button = ttk.Button(saved, text="Reset to built-in",
                                       command=self.reset_to_builtin)
        self.reset_button.pack(side="left", padx=(12, 0))
        self.follow_box = ttk.Checkbutton(
            controls, variable=self.follow, command=self._follow_changed, text="",
        )

        # Two views of this tab, one packed at a time: the editor, and the
        # panel shown for a display that is simply copying another's numbers.
        self.editor = ttk.Frame(self)
        body = self.editor
        body.pack(fill="both", expand=True, pady=(8, 0))
        self.following_panel = self._build_following_panel()
        pictures = ttk.Frame(body)
        pictures.pack(side="left", fill="both", expand=True)

        self.picture = GeometryCanvas(
            pictures, on_change=self._from_canvas, allow_draw=True, height=300,
            placeholder="Press \"Take a picture\" to capture the display, then drag a box "
                        "around the softkey strip.",
        )
        self.picture.pack(fill="both", expand=True)
        caption_row = ttk.Frame(pictures)
        caption_row.pack(fill="x", pady=(6, 2))
        self.closeup_caption = ttk.Label(caption_row, text="", foreground=HELP_COLOR)
        self.closeup_caption.pack(side="left")
        ttk.Label(caption_row, text="Zoom").pack(side="right", padx=(8, 4))
        self.zoom = tk.StringVar(value="4x")
        zoom_box = ttk.Combobox(caption_row, textvariable=self.zoom, state="readonly", width=5,
                                values=("Fit", "2x", "4x", "8x", "16x"))
        zoom_box.pack(side="right")
        zoom_box.bind("<<ComboboxSelected>>", lambda _e: self._apply_zoom())
        self.closeup = GeometryCanvas(
            pictures, on_change=self._from_canvas, allow_draw=False, zoom_to_strip=True,
            height=240, placeholder="The strip, magnified, once there is a picture to show.",
        )
        self.closeup.pack(fill="x")
        self._apply_zoom()

        side = ttk.Frame(body, padding=(PAD, 0, 0, 0))
        side.pack(side="right", fill="y")
        self._build_steps(side)
        self._build_numbers(side)

        self.clip_warning = ttk.Label(pictures, text="", foreground=WARN_COLOR,
                                      wraplength=760, justify="left")
        self.clip_warning.pack(anchor="w", pady=(4, 0))

        self.output = OutputPane(self, height=6)
        self.output.pack(fill="both", expand=True, pady=(8, 0))

        # Arrow keys nudge whatever the current step is about, which is the
        # fastest way to move one pixel and the only way to do it without
        # taking your eye off the close-up.
        for key, edge, sign in (("Left", 0, -1), ("Right", 0, 1),
                                ("Up", 1, -1), ("Down", 1, 1)):
            self.bind_all(f"<KeyPress-{key}>",
                          lambda e, i=edge, s=sign: self._arrow(e, i, s), add="+")
            self.bind_all(f"<Shift-KeyPress-{key}>",
                          lambda e, i=edge, s=sign: self._arrow(e, i, s, 5), add="+")

        app.on_config_changed(self.refresh)

    # -- following another display -------------------------------------------

    def _build_following_panel(self) -> ttk.Frame:
        frame = ttk.Frame(self, padding=(0, 20, 0, 0))
        self.following_title = section_heading(frame, "")
        self.following_title.pack(anchor="w")
        self.following_text = help_label(frame, "", width=820)
        self.following_text.pack(anchor="w", pady=(6, 10))
        self.following_numbers = ttk.Label(frame, text="", foreground=HELP_COLOR,
                                           font=tkfont.nametofont("TkFixedFont"))
        self.following_numbers.pack(anchor="w", pady=(0, 14))
        buttons = ttk.Frame(frame)
        buttons.pack(anchor="w")
        self.copy_button = ttk.Button(buttons, text="", command=self.save)
        self.copy_button.pack(side="left")
        ttk.Button(buttons, text="Calibrate this display separately",
                   command=self._stop_following).pack(side="left", padx=(8, 0))
        return frame

    def source_display(self) -> str:
        """The display others copy: the first one in the configuration."""
        keys = self.app.display_keys()
        return keys[0] if keys else ""

    def follower_displays(self) -> list[str]:
        return self.app.display_keys()[1:]

    def is_following(self) -> bool:
        """Whether the selected display is currently copying another."""
        return bool(self.follow.get()) and self.display.get() in self.follower_displays()

    def _follow_changed(self) -> None:
        self.app.prefs["follow_first_display"] = bool(self.follow.get())
        self._update_mode()
        source = self.source_display().upper()
        if self.follow.get():
            self.app.set_status(
                f"The other displays will use the {source} strip position. Saving writes it "
                "to all of them."
            )
        else:
            self.app.set_status("Each display is calibrated on its own now.")

    def _stop_following(self) -> None:
        self.follow.set(False)
        self._follow_changed()

    def _update_mode(self) -> None:
        """Show either the editor or the "this one copies another" panel."""
        followers = self.follower_displays()
        if followers:
            self.follow_box.configure(
                text=f"Use the {self.source_display().upper()} strip position "
                     f"for {', '.join(k.upper() for k in followers)}"
            )
            self.follow_box.pack(side="left", padx=(16, 0))
        else:
            self.follow_box.pack_forget()

        following = self.is_following()
        # The editing buttons live in the controls row, which stays visible in
        # both views, so they have to be turned off by hand -- otherwise they
        # act on an editor that is not on screen.
        for button in (self.draw_button, self.auto_button):
            button.configure(state="disabled" if following else "normal")
        if not following and self.display.get() not in self._suggested:
            self.auto_button.configure(state="disabled")
        if following:
            self._show_following()
        if following != self._showing_follow:
            self._showing_follow = following
            if following:
                self.editor.pack_forget()
                self.following_panel.pack(fill="both", expand=True, before=self.output)
            else:
                self.following_panel.pack_forget()
                self.editor.pack(fill="both", expand=True, pady=(8, 0), before=self.output)
        self._update_save_button()

    def _show_following(self) -> None:
        source = self.source_display()
        key = self.display.get()
        geometry = configio.geometry_of(self.app.document, source)
        self.following_title.configure(
            text=f"{key.upper()} is using the {source.upper()} strip position"
        )
        self.following_text.configure(
            text=f"The pop-out windows are usually the same size and the same shape, so the "
                 f"position that works for the {source.upper()} normally works for the "
                 f"{key.upper()} too -- and calibrating one display well is enough work "
                 f"without doing it twice. Calibrate the {source.upper()}, and these numbers "
                 f"are written to {key.upper()} when you save.\n\n"
                 f"If the two windows are not the same size, or the {key.upper()} reads badly "
                 f"while the {source.upper()} reads well, untick the box above (or press the "
                 f"button below) and this display gets its own calibration."
        )
        self.following_numbers.configure(
            text="   ".join(f"{name}={getattr(geometry, name)}" for name in GEOMETRY_KEYS)
        )
        self.copy_button.configure(
            text=f"Copy the {source.upper()} position to {key.upper()} and save"
        )

    def _update_save_button(self) -> None:
        targets = self.save_targets()
        names = " and ".join(k.upper() for k in targets)
        self.save_button.configure(
            text=f"Save to the configuration ({names})" if len(targets) > 1
            else "Save to the configuration"
        )

    def save_targets(self) -> list[str]:
        """Which displays a save from here writes the geometry to.

        With following on that is every display, whichever one is selected:
        there is only one strip position, and the copy button on the panel and
        Save on the editor are then the same action reached from two places.
        """
        key = self.display.get()
        if not key:
            return []
        if not self.follow.get():
            return [key]
        return [self.source_display(), *self.follower_displays()]

    # -- the step panel ------------------------------------------------------

    def _build_steps(self, parent: tk.Misc) -> None:
        self.step_frame = ttk.LabelFrame(parent, text="  Step 1 of 3  ", padding=PAD)
        self.step_frame.pack(fill="x")
        self.step_title = section_heading(self.step_frame, "")
        self.step_title.pack(anchor="w")
        self.step_text = help_label(self.step_frame, "", width=270)
        self.step_text.pack(anchor="w", pady=(2, 8))

        self.step_buttons = ttk.Frame(self.step_frame)
        self.step_buttons.pack(fill="x")

        move = ttk.Frame(self.step_frame)
        move.pack(fill="x", pady=(8, 0))
        self.back_button = ttk.Button(move, text="Back", width=8, command=self.previous_step)
        self.back_button.pack(side="left")
        self.next_button = ttk.Button(move, text="Next", width=8, command=self.next_step)
        self.next_button.pack(side="right")
        help_label(
            self.step_frame,
            "Arrow keys move one pixel, with Shift five. Drag the white squares to resize the "
            "red box, or drag inside it to slide the whole thing.",
            width=270,
        ).pack(anchor="w", pady=(8, 0))
        self._show_step()

    def _show_step(self) -> None:
        index = max(0, min(self.step.get(), len(CALIBRATION_STEPS) - 1))
        step = CALIBRATION_STEPS[index]
        self.step_frame.configure(text=f"  Step {index + 1} of {len(CALIBRATION_STEPS)}  ")
        self.step_title.configure(text=step["title"])
        self.step_text.configure(text=step["text"])
        self.closeup.set_focus(step["focus"])
        # Each step wants a different magnification: a corner is judged a
        # pixel at a time, while the cells are checked by looking at all
        # twelve at once and only then zooming in on the one that looks wrong.
        # Set as the step's default rather than left alone, because carrying
        # 8x from step 2 into step 3 shows two cells out of twelve.
        self.zoom.set(step["zoom"])
        self._apply_zoom()
        self.closeup_caption.configure(text=step["closeup"])
        self.back_button.configure(state="disabled" if index == 0 else "normal")
        self.next_button.configure(
            state="disabled" if index == len(CALIBRATION_STEPS) - 1 else "normal")

        for child in self.step_buttons.winfo_children():
            child.destroy()
        for row, (label, target, minus, plus) in enumerate(step["controls"]):
            ttk.Label(self.step_buttons, text=label).grid(row=row, column=0, sticky="w", pady=2)
            for column, (glyph, sign) in enumerate(((minus, -1), (plus, 1)), start=1):
                # tk.Button rather than ttk: only the plain one autorepeats
                # when held, and holding is how you move an edge ten pixels
                # without clicking ten times.
                tk.Button(
                    self.step_buttons, text=glyph, width=2, repeatdelay=400, repeatinterval=60,
                    command=lambda t=target, s=sign: self._nudge(t, s),
                ).grid(row=row, column=column, padx=2)

    def next_step(self) -> None:
        self.step.set(min(self.step.get() + 1, len(CALIBRATION_STEPS) - 1))
        self._show_step()

    def previous_step(self) -> None:
        self.step.set(max(self.step.get() - 1, 0))
        self._show_step()

    # -- the numbers ---------------------------------------------------------

    def _build_numbers(self, parent: tk.Misc) -> None:
        frame = ttk.LabelFrame(parent, text="  The numbers  ", padding=PAD)
        frame.pack(fill="x", pady=(10, 0))
        help_label(
            frame,
            "Fractions of the window, so a resize does not undo the calibration. Type here if "
            "you would rather, or to copy a setting between displays.",
            width=270,
        ).pack(anchor="w", pady=(0, 6))
        grid = ttk.Frame(frame)
        grid.pack(fill="x")
        for row, key in enumerate(GEOMETRY_KEYS):
            variable = tk.StringVar(value="")
            self._fields[key] = variable
            ttk.Label(grid, text=schema.setting("geometry", key).label).grid(
                row=row, column=0, sticky="w", pady=1
            )
            entry = ttk.Entry(grid, textvariable=variable, width=10)
            entry.grid(row=row, column=1, padx=(8, 0))
            entry.bind("<Return>", lambda _e: self._from_fields())
            entry.bind("<FocusOut>", lambda _e: self._from_fields())

        self.pixels = help_label(frame, "", width=270)
        self.pixels.pack(anchor="w", pady=(8, 0))
        self.save_button = ttk.Button(frame, text="Save to the configuration",
                                      command=self.save)
        self.save_button.pack(fill="x", pady=(8, 0))
        ttk.Button(frame, text="Undo my changes", command=self.refresh).pack(fill="x", pady=(4, 0))

    # -- the model -----------------------------------------------------------

    def set_geometry(self, value: StripGeometry, from_canvas: bool = False) -> None:
        """One place where the working geometry changes, whatever moved it."""
        self._geometry = geometry.clamp(value)
        self._syncing = True
        try:
            for key, variable in self._fields.items():
                variable.set(repr(round(float(getattr(self._geometry, key)), 4)))
            self.picture.set_geometry(self._geometry)
            self.closeup.set_geometry(self._geometry)
        finally:
            self._syncing = False
        self._show_pixels()
        self._schedule_clip_check()
        self._show_saved_state()

    def saved_state(self) -> str:
        """"Built-in", "Custom", or "Unsaved changes" for what is on screen."""
        display = self.source_display() if self.is_following() else self.display.get()
        saved = configio.geometry_of(self.app.document, display)
        if not same_strip(self._geometry, saved):
            return "Unsaved changes"
        return "Built-in" if same_strip(saved, StripGeometry()) else "Custom"

    def _show_saved_state(self) -> None:
        if not hasattr(self, "saved_label"):
            return
        state = self.saved_state()
        self.saved_label.configure(
            text=state if state == "Unsaved changes" else f"Saved \u00b7 {state.lower()}",
            foreground=theme.WARN if state == "Unsaved changes" else theme.MUTED)
        self.reset_button.configure(
            state="disabled" if same_strip(self._geometry, StripGeometry()) else "normal")

    def reset_to_builtin(self) -> None:
        """Put the built-in position back in the editor; Save writes it."""
        self.set_geometry(StripGeometry())
        self.app.set_status("The built-in position is in the editor. Save to use it.")

    def _schedule_clip_check(self) -> None:
        """Re-check for clipping once the geometry stops moving.

        Debounced rather than run on every change: reading twelve crops off a
        1280x800 frame costs about five milliseconds, and a drag produces
        changes far faster than that. Waiting for the pause makes it free
        during the drag and immediate once the hand stops.
        """
        if self._clip_check is not None:
            self.after_cancel(self._clip_check)
        self._clip_check = self.after(250, self._check_clipping)

    def _check_clipping(self) -> list[checks.CellClip]:
        self._clip_check = None
        self._clips = checks.check_cells(self._frame, self._geometry, self._ocr)
        self.picture.set_warnings(c.cell for c in self._clips)
        self.closeup.set_warnings(c.cell for c in self._clips)
        self.clip_warning.configure(
            text=(checks.describe(self._clips) + " Amber boxes above. A long label can fill "
                  "its cell honestly, so look before you trim.") if self._clips else ""
        )
        return self._clips

    def _show_pixels(self) -> None:
        """The same numbers in pixels, which is the unit being judged."""
        width, height = self.picture.frame_size
        if not width:
            self.pixels.configure(text="")
            return
        x, y, w, h = geometry.strip_pixels(self._geometry, width, height)
        cell_w = w / max(1, self._geometry.cells)
        self.pixels.configure(
            text=f"On a {width}x{height} frame: the strip is {w}x{h} pixels at ({x}, {y}), "
                 f"and each cell is about {cell_w:.0f} wide before trimming."
        )

    def _from_canvas(self, value: StripGeometry) -> None:
        self.set_geometry(value, from_canvas=True)

    def _from_fields(self) -> None:
        if self._syncing:
            return
        values = {}
        for key, variable in self._fields.items():
            try:
                values[key] = configio.parse_field(schema.setting("geometry", key),
                                                   variable.get())
            except configio.ConfigIoError as exc:
                self.app.set_status(str(exc), "error")
                return
        self.set_geometry(replace(self._geometry, **values))

    def _nudge(self, target: str, sign: int, pixels: float = 1.0) -> None:
        width, height = self.picture.frame_size
        if target in ("pad_x", "pad_y"):
            self.set_geometry(geometry.nudge_padding(self._geometry, target[-1], sign))
        elif width:
            self.set_geometry(
                geometry.nudge_edge(self._geometry, target, sign * pixels, width, height)
            )

    def _arrow(self, event: tk.Event, axis: int, sign: int, pixels: float = 1.0) -> None:
        """Arrow keys, but only when this tab is the one on screen.

        Bound with bind_all because the focus is usually on the canvas or on
        nothing in particular; the guard is what stops them stealing the arrow
        keys from an entry box on another tab.
        """
        if self.app.pages.current() is not self:
            return
        if isinstance(event.widget, (ttk.Entry, tk.Entry)):
            return
        index = max(0, min(self.step.get(), len(CALIBRATION_STEPS) - 1))
        controls = CALIBRATION_STEPS[index]["controls"]
        if axis < len(controls):
            self._nudge(controls[axis][1], sign, pixels)

    # -- running the command -------------------------------------------------

    def refresh(self) -> None:
        keys = self.app.display_keys()
        self.display_box.configure(values=keys)
        if self.display.get() not in keys:
            self.display.set(keys[0] if keys else "")
        # The user's own blank thresholds decide which cells the clipping
        # check looks at, so take them from the document rather than from the
        # defaults -- somebody who lowered blank_contrast to keep dim labels
        # wants those cells checked too.
        try:
            self._ocr = configio.validate(self.app.document).ocr
        except Exception:  # noqa: BLE001 - a bad config is the Settings tab's problem
            self._ocr = None
        self._resolve_follow()
        # A follower shows the source's numbers, because those are the ones it
        # will be given; showing its own stale values would be showing
        # something that is about to stop being true.
        shown = self.source_display() if self.is_following() else self.display.get()
        self.set_geometry(configio.geometry_of(self.app.document, shown))
        self._update_mode()
        self._load_picture()
        self.auto_button.configure(
            state="normal" if self.display.get() in self._suggested else "disabled"
        )

    def _resolve_follow(self) -> None:
        """Decide whether the followers are following, if nobody has said.

        An unset preference is answered from the configuration itself: if the
        second display's geometry already matches the first's, it was never
        calibrated separately and linking them changes nothing. If it differs,
        somebody did the work, and the box starts unticked rather than
        offering to overwrite it.
        """
        stored = self.app.prefs.get("follow_first_display")
        if isinstance(stored, bool):
            self.follow.set(stored)
            return
        source = self.source_display()
        followers = self.follower_displays()
        self.follow.set(
            all(configio.same_geometry(self.app.document, source, key) for key in followers)
        )

    def _load_picture(self) -> None:
        raw = Path(self.out.get()) / f"{self.display.get()}_raw.png"
        path = raw if raw.is_file() else None
        self.picture.set_frame(path)
        self.closeup.set_frame(path)
        self._frame = checks.load_frame(path) if path else None
        self.set_geometry(self._geometry)

    def calibrate(self) -> None:
        self._suggested = {}
        self.auto_button.configure(state="disabled")
        self.app.run_task(
            commands.CALIBRATE, {"out": self.out.get()}, self.output, on_finish=self._parse
        )

    def _parse(self, code: int, lines: list[str]) -> None:
        self._suggested = parse_calibration(lines)
        self._load_picture()
        self.auto_button.configure(
            state="normal" if self.display.get() in self._suggested else "disabled"
        )
        if code == 0:
            self.step.set(0)
            self._show_step()
            self.app.set_status(
                "Picture taken. Drag a box around the softkey strip, then work through the "
                "three steps on the right."
            )

    def _apply_zoom(self) -> None:
        choice = self.zoom.get()
        self.closeup.set_zoom(0.0 if choice == "Fit" else float(choice.rstrip("x")))

    def _arm_draw(self) -> None:
        self.picture.arm_draw()
        self.app.set_status(
            "Drag a box around the softkey strip on the picture -- from any corner to the "
            "opposite one. Rough is fine; the three steps are for making it exact."
        )

    def _apply_suggestion(self) -> None:
        found = self._suggested.get(self.display.get())
        if not found:
            return
        self.set_geometry(replace(self._geometry, **found))
        self.app.set_status(
            "Auto-detect applied. It gets the dark band right and the left and right edges "
            "only roughly, so check all four in the close-up."
        )

    def save(self) -> None:
        key = self.display.get()
        targets = self.save_targets()
        if not targets:
            return
        if not self.is_following() and not self._confirm_clipping(key):
            return
        # Edited on a copy and only adopted once it validates. Writing into
        # the live document first would leave the window holding a geometry
        # the daemon will not accept, with nothing on screen saying so.
        document = copy.deepcopy(self.app.document)
        for target in targets:
            configio.set_geometry(document, target, self._geometry)
        base = self.app.config_path.parent if self.app.config_path else None
        try:
            configio.validate(document, base_dir=base)
        except Exception as exc:  # noqa: BLE001 - every failure is a message to show
            messagebox.showerror("GlassLinkXP",
                                 f"That geometry will not load:\n\n{exc}",
                                 parent=self.app.root)
            return
        if self.app.config_path is None:
            messagebox.showinfo(
                "GlassLinkXP",
                "There is no configuration file open yet. Make one under Settings › General, "
                "then save again.",
                parent=self.app.root,
            )
            return
        try:
            backup = configio.save(self.app.config_path, document)
        except configio.ConfigIoError as exc:
            self.app.set_status(str(exc), "error")
            return
        self.app.document = document
        self.app.notify_config_changed()
        self.app.set_status(
            f"Saved the strip position for {' and '.join(t.upper() for t in targets)}"
            + (f" (previous version kept as {backup.name})" if backup else "")
            + ". Monitoring restarted with it."
        )

    def _confirm_clipping(self, key: str) -> bool:
        """Ask before saving a geometry whose crops look like they cut labels.

        Asked rather than refused. The check cannot tell a clipped glyph from
        a label that fills its cell, and a warning that blocks the save would
        eventually be worked around by whoever hits the false positive -- at
        which point it has taught them to ignore it. It reports what it saw
        and lets the person who can look at the picture decide.
        """
        if self._frame is None:
            return True
        clips = self._check_clipping()
        if not clips:
            return True
        return bool(messagebox.askokcancel(
            "GlassLinkXP",
            f"{checks.describe(clips, key)}\n\n{checks.ADVICE}\n\n"
            "Save it anyway?",
            parent=self.app.root, icon="warning", default="cancel",
        ))

    def _open_folder(self) -> None:
        self.show_output_folder(
            commands.CALIBRATE, {"out": self.out.get()},
            "There is nothing there yet -- take a picture first.",
        )


# ---------------------------------------------------------------------------
# NAV/COM boxes
# ---------------------------------------------------------------------------


#: The NAV/COM tab's "Save to" choices: config.toml's [radios], which every
#: aircraft without boxes of its own uses, or "Profile: <key>".
DEFAULT_TARGET = "Default (config.toml)"
PROFILE_TARGET_PREFIX = "Profile: "
#: Shown in "Save to" when the profile the boxes were drawn for has gone from
#: the folder: not a target, so Save refuses until one is chosen.
NO_TARGET = "(choose where to save)"

#: How each box is named on screen, in RADIO_BOXES order.
RADIO_BOX_LABELS = {"com": "COM", "nav": "NAV"}


class RadiosTab(Tab):
    """Draw where the NAV and COM frequency boxes are, and see what they read.

    A sibling of the Strip position tab rather than more of it. The strip editor is
    one rectangle per display with cells, a three-step walk and a "copy the
    PFD's" link; these are up to two plain rectangles per display, and they
    belong to an *aircraft* -- the SR22 has COM on the PFD and NAV on the MFD,
    a C172 both on each -- so they need somewhere to be saved to that the
    strip never does: config.toml's ``[radios]`` (every aircraft without its
    own) or one aircraft's profile. Folding that choice, and ``dump-radios``'s
    verdict, into the strip's step panel would make both harder to follow.

    What it shares with the Strip position tab is the part that must not differ:
    the picture (``calibrate``'s ``<display>_raw.png``, the same folder), and
    the drawing code (``widgets.RegionCanvas`` is a ``GeometryCanvas``).

    The verdict is ``dump-radios``'s, spawned, never computed here. A box that
    has not been saved is measured with ``--region``, exactly as drawn; once
    saved, with ``--profile`` when the target is a profile, so the check is of
    what the daemon will actually select.
    """

    tab_title = "NAV/COM boxes"
    section = "aircraft"

    def __init__(self, app) -> None:
        super().__init__(app)
        self.display = tk.StringVar(value="")
        self.box = tk.StringVar(value="com")
        self.target = tk.StringVar(value=DEFAULT_TARGET)
        self.picture_dir = tk.StringVar(value=str(app.project_root / "calibration"))
        self.out = str(app.project_root / "radios")
        #: (display, box) -> (x, y, w, h): every box of the target, as drawn.
        self._regions: dict[tuple[str, str], tuple[float, float, float, float]] = {}
        #: The same, as the target holds it on disk; None for a profile with
        #: no [radios] of its own (config.toml's apply to it).
        self._saved: dict[tuple[str, str], tuple[float, float, float, float]] | None = {}
        #: What the last check measured, and the boxes it was asked about.
        self._dumps: list = []
        self._measured: dict[tuple[str, str], tuple[float, float, float, float]] = {}
        self._profiles: dict[str, Path] = {}
        self._picture_stamp: tuple[str, int | None] | None = None

        controls = ttk.Frame(self)
        controls.pack(fill="x")
        ttk.Button(controls, text="Take a picture", width=15,
                   command=self.take_picture).pack(side="left")
        ttk.Label(controls, text="Display").pack(side="left", padx=(12, 4))
        self.display_box = ttk.Combobox(controls, textvariable=self.display,
                                        state="readonly", width=7)
        self.display_box.pack(side="left")
        self.display_box.bind("<<ComboboxSelected>>", lambda _e: self._show_box())
        ttk.Label(controls, text="Box").pack(side="left", padx=(12, 4))
        for box in RADIO_BOX_LABELS:
            ttk.Radiobutton(controls, text=RADIO_BOX_LABELS[box], value=box,
                            variable=self.box, command=self._show_box).pack(side="left")
        self.clear_button = ttk.Button(controls, text="Clear this box", command=self.clear_box)
        self.clear_button.pack(side="left", padx=(10, 0))
        ttk.Button(controls, text="Open folder", width=12,
                   command=self._open_folder).pack(side="right")

        saving = ttk.Frame(self)
        saving.pack(fill="x", pady=(6, 0))
        ttk.Label(saving, text="Save to").pack(side="left")
        self.target_box = ttk.Combobox(saving, textvariable=self.target, state="readonly",
                                       width=30)
        self.target_box.pack(side="left", padx=(4, 0))
        self.target_box.bind("<<ComboboxSelected>>", lambda _e: self._target_chosen())
        #: The target the boxes on screen belong to, so a switch can tell
        #: whether there are drawn boxes it would otherwise throw away.
        self._shown_target = DEFAULT_TARGET
        #: The profile the unsaved boxes were drawn for, when it has gone
        #: from the folder since; None otherwise. While set, Save refuses.
        self._lost_target: str | None = None
        self.save_button = ttk.Button(saving, text="Save", width=8, command=self.save)
        self.save_button.pack(side="left", padx=(8, 0))
        ttk.Button(saving, text="Check", width=8, command=self.check).pack(side="left",
                                                                           padx=(4, 0))
        self.inherit_button = ttk.Button(saving, text="Use config.toml's boxes",
                                         command=self.use_default_boxes)
        self.target_note = ttk.Label(saving, text="", foreground=HELP_COLOR)
        self.target_note.pack(side="left", padx=(10, 0))

        # Packed before the pictures, along the bottom: pack hands out space
        # in packing order, and the pictures would otherwise take all of it at
        # the window's minimum size and leave the numbers dump-radios prints
        # -- the median hue the thresholds are checked against -- no room.
        self.output = OutputPane(self, height=3)
        self.output.pack(side="bottom", fill="x", pady=(6, 0))

        body = ttk.Frame(self)
        body.pack(fill="both", expand=True, pady=(6, 0))
        self.picture = RegionCanvas(
            body, on_change=self._from_canvas, allow_draw=True, height=220,
            placeholder="Press \"Take a picture\" to capture the display, then drag a box "
                        "over the standby column of the box -- both rows.",
        )
        self.picture.pack(side="left", fill="both", expand=True)

        side = ttk.Frame(body, padding=(PAD, 0, 0, 0), width=300)
        side.pack(side="right", fill="y")
        self.closeup = RegionCanvas(
            side, on_change=self._from_canvas, allow_draw=False, zoom_to_strip=True,
            height=100, placeholder="The box, magnified. Cover the STANDBY frequencies "
                                    "of both rows; the dashed line splits row 1 from row 2.",
        )
        self.closeup.pack(fill="x")
        measured = ttk.LabelFrame(side, text="  What dump-radios measured  ", padding=4)
        measured.pack(fill="both", expand=True, pady=(4, 0))
        # The verdict above the pictures: at the window's minimum size it is
        # the pictures, not the sentence, that can afford to be cut short.
        self.verdict = ttk.Label(measured, text="Not checked yet.", wraplength=285,
                                 justify="left")
        self.verdict.pack(anchor="w")
        self.live = ttk.Label(measured, text="", foreground=HELP_COLOR, wraplength=285,
                              justify="left")
        self.live.pack(anchor="w")
        pictures = ttk.Frame(measured)
        pictures.pack(fill="both", expand=True, pady=(4, 0))
        # True resolution: these are the pixels counted and the pixels that
        # counted as cyan, and a smoothed shrink of a mask is a different mask.
        self.crop_view = ImageView(pictures, placeholder="crop", allow_shrink=False)
        self.crop_view.pack(side="left", fill="both", expand=True)
        self.mask_view = ImageView(pictures, placeholder="cyan", allow_shrink=False)
        self.mask_view.pack(side="left", fill="both", expand=True, padx=(4, 0))

        app.on_config_changed(self.refresh)
        app.on_profiles_changed(self.refresh)
        app.on_daemon_status(self._show_live)

    # -- targets -------------------------------------------------------------

    def _displays(self) -> list[str]:
        return self.app.display_keys()

    def profile_folder(self) -> Path:
        return profileio.folder(self.app.document, self.app.config_path)

    def target_key(self) -> str | None:
        """The profile saved to, or None for config.toml."""
        value = self.target.get()
        if value.startswith(PROFILE_TARGET_PREFIX):
            key = value[len(PROFILE_TARGET_PREFIX):]
            return key if key in self._profiles else None
        return None

    def refresh(self) -> None:
        keys = self._displays()
        self.display_box.configure(values=keys)
        if self.display.get() not in keys:
            self.display.set(keys[0] if keys else "")
        found = profileio.list_profiles(self.profile_folder(), keys)
        self._profiles = {p.key: p.path for p in found.profiles}
        choices = [DEFAULT_TARGET, *(PROFILE_TARGET_PREFIX + k for k in self._profiles)]
        self.target_box.configure(values=choices)
        if self.target.get() not in choices and self.target.get() != NO_TARGET:
            lost = self.target.get().removeprefix(PROFILE_TARGET_PREFIX)
            if self.unsaved():
                # Falling back to config.toml here would keep one aircraft's
                # boxes on screen with Save now pointing at the default --
                # so one press would apply them to every aircraft.
                self._lost_target = lost
                self.target.set(NO_TARGET)
                self.app.set_status(
                    f"The profile '{lost}' is no longer in the profiles folder. The boxes "
                    "you drew for it are still here: choose where to save them in Save to.",
                    "warning")
                self._show_box()
                self._show_live()
                return
            self.target.set(DEFAULT_TARGET)
        if self._lost_target is not None:
            self._show_box()
            self._show_live()
            return
        if self.unsaved():
            # Something else changed the configuration (a save on another
            # tab): keep the boxes being drawn here, and only re-read what
            # they are compared against.
            try:
                self._saved = self._saved_regions()
            except Exception:  # noqa: BLE001 - load_target reports it on the next switch
                pass
            self._show_box()
        else:
            self.load_target()
        self._show_live()

    def select_target(self, key: str | None) -> None:
        """Point the editor at a profile (or config.toml, for None)."""
        self.refresh()
        self.target.set(DEFAULT_TARGET if key is None or key not in self._profiles
                        else PROFILE_TARGET_PREFIX + key)
        self.load_target()

    def _saved_regions(self):
        """The target's boxes as saved, or None for a profile without any."""
        key = self.target_key()
        if key is None:
            regions = configio.radios_in(self.app.document)
        else:
            regions = profileio.radios_of(self._profiles[key].read_text(encoding="utf-8-sig"))
            if regions is None:
                return None
        return {(r.display, r.box): (r.x, r.y, r.w, r.h) for r in regions}

    def _target_chosen(self) -> None:
        """A new "Save to" was picked. Boxes drawn and not saved are offered
        to the new target rather than thrown away: drawing first and then
        deciding where they belong is the natural order."""
        chosen = self.target.get()
        if chosen == self._shown_target and self._lost_target is None:
            return
        self._lost_target = None
        drawn = self.unsaved() and bool(self._regions)
        if drawn and messagebox.askyesno(
            "GlassLinkXP",
            f"Keep the boxes you have drawn, to save them to {chosen}?\n\n"
            "No shows the boxes it already has instead.",
            parent=self.app.root,
        ):
            try:
                self._saved = self._saved_regions()
            except Exception as exc:  # noqa: BLE001 - a broken file is a message to show
                self.app.set_status(f"Could not read the boxes from {chosen}: {exc}", "error")
                self._saved = {}
            self._shown_target = chosen
            self._show_box()
            return
        self.load_target()

    def load_target(self) -> None:
        self._lost_target = None
        if self.target.get() == NO_TARGET:
            self.target.set(DEFAULT_TARGET)
        self._shown_target = self.target.get()
        try:
            saved = self._saved_regions()
        except Exception as exc:  # noqa: BLE001 - a broken file is a message to show
            self._saved = {}
            self._regions = {}
            self.app.set_status(f"Could not read the boxes from {self.target.get()}: {exc}",
                                "error")
        else:
            self._saved = saved
            self._regions = dict(saved or {})
        self._dumps, self._measured = [], {}
        self._load_picture()
        self._show_box()

    def _load_picture(self) -> None:
        """The display's picture, re-read only when it is a different file or
        a newer picture -- this runs on every change of display or box."""
        raw = Path(self.picture_dir.get()) / f"{self.display.get()}_raw.png"
        try:
            stamp = (str(raw), raw.stat().st_mtime_ns)
        except OSError:
            stamp = (str(raw), None)
        if stamp == self._picture_stamp:
            return
        self._picture_stamp = stamp
        path = raw if stamp[1] is not None else None
        self.picture.set_frame(path)
        self.closeup.set_frame(path)

    # -- the box -------------------------------------------------------------

    def current(self) -> tuple[str, str]:
        return (self.display.get(), self.box.get())

    def _show_box(self) -> None:
        """Show the selected display's picture with the selected box editable."""
        self._load_picture()
        key = self.current()
        rect = self._regions.get(key)
        geometry_ = geometry.region_geometry(*rect) if rect else None
        label = RADIO_BOX_LABELS.get(key[1], key[1].upper())
        color = RADIO_COLORS.get(key[1], "#ffffff")
        others = [(RADIO_BOX_LABELS.get(b, b.upper()), r, RADIO_COLORS.get(b, "#ffffff"))
                  for (d, b), r in sorted(self._regions.items()) if d == key[0] and b != key[1]]
        for canvas in (self.picture, self.closeup):
            canvas.set_style(label, color)
            canvas.set_others(others)
            canvas.set_geometry(geometry_)
        self.clear_button.configure(state="normal" if rect else "disabled")
        self._show_target_note()
        self._show_verdict()

    def _from_canvas(self, value: StripGeometry) -> None:
        self._regions[self.current()] = geometry.region_fractions(value)
        for canvas in (self.picture, self.closeup):
            canvas.set_geometry(value)
        self.clear_button.configure(state="normal")
        self._show_target_note()
        self._show_verdict()

    def clear_box(self) -> None:
        self._regions.pop(self.current(), None)
        self._show_box()
        self.app.set_status("Box cleared. Save to remove it from "
                            f"{self.target.get().removeprefix(PROFILE_TARGET_PREFIX)}.")

    def regions(self) -> list[RadioRegion]:
        """Every box of the target, as drawn, in a stable order."""
        return [RadioRegion(display, box, *rect)
                for (display, box), rect in sorted(self._regions.items())]

    def unsaved(self) -> bool:
        return self._regions != (self._saved or {})

    def _show_target_note(self) -> None:
        key = self.target_key()
        parts = []
        if self._lost_target is not None:
            parts.append(f"'{self._lost_target}' is gone from the profiles folder: "
                         "choose where to save these.")
        elif key is not None and self._saved is None:
            parts.append(f"'{key}' has no boxes of its own, so config.toml's apply to it.")
        elif key is not None:
            parts.append(f"Only '{key}' uses these boxes.")
        else:
            parts.append("Every aircraft without boxes in its own profile uses these.")
        if self.unsaved():
            parts.append("Not saved yet.")
        self.target_note.configure(
            text=" ".join(parts),
            foreground=WARN_COLOR if self.unsaved() or self._lost_target else HELP_COLOR)
        if key is not None and self._saved is not None and self._lost_target is None:
            self.inherit_button.pack(side="left", padx=(8, 0), before=self.target_note)
        else:
            self.inherit_button.pack_forget()

    # -- saving --------------------------------------------------------------

    def save(self) -> None:
        if self._lost_target is not None or self.target.get() == NO_TARGET:
            messagebox.showwarning(
                "GlassLinkXP",
                f"The profile '{self._lost_target}' these boxes were drawn for is no longer "
                "in the profiles folder.\n\nChoose where to save them in Save to first -- "
                "the default (config.toml) applies them to every aircraft without boxes "
                "of its own.",
                parent=self.app.root,
            )
            return
        key = self.target_key()
        regions = self.regions()
        if key is not None and self._saved is None and not regions:
            # Saving nothing here would write an empty [radios] -- "this
            # aircraft has no boxes" -- which is not what an empty editor on
            # a profile that inherits config.toml's looks like it means.
            self.app.set_status(
                f"Nothing to save: '{key}' uses config.toml's boxes. Draw one to give it "
                "its own (an empty [radios] typed on the Aircraft tab says it has none).",
                "warning")
            return
        if key is None:
            self._save_to_config(regions)
        else:
            self._save_to_profile(key, regions)

    def _save_to_config(self, regions: list[RadioRegion]) -> None:
        document = copy.deepcopy(self.app.document)
        configio.set_radios(document, regions)
        base = self.app.config_path.parent if self.app.config_path else None
        try:
            configio.validate(document, base_dir=base)
        except Exception as exc:  # noqa: BLE001 - every failure is a message to show
            messagebox.showerror("GlassLinkXP", f"Those boxes will not load:\n\n{exc}",
                                 parent=self.app.root)
            return
        if self.app.config_path is None:
            messagebox.showinfo(
                "GlassLinkXP",
                "There is no configuration file open yet. Make one under Settings › General, "
                "then save again.",
                parent=self.app.root,
            )
            return
        try:
            backup = configio.save(self.app.config_path, document)
        except configio.ConfigIoError as exc:
            self.app.set_status(str(exc), "error")
            return
        self.app.document = document
        self.app.notify_config_changed()
        self.app.set_status(
            f"Saved {len(regions)} NAV/COM box(es) to {self.app.config_path.name}"
            + (f" (previous version kept as {backup.name})" if backup else "")
            + ". Monitoring restarted with them."
        )
        self.check()

    def _save_to_profile(self, key: str, regions: list[RadioRegion] | None) -> None:
        path = self._profiles[key]
        if tab_widget(self.app, "AircraftTab").has_unsaved_edits_to(path) and \
                not messagebox.askokcancel(
                    "GlassLinkXP",
                    f"The Aircraft tab has unsaved edits to {path.name}.\n\n"
                    "Saving the boxes writes that file now. When you then save on the "
                    "Aircraft tab, it will say the file changed and ask which to keep -- "
                    "its text, or these boxes.\n\nSave the boxes anyway?",
                    parent=self.app.root, icon="warning", default="cancel"):
            return
        try:
            text = path.read_text(encoding="utf-8-sig")
            new = profileio.set_radios(text, regions)
        except (OSError, ValueError, ProfileError) as exc:
            messagebox.showerror("GlassLinkXP", f"Could not update {path.name}:\n\n{exc}",
                                 parent=self.app.root)
            return
        result = profileio.check_text(new, path, self._displays())
        if not result.ok:
            messagebox.showerror(
                "GlassLinkXP",
                f"{path.name} would not load with those boxes, so it was not saved:\n\n"
                f"{result.error}",
                parent=self.app.root,
            )
            return
        try:
            backup = configio.save_text(path, new)
        except configio.ConfigIoError as exc:
            self.app.set_status(str(exc), "error")
            return
        self.app.notify_profiles_changed()
        what = ("removed its own boxes; config.toml's apply" if regions is None
                else f"saved {len(regions)} NAV/COM box(es)")
        self.app.set_status(
            f"{path.name}: {what}"
            + (f" (previous version kept as {backup.name})" if backup else "")
            + f". {PROFILE_PICKED_UP}"
        )
        self.load_target()
        self.check()

    def use_default_boxes(self) -> None:
        key = self.target_key()
        if key is None:
            return
        if not messagebox.askokcancel(
            "GlassLinkXP",
            f"Remove the [radios] table from '{key}', so this aircraft uses the boxes in "
            "config.toml instead?",
            parent=self.app.root,
        ):
            return
        self._save_to_profile(key, None)

    # -- checking ------------------------------------------------------------

    def check(self) -> None:
        """Run dump-radios on the boxes: as drawn if unsaved, else as saved."""
        regions = self.regions()
        values: dict[str, Any] = {"out": self.out}
        key = self.target_key()
        if key is not None and self._saved is None and not regions:
            self.app.set_status(
                f"'{key}' has no boxes of its own -- draw one here, or check config.toml's "
                "boxes with Save to set to the default.", "warning")
            return
        if self.unsaved():
            if not regions:
                self.app.set_status("There is no box to check -- draw one first.", "warning")
                return
            values["region"] = [region_argument(region) for region in regions]
        elif key is not None:
            values["profile"] = key
        self._measured = dict(self._regions)
        self.app.run_task(commands.DUMP_RADIOS, values, self.output, on_finish=self._checked)

    def _checked(self, code: int, lines: list[str]) -> None:
        self._dumps = parse_radio_dump(lines)
        self._show_verdict()
        if code == 0 and not self._dumps:
            self.app.set_status("dump-radios measured nothing -- is the display enabled, and "
                                "is there a box on it?", "warning")

    def _dump_for(self, key: tuple[str, str]):
        for dump in self._dumps:
            if (dump.display, dump.box) == key:
                return dump
        return None

    def _show_verdict(self) -> None:
        key = self.current()
        dump = self._dump_for(key)
        rect = self._regions.get(key)
        label = f"{RADIO_BOX_LABELS.get(key[1], key[1])} on {key[0]}"
        fresh = (dump is not None and rect is not None
                 and self._measured.get(key) == rect
                 # dump-radios prints four decimals; a pixel is ~8e-4
                 # of a 1280-wide pop-out, so this cannot hide a move.
                 and all(abs(a - b) < 1e-4 for a, b in zip(dump.rect, rect)))
        picked = dump.verdict if fresh and dump.verdict is not None else None
        for canvas in (self.picture, self.closeup):
            canvas.set_picked(picked)
        stem = Path(self.out) / f"{key[0]}_{key[1]}"
        if dump is None:
            self.crop_view.show(None)
            self.mask_view.show(None)
            self.verdict.configure(
                text=f"{label}: not checked yet." if rect else f"{label}: no box drawn.",
                foreground=HELP_COLOR)
            return
        self.crop_view.show(stem.with_name(stem.name + "_crop.png"))
        self.mask_view.show(stem.with_name(stem.name + "_mask.png"))
        fractions = " / ".join(f"{row.fraction:.3f}" for row in dump.rows)
        if dump.verdict is None:
            text = f"{label}: the check did not finish."
        elif dump.verdict == 0:
            text = f"{label}: neither row -- {dump.reason} (cyan {fractions})."
        else:
            text = f"{label}: row {dump.verdict} -- {dump.reason} (cyan {fractions})."
        if not fresh:
            text += " The box has changed since: press Check again."
        self.verdict.configure(text=text,
                               foreground=HELP_COLOR if not fresh else
                               (theme.OK if dump.verdict else WARN_COLOR))

    def _show_live(self) -> None:
        current = self.app.daemon_status
        self.live.configure(
            text=f"The running daemon reads: {current.radio_text()}" if current.running
            else "")

    # -- the picture ---------------------------------------------------------

    def take_picture(self) -> None:
        self.app.run_task(commands.CALIBRATE, {"out": self.picture_dir.get()}, self.output,
                          on_finish=lambda _code, _lines: self._show_box_after_picture())

    def _show_box_after_picture(self) -> None:
        self._load_picture()
        self._show_box()
        self.app.set_status("Picture taken. Drag a box over the standby frequencies of both "
                            "rows, then press Check.")

    def _open_folder(self) -> None:
        self.show_output_folder(commands.DUMP_RADIOS, {"out": self.out},
                                "There is nothing there yet -- press Check first.")


# ---------------------------------------------------------------------------
# Cells
# ---------------------------------------------------------------------------


class CellsTab(Tab):
    """What Tesseract is actually given, cell by cell, and the sharpening tuner.

    Tuning used to search against one cell picture at a time, which found a
    setting that fixed the cell it was aimed at and, in one real capture,
    quietly turned a different cell's 6 into a 5. So instead of a Tune button
    per cell, the boxes here are typed into (leave the rest blank) and queued
    with **Add this page** -- across as many pages, and as many displays, as
    the run should be checked against -- before **Run tuning** searches for a
    change that fixes something without breaking anything already queued.
    """

    tab_title = "Cells"
    section = "diagnostics"

    def __init__(self, app) -> None:
        super().__init__(app)
        self.display = tk.StringVar(value="")
        self.out = tk.StringVar(value=str(app.project_root / "cells"))
        self._views: list[tuple[ImageView, ImageView, ttk.Label]] = []
        self._expect: list[tk.StringVar] = [tk.StringVar() for _ in range(12)]
        #: Pages queued for the tuner: {"dir", "display", "expect"} snapshots
        #: taken by add_tuning_page(), one per press. Plain dicts rather than
        #: tuning.TuningCase so this module never has to import the pipeline
        #: (cv2, Tesseract) that module needs to search them -- the GUI only
        #: ever shells out to that search, the same as everything else here.
        self._tuning_cases: list[dict[str, Any]] = []
        self._suggested: dict[str, Any] | None = None

        controls = ttk.Frame(self)
        controls.pack(fill="x")
        ttk.Button(controls, text="Read the cells", width=15, command=self.dump).pack(side="left")
        ttk.Label(controls, text="Display").pack(side="left", padx=(16, 4))
        self.display_box = ttk.Combobox(controls, textvariable=self.display,
                                        state="readonly", width=8)
        self.display_box.pack(side="left")
        self.display_box.bind("<<ComboboxSelected>>", lambda _e: self._show())
        ttk.Button(controls, text="Open folder", width=12,
                   command=self._open_folder).pack(side="right")

        help_label(
            self,
            "Top row of each pair is the cell as it is read: black text on white, filling "
            "most of the cell's height, including for the highlighted softkey. Bottom row "
            "is the raw crop, shown at true size -- scroll rather than trust a shrunk "
            "picture. If a cell is clipped or has its neighbour's label in it, go back to "
            "Calibrate. If a cell looks right but reads wrong, type what it should say "
            "below it and use the sharpening tuner underneath.",
            width=900,
        ).pack(anchor="w", pady=(6, 8))

        # Everything below this point -- the grid, the tuner controls and the
        # output pane -- lives inside one scrollable body, rather than being
        # packed directly into the tab. Twelve cells shown at true resolution
        # cannot fit the window's minsize, and neither, on top of that, can
        # the tuner section and the output pane both keep their own minimum
        # size: pack has no way to say "shrink the grid before the output
        # pane", so once the tab's total content exceeds what it is given,
        # *something* is squeezed arbitrarily -- which is exactly how the
        # output pane and the status bar ended up squeezed to nothing before
        # this tab had a scrollbar at all. Scrolling the lot together sidesteps
        # that fight rather than trying to referee it.
        scroll = ScrollableFrame(self)
        scroll.pack(fill="both", expand=True)
        body = scroll.body

        #: Native prep size across the offline corpus is up to ~320x152 (a
        #: ~76x34 raw crop, 4x upscaled, plus an 8px border). Two columns of
        #: boxes that size fit the window's own minsize width with room to
        #: spare and no horizontal scrollbar -- this widget only scrolls
        #: vertically, so a column width tight enough to need one would just
        #: clip the rightmost column instead. More, narrower columns is the
        #: shrink-to-fit this tab used to do and the reason its prep picture
        #: could not be trusted.
        self.grid_frame = ttk.Frame(body)
        self.grid_frame.pack(fill="x")
        columns = 2
        for column in range(columns):
            self.grid_frame.columnconfigure(column, weight=1)
        for row in range(-(-12 // columns)):
            self.grid_frame.rowconfigure(row, weight=1)
        for index in range(12):
            row, column = divmod(index, columns)
            block = ttk.LabelFrame(self.grid_frame, text=f" {index + 1} ")
            block.grid(row=row, column=column, sticky="nsew", padx=3, pady=3)
            # allow_shrink=False on both, and no forced width/height: a fixed
            # box sized for *this* geometry's ~320x152 prep image would have
            # clipped the bottom of a taller one instead, since allow_shrink
            # only refuses to blur an oversized image, it does not resize the
            # box to fit it. Left unconfigured (and propagating, the default),
            # the frame just takes the size of the image once it is shown.
            prep = ImageView(block, "-", allow_shrink=False)
            prep.pack(fill="x")
            raw = ImageView(block, "-", allow_shrink=False)
            raw.pack(fill="x")
            caption = ttk.Label(block, text="", foreground=HELP_COLOR, anchor="center")
            caption.pack(fill="x")
            HintEntry(block, hint="should read", textvariable=self._expect[index],
                      justify="center").pack(fill="x", pady=(0, 3), padx=2)
            self._views.append((prep, raw, caption))

        tuner = ttk.LabelFrame(body, text="  Sharpening tuner  ", padding=PAD)
        tuner.pack(fill="x", pady=(10, 0))
        row = ttk.Frame(tuner)
        row.pack(fill="x")
        ttk.Button(row, text="Add this page", width=14,
                   command=self.add_tuning_page).pack(side="left")
        ttk.Button(row, text="Clear queue", width=11,
                   command=self.clear_tuning_queue).pack(side="left", padx=(6, 0))
        self.queue_label = ttk.Label(row, text="No pages queued yet.")
        self.queue_label.pack(side="left", padx=(12, 0))
        self.save_button = ttk.Button(row, text="Save suggested settings",
                                      command=self.save_tuning_result, state="disabled")
        self.save_button.pack(side="right")
        ttk.Button(row, text="Run tuning", width=11,
                   command=self.run_tuning).pack(side="right", padx=(0, 10))
        help_label(
            tuner,
            "Type what a cell should read above, leave the rest blank, then Add this page -- "
            "it copies out the cells you typed against, so reading a different page afterwards "
            "cannot change what an already-queued page is checked against. Read a different "
            "page (or point Display at the other one) and add that too, to cover more than one "
            "page in the same search. Run tuning then searches sharpening, "
            "upscaling and thresholding settings and keeps only a change that fixes a queued "
            "cell without making any other queued cell -- on any page -- read wrong. Save "
            "suggested settings writes what it found into config.toml.",
            width=900,
        ).pack(anchor="w", pady=(6, 0))

        self.output = OutputPane(body, height=8)
        self.output.pack(fill="both", expand=True, pady=(10, 0))
        app.on_config_changed(self.refresh)

    def refresh(self) -> None:
        keys = self.app.display_keys()
        self.display_box.configure(values=keys)
        if self.display.get() not in keys:
            self.display.set(keys[0] if keys else "")
        self._show()

    def dump(self) -> None:
        self.app.run_task(commands.DUMP_CELLS, {"out": self.out.get()}, self.output,
                          on_finish=lambda _code, _lines: self._show())

    def _show(self) -> None:
        key = self.display.get()
        folder = Path(self.out.get())
        for index, (prep, raw, caption) in enumerate(self._views, start=1):
            prep_path = folder / f"{key}_{index:02d}_prep.png"
            raw_path = folder / f"{key}_{index:02d}_raw.png"
            prep.show(prep_path if prep_path.is_file() else None)
            raw.show(raw_path if raw_path.is_file() else None)
            caption.configure(text="prep / raw" if prep_path.is_file() else "")

    def _open_folder(self) -> None:
        self.show_output_folder(
            commands.DUMP_CELLS, {"out": self.out.get()},
            "There is nothing there yet -- read the cells first.",
        )

    # -- the sharpening tuner --------------------------------------------

    def add_tuning_page(self) -> None:
        key = self.display.get()
        folder = Path(self.out.get())
        expect = {i + 1: v.get().strip().upper() for i, v in enumerate(self._expect)
                 if v.get().strip()}
        if not expect:
            self.app.set_status(
                "Type what at least one cell should read before adding this page.", "warning"
            )
            return
        missing = [i for i in expect if not (folder / f"{key}_{i:02d}_raw.png").is_file()]
        if missing:
            self.app.set_status(
                "Read the cells first -- there is no picture for this display yet.", "warning"
            )
            return
        # Copied out now, into a folder of this page's own: "Read the cells"
        # for a second page overwrites the same out/{key}_{cell:02d}_raw.png
        # files in place (that is what makes it "the" cells folder rather
        # than one per capture), so a case still pointing at out/ would
        # silently start being judged against a *different* page's pixels
        # the moment the next page was captured -- this page's expected
        # labels, that page's cells. Queuing this page has to freeze what it
        # looked like at the moment it was added.
        snapshot = self.app.project_root / "tuning" / "queue" / f"page{len(self._tuning_cases) + 1}"
        snapshot.mkdir(parents=True, exist_ok=True)
        for cell in expect:
            shutil.copy2(folder / f"{key}_{cell:02d}_raw.png", snapshot / f"{key}_{cell:02d}_raw.png")
        self._tuning_cases.append({"dir": str(snapshot), "display": key, "expect": expect})
        for v in self._expect:
            v.set("")
        self._update_queue_label()
        self.app.set_status(
            f"Queued {key} ({len(expect)} cell(s)). Capture a different page and add it too, "
            "or press Run tuning."
        )

    def clear_tuning_queue(self) -> None:
        self._tuning_cases = []
        self._suggested = None
        self.save_button.configure(state="disabled")
        self._update_queue_label()
        shutil.rmtree(self.app.project_root / "tuning" / "queue", ignore_errors=True)

    def _update_queue_label(self) -> None:
        if not self._tuning_cases:
            self.queue_label.configure(text="No pages queued yet.")
            return
        cells = sum(len(case["expect"]) for case in self._tuning_cases)
        pages = len(self._tuning_cases)
        self.queue_label.configure(
            text=f"{pages} page{'s' if pages != 1 else ''} queued, {cells} cell(s)."
        )

    def run_tuning(self) -> None:
        if not self._tuning_cases:
            self.app.set_status("Add at least one page to the queue first.", "warning")
            return
        truth_path = self.app.project_root / "tuning" / "truth.toml"
        try:
            configio.save_text(truth_path, configio.dumps_truth(self._tuning_cases), backup=False)
        except configio.ConfigIoError as exc:
            self.app.set_status(str(exc), "error")
            return
        self._suggested = None
        self.save_button.configure(state="disabled")
        self.app.run_task(
            commands.TUNE, {"truth": str(truth_path)}, self.output,
            include_image=False, on_finish=self._tuning_finished,
        )

    def _tuning_finished(self, _code: int, lines: list[str]) -> None:
        self._suggested = parse_tuning_result(lines)
        self.save_button.configure(state="normal" if self._suggested else "disabled")

    def save_tuning_result(self) -> None:
        if not self._suggested:
            return
        document = copy.deepcopy(self.app.document)
        for key in ("psm", "threshold", "upscale", "sharpen_ladder"):
            if key in self._suggested:
                configio.set_in(document, ("ocr", key), self._suggested[key])
        base = self.app.config_path.parent if self.app.config_path else None
        try:
            configio.validate(document, base_dir=base)
        except Exception as exc:  # noqa: BLE001 - every failure is a message to show
            messagebox.showerror("GlassLinkXP",
                                 f"Those settings will not load:\n\n{exc}",
                                 parent=self.app.root)
            return
        if self.app.config_path is None:
            messagebox.showinfo(
                "GlassLinkXP",
                "There is no configuration file open yet. Make one under Settings › General, "
                "then run tuning again.",
                parent=self.app.root,
            )
            return
        try:
            backup = configio.save(self.app.config_path, document)
        except configio.ConfigIoError as exc:
            self.app.set_status(str(exc), "error")
            return
        self.app.document = document
        self.app.notify_config_changed()
        self.app.set_status(
            "Saved the suggested OCR settings"
            + (f" (previous version kept as {backup.name})" if backup else "")
            + ". Monitoring restarted with them."
        )


# ---------------------------------------------------------------------------
# Colours
# ---------------------------------------------------------------------------


class ColorsTab(Tab):
    """Measure the softkey background colours and check the thresholds."""

    tab_title = "Colours"
    section = "diagnostics"

    def __init__(self, app) -> None:
        super().__init__(app)
        controls = ttk.Frame(self)
        controls.pack(fill="x")
        ttk.Button(controls, text="Measure colours", width=16,
                   command=self.measure).pack(side="left")
        ttk.Button(controls, text="Colour settings", width=16,
                   command=self._go_to_settings).pack(side="left", padx=6)

        help_label(
            self,
            "The four background states -- normal, selected, caution, warning -- are "
            "published next to each label so a button can show them. The thresholds that "
            "tell them apart shipped as plausible guesses: nobody who wrote them had ever "
            "seen an X-Plane frame. This is the measurement that replaces the guess, so "
            "run it against your own display with one softkey selected, and if a cell is "
            "named wrong, move the threshold that misfired.",
            width=900,
        ).pack(anchor="w", pady=(6, 8))

        columns = ("display", "cell", "bgr", "hsv", "name")
        self.tree = ttk.Treeview(self, columns=columns, show="headings", height=13)
        for name, heading, width in (
            ("display", "Display", 90), ("cell", "Cell", 60),
            ("bgr", "Blue / Green / Red", 190), ("hsv", "Hue / Sat / Value", 190),
            ("name", "Read as", 120),
        ):
            self.tree.heading(name, text=heading)
            self.tree.column(name, width=width, anchor="w")
        for value, name in BACKGROUND_NAMES.items():
            background, foreground = CELL_COLORS.get(value, CELL_COLORS[BLACK])
            self.tree.tag_configure(name, background=background, foreground=foreground)
        self.tree.pack(fill="both", expand=True)

        self.output = OutputPane(self, height=10)
        self.output.pack(fill="both", expand=True, pady=(10, 0))

    def measure(self) -> None:
        self.tree.delete(*self.tree.get_children())
        self.app.run_task(commands.DUMP_COLORS, {}, self.output, on_finish=self._parse)

    def _parse(self, code: int, lines: list[str]) -> None:
        if code != 0:
            return
        measured = parse_colors(lines)
        rows = len(measured)
        for row in measured:
            self.tree.insert("", "end", tags=(row.name,), values=(
                row.display, row.cell,
                " / ".join(str(v) for v in row.bgr),
                " / ".join(str(v) for v in row.hsv),
                row.name,
            ))
        self.app.set_status(
            f"{rows} cell(s) measured. A cell named wrongly means a threshold to move, "
            "not an OCR problem." if rows else "Nothing was measured.",
            "info" if rows else "warning",
        )

    def _go_to_settings(self) -> None:
        self.app.select_tab(tab_index("SettingsTab"))
        self.app.set_status("The colour thresholds are under Reading and colour.")


# ---------------------------------------------------------------------------
# shared: resolving the files the config points at
# ---------------------------------------------------------------------------


def config_path_setting(app, key: str) -> Path:
    """The file ``ocr.<key>`` points at, resolved the way the daemon resolves it.

    ``load_config`` treats a relative path in the config as relative to the
    config file, not to the working directory, and the GUI has to agree with
    it -- otherwise the vocabulary the user edits here is not the one the
    daemon reads.
    """
    from ..config import OcrConfig  # noqa: PLC0415 - only needed for the default

    raw = configio.get_in(app.document, ("ocr", key)) or getattr(OcrConfig(), key)
    path = Path(str(raw))
    if not path.is_absolute() and app.config_path is not None:
        path = (app.config_path.parent / path).resolve()
    return path


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------


class PagesTab(Tab):
    """Teach the daemon which softkey pages exist."""

    tab_title = "Pages"
    section = "diagnostics"

    def __init__(self, app) -> None:
        super().__init__(app)
        self.display = tk.StringVar(value="")
        self.page_name = tk.StringVar(value="")
        self._block: list[str] = []

        help_label(
            self,
            "Reading a ten-pixel digit is hard. Recognising which softkey page is showing, "
            "from the labels that did read cleanly, is easy -- and once the page is known, "
            "the hard cells can simply be looked up instead of guessed at. This tool "
            "builds that knowledge from your own display.",
            width=900,
        ).pack(anchor="w", pady=(0, 10))

        # -- screen template --------------------------------------------------
        template = ttk.LabelFrame(self, text="  Record a page  ", padding=PAD)
        template.pack(fill="x")
        row = ttk.Frame(template)
        row.pack(fill="x")
        ttk.Label(row, text="Display").pack(side="left")
        self.display_box = ttk.Combobox(row, textvariable=self.display, state="readonly", width=8)
        self.display_box.pack(side="left", padx=(4, 16))
        ttk.Label(row, text="Call this page").pack(side="left")
        ttk.Entry(row, textvariable=self.page_name, width=22).pack(side="left", padx=4)
        ttk.Button(row, text="Read it", width=10, command=self.read_page).pack(side="left", padx=8)
        self.append_button = ttk.Button(row, text="Add it to the pages file", state="disabled",
                                        command=self.append_page)
        self.append_button.pack(side="left")
        help_label(
            template,
            "Put the softkey page you want to record on screen, give it a name, and read "
            "it. The cells that read confidently become the ones that identify the page; "
            "anything read below the confidence floor is listed for you to correct first. "
            "Check the block before adding it -- a wrong label recorded here would be "
            "filled into every later frame that matches this page.",
            width=880,
        ).pack(anchor="w", pady=(6, 0))

        self.output = OutputPane(self, height=14)
        self.output.pack(fill="both", expand=True, pady=(10, 0))
        app.on_config_changed(self.refresh)

    def refresh(self) -> None:
        keys = self.app.display_keys()
        self.display_box.configure(values=keys)
        if self.display.get() not in keys:
            self.display.set(keys[0] if keys else "")

    def read_page(self) -> None:
        name = self.page_name.get().strip()
        if not name:
            self.app.set_status("Give the page a name first.", "warning")
            return
        self._block = []
        self.append_button.configure(state="disabled")
        self.app.run_task(
            commands.SCREEN_TEMPLATE,
            {"display": self.display.get(), "name": name},
            self.output, on_finish=self._captured,
        )

    def _captured(self, code: int, lines: list[str]) -> None:
        if code != 0:
            return
        block = parse_screen_block(lines)
        self._block = block
        if block:
            self.append_button.configure(state="normal")
            self.app.set_status(
                "Page read. Check the block above -- especially any cell it flagged -- "
                "then add it to the pages file."
            )

    def append_page(self) -> None:
        if not self._block:
            return
        path = config_path_setting(self.app, "screens_file")
        if not messagebox.askokcancel(
            "GlassLinkXP",
            f"Add this page to\n{path}\n\nAnything the command flagged as unsure is added "
            "as a comment, not as a label. You can edit the file afterwards.",
            parent=self.app.root,
        ):
            return
        try:
            with path.open("a", encoding="utf-8") as handle:
                handle.write("\n" + "\n".join(self._block) + "\n")
        except OSError as exc:
            self.app.set_status(f"Could not write {path}: {exc}", "error")
            return
        self.append_button.configure(state="disabled")
        self.app.set_status(f"Added to {path.name}.")


# ---------------------------------------------------------------------------
# Aircraft
# ---------------------------------------------------------------------------


#: Put before the profile the running daemon has selected. Plain ASCII: a
#: Treeview draws its text in the platform's default font, and an arrow glyph
#: that font lacks came out as a blank under Xvfb.
ACTIVE_MARK = "> "

#: When a saved profile takes effect, said after every save that writes one.
#: The daemon re-reads the folder within one identity poll of a file in it
#: changing, so there is no need to reload the aircraft or restart.
PROFILE_PICKED_UP = ("A running daemon picks up the change within a few seconds; "
                     "otherwise it is read when monitoring starts.")


class AircraftTab(Tab):
    """Per-aircraft profiles: which exist, which one is in use, and editing one.

    A profile is a hand-written, commented file, so it is edited here as text
    -- like the vocabulary -- and checked with the daemon's own parser, not
    turned into a form that would rewrite it. The two changes the window makes
    for you (switching one on or off, and the NAV/COM tab's boxes) go through
    ``profileio``, which keeps every comment.

    Which profile the *running* daemon picked comes from its own log line,
    through the app's ``daemon_status`` -- the Monitor tab owns that output, as it
    owns the board rows. What X-Plane has loaded right now, when nothing is
    running, comes from ``profiles --live``, spawned.
    """

    tab_title = "Profiles"
    section = "aircraft"

    def __init__(self, app) -> None:
        super().__init__(app)
        self.icao = tk.StringVar(value="")
        self.acf = tk.StringVar(value="")
        self.page_display = tk.StringVar(value="")
        self.page_name = tk.StringVar(value="")
        self.live_text = tk.StringVar(value="")
        self.path_text = tk.StringVar(value="No profile open.")
        self._found = None
        #: The profile open in the editor: its key, the file it was read
        #: from, and its text as last read or saved -- which is what both
        #: "unsaved" and "changed on disk since" are measured against.
        #: The path is kept rather than looked up by key again: after a
        #: rename, or a change of profiles folder, the key would name a
        #: different file or none, and Save would write over the wrong one.
        self._key: str | None = None
        self._path: Path | None = None
        self._loaded_text = ""
        self._paths: dict[str, Path] = {}
        #: What was last said about the open file having moved, so a refresh
        #: does not say it again every time.
        self._moved_note = ""

        top = ttk.Frame(self)
        top.pack(fill="x")
        ttk.Label(top, text="In use now:", foreground=HELP_COLOR).pack(side="left")
        ttk.Label(top, textvariable=self.live_text).pack(side="left", padx=(4, 0))
        ttk.Button(top, text="Open folder", width=12,
                   command=self._open_folder).pack(side="right")
        ttk.Button(top, text="Reload", width=9, command=self.refresh).pack(side="right",
                                                                          padx=(0, 6))

        panes = ttk.PanedWindow(self, orient="horizontal")
        panes.pack(fill="both", expand=True, pady=(6, 0))
        left = ttk.Frame(panes)
        right = ttk.Frame(panes, padding=(PAD, 0, 0, 0))
        panes.add(left, weight=1)
        panes.add(right, weight=1)

        # -- the list ----------------------------------------------------------
        holder = ttk.Frame(left)
        holder.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(holder, columns=("icao", "acf", "pages", "radios", "on"),
                                 show="tree headings", height=5, selectmode="browse")
        for column, title, width in (("#0", "Profile", 112), ("icao", "ICAO", 50),
                                     ("acf", ".acf", 90), ("pages", "Pages", 44),
                                     ("radios", "NAV/COM", 72), ("on", "On", 34)):
            self.tree.heading(column, text=title, anchor="w")
            self.tree.column(column, width=width, minwidth=30, stretch=column == "acf",
                             anchor="w")
        self.tree.tag_configure("error", foreground=theme.ERROR)
        self.tree.tag_configure("off", foreground=HELP_COLOR)
        self.tree.tag_configure("active", foreground=theme.OK)
        scroll = ttk.Scrollbar(holder, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._selected())

        under = ttk.Frame(left)
        under.pack(fill="x", pady=(4, 0))
        self.toggle_button = ttk.Button(under, text="Switch off", width=11,
                                        command=self.toggle_enabled, state="disabled")
        self.toggle_button.pack(side="left")
        ttk.Button(under, text="Draw its NAV/COM boxes", command=self._to_radios).pack(
            side="left", padx=(6, 0))

        new = ttk.LabelFrame(left, text="  New profile  ", padding=(PAD, 2, PAD, PAD))
        new.pack(fill="x", pady=(6, 0))
        ttk.Label(new, text="ICAO").grid(row=0, column=0, sticky="w")
        ttk.Entry(new, textvariable=self.icao, width=8).grid(row=0, column=1, sticky="w",
                                                             padx=(4, 10))
        ttk.Label(new, text=".acf").grid(row=0, column=2, sticky="w")
        ttk.Entry(new, textvariable=self.acf, width=20).grid(row=0, column=3, sticky="ew",
                                                             padx=(4, 0))
        new.columnconfigure(3, weight=1)
        buttons = ttk.Frame(new)
        buttons.grid(row=1, column=0, columnspan=4, sticky="w", pady=(4, 0))
        ttk.Button(buttons, text="Ask X-Plane", command=self.ask_xplane).pack(side="left")
        ttk.Button(buttons, text="Which profile?", command=self.which_profile).pack(
            side="left", padx=(4, 0))
        ttk.Button(buttons, text="Create", command=self.create).pack(side="left", padx=(4, 0))

        # -- the editor --------------------------------------------------------
        ttk.Label(right, textvariable=self.path_text, foreground=HELP_COLOR).pack(anchor="w")
        text_holder = ttk.Frame(right)
        text_holder.pack(fill="both", expand=True, pady=(2, 0))
        self.text = tk.Text(text_holder, wrap="none", undo=True, relief="solid",
                            borderwidth=1, padx=6, pady=4, height=8, width=50)
        text_scroll = ttk.Scrollbar(text_holder, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=text_scroll.set)
        self.text.pack(side="left", fill="both", expand=True)
        text_scroll.pack(side="right", fill="y")

        edit = ttk.Frame(right)
        edit.pack(fill="x", pady=(4, 0))
        ttk.Button(edit, text="Validate", width=9, command=self.validate).pack(side="left")
        ttk.Button(edit, text="Save", width=8, command=self.save).pack(side="left", padx=(4, 0))
        ttk.Button(edit, text="Revert", width=8, command=self.revert).pack(side="left",
                                                                         padx=(4, 0))
        self.check_label = ttk.Label(right, text="", foreground=HELP_COLOR, wraplength=420,
                                     justify="left")
        self.check_label.pack(anchor="w", pady=(2, 0))

        record = ttk.Frame(right)
        record.pack(fill="x", pady=(4, 0))
        ttk.Label(record, text="Record a page:").pack(side="left")
        self.page_display_box = ttk.Combobox(record, textvariable=self.page_display,
                                             state="readonly", width=6)
        self.page_display_box.pack(side="left", padx=(4, 0))
        ttk.Entry(record, textvariable=self.page_name, width=12).pack(side="left", padx=(4, 0))
        ttk.Button(record, text="Read it in", command=self.record_page).pack(side="left",
                                                                           padx=(4, 0))

        self.output = OutputPane(self, height=4)
        self.output.pack(fill="both", expand=False, pady=(6, 0))

        app.on_config_changed(self.refresh)
        app.on_profiles_changed(self._profiles_changed)
        app.on_daemon_status(self._show_live)

    # -- the folder and the list ---------------------------------------------

    def folder(self) -> Path:
        return profileio.folder(self.app.document, self.app.config_path)

    def refresh(self) -> None:
        keys = self.app.display_keys()
        self.page_display_box.configure(values=keys)
        if self.page_display.get() not in keys:
            self.page_display.set(keys[-1] if keys else "")
        self._fill_list()
        self._follow_open_file()
        self._show_live()

    def _profiles_changed(self) -> None:
        """Another tab saved a profile: re-list, and re-read the open one if
        it has no edits of its own here to lose."""
        self._fill_list()
        self._follow_open_file()

    def _where_it_went(self) -> str:
        """Why the open file is no longer the one the daemon reads, or ""."""
        path = self._path
        if path is None:
            return ""
        if not path.is_file():
            return "no longer exists -- it was renamed or deleted"
        try:
            moved = path.parent.resolve() != self.folder().resolve()
        except OSError:
            moved = path.parent != self.folder()
        if moved:
            return f"is not in the profiles folder the configuration names now ({self.folder()})"
        return ""

    def _follow_open_file(self) -> None:
        """Re-read the open profile from where it was opened, if it is still
        there and has no edits here to lose; say so if it is not there."""
        if self._key is None or self._path is None:
            return
        gone = self._where_it_went()
        if gone:
            self.path_text.set(f"{self._path} -- {gone}")
            if gone != self._moved_note:
                self._moved_note = gone
                self.app.set_status(
                    f"{self._path.name} {gone}. It is still in the editor; Save asks "
                    "before writing it back there.", "warning")
            return
        self._moved_note = ""
        if not self.unsaved():
            self._open_path(self._key, self._path)
        else:
            self.path_text.set(str(self._path))

    def _fill_list(self) -> None:
        folder = self.folder()
        self._found = profileio.list_profiles(folder, self.app.display_keys())
        self._paths = {p.key: p.path for p in self._found.profiles}
        for path, _reason in self._found.errors:
            self._paths[path.stem] = path
        selected = self._key
        self.tree.delete(*self.tree.get_children())
        active = self._active_key()
        for profile in self._found.profiles:
            radios = ("default" if profile.radios is None
                      else "none" if not profile.radios
                      else ", ".join(sorted({r.box.upper() for r in profile.radios})))
            pages = str(len(profile.screens)) + ("+" if profile.include_default_screens else "")
            tags = ["active"] if profile.key == active else []
            if not profile.enabled:
                tags.append("off")
            self.tree.insert("", "end", iid=profile.key,
                             text=(ACTIVE_MARK if profile.key == active else "") + profile.key,
                             values=(", ".join(profile.icao) or "-",
                                     ", ".join(profile.acf) or "-", pages, radios,
                                     "yes" if profile.enabled else "no"),
                             tags=tags)
        for path, _reason in self._found.errors:
            self.tree.insert("", "end", iid=path.stem, text=path.stem,
                             values=("", "not loaded", "", "", ""), tags=("error",))
        if not self.tree.get_children():
            self.path_text.set(f"No profiles yet in {folder}. Make one below.")
        if (selected is not None and self.tree.exists(selected)
                and self._paths.get(selected) == self._path):
            self.tree.selection_set(selected)

    def _active_key(self) -> str | None:
        current = self.app.daemon_status
        line = current.profile
        if not current.running or line is None:
            return None
        return line.profile

    def _show_live(self) -> None:
        current = self.app.daemon_status
        if current.running and current.profile is not None:
            self.live_text.set(current.aircraft_text())
        elif current.running:
            self.live_text.set("the daemon has not reported an aircraft yet")
        else:
            self.live_text.set("the daemon is not running -- Ask X-Plane below reads the "
                               "loaded aircraft")
        active = self._active_key()
        for iid in self.tree.get_children():
            tags = [t for t in self.tree.item(iid, "tags") if t != "active"]
            text = iid
            if iid == active:
                tags.append("active")
                text = ACTIVE_MARK + iid
            self.tree.item(iid, tags=tags, text=text)

    def _open_folder(self) -> None:
        folder = self.folder()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.app.set_status(f"Could not create {folder}: {exc}", "error")
            return
        error = open_folder(folder)
        if error:
            self.app.set_status(error, "error")

    # -- the editor ----------------------------------------------------------

    def unsaved(self) -> bool:
        return self._key is not None and self.text.get("1.0", "end-1c") != self._loaded_text

    def has_unsaved_edits_to(self, path: Path) -> bool:
        """The editor holds edits not yet saved to ``path`` -- which the
        NAV/COM tab asks before it writes the same file."""
        if not self.unsaved() or self._path is None:
            return False
        try:
            return self._path.resolve() == Path(path).resolve()
        except OSError:
            return self._path == Path(path)

    def _discard_ok(self) -> bool:
        """True if there are no unsaved edits, or the user agreed to lose them."""
        return not self.unsaved() or messagebox.askyesno(
            "GlassLinkXP",
            f"Discard your unsaved changes to {self._path.name if self._path else self._key}?",
            parent=self.app.root, default="no",
        )

    def _selected(self) -> None:
        chosen = self.tree.selection()
        if not chosen or (chosen[0] == self._key
                          and self._paths.get(chosen[0]) == self._path):
            return
        if not self._discard_ok():
            if self._key is not None and self.tree.exists(self._key) \
                    and self._paths.get(self._key) == self._path:
                self.tree.selection_set(self._key)
            else:
                self.tree.selection_remove(*chosen)
            return
        self._open(chosen[0])

    def _open(self, key: str) -> None:
        path = self._paths.get(key)
        if path is None:
            return
        self._open_path(key, path)

    def _open_path(self, key: str, path: Path) -> None:
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, ValueError) as exc:
            self.app.set_status(f"Could not read {path}: {exc}", "error")
            return
        self._key = key
        self._path = path
        self._moved_note = ""
        self._loaded_text = text
        self.text.delete("1.0", "end")
        self.text.insert("1.0", text)
        self.text.edit_reset()
        self.path_text.set(str(path))
        self._show_check(profileio.check_text(text, path, self.app.display_keys()))
        profile = next((p for p in self._found.profiles if p.path == path), None) \
            if self._found else None
        self.toggle_button.configure(
            state="normal" if profile is not None else "disabled",
            text="Switch on" if profile is not None and not profile.enabled else "Switch off")

    def _show_check(self, result: profileio.Check) -> None:
        if not result.ok:
            text, colour = f"Will not load: {result.error}", theme.ERROR
        else:
            profile = result.profile
            pages = f"{len(profile.screens)} page(s)" + (
                " + the default pages" if profile.include_default_screens else "")
            radios = ("config.toml's NAV/COM boxes" if profile.radios is None
                      else "no NAV/COM boxes" if not profile.radios
                      else "NAV/COM: " + ", ".join(f"{r.box} on {r.display}"
                                                   for r in profile.radios))
            state = "" if profile.enabled else " Switched off."
            text, colour = f"Loads: {profile.name}, {pages}, {radios}.{state}", theme.OK
        if result.warnings:
            text += " Ignored: " + "; ".join(result.warnings)
            colour = WARN_COLOR if result.ok else colour
        self.check_label.configure(text=text, foreground=colour)

    def _current_path(self) -> Path | None:
        """The file the editor was opened from -- never looked up again by key."""
        if self._key is None or self._path is None:
            self.app.set_status("Pick a profile from the list first.", "warning")
            return None
        return self._path

    def validate(self) -> profileio.Check | None:
        path = self._current_path()
        if path is None:
            return None
        result = profileio.check_text(self.text.get("1.0", "end-1c"), path,
                                      self.app.display_keys())
        self._show_check(result)
        self.app.set_status("The profile loads." if result.ok
                            else f"The daemon would skip this profile: {result.error}",
                            "info" if result.ok else "error")
        return result

    def save(self) -> None:
        path = self._current_path()
        if path is None:
            return
        gone = self._where_it_went()
        if gone and not messagebox.askokcancel(
            "GlassLinkXP",
            f"{path.name} {gone}.\n\nSave the text here to {path} anyway?",
            parent=self.app.root, icon="warning", default="cancel",
        ):
            return
        if not gone and not self._disk_still_matches(path):
            return
        text = self.text.get("1.0", "end-1c")
        if not text.endswith("\n"):
            text += "\n"
        result = profileio.check_text(text, path, self.app.display_keys())
        self._show_check(result)
        if not result.ok and not messagebox.askokcancel(
            "GlassLinkXP",
            f"The daemon would skip this profile:\n\n{result.error}\n\n"
            "Save it anyway? (Every other profile still loads.)",
            parent=self.app.root, icon="warning", default="cancel",
        ):
            return
        try:
            backup = configio.save_text(path, text)
        except configio.ConfigIoError as exc:
            messagebox.showerror("GlassLinkXP", str(exc), parent=self.app.root)
            return
        self._loaded_text = text
        self._moved_note = ""
        self.text.delete("1.0", "end")
        self.text.insert("1.0", text)
        self.app.notify_profiles_changed()
        self.app.set_status(
            f"Saved {path.name}" + (f" (previous version kept as {backup.name})" if backup
                                   else "")
            + f". {PROFILE_PICKED_UP}")

    def _disk_still_matches(self, path: Path) -> bool:
        """True to go on saving. If the file changed on disk since it was
        opened here, the user chooses: overwrite, reload, or neither.

        The editor's text is the whole file, so saving it over a file that
        somebody else has written since -- the NAV/COM tab saving boxes into
        this same profile is the easy way -- would silently put back the old
        version of whatever they changed.
        """
        try:
            on_disk = path.read_text(encoding="utf-8-sig")
        except (OSError, ValueError):
            return True  # gone, or unreadable: the write says what is wrong
        if on_disk == self._loaded_text:
            return True
        answer = messagebox.askyesnocancel(
            "GlassLinkXP",
            f"{path.name} has changed on disk since it was opened here -- the NAV/COM "
            "tab, or another editor, has saved to it.\n\n"
            "Yes: overwrite it with the text here (what was saved there is lost).\n"
            "No: reload it, discarding your edits here.\n"
            "Cancel: do neither.",
            parent=self.app.root, icon="warning", default="cancel",
        )
        if answer is None:
            return False
        if answer is False:
            self._open_path(self._key or path.stem, path)
            self.app.set_status(f"Reloaded {path.name} from disk; your edits were discarded.")
            return False
        return True

    def revert(self) -> None:
        if self._key is not None:
            self._open(self._key)

    def toggle_enabled(self) -> None:
        path = self._current_path()
        if path is None:
            return
        if self.unsaved():
            self.app.set_status("Save or revert your edits first.", "warning")
            return
        gone = self._where_it_went()
        if gone:
            self.app.set_status(f"{path.name} {gone}; press Reload and open it again.",
                                "warning")
            return
        profile = next((p for p in self._found.profiles if p.path == path), None) \
            if self._found else None
        if profile is None:
            return
        try:
            text = profileio.set_enabled(path.read_text(encoding="utf-8-sig"), not profile.enabled)
            configio.save_text(path, text, backup=False)
        except (OSError, ValueError, ProfileError, configio.ConfigIoError) as exc:
            self.app.set_status(f"Could not change {path.name}: {exc}", "error")
            return
        self.app.notify_profiles_changed()
        self._open_path(self._key, path)
        self.app.set_status(
            f"{path.name} switched {'on' if not profile.enabled else 'off'}. "
            + PROFILE_PICKED_UP)

    def _to_radios(self) -> None:
        gone = self._where_it_went() if self._key is not None else ""
        if gone:
            self.app.set_status(f"{self._path.name} {gone}; press Reload and open the "
                                "profile again.", "warning")
            return
        tab = tab_widget(self.app, "RadiosTab")
        tab.select_target(self._key)
        self.app.select_tab(tab_index("RadiosTab"))

    # -- a new profile -------------------------------------------------------

    def ask_xplane(self) -> None:
        self.app.run_task(commands.PROFILES, {"live": True}, self.output,
                          on_finish=self._asked)

    def _asked(self, _code: int, lines: list[str]) -> None:
        # Whatever the exit code: it is 1 when some *other* profile failed to
        # load, and the aircraft line is printed all the same.
        for line in lines:
            parsed = parse_profile_line(line)
            if parsed is not None and (parsed.icao or parsed.acf):
                self.icao.set(parsed.icao)
                self.acf.set(parsed.acf)
                which = (f"profile '{parsed.profile}' already matches it"
                         if parsed.profile else "no profile matches it yet")
                self.app.set_status(f"X-Plane has {parsed.icao or '?'} "
                                    f"({parsed.acf or 'no .acf name'}) loaded; {which}.")
                return
        self.app.set_status("X-Plane did not say which aircraft is loaded -- is it running, "
                            "with the GlassLinkXP plugin? The output says more.", "warning")

    def which_profile(self) -> None:
        if not (self.icao.get().strip() or self.acf.get().strip()):
            self.app.set_status("Type an ICAO code or an .acf name first.", "warning")
            return
        self.app.run_task(commands.PROFILES,
                          {"icao": self.icao.get().strip(), "acf": self.acf.get().strip()},
                          self.output, on_finish=self._answered)

    def _answered(self, _code: int, lines: list[str]) -> None:
        for line in lines:
            parsed = parse_profile_line(line)
            if parsed is not None:
                self.app.set_status(line.strip())
                return

    def create(self) -> None:
        icao, acf = self.icao.get().strip(), self.acf.get().strip()
        try:
            text = profileio.new_profile_text(icao, acf)
        except ProfileError as exc:
            self.app.set_status(str(exc), "warning")
            return
        # The new file opens in the editor, so whatever is there now goes --
        # asked first, as choosing another profile from the list asks.
        if not self._discard_ok():
            return
        folder = self.folder()
        key = profileio.suggest_key(icao, acf, self._paths)
        path = profileio.path_for(folder, key)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            with path.open("x", encoding="utf-8") as handle:
                handle.write(text)
        except OSError as exc:
            self.app.set_status(f"Could not create {path}: {exc}", "error")
            return
        self._key = None
        self._path = None
        self.app.notify_profiles_changed()
        self._fill_list()
        self._open_path(key, path)
        if self.tree.exists(key):
            self.tree.selection_set(key)
        self.app.set_status(
            f"Created {path.name}. Record its softkey pages below, and draw its NAV/COM "
            f"boxes if they differ from the default. {PROFILE_PICKED_UP}")

    # -- recording a page ----------------------------------------------------

    def record_page(self) -> None:
        if self._current_path() is None:
            return
        name = self.page_name.get().strip()
        if not name:
            self.app.set_status("Give the page a name first, e.g. mfd-main.", "warning")
            return
        # Which profile the page is for is decided now, not when it lands:
        # screen-template takes a while, and the editor may have moved on to
        # another profile by the time it finishes.
        target = self._path
        self.app.run_task(
            commands.SCREEN_TEMPLATE, {"display": self.page_display.get(), "name": name},
            self.output, on_finish=lambda code, lines: self._recorded(code, lines, target))

    def _recorded(self, code: int, lines: list[str], target: Path | None = None) -> None:
        block = parse_screen_block(lines)
        if code != 0 or not block:
            return
        if target is not None and target != self._path:
            self.app.set_status(
                f"The page was read for {target.name}, which is no longer open, so it was "
                "not added anywhere. Its block is in the output below: open "
                f"{target.name} and read it in again, or copy it from there.", "warning")
            return
        self.add_block(block)

    def add_block(self, block: list[str]) -> None:
        """Append a recorded ``[[screen]]`` block to the editor -- not to the
        file: it is read off a display and may be wrong, and Save is where a
        person decides it is right."""
        current = self.text.get("1.0", "end-1c").rstrip("\n")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", current + "\n\n" + "\n".join(block) + "\n")
        self.text.see("end")
        self.validate()
        self.app.set_status(
            "The page is in the editor, not saved. Check its labels -- especially any it "
            "flagged -- then Save.")


# ---------------------------------------------------------------------------
# Vocabulary
# ---------------------------------------------------------------------------


class VocabularyTab(Tab):
    """Edit labels.txt -- the list of labels a reading is corrected to."""

    tab_title = "Vocabulary"
    section = "settings"

    def __init__(self, app) -> None:
        super().__init__(app)
        self.path_text = tk.StringVar(value="")

        controls = ttk.Frame(self)
        controls.pack(fill="x")
        ttk.Button(controls, text="Save", width=9, command=self.save).pack(side="left")
        ttk.Button(controls, text="Reload", width=9, command=self.reload).pack(side="left", padx=6)
        ttk.Label(controls, textvariable=self.path_text, foreground=HELP_COLOR).pack(
            side="left", padx=(12, 0)
        )

        help_label(
            self,
            "Every reading is compared against this list and snapped to the closest entry, "
            "which is what turns a misread lNSET into INSET. It is aircraft and version "
            "dependent, so add anything your G1000 shows that is missing -- a label that "
            "is not in here is passed through exactly as it was read rather than being "
            "forced onto the wrong entry. One label per line; lines starting with # are "
            "comments. Saving restarts monitoring with it.",
            width=900,
        ).pack(anchor="w", pady=(6, 8))

        holder = ttk.Frame(self)
        holder.pack(fill="both", expand=True)
        self.text = tk.Text(holder, wrap="none", undo=True, relief="solid", borderwidth=1,
                            padx=6, pady=4)
        scroll = ttk.Scrollbar(holder, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=scroll.set)
        self.text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        app.on_config_changed(self.reload)

    def _path(self) -> Path:
        return config_path_setting(self.app, "labels_file")

    def reload(self) -> None:
        path = self._path()
        self.path_text.set(str(path))
        self.text.delete("1.0", "end")
        try:
            self.text.insert("1.0", path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            # ValueError covers UnicodeDecodeError: a file that is not UTF-8
            # is a thing to say in the pane, not an exception into Tk.
            self.text.insert("1.0", f"# could not read {path}: {exc}\n")
        self.text.edit_reset()

    def save(self) -> None:
        path = self._path()
        content = self.text.get("1.0", "end-1c")
        if not content.endswith("\n"):
            content += "\n"
        try:
            path.write_text(content, encoding="utf-8")
        except OSError as exc:
            self.app.set_status(f"Could not write {path}: {exc}", "error")
            return
        # The vocabulary is read when the daemon starts, like the
        # configuration, so a saved one means starting it again.
        if self.app.daemon.is_running:
            self.app.restart_daemon()
        self.app.set_status(f"Saved {path.name}.")


# ---------------------------------------------------------------------------
# General settings
# ---------------------------------------------------------------------------


class GeneralTab(Tab):
    """The settings somebody changes: publishing, the window, the file.

    Everything else is under All settings. These are here because they
    decide what the daemon does or when it runs, and each change that does
    restarts it -- the flags are fixed on its command line when it starts.
    """

    tab_title = "General"
    section = "settings"

    def __init__(self, app) -> None:
        super().__init__(app)
        self.rate = tk.StringVar(value="")

        running = card(self)
        ttk.Label(running, text="Running", style="Heading.TLabel").grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))
        self.publish_box = ttk.Checkbutton(
            running, text="Publish labels to X-Plane", style="Switch.TCheckbutton",
            variable=app.publish, command=self._restart_for_flag)
        self.publish_box.grid(row=1, column=0, sticky="w", pady=3)
        ttk.Label(running, text="Off: read and show the labels, send nothing",
                  style="Muted.TLabel").grid(row=1, column=1, sticky="w", padx=(16, 0))
        ttk.Label(running, text="Update rate (Hz)").grid(row=2, column=0, sticky="w", pady=3)
        rate = ttk.Frame(running)
        rate.grid(row=2, column=1, sticky="w", padx=(16, 0))
        ttk.Entry(rate, textvariable=self.rate, width=7).pack(side="left")
        ttk.Button(rate, text="Save", command=self.save_rate).pack(side="left", padx=(6, 0))

        background = card(self)
        ttk.Label(background, text="In the background", style="Heading.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
        #: Not a preference: whether this is on is read back from the
        #: registry every time (see autostart.py), and this variable only
        #: mirrors it.
        self.autostart = tk.BooleanVar(value=False)
        self.autostart_box = ttk.Checkbutton(
            background, text="Start with Windows, in the tray", style="Switch.TCheckbutton",
            variable=self.autostart, command=self._autostart_toggled)
        self.autostart_box.grid(row=1, column=0, sticky="w", pady=3)
        self.autostart_fix = ttk.Button(background, text="Point it at this install",
                                        command=self._autostart_fix)
        self.close_to_tray_box = ttk.Checkbutton(
            background, text="Close to the tray", style="Switch.TCheckbutton",
            variable=app.close_to_tray, command=self.app.save_prefs)
        self.close_to_tray_box.grid(row=2, column=0, sticky="w", pady=3)
        self.autostart_note = ttk.Label(background, text="", style="Muted.TLabel",
                                        wraplength=760, justify="left")
        if app.tray is None:
            self.close_to_tray_box.configure(state="disabled")

        files = card(self)
        ttk.Label(files, text="Files", style="Heading.TLabel").grid(
            row=0, column=0, columnspan=4, sticky="w", pady=(0, 6))
        ttk.Label(files, text="Configuration").grid(row=1, column=0, sticky="w", pady=3)
        ttk.Label(files, textvariable=app.config_display, style="Muted.TLabel").grid(
            row=1, column=1, sticky="w", padx=(16, 0))
        ttk.Button(files, text="Open…", command=app.choose_config).grid(
            row=1, column=2, sticky="e", padx=(8, 0))
        ttk.Button(files, text="New…", command=app.new_config).grid(
            row=1, column=3, sticky="e", padx=(6, 0))
        files.columnconfigure(1, weight=1)

        developer = card(self)
        ttk.Label(developer, text="Developer", style="Heading.TLabel").grid(
            row=0, column=0, columnspan=4, sticky="w", pady=(0, 6))
        ttk.Label(developer, text="Read saved frames").grid(row=1, column=0, sticky="w", pady=3)
        self.image_entry = HintEntry(developer, hint="live capture",
                                     textvariable=app.image_source, width=44)
        self.image_entry.grid(row=1, column=1, sticky="we", padx=(16, 0))
        self.image_entry.bind("<FocusOut>", lambda _e: self._image_changed(), add="+")
        self.image_entry.bind("<Return>", lambda _e: self._image_changed(), add="+")
        ttk.Button(developer, text="File…", command=self._choose_image_file).grid(
            row=1, column=2, sticky="e", padx=(8, 0))
        ttk.Button(developer, text="Folder…", command=self._choose_image_dir).grid(
            row=1, column=3, sticky="e", padx=(6, 0))
        ttk.Checkbutton(developer, text="Debug output", style="Switch.TCheckbutton",
                        variable=app.verbose, command=self._restart_for_flag).grid(
            row=2, column=0, sticky="w", pady=3)
        developer.columnconfigure(1, weight=1)
        self._image_running = app.image_source.get().strip()

        app.on_config_changed(self.refresh)
        app.on_config_changed(self.refresh_autostart)

    def refresh(self) -> None:
        rate = configio.get_in(self.app.document, ("app", "loop_hz"), None)
        if rate is None:
            from ..config import AppConfig  # noqa: PLC0415 - only needed for the default

            rate = AppConfig().loop_hz
        self.rate.set(f"{float(rate):g}")

    # -- what the daemon is started with --------------------------------------

    def _restart_for_flag(self) -> None:
        """A flag on the daemon's command line changed: start it again."""
        self.app.save_prefs()
        if self.app.daemon.is_running:
            self.app.restart_daemon()

    def _image_changed(self) -> None:
        current = self.app.image_source.get().strip()
        if current == self._image_running:
            return
        self._image_running = current
        self._restart_for_flag()

    def _choose_image_file(self) -> None:
        self.app.choose_image_file()
        self._image_changed()

    def _choose_image_dir(self) -> None:
        self.app.choose_image_dir()
        self._image_changed()

    def save_rate(self) -> None:
        try:
            value = float(self.rate.get().strip())
        except ValueError:
            self.app.set_status("The update rate is a number of times a second.", "error")
            return
        if self.app.config_path is None:
            self.app.set_status("There is no configuration file open to save it in.",
                                "warning")
            return
        document = copy.deepcopy(self.app.document)
        document.setdefault("app", {})["loop_hz"] = value
        base = self.app.config_path.parent
        try:
            configio.validate(document, base_dir=base)
            configio.save(self.app.config_path, document)
        except Exception as exc:  # noqa: BLE001 - every failure is a message to show
            self.app.set_status(f"Not saved: {exc}", "error")
            return
        self.app.document = document
        self.app.notify_config_changed()
        self.app.set_status(f"Update rate saved: {value:g} Hz.")

    # -- start with Windows --------------------------------------------------

    def autostart_command(self) -> str:
        """What we would register for this install and the open config file."""
        return autostart.build_command(autostart.windowless_interpreter(),
                                       self.app.config_argument())

    def autostart_status(self) -> autostart.Status:
        return autostart.status(self.app.registry, self.autostart_command())

    def refresh_autostart(self) -> None:
        current = self.autostart_status()
        self.autostart.set(current.enabled)
        self.autostart_box.configure(
            state="disabled" if current.state == autostart.UNAVAILABLE else "normal")
        notes = []
        if current.state in (autostart.STALE, autostart.UNAVAILABLE):
            # ON and OFF are what the switch says; only these need words.
            notes.append(current.describe())
        if self.app.tray is None:
            notes.append("The tray icon is only used on Windows, so here closing the "
                         "window always quits.")
        self.autostart_note.configure(
            text=" ".join(notes),
            foreground=theme.WARN if current.state == autostart.STALE else theme.MUTED)
        if notes:
            self.autostart_note.grid(row=3, column=0, columnspan=2, sticky="w", pady=(4, 0))
        else:
            self.autostart_note.grid_remove()
        if current.state == autostart.STALE:
            self.autostart_fix.grid(row=1, column=1, sticky="w", padx=(12, 0))
        else:
            self.autostart_fix.grid_remove()

    def _autostart_toggled(self) -> None:
        registry = self.app.registry
        if registry is None:
            self.refresh_autostart()
            return
        try:
            if self.autostart.get():
                autostart.enable(registry, self.autostart_command())
                self.app.set_status("GlassLinkXP will start in the notification area when you "
                                    "log in.")
            else:
                autostart.disable(registry)
                self.app.set_status("GlassLinkXP will no longer start when you log in.")
        except OSError as exc:
            self.app.set_status(f"Could not change the startup entry: {exc}", "error")
        self.refresh_autostart()

    def _autostart_fix(self) -> None:
        self.autostart.set(True)
        self._autostart_toggled()


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


#: The Settings tab's inner pages, in order.
SETTINGS_PAGE_NAMES = ("Loop and displays", "Reading and colour", "Publishing")

#: Which page each group of settings is rendered on, and where it reads from
#: in the document. Declared rather than spelled out in the body of
#: :meth:`SettingsTab.refresh`, because the version that named each group in
#: code had a hole in exactly the shape this table closes: a group added to
#: ``schema.GROUPS`` and not added to the form was still *described* -- every
#: field had its help text, and the coverage test passed -- while being
#: nowhere in the window. That is how ``[window_management]`` arrived, and it
#: was noticed by looking at a screenshot rather than by anything failing.
#: ``tests/test_gui_schema.py`` now fails instead.
SETTINGS_PAGES: tuple[tuple[str, "schema.Group", tuple[str, ...]], ...] = (
    ("Loop and displays", schema.APP, ("app",)),
    ("Loop and displays", schema.WINDOW_MANAGEMENT, ("window_management",)),
    ("Reading and colour", schema.OCR, ("ocr",)),
    ("Reading and colour", schema.COLOR, ("color",)),
    ("Publishing", schema.PUBLISH, ("publish",)),
)

#: Rendered once per configured display instead of once, so they are not in
#: the table above: how many of them there are is a property of the config
#: rather than of the schema.
PER_DISPLAY_GROUPS = (schema.DISPLAY, schema.GEOMETRY)


class SettingsTab(Tab):
    """Every setting in the config file, as a form, generated from the schema.

    Laid out from :data:`SETTINGS_PAGES` and :data:`PER_DISPLAY_GROUPS` rather
    than by hand so that a setting added to the daemon cannot quietly fail to
    appear here -- see the coverage tests in ``tests/test_gui_schema.py``.
    """

    tab_title = "All settings"
    section = "settings"

    def __init__(self, app) -> None:
        super().__init__(app)
        #: (path in the document, setting, Tk variable)
        self._fields: list[tuple[tuple[str, ...], schema.Setting, tk.Variable]] = []
        self._raw_loaded = ""

        controls = ttk.Frame(self)
        controls.pack(fill="x")
        ttk.Button(controls, text="Save", width=9, command=self.save).pack(side="left")
        ttk.Button(controls, text="Undo changes", width=14, command=self.revert).pack(side="left", padx=6)
        ttk.Button(controls, text="Check", width=9, command=self.check).pack(side="left")
        help_label(
            controls,
            "Saving rewrites the whole file and keeps the previous version as .bak. "
            "Hand-written comments are not preserved by the form -- use the Raw file tab "
            "if you keep notes in there.",
            width=560,
        ).pack(side="left", padx=(12, 0))

        self.inner = ttk.Notebook(self, padding=(4, 6))
        self.inner.pack(fill="both", expand=True, pady=(8, 0))

        self._pages: dict[str, ScrollableFrame] = {}
        for name in SETTINGS_PAGE_NAMES:
            page = ScrollableFrame(self.inner)
            self.inner.add(page, text=f" {name} ")
            self._pages[name] = page

        raw_page = ttk.Frame(self.inner, padding=PAD)
        self.inner.add(raw_page, text=" Raw file ")
        help_label(
            raw_page,
            "The configuration file exactly as it is on disk. Saving from here writes your "
            "text through unchanged, comments and all -- it is only checked for being valid "
            "TOML first. config.example.toml carries the reasoning behind every default.",
            width=900,
        ).pack(anchor="w", pady=(0, 6))
        raw_controls = ttk.Frame(raw_page)
        raw_controls.pack(fill="x", pady=(0, 6))
        ttk.Button(raw_controls, text="Save this text", width=15,
                   command=self.save_raw).pack(side="left")
        ttk.Button(raw_controls, text="Reload from disk", width=17,
                   command=self.reload_raw).pack(side="left", padx=6)
        holder = ttk.Frame(raw_page)
        holder.pack(fill="both", expand=True)
        self.raw = tk.Text(holder, wrap="none", undo=True, relief="solid", borderwidth=1,
                           padx=6, pady=4)
        raw_scroll = ttk.Scrollbar(holder, orient="vertical", command=self.raw.yview)
        self.raw.configure(yscrollcommand=raw_scroll.set)
        self.raw.pack(side="left", fill="both", expand=True)
        raw_scroll.pack(side="right", fill="y")

        app.on_config_changed(self.refresh)

    # -- building the form ---------------------------------------------------

    def refresh(self) -> None:
        for page in self._pages.values():
            for child in page.body.winfo_children():
                child.destroy()
        self._fields = []

        for page_name, group, path in SETTINGS_PAGES:
            self._add_group(self._pages[page_name].body, group, path)

        # After the whole-config groups, because these pack in call order and
        # a display's own settings read as belonging under the loop's.
        first = self._pages["Loop and displays"].body
        for key in self.app.display_keys():
            self._add_group(first, schema.DISPLAY, ("display", key),
                            title=f"Display \"{key}\" -- window")
            self._add_group(first, schema.GEOMETRY, ("display", key, "geometry"),
                            title=f"Display \"{key}\" -- softkey strip position")
        self.reload_raw()

    def _add_group(self, parent: tk.Misc, group: schema.Group, path: tuple[str, ...],
                   title: str = "") -> None:
        frame = ttk.LabelFrame(parent, text=f"  {title or group.title}  ", padding=PAD)
        frame.pack(fill="x", expand=True, pady=(0, 10), padx=2)
        help_label(frame, group.blurb, width=820).pack(anchor="w", pady=(0, 8))
        # The fields go in a frame of their own: Tk refuses to manage one
        # container with both pack and grid, and the blurb above is packed.
        fields = ttk.Frame(frame)
        fields.pack(fill="x")
        fields.columnconfigure(1, weight=1)
        row = 0
        for setting in group.settings:
            row = self._add_field(fields, row, setting, (*path, setting.key),
                                  section=group.section)
        return None

    def _add_field(self, parent: tk.Misc, row: int, setting: schema.Setting,
                   path: tuple[str, ...], section: str = "") -> int:
        value = configio.get_in(self.app.document, path)
        if value is None and not setting.optional:
            value = self._default_for(path, setting)

        ttk.Label(parent, text=setting.label).grid(row=row, column=0, sticky="nw",
                                                   padx=(0, 10), pady=(2, 0))
        variable: tk.Variable
        if setting.kind == "bool":
            variable = tk.BooleanVar(value=bool(value))
            widget: tk.Widget = ttk.Checkbutton(parent, variable=variable)
        elif setting.kind == "choice":
            variable = tk.StringVar(value=configio.format_field(setting, value))
            widget = ttk.Combobox(parent, textvariable=variable, values=list(setting.choices),
                                  state="readonly", width=16)
        else:
            variable = tk.StringVar(value=configio.format_field(setting, value))
            # The hint is drawn beside an empty box, never typed into it: a
            # box holding the package's own path is a box whose contents get
            # written into config.toml on the next Save, which pins the
            # configuration to this install. An empty box means "whatever the
            # package ships with", and it has to stay reachable.
            widget = HintEntry(parent, textvariable=variable,
                               hint=self._hint_for(setting, section))
        widget.grid(row=row, column=1, sticky="ew", pady=(2, 0))
        self._fields.append((path, setting, variable))
        row += 1
        if setting.help:
            note = setting.help
            if setting.package_default:
                note += "  (leave empty to use the file that comes with the package)"
            elif setting.optional:
                note += "  (leave empty to leave it unset)"
            help_label(parent, note, width=640).grid(row=row, column=1, sticky="w", pady=(0, 6))
            row += 1
        return row

    def _hint_for(self, setting: schema.Setting, section: str) -> str:
        """What an empty box will actually use, for the hint drawn inside it.

        Only for the settings whose default is a file inside the installed
        package. Those are the ones where an empty box does something
        specific and invisible, and where showing the answer as a *value*
        would write this checkout's path into the user's config file.
        """
        if not (section and setting.package_default):
            return ""
        default = schema.default_value(section, setting)
        return f"{default}  (the one that comes with the package)" if default else ""

    def _default_for(self, path: tuple[str, ...], setting: schema.Setting) -> Any:
        """The built-in default, so an absent key shows what it will actually be."""
        defaults = configio.default_document()
        if path[0] == "display" and len(path) >= 3:
            # Any display's defaults will do -- they are the same for all of
            # them, and the one in this document may not be in the defaults.
            first = next(iter(defaults["display"].values()))
            return configio.get_in({"d": first}, ("d", *path[2:]))
        return configio.get_in(defaults, path)

    # -- saving --------------------------------------------------------------

    def _collect(self) -> dict[str, Any] | None:
        # A deep copy, so a form value the daemon rejects leaves the window's
        # own document exactly as it was rather than half edited.
        document = copy.deepcopy(self.app.document)
        try:
            for path, setting, variable in self._fields:
                raw = variable.get()
                text = "true" if raw is True else "false" if raw is False else str(raw)
                configio.set_in(document, path, configio.parse_field(setting, text))
        except configio.ConfigIoError as exc:
            self.app.set_status(str(exc), "error")
            messagebox.showwarning("GlassLinkXP", str(exc), parent=self.app.root)
            return None
        return document

    def check(self) -> None:
        document = self._collect()
        if document is None:
            return
        base = self.app.config_path.parent if self.app.config_path else None
        try:
            configio.validate(document, base_dir=base)
        except Exception as exc:  # noqa: BLE001 - every failure is a message to show
            messagebox.showerror("GlassLinkXP",
                                 f"These settings will not load:\n\n{exc}",
                                 parent=self.app.root)
            self.app.set_status(str(exc), "error")
            return
        self.app.set_status("These settings are valid.")

    def save(self) -> None:
        document = self._collect()
        if document is None:
            return
        base = self.app.config_path.parent if self.app.config_path else None
        try:
            configio.validate(document, base_dir=base)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("GlassLinkXP",
                                 f"These settings will not load, so they were not saved:\n\n{exc}",
                                 parent=self.app.root)
            return
        if self.app.config_path is None:
            messagebox.showinfo(
                "GlassLinkXP",
                "There is no configuration file open yet. Make one under Settings › General, "
                "then save again.",
                parent=self.app.root,
            )
            return
        try:
            backup = configio.save(self.app.config_path, document)
        except configio.ConfigIoError as exc:
            messagebox.showerror("GlassLinkXP", str(exc), parent=self.app.root)
            return
        self.app.document = document
        self.app.notify_config_changed()
        self.app.set_status(
            f"Saved {self.app.config_path.name}"
            + (f" (previous version kept as {backup.name})" if backup else "")
            + ". Monitoring restarted with it."
        )

    def revert(self) -> None:
        self.app.load_config()

    # -- raw editor ----------------------------------------------------------

    def reload_raw(self) -> None:
        self.raw.delete("1.0", "end")
        if self.app.config_path is None:
            self._raw_loaded = ""
            self.raw.insert("1.0",
                            "# No configuration file open. Make one under "
                            "Settings › General.\n")
            return
        try:
            self._raw_loaded = self.app.config_path.read_text(encoding="utf-8-sig")
        except (OSError, ValueError) as exc:  # ValueError: not UTF-8 text
            self._raw_loaded = ""
            self.raw.insert("1.0", f"# could not read {self.app.config_path}: {exc}\n")
            return
        self.raw.insert("1.0", self._raw_loaded)
        self.raw.edit_reset()

    def save_raw(self) -> None:
        if self.app.config_path is None:
            messagebox.showinfo("GlassLinkXP",
                                "Make a configuration file under Settings › General "
                                "first.",
                                parent=self.app.root)
            return
        text = self.raw.get("1.0", "end-1c")
        try:
            backup = configio.save_text(self.app.config_path, text)
        except configio.ConfigIoError as exc:
            messagebox.showerror("GlassLinkXP", str(exc), parent=self.app.root)
            return
        self.app.load_config(quiet=True)
        self.app.set_status(
            f"Saved {self.app.config_path.name}"
            + (f" (previous version kept as {backup.name})" if backup else "")
            + ". Monitoring restarted with it."
        )


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


class ToolsTab(Tab):
    """The commands that are neither setup nor running: timing and test data."""

    tab_title = "Tools"
    section = "diagnostics"

    def __init__(self, app) -> None:
        super().__init__(app)
        self.iterations = tk.StringVar(value="50")
        self.frames_out = tk.StringVar(value=str(app.project_root / "frames"))

        bench = ttk.LabelFrame(self, text="  How long does it take?  ", padding=PAD)
        bench.pack(fill="x")
        row = ttk.Frame(bench)
        row.pack(fill="x")
        ttk.Button(row, text="Measure", width=10, command=self.bench).pack(side="left")
        ttk.Label(row, text="Frames").pack(side="left", padx=(16, 4))
        ttk.Entry(row, textvariable=self.iterations, width=6).pack(side="left")
        help_label(
            bench,
            "Times each stage of the pipeline, with and without change gating, and reports "
            "what share of one processor core the daemon would use at the configured rate. "
            "Reading a display fully costs tens of milliseconds; a frame where nothing "
            "moved costs a fraction of one, which is why the rate can be as high as it is.",
            width=880,
        ).pack(anchor="w", pady=(6, 0))

        frames = ttk.LabelFrame(self, text="  Test frames  ", padding=PAD)
        frames.pack(fill="x", pady=(10, 0))
        row = ttk.Frame(frames)
        row.pack(fill="x")
        ttk.Button(row, text="Write frames", width=13, command=self.synth).pack(side="left")
        ttk.Label(row, text="Into").pack(side="left", padx=(16, 4))
        ttk.Entry(row, textvariable=self.frames_out).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Use them", width=11,
                   command=self.use_frames).pack(side="left", padx=(6, 0))
        help_label(
            frames,
            "Synthetic softkey strips for trying the pipeline out with no X-Plane running. "
            "They are drawn with an ordinary system font, not the G1000's, so they are "
            "good for checking that everything is wired up and useless for judging how "
            "well the reading will work on your display.",
            width=880,
        ).pack(anchor="w", pady=(6, 0))

        self.output = OutputPane(self, height=16)
        self.output.pack(fill="both", expand=True, pady=(10, 0))

    def bench(self) -> None:
        self.app.run_task(commands.BENCH, {"iterations": self.iterations.get().strip()},
                          self.output)

    def synth(self) -> None:
        self.app.run_task(commands.SYNTH, {"out": self.frames_out.get()}, self.output,
                          include_image=False)

    def use_frames(self) -> None:
        self.app.image_source.set(self.frames_out.get())
        self.app.set_status("The frame source now points at the test frames.")


#: The tab order. PagesTab (the screen-template/page-authoring UI) is
#: deliberately not shown here -- it stays defined and tested, just not
#: exposed to users yet.
TAB_CLASSES = (
    RunTab, AircraftTab, RadiosTab, SetupTab, WindowsTab, CalibrateTab,
    CellsTab, ColorsTab, ToolsTab, GeneralTab, SettingsTab, VocabularyTab,
)


def tab_index(class_name: str) -> int:
    """Where a tab sits in the strip, looked up by class name.

    The cross-references between tabs -- the Setup page's Change and Adjust buttons,
    the Colours tab pointing at the colour settings -- go through this rather
    than through a literal, so reordering TAB_CLASSES moves them with it
    instead of quietly sending the user somewhere else.
    """
    for index, cls in enumerate(TAB_CLASSES):
        if cls.__name__ == class_name:
            return index
    raise KeyError(f"no tab class named {class_name!r}")


def tab_widget(app, class_name: str) -> Tab:
    """The live tab of that class, for the few places one tab asks another."""
    return app.pages.tabs()[tab_index(class_name)]


def build_tabs(app) -> list[Tab]:
    return [cls(app) for cls in TAB_CLASSES]
