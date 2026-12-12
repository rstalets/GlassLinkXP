"""The window itself: its frame, the Monitor, Stream Deck and Settings pages,
and how it runs its children.

Tk needs a display, so these skip where there is not one. Run them headlessly
with:  xvfb-run -a python -m pytest tests/test_gui_app.py
"""

import sys
from pathlib import Path

import pytest

from glasslinkxp import monitor as states
from glasslinkxp.color import BLACK, RED, WHITE
from glasslinkxp.config import StripGeometry, load_config
from glasslinkxp.gui import commands, configio, prefs, schema
from glasslinkxp.gui.runner import Failed, Finished, Line, Started

tk = pytest.importorskip("tkinter")

SHIPPED = Path(__file__).resolve().parents[1] / "src"

#: Everything the window does not show, with notes: what a save must keep.
CONFIG = """\
# my notes
[app]
loop_hz = 3.5

[display.pfd]
window_title = "pilot-1000"

[display.mfd]
window_title = "center-1000"

[ocr]
psm = 8  # better here
"""


@pytest.fixture
def window(tmp_path, monkeypatch):
    """``make(...)`` builds a window, isolated from the real preferences, the
    checkout and the registry."""
    from glasslinkxp.gui.app import build

    monkeypatch.setattr(prefs, "prefs_path", lambda: tmp_path / "gui.json")
    monkeypatch.setattr(prefs, "project_root", lambda: tmp_path)
    roots = []

    def make(config=CONFIG, *, page="monitor", size="1100x720"):
        path = None
        if config is not None:
            path = tmp_path / "config.toml"
            path.write_text(config, encoding="utf-8")
        try:
            root = tk.Tk()
        except tk.TclError as exc:  # pragma: no cover - depends on the machine
            pytest.skip(f"no display available for Tk ({exc})")
        roots.append(root)
        app = build(root, path, monitor=False, registry=None)
        # Never a real one: X-Plane may be running on this machine, and the
        # daemon would publish to it and arrange its windows.
        app.started = []
        app.daemon.start = lambda command, cwd=None: app.started.append(command)
        root.geometry(f"{size}+0+0")
        app.show_page(page)
        root.update()
        return app

    yield make
    for root in roots:
        try:
            root.destroy()
        except tk.TclError:
            pass


@pytest.fixture
def gui(window):
    return window()


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


def said(app):
    """What the status bar says."""
    return app.status.label.cget("text")


def asked(app, monkeypatch):
    """Every one-shot command the window runs, without running any."""
    started = []
    monkeypatch.setattr(app.task, "start", lambda command, cwd=None: started.append(command[3:]))
    return started


# -- the frame ---------------------------------------------------------------------


def test_every_page_opens_and_is_marked_in_the_menu(gui):
    from glasslinkxp.gui import tabs

    assert [entry[1] for entry in gui.menu.entries] == [
        "Monitor", "Aircraft", "Strip position", "Stream Deck", "Settings"]
    for page in tabs.PAGES:
        gui.show_page(page.key)
        gui.root.update()
        assert gui.pages.current == gui.menu.active == page.key
        assert gui.page(page.key).on_screen
        assert [p.on_screen for p in gui.pages.pages.values()].count(True) == 1
    assert gui.poll_failures == 0


def test_a_click_in_the_menu_opens_that_page(gui):
    gui.menu.event_generate("<Button-1>", x=40, y=int(gui.menu.winfo_fpixels("1i") / 96 * 60))
    assert gui.pages.current == gui.menu.entries[1][0]


def test_the_hamburger_folds_the_menu_and_it_stays_folded(window):
    app = window()
    app.toggle_menu()
    assert app.menu.collapsed
    app.root.geometry("1150x720")
    app.root.update()
    assert app.menu.collapsed, "a wide window does not undo the choice"
    app.on_close()
    assert window().menu.collapsed


def test_a_narrow_window_folds_the_menu_by_itself(gui):
    from glasslinkxp.gui.app import NARROW
    from glasslinkxp.gui.theme import px

    gui.root.minsize(1, 1)
    gui.root.geometry(f"{px(NARROW) - 20}x720")
    gui.root.update()
    assert gui.menu.collapsed
    gui.root.geometry(f"{px(NARROW) + 20}x720")
    gui.root.update()
    assert not gui.menu.collapsed
    assert gui.prefs["menu_collapsed"] is False, "that was the window's doing, not a choice"


def test_the_window_opens_on_the_page_it_was_left_on(window):
    app = window(page="settings")
    app.on_close()
    assert window(page="").pages.current == "settings"


def test_the_smallest_window_fits_a_laptop_at_175_percent():
    from glasslinkxp.gui.app import SMALLEST

    assert SMALLEST[0] <= 1920 / 1.75 and SMALLEST[1] <= 1080 / 1.75 - 48


