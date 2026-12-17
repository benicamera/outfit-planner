"""The clothing collection: items and their attributes."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, IntEnum
from typing import NewType

from outfit_planner.domain.errors import InvalidClothingItem

ItemId = NewType("ItemId", str)

MIN_WARMTH = 1
MAX_WARMTH = 5


class Category(Enum):
    TOP = "top"
    BOTTOM = "bottom"
    ONE_PIECE = "one_piece"
    OUTERWEAR = "outerwear"
    SHOES = "shoes"
    ACCESSORY = "accessory"


class Formality(IntEnum):
    """How dressy an item is; also used as the dress code of an appointment."""

    CASUAL = 1
    SMART_CASUAL = 2
    BUSINESS_CASUAL = 3
    BUSINESS = 4
    FORMAL = 5


class Color(Enum):
    BLACK = "black"
    WHITE = "white"
    GREY = "grey"
    BEIGE = "beige"
    NAVY = "navy"
    BROWN = "brown"
    DENIM = "denim"
    RED = "red"
    ORANGE = "orange"
    YELLOW = "yellow"
    GREEN = "green"
    BLUE = "blue"
    PURPLE = "purple"
    PINK = "pink"

    @property
    def is_neutral(self) -> bool:
        return self in _NEUTRALS


_NEUTRALS = frozenset(
    {Color.BLACK, Color.WHITE, Color.GREY, Color.BEIGE, Color.NAVY, Color.BROWN, Color.DENIM}
)


@dataclass(frozen=True)
class ClothingItem:
    """One piece of clothing the user owns.

    ``warmth`` runs from 1 (very light, e.g. a linen shirt) to 5 (very warm, e.g. a down parka).
    """

    id: ItemId
    name: str
    category: Category
    warmth: int
    formality: Formality
    waterproof: bool = False
    colors: frozenset[Color] = frozenset()
    tags: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if not self.id:
            raise InvalidClothingItem("a clothing item needs an id")
        if not self.name.strip():
            raise InvalidClothingItem(f"item {self.id!r} needs a name")
        if not MIN_WARMTH <= self.warmth <= MAX_WARMTH:
            raise InvalidClothingItem(
                f"item {self.id!r}: warmth must be {MIN_WARMTH}..{MAX_WARMTH}, got {self.warmth}"
            )

    @property
    def is_garment(self) -> bool:
        """Top, bottom or one-piece: the core of an outfit that the variety rule looks at."""
        return self.category in (Category.TOP, Category.BOTTOM, Category.ONE_PIECE)
