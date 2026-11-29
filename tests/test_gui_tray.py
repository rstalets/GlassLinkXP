"""The notification-area icon's decisions, without a tray or a display.

Everything here runs on any machine: the icon's backend is a fake that
records what it was told, and the one test that touches the real pystray
(`test_the_real_pystray_menu_posts_each_action`) skips itself where pystray
cannot be imported -- which, on Linux, is anywhere without an X display.
"""

import os
import threading
import time
from dataclasses import replace

import pytest

from glasslinkxp.gui import tray


# -- what the icon shows -------------------------------------------------------


def test_stopped_says_so():
    assert tray.tooltip(tray.TrayState()) == "GlassLinkXP: stopped"
    assert tray.TrayState().level == "stopped"


def test_running_with_nothing_more_to_say_reads_as_monitoring():
    # The Run tab's own line is "Running"; "monitoring" is what the menu calls it.
    state = tray.TrayState(running=True, detail="Running")
    assert tray.tooltip(state) == "GlassLinkXP: monitoring"
    assert state.level == "running"


def test_the_run_tabs_line_is_what_the_tooltip_shows():
    state = tray.TrayState(running=True, healthy=False, detail="No frames from mfd")
    assert tray.tooltip(state) == "GlassLinkXP: No frames from mfd"
    assert state.level == "warning"


def test_saved_frames_are_called_out_and_coloured_as_a_warning():
    """Somebody who tried the test frames and then turned on start-at-login
    would otherwise be "monitoring" a folder of pictures every day."""
    state = tray.TrayState(running=True, offline=True)
    assert "saved frames" in tray.tooltip(state)
    assert state.level == "warning"


def test_the_tooltip_always_fits_the_windows_buffer():
    """szTip is WCHAR[128]: pystray hands the title to ctypes, which raises on
    a longer one -- on the icon's own thread, where nobody would see it."""
    state = tray.TrayState(running=True, healthy=False, detail="No frames from " + "x" * 400,
                           offline=True)
    text = tray.tooltip(state)
    assert len(text) <= tray.TOOLTIP_MAX < 128
    assert text.endswith("...")


def test_every_level_has_its_own_colour():
    levels = {"stopped", "waiting", "running", "warning"}
    assert set(tray.ICON_COLORS) == levels
    assert len(set(tray.ICON_COLORS.values())) == len(levels)
    from glasslinkxp.gui import status

    assert {status.STOPPED, status.WAITING, status.RUNNING, status.WARNING} == levels


def test_the_tooltip_names_the_aircraft_and_the_radio_rows():
    state = tray.TrayState(running=True, detail="Running", aircraft="SR22 (sr22)",
                           radios="COM1 NAV2")
    assert tray.tooltip(state) == "GlassLinkXP: monitoring \u00b7 SR22 (sr22) \u00b7 COM1 NAV2"
    assert state.level == "running"


def test_waiting_for_x_plane_says_only_that():
    """The last aircraft and rows are history while the sim is not there."""
    state = tray.TrayState(running=True, detail="Waiting for X-Plane", waiting=True,
                           aircraft="SR22", radios="COM1")
    assert tray.tooltip(state) == "GlassLinkXP: Waiting for X-Plane"
    assert state.level == "waiting"


def test_waiting_is_not_a_warning_but_a_starved_display_is():
    assert tray.TrayState(running=True, waiting=True).level == "waiting"
    assert tray.TrayState(running=True, waiting=True, healthy=False).level == "warning"


def test_a_tooltip_too_long_for_the_buffer_drops_the_extras_before_cutting_words():
    state = tray.TrayState(running=True, detail="Running", aircraft="A" * 60,
                           radios="COM1 NAV2" + " x" * 40)
    text = tray.tooltip(state)
    assert len(text) <= tray.TOOLTIP_MAX
    assert text == "GlassLinkXP: monitoring \u00b7 " + "A" * 60, "radios go first"
    state = replace(state, aircraft="A" * 200)
    assert tray.tooltip(state) == "GlassLinkXP: monitoring"


