"""Bring the files kept across an update up to date with the version installed.

Three kinds: ``config.toml`` (below), ``labels.txt`` (:func:`reconcile_labels`)
and the profiles this app ships (:func:`migrate_profiles`).

The installer replaces the app but keeps the user's ``config.toml``, so a
config written by an older version has to be reconciled with the settings this
one knows about. The rule is deliberately simple, and it is the *user's* rule
rather than an inferred one:

* a setting this version has and the file does not is **added**, at the value
  ``config.example.toml`` gives it;
* a setting the file has and this version does not is **removed**;
* a setting in both **keeps the user's value**.

The last of those is the accepted cost: changing a default does not reach
anyone who already has a config file, because there is no way to tell a value
somebody chose from the same value copied out of an older example. Retuning a
default therefore needs saying so in the release notes, not just changing it.

``config.example.toml`` is the reference for what this version has, rather
than the dataclasses, because it is already the file that documents every
setting and it is what a fresh install is seeded from -- so "what a new user
would get" and "what an upgrade adds" cannot drift apart.

Two shapes are handled specially, both because a blanket key diff would
destroy something the user meant:

* **Displays.** ``[display.<name>]`` is a set the user owns, not a fixed list
  of settings: the example happens to define pfd and mfd, but somebody may
  have deleted one or added a third. Displays are never added or removed --
  only the settings *within* each display the user has are reconciled, against
  the example's own display as the template.
* **Radio boxes.** ``[radios]`` is the user's too: rectangles they measured
  on their own pop-outs, and the example ships none (only a commented
  sample), because a shipped rectangle would be a guess about somebody
  else's window. It is carried across exactly as written, and not reported
  as something this version does not read -- it is.
* **Anything the daemon does not read.** A top-level table that is not one of
  the sections ``config.from_mapping`` looks at -- a hand-written
  ``[[screen]]`` block, somebody's own notes -- is left exactly as it is. It
  is not a setting this version dropped, so "removed" would be wrong.
"""

from __future__ import annotations

import json
import re
import shutil
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Collection, Iterable, Mapping

from .profiles import (
    DEFAULT_PROFILE,
    Profile,
    ProfileError,
    load_default,
    load_profile,
    load_profiles,
)
from .screens import Screen, ScreenError, parse_screens

#: The top-level tables ``config.from_mapping`` reads. Only these are
#: reconciled; see the module docstring for why the rest is left alone.
SECTIONS = ("app", "window_management", "ocr", "color", "publish")
DISPLAY_SECTION = "display"
#: Top-level tables the daemon reads but the example cannot describe key by
#: key, because their keys are the user's own (display names, box names).
#: Kept exactly as written; see the module docstring.
USER_OWNED_SECTIONS = ("radios",)

#: Settings the example leaves out *on purpose*, so "absent from the example"
#: does not mean "this version dropped it". That is ``labels_file``, whose
#: default is a file inside the package (see ``configio._is_package_default``):
#: the example omits it so that a config file does not name a path into one
#: install. Without this, every update removed the ``ocr.labels_file`` the
#: vocabulary migration had just written, and re-added it, reporting a
#: change that had not happened.
#: ``tests/test_gui_schema.py`` keeps this in step with the schema.
KEPT_THOUGH_ABSENT = frozenset({"ocr.labels_file"})


@dataclass
class Changes:
    """What a reconciliation did, as dotted paths, for reporting."""

    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    kept_untouched: list[str] = field(default_factory=list)

    @property
    def any(self) -> bool:
        return bool(self.added or self.removed)


