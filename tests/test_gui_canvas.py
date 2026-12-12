"""The Strip position page as it is actually used: with a mouse.

These drive real Tk events against a mapped window, because the thing worth
checking is not that the arithmetic works -- ``test_gui_geometry.py`` does
that -- but that a press, a drag and a release land where the pointer was.

They need a display, and skip without one:
    xvfb-run -a python -m pytest tests/test_gui_canvas.py
"""

import pytest
from test_gui_app import CONFIG, asked, said, window  # noqa: F401 - a fixture

from glasslinkxp import synth
from glasslinkxp.config import StripGeometry, load_config
from glasslinkxp.gui import commands, prefs
from glasslinkxp.gui import geometry as geo
from glasslinkxp.gui.runner import Finished
from glasslinkxp.gui.widgets import CELL_COLOR, CELL_WARN_COLOR
from glasslinkxp.strip import cell_rects

FRAME_W, FRAME_H = 1280, 960

#: A strip clear of the edges and tall enough that its handles do not touch.
EASY = StripGeometry(x=0.2, y=0.4, w=0.6, h=0.2)


def _picture(folder, *displays, menu="pfd_menu"):
    import cv2

    folder.mkdir(exist_ok=True)
    for display in displays:
        cv2.imwrite(str(folder / f"{display}_raw.png"), synth.render_menu(menu))


def _open(window, tmp_path, config=CONFIG):  # noqa: F811
    _picture(tmp_path / "calibration", "pfd", "mfd")
    app = window(config, page="strip", size="1100x860")
    strip = app.page("strip")
    if strip.picture.view() is None:  # pragma: no cover - a window manager oddity
        pytest.skip("the canvas was never given a size")
    return app, strip


@pytest.fixture
def editor(window, tmp_path):  # noqa: F811
    """The page on screen, with a picture of each display."""
    return _open(window, tmp_path)


def _drag(canvas, root, start, end):
    """Through the same events a hand makes, with a stop on the way."""
    canvas.event_generate("<Button-1>", x=int(start[0]), y=int(start[1]))
    for share in (0.5, 1.0):
        x, y = (int(a + (b - a) * share) for a, b in zip(start, end))
        canvas.event_generate("<B1-Motion>", x=x, y=y)
    canvas.event_generate("<ButtonRelease-1>", x=int(end[0]), y=int(end[1]))
    root.update()


def _pixels(strip):
    return geo.strip_pixels(strip.position, FRAME_W, FRAME_H)


# -- drawing ---------------------------------------------------------------


@pytest.mark.parametrize("start, end", [((60, 300), (1219, 400)), ((1219, 400), (60, 300))],
                         ids=["forwards", "backwards"])
def test_a_drag_on_the_picture_draws_a_new_box(editor, start, end):
    app, strip = editor
    view = strip.picture.view()
    _drag(strip.picture.canvas, app.root, view.to_canvas(*start), view.to_canvas(*end))
    x, y, w, h = _pixels(strip)
    # Within a pixel or two: the picture is scaled to fit, so a canvas pixel is
    # worth more than a frame pixel and the click quantises.
    assert (x, y, x + w, y + h) == pytest.approx((60, 300, 1219, 400), abs=3)
    assert strip.position.cells == StripGeometry().cells


def test_a_stray_click_on_the_picture_does_nothing(editor):
    """It would otherwise replace the box with a dot."""
    app, strip = editor
    before = strip.position
    point = strip.picture.view().to_canvas(400, 200)
    _drag(strip.picture.canvas, app.root, point, (point[0] + 2, point[1] + 1))
    assert strip.position == before and not strip.unsaved()


def test_dragging_a_corner_resizes_and_holds_the_opposite_one(editor):
    app, strip = editor
    strip.set_geometry(EASY)
    x, y, w, h = _pixels(strip)
    view = strip.picture.view()
    _drag(strip.picture.canvas, app.root, view.to_canvas(x, y), view.to_canvas(x + 60, y + 40))
    moved = _pixels(strip)
    assert moved[:2] == pytest.approx((x + 60, y + 40), abs=3)
    assert (moved[0] + moved[2], moved[1] + moved[3]) == pytest.approx((x + w, y + h), abs=3)


