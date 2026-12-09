"""The window with a tray icon: closing to it, starting from it, and opening hidden.

Tk needs a display, so these skip without one (run them under xvfb-run). The
icon is a fake that records what it was told; the decisions it is driven by
are tested without Tk in ``test_gui_tray.py``.
"""

from pathlib import Path

import pytest

from glasslinkxp.gui import autostart, prefs, tray
from glasslinkxp.gui.runner import Failed, Finished, Line

tk = pytest.importorskip("tkinter")


class FakeBackend:
    def __init__(self):
        self.started = None
        self.updates = []
        self.notes = []
        self.stopped = 0

    def start(self, *, title, image, entries, on_action, on_ready, on_failed):
        self.started = dict(title=title, entries=entries)
        self.on_action, self.on_ready, self.on_failed = on_action, on_ready, on_failed

    def update(self, *, title, image, entries):
        self.updates.append(dict(title=title, entries=entries))

    def notify(self, message):
        self.notes.append(message)

    def stop(self):
        self.stopped += 1


class FakeRegistry:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def read(self, name):
        return self.values.get(name)

    def write(self, name, value):
        self.values[name] = value

    def delete(self, name):
        self.values.pop(name, None)


@pytest.fixture
def window(tmp_path, monkeypatch):
    """``make(...)`` builds a window; ``make.backend`` is its fake icon."""
    from glasslinkxp.gui.app import build

    monkeypatch.setattr(prefs, "prefs_path", lambda: tmp_path / "gui.json")
    monkeypatch.setattr(prefs, "project_root", lambda: tmp_path)
    roots = []
    # Not in tmp_path itself: that is the project root here, and a
    # config.toml there would be found even when a test passes None.
    (tmp_path / "elsewhere").mkdir()
    config = tmp_path / "elsewhere" / "config.toml"
    config.write_text("[app]\nloop_hz = 3.5\n", encoding="utf-8")

    def make(config_path=config, *, with_tray=True, background=False, registry=None,
             daemon_starts=None, **stored):
        if stored:
            prefs.save({**prefs.DEFAULTS, **stored})
        try:
            root = tk.Tk()
        except tk.TclError as exc:  # pragma: no cover - depends on the machine
            pytest.skip(f"no display available for Tk ({exc})")
        root.withdraw()
        roots.append(root)
        make.backend = FakeBackend()
        backend = make.backend
        kwargs = {"registry": registry}
        if with_tray:
            kwargs["tray_backend"] = lambda: backend
        if daemon_starts is not None:
            # Patched before build, so a start scheduled by build is seen too.
            from glasslinkxp.gui import runner

            monkeypatch.setattr(runner.CommandRunner, "start",
                                lambda self, command, cwd=None: daemon_starts.append(command))
        return build(root, config_path, background=background, **kwargs)

    yield make
    for root in roots:
        try:
            root.destroy()
        except tk.TclError:
            pass  # closed by the test


def _tab(app, class_name):
    from glasslinkxp.gui import tabs

    return app.root.nametowidget(app.notebook.tabs()[tabs.tab_index(class_name)])


def _ready(app):
    app.post_action(tray.READY)
    app.drain_children()
    assert app.tray.usable


def _alive(root):
    try:
        root.winfo_exists()
    except tk.TclError:
        return False
    return True


# -- the icon follows the Run tab ----------------------------------------------


def test_the_icon_comes_up_stopped(window):
    window()
    assert window.backend.started["title"] == "GlassLinkXP: stopped"


def test_the_icon_shows_what_the_run_tab_shows(window):
    app = window()
    run = _tab(app, "RunTab")
    run._set_running(True)
    assert window.backend.updates[-1]["title"] == "GlassLinkXP: monitoring"
    run.on_event(Line("WARNING glasslinkxp: no frames from mfd after 4s. The window must"))
    assert window.backend.updates[-1]["title"] == f"GlassLinkXP: {run.state_text.get()}"
    assert app.tray.state.level == "warning"
    run.on_event(Finished(0))
    assert window.backend.updates[-1]["title"] == "GlassLinkXP: stopped"


