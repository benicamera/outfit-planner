"""An outfit: a wearable combination of clothing items."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import NewType

from outfit_planner.domain.errors import InvalidOutfit
from outfit_planner.domain.wardrobe import Category, ClothingItem, Color, Formality, ItemId

OutfitKey = NewType("OutfitKey", str)


def outfit_key(item_ids: Iterable[ItemId]) -> OutfitKey:
    """A stable identifier for a set of items, independent of order."""
    return OutfitKey("+".join(sorted(item_ids)))


@dataclass(frozen=True)
class Outfit:
    """A valid outfit.

    Composition rules: exactly one pair of shoes; either one top and one bottom, or one
    one-piece (and then no top or bottom); at most one outer layer; any number of accessories.
    """

    items: frozenset[ClothingItem]

    def __post_init__(self) -> None:
        ids = [item.id for item in self.items]
        if len(ids) != len(set(ids)):
            raise InvalidOutfit("an outfit cannot contain two items with the same id")
        counts = Counter(item.category for item in self.items)
        if counts[Category.SHOES] != 1:
            raise InvalidOutfit("an outfit needs exactly one pair of shoes")
        if counts[Category.OUTERWEAR] > 1:
            raise InvalidOutfit("an outfit can have at most one outer layer")
        separates = (counts[Category.TOP], counts[Category.BOTTOM], counts[Category.ONE_PIECE])
        if separates not in ((1, 1, 0), (0, 0, 1)):
            raise InvalidOutfit("an outfit needs one top and one bottom, or one one-piece")

    @classmethod
    def of(cls, *items: ClothingItem) -> Outfit:
        return cls(frozenset(items))

    @property
    def key(self) -> OutfitKey:
        return outfit_key(self.item_ids)

    @property
    def item_ids(self) -> frozenset[ItemId]:
        return frozenset(item.id for item in self.items)

    @property
    def garments(self) -> tuple[ClothingItem, ...]:
        """Top and bottom, or the one-piece."""
        return self._sorted(item for item in self.items if item.is_garment)

    @property
    def outerwear(self) -> ClothingItem | None:
        return next((i for i in self.items if i.category is Category.OUTERWEAR), None)

    @property
    def shoes(self) -> ClothingItem:
        return next(i for i in self.items if i.category is Category.SHOES)

    @property
    def worn_indoors(self) -> tuple[ClothingItem, ...]:
        """What stays on once the outer layer comes off: garments and shoes."""
        return (*self.garments, self.shoes)

    @property
    def warmth(self) -> float:
        """Insulation on a 1..10 scale: average garment warmth plus the outer layer's warmth."""
        garments = self.garments
        core = sum(item.warmth for item in garments) / len(garments)
        outer = self.outerwear
        return core + (outer.warmth if outer else 0)

    @property
    def formality(self) -> Formality:
        """The weakest link: the least formal item worn indoors."""
        return min(item.formality for item in self.worn_indoors)

    @property
    def mean_formality(self) -> float:
        worn = self.worn_indoors
        return sum(item.formality for item in worn) / len(worn)

    @property
    def colors(self) -> frozenset[Color]:
        return frozenset(
            color
            for item in self.items
            if item.category is not Category.ACCESSORY
            for color in item.colors
        )

    @staticmethod
    def _sorted(items: Iterable[ClothingItem]) -> tuple[ClothingItem, ...]:
        return tuple(sorted(items, key=lambda item: item.id))