def reconcile(user: Mapping[str, Any], example: Mapping[str, Any]) -> tuple[dict, Changes]:
    """Merge ``user`` onto what ``example`` says this version has.

    Returns the new document and what changed. Neither input is modified.
    """
    changes = Changes()
    result: dict[str, Any] = {}

    for section in SECTIONS:
        if section not in example:
            continue
        merged = _reconcile_table(
            user.get(section) if isinstance(user.get(section), Mapping) else {},
            example[section],
            section,
            changes,
        )
        result[section] = merged

    displays = user.get(DISPLAY_SECTION)
    template = _display_template(example)
    if isinstance(displays, Mapping) and template is not None:
        result[DISPLAY_SECTION] = {
            name: _reconcile_table(
                entry if isinstance(entry, Mapping) else {},
                template,
                f"{DISPLAY_SECTION}.{name}",
                changes,
            )
            for name, entry in displays.items()
        }
    elif DISPLAY_SECTION in example:
        # No displays of their own to keep: take the example's, whole.
        result[DISPLAY_SECTION] = _copy(example[DISPLAY_SECTION])
        changes.added.append(DISPLAY_SECTION)

    for section in USER_OWNED_SECTIONS:
        if section in user:
            result[section] = _copy(user[section])

    # Everything else the user had, untouched.
    for key, value in user.items():
        if key in result:
            continue
        result[key] = _copy(value)
        changes.kept_untouched.append(key)

    return result, changes


def _display_template(example: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """One display from the example, as the shape every display should have.

    Any of them will do: they carry the same settings as each other, and it is
    the *keys* that are being reconciled, never the values -- a display keeps
    whatever window title and geometry the user calibrated.
    """
    displays = example.get(DISPLAY_SECTION)
    if not isinstance(displays, Mapping):
        return None
    for entry in displays.values():
        if isinstance(entry, Mapping):
            return entry
    return None


def _reconcile_table(user: Mapping[str, Any], example: Mapping[str, Any],
                     path: str, changes: Changes) -> dict[str, Any]:
    """One table: the example's keys, with the user's values where they had one."""
    merged: dict[str, Any] = {}
    for key, example_value in example.items():
        where = f"{path}.{key}"
        user_value = user.get(key, _MISSING)
        if isinstance(example_value, Mapping):
            merged[key] = _reconcile_table(
                user_value if isinstance(user_value, Mapping) else {},
                example_value, where, changes,
            )
            continue
        if user_value is _MISSING:
            merged[key] = _copy(example_value)
            changes.added.append(where)
        else:
            merged[key] = _copy(user_value)

    for key in user:
        if key in example:
            continue
        where = f"{path}.{key}"
        if where in KEPT_THOUGH_ABSENT:
            merged[key] = _copy(user[key])
        else:
            changes.removed.append(where)
    return merged


def differences(before: Mapping[str, Any], after: Mapping[str, Any],
                path: tuple[str, ...] = ()) -> dict[tuple[str, ...], Any]:
    """Every setting that has to change to make ``before`` say ``after``, by
    where it is; None for one to remove."""
    changes: dict[tuple[str, ...], Any] = {}
    for key, value in after.items():
        old = before.get(key, _MISSING)
        if isinstance(value, Mapping) and value and (old is _MISSING or isinstance(old, Mapping)):
            changes.update(differences({} if old is _MISSING else old, value, (*path, key)))
        elif old is _MISSING or old != value:
            changes[(*path, key)] = _copy(value)
    changes.update({(*path, key): None for key in before if key not in after})
    return changes


def edit_settings(text: str, changes: Mapping[tuple[str, ...], Any]) -> str:
    """``text`` with ``changes`` made in place, comments and all.

    ``configio.change`` is what the window saves with, and does the work. A new
    setting is put in by hand first, after the last one in its table, because
    tomlkit puts it after the comments that follow the table -- which in a
    commented file are the next table's heading.
    """
    from .gui import configio  # noqa: PLC0415 - no Tk in it, or in the package's __init__

    wanted = configio.loads(text)
    for path, value in changes.items():
        configio.set_in(wanted, path, value)
    lines = text.split("\n")
    for path, value in changes.items():
        _insert_setting(lines, path, value)
    try:
        placed = configio.change("\n".join(lines), changes)
        if tomllib.loads(placed) == wanted:
            return placed
    except (configio.ConfigIoError, tomllib.TOMLDecodeError):
        pass  # fooled by an unusual layout; change() checks its own work
    return configio.change(text, changes)


def _insert_setting(lines: list[str], path: tuple[str, ...], value: Any) -> None:
    """Put a setting its table does not have after the last one it does."""
    if value is None or isinstance(value, Mapping):
        return
    names = [_HEADER.match(line) for line in lines]
    starts = [i for i, name in enumerate(names)
              if name and tuple(part.strip(" \"'") for part in name.group(1).split(".")) == path[:-1]]
    if len(starts) != 1:
        return
    start = starts[0]
    end = next((i for i in range(start + 1, len(lines)) if names[i]), len(lines))
    while end > start + 1 and (not lines[end - 1].strip()
                               or lines[end - 1].lstrip().startswith("#")):
        end -= 1
    if any(re.match(rf"\s*[\"']?{re.escape(path[-1])}[\"']?\s*=", line)
           for line in lines[start:end]):
        return
    import tomlkit  # noqa: PLC0415

    lines[end:end] = tomlkit.dumps({path[-1]: value}).rstrip("\n").split("\n")


# ---------------------------------------------------------------------------
# the vocabulary
# ---------------------------------------------------------------------------


@dataclass
class VocabularyChanges:
    """What a vocabulary merge did."""

    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)

    @property
    def any(self) -> bool:
        return bool(self.added or self.removed)


