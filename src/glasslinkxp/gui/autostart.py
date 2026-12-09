"""Start GlassLinkXP in the tray when the user logs in to Windows.

A per-user ``Run`` entry -- ``HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run``,
value ``GlassLinkXP`` -- holding a command line that opens the window hidden
in the notification area with monitoring started:

    "<install>\\.venv\\Scripts\\pythonw.exe" -m glasslinkxp.gui -c "<config.toml>" --tray

**The registry is the only record.** Whether autostart is on is read back from
the registry every time it is asked, never kept in the preferences, because a
copy is a second answer that can disagree with the first -- and the user can
delete the entry from Task Manager's Startup tab without telling us.

**Why ``-m glasslinkxp.gui`` and not ``-m glasslinkxp.main ... gui``.** Both
accept ``--tray``. But ``main`` loads the config before it opens anything, and
refuses a file that exists and does not validate -- correctly, on a command
line -- by logging an error and exiting 2. Under ``pythonw.exe`` at login
that is a process that writes to a stderr that does not exist and leaves: no
window, no icon, nothing to say GlassLinkXP did not start (measured on Linux:
``main -c broken.toml gui`` exits 2 without opening a window). ``glasslinkxp.gui``
is what the desktop shortcut runs (``glasslinkxp-gui.cmd``); it opens the
window and says what is wrong with the file. Logging in should behave like
double-clicking the shortcut, with ``--tray`` added.

No ``winreg`` at import time, and the registry is behind :class:`Registry` so
the logic -- building and quoting the line, reading it back, noticing an
entry left behind by an install somewhere else -- is tested on Linux against a
fake.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Callable, Protocol

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "GlassLinkXP"

#: What the entry runs, after the interpreter. ``-c`` and the path are
#: inserted between the module and ``--tray`` when a config file is open.
MODULE = "glasslinkxp.gui"
TRAY_FLAG = "--tray"

OFF = "off"
ON = "on"
STALE = "stale"
UNAVAILABLE = "unavailable"


class Registry(Protocol):
    """The three things this needs from the Run key."""

    def read(self, name: str) -> str | None: ...

    def write(self, name: str, value: str) -> None: ...

    def delete(self, name: str) -> None: ...


class WinregRegistry:
    """``HKCU\\...\\Run`` through the standard library's ``winreg``.

    Never executed here -- there is no Windows to run it on.
    """

    def __init__(self, key: str = RUN_KEY) -> None:
        self.key = key

    def read(self, name: str) -> str | None:
        import winreg  # noqa: PLC0415 - Windows only

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.key) as handle:
                value, kind = winreg.QueryValueEx(handle, name)
        except FileNotFoundError:
            return None
        return str(value) if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) else None

    def write(self, name: str, value: str) -> None:
        import winreg  # noqa: PLC0415

        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, self.key, 0,
                                winreg.KEY_SET_VALUE) as handle:
            winreg.SetValueEx(handle, name, 0, winreg.REG_SZ, value)

    def delete(self, name: str) -> None:
        import winreg  # noqa: PLC0415

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.key, 0,
                                winreg.KEY_SET_VALUE) as handle:
                winreg.DeleteValue(handle, name)
        except FileNotFoundError:
            pass


# -- the command line ----------------------------------------------------------


def quote(argument: str) -> str:
    """One argument, quoted the way the Microsoft C runtime splits it.

    Always quoted, even with no space in it: the interpreter's path is the
    one place where Windows itself, not the C runtime, decides where the
    program name ends, and an unquoted ``C:\\Program Files\\...`` is ambiguous
    to it. Inside the quotes, backslashes are literal *except* in front of a
    quote, where they double -- so a run of them before an embedded quote, or
    before the closing one, is doubled.
    """
    out = ['"']
    backslashes = 0
    for char in argument:
        if char == "\\":
            backslashes += 1
            continue
        if char == '"':
            out.append("\\" * (backslashes * 2 + 1) + '"')
        else:
            out.append("\\" * backslashes + char)
        backslashes = 0
    out.append("\\" * (backslashes * 2) + '"')
    return "".join(out)


def split(command_line: str) -> list[str]:
    """The inverse of :func:`quote` over a whole line: the C runtime's rules.

    Needed to read an existing entry back -- to tell "ours, for this
    install" from "ours, for an install that has since moved" -- and, in the
    tests, to check :func:`build_command` round-trips through the same rules
    the interpreter will split it with.
    """
    args: list[str] = []
    current: list[str] = []
    in_quotes = False
    have_arg = False
    i = 0
    n = len(command_line)
    while i < n:
        char = command_line[i]
        if char == "\\":
            start = i
            while i < n and command_line[i] == "\\":
                i += 1
            count = i - start
            if i < n and command_line[i] == '"':
                current.append("\\" * (count // 2))
                if count % 2:
                    current.append('"')
                    i += 1
                have_arg = True
                continue
            current.append("\\" * count)
            have_arg = True
            continue
        if char == '"':
            if in_quotes and i + 1 < n and command_line[i + 1] == '"':
                current.append('"')  # "" inside quotes is a literal quote
                i += 2
                continue
            in_quotes = not in_quotes
            have_arg = True
            i += 1
            continue
        if char in " \t" and not in_quotes:
            if have_arg:
                args.append("".join(current))
                current = []
                have_arg = False
            i += 1
            continue
        current.append(char)
        have_arg = True
        i += 1
    if have_arg:
        args.append("".join(current))
    return args


def gui_arguments(config: str | os.PathLike[str] | None) -> list[str]:
    """Everything after the interpreter: ``-m glasslinkxp.gui [-c X] --tray``.

    Kept apart from the quoting so a test can feed exactly this through
    ``glasslinkxp.gui.__main__``'s own parser.
    """
    args = ["-m", MODULE]
    if config:
        args += ["-c", str(config)]
    args.append(TRAY_FLAG)
    return args


def build_command(interpreter: str, config: str | os.PathLike[str] | None) -> str:
    """The value to store: the windowless interpreter and the tray launch."""
    args = gui_arguments(config)
    rendered = [quote(interpreter), args[0], args[1]]
    rest = args[2:]
    if config:
        rendered += [rest[0], quote(rest[1])]
        rest = rest[2:]
    rendered += rest
    return " ".join(rendered)


def windowless_interpreter(executable: str | None = None,
                           exists: Callable[[Path], bool] = Path.exists) -> str:
    """``pythonw.exe`` beside the running interpreter, if there is one.

    The GUI normally *is* running under ``pythonw.exe`` (``glasslinkxp-gui.cmd``
    starts it that way), in which case this is that. Started from a console
    -- ``glasslinkxp gui`` -- it is ``python.exe``, and an entry pointing at
    that would open a console window at every login, so the sibling is
    preferred whenever it exists.
    """
    executable = executable or sys.executable or "pythonw.exe"
    path = Path(executable)
    if path.name.lower().startswith("pythonw"):
        return str(path)
    if path.name.lower().startswith("python"):
        sibling = path.with_name("pythonw" + path.suffix)
        if exists(sibling):
            return str(sibling)
    return str(path)


# -- reading it back -----------------------------------------------------------


def _same_path(a: str, b: str) -> bool:
    """Windows paths compare without regard to case or slash direction."""
    return (PureWindowsPath(a).as_posix().casefold()
            == PureWindowsPath(b).as_posix().casefold())


def same_command(registered: str, wanted: str) -> bool:
    """Whether two entries launch the same thing, give or take spelling."""
    a, b = split(registered), split(wanted)
    if len(a) != len(b):
        return False
    return all(_same_path(x, y) for x, y in zip(a, b))


@dataclass(frozen=True)
class Status:
    """Whether autostart is on, as the registry says right now."""

    state: str
    #: The command line we would register for this install and config.
    wanted: str = ""
    #: What is registered under our name now, if anything.
    registered: str = ""
    #: For ``UNAVAILABLE``: why the checkbox is disabled.
    reason: str = ""

    @property
    def enabled(self) -> bool:
        """Whether the checkbox should be ticked: anything registered is "on",
        stale or not -- the user did turn it on, just from somewhere else."""
        return self.state in (ON, STALE)

    def describe(self) -> str:
        """One line for the window, saying what the state means."""
        if self.state == UNAVAILABLE:
            return self.reason
        if self.state == OFF:
            return "GlassLinkXP does not start when you log in."
        if self.state == ON:
            return "GlassLinkXP starts in the notification area when you log in."
        return ("An entry from another GlassLinkXP install, or for another configuration "
                f"file, starts at login: {self.registered}")


def unavailable_reason(platform: str | None = None) -> str:
    """"" where autostart can work, else why not -- for the disabled checkbox."""
    platform = platform or sys.platform
    if platform == "win32":
        return ""
    return "Starting at login is a Windows feature (a per-user Run entry in the registry)."


def status(registry: Registry | None, wanted: str) -> Status:
    """Read the entry back. ``registry`` None -- off Windows, see
    :func:`default_registry` -- is ``UNAVAILABLE``, with the reason."""
    if registry is None:
        return Status(UNAVAILABLE, wanted=wanted,
                      reason=unavailable_reason() or "No registry is available.")
    try:
        registered = registry.read(VALUE_NAME)
    except OSError as exc:
        return Status(UNAVAILABLE, wanted=wanted,
                      reason=f"Could not read the startup entry: {exc}")
    if not registered:
        return Status(OFF, wanted=wanted)
    if same_command(registered, wanted):
        return Status(ON, wanted=wanted, registered=registered)
    return Status(STALE, wanted=wanted, registered=registered)


def enable(registry: Registry, wanted: str) -> None:
    """Register (or re-point) the entry. Raises ``OSError`` on failure."""
    registry.write(VALUE_NAME, wanted)


def disable(registry: Registry) -> None:
    registry.delete(VALUE_NAME)


def default_registry(platform: str | None = None) -> Registry | None:
    """The real Run key on Windows; None anywhere else."""
    return WinregRegistry() if (platform or sys.platform) == "win32" else None
