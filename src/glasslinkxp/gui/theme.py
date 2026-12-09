"""The window's look: Sun Valley dark, plus the colours ttk does not reach.

``sv_ttk`` styles every ttk widget. A few widgets here are plain Tk -- the
log panes, the picture canvases, the softkey board's cells, the navigation
menu -- because they need colours set per item, and those take theirs from
the constants below so the two halves agree. :func:`apply` is called once,
before any widget is built: the ``option_add`` defaults only reach widgets
created after it.

If Sun Valley cannot load (it is a dependency, so this means a broken
install), the window still opens, in the platform's own theme with these
colours on the Tk widgets -- readable, if mismatched. A window that will not
open is worse than one that looks wrong.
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
#: Raised surfaces: the navigation menu, the header, the status bar.
CHROME = "#202020"
#: Cards and inputs.
SURFACE = "#2b2b2b"
#: Hover and selection in the navigation menu.
HOVER = "#2d2d2d"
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
TITLE_FONT = "GlassLinkTitle"
HEADING_FONT = "GlassLinkHeading"
BIG_FONT = "GlassLinkBig"
SMALL_FONT = "GlassLinkSmall"
ICON_FONT = "GlassLinkIcon"
#: The softkey board: a fixed-pitch face, as the G1000 draws them.
KEY_FONT = "GlassLinkKey"


def _family(root: tk.Misc, *candidates: str) -> str:
    available = set(tkfont.families(root))
    for name in candidates:
        if name in available:
            return name
    return tkfont.nametofont("TkDefaultFont", root=root).actual("family")


def apply(root: tk.Tk) -> bool:
    """Theme ``root``. True if Sun Valley loaded."""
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
    for name, family, size, weight in (
        (TITLE_FONT, display, 20, "bold"),
        (HEADING_FONT, body, 11, "bold"),
        (BIG_FONT, display, 15, "bold"),
        (SMALL_FONT, body, 9, "normal"),
        (ICON_FONT, symbols, 13, "normal"),
        (KEY_FONT, mono, 10, "bold"),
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
        ("*Listbox.background", SURFACE), ("*Listbox.foreground", TEXT),
        ("*Menu.background", SURFACE), ("*Menu.foreground", TEXT),
    ):
        root.option_add(pattern, value)

    style = ttk.Style(root)
    style.configure("Muted.TLabel", foreground=MUTED)
    style.configure("Small.TLabel", foreground=MUTED, font=SMALL_FONT)
    style.configure("Title.TLabel", font=TITLE_FONT)
    style.configure("Heading.TLabel", font=HEADING_FONT)
    style.configure("Big.TLabel", font=BIG_FONT)
    style.configure("Ok.TLabel", foreground=OK)
    style.configure("Warn.TLabel", foreground=WARN)
    style.configure("Error.TLabel", foreground=ERROR)
    style.configure("Chrome.TFrame", background=CHROME)
    style.configure("Chrome.TLabel", background=CHROME)
    style.configure("ChromeMuted.TLabel", background=CHROME, foreground=MUTED)
    return loaded
