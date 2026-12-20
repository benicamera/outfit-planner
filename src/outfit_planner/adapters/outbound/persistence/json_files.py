"""The wardrobe, the days, the renders and their costs as JSON files.

The wardrobe is one file, an object keyed by item id. Each day is its own file, named by
its date. Categories are stored by value and dress codes by lower-case name, dates and
times in ISO 8601. Every write replaces a whole file at once. A day file that does not
decode is moved aside with a warning, so one damaged day never blocks the others.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from collections.abc import Callable, Collection
from datetime import UTC, date, datetime
from pathlib import Path
from typing import cast

from outfit_planner.adapters.outbound.storage.files import write_atomically
from outfit_planner.application.ports import (
    Charge,
    FailureReason,
    RenderFailed,
    Rendering,
    RenderJob,
    RenderState,
)
from outfit_planner.domain.context import Appointment, DailyWeather
from outfit_planner.domain.errors import DomainError, ItemNotFound
from outfit_planner.domain.outfit import Outfit, OutfitKey
from outfit_planner.domain.suggestion import DailySuggestion, Round
from outfit_planner.domain.wardrobe import (
    Category,
    ClothingItem,
    DressCode,
    ItemDetails,
    ItemId,
    PhotoRef,
    WashCycle,
)

logger = logging.getLogger(__name__)

DAY_FILE = re.compile(r"\d{4}-\d{2}-\d{2}\.json")
LONG_AGO = datetime.min.replace(tzinfo=UTC)
"""When a render stored without its start time started: so long ago that it has timed out."""


class CorruptStore(Exception):
    """A stored file cannot be read or does not decode."""


class _Undecodable(CorruptStore):
    """A stored file was read but does not decode: it is empty, cut short or not a store."""


class JsonWardrobe:
    """Satisfies `WardrobeRepository`. A missing file is an empty wardrobe."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def active_items(self) -> list[ClothingItem]:
        return [item for item in self._load().values() if not item.retired]

    def retired_items(self) -> list[ClothingItem]:
        return [item for item in self._load().values() if item.retired]

    def get_many(self, ids: Collection[ItemId]) -> list[ClothingItem]:
        items = self._load()
        missing = [item_id for item_id in ids if item_id not in items]
        if missing:
            raise ItemNotFound(", ".join(missing))
        return [items[item_id] for item_id in ids]

    def save(self, item: ClothingItem) -> None:
        items = self._load() | {item.id: item}
        _write(self.path, {item_id: _encode_item(each) for item_id, each in items.items()})

    def _load(self) -> dict[ItemId, ClothingItem]:
        return _read(self.path, _decode_wardrobe) or {}


class JsonSuggestions:
    """Satisfies `SuggestionRepository` with one file per day, `<directory>/YYYY-MM-DD.json`."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def get(self, day: date) -> DailySuggestion | None:
        return _read_day(self.directory / f"{day.isoformat()}.json")

    def history_before(self, day: date) -> list[DailySuggestion]:
        """Reads only files named by a date, so a backup or a copy in the folder is ignored."""
        days = sorted(d for d in map(_day_of, self.directory.glob("*.json")) if d and d < day)
        stored = (self.get(each) for each in days)
        return [each for each in stored if each is not None]

    def save(self, suggestion: DailySuggestion) -> None:
        _write(self.directory / f"{suggestion.day.isoformat()}.json", _encode_day(suggestion))


class JsonRenders:
    """Satisfies `Renders`: one file, an object from image key to `{"job", "started",
    "attempts"}` for a render under way or `{"failed", "detail", "at", "attempts"}` for a
    failed one. A missing file is no render at all. A job stored as a bare string, as before
    renders had a start time, counts as started long ago; a render stored without its
    attempts counts as the first."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def all(self) -> dict[OutfitKey, RenderState]:
        return _read(self.path, _decode_renders) or {}

    def put(self, key: OutfitKey, state: RenderState) -> None:
        self._save(self.all() | {key: state})

    def remove(self, key: OutfitKey) -> None:
        renders = self.all()
        if renders.pop(key, None) is not None:
            self._save(renders)

    def _save(self, renders: dict[OutfitKey, RenderState]) -> None:
        _write(self.path, {key: _encode_render(state) for key, state in renders.items()})


