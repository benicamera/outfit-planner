from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from outfit_planner.application.curate_day import load_context
from outfit_planner.application.ports import (
    OutfitCurator,
    SuggestionRepository,
    WardrobeRepository,
)
from outfit_planner.domain.errors import DayNotFound
from outfit_planner.domain.suggestion import DailySuggestion


@dataclass(frozen=True)
class RerollDay:
    """Offers three new outfits, in the weather and appointments the day was curated for."""

    wardrobe: WardrobeRepository
    suggestions: SuggestionRepository
    curator: OutfitCurator

    def __call__(self, day: date) -> DailySuggestion:
        suggestion = self.suggestions.get(day)
        if suggestion is None:
            raise DayNotFound(str(day))
        ctx = load_context(
            self.wardrobe, self.suggestions, day, suggestion.weather, suggestion.appointments
        )
        rerolled = suggestion.reroll(ctx, self.curator.candidates(ctx))
        self.suggestions.save(rerolled)
        return rerolled