def test_dragging_inside_the_box_slides_it_without_resizing(editor):
    app, strip = editor
    strip.set_geometry(EASY)
    x, y, w, h = _pixels(strip)
    view, middle = strip.picture.view(), (x + w / 2, y + h / 4)
    _drag(strip.picture.canvas, app.root, view.to_canvas(*middle),
          view.to_canvas(middle[0] - 30, middle[1] - 90))
    moved = _pixels(strip)
    assert moved[2:] == (w, h)
    assert moved[:2] == pytest.approx((x - 30, y - 90), abs=3)


def test_the_close_ups_show_the_two_ends_and_drag_like_the_picture(editor):
    app, strip = editor
    x, y, w, h = _pixels(strip)
    for view, corner in ((strip.left_end, (x, y)), (strip.right_end, (x + w, y + h))):
        mapping = view.view()
        assert mapping.scale > strip.picture.view().scale * 2, "magnified"
        at = mapping.to_canvas(*corner)
        assert 0 < at[0] < view.canvas.winfo_width() and 0 < at[1] < view.canvas.winfo_height()
    mapping = strip.right_end.view()
    _drag(strip.right_end.canvas, app.root, mapping.to_canvas(x + w, y + h),
          mapping.to_canvas(x + w - 12, y + h))
    assert _pixels(strip)[2] == pytest.approx(w - 12, abs=1)


# -- the arrow keys ---------------------------------------------------------


def test_arrow_keys_move_the_whole_box_until_an_edge_is_taken_hold_of(editor):
    app, strip = editor
    strip.set_geometry(EASY)
    app.root.focus_force()
    app.root.update()
    canvas = strip.picture.canvas
    canvas.focus_force()
    app.root.update()
    x, y, w, h = _pixels(strip)
    canvas.event_generate("<Right>")
    canvas.event_generate("<Shift-Up>")
    assert _pixels(strip) == (x + 1, y - 5, w, h)

    strip.set_geometry(EASY)
    view = strip.picture.view()
    corner = view.to_canvas(x + w, y + h)
    canvas.event_generate("<Button-1>", x=int(corner[0]), y=int(corner[1]))
    canvas.event_generate("<ButtonRelease-1>", x=int(corner[0]), y=int(corner[1]))
    assert all(each.grabbed == "se" for each in strip.canvases), "shown on every view"
    canvas.event_generate("<Left>")
    canvas.event_generate("<Down>")
    assert _pixels(strip) == (x, y, w - 1, h + 1)
    strip._grabbed("n")
    strip.nudge(3, 0)
    assert _pixels(strip) == (x, y, w - 1, h + 1), "a top edge does not go sideways"


# -- the coupling ----------------------------------------------------------


def _drawn_cells(canvas_widget):
    """The green rectangles on the canvas, converted back to frame pixels."""
    canvas = canvas_widget.canvas
    view = canvas_widget.view()
    found = []
    for item in canvas.find_all():
        if canvas.type(item) != "rectangle":
            continue
        if canvas.itemcget(item, "outline") != CELL_COLOR:
            continue
        x0, y0, x1, y1 = canvas.coords(item)
        fx0, fy0 = view.to_frame(x0, y0)
        fx1, fy1 = view.to_frame(x1, y1)
        found.append((round(fx0), round(fy0), round(fx1 - fx0), round(fy1 - fy0)))
    return sorted(found)


@pytest.mark.parametrize("geometry", [
    StripGeometry(),
    StripGeometry(x=0.0273, y=0.915, w=0.9461, h=0.0675),
    StripGeometry(x=0.1, y=0.5, w=0.6, h=0.2, cell_pad_x=0.25, cell_pad_y=0.3),
    StripGeometry(x=0.0, y=0.0, w=1.0, h=0.5, cells=6, cell_pad_x=0.0, cell_pad_y=0.0),
])
def test_the_green_boxes_are_the_ones_split_cells_slices(editor, geometry):
    """The page is worthless if these disagree: the box would be lined up
    against a picture that lied about where the reader is going to look."""
    _app, strip = editor
    strip.set_geometry(geometry)
    real = sorted((r.x, r.y, r.w, r.h) for r in cell_rects((FRAME_H, FRAME_W, 3), geometry))
    for view in strip.canvases:
        drawn = _drawn_cells(view)
        assert len(drawn) == geometry.cells
        for got, expected in zip(drawn, real):
            assert got == pytest.approx(expected, abs=2)


