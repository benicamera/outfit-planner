from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from enum import Enum, IntEnum
from typing import NewType

from outfit_planner.domain.errors import InvalidItem

ItemId = NewType("ItemId", str)
PhotoRef = NewType("PhotoRef", str)

MIN_WARMTH = 1
MAX_WARMTH = 5


class Category(Enum):
    TOP = "top"
    BOTTOM = "bottom"
    ONE_PIECE = "one-piece"
    OUTERWEAR = "outerwear"
    SHOES = "shoes"
    ACCESSORY = "accessory"


class DressCode(IntEnum):
    """Ordered from least to most strict, so the strictest of a day is the max."""

    SPORT = 0
    CASUAL = 1
    SMART_CASUAL = 2
    BUSINESS = 3
    FORMAL = 4


@dataclass(frozen=True)
class ItemDetails:
    """The part of an item the user edits."""

    name: str
    category: Category
    warmth: int
    dress_codes: frozenset[DressCode]
    colors: tuple[str, ...] = ()
    description: str = ""
    waterproof: bool = False

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise InvalidItem("an item needs a name")
        if not MIN_WARMTH <= self.warmth <= MAX_WARMTH:
            raise InvalidItem(f"warmth must be {MIN_WARMTH} to {MAX_WARMTH}, got {self.warmth}")
        if not self.dress_codes:
            raise InvalidItem("an item must suit at least one dress code")


@dataclass(frozen=True)
class ClothingItem:
    id: ItemId
    details: ItemDetails
    photo: PhotoRef
    revision: int = 1
    retired: bool = False

    @property
    def category(self) -> Category:
        return self.details.category

    def revise(self, details: ItemDetails, photo: PhotoRef | None = None) -> ClothingItem:
        return dataclasses.replace(
            self,
            details=details,
            photo=self.photo if photo is None else photo,
            revision=self.revision + 1,
        )

    def retire(self) -> ClothingItem:
        return dataclasses.replace(self, retired=True)
