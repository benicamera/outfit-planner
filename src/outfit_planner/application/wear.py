from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date

from outfit_planner.application.ports import SuggestionRepository, WardrobeRepository
from outfit_planner.domain.errors import DayNotFound
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.suggestion import DailySuggestion
from outfit_planner.domain.wardrobe import ItemId


def _load(suggestions: SuggestionRepository, day: date) -> DailySuggestion:
    suggestion = suggestions.get(day)
    if suggestion is None:
        raise DayNotFound(str(day))
    return suggestion


@dataclass(frozen=True)
class ChooseOutfit:
    suggestions: SuggestionRepository

    def __call__(self, day: date, index: int) -> DailySuggestion:
        chosen = _load(self.suggestions, day).choose(index)
        self.suggestions.save(chosen)
        return chosen


@dataclass(frozen=True)
class UndoChoice:
    """Forgets what was worn on the day, chosen or recorded, so the day is unsettled again."""

    suggestions: SuggestionRepository

    def __call__(self, day: date) -> DailySuggestion:
        undone = _load(self.suggestions, day).undo_choice()
        self.suggestions.save(undone)
        return undone


@dataclass(frozen=True)
class RecordWornOutfit:
    """Records an outfit the user wore that was not suggested. Retired items are allowed."""

    suggestions: SuggestionRepository
    wardrobe: WardrobeRepository

    def __call__(self, day: date, item_ids: Collection[ItemId]) -> DailySuggestion:
        suggestion = _load(self.suggestions, day)
        outfit = Outfit.compose(self.wardrobe.get_many(item_ids))
        worn = suggestion.wear(outfit)
        self.suggestions.save(worn)
        return worn
