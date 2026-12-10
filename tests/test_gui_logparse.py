"""The Monitor tab's board reads the daemon's own log lines.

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


# -- the window list -------------------------------------------------------
#
# The Find windows tab reads `list-windows` output, and that parser lived in
# tabs.py with its quotes typed in by hand. WindowInfo.__str__ formats the
# class and title with repr(), which uses double quotes as soon as the string
# contains a single one -- so a window called "Cirrus SR22's PFD" did not
# match, and the user was told "No windows matched" with the line visible in
# the pane above. Tested here the way the label rows are: by formatting a real
# WindowInfo and reading it back, never from a sample typed into the test.


def _window(title="G1000 PFD", class_name="X-System", x=0, y=0):
    from glasslinkxp.capture import WindowInfo

    return WindowInfo(hwnd=0x10F42, title=title, class_name=class_name,
                      width=1288, height=832, pid=1234, x=x, y=y)


def _listed(window):
    """The line `cmd_list_windows` prints for a window, indent and all."""
    return f"  {window}"


def test_a_window_round_trips():
    window = _window()
    parsed = logparse.parse_window(_listed(window))
    assert parsed is not None
    assert parsed.title == window.title
    assert parsed.class_name == window.class_name
    assert parsed.pid == window.pid
    assert parsed.width == window.width
    assert parsed.height == window.height
    assert parsed.size == f"{window.width}x{window.height}"
    assert parsed.hwnd == f"0x{window.hwnd:08X}"


@pytest.mark.parametrize("title", [
    "G1000 PFD",
    "Cirrus SR22's PFD",          # repr switches to double quotes for this one
    'a "quoted" window',
    """both ' and " in one title""",
    "C:\\Users\\pilot\\X-Plane 12",
    "Ünïcöde ✈",
    "trailing spaces   ",
    "",
])
def test_every_kind_of_title_survives_the_round_trip(title):
    window = _window(title=title)
    parsed = logparse.parse_window(_listed(window))
    assert parsed is not None, f"{window} did not parse"
    assert parsed.title == title


@pytest.mark.parametrize("x, y", [
    (0, 0),
    (1920, 0),
    (-1920, 0),        # a monitor placed to the left of the primary one
    (-1920, -180),     # ...and above it, which is the ordinary way to align
    (2560, 1440),      # two monitors of different heights
])
def test_a_windows_position_round_trips(x, y):
    """Including the negative coordinates a second monitor is addressed by.

    Window management reports where it put a window by listing it again, so a
    position the parser drops is a position the Find windows tab cannot show --
    and the monitor most likely to be involved is the second one, whose origin
    is negative for every arrangement that puts it left of or above the primary.
    """
    window = _window(x=x, y=y)
    parsed = logparse.parse_window(_listed(window))
    assert parsed is not None, f"{window} did not parse"
    assert (parsed.x, parsed.y) == (x, y)
    assert parsed.position == f"{x},{y}"


def test_a_class_name_with_a_quote_survives_too():
    window = _window(class_name="X-Plane's window class")
    parsed = logparse.parse_window(_listed(window))
    assert parsed is not None
    assert parsed.class_name == window.class_name


@pytest.mark.parametrize("line", [
    "",
    "12 of 40 visible top-level windows",
    "18:04:11 INFO    glasslinkxp: [pfd] 1:INSET",
    "hwnd=0x1 pid=2 3x4 class='X' title=unquoted",
])
def test_lines_that_are_not_windows_are_ignored(line):
    assert logparse.parse_window(line) is None


# -- the one-shot commands' output -----------------------------------------
#
# The Calibrate, Colours and Pages tabs each read a command's printed output.
# Those parsers used to live in tabs.py with a sample of the format typed into
# a comment beside them, which is how the window-list parser came to disagree
# with the producer for two years' worth of aircraft names. Here they are fed
# from the commands themselves: the tests run the real subcommand over the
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


def test_the_suggested_geometry_is_read_from_calibrate(frames, tmp_path, capsys):
    lines = _run(capsys, ["calibrate", "--image", str(frames / "pfd_menu.png"),
                          "--out", str(tmp_path)])
    suggested = logparse.parse_calibration(lines)

    assert "pfd" in suggested, "\n".join(lines)
    for key in logparse.DETECTED_KEYS:
        assert 0.0 <= suggested["pfd"][key] <= 1.0


