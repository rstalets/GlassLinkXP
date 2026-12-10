"""The title bar's colour requests, over a fake DWM.

The calls that reach Windows (``DwmSetWindowAttribute``, ``SetWindowPos``)
cannot run here; what is asked of them, in what order, and what happens when
an older Windows refuses, can.
"""

import pytest

from glasslinkxp.gui import theme, titlebar


class FakeDwm:
    def __init__(self, refuse=()):
        self.refuse = set(refuse)
        self.calls = []

    def __call__(self, hwnd, attribute, value):
        self.calls.append((hwnd, attribute, value))
        return attribute not in self.refuse


class FakeRoot:
    def __init__(self, frame="0x00010F42"):
        self.frame = frame

    def wm_frame(self):
        return self.frame


def test_a_colour_becomes_a_colorref_with_red_in_the_low_byte():
    assert titlebar.colorref("#ff0000") == 0x0000FF
    assert titlebar.colorref("#00ff00") == 0x00FF00
    assert titlebar.colorref("#0000ff") == 0xFF0000
    assert titlebar.colorref("#202020") == 0x202020
    with pytest.raises(ValueError):
        titlebar.colorref("#fff")


def test_windows_11_gets_dark_mode_and_the_headers_own_colours():
    dwm = FakeDwm()
    outcome = titlebar.darken(7, theme.CHROME, theme.TEXT, dwm)
    assert outcome == titlebar.Outcome(dark=True, coloured=True)
    assert dwm.calls == [
        (7, titlebar.DWMWA_USE_IMMERSIVE_DARK_MODE, 1),
        (7, titlebar.DWMWA_CAPTION_COLOR, titlebar.colorref(theme.CHROME)),
        (7, titlebar.DWMWA_TEXT_COLOR, titlebar.colorref(theme.TEXT)),
    ]


def test_an_older_windows_10_falls_back_to_the_old_dark_mode_number():
    dwm = FakeDwm(refuse={titlebar.DWMWA_USE_IMMERSIVE_DARK_MODE,
                          titlebar.DWMWA_CAPTION_COLOR})
    outcome = titlebar.darken(7, theme.CHROME, theme.TEXT, dwm)
    assert outcome == titlebar.Outcome(dark=True, coloured=False)
    attributes = [attribute for _hwnd, attribute, _value in dwm.calls]
    assert titlebar.DWMWA_USE_IMMERSIVE_DARK_MODE_OLD in attributes
    assert titlebar.DWMWA_TEXT_COLOR not in attributes, "no text colour without a caption one"


def test_the_request_goes_to_the_outer_frame_and_the_frame_is_redrawn():
    dwm, redrawn = FakeDwm(), []
    outcome = titlebar.apply(FakeRoot("0x00010F42"), theme.CHROME, theme.TEXT,
                             platform="win32", set_attribute=dwm, redraw=redrawn.append)
    assert outcome.dark and outcome.coloured
    assert {hwnd for hwnd, _a, _v in dwm.calls} == {0x00010F42}
    assert redrawn == [0x00010F42]


def test_a_windows_that_refuses_everything_is_logged_not_raised(caplog):
    dwm = FakeDwm(refuse={titlebar.DWMWA_USE_IMMERSIVE_DARK_MODE,
                          titlebar.DWMWA_USE_IMMERSIVE_DARK_MODE_OLD,
                          titlebar.DWMWA_CAPTION_COLOR})
    with caplog.at_level("INFO", logger="glasslinkxp.gui"):
        outcome = titlebar.apply(FakeRoot(), theme.CHROME, theme.TEXT, platform="win32",
                                 set_attribute=dwm, redraw=lambda hwnd: None)
    assert outcome == titlebar.Outcome(dark=False, coloured=False)
    assert "title bar" in caplog.text


def test_nothing_is_asked_off_windows():
    dwm = FakeDwm()
    assert titlebar.apply(FakeRoot(), theme.CHROME, theme.TEXT, platform="linux",
                          set_attribute=dwm) is None
    assert dwm.calls == []


def test_the_window_asks_for_it_each_time_it_comes_on_screen(tmp_path, monkeypatch):
    """Bound to the root's Map, and only the root's: a binding on a toplevel
    also runs for every child widget's Map."""
    tk = pytest.importorskip("tkinter")
    from glasslinkxp.gui import prefs
    from glasslinkxp.gui.app import build

    monkeypatch.setattr(prefs, "prefs_path", lambda: tmp_path / "gui.json")
    monkeypatch.setattr(prefs, "project_root", lambda: tmp_path)
    asked = []
    monkeypatch.setattr(titlebar, "apply",
                        lambda root, caption, text: asked.append((root, caption, text)))
    try:
        root = tk.Tk()
    except tk.TclError as exc:  # pragma: no cover - depends on the machine
        pytest.skip(f"no display available for Tk ({exc})")
    try:
        root.withdraw()
        app = build(root, None, monitor=False)
        root.update()
        assert asked == []
        root.deiconify()
        root.update()
        assert asked == [(app.root, theme.CHROME, theme.TEXT)]
        root.withdraw()
        root.update()
        root.deiconify()
        root.update()
        assert len(asked) == 2
    finally:
        root.destroy()
