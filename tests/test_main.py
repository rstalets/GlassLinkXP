"""CLI smoke tests -- every subcommand that can run without X-Plane."""

import argparse
import json
import logging

import pytest

from glasslinkxp import __version__
from glasslinkxp import main as main_module
from glasslinkxp import synth
from glasslinkxp.color import BLACK, RED, WHITE, YELLOW
from glasslinkxp.config import ConfigError, DisplayConfig, PublishConfig
from glasslinkxp.main import _values, build_parser, main
from glasslinkxp.ocr import CellResult
from glasslinkxp.pipeline import DisplayResult


@pytest.fixture(scope="module")
def frames(tmp_path_factory):
    path = tmp_path_factory.mktemp("frames")
    synth.write_menus(path)
    return path


class RecordingPublisher:
    """Everything one pass of ``run`` hands to a publisher, kept for inspection.

    These tests used to read the JSON file the file publisher wrote, because
    it was the one target that could be observed without X-Plane. What they
    are about, though, is what a full ``run --once`` produces -- capture,
    OCR, colour, naming -- not how it is transmitted, so with that target gone
    they watch the values at the publisher boundary instead.
    """

    name = "recording"

    def __init__(self) -> None:
        self.values: dict[str, object] = {}
        self.closed = False

    def publish(self, values) -> None:
        self.values.update(values)

    def reset(self) -> None:
        self.resets = getattr(self, "resets", 0) + 1

    def close(self) -> None:
        self.closed = True


class OfflineIdentity:
    """Stands in for the aircraft-identity reader: no X-Plane to ask here.

    Autouse, so that no test reaches for localhost:8086 by accident -- a live
    `run` builds a real reader, and these tests fake the desktop, not the
    network. A test that wants an aircraft sets ``identity``.
    """

    identity = None
    instances: list = []

    def __init__(self, config, session=None):
        self.resets = 0
        self.closed = False
        OfflineIdentity.instances.append(self)

    def read(self):
        return OfflineIdentity.identity

    def reset(self):
        self.resets += 1

    def close(self):
        self.closed = True


@pytest.fixture(autouse=True)
def offline_identity(monkeypatch):
    OfflineIdentity.identity = None
    OfflineIdentity.instances = []
    monkeypatch.setattr(main_module, "IdentityReader", OfflineIdentity)
    return OfflineIdentity


@pytest.fixture
def published(monkeypatch):
    recorder = RecordingPublisher()
    monkeypatch.setattr(main_module, "create_publisher", lambda *a, **k: recorder)
    return recorder


def test_synth_writes_frames(tmp_path):
    assert main(["synth", "--out", str(tmp_path)]) == 0
    assert len(list(tmp_path.glob("*.png"))) == len(synth.MENUS)


def test_run_once_publishes_the_labels_it_read(frames, published):
    assert main(["run", "--image", str(frames / "pfd_top.png"), "--once"]) == 0
    assert published.values["glasslinkxp/softkey/pfd/1"] == "INSET"
    assert published.values["glasslinkxp/softkey/mfd/12"] == "ALERTS"
    assert published.values["glasslinkxp/softkey/pfd/2"] == ""
    assert published.closed, "run must close the publisher on the way out"


def test_run_with_console_publisher(frames):
    assert main(["run", "--image", str(frames), "--publisher", "console", "--once"]) == 0


def test_calibrate_writes_pngs(frames, tmp_path, capsys):
    assert main(["calibrate", "--image", str(frames / "inset.png"), "--out", str(tmp_path)]) == 0
    names = {p.name for p in tmp_path.glob("*.png")}
    assert {"pfd_raw.png", "pfd_strip.png", "pfd_overlay.png"} <= names
    assert "suggested TOML" in capsys.readouterr().out


def test_dump_cells_writes_every_cell(frames, tmp_path):
    assert main(["dump-cells", "--image", str(frames / "xpdr.png"), "--out", str(tmp_path)]) == 0
    assert len(list(tmp_path.glob("pfd_*_raw.png"))) == 12
    assert len(list(tmp_path.glob("pfd_*_prep.png"))) == 12


def test_tune_reports_success_when_the_queued_cells_already_read_correctly(frames, tmp_path, capsys):
    """A CLI-level smoke test of the whole truth-file -> search -> report path.

    Uses the synthetic corpus, which this project's own docs say never to
    tune *thresholds* against -- but every cell in it already reads correctly
    under the shipped defaults, so this only exercises the plumbing (loading
    the truth file, reading dump-cells' own output, printing the report), not
    a sharpening value, which is exactly what a synthetic frame is good for.
    """
    cells = tmp_path / "cells"
    assert main(["dump-cells", "--image", str(frames / "xpdr.png"), "--out", str(cells)]) == 0

    truth = tmp_path / "truth.toml"
    truth.write_text(
        f'[[case]]\ndir = "{cells.as_posix()}"\ndisplay = "pfd"\n'
        'expect = { 1 = "STBY", 7 = "IDENT" }\n',
        encoding="utf-8",
    )
    assert main(["tune", "--truth", str(truth)]) == 0
    out = capsys.readouterr().out
    assert "2 labelled cell(s)" in out
    assert "2/2 correct" in out
    assert "nothing to fix" in out
    assert "[tuning_result]" in out


def test_tune_returns_2_for_a_truth_file_that_is_not_there():
    assert main(["tune", "--truth", "/nonexistent/truth.toml"]) == 2


def test_tune_returns_2_for_a_case_with_no_expect(tmp_path):
    truth = tmp_path / "truth.toml"
    truth.write_text('[[case]]\ndir = "cells"\n', encoding="utf-8")
    assert main(["tune", "--truth", str(truth)]) == 2


def test_bench_runs(frames, capsys):
    assert main(["bench", "--image", str(frames / "pfd_menu.png"), "-n", "3"]) == 0
    out = capsys.readouterr().out
    assert "change gating ON" in out and "ocr calls/frame" in out


