"""Reusable Tk widgets for the GUI.

Nothing in here knows anything about the daemon. Whatever stretches with the
window is plain Tk or drawn on a canvas, for the reason ``theme.py`` gives.
"""

from __future__ import annotations

import tkinter as tk
from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from tkinter import font as tkfont
from tkinter import ttk

from ..color import BLACK, RED, WHITE, YELLOW
from ..version import display_version
from . import theme
from .theme import px

#: Severity colours for the log and the status bar.
LEVEL_COLORS = {
    "error": theme.ERROR,
    "warning": theme.WARN,
    "info": theme.TEXT,
    "debug": "#8a8a8a",
    "plain": theme.TEXT,
    "command": theme.ACCENT,
}

#: How a softkey is drawn for each published background value. These are the
#: window's own colours -- readable on a monitor -- not a claim about what
#: X-Plane draws.
CELL_COLORS = {
    BLACK: ("#060606", "#f1f1f1"),
    WHITE: ("#e9eef3", "#0a0d12"),
    YELLOW: ("#f2d20a", "#111111"),
    RED: ("#c1272d", "#ffffff"),
}
CELL_IDLE = ("#161616", "#5c5c5c")


# ---------------------------------------------------------------------------
# containers
# ---------------------------------------------------------------------------


class Scrollbar(tk.Canvas):
    """A thin scrollbar, drawn only when there is something to scroll."""

    WIDTH = 10

    def __init__(self, parent: tk.Misc, command: Callable[..., None],
                 background: str = theme.BG) -> None:
        super().__init__(parent, width=px(self.WIDTH), highlightthickness=0,
                         background=background)
        self._command = command
        self._range = (0.0, 1.0)
        self._thumb = self.create_rectangle(-1, -1, -1, -1, fill="#4a4a4a", outline="")
        self._grab = 0.0
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._drag)

    def set(self, low: str | float, high: str | float) -> None:
        wanted = (float(low), float(high))
        if wanted != self._range:
            self._range = wanted
            self._draw()

    @property
    def needed(self) -> bool:
        return self._range[1] - self._range[0] < 0.9999

    def _draw(self) -> None:
        if not self.needed:
            self.coords(self._thumb, -1, -1, -1, -1)
            return
        low, high = self._range
        height, width = self.winfo_height(), self.winfo_width()
        self.coords(self._thumb, px(3), low * height, width - px(2),
                    max(low * height + px(24), high * height))

    def _press(self, event: tk.Event) -> None:
        low, high = self._range
        at = event.y / max(1, self.winfo_height())
        self._grab = at - low if low <= at <= high else (high - low) / 2
        self._drag(event)

    def _drag(self, event: tk.Event) -> None:
        # The same call a ttk scrollbar makes, so a Text takes it as it is.
        if self.needed:
            at = event.y / max(1, self.winfo_height())
            self._command("moveto", max(0.0, at - self._grab))


class ScrollFrame(tk.Frame):
    """A frame that scrolls vertically when its :attr:`body` is taller than it.

    The body is placed and moved, not embedded in a canvas: a canvas would
    paint the whole area once more on every step of a resize.
    """

    STEP = 48

    def __init__(self, parent: tk.Misc, background: str = theme.BG) -> None:
        super().__init__(parent, background=background, width=1, height=1)
        self.body = tk.Frame(self, background=background)
        self._bar = Scrollbar(self, self._scrolled, background)
        self._top = 0
        gutter = px(Scrollbar.WIDTH)
        self.body.place(x=0, y=0, relwidth=1.0, width=-gutter)
        self._bar.place(relx=1.0, x=-gutter, y=0, width=gutter, relheight=1.0)
        for widget in (self, self.body):
            widget.bind("<Configure>", self._fit)
        # On enter and leave rather than always: a wheel bound for the whole
        # window would steal it from every other widget.
        self.bind("<Enter>", lambda _e: self.bind_all("<MouseWheel>", self._wheel))
        self.bind("<Leave>", lambda _e: self.unbind_all("<MouseWheel>"))

    def _fit(self, _event: tk.Event | None = None) -> None:
        self.scroll_to(self._top)

    def scroll_to(self, top: float) -> None:
        """Show the body from ``top`` pixels down, as far as there is any."""
        whole, seen = max(1, self.body.winfo_height()), self.winfo_height()
        top = int(max(0, min(top, whole - seen)))
        if top != self._top:
            self._top = top
            self.body.place_configure(y=-top)
        self._bar.set(top / whole, min(1.0, (top + seen) / whole))

    def _scrolled(self, _moveto: str, fraction: float) -> None:
        self.scroll_to(fraction * self.body.winfo_height())

    def _wheel(self, event: tk.Event) -> None:
        if self._bar.needed:
            self.scroll_to(self._top + (-1 if event.delta > 0 else 1) * px(self.STEP))


def label(parent: tk.Misc, text: str = "", *, font: str = theme.BODY_FONT,
          color: str = theme.TEXT, **options) -> tk.Label:
    """Text on its parent's own ground. Plain Tk: Sun Valley sets a palette that
    overrules the colours a ttk label's style gives it."""
    return tk.Label(parent, text=text, font=font, foreground=color, borderwidth=0,
                    padx=0, pady=0, background=parent.cget("background"), **options)


def heading(parent: tk.Misc, text: str) -> tk.Label:
    return label(parent, text, font=theme.HEADING_FONT)


def panel(parent: tk.Misc, title: str = "") -> tk.Frame:
    """A group of controls on a raised ground, packed, its heading above it."""
    if title:
        heading(parent, title).pack(anchor="w", pady=(px(2), px(8)))
    frame = tk.Frame(parent, background=theme.PANEL, padx=px(18), pady=px(12))
    frame.pack(fill="x", pady=(0, px(18)))
    return frame