def reconcile_labels(user_text: str, shipped_text: str,
                     previous_shipped_text: str | None) -> tuple[str, VocabularyChanges]:
    """Merge the vocabulary this version ships into the user's own copy.

    ``labels.txt`` is meant to be edited -- the softkey set depends on the
    aircraft and the X-Plane version -- so an update must not simply overwrite
    it, and must not simply leave it either, or a label added upstream never
    reaches anyone who has run the app once.

    Three inputs, not two, and that is the whole point. Given only the user's
    file and the new shipped one, a label in theirs and not in ours is
    ambiguous: it is either one they added or one we retired, and guessing
    wrong either deletes their work or keeps ours forever. ``previous_shipped``
    -- a copy of the vocabulary this app last shipped, kept beside the user's
    file for exactly this -- settles it:

    * shipped now and not shipped before, and not already theirs -> **added**;
    * shipped before but not now, and in their file -> **removed** (it came
      from us, so it is ours to withdraw);
    * anything else in their file is theirs, and is left alone.

    With no previous snapshot -- a file from before this mechanism existed --
    nothing can be attributed, so it only ever adds, and never removes.

    The user's file is edited as *lines*, not rewritten from a set: their
    comments, their groupings and their order are theirs too.
    """
    from .ocr import parse_labels  # noqa: PLC0415 - one reader of the format

    user = parse_labels(user_text)
    shipped = parse_labels(shipped_text)
    previously_shipped = (
        parse_labels(previous_shipped_text) if previous_shipped_text is not None else None
    )

    have = set(user)
    changes = VocabularyChanges()

    if previously_shipped is None:
        # Nothing to attribute anything to: add what they are missing, and
        # never take anything away.
        changes.added = [label for label in shipped if label not in have]
    else:
        was_shipped = set(previously_shipped)
        # New upstream, and not something they already have or deleted on
        # purpose -- a label they removed was shipped before, so it is not new.
        changes.added = [
            label for label in shipped if label not in have and label not in was_shipped
        ]
        withdrawn = was_shipped - set(shipped)
        changes.removed = [label for label in user if label in withdrawn]

    if not changes.any:
        return user_text, changes

    lines = user_text.splitlines()
    removed = set(changes.removed)
    kept = [line for line in lines if line.split("#", 1)[0].strip().upper() not in removed]

    if changes.added:
        if kept and kept[-1].strip():
            kept.append("")
        kept.append("# --- added by a GlassLinkXP update ---")
        kept.extend(changes.added)

    return "\n".join(kept) + "\n", changes


# ---------------------------------------------------------------------------
# the shipped profiles
# ---------------------------------------------------------------------------

#: This version's profiles as they come out of the zip: a folder the installer
#: puts beside ``profiles``, and :func:`migrate_profiles` uses up.
NEW_PROFILES_DIR = "profiles.new"

#: The profiles as this app last shipped them, kept from one update to the next:
#: what ``labels.shipped.txt`` is for the vocabulary. Without it a page or a
#: file that is ours and not in the user's folder is either new or one they
#: deleted, and guessing wrong puts back something that then ties with what
#: they replaced it with, so that neither is used.
SHIPPED_PROFILES_DIR = "profiles.shipped"


