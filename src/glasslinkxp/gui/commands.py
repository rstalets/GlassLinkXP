"""Every CLI subcommand the GUI can launch, described as data.

The GUI does not call ``cmd_run`` and friends in-process. It spawns
``python -m glasslinkxp.main ...`` and reads the output back, for three
reasons:

* ``cmd_run`` installs SIGINT/SIGTERM handlers, and ``signal.signal`` only
  works on the main thread -- which Tk owns.
* Stopping is then something the operating system delivers -- the daemon's
  stdin closing (``run --stop-on-eof``), with a signal as the fallback -- so
  the daemon shuts down through the same path Ctrl-C uses, the ``finally``
  block that closes the publisher, the Tesseract API and the capture sources
  still runs, and a GUI that dies takes its daemon with it.
* An OCR or capture crash takes the child down, not the window the user is
  looking at.

The window's job is therefore to build an argv the CLI accepts. The commands
it uses are declared here once, and ``tests/test_gui_commands.py`` feeds every
argv this module can produce through the real ``build_parser()``, and holds
:data:`NOT_OFFERED` to naming every other subcommand.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping


@dataclass(frozen=True)
class Option:
    """One argument of a subcommand."""

    key: str
    #: the CLI flag, e.g. "--image"
    flag: str
    #: value  -- passed as "--flag value"
    #: multi  -- a list, passed as "--flag a --flag b" (argparse's append)
    kind: str = "value"
    #: fixed set of accepted values; mirrors argparse's `choices`
    choices: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.kind not in ("value", "multi"):
            raise ValueError(f"{self.key}: kind must be 'value' or 'multi', got {self.kind!r}")


@dataclass(frozen=True)
class CommandSpec:
    """A subcommand of ``glasslinkxp.main``, as the window runs it."""

    name: str
    #: What the status bar says while it runs.
    busy: str
    options: tuple[Option, ...] = ()
    #: Arguments always passed, straight after the subcommand's name.
    fixed_args: tuple[str, ...] = ()

    @property
    def takes_image(self) -> bool:
        return any(option.key == "image" for option in self.options)


#: Read saved PNGs instead of a window: how everything runs with no X-Plane.
IMAGE = Option("image", "--image")

#: How the GUI stops the daemon: it holds the child's stdin open and closes it
#: (``CommandRunner(stop_by_closing_stdin=True)``). The two halves are pinned
#: together by ``tests/test_gui_app.py``: a daemon started with this flag and
#: stdin at DEVNULL would stop the moment it started.
STOP_ON_EOF = "--stop-on-eof"

RUN = CommandSpec(
    "run", "Starting…",
    (IMAGE, Option("publisher", "--publisher", choices=("websocket", "webapi", "console"))),
    fixed_args=(STOP_ON_EOF,),
)
CALIBRATE = CommandSpec(
    "calibrate", "Taking a picture…", (IMAGE, Option("out", "--out")),
)
DUMP_RADIOS = CommandSpec(
    "dump-radios", "Checking the box…",
    (IMAGE, Option("out", "--out"), Option("region", "--region", kind="multi")),
)
SCREEN_TEMPLATE = CommandSpec(
    "screen-template", "Reading the display…",
    (IMAGE, Option("display", "--display"), Option("name", "--name")),
)

COMMANDS: tuple[CommandSpec, ...] = (RUN, CALIBRATE, DUMP_RADIOS, SCREEN_TEMPLATE)

#: The subcommands the window does not run, and why. A new subcommand fails
#: ``tests/test_gui_commands.py`` until it is in one list or the other.
NOT_OFFERED: dict[str, str] = {
    "list-windows": "the window names on the Settings page list the open windows themselves",
    "manage-windows": "the daemon opens and sizes the pop-outs on its own",
    "dump-cells": "what OCR is given: for tuning config.toml by hand",
    "dump-colors": "the measured key colours: for tuning config.toml by hand",
    "bench": "timings, for development",
    "tune": "searches [ocr] settings, which only config.toml holds",
    "profiles": "the Aircraft page shows the same thing",
    "synth": "test frames, for development",
    "migrate-config": "the installer runs it",
    "gui": "this window",
}


def build_argv(
    spec: CommandSpec,
    values: Mapping[str, Any] | None = None,
    *,
    config: str | os.PathLike[str] | None = None,
    verbose: bool = False,
) -> list[str]:
    """Turn a spec and the values for its options into an argv for ``main()``.

    ``-c`` and ``-v`` go first, matching the form written throughout the docs
    (``glasslinkxp -c config.toml run``); ``main.py`` accepts them on either side.
    """
    argv: list[str] = []
    if config:
        argv += ["-c", str(config)]
    if verbose:
        argv.append("-v")
    argv.append(spec.name)
    argv += spec.fixed_args

    values = values or {}
    for option in spec.options:
        raw = values.get(option.key)
        if option.kind == "multi":
            for item in raw or ():
                argv += [option.flag, str(item)]
            continue
        text = "" if raw is None else str(raw).strip()
        if not text:
            continue
        if option.choices and text not in option.choices:
            raise ValueError(f"{spec.name} {option.flag} must be one of "
                             f"{', '.join(option.choices)}, got {text!r}")
        argv += [option.flag, text]
    return argv


def child_interpreter(executable: str | None = None) -> str:
    """The interpreter to spawn children with.

    Under ``pythonw.exe`` -- which is how the GUI is started on Windows, so it
    comes up without a console window behind it -- prefer the console
    ``python.exe`` beside it for the children. Both work, but a console build
    is the one every other part of this project is documented and tested
    against, and it is what appears in the command line the GUI shows the user
    so they can reproduce a failure by hand.
    """
    executable = executable or sys.executable
    if not executable:  # frozen or embedded interpreter: nothing better to offer
        return "python"
    path = Path(executable)
    name = path.name
    if name.lower().startswith("pythonw"):
        sibling = path.with_name("python" + path.suffix)
        if sibling.exists():
            return str(sibling)
    return str(path)


def full_command(argv: list[str], executable: str | None = None) -> list[str]:
    """``argv`` prefixed with the interpreter and ``-m glasslinkxp.main``."""
    return [child_interpreter(executable), "-m", "glasslinkxp.main", *argv]


def quote_command(command: list[str]) -> str:
    """The command as something the user could paste into a shell.

    It heads every run in the output, so what the window did can be repeated
    or asked about.
    """
    parts = []
    for item in command:
        parts.append(f'"{item}"' if (" " in item or not item) else item)
    return " ".join(parts)