# ---------------------------------------------------------------------------
# the log
# ---------------------------------------------------------------------------


class Log:
    """What the daemon and the other commands have said, newest last, bounded.

    Kept whether or not anybody is looking; :class:`LogView` draws it only
    while it is on screen.
    """

    def __init__(self, max_lines: int = 4000) -> None:
        self.lines: deque[tuple[str, str]] = deque(maxlen=max_lines)
        #: How many lines have ever been added.
        self.total = 0

    def append(self, line: str, tag: str = "plain") -> None:
        self.lines.append((line, tag))
        self.total += 1

    def clear(self) -> None:
        self.lines.clear()

    def text(self) -> str:
        return "\n".join(line for line, _tag in self.lines)


class LogView(tk.Frame):
    """The log on screen. Catches up when shown, then a few times a second."""

    EVERY_MS = 150

    def __init__(self, parent: tk.Misc, log: Log) -> None:
        super().__init__(parent, background=theme.WELL)
        self.log = log
        self._drawn = 0
        self._timer: str | None = None
        #: Whether the newest line is kept in view. Somebody who scrolls up is
        #: left where they are.
        self._following = True
        self.text = tk.Text(self, height=4, width=20, wrap="none", state="disabled",
                            font=theme.LOG_FONT, background=theme.WELL, foreground=theme.TEXT,
                            relief="flat", borderwidth=0, padx=px(12), pady=px(6))
        scroll = Scrollbar(self, self.text.yview, theme.WELL)
        self.text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)
        for name, colour in LEVEL_COLORS.items():
            self.text.tag_configure(name, foreground=colour)
        self.bind("<Map>", self._shown)
        self.bind("<Unmap>", lambda _e: self._stop())
        # A change of height moves the end out of view, and is not scrolling.
        self.text.bind("<Configure>", lambda _e: self.after_idle(self._keep_up), add="+")

    def _shown(self, _event: tk.Event) -> None:
        self._tick()
        self._following = True
        # Not before it has been given its height: there is no end to be at.
        self.after_idle(self._keep_up)

    def _keep_up(self) -> None:
        if self._following:
            self.text.see("end")

    def _stop(self) -> None:
        if self._timer is not None:
            self.after_cancel(self._timer)
            self._timer = None

    def _tick(self) -> None:
        self._stop()
        self._following = self.text.yview()[1] > 0.999
        self.catch_up()
        self._timer = self.after(self.EVERY_MS, self._tick)

    def catch_up(self) -> None:
        new = min(self.log.total - self._drawn, len(self.log.lines))
        if new <= 0:
            return
        self.text.configure(state="normal")
        for line, tag in list(self.log.lines)[-new:]:
            self.text.insert("end", line + "\n", tag)
        # Tk keeps every line in memory and slows down with them.
        excess = int(self.text.index("end-1c").split(".")[0]) - 1 - len(self.log.lines)
        if excess > 0:
            self.text.delete("1.0", f"{excess + 1}.0")
        self.text.configure(state="disabled")
        self._drawn = self.log.total
        self._keep_up()

    def clear(self) -> None:
        self.log.clear()
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")
        self._drawn = self.log.total

    def copy(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.log.text())


# ---------------------------------------------------------------------------
# softkeys
# ---------------------------------------------------------------------------


class Fitter:
    """Chooses how a row of labels is drawn: all in one size, the largest at
    which every one of them fits its key, two words on two lines if need be."""

    def __init__(self, widget: tk.Misc, fonts: Sequence[str]) -> None:
        self.names = tuple(fonts)
        self._fonts = {name: tkfont.nametofont(name, root=widget) for name in fonts}
        self._widths: dict[tuple[str, str], int] = {}

    def width(self, font: str, text: str) -> int:
        key = (font, text)
        if key not in self._widths:
            self._widths[key] = self._fonts[font].measure(text)
        return self._widths[key]

    def _lines(self, font: str, text: str, room: float) -> str | None:
        if self.width(font, text) <= room:
            return text
        words = text.split(" ")
        if len(words) == 2 and all(self.width(font, word) <= room for word in words):
            return "\n".join(words)
        return None

    def font(self, labels: Iterable[str], room: float) -> str:
        labels = [label for label in labels if label]
        return next((name for name in self.names
                     if all(self._lines(name, label, room) for label in labels)),
                    self.names[-1])

    def fit(self, font: str, text: str, room: float) -> str:
        """``text`` as drawn in ``font``: cut short only if nothing else fits."""
        whole = self._lines(font, text, room)
        if whole is not None:
            return whole
        while len(text) > 1 and self.width(font, text + "…") > room:
            text = text[:-1]
        return text + "…"


