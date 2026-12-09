import base64
import json
import logging
import sys
import types
from types import SimpleNamespace

import pytest

from glasslinkxp import publish
from glasslinkxp.config import PublishConfig
from glasslinkxp.publish import (
    ConsolePublisher,
    WebApiPublisher,
    create_publisher,
    encode_field,
    encode_field_b64,
    encode_value,
)

NAMES = [f"glasslinkxp/softkey/pfd/{i}" for i in range(1, 13)]


def test_encode_field_pads_and_truncates():
    assert encode_field("PFD") == b"PFD" + b"\x00" * 13
    assert len(encode_field("PFD")) == 16
    long = encode_field("FLIGHT PLAN LEGS", 16)
    assert len(long) == 16 and long.endswith(b"\x00")
    assert encode_field("") == b"\x00" * 16
    assert base64.b64decode(encode_field_b64("OBS")) == encode_field("OBS")


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        return self._payload


class FakeSession:
    """Stand-in for requests.Session recording what the client would send.

    It answers /api/capabilities the way a current X-Plane does, because the
    publisher asks that question before every id resolution and the answer
    decides which /api/vN the rest of the traffic goes to. The two GETs are
    counted separately so a test about re-resolution is not also counting
    version negotiation.
    """

    def __init__(self, ids=None, patch_status=200, fail=False, versions=("v1", "v2", "v3")):
        self.ids = ids if ids is not None else {name: 100 + i for i, name in enumerate(NAMES)}
        self.patch_status = patch_status
        self.fail = fail
        self.versions = versions
        self.patches = []
        self.list_calls = 0
        self.capability_calls = 0
        self.closed = False

    def get(self, url, timeout=None):
        if url.endswith("/api/capabilities"):
            self.capability_calls += 1
            if self.fail:
                raise ConnectionError("connection refused")
            return FakeResponse(200, {"api": {"versions": list(self.versions)}})
        self.list_calls += 1
        if self.fail:
            raise ConnectionError("connection refused")
        data = [{"id": i, "name": n} for n, i in self.ids.items()]
        data.append({"id": 1, "name": "sim/flightmodel/position/latitude"})
        return FakeResponse(200, {"data": data})

    def patch(self, url, json=None, timeout=None):
        if self.fail:
            raise ConnectionError("connection refused")
        self.patches.append((url, json))
        return FakeResponse(self.patch_status)

    def close(self):
        self.closed = True


def test_webapi_resolves_ids_and_patches_base64():
    session = FakeSession()
    publisher = WebApiPublisher(PublishConfig(), NAMES, session=session)
    assert session.list_calls == 1
    publisher.publish({NAMES[0]: "INSET"})
    url, body = session.patches[0]
    # v3, not the configured v1: the version comes from /api/capabilities.
    assert url.endswith("/api/v3/datarefs/100/value")
    assert base64.b64decode(body["data"]) == encode_field("INSET", PublishConfig().field_width)

    publisher.publish({NAMES[0]: "INSET"})  # unchanged -> no traffic
    assert len(session.patches) == 1
    publisher.publish({NAMES[0]: "PFD"})
    assert len(session.patches) == 2


def test_webapi_re_resolves_after_a_404():
    session = FakeSession(patch_status=404)
    publisher = WebApiPublisher(PublishConfig(), NAMES, session=session)
    publisher.publish({NAMES[0]: "INSET"})
    assert session.list_calls == 2  # startup + re-resolve


def test_webapi_survives_xplane_not_running(caplog):
    session = FakeSession(fail=True)
    publisher = WebApiPublisher(PublishConfig(), NAMES, session=session)
    publisher.publish({NAMES[0]: "INSET"})  # must not raise
    assert "unreachable" in caplog.text.lower()
    publisher.close()
    assert session.closed


def test_webapi_warns_about_missing_datarefs(caplog):
    session = FakeSession(ids={NAMES[0]: 42})
    WebApiPublisher(PublishConfig(), NAMES, session=session)
    assert "not registered" in caplog.text


