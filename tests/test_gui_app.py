"""The window itself.

Tk needs a display, so these skip where there is not one -- which includes
most CI. They are still worth having: they are what catches a tab that raises
on construction, and a widget layout Tk refuses to manage, neither of which
any amount of testing the modules underneath would find.

Run them headlessly with:  xvfb-run -a python -m pytest tests/test_gui_app.py
"""

from dataclasses import replace
from pathlib import Path

import pytest

from glasslinkxp.color import RED, WHITE
from glasslinkxp.config import StripGeometry
from glasslinkxp.gui import commands, configio, prefs
from glasslinkxp.gui.runner import Failed, Finished, Line, Started

tk = pytest.importorskip("tkinter")


@pytest.fixture
def gui(tmp_path, monkeypatch):
    """A built window, isolated from the real preferences and checkout."""
    from glasslinkxp.gui.app import build

    monkeypatch.setattr(prefs, "prefs_path", lambda: tmp_path / "gui.json")
    monkeypatch.setattr(prefs, "project_root", lambda: tmp_path)
    try:
        root = tk.Tk()
    except tk.TclError as exc:  # pragma: no cover - depends on the machine
        pytest.skip(f"no display available for Tk ({exc})")
    root.withdraw()
    app = build(root, None)
    yield app
    root.destroy()


def _tab(app, class_name):
    from glasslinkxp.gui import tabs

    widget = app.notebook.tabs()[tabs.tab_index(class_name)]
    return app.root.nametowidget(widget)


def _entry_for(settings_tab, path):
    """The widget the Settings form built for one setting, found by its variable."""
    from glasslinkxp.gui.widgets import HintEntry

    variable = {p: v for p, _s, v in settings_tab._fields}[path]
    name = str(variable)
    for widget in _descendants(settings_tab):
        if isinstance(widget, HintEntry) and str(widget.cget("textvariable")) == name:
            return widget
    raise AssertionError(f"no entry for {path}")


def _descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from _descendants(child)


# -- construction ----------------------------------------------------------


def test_every_tab_builds(gui):
    from glasslinkxp.gui import tabs

    assert len(gui.notebook.tabs()) == len(tabs.TAB_CLASSES)
    for index in range(len(tabs.TAB_CLASSES)):
        gui.notebook.select(index)
        gui.root.update_idletasks()


def test_tab_titles_are_distinct(gui):
    titles = [gui.notebook.tab(i, "text").strip() for i in range(len(gui.notebook.tabs()))]
    assert len(titles) == len(set(titles))


def test_tabs_are_looked_up_by_class_not_by_position(gui):
    from glasslinkxp.gui import tabs

    for index, cls in enumerate(tabs.TAB_CLASSES):
        assert tabs.tab_index(cls.__name__) == index
    with pytest.raises(KeyError):
        tabs.tab_index("NoSuchTab")


def test_opening_with_no_config_file_falls_back_to_the_defaults(gui):
    assert gui.config_path is None
    assert gui.document["app"]["loop_hz"] == configio.default_document()["app"]["loop_hz"]
    assert "no file" in gui.config_display.get()


@pytest.fixture
def window(tmp_path, monkeypatch):
    """Build the window yourself, for the tests that care how it opened."""
    from glasslinkxp.gui.app import build

    monkeypatch.setattr(prefs, "prefs_path", lambda: tmp_path / "gui.json")
    monkeypatch.setattr(prefs, "project_root", lambda: tmp_path)
    roots = []

    def make(config_path=None, **stored):
        if stored:
            prefs.save({**prefs.DEFAULTS, **stored})
        try:
            root = tk.Tk()
        except tk.TclError as exc:  # pragma: no cover - depends on the machine
            pytest.skip(f"no display available for Tk ({exc})")
        root.withdraw()
        roots.append(root)
        return build(root, config_path)

    yield make
    for root in roots:
        try:
            root.destroy()
        except tk.TclError:
            pass  # a test that called on_close() has already destroyed it


def test_first_run_with_no_config_opens_the_wizard_at_step_one(window):
    from glasslinkxp.gui import tabs, wizard

    app = window(tab=tabs.tab_index("RunTab"))
    assert app.first_run is True
    assert app.wizard_active is True
    assert app.wizard_step == 0
    # The bar is up, and the remembered tab did not win over the first step's.
    assert app.wizard_bar.winfo_manager() == "pack"
    assert app.notebook.index("current") == tabs.tab_index(wizard.STEPS[0].tab)


def test_a_config_file_turns_first_run_off_and_honours_the_remembered_tab(window, tmp_path):
    from glasslinkxp.gui import tabs

    path = tmp_path / "config.toml"
    path.write_text("[app]\nloop_hz = 3.5\n", encoding="utf-8")
    app = window(path, tab=tabs.tab_index("RunTab"))
    assert app.first_run is False
    assert app.wizard_active is False
    assert app.wizard_bar.winfo_manager() == ""
    assert app.notebook.index("current") == tabs.tab_index("RunTab")


def test_setup_closed_part_way_through_is_picked_back_up_where_it_was(window, tmp_path):
    """Closing the window mid-setup is not the same as abandoning it."""
    from glasslinkxp.gui import tabs, wizard

    path = tmp_path / "config.toml"
    path.write_text("[app]\nloop_hz = 3.5\n", encoding="utf-8")
    app = window(path, wizard_active=True, wizard_step=2, tab=tabs.tab_index("RunTab"))
    assert app.wizard_active is True
    assert app.wizard_step == 2
    assert app.notebook.index("current") == tabs.tab_index(wizard.STEPS[2].tab)


def test_the_wizard_walks_forward_and_back_through_the_tabs(gui, monkeypatch):
    from glasslinkxp.gui import tabs, wizard

    monkeypatch.setattr("tkinter.messagebox.askokcancel", lambda *a, **k: True)
    assert gui.wizard_step == 0
    for expected in wizard.STEPS[1:]:
        gui.wizard_next()
        assert gui.notebook.index("current") == tabs.tab_index(expected.tab)
    assert gui.wizard_step == len(wizard.STEPS) - 1

    gui.wizard_back()
    assert gui.wizard_step == len(wizard.STEPS) - 2
    assert gui.notebook.index("current") == tabs.tab_index(wizard.STEPS[-2].tab)


def test_the_first_step_creates_the_config_file(gui, monkeypatch):
    """Every tab that writes a setting needs a file to write it into."""
    monkeypatch.setattr("tkinter.messagebox.askokcancel", lambda *a, **k: True)
    assert gui.config_path is None

    gui.wizard_next()

    assert gui.config_path == gui.project_root / "config.toml"
    assert gui.config_path.is_file()
    assert gui.document["display"]["pfd"]["window_title"]


def test_a_step_that_looks_unfinished_asks_before_moving_on(gui, monkeypatch):
    from glasslinkxp.gui import wizard

    asked = []
    monkeypatch.setattr(
        "tkinter.messagebox.askokcancel",
        lambda *a, **k: (asked.append(a[1]), False)[1],
    )
    gui.wizard_step = 1  # the window picker, whose displays have no window set
    gui.document["display"]["pfd"]["window_title"] = ""
    gui.show_wizard_step()

    gui.wizard_next()

    assert gui.wizard_step == 1, "declining the question leaves the step where it was"
    assert asked and "pfd" in asked[0]

    # And saying yes moves on regardless: it asks, it does not refuse.
    monkeypatch.setattr("tkinter.messagebox.askokcancel", lambda *a, **k: True)
    gui.wizard_next()
    assert gui.wizard_step == 2
    assert wizard.STEPS[2].key == "calibrate"


