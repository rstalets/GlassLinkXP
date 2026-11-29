"""The waiting daemon's state machine, driven with a fake desktop and clock.

``CaptureMonitor`` decides, per display, whether it is waiting or capturing,
when to look at the desktop, and when to run window management. Everything it
needs from Windows is handed in, so all of that is exercised here; whether
user32 and WGC do what they are asked is not, and cannot be, on this machine.
"""

from __future__ import annotations

import logging

import pytest

from glasslinkxp import monitor as monitor_module
from glasslinkxp.capture import CaptureError
from glasslinkxp.config import DisplayConfig
from glasslinkxp.monitor import (
    CAPTURING,
    MANAGE_RETRY_INTERVAL,
    MANAGE_RETRY_MAX,
    PROBE_INTERVAL,
    WAITING_FOR_XPLANE,
    WINDOW_LOST,
    WINDOW_MISSING,
    XPLANE_FOUND,
    CaptureMonitor,
)

DISPLAYS = (DisplayConfig(key="pfd", window_title="PFD"),
            DisplayConfig(key="mfd", window_title="MFD"))


class Source:
    def __init__(self, key: str) -> None:
        self.name = f"fake:{key}"
        self.window_closed = False
        self.closed = False

    def grab(self):
        return None

    def close(self):
        self.closed = True


class Desktop:
    """X-Plane and its pop-outs, as far as the monitor can see them."""

    def __init__(self) -> None:
        self.now = 0.0
        self.xplane = False
        self.windows: set[str] = set()
        self.looks = 0
        self.opens: list[str] = []
        self.managed: list[bool] = []
        self.lost_calls = 0
        self.built: list[Source] = []
        #: What a management pass does to the desktop: by default, nothing.
        self.manage_opens: set[str] = set()

    # -- what the monitor is handed ----------------------------------------
    def clock(self) -> float:
        return self.now

    def xplane_running(self) -> bool:
        self.looks += 1
        return self.xplane

    def open_source(self, display) -> Source:
        self.opens.append(display.key)
        if display.key not in self.windows:
            raise CaptureError(f"no visible window title contains {display.window_title!r}")
        source = Source(display.key)
        self.built.append(source)
        return source

    def manage(self, routine: bool) -> None:
        self.managed.append(routine)
        self.windows |= self.manage_opens

    def on_xplane_lost(self) -> None:
        self.lost_calls += 1

    # -- what the test does to it ------------------------------------------
    def start_xplane(self, *windows: str) -> None:
        self.xplane = True
        self.windows = set(windows)

    def close_window(self, key: str) -> None:
        self.windows.discard(key)
        for source in self.built:
            if source.name == f"fake:{key}" and not source.closed:
                source.window_closed = True

    def quit_xplane(self) -> None:
        self.xplane = False
        for key in list(self.windows):
            self.close_window(key)

    def monitor(self, manage: bool = True, **kw) -> CaptureMonitor:
        return CaptureMonitor(
            DISPLAYS,
            open_source=self.open_source,
            xplane_running=self.xplane_running,
            manage=self.manage if manage else None,
            on_xplane_lost=self.on_xplane_lost,
            clock=self.clock,
            **kw,
        )


@pytest.fixture
def desk() -> Desktop:
    return Desktop()


def _lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == "glasslinkxp.monitor"
            and r.levelno >= logging.INFO]


# -- no X-Plane -------------------------------------------------------------


def test_with_no_xplane_it_says_so_once_and_captures_nothing(desk, caplog):
    monitor = desk.monitor()
    with caplog.at_level(logging.INFO):
        for _ in range(50):
            assert monitor.poll() == {}
            desk.now += 0.5
    assert _lines(caplog) == [WAITING_FOR_XPLANE]
    assert desk.opens == [], "no window is looked for without a sim to own it"
    assert desk.managed == [], "and no pop-out command is fired at nothing"
    assert desk.lost_calls == 0, "a sim that was never there was not lost"


def test_waiting_looks_at_the_desktop_at_the_probe_interval_not_the_loop_rate(desk):
    monitor = desk.monitor()
    for _ in range(1000):  # 1000 cycles at 28 Hz is ~36 s
        monitor.poll()
        desk.now += 1 / 28
    expected = 1000 / 28 / PROBE_INTERVAL
    assert expected - 2 <= desk.looks <= expected + 2


def test_a_desktop_that_cannot_be_listed_counts_as_no_xplane(desk, caplog):
    def refuse():
        raise CaptureError("EnumWindows failed")

    monitor = CaptureMonitor(DISPLAYS, open_source=desk.open_source,
                             xplane_running=refuse, clock=desk.clock)
    with caplog.at_level(logging.INFO):
        assert monitor.poll() == {}
    assert _lines(caplog) == [WAITING_FOR_XPLANE]