def test_webapi_negotiates_the_highest_advertised_api_version():
    """REST resolves the version the same way the websocket does.

    It used to interpolate publish.api_version verbatim, so the websocket
    auto-upgraded while REST stayed on whatever the config file said -- v1 by
    default, two versions behind what X-Plane 12 now serves.
    """
    session = FakeSession(versions=("v1", "v2", "v3"))
    publisher = WebApiPublisher(PublishConfig(api_version="v1"), NAMES, session=session)
    publisher.publish({NAMES[0]: "INSET"})
    assert publisher._root.endswith("/api/v3")
    assert session.patches[0][0].endswith("/api/v3/datarefs/100/value")


def test_api_version_falls_back_to_the_floor_when_capabilities_is_unreachable():
    """The configured version is a floor, used only when the sim does not say.

    An X-Plane that does not answer /api/capabilities is an old one, so the
    floor has to stay at the oldest version rather than track the newest.
    """

    class NoCapabilities(FakeSession):
        def get(self, url, timeout=None):
            if url.endswith("/api/capabilities"):
                self.capability_calls += 1
                raise ConnectionError("404 not found")
            return super().get(url, timeout=timeout)

    session = NoCapabilities()
    publisher = WebApiPublisher(PublishConfig(api_version="v1"), NAMES, session=session)
    publisher.publish({NAMES[0]: "INSET"})
    assert publisher._root.endswith("/api/v1")
    assert session.patches[0][0].endswith("/api/v1/datarefs/100/value"), "writes still land"


def test_capabilities_is_asked_once_and_then_cached():
    """Not per publish, and not per write: X-Plane cannot change its answer
    without a restart, which invalidates the dataref ids anyway."""
    session = FakeSession()
    publisher = WebApiPublisher(PublishConfig(), NAMES, session=session)
    assert session.capability_calls == 1
    for label in ("INSET", "PFD", "OBS", "CDI"):
        publisher.publish({NAMES[0]: label, NAMES[1]: label})
    assert len(session.patches) == 8
    assert session.capability_calls == 1


def test_a_failed_negotiation_is_retried_on_the_next_resolve():
    """The floor is not cached: a daemon started before X-Plane must pick up
    the real answer once the sim is up, not stay on v1 for the session."""

    class LateStart(FakeSession):
        answering = False

        def get(self, url, timeout=None):
            if url.endswith("/api/capabilities") and not self.answering:
                self.capability_calls += 1
                raise ConnectionError("connection refused")
            return super().get(url, timeout=timeout)

    session = LateStart(patch_status=404)
    publisher = WebApiPublisher(PublishConfig(retry_interval=0.0), NAMES, session=session)
    assert publisher._root.endswith("/api/v1")
    session.answering = True
    publisher.publish({NAMES[0]: "INSET"})  # the 404 forces a re-resolve
    assert publisher._root.endswith("/api/v3")


def test_console_publisher_only_logs_changes(caplog):
    import logging

    caplog.set_level(logging.INFO)
    publisher = ConsolePublisher()
    publisher.publish({NAMES[0]: "INSET"})
    publisher.publish({NAMES[0]: "INSET"})
    assert caplog.text.count("INSET") == 1


def test_create_publisher_rejects_unknown_targets():
    with pytest.raises(ValueError):
        create_publisher(PublishConfig(target="carrier-pigeon"), NAMES)
    assert create_publisher(PublishConfig(target="console"), NAMES).name == "console"


# ---------------------------------------------------------------------------
# WebSocketPublisher: one message per cycle instead of one PATCH per dataref
# ---------------------------------------------------------------------------


class _FakeWs:
    """A connected websocket-client socket, set non-blocking as the publisher sets it.

    ``replies`` is what X-Plane has sent back and not yet been read. A
    ``recv`` with nothing there raises what a real non-blocking socket raises
    -- ``BlockingIOError`` -- rather than waiting.
    """

    def __init__(self):
        self.sent = []
        self.closed = False
        self.replies: list = []
        self.recvs = 0

    def settimeout(self, _value):
        return None

    def send(self, message):
        self.sent.append(message)

    def recv(self):
        self.recvs += 1
        if not self.replies:
            raise BlockingIOError(11, "Resource temporarily unavailable")
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return reply

    def close(self):
        self.closed = True


