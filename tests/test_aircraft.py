"""Reading which aircraft is loaded, and switching profiles when it changes.

The reader is exercised against a stub of the Web API endpoints as X-Plane's
documentation describes them -- nothing here has talked to a real X-Plane.
The switching is exercised twice: against stand-in pipelines, for the rules,
and against real ``DisplayPipeline``s fed synthetic frames, for the one thing
that only shows up end to end -- that the change-gating cache does not carry
the old aircraft's corrections into the new one.
"""

import base64
import logging
from dataclasses import replace

import pytest

from glasslinkxp import aircraft, synth
from glasslinkxp.aircraft import (
    ACF_DATAREF,
    ICAO_DATAREF,
    IDENTITY_INTERVAL,
    IDENTITY_RETRY_MAX,
    IdentityReader,
    ProfileTracker,
    selection_message,
)
from glasslinkxp.config import AppConfig, DisplayConfig, PublishConfig
from glasslinkxp.pipeline import DisplayPipeline
from glasslinkxp.profiles import AircraftIdentity, default_library
from glasslinkxp.screens import ScreenLibrary

# ---------------------------------------------------------------------------
# the reader
# ---------------------------------------------------------------------------


class Response:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


def b64(text: str, width: int = 0) -> str:
    raw = text.encode("utf-8")
    return base64.b64encode(raw + b"\x00" * max(0, width - len(raw))).decode("ascii")


class FakeXPlane:
    """The three endpoints the reader uses, answering as the docs say they do."""

    def __init__(self, icao="E55P", acf="Phenom300.acf", plugin=True):
        self.values = {ICAO_DATAREF: icao}
        if plugin:
            self.values[ACF_DATAREF] = acf
        self.ids = {name: 500 + i for i, name in enumerate(sorted(self.values))}
        self.down = False
        self.lookups = []
        self.reads = []
        self.timeouts = []
        self.closed = False

    def get(self, url, params=None, timeout=None):
        self.timeouts.append(timeout)
        if self.down:
            raise ConnectionError("connection refused")
        if url.endswith("/api/capabilities"):
            return Response(200, {"api": {"versions": ["v1", "v2", "v3"]}})
        assert "/api/v3/" in url, f"should talk the negotiated version: {url}"
        if url.endswith("/datarefs"):
            name = (params or {}).get("filter[name]")
            self.lookups.append(name)
            if name not in self.ids:
                return Response(404, {"error_code": "invalid_dataref_name"})
            return Response(200, {"data": [
                {"id": self.ids[name], "name": name, "value_type": "data"}]})
        if url.endswith("/value"):
            dataref_id = int(url.rsplit("/", 2)[-2])
            names = [n for n, i in self.ids.items() if i == dataref_id]
            if not names:
                return Response(404, {"error_code": "invalid_dataref_id"})
            self.reads.append(names[0])
            width = 40 if names[0] == ICAO_DATAREF else 0
            return Response(200, {"data": b64(self.values[names[0]], width)})
        raise AssertionError(f"unexpected GET {url}")

    def close(self):
        self.closed = True


def reader_for(sim, clock=None, **config):
    return IdentityReader(PublishConfig(**config), session=sim,
                          **({"clock": clock} if clock else {}))


def test_reads_the_icao_code_and_the_acf_file_name():
    sim = FakeXPlane()
    assert reader_for(sim).read() == AircraftIdentity(icao="E55P", acf="Phenom300.acf")


def test_the_icao_code_comes_back_nul_padded_and_is_trimmed():
    sim = FakeXPlane(icao="SR22")
    assert reader_for(sim).read().icao == "SR22"


def test_ids_are_looked_up_once_and_then_only_values_are_read():
    sim = FakeXPlane()
    reader = reader_for(sim)
    reader.read()
    reader.read()
    assert sim.lookups == [ICAO_DATAREF, ACF_DATAREF]
    assert sim.reads == [ICAO_DATAREF, ACF_DATAREF] * 2