def _page(name: str, display: str, match: dict[int, str], labels: dict[int, str]) -> Screen:
    return Screen(name=name, display=display, match=match, labels=labels)


_XPDR_LABELS = {3: "STBY", 4: "ON", 5: "ALT", 6: "GND", 7: "VFR", 8: "CODE", 9: "IDENT",
                11: "BACK"}
_ENGINE_LABELS = {1: "ENGINE", 2: "ANTI-ICE", 6: "ASSIST", 11: "FUEL"}
_KEYPAD = dict(enumerate("01234567", start=1))
_KEYPAD_MATCH = {9: "IDENT", 10: "BKSP", 11: "BACK"}
_OLD_PFD_LABELS = {2: "INSET", 4: "PFD", 6: "CDI", 7: "DME", 8: "XPDR", 9: "IDENT",
                   10: "TMR/REF", 11: "NRST"}

#: The pages of each profile shipped before :data:`SHIPPED_PROFILES_DIR` was
#: kept, release by release: what stands in for it on the first update from one
#: of those. Closed -- a release since is in the folder, so a page that changes
#: from now on needs nothing here.
SHIPPED_BEFORE: dict[str, tuple[tuple[Screen, ...], ...]] = {
    "example.toml": (),
    "sr22.toml": (
        # Every confident key was a match key.
        (
            _page("pfd-main", "pfd", {k: v for k, v in _OLD_PFD_LABELS.items() if k != 6},
                  _OLD_PFD_LABELS),
            _page("xpdr", "pfd", _XPDR_LABELS, _XPDR_LABELS),
            _page("xpdr-code", "pfd", _KEYPAD_MATCH, _KEYPAD),
            _page("mfd-engine", "mfd", _ENGINE_LABELS, _ENGINE_LABELS),
        ),
        # Then matched on a few keys, and mfd-main added.
        (
            _page("pfd-main", "pfd", {2: "INSET", 4: "PFD", 9: "IDENT"},
                  {**_OLD_PFD_LABELS, 7: "ADF/DME"}),
            _page("xpdr", "pfd", {8: "CODE", 9: "IDENT", 11: "BACK"}, _XPDR_LABELS),
            _page("xpdr-code", "pfd", _KEYPAD_MATCH, {**_KEYPAD, **_KEYPAD_MATCH}),
            _page("mfd-main", "mfd", {1: "ENGINE", 3: "MAP"},
                  {1: "ENGINE", 3: "MAP", 12: "CHKLIST"}),
            _page("mfd-engine", "mfd", {1: "ENGINE", 6: "ASSIST", 11: "FUEL"}, _ENGINE_LABELS),
        ),
    ),
}


class ProfileNotUnderstood(Exception):
    """A kept profile that cannot be edited safely, and why."""


@dataclass
class ProfileChanges:
    """What bringing one profile up to date did, by page name."""

    added: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    #: Shipped pages not written because one of the user's fits the same strip.
    skipped: list[str] = field(default_factory=list)

    @property
    def any(self) -> bool:
        return bool(self.added or self.updated or self.removed)


@dataclass
class _Block:
    """One ``[[screen]]`` in a profile's text: lines ``start`` to ``end``."""

    start: int
    end: int
    screen: Screen
    #: False when the page carries a key of its own, which no shipped one does.
    plain: bool


_HEADER = re.compile(r"^\s*\[\[?\s*([^\[\]]+?)\s*\]\]?\s*(?:#.*)?$")
_SCREEN_HEADER = re.compile(r"^\s*\[\[\s*screen\s*\]\]")


