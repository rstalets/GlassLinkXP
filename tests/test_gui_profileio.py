"""The window's side of aircraft profiles: finding, making, checking, editing.

No Tk. What matters most here is that a profile -- a file somebody writes by
hand and fills with notes -- comes back from the window with every byte the
window was not asked to change exactly where it was, and that what the window
writes is what the daemon reads: every written file is read back through the
daemon's own ``profiles.load_profile``, and the radio boxes through
``dump-radios --profile``.
"""

import tomllib
from pathlib import Path

import pytest

from glasslinkxp import synth
from glasslinkxp.config import ConfigError, RadioRegion, load_config, profiles_directory
from glasslinkxp.gui import configio, profileio
from glasslinkxp.profiles import (
    AircraftIdentity,
    ProfileError,
    load_default,
    load_profile,
    select,
)
from glasslinkxp.screens import MATCH_CELLS, Screen

SHIPPED = Path(__file__).resolve().parents[1] / "src" / "profiles"
EXAMPLE, DEFAULT, SR22 = (SHIPPED / f"{name}.toml" for name in ("example", "default", "sr22"))

SR22_BOXES = (
    RadioRegion("pfd", "com", 0.77, 0.012, 0.11, 0.088),
    RadioRegion("mfd", "nav", 0.06, 0.012, 0.11, 0.088),
)


def _changed_lines(before: str, after: str) -> list[tuple[str, str]]:
    """Lines that differ, pairwise -- for files of equal length."""
    return [(a, b) for a, b in zip(before.splitlines(), after.splitlines()) if a != b]


# -- where the folder is --------------------------------------------------------


@pytest.mark.parametrize("written", ["profiles", "aircraft/mine", None])
def test_the_folder_is_where_the_daemon_looks(tmp_path, written):
    config = tmp_path / "config.toml"
    config.write_text("" if written is None else f'[app]\nprofiles_dir = "{written}"\n',
                      encoding="utf-8")
    document = configio.read_document(config)
    assert profileio.folder(document, config) == profiles_directory(load_config(config))


def test_with_no_config_file_the_folder_is_the_daemons_default():
    from glasslinkxp.config import default_config

    assert profileio.folder(configio.default_document(), None) == \
        profiles_directory(default_config())


# -- checking -------------------------------------------------------------------------


def test_the_shipped_example_checks_as_the_daemon_reads_it():
    profile = load_profile_text(EXAMPLE.read_text(encoding="utf-8"))
    assert profile.enabled is False


def test_a_profile_the_daemon_would_skip_says_why():
    with pytest.raises(ProfileError, match="no icao and no acf"):
        profileio.check_text('[aircraft]\nname = "x"\n', Path("x.toml"))


def test_text_that_is_not_toml_says_so():
    with pytest.raises(ProfileError, match="^x.toml:"):
        profileio.check_text("[aircraft\n", Path("x.toml"))


def test_the_default_profile_is_checked_as_the_default_profile():
    text = DEFAULT.read_text(encoding="utf-8")
    assert profileio.check_text(text, DEFAULT).screens == load_default(DEFAULT.parent).screens
    with pytest.raises(ProfileError):
        profileio.check_text(text, Path("sr22.toml"))


def test_boxes_on_a_display_that_is_not_configured_are_refused():
    text = '[aircraft]\nicao = ["SR22"]\n[radios.copilot]\ncom = {x=0,y=0,w=0.1,h=0.1}\n'
    with pytest.raises(ProfileError):
        profileio.check_text(text, Path("sr22.toml"), ["pfd", "mfd"])
    assert profileio.check_text(text, Path("sr22.toml"), None)


# -- making one -------------------------------------------------------------------------


@pytest.mark.parametrize("icao, acf", [
    ("SR22", "Cirrus SR22.acf"),
    ("E55P", ""),
    ("", "Phenom300.acf"),
    ("C172", 'Cessna "172" (G1000) \\ test.acf'),   # quotes and a backslash
])
def test_a_new_profile_loads_and_selects_the_aircraft_it_was_made_for(tmp_path, icao, acf):
    key = profileio.suggest_key(icao, acf)
    path = profileio.path_for(tmp_path, key)
    path.write_text(profileio.new_profile_text(icao, acf), encoding="utf-8")
    profile = load_profile(path, ["pfd", "mfd"])
    assert profile.enabled and profile.screens == () and profile.radios is None
    identity = AircraftIdentity(icao=icao, acf=acf)
    assert select([profile], identity).profile is profile