class KeyStrip(tk.Canvas):
    """The softkeys of one display, as the daemon last reported them.

    One canvas rather than twelve labels: a resize moves its items instead of
    twelve native windows, which measured seven times cheaper. Only a key that
    changed is repainted.
    """

    GAP = 3

    def __init__(self, parent: tk.Misc, cells: int = 12) -> None:
        super().__init__(parent, width=1, height=px(48), highlightthickness=0,
                         background=theme.BG)
        self.cells = cells
        self._fitter = Fitter(self, theme.KEY_FONTS)
        self._font = theme.KEY_FONTS[0]
        self._shown: list[tuple[str, int | None]] = [("", None)] * cells
        self._items = [(
            self.create_rectangle(0, 0, 0, 0, fill=CELL_IDLE[0], outline=theme.BORDER),
            self.create_text(0, 0, text="", fill=CELL_IDLE[1], font=self._font,
                             justify="center"),
        ) for _ in range(cells)]
        self._laid_out = (0, 0)
        self.bind("<Configure>", self._layout)

    def _layout(self, event: tk.Event) -> None:
        if (event.width, event.height) == self._laid_out:
            return
        self._laid_out = (event.width, event.height)
        gap = px(self.GAP)
        each = (event.width + gap) / self.cells
        for index, (box, text) in enumerate(self._items):
            left = index * each
            self.coords(box, left, 0, left + each - gap - 1, event.height - 1)
            self.coords(text, left + (each - gap) / 2, event.height / 2)
        self._write(range(self.cells))

    def _write(self, changed: Iterable[int]) -> None:
        room = max(1, self._laid_out[0] / self.cells - px(7))
        font = self._fitter.font((text for text, _ground in self._shown), room)
        if font != self._font:
            self._font, changed = font, range(self.cells)
        for index in changed:
            self.itemconfigure(self._items[index][1], font=font,
                               text=self._fitter.fit(font, self._shown[index][0], room))

    def _set(self, keys: Sequence[tuple[str, int | None]]) -> None:
        changed = [index for index, key in enumerate(keys) if key != self._shown[index]]
        self._shown = list(keys)
        for index in changed:
            self._colour(index)
        if changed:
            self._write(changed)

    def _colour(self, index: int) -> None:
        background = self._shown[index][1]
        fill, ink = CELL_IDLE if background is None else CELL_COLORS.get(
            background, CELL_COLORS[BLACK])
        box, label = self._items[index]
        self.itemconfigure(box, fill=fill,
                           outline=theme.BORDER if background in (None, BLACK) else fill)
        self.itemconfigure(label, fill=ink)

    def show(self, labels: Sequence[str], backgrounds: Sequence[int]) -> None:
        self._set([(labels[index] if index < len(labels) else "",
                    backgrounds[index] if index < len(backgrounds) else BLACK)
                   for index in range(self.cells)])

    def set_idle(self) -> None:
        """Nothing is being read: every key empty, in the idle colour."""
        self._set([("", None)] * self.cells)

    def shown(self) -> list[tuple[str, int | None]]:
        """(label, background) of each key; background None while idle."""
        return list(self._shown)

    def drawn(self, cell: int) -> tuple[str, str, str]:
        """(text, fill, ink) on screen for key ``cell``, counted from 1."""
        box, label = self._items[cell - 1]
        return (self.itemcget(label, "text"), self.itemcget(box, "fill"),
                self.itemcget(label, "fill"))


@dataclass(frozen=True)
class PageRow:
    """One softkey page in a :class:`PageList`."""

    name: str
    labels: Mapping[int, str]
    #: The keys that identify it, drawn brighter.
    match: frozenset[int] = frozenset()


class PageList(tk.Canvas):
    """Softkey pages, each a name over its twelve keys, under a heading for
    each display. A click on one opens it."""

    NAME, KEYS, PAD, HEADING = 22, 28, 8, 24

    def __init__(self, parent: tk.Misc, on_open: Callable[[str], None]) -> None:
        super().__init__(parent, width=1, height=1, highlightthickness=0, background=theme.BG)
        self.on_open = on_open
        self._fitter = Fitter(self, theme.KEY_SMALL_FONTS)
        self._groups: list[tuple[str, list[PageRow]]] = []
        #: (top, bottom, name) of each row, for the mouse.
        self._spans: list[tuple[int, int, str]] = []
        self._hover = ""
        self._width = 0
        self.bind("<Configure>", self._resized)
        self.bind("<Motion>", lambda e: self._point(self.row_at(e.y)))
        self.bind("<Leave>", lambda _e: self._point(""))
        self.bind("<Button-1>", self._click)

    def show(self, groups: Iterable[tuple[str, list[PageRow]]]) -> None:
        groups = list(groups)
        if groups != self._groups:
            self._groups = groups
            self._draw()

    def _resized(self, event: tk.Event) -> None:
        if event.width != self._width:
            self._width = event.width
            self._draw()

    def row_at(self, y: float) -> str:
        return next((name for top, bottom, name in self._spans if top <= y < bottom), "")

    def _click(self, event: tk.Event) -> None:
        name = self.row_at(event.y)
        if name:
            self.on_open(name)

    def _point(self, name: str) -> None:
        if name == self._hover:
            return
        self._hover = name
        self.configure(cursor="hand2" if name else "")
        self.itemconfigure("row", fill=theme.BG)
        for top, _bottom, row in self._spans:
            if name and row == name:
                self.itemconfigure(f"row{top}", fill=theme.PANEL)

    def _draw(self) -> None:
        self.delete("all")
        self._spans, self._hover = [], ""
        pad, y = px(self.PAD), 0
        width = max(self._width, px(300))
        each = (width - 2 * pad + 2) / 12
        room = each - px(5)
        # One size for every page in the list.
        font = self._fitter.font(
            (text for _title, rows in self._groups for row in rows
             for text in row.labels.values()), room)
        for title, rows in self._groups:
            self.create_text(0, y + px(self.HEADING) // 2, anchor="w", text=title,
                             fill=theme.MUTED, font=theme.SMALL_FONT)
            y += px(self.HEADING)
            for row in rows:
                top = y + px(self.NAME) + px(4)
                bottom = top + px(self.KEYS) + pad
                self.create_rectangle(0, y, width, bottom, outline="", fill=theme.BG,
                                      tags=("row", f"row{y}"))
                self.create_text(pad, y + px(self.NAME) // 2 + px(3), anchor="w",
                                 text=row.name, fill=theme.TEXT, font=theme.BODY_FONT)
                for cell in range(1, 13):
                    left = pad + (cell - 1) * each
                    mark = cell in row.match
                    self.create_rectangle(
                        left, top, left + each - 3, top + px(self.KEYS),
                        fill=CELL_COLORS[BLACK][0],
                        outline=theme.ACCENT if mark else theme.BORDER)
                    label = row.labels.get(cell, "")
                    if label:
                        self.create_text(
                            left + (each - 3) / 2, top + px(self.KEYS) / 2,
                            text=self._fitter.fit(font, label, room), font=font,
                            justify="center", tags=("key",),
                            fill=theme.TEXT if mark else "#b8b8b8")
                self._spans.append((y, bottom, row.name))
                y = bottom
            y += pad
        self.configure(height=max(1, y))


