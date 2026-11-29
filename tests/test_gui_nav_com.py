"""The NAV/COM tab, as it is used: draw a box, check it, save it somewhere.

Needs a display (skips without one):  xvfb-run -a python -m pytest tests/test_gui_nav_com.py

The verdict is ``dump-radios``'s, so these produce it with the real command
over a synthetic frame and hand the tab exactly what the command printed --
the same rule the log parsers are held to.
"""

import tomllib
from pathlib import Path

import cv2
import pytest

from glasslinkxp import synth
from glasslinkxp.config import RadioRegion, load_config, parse_region_arguments
from glasslinkxp.gui import commands, geometry, prefs, tabs
from glasslinkxp.profiles import load_profile

tk = pytest.importorskip("tkinter")

EXAMPLE = Path(__file__).resolve().parents[1] / "src" / "profiles" / "example.toml"


@pytest.fixture
def nav_com(tmp_path, monkeypatch):
    """A mapped window on the NAV/COM tab with a picture of the radio boxes,
    a config file, and one profile (the commented example) to save into."""
    from glasslinkxp.gui.app import build

    monkeypatch.setattr(prefs, "prefs_path", lambda: tmp_path / "gui.json")
    monkeypatch.setattr(prefs, "project_root", lambda: tmp_path)
    pictures = tmp_path / "calibration"
    pictures.mkdir()
    frame = synth.render_menu("radios", radios={"com": 1, "nav": 2})
    cv2.imwrite(str(pictures / "pfd_raw.png"), frame)
    config = tmp_path / "config.toml"
    config.write_text("[app]\nloop_hz = 10.0\n", encoding="utf-8")
    (tmp_path / "profiles").mkdir()
    (tmp_path / "profiles" / "sr22.toml").write_text(
        EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
    try:
        root = tk.Tk()
    except tk.TclError as exc:  # pragma: no cover - depends on the machine
        pytest.skip(f"no display available for Tk ({exc})")
    root.geometry("1100x800+0+0")
    app = build(root, config)
    tab = root.nametowidget(app.notebook.tabs()[tabs.tab_index("RadiosTab")])
    app.notebook.select(tabs.tab_index("RadiosTab"))
    tab.display.set("pfd")
    tab.refresh()
    root.update()
    if tab.picture.view() is None:  # pragma: no cover - a window manager oddity
        root.destroy()
        pytest.skip("the canvas was never given a size")
    yield app, tab, frame
    root.destroy()


def _drag(canvas, root, start, end):
    canvas.event_generate("<Button-1>", x=int(start[0]), y=int(start[1]))
    root.update()
    canvas.event_generate("<B1-Motion>", x=int(end[0]), y=int(end[1]))
    root.update()
    canvas.event_generate("<ButtonRelease-1>", x=int(end[0]), y=int(end[1]))
    root.update()


def _draw(tab, box, rect):
    tab.box.set(box)
    tab._show_box()
    tab._from_canvas(geometry.region_geometry(*rect))


def _dump(capsys, argv):
    """What the real dump-radios prints for an argv the tab built."""
    from glasslinkxp.main import main

    assert main(argv) == 0, "dump-radios failed"
    return capsys.readouterr().out.splitlines()


def test_with_no_box_a_drag_anywhere_draws_one(nav_com):
    app, tab, frame = nav_com
    assert tab.picture._geometry is None
    view = tab.picture.view()
    height, width = frame.shape[:2]
    start = view.to_canvas(0.70 * width, 0.01 * height)
    end = view.to_canvas(0.85 * width, 0.10 * height)
    _drag(tab.picture.canvas, app.root, start, end)
    x, y, w, h = tab._regions[("pfd", "com")]
    assert x == pytest.approx(0.70, abs=0.01) and w == pytest.approx(0.15, abs=0.01)
    assert tab.unsaved()


def test_the_box_and_its_midline_are_drawn_where_the_daemon_splits_it(nav_com):
    from glasslinkxp import radios

    app, tab, frame = nav_com
    rect = synth.RADIO_REGIONS["com"]
    _draw(tab, "com", rect)
    app.root.update()
    view = tab.picture.view()
    real = radios.region_rect(frame.shape, RadioRegion("pfd", "com", *rect))
    drawn = tab.picture.canvas.coords(tab.picture.canvas.find_withtag("box")[0])
    assert drawn == pytest.approx(list(view.rect_to_canvas(real.x, real.y, real.w, real.h)),
                                  abs=0.51)
    (line,) = tab.picture.canvas.find_withtag("midline")
    middle = tab.picture.canvas.coords(line)[1]
    assert middle == pytest.approx(view.to_canvas(0, real.y + real.h / 2)[1], abs=0.51)


def test_check_measures_an_unsaved_box_exactly_as_drawn(nav_com, monkeypatch):
    app, tab, _frame = nav_com
    _draw(tab, "com", synth.RADIO_REGIONS["com"])
    ran = []
    monkeypatch.setattr(app, "run_task", lambda spec, values, *a, **k: ran.append(values))
    tab.check()
    (values,) = ran
    assert "profile" not in values
    (region,) = parse_region_arguments(values["region"], ["pfd", "mfd"])
    assert (region.display, region.box) == ("pfd", "com")
    assert (region.x, region.y, region.w, region.h) == pytest.approx(synth.RADIO_REGIONS["com"])


def test_the_verdict_tints_the_half_dump_radios_picked(nav_com, monkeypatch, capsys, tmp_path):
    app, tab, _frame = nav_com
    _draw(tab, "nav", synth.RADIO_REGIONS["nav"])
    _draw(tab, "com", synth.RADIO_REGIONS["com"])
    ran = []
    monkeypatch.setattr(app, "run_task", lambda spec, values, *a, **k: ran.append(
        commands.build_argv(spec, {**values, "image": str(tmp_path / "calibration" /
                                                         "pfd_raw.png")})))
    tab.check()
    tab._checked(0, _dump(capsys, ran[0]))
    assert tab.picture.picked == 1, "COM row 1 is the cyan one"
    assert tab.picture.canvas.find_withtag("picked")
    assert "row 1" in tab.verdict.cget("text")
    assert tab.crop_view._path.name == "pfd_com_crop.png"
    assert tab.crop_view.allow_shrink is False and tab.mask_view.allow_shrink is False
    tab.box.set("nav")
    tab._show_box()
    assert tab.picture.picked == 2

    # Move the box and the verdict no longer describes it.
    _draw(tab, "nav", (0.02, 0.01, 0.10, 0.08))
    assert tab.picture.picked is None
    assert "Check again" in tab.verdict.cget("text")


def test_saving_to_the_default_writes_config_toml(nav_com):
    app, tab, _frame = nav_com
    _draw(tab, "com", synth.RADIO_REGIONS["com"])
    tab.check = lambda: None
    tab.save()
    (region,) = load_config(app.config_path).radios
    assert (region.display, region.box) == ("pfd", "com")
    assert (region.x, region.y, region.w, region.h) == pytest.approx(synth.RADIO_REGIONS["com"])
    assert not tab.unsaved()


def test_saving_to_a_profile_keeps_its_comments(nav_com):
    app, tab, _frame = nav_com
    path = app.project_root / "profiles" / "sr22.toml"
    before = path.read_text(encoding="utf-8")
    tab.check = lambda: None
    tab.select_target("sr22")
    assert tab.target_key() == "sr22"
    assert tab._saved is None, "the example has no [radios] of its own"
    _draw(tab, "com", synth.RADIO_REGIONS["com"])
    tab.save()
    after = path.read_text(encoding="utf-8")
    assert after.startswith(before.rstrip("\n") + "\n")
    (region,) = load_profile(path, ["pfd", "mfd"]).radios
    assert region.box == "com"
    assert "radios" not in tomllib.loads(app.config_path.read_text(encoding="utf-8"))

    # Clearing the only box leaves an empty table: this aircraft has none.
    tab.clear_box()
    tab.save()
    assert load_profile(path, ["pfd", "mfd"]).radios == ()

    # And handing it back to config.toml removes the table altogether.
    import tkinter.messagebox as mb

    original = mb.askokcancel
    mb.askokcancel = lambda *a, **k: True
    try:
        tab.use_default_boxes()
    finally:
        mb.askokcancel = original
    assert load_profile(path, ["pfd", "mfd"]).radios is None
    assert path.read_text(encoding="utf-8") == before


def test_a_saved_profile_is_checked_as_the_daemon_will_select_it(nav_com, monkeypatch):
    app, tab, _frame = nav_com
    tab.select_target("sr22")
    _draw(tab, "com", synth.RADIO_REGIONS["com"])
    ran = []
    monkeypatch.setattr(app, "run_task", lambda spec, values, *a, **k: ran.append(values))
    tab.save()
    assert ran[-1].get("profile") == "sr22" and "region" not in ran[-1]


def test_unsaved_boxes_survive_another_tab_saving_the_config(nav_com):
    app, tab, _frame = nav_com
    _draw(tab, "com", synth.RADIO_REGIONS["com"])
    app.notify_config_changed()
    assert ("pfd", "com") in tab._regions and tab.unsaved()


def test_the_running_daemons_rows_are_shown_beside_the_verdict(nav_com):
    from glasslinkxp.gui.runner import Line

    app, tab, _frame = nav_com
    run = app.root.nametowidget(app.notebook.tabs()[tabs.tab_index("RunTab")])
    run._set_running(True)
    run.on_event(Line("12:00:01 INFO    glasslinkxp.radios: radio com: 2 (pfd)"))
    assert "COM 2 (pfd)" in tab.live.cget("text")
    run._set_running(False)
    assert tab.live.cget("text") == ""


def test_boxes_drawn_before_choosing_where_they_go_can_be_kept(nav_com, monkeypatch):
    """Draw first, then pick the profile: the drawing is offered to it."""
    app, tab, _frame = nav_com
    _draw(tab, "com", synth.RADIO_REGIONS["com"])
    monkeypatch.setattr("tkinter.messagebox.askyesno", lambda *a, **k: True)
    tab.target.set("Profile: sr22")
    tab._target_chosen()
    assert tab.target_key() == "sr22"
    assert ("pfd", "com") in tab._regions and tab.unsaved()
    assert tab._saved is None, "compared against the profile's own (none)"

    # Declined, the new target's own boxes are shown instead.
    monkeypatch.setattr("tkinter.messagebox.askyesno", lambda *a, **k: False)
    tab.target.set(tabs.DEFAULT_TARGET)
    tab._target_chosen()
    assert tab._regions == {} and not tab.unsaved()


def test_saving_nothing_to_a_profile_that_inherits_changes_nothing(nav_com):
    """An empty [radios] means "no boxes in this aircraft"; an empty editor on
    a profile that uses config.toml's must not write one."""
    app, tab, _frame = nav_com
    path = app.project_root / "profiles" / "sr22.toml"
    before = path.read_text(encoding="utf-8")
    tab.select_target("sr22")
    tab.save()
    assert path.read_text(encoding="utf-8") == before
    assert "Nothing to save" in app.status._text.get()


def test_boxes_for_a_profile_that_vanished_are_not_saved_to_the_default(nav_com, monkeypatch):
    """Falling back to config.toml silently, with the boxes kept, made one
    aircraft's boxes every aircraft's on the next Save."""
    app, tab, _frame = nav_com
    tab.check = lambda: None
    tab.select_target("sr22")
    _draw(tab, "com", synth.RADIO_REGIONS["com"])
    (app.project_root / "profiles" / "sr22.toml").unlink()
    tab.refresh()
    assert tab.target.get() == tabs.NO_TARGET
    assert "sr22" in app.status._text.get()
    assert ("pfd", "com") in tab._regions, "the drawing is kept"
    warned = []
    monkeypatch.setattr("tkinter.messagebox.showwarning",
                        lambda *a, **k: warned.append(a[1]))
    tab.save()
    assert warned and "Save to" in warned[0]
    assert load_config(app.config_path).radios == ()

    # An explicit choice of the default, keeping the boxes, saves them there.
    monkeypatch.setattr("tkinter.messagebox.askyesno", lambda *a, **k: True)
    tab.target.set(tabs.DEFAULT_TARGET)
    tab._target_chosen()
    tab.save()
    (region,) = load_config(app.config_path).radios
    assert region.box == "com"


def test_a_profile_that_vanished_with_nothing_drawn_shows_the_default(nav_com):
    app, tab, _frame = nav_com
    tab.select_target("sr22")
    (app.project_root / "profiles" / "sr22.toml").unlink()
    tab.refresh()
    assert tab.target.get() == tabs.DEFAULT_TARGET and not tab.unsaved()