def test_an_old_plugin_degrades_to_icao_only_with_one_warning(caplog):
    sim = FakeXPlane(plugin=False)
    reader = reader_for(sim)
    with caplog.at_level(logging.WARNING, logger="glasslinkxp.aircraft"):
        first = reader.read()
        second = reader.read()
    assert first == second == AircraftIdentity(icao="E55P", acf="")
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert ACF_DATAREF in warnings[0].getMessage()
    assert "ICAO" in warnings[0].getMessage()


def test_a_sim_serving_no_datarefs_is_not_ready_and_blames_no_plugin(caplog):
    """At X-Plane's main menu the Web API answers but has no datarefs at all
    -- not even X-Plane's own (measured on 12.4.4: datarefs/count is 0). The
    reader once took the missing acf dataref there for an old plugin and
    warned, on a current one. It is a read that says nothing, as when X-Plane
    is down, and the next read asks again."""
    sim = FakeXPlane()
    real_ids = dict(sim.ids)
    sim.ids = {}  # the main menu
    reader = reader_for(sim)
    with caplog.at_level(logging.WARNING, logger="glasslinkxp.aircraft"):
        assert reader.read() is None
        assert reader.read() is None
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert ACF_DATAREF not in sim.lookups, "the plugin's dataref was judged on a sim with none"
    sim.ids = real_ids  # a flight loaded: asked again at once, not after MISSING_RECHECK
    assert reader.read() == AircraftIdentity(icao="E55P", acf="Phenom300.acf")


def test_a_missing_dataref_is_asked_for_again_after_a_while():
    """A read made while plugins were still loading must not decide for the
    whole session."""
    now = [0.0]
    sim = FakeXPlane(plugin=False)
    reader = reader_for(sim, clock=lambda: now[0])
    reader.read()
    reader.read()
    assert sim.lookups.count(ACF_DATAREF) == 1
    sim.values[ACF_DATAREF] = "Phenom300.acf"
    sim.ids[ACF_DATAREF] = 900
    now[0] = aircraft.MISSING_RECHECK + 1
    assert reader.read().acf == "Phenom300.acf"


def test_x_plane_not_answering_reads_as_none_and_does_not_raise():
    sim = FakeXPlane()
    sim.down = True
    assert reader_for(sim).read() is None


def test_requests_use_a_short_timeout_whatever_publish_timeout_says():
    sim = FakeXPlane()
    reader_for(sim, timeout=10.0).read()
    assert sim.timeouts and max(sim.timeouts) <= aircraft.READ_TIMEOUT


def test_a_stale_id_is_dropped_and_looked_up_again():
    sim = FakeXPlane()
    reader = reader_for(sim)
    reader.read()
    sim.ids = {name: 700 + i for i, name in enumerate(sorted(sim.values))}  # a new session
    assert reader.read() is None, "the read that met the stale id fails"
    assert reader.read() == AircraftIdentity(icao="E55P", acf="Phenom300.acf")


def test_an_x_plane_that_ignores_the_filter_is_not_trusted_blindly():
    """Indexed rather than checked, a whole dataref list would hand back the
    id of whichever dataref sorts first."""
    sim = FakeXPlane()
    real_get = sim.get

    def unfiltered(url, params=None, timeout=None):
        if url.endswith("/datarefs"):
            return Response(200, {"data": [{"id": 1, "name": "sim/time/zulu_time_sec"}]})
        return real_get(url, params=params, timeout=timeout)

    sim.get = unfiltered
    # Neither name is in what came back, so not even acf_ICAO was found: a
    # read that says nothing, rather than a wrong id trusted.
    assert reader_for(sim).read() is None


def test_reset_forgets_the_session():
    sim = FakeXPlane()
    reader = reader_for(sim)
    reader.read()
    reader.reset()
    reader.read()
    assert sim.lookups == [ICAO_DATAREF, ACF_DATAREF] * 2


# ---------------------------------------------------------------------------
# the tracker, against stand-ins
# ---------------------------------------------------------------------------


