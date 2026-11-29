"""XPPython3 plugin: writable datarefs for the G1000 softkey labels and the
colour of the cell each label sits on, and for which row of the NAV and COM
boxes the tuning box is on.

    glasslinkxp/softkey/pfd/1 .. 12        pilot PFD   (sim/GPS/g1000n1_softkeyN)
    glasslinkxp/softkey/mfd/1 .. 12        MFD         (sim/GPS/g1000n3_softkeyN)
    glasslinkxp/softkey/<display>/N/bg     int: 0 black, 1 white, 2 yellow, 3 red
    glasslinkxp/radio/com                  int: 1 COM1, 2 COM2, 0 unknown
    glasslinkxp/radio/nav                  int: 1 NAV1, 2 NAV2, 0 unknown
    glasslinkxp/aircraft/acf               read-only data: the user aircraft's
                                           .acf file name, e.g. Cessna_172SP.acf

Each label is a fixed 16-byte, NUL-padded UTF-8 field, so PilotsDeck reads it
as ``glasslinkxp/softkey/pfd/1:s16``. The ``/bg`` datarefs are Int, not byte arrays:
X-Plane types a dataref at registration, and a Stream Deck plugin choosing an
image by value wants a number, not the string "2".

FIELD_WIDTH is one of three places the label width is fixed -- the others are
``publish.field_width`` in the daemon's config and the ``:sNN`` suffix on
every PilotsDeck button. All three have to agree, and changing this one needs
an X-Plane restart, because the buffer is allocated when the accessor is
registered.

16, not 64. The field was widened to 64 on the theory that a wider field cost
nothing but plugin memory, so it may as well be set generously once rather
than tuned. That theory was never measured, and a live deck disagreed with it:
at ``:s64`` the buttons updated visibly more slowly and an empty field
sometimes rendered as "0". 15 usable bytes is enough with room to spare -- the
longest label in labels.txt is "FLIGHT PLAN" at 11 characters -- and
``tests/test_plugin.py`` checks the whole vocabulary against this constant, so
a label too long to fit fails a test rather than reaching a button truncated.

The plugin deliberately does no OCR and no capture -- X-Plane calls its
flight loop inline with the sim, so anything expensive here costs frame rate.
It only creates the datarefs, because the X-Plane Web API can *write* a
dataref but cannot *create* one. The daemon then writes them over the
WebSocket or REST API, both of which have been confirmed against a running
X-Plane. Having no work of its own to do, the plugin registers no flight-loop
callback at all: it costs exactly nothing per frame.

``glasslinkxp/aircraft/acf`` goes the other way: the daemon *reads* it, to
pick the aircraft profile whose softkey pages apply (an SR22's ENGINE key is a
Phenom 300's SYSTEM). The ICAO type code is a standard dataref; the .acf file
name is not, and it is the only thing that tells two variants of one type
apart. It is read-only and has no buffer of its own: every read asks
``xp.getNthAircraftModel(0)`` -- index 0 is always the user's aircraft, and
the call returns ``(file name, full path)`` -- so an aircraft change needs no
message handling, and a read costs one SDK call and only happens when the
daemon asks, every few seconds. A failure reads as an empty name, never as an
exception out of a callback. A daemon talking to a copy of this plugin from
before this dataref existed matches by ICAO code alone, and says so once.

Install: copy this file to  <X-Plane>/Resources/plugins/PythonPlugins/

``glasslinkxp/radio/com`` and ``/nav`` are Int datarefs like ``/bg``, and
for the same reason. They carry no aircraft or display in their names on
purpose: the daemon reads the boxes from wherever the loaded aircraft's
profile says they are, and a button wired to one of these keeps working in
every aircraft. 0 means the daemon cannot say -- no box configured, its
display not being captured, or neither row clearly the selected one.

Note: XPPython3 also ships a higher-level ``datarefs.create_dataref(name,
'string')`` helper. The low-level accessor is used here because it pins the
field to exactly FIELD_WIDTH bytes, which is what the ':s16' address depends
on.

Standard library and the XPPython3 API only: this runs inside XPPython3's own
bundled Python, not the daemon's venv, so it can import nothing else.
"""

from XPPython3 import xp

DISPLAYS = ("pfd", "mfd")
CELLS = 12
FIELD_WIDTH = 16
ACF_DATAREF = "glasslinkxp/aircraft/acf"
#: Which row of each frequency box is selected: 0 unknown, 1 or 2. The names
#: are the daemon's ``radios.DATAREF_NAMES``; tests/test_plugin.py checks the
#: two agree, since this file cannot import the daemon.
RADIO_DATAREFS = ("glasslinkxp/radio/com", "glasslinkxp/radio/nav")


