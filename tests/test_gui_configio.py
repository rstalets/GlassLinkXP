"""Reading and writing config.toml on the GUI's behalf.

The writer is only trustworthy if what it writes loads back as what it was
given, so that is what most of this checks -- through the daemon's own
``load_config``, not through a second reader written to agree with it.
"""

import pytest

from glasslinkxp.config import (
    RadioRegion,
    AppConfig,
    ColorConfig,
    ConfigError,
    DisplayConfig,
    OcrConfig,
    PublishConfig,
    StripGeometry,
    WindowManagementConfig,
    default_config,
    load_config,
)
from glasslinkxp.gui import configio, schema


def test_the_defaults_round_trip_through_the_writer(tmp_path):
    path = tmp_path / "config.toml"
    configio.save(path, configio.default_document(), backup=False)
    assert load_config(path) == default_config()


def test_a_thoroughly_non_default_config_round_trips(tmp_path):
    """Every field moved off its default, so nothing is passing by accident."""
    config = AppConfig(
        loop_hz=7.5,
        change_gating=False,
        change_tolerance=11,
        profiles_dir="my profiles",
        displays=(
            DisplayConfig(
                key="pfd", window_title='the "left" one', enabled=False,
                dataref_prefix="my/prefix",
                geometry=StripGeometry(x=0.1, y=0.8, w=0.7, h=0.09, cells=6,
                                       cell_pad_x=0.2, cell_pad_y=0.3),
            ),
        ),
        window_management=WindowManagementConfig(enabled=False, size=(1600, 1200)),
        ocr=OcrConfig(
            lang="deu", tessdata_path="/opt/tess data",
            psm=10, whitelist="ABC/-\\", upscale=6.5,
            sharpen_ladder=((0.0, 0.0), (0.9, 1.7)), threshold="adaptive",
            accept_confidence=55.0, screen_confidence=44.0,
            screen_match_confidence=91.0,
            fuzzy_cutoff=0.5, blank_ink_ratio=0.02, blank_contrast=21,
        ),
        color=ColorConfig(enabled=False, ring_fraction=0.22, value_max=70,
                          saturation_max=80, red_hue_max=9, red_hue_wrap_min=170,
                          yellow_hue_min=20, yellow_hue_max=38,
                          radio_hue_min=82, radio_hue_max=97, radio_saturation_min=120,
                          radio_value_min=90, radio_min_fraction=0.03, radio_ratio=4.5),
        radios=(
            RadioRegion("pfd", "com", 0.75, 0.01, 0.125, 0.0875),
            RadioRegion("pfd", "nav", 0.05, 0.01, 0.125, 0.0875),
        ),
        publish=PublishConfig(target="webapi", base_url="http://example:1/",
                              api_version="v2", field_width=32, timeout=2.5,
                              retry_interval=9.0),
    )
    path = tmp_path / "config.toml"
    configio.save(path, configio.document_from_config(config), backup=False)
    assert load_config(path) == config


def test_the_packages_own_files_are_not_written_into_the_config(tmp_path):
    """They are absolute paths into this checkout. Writing them out of the
    form -- which is what the first Save did -- pins the config to one
    install, so moving or reinstalling the project stops the daemon starting.
    config.example.toml leaves them out for the same reason."""
    document = configio.default_document()
    for key in ("screens_file", "labels_file"):
        assert key not in document["ocr"]

    path = tmp_path / "config.toml"
    configio.save(path, document, backup=False)
    text = path.read_text(encoding="utf-8")
    assert "screens_file" not in text
    assert "labels_file" not in text

    # and the daemon still finds them, because absent means "the package's"
    loaded = load_config(path)
    assert loaded.ocr.screens_file == OcrConfig().screens_file
    assert loaded.ocr.labels_file == OcrConfig().labels_file


def test_a_file_the_user_chose_is_kept(tmp_path):
    """Only the default is left out. A path somebody typed is theirs."""
    mine = tmp_path / "my_screens.toml"
    document = configio.default_document()
    document["ocr"]["screens_file"] = str(mine)
    path = tmp_path / "config.toml"
    configio.save(path, document, backup=False)
    assert str(mine) in path.read_text(encoding="utf-8")


def test_an_empty_box_is_a_way_back_to_the_packages_own_file():
    """The form says "unset" with None, and these have to be able to say it."""
    for key in ("screens_file", "labels_file"):
        setting = schema.setting("ocr", key)
        assert setting.optional, f"{key} cannot be cleared"
        assert configio.parse_field(setting, "") is None