def test_finishing_puts_the_bar_away_and_forgets_where_it_was(gui, monkeypatch):
    from glasslinkxp.gui import wizard

    monkeypatch.setattr("tkinter.messagebox.askokcancel", lambda *a, **k: True)
    gui.wizard_step = len(wizard.STEPS) - 1
    gui.show_wizard_step()

    gui.wizard_next()

    assert gui.wizard_active is False
    assert gui.wizard_step == 0
    assert gui.wizard_bar.winfo_manager() == ""


def test_closing_setup_keeps_the_step_so_it_can_be_resumed(gui):
    gui.wizard_step = 3
    gui.show_wizard_step()

    gui.close_wizard()

    assert gui.wizard_active is False
    assert gui.wizard_step == 3
    assert gui.wizard_bar.winfo_manager() == ""

    # And the Start here tab offers to take it back up, naming the step.
    start = _tab(gui, "StartTab")
    assert "Resume setup" in start.setup_button.cget("text")
    assert "step 4" in start.setup_button.cget("text")

    start._start_setup()
    assert gui.wizard_active is True
    assert gui.wizard_step == 3, "resuming does not send you back to the beginning"


def test_where_setup_got_to_is_remembered_between_sessions(window, tmp_path):
    """Closing the window mid-setup and reopening it lands on the same step."""
    from glasslinkxp.gui import tabs, wizard

    path = tmp_path / "config.toml"
    path.write_text("[app]\nloop_hz = 3.5\n", encoding="utf-8")
    app = window(path)
    app.start_wizard()
    app.wizard_step = 2
    app.show_wizard_step()
    app.on_close()  # writes the preferences, and destroys its own root

    stored = prefs.load()
    assert stored["wizard_active"] is True
    assert stored["wizard_step"] == 2

    reopened = window(path)
    assert reopened.wizard_active is True
    assert reopened.wizard_step == 2
    assert reopened.notebook.index("current") == tabs.tab_index(wizard.STEPS[2].tab)


def test_opening_a_config_file_reads_it(tmp_path, monkeypatch):
    from glasslinkxp.gui.app import build

    monkeypatch.setattr(prefs, "prefs_path", lambda: tmp_path / "gui.json")
    monkeypatch.setattr(prefs, "project_root", lambda: tmp_path)
    path = tmp_path / "config.toml"
    path.write_text("[app]\nloop_hz = 3.5\n", encoding="utf-8")
    try:
        root = tk.Tk()
    except tk.TclError as exc:  # pragma: no cover
        pytest.skip(f"no display available for Tk ({exc})")
    root.withdraw()
    try:
        app = build(root, path)
        assert app.document["app"]["loop_hz"] == 3.5
        assert app.config_argument() == str(path.resolve())
    finally:
        root.destroy()


def test_a_config_that_is_not_utf_8_still_opens_the_window(tmp_path, monkeypatch):
    """A config.toml saved as UTF-16 used to mean no window at all: the decode
    error is a ValueError, which read_document did not turn into a
    ConfigIoError, which is the only thing app.load_config catches."""
    from glasslinkxp.gui.app import build

    monkeypatch.setattr(prefs, "prefs_path", lambda: tmp_path / "gui.json")
    monkeypatch.setattr(prefs, "project_root", lambda: tmp_path)
    path = tmp_path / "config.toml"
    path.write_bytes("[app]\nloop_hz = 3.5\n".encode("utf-16"))
    try:
        root = tk.Tk()
    except tk.TclError as exc:  # pragma: no cover
        pytest.skip(f"no display available for Tk ({exc})")
    root.withdraw()
    try:
        app = build(root, path)
        assert "could not be read" in app.config_display.get()
        assert "UTF-8" in app.status._text.get()
        assert app.document  # the built-in defaults, so every tab still works
    finally:
        root.destroy()


def test_the_raw_editor_says_so_rather_than_raising_on_a_non_utf_8_file(gui, tmp_path):
    path = tmp_path / "config.toml"
    path.write_bytes("[app]\n".encode("utf-16"))
    gui.config_path = path
    settings = _tab(gui, "SettingsTab")
    settings.reload_raw()
    assert "could not read" in settings.raw.get("1.0", "end-1c")


def test_a_vocabulary_file_that_is_not_utf_8_says_so_rather_than_raising(gui, tmp_path):
    path = tmp_path / "labels.txt"
    path.write_bytes("INSET\n".encode("utf-16"))
    configio.set_in(gui.document, ("ocr", "labels_file"), str(path))
    vocabulary = _tab(gui, "VocabularyTab")
    vocabulary.reload()
    assert "could not read" in vocabulary.text.get("1.0", "end-1c")


def test_an_unreadable_config_is_reported_rather_than_fatal(gui, tmp_path):
    broken = tmp_path / "broken.toml"
    broken.write_text("[app\n", encoding="utf-8")
    gui.config_path = broken
    gui.load_config()
    assert "could not be read" in gui.config_display.get()
    assert gui.document  # still usable


# -- the run tab -----------------------------------------------------------


def test_the_board_fills_in_from_the_daemons_own_output(gui):
    run = _tab(gui, "RunTab")
    run.on_event(Line("18:04:11 INFO    glasslinkxp: [pfd] 1:INSET | 2:- | 3:PFD"
                      "  bg: 3=white"))
    board = run._boards["pfd"]
    assert board._boxes[0].cget("text") == "INSET"
    assert board._boxes[1].cget("text") == ""
    from glasslinkxp.gui.widgets import CELL_COLORS

    assert board._boxes[2].cget("background") == CELL_COLORS[WHITE][0]


def test_a_warning_cell_is_drawn_as_one(gui):
    run = _tab(gui, "RunTab")
    run.on_event(Line("[pfd] 1:WARNING  bg: 1=red"))
    from glasslinkxp.gui.widgets import CELL_COLORS

    assert run._boards["pfd"]._boxes[0].cget("background") == CELL_COLORS[RED][0]


def test_a_cell_reading_as_a_pipe_does_not_freeze_the_board(gui):
    """The row is joined with " | " and the parser split on the bare
    character, so one cell reading "|" -- Tesseract's commonest confusion for
    I and 1, and reachable as soon as the user adds it to ocr.whitelist --
    made the row unparseable and the board silently stopped updating."""
    run = _tab(gui, "RunTab")
    run.on_event(Line("[pfd] 1:INSET     | 2:|         | 3:PFD"))
    board = run._boards["pfd"]
    assert board._boxes[0].cget("text") == "INSET"
    assert board._boxes[1].cget("text") == "|"
    assert board._boxes[2].cget("text") == "PFD"


def test_a_display_that_stops_delivering_frames_is_shown_as_such(gui):
    run = _tab(gui, "RunTab")
    run._set_running(True)
    run.on_event(Line("WARNING glasslinkxp: no frames from pfd after 4s. The window must"))
    assert "No frames from pfd" in run.state_text.get()
    run.on_event(Line("INFO glasslinkxp: pfd is delivering frames again"))
    assert run.state_text.get() == "Running"


