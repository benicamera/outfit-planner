"""Use cases that edit the clothing collection. An item is stored after its photo, so a
failure leaves at most an unused photo, never an item without one."""

from uuid import uuid4

from outfit_planner.application.ports import Image, ItemPhotoStore, WardrobeRepository
from outfit_planner.domain.errors import UnknownItem
from outfit_planner.domain.wardrobe import ClothingItem, ItemDetails, ItemId


class AddItem:
    def __init__(self, wardrobe: WardrobeRepository, photos: ItemPhotoStore) -> None:
        self._wardrobe = wardrobe
        self._photos = photos

    def __call__(self, details: ItemDetails, photo: Image) -> ClothingItem:
        item = ClothingItem.create(ItemId(str(uuid4())), details, self._photos.put(photo))
        self._wardrobe.save(item)
        return item


class ReviseItem:
    """Replaces an item's details, and its photo when one is given, as a new revision."""

    def __init__(self, wardrobe: WardrobeRepository, photos: ItemPhotoStore) -> None:
        self._wardrobe = wardrobe
        self._photos = photos

    def __call__(
        self, item_id: ItemId, details: ItemDetails, photo: Image | None = None
    ) -> ClothingItem:
        item = _load_item(self._wardrobe, item_id)
        new_photo = None if photo is None else self._photos.put(photo)
        revised = item.revise(details, new_photo)
        self._wardrobe.save(revised)
        return revised


class RetireItem:
    """Removes an item from future suggestions; past days keep referring to it."""

    def __init__(self, wardrobe: WardrobeRepository) -> None:
        self._wardrobe = wardrobe

    def __call__(self, item_id: ItemId) -> ClothingItem:
        retired = _load_item(self._wardrobe, item_id).retire()
        self._wardrobe.save(retired)
        return retired


def _load_item(wardrobe: WardrobeRepository, item_id: ItemId) -> ClothingItem:
    item = wardrobe.get_many([item_id]).get(item_id)
    if item is None:
        raise UnknownItem(f"not in the wardrobe: {item_id}")
    return item
