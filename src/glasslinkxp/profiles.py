"""Per-aircraft profiles: settings that depend on which aircraft is loaded.

Page lookup (``screens.py``) replaces a shaky cell with the label its page
says belongs there. That is only right for the aircraft the page was written
in. The SR22's MFD has ENGINE on softkey 1; the Phenom 300's has SYSTEM in the
same place, on a page whose other keys read the same -- so a page written for
the SR22 identifies the Phenom's page confidently and then "corrects" SYSTEM
to ENGINE. A page is a fact about one aircraft, not about the G1000.

So pages can live in a **profile**: one TOML file per aircraft, in a folder
(``app.profiles_dir``, ``profiles/`` beside config.toml by default)::

    [aircraft]
    name = "Embraer Phenom 300"      # for logs and the GUI
    icao = ["E55P"]                  # exact, case-insensitive, any of
    acf  = ["Phenom"]                # substring of the .acf file name, any of
    include_default_screens = false  # optional
    enabled = true                   # optional

    [[screen]]                       # exactly the screens.toml format
    name = "mfd-main"
    display = "mfd"
    match  = { 2 = "MAP", 3 = "DCLTR" }
    labels = { 1 = "SYSTEM" }

    [radios.pfd]                     # optional: exactly config.toml's [radios]
    com = { x = 0.80, y = 0.02, w = 0.10, h = 0.07 }

The rules, each of which has a test:

* ``ocr.screens_file`` is the **default** profile. No profile matching -- no
  profiles at all, an aircraft nobody wrote one for, X-Plane not running, the
  identity unreadable -- means the default pages, exactly as before profiles
  existed.
* A matching profile's pages **replace** the default pages. With
  ``include_default_screens = true`` the default pages are kept as well, and
  a profile page of the same name wins.
* An ``acf`` match outranks an ``icao`` match. The ICAO code is set by the
  aircraft's author and is shared by every variant of a type; the file name
  is the one thing that tells two SR22s apart.
* Two profiles matching at the same rank is **ambiguous**, and ambiguity means
  the default pages and a warning -- the same rule ``ScreenLibrary.identify``
  applies to two pages that tie. Guessing between them would apply one
  aircraft's pages to another, which is the bug profiles exist to fix.
* A profile that does not parse is reported and skipped; the rest still load.
* ``[radios]`` -- where the NAV and COM frequency boxes are (``radios.py``) --
  follows the pages' rule: config.toml's ``[radios]`` is the default, and a
  matching profile that has a ``[radios]`` of its own **replaces** it
  entirely, even an empty one (which says "this aircraft has no boxes to
  watch"). A matching profile without one, no match, or a tie: the default.
  The boxes are in different places in different aircraft -- the SR22 has
  COM on the PFD and NAV on the MFD, a C172 has both on each -- so they are
  only right for the aircraft they were measured in, exactly like a page.

The file is a container for whatever is aircraft-specific, and pages are only
the first thing in it. Top-level sections this version does not read are
warned about by name rather than dropped silently, so a section written for a
newer version -- or misspelt -- says so. Adding one means adding it to
:data:`SECTIONS` and a field to :class:`Profile`.

Nothing here talks to X-Plane. Reading which aircraft is loaded, and swapping
the pages when it changes, is ``aircraft.py``.
"""

from __future__ import annotations

import logging
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

from .config import ConfigError, RadioRegion, parse_radios
from .screens import Screen, ScreenError, parse_screens

LOG = logging.getLogger(__name__)

#: The top-level tables a profile may have. Anything else is warned about.
SECTIONS = frozenset({"aircraft", "screen", "radios"})

#: The keys ``[aircraft]`` may have. Anything else is warned about.
AIRCRAFT_KEYS = frozenset({"name", "icao", "acf", "include_default_screens", "enabled"})

#: How strongly a profile matches an aircraft. Higher wins.
NO_MATCH = 0
ICAO_MATCH = 1
ACF_MATCH = 2


class ProfileError(Exception):
    """A profile file that cannot be used, with the reason a user can act on."""


