"""How Windows is told to draw the window: the calls, over a fake; and, on
Windows, that they took."""

import sys

import pytest

from glasslinkxp.gui import painting


class FakeRoot:
    def wm_frame(self):
        return "0x00000020"

    def winfo_id(self):
        return 0x10


def _clear(styles, platform="win32"):
    written = []

    def put(hwnd, style):
        written.append(hwnd)
        styles[hwnd] = style

    painting.repaint_only_what_changed(
        FakeRoot(), platform=platform, get_style=styles.__getitem__, set_style=put)
    return written


def test_the_repaint_everything_flags_are_cleared_and_no_others():
    styles = {0x20: 0x2B, 0x10: 0x03}
    assert _clear(styles) == [0x20, 0x10]
    assert styles == {0x20: 0x28, 0x10: 0}
    assert _clear(styles) == [], "nothing left to do the next time it is shown"


def test_nothing_is_asked_off_windows():
    styles = {0x20: 3, 0x10: 3}
    assert _clear(styles, platform="linux") == [] and styles == {0x20: 3, 0x10: 3}
    painting.follow_display_scaling(platform="linux")


@pytest.mark.skipif(sys.platform != "win32", reason="asks Windows")
def test_a_shown_window_no_longer_repaints_every_widget():
    tk = pytest.importorskip("tkinter")
    root = tk.Tk()
    try:
        root.update()
        painting.repaint_only_what_changed(root)
        for hwnd in (int(root.wm_frame(), 16), root.winfo_id()):
            assert not painting._get_class_style(hwnd) & 0x3
    finally:
        root.destroy()
