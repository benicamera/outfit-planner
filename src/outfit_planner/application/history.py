"""The days before a date, as a UI lists them: each with what was worn on it."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from outfit_planner.application.ports import SuggestionRepository, WardrobeRepository
from outfit_planner.application.wardrobe import item_order
from outfit_planner.domain.wardrobe import ClothingItem


@dataclass(frozen=True)
class HistoryEntry:
    """A saved day and the items worn on it in `item_order`, or None when nothing was."""

    day: date
    worn: list[ClothingItem] | None


@dataclass(frozen=True)
class GetHistory:
    suggestions: SuggestionRepository
    wardrobe: WardrobeRepository

    def __call__(self, before: date) -> list[HistoryEntry]:
        """Every saved day before `before`, the latest first. Retired items still show."""
        days = self.suggestions.history_before(before)
        worn = {item_id for each in days if each.worn for item_id in each.worn.item_ids}
        by_id = {item.id: item for item in self.wardrobe.get_many(worn)}
        return [
            HistoryEntry(
                each.day,
                None
                if each.worn is None
                else sorted((by_id[item_id] for item_id in each.worn.item_ids), key=item_order),
            )
            for each in reversed(days)
        ]