@dataclass(frozen=True)
class AircraftIdentity:
    """Which aircraft X-Plane has loaded, as far as it could be read.

    ``icao`` is ``sim/aircraft/view/acf_ICAO``, set by the aircraft's author.
    ``acf`` is the user aircraft's .acf file name, which only the plugin can
    read (``glasslinkxp/aircraft/acf``); it is empty when the installed plugin
    predates that dataref.
    """

    icao: str = ""
    acf: str = ""

    @property
    def known(self) -> bool:
        return bool(self.icao or self.acf)


@dataclass(frozen=True, eq=False)
class Profile:
    """One aircraft's settings, read from one file."""

    #: The file name without ``.toml``: what logs and the CLI call it.
    key: str
    path: Path
    name: str = ""
    icao: tuple[str, ...] = ()
    acf: tuple[str, ...] = ()
    enabled: bool = True
    include_default_screens: bool = False
    screens: tuple[Screen, ...] = ()
    #: The radio boxes from the profile's ``[radios]``; None when it has no
    #: such section, which is different from an empty one -- None means "use
    #: the default", empty means "none in this aircraft".
    radios: tuple[RadioRegion, ...] | None = None

    def rank(self, identity: AircraftIdentity) -> int:
        """How well this profile matches ``identity``: one of the ``*_MATCH``."""
        if not self.enabled:
            return NO_MATCH
        acf = identity.acf.casefold()
        if acf and any(part.casefold() in acf for part in self.acf):
            return ACF_MATCH
        icao = identity.icao.strip().casefold()
        if icao and any(code.casefold() == icao for code in self.icao):
            return ICAO_MATCH
        return NO_MATCH


def _strings(value: Any, where: str) -> tuple[str, ...]:
    """A string or a list of strings, none of them empty.

    Empty is refused rather than skipped: an empty ``acf`` substring is
    contained in every file name, so it would match every aircraft there is.
    """
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        raise ProfileError(f"{where} must be a list of strings, got {value!r}")
    out = []
    for item in value:
        if not isinstance(item, str):
            raise ProfileError(f"{where} must be a list of strings, got {item!r}")
        text = item.strip()
        if not text:
            raise ProfileError(f"{where} has an empty entry, which would match every aircraft")
        out.append(text)
    return tuple(out)


def _bool(value: Any, where: str) -> bool:
    if not isinstance(value, bool):
        raise ProfileError(f"{where} must be true or false, got {value!r}")
    return value


def parse_profile(
    raw: Mapping[str, Any], path: Path, displays: Iterable[str] | None = None
) -> Profile:
    """A parsed TOML document as a :class:`Profile`. Raises ProfileError.

    ``displays`` is the configured display keys, which ``[radios]`` is
    checked against; None skips that one check.
    """
    where = path.name
    unknown = sorted(set(raw) - SECTIONS)
    if unknown:
        LOG.warning(
            "profile %s: ignoring [%s] -- not a section this version reads",
            where, "], [".join(unknown),
        )

    aircraft = raw.get("aircraft")
    if not isinstance(aircraft, Mapping):
        raise ProfileError(f"{where} has no [aircraft] table saying which aircraft it is for")
    stray = sorted(set(aircraft) - AIRCRAFT_KEYS)
    if stray:
        LOG.warning("profile %s: ignoring unknown [aircraft] keys: %s", where, ", ".join(stray))

    icao = _strings(aircraft.get("icao", []), f"{where}: aircraft.icao")
    acf = _strings(aircraft.get("acf", []), f"{where}: aircraft.acf")
    if not icao and not acf:
        raise ProfileError(f"{where} names no icao and no acf, so it can never match an aircraft")

    try:
        screens = parse_screens(raw, where)
    except ScreenError as exc:
        raise ProfileError(f"{where}: {exc}") from exc
    names = [screen.name for screen in screens]
    duplicated = sorted({n for n in names if names.count(n) > 1})
    if duplicated:
        raise ProfileError(f"{where} defines the page {duplicated[0]!r} more than once")

    radios: tuple[RadioRegion, ...] | None = None
    if "radios" in raw:
        try:
            radios = parse_radios(raw["radios"], displays)
        except ConfigError as exc:
            raise ProfileError(f"{where}: {exc}") from exc

    return Profile(
        key=path.stem,
        path=path,
        name=str(aircraft.get("name", "") or path.stem).strip(),
        icao=icao,
        acf=acf,
        enabled=_bool(aircraft.get("enabled", True), f"{where}: aircraft.enabled"),
        include_default_screens=_bool(
            aircraft.get("include_default_screens", False),
            f"{where}: aircraft.include_default_screens",
        ),
        screens=tuple(screens),
        radios=radios,
    )