def test_a_package_default_that_is_not_optional_is_refused():
    with pytest.raises(ValueError):
        schema.Setting("screens_file", "path", "Pages file", package_default=True)


def test_an_unset_optional_setting_is_left_out(tmp_path):
    """TOML has no null; an absent key is the unset state, and is what the
    daemon reads back as None."""
    path = tmp_path / "config.toml"
    configio.save(path, configio.default_document(), backup=False)
    assert "tessdata_path" not in path.read_text(encoding="utf-8")
    assert load_config(path).ocr.tessdata_path is None


def test_dropping_unset_keys_does_not_disturb_the_document():
    """The form still needs somewhere to put an empty box."""
    document = configio.default_document()
    configio.strip_unset(document)
    assert document["ocr"]["tessdata_path"] is None


def test_the_written_file_points_at_the_reference(tmp_path):
    path = tmp_path / "config.toml"
    configio.save(path, configio.default_document(), backup=False)
    assert "docs/CONFIGURATION.md" in path.read_text(encoding="utf-8")


def test_saving_keeps_the_previous_file(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("# my own notes\n[app]\nloop_hz = 3.0\n", encoding="utf-8")
    backup = configio.save(path, configio.default_document())
    assert backup is not None and backup.read_text().startswith("# my own notes")


def test_the_raw_editor_writes_text_through_unchanged(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[app]\nloop_hz = 1.0\n", encoding="utf-8")
    text = "# a comment the form would have eaten\n[app]\nloop_hz = 9.0\n"
    configio.save_text(path, text)
    assert path.read_text(encoding="utf-8") == text
    assert load_config(path).loop_hz == 9.0


def test_the_raw_editor_refuses_to_write_broken_toml(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[app]\nloop_hz = 1.0\n", encoding="utf-8")
    with pytest.raises(configio.ConfigIoError):
        configio.save_text(path, "[app\nloop_hz =")
    assert load_config(path).loop_hz == 1.0  # the old file is still intact


# -- what the writer can express --------------------------------------------
#
# Writing is tomli-w's job now. These are kept because they are the cases a
# hand-written writer got wrong, and a test suite that only exercised the
# happy path is what let it ship that way.


def _round_trips(text: str) -> bool:
    document = configio.loads(text)
    return configio.loads(configio.dumps(document)) == document


@pytest.mark.parametrize("name,text", [
    ("plain tables", '[app]\nloop_hz = 12.0\n'),
    ("a quoted display key", '[app]\nloop_hz = 1.0\n["display"."G1000 PFD"]\nwindow_title = "x"\n'),
    ("a key with a dot in it", '[app]\nloop_hz = 1.0\n["display"."pfd.2"]\nenabled = true\n'),
    ("non-ascii text", '[display.pfd]\nwindow_title = "G1000 PFD \u2014 C172"\n'),
    ("nested arrays", '[ocr]\nsharpen_ladder = [[0.0, 0.0], [0.5, 1.0]]\n'),
    ("an empty array", '[ocr]\nsharpen_ladder = []\n'),
    ("an unknown table", '[something_new]\na = 1\nb = "two"\n'),
])
def test_these_round_trip_exactly(name, text):
    assert _round_trips(text), name


def test_a_display_whose_name_needs_quoting_survives(tmp_path):
    """It produced `[display.G1000 PFD]`, which does not parse -- so the file
    the GUI had just saved could not be opened again."""
    from glasslinkxp.config import load_config

    text = '[app]\nloop_hz = 1.0\n["display"."G1000 PFD"]\nwindow_title = "left"\n'
    path = tmp_path / "config.toml"
    configio.save(path, configio.loads(text), backup=False)
    assert [d.key for d in load_config(path).displays] == ["G1000 PFD"]


@pytest.mark.parametrize("name,text", [
    # Every one of these was mangled or silently dropped by the writer this
    # module used to carry. They are here as a record of why it is a
    # dependency now, and to catch a future attempt to hand-roll it again.
    ("an array of tables", '[app]\nloop_hz = 1.0\n[[screen]]\nname = "x"\n'),
    ("a value at the top level", 'title = "mine"\n[app]\nloop_hz = 1.0\n'),
    ("a table inside a table", '[extra]\na = 1\n[extra.deeper]\nb = 2\n'),
    ("a datetime", '[extra]\nwhen = 1979-05-27T07:32:00Z\n'),
    ("a deeply nested table", '[a.b.c.d]\ne = 1\n'),
])
def test_the_shapes_that_used_to_break_now_survive(name, text):
    assert _round_trips(text), name


def test_something_that_is_not_toml_at_all_is_reported(tmp_path):
    path = tmp_path / "config.toml"
    original = "[app]\nloop_hz = 3.0\n"
    path.write_text(original, encoding="utf-8")
    with pytest.raises(configio.ConfigIoError) as exc:
        configio.save(path, {"app": {"loop_hz": {1, 2}}}, backup=False)
    assert "cannot be written as TOML" in str(exc.value)
    assert path.read_text(encoding="utf-8") == original


def test_a_table_the_gui_does_not_know_about_is_kept(tmp_path):
    document = configio.default_document()
    document["something_new"] = {"a": 1}
    path = tmp_path / "config.toml"
    configio.save(path, document, backup=False)
    assert "[something_new]" in path.read_text(encoding="utf-8")


def test_validation_rejects_what_the_daemon_would_reject():
    document = configio.default_document()
    document["app"]["loop_hz"] = 0
    with pytest.raises(ConfigError):
        configio.validate(document)


def test_validation_rejects_a_crop_off_the_edge_of_the_frame():
    document = configio.default_document()
    document["display"]["pfd"]["geometry"]["y"] = 0.99
    with pytest.raises(ConfigError):
        configio.validate(document)


def test_reading_a_file_that_is_not_there_says_so(tmp_path):
    with pytest.raises(configio.ConfigIoError):
        configio.read_document(tmp_path / "nope.toml")


def test_reading_a_broken_file_says_where(tmp_path):
    path = tmp_path / "bad.toml"
    path.write_text("[app\n", encoding="utf-8")
    with pytest.raises(configio.ConfigIoError) as exc:
        configio.read_document(path)
    assert "bad.toml" in str(exc.value)


def test_a_config_saved_as_utf_16_is_reported_not_thrown(tmp_path):
    """Notepad's old "Unicode" option writes UTF-16, and the window opens by
    calling this: a UnicodeDecodeError here is a ValueError, which is not a
    ConfigIoError, so it escaped app.load_config and there was no window at
    all -- and under pythonw.exe no console to print the traceback to."""
    path = tmp_path / "config.toml"
    path.write_bytes('loop_hz = 12\n'.encode("utf-16"))
    with pytest.raises(configio.ConfigIoError) as exc:
        configio.read_document(path)
    assert "UTF-8" in str(exc.value)


def test_a_config_full_of_bytes_that_are_not_text_is_reported(tmp_path):
    path = tmp_path / "config.toml"
    path.write_bytes(b"\xff\xfe\x00\x00binary rubbish")
    with pytest.raises(configio.ConfigIoError):
        configio.read_document(path)


# -- form fields -----------------------------------------------------------


@pytest.mark.parametrize("section,key,text,expected", [
    ("app", "loop_hz", "12.5", 12.5),
    ("app", "change_gating", "true", True),
    ("app", "change_gating", "false", False),
    ("app", "change_tolerance", "6", 6),
    ("ocr", "whitelist", " ABC ", "ABC"),
    ("ocr", "sharpen_ladder", "[[0.0, 0.0], [0.5, 1.0]]", [[0.0, 0.0], [0.5, 1.0]]),
    ("window_management", "size", "[1600, 1200]", [1600, 1200]),
    ("ocr", "tessdata_path", "", None),
])
def test_form_values_parse(section, key, text, expected):
    assert configio.parse_field(schema.setting(section, key), text) == expected


def test_a_required_field_left_empty_is_refused():
    with pytest.raises(configio.ConfigIoError):
        configio.parse_field(schema.setting("app", "loop_hz"), "")


def test_a_number_field_given_words_is_refused():
    with pytest.raises(configio.ConfigIoError) as exc:
        configio.parse_field(schema.setting("app", "change_tolerance"), "quite a lot")
    assert "whole number" in str(exc.value)


def test_a_malformed_composite_field_is_refused():
    with pytest.raises(configio.ConfigIoError):
        configio.parse_field(schema.setting("ocr", "sharpen_ladder"), "[[0.0, ")


@pytest.mark.parametrize("value", [
    [[0.0, 0.0], [0.5, 1.0]], [1400, 1000], [], [1.5], ["a", "b"], True, 3, 2.5, "text",
])
def test_a_form_field_holds_one_line_of_real_toml(value):
    """The field text is written as JSON and read back with tomllib.

    That only works because the two notations overlap for these values, so it
    is asserted rather than assumed -- and asserted through the TOML parser,
    not through json.
    """
    import tomllib

    setting = schema.setting("ocr", "sharpen_ladder")
    text = configio.format_field(setting, value)
    assert "\n" not in text
    assert tomllib.loads(f"v = {text}")["v"] == value


def test_composite_fields_survive_a_form_round_trip():
    setting = schema.setting("ocr", "sharpen_ladder")
    ladder = ((0.0, 0.0), (0.5, 1.0))
    assert configio.parse_field(setting, configio.format_field(setting, ladder)) == \
        [[0.0, 0.0], [0.5, 1.0]]


def test_floats_keep_their_decimal_point():
    assert configio.format_field(schema.setting("app", "loop_hz"), 12) == "12.0"


def test_a_whole_number_written_as_a_float_still_fills_its_box():
    """`change_tolerance = 6.0` is legal TOML and the daemon loads it. Without
    an int branch the form showed "6.0", parse_field refused it as "not a
    whole number", and one untouched setting made the whole form unsaveable."""
    setting = schema.setting("app", "change_tolerance")
    assert configio.format_field(setting, 6.0) == "6"
    assert configio.parse_field(setting, configio.format_field(setting, 6.0)) == 6


@pytest.mark.parametrize("section,key", [
    ("app", "change_tolerance"), ("ocr", "psm"), ("ocr", "blank_contrast"),
    ("color", "value_max"), ("publish", "field_width"), ("geometry", "cells"),
])
def test_every_whole_number_setting_survives_a_float_in_the_file(section, key):
    setting = schema.setting(section, key)
    assert configio.parse_field(setting, configio.format_field(setting, 8.0)) == 8


def test_a_number_that_is_not_whole_is_still_shown_and_still_refused():
    """It is not an integer, and pretending it is by truncating would change
    the user's setting behind their back."""
    setting = schema.setting("app", "change_tolerance")
    assert configio.format_field(setting, 6.5) == "6.5"
    with pytest.raises(configio.ConfigIoError):
        configio.parse_field(setting, "6.5")


# -- geometry shared between displays --------------------------------------


def test_a_displays_geometry_comes_back_with_the_defaults_filled_in():
    document = {"display": {"pfd": {"geometry": {"x": 0.25}}}}
    geometry = configio.geometry_of(document, "pfd")
    assert geometry.x == 0.25
    assert geometry.cells == StripGeometry().cells


def test_a_display_with_no_geometry_at_all_is_the_defaults():
    assert configio.geometry_of({}, "pfd") == StripGeometry()


def test_a_fresh_configuration_has_both_displays_in_the_same_place():
    """Which is why linking them can be the default without overwriting work."""
    assert configio.same_geometry(configio.default_document(), "pfd", "mfd")


def test_displays_calibrated_apart_are_seen_to_differ():
    document = configio.default_document()
    configio.set_geometry(document, "mfd", StripGeometry(x=0.2, w=0.5))
    assert not configio.same_geometry(document, "pfd", "mfd")


def test_writing_a_geometry_writes_every_field(tmp_path):
    from glasslinkxp.config import load_config

    document = configio.default_document()
    source = StripGeometry(x=0.0273, y=0.915, w=0.9461, h=0.0675,
                           cells=6, cell_pad_x=0.2, cell_pad_y=0.3)
    configio.set_geometry(document, "mfd", source)
    path = tmp_path / "config.toml"
    configio.save(path, document, backup=False)
    assert load_config(path).display("mfd").geometry == source


def test_copying_one_display_onto_another_makes_them_match():
    document = configio.default_document()
    configio.set_geometry(document, "pfd", StripGeometry(x=0.0273, w=0.9461))
    configio.set_geometry(document, "mfd", configio.geometry_of(document, "pfd"))
    assert configio.same_geometry(document, "pfd", "mfd")


def test_setting_a_nested_key_creates_the_tables():
    document: dict = {}
    configio.set_in(document, ("display", "pfd", "geometry", "x"), 0.5)
    assert document == {"display": {"pfd": {"geometry": {"x": 0.5}}}}


def test_setting_a_key_to_none_removes_it():
    document = {"ocr": {"tessdata_path": "/x"}}
    configio.set_in(document, ("ocr", "tessdata_path"), None)
    assert document == {"ocr": {}}


def test_getting_a_missing_key_gives_the_default():
    assert configio.get_in({}, ("a", "b"), "fallback") == "fallback"


def test_a_string_with_quotes_and_backslashes_survives(tmp_path):
    document = configio.default_document()
    document["display"]["pfd"]["window_title"] = 'C:\\X-Plane "12"\ta\nb'
    path = tmp_path / "config.toml"
    configio.save(path, document, backup=False)
    assert load_config(path).display("pfd").window_title == 'C:\\X-Plane "12"\ta\nb'


# -- a section the writer forgets ------------------------------------------
#
# `document_from_config` builds the document a section at a time, and a
# section left out of it does not fail anything on its own: the daemon's own
# loader fills the absent table in from the dataclass defaults, so the
# round-trip test above still passes. What breaks is the form. It fills each
# box from the document, an absent key reads as None, and None as a bool is
# False -- so a defaulted-on setting is drawn switched off, and the next Save
# writes that back as `false`. [window_management] shipped that way for the
# length of one screenshot: the box said off, and saving would have turned the
# feature off for a user who never touched it.


def _whole_config_sections():
    """The sections that exist once, not once per display."""
    return [s for s in schema.BY_SECTION if s not in ("display", "geometry")]


@pytest.mark.parametrize("section", _whole_config_sections())
def test_every_whole_config_section_reaches_the_document(section):
    document = configio.default_document()
    assert section in document, (
        f"[{section}] is in the form but not in document_from_config, so its boxes "
        "will show as empty or off and Save will write those values back"
    )
    described = {
        setting.key for setting in schema.BY_SECTION[section].settings
        # Deliberately absent: an empty key means "the file the package ships".
        if not setting.package_default
    }
    assert described <= set(document[section]), (
        f"{sorted(described - set(document[section]))} missing from [{section}]"
    )


@pytest.mark.parametrize("section", _whole_config_sections())
def test_no_default_in_the_document_reads_as_off_when_it_is_not(section):
    """The specific symptom, stated as the property it violates."""
    document = configio.default_document()
    for setting in schema.BY_SECTION[section].settings:
        if setting.kind != "bool":
            continue
        expected = schema.default_value(section, setting)
        assert document[section][setting.key] == expected, (
            f"{section}.{setting.key} defaults to {expected} but the form would show "
            f"{document[section].get(setting.key)!r}"
        )


def test_window_management_round_trips_off_its_defaults(tmp_path):
    from glasslinkxp.config import WindowManagementConfig

    config = AppConfig(
        displays=default_config().displays,
        window_management=WindowManagementConfig(enabled=False, size=(1600, 1200)),
    )
    path = tmp_path / "config.toml"
    configio.save(path, configio.document_from_config(config), backup=False)

    loaded = load_config(path).window_management
    assert loaded.enabled is False
    assert loaded.size == (1600, 1200)


# ---------------------------------------------------------------------------
# [radios]: not in the form, and never lost by it
# ---------------------------------------------------------------------------

RADIOS_TEXT = """\
[app]
loop_hz = 20.0

[radios.pfd]
com = { x = 0.77, y = 0.012, w = 0.11, h = 0.088 }
nav = { x = 0.06, y = 0.012, w = 0.11, h = 0.088 }

[radios.mfd]
nav = { x = 0.06, y = 0.012, w = 0.11, h = 0.088 }
"""


def test_a_radios_table_the_user_wrote_survives_a_save_from_the_form(tmp_path):
    """The Settings form does not show [radios] -- schema.NOT_IN_THE_FORM says
    why -- so what it must do is carry it through untouched when the user
    saves some other setting. Done the way the form does it: read the file,
    change a field with set_in, validate, save, and load the result with the
    daemon's own loader."""
    from glasslinkxp.config import load_config

    path = tmp_path / "config.toml"
    path.write_text(RADIOS_TEXT, encoding="utf-8")
    before = load_config(path).radios
    assert len(before) == 3

    document = configio.read_document(path)
    configio.set_in(document, ("app", "loop_hz"), 25.0)
    configio.validate(document, base_dir=tmp_path)
    configio.save(path, document)

    after = load_config(path)
    assert after.loop_hz == 25.0
    assert after.radios == before


def test_a_document_made_from_a_config_carries_its_radios(tmp_path):
    from glasslinkxp.config import from_mapping, load_config

    config = from_mapping(configio.loads(RADIOS_TEXT))
    document = configio.document_from_config(config)
    assert document["radios"]["pfd"]["com"] == {"x": 0.77, "y": 0.012, "w": 0.11, "h": 0.088}
    path = tmp_path / "config.toml"
    configio.save(path, document, backup=False)
    assert load_config(path).radios == config.radios


def test_the_defaults_write_no_radios_table():
    assert "radios" not in configio.default_document()


def test_validation_rejects_a_radio_box_the_daemon_would_reject():
    from glasslinkxp.config import ConfigError

    document = configio.loads(RADIOS_TEXT.replace("x = 0.77", "x = 0.95"))
    with pytest.raises(ConfigError):
        configio.validate(document)

