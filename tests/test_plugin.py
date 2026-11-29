"""The XPPython3 plugin's logic, exercised against a stubbed SDK.

XPPython3 only exists inside X-Plane, so the ``XPPython3`` module is faked
here. This does not prove the plugin runs in the sim -- it proves the dataref
buffer handling is correct.
"""

import importlib.util
import sys
import types
from pathlib import Path

import pytest

PLUGIN_PATH = Path(__file__).resolve().parents[1] / "src" / "xppython3" / "PI_GlassLinkXP.py"


class FakeXP:
    Type_Data = 8
    Type_Int = 1
    NO_PLUGIN_ID = -1

    def __init__(self):
        self.accessors = {}
        self.messages = []
        self.logs = []
        self.flight_loops = []
        #: What getNthAircraftModel returns for index 0: (file name, full
        #: path), as XPPython3 documents it -- or an exception to raise.
        self.user_aircraft = ("Cessna_172SP.acf", "/X-Plane 12/Aircraft/Cessna_172SP.acf")
        self.model_calls = []

    def getNthAircraftModel(self, index):
        self.model_calls.append(index)
        if isinstance(self.user_aircraft, Exception):
            raise self.user_aircraft
        return self.user_aircraft

    def log(self, message):
        self.logs.append(message)

    def registerDataAccessor(self, name, dataType, writable, **kwargs):
        assert dataType in (self.Type_Data, self.Type_Int) and writable in (0, 1)
        # An Int dataref must be registered with the int callbacks and a Data
        # dataref with the data ones: X-Plane types the dataref here, and a
        # mismatch is a dataref that reads as 0 forever. A read-only one has
        # no write callback, and a writable one must have one.
        read, write = ("readInt", "writeInt") if dataType == self.Type_Int else (
            "readData", "writeData")
        other = {"readInt", "writeInt", "readData", "writeData"} - {read, write}
        assert read in kwargs, kwargs
        assert (write in kwargs) == (writable == 1), kwargs
        assert not other & set(kwargs), kwargs
        self.accessors[name] = dict(kwargs, dataType=dataType, writable=writable)
        return f"accessor:{name}"

    def unregisterDataAccessor(self, accessor):
        self.accessors.pop(accessor.split(":", 1)[1], None)

    def registerFlightLoopCallback(self, callback, interval, refCon):
        # Kept as a trap rather than removed: the whole point of the plugin is
        # that it does no per-frame work, so a callback appearing here is the
        # regression to catch, not an API to support.
        self.flight_loops.append((callback, interval))
        return callback

    def findPluginBySignature(self, signature):
        return 7 if "DataRefEditor" in signature else self.NO_PLUGIN_ID

    def sendMessageToPlugin(self, plugin, message, param):
        self.messages.append((plugin, message, param))


@pytest.fixture
def plugin(monkeypatch):
    fake_xp = FakeXP()
    module = types.ModuleType("XPPython3")
    module.xp = fake_xp
    monkeypatch.setitem(sys.modules, "XPPython3", module)

    spec = importlib.util.spec_from_file_location("PI_GlassLinkXP", PLUGIN_PATH)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    instance = loaded.PythonInterface()
    instance.XPluginStart()
    return instance, fake_xp


def test_creates_a_label_and_a_colour_dataref_per_cell(plugin):
    instance, fake_xp = plugin
    # 24 labels + 24 backgrounds + 2 radio rows + the aircraft
    assert len(fake_xp.accessors) == 51
    assert "glasslinkxp/softkey/pfd/1" in fake_xp.accessors
    assert "glasslinkxp/softkey/mfd/12" in fake_xp.accessors
    assert "glasslinkxp/softkey/pfd/1/bg" in fake_xp.accessors
    assert "glasslinkxp/softkey/mfd/12/bg" in fake_xp.accessors
    assert len(instance.buffers) == 24 and len(instance.ints) == 26
    assert fake_xp.accessors["glasslinkxp/softkey/pfd/1"]["dataType"] == fake_xp.Type_Data
    assert fake_xp.accessors["glasslinkxp/softkey/pfd/1/bg"]["dataType"] == fake_xp.Type_Int
    assert fake_xp.messages, "custom datarefs should be announced to DataRefEditor"