@pytest.fixture
def ws_env(monkeypatch):
    """A stubbed websocket module plus a REST session that resolves ids."""
    names = [f"glasslinkxp/softkey/pfd/{i}" for i in range(1, 13)]
    return _ws_env(monkeypatch, names)


@pytest.fixture
def ws_env_with_colors(monkeypatch):
    """The same, with the /bg int datarefs interleaved as the daemon sends them."""
    names = []
    for i in range(1, 13):
        names.append(f"glasslinkxp/softkey/pfd/{i}")
        names.append(f"glasslinkxp/softkey/pfd/{i}/bg")
    return _ws_env(monkeypatch, names)


def _ws_env(monkeypatch, names):
    ws = _FakeWs()
    module = types.ModuleType("websocket")
    module.create_connection = lambda url, timeout=None: ws
    monkeypatch.setitem(sys.modules, "websocket", module)

    session = SimpleNamespace(
        get=lambda url, timeout=None: SimpleNamespace(
            status_code=200,
            json=lambda: {"data": [{"id": 1000 + i, "name": n} for i, n in enumerate(names)]},
        ),
        # the publisher writes over REST on any cycle without a socket
        patch=lambda url, json=None, timeout=None: SimpleNamespace(status_code=200),
        close=lambda: None,
    )
    return names, ws, session


def test_websocket_batches_a_whole_menu_into_one_message(ws_env):
    names, ws, session = ws_env
    pub = publish.WebSocketPublisher(PublishConfig(target="websocket"), names, session=session)
    labels = ["INSET", "", "PFD", "OBS", "CDI", "DME",
              "XPDR", "IDENT", "TMR/REF", "NRST", "", "ALERTS"]

    pub.publish(dict(zip(names, labels)))

    assert len(ws.sent) == 1, "a 12-cell change must cost exactly one message"
    message = json.loads(ws.sent[0])
    assert message["type"] == "dataref_set_values"
    assert len(message["params"]["datarefs"]) == 12
    first = message["params"]["datarefs"][0]
    assert first["id"] == 1000
    assert base64.b64decode(first["value"]).rstrip(b"\x00").decode() == "INSET"


def test_websocket_sends_nothing_when_labels_are_unchanged(ws_env):
    names, ws, session = ws_env
    pub = publish.WebSocketPublisher(PublishConfig(target="websocket"), names, session=session)
    labels = {n: "PFD" for n in names}

    pub.publish(labels)
    ws.sent.clear()
    pub.publish(labels)

    assert ws.sent == []


def test_websocket_sends_only_the_cells_that_changed(ws_env):
    names, ws, session = ws_env
    pub = publish.WebSocketPublisher(PublishConfig(target="websocket"), names, session=session)
    labels = {n: "PFD" for n in names}
    pub.publish(labels)
    ws.sent.clear()

    labels[names[4]] = "GPS"
    pub.publish(labels)

    assert len(ws.sent) == 1
    payload = json.loads(ws.sent[0])["params"]["datarefs"]
    assert len(payload) == 1
    assert payload[0]["id"] == 1004


def test_websocket_reconnects_after_a_send_failure(ws_env):
    names, ws, session = ws_env
    pub = publish.WebSocketPublisher(PublishConfig(target="websocket"), names, session=session)

    def _boom(_message):
        raise OSError("connection reset")

    ws.send = _boom
    pub.publish({names[0]: "INSET"})
    assert pub._ws is None, "a failed send must drop the socket so the next cycle reconnects"

    # The failed send fell through to a REST write, so INSET is already the
    # published value; only a genuinely new label produces another message.
    ws.send = ws.sent.append
    pub.publish({names[0]: "OBS"})
    assert pub._ws is not None
    assert len(ws.sent) == 1


def test_create_publisher_accepts_websocket_target(ws_env):
    names, _ws, session = ws_env
    pub = publish.WebSocketPublisher(PublishConfig(target="websocket"), names, session=session)
    assert pub.name == "websocket"