def test_the_icon_names_the_aircraft_and_the_radio_rows_the_daemon_logged(window, tmp_path):
    """From the daemon's own lines -- a real ProfileTracker's and RadioBoard's
    -- through the Run tab, to the tooltip."""
    import logging

    from test_gui_logparse import _logged, _monitor_log_lines, _profile_log_lines, _reading

    from glasslinkxp import radios
    from glasslinkxp.profiles import AircraftIdentity

    app = window()
    run = _tab(app, "RunTab")
    run._set_running(True)
    (tmp_path / "p").mkdir()
    (profile,) = _profile_log_lines(tmp_path / "p", [AircraftIdentity("E55P", "Phenom.acf")])
    board = radios.RadioBoard()
    rows = _logged("glasslinkxp.radios", logging.INFO, lambda: board.update(
        [_reading("pfd", "com", 1), _reading("mfd", "nav", 2)]))
    for line in [profile, *rows]:
        run.on_event(Line(line))
    title = window.backend.updates[-1]["title"]
    assert title == "GlassLinkXP: monitoring \u00b7 E55P (phenom300) \u00b7 COM1 NAV2"
    assert run.aircraft_text.get() == "E55P (Phenom.acf): profile 'phenom300'"
    assert run.radio_text.get() == "COM 1 (pfd), NAV 2 (mfd)"

    run.on_event(Line("12:00:02 INFO    glasslinkxp: [pfd] 1:INSET | 2:PFD"))
    assert run._boards["pfd"]._boxes[0].cget("text") == "INSET"

    run.on_event(Line(_monitor_log_lines()[0]))         # X-Plane goes away
    assert window.backend.updates[-1]["title"] == "GlassLinkXP: Waiting for X-Plane"
    assert app.tray.state.level == "waiting"
    assert run.state_text.get() == "Waiting for X-Plane"
    # Seen live: with X-Plane quit the Run tab still said "COM 1 (pfd), NAV 1
    # (mfd)" over the last frame's labels, as if both were current.
    assert run.radio_text.get() == "-"
    assert all(box.cget("text") == "..." for box in run._boards["pfd"]._boxes)

    run.on_event(Line("12:00:09 INFO    glasslinkxp: [pfd] 1:XPDR"))  # and back
    assert run._boards["pfd"]._boxes[0].cget("text") == "XPDR"


def test_a_daemon_that_dies_while_the_window_is_hidden_is_said_on_the_icon(window):
    app = window()
    _ready(app)
    run = _tab(app, "RunTab")
    run._set_running(True)
    app.hide_window()
    run.on_event(Finished(2))
    assert any("exit" in note and "2" in note for note in window.backend.notes)


def test_a_clean_stop_or_a_visible_window_needs_no_notification(window):
    app = window()
    _ready(app)
    run = _tab(app, "RunTab")
    run._set_running(True)
    run.on_event(Finished(3))  # window not hidden: the tab says it
    app.hide_window()
    run._set_running(True)
    run.on_event(Finished(0))
    run._set_running(True)
    run.on_event(Failed("could not start daemon"))
    assert window.backend.notes == ["Monitoring stopped: could not start daemon. "
                                    "Open GlassLinkXP to see why."]


# -- the menu drives the window -----------------------------------------------


def test_start_from_the_icon_is_the_start_button(window):
    """Same method, so the same command line, to the character."""
    by_button, by_icon = [], []
    app = window(daemon_starts=by_button, publisher="console", hz="7", timing=True)
    _tab(app, "RunTab").start()
    app = window(daemon_starts=by_icon, publisher="console", hz="7", timing=True)
    app.post_action(tray.START)
    app.drain_children()
    assert by_icon == by_button
    assert by_icon and "--publisher" in by_icon[0] and "--hz" in by_icon[0] \
        and "--timing" in by_icon[0]


def test_stop_from_the_icon_is_the_stop_button(window, monkeypatch):
    app = window()
    stopped = []
    monkeypatch.setattr(app, "stop_daemon", lambda: stopped.append(True))
    app.post_action(tray.STOP)
    app.drain_children()
    assert stopped == [True]
    # The Run tab's Stop button calls the same method.
    assert _tab(app, "RunTab").stop_button.cget("command")


def test_open_brings_the_window_back(window):
    app = window()
    app.hide_window()
    assert app.window_hidden and app.root.state() == "withdrawn"
    app.post_action(tray.SHOW)
    app.drain_children()
    assert not app.window_hidden and app.root.state() == "normal"


def test_quit_from_the_icon_stops_everything_without_asking(window, monkeypatch, tmp_path):
    app = window()
    _ready(app)
    stopped = []
    monkeypatch.setattr(type(app.daemon), "is_running", property(lambda self: True))
    monkeypatch.setattr(app.daemon, "stop", lambda *a, **k: stopped.append(True))
    monkeypatch.setattr("tkinter.messagebox.askokcancel",
                        lambda *a, **k: pytest.fail("Quit on the icon must not ask"))
    root = app.root
    app.post_action(tray.QUIT)
    app.drain_children()
    assert stopped == [True]
    assert window.backend.stopped == 1
    assert not _alive(root) or not root.winfo_exists()
    assert (tmp_path / "gui.json").exists(), "the preferences were written on the way out"


