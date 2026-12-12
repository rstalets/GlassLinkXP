"""The Monitor page's board reads the daemon's own log lines.

That coupling is only safe while the two agree, so the round trip is tested
against ``main._format_row`` itself rather than against a copied sample: change
the format and this fails, in the same commit, instead of the board quietly
going blank for a user.
"""

import pytest

from glasslinkxp.color import BACKGROUND_NAMES, BLACK, RED, WHITE, YELLOW
from glasslinkxp.gui import logparse
from glasslinkxp.main import _format_row
from glasslinkxp.ocr import CellResult
from glasslinkxp.pipeline import DisplayResult

LABELS = ["INSET", "", "PFD", "OBS", "CDI", "DME", "XPDR", "IDENT",
          "TMR/REF", "NRST", "ALERTS", "FLIGHT PLAN"]

#: The daemon's own logging format, so the parser is exercised behind the
#: prefix it actually arrives with rather than on a bare message.
PREFIX = "18:04:11 INFO    glasslinkxp: "


def _result(labels=None, backgrounds=None, display="pfd"):
    labels = labels if labels is not None else LABELS
    backgrounds = backgrounds if backgrounds is not None else [BLACK] * len(labels)
    return DisplayResult(
        display=display,
        cells=[CellResult(index=i, text=t, background=b)
               for i, (t, b) in enumerate(zip(labels, backgrounds))],
    )


def test_a_plain_row_round_trips():
    row = logparse.parse_row(PREFIX + _format_row(_result()))
    assert row is not None
    assert row.display == "pfd"
    assert row.labels == tuple(LABELS)
    assert row.backgrounds == (BLACK,) * 12


def test_backgrounds_round_trip():
    backgrounds = [BLACK] * 12
    backgrounds[3] = WHITE
    backgrounds[6] = YELLOW
    backgrounds[11] = RED
    row = logparse.parse_row(PREFIX + _format_row(_result(backgrounds=backgrounds)))
    assert row.backgrounds == tuple(backgrounds)
    assert row.cell(4) == ("OBS", WHITE)
    assert row.cell(12) == ("FLIGHT PLAN", RED)


def test_a_blank_cell_comes_back_as_an_empty_string():
    row = logparse.parse_row(PREFIX + _format_row(_result(labels=[""] * 12)))
    assert row.labels == ("",) * 12


def test_a_shorter_strip_round_trips():
    labels = ["A", "B", "C"]
    row = logparse.parse_row(PREFIX + _format_row(_result(labels=labels)))
    assert row.labels == tuple(labels)


def test_the_mfd_row_is_told_apart_from_the_pfd_row():
    row = logparse.parse_row(PREFIX + _format_row(_result(display="mfd")))
    assert row.display == "mfd"


def test_a_label_with_a_slash_survives():
    labels = ["TMR/REF"] + [""] * 11
    row = logparse.parse_row(PREFIX + _format_row(_result(labels=labels)))
    assert row.labels[0] == "TMR/REF"


@pytest.mark.parametrize("line", [
    "",
    "18:04:11 INFO    glasslinkxp: running at 12.0 Hz, gating=True, publisher=console",
    "18:04:11 WARNING glasslinkxp: loop overran: 190 ms > 83 ms budget",
    "wrote 48 cell PNGs to /tmp/cells",
    "[pfd] not a row at all",
])
def test_lines_that_are_not_rows_are_ignored(line):
    assert logparse.parse_row(line) is None


def test_a_cell_that_reads_as_a_pipe_does_not_stop_the_board():
    """The row is joined with " | ", and splitting on a bare "|" was safe only
    while the OCR whitelist excluded the character. It is the user's to edit
    and the GUI's own settings form offers it -- and "|" is Tesseract's
    commonest confusion for I and 1, so it is the reading most likely to be
    let through by somebody who added the character to get an I."""
    labels = list(LABELS)
    labels[1] = "|"
    labels[5] = "|"
    row = logparse.parse_row(PREFIX + _format_row(_result(labels=labels)))
    assert row is not None
    assert row.labels == tuple(labels)


