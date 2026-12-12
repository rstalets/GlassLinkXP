"""The window's own widgets, apart from any page.

Needs a display (skips without one):  xvfb-run -a python -m pytest tests/test_gui_widgets.py
"""

import pytest

from glasslinkxp.gui import theme, widgets
from glasslinkxp.version import NO_VERSION

tk = pytest.importorskip("tkinter")


@pytest.fixture
def root():
    try:
        root = tk.Tk()
    except tk.TclError as exc:  # pragma: no cover - depends on the machine
        pytest.skip(f"no display available for Tk ({exc})")
    theme.apply(root)
    root.geometry("600x300+0+0")
    yield root
    root.destroy()


# -- the status bar ----------------------------------------------------------


def test_a_long_message_does_not_push_the_version_off(root):
    bar = widgets.StatusBar(root, version="1.2.3")
    bar.pack(fill="x")
    bar.set("a very long message " * 40)
    root.update()
    assert bar.version.cget("text") == "1.2.3"
    assert bar.version.winfo_x() + bar.version.winfo_width() == bar.winfo_width()


def test_a_build_with_no_version_says_so(root, monkeypatch):
    monkeypatch.setattr(widgets, "display_version", lambda: NO_VERSION)
    assert widgets.StatusBar(root).version.cget("text") == NO_VERSION


# -- softkeys --------------------------------------------------------------------


def test_a_row_is_drawn_in_one_size_the_largest_that_fits_it_all(root):
    fitter = widgets.Fitter(root, theme.KEY_FONTS)
    biggest, smaller = theme.KEY_FONTS[:2]
    row = ["FLIGHT PLAN", "MAP", ""]
    assert fitter.font(row, fitter.width(biggest, "FLIGHT PLAN")) == biggest
    room = fitter.width(biggest, "FLIGHT")
    assert fitter.font(row, room) == biggest, "two words can go on two lines"
    assert fitter.fit(biggest, "FLIGHT PLAN", room) == "FLIGHT\nPLAN"
    room = fitter.width(smaller, "PROCEDURE")
    font = fitter.font([*row, "PROCEDURE"], room)
    assert font != biggest and fitter.fit(font, "PROCEDURE", room) == "PROCEDURE"
    last = theme.KEY_FONTS[-1]
    cut = fitter.fit(last, "PROCEDURE", fitter.width(last, "PROC…"))
    assert cut.endswith("…") and fitter.width(last, cut) <= fitter.width(last, "PROC…")


def test_the_whole_board_is_in_one_face_and_size(root):
    strip = widgets.KeyStrip(root)
    strip.pack(fill="x")
    for labels in (["MAP"] * 12, ["MAP"] * 11 + ["PROCEDURE"], ["MAP"] * 12):
        strip.show(labels, [0] * 12)
        root.update()
        assert len({strip.itemcget(text, "font") for _box, text in strip._items}) == 1


def test_the_keys_share_the_width_and_keep_their_labels_over_a_resize(root):
    strip = widgets.KeyStrip(root)
    strip.pack(fill="x")
    strip.show(["FLIGHT PLAN"] * 12, [0] * 12)
    for width in (1400, 500):
        root.geometry(f"{width}x300")
        root.update()
        boxes = [strip.coords(box) for box, _text in strip._items]
        assert boxes[0][0] == 0 and boxes[-1][2] == pytest.approx(width - 1, abs=1)
        sizes = {round(box[2] - box[0]) for box in boxes}
        assert max(sizes) - min(sizes) <= 1
    assert strip.shown() == [("FLIGHT PLAN", 0)] * 12


# -- a field ---------------------------------------------------------------------


def test_a_field_speaks_up_once_and_only_if_it_changed(root):
    heard = []
    field = widgets.Field(root, on_commit=heard.append)
    field.put("a")
    field.commit()
    assert heard == []
    field.insert("end", "b ")
    field.commit()
    field.commit()
    assert heard == ["ab"]


def test_a_field_being_typed_in_is_not_overwritten(root):
    field = widgets.Field(root)
    field.pack()
    field.put("saved")
    root.focus_force()
    field.focus_force()
    root.update()
    field.insert("end", " and more")
    field.show("from the file")
    assert field.get() == "saved and more"
    field.put("from the file")
    assert field.get() == "from the file"


# -- scrolling -----------------------------------------------------------------


def test_a_frame_scrolls_only_as_far_as_there_is_something_to_see(root):
    frame = widgets.ScrollFrame(root)
    frame.pack(fill="both", expand=True)
    inside = tk.Frame(frame.body, height=1000, width=10)
    inside.pack()
    root.update()
    assert frame._bar.needed
    frame.scroll_to(10_000)
    root.update()
    assert frame.body.winfo_y() == 300 - 1000
    inside.configure(height=200)
    root.update()
    assert frame.body.winfo_y() == 0 and not frame._bar.needed


def test_the_scrollbar_drags_the_frame(root):
    frame = widgets.ScrollFrame(root)
    frame.pack(fill="both", expand=True)
    tk.Frame(frame.body, height=1200, width=10).pack()
    root.update()
    frame._bar.event_generate("<Button-1>", x=4, y=5)
    frame._bar.event_generate("<B1-Motion>", x=4, y=155)
    root.update()
    assert frame.body.winfo_y() == pytest.approx(-600, abs=8)
