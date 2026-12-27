"""The Aircraft page: the profiles as a form, and the softkey page editor.

Needs a display (skips without one):  xvfb-run -a python -m pytest tests/test_gui_aircraft.py

Which aircraft is loaded reaches the page through the daemon's own log lines,
so these take them from the real tracker. What the page writes is read back
with the daemon's own loader.
"""

from pathlib import Path

import pytest
from test_gui_app import asked, said, window  # noqa: F401 - a fixture
from test_gui_logparse import _profile_log_lines

from glasslinkxp.config import load_config
from glasslinkxp.gui import commands
from glasslinkxp.gui.runner import Finished, Line
from glasslinkxp.profiles import AircraftIdentity, load_default, load_profile, load_profiles
from glasslinkxp.screens import MATCH_CELLS

SHIPPED = Path(__file__).resolve().parents[1] / "src" / "profiles"


@pytest.fixture
def aircraft(window, tmp_path):  # noqa: F811
    folder = tmp_path / "profiles"
    folder.mkdir()
    for name in ("default", "example", "sr22"):
        (folder / f"{name}.toml").write_bytes((SHIPPED / f"{name}.toml").read_bytes())
    app = window(page="aircraft", size="1200x860")
    return app, app.page("aircraft"), folder


def _fly(app, tmp_path, icao, acf, keys=("phenom300",)):
    """The running daemon says which aircraft is loaded."""
    where = tmp_path / f"said-{icao}"
    where.mkdir()
    (line,) = _profile_log_lines(where, [AircraftIdentity(icao, acf)], profile_keys=keys)
    app.page("monitor")._set_running(True)
    app.page("monitor").on_event(Line(line))


def _entries(page):
    return page.list.entries()


# -- the list -----------------------------------------------------------------


def test_default_comes_first_then_the_aircraft_then_adding_one(aircraft):
    _app, page, folder = aircraft
    entries = _entries(page)
    assert list(entries) == ["default", "sr22", "<new>"], "the example is for writing by hand"
    assert entries["sr22"][0] == load_profile(folder / "sr22.toml").name
    assert page.chosen == "default"


def test_the_loaded_aircraft_is_marked_and_shown_first(aircraft, tmp_path):
    app, page, _folder = aircraft
    app.page("monitor")._set_running(True)
    app.daemon_status.feed("12:00:00 INFO    glasslinkxp.aircraft: "
                           + _selected("SR22", "SR22.acf", "sr22"))
    app.notify_daemon_status()
    assert _entries(page)["sr22"][1] == "Loaded now"
    assert page.chosen == "sr22"
    assert app.aircraft_pill.cget("text") == _entries(page)["sr22"][0]
    page.choose("default")
    app.notify_daemon_status()
    assert page.chosen == "default", "a choice is not overruled"
    app.page("monitor")._set_running(False)
    assert _entries(page)["sr22"][1] == ""


def _selected(icao, acf, key):
    from glasslinkxp.aircraft import AIRCRAFT_PROFILE

    return AIRCRAFT_PROFILE % (icao, acf, key)


def test_a_profile_changed_by_hand_is_taken_up_by_itself(aircraft):
    app, page, folder = aircraft
    page.choose("sr22")
    path = folder / "sr22.toml"
    path.write_text(path.read_text(encoding="utf-8").replace("Cirrus SR22\"", "Mine\""),
                    encoding="utf-8")
    app.watch_files()
    assert _entries(page)["sr22"][0] == "Mine"
    assert page.form.name.get() == "Mine"


def test_a_file_that_will_not_load_says_why_and_offers_only_the_file(aircraft, monkeypatch):
    from glasslinkxp.gui import aircraftpage

    app, page, folder = aircraft
    (folder / "broken.toml").write_text('[aircraft]\nname = "x"\n', encoding="utf-8")
    app.watch_files()
    assert _entries(page)["broken"] == ("broken.toml", "Will not load")
    page.choose("broken")
    assert page.broken.winfo_manager() and not page.form.winfo_manager()
    assert "no icao" in page.broken.reason.cget("text")
    opened = []
    monkeypatch.setattr(aircraftpage, "open_file", lambda path: opened.append(path) or "")
    page.broken.open_button.invoke()
    assert opened == [folder / "broken.toml"]
    # Mended in the editor, it is an ordinary profile again.
    (folder / "broken.toml").write_text('[aircraft]\nicao = "X"\n', encoding="utf-8")
    app.watch_files()
    assert page.form.winfo_manager() and page.chosen == "broken"


