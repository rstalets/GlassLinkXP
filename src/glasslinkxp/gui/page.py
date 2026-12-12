"""What every page of the window has in common."""

from __future__ import annotations

import os
import subprocess
import sys
import tkinter as tk
from pathlib import Path

from . import theme


class Page(tk.Frame):
    """One entry in the menu.

    A page only works while it is on screen. A change to the configuration or
    the profiles marks a hidden one stale and it is refreshed when it is next
    shown; what the daemon says is passed only to the page being looked at.
    """

    #: What ``app.show_page`` calls it.
    key = ""
    title = ""
    icon = ""

    def __init__(self, app) -> None:
        super().__init__(app.pages, background=theme.BG)
        self.app = app
        self.on_screen = False
        self._stale = True

    def changed(self) -> None:
        """The configuration or a profile changed."""
        if self.on_screen:
            self.refresh()
        else:
            self._stale = True

    def entered(self) -> None:
        """The page came on screen."""
        self.on_screen = True
        if self._stale:
            self._stale = False
            self.refresh()
        self.status_changed()

    def left(self) -> None:
        """Another page took its place."""
        self.on_screen = False

    def unsaved_work(self) -> str:
        """What closing the window now would lose, as "the ..."; "" for nothing."""
        return ""

    def refresh(self) -> None:
        """Show the configuration and profiles as they are now."""

    def status_changed(self) -> None:
        """Show what the daemon has said; only called while on screen."""


def open_file(path: Path) -> str:
    """Open a text file in the default editor. Returns "" or what went wrong."""
    try:
        if sys.platform == "win32":
            try:
                os.startfile(str(path))  # type: ignore[attr-defined]  # noqa: S606
            except OSError:  # nothing is registered for .toml
                subprocess.Popen(["notepad.exe", str(path)])  # noqa: S603,S607
        else:
            opener = "open" if sys.platform == "darwin" else "xdg-open"
            subprocess.Popen([opener, str(path)])  # noqa: S603
    except OSError as exc:
        return str(exc)
    return ""
