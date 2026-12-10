"""The window's title bar, drawn by Windows in the header's colour.

Windows draws a Tk window's title bar itself, and by default draws it white,
which sat as a bright band over a dark window. The fix is to ask the Desktop
Window Manager to draw it differently, not to draw our own: a frameless window
(``overrideredirect``) with a hand-made bar loses snapping, the resize edges,
the taskbar entry and Alt-Tab under Tk, which are all things Windows does for
the real one.

Two requests, made on the window's outer frame (``wm frame``), each of which
fails harmlessly where it is not supported:

* **Dark mode** (``DWMWA_USE_IMMERSIVE_DARK_MODE``, 20) -- the dark title bar
  and dark min/max/close glyphs. Windows 11 and recent Windows 10; Windows 10
  builds before 20H1 used 19 for the same thing, so 19 is the fallback.
* **The caption and its text in our colours** (``DWMWA_CAPTION_COLOR``, 35,
  and ``DWMWA_TEXT_COLOR``, 36) -- so the bar is exactly the header's
  ``theme.CHROME`` and the two read as one band. Windows 11 (build 22000)
  only; on Windows 10 the dark-mode bar is the nearest there is.

The attribute numbers are the ``dwmapi.h`` values; Microsoft's page
(``DWMWINDOWATTRIBUTE``) documents both for Windows 11 build 22000 on. Read,
not run: nothing here has a Windows to call them on, which is why the call is
injected and the decisions are tested over a fake.

No Tk imported here: ``apply`` is handed the root and only asks it for
``wm_frame()``.
"""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass
from typing import Any, Callable

LOG = logging.getLogger("glasslinkxp.gui")

DWMWA_USE_IMMERSIVE_DARK_MODE = 20
#: The same attribute on Windows 10 builds before 20H1.
DWMWA_USE_IMMERSIVE_DARK_MODE_OLD = 19
DWMWA_CAPTION_COLOR = 35
DWMWA_TEXT_COLOR = 36

#: ``(hwnd, attribute, value) -> succeeded``. BOOL and COLORREF are both a
#: 32-bit value, so one signature covers every attribute used here.
SetAttribute = Callable[[int, int, int], bool]


@dataclass(frozen=True)
class Outcome:
    #: The bar is in dark mode.
    dark: bool
    #: The bar is in the header's own colour (Windows 11).
    coloured: bool


def colorref(colour: str) -> int:
    """``#rrggbb`` as a Win32 COLORREF, which is 0x00BBGGRR."""
    value = colour.lstrip("#")
    if len(value) != 6:
        raise ValueError(f"not a #rrggbb colour: {colour!r}")
    red, green, blue = (int(value[i:i + 2], 16) for i in (0, 2, 4))
    return red | (green << 8) | (blue << 16)


def darken(hwnd: int, caption: str, text: str, set_attribute: SetAttribute) -> Outcome:
    """Ask for a dark title bar, in ``caption`` with ``text`` on it."""
    dark = (set_attribute(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, 1)
            or set_attribute(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE_OLD, 1))
    coloured = set_attribute(hwnd, DWMWA_CAPTION_COLOR, colorref(caption))
    if coloured:
        set_attribute(hwnd, DWMWA_TEXT_COLOR, colorref(text))
    return Outcome(dark=dark, coloured=coloured)


def apply(root: Any, caption: str, text: str, *, platform: str = sys.platform,
          set_attribute: SetAttribute | None = None,
          redraw: Callable[[int], None] | None = None) -> Outcome | None:
    """Darken ``root``'s title bar. None off Windows, where the bar is not ours.

    Called each time the window is mapped: the outer frame is only certain to
    exist once the window has been shown, and a frame Tk replaces later would
    come back white. Setting the same attributes again is harmless.
    """
    if platform != "win32":
        return None
    hwnd = int(str(root.wm_frame()), 16)
    outcome = darken(hwnd, caption, text, set_attribute or _dwm_set_attribute)
    # Windows repaints the frame on its next redraw; asking for one now keeps
    # a white bar from staying up until the window is next resized or focused.
    (redraw or _redraw_frame)(hwnd)
    if not outcome.dark and not outcome.coloured:
        LOG.info("title bar left as Windows draws it: dark title bars need Windows 10 "
                 "20H1 or later")
    return outcome


def _dwm_set_attribute(hwnd: int, attribute: int, value: int) -> bool:  # pragma: no cover
    import ctypes  # noqa: PLC0415 - Windows only
    from ctypes import wintypes  # noqa: PLC0415

    data = wintypes.DWORD(value)
    result = ctypes.windll.dwmapi.DwmSetWindowAttribute(
        wintypes.HWND(hwnd), wintypes.DWORD(attribute), ctypes.byref(data),
        ctypes.sizeof(data))
    return result == 0


def _redraw_frame(hwnd: int) -> None:  # pragma: no cover
    import ctypes  # noqa: PLC0415 - Windows only

    SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE, SWP_FRAMECHANGED = (
        0x0001, 0x0002, 0x0004, 0x0010, 0x0020)
    ctypes.windll.user32.SetWindowPos(
        hwnd, None, 0, 0, 0, 0,
        SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED)
