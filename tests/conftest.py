import gc
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from glasslinkxp.config import default_config  # noqa: E402
from glasslinkxp.ocr import SoftkeyReader  # noqa: E402


@pytest.fixture(scope="session")
def config():
    return default_config()


@pytest.fixture(autouse=True)
def _forget_reported_window_ambiguities():
    """capture.best_window reports an ambiguous set of windows once per
    process; each test is a fresh desktop and must see its own report."""
    from glasslinkxp import capture

    capture._REPORTED_AMBIGUITIES.clear()
    yield
    capture._REPORTED_AMBIGUITIES.clear()


@pytest.fixture(scope="session")
def reader(config):
    """One Tesseract instance for the whole test session (it is expensive)."""
    reader = SoftkeyReader(config.ocr)
    yield reader
    reader.close()


_windows_made = 0


def pytest_configure(config):
    """Count the Tk windows made, so that only a test that made one pays for
    :func:`pytest_runtest_logfinish`."""
    try:
        import tkinter
    except ImportError:
        return
    original = tkinter.Tk.__init__

    def counted(self, *args, **kwargs):
        global _windows_made
        _windows_made += 1
        for _ in range(3):
            try:
                return original(self, *args, **kwargs)
            except tkinter.TclError as exc:
                # On Windows a window now and then fails to read Tcl's own
                # library files, and the next one succeeds.
                if "tcl_findLibrary" not in str(exc) and "usable" not in str(exc):
                    raise
        return original(self, *args, **kwargs)

    tkinter.Tk.__init__ = counted


def pytest_runtest_logfinish(nodeid, location):
    """Bury a finished test's window before the next test starts a thread.

    A window and what refers to it are a reference cycle, so Python frees them
    whenever it next collects garbage, on whatever thread that happens to be.
    Tcl aborts the whole process when an interpreter is freed on a thread other
    than its own ("Tcl_AsyncDelete: async handler deleted by the wrong thread",
    seen on Windows as exception 0x80000003), and the child processes' reader
    threads are exactly such threads.
    """
    global _windows_made
    if _windows_made:
        _windows_made = 0
        gc.collect()