def test_websocket_falls_back_to_rest_when_it_cannot_connect(monkeypatch):
    """A dead socket must never mean dropped labels, nor a stall per cycle."""
    names = [f"glasslinkxp/softkey/pfd/{i}" for i in range(1, 13)]
    patched = []
    session = SimpleNamespace(
        get=lambda url, timeout=None: SimpleNamespace(
            status_code=200,
            json=lambda: {"data": [{"id": 1000 + i, "name": n} for i, n in enumerate(names)]},
        ),
        patch=lambda url, json=None, timeout=None: (
            patched.append(url), SimpleNamespace(status_code=200)
        )[1],
        close=lambda: None,
    )
    attempts = []
    module = types.ModuleType("websocket")

    def _refuse(url, timeout=None):
        attempts.append(url)
        raise TimeoutError("timed out")

    module.create_connection = _refuse
    monkeypatch.setitem(sys.modules, "websocket", module)

    pub = publish.WebSocketPublisher(
        PublishConfig(target="websocket", retry_interval=60.0), names, session=session
    )
    for cycle in range(5):
        pub.publish({n: f"L{cycle}{i}" for i, n in enumerate(names)})

    assert len(attempts) == 1, "connect must back off, not retry every cycle"
    assert len(patched) == 60, "labels must still be written over REST"


def test_websocket_resumes_batching_once_the_socket_comes_back(monkeypatch):
    names = [f"glasslinkxp/softkey/pfd/{i}" for i in range(1, 13)]
    session = SimpleNamespace(
        get=lambda url, timeout=None: SimpleNamespace(
            status_code=200,
            json=lambda: {"data": [{"id": 1000 + i, "name": n} for i, n in enumerate(names)]},
        ),
        patch=lambda url, json=None, timeout=None: SimpleNamespace(status_code=200),
        close=lambda: None,
    )
    ws = _FakeWs()
    state = {"up": False}
    module = types.ModuleType("websocket")

    def _maybe(url, timeout=None):
        if not state["up"]:
            raise TimeoutError("timed out")
        return ws

    module.create_connection = _maybe
    monkeypatch.setitem(sys.modules, "websocket", module)

    pub = publish.WebSocketPublisher(
        PublishConfig(target="websocket", retry_interval=0.0), names, session=session
    )
    pub.publish({n: "A" for n in names})
    assert pub._fell_back is True
    assert ws.sent == []

    state["up"] = True
    pub.publish({n: "B" for n in names})
    assert pub._fell_back is False
    assert len(ws.sent) == 1, "one batched message once the socket is back"


def test_websocket_negotiates_the_highest_advertised_api_version(monkeypatch):
    names = ["glasslinkxp/softkey/pfd/1"]

    def _get(url, timeout=None):
        if url.endswith("/api/capabilities"):
            return SimpleNamespace(
                status_code=200, json=lambda: {"api": {"versions": ["v1", "v2", "v3"]}}
            )
        return SimpleNamespace(
            status_code=200, json=lambda: {"data": [{"id": 1, "name": names[0]}]}
        )

    session = SimpleNamespace(get=_get, close=lambda: None)
    ws = _FakeWs()
    seen = []
    module = types.ModuleType("websocket")
    module.create_connection = lambda url, timeout=None: (seen.append(url), ws)[1]
    monkeypatch.setitem(sys.modules, "websocket", module)

    pub = publish.WebSocketPublisher(
        PublishConfig(target="websocket", api_version="v1"), names, session=session
    )
    pub.publish({names[0]: "INSET"})

    assert seen == ["ws://127.0.0.1:8086/api/v3"]  # localhost is rewritten; see the IPv4 test


