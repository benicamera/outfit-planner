from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from outfit_planner.application.ports import (
    Image,
    ItemPhotoStore,
    SuggestionRepository,
    UserPhotoStore,
    WardrobeRepository,
)
from outfit_planner.domain.context import CurationContext
from outfit_planner.domain.suggestion import DailySuggestion
from outfit_planner.domain.wardrobe import Category, ClothingItem, ItemDetails, ItemId, PhotoRef

CATEGORY_ORDER = {category: rank for rank, category in enumerate(Category)}


def item_order(item: ClothingItem) -> tuple[int, str]:
    """The order a UI lists items in: by category as `Category` lists them, then by name."""
    return (CATEGORY_ORDER[item.category], item.details.name)


@dataclass(frozen=True)
class AddItem:
    wardrobe: WardrobeRepository
    photos: ItemPhotoStore

    def __call__(self, details: ItemDetails, photo: Image) -> ClothingItem:
        item = ClothingItem(ItemId(uuid.uuid4().hex), details, self.photos.put(photo))
        self.wardrobe.save(item)
        return item


@dataclass(frozen=True)
class ReviseItem:
    wardrobe: WardrobeRepository
    photos: ItemPhotoStore

    def __call__(
        self, item_id: ItemId, details: ItemDetails, photo: Image | None = None
    ) -> ClothingItem:
        [item] = self.wardrobe.get_many([item_id])
        new_photo = None if photo is None else self.photos.put(photo)
        revised = item.revise(details, new_photo)
        self.wardrobe.save(revised)
        return revised


@dataclass(frozen=True)
class RetireItem:
    wardrobe: WardrobeRepository

    def __call__(self, item_id: ItemId) -> ClothingItem:
        [item] = self.wardrobe.get_many([item_id])
        retired = item.retire()
        self.wardrobe.save(retired)
        return retired


@dataclass(frozen=True)
class UnretireItem:
    """Brings a retired item back, so it can be suggested again."""

    wardrobe: WardrobeRepository

    def __call__(self, item_id: ItemId) -> ClothingItem:
        [item] = self.wardrobe.get_many([item_id])
        restored = item.unretire()
        self.wardrobe.save(restored)
        return restored


@dataclass(frozen=True)
class WashItem:
    """Washes an item by hand: it is in the wash from `day` for its cycle's days."""

    wardrobe: WardrobeRepository

    def __call__(self, item_id: ItemId, day: date) -> ClothingItem:
        [item] = self.wardrobe.get_many([item_id])
        washed = item.wash(day)
        self.wardrobe.save(washed)
        return washed


@dataclass(frozen=True)
class SetUserPhoto:
    """Sets the photo of the user that outfit images show wearing each outfit."""

    store: UserPhotoStore

    def __call__(self, photo: Image) -> PhotoRef:
        return self.store.put(photo)


@dataclass(frozen=True)
class WardrobeEntry:
    """An active item and, when it is in the wash on the day asked, the last day it is."""

    item: ClothingItem
    in_wash_until: date | None


@dataclass(frozen=True)
class GetWardrobeView:
    """The active items in `item_order`, each with the last day it is in the wash. That day
    is found by asking the domain which items are available on each day from `day` on, as
    the curator would see them, so the wash rules live in one place."""

    wardrobe: WardrobeRepository
    suggestions: SuggestionRepository

    def __call__(self, day: date) -> list[WardrobeEntry]:
        items = tuple(sorted(self.wardrobe.active_items(), key=item_order))
        every_day = self.suggestions.history_before(date.max)
        until = _in_wash_until(items, every_day, day)
        return [WardrobeEntry(item, until.get(item.id)) for item in items]


def _in_wash_until(
    items: tuple[ClothingItem, ...], every_day: Sequence[DailySuggestion], day: date
) -> dict[ItemId, date]:
    def in_wash(on: date) -> set[ItemId]:
        history = tuple(each for each in every_day if each.day < on)
        available = CurationContext(on, items, None, None, history).available
        return {item.id for item in items} - {item.id for item in available}

    until: dict[ItemId, date] = {}
    washing = in_wash(day)
    while washing:
        until |= dict.fromkeys(washing, day)
        day += timedelta(days=1)
        washing &= in_wash(day)
    return until