# -- X-Plane arrives ---------------------------------------------------------


def test_when_xplane_appears_it_is_managed_then_captured(desk, caplog):
    monitor = desk.monitor()
    monitor.poll()
    desk.xplane = True
    desk.manage_opens = {"pfd", "mfd"}  # management pops both out
    desk.now += PROBE_INTERVAL

    with caplog.at_level(logging.INFO):
        sources = monitor.poll()

    assert set(sources) == {"pfd", "mfd"}
    assert desk.managed == [False], "the pass on X-Plane's arrival is reported in full"
    assert _lines(caplog) == [XPLANE_FOUND, CAPTURING % "pfd", CAPTURING % "mfd"]


def test_without_management_a_window_the_user_opens_is_found_at_the_next_look(desk, caplog):
    monitor = desk.monitor(manage=False)
    desk.start_xplane()
    with caplog.at_level(logging.INFO):
        assert monitor.poll() == {}
        desk.windows = {"pfd", "mfd"}
        desk.now += PROBE_INTERVAL - 0.1
        assert monitor.poll() == {}, "not before the probe is due"
        desk.now += 0.1
        assert set(monitor.poll()) == {"pfd", "mfd"}
    assert desk.managed == []
    assert _lines(caplog) == [
        XPLANE_FOUND, WINDOW_MISSING % "pfd", WINDOW_MISSING % "mfd",
        CAPTURING % "pfd", CAPTURING % "mfd",
    ]


def test_displays_are_independent(desk, caplog):
    """The PFD is captured while the MFD is still missing, and the MFD's wait
    is announced once however many looks it takes."""
    monitor = desk.monitor(manage=False)
    desk.start_xplane("pfd")
    with caplog.at_level(logging.INFO):
        for _ in range(10):
            sources = monitor.poll()
            desk.now += PROBE_INTERVAL
        assert set(sources) == {"pfd"}
        desk.windows.add("mfd")
        assert set(monitor.poll()) == {"pfd", "mfd"}
    assert _lines(caplog) == [
        XPLANE_FOUND, CAPTURING % "pfd", WINDOW_MISSING % "mfd", CAPTURING % "mfd",
    ]
    assert desk.opens.count("pfd") == 1, "a captured display is not looked for again"


def test_capturing_everything_stops_the_looking(desk):
    monitor = desk.monitor(manage=False)
    desk.start_xplane("pfd", "mfd")
    monitor.poll()
    looks = desk.looks
    for _ in range(100):
        monitor.poll()
        desk.now += PROBE_INTERVAL
    assert desk.looks == looks


# -- a window closes -----------------------------------------------------------


def test_a_closed_window_is_dropped_and_recaptured_in_the_same_cycle(desk, caplog):
    """A signal, not a poll: no waiting for the probe interval."""
    monitor = desk.monitor()
    desk.start_xplane("pfd", "mfd")
    desk.manage_opens = {"pfd"}  # management puts it back
    first = monitor.poll()["pfd"]
    desk.now += 0.01  # well inside a probe interval

    desk.close_window("pfd")
    with caplog.at_level(logging.INFO):
        sources = monitor.poll()

    assert first.closed, "the dead capture is released"
    assert sources["pfd"] is not first, "a WGC session does not outlive its window"
    assert desk.managed == [False, True], "and the pass that put it back is routine"
    assert _lines(caplog) == [WINDOW_LOST % "pfd", CAPTURING % "pfd"]


def test_a_window_that_stays_closed_waits_without_repeating_itself(desk, caplog):
    monitor = desk.monitor(manage=False)
    desk.start_xplane("pfd", "mfd")
    monitor.poll()
    desk.close_window("pfd")
    with caplog.at_level(logging.INFO):
        for _ in range(20):
            sources = monitor.poll()
            desk.now += PROBE_INTERVAL
    assert set(sources) == {"mfd"}
    assert _lines(caplog) == [WINDOW_LOST % "pfd"], "lost says it; missing would repeat it"


# -- X-Plane quits, and comes back -------------------------------------------------