def _blocks(lines: list[str]) -> list[_Block]:
    """The ``[[screen]]`` blocks of a profile, as line ranges.

    Found by their header lines rather than through a TOML library, because
    the rest of the file has to come out exactly as it went in. A line scan can
    be fooled, so every block is parsed on its own and compared with what the
    whole file says; any difference raises rather than editing the wrong lines.
    """
    try:
        entries = tomllib.loads("\n".join(lines)).get("screen", [])
        starts = [i for i, line in enumerate(lines) if _SCREEN_HEADER.match(line)]
        if len(starts) != len(entries):
            raise ProfileNotUnderstood("its pages are not written as plain [[screen]] blocks")
        blocks = []
        for start, entry in zip(starts, entries):
            end = start + 1
            while end < len(lines):
                header = _HEADER.match(lines[end])
                if header and not header.group(1).startswith("screen."):
                    break
                end += 1
            # What follows the last key is about whatever comes next.
            while not lines[end - 1].strip() or lines[end - 1].lstrip().startswith("#"):
                end -= 1
            alone = tomllib.loads("\n".join(lines[start:end]))
            if alone != {"screen": [entry]}:
                raise ProfileNotUnderstood("its pages are not written as plain [[screen]] blocks")
            (screen,) = parse_screens(alone, "page")
            blocks.append(_Block(start, end, screen,
                                 set(entry) <= {"name", "display", "match", "labels"}))
        return blocks
    except (tomllib.TOMLDecodeError, ScreenError) as exc:
        raise ProfileNotUnderstood(f"it does not load: {exc}") from exc


def _cells_text(cells: Mapping[int, str]) -> str:
    # A JSON string is a TOML basic string, escapes included.
    return "{ " + ", ".join(f"{k} = {json.dumps(v)}" for k, v in sorted(cells.items())) + " }"


def _rewritten(lines: list[str], screen: Screen) -> list[str]:
    """One block with ``screen``'s match and labels in place of its own."""
    out = list(lines)
    for key, cells in (("match", screen.match), ("labels", screen.labels)):
        where = [i for i, line in enumerate(out) if re.match(rf"\s*{key}\s*=\s*\{{", line)]
        if len(where) != 1:
            raise ProfileNotUnderstood(f"page {screen.name!r} has no {key} = {{ ... }} line")
        line = out[where[0]]
        out[where[0]] = (
            line[:line.index("{")] + _cells_text(cells) + line[line.rindex("}") + 1:]
        )
    return out


def _pages_of(text: str) -> list[Screen]:
    try:
        return parse_screens(tomllib.loads(text), "page")
    except (tomllib.TOMLDecodeError, ScreenError):
        return []


def _agree(some: Mapping[int, str], others: Mapping[int, str]) -> bool:
    """Whether no cell is given two labels."""
    return all(others.get(cell, label) == label for cell, label in some.items())


def _would_displace(ours: Screen, theirs: Screen) -> bool:
    """Whether some strip would fit both pages and not be read as theirs: a tie
    applies neither, and with more match keys ours wins."""
    return (ours.display == theirs.display and ours.specificity >= theirs.specificity
            and _agree(ours.match, theirs.match))


def _is_known_to_displace(ours: Screen, theirs: Screen) -> bool:
    """The same, going only by the strips the two pages themselves describe.

    For a page already there, whose fix should not be held back because a strip
    nobody has seen could fit both.
    """
    def on_its_strip(match: Mapping[int, str], page: Screen) -> bool:
        shown = {**page.labels, **page.match}
        return all(shown.get(cell) == label for cell, label in match.items())

    return _would_displace(ours, theirs) and (
        on_its_strip(ours.match, theirs) or on_its_strip(theirs.match, ours))


