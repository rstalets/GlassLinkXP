"""The NAV/COM tuning box: which row of each frequency box is selected.

Everything here runs on synthetic frames (``synth.render_menu("radios")``),
which prove the *logic* -- the relative rule, the halves, the plumbing from
config and profile to dataref -- and nothing about the thresholds. Those come
from one JPEG screenshot and are only checked by ``dump-radios`` against a
live capture (CLAUDE.md, "Synthetic frames are for regression").
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import pytest

from glasslinkxp import radios, synth
from glasslinkxp.config import (
    AppConfig,
    ColorConfig,
    ConfigError,
    RadioRegion,
    StripGeometry,
    default_displays,
    from_mapping,
    parse_radios,
    radios_document,
)
from glasslinkxp.strip import strip_rect

COLOR = ColorConfig()


def regions(display: str = "pfd") -> tuple[RadioRegion, ...]:
    """The rectangles the synthetic frame's boxes are drawn in."""
    return parse_radios(synth.radio_region_tables(display))


def region(box: str, display: str = "pfd") -> RadioRegion:
    return next(r for r in regions(display) if r.box == box)


def read(frame, box: str, config: ColorConfig = COLOR, rect: RadioRegion | None = None):
    return radios.measure(frame, rect or region(box), config)


# ---------------------------------------------------------------------------
# the classifier
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("com,nav", [(1, 2), (2, 1), (1, 1), (2, 2)])
def test_the_cyan_row_is_the_selected_one(com, nav):
    frame = synth.render_menu("radios", radios={"com": com, "nav": nav})
    assert read(frame, "com").row == com
    assert read(frame, "nav").row == nav


def test_the_unselected_half_has_no_cyan_at_all():
    """The property the relative rule leans on: not "less cyan", none."""
    reading = read(synth.render_menu("radios", radios={"com": 1}), "com")
    first, second = reading.fractions
    assert first > 0.05 and second == 0.0


def test_neither_row_cyan_is_unknown():
    frame = synth.render_menu("radios", radios={"com": 0, "nav": 0})
    for box in ("com", "nav"):
        reading = read(frame, box)
        assert reading.row == radios.UNKNOWN
        assert "neither" in reading.reason


def test_both_rows_cyan_is_unknown_not_a_guess():
    frame = synth.render_menu("radios", radios={"com": (1, 2)})
    reading = read(frame, "com")
    assert reading.row == radios.UNKNOWN
    assert "both" in reading.reason


def test_a_frame_with_no_box_on_it_is_unknown():
    """A rectangle over the sky or a strip with no box drawn -- an aircraft
    whose profile is wrong, a reversionary page -- must not invent a row."""
    frame = synth.render_menu("pfd_top")
    for box in ("com", "nav"):
        assert read(frame, box).row == radios.UNKNOWN


def test_a_sloppy_rectangle_taking_in_the_active_column_and_the_label_still_works():
    """Active text is green or white, never cyan; the sky below is blue."""
    frame = synth.render_menu("radios", radios={"com": 2, "nav": 1})
    # The COM box from its active column to past its COM1/COM2 label, and
    # down into the sky under the dark bar.
    com = RadioRegion("pfd", "com", x=0.60, y=0.0, w=0.40, h=0.13)
    # The whole NAV box, label, standby, arrow and active.
    nav = RadioRegion("pfd", "nav", x=0.0, y=0.0, w=0.30, h=0.11)
    assert read(frame, "com", rect=com).row == 2
    assert read(frame, "nav", rect=nav).row == 1


def test_a_green_active_frequency_alone_is_never_read_as_selected():
    """COM1's active is drawn green; a rectangle over only the active column
    must find no cyan in it, whichever row is selected."""
    frame = synth.render_menu("radios", radios={"com": 2})
    active = RadioRegion("pfd", "com", x=0.625, y=0.012, w=0.09, h=0.088)
    reading = read(frame, "com", rect=active)
    assert reading.fractions == (0.0, 0.0)
    assert reading.row == radios.UNKNOWN


def test_a_dimmed_display_still_reads():
    frame = synth.render_menu("radios", radios={"com": 1, "nav": 2}, dim=0.6)
    assert read(frame, "com").row == 1
    assert read(frame, "nav").row == 2


@pytest.mark.parametrize("dim", [0.3, 0.15, 0.05])
def test_a_display_dimmed_past_the_floor_reads_as_unknown_never_the_wrong_row(dim):
    frame = synth.render_menu("radios", radios={"com": 1, "nav": 2}, dim=dim)
    assert read(frame, "com").row in (1, radios.UNKNOWN)
    assert read(frame, "nav").row in (2, radios.UNKNOWN)