def test_a_profile_naming_no_aircraft_is_not_made():
    with pytest.raises(ProfileError):
        profileio.new_profile_text("  ", "")


@pytest.mark.parametrize("icao, acf, existing, expected", [
    ("SR22", "Cirrus SR22 (G1000).acf", [], "cirrus-sr22-g1000"),
    ("E55P", "", [], "e55p"),
    ("SR22", "Cirrus SR22.acf", ["cirrus-sr22", "Cirrus-SR22-2"], "cirrus-sr22-3"),
    ("", "!!!.acf", [], "aircraft"),
    ("", "Default.acf", [], "default-2"),      # default.toml is not an aircraft's
])
def test_a_suggested_name_is_tidy_and_free(icao, acf, existing, expected):
    assert profileio.suggest_key(icao, acf, existing) == expected


# -- the [aircraft] table ---------------------------------------------------------


def test_switching_on_changes_one_line_and_keeps_every_comment():
    before = EXAMPLE.read_text(encoding="utf-8")
    after = profileio.set_aircraft(before, enabled=True)
    assert _changed_lines(before, after) == [("enabled = false", "enabled = true")]
    assert len(after.splitlines()) == len(before.splitlines())
    assert load_profile_text(after).enabled is True
    assert profileio.set_aircraft(after, enabled=False) == before


def test_a_file_with_no_aircraft_table_cannot_be_switched():
    with pytest.raises(ProfileError):
        profileio.set_aircraft("[[screen]]\nname = 'x'\n", enabled=True)


def test_naming_the_aircraft_again_changes_only_those_lines():
    before = EXAMPLE.read_text(encoding="utf-8")
    after = profileio.set_aircraft(before, name='Bob\'s "SR22"', icao=["SR22", "S22T"], acf=[])
    profile = load_profile_text(after)
    assert (profile.name, profile.icao, profile.acf) == ('Bob\'s "SR22"', ("SR22", "S22T"), ())
    assert len(_changed_lines(before, after)) == 3
    assert profileio.set_aircraft(after, name=profile.name) == after, "no change, same text"


def test_an_applies_to_box_is_a_list_with_commas():
    assert profileio.names(" SR22.acf, Cirrus ,, ") == ["SR22.acf", "Cirrus"]
    assert profileio.names("  ") == []


def load_profile_text(text, displays=("pfd", "mfd")):
    return profileio.check_text(text, Path("p.toml"), list(displays))


# -- the [radios] table -------------------------------------------------------------------


def test_boxes_are_added_without_touching_a_byte_above_them():
    before = EXAMPLE.read_text(encoding="utf-8")
    after = profileio.set_radios(before, SR22_BOXES)
    assert after.startswith(before.rstrip("\n") + "\n"), "everything before is kept as it was"
    assert load_profile_text(after).radios == SR22_BOXES


def test_boxes_round_trip_through_the_daemons_reader(tmp_path):
    path = tmp_path / "sr22.toml"
    path.write_text(profileio.set_radios(profileio.new_profile_text("SR22", ""), SR22_BOXES),
                    encoding="utf-8")
    assert load_profile(path, ["pfd", "mfd"]).radios == SR22_BOXES


def test_moving_one_box_leaves_the_other_and_its_note_alone():
    base = profileio.set_radios(EXAMPLE.read_text(encoding="utf-8"), SR22_BOXES)
    noted = base.replace("[radios.mfd]\n", "[radios.mfd]\n# measured on the 1280x960 pop-out\n")
    moved = (RadioRegion("pfd", "com", 0.75, 0.012, 0.11, 0.088), SR22_BOXES[1])
    after = profileio.set_radios(noted, moved)
    assert "# measured on the 1280x960 pop-out\nnav = " in after
    assert len(_changed_lines(noted, after)) == 1
    assert load_profile_text(after).radios == moved


