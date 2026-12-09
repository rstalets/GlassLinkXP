"""One GlassLinkXP window per login session.

With the window able to hide in the notification area and to start itself at
login, a second launch is easy to cause and hard to see: double-click the
desktop shortcut while the first copy sits in the tray, or open the window by
hand before the login entry has fired. Two windows means two daemons
capturing the same pop-outs and publishing to the same datarefs, each
overwriting the other twenty-odd times a second.

So the first window takes a lock, and a later launch that cannot take it does
not open a window of its own. If it was a launch the user made by hand, it
asks the first one to show itself instead -- which is what double-clicking an
already-running program's shortcut is expected to do -- and if it was the
login entry (``--tray``), it simply leaves.

Two parts, kept separate because they answer different questions:

* **The lock** says who is first. A named mutex on Windows, ``flock`` on a
  file elsewhere. Both are released by the operating system when the process
  ends, however it ends, so a crash cannot leave a stale lock that stops the
  next launch -- the failure a PID file is famous for.
* **The channel** carries "show yourself". The first window listens on
  ``127.0.0.1`` on a port the OS picks, and writes the port and a random
  token to a small file beside the preferences. A later launch connects,
  sends the token and the request, and waits for ``ok``. The token is there
  so that a stale file pointing at a port some other program now owns cannot
  be mistaken for an answer. Loopback only: nothing off the machine can
  reach it.

Everything is injectable -- the lock, the endpoint file, the listener's
callback, the two kernel32 calls -- and the POSIX lock and the socket are
exercised for real in the tests. The Windows mutex's decision is driven over
fake kernel32 results; the real calls are not, there being no Windows here.
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
import socket
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Protocol

from . import prefs

#: ``Local\\`` is per login session, which is the scope that matters: two
#: users on one machine each get their own X-Plane and their own window.
MUTEX_NAME = "Local\\GlassLinkXP.gui"
LOCK_FILE = "gui.lock"
ENDPOINT_FILE = "gui-instance.json"

SHOW = "show"
#: Requests a second launch may make. Anything else is refused.
REQUESTS = (SHOW,)

ERROR_ALREADY_EXISTS = 183
#: What ``CreateMutexW`` reports, with no handle, for a mutex that exists but
#: was created by a process with rights this one lacks.
ERROR_ACCESS_DENIED = 5


class Lock(Protocol):
    def acquire(self) -> bool:
        """True if this process is now the only holder."""

    def release(self) -> None: ...


class MutexApi(Protocol):
    """The two kernel32 calls :class:`WindowsMutex` makes, so the decision it
    takes over their results can be tested without Windows."""

    def create(self, name: str) -> tuple[Any, int]:
        """``CreateMutexW(NULL, FALSE, name)``: the handle, and the last error."""

    def close(self, handle: Any) -> None: ...


class Win32MutexApi:
    """The real calls. Never executed here."""

    def __init__(self) -> None:
        import ctypes  # noqa: PLC0415
        from ctypes import wintypes  # noqa: PLC0415

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        kernel32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel32.CloseHandle.restype = wintypes.BOOL
        self._ctypes = ctypes
        self._kernel32 = kernel32

    def create(self, name: str) -> tuple[Any, int]:
        handle = self._kernel32.CreateMutexW(None, False, name)
        return handle, self._ctypes.get_last_error()

    def close(self, handle: Any) -> None:
        self._kernel32.CloseHandle(handle)


class WindowsMutex:
    """A named mutex. The decision is tested over a fake :class:`MutexApi`;
    the real calls are never executed here."""

    def __init__(self, name: str = MUTEX_NAME, api: MutexApi | None = None) -> None:
        self.name = name
        self._api = api
        self._handle: Any = None

    def acquire(self) -> bool:
        try:
            api = self._api if self._api is not None else Win32MutexApi()
        except Exception:  # noqa: BLE001 - fail open, as below
            return True
        self._api = api
        handle, error = api.create(self.name)
        if not handle:
            if error == ERROR_ACCESS_DENIED:
                # The mutex exists, but was made by a process this one may
                # not open -- a first window running elevated ("Run as
                # administrator", or launched from an elevated X-Plane). That
                # is somebody running, not a failure to ask: carrying on would
                # be the two windows and two daemons this module prevents.
                return False
            # Could not even ask. Failing open -- carrying on as if first --
            # is the lesser harm: refusing would mean GlassLinkXP does not
            # start at all over a call that has nothing to do with it.
            return True
        if error == ERROR_ALREADY_EXISTS:
            api.close(handle)
            return False
        self._handle = handle
        return True

    def release(self) -> None:
        handle, self._handle = self._handle, None
        if handle and self._api is not None:
            self._api.close(handle)


class FileLock:
    """``flock`` on a file. Released by the kernel when the process exits."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._fd: int | None = None

    def acquire(self) -> bool:
        import fcntl  # noqa: PLC0415 - POSIX only

        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        except OSError:
            return True  # fail open, as above
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        self._fd = fd
        return True

    def release(self) -> None:
        fd, self._fd = self._fd, None
        if fd is not None:
            os.close(fd)


def default_lock(platform: str | None = None, directory: Path | None = None) -> Lock:
    if (platform or sys.platform) == "win32":
        return WindowsMutex()
    return FileLock((directory or prefs.prefs_dir()) / LOCK_FILE)


