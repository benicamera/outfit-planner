from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from datetime import date

from outfit_planner.application.curate_day import load_context, refuse_past
from outfit_planner.application.ports import (
    Clock,
    OutfitCurator,
    SuggestionRepository,
    WardrobeRepository,
)
from outfit_planner.domain.errors import DayNotFound
from outfit_planner.domain.suggestion import DailySuggestion


@dataclass(frozen=True)
class RerollDay:
    """Offers up to three new outfits, in the weather and appointments the day was curated
    for. A day that is over gets none."""

    wardrobe: WardrobeRepository
    suggestions: SuggestionRepository
    curator: OutfitCurator
    clock: Clock

    def __call__(self, day: date) -> DailySuggestion:
        suggestion = self.suggestions.get(day)
        if suggestion is None:
            raise DayNotFound(str(day))
        refuse_past(self.clock, day)
        ctx = dataclasses.replace(
            load_context(
                self.wardrobe, self.suggestions, day, suggestion.weather, suggestion.appointments
            ),
            offered=suggestion.offered,
        )
        rerolled = suggestion.reroll(ctx, self.curator.candidates(ctx))
        self.suggestions.save(rerolled)
        return rerolled


@dataclass(frozen=True)
class UndoReroll:
    """Brings back the outfits shown before the last re-roll. The outfits it takes back stay
    offered, so the next re-roll draws past them."""

    suggestions: SuggestionRepository

    def __call__(self, day: date) -> DailySuggestion:
        suggestion = self.suggestions.get(day)
        if suggestion is None:
            raise DayNotFound(str(day))
        undone = suggestion.undo_reroll()
        self.suggestions.save(undone)
        return undone