class JsonCosts:
    """Satisfies `CostLedger`: one file, a list of `{"day", "at", "outfit", "credits"}`, oldest
    first. A missing file is no charge at all."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def charges_on(self, day: date) -> list[Charge]:
        return [charge for charge in self._load() if charge.day == day]

    def add(self, charge: Charge) -> None:
        _write(self.path, [_encode_charge(each) for each in [*self._load(), charge]])

    def _load(self) -> list[Charge]:
        return _read(self.path, lambda raw: [_decode_charge(each) for each in _list(raw)]) or []


def _encode_charge(charge: Charge) -> dict[str, object]:
    return {
        "day": charge.day.isoformat(),
        "at": charge.at.isoformat(),
        "outfit": charge.key,
        "credits": charge.credits,
    }


def _decode_charge(raw: object) -> Charge:
    fields = _object(raw)
    return Charge(
        day=_date(fields["day"]),
        at=_moment(fields["at"]),
        key=OutfitKey(_str(fields["outfit"])),
        credits=_optional(fields["credits"], _float),
    )


def _encode_render(state: RenderState) -> dict[str, object]:
    match state:
        case Rendering(job, started, attempts):
            return {"job": job, "started": started.isoformat(), "attempts": attempts}
        case RenderFailed(reason, detail, at, attempts):
            return {
                "failed": reason.value,
                "detail": detail,
                "at": at.isoformat(),
                "attempts": attempts,
            }


def _decode_renders(raw: object) -> dict[OutfitKey, RenderState]:
    return {OutfitKey(key): _decode_render(value) for key, value in _object(raw).items()}


def _decode_render(raw: object) -> RenderState:
    if isinstance(raw, str):
        return Rendering(RenderJob(raw), LONG_AGO)
    fields = _object(raw)
    attempts = _int(fields.get("attempts", 1))
    if "job" in fields:
        return Rendering(RenderJob(_str(fields["job"])), _moment(fields["started"]), attempts)
    return RenderFailed(
        FailureReason(_str(fields["failed"])),
        _str(fields["detail"]),
        _moment(fields["at"]),
        attempts,
    )


def _day_of(path: Path) -> date | None:
    """The date a day file is named by, or None for any other file."""
    if not DAY_FILE.fullmatch(path.name):
        return None
    try:
        return date.fromisoformat(path.stem)
    except ValueError:
        return None


def _read_day(path: Path) -> DailySuggestion | None:
    """The stored day, or None when there is none. A file that does not decode is moved to a
    name of its own beside it, which is not a day's name, so the day reads as never curated
    and the file is kept for the user to look at."""
    try:
        return _read(path, lambda raw: _decode_day(date.fromisoformat(path.stem), raw))
    except _Undecodable as error:
        handle, aside = tempfile.mkstemp(dir=path.parent, prefix=f"{path.name}.", suffix=".damaged")
        os.close(handle)
        path.replace(aside)
        logger.warning("%s; moved it to %s and went on without that day", error, aside)
        return None


def _read[T](path: Path, decode: Callable[[object], T]) -> T | None:
    """The decoded file, or None when there is no file."""
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise CorruptStore(f"cannot read {path}: {error.strerror}") from error
    try:
        return decode(json.loads(data))
    except (ValueError, KeyError, TypeError, RecursionError, DomainError) as error:
        raise _Undecodable(f"cannot read {path}: {error!r}") from error


def _write(path: Path, value: object) -> None:
    write_atomically(path, (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode())


def _encode_item(item: ClothingItem) -> dict[str, object]:
    details = item.details
    wash = details.wash
    return {
        "name": details.name,
        "category": details.category.value,
        "warmth": details.warmth,
        "dress_codes": [code.name.lower() for code in sorted(details.dress_codes)],
        "colors": list(details.colors),
        "description": details.description,
        "waterproof": details.waterproof,
        "wash": None if wash is None else {"wears": wash.wears, "days": wash.days},
        "photo": item.photo,
        "revision": item.revision,
        "retired": item.retired,
        "washed_on": None if item.washed_on is None else item.washed_on.isoformat(),
    }


def _decode_wardrobe(raw: object) -> dict[ItemId, ClothingItem]:
    return {ItemId(key): _decode_item(ItemId(key), value) for key, value in _object(raw).items()}


def _decode_item(item_id: ItemId, raw: object) -> ClothingItem:
    fields = _object(raw)
    return ClothingItem(
        id=item_id,
        details=ItemDetails(
            name=_str(fields["name"]),
            category=Category(_str(fields["category"])),
            warmth=_int(fields["warmth"]),
            dress_codes=frozenset(_dress_code(code) for code in _list(fields["dress_codes"])),
            colors=tuple(_str(color) for color in _list(fields["colors"])),
            description=_str(fields["description"]),
            waterproof=_bool(fields["waterproof"]),
            wash=_optional(fields["wash"], _decode_wash),
        ),
        photo=PhotoRef(_str(fields["photo"])),
        revision=_int(fields["revision"]),
        retired=_bool(fields["retired"]),
        washed_on=_optional(fields["washed_on"], _date),
    )


def _decode_wash(raw: object) -> WashCycle:
    fields = _object(raw)
    return WashCycle(wears=_int(fields["wears"]), days=_int(fields["days"]))


def _encode_day(day: DailySuggestion) -> dict[str, object]:
    weather, appointments = day.weather, day.appointments
    return {
        "rounds": _encode_rounds(day.rounds),
        "weather": None if weather is None else _encode_weather(weather),
        "appointments": None
        if appointments is None
        else [_encode_appointment(each) for each in appointments],
        "worn": None if day.worn is None else list(day.worn.item_ids),
        "withdrawn": _encode_rounds(day.withdrawn),
    }


def _decode_day(day: date, raw: object) -> DailySuggestion:
    fields = _object(raw)
    return DailySuggestion(
        day=day,
        rounds=_decode_rounds(fields["rounds"]),
        weather=_optional(fields["weather"], _decode_weather),
        appointments=_optional(
            fields["appointments"],
            lambda value: tuple(_decode_appointment(each) for each in _list(value)),
        ),
        worn=_optional(fields["worn"], _decode_outfit),
        withdrawn=_decode_rounds(fields.get("withdrawn", [])),
    )


def _encode_rounds(rounds: tuple[Round, ...]) -> list[list[list[ItemId]]]:
    return [[list(outfit.item_ids) for outfit in round_] for round_ in rounds]


def _decode_rounds(raw: object) -> tuple[Round, ...]:
    return tuple(_decode_round(each) for each in _list(raw))


def _decode_round(raw: object) -> Round:
    first, second, third = (_decode_outfit(each) for each in _list(raw))
    return (first, second, third)


def _decode_outfit(raw: object) -> Outfit:
    return Outfit(tuple(sorted(ItemId(_str(each)) for each in _list(raw))))


def _encode_weather(weather: DailyWeather) -> dict[str, object]:
    return {
        "min_temp_c": weather.min_temp_c,
        "max_temp_c": weather.max_temp_c,
        "precipitation_probability": weather.precipitation_probability,
        "wind_speed_kmh": weather.wind_speed_kmh,
        "summary": weather.summary,
    }


def _decode_weather(raw: object) -> DailyWeather:
    fields = _object(raw)
    return DailyWeather(
        min_temp_c=_float(fields["min_temp_c"]),
        max_temp_c=_float(fields["max_temp_c"]),
        precipitation_probability=_int(fields["precipitation_probability"]),
        wind_speed_kmh=_float(fields["wind_speed_kmh"]),
        summary=_str(fields["summary"]),
    )


def _encode_appointment(appointment: Appointment) -> dict[str, object]:
    code = appointment.dress_code
    return {
        "title": appointment.title,
        "start": appointment.start.isoformat(),
        "end": appointment.end.isoformat(),
        "location": appointment.location,
        "dress_code": None if code is None else code.name.lower(),
    }


def _decode_appointment(raw: object) -> Appointment:
    fields = _object(raw)
    return Appointment(
        title=_str(fields["title"]),
        start=datetime.fromisoformat(_str(fields["start"])),
        end=datetime.fromisoformat(_str(fields["end"])),
        location=_optional(fields["location"], _str),
        dress_code=_optional(fields["dress_code"], _dress_code),
    )


def _optional[T](raw: object, decode: Callable[[object], T]) -> T | None:
    return None if raw is None else decode(raw)


def _object(raw: object) -> dict[str, object]:
    if not isinstance(raw, dict):
        raise ValueError(f"expected an object, got {raw!r}")
    return cast(dict[str, object], raw)


def _list(raw: object) -> list[object]:
    if not isinstance(raw, list):
        raise ValueError(f"expected a list, got {raw!r}")
    return cast(list[object], raw)


def _str(raw: object) -> str:
    if not isinstance(raw, str):
        raise ValueError(f"expected a string, got {raw!r}")
    return raw


def _bool(raw: object) -> bool:
    if not isinstance(raw, bool):
        raise ValueError(f"expected true or false, got {raw!r}")
    return raw


def _int(raw: object) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError(f"expected a whole number, got {raw!r}")
    return raw


def _float(raw: object) -> float:
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        raise ValueError(f"expected a number, got {raw!r}")
    return float(raw)


def _date(raw: object) -> date:
    return date.fromisoformat(_str(raw))


def _moment(raw: object) -> datetime:
    moment = datetime.fromisoformat(_str(raw))
    if moment.tzinfo is None:
        raise ValueError(f"expected a time with its time zone, got {raw!r}")
    return moment


def _dress_code(raw: object) -> DressCode:
    return DressCode[_str(raw).upper()]