def test_a_pipe_inside_a_label_is_part_of_the_label():
    """Split on the bare character and "A|B" came back as two half cells; the
    separator the daemon writes is " | ", spaces included."""
    labels = list(LABELS)
    labels[3] = "A|B"
    row = logparse.parse_row(PREFIX + _format_row(_result(labels=labels)))
    assert row is not None
    assert row.labels == tuple(labels)


def test_a_pipe_in_the_middle_of_a_label_keeps_the_row():
    """Ambiguous in the daemon's format, so the row is kept with the odd label
    rather than dropped: a board that stops is the worse of the two."""
    labels = list(LABELS)
    labels[0] = "A | B"
    row = logparse.parse_row(PREFIX + _format_row(_result(labels=labels)))
    assert row is not None
    assert len(row.labels) == 12
    assert row.labels[0] == "A | B"
    assert row.labels[2] == LABELS[2]


def test_a_row_with_a_gap_in_the_numbering_is_refused():
    """Half a board is worse than none -- it would show stale labels as live."""
    assert logparse.parse_row("[pfd] 1:A | 3:B") is None


def test_an_unknown_background_name_falls_back_to_black():
    assert logparse.parse_row("[pfd] 1:A  bg: 1=chartreuse").backgrounds == (BLACK,)


def test_every_background_the_daemon_can_name_is_understood():
    from glasslinkxp.color import BACKGROUND_NAMES

    for value, name in BACKGROUND_NAMES.items():
        assert logparse.BACKGROUND_VALUES[name] == value


@pytest.mark.parametrize("line,expected", [
    ("18:04:11 ERROR   glasslinkxp: nope", "error"),
    ("18:04:11 WARNING glasslinkxp: hmm", "warning"),
    ("18:04:11 INFO    glasslinkxp: fine", "info"),
    ("18:04:11 DEBUG   glasslinkxp: detail", "debug"),
    ("wrote 48 cell PNGs", "plain"),
])
def test_severity_is_read_off_the_line(line, expected):
    assert logparse.classify(line) == expected


def test_a_starving_display_is_noticed():
    line = ("18:04:11 WARNING glasslinkxp: no frames from pfd after 3s. The window must "
            "exist and be rendering")
    assert logparse.parse_health(line) == ("pfd", False)


def test_a_recovering_display_is_noticed():
    assert logparse.parse_health(
        "18:04:11 INFO    glasslinkxp: pfd is delivering frames again"
    ) == ("pfd", True)


def test_an_ordinary_line_says_nothing_about_health():
    assert logparse.parse_health("18:04:11 INFO    glasslinkxp: [pfd] 1:INSET") is None


# -- the one-shot commands' output -----------------------------------------
#
# Fed from the commands themselves: the tests run the real subcommand over the
# synthetic frames and parse exactly what it printed.


@pytest.fixture(scope="module")
def frames(tmp_path_factory):
    from glasslinkxp import synth

    path = tmp_path_factory.mktemp("frames")
    synth.write_menus(path)
    return path


def _run(capsys, argv):
    """Run a real subcommand and hand back the lines it printed."""
    from glasslinkxp.main import main

    assert main(argv) == 0, f"{argv} failed"
    return capsys.readouterr().out.splitlines()


def test_a_page_is_read_from_screen_template(frames, capsys):
    """Its labels, the keys it proposes, and the ones to check -- which are
    the labels it read below the floor, none of them proposed."""
    from glasslinkxp.config import OcrConfig
    from glasslinkxp.screens import MATCH_CELLS

    lines = _run(capsys, ["screen-template", "--image", str(frames / "xpdr.png"),
                          "--display", "pfd", "--name", "xpdr-code"])
    page = logparse.parse_page(lines)

    assert page is not None, "\n".join(lines)
    assert page.labels[12] == "BACK"
    assert 1 <= len(page.match) <= MATCH_CELLS
    assert page.match < set(page.labels)
    assert not page.match & set(page.shaky)
    assert len(page.shaky) == sum("cell " in line and " at " in line for line in lines)
    assert all(sure < OcrConfig().screen_match_confidence for sure in page.shaky.values())