def test_the_board_clears_when_the_daemon_stops(gui):
    run = _tab(gui, "RunTab")
    run.on_event(Line("[pfd] 1:INSET"))
    run.on_event(Finished(0))
    assert run._boards["pfd"]._boxes[0].cget("text") == "--"
    assert run.state_text.get() == "Stopped"


def test_the_idle_board_says_the_same_thing_on_every_key(gui):
    """It marked cell 1 and blanked the other eleven, which reads as one label
    having been read rather than as nothing having been."""
    run = _tab(gui, "RunTab")
    board = run._boards["pfd"]
    board.set_idle("--")
    assert [box.cget("text") for box in board._boxes] == ["--"] * board.cells
    board.set_idle("...")
    assert [box.cget("text") for box in board._boxes] == ["..."] * board.cells
    board.set_idle()
    assert [box.cget("text") for box in board._boxes] == [""] * board.cells


def test_the_whole_board_clears_when_the_daemon_stops(gui):
    run = _tab(gui, "RunTab")
    run.on_event(Line("[pfd] 1:INSET | 2:PFD | 3:MAP"))
    run.on_event(Finished(0))
    board = run._boards["pfd"]
    assert [box.cget("text") for box in board._boxes] == ["--"] * board.cells


def test_a_daemon_that_will_not_start_is_reported(gui):
    run = _tab(gui, "RunTab")
    run.on_event(Failed("could not start daemon: no such file"))
    assert "could not start" in gui.status._text.get()
    assert str(run.start_button.cget("state")) == "normal"


def test_the_daemon_is_started_holding_a_stdin_it_stops_on(gui, monkeypatch):
    """The two halves of the stop request agree: the argv asks the daemon to
    stop when its stdin closes, and the runner gives it a pipe to hold open.
    A --stop-on-eof daemon given DEVNULL would stop the moment it started;
    one holding a pipe without the flag would ignore Stop until the signal."""
    started = []
    monkeypatch.setattr(gui.daemon, "start", lambda command, cwd=None: started.append(command))
    assert gui.start_daemon({}, lambda event: None)
    (command,) = started
    assert commands.STOP_ON_EOF in command
    assert gui.daemon.stop_by_closing_stdin is True
    assert gui.task.stop_by_closing_stdin is False


def test_the_exact_command_is_shown_above_the_output(gui):
    run = _tab(gui, "RunTab")
    run.on_event(Started(["python", "-m", "glasslinkxp.main", "run"]))
    assert "glasslinkxp.main run" in run.output.contents()


def test_the_run_tab_offers_debug_output(gui):
    """It was reported missing because it was only in the header block."""
    run = _tab(gui, "RunTab")
    boxes = [child for child in run.winfo_children()[0].winfo_children()
             if child.winfo_class() == "TCheckbutton"
             and "Debug" in str(child.cget("text"))]
    assert boxes, "the Run tab has no debug output checkbox"
    assert str(boxes[0].cget("variable")) == str(gui.verbose)


def test_the_two_debug_switches_are_one_setting(gui):
    """Two checkboxes that could disagree about one flag is worse than none."""
    run = _tab(gui, "RunTab")
    gui.verbose.set(True)
    boxes = [child for child in run.winfo_children()[0].winfo_children()
             if child.winfo_class() == "TCheckbutton"
             and "Debug" in str(child.cget("text"))]
    assert gui.root.getvar(str(boxes[0].cget("variable"))) in (1, True, "1")


def test_debug_output_reaches_the_daemons_command_line(gui, monkeypatch):
    started = {}
    monkeypatch.setattr(gui.daemon, "start",
                        lambda command, cwd=None: started.update(command=command))
    run = _tab(gui, "RunTab")
    gui.verbose.set(True)
    run.start()
    assert "-v" in started["command"]

    started.clear()
    gui.verbose.set(False)
    run._set_running(False)
    run.start()
    assert "-v" not in started["command"]


def test_toggling_debug_output_mid_run_says_it_needs_a_restart(gui):
    """Silently doing nothing looks exactly like a checkbox that is broken."""
    run = _tab(gui, "RunTab")
    run._set_running(True)
    gui.verbose.set(True)
    run._verbose_changed()
    assert "Start" in gui.status._text.get()

    run._set_running(False)
    run._verbose_changed()
    assert gui.status._text.get() == "Debug output on."


def test_the_output_pane_does_not_grow_without_limit(gui):
    run = _tab(gui, "RunTab")
    run.output.max_lines = 20
    for index in range(100):
        run.output.append(f"line {index}")
    assert len(run.output.contents().splitlines()) <= 20
    assert "line 99" in run.output.contents()


# -- layout at the documented minsize ---------------------------------------


def _cell_pngs(tmp_path):
    """A real dump-cells folder, the way the Cells tab actually gets one."""
    from glasslinkxp import synth
    from glasslinkxp.main import main as cli_main

    frames = tmp_path / "frames"
    synth.write_menus(frames)
    cells = tmp_path / "cells"
    assert cli_main(["dump-cells", "--image", str(frames / "pfd_top.png"),
                     "--out", str(cells)]) == 0
    return cells


def test_status_bar_keeps_its_own_space_when_a_tab_overflows(gui):
    """Whole-window bug, not specific to any one tab: the status bar is
    packed after the notebook, so a tab wanting more height than the window
    has left it nothing -- it showed as a 1px sliver, or vanished outright."""
    gui.root.deiconify()
    gui.root.geometry("940x640")
    gui.root.update_idletasks()
    assert gui.status.winfo_height() > 1
    assert gui.status.winfo_reqheight() == gui.status.winfo_height()


def test_cells_tab_does_not_clip_at_the_documented_minsize(gui, tmp_path):
    """The report this pins: at minsize(940, 640) with real dump-cells output,
    the tab used to request ~2x the height it was given, and Tk resolved the
    shortfall by squeezing the output pane and the status bar to nothing
    rather than by showing less of the grid. Nothing below the top controls
    should be squeezed now -- it should be reachable by scrolling instead."""
    cells = _cell_pngs(tmp_path)
    tab = _tab(gui, "CellsTab")
    tab.display.set("pfd")
    tab.out.set(str(cells))
    tab._show()

    gui.root.deiconify()
    gui.root.geometry("940x640")
    gui.root.update_idletasks()

    assert gui.status.winfo_height() > 1, "the status bar was squeezed to nothing"
    assert tab.output.winfo_height() == tab.output.winfo_reqheight(), \
        "the output pane did not get its own requested height"

    # Everything the tab wants to show has to be *reachable*, even if it does
    # not all fit on screen at once -- that is what makes scrolling different
    # from clipping.
    body = tab.grid_frame.master        # grid_frame's parent is the ScrollableFrame's body
    canvas = body.master                # body's parent is the ScrollableFrame's canvas
    canvas.update_idletasks()
    region = canvas.bbox("all")
    body_height = body.winfo_reqheight()
    assert region is not None
    assert region[3] - region[1] >= body_height - 2, \
        "the scrollregion does not cover everything the tab packed into it"