# ---------------------------------------------------------------------------
# controls
# ---------------------------------------------------------------------------


class Link(tk.Label):
    """A few words that do something: the quiet alternative to a button."""

    def __init__(self, parent: tk.Misc, text: str, command: Callable[[], None], *,
                 color: str = theme.ACCENT, background: str = theme.BG) -> None:
        super().__init__(parent, text=text, foreground=color, background=background,
                         cursor="hand2", takefocus=1, borderwidth=0, padx=0, pady=0,
                         font=theme.BODY_FONT)
        self.command = command
        plain = tkfont.Font(root=self, font=self.cget("font"))
        under = tkfont.Font(root=self, font=self.cget("font"))
        under.configure(underline=True)
        self._fonts = (plain, under)
        for event, index in (("<Enter>", 1), ("<Leave>", 0), ("<FocusIn>", 1), ("<FocusOut>", 0)):
            self.bind(event, lambda _e, i=index: self.configure(font=self._fonts[i]))
        for event in ("<Button-1>", "<Return>", "<space>"):
            self.bind(event, lambda _e: self.command())


class Segmented(tk.Frame):
    """A row of choices, one of them on."""

    def __init__(self, parent: tk.Misc, choices: Sequence[tuple[str, str]],
                 on_change: Callable[[str], None] | None = None) -> None:
        super().__init__(parent, background=theme.SURFACE, padx=px(2), pady=px(2))
        self.on_change = on_change
        self.value = ""
        self._labels: dict[str, tk.Label] = {}
        self.set_choices(choices)

    def set_choices(self, choices: Sequence[tuple[str, str]]) -> None:
        if [key for key, _text in choices] == list(self._labels):
            return
        for label in self._labels.values():
            label.destroy()
        self._labels = {}
        for key, text in choices:
            label = tk.Label(self, text=text, padx=px(12), pady=px(4), cursor="hand2",
                             takefocus=1, borderwidth=0)
            label.pack(side="left")
            for event in ("<Button-1>", "<Return>", "<space>"):
                label.bind(event, lambda _e, k=key: self.choose(k))
            self._labels[key] = label
        self.select(self.value if self.value in self._labels else next(iter(self._labels), ""))

    def select(self, key: str) -> None:
        """Show ``key`` as the choice, without telling anybody."""
        self.value = key
        for name, label in self._labels.items():
            on = name == key
            label.configure(background="#4a4a4a" if on else theme.SURFACE,
                            foreground=theme.TEXT if on else theme.MUTED)

    def choose(self, key: str) -> None:
        if key != self.value:
            self.select(key)
            if self.on_change is not None:
                self.on_change(key)


class Field(tk.Entry):
    """An entry box that says when it has been filled in: on Enter, or on
    leaving it, and only if what it holds has changed."""

    def __init__(self, parent: tk.Misc, width: int = 20,
                 on_commit: Callable[[str], None] | None = None,
                 on_edit: Callable[[str], None] | None = None, **options) -> None:
        super().__init__(
            parent, width=width, background=theme.SURFACE, foreground=theme.TEXT,
            disabledbackground=theme.PANEL, disabledforeground=theme.MUTED,
            insertbackground=theme.TEXT, selectbackground="#2f4f6f", selectforeground=theme.TEXT,
            relief="flat", borderwidth=px(5), highlightthickness=1,
            highlightbackground=theme.BORDER, highlightcolor=theme.ACCENT, **options)
        self._committed = ""
        self.on_commit = on_commit
        self.on_edit = on_edit
        self.bind("<Return>", lambda _e: self.commit())
        self.bind("<FocusOut>", lambda _e: self.commit())
        self.bind("<KeyRelease>", lambda _e: self.on_edit and self.on_edit(self.get()))

    def show(self, text: str) -> None:
        """Put ``text`` in the box as what is saved, unless it is being typed in."""
        if self.pending and self.focus_get() is self:
            return
        self.put(text)

    def put(self, text: str) -> None:
        """Put ``text`` in the box as what is saved, whatever is there."""
        self._committed = text
        if self.get() != text:
            state = self.cget("state")
            self.configure(state="normal")
            self.delete(0, "end")
            self.insert(0, text)
            self.configure(state=state)

    @property
    def pending(self) -> bool:
        """Whether something is typed here that has not been applied."""
        return self.get().strip() != self._committed

    def commit(self) -> None:
        if self.pending and self.on_commit is not None:
            self._committed = self.get().strip()
            self.on_commit(self._committed)

    def flag(self, color: str | None) -> None:
        """Outline the box in ``color``; None puts the ordinary outline back."""
        self.configure(highlightbackground=color or theme.BORDER,
                       highlightcolor=color or theme.ACCENT)