def test_nothing_after_quit_touches_the_destroyed_window(window, monkeypatch):
    """Quit arrives mid-drain. Before the quitting flag the loop went on to the
    next action and the overdue check -- Tk calls on a destroyed root, counted
    as a poll failure -- and rescheduled itself on it."""
    app = window()
    _ready(app)
    app.tray._deadline = 1.0  # long past, as it is after a while in the tray
    scheduled = []
    monkeypatch.setattr(app.root, "after", lambda ms, fn: scheduled.append(fn))
    app.post_action(tray.QUIT)
    app.post_action(tray.SHOW)
    app._poll()
    assert app.poll_failures == 0, app.last_poll_error
    assert scheduled == [], "no poll scheduled on a destroyed window"
    assert not app.tray.overdue(), "a stopped icon is not a late one"


def test_the_icon_says_saved_frames_by_what_the_daemon_was_started_with(window, tmp_path):
    """Not by the header field at update time: editing it while the daemon
    runs does not change what the daemon is reading."""
    starts = []
    app = window(daemon_starts=starts)
    run = _tab(app, "RunTab")
    app.image_source.set(str(tmp_path / "frames"))
    run.start()
    assert starts and "--image" in starts[-1]
    app.image_source.set("")
    run.on_event(Line("12:00:00 INFO    glasslinkxp: something"))
    run._show_status()
    assert app.tray.state.offline, "still reading saved frames"
    run.on_event(Finished(0))

    run.start()  # live this time
    app.image_source.set(str(tmp_path / "frames"))
    run._show_status()
    assert not app.tray.state.offline


# -- closing -------------------------------------------------------------------


def test_closing_hides_into_a_working_tray_when_asked_to(window, tmp_path):
    app = window(close_to_tray=True)
    _ready(app)
    app.on_close()
    assert _alive(app.root) and app.root.winfo_exists()
    assert app.window_hidden
    assert len(window.backend.notes) == 1, "the first time, it says where it went"
    assert prefs.load()["close_to_tray"] is True
    app.on_close()  # a second close (e.g. from the taskbar) does not notify again
    assert len(window.backend.notes) == 1


def test_closing_quits_when_the_icon_never_came_up(window):
    """Hiding into an icon that is not there would leave a daemon nobody can
    see or stop."""
    app = window(close_to_tray=True)
    root = app.root
    app.on_close()
    assert not _alive(root) or not root.winfo_exists()


def test_closing_quits_with_the_preference_off(window):
    app = window(close_to_tray=False)
    _ready(app)
    root = app.root
    app.on_close()
    assert not _alive(root) or not root.winfo_exists()


def test_without_a_tray_the_choice_is_not_offered(window):
    app = window(with_tray=False)
    run = _tab(app, "RunTab")
    assert str(run.close_to_tray_box.cget("state")) == "disabled"
    assert "only used on Windows" in run.autostart_note.cget("text")


def test_the_background_choices_are_saved_when_they_change(window):
    """Not only on close: a window hidden in the tray and ended by a Windows
    logoff never gets to on_close."""
    app = window()
    run = _tab(app, "RunTab")
    run.start_on_open_box.invoke()
    assert prefs.load()["start_monitoring_on_open"] is True
    run.close_to_tray_box.invoke()
    assert prefs.load()["close_to_tray"] is True


def test_the_run_tabs_rate_and_timings_are_remembered(window):
    app = window()
    run = _tab(app, "RunTab")
    run.hz.set("9")
    run.timing.set(True)
    run.once.set(True)
    app.quit_app()
    again = window()
    run = _tab(again, "RunTab")
    assert run.hz.get() == "9" and run.timing.get() is True
    assert run.once.get() is False, "a single pass remembered would stop every background start"


def test_a_window_never_shown_does_not_save_its_size_as_a_speck(window):
    app = window(window="1000x700+10+10")
    app.save_prefs()
    assert prefs.load()["window"] == "1000x700+10+10"


# -- opening -------------------------------------------------------------------


def test_a_background_launch_opens_hidden_and_starts_monitoring(window):
    starts = []
    app = window(background=True, daemon_starts=starts)
    assert app.window_hidden and app.root.state() == "withdrawn"
    app.root.update()  # the start is scheduled for idle
    assert len(starts) == 1 and "run" in starts[0]
    from glasslinkxp.gui import tabs

    assert app.notebook.index("current") == tabs.tab_index("RunTab"), \
        "whenever the window is next seen, it is on the tab that is doing something"