def test_a_broken_default_is_listed_as_broken(aircraft):
    app, page, folder = aircraft
    (folder / "default.toml").write_text("[[screen]\n", encoding="utf-8")
    app.watch_files()
    page.choose("default")
    assert page.broken.winfo_manager()


# -- the form ------------------------------------------------------------------


def test_each_field_applies_when_it_is_left(aircraft):
    app, page, folder = aircraft
    page.choose("sr22")
    path = folder / "sr22.toml"
    before = path.read_text(encoding="utf-8")
    page.form.name.on_commit("My SR22")
    page.form.acf.on_commit("SR22.acf, Cirrus")
    page.form.icao.on_commit("SR22, SR20")
    profile = load_profile(path)
    assert (profile.name, profile.acf, profile.icao) == (
        "My SR22", ("SR22.acf", "Cirrus"), ("SR22", "SR20"))
    after = path.read_text(encoding="utf-8")
    assert len([1 for a, b in zip(before.splitlines(), after.splitlines()) if a != b]) == 3
    assert _entries(page)["sr22"][0] == "My SR22"


def test_the_switch_turns_the_profile_off(aircraft):
    _app, page, folder = aircraft
    page.choose("sr22")
    page.form.use.set(False)
    page.form._set_use()
    assert load_profile(folder / "sr22.toml").enabled is False
    assert _entries(page)["sr22"][1] == "Off"


def test_a_profile_cannot_be_left_matching_nothing(aircraft):
    app, page, folder = aircraft
    page.choose("sr22")
    page.form._set_fits(icao="")
    page.form._set_fits(acf="")
    assert load_profile(folder / "sr22.toml").acf == ("SR22.acf", "SR22TN.acf")
    assert page.form.acf.get() == "SR22.acf, SR22TN.acf", "put back"
    assert "needs" in said(app)


def test_the_pages_are_shown_under_their_display_with_their_identifying_keys(aircraft):
    _app, page, folder = aircraft
    page.choose("default")
    screens = load_default(folder).screens
    shown = {row.name: row for _title, rows in page.form.pages._groups for row in rows}
    assert list(shown) == [s.name for s in screens]
    for screen in screens:
        assert shown[screen.name].match == frozenset(screen.match)
        assert dict(shown[screen.name].labels) == {**screen.labels, **screen.match}
    assert not page.form.identity.winfo_manager(), "Default is for every aircraft"


def test_clicking_a_page_opens_it(aircraft):
    app, page, _folder = aircraft
    page.choose("sr22")
    app.root.update()
    top, bottom, name = page.form.pages._spans[0]
    page.form.pages.event_generate("<Button-1>", x=40, y=int((top + bottom) / 2))
    assert page._view is page.page_editor
    assert page.page_editor.name.get() == name


def test_the_boxes_are_described(aircraft):
    app, page, folder = aircraft
    page.choose("sr22")
    assert page.form.radios.cget("text") == "COM on the PFD, NAV on the MFD"
    page.choose("default")
    assert page.form.radios.cget("text") == "None"


# -- the names of its windows ---------------------------------------------------


def _choose(box, text):
    box.set(text)
    box.event_generate("<<ComboboxSelected>>")


def test_an_aircrafts_window_is_named_in_its_own_profile(aircraft):
    app, page, folder = aircraft
    config = app.config_path.read_bytes()
    page.choose("sr22")
    box, note = page.form.window_boxes["pfd"], page.form.window_notes["pfd"]
    assert (box.get(), note.cget("text")) == ("Same as Default", "pilot-1000")
    _choose(box, "Cirrus SR22's PFD")
    assert load_profile(folder / "sr22.toml").windows == {"pfd": "Cirrus SR22's PFD"}
    assert (box.get(), note.cget("text")) == ("Cirrus SR22's PFD", "")
    assert page.form.window_boxes["mfd"].get() == "Same as Default"
    assert app.config_path.read_bytes() == config
    for back in ("Same as Default", ""):
        _choose(box, "other")
        _choose(box, back)
        assert load_profile(folder / "sr22.toml").windows == {}
        assert box.get() == "Same as Default"