class Choice(ttk.Combobox):
    """A box to type in or choose from, with :class:`Field`'s manners: it says
    when it has been filled in, and only if what it holds has changed.

    ``options`` is asked for the list each time it is opened.
    """

    def __init__(self, parent: tk.Misc, width: int, on_commit: Callable[[str], None],
                 options: Callable[[], Sequence[str]]) -> None:
        super().__init__(parent, width=width, font=theme.BODY_FONT)
        self.configure(postcommand=lambda: self.configure(values=list(options())))
        self._committed = ""
        self.on_commit = on_commit
        self.bind("<<ComboboxSelected>>", lambda _e: self.commit())
        self.bind("<Return>", lambda _e: self.commit())
        self.bind("<FocusOut>", lambda _e: self.commit())

    def show(self, text: str) -> None:
        """Put ``text`` in the box as what is saved, unless it is being typed in."""
        if self.pending and self._focused():
            return
        self.put(text)

    def put(self, text: str) -> None:
        """Put ``text`` in the box as what is saved, whatever is there."""
        self._committed = text
        if self.get() != text:
            self.set(text)

    def _focused(self) -> bool:
        try:
            return self.focus_get() is self
        except KeyError:  # a drop-down's own list, which tkinter does not know
            return False

    @property
    def pending(self) -> bool:
        """Whether something is typed or chosen here that has not been applied."""
        return self.get().strip() != self._committed

    def commit(self) -> None:
        if self.pending:
            self._committed = self.get().strip()
            self.on_commit(self._committed)
        if self.winfo_exists():
            self.selection_clear()


def switch(parent: tk.Misc, text: str, variable: tk.Variable,
           command: Callable[[], None] | None = None, *, on_panel: bool = False) -> ttk.Checkbutton:
    return ttk.Checkbutton(
        parent, text=text, variable=variable, command=command or (lambda: None),
        style="Panel.Switch.TCheckbutton" if on_panel else "Switch.TCheckbutton")


# ---------------------------------------------------------------------------
# the window's frame: the menu, the pages, the header's pills
# ---------------------------------------------------------------------------


class NavMenu(tk.Canvas):
    """The menu down the left of the window, folded to icons by the hamburger.

    One canvas: every native widget in view is repainted on each step of a
    resize, and this one is in view on every page.
    """

    EXPANDED_WIDTH, COLLAPSED_WIDTH, ROW = 190, 56, 41

    def __init__(self, parent: tk.Misc, entries: Sequence[tuple[str, str, str]],
                 on_select: Callable[[str], None]) -> None:
        """``entries`` are (key, title, icon)."""
        super().__init__(parent, width=px(self.EXPANDED_WIDTH), height=1, cursor="hand2",
                         highlightthickness=0, background=theme.CHROME)
        self.on_select = on_select
        self.entries = list(entries)
        self.collapsed = False
        self.active = ""
        self._hover = ""
        for index, (key, title, icon) in enumerate(self.entries):
            middle = px(self.ROW) * index + px(self.ROW) // 2
            self.create_rectangle(0, 0, 0, 0, outline="", tags=(key, f"{key}.row"))
            self.create_rectangle(px(6), middle - px(10), px(9), middle + px(10), outline="",
                                  tags=(key, f"{key}.marker"))
            self.create_text(px(26), middle, text=icon, fill=theme.TEXT, font=theme.ICON_FONT)
            self.create_text(px(48), middle, text=title, fill=theme.TEXT, anchor="w",
                             font=theme.BODY_FONT, tags=("title",))
        self.bind("<Button-1>", lambda e: self._at(e) and self.on_select(self._at(e)))
        self.bind("<Motion>", lambda e: self._point(self._at(e)))
        self.bind("<Leave>", lambda _e: self._point(""))
        self.set_collapsed(False)

    def _at(self, event: tk.Event) -> str:
        index = event.y // px(self.ROW)
        return self.entries[index][0] if 0 <= index < len(self.entries) else ""

    def _point(self, key: str) -> None:
        if key != self._hover:
            self._hover = key
            self._paint()

    def _paint(self) -> None:
        for key, _title, _icon in self.entries:
            on = key == self.active
            ground = theme.SELECTED if on else theme.HOVER if key == self._hover else theme.CHROME
            self.itemconfigure(f"{key}.row", fill=ground)
            self.itemconfigure(f"{key}.marker", fill=theme.ACCENT if on else ground)

    def set_active(self, key: str) -> None:
        self.active = key
        self._paint()

    def set_collapsed(self, collapsed: bool) -> None:
        self.collapsed = collapsed
        width = px(self.COLLAPSED_WIDTH if collapsed else self.EXPANDED_WIDTH)
        self.configure(width=width)
        for index, (key, _title, _icon) in enumerate(self.entries):
            self.coords(f"{key}.row", px(6), px(self.ROW) * index,
                        width - px(6), px(self.ROW) * (index + 1) - px(2))
        self.itemconfigure("title", state="hidden" if collapsed else "normal")
        self._paint()


class PageBook(tk.Frame):
    """The pages, one on screen at a time, each with its title above it.

    A page is a frame with a ``title``, told when it comes on screen
    (``entered``) and when it goes (``left``).
    """

    def __init__(self, parent: tk.Misc, on_change: Callable[[], None] | None = None) -> None:
        super().__init__(parent, background=theme.BG)
        self.on_change = on_change
        self.pages: dict[str, tk.Frame] = {}
        self.current = ""
        self._title = label(self, font=theme.TITLE_FONT)
        self._title.pack(anchor="w", padx=px(28), pady=(px(16), px(12)))

    def add(self, key: str, page: tk.Frame) -> None:
        self.pages[key] = page

    def show(self, key: str) -> None:
        if key not in self.pages or key == self.current:
            return
        previous = self.pages.get(self.current)
        if previous is not None:
            previous.pack_forget()
            previous.left()
        self.current = key
        page = self.pages[key]
        self._title.configure(text=page.title)
        page.pack(fill="both", expand=True, padx=(px(28), px(18)), pady=(0, px(14)))
        if self.on_change is not None:
            self.on_change()
        page.entered()