# -- the clipping warning ----------------------------------------------------


def test_an_over_tight_crop_names_the_keys_and_draws_them_in_amber(editor):
    from dataclasses import replace

    _app, strip = editor
    assert strip.check_clipping() == []
    strip.set_geometry(replace(strip.position, cell_pad_x=0.35))
    clips = strip.check_clipping()
    assert clips
    assert "may be cut off" in strip.note.cget("text")
    for view in strip.canvases:
        amber = [item for item in view.canvas.find_withtag("cell")
                 if view.canvas.itemcget(item, "outline") == CELL_WARN_COLOR]
        assert len(amber) == len(clips)


def test_the_check_waits_for_the_hand_to_stop(editor, monkeypatch):
    from glasslinkxp.gui import checks

    _app, strip = editor
    looked = []
    monkeypatch.setattr(checks, "check_cells", lambda *a: looked.append(a) or [])
    for _ in range(5):
        strip.nudge(1, 0)
    assert looked == [] and strip._clip_timer is not None


# -- saving -------------------------------------------------------------------


def _saved(app, display):
    return load_config(app.config_path).display(display).geometry


def test_save_and_undo_are_there_only_when_there_is_something_to_save(editor):
    app, strip = editor
    assert not strip.save_button.winfo_manager() and not strip.undo_button.winfo_manager()
    strip.nudge(4, 0)
    assert strip.save_button.winfo_manager() and strip.undo_button.winfo_manager()
    strip.undo()
    assert not strip.save_button.winfo_manager()
    assert app.config_path.read_text(encoding="utf-8") == CONFIG
    strip.nudge(4, 0)
    wanted = strip.position
    strip.save()
    assert not strip.save_button.winfo_manager()
    assert _saved(app, "pfd") == _saved(app, "mfd") == wanted
    assert "psm = 8  # better here" in app.config_path.read_text(encoding="utf-8")


def test_a_position_that_is_refused_stays_unsaved(editor, monkeypatch):
    app, strip = editor
    strip.nudge(4, 0)
    monkeypatch.setattr(app, "save_settings", lambda *a: False)
    strip.save()
    assert strip.unsaved() and strip.save_button.winfo_manager()


def test_reset_is_the_built_in_position_and_is_not_offered_there(editor):
    _app, strip = editor
    assert not strip.reset_link.winfo_manager()
    strip.nudge(9, 0)
    assert strip.reset_link.winfo_manager()
    strip.reset_link.command()
    assert strip.position == StripGeometry()


def test_a_draft_survives_a_change_made_elsewhere(editor):
    app, strip = editor
    strip.nudge(4, 0)
    draft = strip.position
    app.show_page("settings")
    app.save_settings({("app", "loop_hz"): 9.0})
    app.show_page("strip")
    assert strip.position == draft and strip.unsaved()


# -- one position for both displays --------------------------------------------


OWN_MFD = CONFIG + "\n[display.mfd.geometry]\nx = 0.3\nw = 0.5\n"


def test_the_mfd_shows_its_own_picture_with_the_shared_box(editor):
    app, strip = editor
    assert strip.follow.get()
    strip.nudge(4, 0)
    draft = strip.position
    strip.display.choose("mfd")
    assert strip.position == draft
    strip.save()
    assert _saved(app, "pfd") == _saved(app, "mfd") == draft


def test_displays_already_placed_apart_are_not_linked(window, tmp_path):  # noqa: F811
    app, strip = _open(window, tmp_path, OWN_MFD)
    assert not strip.follow.get()
    strip.nudge(4, 0)
    strip.save()
    assert _saved(app, "mfd").x == 0.3
    strip.display.choose("mfd")
    assert strip.position.x == pytest.approx(0.3)


def test_linking_them_applies_at_once_and_unlinking_gives_the_old_place_back(
        window, tmp_path):  # noqa: F811
    app, strip = _open(window, tmp_path, OWN_MFD)
    strip.follow_box.invoke()
    assert _saved(app, "mfd") == _saved(app, "pfd")
    assert prefs.load()["follow_first_display"] is True
    strip.follow_box.invoke()
    assert _saved(app, "mfd").x == pytest.approx(0.3)
    assert prefs.load()["follow_first_display"] is False