def test_a_background_launch_with_nothing_set_up_opens_the_window(window):
    starts = []
    app = window(config_path=None, background=True, daemon_starts=starts)
    app.root.update()
    assert not app.window_hidden
    assert starts == []
    assert app.wizard_active, "the wizard is what a first run has to say"


def test_a_background_launch_with_no_tray_keeps_the_window_open(window):
    starts = []
    app = window(background=True, with_tray=False, daemon_starts=starts)
    app.root.update()
    assert not app.window_hidden
    assert len(starts) == 1


def test_a_background_launch_whose_config_is_unreadable_shows_why(window, tmp_path):
    bad = tmp_path / "bad.toml"
    bad.write_bytes("[app]\nloop_hz = 3\n".encode("utf-16"))
    starts = []
    app = window(config_path=bad, background=True, daemon_starts=starts)
    app.root.update()
    assert not app.window_hidden and starts == []
    assert "could not be read" in app.status._text.get()


def test_an_icon_that_fails_brings_a_hidden_window_back(window):
    app = window(background=True)
    assert app.window_hidden
    window.backend.on_failed("Shell_NotifyIcon failed")
    app.drain_children()
    assert not app.window_hidden
    assert "Shell_NotifyIcon failed" in app.status._text.get()


def test_an_icon_whose_start_raises_brings_a_hidden_window_back(window, monkeypatch):
    """start() raising synchronously set ``failed`` but posted nothing, and
    overdue() is False once failed is set: the background launch stayed
    hidden for good, with the daemon running and no icon."""
    def explode(self, **_kwargs):
        raise OSError("no shell yet")

    monkeypatch.setattr(FakeBackend, "start", explode)
    app = window(background=True)
    assert app.window_hidden, "hidden by build, after the icon failed"
    app.drain_children()
    assert not app.window_hidden
    assert "no shell yet" in app.status._text.get()


def test_a_failed_icon_never_leaves_the_window_hidden(window):
    app = window(background=True)
    app.tray.failed = "set without a message on the queue"
    app.drain_children()
    assert not app.window_hidden


def test_an_icon_that_never_appears_brings_a_hidden_window_back(window):
    app = window(background=True)
    app.tray._deadline = 1.0  # long past
    app.drain_children()
    assert not app.window_hidden
    assert "did not appear" in app.status._text.get()


def test_start_monitoring_on_open(window):
    starts = []
    app = window(daemon_starts=starts, start_monitoring_on_open=True)
    app.root.update()
    assert len(starts) == 1
    assert not app.window_hidden


def test_a_start_that_cannot_validate_shows_the_window_for_its_dialog(window, monkeypatch,
                                                                      tmp_path):
    bad = tmp_path / "invalid.toml"
    bad.write_text("[color]\nvalue_max = 300\n", encoding="utf-8")
    shown = []
    monkeypatch.setattr("tkinter.messagebox.showerror",
                        lambda *a, **k: shown.append(app.window_hidden))
    app = window(config_path=bad, background=True)
    app.root.update()
    assert shown == [False], "the dialog came up over a window that is showing"


# -- start at login ------------------------------------------------------------


def test_start_at_login_writes_this_installs_command(window):
    registry = FakeRegistry()
    app = window(registry=registry)
    run = _tab(app, "RunTab")
    assert run.autostart.get() is False
    run.autostart_box.invoke()
    expected = autostart.build_command(autostart.windowless_interpreter(),
                                       app.config_argument())
    assert registry.values == {autostart.VALUE_NAME: expected}
    assert run.autostart.get() is True
    assert "--tray" in expected and str(Path(app.config_argument())) in expected
    run.autostart_box.invoke()
    assert registry.values == {}


def test_an_entry_for_another_install_is_offered_a_fix(window):
    stale = '"D:\\Old\\.venv\\Scripts\\pythonw.exe" -m glasslinkxp.gui --tray'
    registry = FakeRegistry({autostart.VALUE_NAME: stale})
    app = window(registry=registry)
    run = _tab(app, "RunTab")
    assert run.autostart.get() is True
    assert run.autostart_fix.winfo_manager() == "grid"
    assert stale in run.autostart_note.cget("text")
    run.autostart_fix.invoke()
    assert autostart.status(registry, run.autostart_command()).state == autostart.ON
    assert run.autostart_fix.winfo_manager() == ""


def test_off_windows_start_at_login_is_disabled_with_a_reason(window):
    app = window(registry=None)
    run = _tab(app, "RunTab")
    assert str(run.autostart_box.cget("state")) == "disabled"
    assert "Windows" in run.autostart_note.cget("text")
