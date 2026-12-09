"""Reusable Tk widgets for the GUI.

Nothing in here knows anything about the daemon; it is the presentation half,
kept separate so ``tabs.py`` reads as "what this tab does" rather than as
several hundred lines of grid() calls.
"""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import font as tkfont
from tkinter import ttk
from dataclasses import dataclass
from typing import Callable, Sequence

from ..color import BLACK, RED, WHITE, YELLOW
from ..version import display_version
from . import theme

# ---------------------------------------------------------------------------
# palette
# ---------------------------------------------------------------------------

#: Severity colours for the output pane and the status bar, on the dark
#: theme's background (``theme.py``).
LEVEL_COLORS = {
    "error": theme.ERROR,
    "warning": theme.WARN,
    "info": theme.TEXT,
    "debug": "#8a8a8a",
    "plain": theme.TEXT,
    "command": theme.ACCENT,
    "note": "#b5b5b5",
}

#: How a softkey cell is drawn for each published background value. These are
#: the GUI's own colours -- readable on a monitor -- not a claim about what
#: X-Plane draws; the daemon publishes which of the four states a cell is in,
#: and this is the GUI showing that state back.
CELL_COLORS = {
    BLACK: ("#060606", "#f1f1f1"),
    WHITE: ("#e9eef3", "#0a0d12"),
    YELLOW: ("#f2d20a", "#111111"),
    RED: ("#c1272d", "#ffffff"),
}
CELL_IDLE = ("#161616", "#5c5c5c")

HELP_COLOR = theme.MUTED
WARN_COLOR = theme.WARN


# ---------------------------------------------------------------------------
# containers
# ---------------------------------------------------------------------------


class ScrollableFrame(ttk.Frame):
    """A frame that scrolls vertically, for forms taller than the window."""

    def __init__(self, parent: tk.Misc, **kwargs) -> None:
        super().__init__(parent, **kwargs)
        self._canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0,
                                 background=theme.BG)
        self._scroll = ttk.Scrollbar(self, orient="vertical", command=self._canvas.yview)
        self.body = ttk.Frame(self._canvas)
        self._window = self._canvas.create_window((0, 0), window=self.body, anchor="nw")
        self._canvas.configure(yscrollcommand=self._scroll.set)
        self._canvas.pack(side="left", fill="both", expand=True)
        self._scroll.pack(side="right", fill="y")
        self.body.bind("<Configure>", self._on_body)
        self._canvas.bind("<Configure>", self._on_canvas)
        # Bound on enter/leave rather than globally: a bind_all for the wheel
        # would steal scrolling from every other widget in the window.
        self._canvas.bind("<Enter>", lambda _e: self._bind_wheel())
        self._canvas.bind("<Leave>", lambda _e: self._unbind_wheel())

    def _on_body(self, _event: tk.Event) -> None:
        self._canvas.configure(scrollregion=self._canvas.bbox("all"))

    def _on_canvas(self, event: tk.Event) -> None:
        self._canvas.itemconfigure(self._window, width=event.width)

    def _bind_wheel(self) -> None:
        self._canvas.bind_all("<MouseWheel>", self._wheel)
        self._canvas.bind_all("<Button-4>", self._wheel)
        self._canvas.bind_all("<Button-5>", self._wheel)

    def _unbind_wheel(self) -> None:
        for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self._canvas.unbind_all(sequence)

    def _wheel(self, event: tk.Event) -> None:
        if getattr(event, "num", None) == 4:
            delta = -1
        elif getattr(event, "num", None) == 5:
            delta = 1
        else:
            delta = -1 if event.delta > 0 else 1
        self._canvas.yview_scroll(delta, "units")


# ---------------------------------------------------------------------------
# output
# ---------------------------------------------------------------------------


class OutputPane(ttk.Frame):
    """A read-only, colour-tagged log view with a bounded backlog."""

    def __init__(self, parent: tk.Misc, height: int = 14, max_lines: int = 4000) -> None:
        super().__init__(parent)
        self.max_lines = max_lines
        bar = ttk.Frame(self)
        bar.pack(fill="x")
        self.follow = tk.BooleanVar(value=True)
        ttk.Checkbutton(bar, text="Follow output", variable=self.follow).pack(side="left")
        ttk.Button(bar, text="Clear", width=8, command=self.clear).pack(side="right")
        ttk.Button(bar, text="Copy all", width=9, command=self.copy).pack(side="right", padx=4)

        holder = ttk.Frame(self)
        holder.pack(fill="both", expand=True)
        self.text = tk.Text(
            holder, height=height, wrap="none", state="disabled",
            font=tkfont.nametofont("TkFixedFont"), background=theme.WELL,
            foreground=theme.TEXT, relief="flat", borderwidth=0, padx=10, pady=8,
        )
        y = ttk.Scrollbar(holder, orient="vertical", command=self.text.yview)
        x = ttk.Scrollbar(self, orient="horizontal", command=self.text.xview)
        self.text.configure(yscrollcommand=y.set, xscrollcommand=x.set)
        self.text.pack(side="left", fill="both", expand=True)
        y.pack(side="right", fill="y")
        x.pack(fill="x")
        for name, colour in LEVEL_COLORS.items():
            self.text.tag_configure(name, foreground=colour)
        self.text.tag_configure("command", font=self._bold())

    def _bold(self) -> tkfont.Font:
        bold = tkfont.Font(font=tkfont.nametofont("TkFixedFont"))
        bold.configure(weight="bold")
        return bold

    def append(self, line: str, tag: str = "plain") -> None:
        self.text.configure(state="normal")
        self.text.insert("end", line + "\n", tag)
        # A daemon left running all evening would otherwise grow this widget
        # without limit; Tk keeps the whole backlog in memory and redraws get
        # slower with it.
        excess = int(self.text.index("end-1c").split(".")[0]) - self.max_lines
        if excess > 0:
            self.text.delete("1.0", f"{excess + 1}.0")
        self.text.configure(state="disabled")
        if self.follow.get():
            self.text.see("end")

    def clear(self) -> None:
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")

    def contents(self) -> str:
        return self.text.get("1.0", "end-1c")

    def copy(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.contents())