def test_bad_config_path_returns_2(caplog):
    assert main(["-c", "/nonexistent/config.toml", "run", "--once"]) == 2
    assert "not found" in caplog.text


def test_list_windows_off_windows_returns_2(caplog):
    import sys

    if sys.platform == "win32":  # pragma: no cover
        pytest.skip("this asserts the non-Windows path")
    assert main(["list-windows"]) == 2
    assert "Windows" in caplog.text


def test_missing_image_returns_2():
    assert main(["run", "--image", "/nonexistent/frame.png", "--once"]) == 2


# ---------------------------------------------------------------------------
# background colour and the optional inline text colour
# ---------------------------------------------------------------------------


def _result(cells):
    return DisplayResult(display="pfd", cells=cells)


def test_values_publish_a_label_and_a_colour_per_cell():
    display = DisplayConfig(key="pfd")
    result = _result([
        CellResult(index=0, text="INSET", background=BLACK),
        CellResult(index=1, text="STD BARO", background=WHITE),
        CellResult(index=2, text="CAUTION", background=YELLOW),
        CellResult(index=3, text="WARNING", background=RED),
        CellResult(index=4, text="", background=YELLOW, blank=True),
    ])
    values = _values(display, result)
    assert values["glasslinkxp/softkey/pfd/1"] == "INSET"
    assert values["glasslinkxp/softkey/pfd/1/bg"] == BLACK
    assert values["glasslinkxp/softkey/pfd/2/bg"] == WHITE
    assert values["glasslinkxp/softkey/pfd/3/bg"] == YELLOW
    assert values["glasslinkxp/softkey/pfd/4/bg"] == RED
    # A blank cell publishes an empty label and still reports its colour.
    assert values["glasslinkxp/softkey/pfd/5"] == ""
    assert values["glasslinkxp/softkey/pfd/5/bg"] == YELLOW
    assert all(isinstance(v, int) for k, v in values.items() if k.endswith("/bg"))


def test_labels_go_out_exactly_as_the_sim_draws_them():
    """Nothing is prepended to a label -- no markup, no colour hint.

    What colour to draw the text is the Stream Deck's decision, made from the
    /bg dataref. A daemon that smuggled a prefix into the string would render
    as literal characters on any client that did not expect it.
    """
    display = DisplayConfig(key="pfd")
    result = _result([
        CellResult(index=0, text="STD BARO", background=WHITE),
        CellResult(index=1, text="WARNING", background=RED),
    ])
    values = _values(display, result)
    assert values["glasslinkxp/softkey/pfd/1"] == "STD BARO"
    assert values["glasslinkxp/softkey/pfd/2"] == "WARNING"


def test_the_longest_label_fits_the_default_field_width():
    from glasslinkxp.publish import encode_field

    longest = "FLIGHT PLAN"
    width = PublishConfig().field_width
    assert encode_field(longest, width).rstrip(b"\x00").decode() == longest


def test_run_publishes_the_cell_colours_alongside_the_labels(frames, published):
    assert main(["run", "--image", str(frames / "alerts.png"), "--once"]) == 0
    assert published.values["glasslinkxp/softkey/pfd/5/bg"] == YELLOW
    assert published.values["glasslinkxp/softkey/pfd/6/bg"] == RED
    assert published.values["glasslinkxp/softkey/pfd/9/bg"] == WHITE
    assert published.values["glasslinkxp/softkey/pfd/1/bg"] == BLACK
    assert published.values["glasslinkxp/softkey/pfd/5"] == "CAUTION"


