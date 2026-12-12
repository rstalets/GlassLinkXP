"""Identifying a softkey page from its confident labels."""

import tomllib

import pytest

from glasslinkxp.screens import Screen, ScreenError, ScreenLibrary, Tier, parse_screens

XPDR = Screen(
    name="xpdr-code",
    display="pfd",
    match={9: "IDENT", 10: "BKSP", 11: "BACK"},
    labels={1: "0", 2: "1", 3: "2"},
)

#: The live reading this feature was built for: cell 1 wrong at 54%.
LIVE_LABELS = {1: "2", 2: "1", 3: "2", 4: "3", 5: "4", 6: "5", 7: "6", 8: "7",
               9: "IDENT", 10: "BKSP", 11: "BACK", 12: ""}
LIVE_CONF = {1: 54.0, 2: 91.0, 3: 96.0, 4: 96.0, 5: 91.0, 6: 96.0, 7: 89.0, 8: 22.0,
             9: 89.0, 10: 92.0, 11: 95.0, 12: 0.0}


def test_identifies_the_page_from_its_match_cells():
    library = ScreenLibrary([XPDR])
    assert library.identify("pfd", LIVE_LABELS, LIVE_CONF, 85.0) is XPDR


def test_does_not_identify_a_page_from_a_shaky_match_cell():
    """An identification built on a guess propagates that guess everywhere."""
    confidences = {**LIVE_CONF, 9: 40.0}
    assert ScreenLibrary([XPDR]).identify("pfd", LIVE_LABELS, confidences, 85.0) is None


def test_does_not_identify_a_page_when_a_match_cell_reads_differently():
    labels = {**LIVE_LABELS, 10: "NRST"}
    assert ScreenLibrary([XPDR]).identify("pfd", labels, LIVE_CONF, 85.0) is None


def test_does_not_apply_a_page_belonging_to_another_display():
    assert ScreenLibrary([XPDR]).identify("mfd", LIVE_LABELS, LIVE_CONF, 85.0) is None


def test_the_more_specific_page_wins():
    loose = Screen(name="loose", display="pfd", match={9: "IDENT"}, labels={1: "X"})
    library = ScreenLibrary([loose, XPDR])
    assert library.identify("pfd", LIVE_LABELS, LIVE_CONF, 85.0) is XPDR


def test_an_equally_specific_tie_applies_neither():
    """Guessing between two pages would silently corrupt a whole strip."""
    twin = Screen(name="twin", display="pfd", match=dict(XPDR.match), labels={1: "9"})
    assert ScreenLibrary([twin, XPDR]).identify("pfd", LIVE_LABELS, LIVE_CONF, 85.0) is None


def test_empty_library_identifies_nothing():
    assert ScreenLibrary().identify("pfd", LIVE_LABELS, LIVE_CONF, 85.0) is None


# -- tiers: the order pages are searched in ----------------------------------


def _tiers(*tiers):
    return ScreenLibrary.from_tiers([Tier(name, tuple(pages)) for name, pages in tiers])


def test_a_later_tier_is_searched_only_when_an_earlier_one_has_no_match():
    own = Screen(name="own", display="pfd", match={9: "IDENT"}, labels={1: "X"})
    both = _tiers(("first", [own]), ("second", [XPDR]))
    assert both.identify("pfd", LIVE_LABELS, LIVE_CONF, 85.0) is own, \
        "the second is the more specific page, and is not asked"
    assert both.identify("pfd", LIVE_LABELS, {**LIVE_CONF, 9: 40.0}, 85.0) is None
    missed = _tiers(("first", [Screen("own", "pfd", {9: "NRST"})]), ("second", [XPDR]))
    assert missed.identify("pfd", LIVE_LABELS, LIVE_CONF, 85.0) is XPDR


def test_a_tie_stops_the_search():
    a = Screen(name="a", display="pfd", match={9: "IDENT"})
    b = Screen(name="b", display="pfd", match={10: "BKSP"})
    assert _tiers(("first", [a, b]), ("second", [XPDR])).identify(
        "pfd", LIVE_LABELS, LIVE_CONF, 85.0) is None


def test_an_empty_tier_is_passed_over():
    assert _tiers(("first", []), ("second", [XPDR])).identify(
        "pfd", LIVE_LABELS, LIVE_CONF, 85.0) is XPDR


