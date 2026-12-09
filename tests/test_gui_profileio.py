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
from glasslinkxp.profiles import AircraftIdentity, ProfileError, load_profile, select

EXAMPLE = Path(__file__).resolve().parents[1] / "src" / "profiles" / "example.toml"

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
    result = profileio.check_text(EXAMPLE.read_text(encoding="utf-8"), EXAMPLE, ["pfd", "mfd"])
    assert result.ok and result.error == "" and result.warnings == ()
    assert result.profile.key == "example" and result.profile.enabled is False


def test_a_profile_the_daemon_would_skip_says_why():
    result = profileio.check_text('[aircraft]\nname = "x"\n', Path("x.toml"))
    assert not result.ok
    assert "no icao and no acf" in result.error


def test_text_that_is_not_toml_says_so_rather_than_raising():
    result = profileio.check_text("[aircraft\n", Path("x.toml"))
    assert not result.ok and result.error.startswith("x.toml:")


def test_what_the_daemon_would_ignore_is_handed_back():
    """parse_profile logs these and carries on; Validate has to say them."""
    result = profileio.check_text(
        '[aircraft]\nicao = ["SR22"]\nicoa = ["typo"]\n[radio]\n', Path("sr22.toml"))
    assert result.ok
    assert any("[radio]" in w for w in result.warnings)
    assert any("icoa" in w for w in result.warnings)


def test_boxes_on_a_display_that_is_not_configured_are_refused():
    text = '[aircraft]\nicao = ["SR22"]\n[radios.copilot]\ncom = {x=0,y=0,w=0.1,h=0.1}\n'
    assert not profileio.check_text(text, Path("sr22.toml"), ["pfd", "mfd"]).ok
    assert profileio.check_text(text, Path("sr22.toml"), None).ok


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
    assert profile.include_default_screens is False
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
])
def test_a_suggested_name_is_tidy_and_free(icao, acf, existing, expected):
    assert profileio.suggest_key(icao, acf, existing) == expected


# -- switching one on and off ---------------------------------------------------------


def test_switching_on_changes_one_line_and_keeps_every_comment():
    before = EXAMPLE.read_text(encoding="utf-8")
    after = profileio.set_enabled(before, True)
    assert _changed_lines(before, after) == [("enabled = false", "enabled = true")]
    assert len(after.splitlines()) == len(before.splitlines())
    assert load_profile_text(after).enabled is True
    assert profileio.set_enabled(after, False) == before


def test_a_file_with_no_aircraft_table_cannot_be_switched():
    with pytest.raises(ProfileError):
        profileio.set_enabled("[[screen]]\nname = 'x'\n", True)


def load_profile_text(text, displays=("pfd", "mfd")):
    result = profileio.check_text(text, Path("p.toml"), list(displays))
    assert result.ok, result.error
    return result.profile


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
    assert profileio.radios_of(path.read_text(encoding="utf-8")) == SR22_BOXES


def test_moving_one_box_leaves_the_other_and_its_note_alone():
    base = profileio.set_radios(EXAMPLE.read_text(encoding="utf-8"), SR22_BOXES)
    noted = base.replace("[radios.mfd]\n", "[radios.mfd]\n# measured on the 1280x960 pop-out\n")
    moved = (RadioRegion("pfd", "com", 0.75, 0.012, 0.11, 0.088), SR22_BOXES[1])
    after = profileio.set_radios(noted, moved)
    assert "# measured on the 1280x960 pop-out\nnav = " in after
    assert len(_changed_lines(noted, after)) == 1
    assert load_profile_text(after).radios == moved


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
    assert profileio.radios_of(cleared) == ()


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
    with pytest.raises(ProfileError):
        profileio.radios_of("[radios.pfd]\ncom = 3\n")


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


def test_config_toml_boxes_are_written_where_the_daemon_reads_them(tmp_path):
    document = configio.default_document()
    configio.set_radios(document, SR22_BOXES)
    path = tmp_path / "config.toml"
    configio.save(path, document)
    assert load_config(path).radios == SR22_BOXES
    assert configio.radios_in(configio.read_document(path)) == SR22_BOXES


def test_no_boxes_in_config_toml_removes_the_table():
    document = configio.default_document()
    configio.set_radios(document, SR22_BOXES)
    configio.set_radios(document, [])
    assert "radios" not in document
    assert configio.radios_in(document) == ()


def test_a_broken_radios_table_in_config_toml_is_a_config_error():
    with pytest.raises(ConfigError):
        configio.radios_in({"radios": {"pfd": {"com": {"x": 1}}}})