def test_cells_tab_boxes_are_never_shorter_than_the_picture_they_show(gui, tmp_path):
    """Reported live: the raw crop was still clipped along the bottom after
    the fix above. The box sizes (320x152 prep, 90x45 raw) were picked to fit
    *this* project's default StripGeometry -- a taller one (a real
    calibration, not the synthetic default) produces a bigger native picture,
    and a fixed box combined with allow_shrink=False clips whatever does not
    fit rather than blurring it. The box must size itself to the picture, not
    the other way around."""
    from glasslinkxp import synth
    from glasslinkxp.main import main as cli_main

    tall = StripGeometry(y=0.80, h=0.10, cell_pad_y=0.03)
    frames = tmp_path / "frames"
    frames.mkdir()
    import cv2
    cv2.imwrite(str(frames / "pfd_top.png"), synth.render_menu("pfd_top", geom=tall))
    cells = tmp_path / "cells"

    document = configio.default_document()
    document["display"]["pfd"]["geometry"] = dict(tall.as_dict())
    config_path = tmp_path / "config.toml"
    configio.save(config_path, document, backup=False)
    gui.config_path = config_path
    gui.load_config()

    assert cli_main(["-c", str(config_path), "dump-cells",
                     "--image", str(frames / "pfd_top.png"), "--out", str(cells)]) == 0

    tab = _tab(gui, "CellsTab")
    tab.display.set("pfd")
    tab.out.set(str(cells))
    tab._show()
    gui.root.deiconify()
    gui.root.update_idletasks()

    prep, raw, _caption = tab._views[0]
    assert prep._image is not None and raw._image is not None
    assert prep.winfo_height() >= prep._image.height(), \
        f"prep box ({prep.winfo_height()}) is shorter than its picture ({prep._image.height()})"
    assert raw.winfo_height() >= raw._image.height(), \
        f"raw box ({raw.winfo_height()}) is shorter than its picture ({raw._image.height()})"


def test_add_tuning_page_snapshots_pixels_so_a_later_capture_cannot_overwrite_them(gui, tmp_path):
    """Reported live: three pages queued, and the search reported settings
    that stayed on the baseline no matter what, because every queued page's
    ``dir`` pointed at the same dump-cells output folder -- ``Read the
    cells`` for the next page overwrites that folder's
    ``{key}_{cell:02d}_raw.png`` files in place, so an earlier page's queued
    *labels* ended up checked against a *different* page's pixels the moment
    a second page was captured."""
    from glasslinkxp import synth
    from glasslinkxp.main import main as cli_main

    frames = tmp_path / "frames"
    synth.write_menus(frames)
    out = tmp_path / "cells"

    tab = _tab(gui, "CellsTab")
    tab.display.set("pfd")
    tab.out.set(str(out))

    assert cli_main(["dump-cells", "--image", str(frames / "xpdr.png"), "--out", str(out)]) == 0
    tab._expect[0].set("stby")
    tab.add_tuning_page()
    assert len(tab._tuning_cases) == 1
    page1_dir = Path(tab._tuning_cases[0]["dir"])
    page1_pixels = (page1_dir / "pfd_01_raw.png").read_bytes()

    # A second page, captured into the same out/ folder -- overwriting
    # out/pfd_01_raw.png is exactly what a second "Read the cells" does.
    assert cli_main(["dump-cells", "--image", str(frames / "pfd_top.png"), "--out", str(out)]) == 0
    tab._expect[0].set("inset")
    tab.add_tuning_page()
    assert len(tab._tuning_cases) == 2
    page2_dir = Path(tab._tuning_cases[1]["dir"])

    assert page1_dir != page2_dir
    assert (page1_dir / "pfd_01_raw.png").read_bytes() == page1_pixels, \
        "page 1's queued snapshot changed after page 2 was captured"
    assert (page1_dir / "pfd_01_raw.png").read_bytes() != (page2_dir / "pfd_01_raw.png").read_bytes()
    assert tab._tuning_cases[0]["expect"] == {1: "STBY"}
    assert tab._tuning_cases[1]["expect"] == {1: "INSET"}


def test_clear_tuning_queue_removes_the_snapshots_it_made(gui, tmp_path):
    cells = _cell_pngs(tmp_path)
    tab = _tab(gui, "CellsTab")
    tab.display.set("pfd")
    tab.out.set(str(cells))
    tab._expect[0].set("inset")
    tab.add_tuning_page()
    snapshot_root = gui.project_root / "tuning" / "queue"
    assert snapshot_root.is_dir()

    tab.clear_tuning_queue()
    assert not tab._tuning_cases
    assert not snapshot_root.exists()


def test_cells_tab_prep_view_is_wired_to_never_shrink(gui):
    """The mechanism (ImageView(allow_shrink=False)) has its own unit tests in
    test_gui_widgets.py; this just pins that the Cells tab actually asks for
    it, for both the prep and the raw view -- a future edit that dropped the
    flag from the constructor call would still pass those unit tests."""
    tab = _tab(gui, "CellsTab")
    for prep, raw, _caption in tab._views:
        assert prep.allow_shrink is False
        assert raw.allow_shrink is False


# -- commands --------------------------------------------------------------


def test_the_frame_source_is_passed_to_every_command_that_takes_one(gui, monkeypatch):
    started = {}
    monkeypatch.setattr(gui.task, "start", lambda command, cwd=None: started.update(
        command=command, cwd=cwd))
    gui.image_source.set("/frames")
    assert gui.run_task(commands.CALIBRATE, {"out": "out"})
    assert "--image" in started["command"] and "/frames" in started["command"]
    assert started["cwd"] == gui.project_root


def test_tune_is_not_given_the_shared_frame_source(gui, monkeypatch):
    """It reads a truth file, not a live frame -- the shared --image must
    never appear on its command line even though the frame source is set."""
    started = {}
    monkeypatch.setattr(gui.task, "start", lambda command, cwd=None: started.update(
        command=command))
    gui.image_source.set("/frames")
    gui.run_task(commands.TUNE, {"truth": "/cells/truth.toml"}, include_image=False)
    assert "/frames" not in started["command"]
    assert "--image" not in started["command"]
    assert "/cells/truth.toml" in started["command"]


def test_a_missing_required_option_is_refused_before_spawning(gui, monkeypatch):
    monkeypatch.setattr("tkinter.messagebox.showwarning", lambda *a, **k: None)
    spawned = []
    monkeypatch.setattr(gui.task, "start", lambda *a, **k: spawned.append(a))
    assert gui.run_task(commands.TUNE, {}, include_image=False) is False
    assert not spawned


def test_only_one_one_shot_command_runs_at_a_time(gui, monkeypatch):
    monkeypatch.setattr(type(gui.task), "is_running", property(lambda self: True))
    assert gui.run_task(commands.SYNTH, {"out": "frames"}) is False
    assert "still running" in gui.status._text.get()


def test_the_daemon_and_a_one_shot_command_are_separate_processes(gui):
    assert gui.daemon is not gui.task


# -- validating before starting --------------------------------------------


def test_a_string_where_a_number_belongs_does_not_raise_ConfigError(gui):
    """The premise of the test below, taken from the daemon rather than assumed.

    A hand-edited `loop_hz = "12"` reaches a comparison inside `from_mapping`
    and comes back out as a TypeError, which is neither a ConfigError nor a
    ValueError -- so a validator that catches only those two lets it escape.
    """
    from glasslinkxp.config import ConfigError, from_mapping

    with pytest.raises(Exception) as raised:
        from_mapping({"app": {"loop_hz": "12"}})
    assert not isinstance(raised.value, (ConfigError, ValueError))


def test_a_document_the_daemon_cannot_read_at_all_is_a_message_not_a_crash(gui):
    gui.document = {"app": {"loop_hz": "12"}}
    problem = gui.validate_document()
    assert problem
    assert "TypeError" in problem


