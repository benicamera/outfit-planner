from datetime import date

from outfit_planner.application.curate_day import build_context
from outfit_planner.application.ports import (
    OutfitCurator,
    SuggestionRepository,
    WardrobeRepository,
)
from outfit_planner.domain.errors import DayNotFound
from outfit_planner.domain.suggestion import DailySuggestion


class RerollDay:
    """Offers three new outfits for a day, curated for the day's saved weather and
    appointments so that every round of the day shares one context."""

    def __init__(
        self,
        wardrobe: WardrobeRepository,
        suggestions: SuggestionRepository,
        curator: OutfitCurator,
    ) -> None:
        self._wardrobe = wardrobe
        self._suggestions = suggestions
        self._curator = curator

    def __call__(self, day: date) -> DailySuggestion:
        current = self._suggestions.get(day)
        if current is None:
            raise DayNotFound(f"no suggestion for {day}")
        ctx = build_context(
            day, current.weather, current.appointments, self._wardrobe, self._suggestions
        )
        rerolled = current.reroll(ctx, self._curator.candidates(ctx))
        self._suggestions.save(rerolled)
        return rerolled