@pytest.mark.skipif(sys.platform != "win32", reason="measured in the fonts Windows has")
def test_every_label_there_is_reads_in_full_in_the_smallest_window(window):
    from glasslinkxp.config import PACKAGE_DIR
    from glasslinkxp.gui.app import SMALLEST
    from glasslinkxp.gui.theme import px
    from glasslinkxp.gui.widgets import PageRow
    from glasslinkxp.ocr import parse_labels

    labels = parse_labels((PACKAGE_DIR / "labels.txt").read_text(encoding="utf-8"))
    app = window(size="x".join(str(px(size)) for size in SMALLEST))
    rows = [labels[i:i + 12] for i in range(0, len(labels), 12)]
    for row in rows:
        app.page("monitor").boards["pfd"].show(row, [BLACK] * 12)
        app.root.update()
        for cell, label in enumerate(row, start=1):
            drawn = app.page("monitor").boards["pfd"].drawn(cell)[0]
            assert drawn.replace("\n", " ") == label
    app.show_page("aircraft")
    pages = app.page("aircraft").form.pages
    pages.show([("PFD", [PageRow(str(i), dict(enumerate(row, start=1)))
                         for i, row in enumerate(rows)])])
    app.root.update()
    shown = [pages.itemcget(item, "text").replace("\n", " ") for item in pages.find_withtag("key")]
    assert shown == labels


def test_no_themed_control_stretches_with_the_window(window):
    """Sun Valley draws a ttk control by tiling images over it, so one that
    stretches costs tens of milliseconds on every step of a resize. The
    measurement is in docs/GUI.md."""
    app = window()
    app.page("settings").toggle_advanced()
    wide, narrow = {}, {}
    for sizes, size in ((narrow, "1100x720"), (wide, "1500x950")):
        app.root.geometry(size)
        for page in app.pages.pages:
            app.show_page(page)
            app.root.update()
            for widget in descendants(app.root):
                if widget.winfo_viewable() and widget.winfo_class().startswith("T") \
                        and widget.winfo_class() not in ("Text", "Toplevel"):
                    sizes[str(widget)] = (widget.winfo_class(), widget.winfo_width(),
                                          widget.winfo_height())
    assert narrow and {k: v for k, v in wide.items() if k in narrow and narrow[k] != v} == {}


def test_the_status_bar_keeps_its_place_whatever_the_page_wants(gui):
    gui.page("monitor").follow.set(True)
    gui.page("monitor")._follow_changed()
    gui.root.geometry("900x560")
    gui.root.update()
    assert gui.status.winfo_height() > 10
    assert gui.status.winfo_y() + gui.status.winfo_height() == gui.root.winfo_height()


# -- the configuration file -----------------------------------------------------------


def test_a_first_run_writes_the_shipped_example(window, tmp_path, monkeypatch):
    monkeypatch.setattr(prefs, "example_config", lambda: SHIPPED / "config.example.toml")
    app = window(None)
    assert app.config_path == tmp_path / "config.toml"
    assert app.config_path.read_text(encoding="utf-8") == \
        (SHIPPED / "config.example.toml").read_text(encoding="utf-8")
    assert app.document["display"]["pfd"]["window_title"]


def test_a_config_that_is_not_utf_8_still_opens_the_window(window, tmp_path):
    (tmp_path / "config.toml").write_bytes("[app]\nloop_hz = 12\n".encode("utf-16"))
    app = window(None)
    assert "UTF-8" in said(app)
    assert app.document == configio.default_document()
    app.page("monitor").start()
    assert not app.daemon.is_running
    assert "UTF-8" in app.page("monitor").detail_label.cget("text")
    assert app.page("monitor").fix_link.cget("text") == "Open file"


def test_saving_a_setting_changes_that_and_restarts_the_daemon(gui, monkeypatch):
    restarted = []
    monkeypatch.setattr(type(gui.daemon), "is_running", property(lambda self: True))
    monkeypatch.setattr(gui, "restart_daemon", lambda: restarted.append(True))
    assert gui.save_settings({("app", "loop_hz"): 9.0})
    assert gui.config_path.read_text(encoding="utf-8") == CONFIG.replace("3.5", "9.0")
    assert gui.document["app"]["loop_hz"] == 9.0
    assert restarted == [True]


def test_a_value_the_daemon_would_refuse_is_not_written(gui):
    assert not gui.save_settings({("app", "loop_hz"): 0.0})
    assert "Not saved" in said(gui)
    assert gui.config_path.read_text(encoding="utf-8") == CONFIG
    assert gui.document["app"]["loop_hz"] == 3.5


def test_a_save_builds_on_what_an_editor_has_just_written(gui):
    """The window has not noticed yet; its own copy must not win."""
    gui.config_path.write_text(CONFIG.replace("psm = 8", "psm = 6"), encoding="utf-8")
    gui.save_settings({("app", "loop_hz"): 9.0})
    assert load_config(gui.config_path).ocr.psm == 6


def test_a_change_made_in_an_editor_is_taken_up(gui):
    gui.config_path.write_text(CONFIG.replace("3.5", "14.25"), encoding="utf-8")
    gui.watch_files()
    assert gui.document["app"]["loop_hz"] == 14.25
    gui.show_page("settings")
    assert gui.page("settings").rate.get() == "14.25"


def test_a_file_saved_half_edited_changes_nothing_but_the_status(gui):
    gui.config_path.write_text("[app\n", encoding="utf-8")
    gui.watch_files()
    assert gui.document["app"]["loop_hz"] == 3.5
    assert "config.toml" in said(gui)


def test_the_windows_own_saves_are_not_taken_for_somebody_elses(gui, monkeypatch):
    gui.save_settings({("app", "loop_hz"): 9.0})
    monkeypatch.setattr(gui, "load_config", lambda: pytest.fail("read its own save back"))
    gui.watch_files()