class Pill(tk.Label):
    """A status chip for the header: a dot and a few words."""

    DOT = "●"

    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent, text="", background=theme.SURFACE, foreground=theme.TEXT,
                         padx=px(12), pady=px(3), borderwidth=0)
        self._shown = ("", "")

    def show(self, text: str, dot: str | None = None) -> None:
        """``dot`` is a colour: the dot, and the words, are drawn in it."""
        wanted = (f"{self.DOT}  {text}" if dot else text, dot or theme.TEXT)
        if wanted != self._shown:
            self._shown = wanted
            self.configure(text=wanted[0], foreground=wanted[1])


class StatusBar(tk.Frame):
    """One line at the bottom of the window: what just happened, and which
    build this is, because a screenshot is how most of what the window does
    gets reported and a screenshot carries no log."""

    def __init__(self, parent: tk.Misc, version: str | None = None) -> None:
        super().__init__(parent, background=theme.CHROME)
        # Packed first: what is packed after a widget that expands gets what it
        # left, which for a long message is nothing.
        self.version = tk.Label(self, text=version or display_version(), anchor="e",
                                background=theme.CHROME, foreground=theme.MUTED,
                                padx=px(12), pady=px(4))
        self.version.pack(side="right")
        self.label = tk.Label(self, text="", anchor="w", background=theme.CHROME,
                              foreground=theme.TEXT, padx=px(12), pady=px(4))
        self.label.pack(side="left", fill="x", expand=True)

    def set(self, message: str, level: str = "info") -> None:
        self.label.configure(text=message,
                             foreground=LEVEL_COLORS.get(level, LEVEL_COLORS["info"]))


# ---------------------------------------------------------------------------
# drawing boxes on a picture
# ---------------------------------------------------------------------------

#: Red for the strip because it is the thing being placed; green for the keys
#: because they follow from it.
STRIP_COLOR = "#ff3b30"
CELL_COLOR = "#31d158"
#: A key whose ink is touching the edge of its crop. Amber rather than red: a
#: long label really can fill its key.
CELL_WARN_COLOR = "#ffb020"
HANDLE_FILL = "#ffffff"

HANDLE_CURSORS = {
    "nw": "top_left_corner", "n": "top_side", "ne": "top_right_corner",
    "e": "right_side", "se": "bottom_right_corner", "s": "bottom_side",
    "sw": "bottom_left_corner", "w": "left_side",
}

#: What an arrow key moves when no edge or corner was the last thing grabbed.
WHOLE = "move"
#: How far a press on the picture must move, in screen pixels, before it
#: starts a new box: a stray click must not replace the one that is there.
DRAW_AFTER = 5