def _without_boxes(text):
    """Every line that is neither a NAV/COM box nor its table's header."""
    return [line for line in text.splitlines()
            if line and not line.startswith(("[radios", "com = ", "nav = "))]


@pytest.mark.parametrize("keep", [None, (), ("com",), ("nav",), ("com", "nav", "new")],
                         ids=["same as default", "none", "com", "nav", "one more"])
def test_changing_the_boxes_keeps_every_note_after_them(keep):
    """The shipped SR22's boxes are followed by what its pages are about."""
    before = SR22.read_text(encoding="utf-8")
    boxes = load_profile_text(before).radios
    assert boxes and before.index("[radios.mfd]") < before.index("# -- MFD")
    new = (RadioRegion("mfd", "com", 0.3, 0.1, 0.1, 0.1),) if keep and "new" in keep else ()
    wanted = None if keep is None else (*(b for b in boxes if b.box in keep), *new)
    after = profileio.set_radios(before, wanted)
    assert _without_boxes(after) == _without_boxes(before)
    got = load_profile_text(after).radios
    assert got is None if wanted is None else set(got) == set(wanted)
    assert load_profile_text(after).screens == load_profile_text(before).screens


def test_the_note_beside_a_box_stays_when_the_box_moves():
    text = '[aircraft]\nicao = ["X"]\n[radios.pfd]\ncom = { x=0, y=0, w=0.1, h=0.1 }  # mine\n'
    after = profileio.set_radios(text, [RadioRegion("pfd", "com", 0.5, 0.0, 0.1, 0.1)])
    assert "# mine" in after and len(_changed_lines(text, after)) == 1


def test_unchanged_boxes_give_back_the_same_text():
    once = profileio.set_radios(EXAMPLE.read_text(encoding="utf-8"), SR22_BOXES)
    assert profileio.set_radios(once, SR22_BOXES) == once


def test_clearing_every_box_leaves_an_empty_table_which_means_none():
    """Empty and absent mean different things in a profile: none in this
    aircraft, against config.toml's apply."""
    with_boxes = profileio.set_radios(EXAMPLE.read_text(encoding="utf-8"), SR22_BOXES)
    cleared = profileio.set_radios(with_boxes, [])
    assert tomllib.loads(cleared)["radios"] == {}
    assert load_profile_text(cleared).radios == ()


def test_removing_the_table_hands_the_aircraft_back_to_config_toml():
    before = EXAMPLE.read_text(encoding="utf-8")
    with_boxes = profileio.set_radios(before, SR22_BOXES)
    removed = profileio.set_radios(with_boxes, None)
    assert "radios" not in tomllib.loads(removed)
    assert load_profile_text(removed).radios is None
    assert removed == before, "and the file is back to exactly what it was"
    # Repeatedly: tomlkit keeps the blank line before a table it removes.
    again = profileio.set_radios(profileio.set_radios(removed, SR22_BOXES), None)
    assert again == before


@pytest.mark.parametrize("shape", [
    "[radios]\npfd = { com = { x = 0.1, y = 0.1, w = 0.1, h = 0.1 } }\n",
    "[radios.pfd.com]\nx = 0.1\ny = 0.1\nw = 0.1\nh = 0.1\n",
    "radios.pfd.com = { x = 0.1, y = 0.1, w = 0.1, h = 0.1 }\n[aircraft]\nicao = ['X']\n",
    "[radios]\n[radios.pfd]\n# a note\ncom.x = 0.1\ncom.y = 0.1\ncom.w = 0.1\ncom.h = 0.1\n",
    '[radios."pfd"]\ncom = { x = 0.1, y = 0.1, w = 0.1, h = 0.1 }\n# about what follows\n',
])
def test_any_legal_way_of_writing_the_table_is_edited_correctly(shape):
    text = shape if "[aircraft]" in shape else '[aircraft]\nicao = ["X"]\n' + shape
    after = profileio.set_radios(text, SR22_BOXES)
    assert load_profile_text(after).radios == SR22_BOXES
    cleared = profileio.set_radios(after, None)
    assert load_profile_text(cleared).radios is None