def test_each_display_keeps_its_own_draft(window, tmp_path):  # noqa: F811
    app, strip = _open(window, tmp_path, OWN_MFD)
    strip.nudge(7, 0)
    pfd = strip.position
    strip.display.choose("mfd")
    assert not strip.unsaved() and strip.position.x == pytest.approx(0.3)
    assert "strip" in strip.unsaved_work(), "the PFD's is still there"
    strip.nudge(0, -5)
    mfd = strip.position
    app.save_settings({("app", "loop_hz"): 9.0})
    strip.display.choose("pfd")
    assert strip.position == pfd and strip.unsaved()
    strip.save()
    assert _saved(app, "pfd") == pfd and _saved(app, "mfd").x == pytest.approx(0.3)
    strip.display.choose("mfd")
    assert strip.position == mfd
    strip.undo()
    strip.display.choose("pfd")
    assert strip.unsaved_work() == ""


def test_sharing_again_makes_the_draft_on_screen_the_shared_one(window, tmp_path):  # noqa: F811
    app, strip = _open(window, tmp_path, OWN_MFD)
    strip.nudge(7, 0)
    draft = strip.position
    strip.follow_box.invoke()
    assert strip.position == draft and strip.unsaved()
    strip.save()
    assert _saved(app, "pfd") == _saved(app, "mfd") == draft
    assert strip.unsaved_work() == ""


def test_placing_the_strip_keeps_both_windows_names(window, tmp_path):  # noqa: F811
    """With no [display] in the file, the names are the built-in ones, and a
    display written without one would look for a window called nothing."""
    app, strip = _open(window, tmp_path, "[app]\nloop_hz = 3.5\n")
    strip.follow_box.invoke()
    strip.nudge(4, 0)
    strip.save()
    config = load_config(app.config_path)
    assert {d.key: d.window_title for d in config.displays} == {
        "pfd": "pilot-1000", "mfd": "center-1000"}
    assert config.display("pfd").geometry != config.display("mfd").geometry


def test_one_display_offers_no_link(window, tmp_path):  # noqa: F811
    _app, strip = _open(
        window, tmp_path, '[display.pfd]\nwindow_title = "x"\n')
    assert not strip.follow_box.winfo_manager()
    assert list(strip.display._labels) == ["pfd"]


# -- the picture ---------------------------------------------------------------


def test_opening_the_page_takes_a_picture_if_it_can(window, tmp_path, monkeypatch):  # noqa: F811
    app = window()
    started = asked(app, monkeypatch)
    strip = app.page("strip")
    app.show_page("strip")
    assert started == [] and "popped out" in strip.picture.placeholder
    monkeypatch.setattr(app, "displays_live", lambda: True)
    app.notify_daemon_status()
    app.notify_daemon_status()
    assert [command[2] for command in started] == ["calibrate"], "once, when they came up"
    _picture(tmp_path / "calibration", "pfd", "mfd")
    app._task_event(Finished(0))
    assert strip.picture.frame_size == (FRAME_W, FRAME_H)
    app.show_page("settings")
    app.show_page("strip")
    assert len(started) == 2, "and again the next time it is opened"


def test_a_picture_that_cannot_be_taken_leaves_the_last_one(editor, monkeypatch):
    app, strip = editor
    asked(app, monkeypatch)
    strip.take_picture()
    app._task_event(Finished(2))
    assert strip.picture.frame_size == (FRAME_W, FRAME_H)
    assert said(app)


def test_the_picture_is_the_one_calibrate_writes(window, tmp_path, monkeypatch):  # noqa: F811
    """The command's own file names, from the argv the page built."""
    import cv2

    from glasslinkxp.main import main

    app = window()
    started = asked(app, monkeypatch)
    frame = tmp_path / "frame.png"
    cv2.imwrite(str(frame), synth.render_menu("pfd_menu"))
    app.image_source.set(str(frame))
    app.show_page("strip")
    (argv,) = started
    assert main(argv) == 0
    for display in app.display_keys():
        assert app.pictures.path(display).is_file()
    assert argv[2] == commands.CALIBRATE.name
