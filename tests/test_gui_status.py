"""What the window says about the running daemon, from the daemon's own lines.

No Tk. Every line fed in here is produced by the real code that logs it in
``run`` -- a CaptureMonitor through a whole session, a ProfileTracker through
several aircraft, a RadioBoard through a few frames -- laid out with main's
real log format, by the helpers ``test_gui_logparse.py`` already uses to pin
the parsers. A sample typed in here would record what the lines looked like
once.
"""

import logging

from test_gui_logparse import _logged, _monitor_log_lines, _profile_log_lines, _reading

from glasslinkxp.gui import status
from glasslinkxp.profiles import AircraftIdentity as A


def _fed(lines):
    current = status.DaemonStatus()
    current.start()
    seen = []
    for line in lines:
        current.feed(line)
        seen.append(current.state_line())
    return current, seen


def test_a_whole_capture_session_reads_as_it_happened():
    current, seen = _fed(_monitor_log_lines())
    assert seen == [
        "Waiting for X-Plane",
        "X-Plane found",
        "Running",                          # pfd captured
        "Waiting for the MFD window",       # mfd not found
        "Running",                          # mfd captured
        "Waiting for the PFD window",       # pfd lost
        "Waiting for the MFD and PFD windows",  # mfd lost too
        "Waiting for X-Plane",              # and X-Plane gone
    ]
    assert current.level == status.WAITING


def test_each_state_has_the_level_the_icon_is_coloured_by():
    lines = _monitor_log_lines()
    current = status.DaemonStatus()
    assert current.level == status.STOPPED
    current.start()
    levels = []
    for line in lines:
        current.feed(line)
        levels.append(current.level)
    assert levels == [status.WAITING, status.RUNNING, status.RUNNING, status.WARNING,
                      status.RUNNING, status.WARNING, status.WARNING, status.WAITING]


def _starved_lines():
    """main.py's own two lines about a display delivering no frames."""
    from glasslinkxp import main as main_module

    def starve():
        main_module.LOG.warning("no frames from %s after %.0fs. The window must exist and be "
                                "visible.", "mfd", 4.0)
        main_module.LOG.info("%s is delivering frames again", "mfd")

    return _logged("glasslinkxp", logging.INFO, starve)


def test_a_starved_display_is_a_warning_until_frames_come_back():
    starved, recovered = _starved_lines()
    current = status.DaemonStatus()
    current.start()
    assert current.feed(starved) is True
    assert current.state_line() == "No frames from MFD"
    assert current.level == status.WARNING
    current.feed(recovered)
    assert current.state_line() == "Running"


def test_a_label_row_counts_as_frames_arriving():
    starved, _ = _starved_lines()
    current = status.DaemonStatus()
    current.start()
    current.feed(starved)
    assert current.saw_frames("mfd") is True
    assert current.saw_frames("mfd") is False, "nothing more changed"
    assert current.state_line() == "Running"


def test_the_aircraft_is_described_from_the_trackers_own_lines(tmp_path):
    lines = _profile_log_lines(tmp_path, [
        A("E55P", "Phenom300.acf"),
        A("SR22", "Cirrus SR22 (G1000).acf"),
        None,
    ])
    current = status.DaemonStatus()
    current.start()
    current.feed(lines[0])
    assert current.aircraft_text({"phenom300": "Embraer Phenom 300"}) == "Embraer Phenom 300"
    assert current.aircraft_text() == "phenom300", "a profile not listed yet"
    assert current.unprofiled() is None
    assert current.aircraft_short() == "E55P (phenom300)"
    current.feed(lines[1])
    assert current.aircraft_text() == "SR22 · Cirrus SR22 (G1000).acf"
    assert current.unprofiled().acf == "Cirrus SR22 (G1000).acf"
    assert current.aircraft_short() == "SR22"
    current.feed(lines[2])
    assert current.aircraft_text() == ""
    assert current.unprofiled() is None
    assert current.aircraft_short() == ""


def test_a_tie_is_not_an_aircraft_without_a_profile(tmp_path):
    (line,) = _profile_log_lines(tmp_path, [A("E55P", "Phenom300.acf")],
                                 profile_keys=("phenom-a", "phenom-b"))
    current = status.DaemonStatus()
    current.start()
    current.feed(line)
    assert current.aircraft_text() == "E55P · Phenom300.acf"
    assert current.unprofiled() is None, "adding a third would not help"


def test_the_radio_rows_come_from_the_boards_own_lines():
    from glasslinkxp import radios

    board = radios.RadioBoard()
    lines = _logged("glasslinkxp.radios", logging.INFO, lambda: [
        board.update([_reading("pfd", "com", 1), _reading("mfd", "nav", 2)]),
        board.update([_reading("mfd", "nav", 2)]),
    ])
    current = status.DaemonStatus()
    current.start()
    for line in lines[:2]:
        current.feed(line)
    assert current.radio_short() == "COM1 NAV2"
    assert current.radio_text() == "COM 1 · NAV 2"
    current.feed(lines[2])              # COM goes unknown
    assert current.radio_short() == "COM? NAV2"
    assert current.radio_text() == "COM not clear · NAV 2"


def test_waiting_for_x_plane_keeps_old_news_out_of_the_short_forms(tmp_path):
    (profile,) = _profile_log_lines(tmp_path, [A("E55P", "Phenom300.acf")])
    from glasslinkxp import radios

    board = radios.RadioBoard()
    (radio,) = _logged("glasslinkxp.radios", logging.INFO,
                       lambda: board.update([_reading("pfd", "com", 1)]))
    current = status.DaemonStatus()
    current.start()
    current.feed(profile)
    current.feed(radio)
    assert current.aircraft_short() and current.radio_short()
    assert current.feed(_monitor_log_lines()[0]) is True   # waiting for X-Plane
    assert current.aircraft_short() == "" and current.radio_short() == ""
    # And the long form too: the radio rows were read off windows that went
    # with the sim, so they are forgotten, not merely hidden.
    assert current.radio_text() == ""
    assert current.radios == {}


def test_nothing_outlives_the_run_that_said_it(tmp_path):
    (profile,) = _profile_log_lines(tmp_path, [A("E55P", "Phenom300.acf")])
    current, _ = _fed(_monitor_log_lines()[:3])
    current.feed(profile)
    current.stop()
    assert current.state_line() == "Stopped"
    assert (current.aircraft_text(), current.radio_text()) == ("", "")
    current.start()
    assert current.state_line() == "Running"
    assert current.aircraft_text() == ""


def test_lines_that_say_nothing_about_the_state_change_nothing():
    current = status.DaemonStatus()
    current.start()
    for line in ("18:04:11 INFO    glasslinkxp: [pfd] 1:INSET | 2:-",
                 "18:04:11 INFO    glasslinkxp: publishing to websocket", ""):
        assert current.feed(line) is False
    assert current.state_line() == "Running"