def test_a_rectangle_is_written_to_a_millionth_of_the_window():
    """Never enough to move a box a pixel, and still readable."""
    region = RadioRegion("pfd", "com", 0.123456789, 0.5, 0.1, 0.0123456789)
    after = profileio.set_radios('[aircraft]\nicao = ["X"]\n', [region])
    (written,) = load_profile_text(after).radios
    assert written.x == 0.123457 and written.h == 0.012346


def test_a_broken_file_is_a_profile_error_not_a_crash():
    with pytest.raises(ProfileError):
        profileio.set_radios("[aircraft\n", SR22_BOXES)


def test_dump_radios_measures_the_boxes_the_window_wrote_into_a_profile(tmp_path, capsys):
    """The whole loop the NAV/COM tab relies on, through the real command."""
    import cv2

    from glasslinkxp.gui import logparse
    from glasslinkxp.main import main

    folder = tmp_path / "profiles"
    folder.mkdir()
    boxes = [RadioRegion("pfd", box, *synth.RADIO_REGIONS[box]) for box in ("com", "nav")]
    text = profileio.set_radios(profileio.new_profile_text("SR22", ""), boxes)
    (folder / "sr22.toml").write_text(text, encoding="utf-8")
    config = tmp_path / "config.toml"
    config.write_text('[app]\nprofiles_dir = "profiles"\n', encoding="utf-8")
    frame = tmp_path / "radios.png"
    cv2.imwrite(str(frame), synth.render_menu("radios", radios={"com": 1, "nav": 2}))
    assert main(["-c", str(config), "dump-radios", "--image", str(frame),
                 "--out", str(tmp_path / "out"), "--profile", "sr22"]) == 0
    dumps = logparse.parse_radio_dump(capsys.readouterr().out.splitlines())
    assert {d.box: d.verdict for d in dumps} == {"com": 1, "nav": 2}


# -- config.toml's [radios] ----------------------------------------------------------------


def test_a_broken_radios_table_in_config_toml_is_a_config_error():
    with pytest.raises(ConfigError):
        configio.radios_in({"radios": {"pfd": {"com": {"x": 1}}}})


# -- softkey pages ---------------------------------------------------------------------------


def _screens(text, path=SR22):
    return profileio.check_text(text, path).screens


PAGE = Screen("mfd-map", "mfd", {3: "MAP", 12: "BACK"},
              {3: "MAP", 5: 'SAY "A"', 7: "A\\B", 12: "BACK"})


@pytest.mark.parametrize("path", [EXAMPLE, DEFAULT, SR22], ids=lambda p: p.stem)
def test_a_page_is_added_without_touching_a_byte_of_the_rest(path):
    before = path.read_text(encoding="utf-8")
    after = profileio.put_page(before, PAGE)
    assert _screens(after, path) == (*_screens(before, path), PAGE)
    # What was there is all still there, in order, around one new block.
    kept, added = before.splitlines(), after.splitlines()
    start = added.index(f'name = "{PAGE.name}"') - 1
    assert added[start] == "[[screen]]" and added[start - 1] == ""
    without = added[:start - 1] + added[start + 5:]
    assert [line for line in without if line] == [line for line in kept if line]


def test_pages_are_kept_together_when_a_table_follows_them():
    text = ('[aircraft]\nicao = ["X"]\n\n[[screen]]\nname = "a"\ndisplay = "pfd"\n'
            'match = {1 = "A"}\n\n[radios.pfd]\ncom = {x=0,y=0,w=0.1,h=0.1}\n')
    after = profileio.put_page(text, PAGE)
    assert after.index("mfd-map") < after.index("[radios.pfd]")
    assert load_profile_text(after).radios is not None


def test_the_first_page_of_a_new_file_goes_in():
    for text, path in ((profileio.new_default_text(), DEFAULT),
                       (profileio.new_profile_text("SR22", ""), SR22)):
        after = profileio.put_page(text, PAGE)
        assert after.startswith(text.rstrip("\n"))
        assert _screens(after, path) == (PAGE,)


