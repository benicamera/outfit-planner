"""The user's clothing collection."""

from dataclasses import dataclass, replace
from enum import Enum, IntEnum
from typing import NewType

from outfit_planner.domain.errors import InvalidItem

ItemId = NewType("ItemId", str)
PhotoRef = NewType("PhotoRef", str)
"""The hash of a photo's bytes; the item photo store holds the bytes."""

MIN_WARMTH = 1
MAX_WARMTH = 5


class Category(Enum):
    TOP = "top"
    BOTTOM = "bottom"
    ONE_PIECE = "one_piece"
    OUTERWEAR = "outerwear"
    SHOES = "shoes"
    ACCESSORY = "accessory"


class DressCode(IntEnum):
    """Ordered by formality, so the strictest of several is the highest."""

    SPORT = 1
    CASUAL = 2
    SMART_CASUAL = 3
    BUSINESS = 4
    FORMAL = 5


def _check_warmth(warmth: int) -> None:
    if not MIN_WARMTH <= warmth <= MAX_WARMTH:
        raise InvalidItem(f"warmth must be {MIN_WARMTH} to {MAX_WARMTH}, got {warmth}")


@dataclass(frozen=True, slots=True)
class ItemDetails:
    """The fields of an item that the user describes when adding or revising it."""

    name: str
    description: str
    category: Category
    colors: tuple[str, ...]
    warmth: int
    waterproof: bool
    dress_codes: frozenset[DressCode]

    def __post_init__(self) -> None:
        _check_warmth(self.warmth)


@dataclass(frozen=True, slots=True)
class ClothingItem:
    id: ItemId
    revision: int
    name: str
    description: str
    category: Category
    colors: tuple[str, ...]
    warmth: int
    waterproof: bool
    dress_codes: frozenset[DressCode]
    photo: PhotoRef
    retired: bool = False

    def __post_init__(self) -> None:
        _check_warmth(self.warmth)

    @classmethod
    def create(cls, item_id: ItemId, details: ItemDetails, photo: PhotoRef) -> "ClothingItem":
        return cls._build(item_id, 1, details, photo, retired=False)

    @property
    def details(self) -> ItemDetails:
        return ItemDetails(
            name=self.name,
            description=self.description,
            category=self.category,
            colors=self.colors,
            warmth=self.warmth,
            waterproof=self.waterproof,
            dress_codes=self.dress_codes,
        )

    def revise(self, details: ItemDetails, photo: PhotoRef | None = None) -> "ClothingItem":
        """A new revision, so outfits with this item get a new key and a new image."""
        new_photo = self.photo if photo is None else photo
        return self._build(self.id, self.revision + 1, details, new_photo, retired=self.retired)

    def retire(self) -> "ClothingItem":
        """Keeps the revision: the item looks the same, so its past images still match."""
        return replace(self, retired=True)

    @classmethod
    def _build(
        cls,
        item_id: ItemId,
        revision: int,
        details: ItemDetails,
        photo: PhotoRef,
        *,
        retired: bool,
    ) -> "ClothingItem":
        return cls(
            id=item_id,
            revision=revision,
            name=details.name,
            description=details.description,
            category=details.category,
            colors=details.colors,
            warmth=details.warmth,
            waterproof=details.waterproof,
            dress_codes=details.dress_codes,
            photo=photo,
            retired=retired,
        )
