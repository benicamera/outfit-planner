from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import NewType

from outfit_planner.domain.errors import InvalidOutfit
from outfit_planner.domain.wardrobe import Category, ClothingItem, DressCode, ItemId, PhotoRef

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


def outfit_key(
    items: Iterable[ClothingItem],
    occasion: DressCode | None = None,
    person: PhotoRef | None = None,
) -> OutfitKey:
    """The key of an outfit's image. It changes when any item or its photo is revised, and
    with the occasion the image is set in and the photo of the person who wears it, so an
    image is reused only where it shows the same scene. Without either, the key is the
    outfit's alone."""
    lines = sorted(f"{item.id}@{item.revision}" for item in items)
    if occasion is not None:
        lines.append(f"occasion={occasion.name.lower()}")
    if person is not None:
        lines.append(f"person={person}")
    return OutfitKey(hashlib.sha256("\n".join(lines).encode()).hexdigest())
