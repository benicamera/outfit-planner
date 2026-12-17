"""Outfits and the key that addresses an outfit's generated image."""

import hashlib
import json
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import NewType

from outfit_planner.domain.errors import InvalidOutfit
from outfit_planner.domain.wardrobe import Category, ClothingItem, ItemId

OutfitKey = NewType("OutfitKey", str)

BODY_CATEGORIES = frozenset({Category.TOP, Category.BOTTOM, Category.ONE_PIECE})
"""The garments that make an outfit's main look; the other categories complete it."""

_BODY_SHAPES = (
    Counter({Category.TOP: 1, Category.BOTTOM: 1}),
    Counter({Category.ONE_PIECE: 1}),
)


@dataclass(frozen=True, slots=True)
class Outfit:
    """The sorted item ids of an outfit, equal by content.

    Building one directly does not check that it is wearable; `compose` does.
    """

    item_ids: tuple[ItemId, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "item_ids", tuple(sorted(self.item_ids)))

    @classmethod
    def compose(cls, items: Iterable[ClothingItem], *, allow_retired: bool = False) -> "Outfit":
        items = tuple(items)
        ids = [item.id for item in items]
        if len(set(ids)) != len(ids):
            raise InvalidOutfit("an item appears twice")
        if not allow_retired and any(item.retired for item in items):
            raise InvalidOutfit("a retired item cannot be suggested")
        counts = Counter(item.category for item in items)
        body = Counter({c: n for c, n in counts.items() if c in BODY_CATEGORIES})
        if body not in _BODY_SHAPES:
            raise InvalidOutfit("needs one top and one bottom, or one one-piece")
        if counts[Category.SHOES] != 1:
            raise InvalidOutfit("needs exactly one pair of shoes")
        if counts[Category.OUTERWEAR] > 1:
            raise InvalidOutfit("allows at most one outerwear")
        return cls(tuple(ids))


def outfit_key(items: Iterable[ClothingItem]) -> OutfitKey:
    """A hash of the items' ids and revisions, so an edited item leads to a new key."""
    pairs = sorted((item.id, item.revision) for item in items)
    return OutfitKey(hashlib.sha256(json.dumps(pairs).encode()).hexdigest())
