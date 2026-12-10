"""The app's mark, as the window's icon and as the desktop shortcut's.

The shortcut's ``.ico`` is written by the installer on a machine with no
window, by running ``python -m glasslinkxp.gui.icon``; what Windows shows of
it cannot be checked here, but what the installer asks for and what the
module writes can.
"""

import re
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from glasslinkxp.gui import icon, theme

SHIPPED = Path(__file__).resolve().parent.parent / "src"


def test_the_window_mark_is_the_themes_accent_and_header():
    """Spelled out in icon.py because theme.py imports Tk; held equal here."""
    assert icon.WINDOW_FILL == theme.ACCENT
    assert icon.WINDOW_INK == theme.CHROME


def test_the_mark_is_drawn_at_every_size_the_window_and_shortcut_use():
    for size in icon.WINDOW_SIZES:
        image = icon.draw(icon.WINDOW_FILL, size, icon.WINDOW_INK)
        assert image.size == (size, size)
        assert image.getpixel((0, 0))[3] == 0, "transparent outside the rounding"
    assert 16 in icon.WINDOW_SIZES, "the title bar's size at 100% scaling"
    assert max(icon.WINDOW_SIZES) == 256, "the largest an .ico holds"


def test_the_ico_holds_each_sizes_own_drawing(tmp_path):
    """Not the 256 px one scaled down: the small sizes keep their stroke."""
    path = icon.write_ico(tmp_path / "glasslinkxp.ico")
    ico = Image.open(path)
    assert sorted(ico.info["sizes"]) == [(size, size) for size in icon.WINDOW_SIZES]
    for size in (16, 32, 48):
        ico.size = (size, size)
        ico.load()
        drawn = icon.draw(icon.WINDOW_FILL, size, icon.WINDOW_INK)
        assert ico.convert("RGBA").tobytes() == drawn.tobytes(), f"{size} px was resampled"


def test_the_ico_is_written_by_the_module_with_no_tk_to_be_had(tmp_path):
    """The installer runs this; Tk being absent must not cost the icon."""
    out = tmp_path / "glasslinkxp.ico"
    script = ("import runpy, sys; sys.modules['tkinter'] = None; "
              f"sys.argv = ['icon', {str(out)!r}]; "
              "runpy.run_module('glasslinkxp.gui.icon', run_name='__main__')")
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True,
                            cwd=SHIPPED, check=False)
    assert result.returncode == 0, result.stderr
    assert out.exists()


def test_the_installer_writes_the_icon_and_puts_it_on_the_shortcut():
    """install.ps1 and the module are separate processes, so a wrong argument
    or a path that differs between writing and using shows up only as a
    shortcut with the default icon on a real install."""
    text = (SHIPPED / "install.ps1").read_text(encoding="utf-8")
    assigned = re.search(r"\$iconPath = Join-Path \$Target '([^']+)'", text)
    assert assigned, "install.ps1 no longer names the icon file"
    assert assigned.group(1).endswith(".ico")
    run = re.search(r"& \$venvPython -m glasslinkxp\.gui\.icon (.+)", text)
    assert run, "install.ps1 no longer draws the icon"
    args = icon.build_parser().parse_args(run.group(1).split())
    assert str(args.ico) == "$iconPath", "it writes the file the shortcut is given"
    assert '$shortcut.IconLocation = "$iconPath,0"' in text
    assert text.index("glasslinkxp.gui.icon") < text.index("$shortcut.IconLocation"), \
        "drawn before the shortcut is saved"
    assert text.index("$shortcut.IconLocation") < text.index("$shortcut.Save()")


def test_the_window_carries_the_mark_rather_than_tks_feather(tmp_path, monkeypatch):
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
        assert set_icon == [(True, tuple(app.icons))], "every size, and for any toplevel too"
        assert [(image.width(), image.height()) for image in app.icons] == [
            (size, size) for size in icon.WINDOW_SIZES]
        r, g, b = app.icons[-1].get(128, 4)
        assert "#%02x%02x%02x" % (r, g, b) == theme.ACCENT
    finally:
        root.destroy()