PHENOM = """
[aircraft]
name = "Embraer Phenom 300"
icao = ["E55P"]
acf = ["Phenom"]

[[screen]]
name = "mfd-main"
display = "pfd"
match = { 2 = "MAP", 3 = "DCLTR" }
labels = { 1 = "SYSTEM" }
"""

DEFAULT_PAGES = """
[[screen]]
name = "mfd-main"
display = "pfd"
match = { 2 = "MAP", 3 = "DCLTR" }
labels = { 1 = "ENGINE" }
"""


class FakePipeline:
    def __init__(self):
        self.libraries = []
        self.radio_sets = []

    def use_screens(self, library):
        self.libraries.append(library)

    def use_radios(self, regions):
        self.radio_sets.append(tuple(regions))

    @property
    def labels(self):
        """The labels of the pages searched first: the aircraft's own, or the
        default ones when no profile applies."""
        return [s.labels for s in self.libraries[-1].tiers[0].screens]

    @property
    def tiers(self):
        return [tier.name for tier in self.libraries[-1].tiers]


class FakeReader:
    def __init__(self, identity=None):
        self.identity = identity
        self.reads = 0
        self.resets = 0

    def read(self):
        self.reads += 1
        return self.identity

    def reset(self):
        self.resets += 1


@pytest.fixture
def setup(tmp_path):
    folder = tmp_path / "profiles"
    folder.mkdir()
    (folder / "default.toml").write_text(DEFAULT_PAGES, encoding="utf-8")
    (folder / "phenom300.toml").write_text(PHENOM, encoding="utf-8")
    now = [0.0]
    pipelines = [FakePipeline(), FakePipeline()]
    reader = FakeReader(AircraftIdentity(icao="E55P", acf="Phenom300.acf"))
    tracker = ProfileTracker(pipelines, folder, reader=reader, clock=lambda: now[0])
    return tracker, pipelines, reader, now, folder


def test_a_matching_profile_puts_every_pipeline_on_its_pages(setup):
    tracker, pipelines, _reader, _now, _folder = setup
    tracker.poll()
    for pipeline in pipelines:
        assert pipeline.labels == [{1: "SYSTEM"}]
        assert pipeline.tiers == ["profile 'phenom300'", "default profile"]
    assert tracker.selection.profile.key == "phenom300"


def test_starting_puts_every_pipeline_on_the_default_pages(setup):
    tracker, pipelines, reader, _now, _folder = setup
    tracker.start()
    for pipeline in pipelines:
        assert pipeline.labels == [{1: "ENGINE"}]
        assert pipeline.tiers == ["default profile"]
    assert reader.reads == 0 and tracker.selection is None


def test_nothing_is_swapped_until_the_aircraft_changes(setup):
    tracker, pipelines, reader, now, _folder = setup
    tracker.poll()
    for step in range(1, 5):
        now[0] = step * IDENTITY_INTERVAL
        tracker.poll()
    assert reader.reads == 5
    assert len(pipelines[0].libraries) == 1, "the same aircraft is not a change"


def test_reads_are_paced(setup):
    tracker, _pipelines, reader, now, _folder = setup
    tracker.poll()
    now[0] = IDENTITY_INTERVAL / 2
    tracker.poll()
    assert reader.reads == 1


def test_an_aircraft_change_switches_to_the_default_pages(setup):
    tracker, pipelines, reader, now, _folder = setup
    tracker.poll()
    reader.identity = AircraftIdentity(icao="SR22", acf="Cirrus_SR22.acf")
    now[0] = IDENTITY_INTERVAL
    tracker.poll()
    assert pipelines[0].labels == [{1: "ENGINE"}]
    assert tracker.selection.outcome == "default"


def test_nothing_is_read_while_x_plane_is_not_there(setup):
    tracker, pipelines, reader, _now, _folder = setup
    tracker.poll(xplane_up=False)
    assert reader.reads == 0 and pipelines[0].libraries == []


