"""Aircraft profiles on behalf of the window: find them, list them, make a new
one, check one, and change one without losing what its author wrote in it.

No Tk in here, so all of it is tested without a display.

**Reading is the daemon's own code.** Listing a folder is
``profiles.load_profiles`` and checking a file is ``profiles.parse_profile``
-- in this process, because ``profiles.py`` imports nothing heavier than the
config and screens modules (no cv2, no Tesseract: the rule that the window
never runs the pipeline is about the pipeline, not about reading a TOML file).
So the Aircraft tab cannot accept a profile the daemon would refuse, or list
one it would skip, and the folder is resolved by the daemon's own
``config.profiles_directory``.

**Writing keeps the comments.** config.toml is rewritten whole by ``tomli-w``
on purpose -- the Settings form owns that file and says so in its header. A
profile is the opposite: a file somebody writes by hand, with notes in it
about which page is which, that the window only ever changes in two small
ways (``enabled``, and the ``[radios]`` table). Both go through ``tomlkit``,
which edits a parsed document in place and writes back everything it was not
asked to touch exactly as it was. ``tests/test_gui_profileio.py`` holds that
to the byte over the shipped, heavily commented example.
"""

from __future__ import annotations

import logging
import re
import tomllib
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..config import (
    ConfigError,
    RadioRegion,
    default_config,
    parse_radios,
    profiles_directory,
    radios_document,
)
from ..profiles import LOG as PROFILES_LOG
from ..profiles import Profile, ProfileError, ProfileSet, load_profiles, parse_profile

#: How many decimal places a rectangle is written with. Six is a millionth of
#: the window -- a thousandth of a pixel on any pop-out there is -- so the
#: rounding can never move a box by a pixel, and the file stays readable.
RECT_DECIMALS = 6


def folder(document: Mapping[str, Any], config_path: Path | None) -> Path:
    """Where the daemon would look for profiles, given this config document.

    ``app.profiles_dir`` resolved by the daemon's own function: relative to
    the config file's folder, or to the folder the package sits in when there
    is no file -- the same place ``prefs.project_root`` points at.
    """
    app = document.get("app") if isinstance(document.get("app"), Mapping) else {}
    raw = app.get("profiles_dir") or default_config().profiles_dir
    config = replace(
        default_config(), profiles_dir=str(raw),
        config_dir=config_path.parent if config_path is not None else None,
    )
    return profiles_directory(config)


def list_profiles(directory: Path, displays: Iterable[str] | None = None) -> ProfileSet:
    """Every profile in ``directory`` and every file that would not load --
    exactly what the daemon would make of the folder."""
    return load_profiles(directory, displays)


def path_for(directory: Path, key: str) -> Path:
    return Path(directory) / f"{key}.toml"


# ---------------------------------------------------------------------------
# checking
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Check:
    """What the daemon would make of one profile's text."""

    profile: Profile | None
    #: Why it would be skipped, or "".
    error: str = ""
    #: What it would warn about and then ignore (an unknown section, a
    #: misspelt key) -- worth showing, because ignored is not the same as read.
    warnings: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return self.profile is not None