def test_a_rectangle_too_small_to_split_is_unknown():
    frame = synth.render_menu("radios")
    tiny = RadioRegion("pfd", "com", x=0.80, y=0.02, w=0.05, h=0.0005)
    reading = read(frame, "com", rect=tiny)
    assert reading.row == radios.UNKNOWN
    assert reading.rows[0].pixels == 0


def test_a_bgra_frame_reads_like_a_bgr_one():
    frame = synth.render_menu("radios")
    bgra = np.dstack([frame, np.full(frame.shape[:2], 255, dtype=np.uint8)])
    assert read(bgra, "com").row == read(frame, "com").row == 1


# -- the rule itself, without pixels -------------------------------------------


@pytest.mark.parametrize("first,second,row", [
    (0.20, 0.0, 1),
    (0.0, 0.20, 2),
    (0.05, 0.004, 1),      # the JPEG's sloppy NAV rectangle, a course line below
    (0.019, 0.0, 0),       # under radio_min_fraction
    (0.0, 0.0, 0),
    (0.10, 0.04, 0),       # both have some; 2.5x is not 3x
    (0.10, 0.10, 0),
])
def test_decide(first, second, row):
    assert radios.decide(first, second, COLOR)[0] == row


def test_at_most_one_row_can_win_whatever_the_numbers():
    rng = np.random.default_rng(1)
    for first, second in rng.random((500, 2)) * 0.3:
        row, _reason = radios.decide(float(first), float(second), COLOR)
        assert row in (0, 1, 2)


@pytest.mark.parametrize("field,value", [
    ("radio_ratio", 1.0), ("radio_ratio", 0.5),
    ("radio_min_fraction", 0.0), ("radio_min_fraction", 1.5),
    ("radio_hue_min", 200), ("radio_hue_max", -1),
    ("radio_saturation_min", 300), ("radio_value_min", -5),
])
def test_threshold_values_that_break_the_rule_are_refused(field, value):
    with pytest.raises(ConfigError):
        ColorConfig(**{field: value}).validate()


def test_a_hue_window_the_wrong_way_round_is_refused():
    with pytest.raises(ConfigError):
        ColorConfig(radio_hue_min=100, radio_hue_max=80).validate()


# -- geometry ------------------------------------------------------------------


def test_the_region_is_rounded_exactly_as_the_strip_is():
    """One rounding rule for every rectangle, so a calibration editor drawing
    one and the pipeline cropping the other agree to the pixel."""
    rect = RadioRegion("pfd", "com", x=0.7713, y=0.0131, w=0.1107, h=0.0887)
    for shape in [(800, 1280, 3), (960, 1280, 3), (767, 1023, 3)]:
        assert radios.region_rect(shape, rect) == strip_rect(
            shape, StripGeometry(x=rect.x, y=rect.y, w=rect.w, h=rect.h))


def test_the_halves_are_equal_and_an_odd_middle_row_belongs_to_neither():
    rect = RadioRegion("pfd", "com", x=0.0, y=0.0, w=0.5, h=0.5)
    top, bottom = radios.half_rects((11, 10, 3), rect)    # 5.5 -> 6 rows
    assert (top.y, top.h, bottom.y, bottom.h) == (0, 3, 3, 3)
    top, bottom = radios.half_rects((15, 10, 3), rect)    # 7.5 -> 8 rows, even
    assert (top.y, top.h, bottom.y, bottom.h) == (0, 4, 4, 4)
    top, bottom = radios.half_rects((14, 10, 3), rect)    # 7 rows, odd
    assert (top.h, bottom.h) == (3, 3) and bottom.y == top.y + top.h + 1


def test_median_hsv_finds_the_cyan_and_nothing_in_white_text():
    frame = synth.render_menu("radios", radios={"com": 1})
    top, bottom = radios.half_rects(frame.shape, region("com"))
    hue, saturation, value = radios.median_hsv(frame[top.slice], COLOR)
    assert 85 <= hue <= 95 and saturation > 150 and value > 150
    assert radios.median_hsv(frame[bottom.slice], COLOR) is None


# ---------------------------------------------------------------------------
# combining displays, and what is published
# ---------------------------------------------------------------------------


def reading(display, box, row):
    measure = radios.RowMeasure(100, 0)
    return radios.RadioReading(display, box, row, (measure, measure), "test")


def test_the_first_display_with_an_answer_gives_it():
    states = radios.combine([reading("pfd", "com", 0), reading("mfd", "com", 2)])
    assert states["com"] == radios.RadioState("com", 2, "mfd")
    assert states["nav"] == radios.RadioState("nav")


def test_disagreeing_displays_take_the_first_and_say_so_at_debug(caplog):
    with caplog.at_level(logging.DEBUG, logger="glasslinkxp.radios"):
        states = radios.combine([reading("pfd", "com", 1), reading("mfd", "com", 2)])
    assert states["com"].row == 1 and states["com"].display == "pfd"
    (record,) = [r for r in caplog.records if "says" in r.getMessage()]
    assert record.levelno == logging.DEBUG
    assert record.getMessage() == "radio com: pfd says 1, mfd says 2 -- using pfd"