def test_a_failed_read_keeps_the_pages_and_backs_off(setup):
    tracker, pipelines, reader, now, _folder = setup
    tracker.poll()
    reader.identity = None  # X-Plane stopped answering
    waits = []
    last = reader.reads
    for _ in range(12):
        # Step the clock until the next read happens, and record how long.
        start = now[0]
        while reader.reads == last:
            now[0] += 1.0
            tracker.poll()
        waits.append(now[0] - start)
        last = reader.reads
    assert len(pipelines[0].libraries) == 1, "a failed read is not an aircraft change"
    assert waits[2] > waits[1], "the wait grows"
    assert waits[-1] == IDENTITY_RETRY_MAX
    assert max(waits) <= IDENTITY_RETRY_MAX + 1
    reader.identity = AircraftIdentity(icao="E55P", acf="Phenom300.acf")
    while reader.reads == last:
        now[0] += 1.0
        tracker.poll()
    start, last = now[0], reader.reads
    while reader.reads == last:
        now[0] += 1.0
        tracker.poll()
    assert now[0] - start <= IDENTITY_INTERVAL + 1, "success resets the wait"


def test_x_plane_going_away_returns_to_the_default_and_forgets_the_session(setup):
    tracker, pipelines, reader, _now, _folder = setup
    tracker.poll()
    tracker.forget()
    assert reader.resets == 1
    assert pipelines[0].labels == [{1: "ENGINE"}]
    assert tracker.selection.outcome == "unknown"
    # The next session reads at once, and the same aircraft is a change again.
    tracker.poll()
    assert pipelines[0].labels == [{1: "SYSTEM"}]


def test_an_edited_profile_takes_effect_on_the_next_aircraft_change(setup):
    tracker, pipelines, reader, now, folder = setup
    tracker.poll()
    (folder / "phenom300.toml").write_text(PHENOM.replace('"SYSTEM"', '"SYSTEMS"'))
    reader.identity = AircraftIdentity(icao="SR22")
    now[0] = IDENTITY_INTERVAL
    tracker.poll()
    reader.identity = AircraftIdentity(icao="E55P", acf="Phenom300.acf")
    now[0] = 2 * IDENTITY_INTERVAL
    tracker.poll()
    assert pipelines[0].labels == [{1: "SYSTEMS"}]


def _touch_later(path, seconds=10):
    """Move a file's mtime on, so a test does not depend on the clock's grain."""
    import os

    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + seconds * 1_000_000_000))


def test_an_edited_profile_takes_effect_for_the_aircraft_already_loaded(setup, caplog):
    """README says save, and the change applies. It used to apply only at the
    next aircraft change -- the folder was re-read only when the identity
    changed -- so for the aircraft being flown, saving did nothing at all."""
    tracker, pipelines, reader, now, folder = setup
    tracker.poll()
    assert pipelines[0].labels == [{1: "SYSTEM"}]
    edited = folder / "phenom300.toml"
    edited.write_text(PHENOM.replace('"SYSTEM"', '"SYSTEMS"'))
    _touch_later(edited)
    now[0] = IDENTITY_INTERVAL
    with caplog.at_level(logging.INFO, logger="glasslinkxp.aircraft"):
        tracker.poll()
    assert pipelines[0].labels == [{1: "SYSTEMS"}], "the same aircraft, its new pages"
    assert reader.reads == 2, "found on the identity read it was due anyway"
    assert "aircraft profiles changed on disk; selecting again" in caplog.text


def test_a_profile_created_for_the_loaded_aircraft_applies_without_reloading_it(setup):
    tracker, pipelines, reader, now, folder = setup
    reader.identity = AircraftIdentity(icao="SR22", acf="Cirrus_SR22.acf")
    tracker.poll()
    assert tracker.selection.outcome == "default"
    (folder / "sr22.toml").write_text(
        '[aircraft]\nicao = ["SR22"]\n[[screen]]\nname = "s"\ndisplay = "pfd"\n'
        'match = { 2 = "MAP" }\nlabels = { 1 = "FUEL" }\n', encoding="utf-8")
    now[0] = IDENTITY_INTERVAL
    tracker.poll()
    assert tracker.selection.profile.key == "sr22"
    assert pipelines[0].labels == [{1: "FUEL"}]