class GeometryCanvas(tk.Frame):
    """The captured frame with the strip and its keys drawn on it, editable.

    ``view`` is which part of the frame is shown: ``"frame"`` all of it,
    ``"box"`` the box and a margin, ``"left"`` and ``"right"`` one end of the
    box, magnified to fill the canvas. Every coordinate goes through
    :class:`geometry.View`, so one lot of drag code serves them all.

    The key boxes are **not** computed here. They come from
    ``strip.cell_rects``, which is the function ``split_cells`` slices with, so
    what is on screen is what the reader will read.
    """

    def __init__(
        self,
        parent: tk.Misc,
        on_change: Callable[[object], None] | None = None,
        on_grab: Callable[[str], None] | None = None,
        view: str = "frame",
        height: int = 320,
    ) -> None:
        super().__init__(parent, background=theme.WELL)
        self.on_change = on_change
        self.on_grab = on_grab
        self.shows = view
        self.placeholder = ""
        #: The handle last grabbed, or :data:`WHOLE`: what the arrow keys move.
        self.grabbed = WHOLE
        self.canvas = tk.Canvas(self, width=1, height=px(height), highlightthickness=0,
                                background=theme.WELL, takefocus=1)
        self.canvas.pack(fill="both", expand=True)

        self._source_image = None        # the PIL image, loaded once per capture
        self._photo = None               # the PhotoImage Tk is showing
        self._photo_key: tuple | None = None
        self._geometry = None            # a StripGeometry
        self._warned: frozenset[int] = frozenset()
        self._drag: tuple[str, float, float] | None = None
        #: The part of the frame shown while dragging. A close-up follows the
        #: box, and following it mid-drag would carry the edge off from under
        #: the pointer.
        self._held: tuple[int, int, int, int] | None = None
        self._pending: str | None = None

        self.canvas.bind("<Configure>", self._on_configure)
        self.canvas.bind("<Button-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_motion)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Motion>", self._on_hover)

    # -- what is being shown -------------------------------------------------

    @property
    def can_draw(self) -> bool:
        return self.shows == "frame"

    @property
    def frame_size(self) -> tuple[int, int]:
        if self._source_image is None:
            return (0, 0)
        return (self._source_image.width, self._source_image.height)

    def set_image(self, image) -> None:
        """The captured picture, as a PIL image, or None."""
        self._source_image = image
        self._photo_key = None
        self.redraw()

    def set_placeholder(self, text: str) -> None:
        if text != self.placeholder:
            self.placeholder = text
            if self._source_image is None:
                self.redraw()

    def set_geometry(self, geometry) -> None:
        self._geometry = geometry
        self.redraw()

    def set_warnings(self, cells) -> None:
        """Key numbers, from 1, to draw in amber rather than green."""
        warned = frozenset(cells)
        if warned != self._warned:
            self._warned = warned
            self.redraw()

    def set_grabbed(self, handle: str) -> None:
        if handle != self.grabbed:
            self.grabbed = handle
            self.redraw()

    # -- drawing -------------------------------------------------------------

    def _source_rect(self) -> tuple[int, int, int, int]:
        from . import geometry as geo  # noqa: PLC0415 - avoids a cycle at import time

        if self._held is not None:
            return self._held
        width, height = self.frame_size
        if self.shows == "frame" or self._geometry is None:
            return (0, 0, width, height)
        x, y, w, h = geo.strip_pixels(self._geometry, width, height)
        # A margin, so that an edge has something beyond it to be judged by.
        margin = max(8, int(round(h * 0.6)))
        top, bottom = max(0, y - margin), min(height, y + h + margin)
        if self.shows == "box":
            left, right = max(0, x - margin), min(width, x + w + margin)
        else:
            # As much of the end as fills the canvas at this height.
            span = int(round((bottom - top) * max(1, self.canvas.winfo_width())
                             / max(1, self.canvas.winfo_height())))
            left = x - margin if self.shows == "left" else x + w + margin - span
            left = max(0, min(left, width - span))
            right = min(width, left + span)
        return (left, top, max(1, right - left), max(1, bottom - top))

    def view(self):
        """The mapping between frame pixels and this canvas, or None.

        Worked out when asked for rather than kept from the last redraw, which
        is debounced: a press in that tenth of a second would be mapped
        through the old scale and land where nobody clicked.
        """
        from . import geometry as geo  # noqa: PLC0415

        if self._source_image is None:
            return None
        return geo.fit_view(self._source_rect(), max(self.canvas.winfo_width(), 1),
                            max(self.canvas.winfo_height(), 1))

    def _on_configure(self, _event: tk.Event) -> None:
        # Scaling a 1280x960 picture on every step would stutter the drag.
        if self._pending is not None:
            self.after_cancel(self._pending)
        self._pending = self.after(60, self.redraw)

    def redraw(self) -> None:
        if self._pending is not None:
            self.after_cancel(self._pending)
            self._pending = None
        self.canvas.delete("all")
        view = self.view()
        if view is None:
            if self.placeholder:
                self.canvas.create_text(
                    self.canvas.winfo_width() / 2, self.canvas.winfo_height() / 2,
                    text=self.placeholder, fill=theme.MUTED, width=px(420), justify="center",
                    font=theme.BODY_FONT)
            return
        source = self._source_rect()
        key = (source, round(view.scale, 4))
        if key != self._photo_key:
            self._photo = _render_region(self._source_image, source, view.scale)
            self._photo_key = key
        self.canvas.create_image(view.offset_x, view.offset_y, anchor="nw", image=self._photo)
        self._draw_boxes(view)

    def _draw_boxes(self, view) -> None:
        from ..strip import cell_rects  # noqa: PLC0415 - pulls in cv2; not at import time

        if self._geometry is None:
            return
        frame_w, frame_h = self.frame_size
        for index, rect in enumerate(cell_rects((frame_h, frame_w, 3), self._geometry), start=1):
            warned = index in self._warned
            self.canvas.create_rectangle(
                *view.rect_to_canvas(rect.x, rect.y, rect.w, rect.h),
                outline=CELL_WARN_COLOR if warned else CELL_COLOR, width=2 if warned else 1,
                tags=("cell",))
        self._draw_frame(STRIP_COLOR)

    def _draw_frame(self, color: str) -> None:
        """The editable box's outline and its handles, the grabbed one filled."""
        from . import geometry as geo  # noqa: PLC0415

        x0, y0, x1, y1 = self.box_on_canvas()
        self.canvas.create_rectangle(x0, y0, x1, y1, outline=color, width=2, tags=("box",))
        half = px(4)
        for name, (x, y) in geo.handle_points(x0, y0, x1 - x0, y1 - y0).items():
            self.canvas.create_rectangle(
                x - half, y - half, x + half, y + half, outline=color, tags=("handle", name),
                fill=theme.ACCENT if name == self.grabbed else HANDLE_FILL)

    def box_on_canvas(self) -> tuple[float, float, float, float] | None:
        from . import geometry as geo  # noqa: PLC0415

        view = self.view()
        if view is None or self._geometry is None:
            return None
        return view.rect_to_canvas(*geo.strip_pixels(self._geometry, *self.frame_size))

    # -- mouse ---------------------------------------------------------------

    def _target(self, event: tk.Event) -> str:
        """What a press here would take hold of: a handle, the box, or nothing."""
        from . import geometry as geo  # noqa: PLC0415

        rect = self.box_on_canvas()
        if rect is None:
            return ""
        return geo.handle_at(event.x, event.y, rect) or (
            WHOLE if geo.inside(event.x, event.y, rect) else "")

    def _on_hover(self, event: tk.Event) -> None:
        target = self._target(event)
        self.canvas.configure(
            cursor=HANDLE_CURSORS.get(target, "fleur") if target
            else "crosshair" if self.can_draw and self._source_image is not None else "")

    def _on_press(self, event: tk.Event) -> None:
        self.canvas.focus_set()
        self._drag = None
        view = self.view()
        if view is None:
            return
        target = self._target(event)
        if target:
            self._drag = (target, event.x, event.y)
            self._held = self._source_rect()
            self.set_grabbed(target)
            if self.on_grab is not None:
                self.on_grab(target)
        elif self.can_draw:
            self._drag = ("draw", event.x, event.y)

    def _on_motion(self, event: tk.Event) -> None:
        from . import geometry as geo  # noqa: PLC0415

        view = self.view()
        if self._drag is None or view is None:
            return
        kind, start_x, start_y = self._drag
        size = self.frame_size
        if kind == "draw":
            if max(abs(event.x - start_x), abs(event.y - start_y)) < px(DRAW_AFTER):
                return
            updated = geo.geometry_from_pixels(
                self._template(), *view.to_frame(start_x, start_y),
                *view.to_frame(event.x, event.y), *size)
        elif kind == WHOLE:
            updated = geo.move(self._geometry, (event.x - start_x) / view.scale,
                               (event.y - start_y) / view.scale, *size)
            self._drag = (kind, event.x, event.y)
        else:
            updated = geo.drag_handle(self._geometry, kind, *view.to_frame(event.x, event.y),
                                      *size)
        self._geometry = updated
        self.redraw()
        if self.on_change is not None:
            self.on_change(updated)

    def _template(self):
        """What a newly drawn box takes its number of keys and its trim from."""
        return self._geometry

    def _on_release(self, _event: tk.Event) -> None:
        self._drag = None
        if self._held is not None:
            self._held = None
            self.redraw()