def test_the_board_publishes_every_box_as_a_python_int():
    """Int datarefs on the plugin's side; publish.py dispatches on the Python
    type, so a numpy integer or a bool would be the wrong thing to hand it."""
    values = radios.RadioBoard().update([reading("pfd", "com", np.int64(2))])
    assert values == {"glasslinkxp/radio/com": 2, "glasslinkxp/radio/nav": 0}
    assert all(type(v) is int for v in values.values())
    assert tuple(values) == radios.DATAREF_NAMES


def test_the_board_logs_a_change_once_and_not_a_display_swap(caplog):
    board = radios.RadioBoard()
    with caplog.at_level(logging.INFO, logger="glasslinkxp.radios"):
        board.update([])                                   # unknown -> unknown: nothing
        board.update([reading("pfd", "com", 1)])           # -> 1
        board.update([reading("pfd", "com", 1)])           # unchanged
        board.update([reading("mfd", "com", 1)])           # same row, other display
        board.update([reading("pfd", "com", 2)])           # -> 2
        board.update([])                                   # -> unknown
    assert [r.getMessage() for r in caplog.records] == [
        "radio com: 1 (pfd)", "radio com: 2 (pfd)", "radio com: unknown",
    ]


def test_the_datarefs_are_the_ones_the_plugin_registers():
    import ast

    plugin = Path(__file__).resolve().parents[1] / "src" / "xppython3" / "PI_GlassLinkXP.py"
    tree = ast.parse(plugin.read_text(encoding="utf-8"))
    declared = next(
        ast.literal_eval(node.value) for node in tree.body
        if isinstance(node, ast.Assign)
        and any(getattr(t, "id", "") == "RADIO_DATAREFS" for t in node.targets)
    )
    assert tuple(declared) == radios.DATAREF_NAMES


# ---------------------------------------------------------------------------
# [radios] in the config
# ---------------------------------------------------------------------------


def test_config_reads_radios_and_writes_them_back():
    raw = {"radios": {"pfd": {"com": {"x": 0.8, "y": 0.02, "w": 0.1, "h": 0.07}},
                      "mfd": {"nav": {"x": 0.05, "y": 0.02, "w": 0.1, "h": 0.07}}}}
    config = from_mapping(raw)
    assert config.radios == (
        RadioRegion("pfd", "com", 0.8, 0.02, 0.1, 0.07),
        RadioRegion("mfd", "nav", 0.05, 0.02, 0.1, 0.07),
    )
    assert radios_document(config.radios) == raw["radios"]


def test_no_radios_section_watches_nothing():
    assert from_mapping({}).radios == ()
    assert AppConfig(displays=default_displays()).radios == ()


def test_integers_are_fractions_too():
    (only,) = parse_radios({"pfd": {"com": {"x": 0, "y": 0, "w": 1, "h": 1}}})
    assert (only.x, only.w) == (0.0, 1.0) and isinstance(only.w, float)


@pytest.mark.parametrize("table,complaint", [
    ({"hud": {"com": {"x": 0.1, "y": 0.1, "w": 0.1, "h": 0.1}}}, "no display 'hud'"),
    ({"pfd": {"adf": {"x": 0.1, "y": 0.1, "w": 0.1, "h": 0.1}}}, "not a frequency box"),
    ({"pfd": {"com": {"x": 0.1, "y": 0.1, "w": 0.1}}}, "missing h"),
    ({"pfd": {"com": {"x": 0.1, "y": 0.1, "w": 0.1, "h": 0.1, "wdth": 1}}}, "unknown wdth"),
    ({"pfd": {"com": {"x": 1.2, "y": 0.1, "w": 0.1, "h": 0.1}}}, "within 0..1"),
    ({"pfd": {"com": {"x": 0.1, "y": -0.1, "w": 0.1, "h": 0.1}}}, "within 0..1"),
    ({"pfd": {"com": {"x": 0.1, "y": 0.1, "w": 0.0, "h": 0.1}}}, "no area"),
    ({"pfd": {"com": {"x": 0.95, "y": 0.1, "w": 0.1, "h": 0.1}}}, "past the edge"),
    ({"pfd": {"com": {"x": 0.1, "y": 0.95, "w": 0.1, "h": 0.1}}}, "past the edge"),
    ({"pfd": {"com": {"x": True, "y": 0.1, "w": 0.1, "h": 0.1}}}, "must be a number"),
    ({"pfd": {"com": {"x": "0.1", "y": 0.1, "w": 0.1, "h": 0.1}}}, "must be a number"),
    ({"pfd": {"com": [0.1, 0.1, 0.1, 0.1]}}, "must be a table"),
    ({"pfd": "com"}, "must be a table"),
])
def test_a_bad_rectangle_is_refused_with_a_reason(table, complaint):
    with pytest.raises(ConfigError) as exc:
        from_mapping({"radios": table})
    assert complaint in str(exc.value)