def test_a_deleted_profile_stops_applying_without_reloading_the_aircraft(setup):
    tracker, pipelines, _reader, now, folder = setup
    tracker.poll()
    (folder / "phenom300.toml").unlink()
    now[0] = IDENTITY_INTERVAL
    tracker.poll()
    assert tracker.selection.outcome == "default"
    assert pipelines[0].labels == [{1: "ENGINE"}]


@pytest.mark.parametrize("icao,tier", [("E55P", 1), ("SR22", 0)])
def test_an_edited_default_profile_applies_too(setup, icao, tier):
    """To an aircraft with a profile as well: it is the second thing searched."""
    tracker, pipelines, reader, now, folder = setup
    reader.identity = AircraftIdentity(icao=icao)
    tracker.poll()
    edited = folder / "default.toml"
    edited.write_text(DEFAULT_PAGES.replace('"ENGINE"', '"ENGINES"'), encoding="utf-8")
    _touch_later(edited)
    now[0] = IDENTITY_INTERVAL
    tracker.poll()
    (page,) = pipelines[0].libraries[-1].tiers[tier].screens
    assert page.labels == {1: "ENGINES"}


def test_a_default_profile_that_stops_loading_keeps_the_pages_it_had(setup, caplog):
    """Half of an edit, usually. Deleted is a different answer: none."""
    tracker, pipelines, reader, now, folder = setup
    reader.identity = AircraftIdentity(icao="SR22")
    tracker.poll()
    (folder / "default.toml").write_text("[[screen]\n", encoding="utf-8")
    now[0] = IDENTITY_INTERVAL
    with caplog.at_level(logging.WARNING, logger="glasslinkxp.aircraft"):
        tracker.poll()
        assert pipelines[0].labels == [{1: "ENGINE"}]
        assert "the default pages do not load" in caplog.text
        (folder / "default.toml").unlink()
        now[0] = 2 * IDENTITY_INTERVAL
        tracker.poll()
        assert pipelines[0].labels == []
        assert caplog.text.count("no default pages") == 1
        tracker.apply(None)
    assert caplog.text.count("no default pages") == 1, "said once"


def test_files_that_did_not_change_cost_no_swap(setup):
    """Checking costs a listing; swapping costs a full read of every strip."""
    tracker, pipelines, _reader, now, _folder = setup
    for step in range(10):
        now[0] = step * IDENTITY_INTERVAL
        tracker.poll()
    assert len(pipelines[0].libraries) == 1


def test_wake_drops_the_backoff_so_the_aircraft_is_read_as_its_pop_out_is_captured(setup):
    """The reviewer's timeline: X-Plane's window is up at t=0 and its web
    server at t=40. Reads failing from t=0 backed off to 5, 10, 20, 40 s, so
    the next one fell at t=75 and the profile applied over half a minute
    after the server could have answered -- with the pop-outs captured in
    between read on the default pages. The monitor now says when X-Plane is
    found and when a display is captured, and the read happens then."""
    tracker, pipelines, reader, now, _folder = setup
    reader.identity = None
    tracker.wake()                         # X-Plane found, at t=0
    while now[0] < 45.0:
        tracker.poll()
        now[0] += 0.5
    assert pipelines[0].libraries == [], "no answer yet, nothing swapped"
    reader.identity = AircraftIdentity(icao="E55P", acf="Phenom300.acf")  # up at t=40
    tracker.poll()
    assert pipelines[0].libraries == [], "still backing off: the next read is not due"
    tracker.wake()                         # the pfd is captured, at t=45
    tracker.poll()
    assert pipelines[0].labels == [{1: "SYSTEM"}], "read, and applied, at once"


