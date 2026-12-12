"""The NAV/COM box editor, as it is used: draw a box, see what it reads, save it.

Needs a display (skips without one):  xvfb-run -a python -m pytest tests/test_gui_nav_com.py

What a box reads is ``dump-radios``'s to say, so these produce it with the real
command over a synthetic frame and hand the editor exactly what it printed.
"""

from pathlib import Path

import cv2
import pytest
from test_gui_app import CONFIG, asked, window  # noqa: F401 - a fixture
from test_gui_canvas import _drag

from glasslinkxp import radios, synth
from glasslinkxp.config import RadioRegion, load_config, parse_region_arguments
from glasslinkxp.gui import geometry
from glasslinkxp.gui.runner import Finished, Line
from glasslinkxp.profiles import load_profile

SHIPPED = Path(__file__).resolve().parents[1] / "src" / "profiles"


@pytest.fixture
def nav_com(window, tmp_path):  # noqa: F811
    """The editor open on the SR22's boxes, over a picture with both on it."""
    (tmp_path / "calibration").mkdir()
    frame = synth.render_menu("radios", radios={"com": 1, "nav": 2})
    for display in ("pfd", "mfd"):
        cv2.imwrite(str(tmp_path / "calibration" / f"{display}_raw.png"), frame)
    (tmp_path / "profiles").mkdir()
    for name in ("default", "sr22"):
        (tmp_path / "profiles" / f"{name}.toml").write_bytes(
            (SHIPPED / f"{name}.toml").read_bytes())
    app = window(page="aircraft", size="1200x860")
    page = app.page("aircraft")
    page.choose("sr22")
    page.open_radios()
    app.root.update()
    if page.radio_editor.picture.view() is None:  # pragma: no cover
        pytest.skip("the canvas was never given a size")
    return app, page.radio_editor, frame


def _draw(editor, display, box, rect):
    editor.display.choose(display)
    editor.box.choose(box)
    editor._drawn(geometry.region_geometry(*rect))


def _profile(app):
    return load_profile(app.project_root / "profiles" / "sr22.toml", ["pfd", "mfd"])


def test_it_opens_on_the_aircrafts_own_boxes(nav_com):
    app, editor, _frame = nav_com
    assert editor.regions == {(r.display, r.box): (r.x, r.y, r.w, r.h)
                              for r in _profile(app).radios}
    assert editor.regions[editor.current()], "and on one that is there"
    assert not editor.unsaved() and not editor.save_button.winfo_manager()


def test_with_no_box_a_drag_draws_one(nav_com):
    app, editor, frame = nav_com
    editor.display.choose("pfd")
    editor.box.choose("nav")
    assert editor.picture._geometry is None
    height, width = frame.shape[:2]
    view = editor.picture.view()
    _drag(editor.picture.canvas, app.root, view.to_canvas(0.30 * width, 0.30 * height),
          view.to_canvas(0.45 * width, 0.40 * height))
    x, y, w, h = editor.regions[("pfd", "nav")]
    assert (x, y, w, h) == pytest.approx((0.30, 0.30, 0.15, 0.10), abs=0.01)
    assert editor.save_button.winfo_manager()


def test_the_box_and_its_midline_are_drawn_where_the_daemon_splits_it(nav_com):
    _app, editor, frame = nav_com
    rect = synth.RADIO_REGIONS["com"]
    _draw(editor, "pfd", "com", rect)
    for canvas in editor.canvases:
        view = canvas.view()
        real = radios.region_rect(frame.shape, RadioRegion("pfd", "com", *rect))
        drawn = canvas.canvas.coords(canvas.canvas.find_withtag("box")[0])
        assert drawn == pytest.approx(
            list(view.rect_to_canvas(real.x, real.y, real.w, real.h)), abs=0.51)
        (line,) = canvas.canvas.find_withtag("midline")
        assert canvas.canvas.coords(line)[1] == pytest.approx(
            view.to_canvas(0, real.y + real.h / 2)[1], abs=0.51)


def test_arrow_keys_nudge_the_box(nav_com):
    _app, editor, frame = nav_com
    height, width = frame.shape[:2]
    _draw(editor, "pfd", "com", (0.5, 0.5, 0.1, 0.1))
    editor.nudge(2, -1)
    assert editor.regions[("pfd", "com")] == pytest.approx(
        (0.5 + 2 / width, 0.5 - 1 / height, 0.1, 0.1), abs=1e-5)


