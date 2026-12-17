"""The day's weather as the curation needs it."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from outfit_planner.domain.errors import DomainError

RAIN_PROBABILITY_THRESHOLD = 0.5
_CALM_WIND_KPH = 10.0
_WIND_CHILL_PER_KPH = 0.1
_MAX_WIND_CHILL = 5.0


@dataclass(frozen=True)
class DailyWeather:
    day: date
    min_temp_c: float
    max_temp_c: float
    precipitation_probability: float
    wind_speed_kph: float = 0.0

    def __post_init__(self) -> None:
        if self.min_temp_c > self.max_temp_c:
            raise DomainError("minimum temperature is above the maximum")
        if not 0.0 <= self.precipitation_probability <= 1.0:
            raise DomainError("precipitation probability must be between 0 and 1")
        if self.wind_speed_kph < 0:
            raise DomainError("wind speed cannot be negative")

    @property
    def is_rainy(self) -> bool:
        return self.precipitation_probability >= RAIN_PROBABILITY_THRESHOLD

    @property
    def felt_temperature_c(self) -> float:
        """Daily mean temperature, lowered by a simple wind-chill term."""
        mean = (self.min_temp_c + self.max_temp_c) / 2
        chill = max(0.0, self.wind_speed_kph - _CALM_WIND_KPH) * _WIND_CHILL_PER_KPH
        return mean - min(chill, _MAX_WIND_CHILL)