@pytest.mark.parametrize("level", sorted(tray.ICON_COLORS))
def test_the_icon_is_drawn_in_its_levels_colour(level):
    image = tray.draw_icon(level, size=64)
    assert image.size == (64, 64)
    assert image.mode == "RGBA"
    expected = tray.ICON_COLORS[level].lstrip("#")
    rgb = tuple(int(expected[i:i + 2], 16) for i in (0, 2, 4))
    # Inside the rounded square, clear of the letter.
    assert image.getpixel((32, 4))[:3] == rgb
    # The letter is there: some pixel is (near) white.
    pixels = image.load()
    assert any(min(pixels[x, y][:3]) > 200 for x in range(64) for y in range(64))
    # The corner is transparent, so the square's rounding shows.
    assert image.getpixel((0, 0))[3] == 0


def test_an_unknown_level_is_drawn_as_stopped_rather_than_failing():
    image = tray.draw_icon("nonsense", size=32)
    assert image.size == (32, 32)


# -- the menu ------------------------------------------------------------------


def test_the_menu_offers_start_when_stopped_and_stop_when_running():
    stopped = [e.action for e in tray.menu(tray.TrayState(running=False))]
    running = [e.action for e in tray.menu(tray.TrayState(running=True))]
    assert tray.START in stopped and tray.STOP not in stopped
    assert tray.STOP in running and tray.START not in running


def test_open_is_first_and_is_what_clicking_the_icon_does():
    for running in (False, True):
        entries = tray.menu(tray.TrayState(running=running))
        assert entries[0].action == tray.SHOW
        assert [e for e in entries if e.default] == [entries[0]]


def test_quit_is_last_and_set_apart():
    entries = tray.menu(tray.TrayState())
    assert entries[-1].action == tray.QUIT
    assert entries[-2] == tray.SEPARATOR


def test_every_menu_action_is_one_the_app_handles():
    for running in (False, True):
        for entry in tray.menu(tray.TrayState(running=running)):
            assert entry.action is None or entry.action in tray.ACTIONS


# -- decisions -----------------------------------------------------------------


@pytest.mark.parametrize("close_to_tray,ready,expected", [
    (False, False, "quit"),
    (False, True, "quit"),
    (True, False, "quit"),   # no icon to come back from: never hide into nothing
    (True, True, "hide"),
])
def test_closing_hides_only_with_the_preference_and_a_working_icon(close_to_tray, ready,
                                                                   expected):
    assert tray.close_action(close_to_tray, ready) == expected


def test_a_background_launch_hides_and_monitors():
    plan = tray.launch_plan(background=True, start_on_open=False, first_run=False,
                            tray_available=True)
    assert plan == tray.LaunchPlan(show_window=False, start_monitoring=True, reason="")


def test_a_background_launch_with_no_tray_shows_the_window_and_still_monitors():
    plan = tray.launch_plan(background=True, start_on_open=False, first_run=False,
                            tray_available=False)
    assert plan.show_window and plan.start_monitoring
    assert "not available" in plan.reason


def test_nothing_set_up_means_the_window_and_no_daemon():
    for background in (False, True):
        plan = tray.launch_plan(background=background, start_on_open=True, first_run=True,
                                tray_available=True)
        assert plan.show_window and not plan.start_monitoring
        assert plan.reason


def test_an_unreadable_config_means_the_window_and_no_daemon():
    """The Run tab would validate the built-in defaults standing in for the
    file and start a daemon that refuses the file itself."""
    plan = tray.launch_plan(background=True, start_on_open=False, first_run=False,
                            tray_available=True, config_problem="not UTF-8")
    assert plan.show_window and not plan.start_monitoring
    assert "not UTF-8" in plan.reason


