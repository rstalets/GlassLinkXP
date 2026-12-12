"""Every file a user edits by hand loads the same with a UTF-8 byte-order mark.

Measured on Windows: a profile written by PowerShell 5.1's
``Set-Content -Encoding utf8`` starts with EF BB BF, and tomllib rejected it as
``Invalid statement (at line 1, column 1)`` -- so the profile was not loaded at
all, with an error that says nothing about why. Notepad, older editors and
PowerShell all still write the mark, so each reader takes it or leaves it.
"""

from pathlib import Path

from glasslinkxp.config import load_config
from glasslinkxp.ocr import LabelVocabulary
from glasslinkxp.profiles import load_default, load_profile

BOM = "﻿"

SRC = Path(__file__).resolve().parents[1] / "src"


def with_and_without(tmp_path: Path, name: str, text: str) -> tuple[Path, Path]:
    plain = tmp_path / "plain" / name
    marked = tmp_path / "marked" / name
    for path, body in ((plain, text), (marked, BOM + text)):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    assert marked.read_bytes()[:3] == b"\xef\xbb\xbf"
    return plain, marked


def test_a_profile_with_a_bom_loads(tmp_path):
    text = (SRC / "profiles" / "sr22.toml").read_text(encoding="utf-8")
    plain, marked = with_and_without(tmp_path, "sr22.toml", text)
    assert load_profile(marked).screens == load_profile(plain).screens


def test_the_default_profile_with_a_bom_loads(tmp_path):
    text = (SRC / "profiles" / "default.toml").read_text(encoding="utf-8")
    plain, marked = with_and_without(tmp_path, "default.toml", text)
    assert load_default(marked.parent).screens == load_default(plain.parent).screens != ()


def test_config_toml_with_a_bom_loads(tmp_path):
    text = (SRC / "config.example.toml").read_text(encoding="utf-8")
    plain, marked = with_and_without(tmp_path, "config.toml", text)
    marked_config, plain_config = load_config(marked), load_config(plain)
    assert marked_config.color == plain_config.color
    assert marked_config.publish == plain_config.publish
    assert marked_config.window_management == plain_config.window_management


def test_labels_txt_with_a_bom_keeps_its_first_label(tmp_path):
    """Read as plain UTF-8 the mark glues itself to the first label, which then
    never matches anything."""
    text = (SRC / "glasslinkxp" / "labels.txt").read_text(encoding="utf-8")
    plain, marked = with_and_without(tmp_path, "labels.txt", text)
    assert LabelVocabulary.from_file(marked).labels == LabelVocabulary.from_file(plain).labels
    assert not any(BOM in label for label in LabelVocabulary.from_file(marked).labels)
