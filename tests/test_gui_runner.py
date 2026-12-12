"""Starting, reading and stopping a child process."""

import os
import signal
import subprocess
import sys
import time

import pytest

from glasslinkxp.gui import prefs
from glasslinkxp.gui.runner import (
    CommandRunner,
    Failed,
    Finished,
    Line,
    Started,
    child_environment,
)


def _drain(runner, seconds=10.0):
    """Everything the child said, once it has exited."""
    events = []
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        events += runner.drain()
        if any(isinstance(e, (Finished, Failed)) for e in events):
            return events
        time.sleep(0.02)
    raise AssertionError(f"child did not finish; saw {events}")


def _python(code):
    return [sys.executable, "-c", code]


def test_output_arrives_in_order():
    runner = CommandRunner()
    runner.start(_python("for i in range(5): print(i)"))
    events = _drain(runner)
    assert isinstance(events[0], Started)
    assert [e.text for e in events if isinstance(e, Line)] == ["0", "1", "2", "3", "4"]
    assert events[-1] == Finished(0)


def test_stderr_is_merged_into_the_same_stream():
    """The daemon prints to stdout and logs to stderr; the order matters."""
    runner = CommandRunner()
    runner.start(_python(
        "import sys\n"
        "print('out', flush=True)\n"
        "print('err', file=sys.stderr, flush=True)\n"
    ))
    lines = [e.text for e in _drain(runner) if isinstance(e, Line)]
    assert lines == ["out", "err"]


def test_the_exit_code_is_reported():
    runner = CommandRunner()
    runner.start(_python("raise SystemExit(3)"))
    assert _drain(runner)[-1] == Finished(3)


def test_a_command_that_does_not_exist_fails_without_raising():
    runner = CommandRunner()
    runner.start(["definitely-not-a-real-program-8b21"])
    events = runner.drain()
    assert len(events) == 1 and isinstance(events[0], Failed)
    assert not runner.is_running


def test_a_long_running_child_is_stopped():
    runner = CommandRunner()
    runner.start(_python("import time\nwhile True: time.sleep(0.05)"))
    time.sleep(0.5)
    assert runner.is_running
    runner.stop(grace=3.0)
    assert not runner.is_running


@pytest.mark.skipif(sys.platform == "win32", reason="a console signal does not reach a child "
                    "with no window (measured), which is why the daemon's stdin is closed first")
def test_stopping_lets_the_child_clean_up_first():
    """The daemon closes its publisher and Tesseract in a `finally`, and only
    gets to do that if the stop arrives as a signal it handles."""
    runner = CommandRunner()
    runner.start(_python(
        "import signal, sys, time\n"
        "def bye(*_):\n"
        "    print('cleaned up', flush=True)\n"
        "    sys.exit(0)\n"
        "signal.signal(signal.SIGINT, bye)\n"
        "if hasattr(signal, 'SIGBREAK'): signal.signal(signal.SIGBREAK, bye)\n"
        "print('ready', flush=True)\n"
        "while True: time.sleep(0.05)\n"
    ))
    deadline = time.monotonic() + 10
    seen = []
    while time.monotonic() < deadline and "ready" not in seen:
        seen += [e.text for e in runner.drain() if isinstance(e, Line)]
        time.sleep(0.02)
    assert "ready" in seen
    runner.stop(grace=5.0)
    seen += [e.text for e in runner.drain() if isinstance(e, Line)]
    assert "cleaned up" in seen


def test_a_child_that_ignores_the_signal_is_killed_anyway():
    runner = CommandRunner()
    runner.start(_python(
        "import signal, time\n"
        "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "while True: time.sleep(0.05)\n"
    ))
    time.sleep(0.5)
    runner.stop(grace=1.0)
    assert not runner.is_running


def _wait_for(runner, text, seconds=60.0):
    """Lines the child printed, up to and including the first containing ``text``."""
    seen = []
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        seen += [e.text for e in runner.drain() if isinstance(e, Line)]
        if any(text in line for line in seen):
            return seen
        time.sleep(0.02)
    raise AssertionError(f"never saw {text!r}; saw {seen}")