def test_an_ordinary_launch_starts_monitoring_only_if_asked():
    common = dict(background=False, first_run=False, tray_available=True)
    assert tray.launch_plan(start_on_open=False, **common) == tray.LaunchPlan(True, False, "")
    assert tray.launch_plan(start_on_open=True, **common) == tray.LaunchPlan(True, True, "")


def test_an_ordinary_launch_with_nothing_asked_has_nothing_to_say():
    plan = tray.launch_plan(background=False, start_on_open=False, first_run=True,
                            tray_available=False)
    assert plan.reason == ""


# -- loading the backend -------------------------------------------------------


def test_no_tray_off_windows():
    factory, why = tray.load_backend(platform="linux",
                                     importer=lambda: pytest.fail("must not import"))
    assert factory is None
    assert "Windows" in why


def test_a_pystray_that_raises_anything_on_import_means_no_tray():
    """Measured: on Linux with no DISPLAY, `import pystray` raises
    Xlib.error.DisplayNameError, which is not an ImportError."""
    class DisplayNameError(Exception):
        pass

    def broken():
        raise DisplayNameError('Bad display name ""')

    factory, why = tray.load_backend(platform="win32", importer=broken)
    assert factory is None
    assert "DisplayNameError" in why


def test_on_windows_the_backend_wraps_pystray():
    factory, why = tray.load_backend(platform="win32", importer=lambda: object())
    assert why == ""
    assert isinstance(factory(), tray.PystrayBackend)


# -- the controller, over a fake backend ---------------------------------------


class FakeBackend:
    def __init__(self, fail_start=False):
        self.fail_start = fail_start
        self.started = None
        self.updates = []
        self.notes = []
        self.stopped = 0

    def start(self, *, title, image, entries, on_action, on_ready, on_failed):
        if self.fail_start:
            raise OSError("no shell")
        self.started = dict(title=title, image=image, entries=entries)
        self.on_action, self.on_ready, self.on_failed = on_action, on_ready, on_failed

    def update(self, *, title, image, entries):
        self.updates.append(dict(title=title, image=image, entries=entries))

    def notify(self, message):
        self.notes.append(message)

    def stop(self):
        self.stopped += 1


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def _controller(backend=None, clock=None):
    backend = backend or FakeBackend()
    posted = []
    controller = tray.TrayController(lambda: backend, posted.append, clock=clock or Clock())
    return controller, backend, posted


def test_starting_shows_the_stopped_state():
    controller, backend, _ = _controller()
    controller.start()
    assert backend.started["title"] == "GlassLinkXP: stopped"
    assert [e.action for e in backend.started["entries"]] == \
        [e.action for e in tray.menu(tray.TrayState())]


def test_the_backends_callbacks_only_post():
    """They run on the icon's thread, so they may do nothing but queue."""
    controller, backend, posted = _controller()
    controller.start()
    backend.on_action(tray.START)
    backend.on_ready()
    backend.on_failed("boom")
    assert posted == [tray.START, tray.READY, f"{tray.FAILED}:boom"]
    assert not controller.ready, "nothing changes until the Tk thread drains it"


def test_ready_and_failed_are_absorbed_on_the_tk_thread():
    controller, _, _ = _controller()
    controller.start()
    assert not controller.usable
    assert controller.handle(tray.READY) is True
    assert controller.usable
    assert controller.handle(f"{tray.FAILED}:no shell") is True
    assert not controller.usable and controller.failed == "no shell"
    assert controller.handle(tray.SHOW) is False


def test_an_icon_that_never_comes_up_is_noticed():
    clock = Clock()
    controller, _, _ = _controller(clock=clock)
    assert not controller.overdue(), "not started, so not late"
    controller.start()
    clock.now += tray.READY_TIMEOUT_S - 1
    assert not controller.overdue()
    clock.now += 2
    assert controller.overdue()
    controller.handle(tray.READY)
    assert not controller.overdue()


