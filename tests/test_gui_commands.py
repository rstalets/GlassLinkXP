"""The GUI can only build argv the real CLI accepts.

Everything the window does it does by running the CLI, and a flag renamed in
main.py would break a page with nothing to say about why. So every command the
GUI can produce is parsed here by main.py's own parser.
"""

import os

import pytest

from glasslinkxp.gui import commands
from glasslinkxp.main import build_parser


def _sample(option: commands.Option):
    """A plausible value for an option, so a full argv can be built."""
    if option.kind == "multi":
        return ["value", "another"]
    return option.choices[0] if option.choices else "value"


@pytest.mark.parametrize("spec", commands.COMMANDS, ids=lambda s: s.name)
def test_every_command_parses_with_no_options(spec):
    assert build_parser().parse_args(commands.build_argv(spec)).command == spec.name


@pytest.mark.parametrize("spec", commands.COMMANDS, ids=lambda s: s.name)
def test_every_command_parses_with_every_option_set(spec):
    values = {option.key: _sample(option) for option in spec.options}
    argv = commands.build_argv(spec, values, config="config.toml", verbose=True)
    args = build_parser().parse_args(argv)
    assert args.command == spec.name
    assert args.config == "config.toml"
    assert args.verbose is True
    for flag in (*(option.flag for option in spec.options), *spec.fixed_args):
        assert getattr(args, flag.lstrip("-").replace("-", "_"), None), \
            f"{spec.name} dropped {flag}"


def test_the_daemon_is_always_started_to_stop_when_its_stdin_closes():
    """How Stop reaches the daemon without a console (see runner.py); and a
    GUI that dies closes the pipe, so the daemon is not left running."""
    argv = commands.build_argv(commands.RUN, {})
    assert argv == ["run", commands.STOP_ON_EOF]
    assert build_parser().parse_args(argv).stop_on_eof is True
    assert all(not spec.fixed_args for spec in commands.COMMANDS if spec is not commands.RUN), \
        "a one-shot child's stdin is DEVNULL, which --stop-on-eof reads as stop"


def test_empty_values_are_omitted():
    argv = commands.build_argv(commands.RUN, {"image": "  ", "publisher": None})
    assert argv == ["run", commands.STOP_ON_EOF]


def test_config_and_verbose_come_first():
    argv = commands.build_argv(commands.RUN, {}, config="c.toml", verbose=True)
    assert argv[:4] == ["-c", "c.toml", "-v", "run"]


def test_a_value_outside_the_choices_is_refused():
    with pytest.raises(ValueError):
        commands.build_argv(commands.RUN, {"publisher": "carrier-pigeon"})


def test_options_are_unique_within_a_command():
    for spec in commands.COMMANDS:
        keys = [option.key for option in spec.options]
        assert len(keys) == len(set(keys)), spec.name


def test_every_subcommand_is_used_by_the_window_or_left_out_for_a_reason():
    """A subcommand added to the CLI has to be decided about."""
    (action,) = [a for a in build_parser()._subparsers._group_actions if a.choices]  # noqa: SLF001
    used = {spec.name for spec in commands.COMMANDS}
    assert not used & set(commands.NOT_OFFERED)
    assert set(action.choices) == used | set(commands.NOT_OFFERED)
    assert all(commands.NOT_OFFERED.values()), "left out without saying why"


def test_child_interpreter_prefers_the_console_build(tmp_path):
    (tmp_path / "pythonw.exe").write_text("")
    (tmp_path / "python.exe").write_text("")
    assert commands.child_interpreter(str(tmp_path / "pythonw.exe")) == \
        str(tmp_path / "python.exe")


def test_child_interpreter_keeps_pythonw_when_there_is_no_console_build(tmp_path):
    pythonw = tmp_path / "pythonw.exe"
    pythonw.write_text("")
    assert commands.child_interpreter(str(pythonw)) == str(pythonw)


def test_child_interpreter_leaves_an_ordinary_interpreter_alone():
    path = os.path.join("somewhere", "python3")
    assert commands.child_interpreter(path) == path


def test_quoted_command_survives_a_path_with_spaces():
    quoted = commands.quote_command(["/opt/my python/python", "-m", "x", "--out", "a b"])
    assert quoted == '"/opt/my python/python" -m x --out "a b"'


def test_a_repeated_option_is_passed_once_per_value():
    argv = commands.build_argv(commands.DUMP_RADIOS,
                               {"region": ["pfd:com:0.1,0.2,0.3,0.4", "mfd:nav:0,0,1,1"]})
    assert argv == ["dump-radios", "--region", "pfd:com:0.1,0.2,0.3,0.4",
                    "--region", "mfd:nav:0,0,1,1"]
    assert build_parser().parse_args(argv).region == ["pfd:com:0.1,0.2,0.3,0.4",
                                                      "mfd:nav:0,0,1,1"]
    assert commands.build_argv(commands.DUMP_RADIOS, {"region": []}) == ["dump-radios"]
