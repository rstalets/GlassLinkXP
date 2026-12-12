"""Reading and writing config.toml, and the vocabulary, on the GUI's behalf.

Two things matter: that what is written loads back, through the daemon's own
``load_config``, as what was asked for; and that nothing else in the file is
different, to the byte, because most of it is only ever edited by hand.
"""

from pathlib import Path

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

EXAMPLE = Path(__file__).resolve().parents[1] / "src" / "config.example.toml"


def _save(path, document):
    configio.write_text(path, configio.dumps(document), backup=False)


def test_the_defaults_round_trip_through_the_writer(tmp_path):
    path = tmp_path / "config.toml"
    _save(path, configio.default_document())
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
    _save(path, configio.document_from_config(config))
    assert load_config(path) == config


def test_the_packages_own_files_are_not_written_into_the_config(tmp_path):
    """They are absolute paths into this checkout, so writing one out would
    pin the config to one install."""
    document = configio.default_document()
    assert "labels_file" not in document["ocr"]

    path = tmp_path / "config.toml"
    _save(path, document)
    # and the daemon still finds it, because absent means "the package's"
    assert load_config(path).ocr.labels_file == OcrConfig().labels_file


def test_an_unset_optional_setting_is_left_out(tmp_path):
    """TOML has no null; an absent key is the unset state, and is what the
    daemon reads back as None."""
    path = tmp_path / "config.toml"
    _save(path, configio.default_document())
    assert "tessdata_path" not in path.read_text(encoding="utf-8")
    assert load_config(path).ocr.tessdata_path is None


# -- changing a setting leaves the rest of the file alone ------------------------


def _differing(before, after):
    """Lines that differ, pairwise -- for files of equal length."""
    assert len(before.splitlines()) == len(after.splitlines())
    return [b for a, b in zip(before.splitlines(), after.splitlines()) if a != b]


def test_changing_one_setting_changes_one_line_of_the_shipped_file():
    before = EXAMPLE.read_text(encoding="utf-8")
    after = configio.change(before, {("app", "loop_hz"): 20.0})
    assert _differing(before, after) == ["loop_hz = 20.0"]


#: A file of somebody's own: tuned [ocr] and [color], boxes, notes, and a table
#: this version does not know.
OWN = """\
# my notes
[app]
loop_hz = 20.0   # plenty

[window_management]
enabled = true
size = [1280, 960]

[display.pfd]
window_title = "pilot-1000"

[display.mfd]
window_title = "center-1000"

[ocr]
psm = 8                         # reads better on this screen
upscale = 6.0
sharpen_ladder = [
    [1.2, 1.4],  # this one
    [0.0, 0.0],
]

[color]
value_max = 72

[radios.pfd]
com = { x = 0.77, y = 0.012, w = 0.11, h = 0.088 }  # measured

[something_new]
a = 1
"""

#: Every change the Settings and Strip position pages make.
CHANGES = {
    "rate": {("app", "loop_hz"): 12.0},
    "popouts off": {("window_management", "enabled"): False},
    "popout size": {("window_management", "size"): [1024, 768]},
    "window": {("display", "pfd", "enabled"): True,
               ("display", "pfd", "window_title"): 'Bob\'s "PFD"'},
    "window not used": {("display", "mfd", "enabled"): False},
    "address": {("publish", "base_url"): "http://127.0.0.1:8087"},
    "strip": configio.geometry_changes("mfd", StripGeometry(x=0.2, w=0.5)),
    "vocabulary": {("ocr", "labels_file"): "labels.txt"},
}


@pytest.mark.parametrize("name", CHANGES)
def test_a_save_from_the_window_keeps_every_other_line(name, tmp_path):
    """[ocr], [color], [radios], the unknown table and the notes: none of it is
    in the window, and none of it may change."""
    changes = CHANGES[name]
    after = configio.change(OWN, changes)
    changed = {path[-1] for path in changes}
    kept = [line for line in OWN.splitlines() if line.split("=")[0].strip() not in changed]
    lines = after.splitlines()
    assert [line for line in lines if line in kept and line] == [line for line in kept if line]

    wanted = configio.loads(OWN)
    for path, value in changes.items():
        configio.set_in(wanted, path, value)
    assert configio.loads(after) == wanted
    path = tmp_path / "config.toml"
    path.write_text(after, encoding="utf-8")
    loaded = load_config(path)
    assert (loaded.ocr.psm, loaded.ocr.sharpen_ladder) == (8, ((1.2, 1.4), (0.0, 0.0)))
    assert loaded.color.value_max == 72 and len(loaded.radios) == 1


