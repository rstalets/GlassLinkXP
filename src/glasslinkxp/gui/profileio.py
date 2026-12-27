"""Profile files on behalf of the window: list them, check one, and change one
without losing what its author wrote in it.

No Tk in here, so all of it is tested without a display.

**Reading is the daemon's own code.** Listing a folder is
``profiles.load_profiles`` and checking a file is ``profiles.parse_profile``
or ``parse_default`` -- in this process, because ``profiles.py`` imports
nothing heavier than the config and screens modules. So the Aircraft page
cannot accept a profile the daemon would refuse, or list one it would skip.

**Writing keeps everything else.** A profile is a file people write by hand
and keep notes in. Each function here takes the whole text and gives back the
whole text with one thing changed, through ``tomlkit`` for a table and by
whole lines for a page, and every page edit is compared with what was asked
for before it is returned.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import replace
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from ..config import (
    ConfigError,
    RadioRegion,
    default_config,
    parse_radios,
    profiles_directory,
    radios_document,
)
from ..profiles import DEFAULT_PROFILE, DefaultProfile, Profile, ProfileError, ProfileSet
from ..profiles import is_default_profile, load_profiles, parse_default, parse_profile
from ..screens import MATCH_CELLS, Screen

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


def check_text(text: str, path: Path,
               displays: Iterable[str] | None = None) -> Profile | DefaultProfile:
    """Parse ``text`` as the profile at ``path`` would be parsed by the daemon.
    Raises ProfileError with the reason it would be skipped."""
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ProfileError(f"{Path(path).name}: {exc}") from exc
    if is_default_profile(path):
        return parse_default(raw, Path(path))
    return parse_profile(raw, Path(path), displays)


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
    # default.toml is the pages every aircraft shares, never one aircraft's.
    taken = {key.casefold() for key in existing} | {Path(DEFAULT_PROFILE).stem}
    key, number = base, 2
    while key.casefold() in taken:
        key = f"{base}-{number}"
        number += 1
    return key


def _toml(value: Any) -> str:
    import tomlkit  # noqa: PLC0415 - only needed when writing

    return tomlkit.item(value).as_string()


def new_profile_text(icao: str, acf: str, name: str = "") -> str:
    """The text of a new profile for one aircraft.

    Raises ProfileError if it names neither an ICAO code nor an .acf name,
    because such a profile can never match anything.
    """
    icao, acf, name = icao.strip(), acf.strip(), name.strip()
    if not icao and not acf:
        raise ProfileError("give the aircraft's file name, its type code, or both")
    title = name or Path(acf).stem or icao
    return "\n".join([
        f"# Aircraft profile for {title}, made in the GlassLinkXP window. It is",
        "# re-read within a few seconds of a change.",
        "",
        "[aircraft]",
        f"name = {_toml(title)}",
        "# The type code X-Plane reports: exact, ignoring case. Every variant of a",
        "# type shares it.",
        f"icao = {_toml([icao] if icao else [])}",
        "# Part of the .acf file name, ignoring case. It beats a type code match, so",
        "# it is what tells two variants of one type apart.",
        f"acf = {_toml([acf] if acf else [])}",
        "",
    ])


def new_default_text() -> str:
    """``default.toml`` for a folder that has none, ready for its first page."""
    return ("# Softkey pages that are the same in every aircraft. They are looked in when\n"
            "# no page in the loaded aircraft's own profile matches.\n")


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


def set_aircraft(text: str, **values: Any) -> str:
    """``text`` with keys of ``[aircraft]`` set -- ``name``, ``icao``, ``acf``,
    ``enabled`` -- and nothing else changed."""
    import tomlkit  # noqa: PLC0415

    document = _parse(text)
    aircraft = document.get("aircraft")
    if not isinstance(aircraft, dict):
        raise ProfileError("there is no [aircraft] table to change")
    for key, value in values.items():
        if aircraft.get(key) != value:
            aircraft[key] = value
    return tomlkit.dumps(document)


def names(text: str) -> list[str]:
    """What somebody typed in an "applies to" box, split at its commas."""
    return [part.strip() for part in text.split(",") if part.strip()]


def _rect(rect: Mapping[str, float]):
    import tomlkit  # noqa: PLC0415

    table = tomlkit.inline_table()
    for key, value in rect.items():
        table[key] = round(float(value), RECT_DECIMALS)
    return table


def radios_of(text: str) -> tuple[RadioRegion, ...] | None:
    """The boxes a profile's text gives, or None when it has no ``[radios]``:
    None means Default's apply to this aircraft, empty means it has none."""
    raw = _loads(text)
    if "radios" not in raw:
        return None
    try:
        return parse_radios(raw["radios"], None)
    except ConfigError as exc:
        raise ProfileError(str(exc)) from exc


