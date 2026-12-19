from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from functools import cached_property
from typing import TYPE_CHECKING

from outfit_planner.domain.errors import InvalidWeather
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.wardrobe import ClothingItem, DressCode, ItemId

if TYPE_CHECKING:
    from outfit_planner.domain.suggestion import DailySuggestion


@dataclass(frozen=True)
class DailyWeather:
    min_temp_c: float
    max_temp_c: float
    precipitation_probability: int
    wind_speed_kmh: float
    summary: str = ""

    def __post_init__(self) -> None:
        if self.min_temp_c > self.max_temp_c:
            raise InvalidWeather("minimum temperature is above the maximum")
        if not 0 <= self.precipitation_probability <= 100:
            raise InvalidWeather("precipitation probability is a percentage")

    @property
    def mean_temp_c(self) -> float:
        return (self.min_temp_c + self.max_temp_c) / 2


@dataclass(frozen=True)
class Appointment:
    title: str
    start: datetime
    end: datetime
    location: str | None = None
    dress_code: DressCode | None = None


@dataclass(frozen=True)
class CurationContext:
    """Everything a curator gets for one day.

    `None` weather or appointments means the source was unavailable. `history` holds every
    saved day before `day`, because the wash cycles count wears from the first one.
    `offered` holds the outfits already offered on `day`, which a re-roll cannot offer again.
    """

    day: date
    wardrobe: tuple[ClothingItem, ...]
    weather: DailyWeather | None
    appointments: tuple[Appointment, ...] | None
    history: tuple[DailySuggestion, ...]
    offered: frozenset[Outfit] = frozenset()

    @cached_property
    def available(self) -> tuple[ClothingItem, ...]:
        """The active items that are not in the wash on `day`."""
        worn_on: defaultdict[ItemId, list[date]] = defaultdict(list)
        for past in self.history:
            for item_id in past.worn.item_ids if past.worn else ():
                worn_on[item_id].append(past.day)
        return tuple(
            item
            for item in self.wardrobe
            if not item.retired and not item.in_laundry(worn_on[item.id], self.day)
        )