class PythonInterface:
    def __init__(self):
        self.name = "GlassLinkXP"
        self.sig = "com.github.glasslinkxp"
        self.desc = ("Publishes G1000 softkey labels as writable byte-array datarefs, "
                     "and their cell background colour and the selected NAV/COM row "
                     "as writable int datarefs.")
        self.accessors = []
        self.buffers = {}       # label dataref name -> bytearray(FIELD_WIDTH)
        self.ints = {}          # "<label>/bg" -> int 0..3; radio/<box> -> 0..2

    # -- plugin lifecycle -------------------------------------------------
    def XPluginStart(self):
        for display in DISPLAYS:
            for index in range(1, CELLS + 1):
                name = "glasslinkxp/softkey/{}/{}".format(display, index)
                self._create_dataref(name)
                self._create_int_dataref(name + "/bg")
        xp.log("created {} softkey datarefs ({} labels of {} bytes + {} colours)".format(
            len(self.accessors), len(self.buffers), FIELD_WIDTH, len(self.ints)))
        for name in RADIO_DATAREFS:
            self._create_int_dataref(name)
        self._create_acf_dataref()
        return self.name, self.sig, self.desc

    def XPluginEnable(self):
        # Nothing to schedule: the datarefs exist from XPluginStart and the
        # daemon writes them from outside the sim, so there is no per-frame
        # work to register and no frame-rate cost to account for.
        return 1

    def XPluginDisable(self):
        pass

    def XPluginStop(self):
        for accessor in self.accessors:
            xp.unregisterDataAccessor(accessor)
        self.accessors = []

    def XPluginReceiveMessage(self, who, message, param):
        pass

    # -- datarefs ---------------------------------------------------------
    def _create_dataref(self, name):
        self.buffers[name] = bytearray(FIELD_WIDTH)
        accessor = xp.registerDataAccessor(
            name,
            xp.Type_Data,
            1,  # writable, so the Web API can PATCH it
            readData=self.read_data,
            writeData=self.write_data,
            readRefCon=name,
            writeRefCon=name,
        )
        self.accessors.append(accessor)
        self._announce(name)

    def _create_int_dataref(self, name):
        """One writable Int dataref: a cell's background colour class, or a radio row."""
        self.ints[name] = 0
        accessor = xp.registerDataAccessor(
            name,
            xp.Type_Int,
            1,  # writable, so the Web API can PATCH it
            readInt=self.read_int,
            writeInt=self.write_int,
            readRefCon=name,
            writeRefCon=name,
        )
        self.accessors.append(accessor)
        self._announce(name)

    def _create_acf_dataref(self):
        """The read-only dataref the daemon matches aircraft profiles on."""
        accessor = xp.registerDataAccessor(
            ACF_DATAREF,
            xp.Type_Data,
            0,  # read-only: the sim says which aircraft is loaded, nobody else
            readData=self.read_acf,
            readRefCon=ACF_DATAREF,
        )
        self.accessors.append(accessor)
        self._announce(ACF_DATAREF)

    def aircraft_file_name(self):
        """The user aircraft's .acf file name as UTF-8 bytes; empty on any failure."""
        try:
            model = xp.getNthAircraftModel(0)
            name = model[0] if isinstance(model, (tuple, list)) else model
            return str(name or "").encode("utf-8")
        except Exception:  # noqa: BLE001 - nothing may escape a dataref callback
            return b""

    def read_acf(self, refCon, outValue, offset, maxLength):
        # Asked afresh on every read rather than cached, so a newly loaded
        # aircraft is simply the next answer. X-Plane asks for the length
        # first (outValue None) and then for the bytes, which is two SDK calls
        # per read -- against a read every few seconds, nothing.
        name = self.aircraft_file_name()
        if outValue is None:
            return len(name)
        try:
            chunk = name[offset:offset + maxLength]
            outValue[:len(chunk)] = chunk
            return len(chunk)
        except Exception:  # noqa: BLE001 - nothing may escape a dataref callback
            return 0

    def read_int(self, refCon):
        return self.ints.get(refCon, 0)

    def write_int(self, refCon, value):
        if refCon not in self.ints:
            return
        try:
            self.ints[refCon] = int(value)
        except (TypeError, ValueError):
            # A malformed write is a dropped colour, never a plugin that stops
            # servicing the flight loop.
            pass

    def read_data(self, refCon, outValue, offset, maxLength):
        buffer = self.buffers.get(refCon, b"")
        if outValue is None:
            return len(buffer)
        chunk = buffer[offset:offset + maxLength]
        outValue[:len(chunk)] = chunk
        return len(chunk)

    def write_data(self, refCon, inValue, offset, length):
        buffer = self.buffers.get(refCon)
        if buffer is None:
            return
        data = bytes(inValue[:length])
        end = min(FIELD_WIDTH, offset + len(data))
        if offset >= FIELD_WIDTH:
            return
        buffer[offset:end] = data[:end - offset]

    def _announce(self, name):
        """Tell DataRefEditor / DataRefTool about the custom dataref."""
        for signature in ("xplanesdk.examples.DataRefEditor", "com.leecbaker.datareftool"):
            try:
                plugin = xp.findPluginBySignature(signature)
                if plugin != xp.NO_PLUGIN_ID:
                    xp.sendMessageToPlugin(plugin, 0x01000000, name)
            except Exception as exc:  # noqa: BLE001 - never break plugin start
                xp.log("dataref announce failed: {}".format(exc))