def reconcile_profile(user_text: str, shipped_text: str, previous_text: str | None,
                      before: Iterable[Iterable[Screen]] = (),
                      in_default: Collection[str] = (),
                      ) -> tuple[str, ProfileChanges]:
    """Bring the pages we wrote in a kept profile up to the ones shipped now.

    A kept profile is the user's: it has their radio boxes, their pages and
    their notes in it. But the pages that came with it are ours, and left alone
    they win over every later fix to them. So the file is taken page by page,
    by the rule ``reconcile_labels`` has and from the same three inputs:
    theirs, the file shipped now, and ``previous_text``, the file as last
    shipped. A page in their file equal to one shipped before was never edited,
    and is

    * **removed** if it is not shipped any more (``in_default`` names the ones
      that moved to the default profile);
    * **updated** if it is, with different cells.

    Any other page in it is the user's and is not touched. A page shipped now
    is **added** only if it was not shipped before: one that was, and is not in
    their file, is one they deleted or renamed. Nor is it added if it would
    displace a page of theirs (:func:`_would_displace`).

    With no ``previous_text`` -- an install from before it was kept -- the
    releases in ``before`` stand in: the ones the untouched pages in the file
    came from. A file with none of those in it is the user's own, and nothing
    is added to it.

    Everything that is not a page of ours comes out as it went in. Raises
    :class:`ProfileNotUnderstood` when the text cannot be edited safely.
    """
    changes = ProfileChanges()
    lines = user_text.split("\n")
    blocks = _blocks(lines)
    shipped_lines = shipped_text.split("\n")
    shipped = {block.screen.name: block for block in _blocks(shipped_lines)}

    releases = [tuple(release) for release in before]
    if previous_text is not None:
        releases.append(tuple(_pages_of(previous_text)))
    known = [screen for release in releases for screen in release]
    known += [block.screen for block in shipped.values()]
    ours = [block for block in blocks if block.plain and block.screen in known]
    theirs = [block.screen for block in blocks if block not in ours]
    if previous_text is not None:
        had = {screen.name for screen in releases[-1]}
    else:
        came_from = [release for release in releases
                     if any(block.screen in release for block in ours)]
        had = ({screen.name for release in came_from for screen in release}
               if came_from else set(shipped))

    #: Line ranges to replace, as start -> (end, new lines).
    edits: dict[int, tuple[int, list[str]]] = {}
    moved = [b.screen.name for b in ours
             if b.screen.name not in shipped and b.screen.name in in_default]
    for block in ours:
        name = block.screen.name
        if name not in shipped:
            note: list[str] = []
            if moved and name == moved[0]:
                note = [
                    "# An update took GlassLinkXP's own pages out of here: " + ", ".join(moved) + ".",
                    f"# {DEFAULT_PROFILE} has them now, and is searched when no page here matches.",
                ]
            edits[block.start] = (block.end, note)
            changes.removed.append(name)
        elif shipped[name].screen != block.screen:
            if any(_is_known_to_displace(shipped[name].screen, page)
                   and not _is_known_to_displace(block.screen, page) for page in theirs):
                changes.skipped.append(name)
                continue
            edits[block.start] = (
                block.end, _rewritten(lines[block.start:block.end], shipped[name].screen))
            changes.updated.append(name)

    addition: list[str] = []
    names = {block.screen.name for block in blocks}
    for name, block in shipped.items():
        if name in names or name in had:
            continue
        if any(_would_displace(block.screen, page) for page in theirs):
            changes.skipped.append(name)
            continue
        start = block.start
        while start and shipped_lines[start - 1].lstrip().startswith("#"):
            start -= 1
        addition += ["", *shipped_lines[start:block.end]]
        changes.added.append(name)

    if not changes.any:
        return user_text, changes

    last = blocks[-1].end if blocks else len(lines)
    out: list[str] = []
    i = 0
    while i < len(lines):
        if i in edits:
            i, replacement = edits[i]
            out += replacement
            if not replacement and (not out or not out[-1].strip()):
                # Nothing left here: do not leave its blank line behind as well.
                while i < last and not lines[i].strip():
                    i += 1
        else:
            out.append(lines[i])
            i += 1
        if i == last:
            out += addition
            addition = []
    text = "\n".join(out + addition)
    _check_result(user_text, text, blocks, changes, shipped)
    return text, changes


def _check_result(before: str, after: str, blocks: list[_Block], changes: ProfileChanges,
                  shipped: Mapping[str, _Block]) -> None:
    """The edited text must say what was meant, and nothing else may differ."""
    old, new = tomllib.loads(before), tomllib.loads(after)
    old.pop("screen", None)
    got = parse_screens(new, "page")
    new.pop("screen", None)
    want = [
        shipped[b.screen.name].screen if b.screen.name in changes.updated else b.screen
        for b in blocks if b.screen.name not in changes.removed
    ] + [shipped[name].screen for name in changes.added]
    if old != new or got != want:  # pragma: no cover - a defect here, not an input
        raise ProfileNotUnderstood("the edited file would not say what it should")


