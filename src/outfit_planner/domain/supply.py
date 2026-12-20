"""How many outfits the day's wardrobe makes, and what to add when it makes fewer than three."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass

from outfit_planner.domain.context import CurationContext
from outfit_planner.domain.suggestion import OUTFITS_PER_ROUND
from outfit_planner.domain.wardrobe import Category

WEARABLE = tuple(category for category in Category if category is not Category.ACCESSORY)
"""The categories an outfit is made of. Accessories are optional, so they make no outfit."""


def outfit_count(items: Mapping[Category, int]) -> int:
    """How many outfits items of these numbers per category make, as `Outfit.compose` allows
    them: a top and a bottom or a one-piece, a pair of shoes, and an outerwear or none."""
    bases = items.get(Category.TOP, 0) * items.get(Category.BOTTOM, 0)
    bases += items.get(Category.ONE_PIECE, 0)
    return bases * items.get(Category.SHOES, 0) * (1 + items.get(Category.OUTERWEAR, 0))


@dataclass(frozen=True)
class ToAdd:
    """The fewest items of one category that would make the outfits wanted, and every
    category for which that many is enough."""

    count: int
    categories: tuple[Category, ...]


@dataclass(frozen=True)
class Supply:
    """What the day's available items make: `outfits` in all, `new` of them not offered
    that day yet, with `in_wash` of the active clothes in the wash.

    `to_add` is set when they make fewer than three outfits: what to add for three, or for
    a first one when they make none. It is None when they make three, or when no single
    category would do, as when the wardrobe has neither shoes nor a whole base."""

    outfits: int
    new: int
    in_wash: int
    to_add: ToAdd | None

    @classmethod
    def of(cls, ctx: CurationContext) -> Supply:
        available = [item for item in ctx.available if item.category in WEARABLE]
        clothes = [item for item in ctx.wardrobe if item.category in WEARABLE]
        ids = {item.id for item in available}
        counts = Counter(item.category for item in available)
        outfits = outfit_count(counts)
        offered = sum(all(each in ids for each in outfit.item_ids) for outfit in ctx.offered)
        wanted = OUTFITS_PER_ROUND if outfits else 1
        return cls(
            outfits=outfits,
            new=outfits - offered,
            in_wash=sum(not item.retired for item in clothes) - len(available),
            to_add=None if outfits >= OUTFITS_PER_ROUND else _to_add(counts, wanted),
        )


def _to_add(counts: Counter[Category], wanted: int) -> ToAdd | None:
    """Each item of a category adds the same number of outfits, so if `wanted` items of it
    are not enough, no number is."""
    needed: dict[Category, int] = {}
    for category in WEARABLE:
        for count in range(1, wanted + 1):
            if outfit_count(counts + Counter({category: count})) >= wanted:
                needed[category] = count
                break
    if not needed:
        return None
    fewest = min(needed.values())
    return ToAdd(fewest, tuple(c for c, count in needed.items() if count == fewest))
