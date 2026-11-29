"""One window per session: the lock, the "show yourself" channel, and the decision.

The POSIX lock and the loopback socket are exercised for real here. The
Windows named mutex is not -- there is no Windows to run it on -- so the
decision logic is also driven through a fake lock, which is what stands in
for it.
"""

import json
import socket
import sys
import threading

import pytest

from glasslinkxp.gui import instance


class FakeLock:
    def __init__(self, free=True):
        self.free = free
        self.held = False
        self.released = 0

    def acquire(self):
        self.held = self.free
        return self.free

    def release(self):
        self.held = False
        self.released += 1


def _wait_for(collected, count=1, timeout=3.0):
    event = threading.Event()
    deadline = threading.Timer(timeout, event.set)
    deadline.start()
    while len(collected) < count and not event.is_set():
        event.wait(0.01)
    deadline.cancel()
    return collected


# -- the lock ------------------------------------------------------------------


@pytest.mark.skipif(sys.platform == "win32", reason="flock is the non-Windows lock")
def test_the_file_lock_admits_one_holder_at_a_time(tmp_path):
    first = instance.FileLock(tmp_path / "gui.lock")
    second = instance.FileLock(tmp_path / "gui.lock")
    assert first.acquire() is True
    assert second.acquire() is False
    first.release()
    assert second.acquire() is True, "released means free -- no stale lock left behind"
    second.release()


@pytest.mark.skipif(sys.platform == "win32", reason="flock is the non-Windows lock")
def test_a_lock_that_cannot_even_be_created_fails_open(tmp_path):
    """Refusing to start over a lock file nobody can write would be worse than
    the second window it exists to prevent."""
    blocker = tmp_path / "file"
    blocker.write_text("x")
    assert instance.FileLock(blocker / "gui.lock").acquire() is True


def test_each_platform_gets_its_own_lock(tmp_path):
    assert isinstance(instance.default_lock("win32"), instance.WindowsMutex)
    lock = instance.default_lock("linux", tmp_path)
    assert isinstance(lock, instance.FileLock) and lock.path.parent == tmp_path


def test_the_mutex_is_per_login_session():
    assert instance.MUTEX_NAME.startswith("Local\\")


class FakeMutexApi:
    """What ``CreateMutexW`` hands back, scripted: (handle, last error)."""

    def __init__(self, handle, error):
        self.result = (handle, error)
        self.closed = []

    def create(self, name):
        return self.result

    def close(self, handle):
        self.closed.append(handle)


def test_the_mutex_is_first_when_it_created_it():
    api = FakeMutexApi(handle=7, error=0)
    mutex = instance.WindowsMutex(api=api)
    assert mutex.acquire() is True
    mutex.release()
    assert api.closed == [7]


def test_the_mutex_is_not_first_when_it_already_existed():
    api = FakeMutexApi(handle=7, error=instance.ERROR_ALREADY_EXISTS)
    assert instance.WindowsMutex(api=api).acquire() is False
    assert api.closed == [7], "the handle to somebody else's mutex is not kept"


def test_a_mutex_made_by_an_elevated_window_means_one_is_running():
    """CreateMutexW gives no handle and ERROR_ACCESS_DENIED when the mutex
    exists but belongs to a process with more rights -- a first window run as
    administrator. That is somebody running, not a call that failed."""
    api = FakeMutexApi(handle=None, error=instance.ERROR_ACCESS_DENIED)
    assert instance.ERROR_ACCESS_DENIED == 5
    assert instance.WindowsMutex(api=api).acquire() is False


def test_a_mutex_call_that_fails_for_any_other_reason_fails_open():
    api = FakeMutexApi(handle=None, error=87)  # ERROR_INVALID_PARAMETER
    assert instance.WindowsMutex(api=api).acquire() is True


# -- the channel ---------------------------------------------------------------


def test_a_second_launch_can_ask_the_first_to_show_itself(tmp_path):
    endpoint = tmp_path / "gui-instance.json"
    heard = []
    listener = instance.Listener(endpoint, heard.append)
    assert listener.start()
    try:
        stored = json.loads(endpoint.read_text())
        assert set(stored) == {"port", "token", "pid"}
        assert instance.ask(endpoint, instance.SHOW) is True
        assert _wait_for(heard) == [instance.SHOW]
    finally:
        listener.close()
    assert not endpoint.exists(), "the first window tidies up its own advertisement"


def test_the_wrong_token_is_not_answered(tmp_path):
    """A stale file pointing at a port that some other program now owns must
    not be mistaken for an answer -- and nobody else can drive the window."""
    endpoint = tmp_path / "gui-instance.json"
    heard = []
    listener = instance.Listener(endpoint, heard.append)
    listener.start()
    try:
        forged = tmp_path / "forged.json"
        forged.write_text(json.dumps({"port": json.loads(endpoint.read_text())["port"],
                                      "token": "0" * 32}))
        assert instance.ask(forged, instance.SHOW) is False
        assert instance.ask(endpoint, "format-c-drive") is False
        assert heard == []
    finally:
        listener.close()


