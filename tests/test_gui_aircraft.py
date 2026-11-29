"""The Aircraft tab: the profiles, which one is in use, and editing one.

Needs a display (skips without one):  xvfb-run -a python -m pytest tests/test_gui_aircraft.py

Where the tab reads something a command printed -- ``profiles`` naming the
loaded aircraft, ``screen-template``'s block -- the input is that command's
real output, run here, never a sample typed in.
"""

from pathlib import Path

import cv2
import pytest

from glasslinkxp import synth
from glasslinkxp.gui import prefs, tabs
from glasslinkxp.gui.runner import Line
from glasslinkxp.main import main
from glasslinkxp.profiles import load_profile

tk = pytest.importorskip("tkinter")

EXAMPLE = Path(__file__).resolve().parents[1] / "src" / "profiles" / "example.toml"


@pytest.fixture
def aircraft(tmp_path, monkeypatch):
    from glasslinkxp.gui.app import build

    monkeypatch.setattr(prefs, "prefs_path", lambda: tmp_path / "gui.json")
    monkeypatch.setattr(prefs, "project_root", lambda: tmp_path)
    config = tmp_path / "config.toml"
    config.write_text('[app]\nprofiles_dir = "planes"\n', encoding="utf-8")
    folder = tmp_path / "planes"
    folder.mkdir()
    (folder / "example.toml").write_text(EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
    (folder / "broken.toml").write_text("[aircraft]\nname = 'no match rule'\n",
                                        encoding="utf-8")
    try:
        root = tk.Tk()
    except tk.TclError as exc:  # pragma: no cover - depends on the machine
        pytest.skip(f"no display available for Tk ({exc})")
    root.withdraw()
    app = build(root, config)
    tab = root.nametowidget(app.notebook.tabs()[tabs.tab_index("AircraftTab")])
    yield app, tab, folder
    root.destroy()


def _printed(capsys, argv):
    main(argv)
    return capsys.readouterr().out.splitlines()


def test_the_list_is_what_the_daemon_would_load(aircraft):
    _app, tab, _folder = aircraft
    assert set(tab.tree.get_children()) == {"example", "broken"}
    assert tab.tree.set("example", "on") == "no"
    assert tab.tree.set("example", "icao") == "EXAMPLE"
    assert tab.tree.set("example", "radios") == "default"
    assert "error" in tab.tree.item("broken", "tags")


def test_choosing_a_broken_profile_opens_it_and_says_why_it_does_not_load(aircraft):
    _app, tab, _folder = aircraft
    tab.tree.selection_set("broken")
    tab.app.root.update()
    assert "no match rule" in tab.text.get("1.0", "end")
    assert "Will not load" in tab.check_label.cget("text")


def test_a_profile_is_made_from_a_typed_icao_and_acf(aircraft):
    _app, tab, folder = aircraft
    tab.icao.set("E55P")
    tab.acf.set("Phenom300.acf")
    tab.create()
    path = folder / "phenom300.toml"
    profile = load_profile(path, ["pfd", "mfd"])
    assert profile.icao == ("E55P",) and profile.acf == ("Phenom300.acf",)
    assert tab._key == "phenom300"
    assert "phenom300" in tab.tree.get_children()
    assert tab.text.get("1.0", "end-1c") == path.read_text(encoding="utf-8")


def test_making_a_second_one_for_the_same_aircraft_does_not_overwrite_the_first(aircraft):
    _app, tab, folder = aircraft
    tab.icao.set("E55P")
    tab.create()
    (folder / "e55p.toml").write_text((folder / "e55p.toml").read_text() + "# mine\n")
    tab.create()
    assert (folder / "e55p.toml").read_text().endswith("# mine\n")
    assert (folder / "e55p-2.toml").is_file()


def test_ask_x_plane_fills_in_what_profiles_prints(aircraft, capsys, tmp_path):
    """``profiles --live`` prints the same line as ``--icao/--acf``, from the
    same function; the line is produced here by the real command."""
    _app, tab, _folder = aircraft
    lines = _printed(capsys, ["-c", str(tmp_path / "config.toml"), "profiles",
                              "--icao", "SR22", "--acf", "Cirrus SR22 (G1000).acf"])
    tab._asked(1, lines)
    assert (tab.icao.get(), tab.acf.get()) == ("SR22", "Cirrus SR22 (G1000).acf")
    assert "no profile matches it yet" in tab.app.status._text.get()


def test_ask_x_plane_says_so_when_nothing_answered(aircraft):
    _app, tab, _folder = aircraft
    tab._asked(1, ["X-Plane did not answer at http://localhost:8086"])
    assert tab.icao.get() == ""
    assert "did not say" in tab.app.status._text.get()


def test_a_recorded_page_goes_into_the_editor_not_the_file(aircraft, capsys, tmp_path):
    app, tab, folder = aircraft
    tab.icao.set("SR22")
    tab.create()
    path = folder / "sr22.toml"
    on_disk = path.read_text(encoding="utf-8")
    frame = tmp_path / "pfd.png"
    cv2.imwrite(str(frame), synth.render_menu("pfd_top"))
    lines = _printed(capsys, ["-c", str(tmp_path / "config.toml"), "screen-template",
                              "--image", str(frame), "--display", "pfd", "--name", "pfd-top"])
    tab._recorded(0, lines)
    assert path.read_text(encoding="utf-8") == on_disk
    assert tab.unsaved()
    assert 'name = "pfd-top"' in tab.text.get("1.0", "end")
    assert "1 page(s)" in tab.check_label.cget("text")
    tab.save()
    (page,) = load_profile(path, ["pfd", "mfd"]).screens
    assert page.name == "pfd-top" and page.display == "pfd"
    assert "within a few seconds" in app.status._text.get()


def test_saving_text_that_will_not_load_asks_first(aircraft, monkeypatch):
    _app, tab, folder = aircraft
    tab.tree.selection_set("example")
    tab.app.root.update()
    tab.text.delete("1.0", "end")
    tab.text.insert("1.0", '[aircraft]\nname = "nothing to match"\n')
    asked = []
    monkeypatch.setattr("tkinter.messagebox.askokcancel",
                        lambda *a, **k: (asked.append(a[1]), False)[1])
    tab.save()
    assert asked and "skip" in asked[0]
    assert (folder / "example.toml").read_text() == EXAMPLE.read_text()


def test_switching_a_profile_on_keeps_its_comments(aircraft):
    _app, tab, folder = aircraft
    tab.tree.selection_set("example")
    tab.app.root.update()
    assert tab.toggle_button.cget("text") == "Switch on"
    tab.toggle_enabled()
    after = (folder / "example.toml").read_text(encoding="utf-8")
    assert after == EXAMPLE.read_text(encoding="utf-8").replace("\nenabled = false\n",
                                                                "\nenabled = true\n")
    assert tab.tree.set("example", "on") == "yes"
    assert tab.toggle_button.cget("text") == "Switch off"


def test_the_profile_the_running_daemon_chose_is_marked(aircraft, tmp_path):
    """Read from run's own log line, through the Run tab that owns the output."""
    from test_gui_logparse import _profile_log_lines

    from glasslinkxp.profiles import AircraftIdentity

    app, tab, _folder = aircraft
    (tmp_path / "elsewhere").mkdir()
    (line,) = _profile_log_lines(tmp_path / "elsewhere", [AircraftIdentity("E55P", "x.acf")],
                                 profile_keys=("example",))
    run = app.root.nametowidget(app.notebook.tabs()[tabs.tab_index("RunTab")])
    run._set_running(True)
    run.on_event(Line(line))
    assert tab.live_text.get() == "E55P (x.acf): profile 'example'"
    assert tab.tree.item("example", "text") == tabs.ACTIVE_MARK + "example"
    assert "active" in tab.tree.item("example", "tags")
    run._set_running(False)
    assert tab.tree.item("example", "text") == "example"
    assert "not running" in tab.live_text.get()


def test_draw_its_boxes_opens_the_nav_com_tab_on_that_profile(aircraft):
    app, tab, _folder = aircraft
    tab.tree.selection_set("example")
    app.root.update()
    tab._to_radios()
    radios = app.root.nametowidget(app.notebook.tabs()[tabs.tab_index("RadiosTab")])
    assert app.notebook.index("current") == tabs.tab_index("RadiosTab")
    assert radios.target_key() == "example"


# -- the file under the editor ---------------------------------------------------


def _edit(tab, key, note="# my note\n"):
    tab.tree.selection_set(key)
    tab.app.root.update()
    tab.text.insert("end", note)
    assert tab.unsaved()


def _boxes_saved_from_the_nav_com_tab(app, key, monkeypatch, asked):
    """Record a page, draw its NAV/COM boxes, Save there -- as reported."""
    radios = app.root.nametowidget(app.notebook.tabs()[tabs.tab_index("RadiosTab")])
    radios.check = lambda: None
    radios.select_target(key)
    radios._regions[("pfd", "com")] = (0.70, 0.01, 0.15, 0.09)
    monkeypatch.setattr("tkinter.messagebox.askokcancel",
                        lambda *a, **k: (asked.append(a[1]), True)[1])
    radios.save()
    monkeypatch.undo()


def test_saving_the_editor_over_boxes_the_nav_com_tab_saved_asks_first(aircraft, monkeypatch):
    """The editor's text is the whole file: saved without a check, it wiped
    the [radios] the NAV/COM tab had just written to the same profile."""
    app, tab, folder = aircraft
    path = folder / "example.toml"
    _edit(tab, "example")
    asked = []
    _boxes_saved_from_the_nav_com_tab(app, "example", monkeypatch, asked)
    assert asked and "unsaved edits to example.toml" in asked[0], \
        "the NAV/COM tab warns before writing a file the editor has edits to"
    with_boxes = path.read_text(encoding="utf-8")
    assert load_profile(path, ["pfd", "mfd"]).radios

    answers = []
    monkeypatch.setattr("tkinter.messagebox.askyesnocancel",
                        lambda *a, **k: (answers.append(a[1]), None)[1])
    tab.save()  # Cancel
    assert answers and "changed on disk" in answers[0]
    assert path.read_text(encoding="utf-8") == with_boxes
    assert tab.unsaved(), "the edits are still here"

    monkeypatch.setattr("tkinter.messagebox.askyesnocancel", lambda *a, **k: False)
    tab.save()  # No: reload
    assert path.read_text(encoding="utf-8") == with_boxes
    assert tab.text.get("1.0", "end-1c") == with_boxes and not tab.unsaved()


def test_overwriting_a_file_changed_on_disk_is_a_choice(aircraft, monkeypatch):
    app, tab, folder = aircraft
    path = folder / "example.toml"
    _edit(tab, "example")
    path.write_text(path.read_text(encoding="utf-8") + "# from elsewhere\n", encoding="utf-8")
    monkeypatch.setattr("tkinter.messagebox.askyesnocancel", lambda *a, **k: True)
    tab.save()
    after = path.read_text(encoding="utf-8")
    assert "# my note" in after and "# from elsewhere" not in after


def test_an_unchanged_file_saves_without_asking(aircraft, monkeypatch):
    _app, tab, folder = aircraft
    _edit(tab, "example")
    monkeypatch.setattr("tkinter.messagebox.askyesnocancel",
                        lambda *a, **k: pytest.fail("nothing changed on disk"))
    tab.save()
    assert (folder / "example.toml").read_text(encoding="utf-8").endswith("# my note\n")


def test_a_profile_renamed_while_open_is_said_and_not_looked_up_again(aircraft, monkeypatch):
    """Save used to look the file up again by key: a KeyError after a rename
    and Reload, swallowed under pythonw.exe, so Save silently did nothing."""
    app, tab, folder = aircraft
    _edit(tab, "example")
    path = folder / "example.toml"
    path.rename(folder / "renamed.toml")
    tab.refresh()  # the Reload button
    assert "no longer exists" in tab.path_text.get()
    assert "no longer exists" in app.status._text.get()
    monkeypatch.setattr("tkinter.messagebox.askokcancel", lambda *a, **k: False)
    tab.save()
    assert not path.exists()
    monkeypatch.setattr("tkinter.messagebox.askokcancel", lambda *a, **k: True)
    tab.save()
    assert path.read_text(encoding="utf-8").endswith("# my note\n"), \
        "written back where it was opened, and only when asked"


def test_a_change_of_profiles_folder_does_not_retarget_the_editor(aircraft, monkeypatch,
                                                                    tmp_path):
    """After the folder changed, the same key named a different file -- and
    Save wrote the editor's text over it."""
    app, tab, folder = aircraft
    _edit(tab, "example")
    other = tmp_path / "other"
    other.mkdir()
    theirs = other / "example.toml"
    theirs.write_text(EXAMPLE.read_text(encoding="utf-8") + "# theirs\n", encoding="utf-8")
    app.document["app"]["profiles_dir"] = "other"
    app.notify_config_changed()
    assert "not in the profiles folder" in tab.path_text.get()
    monkeypatch.setattr("tkinter.messagebox.askokcancel", lambda *a, **k: True)
    tab.save()
    assert theirs.read_text(encoding="utf-8").endswith("# theirs\n")
    assert (folder / "example.toml").read_text(encoding="utf-8").endswith("# my note\n")


def test_creating_a_profile_asks_before_discarding_unsaved_edits(aircraft, monkeypatch):
    _app, tab, folder = aircraft
    _edit(tab, "example")
    asked = []
    monkeypatch.setattr("tkinter.messagebox.askyesno",
                        lambda *a, **k: (asked.append(a[1]), False)[1])
    tab.icao.set("E55P")
    tab.create()
    assert asked and "Discard" in asked[0]
    assert not (folder / "e55p.toml").exists()
    assert tab._key == "example" and "# my note" in tab.text.get("1.0", "end")

    monkeypatch.setattr("tkinter.messagebox.askyesno", lambda *a, **k: True)
    tab.create()
    assert (folder / "e55p.toml").is_file() and tab._key == "e55p"


def test_a_recorded_page_goes_to_the_profile_it_was_recorded_for(aircraft, monkeypatch,
                                                                  capsys, tmp_path):
    """screen-template is asynchronous: it used to land in whichever profile
    happened to be open when it finished."""
    app, tab, _folder = aircraft
    tab.tree.selection_set("example")
    app.root.update()
    finished = []
    monkeypatch.setattr(app, "run_task",
                        lambda spec, values, pane, on_finish: finished.append(on_finish))
    tab.page_name.set("pfd-top")
    tab.record_page()
    tab.tree.selection_set("broken")
    app.root.update()
    assert tab._key == "broken"
    before = tab.text.get("1.0", "end-1c")
    frame = tmp_path / "pfd.png"
    cv2.imwrite(str(frame), synth.render_menu("pfd_top"))
    lines = _printed(capsys, ["-c", str(tmp_path / "config.toml"), "screen-template",
                              "--image", str(frame), "--display", "pfd", "--name", "pfd-top"])
    finished[0](0, lines)
    assert tab.text.get("1.0", "end-1c") == before
    assert "not added" in app.status._text.get()