def test_websocket_uses_the_ipv4_literal_instead_of_localhost(monkeypatch):
    """X-Plane binds 127.0.0.1 only; ::1 (which Windows prefers) just hangs."""
    names = ["glasslinkxp/softkey/pfd/1"]

    def _get(url, timeout=None):
        if url.endswith("/api/capabilities"):
            return SimpleNamespace(status_code=200, json=lambda: {"api": {"versions": ["v3"]}})
        return SimpleNamespace(
            status_code=200, json=lambda: {"data": [{"id": 1, "name": names[0]}]}
        )

    session = SimpleNamespace(get=_get, close=lambda: None)
    ws = _FakeWs()
    seen = []
    module = types.ModuleType("websocket")
    module.create_connection = lambda url, timeout=None: (seen.append(url), ws)[1]
    monkeypatch.setitem(sys.modules, "websocket", module)

    pub = publish.WebSocketPublisher(
        PublishConfig(target="websocket", base_url="http://localhost:8086"),
        names,
        session=session,
    )
    pub.publish({names[0]: "INSET"})

    assert seen == ["ws://127.0.0.1:8086/api/v3"]
    # REST keeps whatever the user configured; only the websocket is rewritten.
    assert pub.config.base_url == "http://localhost:8086"


# ---------------------------------------------------------------------------
# Numeric datarefs (the /bg background colour), across all four publishers
# ---------------------------------------------------------------------------

BG_NAMES = [f"{name}/bg" for name in NAMES]


def test_encode_value_splits_strings_from_numbers():
    """X-Plane types the dataref, so the Python type is the whole signal:
    a Data dataref takes base64, an Int dataref takes a bare number."""
    assert encode_value("PFD", 16) == encode_field_b64("PFD", 16)
    assert encode_value(2) == 2
    assert encode_value(0) == 0  # not falsy-dropped, and not "0"
    assert isinstance(encode_value(3), int)


def test_webapi_patches_a_number_not_base64():
    session = FakeSession(ids={NAMES[0]: 100, BG_NAMES[0]: 200})
    publisher = WebApiPublisher(PublishConfig(), [NAMES[0], BG_NAMES[0]], session=session)
    publisher.publish({NAMES[0]: "INSET", BG_NAMES[0]: 3})
    bodies = {url.rsplit("/", 2)[-2]: body for url, body in session.patches}
    assert base64.b64decode(bodies["100"]["data"]) == encode_field("INSET", PublishConfig().field_width)
    assert bodies["200"] == {"data": 3}, "an Int dataref is written as a bare number"


def test_webapi_republishes_a_colour_change_with_an_unchanged_label():
    session = FakeSession(ids={NAMES[0]: 100, BG_NAMES[0]: 200})
    publisher = WebApiPublisher(PublishConfig(), [NAMES[0], BG_NAMES[0]], session=session)
    publisher.publish({NAMES[0]: "STD BARO", BG_NAMES[0]: 0})
    assert len(session.patches) == 2
    publisher.publish({NAMES[0]: "STD BARO", BG_NAMES[0]: 1})
    assert len(session.patches) == 3
    assert session.patches[-1][1] == {"data": 1}


def test_console_publisher_logs_numbers(caplog):
    import logging

    caplog.set_level(logging.INFO)
    publisher = ConsolePublisher()
    publisher.publish({NAMES[0]: "INSET", BG_NAMES[0]: 2})
    publisher.publish({NAMES[0]: "INSET", BG_NAMES[0]: 2})
    assert caplog.text.count("INSET") == 1
    assert BG_NAMES[0] in caplog.text


def test_websocket_batches_labels_and_colours_into_one_message(ws_env_with_colors):
    """One frame is one message whether or not it carries numbers, and each
    dataref is encoded for its own type inside that message."""
    names, ws, session = ws_env_with_colors
    pub = publish.WebSocketPublisher(PublishConfig(target="websocket"), names, session=session)

    values = {}
    for index, name in enumerate(names):
        values[name] = 1 if name.endswith("/bg") else f"KEY{index}"
    pub.publish(values)

    assert len(ws.sent) == 1
    datarefs = json.loads(ws.sent[0])["params"]["datarefs"]
    assert len(datarefs) == 24
    labels = [d for d in datarefs if isinstance(d["value"], str)]
    numbers = [d for d in datarefs if not isinstance(d["value"], str)]
    assert len(labels) == 12 and len(numbers) == 12
    assert base64.b64decode(labels[0]["value"]).rstrip(b"\x00").decode() == "KEY0"
    assert numbers[0]["value"] == 1