def test_a_config_error_is_shown_as_the_sentence_it_is(gui):
    gui.document = configio.default_document()
    gui.document["app"]["loop_hz"] = 0
    assert "loop_hz" in gui.validate_document()
    assert "ConfigError" not in gui.validate_document()


def test_start_says_why_rather_than_doing_nothing(gui, monkeypatch):
    """Start went quiet: the dialog is raised from the escaping exception's place."""
    errors = []
    monkeypatch.setattr("tkinter.messagebox.showerror",
                        lambda title, message, **k: errors.append(message))
    started = []
    monkeypatch.setattr(gui.daemon, "start", lambda *a, **k: started.append(a))
    gui.document = {"app": {"loop_hz": "12"}}

    _tab(gui, "RunTab").start()

    assert errors and not started


def test_the_open_folder_buttons_use_the_folder_the_command_writes_into(gui,
                                                                       monkeypatch,
                                                                       tmp_path):
    """Each tab had its own copy of this, and CommandSpec.output_option -- the
    declaration of which box holds the folder -- was read nowhere."""
    from glasslinkxp.gui import tabs

    opened = []
    monkeypatch.setattr(tabs, "open_folder", lambda path: opened.append(Path(path)) or "")

    for class_name, spec in (("CalibrateTab", commands.CALIBRATE),
                             ("CellsTab", commands.DUMP_CELLS)):
        tab = _tab(gui, class_name)
        folder = tmp_path / spec.name
        folder.mkdir()
        tab.out.set(str(folder))
        tab._open_folder()
        assert opened[-1] == folder


def test_open_folder_says_so_when_there_is_nothing_there_yet(gui, monkeypatch, tmp_path):
    from glasslinkxp.gui import tabs

    opened = []
    monkeypatch.setattr(tabs, "open_folder", lambda path: opened.append(path) or "")
    tab = _tab(gui, "CellsTab")
    tab.out.set(str(tmp_path / "never-written"))
    tab._open_folder()
    assert not opened
    assert "nothing there yet" in gui.status._text.get()


def test_the_publisher_choice_is_remembered(tmp_path, monkeypatch):
    """It was read out of the preferences at startup and never written back,
    so "console" -- the setting somebody deliberately picks while they are
    still checking the readings -- was forgotten every time."""
    from glasslinkxp.gui.app import build

    monkeypatch.setattr(prefs, "prefs_path", lambda: tmp_path / "gui.json")
    monkeypatch.setattr(prefs, "project_root", lambda: tmp_path)
    try:
        root = tk.Tk()
    except tk.TclError as exc:  # pragma: no cover
        pytest.skip(f"no display available for Tk ({exc})")
    root.withdraw()
    app = build(root, None)
    run = _tab(app, "RunTab")
    assert run.publisher is app.publisher  # one setting, not two variables
    run.publisher.set("console")
    app.on_close()  # writes the preferences, and destroys its own root

    root = tk.Tk()
    root.withdraw()
    try:
        reopened = build(root, None)
        assert _tab(reopened, "RunTab").publisher.get() == "console"
    finally:
        root.destroy()


# -- the poll loop ---------------------------------------------------------
#
# The loop is what makes every other event in this file arrive at all: the
# tests above hand a tab an event directly, so none of them notices if the
# thing that would have delivered it has stopped running. Tkinter *catches*
# an exception raised inside an `after` callback, so a reschedule written at
# the end of the callback is skipped by any failure before it and the polling
# never resumes -- silently, and with no stderr at all under pythonw.exe.


def _ticking_runner(monkeypatch, gui, ticks, events_on_tick=None):
    """Count drains of the daemon, optionally handing out an event on one."""
    def drain(limit=500):
        ticks.append(len(ticks) + 1)
        if events_on_tick and len(ticks) in events_on_tick:
            return [Line("[pfd] 1:INSET")]
        return []

    monkeypatch.setattr(gui.daemon, "drain", drain)
    monkeypatch.setattr(gui.task, "drain", lambda limit=500: [])


def test_the_poll_loop_keeps_running_when_a_handler_raises(gui, monkeypatch):
    import time

    from glasslinkxp.gui import app as app_module

    monkeypatch.setattr(app_module, "POLL_MS", 1)
    ticks = []
    _ticking_runner(monkeypatch, gui, ticks, events_on_tick={3})
    gui._daemon_sink = lambda event: (_ for _ in ()).throw(RuntimeError("handler exploded"))

    # Driven through the loop the window started for itself, and only that
    # one: calling _poll() here as well would leave a second chain of `after`
    # callbacks running, and the survivor would hide the death of the first.
    deadline = time.monotonic() + 5.0
    while len(ticks) < 20 and time.monotonic() < deadline:
        gui.root.update()
        time.sleep(0.001)

    # Before the fix this froze on the tick the handler raised on.
    assert len(ticks) >= 20


def test_a_handler_that_raises_is_said_out_loud_rather_than_swallowed(gui, monkeypatch):
    scheduled = []
    monkeypatch.setattr(gui.root, "after", lambda ms, fn: scheduled.append((ms, fn)))
    monkeypatch.setattr(gui.daemon, "drain", lambda limit=500: [Line("[pfd] 1:INSET")])
    monkeypatch.setattr(gui.task, "drain", lambda limit=500: [])
    gui._daemon_sink = lambda event: (_ for _ in ()).throw(RuntimeError("handler exploded"))

    gui._poll()

    assert gui.poll_failures == 1
    assert "handler exploded" in gui.last_poll_error
    assert "handler exploded" in gui.status._text.get()
    assert scheduled and scheduled[-1][1] == gui._poll


def test_one_raising_handler_does_not_lose_the_rest_of_its_batch(gui, monkeypatch):
    """The Finished that puts the buttons back can be in the same batch as a
    line a tab chokes on."""
    seen = []
    batch = [Line("bad"), Line("good"), Finished(0)]
    monkeypatch.setattr(gui.daemon, "drain", lambda limit=500: list(batch))
    monkeypatch.setattr(gui.task, "drain", lambda limit=500: [])

    def sink(event):
        seen.append(event)
        if isinstance(event, Line) and event.text == "bad":
            raise RuntimeError("handler exploded")

    gui._daemon_sink = sink
    gui.drain_children()
    assert seen == batch
    assert gui.poll_failures == 1


def test_a_handler_that_raises_every_poll_does_not_starve_the_actions(gui, monkeypatch):
    """The tray's Open, Start and Quit are drained after the children: a
    handler raising on every poll used to mean they never were."""
    monkeypatch.setattr(gui.daemon, "drain", lambda limit=500: [Line("[pfd] 1:INSET")])
    monkeypatch.setattr(gui.task, "drain", lambda limit=500: [])
    gui._daemon_sink = lambda event: (_ for _ in ()).throw(RuntimeError("handler exploded"))
    gui.hide_window()
    gui.post_action("show")
    gui.drain_children()
    assert not gui.window_hidden
    assert gui.poll_failures == 1


def test_one_raising_action_does_not_lose_the_others(gui, monkeypatch):
    handled = []

    def handle(action):
        handled.append(action)
        if action == "first":
            raise RuntimeError("action exploded")

    monkeypatch.setattr(gui, "handle_action", handle)
    gui.post_action("first")
    gui.post_action("second")
    gui.drain_children()
    assert handled == ["first", "second"]
    assert gui.poll_failures == 1


