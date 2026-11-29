"""``python -m glasslinkxp.gui`` -- open the window directly.

Equivalent to ``python -m glasslinkxp.main gui``; this spelling exists so a
desktop shortcut does not have to carry a subcommand. It is also what the
Windows login entry runs (``autostart.py`` says why it is this spelling and
not the other), so ``tests/test_gui_autostart.py`` parses that entry with
:func:`build_parser`.
"""

from __future__ import annotations

import argparse
import sys

from . import launch


TRAY_HELP = ("start hidden in the notification area and start monitoring with the Run tab's "
             "saved settings -- what the Windows login entry runs")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="glasslinkxp-gui",
        description="Graphical interface for the G1000 softkey daemon.",
    )
    parser.add_argument(
        "-c", "--config", default=None,
        help="the configuration file to open with (otherwise the last one used, "
             "or config.toml beside the project)",
    )
    parser.add_argument("--tray", action="store_true", help=TRAY_HELP)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return launch(args.config, tray=args.tray)


if __name__ == "__main__":
    sys.exit(main())
