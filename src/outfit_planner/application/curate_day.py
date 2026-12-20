from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from outfit_planner.application.ports import (
    AppointmentSource,
    Clock,
    OutfitCurator,
    SourceUnavailable,
    SuggestionRepository,
    WardrobeRepository,
    WeatherProvider,
)
from outfit_planner.domain.context import Appointment, CurationContext, DailyWeather
from outfit_planner.domain.errors import PastDay
from outfit_planner.domain.suggestion import DailySuggestion


def load_context(
    wardrobe: WardrobeRepository,
    suggestions: SuggestionRepository,
    day: date,
    weather: DailyWeather | None,
    appointments: tuple[Appointment, ...] | None,
) -> CurationContext:
    return CurationContext(
        day=day,
        wardrobe=tuple(wardrobe.active_items()),
        weather=weather,
        appointments=appointments,
        history=tuple(suggestions.history_before(day)),
    )


def refuse_past(clock: Clock, day: date) -> None:
    """New outfits are for today and the days ahead: a day that is over keeps what it has."""
    if day < clock.today():
        raise PastDay(f"{day} is in the past, so it gets no new outfits")


@dataclass(frozen=True)
class CurateDay:
    """The day's saved outfits or, for today or a later day that has none, its first round."""

    wardrobe: WardrobeRepository
    suggestions: SuggestionRepository
    weather: WeatherProvider
    appointments: AppointmentSource
    curator: OutfitCurator
    clock: Clock

    def __call__(self, day: date) -> DailySuggestion:
        existing = self.suggestions.get(day)
        if existing is not None:
            return existing
        refuse_past(self.clock, day)
        ctx = load_context(
            self.wardrobe, self.suggestions, day, self._weather(day), self._appointments(day)
        )
        suggestion = DailySuggestion.start(ctx, self.curator.candidates(ctx))
        self.suggestions.save(suggestion)
        return suggestion

    def _weather(self, day: date) -> DailyWeather | None:
        try:
            return self.weather.forecast(day)
        except SourceUnavailable:
            return None

    def _appointments(self, day: date) -> tuple[Appointment, ...] | None:
        try:
            return tuple(self.appointments.appointments_on(day))
        except SourceUnavailable:
            return None