def _same_aircraft(one: Profile, other: Profile) -> bool:
    """Whether some aircraft could match both."""
    codes = {code.casefold() for code in one.icao} & {code.casefold() for code in other.icao}
    return bool(codes) or any(
        a.casefold() in b.casefold() or b.casefold() in a.casefold()
        for a in one.acf for b in other.acf)


def migrate_profiles(folder: Path, new: Path, previous: Path) -> list[str]:
    """Bring a kept profiles folder up to date. Returns what to tell the user.

    ``new`` is this version's profiles and ``previous`` the ones last shipped,
    which need not be there. A file shipped for the first time is added, unless
    the user has a profile for that aircraft; one they deleted stays deleted;
    one they have is taken page by page (:func:`reconcile_profile`). Afterwards
    ``new`` becomes ``previous``, except that a file which could not be edited
    keeps its old record, so that the next update tries it again.
    """
    said: list[str] = []
    untouched: set[str] = set()
    recorded = previous.is_dir()
    in_default = {screen.name for screen in load_default(new).screens}
    for shipped in sorted(new.glob("*.toml")):
        name = shipped.name
        path, was = folder / name, previous / name
        if not path.exists():
            had_it = was.exists() if recorded else name in SHIPPED_BEFORE
            if had_it:
                continue
            twin = None if name == DEFAULT_PROFILE else _profile_for_the_same(folder, shipped)
            if twin is not None:
                said.append(f"  profiles: {name} not added -- {twin.path.name} is yours for "
                            "that aircraft")
                continue
            shutil.copyfile(shipped, path)
            said.append(f"  profiles: added {name}")
            continue
        try:
            raw = path.read_bytes()
            text = raw.decode("utf-8-sig").replace("\r\n", "\n")
            merged, changes = reconcile_profile(
                text, shipped.read_text(encoding="utf-8-sig"),
                was.read_text(encoding="utf-8-sig") if was.is_file() else None,
                SHIPPED_BEFORE.get(name, ()),
                in_default if name != DEFAULT_PROFILE else (),
            )
        except (ProfileNotUnderstood, OSError, UnicodeDecodeError) as exc:
            said.append(f"  profiles: {name} left alone -- {exc}")
            untouched.add(name)
            continue
        said += [f"  profiles: {name}: this version's page {page!r} left out, because a page of "
                 "yours could fit the same keys" for page in changes.skipped]
        if not changes.any:
            continue
        # Not over an earlier one: the window renames a profile deleted in it
        # to the same name, and that is the only copy.
        backup, number = path.with_name(path.name + ".bak"), 2
        while backup.exists():
            backup, number = path.with_name(f"{path.name}.{number}.bak"), number + 1
        backup.write_bytes(raw)
        newline = "\r\n" if b"\r\n" in raw else "\n"
        path.write_bytes(merged.replace("\n", newline).encode("utf-8"))
        for page in changes.removed:
            why = (f"it is in {DEFAULT_PROFILE} now" if page in in_default
                   else "GlassLinkXP no longer ships it")
            said.append(f"  profiles: {name}: removed page {page!r} -- {why}")
        said += [f"  profiles: {name}: updated page {page!r} to this version's"
                 for page in changes.updated]
        said += [f"  profiles: {name}: added page {page!r}" for page in changes.added]
        said.append(f"updated {path}; the previous version is {backup.name}")

    previous.mkdir(exist_ok=True)
    for shipped in new.glob("*.toml"):
        if shipped.name not in untouched:
            shutil.copyfile(shipped, previous / shipped.name)
    shutil.rmtree(new)
    return said


def _profile_for_the_same(folder: Path, shipped: Path) -> Profile | None:
    """The user's profile for the aircraft a shipped one is for, if there is one.

    Two that match equally well are a tie, and then neither is used.
    """
    try:
        ours = load_profile(shipped)
    except ProfileError:
        return None
    return next((p for p in load_profiles(folder).profiles if _same_aircraft(ours, p)), None)


class _Missing:
    """A sentinel, because None is a value a setting can legitimately have."""


_MISSING = _Missing()


def _copy(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {k: _copy(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_copy(v) for v in value]
    return value