def test_a_backend_that_fails_to_start_does_not_take_the_window_with_it():
    controller, backend, posted = _controller(FakeBackend(fail_start=True))
    controller.start()
    assert "no shell" in controller.failed
    assert posted == [f"{tray.FAILED}:OSError: no shell"], \
        "said on the queue too, so a window hidden after start() comes back"
    assert not controller.usable and not controller.overdue()
    controller.update(tray.TrayState(running=True))  # no backend: must not raise
    controller.notify("x")
    controller.stop()


def test_updates_are_sent_only_on_a_change():
    controller, backend, _ = _controller()
    controller.start()
    controller.update(tray.TrayState(running=True, detail="Running"))
    controller.update(tray.TrayState(running=True, detail="Running"))
    assert len(backend.updates) == 1
    assert backend.updates[0]["title"] == "GlassLinkXP: monitoring"
    assert tray.STOP in [e.action for e in backend.updates[0]["entries"]]


def test_closing_to_the_tray_says_where_the_window_went_once_a_session():
    controller, backend, _ = _controller()
    controller.start()
    controller.notify_hidden_once()
    controller.notify_hidden_once()
    assert len(backend.notes) == 1
    assert "Right-click" in backend.notes[0]


def test_stopping_stops_the_backend_once():
    controller, backend, _ = _controller()
    controller.start()
    controller.handle(tray.READY)
    controller.stop()
    controller.stop()
    assert backend.stopped == 1
    assert not controller.usable


def test_a_stopped_icon_is_never_overdue():
    """Quit stops the icon and clears ready; it must not then read as an icon
    that never came up, and bring a destroyed window back."""
    clock = Clock()
    controller, _, _ = _controller(clock=clock)
    controller.start()
    controller.stop()
    clock.now += tray.READY_TIMEOUT_S * 2
    assert not controller.overdue()


# -- the pystray adapter -------------------------------------------------------


class FakePystray:
    """Just enough of pystray's surface to build a menu and an icon."""

    class Menu:
        SEPARATOR = object()

        def __init__(self, *items):
            self.items = items

    class MenuItem:
        def __init__(self, text, action, default=False):
            self.text, self.action, self.default = text, action, default

    class Icon:
        HAS_NOTIFICATION = True

        def __init__(self, name, icon, title, menu):
            self.name, self.icon, self.title, self.menu = name, icon, title, menu
            self.visible = False
            self.notes = []
            self.stopped = False
            self._ended = threading.Event()

        def run(self, setup):
            # Like the real one: the message loop runs until stop().
            setup(self)
            self._ended.wait(5)

        def notify(self, message, title):
            self.notes.append((title, message))

        def stop(self):
            self.stopped = True
            self._ended.set()


def _wait_for(posted, count=1, timeout=3.0):
    deadline = time.monotonic() + timeout
    while len(posted) < count and time.monotonic() < deadline:
        time.sleep(0.01)
    return posted


def test_each_menu_entry_posts_its_own_action():
    """Not the last one's: a callback closed over the loop variable would."""
    posted = []
    backend = tray.PystrayBackend(FakePystray)
    menu = backend._menu(tray.menu(tray.TrayState()), posted.append)
    for item in menu.items:
        if item is not FakePystray.Menu.SEPARATOR:
            item.action(None, item)
    assert posted == [e.action for e in tray.menu(tray.TrayState()) if e.action]


def test_the_adapter_runs_updates_notifies_and_stops_an_icon():
    posted = []
    backend = tray.PystrayBackend(FakePystray)
    backend.start(title="t", image="img", entries=tray.menu(tray.TrayState()),
                  on_action=posted.append, on_ready=lambda: posted.append(tray.READY),
                  on_failed=lambda why: posted.append(why))
    icon = backend._icon
    assert _wait_for(posted) == [tray.READY]
    assert icon.visible is True
    backend.update(title="t2", image="img2", entries=tray.menu(tray.TrayState(running=True)))
    assert (icon.title, icon.icon) == ("t2", "img2")
    assert [i.text for i in icon.menu.items if hasattr(i, "text")][1] == "Stop monitoring"
    backend.notify("hello")
    assert icon.notes == [("GlassLinkXP", "hello")]
    backend.stop()
    assert icon.stopped
    backend._thread.join(timeout=5)
    assert posted == [tray.READY], "a loop that ends because of stop() is not a failure"