def test_xplane_quitting_goes_back_to_waiting_and_a_restart_is_picked_up(desk, caplog):
    monitor = desk.monitor()
    desk.start_xplane("pfd", "mfd")
    monitor.poll()

    with caplog.at_level(logging.INFO):
        desk.quit_xplane()
        assert monitor.poll() == {}
        for _ in range(10):
            desk.now += PROBE_INTERVAL
            assert monitor.poll() == {}
        assert desk.lost_calls == 1, "told once that the session ended"

        desk.start_xplane("pfd", "mfd")
        desk.now += PROBE_INTERVAL
        assert set(monitor.poll()) == {"pfd", "mfd"}

    assert _lines(caplog) == [
        WINDOW_LOST % "pfd", WINDOW_LOST % "mfd", WAITING_FOR_XPLANE,
        XPLANE_FOUND, CAPTURING % "pfd", CAPTURING % "mfd",
    ]
    assert desk.managed[-1] is False, "a new session's first pass is reported in full"
    assert desk.lost_calls == 1


def test_a_restarted_xplane_announces_a_missing_window_again(desk, caplog):
    monitor = desk.monitor(manage=False)
    desk.start_xplane("pfd")
    monitor.poll()  # mfd announced missing
    desk.quit_xplane()
    monitor.poll()
    desk.start_xplane("pfd")
    desk.now += PROBE_INTERVAL
    with caplog.at_level(logging.INFO):
        monitor.poll()
    assert WINDOW_MISSING % "mfd" in _lines(caplog)


# -- window management is paced ----------------------------------------------------


def test_management_backs_off_while_xplane_has_no_pop_out(desk):
    """A sim in its main menu, or an aircraft with no G1000: X-Plane is up and
    the pop-out never comes. Each pass fires commands and waits for a window,
    so they come further apart, up to a cap."""
    monitor = desk.monitor()
    desk.start_xplane()
    passes = []
    for _ in range(int(200 / 0.5)):
        before = len(desk.managed)
        monitor.poll()
        if len(desk.managed) > before:
            passes.append(desk.now)
        desk.now += 0.5
    gaps = [b - a for a, b in zip(passes, passes[1:])]
    assert gaps[0] == pytest.approx(MANAGE_RETRY_INTERVAL, abs=PROBE_INTERVAL)
    assert all(b >= a - 1e-9 for a, b in zip(gaps, gaps[1:])), "never closer together"
    assert max(gaps) <= MANAGE_RETRY_MAX + PROBE_INTERVAL
    assert gaps[-1] == pytest.approx(MANAGE_RETRY_MAX, abs=PROBE_INTERVAL)


def test_a_closed_window_restarts_the_backoff(desk):
    monitor = desk.monitor()
    desk.start_xplane("pfd")
    for _ in range(200):  # long enough to back off to the cap over the mfd
        monitor.poll()
        desk.now += 0.5
    managed = len(desk.managed)
    desk.close_window("pfd")
    monitor.poll()
    assert len(desk.managed) == managed + 1, "a lost window is managed at once"


def test_no_management_pass_once_everything_is_captured(desk):
    monitor = desk.monitor()
    desk.start_xplane("pfd", "mfd")
    for _ in range(100):
        monitor.poll()
        desk.now += PROBE_INTERVAL
    assert desk.managed == [False]


# -- runs that do not wait ------------------------------------------------------------


def test_sources_opened_up_front_are_served_without_looking(desk):
    """`--image` and `--once` open their own sources before the loop."""
    given = {"pfd": Source("pfd"), "mfd": Source("mfd")}
    monitor = desk.monitor(sources=given)
    for _ in range(10):
        assert monitor.poll() == given
        desk.now += PROBE_INTERVAL
    assert desk.looks == 0 and desk.opens == [] and desk.managed == []


def test_with_nothing_to_build_sources_on_nothing_is_rebuilt(desk):
    """An --image run has no window, so no way back from a lost one."""
    source = Source("pfd")
    monitor = CaptureMonitor(DISPLAYS[:1], open_source=None, sources={"pfd": source},
                             xplane_running=desk.xplane_running, clock=desk.clock)
    source.window_closed = True
    assert monitor.poll() == {}
    desk.now += 100
    assert monitor.poll() == {}
    assert desk.looks == 0


def test_close_releases_every_live_source(desk):
    monitor = desk.monitor(manage=False)
    desk.start_xplane("pfd", "mfd")
    monitor.poll()
    monitor.close()
    assert desk.built and all(s.closed for s in desk.built)
    assert monitor.sources == {}


def test_the_probe_interval_is_read_when_the_monitor_is_built(desk, monkeypatch):
    """So a test -- or anything else -- can change it without passing it."""
    monkeypatch.setattr(monitor_module, "PROBE_INTERVAL", 0.0)
    monitor = desk.monitor()
    for _ in range(5):
        monitor.poll()
    assert desk.looks == 5