def set_radios(text: str, regions: Iterable[RadioRegion] | None) -> str:
    """``text`` with its ``[radios]`` made to hold exactly ``regions``.

    ``None`` removes it, so Default's boxes apply to the aircraft; an empty
    iterable leaves an empty ``[radios]``, which says it has none. Done by whole
    lines: a table's lines end at its last key, and the notes after it, which
    are about whatever comes next, are not touched. Only the rectangles that
    changed are rewritten, and the result is compared with what was asked for.
    """
    before = _loads(text)
    held = before.get("radios")
    wanted = None if regions is None else _kept_where_equal(radios_document(regions), held)
    if wanted == held:
        return text
    lines = text.split("\n")
    spans = _radio_spans(lines)
    if "radios" in before and not spans:
        edited = _set_radios_inline(text, wanted)
    else:
        edited = _tidy("\n".join(
            _edit_boxes(lines, spans, held, wanted) if wanted and _plain(lines, spans)
            else _replace_tables(lines, spans, wanted)))
    expected = {key: value for key, value in before.items() if key != "radios"}
    if wanted is not None:
        expected["radios"] = wanted
    if _loads(edited) != expected:
        raise ProfileError("its NAV/COM boxes are laid out in a way the window cannot edit")
    return edited


def _loads(text: str) -> dict[str, Any]:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ProfileError(f"the file is not valid TOML: {exc}") from exc


def _rounded(rect: Mapping[str, float]) -> dict[str, float]:
    return {key: round(float(value), RECT_DECIMALS) for key, value in rect.items()}


def _kept_where_equal(wanted: Mapping[str, Any], held: Any) -> dict[str, Any]:
    """``wanted`` as it is written, except that a box the file already has to
    within a rounding stays as the file has it."""
    out: dict[str, Any] = {}
    for display, boxes in wanted.items():
        for box, rect in boxes.items():
            old = held.get(display) if isinstance(held, Mapping) else None
            old = old.get(box) if isinstance(old, Mapping) else None
            same = isinstance(old, Mapping) and set(old) == set(rect) \
                and _rounded(old) == _rounded(rect)
            out.setdefault(display, {})[box] = old if same else _rounded(rect)
    return out


_BOX = re.compile(r"^(\s*)([A-Za-z0-9_-]+)(\s*=\s*)\{[^{}]*\}(\s*(?:#.*)?)$")
_BARE = re.compile(r"^[A-Za-z0-9_-]+$")


def _radio_spans(lines: Sequence[str]) -> list[tuple[int, int, str]]:
    """Each ``[radios...]`` table: its first line, the line after its last, and
    its name without ``radios.``."""
    spans = []
    for start, line in enumerate(lines):
        header = _TABLE.match(line)
        name = header.group(1).strip() if header else ""
        if name == "radios" or name.startswith("radios."):
            spans.append((start, _end_of_table(lines, start), name[len("radios."):]))
    return spans


def _plain(lines: Sequence[str], spans: Sequence[tuple[int, int, str]]) -> bool:
    """Whether the boxes are written one to a line under ``[radios.<display>]``."""
    return all(
        _BARE.match(name) and all(
            not line.strip() or line.lstrip().startswith("#") or _BOX.match(line)
            for line in lines[start + 1:end])
        for start, end, name in spans)


def _box_line(box: str, rect: Mapping[str, float]) -> str:
    return f"{box} = {_rect(rect).as_string()}"


