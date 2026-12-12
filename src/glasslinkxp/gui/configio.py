"""Read and write the window's files: ``config.toml`` and the vocabulary.

Reading is ``tomllib``'s. Writing edits the file in place with ``tomlkit``:
:func:`change` sets exactly the settings it is given and leaves every other
byte -- comments, the sections the window does not show, tables this version
does not know -- as it was. That matters because most of ``config.toml`` is
only ever edited by hand now, and somebody's tuned ``[ocr]`` must survive
their flipping a switch.

Every edit is read back and compared with what was asked for before it is
returned, so a file laid out in a way ``tomlkit`` mishandles is written plainly
(losing its comments, keeping every value) rather than written wrong.
"""

from __future__ import annotations

import copy
import shutil
import tomllib
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..config import (
    PACKAGE_DIR,
    AppConfig,
    OcrConfig,
    RadioRegion,
    StripGeometry,
    default_config,
    from_mapping,
    parse_radios,
    radios_document,
)
from ..ocr import parse_labels
from . import schema

#: Where a setting is: ("display", "pfd", "window_title").
Key = tuple[str, ...]


class ConfigIoError(Exception):
    """A file could not be read, parsed or written."""


# ---------------------------------------------------------------------------
# files
# ---------------------------------------------------------------------------


def read_text(path: str | Path) -> str:
    """A text file's contents, with ``\\n`` line ends and no byte-order mark.

    Both ways of failing to read it are a :class:`ConfigIoError`, because the
    window opens by calling this: a file saved as UTF-16, which is what
    Notepad's old "Unicode" option makes, raises ``UnicodeDecodeError``, a
    ``ValueError``.
    """
    p = Path(path)
    try:
        return p.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ConfigIoError(f"could not read {p}: {exc}") from exc
    except ValueError as exc:
        raise ConfigIoError(
            f"could not read {p}: it is not UTF-8 text ({exc}). If you saved it from "
            "Notepad, save it again with the encoding set to UTF-8."
        ) from exc


def write_text(path: str | Path, text: str, backup: bool = True) -> Path | None:
    """Write ``text``, with the line ends the file had. Returns the backup's path."""
    p = Path(path)
    newline, kept = "\n", None
    try:
        if p.exists():
            newline = "\r\n" if b"\r\n" in p.read_bytes() else "\n"
            if backup:
                kept = p.with_name(p.name + ".bak")
                shutil.copy2(p, kept)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline=newline)
    except OSError as exc:
        raise ConfigIoError(f"could not write {p}: {exc}") from exc
    return kept


# ---------------------------------------------------------------------------
# config.toml
# ---------------------------------------------------------------------------


def read_document(path: str | Path) -> dict[str, Any]:
    return loads(read_text(path), source=str(path))


def loads(text: str, source: str = "the configuration") -> dict[str, Any]:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigIoError(f"{source}: {exc}") from exc


def default_document() -> dict[str, Any]:
    """Every setting at its built-in default, from the daemon's own defaults."""
    return document_from_config(default_config())


def document_from_config(config: AppConfig) -> dict[str, Any]:
    def table(group: schema.Group, values: Any) -> dict[str, Any]:
        return {
            setting.key: plain(getattr(values, setting.key)) for setting in group.settings
            if getattr(values, setting.key) is not None
            and not _is_package_default(values, setting, group.section)
        }

    document: dict[str, Any] = {"app": table(schema.APP, config), "display": {}}
    for display in config.displays:
        document["display"][display.key] = {
            "window_title": display.window_title,
            "enabled": display.enabled,
            "dataref_prefix": display.dataref_prefix,
            "geometry": dict(display.geometry.as_dict()),
        }
    document["ocr"] = table(schema.OCR, config.ocr)
    document["color"] = table(schema.COLOR, config.color)
    document["publish"] = table(schema.PUBLISH, config.publish)
    document["window_management"] = table(schema.WINDOW_MANAGEMENT, config.window_management)
    if config.radios:
        document["radios"] = radios_document(config.radios)
    return document


def plain(value: Any) -> Any:
    """Tuples back to lists: the config holds tuples so it stays hashable."""
    return [plain(item) for item in value] if isinstance(value, tuple) else value


def _is_package_default(values: Any, setting: schema.Setting, section: str) -> bool:
    """Whether this is only the path to the package's own copy of a file.

    Writing that path out would tie the configuration to one install, so it is
    left out: an absent key already means "the copy that ships".
    """
    return (setting.package_default
            and getattr(values, setting.key) == schema.default_value(section, setting))


def validate(document: Mapping[str, Any], base_dir: Path | None = None) -> AppConfig:
    """The :class:`AppConfig` the daemon would make of this. Raises ConfigError."""
    return from_mapping(document, base_dir=base_dir)


def dumps(document: Mapping[str, Any]) -> str:
    """A document as TOML with no comments: for a new file, or as a last resort."""
    import tomlkit  # noqa: PLC0415 - only needed when writing

    return tomlkit.dumps(document)


def change(text: str, changes: Mapping[Key, Any]) -> str:
    """``text`` with each setting in ``changes`` set (None: removed), and
    nothing else different."""
    import tomlkit  # noqa: PLC0415
    from tomlkit.exceptions import TOMLKitError  # noqa: PLC0415

    wanted = copy.deepcopy(loads(text))
    for path, value in changes.items():
        set_in(wanted, path, value)
    try:
        document = tomlkit.parse(text)
        for path, value in changes.items():
            _set_kept(document, path, value)
        edited = tomlkit.dumps(document)
        if tomllib.loads(edited) == wanted:
            return edited
    except (TOMLKitError, tomllib.TOMLDecodeError, KeyError, TypeError, AttributeError):
        pass
    return dumps(wanted)


