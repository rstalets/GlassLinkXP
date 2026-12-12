"""Pictures of the displays, taken with ``calibrate`` and shared by the pages
that draw on them. No Tk in here."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import checks, commands


def load_picture(path: Path):
    """A captured PNG as an RGB PIL image, or None if it is not there or not one."""
    from PIL import Image  # noqa: PLC0415 - heavy; not wanted at import time

    try:
        with Image.open(path) as image:
            return image.convert("RGB")
    except (OSError, ValueError):
        return None


class Pictures:
    """The last picture taken of each display."""

    def __init__(self, app) -> None:
        self._app = app
        #: display -> (the file's time, the PIL image)
        self._images: dict[str, tuple[int, Any]] = {}

    @property
    def folder(self) -> Path:
        return self._app.project_root / "calibration"

    def path(self, display: str) -> Path:
        return self.folder / f"{display}_raw.png"

    def take(self, done: Callable[[bool], None]) -> None:
        """Take one of every display, then call ``done`` with whether it worked."""
        self._app.run_task(commands.CALIBRATE, {"out": str(self.folder)},
                           lambda worked, _lines: done(worked))

    def image(self, display: str):
        """The display's picture as a PIL image, or None. Read only when it is new."""
        path = self.path(display)
        try:
            stamp = path.stat().st_mtime_ns
        except OSError:
            return None
        held = self._images.get(display)
        if held is None or held[0] != stamp:
            held = self._images[display] = (stamp, load_picture(path))
        return held[1]

    def frame(self, display: str):
        """The same picture as the array the daemon would read keys out of."""
        return checks.load_frame(self.path(display))
