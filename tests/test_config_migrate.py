"""Bringing an older config.toml up to date with the settings a version has.

The rule under test: a setting this version has and the file does not is
added; one the file has and this version does not is removed; one in both
keeps the user's value. Changing a *default* deliberately does not propagate
-- there is no way to tell a value somebody chose from the same value copied
out of an older example -- and the last test here pins that, so nobody
"fixes" it by accident later.
"""

import shutil
import tomllib
from pathlib import Path

import pytest

from glasslinkxp import config as config_module
from glasslinkxp import configmigrate
from glasslinkxp.config import load_config
from glasslinkxp.main import main
from glasslinkxp.profiles import load_default, load_profile

SRC = Path(__file__).resolve().parents[1] / "src"
EXAMPLE = SRC / "config.example.toml"


def _example() -> dict:
    return tomllib.loads(EXAMPLE.read_text(encoding="utf-8"))


# -- the rule ---------------------------------------------------------------


def test_a_setting_this_version_has_is_added_at_the_example_value():
    example = {"app": {"loop_hz": 28.0, "change_tolerance": 6}}
    merged, changes = configmigrate.reconcile({"app": {"loop_hz": 12.0}}, example)
    assert merged["app"]["change_tolerance"] == 6
    assert changes.added == ["app.change_tolerance"]


def test_a_setting_this_version_no_longer_has_is_removed():
    example = {"app": {"loop_hz": 28.0}}
    user = {"app": {"loop_hz": 12.0, "retired": True}}
    merged, changes = configmigrate.reconcile(user, example)
    assert "retired" not in merged["app"]
    assert changes.removed == ["app.retired"]


def test_a_value_the_user_set_is_kept_even_when_the_default_moved():
    """The accepted cost of the rule, pinned so it cannot drift into a surprise.

    A config written when the default was 12 keeps 12 after upgrading to a
    version whose default is 28: nothing here can tell a chosen 12 from a
    copied one.
    """
    merged, changes = configmigrate.reconcile(
        {"app": {"loop_hz": 12.0}}, {"app": {"loop_hz": 28.0}}
    )
    assert merged["app"]["loop_hz"] == 12.0
    assert not changes.any


def test_nested_tables_are_reconciled_too():
    example = {"display": {"pfd": {"window_title": "", "geometry": {"x": 0.05, "y": 0.915}}}}
    user = {"display": {"pfd": {"window_title": "MY PFD", "geometry": {"x": 0.031, "gone": 1}}}}
    merged, changes = configmigrate.reconcile(user, example)
    assert merged["display"]["pfd"]["geometry"] == {"x": 0.031, "y": 0.915}
    assert changes.added == ["display.pfd.geometry.y"]
    assert changes.removed == ["display.pfd.geometry.gone"]


# -- the two shapes a blanket key diff would damage --------------------------


def test_a_display_the_user_added_is_kept_and_filled_in():
    """[display.<name>] is the user's own set, not a fixed list of settings."""
    user = {"display": {"copilot": {"window_title": "Copilot PFD"}}}
    merged, changes = configmigrate.reconcile(user, _example())
    assert "copilot" in merged["display"]
    assert merged["display"]["copilot"]["window_title"] == "Copilot PFD"
    # and it gains the settings every display has
    assert "geometry" in merged["display"]["copilot"]
    assert any(c.startswith("display.copilot.") for c in changes.added)


def test_a_display_the_user_deleted_is_not_resurrected():
    user = {"display": {"pfd": {"window_title": "MY PFD"}}}
    merged, _changes = configmigrate.reconcile(user, _example())
    assert list(merged["display"]) == ["pfd"], "mfd was deleted on purpose"


def test_a_first_install_with_no_displays_gets_the_example_ones():
    merged, changes = configmigrate.reconcile({}, _example())
    assert set(merged["display"]) == {"pfd", "mfd"}
    assert "display" in changes.added


def test_something_the_daemon_does_not_read_is_left_alone():
    """A hand-written [[screen]] block is not a setting this version dropped."""
    user = {"app": {"loop_hz": 12.0}, "screen": [{"name": "mine"}], "notes": "keep me"}
    merged, changes = configmigrate.reconcile(user, {"app": {"loop_hz": 28.0}})
    assert merged["screen"] == [{"name": "mine"}]
    assert merged["notes"] == "keep me"
    assert changes.removed == []
    assert set(changes.kept_untouched) == {"screen", "notes"}


def test_the_inputs_are_not_modified():
    user = {"app": {"loop_hz": 12.0, "retired": True}}
    example = {"app": {"loop_hz": 28.0, "change_tolerance": 6}}
    configmigrate.reconcile(user, example)
    assert user == {"app": {"loop_hz": 12.0, "retired": True}}
    assert example == {"app": {"loop_hz": 28.0, "change_tolerance": 6}}


# -- the whole thing, through the CLI, against the real example --------------