def test_defaults_window_names_are_the_ones_in_config_toml(aircraft):
    app, page, _folder = aircraft
    page.choose("default")
    box = page.form.window_boxes["pfd"]
    assert box.get() == "pilot-1000"
    _choose(box, "My PFD")
    assert {d.key: d.window_title for d in load_config(app.config_path).displays} == {
        "pfd": "My PFD", "mfd": "center-1000"}
    _choose(box, "")
    assert box.get() == "My PFD", "a display has to be found by something"
    page.choose("sr22")
    assert page.form.window_notes["pfd"].cget("text") == "My PFD"


def test_the_windows_open_are_offered(aircraft, monkeypatch):
    from glasslinkxp import capture

    def found(title, class_name=capture.XPLANE_WINDOW_CLASS):
        return capture.WindowInfo(1, title, class_name, 1280, 960, 2)

    _app, page, _folder = aircraft
    monkeypatch.setattr(capture, "list_windows", lambda: [
        found("X-Plane"), found("Cirrus SR22's PFD"), found("Firefox", "MozillaWindowClass")])
    page.choose("sr22")
    assert page.form._window_choices() == ["Same as Default", "Cirrus SR22's PFD", "X-Plane"]
    page.choose("default")
    assert page.form._window_choices() == ["Cirrus SR22's PFD", "X-Plane"]
    monkeypatch.setattr(capture, "list_windows",
                        lambda: (_ for _ in ()).throw(capture.CaptureError("only on Windows")))
    assert page.form._window_choices() == [], "nothing to list is not a failure"


def test_only_the_displays_in_use_have_a_window(aircraft):
    app, page, _folder = aircraft
    page.choose("sr22")
    app.save_settings({("display", "mfd", "enabled"): False})
    assert list(page.form.window_boxes) == ["pfd"]
    app.save_settings({("display", "mfd", "enabled"): True})
    assert list(page.form.window_boxes) == ["pfd", "mfd"]


def test_a_window_name_typed_for_one_aircraft_never_reaches_another(aircraft):
    app, page, folder = aircraft
    (folder / "phenom.toml").write_text(PHENOM, encoding="utf-8")
    app.watch_files()
    config = app.config_path.read_bytes()
    for other in ("sr22", "default"):
        page.choose("phenom")
        _type(app, page.form.window_boxes["pfd"], f"typed before {other}")
        before = (folder / "sr22.toml").read_bytes()
        page.choose(other)
        app.root.update()
        assert load_profile(folder / "phenom.toml").windows == {"pfd": f"typed before {other}"}
        assert (folder / "sr22.toml").read_bytes() == before
        assert app.config_path.read_bytes() == config


PHENOM = '[aircraft]\nname = "Phenom 300"\nicao = ["E55P"]\nacf = ["Phenom300"]\n'


def _type(app, field, text):
    app.root.focus_force()
    field.focus_force()
    app.root.update()
    field.delete(0, "end")
    field.insert(0, text)


@pytest.fixture
def two(aircraft):
    app, page, folder = aircraft
    (folder / "phenom.toml").write_text(PHENOM, encoding="utf-8")
    app.watch_files()
    page.choose("phenom")
    return app, page, folder


def test_what_is_typed_for_one_aircraft_never_reaches_another(two):
    """Typed, and then the other clicked in the list: which does not take the
    focus, so the box still had it."""
    app, page, folder = two
    other = (folder / "sr22.toml").read_bytes()
    _type(app, page.form.acf, "Phenom300E")
    page.list._rows["sr22"][1].event_generate("<Button-1>", x=3, y=3)
    app.root.update()
    assert page.chosen == "sr22" and page.form.acf.get() == "SR22.acf, SR22TN.acf"
    page.form.acf.event_generate("<Return>")
    app.root.update()
    assert (folder / "sr22.toml").read_bytes() == other
    assert load_profile(folder / "phenom.toml").acf == ("Phenom300E",), "where it was meant for"


