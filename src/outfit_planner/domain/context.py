"""What a day is curated for: its weather, appointments and the recent history."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING

from outfit_planner.domain.wardrobe import ClothingItem, DressCode

if TYPE_CHECKING:
    from outfit_planner.domain.suggestion import DailySuggestion


@dataclass(frozen=True, slots=True)
class DailyWeather:
    min_temp_c: float
    max_temp_c: float
    precipitation_pct: int
    """Probability of precipitation, 0 to 100."""
    wind_kmh: float
    summary: str


@dataclass(frozen=True, slots=True)
class Appointment:
    title: str
    start: datetime
    end: datetime
    location: str | None = None
    dress_code: DressCode | None = None
    """Set when the source states it; otherwise the curator infers it."""


@dataclass(frozen=True, slots=True)
class CurationContext:
    """Everything a curator gets for one day.

    `weather` and `appointments` are None when their source was unavailable;
    an empty tuple of appointments means the day has none.
    """

    day: date
    wardrobe: tuple[ClothingItem, ...]
    """The active items."""
    weather: DailyWeather | None
    appointments: tuple[Appointment, ...] | None
    history: tuple[DailySuggestion, ...]
    """Recent days before `day`, most recent first."""