#: Values of the wrong type or shape, each in a file that is valid TOML.
WRONG = {
    "cells": '[display.pfd.geometry]\ncells = "12"\n',
    "position": '[display.pfd.geometry]\nx = "0.14"\n',
    "size": "[window_management]\nsize = 1280\n",
    "rate": '[app]\nloop_hz = "fast"\n',
    "label width": '[publish]\nfield_width = "wide"\n',
    "address": "[publish]\nbase_url = 5\n",
    "title": "[display.pfd]\nwindow_title = 5\n",
    "in use": '[display.pfd]\nenabled = "no"\n',
    "display": 'display = "pfd"\n',
    "displays": "[display]\npfd = 3\n",
    "no such list": "display = {}\n",
    "app": "app = 3\n",
    "boxes": "radios = 3\n",
    "box": '[radios.pfd]\ncom = "here"\n',
    "labels": "[ocr]\nlabels_file = 5\n",
    "folder": "[app]\nprofiles_dir = 5\n",
    "reading": '[ocr]\nblank_contrast = "a"\nsharpen_ladder = 3\n',
    "broken": "[app\n",
}


@pytest.mark.parametrize("name", WRONG)
def test_the_window_opens_whatever_the_file_holds(window, name):
    """On every page: the page it was left on is the one it opens, so one that
    raised kept the window from ever opening again, without a word."""
    from glasslinkxp.gui import tabs

    for page in tabs.PAGES:
        app = window(WRONG[name], page=page.key)
        assert app.pages.current == page.key
        assert app.poll_failures == 0, app.last_poll_error


@pytest.mark.parametrize("name", ["cells", "position", "rate"])
def test_a_wrong_value_is_treated_like_a_file_that_does_not_parse(window, name):
    app = window(WRONG[name])
    assert app.config_problem()
    assert app.document == configio.default_document()
    app.page("monitor").start()
    assert app.started == []
    assert app.page("monitor").fix_link.cget("text") == "Open file"


def test_a_wrong_value_saved_while_it_is_open_changes_nothing_but_the_status(gui):
    gui.config_path.write_text(CONFIG.replace("3.5", '"fast"'), encoding="utf-8")
    gui.watch_files()
    assert gui.document["app"]["loop_hz"] == 3.5
    assert said(gui)


def test_a_page_that_fails_does_not_take_the_window_with_it(gui, monkeypatch):
    page = gui.page("settings")
    monkeypatch.setattr(page, "refresh", lambda: 1 / 0)
    gui.show_page("settings")
    gui.notify_config_changed()
    assert gui.pages.current == "settings" and gui.poll_failures == 2
    assert "ZeroDivisionError" in said(gui)


def test_mending_the_file_starts_what_it_stopped(window):
    app = window("[app\n")
    monitor = app.page("monitor")
    monitor.start()
    assert app.started == [] and monitor.detail_label.cget("text")
    app.config_path.write_text("[app]\nloop_hz = \"fast\"\n", encoding="utf-8")
    app.watch_files()
    assert app.started == [], "still wrong"
    app.config_path.write_text(CONFIG, encoding="utf-8")
    app.watch_files()
    assert len(app.started) == 1
    assert "will not load" not in monitor.detail_label.cget("text")


def test_a_daemon_that_failed_is_tried_again_after_a_change_and_a_stopped_one_is_not(gui, monitor):
    monitor.on_event(Finished(0))                       # Stop, in the tray
    gui.save_settings({("app", "loop_hz"): 9.0})
    assert gui.started == []
    monitor._set_running(True)
    monitor.on_event(Line("12:00:00 ERROR   glasslinkxp: no display is enabled"))
    monitor.on_event(Finished(2))
    gui.save_settings({("app", "loop_hz"): 10.0})
    assert len(gui.started) == 1


def test_a_config_edit_is_noticed_though_a_profile_was_saved_first(gui):
    """Both inside one look at the files: noting the profile must not mark the
    settings file, unread, as seen."""
    gui.config_path.write_text(CONFIG.replace("3.5", "14.25"), encoding="utf-8")
    gui.notify_profiles_changed()
    gui.watch_files()
    assert gui.document["app"]["loop_hz"] == 14.25


def test_a_config_edit_is_noticed_though_a_label_was_added_first(window):
    app = window(CONFIG.replace("psm = 8", 'labels_file = "labels.txt"\npsm = 8'))
    (app.config_path.parent / "labels.txt").write_text("A\n", encoding="utf-8")
    text = app.config_path.read_text(encoding="utf-8")
    app.config_path.write_text(text.replace("3.5", "14.25"), encoding="utf-8")
    app.learn_labels(["NEW"])
    app.watch_files()
    assert app.document["app"]["loop_hz"] == 14.25


# -- closing -----------------------------------------------------------------------------


def test_closing_with_something_unsaved_asks_once(gui, monkeypatch):
    asks, answer = [], [False]
    monkeypatch.setattr("tkinter.messagebox.askokcancel",
                        lambda _title, text, **k: asks.append(text) or answer[0])
    gui.show_page("aircraft")
    gui.page("aircraft").open_page(None)
    editor = gui.page("aircraft").page_editor
    editor.fields[1].insert(0, "SYSTEM")
    editor._typed(1)
    gui.page("strip").entered()
    gui.page("strip").set_geometry(StripGeometry(x=0.3, w=0.5))
    gui.show_page("settings")
    gui.on_close()
    assert len(asks) == 1 and "softkey page" in asks[0] and "strip position" in asks[0]
    assert not gui.quitting and gui.pages.current == "aircraft", "shown what it was about"
    answer[0] = True
    gui.on_close()
    assert gui.quitting


