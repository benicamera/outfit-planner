import logging
from datetime import date

from outfit_planner.application.ports import (
    AppointmentSource,
    OutfitCurator,
    SourceUnavailable,
    SuggestionRepository,
    WardrobeRepository,
    WeatherProvider,
)
from outfit_planner.domain.context import Appointment, CurationContext, DailyWeather
from outfit_planner.domain.suggestion import DailySuggestion

HISTORY_DAYS = 14
"""How many days before the curated day the curator sees as history."""

logger = logging.getLogger(__name__)


def build_context(
    day: date,
    weather: DailyWeather | None,
    appointments: tuple[Appointment, ...] | None,
    wardrobe: WardrobeRepository,
    suggestions: SuggestionRepository,
) -> CurationContext:
    return CurationContext(
        day=day,
        wardrobe=tuple(wardrobe.list_active()),
        weather=weather,
        appointments=appointments,
        history=tuple(suggestions.recent(before=day, days=HISTORY_DAYS)),
    )


class CurateDay:
    """Returns the day's suggestion, curating and saving it on the first call."""

    def __init__(
        self,
        wardrobe: WardrobeRepository,
        suggestions: SuggestionRepository,
        weather: WeatherProvider,
        appointments: AppointmentSource,
        curator: OutfitCurator,
    ) -> None:
        self._wardrobe = wardrobe
        self._suggestions = suggestions
        self._weather = weather
        self._appointments = appointments
        self._curator = curator

    def __call__(self, day: date) -> DailySuggestion:
        saved = self._suggestions.get(day)
        if saved is not None:
            return saved
        ctx = build_context(
            day,
            self._fetch_weather(day),
            self._fetch_appointments(day),
            self._wardrobe,
            self._suggestions,
        )
        suggestion = DailySuggestion.start(ctx, self._curator.candidates(ctx))
        self._suggestions.save(suggestion)
        return suggestion

    def _fetch_weather(self, day: date) -> DailyWeather | None:
        try:
            return self._weather.forecast(day)
        except SourceUnavailable:
            logger.warning("No weather for %s; curating without it", day, exc_info=True)
            return None

    def _fetch_appointments(self, day: date) -> tuple[Appointment, ...] | None:
        try:
            return tuple(self._appointments.appointments_on(day))
        except SourceUnavailable:
            logger.warning("No appointments for %s; curating without them", day, exc_info=True)
            return None
