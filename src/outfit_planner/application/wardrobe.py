from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date

from outfit_planner.application.ports import (
    Image,
    ItemPhotoStore,
    UserPhotoStore,
    WardrobeRepository,
)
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
