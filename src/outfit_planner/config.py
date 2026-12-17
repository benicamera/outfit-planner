"""The user's settings file, in JSON. The file is external data, so it is parsed here.

The file holds one object per section. The `curation` section holds any of the fields of
`CurationSettings`. A missing field keeps its default. `dress_code_keywords` maps a dress
code name such as `smart_casual` to its keywords. When the file has it, it replaces the
whole default table, so a code it leaves out has no keywords.
"""

from __future__ import annotations

import json
from dataclasses import fields
from pathlib import Path
from typing import cast

from outfit_planner.domain.curation import DEFAULT_SETTINGS, CurationSettings
from outfit_planner.domain.errors import InvalidSettings
from outfit_planner.domain.wardrobe import DressCode

CURATION = "curation"
KEYWORDS = "dress_code_keywords"


def load_settings(path: Path) -> CurationSettings:
    try:
        raw: object = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise InvalidSettings(f"{path} is not valid JSON: {error}") from error
    return parse_settings(raw)


def save_settings(path: Path, settings: CurationSettings) -> None:
    """Writes the whole file to a temporary file first, so a crash never leaves half of it."""
    text = json.dumps(dump_settings(settings), indent=2, ensure_ascii=False) + "\n"
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def parse_settings(raw: object) -> CurationSettings:
    section = _object(_object(raw, "the settings file").get(CURATION, {}), CURATION)
    known = {field.name for field in fields(CurationSettings)}
    unknown = sorted(section.keys() - known)
    if unknown:
        raise InvalidSettings(f"unknown {CURATION} settings: {', '.join(unknown)}")
    values: dict[str, object] = {}
    for name, value in section.items():
        values[name] = _keywords(value) if name == KEYWORDS else _number(name, value)
    return CurationSettings(**values)  # pyright: ignore[reportArgumentType]


def dump_settings(settings: CurationSettings) -> dict[str, object]:
    section: dict[str, object] = {
        field.name: getattr(settings, field.name)
        for field in fields(CurationSettings)
        if field.name != KEYWORDS
    }
    section[KEYWORDS] = {
        code.name.lower(): list(words) for code, words in settings.dress_code_keywords.items()
    }
    return {CURATION: section}


def _object(value: object, where: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise InvalidSettings(f"{where} must be a JSON object")
    return cast(dict[str, object], value)


def _number(name: str, value: object) -> int | float:
    wants_int = isinstance(getattr(DEFAULT_SETTINGS, name), int)
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise InvalidSettings(f"{name} must be a number")
    if wants_int and not isinstance(value, int):
        raise InvalidSettings(f"{name} must be a whole number")
    return value if wants_int else float(value)


def _keywords(value: object) -> dict[DressCode, tuple[str, ...]]:
    keywords: dict[DressCode, tuple[str, ...]] = {}
    for name, words in _object(value, KEYWORDS).items():
        try:
            code = DressCode[name.upper()]
        except KeyError:
            raise InvalidSettings(f"unknown dress code in {KEYWORDS}: {name}") from None
        if not isinstance(words, list):
            raise InvalidSettings(f"{KEYWORDS}.{name} must be a list of words")
        listed = cast(list[object], words)
        if not all(isinstance(word, str) for word in listed):
            raise InvalidSettings(f"{KEYWORDS}.{name} must be a list of words")
        keywords[code] = tuple(cast(list[str], listed))
    return keywords
