"""The app's icon: two shipped files, and everything that points at them.

The window, the notification-area icon and the installer's desktop shortcut
each find the files by a path of their own, so each is checked here against
the files that actually ship.
"""

import logging
import re
import sys
from pathlib import Path

import pytest
from PIL import Image

from glasslinkxp import gui

ROOT = Path(__file__).resolve().parent.parent
SHIPPED = ROOT / "src"
sys.path.insert(0, str(ROOT / "tools"))
import make_zip  # noqa: E402


def test_the_ico_carries_every_size_windows_asks_for():
    """16 for the title bar at 100% scaling, 32 and 48 for Alt-Tab and the
    taskbar, 256 for large desktop icons and high scaling."""
    ico = Image.open(gui.ICON_ICO)
    assert ico.format == "ICO"
    sizes = set(ico.info["sizes"])
    assert {(16, 16), (24, 24), (32, 32), (48, 48), (256, 256)} <= sizes


def test_the_png_is_large_and_transparent_outside_its_corners():
    png = Image.open(gui.ICON_PNG)
    assert png.format == "PNG"
    assert png.size == (256, 256)
    assert png.convert("RGBA").getpixel((0, 0))[3] == 0


def test_both_files_ship_in_the_zip_and_the_package():
    for path in (gui.ICON_ICO, gui.ICON_PNG):
        relative = path.relative_to(SHIPPED)
        assert make_zip.should_include(relative), f"{relative} is left out of the zip"
    pyproject = (SHIPPED / "pyproject.toml").read_text(encoding="utf-8")
    declared = re.search(r'^"glasslinkxp\.gui" = \[(.*)\]$', pyproject, re.MULTILINE)
    assert declared, "glasslinkxp.gui declares no package data"
    for path in (gui.ICON_ICO, gui.ICON_PNG):
        assert f'"{path.name}"' in declared.group(1), f"{path.name} is not package data"


def test_the_installer_points_the_shortcut_at_the_shipped_ico():
    """A wrong path here is not an error anywhere: the shortcut just keeps
    the launcher's icon, on a real install, with nobody told why."""
    text = (SHIPPED / "install.ps1").read_text(encoding="utf-8")
    named = re.search(r"\$iconPath = Join-Path \$Target '([^']+)'", text)
    assert named, "install.ps1 no longer names the shortcut's icon"
    assert SHIPPED / named.group(1).replace("\\", "/") == gui.ICON_ICO
    assert '$shortcut.IconLocation = "$iconPath,0"' in text
    assert text.index("$shortcut.IconLocation") < text.index("$shortcut.Save()")


class FakeRoot:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    def iconbitmap(self, default=None):
        if self.fail:
            import tkinter
            raise tkinter.TclError("bitmap not defined")
        self.calls.append(("iconbitmap", default))


def test_windows_gets_the_ico_for_every_window():
    pytest.importorskip("tkinter")
    from glasslinkxp.gui.app import set_window_icon

    root = FakeRoot()
    assert set_window_icon(root, platform="win32") is None
    assert root.calls == [("iconbitmap", str(gui.ICON_ICO))]


def test_an_icon_that_will_not_load_costs_the_icon_not_the_window(caplog):
    pytest.importorskip("tkinter")
    from glasslinkxp.gui.app import set_window_icon

    with caplog.at_level(logging.ERROR, logger="glasslinkxp.gui"):
        assert set_window_icon(FakeRoot(fail=True), platform="win32") is None
    assert "window icon" in caplog.text


@pytest.mark.skipif(sys.platform == "win32", reason="Windows takes the .ico")
def test_elsewhere_the_window_carries_the_png_rather_than_tks_feather(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    from glasslinkxp.gui import prefs
    from glasslinkxp.gui.app import build

    monkeypatch.setattr(prefs, "prefs_path", lambda: tmp_path / "gui.json")
    monkeypatch.setattr(prefs, "project_root", lambda: tmp_path)
    # Tk has no way to read an icon back, so the call itself is recorded.
    set_icon = []
    real = tk.Tk.iconphoto
    monkeypatch.setattr(tk.Tk, "iconphoto", lambda self, default, *images: (
        set_icon.append((default, images)), real(self, default, *images))[1])
    try:
        root = tk.Tk()
    except tk.TclError as exc:  # pragma: no cover - depends on the machine
        pytest.skip(f"no display available for Tk ({exc})")
    try:
        root.withdraw()
        app = build(root, None, monitor=False)
        root.update()
        assert set_icon == [(True, (app.icon_image,))], "for this and any later toplevel"
        assert (app.icon_image.width(), app.icon_image.height()) == (256, 256)
    finally:
        root.destroy()
