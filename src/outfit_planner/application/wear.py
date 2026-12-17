from collections.abc import Iterable
from datetime import date

from outfit_planner.application.ports import SuggestionRepository, WardrobeRepository
from outfit_planner.domain.errors import DayNotFound, UnknownItem
from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.suggestion import DailySuggestion
from outfit_planner.domain.wardrobe import ItemId


class ChooseOutfit:
    """Records that the user wears one of the day's current three outfits."""

    def __init__(self, suggestions: SuggestionRepository) -> None:
        self._suggestions = suggestions

    def __call__(self, day: date, index: int) -> DailySuggestion:
        chosen = _load_day(self._suggestions, day).choose(index)
        self._suggestions.save(chosen)
        return chosen


class RecordWornOutfit:
    """Records an outfit the user wore that was not suggested. Retired items are allowed,
    because this records the past."""

    def __init__(self, suggestions: SuggestionRepository, wardrobe: WardrobeRepository) -> None:
        self._suggestions = suggestions
        self._wardrobe = wardrobe

    def __call__(self, day: date, item_ids: Iterable[ItemId]) -> DailySuggestion:
        suggestion = _load_day(self._suggestions, day)
        ids = list(item_ids)
        items = self._wardrobe.get_many(ids)
        missing = [i for i in ids if i not in items]
        if missing:
            raise UnknownItem(f"not in the wardrobe: {', '.join(missing)}")
        worn = suggestion.wear(Outfit.compose((items[i] for i in ids), allow_retired=True))
        self._suggestions.save(worn)
        return worn


def _load_day(suggestions: SuggestionRepository, day: date) -> DailySuggestion:
    suggestion = suggestions.get(day)
    if suggestion is None:
        raise DayNotFound(f"no suggestion for {day}")
    return suggestion