def test_a_broken_profile_is_reported_once_and_does_not_stop_the_others(setup, caplog):
    tracker, pipelines, reader, now, folder = setup
    (folder / "broken.toml").write_text("[aircraft\n", encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="glasslinkxp.aircraft"):
        tracker.start()
        tracker.poll()
        reader.identity = AircraftIdentity(icao="SR22")
        now[0] = IDENTITY_INTERVAL
        tracker.poll()
    broken = [r for r in caplog.records if "broken.toml" in r.getMessage()]
    assert len(broken) == 1
    assert tracker.selection.outcome == "default"


def test_two_profiles_matching_equally_warn_and_use_the_default(setup, caplog):
    tracker, pipelines, _reader, _now, folder = setup
    (folder / "phenom-copy.toml").write_text(PHENOM, encoding="utf-8")
    with caplog.at_level(logging.INFO, logger="glasslinkxp.aircraft"):
        tracker.poll()
    assert pipelines[0].labels == [{1: "ENGINE"}]
    warning = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warning) == 1
    assert "'phenom-copy'" in warning[0].getMessage()
    assert "'phenom300'" in warning[0].getMessage()


def test_with_no_reader_nothing_is_ever_swapped(tmp_path):
    pipeline = FakePipeline()
    tracker = ProfileTracker([pipeline], tmp_path, reader=None)
    tracker.poll()
    tracker.forget()
    assert pipeline.libraries == []


def test_one_line_per_change_in_the_documented_words(setup, caplog):
    tracker, _pipelines, reader, now, _folder = setup
    with caplog.at_level(logging.INFO, logger="glasslinkxp.aircraft"):
        tracker.poll()
        now[0] = IDENTITY_INTERVAL
        tracker.poll()
        reader.identity = AircraftIdentity(icao="C172", acf="Cessna_172SP.acf")
        now[0] = 2 * IDENTITY_INTERVAL
        tracker.poll()
        tracker.forget()
    lines = [r.getMessage() for r in caplog.records if r.name == "glasslinkxp.aircraft"]
    assert lines == [
        "aircraft E55P (Phenom300.acf): profile 'phenom300'",
        "aircraft C172 (Cessna_172SP.acf): no profile matches, using the default pages",
        "aircraft unknown, using the default pages",
    ]


def test_an_unread_part_of_the_identity_is_written_as_a_dash():
    from glasslinkxp.profiles import select

    _level, message = selection_message(select([], AircraftIdentity(icao="E55P")))
    assert message == "aircraft E55P (-): no profile matches, using the default pages"


# ---------------------------------------------------------------------------
# end to end: real pipelines, synthetic frames
# ---------------------------------------------------------------------------

#: A Phenom-ish MFD strip: SYSTEM on softkey 1, where the SR22 has ENGINE.
PHENOM_STRIP = ["SYSTEM", "MAP", "DCLTR", "", "TRAFFIC", "TOPO",
                "TERRAIN", "NEXRAD", "METAR", "", "CHKLIST", "SHW CHRT"]


