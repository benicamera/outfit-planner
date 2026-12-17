"""Use case: record which of the day's suggestions the user picked."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from outfit_planner.application.errors import NoSuggestionsForDay, UnknownSuggestion
from outfit_planner.application.ports import OutfitHistoryRepository, SuggestionRepository
from outfit_planner.domain.history import ChosenOutfit
from outfit_planner.domain.outfit import OutfitKey


@dataclass
class ChooseOutfit:
    suggestions: SuggestionRepository
    history: OutfitHistoryRepository

    def execute(self, day: date, outfit: OutfitKey) -> ChosenOutfit:
        """Choose one of ``day``'s suggestions; choosing again replaces the earlier choice."""
        daily = self.suggestions.get(day)
        if daily is None:
            raise NoSuggestionsForDay(f"there are no suggestions for {day.isoformat()}")
        suggestion = daily.find(outfit)
        if suggestion is None:
            raise UnknownSuggestion(f"{outfit!r} is not one of the suggestions for {day}")
        chosen = ChosenOutfit(day=day, item_ids=suggestion.outfit.item_ids)
        self.history.record(chosen)
        return chosen