class _Collect(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


def check_text(text: str, path: Path, displays: Iterable[str] | None = None) -> Check:
    """Parse ``text`` as the profile at ``path`` would be parsed by the daemon.

    The warnings ``parse_profile`` logs are caught and handed back rather than
    left in a log nobody reads: a section the daemon ignores is the thing
    somebody pressing Validate most needs to hear about.
    """
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        return Check(None, f"{Path(path).name}: {exc}")
    handler = _Collect()
    PROFILES_LOG.addHandler(handler)
    try:
        profile = parse_profile(raw, Path(path), displays)
    except ProfileError as exc:
        return Check(None, str(exc), tuple(handler.messages))
    finally:
        PROFILES_LOG.removeHandler(handler)
    return Check(profile, "", tuple(handler.messages))


# ---------------------------------------------------------------------------
# making one
# ---------------------------------------------------------------------------


def suggest_key(icao: str, acf: str, existing: Iterable[str] = ()) -> str:
    """A file name (without .toml) for a new profile, not already taken.

    From the .acf name when there is one -- it is what tells two variants of
    a type apart, and it is what the log will call the aircraft -- else the
    ICAO code. Lower case, words joined by dashes, because it is typed on a
    command line (``dump-radios --profile``) as often as it is read.
    """
    stem = Path(acf.strip()).stem if acf.strip() else icao.strip()
    base = re.sub(r"[^a-z0-9]+", "-", stem.casefold()).strip("-") or "aircraft"
    taken = {key.casefold() for key in existing}
    key, number = base, 2
    while key.casefold() in taken:
        key = f"{base}-{number}"
        number += 1
    return key


def _toml(value: Any) -> str:
    import tomlkit  # noqa: PLC0415 - only needed when writing

    return tomlkit.item(value).as_string()


def new_profile_text(icao: str, acf: str, name: str = "") -> str:
    """The text of a new profile for one aircraft, commented like the example.

    Raises ProfileError if it names neither an ICAO code nor an .acf name,
    because such a profile can never match anything -- the daemon refuses it
    for the same reason, and a file the window just made that the daemon then
    skips would be a poor start.
    """
    icao, acf, name = icao.strip(), acf.strip(), name.strip()
    if not icao and not acf:
        raise ProfileError("give an ICAO code, an .acf file name, or both")
    title = name or acf or icao
    lines = [
        f"# Aircraft profile for {title}, made by the GlassLinkXP window.",
        "#",
        "# The daemon reads this folder when the loaded aircraft changes, and when it",
        "# starts: save, then reload the aircraft in X-Plane (or restart GlassLinkXP).",
        "",
        "[aircraft]",
        f"name = {_toml(title)}",
        "# The type code X-Plane reports (sim/aircraft/view/acf_ICAO): exact, any of",
        "# the list, ignoring case. Every variant of a type shares it.",
        f"icao = {_toml([icao] if icao else [])}",
        "# Part of the .acf file name, ignoring case. An acf match beats an icao",
        "# match, so this is what tells two variants of one type apart.",
        f"acf = {_toml([acf] if acf else [])}",
        "# false: only the pages below are used for this aircraft, so nothing is",
        "# \"corrected\" to a page from another aircraft. true adds the default pages",
        "# (ocr.screens_file) as well, this file's own winning a name clash.",
        "include_default_screens = false",
        "",
        "# This aircraft's softkey pages, in the screens.toml format. The Aircraft",
        "# tab's \"Record a page\" reads one off the display and adds it here (or run",
        "# `glasslinkxp screen-template --display mfd --name mfd-main`).",
        "",
        "# Where this aircraft draws its NAV and COM boxes goes in a [radios] table,",
        "# which the NAV/COM tab writes. Without one, config.toml's [radios] applies;",
        "# with an empty one, this aircraft has no boxes to watch.",
        "",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# changing one, keeping everything else
# ---------------------------------------------------------------------------


def _parse(text: str):
    import tomlkit  # noqa: PLC0415
    from tomlkit.exceptions import TOMLKitError  # noqa: PLC0415

    try:
        return tomlkit.parse(text)
    except TOMLKitError as exc:
        raise ProfileError(f"the file is not valid TOML: {exc}") from exc


def set_enabled(text: str, enabled: bool) -> str:
    """``text`` with ``[aircraft] enabled`` set, and nothing else changed."""
    import tomlkit  # noqa: PLC0415

    document = _parse(text)
    aircraft = document.get("aircraft")
    if not isinstance(aircraft, dict):
        raise ProfileError("there is no [aircraft] table to switch on or off")
    aircraft["enabled"] = enabled
    return tomlkit.dumps(document)


def radios_of(text: str) -> tuple[RadioRegion, ...] | None:
    """The boxes a profile's text gives, or None when it has no ``[radios]``.

    None and empty are different answers, as they are to the daemon: None
    means config.toml's boxes apply to this aircraft, empty means it has none.
    Not checked against the configured displays -- the editor shows what the
    file says, and the daemon's own check runs when the file is validated.
    """
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ProfileError(f"the file is not valid TOML: {exc}") from exc
    if "radios" not in raw:
        return None
    try:
        return parse_radios(raw["radios"], None)
    except ConfigError as exc:
        raise ProfileError(str(exc)) from exc


def _rect(rect: Mapping[str, float]):
    import tomlkit  # noqa: PLC0415

    table = tomlkit.inline_table()
    for key, value in rect.items():
        table[key] = round(float(value), RECT_DECIMALS)
    return table


def set_radios(text: str, regions: Iterable[RadioRegion] | None) -> str:
    """``text`` with its ``[radios]`` made to hold exactly ``regions``.

    ``None`` removes the table, so config.toml's boxes apply to the aircraft;
    an empty iterable leaves an empty ``[radios]``, which says it has none.
    Everything outside ``[radios]`` is written back untouched, comments
    included -- and inside it, only the rectangles that changed are replaced,
    so a note beside a box that did not move stays beside it.
    """
    import tomlkit  # noqa: PLC0415

    document = _parse(text)
    if regions is None:
        if "radios" in document:
            del document["radios"]
        return _tidy(tomlkit.dumps(document))

    wanted = radios_document(regions)
    if not wanted:
        # An empty table has to be written as one, with its own header: a
        # [radios] holding nothing but implied by [radios.pfd] headers would
        # vanish from the file when they go, and absent means something else.
        if "radios" in document:
            del document["radios"]
        document.add("radios", tomlkit.table())
        return _tidy(tomlkit.dumps(document))

    if "radios" not in document:
        document.add("radios", tomlkit.table(is_super_table=True))
    radios = document["radios"]
    for display in list(radios.keys()):
        boxes = radios[display]
        if display not in wanted or not isinstance(boxes, dict):
            del radios[display]
            continue
        for box in list(boxes.keys()):
            if box not in wanted[display]:
                del boxes[box]
    for display, boxes in wanted.items():
        if display not in radios:
            radios[display] = tomlkit.table()
        for box, rect in boxes.items():
            current = radios[display].get(box)
            rounded = {k: round(float(v), RECT_DECIMALS) for k, v in rect.items()}
            if isinstance(current, dict) and {k: current.get(k) for k in rounded} == rounded:
                continue
            radios[display][box] = _rect(rect)
    return _tidy(tomlkit.dumps(document))


def _tidy(text: str) -> str:
    """One newline at the end. tomlkit keeps the blank lines that stood
    before a table it removes, so taking [radios] out and putting it back
    would otherwise grow the file a line at a time."""
    return text.rstrip("\n") + "\n"