def test_a_page_with_a_shaky_key_says_which(frames, capsys, tmp_path):
    """The floor put above what OCR reports, so that every key is in doubt."""
    config = tmp_path / "config.toml"
    config.write_text("[ocr]\nscreen_match_confidence = 100.0\n", encoding="utf-8")
    lines = _run(capsys, ["-c", str(config), "screen-template", "--image",
                          str(frames / "pfd_menu.png"), "--display", "pfd", "--name", "x"])
    page = logparse.parse_page(lines)
    assert page.shaky and set(page.shaky) >= set(page.labels) - page.match


def test_a_log_line_in_the_middle_of_a_page_does_no_harm(frames, capsys):
    lines = _run(capsys, ["screen-template", "--image", str(frames / "xpdr.png"),
                          "--display", "pfd", "--name", "xpdr-code"])
    noisy = [part for line in lines for part in (line, PREFIX + "labels = { something }")]
    assert logparse.parse_page(noisy) == logparse.parse_page(lines)


def test_output_with_no_page_in_it_gives_nothing():
    assert logparse.parse_page(["reading pfd...", "nothing to say"]) is None


# -- why a command failed ----------------------------------------------------


def test_the_reason_a_command_failed_is_the_error_it_logged(caplog):
    """Laid out by main's own format, as a child's output arrives."""
    import logging

    from glasslinkxp.main import LOG_DATEFMT, LOG_FORMAT, main

    assert main(["calibrate", "--image", "no-such-file.png", "--out", "nowhere"]) == 2
    formatter = logging.Formatter(LOG_FORMAT, LOG_DATEFMT)
    lines = [formatter.format(record) for record in caplog.records]
    reason = logparse.failure_reason([*lines, PREFIX + "closing"])
    assert reason == "image path does not exist: no-such-file.png"


def test_a_traceback_ends_with_its_reason():
    assert logparse.failure_reason(
        ["Traceback (most recent call last):", '  File "x.py", line 1', "KeyError: 'pfd'", ""]
    ) == "KeyError: 'pfd'"
    assert logparse.failure_reason([]) == ""


# -- the waiting daemon's state lines ------------------------------------------
#
# Produced by running a real CaptureMonitor over a fake desktop through a whole
# session -- no X-Plane, X-Plane found, a window missing then captured, a
# window lost, X-Plane gone -- and laid out with main's own log format. A
# sample typed in here would record what the lines looked like once; this
# records what they look like now.


def _monitor_log_lines(display_keys=("pfd", "mfd")):
    import logging

    # WindowNotFound, not a bare CaptureError: only an absent window is
    # announced with the "not found" line this reads; any other capture
    # failure is a warning with its reason (see monitor.WINDOW_UNCAPTURABLE).
    from glasslinkxp.capture import WindowNotFound
    from glasslinkxp.config import DisplayConfig
    from glasslinkxp.main import LOG_DATEFMT, LOG_FORMAT
    from glasslinkxp.monitor import CaptureMonitor

    class Source:
        def __init__(self):
            self.name, self.window_closed = "fake", False

        def grab(self):
            return None

        def close(self):
            pass

    world = {"xplane": False, "windows": set(), "now": 0.0}
    built = {}

    def open_source(display):
        if display.key not in world["windows"]:
            raise WindowNotFound("not there")
        built[display.key] = Source()
        return built[display.key]

    records = []

    class Keep(logging.Handler):
        def emit(self, record):
            records.append(record)

    handler = Keep(level=logging.INFO)
    logger = logging.getLogger("glasslinkxp.monitor")
    old_level = logger.level
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    try:
        monitor = CaptureMonitor(
            [DisplayConfig(key=k, window_title=k) for k in display_keys],
            open_source=open_source,
            xplane_running=lambda: world["xplane"],
            clock=lambda: world["now"],
            probe_interval=0.0,
        )
        monitor.poll()                                  # waiting for X-Plane
        world["xplane"] = True
        world["windows"] = {display_keys[0]}
        monitor.poll()                                  # found; first captured, second missing
        world["windows"].add(display_keys[1])
        monitor.poll()                                  # second captured
        built[display_keys[0]].window_closed = True
        world["windows"].discard(display_keys[0])
        monitor.poll()                                  # first lost
        world["xplane"] = False
        built[display_keys[1]].window_closed = True
        monitor.poll()                                  # second lost; waiting for X-Plane
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)

    formatter = logging.Formatter(LOG_FORMAT, LOG_DATEFMT)
    return [formatter.format(r) for r in records]