def test_closing_stdin_is_tried_before_any_signal():
    """The daemon's stop request needs no console: under pythonw.exe the GUI
    has none, and a console control event may never reach the child. So a
    runner holding the child's stdin closes it first -- and this child ignores
    SIGINT, so it can only have left because of that."""
    runner = CommandRunner("daemon", stop_by_closing_stdin=True)
    runner.start(_python(
        "import signal, sys\n"
        "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
        "print('ready', flush=True)\n"
        "sys.stdin.read()\n"
        "print('eof', flush=True)\n"
    ))
    _wait_for(runner, "ready", seconds=10)
    started = time.monotonic()
    runner.stop(grace=5.0)
    assert time.monotonic() - started < 5.0, "it should not have waited for the signal step"
    events = _drain(runner)
    assert "eof" in [e.text for e in events if isinstance(e, Line)]
    assert events[-1] == Finished(0)


def test_one_shot_children_get_no_stdin_to_hold():
    """Only the daemon's runner holds a pipe; anything else reads end of file
    at once, as it always has, and stops the old way."""
    runner = CommandRunner()
    runner.start(_python("import sys\nprint(repr(sys.stdin.read()), flush=True)"))
    assert [e.text for e in _drain(runner) if isinstance(e, Line)] == ["''"]


def _daemon_command(frame):
    return [sys.executable, "-m", "glasslinkxp.main", "run", "--image", str(frame),
            "--publisher", "console"]


@pytest.fixture(scope="module")
def frame(tmp_path_factory):
    from glasslinkxp import synth

    path = tmp_path_factory.mktemp("frames")
    synth.write_menus(path)
    return path / "pfd_top.png"


def _wait_for_file(path, text, seconds=60.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if path.exists() and text in path.read_text(encoding="utf-8", errors="replace"):
            return
        time.sleep(0.05)
    content = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
    raise AssertionError(f"never saw {text!r} in {path}:\n{content}")


def test_the_real_daemon_stops_cleanly_when_its_stdin_closes(frame):
    """End to end over the real CLI: `run --stop-on-eof`, held by the runner
    the GUI uses, stopped by the runner's own `stop()`. It has to leave through
    its `finally` (the "stopped" line), with exit code 0, and without the
    signal step ever being reached."""
    runner = CommandRunner("daemon", stop_by_closing_stdin=True)
    runner.start([*_daemon_command(frame), "--stop-on-eof"], cwd=prefs.project_root())
    _wait_for(runner, "running at")
    started = time.monotonic()
    runner.stop(grace=10.0)
    elapsed = time.monotonic() - started
    events = _drain(runner)
    lines = [e.text for e in events if isinstance(e, Line)]
    assert events[-1] == Finished(0)
    assert any("stdin closed, shutting down" in line for line in lines)
    assert any("stopped: publisher, OCR and capture closed" in line for line in lines)
    assert not any("caught signal" in line for line in lines), "the fallback was needed"
    assert elapsed < 10.0


def test_without_the_flag_closing_stdin_does_not_stop_the_daemon(frame, tmp_path):
    """`run < /dev/null` from a scheduler must not exit the moment it starts,
    so watching stdin is opt-in."""
    log = tmp_path / "daemon.log"
    with open(log, "wb") as out:
        child = subprocess.Popen(  # noqa: S603
            _daemon_command(frame), cwd=prefs.project_root(), stdin=subprocess.PIPE,
            stdout=out, stderr=subprocess.STDOUT, env=child_environment(),
        )
    try:
        _wait_for_file(log, "running at")
        child.stdin.close()
        time.sleep(1.5)
        assert child.poll() is None, log.read_text(encoding="utf-8", errors="replace")
        if sys.platform == "win32":
            return  # there is no SIGINT to send it
        child.send_signal(signal.SIGINT)
        assert child.wait(timeout=20) == 0
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
    text = log.read_text(encoding="utf-8", errors="replace")
    assert "stdin closed" not in text
    assert "caught signal" in text and "stopped: publisher" in text


@pytest.mark.skipif(sys.platform == "win32", reason="kills a parent with SIGKILL")
def test_a_daemon_whose_parent_dies_still_shuts_down_cleanly(frame, tmp_path):
    """The orphan case. A parent holding the daemon's stdin -- as the GUI
    does -- is killed outright, with no chance to call `stop()`. The kernel
    closes its end of the pipe, the daemon reads end of file and leaves
    through its own `finally` rather than running on with nobody to stop it.

    The daemon writes to a file rather than back to the parent, so what it
    said survives the parent; the stdin pipe is the only thing they share.
    """
    log = tmp_path / "daemon.log"
    parent_code = (
        "import subprocess, sys, time\n"
        f"out = open({str(log)!r}, 'wb')\n"
        f"child = subprocess.Popen({[*_daemon_command(frame), '--stop-on-eof']!r},\n"
        "    stdin=subprocess.PIPE, stdout=out, stderr=subprocess.STDOUT)\n"
        "print(child.pid, flush=True)\n"
        "time.sleep(600)\n"
    )
    parent = subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", parent_code], cwd=prefs.project_root(),
        stdout=subprocess.PIPE, text=True, env=child_environment(),
    )
    daemon_pid = int(parent.stdout.readline())
    try:
        _wait_for_file(log, "running at")
        parent.kill()
        parent.wait()
        _wait_for_file(log, "stopped: publisher, OCR and capture closed", seconds=20)
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.wait()
        try:
            os.kill(daemon_pid, signal.SIGKILL)  # only matters if the test failed
        except ProcessLookupError:
            pass
    assert "stdin closed, shutting down" in log.read_text(encoding="utf-8", errors="replace")