def test_switching_aircraft_drops_the_cached_corrections(tmp_path, reader, config):
    """The bug this guards against is invisible without the cache reset.

    The strip is the same frame throughout -- the pilot has not pressed a
    key. Under the SR22's pages, page lookup writes ENGINE over the Phenom's
    SYSTEM, and the change gate then serves that corrected result from cache
    on every frame after. Swap the pages and keep the cache, and the next
    frame does no OCR and skips page lookup ("no cell changed"), so ENGINE
    stays published until a softkey is pressed. Reset with the swap, and the
    same frame reads SYSTEM.

    Page lookup is forced onto every cell (``screen_confidence`` above 100)
    and identification made unconditional, so the test does not depend on
    which synthetic glyph happens to read below the threshold: what is being
    tested is which pages apply and whether the cache survives, not OCR.
    """
    ocr = replace(config.ocr, screen_confidence=101.0, screen_match_confidence=0.0)
    display = DisplayConfig(key="pfd")
    app = AppConfig(displays=(display,), ocr=ocr)

    class Reader:
        """The session's Tesseract, behind the forced page-lookup thresholds."""

        def __init__(self, real):
            self._real = real
            self.config = ocr

        def read_best(self, index, variants):
            return self._real.read_best(index, variants)

    folder = tmp_path / "profiles"
    folder.mkdir()
    (folder / "default.toml").write_text(DEFAULT_PAGES, encoding="utf-8")
    (folder / "phenom300.toml").write_text(PHENOM, encoding="utf-8")

    pipeline = DisplayPipeline(display, Reader(reader), app,
                               screens=default_library(folder))
    frame = synth.render_frame(PHENOM_STRIP)

    before = pipeline.process(frame)
    assert before.cells[0].text == "ENGINE", "the SR22's page miscorrects the Phenom"
    assert before.cells[0].by_screen == "mfd-main"
    assert pipeline.process(frame).ocr_calls == 0, "and the gate then serves it from cache"

    identity = FakeReader(AircraftIdentity(icao="E55P", acf="Phenom300.acf"))
    tracker = ProfileTracker([pipeline], folder, reader=identity)
    tracker.poll()

    after = pipeline.process(frame)
    assert after.ocr_calls > 0, "the cache went with the old pages"
    assert after.cells[0].text == "SYSTEM"
    assert after.labels[1:3] == ["MAP", "DCLTR"]


def test_without_the_reset_the_old_correction_would_survive(tmp_path, reader, config):
    """The counterfactual, so the test above is known to be testing something:
    swapping the library alone, with the cache left in place, keeps ENGINE."""
    ocr = replace(config.ocr, screen_confidence=101.0, screen_match_confidence=0.0)
    display = DisplayConfig(key="pfd")
    app = AppConfig(displays=(display,), ocr=ocr)

    class Reader:
        def __init__(self, real):
            self._real = real
            self.config = ocr

        def read_best(self, index, variants):
            return self._real.read_best(index, variants)

    (tmp_path / "default.toml").write_text(DEFAULT_PAGES, encoding="utf-8")
    pipeline = DisplayPipeline(display, Reader(reader), app,
                               screens=default_library(tmp_path))
    frame = synth.render_frame(PHENOM_STRIP)
    pipeline.process(frame)

    phenom = tmp_path / "phenom.toml"
    phenom.write_text(PHENOM, encoding="utf-8")
    from glasslinkxp.profiles import load_profile

    pipeline.screens = ScreenLibrary(list(load_profile(phenom).screens))  # no reset
    assert pipeline.process(frame).cells[0].text == "ENGINE"


# ---------------------------------------------------------------------------
# radio boxes follow the aircraft, as pages do
# ---------------------------------------------------------------------------