def test_nor_when_the_page_turns_to_the_loaded_aircraft_by_itself(two):
    app, page, folder = two
    other = (folder / "sr22.toml").read_bytes()
    page._picked = False
    _type(app, page.form.name, "My Phenom")
    _type(app, page.form.acf, "Phenom300E")
    app.page("monitor")._set_running(True)
    app.page("monitor").on_event(Line("12:00:00 INFO    glasslinkxp.aircraft: "
                                      + _selected("SR22", "SR22.acf", "sr22")))
    app.root.update()
    assert page.chosen == "sr22" and page.form.name.get() != "My Phenom"
    assert (folder / "sr22.toml").read_bytes() == other
    profile = load_profile(folder / "phenom.toml")
    assert (profile.name, profile.acf) == ("My Phenom", ("Phenom300E",))


def test_what_is_typed_applies_before_an_editor_opens(two):
    app, page, folder = two
    _type(app, page.form.name, "My Phenom")
    page.open_radios()
    assert load_profile(folder / "phenom.toml").name == "My Phenom"


def test_an_editor_stays_with_its_aircraft_when_another_is_loaded(two):
    """The duplicate-name check, and the file, are the one it was opened for."""
    app, page, folder = two
    page._picked = False
    page.open_page(None)
    _fill(page.page_editor, "mfd-main", {1: "A", 2: "B"}, (1, 2))
    app.page("monitor")._set_running(True)
    app.page("monitor").on_event(Line("12:00:00 INFO    glasslinkxp.aircraft: "
                                      + _selected("SR22", "SR22.acf", "sr22")))
    app.notify_profiles_changed()
    assert page.page_editor.problem() == "", "the SR22 has one of that name; this one does not"
    page.page_editor.save()
    assert [s.name for s in load_profile(folder / "phenom.toml").screens] == ["mfd-main"]
    assert page.chosen == "phenom"


def test_a_profile_may_have_boxes_on_a_display_that_is_not_used(aircraft):
    """The daemon checks it against every display there is."""
    app, page, folder = aircraft
    app.save_settings({("display", "mfd", "enabled"): False})
    assert "sr22" in _entries(page) and _entries(page)["sr22"][1] != "Will not load"
    page.choose("sr22")
    page.form.name.on_commit("Still here")
    assert load_profile(folder / "sr22.toml").name == "Still here"


def test_with_no_display_in_use_a_page_can_still_be_edited(aircraft):
    app, page, _folder = aircraft
    app.save_settings({("display", key, "enabled"): False for key in ("pfd", "mfd")})
    for key in app.pages.pages:
        app.show_page(key)
    app.show_page("aircraft")
    page.choose("default")
    page.open_page(None)
    assert page.page_editor.screen().display == "pfd"
    assert app.poll_failures == 0, app.last_poll_error


# -- adding and deleting ---------------------------------------------------------


def test_the_loaded_aircraft_can_be_added_with_one_click(aircraft, tmp_path):
    app, page, folder = aircraft
    _fly(app, tmp_path, "C172", "Cessna 172 (G1000).acf")
    assert page.banner.winfo_manager()
    assert page.add_button.cget("text") == "Add Cessna 172 (G1000)"
    page.add_button.invoke()
    (added,) = [p for p in load_profiles(folder).profiles if "C172" in p.icao]
    assert added.acf == ("Cessna 172 (G1000).acf",) and added.enabled
    assert page.chosen == added.key
    # The daemon has not picked it up yet, and still says there is none.
    page.status_changed()
    assert not page.banner.winfo_manager(), "a second click would make a pair that tie"


def test_nothing_is_offered_when_it_has_one_or_had_one_turned_off(aircraft, tmp_path):
    app, page, _folder = aircraft
    page.choose("sr22")
    page.form.use.set(False)
    page.form._set_use()
    _fly(app, tmp_path, "SR22", "SR22.acf")
    assert not page.banner.winfo_manager()


def test_two_profiles_that_tie_are_named(aircraft, tmp_path):
    app, page, _folder = aircraft
    _fly(app, tmp_path, "E55P", "Phenom300.acf", keys=("phenom-a", "phenom-b"))
    text = page.banner_text.cget("text")
    assert "phenom-a" in text and "phenom-b" in text
    assert not page.add_button.winfo_manager()