def test_stopping_something_that_is_not_running_is_harmless():
    CommandRunner().stop()


def test_starting_twice_is_a_programming_error():
    runner = CommandRunner()
    runner.start(_python("import time\ntime.sleep(5)"))
    with pytest.raises(RuntimeError):
        runner.start(_python("print(1)"))
    runner.stop(grace=2.0)


def test_a_runner_can_be_used_again_after_its_child_exits():
    runner = CommandRunner()
    runner.start(_python("print('first')"))
    _drain(runner)
    runner.start(_python("print('second')"))
    assert [e.text for e in _drain(runner) if isinstance(e, Line)] == ["second"]


def test_draining_is_bounded_so_the_ui_stays_responsive():
    runner = CommandRunner()
    runner.start(_python("for i in range(50): print(i)"))
    _drain(runner)
    runner.events.queue.clear()
    for index in range(30):
        runner.events.put(Line(str(index)))
    assert len(runner.drain(limit=10)) == 10
    assert len(runner.drain()) == 20


def test_children_are_told_not_to_buffer():
    """A block-buffered pipe would hold the daemon's output back for ever."""
    env = child_environment({"PATH": "/usr/bin"})
    assert env["PYTHONUNBUFFERED"] == "1"
    assert env["PYTHONIOENCODING"] == "utf-8"
    assert env["PATH"] == "/usr/bin"


def test_output_is_decoded_even_when_it_is_not_valid_utf8():
    runner = CommandRunner()
    runner.start(_python(
        "import sys\nsys.stdout.buffer.write(b'label \\xff\\n')\nsys.stdout.flush()"
    ))
    lines = [e.text for e in _drain(runner) if isinstance(e, Line)]
    assert lines and lines[0].startswith("label ")


# -- preferences -----------------------------------------------------------


def test_preferences_round_trip(tmp_path):
    path = tmp_path / "gui.json"
    prefs.save({"config_path": "/a/b.toml", "verbose": True, "unknown": 1}, path)
    stored = prefs.load(path)
    assert stored["config_path"] == "/a/b.toml"
    assert stored["verbose"] is True
    assert "unknown" not in stored


def test_a_corrupt_preferences_file_is_ignored(tmp_path):
    path = tmp_path / "gui.json"
    path.write_text("{not json", encoding="utf-8")
    assert prefs.load(path) == prefs.DEFAULTS


def test_missing_preferences_are_the_defaults(tmp_path):
    assert prefs.load(tmp_path / "nothing.json") == prefs.DEFAULTS


def test_an_unwritable_preferences_path_does_not_raise(tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("", encoding="utf-8")
    prefs.save({"verbose": True}, blocker / "gui.json")


def test_the_config_path_asked_for_wins(tmp_path):
    assert prefs.resolve_config_path(tmp_path / "x.toml", "/other.toml") == tmp_path / "x.toml"


def test_the_last_used_config_is_reopened(tmp_path):
    stored = tmp_path / "stored.toml"
    stored.write_text("", encoding="utf-8")
    assert prefs.resolve_config_path(None, str(stored), tmp_path) == stored


def test_a_last_used_config_that_has_been_deleted_is_skipped(tmp_path):
    beside = tmp_path / "config.toml"
    beside.write_text("", encoding="utf-8")
    assert prefs.resolve_config_path(None, str(tmp_path / "gone.toml"), tmp_path) == beside


def test_no_config_anywhere_is_not_an_error(tmp_path):
    assert prefs.resolve_config_path(None, None, tmp_path) is None


def test_the_example_config_ships_with_the_project():
    assert prefs.example_config() is not None