def test_a_message_loop_that_ends_by_itself_is_reported_as_a_failure():
    """pystray 0.19.5's win32 _mainloop catches what its loop raises and
    returns normally: the icon is gone, and only run() returning says so."""
    class Ends(FakePystray.Icon):
        def run(self, setup):
            setup(self)  # and then the loop dies quietly

    class Module(FakePystray):
        Icon = Ends

    posted = []
    backend = tray.PystrayBackend(Module)
    backend.start(title="t", image="i", entries=(), on_action=posted.append,
                  on_ready=lambda: posted.append(tray.READY),
                  on_failed=lambda why: posted.append(f"failed {why}"))
    backend._thread.join(timeout=5)
    assert posted == [tray.READY, "failed the icon's message loop ended"]


def test_an_unchanged_menu_is_not_rebuilt():
    """Set from the Tk thread while pystray's thread may be updating it after
    a click: a rebuild nobody needed is a chance for the two to cross."""
    backend = tray.PystrayBackend(FakePystray)
    entries = tray.menu(tray.TrayState(running=True))
    backend.start(title="t", image="i", entries=entries, on_action=lambda _a: None,
                  on_ready=lambda: None, on_failed=lambda _w: None)
    icon = backend._icon
    first = icon.menu
    backend.update(title="t2", image="i2", entries=tray.menu(tray.TrayState(running=True)))
    assert icon.menu is first and icon.title == "t2"
    backend.update(title="t3", image="i3", entries=tray.menu(tray.TrayState()))
    assert icon.menu is not first
    backend.stop()


def test_an_icon_that_cannot_be_shown_reports_it_rather_than_raising():
    class Unshowable(FakePystray.Icon):
        @property
        def visible(self):
            return False

        @visible.setter
        def visible(self, value):
            if value:
                raise OSError("Shell_NotifyIcon failed")

    class Module(FakePystray):
        Icon = Unshowable

    posted = []
    backend = tray.PystrayBackend(Module)
    backend.start(title="t", image="i", entries=(), on_action=posted.append,
                  on_ready=lambda: posted.append(tray.READY),
                  on_failed=lambda why: posted.append(f"failed {why}"))
    assert _wait_for(posted) == ["failed OSError: Shell_NotifyIcon failed"]
    backend.stop()
    backend._thread.join(timeout=5)
    assert posted == ["failed OSError: Shell_NotifyIcon failed"], "said once"


def _real_pystray():
    if not os.environ.get("DISPLAY") and os.name != "nt":
        pytest.skip("pystray's X11 backend needs a display to import")
    try:
        import pystray
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"pystray not importable here: {exc!r}")
    return pystray


def test_the_real_pystray_menu_posts_each_action():
    """Against the real MenuItem, which counts a callback's parameters."""
    pystray = _real_pystray()
    posted = []
    backend = tray.PystrayBackend(pystray)
    menu = backend._menu(tray.menu(tray.TrayState(running=True)), posted.append)
    items = [item for item in menu.items if item is not pystray.Menu.SEPARATOR]
    for item in items:
        item(None)
    assert posted == [tray.SHOW, tray.STOP, tray.QUIT]
    assert [item.default for item in items] == [True, False, False]


def test_the_real_pystray_refuses_a_callback_with_a_third_parameter():
    """Why `_callback` is a factory and not a defaulted-argument closure."""
    pystray = _real_pystray()

    def fire(_icon=None, _item=None, action="show"):
        pass

    with pytest.raises(ValueError):
        pystray.MenuItem("x", fire)