def with_every_display(document: Mapping[str, Any], changes: Mapping[Key, Any]) -> dict[Key, Any]:
    """``changes``, and the displays there are by default if the file names none.

    With no ``[display]`` the daemon uses its built-in two; with one display in
    it, that one alone. So the first change to either has to write both.
    """
    if document.get("display") or not any(path[0] == "display" for path in changes):
        return dict(changes)
    return {**{("display", display.key, "window_title"): display.window_title
               for display in default_config().displays}, **changes}


def _set_kept(document: Any, path: Key, value: Any) -> None:
    import tomlkit  # noqa: PLC0415

    node = document
    for step in path[:-1]:
        if step not in node:
            if value is None:
                return
            node[step] = tomlkit.table()
        node = node[step]
    if value is None:
        if path[-1] in node:
            del node[path[-1]]
    elif path[-1] not in node or node[path[-1]] != value:
        if isinstance(value, Mapping):  # a box: one line, as the example has it
            table = tomlkit.inline_table()
            table.update(value)
            value = table
        node[path[-1]] = value


def get_in(document: Mapping[str, Any], path: Key, default: Any = None) -> Any:
    node: Any = document
    for step in path:
        if not isinstance(node, Mapping) or step not in node:
            return default
        node = node[step]
    return node


def set_in(document: dict[str, Any], path: Key, value: Any) -> None:
    """Set a nested key, creating tables on the way. ``None`` removes the key."""
    node = document
    for step in path[:-1]:
        nxt = node.get(step)
        if not isinstance(nxt, dict):
            if value is None:
                return
            nxt = node[step] = {}
        node = nxt
    if value is None:
        node.pop(path[-1], None)
    else:
        node[path[-1]] = value


# ---------------------------------------------------------------------------
# strip geometry and NAV/COM boxes
# ---------------------------------------------------------------------------

#: The keys a strip geometry is made of.
GEOMETRY_FIELDS = tuple(StripGeometry.__dataclass_fields__)


def geometry_of(document: Mapping[str, Any], display: str) -> StripGeometry:
    """One display's strip geometry, with the built-in defaults filled in."""
    stored = get_in(document, ("display", display, "geometry"), {})
    if not isinstance(stored, Mapping):
        return StripGeometry()
    return StripGeometry(**{k: v for k, v in stored.items() if k in GEOMETRY_FIELDS})


def same_geometry(document: Mapping[str, Any], one: str, other: str) -> bool:
    """Whether two displays read the same part of their window.

    How the window knows, for a file it has not seen before, whether the
    second display was placed separately -- which it must not overwrite.
    """
    return geometry_of(document, one) == geometry_of(document, other)


def geometry_changes(display: str, geometry: StripGeometry) -> dict[Key, Any]:
    """The settings that put ``display``'s strip at ``geometry``."""
    return {("display", display, "geometry", field): plain(getattr(geometry, field))
            for field in GEOMETRY_FIELDS}


def radios_in(document: Mapping[str, Any]) -> tuple[RadioRegion, ...]:
    """config.toml's NAV/COM boxes. Raises ConfigError for a broken table."""
    return parse_radios(document.get("radios") or {}, None)


# ---------------------------------------------------------------------------
# the vocabulary
# ---------------------------------------------------------------------------

#: The vocabulary as shipped, kept beside the user's copy: what an update
#: compares with to tell a label they removed from one it has added
#: (``main._migrate_vocabulary``).
SHIPPED_LABELS = "labels.shipped.txt"


def labels_path(document: Mapping[str, Any], config_path: Path | None) -> Path:
    """The vocabulary the daemon would read, given this configuration."""
    path = Path(str(get_in(document, ("ocr", "labels_file")) or OcrConfig().labels_file))
    if not path.is_absolute() and config_path is not None:
        path = config_path.parent / path
    return path


def missing_labels(path: Path, labels: Iterable[str]) -> list[str]:
    """The ones of ``labels`` the vocabulary at ``path`` does not have."""
    known = {label.casefold() for label in parse_labels(read_text(path))}
    out: list[str] = []
    for label in labels:
        if label and label.casefold() not in known:
            known.add(label.casefold())
            out.append(label)
    return out


def own_labels_file(config_path: Path) -> tuple[Path, dict[Key, Any]]:
    """A vocabulary of the user's own beside their config.toml, and the change
    that makes the daemon read it.

    The shipped one is inside the package, which an update replaces.
    """
    own = config_path.parent / "labels.txt"
    try:
        if not own.is_file():
            shutil.copy2(PACKAGE_DIR / "labels.txt", own)
            shutil.copy2(PACKAGE_DIR / "labels.txt", own.with_name(SHIPPED_LABELS))
    except OSError as exc:
        raise ConfigIoError(f"could not write {own}: {exc}") from exc
    return own, {("ocr", "labels_file"): "labels.txt"}


def add_labels(path: Path, labels: Iterable[str]) -> list[str]:
    """Add what the vocabulary at ``path`` is missing. Returns what was added."""
    new = missing_labels(path, labels)
    if new:
        text = read_text(path).rstrip("\n")
        write_text(path, text + "\n\n# From a page saved in the window.\n"
                   + "\n".join(new) + "\n")
    return new
