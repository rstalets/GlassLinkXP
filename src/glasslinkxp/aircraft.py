"""Which aircraft is loaded, and switching profiles when it changes.

Two parts, kept apart so each is tested without the other:

:class:`IdentityReader`
    Reads two datarefs over X-Plane's Web API (REST): the standard
    ``sim/aircraft/view/acf_ICAO`` -- the type code the aircraft's author set,
    "SR22", "E55P" -- and ``glasslinkxp/aircraft/acf``, the user aircraft's
    .acf file name, which the plugin publishes because no standard dataref
    carries it. The second is optional: an older plugin does not have it, and
    then matching is by ICAO code alone, said once, not raised.

:class:`ProfileTracker`
    Polls the reader every :data:`IDENTITY_INTERVAL` while X-Plane is up, and
    on a change -- of the aircraft, or of the files in the profile folder --
    re-reads that folder, picks a profile (``profiles.select``), and hands
    every display pipeline the pages to search: that profile's, then the
    default ones (``profiles.library_for``). Each pipeline drops its
    change-gating cache as it takes them, because the cache holds results
    *after* page lookup and the old aircraft's corrections must not be served
    to the new one. The radio boxes the profile selects
    (``profiles.radios_for``) go to every pipeline at the same moment, so
    pages and boxes always belong to the same aircraft. So do the titles its
    pop-out windows are found by (``profiles.windows_for``), which go to
    whatever ``on_windows`` is: in the daemon, the capture monitor.

Both run on the capture loop, so both are built to be cheap and to give up
fast: a short timeout, nothing at all while the monitor says X-Plane is not
there, and a poll that failed backs off rather than stalling the loop every
few seconds against a sim that is not answering. The backoff is dropped when
the monitor reports X-Plane appearing or a pop-out being captured
(:meth:`ProfileTracker.wake`): X-Plane's window is up long before its web
server answers, and without that a profile could be read a minute late, with
the pop-outs meanwhile read on the default pages.

The lines logged on a change are the module-level format constants below.
They are a contract: ``gui/logparse.parse_profile_line`` reads them, and its
test produces its input by running this module, not by pasting a line.

The endpoints, as documented for X-Plane 12.1.1 and up (dataref operations
are the same in v1, v2 and v3)::

    GET /api/{v}/datarefs?filter[name]=<name>  -> {"data": [{"id", "name", "value_type"}]}
                                                  404 if no dataref has that name
    GET /api/{v}/datarefs/{id}/value           -> {"data": "<base64>"} for a byte array
                                                  404 if the id is not this session's
"""

from __future__ import annotations

import base64
import logging
import time
from pathlib import Path
from typing import Callable, Iterable, Mapping

from .config import PublishConfig, RadioRegion
from .profiles import (
    AircraftIdentity,
    DefaultProfile,
    ProfileSet,
    Selection,
    default_problem,
    library_for,
    load_profiles,
    radios_for,
    select,
    windows_for,
)
from .radios import describe_regions
from .publish import negotiate_api_version

LOG = logging.getLogger(__name__)

#: The standard dataref holding the aircraft's ICAO type designator, byte[40].
ICAO_DATAREF = "sim/aircraft/view/acf_ICAO"
#: The plugin's dataref holding the user aircraft's .acf file name.
ACF_DATAREF = "glasslinkxp/aircraft/acf"

#: How often the identity is read while X-Plane is up. Two small GETs to a
#: server on the same machine; often enough that a new aircraft's pages are in
#: place within a few seconds of it loading, which is less time than loading
#: one takes. Judgement, not measurement.
IDENTITY_INTERVAL = 5.0
#: After a failed read, the wait doubles from IDENTITY_INTERVAL up to this.
IDENTITY_RETRY_MAX = 60.0
#: The longest one identity request may hold the capture loop, whatever
#: ``publish.timeout`` says. A sim on the same machine answers in milliseconds
#: or not at all.
READ_TIMEOUT = 0.5
#: How long a dataref that 404'd is believed missing before it is asked for
#: again. A read made while a plugin is still loading must not decide for the
#: whole session.
MISSING_RECHECK = 60.0

