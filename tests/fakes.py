"""In-memory implementations of every outbound port."""

from __future__ import annotations

import hashlib
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta

from outfit_planner.application.ports import Image, SourceUnavailable
from outfit_planner.domain.context import Appointment, CurationContext, DailyWeather
from outfit_planner.domain.errors import ItemNotFound
from outfit_planner.domain.suggestion import Candidate, DailySuggestion
from outfit_planner.domain.wardrobe import ClothingItem, ItemId, PhotoRef


class InMemoryWardrobe:
    def __init__(self, items: Iterable[ClothingItem] = ()) -> None:
        self.items = {item.id: item for item in items}

    def active_items(self) -> list[ClothingItem]:
        return [item for item in self.items.values() if not item.retired]

    def get_many(self, ids: Collection[ItemId]) -> list[ClothingItem]:
        missing = [item_id for item_id in ids if item_id not in self.items]
        if missing:
            raise ItemNotFound(", ".join(missing))
        return [self.items[item_id] for item_id in ids]

    def save(self, item: ClothingItem) -> None:
        self.items[item.id] = item


class InMemorySuggestions:
    def __init__(self) -> None:
        self.days: dict[date, DailySuggestion] = {}

    def get(self, day: date) -> DailySuggestion | None:
        return self.days.get(day)

    def recent_before(self, day: date, days: int) -> list[DailySuggestion]:
        start = day - timedelta(days=days)
        return [self.days[d] for d in sorted(self.days) if start <= d < day]

    def save(self, suggestion: DailySuggestion) -> None:
        self.days[suggestion.day] = suggestion


@dataclass
class StaticWeather:
    weather: DailyWeather | None
    calls: int = 0

    def forecast(self, day: date) -> DailyWeather:
        self.calls += 1
        if self.weather is None:
            raise SourceUnavailable("weather")
        return self.weather


@dataclass
class StaticAppointments:
    appointments: list[Appointment] | None = field(default_factory=list[Appointment])

    def appointments_on(self, day: date) -> list[Appointment]:
        if self.appointments is None:
            raise SourceUnavailable("calendar")
        return self.appointments


@dataclass
class ScriptedCurator:
    """Proposes a fixed list of candidates and records the contexts it was given."""

    proposals: list[Candidate]
    seen: list[CurationContext] = field(default_factory=list[CurationContext])

    def candidates(self, ctx: CurationContext) -> Iterable[Candidate]:
        self.seen.append(ctx)
        return list(self.proposals)


class InMemoryPhotoStore:
    def __init__(self) -> None:
        self.photos: dict[PhotoRef, Image] = {}

    def put(self, photo: Image) -> PhotoRef:
        ref = PhotoRef(hashlib.sha256(photo.data).hexdigest())
        self.photos[ref] = photo
        return ref

    def get(self, ref: PhotoRef) -> Image:
        return self.photos[ref]


@dataclass
class FixedClock:
    day: date

    def today(self) -> date:
        return self.day