def test_dump_colors_prints_the_measurements(frames, tmp_path, capsys):
    out = tmp_path / "colors.json"
    assert main(["dump-colors", "--image", str(frames / "alerts.png"),
                 "--json", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "yellow" in printed and "red" in printed
    assert "Thresholds in [color]" in printed
    records = json.loads(out.read_text())
    assert len(records) == 24  # both displays, 12 cells each
    yellow = next(r for r in records if r["display"] == "pfd" and r["cell"] == 5)
    assert yellow["name"] == "yellow" and yellow["background"] == YELLOW
    assert len(yellow["bgr"]) == 3 and len(yellow["hsv"]) == 3


def test_gui_opens_the_window(monkeypatch):
    """The subcommand exists and hands the config path to the GUI."""
    seen = {}

    def fake_launch(config_path=None, tray=False):
        seen["path"] = config_path
        return 0

    monkeypatch.setattr("glasslinkxp.gui.launch", fake_launch)
    assert main(["-c", "some/config.toml", "gui"]) == 0
    assert seen["path"] == "some/config.toml"


def test_gui_still_opens_when_the_config_file_is_not_there_yet(monkeypatch, tmp_path):
    """Making that file is one of the things the GUI is for, so a missing one
    is not the error it is for every other subcommand."""
    monkeypatch.setattr("glasslinkxp.gui.launch", lambda config_path=None, tray=False: 0)
    assert main(["-c", str(tmp_path / "not-yet.toml"), "gui"]) == 0


def test_gui_refuses_a_config_file_that_is_broken_rather_than_absent(monkeypatch, tmp_path):
    """A file that exists and is wrong must not be treated as one that is not there.

    The tolerance above was written as `except ConfigError`, which is also
    raised for a TOML syntax error and for every validation failure. So
    `gui -c config.toml` on a file with one bad value opened the window on the
    built-in defaults, said nothing, and the first Save wrote those defaults
    over a file that only needed one number corrected.
    """
    opened = []
    monkeypatch.setattr("glasslinkxp.gui.launch",
                        lambda config_path=None, tray=False: opened.append(config_path) or 0)

    broken = tmp_path / "broken.toml"
    broken.write_text("[color]\nvalue_max = 300\n", encoding="utf-8")
    assert main(["-c", str(broken), "gui"]) == 2

    unparseable = tmp_path / "unparseable.toml"
    unparseable.write_text("[app\nloop_hz =", encoding="utf-8")
    assert main(["-c", str(unparseable), "gui"]) == 2

    assert not opened, "the window must not open on defaults over a real file"


def test_every_other_command_still_refuses_a_missing_config(tmp_path):
    assert main(["-c", str(tmp_path / "nope.toml"), "synth", "--out", str(tmp_path)]) == 2


# -- waiting for X-Plane, and for its windows --------------------------------
#
# The policy -- which display waits, when to look, when to manage -- is
# monitor.CaptureMonitor's and is tested in tests/test_monitor.py. What is
# tested here is the wiring: that `run` actually goes through it, with the
# real loop, signals and `finally` around it.


class _LostSource:
    """A capture whose window has gone, which is what WgcCapture reports."""

    def __init__(self, name="wgc:gone", window_closed=True):
        self.name = name
        self.window_closed = window_closed
        self.closed = False

    def grab(self):
        return None

    def close(self):
        self.closed = True


@pytest.fixture
def signals():
    """`run` installs its own handlers; put pytest's back afterwards."""
    import signal

    saved = {s: signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM)}
    yield
    for number, handler in saved.items():
        signal.signal(number, handler)


@pytest.fixture
def rebuilding(monkeypatch):
    """Window management and source building, both stood in for."""
    # Only the passes and the sources the *monitor* asks for: the run's own
    # opening pass, before the loop, is what --once has always done.
    calls = {"managed": [], "built": []}

    def fake_manage(config, *a, **kw):
        if "sleep" in kw:  # the waiting daemon's manager passes its own
            calls["managed"].append(config)
        from glasslinkxp.windowmgr import Report
        return Report(xplane_running=True)

    real_sources_for = main_module.sources_for

    def fake_sources_for(displays, image):
        if image is not None:
            return real_sources_for(displays, image)
        calls["built"].append([d.key for d in displays])
        return {d.key: _LostSource(name=f"wgc:new-{d.key}", window_closed=False)
                for d in displays}

    monkeypatch.setattr(main_module.windowmgr, "manage_windows", fake_manage)
    monkeypatch.setattr(main_module, "sources_for", fake_sources_for)
    monkeypatch.setattr(main_module, "_xplane_running", lambda config: True)
    return calls


def test_the_run_loop_acts_on_a_closed_window_without_being_asked_to_look(
    rebuilding, monkeypatch, signals
):
    """A lost source is dropped and rebuilt on the path every cycle takes.

    Checked through `main` rather than by reading the loop, because what makes
    this feature work is that the check sits on the path every cycle takes --
    a helper nothing calls would pass every test written about the helper.
    """
    lost = {d: _LostSource(name=f"wgc:{d}") for d in ("pfd", "mfd")}
    monkeypatch.setattr(main_module, "_open_sources", lambda config, image: dict(lost))

    assert main(["run", "--once", "--publisher", "console"]) == 0
    assert rebuilding["built"] == [["pfd"], ["mfd"]], "a dead capture cannot be reconnected"
    assert len(rebuilding["managed"]) == 1, "one management pass for the pair"
    assert all(source.closed for source in lost.values()), "the old ones are released"


def test_a_healthy_source_is_left_alone_by_the_run_loop(rebuilding, monkeypatch, signals):
    monkeypatch.setattr(
        main_module, "_open_sources",
        lambda config, image: {
            d.key: _LostSource(name=f"wgc:{d.key}", window_closed=False)
            for d in config.active_displays
        },
    )

    assert main(["run", "--once", "--publisher", "console"]) == 0
    assert rebuilding["built"] == []
    assert rebuilding["managed"] == []


def test_an_image_run_rebuilds_nothing(rebuilding, frames, published, signals):
    """There is no window behind --image, and no sim to fire commands at."""
    assert main(["run", "--image", str(frames / "pfd_top.png"), "--once"]) == 0
    assert rebuilding["built"] == []
    assert rebuilding["managed"] == []


def test_a_waiting_run_still_refuses_a_machine_that_cannot_capture(caplog):
    """Waiting is for a window that is not there yet, not for one that never can be."""
    import sys

    if sys.platform == "win32":  # pragma: no cover
        pytest.skip("this asserts the non-Windows path")
    assert main(["run", "--publisher", "console"]) == 2
    assert "requires Windows" in caplog.text


class _WindowedImage:
    """A PNG standing in for a pop-out: frames until its window is closed."""

    def __init__(self, path):
        from glasslinkxp.capture import ImageCapture

        self._image = ImageCapture(path)
        self.name = f"fake:{path}"
        self.window_closed = False
        self.closed = False

    def grab(self):
        return None if self.window_closed else self._image.grab()

    def close(self):
        self.closed = True


def test_run_waits_for_xplane_captures_it_and_waits_again_when_it_quits(
    frames, monkeypatch, caplog, signals, offline_identity, tmp_path
):
    """The whole lifecycle through `main`, with only the desktop faked.

    Starts with no X-Plane, finds it on the third look, reads real labels off
    the captured windows and publishes them; then the sim quits, the windows
    close, the daemon says it is waiting again and tells the publisher to
    forget the session -- and a signal ends it through `finally`.

    The aircraft rides along: once X-Plane is found its identity is read and
    its profile selected, and when the sim quits the tracker is told too, so
    the next session starts on the default pages and reads the aircraft
    afresh.
    """
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    (profiles / "phenom300.toml").write_text(
        '[aircraft]\nicao = ["E55P"]\n[[screen]]\nname = "p"\ndisplay = "mfd"\n'
        'match = { 2 = "MAP" }\nlabels = { 1 = "SYSTEM" }\n'
        '[windows]\nmfd = "jet-mfd"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(main_module, "profiles_directory", lambda config: profiles)
    from glasslinkxp.profiles import AircraftIdentity

    offline_identity.identity = AircraftIdentity(icao="E55P", acf="Phenom300.acf")
    import signal

    from glasslinkxp import monitor as monitor_module
    from glasslinkxp.capture import WindowNotFound
    from glasslinkxp.windowmgr import Report

    class World:
        looks = 0
        up = False
        quit = False
        built: list = []
        managed: list = []
        titles: list = []   # what each display's window was looked for by

        def xplane_running(self, config):
            self.looks += 1
            if self.looks == 3 and not self.quit:
                self.up = True
            return self.up

        def sources_for(self, displays, image):
            if not self.up:
                raise WindowNotFound("no window")
            self.titles.extend(d.window_title for d in displays)
            built = {d.key: _WindowedImage(frames / "pfd_top.png") for d in displays}
            self.built.extend(built.values())
            return built

        def quit_xplane(self):
            self.quit, self.up = True, False
            for source in self.built:
                source.window_closed = True

    world = World()

    class Publisher(RecordingPublisher):
        def publish(self, values):
            super().publish(values)
            if values.get("glasslinkxp/softkey/pfd/1") == "INSET" and not world.quit:
                world.quit_xplane()

        def reset(self):
            super().reset()
            signal.raise_signal(signal.SIGINT)

    publisher = Publisher()
    monkeypatch.setattr(main_module, "create_publisher", lambda *a, **k: publisher)
    monkeypatch.setattr(main_module.capture_module, "require_live_capture", lambda: None)
    monkeypatch.setattr(main_module, "_xplane_running", world.xplane_running)
    monkeypatch.setattr(main_module, "sources_for", world.sources_for)
    monkeypatch.setattr(
        main_module.windowmgr, "manage_windows",
        lambda config, **kw: world.managed.append({**kw, "config": config})
        or Report(xplane_running=True),
    )
    monkeypatch.setattr(monitor_module, "PROBE_INTERVAL", 0.0)

    with caplog.at_level(logging.INFO, logger="glasslinkxp"):
        assert main(["run", "--hz", "500"]) == 0

    messages = [r.getMessage() for r in caplog.records]
    order = [
        "waiting for X-Plane", "X-Plane found", "pfd capturing", "mfd capturing",
        "pfd window lost, waiting", "mfd window lost, waiting", "waiting for X-Plane",
    ]
    state_lines = [m for m in messages if m in order]
    assert state_lines == order
    assert messages.count("waiting for X-Plane") == 2, "once per wait, not once per look"
    assert world.looks >= 3
    assert any(m.startswith("[pfd] 1:INSET") for m in messages)
    assert publisher.values["glasslinkxp/softkey/pfd/1"] == "INSET"
    assert publisher.resets == 1, "the publisher is told the session ended"
    assert publisher.closed, "and the signal still went through finally"
    assert world.built and all(source.closed for source in world.built)
    assert len(world.managed) >= 1 and all("sleep" in kw for kw in world.managed)
    assert world.titles == ["pilot-1000", "jet-mfd"], "the profile's name, from the first look"
    assert all(kw["config"].display("mfd").window_title == "jet-mfd" for kw in world.managed)
    profile_lines = [m for m in messages if m.startswith("aircraft ")]
    assert profile_lines == [
        "aircraft E55P (Phenom300.acf): profile 'phenom300'",
        "aircraft unknown, using the default pages",
    ]
    assert messages.index(profile_lines[0]) > messages.index("X-Plane found"), \
        "nothing is asked of a sim that is not there"
    (reader,) = offline_identity.instances
    assert reader.resets == 1, "the identity reader forgets the session with the publisher"
    assert reader.closed


# ---------------------------------------------------------------------------
# profiles
# ---------------------------------------------------------------------------


@pytest.fixture
def profile_folder(tmp_path):
    folder = tmp_path / "profiles"
    folder.mkdir()
    (folder / "phenom300.toml").write_text(
        '[aircraft]\nname = "Embraer Phenom 300"\nicao = ["E55P"]\nacf = ["Phenom"]\n'
        '[[screen]]\nname = "mfd-main"\ndisplay = "mfd"\nmatch = { 2 = "MAP" }\n'
        'labels = { 1 = "SYSTEM" }\n',
        encoding="utf-8",
    )
    config = tmp_path / "config.toml"
    config.write_text('[app]\nprofiles_dir = "profiles"\n', encoding="utf-8")
    return config, folder


def test_profiles_lists_what_it_found(profile_folder, capsys):
    config, folder = profile_folder
    assert main(["-c", str(config), "profiles"]) == 0
    out = capsys.readouterr().out
    assert str(folder.resolve()) in out
    assert "phenom300: Embraer Phenom 300" in out
    assert "icao E55P" in out and "acf Phenom" in out and "1 page(s)" in out
    assert "no default pages" in out, "this folder has no default.toml, which is not an error"


def test_profiles_lists_the_default_profile_and_the_search_order(profile_folder, capsys):
    config, folder = profile_folder
    (folder / "default.toml").write_text(
        '[[screen]]\nname = "xpdr"\ndisplay = "pfd"\nmatch = { 9 = "IDENT" }\n',
        encoding="utf-8")
    assert main(["-c", str(config), "profiles", "--icao", "E55P"]) == 0
    out = capsys.readouterr().out
    assert "default.toml (the default profile, every aircraft): 1 page(s)" in out
    assert "searched in order: the loaded aircraft's profile, then default.toml" in out
    own, shared = out.index("profile 'phenom300': mfd-main"), out.index("default profile: xpdr")
    assert own < shared

    (folder / "default.toml").write_text("[[screen]\n", encoding="utf-8")
    assert main(["-c", str(config), "profiles"]) == 1, "broken, unlike missing, is a failure"
    assert "the default pages do not load" in capsys.readouterr().out


def test_profiles_says_what_an_aircraft_would_select_in_runs_own_words(profile_folder, capsys):
    from glasslinkxp.gui.logparse import PROFILE_DEFAULT, PROFILE_SELECTED, parse_profile_line

    config, _folder = profile_folder
    assert main(["-c", str(config), "profiles", "--icao", "e55p"]) == 0
    out = capsys.readouterr().out
    line = next(l for l in out.splitlines() if l.startswith("aircraft "))
    assert parse_profile_line(line).outcome == PROFILE_SELECTED
    assert parse_profile_line(line).profile == "phenom300"
    assert "profile 'phenom300': mfd-main" in out

    assert main(["-c", str(config), "profiles", "--acf", "Cirrus_SR22.acf"]) == 0
    line = next(l for l in capsys.readouterr().out.splitlines() if l.startswith("aircraft "))
    assert parse_profile_line(line).outcome == PROFILE_DEFAULT


def test_profiles_exits_1_when_a_file_does_not_load(profile_folder, capsys):
    config, folder = profile_folder
    (folder / "broken.toml").write_text("[aircraft]\n", encoding="utf-8")
    assert main(["-c", str(config), "profiles"]) == 1
    out = capsys.readouterr().out
    assert "not loaded:" in out and "broken.toml" in out
    assert "phenom300" in out, "the good one is still listed"


def test_profiles_live_asks_x_plane(profile_folder, capsys, offline_identity):
    from glasslinkxp.profiles import AircraftIdentity

    config, _folder = profile_folder
    assert main(["-c", str(config), "profiles", "--live"]) == 1
    assert "did not answer" in capsys.readouterr().out
    offline_identity.identity = AircraftIdentity(icao="E55P", acf="Phenom300.acf")
    assert main(["-c", str(config), "profiles", "--live"]) == 0
    assert "aircraft E55P (Phenom300.acf): profile 'phenom300'" in capsys.readouterr().out
    assert all(reader.closed for reader in offline_identity.instances)


def test_dump_cells_writes_the_picture_the_daemon_actually_uses(tmp_path, monkeypatch):
    """The prep image is a diagnostic that gets believed, so it has to be the
    daemon's first variant and not an approximation of it.

    It has been wrong twice. First it used ``preprocess_cell``'s own default
    sharpening, which no shipped ladder rung produces. Then it fell back to
    reading polarity off the binarised ring while the pipeline read it off the
    colour classifier -- so a cell the daemon inverted correctly was dumped
    un-inverted, and the picture said the opposite of the truth. This pins it
    to the real thing rather than to a description of it.
    """
    import cv2

    from glasslinkxp import synth
    from glasslinkxp.color import background_is_light
    from glasslinkxp.config import AppConfig, ColorConfig, DisplayConfig, OcrConfig, StripGeometry
    from glasslinkxp.main import build_parser, cmd_dump_cells
    from glasslinkxp.pipeline import SharpenLadder
    from glasslinkxp.strip import split_cells

    frame_dir = tmp_path / "frames"
    frame_dir.mkdir()
    frame = synth.render_menu("pfd_top")
    cv2.imwrite(str(frame_dir / "pfd.png"), frame)

    display = DisplayConfig(key="pfd", geometry=StripGeometry())
    config = AppConfig(displays=(display,), ocr=OcrConfig(), color=ColorConfig())
    out = tmp_path / "cells"
    args = build_parser().parse_args(
        ["dump-cells", "--out", str(out), "--image", str(frame_dir / "pfd.png")]
    )
    assert cmd_dump_cells(args, config) == 0

    for index, cell in enumerate(split_cells(frame, display.geometry), start=1):
        expected = next(iter(SharpenLadder(
            cell, config.ocr, light_background=background_is_light(cell, config.color)
        )))
        written = cv2.imread(str(out / f"pfd_{index:02d}_prep.png"), cv2.IMREAD_GRAYSCALE)
        assert written is not None, f"cell {index} was not written"
        assert written.shape == expected.shape, f"cell {index} is not the daemon's first variant"
        assert (written == expected).all(), f"cell {index} differs from what run() would OCR"


# ---------------------------------------------------------------------------
# Which build this is, on the first line of every run
# ---------------------------------------------------------------------------

def subcommands() -> list[str]:
    """Every subcommand the parser knows, so a new one is covered by adding it."""
    action = next(
        a for a in build_parser()._actions if isinstance(a, argparse._SubParsersAction)
    )
    return sorted(action.choices)


#: What a subcommand needs on the command line before argparse will accept it.
EXTRA_ARGS = {"tune": ["--truth", "truth.toml"]}


@pytest.mark.parametrize("command", subcommands())
def test_every_command_says_which_build_it_is(command, caplog, monkeypatch):
    """A bug report arrives as a log, and the first thing asked of one is which
    version produced it.

    Config loading is made to fail so this is about the log line and not about
    what each subcommand does: the line still has to be out by then, because
    the failures worth diagnosing include the ones that happen before any
    subcommand runs.
    """
    def refuse(*args, **kwargs):
        raise ConfigError("stopped before the subcommand runs")

    monkeypatch.setattr(main_module, "load_config", refuse)
    with caplog.at_level(logging.INFO, logger="glasslinkxp"):
        assert main([command, *EXTRA_ARGS.get(command, [])]) == 2
    assert f"GlassLinkXP {__version__}: {command}" in caplog.text


def test_the_version_line_is_the_version_file(caplog, frames):
    """Not a constant in the source: the file is what the release stamps."""
    from glasslinkxp.version import VERSION_FILE, read_version

    with caplog.at_level(logging.INFO, logger="glasslinkxp"):
        assert main(["synth", "--out", str(frames)]) == 0
    assert f"GlassLinkXP {read_version(VERSION_FILE)}:" in caplog.text


# ---------------------------------------------------------------------------
# the NAV/COM tuning box
# ---------------------------------------------------------------------------


def _radio_config(tmp_path, display="pfd", extra=""):
    import tomli_w

    path = tmp_path / "config.toml"
    path.write_text(tomli_w.dumps({"radios": synth.radio_region_tables(display)}) + extra,
                    encoding="utf-8")
    return path


def test_run_publishes_which_row_each_box_is_on(frames, published, tmp_path):
    config = _radio_config(tmp_path)
    assert main(["-c", str(config), "run", "--image", str(frames / "radios.png"),
                 "--once"]) == 0
    assert published.values["glasslinkxp/radio/com"] == 1
    assert published.values["glasslinkxp/radio/nav"] == 2
    # Int datarefs: publish.py dispatches on the Python type.
    assert type(published.values["glasslinkxp/radio/com"]) is int
    assert published.values["glasslinkxp/softkey/pfd/1"] == "INSET", "labels as before"


def test_run_with_no_boxes_configured_publishes_unknown(frames, published):
    assert main(["run", "--image", str(frames / "radios.png"), "--once"]) == 0
    assert published.values["glasslinkxp/radio/com"] == 0
    assert published.values["glasslinkxp/radio/nav"] == 0


def test_run_registers_the_radio_datarefs_with_the_publisher(frames, monkeypatch):
    seen = {}

    def capture(config, names):
        seen["names"] = list(names)
        return RecordingPublisher()

    monkeypatch.setattr(main_module, "create_publisher", capture)
    assert main(["run", "--image", str(frames / "pfd_top.png"), "--once"]) == 0
    assert "glasslinkxp/radio/com" in seen["names"]
    assert "glasslinkxp/radio/nav" in seen["names"]


def test_run_logs_the_row_once_in_the_documented_words(frames, tmp_path, caplog):
    config = _radio_config(tmp_path)
    with caplog.at_level(logging.INFO):
        assert main(["-c", str(config), "run", "--image", str(frames / "radios.png"),
                     "--publisher", "console", "--once"]) == 0
    assert "radio com: 1 (pfd)" in caplog.text
    assert "radio nav: 2 (pfd)" in caplog.text


def test_dump_radios_measures_every_box_and_writes_its_pictures(frames, tmp_path, capsys):
    from glasslinkxp.gui import logparse

    config = _radio_config(tmp_path)
    out = tmp_path / "radios"
    assert main(["-c", str(config), "dump-radios", "--image", str(frames / "radios.png"),
                 "--out", str(out)]) == 0
    printed = capsys.readouterr().out
    dumps = logparse.parse_radio_dump(printed.splitlines())
    assert [(d.display, d.box, d.verdict) for d in dumps] == [("pfd", "nav", 2),
                                                              ("pfd", "com", 1)]
    com = dumps[1]
    assert com.rows[0].fraction > 0.05 and com.rows[1].fraction == 0.0
    assert 85 <= com.rows[0].hsv[0] <= 95, "the median hue is the cyan's"
    assert com.rows[1].hsv is None, "white text is not saturated"
    assert com.rect == pytest.approx(synth.RADIO_REGIONS["com"])
    assert com.reason == "row 1 is cyan and row 2 is not"
    for name in ("pfd_com_crop.png", "pfd_com_mask.png", "pfd_nav_crop.png",
                 "pfd_nav_mask.png", "pfd_radios_overlay.png"):
        assert (out / name).is_file(), name
    assert not (out / "mfd_radios_overlay.png").exists(), "no boxes on the MFD"


def test_dump_radios_says_so_when_nothing_is_configured(frames, tmp_path, capsys):
    assert main(["dump-radios", "--image", str(frames / "radios.png"),
                 "--out", str(tmp_path / "r")]) == 0
    printed = capsys.readouterr().out
    assert "No radio boxes configured" in printed


def test_dump_radios_can_measure_a_profiles_boxes(frames, tmp_path, capsys):
    import tomli_w

    from glasslinkxp.gui import logparse

    folder = tmp_path / "profiles"
    folder.mkdir()
    (folder / "c172.toml").write_text(
        '[aircraft]\nicao = ["C172"]\n' + tomli_w.dumps({"radios": synth.radio_region_tables()}),
        encoding="utf-8")
    config = tmp_path / "config.toml"
    config.write_text('[app]\nprofiles_dir = "profiles"\n', encoding="utf-8")
    assert main(["-c", str(config), "dump-radios", "--image", str(frames / "radios.png"),
                 "--out", str(tmp_path / "r"), "--profile", "c172"]) == 0
    printed = capsys.readouterr().out
    assert "profile 'c172' [radios]" in printed
    assert {d.box: d.verdict for d in logparse.parse_radio_dump(printed.splitlines())} == {
        "com": 1, "nav": 2}
    assert main(["-c", str(config), "dump-radios", "--image", str(frames / "radios.png"),
                 "--out", str(tmp_path / "r"), "--profile", "nope"]) == 2


def test_dump_radios_measures_a_rectangle_it_is_given_instead_of_a_saved_one(
        frames, tmp_path, capsys):
    """How the window's NAV/COM editor checks a box it has drawn: the GUI
    writes each rectangle with config.region_argument, and this reads it back
    through the real parser and command."""
    from glasslinkxp.config import RadioRegion, region_argument
    from glasslinkxp.gui import commands, logparse

    drawn = [RadioRegion("pfd", box, *synth.RADIO_REGIONS[box]) for box in ("com", "nav")]
    argv = commands.build_argv(
        commands.DUMP_RADIOS,
        {"image": str(frames / "radios.png"), "out": str(tmp_path / "r"),
         "region": [region_argument(r) for r in drawn]},
    ) + ["--profile", "ignored"]
    # No config file at all: nothing is saved anywhere, and it still measures.
    assert main(argv) == 0
    printed = capsys.readouterr().out
    assert "as drawn" in printed and "'ignored' is not read" in printed
    dumps = logparse.parse_radio_dump(printed.splitlines())
    assert {d.box: d.verdict for d in dumps} == {"com": 1, "nav": 2}
    assert {d.box: d.rect for d in dumps}["com"] == pytest.approx(synth.RADIO_REGIONS["com"])


@pytest.mark.parametrize("bad", [
    "pfd:com:0.1,0.2,0.3",            # three numbers
    "pfd:com:a,b,c,d",                # not numbers
    "com:0.1,0.2,0.3,0.4",            # no display
    "pfd:adf:0.1,0.2,0.3,0.4",        # not a box this version reads
    "pfd:com:0.9,0.2,0.3,0.4",        # past the edge
    "nope:com:0.1,0.2,0.3,0.4",       # no such display
])
def test_a_region_argument_that_would_not_load_is_refused(bad):
    from glasslinkxp.config import parse_region_arguments

    with pytest.raises(ConfigError):
        parse_region_arguments([bad], ["pfd", "mfd"])


def test_a_region_argument_round_trips_even_with_a_colon_in_the_display_key():
    from glasslinkxp.config import RadioRegion, parse_region_arguments, region_argument

    region = RadioRegion("left:pfd", "nav", 0.0273, 0.5, 0.1, 0.0675)
    assert parse_region_arguments([region_argument(region)]) == (region,)


def test_the_same_box_twice_in_region_arguments_is_refused():
    from glasslinkxp.config import parse_region_arguments

    with pytest.raises(ConfigError):
        parse_region_arguments(["pfd:com:0,0,0.1,0.1", "pfd:com:0.2,0,0.1,0.1"])


def test_profiles_lists_each_profiles_radio_boxes(tmp_path, capsys):
    folder = tmp_path / "profiles"
    folder.mkdir()
    (folder / "sr22.toml").write_text(
        '[aircraft]\nicao = ["SR22"]\n'
        "[radios.pfd]\ncom = { x = 0.8, y = 0.02, w = 0.1, h = 0.07 }\n", encoding="utf-8")
    config = tmp_path / "config.toml"
    config.write_text('[app]\nprofiles_dir = "profiles"\n', encoding="utf-8")
    assert main(["-c", str(config), "profiles", "--icao", "SR22"]) == 0
    printed = capsys.readouterr().out
    assert "radio boxes: com on pfd" in printed
    assert "default radio boxes: none configured" in printed


# ---------------------------------------------------------------------------
# one failed cycle does not end an unattended daemon
# ---------------------------------------------------------------------------


class _FlakyStage:
    """DisplayPipeline.process, failing for the first ``failures`` calls."""

    def __init__(self, real, failures, exc=RuntimeError("a stage nobody expected to fail")):
        self.real = real
        self.failures = failures
        self.exc = exc
        self.calls = 0

    def install(self, monkeypatch):
        # A function, not this object: only a function binds as a method.
        monkeypatch.setattr(main_module.DisplayPipeline, "process",
                            lambda pipeline, frame: self(pipeline, frame))
        return self

    def __call__(self, pipeline, frame):
        self.calls += 1
        if self.calls > 200:  # a test that went wrong ends rather than hangs
            raise KeyboardInterrupt
        if self.calls <= self.failures:
            raise self.exc
        return self.real(pipeline, frame)


def test_a_cycle_that_raises_is_logged_and_the_daemon_carries_on(
    frames, monkeypatch, caplog, signals
):
    """Nothing caught an exception in the loop, so one bad frame -- or one bug
    in any stage -- ended a daemon started at login, mid-flight, with the deck
    frozen on its last labels and nobody watching."""
    import signal

    flaky = _FlakyStage(main_module.DisplayPipeline.process, failures=3).install(monkeypatch)

    class StopOnLabels(RecordingPublisher):
        def publish(self, values):
            super().publish(values)
            signal.raise_signal(signal.SIGINT)

    publisher = StopOnLabels()
    monkeypatch.setattr(main_module, "create_publisher", lambda *a, **k: publisher)

    with caplog.at_level(logging.INFO, logger="glasslinkxp"):
        assert main(["run", "--image", str(frames / "pfd_top.png"), "--hz", "500"]) == 0

    # Both displays read the same PNG: three cycles failed at the first
    # display, then one read both.
    assert flaky.calls == 3 + 2, "three failed cycles, then one that worked"
    assert publisher.values["glasslinkxp/softkey/pfd/1"] == "INSET"
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING
                and r.module == "main" and "cycle" in r.getMessage()]
    assert len(warnings) == 2, "the first in full, the other two counted at the end"
    assert warnings[0].exc_info and warnings[0].exc_info[0] is RuntimeError
    assert "2 cycle(s) failed" in warnings[1].getMessage()
    assert publisher.closed, "and it still ends through finally"


def test_once_still_fails_the_run_when_its_one_cycle_fails(frames, monkeypatch, published):
    """A single pass has nothing to carry on to: its failure is the run's."""
    from glasslinkxp.capture import CaptureError

    flaky = _FlakyStage(main_module.DisplayPipeline.process, failures=1,
                        exc=CaptureError("frame went away")).install(monkeypatch)
    assert main(["run", "--image", str(frames / "pfd_top.png"), "--once"]) == 2

    flaky = _FlakyStage(main_module.DisplayPipeline.process, failures=1).install(monkeypatch)
    with pytest.raises(RuntimeError):
        main(["run", "--image", str(frames / "pfd_top.png"), "--once"])


def test_an_interrupt_is_not_swallowed_by_the_cycle_guard(frames, monkeypatch, published):
    flaky = _FlakyStage(main_module.DisplayPipeline.process, failures=1,
                        exc=KeyboardInterrupt()).install(monkeypatch)
    # main() turns a KeyboardInterrupt into 130; the guard must let it get there.
    assert main(["run", "--image", str(frames / "pfd_top.png"), "--hz", "500"]) == 130


def test_a_persistent_failure_is_reported_at_most_every_few_minutes(caplog):
    now = [0.0]
    guard = main_module._CycleGuard(clock=lambda: now[0])
    period = guard.REPORT_EVERY
    with caplog.at_level(logging.WARNING, logger="glasslinkxp"):
        # An hour of failing at 28 Hz, in one-second steps of 28 failures.
        for second in range(3600):
            now[0] = float(second)
            for _ in range(28):
                guard.failed(ValueError("same thing again"))
        guard.close()
    reports = [r for r in caplog.records if r.module == "main"]
    assert len(reports) == pytest.approx(3600 / period + 1, abs=1)
    assert reports[0].exc_info, "the first one carries the traceback"
    total = 1 + sum(int(r.getMessage().split()[0]) for r in reports[1:])
    assert total == 3600 * 28, "every failure is counted somewhere"


def test_a_flapping_failure_cannot_flood_either(caplog):
    """Fail, work, fail, work: one report per window, not two lines a cycle."""
    now = [0.0]
    guard = main_module._CycleGuard(clock=lambda: now[0])
    with caplog.at_level(logging.INFO, logger="glasslinkxp"):
        for step in range(2000):
            now[0] = step * 0.1
            guard.failed(OSError("flap")) if step % 2 else guard.succeeded()
    lines = [r for r in caplog.records if r.module == "main"]
    assert len(lines) <= 2000 * 0.1 / guard.REPORT_EVERY + 2


# ---------------------------------------------------------------------------
# window management as the waiting daemon calls it
# ---------------------------------------------------------------------------


def test_the_daemons_manager_passes_the_monitors_wait_through(monkeypatch):
    from glasslinkxp.config import AppConfig
    from glasslinkxp.windowmgr import Report

    seen = []
    monkeypatch.setattr(main_module.windowmgr, "manage_windows",
                        lambda config, **kw: seen.append(kw) or Report(xplane_running=True))
    manager = main_module._WindowManager(AppConfig, stopping=lambda: False)
    manager(True, False)
    manager(False, True)
    assert [kw["wait_for_open"] for kw in seen] == [False, True]


def test_a_command_fired_without_waiting_is_not_reported_as_a_failure(caplog):
    from glasslinkxp.windowmgr import DisplayOutcome, Report

    report = Report(xplane_running=True, outcomes=(
        DisplayOutcome("pfd", "already", "already 1280x960 at 0,0"),
        DisplayOutcome("mfd", "requested", "fired sim/GPS/g1000n3_popout; not waiting"),
    ))
    with caplog.at_level(logging.DEBUG, logger="glasslinkxp"):
        failed = main_module._log_report(report, routine=True)
    assert failed == frozenset()
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


# ---------------------------------------------------------------------------
# an aircraft whose windows have names of their own
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("command", [
    ["run", "--once", "--publisher", "console"], ["calibrate"], ["dump-cells"], ["dump-colors"],
    ["bench", "-n", "1"], ["screen-template"], ["dump-radios", "--region", "pfd:com:0.8,0.0,0.1,0.1"],
])
def test_a_command_looks_for_the_loaded_aircrafts_windows(
    command, profile_folder, frames, monkeypatch, offline_identity, tmp_path
):
    from glasslinkxp.profiles import AircraftIdentity

    config, folder = profile_folder
    looked_for = []

    def sources_for(displays, image):
        displays = list(displays)
        looked_for.append({d.key: d.window_title for d in displays})
        return {d.key: _WindowedImage(frames / "pfd_top.png") for d in displays}

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(main_module, "sources_for", sources_for)
    monkeypatch.setattr(main_module.windowmgr, "manage_windows",
                        lambda config, **kw: main_module.windowmgr.Report(skipped="off"))
    if command[0] != "run":  # which reads the aircraft for its pages in any case
        assert main(["-c", str(config), *command]) == 0
        assert looked_for.pop()["pfd"] == "pilot-1000"
        assert offline_identity.instances == [], "no profile names one: X-Plane is not asked"

    phenom = folder / "phenom300.toml"
    phenom.write_text(phenom.read_text(encoding="utf-8") + '[windows]\npfd = "jet"\n',
                      encoding="utf-8")
    offline_identity.identity = AircraftIdentity(icao="E55P")
    assert main(["-c", str(config), *command]) == 0
    titles = looked_for.pop()
    assert titles["pfd"] == "jet" and titles.get("mfd", "center-1000") == "center-1000"
    assert all(reader.closed for reader in offline_identity.instances)


def test_not_knowing_the_aircraft_is_said_and_the_default_windows_used(
    profile_folder, monkeypatch, caplog
):
    config, folder = profile_folder
    phenom = folder / "phenom300.toml"
    phenom.write_text(phenom.read_text(encoding="utf-8") + '[windows]\npfd = "jet"\n',
                      encoding="utf-8")
    titles = []
    monkeypatch.setattr(
        main_module.windowmgr, "manage_windows",
        lambda config, **kw: titles.append(config.display("pfd").window_title)
        or main_module.windowmgr.Report(skipped="off"))
    assert main(["-c", str(config), "manage-windows"]) == 0
    assert titles == ["pilot-1000"]
    assert "could not ask X-Plane which aircraft is loaded" in caplog.text


def test_profiles_says_what_an_aircrafts_windows_are_called(profile_folder, capsys):
    config, folder = profile_folder
    phenom = folder / "phenom300.toml"
    phenom.write_text(phenom.read_text(encoding="utf-8") + '[windows]\npfd = "jet"\n',
                      encoding="utf-8")
    assert main(["-c", str(config), "profiles", "--icao", "E55P"]) == 0
    out = capsys.readouterr().out
    assert "default windows: pfd 'pilot-1000', mfd 'center-1000'" in out
    assert out.rstrip().endswith("windows: pfd 'jet', mfd 'center-1000'")