# -- the lines a change logs -------------------------------------------------
#
# %-style, because they go straight to the logger. The GUI reads them back
# (gui/logparse.py), so a change here is a change there, and
# tests/test_gui_logparse.py is what says so. The two %s after "aircraft" are
# the ICAO code and the .acf file name, each "-" when it could not be read.

#: A profile was selected. The last %s is the profile's key (its file name).
AIRCRAFT_PROFILE = "aircraft %s (%s): profile '%s'"
#: The aircraft is known and no profile names it.
AIRCRAFT_DEFAULT = "aircraft %s (%s): no profile matches, using the default pages"
#: More than one profile matches equally well. The last %s lists them.
AIRCRAFT_AMBIGUOUS = (
    "aircraft %s (%s): profiles %s match equally well, using the default pages"
)
#: No identity: X-Plane has gone, or reported nothing.
AIRCRAFT_UNKNOWN = "aircraft unknown, using the default pages"

#: What "could not be read" is written as in the lines above.
UNREAD = "-"


def selection_message(selection: Selection) -> tuple[int, str]:
    """The log level and the line that reports ``selection``."""
    outcome = selection.outcome
    if outcome == "unknown":
        return logging.INFO, AIRCRAFT_UNKNOWN
    identity = selection.identity
    assert identity is not None
    who = (identity.icao or UNREAD, identity.acf or UNREAD)
    if outcome == "profile":
        return logging.INFO, AIRCRAFT_PROFILE % (*who, selection.profile.key)
    if outcome == "ambiguous":
        tied = ", ".join(f"'{p.key}'" for p in selection.tied)
        return logging.WARNING, AIRCRAFT_AMBIGUOUS % (*who, tied)
    return logging.INFO, AIRCRAFT_DEFAULT % who


def describe_windows(titles: Mapping[str, str]) -> str:
    """``pfd 'pilot-1000', mfd 'center-1000'``."""
    return ", ".join(f"{key} {title!r}" for key, title in titles.items()) or "none"


def _decode(value: object) -> str:
    """A byte-array dataref's value as text: base64, NUL-padded UTF-8."""
    if not isinstance(value, str):
        raise _Unavailable(f"expected a base64 string, got {value!r}")
    try:
        raw = base64.b64decode(value)
    except ValueError as exc:
        raise _Unavailable(f"not base64: {exc}") from exc
    return raw.split(b"\x00", 1)[0].decode("utf-8", errors="replace").strip()


class _Unavailable(Exception):
    """This read did not work; the next one may."""