def test_the_next_drain_is_scheduled_even_if_the_reporting_fails(gui, monkeypatch):
    scheduled = []
    monkeypatch.setattr(gui.root, "after", lambda ms, fn: scheduled.append((ms, fn)))
    monkeypatch.setattr(gui.daemon, "drain",
                        lambda limit=500: (_ for _ in ()).throw(RuntimeError("drain exploded")))
    monkeypatch.setattr(gui, "_poll_failed",
                        lambda exc: (_ for _ in ()).throw(RuntimeError("reporting exploded")))

    with pytest.raises(RuntimeError):
        gui._poll()

    assert scheduled and scheduled[-1][1] == gui._poll


# -- settings --------------------------------------------------------------


def test_the_form_shows_a_field_for_every_setting(gui):
    """Counted off the layout table, not off a list of groups typed in here.

    The groups used to be named in this test as well as in the tab, so both
    had to be remembered when one was added -- and the failure, when neither
    was, is a count that disagrees by a number rather than anything that says
    which group is missing.
    """
    from glasslinkxp.gui import tabs

    settings = _tab(gui, "SettingsTab")
    once = sum(len(group.settings) for _page, group, _path in tabs.SETTINGS_PAGES)
    per_display = sum(len(group.settings) for group in tabs.PER_DISPLAY_GROUPS)
    assert len(settings._fields) == once + per_display * len(gui.display_keys())


def test_editing_a_field_and_saving_writes_the_file(gui, tmp_path):
    from glasslinkxp.config import load_config

    path = tmp_path / "config.toml"
    configio.save(path, configio.default_document(), backup=False)
    gui.config_path = path
    gui.load_config(quiet=True)

    settings = _tab(gui, "SettingsTab")
    for field_path, _setting, variable in settings._fields:
        if field_path == ("app", "loop_hz"):
            variable.set("5.5")
        if field_path == ("display", "pfd", "window_title"):
            variable.set("My PFD Window")
    settings.save()

    saved = load_config(path)
    assert saved.loop_hz == 5.5
    assert saved.display("pfd").window_title == "My PFD Window"


def test_saving_the_form_does_not_bake_this_installs_paths_into_the_config(gui, tmp_path):
    """The form used to fill these boxes from the built-in defaults -- absolute
    paths into whichever checkout was running -- and write them straight back
    out on the first Save. Moving the install then stopped the daemon."""
    path = tmp_path / "config.toml"
    configio.save(path, configio.default_document(), backup=False)
    gui.config_path = path
    gui.load_config(quiet=True)

    settings = _tab(gui, "SettingsTab")
    boxes = {p: v for p, _s, v in settings._fields}
    assert boxes[("ocr", "screens_file")].get() == ""
    assert boxes[("ocr", "labels_file")].get() == ""

    settings.save()
    text = path.read_text(encoding="utf-8")
    assert "screens_file" not in text
    assert "labels_file" not in text


def test_the_packages_own_file_is_shown_as_a_hint_beside_the_empty_box(gui):
    from glasslinkxp.config import OcrConfig

    settings = _tab(gui, "SettingsTab")
    entry = _entry_for(settings, ("ocr", "screens_file"))
    assert OcrConfig().screens_file in entry.hint
    assert entry.hint_showing()
    # ... and it is a hint, not a value: nothing to save, nothing to clear.
    assert entry.get() == ""


def test_the_hint_gets_out_of_the_way_of_a_path_of_your_own(gui):
    settings = _tab(gui, "SettingsTab")
    entry = _entry_for(settings, ("ocr", "screens_file"))
    variable = {p: v for p, _s, v in settings._fields}[("ocr", "screens_file")]
    variable.set("/somewhere/else/screens.toml")
    assert not entry.hint_showing()
    variable.set("")
    assert entry.hint_showing()


def test_clearing_the_box_is_the_way_back_to_the_packages_file(gui, tmp_path):
    """It used to raise "Pages file cannot be empty", which left no way back."""
    from glasslinkxp.config import OcrConfig, load_config

    path = tmp_path / "config.toml"
    document = configio.default_document()
    document["ocr"]["screens_file"] = str(tmp_path / "mine.toml")
    configio.save(path, document, backup=False)
    gui.config_path = path
    gui.load_config(quiet=True)

    settings = _tab(gui, "SettingsTab")
    for field_path, _setting, variable in settings._fields:
        if field_path == ("ocr", "screens_file"):
            assert variable.get() == str(tmp_path / "mine.toml")
            variable.set("")
    settings.save()

    assert "screens_file" not in path.read_text(encoding="utf-8")
    assert load_config(path).ocr.screens_file == OcrConfig().screens_file


def test_a_whole_number_written_as_a_float_does_not_block_the_whole_form(gui, tmp_path,
                                                                        monkeypatch):
    """One legal `change_tolerance = 6.0` used to fail Save for every field:
    the form rendered it as "6.0" and then refused its own text."""
    from glasslinkxp.config import load_config

    warnings = []
    monkeypatch.setattr("tkinter.messagebox.showwarning",
                        lambda title, message, **k: warnings.append(message))
    path = tmp_path / "config.toml"
    document = configio.default_document()
    document["app"]["change_tolerance"] = 6.0
    configio.save(path, document, backup=False)
    gui.config_path = path
    gui.load_config(quiet=True)

    settings = _tab(gui, "SettingsTab")
    for field_path, _setting, variable in settings._fields:
        if field_path == ("app", "loop_hz"):
            variable.set("7.5")
    settings.save()

    assert not warnings
    assert load_config(path).loop_hz == 7.5
    assert load_config(path).change_tolerance == 6


def test_a_value_the_daemon_would_reject_is_not_written(gui, tmp_path, monkeypatch):
    errors = []
    monkeypatch.setattr("tkinter.messagebox.showerror",
                        lambda title, message, **k: errors.append(message))
    path = tmp_path / "config.toml"
    configio.save(path, configio.default_document(), backup=False)
    gui.config_path = path
    gui.load_config(quiet=True)
    before = path.read_text(encoding="utf-8")

    settings = _tab(gui, "SettingsTab")
    for field_path, _setting, variable in settings._fields:
        if field_path == ("app", "loop_hz"):
            variable.set("0")
    settings.save()
    assert errors and path.read_text(encoding="utf-8") == before


def test_a_rejected_save_leaves_the_window_holding_the_old_settings(gui, tmp_path,
                                                                    monkeypatch):
    """Otherwise pressing Start next would use a config nothing had accepted."""
    monkeypatch.setattr("tkinter.messagebox.showerror", lambda *a, **k: None)
    path = tmp_path / "config.toml"
    configio.save(path, configio.default_document(), backup=False)
    gui.config_path = path
    gui.load_config(quiet=True)
    before = gui.document["app"]["loop_hz"]

    settings = _tab(gui, "SettingsTab")
    for field_path, _setting, variable in settings._fields:
        if field_path == ("app", "loop_hz"):
            variable.set("0")
    settings.save()
    assert gui.document["app"]["loop_hz"] == before
    assert gui.validate_document() == ""


def test_a_rejected_geometry_leaves_the_window_holding_the_old_one(gui, tmp_path,
                                                                  monkeypatch):
    monkeypatch.setattr("tkinter.messagebox.showerror", lambda *a, **k: None)
    path = tmp_path / "config.toml"
    configio.save(path, configio.default_document(), backup=False)
    gui.config_path = path
    gui.load_config(quiet=True)
    before = gui.document["display"]["pfd"]["geometry"]["y"]

    calibrate = _tab(gui, "CalibrateTab")
    calibrate.display.set("pfd")
    calibrate._geometry = StripGeometry(y=0.99, h=0.5)
    calibrate.save()
    assert gui.document["display"]["pfd"]["geometry"]["y"] == before