def _edit_boxes(lines: Sequence[str], spans: Sequence[tuple[int, int, str]],
                held: Any, wanted: Mapping[str, Any]) -> list[str]:
    """The boxes that differ, changed in place; a display's table goes when its
    last box does."""
    out = list(lines)
    last = spans[-1][1] if spans else None
    new = {d: boxes for d, boxes in wanted.items() if d not in {name for *_s, name in spans}}
    if new:
        block = _tables(new)
        if last is None:
            out = [*_without_trailing_blanks(out), "", *block, ""]
        else:
            out[last:last] = ["", *block]
    for start, end, display in reversed(spans):
        boxes = wanted.get(display)
        if boxes is None:
            _cut(out, start, end)
            continue
        kept, seen = [], set()
        for line in out[start + 1:end]:
            match = _BOX.match(line)
            if match is None:
                kept.append(line)
                continue
            box = match.group(2)
            if box in boxes:
                seen.add(box)
                same = boxes[box] == held[display][box]
                kept.append(line if same else
                            f"{match.group(1)}{box}{match.group(3)}"
                            f"{_rect(boxes[box]).as_string()}{match.group(4)}")
        kept += [_box_line(box, rect) for box, rect in boxes.items() if box not in seen]
        out[start + 1:end] = kept
    return out


def _replace_tables(lines: Sequence[str], spans: Sequence[tuple[int, int, str]],
                    wanted: Mapping[str, Any] | None) -> list[str]:
    """Every ``[radios]`` table taken out, and ``wanted`` written once where the
    first was."""
    out = list(lines)
    block = [] if wanted is None else _tables(wanted) if wanted else ["[radios]"]
    if not spans:
        return [*_without_trailing_blanks(out), "", *block, ""]
    for index, (start, end, _name) in reversed(list(enumerate(spans))):
        if index == 0 and block:
            out[start:end] = block
        else:
            _cut(out, start, end)
    return out


def _cut(lines: list[str], start: int, end: int) -> None:
    """Take out a table and the blank lines after it."""
    while end < len(lines) - 1 and not lines[end].strip():
        end += 1
    del lines[start:end]


def _without_trailing_blanks(lines: Sequence[str]) -> list[str]:
    out = list(lines)
    while out and not out[-1].strip():
        out.pop()
    return out


def _tables(boxes: Mapping[str, Any]) -> list[str]:
    import json  # noqa: PLC0415 - a JSON string is a TOML basic string

    out: list[str] = []
    for display, rects in boxes.items():
        name = display if _BARE.match(display) else json.dumps(display)
        out += ["", f"[radios.{name}]", *(_box_line(b, r) for b, r in rects.items())]
    return out[1:]


def _set_radios_inline(text: str, wanted: Mapping[str, Any] | None) -> str:
    """For boxes written without a header of their own: ``radios.pfd.com = ...``,
    or one ``radios = { ... }``."""
    import tomlkit  # noqa: PLC0415

    document = _parse(text)
    del document["radios"]
    if wanted is not None:
        table = tomlkit.table(is_super_table=bool(wanted))
        for display, boxes in wanted.items():
            table[display] = tomlkit.table()
            for box, rect in boxes.items():
                table[display][box] = _rect(rect)
        document.add("radios", table)
    return _tidy(tomlkit.dumps(document))


def _tidy(text: str) -> str:
    """One newline at the end. tomlkit keeps the blank lines that stood
    before a table it removes, so taking [radios] out and putting it back
    would otherwise grow the file a line at a time."""
    return text.rstrip("\n") + "\n"


# ---------------------------------------------------------------------------
# window titles
# ---------------------------------------------------------------------------

_TITLE = re.compile(r"""^(\s*)([A-Za-z0-9_-]+)(\s*=\s*)("(?:[^"\\]|\\.)*"|'[^']*')(\s*(?:#.*)?)$""")