def test_every_state_line_the_monitor_logs_is_read_back():
    S = logparse.CaptureState
    parsed = [logparse.parse_capture_state(line) for line in _monitor_log_lines()]
    assert parsed == [
        S(logparse.XPLANE_WAITING),
        S(logparse.XPLANE_FOUND),
        S(logparse.CAPTURING, "pfd"),
        S(logparse.WINDOW_MISSING, "mfd"),
        S(logparse.CAPTURING, "mfd"),
        S(logparse.WINDOW_LOST, "pfd"),
        S(logparse.WINDOW_LOST, "mfd"),
        S(logparse.XPLANE_WAITING),
    ]


def test_a_display_key_of_any_allowed_shape_survives():
    lines = _monitor_log_lines(("copilot_pfd-2", "mfd.left"))
    displays = {logparse.parse_capture_state(line).display for line in lines}
    assert displays == {None, "copilot_pfd-2", "mfd.left"}


def test_the_line_wgc_logs_as_it_attaches_is_not_a_state_change():
    """WgcCapture logs ``capturing <WindowInfo>``: the same word, a different
    line, and a title can end in anything."""
    from glasslinkxp.capture import WindowInfo

    window = WindowInfo(hwnd=1, title="G1000 PFD capturing", class_name="X-System",
                        width=1280, height=960, pid=1)
    line = f"18:04:11 INFO    glasslinkxp.capture: capturing {window}"
    assert logparse.parse_capture_state(line) is None


@pytest.mark.parametrize("line", [
    PREFIX + "[pfd] 1:INSET     | 2:-",
    PREFIX + "window management: pfd: already -- already 1280x960 at 0,0",
    PREFIX + "no frames from pfd after 3s. The window must exist",
    "",
])
def test_lines_that_are_not_state_changes_are_ignored(line):
    assert logparse.parse_capture_state(line) is None


# ---------------------------------------------------------------------------
# which aircraft profile applies (aircraft.py)
# ---------------------------------------------------------------------------


def _profile_log_lines(tmp_path, identities, profile_keys=("phenom300",)):
    """The lines a real ProfileTracker logs, laid out with main's real format.

    Each identity in turn is what the reader returns; ``None`` stands for
    X-Plane going away. Every profile in ``profile_keys`` matches E55P, so
    two keys make an ambiguous pair.
    """
    import logging

    from glasslinkxp.aircraft import ProfileTracker
    from glasslinkxp.main import LOG_DATEFMT, LOG_FORMAT

    folder = tmp_path / "profiles"
    folder.mkdir(exist_ok=True)
    (folder / "default.toml").write_text("", encoding="utf-8")
    for key in profile_keys:
        (folder / f"{key}.toml").write_text(
            '[aircraft]\nicao = ["E55P"]\nacf = ["Phenom"]\n', encoding="utf-8")

    class Reader:
        identity = None

        def read(self):
            return self.identity

        def reset(self):
            pass

    class Pipeline:
        def use_screens(self, library):
            pass

        def use_radios(self, regions):
            pass

    records = []

    class Keep(logging.Handler):
        def emit(self, record):
            records.append(record)

    reader = Reader()
    now = [0.0]
    tracker = ProfileTracker([Pipeline()], folder, reader=reader, clock=lambda: now[0])
    handler = Keep(level=logging.INFO)
    logger = logging.getLogger("glasslinkxp.aircraft")
    old_level = logger.level
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    try:
        for identity in identities:
            now[0] += 1000.0
            if identity is None:
                tracker.forget()
            else:
                reader.identity = identity
                tracker.poll()
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)

    formatter = logging.Formatter(LOG_FORMAT, LOG_DATEFMT)
    return [formatter.format(r) for r in records if r.name == "glasslinkxp.aircraft"]