def test_the_board_is_rebuilt_when_the_strip_gains_or_loses_cells(gui):
    run = _tab(gui, "RunTab")
    assert run._boards["pfd"].cells == 12
    configio.set_in(gui.document, ("display", "pfd", "geometry", "cells"), 6)
    gui.notify_config_changed()
    assert run._boards["pfd"].cells == 6


def test_the_raw_editor_shows_the_file_as_it_is_on_disk(gui, tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("# my notes\n[app]\nloop_hz = 2.0\n", encoding="utf-8")
    gui.config_path = path
    gui.load_config(quiet=True)
    assert "# my notes" in _tab(gui, "SettingsTab").raw.get("1.0", "end-1c")


# -- the other tabs --------------------------------------------------------


def test_the_window_list_is_parsed_and_can_be_applied(gui):
    """Built from real WindowInfos, not from two lines typed into the test.

    They were typed in, and went stale the moment the listing grew a column:
    the sample still looked like a window list, so the test failed on the count
    rather than on anything that told you the format had moved. Formatting the
    real object is what the neighbouring test does, and it is why that one
    survived the same change.
    """
    from glasslinkxp.capture import WindowInfo

    listed = [
        WindowInfo(hwnd=0x10F42, title="G1000 PFD (Cessna)", class_name="X-System",
                   width=1288, height=832, pid=1234, x=0, y=0),
        WindowInfo(hwnd=0x10F43, title="G1000 MFD (Cessna)", class_name="X-System",
                   width=1288, height=832, pid=1234, x=1288, y=0),
    ]
    windows = _tab(gui, "WindowsTab")
    windows._parse(0, ["2 of 40 visible top-level windows", *(f"  {w}" for w in listed)])
    rows = windows.tree.get_children()
    assert len(rows) == 2
    windows.tree.selection_set(rows[0])
    windows.target.set("pfd")
    windows.apply()
    assert gui.document["display"]["pfd"]["window_title"] == "G1000 PFD (Cessna)"


def test_a_window_whose_title_has_an_apostrophe_is_listed(gui):
    """It was dropped, and the tab said "No windows matched" with the line
    plainly visible above it. Built from a real WindowInfo, because a sample
    typed into a test is what hid this in the first place."""
    from glasslinkxp.capture import WindowInfo

    window = WindowInfo(hwnd=0x10F42, title="Cirrus SR22's PFD", class_name="X-Plane",
                        width=1288, height=832, pid=1234)
    windows = _tab(gui, "WindowsTab")
    windows._parse(0, ["1 of 40 visible top-level windows", f"  {window}"])

    rows = windows.tree.get_children()
    assert len(rows) == 1
    assert windows.tree.item(rows[0], "values")[0] == window.title
    windows.tree.selection_set(rows[0])
    windows.target.set("pfd")
    windows.apply()
    assert gui.document["display"]["pfd"]["window_title"] == window.title


def test_the_calibration_suggestion_is_read_from_the_output(gui):
    calibrate = _tab(gui, "CalibrateTab")
    calibrate._parse(0, [
        "[pfd] frame 1280x800 source=image",
        "  configured : x=0.0500 y=0.9150 w=0.9000 h=0.0550",
        "  auto-detect: x=0.0273 y=0.9150 w=0.9461 h=0.0675",
        "[mfd] frame 1280x800 source=image",
        "  auto-detect: no dark softkey band found",
    ])
    assert calibrate._suggested["pfd"]["w"] == 0.9461
    assert "mfd" not in calibrate._suggested
    calibrate.display.set("pfd")
    calibrate._apply_suggestion()
    assert calibrate._fields["x"].get() == "0.0273"
    assert calibrate._geometry.w == 0.9461


def test_the_auto_detect_button_is_dead_until_there_is_a_suggestion(gui):
    calibrate = _tab(gui, "CalibrateTab")
    assert str(calibrate.auto_button.cget("state")) == "disabled"
    calibrate.display.set("pfd")
    calibrate._parse(0, ["[pfd] frame 1280x800",
                         "  auto-detect: x=0.1 y=0.2 w=0.3 h=0.4"])
    assert str(calibrate.auto_button.cget("state")) == "normal"


def test_typing_a_number_moves_the_boxes(gui):
    calibrate = _tab(gui, "CalibrateTab")
    calibrate._fields["x"].set("0.25")
    calibrate._from_fields()
    assert calibrate._geometry.x == 0.25
    assert calibrate.picture._geometry.x == 0.25
    assert calibrate.closeup._geometry.x == 0.25


def test_moving_the_boxes_updates_the_numbers(gui):
    calibrate = _tab(gui, "CalibrateTab")
    calibrate.set_geometry(replace(calibrate._geometry, y=0.5))
    assert calibrate._fields["y"].get() == "0.5"


def test_a_number_that_is_not_a_number_is_refused_not_swallowed(gui):
    calibrate = _tab(gui, "CalibrateTab")
    before = calibrate._geometry
    calibrate._fields["x"].set("left a bit")
    calibrate._from_fields()
    assert calibrate._geometry == before
    assert "not a number" in gui.status._text.get()


def test_saving_writes_the_geometry_that_is_on_screen(gui, tmp_path):
    from glasslinkxp.config import load_config

    path = tmp_path / "config.toml"
    configio.save(path, configio.default_document(), backup=False)
    gui.config_path = path
    gui.load_config(quiet=True)
    calibrate = _tab(gui, "CalibrateTab")
    calibrate.display.set("pfd")
    calibrate.set_geometry(replace(calibrate._geometry, x=0.0273, w=0.9461))
    calibrate.save()
    geometry = load_config(path).display("pfd").geometry
    assert (geometry.x, geometry.w) == (0.0273, 0.9461)


def test_a_geometry_off_the_edge_of_the_frame_is_refused(gui, tmp_path, monkeypatch):
    """Clamping should make this unreachable; the check is the backstop."""
    errors = []
    monkeypatch.setattr("tkinter.messagebox.showerror",
                        lambda title, message, **k: errors.append(message))
    path = tmp_path / "config.toml"
    configio.save(path, configio.default_document(), backup=False)
    gui.config_path = path
    gui.load_config(quiet=True)
    calibrate = _tab(gui, "CalibrateTab")
    calibrate.display.set("pfd")
    calibrate._geometry = StripGeometry(y=0.99, h=0.5)
    calibrate.save()
    assert errors


# -- one calibration for both displays -------------------------------------


@pytest.fixture
def calibrated(gui, tmp_path):
    """The Calibrate tab, with a real config file open."""
    path = tmp_path / "config.toml"
    configio.save(path, configio.default_document(), backup=False)
    gui.config_path = path
    gui.load_config(quiet=True)
    return gui, _tab(gui, "CalibrateTab"), path


def test_a_fresh_configuration_links_the_displays(calibrated):
    _gui, calibrate, _path = calibrated
    assert calibrate.follow.get() is True
    assert calibrate.source_display() == "pfd"
    assert calibrate.follower_displays() == ["mfd"]


def test_the_follower_shows_a_panel_instead_of_the_editor(calibrated):
    _gui, calibrate, _path = calibrated
    calibrate.display.set("mfd")
    calibrate.refresh()
    assert calibrate.is_following()
    assert calibrate.following_panel.winfo_manager() == "pack"
    assert calibrate.editor.winfo_manager() == ""
    assert "PFD" in calibrate.following_title.cget("text")


def test_the_source_display_still_gets_the_editor(calibrated):
    _gui, calibrate, _path = calibrated
    calibrate.display.set("pfd")
    calibrate.refresh()
    assert not calibrate.is_following()
    assert calibrate.editor.winfo_manager() == "pack"


def test_saving_the_source_writes_the_follower_too(calibrated):
    from glasslinkxp.config import load_config

    _gui, calibrate, path = calibrated
    calibrate.display.set("pfd")
    calibrate.refresh()
    assert calibrate.save_targets() == ["pfd", "mfd"]
    calibrate.set_geometry(replace(StripGeometry(), x=0.0273, w=0.9461))
    calibrate.save()

    config = load_config(path)
    assert config.display("pfd").geometry == config.display("mfd").geometry
    assert config.display("mfd").geometry.x == 0.0273


def test_the_save_button_says_where_it_is_going(calibrated):
    _gui, calibrate, _path = calibrated
    calibrate.display.set("pfd")
    calibrate.refresh()
    assert "PFD and MFD" in calibrate.save_button.cget("text")
    calibrate._stop_following()
    assert calibrate.save_button.cget("text") == "Save to the configuration"


def test_unticking_gives_the_follower_its_own_calibration(calibrated):
    from glasslinkxp.config import load_config

    _gui, calibrate, path = calibrated
    calibrate.display.set("pfd")
    calibrate.refresh()
    calibrate.set_geometry(replace(StripGeometry(), x=0.0273))
    calibrate.save()

    calibrate.display.set("mfd")
    calibrate.refresh()
    calibrate._stop_following()
    assert not calibrate.is_following()
    assert calibrate.editor.winfo_manager() == "pack"
    assert calibrate.save_targets() == ["mfd"]

    calibrate.set_geometry(replace(StripGeometry(), x=0.10))
    calibrate.save()
    config = load_config(path)
    assert config.display("pfd").geometry.x == 0.0273
    assert config.display("mfd").geometry.x == 0.10


def test_the_choice_is_remembered(calibrated):
    gui, calibrate, _path = calibrated
    calibrate._stop_following()
    assert gui.prefs["follow_first_display"] is False
    calibrate.follow.set(True)
    calibrate._follow_changed()
    assert gui.prefs["follow_first_display"] is True


def test_a_configuration_already_calibrated_apart_is_not_linked(gui, tmp_path):
    """The safety net: with no stored choice, the numbers decide.

    Somebody who calibrated their MFD separately before this existed must not
    have that work quietly overwritten the first time they open the window.
    """
    document = configio.default_document()
    configio.set_geometry(document, "mfd", StripGeometry(x=0.2, y=0.8, w=0.5, h=0.1))
    path = tmp_path / "config.toml"
    configio.save(path, document, backup=False)
    gui.prefs["follow_first_display"] = None
    gui.config_path = path
    gui.load_config(quiet=True)

    calibrate = _tab(gui, "CalibrateTab")
    assert calibrate.follow.get() is False
    calibrate.display.set("mfd")
    calibrate.refresh()
    assert not calibrate.is_following()


def test_a_stored_choice_beats_the_guess(gui, tmp_path):
    document = configio.default_document()
    configio.set_geometry(document, "mfd", StripGeometry(x=0.2, w=0.5))
    path = tmp_path / "config.toml"
    configio.save(path, document, backup=False)
    gui.prefs["follow_first_display"] = True
    gui.config_path = path
    gui.load_config(quiet=True)
    assert _tab(gui, "CalibrateTab").follow.get() is True


def test_the_editing_buttons_are_off_while_following(calibrated):
    """They would act on an editor that is not on screen."""
    _gui, calibrate, _path = calibrated
    calibrate.display.set("mfd")
    calibrate.refresh()
    assert str(calibrate.draw_button.cget("state")) == "disabled"
    calibrate.display.set("pfd")
    calibrate.refresh()
    assert str(calibrate.draw_button.cget("state")) == "normal"


def test_a_single_display_configuration_offers_no_checkbox(gui, tmp_path):
    document = configio.default_document()
    del document["display"]["mfd"]
    path = tmp_path / "config.toml"
    configio.save(path, document, backup=False)
    gui.config_path = path
    gui.load_config(quiet=True)
    calibrate = _tab(gui, "CalibrateTab")
    assert calibrate.follower_displays() == []
    assert calibrate.follow_box.winfo_manager() == ""
    assert calibrate.save_targets() == ["pfd"]


def test_the_colour_table_is_parsed(gui):
    colors = _tab(gui, "ColorsTab")
    colors._parse(0, [
        "[pfd]  ring = outer 15% of each cell",
        " cell     B   G   R      H   S   V   class    bg",
        "    1    10  10  10      0   0  10   black      0",
        "    2   250 250 250      0   0 250   white      1",
    ])
    rows = colors.tree.get_children()
    assert len(rows) == 2
    assert colors.tree.item(rows[1], "values")[4] == "white"


def test_a_recorded_page_can_be_appended_to_the_pages_file(gui, tmp_path, monkeypatch):
    """PagesTab is not shown in the notebook (see TAB_CLASSES), but the class
    itself is still exercised directly here rather than dropped along with it."""
    from glasslinkxp.gui.tabs import PagesTab

    monkeypatch.setattr("tkinter.messagebox.askokcancel", lambda *a, **k: True)
    pages = PagesTab(gui)
    screens = tmp_path / "screens.toml"
    screens.write_text("# pages\n", encoding="utf-8")
    configio.set_in(gui.document, ("ocr", "screens_file"), str(screens))
    pages._captured(0, [
        "some preamble that is not part of the block",
        "[[screen]]",
        'name = "xpdr-code"',
        'display = "pfd"',
        'labels = { 1 = "0", 2 = "1" }',
        "",
    ])
    assert pages._block[0] == "[[screen]]"
    pages.append_page()
    text = screens.read_text(encoding="utf-8")
    assert 'name = "xpdr-code"' in text
    assert "preamble" not in text
    # It appends: whatever was already recorded stays.
    assert text.startswith("# pages")


def test_the_vocabulary_tab_edits_the_file_the_daemon_reads(gui, tmp_path):
    labels = tmp_path / "labels.txt"
    labels.write_text("INSET\n", encoding="utf-8")
    configio.set_in(gui.document, ("ocr", "labels_file"), str(labels))
    vocabulary = _tab(gui, "VocabularyTab")
    vocabulary.reload()
    assert vocabulary.text.get("1.0", "end-1c").strip() == "INSET"
    vocabulary.text.insert("end", "NEW LABEL\n")
    vocabulary.save()
    assert "NEW LABEL" in labels.read_text(encoding="utf-8")


def test_a_relative_path_in_the_config_resolves_beside_the_config(gui, tmp_path):
    from glasslinkxp.gui.tabs import config_path_setting

    gui.config_path = tmp_path / "config.toml"
    configio.set_in(gui.document, ("ocr", "labels_file"), "my-labels.txt")
    assert config_path_setting(gui, "labels_file") == tmp_path / "my-labels.txt"