def load_profile(path: str | Path, displays: Iterable[str] | None = None) -> Profile:
    file = Path(path)
    try:
        raw = tomllib.loads(file.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ProfileError(f"{file.name}: {exc}") from exc
    return parse_profile(raw, file, displays)


@dataclass
class ProfileSet:
    """Every profile in a folder, and every file that would not load."""

    directory: Path
    profiles: list[Profile] = field(default_factory=list)
    #: (file, reason) for each file skipped.
    errors: list[tuple[Path, str]] = field(default_factory=list)


def load_profiles(directory: str | Path, displays: Iterable[str] | None = None) -> ProfileSet:
    """Every ``*.toml`` in ``directory``, in name order.

    A missing folder is not an error -- it is an install with no profiles,
    which behaves exactly as one from before profiles existed. A file that
    does not load is recorded in ``errors`` and the others still load: one
    typo in one aircraft's file must not take every other aircraft's pages,
    or the daemon, down with it.
    """
    folder = Path(directory)
    result = ProfileSet(directory=folder)
    if not folder.is_dir():
        return result
    for path in sorted(folder.glob("*.toml"), key=lambda p: p.name.casefold()):
        try:
            result.profiles.append(load_profile(path, displays))
        except ProfileError as exc:
            result.errors.append((path, str(exc)))
    return result


@dataclass(frozen=True, eq=False)
class Selection:
    """Which profile an identity selects, and why."""

    identity: AircraftIdentity | None
    profile: Profile | None = None
    #: The profiles that matched equally well, when more than one did.
    tied: tuple[Profile, ...] = ()

    @property
    def outcome(self) -> str:
        """``profile``, ``ambiguous``, ``default`` (nothing matched) or ``unknown``."""
        if self.profile is not None:
            return "profile"
        if self.tied:
            return "ambiguous"
        if self.identity is None or not self.identity.known:
            return "unknown"
        return "default"


def select(profiles: Iterable[Profile], identity: AircraftIdentity | None) -> Selection:
    """The profile for ``identity``, or None with the reason in ``outcome``."""
    if identity is None or not identity.known:
        return Selection(identity)
    ranked = [(profile.rank(identity), profile) for profile in profiles]
    best = max((rank for rank, _ in ranked), default=NO_MATCH)
    if best == NO_MATCH:
        return Selection(identity)
    top = tuple(profile for rank, profile in ranked if rank == best)
    if len(top) > 1:
        return Selection(identity, tied=top)
    return Selection(identity, profile=top[0])


def screens_for(selection: Selection, default: Iterable[Screen]) -> list[Screen]:
    """The pages to look up in, given what was selected."""
    profile = selection.profile
    if profile is None:
        return list(default)
    own = list(profile.screens)
    if not profile.include_default_screens:
        return own
    names = {screen.name for screen in own}
    return own + [screen for screen in default if screen.name not in names]


def radios_for(
    selection: Selection, default: Iterable[RadioRegion]
) -> tuple[RadioRegion, ...]:
    """The radio boxes to watch, given what was selected.

    A selected profile's ``[radios]`` replaces the default whole -- the same
    rule as its pages, and with no ``include_default`` option, because a box
    is in one place in one aircraft and a default rectangle kept alongside
    would measure whatever the aircraft draws there instead. A profile with no
    ``[radios]``, no profile, or a tie: the default.
    """
    profile = selection.profile
    if profile is None or profile.radios is None:
        return tuple(default)
    return profile.radios
