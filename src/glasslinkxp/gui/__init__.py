"""Graphical front end for the G1000 softkey daemon.

The daemon is a command line program and always will be -- it has to run
unattended, next to a flight simulator, and be scriptable. But most of the
people it is for are pilots rather than programmers, and asking them to type

    .\\glasslinkxp -c config.toml calibrate --out calibration

to find out where the softkey strip is, and then to edit a TOML file by hand
to say what they found, is asking a great deal.

So this is a window over the same commands. It does not reimplement any of
them: every button spawns the CLI and shows what it said, which means the GUI
cannot drift into doing something subtly different from what the documentation
describes, and a problem reproduced in the GUI can be reproduced on the
command line -- the exact command is printed above each run's output.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

TK_MISSING = """\
The graphical interface needs Python's Tk support, which this Python does not
have.

  interpreter: {executable}

On Windows the installer from python.org includes it as standard, and so do
the Python builds uv downloads. If this is a Linux machine, Tk is usually a
separate package -- python3-tk on Debian and Ubuntu, python3-tkinter on
Fedora.

Everything the GUI does can also be done from the command line, which needs
none of this:

    python -m glasslinkxp.main --help
"""


def launch(config_path: str | Path | None = None, tray: bool = False) -> int:
    """Open the window. Returns a process exit code.

    ``tray`` is ``gui --tray``: open hidden in the notification area, with
    monitoring started -- what the Windows login entry runs.
    """
    try:
        import tkinter as tk
        from tkinter import ttk
    except ImportError:
        print(TK_MISSING.format(executable=sys.executable or "unknown"), file=sys.stderr)
        return 2

    from . import instance
    from . import tray as traymod
    from .app import build
    from .prefs import project_root

    # One window per session: a second launch hands over to the first rather
    # than starting a second daemon over the same pop-outs (see instance.py).
    guard = instance.Guard.default()
    proceed, message = instance.hand_over(guard, background=tray)
    if not proceed:
        if message:
            print(message, file=sys.stderr)
            if message == instance.ALREADY_RUNNING:
                _tell(tk, message)  # under pythonw.exe stderr goes nowhere
        return 0

    if tray:
        # A login entry has no working directory of its own -- the desktop
        # shortcut sets one, the Run key cannot -- and the "Open folder"
        # buttons resolve the folders the children write relative to it. So
        # resolve -c first, then stand where the shortcut would have.
        if config_path:
            config_path = Path(config_path).resolve()
        try:
            os.chdir(project_root())
        except OSError:
            pass

    backend, why_not = traymod.load_backend()
    if why_not and tray:
        print(f"GlassLinkXP: no notification-area icon -- {why_not}.", file=sys.stderr)
    # Before the first window: notifications and the taskbar button say
    # "GlassLinkXP" rather than "Python" (see appid.py).
    from . import appid

    appid.register()
    app = None
    try:
        root = tk.Tk()
        if tray:
            root.withdraw()  # before anything is drawn, so nothing flashes up
        _use_native_theme(ttk.Style(root))
        app = build(root, config_path, tray_backend=backend, background=tray)
        guard.serve(app.post_action)
        root.mainloop()
    finally:
        # The icon's thread is a daemon thread, but stopping it is what takes
        # the icon out of the notification area; left to process exit, a
        # dead icon lingers there until the mouse passes over it.
        if app is not None and app.tray is not None:
            app.tray.stop()
        guard.close()
    return 0


def _tell(tk, message: str) -> None:
    """A message box with no window behind it, for a launch that is not opening one."""
    try:
        from tkinter import messagebox

        root = tk.Tk()
        root.withdraw()
        messagebox.showinfo("GlassLinkXP", message, parent=root)
        root.destroy()
    except Exception:  # noqa: BLE001 - nothing more can be done to be heard
        pass


def _use_native_theme(style) -> None:
    """Prefer the platform's own ttk theme over Tk's 1990s default.

    'vista' on Windows and 'aqua' on macOS are what every other application
    there looks like; 'clam' is the least dated of the ones that exist
    everywhere else. Failing to set a theme is not worth an error -- it only
    means the window looks plain.
    """
    available = set(style.theme_names())
    for name in ("vista", "aqua", "clam", "default"):
        if name in available:
            try:
                style.theme_use(name)
            except Exception:  # noqa: BLE001 - cosmetic only
                continue
            return