def test_an_older_config_migrates_and_still_loads(tmp_path, capsys):
    path = tmp_path / "config.toml"
    path.write_text(
        "[app]\n"
        "loop_hz = 12.0\n"
        "retired_setting = true\n"
        "\n"
        "[display.pfd]\n"
        'window_title = "MY OWN PFD"\n'
        "[display.pfd.geometry]\n"
        "x = 0.031\n",
        encoding="utf-8",
    )

    assert main(["migrate-config", "-c", str(path)]) == 0

    config = load_config(path)
    assert config.loop_hz == 12.0, "the user's own value survives"
    assert config.display("pfd").window_title == "MY OWN PFD"
    assert config.display("pfd").geometry.x == 0.031
    assert config.publish.field_width == 16, "a section it never had is filled in"
    assert "retired_setting" not in tomllib.loads(path.read_text(encoding="utf-8"))["app"]
    assert (tmp_path / "config.toml.bak").is_file(), "the previous file is kept"

    out = capsys.readouterr().out
    assert "removed app.retired_setting" in out


def test_migrating_twice_changes_nothing_the_second_time(tmp_path, capsys):
    path = tmp_path / "config.toml"
    path.write_text("[app]\nloop_hz = 12.0\n", encoding="utf-8")
    main(["migrate-config", "-c", str(path)])
    after_first = path.read_text(encoding="utf-8")

    assert main(["migrate-config", "-c", str(path)]) == 0

    assert path.read_text(encoding="utf-8") == after_first
    assert "already up to date" in capsys.readouterr().out


def test_a_first_install_has_nothing_to_migrate(tmp_path, capsys):
    """The installer runs this every time, including the first."""
    assert main(["migrate-config", "-c", str(tmp_path / "config.toml")]) == 0
    assert "nothing to migrate" in capsys.readouterr().out