def test_an_aircraft_that_is_not_loaded_is_added_by_name(aircraft):
    app, page, folder = aircraft
    page.choose("<new>")
    page.new_form.add()
    assert "file name or its type code" in said(app)
    page.new_form.icao.insert(0, "E55P")
    page.new_form.add()
    assert load_profile(folder / "e55p.toml").icao == ("E55P",)
    assert page.chosen == "e55p" and page.form.winfo_manager()


def test_an_aircraft_called_default_does_not_become_the_default(aircraft):
    _app, page, folder = aircraft
    before = (folder / "default.toml").read_bytes()
    page.add("Default.acf", "")
    assert (folder / "default.toml").read_bytes() == before
    assert "Default.acf" in {acf for p in load_profiles(folder).profiles for acf in p.acf}


def test_deleting_asks_and_keeps_the_file(aircraft, monkeypatch):
    _app, page, folder = aircraft
    answer = [False]
    monkeypatch.setattr("tkinter.messagebox.askokcancel", lambda *a, **k: answer[0])
    text = (folder / "sr22.toml").read_bytes()
    page.choose("sr22")
    page.ask_delete()
    assert (folder / "sr22.toml").exists()
    answer[0] = True
    page.ask_delete()
    assert not (folder / "sr22.toml").exists()
    assert (folder / "sr22.toml.deleted").read_bytes() == text
    assert "sr22" not in _entries(page) and page.chosen == "default"
    # The next one of that name is saved, and saved again.
    page.add("SR22.acf", "")
    page.form.name.on_commit("Another")
    assert (folder / "sr22.toml.deleted").read_bytes() == text


# -- a softkey page ----------------------------------------------------------------


def _fill(editor, name, labels, marked):
    editor.name.put(name)
    for cell, text in labels.items():
        editor.fields[cell].put(text)
        editor._typed(cell)
    for cell in marked:
        editor.toggle(cell)


def test_an_edit_is_saved_to_that_page_alone(aircraft):
    _app, page, folder = aircraft
    path = folder / "sr22.toml"
    before = load_profile(path)
    page.choose("sr22")
    target = before.screens[1]
    page.open_page(target.name)
    editor = page.page_editor
    assert editor.screen() == type(target)(
        target.name, target.display, target.match, {**target.labels, **target.match})
    assert editor.delete_link.winfo_manager()
    empty = next(cell for cell in range(1, 13) if cell not in editor.screen().labels)
    editor.fields[empty].put("engine")
    editor._typed(empty)
    editor.save()
    after = load_profile(path)
    assert after.screens[1].labels[empty] == "ENGINE", "as the G1000 writes it"
    assert after.screens[1].match == target.match
    assert after.screens[0] == before.screens[0] and after.radios == before.radios
    assert page._view is page.overview


def test_a_key_left_empty_is_one_that_is_never_corrected(aircraft):
    _app, page, folder = aircraft
    page.choose("sr22")
    page.open_page(None)
    _fill(page.page_editor, "mine", {1: "A", 2: "B", 5: "C"}, (1, 2))
    page.page_editor.save()
    page.open_page("mine")
    page.page_editor.fields[5].put("")
    page.page_editor._typed(5)
    page.page_editor.save()
    saved = next(s for s in load_profile(folder / "sr22.toml").screens if s.name == "mine")
    assert saved.labels == {1: "A", 2: "B"}


def test_a_page_can_be_added_to_default_with_no_file_there(aircraft):
    app, page, folder = aircraft
    (folder / "default.toml").unlink()
    app.watch_files()
    page.choose("default")
    page.open_page(None)
    _fill(page.page_editor, "mine", {1: "A", 2: "B"}, (1, 2))
    page.page_editor.save()
    (screen,) = load_default(folder).screens
    assert screen.name == "mine"