# ---------------------------------------------------------------------------
# images
# ---------------------------------------------------------------------------


class ImageView(ttk.Frame):
    """Shows a PNG, scaled to fit, with a message when there is nothing to show.

    Pillow is already a dependency of this project (the synthetic frames are
    rendered with it), so it is used for smooth scaling when present. Tk's own
    PhotoImage can only scale by whole-number factors, which is enough to keep
    the tab working if Pillow was built without its Tk bridge.
    """

    def __init__(
        self, parent: tk.Misc, placeholder: str = "Nothing to show yet", allow_shrink: bool = True,
    ) -> None:
        super().__init__(parent)
        self.placeholder = placeholder
        #: False for a view whose whole point is showing the true pixels
        #: Tesseract received (the Cells tab's prep preview): shrinking that
        #: below native size is a second, LANCZOS-smoothed version of the
        #: closed-counter bug this tab exists to catch, so it is shown at
        #: native size or an integer multiple even if that overflows the box.
        self.allow_shrink = allow_shrink
        self._path: Path | None = None
        self._image = None  # a reference Tk does not keep for us
        self.label = ttk.Label(self, anchor="center", justify="center",
                               text=placeholder, foreground=HELP_COLOR)
        self.label.pack(fill="both", expand=True)
        self._pending: str | None = None
        self.bind("<Configure>", self._on_resize)

    def show(self, path: str | Path | None) -> None:
        self._path = Path(path) if path else None
        self._render()

    def _on_resize(self, _event: tk.Event) -> None:
        # Debounced: a drag of the window edge fires this continuously, and
        # rescaling a 1280x800 frame on every pixel makes the drag stutter.
        if self._pending is not None:
            self.after_cancel(self._pending)
        self._pending = self.after(120, self._render)

    def _render(self) -> None:
        self._pending = None
        if self._path is None or not self._path.is_file():
            self._image = None
            self.label.configure(image="", text=self.placeholder)
            return
        width = max(self.winfo_width() - 8, 64)
        height = max(self.winfo_height() - 8, 64)
        try:
            self._image = _load_scaled(self._path, width, height, allow_shrink=self.allow_shrink)
        except Exception as exc:  # noqa: BLE001 - a bad PNG is a message, not a crash
            self._image = None
            self.label.configure(image="", text=f"could not show {self._path.name}: {exc}")
            return
        self.label.configure(image=self._image, text="")