def test_the_shipped_example_needs_no_migration(tmp_path, capsys):
    """A fresh config is seeded by copying the example, so it must be current:
    all it lacks is the vocabulary an update gives the user."""
    path = tmp_path / "config.toml"
    path.write_text(EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
    assert main(["migrate-config", "-c", str(path)]) == 0
    out = capsys.readouterr().out
    assert "  added" not in out and "  removed" not in out


# -- the vocabulary ---------------------------------------------------------

SHIPPED_V1 = "# vocabulary\nINSET\nOBS\nCDI\n"
SHIPPED_V2 = "# vocabulary\nINSET\nCDI\nSYNVIS\n"  # OBS retired, SYNVIS added


def test_a_label_this_version_adds_reaches_an_edited_vocabulary():
    user = SHIPPED_V1 + "MY OWN\n"
    merged, changes = configmigrate.reconcile_labels(user, SHIPPED_V2, SHIPPED_V1)
    assert changes.added == ["SYNVIS"]
    assert "SYNVIS" in merged
    assert "MY OWN" in merged, "their own label is not ours to drop"


def test_a_label_this_version_retires_is_taken_out():
    merged, changes = configmigrate.reconcile_labels(SHIPPED_V1, SHIPPED_V2, SHIPPED_V1)
    assert changes.removed == ["OBS"]
    assert "OBS" not in merged


def test_a_label_the_user_added_is_never_mistaken_for_one_we_retired():
    """The whole reason the previous shipped list is kept.

    MY OWN is in their file and not in ours -- indistinguishable from a
    retired label without knowing what we shipped last time.
    """
    user = SHIPPED_V1 + "MY OWN\n"
    merged, changes = configmigrate.reconcile_labels(user, SHIPPED_V2, SHIPPED_V1)
    assert changes.removed == ["OBS"]
    assert "MY OWN" in merged


def test_a_label_the_user_deleted_is_not_put_back():
    """It was shipped before, so it is not new, so it is not re-added."""
    user = "# vocabulary\nINSET\nCDI\n"  # they deleted OBS themselves
    merged, changes = configmigrate.reconcile_labels(user, SHIPPED_V1, SHIPPED_V1)
    assert changes.added == []
    assert "OBS" not in merged


def test_with_no_record_of_what_we_shipped_it_only_ever_adds():
    """A vocabulary from before this mechanism existed: attribute nothing."""
    user = SHIPPED_V1 + "MY OWN\n"
    merged, changes = configmigrate.reconcile_labels(user, SHIPPED_V2, None)
    assert changes.added == ["SYNVIS"]
    assert changes.removed == [], "nothing can be attributed, so nothing is taken"
    assert "OBS" in merged and "MY OWN" in merged


def test_the_users_own_comments_and_order_survive():
    user = "# my notes\n\n# --- approach ---\nINSET\nOBS\nCDI\n"
    merged, _changes = configmigrate.reconcile_labels(user, SHIPPED_V2, SHIPPED_V1)
    assert merged.startswith("# my notes\n\n# --- approach ---\n")
    assert "# --- added by a GlassLinkXP update ---" in merged


def test_an_unchanged_vocabulary_is_left_byte_for_byte():
    user = SHIPPED_V1
    merged, changes = configmigrate.reconcile_labels(user, SHIPPED_V1, SHIPPED_V1)
    assert merged == user
    assert not changes.any


def test_the_merge_and_the_daemon_agree_on_what_a_label_is():
    """One reader of the format, so a merge cannot invent or miss a label."""
    from glasslinkxp.ocr import parse_labels

    text = "# a comment\n\n  spaced  \nlower\nWITH # trailing\n"
    assert parse_labels(text) == ["SPACED", "LOWER", "WITH"]
    _merged, changes = configmigrate.reconcile_labels("", text, None)
    assert changes.added == ["SPACED", "LOWER", "WITH"]


# -- the vocabulary, through the CLI ----------------------------------------


def test_the_user_gets_their_own_vocabulary_outside_the_replaceable_package(tmp_path, capsys):
    """Edited at its packaged default, a vocabulary is destroyed by an update."""
    path = tmp_path / "config.toml"
    path.write_text("[app]\nloop_hz = 28.0\n", encoding="utf-8")

    assert main(["migrate-config", "-c", str(path)]) == 0

    assert (tmp_path / "labels.txt").is_file(), "their own copy, beside their config"
    assert (tmp_path / "labels.shipped.txt").is_file(), "and a record of what we shipped"
    document = tomllib.loads(path.read_text(encoding="utf-8"))
    assert document["ocr"]["labels_file"] == "labels.txt", "relative, so it stays portable"
    # and the daemon resolves that to the user's copy, not the package's
    assert load_config(path).ocr.labels_file == str(tmp_path / "labels.txt")


def test_a_vocabulary_the_user_pointed_elsewhere_is_left_alone(tmp_path, capsys):
    mine = tmp_path / "my-vocabulary.txt"
    mine.write_text("INSET\n", encoding="utf-8")
    path = tmp_path / "config.toml"
    path.write_text(f'[ocr]\nlabels_file = "{mine.name}"\n', encoding="utf-8")

    assert main(["migrate-config", "-c", str(path)]) == 0

    assert not (tmp_path / "labels.txt").exists()
    assert mine.read_text(encoding="utf-8") == "INSET\n"
    assert "left alone" in capsys.readouterr().out


def test_migrating_twice_does_not_churn_the_vocabulary_setting(tmp_path, capsys):
    """ocr.labels_file is absent from the example on purpose, not retired."""
    path = tmp_path / "config.toml"
    path.write_text("[app]\nloop_hz = 28.0\n", encoding="utf-8")
    main(["migrate-config", "-c", str(path)])
    capsys.readouterr()

    assert main(["migrate-config", "-c", str(path)]) == 0

    out = capsys.readouterr().out
    assert "ocr.labels_file" not in out, "it was written last time, not dropped this time"
    assert tomllib.loads(path.read_text(encoding="utf-8"))["ocr"]["labels_file"] == "labels.txt"


def test_radio_boxes_are_carried_across_exactly_and_not_reported():
    """[radios] is the user's measurement of their own windows. The example
    ships none, so a key diff would call every box "removed"; it must be kept
    as written, and is not "a setting this version does not read" either."""
    boxes = {"pfd": {"com": {"x": 0.77, "y": 0.012, "w": 0.11, "h": 0.088}},
             "mfd": {"nav": {"x": 0.06, "y": 0.012, "w": 0.11, "h": 0.088}}}
    user = {"app": {"loop_hz": 28.0}, "radios": boxes}
    merged, changes = configmigrate.reconcile(user, _example())
    assert merged["radios"] == boxes
    assert not any("radios" in path for path in changes.removed + changes.added)
    assert "radios" not in changes.kept_untouched


def test_the_example_ships_no_radio_boxes():
    """A shipped rectangle would be a guess about somebody else's window."""
    assert "radios" not in _example()


# -- ocr.screens_file, retired -------------------------------------------------


def test_the_retired_pages_file_setting_still_loads_and_is_removed(tmp_path, capsys):
    """Its default pages are profiles/default.toml now. A value naming a file
    that is not there held nothing of the user's, so it goes without a word."""
    path = tmp_path / "config.toml"
    path.write_text('[ocr]\nscreens_file = "C:/gone/glasslinkxp/screens.toml"\n',
                    encoding="utf-8")
    assert load_config(path).ocr.lang == "eng", "an old config must still load"
    assert main(["migrate-config", "-c", str(path)]) == 0
    assert "screens_file" not in path.read_text(encoding="utf-8")
    out = capsys.readouterr().out
    assert "removed ocr.screens_file" in out
    assert "your own pages file" not in out


def test_a_pages_file_of_the_users_own_is_named_when_the_setting_goes(tmp_path, capsys):
    mine = tmp_path / "my_screens.toml"
    mine.write_text('[[screen]]\nname = "x"\n', encoding="utf-8")
    path = tmp_path / "config.toml"
    path.write_text(f'[ocr]\nscreens_file = "{mine.name}"\n', encoding="utf-8")
    assert main(["migrate-config", "-c", str(path)]) == 0
    out = capsys.readouterr().out
    assert str(mine) in out and str(tmp_path / "profiles" / "default.toml") in out
    assert mine.read_text(encoding="utf-8") == '[[screen]]\nname = "x"\n'


# -- the profiles this app ships -----------------------------------------------
#
# These are the pages as released, word for word: what is in people's folders.

HEAD = """# Aircraft profile for the TorqueSim Cirrus SR22 (Cirrus Perspective G1000),
# shipped with GlassLinkXP.

[aircraft]
name = "Cirrus SR22 (TorqueSim)"
icao = ["SR22"]
# Part of the .acf file name, ignoring case.
acf = ["SR22.acf"]
include_default_screens = false
"""

#: The first two releases of sr22.toml: every confident key a match key.
FIRST_PAGES = """
# -- PFD -------------------------------------------------------------------

[[screen]]
name = "pfd-main"
display = "pfd"
# Cell 6 reads CDI at about 50%, so it is corrected by the page rather than
# used to find it.
match = { 2 = "INSET", 4 = "PFD", 7 = "DME", 8 = "XPDR", 9 = "IDENT", 10 = "TMR/REF", 11 = "NRST" }
labels = { 2 = "INSET", 4 = "PFD", 6 = "CDI", 7 = "DME", 8 = "XPDR", 9 = "IDENT", 10 = "TMR/REF", 11 = "NRST" }

# XPDR: the transponder mode keys.
[[screen]]
name = "xpdr"
display = "pfd"
match = { 3 = "STBY", 4 = "ON", 5 = "ALT", 6 = "GND", 7 = "VFR", 8 = "CODE", 9 = "IDENT", 11 = "BACK" }
labels = { 3 = "STBY", 4 = "ON", 5 = "ALT", 6 = "GND", 7 = "VFR", 8 = "CODE", 9 = "IDENT", 11 = "BACK" }

# XPDR > CODE: the keypad, as in the default screens.toml.
[[screen]]
name = "xpdr-code"
display = "pfd"
match = { 9 = "IDENT", 10 = "BKSP", 11 = "BACK" }
labels = { 1 = "0", 2 = "1", 3 = "2", 4 = "3", 5 = "4", 6 = "5", 7 = "6", 8 = "7" }

# -- MFD -------------------------------------------------------------------

[[screen]]
name = "mfd-engine"
display = "mfd"
match = { 1 = "ENGINE", 2 = "ANTI-ICE", 6 = "ASSIST", 11 = "FUEL" }
labels = { 1 = "ENGINE", 2 = "ANTI-ICE", 6 = "ASSIST", 11 = "FUEL" }
"""

#: The release after: matched on two or three keys, and mfd-main added.
SECOND_PAGES = """
[[screen]]
name = "pfd-main"
display = "pfd"
match = { 2 = "INSET", 4 = "PFD", 9 = "IDENT" }
labels = { 2 = "INSET", 4 = "PFD", 6 = "CDI", 7 = "ADF/DME", 8 = "XPDR", 9 = "IDENT", 10 = "TMR/REF", 11 = "NRST" }

[[screen]]
name = "xpdr"
display = "pfd"
match = { 8 = "CODE", 9 = "IDENT", 11 = "BACK" }
labels = { 3 = "STBY", 4 = "ON", 5 = "ALT", 6 = "GND", 7 = "VFR", 8 = "CODE", 9 = "IDENT", 11 = "BACK" }

[[screen]]
name = "xpdr-code"
display = "pfd"
match = { 9 = "IDENT", 10 = "BKSP", 11 = "BACK" }
labels = { 1 = "0", 2 = "1", 3 = "2", 4 = "3", 5 = "4", 6 = "5", 7 = "6", 8 = "7", 9 = "IDENT", 10 = "BKSP", 11 = "BACK" }

[[screen]]
name = "mfd-main"
display = "mfd"
match = { 1 = "ENGINE", 3 = "MAP" }
labels = { 1 = "ENGINE", 3 = "MAP", 12 = "CHKLIST" }

[[screen]]
name = "mfd-engine"
display = "mfd"
match = { 1 = "ENGINE", 6 = "ASSIST", 11 = "FUEL" }
labels = { 1 = "ENGINE", 2 = "ANTI-ICE", 6 = "ASSIST", 11 = "FUEL" }
"""

#: What the window's NAV/COM editor appends when it saves into a profile.
OWN_RADIOS = """
[radios.pfd]
com = {x = 0.7801, y = 0.0812, w = 0.0561, h = 0.0641}

[radios.mfd]
nav = {x = 0.1702, y = 0.0861, w = 0.0421, h = 0.0611}
"""

OWN_PAGE = """
# my checklist page
[[screen]]
name = "mfd-checklist"
display = "mfd"
match = { 2 = "EXIT", 5 = "CHECK" }
labels = { 2 = "EXIT", 5 = "CHECK" }
"""


#: Added to sr22.toml since: X-Plane's own SR22, whose ENGINE page differs.
BUILTIN = "mfd-engine-builtin"


def _shipped(name="sr22.toml") -> str:
    return (SRC / "profiles" / name).read_text(encoding="utf-8")


def _pages(text: str) -> dict:
    return {page["name"]: page for page in tomllib.loads(text).get("screen", [])}


def _migrate(text: str, previous: str | None = None, shipped: str | None = None):
    """sr22.toml through the rule; with no ``previous``, the first update from
    a release that did not keep a record."""
    return configmigrate.reconcile_profile(
        text, _shipped() if shipped is None else shipped, previous,
        configmigrate.SHIPPED_BEFORE["sr22.toml"], {"pfd-main", "xpdr", "xpdr-code"})


@pytest.mark.parametrize("pages", [FIRST_PAGES, SECOND_PAGES])
def test_released_pages_are_moved_or_brought_up_to_date(pages):
    merged, changes = _migrate(HEAD + pages)
    assert changes.removed == ["pfd-main", "xpdr", "xpdr-code"]
    assert changes.added == ([BUILTIN] if "mfd-main" in pages else ["mfd-main", BUILTIN])
    assert _pages(merged) == _pages(_shipped()), "nothing but this version's pages is left"


def test_a_kept_profile_with_boxes_of_its_own_keeps_them_exactly():
    """The shape a real install was in: the first release's pages untouched,
    and boxes drawn in the window -- so the file as a whole equals nothing we
    ever shipped, and only its pages can be recognised."""
    text = HEAD + FIRST_PAGES + OWN_RADIOS
    merged, changes = _migrate(text)
    assert changes.any
    assert merged.startswith(HEAD), "[aircraft] and its comments, untouched"
    assert merged.endswith(OWN_RADIOS), "and [radios], down to how it is written"
    assert set(_pages(merged)) == {"mfd-main", "mfd-engine", BUILTIN}
    before, after = tomllib.loads(text), tomllib.loads(merged)
    assert after["radios"] == before["radios"] and after["aircraft"] == before["aircraft"]


def test_comments_outside_a_removed_page_survive_and_say_where_it_went():
    merged, _changes = _migrate(HEAD + FIRST_PAGES)
    for comment in ("# -- PFD ---", "# XPDR: the transponder mode keys.", "# -- MFD ---"):
        assert comment in merged
    assert "default.toml has them now" in merged


def test_migrating_a_profile_twice_changes_nothing_the_second_time():
    once, _changes = _migrate(HEAD + FIRST_PAGES + OWN_RADIOS)
    twice, changes = _migrate(once)
    assert twice == once and not changes.any


def test_a_page_the_user_edited_is_theirs():
    text = (HEAD + FIRST_PAGES).replace('7 = "DME", 8', '7 = "ADF", 8')
    merged, changes = _migrate(text)
    assert "pfd-main" not in changes.removed + changes.updated
    assert _pages(merged)["pfd-main"] == _pages(text)["pfd-main"]
    assert changes.removed == ["xpdr", "xpdr-code"], "the others are still ours"


def test_a_page_the_user_added_is_theirs_comment_and_all():
    merged, _changes = _migrate(HEAD + OWN_PAGE + SECOND_PAGES + OWN_PAGE.replace(
        "checklist", "checklist2"))
    assert OWN_PAGE in merged
    assert _pages(merged)["mfd-checklist2"]


def test_a_profile_with_none_of_our_pages_is_left_byte_for_byte():
    """Named like ours, but written by the user: nothing is added to it."""
    text = HEAD + OWN_PAGE
    merged, changes = _migrate(text)
    assert merged == text and not changes.any


def test_a_shipped_page_that_would_tie_with_the_users_is_not_written():
    """Two pages with one match are a tie, and a tie applies neither."""
    own = OWN_PAGE.replace('{ 2 = "EXIT", 5 = "CHECK" }', '{ 1 = "ENGINE", 3 = "MAP" }')
    merged, changes = _migrate(HEAD + FIRST_PAGES + own)
    assert changes.skipped == ["mfd-main", BUILTIN] and changes.added == []
    assert "mfd-main" not in _pages(merged)


def test_a_page_dropped_outright_is_removed_without_a_pointer():
    merged, changes = _migrate(HEAD + SECOND_PAGES, shipped=HEAD)
    assert "mfd-main" in changes.removed
    merged_only, _ = configmigrate.reconcile_profile(
        HEAD + SECOND_PAGES, HEAD, HEAD + SECOND_PAGES)
    assert _pages(merged_only) == {} and "default.toml has them" not in merged_only


NEWER = SECOND_PAGES.replace('match = { 8 = "CODE", 9 = "IDENT", 11 = "BACK" }',
                             'match = { 6 = "GND", 8 = "CODE" }')
NEW_PAGE = """
[[screen]]
name = "mfd-map"
display = "mfd"
match = { 3 = "PROFILE", 4 = "TOPO" }
labels = { 3 = "PROFILE", 4 = "TOPO", 11 = "BACK" }
"""


def test_the_next_release_needs_no_record_but_the_one_kept():
    """A page is ours because it is in the profiles as last shipped."""
    kept = "# notes\n" + SECOND_PAGES
    merged, changes = configmigrate.reconcile_profile(kept, "# notes\n" + NEWER, SECOND_PAGES)
    assert changes.updated == ["xpdr"] and merged == "# notes\n" + NEWER

    edited = kept.replace('3 = "STBY"', '3 = "STDBY"')
    merged, changes = configmigrate.reconcile_profile(edited, NEWER, SECOND_PAGES)
    assert merged == edited and not changes.any


def _without(text: str, name: str) -> str:
    start = text.index(f'[[screen]]\nname = "{name}"')
    end = text.find("[[screen]]", start + 1)
    return text[:start] + (text[end:] if end > 0 else "")


def test_a_page_the_user_deleted_stays_deleted():
    kept = _without(SECOND_PAGES, "xpdr-code")
    merged, changes = configmigrate.reconcile_profile(kept, SECOND_PAGES, SECOND_PAGES)
    assert merged == kept and not changes.any
    merged, changes = configmigrate.reconcile_profile(
        kept, SECOND_PAGES + NEW_PAGE, SECOND_PAGES)
    assert changes.added == ["mfd-map"], "one that is new is still added"
    assert "xpdr-code" not in _pages(merged)


def test_a_page_the_user_renamed_is_not_joined_by_the_original():
    """Both would fit the keypad, with as many keys each, and neither be used."""
    kept = SECOND_PAGES.replace('name = "xpdr-code"', 'name = "my-keypad"').replace(
        'match = { 9 = "IDENT", 10 = "BKSP", 11 = "BACK" }', 'match = { 9 = "IDENT", 10 = "BKSP" }')
    merged, changes = configmigrate.reconcile_profile(kept, SECOND_PAGES, SECOND_PAGES)
    assert merged == kept and not changes.any


def test_with_no_record_a_page_missing_from_its_own_release_was_deleted():
    """mfd-main came with the second release: missing from the first's pages it
    is new, and missing from the second's it was taken out."""
    _merged, changes = _migrate(HEAD + FIRST_PAGES)
    assert changes.added == ["mfd-main", BUILTIN]
    merged, changes = _migrate(HEAD + _without(SECOND_PAGES, "mfd-main"))
    assert changes.added == [BUILTIN] and "mfd-main" not in _pages(merged)
    renamed = HEAD + SECOND_PAGES.replace('name = "mfd-main"', 'name = "top"').replace(
        '{ 1 = "ENGINE", 3 = "MAP" }', '{ 3 = "MAP", 12 = "CHKLIST" }')
    merged, changes = _migrate(renamed)
    assert changes.added == [] and "top" in _pages(merged)


@pytest.mark.parametrize("match,added", [
    ('{ 3 = "PROFILE", 4 = "TOPO" }', False),      # the same keys
    ('{ 4 = "TOPO", 11 = "BACK" }', False),        # the same strip, other keys
    ('{ 1 = "MINE", 2 = "OWN" }', False),          # no strip rules out both
    ('{ 4 = "TOPO" }', False),                     # fewer keys: ours would win
    ('{ 3 = "PROFILE", 4 = "TERRAIN" }', True),    # never the same strip
    ('{ 3 = "PROFILE", 4 = "TOPO", 5 = "X" }', True),  # more keys: theirs wins
])
def test_a_new_page_is_never_added_where_it_would_displace_one_of_theirs(match, added):
    own = f'\n[[screen]]\nname = "mine"\ndisplay = "mfd"\nmatch = {match}\n'
    kept = own + _without(_without(SECOND_PAGES, "mfd-main"), "mfd-engine")
    merged, changes = configmigrate.reconcile_profile(
        kept, SECOND_PAGES + NEW_PAGE, SECOND_PAGES)
    assert changes.added == (["mfd-map"] if added else [])
    assert changes.skipped == ([] if added else ["mfd-map"])
    assert ("mfd-map" in _pages(merged)) is added


def test_a_fix_is_not_held_back_by_a_page_that_is_plainly_another():
    """mfd-engine's new keys do not contradict the user's page cell for cell,
    but nothing says one strip could show both."""
    _merged, changes = _migrate(HEAD + FIRST_PAGES + OWN_PAGE)
    assert changes.updated == ["mfd-engine"]


@pytest.mark.parametrize("text", [
    HEAD + "[[screen]\n",
    'screen = [{ name = "x", display = "pfd", match = { 1 = "A" } }]\n' + HEAD,
    HEAD + "\n[[screen]]\nname = 'x'\n",
])
def test_a_profile_that_cannot_be_edited_safely_is_refused(text):
    with pytest.raises(configmigrate.ProfileNotUnderstood):
        _migrate(text)


# -- the profiles, through the CLI, in the layout the installer leaves ---------


@pytest.fixture
def install(tmp_path, monkeypatch):
    """An installed copy as install.ps1 leaves it for migrate-config, with no
    record of the last version's profiles. install.ps1 itself is not run."""
    root = tmp_path / "GlassLinkXP"
    (root / "glasslinkxp").mkdir(parents=True)
    shutil.copy2(SRC / "glasslinkxp" / "labels.txt", root / "glasslinkxp")
    shutil.copy2(EXAMPLE, root)
    (root / "profiles").mkdir()
    (root / configmigrate.NEW_PROFILES_DIR).mkdir()
    for name in ("default.toml", "example.toml", "sr22.toml"):
        shutil.copy2(SRC / "profiles" / name, root / "profiles")
        shutil.copy2(SRC / "profiles" / name, root / configmigrate.NEW_PROFILES_DIR)
    monkeypatch.setattr(config_module, "PACKAGE_DIR", root / "glasslinkxp")
    return root


def _run(root: Path) -> int:
    return main(["migrate-config", "-c", str(root / "config.toml")])


def _update(root: Path, **files: str) -> int:
    """Another update over ``root``: what install.ps1 puts beside the kept
    folders, with ``files`` (name without .toml) in place of, or as well as,
    this version's profiles."""
    new = root / configmigrate.NEW_PROFILES_DIR
    shutil.copytree(SRC / "profiles", new, ignore=lambda _d, names: [
        n for n in names if n not in ("default.toml", "example.toml", "sr22.toml")])
    for name, text in files.items():
        (new / f"{name}.toml").write_text(text, encoding="utf-8")
    return _run(root)


def test_an_update_brings_a_kept_profile_up_to_date_and_says_so(install, capsys):
    kept = install / "profiles" / "sr22.toml"
    raw = b"\xef\xbb\xbf" + (HEAD + FIRST_PAGES + OWN_RADIOS).replace("\n", "\r\n").encode()
    kept.write_bytes(raw)
    (install / "config.toml").write_text("[app]\nloop_hz = 12.0\n", encoding="utf-8")
    assert _run(install) == 0
    out = capsys.readouterr().out
    assert "removed page 'pfd-main' -- it is in default.toml now" in out
    assert "updated page 'mfd-engine'" in out and "added page 'mfd-main'" in out
    assert (install / "profiles" / "sr22.toml.bak").read_bytes() == raw
    written = kept.read_bytes()
    assert not written.startswith(b"\xef\xbb\xbf")
    assert written.count(b"\n") == written.count(b"\r\n"), "line endings as they were"
    profile = load_profile(kept)
    assert [s.name for s in profile.screens] == ["mfd-engine", "mfd-main", BUILTIN]
    assert len(profile.radios) == 2
    assert load_default(install / "profiles").screens

    assert _run(install) == 0
    assert kept.read_bytes() == written
    out = capsys.readouterr().out
    assert "profiles: " in out and "already up to date" in out


def test_the_profiles_are_migrated_without_a_config_file_too(install, capsys):
    """Nothing saved in Settings does not mean nothing kept."""
    (install / "profiles" / "sr22.toml").write_text(HEAD + FIRST_PAGES, encoding="utf-8")
    assert _run(install) == 0
    out = capsys.readouterr().out
    assert "nothing to migrate" in out and "removed page 'xpdr'" in out


def test_a_fresh_install_changes_no_profile(install, capsys):
    assert _run(install) == 0
    assert "already up to date" in capsys.readouterr().out
    assert not list((install / "profiles").glob("*.bak"))


def test_a_profiles_folder_of_the_users_own_is_given_the_default_pages(install, capsys):
    """The installer only fills the folder in the install."""
    new = load_default(install / "profiles").screens
    mine = install.parent / "mine"
    mine.mkdir()
    (install / "config.toml").write_text(
        f"[app]\nprofiles_dir = '{mine.as_posix()}'\n", encoding="utf-8")
    assert _run(install) == 0
    assert "added default.toml" in capsys.readouterr().out
    assert load_default(mine).screens == new != ()
    assert sorted(p.name for p in mine.iterdir()) == ["default.toml"], "and no others"


def test_a_kept_profile_that_does_not_load_is_left_alone(install, capsys):
    kept = install / "profiles" / "sr22.toml"
    kept.write_text("[aircraft\n", encoding="utf-8")
    assert _run(install) == 0, "one broken profile does not fail an update"
    assert "sr22.toml left alone" in capsys.readouterr().out
    assert kept.read_text(encoding="utf-8") == "[aircraft\n"


def test_in_a_checkout_there_is_nothing_to_compare_with(tmp_path, capsys):
    assert main(["migrate-config", "-c", str(tmp_path / "config.toml")]) == 0
    assert "left alone" in capsys.readouterr().out


def test_a_profile_the_user_deleted_stays_deleted(install, capsys):
    """With no record, and then with one. Put back, it would match their own
    SR22 profile's aircraft equally well, and neither would be used."""
    from glasslinkxp.profiles import AircraftIdentity, load_profiles, select

    folder = install / "profiles"
    (folder / "sr22.toml").unlink()
    (folder / "default.toml").unlink()  # the version before had none
    (folder / "my-sr22.toml").write_text(HEAD + OWN_PAGE, encoding="utf-8")
    assert _run(install) == 0
    assert "added default.toml" in capsys.readouterr().out
    for _again in range(2):
        assert sorted(p.name for p in folder.glob("*.toml")) == [
            "default.toml", "example.toml", "my-sr22.toml"]
        assert select(load_profiles(folder).profiles,
                      AircraftIdentity("SR22", "SR22.acf")).profile.key == "my-sr22"
        assert _update(install) == 0


def test_a_profile_shipped_for_the_first_time_is_added(install, capsys):
    assert _run(install) == 0
    phenom = HEAD.replace("SR22", "E55P")
    assert _update(install, phenom=phenom) == 0
    assert "added phenom.toml" in capsys.readouterr().out
    assert (install / "profiles" / "phenom.toml").read_text(encoding="utf-8") == phenom
    (install / "profiles" / "phenom.toml").unlink()
    assert _update(install, phenom=phenom) == 0
    assert not (install / "profiles" / "phenom.toml").exists()


def test_a_new_profile_is_not_added_over_the_users_own_for_that_aircraft(install, capsys):
    assert _run(install) == 0
    (install / "profiles" / "mine.toml").write_text(
        '[aircraft]\nicao = ["e55p"]\n', encoding="utf-8")
    assert _update(install, phenom=HEAD.replace("SR22", "E55P")) == 0
    assert "phenom.toml not added -- mine.toml is yours" in capsys.readouterr().out
    assert not (install / "profiles" / "phenom.toml").exists()


def test_a_page_deleted_from_either_shipped_profile_stays_deleted(install, capsys):
    assert _run(install) == 0
    for name, page in (("default.toml", "xpdr-code"), ("sr22.toml", "mfd-engine")):
        path = install / "profiles" / name
        path.write_text(_without(path.read_text(encoding="utf-8"), page), encoding="utf-8")
        assert page not in _pages(path.read_text(encoding="utf-8"))
    before = {p.name: p.read_bytes() for p in (install / "profiles").iterdir()}
    assert _update(install) == 0
    assert {p.name: p.read_bytes() for p in (install / "profiles").iterdir()} == before


def test_the_new_profiles_become_the_record_and_are_used_up(install):
    (install / "profiles" / "sr22.toml").write_text("[aircraft\n", encoding="utf-8")
    assert _run(install) == 0
    record = install / configmigrate.SHIPPED_PROFILES_DIR
    assert sorted(p.name for p in record.iterdir()) == ["default.toml", "example.toml"], \
        "one that could not be edited has no record, so the next update tries it again"
    assert not (install / configmigrate.NEW_PROFILES_DIR).exists()


def test_the_backup_is_never_over_an_earlier_one(install):
    """The window renames a profile deleted in it to sr22.toml.bak."""
    folder = install / "profiles"
    (folder / "sr22.toml.bak").write_text("the only copy", encoding="utf-8")
    (folder / "sr22.toml").write_text(HEAD + FIRST_PAGES, encoding="utf-8")
    assert _run(install) == 0
    assert (folder / "sr22.toml.bak").read_text(encoding="utf-8") == "the only copy"
    assert (folder / "sr22.toml.2.bak").read_text(encoding="utf-8") == HEAD + FIRST_PAGES


# -- config.toml is edited in place ------------------------------------------------

HAND_WRITTEN = """# my notes
[app]
loop_hz = 12.0   # slow laptop
retired = true

# the copilot's side is off
[display.pfd]
window_title = "Bob's PFD"
[display.pfd.geometry]
x = 0.031
w = 0.7  # measured twice

[ocr]
# tuned on 3 May
sharpen_ladder = [
  [0.0, 0.0],
  [1.2, 1.4]
]
screens_file = "gone.toml"

# [radios] below: drawn by hand
[radios.pfd]
com = {x = 0.77, y = 0.012, w = 0.11, h = 0.088} # com

[[screen]]
name = "not a setting"
"""


def _written_by_tomli_w() -> str:
    """What every update used to leave behind: no comments, one key to a line."""
    import tomli_w

    document = _example()
    document["radios"] = {"pfd": {"com": {"x": 0.77, "y": 0.012, "w": 0.11, "h": 0.088}}}
    document["app"]["loop_hz"] = 5.0
    del document["color"]["radio_ratio"]
    return tomli_w.dumps(document)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("text", [
    EXAMPLE.read_text(encoding="utf-8"), _written_by_tomli_w(), HAND_WRITTEN,
], ids=["example", "tomli_w", "by hand"])
def test_an_update_keeps_every_comment_and_every_value(tmp_path, text, newline):
    path = tmp_path / "config.toml"
    raw = text.replace("\n", newline).encode("utf-8")
    path.write_bytes(raw)
    expected, _changes = configmigrate.reconcile(tomllib.loads(text), _example())
    expected["ocr"]["labels_file"] = "labels.txt"

    assert main(["migrate-config", "-c", str(path)]) == 0

    written = path.read_bytes()
    after = written.decode("utf-8").replace("\r\n", "\n")
    assert tomllib.loads(after) == expected
    for comment in [line[line.index("#"):] for line in text.split("\n") if "#" in line]:
        assert comment in after
    assert written.count(b"\r\n") == (written.count(b"\n") if newline == "\r\n" else 0)
    assert (tmp_path / "config.toml.bak").read_bytes() == raw, "the file as the user left it"

    assert main(["migrate-config", "-c", str(path)]) == 0
    assert path.read_bytes() == written, "and a second run has nothing to do"


def test_a_setting_is_added_to_its_own_table_not_under_the_next_ones_heading(tmp_path):
    """[ocr] is followed by the comments that introduce [color]."""
    path = tmp_path / "config.toml"
    path.write_bytes(EXAMPLE.read_bytes())
    assert main(["migrate-config", "-c", str(path)]) == 0
    lines = path.read_text(encoding="utf-8").splitlines()
    at = lines.index('labels_file = "labels.txt"')
    assert lines[at - 1].split("=")[0].strip() == "blank_contrast"


def test_nothing_is_written_and_no_backup_made_when_there_is_nothing_to_change(tmp_path, capsys):
    path = tmp_path / "config.toml"
    path.write_text(HAND_WRITTEN, encoding="utf-8")
    main(["migrate-config", "-c", str(path)])
    (tmp_path / "config.toml.bak").unlink()
    capsys.readouterr()
    main(["migrate-config", "-c", str(path)])
    assert not (tmp_path / "config.toml.bak").exists()
    assert "already up to date" in capsys.readouterr().out


def test_the_update_says_so_when_only_the_vocabulary_setting_is_new(tmp_path, capsys):
    """It said "already up to date" and then rewrote the file."""
    path = tmp_path / "config.toml"
    path.write_bytes(EXAMPLE.read_bytes())
    main(["migrate-config", "-c", str(path)])
    out = capsys.readouterr().out
    assert f"updated {path}; the previous version is config.toml.bak" in out
    assert f"{path} is already up to date" not in out
