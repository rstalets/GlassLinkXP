"""Every setting the daemon has is described, and the few the window shows are
on the page the description says.

A setting added to config.py and forgotten here would be in no documentation
at all, with nothing to notice. So the coverage is asserted rather than
eyeballed.
"""

from dataclasses import fields
from pathlib import Path

import pytest

from glasslinkxp import config as daemon_config
from glasslinkxp.gui import schema

#: Which config dataclass each form group describes. Read from the schema
#: itself rather than restated here: the reference documentation is generated
#: from the same table, and a second copy of it would be a third thing to keep
#: in step.
SECTIONS = tuple((section, cls) for section, (cls, _table)
                 in schema.SECTION_CLASSES.items())


@pytest.mark.parametrize("section,cls", SECTIONS, ids=[s for s, _ in SECTIONS])
def test_every_config_field_is_described_or_left_out_on_purpose(section, cls):
    described = {setting.key for setting in schema.BY_SECTION[section].settings}
    excluded = {
        key.split(".", 1)[1] for key in schema.NOT_DESCRIBED
        if key.startswith(cls.__name__ + ".")
    }
    missing = {f.name for f in fields(cls)} - described - excluded
    assert not missing, (
        f"{cls.__name__} has settings nothing describes: {sorted(missing)}. "
        f"Add them to schema.{section.upper()}, or to NOT_DESCRIBED with a reason."
    )


@pytest.mark.parametrize("section,cls", SECTIONS, ids=[s for s, _ in SECTIONS])
def test_no_setting_is_described_that_does_not_exist(section, cls):
    described = {setting.key for setting in schema.BY_SECTION[section].settings}
    assert described <= {f.name for f in fields(cls)}


def test_every_exclusion_names_a_real_field():
    for key, reason in schema.NOT_DESCRIBED.items():
        class_name, field_name = key.split(".", 1)
        cls = getattr(daemon_config, class_name)
        assert field_name in {f.name for f in fields(cls)}, key
        assert reason, f"{key} is excluded without saying why"


def test_every_setting_is_explained():
    for group in schema.GROUPS:
        assert group.blurb
        for setting in group.settings:
            assert setting.help, f"{group.section}.{setting.key} has no explanation"


def test_choices_match_what_the_daemon_accepts():
    assert set(schema.setting("ocr", "threshold").choices) == {"otsu", "adaptive"}
    assert set(schema.setting("publish", "target").choices) == \
        {"websocket", "webapi", "console"}


def test_the_publish_targets_are_the_ones_create_publisher_knows():
    """Both lists are short and both are edited by hand; keep them together."""
    import inspect

    from glasslinkxp.publish import create_publisher

    source = inspect.getsource(create_publisher)
    for target in schema.setting("publish", "target").choices:
        assert f'"{target}"' in source, f"publish.py does not handle {target!r}"


def test_a_setting_with_an_unknown_kind_is_refused():
    with pytest.raises(ValueError):
        schema.Setting("x", "colour-wheel", "X", "help")


def test_a_choice_without_choices_is_refused():
    with pytest.raises(ValueError):
        schema.Setting("x", "choice", "X", "help")


# ---------------------------------------------------------------------------
# the generated reference
# ---------------------------------------------------------------------------

DOC = Path(__file__).resolve().parents[1] / "docs" / "CONFIGURATION.md"


def test_the_reference_documentation_is_up_to_date():
    """docs/CONFIGURATION.md is generated from this schema, not written:

        python -m glasslinkxp.gui.schema > docs/CONFIGURATION.md
    """
    assert DOC.is_file(), f"{DOC} is missing; regenerate it"
    assert DOC.read_text(encoding="utf-8") == schema.as_markdown(), (
        "docs/CONFIGURATION.md no longer matches gui/schema.py. Regenerate it:\n"
        "    python -m glasslinkxp.gui.schema > docs/CONFIGURATION.md"
    )


def test_every_setting_reaches_the_reference():
    text = schema.as_markdown()
    for group in schema.GROUPS:
        for setting in group.settings:
            assert f"### `{setting.key}`" in text, f"{group.section}.{setting.key}"
            assert setting.help in text


def test_the_reference_says_where_each_setting_goes():
    text = schema.as_markdown()
    for _cls, table in schema.SECTION_CLASSES.values():
        assert f"`{table}`" in text


def test_the_reference_gives_the_default_for_every_setting():
    for group in schema.GROUPS:
        for setting in group.settings:
            assert schema._default_for(group.section, setting)


def test_every_group_describes_a_real_config_table():
    assert set(schema.SECTION_CLASSES) == {g.section for g in schema.GROUPS}


def test_the_reference_says_where_the_window_shows_a_setting():
    text = schema.as_markdown()
    assert text.count("In the window: Settings.") == sum(
        setting.shown == schema.SETTINGS for group in schema.GROUPS for setting in group.settings)


def test_nothing_about_ocr_or_colour_is_in_the_window():
    """Decided: the shipped values read every display seen so far, and the
    tools for changing them are on the command line."""
    for group in (schema.OCR, schema.COLOR):
        assert not any(setting.shown for setting in group.settings)


def test_the_migration_keeps_exactly_the_settings_the_example_omits():
    """configmigrate must not read "absent from the example" as "retired".

    The example leaves out the settings whose default is a file inside the
    package, so an update would otherwise delete them from a config and then
    write them back. The two lists are in different layers -- one is the
    daemon's, one is the window's -- so this is what keeps them equal.
    """
    from glasslinkxp.configmigrate import KEPT_THOUGH_ABSENT

    package_defaults = {
        f"{group.section}.{setting.key}"
        for group in schema.GROUPS
        for setting in group.settings
        if setting.package_default
    }
    assert KEPT_THOUGH_ABSENT == package_defaults
