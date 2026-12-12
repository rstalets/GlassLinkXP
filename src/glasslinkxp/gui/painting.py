"""Two things Windows does to a Tk window unless it is told not to.

**It repaints every widget on every step of a resize.** Tk registers its
window classes with ``CS_HREDRAW | CS_VREDRAW``, which tells Windows that the
whole of a window is out of date whenever its size changes -- each label and
button in it included, moved or not. Tk does not need that: every one of its
widgets redraws itself when its own size changes, as it has to on systems
without the flags. Clearing them took a page of 68 widgets from 57 ms a step
to 18.

**It draws the window at 100% and enlarges the result** on a display scaled to
anything else, which blurs the text, and the pictures that an edge is judged
on to the pixel.

No Tk in here; the calls are injected in the tests.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Callable
from typing import Any

LOG = logging.getLogger("glasslinkxp.gui")

CS_VREDRAW, CS_HREDRAW = 0x0001, 0x0002
GCL_STYLE = -26


def repaint_only_what_changed(
    root: Any, *, platform: str = sys.platform,
    get_style: Callable[[int], int] | None = None,
    set_style: Callable[[int, int], None] | None = None,
) -> None:
    """Clear the repaint-everything flags of ``root``'s two window classes: the
    one its title bar belongs to, and the one every widget has.

    Called each time the window is mapped, like the title bar's colours: the
    outer window only exists once the window has been shown.
    """
    if platform != "win32":
        return
    get_style, set_style = get_style or _get_class_style, set_style or _set_class_style
    for hwnd in (int(str(root.wm_frame()), 16), root.winfo_id()):
        style = get_style(hwnd)
        if style & (CS_VREDRAW | CS_HREDRAW):
            set_style(hwnd, style & ~(CS_VREDRAW | CS_HREDRAW))


def follow_display_scaling(platform: str = sys.platform) -> None:
    """Draw at the display's own resolution. Before the first window is made."""
    if platform != "win32":
        return
    import ctypes  # noqa: PLC0415 - Windows only

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):  # before Windows 8.1, or already set
        LOG.info("display scaling left to Windows")


def _get_class_style(hwnd: int) -> int:
    import ctypes  # noqa: PLC0415 - Windows only
    from ctypes import wintypes  # noqa: PLC0415

    get = ctypes.windll.user32.GetClassLongW
    get.argtypes, get.restype = (wintypes.HWND, ctypes.c_int), wintypes.DWORD
    return int(get(hwnd, GCL_STYLE))


def _set_class_style(hwnd: int, style: int) -> None:
    import ctypes  # noqa: PLC0415 - Windows only
    from ctypes import wintypes  # noqa: PLC0415

    put = ctypes.windll.user32.SetClassLongW
    put.argtypes = (wintypes.HWND, ctypes.c_int, ctypes.c_long)
    put.restype = wintypes.DWORD
    put(hwnd, GCL_STYLE, style)