def _load_scaled(path: Path, width: int, height: int, allow_shrink: bool = True):
    try:
        from PIL import Image, ImageTk  # noqa: PLC0415 - optional at import time
    except ImportError:
        image = tk.PhotoImage(file=str(path))
        if not allow_shrink:
            return image
        factor = max(1, -(-image.width() // max(width, 1)), -(-image.height() // max(height, 1)))
        return image.subsample(factor) if factor > 1 else image
    with Image.open(path) as source:
        source.load()
        scale = min(width / source.width, height / source.height)
        # Only ever shrunk, or enlarged by a whole number: a cell image
        # smoothed up by 1.7x would show interpolation artefacts that are not
        # in the pixels Tesseract was given, which is precisely the confusion
        # this tab exists to remove. A view with allow_shrink=False forgoes
        # the shrink branch entirely -- native size or an integer multiple,
        # even if that means overflowing whatever box it is asked to fit,
        # because a smoothed-down view of a strictly binary image is not the
        # picture this tab exists to show.
        if allow_shrink and scale < 1.0:
            size = (max(1, int(source.width * scale)), max(1, int(source.height * scale)))
            resized = source.resize(size, Image.LANCZOS)
        elif scale >= 2.0:
            factor = int(scale)
            resized = source.resize(
                (source.width * factor, source.height * factor), Image.NEAREST
            )
        else:
            resized = source.copy()
        return ImageTk.PhotoImage(resized)


# ---------------------------------------------------------------------------
# the softkey board
# ---------------------------------------------------------------------------


class LabelBoard(ttk.Frame):
    """The twelve softkeys of one display, as the daemon last reported them."""

    def __init__(self, parent: tk.Misc, display: str, cells: int = 12) -> None:
        super().__init__(parent)
        self.display = display
        self.cells = cells
        self._boxes: list[tk.Label] = []
        ttk.Label(self, text=display.upper(), style="Small.TLabel").pack(anchor="w",
                                                                         pady=(0, 4))
        grid = ttk.Frame(self)
        grid.pack(fill="both", expand=True)
        for index in range(cells):
            grid.columnconfigure(index, weight=1, uniform="cell")
            box = tk.Label(
                grid, text="", height=2, borderwidth=0, highlightthickness=1,
                highlightbackground=theme.BORDER, highlightcolor=theme.BORDER,
                background=CELL_IDLE[0], foreground=CELL_IDLE[1],
                font=theme.KEY_FONT, wraplength=90,
            )
            box.grid(row=0, column=index, sticky="nsew", padx=3)
            self._boxes.append(box)

    def update_cells(self, labels: tuple[str, ...], backgrounds: tuple[int, ...]) -> None:
        for index, box in enumerate(self._boxes):
            text = labels[index] if index < len(labels) else ""
            background = backgrounds[index] if index < len(backgrounds) else BLACK
            colours = CELL_COLORS.get(background, CELL_COLORS[BLACK])
            box.configure(text=text, background=colours[0], foreground=colours[1],
                          highlightbackground=colours[0] if background != BLACK
                          else theme.BORDER)

    def set_idle(self, message: str = "") -> None:
        """Every cell to the idle colour, all showing the same thing.

        All of them: the message is the board saying it has no data, and it
        used to be put on cell 1 only -- the loop blanked `message` after the
        first box -- so "--" on one key beside eleven empty ones read as one
        label having been read successfully, which is the opposite of what it
        meant.
        """
        for box in self._boxes:
            box.configure(text=message, background=CELL_IDLE[0], foreground=CELL_IDLE[1],
                          highlightbackground=theme.BORDER)


# ---------------------------------------------------------------------------
# the window's frame: the menu, the pages, the header's pills
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Section:
    """One entry in the menu. A section holds one or more tabs."""

    key: str
    title: str
    icon: str


class NavMenu(tk.Frame):
    """The menu down the left of the window, folded to icons by the hamburger.

    Plain Tk rather than ttk buttons: each entry is an icon, a label and a
    marker bar that change colour together, which a themed button's images
    cannot do.
    """

    EXPANDED_WIDTH = 210
    COLLAPSED_WIDTH = 56

    def __init__(self, parent: tk.Misc, sections: Sequence[Section],
                 on_select: Callable[[str], None]) -> None:
        super().__init__(parent, background=theme.CHROME, width=self.EXPANDED_WIDTH)
        self.pack_propagate(False)
        self.on_select = on_select
        self.collapsed = False
        self.active = ""
        self._items: dict[str, tuple[tk.Frame, tk.Frame, tk.Label, tk.Label]] = {}
        for section in sections:
            row = tk.Frame(self, background=theme.CHROME, cursor="hand2")
            row.pack(fill="x", padx=6, pady=1)
            marker = tk.Frame(row, background=theme.CHROME, width=3)
            marker.pack(side="left", fill="y", pady=8)
            icon = tk.Label(row, text=section.icon, font=theme.ICON_FONT, width=2,
                            background=theme.CHROME, foreground=theme.TEXT)
            icon.pack(side="left", padx=(8, 6), pady=7)
            label = tk.Label(row, text=section.title, anchor="w",
                             background=theme.CHROME, foreground=theme.TEXT)
            label.pack(side="left", fill="x", expand=True)
            for widget in (row, icon, label):
                widget.bind("<Button-1>", lambda _e, key=section.key: self.on_select(key))
                widget.bind("<Enter>", lambda _e, key=section.key: self._hover(key, True))
                widget.bind("<Leave>", lambda _e, key=section.key: self._hover(key, False))
            self._items[section.key] = (row, marker, icon, label)

    def _paint(self, key: str, hover: bool = False) -> None:
        row, marker, icon, label = self._items[key]
        on = key == self.active
        background = theme.SELECTED if on else theme.HOVER if hover else theme.CHROME
        for widget in (row, icon, label):
            widget.configure(background=background)
        marker.configure(background=theme.ACCENT if on else background)

    def _hover(self, key: str, inside: bool) -> None:
        self._paint(key, hover=inside)

    def set_active(self, key: str) -> None:
        self.active = key
        for name in self._items:
            self._paint(name)

    def set_collapsed(self, collapsed: bool) -> None:
        self.collapsed = collapsed
        self.configure(width=self.COLLAPSED_WIDTH if collapsed else self.EXPANDED_WIDTH)
        for _row, _marker, _icon, label in self._items.values():
            if collapsed:
                label.pack_forget()
            else:
                label.pack(side="left", fill="x", expand=True)

    def titles(self) -> list[str]:
        return [label.cget("text") for *_rest, label in self._items.values()]


class PageBook(ttk.Frame):
    """The tabs, grouped into the menu's sections, one section on screen.

    Every tab is a child of this frame and is packed into :attr:`body` when it
    is shown. A section with more than one tab shows a row of toggle buttons
    under its title to move between them; a section with one shows only the
    title. Tabs are addressed by their position in the order they were added,
    which is ``tabs.TAB_CLASSES`` order -- see ``tabs.tab_index``.
    """

    def __init__(self, parent: tk.Misc, sections: Sequence[Section],
                 on_change: Callable[[], None] | None = None) -> None:
        super().__init__(parent)
        self.sections = {section.key: section for section in sections}
        self.on_change = on_change
        self._tabs: list[tuple[ttk.Frame, str, str]] = []
        self._current = -1
        self._choice = tk.IntVar(value=-1)

        header = ttk.Frame(self, padding=(24, 16, 24, 0))
        header.pack(fill="x")
        self.title = ttk.Label(header, text="", style="Title.TLabel")
        self.title.pack(side="left")
        self.switcher = ttk.Frame(header)
        self.switcher.pack(side="right")
        self.body = ttk.Frame(self, padding=(24, 12, 24, 16))
        self.body.pack(fill="both", expand=True)

    def add(self, tab: ttk.Frame, section: str, title: str) -> None:
        if section not in self.sections:
            raise KeyError(f"no section {section!r}")
        self._tabs.append((tab, section, title))

    def tabs(self) -> list[ttk.Frame]:
        return [tab for tab, _section, _title in self._tabs]

    def title_of(self, index: int) -> str:
        return self._tabs[index][2]

    def section_of(self, index: int) -> str:
        return self._tabs[index][1]

    def current_index(self) -> int:
        return self._current

    def current(self) -> ttk.Frame | None:
        return self._tabs[self._current][0] if self._current >= 0 else None

    def first_of(self, section: str) -> int:
        for index, (_tab, key, _title) in enumerate(self._tabs):
            if key == section:
                return index
        raise KeyError(section)

    def select(self, index: int) -> None:
        if not 0 <= index < len(self._tabs) or index == self._current:
            return
        previous = self.current()
        if previous is not None:
            previous.pack_forget()
        self._current = index
        tab, section, _title = self._tabs[index]
        tab.pack(in_=self.body, fill="both", expand=True)
        self.title.configure(text=self.sections[section].title)
        self._draw_switcher(section)
        if self.on_change is not None:
            self.on_change()

    def _draw_switcher(self, section: str) -> None:
        for child in self.switcher.winfo_children():
            child.destroy()
        members = [i for i, (_t, key, _title) in enumerate(self._tabs) if key == section]
        self._choice.set(self._current)
        if len(members) < 2:
            return
        for index in members:
            ttk.Radiobutton(
                self.switcher, text=self._tabs[index][2], value=index,
                variable=self._choice, style="Toggle.TButton",
                command=lambda i=index: self.select(i),
            ).pack(side="left", padx=(4, 0))


class Pill(tk.Label):
    """A rounded-looking status chip for the header: a dot and a few words."""

    DOT = "\u25cf"

    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent, text="", background=theme.SURFACE, foreground=theme.TEXT,
                         padx=12, pady=3, borderwidth=0, highlightthickness=1,
                         highlightbackground=theme.BORDER)

    def show(self, text: str, dot: str | None = None) -> None:
        """``dot`` is a colour: the dot, and the words, are drawn in it."""
        self.configure(text=f"{self.DOT}  {text}" if dot else text,
                       foreground=dot or theme.TEXT)


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------


class HintEntry(ttk.Entry):
    """An entry box that shows what will be used when it is left empty.

    The hint is a label placed *over* the box, never text put into it. A
    placeholder written into the widget is written into its textvariable as
    well, and this form's variables are what Save serialises: a placeholder
    of that kind would quietly become a value in config.toml the first time
    somebody pressed Save, which is the exact bug this widget exists to
    prevent. Clicking the hint focuses the box underneath, so it behaves like
    the empty box it is drawn on.
    """

    def __init__(self, parent: tk.Misc, hint: str = "", **kwargs) -> None:
        super().__init__(parent, **kwargs)
        self.hint = hint
        self._variable: tk.Variable | None = kwargs.get("textvariable")
        background = ttk.Style().lookup("TEntry", "fieldbackground") or "white"
        self._hint_label = tk.Label(
            self, text=hint, foreground=HELP_COLOR, background=background,
            borderwidth=0, anchor="w",
        )
        self._hint_label.bind("<Button-1>", lambda _e: self.focus_set())
        self._focused = False
        self.bind("<FocusIn>", self._on_focus_in, add="+")
        self.bind("<FocusOut>", self._on_focus_out, add="+")
        self.bind("<KeyRelease>", lambda _e: self.show_hint(), add="+")
        if self._variable is not None:
            self._variable.trace_add("write", lambda *_a: self.show_hint())
        self.show_hint()

    def _on_focus_in(self, _event: object = None) -> None:
        self._focused = True
        self.show_hint()

    def _on_focus_out(self, _event: object = None) -> None:
        self._focused = False
        self.show_hint()

    def hint_showing(self) -> bool:
        return bool(self._hint_label.winfo_manager())

    def show_hint(self) -> None:
        """Show the hint exactly when the box is empty and not being typed in."""
        try:
            # Asked of the variable rather than of the box: a trace fires
            # before Tk has copied the new value into the widget, so reading
            # the box here would see the old text and leave the hint sitting
            # over what the user just typed.
            empty = not (self._variable.get() if self._variable is not None else self.get())
        except tk.TclError:  # pragma: no cover - the widget is being destroyed
            return
        if self.hint and empty and not self._focused:
            self._hint_label.place(x=4, rely=0.5, anchor="w")
        else:
            self._hint_label.place_forget()


def help_label(parent: tk.Misc, text: str, width: int = 560) -> ttk.Label:
    """Explanatory text under a control, in the GUI's quieter voice."""
    label = ttk.Label(parent, text=text, foreground=HELP_COLOR, wraplength=width,
                      justify="left")
    return label


def section_heading(parent: tk.Misc, text: str) -> ttk.Label:
    return ttk.Label(parent, text=text, style="Heading.TLabel")


class StatusBar(ttk.Frame):
    """One line at the bottom of the window: what just happened, and which
    build this is.

    The version sits in the corner because a screenshot is how most of what
    the window does gets reported, and a screenshot carries no log. It is the
    same string the CLI logs on its first line, read from the same file, so
    the two cannot disagree about which build somebody is running.
    """

    def __init__(self, parent: tk.Misc, version: str | None = None) -> None:
        super().__init__(parent, style="Chrome.TFrame")
        self._text = tk.StringVar(value="")
        # The version is packed first, and that order is load-bearing for the
        # same reason the status bar itself is packed before the notebook: a
        # widget packed after one with expand=True gets what that one left,
        # which for a long status message is nothing.
        self.version = ttk.Label(
            self, text=version or display_version(), anchor="e",
            padding=(12, 4), style="ChromeMuted.TLabel",
        )
        self.version.pack(side="right")
        self.label = ttk.Label(self, textvariable=self._text, anchor="w", padding=(12, 4),
                               style="Chrome.TLabel")
        self.label.pack(side="left", fill="x", expand=True)

    def set(self, message: str, level: str = "info") -> None:
        self._text.set(message)
        self.label.configure(foreground=LEVEL_COLORS.get(level, LEVEL_COLORS["info"]))


# ---------------------------------------------------------------------------
# the calibration editor's canvas
# ---------------------------------------------------------------------------

#: Colours for the boxes drawn over the captured frame. Red for the strip
#: because it is the thing being placed; green for the cells because they are
#: the consequence of that placement, and the eye needs to tell at a glance
#: which one it is dragging.
STRIP_COLOR = "#ff3b30"
CELL_COLOR = "#31d158"
#: A cell whose ink is touching the edge of its crop. Amber rather than red:
#: it is a suspicion worth looking at, not a fault -- a long label really can
#: fill its cell -- and colouring it like an error would train people to
#: ignore it.
CELL_WARN_COLOR = "#ffb020"
HANDLE_FILL = "#ffffff"

#: How the pointer changes over each resize handle, so it is obvious the box
#: can be grabbed there at all.
HANDLE_CURSORS = {
    "nw": "top_left_corner", "n": "top_side", "ne": "top_right_corner",
    "e": "right_side", "se": "bottom_right_corner", "s": "bottom_side",
    "sw": "bottom_left_corner", "w": "left_side",
}


class GeometryCanvas(ttk.Frame):
    """The captured frame with the strip and cell boxes drawn on it, editable.

    Two instances of this make up the Strip position tab: one showing the whole
    frame, where the strip is drawn out with the mouse, and one showing only
    the strip and a small margin, magnified, where it is judged. They differ
    only in which part of the frame they are told to show -- every coordinate
    goes through :class:`geometry.View`, so the same drag code serves both.

    The cell boxes are **not** computed here. They come from
    ``strip.cell_rects``, which is the function ``split_cells`` slices with, so
    what is on screen is what the reader will read. Anything else would be a
    calibration editor capable of disagreeing with the thing it calibrates.
    """

    def __init__(
        self,
        parent: tk.Misc,
        on_change: Callable[[object], None] | None = None,
        allow_draw: bool = True,
        zoom_to_strip: bool = False,
        margin: int = 12,
        placeholder: str = "Take a picture first.",
        height: int = 320,
    ) -> None:
        super().__init__(parent)
        self.on_change = on_change
        self.allow_draw = allow_draw
        self.zoom_to_strip = zoom_to_strip
        self.margin = margin
        self.placeholder = placeholder
        #: Which part of the strip the close-up shows: the whole thing, or one
        #: corner. Showing the whole strip is what a close-up obviously ought
        #: to do and is nearly useless for the job -- a 1159 pixel strip in a
        #: 1000 pixel panel comes out *smaller* than life, and the question
        #: being asked is whether an edge is one pixel inside another. Framing
        #: one corner instead gets it to eight times life size, where the
        #: answer is simply visible.
        self.focus = "strip"
        #: Magnification for the close-up. 0 means "fit whatever the focus
        #: covers"; anything else is that many screen pixels per frame pixel.
        #: A control rather than a constant because the right value depends on
        #: how big the pop-out was when the picture was taken, which is not
        #: knowable from here -- the same guess that has cost this project the
        #: most time everywhere else.
        self.zoom = 0.0

        self.canvas = tk.Canvas(self, height=height, highlightthickness=0,
                                background=theme.WELL, cursor="crosshair")
        self.canvas.pack(fill="both", expand=True)

        self._source_image = None        # the PIL image, loaded once per capture
        self._photo = None               # the PhotoImage Tk is showing
        self._photo_key: tuple | None = None
        self._geometry = None            # a StripGeometry
        self._warned: frozenset[int] = frozenset()
        self._drag: tuple[str, float, float] | None = None
        self._pending: str | None = None
        #: Set by arm_draw(). A box already on screen swallows presses near it
        #: -- within a few pixels of an edge is a resize, inside it is a move --
        #: so with the default geometry sitting over the strip there is nowhere
        #: left to start a fresh one. This makes "draw a new box" an explicit
        #: thing to ask for rather than a gap to find.
        self._armed = False

        self.canvas.bind("<Configure>", self._on_configure)
        self.canvas.bind("<Button-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_motion)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Motion>", self._on_hover)

    # -- what is being shown -------------------------------------------------

    @property
    def frame_size(self) -> tuple[int, int]:
        if self._source_image is None:
            return (0, 0)
        return (self._source_image.width, self._source_image.height)

    def set_frame(self, path: str | Path | None) -> None:
        """Load the captured PNG this editor works on."""
        self._source_image = None
        self._photo_key = None
        if path is not None and Path(path).is_file():
            try:
                from PIL import Image  # noqa: PLC0415 - optional at import time

                image = Image.open(path)
                image.load()
                self._source_image = image.convert("RGB")
            except Exception:  # noqa: BLE001 - a bad PNG is a message, not a crash
                self._source_image = None
        self.redraw()

    def set_geometry(self, geometry) -> None:
        self._geometry = geometry
        self.redraw()

    def _zoomed_rect(self, x: int, y: int, w: int, h: int,
                     frame_w: int, frame_h: int) -> tuple[int, int, int, int]:
        """A window of the frame at a fixed magnification, around the focus.

        The anchor sits a third of the way in from the near side rather than
        in the middle, so a corner is shown with more of the strip than of
        what lies outside it -- the strip is what the edge is being judged
        against.
        """
        span_w = max(8, int(round(max(self.canvas.winfo_width(), 1) / self.zoom)))
        span_h = max(8, int(round(max(self.canvas.winfo_height(), 1) / self.zoom)))
        if self.focus == "topleft":
            left, top = x - span_w // 3, y - span_h // 3
        elif self.focus == "bottomright":
            left, top = x + w - 2 * span_w // 3, y + h - 2 * span_h // 3
        else:
            left, top = x + w // 2 - span_w // 2, y + h // 2 - span_h // 2
        left = max(0, min(left, max(0, frame_w - span_w)))
        top = max(0, min(top, max(0, frame_h - span_h)))
        return (left, top, min(span_w, frame_w - left), min(span_h, frame_h - top))

    def set_zoom(self, zoom: float) -> None:
        if zoom != self.zoom:
            self.zoom = zoom
            self._photo_key = None
            self.redraw()

    def set_warnings(self, cells) -> None:
        """Cell numbers (1-based) to draw in amber rather than green."""
        warned = frozenset(cells)
        if warned != self._warned:
            self._warned = warned
            self.redraw()

    def set_focus(self, focus: str) -> None:
        """Which part of the strip to magnify: strip | topleft | bottomright."""
        if focus != self.focus:
            self.focus = focus
            self._photo_key = None
            self.redraw()

    def arm_draw(self) -> None:
        """The next drag starts a new box, wherever it begins."""
        if not self.allow_draw:
            return
        self._armed = True
        self.canvas.configure(cursor="tcross")

    @property
    def armed(self) -> bool:
        return self._armed

    # -- drawing -------------------------------------------------------------

    def _source_rect(self) -> tuple[int, int, int, int]:
        from . import geometry as geo  # noqa: PLC0415 - avoids a cycle at import time

        width, height = self.frame_size
        if not self.zoom_to_strip or self._geometry is None:
            return (0, 0, width, height)
        x, y, w, h = geo.strip_pixels(self._geometry, width, height)
        # A margin around the strip, so the edge being aimed at has something
        # on the far side of it to be judged against. Without it the strip
        # fills the view and "just inside the edge" has no visible reference.
        margin_x = max(self.margin, int(round(w * 0.02)))
        margin_y = max(self.margin, int(round(h * 0.6)))
        if self.zoom > 0:
            return self._zoomed_rect(x, y, w, h, width, height)
        if self.focus in ("topleft", "bottomright"):
            # Enough of the strip to show a cell or two beside the corner, so
            # the edge has the rest of the strip to be judged against.
            span_x = max(90, int(round(w / max(1, self._geometry.cells) * 1.6)))
            if self.focus == "topleft":
                left, top = x - margin_x, y - margin_y
            else:
                left, top = x + w + margin_x - span_x, y + h + margin_y - (h + 2 * margin_y)
            left = max(0, min(left, width - 1))
            top = max(0, min(top, height - 1))
            right = min(width, left + span_x)
            bottom = min(height, top + h + 2 * margin_y)
            return (left, top, max(1, right - left), max(1, bottom - top))
        left = max(0, x - margin_x)
        top = max(0, y - margin_y)
        right = min(width, x + w + margin_x)
        bottom = min(height, y + h + margin_y)
        return (left, top, max(1, right - left), max(1, bottom - top))

    def view(self):
        """The current mapping between frame pixels and this canvas.

        Computed on demand rather than cached from the last redraw. A cached
        one goes stale the moment the canvas is resized -- redrawing is
        debounced, so for a tenth of a second afterwards every press would be
        mapped through the old scale and land somewhere the user never
        clicked. Recomputing it is a handful of arithmetic operations.
        """
        from . import geometry as geo  # noqa: PLC0415

        if self._source_image is None:
            return None
        return geo.fit_view(
            self._source_rect(),
            max(self.canvas.winfo_width(), 1),
            max(self.canvas.winfo_height(), 1),
        )

    def _on_configure(self, _event: tk.Event) -> None:
        if self._pending is not None:
            self.after_cancel(self._pending)
        self._pending = self.after(80, self.redraw)

    def redraw(self) -> None:
        self._pending = None
        self.canvas.delete("all")
        view = self.view()
        if view is None:
            self.canvas.create_text(
                self.canvas.winfo_width() / 2, self.canvas.winfo_height() / 2,
                text=self.placeholder, fill="#9aa3ad", width=420, justify="center",
            )
            return
        self._draw_photo(self._source_rect(), view)
        if self._geometry is not None:
            self._draw_boxes(view)

    def _draw_photo(self, source: tuple[int, int, int, int], view) -> None:
        key = (source, round(view.scale, 4))
        if key != self._photo_key:
            self._photo = _render_region(self._source_image, source, view.scale)
            self._photo_key = key
        if self._photo is not None:
            self.canvas.create_image(view.offset_x, view.offset_y, anchor="nw", image=self._photo)

    def _draw_boxes(self, view) -> None:
        from ..strip import cell_rects  # noqa: PLC0415 - pulls in cv2; not at import time
        from . import geometry as geo  # noqa: PLC0415

        frame_w, frame_h = self.frame_size
        # The cells first, so the strip outline and its handles sit on top of
        # them rather than being hidden behind a cell edge.
        for index, rect in enumerate(cell_rects((frame_h, frame_w, 3), self._geometry), start=1):
            x0, y0, x1, y1 = view.rect_to_canvas(rect.x, rect.y, rect.w, rect.h)
            warned = index in self._warned
            self.canvas.create_rectangle(
                x0, y0, x1, y1,
                outline=CELL_WARN_COLOR if warned else CELL_COLOR,
                width=2 if warned else 1,
            )

        x, y, w, h = geo.strip_pixels(self._geometry, frame_w, frame_h)
        x0, y0, x1, y1 = view.rect_to_canvas(x, y, w, h)
        self.canvas.create_rectangle(x0, y0, x1, y1, outline=STRIP_COLOR, width=2)
        if not self.allow_draw and not self.zoom_to_strip:
            return
        for _name, (px, py) in geo.handle_points(x0, y0, x1 - x0, y1 - y0).items():
            self.canvas.create_rectangle(
                px - 4, py - 4, px + 4, py + 4,
                outline=STRIP_COLOR, fill=HANDLE_FILL, width=1,
            )

    def strip_canvas_rect(self) -> tuple[float, float, float, float] | None:
        from . import geometry as geo  # noqa: PLC0415

        view = self.view()
        if view is None or self._geometry is None:
            return None
        frame_w, frame_h = self.frame_size
        x, y, w, h = geo.strip_pixels(self._geometry, frame_w, frame_h)
        return view.rect_to_canvas(x, y, w, h)

    # -- mouse ---------------------------------------------------------------

    def _on_hover(self, event: tk.Event) -> None:
        from . import geometry as geo  # noqa: PLC0415

        if self._armed:
            return
        rect = self.strip_canvas_rect()
        if rect is None:
            return
        handle = geo.handle_at(event.x, event.y, rect)
        if handle:
            self.canvas.configure(cursor=HANDLE_CURSORS.get(handle, "fleur"))
        elif geo.inside(event.x, event.y, rect):
            self.canvas.configure(cursor="fleur")
        else:
            self.canvas.configure(cursor="crosshair" if self.allow_draw else "")

    def _on_press(self, event: tk.Event) -> None:
        from . import geometry as geo  # noqa: PLC0415

        view = self.view()
        if view is None or self._geometry is None:
            return
        if self._armed:
            self._armed = False
            frame_x, frame_y = view.to_frame(event.x, event.y)
            self._drag = ("draw", frame_x, frame_y)
            return
        rect = self.strip_canvas_rect()
        handle = geo.handle_at(event.x, event.y, rect) if rect else None
        if handle:
            self._drag = (f"handle:{handle}", event.x, event.y)
        elif rect and geo.inside(event.x, event.y, rect):
            self._drag = ("move", event.x, event.y)
        elif self.allow_draw:
            # A fresh box. Starting it means the old one is gone, which is the
            # point: the auto-detect is a seed, not something to nurse.
            frame_x, frame_y = view.to_frame(event.x, event.y)
            self._drag = ("draw", frame_x, frame_y)
        else:
            self._drag = None

    def _on_motion(self, event: tk.Event) -> None:
        from . import geometry as geo  # noqa: PLC0415

        view = self.view()
        if self._drag is None or view is None or self._geometry is None:
            return
        kind, start_x, start_y = self._drag
        frame_w, frame_h = self.frame_size
        frame_x, frame_y = view.to_frame(event.x, event.y)

        if kind == "draw":
            updated = geo.geometry_from_pixels(
                self._geometry, start_x, start_y, frame_x, frame_y, frame_w, frame_h
            )
        elif kind == "move":
            dx = (event.x - start_x) / view.scale
            dy = (event.y - start_y) / view.scale
            updated = geo.move(self._geometry, dx, dy, frame_w, frame_h)
            self._drag = (kind, event.x, event.y)
        else:
            updated = geo.drag_handle(
                self._geometry, kind.split(":", 1)[1], frame_x, frame_y, frame_w, frame_h
            )
        self._emit(updated)

    def _on_release(self, _event: tk.Event) -> None:
        self._drag = None

    def _emit(self, geometry) -> None:
        self._geometry = geometry
        self.redraw()
        if self.on_change is not None:
            self.on_change(geometry)


def _render_region(image, source: tuple[int, int, int, int], scale: float):
    """Crop a region of the frame and scale it for display.

    Enlarged with nearest-neighbour on purpose. The whole judgement being made
    here is where one edge sits relative to another, a few pixels apart, and a
    smooth interpolation would invent a soft boundary that is not in the
    capture -- putting the user's eye on an edge the reader will never see.
    """
    try:
        from PIL import Image, ImageTk  # noqa: PLC0415
    except ImportError:
        return None
    x, y, w, h = source
    region = image.crop((x, y, x + w, y + h))
    target = (max(1, int(round(w * scale))), max(1, int(round(h * scale))))
    if target != (region.width, region.height):
        resample = Image.NEAREST if scale >= 1.0 else Image.LANCZOS
        region = region.resize(target, resample)
    return ImageTk.PhotoImage(region)


# ---------------------------------------------------------------------------
# the NAV/COM boxes
# ---------------------------------------------------------------------------

#: One colour per box, on every picture of it. Neither is anywhere near cyan,
#: which is the colour being measured under them, nor the strip editor's red
#: and green.
RADIO_COLORS = {"com": "#ff9500", "nav": "#ff2d92"}


class RegionCanvas(GeometryCanvas):
    """The captured frame with the NAV/COM boxes on it; one of them editable.

    A box is a :class:`GeometryCanvas` geometry with one cell and no trim
    (``geometry.region_geometry``), so drawing, moving and the resize handles
    are the strip editor's own code. What differs is what is drawn: no cell
    boxes, but the line between the box's two rows, each half numbered, the
    other boxes on the same display in their own colours, and -- once
    ``dump-radios`` has measured it -- the half its verdict picked, tinted.

    The halves are ``geometry.half_pixels``, which ``test_gui_geometry.py``
    checks against ``radios.half_rects``: the line is drawn where the counting
    splits, not where it looks as if it ought to.

    With no box yet, a drag anywhere draws one: there is nothing on screen to
    swallow the press, so there is no need to ask for it first.
    """

    def __init__(self, parent: tk.Misc, **kwargs) -> None:
        super().__init__(parent, **kwargs)
        self.label = ""
        self.color = STRIP_COLOR
        #: (label, (x, y, w, h) in fractions, colour) for the other boxes.
        self._others: list[tuple[str, tuple[float, float, float, float], str]] = []
        #: The row the last measurement picked for the editable box: 1, 2,
        #: 0 (neither), or None (not measured, or measured somewhere else).
        self._picked: int | None = None

    def set_style(self, label: str, color: str) -> None:
        if (label, color) != (self.label, self.color):
            self.label, self.color = label, color
            self.redraw()

    def set_others(self, others) -> None:
        others = list(others)
        if others != self._others:
            self._others = others
            self.redraw()

    def set_picked(self, row: int | None) -> None:
        if row != self._picked:
            self._picked = row
            self.redraw()

    @property
    def picked(self) -> int | None:
        return self._picked

    def redraw(self) -> None:
        super().redraw()
        if self.view() is not None and self._geometry is None and self._others:
            self._draw_others(self.view())

    def _draw_others(self, view) -> None:
        from . import geometry as geo  # noqa: PLC0415

        frame_w, frame_h = self.frame_size
        for label, rect, color in self._others:
            x, y, w, h = geo.strip_pixels(geo.region_geometry(*rect), frame_w, frame_h)
            x0, y0, x1, y1 = view.rect_to_canvas(x, y, w, h)
            self.canvas.create_rectangle(x0, y0, x1, y1, outline=color, width=1, dash=(4, 3))
            self.canvas.create_text(x0 + 3, y0 + 2, anchor="nw", text=label, fill=color,
                                    font=("TkDefaultFont", 8, "bold"))

    def _draw_boxes(self, view) -> None:
        from . import geometry as geo  # noqa: PLC0415

        self._draw_others(view)
        frame_w, frame_h = self.frame_size
        x, y, w, h = geo.strip_pixels(self._geometry, frame_w, frame_h)
        top, bottom = geo.half_pixels(x, y, w, h)
        x0, y0, x1, y1 = view.rect_to_canvas(x, y, w, h)
        if self._picked in (1, 2):
            half = top if self._picked == 1 else bottom
            hx0, hy0, hx1, hy1 = view.rect_to_canvas(*half)
            # Stippled, because a canvas has no transparency: the digits under
            # the tint are what the verdict was about and must stay visible.
            self.canvas.create_rectangle(hx0, hy0, hx1, hy1, outline="", fill=self.color,
                                         stipple="gray25", tags=("picked",))
        middle = view.to_canvas(x, y + h / 2.0)[1]
        self.canvas.create_line(x0, middle, x1, middle, fill=self.color, dash=(3, 2),
                                tags=("midline",))
        self.canvas.create_rectangle(x0, y0, x1, y1, outline=self.color, width=2,
                                     tags=("box",))
        if y1 - y0 >= 28:
            for number, half in ((1, top), (2, bottom)):
                hx0, hy0, _hx1, hy1 = view.rect_to_canvas(*half)
                self.canvas.create_text(hx0 - 4, (hy0 + hy1) / 2, anchor="e",
                                        text=str(number), fill=self.color,
                                        font=("TkDefaultFont", 9, "bold"))
        if self.label:
            self.canvas.create_text(x0, y0 - 3, anchor="sw", text=self.label, fill=self.color,
                                    font=("TkDefaultFont", 9, "bold"))
        if not self.allow_draw and not self.zoom_to_strip:
            return
        for _name, (px, py) in geo.handle_points(x0, y0, x1 - x0, y1 - y0).items():
            self.canvas.create_rectangle(px - 4, py - 4, px + 4, py + 4,
                                         outline=self.color, fill=HANDLE_FILL, width=1)

    def _on_press(self, event: tk.Event) -> None:
        if self._geometry is None:
            view = self.view()
            if view is None or not self.allow_draw:
                return
            self._armed = False
            frame_x, frame_y = view.to_frame(event.x, event.y)
            self._drag = ("draw", frame_x, frame_y)
            return
        super()._on_press(event)

    def _on_motion(self, event: tk.Event) -> None:
        from . import geometry as geo  # noqa: PLC0415

        if self._geometry is None and self._drag is not None and self._drag[0] == "draw":
            # A template for geometry_from_pixels to fill in; replaced by the
            # drag's own rectangle before anything is drawn.
            self._geometry = geo.region_geometry(0.0, 0.0, 0.01, 0.01)
        super()._on_motion(event)