def set_window(text: str, display: str, title: str | None) -> str:
    """``text`` with ``title`` as what this aircraft's ``display`` window is
    called; ``None`` takes it out, so Default's applies.

    Only that line changes, and ``[windows]`` comes and goes with its first and
    last title. A new one goes under ``[aircraft]``: the end of the file is
    where pages are added.
    """
    before = _loads(text)
    held = before.get("windows", {})
    if not isinstance(held, dict):
        raise ProfileError("its [windows] is not a table")
    wanted = {key: value for key, value in held.items() if key != display}
    if title is not None:
        wanted = {**held, display: title}
    if wanted == held:
        return text
    unusual = ProfileError("its window names are laid out in a way the window cannot edit")
    lines = text.split("\n")
    headers = {match.group(1).strip(): index for index, line in reversed(list(enumerate(lines)))
               if (match := _TABLE.match(line))}
    name = display if _BARE.match(display) else _toml(display)
    if "windows" in headers:
        start = headers["windows"]
        end = _end_of_table(lines, start)
        at = next((i for i in range(start + 1, end)
                   if (match := _TITLE.match(lines[i])) and match.group(2) == display), None)
        if not wanted and not any(line.lstrip().startswith("#") for line in lines[start + 1:end]):
            _cut(lines, start, end)
        elif title is None:
            if at is None:
                raise unusual
            del lines[at]
        elif at is None:
            lines.insert(end, f"{name} = {_toml(title)}")
        else:
            indent, key, equals, _old, note = _TITLE.match(lines[at]).groups()
            lines[at] = f"{indent}{key}{equals}{_toml(title)}{note}"
    elif title is None:
        raise unusual
    else:
        block = ["[windows]", f"{name} = {_toml(title)}"]
        if "aircraft" in headers:
            end = _end_of_table(lines, headers["aircraft"])
            lines[end:end] = ["", *block]
        else:
            lines = [*_without_trailing_blanks(lines), "", *block, ""]
    edited = _tidy("\n".join(lines))
    expected = {key: value for key, value in before.items() if key != "windows"}
    try:
        got = tomllib.loads(edited)
    except tomllib.TOMLDecodeError:
        got = {}
    if got.pop("windows", {}) != wanted or got != expected:
        raise unusual
    return edited


# ---------------------------------------------------------------------------
# softkey pages
# ---------------------------------------------------------------------------

_TABLE = re.compile(r"^\s*\[\[?\s*([^\[\]]+?)\s*\]\]?\s*(?:#.*)?$")
_PAGE = re.compile(r"^\s*\[\[\s*screen\s*\]\]")


def _end_of_table(lines: Sequence[str], start: int, inside: str = "\0") -> int:
    """The line after the last key of the table whose header is line ``start``,
    counting tables named ``inside...`` as part of it."""
    end = start + 1
    while end < len(lines):
        header = _TABLE.match(lines[end])
        if header and not header.group(1).startswith(inside):
            break
        end += 1
    # What follows a table's last key is about whatever comes next.
    while end > start + 1 and (not lines[end - 1].strip()
                               or lines[end - 1].lstrip().startswith("#")):
        end -= 1
    return end


def page_spans(lines: Sequence[str]) -> list[tuple[int, int]]:
    """Where each ``[[screen]]`` block is, as (first line, line after the last).

    Found by header lines, so the rest of the file can come out byte for byte.
    A scan can be fooled, so each block is parsed on its own and compared with
    what the whole file says; a difference raises rather than editing the
    wrong lines.
    """
    unusual = ProfileError("its pages are laid out in a way the window cannot edit")
    try:
        entries = tomllib.loads("\n".join(lines)).get("screen", [])
    except tomllib.TOMLDecodeError as exc:
        raise ProfileError(f"the file is not valid TOML: {exc}") from exc
    starts = [i for i, line in enumerate(lines) if _PAGE.match(line)]
    if not isinstance(entries, list) or len(starts) != len(entries):
        raise unusual
    spans = []
    for start, entry in zip(starts, entries):
        end = _end_of_table(lines, start, inside="screen.")
        try:
            alone = tomllib.loads("\n".join(lines[start:end]))
        except tomllib.TOMLDecodeError:
            raise unusual from None
        if alone != {"screen": [entry]}:
            raise unusual
        spans.append((start, end))
    return spans


def _cells(cells: Mapping[int, str]):
    import tomlkit  # noqa: PLC0415

    table = tomlkit.inline_table()
    for cell, label in sorted(cells.items()):
        table[str(cell)] = label
    return table


def _entry(page: Screen) -> dict[str, Any]:
    return {"name": page.name, "display": page.display,
            "match": {str(k): v for k, v in page.match.items()},
            "labels": {str(k): v for k, v in page.labels.items()}}


def _page_lines(page: Screen) -> list[str]:
    return ["[[screen]]", f"name = {_toml(page.name)}", f"display = {_toml(page.display)}",
            f"match = {_cells(page.match).as_string()}",
            f"labels = {_cells(page.labels).as_string()}"]


def _find(entries: Sequence[Mapping[str, Any]], name: str) -> int:
    for index, entry in enumerate(entries):
        if str(entry.get("name", "")).strip() == name:
            return index
    raise ProfileError(f"the page {name!r} is no longer in the file")