def test_the_box_is_measured_by_itself_on_the_picture_shown(nav_com, monkeypatch, capsys):
    """No button: the editor asks once the hand has stopped, with the argv the
    real command then answers."""
    from glasslinkxp.main import main

    app, editor, _frame = nav_com
    started = asked(app, monkeypatch)
    _draw(editor, "pfd", "com", synth.RADIO_REGIONS["com"])
    assert started == [] and editor._check_timer is not None
    editor.check()
    (argv,) = started
    (region,) = parse_region_arguments([argv[argv.index("--region") + 1]], ["pfd", "mfd"])
    assert (region.display, region.box) == ("pfd", "com")
    assert (region.x, region.y, region.w, region.h) == pytest.approx(synth.RADIO_REGIONS["com"])

    assert main(argv) == 0
    for line in capsys.readouterr().out.splitlines():
        app._task_event(Line(line))
    app._task_event(Finished(0))
    assert "COM row 1" in editor.note.cget("text")
    assert editor.picture.picked == 1 and editor.picture.canvas.find_withtag("picked")

    # Moved, the answer is about somewhere else.
    _draw(editor, "pfd", "com", (0.02, 0.5, 0.10, 0.08))
    assert editor.picture.picked is None
    assert "COM row" not in editor.note.cget("text")


def test_an_answer_about_a_box_since_moved_is_not_shown(nav_com, monkeypatch, capsys):
    from glasslinkxp.main import main

    app, editor, _frame = nav_com
    started = asked(app, monkeypatch)
    _draw(editor, "pfd", "com", synth.RADIO_REGIONS["com"])
    editor.check()
    main(started[0])
    _draw(editor, "pfd", "com", (0.02, 0.5, 0.10, 0.08))
    for line in capsys.readouterr().out.splitlines():
        app._task_event(Line(line))
    app._task_event(Finished(0))
    assert editor.picture.picked is None


def test_saving_changes_the_aircrafts_file_and_nothing_else_in_it(nav_com):
    app, editor, _frame = nav_com
    path = app.project_root / "profiles" / "sr22.toml"
    before = path.read_text(encoding="utf-8")
    _draw(editor, "pfd", "com", (0.5, 0.1, 0.1, 0.1))
    editor.save()
    after = path.read_text(encoding="utf-8")
    changed = [(a, b) for a, b in zip(before.splitlines(), after.splitlines()) if a != b]
    assert len(changed) == 1 and changed[0][1].startswith("com = ")
    assert RadioRegion("pfd", "com", 0.5, 0.1, 0.1, 0.1) in _profile(app).radios
    assert not editor.unsaved()
    assert load_config(app.config_path).radios == ()


def test_removing_every_box_says_the_aircraft_has_none(nav_com):
    """Which is not the same as going by Default's."""
    app, editor, _frame = nav_com
    for display, box in list(editor.regions):
        editor.display.choose(display)
        editor.box.choose(box)
        editor.remove_link.command()
    assert not editor.remove_link.winfo_manager()
    editor.save()
    assert _profile(app).radios == ()


def test_same_as_default_applies_at_once_and_drawing_ends_it(nav_com):
    app, editor, _frame = nav_com
    app.save_settings({("radios", "mfd", "com"): dict(x=0.1, y=0.1, w=0.1, h=0.1)})
    editor.inherit_box.invoke()
    assert _profile(app).radios is None
    assert set(editor.regions) == {("mfd", "com")}, "what it goes by now"
    assert not editor.unsaved()
    _draw(editor, "pfd", "com", (0.5, 0.1, 0.1, 0.1))
    assert editor.inherits.get() is False and editor.unsaved()
    editor.save()
    assert {(r.display, r.box) for r in _profile(app).radios} == {("mfd", "com"), ("pfd", "com")}


