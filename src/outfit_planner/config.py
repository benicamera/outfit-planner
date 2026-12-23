"""The user's settings file, in JSON. The file is external data, so it is parsed here.

The file holds one object per section, and each section may be left out. The `curation`
section holds any of the fields of `CurationSettings`. A missing field keeps its default.
`dress_code_keywords` maps a dress code name such as `smart_casual` to its keywords. When
the file has it, it replaces the whole default table, so a code it leaves out has no
keywords. The `location` section places the user for the weather and the date of today:
`{"latitude": 52.52, "longitude": 13.41, "timezone": "Europe/Berlin"}`. The `imaging`
section holds any of the fields of `BflSettings`, the image generator's endpoint, model,
output size and format, prompt upsampling, timeouts, `try_on` (draw the outfit on the user's
photo with FLUX virtual try-on, on by default) and `scenes` (one scene per dress code,
plus `none` for a day without appointments; a scene left out keeps its default) and
`prompt_template`, the prompt sent to the model with the placeholders `{wearer}`, `{scene}`,
`{items}` (required) and `{keep_person}`. The template may be one text or, easier to edit, a
list of lines, which are joined with line breaks; it is saved as a list of lines. The BFL
API key and the calendar feed URL are secrets and never go in this file.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from outfit_planner.adapters.outbound.imaging.bfl_flux import BflSettings
from outfit_planner.adapters.outbound.storage.files import write_atomically
from outfit_planner.domain.curation import DEFAULT_SETTINGS, CurationSettings
from outfit_planner.domain.errors import InvalidSettings
from outfit_planner.domain.wardrobe import DressCode

CURATION = "curation"
LOCATION = "location"
IMAGING = "imaging"
SCENES = "scenes"
PROMPT_TEMPLATE = "prompt_template"
KEYWORDS = "dress_code_keywords"


@dataclass(frozen=True)
class Location:
    """Where the user is: the weather is forecast there, and today is its date."""

    latitude: float
    longitude: float
    timezone: str

    def __post_init__(self) -> None:
        if not -90 <= self.latitude <= 90:
            raise InvalidSettings(f"latitude must be -90 to 90, got {self.latitude}")
        if not -180 <= self.longitude <= 180:
            raise InvalidSettings(f"longitude must be -180 to 180, got {self.longitude}")
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise InvalidSettings(f"unknown time zone: {self.timezone!r}") from None


@dataclass(frozen=True)
class Settings:
    curation: CurationSettings = DEFAULT_SETTINGS
    location: Location | None = None
    imaging: BflSettings = field(default_factory=BflSettings)


def load_settings(path: Path) -> Settings:
    try:
        raw: object = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise InvalidSettings(f"cannot read {path}: {error.strerror}") from error
    except (ValueError, RecursionError) as error:
        raise InvalidSettings(f"{path} is not valid JSON: {error}") from error
    return parse_settings(raw)


def save_settings(path: Path, settings: Settings) -> None:
    """Writes the whole file at once, readable by the user only, since it places their home."""
    text = json.dumps(dump_settings(settings), indent=2, ensure_ascii=False) + "\n"
    write_atomically(path, text.encode())


def parse_settings(raw: object) -> Settings:
    sections = _object(raw, "the settings file")
    unknown = sorted(sections.keys() - {CURATION, LOCATION, IMAGING})
    if unknown:
        raise InvalidSettings(f"unknown settings sections: {', '.join(unknown)}")
    location = sections.get(LOCATION)
    return Settings(
        curation=_curation(sections.get(CURATION, {})),
        location=None if location is None else _location(location),
        imaging=_imaging(sections.get(IMAGING, {})),
    )


def dump_settings(settings: Settings) -> dict[str, object]:
    curation = settings.curation
    section: dict[str, object] = {
        field.name: getattr(curation, field.name)
        for field in fields(CurationSettings)
        if field.name != KEYWORDS
    }
    section[KEYWORDS] = {
        code.name.lower(): list(words) for code, words in curation.dress_code_keywords.items()
    }
    imaging = {each.name: getattr(settings.imaging, each.name) for each in fields(BflSettings)}
    imaging[SCENES] = dict(settings.imaging.scenes)
    imaging[PROMPT_TEMPLATE] = settings.imaging.prompt_template.split("\n")
    dumped: dict[str, object] = {CURATION: section, IMAGING: imaging}
    if settings.location is not None:
        dumped[LOCATION] = asdict(settings.location)
    return dumped


def _curation(value: object) -> CurationSettings:
    section = _object(value, CURATION)
    known = {field.name for field in fields(CurationSettings)}
    unknown = sorted(section.keys() - known)
    if unknown:
        raise InvalidSettings(f"unknown {CURATION} settings: {', '.join(unknown)}")
    values: dict[str, object] = {}
    for name, value in section.items():
        values[name] = _keywords(value) if name == KEYWORDS else _setting(name, value)
    return CurationSettings(**values)  # pyright: ignore[reportArgumentType]


def _imaging(value: object) -> BflSettings:
    section = _object(value, IMAGING)
    defaults = BflSettings()
    known = {each.name for each in fields(BflSettings)}
    unknown = sorted(section.keys() - known)
    if unknown:
        raise InvalidSettings(f"unknown {IMAGING} settings: {', '.join(unknown)}")
    values: dict[str, object] = {}
    for name, value in section.items():
        default = getattr(defaults, name)
        if name == SCENES:
            values[name] = _scenes(value)
        elif name == PROMPT_TEMPLATE:
            values[name] = _prompt_template(value)
        elif isinstance(default, bool):
            if not isinstance(value, bool):
                raise InvalidSettings(f"{IMAGING}.{name} must be true or false")
            values[name] = value
        elif isinstance(default, str):
            if not isinstance(value, str):
                raise InvalidSettings(f"{IMAGING}.{name} must be text")
            values[name] = value
        elif isinstance(default, int):
            number = _number(f"{IMAGING}.{name}", value)
            if not isinstance(number, int):
                raise InvalidSettings(f"{IMAGING}.{name} must be a whole number")
            values[name] = number
        else:
            values[name] = float(_number(f"{IMAGING}.{name}", value))
    return BflSettings(**values)  # pyright: ignore[reportArgumentType]


def _scenes(value: object) -> dict[str, str]:
    scenes = _object(value, f"{IMAGING}.{SCENES}")
    if not all(isinstance(text, str) for text in scenes.values()):
        raise InvalidSettings(f"{IMAGING}.{SCENES} must map each name to a text")
    return cast(dict[str, str], scenes)


def _prompt_template(value: object) -> str:
    """One text, or a list of lines joined with line breaks."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        lines = cast(list[object], value)
        if all(isinstance(line, str) for line in lines):
            return "\n".join(cast(list[str], lines))
    raise InvalidSettings(f"{IMAGING}.{PROMPT_TEMPLATE} must be a text or a list of lines")


def _location(value: object) -> Location:
    section = _object(value, LOCATION)
    names = {field.name for field in fields(Location)}
    if section.keys() != names:
        raise InvalidSettings(f"{LOCATION} needs exactly {', '.join(sorted(names))}")
    timezone = section["timezone"]
    if not isinstance(timezone, str):
        raise InvalidSettings("timezone must be a name such as Europe/Berlin")
    return Location(
        latitude=float(_number("latitude", section["latitude"])),
        longitude=float(_number("longitude", section["longitude"])),
        timezone=timezone,
    )


def _object(value: object, where: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise InvalidSettings(f"{where} must be a JSON object")
    return cast(dict[str, object], value)


def _number(name: str, value: object) -> int | float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise InvalidSettings(f"{name} must be a number")
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        raise InvalidSettings(f"{name} must be a finite number")
    return value


def _setting(name: str, value: object) -> int | float:
    """A number of the curation section, whole where the default is whole."""
    number = _number(name, value)
    if not isinstance(getattr(DEFAULT_SETTINGS, name), int):
        return float(number)
    if not isinstance(number, int):
        raise InvalidSettings(f"{name} must be a whole number")
    return number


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
