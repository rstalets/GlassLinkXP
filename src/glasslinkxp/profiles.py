"""Profiles: the pages every aircraft shares, and what differs per aircraft.

Page lookup (``screens.py``) replaces a shaky cell with the label its page
says belongs there. That is only right for the aircraft the page was written
in. The SR22's MFD has ENGINE on softkey 1; the Phenom 300's has SYSTEM in the
same place, on a page whose other keys read the same -- so a page written for
the SR22 identifies the Phenom's page confidently and then "corrects" SYSTEM
to ENGINE. A page is a fact about one aircraft, not about the G1000.

So pages live in **profiles**: TOML files in one folder (``app.profiles_dir``,
``profiles/`` beside config.toml by default), one per aircraft::

    [aircraft]
    name = "Embraer Phenom 300"      # for logs and the GUI
    icao = ["E55P"]                  # exact, case-insensitive, any of
    acf  = ["Phenom"]                # substring of the .acf file name, any of
    enabled = true                   # optional

    [[screen]]                       # a softkey page: see screens.py
    name = "mfd-main"
    display = "mfd"
    match  = { 2 = "MAP", 3 = "DCLTR" }
    labels = { 1 = "SYSTEM" }

    [radios.pfd]                     # optional: exactly config.toml's [radios]
    com = { x = 0.80, y = 0.02, w = 0.10, h = 0.07 }

    [windows]                        # optional: what its pop-outs are titled
    pfd = "phenom-pfd"

and :data:`DEFAULT_PROFILE`, ``default.toml``, which holds the pages that are
the same in every aircraft: ``[[screen]]`` blocks and nothing else.

The rules, each of which has a test:

* Pages are searched in order: the loaded aircraft's profile first, and the
  default profile only when no page there matched the strip
  (``ScreenLibrary.identify``). No profile matching -- an aircraft nobody
  wrote one for, X-Plane not running, the identity unreadable -- leaves the
  default profile alone in the search.
* So a default page applies to *every* aircraft, wherever that aircraft's own
  pages do not match. Only what is the same everywhere belongs in it.
* Nothing is compared by page name between the two. A profile page that should
  win over a default one wins by matching the strip.
* ``default.toml`` is never a candidate for an aircraft. Missing, it is no
  default pages, said once; broken, it is reported like any other file.
* An ``acf`` match outranks an ``icao`` match. The ICAO code is set by the
  aircraft's author and is shared by every variant of a type; the file name
  is the one thing that tells two SR22s apart.
* Two profiles matching at the same rank is **ambiguous**, and ambiguity means
  the default pages and a warning -- the same rule ``ScreenLibrary.identify``
  applies to two pages that tie. Guessing between them would apply one
  aircraft's pages to another, which is the bug profiles exist to fix.
* A profile that does not parse is reported and skipped; the rest still load.
* ``[radios]`` -- where the NAV and COM frequency boxes are (``radios.py``) --
  has no search order, because a box is never "not matched": config.toml's
  ``[radios]`` is the default, and a matching profile that has a ``[radios]``
  of its own **replaces** it entirely, even an empty one (which says "this
  aircraft has no boxes to watch"). A matching profile without one, no match,
  or a tie: the default.
  The boxes are in different places in different aircraft -- the SR22 has
  COM on the PFD and NAV on the MFD, a C172 has both on each -- so they are
  only right for the aircraft they were measured in.
* ``[windows]`` -- what this aircraft's pop-out windows are titled -- is taken
  one display at a time: a display the matching profile names is found by that
  title, and every other by config.toml's ``window_title``. An aircraft whose
  PFD alone is named differently says only that. The title means what
  ``window_title`` means: part of the window's title, ignoring case.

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
from .screens import Screen, ScreenError, ScreenLibrary, Tier, parse_screens

LOG = logging.getLogger(__name__)

#: The file in the profile folder holding the pages every aircraft falls back
#: to. Not an aircraft profile: it has no ``[aircraft]`` and never matches one.
DEFAULT_PROFILE = "default.toml"

#: What each tier of the search is called in the ``-v`` page-lookup line.
DEFAULT_TIER = "default profile"
PROFILE_TIER = "profile '%s'"

#: The top-level tables a profile may have. Anything else is warned about.
SECTIONS = frozenset({"aircraft", "screen", "radios", "windows"})

#: The keys ``[aircraft]`` may have. Anything else is warned about.
AIRCRAFT_KEYS = frozenset({"name", "icao", "acf", "enabled"})
#: Keys that did something once and are in files people have. Read past without
#: a word whatever they hold: the default pages are always searched now, and
#: there is nothing for the user to fix.
RETIRED_AIRCRAFT_KEYS = frozenset({"include_default_screens"})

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
    screens: tuple[Screen, ...] = ()
    #: The radio boxes from the profile's ``[radios]``; None when it has no
    #: such section, which is different from an empty one -- None means "use
    #: the default", empty means "none in this aircraft".
    radios: tuple[RadioRegion, ...] | None = None
    #: display key -> window title, from the profile's ``[windows]``. Only the
    #: displays it names; the rest use config.toml's.
    windows: Mapping[str, str] = field(default_factory=dict)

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


def _windows(value: Any, where: str, displays: Iterable[str] | None) -> dict[str, str]:
    """A ``[windows]`` table. Raises ProfileError.

    A display the config does not have is refused, as in ``[radios]``: its
    title would never be looked for, and nothing would say so. So is an empty
    title, which no window matches -- leaving the display out is how to say
    "the usual one".
    """
    if not isinstance(value, Mapping):
        raise ProfileError(f"{where}: [windows] must be a table of displays, got {value!r}")
    known = None if displays is None else list(displays)
    titles: dict[str, str] = {}
    for display, title in value.items():
        if known is not None and display not in known:
            raise ProfileError(
                f"{where}: windows.{display}: there is no display {display!r} in the config "
                f"(displays: {', '.join(known) or 'none'})"
            )
        if not isinstance(title, str) or not title.strip():
            raise ProfileError(
                f"{where}: windows.{display} must be part of a window's title, got {title!r}"
            )
        titles[display] = title.strip()
    return titles


def _pages(raw: Mapping[str, Any], where: str) -> tuple[Screen, ...]:
    """A file's ``[[screen]]`` blocks, no two with the same name."""
    try:
        screens = parse_screens(raw, where)
    except ScreenError as exc:
        raise ProfileError(f"{where}: {exc}") from exc
    names = [screen.name for screen in screens]
    duplicated = sorted({n for n in names if names.count(n) > 1})
    if duplicated:
        raise ProfileError(f"{where} defines the page {duplicated[0]!r} more than once")
    return tuple(screens)