def test_a_profile_switch_swaps_the_radio_boxes_and_back(tmp_path, caplog):
    from glasslinkxp.config import RadioRegion, parse_radios

    folder = tmp_path / "profiles"
    folder.mkdir()
    (folder / "sr22.toml").write_text(
        '[aircraft]\nicao = ["SR22"]\n'
        "[radios.pfd]\ncom = { x = 0.8, y = 0.02, w = 0.1, h = 0.07 }\n"
        "[radios.mfd]\nnav = { x = 0.05, y = 0.02, w = 0.1, h = 0.07 }\n",
        encoding="utf-8")
    (folder / "phenom.toml").write_text('[aircraft]\nicao = ["E55P"]\n', encoding="utf-8")
    default = parse_radios({"pfd": {"com": {"x": 0.6, "y": 0.0, "w": 0.1, "h": 0.1},
                                    "nav": {"x": 0.0, "y": 0.0, "w": 0.1, "h": 0.1}}})
    pipelines = [FakePipeline(), FakePipeline()]
    reader = FakeReader(AircraftIdentity(icao="SR22"))
    now = [0.0]
    tracker = ProfileTracker(pipelines, folder, reader=reader, clock=lambda: now[0],
                             default_radios=default, displays=["pfd", "mfd"])

    with caplog.at_level(logging.INFO, logger="glasslinkxp.aircraft"):
        tracker.poll()
        sr22 = pipelines[0].radio_sets[-1]
        assert sr22 == (RadioRegion("pfd", "com", 0.8, 0.02, 0.1, 0.07),
                        RadioRegion("mfd", "nav", 0.05, 0.02, 0.1, 0.07))
        assert pipelines[1].radio_sets[-1] == sr22, "every pipeline, the same set"

        reader.identity = AircraftIdentity(icao="E55P")   # a profile with no [radios]
        now[0] += IDENTITY_INTERVAL
        tracker.poll()
        assert pipelines[0].radio_sets[-1] == default

        reader.identity = AircraftIdentity(icao="SR22")
        now[0] += IDENTITY_INTERVAL
        tracker.poll()
        tracker.forget()                                   # X-Plane quits
        assert pipelines[0].radio_sets[-1] == default

    said = [r.getMessage() for r in caplog.records if r.getMessage().startswith("radio boxes")]
    assert said == [
        "radio boxes from profile 'sr22': com on pfd, nav on mfd",
        "radio boxes from the default: com on pfd, nav on pfd",
        "radio boxes from profile 'sr22': com on pfd, nav on mfd",
        "radio boxes from the default: com on pfd, nav on pfd",
    ]


def test_a_profile_whose_radio_box_names_an_unknown_display_is_skipped(tmp_path, caplog):
    folder = tmp_path / "profiles"
    folder.mkdir()
    (folder / "sr22.toml").write_text(
        '[aircraft]\nicao = ["SR22"]\n'
        "[radios.hud]\ncom = { x = 0.8, y = 0.02, w = 0.1, h = 0.07 }\n", encoding="utf-8")
    pipeline = FakePipeline()
    tracker = ProfileTracker([pipeline], folder,
                             reader=FakeReader(AircraftIdentity(icao="SR22")),
                             displays=["pfd", "mfd"])
    with caplog.at_level(logging.WARNING, logger="glasslinkxp.aircraft"):
        tracker.poll()
    assert tracker.selection.outcome == "default"
    assert "no display 'hud'" in caplog.text
    assert pipeline.radio_sets[-1] == ()


# ---------------------------------------------------------------------------
# so do the titles its windows are found by
# ---------------------------------------------------------------------------


def test_the_window_names_follow_the_aircraft_and_only_changes_are_said(setup, caplog):
    _tracker, pipelines, reader, now, folder = setup
    (folder / "phenom300.toml").write_text(PHENOM + '[windows]\npfd = "phenom"\n',
                                           encoding="utf-8")
    handed = []
    default = {"pfd": "pilot-1000", "mfd": "center-1000"}
    tracker = ProfileTracker(pipelines, folder, reader=reader, clock=lambda: now[0],
                             default_windows=default, on_windows=handed.append)
    with caplog.at_level(logging.INFO, logger="glasslinkxp.aircraft"):
        tracker.start()
        assert handed == [], "nothing is known yet, and the default is in use already"
        tracker.poll()
        assert handed[-1] == {"pfd": "phenom", "mfd": "center-1000"}
        reader.identity = AircraftIdentity(icao="C172")
        now[0] += IDENTITY_INTERVAL
        tracker.poll()
        assert handed[-1] == default
        reader.identity = AircraftIdentity(icao="E55P")
        now[0] += IDENTITY_INTERVAL
        tracker.poll()
        tracker.forget()
        assert handed[-1] == default, "X-Plane quit"
    said = [r.getMessage() for r in caplog.records if r.getMessage().startswith("window names")]
    assert said == ["window names from profile 'phenom300': pfd 'phenom', mfd 'center-1000'",
                    "window names from the default: pfd 'pilot-1000', mfd 'center-1000'"] * 2
