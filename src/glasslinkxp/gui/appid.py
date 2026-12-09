"""Who Windows says the window, and its notifications, belong to.

Seen on Windows 11: closing the window to the tray showed the balloon as a
toast headed **"Python"**. Windows names a notification's sender from the
process's AppUserModelID, and a process that never sets one is named after
its executable -- ``pythonw.exe``, whose file description is "Python". The
same identity decides which taskbar button the window groups under.

So the GUI sets an explicit AppUserModelID before any window exists, and
records the name to show for it under ``HKCU\\Software\\Classes\\
AppUserModelId\\<id>``, which is where Windows looks up the display name of
an unpackaged application's ID. Both are per-user, need no elevation, and are
written on every start, so a moved install corrects itself.

Nothing here can stop the window opening: any failure is returned as a
reason and the window carries on as "Python". No ``winreg`` or ``ctypes``
windll at import time, and both calls are injectable, so what is written --
and that a failure is survived -- is tested on Linux.
"""

from __future__ import annotations

import sys
from typing import Callable

from .autostart import Registry, WinregRegistry

#: The AppUserModelID: Company.Product form, no spaces, at most 128 characters.
APP_ID = "GlassLinkXP.GUI"
#: What a notification is headed with, and the taskbar button called.
DISPLAY_NAME = "GlassLinkXP"
#: Where Windows reads the display name of an unpackaged app's ID.
REGISTRY_KEY = rf"Software\Classes\AppUserModelId\{APP_ID}"


def _set_process_app_id(app_id: str) -> None:  # pragma: no cover - Windows only
    import ctypes  # noqa: PLC0415

    result = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(  # type: ignore[attr-defined]
        ctypes.c_wchar_p(app_id)
    )
    if result != 0:  # an HRESULT: 0 is S_OK
        raise OSError(f"SetCurrentProcessExplicitAppUserModelID returned 0x{result & 0xFFFFFFFF:08X}")


def register(
    set_app_id: Callable[[str], None] | None = None,
    registry: Registry | None = None,
    platform: str = sys.platform,
) -> str | None:
    """Give this process GlassLinkXP's identity. None on success, else why not.

    Call before the first window is created: Windows reads the ID when a
    window first appears, and a window already on the taskbar keeps the one it
    was given.
    """
    if platform != "win32":
        return "not Windows"
    set_app_id = set_app_id or _set_process_app_id
    registry = registry or WinregRegistry(REGISTRY_KEY)
    try:
        registry.write("DisplayName", DISPLAY_NAME)
    except Exception as exc:  # noqa: BLE001 - the window must open regardless
        return f"could not record the display name: {exc}"
    try:
        set_app_id(APP_ID)
    except Exception as exc:  # noqa: BLE001
        return f"could not set the application ID: {exc}"
    return None
