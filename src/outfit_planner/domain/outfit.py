from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import NewType

from outfit_planner.domain.errors import InvalidOutfit
from outfit_planner.domain.wardrobe import Category, ClothingItem, ItemId

OutfitKey = NewType("OutfitKey", str)


@dataclass(frozen=True)
class Outfit:
    """A wearable set of items, equal by content. Build it with `compose`."""

    item_ids: tuple[ItemId, ...]

    @classmethod
    def compose(cls, items: Iterable[ClothingItem]) -> Outfit:
        items = list(items)
        ids = [item.id for item in items]
        if len(set(ids)) != len(ids):
            raise InvalidOutfit("an item appears twice")
        count = Counter(item.category for item in items)
        separates = count[Category.TOP] == 1 and count[Category.BOTTOM] == 1
        one_piece = count[Category.ONE_PIECE] == 1
        base_items = count[Category.TOP] + count[Category.BOTTOM] + count[Category.ONE_PIECE]
        if not (separates and base_items == 2) and not (one_piece and base_items == 1):
            raise InvalidOutfit("an outfit needs one top and one bottom, or one one-piece")
        if count[Category.SHOES] != 1:
            raise InvalidOutfit("an outfit needs exactly one pair of shoes")
        if count[Category.OUTERWEAR] > 1:
            raise InvalidOutfit("an outfit has at most one outerwear")
        return cls(tuple(sorted(ids)))


def outfit_key(items: Iterable[ClothingItem]) -> OutfitKey:
    """The key of an outfit's image. It changes when any item or its photo is revised."""
    content = "\n".join(sorted(f"{item.id}@{item.revision}" for item in items))
    return OutfitKey(hashlib.sha256(content.encode()).hexdigest())