class IdentityReader:
    """Read the loaded aircraft's ICAO code and .acf file name from X-Plane.

    Takes the same :class:`PublishConfig` as the publisher and negotiates the
    API version with the same function, so it talks to the same server the
    same way -- the pattern ``command.CommandClient`` set. Its session is its
    own, as the command client's is: a requests session is cheap, and sharing
    the publisher's would couple the two to each other's private state.
    """

    def __init__(
        self, config: PublishConfig, session=None, clock: Callable[[], float] = time.monotonic
    ) -> None:
        if session is None:
            import requests  # imported here so tests can inject a stub

            session = requests.Session()
        self._session = session
        self.config = config
        self._clock = clock
        self._api_version: str | None = None
        self._ids: dict[str, int] = {}
        #: name -> when it was found missing.
        self._missing: dict[str, float] = {}
        self._warned_no_acf = False

    @property
    def _timeout(self) -> float:
        return min(self.config.timeout, READ_TIMEOUT)

    @property
    def _root(self) -> str:
        version = self._api_version or self.config.api_version
        return f"{self.config.base_url.rstrip('/')}/api/{version}"

    def reset(self) -> None:
        """Forget the X-Plane session that has ended: ids, version, what was missing."""
        self._api_version = None
        self._ids.clear()
        self._missing.clear()
        self._warned_no_acf = False

    def read(self) -> AircraftIdentity | None:
        """The identity, or None when X-Plane did not answer. Never raises."""
        try:
            if self._api_version is None:
                self._api_version = negotiate_api_version(
                    self._session, self.config.base_url, self._timeout, self.config.api_version
                )
            if self._resolve(ICAO_DATAREF) is None:
                # X-Plane's own dataref is missing too, so the sim is serving
                # none yet: at its main menu, and while a flight loads, the
                # Web API answers with no datarefs at all (measured: count 0).
                # That says nothing about the aircraft -- or about the plugin,
                # so the acf dataref is not asked for and not judged missing.
                # Not remembered as missing either: the next read asks again.
                self._missing.pop(ICAO_DATAREF, None)
                raise _Unavailable("X-Plane is serving no datarefs yet (main menu or loading)")
            icao = self._value(ICAO_DATAREF)
            acf = self._value(ACF_DATAREF)
        except _Unavailable as exc:
            LOG.debug("could not read the aircraft identity: %s", exc)
            return None
        return AircraftIdentity(icao=icao or "", acf=acf or "")

    def _get(self, url: str, params: dict | None = None):
        try:
            return self._session.get(url, params=params, timeout=self._timeout)
        except Exception as exc:  # noqa: BLE001 - requests raises many types
            raise _Unavailable(f"{url}: {exc}") from exc

    def _resolve(self, name: str) -> int | None:
        """This session's id for ``name``; None if X-Plane has no such dataref."""
        if name in self._ids:
            return self._ids[name]
        missing_since = self._missing.get(name)
        if missing_since is not None and self._clock() - missing_since < MISSING_RECHECK:
            return None
        response = self._get(f"{self._root}/datarefs", params={"filter[name]": name})
        status = getattr(response, "status_code", 0)
        if status == 200:
            try:
                entries = list(response.json().get("data", []))
            except Exception as exc:  # noqa: BLE001
                raise _Unavailable(f"malformed dataref listing: {exc}") from exc
            # Checked by name rather than indexed: an X-Plane that ignored the
            # filter would hand back the whole list.
            for entry in entries:
                if entry.get("name") == name and entry.get("id") is not None:
                    self._ids[name] = int(entry["id"])
                    self._missing.pop(name, None)
                    return self._ids[name]
        elif status != 404:
            raise _Unavailable(f"HTTP {status} looking up {name}")
        self._missing[name] = self._clock()
        if name == ACF_DATAREF and not self._warned_no_acf:
            self._warned_no_acf = True
            LOG.warning(
                "X-Plane has no %s dataref, so the installed PI_GlassLinkXP.py predates "
                "it. Aircraft profiles will match by ICAO code only; reinstall the plugin "
                "from this version to match on the .acf file name too.",
                ACF_DATAREF,
            )
        elif name != ACF_DATAREF:
            LOG.debug("X-Plane has no %s dataref", name)
        return None

    def _value(self, name: str) -> str | None:
        dataref_id = self._resolve(name)
        if dataref_id is None:
            return None
        response = self._get(f"{self._root}/datarefs/{dataref_id}/value")
        status = getattr(response, "status_code", 0)
        if status == 404:
            # An id from a session of the sim that has ended -- and if one id
            # is from an old session, they all are.
            self._ids.clear()
            raise _Unavailable(f"{name} id {dataref_id} is stale")
        if status != 200:
            raise _Unavailable(f"HTTP {status} reading {name}")
        try:
            value = response.json().get("data")
        except Exception as exc:  # noqa: BLE001
            raise _Unavailable(f"malformed value for {name}: {exc}") from exc
        return _decode(value)

    def close(self) -> None:
        try:
            self._session.close()
        except Exception as exc:  # noqa: BLE001 - shutdown must not raise
            LOG.debug("ignoring session close error: %s", exc)