def test_websocket_sends_a_colour_change_with_an_unchanged_label(ws_env_with_colors):
    names, ws, session = ws_env_with_colors
    pub = publish.WebSocketPublisher(PublishConfig(target="websocket"), names, session=session)
    values = {n: (0 if n.endswith("/bg") else "PFD") for n in names}
    pub.publish(values)
    ws.sent.clear()

    values["glasslinkxp/softkey/pfd/3/bg"] = 1  # softkey 3 became selected
    pub.publish(values)

    datarefs = json.loads(ws.sent[0])["params"]["datarefs"]
    assert len(datarefs) == 1
    assert datarefs[0]["value"] == 1


# ---------------------------------------------------------------------------
# An X-Plane restart under a daemon that keeps running
# ---------------------------------------------------------------------------
#
# The daemon stops publishing when the sim goes (no windows, no frames), so no
# write fails while it is away and nothing is invalidated by a failure. The
# next session numbers its datarefs afresh and starts them empty. `run` calls
# reset() when X-Plane leaves the desktop; these pin what that has to achieve.


def _restart(session, offset=500):
    """The same datarefs, as a new X-Plane session numbers them."""
    session.ids = {name: offset + i for i, name in enumerate(NAMES)}


def test_without_reset_a_restarted_sim_showing_the_same_labels_gets_nothing():
    """The failure reset() exists for, recorded so it is not reintroduced
    by someone deciding the method is redundant."""
    session = FakeSession()
    publisher = WebApiPublisher(PublishConfig(), NAMES, session=session)
    publisher.publish({NAMES[0]: "INSET"})
    _restart(session)
    session.patches.clear()

    publisher.publish({NAMES[0]: "INSET"})

    assert session.patches == [], "unchanged as far as the publisher knows"


def test_after_reset_the_new_session_is_resolved_and_sent_everything():
    session = FakeSession()
    publisher = WebApiPublisher(PublishConfig(), NAMES, session=session)
    publisher.publish({NAMES[0]: "INSET", NAMES[1]: "PFD"})
    _restart(session)
    session.patches.clear()
    lists, capabilities = session.list_calls, session.capability_calls

    publisher.reset()
    publisher.publish({NAMES[0]: "INSET", NAMES[1]: "PFD"})

    assert session.list_calls == lists + 1, "re-resolved at once, not after retry_interval"
    assert session.capability_calls == capabilities + 1, "and the version asked again"
    assert sorted(url.rsplit("/", 2)[-2] for url, _ in session.patches) == ["500", "501"]


def test_reset_while_the_sim_is_still_starting_retries_until_it_answers():
    session = FakeSession()
    publisher = WebApiPublisher(PublishConfig(retry_interval=0.0), NAMES, session=session)
    publisher.publish({NAMES[0]: "INSET"})
    publisher.reset()

    session.fail = True  # web server not up yet
    publisher.publish({NAMES[0]: "INSET"})  # must not raise
    session.fail = False
    _restart(session)
    publisher.publish({NAMES[0]: "INSET"})

    assert session.patches[-1][0].endswith("/datarefs/500/value")


def test_websocket_reset_drops_the_socket_and_resends_on_a_new_one(ws_env):
    names, ws, session = ws_env
    pub = publish.WebSocketPublisher(PublishConfig(target="websocket"), names, session=session)
    labels = {n: "PFD" for n in names}
    pub.publish(labels)
    old_socket = pub._ws

    pub.reset()
    assert old_socket.closed, "the socket was to the sim that quit"
    assert pub._ws is None

    ws.sent.clear()
    ws.closed = False
    pub.publish(labels)  # the same labels: a new session has never had them

    assert pub._ws is not None
    assert len(ws.sent) == 1
    assert len(json.loads(ws.sent[0])["params"]["datarefs"]) == len(names)


def test_console_reset_logs_the_labels_again(caplog):
    import logging

    caplog.set_level(logging.INFO)
    pub = ConsolePublisher()
    pub.publish({"a": "INSET"})
    caplog.clear()
    pub.reset()
    pub.publish({"a": "INSET"})
    assert "INSET" in caplog.text