# -- the channel ---------------------------------------------------------------


class Listener:
    """The first window's ear: accepts "show" from a later launch.

    ``on_request`` is called on the listener's own thread, so it must be
    thread-safe -- in the app it is ``queue.Queue.put``, the same queue the
    tray posts to.
    """

    def __init__(self, endpoint: Path, on_request: Callable[[str], None]) -> None:
        self.endpoint = endpoint
        self.on_request = on_request
        self.token = secrets.token_hex(16)
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stopping = threading.Event()

    def start(self) -> bool:
        """Listen and advertise. False if either failed -- the window still opens."""
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.bind(("127.0.0.1", 0))
            sock.listen(4)
            sock.settimeout(0.5)
        except OSError:
            return False
        self._sock = sock
        port = sock.getsockname()[1]
        try:
            self.endpoint.parent.mkdir(parents=True, exist_ok=True)
            self.endpoint.write_text(
                json.dumps({"port": port, "token": self.token, "pid": os.getpid()}),
                encoding="utf-8",
            )
        except OSError:
            self.close()
            return False
        self._thread = threading.Thread(target=self._serve, name="instance", daemon=True)
        self._thread.start()
        return True

    def _serve(self) -> None:
        sock = self._sock
        assert sock is not None
        while not self._stopping.is_set():
            try:
                conn, _addr = sock.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            # Anything one connection does -- bytes that are not ASCII, a
            # callback that raises -- ends that connection, never the loop.
            # This thread is the only ear the window has: if it dies, every
            # later launch is told "already running" and nothing comes forward.
            try:
                with conn:
                    self._answer(conn)
            except Exception:  # noqa: BLE001 - see above
                continue

    def _answer(self, conn: socket.socket) -> None:
        conn.settimeout(2.0)
        try:
            data = conn.recv(256).strip()
        except OSError:
            return
        # Compared as bytes. As text, a non-ASCII byte decodes to U+FFFD, and
        # ``hmac.compare_digest`` raises TypeError for a str that is not ASCII
        # -- which ended this thread for good on a single stray connection.
        token, _, request = data.partition(b" ")
        wanted = request.decode("ascii", "replace")
        if hmac.compare_digest(token, self.token.encode("ascii")) and wanted in REQUESTS:
            try:
                conn.sendall(b"ok\n")
            except OSError:
                pass
            self.on_request(wanted)
        else:
            try:
                conn.sendall(b"no\n")
            except OSError:
                pass

    def close(self) -> None:
        self._stopping.set()
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        # Only remove the file if it is still ours: a later window may have
        # taken over and written its own.
        try:
            stored = json.loads(self.endpoint.read_text(encoding="utf-8"))
            if stored.get("token") == self.token:
                self.endpoint.unlink()
        except (OSError, ValueError, AttributeError):
            pass


def ask(endpoint: Path, request: str, timeout: float = 2.0) -> bool:
    """Send ``request`` to the first window. True if it answered ``ok``."""
    try:
        stored = json.loads(endpoint.read_text(encoding="utf-8"))
        port = int(stored["port"])
        token = str(stored["token"])
    except (OSError, ValueError, KeyError, TypeError):
        return False
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as conn:
            conn.sendall(f"{token} {request}\n".encode("ascii"))
            return conn.recv(16).strip() == b"ok"
    except OSError:
        return False


# -- the decision --------------------------------------------------------------


class Guard:
    """The lock and the channel together, as the launcher uses them."""

    def __init__(self, lock: Lock, endpoint: Path) -> None:
        self.lock = lock
        self.endpoint = endpoint
        self.listener: Listener | None = None
        self.primary = False

    @classmethod
    def default(cls) -> "Guard":
        return cls(default_lock(), prefs.prefs_dir() / ENDPOINT_FILE)

    def claim(self) -> bool:
        self.primary = self.lock.acquire()
        return self.primary

    def serve(self, on_request: Callable[[str], None]) -> bool:
        if not self.primary:
            return False
        self.listener = Listener(self.endpoint, on_request)
        return self.listener.start()

    def ask_primary(self, request: str = SHOW) -> bool:
        return ask(self.endpoint, request)

    def close(self) -> None:
        if self.listener is not None:
            self.listener.close()
            self.listener = None
        if self.primary:
            self.lock.release()
            self.primary = False


#: What a launch that is not first should say, by whether the first answered.
ALREADY_SHOWN = "GlassLinkXP is already open; its window has been brought to the front."
ALREADY_RUNNING = ("GlassLinkXP is already running -- look for its icon in the notification "
                   "area, by the clock. Only one copy runs at a time, so that two of them "
                   "never publish over each other.")


def hand_over(guard: Guard, background: bool) -> tuple[bool, str]:
    """``(open a window?, message)`` for a launch.

    First launch: open, no message. A later one never opens a second window.
    By hand, it asks the first to come forward and says which happened; from
    the login entry it leaves quietly -- popping a window up at login because
    somebody happened to open GlassLinkXP a moment earlier would be a
    surprise, and the one they opened is already in front of them.
    """
    if guard.claim():
        return True, ""
    if background:
        return False, ""
    return False, ALREADY_SHOWN if guard.ask_primary(SHOW) else ALREADY_RUNNING