def test_closing_with_nothing_unsaved_asks_nothing(gui, monkeypatch):
    monkeypatch.setattr("tkinter.messagebox.askokcancel",
                        lambda *a, **k: pytest.fail("there is nothing to lose"))
    gui.show_page("aircraft")
    gui.page("aircraft").open_page(None)
    gui.on_close()
    assert gui.quitting


def test_a_box_being_typed_in_applies_when_the_window_moves_on(window):
    app = window(page="settings")
    settings = app.page("settings")
    settings.toggle_advanced()
    app.root.focus_force()
    settings.rate.focus_force()
    app.root.update()
    settings.rate.delete(0, "end")
    settings.rate.insert(0, "12.5")
    app.show_page("monitor")
    assert load_config(app.config_path).loop_hz == 12.5


# -- running the daemon ------------------------------------------------------------------


def test_the_daemon_is_started_holding_a_stdin_it_stops_on(gui, monkeypatch):
    """The flag that makes it stop when its stdin closes, and the pipe that
    closes: either alone would be a daemon that stops at once, or never."""
    started = []
    monkeypatch.setattr(gui.daemon, "start", lambda command, cwd=None: started.append(command))
    gui.page("monitor").start()
    assert commands.STOP_ON_EOF in started[0]
    assert gui.daemon.stop_by_closing_stdin is True
    assert gui.task.stop_by_closing_stdin is False