class ProfileTracker:
    """Keep every pipeline searching the loaded aircraft's pages first.

    ``pipelines`` are anything with ``use_screens(ScreenLibrary)`` and
    ``use_radios(regions)`` -- ``DisplayPipeline`` in the daemon. ``reader``
    is an :class:`IdentityReader` or anything with ``read()`` and
    ``reset()``; None means the identity is never read and the default pages
    stay, which is what an ``--image`` run wants.

    ``default_radios`` is config.toml's ``[radios]``, and ``displays`` the
    configured display keys a profile's ``[radios]`` and ``[windows]`` are
    checked against.

    ``default_windows`` is config.toml's window title for each display, and
    ``on_windows`` is handed the titles to use, every display's, each time a
    profile is applied -- whether or not they changed.

    :meth:`start` puts the pipelines on the default pages; they have the
    default radio boxes from the config already. Nothing is swapped after that
    until an identity has been read.
    """

    def __init__(
        self,
        pipelines: Iterable,
        profiles_dir: str | Path,
        reader=None,
        clock: Callable[[], float] = time.monotonic,
        interval: float = IDENTITY_INTERVAL,
        default_radios: Iterable[RadioRegion] = (),
        displays: Iterable[str] | None = None,
        default_windows: Mapping[str, str] | None = None,
        on_windows: Callable[[dict[str, str]], None] | None = None,
    ) -> None:
        self._default_windows = dict(default_windows or {})
        #: The titles last handed on, so that only a change is logged.
        self._windows = dict(self._default_windows)
        self._on_windows = on_windows
        self._pipelines = list(pipelines)
        self._default_radios = tuple(default_radios)
        self._displays = None if displays is None else tuple(displays)
        #: What the pipelines are watching now, so a change of aircraft that
        #: leaves the boxes where they were does not say so.
        self._radios: tuple[RadioRegion, ...] = self._default_radios
        self._profiles_dir = Path(profiles_dir)
        self._reader = reader
        self._clock = clock
        self._interval = interval
        self._wait = interval
        self._next = 0.0
        #: The identity the pipelines' pages were chosen for; None for none.
        self._identity: AircraftIdentity | None = None
        self._selection: Selection | None = None
        #: The default pages last read, kept while a newer file does not load.
        self._default: DefaultProfile | None = None
        self._reported: frozenset[tuple[str, str]] = frozenset()
        #: What the profile folder looked like when it was last read (see
        #: :meth:`_files`).
        self._files_seen: tuple | None = None

    @property
    def selection(self) -> Selection | None:
        """What was last applied; None until an identity has been read."""
        return self._selection

    def start(self) -> ProfileSet:
        """Read the profile folder, say what is in it, and apply the default pages."""
        found = load_profiles(self._profiles_dir, self._displays)
        enabled = [p for p in found.profiles if p.enabled]
        LOG.info(
            "%d aircraft profile(s) in %s%s", len(enabled), self._profiles_dir,
            f" ({len(found.profiles) - len(enabled)} disabled)"
            if len(enabled) < len(found.profiles) else "",
        )
        LOG.info("%d default page(s) from %s", len(found.default.screens), found.default.path)
        self._report(found)
        library = library_for(Selection(None), self._defaults(found))
        for pipeline in self._pipelines:
            pipeline.use_screens(library)
        return found

    def _report(self, found: ProfileSet) -> None:
        """Warn about each broken file once, not on every aircraft change."""
        errors = frozenset((str(path), reason) for path, reason in found.errors)
        for _path, reason in sorted(errors - self._reported):
            LOG.warning("skipping a profile that does not load: %s", reason)
        problem = default_problem(found.default)
        default = frozenset({(str(found.default.path), problem)} if problem else ())
        for _path, reason in default - self._reported:
            LOG.warning("%s", reason)
        self._reported = errors | default

    def _defaults(self, found: ProfileSet) -> DefaultProfile:
        """The default pages to use: the last good ones if the file is broken.

        A save that does not parse is usually half of an edit, and dropping the
        pages already in use would blank cells until it is finished. A file
        that has gone is a different answer -- there are no default pages.
        """
        if not found.default.error or self._default is None:
            self._default = found.default
        return self._default

    def _files(self) -> tuple:
        """A cheap fingerprint of everything :meth:`apply` reads from disk.

        The name, modification time and size of every ``*.toml`` in the
        profile folder, the default pages among them: one directory listing
        and a few ``stat`` calls, nothing parsed. Taken on every identity
        read, so a profile saved -- created, edited, renamed or deleted -- is
        picked up within one :data:`IDENTITY_INTERVAL` for the aircraft already
        loaded, rather than at the next aircraft change.
        """
        entries: list[tuple[str, int, int]] = []
        try:
            for path in self._profiles_dir.glob("*.toml"):
                try:
                    stat = path.stat()
                except OSError:
                    continue  # deleted between the listing and here
                entries.append((path.name, stat.st_mtime_ns, stat.st_size))
        except OSError:
            pass  # no folder, or not readable: load_profiles says so itself
        return tuple(sorted(entries))

    def wake(self) -> None:
        """Read the identity at the next poll, and forget any backoff.

        The monitor calls this when X-Plane appears and when a display moves
        to capturing -- the moments the aircraft starts to matter. Without
        it, reads that failed while X-Plane was still starting (its window is
        on the desktop well before its web server answers) would have backed
        off to a minute, and the pop-outs captured meanwhile would be read on
        the default pages until the next retry came round.
        """
        self._next = 0.0
        self._wait = self._interval

    def poll(self, xplane_up: bool = True) -> None:
        """Read the identity if it is due, and switch pages if it changed.

        Also switches -- to the same aircraft's possibly different pages --
        when the profile folder changed on disk since it was last read.
        """
        if self._reader is None or not xplane_up:
            return
        now = self._clock()
        if now < self._next:
            return
        identity = self._reader.read()
        if identity is None:
            # Keep the pages already in use: a read that failed says nothing
            # about the aircraft, and flipping to the default and back would
            # cost two cache resets for nothing.
            self._next = self._clock() + self._wait
            self._wait = min(self._wait * 2, IDENTITY_RETRY_MAX)
            return
        self._wait = self._interval
        self._next = self._clock() + self._interval
        if not identity.known:
            # A sim still loading reports empty strings. That is the same
            # answer as no sim at all, and not a change from it.
            identity = None
        if identity != self._identity or self._selection is None:
            self.apply(identity)
        elif self._files() != self._files_seen:
            LOG.info("aircraft profiles changed on disk; selecting again")
            self.apply(identity)

    def forget(self) -> None:
        """X-Plane has gone: forget its session, and go back to the default pages."""
        if self._reader is not None:
            self._reader.reset()
        self._next = 0.0
        self._wait = self._interval
        if self._selection is not None and self._selection.outcome != "unknown":
            self.apply(None)
        self._identity = None

    def apply(self, identity: AircraftIdentity | None) -> Selection:
        """Select a profile for ``identity`` and put every pipeline on its pages.

        The folder is re-read every time, which is a handful of small files.
        :meth:`poll` calls this when the aircraft changes and when those files
        change, so a saved profile takes effect within one identity read,
        without reloading the aircraft or restarting anything.
        """
        # Before reading, so a save that lands while this runs is a change
        # the next poll still sees.
        self._files_seen = self._files()
        found = load_profiles(self._profiles_dir, self._displays)
        self._report(found)
        selection = select(found.profiles, identity)
        library = library_for(selection, self._defaults(found))
        radios = radios_for(selection, self._default_radios)
        for pipeline in self._pipelines:
            pipeline.use_screens(library)
            pipeline.use_radios(radios)
        level, message = selection_message(selection)
        LOG.log(level, "%s", message)
        if radios != self._radios:
            origin = (
                f"profile '{selection.profile.key}'"
                if selection.profile is not None and selection.profile.radios is not None
                else "the default"
            )
            LOG.info("radio boxes from %s: %s", origin, describe_regions(radios))
            self._radios = radios
        self._identity = identity
        self._selection = selection
        windows = windows_for(selection, self._default_windows)
        if windows != self._windows:
            origin = (f"profile '{selection.profile.key}'"
                      if selection.profile is not None and selection.profile.windows
                      else "the default")
            LOG.info("window names from %s: %s", origin, describe_windows(windows))
            self._windows = windows
        if self._on_windows is not None:
            self._on_windows(dict(windows))
        return selection