def test_a_rectangle_reaching_exactly_the_edge_is_allowed():
    (only,) = parse_radios({"pfd": {"com": {"x": 0.7, "y": 0.9, "w": 0.3, "h": 0.1}}})
    assert only.x + only.w == pytest.approx(1.0)


def test_a_region_on_a_display_the_config_adds_is_accepted():
    raw = {"display": {"copilot": {"window_title": "x"}},
           "radios": {"copilot": {"nav": {"x": 0.1, "y": 0.1, "w": 0.1, "h": 0.1}}}}
    assert from_mapping(raw).radios[0].display == "copilot"


# ---------------------------------------------------------------------------
# the pipeline
# ---------------------------------------------------------------------------


def _pipeline(reader, config):
    from glasslinkxp.pipeline import DisplayPipeline

    return DisplayPipeline(config.display("pfd"), reader, config)


def _config(display="pfd", **color):
    raw = {"radios": synth.radio_region_tables(display)}
    if color:
        raw["color"] = color
    return from_mapping(raw)


def test_the_pipeline_reads_the_boxes_configured_for_its_display(reader):
    result = _pipeline(reader, _config()).process(synth.render_menu("radios"))
    assert {r.box: r.row for r in result.radios} == {"com": 1, "nav": 2}
    assert result.labels == synth.MENUS["radios"], "the strip reads as before"
    assert "radio_ms" in result.timings


def test_a_box_on_another_display_is_not_this_pipelines(reader):
    result = _pipeline(reader, _config("mfd")).process(synth.render_menu("radios"))
    assert result.radios == ()


def test_the_tuning_box_moving_is_seen_on_a_frame_the_gate_serves_from_cache(reader):
    """Outside the gate: the strip has not moved, so no cell is re-read, and
    the radio answer must change all the same."""
    pipeline = _pipeline(reader, _config())
    pipeline.process(synth.render_menu("radios", radios={"com": 1, "nav": 1}))
    result = pipeline.process(synth.render_menu("radios", radios={"com": 2, "nav": 1}))
    assert result.ocr_calls == 0
    assert {r.box: r.row for r in result.radios}["com"] == 2


def test_use_radios_swaps_the_boxes_without_dropping_the_gate(reader):
    pipeline = _pipeline(reader, AppConfig(displays=default_displays()))
    frame = synth.render_menu("radios")
    assert pipeline.process(frame).radios == ()
    pipeline.use_radios(regions("pfd") + regions("mfd"))
    result = pipeline.process(frame)
    assert {r.box for r in result.radios} == {"com", "nav"}
    assert result.ocr_calls == 0, "the cached labels are still good"


def test_minus_v_logs_a_verdict_when_it_changes_not_every_frame(reader, caplog):
    pipeline = _pipeline(reader, _config())
    frame = synth.render_menu("radios")
    with caplog.at_level(logging.DEBUG, logger="glasslinkxp.pipeline"):
        pipeline.process(frame)
        pipeline.process(frame)
    lines = [r.getMessage() for r in caplog.records if " radio " in r.getMessage()]
    assert len(lines) == 2, lines   # com and nav, once each
    assert any(line.startswith("pfd radio com: 1  cyan ") for line in lines)


# ---------------------------------------------------------------------------
# the plugin's side
# ---------------------------------------------------------------------------


def test_a_radio_value_is_patched_as_a_bare_number_and_resent_after_reset():
    """X-Plane types the dataref; an Int one takes a JSON number, and a
    restarted sim has to be sent the row even though it has not changed."""
    from test_publish import FakeSession

    from glasslinkxp.config import PublishConfig
    from glasslinkxp.publish import WebApiPublisher

    names = list(radios.DATAREF_NAMES)
    session = FakeSession(ids={name: 700 + i for i, name in enumerate(names)})
    publisher = WebApiPublisher(PublishConfig(), names, session=session)
    values = {"glasslinkxp/radio/com": 2, "glasslinkxp/radio/nav": 0}
    publisher.publish(values)
    assert ("http://localhost:8086/api/v3/datarefs/700/value", {"data": 2}) in session.patches

    session.patches.clear()
    publisher.publish(values)
    assert session.patches == [], "unchanged, so nothing is sent"

    session.ids = {name: 900 + i for i, name in enumerate(names)}
    publisher.reset()
    publisher.publish(values)
    assert sorted(json["data"] for _url, json in session.patches) == [0, 2]
    assert all(url.split("/")[-2] in ("900", "901") for url, _ in session.patches)