@pytest.mark.parametrize("path", [EXAMPLE, DEFAULT, SR22], ids=lambda p: p.stem)
def test_an_edited_page_changes_only_its_own_lines(path):
    before = path.read_text(encoding="utf-8")
    pages = _screens(before, path)
    for index, page in enumerate(pages):
        changed = Screen(page.name, page.display, page.match, {**page.labels, 12: "NEW"})
        after = profileio.put_page(before, changed, page.name)
        assert _screens(after, path) == (*pages[:index], changed, *pages[index + 1:])
        (line,) = [new for _old, new in _changed_lines(before, after)]
        assert line.startswith("labels = ")
        assert profileio.put_page(before, page, page.name) == before, "no change, same text"


def test_a_page_can_be_renamed_and_moved_to_the_other_display():
    before = SR22.read_text(encoding="utf-8")
    page = _screens(before)[0]
    moved = Screen("new-name", "pfd", page.match, page.labels)
    after = profileio.put_page(before, moved, page.name)
    assert _screens(after)[0] == moved
    assert len(_changed_lines(before, after)) == 2


def test_notes_and_unknown_keys_inside_an_edited_page_stay():
    text = ('[aircraft]\nicao = ["X"]\n[[screen]]\n# the top level\nname = "a"\n'
            'display = "pfd"\nmatch = { 1 = "A" }  # 96%\nmine = 3\nlabels = { 1 = "A" }\n')
    after = profileio.put_page(text, Screen("a", "pfd", {2: "B"}, {2: "B"}), "a")
    assert "# the top level\n" in after and "# 96%" in after and "mine = 3\n" in after
    assert _screens(after)[0].match == {2: "B"}


@pytest.mark.parametrize("path", [EXAMPLE, DEFAULT, SR22], ids=lambda p: p.stem)
def test_a_deleted_page_goes_with_its_own_note_and_nothing_else(path):
    before = path.read_text(encoding="utf-8")
    pages = _screens(before, path)
    for page in pages:
        after = profileio.remove_page(before, page.name)
        assert _screens(after, path) == tuple(p for p in pages if p is not page)
        lines = before.splitlines()
        start = lines.index(f'name = "{page.name}"') - 1
        note = start
        while lines[note - 1].startswith("#"):
            note -= 1
        kept = after.splitlines()
        assert kept[:note - 1] == lines[:note - 1]
        assert not set(lines[note:start]) & set(kept) - {"#"}, "its own note went with it"


def test_a_page_written_as_tables_is_edited_too():
    text = ('[aircraft]\nicao = ["X"]\n[[screen]]\nname = "a"\ndisplay = "pfd"\n'
            '[screen.match]\n1 = "A"\n[screen.labels]\n1 = "A"\n[radios.pfd]\n')
    changed = Screen("a", "pfd", {1: "B"}, {1: "B", 2: "C"})
    after = profileio.put_page(text, changed, "a")
    assert _screens(after) == (changed,)
    assert _screens(profileio.remove_page(after, "a")) == ()


def test_pages_laid_out_in_a_way_that_cannot_be_edited_say_so():
    text = ('screen = [{ name = "a", display = "pfd", match = { 1 = "A" } }]\n'
            '[aircraft]\nicao = ["X"]\n')
    for change in (lambda: profileio.put_page(text, PAGE),
                   lambda: profileio.remove_page(text, "a")):
        with pytest.raises(ProfileError, match="cannot edit"):
            change()


def test_a_page_that_has_gone_from_the_file_is_not_written_elsewhere():
    with pytest.raises(ProfileError, match="no longer in the file"):
        profileio.put_page(SR22.read_text(encoding="utf-8"), PAGE, "no-such-page")


# -- judging a page ----------------------------------------------------------------------------


def test_what_stops_a_page_being_saved():
    other = Screen("other", "mfd", {3: "MAP", 12: "BACK"}, {})
    labels = {n: f"K{n}" for n in range(1, 13)}

    def problem(name="p", match=(1, 2), others=(), **kwargs):
        return profileio.page_problem(
            Screen(name, "mfd", {n: labels[n] for n in match}, labels), others, **kwargs)

    assert problem() == ""
    assert "name" in problem(name="")
    assert "already" in problem(name="other", others=[other])
    assert "identify" in problem(match=())
    assert str(MATCH_CELLS) in problem(match=range(1, MATCH_CELLS + 2))
    assert problem(match=range(1, MATCH_CELLS + 1)) == ""
    assert "same keys" in profileio.page_problem(PAGE, [other])
    assert profileio.page_problem(PAGE, [Screen("o", "pfd", other.match, {})]) == ""
    assert "at least one key" in profileio.page_problem(Screen("p", "mfd"))