def test_the_keys_that_identify_it_are_limited_and_said(aircraft):
    _app, page, _folder = aircraft
    page.choose("sr22")
    page.open_page(None)
    editor = page.page_editor
    assert editor.note.cget("text") == editor.HINT
    assert editor.save_button.instate(["disabled"])
    _fill(editor, "mine", {cell: f"K{cell}" for cell in range(1, 13)}, ())
    assert editor.save_button.instate(["disabled"]), "nothing identifies it"
    editor.toggle(1)
    assert editor.save_button.instate(["!disabled"]) and "One key" in editor.note.cget("text")
    editor.toggle(2)
    assert editor.note.cget("text") == editor.HINT
    for cell in range(3, MATCH_CELLS + 2):
        editor.toggle(cell)
    assert editor.save_button.instate(["disabled"])
    assert str(MATCH_CELLS) in editor.note.cget("text")


def test_an_empty_key_cannot_identify_a_page(aircraft):
    _app, page, _folder = aircraft
    page.choose("sr22")
    page.open_page(None)
    editor = page.page_editor
    editor.toggle(4)
    assert editor.screen().match == {}
    _fill(editor, "mine", {4: "A"}, (4,))
    editor.fields[4].put("")
    editor._typed(4)
    assert editor.marks[4].cget("text") == editor.UNMARKED


def test_a_label_too_long_for_the_stream_deck_is_refused(aircraft):
    _app, page, _folder = aircraft
    page.choose("sr22")
    page.open_page(None)
    editor = page.page_editor
    _fill(editor, "mine", {1: "ABCDEFGHIJKLMNOP", 2: "B"}, (1, 2))
    assert "too long" in editor.note.cget("text")
    assert editor.save_button.instate(["disabled"])


def test_keys_another_page_has_too_are_pointed_out(aircraft):
    _app, page, folder = aircraft
    other = load_default(folder).screens[-1]
    page.choose("sr22")
    page.open_page(None)
    editor = page.page_editor
    editor.display.choose(other.display)
    _fill(editor, "mine", {cell: text for cell, text in other.match.items()}, tuple(other.match))
    assert other.name in editor.note.cget("text") and "also has" in editor.note.cget("text")
    assert editor.save_button.instate(["!disabled"]), "an aircraft's page may well replace it"


def test_deleting_a_page_asks_and_takes_only_that_one(aircraft, monkeypatch):
    _app, page, folder = aircraft
    before = load_profile(folder / "sr22.toml").screens
    monkeypatch.setattr("tkinter.messagebox.askokcancel", lambda *a, **k: True)
    page.choose("sr22")
    page.open_page(before[0].name)
    page.page_editor.ask_delete()
    assert load_profile(folder / "sr22.toml").screens == before[1:]


def test_leaving_a_changed_page_asks_and_an_unchanged_one_does_not(aircraft, monkeypatch):
    _app, page, _folder = aircraft
    asks = []
    monkeypatch.setattr("tkinter.messagebox.askokcancel",
                        lambda *a, **k: asks.append(1) and False)
    page.choose("sr22")
    page.open_page(page.screens()[0].name)
    page.page_editor.cancel()
    assert asks == [] and page._view is page.overview
    page.open_page(None)
    page.page_editor.cancel()
    assert asks == [], "a new page with nothing in it"
    page.open_page(page.screens()[0].name)
    page.page_editor.toggle(next(iter(page.page_editor.screen().match)))
    page.page_editor.cancel()
    assert asks == [1] and page._view is page.page_editor


def test_a_label_the_vocabulary_lacks_is_added_when_its_page_is_saved(aircraft, tmp_path):
    from glasslinkxp.config import load_config
    from glasslinkxp.ocr import parse_labels

    app, page, _folder = aircraft
    page.choose("sr22")
    page.open_page(None)
    _fill(page.page_editor, "mine", {1: "INSET", 2: "ZZ TOP"}, (1, 2))
    page.page_editor.save()
    labels = Path(load_config(app.config_path).ocr.labels_file).read_text(encoding="utf-8")
    assert "ZZ TOP" in parse_labels(labels) and parse_labels(labels).count("INSET") == 1


# -- reading the display --------------------------------------------------------------


