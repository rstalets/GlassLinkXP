"""The window's look: Sun Valley dark, plus the colours and sizes ttk does not
reach.

``sv_ttk`` draws the buttons, switches and drop-downs. Everything that
stretches with the window -- panels, boards, lists, entry boxes, scrollbars --
is plain Tk in the colours below. That split is not taste: Sun Valley draws its
widgets by tiling images, so a stretched one costs time in proportion to its
area on every step of a resize. Measured on Windows, a button across the
window was 35 ms a step, an entry box 15 and a panel 5 to 17, where a plain
frame or a button at its own size is about 1. **Never let a ttk control
fill.** ``tests/test_gui_app.py`` checks it.

If Sun Valley cannot load (it is a dependency, so this means a broken
install), the window still opens, in the platform's own theme with these
colours on the Tk widgets -- readable, if mismatched.
"""

from __future__ import annotations

import logging
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

LOG = logging.getLogger(__name__)

# -- palette -------------------------------------------------------------------
#: Sun Valley dark's own background, so Tk widgets sit flush with ttk ones.
BG = "#1c1c1c"
#: The navigation menu, the header, the status bar.
CHROME = "#202020"
#: A group of controls standing on the page.
PANEL = "#242424"
#: Inputs and raised controls.
SURFACE = "#2e2e2e"
#: Hover and selection in the navigation menu and lists.
HOVER = "#2a2a2a"
SELECTED = "#333333"
BORDER = "#3a3a3a"
#: Logs and pictures: a step darker than the page, so content reads as content.
WELL = "#141414"
TEXT = "#fafafa"
MUTED = "#9d9d9d"
#: Sun Valley dark's accent, used for "selected" and the primary button.
ACCENT = "#57c8ff"
OK = "#6ccb5f"
WARN = "#f2c94c"
ERROR = "#ff6b6b"

#: Fonts, created by :func:`apply`. Names rather than objects so a widget can
#: be given one before or after the root exists without holding a reference.
BODY_FONT = "GlassLinkBody"
TITLE_FONT = "GlassLinkTitle"
HEADING_FONT = "GlassLinkHeading"
BIG_FONT = "GlassLinkBig"
SMALL_FONT = "GlassLinkSmall"
ICON_FONT = "GlassLinkIcon"
#: The softkey board, largest first: one face, at the largest size that fits a
#: whole row. Narrow, because PROCEDURE has to fit one key of the smallest
#: window.
KEY_FONTS = tuple(f"GlassLinkKey{size}" for size in (11, 10, 9, 8, 7))
#: The same for the small pictures of a page, narrower still.
KEY_SMALL_FONTS = tuple(f"GlassLinkSmallKey{size}" for size in (9, 8, 7, 6))
LOG_FONT = "GlassLinkLog"

#: Screen pixels to one of the sizes in the code, which are for 100% display
#: scaling. Set by :func:`apply`.
_scale = 1.0


def px(size: float) -> int:
    """``size`` pixels as designed at 100% display scaling, at this one."""
    return int(round(size * _scale))


def _family(root: tk.Misc, *candidates: str) -> str:
    available = set(tkfont.families(root))
    for name in candidates:
        if name in available:
            return name
    return tkfont.nametofont("TkDefaultFont", root=root).actual("family")


def apply(root: tk.Tk) -> bool:
    """Theme ``root``. True if Sun Valley loaded."""
    global _scale
    _scale = max(1.0, round(root.winfo_fpixels("1i") / 96.0, 2))
    loaded = True
    try:
        import sv_ttk  # noqa: PLC0415 - optional at import time, see the docstring

        sv_ttk.set_theme("dark", root)
    except Exception as exc:  # noqa: BLE001 - a broken theme must not stop the window
        LOG.warning("dark theme unavailable (%s); using the platform theme", exc)
        loaded = False

    body = _family(root, "Segoe UI Variable Text", "Segoe UI", "SF Pro Text", "Inter",
                   "Cantarell", "DejaVu Sans")
    display = _family(root, "Segoe UI Variable Display", "Segoe UI Semibold", "Segoe UI",
                      body)
    mono = _family(root, "Cascadia Mono", "Consolas", "SF Mono", "DejaVu Sans Mono")
    symbols = _family(root, "Segoe Fluent Icons", "Segoe MDL2 Assets", "Segoe UI Symbol",
                      "DejaVu Sans", body)
    narrow = ("Arial Narrow", "DejaVu Sans Condensed", body)
    key = _family(root, "Bahnschrift SemiCondensed", *narrow)
    small_key = _family(root, "Bahnschrift Condensed", *narrow)
    for name, family, size, weight in (
        (BODY_FONT, body, 10, "normal"),
        (TITLE_FONT, display, 20, "bold"),
        (HEADING_FONT, body, 11, "bold"),
        (BIG_FONT, display, 15, "bold"),
        (SMALL_FONT, body, 9, "normal"),
        (ICON_FONT, symbols, 13, "normal"),
        *((name, key, int(name.removeprefix("GlassLinkKey")), "normal") for name in KEY_FONTS),
        *((name, small_key, int(name.removeprefix("GlassLinkSmallKey")), "normal")
          for name in KEY_SMALL_FONTS),
        (LOG_FONT, mono, 9, "normal"),
    ):
        # Through Tcl, not tkfont.Font: a Font object this function created
        # deletes its named font when it is garbage-collected, which is as
        # soon as this loop moves on -- and every style naming it then falls
        # back to the default font without a word.
        verb = "configure" if name in root.tk.splitlist(root.tk.call("font", "names")) \
            else "create"
        root.tk.call("font", verb, name, "-family", family, "-size", size,
                     "-weight", weight)

    root.configure(background=BG)
    # Plain Tk widgets made from here on: dark by default.
    for pattern, value in (
        ("*Text.background", WELL), ("*Text.foreground", TEXT),
        ("*Text.insertBackground", TEXT), ("*Text.selectBackground", "#2f4f6f"),
        ("*Text.highlightThickness", 0), ("*Text.borderWidth", 0),
        ("*Canvas.background", BG), ("*Canvas.highlightThickness", 0),
        ("*Label.font", BODY_FONT), ("*Entry.font", BODY_FONT),
        ("*Menu.background", SURFACE), ("*Menu.foreground", TEXT),
    ):
        root.option_add(pattern, value)

    # Sun Valley's own fonts are sized in pixels, which do not follow the
    # display's scaling the way points do.
    style = ttk.Style(root)
    for name in ("TButton", "Accent.TButton", "TCheckbutton", "Switch.TCheckbutton",
                 "Panel.Switch.TCheckbutton", "TCombobox"):
        style.configure(name, font=BODY_FONT)
    style.configure("Panel.Switch.TCheckbutton", background=PANEL)
    root.option_add("*TCombobox*Listbox.font", BODY_FONT)
    return loaded
