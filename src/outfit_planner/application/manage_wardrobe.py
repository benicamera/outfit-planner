"""Use cases: add, replace and remove clothing items."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from outfit_planner.application.errors import UnknownItem
from outfit_planner.application.ports import WardrobeRepository
from outfit_planner.domain.wardrobe import ClothingItem, ItemId


@dataclass
class ManageWardrobe:
    wardrobe: WardrobeRepository

    def list_items(self) -> Sequence[ClothingItem]:
        return self.wardrobe.list_items()

    def save_item(self, item: ClothingItem) -> None:
        """Add a new item, or replace the item with the same id."""
        self.wardrobe.save(item)

    def remove_item(self, item_id: ItemId) -> None:
        """Remove an item. Past choices keep its id, which taste learning then ignores."""
        if self.wardrobe.get(item_id) is None:
            raise UnknownItem(f"no clothing item with id {item_id!r}")
        self.wardrobe.remove(item_id)