def test_a_new_page_starts_from_what_is_on_the_display(aircraft, monkeypatch, tmp_path, capsys):
    """Through the real command: its argv from the page, its output to it."""
    import cv2

    from glasslinkxp import synth
    from glasslinkxp.gui import logparse
    from glasslinkxp.main import main

    app, page, _folder = aircraft
    started = asked(app, monkeypatch)
    frame = tmp_path / "frame.png"
    cv2.imwrite(str(frame), synth.render_menu("pfd_menu"))
    app.image_source.set(str(frame))
    page.choose("sr22")
    page.open_page(None)
    editor = page.page_editor
    assert "Reading the PFD" in editor.note.cget("text")
    assert str(editor.fields[1].cget("state")) == "disabled"
    (argv,) = started
    assert argv[argv.index("--display") + 1] == "pfd"

    assert main(argv) == 0
    lines = capsys.readouterr().out.splitlines()
    for line in lines:
        app._task_event(Line(line))
    app._task_event(Finished(0))
    read = logparse.parse_page(lines)
    assert editor.screen().labels == read.labels
    assert set(editor.screen().match) == set(read.match)
    assert str(editor.fields[1].cget("state")) == "normal"


def test_choosing_the_other_display_reads_it_unless_something_was_typed(aircraft, monkeypatch):
    """A new page opened on the PFD and switched to the MFD kept the PFD's
    keys, and would have been saved as an MFD page made of them."""
    from glasslinkxp.gui.logparse import PageReading

    app, page, _folder = aircraft
    monkeypatch.setattr(app, "displays_live", lambda: True)
    asked_for = []
    monkeypatch.setattr(app, "run_task", lambda _spec, values, _done: asked_for.append(
        values["display"]))
    page.choose("sr22")
    page.open_page(None)
    editor = page.page_editor
    stale = editor._reading
    editor.display.choose("mfd")
    assert asked_for == ["pfd", "mfd"]

    editor._read_done(stale, PageReading(
        labels={2: "INSET", 4: "PFD"}, match=frozenset({2}), shaky={}))
    assert editor.screen().labels == {}
    assert str(editor.fields[1].cget("state")) == "disabled"

    editor._read_done(editor._reading, PageReading(
        labels={1: "ENGINE", 3: "MAP"}, match=frozenset({3}), shaky={}))
    assert editor.screen().labels == {1: "ENGINE", 3: "MAP"}
    editor.fields[5].put("TOPO")
    editor.display.choose("pfd")
    assert asked_for == ["pfd", "mfd"]
    assert editor.screen().labels[5] == "TOPO"


def test_a_key_read_unsurely_is_amber_until_it_is_looked_at(aircraft):
    from glasslinkxp.gui import theme
    from glasslinkxp.gui.logparse import PageReading

    _app, page, _folder = aircraft
    page.choose("sr22")
    page.open_page(None)
    editor = page.page_editor
    editor._read_done(editor._reading, PageReading(
        {1: "A", 2: "B", 3: "S"}, frozenset({1, 2}), {3: 15}))
    assert editor.fields[3].cget("highlightbackground") == theme.WARN
    assert "amber" in editor.note.cget("text")
    editor.fields[3].put("5")
    editor._typed(3)
    assert editor.fields[3].cget("highlightbackground") != theme.WARN
    assert editor.note.cget("text") == editor.HINT


def test_a_reading_that_comes_after_the_editor_was_left_changes_nothing(aircraft, monkeypatch):
    from glasslinkxp.gui.logparse import PageReading

    app, page, _folder = aircraft
    asked(app, monkeypatch)
    page.choose("sr22")
    page.open_page(None)
    editor = page.page_editor
    editor.read()
    ticket = editor._reading
    editor.cancel()
    page.open_page(page.screens()[0].name)
    shown = editor.screen()
    editor._read_done(ticket, PageReading({1: "Z"}, frozenset(), {}))
    assert editor.screen() == shown


def test_a_display_that_cannot_be_read_leaves_the_keys_to_be_typed(aircraft, monkeypatch):
    app, page, _folder = aircraft
    asked(app, monkeypatch)
    page.choose("sr22")
    page.open_page(None)
    editor = page.page_editor
    assert not editor.read_button.winfo_manager(), "X-Plane is not there to read"
    editor.read()
    app._task_event(Line("12:00:00 ERROR   glasslinkxp: no visible window"))
    app._task_event(Finished(2))
    assert str(editor.fields[1].cget("state")) == "normal"
    assert said(app) == "no visible window"
    assert commands.SCREEN_TEMPLATE.busy not in said(app)