def test_a_page_knows_which_tier_it_came_from():
    """By identity: the same page written in both files is two pages."""
    from dataclasses import replace

    twin = replace(XPDR)
    both = _tiers(("profile 'sr22'", [twin]), ("default profile", [XPDR]))
    assert both.tier_of(twin) == "profile 'sr22'"
    assert both.tier_of(XPDR) == "default profile"
    assert both.screens == [twin, XPDR] and len(both) == 2
    assert ScreenLibrary([XPDR]).tier_of(XPDR) == "", "one unnamed list has no tier to name"


# -- loading ---------------------------------------------------------------


def _parse(text):
    return parse_screens(tomllib.loads(text), "p.toml")


def test_loads_a_definition():
    text = ("""
[[screen]]
name = "xpdr-code"
display = "pfd"
match = { 9 = "IDENT", 10 = "BKSP" }
labels = { 1 = "0", 2 = "1" }
""")
    screens = _parse(text)
    assert len(screens) == 1
    assert screens[0].match == {9: "IDENT", 10: "BKSP"}
    assert screens[0].labels == {1: "0", 2: "1"}


def test_labels_are_upper_cased_so_config_casing_does_not_matter():
    text = ("""
[[screen]]
name = "x"
display = "pfd"
match = { 9 = "ident" }
labels = { 1 = "back" }
""")
    screens = _parse(text)
    assert screens[0].match[9] == "IDENT"
    assert screens[0].labels[1] == "BACK"


def test_a_page_with_no_match_cells_is_rejected():
    """It would match every strip and overwrite all of them."""
    text = ("""
[[screen]]
name = "greedy"
display = "pfd"
labels = { 1 = "0" }
""")
    with pytest.raises(ScreenError, match="no match cells"):
        _parse(text)


def test_a_page_without_a_name_is_rejected():
    text = ('[[screen]]\ndisplay = "pfd"\nmatch = { 9 = "IDENT" }\n')
    with pytest.raises(ScreenError, match="needs a name"):
        _parse(text)


def test_a_non_numeric_cell_is_rejected():
    text = ("""
[[screen]]
name = "x"
display = "pfd"
match = { nine = "IDENT" }
""")
    with pytest.raises(ScreenError, match="not a cell number"):
        _parse(text)


def test_the_shipped_default_pages_load_and_find_the_live_keypad():
    from glasslinkxp.config import PACKAGE_DIR
    from glasslinkxp.profiles import default_library

    library = default_library(PACKAGE_DIR.parent / "profiles")
    page = library.identify("pfd", LIVE_LABELS, LIVE_CONF, 85.0)
    assert page is not None and page.name == "xpdr-code"


# -- recording a page: which cells identify it -----------------------------------
#
# The cells are the live SR22 readings these rules were written against.

def test_the_shipped_options_page_puts_brg1_right():
    """Live, in three aircraft, BRG1 reads as BRGL at 78% and snaps to BRG2, so
    both bearing keys said BRG2. The page they are on says which is which."""
    from pathlib import Path

    from glasslinkxp.profiles import default_library

    shipped = default_library(Path(__file__).resolve().parents[1] / "src" / "profiles")
    read = {1: "SYN VIS", 2: "DFLTS", 3: "WIND", 4: "DME", 5: "BRG2", 7: "BRG2",
            9: "ALT UNIT", 10: "STD BARO", 11: "BACK"}
    sure = {1: 95, 2: 92, 3: 91, 4: 84, 5: 78, 7: 93, 9: 95, 10: 91, 11: 96}
    page = shipped.identify("pfd", read, sure, floor=85)
    assert page is not None and page.name == "pfd-options"
    assert page.labels[5] == "BRG1" and page.labels[7] == "BRG2"


def _cell(index, text, confidence, background=0, match_score=1.0):
    from glasslinkxp.ocr import CellResult

    return CellResult(index=index - 1, text=text, raw=text, confidence=confidence,
                      match_score=match_score, background=background, blank=not text)


#: The SR22's main PFD page as it read live: CDI the shaky cell, XPDR just over
#: the 85% floor, WARNING on red in cell 12.
SR22_PFD = [
    _cell(1, "", 0.0), _cell(2, "INSET", 96.0), _cell(3, "", 0.0), _cell(4, "PFD", 95.0),
    _cell(5, "", 0.0), _cell(6, "CDI", 51.0), _cell(7, "ADF/DME", 86.0),
    _cell(8, "XPDR", 86.0), _cell(9, "IDENT", 94.0), _cell(10, "TMR/REF", 88.0),
    _cell(11, "NRST", 87.0), _cell(12, "WARNING", 96.0, background=3),
]