def _read(file: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(file.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ProfileError(f"{file.name}: {exc}") from exc


def parse_profile(
    raw: Mapping[str, Any], path: Path, displays: Iterable[str] | None = None
) -> Profile:
    """A parsed TOML document as a :class:`Profile`. Raises ProfileError.

    ``displays`` is the configured display keys, which ``[radios]`` and
    ``[windows]`` are checked against; None skips that one check.
    """
    where = path.name
    displays = None if displays is None else list(displays)
    unknown = sorted(set(raw) - SECTIONS)
    if unknown:
        LOG.warning(
            "profile %s: ignoring [%s] -- not a section this version reads",
            where, "], [".join(unknown),
        )

    aircraft = raw.get("aircraft")
    if not isinstance(aircraft, Mapping):
        raise ProfileError(f"{where} has no [aircraft] table saying which aircraft it is for")
    stray = sorted(set(aircraft) - AIRCRAFT_KEYS - RETIRED_AIRCRAFT_KEYS)
    if stray:
        LOG.warning("profile %s: ignoring unknown [aircraft] keys: %s", where, ", ".join(stray))

    icao = _strings(aircraft.get("icao", []), f"{where}: aircraft.icao")
    acf = _strings(aircraft.get("acf", []), f"{where}: aircraft.acf")
    if not icao and not acf:
        raise ProfileError(f"{where} names no icao and no acf, so it can never match an aircraft")

    screens = _pages(raw, where)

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
        screens=screens,
        radios=radios,
        windows=_windows(raw.get("windows", {}), where, displays),
    )


def load_profile(path: str | Path, displays: Iterable[str] | None = None) -> Profile:
    file = Path(path)
    return parse_profile(_read(file), file, displays)


@dataclass(frozen=True, eq=False)
class DefaultProfile:
    """The default pages, as read from :data:`DEFAULT_PROFILE`."""

    path: Path
    screens: tuple[Screen, ...] = ()
    #: False when there is no such file, which means no default pages.
    exists: bool = True
    #: Why the file that is there would not load; "" when it did.
    error: str = ""


def is_default_profile(path: str | Path) -> bool:
    """Whether a file is the default profile, going by its name."""
    return Path(path).name.casefold() == DEFAULT_PROFILE


def parse_default(raw: Mapping[str, Any], path: Path) -> DefaultProfile:
    """A parsed TOML document as the default profile. Raises ProfileError."""
    where = path.name
    ignored = sorted(set(raw) - {"screen"})
    if ignored:
        LOG.warning(
            "profile %s: ignoring [%s] -- the default profile holds [[screen]] pages only "
            "(radio boxes and window titles for every aircraft go in config.toml)",
            where, "], [".join(ignored),
        )
    return DefaultProfile(path=path, screens=_pages(raw, where))


def load_default(directory: str | Path) -> DefaultProfile:
    """``default.toml`` out of a profile folder. Never raises.

    Missing and broken are both answers -- ``exists`` and ``error`` -- because
    neither is a reason for the aircraft profiles beside it not to apply.
    """
    path = Path(directory) / DEFAULT_PROFILE
    if not path.is_file():
        return DefaultProfile(path=path, exists=False)
    try:
        return parse_default(_read(path), path)
    except ProfileError as exc:
        return DefaultProfile(path=path, error=str(exc))


def default_problem(default: DefaultProfile) -> str:
    """Why there are no default pages, as a line for the log; "" if all is well."""
    if not default.exists:
        return (f"no default pages: {default.path} does not exist, so only an aircraft "
                "profile's own pages are used")
    if default.error:
        return f"the default pages do not load: {default.error}"
    return ""


@dataclass
class ProfileSet:
    """Every profile in a folder, and every file that would not load."""

    directory: Path
    #: The aircraft profiles. The default one is in ``default``, never here.
    profiles: list[Profile] = field(default_factory=list)
    #: (file, reason) for each file skipped.
    errors: list[tuple[Path, str]] = field(default_factory=list)
    #: The default pages; a broken file is reported here, not in ``errors``.
    default: DefaultProfile | None = None

    def __post_init__(self) -> None:
        if self.default is None:
            self.default = DefaultProfile(self.directory / DEFAULT_PROFILE, exists=False)


def load_profiles(directory: str | Path, displays: Iterable[str] | None = None) -> ProfileSet:
    """Every ``*.toml`` in ``directory``, in name order, and the default pages.

    A missing folder is not an error -- it is an install with no profiles and
    no default pages. A file that
    does not load is recorded in ``errors`` and the others still load: one
    typo in one aircraft's file must not take every other aircraft's pages,
    or the daemon, down with it.
    """
    folder = Path(directory)
    result = ProfileSet(directory=folder, default=load_default(folder))
    if not folder.is_dir():
        return result
    for path in sorted(folder.glob("*.toml"), key=lambda p: p.name.casefold()):
        if is_default_profile(path):
            continue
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


def library_for(selection: Selection, default: DefaultProfile) -> ScreenLibrary:
    """The pages to look up in, in order, given what was selected.

    The selected profile's pages are one tier and the default's the next; with
    no profile selected, or a tie, the default's are the only one.
    """
    tiers = [Tier(DEFAULT_TIER, default.screens)]
    source = str(default.path)
    profile = selection.profile
    if profile is not None:
        tiers.insert(0, Tier(PROFILE_TIER % profile.key, profile.screens))
        source = f"{profile.path} or {source}"
    return ScreenLibrary.from_tiers(tiers, source=source)


def default_library(directory: str | Path) -> ScreenLibrary:
    """The default pages alone: what applies while no aircraft is known."""
    default = load_default(directory)
    problem = default_problem(default)
    if problem:
        LOG.warning("%s", problem)
    return library_for(Selection(None), default)


def radios_for(
    selection: Selection, default: Iterable[RadioRegion]
) -> tuple[RadioRegion, ...]:
    """The radio boxes to watch, given what was selected.

    A selected profile's ``[radios]`` replaces the default whole. Unlike its
    pages there is nothing to fall through to: a box is in one place in one
    aircraft, and a default rectangle kept alongside would measure whatever
    the aircraft draws there instead. A profile with no
    ``[radios]``, no profile, or a tie: the default.
    """
    profile = selection.profile
    if profile is None or profile.radios is None:
        return tuple(default)
    return profile.radios


def windows_for(selection: Selection, default: Mapping[str, str]) -> dict[str, str]:
    """The window title each display is found by, given what was selected.

    ``default`` is every display's title from config.toml. A selected profile
    replaces the ones it names; with none selected, or a tie, the default's.
    """
    profile = selection.profile
    return {**default, **(profile.windows if profile is not None else {})}