def test_a_box_is_written_on_one_line_like_the_example(tmp_path):
    box = RadioRegion("mfd", "nav", 0.06, 0.012, 0.11, 0.088)
    after = configio.change(OWN, {("radios", "mfd", "nav"): box.as_dict(),
                                  ("radios", "pfd", "com"): None})
    assert "nav = {x = 0.06" in after or "nav = { x = 0.06" in after
    assert configio.radios_in(configio.loads(after)) == (box,)


@pytest.mark.parametrize("text", [
    "",
    "app = { loop_hz = 3.0 }\n",
    "app.loop_hz = 3.0\n",
    "[display.pfd]\nenabled = true\n[ocr]\npsm = 8\n[display.mfd]\nenabled = true\n",
    '[display."G1000 PFD"]\nwindow_title = "x"\n[[screen]]\nname = "x"\n',
    "title = \"mine\"\n[extra]\nwhen = 1979-05-27T07:32:00Z\n[extra.deeper]\nb = 2\n",
])
def test_any_legal_layout_is_changed_correctly(text):
    changes = {("app", "loop_hz"): 9.0, ("display", "mfd", "geometry", "x"): 0.2,
               ("publish", "base_url"): None}
    wanted = configio.loads(text)
    for path, value in changes.items():
        configio.set_in(wanted, path, value)
    assert configio.loads(configio.change(text, changes)) == wanted


def test_the_displays_there_are_by_default_are_written_with_the_first_change():
    both = {("display", d.key, "window_title"): d.window_title for d in default_config().displays}
    change = {("display", "mfd", "window_title"): "mine"}
    assert configio.with_every_display({}, change) == {**both, **change}
    assert configio.with_every_display({"display": {}}, change) == {**both, **change}
    assert configio.with_every_display({"display": {"pfd": {}}}, change) == change
    assert configio.with_every_display({}, {("app", "loop_hz"): 1.0}) == {("app", "loop_hz"): 1.0}


def test_a_broken_file_is_not_changed():
    with pytest.raises(configio.ConfigIoError):
        configio.change("[app\n", {("app", "loop_hz"): 1.0})


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_writing_keeps_the_files_line_ends_and_the_previous_version(tmp_path, newline):
    path = tmp_path / "config.toml"
    path.write_bytes(f"# notes{newline}[app]{newline}".encode())
    kept = configio.write_text(path, configio.read_text(path) + "loop_hz = 1.0\n")
    assert path.read_bytes() == f"# notes{newline}[app]{newline}loop_hz = 1.0{newline}".encode()
    assert kept.read_bytes() == f"# notes{newline}[app]{newline}".encode()


# -- checking --------------------------------------------------------------------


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


def _put(document, display, geometry):
    for path, value in configio.geometry_changes(display, geometry).items():
        configio.set_in(document, path, value)


def test_displays_calibrated_apart_are_seen_to_differ():
    document = configio.default_document()
    _put(document, "mfd", StripGeometry(x=0.2, w=0.5))
    assert not configio.same_geometry(document, "pfd", "mfd")


def test_writing_a_geometry_writes_every_field(tmp_path):
    from glasslinkxp.config import load_config

    document = configio.default_document()
    source = StripGeometry(x=0.0273, y=0.915, w=0.9461, h=0.0675,
                           cells=6, cell_pad_x=0.2, cell_pad_y=0.3)
    _put(document, "mfd", source)
    path = tmp_path / "config.toml"
    _save(path, document)
    assert load_config(path).display("mfd").geometry == source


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
    _save(path, document)
    assert load_config(path).display("pfd").window_title == 'C:\\X-Plane "12"\ta\nb'


# -- a section the document forgets ----------------------------------------
#
# The daemon's loader fills an absent table in from its defaults, so leaving
# one out of document_from_config fails nothing on its own.


def _whole_config_sections():
    """The sections that exist once, not once per display."""
    return [s for s in schema.BY_SECTION if s not in ("display", "geometry")]


