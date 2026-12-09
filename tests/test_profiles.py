"""Aircraft profiles: the file format, and which profile an aircraft selects.

Nothing here talks to X-Plane or runs OCR; ``test_aircraft.py`` covers the
reader and the switching at runtime.
"""

import logging
from pathlib import Path

import pytest

from glasslinkxp.config import from_mapping, load_config, profiles_directory, PACKAGE_DIR
from glasslinkxp.profiles import (
    ACF_MATCH,
    ICAO_MATCH,
    NO_MATCH,
    AircraftIdentity,
    Profile,
    ProfileError,
    load_profile,
    load_profiles,
    screens_for,
    select,
)
from glasslinkxp.screens import Screen

PHENOM = """
[aircraft]
name = "Embraer Phenom 300"
icao = ["E55P"]
acf = ["Phenom"]

[[screen]]
name = "mfd-main"
display = "mfd"
match = { 2 = "MAP", 3 = "DCLTR" }
labels = { 1 = "SYSTEM" }
"""


def write(folder: Path, name: str, text: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


def profile(key="p", icao=(), acf=(), enabled=True, include=False, screens=()):
    return Profile(key=key, path=Path(f"{key}.toml"), name=key, icao=tuple(icao),
                   acf=tuple(acf), enabled=enabled, include_default_screens=include,
                   screens=tuple(screens))


SR22_PAGE = Screen(name="mfd-main", display="mfd", match={2: "MAP", 3: "DCLTR"},
                   labels={1: "ENGINE"})
XPDR_PAGE = Screen(name="xpdr-code", display="pfd", match={9: "IDENT"}, labels={1: "0"})


# -- loading ---------------------------------------------------------------


def test_a_profile_loads_with_the_screens_toml_page_format(tmp_path):
    loaded = load_profile(write(tmp_path, "phenom300.toml", PHENOM))
    assert loaded.key == "phenom300"
    assert loaded.name == "Embraer Phenom 300"
    assert loaded.icao == ("E55P",) and loaded.acf == ("Phenom",)
    assert loaded.enabled and not loaded.include_default_screens
    assert loaded.screens == (
        Screen(name="mfd-main", display="mfd", match={2: "MAP", 3: "DCLTR"},
               labels={1: "SYSTEM"}),
    )


def test_a_single_string_is_accepted_for_a_list(tmp_path):
    text = PHENOM.replace('icao = ["E55P"]', 'icao = "E55P"')
    assert load_profile(write(tmp_path, "p.toml", text)).icao == ("E55P",)


def test_the_name_defaults_to_the_file_name(tmp_path):
    text = PHENOM.replace('name = "Embraer Phenom 300"\n', "")
    assert load_profile(write(tmp_path, "phenom.toml", text)).name == "phenom"


@pytest.mark.parametrize("text,reason", [
    ("[[screen]]\nname='x'\ndisplay='pfd'\nmatch={1='A'}\n", "no [aircraft]"),
    ("[aircraft]\nname='x'\n", "never match"),
    ("[aircraft]\nacf=['']\n", "empty entry"),
    ("[aircraft]\nacf=['  ']\n", "empty entry"),
    ("[aircraft]\nicao=[4]\n", "list of strings"),
    ("[aircraft]\nicao=['A']\nenabled='yes'\n", "true or false"),
    ("[aircraft]\nicao=['A']\n[[screen]]\nname='x'\ndisplay='pfd'\n", "no match cells"),
    ("[aircraft]\nicao=['A']\n[[screen]]\nname='x'\ndisplay='pfd'\nmatch={1='A'}\n"
     "[[screen]]\nname='x'\ndisplay='mfd'\nmatch={1='B'}\n", "more than once"),
    ("[aircraft\nicao=['A']\n", "p.toml"),
])
def test_a_malformed_profile_says_why(tmp_path, text, reason):
    with pytest.raises(ProfileError, match=reason.replace("[", r"\[")):
        load_profile(write(tmp_path, "p.toml", text))


def test_an_unknown_section_is_warned_about_by_name_not_dropped_silently(tmp_path, caplog):
    """A section from a newer version, or a misspelt one, has to say so."""
    # Was [radios] until this version learned to read one; any name it does
    # not read will do.
    text = PHENOM + "\n[transponder]\nmode = 'alt'\n"
    with caplog.at_level(logging.WARNING, logger="glasslinkxp.profiles"):
        loaded = load_profile(write(tmp_path, "p.toml", text))
    assert loaded.screens, "the rest of the file still loads"
    assert "[transponder]" in caplog.text and "p.toml" in caplog.text


def test_an_unknown_aircraft_key_is_warned_about(tmp_path, caplog):
    text = PHENOM.replace('acf = ["Phenom"]', 'acf = ["Phenom"]\nicoa = ["E55P"]')
    with caplog.at_level(logging.WARNING, logger="glasslinkxp.profiles"):
        load_profile(write(tmp_path, "p.toml", text))
    assert "icoa" in caplog.text


def test_a_broken_file_is_skipped_and_the_rest_still_load(tmp_path):
    write(tmp_path, "a-good.toml", PHENOM)
    write(tmp_path, "b-broken.toml", "[aircraft]\n")
    write(tmp_path, "c-good.toml", PHENOM.replace("E55P", "SR22"))
    write(tmp_path, "notes.txt", "not a profile")
    found = load_profiles(tmp_path)
    assert [p.key for p in found.profiles] == ["a-good", "c-good"]
    assert [path.name for path, _ in found.errors] == ["b-broken.toml"]
    assert "b-broken.toml" in found.errors[0][1]


def test_a_missing_folder_is_no_profiles_not_an_error(tmp_path):
    found = load_profiles(tmp_path / "nope")
    assert found.profiles == [] and found.errors == []


# -- matching --------------------------------------------------------------


def test_icao_is_exact_and_ignores_case():
    p = profile(icao=["E55P"])
    assert p.rank(AircraftIdentity(icao="e55p")) == ICAO_MATCH
    assert p.rank(AircraftIdentity(icao=" E55P ")) == ICAO_MATCH
    assert p.rank(AircraftIdentity(icao="E55")) == NO_MATCH
    assert p.rank(AircraftIdentity(icao="E55PX")) == NO_MATCH


def test_acf_is_a_substring_of_the_file_name_ignoring_case():
    p = profile(acf=["phenom"])
    assert p.rank(AircraftIdentity(acf="Embraer_Phenom300.acf")) == ACF_MATCH
    assert p.rank(AircraftIdentity(acf="Cirrus_SR22.acf")) == NO_MATCH


def test_an_acf_match_outranks_an_icao_match():
    generic = profile("sr22", icao=["SR22"])
    g1000 = profile("sr22-g1000", acf=["G1000"])
    identity = AircraftIdentity(icao="SR22", acf="SR22_G1000.acf")
    assert select([generic, g1000], identity).profile is g1000
    assert select([g1000, generic], identity).profile is g1000


def test_two_profiles_at_the_same_rank_select_neither(tmp_path):
    """The same rule as two pages that tie: refuse rather than guess."""
    a = profile("a", icao=["E55P"])
    b = profile("b", icao=["E55P"])
    selection = select([a, b], AircraftIdentity(icao="E55P"))
    assert selection.profile is None
    assert selection.outcome == "ambiguous"
    assert set(selection.tied) == {a, b}
    assert screens_for(selection, [SR22_PAGE]) == [SR22_PAGE], "the default pages apply"


def test_a_tie_below_the_best_rank_does_not_matter():
    a = profile("a", icao=["E55P"])
    b = profile("b", icao=["E55P"])
    c = profile("c", acf=["Phenom"])
    selection = select([a, b, c], AircraftIdentity(icao="E55P", acf="Phenom300.acf"))
    assert selection.profile is c


def test_a_disabled_profile_never_matches():
    p = profile(icao=["E55P"], enabled=False)
    assert select([p], AircraftIdentity(icao="E55P")).outcome == "default"


@pytest.mark.parametrize("identity", [None, AircraftIdentity(), AircraftIdentity("", "")])
def test_an_unknown_aircraft_selects_nothing(identity):
    selection = select([profile(icao=["E55P"])], identity)
    assert selection.profile is None and selection.outcome == "unknown"


def test_an_aircraft_nobody_wrote_a_profile_for_gets_the_default():
    selection = select([profile(icao=["E55P"])], AircraftIdentity(icao="C172"))
    assert selection.outcome == "default"


def test_icao_alone_still_matches_when_the_plugin_cannot_report_the_file_name():
    p = profile(icao=["E55P"], acf=["Phenom"])
    assert select([p], AircraftIdentity(icao="E55P", acf="")).profile is p


# -- which pages apply -----------------------------------------------------


def test_with_no_profile_the_default_pages_apply_unchanged():
    selection = select([], AircraftIdentity(icao="SR22"))
    assert screens_for(selection, [SR22_PAGE, XPDR_PAGE]) == [SR22_PAGE, XPDR_PAGE]


def test_a_profiles_pages_replace_the_default_pages():
    phenom_page = Screen(name="mfd-main", display="mfd", match=SR22_PAGE.match,
                         labels={1: "SYSTEM"})
    p = profile(icao=["E55P"], screens=[phenom_page])
    selection = select([p], AircraftIdentity(icao="E55P"))
    assert screens_for(selection, [SR22_PAGE, XPDR_PAGE]) == [phenom_page]


def test_include_default_screens_adds_them_and_the_profile_wins_a_name_clash():
    phenom_page = Screen(name="mfd-main", display="mfd", match=SR22_PAGE.match,
                         labels={1: "SYSTEM"})
    p = profile(icao=["E55P"], include=True, screens=[phenom_page])
    pages = screens_for(select([p], AircraftIdentity(icao="E55P")), [SR22_PAGE, XPDR_PAGE])
    assert pages == [phenom_page, XPDR_PAGE]


def test_a_profile_with_no_pages_means_no_page_lookup_for_that_aircraft():
    """Replace means replace: an aircraft whose pages are all unknown is safer
    with none than with another aircraft's."""
    p = profile(icao=["E55P"])
    assert screens_for(select([p], AircraftIdentity(icao="E55P")), [SR22_PAGE]) == []


# -- where the folder is ----------------------------------------------------


def test_a_relative_profiles_dir_resolves_against_the_config_file(tmp_path):
    path = tmp_path / "conf" / "config.toml"
    path.parent.mkdir()
    path.write_text('[app]\nprofiles_dir = "my-profiles"\n', encoding="utf-8")
    assert profiles_directory(load_config(path)) == (tmp_path / "conf" / "my-profiles").resolve()


def test_an_absent_profiles_dir_is_profiles_beside_the_config_file(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[app]\nloop_hz = 10.0\n", encoding="utf-8")
    assert profiles_directory(load_config(path)) == (tmp_path / "profiles").resolve()


def test_with_no_config_file_the_profiles_are_beside_the_package():
    """Where config.toml lives, in a checkout and in an install alike."""
    assert profiles_directory(from_mapping({})) == PACKAGE_DIR.parent / "profiles"


def test_an_absolute_profiles_dir_is_left_alone(tmp_path):
    config = from_mapping({"app": {"profiles_dir": str(tmp_path)}}, base_dir=Path("/elsewhere"))
    assert profiles_directory(config) == tmp_path


# ---------------------------------------------------------------------------
# [radios]: where this aircraft's NAV and COM boxes are
# ---------------------------------------------------------------------------

RADIOS = """
[radios.pfd]
com = { x = 0.80, y = 0.02, w = 0.10, h = 0.07 }

[radios.mfd]
nav = { x = 0.05, y = 0.02, w = 0.10, h = 0.07 }
"""


def test_a_profile_reads_its_radio_boxes(tmp_path):
    from glasslinkxp.config import RadioRegion

    loaded = load_profile(write(tmp_path, "p.toml", PHENOM + RADIOS), ["pfd", "mfd"])
    assert loaded.radios == (
        RadioRegion("pfd", "com", 0.80, 0.02, 0.10, 0.07),
        RadioRegion("mfd", "nav", 0.05, 0.02, 0.10, 0.07),
    )
    assert loaded.screens, "and its pages, as before"


def test_no_radios_section_is_none_and_an_empty_one_is_empty(tmp_path):
    """Different answers on purpose: none means "use config.toml's", empty
    means "this aircraft has no boxes to watch"."""
    assert load_profile(write(tmp_path, "a.toml", PHENOM)).radios is None
    assert load_profile(write(tmp_path, "b.toml", PHENOM + "\n[radios]\n")).radios == ()


@pytest.mark.parametrize("bad,complaint", [
    ("[radios.pfd]\ncom = { x = 0.95, y = 0.02, w = 0.10, h = 0.07 }\n", "past the edge"),
    ("[radios.pfd]\nadf = { x = 0.5, y = 0.02, w = 0.10, h = 0.07 }\n", "not a frequency box"),
    ("[radios.hud]\ncom = { x = 0.5, y = 0.02, w = 0.10, h = 0.07 }\n", "no display 'hud'"),
    ("[radios.pfd]\ncom = { x = 0.5, y = 0.02, w = 0.0, h = 0.07 }\n", "no area"),
])
def test_a_bad_radio_box_makes_the_profile_not_load_and_says_why(tmp_path, bad, complaint):
    with pytest.raises(ProfileError) as exc:
        load_profile(write(tmp_path, "p.toml", PHENOM + "\n" + bad), ["pfd", "mfd"])
    assert complaint in str(exc.value) and "p.toml" in str(exc.value)


def test_a_bad_radio_box_skips_that_profile_only(tmp_path):
    write(tmp_path, "a.toml", PHENOM + RADIOS)
    write(tmp_path, "b.toml", PHENOM.replace("E55P", "SR22")
          + "[radios.pfd]\ncom = { x = 2.0, y = 0, w = 0.1, h = 0.1 }\n")
    found = load_profiles(tmp_path, ["pfd", "mfd"])
    assert [p.key for p in found.profiles] == ["a"]
    assert [path.name for path, _ in found.errors] == ["b.toml"]


def test_displays_are_only_checked_when_the_caller_knows_them(tmp_path):
    text = PHENOM + "[radios.copilot]\nnav = { x = 0.1, y = 0.1, w = 0.1, h = 0.1 }\n"
    assert load_profile(write(tmp_path, "p.toml", text)).radios[0].display == "copilot"
    with pytest.raises(ProfileError):
        load_profile(write(tmp_path, "p.toml", text), ["pfd", "mfd"])


def test_radios_follow_the_pages_rule(tmp_path):
    """Replaced by a matching profile that has them; the default otherwise."""
    from glasslinkxp.config import RadioRegion
    from glasslinkxp.profiles import radios_for

    default = (RadioRegion("pfd", "com", 0.7, 0.0, 0.1, 0.1),)
    own = load_profile(write(tmp_path, "own.toml", PHENOM + RADIOS))
    none = load_profile(write(tmp_path, "none.toml", PHENOM.replace("E55P", "SR22")))
    empty = load_profile(write(tmp_path, "empty.toml",
                               PHENOM.replace("E55P", "C172") + "\n[radios]\n"))
    profiles = [own, none, empty]

    def chosen(icao):
        return radios_for(select(profiles, AircraftIdentity(icao=icao)), default)

    assert chosen("E55P") == own.radios
    assert chosen("SR22") == default, "a profile without [radios] uses the default"
    assert chosen("C172") == (), "an empty [radios] replaces the default with none"
    assert chosen("B738") == default, "no match"
    assert radios_for(select(profiles, None), default) == default, "no identity"
    tied = [own, load_profile(write(tmp_path, "twin.toml", PHENOM + RADIOS))]
    assert radios_for(select(tied, AircraftIdentity(icao="E55P")), default) == default
