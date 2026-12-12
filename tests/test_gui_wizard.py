"""What the Monitor page says is wrong, and which page puts it right.

No Tk here: the point of keeping the rules out of the widget is that all of
this is decidable without a display.
"""

from glasslinkxp.gui import logparse, wizard

TITLES = {"pfd": "pilot-1000", "mfd": "center-1000"}
VOCABULARY = frozenset({"INSET", "PFD", "OBS", "CDI", "DME", "XPDR", "IDENT", "ENGINE",
                        "MAP", "DCLTR-1"})


def _states(facts):
    return {check.key: check.state for check in wizard.checks(facts)}


def _detail(facts, key):
    return {check.key: check.detail for check in wizard.checks(facts)}[key]


def _capturing(**extra):
    return wizard.Facts(
        running=True, xplane=logparse.XPLANE_FOUND, titles=TITLES,
        windows={"pfd": logparse.CAPTURING, "mfd": logparse.CAPTURING}, **extra)


def test_every_fix_points_at_a_page_that_exists():
    from glasslinkxp.gui import tabs

    assert {page for page, _words in wizard.FIX.values()} <= {page.key for page in tabs.PAGES}


def test_whatever_can_be_a_problem_has_a_fix():
    missing = wizard.Facts(running=True, xplane=logparse.XPLANE_FOUND, titles=TITLES,
                           windows={"pfd": logparse.WINDOW_LOST, "mfd": logparse.WINDOW_MISSING},
                           rows={"pfd": ("",) * 12})
    found = {check.key for check in wizard.checks(missing) if check.state == wizard.PROBLEM}
    assert found == set(wizard.FIX)
    assert wizard.problem(missing).key == wizard.WINDOWS, "which is why nothing was read"
    assert wizard.problem(_capturing(rows={"pfd": ("INSET",)}, vocabulary=VOCABULARY)) is None
    assert wizard.problem(wizard.Facts()) is None


def test_nothing_is_judged_while_the_daemon_is_not_running():
    assert set(_states(wizard.Facts()).values()) == {wizard.IDLE}


def test_waiting_for_x_plane_waits_and_does_not_blame_the_windows():
    facts = wizard.Facts(running=True, xplane=logparse.XPLANE_WAITING, titles=TITLES)
    states = _states(facts)
    assert states[wizard.XPLANE] == wizard.WAITING
    assert states[wizard.WINDOWS] == wizard.IDLE
    assert "pilot-1000" in _detail(facts, wizard.WINDOWS)


def test_every_window_capturing_is_done_and_named_by_its_title():
    facts = _capturing(aircraft="SR22")
    assert _states(facts)[wizard.WINDOWS] == wizard.DONE
    assert _detail(facts, wizard.WINDOWS) == "pilot-1000 · center-1000"
    assert "SR22" in _detail(facts, wizard.XPLANE)


def test_a_window_that_is_not_there_is_a_problem_named_by_its_title():
    facts = wizard.Facts(running=True, xplane=logparse.XPLANE_FOUND, titles=TITLES,
                         windows={"pfd": logparse.CAPTURING,
                                  "mfd": logparse.WINDOW_MISSING})
    assert _states(facts)[wizard.WINDOWS] == wizard.PROBLEM
    assert "center-1000" in _detail(facts, wizard.WINDOWS)
    assert "pilot-1000" not in _detail(facts, wizard.WINDOWS)


def test_a_window_not_reported_yet_is_still_opening():
    facts = wizard.Facts(running=True, xplane=logparse.XPLANE_FOUND, titles=TITLES,
                         windows={"pfd": logparse.CAPTURING})
    assert _states(facts)[wizard.WINDOWS] == wizard.WAITING


def test_known_labels_mean_the_strip_is_in_the_right_place():
    facts = _capturing(rows={"pfd": ("INSET", "", "PFD", "OBS"), "mfd": ("ENGINE", "MAP")},
                       vocabulary=VOCABULARY)
    assert _states(facts)[wizard.STRIP] == wizard.DONE
    assert _detail(facts, wizard.STRIP) == "5 labels read"


def test_a_strip_that_reads_nothing_is_a_problem():
    """The bezel has no glyphs: a misplaced strip reads every cell blank."""
    facts = _capturing(rows={"pfd": ("",) * 12, "mfd": ("",) * 12}, vocabulary=VOCABULARY)
    assert _states(facts)[wizard.STRIP] == wizard.PROBLEM


def test_mostly_unknown_labels_are_a_problem_and_are_named():
    facts = _capturing(rows={"pfd": ("INSET", "lN5ET", "0B5")}, vocabulary=VOCABULARY)
    assert _states(facts)[wizard.STRIP] == wizard.PROBLEM
    assert "lN5ET" in _detail(facts, wizard.STRIP) and "0B5" in _detail(facts, wizard.STRIP)


def test_a_key_the_vocabulary_lacks_does_not_blame_the_strip():
    """An aircraft's own label, read correctly, among known ones."""
    facts = _capturing(rows={"pfd": ("INSET", "PFD", "DEICE")}, vocabulary=VOCABULARY)
    assert _states(facts)[wizard.STRIP] == wizard.DONE


def test_the_vocabulary_is_matched_without_regard_to_case():
    assert wizard.reading({"pfd": ("dcltr-1",)}, VOCABULARY).unknown == ()


def test_an_unreadable_vocabulary_does_not_turn_the_strip_red():
    facts = _capturing(rows={"pfd": ("ANYTHING",)}, vocabulary=frozenset())
    assert _states(facts)[wizard.STRIP] == wizard.DONE


def test_saved_frames_need_no_x_plane_and_no_windows():
    facts = wizard.Facts(running=True, offline=True, titles=TITLES,
                         rows={"pfd": ("INSET",)}, vocabulary=VOCABULARY)
    states = _states(facts)
    assert states[wizard.XPLANE] == wizard.DONE
    assert states[wizard.WINDOWS] == wizard.DONE
    assert states[wizard.STRIP] == wizard.DONE
