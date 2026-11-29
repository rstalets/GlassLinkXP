"""Start-at-login: the command line, and reading it back, against a fake registry.

`winreg` itself is never touched here -- there is no Windows to touch it on.
What is tested is everything around it: that the line quotes paths with
spaces the way the interpreter will split them, that what it launches is
something the real parser accepts, and that an entry left by another install
is told apart from ours.
"""

import importlib.util

import pytest

from glasslinkxp.gui import autostart
from glasslinkxp.gui.__main__ import build_parser as gui_parser
from glasslinkxp.main import build_parser as main_parser

INSTALL = r"C:\Users\Jo Bloggs\AppData\Roaming\GlassLinkXP"
PYTHONW = INSTALL + r"\.venv\Scripts\pythonw.exe"
CONFIG = INSTALL + r"\config.toml"


class FakeRegistry:
    def __init__(self, values=None, fail=False):
        self.values = dict(values or {})
        self.fail = fail

    def read(self, name):
        if self.fail:
            raise PermissionError("access denied")
        return self.values.get(name)

    def write(self, name, value):
        if self.fail:
            raise PermissionError("access denied")
        self.values[name] = value

    def delete(self, name):
        self.values.pop(name, None)


# -- quoting -------------------------------------------------------------------


@pytest.mark.parametrize("argument", [
    "plain",
    r"C:\Program Files\GlassLinkXP\pythonw.exe",
    r"C:\Users\Jo Bloggs\config.toml",
    "",
    "with \"a quote\" inside",
    "trailing backslash\\",
    "two trailing\\\\",
    r"backslash before \"quote",
    r"\\server\share\config.toml",
    "tab\there",
    "Zoë's config ✈.toml",
])
def test_quoting_round_trips_through_the_c_runtimes_rules(argument):
    assert autostart.split(autostart.quote(argument)) == [argument]


def test_a_path_is_always_quoted_even_without_a_space():
    """The program name is split by Windows itself, not the C runtime, and an
    unquoted one is ambiguous to it as soon as a parent folder has a space."""
    assert autostart.quote(r"C:\x\pythonw.exe") == r'"C:\x\pythonw.exe"'


def test_the_splitter_follows_the_documented_examples():
    # From Microsoft's "Parsing C++ command-line arguments" table.
    assert autostart.split('"abc" d e') == ["abc", "d", "e"]
    assert autostart.split(r'a\\\b d"e f"g h') == [r"a\\\b", "de fg", "h"]
    assert autostart.split(r'a\\\"b c d') == [r'a\"b', "c", "d"]
    assert autostart.split(r'a\\\\"b c" d e') == [r"a\\b c", "d", "e"]


# -- the command line ----------------------------------------------------------


def test_the_command_line_for_an_install_with_a_space_in_it():
    line = autostart.build_command(PYTHONW, CONFIG)
    assert line == f'"{PYTHONW}" -m glasslinkxp.gui -c "{CONFIG}" --tray'
    assert autostart.split(line) == [PYTHONW, "-m", "glasslinkxp.gui", "-c", CONFIG, "--tray"]


def test_with_no_config_file_open_there_is_no_dash_c():
    line = autostart.build_command(PYTHONW, None)
    assert autostart.split(line) == [PYTHONW, "-m", "glasslinkxp.gui", "--tray"]


def test_what_the_entry_runs_is_accepted_by_the_real_parser():
    """The coupling: `-m glasslinkxp.gui` then whatever follows it, parsed by
    that module's own parser, not by a description of it."""
    args = autostart.split(autostart.build_command(PYTHONW, CONFIG))
    assert args[1:3] == ["-m", autostart.MODULE]
    parsed = gui_parser().parse_args(args[3:])
    assert parsed.tray is True
    assert parsed.config == CONFIG


def test_the_module_the_entry_runs_exists_and_can_be_run():
    assert importlib.util.find_spec(autostart.MODULE + ".__main__") is not None


def test_the_cli_takes_the_same_flag_and_dash_c_before_the_subcommand():
    """`gui --tray` on main.py is the documented spelling for a person at a
    prompt; it has to mean the same thing."""
    parsed = main_parser().parse_args(["-c", CONFIG, "gui", "--tray"])
    assert parsed.command == "gui" and parsed.tray is True and parsed.config == CONFIG
    assert main_parser().parse_args(["gui"]).tray is False


