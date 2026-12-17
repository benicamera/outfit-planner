"""Enumerating candidate outfits from a wardrobe."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from itertools import product

from outfit_planner.domain.outfit import Outfit
from outfit_planner.domain.wardrobe import Category, ClothingItem


def generate_outfits(items: Iterable[ClothingItem]) -> Iterator[Outfit]:
    """Yield every valid outfit: (top + bottom | one-piece) x shoes x (no outer layer | one).

    Accessories are not combined yet: they would multiply the search space without
    affecting any rule, so they are left to the user.
    """
    by_category: dict[Category, list[ClothingItem]] = {c: [] for c in Category}
    for item in items:
        by_category[item.category].append(item)

    bases: list[tuple[ClothingItem, ...]] = [
        *product(by_category[Category.TOP], by_category[Category.BOTTOM]),
        *((piece,) for piece in by_category[Category.ONE_PIECE]),
    ]
    layers: list[tuple[ClothingItem, ...]] = [(), *((o,) for o in by_category[Category.OUTERWEAR])]

    for base, shoes, layer in product(bases, by_category[Category.SHOES], layers):
        yield Outfit(frozenset((*base, shoes, *layer)))