def test_the_boxes_for_every_aircraft_are_config_tomls(nav_com):
    app, editor, _frame = nav_com
    page = app.page("aircraft")
    editor.close()
    page.choose("default")
    page.open_radios()
    assert not editor.inherit_box.winfo_manager()
    _draw(editor, "pfd", "com", (0.5, 0.1, 0.1, 0.1))
    _draw(editor, "mfd", "nav", (0.2, 0.1, 0.1, 0.1))
    editor.save()
    assert len(load_config(app.config_path).radios) == 2
    editor.remove()
    editor.save()
    assert [(r.display, r.box) for r in load_config(app.config_path).radios] == [("pfd", "com")]
    assert app.config_path.read_text(encoding="utf-8").startswith(CONFIG.rstrip("\n"))


def test_undo_puts_back_what_is_saved(nav_com):
    _app, editor, _frame = nav_com
    saved = dict(editor.regions)
    _draw(editor, "pfd", "com", (0.5, 0.1, 0.1, 0.1))
    editor.undo()
    assert editor.regions == saved and not editor.save_button.winfo_manager()


def test_leaving_with_boxes_unsaved_asks(nav_com, monkeypatch):
    app, editor, _frame = nav_com
    page, answer = app.page("aircraft"), [False]
    monkeypatch.setattr("tkinter.messagebox.askokcancel", lambda *a, **k: answer[0])
    _draw(editor, "pfd", "com", (0.5, 0.1, 0.1, 0.1))
    editor.close()
    assert page._view is editor and editor.unsaved()
    answer[0] = True
    editor.close()
    assert page._view is page.overview
    monkeypatch.setattr("tkinter.messagebox.askokcancel",
                        lambda *a, **k: pytest.fail("nothing to lose"))
    page.open_radios()
    editor.close()


def test_boxes_survive_a_change_made_elsewhere(nav_com):
    app, editor, _frame = nav_com
    _draw(editor, "pfd", "com", (0.5, 0.1, 0.1, 0.1))
    app.save_settings({("app", "loop_hz"): 9.0})
    assert editor.regions[("pfd", "com")] == (0.5, 0.1, 0.1, 0.1) and editor.unsaved()


def test_a_box_moved_in_the_file_meanwhile_is_kept(nav_com):
    """Only what was changed here goes over what the file says now, whether the
    window has noticed the change or not."""
    app, editor, _frame = nav_com
    path = app.project_root / "profiles" / "sr22.toml"
    for number, noticed in enumerate((False, True), start=1):
        _draw(editor, "pfd", "com", (0.5, 0.1 * number, 0.1, 0.1))
        (nav,) = [r for r in _profile(app).radios if r.box == "nav"]
        text = path.read_text(encoding="utf-8")
        moved = round(nav.x + 0.1, 6)
        path.write_text(text.replace(f"x = {nav.x}", f"x = {moved}"), encoding="utf-8")
        if noticed:
            app.watch_files()
            assert editor.regions[("mfd", "nav")][0] == moved
            assert editor.regions[("pfd", "com")][1] == pytest.approx(0.2)
        editor.save()
        saved = {r.box: r for r in _profile(app).radios}
        assert saved["nav"].x == moved and saved["com"].y == pytest.approx(0.1 * number)
        assert not editor.unsaved()


def test_a_default_box_moved_in_the_file_meanwhile_is_kept(nav_com):
    app, editor, _frame = nav_com
    box = dict(x=0.1, y=0.1, w=0.1, h=0.1)
    app.save_settings({("radios", "pfd", "com"): box, ("radios", "mfd", "nav"): box})
    editor.close()
    app.page("aircraft").choose("default")
    app.page("aircraft").open_radios()
    _draw(editor, "pfd", "com", (0.5, 0.1, 0.1, 0.1))
    text = app.config_path.read_text(encoding="utf-8")
    head, nav = text.rsplit("x = 0.1", 1)
    app.config_path.write_text(head + "x = 0.3" + nav, encoding="utf-8")
    editor.save()
    assert {r.box: r.x for r in load_config(app.config_path).radios} == {"com": 0.5, "nav": 0.3}


def test_boxes_for_an_aircraft_that_has_gone_are_not_given_to_every_aircraft(nav_com):
    app, editor, _frame = nav_com
    _draw(editor, "pfd", "com", (0.5, 0.1, 0.1, 0.1))
    (app.project_root / "profiles" / "sr22.toml").unlink()
    app.watch_files()
    editor.save()
    assert "Not saved" in app.status.label.cget("text")
    assert load_config(app.config_path).radios == ()
    assert editor.unsaved()