def test_every_profile_line_the_tracker_logs_is_read_back(tmp_path):
    from glasslinkxp.profiles import AircraftIdentity as A

    P = logparse.ProfileLine
    lines = _profile_log_lines(tmp_path, [
        A("E55P", "Phenom300.acf"),
        A("SR22", "Cirrus SR22 (G1000).acf"),     # spaces and parentheses in the name
        A("E55P", ""),                             # an old plugin: no file name
        None,                                      # X-Plane quits
        A("", ""),                                 # a sim that reports nothing yet
    ])
    assert [logparse.parse_profile_line(line) for line in lines] == [
        P(logparse.PROFILE_SELECTED, "E55P", "Phenom300.acf", "phenom300"),
        P(logparse.PROFILE_DEFAULT, "SR22", "Cirrus SR22 (G1000).acf"),
        P(logparse.PROFILE_SELECTED, "E55P", "", "phenom300"),
        P(logparse.PROFILE_UNKNOWN),
    ]  # the last identity is no change from "unknown", so it logs nothing


def test_a_profile_key_with_an_apostrophe_survives(tmp_path):
    """Quoted by hand, not with repr, which would switch to double quotes."""
    from glasslinkxp.profiles import AircraftIdentity as A

    (line,) = _profile_log_lines(tmp_path, [A("E55P", "Phenom300.acf")],
                                 profile_keys=("bob's phenom",))
    assert logparse.parse_profile_line(line).profile == "bob's phenom"


def test_an_ambiguous_pair_is_read_back_as_the_default_pages(tmp_path):
    from glasslinkxp.profiles import AircraftIdentity as A

    (line,) = _profile_log_lines(tmp_path, [A("E55P", "Phenom300.acf")],
                                 profile_keys=("phenom-a", "phenom-b"))
    assert "WARNING" in line
    parsed = logparse.parse_profile_line(line)
    assert parsed.outcome == logparse.PROFILE_AMBIGUOUS
    assert parsed.profile is None and parsed.icao == "E55P"
    assert "phenom-a" in parsed.tied and "phenom-b" in parsed.tied


@pytest.mark.parametrize("line", [
    PREFIX + "[pfd] 1:INSET     | 2:-",
    PREFIX + "X-Plane found",
    PREFIX + "3 aircraft profile(s) in C:/profiles",
    PREFIX + "skipping a profile that does not load: aircraft.toml: bad",
    "",
])
def test_lines_that_are_not_profile_changes_are_ignored(line):
    assert logparse.parse_profile_line(line) is None


# ---------------------------------------------------------------------------
# the NAV/COM tuning box
# ---------------------------------------------------------------------------


def _logged(logger_name, level, action):
    """What ``action`` logs on ``logger_name``, laid out by main's real format."""
    import logging

    from glasslinkxp.main import LOG_DATEFMT, LOG_FORMAT

    records = []

    class Keep(logging.Handler):
        def emit(self, record):
            records.append(record)

    logger = logging.getLogger(logger_name)
    handler = Keep(level=level)
    old_level = logger.level
    logger.setLevel(level)
    logger.addHandler(handler)
    try:
        action()
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)
    formatter = logging.Formatter(LOG_FORMAT, LOG_DATEFMT)
    return [formatter.format(r) for r in records if r.name == logger_name]