def test_every_label_in_the_vocabulary_survives_the_field(plugin):
    """The whole vocabulary, not one label chosen as the longest.

    The field is 16 bytes, so the headroom over "FLIGHT PLAN" is four
    characters rather than fifty -- and ``labels.txt`` is meant to be edited by
    users, who add a label whenever somebody finds a softkey nobody had
    listed. Naming the longest label in an assertion pins today's answer; this
    walks the file, so a label that outgrows the field fails here instead of
    reaching a Stream Deck truncated. The width comes from the buffer the
    plugin allocated, not a literal, because that is the thing a label has to
    fit through.
    """
    from glasslinkxp.config import OcrConfig
    from glasslinkxp.ocr import parse_labels
    from glasslinkxp.publish import encode_field

    instance, _ = plugin
    name = "glasslinkxp/softkey/pfd/1"
    width = len(instance.buffers[name])

    labels = parse_labels(Path(OcrConfig().labels_file).read_text(encoding="utf-8"))
    assert labels, "the vocabulary should not be empty"
    for label in labels:
        instance.write_data(name, encode_field(label, width), 0, width)
        assert bytes(instance.buffers[name]).rstrip(b"\x00").decode() == label, (
            f"{label!r} does not survive a {width}-byte field"
        )


def test_int_datarefs_round_trip_and_ignore_junk(plugin):
    instance, _ = plugin
    name = "glasslinkxp/softkey/pfd/4/bg"
    assert instance.read_int(name) == 0
    instance.write_int(name, 2)
    assert instance.read_int(name) == 2
    instance.write_int(name, 3.0)  # the Web API may deliver a float
    assert instance.read_int(name) == 3
    instance.write_int(name, "not a number")  # must not raise or clobber
    assert instance.read_int(name) == 3
    instance.write_int("glasslinkxp/softkey/nope/1/bg", 1)  # unknown: ignored
    assert instance.read_int("glasslinkxp/softkey/nope/1/bg") == 0


def test_read_and_write_round_trip(plugin):
    instance, _ = plugin
    name = "glasslinkxp/softkey/pfd/1"
    instance.write_data(name, b"INSET" + b"\x00" * 11, 0, 16)
    assert instance.read_data(name, None, 0, 16) == 16
    out = bytearray(16)
    assert instance.read_data(name, out, 0, 16) == 16
    assert bytes(out).rstrip(b"\x00") == b"INSET"


def test_write_is_bounded(plugin):
    instance, _ = plugin
    name = "glasslinkxp/softkey/mfd/3"
    instance.write_data(name, b"X" * 256, 0, 256)
    assert len(instance.buffers[name]) == 16
    instance.write_data(name, b"Y", 999, 1)  # past the end: ignored
    assert len(instance.buffers[name]) == 16
    instance.write_data("glasslinkxp/softkey/none", b"Z", 0, 1)  # unknown: ignored


def test_the_plugin_does_no_per_frame_work(plugin):
    """Enable must register nothing with the flight loop.

    The plugin exists only to create the datarefs; the daemon writes them from
    outside the sim over the WebSocket or REST API, both confirmed working
    against a running X-Plane. It used to also poll a JSON file at 5 Hz, as a
    hedge against the Web API refusing to write a plugin-created dataref, and
    that hedge is no longer needed -- so the correct per-frame cost is zero,
    and this is the test that keeps it there.
    """
    instance, fake_xp = plugin
    assert instance.XPluginEnable() == 1
    assert not fake_xp.flight_loops
    instance.XPluginDisable()
    assert not fake_xp.flight_loops
    instance.XPluginStop()
    assert not fake_xp.accessors


# ---------------------------------------------------------------------------
# glasslinkxp/aircraft/acf: the daemon reads it to pick an aircraft profile
# ---------------------------------------------------------------------------