# ---------------------------------------------------------------------------
# X-Plane's replies are read, not left to pile up
# ---------------------------------------------------------------------------


def _result(req_id, success=True, **extra):
    return json.dumps({"req_id": req_id, "type": "result", "success": success, **extra})


def test_websocket_reads_the_replies_that_have_arrived_before_sending(ws_env):
    """X-Plane answers every dataref_set_values with a result. Nothing ever
    read them, so over an all-day session they could only accumulate in the
    receive buffer (whether that ever filled it was not measured)."""
    names, ws, session = ws_env
    pub = publish.WebSocketPublisher(PublishConfig(target="websocket"), names, session=session)
    pub.publish({names[0]: "INSET"})
    ws.replies = [_result(1), _result(1)]
    pub.publish({names[0]: "OBS"})
    assert ws.replies == [], "everything that had arrived was read"
    assert len(ws.sent) == 2
    assert pub._ws is ws, "and an empty buffer is not a dead socket"


def test_websocket_drains_even_on_a_cycle_that_sends_nothing(ws_env):
    names, ws, session = ws_env
    pub = publish.WebSocketPublisher(PublishConfig(target="websocket"), names, session=session)
    pub.publish({names[0]: "INSET"})
    ws.replies = [_result(1)]
    pub.publish({names[0]: "INSET"})     # unchanged: nothing to send
    assert ws.replies == [] and len(ws.sent) == 1


def test_a_refused_write_is_logged_at_debug_with_x_planes_reason(ws_env, caplog):
    names, ws, session = ws_env
    pub = publish.WebSocketPublisher(PublishConfig(target="websocket"), names, session=session)
    pub.publish({names[0]: "INSET"})
    ws.replies = [_result(1, success=False, error_code="invalid_dataref",
                          error_message="dataref id 1000 is not writable")]
    with caplog.at_level(logging.DEBUG, logger="glasslinkxp.publish"):
        pub.publish({names[0]: "OBS"})
    refused = [r for r in caplog.records if "refused" in r.getMessage()]
    assert len(refused) == 1 and refused[0].levelno == logging.DEBUG
    assert "dataref id 1000 is not writable" in refused[0].getMessage()


def test_a_drain_is_bounded_so_a_flood_cannot_hold_the_loop(ws_env):
    names, ws, session = ws_env
    pub = publish.WebSocketPublisher(PublishConfig(target="websocket"), names, session=session)
    pub.publish({names[0]: "INSET"})
    ws.replies = [_result(1)] * (publish.WebSocketPublisher.DRAIN_MAX + 10)
    pub.publish({names[0]: "OBS"})
    assert len(ws.replies) == 10


def test_a_connection_that_fails_while_draining_is_dropped_and_the_labels_still_go(ws_env):
    names, ws, session = ws_env
    pub = publish.WebSocketPublisher(PublishConfig(target="websocket"), names, session=session)
    pub.publish({names[0]: "INSET"})
    ws.replies = [ConnectionResetError("peer went away")]
    pub.publish({names[0]: "OBS"})
    # Dropped, then reconnected at once for this cycle's send (the stub hands
    # back the same object), so OBS still went out as one message.
    assert ws.closed
    assert json.loads(ws.sent[-1])["params"]["datarefs"][0]["id"] == 1000
    assert len(ws.sent) == 2


def test_the_library_timeout_counts_as_nothing_waiting(ws_env):
    names, ws, session = ws_env

    class WebSocketTimeoutException(Exception):
        pass

    pub = publish.WebSocketPublisher(PublishConfig(target="websocket"), names, session=session)
    pub.publish({names[0]: "INSET"})
    ws.replies = [WebSocketTimeoutException("timed out")]
    pub.publish({names[0]: "OBS"})
    assert not ws.closed and pub._ws is ws


def test_the_missing_dataref_warning_points_at_an_outdated_plugin_too(caplog):
    session = FakeSession(ids={NAMES[0]: 100})
    with caplog.at_level(logging.WARNING):
        WebApiPublisher(PublishConfig(target="webapi"), NAMES, session=session)
    assert "up to date" in caplog.text and "Reinstall it from this version" in caplog.text