def test_a_recorded_page_is_matched_on_its_few_most_confident_cells():
    """Not every confident cell: each one in `match` must read confidently on
    the same frame, and with all eight the page was lost whenever XPDR (86%)
    dipped under the floor -- on the frames lookup is there for."""
    from glasslinkxp.screens import MATCH_CELLS, choose_match_cells

    match = choose_match_cells(SR22_PFD, 85.0)
    assert len(match) == MATCH_CELLS
    assert match == {2: "INSET", 4: "PFD", 9: "IDENT"}


def test_a_highlighted_or_annunciating_key_never_identifies_a_page():
    """The transponder's active mode is drawn on white, WARNING on red: the
    label is the page's but the highlight is the aircraft's state."""
    from glasslinkxp.screens import choose_match_cells

    xpdr = [_cell(3, "STBY", 91.0), _cell(4, "ON", 99.0, background=1),
            _cell(5, "ALT", 98.0), _cell(12, "WARNING", 99.0, background=3)]
    assert choose_match_cells(xpdr, 85.0) == {3: "STBY", 5: "ALT"}


def test_a_known_label_outranks_a_more_confident_raw_reading():
    """A label the vocabulary knows still identifies the page when it reads a
    little off, because the reading snaps to it; a raw one has to be exact."""
    from glasslinkxp.screens import choose_match_cells

    cells = [_cell(1, "ENGINE", 90.0), _cell(2, "ANTI-ICE", 96.0, match_score=0.0),
             _cell(6, "ASSIST", 95.0, match_score=0.0), _cell(11, "FUEL", 91.0)]
    assert choose_match_cells(cells, 85.0, count=2) == {1: "ENGINE", 11: "FUEL"}


def test_a_key_another_page_has_in_the_same_cell_is_passed_over():
    """BACK reads best on the transponder page and is on the keypad's too, so
    it says nothing about which of the two is showing."""
    from glasslinkxp.screens import choose_match_cells

    keypad = Screen(name="xpdr-code", display="pfd", match={10: "BKSP"},
                    labels={9: "IDENT", 10: "BKSP", 11: "BACK"})
    xpdr = [_cell(7, "VFR", 96.0), _cell(8, "CODE", 91.0), _cell(9, "IDENT", 93.0),
            _cell(11, "BACK", 97.0)]
    assert choose_match_cells(xpdr, 85.0, others=[keypad]) == {7: "VFR", 8: "CODE"}


def test_the_declutter_key_is_passed_over_because_its_label_steps():
    """The stock MFD's top level: DCLTR read at 90% and becomes DCLTR-1 when
    pressed, which would lose the page."""
    from glasslinkxp.screens import choose_match_cells

    mfd = [_cell(1, "ENGINE", 96.0), _cell(3, "MAP", 95.0), _cell(10, "DCLTR", 99.0)]
    assert choose_match_cells(mfd, 85.0) == {1: "ENGINE", 3: "MAP"}


def test_shared_keys_are_used_when_there_are_not_two_of_its_own():
    from glasslinkxp.screens import choose_match_cells

    other = Screen(name="other", display="pfd", match={11: "BACK"},
                   labels={9: "IDENT", 11: "BACK"})
    cells = [_cell(7, "VFR", 90.0), _cell(9, "IDENT", 93.0), _cell(11, "BACK", 97.0)]
    assert choose_match_cells(cells, 85.0, count=2, others=[other]) == {7: "VFR", 11: "BACK"}


def test_nothing_below_the_floor_or_blank_is_chosen():
    from glasslinkxp.screens import choose_match_cells

    assert choose_match_cells([_cell(6, "CDI", 51.0), _cell(1, "", 0.0)], 85.0) == {}


def test_page_labels_keep_every_key_but_the_annunciation():
    """`labels` is the whole page -- the cells that read badly most of all,
    since those are the ones it corrects -- but not CAUTION/WARNING, which
    are there only while one is active."""
    from glasslinkxp.screens import page_labels

    labels = page_labels(SR22_PFD)
    assert labels[6] == "CDI"
    assert 12 not in labels
    assert set(labels) == {2, 4, 6, 7, 8, 9, 10, 11}