def test_a_display_whose_strip_was_not_found_is_not_suggested():
    """calibrate prints a sentence instead of numbers, and a button offering
    to apply nothing is worse than a button that stays off."""
    assert logparse.parse_calibration([
        "[pfd] frame 1288x832 source=image:x.png",
        "  auto-detect: no dark softkey band found; set the geometry by hand",
    ]) == {}


def test_the_colour_table_is_read_from_dump_colors(frames, capsys):
    lines = _run(capsys, ["dump-colors", "--image", str(frames / "alerts.png")])
    rows = logparse.parse_colors(lines)

    assert len(rows) == 24, "\n".join(lines)  # both displays, twelve cells each
    assert {row.display for row in rows} == {"pfd", "mfd"}
    assert [row.cell for row in rows[:12]] == list(range(1, 13))
    for row in rows:
        assert row.name in BACKGROUND_NAMES.values()
        assert row.background in BACKGROUND_NAMES
        assert len(row.bgr) == 3 and len(row.hsv) == 3


def test_the_colours_read_back_are_the_ones_the_command_measured(frames, tmp_path, capsys):
    """The JSON the command writes for a bug report is the same measurement,
    so the two have to agree cell for cell."""
    import json

    out = tmp_path / "colors.json"
    lines = _run(capsys, ["dump-colors", "--image", str(frames / "alerts.png"),
                          "--json", str(out)])
    rows = logparse.parse_colors(lines)
    records = json.loads(out.read_text(encoding="utf-8"))

    assert len(rows) == len(records)
    for row, record in zip(rows, records):
        assert (row.display, row.cell) == (record["display"], record["cell"])
        assert list(row.bgr) == record["bgr"]
        assert list(row.hsv) == record["hsv"]
        assert row.background == record["background"]
        assert row.name == record["name"]


def test_the_screen_block_is_read_from_screen_template(frames, capsys):
    import tomllib

    lines = _run(capsys, ["screen-template", "--image", str(frames / "xpdr.png"),
                          "--display", "pfd", "--name", "xpdr-code"])
    block = logparse.parse_screen_block(lines)

    assert block, "\n".join(lines)
    assert block[0].strip() == "[[screen]]"
    assert block[-1].strip(), "trailing blank lines belong to the file, not the block"
    # What the Pages tab appends has to be a page the daemon can read back.
    parsed = tomllib.loads("\n".join(block))
    assert parsed["screen"][0]["name"] == "xpdr-code"
    assert parsed["screen"][0]["display"] == "pfd"
    # A few keys identify the page and the rest are labels: a recorded page
    # matched on every confident key goes unfound whenever one of them dips.
    from glasslinkxp.screens import MATCH_CELLS

    match, labels = parsed["screen"][0]["match"], parsed["screen"][0]["labels"]
    assert 1 <= len(match) <= MATCH_CELLS
    assert set(labels) > set(match)


def test_output_with_no_block_in_it_gives_nothing():
    assert logparse.parse_screen_block(["reading pfd...", "nothing to say"]) == []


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
    tracker = ProfileTracker([Pipeline()], None, folder, reader=reader, clock=lambda: now[0])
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


def test_the_minus_v_radio_line_is_read_back_from_a_real_pipeline(reader):
    import logging

    from glasslinkxp import synth
    from glasslinkxp.config import from_mapping
    from glasslinkxp.pipeline import DisplayPipeline

    config = from_mapping({"radios": synth.radio_region_tables("pfd")})
    pipeline = DisplayPipeline(config.display("pfd"), reader, config)
    frames = [synth.render_menu("radios", radios={"com": 1, "nav": 2}),
              synth.render_menu("radios", radios={"com": (1, 2), "nav": 0})]
    lines = _logged("glasslinkxp.pipeline", logging.DEBUG,
                    lambda: [pipeline.process(frame) for frame in frames])
    details = [d for d in map(logparse.parse_radio_detail, lines) if d is not None]
    assert [(d.display, d.box, d.row) for d in details] == [
        ("pfd", "nav", 2), ("pfd", "com", 1), ("pfd", "nav", 0), ("pfd", "com", 0),
    ]
    assert details[1].fractions[0] > 0.05 and details[1].fractions[1] == 0.0
    assert details[1].reason == "row 1 is cyan and row 2 is not"
    assert details[3].reason.startswith("both rows have cyan")
    # And the -v line is not mistaken for the INFO one, or the other way round.
    assert all(logparse.parse_radio_line(line) is None for line in lines)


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
    assert logparse.parse_radio_detail(line) is None
