from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING

from outfit_planner.domain.errors import InvalidWeather
from outfit_planner.domain.wardrobe import ClothingItem, DressCode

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
    """Everything a curator gets for one day. `None` means the source was unavailable."""

    day: date
    wardrobe: tuple[ClothingItem, ...]
    weather: DailyWeather | None
    appointments: tuple[Appointment, ...] | None
    history: tuple[DailySuggestion, ...]