def test_the_cli_hands_the_flag_to_the_window(monkeypatch):
    from glasslinkxp.main import main

    seen = {}
    monkeypatch.setattr("glasslinkxp.gui.launch",
                        lambda config_path=None, tray=False: seen.update(tray=tray) or 0)
    assert main(["gui", "--tray"]) == 0
    assert seen == {"tray": True}


def test_the_gui_module_hands_the_flag_to_the_window(monkeypatch):
    from glasslinkxp.gui import __main__ as gui_main

    seen = {}
    monkeypatch.setattr(gui_main, "launch",
                        lambda config_path=None, tray=False: seen.update(
                            config=config_path, tray=tray) or 0)
    assert gui_main.main(["-c", "x.toml", "--tray"]) == 0
    assert seen == {"config": "x.toml", "tray": True}


def test_the_windowless_interpreter_is_preferred(tmp_path):
    scripts = tmp_path / "Scripts"
    scripts.mkdir()
    python = scripts / "python.exe"
    python.touch()
    assert autostart.windowless_interpreter(str(python)) == str(python), \
        "no pythonw beside it: the console one is all there is"
    (scripts / "pythonw.exe").touch()
    assert autostart.windowless_interpreter(str(python)) == str(scripts / "pythonw.exe")
    assert autostart.windowless_interpreter(str(scripts / "pythonw.exe")) == \
        str(scripts / "pythonw.exe")


# -- reading it back -----------------------------------------------------------


def _wanted():
    return autostart.build_command(PYTHONW, CONFIG)


def test_no_registry_means_unavailable_with_a_reason():
    status = autostart.status(None, _wanted())
    assert status.state == autostart.UNAVAILABLE
    assert status.reason and not status.enabled


def test_nothing_registered_is_off():
    status = autostart.status(FakeRegistry(), _wanted())
    assert status.state == autostart.OFF and not status.enabled


def test_enable_then_disable():
    registry = FakeRegistry()
    autostart.enable(registry, _wanted())
    assert registry.values == {"GlassLinkXP": _wanted()}
    assert autostart.status(registry, _wanted()).state == autostart.ON
    autostart.disable(registry)
    assert autostart.status(registry, _wanted()).state == autostart.OFF
    autostart.disable(registry)  # already gone: not an error


def test_case_and_slash_direction_do_not_make_an_entry_stale():
    """Windows paths compare without either; a hand-edited or older entry
    spelled differently is still ours."""
    respelled = autostart.build_command(PYTHONW.upper().replace("\\", "/"), CONFIG.lower())
    registry = FakeRegistry({"GlassLinkXP": respelled})
    assert autostart.status(registry, _wanted()).state == autostart.ON


def test_an_entry_for_another_install_is_stale_and_says_what_it_runs():
    old = autostart.build_command(r"D:\Old place\.venv\Scripts\pythonw.exe", CONFIG)
    status = autostart.status(FakeRegistry({"GlassLinkXP": old}), _wanted())
    assert status.state == autostart.STALE
    assert status.enabled, "the user did turn it on -- just from somewhere else"
    assert old in status.describe()


def test_an_entry_for_another_config_file_is_stale():
    other = autostart.build_command(PYTHONW, INSTALL + r"\other.toml")
    assert autostart.status(FakeRegistry({"GlassLinkXP": other}), _wanted()).state == \
        autostart.STALE


def test_re_enabling_repoints_a_stale_entry():
    registry = FakeRegistry({"GlassLinkXP": r'"D:\Old\pythonw.exe" -m glasslinkxp.gui --tray'})
    autostart.enable(registry, _wanted())
    assert autostart.status(registry, _wanted()).state == autostart.ON


def test_a_registry_that_cannot_be_read_is_unavailable_not_a_crash():
    status = autostart.status(FakeRegistry(fail=True), _wanted())
    assert status.state == autostart.UNAVAILABLE
    assert "access denied" in status.reason


def test_the_real_registry_is_only_used_on_windows():
    assert autostart.default_registry("linux") is None
    assert isinstance(autostart.default_registry("win32"), autostart.WinregRegistry)
    assert autostart.unavailable_reason("win32") == ""
    assert "Windows" in autostart.unavailable_reason("linux")


def test_every_state_has_something_to_say():
    for state in (autostart.OFF, autostart.ON, autostart.STALE):
        assert autostart.Status(state, registered="x").describe()
    assert autostart.Status(autostart.UNAVAILABLE, reason="why").describe() == "why"