@pytest.mark.parametrize("section", _whole_config_sections())
def test_every_whole_config_section_reaches_the_document(section):
    document = configio.default_document()
    assert section in document, (
        f"[{section}] is described but not in document_from_config"
    )
    described = {
        setting.key for setting in schema.BY_SECTION[section].settings
        # Deliberately absent: an empty key means "the file the package ships".
        if not setting.package_default and schema.default_value(section, setting) is not None
    }
    assert described <= set(document[section]), (
        f"{sorted(described - set(document[section]))} missing from [{section}]"
    )


def test_window_management_round_trips_off_its_defaults(tmp_path):
    from glasslinkxp.config import WindowManagementConfig

    config = AppConfig(
        displays=default_config().displays,
        window_management=WindowManagementConfig(enabled=False, size=(1600, 1200)),
    )
    path = tmp_path / "config.toml"
    _save(path, configio.document_from_config(config))

    loaded = load_config(path).window_management
    assert loaded.enabled is False
    assert loaded.size == (1600, 1200)


RADIOS_TEXT = """\
[app]
loop_hz = 20.0

[radios.pfd]
com = { x = 0.77, y = 0.012, w = 0.11, h = 0.088 }
nav = { x = 0.06, y = 0.012, w = 0.11, h = 0.088 }

[radios.mfd]
nav = { x = 0.06, y = 0.012, w = 0.11, h = 0.088 }
"""


def test_a_document_made_from_a_config_carries_its_radios(tmp_path):
    from glasslinkxp.config import from_mapping, load_config

    config = from_mapping(configio.loads(RADIOS_TEXT))
    document = configio.document_from_config(config)
    assert document["radios"]["pfd"]["com"] == {"x": 0.77, "y": 0.012, "w": 0.11, "h": 0.088}
    path = tmp_path / "config.toml"
    _save(path, document)
    assert load_config(path).radios == config.radios


def test_the_defaults_write_no_radios_table():
    assert "radios" not in configio.default_document()


def test_validation_rejects_a_radio_box_the_daemon_would_reject():
    from glasslinkxp.config import ConfigError

    document = configio.loads(RADIOS_TEXT.replace("x = 0.77", "x = 0.95"))
    with pytest.raises(ConfigError):
        configio.validate(document)



# -- the vocabulary ----------------------------------------------------------------


def test_a_label_is_added_to_the_vocabulary_once(tmp_path):
    path = tmp_path / "labels.txt"
    path.write_text("# mine\nINSET\nPFD  # the display\n", encoding="utf-8")
    assert configio.add_labels(path, ["inset", "ANTI-ICE", "ANTI-ICE", "", "PFD"]) == ["ANTI-ICE"]
    text = path.read_text(encoding="utf-8")
    assert text.startswith("# mine\nINSET\nPFD  # the display\n")
    from glasslinkxp.ocr import parse_labels

    assert parse_labels(text) == ["INSET", "PFD", "ANTI-ICE"]
    assert configio.add_labels(path, ["ANTI-ICE"]) == []
    assert path.read_text(encoding="utf-8") == text


def test_the_vocabulary_is_the_one_the_daemon_reads(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text('[ocr]\nlabels_file = "mine/labels.txt"\n', encoding="utf-8")
    (tmp_path / "mine").mkdir()
    (tmp_path / "mine" / "labels.txt").write_text("X\n", encoding="utf-8")
    where = configio.labels_path(configio.read_document(config), config)
    assert where.samefile(load_config(config).ocr.labels_file)
    assert str(configio.labels_path({}, config)) == OcrConfig().labels_file


def test_a_vocabulary_of_ones_own_is_where_an_update_looks_for_it(tmp_path):
    """Made the way ``migrate-config`` would: beside config.toml, named in it by
    a relative path, with the shipped list kept for the next update to compare
    with -- so that running it next finds nothing to do."""
    from glasslinkxp.main import main

    config = tmp_path / "config.toml"
    config.write_text(EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
    own, change = configio.own_labels_file(config)
    config.write_text(configio.change(config.read_text(encoding="utf-8"), change),
                      encoding="utf-8")
    configio.add_labels(own, ["MY LABEL"])
    assert load_config(config).ocr.labels_file == str(own)
    before = own.read_text(encoding="utf-8")
    assert main(["-c", str(config), "migrate-config", "--example", str(EXAMPLE)]) == 0
    assert own.read_text(encoding="utf-8") == before