def _read_acf(instance):
    """Read the dataref the way X-Plane does: the length, then the bytes."""
    name = "glasslinkxp/aircraft/acf"
    length = instance.read_acf(name, None, 0, 0)
    out = bytearray(length)
    got = instance.read_acf(name, out, 0, length)
    return bytes(out[:got])


def test_the_aircraft_dataref_is_read_only_data(plugin):
    _instance, fake_xp = plugin
    entry = fake_xp.accessors["glasslinkxp/aircraft/acf"]
    assert entry["dataType"] == fake_xp.Type_Data
    assert entry["writable"] == 0
    assert "writeData" not in entry
    assert any(m[2] == "glasslinkxp/aircraft/acf" for m in fake_xp.messages)


def test_the_aircraft_dataref_reads_the_user_aircraft_file_name(plugin):
    instance, fake_xp = plugin
    assert _read_acf(instance) == b"Cessna_172SP.acf"
    assert set(fake_xp.model_calls) == {0}, "index 0 is the user's aircraft"


def test_the_aircraft_dataref_follows_an_aircraft_change_with_no_message(plugin):
    """Read lazily, so a new aircraft is simply the next answer."""
    instance, fake_xp = plugin
    assert _read_acf(instance) == b"Cessna_172SP.acf"
    fake_xp.user_aircraft = ("Phenom 300 (G1000).acf", "/Aircraft/Phenom/Phenom 300 (G1000).acf")
    assert _read_acf(instance) == "Phenom 300 (G1000).acf".encode()


def test_the_aircraft_dataref_reads_through_the_daemons_decoder(plugin):
    """The plugin writes, the daemon decodes: the two ends of one dataref.

    X-Plane's Web API hands a byte array over as base64, which is the shape
    ``aircraft._decode`` is built for. Non-ASCII survives as UTF-8.
    """
    import base64

    from glasslinkxp.aircraft import _decode

    instance, fake_xp = plugin
    fake_xp.user_aircraft = ("Cessna_172_Ünïcode.acf", "/x")
    wire = base64.b64encode(_read_acf(instance)).decode("ascii")
    assert _decode(wire) == "Cessna_172_Ünïcode.acf"


def test_the_aircraft_dataref_never_raises_out_of_its_callback(plugin):
    instance, fake_xp = plugin
    fake_xp.user_aircraft = RuntimeError("no aircraft loaded yet")
    assert instance.read_acf("glasslinkxp/aircraft/acf", None, 0, 0) == 0
    assert _read_acf(instance) == b""
    fake_xp.user_aircraft = None  # not a tuple at all
    assert _read_acf(instance) == b""
    # A buffer that cannot be written to is the callback's problem, not X-Plane's.
    fake_xp.user_aircraft = ("A.acf", "/A.acf")
    assert instance.read_acf("glasslinkxp/aircraft/acf", object(), 0, 5) == 0


def test_the_aircraft_dataref_honours_offset_and_length(plugin):
    instance, fake_xp = plugin
    fake_xp.user_aircraft = ("ABCDEFGH.acf", "/x")
    out = bytearray(3)
    assert instance.read_acf("glasslinkxp/aircraft/acf", out, 2, 3) == 3
    assert bytes(out) == b"CDE"


def test_the_radio_rows_are_writable_int_datarefs(plugin):
    """Int, like /bg: the daemon sends a Python int, and an Int dataref takes a
    bare JSON number. A Data dataref here would reject every write."""
    from glasslinkxp.radios import DATAREF_NAMES

    instance, fake_xp = plugin
    for name in DATAREF_NAMES:
        accessor = fake_xp.accessors[name]
        assert accessor["dataType"] == fake_xp.Type_Int
        assert accessor["writable"] == 1
        assert instance.read_int(name) == 0, "unknown until the daemon says"
        instance.write_int(name, 2)
        assert instance.read_int(name) == 2
        instance.write_int(name, 1.0)
        assert instance.read_int(name) == 1
    assert any(name in str(m) for m in fake_xp.messages for name in DATAREF_NAMES), \
        "announced to DataRefEditor like the rest"