def _render_region(image, source: tuple[int, int, int, int], scale: float):
    """Crop a region of the frame and scale it for display.

    Enlarged with nearest-neighbour on purpose. The judgement being made is
    where one edge sits relative to another, a few pixels apart, and a smooth
    interpolation would invent a soft boundary that is not in the capture.
    """
    from PIL import Image, ImageTk  # noqa: PLC0415

    x, y, w, h = source
    region = image.crop((x, y, x + w, y + h))
    target = (max(1, int(round(w * scale))), max(1, int(round(h * scale))))
    if target != region.size:
        region = region.resize(target, Image.NEAREST if scale >= 1.0 else Image.BILINEAR)
    return ImageTk.PhotoImage(region)


#: One colour per NAV/COM box. Neither is anywhere near cyan, which is the
#: colour being measured under them.
RADIO_COLORS = {"com": "#ff9500", "nav": "#ff2d92"}


class RegionCanvas(GeometryCanvas):
    """The captured frame with the NAV/COM boxes on it; one of them editable.

    A box is a geometry with one cell and no trim
    (``geometry.region_geometry``), so drawing, moving and the handles are the
    strip editor's own code. What differs is what is drawn: the line between
    the box's two rows, each half numbered, the other box on the same display,
    and, tinted, the half ``dump-radios`` found selected.

    The halves are ``geometry.half_pixels``, which ``test_gui_geometry.py``
    checks against ``radios.half_rects``: the line is drawn where the counting
    splits, not where it looks as if it ought to.
    """

    def __init__(self, parent: tk.Misc, **kwargs) -> None:
        super().__init__(parent, **kwargs)
        self.label = ""
        self.color = STRIP_COLOR
        #: (label, (x, y, w, h) in fractions, colour) for the other boxes.
        self._others: list[tuple[str, tuple[float, float, float, float], str]] = []
        #: The row the last measurement picked: 1, 2, 0 (neither), or None.
        self.picked: int | None = None

    def show_box(self, label: str, color: str, geometry, others) -> None:
        self.label, self.color, self._others = label, color, list(others)
        self.set_geometry(geometry)

    def set_picked(self, row: int | None) -> None:
        if row != self.picked:
            self.picked = row
            self.redraw()

    def _template(self):
        from . import geometry as geo  # noqa: PLC0415

        return self._geometry or geo.region_geometry(0.0, 0.0, 0.01, 0.01)

    def _draw_boxes(self, view) -> None:
        from . import geometry as geo  # noqa: PLC0415

        for label, rect, color in self._others:
            x0, y0, x1, y1 = view.rect_to_canvas(
                *geo.strip_pixels(geo.region_geometry(*rect), *self.frame_size))
            self.canvas.create_rectangle(x0, y0, x1, y1, outline=color, dash=(4, 3))
            self.canvas.create_text(x0, y0 - px(3), anchor="sw", text=label, fill=color,
                                    font=theme.SMALL_FONT)
        if self._geometry is None:
            return
        x, y, w, h = geo.strip_pixels(self._geometry, *self.frame_size)
        halves = geo.half_pixels(x, y, w, h)
        x0, y0, x1, y1 = view.rect_to_canvas(x, y, w, h)
        if self.picked in (1, 2):
            # Stippled, because a canvas has no transparency and the digits
            # under the tint are what it is about.
            self.canvas.create_rectangle(
                *view.rect_to_canvas(*halves[self.picked - 1]), outline="", fill=self.color,
                stipple="gray25", tags=("picked",))
        middle = view.to_canvas(x, y + h / 2.0)[1]
        self.canvas.create_line(x0, middle, x1, middle, fill=self.color, dash=(3, 2),
                                tags=("midline",))
        if y1 - y0 >= px(28):
            for number, half in enumerate(halves, start=1):
                hx0, hy0, _hx1, hy1 = view.rect_to_canvas(*half)
                self.canvas.create_text(hx0 - px(6), (hy0 + hy1) / 2, anchor="e",
                                        text=str(number), fill=self.color,
                                        font=theme.SMALL_FONT)
        self.canvas.create_text(x0, y0 - px(5), anchor="sw", text=self.label, fill=self.color,
                                font=theme.SMALL_FONT)
        self._draw_frame(self.color)