def test_bytes_that_are_not_ascii_do_not_end_the_listener(tmp_path):
    """Compared as text, a stray 0xFF decoded to U+FFFD, compare_digest raised
    TypeError on a non-ASCII str, and the listener thread died -- so every
    later launch was told "already running" and nothing came forward."""
    endpoint = tmp_path / "gui-instance.json"
    heard = []
    listener = instance.Listener(endpoint, heard.append)
    assert listener.start()
    try:
        port = json.loads(endpoint.read_text())["port"]
        with socket.create_connection(("127.0.0.1", port), timeout=2) as conn:
            conn.sendall(b"\xff\xfe hello")
            assert conn.recv(16).strip() == b"no"
        assert instance.ask(endpoint, instance.SHOW) is True
        assert _wait_for(heard) == [instance.SHOW]
    finally:
        listener.close()


def test_a_callback_that_raises_does_not_end_the_listener(tmp_path):
    endpoint = tmp_path / "gui-instance.json"
    heard = []

    def on_request(request):
        heard.append(request)
        if len(heard) == 1:
            raise RuntimeError("the window was busy")

    listener = instance.Listener(endpoint, on_request)
    assert listener.start()
    try:
        assert instance.ask(endpoint, instance.SHOW) is True
        assert instance.ask(endpoint, instance.SHOW) is True
        assert _wait_for(heard, 2) == [instance.SHOW, instance.SHOW]
    finally:
        listener.close()


def test_it_listens_on_loopback_only(tmp_path):
    endpoint = tmp_path / "gui-instance.json"
    listener = instance.Listener(endpoint, lambda _r: None)
    listener.start()
    try:
        assert listener._sock.getsockname()[0] == "127.0.0.1"
    finally:
        listener.close()


def test_nobody_to_ask_is_a_plain_no(tmp_path):
    assert instance.ask(tmp_path / "missing.json", instance.SHOW) is False
    garbage = tmp_path / "garbage.json"
    garbage.write_text("not json")
    assert instance.ask(garbage, instance.SHOW) is False
    # A file left by a window that crashed: the port is closed now.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    stale = tmp_path / "stale.json"
    stale.write_text(json.dumps({"port": port, "token": "t"}))
    assert instance.ask(stale, instance.SHOW, timeout=0.5) is False


def test_closing_leaves_a_newer_windows_advertisement_alone(tmp_path):
    endpoint = tmp_path / "gui-instance.json"
    listener = instance.Listener(endpoint, lambda _r: None)
    listener.start()
    endpoint.write_text(json.dumps({"port": 1, "token": "someone-else"}))
    listener.close()
    assert endpoint.exists()


# -- the decision --------------------------------------------------------------


def test_the_first_launch_opens_a_window_and_says_nothing(tmp_path):
    guard = instance.Guard(FakeLock(free=True), tmp_path / "e.json")
    assert instance.hand_over(guard, background=False) == (True, "")
    assert guard.primary


def test_a_second_launch_by_hand_brings_the_first_forward(tmp_path):
    endpoint = tmp_path / "e.json"
    first = instance.Guard(FakeLock(free=True), endpoint)
    assert first.claim()
    heard = []
    assert first.serve(heard.append)
    try:
        second = instance.Guard(FakeLock(free=False), endpoint)
        assert instance.hand_over(second, background=False) == (False, instance.ALREADY_SHOWN)
        assert _wait_for(heard) == [instance.SHOW]
    finally:
        first.close()


def test_a_second_launch_that_gets_no_answer_still_does_not_open_a_window(tmp_path):
    """The lock says somebody is running; a channel that failed does not change
    that, and two daemons over the same pop-outs is the thing being prevented."""
    second = instance.Guard(FakeLock(free=False), tmp_path / "nobody.json")
    proceed, message = instance.hand_over(second, background=False)
    assert proceed is False
    assert message == instance.ALREADY_RUNNING
    assert "notification area" in message


def test_a_second_launch_at_login_leaves_quietly_without_asking(tmp_path):
    endpoint = tmp_path / "e.json"
    first = instance.Guard(FakeLock(free=True), endpoint)
    first.claim()
    heard = []
    first.serve(heard.append)
    try:
        second = instance.Guard(FakeLock(free=False), endpoint)
        assert instance.hand_over(second, background=True) == (False, "")
        assert heard == [], "a window popping up at login would be a surprise"
    finally:
        first.close()


def test_only_the_first_listens_and_closing_releases_the_lock(tmp_path):
    lock = FakeLock(free=False)
    guard = instance.Guard(lock, tmp_path / "e.json")
    guard.claim()
    assert guard.serve(lambda _r: None) is False
    guard.close()
    assert lock.released == 0, "never held, so nothing to release"

    lock = FakeLock(free=True)
    guard = instance.Guard(lock, tmp_path / "e.json")
    guard.claim()
    guard.serve(lambda _r: None)
    guard.close()
    assert lock.released == 1 and not lock.held
    guard.close()
    assert lock.released == 1


def test_the_answer_shares_the_trays_action_name():
    """Both arrive on the app's one queue and are handled by one switch."""
    from glasslinkxp.gui import tray

    assert instance.SHOW == tray.SHOW


@pytest.mark.skipif(sys.platform == "win32", reason="kernel32 is there to load on Windows")
def test_a_mutex_with_no_kernel32_to_load_fails_open():
    assert instance.WindowsMutex().acquire() is True