def _reading(display, box, row):
    from glasslinkxp import radios

    measure = radios.RowMeasure(10, 0)
    return radios.RadioReading(display, box, row, (measure, measure), "test")


def test_every_radio_line_the_board_logs_is_read_back():
    import logging

    from glasslinkxp import radios

    board = radios.RadioBoard()

    def fly():
        board.update([_reading("pfd", "com", 1), _reading("mfd", "nav", 2)])
        board.update([_reading("pfd", "com", 2), _reading("mfd", "nav", 2)])
        board.update([_reading("pfd", "nav", 1)])
        board.update([])

    lines = _logged("glasslinkxp.radios", logging.INFO, fly)
    R = logparse.RadioLine
    assert [logparse.parse_radio_line(line) for line in lines] == [
        R("com", 1, "pfd"), R("nav", 2, "mfd"),
        R("com", 2, "pfd"),
        R("com"), R("nav", 1, "pfd"),
        R("nav"),
    ]


def test_a_display_key_with_dots_and_dashes_survives_the_radio_line():
    import logging

    from glasslinkxp import radios

    board = radios.RadioBoard()
    (line,) = _logged("glasslinkxp.radios", logging.INFO,
                      lambda: board.update([_reading("co-pilot.pfd_2", "com", 2)]))
    assert logparse.parse_radio_line(line) == logparse.RadioLine("com", 2, "co-pilot.pfd_2")


def test_the_radio_dump_is_read_back_from_the_real_command(tmp_path, capsys):
    import cv2
    import tomli_w

    from glasslinkxp import synth
    from glasslinkxp.main import main

    frame = tmp_path / "frame.png"
    cv2.imwrite(str(frame), synth.render_menu("radios", radios={"com": 2, "nav": 0}))
    config = tmp_path / "config.toml"
    # Both displays, so the parser has to keep two headers apart.
    config.write_text(tomli_w.dumps({"radios": {
        **synth.radio_region_tables("pfd"),
        "mfd": {"com": dict(zip("xywh", synth.RADIO_REGIONS["com"]))},
    }}), encoding="utf-8")
    assert main(["-c", str(config), "dump-radios", "--image", str(frame),
                 "--out", str(tmp_path / "out")]) == 0
    dumps = logparse.parse_radio_dump(capsys.readouterr().out.splitlines())
    assert [(d.display, d.box, d.verdict) for d in dumps] == [
        ("pfd", "nav", 0), ("pfd", "com", 2), ("mfd", "com", 2),
    ]
    nav, com, _mfd = dumps
    assert [r.row for r in com.rows] == [1, 2]
    assert com.rows[0].fraction == 0.0 and com.rows[1].fraction > 0.05
    assert com.rows[1].cyan > 0 and com.rows[1].pixels == com.rows[0].pixels
    assert nav.reason.startswith("neither row reaches")
    assert com.crop[0] > 0 and com.crop[1] > 0


def test_a_radio_dump_cut_short_keeps_what_it_measured():
    from glasslinkxp import radios

    header = radios.DUMP_REGION.format(display="pfd", box="com", x=0.1, y=0.2, w=0.3,
                                       h=0.4, cw=12, ch=8)
    row = radios.DUMP_ROW.format(row=1, fraction=0.25, cyan=12, pixels=48, hsv="90 210 205")
    (dump,) = logparse.parse_radio_dump([header, row])
    assert dump.verdict is None
    assert dump.rows == (logparse.RadioDumpRow(1, 0.25, 12, 48, (90, 210, 205)),)
    assert dump.rect == (0.1, 0.2, 0.3, 0.4) and dump.crop == (12, 8)


@pytest.mark.parametrize("line", [
    PREFIX + "radio boxes from the default: com on pfd",
    PREFIX + "radio boxes from profile 'sr22': none configured",
    PREFIX + "[pfd] 1:INSET     | 2:-",
    PREFIX + "radio adf: 1 (pfd)",
    "",
])
def test_lines_that_are_not_radio_answers_are_ignored(line):
    assert logparse.parse_radio_line(line) is None