def put_page(text: str, page: Screen, replacing: str | None = None) -> str:
    """``text`` with ``page`` in it: in place of the one named ``replacing``,
    whose other keys and notes are kept, or after the last page."""
    import tomlkit  # noqa: PLC0415

    lines = text.split("\n")
    spans = page_spans(lines)
    before = tomllib.loads(text)
    entries = before.get("screen", [])
    if replacing is not None:
        index = _find(entries, replacing)
        start, end = spans[index]
        block = tomlkit.parse("\n".join(lines[start:end]))
        table = block["screen"][0]
        wanted = {**entries[index], **_entry(page)}
        for key, value in _entry(page).items():
            if dict(table.get(key) or {}) != value if isinstance(value, dict) \
                    else table.get(key) != value:
                table[key] = _cells({int(k): v for k, v in value.items()}) \
                    if isinstance(value, dict) else value
        after = [*entries[:index], wanted, *entries[index + 1:]]
        lines[start:end] = tomlkit.dumps(block).rstrip("\n").split("\n")
    else:
        after = [*entries, _entry(page)]
        # The end of the file, unless a table stands between there and the last
        # page: pages are kept together.
        last = spans[-1][1] if spans else 0
        if spans and any(_TABLE.match(line) for line in lines[last:]):
            lines[last:last] = ["", *_page_lines(page)]
        else:
            while lines and not lines[-1].strip():
                lines.pop()
            lines += ["", *_page_lines(page), ""]
    return _checked(lines, {**before, "screen": after})


def remove_page(text: str, name: str) -> str:
    """``text`` without the page called ``name``, nor the note right above it."""
    lines = text.split("\n")
    spans = page_spans(lines)
    before = tomllib.loads(text)
    entries = before.get("screen", [])
    index = _find(entries, name)
    start, end = spans[index]
    while start and lines[start - 1].lstrip().startswith("#"):
        start -= 1
    while end < len(lines) - 1 and not lines[end].strip():
        end += 1
    del lines[start:end]
    after = [*entries[:index], *entries[index + 1:]]
    wanted = {**before, "screen": after}
    if not after:
        del wanted["screen"]
    return _checked(lines, wanted)


def _checked(lines: list[str], wanted: Mapping[str, Any]) -> str:
    text = _tidy("\n".join(lines))
    try:
        got = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        got = None
    if got != wanted:
        raise ProfileError("its pages are laid out in a way the window cannot edit")
    return text


# ---------------------------------------------------------------------------
# judging a page before it is saved
# ---------------------------------------------------------------------------

def longest_label(field_width: int) -> int:
    """How many bytes a label can have: ``publish.encode_field`` ends it with a zero."""
    return field_width - 1


def page_problem(page: Screen, others: Iterable[Screen] = (), field_width: int = 16) -> str:
    """Why ``page`` should not be saved, in a sentence for the window; "" if fine.

    ``others`` are the rest of the pages in the same file.
    """
    others = list(others)
    if not page.name:
        return "Give the page a name."
    if any(other.name == page.name for other in others):
        return f"There is already a page called {page.name}."
    if not page.labels:
        return "Fill in at least one key."
    limit = longest_label(field_width)
    long = [label for label in page.labels.values() if len(label.encode("utf-8")) > limit]
    if long:
        return f"{long[0]} is too long: a label can have {limit} characters."
    if not page.match:
        return "Mark the keys that identify this page."
    if len(page.match) > MATCH_CELLS:
        return f"Mark {MATCH_CELLS} identifying keys at most."
    for other in others:
        if other.display == page.display and other.match == page.match:
            return f"{other.name} is identified by the same keys. Mark different ones."
    return ""


def lookalikes(page: Screen, others: Iterable[Screen]) -> list[str]:
    """Pages on the same display that also show every one of ``page``'s
    identifying keys, so that it could be taken for them."""
    if not page.match:
        return []
    return [other.name for other in others
            if other.display == page.display and other.name != page.name
            and all({**other.labels, **other.match}.get(cell) == label
                    for cell, label in page.match.items())]


# ---------------------------------------------------------------------------
# files
# ---------------------------------------------------------------------------


def put_away(path: Path) -> Path:
    """Take a profile out of use by renaming it ``<name>.toml.deleted``, keeping
    any earlier one. Returns where it went.

    Not ``.bak``: that is what the next save of a file with the same name is
    kept under, and would be written over this.
    """
    target, number = path.with_name(f"{path.name}.deleted"), 2
    while target.exists():
        target = path.with_name(f"{path.name}.{number}.deleted")
        number += 1
    path.rename(target)
    return target