def test_what_the_daemon_is_started_with(gui, monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(gui.daemon, "start", lambda command, cwd=None: started.append(command))
    gui.verbose.set(True)
    gui.publish.set(False)
    gui.image_source.set(str(tmp_path))
    gui.page("monitor").start()
    (command,) = started
    assert "-v" in command and command[command.index("--publisher") + 1] == "console"
    assert command[command.index("--image") + 1] == str(tmp_path)


def test_a_restart_waits_for_the_old_daemon_to_go(gui, monkeypatch):
    """It holds the capture sessions until it has shut down; and the window
    does not freeze meanwhile, so the stop is on another thread."""
    import threading

    started, stopping = [], threading.Event()
    running = [True]
    monkeypatch.setattr(type(gui.daemon), "is_running", property(lambda self: running[0]))
    monkeypatch.setattr(gui.daemon, "stop", stopping.wait)
    monkeypatch.setattr(gui, "request_start", lambda: started.append(True))
    gui.restart_daemon()
    gui.restart_daemon()           # a second change while it is stopping
    gui.root.update()
    assert started == []
    stopping.set()
    running[0] = False
    gui.page("monitor").on_event(Finished(0))
    gui.root.update()
    assert started == [True]


@pytest.mark.parametrize("presses, starts", [
    (["restart", "stop"], []),
    (["stop", "restart"], []),
    (["stop", "start"], [True]),
])
def test_the_trays_last_word_wins_while_the_daemon_is_stopping(gui, monkeypatch, presses,
                                                               starts):
    """Stopping takes seconds, and a setting saved or a button pressed in them
    started again what had just been stopped."""
    import threading

    from glasslinkxp.gui import tray

    started, stopping = [], threading.Event()
    running = [True]
    monkeypatch.setattr(type(gui.daemon), "is_running", property(lambda self: running[0]))
    monkeypatch.setattr(gui.daemon, "stop", stopping.wait)
    monkeypatch.setattr(gui, "request_start", lambda: started.append(True))
    does = {"restart": gui.restart_daemon,
            "stop": lambda: gui.handle_action(tray.STOP),
            "start": lambda: gui.handle_action(tray.START)}
    for press in presses:
        does[press]()
    stopping.set()
    running[0] = False
    gui.page("monitor").on_event(Finished(0))
    gui.root.update()
    assert started == starts


def test_only_one_one_shot_runs_at_a_time_and_the_rest_wait(gui, monkeypatch):
    """Nobody is told to wait and press again: it runs when it can, and a
    newer request for the same thing takes the place of one still waiting."""
    started = asked(gui, monkeypatch)
    done = []

    def ask(spec, name):
        gui.run_task(spec, {"name": name} if spec is commands.SCREEN_TEMPLATE else {},
                     lambda worked, lines: done.append((name, worked, lines)))

    ask(commands.CALIBRATE, "first")
    ask(commands.SCREEN_TEMPLATE, "old")
    ask(commands.DUMP_RADIOS, "boxes")
    ask(commands.SCREEN_TEMPLATE, "new")
    assert [command[2] for command in started] == ["calibrate"]
    gui._task_event(Line("a line"))
    for _ in range(3):
        gui._task_event(Finished(0))
    assert [command[2] for command in started] == ["calibrate", "dump-radios", "screen-template"]
    assert "new" in started[-1]
    assert [name for name, _w, _l in done] == ["first", "boxes", "new"]
    assert done[0] == ("first", True, ["a line"])
    assert not gui.busy


def test_the_frame_source_goes_to_every_command_that_takes_one(gui, monkeypatch, tmp_path):
    started = asked(gui, monkeypatch)
    gui.image_source.set(str(tmp_path))
    gui.run_task(commands.CALIBRATE)
    assert started[0][started[0].index("--image") + 1] == str(tmp_path)


def test_a_failed_command_says_the_real_reason(gui, monkeypatch):
    asked(gui, monkeypatch)
    results = []
    gui.run_task(commands.CALIBRATE, {}, lambda worked, lines: results.append(worked))
    gui._task_event(Line("10:00:00 ERROR   glasslinkxp: no visible window title contains 'x'"))
    gui._task_event(Line("10:00:00 INFO    glasslinkxp: closing"))
    gui._task_event(Finished(2))
    assert results == [False]
    assert said(gui) == "no visible window title contains 'x'"


def test_a_command_that_will_not_start_does_not_hold_up_the_next(gui, monkeypatch):
    started = asked(gui, monkeypatch)
    results = []
    gui.run_task(commands.CALIBRATE, {}, lambda worked, lines: results.append(worked))
    gui.run_task(commands.DUMP_RADIOS)
    gui._task_event(Failed("could not start command: no such file"))
    assert results == [False] and len(started) == 2


# -- the poll loop has to outlive its own handlers ---------------------------------------
#
# Tkinter catches an exception raised in an `after` callback, so a reschedule
# skipped by one stops the polling for good while the window looks healthy.


def test_the_poll_loop_keeps_running_when_a_handler_raises(gui, monkeypatch):
    import time

    from glasslinkxp.gui import app as app_module

    monkeypatch.setattr(app_module, "POLL_MS", 1)
    ticks = []

    def drain(limit=500):
        ticks.append(len(ticks) + 1)
        return [Line("[pfd] 1:INSET")] if len(ticks) == 3 else []

    monkeypatch.setattr(gui.daemon, "drain", drain)
    gui._daemon_sink = lambda event: (_ for _ in ()).throw(RuntimeError("handler exploded"))
    # Driven through the loop the window started for itself, and only that one:
    # a second chain of `after` callbacks would hide the death of the first.
    deadline = time.monotonic() + 5.0
    while len(ticks) < 20 and time.monotonic() < deadline:
        gui.root.update()
        time.sleep(0.001)
    assert len(ticks) >= 20


def test_a_handler_that_raises_is_said_out_loud_rather_than_swallowed(gui, monkeypatch):
    scheduled = []
    monkeypatch.setattr(gui.root, "after", lambda ms, fn: scheduled.append((ms, fn)))
    monkeypatch.setattr(gui.daemon, "drain", lambda limit=500: [Line("[pfd] 1:INSET")])
    gui._daemon_sink = lambda event: (_ for _ in ()).throw(RuntimeError("handler exploded"))
    gui._poll()
    assert gui.poll_failures == 1
    assert "handler exploded" in gui.last_poll_error
    assert "handler exploded" in said(gui)
    assert scheduled and scheduled[-1][1] == gui._poll


def test_one_raising_handler_does_not_lose_the_rest_of_its_batch(gui, monkeypatch):
    """The Finished that starts a restart can be in the same batch as a line a
    page chokes on."""
    seen = []
    batch = [Line("bad"), Line("good"), Finished(0)]
    monkeypatch.setattr(gui.daemon, "drain", lambda limit=500: list(batch))

    def sink(event):
        seen.append(event)
        if isinstance(event, Line) and event.text == "bad":
            raise RuntimeError("handler exploded")

    gui._daemon_sink = sink
    gui.drain_children()
    assert seen == batch
    assert gui.poll_failures == 1


def test_a_handler_that_raises_every_poll_does_not_starve_the_actions(gui, monkeypatch):
    monkeypatch.setattr(gui.daemon, "drain", lambda limit=500: [Line("[pfd] 1:INSET")])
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


# -- Monitor ---------------------------------------------------------------------------


ROW = ("12:00:00 INFO    glasslinkxp: [pfd] 1:INSET | 2:- | 3:PFD | 4:OBS | 5:CDI | 6:DME | "
       "7:XPDR | 8:IDENT | 9:TMR/REF | 10:NRST | 11:- | 12:CAUTION  bg: 8=white 12=red")


@pytest.fixture
def monitor(gui):
    page = gui.page("monitor")
    page._set_running(True)
    return page


def _capturing(page):
    for line in (states.XPLANE_FOUND, states.CAPTURING % "pfd", states.CAPTURING % "mfd"):
        page.on_event(Line(f"12:00:00 INFO    glasslinkxp: {line}"))


def test_the_board_fills_in_from_the_daemons_own_output(monitor):
    monitor.on_event(Line(ROW))
    shown = monitor.boards["pfd"].shown()
    assert shown[0] == ("INSET", BLACK) and shown[1] == ("", BLACK)
    assert shown[7] == ("IDENT", WHITE) and shown[11] == ("CAUTION", RED)
    assert set(monitor.boards["mfd"].shown()) == {("", None)}


def test_a_key_is_drawn_in_its_colour(monitor):
    from glasslinkxp.gui.widgets import CELL_COLORS

    monitor.on_event(Line(ROW))
    assert monitor.boards["pfd"].drawn(12) == ("CAUTION", *CELL_COLORS[RED])


def test_only_the_keys_that_changed_are_repainted(monitor, monkeypatch):
    board = monitor.boards["pfd"]
    monitor.on_event(Line(ROW))
    painted = []
    original = board.itemconfigure
    monkeypatch.setattr(board, "itemconfigure",
                        lambda *a, **k: (painted.append(a), original(*a, **k))[1])
    monitor.on_event(Line(ROW))
    assert painted == []
    monitor.on_event(Line(ROW.replace("4:OBS", "4:MAP")))
    assert {item for (item, *_rest) in painted} == set(board._items[3])


def test_a_page_that_is_not_on_screen_is_not_drawn_until_it_is(gui, monitor):
    gui.show_page("settings")
    monitor.on_event(Line(ROW))
    assert monitor.boards["pfd"].shown()[0] == ("", None)
    gui.show_page("monitor")
    assert monitor.boards["pfd"].shown()[0] == ("INSET", BLACK)


def test_a_key_reading_as_a_pipe_does_not_freeze_the_board(monitor):
    monitor.on_event(Line(ROW.replace("4:OBS", "4:|")))
    assert monitor.boards["pfd"].shown()[3][0] == "|"
    assert monitor.boards["pfd"].shown()[11][0] == "CAUTION"


def test_everything_the_daemon_said_goes_when_it_stops(monitor):
    _capturing(monitor)
    monitor.on_event(Line(ROW))
    monitor.on_event(Finished(0))
    assert set(monitor.boards["pfd"].shown()) == {("", None)}
    assert monitor.state_label.cget("text") == "Stopped"
    assert monitor.detail_label.cget("text") == ""
    monitor.on_event(Line(ROW))                       # drained a poll behind
    assert set(monitor.boards["pfd"].shown()) == {("", None)}


def test_start_is_offered_only_while_stopped(monitor):
    assert monitor.start_button.winfo_manager() == ""
    monitor.on_event(Finished(0))
    assert monitor.start_button.winfo_manager() == "grid"


def test_a_daemon_that_dies_says_why_where_it_is_looked_for(monitor):
    monitor.on_event(Line("12:00:00 ERROR   glasslinkxp: no display is enabled"))
    monitor.on_event(Finished(2))
    assert monitor.detail_label.cget("text") == "no display is enabled"
    monitor._set_running(True)
    monitor.on_event(Failed("could not start daemon: no such file"))
    assert "no such file" in monitor.detail_label.cget("text")


def test_a_window_that_is_not_found_links_to_its_setting(gui, monitor):
    _capturing(monitor)
    monitor.on_event(Line("12:00:00 INFO    glasslinkxp: " + states.WINDOW_MISSING % "mfd"))
    assert "MFD" in monitor.state_label.cget("text")
    assert "center-1000" in monitor.detail_label.cget("text")
    assert monitor.fix_link.winfo_manager()
    monitor.fix_link.command()
    assert gui.pages.current == "settings"


def test_a_strip_that_reads_nothing_links_to_its_position(gui, monitor):
    _capturing(monitor)
    monitor.on_event(Line("12:00:00 INFO    glasslinkxp: [pfd] 1:- | 2:-"))
    assert monitor.fix_link.winfo_manager()
    monitor.fix_link.command()
    assert gui.pages.current == "strip"


def test_nothing_is_offered_when_nothing_is_wrong(monitor):
    _capturing(monitor)
    monitor.on_event(Line(ROW))
    assert not monitor.fix_link.winfo_manager()
    assert monitor.detail_label.cget("text") == "Reading the PFD and MFD"


def test_the_board_follows_the_displays_in_use(window):
    app = window(CONFIG.replace('"center-1000"', '"center-1000"\nenabled = false')
                 + "\n[display.pfd.geometry]\ncells = 6\n")
    boards = app.page("monitor").boards
    assert {key: board.cells for key, board in boards.items()} == {"pfd": 6}


# -- the output -------------------------------------------------------------------------


def test_the_output_is_not_there_until_it_is_asked_for(window):
    app = window()
    page = app.page("monitor")
    assert page.follow.get() is False
    assert not page.log_view.winfo_viewable()
    page.follow_box.invoke()
    app.root.update()
    assert page.log_view.winfo_viewable()
    app.on_close()
    assert window().page("monitor").follow.get() is False, "and not remembered"


def test_there_is_one_output_pane_in_the_whole_window(gui):
    assert len([w for w in descendants(gui.root) if isinstance(w, tk.Text)]) == 1


def test_it_shows_what_happened_before_it_was_opened(gui, monitor):
    """Kept all along, and not drawn: a widget nobody can see cost as much as
    one they could."""
    monitor.on_event(Started(["python", "-m", "glasslinkxp.main", "run"]))
    monitor.on_event(Line("12:00:00 WARNING glasslinkxp: careful"))
    text = monitor.log_view.text
    assert text.get("1.0", "end-1c") == ""
    monitor.follow_box.invoke()
    gui.root.update()
    shown = text.get("1.0", "end-1c")
    assert "python -m glasslinkxp.main run" in shown, "the command, to repeat or report"
    assert "careful" in shown
    assert "warning" in text.tag_names(text.search("careful", "1.0"))


def test_it_opens_at_the_newest_line_and_stays_there_unless_scrolled(window):
    app = window()
    page = app.page("monitor")
    view = page.log_view

    def more(count):
        for number in range(count):
            app.log.append(f"line {number}")

    def at_the_end():
        for _ in range(3):
            app.root.update()
        return view.text.yview()[1] > 0.999

    more(300)
    page.follow_box.invoke()
    assert at_the_end()
    app.root.geometry("1180x700")
    assert at_the_end(), "a shorter window is not somebody scrolling up"
    view.text.yview_moveto(0.2)
    more(5)
    view._tick()
    assert not at_the_end()
    page.follow_box.invoke()
    app.root.update()
    more(50)
    page.follow_box.invoke()
    assert at_the_end()


def test_one_shot_commands_report_to_the_same_place(gui, monkeypatch):
    asked(gui, monkeypatch)
    gui.run_task(commands.CALIBRATE)
    gui._task_event(Line("wrote calibration PNGs"))
    assert "calibrate" in gui.log.text() and "wrote calibration PNGs" in gui.log.text()


def test_the_log_is_bounded_both_ways(gui, monitor):
    from glasslinkxp.gui.widgets import Log, LogView

    log = Log(max_lines=50)
    view = LogView(gui.page("monitor"), log)
    for batch in range(5):
        for number in range(40):
            log.append(f"line {batch}.{number}")
        view.catch_up()
    assert len(log.lines) == 50
    lines = view.text.get("1.0", "end-1c").rstrip("\n").split("\n")
    assert lines == log.text().split("\n")


def test_copy_takes_everything_and_clear_empties_it(gui, monitor):
    monitor.on_event(Line("one"))
    monitor.follow_box.invoke()
    gui.root.update()
    monitor.log_view.copy()
    assert "one" in gui.root.clipboard_get()
    monitor.log_view.clear()
    assert gui.log.text() == "" and monitor.log_view.text.get("1.0", "end-1c") == ""
    monitor.on_event(Line("two"))
    monitor.log_view.catch_up()
    assert monitor.log_view.text.get("1.0", "end-1c") == "two\n"


# -- Stream Deck --------------------------------------------------------------------------


def test_the_addresses_are_the_ones_the_daemon_writes(gui):
    config = load_config(gui.config_path)
    page = gui.page("streamdeck")
    gui.show_page("streamdeck")
    for number in (1, 12):
        page.number.choose(str(number))
        for display in config.active_displays:
            group = display.key.upper()
            address = page._rows[f"{group} Label"][0].cget("text")
            assert address == f"{display.dataref_names()[number - 1]}:s16"
            assert page._rows[f"{group} Colour"][0].cget("text") == \
                display.background_dataref_names()[number - 1]
    from glasslinkxp.radios import DATAREF_NAMES

    assert {page._rows[f"Tuning {box} row"][0].cget("text") for box in ("COM", "NAV")} == \
        set(DATAREF_NAMES)


def test_a_field_width_or_prefix_of_ones_own_is_in_the_address(window):
    app = window(CONFIG.replace('"pilot-1000"', '"pilot-1000"\ndataref_prefix = "mine/x"')
                 + "\n[publish]\nfield_width = 32\n", page="streamdeck")
    assert app.page("streamdeck")._rows["PFD Label"][0].cget("text") == "mine/x/1:s32"


def test_clicking_an_address_copies_it_and_says_so(gui):
    gui.show_page("streamdeck")
    gui.root.update()
    page = gui.page("streamdeck")
    address, hint = page._rows["MFD Press"]
    address.event_generate("<Button-1>")
    assert gui.root.clipboard_get() == "sim/GPS/g1000n3_softkey1"
    assert hint.cget("text") == "Copied"


# -- Settings ---------------------------------------------------------------------------


@pytest.fixture
def settings(window):
    app = window(page="settings")
    return app.page("settings")


def test_the_page_shows_exactly_the_settings_said_to_be_on_it(settings):
    """``Setting.shown`` is what docs/CONFIGURATION.md says; this is what is
    there. A display not in use is its window's box saying so."""
    said_to_be = {(group.section, setting.key) for group in schema.GROUPS
                  for setting in group.settings if setting.shown == schema.SETTINGS}
    there = {(path[0], path[-1]) for path in settings.controls}
    assert there == said_to_be - {("display", "enabled")}


def test_no_setting_about_reading_is_anywhere_in_the_window(gui):
    words = " ".join(str(w.cget("text")).casefold() for w in descendants(gui.root)
                     if "text" in w.keys())
    for word in ("ocr", "sharpen", "tesseract", "threshold", "dataref", "daemon", "toml",
                 "validate"):
        assert word not in words.replace("config.toml", ""), word


def test_a_switch_applies_when_it_is_flipped(settings):
    settings.controls[("window_management", "enabled")].invoke()
    config = load_config(settings.app.config_path)
    assert config.window_management.enabled is False
    assert settings.size_box.instate(["disabled"]), "a size nothing is given is not offered"


def test_a_size_applies_when_it_is_chosen(settings):
    assert all(size[0] * 3 == size[1] * 4 for size in settings._sizes.values())
    settings.size_box.set("1024 × 768")
    settings.size_box.event_generate("<<ComboboxSelected>>")
    assert load_config(settings.app.config_path).window_management.size == (1024, 768)


def _type(app, field, text, key="<Return>"):
    app.root.update()
    field.focus_force()
    app.root.update()
    field.delete(0, "end")
    field.insert(0, text)
    if key:
        field.event_generate(key)
    app.root.update()


def test_a_field_applies_on_enter_or_on_leaving_it(settings):
    app = settings.app
    settings.toggle_advanced()
    _type(app, settings.rate, "12.5")
    assert load_config(app.config_path).loop_hz == 12.5
    _type(app, settings.address, "http://127.0.0.1:9000", key=None)
    assert load_config(app.config_path).publish.base_url != "http://127.0.0.1:9000"
    settings.rate.focus_force()
    app.root.update()
    assert load_config(app.config_path).publish.base_url == "http://127.0.0.1:9000"


@pytest.mark.parametrize("typed", ["fast", "0", ""])
def test_a_rate_that_cannot_be_is_put_back(settings, typed):
    settings.toggle_advanced()
    _type(settings.app, settings.rate, typed)
    assert settings.rate.get() == "3.5"
    assert settings.app.status.label.cget("text")
    assert settings.app.config_path.read_text(encoding="utf-8") == CONFIG


def test_the_window_names_are_chosen_from_the_windows_open(settings, monkeypatch):
    from glasslinkxp import capture

    def found(title, class_name=capture.XPLANE_WINDOW_CLASS):
        return capture.WindowInfo(1, title, class_name, 1280, 960, 2)

    monkeypatch.setattr(capture, "list_windows", lambda: [
        found("X-Plane"), found("Cirrus SR22's PFD"), found("Firefox", "MozillaWindowClass")])
    assert settings.open_windows() == ["Cirrus SR22's PFD", "X-Plane", "Not used"]
    box = settings.window_boxes["pfd"]
    box.set("Cirrus SR22's PFD")
    box.event_generate("<<ComboboxSelected>>")
    assert load_config(settings.app.config_path).display("pfd").window_title == \
        "Cirrus SR22's PFD"


def test_no_windows_to_list_is_not_a_failure(settings, monkeypatch):
    from glasslinkxp import capture

    monkeypatch.setattr(capture, "list_windows",
                        lambda: (_ for _ in ()).throw(capture.CaptureError("only on Windows")))
    assert settings.open_windows() == ["Not used"]


def test_a_display_can_be_left_out_and_put_back(settings):
    box = settings.window_boxes["mfd"]
    box.set("Not used")
    box.event_generate("<<ComboboxSelected>>")
    config = load_config(settings.app.config_path)
    assert [d.key for d in config.active_displays] == ["pfd"]
    assert config.display("mfd").window_title == "center-1000", "remembered for next time"
    assert settings.app.display_keys() == ["pfd"]
    assert box.get() == "Not used"
    box.set("center-1000")
    box.event_generate("<<ComboboxSelected>>")
    assert settings.app.display_keys() == ["pfd", "mfd"]


def test_the_first_display_setting_keeps_the_other_display(window):
    """A file with no [display] means the built-in two; one with one display in
    it means that one alone."""
    app = window("[app]\nloop_hz = 3.5\n", page="settings")
    boxes = app.page("settings").window_boxes
    assert {key: box.get() for key, box in boxes.items()} == {
        "pfd": "pilot-1000", "mfd": "center-1000"}, "what is in use, though nobody wrote it"
    boxes["pfd"].set("My PFD")
    boxes["pfd"].event_generate("<<ComboboxSelected>>")
    config = load_config(app.config_path)
    assert {d.key: d.window_title for d in config.displays} == {
        "pfd": "My PFD", "mfd": "center-1000"}


def test_nothing_the_page_does_touches_the_rest_of_the_file(settings):
    app = settings.app
    settings.toggle_advanced()
    _type(app, settings.rate, "12.5")
    settings.controls[("window_management", "enabled")].invoke()
    settings.window_boxes["pfd"].set("other")
    settings.window_boxes["pfd"].event_generate("<<ComboboxSelected>>")
    text = app.config_path.read_text(encoding="utf-8")
    assert "# my notes\n" in text and "psm = 8  # better here\n" in text


def test_the_files_place_is_shown_and_it_can_be_opened(settings, monkeypatch):
    from glasslinkxp.gui import app as app_module

    opened = []
    monkeypatch.setattr(app_module, "open_file", lambda path: opened.append(path) or "")
    assert settings.file_label.cget("text") == str(settings.app.config_path)
    settings.app.open_config()
    assert opened == [settings.app.config_path]


# -- the vocabulary --------------------------------------------------------------------


def test_a_label_the_vocabulary_lacks_is_added_to_a_copy_of_ones_own(gui, tmp_path):
    from glasslinkxp.config import PACKAGE_DIR
    from glasslinkxp.ocr import parse_labels

    shipped = (PACKAGE_DIR / "labels.txt").read_text(encoding="utf-8")
    gui.learn_labels(["INSET"])
    assert not (tmp_path / "labels.txt").exists(), "nothing to add, nothing made"
    gui.learn_labels(["INSET", "MY LABEL"])
    used = Path(load_config(gui.config_path).ocr.labels_file)
    assert used == tmp_path / "labels.txt"
    assert parse_labels(used.read_text(encoding="utf-8")) == [*parse_labels(shipped), "MY LABEL"]
    assert (PACKAGE_DIR / "labels.txt").read_text(encoding="utf-8") == shipped
    gui.learn_labels(["ANOTHER"])
    assert "ANOTHER" in parse_labels(used.read_text(encoding="utf-8"))