def test_the_longest_label_allowed_is_the_longest_the_dataref_holds():
    """Against the encoder itself: a label that passes arrives whole."""
    from glasslinkxp.publish import encode_field

    for width in (8, 16):
        for size in range(1, 20):
            label = "X" * size
            page = Screen("p", "mfd", {1: label}, {1: label})
            whole = encode_field(label, width).rstrip(b"\0").decode() == label
            assert (profileio.page_problem(page, field_width=width) == "") == whole


def test_a_page_that_could_be_taken_for_another_says_which():
    pages = load_default(DEFAULT.parent).screens
    for page in pages:
        assert profileio.lookalikes(page, pages) == [], "the shipped ones are told apart"
    keypad = next(p for p in pages if p.labels.get(10) == "BKSP")
    vague = Screen("new", keypad.display, {11: keypad.labels[11]}, {11: keypad.labels[11]})
    assert keypad.name in profileio.lookalikes(vague, pages)


def test_a_deleted_profile_is_renamed_and_never_over_an_earlier_one(tmp_path):
    for number in range(3):
        path = tmp_path / "sr22.toml"
        path.write_text(str(number), encoding="utf-8")
        profileio.put_away(path)
        assert not path.exists()
    kept = sorted(tmp_path.iterdir())
    assert sorted(p.read_text(encoding="utf-8") for p in kept) == ["0", "1", "2"]
    assert not list(tmp_path.glob("*.toml")), "none of them is loaded as a profile"
    assert not list(tmp_path.glob("*.bak")), "nor where a save keeps the previous version"


# -- window names --------------------------------------------------------------


PHENOM_ONLY = '[aircraft]\nicao = ["E55P"]\n'


@pytest.mark.parametrize("path", [EXAMPLE, SR22, SHIPPED / "c172.toml"], ids=lambda p: p.stem)
def test_a_window_name_changes_only_its_own_lines(path):
    text = path.read_text(encoding="utf-8")
    held = load_profile_text(text)
    named = profileio.set_window(text, "pfd", 'Bob\'s "PFD"')
    both = profileio.set_window(named, "mfd", "b")
    assert load_profile_text(both).windows == {"pfd": 'Bob\'s "PFD"', "mfd": "b"}
    assert load_profile_text(both).radios == held.radios
    assert set(text.splitlines()) <= set(both.splitlines()), "every line and note is still there"
    again = profileio.set_window(both, "pfd", "c")
    assert load_profile_text(again).windows == {"pfd": "c", "mfd": "b"}
    one = profileio.set_window(again, "pfd", None)
    assert load_profile_text(one).windows == {"mfd": "b"}
    assert profileio.set_window(one, "mfd", None) == text, "and gone without a trace"


def test_the_note_beside_a_window_name_stays():
    text = PHENOM_ONLY + "\n[windows]\n# seen on 27 December\npfd = 'old'  # PFD\n"
    changed = profileio.set_window(text, "pfd", "new")
    assert changed == text.replace("'old'", '"new"')
    assert "# seen on 27 December" in profileio.set_window(changed, "pfd", None)


@pytest.mark.parametrize("shape", [
    'windows = { pfd = "a" }\n' + PHENOM_ONLY,
    'windows.pfd = "a"\n' + PHENOM_ONLY,
    PHENOM_ONLY + '[windows]\n"pfd" = "a"\nmfd = "b"\n',
    "windows = 3\n" + PHENOM_ONLY,
])
@pytest.mark.parametrize("title", ["b", None])
def test_window_names_laid_out_unusually_are_refused_not_mangled(shape, title):
    with pytest.raises(ProfileError):
        profileio.set_window(shape, "pfd", title)
